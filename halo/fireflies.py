"""Fireflies: a loose swarm along the screen edge that gathers and flashes together on the beat.

Made after photographs and field measurements of real ones. Between bursts each
firefly wanders in slow loops and glows in its own time; near ones are large and
soft, far ones are points. Then they draw into clusters and flash as one, about
eight flashes to a burst, and let go again, as Photinus carolinus does. With
audio every flash is a beat of the song; without it the swarm keeps its own time.

Everything is a small sprite drawn at a new place, so a frame needs no shader.
"""
from collections import deque
from functools import lru_cache
import math
from typing import NamedTuple

import numpy as np
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from .mode_catalog import Mode
from .palette import envelope


FIREFLY_HALO_MODES = (
    Mode("fireflies", "Fireflies",
         "Tiny lights drift around the edge on their own, then gather and pulse together on the beat."),
)
FIREFLY_HALO_IDS = frozenset(spec[0] for spec in FIREFLY_HALO_MODES)

_TAU = math.tau
_RADIUS = 16.
LOOP_SECONDS = 26.28        # one phase loop at the default motion speed
SPACING, FEWEST, MOST = 40., 34, 190     # pixels of rim to each firefly
CLUSTER_SPACING = 620.      # pixels of rim to each place they gather at
PULL = .95                  # how completely a gathering draws them in
HIT = .7                    # an accent must rise past this to be a beat: in soft music, single notes reach about .6
HIT_GAP = .42               # shortest time between two flashes: under three a second, which is safe to look at
BURST, WANDER = 8, 8        # beats gathered, then beats apart
HELD = 2.6                  # seconds without a beat before a gathering lets go
FLASH_RISE, FLASH_FALL = .07, .36
FLASH_SECONDS = 2.4         # until a flash has died away
OWN_CYCLE, OWN_BEAT = 17., .95           # without music: seconds from burst to burst, and between flashes
GLIMMER = .82               # brightest a firefly glows by itself, beside a flash
EDGE_REST, EDGE_LIGHT = .12, .40         # the screen edge between flashes, and what the swarm throws on it
_TABLE = 256                # places round the rim where the light on the edge is worked out


class Flash(NamedTuple):
    age: float
    strength: float
    seed: float


class Swarm:
    """What the swarm remembers of the music: its calm clock, the last beats and how closely it has gathered."""

    def __init__(self):
        self.time = 0.
        self.reset()

    def reset(self):
        self.gather = 0.
        self.flashes = deque(maxlen=5)
        self._previous = 0.
        self._since = math.inf
        self._beats = 0

    def step(self, elapsed, rate=1., accent=0.):
        """Advance by elapsed seconds at the motion speed; accent is the detector's hit, 0 to 1."""
        elapsed, accent = max(0., float(elapsed)), max(0., min(1., float(accent)))
        self.time += elapsed * max(0., float(rate))
        self._since += elapsed
        self.flashes = deque((flash._replace(age=flash.age + elapsed) for flash in self.flashes
                              if flash.age + elapsed < FLASH_SECONDS), maxlen=5)
        # Soon after a beat only a hard hit is another one; a weaker note between two beats is let go by.
        enough = HIT + (.97 - HIT) * math.exp(-max(0., self._since - HIT_GAP) / .3)
        if accent > enough and self._previous <= HIT and self._since >= HIT_GAP:
            if self._since > HELD:
                self._beats = 0      # music that comes back after a silence starts with a gathering
            self._since = 0.
            self._beats += 1
            self.flashes.append(Flash(0., accent, self._beats * 3.7))
        self._previous = accent
        together = self._since < HELD and 0 < (self._beats - 1) % (BURST + WANDER) + 1 <= BURST
        self.gather = envelope(self.gather, float(together), elapsed, attack=1.5, release=1.8)


def _smooth(value):
    value = np.clip(value, 0., 1.)
    return value * value * (3. - 2. * value)


def own_time(time):
    """(gather, flashes) of a swarm with no music to follow: a burst, then a while apart."""
    local = (time + 2.) % OWN_CYCLE - 5.     # the burst starts five seconds in
    burst = OWN_BEAT * (BURST - 1)
    gather = float(_smooth((local + 2.2) / 2.8) * (1. - _smooth((local - burst - .4) / 3.4)))
    turn = math.floor((time + 2.) / OWN_CYCLE)
    flashes = tuple(Flash(local - i * OWN_BEAT, .9, turn * 5.3 + i * 3.7) for i in range(BURST)
                    if 0. <= local - i * OWN_BEAT < FLASH_SECONDS)
    return gather, flashes


def firefly_rate(c):
    """How fast the swarm's clock runs: the motion speed alone, whatever the music does."""
    animation = getattr(c, "halo_animation", "flow")
    return 0. if animation == "still" else getattr(c, "motion_speed", 45) / 45 * (.18 if animation == "idle" else 1.)


def swarm_of(c, phase):
    """(time, gather, flashes) for a controller; previews without a swarm run on their own animation clock."""
    animation = getattr(c, "halo_animation", "flow")
    swarm = getattr(c, "swarm", None)
    if animation == "still" or getattr(c, "reduced_motion", False):
        time = phase * LOOP_SECONDS
    elif swarm is not None:
        time = swarm.time
        error = getattr(c, "audio_error", getattr(getattr(c, "audio", None), "error", ""))
        if animation in ("music", "momentum") and not error:
            return time, swarm.gather, tuple(swarm.flashes)
    else:
        seconds = float(getattr(c, "motion_time", 0.) or 0.)
        time = seconds * firefly_rate(c) if seconds else phase * LOOP_SECONDS
    return (time, *own_time(time))


@lru_cache(maxsize=8)
def _flies(count):
    """Each firefly's own habits: where it lives, how it loops, how near it is and when it glows."""
    rng = np.random.default_rng(23)
    u = lambda low=0., high=1.: rng.uniform(low, high, count)
    # Nearness as a camera sees a field of them: most are far points, a few are close, large and soft.
    size = np.minimum(.62 * (1. - .97 * u()) ** -.38, 1.7)
    return dict(
        home=(np.arange(count) + u()) / count, size=size,
        drift=u(3., 11.) * rng.choice((-1., 1.), count) * (.6 + .4 * size),
        loop=u(12., 30.) * (.7 + .3 * size), loop_rate=_TAU / u(5.5, 12.), loop_at=u(0., _TAU),
        roam=u(30., 80.), roam_rate=_TAU / u(17., 39.), roam_at=u(0., _TAU),
        depth=rng.beta(1.7, 2., count), bob=u(.10, .24), dip=u(.04, .12), dip_rate=_TAU / u(3.1, 6.7), dip_at=u(0., _TAU),
        glow_rate=_TAU / u(3.6, 8.5), glow_at=u(0., _TAU), glow_most=u(.55, 1.),
        late=u(0., .09), pick=u())


def _perimeter(w, h):
    r = min(_RADIUS, min(w, h) / 4)
    return r, 2 * (w + h - 4 * r) + _TAU * r


def _place(along, depth, w, h):
    """Screen position of a distance round the rim (clockwise from the top left) and a depth into the screen."""
    r, length = _perimeter(w, h)
    wide, high, arc = w - 2 * r, h - 2 * r, math.pi * r / 2
    along = along % length
    x, y = np.empty_like(along), np.empty_like(along)
    start = 0.
    # Each edge and the corner after it: where it begins, which way it runs and which way is inward.
    for size, corner, run, inward in ((wide, (r, r), (1, 0), (0, 1)), (high, (w - r, r), (0, 1), (-1, 0)),
                                      (wide, (w - r, h - r), (-1, 0), (0, -1)), (high, (r, h - r), (0, -1), (1, 0))):
        here = along - start
        edge = (here >= 0) & (here < size)
        turn = (here >= size) & (here < size + arc)
        x[edge] = corner[0] + run[0] * here[edge] + inward[0] * (depth[edge] - r)
        y[edge] = corner[1] + run[1] * here[edge] + inward[1] * (depth[edge] - r)
        angle = (here[turn] - size) / r
        out = r - depth[turn]
        x[turn] = corner[0] + run[0] * size + out * (np.sin(angle) * run[0] - np.cos(angle) * inward[0])
        y[turn] = corner[1] + run[1] * size + out * (np.sin(angle) * run[1] - np.cos(angle) * inward[1])
        start += size + arc
    return x, y


def fireflies(w, h, band, time, gather=0., flashes=(), rim=3.):
    """Every firefly now: along the rim, depth, radius of its light, brightness 0 to 1, and its flash alone."""
    _, length = _perimeter(w, h)
    flies = _flies(max(FEWEST, min(MOST, round(length / SPACING))))
    unit = max(.5, min(1.7, math.sqrt(band / 40.)))
    flash = np.zeros_like(flies["home"])
    for one in flashes:
        age = one.age - flies["late"]
        shape = _smooth(age / FLASH_RISE) * np.exp(-np.maximum(age - FLASH_RISE, 0.) / FLASH_FALL)
        # Gathered, all of them answer a beat. Apart, a different few do each time.
        chosen = (flies["pick"] + one.seed * .618) % 1.
        answer = _smooth((.32 + .9 * gather - chosen) / .12)
        flash = np.maximum(flash, one.strength * shape * answer)
    glow = flies["glow_most"] * (.5 + .5 * np.sin(flies["glow_rate"] * time + flies["glow_at"]))
    own = (.22 + (GLIMMER - .22) * glow) * (1. - .55 * gather)
    level = 1. - (1. - own) * (1. - flash)

    along = (flies["home"] * length + flies["drift"] * time * unit
             + flies["roam"] * unit * np.sin(flies["roam_rate"] * time + flies["roam_at"]))
    # The gathering squeezes the rim toward a few places, unevenly spaced and slowly moving on.
    places = max(3, round(length / CLUSTER_SPACING))
    around = along / length
    turn = _TAU * places * (around + .22 / places * np.sin(_TAU * (3 * around + .13)) - time * .0006)
    for _ in range(3):       # each time over brings in more of the stragglers
        turn = turn - PULL * np.sin(turn)
    closer = turn / _TAU / places - .22 / places * np.sin(_TAU * (3 * around + .13)) + time * .0006
    near = float(_smooth(gather)) * (.96 + .04 * flash)     # each flash tugs them a little closer
    along = (closer * near + around * (1. - near)) * length
    circle = flies["loop_rate"] * time + flies["loop_at"]
    along = along + flies["loop"] * unit * (1. - .2 * gather) * np.cos(circle)

    radius = np.minimum(13. * unit * flies["size"] * (.55 + .45 * rim / 3.) * (.88 + .22 * flash), .46 * band)
    into = flies["depth"] + (.42 - flies["depth"]) * .5 * gather
    into = into + flies["bob"] * np.sin(circle) + flies["dip"] * np.sin(flies["dip_rate"] * time + flies["dip_at"])
    nearest = np.minimum(.32 * radius, .2 * band)
    depth = nearest + (band - radius - nearest) * (.5 + .5 * np.tanh(2.2 * (into - .5)))
    return along % length, depth, radius, level, flash


def _palette_amount(coordinate, proportion, softness=.10):
    """Share of the second colour round the rim; all of one colour when the mix says so."""
    if proportion <= 0:
        return np.ones_like(coordinate)
    if proportion >= 1:
        return np.zeros_like(coordinate)
    coordinate = coordinate % 1.
    transition = min(softness, proportion, 1. - proportion)
    return _smooth((np.minimum(coordinate, 1. - coordinate) - proportion * .5) / transition + .5)


def _light_colour(colour, brightness):
    """Light energy as the other halo modes read a colour: black makes none."""
    red, green, blue, alpha = QColor(colour).getRgbF()
    level = max(0., min(1., brightness / 100)) * alpha
    return tuple(channel * level for channel in (red, green, blue))


SHARP, SOFT = 0, 1
NEAR = .34                  # radius, in glow spreads, past which a firefly is out of focus


@lru_cache(maxsize=24)
def _sprite(colour, look, size, opacity):
    """One firefly's light at full brightness: a white-hot lantern in a coloured glow. Near ones are out of focus."""
    axis = (np.arange(size, dtype=np.float32) + .5) / size * 2. - 1.
    far = np.hypot(axis[None, :], axis[:, None])
    away = np.clip(1. - far, 0., 1.)
    if look == SHARP:
        lamp, body = np.exp(-(far / .15) ** 2), np.exp(-(far / .23) ** 2)
        glow = .62 * np.exp(-far * 3.4)
    else:
        # A lens spreads a near point into a wide soft light with no hard middle.
        lamp, body = .8 * np.exp(-(far / .17) ** 2), .74 * np.exp(-(far / .36) ** 2.4)
        glow = .5 * np.exp(-far * 2.8)
    glow = glow * (.15 + 1.3 * opacity) * _smooth(away * 1.6)
    body = np.maximum(body * _smooth(away * 3.), glow)
    colour = np.array(colour, dtype=np.float32)
    # White of the colour's own energy, so a dim colour makes a dim light and grey stays grey.
    white = (.6 if look == SHARP else .4) * lamp[..., None]
    rgb = (colour + (colour.max() - colour) * white) * np.clip(np.maximum(body, lamp), 0., 1.)[..., None]
    pixels = np.empty((size, size, 4), dtype=np.uint8)
    pixels[..., :3] = np.rint(rgb[..., ::-1] * 255)
    pixels[..., 3] = pixels[..., :3].max(axis=2)
    return QImage(pixels.data, size, size, size * 4, QImage.Format.Format_ARGB32_Premultiplied).copy()


@lru_cache(maxsize=6)
def _edge_grid(w, h, band):
    """Where the light on the edge falls, in coarse cells: straight edges, then corners.

    A straight edge is (rect, upright, places round the rim, how it fades inward). A corner takes from
    both edges beside it: (rect, places on each, how much of each).
    """
    r, length = _perimeter(w, h)
    wide, high, arc = w - 2 * r, h - 2 * r, math.pi * r / 2
    rows = max(3, round(band / 2.))

    def fall(distance):
        t = np.minimum(1., distance / band)
        return (np.exp(-3.1 * t) * (1. - t) ** 1.6 + 1e-9).astype(np.float32)

    def cells(start, size, count):
        return start + (np.arange(count) + .5) * size / count

    def on_flat(x, top):
        s = np.clip(x, r, w - r) - r
        return ((s if top else wide + high + 2 * arc + wide - s) / length * _TABLE).astype(np.int32) % _TABLE

    def on_upright(y, left):
        s = np.clip(y, r, h - r) - r
        return ((2 * wide + high + 3 * arc + high - s if left else wide + arc + s) / length * _TABLE).astype(np.int32) % _TABLE

    inward = fall(cells(0., band, rows))
    edges, corners = [], []
    for near in (True, False):
        # Along an edge the light changes slowly, so its cells can be long.
        if w > 2 * band + 1:
            places = on_flat(cells(band, w - 2 * band, max(4, round((w - 2 * band) / 8.))), near)
            edges.append((QRectF(band, 0. if near else h - band, w - 2 * band, band), False, places,
                          inward if near else inward[::-1]))
        if h > 2 * band + 1:
            places = on_upright(cells(band, h - 2 * band, max(4, round((h - 2 * band) / 8.))), near)
            edges.append((QRectF(0. if near else w - band, band, band, h - 2 * band), True, places,
                          inward if near else inward[::-1]))
        for left in (True, False):
            x0, y0 = 0. if left else w - band, 0. if near else h - band
            flat = (inward if near else inward[::-1])[:, None]
            upright = (inward if left else inward[::-1])[None, :]
            total = flat ** 7 + upright ** 7
            corners.append((QRectF(x0, y0, band, band), on_flat(cells(x0, band, rows), near), on_upright(cells(y0, band, rows), left),
                            (flat ** 8 / total)[..., None], (upright ** 8 / total)[..., None]))
    return tuple(edges), tuple(corners)


def _draw_light(p, rect, rgb):
    lines, cols = rgb.shape[:2]
    pixels = np.empty((lines, cols, 4), dtype=np.uint8)
    pixels[..., :3] = rgb[..., ::-1] + .5
    pixels[..., 3] = pixels[..., :3].max(axis=2)
    p.drawImage(rect, QImage(pixels.data, cols, lines, cols * 4, QImage.Format.Format_ARGB32_Premultiplied))


def _edge_light(p, w, h, band, along, radius, level, colours, a, b, proportion, turn, opacity, strength):
    """The edge of the screen catches the swarm's light, brightest beside a flash."""
    _, length = _perimeter(w, h)
    spots = (np.arange(_TABLE, dtype=np.float32) + .5) / _TABLE * length
    apart = np.abs(spots[None, :] - along[:, None].astype(np.float32))
    apart = np.minimum(apart, length - apart)
    reach = (24. + 1.8 * radius)[:, None]
    near = np.exp(-(apart / reach) ** 2) * (level * np.minimum(radius / 18., 1.))[:, None]
    lit = near.T.astype(np.float32) @ colours.astype(np.float32)
    # Many lights together level off in brightness, never in colour.
    most = np.maximum(lit.max(axis=1, keepdims=True), 1e-6)
    lit *= (1. - np.exp(-1.5 * most)) / most
    amount = _palette_amount(spots / length * 2. - turn, proportion)[:, None]
    rest = a + (b - a) * amount
    table = ((EDGE_REST * rest + EDGE_LIGHT * (.3 + 1.1 * opacity) * lit) * strength * 255.).astype(np.float32)
    table = np.minimum(table, 255.)
    edges, corners = _edge_grid(w, h, band)
    for rect, upright, places, inward in edges:
        lit = table[places]
        _draw_light(p, rect, lit[:, None] * inward[None, :, None] if upright else lit[None] * inward[:, None, None])
    for rect, flat, upright, w_flat, w_upright in corners:
        _draw_light(p, rect, table[flat][None] * w_flat + table[upright][:, None] * w_upright)


def paint_fireflies(p, w, h, c, phase=0., strength=1.):
    """Draw the swarm. The caller supplies the shared animation phase and strength, as for every halo mode."""
    if strength <= 0 or min(w, h) < 4:
        return
    w, h = float(w), float(h)
    band = max(4., min(float(getattr(c, "glow_width", 40)), min(w, h) / 2))
    a = _light_colour(getattr(c, "halo_primary", c.primary), getattr(c, "primary_brightness", 100))
    b = _light_colour(getattr(c, "halo_secondary", c.secondary), getattr(c, "secondary_brightness", 100))
    if max(*a, *b) <= 0:
        return
    proportion = max(0., min(1., getattr(c, "color_mix", 60) / 100))
    opacity = max(0., min(1., getattr(c, "glow_opacity", 65) / 100))
    rim = max(1., min(12., float(getattr(c, "rim_width", 3))))
    time, gather, flashes = swarm_of(c, phase)
    along, depth, radius, level, _ = fireflies(w, h, band, time, gather, flashes, rim)
    _, length = _perimeter(w, h)
    turn = time * .004
    amount = _palette_amount(along / length * 2. - turn, proportion)
    first, second = np.array(a), np.array(b)
    colours = first + (second - first) * amount[:, None]
    p.save()
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    _edge_light(p, w, h, band, along, radius, level, colours, first, second, proportion, turn, opacity, strength)
    # Music dims the whole light between beats. The fireflies carry the beat themselves, so they only follow in part.
    # Points need more light than a solid rim to look as bright, so intensity dims them less.
    intensity = max(0., min(1., c.intensity / 100))
    music = getattr(c, "halo_animation", "flow") == "music"
    bright = math.sqrt(intensity) * (1. if music else min(1., strength / max(intensity, 1e-6)))
    base = p.opacity() * bright
    dpr = max(1., p.device().devicePixelRatioF())
    x, y = _place(along, depth, w, h)
    sizes = {look: max(8, min(160, 2 * math.ceil(top * dpr))) for look, top in
             ((SHARP, _step(radius[radius <= NEAR * band], band)), (SOFT, _step(radius, band)))}
    for i in np.argsort(radius):
        shine = base * level[i]
        if shine < .012:
            continue
        r = radius[i]
        look = SHARP if r <= NEAR * band else SOFT
        box = QRectF(x[i] - r, y[i] - r, 2 * r, 2 * r)
        for colour, share in ((a, 1. - amount[i]), (b, amount[i])):
            if share > .02 and max(colour) > 0:
                p.setOpacity(shine * share)
                p.drawImage(box, _sprite(colour, look, sizes[look], round(opacity, 2)))
    p.restore()


def _step(radius, band):
    """The largest radius, in coarse steps, so a swelling flash doesn't ask for a new sprite each frame."""
    return max(4., math.ceil(float(radius.max(initial=0.)) / 4.) * 4.) if len(radius) else .2 * band
