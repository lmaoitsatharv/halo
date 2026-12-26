"""Gallery: an exhibition made out of the song's cover, which you walk through as the song goes on.

The cover hangs large and lit, the only bright thing in a dark room. Further along the wall, in the half dark, hang
pictures made from it: in dots, in turned rings, in cut strips, as fields of colour. Where the song takes a breath
you walk on, the next picture comes up to you and its light goes on. Every picture lights the wall and the floor
with its own colours.

Which picture you are at follows the song's own place, so a seek or a pause always shows the right one; only the
slow sway of the view runs on Halo's motion clock. Everything hangs in real depth: places are worked out along a
curved wall and drawn in perspective. Light is worked out small and enlarged; pictures are drawn at full size.
"""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import math
import time

import numpy as np
from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPolygonF, QRadialGradient, QTransform

from .film import rich, smooth
from .room_light import _artwork_image, _sample, colour, moving, paint_grain, swell, vivid


SIZE = 640                      # pixels along a picture's side
SHOW = ("cover", "dots", "rings", "cover", "strips", "fields")      # what hangs along the wall, over and over
WALK = 2.6                      # seconds to walk on to the next picture
EARLY = .7                      # and how long before a line you set off when there was no time before it
STAY, LONG = 9., 17.            # seconds at a picture: at the least, and when any new line will do
BREATH = 2.2                    # seconds without words that count as the song taking a breath
ALONE = 15.                     # seconds at each picture when the song has no lyrics
GAP = 1.66                      # from picture to picture along the wall, in picture sides
TURN, CURVE, FARTHEST = 11., 27., 50.       # degrees the wall turns away: where you stand, more for each picture on
THICK = .045                    # how far a picture stands off the wall, in picture sides
AHEAD = 5                       # pictures you can see further along
DIM = .60, .42                  # the light on the next picture, and on those far off
COLUMNS = 224                   # of the small picture of all the light
RAMP = 1.1                      # seconds for the lights to come up on a new song's pictures


# --- the walk ----------------------------------------------------------------------------

_PLANS = {}


def _over(line, following):
    """When a line's last word is over, as far as the lyrics tell."""
    end = max([getattr(line, "end", None) or 0., *(word.end or 0. for word in getattr(line, "words", ()) or ())])
    return min(end if end > line.time else math.inf, following, line.time + 7.)


def stops(lines):
    """The moments you set off for the next picture: where the song takes a breath, never sooner than STAY."""
    held = _PLANS.get(id(lines))
    if held is not None and held[0] is lines and held[1] == len(lines):
        return held[2]
    sung = [(line.time, _over(line, lines[i + 1].time if i + 1 < len(lines) else math.inf))
            for i, line in enumerate(lines) if line.text.strip()]
    result, since = [], 0.
    for (_, over), (begin, _) in zip(sung, sung[1:]):
        # In a breath there is time to walk before the next words; without one you set off just ahead of them.
        breath = begin - over >= BREATH
        moment = max(over, begin - WALK) if breath else begin - EARLY
        if moment - since >= (STAY if breath else LONG):
            since = moment
            result.append(since)
    if len(_PLANS) >= 6:
        _PLANS.clear()
    _PLANS[id(lines)] = (lines, len(lines), result)
    return result


def walked(lines, position):
    """How many pictures you have passed: a whole number while you stand at one."""
    if any(line.text.strip() for line in lines):
        moments = stops(lines)
        passed = sum(moment <= position for moment in moments)
        return max(0, passed - 1) + smooth((position - moments[passed - 1]) / WALK) if passed else 0.
    passed = math.floor(max(0., position) / ALONE)
    return passed - 1 + smooth((position - passed * ALONE) / WALK) if passed else 0.


# --- the pictures ------------------------------------------------------------------------

def _array(image):
    """A picture's middle square as SIZE x SIZE x 3 floats."""
    side = min(image.width(), image.height())
    square = image.copy(QRect((image.width() - side) // 2, (image.height() - side) // 2, side, side))
    square = square.scaled(QSize(SIZE, SIZE), Qt.AspectRatioMode.IgnoreAspectRatio,
                           Qt.TransformationMode.SmoothTransformation).convertToFormat(QImage.Format.Format_RGB888)
    rows = np.frombuffer(square.constBits(), np.uint8).reshape(SIZE, square.bytesPerLine())
    return rows[:, :SIZE * 3].reshape(SIZE, SIZE, 3).astype(np.float32) / 255.


def _image(values):
    pixels = np.empty((*values.shape[:2], 4), np.uint8)
    pixels[..., :3] = (np.clip(values[..., ::-1], 0., 1.) * 255. + .5).astype(np.uint8)
    pixels[..., 3] = 255
    return QImage(pixels.data, pixels.shape[1], pixels.shape[0], pixels.shape[1] * 4,
                  QImage.Format.Format_ARGB32_Premultiplied).copy()


def _blocks(values, count):
    """The picture as count x count averages."""
    step = values.shape[0] // count
    side = step * count
    return values[:side, :side].reshape(count, step, count, step, 3).mean(axis=(1, 3))


@lru_cache(maxsize=1)
def _places():
    y, x = np.mgrid[0:SIZE, 0:SIZE].astype(np.float32)
    return x, y


@lru_cache(maxsize=1)
def _spots():
    """(how far every pixel is from the middle of its spot, which spot that is, where the spots' middles are)."""
    x, y = _places()
    cell, turn = SIZE / 32., math.radians(18)
    across, down = (x * math.cos(turn) + y * math.sin(turn)) / cell, (y * math.cos(turn) - x * math.sin(turn)) / cell
    column, row = np.floor(across), np.floor(down)
    distance = np.hypot(across - column - .5, down - row - .5) * cell
    column, row = column.astype(np.int32), row.astype(np.int32)
    left, top, wide = column.min(), row.min(), column.max() - column.min() + 1
    tall = row.max() - top + 1
    middle_x, middle_y = np.arange(wide) + left + .5, (np.arange(tall) + top + .5)[:, None]
    u = (middle_x * math.cos(turn) - middle_y * math.sin(turn)) * cell / SIZE
    v = (middle_x * math.sin(turn) + middle_y * math.cos(turn)) * cell / SIZE
    return distance, (row - top) * wide + column - left, u.astype(np.float32), v.astype(np.float32)


def _dots(cover, first, second):
    """The cover in round spots of its own colours: small in its shadows, touching in its light."""
    distance, which, u, v = _spots()
    small = _blocks(cover, 32)
    low, high = np.percentile(small.max(axis=2), (4, 96))
    spot = _sample(small, u, v).reshape(-1, 3)
    peak = spot.max(axis=1)
    light = np.clip((peak - low) / max(.12, high - low), 0., 1.)
    radius = (SIZE / 32. * (.15 + .38 * np.sqrt(light))).astype(np.float32)
    spot = np.clip(spot * (.4 + .6 * np.maximum(light, .3) / np.maximum(peak, .08))[:, None], 0., 1.)
    ground = np.array(first, np.float32) * .13
    ink = np.clip(radius[which] - distance + .5, 0., 1.)[..., None]
    return ground + (spot - ground)[which] * ink


@lru_cache(maxsize=1)
def _turned():
    """(where every pixel of the rings comes from, how light it is there)."""
    x, y = _places()
    middle = (SIZE - 1) / 2
    dx, dy = x - middle, y - middle
    count, width = 7, SIZE * .47 / 7
    far = np.hypot(dx, dy)
    ring = np.floor(far / width)
    angle = np.where(ring < count, (count - ring) * math.radians(24), 0.)
    from_x = np.clip((dx * np.cos(angle) - dy * np.sin(angle) + middle).round(), 0, SIZE - 1).astype(np.int32)
    from_y = np.clip((dx * np.sin(angle) + dy * np.cos(angle) + middle).round(), 0, SIZE - 1).astype(np.int32)
    # Every ring lies a little under the one inside it.
    inward = far - np.minimum(ring, count) * width
    shade = 1. - .62 * np.exp(-inward / (SIZE * .014)) * (ring >= 1)
    return from_y * SIZE + from_x, shade.astype(np.float32)[..., None]


def _rings(cover, first, second):
    """The cover cut in rings, each one turned a little further than the one round it."""
    place, shade = _turned()
    return cover.reshape(-1, 3)[place] * shade


def _strips(cover, first, second):
    """The cover cut in upright strips that have slipped past each other."""
    count = 11
    values = np.empty_like(cover)
    edges = np.linspace(0, SIZE, count + 1).round().astype(int)
    for i, (left, right) in enumerate(zip(edges, edges[1:])):
        slip = (1 if i % 2 else -1) * (.05 + .10 * math.sin(math.pi * (i + .5) / count)) * SIZE
        strip = np.roll(cover[:, left:right], round(slip), axis=0)
        if i % 2:
            strip = strip * .72         # the ones behind
            edge = np.arange(right - left, dtype=np.float32)
            shade = 1. - .6 * np.exp(-np.minimum(edge, edge[::-1]) / 5.)
            strip = strip * shade[None, :, None]
        values[:, left:right] = strip
    return values


def _strongest(part):
    """The colour a part of the picture is remembered by."""
    flat = part.reshape(-1, 3)
    peak, floor = flat.max(axis=1), flat.min(axis=1)
    weight = (peak - floor) * (.3 + peak) + .004
    return (flat * weight[:, None]).sum(axis=0) / weight.sum()


def _fields(cover, first, second):
    """What is left of the cover from far away: three fields of its colours, brushed on one over the other."""
    side = SIZE // 2
    small = _blocks(cover, 40)
    noise = np.random.default_rng(11)
    y, x = np.mgrid[0:side, 0:side].astype(np.float32) / side
    rough = _sample(noise.random((9, 9, 3), np.float32), x, y)
    brush = _sample(noise.random((120, 7, 1), np.float32), x, y) - .5
    bands = [_strongest(small[a:b]) for a, b in ((0, 15), (14, 27), (26, 40))]
    bands = [band * min(1.6, .86 / max(.2, float(band.max()))) for band in bands]
    # Fields too much alike take turns with the song's second colour.
    if np.abs(bands[0] - bands[1]).max() < .12:
        bands[1] = bands[1] * .45 + np.array(second, np.float32) * .45
    if np.abs(bands[1] - bands[2]).max() < .12:
        bands[2] = bands[2] * .4
    values = _strongest(small) * .34 * (1. + brush * .2)
    for i, (band, (top, bottom)) in enumerate(zip(bands, ((.045, .44), (.475, .63), (.665, .955)))):
        inside = np.minimum(np.minimum(x - .05, .95 - x), np.minimum(y - top, bottom - y)) + (rough[..., i] - .5) * .02
        over = np.clip(inside / .045, 0., 1.)
        over = (over * over * (3 - 2 * over))[..., None] * .94
        values = values * (1 - over) + band * (1. + brush * .12 + (rough[..., (i + 1) % 3, None] - .5) * .3) * over
    return np.repeat(np.repeat(values, 2, axis=0), 2, axis=1).astype(np.float32)


MAKERS = {"dots": _dots, "rings": _rings, "strips": _strips, "fields": _fields}


def _blurred(values, radius):
    """Three passes of a running average, which is as good as a real blur."""
    width = 2 * radius + 1
    for _ in range(3):
        for axis in (0, 1):
            padding = [(0, 0)] * values.ndim
            padding[axis] = (radius + 1, radius)
            total = np.cumsum(np.pad(values, padding), axis=axis)
            high = np.take(total, np.arange(width, total.shape[axis]), axis=axis)
            low = np.take(total, np.arange(0, total.shape[axis] - width), axis=axis)
            values = (high - low) / width
    return values


class Picture:
    """One picture as it is hung: sharp, out of focus with room round it, and the light it throws."""
    ROOM = .16                  # how far its softness reaches, and
    REACH = .9                  # how far its light does, in picture sides

    def __init__(self, values):
        self.image = _image(values)
        self.half = self.image.scaled(SIZE // 2, SIZE // 2, Qt.AspectRatioMode.IgnoreAspectRatio,
                                      Qt.TransformationMode.SmoothTransformation)
        small = _blocks(values, 128)
        pad = round(128 * self.ROOM)
        body = np.zeros((128 + 2 * pad, 128 + 2 * pad, 4), np.float32)
        body[pad:-pad, pad:-pad, :3], body[pad:-pad, pad:-pad, 3] = small, 1.
        body = _blurred(body, 2)
        pixels = np.ascontiguousarray((np.clip(body[..., (2, 1, 0, 3)], 0., 1.) * 255. + .5).astype(np.uint8))
        self.soft = QImage(pixels.data, body.shape[1], body.shape[0], body.shape[1] * 4,
                           QImage.Format.Format_ARGB32_Premultiplied).copy()
        # As the polished floor shows it: softer still, and gone a little way down (it is drawn upside down).
        gloss = np.zeros((96, 96, 4), np.float32)
        gloss[24:-24, 24:-24, :3], gloss[24:-24, 24:-24, 3] = _blocks(values, 48), 1.
        gloss = _blurred(gloss, 4) * np.clip(np.linspace(-.35, 1.25, 96, dtype=np.float32), 0., 1.)[:, None, None]
        pixels = np.ascontiguousarray((np.clip(gloss[..., (2, 1, 0, 3)], 0., 1.) * 255. + .5).astype(np.uint8))
        self.gloss = QImage(pixels.data, 96, 96, 96 * 4, QImage.Format.Format_ARGB32_Premultiplied).copy()
        # Its light: strong in its strong colours, as light off a painted thing is.
        tiny = _blocks(values, 20)
        grey = tiny.mean(axis=2, keepdims=True)
        tiny = np.clip(grey + (tiny - grey) * 1.7, 0., 1.)
        pad = round(20 * self.REACH)
        light = np.zeros((20 + 2 * pad, 20 + 2 * pad, 3), np.float32)
        light[pad:-pad, pad:-pad] = tiny
        light = _blurred(light, 5)
        level = float(light.max())
        self.light = _image(light * min(3.2, .92 / max(.05, level)))
        # The colours at its sides, right and left, for the edge it shows when it is seen from aside.
        self.side = tuple(_image(np.repeat(small[:, part].mean(axis=1, keepdims=True), 4, axis=1))
                          for part in (slice(-6, None), slice(0, 6)))
        # A pale picture is kept a little darker from afar, where the words stand in front of it.
        self.afar = min(1., .38 / max(.05, float(small.mean())))


_WORKSHOP = ThreadPoolExecutor(1, thread_name_prefix="halo-gallery")


class Works:
    """All the pictures made from one cover, or from the song's colours when it has none; made beside the painting."""

    def __init__(self, first, second, source):
        self.source = source            # a function until the first picture is made
        self.coming = {name: _WORKSHOP.submit(self._make, name, first, second) for name in dict.fromkeys(SHOW)}

    def _make(self, name, first, second):
        if callable(self.source):
            self.source = self.source()
        return Picture(self.source if name == "cover" else MAKERS[name](self.source, first, second))

    def ready(self):
        return all(picture.done() for picture in self.coming.values())

    def get(self, name):
        return self.coming[name].result()


def _plain(first, second):
    """What hangs there for a song without a cover: a disc of its one colour, going down in its other."""
    x, y = _places()
    x, y = x / SIZE, y / SIZE
    first, second = (np.array(tone, np.float32) for tone in (first, second))
    deep = (y * .75 + .2)[..., None]
    values = second * (1.05 - deep * .85)
    disc = np.clip((.30 - np.hypot(x - .5, y - .46)) * SIZE / 2 + .5, 0., 1.)[..., None]
    light = first + (1. - first) * np.clip(.62 - y, 0., .5)[..., None] * .7
    values = values + first * (.30 * np.exp(-(np.hypot(x - .5, y - .46) / .42) ** 2))[..., None]
    return np.clip(values * (1 - disc) + light * disc, 0., 1.).astype(np.float32)


def _unit(value):
    return value.redF(), value.greenF(), value.blueF()


def _source(controller):
    """(what the pictures are made from, a function that makes the Works)."""
    first, second = vivid(controller)
    data = getattr(getattr(controller, "track", None), "artwork", b"")
    image = _artwork_image(data) if isinstance(data, bytes) and data else QImage()
    if not image.isNull():
        return ("cover", image.cacheKey()), lambda: Works(_unit(first), _unit(second), lambda: _array(image))
    pair = first.rgb() & 0xFFFFFF, second.rgb() & 0xFFFFFF
    return ("colours", *pair), lambda: Works(_unit(first), _unit(second), lambda: _plain(_unit(first), _unit(second)))


_KEPT = OrderedDict()           # Works by what they are made from


def _kept(key, make=None):
    works = _KEPT.pop(key, None) or (make() if make else None)
    if works is not None:
        _KEPT[key] = works
        while len(_KEPT) > 4:
            _KEPT.popitem(last=False)
    return works


class Hanging:
    """What hangs in one room at the moment, and how far its lights have come up."""

    def __init__(self):
        self.key = self.works = self.coming = None
        self.lit_at = self.coming_at = -math.inf

    def look(self, controller):
        """(the Works, how far the lights are up, 0 to 1). A new song's pictures go up once they are made."""
        now = time.monotonic()
        key, make = _source(controller)
        at_once = self.works is None or not moving(controller)
        if key != self.key:
            if key != self.coming:
                self.coming, self.coming_at = key, now
            # Colours without a cover glide for a moment when the song changes: let them settle.
            settled = at_once or key[0] == "cover" or now - self.coming_at > .25
            works = _kept(key, make) if settled else None
            if works is not None and (at_once or works.ready()):
                self.works, self.key, self.lit_at = works, key, -math.inf if at_once else now
        return self.works, 1. if at_once else smooth((now - self.lit_at) / RAMP)


_HANGINGS = OrderedDict()


def _hanging(controller):
    held = _HANGINGS.pop(id(controller), None) or Hanging()
    _HANGINGS[id(controller)] = held
    while len(_HANGINGS) > 8:
        _HANGINGS.popitem(last=False)
    return held


# --- where everything hangs ---------------------------------------------------------------

@lru_cache(maxsize=1)
def _wall():
    """The curved wall, walked out in small steps from where you stand: across and away in picture gaps."""
    step, reach = .02, (-2., AHEAD + 1.5)
    places = np.arange(reach[0], reach[1] + step, step)
    turn = np.radians(np.clip(TURN + CURVE * np.maximum(places, 0.) + 4. * np.minimum(places, 0.), 0., FARTHEST))
    across, away = np.cumsum(np.cos(turn)) * step, np.cumsum(np.sin(turn)) * step
    here = int(np.argmin(np.abs(places)))
    return places, across - across[here], away - away[here], turn


def layout(w, h, margin, top, bottom):
    """The picture you stand at, its credits under it and the words beside it."""
    body = bottom - top
    size = max(120., min(w * .36, body - (90. if h < 720 else 78.), 720.))
    x = margin + max(0., w * .018)
    y = top - 26 + max(0., (body - size - 78) * .42)
    words = x + size + max(40., w * .05)
    below = y + size + 24
    return {
        "cover": QRect(round(x), round(y), round(size), round(size)),
        "canvas": QRect(round(words), round(top + 6), round(w - words - margin), round(body - 12)),
        "song": QRect(round(x), round(below), round(size), 44),
        "artist": QRect(round(x), round(below + 47), round(size), 24),
        "album": QRect(round(x), round(below + 73), round(size), 20),
        "status": QRect(round(words + 8), round(bottom - 22), round(w - words - margin - 16), 18),
        "alignment": "left",
        "paints_cover": True,       # in perspective, with the rest of the wall
    }


class View:
    """From the wall to the screen: a camera that sways a little where it stands."""

    def __init__(self, w, h, cover, phase):
        self.size = cover.width()
        self.deep = 1.25 * h                                # one unit away, in pixels
        self.centre = QPointF(w * .5, cover.center().y() + h * .015)
        self.x, self.y = cover.center().x() - self.centre.x(), cover.center().y() - self.centre.y()
        self.sway = 0., 0.
        # Turned away from us it would look a little off its place: put its left side and its width right.
        self.floor, wide = 0., cover.width()
        for _ in range(6):
            left, right = (sum(point.x() for point in side) / 2 for side in
                           (lambda c: ((c[0], c[3]), (c[1], c[2])))(self.quad(0., off=self.size * THICK)))
            self.size *= wide / (right - left)
            self.x += cover.left() - left
        self.sway = (math.sin(phase * .21) * .016 * w, math.sin(phase * .16 + 1.) * .010 * h)
        self.floor = self.y + self.size * .5 + 62.          # the shine of the floor begins under the credits

    def at(self, x, y, z):
        """A point in pixels at the distance you stand from the picture, z further away than that."""
        depth = max(.12, 1. + z / self.deep)
        # The view moves about the picture you stand at, so near and far shift against each other.
        shift = 1. - 1. / depth
        return QPointF(self.centre.x() + x / depth + self.sway[0] * shift, self.centre.y() + y / depth + self.sway[1] * shift)

    def hang(self, place):
        """(middle across, middle away, turn) for a picture this many places along the wall."""
        places, across, away, turn = _wall()
        return (self.x + float(np.interp(place, places, across)) * GAP * self.size,
                float(np.interp(place, places, away)) * GAP * self.size, float(np.interp(place, places, turn)))

    def quad(self, place, grow=0., off=0., mirror=False):
        """A picture's four corners on the screen, clockwise from the top left; `off` stands off the wall."""
        x, z, turn = self.hang(place)
        x, z = x + math.sin(turn) * off, z - math.cos(turn) * off
        half = self.size * (.5 + grow)
        dx, dz = math.cos(turn) * half, math.sin(turn) * half
        top, bottom = self.y - half, self.y + half
        if mirror:
            top, bottom = 2 * self.floor - top, 2 * self.floor - bottom
        return [self.at(x - dx, top, z - dz), self.at(x + dx, top, z + dz),
                self.at(x + dx, bottom, z + dz), self.at(x - dx, bottom, z - dz)]


def _sound(corners):
    return all(math.isfinite(v) and abs(v) < 60000 for point in corners for v in (point.x(), point.y()))


def _draw(p, image, corners, opacity=1.):
    """An image on four corners, in perspective."""
    w, h = image.width(), image.height()
    if opacity <= .004 or not _sound(corners):
        return
    warp = QTransform.quadToQuad(QPolygonF([QPointF(0, 0), QPointF(w, 0), QPointF(w, h), QPointF(0, h)]),
                                 QPolygonF(corners))
    if warp is None:
        return
    p.save()
    p.setOpacity(p.opacity() * min(1., opacity))
    p.setTransform(warp, True)
    p.drawImage(QPointF(), image)
    p.restore()


# --- the room ----------------------------------------------------------------------------

def _level(place, picture):
    """How much light falls on a picture this many places along."""
    if place < 0:
        return smooth(1. + place * .9)
    # Its light goes on once it has come past the words.
    near, far = (dim * picture.afar for dim in DIM)
    return near + (1. - near) * smooth(1. - place / .6) if place <= 1. else far + (near - far) * smooth(2. - place)


def _light(w, h, view, hung, first, second, level, energy, ground):
    """Everything soft, small: the wall, the lamp over each picture, their light on the wall and in the floor."""
    rows = max(8, round(COLUMNS * h / max(1, w)))
    small = QImage(COLUMNS, rows, QImage.Format.Format_RGB32)
    small.fill(Qt.GlobalColor.black)
    p = QPainter(small)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(COLUMNS / w, rows / h)
    if ground:
        wall = QLinearGradient(0, 0, w, h * .35)
        wall.setColorAt(0, rich(first, .016))
        wall.setColorAt(.5, rich(first, .008))
        wall.setColorAt(1, rich(second, .005))
        p.fillRect(QRectF(0, 0, w, h), wall)
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
    swell_ = 1. + .22 * energy
    for place, picture in hung:
        bright = _level(place, picture) * level
        # The lamp: a pool on the wall, falling from above the picture.
        lamp = view.quad(place)
        if _sound(lamp) and lamp[1].x() > lamp[0].x():
            side = (lamp[1].x() - lamp[0].x() + lamp[3].y() - lamp[0].y()) / 2
            middle = QPointF((lamp[0].x() + lamp[1].x()) / 2, lamp[0].y() + side * .12)
            pool = QRadialGradient(middle, side * 1.25)
            tone = rich(first, .5)
            tone = QColor.fromRgbF(.5 + tone.redF() * .5, .5 + tone.greenF() * .5, .5 + tone.blueF() * .5)
            pool.setColorAt(0, colour(tone, .15 * bright))
            pool.setColorAt(.55, colour(tone, .055 * bright))
            pool.setColorAt(1, colour(tone, 0))
            p.fillRect(QRectF(middle.x() - side * 1.3, middle.y() - side * 1.3, side * 2.6, side * 2.6), pool)
        _draw(p, picture.light, view.quad(place, Picture.REACH), min(1., .80 * bright * swell_))
    if ground:
        # The floor takes the wall's light away before it gives the pictures back.
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        line = view.centre.y() + view.floor
        dark = QLinearGradient(0, line - h * .05, 0, line + h * .10)
        dark.setColorAt(0, QColor(0, 0, 0, 0))
        dark.setColorAt(1, QColor(0, 0, 0, 150))
        p.fillRect(QRectF(0, line - h * .05, w, h), dark)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
    for place, picture in hung:
        bright = _level(place, picture) * level
        _draw(p, picture.gloss, view.quad(place, .5, mirror=True), .5 * bright * swell_)
    p.end()
    return small


def _hang(p, view, place, picture, level):
    """One picture on the wall: its shadow, the edge it shows, and its face."""
    x, z, turn = view.hang(place)
    off = view.size * THICK
    bright = _level(place, picture) * level
    face = view.quad(place, off=off)
    if not _sound(face):
        return
    if max(point.x() for point in face) < -40:
        return
    sharp = 1. - smooth((abs(place) - .25) / .5)
    # Its shadow lies lower and further from the lamp, on the wall behind it.
    back = view.quad(place)
    drop = view.size * .05
    _draw(p, _shadow(), [point + QPointF(0, drop) for point in view.quad(place, .13)], .85)
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(4, 5, 8))
    p.drawPolygon(QPolygonF(face))          # the picture without light on it
    p.restore()
    if sharp < 1.:
        _draw(p, picture.soft, view.quad(place, Picture.ROOM, off=off), bright)
    if sharp > 0.:
        image = picture.image if face[2].y() - face[1].y() > SIZE * .62 else picture.half
        _draw(p, image, face, bright * sharp)
    # The side that is turned to us: the picture goes on round it, in its own shade.
    right = face[1].x() < back[1].x()
    a, b = (1, 2) if right else (0, 3)
    if (back[a].x() - face[a].x() if right else face[a].x() - back[a].x()) > .3:
        corners = [face[a], back[a], back[b], face[b]] if right else [back[a], face[a], face[b], back[b]]
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(3, 4, 6))
        p.drawPolygon(QPolygonF(corners))
        p.restore()
        _draw(p, picture.side[0 if right else 1], corners, .42 * bright)


@lru_cache(maxsize=1)
def _shadow():
    values = np.zeros((96, 96), np.float32)
    values[14:-14, 14:-14] = 1.
    values = _blurred(values, 4)
    pixels = np.zeros((96, 96, 4), np.uint8)
    pixels[..., 3] = (np.clip(values, 0., 1.) * 200. + .5).astype(np.uint8)
    return QImage(pixels.data, 96, 96, 96 * 4, QImage.Format.Format_ARGB32_Premultiplied).copy()


def paint_exhibition(p, w, h, controller, phase, placed, backdrop=False):
    """The whole room behind the words and the credits. With a Background of yours, that is the wall."""
    still = getattr(controller, "reduced_motion", False)
    position = getattr(controller, "position", None)
    if position is None:
        position = getattr(controller.track, "position", 0.)
    lines = getattr(getattr(controller, "lyrics", None), "lines", None) or ()
    # With reduced motion nobody walks: you stay with the cover.
    steps = 0. if still else walked(lines, float(position or 0.))
    works, level = _hanging(controller).look(controller)
    view = View(w, h, QRectF(placed["cover"]), phase)
    first, second = vivid(controller)
    energy = swell(controller)
    hung = []
    for number in range(math.floor(steps), math.floor(steps) + AHEAD + 1):
        hung.append((number - steps, works.get(SHOW[number % len(SHOW)])))
    hung.reverse()                  # the far ones first
    room = QRectF(0, 0, w, h)
    light = _light(w, h, view, hung, first, second, level, energy, not backdrop)
    p.save()
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    if backdrop:
        p.fillRect(room, QColor(4, 5, 9, 120))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        p.setOpacity(p.opacity() * .7)
    p.drawImage(room, light)
    p.restore()
    p.save()
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    paint_grain(p, room)
    for place, picture in hung:
        _hang(p, view, place, picture, level)
    _shade(p, QRectF(placed["canvas"]), 150 if backdrop else 120)
    _shade(p, QRectF(placed["song"]).united(QRectF(placed["album"])), 120)
    p.restore()


def _shade(p, rect, strength):
    """A soft dark behind lettering, with no edge to it."""
    p.save()
    p.translate(rect.center())
    p.scale(1., rect.height() / max(1., rect.width()))
    radius = rect.width() * .74
    dark = QRadialGradient(QPointF(), radius)
    dark.setColorAt(0, QColor(0, 0, 0, strength))
    dark.setColorAt(.6, QColor(0, 0, 0, round(strength * .6)))
    dark.setColorAt(1, QColor(0, 0, 0, 0))
    p.fillRect(QRectF(-radius, -radius, radius * 2, radius * 2), dark)
    p.restore()
