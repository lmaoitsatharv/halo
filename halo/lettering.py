"""Words as outlines, for the filmed styles that build their own pictures out of whole words.

A word is shaped by Qt in one piece, so accents, joined scripts and emoji stay as their fonts draw them, and its
outline is kept. A verse is cut into the few words that are shown at once, and those are set as large as they go.
"""
from dataclasses import dataclass
from functools import lru_cache
import unicodedata

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QFont, QPainterPath, QTextLayout, QTextOption, QTransform


UNIT = 200.                    # pixels the outlines are drawn at; they are only ever scaled
CAPITAL = .72                  # how tall a capital is, as a share of that
FINE = 1.6                     # how much larger than their block letters may be drawn before their curves show corners
LONGEST = 14.                  # widths of its own height a single word may run to before it is broken into rows


def backwards(text):
    """Whether this is written from right to left, by its first letter that has a direction."""
    for ch in text:
        way = unicodedata.bidirectional(ch)
        if way in ("R", "AL", "L"):
            return way != "L"
    return False


def weight(text):
    """How much room the text takes, in letters: signs of the East Asian scripts are twice as wide."""
    return sum(2 if unicodedata.east_asian_width(ch) in "WF" else 0 if unicodedata.combining(ch) else 1 for ch in text)


@lru_cache(maxsize=1024)
def outline(text, family, heavy=int(QFont.Weight.Black)):
    """(outline, width, height above the line, depth below it) of a word standing on a baseline at 0, from x = 0."""
    face = QFont(family)
    face.setPixelSize(round(UNIT))
    face.setWeight(QFont.Weight(heavy))
    face.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    layout = QTextLayout(text, face)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WrapAnywhere)
    option.setTextDirection(Qt.LayoutDirection.RightToLeft if backwards(text) else Qt.LayoutDirection.LeftToRight)
    layout.setTextOption(option)
    layout.beginLayout()
    top = ascent = 0.
    while True:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(UNIT * LONGEST)
        line.setPosition(QPointF(0, top))
        ascent = ascent or line.ascent()
        top += line.height() * .9
    layout.endLayout()
    path = QPainterPath()
    for run in layout.glyphRuns():
        raw = run.rawFont()
        for glyph, place in zip(run.glyphIndexes(), run.positions()):
            shape = raw.pathForGlyph(glyph)
            shape.translate(place.x(), place.y() - ascent)
            path.addPath(shape)
    path.setFillRule(Qt.FillRule.WindingFill)      # some fonts' strokes overlap, and would cut holes in each other
    box = path.boundingRect()
    if box.isEmpty():
        return path, UNIT * .3, UNIT * CAPITAL, 0.
    path.translate(-box.left(), 0)
    return path, box.width(), max(UNIT * CAPITAL, -box.top()), max(0., box.bottom())


def cut(verse, letters, seconds):
    """The verse in the pieces that are shown at once, as (first word, past the last).

    Cut where the singer stops, no more than about `letters` long, and none on view for less than `seconds` unless
    the whole verse is: words that fly by are shown together.
    """
    words = verse.words
    size = [weight(word.text) + 1 for word in words]
    parts = []
    for first, last in verse.phrases:
        count = max(1, round(sum(size[first:last]) / letters + .3))
        share, start, used = sum(size[first:last]) / count, first, 0.
        for i in range(first, last):
            if used and used + size[i] / 2 > share:
                parts.append((start, i))
                start, used = i, 0.
            used += size[i]
        parts.append((start, last))
    def lasts(part):
        end = words[part[1]].begin if part[1] < len(words) else max(verse.finish, words[-1].begin)
        return end - words[part[0]].begin
    joined = []
    for part in parts:
        if joined:
            whole = (joined[-1][0], part[1])
            room = sum(size[whole[0]:whole[1]])
            if room <= letters or (min(lasts(joined[-1]), lasts(part)) < seconds and room <= letters * 2.2):
                joined[-1] = whole
                continue
        joined.append(part)
    return joined


@dataclass
class Placed:
    """One word where it stands in its block."""
    path: QPainterPath
    box: QRectF
    row: int


def spaces(text, words):
    """For every word, whether the line has a space before it: some scripts have none."""
    result, at = [], 0
    for word in words:
        found = text.find(word, at)
        result.append(True if found < 0 else found > 0 and text[found - 1].isspace())
        at = at if found < 0 else found + len(word)
    return result


def _rows(widths, gaps, count):
    """The words in `count` rows or fewer, as even as they can be: (rows as lists of places, the longest row)."""
    def fill(limit):
        rows, used = [[]], 0.
        for i, width in enumerate(widths):
            step = width + (gaps[i] if rows[-1] else 0.)
            if rows[-1] and used + step > limit:
                rows.append([])
                used, step = 0., width
            rows[-1].append(i)
            used += step
        return rows
    low, high = max(widths), sum(widths) + sum(gaps)
    for _ in range(18):
        middle = (low + high) / 2
        low, high = (low, middle) if len(fill(middle)) <= count else (middle, high)
    return fill(high), high


def block(texts, apart, family, width, height, largest, leading=1.12, space=.27, most=7):
    """The words set as large as they go in width by height, round (0, 0): (Placed for each, size of the type)."""
    shapes = [outline(text, family) for text in texts]
    widths = [shape[1] for shape in shapes]
    gaps = [UNIT * (space if gap else .03) if i else 0. for i, gap in enumerate(apart)]
    above, below = max(shape[2] for shape in shapes), max(shape[3] for shape in shapes)
    best = None
    for count in range(1, min(most, len(texts)) + 1):
        rows, wide = _rows(widths, gaps, count)
        step = max(UNIT * CAPITAL * leading * 1.16, (above + below) * 1.03)
        tall = step * (len(rows) - 1) + above + below
        scale = min(width / wide, height / tall, largest / UNIT)
        if best is None or scale > best[0] * 1.04:
            best = scale, rows, step, tall
    scale, rows, step, tall = best
    placed, rtl = [None] * len(texts), backwards(" ".join(texts))
    for number, row in enumerate(rows):
        used = sum(widths[i] + (gaps[i] if k else 0.) for k, i in enumerate(row))
        x, y = -used / 2, -tall / 2 + above + step * number
        for k, i in enumerate(row):
            x += gaps[i] if k else 0.
            at = -x - widths[i] if rtl else x
            path = QPainterPath(shapes[i][0])
            path.translate(at, y)
            x += widths[i]
            path = _scaled(path, scale)
            box = QRectF(at * scale, (y - above) * scale, widths[i] * scale, (above + below) * scale)
            placed[i] = Placed(path, box, number)
    return placed, scale * UNIT


def _scaled(path, scale):
    """The outline at its size, all in short straight lines: these are drawn again in every frame, at every angle."""
    straight = QPainterPath()
    for line in path.toSubpathPolygons(QTransform.fromScale(scale * FINE, scale * FINE)):
        straight.addPolygon(line)
        straight.closeSubpath()
    path = QTransform.fromScale(1 / FINE, 1 / FINE).map(straight)
    path.setFillRule(Qt.FillRule.WindingFill)
    return path
