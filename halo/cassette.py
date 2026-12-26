"""Cassette: a clear tape standing on a table by a window, with the song's cover stuck on as its label.

It has been in a glovebox: the plastic is scuffed, the label was put on by hand and has faded at its edges. As the song
goes on the tape runs from the left reel to the right one. How much is on each, and how far the reels have turned,
follow from the song's own place and nothing else: a pause stops them, and a skip winds the tape to the new place. A new
song is a new tape: the old one is lifted out and the next one set down.

Clear plastic is hard to draw and easy to get wrong, so nobody drew it: tools/cassette_render.py built the shell as a
solid and followed the light through it, once, and cassette_light.py keeps what came out, apart for every lamp. Here it
is lit in the song's colours, printed with its cover, and put together with all that moves. Light is added up as light
(linear) and only then turned into a picture. Places on the cassette are in millimetres from its top left corner.
"""
import base64
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import math
import time

import numpy as np
from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import (QBrush, QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF,
                           QRadialGradient, QTransform)

from .film import smooth
from .room_light import _artwork_image, cover_texture, mix, moving, paint_grain, swell, vivid


# --- the cassette, in millimetres from its top left corner --------------------------------------

WIDE, TALL, DEEP = 100.4, 63.8, 8.7
REELS = (28.95, 29.4), (71.45, 29.4)        # the middles of the two reels
CORE, FULL = 11., 24.6                      # a reel without tape, and with all of it
TAPE = 3.8                                  # how wide the tape is
ROLLERS, ROLLER = ((10.4, 56.7), (90., 56.7)), 4.05
STEP = 1.6                                  # how far the thick part at the foot stands out
LABEL, ASKEW = (8.2, 3.7, 91.8, 45.5), .72  # and how many degrees it was stuck on wrong

YAW, PITCH, FAR = math.radians(21.), math.radians(9.5), 430.       # how it stands to you, and how far away
SPEED = 17.                                 # millimetres of tape a second: a calm turn every 4 to 9 seconds
WALL = -300.                                # how far behind it the table ends
FINE = 11                                   # pixels to a millimetre in the parts that are painted here


# --- the tape ------------------------------------------------------------------------------------

def reels(part):
    """How far the tape reaches from the middle of the left and of the right reel, this far through the song."""
    room = FULL * FULL - CORE * CORE
    part = min(1., max(0., part))
    return math.sqrt(FULL * FULL - room * part), math.sqrt(CORE * CORE + room * part)


def turns(position, duration):
    """How far the two reels have turned since the song began, in radians. A full reel turns slower than an empty one."""
    if not duration > 0:
        return position * SPEED / FULL, position * SPEED / CORE
    left, right = reels(position / duration)
    pace = 2. * SPEED * duration / (FULL * FULL - CORE * CORE)
    return pace * (FULL - left), pace * (right - CORE)


class Winding:
    """The place the tape is at. It runs with the song, and is wound there when somebody skips."""

    def __init__(self):
        self.song = self.at = self.shown = None
        self.since = self.begun = self.lasts = 0.
        self.speed = 0.                     # seconds of the song that go by in a second, while it is wound

    def look(self, song, position, duration, still, now=None):
        now = time.monotonic() if now is None else now
        passed, last = min(.25, max(0., now - self.since)), self.shown
        self.since = now
        if still or song != self.song or last is None:
            self.song, self.shown, self.lasts, self.speed = song, position, 0., 0.
            return position
        if self.lasts:
            part = (now - self.begun) / self.lasts
            self.shown = self.at + (position - self.at) * smooth(part)
            if part >= 1.:
                self.lasts = 0.
        else:
            away = position - last
            if abs(away) > 1.2:
                self.at, self.begun = last, now
                self.lasts = .55 + 1.1 * min(1., abs(away) / max(30., duration or 0.))
            elif -.5 < away < 0.:
                pass                        # the player's clock put right by a hair: the tape waits, it never twitches
            else:
                self.shown = position
        self.speed = (self.shown - last) / passed if passed > 0. else 0.
        return self.shown


# --- light ---------------------------------------------------------------------------------------

def _linear(image):
    """A picture as the light it stands for: rows, columns, 3."""
    image = image.convertToFormat(QImage.Format.Format_RGB888)
    rows = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())
    return _BRIGHT[rows[:, :image.width() * 3]].reshape(image.height(), image.width(), 3)


_BRIGHT = np.array([v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in np.arange(256) / 255.], np.float32)


def _shown(light):
    """Light as a screen shows it, 0 to 1: bright things roll off as they do on film, and the darkest sink into black."""
    light = np.maximum(light, 0.)
    light = light * light / (light + .011)
    return np.minimum(light * (1. + light / 9.) / (1. + light), 1.) ** (1 / 2.2)


def _tone(value, strength):
    """A lamp of this colour: as bright as a white one, and only so strong in colour."""
    tone = _BRIGHT[[value.red(), value.green(), value.blue()]] + .02
    tone = tone / float(tone @ np.array([.30, .59, .11], np.float32))
    return ((1. - strength) + np.minimum(tone, 2.6) * strength).astype(np.float32)


def _lamps(first, second):
    """(the daylight at the window, the light in the room behind you): a little of the song is in both."""
    return (np.array([1.05, .98, .88], np.float32) * _tone(first, .30) * 1.55,
            np.array([.80, .90, 1.16], np.float32) * _tone(second, .42) * .46)


@lru_cache(maxsize=1)
def _traced():
    """What cassette_render.py saw, as pictures of 8 bits: name -> (brightest value, picture)."""
    from .cassette_light import PLANES
    return {name: (peak, QImage.fromData(base64.b64decode(data))) for name, (peak, data) in PLANES.items()}


@lru_cache(maxsize=24)
def _plane(name, wide, tall):
    """One of them at this size, as light."""
    from .cassette_light import GAMMA
    peak, image = _traced()[name]
    grey = image.isGrayscale() and not name.startswith("back_k") and not name.startswith("back_r")
    if (image.width(), image.height()) != (wide, tall):
        image = image.scaled(QSize(wide, tall), Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    image = image.convertToFormat(QImage.Format.Format_Grayscale8 if grey else QImage.Format.Format_RGB888)
    rows = np.frombuffer(image.constBits(), np.uint8).reshape(tall, image.bytesPerLine())[:, :wide * (1 if grey else 3)]
    table = (np.arange(256, dtype=np.float32) / 255.) ** GAMMA * peak
    return table[rows].reshape((tall, wide, 1) if grey else (tall, wide, 3))


def _image(rgb, a):
    """Colour and cover, both 0 to 1 and premultiplied, as a picture."""
    pixels = np.empty((*a.shape, 4), np.uint8)
    pixels[..., 3] = (np.clip(a, 0., 1.) * 255. + .5).astype(np.uint8)
    pixels[..., :3] = np.minimum((np.clip(rgb[..., ::-1], 0., 1.) * 255. + .5).astype(np.uint8), pixels[..., 3:4])
    return QImage(pixels.data, a.shape[1], a.shape[0], a.shape[1] * 4, QImage.Format.Format_ARGB32_Premultiplied).copy()


def _glazed(light, through, behind):
    """A picture of clear things: right over black, and right over what usually is behind them."""
    dark, full = _shown(light), _shown(light + through * behind)
    seen = ((full - dark) / np.maximum(_shown(behind), .02)).mean(axis=2)
    return _image(dark, np.maximum(1. - seen, dark.max(axis=2)))


@lru_cache(maxsize=16)
def _cloud(cells, seed, tall=256, wide=384):
    """Soft noise, 0 to 1, that fits to itself on all sides."""
    grid = np.random.default_rng(seed).random((cells, cells * wide // tall)).astype(np.float32)
    y, x = np.arange(tall) * grid.shape[0] / tall, np.arange(wide) * grid.shape[1] / wide
    i, j = y.astype(int), x.astype(int)
    v, u = (y - i)[:, None], (x - j)[None, :]
    v, u = (v * v * (3 - 2 * v)).astype(np.float32), (u * u * (3 - 2 * u)).astype(np.float32)
    below, right = (i + 1) % grid.shape[0], (j + 1) % grid.shape[1]
    return (grid[i][:, j] * (1 - u) + grid[i][:, right] * u) * (1 - v) + (grid[below][:, j] * (1 - u) + grid[below][:, right] * u) * v


# --- the parts that are not in the traced pictures -----------------------------------------------

class Plate:
    """A flat part in millimetres: colour and cover, premultiplied."""

    def __init__(self, left=0., top=0., right=WIDE, bottom=TALL, fine=10):
        self.left, self.top, self.fine = left, top, fine
        columns, rows = round((right - left) * fine), round((bottom - top) * fine)
        self.x = ((np.arange(columns, dtype=np.float32) + .5) / fine + left)[None, :]
        self.y = ((np.arange(rows, dtype=np.float32) + .5) / fine + top)[:, None]
        self.rgb = np.zeros((rows, columns, 3), np.float32)
        self.a = np.zeros((rows, columns), np.float32)

    # Distances to an edge: below nothing inside, above it outside.
    def box(self, left, top, right, bottom, r=0.):
        x = np.abs(self.x - (left + right) / 2) - (right - left) / 2 + r
        y = np.abs(self.y - (top + bottom) / 2) - (bottom - top) / 2 + r
        return np.hypot(np.maximum(x, 0.), np.maximum(y, 0.)) + np.minimum(np.maximum(x, y), 0.) - r

    def disc(self, x, y, r):
        return np.hypot(self.x - x, self.y - y) - r

    def inside(self, away):
        return np.clip(.5 - away * self.fine, 0., 1.)

    @staticmethod
    def line(away, at, wide):
        return np.exp(-((away - at) / wide) ** 2)

    @staticmethod
    def lit(away):
        """0 to 1: how much an edge faces the lamp, up and to the left."""
        down, right = np.gradient(away)
        long = np.maximum(np.hypot(down, right), 1e-6)
        return .5 - .5 * (right * .5 + down * .866) / long

    def part(self, x, y, reach):
        """The square round a point as a plate of its own; what is painted on it is painted on this one."""
        rows, columns = (slice(max(0, round((at - reach - edge) * self.fine)), max(0, round((at + reach - edge) * self.fine)))
                         for at, edge in ((y, self.top), (x, self.left)))
        piece = object.__new__(Plate)
        piece.fine, piece.x, piece.y = self.fine, self.x[:, columns], self.y[rows]
        piece.rgb, piece.a = self.rgb[rows, columns], self.a[rows, columns]
        return piece

    def paint(self, amount, tone):
        """Lay something over it: a grey from 0 to 1 or three of them, as thick as `amount`."""
        amount, tone = np.asarray(amount, np.float32), np.asarray(tone, np.float32)
        self.cut(amount)
        thick = amount[..., None]
        self.rgb += (tone[..., None] if tone.ndim == 2 else tone) * thick
        self.a += amount

    def shine(self, amount):
        """White light on it."""
        self.rgb += amount[..., None]
        np.maximum(self.a, amount * .9, out=self.a)

    def cut(self, amount):
        keep = 1. - amount
        self.rgb *= keep[..., None]
        self.a *= keep

    def picture(self):
        a = np.clip(np.maximum(self.a, self.rgb.max(axis=2)), 0., 1.)
        return _image(np.minimum(self.rgb, a[..., None]), a)


@lru_cache(maxsize=4)
def _hub(blurred=False, plain=False):
    """The white core of a reel with its six short teeth; blurred: as it looks when it is wound at speed.

    plain: only its shape, for the depth of it."""
    edge = CORE + .4
    plate = Plate(-edge, -edge, edge, edge, FINE)
    ring = np.maximum(plate.disc(0., 0., 10.9), -plate.disc(0., 0., 5.35))
    angle, far = np.arctan2(plate.y, plate.x), np.hypot(plate.x, plate.y)
    sixth = math.pi / 3.
    apart = np.abs(np.mod(angle + sixth / 2., sixth) - sixth / 2.) * far
    tooth = np.maximum(np.maximum(apart - .85, 4.15 - far), far - 5.8)
    if plain:
        # Nearly black at the outside, where the tape keeps the light away, and lighter in the open middle.
        plate.paint(plate.inside(np.minimum(ring + .05, tooth)), np.clip(.62 - (far - 5.) * .22, .05, .62))
        return (_spun(plate, far, edge) if blurred else plate).picture()
    plate.paint(plate.inside(np.minimum(ring, tooth)), np.clip(.93 + .05 * (_cloud(9, 3, *far.shape) - .5), 0., 1.))
    # A step where it was turned thinner, and the sprue it was broken from.
    plate.paint(.30 * plate.line(far, 7.25, .22), .25)
    plate.shine(.10 * plate.line(far, 7.65, .2))
    plate.paint(.16 * np.clip(1. - np.abs(far - 6.3) / .8, 0., 1.), .35)
    plate.paint(plate.inside(plate.disc(-6.1, 6.4, .55)) * .45, .45)
    # The clip that holds the end of the tape: a piece of the ring, let in with a hair of a gap round it.
    turn = np.mod(angle - .55 + math.pi, math.tau) - math.pi
    clip = np.maximum(np.maximum(np.abs(turn) * far - 3.1, 8.5 - far), far - 11.2)
    plate.paint(plate.inside(ring) * .85 * plate.line(clip, 0., .13), .06)
    plate.paint(plate.inside(np.maximum(ring, clip + .15)) * .12, .2)
    for side in (-1, 1):
        notch = np.hypot((turn - side * .30) * far, far - 9.6) - .42
        plate.paint(plate.inside(notch) * .5, .15)
    return (_spun(plate, far, edge) if blurred else plate).picture()


def _spun(plate, far, edge):
    """The same everywhere round the middle, as what turns too fast to be seen."""
    rgb, a = plate.rgb[..., 0], plate.a
    rows = np.minimum((far * plate.fine).astype(np.int32), round(edge * plate.fine * 1.5))
    count = np.maximum(np.bincount(rows.ravel()), 1)
    plate.rgb = np.repeat((np.bincount(rows.ravel(), rgb.ravel()) / count)[rows][..., None], 3, axis=2).astype(np.float32)
    plate.a = (np.bincount(rows.ravel(), a.ravel()) / count)[rows].astype(np.float32)
    return plate


@lru_cache(maxsize=1)
def _pack():
    """A full reel of tape from the side: nearly black, wound by a machine that was not perfect."""
    edge = FULL + .3
    plate = Plate(-edge, -edge, edge, edge, FINE)
    far, angle = np.hypot(plate.x, plate.y), np.arctan2(plate.y, plate.x)
    chance = np.random.default_rng(12)
    along = np.arange(2048)
    fine = np.convolve(chance.random(2048), (.25, .5, .25), "same") - .5
    # Turns that stand out a little, in bundles, where it was stopped and started.
    bundles = sum(chance.uniform(.3, 1.) * np.exp(-((along - chance.uniform(900, 2000)) / chance.uniform(3., 26.)) ** 2) * chance.choice((-1, 1)) for _ in range(26))
    fine, bundles = (np.interp(far * 80., along, row).astype(np.float32) for row in (fine, bundles))
    # The window catches the edges of the turns where they run towards it: broad and soft, and stronger on one side.
    def fan(where, wide):
        return np.exp(-((np.mod(angle - where + math.pi, math.tau) - math.pi) / wide) ** 2)
    sheen = .060 * fan(-2.35, .42) + .034 * fan(.75, .50) + .020 * fan(-.5, .8)
    level = .007 + .0025 * fine + .0022 * bundles + sheen * (1. + .30 * fine + .42 * bundles) * (.72 + .28 * far / FULL)
    level = level * (1. + .22 * (_cloud(7, 8, *far.shape) - .5))
    tone = np.array((1.10, .96, .86), np.float32) * np.clip(level, .003, 1.)[..., None]
    return _image(_shown(tone), np.ones(far.shape, np.float32))


@lru_cache(maxsize=1)
def _handled():
    """What years did to the label: paper that shows where the print is rubbed off, a crease, and a stain."""
    left, top, right, bottom = LABEL
    plate = Plate(left, top, right, bottom, FINE)
    shape = plate.a.shape
    paper = plate.box(left, top, right, bottom, 1.7)
    coarse, middle, small = _cloud(9, 21, *shape), _cloud(40, 22, *shape), _cloud(120, 23, *shape)
    # Rubbed along its edges and at two corners more than anywhere.
    near = np.exp(paper / 1.1) + .9 * np.exp(-np.hypot(plate.x - right, plate.y - bottom) / 4.) + .5 * np.exp(-np.hypot(plate.x - left, plate.y - top) / 3.)
    bare = np.clip((near * (.30 + .95 * middle) + .28 * small - .74 + .25 * (coarse - .5)) * 1.9, 0., 1.)
    # The printer stopped a little short of the edge, and not everywhere alike.
    bare = np.maximum(bare, np.clip((paper + .50 + .14 * (coarse - .5) + .05 * (middle - .5)) * 6., 0., 1.))
    fold = (plate.x - 80.6) * .80 + (plate.y - 44.) * .60 + .5 * (middle - .5)
    crease = plate.line(fold, 0., .16) * np.clip((plate.y - 33.5) / 5., 0., 1.)
    bare = np.maximum(bare, crease * np.clip(.35 + small, 0., 1.))
    plate.paint(np.clip(bare, 0., 1.) * .92, np.array((.86, .83, .76), np.float32))
    plate.paint(.10 + .08 * coarse, np.array((.74, .68, .56), np.float32))      # it has yellowed and faded
    plate.paint(.30 * plate.line(fold, .34, .3) * np.clip((plate.y - 33.5) / 5., 0., 1.), 0.)
    chance = np.random.default_rng(6)
    for _ in range(46):                     # small scrapes
        x, y, turn, long = chance.uniform(left, right), chance.uniform(top, bottom), chance.normal(0., .5), chance.gamma(1.5, 1.6)
        near = plate.part(x, y, long + .5)
        u, v = (near.x - x) * math.cos(turn) + (near.y - y) * math.sin(turn), (near.y - y) * math.cos(turn) - (near.x - x) * math.sin(turn)
        near.paint(chance.uniform(.15, .5) * np.clip(1. - np.abs(u) / long, 0., 1.) * near.line(v, 0., .06), np.array((.86, .83, .76), np.float32))
    plate.paint(.05 * small, 0.)            # the grain of the paper
    return plate.picture()


def _print(art, first, second):
    """The label's face before any light falls on it: the middle of the cover, twice as wide as it is high."""
    worn = _handled()
    face = QImage(worn.size(), QImage.Format.Format_ARGB32_Premultiplied)
    p = _brush(face)
    whole = QRectF(face.rect())
    wash = QLinearGradient(whole.topLeft(), whole.bottomRight())
    wash.setColorAt(0, first)
    wash.setColorAt(1, second)
    p.fillRect(whole, wash)
    if not art.isNull():
        ratio = max(whole.width() / art.width(), whole.height() / art.height())
        wide, tall = whole.width() / ratio, whole.height() / ratio
        p.drawImage(whole, art, QRectF((art.width() - wide) / 2, (art.height() - tall) * .46, wide, tall))
    p.drawImage(QPointF(), worn)
    p.end()
    return face


# --- how it stands -------------------------------------------------------------------------------

class Stand:
    """From millimetres on the cassette to pixels in a picture `wide` across: turned, tilted and in perspective."""

    def __init__(self, wide):
        self.scale, self.x, self.y = 1., 0., 0.
        points = [self.at(x, y, z) for x in (0., WIDE) for y in (0., TALL) for z in (-DEEP / 2 - STEP, DEEP / 2 + STEP)]
        left, right = min(q.x() for q in points), max(q.x() for q in points)
        top, bottom = min(q.y() for q in points), max(q.y() for q in points)
        self.scale = wide / (right - left)
        self.x, self.y = -left * self.scale, -top * self.scale
        self.wide, self.tall = wide, (bottom - top) * self.scale

    def at(self, x, y, z):
        x, y = x - WIDE / 2, y - TALL / 2
        x, z = x * math.cos(YAW) + z * math.sin(YAW), z * math.cos(YAW) - x * math.sin(YAW)
        y, z = y * math.cos(PITCH) + z * math.sin(PITCH), z * math.cos(PITCH) - y * math.sin(PITCH)
        near = self.scale * FAR / (FAR - z)
        return QPointF(self.x + x * near, self.y + y * near)

    def plane(self, z, upside_down=False):
        """Everything at one depth, as a transform from millimetres."""
        side = (2 * TALL, TALL) if upside_down else (0., TALL)
        here = QPolygonF([QPointF(0, 0), QPointF(WIDE, 0), QPointF(WIDE, TALL), QPointF(0, TALL)])
        there = QPolygonF([self.at(0, side[0], z), self.at(WIDE, side[0], z), self.at(WIDE, side[1], z), self.at(0, side[1], z)])
        return QTransform.quadToQuad(here, there)

    def near(self, x, y, z):
        """The same close to one point, without perspective, with that point at the origin: all a small part needs."""
        o, a, b = self.at(x, y, z), self.at(x + 1., y, z), self.at(x, y + 1., z)
        return QTransform(a.x() - o.x(), a.y() - o.y(), b.x() - o.x(), b.y() - o.y(), o.x(), o.y())


def _lay(p, image, plate, plane, opacity=1.):
    """A plate's picture on a plane of the cassette."""
    left, top, fine = plate
    p.save()
    p.setOpacity(opacity)
    p.setTransform(QTransform(1. / fine, 0, 0, 1. / fine, left, top) * plane, True)
    p.drawImage(QPointF(), image)
    p.restore()


def _blank(wide, tall):
    image = QImage(max(1, math.ceil(wide)), max(1, math.ceil(tall)), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    return image


def _brush(image):
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    return p


def _stuck(plane):
    """The label's plane: turned by a hair about its middle."""
    left, top, right, bottom = LABEL
    turn = QTransform()
    turn.translate((left + right) / 2, (top + bottom) / 2)
    turn.rotate(ASKEW)
    turn.translate(-(left + right) / 2, -(top + bottom) / 2)
    return turn * plane


COARSE = 480                                # as wide as the quick one is worked out, in pixels


def fineness(wide):
    """How wide the pictures of a cassette are worked out that is to be shown this wide."""
    return min(1500, max(120, round(wide)))


class Tape:
    """One cassette, ready to be drawn: all that stands still in it, at one size, in one song's light."""

    def __init__(self, wide, art, first, second, fine, behind):
        """behind: the room where the cassette will stand, as light, however small."""
        stand = self.stand = Stand(float(min(fine, fineness(wide))))
        self.wound = None                       # (how far, the back with this much tape on both reels)
        day, room = _lamps(first, second)
        w, h = math.ceil(stand.wide), math.ceil(stand.tall)
        size = QRectF(0, 0, w, h)
        behind = _linear(behind.scaled(QSize(w, h), Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation))
        get = lambda name: _plane(name, w, h)
        light = get("back_k") * day + get("back_r") * room
        through = get("back_t") * np.array([.985, .975, .945], np.float32)          # old styrene is a little yellow
        self.back = _glazed(light, through, behind)
        inside = light + through * behind
        face = _print(art, first, second)
        art_ = QImage(w, h, QImage.Format.Format_RGB32)
        art_.fill(QColor(200, 194, 178))
        p = _brush(art_)
        _lay(p, face, (LABEL[0], LABEL[1], FINE), _stuck(stand.plane(DEEP / 2 - .12)))
        p.end()
        printed = _linear(art_)
        light = get("front_k") * day + get("front_r") * room + (get("front_ek") * day + get("front_er") * room) * printed * 1.45
        self.front = _glazed(light, get("front_t"), inside)
        # What the table shows of it: soft, for the table is not a mirror, and nothing of it far down.
        mw, mh = max(8, w // 2), max(8, round(stand.tall * 1.75 / 2))
        get = lambda name: _plane(name, mw, mh)
        art_ = QImage(mw, mh, QImage.Format.Format_RGB32)
        art_.fill(QColor(200, 194, 178))
        p = _brush(art_)
        p.scale(mw / w, mw / w)
        _lay(p, face, (LABEL[0], LABEL[1], FINE), _stuck(stand.plane(DEEP / 2, True)))
        p.end()
        light = get("mirror_k") * day + get("mirror_r") * room + (get("mirror_ek") * day + get("mirror_er") * room) * _linear(art_)
        line = stand.at(WIDE / 2, TALL, 0.).y() * mw / w
        down = np.clip(1. - (np.arange(mh, dtype=np.float32) - line) / (mh * .34), 0., 1.)[:, None] ** 1.6
        self.mirror = _image(_shown(light * .30) * down[..., None], np.clip(1. - get("mirror_t")[..., 0], 0., 1.) * .62 * down)
        # Its shadow, and where the plastic gathers light instead.
        sw, sh = max(8, round(w / 2)), max(8, round((h + w) / 4))
        k, r = _plane("shadow_k", sw, sh)[..., 0], _plane("shadow_r", sw, sh)[..., 0]
        fade = lambda n: np.clip(np.minimum(np.arange(n), n - 1 - np.arange(n)) / (n * .16), 0., 1.).astype(np.float32)
        left = 1. + (.68 * k + .32 * r - 1.) * fade(sh)[:, None] * fade(sw)[None, :]     # it ends before its picture does
        self.shadow = _image(np.clip(left - 1., 0., 1.)[..., None] * .16 * day, np.clip(1. - left, 0., .96) ** .8)
        # The reels have the same light on them.
        lit = _shown((day * .30 + room * .42) / .50)
        dye = QColor.fromRgbF(*(float(min(1., v / max(lit.max(), .9))) for v in lit))
        self.hubs = {blurred: (_dyed(_hub(blurred), dye), _dyed(_hub(blurred, True), dye)) for blurred in (False, True)}
        pack = _dyed(_pack(), dye)
        self.packs = _blank(stand.wide, stand.tall)
        p = _brush(self.packs)
        edge = FULL + .3
        for i, (x, y) in enumerate(REELS):
            p.save()
            half = stand.at(WIDE / 2, y, 0.).x()
            p.setClipRect(QRectF(0, 0, half, stand.tall) if i == 0 else QRectF(half, 0, stand.wide, stand.tall))
            _lay(p, pack, (x - edge, y - edge, FINE), stand.plane(TAPE / 2))
            p.restore()
        p.end()

    def draw(self, p, position, duration, speed):
        """The cassette with its top left corner at the origin, one unit to a pixel of its pictures."""
        part = min(1., max(0., position / duration)) if duration > 0 else .5
        # The tape creeps from reel to reel by a pixel in a second or two: it is drawn again at every small part of one.
        steps = max(1, round(self.stand.scale * (FULL - CORE) * 5.))
        step = round(part * steps)
        if self.wound is None or self.wound[0] != step:
            image = self.back.copy()
            q = _brush(image)
            self._tape(q, reels(step / steps))
            q.end()
            self.wound = step, image
        p.drawImage(QPointF(), self.wound[1])
        for (x, y), r, turn in zip(REELS, reels(part), turns(position, duration)):
            self._core(p, x, y, turn, abs(speed) * SPEED / r)
        p.drawImage(QPointF(), self.front)

    def _tape(self, p, radii):
        """What is wound on both reels, and the way from one to the other."""
        stand = self.stand
        dark, brown = QColor("#0b0908"), QColor("#3a2a21")
        p.setPen(Qt.PenStyle.NoPen)
        # The way of the tape: off the left reel, round the rollers, on to the right one. It is a band, seen on its edge.
        way = _way(*radii)
        for i, ((x0, y0), (x1, y1)) in enumerate(zip(way, way[1:])):
            back = stand.at(x0, y0, -TAPE / 2), stand.at(x1, y1, -TAPE / 2)
            front = stand.at(x0, y0, TAPE / 2), stand.at(x1, y1, TAPE / 2)
            # The coated side is dull, the back of it shines where it turns to the window.
            shine = QLinearGradient(front[0], front[1])
            facing = .5 + .5 * math.sin(math.atan2(y1 - y0, x1 - x0) * 1.5 + .6)
            shine.setColorAt(0, mix(dark, brown, .25 + .5 * facing))
            shine.setColorAt(.4 + .2 * facing, mix(dark, brown, .15 + .85 * facing))
            shine.setColorAt(1, mix(dark, brown, .2 + .4 * facing))
            p.setBrush(shine)
            p.drawPolygon(QPolygonF([back[0], back[1], front[1], front[0]]))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(16, 12, 10, 235), max(1., stand.scale * .13), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPolyline(QPolygonF([stand.at(x, y, TAPE / 2) for x, y in way]))
        p.setPen(Qt.PenStyle.NoPen)
        for (x, y), r in zip(REELS, radii):
            # Its side, from the back to the front, and its face over it.
            deep = max(3, round(TAPE * math.sin(YAW) * stand.scale / 3.))
            for i in range(deep):
                part = i / deep
                p.setBrush(mix(dark, brown, .10 + .75 * math.sin(part * math.pi) ** 2))
                p.drawPath(_round(stand, x, y, r, TAPE * (part - .5)))
            p.setBrush(QBrush(self.packs))
            face = _round(stand, x, y, r, TAPE / 2)
            p.drawPath(face)
            p.setBrush(Qt.BrushStyle.NoBrush)
            rim = QLinearGradient(stand.at(x - r, y - r, 0.), stand.at(x + r, y + r, 0.))
            rim.setColorAt(0, QColor(214, 196, 178, 62))
            rim.setColorAt(.4, QColor(214, 196, 178, 12))
            rim.setColorAt(1, QColor(214, 196, 178, 26))
            p.setPen(QPen(rim, max(.7, stand.scale * .08)))
            p.drawPath(face)
            # The core stands a little proud of the tape: a line of shade round it.
            ring = QPainterPath()
            ring.addEllipse(QPointF(x, y), CORE + .25, CORE + .25)
            p.setPen(QPen(QColor(0, 0, 0, 150), max(1., stand.scale * .4)))
            p.drawPath(stand.plane(TAPE / 2).map(ring))
            p.setPen(Qt.PenStyle.NoPen)

    def _core(self, p, x, y, turn, fast):
        """The white core, as thick as it is, turned to its place. At speed it blurs."""
        stand, blur = self.stand, smooth((fast - 5.) / 14.)
        edge, size = CORE + .4, 1. / FINE
        spin = QTransform().rotateRadians(-turn)
        layers = min(11, max(5, round((TAPE + 1.) * math.sin(YAW) * stand.scale / 1.5)))
        for i in range(layers):
            z = -TAPE / 2 - .3 + i * (TAPE + 1.) / (layers - 1)
            for blurred, much in ((False, 1. - blur), (True, blur)):
                if much <= .01:
                    continue
                p.save()
                p.setOpacity(p.opacity() * much)
                p.setTransform(QTransform(size, 0, 0, size, -edge, -edge) * spin * stand.near(x, y, z), True)
                p.drawImage(QPointF(), self.hubs[blurred][0 if i == layers - 1 else 1])
                p.restore()
        # The light on it stays where it is: more from the window's side, and less under the edge of the shell.
        p.save()
        p.setTransform(stand.near(x, y, z), True)
        sheen = QLinearGradient(-9., -7., 8., 8.)
        sheen.setColorAt(0, QColor(255, 252, 244, 46))
        sheen.setColorAt(.35, QColor(60, 54, 50, 8))
        sheen.setColorAt(1, QColor(22, 19, 22, 78))
        ring = QPainterPath()
        ring.addEllipse(QPointF(), 10.9, 10.9)
        ring.addEllipse(QPointF(), 5.4, 5.4)
        p.fillPath(ring, sheen)
        p.restore()


def _dyed(image, tone):
    """A picture in the light of this colour."""
    image = image.copy()
    p = QPainter(image)
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
    p.setClipRect(image.rect())
    shape = image.copy()
    q = QPainter(shape)
    q.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    q.fillRect(shape.rect(), tone)
    q.end()
    p.drawImage(QPointF(), shape)
    p.end()
    return image


def _round(stand, x, y, r, z):
    """A reel's tape at one depth: a ring, open in the middle."""
    path = QPainterPath()
    path.addEllipse(QPointF(x, y), r, r)
    path.addEllipse(QPointF(x, y), 8., 8.)
    return stand.plane(z).map(path)


def _way(left, right):
    """Where the tape runs, point by point: from the outer side of the left reel to the outer side of the right one."""
    points = []
    for (x, y), r, (rx, ry), side in ((REELS[0], left, ROLLERS[0], -1), (REELS[1], right, ROLLERS[1], 1)):
        dx, dy = rx - x, ry - y
        away = math.hypot(dx, dy)
        # The line that touches both circles on their outer side.
        lean = math.acos(max(-1., min(1., (r - ROLLER) / away)))
        angle = math.atan2(dy, dx) - side * lean
        nx, ny = math.cos(angle), math.sin(angle)
        end = math.pi / 2
        begin = angle if side > 0 else (angle if angle > 0 else angle + math.tau)
        bend = [(rx + ROLLER * math.cos(begin + (end - begin) * i / 6), ry + ROLLER * math.sin(begin + (end - begin) * i / 6))
                for i in range(7)]
        points.append([(x + nx * r, y + ny * r), *bend])
    return points[0] + points[1][::-1]


# --- the room ------------------------------------------------------------------------------------

def layout(w, h, margin, top, bottom):
    """The tape with its credits under it, and the words beside them."""
    body = bottom - top
    credits = 98 if h < 720 else 108
    stand = Stand(100.)
    wide = max(150., min(w * .455, (body - credits - 6.) / stand.tall * 100.))
    tall = wide * stand.tall / 100.
    x = margin + max(0., w * .012)
    y = top - 4. + max(0., (body - tall - credits) * .45)
    words = x + wide + max(34., w * .04)
    below = y + tall + (22 if h < 720 else 30)
    inset = wide * .03
    rect = lambda *values: QRect(*(round(v) for v in values))
    return {
        "cover": rect(x, y, wide, tall),
        "canvas": rect(words, top + 6, w - words - margin, body - 12),
        "song": rect(x + inset, below, wide - inset, 30),
        "artist": rect(x + inset, below + 32, wide - inset, 22),
        "album": rect(x + inset, below + 55, wide - inset, 18),
        "status": rect(words + 8, bottom - 22, w - words - margin - 16, 18),
        "alignment": "left",
        "paints_cover": True,       # it is the label
    }


def _ground(stand, place, x, y):
    """Where a line of sight meets the table: (to the right, towards you) in millimetres, and where it never does."""
    u, v = (x - place.x()) * stand.wide / place.width(), (y - place.y()) * stand.wide / place.width()
    u, v = (u - stand.x) / stand.scale, (v - stand.y) / stand.scale
    cy, sy, cp, sp = math.cos(YAW), math.sin(YAW), math.cos(PITCH), math.sin(PITCH)
    down = v * cp + FAR * sp                    # how fast it falls
    along = (TALL / 2 + FAR * sp) / np.maximum(down, 1e-3)
    z = v * sp - FAR * cp
    dx, dz = u * cy - z * sy, u * sy + z * cy
    ex, ez = -FAR * cp * sy, FAR * cp * cy
    return WIDE / 2 + ex + dx * along, ez + dz * along, down <= 1.


def _air(w, h, placed, first, second, cover):
    """The room without the cassette, small and out of focus, as light."""
    columns = 256
    rows = max(8, round(columns * h / max(1, w)))
    x = ((np.arange(columns, dtype=np.float32) + .5) / columns * w)[None, :]
    y = ((np.arange(rows, dtype=np.float32) + .5) / rows * h)[:, None]
    day, room = _lamps(first, second)
    place, stand = QRectF(placed["cover"]), Stand(100.)
    # The wall is far off and takes its colours from the cover, as if that hung there, quite out of focus.
    if cover is None:
        fade = np.linspace(0., 1., 8, dtype=np.float32)[None, :, None]
        a, b = (_BRIGHT[[tone.red(), tone.green(), tone.blue()]] for tone in (first, second))
        cover = np.repeat(a * (1 - fade) + b * fade, 8, axis=0) * np.linspace(1.1, .5, 8, dtype=np.float32)[:, None, None]
    else:
        cover = cover.astype(np.float32) ** 2.2
    level = float((cover @ np.array([.2126, .7152, .0722], np.float32)).mean())
    pixels = np.ascontiguousarray((np.clip(cover * min(3., .24 / max(.02, level)), 0., 1.) ** (1 / 2.2) * 255).astype(np.uint8))
    print_ = QImage(pixels.data, pixels.shape[1], pixels.shape[0], pixels.shape[1] * 3, QImage.Format.Format_RGB888).copy()
    for size in (7, 24, 96):
        print_ = print_.scaled(QSize(size, size), Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    print_ = _linear(print_.scaled(QSize(columns, rows), Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation))
    s, t = x / w, y / h
    near = np.exp(-((s + .02) / .40) ** 2 - ((t - .16) / .52) ** 2)[..., None]
    wall = (.30 * print_.mean(axis=2, keepdims=True) + .70 * print_) * (day * (.05 + 1.35 * near) + room * .16)
    # The window itself, at the edge of the picture, with a bar across.
    edge = lambda v, at, soft: 1. / (1. + np.exp(np.clip(-(v - at) / soft, -40., 40.)))
    pane = (1. - edge(s, .050, .010)) * (1. - edge(t, .47, .022)) * (1. - .75 * np.exp(-((t - .19) / .016) ** 2))
    wall = wall + (pane + .16 * np.exp(-(np.maximum(s - .03, 0.) / .09) ** 2) * (1. - edge(t, .55, .09)))[..., None] * day * .95
    # The table, and on it the light that comes in past the window's bars.
    across, near_, never = _ground(stand, place, x, y)
    lit = np.exp(-((across + 40.) / 150.) ** 2 - ((near_ + 90.) / 120.) ** 2)
    slant, reach = across + near_ * .52, near_ - across * .10
    field = edge(slant, -205., 7.) * (1. - edge(slant, -34., 9.)) * edge(reach, -205., 9.) * (1. - edge(reach, -28., 8.))
    field = field * (1. - .85 * np.exp(-((slant + 120.) / 7.) ** 2)) * (1. - .8 * np.exp(-((reach + 116.) / 7.) ** 2))
    wood = np.array([.118, .080, .056], np.float32) * (.75 + .25 * _tone(first, .5))
    table = wood * ((.05 + .62 * lit)[..., None] * day + .20 * room + field[..., None] * day * 1.9)
    # Polished once: at this angle it still gives back some of the wall.
    line = int(np.clip(np.argmax(near_[:, columns // 4] > WALL) if (near_[:, columns // 4] > WALL).any() else rows - 1, 1, rows - 1))
    back = np.clip(2 * line - np.arange(rows), 0, rows - 1)
    gone = np.clip(1. - (np.arange(rows) - line) / (rows * .62), 0., 1.)[:, None, None]
    table = table + wall[back] * .16 * gone ** 1.5
    far = np.clip((near_ - WALL) / 46. + .5, 0., 1.) * ~never
    far = (far * far * (3 - 2 * far))[..., None]
    return wall * (1. - far) + table * far


@lru_cache(maxsize=3)
def _wood(w, h, left, top, wide):
    """The table's grain, its dust and its scratches, in focus where the cassette stands: light and shade to lay over it."""
    step = 1 if w <= 1300 else 2
    place, stand = QRectF(left, top, wide, wide * .7), Stand(100.)
    first = max(0, int(top + stand.at(WIDE / 2, TALL, WALL).y() * wide / 100.))
    x = (np.arange(0, w, step, dtype=np.float32) + .5)[None, :]
    y = (np.arange(first, h, step, dtype=np.float32) + .5)[:, None]
    across, near, never = _ground(stand, place, x, y)

    def at(cloud, u, v):
        rows, columns = cloud.shape
        return cloud[np.mod(v.astype(np.int32), rows), np.mod(u.astype(np.int32), columns)]

    bend = at(_cloud(5, 31), across * 1.3 + 900., near * 1.3 + 900.) * 9.
    grain = at(_cloud(64, 32), across * .55 + 900., (near + bend) * 6. + 4000.) - .5
    lines = at(_cloud(128, 33), across * .30 + 900., (near + bend) * 15. + 4000.) - .5
    wide_ = at(_cloud(7, 34), across * .8 + 500., (near + bend) * 2.2 + 900.) - .5
    pores = np.clip(at(_cloud(128, 35), across * 1.6 + 900., near * 17. + 4000.) - .80, 0., 1.) * 4.
    dust = np.clip(at(_cloud(128, 36), across * 9. + 9000., near * 9. + 9000.) - .955, 0., 1.) * 22.
    sharp = np.exp(-np.where(near < 0., near / 60., near / 75.) ** 2)
    value = wide_ * .34 + sharp * (grain * .42 + lines * .34 - pores * .30)
    seen = np.clip((near - WALL) / 60., 0., 1.) * ~never
    value, dust = value * seen, dust * sharp * seen * .20
    a = np.clip(np.maximum(-value, 0.) * .80, 0., .8)
    white = np.clip(np.maximum(value, 0.) * .10 + dust * .5, 0., .5)
    a = np.maximum(a, white)
    layer = _image(white[..., None] * np.array((1., .93, .84), np.float32), a)
    return first, step, layer


def _room(w, h, placed, first, second, cover, ground, scale):
    """(the room as it is shown, and as light where the cassette will stand)."""
    air = _air(w, h, placed, first, second, cover)
    values = _shown(air)
    small = _image(values, np.ones(values.shape[:2], np.float32))
    place = QRectF(placed["cover"])
    sx, sy = small.width() / w, small.height() / h
    image = _blank(w * scale, h * scale)
    p = _brush(image)
    p.scale(image.width() / w, image.height() / h)
    room = QRectF(0, 0, w, h)
    line = place.y() + Stand(100.).at(WIDE / 2, TALL, WALL).y() * place.width() / 100.
    if ground:
        p.drawImage(room, small)
    else:
        # Your own picture is the wall. The table stands before it.
        p.fillRect(room, QColor(6, 6, 9, 72))
        table = small.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        q = QPainter(table)
        q.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        fade = QLinearGradient(0, (line + h * .02) * sy, 0, (line + h * .36) * sy)
        fade.setColorAt(0, QColor(0, 0, 0, 0))
        fade.setColorAt(1, QColor(0, 0, 0, 255))
        q.fillRect(table.rect(), fade)
        q.end()
        p.drawImage(room, table)
    top, step, wood = _wood(round(w), round(h), round(place.x()), round(place.y()), round(place.width()))
    p.drawImage(QRectF(0, top, wood.width() * step, wood.height() * step), wood)
    _shade(p, QRectF(placed["canvas"]), 176 if ground else 186)
    _shade(p, QRectF(placed["song"]).united(QRectF(placed["album"])), 130)
    # A lens gives less light to its corners.
    corner = QRadialGradient(w * .42, h * .46, max(w, h) * .74)
    corner.setColorAt(.45, QColor(0, 0, 0, 0))
    corner.setColorAt(1, QColor(0, 0, 0, 120))
    p.fillRect(room, corner)
    if ground:
        paint_grain(p, room)
    p.end()
    behind = small.copy(max(0, round(place.x() * sx)), max(0, round(place.y() * sy)), max(2, round(place.width() * sx)), max(2, round(place.height() * sy)))
    return image, behind


def _shade(p, rect, strength):
    """A soft dark behind lettering, with no edge to it."""
    p.save()
    p.translate(rect.center())
    p.scale(1., rect.height() / max(1., rect.width()))
    radius = rect.width() * .74
    dark = QRadialGradient(QPointF(), radius)
    for i in range(11):
        dark.setColorAt(i / 10, QColor(0, 0, 0, round(strength * (.5 + .5 * math.cos(math.pi * i / 10)))))
    p.fillRect(QRectF(-radius, -radius, radius * 2, radius * 2), dark)
    p.restore()


_WORKSHOP = ThreadPoolExecutor(1, thread_name_prefix="halo-cassette")
OUT, IN = .42, .75                      # seconds to lift the old tape out, and to set the new one down
AGAIN = .3                              # and at the least between two tapes of one song


class Shelf:
    """The tape that stands in one room, and the one that is about to."""

    def __init__(self):
        self.tape = self.key = self.coming = self.old = None
        self.asked = self.changed = -math.inf
        self.winding = Winding()
        self.room = self.rest = None

    def look(self, wide, art, first, second, calm, behind):
        """(the tape, the one being lifted out or None, how long ago that began)."""
        now = time.monotonic()
        key = (round(wide), art.cacheKey() if not art.isNull() else 0, first.rgb(), second.rgb(), fineness(wide))
        if key != self.key:
            another = self.key is None or self.key[1] != key[1]
            if self.tape is None or calm and another:
                # The first one is wanted at once, and so is any while nothing moves: quickly made, and the fine one follows.
                self.old, self.changed = None, -math.inf
                self.tape, self.key, self.coming = Tape(wide, art, first, second, COARSE, behind), key[:-1] + (min(COARSE, key[-1]),), None
            elif self.coming is None:
                # Its colours follow the song's as they glide, and its size the window's, but not at every step.
                if another or now - self.asked > AGAIN:
                    self.asked = now
                    self.coming = key, _WORKSHOP.submit(Tape, wide, art.copy(), first, second, key[-1], behind)
            elif self.coming[1].done():
                (made, tape), self.coming = self.coming, None
                if made[1] == key[1]:           # or somebody has gone on to yet another song
                    if another:
                        self.old, self.changed = self.tape, now
                    self.tape, self.key = tape.result(), made
        if calm:
            self.changed = -math.inf        # nothing is left hanging in the air
        since = now - self.changed
        if since > OUT + IN:
            self.old = None
        return self.tape, self.old, since

    def ground(self, w, h, placed, first, second, cover, plain, scale, calm):
        """The room without the tape and what is behind it, kept until it changes; while the colours glide it follows them in small steps."""
        now, size, tones = time.monotonic(), (round(w), round(h), round(scale, 3), plain), (first.rgb(), second.rgb(), id(cover))
        if self.room is None or self.room[0] != size or self.room[1] != tones and (calm or now - self.room[2] > .07):
            self.room = size, tones, now, _room(w, h, placed, first, second, cover, plain, scale)
        return self.room[3]

    def settled(self, ground, tape, place):
        """The room with the tape's shadow and its reflection in it, for all the time that it only stands there."""
        if self.rest is None or self.rest[0] is not ground or self.rest[1] is not tape:
            image = ground.copy()
            p = _brush(image)
            size = image.width() / place[0]
            p.scale(size, size)
            _on_table(p, tape, place[1], 0.)
            p.end()
            self.rest = ground, tape, image
        return self.rest[2]


_SHELVES = OrderedDict()


def _shelf(controller):
    held = _SHELVES.pop(id(controller), None) or Shelf()
    _SHELVES[id(controller)] = held
    while len(_SHELVES) > 6:
        _SHELVES.popitem(last=False)
    return held


def paint_cassette(p, w, h, controller, phase, placed, backdrop=False):
    """The whole room behind the words and the credits. With a Background of yours, that is what the tape stands before."""
    still = getattr(controller, "reduced_motion", False)
    track = controller.track
    first, second = vivid(controller)
    data = getattr(track, "artwork", b"")
    art = _artwork_image(data) if isinstance(data, bytes) and data else QImage()
    device = p.deviceTransform()
    scale = max(.2, min(3., math.hypot(device.m11(), device.m12())))
    shelf = _shelf(controller)
    calm = not moving(controller)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    ground, behind = shelf.ground(w, h, placed, first, second, cover_texture(data) if not art.isNull() else None, not backdrop, scale, calm)
    place = QRectF(placed["cover"])
    tape, old, since = shelf.look(place.width() * scale, art, first, second, calm, behind)
    settled = since >= OUT + IN
    p.drawImage(QRectF(0, 0, w, h), shelf.settled(ground, tape, (w, place)) if settled else ground)
    _window(p, w, h, place, first, swell(controller), None if still else phase)
    duration = float(getattr(track, "duration", 0) or 0)
    position = getattr(controller, "position", None)
    position = float(getattr(track, "position", 0.) if position is None else position)
    if not math.isfinite(position) or not math.isfinite(duration):
        position = duration = 0.
    song = (getattr(track, "title", ""), getattr(track, "artist", ""), duration)
    shown = shelf.winding.look(song, position, duration, still)
    if settled:
        _stand(p, tape, place, 0., shown, duration, shelf.winding.speed, False)
    elif old is not None and since < OUT:
        gone = (since / OUT) ** 2
        _stand(p, old, place, -gone, duration, duration, 0.)
    else:
        down = -(1. - min(1., (since - OUT) / IN)) ** 3
        _stand(p, tape, place, down, shown, duration, shelf.winding.speed)


def _window(p, w, h, place, first, energy, phase):
    """What lives in the light: it breathes with the music, and dust drifts through it."""
    day = QColor.fromRgbF(*(float(min(1., v)) for v in _tone(first, .3) * .95))
    if energy > .01:
        reach = w * .36
        pool = QRadialGradient(w * .02, h * .16, reach)
        for at, part in ((0., .17), (.45, .07), (1., 0.)):
            pool.setColorAt(at, _faint(day, part * energy))
        p.fillRect(QRectF(w * .02 - reach, h * .16 - reach, 2 * reach, 2 * reach), pool)
    if phase is None:
        return
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    for i in range(22):
        a, b, c = ((i * n % 997) / 997. for n in (331, 617, 859))
        # Down through the light and up again on warm air, out of focus when it is near.
        x = w * .46 * ((a + phase * (.0022 + .0030 * b) + .02 * math.sin(phase * .21 + i)) % 1.)
        y = h * .66 * ((b + phase * (.0016 + .0026 * c) * (1 if i % 3 else -1) + .015 * math.sin(phase * .17 + 2.1 * i)) % 1.)
        size = place.width() * (.0009 + .0034 * c ** 4)
        seen = max(0., 1. - x / (w * .46)) * (.55 + .45 * math.sin(phase * (.3 + .4 * a) + i)) * (.34 if c < .7 else .13)
        if seen > .01:
            p.setBrush(_faint(day, seen))
            p.drawEllipse(QPointF(x, y), size, size)
    p.restore()


def _faint(tone, opacity):
    value = QColor(tone)
    value.setAlphaF(min(1., max(0., opacity)))
    return value


def _on_table(p, tape, place, lifted):
    """Its shadow, and what the table shows of it."""
    scale = place.width() / tape.stand.wide
    w, h, opacity = tape.stand.wide * scale, tape.stand.tall * scale, p.opacity()
    up = lifted * (place.bottom() + place.height() * .04)
    p.setOpacity(opacity * max(0., 1. + lifted * 3.))
    p.drawImage(QRectF(place.x() - w / 2, place.y() - w / 2, 2 * w, h + w), tape.shadow)
    p.setOpacity(opacity * max(0., 1. + lifted * 1.6))
    p.drawImage(QRectF(place.x(), place.y() - up, w, h * 1.75), tape.mirror)
    p.setOpacity(opacity)


def _stand(p, tape, place, lifted, position, duration, speed, table=True):
    """A tape on the table (0), or lifted off it, up to out of the picture (-1)."""
    if lifted <= -.999:
        return
    up = lifted * (place.bottom() + place.height() * .04)
    if table:
        _on_table(p, tape, place, lifted)
    scale = tape.stand.wide / place.width()         # it may have been made for another size than the window has now
    p.save()
    p.translate(place.x(), place.y() + up)
    p.scale(1. / scale, 1. / scale)
    tape.draw(p, position, duration, speed)
    p.restore()
