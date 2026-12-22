"""Liquid: a body of water held to the screen edge, as one height along the rim.

The surface is a sum of slow waves that obey water's own rule (long waves run
faster than short ones), drops that hang from the top edge, beads that slide
down the sides and a pool that sloshes along the bottom. It keeps its own calm
clock: a beat never makes the water run faster, it pushes energy in, and the
water heaves, throws a few ripples and settles again.
"""
from collections import deque
from functools import lru_cache
import math
from typing import NamedTuple

import numpy as np

from .palette import envelope


_TAU = math.tau
SAMPLES = 1024        # heights around the rim; both renderers interpolate between them
SWELL_SPEED = 46.     # pixels a second for a wave REFERENCE pixels long
REFERENCE = 760.
WAVES = (             # wavelength in pixels, height in glow spreads, direction
    (1500., .085, 1), (980., .078, -1), (640., .066, 1), (430., .042, -1), (270., .020, 1))
HIT = .45             # an accent must rise past this to disturb the water
HIT_GAP = .8          # shortest time between two disturbances, so a steady kick doesn't churn the water
HEAVE_ATTACK, HEAVE_RELEASE = .16, 1.1
RIPPLE_LIFE = 3.4     # seconds until a ripple is gone
RIPPLE_SPEED = 95.    # pixels a second along the rim, each way
RIPPLES = 5           # disturbances remembered at once
SOURCES = 5           # places around the rim each beat touches
LOWEST, KNEE, HIGHEST = .1, .52, .8   # in glow spreads; swells flatten between the last two


class Ripple(NamedTuple):
    born: float
    seed: float
    strength: float


class Tide:
    """Liquid's clock and inertia: what the music has put into the water so far."""

    def __init__(self):
        self.time = 0.
        self.reset()

    def reset(self):
        self.heave = 0.
        self.ripples = deque(maxlen=RIPPLES)
        self._previous = 0.
        self._since_hit = math.inf
        self._hits = 0

    def step(self, elapsed, rate=1., accent=0.):
        """Advance by elapsed seconds at the motion speed; accent is the detector's hit, 0 to 1."""
        elapsed, accent = max(0., float(elapsed)), max(0., min(1., float(accent)))
        # Ripples age on the same clock as the waves, so a slower motion speed slows all of it.
        self.time += elapsed * max(0., float(rate))
        self._since_hit += elapsed
        if accent > HIT >= self._previous and self._since_hit >= HIT_GAP:
            self._since_hit = 0.
            self._hits += 1
            self.ripples.append(Ripple(self.time, self._hits * 7.31, accent))
        self._previous = accent
        self.heave = envelope(self.heave, accent, elapsed, attack=HEAVE_ATTACK, release=HEAVE_RELEASE)


def _hash(x):
    value = math.sin(x * 127.1 + 3.7) * 43758.5453
    return value - math.floor(value)


def _smooth(value):
    value = np.clip(value, 0., 1.)
    return value * value * (3. - 2. * value)


@lru_cache(maxsize=8)
def _rim(w, h):
    """Where each sample sits: distance along the rim, and how much it belongs to each edge."""
    r = min(16., min(w, h) / 4)
    wide, high, arc = w - 2 * r, h - 2 * r, math.pi * r / 2
    length = 2 * (wide + high) + 4 * arc
    along = (np.arange(SAMPLES, dtype=np.float32) + .5) / SAMPLES * length
    soft = min(w, h) * .12

    def edge(start, size):
        # Distance outside this edge's own stretch of rim, the short way round.
        centre = start + size / 2
        outside = np.abs((along - centre + length / 2) % length - length / 2) - size / 2
        return _smooth(.5 - outside / soft).astype(np.float32)
    starts = dict(top=(0., wide), right=(wide + arc, high), bottom=(wide + high + 2 * arc, wide),
                  left=(2 * wide + high + 3 * arc, high))
    edges = {name: edge(*span) for name, span in starts.items()}
    return length, along, starts, edges


def _gap(along, place, length):
    """Signed distance along the rim from a place, the short way round."""
    return (along - place + length / 2) % length - length / 2


def _waves(along, length, time):
    """Long slow swells running both ways, higher in some stretches than others."""
    total = np.zeros_like(along)
    u = along / length
    for i, (wavelength, height, way) in enumerate(WAVES):
        # Whole waves only, so the surface joins up where the rim closes.
        count = max(2 + i, round(length / wavelength))
        real = length / count
        speed = SWELL_SPEED * math.sqrt(min(real, wavelength) / REFERENCE)
        turn = _TAU * (count * u - (way * speed * time / real) % 1. + _hash(i + 1.3))
        # Groups: a wave train swells and calms as it goes, as open water does.
        group = .68 + .32 * np.sin(_TAU * ((1 + i % 3) * u + way * time * .011 + _hash(i + 4.1)))
        total += height * group * np.sin(turn)
    # Crests stand rounder and taller than the troughs are deep: surface tension, not a plain sine.
    return total + .5 * np.maximum(total, 0.) ** 2 / .1


def _hanging(along, length, starts, edges, time, unit):
    """Drops that gather on the top edge, hang, and draw back up."""
    start, size = starts["top"]
    count = max(2, round(size / 430.))
    total = np.zeros_like(along)
    for i in range(count):
        period = 9. + 5. * _hash(i + 11.)
        cycle = time / period + _hash(i + 12.)
        turn, age = math.floor(cycle), cycle % 1.
        # Each time a drop gathers in a slightly different place.
        place = start + size * (i + .5 + .7 * (_hash(i * 3.1 + turn * .77) - .5)) / count
        # It gathers slowly, then lets go and bobs once as the surface takes it back.
        grown = age / .72
        weight = float(_smooth(grown)) if grown < 1. else math.exp(-(grown - 1.) * 9.) * math.cos((grown - 1.) * 16.)
        span = unit * (30. + 16. * _hash(i + 13.)) * (1.15 - .3 * max(0., weight))
        total += (.17 + .13 * _hash(i + 14.)) * weight * np.exp(-.5 * (_gap(along, place, length) / span) ** 2)
    return total * edges["top"]


def _sliding(along, length, starts, edges, time, unit):
    """Beads that creep down both sides; bigger ones slide faster."""
    total = np.zeros_like(along)
    for side, down in (("right", 1), ("left", -1)):
        start, size = starts[side]
        count = max(1, round(size / 360.))
        for i in range(count):
            seed = i * 2.3 + (50. if side == "left" else 0.)
            height = .12 + .13 * _hash(seed + 21.)
            travelled = (time * (16. + 90. * height) / size + _hash(seed + 22.)) % 1.
            place = start + size * (travelled if down > 0 else 1. - travelled)
            gap = _gap(along, place, length) * down
            # Rounder ahead, with a tail thinning out behind.
            span = np.where(gap > 0, unit * 20., unit * 62.)
            fade = min(1., travelled / .15, (1. - travelled) / .12)
            total += height * fade * np.exp(-.5 * (gap / span) ** 2)
    return total * np.maximum(edges["left"], edges["right"])


def _slosh(along, length, starts, edges, time, heave):
    """The pool along the bottom rocks from side to side."""
    start, size = starts["bottom"]
    across = np.clip((along - start) / size, 0., 1.)
    rock = (.06 * np.cos(math.pi * across) * math.sin(time * .62)
            + .035 * np.cos(2 * math.pi * across) * math.sin(time * .87 + 1.))
    return (.05 + rock * (1. + .8 * heave)) * edges["bottom"]


def _ripples(along, length, time, ripples):
    """What beats leave behind: packets of short waves spreading out and dying away."""
    total = np.zeros_like(along)
    for ripple in ripples:
        age = time - ripple.born
        if not 0. <= age < RIPPLE_LIFE:
            continue
        rise = float(_smooth(age / .45))
        height = .11 * ripple.strength * rise * math.exp(-age * 1.15)
        spread = 34. + 34. * age      # a packet widens as its waves part company
        for k in range(SOURCES):
            place = length * (k + .8 * _hash(ripple.seed + k * 1.7)) / SOURCES
            # Distance with a rounded middle: water has no crease where a ripple starts.
            ahead = np.sqrt(_gap(along, place, length) ** 2 + 45. ** 2) - 45. - RIPPLE_SPEED * age
            total += (height * (.6 + .4 * _hash(ripple.seed + k + 31.))
                      * np.exp(-.5 * (ahead / spread) ** 2) * np.cos(ahead / (22. + 5. * age)))
    return total


def _limit(height):
    """Swells flatten as they near the glow spread, so the water never leaves its band."""
    room = HIGHEST - KNEE
    over = np.maximum(height - KNEE, 0.)
    return np.maximum(np.where(height > KNEE, KNEE + room * (1. - np.exp(-over / room)), height), LOWEST)


def surface(w, h, band, time, heave=0., ripples=()):
    """(height, slope) in pixels and pixels per pixel at SAMPLES places round the rim, clockwise from the top left."""
    length, along, starts, edges = _rim(w, h)
    unit = math.sqrt(band / 40.)
    height = (.29 + .09 * heave + _waves(along, length, time) * (1. + .55 * heave)
              + _hanging(along, length, starts, edges, time, unit)
              + _sliding(along, length, starts, edges, time, unit)
              + _slosh(along, length, starts, edges, time, heave)
              + _ripples(along, length, time, ripples))
    height = (_limit(height) * band).astype(np.float32)
    slope = (np.roll(height, -1) - np.roll(height, 1)) / (2. * length / SAMPLES)
    return height, slope.astype(np.float32)


def inks(time):
    """Where along the two-colour palette each sample sits: the colours drift and swirl like ink in water."""
    u = (np.arange(SAMPLES, dtype=np.float32) + .5) / SAMPLES
    return (2. * u + .07 * np.sin(_TAU * (3 * u + .021 * time)) + .05 * np.sin(_TAU * (5 * u - .027 * time + .3))
            + .009 * time)


def water_rate(c):
    """How fast the water's clock runs: the motion speed alone, whatever the music does."""
    animation = getattr(c, "halo_animation", "flow")
    return 0. if animation == "still" else getattr(c, "motion_speed", 45) / 45 * (.18 if animation == "idle" else 1.)


def web_time(time):
    """The small waves' clock, wrapped where all their rates (multiples of .05) come round together."""
    return time % (_TAU / .05)


def tide_of(c, phase, loop_seconds):
    """(time, heave, ripples) for a controller; previews without a tide run on their own animation clock."""
    if getattr(c, "halo_animation", "flow") == "still" or getattr(c, "reduced_motion", False):
        # Held at the shared phase, as the other lights are: a resting surface, not a flat one.
        return phase * loop_seconds, 0., ()
    tide = getattr(c, "tide", None)
    if tide is not None:
        return tide.time, tide.heave, tuple(tide.ripples)
    seconds = float(getattr(c, "motion_time", 0.) or 0.)
    return (seconds * water_rate(c) if seconds else phase * loop_seconds), 0., ()
