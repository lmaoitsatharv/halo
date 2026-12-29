"""Uneven capitals, as somebody writes them on a card with a felt pen.

The letters are Halo's own: a few strokes each, never drawn twice the same. A script that has no strokes here (Hindi,
Korean, Greek...) is taken from the fonts Windows has, and its outlines are given the same unsteady hand.
"""
from functools import lru_cache
import math
import random
import unicodedata
import zlib

from PySide6.QtCore import QPointF, QRectF, QTextBoundaryFinder, Qt
from PySide6.QtGui import QFont, QFontMetricsF, QPainterPath, QPainterPathStroker, QTransform


PEN = .125                  # the width of a stroke, to the height of a letter
GAP, SPACE = .34, .66       # between letters, and between words
FAMILIES = ("Ink Free", "Segoe Print", "Nirmala UI", "Leelawadee UI", "Malgun Gothic", "Yu Gothic", "Microsoft YaHei", "Segoe UI")

# Strokes from the top (0) to the foot (1); one that starts with ~ is a curve through its points.
_STROKES = {
    "A": "0,1 .40,0 .82,1|.15,.64 .70,.60", "B": ".08,0 .06,1|~.07,.02 .52,.05 .56,.32 .12,.47|~.12,.47 .68,.54 .66,.92 .05,1",
    "C": "~.70,.14 .40,0 .05,.36 .10,.84 .44,1 .74,.86", "D": ".08,0 .07,1|~.05,.01 .56,.10 .76,.50 .52,.90 .06,1",
    "E": ".08,0 .06,1|.07,.02 .62,0|.07,.49 .52,.46|.06,1 .66,.96", "F": ".08,0 .06,1|.07,.02 .64,0|.07,.50 .52,.47",
    "G": "~.70,.15 .40,0 .05,.36 .10,.84 .46,1 .74,.84|.75,.88 .74,.55 .44,.57", "H": ".07,0 .06,1|.66,0 .68,1|.07,.52 .67,.48",
    "I": ".08,0 .06,1", "J": "~.52,0 .54,.70 .36,1 .08,.90 .02,.72", "K": ".08,0 .06,1|.62,.02 .10,.56 .66,1", "L": ".08,0 .06,.99 .62,.96",
    "M": ".04,1 .12,0 .44,.66 .76,0 .86,1", "N": ".06,1 .08,0 .64,1 .66,0", "O": "~.40,0 .06,.28 .08,.80 .42,1 .74,.74 .70,.22 .36,.01",
    "P": ".08,0 .06,1|~.07,.03 .56,.04 .62,.34 .10,.55", "Q": "~.40,0 .06,.28 .08,.80 .42,1 .74,.74 .70,.22 .36,.01|.46,.70 .80,1.08",
    "R": ".08,0 .06,1|~.07,.03 .56,.04 .60,.34 .10,.53|.22,.53 .68,1", "S": "~.62,.12 .32,-.02 .06,.22 .34,.48 .62,.72 .34,1.01 .02,.88",
    "T": ".34,.02 .33,1|0,.04 .70,0", "U": "~.07,0 .05,.66 .32,1 .62,.76 .66,0", "V": "0,0 .34,1 .70,0", "W": "0,0 .22,1 .44,.36 .68,1 .92,0",
    "X": ".04,0 .66,1|.66,0 .02,1", "Y": "0,0 .33,.50 .32,1|.68,0 .33,.50", "Z": ".04,.03 .64,0 .04,.98 .70,.96",
    "0": "~.34,0 .06,.28 .08,.80 .36,1 .60,.74 .58,.22 .30,.01", "1": ".04,.22 .24,0 .24,1", "2": "~.04,.20 .32,-.01 .56,.24 .36,.62 .03,.98|.03,.98 .62,.95",
    "3": "~.06,.08 .44,0 .50,.32 .18,.47|~.18,.47 .62,.54 .50,.96 .02,.92", "4": ".44,1 .46,0 .02,.68 .64,.64", "5": ".56,.01 .12,.03 .09,.44|~.09,.44 .50,.40 .60,.72 .36,1 .02,.92",
    "6": "~.50,.02 .14,.36 .07,.80 .34,1 .58,.78 .40,.52 .10,.66", "7": ".03,.03 .60,0 .20,1", "8": "~.34,.47 .08,.24 .32,0 .54,.20 .34,.47 .06,.78 .34,1 .60,.76 .34,.47",
    "9": "~.56,.30 .34,.50 .08,.28 .32,0 .56,.20 .54,.62 .34,1", ".": ".05,.96 .08,1", ",": ".09,.92 .02,1.14", "'": ".07,0 .04,.20", "’": ".07,0 .04,.20", "‘": ".07,0 .04,.20",
    '"': ".06,0 .04,.20|.24,0 .22,.20", "“": ".06,0 .04,.20|.24,0 .22,.20", "”": ".06,0 .04,.20|.24,0 .22,.20", "!": ".07,0 .06,.70|.05,.96 .08,1",
    "?": "~.04,.18 .28,-.01 .50,.22 .24,.46 .24,.68|.23,.96 .26,1", "-": ".02,.54 .38,.51", "–": ".02,.54 .50,.51", "—": ".02,.54 .66,.51", "_": "0,1.04 .56,1.03",
    "/": ".46,-.04 .02,1.06", "\\": ".02,-.04 .46,1.06", "(": "~.24,-.05 .04,.40 .08,.78 .26,1.08", ")": "~.04,-.05 .24,.40 .20,.78 .02,1.08",
    "[": ".24,-.04 .04,-.03 .04,1.05 .24,1.05", "]": ".02,-.04 .22,-.03 .22,1.05 .02,1.05", ":": ".06,.34 .08,.38|.05,.88 .07,.92", ";": ".08,.34 .10,.38|.09,.86 .02,1.08",
    "&": "~.68,.98 .20,.40 .22,.04 .46,.10 .38,.40 .06,.72 .22,1 .50,.90 .70,.56", "+": ".28,.24 .27,.82|.02,.54 .56,.51", "=": ".02,.40 .50,.38|.02,.66 .50,.64",
    "#": ".20,.08 .12,.94|.48,.06 .40,.92|.02,.36 .62,.33|0,.68 .58,.65", "*": ".22,.04 .22,.46|.04,.14 .40,.36|.40,.14 .04,.36", "%": ".58,0 .06,1|~.14,.04 .04,.18 .16,.30 .24,.14 .12,.04|~.52,.68 .42,.84 .54,.98 .62,.80 .50,.68",
    "$": "~.60,.16 .32,.04 .06,.26 .34,.48 .60,.72 .34,.95 .02,.84|.33,-.10 .31,1.10", "•": ".08,.50 .11,.53", "·": ".08,.50 .11,.53", "~": "~.02,.56 .16,.44 .34,.56 .50,.44", "°": "~.14,0 .03,.12 .14,.24 .25,.12 .14,0",
    "Ø": "~.40,0 .06,.28 .08,.80 .42,1 .74,.74 .70,.22 .36,.01|.74,-.06 .04,1.06", "Ł": ".18,0 .16,.99 .68,.96|0,.62 .40,.40", "Đ": ".14,0 .13,1|~.11,.01 .60,.10 .80,.50 .56,.90 .12,1|0,.50 .38,.49",
    "Æ": "0,1 .44,0 .46,1 .98,.97|.44,0 .96,0|.14,.62 .84,.50", "Œ": "~.46,.02 .06,.28 .08,.80 .46,.99|.48,0 .47,1|.48,0 1,.01|.48,.50 .90,.48|.47,.99 1.02,.97", "¡": ".07,.30 .06,1|.05,0 .08,.04",
    "¿": "~.44,.86 .22,1.02 .02,.80 .28,.54 .28,.32|.27,0 .30,.04",
}
# What stands over (or under) a letter.
_MARKS = {
    "\u0301": "-.06,-.14 .14,-.34", "\u0300": "-.14,-.34 .06,-.14", "\u0302": "-.18,-.14 0,-.34 .18,-.14", "\u0303": "~-.20,-.16 -.08,-.30 .06,-.18 .20,-.30",
    "\u0308": "-.14,-.22 -.12,-.19|.12,-.22 .14,-.19", "\u030a": "~0,-.36 -.10,-.24 0,-.12 .10,-.24 0,-.36", "\u030c": "-.18,-.34 0,-.14 .18,-.34", "\u0304": "-.18,-.20 .18,-.22",
    "\u0306": "~-.16,-.32 0,-.16 .16,-.32", "\u0307": "0,-.22 .02,-.19", "\u030b": "-.14,-.14 -.02,-.34|.06,-.14 .18,-.34", "\u0327": "~.02,1.02 .10,1.14 -.04,1.26", "\u0328": "~.04,1.0 -.06,1.14 .10,1.24",
    "\u0326": ".04,1.10 -.02,1.26", "\u0323": "0,1.18 .02,1.21",
}


def _parse(text):
    return [(stroke[0] == "~", [tuple(float(v) for v in point.split(",")) for point in stroke.lstrip("~").split()])
            for stroke in text.split("|")]


def _through(points, curved):
    """The points along a stroke, close together."""
    out = []
    for i in range(len(points) - 1):
        a, b = points[i], points[i + 1]
        before, after = points[max(0, i - 1)], points[min(len(points) - 1, i + 2)]
        for k in range(8):
            t = k / 8
            if curved:
                out.append(tuple(.5 * (2 * a[j] + (b[j] - before[j]) * t + (2 * before[j] - 5 * a[j] + 4 * b[j] - after[j]) * t * t
                                       + (3 * a[j] - before[j] - 3 * b[j] + after[j]) * t ** 3) for j in (0, 1)))
            else:
                out.append(tuple(a[j] + (b[j] - a[j]) * t for j in (0, 1)))
    return out + [points[-1]]


def _upper(text):
    return unicodedata.normalize("NFC", text.upper())


def _parts(letter):
    """A letter's own strokes and the marks on it, or None when it has to come from a font."""
    if letter in _STROKES:
        return letter, ()
    base, *marks = unicodedata.normalize("NFD", letter)
    return (base, tuple(marks)) if base in _STROKES and marks and all(mark in _MARKS for mark in marks) else None


def _stroke(points, pen):
    line = QPainterPath(QPointF(*points[0]))
    for point in points[1:]:
        line.lineTo(*point)
    stroker = QPainterPathStroker()
    stroker.setWidth(pen)
    stroker.setCapStyle(Qt.PenCapStyle.RoundCap)
    stroker.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    outline = stroker.createStroke(line)
    outline.setFillRule(Qt.FillRule.WindingFill)
    return outline


def _own(letter, marks, hand):
    """(path, how wide) of one letter, one high, written by hand."""
    strokes = _parse(_STROKES[letter])
    wide = max(x for _, points in strokes for x, _ in points)
    for mark in marks:
        strokes += [(curved, [(x + wide / 2, y) for x, y in points]) for curved, points in _parse(_MARKS[mark])]
    small = letter in ".,'’‘:;-–·•"
    tall, broad = hand.uniform(.90, 1.10), hand.uniform(.92, 1.14)
    turn, drop = math.radians(hand.gauss(0, 1.2 if small else 2.6)), hand.uniform(-.05, .05)
    loose = .012 if small else .030
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.WindingFill)
    for curved, points in strokes:
        points = [(x + hand.gauss(0, loose), y + hand.gauss(0, loose)) for x, y in points]
        line, shake, tremble = [], [0., 0.], .0045
        for x, y in _through(points, curved):
            shake = [value * .72 + hand.gauss(0, tremble) for value in shake]
            x, y = (x + shake[0]) * broad, 1 - (1 - y - shake[1]) * tall + drop
            line.append((x * math.cos(turn) - (y - 1) * math.sin(turn), 1 + x * math.sin(turn) + (y - 1) * math.cos(turn)))
        path.addPath(_stroke(line, PEN * hand.uniform(.90, 1.10)))
    return path, wide * broad


def _face(pixels):
    face = QFont()
    face.setFamilies(list(FAMILIES))
    face.setPixelSize(pixels)
    face.setWeight(QFont.Weight.Medium)
    face.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return face


def _borrowed(text, hand):
    """The same from a font, made unsteady."""
    face = _face(100)
    printed = QPainterPath()
    printed.addText(0, 100, face, text)
    wave = [(hand.uniform(.025, .06), hand.uniform(0, 6.3), hand.uniform(.025, .06), hand.uniform(0, 6.3)) for _ in range(2)]
    path = QPainterPath(printed)
    for i in range(path.elementCount()):
        e = path.elementAt(i)
        path.setElementPositionAt(i, e.x + 1.9 * math.sin(e.y * wave[0][0] + wave[0][1]) + 1.2 * math.sin(e.x * wave[0][2] + wave[0][3]),
                                  e.y + 2.2 * math.sin(e.x * wave[1][0] + wave[1][1]) + 1.0 * math.sin(e.y * wave[1][2] + wave[1][3]))
    shape = QTransform()
    shape.translate(0, 1)
    shape.rotate(hand.gauss(0, .8))
    shape.scale(.0125, .0125)
    shape.translate(0, -100)
    path.setFillRule(Qt.FillRule.WindingFill)
    return shape.map(path), QFontMetricsF(face).horizontalAdvance(text) * .0125


def _backwards(text):
    for letter in text:
        way = unicodedata.bidirectional(letter)
        if way in ("R", "AL"):
            return True
        if way == "L":
            return False
    return False


@lru_cache(maxsize=512)
def word(text, seed):
    """(path, how wide) of a word whose capitals are one high and stand on 1."""
    hand = random.Random(zlib.crc32(f"{seed}/{text}".encode("utf-8", "replace")))
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.WindingFill)
    x, i, letters = 0., 0, _upper(text)
    while i < len(letters):
        own = _parts(letters[i])
        if own:
            piece, wide = _own(*own, hand)
            i += 1
        else:
            j = i + 1
            while j < len(letters) and not _parts(letters[j]):
                j += 1
            piece, wide = _borrowed(letters[i:j], hand)
            i = j
        path.addPath(piece.translated(x, 0))
        x += wide + GAP * hand.uniform(.80, 1.25)
    return path, max(.05, x - GAP)


@lru_cache(maxsize=64)
def _pieces(text):
    """What may stand on a row by itself, and whether a space follows it."""
    text = " ".join(str(text).split())
    finder, start, out = QTextBoundaryFinder(QTextBoundaryFinder.BoundaryType.Line, text), 0, []
    # Its places are counted in UTF-16, Python's in letters.
    wide = text.encode("utf-16-le")
    while True:
        end = finder.toNextBoundary()
        if end < 0:
            break
        part = wide[start * 2:end * 2].decode("utf-16-le", "replace")
        start = end
        if part.strip():
            out.append((part.strip(), part != part.rstrip()))
    return tuple(out)


def rows(text, size, measure, most, seed=0):
    """The text in at most so many rows of this measure: a list of (path, wide), and whether all of it is there.

    size is how tall its capitals are. None when a single word is wider than the measure.
    """
    out, row, x, whole = [], [], 0., True
    back = _backwards(text)
    for number, (part, space) in enumerate(_pieces(text)):
        path, wide = word(part, seed + number)
        if wide * size > measure:
            return None, False
        if row and (x + wide) * size > measure:
            out.append((row, x - gap))
            if len(out) == most:
                whole, row = False, []
                break
            row, x = [], 0.
        row.append((path, x, wide))
        gap = SPACE if space else GAP * .8
        x += wide + gap
    if row:
        out.append((row, x - gap))
    done = []
    scale = QTransform.fromScale(size, size)
    for row, wide in out:
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.WindingFill)
        for piece, x, broad in row:
            path.addPath(piece.translated(wide - x - broad if back else x, 0))
        done.append((scale.map(path), wide * size))
    return done, whole


def fitted(text, sizes, measure, most, seed=0):
    """(size, rows) at the largest of the sizes at which all of it fits; cut short with three dots at the smallest."""
    text = " ".join(str(text or "").split())
    if not text:
        return sizes[0], []
    for size in sizes:
        made, whole = rows(text, size, measure, most, seed)
        if made is not None and whole:
            return size, made
    low, high = 0, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        made, whole = rows(text[:middle].rstrip() + "...", sizes[-1], measure, most, seed)
        low, high = (middle, high) if made is not None and whole else (low, middle - 1)
    return sizes[-1], rows(text[:low].rstrip() + "...", sizes[-1], measure, most, seed)[0] or []


def write(p, text_rows, box, size, pitch, seed=0):
    """Draw rows from the top left of a box, each a little off the straight; returns where the next would start."""
    hand = random.Random(seed)
    y = box.top()
    for path, wide in text_rows:
        p.save()
        p.translate(box.left() + hand.uniform(0, size * .25), y)
        p.rotate(hand.uniform(-.8, .5))
        p.drawPath(path)
        p.restore()
        y += size * pitch
    return y
