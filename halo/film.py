"""What the filmed lyric styles share: a hand-held camera, its shutter and lens, and the song as a script.

A filmed style is a moving picture of its own rather than words over a room: a page, a road, a board.
Each one is a Stage in its own module, listed in filmed.py. Code was the first and lends the camera.
"""
from bisect import bisect_right
from collections import OrderedDict
from dataclasses import dataclass, field
from functools import lru_cache
import math
import time
import unicodedata

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QTransform

from .room_light import _artwork_image, mix, swell, vivid


CORAL, AMBER = QColor("#ff5a4f"), QColor("#ff9a3a")      # what songs without a colour get
INK = QColor("#f4f1f3")

SWAY, LEAN, BANK = 3.1, 2.9, 1.   # degrees of tilt: the slow roll, each new line's own lean, and per width a second of a whip
BREATH = .03                   # and how far the camera eases in and out meanwhile
SHUTTER = 1 / 32               # seconds
SMEAR = .085                   # the longest smear of a whip, as a share of the canvas's width
STEADY, WHIP = .75, 1.3        # canvas widths a second: slower is following the words, and stays sharp; faster smears fully
LEAD = .85                     # the camera sets off for a new line this long before its first word
HURRY = .34                    # and when the lines run into each other, no later than this
REST = 2.5                     # seconds without singing that count as a break


def smooth(value):
    value = min(1., max(0., value))
    return value * value * (3 - 2 * value)


def alpha(colour, opacity):
    value = QColor(colour)
    value.setAlphaF(min(1., max(0., opacity)))
    return value


def chance(number):
    """0 to 1, scattered, and the same for the same number every time."""
    value = math.sin(number * 91.7 + 4.1) * 47453.5453
    return value - math.floor(value)


# --- the camera --------------------------------------------------------------------------

def settle(value, velocity, target, elapsed, frequency):
    """A critically damped spring, exact for any frame rate."""
    if elapsed <= 0:
        return value, velocity
    delta = value - target
    impulse = velocity + frequency * delta
    decay = math.exp(-frequency * elapsed)
    return target + (delta + impulse * elapsed) * decay, (velocity - frequency * impulse * elapsed) * decay


def sway(seconds):
    """A hand-held camera's slow roll, about -1 to 1: swings of eight to ten seconds with smaller ones inside."""
    return (.58 * math.sin(math.tau * seconds / 9.1 + .6) + .34 * math.sin(math.tau * seconds / 6.7 + 2.1)
            + .16 * math.sin(math.tau * seconds / 3.7 + 4.))


def tilt(seconds, line, resting=False):
    """Degrees the picture is turned, clockwise positive. Every line tips it the other way, never by the same amount."""
    side = (1 if line % 2 else -1) * (.35 + .65 * chance(line))
    return (SWAY * sway(seconds) + LEAN * side) * (.55 if resting else 1.)


def breath(seconds):
    """How far the camera has eased back, as a factor on the scale: 1 down to about .97."""
    return math.exp(-BREATH * (.5 + .5 * math.sin(math.tau * seconds / 11.3 + 1.)))


class Camera:
    """Where the middle of the screen is on the page, how close, and how far it is turned."""

    def __init__(self):
        self.x = self.y = self.zoom = self.roll = 0.      # zoom is a logarithm, so leaning in and out feel the same
        self.vx = self.vy = self.vzoom = self.vroll = 0.
        self.placed = False

    def place(self, x, y, zoom, roll=0.):
        self.x, self.y, self.zoom, self.roll = x, y, zoom, roll
        self.vx = self.vy = self.vzoom = self.vroll = 0.
        self.placed = True

    def turn(self, roll, elapsed):
        self.roll, self.vroll = settle(self.roll, self.vroll, roll, elapsed, 3.2)
        if abs(self.roll - roll) < .004 and abs(self.vroll) < .02:
            self.roll, self.vroll = roll, 0.

    def follow(self, x, y, zoom, elapsed, haste, span):
        # Slow to follow the typing, so the cursor runs a little ahead; quick to come back for a new line.
        behind = (x - self.x) * math.exp(self.zoom) / span
        pace = haste if behind < 0 else min(haste, 4.2 + 18 * max(0., behind - .08))
        self.x, self.vx = settle(self.x, self.vx, x, elapsed, pace)
        self.y, self.vy = settle(self.y, self.vy, y, elapsed, haste)
        self._lean_in(zoom, elapsed, haste)

    def glide(self, x, y, zoom, elapsed, haste):
        """Go there with the same spring both ways, for pictures where nothing is typed."""
        self.x, self.vx = settle(self.x, self.vx, x, elapsed, haste)
        self.y, self.vy = settle(self.y, self.vy, y, elapsed, haste)
        self._lean_in(zoom, elapsed, haste)

    def _lean_in(self, zoom, elapsed, haste):
        self.zoom, self.vzoom = settle(self.zoom, self.vzoom, zoom, elapsed, haste * .76)
        if abs(self.zoom - zoom) < .0012 and abs(self.vzoom) < .01:
            self.zoom, self.vzoom = zoom, 0.   # settled lettering is drawn pixel for pixel

    def view(self, w, h, scale):
        """From page units to a screen of w by h: the camera's place in the middle, turned by its roll."""
        return (QTransform().translate(w / 2, h / 2).rotate(self.roll).scale(scale, scale)
                .translate(-self.x, -self.y))


def smear(vx, vy, width):
    """How far a picture moving at this speed (pixels a second) smears while the shutter is open: (0, 0) when it
    only follows the words, up to SMEAR of the width in a whip."""
    speed = math.hypot(vx, vy)
    travel = speed * SHUTTER
    if travel <= 0:
        return 0., 0.
    length = min(width * SMEAR, travel * smooth((speed / width - STEADY) / (WHIP - STEADY)))
    return (vx * SHUTTER * length / travel, vy * SHUTTER * length / travel) if length >= 1.5 else (0., 0.)


def shutter(p, w, h, dpr, travel, paint, over=(0., 0.), bottom=None):
    """A picture that moves by `travel` pixels while the shutter is open: painted once, then folded onto itself.

    paint(painter, share, margin) draws it in the canvas's own pixels, `share` device pixels to each, and as far
    as `margin` past the sides. `over` is how much a turned picture shows past the edges; `bottom` where it ends.
    """
    length = math.hypot(*travel)
    share = dpr * (.34 if length > 40 else .5 if length > 7 else .75)     # a long smear hides what is left out
    pad = math.ceil(length / 2) + 2
    across, down = pad + over[0], pad + over[1]
    bottom = min(h + over[1], h + over[1] if bottom is None else bottom) + pad
    if bottom <= -down:
        return
    layer = QImage(max(1, round((w + across * 2) * share)), max(1, round((bottom + down) * share)),
                   QImage.Format.Format_ARGB32_Premultiplied)
    layer.fill(Qt.GlobalColor.transparent)
    ink = QPainter(layer)
    ink.setRenderHint(QPainter.RenderHint.Antialiasing)
    ink.scale(share, share)
    ink.translate(across, down)
    paint(ink, share, across)
    ink.end()
    moved = fold(layer, -travel[0] * share, -travel[1] * share)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    p.drawImage(QRectF(-across - moved[0] / share, -down - moved[1] / share, layer.width() / share,
                       layer.height() / share), layer)


def fold(layer, dx, dy):
    """Smear an image along (dx, dy) in place, by adding ever nearer copies of itself.

    Returns how far that moved it, for the caller to put back.
    """
    moved = [0., 0.]
    for k in range(1, max(1, min(6, math.ceil(math.log2(max(2., math.hypot(dx, dy)))))) + 1):
        shift = (round(dx / 2 ** k), round(dy / 2 ** k))
        if shift == (0, 0):
            continue
        copy = layer.copy()
        ink = QPainter(layer)
        ink.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        ink.setOpacity(.5)
        ink.drawImage(shift[0], shift[1], copy)
        ink.end()
        moved[0] += shift[0] / 2
        moved[1] += shift[1] / 2
    return moved


# --- the lens ----------------------------------------------------------------------------

def _pixels(image):
    """A writable view of a premultiplied image's bytes, as (rows, columns, 4)."""
    return np.frombuffer(image.bits(), np.uint8).reshape(image.height(), image.bytesPerLine())[:, :image.width() * 4] \
        .reshape(image.height(), image.width(), 4)


def soften(image, radius):
    """The image out of focus by about `radius` pixels, as a small copy: draw it over the original's whole rectangle.

    Leave that much empty room round a cut-out, or its softness ends in a hard edge.
    """
    if radius < .5 or image.isNull():
        return image
    step = max(1., radius / 1.6)
    small = image.scaled(max(1, round(image.width() / step)), max(1, round(image.height() / step)),
                         Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    small = small.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    spread = radius / step
    weights = [math.exp(-(i / spread) ** 2 / 2) for i in range(math.ceil(spread * 2.4) + 1)]
    total = weights[0] + 2 * sum(weights[1:])
    values = _pixels(small).astype(np.float32)
    for axis in (0, 1):
        padded = np.pad(values, [(len(weights), len(weights)) if a == axis else (0, 0) for a in range(3)], mode="edge")
        size, n = values.shape[axis], len(weights)
        def part(shift):
            place = slice(n + shift, n + shift + size)
            return padded[place] if axis == 0 else padded[:, place]
        values = part(0) * (weights[0] / total)
        for i, weight in enumerate(weights[1:], 1):
            values = values + (part(i) + part(-i)) * (weight / total)
    _pixels(small)[:] = np.clip(values + .5, 0, 255).astype(np.uint8)
    return small


def stream(image, centre, reach=1.6, folds=6):
    """Light pouring out of a picture, away from `centre` (its own pixels): keep the picture small, as it goes soft.

    reach is how much larger the farthest copy is. Each fold doubles the copies, so six make 64 smooth steps.
    """
    layer = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    cx, cy = centre
    for k in range(1, folds + 1):
        grown = reach ** (1 / 2 ** k)
        copy = layer.copy()
        ink = QPainter(layer)
        ink.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        ink.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        ink.setOpacity(.5)
        ink.translate(cx, cy)
        ink.scale(grown, grown)
        ink.drawImage(QPointF(-cx, -cy), copy)
        ink.end()
    return layer


class Store:
    """Drawn pieces kept for the next frames, oldest thrown away first; the budget is in pixels of four bytes."""

    def __init__(self, budget=9_000_000):
        self.items, self.pixels, self.budget = OrderedDict(), 0, budget

    def __contains__(self, key):
        return key in self.items

    def get(self, key, make):
        """The image for this key, made by make() the first time."""
        image = self.items.get(key)
        if image is not None:
            self.items.move_to_end(key)
            return image
        image = self.items[key] = make()
        self.pixels += image.width() * image.height()
        while self.pixels > self.budget and len(self.items) > 1:
            _, old = self.items.popitem(last=False)
            self.pixels -= old.width() * old.height()
        return image

    def clear(self):
        self.items.clear()
        self.pixels = 0


# --- the song's colours ------------------------------------------------------------------

def luminance(colour):
    parts = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4
             for v in (colour.redF(), colour.greenF(), colour.blueF())]
    return .2126 * parts[0] + .7152 * parts[1] + .0722 * parts[2]


def lift(colour):
    """The colour, bright enough to read on a dark page."""
    colour = QColor(colour)
    for _ in range(12):
        if luminance(colour) >= .24:
            break
        colour = mix(colour, QColor("#ffffff"), .1)
    return colour


def deep(colour, level):
    """The colour turned down until it is no brighter than this: a dye for the page, never a light in the eyes."""
    colour = QColor.fromHsvF(max(0., colour.hsvHueF()), min(.86, colour.hsvSaturationF()), colour.valueF())
    for _ in range(40):
        if luminance(colour) <= level:
            break
        colour = QColor.fromHsvF(max(0., colour.hsvHueF()), colour.hsvSaturationF(), colour.valueF() * .92)
    return colour


def rich(colour, level):
    """The colour turned down until it is no brighter than this, and stronger for it, as light in the dark is."""
    hue, strength, value = max(0., colour.hsvHueF()), colour.hsvSaturationF(), colour.valueF()
    strength = min(1., strength * 1.12 + (.22 * min(1., strength / .4)) * (1 - strength))
    for _ in range(80):
        colour = QColor.fromHsvF(hue, strength, value)
        if luminance(colour) <= level:
            break
        value *= .95
    return colour


def strong(colour):
    """Whether this is a colour at all, and not a grey."""
    return colour.isValid() and colour.hsvSaturationF() > .16 and colour.valueF() > .1


@lru_cache(maxsize=64)
def _duet(first, second):
    first, second = QColor(first), QColor(second)
    main = lift(first if strong(first) else second if strong(second) else CORAL)
    # A song of one colour, or none, takes turns with a paler kind of it.
    other = lift(second) if strong(second) and strong(first) else mix(main, INK, .5)
    if max(abs(main.red() - other.red()), abs(main.green() - other.green()), abs(main.blue() - other.blue())) < 40:
        other = mix(main, INK, .5)
    return main, other


def duet(controller):
    """The song's two colours as they are this moment, bright enough to read on the dark and told apart at a glance."""
    return _duet(*(colour.rgb() for colour in vivid(controller)))


class Dye:
    """Colours for lettering that is kept: a new song's glide in, but kept pieces take them in a few steps."""

    def __init__(self):
        self.pair = self.coming = None

    def take(self, pair, now=False):
        if self.pair is None:
            self.pair = pair
        apart = max(abs(x - y) for new, old in zip(pair, self.pair) for x, y in zip(new.getRgb()[:3], old.getRgb()[:3]))
        settled = self.coming is not None and all(new.rgb() == old.rgb() for new, old in zip(pair, self.coming))
        if apart >= 20 or (apart and settled) or now:
            self.pair = pair
        self.coming = pair
        return self.pair


# --- the song as a script ----------------------------------------------------------------

@dataclass(frozen=True)
class SungWord:
    """One written word. Timed syllables are joined, and pieces says how much of it has been sung when."""
    text: str
    begin: float
    finish: float
    pieces: tuple                  # (letters sung by then, moment) for every syllable

    def heard(self, position):
        """How many of its letters have been sung: whole syllables."""
        return max((letters for letters, moment in self.pieces if moment <= position), default=0)


@dataclass(frozen=True)
class Verse:
    """One sung line."""
    number: int                    # among the sung lines, from 0
    line: int                      # its place in the song's own lines, which a click seeks to
    text: str
    words: tuple                   # of SungWord, never empty
    phrases: tuple                 # (first word, past the last) of every phrase, split where the singer stops
    begin: float                   # its first word is sung
    finish: float                  # its last word ends, or the next line begins
    turn: float                    # when the camera should set off for it: never after its first word
    haste: float                   # how briskly it then has to come, as a spring's frequency
    section: int                   # grows after every break in the singing
    repeat: int                    # how many times these words were sung before


def _rough(text):
    return " ".join("".join(ch for ch in text.lower() if ch.isalnum() or ch.isspace()).split())


def _written(line_words):
    """The line's written words, syllables joined; loose punctuation stays with the word before it."""
    groups = []
    for word in line_words:
        if word.text == "♪" and word.start == word.end:
            continue
        loose = all(ch in "♩♪♫♬" or unicodedata.category(ch)[0] in "PZC" for ch in word.text)
        if groups and (groups[-1][-1][0].end == word.start or loose):
            groups[-1].append((word, groups[-1][-1][0].end != word.start))
        elif not loose:
            groups.append([(word, False)])
    result = []
    for group in groups:
        text, pieces = "", []
        for word, apart in group:
            text += (" " if apart else "") + word.text
            if pieces and word.begin <= pieces[-1][1]:
                pieces[-1] = (len(text), pieces[-1][1])
            else:
                pieces.append((len(text), word.begin))
        result.append(SungWord(text, pieces[0][1], max(word.finish for word, _ in group), tuple(pieces)))
    return result


class Script:
    """The song as a filmed style wants it: verses in the order they are sung, breaks, and when to turn to what."""

    def __init__(self, lines, timeline, title="", artist=""):
        self.title, self.artist = (title or "").strip(), (artist or "").strip()
        written = [(i, _written(timeline.words[start:end])) for i, (start, end) in enumerate(timeline.ranges)]
        written = sorted((entry for entry in written if entry[1]), key=lambda entry: entry[1][0].begin)
        self.verses, self.rests, sung, section = [], [], {}, 0
        for number, (line, words) in enumerate(written):
            begin = words[0].begin
            following = written[number + 1][1][0].begin if number + 1 < len(written) else math.inf
            finish = max(words[-1].begin, min(words[-1].finish, following))
            if not math.isfinite(finish):
                finish = words[-1].begin + 2.
            turn, haste = begin - LEAD, 7.5
            if self.verses:
                before = self.verses[-1]
                # The camera waits for the last word of the line before, unless the next one is upon it.
                last = max(before.words[-1].begin + .1, min(before.finish, begin - HURRY))
                turn = min(begin, max(last, begin - LEAD))
                haste = min(16., max(7.5, 5.4 / (begin + .12 - turn)))
                if turn - before.finish >= REST:
                    section += 1
                    self.rests.append((before.finish + .4, turn))
            elif turn > 0:
                self.rests.append((-math.inf, turn))
            rough = _rough(lines[line].text)
            self.verses.append(Verse(number, line, lines[line].text.strip(), tuple(words),
                                     tuple(_phrases(words, bool(lines[line].words))), begin, finish, turn, haste, section,
                                     sung.get(rough, 0)))
            sung[rough] = sung.get(rough, 0) + 1
        if self.verses:
            self.rests.append((self.verses[-1].finish + 1.2, math.inf))
        self._begins = [verse.begin for verse in self.verses]
        self._turns = [verse.turn for verse in self.verses]

    def verse(self, position):
        """The verse being sung, or the last one that was: its place in verses, -1 before the first word."""
        return bisect_right(self._begins, position) - 1

    def shot(self, position):
        """The verse the camera is on, or on its way to: its place in verses, -1 before it sets off for the first."""
        return bisect_right(self._turns, position) - 1

    def rest(self, position):
        """(from, to) of the break in the singing this moment is in; None while words are sung."""
        return next(((begin, end) for begin, end in self.rests if begin <= position < end), None)


def _phrases(words, timed):
    from .code_lyrics import Token, phrases
    said = [Token(word.text, word.text, [moment for _, moment in word.pieces], [], [],
                  word.text[-1] in ",.!?;:…—–)]}\"”", word.text[0] in "([{\"“") for word in words]
    first = 0
    for phrase in phrases(said, timed):
        yield first, first + len(phrase)
        first += len(phrase)


# --- one lyric canvas's picture ----------------------------------------------------------

@dataclass
class Frame:
    """Everything a stage needs to draw this moment."""
    w: float
    h: float
    dpr: float                     # device pixels to one canvas pixel
    surface: str                   # "page": the whole room; "panel": part of one, or a small preview; "floating": desktop
    reach: float                   # 1 down to .25: how much of the camera's movement this canvas has room for
    position: float                # seconds into the song, never a little backwards
    seconds: float                 # the picture's own clock: stands still when the song does, 0 with reduced motion
    elapsed: float                 # seconds since the last frame
    cut: bool                      # a seek, a new song, a new size: go straight there, nothing glides
    playing: bool
    reduced: bool                  # hold still: words change at once, and nothing drifts, blurs or shakes
    energy: float                  # 0 to 1: how much the music is swelling now
    main: QColor                   # the song's two colours, bright enough to read on the dark
    other: QColor
    radius: float = 0.             # of the picture's rounded corners, which are cut already
    cover: QImage = field(default_factory=QImage)     # at most 640 pixels a side; null without one

    @property
    def floating(self):
        return self.surface == "floating"


class Stage:
    """What one lyric canvas remembers between frames. A filmed style overrides begin and shoot."""

    def __init__(self):
        self.script = self.key = self.size = None
        self.camera = Camera()
        self.store = Store()
        self.dye = Dye()
        self.hits = []
        self.seconds = self.position = None
        self.seen = 0.

    def begin(self):
        """A new song: self.script is new. Forget what belonged to the last one."""

    def shoot(self, p, frame):
        """Draw the picture over (0, 0, w, h); on the desktop only its words, with nothing behind them."""
        raise NotImplementedError

    def hit(self, box, line, turned=None):
        """A click inside this box seeks to this line. `turned` takes the box to the canvas."""
        if line < 0 or box.isEmpty():
            return
        if turned is None or not (turned.m12() or turned.m21() or turned.m13() or turned.m23()):
            parts = [box if turned is None else turned.mapRect(box)]
        else:
            # A turned line is a row of short upright boxes.
            count = max(1, min(24, math.ceil(box.width() / max(1., box.height() * 2))))
            wide = box.width() / count
            parts = [turned.mapRect(QRectF(box.x() + i * wide, box.y(), wide, box.height())) for i in range(count)]
        for part in parts:
            part = part.intersected(QRectF(0, 0, *self.size))
            if part.width() > 0 and part.height() > 0:
                self.hits.append((QRectF(part.toAlignedRect()), line))

    def lean(self, frame, line, resting=False, speed=0.):
        """Roll the camera as Code's does: a slow sway, a lean of its own for each line, a bank into every whip.

        speed is how fast the picture passes sideways, in canvas widths a second, to the left negative.
        """
        room = 0. if frame.reduced else frame.reach
        roll = room * tilt(frame.seconds, line, resting)
        if frame.cut or frame.reduced:
            self.camera.roll, self.camera.vroll = roll, 0.
        else:
            self.camera.turn(roll + room * BANK * max(-3.5, min(3.5, speed + STEADY if speed < -STEADY else 0.)),
                             frame.elapsed)

    def _frame(self, canvas, phase):
        c, w, h = canvas.controller, canvas.width(), canvas.height()
        position = c.position + c.offset / 1000
        if self.position is not None and 0 < self.position - position < .15:
            position = self.position         # a small correction from the player must not take words back
        now, playing = time.monotonic(), bool(c.track.playing)
        elapsed = max(0., phase - self.seconds) if self.seconds is not None else 0.
        if not playing:
            elapsed = min(.05, now - self.seen)        # the song's clock stands still, but a picture on its way comes to rest
        cut = (self.position is None or self.size != (w, h) or position < self.position - .15
               or position - self.position > max(.85, elapsed * 2 + .35))
        self.seen, self.seconds, self.position, self.size = now, phase, position, (w, h)
        reduced = bool(getattr(c, "reduced_motion", False))
        full = bool(getattr(canvas, "full_bleed", False))
        surface = "floating" if canvas.mode == "floating" else "page" if full else "panel"
        main, other = duet(c)
        radius = getattr(canvas, "corner", None)
        if radius is None:
            radius = 0. if full else min(18., h * .06)
        data = getattr(c.track, "artwork", b"")
        return Frame(w, h, canvas.devicePixelRatioF(), surface,
                     .25 if surface == "floating" else min(1., max(.45, h / 620)), position, phase, elapsed,
                     cut or reduced, playing, reduced, swell(c), main, other, 0. if surface == "floating" else radius,
                     _artwork_image(data) if isinstance(data, bytes) and data else QImage())

    def show(self, canvas, p, phase):
        """One frame on this canvas, and where its lines can be clicked."""
        c = canvas.controller
        key = (canvas._timeline_key, c.track.title, c.track.artist)
        if key != self.key:
            self.key, self.position = key, None
            self.script = Script(c.lyrics.lines, canvas.timeline, c.track.title, c.track.artist)
            self.store.clear()
            self.camera = Camera()
            self.begin()
        self.hits = []
        frame = self._frame(canvas, phase)
        p.save()
        if frame.radius > 0:
            corners = QPainterPath()
            corners.addRoundedRect(QRectF(0, 0, frame.w, frame.h), frame.radius, frame.radius)
            p.setClipPath(corners, Qt.ClipOperation.IntersectClip)
        self.shoot(p, frame)
        p.restore()
        canvas._hit_rows += self.hits
