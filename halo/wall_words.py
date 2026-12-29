"""The Vinyl room's lyrics: printed on the wall in a book face, coming into focus as they are sung.

One line of the song at a time, over as many rows as it needs, and under a short one the next. What is still to be sung
is only a blurred trace on the plaster; it sharpens letter by letter with the singer. The ink is a dark shade of the
light on the wall, so it belongs there in every colour.
"""
import math
import time

import numpy as np
from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter, QTextLayout, QTextOption

from .lyric_rendering import lyric_presence, smooth
from .vinyl import ink


ROOMS = frozenset({"vinyl"})      # where the words are the room's own, whatever the lyric style
FAMILIES = ("Sitka Banner", "Sitka Display", "Constantia", "Georgia", "Nirmala UI", "Yu Mincho", "SimSun", "Batang", "Leelawadee UI", "Segoe UI")
PITCH = 1.10                    # from row to row, in type sizes
SUNG, WAITING = .96, .40        # how much ink
INSET = .026                    # how far in from the canvas's edge the words begin, so that their blur is not cut off
CHANGE = .38                    # seconds from one line to the next
EDGE = 1.5                      # over how much of the row the focus comes in, in type sizes


def lowered(text):
    """All small letters, each still in its own place."""
    return "".join(small if len(small := letter.lower()) == len(letter) else letter for letter in text)


def _units(text, count):
    """Qt counts letters in UTF-16."""
    return len(text[:count].encode("utf-16-le")) // 2


def _face(size):
    face = QFont()
    face.setFamilies(list(FAMILIES))
    face.setPixelSize(max(6, round(size)))
    face.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    face.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 98.5)
    return face


def _set(text, size, measure):
    """The text broken into rows, and how wide the widest is."""
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    made = QTextLayout(text, _face(size))
    made.setTextOption(option)
    made.beginLayout()
    widest = 0.
    while (row := made.createLine()).isValid():
        row.setLineWidth(measure)
        widest = max(widest, row.naturalTextWidth())
    made.endLayout()
    return made


def _torn(made, text):
    """Whether a word had to be broken in two."""
    raw = text.encode("utf-16-le")
    for number in range(1, made.lineCount()):
        start = made.lineAt(number).textStart()
        pair = raw[start * 2 - 2:start * 2 + 2].decode("utf-16-le", "replace")
        if len(pair) == 2 and all(letter.isalpha() and ord(letter) < 0x2e80 for letter in pair):
            return True
    return False


def _out_of_focus(image, reach, colour):
    """The same ink, blurred. Worked out at half size, where it takes a millisecond or two."""
    way = Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
    small = image.scaled(max(1, image.width() // 2), max(1, image.height() // 2), *way).convertToFormat(QImage.Format.Format_Alpha8)
    rows = np.frombuffer(small.constBits(), np.uint8).reshape(small.height(), small.bytesPerLine())[:, :small.width()].astype(np.float32)
    wide = 2 * max(1, round(reach / 2)) + 1
    for _ in range(3):
        for axis in (0, 1):
            total = np.cumsum(np.pad(rows, [(wide // 2 + 1, wide // 2) if i == axis else (0, 0) for i in (0, 1)]), axis=axis)
            rows = (total[wide:] - total[:-wide] if axis == 0 else total[:, wide:] - total[:, :-wide]) / wide
    alpha = np.clip(rows, 0., 255.)[..., None]
    pixels = np.empty((*rows.shape, 4), np.uint8)
    pixels[...] = alpha * np.array([colour.blueF(), colour.greenF(), colour.redF(), 1.], np.float32)
    soft = QImage(pixels.data, rows.shape[1], rows.shape[0], rows.shape[1] * 4, QImage.Format.Format_ARGB32_Premultiplied)
    return soft.scaled(image.size(), *way)


class Row:
    """One row of ink, sharp and out of focus."""

    def __init__(self, made, number, size, colour, scale):
        line = made.lineAt(number)
        self.line, self.made = line, made
        self.start, self.end = line.textStart(), line.textStart() + line.textLength()
        self.margin = size * .5
        self.shift = 0.          # to the right, where a script is read from there
        wide, high = line.naturalTextWidth() + 2 * self.margin, line.height() + 2 * self.margin
        self.left = line.naturalTextRect().left()
        self.box = QRectF(self.left - self.margin, -self.margin, wide, high)
        pixels = QSize(max(1, math.ceil(wide * scale)), max(1, math.ceil(high * scale)))
        self.sharp = QImage(pixels, QImage.Format.Format_ARGB32_Premultiplied)
        self.sharp.fill(Qt.GlobalColor.transparent)
        p = QPainter(self.sharp)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(scale, scale)
        p.setPen(colour)
        line.draw(p, QPointF(self.margin - self.left, self.margin - line.y()))
        p.end()
        self.soft = _out_of_focus(self.sharp, size * scale * .036, colour)

    def x(self, unit):
        value = self.line.cursorToX(unit)
        return value[0] if isinstance(value, tuple) else value

    def draw(self, p, y, reach, edge, back, opacity):
        """reach: how far along the row it has been sung (None: all of it, -inf: nothing yet)."""
        box = self.box.translated(self.shift, y)
        before = p.opacity()
        if reach is None or reach == -math.inf:
            p.setOpacity(before * opacity * (SUNG if reach is None else WAITING))
            p.drawImage(box, self.sharp if reach is None else self.soft)
            p.setOpacity(before)
            return
        for picture, share, over in ((self.soft, WAITING, False), (self.sharp, SUNG, True)):
            part = QImage(picture)
            q = QPainter(part)
            q.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
            scale = part.width() / self.box.width()
            a, b = ((reach - edge * .5 - self.box.left()) * scale, (reach + edge * .5 - self.box.left()) * scale)
            fade = QLinearGradient(b if back else a, 0, a if back else b, 0)
            for i in range(7):
                level = smooth(i / 6)
                fade.setColorAt(i / 6, QColor(0, 0, 0, round(255 * ((1 - level) if over else level))))
            q.fillRect(part.rect(), fade)
            q.end()
            p.setOpacity(before * opacity * share)
            p.drawImage(box, part)
        p.setOpacity(before)


class Page:
    """What is on the wall during one line of the song."""

    def __init__(self, text, following, wide, high, colour, scale):
        self.text = lowered(text.strip("\n"))
        largest = min(wide * .137, high / (2 * PITCH + .02))
        size, smallest = largest, largest * .36
        while True:
            made = _set(self.text, size, wide)
            if size <= smallest or made.lineCount() * PITCH * size <= high and not _torn(made, self.text):
                break
            size *= .955
        self.size, self.made = size, made
        most = max(1, int(high / (PITCH * size)))
        self.rows = [Row(made, number, size, colour, scale) for number in range(min(most, made.lineCount()))]
        if self.rows and self.rows[0].x(self.rows[0].end) < self.rows[0].x(self.rows[0].start):
            widest = max(row.line.naturalTextWidth() for row in self.rows)
            for row in self.rows:
                row.shift = widest - row.line.naturalTextWidth()
        self.after = None
        if len(self.rows) == 1 and following.strip():
            other = _set(lowered(following.strip()), size, wide)
            if other.lineCount() == 1:
                self.after = Row(other, 0, size, colour, scale)
        count = len(self.rows) + (self.after is not None)
        self.top = max(0., (high - max(2, count) * PITCH * size) * .45)
        self.block = QRectF(0, self.top, wide, len(self.rows) * PITCH * size)

    def draw(self, p, done, opacity):
        """done: up to where it has been sung, as (row's letter, how far to the next place, the next place) or a truth value."""
        edge = self.size * EDGE
        for number, row in enumerate(self.rows):
            y = self.top + number * PITCH * self.size
            if done is True or done is False:
                reach, back = (None if done else -math.inf), False
            else:
                start, fraction, end = done
                if row.end <= start:
                    reach, back = None, False
                elif row.start > start:
                    reach, back = -math.inf, False
                else:
                    a, b = row.x(start), row.x(min(end, row.end))
                    back = b < a
                    # The focus runs a little ahead of the voice, and starts and ends outside the row.
                    first, last = (row.x(row.start), row.x(row.end))
                    x = a + (b - a) * fraction
                    along = (x - first) / (last - first) if last != first else 1.
                    reach = x + (edge * .5) * (2 * min(1., max(0., along)) - 1) * (-1 if back else 1)
            row.draw(p, y, reach, edge, back, opacity)
        if self.after is not None:
            self.after.draw(p, self.top + PITCH * self.size, -math.inf, edge, False, opacity * .8)


class Wall:
    """The pages of one surface."""

    def __init__(self):
        self.page = self.old = self.key = None
        self.old_done, self.since = True, -math.inf
        self.done = False

    def show(self, p, wide, key, make, done, opacity, still):
        p.save()
        p.translate(wide * INSET, 0)
        page = self._show(p, key, make, done, opacity, still)
        p.restore()
        return page

    def _show(self, p, key, make, done, opacity, still):
        now = time.monotonic()
        if key != self.key:
            another = self.key is None or key[0] != self.key[0]
            self.old, self.old_done = (self.page, self.done) if another and not still else (None, True)
            if another:
                self.since = -math.inf if still else now
            self.page, self.key = make(), key
        self.done = done
        part = 1. if still else min(1., (now - self.since) / CHANGE)
        if self.old is not None:
            if part >= .75:
                self.old = None
            else:
                self.old.draw(p, self.old_done, opacity * (1. - smooth(part / .75)))
        self.page.draw(p, done, opacity * smooth((part - .25) / .75) if part < 1. else opacity)
        return self.page


def _surface(canvas, p):
    device = p.deviceTransform()
    scale = max(.25, min(4., math.hypot(device.m11(), device.m12())))
    colour = QColor(ink(canvas.controller).rgb() & 0xfff8f8f8 | 0xff000000)
    held = getattr(canvas, "_wall", None)
    if held is None:
        held = canvas._wall = Wall()
    return held, scale, colour


def paint_wall_words(canvas, p, index, word_index, fraction, position):
    """Draw the line being sung; canvas is the LyricCanvas that keeps the time."""
    c = canvas.controller
    lines = c.lyrics.lines
    still = bool(getattr(c, "reduced_motion", False))
    presence = lyric_presence(lines, position, still)
    while 0 <= index < len(lines) and not lines[index].text.strip():
        index, word_index = index - 1, None         # a short breath: the last words stay
    if index < 0 or presence <= .01:
        return
    text = lines[index].text
    following = lines[index + 1].text if index + 1 < len(lines) else ""
    wall, scale, colour = _surface(canvas, p)
    if word_index is None:
        done = True
    else:
        word = canvas.timeline.display_words[word_index] if word_index >= 0 else None
        if word is None or word.line != index or word.text == "♪" and word.start == word.end:
            done = False
        else:
            lead = len(text) - len(text.lstrip("\n"))
            begin, end = _units(text, word.start) - lead, _units(text, word.end) - lead
            done = begin, 1. if still else fraction, end
            last = canvas.timeline.ranges[index][1] - 1
            if fraction >= 1. and canvas.timeline.display_word(index, last - canvas.timeline.ranges[index][0]) == word_index:
                done = True
    size = canvas.width(), canvas.height()
    key = ((id(lines), c.generation, index), size, round(scale, 3), colour.rgb())
    page = wall.show(p, size[0], key, lambda: Page(text, following, size[0] * (1 - INSET), size[1], colour, scale), done, presence, still)
    canvas._hit_rows = [(page.block.translated(size[0] * INSET, 0), index)]


def paint_wall_note(canvas, p, text):
    """With no lyrics: a few words of Halo's own, in the same print."""
    wall, scale, colour = _surface(canvas, p)
    size = canvas.width(), canvas.height()
    key = ((text,), size, round(scale, 3), colour.rgb())
    wall.show(p, size[0], key, lambda: Page(text, "", size[0] * (1 - INSET), size[1], colour, scale), True, .8, bool(getattr(canvas.controller, "reduced_motion", False)))
