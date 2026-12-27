"""Eclipse: the sun's thin edge held to the rim of the screen, with flares that burst out on loud moments.

Drawn after photographs of total eclipses: a hairline of white light, a corona that falls away steeply in silky rays, and
one bright bead creeping round (the "diamond ring"). A flare is the corona itself surging: its rays run out into a soft
streamer, broad at the foot and drawn in as it climbs, in the colour and texture the light already has there. The corona
keeps its own calm clock. Music never makes it run faster: a hit throws a flare, and how loud the song is just then
decides how big.

One model draws it twice, as the other per-pixel lights do: a shader, and NumPy where OpenGL 3.3 is missing.
"""
from collections import deque
from functools import lru_cache
import math
import time
from typing import NamedTuple

import numpy as np
from PySide6.QtCore import QRectF
from PySide6.QtGui import QGuiApplication, QPainter, QImage, QVector2D, QVector3D, QVector4D
from PySide6.QtOpenGL import QOpenGLTexture

from .glow_field import (_CPU_PIXEL_BUDGET, _GPU_PIXEL_BUDGET, _LOOP_SECONDS, _TABLE, _geometry, _knee, _light_colour,
                         _palette_amount, _render_scale, _whiten, strip_layout)
from .glow_field_gpu import FieldRenderer
from .liquid import water_rate
from .palette import envelope


ECLIPSE_HALO_MODES = (
    ("eclipse", "Eclipse", "The thin, bright edge of the sun, with flares that burst out on loud moments."),
)
ECLIPSE_HALO_IDS = frozenset(spec[0] for spec in ECLIPSE_HALO_MODES)

_TAU = math.tau
CPU_PIXELS = _CPU_PIXEL_BUDGET // 2     # there is more in each pixel than in Neon's
SAMPLES = 2048          # places round the rim; both renderers interpolate between them
HIT = .45               # an accent must rise past this to throw a flare
HIT_GAP = .36           # shortest time between two throws, so hi-hats cannot stack them up
LIFE = 2.6              # seconds until the biggest flare has thinned out to nothing
KINDLE, CLIMB = .07, .30        # seconds for most of its brightening, which marks the beat, and of its way out
LOUD_MEMORY = 18.       # seconds over which "loud" is judged, so a chorus stands out from its verse
OVER = .8, 60.          # how far past the glow spread the loudest flares may leap: a share of it, and at most this many pixels
RESTING = 5             # faint streamers that are always somewhere on the edge
OWN_GAP = 2.3           # seconds between the flares the sun throws when no music is heard
BEAD_SPEED = 34.        # pixels a second for the bright bead
# Calibrated against the older lights, so the same settings give about the same light.
LIMB, LIP, FRINGE, INNER, RAYS, BEAD, FLARE = .92, .40, .34, .55, .62, 1., 1.15
WHITE = .62             # how white the edge is at full light; it reddens as it dims, as an ember does


class Burst(NamedTuple):
    born: float
    number: int
    strength: float


class Corona:
    """What the sun has been doing: its calm clock, how loud the song is, and the flares in the air."""

    def __init__(self):
        self.time = 0.      # the corona's clock, at the motion speed
        self.now = 0.       # flares age in real seconds, so they stay on the beat at any motion speed
        self._thrown = 0
        self.reset()

    def reset(self):
        self.bursts = deque(maxlen=12)
        self.loud = 0.
        self._volume = self._peak = 0.
        self._previous = 0.
        self._since = math.inf

    def step(self, elapsed, rate=1., accent=0., volume=None):
        """accent is the detector's hit, 0 to 1; volume is the output's plain level, or None when there is none."""
        elapsed, accent = max(0., float(elapsed)), max(0., min(1., float(accent)))
        self.time += elapsed * max(0., float(rate))
        self.now += elapsed
        self._since += elapsed
        if volume is None:
            self.loud = accent
        else:
            self._volume = envelope(self._volume, max(0., float(volume)), elapsed, attack=.05, release=.5)
            self._peak = max(self._volume, self._peak * math.exp(-elapsed / LOUD_MEMORY))
            self.loud = self._volume / self._peak if self._peak > 1e-5 else 0.
        if accent > HIT >= self._previous and self._since >= HIT_GAP:
            self._since = 0.
            strength = accent * (.30 + .70 * _smooth((self.loud - .40) / .50))
            # The loudest moments throw several at once, all round the screen.
            for _ in range(1 + (strength > .55) + (strength > .85)):
                self._thrown += 1
                self.bursts.append(Burst(self.now, self._thrown, strength))
        self._previous = accent


def _hash(x):
    value = math.sin(x * 127.1 + 3.7) * 43758.5453
    return value - math.floor(value)


def _smooth(value):
    value = max(0., min(1., value))
    return value * value * (3. - 2. * value)


# --- the edge: tables round the rim -------------------------------------------------------------------------------------

@lru_cache(maxsize=32)
def _knots(count, seed):
    knots = np.random.default_rng(seed).random(count).astype(np.float32)
    return np.concatenate((knots, knots, knots[:2]))       # twice over, so sliding along needs no wrapping


def _noise(u, count, seed, shift):
    """Smooth noise from 0 to 1 with `count` knots round the rim, slid along by `shift` knots. It joins up."""
    knots = _knots(count, seed)
    at = u * count + shift % count
    first = at.astype(np.int32)         # never below zero, so this is the floor
    t = at - first
    t = t * t * (3. - 2. * t)
    a = knots[first]
    return a + (knots[first + 1] - a) * t


_U = (np.arange(SAMPLES, dtype=np.float32) + .5) / SAMPLES


def _edge_table(length, clock, proportion):
    """Per place: how bright the edge is, how strong the ray above it, share of the second colour, height of the fringe."""
    def field(size, seed, speed):
        # Two layers slide past each other, so the pattern boils in place instead of travelling.
        count = max(5, round(length / size))
        return (_noise(_U, count, seed, clock * speed / size)
                + _noise(_U, max(5, count - 2), seed + 1, -clock * speed / size)) * .5
    grain = .93 + .20 * field(26., 1, 7.)
    fine, broad, wide = field(9., 3, 2.5), field(48., 5, 4.), field(330., 7, 9.)
    rays = (.45 + 1.1 * fine) * (.55 + .9 * broad) * (.45 + 1.1 * wide)
    fringe = .035 + .115 * np.clip((field(8., 9, 10.) - .3) / .5, 0., 1.) * (.5 + broad)
    amount = _palette_amount(2. * _U + .05 * np.sin(_TAU * (3 * _U + .013 * clock)) + .006 * clock, proportion, .10)
    return np.column_stack((grain, rays, amount, fringe)).astype(np.float32)


# --- the flares ---------------------------------------------------------------------------------------------------------

class Streamer(NamedTuple):
    """One flare as it is now: its place as a share of the rim, half width and length in pixels, light, and how far the
    brightest part has climbed it, 0 at the foot and 1 at the tip."""
    place: float
    width: float
    length: float
    light: float
    climb: float
    seed: float


def _thrown(number, age, strength, band, over=0.):
    """A flare some seconds after it burst out, or None once it has thinned away."""
    life = LIFE * (.55 + .45 * strength)
    if not 0. <= age < life:
        return None
    seed = number * 2.71 % 97.
    # Inside the glow spread, but for the loudest hits, which run on past it.
    length = (band * (.55 + .45 * strength) + 1.2 * over * strength ** 2) * (.85 + .15 * _hash(seed + 5.))
    out = 1. - math.exp(-(age + .03) / CLIMB)
    # Golden-ratio steps land each flare well away from the ones before it.
    return Streamer((number * .6180339887 + .137 + .05 * _hash(number * 1.9)) % 1.,
                    band * (.9 + 1.5 * _hash(seed + 6.)) * (.7 + .5 * strength), length * (.35 + .65 * out),
                    (.45 + .55 * strength) * (1. - math.exp(-(age + .015) / KINDLE)) * (1. - _smooth(age / life)),
                    1.3 * age / life, seed)


def _resting(clock, band):
    """Faint streamers that gather, stand a while and thin away, in a new place each time."""
    for i in range(RESTING):
        cycle = clock / (13. + 7. * _hash(i + 41.)) + _hash(i + 43.)
        turn, age = math.floor(cycle), cycle % 1.
        seed = (i * 5.3 + turn * 1.37) % 97.
        stand = _smooth(age / .4) * _smooth((1. - age) / .4)
        yield Streamer((i / RESTING + .61 * _hash(seed + 1.)) % 1., band * (1.4 + 1.6 * _hash(seed + 3.)),
                       band * (.60 + .28 * _hash(seed + 2.)), .30 * stand, .3, seed)


def _surge_table(streamers, length, clock):
    """All the flares as one field round the rim: how far the corona runs out in pixels, how bright, how much its rays are
    drawn in, and how far up the brightest part is."""
    run, light, draw, climb = np.zeros((4, SAMPLES), dtype=np.float32)
    for one in streamers:
        # Only the stretch of rim it can be seen on.
        middle, half = round(one.place * SAMPLES), min(SAMPLES // 2, math.ceil(2.7 * one.width / length * SAMPLES))
        steps = np.arange(middle - half, middle + half)
        here = steps % SAMPLES
        off = ((steps + .5) / SAMPLES - one.place).astype(np.float32) * length
        # One flank is always steeper than the other.
        slant = .35 * (_hash(one.seed + .7) - .5)
        shape = np.exp(-(off / (one.width * np.where(off > 0., 1. + slant, 1. - slant))) ** 2)
        run[here] += (one.length * shape) ** 3
        glow = one.light * shape
        light[here] += glow
        draw[here] += glow * (off + one.width * 1.6 * slant)
        climb[here] += glow * one.climb
    known = light + .12       # fading to none between flares, so two neighbours never pull the rays apart into a gap
    # Some rays run much further than their neighbours, as they do in every photograph.
    count = max(5, round(length / 17.))
    uneven = _noise(_U, count, 21, clock * .25) * .55 + _noise(_U, max(5, count // 4), 22, -clock * .12) * .45
    # And each is a bundle of hairs: fine, close and never quite alike, drifting past each other.
    count = max(5, round(length / 5.5))
    hair = _noise(_U, count, 23, clock * .35) * .5 + _noise(_U, max(5, count * 5 // 8), 24, -clock * .3) * .5
    return np.column_stack((np.cbrt(run) * (.42 + .52 * uneven + .28 * hair), light * (.55 + .6 * uneven) * (.60 + .85 * hair),
                            draw / known, climb / known))


def _own_bursts(clock):
    """The flares the sun throws by itself: (number, age, strength), the same ones at the same moment."""
    last = math.floor(clock / OWN_GAP)
    for k in range(last - 1, last + 1):
        yield 500 + k, clock - (k + .7 * _hash(k + 61.)) * OWN_GAP, .35 + .45 * _hash(k + 67.)


# --- the shader ---------------------------------------------------------------------------------------------------------

FRAGMENT = """#version 330 core
out vec4 frag;
uniform vec2 uSize, uOrigin, uScale;
uniform float uBand, uRim, uOpacity, uStrength, uReach, uGain, uDepth, uBead, uFlare;
uniform vec3 uA, uB;
uniform vec4 uCal;                 // limb, lip, fringe, inner corona
uniform vec3 uCal2;                // rays, bead, white
// Round the rim, first row: brightness, ray, share of the second colour, fringe height.
// Second row, the flares: how far they run out, light, how much their rays are drawn in, how far up the brightest part is.
uniform sampler2D uEdge;
const float TAU = 6.28318530718;

float energy(vec3 c) { return max(c.r, max(c.g, c.b)); }
vec3 whiten(vec3 c, float k) { return c + (energy(c) - c) * k; }
vec3 knee(vec3 v) { return mix(v, .8 + .2 * (1. - exp(-(v - .8) / .2)), step(.8, v)); }

vec3 edgeLight(float u, float d, float L) {
    float x = clamp(d / (uBand * uReach), 0., 1.);
    // The rays lean a little as they climb, as the corona's do.
    vec4 at = texture(uEdge, vec2(u, .25));
    float ray = texture(uEdge, vec2(u + (at.z - .5) * .5 * d / L, .25)).y;
    vec3 C = mix(uA, uB, at.z);
    float limb = 1. - smoothstep(uRim * .6 - .5, uRim * .6 + .9, d);
    float lip = exp(-pow((d - uRim * .9) / 1.6, 2.));
    float above = max(d - uRim * .5, 0.);
    float fringe = exp(-above / (at.w * uBand + .6));
    float inner = exp(-6. * x) * (1. - x);
    float rays = ray * pow(1. - x, 2.) * exp(-1.9 * x);
    // The glow lies over the edge, not on it: added together the two would burn every colour to white.
    float open = 1. - .8 * limb;
    vec3 light = whiten(C, uCal2.z) * (uCal.x * limb * at.x) + C * (uCal.y * lip * at.x * open)
               + C * (open * uCal.z * fringe * uGain * (.35 + .65 * uOpacity))
               + whiten(C, .30 * (1. - x)) * (open * (uCal.w * inner + uCal2.x * rays) * uOpacity * uGain);
    // The last bead of sunlight: a long bright drop on the edge, broken beads beside it, and a soft bloom.
    float ds = abs(fract(u - uBead + .5) - .5) * L;
    float drop = exp(-pow(ds / (7. + 3. * uRim), 1.7)) + .55 * exp(-pow((ds - 13. - 5. * uRim) / 4., 2.))
               + .3 * exp(-pow((ds - 24. - 7. * uRim) / 3., 2.));
    float bloom = exp(-3.4 * length(vec2(ds / (1.5 * uBand), d / (.62 * uBand))));
    light += whiten(C, .92) * (uCal2.y * drop * exp(-pow(d / (uRim * 1.5 + .8), 2.)))
           + whiten(C, .45) * (uCal2.y * .85 * bloom * (.3 + .7 * uOpacity) * uGain * (1. - x));
    return light;
}

vec3 flareLight(float u, float d, float L) {
    // Looking further from its middle the higher up we are draws the streamer in as it climbs.
    float in_ = texture(uEdge, vec2(u, .75)).z * d / uBand;
    float v = u + .42 * in_ / L;
    vec4 surge = texture(uEdge, vec2(v, .75));
    float y = d / max(surge.x, 1.);
    if (surge.y < .002 || y >= 1.) return vec3(0.);
    // The corona's own rays, looked up twice at a slight slant to each other so they fray instead of running straight.
    float silk = texture(uEdge, vec2(v, .25)).y * .6 + texture(uEdge, vec2(v + (.06 * d + 40.) / L, .25)).y * .4;
    float thin = (1. - y) * (1. - y) * exp(-1.2 * y);
    float lit = surge.y * mix(1., silk, .3 + .5 * y) * thin * (.75 + .55 * exp(-pow((y - surge.w) / .35, 2.)));
    vec3 C = mix(uA, uB, texture(uEdge, vec2(u, .25)).z);
    // It stands behind the ring, which keeps its own colour.
    float open = smoothstep(uRim * .6 - .5, uRim * .6 + .9, d);
    return whiten(C, .30 * (1. - y)) * (uFlare * lit * open * (.35 + .65 * uOpacity));
}

void main() {
    vec2 p = uOrigin + gl_FragCoord.xy / uScale;
    float r = min(16., min(uSize.x, uSize.y) / 4.);
    vec2 half_ = uSize * .5;
    vec2 q = abs(p - half_) - (half_ - r);
    float sdf = length(max(q, 0.)) + min(max(q.x, q.y), 0.) - r;
    float depth = max(-sdf, 0.);
    float cover = clamp(.5 - sdf * min(uScale.x, uScale.y), 0., 1.);
    float dh = min(p.y, uSize.y - p.y), dv = min(p.x, uSize.x - p.x);
    float corner = depth - min(dh, dv);
    float dH = max(dh + corner, 0.), dV = max(dv + corner, 0.);
    float arc = .25 * TAU * r, L = 2. * (uSize.x + uSize.y - 4. * r) + TAU * r;
    float cx = clamp(p.x, r, uSize.x - r), cy = clamp(p.y, r, uSize.y - r);
    float sw = uSize.x - 2. * r, shh = uSize.y - 2. * r;
    bool top = p.y < half_.y, left = p.x < half_.x;
    float sH = top ? cx - r : sw + shh + 2. * arc + (uSize.x - r - cx);
    float sV = left ? 2. * sw + shh + 3. * arc + (uSize.y - r - cy) : sw + arc + (cy - r);
    float wH = 1. / (1. + exp(clamp(3. * (dH - dV) / (.4 * uBand), -60., 60.)));
    vec3 light = vec3(0.);
    vec3 surge = vec3(0.);
    if (wH > .004) { light += edgeLight(sH / L, dH, L) * wH; surge += flareLight(sH / L, dH, L) * wH; }
    if (wH < .996) { light += edgeLight(sV / L, dV, L) * (1. - wH); surge += flareLight(sV / L, dV, L) * (1. - wH); }
    float fade = 1. - smoothstep(.9 * uDepth, uDepth, depth);
    light *= 1. - smoothstep(.9 * uBand, uBand, depth);
    vec3 rgb = knee(light + surge) * (uStrength * fade * cover);
    frag = vec4(rgb, max(rgb.r, max(rgb.g, rgb.b)));
}"""


class EclipseRenderer(FieldRenderer):
    """Eclipse on the GPU, sharing the light field's context handling, read back and fallback."""

    label = "Halo eclipse"
    fragment = FRAGMENT

    def _draw(self, light, sx, sy, blocks):
        self._vao.bind()
        program = self._program
        program.bind()
        program.setUniformValue("uSize", QVector2D(light["w"], light["h"]))
        program.setUniformValue("uScale", QVector2D(sx, sy))
        for name, key in (("uBand", "band"), ("uRim", "rim"), ("uOpacity", "opacity"), ("uStrength", "strength"),
                          ("uReach", "reach"), ("uGain", "gain"), ("uDepth", "depth"), ("uBead", "bead")):
            program.setUniformValue1f(name, float(light[key]))
        program.setUniformValue("uA", QVector3D(*map(float, light["a"])))
        program.setUniformValue("uB", QVector3D(*map(float, light["b"])))
        program.setUniformValue("uCal", QVector4D(LIMB, LIP, FRINGE, INNER))
        program.setUniformValue("uCal2", QVector3D(RAYS, BEAD, light["white"]))
        program.setUniformValue1i("uEdge", 0)
        program.setUniformValue1f("uFlare", FLARE)
        images = self._passes(sx, sy, blocks, self._table(np.stack((light["edge"], light["surge"]))))
        program.release()
        self._vao.release()
        return images

    def _table(self, rows):
        """The two rows round the rim as one texture, joined up end to end; each is read along its own middle."""
        if self._water is None:
            texture = QOpenGLTexture(QOpenGLTexture.Target.Target2D)
            texture.setFormat(QOpenGLTexture.TextureFormat.RGBA32F)
            texture.setSize(rows.shape[1], 2)
            texture.allocateStorage(QOpenGLTexture.PixelFormat.RGBA, QOpenGLTexture.PixelType.Float32)
            texture.setMinMagFilters(QOpenGLTexture.Filter.Linear, QOpenGLTexture.Filter.Linear)
            texture.setWrapMode(QOpenGLTexture.WrapMode.Repeat)
            self._water = texture
        self._water.setData(QOpenGLTexture.PixelFormat.RGBA, QOpenGLTexture.PixelType.Float32,
                            np.ascontiguousarray(rows, dtype=np.float32).tobytes())
        return self._water


_shared = None


def shared_eclipse_renderer():
    """The one GPU renderer, created on first use; None outside a running Qt application."""
    global _shared
    if _shared is None:
        if QGuiApplication.instance() is None:
            return None
        _shared = EclipseRenderer()
    return _shared


def shutdown_eclipse_renderer():
    """Close and forget the shared GPU renderer, if there is one."""
    global _shared
    renderer, _shared = _shared, None
    if renderer is not None:
        renderer.close()


# --- the same light in NumPy --------------------------------------------------------------------------------------------

def _step(low, high, value):
    t = np.clip((value - low) / (high - low), 0., 1.)
    return t * t * (3. - 2. * t)


def _table_at(column, u):
    at = (u % 1.) * SAMPLES - .5
    cell = np.floor(at)
    first = cell.astype(np.int32)       # -1 at the seam, which is the last one
    a = column[first]
    return a + (column[(first + 1) % SAMPLES] - a) * (at - cell)


def _edge_light(light, u, d, length):
    band, rim, opacity, gain = light["band"], light["rim"], light["opacity"], light["gain"]
    x = np.clip(d / (band * light["reach"]), 0., 1.)
    grain, share, fringe = (_table_at(light["edge"][:, k], u) for k in (0, 2, 3))
    ray = _table_at(light["edge"][:, 1], u + (share - .5) * .5 * d / length)
    colour = light["a"] + (light["b"] - light["a"]) * share[..., None]
    peak = colour.max(axis=-1, keepdims=True)
    limb = 1. - _step(rim * .6 - .5, rim * .6 + .9, d)
    lip = np.exp(-((d - rim * .9) / 1.6) ** 2)
    clear = 1. - .8 * limb
    fringe = np.exp(-np.maximum(d - rim * .5, 0.) / (fringe * band + .6))
    paler = (.30 * (1. - x))[..., None]
    corona = (INNER * np.exp(-6. * x) * (1. - x) + RAYS * ray * (1. - x) ** 2 * np.exp(-1.9 * x)) * opacity * gain * clear
    ds = np.abs((u - light["bead"] + .5) % 1. - .5) * length
    near = ds < 3. * band
    bead = np.zeros((2, *ds.shape), dtype=np.float32)
    ds, d, x = ds[near], d[near], x[near]
    drop = (np.exp(-(ds / (7. + 3. * rim)) ** 1.7) + .55 * np.exp(-((ds - 13. - 5. * rim) / 4.) ** 2)
            + .3 * np.exp(-((ds - 24. - 7. * rim) / 3.) ** 2)) * np.exp(-(d / (rim * 1.5 + .8)) ** 2)
    bloom = np.exp(-3.4 * np.hypot(ds / (1.5 * band), d / (.62 * band))) * (.3 + .7 * opacity) * gain * (1. - x)
    bead[:, near] = drop, bloom
    return (_whiten(colour, peak, light["white"]) * (LIMB * limb * grain)[..., None]
            + colour * (clear * (LIP * lip * grain + FRINGE * fringe * gain * (.35 + .65 * opacity)))[..., None]
            + _whiten(colour, peak, paler) * corona[..., None]
            + _whiten(colour, peak, .92) * (BEAD * bead[0])[..., None]
            + _whiten(colour, peak, .45) * (BEAD * .85 * bead[1])[..., None])


def _flare_light(light, u, d, length):
    band, opacity, edge, surge, first, second = (light[key] for key in ("band", "opacity", "edge", "surge", "a", "b"))
    v = u + .42 * _table_at(surge[:, 2], u) * d / band / length
    run, glow, climb = (_table_at(surge[:, k], v) for k in (0, 1, 3))
    y = np.minimum(d / np.maximum(run, 1.), 1.)
    rim, light = light["rim"], np.zeros((len(u), 3), dtype=np.float32)
    seen = (glow > .002) & (y < 1.)
    u, d, v, glow, climb, y = (values[seen] for values in (u, d, v, glow, climb, y))
    silk = _table_at(edge[:, 1], v) * .6 + _table_at(edge[:, 1], v + (.06 * d + 40.) / length) * .4
    thin = (1. - y) ** 2 * np.exp(-1.2 * y)
    lit = _step(rim * .6 - .5, rim * .6 + .9, d) * glow * (1. + (silk - 1.) * (.3 + .5 * y)) * thin * (.75 + .55 * np.exp(-((y - climb) / .35) ** 2))
    colour = first + (second - first) * _table_at(edge[:, 2], u)[..., None]
    light[seen] = (_whiten(colour, colour.max(axis=-1, keepdims=True), (.30 * (1. - y))[..., None])
                   * (FLARE * lit * (.35 + .65 * opacity))[..., None])
    return light


def _cpu_images(light, scale):
    """The light strips drawn with NumPy: (logical rect, image, pixel buffer) for each."""
    w, h = light["w"], light["h"]
    length, _, strips = _geometry(w, h, light["depth"], scale)
    light = {**light, "rim": max(light["rim"], 2. / scale)}      # a line thinner than its pixels would flicker away
    images = []
    for strip in strips:
        share = strip["w_h"]
        rim, thrown = np.zeros((2, *share.shape, 3), dtype=np.float32)
        for index, depth, weight in ((strip["i_h"], strip["d_h"], share), (strip["i_v"], strip["d_v"], 1. - share)):
            seen = weight > .004
            if seen.any():
                at = (index[seen].astype(np.float32) + .5) / _TABLE, depth[seen], length
                rim[seen] += _edge_light(light, *at) * weight[seen][:, None]
                thrown[seen] += _flare_light(light, *at) * weight[seen][:, None]
        inside = 1. - _step(.9 * light["band"], light["band"], strip["depth"])
        rgb = _knee(rim * inside[..., None] + thrown) * (light["strength"] * strip["fade"] * strip["cover"])[..., None]
        rows, cols = rgb.shape[:2]
        pixels = np.empty((rows, cols, 4), dtype=np.uint8)
        pixels[..., 3] = np.rint(rgb.max(axis=2) * 255)
        pixels[..., :3] = np.rint(rgb[..., ::-1] * 255)
        images.append((strip["rect"], QImage(pixels.data, cols, rows, cols * 4, QImage.Format.Format_ARGB32_Premultiplied),
                       pixels))
    return images


# --- painting -----------------------------------------------------------------------------------------------------------

def _light(w, h, c, phase, beat, music, strength, intensity):
    """Everything both renderers need for one frame."""
    band = max(4., min(float(getattr(c, "glow_width", 40)), min(w, h) / 2))
    a = _light_colour(getattr(c, "halo_primary", c.primary), getattr(c, "primary_brightness", 100))
    b = _light_colour(getattr(c, "halo_secondary", c.secondary), getattr(c, "secondary_brightness", 100))
    # The colours keep their shares on a beat, as Liquid's do: light surging along the rim would drown the flares.
    proportion = max(0., min(1., getattr(c, "color_mix", 60) / 100))
    animation = getattr(c, "halo_animation", "flow")
    held = animation == "still" or getattr(c, "reduced_motion", False)
    corona = None if held else getattr(c, "corona", None)
    if corona is not None:
        clock = corona.time
    else:
        seconds = 0. if held else float(getattr(c, "motion_time", 0.) or 0.)
        clock = seconds * water_rate(c) if seconds else phase * _LOOP_SECONDS
    r = min(16., min(w, h) / 4)
    length = 2 * (w + h - 4 * r) + _TAU * r
    edge = _edge_table(length, clock, proportion)

    listening = corona is not None and animation in ("music", "momentum") and not getattr(
        c, "audio_error", getattr(getattr(c, "audio", None), "error", ""))
    over = 0.
    if not listening:
        thrown = list(_own_bursts(clock))
    else:
        thrown = [(burst.number, corona.now - burst.born, burst.strength) for burst in corona.bursts]
        over = max(0., min(OVER[0] * band, OVER[1], min(w, h) / 2 - band - 1.))
        if music:
            # In Music sync the ring dims between beats, though never as far as a glow does: it is the sun. The flares dim
            # with it, so they always belong to the same light.
            strength = max(strength, intensity * (.5 + .5 * beat))
    flares = [flare for flare in (_thrown(*burst, band, over) for burst in thrown) if flare is not None]
    # Only while a flare stands past the glow spread is anything drawn out there.
    depth = band + over if any(flare.length > .85 * band for flare in flares) else band
    flares += _resting(clock, band)
    return dict(w=w, h=h, band=band, depth=depth, a=a, b=b, edge=edge, flares=flares, surge=_surge_table(flares, length, clock),
                strength=strength, white=WHITE * min(1., strength / max(intensity, 1e-6)) ** .8,
                rim=max(1., min(12., float(getattr(c, "rim_width", 3)))),
                opacity=max(0., min(1., getattr(c, "glow_opacity", 65) / 100)),
                reach=.82 + .18 * beat if music else 1., gain=.80 + .35 * beat if music else 1.,
                bead=(.11 + clock * BEAD_SPEED / length) % 1.)


def paint_eclipse(p, w, h, c, phase=0., beat=0., music=False, strength=1., intensity=1.):
    """Draw Eclipse with the shared phase, beat and strength; intensity is the strength before the beat dims it."""
    if strength <= 0 or min(w, h) < 4:
        return
    w, h = float(w), float(h)
    light = _light(w, h, c, phase, beat if music else 0., bool(music), strength, intensity)
    if max(light["a"].max(), light["b"].max()) <= 1e-6:
        return
    dpr = max(1., p.device().devicePixelRatioF())
    drawn = None
    renderer = shared_eclipse_renderer()
    if renderer is not None and renderer.available:
        sx, sy, blocks = strip_layout(w, h, light["depth"], _render_scale(w, h, light["depth"], dpr * renderer.budget.scale, _GPU_PIXEL_BUDGET))
        started = time.perf_counter()
        images = renderer.render(light, sx, sy, blocks)
        if images is not None:
            renderer.budget.record((time.perf_counter() - started) * 1000)
            drawn = [(QRectF(c0 / sx, r0 / sy, (c1 - c0) / sx, (r1 - r0) / sy), image, pixels)
                     for (c0, c1, r0, r1), (image, pixels) in zip(blocks, images)]
    if drawn is None:
        drawn = _cpu_images(light, _render_scale(w, h, light["depth"], dpr, CPU_PIXELS))
    p.save()
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    for rect, image, _ in drawn:
        p.drawImage(rect, image)
    p.restore()
