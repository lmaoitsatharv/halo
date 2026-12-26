"""Poster wall: a street wall at night, years deep in posters, and every one of them is a song's cover.

The song you hear hangs under the street lamp, whole and freshly pasted. Its cover is all over the rest of the wall
too, older: faded, printed in one ink, blown up in dots, torn. When the next song comes on, a new sheet is unrolled
over the last one, brushed flat, and slapped up here and there along the wall. While a song goes on, strips of its
poster come loose at the top or a side, tear downwards in jerks and drop or stay hanging, and what shows in the holes is what was really pasted there before: the last songs.

Everything is in layers that lie on one another: brick, sheet on sheet, each with its own torn edge, its white core
and its shadow. The wall is put together beside the painting (Scene, on a thread) and only copied to the screen after
that; the light on it (_light) is worked out small and enlarged. What has torn follows the song's own place, so a
seek shows the right wall; the pasting runs on the clock, and only while music plays.
"""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import dataclass, replace
from functools import lru_cache
import math
import random
from threading import Lock
import time
import zlib

import numpy as np
from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QBrush, QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF, QTransform

from .palette import artwork_light_colours
from .room_light import _artwork_image, moving, swell, vivid


PAPER = 230, 224, 212           # the core of a sheet, where its print has come off
KEPT = 7                        # songs back that are still on the wall, besides the very first one
SPOTS = 3                       # sheets of every song that go up along the wall, besides the one under the lamp
UNROLL, BRUSH, SLAP = 1.15, 1.5, .34        # seconds: a sheet coming down, being brushed flat, and slapped up
FIRST_SLAP, NEXT_SLAP = 1.75, .42
SETTLE = .8                     # and for the wall to come to rest after it
LAMP = 1.1                      # seconds for the lamp to come on when you walk in
WAIT = 1.4                      # how long a song without a cover yet is waited for
RIP, FALL = 3.6, 2.6            # seconds for a strip to tear, in jerks, and to drop
WHOLE = 9.                      # seconds a new poster stays whole at the least
TEARS = .05, .20, .36, .52, .68, .84   # how far through the song a strip comes off
COLUMNS = 176                   # of the small picture of the light
WORDS, CREDITS, HEAD = .030, .042, .06      # the most light behind lettering (relative luminance; 4.5:1 with white is .183)


# --- chance and noise --------------------------------------------------------------------

def _seed(*parts):
    return zlib.crc32(repr(parts).encode("utf-8", "replace"))


def _weights(size, cells):
    place = np.linspace(0, cells, size, endpoint=False, dtype=np.float32)
    low = np.floor(place).astype(int)
    part = place - low
    part = part * part * (3 - 2 * part)
    table = np.zeros((size, cells + 1), np.float32)
    table[np.arange(size), low] = 1 - part
    table[np.arange(size), low + 1] += part
    return table


def _noise(rows, cols, down, across, rng):
    """Soft noise, 0 to 1, with so many cells down and across."""
    return _weights(rows, down) @ rng.random((down + 1, across + 1), np.float32) @ _weights(cols, across).T


def _wander(count, cells, rng):
    """The same along a line, -1 to 1."""
    return _weights(count, max(1, cells)) @ rng.random(max(1, cells) + 1, np.float32) * 2 - 1


def _jag(count, cells, rng):
    """The same with corners, as paper tears."""
    cells = max(2, cells)
    places = np.sort(np.concatenate(((0., 1.), rng.random(cells - 1))))
    return np.interp(np.linspace(0., 1., count), places, rng.random(cells + 1) * 2 - 1).astype(np.float32)


def _smooth(value):
    value = min(1., max(0., value))
    return value * value * (3 - 2 * value)


def _image(values):
    """An opaque picture from rows x columns x 3 floats."""
    pixels = np.empty((*values.shape[:2], 4), np.uint8)
    pixels[..., :3] = (np.clip(values[..., ::-1], 0., 1.) * 255. + .5).astype(np.uint8)
    pixels[..., 3] = 255
    return QImage(pixels.data, pixels.shape[1], pixels.shape[0], pixels.shape[1] * 4,
                  QImage.Format.Format_RGB32).copy()


def _shading(values):
    """Light and shade to lay over something: white where values are above 0, black where they are below."""
    pixels = np.empty((*values.shape, 4), np.uint8)
    strength = (np.clip(np.abs(values), 0., 1.) * 255. + .5).astype(np.uint8)
    pixels[..., :3] = np.where(values > 0, strength, 0)[..., None]
    pixels[..., 3] = strength
    return QImage(pixels.data, pixels.shape[1], pixels.shape[0], pixels.shape[1] * 4,
                  QImage.Format.Format_ARGB32_Premultiplied).copy()


def _pixels(image):
    """An image as rows x columns x 3 floats, red first."""
    image = image.convertToFormat(QImage.Format.Format_RGB32)
    rows = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine() // 4, 4)
    return rows[:, :image.width(), 2::-1].astype(np.float32) / 255.


def _blur(values, radius):
    """Three passes of a running average along both sides."""
    width = 2 * radius + 1
    for _ in range(3):
        for axis in (0, 1):
            padding = [(0, 0)] * values.ndim
            padding[axis] = (radius + 1, radius)
            total = np.cumsum(np.pad(values, padding, mode="edge"), axis=axis)
            high = np.take(total, np.arange(width, total.shape[axis]), axis=axis)
            low = np.take(total, np.arange(0, total.shape[axis] - width), axis=axis)
            values = (high - low) / width
    return values


# --- songs, and what is printed for them ----------------------------------------------------

@dataclass(frozen=True)
class Song:
    """What goes on the wall for one song: whose poster, its cover, and its two inks (0xRRGGBB)."""
    key: tuple
    art: bytes
    inks: tuple

    @property
    def seed(self):
        return _seed(self.key)


@lru_cache(maxsize=16)
def _cover_inks(data):
    return tuple(tone.rgb() & 0xFFFFFF for tone in artwork_light_colours(data))


def song_of(controller):
    """The song that is on, as its poster."""
    track = getattr(controller, "track", None)
    data = getattr(track, "artwork", b"")
    data = data if isinstance(data, bytes) and data and not _artwork_image(data).isNull() else b""
    # The inks come from the cover itself: the song's light still glides from the last colours when it goes up.
    inks = _cover_inks(data) if data else tuple(tone.rgb() & 0xFFFFFF for tone in vivid(controller))
    return Song(tuple(getattr(track, "key", ("", "", ""))), data, inks)


_HEARD = []         # the songs so far, the newest last


def heard(track):
    """Halo tells the wall about every song, so that what shows through the tears is what you really played."""
    if not getattr(track, "connected", False):
        return
    data = track.artwork if isinstance(track.artwork, bytes) else b""
    if _HEARD and _HEARD[-1][0] == track.key:
        if data:
            _HEARD[-1] = track.key, data
        return
    _HEARD.append((track.key, data))
    # The oldest paper on the wall is always the first song's, so the bottom of it never changes.
    del _HEARD[1:-KEPT]


def _unit(ink):
    return np.array([(ink >> 16) & 255, (ink >> 8) & 255, ink & 255], np.float32) / 255.


def _source(song, size):
    """The song's cover, square; or for a song without one a disc of its first ink, going down in its second."""
    image = _artwork_image(song.art) if song.art else QImage()
    if not image.isNull():
        side = min(image.width(), image.height())
        square = image.copy(QRect((image.width() - side) // 2, (image.height() - side) // 2, side, side))
        return _pixels(square.scaled(QSize(size, size), Qt.AspectRatioMode.IgnoreAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation))
    first, second = (_unit(ink) for ink in song.inks)
    y, x = np.mgrid[0:size, 0:size].astype(np.float32) / size
    ground = second * (.62 - .42 * y)[..., None]
    disc = np.clip((.31 - np.hypot(x - .5, y - .45)) * size / 2 + .5, 0., 1.)[..., None]
    bars = (np.mod(y * 22., 1.) < np.clip((y - .42) * 2.6, 0., 1.))[..., None]      # it sinks behind bars
    return ground + (first * (1.08 - .3 * y)[..., None] - ground) * disc * (1. - bars)


def _creases(size, count, rng):
    """How high the paper stands: the folds that paste leaves, mostly down the sheet, and slack between them."""
    small = size // 2
    folds = QImage(small, small, QImage.Format.Format_Grayscale8)
    folds.fill(0)
    p = QPainter(folds)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    for _ in range(count):
        x, y = rng.random(2) * small
        heading = math.pi / 2 + rng.normal(0., .38) if rng.random() < .72 else rng.normal(0., .5)
        length, steps = small * (.07 + .34 * rng.random() ** 2), 9
        wide = small * (.0022 + .0045 * rng.random())
        tone = int(90 + 165 * rng.random())
        for i in range(steps):
            to_x, to_y = x + math.cos(heading) * length / steps, y + math.sin(heading) * length / steps
            p.setPen(QPen(QColor(tone, tone, tone), max(.5, wide * math.sin(math.pi * (i + .6) / steps) * 2),
                          Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(x, y), QPointF(to_x, to_y))
            x, y, heading = to_x, to_y, heading + rng.normal(0., .13)
    p.end()
    rows = np.frombuffer(folds.constBits(), np.uint8).reshape(small, folds.bytesPerLine())[:, :small]
    high = _blur(rows.astype(np.float32) / 255., max(1, round(size / 640)))
    high = high * 1.5 + _noise(small, small, 7, 9, rng) * 1.3 + _noise(small, small, 26, 34, rng) * .28
    return high


def _relief(high, strength):
    """The light of a lamp up on the left raking over it: around 0, lighter above and darker below."""
    down, across = np.gradient(high)
    lit = -(across * .75 + down * .66) * strength
    return np.clip(lit, -.55, .5)


def _enlarge(values, size):
    return np.repeat(np.repeat(values, 2, axis=0), 2, axis=1)[:size, :size]


def print_sheet(song, kind, size, seed, age):
    """One sheet as it hangs: the cover in one of the ways a printer would put it on a wall, with its folds.

    kind: "cover" whole with a white edge; "ink" in one ink on coloured paper; "dots" a part of it blown up.
    age: 0 for one just pasted, 1 for one that has been out for years.
    """
    size = max(32, size // 2 * 2)
    rng = np.random.default_rng(seed)
    first, second = (_unit(ink) for ink in song.inks)
    paper = np.array(PAPER, np.float32) / 255.
    if kind == "cover":
        edge = max(2, round(size * .026))
        values = np.empty((size, size, 3), np.float32)
        values[:] = paper * 1.03
        values[edge:-edge, edge:-edge] = _source(song, size - 2 * edge) * .95 + .035
    else:
        ink, stock = (first, second) if seed % 2 else (second, first)
        ink = ink * .30
        stock = (paper * .35 + stock * .65) if kind == "ink" else paper * .8 + stock * .2
        cover = _source(song, size)
        if kind == "dots":
            part = size // 2
            left, top = (int(v * (size - part)) for v in rng.random(2) * .6 + .2)
            cover = _enlarge(cover[top:top + part, left:left + part], size)
        light = cover @ np.array([.30, .59, .11], np.float32)
        low, high = np.percentile(light, (4, 96))
        light = np.clip((light - low) / max(.08, high - low), 0., 1.)
        if kind == "dots":
            y, x = np.mgrid[0:size, 0:size].astype(np.float32)
            cell, turn = size / 34., math.radians(24)
            u, v = (x * math.cos(turn) + y * math.sin(turn)) / cell, (y * math.cos(turn) - x * math.sin(turn)) / cell
            far = np.hypot(np.mod(u, 1.) - .5, np.mod(v, 1.) - .5)
            amount = np.clip((np.sqrt(1. - light) * .74 - far) * cell + .5, 0., 1.)
        else:
            amount = np.clip((.62 - light) * 3.2 + .5, 0., 1.) * .85 + (1. - light) * .15
        values = stock + (ink - stock) * amount[..., None]
    if age:
        grey = values.mean(axis=2, keepdims=True)
        values = values + (grey - values) * .30 * age
        stain = _noise(size, size, 4, 5, rng)[..., None]
        values = values * (1. - age * (.10 + .34 * stain * stain)) + age * .035
        # Rain has run down it.
        runs = _noise(size, size, 2, 46, rng) * _noise(size, size, 3, 7, rng)
        values *= (1. - age * .55 * np.clip(runs - .34, 0., 1.))[..., None]
    # A fold is as deep on a small sheet, but takes fewer pixels to get there.
    depth = (2.1 + 1.2 * age) * min(1., (size / 480) ** .8)
    lit = _enlarge(_relief(_creases(size, 26 + round(34 * age), rng), depth), size)
    lit = lit + (rng.random((size, size), np.float32) - .5) * (.035 + .03 * age)
    return _image(values * (1. + lit)[..., None] + (np.clip(lit, 0., 1.) * .10)[..., None])


# --- tears -----------------------------------------------------------------------------------

@dataclass(frozen=True)
class Tear:
    """A strip that comes off a sheet. Places are in sheet sides, from its top left corner."""
    x: float
    y: float
    heading: float              # radians, the way it tears
    length: float
    width: float
    seed: int
    bend: float = 0.
    holds: bool = False         # it stops while it is still wide, and what is loose stays hanging there

    def _edges(self):
        return _tear_edges(self)

    def outline(self, grown=1., skew=0.):
        """(where the print has gone, where the paper has gone too) once the strip has torn this far. With a skew one
        side is ahead of the other by that much, in sheet sides."""
        line, normal, left, right, rims = self._edges()
        ahead, behind = self.reached(grown, skew)
        paths = []
        for rim in rims, None:
            a, b = left[:ahead], right[:behind]
            if rim is not None:
                a, b = a + rim[0][:ahead], b + rim[1][:behind]
            near = line[:ahead] + normal[:ahead] * a[:, None]
            far = line[:behind] - normal[:behind] * b[:, None]
            points = np.concatenate((near, far[::-1]))
            path = QPainterPath()
            path.addPolygon(QPolygonF([QPointF(px, py) for px, py in points.tolist()]))
            path.closeSubpath()
            path.setFillRule(Qt.FillRule.WindingFill)
            paths.append(path)
        return paths

    def reached(self, grown, skew=0.):
        """How many of the points along each of its sides have come loose."""
        count = len(self._edges()[0])
        # The first .05 of its line lies outside the sheet.
        first = count * .05 / (self.length + .05)
        at, lead = first + (count - first) * min(1., max(0., grown)), skew * count / (self.length + .05) / 2
        lead *= min(1., 4 * (1. - min(1., grown)))
        return tuple(max(3, min(count, round(at + side))) for side in (lead, -lead))


@lru_cache(maxsize=2048)
def _whole(tear):
    """A finished tear. The older ones are the same on every wall, and there are hundreds."""
    return tear.outline(1.)


@lru_cache(maxsize=2048)
def _tear_edges(tear):
    rng = np.random.default_rng(tear.seed)
    if tear.length < .11:
        return _nick(tear, rng)
    count = max(24, round(tear.length * 210))
    along = np.linspace(0., 1., count, dtype=np.float32)
    heading = tear.heading + tear.bend * along
    step = (tear.length + .05) / count
    line = np.stack((tear.x - math.cos(tear.heading) * .05 + np.cumsum(np.cos(heading)) * step,
                     tear.y - math.sin(tear.heading) * .05 + np.cumsum(np.sin(heading)) * step), axis=1)
    normal = np.stack((-np.sin(heading), np.cos(heading)), axis=1)
    # Paper gives way to a point.
    half = tear.width / 2 * (1. - .30 * along if tear.holds else np.power(np.clip(1. - along, 0., 1.), .62))
    sides = []
    for _ in range(2):
        rough = (_wander(count, 2 + round(tear.length * 5), rng) * .34 + _jag(count, 4 + round(tear.length * 13), rng) * .38
                 + _jag(count, 8 + round(tear.length * 40), rng) * .12) * half
        fibre = _wander(count, count // 3, rng) * .0024 + (rng.random(count, np.float32) - .5) * .0022
        sides.append(np.maximum(0., half + rough + fibre * np.minimum(1., half * 60)))
    rims = []
    # One side of a tear shows its white core and the other hardly any, whichever way it was pulled.
    for lean in ((.42, -.34) if rng.random() < .5 else (-.34, .42)):
        wide = np.clip(_jag(count, 4 + round(tear.length * 11), rng) * .8 + lean, 0., 1.)
        rough = _wander(count, count // 4, rng) * .0016
        rims.append(np.maximum(.0014, (wide * .030 * (.5 + min(1., tear.width * 5)) + rough)
                               * np.minimum(1., .25 + half * 26)))
    return line, normal, sides[0], sides[1], rims


def _nick(tear, rng):
    """A small bit off the edge of a sheet: the same as a tear, with less to it."""
    count = 14
    along = np.arange(count, dtype=np.float32) / (count - 1)
    ax, ay = math.cos(tear.heading), math.sin(tear.heading)
    line = np.array((tear.x - ax * .03, tear.y - ay * .03), np.float32) + along[:, None] * np.array((ax, ay), np.float32) * (tear.length + .03)
    normal = np.empty_like(line)
    normal[:] = -ay, ax
    half = tear.width / 2 * np.sqrt(1. - along)
    rough = rng.random((4, count), np.float32)
    return (line, normal, half * (.6 + .8 * rough[0]), half * (.6 + .8 * rough[1]),
            [.0014 + rough[2] * .010 * (rough[2] > .5), .0014 + rough[3] * .006 * (rough[3] > .7)])


def lamp_tears(seed):
    """The strips that come off the poster under the lamp, in the order they do. The middle of the cover stays."""
    luck = random.Random(seed)
    down = math.pi / 2
    # (where, which way, how long, how wide, bend, whether it stays hanging). Everything starts at the top or high on a side.
    plan = [(.885, .0, down + .02, .74, .150, .10, False), (.115, .0, down - .05, .46, .145, -.12, False),
            (.0, .34, down - .62, .40, .150, .30, False), (.345, .0, down + .16, .27, .125, -.05, True),
            (1., .47, down + .55, .42, .135, -.25, False),
            (.0, .70, down - .52, .20, .120, .15, True)]
    flip = luck.random() < .5
    order = plan[:2] + luck.sample(plan[2:], len(plan) - 2)
    if luck.random() < .5:
        order[0], order[1] = order[1], order[0]
    tears = []
    for i, (x, y, heading, length, width, bend, holds) in enumerate(order):
        slip = luck.uniform(-.045, .045)
        if y == 0.:
            x += slip
        else:
            y += slip
        if flip:
            x, heading, bend = 1. - x, math.pi - heading, -bend
        tears.append(Tear(x, y, heading + luck.uniform(-.1, .1), length * luck.uniform(.88, 1.1),
                          width * luck.uniform(.9, 1.2), _seed(seed, i), bend, holds))
    return tuple(tears)


def old_tears(seed, count):
    """What years do to a sheet: strips from any edge, a few of them wide enough to take most of a corner."""
    luck = random.Random(seed)
    tears = []
    for i in range(count):
        # Loose paper is pulled down by its own weight, so nothing tears up from the foot of a sheet.
        side = luck.choice((0, 0, 1, 3))
        along = luck.uniform(.06, .94) if side == 0 else luck.uniform(.04, .70)
        x, y = ((along, 0.), (1., along), (along, 1.), (0., along))[side]
        heading = (math.pi / 2, math.pi - .75, -math.pi / 2, .75)[side] + luck.uniform(-.45, .45)
        large = luck.random() < .3
        length = luck.uniform(.35, .95) if side == 0 else luck.uniform(.25, .6)
        width = luck.uniform(.26, .46) if large else luck.uniform(.08, .2)
        tears.append(Tear(x, y, heading, length, width, _seed(seed, i, "old"), luck.uniform(-.4, .4)))
    # And its edge has come away in small bits.
    for i in range(count * 3):
        side, along = luck.randrange(4), luck.random()
        x, y = ((along, 0.), (1., along), (along, 1.), (0., along))[side]
        heading = (math.pi / 2, math.pi, -math.pi / 2, 0.)[side] + luck.uniform(-1.1, 1.1)
        tears.append(Tear(x, y, heading, luck.uniform(.03, .10), luck.uniform(.03, .09), _seed(seed, i, "bit")))
    return tuple(tears)


@lru_cache(maxsize=1)
def _core():
    """The rough inside of paper."""
    rng = np.random.default_rng(5)
    values = 1. + (rng.random((128, 128), np.float32) - .5) * .10 + (_noise(128, 128, 60, 18, rng) - .5) * .16
    return _image(np.array(PAPER, np.float32) / 255. * values[..., None])


def tear_off(p, side, outline):
    """Takes a strip out of the sheet that lies at the painter's origin, `side` pixels wide."""
    printed, gone = outline
    p.save()
    p.scale(side, side)
    core = QBrush(_core())
    core.setTransform(QTransform.fromScale(1 / side, 1 / side))
    p.setPen(Qt.PenStyle.NoPen)
    # The print stops a little above its own paper, so its edge has a dark side.
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
    p.setPen(QPen(QColor(20, 16, 14, 80), 1.4 / side))
    p.setBrush(core)
    p.drawPath(printed)
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(0, 0, 0))
    p.drawPath(gone)
    p.restore()


def cut_sheet(sheet, side, outlines, seed=0):
    """A printed sheet `side` pixels wide with these strips torn out of it, and its own uneven edge."""
    side = max(4, round(side))
    image = QImage(side, side, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.drawImage(QRectF(0, 0, side, side), sheet)
    for outline in outlines:
        tear_off(p, side, outline)
    p.end()
    return image


def shadow_of(image, softness, strength):
    """The shadow of a cut-out: (a small soft picture, how far it reaches past the cut-out in sides)."""
    side = 72
    room = 12
    small = image.scaled(side, side, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    rows = np.frombuffer(small.constBits(), np.uint8).reshape(side, small.bytesPerLine() // 4, 4)[:, :side, 3]
    alpha = np.zeros((side + 2 * room, side + 2 * room), np.float32)
    alpha[room:-room, room:-room] = rows / 255.
    alpha = _blur(alpha, softness)
    pixels = np.zeros((*alpha.shape, 4), np.uint8)
    pixels[..., 3] = (np.clip(alpha, 0., 1.) * 255. * strength + .5).astype(np.uint8)
    return QImage(pixels.data, alpha.shape[1], alpha.shape[0], alpha.shape[1] * 4,
                  QImage.Format.Format_ARGB32_Premultiplied).copy(), room / side


@dataclass
class Pasted:
    """A sheet that is up: where its middle is, how large and how far turned, in the screen's own pixels."""
    image: QImage
    x: float
    y: float
    side: float
    angle: float
    wide: tuple = None          # its shadows
    tight: tuple = None

    def shade(self):
        self.wide, self.tight = shadow_of(self.image, 3, .62), shadow_of(self.image, 1, .55)
        return self

    def paint(self, p, lift=1., grow=1., opacity=1.):
        p.save()
        p.translate(self.x, self.y)
        p.rotate(self.angle)
        side, opacity = self.side * grow, opacity * p.opacity()
        if self.wide:
            for (image, room), off, strength in ((self.wide, .016 * lift, 1. / max(1., lift * .6)), (self.tight, .0045 * lift, 1.)):
                reach = side * (1 + 2 * room)
                p.setOpacity(opacity * min(1., strength))
                p.drawImage(QRectF(-reach / 2 + side * off, -reach / 2 + side * off * 1.25, reach, reach), image)
        p.setOpacity(opacity)
        p.drawImage(QRectF(-side / 2, -side / 2, side, side), self.image)
        p.restore()


# --- the wall itself ----------------------------------------------------------------------------

BRICK = 236, 80                 # pixels of one brick with its joint, in the tile
ACROSS, DOWN = 5, 10


@lru_cache(maxsize=1)
def bricks():
    """(a tile of old painted brick, the same as light and shade to lay over paper that is pasted on it)."""
    wide, tall = BRICK
    cols, rows = wide * ACROSS, tall * DOWN
    rng = np.random.default_rng(31)
    y, x = np.mgrid[0:rows, 0:cols].astype(np.float32)
    course = np.floor(y / tall)
    x = np.mod(x + (np.mod(course, 2) * .5) * wide, cols)
    column = np.floor(x / wide)
    # How far inside its brick a pixel is; the edges are worn.
    inside = np.minimum(np.minimum(x - column * wide, (column + 1) * wide - x),
                        np.minimum(y - course * tall, (course + 1) * tall - y))
    worn = (_noise(rows, cols, 60, 150, rng) - .5) * 5. + (_noise(rows, cols, 160, 400, rng) - .5) * 3.
    body = np.clip((inside + worn - 4.) / 5., 0., 1.)
    body = body * body * (3 - 2 * body)
    which = (course * ACROSS + column).astype(int) % (ACROSS * DOWN)
    tone = rng.uniform(.72, 1.18, ACROSS * DOWN).astype(np.float32)[which]
    warm = rng.uniform(-.05, .05, ACROSS * DOWN).astype(np.float32)[which]
    rough = _noise(rows, cols, 90, 220, rng) * .7 + rng.random((rows, cols), np.float32) * .3
    high = body * 5. + rough * 1.2 * (.4 + body)
    down, across = np.gradient(high)
    lit = np.clip(-(across * .7 + down * .75) * .30, -.6, .6)
    grey = (.30 + .10 * body) * (tone * body + (1 - body) * .62) * (.78 + .4 * rough) * (1. + lit)
    wall = np.stack((grey * (1.06 + warm), grey * (.98 + warm * .2), grey * (.94 - warm)), axis=2)
    # Paper lies over the joints and only sinks into them a little.
    soft = _blur(body, 4)
    return _image(wall), _shading(np.clip(-(np.gradient(soft, axis=1) * .7 + np.gradient(soft, axis=0)) * 2.6 - (1. - soft) * .10, -.34, .26))


def _tile(p, room, image, brick):
    """Lays the brick tile over the wall; brick is the width of one on the screen."""
    size = brick / BRICK[0]
    tile = QBrush(image)
    tile.setTransform(QTransform.fromScale(size, size))
    p.fillRect(room, tile)


@dataclass(frozen=True)
class Spot:
    """A place along the wall where sheets go."""
    x: float
    y: float
    side: float
    angle: float
    seed: int


def spots(w, h, lamp):
    """The places for older sheets: all over the wall in loose rows, but not where the lamp's poster would hide them."""
    cell = lamp.width() * .74
    luck = random.Random(417)
    places = []
    # Rows start from the lamp's poster, so that the wall belongs together at every size.
    for row in range(-3, 5):
        for column in range(-2, 12):
            jitter = luck.uniform(-.13, .13), luck.uniform(-.13, .13)
            size, angle, seed, empty = luck.uniform(.96, 1.30), luck.gauss(0., 2.1), luck.randrange(1 << 30), luck.random() < .10
            x = lamp.center().x() + (column * .97 + jitter[0] + (.5 if row % 2 else 0.)) * cell
            y = lamp.center().y() + (row * .93 + .47 + jitter[1]) * cell
            half = size * cell / 2
            if empty or x + half < -4 or x - half > w + 4 or y + half < -4 or y - half > h + 4:
                continue
            hidden = QRectF(x - half, y - half, half * 2, half * 2).intersected(lamp)
            if hidden.width() * hidden.height() > .74 * 4 * half * half:
                continue
            places.append(Spot(x, y, half * 2, angle, seed))
    return places


class Press:
    """Prints sheets, and keeps the last ones: most of a wall is there again for the next song."""

    def __init__(self, limit=26):
        self.kept, self.limit, self.lock = OrderedDict(), limit, Lock()
        self.presses = ThreadPoolExecutor(3, thread_name_prefix="halo-press")

    def order(self, song, kind, size, age, number=0):
        """The sheet, as soon as it is printed. A few sizes serve all widths of the window."""
        size = next((step for step in (128, 192, 288, 416, 576, 720, 900) if step >= size * .9), 1080)
        key = song, kind, size, age, number
        with self.lock:
            sheet = self.kept.pop(key, None)
            if sheet is None:
                sheet = self.presses.submit(print_sheet, song, kind, size, _seed(song.key, kind, number, age) // 2 * 2 + number % 2, age)
            self.kept[key] = sheet
            while len(self.kept) > self.limit:
                self.kept.popitem(last=False)
        return sheet


PRESS = Press()
OLDEST = ("ink", 0), ("dots", 1), ("cover", 0), ("ink", 1), ("dots", 0)       # what the first song's sheets are


class Scene:
    """The wall at one size with one song on it: everything under the lamp's poster, the poster, and the sheets that
    go up with it. Made on a thread; only images are painted here."""

    def __init__(self, songs, w, h, scale, lamp, *regions):
        self.songs, self.size, self.scale, self.lamp = songs, (w, h), scale, QRectF(lamp)
        self.regions = [QRectF(region) for region in regions]       # what is written on: words, credits, Halo's name
        song = songs[-1]
        cols, rows = max(1, round(w * scale)), max(1, round(h * scale))
        lamp = QRectF(lamp.x() * scale, lamp.y() * scale, lamp.width() * scale, lamp.height() * scale)
        self.place = lamp
        brick = lamp.width() * .235
        room = QRectF(0, 0, cols, rows)
        under = QImage(cols, rows, QImage.Format.Format_RGB32)
        p = QPainter(under)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        # Everything old is dim and worn: one size of it does for every spot, and one print for a few spots.
        coarse = min(416., lamp.width())
        oldest = songs[0]
        old = [PRESS.order(oldest, kind, coarse, 1., number) for kind, number in OLDEST]
        worn = [PRESS.order(past, "cover", coarse, .5) for past in songs[:-1]]
        new = PRESS.order(song, "cover", coarse, .5)
        poster = PRESS.order(song, "cover", lamp.width(), 0.)
        wall, relief = bricks()
        _tile(p, room, wall, brick)
        places = spots(cols, rows, lamp)
        tops = self._tops(songs, places)
        for i, spot in enumerate(places):
            self._old(p, old[i % len(old)], spot, 0, 5)
        mine = []
        for i, spot in enumerate(places):
            which = tops.get(i)
            if which is None:
                self._old(p, old[(i * 2 + 1) % len(old)], spot, 1, 3, .06)
            elif which == len(songs) - 1:
                mine.append(spot)
            else:
                self._old(p, worn[which], spot, 2, 2, .03)
        # Under the lamp: every song there has been, one on the other, and before those some of the first one's own.
        middle, wide = lamp.center(), lamp.width()
        self._old(p, old[1], Spot(middle.x() - wide * .02, middle.y(), wide * 1.06, 1.1, _seed("lamp", 0)), 0, 2)
        self._old(p, old[0], Spot(middle.x() + wide * .012, middle.y() + wide * .01, wide * 1.03, -1.6, _seed("lamp", 1)), 1, 4)
        for past, sheet in list(zip(songs, worn))[-3:]:
            luck = random.Random(past.seed)
            seed = _seed(past.key, "lamp")
            tears = tuple(replace(tear, holds=False) for tear in lamp_tears(past.seed)) + old_tears(seed, 3)
            Pasted(cut_sheet(sheet.result(), wide * 1.005, [_whole(tear) for tear in tears]),
                   middle.x() + luck.uniform(-.014, .014) * wide, middle.y() + luck.uniform(-.014, .014) * wide,
                   wide * 1.005, self._turn(past)).shade().paint(p)
        p.end()
        # The sheets this song puts up along the wall, which are slapped on one after another when it starts.
        self.slaps = []
        for spot in mine:
            self.slaps.append(Pasted(cut_sheet(new.result(), spot.side, ()), spot.x, spot.y, spot.side, spot.angle).shade())
        self.under = under
        p = QPainter(self.under)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for sheet in self.slaps:
            sheet.paint(p)
        # Paper pasted on brick shows the brick, and the street has been at all of it.
        p.setOpacity(.34)
        _tile(p, room, relief, brick)
        p.setOpacity(1.)
        p.drawImage(room, _grime())
        # The street's other lights are the song's: they colour the wall away from the lamp.
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
        p.drawImage(room, _dyed(song.inks, cols, rows, lamp))
        p.end()
        self.tears = lamp_tears(song.seed)
        side = round(lamp.width())
        self.poster = poster.result().scaled(
            side, side, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        self.poster = self.poster.convertToFormat(QImage.Format.Format_RGB32)
        p = QPainter(self.poster)
        p.translate(-lamp.x(), -lamp.y())
        p.setOpacity(.26)
        _tile(p, room, relief, brick)
        p.end()
        self.reverse = _reverse(self.poster)
        self.angle = self._turn(song)
        self.patches, self.ended, self.hanging = OrderedDict(), None, {}
        self.fresh = Fresh(self.sheet())        # the poster before anything has torn
        _leaves()                       # made here, so that no frame has to wait for it
        self.levels = self._levels()

    @staticmethod
    def _turn(song):
        return random.Random(song.seed + 1).choice((-1, 1)) * (.5 + random.Random(song.seed).random() * .7)

    @staticmethod
    def _tops(songs, places):
        """Which song's sheet is on top at which spot: every song takes the next few."""
        order = list(range(len(places)))
        random.Random(8).shuffle(order)
        tops = {}
        if order:
            for number, song in enumerate(songs):
                start = song.seed % len(order)
                for k in range(SPOTS):
                    tops[order[(start + k * 5) % len(order)]] = number
        return tops

    @staticmethod
    def _old(p, sheet, spot, number, tears, shift=0.):
        luck = random.Random(spot.seed + number)
        x, y = (spot.x + luck.uniform(-shift, shift) * spot.side, spot.y + luck.uniform(-shift, shift) * spot.side)
        outlines = [_whole(tear) for tear in old_tears(spot.seed + number, tears)]
        Pasted(cut_sheet(sheet.result(), spot.side, outlines), x, y, spot.side,
               spot.angle * (-.7 if number == 1 else 1.)).shade().paint(p)

    def _levels(self):
        """How much light the paper behind each piece of lettering gives back."""
        w, h = self.size
        small = self.under.scaled(160, 100, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        values = np.power(_pixels(small), 2.2) @ np.array([.2126, .7152, .0722], np.float32)
        levels = []
        for region in self.regions:
            left, right = sorted((int(region.left() / w * 160), math.ceil(region.right() / w * 160)))
            top, bottom = sorted((int(region.top() / h * 100), math.ceil(region.bottom() / h * 100)))
            part = values[max(0, top):max(1, bottom), max(0, left):max(1, right)]
            levels.append(max(.002, float(np.percentile(part, 96))) if part.size else .5)
        return levels

    # what the poster under the lamp looks like at a moment of the song

    def worn(self, tears, room=.07):
        """The part of the wall with the lamp's poster on it, with (how far, how skew) every strip has torn: (image, its
        corner). Kept for a while."""
        key = tuple((round(grown, 3), round(skew, 3)) for grown, skew in tears)
        held = self.patches.pop(key, None)
        if held is None:
            pad = math.ceil(self.place.width() * room)
            place = self.place.toAlignedRect().adjusted(-pad, -pad, pad, pad).intersected(self.under.rect())
            image = self.under.copy(place)
            sheet = self.sheet(tears)
            p = QPainter(image)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.translate(-place.x(), -place.y())
            sheet.paint(p)
            p.end()
            held = image, place.topLeft()
        self.patches[key] = held
        while len(self.patches) > 2:
            self.patches.popitem(last=False)
        return held

    def hang(self, p, tear, number, seconds, phase):
        """A strip that stays there only stirs a little: it is painted anew a few times a second and copied in between."""
        moment = math.floor(phase * STIR + number / 2)
        held = self.hanging.get(number)
        if held is None or held[0] != moment:
            side = self.place.width()
            end = tear.outline()[1].boundingRect().center()
            corner = self.place.topLeft() + QPointF(end.x() - .45, end.y() - .35) * side
            corner = QPointF(round(corner.x()), round(corner.y()))
            image = QImage(math.ceil(side * .9), math.ceil(side * .9), QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(Qt.GlobalColor.transparent)
            with _painting(image) as q:
                q.translate(-corner)
                paint_strip(q, self, tear, number, 1., max(seconds, RIP + 1.5), phase)
            held = self.hanging[number] = moment, image, corner
        _lay(p, held[1], held[2].x(), held[2].y())

    def sheet(self, tears=()):
        outlines = [tear.outline(grown, skew) for tear, (grown, skew) in zip(self.tears, tears) if grown > 0]
        image = cut_sheet(self.poster, self.poster.width(), outlines)
        middle = self.place.center()
        return Pasted(image, middle.x(), middle.y(), self.place.width(), self.angle).shade()


@lru_cache(maxsize=1)
def _grime():
    """Soot and rain on the whole wall."""
    rng = np.random.default_rng(12)
    soot = _noise(180, 320, 5, 8, rng) * .6 + _noise(180, 320, 16, 26, rng) * .4
    runs = _noise(180, 320, 3, 120, rng) * _noise(180, 320, 4, 12, rng)
    dark = np.clip(soot - .42, 0., 1.) * .9 + np.clip(runs - .36, 0., 1.) * .8
    dark += np.linspace(0., .22, 180, dtype=np.float32)[:, None] ** 2
    return _shading(-np.clip(dark, 0., .6))


def _dyed(inks, cols, rows, lamp):
    """The colour of the light over the wall: plain under the lamp, the song's first ink along the wall, its second low."""
    tones = []
    for ink in inks:
        tone = _unit(ink)
        tones.append(.30 + .70 * tone / max(.2, float(tone.max())))
    y, x = np.mgrid[0:45, 0:80].astype(np.float32)
    x, y = (x + .5) / 80 * cols, (y + .5) / 45 * rows
    away = np.clip(np.hypot(x - lamp.center().x(), y - lamp.center().y()) / lamp.width() - .55, 0., 1.)[..., None]
    low = np.clip((y / rows - .35) / .65 + (x / cols - .6) * .5, 0., 1.)[..., None]
    tone = tones[0] * (1. - low) + tones[1] * low
    return _image(1. + (tone - 1.) * away * .6)


# --- where things are ---------------------------------------------------------------------------

def layout(w, h):
    """The poster under the lamp, its credits below it and the words along the wall."""
    margin = max(28, min(76, round(w * .04)))
    top = 92 if h < 720 else 108
    bottom = max(top + 120, h - (140 if h < 720 else 164))
    body = bottom - top
    side = max(120., min(w * .345, body - (86. if h < 720 else 92.), 760.))
    x = margin + max(2., w * .022)
    y = top - 14 + max(0., (body - side - 86) * .4)
    words = x + side + max(38., w * .052)
    below = y + side + 22

    def rect(left, up, wide, tall):
        return QRect(round(left), round(up), max(1, round(wide)), max(1, round(tall)))
    return {
        "cover": rect(x, y, side, side),
        "canvas": rect(words, top + 4, w - words - margin, body - 10),
        "song": rect(x, below, side, 42),
        "artist": rect(x, below + 44, side, 22),
        "album": rect(x, below + 67, side, 18),
        "status": rect(words + 8, bottom - 22, w - words - margin - 16, 18),
        "alignment": "left",
        "paints_cover": True,       # it is pasted on the wall with the rest
    }


# --- light ----------------------------------------------------------------------------------------

@lru_cache(maxsize=1)
def _leaves():
    """The shadow of a branch, soft from far away: 1 where it is dark. It repeats at its edges."""
    side = 192
    image = QImage(side, side, QImage.Format.Format_Grayscale8)
    image.fill(0)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(255, 255, 255))
    luck = random.Random(23)
    for _ in range(7):
        x, y, heading = luck.uniform(0, side), luck.uniform(0, side), luck.uniform(.2, 1.1)
        for i in range(13):
            x, y, heading = x + math.cos(heading) * 9, y + math.sin(heading) * 9, heading + luck.gauss(0, .16)
            for turn in (-1, 1):
                if luck.random() < .8:
                    size = luck.uniform(5., 10.)
                    for dx in (-side, 0, side):
                        for dy in (-side, 0, side):
                            p.save()
                            p.translate(x % side + dx, y % side + dy)
                            p.rotate(math.degrees(heading) + turn * luck.uniform(35, 40))
                            p.drawEllipse(QRectF(1, -size * .27, size * 1.5, size * .54))
                            p.restore()
    p.end()
    rows = np.frombuffer(image.constBits(), np.uint8).reshape(side, image.bytesPerLine())[:, :side].astype(np.float32) / 255.
    wide = _blur(np.tile(rows, (3, 3)), 2)[side:2 * side, side:2 * side]
    return wide[..., None]


@lru_cache(maxsize=6)
def _screen(cols, rows):
    y, x = np.mgrid[0:rows, 0:cols].astype(np.float32)
    return (x + .5) / cols, (y + .5) / rows


def _within(x, y, region, w, h, soft):
    """1 inside a region of the screen, falling away over `soft` pixels outside it."""
    dx = np.maximum(np.maximum(region.left() - x * w, x * w - region.right()), 0.)
    dy = np.maximum(np.maximum(region.top() - y * h, y * h - region.bottom()), 0.)
    away = np.clip(1. - np.hypot(dx, dy) / soft, 0., 1.)
    return away * away * (3 - 2 * away)


def _light(w, h, scene, controller, phase, energy, lamp=1., levels=None):
    """What the night leaves of the wall, as a dark to lay over it, thinnest under the lamp."""
    cols, rows = COLUMNS, max(8, round(COLUMNS * h / max(1, w)))
    x, y = _screen(cols, rows)
    place = scene.lamp
    cx, cy, side = place.center().x() / w, (place.top() + place.height() * .36) / h, place.width()
    far = np.hypot((x - cx) * w, (y - cy) * h * .92) / side
    pool = np.exp(-(far / .98) ** 2.4) * .72 + np.exp(-(far / 1.9) ** 2) * .30
    # The branch between the lamp and the wall sways in two parts, and lets more through where the light is strong.
    leaves = _leaves()
    scale = h / side / 1.9
    sway = math.sin(phase * .53) * .012 + math.sin(phase * .29 + 1.) * .02
    u, v = x * w / h * scale + sway, y * scale + math.sin(phase * .41 + 2.) * .008
    branch = _sample_round(leaves, u + (v - .3) * sway * 1.2, v)
    twig = _sample_round(leaves, u * 1.31 + .37 - sway * 1.7, v * 1.31 + .21 + sway * .6)
    shade = 1. - np.clip(branch * .42 + twig * .30, 0., 1.) * np.clip((far - .30) / .5, .22, 1.)
    light = (.40 + pool * (.72 + .10 * energy)) * shade * lamp
    # Lettering keeps its ground however pale the paper there is.
    for region, level, most, soft in zip(scene.regions, levels or scene.levels, (WORDS, CREDITS, HEAD), (side * .30, side * .10, side * .16)):
        cap = (most / max(.004, level)) ** (1 / 2.2) * (1. + .05 * energy)
        inside = _within(x, y, region, w, h, soft)
        light = light + (np.minimum(light, cap * (.80 + .20 * shade)) - light) * inside
    light = np.clip(light, 0., 1.)
    first, second = vivid(controller)
    # The dark is the colour of the song, very low.
    tint = np.array([second.blueF(), second.greenF(), second.redF()], np.float32) * .050 + .008
    pixels = np.empty((rows, cols, 4), np.uint8)
    dark = 1. - light
    pixels[..., :3] = (tint * dark[..., None] * 255. + .5).astype(np.uint8)
    pixels[..., 3] = (dark * 255. + .5).astype(np.uint8)
    return QImage(pixels.data, cols, rows, cols * 4, QImage.Format.Format_ARGB32_Premultiplied).copy()


def _sample_round(texture, u, v):
    """The texture at these places, repeating."""
    side = texture.shape[0]
    fx, fy = np.mod(u, 1.) * side, np.mod(v, 1.) * side
    x0, y0 = fx.astype(np.int32) % side, fy.astype(np.int32) % side
    x1, y1 = (x0 + 1) % side, (y0 + 1) % side
    wx, wy = fx - np.floor(fx), fy - np.floor(fy)
    plane = texture[..., 0]
    return ((plane[y0, x0] * (1 - wx) + plane[y0, x1] * wx) * (1 - wy)
            + (plane[y1, x0] * (1 - wx) + plane[y1, x1] * wx) * wy)


# --- a strip that comes loose ---------------------------------------------------------------------
#
# The loose part of a strip is a ribbon in space. It leaves the wall where the paper still holds, bends over towards
# you and hangs down in front of the poster by its own weight. So the print goes dark as it lifts, the fold catches the
# lamp, and past the fold you see the back of the paper. Wind lifts it, and it tears on; then it swings back.

ROLL = .072                     # how tightly paper bends over, in sheet sides
STIR = 12                       # times a second a hanging strip is painted anew
LIGHT = -.42, -.62, .66         # where the lamp is: up on the left, in front of the wall
SHADOW = .50, .78               # how far a shadow falls for every bit that something stands off the wall
NEAR = 2.4                      # how far away you stand, in sheet sides


@lru_cache(maxsize=32)
def _rhythm(number):
    """The jerks a strip tears in: (when, how much of it, how long that takes) each. The corner only lifts at first."""
    luck = random.Random(_seed("rhythm", number))
    count = luck.choice((4, 5, 5))
    shares = [luck.uniform(.5, 1.) for _ in range(count)]
    shares[luck.randrange(count - 1)] *= .4
    shares[-1] *= 1.5
    pulls, at = [(0., .10, .70)], .85
    for share in shares:
        part = .90 * share / sum(shares)
        pulls.append((at, part, .13 + .62 * part * luck.uniform(.8, 1.2)))
        at += luck.uniform(.30, .78)
    squeeze = (RIP - .85 - .38) / (pulls[-1][0] - .85)
    return tuple((when if i < 2 else .85 + (when - .85) * squeeze, share, wide) for i, (when, share, wide) in enumerate(pulls))


def ripped(number, seconds):
    """How much of a strip has torn this long after it began."""
    total = 0.
    for when, share, wide in _rhythm(number):
        part = min(1., max(0., (seconds - when) / wide))
        total += share * (1. - (1. - part) ** 3)        # it gives all at once and then catches again
    return min(1., total)


def _gust(number, seconds):
    """How far the wind holds the loose part off the wall: it rises before every jerk, then lets go."""
    total = 0.
    pulls = _rhythm(number)
    most = max(share for _, share, _ in pulls[1:])
    for when, share, _ in pulls[1:]:
        since, strength = seconds - when, .45 + .55 * share / most
        if since < 0:
            total += strength * _smooth(1. + since / .34)
        else:
            total += strength * math.exp(-3.4 * since) * math.cos(7.5 * since)
    return min(1., max(-.12, total))


def _ribbon(tear, grown, skew, gust, sway, dropping=None):
    """The loose part, slice by slice from where it holds to its end. For both sides of it: (x, y, how far off the
    wall); and for the middle: how far the paper has turned over, which way it hangs, and its place on the sheet."""
    line, normal, left, right, _ = tear._edges()
    count, step = len(line), (tear.length + .05) / len(line)
    ahead, behind = tear.reached(grown, skew)
    front = (ahead + behind) / 2
    low, high = _on_sheet(tear)
    first = min(float(np.argmax(high > low)), front - 2)
    # Finer slices where it bends.
    slices = 18 + round(64 * (front - first) * step)
    places = front - 1 + (first - front + 1) * np.linspace(0., 1., slices + 1) ** 1.6
    inside = np.clip(places, 0, count - 1)
    whole = np.arange(count)
    at = lambda values: np.interp(inside, whole, values)
    loose = (front - 1 - places) * step                 # along the paper, from where it holds
    length = max(1e-3, float(loose[-1]))
    heading = tear.heading + tear.bend * (front / count)
    # It bends over within a roll's width; its end keeps some curl from the paste.
    over = math.pi - 1.0 * gust
    lean = .34 * (1. - min(1., max(0., gust) * 2.2))     # with no wind it falls back against the wall
    turn = over * (1. - np.exp(-(loose / ROLL) ** 1.25)) - .42 * (loose / length) ** 2 * min(1., length / .18)
    turn += .10 * sway * (loose / length) + lean * np.exp(-((loose - .16) / .09) ** 2) * 2.
    hang = heading + (math.pi / 2 - heading) * .75 * (1. - np.exp(-loose / .16)) + .05 * sway * loose / length
    start = np.array([np.interp(front - 1, whole, line[:, 0]), np.interp(front - 1, whole, line[:, 1])])

    def walk(turn, hang):
        size = np.diff(loose, prepend=0.)
        x, y = (np.cumsum(-np.cos(turn) * way(hang) * size) for way in (np.cos, np.sin))
        return start[0] + x, start[1] + y, np.cumsum(np.sin(turn) * size)
    x, y, off = walk(turn, hang)
    if dropping is not None:
        # Off the wall. It unbends, turns over in the air and swings from side to side, slower than a stone.
        seconds, side = dropping, 1 if tear.seed % 2 else -1
        middle = x.mean(), y.mean(), off.mean()
        free = math.pi + side * .9 * (loose / length - .5)
        turn = turn + (free - turn) * _smooth(seconds / .55)
        turn = turn + .95 * math.sin(4.1 * seconds) * _smooth(seconds / .5) + 1.5 * max(0., seconds - .25) ** 1.4
        hang = hang + side * (.55 * math.sin(2.7 * seconds) * _smooth(seconds / .6) + .25 * seconds)
        x, y, off = walk(turn, hang)
        fall = 1.35 * (seconds - .34 * (1. - math.exp(-seconds / .34)))
        x = x + middle[0] - x.mean() + side * .10 * (1. - math.cos(2.7 * seconds))
        y = y + middle[1] - y.mean() + fall
        off = off + middle[2] - off.mean() + .10 * _smooth(seconds / .8)
    # Behind it is the poster.
    floor = .012 * np.minimum(1., loose / .05)
    off = floor + np.logaddexp(0., (off - floor) / .012) * .012 if dropping is None else np.maximum(off, .004)
    across = np.stack((-np.sin(hang), np.cos(hang)), axis=1)
    lean = (ahead - behind) * step / 2 * np.exp(-loose / .05)       # one side still holds a little further on
    along = np.stack((np.cos(hang), np.sin(hang)), axis=1)
    middle = np.stack((x, y), axis=1)
    near = middle + across * at(high)[:, None] + along * lean[:, None]
    far = middle + across * at(low)[:, None] - along * lean[:, None]
    # Where the slices were on the sheet, for what is printed on them.
    sheet = np.stack((at(line[:, 0]), at(line[:, 1])), axis=1)
    return near, far, middle, off, turn, hang, loose, sheet, at(tear.heading + tear.bend * np.linspace(0., 1., count))


@lru_cache(maxsize=64)
def _on_sheet(tear):
    """How far the strip reaches to the right and to the left of its line, as far as there is paper: a strip that
    starts at the side of a sheet has a slanting end."""
    line, normal, left, right, _ = tear._edges()
    low, high = -right.astype(np.float64), left.astype(np.float64)
    for axis in (0, 1):
        slope, place = normal[:, axis].astype(np.float64), line[:, axis]
        steep = np.where(np.abs(slope) < 1e-3, 1e-3, slope)
        a, b = -place / steep, (1. - place) / steep
        low, high = np.maximum(low, np.minimum(a, b)), np.minimum(high, np.maximum(a, b))
    return np.minimum(low, high), high


def _seen(points, off):
    """What stands off the wall is nearer to you."""
    return .5 + (points - .5) * (1. + off / NEAR)[:, None]


def _lit(level):
    """What lays this much light over a colour: black below 1, white above."""
    if level < 1.:
        return QColor(8, 6, 8, round(255 * min(.92, 1. - level)))
    return QColor(255, 252, 244, round(255 * min(.6, (level - 1.) * 1.1)))


def paint_strip(p, scene, tear, number, grown, seconds, phase):
    """The loose part of a strip while it tears, while it hangs there, or on its way down."""
    side = scene.place.width()
    dropping = None if tear.holds or seconds < RIP else seconds - RIP
    skew = skew_of(number, seconds)
    calm = _smooth((seconds - RIP) / 1.2)
    sway = calm * (math.sin(phase * 1.3 + number) + .5 * math.sin(phase * 2.9 + number * 2.))
    gust = _gust(number, seconds) + calm * .10 * (.5 + .5 * math.sin(phase * .7 + number * 1.7))
    near, far, middle, off, turn, hang, loose, sheet, laid = _ribbon(tear, grown, skew, gust, sway, dropping)
    slices = len(loose) - 1
    p.save()
    p.translate(scene.place.center())
    p.rotate(scene.angle)
    p.translate(-side / 2, -side / 2)
    _cast(p, near, far, off, side)
    near, far, middle = (_seen(points, off) * side for points in (near, far, middle))
    sheet = sheet * scene.poster.width()
    share = side / scene.poster.width()
    # The light on a slice comes from which way it faces.
    cos, sin = np.cos(turn), np.sin(turn)
    printed = (cos[1:] + cos[:-1]) > 0
    facing = np.where(cos > 0, 1., -1.)
    toward = (np.cos(hang) * sin * facing * LIGHT[0] + np.sin(hang) * sin * facing * LIGHT[1] + np.abs(cos) * LIGHT[2])
    # And the strip is hollow across, as paper is that was wet: one edge turns to the lamp and the other away from it.
    hollow = .62 * np.minimum(1., loose / .07) * (1. + .4 * np.sin(loose * 21. + number))
    aside = (-np.sin(hang) * LIGHT[0] + np.cos(hang) * LIGHT[1]) * hollow
    light = []
    for lean in (-aside, aside):
        level = (.26 + .92 * np.maximum(0., toward + lean)) / (.26 + .92 * LIGHT[2])
        level = (level[1:] + level[:-1]) / 2
        if dropping is None:
            level = level * np.where(printed, .60 + .40 * np.minimum(1., loose[1:] / .05), .93)    # it is dark under the fold
        light.append(level.tolist())
    p.setPen(Qt.PenStyle.NoPen)
    faces = QBrush(scene.poster), QBrush(scene.reverse)
    bright, dull = (QPen(QColor(*tone), max(.8, side / 560)) for tone in ((250, 246, 236, 130), (34, 28, 26, 140)))
    # Smoothed edges would leave a line between every two slices; the strip's own edge is drawn after them.
    p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    order = np.argsort(off[1:] + off[:-1], kind="stable") if dropping is not None else range(slices)
    for i in order:
        a, b = near[i:i + 2], far[i:i + 2]
        down = middle[i + 1] - middle[i]
        reach = math.hypot(*down)
        # Slices lap over a little, or the wall would show between them.
        lap = down * (.7 / reach) if reach > .01 else down * 0.
        shape = QPolygonF([QPointF(*point) for point in ((a[0] - lap), (a[1] + lap), (b[1] + lap), (b[0] - lap))])
        brush = faces[0 if printed[i] else 1]
        size = math.hypot(*(sheet[i + 1] - sheet[i]))
        if size > .01:
            # From the sheet to the screen: along the strip as far as the slice reaches, across it full width.
            way = down / size
            grow = share * (1. + off[i] / NEAR)
            wide = np.array((-math.sin(hang[i]), math.cos(hang[i]))) * grow
            cosine, sine = math.cos(laid[i]), math.sin(laid[i])
            # Going along the loose paper is going back along the sheet.
            xx, xy = -cosine * way[0] - sine * wide[0], -cosine * way[1] - sine * wide[1]
            yx, yy = -sine * way[0] + cosine * wide[0], -sine * way[1] + cosine * wide[1]
            if abs(xx * yy - xy * yx) > 1e-4:
                brush.setTransform(QTransform(xx, xy, yx, yy, middle[i][0] - sheet[i][0] * xx - sheet[i][1] * yx,
                                              middle[i][1] - sheet[i][0] * xy - sheet[i][1] * yy))
                p.setBrush(brush)
                p.drawPolygon(shape)
        across = QLinearGradient(QPointF(*a[0]), QPointF(*b[0]))
        across.setColorAt(0, _lit(light[0][i]))
        across.setColorAt(.5, _lit((light[0][i] + light[1][i]) / 2 + .06))
        across.setColorAt(1, _lit(light[1][i]))
        p.setBrush(across)
        p.drawPolygon(shape)
        # The torn edge of the paper has a thickness. It goes with its slice, so that what hangs in front covers it.
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(bright)
        p.drawLine(QPointF(*a[0]), QPointF(*a[1]))
        p.setPen(dull)
        p.drawLine(QPointF(*b[0]), QPointF(*b[1]))
        if i == slices - 1:
            p.drawLine(QPointF(*a[1]), QPointF(*b[1]))
        p.setPen(Qt.PenStyle.NoPen)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    p.restore()


def skew_of(number, seconds):
    """Which side of a strip is ahead: they take turns, jerk by jerk."""
    lead = 0.
    for i, (when, _, wide) in enumerate(_rhythm(number)[1:]):
        side = (.045 + .03 * math.sin(i * 2.3 + number)) * (1 if (i + number) % 2 else -1)
        lead += (side - lead) * _smooth((seconds - when) / wide)
    return lead


def _cast(p, near, far, off, side):
    """The shadow of the loose part on what is behind it: sharper and darker the nearer it is to the wall."""
    slide = off[:, None] * np.array(SHADOW)
    a, b = near + slide, far + slide
    points = np.concatenate((a, b))
    low, high = points.min(axis=0) - .05, points.max(axis=0) + .05
    share = 110.                    # pixels of the small picture for one sheet side
    cols, rows = (int(v) for v in np.minimum(260, np.ceil((high - low) * share)))
    small = QImage(max(4, cols), max(4, rows), QImage.Format.Format_Grayscale8)
    small.fill(0)
    with _painting(small) as q:
        q.setPen(QPen(QColor(255, 255, 255), .8))
        q.setBrush(QColor(255, 255, 255))
        for i in range(len(a) - 1):
            q.drawPolygon(QPolygonF([QPointF(*((point - low) * share)) for point in (a[i], a[i + 1], b[i + 1], b[i])]))
    dark = np.frombuffer(small.constBits(), np.uint8).reshape(small.height(), small.bytesPerLine())[:, :small.width()]
    away = float(off.mean())
    dark = _blur(dark.astype(np.float32) / 255., 1 + min(4, round(away * 22)))
    pixels = np.zeros((*dark.shape, 4), np.uint8)
    pixels[..., 3] = (np.clip(dark, 0., 1.) * 255. * (.62 / (1. + 2.2 * away)) + .5).astype(np.uint8)
    image = QImage(pixels.data, dark.shape[1], dark.shape[0], dark.shape[1] * 4, QImage.Format.Format_ARGB32_Premultiplied)
    p.drawImage(QRectF(low[0] * side, low[1] * side, image.width() / share * side, image.height() / share * side), image)


def _reverse(poster):
    """The back of a poster, as it lies behind its print: grey paper with the paste still on it, and a little of the
    print coming through."""
    side = poster.width()
    rng = np.random.default_rng(61)
    paste = _noise(side, side, 9, 7, rng) * .55 + _noise(side, side, 34, 22, rng) * .3 + rng.random((side, side), np.float32) * .15
    streaks = _noise(side, side, 5, 90, rng)
    tone = .80 + .16 * paste - .10 * np.clip(streaks - .55, 0., 1.)
    paper = np.array(PAPER, np.float32) / 255. * tone[..., None]
    return _image(paper * (.90 + .10 * _pixels(poster)))


# --- a new song's sheets go up -----------------------------------------------------------------------

@lru_cache(maxsize=1)
def _bubbles():
    """The slack in a sheet that has not been brushed flat."""
    rng = np.random.default_rng(77)
    return _shading(_enlarge(_relief(_creases(480, 44, rng) * 1.5, 2.4), 480) * .9)


def _stroke():
    """The way the brush goes over a sheet: down the middle, then out to both sides. In sheet sides."""
    return ((.50, .06), (.50, .94), (.36, .94), (.12, .22), (.24, .12), (.30, .92), (.66, .92), (.88, .20), (.76, .10), (.72, .94))


@lru_cache(maxsize=1)
def _stroke_table():
    points = np.array(_stroke(), np.float32)
    along = np.concatenate(((0.,), np.cumsum(np.hypot(*np.diff(points, axis=0).T))))
    place = np.linspace(0., along[-1], 120)
    return np.stack((np.interp(place, along, points[:, 0]), np.interp(place, along, points[:, 1])), axis=1)


class Fresh:
    """The lamp's new poster on its way up, turned as it will hang: smooth, and still slack from the roll."""

    def __init__(self, sheet):
        self.sheet = sheet
        self.room = math.ceil(sheet.side * .06)
        self.corner = QPointF(round(sheet.x - sheet.side / 2) - self.room, round(sheet.y - sheet.side / 2) - self.room)
        self.smooth = self._turned(sheet.image)
        slack = QImage(sheet.image)
        with _painting(slack) as p:
            p.drawImage(QRectF(slack.rect()), _bubbles())
        self.slack = self._turned(slack)

    def _turned(self, image):
        side = round(self.sheet.side) + 2 * self.room
        turned = QImage(side, side, QImage.Format.Format_ARGB32_Premultiplied)
        turned.fill(Qt.GlobalColor.transparent)
        with _painting(turned) as p:
            p.translate(-self.corner)
            Pasted(image, self.sheet.x, self.sheet.y, self.sheet.side, self.sheet.angle, None, self.sheet.tight).paint(p)
        return turned


def paint_pasting(p, scene, seconds):
    """The lamp's new poster going up: unrolled from the top, then brushed onto the wall."""
    fresh, side, middle = scene.fresh, scene.place.width(), scene.place.center()
    down = _smooth(seconds / UNROLL) * .35 + min(1., max(0., seconds / UNROLL)) * .65
    brushed = min(1., max(0., (seconds - UNROLL * .72) / BRUSH))
    lift = 1. + 2.2 * (1. - _smooth(brushed))
    edge = -side / 2 + side * down
    p.save()
    if down < 1.:
        # The end of what is up lies under the roll.
        p.setClipRect(QRectF(middle.x() - side, middle.y() - side, side * 2, side + edge))
    image, room = fresh.sheet.wide
    reach = side * (1 + 2 * room)
    p.drawImage(QRectF(middle.x() - reach / 2 + side * .016 * lift, middle.y() - reach / 2 + side * .020 * lift, reach, reach), image)
    slack = 1. - _smooth(brushed * 1.05)
    if slack < 1.:
        _lay(p, fresh.smooth, fresh.corner.x(), fresh.corner.y())
    if slack > .01:
        p.setOpacity(p.opacity() * slack)
        _lay(p, fresh.slack, fresh.corner.x(), fresh.corner.y())
    p.restore()
    p.save()
    p.translate(middle)
    p.rotate(scene.angle)
    left = -side / 2
    if 0. < brushed < 1.:
        p.drawImage(QRectF(left, left, side, side), _wet(brushed))
    if down < 1.:
        # The roll: thick at first, thinner the more of it is up.
        thick = side * (.085 - .055 * down)
        for k in range(5, 0, -1):
            p.fillRect(QRectF(left + k * side * .003, edge + thick * .2, side, thick * (.8 + k * .22)), QColor(0, 0, 0, 30))
        roll = QLinearGradient(0, edge - thick * .55, 0, edge + thick * .5)
        for place, light in ((0., .52), (.22, .98), (.42, 1.02), (.75, .66), (1., .30)):
            roll.setColorAt(place, QColor(*(min(255, round(v * light)) for v in PAPER)))
        p.fillRect(QRectF(left - side * .004, edge - thick * .55, side * 1.008, thick * 1.05), roll)
    p.restore()


def _wet(brushed):
    """The brush's wide wet stroke over a sheet, brightest where it is now; small, to be enlarged."""
    side, tail = 96, 26
    image = QImage(side, side, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    table = _stroke_table() * side
    now = int(brushed * (len(table) - 1))
    with _painting(image) as p:
        p.setBrush(Qt.BrushStyle.NoBrush)
        for wide, strength in ((.24, 8), (.17, 9), (.10, 10)):
            for start in range(0, tail, 5):
                points = table[max(0, now - tail + start):now + 1].tolist()
                if len(points) < 2:
                    continue
                path = QPainterPath(QPointF(*points[0]))
                for x, y in points[1:]:
                    path.lineTo(x, y)
                p.setPen(QPen(QColor(255, 255, 255, strength), side * wide, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                              Qt.PenJoinStyle.RoundJoin))
                p.drawPath(path)
    return image


# --- the room -------------------------------------------------------------------------------------------

_STREET = ThreadPoolExecutor(1, thread_name_prefix="halo-street")
BREATHE = .040, .010             # seconds a frame leaves to the making of the first wall, and of the next ones
SMALL = 800                     # pixels across: less than this is a preview, not a room
LONGEST = 3840                  # pixels across that a wall is made for; a larger screen gets it enlarged


def torn(controller, tears=TEARS):
    """Every strip at this moment: (how much of it has torn, 0 to 1; seconds since it began, below 0 before that)."""
    track = getattr(controller, "track", None)
    position = getattr(controller, "position", None)
    try:
        position = float(getattr(track, "position", 0.) if position is None else position)
        length = float(getattr(track, "duration", 0.) or 0.)
    except (TypeError, ValueError):
        position, length = 0., 0.
    if not math.isfinite(position) or not math.isfinite(length):
        return [(0., -1.)] * len(tears)
    length = length if length > 0 else 210.
    moments = _moments(getattr(getattr(controller, "lyrics", None), "lines", None) or (), length, tears)
    if getattr(controller, "reduced_motion", False):
        return [(1., 999.) if position >= moment + RIP + FALL else (0., -1.) for moment in moments]
    return [(ripped(i, position - moment), position - moment) for i, moment in enumerate(moments)]


_PLANS = OrderedDict()


def _moments(lines, length, shares):
    """When the strips come off: at the start of a line near to when they are due, so that it goes with the song."""
    key = id(lines), len(lines), length
    held = _PLANS.get(key)
    if held is not None and held[0] is lines:
        return held[1]
    starts = np.array([line.time for line in lines if line.text.strip()] or [-1e9])
    moments = []
    for share in shares:
        due = max(WHOLE, share * length)
        near = float(starts[np.abs(starts - due).argmin()])
        moments.append(near if abs(near - due) < min(6., length * .04) else due)
    _PLANS[key] = lines, moments
    while len(_PLANS) > 8:
        _PLANS.popitem(last=False)
    return moments


class Street:
    """The wall on one surface: what is up, what is being printed for it, and how far the pasting has come."""

    def __init__(self):
        self.scene = self.coming = self.wanted = None
        self.before = None              # the wall the new sheets go up on, while they do
        self.stand, self.up = None, set()       # that wall as far as they are up, and which are
        self.began = self.lit = -math.inf
        self.song = self.waiting = None
        self.since = 0.
        self.light = None
        self.past = ()

    def look(self, controller, w, h, scale):
        """Brings the wall up to date: (the wall now, or None before the first one is made; seconds since its sheets
        started going up; how far the lamp has come on)."""
        now = time.monotonic()
        lively = moving(controller)
        song = song_of(controller)
        if self.song is None:
            self.song = song
        elif song != self.song and self._settled(song, now, lively):
            if song.key != self.song.key:
                self.past = (*self.past, self.song)
                self.past = self.past[:1] + self.past[1:][-KEPT:]
            self.song = song
        songs = (*self._earlier(self.song), self.song)
        wanted = songs, round(w), round(h), round(scale, 4)
        if wanted != self.wanted or self.scene is None:
            if self.coming is None or self.coming[0] != wanted:
                if self.coming is not None:
                    self.coming[1].cancel()
                self.coming = wanted, _STREET.submit(_scene, *wanted)
            # A picture that will not move has to be right at once, and so has a small one, which may not be painted
            # again soon (the cards in Modes). In a room the wall comes when it is ready.
            small = self.scene is None and w * scale < SMALL
            if lively and not small:
                # The two threads share one lock: without a pause in the painting the wall would take many times as long.
                wait((self.coming[1],), BREATHE[self.scene is not None])
            if not lively or small or self.coming[1].done():
                scene = self.coming[1].result()
                fresh = self.scene is not None and lively and scene.songs[-1] != self.scene.songs[-1] and scene.size == self.scene.size
                self.before, self.began = (self.scene, now) if fresh else (None, -math.inf)
                self.stand = None
                if self.scene is None:
                    self.lit = now if lively and not small else -math.inf
                self.scene, self.wanted, self.coming = scene, wanted, None
        if not lively and self.before is not None:
            self.before, self.began, self.stand = None, -math.inf, None
        return self.scene, now - self.began, _smooth((now - self.lit) / LAMP) if lively else 1.

    def _settled(self, song, now, lively):
        """Covers come a moment after their song, and a song without one takes its colours from a light still turning."""
        if song.key != self.waiting:
            self.waiting, self.since = song.key, now
        return bool(song.art) and song.key != self.song.key or not lively or song.key == self.song.key and bool(song.art) \
            or song.key != self.song.key and now - self.since > WAIT

    def _earlier(self, song):
        if _HEARD and _HEARD[-1][0] == song.key:
            return tuple(Song(tuple(key), art, _cover_inks(art)) for key, art in _HEARD[:-1]
                         if art and not _artwork_image(art).isNull())
        return self.past


def _scene(songs, w, h, scale):
    place = layout(max(480, w), max(400, h))
    return Scene(songs, w, h, scale, place["cover"], place["canvas"], place["song"].united(place["album"]),
                 QRect(place["cover"].x(), 18, 170, 48))


_STREETS = OrderedDict()


def _street(controller):
    street = _STREETS.pop(id(controller), None) or Street()
    _STREETS[id(controller)] = street
    while len(_STREETS) > 5:
        _STREETS.popitem(last=False)
    return street


def _unlit(p, w, h, controller, phase):
    """The street before its lamp comes on."""
    second = vivid(controller)[1]
    glow = QLinearGradient(0, h * (.3 + .05 * math.sin(phase * .3)), w, h)
    glow.setColorAt(0, QColor(6, 6, 8))
    glow.setColorAt(1, QColor.fromRgbF(*(.02 + .05 * part for part in second.getRgbF()[:3])))
    p.fillRect(QRectF(0, 0, w, h), glow)


def _lay(p, image, x, y):
    p.drawImage(QPointF(x, y), image)


def paint_poster_wall(p, w, h, controller, phase, placed=None, backdrop=False):
    """The whole room behind the words and the credits."""
    device = p.deviceTransform()
    scale = math.hypot(device.m11(), device.m12())
    scale = max(.05, min(scale, LONGEST / max(1., w)))
    street = _street(controller)
    scene, seconds, lamp = street.look(controller, w, h, scale)
    if scene is None:
        _unlit(p, w, h, controller, phase)
        return
    state = torn(controller)
    energy = swell(controller)
    p.save()
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    # From here on in the wall's own pixels, which are the screen's.
    p.scale(w / scene.under.width(), h / scene.under.height())
    before = street.before
    if before is not None:
        last = FIRST_SLAP + NEXT_SLAP * max(0, len(scene.slaps) - 1) + SLAP
        done = max(last, UNROLL * .72 + BRUSH)
        fade = (seconds - done) / SETTLE
        if fade >= 1.:
            street.before = street.stand = before = None
    levels = scene.levels
    if before is not None:
        # The dark behind the words comes before the pale paper does, and goes after it.
        most = [max(pair) for pair in zip(before.levels, scene.levels)]
        start, end, share = ((before.levels, most, _smooth(seconds / (FIRST_SLAP * .8))) if fade <= 0. else
                             (most, scene.levels, _smooth(fade)))
        levels = [a * (b / a) ** share for a, b in zip(start, end)]
    if before is None or fade > 0.:
        _paint_wall(p, scene, state, phase)
        scene.ended = state, phase
    if before is not None:
        if fade <= 0.:
            _paint_new(p, street, scene, seconds)
        else:
            # Deep in the wall a few old sheets have changed: that fades in, as one picture.
            _paint_new(None, street, scene, seconds)
            p.setOpacity(p.opacity() * (1. - _smooth(fade)))
            _lay(p, street.stand, 0, 0)
    p.restore()
    p.save()
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    # The branch holds still for the moment it takes to make the next wall: working out the light would slow both.
    if street.coming is None or street.light is None:
        street.light = _light(w, h, scene, controller, phase, energy, lamp, levels)
    p.drawImage(QRectF(0, 0, w, h), street.light)
    p.restore()


def _paint_new(p, street, scene, seconds):
    """The new song's sheets going up on the wall as the last one left it. What is up is painted once, into `stand`;
    without a painter that is all of them."""
    if street.stand is None:
        street.stand, street.up = QImage(street.before.under), set()
        with _painting(street.stand) as q:
            _paint_wall(q, street.before, *(street.before.ended or ([(1., 999.)] * len(street.before.tears), 0.)))
    moving_ = []
    for i, sheet in enumerate(scene.slaps):
        since = (seconds - FIRST_SLAP - i * NEXT_SLAP) / SLAP
        if (since >= 1. or p is None) and i not in street.up:
            street.up.add(i)
            with _painting(street.stand) as q:
                sheet.paint(q)
        elif 0. < since < 1.:
            moving_.append((sheet, 1. - _smooth(since), since))
    # The lamp's poster lies over any sheet that touches it, so it only becomes part of the wall when all are up.
    if "lamp" not in street.up and len(street.up) == len(scene.slaps) and (seconds >= UNROLL * .72 + BRUSH or p is None):
        street.up.add("lamp")
        with _painting(street.stand) as q:
            scene.fresh.sheet.paint(q)
    if p is None:
        return
    _lay(p, street.stand, 0, 0)
    for sheet, rest, since in moving_:
        sheet.paint(p, 1. + 5. * rest, 1. + .16 * rest, min(1., since * 4.))
    if "lamp" not in street.up:
        paint_pasting(p, scene, seconds)


@contextmanager
def _painting(image):
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    try:
        yield p
    finally:
        p.end()


def _paint_wall(p, scene, state, phase):
    _lay(p, scene.under, 0, 0)
    image, corner = scene.worn([(grown, skew_of(i, seconds)) for i, (grown, seconds) in enumerate(state)])
    _lay(p, image, corner.x(), corner.y())
    for number, (tear, (grown, seconds)) in enumerate(zip(scene.tears, state)):
        if grown > 0. and (tear.holds or seconds < RIP + FALL):
            if tear.holds and seconds > RIP + 1.5:
                scene.hang(p, tear, number, seconds, phase)
            else:
                paint_strip(p, scene, tear, number, grown, seconds, phase)
