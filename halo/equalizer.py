"""Equalizer: a spectrum display wrapped round the screen edge, bass at the bottom, treble at the top.

Modelled on the lit displays of old hi-fi equalizers and on LED tube meters: every bar is a stack of
thin lit slats, a single slat is thrown up by each peak, hangs for a moment and falls, and the light
pools at the foot of the bars. The left and right halves mirror each other. The bars stand on a frame
with generous round corners, so they fan out there instead of colliding.

Halo hears 96 bands (audio.py) and `Equalizer` gives them the movement of a real meter. One table of bar
heights feeds the shader and its NumPy fallback.
"""
from functools import lru_cache
import math
import time

import numpy as np
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QVector2D, QVector3D

from .audio import SPECTRUM_BANDS
from .glow_field import _knee, _light_colour, _render_scale, strip_layout
from .glow_field_gpu import FieldRenderer
from .liquid import water_rate


EQUALIZER_HALO_MODES = (
    ("equalizer", "Equalizer", "Little stacks of light jump with the music, bass at the bottom and treble at the top. Turns on React to audio."),
)

_TAU = math.tau
_LOOP_SECONDS = 26.28       # one phase loop at the default motion speed, as the other lights
_CPU_PIXEL_BUDGET = 60_000
_GPU_PIXEL_BUDGET = 2_500_000
TABLE = 512                 # most bars on half of the frame
ATTACK = .02                # seconds for a bar to jump
FALL, FALL_PULL = .9, 5.5   # how fast a bar drops: at once, and faster the longer it falls
PEAK_HOLD, PEAK_PULL = .32, 2.6     # a peak hangs, then drops like something let go
PITCH, WIDTH = .32, .66     # a bar's share of the glow spread, and how much of that is lit
REACH = .9                  # the tallest bar, in glow spreads
SLAT, LIT = 1.5, .66        # a slat's height in rim widths, and how much of that is lit
LEAST = .11                 # a bar never goes out altogether
# Set against the older lights, so the same settings give about the same light.
BODY, PEAK, GHOST, BLOOM, POOL = 1.02, 1.05, .05, .44, .46


def _hash(values):
    turned = np.sin(np.asarray(values, dtype=np.float64) * 127.1 + 3.7) * 43758.5453
    return turned - np.floor(turned)


def resting(seconds):
    """The bars with nothing to listen to: slow swells that climb from the bottom to the top, as a display in demo mode."""
    v = (np.arange(SPECTRUM_BANDS) + .5) / SPECTRUM_BANDS
    swell = .5 + .5 * np.sin(_TAU * (1.6 * v - .21 * seconds))
    chop = .5 + .5 * np.sin(_TAU * (4.3 * v + .34 * seconds + .3))
    own = .5 + .5 * np.sin(_TAU * (_hash(v * 41.) + (.35 + .4 * _hash(v * 17.)) * seconds))
    return .14 + .62 * swell * (.55 + .45 * chop) * (.6 + .4 * own)


class Equalizer:
    """How the bars move: they jump with the sound and fall back, and each leaves its peak hanging."""

    def __init__(self):
        self.time = 0.
        self.reset()

    def reset(self):
        self.levels = resting(self.time)
        self.peaks = self.levels.copy()
        self._falling = np.zeros(SPECTRUM_BANDS)
        self._held = np.zeros(SPECTRUM_BANDS)

    def step(self, elapsed, rate=1., bands=None):
        """Advance by elapsed seconds; bands are the levels Halo hears, or None when it isn't listening."""
        elapsed = max(0., float(elapsed))
        self.time += elapsed * max(0., float(rate))
        target = resting(self.time) if bands is None else np.clip(np.asarray(bands, dtype=np.float64), 0., 1.)
        rising = target >= self.levels
        self._falling = np.where(rising, 0., self._falling + elapsed)
        up = target + (self.levels - target) * math.exp(-elapsed / ATTACK)
        down = np.maximum(target, self.levels - elapsed * (FALL + FALL_PULL * self._falling))
        self.levels = np.where(rising, up, down)
        caught = self.levels >= self.peaks
        self._held = np.where(caught, 0., self._held + elapsed)
        drop = elapsed * PEAK_PULL * np.maximum(self._held - PEAK_HOLD, 0.)
        self.peaks = np.where(caught, self.levels, np.maximum(self.levels, self.peaks - drop))


def demo_bands(seconds, accent):
    """A made-up spectrum for the visual demo, which plays no sound: it follows the demo's own beat."""
    v = (np.arange(SPECTRUM_BANDS) + .5) / SPECTRUM_BANDS
    bass = np.exp(-(v / .24) ** 2) * accent
    tune = .62 * np.exp(-((v - .45 - .12 * math.sin(seconds * 1.7)) / .1) ** 2) * (.6 + .4 * math.sin(seconds * 5.1))
    air = .5 * np.exp(-((v - .85) / .13) ** 2) * (.35 + .65 * max(0., math.sin(seconds * 7.2)) ** 3)
    flutter = .72 + .28 * np.sin(_TAU * (_hash(v * 31.) + seconds * (1.3 + 2. * _hash(v * 13.))))
    return np.clip((.12 + bass + tune + air) * flutter, 0., 1.)


def state_of(c, phase):
    """(levels, peaks) for a controller; held still, or without a meter, it runs on the animation clock."""
    meter = getattr(c, "equalizer", None)
    held = getattr(c, "halo_animation", "flow") == "still" or getattr(c, "reduced_motion", False)
    if meter is not None and not held:
        return meter.levels, meter.peaks
    seconds = 0. if held else float(getattr(c, "motion_time", 0.) or 0.) * water_rate(c)
    levels = resting(seconds or phase * _LOOP_SECONDS)
    return levels, np.minimum(levels + .16, 1.)


@lru_cache(maxsize=8)
def frame(w, h, band):
    """(corner radius, length of half the frame, how many bars stand on it, bar spacing)."""
    radius = min(max(band, 16.), min(w, h) / 2)
    half = (w - 2 * radius) + (h - 2 * radius) + math.pi * radius
    count = max(8, min(TABLE - 2, round(half / max(5., band * PITCH))))
    return radius, half, count, half / count


@lru_cache(maxsize=8)
def _places(count):
    """Where each bar sits in the spectrum, and how tall it stands beside its neighbours."""
    at = np.arange(count + 1) / count * SPECTRUM_BANDS - .5
    return at, .7 + .3 * _hash(np.arange(count + 1) * .37)


def bars(levels, peaks, count):
    """The table both renderers read: (height, peak) of every bar from the bottom centre to the top centre."""
    at, own = _places(count)
    bands = np.arange(SPECTRUM_BANDS)
    table = np.zeros((TABLE, 4), dtype=np.float32)
    table[:count + 1, 0] = np.clip(LEAST + (1. - LEAST) * np.interp(at, bands, levels) * own, 0., 1.)
    table[:count + 1, 1] = np.clip(LEAST + (1. - LEAST) * np.interp(at, bands, peaks) * own, 0., 1.)
    table[count + 1:, :2] = table[count, :2]
    return table


FRAGMENT = """#version 330 core
out vec4 frag;
uniform vec2 uSize, uOrigin, uScale;
uniform float uBand, uRadius, uHalf, uCount, uSlat, uOpacity, uMix, uStrength;
uniform vec3 uA, uB;
uniform sampler2D uBars;

float energy(vec3 c) { return max(c.r, max(c.g, c.b)); }
vec3 whiten(vec3 c, float k) { return c + (energy(c) - c) * k; }
vec3 knee(vec3 v) { return mix(v, .8 + .2 * (1. - exp(-(v - .8) / .2)), step(.8, v)); }
vec2 bar(float i) { return texelFetch(uBars, ivec2(int(i), 0), 0).xy; }

void main() {
    vec2 p = uOrigin + gl_FragCoord.xy / uScale;
    // Half a frame, mirrored: across from the middle, and up from the bottom.
    float x = abs(p.x - uSize.x * .5), y = uSize.y - p.y, R = uRadius, X = uSize.x * .5 - R;
    float s, d, narrow = 1.;
    if (x <= X) {
        bool low = y < uSize.y * .5;
        s = low ? x : uHalf - x;
        d = low ? y : uSize.y - y;
    } else if (y > R && y < uSize.y - R) {
        s = X + 1.57079633 * R + y - R;
        d = uSize.x * .5 - x;
    } else {
        bool low = y < uSize.y * .5;
        vec2 q = vec2(x - X, low ? R - y : y - uSize.y + R);
        s = low ? X + R * atan(q.x, q.y) : X + 1.57079633 * R + uSize.y - 2. * R + R * atan(q.y, q.x);
        d = R - length(q);
        narrow = clamp(1. - d / R, .02, 1.);        // the bars close in on each other as they fan round
    }
    float pitch = uHalf / uCount, at = s / pitch, i = floor(at + .5), aa = min(uScale.x, uScale.y);
    vec2 here = bar(i);
    float left = floor(at), around = mix(bar(left).x, bar(min(left + 1., uCount)).x, at - left);
    float du = abs(at - i) * pitch, reach = uBand * """ + f"{REACH}" + """, steps = floor(reach / uSlat);
    float across = clamp((pitch * """ + f"{WIDTH / 2}" + """ - du) * aa * narrow + .5, 0., 1.);
    float k = floor(d / uSlat), in_slat = d - (k + .5) * uSlat, tall = here.x * steps;
    float slat = clamp((uSlat * """ + f"{LIT / 2}" + """ - abs(in_slat)) * aa + .5, 0., 1.) * across * step(0., d);
    float on = clamp(tall - k, 0., 1.);
    float top = (max(here.y, here.x) * steps - .5) * uSlat;
    float cap = clamp((uSlat * """ + f"{LIT / 2}" + """ - abs(d - top)) * aa + .5, 0., 1.) * across
              * smoothstep(.35, 1.1, (here.y - here.x) * steps);
    float share = uMix <= 0. ? 1. : uMix >= 1. ? 0. : smoothstep(0., 1., (d / reach - uMix) / .34 + .5);
    vec3 C = mix(uA, uB, share), tip = uMix >= 1. ? uA : uB;
    float hot = 1. - smoothstep(0., .5, du / (pitch * """ + f"{WIDTH}" + """));
    float fresh = .74 + .26 * exp(-max(tall - k - 1., 0.) * .6);
    vec3 light = whiten(C, .08 + .38 * hot * on) * (slat * mix(""" + f"{GHOST}, {BODY}" + """ * fresh, on))
               + whiten(tip, .4) * (""" + f"{PEAK}" + """ * cap);
    float over = max(d - tall * uSlat, 0.);
    float bloom = exp(-pow(du / (pitch * .6), 2.)) * exp(-over / (.14 * uBand));
    float pool = exp(-abs(d) / (uBand * (.10 + .34 * around)));
    float away = clamp(1. - max(d, 0.) / uBand, 0., 1.);
    away = away * (2. - away);
    light += C * (uOpacity * away * (""" + f"{BLOOM} * bloom + {POOL}" + """ * pool * (.45 + .55 * around)));
    float fade = clamp((uBand - d) / (.06 * uBand), 0., 1.);
    vec3 rgb = knee(light) * (fade * uStrength);
    frag = vec4(rgb, energy(rgb));
}"""


class EqualizerRenderer(FieldRenderer):
    label = "Halo equalizer"
    fragment = FRAGMENT

    def _draw(self, light, sx, sy, blocks):
        self._vao.bind()
        program = self._program
        program.bind()
        program.setUniformValue("uSize", QVector2D(light["w"], light["h"]))
        program.setUniformValue("uScale", QVector2D(sx, sy))
        for name in ("band", "radius", "half", "count", "slat", "opacity", "mix", "strength"):
            program.setUniformValue1f("u" + name.capitalize(), float(light[name]))
        program.setUniformValue("uA", QVector3D(*(float(v) for v in light["a"])))
        program.setUniformValue("uB", QVector3D(*(float(v) for v in light["b"])))
        program.setUniformValue1i("uBars", 0)
        images = self._passes(sx, sy, blocks, self._table(light["bars"]))
        program.release()
        self._vao.release()
        return images


_shared = None


def shared_equalizer_renderer():
    """The one GPU renderer, made on first use; None outside a running Qt application."""
    global _shared
    if _shared is None:
        if QGuiApplication.instance() is None:
            return None
        _shared = EqualizerRenderer()
    return _shared


def shutdown_equalizer_renderer():
    global _shared
    renderer, _shared = _shared, None
    if renderer is not None:
        renderer.close()


def _smooth(value):
    value = np.clip(value, 0., 1.)
    return value * value * (3. - 2. * value)


@lru_cache(maxsize=6)
def _geometry(w, h, band, scale, slat):
    """Everything about each pixel of the four strips that the music doesn't change."""
    radius, half, count, pitch = frame(w, h, band)
    sx, sy, blocks = strip_layout(w, h, band, scale)
    aa, edge, strips = min(sx, sy), w * .5 - radius, []
    for c0, c1, r0, r1 in blocks:
        across, down = np.meshgrid((np.arange(c0, c1) + .5) / sx, (np.arange(r0, r1) + .5) / sy)
        x, y = np.abs(across - w * .5), h - down
        low, flat = y < h * .5, x <= edge
        side = ~flat & (y > radius) & (y < h - radius)
        q_x, q_y = np.maximum(x - edge, 0.), np.where(low, radius - y, y - h + radius)
        turn = np.where(low, np.arctan2(q_x, q_y), np.arctan2(q_y, q_x))
        quarter = math.pi / 2 * radius
        s = np.where(flat, np.where(low, x, half - x), np.where(
            side, edge + quarter + y - radius,
            np.where(low, edge, edge + quarter + h - 2 * radius) + radius * turn))
        d = np.where(flat, np.where(low, y, h - y), np.where(side, w * .5 - x, radius - np.hypot(q_x, q_y)))
        narrow = np.where(flat | side, 1., np.clip(1. - d / radius, .02, 1.))
        at = s / pitch
        i = np.clip(np.floor(at + .5), 0, count).astype(np.int32)
        left = np.clip(np.floor(at), 0, count - 1).astype(np.int32)
        du = np.abs(at - i) * pitch
        k = np.floor(d / slat)
        lit = np.clip((pitch * WIDTH / 2 - du) * aa * narrow + .5, 0., 1.)
        away = np.clip(1. - np.maximum(d, 0.) / band, 0., 1.)
        made = dict(d=d, k=k, lit=lit, near=at - left, away=away * (2. - away),
                    slat=np.clip((slat * LIT / 2 - np.abs(d - (k + .5) * slat)) * aa + .5, 0., 1.) * lit * (d >= 0.),
                    hot=1. - _smooth(du / (pitch * WIDTH) / .5), side=np.exp(-(du / (pitch * .6)) ** 2),
                    fade=np.clip((band - d) / (.06 * band), 0., 1.))
        strips.append((QRectF(c0 / sx, r0 / sy, (c1 - c0) / sx, (r1 - r0) / sy), i, left,
                       {name: value.astype(np.float32) for name, value in made.items()}))
    return aa, tuple(strips)


def _whiten(colour, amount):
    return colour + (colour.max(axis=-1, keepdims=True) - colour) * amount


def _cpu_images(light, scale):
    """The same light drawn with NumPy: (logical rect, image, pixel buffer) for each strip."""
    band, slat, mix = light["band"], light["slat"], light["mix"]
    aa, strips = _geometry(light["w"], light["h"], band, scale, slat)
    reach, table = band * REACH, light["bars"]
    steps, a, b, images = math.floor(reach / slat), light["a"], light["b"], []
    tip = _whiten(a if mix >= 1. else b, .4)
    for rect, i, left, g in strips:
        height, peak = table[i, 0], table[i, 1]
        around = table[left, 0] + (table[left + 1, 0] - table[left, 0]) * g["near"]
        tall = height * steps
        on = np.clip(tall - g["k"], 0., 1.)
        top = (np.maximum(peak, height) * steps - .5) * slat
        cap = (np.clip((slat * LIT / 2 - np.abs(g["d"] - top)) * aa + .5, 0., 1.) * g["lit"]
               * _smooth(((peak - height) * steps - .35) / .75))
        share = (np.full_like(on, 1. if mix <= 0. else 0.) if mix <= 0. or mix >= 1.
                 else _smooth((g["d"] / reach - mix) / .34 + .5))
        colour = a + (b - a) * share[..., None]
        fresh = .74 + .26 * np.exp(-np.maximum(tall - g["k"] - 1., 0.) * .6)
        field = (_whiten(colour, (.08 + .38 * g["hot"] * on)[..., None])
                 * (g["slat"] * (GHOST + (BODY * fresh - GHOST) * on))[..., None] + tip * (PEAK * cap)[..., None])
        bloom = g["side"] * np.exp(-np.maximum(g["d"] - tall * slat, 0.) / (.14 * band))
        pool = np.exp(-np.abs(g["d"]) / (band * (.10 + .34 * around)))
        field = field + colour * (light["opacity"] * g["away"]
                                  * (BLOOM * bloom + POOL * pool * (.45 + .55 * around)))[..., None]
        rgb = _knee(field) * (g["fade"] * light["strength"])[..., None]
        rows, cols = rgb.shape[:2]
        pixels = np.empty((rows, cols, 4), dtype=np.uint8)
        pixels[..., 3] = np.rint(rgb.max(axis=2) * 255)
        pixels[..., :3] = np.rint(rgb[..., ::-1] * 255)
        images.append((rect, QImage(pixels.data, cols, rows, cols * 4, QImage.Format.Format_ARGB32_Premultiplied), pixels))
    return images


def light_of(w, h, c, phase, strength):
    """Everything one frame needs, for either renderer."""
    band = max(4., min(float(getattr(c, "glow_width", 40)), min(w, h) / 2))
    radius, half, count, _ = frame(w, h, band)
    rim = max(1., min(12., float(getattr(c, "rim_width", 3))))
    return dict(
        w=w, h=h, band=band, radius=radius, half=half, count=count, strength=strength,
        slat=max(2.4, min(rim * SLAT, band * REACH / 3)), opacity=max(0., min(1., getattr(c, "glow_opacity", 65) / 100)),
        # The colours keep their shares: the bars already move, and swelling colours would blur what they show.
        mix=max(0., min(1., getattr(c, "color_mix", 60) / 100)),
        a=_light_colour(getattr(c, "halo_primary", c.primary), getattr(c, "primary_brightness", 100)),
        b=_light_colour(getattr(c, "halo_secondary", c.secondary), getattr(c, "secondary_brightness", 100)),
        bars=bars(*state_of(c, phase), count))


def paint_equalizer(p, w, h, c, phase=0., strength=1.):
    """Draw the bars; the caller supplies the shared animation phase and overall strength."""
    if strength <= 0 or min(w, h) < 4:
        return
    light = light_of(float(w), float(h), c, phase, strength)
    w, h, band = light["w"], light["h"], light["band"]
    dpr = max(1., p.device().devicePixelRatioF())
    drawn, renderer = None, shared_equalizer_renderer()
    if renderer is not None and renderer.available:
        scale = _render_scale(w, h, band, dpr * renderer.budget.scale, _GPU_PIXEL_BUDGET)
        sx, sy, blocks = strip_layout(w, h, band, scale)
        started = time.perf_counter()
        images = renderer.render(light, sx, sy, blocks)
        if images is not None:
            renderer.budget.record((time.perf_counter() - started) * 1000)
            drawn = [(QRectF(c0 / sx, r0 / sy, (c1 - c0) / sx, (r1 - r0) / sy), image, pixels)
                     for (c0, c1, r0, r1), (image, pixels) in zip(blocks, images)]
    if drawn is None:
        drawn = _cpu_images(light, _render_scale(w, h, band, dpr, _CPU_PIXEL_BUDGET))
    p.save()
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    for rect, image, _ in drawn:
        p.drawImage(rect, image)
    p.restore()
