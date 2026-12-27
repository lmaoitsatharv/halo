"""Storm: thunderclouds round the screen edge, lit from inside by the beat, with a bolt on the biggest hits.

Made after night photographs. The near cloud stays a dark, ragged slab and a flash behind it lights the cloud beyond
to a pale violet, brightest where it is thin. A bolt is thin, kinked at every scale, brightest along one channel, with
fainter forks that lean the way it travels, and it is several strokes, not one.

The clouds are a real volume: a shader walks through a block of noise a few steps deep. They are soft, so it draws them
at a third of the display's size and only along the edges. Without OpenGL 3.3 NumPy draws a flatter version. Bolts are
drawn once into a picture, then shown at each stroke's brightness.

Unlike the other lights, Storm keeps its own colours. The palette sets how much light there is and whether it has any
colour at all: black makes none, and a grey cover makes a silver storm.
"""
from collections import deque
from functools import lru_cache
import math
import time
from typing import NamedTuple

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QGuiApplication, QImage, QPainter, QPainterPath, QPen, QVector2D,
                           QVector4D)
from PySide6.QtOpenGL import QOpenGLTexture

from .glow_field import _LOOP_SECONDS, _light_colour, strip_layout
from .glow_field_gpu import FieldRenderer
from .liquid import water_rate
from .palette import LIGHT_FLOOR


STORM_HALO_MODES = (
    ("storm", "Storm", "Dark clouds around the edge that light up from inside on the beat, with a lightning bolt on the biggest hits."),
)
STORM_HALO_IDS = frozenset(spec[0] for spec in STORM_HALO_MODES)

_TAU = math.tau
# Sizes below are in cloud pixels. At the default glow spread, 40, one is .8 of a screen pixel.
UNIT = .8 / 40.
REACH = 178.                # how far in the longest wisp can stand
MOST_REACH = .36            # of the screen's shorter side, however wide the glow spread is
CELL = 3.                   # cloud pixels to each pixel the shader draws
CPU_PIXELS = 36_000         # NumPy fallback: pixels a frame across the four strips
FLASHES = 8                 # lit at once; the shader has room for this many
HIT = .45                   # an accent must rise past this to be a hit
SOFTEST = .34               # a hit below this share of the loudest lately stays dark
FLASH_GAP = .34             # shortest time between two flashes: under three a second, which is safe to look at
KICK_GAP = .20              # but a clearly stronger hit need not wait out a weak one
BIGGEST, BOLT_GAP = .95, 3.6             # share of the loudest that throws a bolt, and seconds between bolts
LOUD_MEMORY = 14.           # seconds over which "loudest lately" fades
FLASH_SECONDS, BOLT_SECONDS = 1.6, .8    # until each has died away
OWN_GAP, OWN_BOLTS = 2.4, 6              # without music: seconds between flashes, and every sixth is a bolt
NORMAL = .62                # the intensity and glow opacity the light was tuned at
NORMAL_OPACITY = .65


class Flash(NamedTuple):
    born: float
    at: float           # share of the way round the rim
    inward: float       # cloud pixels in from the edge
    deep: float         # and behind the front of the cloud
    light: float
    seed: float


class Bolt(NamedTuple):
    born: float
    number: int


def _hash(x):
    value = math.sin(x * 127.1 + 3.7) * 43758.5453
    return value - math.floor(value)


class Weather:
    """What the storm has been doing: its calm clock, the flashes in the cloud and the bolts in the air."""

    def __init__(self):
        self.time = 0.      # the clouds' clock, at the motion speed
        self.now = 0.       # flashes age in real seconds, so they stay on the beat at any motion speed
        self.bolted = 0
        self._count = 0
        self._where = .3
        self.reset()

    def reset(self):
        self.flashes = deque(maxlen=FLASHES)
        self.bolts = deque(maxlen=2)
        self._loudest = self._was = self._previous = 0.
        self._last = 0.
        self._since = math.inf
        self._since_bolt = 1.
        self._own = 0.
        self._struck = False

    def step(self, elapsed, rate=1., accent=0., volume=None, heard=True):
        """accent is the detector's hit, 0 to 1; volume the output's plain level, or None when there is none.

        With heard False there is no music to follow, and the storm keeps its own time.
        """
        elapsed, accent = max(0., float(elapsed)), max(0., min(1., float(accent)))
        rate = max(0., float(rate))
        self.time += elapsed * rate
        self.now += elapsed
        self._since += elapsed
        self._since_bolt += elapsed
        while self.flashes and self.now - self.flashes[0].born > FLASH_SECONDS:
            self.flashes.popleft()
        while self.bolts and self.now - self.bolts[0].born > BOLT_SECONDS:
            self.bolts.popleft()
        if not heard:
            self._own += elapsed * rate
            wait = OWN_GAP * (.55 + .9 * _hash(self._count + 61.))
            if self._own >= wait:
                self._own = 0.
                self._flash(.35 + .5 * _hash(self._count + 67.), bolt=self._count % OWN_BOLTS == OWN_BOLTS - 1)
            return
        if volume is None:
            volume, share = accent, accent
        else:
            volume = max(0., float(volume))
            self._loudest = max(volume, self._loudest * math.exp(-elapsed / LOUD_MEMORY))
            share = volume / self._loudest if self._loudest > 1e-5 else 0.
        # A hit is a new accent, or a much louder one landing on the tail of the last.
        rising = accent > HIT and (accent > self._previous + .1 or volume > 1.8 * self._was > 0.)
        self._previous = accent
        if rising and share > SOFTEST and (self._since >= FLASH_GAP or self._since >= KICK_GAP and share > 1.35 * self._last):
            self._since, self._last, self._was = 0., share, volume
            self._struck = self._big(share)
            self._flash((share - .2) / .8, bolt=self._struck)
        elif accent > HIT and self._since < .06 and share > self._last:
            # The meter hears a hit in pieces: this one turned out bigger than its first piece.
            self._last, self._was = share, volume
            if self.flashes:
                self.flashes[-1] = self.flashes[-1]._replace(light=.30 + .75 * (share - .2) / .8)
            if not self._struck and self._big(share):
                self._struck = True
                self._strike()

    def _big(self, share):
        return share > BIGGEST and self._since_bolt >= BOLT_GAP

    def _strike(self):
        self._since_bolt = 0.
        self.bolted += 1
        self.bolts.append(Bolt(self.now, self.bolted))

    def _flash(self, strength, bolt=False):
        self._count += 1
        n = self._count
        self._where = (self._where + .22 + .23 * _hash(n + 3.)) % 1.         # the next one is somewhere else
        if strength > .6:       # the light jumps to the next cell
            beside = self._where + (.05 + .04 * _hash(n + 5.)) * (1 if _hash(n + 7.) < .5 else -1)
            self.flashes.append(Flash(self.now + .03 + .04 * _hash(n + 9.), beside % 1., 18. + 40. * _hash(n + 11.),
                                      60. + 90. * _hash(n + 13.), .22 + .45 * strength, n + .5))
        self.flashes.append(Flash(self.now, self._where, 18. + 40. * _hash(n + 15.), 70. + 80. * _hash(n + 17.),
                                  .30 + .75 * strength, float(n)))
        if bolt:
            self._strike()


def hears_music(c):
    """Whether the storm follows the beat, or keeps its own time."""
    return (getattr(c, "halo_animation", "flow") in ("music", "momentum")
            and not getattr(c, "audio_error", getattr(getattr(c, "audio", None), "error", "")))


def flash_light(age, seed):
    """One flash's brightness: up at once, a second flicker, then a slow fade."""
    if age < 0.:
        return 0.
    second, fade, again = .05 + .04 * _hash(seed + 21.), .12 + .08 * _hash(seed + 23.), .35 + .45 * _hash(seed + 25.)
    return (.55 * math.exp(-age / .055) + .45 * math.exp(-age / fade)
            + (again * math.exp(-(age - second) / .07) if age > second else 0.))


@lru_cache(maxsize=8)
def _strokes(number):
    """When each stroke of a bolt comes, and how bright it is."""
    a, b, c = (_hash(number * 1.7 + k) for k in (31., 33., 35.))
    first, second = .055 + .03 * a, .06 + .05 * b
    return (0., 1.), (first, .55), (first + second, .6 + .25 * c), (first + second + .09 + .06 * a, .35)


def bolt_light(age, number):
    """The channel itself flickers from stroke to stroke."""
    return sum(light * math.exp(-(age - at) / (.030 if i < 3 else .085))
               for i, (at, light) in enumerate(_strokes(number)) if age >= at)


def bolt_glow(age, number):
    """The cloud it comes from only dips between strokes: a large area must not flicker fast."""
    return max((light * math.exp(-(age - at) / .13) for at, light in _strokes(number) if age >= at), default=0.)


# --- the bolt -----------------------------------------------------------------------------------------------------------

def _kinked(a, b, rng, rough, least):
    """A lightning channel between two points: bent at every scale, never smooth."""
    points = [np.array(a, float), np.array(b, float)]
    while np.hypot(*(points[1] - points[0])) > least:
        bent = [points[0]]
        for p, q in zip(points, points[1:]):
            d = q - p
            aside = rng.normal(0, rough) * (.62 if len(points) < 4 else 1.)
            bent += [p + d * rng.uniform(.38, .62) + np.array([-d[1], d[0]]) * aside, q]
        points = bent
    return points


@lru_cache(maxsize=6)
def bolt_lines(number, w, h, unit):
    """(points, width, light) for each channel of the numbered bolt, main channel first, in screen pixels."""
    r = np.random.default_rng(number * 7 + 21)
    size = min(1., min(w, h) / 864.)
    x, y = r.uniform(.09, .27) * w, r.uniform(6., 30.) * unit
    # Out of the top cloud near one side and down that side of the screen; some run along under the cloud instead.
    if r.random() < .3:
        end = x + r.uniform(.27, .43) * w, y + r.uniform(.06, .18) * h
    else:
        end = max(.024 * w, x + r.uniform(-.135, .08) * w), y + r.uniform(.40, .70) * h
    start = x, y
    if number % 2 == 0:
        start, end = (w - start[0], start[1]), (w - end[0], end[1])
    lines, least = [], 4. * size

    def grow(points, width, light, level):
        lines.append((points, width, light))
        if level == 3:
            return
        n, whole = len(points), np.hypot(*(points[-1] - points[0]))
        for _ in range((8, 3, 2)[level]):
            i = int(n * r.uniform(.10, .88))
            d = points[-1] - points[max(0, i - n // 4)]
            d = d / max(1., np.hypot(*d))
            turn = r.choice((-1, 1)) * r.uniform(.30, .72)
            far = whole * r.gamma(2.6, .10) * (1.1 - i / n * .5)
            if far < 14. * size:
                continue
            c, s = math.cos(turn), math.sin(turn)
            tip = points[i] + np.array([d[0] * c - d[1] * s, d[0] * s + d[1] * c]) * far
            grow(_kinked(points[i], tip, r, .15, least), width * r.uniform(.42, .62), light * r.uniform(.30, .58), level + 1)

    grow(_kinked(start, end, r, .13, least), 2. * max(.45, size), 1., 0)
    return tuple(lines)


# How wide each layer of a channel is and how much of it there is. The shade is what makes a bolt stand out on a
# white window: air darkened round the light. On a dark screen it cannot be seen.
SHADE = ((13., .07), (7.5, .13), (4.2, .26), (2.5, .42))
LIGHT = ((15., .038, (.353, .361, 1.)), (7.5, .07, (.455, .471, 1.)), (3.4, .20, (.651, .659, 1.)), (1., 1., (.965, .957, 1.)))
INK = .11, .09, .34


def _neutral(colour, tint):
    """The colour with its hue taken out as `tint` falls to 0, at the same strength."""
    most = max(colour)
    return tuple(most + (channel - most) * tint for channel in colour)


@lru_cache(maxsize=4)
def bolt_art(number, w, h, unit, rim, dpr, tint):
    """The bolt as two pictures, main channel and forks: (where, main, forks)."""
    lines = bolt_lines(number, w, h, unit)
    every = np.concatenate([np.array(points) for points, _, _ in lines])
    margin = 9. * lines[0][1] * rim
    x0, y0 = np.floor(np.maximum(every.min(0) - margin, 0.))
    x1, y1 = np.ceil(np.minimum(every.max(0) + margin, (w, h)))
    pictures = []
    for group in (lines[:1], lines[1:]):
        image = QImage(max(1, math.ceil((x1 - x0) * dpr)), max(1, math.ceil((y1 - y0) * dpr)), QImage.Format.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(dpr)
        image.fill(Qt.GlobalColor.transparent)
        p = QPainter(image)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.translate(-x0, -y0)
        paths = []
        for points, width, light in group:
            path = QPainterPath(QPointF(*points[0]))
            for point in points[1:]:
                path.lineTo(QPointF(*point))
            paths.append((path, width * rim, light))

        def stroke(wide, amount, colour):
            for path, width, light in paths:
                ink = QColor.fromRgbF(*_neutral(colour, tint), min(1., amount * light * 1.2))
                p.setPen(QPen(ink, max(width * wide, .7 / dpr), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                p.drawPath(path)
        for wide, amount in SHADE:
            stroke(wide, amount, INK)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        for wide, amount, colour in LIGHT:
            stroke(wide, amount, colour)
        p.end()
        pictures.append(image)
    return QPointF(x0, y0), pictures[0], pictures[1]


# --- the clouds ---------------------------------------------------------------------------------------------------------

def _lattice(n, cells, seed):
    """Smooth repeating noise, n points a side with `cells` knots."""
    a = np.random.default_rng(seed).random((cells,) * 3, np.float32)
    x = np.arange(n) / n * cells
    i = np.floor(x).astype(int)
    f = (x - i).astype(np.float32)
    f = f * f * f * (f * (f * 6 - 15) + 10)
    for axis in range(3):
        low, high = np.take(a, i % cells, axis), np.take(a, (i + 1) % cells, axis)
        shape = [1, 1, 1]
        shape[axis] = n
        a = low + (high - low) * f.reshape(shape)
    return a


def _billow(n, cells, seed):
    """Repeating round heads, as cumulus has: 1 at a scattered point, falling to 0 one cell away."""
    points = np.random.default_rng(seed).random((cells ** 3, 3)).astype(np.float32)
    corner = np.stack(np.meshgrid(*[np.arange(cells)] * 3, indexing="ij"), -1).reshape(-1, 3)
    points = (corner + points) * n / cells
    size, best = n / cells, np.ones((n, n, n), np.float32)
    for z, y, x in points:
        # Only this point's own neighbourhood can be nearer to it than a cell.
        near = [np.arange(math.floor(v - size), math.ceil(v + size) + 1) for v in (z, y, x)]
        square = [((axis + .5 - v) / size).astype(np.float32) ** 2 for axis, v in zip(near, (z, y, x))]
        where = np.ix_(*(axis % n for axis in near))
        best[where] = np.minimum(best[where], square[0][:, None, None] + square[1][None, :, None] + square[2][None, None, :])
    return 1. - np.sqrt(best)


@lru_cache(maxsize=1)
def cloud_noise():
    """One repeating block: broad shapes, billows, and two sizes of cauliflower."""
    n = 96
    twice = lambda block: np.tile(block, (2, 2, 2))         # the finest sizes repeat inside the block, which halves the work
    a = np.stack((_lattice(n, 3, 1) * .55 + _lattice(n, 6, 2) * .30 + _lattice(n, 12, 3) * .15,
                  _billow(n, 4, 4) * .6 + _lattice(n, 8, 5) * .4,
                  _billow(n, 6, 6) * .65 + twice(_billow(n // 2, 6, 7)) * .35,
                  _billow(n, 8, 8) * .6 + twice(_billow(n // 2, 8, 9)) * .4), -1)
    few = a[::3, ::3, ::3]
    low, high = np.percentile(few, 1, axis=(0, 1, 2)), np.percentile(few, 99, axis=(0, 1, 2))
    return (np.clip((a - low) / (high - low), 0, 1) * 255).astype(np.uint8)


FRAGMENT = """#version 330 core
out vec4 frag;
uniform vec2 uSize, uOrigin, uScale;
uniform float uTime, uUnit, uThick, uAmbient, uTint;
uniform vec4 uFlash[MOST];         // x, y, depth, light
uniform sampler3D uNoise;
const float DEPTH = 190.;
vec2 S;

vec3 tinted(vec3 c) { return mix(vec3(max(c.r, max(c.g, c.b))), c, uTint); }

float edge(vec2 p) {               // how far in from the rim, rounded in the corners
    vec2 d = min(p, S - p);
    return -60. * log(exp(-d.x / 60.) + exp(-d.y / 60.));
}

float density(vec3 q, float e, bool fine) {
    vec3 w = vec3(uTime * 7., uTime * 1.5, uTime * 5.);
    float big = texture(uNoise, (q + w) / 980.).r, mid = texture(uNoise, (q + w * 1.4) / 430.).g;
    float reach = 34. + 118. * (big - .30) + 40. * (mid - .5);
    float body = (reach - e) / 62. + (mid - .5) * .9 - .55 * pow(abs(q.z / DEPTH - .5) * 2., 3.);
    if (body < -.2) return 0.;
    if (fine) body -= (texture(uNoise, (q + w * 1.7) / 235.).b * .62 + texture(uNoise, (q + w * 2.) / 104.).a * .38) * .62 - .20;
    return clamp(body * 1.6, 0., 1.);
}

void main() {
    S = uSize / uUnit;
    vec2 p = (uOrigin + gl_FragCoord.xy / uScale) / uUnit;
    float e = edge(p);
    const int N = 15;
    float thick = DEPTH / float(N);
    float jitter = .28 + .44 * fract(52.9829189 * fract(dot(gl_FragCoord.xy, vec2(.06711056, .00583715))));
    float T = 1.;
    vec3 L = vec3(0.);
    for (int i = 0; i < N && e < REACH; i++) {
        vec3 q = vec3(p, (float(i) + jitter) * thick);
        float d = density(q, e, true);
        if (d < .004) continue;
        // The little light there is at night comes from above.
        float up = density(q + vec3(-16., -34., -14.), edge(max(p + vec2(-16., -34.), vec2(2.))), false);
        vec3 s = tinted(vec3(.125, .142, .185)) * (uAmbient * (.26 + 1.25 * exp(-up * 2.6)));
        for (int k = 0; k < MOST; k++) {
            if (uFlash[k].w < .004) continue;
            vec3 v = uFlash[k].xyz - q;
            float r = length(v);
            v /= r;
            float fall = uFlash[k].w / (1. + pow(r / 120., 2.)) * exp(-r / 420.);
            if (fall < .012) continue;
            // What the light has to come through on its way here.
            float o = density(q + v * 20., edge(p + v.xy * 20.), false) * 20. + density(q + v * 52., edge(p + v.xy * 52.), false) * 34.;
            float lit = fall * (exp(-o * .030) * .80 + .20 * exp(-o * .008));
            s += tinted(mix(vec3(.58, .56, 1.), vec3(.96, .94, 1.), clamp(lit * 1.1, 0., 1.))) * lit * 2.6;
        }
        float a = 1. - exp(-d * .040 * uThick * thick);
        L += T * a * s;
        T *= 1. - a;
        if (T < .012) break;
    }
    // What the flashes throw on the clear screen beside them, gone by the end of the strip.
    float thrown = 0.;
    for (int k = 0; k < MOST; k++) thrown += uFlash[k].w * .05 * exp(-length(p - uFlash[k].xy) / 190.);
    vec2 in_ = min(p, S - p);
    thrown *= 1. - smoothstep(.45 * REACH, REACH, min(in_.x, in_.y));
    vec3 c = 1. - exp(-(L + T * tinted(vec3(.55, .56, 1.)) * thrown) * 1.25);
    frag = vec4(c, max(1. - T, max(c.r, max(c.g, c.b))));
}""".replace("MOST", str(FLASHES)).replace("REACH", str(REACH))


class StormRenderer(FieldRenderer):
    """The clouds on the GPU, sharing the light field's context handling, read back and fallback."""

    label = "Halo storm"
    fragment = FRAGMENT

    def __init__(self):
        self._clouds = None
        super().__init__()

    def _draw(self, light, sx, sy, blocks):
        self._vao.bind()
        program = self._program
        program.bind()
        program.setUniformValue("uSize", QVector2D(light["w"], light["h"]))
        program.setUniformValue("uScale", QVector2D(sx, sy))
        for name, key in (("uTime", "clock"), ("uUnit", "unit"), ("uThick", "thick"), ("uAmbient", "ambient"), ("uTint", "tint")):
            program.setUniformValue1f(name, float(light[key]))
        flashes = light["flashes"] + [(0., 0., 0., 0.)] * (FLASHES - len(light["flashes"]))
        for i, flash in enumerate(flashes):
            program.setUniformValue(f"uFlash[{i}]", QVector4D(*map(float, flash)))
        program.setUniformValue1i("uNoise", 0)
        images = self._passes(sx, sy, blocks, self._volume())
        program.release()
        self._vao.release()
        return images

    def _volume(self):
        if self._clouds is None:
            noise = cloud_noise()
            texture = QOpenGLTexture(QOpenGLTexture.Target.Target3D)
            texture.setFormat(QOpenGLTexture.TextureFormat.RGBA8_UNorm)
            texture.setSize(*noise.shape[2::-1])
            texture.allocateStorage(QOpenGLTexture.PixelFormat.RGBA, QOpenGLTexture.PixelType.UInt8)
            texture.setData(QOpenGLTexture.PixelFormat.RGBA, QOpenGLTexture.PixelType.UInt8, noise.tobytes())
            texture.setMinMagFilters(QOpenGLTexture.Filter.Linear, QOpenGLTexture.Filter.Linear)
            texture.setWrapMode(QOpenGLTexture.WrapMode.Repeat)
            self._clouds = texture
        return self._clouds

    def _free(self):
        super()._free()
        if self._clouds is not None:
            self._clouds.destroy()

    def release(self):
        super().release()
        self._clouds = None


_shared = None


def shared_storm_renderer():
    """The one GPU renderer, created on first use; None outside a running Qt application."""
    global _shared
    if _shared is None:
        if QGuiApplication.instance() is None:
            return None
        _shared = StormRenderer()
    return _shared


def shutdown_storm_renderer():
    """Close and forget the shared GPU renderer, if there is one."""
    global _shared
    renderer, _shared = _shared, None
    if renderer is not None:
        renderer.close()


# --- flatter clouds in NumPy --------------------------------------------------------------------------------------------

_FLAT = 384


@lru_cache(maxsize=1)
def _flat_noise():
    """One slice of the cloud block, four times finer, so the nearest value is smooth enough."""
    sheet = cloud_noise()[37].astype(np.float32) / 255.
    n = len(sheet)
    at = np.arange(_FLAT) * n / _FLAT
    i = at.astype(int)
    f = (at - i).astype(np.float32)
    rows = sheet[i] * (1. - f)[:, None, None] + sheet[(i + 1) % n] * f[:, None, None]
    both = rows[:, i] * (1. - f)[None, :, None] + rows[:, (i + 1) % n] * f[None, :, None]
    return tuple(np.ascontiguousarray(both[..., k]) for k in range(4))


def _flat_density(x, y, size, clock):
    """How thick the cloud is at each place of a grid, 0 to 1, in one layer."""
    def noise(channel, period, speed):
        i = ((x + clock * 7. * speed) * (_FLAT / period)).astype(np.int32) % _FLAT
        j = ((y + clock * 1.5 * speed) * (_FLAT / period)).astype(np.int32) % _FLAT
        return _flat_noise()[channel][j[:, None], i[None, :]]
    near_x, near_y = np.minimum(x, size[0] - x), np.minimum(y, size[1] - y)
    e = -60. * np.log(np.exp(-near_x / 60.)[None, :] + np.exp(-near_y / 60.)[:, None])
    # The layer boils as well as drifts: broad shapes from two sheets sliding apart.
    big = .5 * (noise(0, 980., 1.) + noise(0, 860., -.6))
    mid = noise(1, 430., 1.4)
    body = (34. + 118. * (big - .30) + 40. * (mid - .5) - e) / 62. + (mid - .5) * .9
    body -= (noise(2, 235., 1.7) * .62 + noise(3, 104., 2.) * .38) * .62 - .20
    return np.clip(body * 1.2 + .06, 0., 1.)


def _cpu_images(light, sx, sy, blocks):
    unit, size, clock = light["unit"], (light["w"] / light["unit"], light["h"] / light["unit"]), light["clock"]
    neutral = lambda colour: np.array(_neutral(colour, light["tint"]), np.float32)
    dim, pale, white, air = map(neutral, ((.125, .142, .185), (.58, .56, 1.), (.96, .94, 1.), (.55, .56, 1.)))
    images = []
    for c0, c1, r0, r1 in blocks:
        x = (np.arange(c0, c1, dtype=np.float32) + .5) / sx / unit
        y = (np.arange(r0, r1, dtype=np.float32) + .5) / sy / unit
        thick = _flat_density(x, y, size, clock)
        above = _flat_density(x - 16., np.maximum(y - 34., 2.), size, clock)
        cover = 1. - np.exp(-thick * 5.2 * light["thick"])
        rgb = dim * (light["ambient"] * (.26 + 1.25 * np.exp(-above * 2.6)))[..., None]
        lit = np.zeros_like(thick)
        thrown = np.zeros_like(thick)
        for fx, fy, _, amount in light["flashes"]:
            r2 = (x[None, :] - fx) ** 2 + (y[:, None] - fy) ** 2
            r = np.sqrt(r2 + 70. ** 2)      # the light stands behind the layer
            lit += amount / (1. + (r / 120.) ** 2) * np.exp(-r / 420.)
            thrown += amount * .05 * np.exp(-np.sqrt(r2) / 190.)
        lit *= .30 + .62 * np.exp(-1.5 * thick)
        near = np.minimum(np.minimum(x, size[0] - x)[None, :], np.minimum(y, size[1] - y)[:, None])
        t = np.clip((near / REACH - .45) / .55, 0., 1.)
        thrown *= 1. - t * t * (3. - 2. * t)
        rgb = rgb + (pale + (white - pale) * np.clip(lit * 1.1, 0., 1.)[..., None]) * (lit * 2.6)[..., None]
        rgb = 1. - np.exp(-1.25 * (rgb * cover[..., None] + air * (thrown * (1. - cover))[..., None]))
        pixels = np.empty((len(y), len(x), 4), np.uint8)
        pixels[..., :3] = np.rint(rgb[..., ::-1] * 255)
        pixels[..., 3] = np.rint(np.maximum(cover, rgb.max(axis=2)) * 255)
        images.append((QImage(pixels.data, len(x), len(y), len(x) * 4, QImage.Format.Format_ARGB32_Premultiplied), pixels))
    return images


# --- painting -----------------------------------------------------------------------------------------------------------

def _inside(at, inward, size):
    """A point in the cloud a share of the way round the rim, clockwise from the top left."""
    w, h = size
    along = at % 1. * 2. * (w + h)
    for side, place in ((w, lambda s: (s, inward)), (h, lambda s: (w - inward, s)), (w, lambda s: (w - s, h - inward)), (h, lambda s: (inward, h - s))):
        if along < side:
            return place(along)
        along -= side
    return inward, inward


def _light(w, h, c, phase, beat, music, intensity):
    """Everything one frame needs, or None when the palette gives no light."""
    a = _light_colour(getattr(c, "halo_primary", c.primary), getattr(c, "primary_brightness", 100))
    b = _light_colour(getattr(c, "halo_secondary", c.secondary), getattr(c, "secondary_brightness", 100))
    energy = min(1., float(max(a.max(), b.max())) / LIGHT_FLOOR)
    if energy <= 1e-6:
        return None
    colourful = max(float((v.max() - v.min()) / max(v.max(), 1e-6)) for v in (a, b))
    band = max(4., min(float(getattr(c, "glow_width", 40)), min(w, h) / 2))
    unit = min(band * UNIT, MOST_REACH * min(w, h) / REACH)
    size = w / unit, h / unit
    held = getattr(c, "halo_animation", "flow") == "still" or getattr(c, "reduced_motion", False)
    weather = None if held else getattr(c, "weather", None)
    flashes, bolts = [], []
    if weather is not None:
        clock = weather.time
        for flash in weather.flashes:
            shine = flash.light * flash_light(weather.now - flash.born, flash.seed)
            flashes.append((*_inside(flash.at, flash.inward, size), flash.deep, shine))
        for bolt in weather.bolts:
            age = weather.now - bolt.born
            bolts.append((bolt.number, bolt_light(age, bolt.number)))
            x, y = bolt_lines(bolt.number, w, h, unit)[0][0][0]
            flashes.append((x / unit, y / unit, 105., 1.23 * bolt_glow(age, bolt.number)))
    else:
        # A still picture, or a small preview without a storm of its own: slow light in the clouds and never a bolt.
        seconds = 0. if held else float(getattr(c, "motion_time", 0.) or 0.)
        clock = seconds * water_rate(c) if seconds else phase * _LOOP_SECONDS
        places = [(size[0] * u, size[1] * v) for u, v in ((.5, .03), (.97, .5), (.45, .97), (.03, .4))]
        for i, place in enumerate(places):
            own = .34 * (.5 + .5 * math.sin(clock * (.31 + .07 * i) + 1.9 * i)) ** 2
            flashes.append((*place, 100., 1.05 * beat if music else own))
    gain = 2.6 * energy * intensity / NORMAL
    flashes = sorted(((x, y, deep, shine * gain) for x, y, deep, shine in flashes if shine > .003), key=lambda f: -f[3])[:FLASHES]
    opacity = max(0., min(1., getattr(c, "glow_opacity", 65) / 100))
    return dict(w=w, h=h, unit=unit, clock=clock + 40., flashes=flashes, bolts=bolts, energy=energy,
                tint=max(0., min(1., colourful / .25)), ambient=energy * math.sqrt(intensity / NORMAL),
                thick=.25 + .75 * opacity / NORMAL_OPACITY, rim=max(.34, min(12., float(getattr(c, "rim_width", 3))) / 3.),
                next=weather.bolted + 1 if weather is not None else None)


def paint_storm(p, w, h, c, phase=0., beat=0., music=False, strength=1., intensity=1.):
    """Draw Storm with the shared phase, beat and strength; intensity is the strength before the beat dims it."""
    if strength <= 0 or intensity <= 0 or min(w, h) < 4:
        return
    w, h = float(w), float(h)
    light = _light(w, h, c, phase, beat if music else 0., bool(music), intensity)
    if light is None:
        return
    unit, dpr = light["unit"], max(1., p.device().devicePixelRatioF())
    p.save()
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    # The clouds are solid at everyday intensities. Momentum's push lifts them the last few percent, as every light.
    solid = min(1., 2. * intensity) * min(1., 2. * light["energy"])
    if getattr(c, "halo_animation", "flow") == "momentum":
        solid *= min(1., strength / intensity)
    base = p.opacity() * solid
    # The bolts go first: the near cloud hides where one starts.
    art = lambda number: bolt_art(number, w, h, unit, light["rim"], dpr, round(light["tint"], 2))
    alight = False
    for number, shine in light["bolts"]:
        alight = True
        if shine > .05:
            where, main, forks = art(number)
            shine = min(1., (1.2 * shine) ** .8 * min(1., light["energy"] * intensity / NORMAL + .2))
            p.setOpacity(base * shine)
            p.drawImage(where, main)
            p.setOpacity(base * shine * (1. if shine > .8 else .55))      # later strokes use the main channel
            p.drawImage(where, forks)
    if light["next"] is not None and not alight:
        art(light["next"])              # drawn while nothing happens, so a strike never waits for it
    p.setOpacity(base)
    depth = min(REACH * unit, min(w, h) / 2)
    images = None
    renderer = shared_storm_renderer()
    if renderer is not None and renderer.available:
        sx, sy, blocks = strip_layout(w, h, depth, min(dpr, 1. / (CELL * unit)) * renderer.budget.scale)
        started = time.perf_counter()
        images = renderer.render(light, sx, sy, blocks)
        if images is not None:
            renderer.budget.record((time.perf_counter() - started) * 1000)
    if images is None:
        area = 2 * w * depth + 2 * max(0., h - 2 * depth) * depth
        sx, sy, blocks = strip_layout(w, h, depth, min(dpr, 1. / (CELL * unit), math.sqrt(CPU_PIXELS / area)))
        images = _cpu_images(light, sx, sy, blocks)
    for (c0, c1, r0, r1), (image, _) in zip(blocks, images):
        p.drawImage(QRectF(c0 / sx, r0 / sy, (c1 - c0) / sx, (r1 - r0) / sy), image)
    p.restore()
