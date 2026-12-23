"""Marker: the song in print, filmed through a macro lens under one lamp, while a highlighter runs over every word.

The song is set as real documents: a book, a newspaper, a typed letter, a dictionary, a magazine, a telegram, a
notebook. Each is a Sheet laid out in its own units. The edit is a list of Shots, one for every printed row, joined
by whips along the page and by match cuts from one document to the next. Everything the camera and the pen do is a
function of the song's place, so a seek always lands on the right picture.
"""
from bisect import bisect_right
from dataclasses import dataclass, replace
from functools import lru_cache
import math
import unicodedata

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTextBoundaryFinder
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter, QPainterPath,
                           QPainterPathStroker, QPen, QPolygonF, QTextLayout, QTextOption, QTransform)

from .film import Stage, breath, chance, fold, luminance, shutter, smear, smooth, sway
from .film import alpha as _alpha
from .room_light import mix


EM = 64.                       # the type size a page is laid out at; the camera scales it to the screen
LEVEL = .46                    # how far down the screen the row being sung sits
DESK = QColor(9, 7, 6)         # what is under the page
RISE, FALL = .80, .27          # how far letters reach above and below their baseline, in ems
SOFT = 12 / EM                 # pixels per page unit of the page as it looks out of focus
TILE, LAP = 320, 2             # width of a piece of a sharp row, and its lap over the next one, in device pixels
BROAD = 4                      # the out-of-focus picture is painted this many times smaller
POOL = .12                     # how far the lamp's light can follow the words to either side, in canvas widths
CRISP = 220                    # type is never drawn larger than this many device pixels, only shown larger
BANDS = 14                     # the page seen in a break is drawn in this many pieces
UNSUNG = .5                    # how much of its ink a word shows before the marker has been over it
FINE = 42                      # type smaller than this many device pixels shows no fibres, and no creeping ink
PEN_EM = 23                    # pixels to an em in the picture of the pen, which is never sharp
PEN_MOST = .17                 # and the pen is never larger than for type this tall, in canvas heights: it is one pen
CUT_LEAD = .2                  # a cut lands this long before the first word of its line
PUNCH = .11                    # how hard the camera springs towards the page in a cut, as a logarithm of the scale
PAN = .4                       # canvas widths a second: the camera never pans along a row faster
PULL, LET_GO = .3, .5          # seconds for the lens to find a new row, at most, and to lose the last one
LOST, UNFOUND = .15, .24       # how soft a row is by then, and before it is found, in ems: as soft as the page round it
WIDER, OPENING = 1.5, .6       # how much more of the page the lamp lights in a break, and how long it takes to open
SET_OFF = .28                  # seconds for the smear of a whip to come in
FAINT = .026                   # a smear shorter than this, in canvas widths, still shows the letters under it
NEAR_SOFT = 4.                 # pixels of softness up to which the sharp letters still show through


# --- the documents -----------------------------------------------------------------------

@dataclass(frozen=True)
class Kind:
    """One sort of document: its type, its paper and how close the camera likes to come."""
    name: str
    family: str
    weight: int
    paper: tuple
    ink: tuple = (22, 18, 17)
    italic: bool = False
    size: float = 1.           # so that letters look equally tall in every face
    measure: float = 17.       # width of the column, in ems
    pitch: float = 1.5         # from row to row, in ems
    gap: float = 0.            # and this much more between two lines of the song
    indent: float = 0.
    hang: float = 0.
    align: str = "left"
    caps: bool = False
    jitter: float = 0.         # a typewriter's letters stand a little crooked
    tooth: float = 1.          # how rough the paper is
    spread: float = 1.         # how much the ink crept into it
    near: float = 1.           # how much closer than usual this one is filmed
    cool: bool = False         # filmed under a whiter lamp


BOOK = Kind("book", "Palatino Linotype", 400, (216, 189, 146), indent=1.2, pitch=1.52, measure=17.)
COLUMN = Kind("column", "Times New Roman", 400, (190, 185, 171), size=1.08, measure=12.6, pitch=1.3, indent=.9,
              align="justify", tooth=1.5, spread=1.7, cool=True)
HEADLINE = Kind("headline", "Times New Roman", 700, (190, 185, 171), size=1.1, measure=15.5, pitch=1.16, gap=6.4,
                tooth=1.5, spread=1.6, near=1.35, cool=True)
LETTER = Kind("letter", "Courier New", 700, (207, 193, 167), ink=(26, 24, 34), size=.98, measure=18.6, pitch=1.75,
              gap=.5, jitter=1., tooth=.9, spread=1.2)
DICTIONARY = Kind("dictionary", "Cambria", 400, (209, 174, 117), measure=12.8, pitch=1.34, hang=.9, gap=.16, tooth=1.25,
                  spread=1.4)
QUOTE = Kind("quote", "Georgia", 700, (210, 198, 180), ink=(20, 19, 22), italic=True, size=.96, measure=11.5, pitch=1.3,
             gap=6., tooth=.8, spread=.8, near=1.5)
TELEGRAM = Kind("telegram", "Courier New", 700, (196, 158, 101), ink=(24, 22, 40), size=.96, measure=17.5, pitch=1.62,
                gap=.35, caps=True, jitter=.8, tooth=1.2, spread=1.3)
NOTEBOOK = Kind("notebook", "Segoe Print", 400, (190, 198, 197), ink=(24, 32, 74), size=.86, measure=17.5, pitch=1.7,
                tooth=.8, spread=.5, cool=True)
# How far each lamp's light reaches to the left, the right, up and down, in canvas widths and heights, and how many
# degrees it leans. All of them light a whole row; what differs is the side the light comes from.
LAMPS = ((.80, .63, .46, .40, 7.), (.65, .65, .56, .38, -4.), (.63, .80, .46, .40, -7.), (.62, .62, .42, .38, 5.))
KINDS = (BOOK, COLUMN, HEADLINE, LETTER, DICTIONARY, QUOTE, TELEGRAM, NOTEBOOK)
TAPE = (218, 196, 154)         # the strips a telegram's words are pasted on with
DESKTOP = Kind("desktop", "Georgia", 700, (0, 0, 0), ink=(20, 16, 18), size=1., spread=.3)      # words without a page
OPENERS = (COLUMN, BOOK, LETTER)      # a title looks at home on these


@lru_cache(maxsize=64)
def _font(family, weight, italic, pixels, spacing=0.):
    face = QFont(family)
    face.setPixelSize(max(1, round(pixels)))
    face.setWeight(QFont.Weight(weight))
    face.setItalic(italic)
    face.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    if spacing:
        face.setWordSpacing(spacing)
    return face


def _backwards(text):
    """Whether this is read from right to left."""
    for ch in text:
        way = unicodedata.bidirectional(ch)
        if way in ("R", "AL"):
            return True
        if way == "L":
            return False
    return False


@dataclass
class Bit:
    """Part of a word on one row: when it is sung, and where the pen goes meanwhile."""
    word: int
    start: int                 # its letters in the row
    end: int
    begin: float
    finish: float
    a: float = 0.              # where the pen starts and ends, along the page
    b: float = 0.


class Stroke:
    """One pass of the pen: a phrase on one row."""

    def __init__(self, bits, way):
        self.bits, self.way = bits, way
        self.lo = min(min(bit.a, bit.b) for bit in bits)
        self.hi = max(max(bit.a, bit.b) for bit in bits)
        self.begins = [bit.begin for bit in bits]
        self.finish = bits[-1].finish

    def nib(self, position, whole=False):
        """Where along the page the ink ends now; None before the stroke. whole marks a word at once."""
        at = bisect_right(self.begins, position) - 1
        if at < 0:
            return None
        bit = self.bits[at]
        span = bit.finish - bit.begin
        if whole or position >= bit.finish or span <= 0:
            return bit.b
        # The pen slows down in a long word, as a hand does.
        slower = 1.25 + 1.1 * min(1., max(0., span - .45))
        return bit.a + (bit.b - bit.a) * (1 - (1 - (position - bit.begin) / span) ** slower)


class Row:
    """One printed row."""

    def __init__(self, kind, text, x, y, size, verse=-1, spacing=0., weight=None, italic=None):
        self.kind, self.text, self.x, self.y, self.size, self.verse = kind, text, x, y, size, verse
        face = _font(kind.family, weight or kind.weight, kind.italic if italic is None else italic, size, spacing)
        self.layout = QTextLayout(text, face)
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.NoWrap)
        self.way = -1 if _backwards(text) else 1
        option.setTextDirection(Qt.LayoutDirection.RightToLeft if self.way < 0 else Qt.LayoutDirection.LeftToRight)
        self.layout.setTextOption(option)
        self.layout.beginLayout()
        self.line = self.layout.createLine()
        self.line.setLineWidth(1e6)
        self.layout.endLayout()
        self.width = self.line.naturalTextWidth()
        self.shift = min(self.line.cursorToX(0)[0], self.line.cursorToX(len(text))[0]) if self.way < 0 else 0.
        self.ascent = self.line.ascent()
        self.bits, self.strokes, self.number = [], [], -1
        self.pitch = kind.pitch

    def at(self, letter):
        return self.x + self.line.cursorToX(letter)[0] - self.shift

    @property
    def middle(self):
        """The height of the pen's path: through the middle of the small letters."""
        return self.y - self.size * .27

    @property
    def thick(self):
        return self.size * 1.06

    def mark(self, bits, groups):
        """Give the row its strokes: bits in the order they are sung, groups = how many belong to each phrase."""
        self.bits = bits
        for bit in bits:
            bit.a, bit.b = self.at(bit.start), self.at(bit.end)
            if self.way * (bit.b - bit.a) < 0:
                bit.a, bit.b = bit.b, bit.a
        steady = all(self.way * (after.a - before.a) >= 0 for before, after in zip(bits, bits[1:]))
        first, pad, lap = 0, self.size * .15, self.size * .05
        for count in groups:
            part = bits[first:first + count]
            first += count
            if not part:
                continue
            if steady:
                for before, after in zip(part, part[1:]):
                    before.b = after.a                  # the pen stays on the paper between the words
                # Two passes on one row meet halfway, and a little over.
                part[0].a = joined - self.way * lap if first > count else part[0].a - self.way * pad
                if first < len(bits):
                    joined = (part[-1].b + bits[first].a) / 2
                    part[-1].b = joined + self.way * lap
                else:
                    part[-1].b += self.way * pad * 1.2
                self.strokes.append(Stroke(part, self.way))
            else:
                # Two ways of writing on one row: each word gets a stroke of its own.
                for bit in part:
                    bit.a, bit.b = bit.a - self.way * pad, bit.b + self.way * pad
                    self.strokes.append(Stroke([bit], self.way))
        self.steady = steady

    def draw(self, p):
        origin = QPointF(self.x - self.shift, self.y - self.ascent)
        if not self.kind.jitter:
            self.layout.draw(p, origin)
            return
        for run in self.layout.glyphRuns():
            places = []
            for k, place in enumerate(run.positions()):
                seed = place.x() + self.y * 3 + k
                places.append(place + QPointF((chance(seed) - .5) * .02 * self.size,
                                              (chance(seed + 9) - .5) * .05 * self.size) * self.kind.jitter)
            run.setPositions(places)
            p.drawGlyphRun(origin, run)


def _pieces(verse):
    """(word, letters, first letter's place, begin, finish) of everything sung in a verse."""
    words = verse.words
    for i, word in enumerate(words):
        following = words[i + 1].begin if i + 1 < len(words) else verse.finish
        finish = max(word.begin + .06, min(max(word.finish, word.begin + .06), max(following, word.begin + .06)))
        for k, (letters, moment) in enumerate(word.pieces):
            first = word.pieces[k - 1][0] if k else 0
            until = word.pieces[k + 1][1] if k + 1 < len(word.pieces) else finish
            yield i, first, letters, moment, max(moment + .04, until)


def _cased(kind, text):
    raised = text.upper() if kind.caps else text
    return raised if len(raised) == len(text) else text


def _split(text, face, measure):
    """Cut an endless word where letters part, never inside one: (from, to) of every piece."""
    layout = QTextLayout(text, face)
    layout.beginLayout()
    line = layout.createLine()
    line.setLineWidth(1e6)
    layout.endLayout()
    finder = QTextBoundaryFinder(QTextBoundaryFinder.BoundaryType.Grapheme, text)
    cuts, first, last = [], 0, 0
    begun = line.cursorToX(0)[0]
    while True:
        at = finder.toNextBoundary()
        if at < 0:
            break
        if abs(line.cursorToX(at)[0] - begun) > measure and last > first:
            cuts.append((first, last))
            first, begun = last, line.cursorToX(last)[0]
        last = at
    return cuts + [(first, len(text))]


def _wrap(kind, verse, measure, size):
    """A verse as rows of (word, from letter, to letter), broken where the singer stops when that looks no worse."""
    face = _font(kind.family, kind.weight, kind.italic, size)
    metrics = QFontMetricsF(face)
    ends = {end - 1 for _, end in verse.phrases}
    parts = []                 # (word, from, to, width, a phrase ends here)
    for i, word in enumerate(verse.words):
        text = _cased(kind, word.text)
        width = metrics.horizontalAdvance(text)
        cuts = [(0, len(text))] if width <= measure else _split(text, face, measure)
        for k, (a, b) in enumerate(cuts):
            parts.append((i, a, b, width if len(cuts) == 1 else metrics.horizontalAdvance(text[a:b]),
                          i in ends and k == len(cuts) - 1))
    space = metrics.horizontalAdvance(" ")
    best = [(0., 0)] + [(math.inf, 0)] * len(parts)
    for end in range(1, len(parts) + 1):
        width = -space
        for start in range(end - 1, -1, -1):
            width += parts[start][3] + (space if start + 1 == end or parts[start][0] != parts[start + 1][0] else 0.)
            if width > measure and start < end - 1:
                break
            slack = max(0., 1 - width / measure)
            cost = best[start][0] + slack ** 2 * (.35 if end == len(parts) else 1.) + .04
            if end < len(parts) and not parts[end - 1][4]:
                cost += .16
            if cost < best[end][0]:
                best[end] = (cost, start)
    rows, end = [], len(parts)
    while end:
        start = best[end][1]
        rows.append([part[:3] for part in parts[start:end]])
        end = start
    return rows[::-1]


# --- a sheet of paper --------------------------------------------------------------------

class Sheet:
    """One document: the lines of the song it is filmed for, and the rest of the page around them."""

    def __init__(self, number, kind, script, first, last, titled):
        self.number, self.kind, self.script = number, kind, script
        self.first, self.last, self.titled = first, last, titled
        self.rows, self.fill, self.rules, self.strips = [], [], [], []
        self.titles = []
        self.size = EM * kind.size
        self.skew = (chance(number * 7 + 3) - .5) * .13
        self.lamp = (number + int(4 * chance(len(script.title) + 2))) % len(LAMPS)
        self.dressed = False
        y = 0.
        self.of = {}
        for verse in range(first, last + 1):
            y = self._verse(verse, y) + kind.gap * EM * (kind.gap > 2)
        self.foot = y
        if titled:
            self._title()

    # Setting type

    def _verse(self, number, y, up=False):
        """Set a line of the song with its first row at y, or its last one when setting upwards; returns the next y."""
        kind, verse = self.kind, self.script.verses[number]
        measure, size, pitch = kind.measure * EM, self.size, kind.pitch * EM
        wrapped = _wrap(kind, verse, measure - max(kind.indent, kind.hang) * EM, size)
        if up:
            y -= pitch * (len(wrapped) - 1)
        face = _font(kind.family, kind.weight, kind.italic, size)
        metrics = QFontMetricsF(face)
        pieces = list(_pieces(verse))
        phrase = {}
        for k, (a, b) in enumerate(verse.phrases):
            phrase.update({i: k for i in range(a, b)})
        placed = []
        for r, parts in enumerate(wrapped):
            text, bits = "", []
            for k, (i, a, b) in enumerate(parts):
                if k and parts[k - 1][0] != i:
                    text += " "
                begins = len(text)
                text += _cased(kind, verse.words[i].text)[a:b]
                for word, start, end, begin, finish in pieces:
                    if word == i and start < b and end > a:
                        bits.append(Bit(i, begins + max(a, start) - a, begins + min(b, end) - a, begin, finish))
            indent = kind.indent * EM if r == 0 and kind.indent else kind.hang * EM if r and kind.hang else 0.
            room, natural, gaps = measure - indent, metrics.horizontalAdvance(text), text.count(" ")
            spacing = 0.
            if kind.align == "justify" and r < len(wrapped) - 1 and gaps:
                spacing = min(.55 * size, max(0., (room - natural) / gaps))
            row = Row(kind, text, indent, y, size, number, spacing)
            if row.way < 0:
                row.x = measure - row.width - indent
            row.number = r
            counts = []
            for bit in bits:
                if counts and counts[-1][0] == phrase.get(bit.word, 0):
                    counts[-1][1] += 1
                else:
                    counts.append([phrase.get(bit.word, 0), 1])
            row.mark(bits, [count for _, count in counts])
            placed.append(row)
            y += pitch
        self.of[number] = placed
        self.rows += placed
        if up:
            return y - pitch * (len(wrapped) + 1) - kind.gap * EM * (kind.gap <= 2)
        return y + kind.gap * EM * (kind.gap <= 2)

    def _title(self):
        """The song's name over the page, and who sings it."""
        kind, script = self.kind, self.script
        measure = max(kind.measure, 15.5) * EM
        blocks = []
        for text, scale in ((script.title, 1.75), (script.artist, .78)):
            text = " ".join(text.split())[:160]
            if not text:
                continue
            size = self.size * scale * (.8 if kind.gap > 2 and scale > 1 else 1.)
            face = _font(kind.family, 700 if scale > 1 else kind.weight, kind.italic or scale < 1, size)
            metrics, words, lines = QFontMetricsF(face), text.split(" "), [""]
            widest = max(metrics.horizontalAdvance(word) for word in words)
            if widest > measure:
                size *= measure / widest
                metrics = QFontMetricsF(_font(kind.family, 700, kind.italic, size))
            for word in words:
                if lines[-1] and metrics.horizontalAdvance(lines[-1] + " " + word) > measure:
                    lines.append(word)
                else:
                    lines[-1] = (lines[-1] + " " + word).strip()
            blocks.append((lines[:4], size, scale))
        top = min((row.y for row in self.rows), default=0.) - EM * (2.4 + (3. if kind.gap > 2 else 0.))
        for lines, size, scale in reversed(blocks):
            for text in reversed(lines):
                row = Row(kind, _cased(kind, text), 0., top, size, -2, weight=700 if scale > 1 else kind.weight,
                          italic=kind.italic or (scale < 1 and not kind.jitter))
                if kind.name in ("book", "headline", "quote"):
                    row.x = (kind.measure * EM - row.width) / 2
                self.titles.insert(0, row)
                top -= size * 1.14
            top -= EM * .55
        self._mark_title()

    def _mark_title(self):
        """The pen goes over the name in the first seconds, while there is time before the singing."""
        room = min(2.8, _opening(self.script)) if self.script.verses else 2.8
        head = [row for row in self.titles if row.size > self.size]
        begin, span = (room * .14, room * .5) if room > .6 else (-math.inf, 0.)
        total = sum(row.width for row in head) or 1.
        for row in head:
            words, at, bits = row.text.split(" "), 0, []
            for word in words:
                share = span * row.width / total / len(words)
                bits.append(Bit(0, at, at + len(word), begin, begin + share))
                begin += share
                at += len(word) + 1
            row.mark(bits, [len(bits)])

    # The rest of the page

    def dress(self):
        """Everything around the filmed lines, set the first time the sheet is needed."""
        if self.dressed:
            return
        self.dressed = True
        kind, script = self.kind, self.script
        pitch, measure = kind.pitch * EM, kind.measure * EM
        top = min((row.y for row in self.titles + self.rows), default=0.)
        spread = kind.gap > 2
        if not spread and not self.titles:
            y = -pitch - kind.gap * EM
            for number in range(self.first - 1, max(-1, self.first - 8), -1):
                y = self._verse(number, y, up=True)
                if y < -11 * pitch:
                    break
            top = min(row.y for row in self.rows)
        foot = self.foot
        if not spread:
            for number in range(self.last + 1, min(len(script.verses), self.last + 8)):
                foot = self._verse(number, foot)
                if foot > self.foot + 9 * pitch:
                    break
        getattr(self, "_" + kind.name)(top, foot, pitch, measure)

    def _run_on(self, x, top, foot, measure, size, pitch, seed, family=None, weight=None):
        """Running text of the song's own words, only ever seen out of focus."""
        kind, verses = self.kind, self.script.verses
        sung = verses[:self.first] or verses[self.last + 1:] or verses
        face = _font(family or kind.family, weight or 400, False, size)
        metrics = QFontMetricsF(face)
        words = [word.text for verse in sung[-30:] for word in verse.words]
        words = [word for word in words if metrics.horizontalAdvance(word) < measure * .9] or ["\u2014"]
        at, y, space = int(chance(seed) * len(words)), top, metrics.horizontalAdvance(" ")
        width = {word: metrics.horizontalAdvance(word) for word in set(words)}
        while y < foot:
            line, total = [], 0.
            while total < measure and len(line) < 24:
                word = words[at % len(words)]
                if line and total + width[word] > measure:
                    break
                line.append(word)
                total += width[word] + space
                at += 1
            gaps = max(1, len(line) - 1)
            spacing = min(size * .6, max(0., (measure - total + space) / gaps))
            self.fill.append((face, " ".join(line), x, y, size, spacing))
            y += pitch

    def _book(self, top, foot, pitch, measure):
        self.page = QRectF(-3.2 * EM, top - 5 * EM, measure + 6.6 * EM, max(foot - top + 8 * EM, 30 * EM))

    def _letter(self, top, foot, pitch, measure):
        self.page = QRectF(-3.4 * EM, top - 5 * EM, measure + 6.4 * EM, max(foot - top + 8 * EM, 30 * EM))

    def _notebook(self, top, foot, pitch, measure):
        self.page = QRectF(-3.6 * EM, top - 4 * EM, measure + 5.4 * EM, max(foot - top + 7 * EM, 28 * EM))

    def _telegram(self, top, foot, pitch, measure):
        self.page = QRectF(-3. * EM, top - 5 * EM, measure + 6. * EM, max(foot - top + 8 * EM, 26 * EM))

    def _dictionary(self, top, foot, pitch, measure):
        page = self.page = QRectF(-measure - 4.6 * EM, top - 3.4 * EM, measure * 2 + 7.6 * EM,
                                  max(foot - top + 6 * EM, 27 * EM))
        self._run_on(-measure - 1.5 * EM, page.top() + 3.4 * EM, page.bottom() - 2 * EM, measure, self.size, pitch,
                     self.number)
        self.rules.append((QRectF(-.78 * EM, page.top() + 2.2 * EM, .035 * EM, page.height() - 4 * EM), .75))

    def _column(self, top, foot, pitch, measure):
        side = measure + 1.5 * EM
        page = self.page = QRectF(-side - 2.4 * EM, top - 3.6 * EM, side * 3 + 3.4 * EM,
                                  max(foot - top + 6 * EM, 26 * EM))
        for k, x in enumerate((-side, side)):
            self._run_on(x, page.top() + 3.6 * EM, page.bottom() - 2 * EM, measure, self.size, pitch,
                         self.number + k * 5)
            rule = x + (measure + .73 * EM if k == 0 else -.77 * EM)
            self.rules.append((QRectF(rule, page.top() + 2.4 * EM, .04 * EM, page.height() - 4 * EM), .8))

    def _columns(self, page, y0, y1, count, seed, family=None):
        """Small text in narrow columns, with a rule between two of them."""
        inner = QRectF(page.left() + 2.2 * EM, y0, page.width() - 4.4 * EM, y1 - y0)
        gutter = .8 * EM
        wide = (inner.width() - gutter * (count - 1)) / count
        for k in range(count):
            x = inner.left() + k * (wide + gutter)
            self._run_on(x, y0 + .3 * EM, y1, wide, EM * .34, EM * .46, seed + k * 3, family)
            if k and not family:
                self.rules.append((QRectF(x - gutter / 2, y0, .025 * EM, y1 - y0), .7))

    def _spread(self, top, measure, count, family=None):
        """Large lines with small text above, between and below them."""
        wide = measure + 5.5 * EM
        page = self.page = QRectF(-2.75 * EM, top - (3.4 if self.titled else 9.) * EM, wide, 0)
        blocks = [(self.of[number][0].y, self.of[number][-1].y) for number in range(self.first, self.last + 1)]
        bands = [] if self.titled else [(page.top() + 2.4 * EM, blocks[0][0] - 1.9 * EM)]
        for (_, end), following in zip(blocks, [first for first, _ in blocks[1:]] + [blocks[-1][1] + 14 * EM]):
            bands.append((end + 1.15 * EM, following - 1.9 * EM if following != blocks[-1][1] + 14 * EM else following))
        if self.titled:
            low = max(row.y for row in self.titles)
            bands.append((low + .8 * EM, blocks[0][0] - 1.9 * EM))
        page.setHeight(blocks[-1][1] + 15 * EM - page.top())
        for k, (y0, y1) in enumerate(bands):
            if y1 - y0 > EM:
                self._columns(page, y0, y1, count, self.number * 3 + k * 11, family)
        for y0, y1 in blocks:
            for y, thick in ((y0 - 1.42 * EM, .09), (y0 - 1.27 * EM, .03), (y1 + .72 * EM, .03)):
                self.rules.append((QRectF(page.left() + 2.2 * EM, y, page.width() - 4.4 * EM, thick * EM), .85))

    def _headline(self, top, foot, pitch, measure):
        self._spread(top, measure, 4)

    def _quote(self, top, foot, pitch, measure):
        self._spread(top, measure, 3, "Segoe UI")

    @property
    def printed(self):
        return self.titles + self.rows


# --- the edit ----------------------------------------------------------------------------

FRAMES = (.13, .2, .108, .165, .25, .118, .185, .1, .15, .225)   # type size of each line in turn, to the height
MONTAGE = .4                   # seconds a repeated line stays on one document at least


@dataclass
class Shot:
    """What the camera is on from `turn`, and how it gets there."""
    turn: float
    sheet: int
    row: Row
    glide: float = 0.          # seconds a whip takes; 0 is a cut
    share: float = .13
    begin: float = 0.          # its first word
    match: int = -1            # the word that stays where it was on the screen, in a cut from page to page of one line
    whip: bool = False         # a cut hidden in a whip's blur
    wide: bool = False         # back from the page, to see most of it
    number: int = 0


def _kinds(script):
    """Which document every group of lines is on: [(kind, first verse, last verse)]; a repeated line gets several."""
    seed = sum(ord(ch) * (k + 1) for k, ch in enumerate(script.title + script.artist))
    order = sorted(KINDS, key=lambda kind: chance(seed + KINDS.index(kind) * 13))
    used, groups = [], []

    def pick(verse):
        letters, seconds = len(verse.text), verse.finish - verse.begin
        short = letters <= 16
        def cost(kind):
            large = kind.gap > 2
            value = order.index(kind) * .1
            if kind in used:
                value += max(0, 6 - used[::-1].index(kind)) * 1.5
            if large and (letters > 44 or seconds < 1.5):
                value += 20
            if short and not large and kind is not TELEGRAM:
                value += 2.5
            if not groups:
                value += 0 if kind in OPENERS else 9
            if verse.text and kind.caps and _cased(kind, verse.text) == verse.text and not verse.text.isupper():
                value += 6            # nothing to raise: another alphabet
            return value
        kind = min(KINDS, key=cost)
        used.append(kind)
        return kind

    verses, at = script.verses, 0
    while at < len(verses):
        verse = verses[at]
        cuts = _beats(verse) if verse.repeat and groups else []
        if cuts:
            groups += [(pick(verse), at, at, cut) for cut in cuts]
            at += 1
            continue
        count = 2 if verse.finish - verse.begin > 1.7 else 3
        if chance(seed + at) > .72:
            count += 1
        end = at
        while (end + 1 < len(verses) and end + 1 - at < count and verses[end + 1].section == verse.section
               and not (verses[end + 1].repeat and _beats(verses[end + 1]))):
            end += 1
        groups.append((pick(max(verses[at:end + 1], key=lambda each: len(each.text))), at, end, 0))
        at = end + 1
    return groups


def _beats(verse):
    """The words a repeated line cuts to another document on: the first one, and one or two more. Empty: too quick."""
    words, seconds = verse.words, verse.words[-1].begin - verse.begin
    parts = min(3, len(words), 1 + int(seconds / MONTAGE))
    cuts = [0]
    for k in range(1, parts):
        goal = verse.begin + (seconds + .3) * k / parts
        free = [i for i in range(cuts[-1] + 1, len(words)) if words[i].begin - words[cuts[-1]].begin >= MONTAGE]
        if free:
            cuts.append(min(free, key=lambda i: abs(words[i].begin - goal)))
    return cuts if len(cuts) > 1 else []


def cut(script):
    """The whole film: (sheets, shots)."""
    sheets, shots = [], []
    if not script.verses:
        return sheets, shots
    groups = _kinds(script)
    for k, (kind, first, last, _) in enumerate(groups):
        sheets.append(Sheet(k, kind, script, first, last, k == 0))
    opening = _opening(script)
    if sheets[0].titles and opening > .6:
        shots.append(Shot(-math.inf, 0, sheets[0].titles[0], begin=-math.inf))
        if opening > 7.:
            shots.append(Shot(4.6, 0, sheets[0].titles[0], glide=2.6, wide=True))
    for k, (kind, first, last, cue) in enumerate(groups):
        sheet, montage = sheets[k], first == last and (k + 1 < len(groups) and groups[k + 1][1] == first or cue)
        for number in range(first, last + 1):
            verse = script.verses[number]
            share = FRAMES[number % len(FRAMES)]
            rows = sheet.of[number]
            before = shots[-1] if shots else None
            upto = groups[k + 1][3] if montage and k + 1 < len(groups) and groups[k + 1][1] == first else math.inf
            for row in rows:
                words = [bit for bit in row.bits if cue <= bit.word < upto]
                if not words:
                    continue
                begin = words[0].begin
                shot = Shot(begin, k, row, share=share, begin=begin, number=number)
                fresh = before is None or before.sheet != k
                if fresh and cue:
                    shot.match = cue
                elif fresh:
                    shot.turn = min(begin, max(verse.turn, begin - (.5 if before and before.wide else CUT_LEAD)))
                    calm = (before and not before.wide and shot.turn - before.row.bits[-1].begin > .3
                            and begin - shot.turn > .15)
                    shot.whip = bool(calm and chance(number * 3 + 1) > .3)
                elif before.row.verse < 0:
                    shot.turn = opening
                elif before.number != number or before.wide:
                    shot.turn = verse.turn
                else:
                    last_bit = before.row.bits[-1]
                    said = last_bit.begin + .5 * min(.5, last_bit.finish - last_bit.begin)
                    shot.turn = min(begin, max(said, begin - .36))
                if not fresh:
                    shot.glide = min(.72, max(.24, (begin - shot.turn) / .62))
                if before:
                    shot.turn = max(shot.turn, before.turn)
                shots.append(shot)
                before = shot
            resting = next((rest for rest in script.rests if verse.finish < rest[0] < verse.finish + 1.5), None)
            if resting and (number < last or k + 1 == len(groups) or groups[k + 1][1] != number):
                shots.append(Shot(max(resting[0], shots[-1].turn), k, shots[-1].row, glide=1.9, wide=True,
                                  number=number))
    return sheets, shots


def _opening(script):
    """When the camera leaves the title for the first line: it stays as long as it can."""
    return max(script.verses[0].turn, script.verses[0].begin - .5)


def _swing(u):
    """A whip's way: off at once, there early, and settling softly."""
    u = min(1., max(0., u))
    return 1 - (1 - u) ** 4 * (1 + 4 * u)


class Lens:
    """The film for one size of canvas: where the camera is at any moment."""

    AHEAD = np.linspace(-.26, .42, 9)          # the camera's place is a mean over these seconds: it leads the pen
    LAMP = np.linspace(-.12, .14, 5)

    def __init__(self, sheets, shots, w, h, reduced):
        self.sheets, self.shots, self.w, self.h, self.reduced = sheets, shots, w, h, reduced
        self.ref = min(h, w * .62) if w < 2.2 * h else min(w * .5, h * 1.55)
        self.turns = [shot.turn for shot in shots]
        self.framings, self.entries, self.fronts, self.ways = {}, {}, {}, {}

    def shot(self, position):
        return max(0, bisect_right(self.turns, position) - 1)

    def framing(self, k):
        """(scale, moments, camera's x at them, words' middles at them, y) of a shot."""
        entry = self.framings.get(k)
        if entry is None:
            entry = self.framings[k] = self._frame(self.shots[k])
        return entry

    def _frame(self, shot):
        w, h, row, sheet = self.w, self.h, shot.row, self.sheets[shot.sheet]
        if shot.wide:
            sheet.dress()
            scale = min(max(w * .96 / sheet.page.width(), self.ref * .036 / EM), self.ref * .062 / EM)
            x, y = sheet.page.center().x(), row.middle + (.5 - .52) * h / scale
            if sheet.page.width() * scale > w:
                x = row.x + min(row.width, w * .6 / scale) / 2
            if row.verse == -2:
                y = row.middle + .2 * h / scale
            y = max(y, sheet.page.top() + .3 * h / scale)
            middle = row.x + row.width / 2
            return scale, np.zeros(1), np.full(1, x), np.full(1, middle), y
        if row.verse == -2:
            head = sheet.titles
            left, right = min(r.x for r in head), max(r.x + r.width for r in head)
            top, foot = head[0].y - head[0].size * .7, head[-1].y
            scale = min(w * .66 / max(EM, right - left), h * .5 / max(EM, foot - top), self.ref * .22 / head[0].size)
            x = np.full(1, (left + right) / 2)
            return scale, np.zeros(1), x, x, (top + foot) / 2 + .03 * h / scale
        words = {}
        for bit in row.bits:
            lo, hi, begin = words.get(bit.word, (math.inf, -math.inf, bit.begin))
            words[bit.word] = (min(lo, bit.a, bit.b), max(hi, bit.a, bit.b), min(begin, bit.begin))
        words = sorted(words.values(), key=lambda word: word[2])
        widest = max(hi - lo for lo, hi, _ in words)
        seconds = max(.2, row.bits[-1].finish - row.bits[0].begin)
        rows = [other for other in sheet.of.get(row.verse, [row])]
        scale = self.ref * shot.share * sheet.kind.near / EM
        scale = min(scale, .62 * w / widest, (.7 * w + PAN * w * seconds) / row.width)
        if self.reduced:
            scale = min(scale, .74 * w / row.width)
        elif len(rows) > 1:
            longest = max(other.width for other in rows)
            pace = sum(other.bits[-1].finish - other.bits[0].begin for other in rows) / len(rows)
            scale = min(scale, (.72 + .14 * max(0., pace - 1.2)) * w / longest)
        scale = max(scale, min(self.ref * .052 / EM, .84 * w / widest))
        page = w / scale
        times = np.array([word[2] for word in words])
        middles = np.array([(word[0] + word[1]) / 2 for word in words])
        left, right = row.x, row.x + row.width
        if row.width <= page * .76:
            # The whole row fits: the camera only leans the way the pen goes.
            aims = (left + right) / 2 + (middles - (left + right) / 2) * .16
        else:
            ahead = row.way * .1 * page
            start = middles[0] + ahead
            start = min(start, left + .37 * page) if row.way > 0 else max(start, right - .37 * page)
            finish = middles[-1] - row.way * .02 * page
            finish = max(finish, right - .37 * page) if row.way > 0 else min(finish, left + .37 * page)
            run = middles[-1] - middles[0]
            part = (middles - middles[0]) / run if abs(run) > 1 else np.zeros(len(middles))
            aims = start + (finish - start) * part
        if len(times) > 2:
            # Half with the words and half at one even speed, so that a long word does not jerk the camera along.
            even = aims[0] + (aims[-1] - aims[0]) * (times - times[0]) / max(.01, times[-1] - times[0])
            aims = (aims + even) / 2
        for i, (lo, hi, _) in enumerate(words):
            keep = max(0., .38 * page - (hi - lo) / 2)
            aims[i] = min(middles[i] + keep, max(middles[i] - keep, aims[i]))
        return scale, times, aims, middles, row.middle + (.5 - LEVEL) * h / scale

    def own(self, k, t):
        """Where this shot alone would have the camera."""
        shot = self.shots[k]
        scale, times, aims, _, y = self.framing(k)
        if self.reduced:
            # Still: the whole row when it fits, or else a step for every word.
            if shot.wide or shot.row.width * scale <= self.w * .86:
                return float(aims.mean()), y, math.log(scale)
            return float(aims[max(0, bisect_right(times.tolist(), t) - 1)]), y, math.log(scale)
        x = float(np.interp(t + self.AHEAD, times, aims).mean()) if len(times) > 1 else float(aims[0])
        since = max(0., t - (shot.turn if math.isfinite(shot.turn) else 0.))
        # Slowly closer all through a row; slowly back in a break.
        creep = -.045 + .12 * (1 - math.exp(-since / 2.8)) if not shot.wide else -.05 * (1 - math.exp(-since / 9.))
        return x, y, math.log(scale) + creep

    def _entry(self, k):
        """How far a match cut starts from its own framing, to land where the last picture was."""
        entry = self.entries.get(k)
        if entry is None:
            entry = (0., 0.)
            shot = self.shots[k]
            if k and not shot.glide and not self.reduced and math.isfinite(shot.turn):
                old, new = self.pose(k - 1, shot.turn), self.own(k, shot.turn)
                closer = max(-.4, min(.4, old[2] - new[2]))
                aside = 0.
                if shot.match >= 0:
                    closer = max(-.8, min(.8, old[2] - new[2]))
                    was, now = (self._middle(j, shot.match) for j in (k - 1, k))
                    if was is None:
                        was = float(np.interp(shot.turn, self.framing(k - 1)[1], self.framing(k - 1)[3]))
                    if now is not None:
                        aside = now - (was - old[0]) * math.exp(old[2] - new[2] - closer) - new[0]
                        far = .16 * self.w / math.exp(new[2] + closer)
                        aside = max(-far, min(far, aside))
                entry = (aside, closer)
            self.entries[k] = entry
        return entry

    def far(self, k):
        """Whether the way to this shot is long enough for a blur. From one row to the next it is not: the camera only
        steps down, and the words must stay readable."""
        if k not in self.ways:
            shot = self.shots[k]
            old, new = self.pose(k - 1, shot.turn), self.own(k, shot.turn + shot.glide)
            self.ways[k] = math.hypot(new[0] - old[0], new[1] - old[1]) * math.exp(new[2]) > .3 * self.w
        return self.ways[k]

    def _middle(self, k, word):
        spots = [value for bit in self.shots[k].row.bits if bit.word == word for value in (bit.a, bit.b)]
        return (min(spots) + max(spots)) / 2 if spots else None

    def pose(self, k, t):
        """(x, y, logarithm of the scale) at this moment, on the way there or arrived."""
        shot = self.shots[k]
        x, y, zoom = self.own(k, t)
        if self.reduced:
            return x, y, zoom
        if not shot.glide:
            aside, closer = self._entry(k)
            since = max(0., t - shot.turn)         # a song can begin before its first shot does
            if since < 1.5:
                # It lands where the last picture was, is thrown a little closer, and settles.
                left = math.exp(-5.5 * since) * math.cos(4.5 * since)
                x, zoom = x + aside * left, zoom + closer * left + PUNCH * math.exp(-9 * since) * math.sin(15 * since)
        elif k and t < shot.turn + shot.glide:
            u = (t - shot.turn) / shot.glide
            e = u * u * u * (u * (6 * u - 15) + 10) if shot.wide else _swing(u)
            was = self.pose(k - 1, t)
            x, y, zoom = (a + (b - a) * e for a, b in zip(was, (x, y, zoom)))
        return x, y, zoom

    def ahead(self, k, t):
        """Where the words begin that nobody has sung yet; None when there are none left on the row."""
        row = self.shots[k].row
        if k not in self.fronts:
            begins, ends, way = [], [], row.way
            for bit in row.bits:
                far = max(bit.a, bit.b) if way > 0 else min(bit.a, bit.b)
                if ends and bit.word == word:
                    ends[-1] = max(ends[-1], far) if way > 0 else min(ends[-1], far)
                else:
                    begins.append(bit.begin)
                    ends.append(far)
                word = bit.word
            self.fronts[k] = np.array(begins), np.array(ends)
        times, ends = self.fronts[k]
        if self.reduced:
            return float(ends[max(0, bisect_right(times.tolist(), t) - 1)])
        return float(np.interp(t + self.LAMP, times, ends).mean())


# --- paper and ink -----------------------------------------------------------------------

def _grain(size, *layers, seed=1):
    """A seamless square of noise, about -1 to 1: every layer is (strength, softness across, softness down)."""
    # Noise is made as waves of every length at once, so one transform makes it all.
    rng = np.random.default_rng(seed)
    x, y = np.fft.rfftfreq(size)[None] * math.tau, np.fft.fftfreq(size)[:, None] * math.tau
    waves = rng.standard_normal((size, size + 2), np.float32).view(np.complex64)
    shape = 0.
    for strength, across, down in layers:
        part = np.exp(-(x * across) ** 2 / 2) * np.exp(-(y * down) ** 2 / 2)
        shape = shape + (strength / np.sqrt((part ** 2).mean())) ** 2 * part ** 2
    noise = np.fft.irfft2(waves * np.sqrt(shape), (size, size))
    return (noise / noise.std() * math.sqrt(sum(strength ** 2 for strength, _, _ in layers))).astype(np.float32)


def _dyed(levels, table):
    """An image from a table of 256 colours, by level."""
    levels = np.ascontiguousarray(levels, np.uint8)
    pixels = table[levels]
    return QImage(pixels.data, levels.shape[1], levels.shape[0], levels.shape[1] * 4,
                  QImage.Format.Format_ARGB32_Premultiplied).copy()


def _shades(light, dark):
    """The table for a paper's relief: below the middle it darkens, above it lightens."""
    level = np.linspace(-1, 1, 256)
    opacity = np.where(level > 0, level * light, -level * dark) * 255
    white = np.where(level > 0, opacity, 0)
    a, v = opacity.astype(np.uint32), white.astype(np.uint32)
    return (a << 24 | v << 16 | v << 8 | v).astype(np.uint32)


@lru_cache(maxsize=1)
def _tooth():
    """The paper's own fibres, lit from the upper left."""
    size = 512
    sheet = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    sheet.fill(Qt.GlobalColor.black)
    p = QPainter(sheet)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    for k in range(230):
        x, y, way, long = chance(k) * size, chance(k + .3) * size, chance(k + .6) * math.tau, 14 + 46 * chance(k + .8)
        bend = (chance(k + .4) - .5) * 1.6
        path = QPainterPath(QPointF(0, 0))
        path.quadTo(QPointF(math.cos(way) * long / 2, math.sin(way) * long / 2),
                    QPointF(math.cos(way + bend) * long, math.sin(way + bend) * long))
        p.setPen(QPen(QColor(255, 255, 255, 60 + int(90 * chance(k + .1))), .9 + 1.3 * chance(k + .2)))
        for dx in (0, size if x < 70 else -size if x > size - 70 else None):
            for dy in (0, size if y < 70 else -size if y > size - 70 else None):
                if dx is not None and dy is not None:
                    p.drawPath(path.translated(x + dx, y + dy))
    p.end()
    fibres = np.frombuffer(sheet.constBits(), np.uint8).reshape(size, size, 4)[..., 0].astype(np.float32) / 255
    height = _grain(size, (.5, .8, .8), (.5, 1.9, 1.9), (.45, 6., 6.)) + fibres * 2.4
    relief = height - np.roll(height, (1, 1), (0, 1))
    relief = np.clip(relief / (relief.std() * 3.2), -1, 1)
    return _dyed((relief * 127 + 128).astype(np.uint8), _shades(.12, .2))


@lru_cache(maxsize=1)
def _mottle():
    """Slow unevenness in the paper's tone, one em to sixteen pixels."""
    cloud = np.clip(_grain(256, (.6, 5., 5.), (1., 22., 22.), seed=5) / 3.4, -1, 1)
    return _dyed((cloud * 127 + 128).astype(np.uint8), _shades(.04, .065))


@lru_cache(maxsize=1)
def _rough():
    """Where a printed letter's edge gives way, and how evenly it took the ink."""
    edge = np.clip(_grain(512, (.7, .9, .9), (1., 2.4, 2.4), seed=8) / 3, -1, 1)
    body = np.clip(_grain(512, (1., 1.4, 1.4), (1.2, 9., 9.), seed=9) / 3.6, -1, 1)
    return edge.astype(np.float32), body.astype(np.float32)


@lru_cache(maxsize=1)
def _streaks():
    """The streaks a felt tip leaves along its way."""
    return np.clip(_grain(512, (1., 60., 1.5), (.9, 110., 5.), seed=12) / 3, -1, 1).astype(np.float32)


@lru_cache(maxsize=32)
def fluorescent(rgb):
    """(thin, wet) ink of a highlighter in this colour: as strong as it can be with print still easy to read on it."""
    colour = QColor(rgb)
    hue, value = max(0., colour.hsvHueF()), 1.
    strength = max(.62, min(.9, colour.hsvSaturationF() * 1.1))
    thin = QColor.fromHsvF(hue, strength, value)
    while luminance(thin) < .44 and strength > .08:
        strength -= .02
        thin = QColor.fromHsvF(hue, strength, value)
    while luminance(thin) > .66:
        value -= .02
        thin = QColor.fromHsvF(hue, strength, value)
    thin = QColor(thin.red(), round(thin.green() * .985), round(thin.blue() * .95))      # under a warm lamp
    wet = QColor.fromHsvF(hue, min(1., thin.hsvSaturationF() * 1.3 + .05), value * .86)
    return thin, wet


@lru_cache(maxsize=16)
def _print_table(rgb):
    level = np.arange(256, dtype=np.float32) / 255
    r, g, b = (np.round(level * c).astype(np.uint32) for c in rgb)
    return (np.arange(256, dtype=np.uint32) << 24 | r << 16 | g << 8 | b).astype(np.uint32)


@lru_cache(maxsize=16)
def _whole_print(paper, ink):
    """What to multiply a half printed letter by to get the whole one, by how dark it is on this paper; paper stays."""
    level = np.arange(256, dtype=np.float32) / paper
    half, full = 1 - UNSUNG * (1 - ink / paper), ink / paper
    part = np.clip((.84 - level) / (.84 - half), 0, 1)
    return (1 + (full / half - 1) * part).astype(np.float32)


def _mask(w, h):
    image = QImage(w, h, QImage.Format.Format_Alpha8)
    image.fill(0)
    return image


def _levels(image):
    """The bytes of an image of one byte to a pixel."""
    return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())[:, :image.width()]


def _near(values, step):
    """A quick soft copy of a mask: the mean of nine places `step` pixels apart."""
    step = max(1, step)
    result = values * 1.
    for axis in (0, 1):
        spread = result.copy()
        ahead, behind = [slice(None)] * 2, [slice(None)] * 2
        ahead[axis], behind[axis] = slice(step, None), slice(None, -step)
        if result.shape[axis] <= step:
            continue
        spread[tuple(behind)] += result[tuple(ahead)]
        spread[tuple(ahead)] += result[tuple(behind)]
        edge = [slice(None)] * 2
        edge[axis] = slice(0, step)
        spread[tuple(edge)] += result[tuple(edge)]
        edge[axis] = slice(-step, None)
        spread[tuple(edge)] += result[tuple(edge)]
        result = spread / 3
    return result


def _blurred(image, reach):
    """The image out of focus by `reach` pixels, in place, with nothing moved."""
    for dx, dy in ((reach, 0), (-reach, 0), (0, reach), (0, -reach)):
        fold(image, dx, dy)
    return image


def _blank(w, h, colour=None):
    image = QImage(max(1, w), max(1, h), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent if colour is None else colour)
    return image


def _painter(image):
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    return p


def stroke_path(row, stroke, inset=0.):
    """The outline of a pass of the pen: a chisel tip's slanted ends, and edges no hand holds quite straight."""
    size, thick = row.size, row.thick
    seed = row.y * .37 + stroke.lo * .11 + 1
    lo, hi = stroke.lo + inset, stroke.hi - inset
    count = max(2, math.ceil((hi - lo) / (size * .5)))
    lean = size * .07
    def edge(side, k):
        x = lo + (hi - lo) * k / count
        wander = (chance(seed + side * 40 + k) - .5) * size * .045 + math.sin(seed + k * .9) * size * .014
        slant = lean if side < 0 else -lean
        return QPointF(min(hi + lean, max(lo - lean, x + slant)), row.middle + side * (thick / 2 - inset) + wander)
    path = QPainterPath()
    for side, places in ((-1, range(count + 1)), (1, range(count, -1, -1))):
        points = [edge(side, k) for k in places]
        if path.elementCount():
            path.lineTo(points[0])
        else:
            path.moveTo(points[0])
        for before, point in zip(points, points[1:]):
            path.quadTo(before, (before + point) / 2)
        path.lineTo(points[-1])
    path.closeSubpath()
    return path


@lru_cache(maxsize=8)
def _pen_picture(rgb, way):
    """The marker as the lens sees it from above its tip, blurrier the farther it rises from the paper: (image, its tip,
    the parts of it with anything in them)."""
    e, (w, h) = PEN_EM, (10 * PEN_EM, 17 * PEN_EM)
    tip = QPointF(1.8 * e, 1.6 * e)
    _, wet = fluorescent(rgb)
    black, lamp = QColor("#000000"), QColor("#fff2e0")
    lean = math.radians(74)            # held steeply, so that it lies clear of the words to come
    along, beside = QPointF(math.cos(lean), math.sin(lean)), QPointF(-math.sin(lean), math.cos(lean))
    def shape(*points, corner=0.):
        """An outline through points given along the pen and beside it, or as they lie on the page."""
        path = QPolygonF([tip + (QPointF(a, b) if flat else along * a + beside * b) * e for a, b, flat in points])
        whole = QPainterPath()
        whole.addPolygon(path)
        whole.closeSubpath()
        if corner:
            round_ = QPainterPathStroker(QPen(black, corner * e, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                                              Qt.PenJoinStyle.RoundJoin))
            whole = whole.united(round_.createStroke(whole))
        return whole
    def barrel(a, half, colour):
        """Round, with the lamp along its left side."""
        look = QLinearGradient(tip + (along * a - beside * half) * e, tip + (along * a + beside * half) * e)
        for place, value in ((0, mix(colour, black, .5)), (.45, mix(colour, black, .14)), (.74, mix(colour, lamp, .4)),
                             (.86, colour), (1, mix(colour, black, .3))):
            look.setColorAt(place, value)
        return look
    # The body, the collar that holds the tip, and the felt: cut at a slant, wide enough for the whole stroke.
    body = shape((2.1, 1.02, None), (2.1, -1.02, None), (28, -1.06, None), (28, 1.06, None), corner=.2)
    collar = shape((1.08, .52, None), (1.08, -.52, None), (1.7, -.8, None), (2.2, -.86, None), (2.2, .86, None),
                   (1.7, .8, None), corner=.08)
    felt = shape((.0, -.5, 1), (-.13, .5, 1), (1.2, .44, None), (1.2, -.44, None), (.46, .1, 1), corner=.05)
    shadow, layers = _blank(w, h), []
    p = _painter(shadow)
    p.translate(.55 * e, .35 * e)
    for part in (felt, collar, body):
        p.fillPath(part, QColor(18, 9, 3))
    p.end()
    for reach in (2, 6, 14):
        layer = _blank(w, h)
        p = _painter(layer)
        p.fillPath(body, barrel(3., 1.1, mix(wet, lamp, .1)))
        p.fillPath(collar, barrel(1.7, .82, mix(wet, QColor(40, 36, 40), .7)))
        cut_face = QLinearGradient(tip + QPointF(-.1 * e, 0), tip + QPointF(.62 * e, .3 * e))
        for place, value in ((0, mix(wet, black, .3)), (.16, mix(wet, black, .1)), (.3, mix(wet, lamp, .16)),
                             (1, mix(wet, black, .22))):
            cut_face.setColorAt(place, value)
        p.fillPath(felt, cut_face)
        p.end()
        layers.append(_blurred(layer, reach))
    _blurred(shadow, 14)
    pixels = [np.frombuffer(image.constBits(), np.uint8).reshape(h, w, 4).astype(np.float32) for image in layers]
    x, y = np.meshgrid(np.arange(w) - tip.x(), np.arange(h) - tip.y())
    far = (x * along.x() + y * along.y()) / e
    rise = np.clip(far / 3.6, 0, 1)[..., None] * 2
    near, mid, away = pixels
    result = np.where(rise < 1, near + (mid - near) * rise, mid + (away - mid) * (rise - 1))
    under = np.frombuffer(shadow.constBits(), np.uint8).reshape(h, w, 4).astype(np.float32) * .42
    # Thin things this near the lens are half seen through, so the letters under the tip can still be read.
    result *= .6 + .4 * np.clip((y / e - .1) / .5, 0, 1)[..., None]
    result = np.ascontiguousarray(np.clip(result + under * (1 - result[..., 3:] / 255) + .5, 0, 255).astype(np.uint8))
    image = QImage(result.data, w, h, w * 4, QImage.Format.Format_ARGB32_Premultiplied).copy()
    if way < 0:
        image, tip = image.flipped(Qt.Orientation.Horizontal), QPointF(w - tip.x(), tip.y())
        result = result[:, ::-1]
    # It lies aslant, so it is painted in bands no wider than they need to be.
    parts, tall = [], 24
    for y in range(0, h, tall):
        used = np.flatnonzero(result[y:y + tall, :, 3].max(axis=0) > 1)
        if used.size:
            parts.append(QRectF(used[0], y, used[-1] - used[0] + 1, min(tall, h - y)))
    return image, tip, parts


# --- the stage ---------------------------------------------------------------------------

class MarkerStage(Stage):
    """One canvas's film of the page."""

    def begin(self):
        self.sheets, self.shots = cut(self.script)
        self.turns = [shot.turn for shot in self.shots]
        self.lens = None
        self.clock = self.pair = None
        self.live = {}             # the pieces of this frame, and how large they are
        self.ready = None          # what was last found to be drawn already
        self.veils = {}            # the dark round each lamp
        self.pens = set()          # the colours a pen has been drawn in
        self.slips = None          # the size of the desktop strip, and the rows set for it

    # The moment

    def _tick(self, f):
        """The camera's clock: the song's place, with the player's small corrections taken out."""
        if self.clock is None or f.cut or abs(self.clock - f.position) > .4:
            self.clock = f.position
        else:
            if f.playing:
                self.clock += f.elapsed
            self.clock += (f.position - self.clock) * (1 - math.exp(-7 * f.elapsed))
        return self.clock

    def shoot(self, p, f):
        if f.w < 4 or f.h < 4:
            return
        share = p.deviceTransform().m11()          # what is really painted on may not be the window
        f.dpr = share if share > 0 else f.dpr
        self.store.budget = min(12_000_000, max(1_500_000, round(f.w * f.h * f.dpr ** 2 * 4.3)))
        self.pair, self.live = self.dye.take((f.main, f.other)), {}
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if f.floating:
            if self.shots:
                self._float(p, f)
            return
        if not self.shots:
            p.fillRect(QRectF(0, 0, f.w, f.h), DESK)
            return
        size = (f.w, f.h, f.reduced)
        if self.lens is None or (self.lens.w, self.lens.h, self.lens.reduced) != size:
            self.lens = Lens(self.sheets, self.shots, *size)
            self.store.clear()
        t = self._tick(f)
        _Picture(self, f, t).paint(p)

    def colour(self, verse):
        """The two colours take turns, line by line."""
        return self.pair[0 if verse < 0 else verse % 2].rgb()

    # On the desktop

    def _float(self, p, f):
        """Desktop lyrics have no page: the marker's strokes alone carry the words, and bring them as they are sung."""
        size = f.w, f.h
        if self.slips is None or self.slips[0] != size:
            self.slips = size, {}
            self.store.clear()
        verses, position = self.script.verses, f.position
        k = self.script.verse(position)
        turn = verses[0].turn
        if k < 0:
            rows, over = self._slips(-2, f), turn - .1
        else:
            rows, over = self._slips(k, f), verses[k + 1].begin if k + 1 < len(verses) else math.inf
        now = [i for i, row in enumerate(rows) if row.strokes and row.strokes[0].begins[0] <= position]
        if not now:
            return
        now = now[-1]
        if k >= 0:
            over = min(over, verses[k].finish + 2.2)
        begun = rows[now].strokes[0].begins[0]
        replaced = 0 <= k < len(verses) - 1 and over == verses[k + 1].begin         # the next line takes its place
        shown = 1. if f.reduced or replaced else smooth((over - position) / .3)
        if position >= over:
            return
        self.lean(f, max(0, k) + now)
        if not f.reduced and position - begun < .16:
            before = rows[now - 1] if now else self._slips(k - 1, f)[-1] if k > 0 else None
            if before is not None and before.strokes and position - before.strokes[-1].finish < 1.:
                gone = smooth((position - begun + .04) / .2)
                self._slip(p, f, before, position, (1 - gone) ** 2, -.9 * gone)
        self._slip(p, f, rows[now], position, shown, 0.)

    def _slips(self, number, f):
        """A line of the song as rows that fit the desktop strip, laid out round (0, 0)."""
        kept = self.slips[1]
        if number in kept:
            return kept[number]
        em = min(f.h * .4, f.w * .075, 150.)
        measure = f.w * .84 / em * EM
        if number == -2:
            text = self.script.title or self.script.artist
            row = Row(DESKTOP, " ".join(text.split())[:90] or "♪", 0., 0., EM, -2)
            head = Sheet.__new__(Sheet)
            head.script, head.size, head.titles = self.script, 1., [row]
            head._mark_title()
            rows = [row]
        else:
            sheet = Sheet.__new__(Sheet)
            sheet.kind, sheet.script = replace(DESKTOP, measure=measure / EM), self.script
            sheet.size, sheet.rows, sheet.of = EM, [], {}
            sheet._verse(number, 0.)
            rows = sheet.rows
        for row in rows:
            row.fit = min(1., measure / max(1., row.width)) * em / EM
        kept[number] = rows
        while len(kept) > 6:
            del kept[next(iter(kept))]
        return rows

    def _slip(self, p, f, row, position, opacity, lifted):
        """One row on the desktop: the ink so far, and the letters it has reached."""
        made = row.fit * f.dpr
        room = QRectF(row.x - .5 * EM, row.y - 1.1 * EM, row.width + EM, 1.65 * EM)
        key = "slip", row.verse, row.number, round(made, 3), self.colour(row.verse)
        image = self.piece(key, lambda: self._strip_of_ink(row, room, made))
        view = (QTransform().translate(f.w / 2, f.h / 2).rotate(self.camera.roll).scale(row.fit, row.fit)
                .translate(-row.x - row.width / 2, -row.middle + lifted * EM))
        p.save()
        p.setTransform(view, True)
        p.setOpacity(opacity)
        if position < row.strokes[-1].finish:
            shape = QPainterPath()
            shape.setFillRule(Qt.FillRule.WindingFill)
            for stroke in row.strokes:
                nib = stroke.nib(position, f.reduced)
                if nib is not None:
                    far = stroke.way * .5 * EM
                    lo, hi = sorted((nib, (stroke.lo if stroke.way > 0 else stroke.hi) - far))
                    lean = .07 * EM
                    shape.addPolygon(QPolygonF([QPointF(lo, room.top()), QPointF(hi + lean, room.top()),
                                                QPointF(hi - lean, room.bottom()), QPointF(lo, room.bottom())]))
            p.setClipPath(shape, Qt.ClipOperation.IntersectClip)
        p.drawImage(room, image)
        p.restore()
        if row.verse >= 0:
            box = QRectF(row.x, row.y - RISE * EM, row.width, (RISE + FALL) * EM)
            self.hit(box, self.script.verses[row.verse].line, view)

    def _strip_of_ink(self, row, room, made):
        w, h = max(1, math.ceil(room.width() * made)), max(1, math.ceil(room.height() * made))
        density = self._density(row, room, w, h, made)
        thin, wet = (colour.getRgb()[2::-1] for colour in fluorescent(self.colour(row.verse)))
        cover, twice = np.minimum(density * 1.03, 1), np.clip(density * 1.7 - 1.75, 0, 1)
        ink = np.empty((h, w, 4), np.uint8)
        for c in range(3):
            ink[..., c] = (thin[c] + (wet[c] - thin[c]) * twice) * cover
        ink[..., 3] = cover * 255
        strokes = QImage(ink.data, w, h, w * 4, QImage.Format.Format_ARGB32_Premultiplied)
        under = _blank(w, h)
        p = _painter(under)
        p.drawImage(0, 0, strokes)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        p.fillRect(0, 0, w, h, QColor(0, 0, 0, 90))
        p.end()
        soft = max(2, round(EM * made * .05))
        image = _blurred(under, soft).copy(0, -soft, w, h)
        p = _painter(image)
        p.drawImage(0, 0, strokes)
        p.drawImage(0, 0, print_rows([row], room, w, h, made))
        p.end()
        return image

    # Pieces of the picture, drawn once and kept

    def piece(self, key, make):
        """A kept piece, remembered as part of this frame: those are never thrown away for ones that come later."""
        image = self.store.get(key, make)
        self.live[key] = image.width() * image.height()
        return image

    def base_key(self, sheet, active, done=False):
        return "base", sheet.number, id(active), done, self.pair[0].rgb(), self.pair[1].rgb()

    def base(self, sheet, active, done=False):
        """The whole page out of focus, without the row that is in it; done puts that row back among the others."""
        return self.piece(self.base_key(sheet, active, done), lambda: self._base(sheet, active, done))

    def frame_of(self, sheet):
        """What the soft page covers, with a little of the desk round it."""
        sheet.dress()
        return sheet.page.adjusted(-2 * EM, -2 * EM, 2 * EM, 2 * EM)

    def later(self, sheet, active):
        """What has not been sung yet: too far out of focus to give the song away."""
        return self.store.get(self.later_key(sheet, active), lambda: self._later(sheet, active))

    def later_key(self, sheet, active):
        return "later", sheet.number, id(active)

    def _later(self, sheet, active):
        room = self.frame_of(sheet)
        image = _blank(round(room.width() * SOFT), round(room.height() * SOFT))
        p = _painter(image)
        rows = [row for row in sheet.rows if _place(row, active) > 0]
        p.drawImage(0, 0, print_rows(rows, room, image.width(), image.height(), SOFT, sheet, False))
        p.end()
        return _blurred(image, 8)

    def _base(self, sheet, active, done):
        room = self.frame_of(sheet)
        image = _blank(round(room.width() * SOFT), round(room.height() * SOFT), DESK)
        p = _painter(image)
        p.scale(SOFT, SOFT)
        p.translate(-room.topLeft())
        ground(p, sheet, room)
        self._passes(p, [row for row in sheet.printed if _place(row, active) < done])
        cloud(p, sheet, room)
        p.drawImage(room, print_rows([row for row in sheet.printed if _place(row, active) < done], room, image.width(),
                                     image.height(), SOFT, sheet))
        p.end()
        _blurred(image, 3)
        later = self.later(sheet, active)
        p = _painter(image)
        p.setOpacity(.62)
        p.drawImage(0, 0, later)
        p.end()
        return image

    def _passes(self, p, rows):
        """The strokes already made, for a page seen from afar."""
        p.setPen(Qt.PenStyle.NoPen)
        for row in rows:
            thin, _ = fluorescent(self.colour(row.verse))
            p.setBrush(_alpha(thin, .93))
            for stroke in row.strokes:
                p.drawPath(stroke_path(row, stroke))

    def spread(self, row):
        """The part of the page round a row that the lens has nearly in focus."""
        up, down = (1.36, 1.) if row.verse >= 0 else (.92, .36)       # a title's rows stand close, and are all in focus
        if row.verse >= 0 and row.kind.gap > 2:
            up, down = 1.04, .5        # large type fills the window by itself
        return QRectF(row.x - .95 * row.size, row.y - up * row.size, row.width + 1.9 * row.size, (up + down) * row.size)

    def _split(self, row, index, made):
        """(whole, band) of one piece of a row in device pixels: (left, top, width, height) from its corner of the page.

        The band is the height the letters and the ink need; the rest is paper that slowly leaves the focus.
        """
        area = self.spread(row)
        w = max(1, min(TILE + LAP, math.ceil(area.width() * made) - index * TILE))
        top = max(0, round((row.y - .92 * row.size - area.top()) * made))
        foot = max(top + 1, round((row.y + .36 * row.size - area.top()) * made))
        return (index * TILE, 0, w, max(foot, math.ceil(area.height() * made))), (index * TILE, top, w, foot - top)

    def region(self, row, box, made):
        corner = self.spread(row).topLeft()
        return QRectF(corner.x() + box[0] / made, corner.y() + box[1] / made, box[2] / made, box[3] / made)

    def tile_key(self, row, index, made, inked):
        return "row", id(row), index, round(made, 3), self.colour(row.verse) if inked else 0

    def tile(self, sheet, row, index, made, inked):
        """(where it lies on the page, image) of a piece of a row: bare, or the part of it the marker goes over."""
        whole, band = self._split(row, index, made)
        draw = self._inked if inked else self._tile
        return (self.region(row, band if inked else whole, made),
                self.piece(self.tile_key(row, index, made, inked), lambda: draw(sheet, row, index, made)))

    def _tile(self, sheet, row, index, made):
        """A piece of a row as the lens has it in focus: paper and print."""
        area, size = self.spread(row), row.size
        whole, part = self._split(row, index, made)
        region, band, (w, h) = self.region(row, whole, made), self.region(row, part, made), whole[2:]
        image = _blank(w, h)
        p = _painter(image)
        p.scale(made, made)
        p.translate(-region.topLeft())
        p.drawImage(self.frame_of(sheet), self.base(sheet, row))
        if sheet.kind in (NOTEBOOK, TELEGRAM):
            crisp = _blank(w, part[3])
            q = _painter(crisp)
            q.scale(made, made)
            q.translate(-band.topLeft())
            ground(q, sheet, band)
            q.resetTransform()
            _fade(q, w, part[3], .1)
            q.end()
            p.drawImage(band, crisp)
        steps = 11
        for k in range(steps):
            away = ((k + .5) / steps * area.height() + area.top() - row.y) / size
            near = 1 - smooth((max(-.85 - away, away - .3, 0.)) / .6)
            tall = area.height() / steps
            grain(p, sheet, QRectF(region.left(), area.top() + k * tall, region.width(), tall), made, near)
        p.setOpacity(UNSUNG if row.strokes else 1.)
        p.drawImage(band, print_rows([row], band, w, part[3], made))
        p.setOpacity(1.)
        p.resetTransform()
        _fade(p, w, h, .06)
        if index == 0 or region.right() > area.right() - .6 * size:
            ends = QLinearGradient((area.left() - region.left()) * made, 0, (area.right() - region.left()) * made, 0)
            soft = .5 * size / area.width()
            for place, level in ((0, 0), (soft, 255), (1 - soft, 255), (1, 0)):
                ends.setColorAt(place, QColor(0, 0, 0, level))
            p.fillRect(0, 0, w, h, ends)
        p.end()
        return image

    def _inked(self, sheet, row, index, made):
        """The same piece once the marker has gone over it. The ink takes the place of the paper's colour, and nothing
        else: fibres and print stay as they are, only darker where they are dark."""
        _, part = self._split(row, index, made)
        _, plain = self.tile(sheet, row, index, made, False)
        image = plain.copy(0, part[1], part[2], part[3])
        pixels = np.frombuffer(image.bits(), np.uint8).reshape(part[3], part[2], 4)
        density = self._density(row, self.region(row, part, made), part[2], part[3], made)
        paper = (TAPE if sheet.kind is TELEGRAM else sheet.kind.paper)[::-1]
        shown = pixels[..., 1]
        if pixels[..., 3].min() < 255:
            shown = np.minimum(255, shown * np.float32(255) / np.maximum(pixels[..., 3], 1)).astype(np.uint8)
        whole = _whole_print(paper[1], sheet.kind.ink[1])[shown]
        cover = np.minimum(density, 1) * np.float32(.97)
        twice = cover * np.clip(density * 1.7 - 1.75, 0, 1)
        whole = 1 - (1 - whole) * cover
        thin, wet = (colour.getRgb()[2::-1] for colour in fluorescent(self.colour(row.verse)))
        for c in range(3):
            one, two = np.float32(thin[c] / paper[c] - 1), np.float32((wet[c] - thin[c]) / paper[c])
            pixels[..., c] = np.minimum(pixels[..., c] * (1 + cover * one + twice * two) * whole, pixels[..., 3])
        return image

    def _density(self, row, region, w, h, made):
        """The highlighter's ink on this piece of paper: pooled at its edges, streaked along its way, twice where passes
        meet. 0 is none, 1 covers the paper, more is ink over ink."""
        mask = _mask(w, h)
        p = _painter(mask)
        p.scale(made, made)
        p.translate(-region.topLeft())
        for stroke in row.strokes:
            if stroke.hi + row.size * .2 < region.left() or stroke.lo - row.size * .2 > region.right():
                continue
            shape = stroke_path(row, stroke)
            p.fillPath(shape, QColor(0, 0, 0, 122))
            p.save()
            p.setClipPath(shape)
            for wide, level in ((.15, 9), (.085, 14), (.035, 16)):
                p.strokePath(shape, QPen(QColor(0, 0, 0, level), wide * row.size))
            p.restore()
        p.end()
        if row.size * made < FINE:
            return _levels(mask) * np.float32(1 / 127.5)
        unit = 90 / row.size
        across = ((np.arange(w) / made + region.left()) * unit * .7).astype(np.int64) % 512
        down = ((np.arange(h) / made + region.top() - row.y) * unit).astype(np.int64) % 512
        return _levels(mask) * (1 + .1 * _streaks()[np.ix_(down, across)]) * np.float32(1 / 127.5)

    def strip_key(self, shot, view, made, index):
        return ("page", shot.sheet, id(shot.row), index, round(made, 3), round(view.width()), self.pair[0].rgb(),
                self.pair[1].rgb())

    def strip(self, sheet, shot, view, made, index):
        """(place, image) of one band of the page as it is seen in a break, with every stroke made so far."""
        w, tall = math.ceil(view.width() * made), math.ceil(view.height() * made)
        top, foot = tall * index // BANDS, tall * (index + 1) // BANDS
        place = QRectF(view.left(), view.top() + top / made, w / made, (foot - top) / made)
        return place, self.piece(self.strip_key(shot, view, made, index),
                                 lambda: self._strip(sheet, shot.row, view, place, w, foot - top, made))

    def _strip(self, sheet, last, view, region, w, h, made):
        image = _blank(w, h)
        p = _painter(image)
        p.scale(made, made)
        p.translate(-region.topLeft())
        ground(p, sheet, region)
        near = region.adjusted(0, -2 * EM, 0, 2 * EM)
        rows = [row for row in sheet.printed if _place(row, last) <= 0 and near.top() < row.y < near.bottom()]
        self._passes(p, rows)
        cloud(p, sheet, region)
        grain(p, sheet, region, made)
        p.setOpacity(.62)
        p.drawImage(self.frame_of(sheet), self.later(sheet, last))
        p.setOpacity(1.)
        p.drawImage(region, print_rows(rows, region, w, h, made, sheet))
        # Only the middle is in focus.
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        focus = QLinearGradient(0, view.top(), 0, view.bottom())
        for spot, level in ((0, 0), (.24, 255), (.7, 255), (1, 0)):
            focus.setColorAt(spot, QColor(0, 0, 0, level))
        p.fillRect(region, focus)
        p.end()
        return image

    def veil_key(self, f, sheet, wide):
        return "veil", sheet.lamp, wide, sheet.kind.cool, f.w, f.h, f.dpr

    def veil(self, f, sheet, wide):
        """The dark round this sheet's lamp: wider than the canvas, so that the light can follow the words."""
        across, down = f.w * f.dpr, f.h * f.dpr
        w, h = round(across * (1 + 2 * POOL)) + 8, round(down) + 8
        key = self.veil_key(f, sheet, wide)
        image = self.veils.pop(key, None) or _shadow(LAMPS[sheet.lamp], wide, sheet.kind.cool, w, h, across, down)
        self.veils[key] = image                   # the one used last is the last to go
        while len(self.veils) > 7:
            del self.veils[next(iter(self.veils))]
        return image


def _shadow(lamp, wide, cool, w, h, across, down):
    """The dark round a lamp's light for a canvas of across by down, a byte to a pixel: one leaning pool that dies away
    slowly, without an edge anywhere."""
    left, right, up, foot, lean = lamp
    x = ((np.arange(0, w + 16, 8, dtype=np.float32) - w / 2) / across)[None]
    y = ((np.arange(0, h + 16, 8, dtype=np.float32) - h * LEVEL) / down)[:, None]
    slope, shape = math.tan(math.radians(lean)), min(1.8, across / down)
    along, beside = x + y * slope / shape, y - x * slope * shape
    far = np.where(along < 0, along / left, along / right) ** 2 + np.where(beside < 0, beside / up, beside / foot) ** 2
    light = np.exp(-(far / (WIDER if wide else 1.)) ** 1.4)
    levels = np.ascontiguousarray(np.clip(255 * (1 - light) - 1.5, 0, 246).astype(np.uint8))
    small = QImage(levels.data, levels.shape[1], levels.shape[0], levels.shape[1], QImage.Format.Format_Grayscale8)
    full = small.scaled(levels.shape[1] * 8, levels.shape[0] * 8, Qt.AspectRatioMode.IgnoreAspectRatio,
                        Qt.TransformationMode.SmoothTransformation).copy(0, 0, w, h)
    dark = _levels(full) + np.tile(_scatter(), (h // 256 + 1, w // 256 + 1))[:h, :w]
    image = QImage(dark.data, w, h, w, QImage.Format.Format_Indexed8).copy()
    tint = (14, 20, 34) if cool else (44, 20, 5)
    shades = [QColor(*(round(c * (1 - level / 255) ** .8) for c in tint), level) for level in range(256)]
    image.setColorTable([shade.rgba() for shade in shades])
    return image


@lru_cache(maxsize=1)
def _scatter():
    """A little noise, so that slow shadows have no steps in them."""
    return np.clip(np.round(_grain(256, (1., .4, .4), seed=3) + 2), 0, 5).astype(np.uint8)


def _fade(p, w, h, share):
    """Let what is painted end softly at the top and the bottom."""
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
    level = QLinearGradient(0, 0, 0, h)
    for place, value in ((0, 0), (share, 255), (1 - share, 255), (1, 0)):
        level.setColorAt(place, QColor(0, 0, 0, value))
    p.fillRect(0, 0, w, h, level)


def _place(row, active):
    """Where a row is in the song beside the one being sung: before it, that one, or after."""
    if row is active or (row.verse == -2 and active.verse == -2):
        return 0
    here, there = (row.verse, row.number), (active.verse, active.number)
    return -1 if here < there else 1


def ground(p, sheet, region):
    """Bare paper with what is printed on it before the words: rules, lines, strips."""
    kind, page = sheet.kind, sheet.page
    paper = QColor(*kind.paper)
    p.fillRect(region, DESK)
    p.fillRect(page.intersected(region), paper)
    here = page.intersected(region)
    if kind is BOOK:
        gutter = QLinearGradient(page.left(), 0, page.left() + 5 * EM, 0)
        for place, level in ((0, .8), (.12, .5), (.4, .14), (1, 0.)):
            gutter.setColorAt(place, QColor(30, 16, 6, round(level * 255)))
        p.fillRect(here, gutter)
    elif kind is LETTER:
        for k in range(3):
            y = page.top() + page.height() * (k + .72) / 3
            if region.top() - EM < y < region.bottom() + EM:
                fold_line = QLinearGradient(0, y - EM, 0, y + EM)
                for place, colour in ((0, (255, 255, 255, 0)), (.47, (255, 255, 255, 46)), (.5, (40, 28, 20, 90)),
                                      (.56, (40, 28, 20, 30)), (1, (40, 28, 20, 0))):
                    fold_line.setColorAt(place, QColor(*colour))
                p.fillRect(QRectF(here.left(), y - EM, here.width(), 2 * EM), fold_line)
    elif kind is NOTEBOOK:
        pitch = kind.pitch * EM
        blue = QColor(62, 96, 150, 120)
        first = math.floor((region.top() - .2 * EM) / pitch)
        for k in range(first, math.ceil(region.bottom() / pitch) + 1):
            p.fillRect(QRectF(here.left(), k * pitch + .2 * EM, here.width(), .035 * EM), blue)
        p.fillRect(QRectF(-.9 * EM, here.top(), .045 * EM, here.height()), QColor(176, 52, 58, 150))
    elif kind is TELEGRAM:
        line = QColor(92, 60, 28, 120)
        for inset, thick in ((1.1, .09), (1.32, .03)):
            box = page.adjusted(inset * EM, inset * EM, -inset * EM, -inset * EM)
            p.setPen(QPen(line, thick * EM))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(box)
        p.setPen(Qt.PenStyle.NoPen)
        for row in sheet.rows:
            tape = QRectF(row.x - .5 * EM, row.y - .98 * EM, row.width + EM, 1.4 * EM)
            if not tape.adjusted(-EM, -EM, EM, EM).intersects(region):
                continue
            tilt = (chance(row.y) - .5) * .05 * EM
            for grow, level in ((.12, 26), (.07, 34), (.03, 50)):
                p.setBrush(QColor(46, 26, 8, level))
                more = grow * EM
                under = tape.translated(.04 * EM, .06 * EM).adjusted(-more, -more, more, more)
                p.drawPolygon(_tape(under, tilt))
            p.setBrush(QColor(*TAPE))
            p.drawPolygon(_tape(tape, tilt))
    p.setPen(Qt.PenStyle.NoPen)
    for box, level in sheet.rules:
        if box.intersects(region):
            p.fillRect(box, _alpha(QColor(*kind.ink), level))


def _tape(box, tilt):
    return [box.topLeft() + QPointF(0, tilt), box.topRight() + QPointF(0, -tilt),
            box.bottomRight() + QPointF(-tilt, -tilt), box.bottomLeft() + QPointF(tilt, tilt)]


def cloud(p, sheet, region):
    """The slow unevenness of the paper's tone."""
    brush = QBrush(_mottle())
    brush.setTransform(QTransform.fromScale(EM / 16, EM / 16))
    p.fillRect(sheet.page.intersected(region), brush)


def grain(p, sheet, region, made, near=1.):
    """The paper's fibres; near is how much of them the lens can see."""
    if near < .02 or made * EM < FINE:
        return
    brush, unit = QBrush(_tooth()), max(.27, .8 / made)
    side = -1 if LAMPS[sheet.lamp][1] > .7 else 1         # the fibres are lit from the lamp's side
    brush.setTransform(QTransform.fromScale(unit * side, unit))
    close = min(1., max(0., made * EM / 150 - .5))
    p.setOpacity(min(1., (.6 + .4 * close) * sheet.kind.tooth * near))
    p.fillRect(sheet.page.intersected(region), brush)
    p.setOpacity(1.)


def running(p, sheet, region):
    """The page's other columns."""
    for face, text, x, y, size, spacing in sheet.fill:
        if region.top() - size < y < region.bottom() + size:
            spaced = QFont(face)
            spaced.setWordSpacing(spacing)
            p.setFont(spaced)
            p.drawText(QPointF(x, y), text)


def print_rows(rows, region, w, h, made, sheet=None, beside=True):
    """Rows of type as ink that has crept a little into the paper."""
    mask = _mask(w, h)
    p = _painter(mask)
    p.scale(made, made)
    p.translate(-region.topLeft())
    p.setPen(QColor(0, 0, 0))
    for row in rows:
        row.draw(p)
    if sheet is not None and beside:
        running(p, sheet, region)
    p.end()
    kind = rows[0].kind if rows else sheet.kind
    levels = _levels(mask)
    em = made * (rows[0].size if rows else EM)
    if em >= FINE:
        edge, body = _rough()
        ratio, spread = max(1., em / 95), kind.spread
        across = ((np.arange(w) + region.left() * made) / ratio).astype(np.int64) % 512
        down = ((np.arange(h) + region.top() * made) / ratio).astype(np.int64) % 512
        spots = np.ix_(down, across)
        ink = _near(levels.astype(np.float32) / 255, round(em * .009 * spread))
        torn = edge[spots] * .3 * spread * min(1., em / 90) * np.minimum(1, ink * 5)
        ink = np.clip((ink + torn - .46) * 3.4 + .5, 0, 1) * (.95 - .09 * spread * np.clip(body[spots] + .25, 0, 1))
        levels = (ink * 255).astype(np.uint8)
    return _dyed(levels, _print_table(kind.ink))


class _Picture:
    """One frame."""

    def __init__(self, stage, f, t):
        self.stage, self.f, self.t, self.lens = stage, f, t, stage.lens
        self.k = self.lens.shot(t)
        self.shot = stage.shots[self.k]
        self.sheet = stage.sheets[self.shot.sheet]
        x, y, zoom = self.lens.pose(self.k, t)
        self.scale = math.exp(zoom)
        self.travel = self._speed()
        self.flash = 0.
        if not f.reduced:
            self.scale *= breath(f.seconds) ** self._opened(max(.1, self.shot.glide))
            # A hand holds the camera.
            x += (self._cut_whip() + f.w * .006 * sway(f.seconds * 1.4 + 3)) / self.scale
            y += f.h * .008 * sway(f.seconds * 1.2 + 11) / self.scale
        self.smeared = smear(*self.travel, f.w)
        if self.shot.glide:
            # A camera sets off, and so does its smear: it must not be there from one frame to the next. And on a way
            # that is over at once it would only be a flicker.
            eased = smooth((t - self.shot.turn) / SET_OFF) * smooth((self.shot.glide - .3) / .25)
            self.smeared = tuple(way * eased for way in self.smeared)
        # How far the light and the pen have gone over from the last row to this one.
        self.over = smooth((t - self.shot.turn) / PULL) if self.k and self.shot.glide and not f.reduced else 1.
        if math.hypot(*self.smeared) * f.dpr < 6:
            self.smeared = 0., 0.              # too short to see, and dearer than a sharp picture
        speed = self.travel[0] / max(1., f.w) if not f.cut else 0.
        stage.lean(f, self.shot.number + 1, self.shot.wide, -abs(speed))
        self.x, self.y = x, y
        self.view = self.view_of(self.scale)

    def view_of(self, scale):
        f = self.f
        return (QTransform().translate(f.w / 2, f.h / 2).rotate(self.stage.camera.roll)
                .shear(0. if f.reduced else self.sheet.skew, 0.).scale(scale, scale).translate(-self.x, -self.y))

    def _speed(self):
        """The picture's speed over the page, in pixels a second."""
        if self.f.reduced or self.f.cut or not self.shot.glide or self.t > self.shot.turn + self.shot.glide:
            return 0., 0.               # following the words stays sharp
        if not self.lens.far(self.k):
            return 0., 0.
        after, before = self.lens.pose(self.k, self.t + .008), self.lens.pose(self.k, self.t - .004)
        return tuple((a - b) / .012 * self.scale for a, b in zip(after[:2], before[:2]))

    def _cut_whip(self):
        """What a cut does to its first frames: a flash of the lamp and a smear, and some are thrown, the old page swept
        off and the new one swept in. Returns how far aside that puts the picture, in pixels."""
        f, shots, k = self.f, self.stage.shots, self.k
        since = self.t - self.shot.turn
        if k and not self.shot.glide and since < .06 and not f.cut:
            self.flash = 1 - since / .06
            if since < .025 and not self.shot.whip:
                self.travel = f.w * (1.2 if chance(k) > .5 else -1.2), 0.
        for shot, since, length in ((self.shot, self.t - self.shot.turn, .085),
                                    (shots[k + 1] if k + 1 < len(shots) else None,
                                     self.t - shots[k + 1].turn if k + 1 < len(shots) else 0., .05)):
            if shot is not None and shot.whip and abs(since) < length and not f.cut:
                gone = 1 - abs(since) / length
                way = 1 if chance(shot.number + 5) > .4 else -1
                self.travel = (way * f.w * (1.5 + 2.5 * gone), 0.)
                return way * f.w * .3 * gone * gone * (1 if since < 0 else -1)
        return 0.

    def paint(self, p):
        f, stage = self.f, self.stage
        travel = self.smeared
        if travel != (0., 0.):
            lean = abs(math.sin(math.radians(stage.camera.roll)))
            def through(ink, share, margin):
                ink.setTransform(self.view, True)
                ink.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                self._soft(ink)
                self._sharp(ink)
            p.fillRect(QRectF(0, 0, f.w, f.h), DESK)
            # A smear that has only begun does not take the letters away at once; under them it need not be as fine.
            still = 1 - smooth(math.hypot(*travel) / (FAINT * f.w))
            shutter(p, f.w, f.h, f.dpr * (1 - .4 * still), travel, through,
                    (math.ceil(f.h / 2 * lean), math.ceil(f.w / 2 * lean)))
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            if still > .02:
                self._over(p, still)
        else:
            small = QImage(max(1, math.ceil(f.w / BROAD)), max(1, math.ceil(f.h / BROAD)), QImage.Format.Format_RGB32)
            small.fill(DESK)
            ink = QPainter(small)
            ink.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            ink.scale(1 / BROAD, 1 / BROAD)
            ink.setTransform(self.view, True)
            self._soft(ink)
            ink.end()
            p.drawImage(QRectF(0, 0, small.width() * BROAD, small.height() * BROAD), small)
            p.save()
            p.setTransform(self.view, True)
            self._sharp(p)
            p.restore()
        self._light(p)
        seen = self.view.inverted()[0].mapRect(QRectF(0, 0, f.w, f.h))
        for row in self.sheet.rows:
            box = QRectF(row.x, row.y - RISE * row.size, row.width, (RISE + FALL) * row.size)
            if box.intersects(seen):
                stage.hit(box, stage.script.verses[row.verse].line, self.view)
        if travel == (0., 0.):
            self._prepare()

    def _over(self, p, strength):
        """The rows as they are without a smear, all in one go, so that nothing shows through between their pieces."""
        f, box = self.f, QRectF()
        for row in [self.stage.shots[k].row for k, _ in self._leaving()] + [self.shot.row]:
            box = box.united(self.view.mapRect(self.stage.spread(row)))
        if self.shot.wide or self.shot.row.verse == -2:
            box = QRectF(0, 0, f.w, f.h)
        box = QRectF(box.intersected(QRectF(0, 0, f.w, f.h)).toAlignedRect())
        if box.isEmpty():
            return
        layer = _blank(math.ceil(box.width() * f.dpr), math.ceil(box.height() * f.dpr))
        layer.setDevicePixelRatio(f.dpr)
        ink = _painter(layer)
        ink.translate(-box.topLeft())
        ink.setTransform(self.view, True)
        self._sharp(ink)
        ink.end()
        p.setOpacity(strength)
        p.drawImage(box.topLeft(), layer)
        p.setOpacity(1.)

    def _soft(self, p):
        """The page out of focus, in its own units."""
        image, room = self.stage.base(self.sheet, self.shot.row, self.shot.wide), self.stage.frame_of(self.sheet)
        p.drawImage(room, image)

    def _sharp(self, p):
        """The row in focus, and those the focus is leaving; from afar, most of the page."""
        shot, before = self.shot, self.stage.shots[self.k - 1] if self.k else None
        since = self.t - shot.turn
        if shot.wide:
            back = smooth((since / shot.glide - .16) / .4) if shot.glide and not self.f.reduced else 1.
            if back < 1 and before:
                for row in self.sheet.titles if shot.row.verse == -2 else [shot.row]:
                    self._row(p, row, 1., self.k - 1, True)
            if back > 0:
                self._page(p, back, self.k)
            return
        leaving = self._leaving()
        for k, gone in leaving:
            old = self.stage.shots[k]
            # It goes out of focus like anything a lens leaves: slowly at first, and it is still there to the last.
            much, shown = gone * gone * (1.6 - .6 * gone), 1 - smooth((gone - .7) / .3)
            if old.wide:
                self._defocused(p, self.afar(k)[0], LOST * EM * much, LOST * EM, shown, lambda ink: self._page(ink, 1., k))
                continue
            for row in self.sheet.titles if old.row.verse == -2 else [old.row]:
                self._defocused(p, self.stage.spread(row), LOST * row.size * much, LOST * row.size, shown,
                                lambda ink: self._row(ink, row, 1., k, True))
        lost = 0.                  # how far from being found the row is; with no time for that it is there at once
        if shot.glide and not self.f.reduced:
            lead = shot.begin - shot.turn if math.isfinite(shot.begin) else PULL
            lost = UNFOUND * min(1., lead / .1) * (1 - smooth(since / max(.05, min(PULL, lead * .85))))
        for row in self.sheet.titles if shot.row.verse == -2 else [shot.row]:
            area = self.stage.spread(row)
            parts = [(area, 1.)]
            if leaving:
                # The paper over these letters has the row above on it, out of focus: it waits until that row is.
                above = max((each.y for each in self.sheet.printed if each.y < row.y - .1 * row.size), default=-math.inf)
                edge = row.y - min(.92, max(.76, (row.y - above) / row.size - .4)) * row.size
                parts = [(QRectF(area.left(), edge, area.width(), area.bottom() - edge), 1.),
                         (QRectF(area.left(), area.top(), area.width(), edge - area.top()),
                          smooth((leaving[-1][1] - .7) / .3))]
            for part, shown in parts:
                def paint(ink):
                    ink.save()
                    if leaving:
                        ink.setClipRect(part, Qt.ClipOperation.IntersectClip)
                    self._row(ink, row, shown if ink is p else 1., self.k)
                    ink.restore()
                self._defocused(p, part, lost * row.size, UNFOUND * row.size, shown, paint)

    def _leaving(self):
        """The shots the lens is still losing, the longest gone first, with how far it has lost them: 0 to 1."""
        shots, k, result, rows = self.stage.shots, self.k, [], [id(self.shot.row)]
        while k and shots[k].glide and shots[k - 1].sheet == self.shot.sheet and not self.f.reduced:
            gone = (self.t - shots[k].turn) / LET_GO
            k -= 1
            if gone >= 1:
                break
            if shots[k].wide or id(shots[k].row) not in rows:
                rows.append(id(shots[k].row))
                result.append((k, max(0., gone)))
        return result[::-1]

    def _defocused(self, p, area, soft, most, shown, paint):
        """A part of the page, out of focus by this much in page units. paint(painter) draws it sharp, in page units.
        `most` is how soft it gets on this way: long before that nothing of the sharp letters is left."""
        whole = p.worldTransform()
        scale = math.sqrt(abs(whole.determinant()))
        if soft * scale < .35 or shown <= 0:
            if shown > 0:
                paint(p)
            return
        reach = max(soft, min(NEAR_SOFT / scale, .5 * most))
        share = 1.6 / reach                       # so few pixels to a page unit that a small blur is as much as that
        if soft < reach:
            paint(p)
        pad = 5 / share
        seen = whole.inverted()[0].mapRect(QRectF(p.viewport())).adjusted(-pad, -pad, pad, pad)
        box = area.adjusted(-pad, -pad, pad, pad).intersected(seen)
        if box.isEmpty():
            return
        halves = max(0, math.floor(math.log2(max(1., scale / share))) - 1)      # letters are made small by halves
        w, h = max(1, math.ceil(box.width() * share)), max(1, math.ceil(box.height() * share))
        layer = _blank(w << halves, h << halves)
        ink = QPainter(layer)
        ink.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        ink.scale(share * 2 ** halves, share * 2 ** halves)
        ink.translate(-box.topLeft())
        paint(ink)
        ink.end()
        for k in range(halves):
            small = _blank(layer.width() // 2, layer.height() // 2)
            ink = QPainter(small)
            ink.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            ink.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            ink.drawImage(QRectF(0, 0, small.width(), small.height()), layer)
            ink.end()
            layer = small
        _blurred(layer, 3)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        p.setOpacity(shown * min(1., soft / reach))
        p.drawImage(QRectF(box.x(), box.y(), w / share, h / share), layer)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(1.)

    def _page(self, p, opacity, k):
        """The page as it is seen in a break. Once the camera has left it, only as much of it as is still kept."""
        shot, (view, made) = self.stage.shots[k], self.afar(k)
        p.setOpacity(opacity)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        for index in range(BANDS):
            if k == self.k or self.stage.strip_key(shot, view, made, index) in self.stage.store:
                p.drawImage(*self.stage.strip(self.sheet, shot, view, made, index))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(1.)

    def afar(self, k):
        """What of the page is seen in a break: (the part of the page, its size in device pixels to a page unit)."""
        scale, _, aims, _, y = self.lens.framing(k)
        w, h = self.f.w / scale * 1.14, self.f.h / scale
        return QRectF(aims[0] - w / 2, y - h * .38, w, h * .78), scale * self.f.dpr

    def made(self, k):
        """The size a shot's row is drawn at: as close as the camera will come."""
        shot = self.stage.shots[k]
        return min(self.lens.framing(k)[0] * 1.04 * self.f.dpr, CRISP / shot.row.size)

    def reach(self, row):
        """How far the ink has come along a steady row; None before it starts."""
        position, way, nib = self.f.position, row.strokes[0].way if row.strokes else 1, None
        for k, stroke in enumerate(row.strokes):
            now = stroke.nib(position, self.f.reduced)
            if now is None:
                break
            nib = now
            if k + 1 < len(row.strokes):
                start = row.strokes[k + 1].lo if way > 0 else row.strokes[k + 1].hi
                if row.strokes[k + 1].begins[0] > position:
                    nib = min(nib, start) if way > 0 else max(nib, start)
        return nib

    def _row(self, p, row, opacity, k, leaving=False):
        """A row in focus with the ink on it so far. One the camera is leaving gets no new pieces, but for the ink that
        still comes."""
        stage, made = self.stage, self.made(k)
        area = stage.spread(row)
        seen = self.view.inverted()[0].mapRect(QRectF(0, 0, self.f.w, self.f.h)).adjusted(-EM, 0, EM, 0)
        first = max(0, math.floor((seen.left() - area.left()) * made / TILE))
        last = min(math.ceil(area.width() * made / TILE) - 1, math.floor((seen.right() - area.left()) * made / TILE))
        if last < first or not area.intersects(seen):
            return
        p.setOpacity(opacity)
        spans, tip = [], None              # what is marked, in page units, and the edge of the wet ink
        if row.strokes and getattr(row, "steady", False):
            nib = self.reach(row)
            if nib is not None:
                way = row.strokes[0].way
                last_ink = row.strokes[-1]
                if self.f.position >= last_ink.finish or self.f.reduced and nib in (last_ink.hi, last_ink.lo):
                    spans = [(area.left(), area.right())]
                else:
                    back = nib - way * .5 * row.size
                    spans = [(area.left(), back) if way > 0 else (back, area.right())]
                    tip = (nib, way)
        elif row.strokes:
            spans = [(stroke.lo - .1 * row.size, stroke.hi + .1 * row.size) for stroke in row.strokes
                     if stroke.begins[0] <= self.f.position]
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        def reached(index, a, b):
            return a < area.left() + ((index + 1) * TILE + LAP) / made and b > area.left() + index * TILE / made
        pieces = [index for index in range(first, last + 1) if not leaving
                  or stage.tile_key(row, index, made, False) in stage.store
                  and (tip or not any(reached(index, a, b) for a, b in spans)
                       or stage.tile_key(row, index, made, True) in stage.store)]
        for index in pieces:
            left, right = (area.left() + (index * TILE + x) / made for x in (0, TILE + LAP))
            if row.kind.gap > 2 and any(a <= left and b >= right for a, b in spans):
                continue               # large type: the ink covers all there is to see of the paper
            self._part(p, *stage.tile(self.sheet, row, index, made, False), made)
        for index in pieces:
            for a, b in spans:
                if reached(index, a, b):
                    self._part(p, *stage.tile(self.sheet, row, index, made, True), made, a, b)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if tip:
            self._tip(p, row, area, made, pieces, *tip)
        p.setOpacity(1.)

    def _part(self, p, place, image, made, a=-math.inf, b=math.inf):
        """What lies between a and b of a piece of a row."""
        first = max(0, math.floor((a - place.left()) * made)) if a > place.left() else 0
        last = min(image.width(), math.ceil((b - place.left()) * made)) if b < place.right() else image.width()
        if last > first:
            spot = QRectF(place.left() + first / made, place.top(), (last - first) / made, image.height() / made)
            p.drawImage(spot, image, QRectF(first, 0, last - first, image.height()))

    def _tip(self, p, row, area, made, pieces, nib, way):
        """The end of the stroke, cut to the shape of the pen."""
        size, thick, middle = row.size, row.thick * .5 + row.size * .03, row.middle
        back, lean, round_ = nib - way * .52 * size, way * .06 * size, way * .14 * size
        top, foot = middle - thick, middle + thick
        shape = QPainterPath(QPointF(back, top))
        shape.lineTo(nib + lean - round_, top)
        shape.quadTo(nib + lean, top, nib + lean * .8, top + abs(round_))
        shape.lineTo(nib - lean * .8, foot - abs(round_))
        shape.quadTo(nib - lean, foot, nib - lean - round_, foot)
        shape.lineTo(back, foot)
        shape.closeSubpath()
        p.save()
        p.setClipPath(shape, Qt.ClipOperation.IntersectClip)
        lo, hi = min(back, nib + lean), max(back, nib + abs(lean))
        for index in pieces:
            left = area.left() + index * TILE / made
            if left < hi and left + (TILE + LAP) / made > lo:
                self._part(p, *self.stage.tile(self.sheet, row, index, made, True), made, lo, hi)
        p.restore()

    def _light(self, p):
        """The lamp: it stays with the word being sung, and lies darker on what is still to come."""
        f, over = self.f, self.over
        if over < 1:
            self._ahead(p, self.k - 1, 1 - over)
        self._ahead(p, self.k, over)
        self._pens(p)
        open_ = self._opened(OPENING)
        veil = self.stage.veil(f, self.sheet, open_ == 1)
        lit = self._lit(self.k) if over == 1 else self._lit(self.k) * over + self._lit(self.k - 1) * (1 - over)
        aside = max(-POOL, min(POOL, lit / f.w - .5)) * f.w
        tick = math.floor(f.seconds * 24)              # the film's grain moves
        jitter = (0, 0) if f.reduced else (int(chance(tick) * 5), int(chance(tick + .5) * 5))
        p.save()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, 0 < open_ < 1)
        x = round((aside - POOL * f.w) * f.dpr) - jitter[0]
        p.scale(1 / f.dpr, 1 / f.dpr)
        if 0 < open_ < 1:              # on its way, the light is the narrow pool made larger
            middle, wider = QPointF(x + veil.width() / 2, veil.height() * LEVEL), 1 + (math.sqrt(WIDER) - 1) * open_
            p.translate(middle)
            p.scale(wider, wider)
            p.translate(-middle)
        p.setOpacity(1 - .5 * self.flash)
        p.drawImage(QPointF(x, -jitter[1]), veil)
        p.restore()
        # The lens itself is darker at its sides, which leaves the halo's light its place.
        rim = f.w * .07
        for edge, way in ((0., 1), (f.w, -1)):
            shade = QLinearGradient(edge, 0, edge + way * rim, 0)
            for place, level in ((0, 215), (.3, 130), (.65, 40), (1, 0)):
                shade.setColorAt(place, QColor(5, 3, 2, level))
            p.fillRect(QRectF(min(edge, edge + way * rim), 0, rim, f.h), shade)

    def _opened(self, seconds):
        """How far the picture has opened for a break, if that takes so long: 0 round a row, 1 over most of the page."""
        shot, before = self.shot, self.stage.shots[self.k - 1] if self.k else None
        if self.f.reduced or not shot.glide or before is None or before.wide == shot.wide:
            return float(shot.wide)
        way = smooth((self.t - shot.turn) / seconds)
        return way if shot.wide else 1 - way

    def _lit(self, k):
        """The middle of what the lamp has to light: the row, from its first word in sight to the one being sung."""
        shot, w = self.stage.shots[k], self.f.w
        row = shot.row
        if shot.wide or row.verse < 0:
            return w / 2
        first = row.x if row.way > 0 else row.x + row.width
        ends = [self.view.map(QPointF(x, row.middle)).x() for x in (first, self.lens.ahead(k, self.t))]
        return sum(min(.9 * w, max(.1 * w, x)) for x in ends) / 2

    def _ahead(self, p, k, strength):
        """The shadow over the words that are not sung yet."""
        f, shot = self.f, self.stage.shots[k]
        row = shot.row
        if shot.wide or row.verse < 0:
            return
        edge = self.lens.ahead(k, self.t)
        way = row.way
        start, stop = (self.view.map(QPointF(edge + way * reach * EM, row.middle)) for reach in (.1, 7.))
        if start.x() > f.w and way > 0 or start.x() < 0 and way < 0:
            return
        shade = QLinearGradient(start, stop)
        shade.setColorAt(0, QColor(14, 7, 3, 0))
        for place, level in ((.12, 8), (.3, 32), (.6, 76), (1, 104)):
            shade.setColorAt(place, QColor(14, 7, 3, round(level * strength)))
        half = f.h * .08
        p.fillRect(QRectF(QPointF(max(0., start.x() - half), 0), QPointF(f.w, f.h)) if way > 0
                   else QRectF(QPointF(0, 0), QPointF(min(f.w, start.x() + half), f.h)), shade)

    def _nib(self, k):
        """(where the pen of a shot is on the page, how far it is lifted: 0 to 1, its row) or None if it has none."""
        f, shot = self.f, self.stage.shots[k]
        row = shot.row
        if f.reduced or shot.wide or not row.strokes or not row.steady:
            return None
        position, best = f.position, None
        rows = [each for each in self.sheet.titles if each.strokes] if row.verse == -2 else [row]
        strokes = [(each, stroke) for each in rows for stroke in each.strokes]
        for each, stroke in strokes:
            nib = stroke.nib(position)
            under_way = nib is not None
            if not under_way:
                begin = stroke.begins[0]
                lift = smooth((begin - position - .02) / .34) if math.isfinite(begin) else 1.
                nib = stroke.lo if stroke.way > 0 else stroke.hi
            elif math.isfinite(stroke.finish):
                lift = smooth((position - stroke.finish - .06) / .55)
            else:
                lift = 1.
            if best is None or lift < best[1] or (under_way and lift == best[1]):      # it is with the last it began
                best = (QPointF(nib, each.middle), lift, each)
        return best

    def _pens(self, p):
        """The pen, and for a moment the last one with it: that leaves as this one comes. On the next row of the same
        line it is the same pen, and goes there."""
        shot, since = self.shot, self.t - self.shot.turn
        now, last = self._nib(self.k), self._nib(self.k - 1) if self.k and shot.glide else None
        if shot.glide and self.k and math.isfinite(shot.begin):
            gone = 1. if shot.wide else smooth(since / max(.1, shot.begin - shot.turn))
            if now and last and last[2].verse == now[2].verse and last[2].way == now[2].way:
                if gone < 1:
                    now = (last[0] + (now[0] - last[0]) * gone, last[1] + (now[1] - last[1]) * gone
                           + .05 * math.sin(math.pi * gone), now[2])
                last = None
            elif now:
                now = now[0], max(now[1], 1 - gone), now[2]
            if last:
                last = last[0], max(last[1], smooth(since / .3)), last[2]
        # In a whip there is nothing to see of it.
        strength = 1 - smooth(math.hypot(*self.smeared) / (.03 * self.f.w))
        for nib in (last, now):
            if nib and nib[1] < .995 and strength > .01:
                p.setOpacity(strength)
                self._pen(p, *nib)
                p.setOpacity(1.)

    def _pen(self, p, place, lift, row):
        """The pen itself, too close to the lens to be sharp."""
        image, tip, parts = _pen_picture(self.stage.colour(row.verse), row.way)
        # As large as the type, but never larger than one pen can be, nor so short that its end would be seen.
        em = max(min(row.size * self.scale, PEN_MOST * self.f.h), (self.f.h - self.view.map(place).y()) / 14.5)
        unit = em / PEN_EM            # canvas pixels to a pixel of the picture
        # The tip shows at the foot of the stroke and a little behind its end, clear of the letters it is marking.
        spot = self.view.map(place + QPointF(-row.way * .16, .5) * row.size) + QPointF(0, .06 * em)
        # It leaves the picture the way it came: down, and a little aside.
        spot += QPointF(row.way * .3, 1.) * (lift ** 1.4 * (self.f.h - spot.y() + 1.8 * row.size * self.scale))
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        left, up, share = spot.x() - tip.x() * unit, spot.y() - tip.y() * unit, self.f.dpr
        for part in parts:
            # Whole device pixels, or a line would show between two bands.
            top, foot = (round((up + y * unit) * share) / share for y in (part.top(), part.bottom()))
            place = QRectF(left + part.x() * unit, top, part.width() * unit, foot - top)
            if foot > top and top < self.f.h and place.left() < self.f.w and place.right() > 0:
                p.drawImage(place, image, QRectF(part.x(), (top - up) / unit, part.width(), (foot - top) / unit))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

    def _prepare(self):
        """Draw one piece that will be needed soon, so that no cut has to wait for it."""
        stage = self.stage
        if self.f.cut:
            return                         # the first picture is late enough
        for colour in stage.pair:
            if colour.rgb() not in stage.pens:
                stage.pens.add(colour.rgb())
                _pen_picture(colour.rgb(), 1)
                return
        ready = self.k, stage.pair[0].rgb(), stage.pair[1].rgb(), stage.store.pixels
        if ready == stage.ready:
            return
        room = stage.store.budget * .97 - sum(stage.live.values())
        for key, size, make in self._coming():
            if key in stage.live:
                continue
            room -= size
            if room < 0:
                break
            if key in stage.store:
                stage.store.items.move_to_end(key)
            elif key not in stage.veils:
                make()
                return
        stage.ready = ready

    def _coming(self):
        """(key, pixels, make) of everything the next few shots are made of, the nearest first."""
        stage, shots = self.stage, self.stage.shots
        for k in range(self.k, min(len(shots), self.k + 5)):
            shot = shots[k]
            sheet = stage.sheets[shot.sheet]
            if not sheet.dressed:
                yield None, 0, sheet.dress
            room = stage.frame_of(sheet)
            if stage.veil_key(self.f, sheet, shot.wide) not in stage.veils:
                yield (stage.veil_key(self.f, sheet, shot.wide), 0, lambda: stage.veil(self.f, sheet, shot.wide))
            yield (stage.later_key(sheet, shot.row), room.width() * room.height() * SOFT ** 2,
                   lambda: stage.later(sheet, shot.row))
            yield (stage.base_key(sheet, shot.row, shot.wide), room.width() * room.height() * SOFT ** 2,
                   lambda: stage.base(sheet, shot.row, shot.wide))
            if shot.wide:
                view, made = self.afar(k)
                for index in range(BANDS):
                    yield (stage.strip_key(shot, view, made, index), view.width() * view.height() * made ** 2 / BANDS,
                           lambda: stage.strip(sheet, shot, view, made, index))
                continue
            made = self.made(k)
            for row in sheet.titles if shot.row.verse == -2 else [shot.row]:
                for index in range(math.ceil(stage.spread(row).width() * made / TILE)):
                    whole, band = stage._split(row, index, made)
                    for inked, box in ((False, whole), (True, band)):
                        yield (stage.tile_key(row, index, made, inked), box[2] * box[3],
                               lambda: stage.tile(sheet, row, index, made, inked))
