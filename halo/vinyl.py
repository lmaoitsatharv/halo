"""Vinyl: a turntable on a desk by a plaster wall, in the evening.

The room is a photograph of something that never was: tools/vinyl_render.py traced it once, and vinyl_light.py holds the
pictures, one for every lamp. Here they are added up in the song's own colours: the light behind the sleeve, the one
behind the frame and the lamp on the desk. What belongs to the song is laid in under the same light: its cover on the
sleeve and on the label, its name in handwriting on the note, and in the frame the cover that played before it.

The picture is put together beside the painting, on a thread, and only copied to the screen after that. What moves is
small: the record, its label and the tonearm, which follows the song. Everything is placed in the units the room was
traced in (see _spot), so painter, layout and tracer always agree.
"""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import base64
import math
from threading import Lock
import time

import numpy as np
from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import (QColor, QImage, QLinearGradient, QPainter, QPixmap, QPolygonF, QRadialGradient, QTransform)
from PySide6.QtWidgets import QWidget

from . import handwriting
from .room_light import _artwork_image, moving, progress, swell, vivid


RPM = 8                         # a slow, calm turn (one every 7.5 s); a real 33 1/3 looked hurried on screen
COARSE = 760                    # pixels across up to which the small pictures are enough
EXPOSURE = 13.5
WALL_LEVEL = .285               # how bright the wall is behind the lyrics, whatever the colour (relative luminance)
SWELL = .34                     # how much more the lamps give at the height of the music
FADE, GLIDE = .7, .2            # seconds from one song's room to the next, and between two shades of one
LIFT, SWING, LOWER = .4, 1.0, .5        # seconds for the arm to go to another place
SPINDLE, PIVOT = (-6., 37.6), (15.2, 24.0)
RECORD, LABEL = 9.22, 5.0       # how high the record's face lies, and how far its label reaches
CARD = 1120                     # pixels across the note
SQUASH = .43                    # how much flatter things on the desk look from where we stand

_ROOM = ThreadPoolExecutor(1, thread_name_prefix="halo-vinyl")
_lock = Lock()


# --- where things are ------------------------------------------------------------------------

def _spot(x, y, z):
    """Where a place in the room (in centimetres) is in the picture (in units)."""
    away = 511. - z
    return QPointF(820. + 5700. * x / away, -1682. + 5700. * (201.5 - y) / away)


def _sleeve_corner(x, y):
    """A place on the front of the sleeve, from its middle: it leans back and faces a little to the right."""
    up, out = y + 15.75, .16
    h, q = up * .99452 + out * .10453 + 1.05, -up * .10453 + out * .99452 + .55
    return _spot(-43. + x * .98901 + q * .14781, h, 45.2 - x * .14781 + q * .98901)


def _note_corner(x, z):
    c, s = math.cos(.048), math.sin(.048)
    return _spot(44.2 + x * c + z * s, 1.27, 41.4 - x * s + z * c)


def _quad(*points):
    return QPolygonF(list(points))


def _onto(wide, high, corners):
    """The transform that lays a picture of this size on four corners, clockwise from its top left."""
    return QTransform.quadToQuad(_quad(QPointF(0, 0), QPointF(wide, 0), QPointF(wide, high), QPointF(0, high)), _quad(*corners))


def _disc(height):
    """From centimetres on a level face to the picture."""
    k = 20.
    return QTransform.quadToQuad(_quad(QPointF(-k, 20), QPointF(k, 20), QPointF(k, 60), QPointF(-k, 60)),
                                 _quad(_spot(-k, height, 20), _spot(k, height, 20), _spot(k, height, 60), _spot(-k, height, 60)))


SLEEVE = tuple(_sleeve_corner(x, y) for x, y in ((-15.75, 15.75), (15.75, 15.75), (15.75, -15.75), (-15.75, -15.75)))
NOTE = tuple(_note_corner(x, z) for x, z in ((-15.6, -15.6), (15.6, -15.6), (15.6, 15.6), (-15.6, 15.6)))
PRINT = tuple(_spot(15.35 + x, 53.9 + y, 3.5) for x, y in ((-13.9, 18.75), (13.9, 18.75), (13.9, -18.75), (-13.9, -18.75)))


def _bar(w, h):
    """The top of the player bar, as every room has it."""
    return h - (124 if h < 720 else 140)


def view(w, h):
    """The part of the room a window shows, in units: all of the desk's things, whatever the window's shape."""
    shape = max(.3, w / max(1., h))
    high = min(1600., 1600. / shape)
    if shape > 16 / 9:
        high = max(900., 0.)
    wide = high * shape
    if wide > 2160.:
        wide, high = 2160., 2160. / shape
    # The turntable stands just clear of the player bar; in a very wide window the frame has to give way for that.
    top = min(120. if high > 880. else 300., max(-330., (803. if h < 720 else 818.) - high * _bar(w, h) / h))
    if top + high > 1270.:
        top = 1270. - high
    left = min(1880. - wide, max(-280., 800. - wide / 2))
    return QRectF(left, top, wide, high)


def layout(w, h):
    seen = view(w, h)
    scale = w / seen.width()

    def rect(left, top, right, bottom):
        x, y = round((left - seen.left()) * scale), round((top - seen.top()) * scale)
        return QRect(x, y, max(1, round((right - seen.left()) * scale) - x), max(1, round((bottom - seen.top()) * scale) - y))
    top = seen.top() + (65.5 if h < 720 else 74) / scale
    # A narrow window shows only the middle of the room: what is cut off there still counts from its edge.
    left, right = max(77., seen.left() + 20 / scale), min(1585., seen.right() - 8 / scale)
    foot = min(765., seen.top() + (h - 126) / scale)
    return {
        "cover": rect(max(SLEEVE[0].x(), seen.left() + 1), SLEEVE[1].y(), SLEEVE[2].x(), min(foot, SLEEVE[3].y())),
        "canvas": rect(left - 17, top, 742, SLEEVE[1].y() - 1),
        "song": rect(1165, 680, right, 725), "artist": rect(1165, 726, right, 760), "album": rect(1165, 761, right, min(795., foot + 30)),
        "status": rect(left, SLEEVE[1].y() - 30, 742, SLEEVE[1].y() - 8),
        "alignment": "left",
        "paints_cover": True, "paints_credits": True, "paints_words": True,
    }


# --- light -----------------------------------------------------------------------------------

_LUMINANCE = np.array([.2126, .7152, .0722], np.float32)


def _linear(value):
    value = np.asarray(value, np.float32)
    return np.where(value <= .04045, value / 12.92, ((value + .055) / 1.055) ** 2.4).astype(np.float32)


def _shown(value):
    """What film makes of so much light, as a share of white on the screen."""
    x = np.maximum(np.asarray(value, np.float32), 0.) * EXPOSURE
    x = np.clip(x * (2.51 * x + .03) / (x * (2.43 * x + .59) + .14), 0., 1.)
    return np.where(x <= .0031308, x * 12.92, 1.055 * np.maximum(x, 1e-9) ** (1 / 2.4) - .055)


STEPS, REACH = 65535, .42       # of the film's table, and the most light it knows


@lru_cache(maxsize=1)
def _film():
    return (_shown(np.linspace(0., REACH, STEPS + 1)) * 255. * 256.).astype(np.uint16)


@lru_cache(maxsize=1)
def _light():
    from . import vinyl_light
    return vinyl_light


def _bytes(name):
    peak, data = _light().PLANES[name]
    return peak, base64.b64decode(data)


@lru_cache(maxsize=1)
def _curve():
    return (np.arange(256, dtype=np.float32) / 255.) ** _light().GAMMA


@lru_cache(maxsize=64)
def tints(first, second):
    """The colour of the four lights for a song's two colours (0xRRGGBB): sleeve, frame, lamp and the rest of the room."""
    warm = np.array([1., .74, .52], np.float32)

    def lamp(rgb):
        rgb = rgb / max(1e-3, float(rgb.max()))
        rgb = rgb * .87 + warm * .13        # no lamp is of one pure colour
        # The eye finds blue and red light darker than it is, and a lamp in those colours is stronger for it.
        return rgb * min(2.4, (.60 / max(.08, float(rgb @ _LUMINANCE))) ** .8)
    a, b = (_linear([(value >> 16 & 255) / 255., (value >> 8 & 255) / 255., (value & 255) / 255.]) for value in (first, second))
    middle = a / max(1e-3, a.max()) * .5 + b / max(1e-3, b.max()) * .5
    rest = lamp(middle) * .55 + warm * .45
    light = np.stack((lamp(a) * 1.15, lamp(a * .7 + b * .3) * .95, lamp(b), rest * .235))
    wall = np.array(_light().WALL, np.float32)
    # Whatever the colours, the wall is as bright behind the words.
    low, high = .2, 5.
    for _ in range(18):
        gain = math.sqrt(low * high)
        level = float(_linear(_shown((light * wall).sum(0) * gain)) @ _LUMINANCE)
        low, high = (gain, high) if level < WALL_LEVEL else (low, gain)
    light = light * gain
    light.setflags(write=False)
    return light


@lru_cache(maxsize=64)
def _ink(first, second):
    """What is printed on the wall, seen in that light: nearly black, with the wall's own warmth."""
    seen = (tints(first, second) * np.array(_light().WALL, np.float32)).sum(0)
    seen = seen / max(1e-6, float(seen.max())) * .0062 + .0012
    return QColor.fromRgbF(*(float(v) for v in np.where(seen <= .0031308, seen * 12.92, 1.055 * seen ** (1 / 2.4) - .055)))


def ink(controller):
    a, b = vivid(controller)
    return _ink(a.rgb() & 0xffffff, b.rgb() & 0xffffff)


# --- the pictures, cut to the window ------------------------------------------------------------

def _planes(image):
    """An image as red, green and blue planes."""
    image = image.convertToFormat(QImage.Format.Format_RGB32)
    rows = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine() // 4, 4)[:, :image.width()]
    return np.ascontiguousarray(rows[..., 2::-1].transpose(2, 0, 1))


def _cut(name, box, seen, wide, high, x0=0, y0=0):
    """A stored picture that covers box, as it falls on the window's pixels (from x0, y0)."""
    peak, data = _bytes(name)
    source = QImage.fromData(data, "JPG")
    target = QImage(wide, high, QImage.Format.Format_RGB32)
    target.fill(0)
    scale = seen[2]
    p = QPainter(target)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.drawImage(QRectF((box[0] - seen[0]) * scale - x0, (box[1] - seen[1]) * scale - y0, (box[2] - box[0]) * scale, (box[3] - box[1]) * scale), source)
    p.end()
    return peak, target


class Cut:
    """All that was traced, in the size of one window."""

    def __init__(self, seen, wide, high, fine):
        light = _light()
        self.seen, self.wide, self.high = seen, wide, high
        self.room = []
        for i in range(4):
            peak, image = _cut(f"room_{i}" if fine else f"small_{i}", light.VIEW, seen, wide, high)
            self.room.append((peak, _planes(image)))
        self.prints = {}
        for name, box in light.PRINTS.items():
            x0, y0 = (max(0, math.floor((box[k] - seen[k]) * seen[2])) for k in (0, 1))
            x1, y1 = (min(edge, math.ceil((box[k + 2] - seen[k]) * seen[2])) for k, edge in ((0, wide), (1, high)))
            if x1 - x0 < 2 or y1 - y0 < 2:
                continue
            falls = []
            for i in range(4):
                peak, image = _cut(f"{name}_{i}" if fine else f"small_{name}_{i}", box, seen, x1 - x0, y1 - y0, x0, y0)
                falls.append((peak, _planes(image)[0]))
            self.prints[name] = (x0, y0, x1, y1), falls


_CUTS = OrderedDict()


def _cut_for(seen, wide, high, fine):
    key = seen, wide, high, fine
    with _lock:
        if key in _CUTS:
            _CUTS.move_to_end(key)
            return _CUTS[key]
    made = Cut(*key)
    with _lock:
        _CUTS[key] = made
        # Small ones are for the cards; of the large ones only the window's own is worth keeping.
        large = [k for k in _CUTS if k[1] > COARSE]
        for old in large[:-1]:
            del _CUTS[old]
        while len(_CUTS) > 5:
            _CUTS.popitem(last=False)
    return made


@lru_cache(maxsize=1)
def _tooth():
    """The grain of the film, which also keeps wide soft shadows from showing steps."""
    noise = np.random.default_rng(11)
    return np.clip(noise.normal(0, 1.05, (512, 512)) * 256. + noise.uniform(0, 256, (512, 512)), -900, 1100).astype(np.int32)


def _developed(light, offset=(0, 0)):
    """Red, green and blue light as a picture."""
    _, high, wide = light.shape
    out = np.empty((high, wide, 4), np.uint8)
    out[..., 3] = 255
    table = _film()
    grain = np.tile(_tooth(), (high // 512 + 1, wide // 512 + 1))[:high, :wide]
    scale = STEPS / REACH
    for channel in range(3):
        index = np.minimum(light[channel] * scale, STEPS).astype(np.int32)
        value = np.take(table, index).astype(np.int32)
        value += grain
        np.clip(value, 0, 65535, out=value)
        out[..., 2 - channel] = value >> 8
    return QImage(out.data, wide, high, wide * 4, QImage.Format.Format_RGB32).copy()


# --- what belongs to the song ------------------------------------------------------------------

def _painter(image):
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.setPen(Qt.PenStyle.NoPen)
    return p


def _square(image, size):
    side = min(image.width(), image.height())
    return image.copy(QRect((image.width() - side) // 2, (image.height() - side) // 2, side, side)).scaled(
        size, size, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)


def _plain_cover(first, second, size=480):
    """For a song without a cover: a sleeve in its two colours."""
    a, b = QColor(first), QColor(second)
    image = QImage(size, size, QImage.Format.Format_RGB32)
    p = _painter(image)
    ground = QLinearGradient(0, 0, size * .3, size)
    ground.setColorAt(0, b.darker(230))
    ground.setColorAt(1, b.darker(420))
    p.fillRect(QRectF(0, 0, size, size), ground)
    sun = QLinearGradient(0, size * .24, 0, size * .78)
    sun.setColorAt(0, a)
    sun.setColorAt(1, b.darker(170))
    p.setBrush(sun)
    p.drawEllipse(QPointF(size * .5, size * .5), size * .27, size * .27)
    p.end()
    return image


def _framed(image):
    """The picture in the frame: a dark print in black and white."""
    wide, high = 556, 750
    out = QImage(wide, high, QImage.Format.Format_RGB32)
    out.fill(QColor(9, 8, 8))
    if not image.isNull():
        grey = _square(image, wide).convertToFormat(QImage.Format.Format_Grayscale8)
        p = _painter(out)
        p.drawImage(0, high - wide, grey)
        p.fillRect(QRectF(0, 0, wide, high), QColor(6, 5, 5, 96))
        p.end()
    return out


@lru_cache(maxsize=12)
def _note(title, artist, album):
    """The top sheet of the pile, with the song's name on it by hand."""
    image = QImage(CARD, CARD, QImage.Format.Format_RGB32)
    image.fill(QColor(228, 225, 218))
    if " ".join(album.split()).casefold() == " ".join(title.split()).casefold():
        album = ""          # a single is called like its album: once is enough
    tall = CARD * SQUASH
    box = QRectF(96, 50, CARD - 96 - 74, tall - 50 - 44)
    seed = 7
    chosen = None
    # All of it as large as it goes; when that would be small, the album is left out, and then the artists are cut short.
    for lines, smallest in (((title, artist, album), 60), ((title, artist, ""), 48)):
        for size in range(100, smallest - 1, -4):
            parts = []
            for text, big, most, number in zip(lines, (size, size * .68, size * .68), (3, 2, 1), (0, 400, 800)):
                made, whole = handwriting.rows(text, big, box.width(), most, seed + number) if text.strip() else ([], True)
                if not whole:
                    break
                parts.append((made, big, number))
            if len(parts) == 3 and sum(len(made) * big * 1.36 + (big * .16 if made else 0) for made, big, _ in parts) <= box.height():
                chosen = parts
                break
        if chosen:
            break
    if not chosen:
        chosen = []
        for text, big, most, number in ((title, 56., 3, 0), (artist, 42., 1, 400)):
            made = handwriting.fitted(text, (big, big * .92), box.width(), most, seed + number)
            chosen.append((made[1], made[0], number))
    p = _painter(image)
    p.scale(1., 1. / SQUASH)
    p.setBrush(QColor(22, 19, 18, 236))
    used = sum(len(made) * big * 1.36 + (big * .16 if made else 0) for made, big, _ in chosen)
    y = box.top() + max(0., box.height() - used) * .4
    for made, big, number in chosen:
        if made:
            y = handwriting.write(p, made, QRectF(box.left(), y, box.width(), box.height()), big, 1.36, seed + number) + big * .16
    p.end()
    return image


_BEFORE = []                    # the covers of the last two songs: the frame holds the one before


def _earlier(data):
    """The cover that played before this one; until there is one, this one."""
    if data and (not _BEFORE or _BEFORE[-1] != data):
        _BEFORE.append(data)
        del _BEFORE[:-2]
    if data and len(_BEFORE) == 2:
        return _BEFORE[0]
    return data or (_BEFORE[-1] if _BEFORE else b"")


# --- one finished picture ----------------------------------------------------------------------

class Plate:
    """The room with one song in it, lit in its colours, in the size of one window."""

    def __init__(self, key, cover, earlier):
        seen, wide, high, fine, colours, _, _, words = key
        self.key = key
        self.seen = seen
        self.light = tints(*colours)
        cut = _cut_for(seen, wide, high, fine)
        curve = _curve()
        lamps, rest = np.zeros((3, high, wide), np.float32), None
        for i, (peak, planes) in enumerate(cut.room):
            table = np.outer(self.light[i], curve * peak).astype(np.float32)
            if i < 3:
                for channel in range(3):
                    lamps[channel] += np.take(table[channel], planes[channel])
            else:
                rest = np.stack([np.take(table[channel], planes[channel]) for channel in range(3)])
        art = cover if not cover.isNull() else _plain_cover(*colours)
        self.art = _square(art, max(24, round(108 * seen[2])))      # no finer than the label shows it
        self.label = None
        # A cover keeps its own colours: the room's light on it is nearly white, and a little stronger than on the rest.
        plain = np.array([1., .92, .82], np.float32)
        level = float(self.light[3] @ _LUMINANCE)
        own = (self.light[3] / level * .25 + plain / float(plain @ _LUMINANCE) * .75) * level
        for name, (box, falls) in cut.prints.items():
            x0, y0, x1, y1 = box
            lights = [*self.light[:3], own * {"sleeve": 2.1, "label": 1.9, "note": 1.35, "print": 1.}[name]]
            on = [np.multiply.outer(lights[i], np.take(curve * peak, plane)).astype(np.float32) for i, (peak, plane) in enumerate(falls)]
            if name == "label":
                shown = _shown((on[0] + on[1] + on[2] + on[3]) * .80)
                out = np.zeros((y1 - y0, x1 - x0, 4), np.uint8)
                out[..., 3] = 255
                out[..., :3] = (shown[::-1].transpose(1, 2, 0) * 255. + .5).astype(np.uint8)
                self.label = box, QImage(out.data, x1 - x0, y1 - y0, (x1 - x0) * 4, QImage.Format.Format_RGB32).copy()
                continue
            if name == "sleeve":
                picture, corners = art, SLEEVE
                size = max(48, round(math.dist((SLEEVE[0].x(), SLEEVE[0].y()), (SLEEVE[1].x(), SLEEVE[1].y())) * seen[2]))
                picture = _square(art, min(size, 1200))
            elif name == "note":
                picture, corners = _note(*words), NOTE
                size = max(64, round((NOTE[1].x() - NOTE[0].x()) * seen[2] * 1.15))
                if size < CARD:
                    picture = picture.scaled(size, size, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
            else:
                picture, corners = _framed(earlier if not earlier.isNull() else QImage()), PRINT
            paint = self._laid(picture, corners, box)
            paper = _linear(np.arange(256) / 255.) * .92
            paint = np.take(paper, paint)
            lamps[:, y0:y1, x0:x1] += paint * (on[0] + on[1] + on[2])
            rest[:, y0:y1, x0:x1] += paint * on[3]
        self.picture = _developed(lamps + rest)
        self.bright = _developed(lamps * (1. + SWELL) + rest)
        self.pixmaps = None
        self._arms = OrderedDict()

    def _laid(self, picture, corners, box):
        """A picture laid on its corners, on the pixels of box; it runs on a little past its edge, which the light has."""
        x0, y0, x1, y1 = box
        target = QImage(x1 - x0, y1 - y0, QImage.Format.Format_RGB32)
        target.fill(QColor(20, 20, 20))
        p = _painter(target)
        w, h = picture.width(), picture.height()
        p.translate(-x0, -y0)
        p.scale(self.seen[2], self.seen[2])
        p.translate(-self.seen[0], -self.seen[1])
        p.setTransform(_onto(w, h, corners), True)
        p.drawImage(QRectF(-w * .012, -h * .012, w * 1.024, h * 1.024), picture)
        p.drawImage(0, 0, picture)
        p.end()
        return _planes(target)

    def shown(self):
        """The two pictures for the screen; made where they are painted."""
        if self.pixmaps is None:
            self.pixmaps = QPixmap.fromImage(self.picture), QPixmap.fromImage(self.bright)
            self.picture = self.bright = None
        return self.pixmaps

    def arm(self, number):
        """(box, the arm, its shadow) where it was traced, in this light."""
        if number in self._arms:
            self._arms.move_to_end(number)
            return self._arms[number]
        light, curve = _light(), _curve()
        box = light.ARMS[number][1]
        paint, falls, seen, shades = _arm_parts(number)
        total = np.zeros((3, *seen.shape), np.float32)
        for i, (peak, plane) in enumerate(falls):
            total += np.multiply.outer(self.light[i], np.take(curve * peak, plane)).astype(np.float32)
        shown = _shown(total * paint) * seen
        out = np.empty((*seen.shape, 4), np.uint8)
        out[..., :3] = (shown[::-1].transpose(1, 2, 0) * 255. + .5).astype(np.uint8)
        out[..., 3] = (seen * 255. + .5).astype(np.uint8)
        out[..., :3] = np.minimum(out[..., :3], out[..., 3:])
        arm = QImage(out.data, seen.shape[1], seen.shape[0], seen.shape[1] * 4, QImage.Format.Format_ARGB32_Premultiplied).copy()
        weight = [float(self.light[i] @ _LUMINANCE) * light.DECK[i] for i in range(4)]
        kept = (shades[0] * weight[0] + weight[1] + shades[1] * weight[2] + shades[2] * weight[3]) / max(1e-9, sum(weight))
        dark = np.zeros((*kept.shape, 4), np.uint8)
        dark[..., 3] = (np.clip(1. - kept ** (1 / 2.2), 0., 1.) * 255. + .5).astype(np.uint8)
        shade = QImage(dark.data, kept.shape[1], kept.shape[0], kept.shape[1] * 4, QImage.Format.Format_ARGB32_Premultiplied).copy()
        self._arms[number] = QRectF(QPointF(*box[:2]), QPointF(*box[2:])), arm, shade
        while len(self._arms) > 2:
            self._arms.popitem(last=False)
        return self._arms[number]


@lru_cache(maxsize=3)
def _arm_parts(number):
    curve = _curve()

    def plane(name):
        peak, data = _bytes(f"arm_{number}_{name}")
        return peak, _planes(QImage.fromData(data, "JPG"))
    falls = [(peak, planes[0]) for peak, planes in (plane(str(i)) for i in range(4))]
    return np.take(curve, plane("paint")[1]), falls, np.take(curve, plane("seen")[1][0]), [np.take(curve, plane(f"shade_{i}")[1][0]) for i in (0, 2, 3)]


@lru_cache(maxsize=1)
def _worn():
    """What turns with the record: its gloss is never quite even, and it has been played before. Black, thin or thick."""
    size = 460
    y, x = (np.mgrid[0:size, 0:size].astype(np.float32) + .5) / size * 2 - 1
    r, a = np.hypot(x, y) * 15.1, np.arctan2(y, x)
    rng = np.random.default_rng(3)
    wave = sum(rng.uniform(.5, 1.) / k ** .5 * np.sin(k * a + rng.uniform(0, 6.3) + .25 * np.sin(r * .7 + k)) for k in (1, 2, 3, 5, 8, 13))
    wave = (wave - wave.min()) / (wave.max() - wave.min())
    on = np.clip((r - 5.15) / .25, 0, 1) * np.clip((14.85 - r) / .3, 0, 1)
    dark = np.zeros((size, size, 4), np.uint8)
    dark[..., 3] = (wave ** 1.4 * on * 96).astype(np.uint8)
    image = QImage(dark.data, size, size, size * 4, QImage.Format.Format_ARGB32_Premultiplied).copy()
    p = _painter(image)
    middle = size / 2
    for _ in range(46):         # dust
        way, far = rng.uniform(0, math.tau), rng.uniform(5.6, 14.4) / 15.1 * middle
        p.setBrush(QColor(214, 200, 186, int(rng.integers(16, 52))))
        p.drawEllipse(QPointF(middle + math.cos(way) * far, middle + math.sin(way) * far), rng.uniform(.7, 1.5), rng.uniform(.7, 1.5))
    p.setBrush(Qt.BrushStyle.NoBrush)
    for _ in range(9):          # hairlines, along the groove
        far, start, reach = rng.uniform(6, 14) / 15.1 * middle, rng.uniform(0, 360), rng.uniform(4, 22)
        p.setPen(QColor(200, 188, 176, int(rng.integers(12, 30))))
        p.drawArc(QRectF(middle - far, middle - far, far * 2, far * 2), round(start * 16), round(reach * 16))
    p.end()
    return image


# --- the room on one surface -------------------------------------------------------------------

class Arm:
    """How far in the arm stands (0 to 1) and how high it is held (0 to 1)."""

    def __init__(self):
        self.at = self.start = None
        self.away = False
        self.since = -math.inf

    def look(self, target, calm, now):
        if self.at is None or calm:
            self.at, self.since, self.away = target, -math.inf, False
            return self.at, 0.
        t = now - self.since
        if t > LIFT + SWING + LOWER:
            if self.away or abs(target - self.at) < .03:
                self.at, self.away = target, False
                return self.at, 0.
            self.start, self.since, self.away, t = self.at, now, True, 0.
        way = _ease((t - LIFT * .7) / SWING)
        self.at = self.start + (target - self.start) * way
        return self.at, _ease(t / LIFT) * (1. - _ease((t - LIFT * .7 - SWING) / LOWER))


def _ease(t):
    t = min(1., max(0., t))
    return t * t * (3 - 2 * t)


class Table:
    """What one surface shows now, and what is being put together for it."""

    def __init__(self):
        self.plate = self.old = self.coming = None
        self.since, self.over = -math.inf, GLIDE
        self.arm = Arm()

    def look(self, key, cover, earlier, at_once, calm, still, now):
        """(the picture, the one before it or None, how far the new one has come)."""
        same = self.plate is not None and self.plate.key == key
        small = key[1] <= COARSE        # made in a moment
        if not same and (self.plate is None or at_once or small and calm):
            if at_once or small:
                self.plate = Plate(key, cover, earlier)
            else:
                # Something is wanted on the screen at once: a coarse one first, and the fine one follows.
                (left, top, scale), wide, high = key[:3]
                less = 640 / wide
                self.plate = Plate(((left, top, scale * less), 640, round(high * less), False, *key[4:]), cover, earlier)
            self.old, self.coming, self.since = None, None, -math.inf
            return self.plate, None, 1.          # on the screen first; what is finer is begun with the next frame
        elif self.coming is not None and self.coming[1].done():
            (made, job), self.coming = self.coming, None
            if made[:3] == key[:3]:
                plate = job.result()
                another = plate.key[5:] != self.plate.key[5:]
                sized = self.plate.key[3] and plate.key[:3] != self.plate.key[:3]
                self.old = None if still or sized else self.plate
                self.over, self.since, self.plate = FADE if another else GLIDE, now, plate
                same = plate.key == key
        if not same and not at_once and self.coming is None and self.plate.key != key:
            self.coming = key, _ROOM.submit(Plate, key, cover.copy(), earlier.copy())
        part = (now - self.since) / self.over
        if part >= 1.:
            self.old = None
        return self.plate, self.old, _ease(part)


_TABLES = OrderedDict()


def _table(controller):
    held = _TABLES.pop(id(controller), None) or Table()
    _TABLES[id(controller)] = held
    while len(_TABLES) > 6:
        _TABLES.popitem(last=False)
    return held


def settle():
    """Wait for the rooms being put together (for pictures that are taken once)."""
    for table in _TABLES.values():
        if table.coming is not None:
            table.coming[1].result()


def paint_vinyl(p, w, h, controller, phase, placed=None, backdrop=False):
    track = controller.track
    now = time.monotonic()
    still = bool(getattr(controller, "reduced_motion", False))
    a, b = vivid(controller)
    data = getattr(track, "artwork", b"")
    data = data if isinstance(data, bytes) else b""
    cover = _artwork_image(data)
    data = data if not cover.isNull() else b""
    before = _earlier(data)
    earlier = _artwork_image(before) if before else QImage()
    device = p.deviceTransform()
    fine = max(.2, min(4., math.hypot(device.m11(), device.m12())))
    area = view(w, h)
    wide, high = max(8, round(w * fine)), max(8, round(h * fine))
    seen = round(area.left(), 3), round(area.top(), 3), wide / area.width()
    words = tuple(" ".join(str(getattr(track, name, "") or "").split()) for name in ("title", "artist", "album"))
    key = (seen, wide, high, wide > COARSE, (a.rgb() & 0xffffff, b.rgb() & 0xffffff), cover.cacheKey() if data else 0, before and hash(before), words)
    table = _table(controller)
    # A picture that is only taken once, such as a test's, waits for the finished room.
    at_once = not isinstance(p.device(), QWidget)
    calm = not moving(controller)
    plate, old, part = table.look(key, cover, earlier, at_once, calm, still, now)
    where, lifted = table.arm.look(progress(controller), calm or at_once, now)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    opacity = p.opacity()

    def lay(pixmap, share):
        if share <= .004:
            return
        p.save()
        p.setOpacity(opacity * share)
        if (plate.key[1], plate.key[2]) == (wide, high) and pixmap.size() == plate.shown()[0].size():
            p.scale(1. / fine, 1. / fine)       # pixel on pixel
            p.drawPixmap(0, 0, pixmap)
        else:
            p.drawPixmap(QRectF(0, 0, w, h), pixmap, QRectF(pixmap.rect()))
        p.restore()
    base, bright = plate.shown()
    lay(base, 1.)
    lay(bright, swell(controller))
    if old is not None:
        lay(old.shown()[0], 1. - part)
    # From here on everything is in the room's own units.
    p.save()
    scale = w / area.width()
    p.scale(scale, scale)
    p.translate(-area.topLeft())
    face = _disc(RECORD)
    turn = (phase * RPM * 6.) % 360.
    p.save()
    p.setTransform(face, True)
    p.translate(*SPINDLE)
    p.rotate(turn)
    p.drawImage(QRectF(-15.1, -15.1, 30.2, 30.2), _worn())
    p.restore()
    _label(p, plate, face, turn)
    _tonearm(p, plate, where, lifted, opacity)
    p.restore()


def _label(p, plate, face, turn):
    """The cover on the label, turning in light that stays where it is."""
    if plate.label is None:
        return
    (x0, y0, x1, y1), falls = plate.label
    image = QImage(x1 - x0, y1 - y0, QImage.Format.Format_RGB32)
    image.fill(0)
    q = _painter(image)
    q.translate(-x0, -y0)
    q.scale(plate.seen[2], plate.seen[2])
    q.translate(-plate.seen[0], -plate.seen[1])
    q.setTransform(face, True)
    q.translate(*SPINDLE)
    q.rotate(turn)
    side = LABEL * 1.03
    q.drawImage(QRectF(-side, -side, 2 * side, 2 * side), plate.art)
    q.resetTransform()
    q.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
    q.drawImage(0, 0, falls)
    q.end()
    p.save()
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
    p.drawImage(QRectF(plate.seen[0] + x0 / plate.seen[2], plate.seen[1] + y0 / plate.seen[2], (x1 - x0) / plate.seen[2], (y1 - y0) / plate.seen[2]), image)
    p.restore()


def arm_angle(fraction):
    """Which way the arm points when so much of the song has played (radians, from the pivot)."""
    angles = [angle for angle, _ in _light().ARMS]
    return float(np.interp(fraction, np.linspace(0., 1., len(angles)), angles))


def _tonearm(p, plate, where, lifted, opacity):
    arms = _light().ARMS
    number = round(min(1., max(0., where)) * (len(arms) - 1))
    box, arm, shade = plate.arm(number)
    turn = math.degrees(arm_angle(where) - arms[number][0])
    for picture, height, up, share in ((shade, RECORD, -.35 * lifted, 1. - .35 * lifted), (arm, 11.4, 1.5 * lifted, 1.)):
        # Between the places it was traced at, the arm is swung about its pivot, in its own plane.
        level = _disc(height)
        about = QTransform()
        about.translate(*PIVOT)
        about.rotate(turn)
        about.translate(-PIVOT[0], -PIVOT[1])
        p.save()
        p.setOpacity(opacity * share)
        p.translate(0, -up * 11.7)
        p.setTransform(level.inverted()[0] * about * level, True)
        p.drawImage(box, picture)
        p.restore()
