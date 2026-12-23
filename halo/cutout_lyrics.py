"""Cutout: stop-motion paper. Words cut from magazines, slapped down on a table over torn pieces of the cover.

Two clocks make the picture. Everything made of paper holds still for a twelfth of a second and then changes, as
if a hand had moved it between two photographs; the camera on its stand above moves smoothly at every frame.
A line is composed as a whole before it is sung: its words are cut in different faces, sizes and papers and
locked together to fill the picture, and each one lands when it is sung.
"""
from bisect import bisect_right
import copy
from dataclasses import dataclass, field, replace
from functools import lru_cache
import math
import re
import time
import unicodedata

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTextBoundaryFinder
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter, QPainterPath,
                           QPainterPathStroker,
                           QPen, QPolygonF, QRegion, QTextLayout, QTextOption, QTransform)

from .film import HURRY, LEAD, Stage, SungWord, breath, chance, deep, luminance, shutter, smear, smooth, soften
from .lyric_rendering import SYMBOLS, line_symbol_kind, symbol_kind
from .room_light import mix


TWELVES = 12                   # how often the paper may move, a second
SHORT = 720.                   # the short side of the window in the table's own units
EM = 60.                       # type size letters are cut at; every piece has a scale of its own
SAFE = (.86, .11, .775)        # the width and the top and bottom a composition may fill, as shares of the window
LAMP = (.62, .78)              # which way shadows fall, for a lamp at the top left
GRAINS = 384                   # pixels a side of the papers' grain, which repeats
CONTRAST = 4.65                # print against its paper
FLAT, NEAR, LIFTED = range(3)  # how a piece lies in one photograph
#          larger, turned, how far and how softly its shadow falls, and how dark
POSES = {LIFTED: (.17, 5., 36., 15., .45), NEAR: (.035, -2., 14., 6., .5), FLAT: (0., 0., 6.2, 2.4, .72)}
BLACK, CREAM = QColor("#15131a"), QColor("#f3ead8")

FACES = {                      # family, weight, italic, stretch
    "impact": ("Impact", 400, False, 100), "black": ("Arial Black", 900, False, 100),
    "segoe": ("Segoe UI Black", 900, False, 100), "franklin": ("Franklin Gothic Medium", 500, False, 100),
    "narrow": ("Bahnschrift", 700, False, 75), "georgia": ("Georgia", 700, False, 100),
    "georgia_i": ("Georgia", 700, True, 100), "cambria_i": ("Cambria", 700, True, 100),
    "times": ("Times New Roman", 700, False, 100), "palatino_i": ("Palatino Linotype", 700, True, 100),
    "courier": ("Courier New", 700, False, 100), "plain": ("Segoe UI", 700, False, 100)}
LOUD = ("impact", "black", "segoe", "franklin", "georgia", "times", "impact", "narrow")
MIDDLE = ("franklin", "georgia", "impact", "cambria_i", "black", "narrow", "times", "georgia_i", "segoe")
QUIET = ("courier", "georgia_i", "franklin", "palatino_i", "times", "courier", "narrow")
CAPITALS = {"impact": .8, "black": .35, "segoe": .4, "franklin": .65, "narrow": .9, "times": .4, "georgia": .3}

# How long a line may be in one composition, for a slow song and a quick one: words at most, and how many each part of a
# longer one should have; letters at most; and how many words a second make a quick one.
MOST, EACH, CROWDED, QUICK = (12, 14), (8, 11), 84, 5.
ENDLESS = 44                   # a word longer than this goes on in the next part

SMALL = frozenset("""a an the my your our his her its their this that to of and but or nor so if in on at for with
    from by as is am are was were be been i i'm i've i'll i'd it it's you we he she they me us him them do did does
    have has had can could would will up till until than then too just when while where what who how that's there's
    here's what's who's he's she's we're they're you're we've they've you've we'll they'll you'll
    'em got get""".split())


def held(position):
    """The photograph being shown: a new one every twelfth of a second."""
    return math.floor(position * TWELVES + 1e-6)


def lands(moment):
    """The first photograph a word is in: never more than a twenty-fourth of a second from its voice."""
    return math.floor(moment * TWELVES + .5)


class Luck:
    """Chance dealt one at a time."""

    def __init__(self, seed):
        self.at = seed * 17.31 + .77

    def __call__(self, low=0., high=1.):
        self.at += 1.618
        return low + (high - low) * chance(self.at)

    def pick(self, choices):
        return choices[min(len(choices) - 1, int(self() * len(choices)))]


# --- lettering ---------------------------------------------------------------------------

@lru_cache(maxsize=32)
def _font(face):
    family, weight, italic, stretch = FACES[face]
    font = QFont(family)
    font.setPixelSize(int(EM))
    font.setWeight(QFont.Weight(weight))
    font.setItalic(italic)
    font.setStretch(stretch)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return font


@lru_cache(maxsize=2048)
def _has(face, text):
    metrics = QFontMetricsF(_font(face))
    return all(ch.isspace() or metrics.inFontUcs4(ord(ch)) for ch in text)


def _layout(text, face):
    layout = QTextLayout(text, _font(face))
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.NoWrap)
    layout.setTextOption(option)
    layout.beginLayout()
    line = layout.createLine()
    line.setLineWidth(1e6)
    layout.endLayout()
    return layout, line


@lru_cache(maxsize=4096)
def outline(text, face):
    """(the word's letters as one path from its baseline's start, how far it runs)."""
    layout, line = _layout(text, face)
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.WindingFill)
    for run in layout.glyphRuns():
        raw = run.rawFont()
        for glyph, place in zip(run.glyphIndexes(), run.positions()):
            shape = raw.pathForGlyph(glyph)
            shape.translate(place.x(), place.y() - line.ascent())
            path.addPath(shape)
    return path, line.naturalTextWidth()


def _pictured(text):
    """Emoji are printed as the pictures they are."""
    return any(ord(ch) >= 0x1f000 or 0x2600 <= ord(ch) <= 0x27bf for ch in text)


def separable(text):
    """Whether a word may be cut letter by letter: never joined scripts, nor a letter from its accents."""
    return bool(text) and all(unicodedata.category(ch)[0] in "LNP" and ord(ch) < 0x530 for ch in text)


def stackable(text):
    """Whether a very long word may go on in the next row: letters that stand alone, in any script."""
    return bool(text) and all(unicodedata.category(ch)[0] in "LNP" and (ord(ch) < 0x530 or 0x3000 <= ord(ch) <= 0x9fff
                                                                       or 0xac00 <= ord(ch) <= 0xd7a3) for ch in text)


def _plain(text):
    """The word without the punctuation a collage leaves on the magazine page."""
    return text.strip(" ,.;:\"“”()[]{}…—–-") or text


# --- cutting -----------------------------------------------------------------------------

@dataclass
class Scrap:
    """One piece of paper, in type units round its own middle."""
    key: tuple
    shape: QPainterPath            # the paper
    face: QPainterPath             # the part that is printed on: less than the paper where it was torn
    print: QPainterPath            # letters; empty when the paper itself is the letter
    stock: str                     # which paper
    ink: str = "black"
    second: str = ""               # a second ink, a little out of register
    written: tuple = ()            # (text, face) for emoji, drawn instead of filled
    x: float = 0.                  # where it lies in its word
    y: float = 0.
    angle: float = 0.


@dataclass
class Cut:
    """A word cut out: how much room it takes, in type units, and the pieces it is made of."""
    wide: float
    high: float
    scraps: list
    bare: bool = False


def _polygon(points):
    path = QPainterPath()
    path.addPolygon(QPolygonF(points))
    path.closeSubpath()
    path.setFillRule(Qt.FillRule.WindingFill)
    return path


def snipped(box, luck, slack):
    """A box as scissors leave it: corners a little off and long edges cut in two or three goes."""
    corners = [box.topLeft(), box.topRight(), box.bottomRight(), box.bottomLeft()]
    corners = [QPointF(c.x() + luck(-slack, slack), c.y() + luck(-slack, slack)) for c in corners]
    points = []
    for a, b in zip(corners, corners[1:] + corners[:1]):
        points.append(a)
        length = math.hypot(b.x() - a.x(), b.y() - a.y())
        for k in range(1, 1 + min(2, int(length / 95))):
            t = (k + luck(-.22, .22)) / (1 + min(2, int(length / 95)))
            off = luck(-.5, .5) * slack
            points.append(QPointF(a.x() + (b.x() - a.x()) * t - (b.y() - a.y()) / length * off,
                                  a.y() + (b.y() - a.y()) * t + (b.x() - a.x()) / length * off))
    return points


def torn(points, sides, luck, depth, grain=5.):
    """(paper, printed part) of a polygon with some of its sides torn: the print stops short of a rough white rim."""
    outer, inner = [], []
    count = len(points)
    for i, a in enumerate(points):
        b = points[(i + 1) % count]
        dx, dy = b.x() - a.x(), b.y() - a.y()
        length = math.hypot(dx, dy) or 1.
        nx, ny = dy / length, -dx / length            # outwards, for a polygon running clockwise on the screen
        if i not in sides:
            outer.append(a)
            inner.append(a)
            continue
        steps = max(2, int(length / grain))
        wave, rim = luck(0, 9), luck(.5, 1.)
        for k in range(steps):
            t = (k + luck(-.3, .3)) / steps if k else 0.
            rough = (math.sin(wave + k * .37) * .45 + math.sin(wave * 2 + k * .91) * .25 + luck(-.35, .35)) * depth * .5
            back = depth * rim * (.55 + .35 * math.sin(wave * 3 + k * .23) + luck(-.16, .3))
            x, y = a.x() + dx * t, a.y() + dy * t
            outer.append(QPointF(x + nx * rough, y + ny * rough))
            inner.append(QPointF(x + nx * (rough - back), y + ny * (rough - back)))
    return _polygon(outer), _polygon(inner)


def _faceted(path):
    """The outline cut with scissors: its curves become a few straight snips."""
    small = QTransform.fromScale(.2, .2)
    back = QTransform.fromScale(5., 5.)
    result = QPainterPath()
    result.setFillRule(path.fillRule())
    for polygon in path.toSubpathPolygons(small):
        result.addPolygon(back.map(polygon))
    return result


def cut_strip(text, face, stock, ink, second, seed, tear=False):
    """The whole word on one piece of paper."""
    luck = Luck(seed)
    pictured, written = _pictured(text), ()
    path = QPainterPath() if pictured else QPainterPath(outline(text, face)[0])
    box = path.boundingRect()
    if pictured or box.isEmpty():
        _, line = _layout(text, face)
        box = QRectF(0, -line.ascent(), max(1., line.naturalTextWidth()), line.height())
        written, path = (text, face), QPainterPath()
    middle = box.center()
    path = path.translated(-middle)
    box.translate(-middle)
    across, down = luck(.15, .27) * EM, luck(.12, .2) * EM
    paper = box.adjusted(-across, -down, across, down)
    points = snipped(paper, luck, min(across, down) * .42)
    if tear:
        sides = {luck.pick(range(len(points)))} | ({len(points) - 1} if luck() < .5 else set())
        shape, face_part = torn(points, sides, luck, EM * .1, 3.5)
    else:
        shape = face_part = _polygon(points)
    scrap = Scrap(("strip", text, face, stock, ink, second, tear, round(seed, 3)), shape, face_part, path, stock, ink,
                  second, written)
    return Cut(paper.width() * .97, paper.height() * .95, [scrap])


def cut_rows(text, face, stock, ink, seed):
    """A very long word on a few strips, one under the other."""
    rows = math.ceil(len(text) / (13 if ord(max(text)) < 0x530 else 8))
    size = math.ceil(len(text) / rows)
    parts = [text[k:k + size] for k in range(0, len(text), size)]
    scraps, y, wide = [], 0., 0.
    for k, part in enumerate(parts):
        cut = cut_strip(part + ("-" if k + 1 < len(parts) and part[-1] != "-" else ""), face, stock, ink, "",
                        seed + k * .7, k % 2 == 1)
        scrap = cut.scraps[0]
        scrap.x, scrap.y = (cut.wide - EM * 6) / 2 + (k % 2) * EM * .3, y + cut.high / 2
        y += cut.high * 1.01
        scraps.append(scrap)
        wide = max(wide, cut.wide + EM * .3)
    middle = sum(scrap.x for scrap in scraps) / len(scraps)
    for scrap in scraps:
        scrap.x, scrap.y = scrap.x - middle, scrap.y - y / 2
    return Cut(wide + EM * .3, y, scraps)


def cut_round(text, face, stock, ink, second, seed):
    """The word cut out in steps round its letters."""
    luck = Luck(seed)
    path, _ = outline(text, face)
    box = path.boundingRect()
    middle = box.center()
    pad = EM * luck(.12, .17)
    shape = QPainterPath()
    shape.setFillRule(Qt.FillRule.WindingFill)
    at = 0.
    for k in range(len(text)):
        letter, _ = outline(text[k], face)
        glyph = letter.boundingRect()
        if not glyph.isEmpty():
            glyph = QRectF(at + glyph.x(), glyph.y(), max(glyph.width(), EM * .1), glyph.height())
            shape.addPath(_polygon(snipped(glyph.adjusted(-pad, -pad, pad, pad), luck, pad * .4)))
        at = outline(text[:k + 1], face)[1]
    x_height = EM * .3
    shape.addPath(_polygon(snipped(QRectF(box.x(), -x_height, box.width(), x_height).adjusted(-pad * .5, 0, pad * .5,
                                                                                              0), luck, 2.)))
    shape = shape.simplified().translated(-middle)
    scrap = Scrap(("round", text, face, stock, ink, second, round(seed, 3)), shape, shape, path.translated(-middle),
                  stock, ink, second)
    return Cut(box.width() + pad * 1.9, box.height() + pad * 1.8, [scrap])


def cut_letters(text, stocks, inks, seed):
    """A ransom note: every letter from another page."""
    luck = Luck(seed)
    height, at, scraps = EM * .78, 0., []
    last = None
    for k, ch in enumerate(text):
        face = luck.pick([name for name in LOUD + ("georgia_i", "courier") if name != last])
        last = face
        ch = ch.upper() if luck() < .72 else ch.lower()
        if not _has(face, ch):
            face = "plain"
        path, _ = outline(ch, face)
        box = path.boundingRect()
        if box.isEmpty():
            continue
        tall = height * luck(.9, 1.12)
        small = unicodedata.category(ch)[0] == "P" and box.height() < EM * .5
        k_scale = 1. if small else min(tall / box.height(), EM * 1.25 / max(1., box.width()))
        path = QTransform.fromScale(k_scale, k_scale).map(path)
        box = path.boundingRect()
        path = path.translated(-box.center())
        across, down = luck(.09, .17) * EM, luck(.08, .16) * EM
        paper = QRectF(-box.width() / 2, -box.height() / 2, box.width(), box.height()).adjusted(-across, -down, across,
                                                                                                down)
        stock = stocks[(k + int(seed)) % len(stocks)]
        points = snipped(paper, luck, min(across, down) * .45)
        shape = face_part = _polygon(points)
        if luck() < .25:
            shape, face_part = torn(points, {luck.pick((0, 2))}, luck, EM * .09, 3.5)
        x = at + paper.width() / 2
        scraps.append(Scrap(("letter", ch, face, stock, round(k_scale, 3), round(seed + k, 3)), shape, face_part, path,
                            stock,
                            inks[stock], "", (), x, luck(-.05, .05) * EM, luck(-5, 5)))
        at = x + paper.width() / 2 - luck(-.01, .05) * EM
    top = min(s.y + s.shape.boundingRect().top() for s in scraps)
    bottom = max(s.y + s.shape.boundingRect().bottom() for s in scraps)
    for scrap in scraps:
        scrap.x -= at / 2
        scrap.y -= (top + bottom) / 2
    return Cut(at, (bottom - top) * .97, scraps)


def cut_bare(text, face, stock, seed):
    """No paper round the letters: they are the paper."""
    luck = Luck(seed)
    at, scraps = 0., []
    for ch in text:
        path, runs = outline(ch, face)
        box = path.boundingRect()
        if not box.isEmpty():
            middle = box.center()
            shape = _faceted(path.translated(-middle))
            scraps.append(Scrap(("bare", ch, face, stock), shape, shape, QPainterPath(), stock, "", "", (),
                                at + middle.x(), middle.y() + luck(-.02, .02) * EM, luck(-2.6, 2.6)))
        at += runs + EM * .035
    left = min(s.x + s.shape.boundingRect().left() for s in scraps)
    right = max(s.x + s.shape.boundingRect().right() for s in scraps)
    top = min(s.y + s.shape.boundingRect().top() for s in scraps)
    bottom = max(s.y + s.shape.boundingRect().bottom() for s in scraps)
    for scrap in scraps:
        scrap.x -= (left + right) / 2
        scrap.y -= (top + bottom) / 2
    return Cut(right - left + EM * .16, bottom - top + EM * .16, scraps, True)


def cut_picture(kind, stock, ink, second, seed):
    """Halo's own illustration for the line, printed on a scrap that was cut out round it."""
    luck, side = Luck(seed), EM * .92
    pen = QPainterPathStroker()
    pen.setWidth(.17)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    drawn = pen.createStroke(SYMBOLS[kind])
    box = drawn.boundingRect()
    fit = side / max(box.width(), box.height())
    drawn = QTransform.fromScale(fit, fit).map(drawn.translated(-box.center()))
    drawn.setFillRule(Qt.FillRule.WindingFill)
    count, turn = 9 + int(luck() * 3), luck(0, 1)
    points = [QPointF(math.cos((k + turn) * math.tau / count) * side * luck(.74, .84),
                      math.sin((k + turn) * math.tau / count) * side * luck(.72, .8))
              for k in range(count)]
    shape = _polygon(points)
    scrap = Scrap(("picture", kind, stock, ink, second, round(seed, 3)), shape, shape, drawn, stock, ink, second)
    return Cut(side * 1.6, side * 1.56, [scrap])


def _slip(wide, high, stock, seed, ends=0.):
    """A strip of tape, or an offcut that fell from the scissors."""
    luck = Luck(seed)
    if ends:
        left = [QPointF(-wide / 2 + luck(-ends, ends), high / 2 - high * k / 5) for k in range(6)]
        right = [QPointF(wide / 2 + luck(-ends, ends), -high / 2 + high * k / 5) for k in range(6)]
        shape = _polygon(left + right)
    else:
        shape = _polygon([QPointF(-wide / 2, luck(-.1, .2) * high), QPointF(luck(-.1, .3) * wide, -high / 2),
                          QPointF(wide / 2, luck(-.4, .3) * high), QPointF(luck(-.3, .2) * wide, high * luck(.2, .5))])
    return Scrap(("slip", round(wide), round(high), stock, round(seed, 3)), shape, shape, QPainterPath(), stock)


# --- a line in parts ---------------------------------------------------------------------

def _portions(word):
    """A word of hundreds of letters, a few rows of it at a time, never cutting a letter from its accents."""
    if len(word.text) <= ENDLESS:
        return [word]
    finder, cuts = QTextBoundaryFinder(QTextBoundaryFinder.BoundaryType.Grapheme, word.text), [0]
    while (at := finder.toNextBoundary()) != -1:
        if at - cuts[-1] >= ENDLESS or at == len(word.text):
            cuts.append(at)
    # Boundaries are counted as Qt counts letters; beyond the first plane that is not how Python does.
    cuts = sorted({min(cut, len(word.text)) for cut in cuts} | {len(word.text)})
    count = len(cuts) - 1
    span = (word.finish - word.begin if math.isfinite(word.finish) else count * .4) / count
    begins = [word.begin + k * span for k in range(count + 1)]
    return [SungWord(word.text[a:b], begins[k], begins[k + 1], ((b - a, begins[k]),))
            for k, (a, b) in enumerate(zip(cuts, cuts[1:]))]


def parts(verse):
    """The line as it is laid out: whole, or when it is long a few phrases at a time, each a composition of its own."""
    words, phrases = [], []
    for a, b in verse.phrases:
        start = len(words)
        for word in verse.words[a:b]:
            portions = _portions(word)
            if len(portions) > 1:
                phrases += [(start, len(words))] * (len(words) > start)
                phrases += [(len(words) + k, len(words) + k + 1) for k in range(len(portions))]
                start = len(words) + len(portions)
            words += portions
        phrases += [(start, len(words))] * (len(words) > start)
    count, letters = len(words), sum(len(word.text) for word in words)
    quick = (count - 1) / max(.2, words[-1].begin - words[0].begin) > QUICK
    if count <= MOST[quick] and letters <= CROWDED:
        return [replace(verse, words=tuple(words), phrases=tuple(phrases))]
    share = 2 / max(2, math.ceil(count / EACH[quick]), math.ceil(letters / (CROWDED * .8)))
    groups, full, long = [[]], 0., 0
    for a, b in phrases:
        size = sum(len(word.text) for word in words[a:b])
        weight = (b - a) / count + size / letters
        held = sum(d - c for c, d in groups[-1])
        if groups[-1] and (full + weight / 2 > share or held + b - a > MOST[quick] or long + size > CROWDED):
            groups.append([])
            full, long = 0., 0
        groups[-1].append((a, b))
        full, long = full + weight, long + size
    result = []
    for group in groups:
        start, end = group[0][0], group[-1][1]
        said, begin = tuple(words[start:end]), words[start].begin
        following = words[end].begin if end < count else verse.finish
        turn, haste = verse.turn, verse.haste
        if result:
            # The same rule as from line to line: the picture waits for the last word unless the next is upon it.
            last = words[start - 1]
            turn = min(begin, max(last.begin + .1, min(last.finish, begin - HURRY), begin - LEAD))
            haste = min(16., max(7.5, 5.4 / (begin + .12 - turn)))
        result.append(replace(verse, words=said, phrases=tuple((a - start, b - start) for a, b in group), begin=begin,
                              finish=max(said[-1].begin, min(said[-1].finish, following)), turn=turn, haste=haste))
    return result


# --- composing ---------------------------------------------------------------------------

def weights(words):
    """How loud each word should be: small words small, long and held ones large."""
    spans = [max(.05, after.begin - word.begin) for word, after in zip(words, words[1:])]
    spans.append(max(.05, words[-1].finish - words[-1].begin))
    usual = sorted(spans)[len(spans) // 2]
    result = []
    for word, span in zip(words, spans):
        text = _plain(word.text).lower().replace("’", "'")
        loud = .4 if text in SMALL else 1. + .05 * min(5, max(0, len(text) - 4))
        if span > usual * 1.6 and span > .4:
            loud *= 1.45
        result.append(loud)
    top = max(range(len(words)), key=lambda i: (result[i], i))
    result[top] = max(1.2, result[top] * 1.35)
    return result


@dataclass
class _Node:
    aspect: float
    rows: int
    count: int
    split: str = ""                # "across": side by side; "down": one above the other; "": a word
    parts: tuple = ()
    word: int = 0
    cut: Cut = None


def _grow(options, start, end, luck):
    """A random way to lock these words together that still reads left to right and top to bottom."""
    if end - start == 1:
        cut = luck.pick(options[start])
        return _Node(cut.wide / cut.high, 1, 1, word=start, cut=cut)
    middle = start + 1 + min(end - start - 2, int(luck() * (end - start - 1)))
    a, b = _grow(options, start, middle, luck), _grow(options, middle, end, luck)
    if luck() < .56 and min(a.rows, b.rows) == 1 and max(a.rows, b.rows) <= 3:
        stack = a if a.rows > 1 else b
        # A tall stack beside one word reads by itself; beside several it would not.
        if stack.rows == 1 or (a.count + b.count - stack.count == 1 and stack.count <= 4):
            return _Node(a.aspect + b.aspect, max(a.rows, b.rows), a.count + b.count, "across", (a, b))
    return _Node(1 / (1 / a.aspect + 1 / b.aspect), a.rows + b.rows, a.count + b.count, "down", (a, b))


def _spread(node, x, y, wide, high, into):
    if not node.split:
        into.append((node.word, node.cut, x, y, wide, high))
        return
    a, b = node.parts
    if node.split == "across":
        first = wide * a.aspect / (a.aspect + b.aspect)
        _spread(a, x, y, first, high, into)
        _spread(b, x + first, y, wide - first, high, into)
    else:
        first = high * (1 / a.aspect) / (1 / a.aspect + 1 / b.aspect)
        _spread(a, x, y, wide, first, into)
        _spread(b, x, y + first, wide, high - first, into)


def lock(options, loud, wide, high, luck, tries, least, best=(None, math.inf)):
    """The best of many ways to fill a box with these words, and what is wrong with it: [(word, cut, x, y, wide, high)]
    from the box's middle."""
    best, lowest = best
    for _ in range(tries):
        node = _grow(options, 0, len(options), luck)
        fit = min(wide / node.aspect, high)
        cells = []
        _spread(node, -node.aspect * fit / 2, -fit / 2, node.aspect * fit, fit, cells)
        sizes = [math.log(cell[4] / cell[1].wide) - math.log(loud[cell[0]]) for cell in cells]
        usual = sum(sizes) / len(sizes)
        full = node.aspect * fit * fit / (wide * high)
        cost = (1.9 * (1 - full) + 1.9 * math.sqrt(sum((v - usual) ** 2 for v in sizes) / len(sizes))
                + 9. * sum(max(0., math.log(least / (cell[4] / cell[1].wide * EM))) for cell in cells))
        if cost < lowest:
            best, lowest = cells, cost
    return best, lowest


@dataclass
class Piece:
    """A scrap where it lies on the table."""
    scrap: Scrap
    word: int
    x: float
    y: float
    size: float                    # table units to one type unit
    angle: float
    first: int                     # the photograph it first appears in
    seed: float
    height: float = 1.             # how far its paper stands off the table
    curl: tuple = (0., 0.)
    detail: float = 1.             # how close the camera comes to it
    nudges: list = field(default_factory=list)       # (photograph, dx, dy, degrees) as others land beside it
    box: QRectF = field(default_factory=QRectF)      # its paper, turned, round its own middle
    room: QRectF = field(default_factory=QRectF)     # and its shadow with it

    def place(self):
        """Its own shape on the table."""
        return QTransform().translate(self.x, self.y).rotate(self.angle).scale(self.size, self.size)

    def settle(self):
        self.box = QTransform().rotate(self.angle).scale(self.size, self.size).map(self.scrap.shape).boundingRect()
        _, _, reach, blur, _ = POSES[FLAT]
        self.room = _thrown(self.box, reach * self.height, blur * self.height,
                            self.curl)[1].united(self.box).adjusted(-2, -2, 2, 2)


@dataclass
class Sheet:
    """One line laid out: its place on the table, its papers and when everything lands."""
    number: int                    # the verse, or -1 for the title
    x: float
    y: float
    wide: float                    # the room it was given
    high: float
    look: str                      # what it is laid on: "table", or a paper
    way: str                       # how the picture gets here: "whip", "cut", "sheet" or "sweep"
    first: int                     # the photograph its first word is in
    comes: int                     # and the one its paper is in
    part: tuple = (0, 10 ** 6)     # which of the line's words: a phrase on the desktop, all of them elsewhere
    grows: bool = False            # filmed from its first words outwards, not phrase by phrase
    quiet: bool = False            # a small, plain line with much of the table round it
    punch: int = -1                # a word held long enough for a cut to it alone
    pieces: list = None
    chunks: list = None            # pieces of the cover: (which, x, y, degrees, size)
    bits: list = None              # tape and offcuts, under the words
    ground: QPainterPath = None
    creases: tuple = ()            # where that paper was folded: shares of its width and height
    stroke: tuple = ()             # a line drawn under one word: (photograph, points, width, colour)
    boxes: list = None             # where each word is, from the sheet's middle


# --- papers and light --------------------------------------------------------------------

def contrast(a, b):
    a, b = sorted((luminance(QColor(a)), luminance(QColor(b))))
    return (b + .05) / (a + .05)


def readable(want, paper):
    """This ink, darker or paler until it can be read on this paper."""
    away = BLACK if luminance(paper) > .2 else QColor("#ffffff")
    ink = QColor(want)
    for _ in range(24):
        if contrast(ink, paper) >= CONTRAST:
            return ink
        ink = mix(ink, away, .12)
    return QColor(away)


@lru_cache(maxsize=16)
def papers(main, other):
    """Every paper on the table in this song's colours."""
    main, other = QColor(main), QColor(other)
    black = mix(QColor("#121015"), main, .04)

    def sheet(colour):
        """Paper in this colour, pale enough for black print. One that was paled for the screen is strong again."""
        hue, strength, value, _ = colour.getHsvF()
        if luminance(colour) < .27 and strength > .3:
            colour = QColor.fromHsvF(max(0., hue), min(1., strength * 1.25), max(value, .9))
        elif strength > .16 and luminance(colour) > .5:       # a pastel, which printed on paper is only a stain
            colour = QColor.fromHsvF(max(0., hue), strength + .45 * (1 - strength), max(value, .97))
        for _ in range(30):
            if contrast(colour, black) >= CONTRAST:
                break
            colour = mix(colour, QColor("#ffffff"), .04)
        return colour

    def bed(colour):
        """The same for a sheet as large as the window: deeper, so that it does not blind."""
        colour = sheet(colour)
        pale = luminance(colour) >= .5        # which turns to mud when darkened: only a little, and warmer
        while luminance(colour) > (.62 if pale else .27):
            hue = max(0., colour.hsvHueF())
            hue -= .003 if pale and .09 < hue < .2 else 0.
            colour = QColor.fromHsvF(hue, min(1., colour.hsvSaturationF() * 1.01), colour.valueF() * .98)
        return colour
    first, second = sheet(main), sheet(other)
    apart = abs((first.hsvHueF() - second.hsvHueF() + .5) % 1. - .5)
    if min(luminance(first), luminance(second)) > .4 and apart < .07 and contrast(first, second) < 1.5:
        # Two bright papers nobody could tell apart: the second one is the next shade along, and deeper.
        second = sheet(QColor.fromHsvF((second.hsvHueF() - .065) % 1., max(.78, second.hsvSaturationF()), .95))
        other = second
    return {"cream": mix(CREAM, main, .03), "news": mix(QColor("#d9cfba"), main, .04), "black": black,
            "kraft": mix(QColor("#c49c6e"), main, .06), "main": first, "other": second,
            "main sheet": bed(main), "other sheet": bed(other),
            "tape": QColor("#e6d6a8"),
            "table": deep(mix(main, QColor("#20202a"), .25), .0085), "rim": QColor("#f7f3ea")}


INKS = {"cream": "black", "news": "black", "kraft": "black", "main": "black", "other": "black", "black": "cream"}
# What may lie on each ground: plain papers, papers in the song's colours, and colours a letter without paper may have.
GROUNDS = {"table": (("cream", "black", "news"), ("main", "other"), ("cream", "main")),
           "bare": (("cream", "black", "news"), ("main", "other"), ()),
           "main": (("cream", "black", "news"), ("other", "cream"), ("black",)),
           "other": (("black", "cream", "news"), ("main", "cream"), ("black",)),
           "cream": (("black", "news", "kraft"), ("main", "other"), ("black",)),
           "kraft": (("cream", "black", "news"), ("main", "other"), ("black",)),
           "news": (("black", "cream", "kraft"), ("other", "main"), ("black",)),
           "black": (("cream", "news", "kraft"), ("main", "other"), ("cream", "main", "other"))}


@lru_cache(maxsize=8)
def _noise(size=GRAINS):
    """(fine speckle, soft clouds, fibres), each about -1 to 1, which tile."""
    rng = np.random.default_rng(12)
    fine = rng.standard_normal((size, size)).astype(np.float32)
    def soft(values, radius):
        spectrum = np.fft.rfft2(values)
        fy, fx = np.fft.fftfreq(size)[:, None], np.fft.rfftfreq(size)[None]
        values = np.fft.irfft2(spectrum * np.exp(-2 * (math.pi * radius) ** 2 * (fx * fx + fy * fy)),
                               (size, size)).astype(np.float32)
        return values / (values.std() or 1.)
    clouds = soft(fine, 9.)
    threads = QImage(size, size, QImage.Format.Format_Grayscale8)
    threads.fill(128)
    p = QPainter(threads)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    for k in range(260):
        x, y, turn, long = (rng.random() for _ in range(4))
        x, y, turn, long = x * size, y * size, turn * math.tau, 5 + 16 * long
        path = QPainterPath(QPointF(x, y))
        path.quadTo(QPointF(x + math.cos(turn) * long, y + math.sin(turn) * long),
                    QPointF(x + math.cos(turn + .7) * long * 1.6, y + math.sin(turn + .7) * long * 1.6))
        p.setPen(QPen(QColor(255, 255, 255, 80) if k % 2 else QColor(0, 0, 0, 80), .8))
        p.drawPath(path)
    p.end()
    fibres = np.frombuffer(threads.constBits(), np.uint8).reshape(size, threads.bytesPerLine())[:, :size]
    fibres = fibres.astype(np.float32) / 128 - 1
    return np.clip(soft(fine, .7), -3, 3) / 2, np.clip(clouds, -3, 3) / 2, fibres


# How much of each of those a paper shows: speckle, clouds, fibres.
GRAIN = {"cream": (.030, .006, .10), "news": (.075, .012, .24), "kraft": (.065, .015, .36), "black": (.09, .02, .16),
         "main": (.045, .008, .15), "other": (.045, .008, .15), "table": (.20, .04, .42),
         "tape": (.05, .02, .20), "main sheet": (.045, .008, .15), "other sheet": (.045, .008, .15),
         "rim": (.06, .01, .14)}


def _tile(colour, stock):
    fine, clouds, fibres = _noise()
    speckle, cloud, fibre = GRAIN[stock]
    light = 1. + fine * speckle + clouds * cloud + fibres * fibre
    image = QImage(light.shape[1], light.shape[0], QImage.Format.Format_ARGB32_Premultiplied)
    pixels = np.frombuffer(image.bits(), np.uint8).reshape(light.shape[0], image.bytesPerLine() // 4, 4)
    for channel, value in enumerate((colour.blue(), colour.green(), colour.red())):
        pixels[..., channel] = np.clip(value * light + (light - 1) * 14 + .5, 0, 255).astype(np.uint8)
    pixels[..., 3] = 255
    return image


# The cover, torn into five: each piece's corners as shares of the cover, clockwise.
CHUNKS = (((-.02, -.02), (.58, -.02), (.5, .36), (.44, .55), (-.02, .48)),
          ((.58, -.02), (1.02, -.02), (1.02, .55), (.72, .46), (.5, .36)),
          ((-.02, .48), (.44, .55), (.4, .8), (.46, 1.02), (-.02, 1.02)),
          ((.44, .55), (.72, .46), (1.02, .55), (1.02, 1.02), (.46, 1.02), (.4, .8)),
          ((.16, .2), (.84, .14), (.88, .8), (.2, .86)))
# How each is printed: paper, a flat colour under the dots (or none), the dots.
PRINTS = (("cream", "main", "black"), ("main", "", "black"), ("other", "", "black"), ("black", "", "main"),
          ("cream", "other", "black"))
COVER = 760.                   # the whole cover's side on the table
DOT = 8.5                      # and its printed dots
COVER_SHADOW = (8., 4.)        # how far and how softly their shadows fall
SCREEN = 3.4                   # how far the flat colour is out of register


def tones(cover, side):
    """The cover's lightness, 0 to 1, stretched so that it prints well. Without a cover, a sun over a ramp."""
    if cover.isNull():
        y, x = np.mgrid[0:side, 0:side].astype(np.float32) / side
        sun = np.hypot(x - .5, y - .42) < .3
        return np.where(sun, .25 + .5 * y, .95 - .8 * y).astype(np.float32)
    image = cover.scaled(side, side, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation) \
        .convertToFormat(QImage.Format.Format_Grayscale8)
    values = np.frombuffer(image.constBits(), np.uint8).reshape(side, image.bytesPerLine())[:, :side]
    values = values.astype(np.float32) / 255
    low, top = np.percentile(values[::4, ::4], (3, 97))
    return np.clip((values - low) / max(.08, top - low), 0, 1)


@lru_cache(maxsize=8)
def _chunk_shape(which):
    """(paper, printed part, its middle on the cover) of a torn piece, in table units round its own middle."""
    corners = [QPointF(x * COVER, y * COVER) for x, y in CHUNKS[which]]
    middle = QPointF(sum(c.x() for c in corners) / len(corners), sum(c.y() for c in corners) / len(corners))
    shape, printed = torn([c - middle for c in corners], set(range(len(corners))), Luck(which + 40), 17., 7.)
    return shape, printed, middle


def _chunk_room(which):
    """A torn piece with its shadow, round its own middle."""
    box = _chunk_shape(which)[0].boundingRect()
    return _thrown(box, *COVER_SHADOW, (0., 0.))[1].united(box).adjusted(-2, -2, 2, 2)


def print_chunk(which, cover, colours, scale):
    """Prints one torn piece of the cover, a band at a time so that no frame has to wait: yields None until the image,
    which covers _chunk_room."""
    shape, printed, middle = _chunk_shape(which)
    paper, flat, ink = PRINTS[which]
    side = max(2, round(COVER * scale))
    box = _chunk_room(which)
    left, top = math.floor(box.left() * scale), math.floor(box.top() * scale)
    wide, high = math.ceil(box.right() * scale) - left, math.ceil(box.bottom() * scale) - top
    light = tones(cover, side)
    # The part of the cover under this piece; its edges are repeated where the tear runs past them.
    rows = np.clip(np.arange(high) + top + round(middle.y() * scale), 0, side - 1)
    columns = np.clip(np.arange(wide) + left + round(middle.x() * scale), 0, side - 1)
    fine, _, fibres = _noise()
    grain = 1 + (fine * .045 + fibres * .12)[:, np.arange(wide) % GRAINS]
    ground = _rgb(colours[paper])
    dots = _rgb(BLACK if ink == "black" else colours[ink])
    cell, off = DOT * scale, max(1, round(SCREEN * scale))
    across = np.cos(np.arange(wide, dtype=np.float32) * (math.pi / cell))
    picture = QImage(wide, high, QImage.Format.Format_ARGB32_Premultiplied)
    pixels = np.frombuffer(picture.bits(), np.uint8).reshape(high, picture.bytesPerLine() // 4, 4)
    band = max(16, 90_000 // max(1, wide))
    for start in range(0, high, band):
        yield None
        here = np.arange(start, min(high, start + band))
        part = light[rows[here]][:, columns]
        down = np.cos(here.astype(np.float32) * (math.pi / cell))
        dark = np.clip((.86 - part) * .92, 0, .97) if ink == "black" else np.clip(part * .9 - .06, 0, .95)
        # Coarse round dots, larger where the picture is darker; pale ink on black paper prints the light instead.
        dotted = np.clip((dark - .5 - .5 * np.outer(down, across)) * cell * .7 + .5, 0, 1)
        shade = np.clip((.66 - light[rows[np.maximum(0, here - off)]][:, np.roll(columns, off)]) * 9 + .5, 0,
                        1) if flat else None
        paper_grain = grain[here % GRAINS]
        for channel in range(3):
            value = ground[channel]
            if flat:
                value = value + (_rgb(colours[flat])[channel] - value) * shade
            value = (value + (dots[channel] - value) * dotted) * paper_grain
            pixels[here[0]:here[-1] + 1, :wide, channel] = np.clip(value + .5, 0, 255).astype(np.uint8)
    pixels[..., 3] = 255
    yield None
    image = QImage(wide, high, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    paper = QImage(image)
    p = QPainter(paper)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    place = QTransform.fromScale(scale, scale) * QTransform.fromTranslate(-left, -top)
    p.fillPath(place.map(shape), QBrush(_tile(colours["rim"], "rim")))
    p.fillPath(place.map(printed), QBrush(picture))
    _light_up(p, QRectF(0, 0, wide, high), .6)
    _edge(p, place.map(shape), QRectF(0, 0, wide, high), scale)
    p.end()
    yield None
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.setOpacity(.7)
    area = _thrown(shape.boundingRect(), *COVER_SHADOW, (0., 0.))[1]
    p.drawImage(QRectF(area.x() * scale - left, area.y() * scale - top, area.width() * scale, area.height() * scale),
                cast(shape, shape.boundingRect(), *COVER_SHADOW, (0., 0.), scale))
    p.setOpacity(1.)
    p.drawImage(0, 0, paper)
    p.end()
    yield image


def _rgb(colour):
    return np.array((colour.blue(), colour.green(), colour.red()), np.float32)


def _shade(colour, opacity):
    value = QColor(colour)
    value.setAlphaF(max(0., min(1., opacity)))
    return value


def _light_up(p, box, strength):
    """Paper is never quite flat: the lamp runs down over it from the top left."""
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
    slope = QLinearGradient(box.topLeft(), box.bottomRight())
    for place, colour in ((0, QColor(255, 255, 255, round(34 * strength))), (.45, QColor(255, 255, 255, 0)),
                          (.55, QColor(0, 0, 0, 0)),
                          (1, QColor(0, 0, 0, round(62 * strength)))):
        slope.setColorAt(place, colour)
    p.fillRect(box, slope)


def _edge(p, shape, box, scale, strength=1.):
    """The paper has a thickness: its edges towards the lamp are bright, the others dark."""
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
    edge = QLinearGradient(box.topLeft(), box.bottomRight())
    for place, colour in ((0, QColor(255, 255, 255, round(170 * strength))),
                          (.42, QColor(255, 255, 255, round(70 * strength))),
                          (.58, QColor(0, 0, 0, 50)), (1, QColor(0, 0, 0, 130))):
        edge.setColorAt(place, colour)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(QBrush(edge), max(1.2, 2.2 * scale)))
    p.drawPath(shape)


def _crease(p, piece, box, scale):
    """Some pieces were folded once."""
    x, slant = box.width() * (.25 + .5 * chance(piece.seed * 5.1)), chance(piece.seed * 7.7) * .5 - .25
    reach = 60 * scale
    across = QLinearGradient(QPointF(x - reach, box.height() / 2 - reach * slant),
                             QPointF(x + reach, box.height() / 2 + reach * slant))
    for place, colour in ((.40, QColor(0, 0, 0, 0)), (.496, QColor(0, 0, 0, 40)), (.5, QColor(255, 255, 255, 90)),
                          (.512, QColor(255, 255, 255, 46)), (.62, QColor(255, 255, 255, 0))):
        across.setColorAt(place, colour)
    p.fillRect(box, across)


def print_piece(piece, colours, tile, scale):
    """Prints a piece already turned, on the shadow it throws when it lies flat, in a few stages so that no frame has
    to wait: yields None until the image, which covers piece.room."""
    scrap = piece.scrap
    left, top = math.floor(piece.room.left() * scale), math.floor(piece.room.top() * scale)
    wide, high = math.ceil(piece.room.right() * scale) - left, math.ceil(piece.room.bottom() * scale) - top
    image = QImage(max(1, wide), max(1, high), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    paper = QImage(image)
    box, large = QRectF(piece.box.left() * scale - left, piece.box.top() * scale - top, piece.box.width() * scale,
                        piece.box.height() * scale), \
        wide * high > 150_000
    size = piece.size * scale
    place = QTransform.fromScale(size, size) * QTransform().rotate(piece.angle) * QTransform.fromTranslate(-left, -top)
    shape = place.map(scrap.shape)

    def painter():
        p = QPainter(paper)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        return p
    p = painter()
    p.setBrushOrigin(round(piece.seed * 97) % GRAINS, round(piece.seed * 61) % GRAINS)
    p.fillPath(shape, QBrush(tile("rim" if scrap.face is not scrap.shape else scrap.stock)))
    if scrap.face is not scrap.shape:
        p.fillPath(place.map(scrap.face), QBrush(tile(scrap.stock)))
    dim = .45 if luminance(colours[scrap.stock]) < .05 else 1.        # dark paper gives little back
    _light_up(p, box, dim)
    if large:
        p.end()
        yield None
        p = painter()
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
    ink = readable(BLACK if scrap.ink == "black" else colours.get(scrap.ink, CREAM), colours[scrap.stock])
    if not scrap.print.isEmpty():
        letters = place.map(scrap.print)
        if scrap.second:
            p.fillPath(letters.translated(-2.1 * size, 1.8 * size), _shade(colours[scrap.second], .9))
        p.fillPath(letters, ink)
    elif scrap.written:
        layout, line = _layout(*scrap.written)
        p.save()
        p.setTransform(place, True)
        p.setPen(ink)
        layout.draw(p, QPointF(-line.naturalTextWidth() / 2, -line.height() / 2))
        p.restore()
    if large:
        p.end()
        yield None
        p = painter()
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
    if chance(piece.seed * 3.3) < .3 and wide > 150 * scale and high > 60 * scale:
        _crease(p, piece, box, scale)
    _edge(p, shape, box, scale, dim)
    p.end()
    if large:
        yield None
    _, _, reach, blur, dark = POSES[FLAT]
    reach, blur = reach * piece.height, blur * piece.height
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.setOpacity(dark)
    area = _thrown(piece.box, reach, blur, piece.curl)[1]
    p.drawImage(QRectF(area.x() * scale - left, area.y() * scale - top, area.width() * scale, area.height() * scale),
                cast(QTransform().rotate(piece.angle).scale(piece.size, piece.size).map(scrap.shape), piece.box, reach,
                     blur, piece.curl, scale))
    p.setOpacity(1.)
    p.drawImage(0, 0, paper)
    p.end()
    yield image


def _thrown(box, reach, blur, curl):
    """(from a piece to its shadow, the room that needs): where the paper curls up its shadow falls farther away."""
    lx, ly = LAMP[0] * reach, LAMP[1] * reach
    a, b = curl[0] / max(1., box.width() / 2), curl[1] / max(1., box.height() / 2)
    bent, pad = QTransform(1 + lx * a, ly * a, lx * b, 1 + ly * b, lx, ly), blur * 2.6 + 2
    return bent, bent.mapRect(box).adjusted(-pad, -pad, pad, pad)


def cast(shape, box, reach, blur, curl, scale):
    """The shadow this shape throws, small and soft, to be drawn over the room _thrown gives it."""
    bent, area = _thrown(box, reach, blur, curl)
    small = min(scale, max(.2, 1.5 / blur))
    wide, high = max(1, math.ceil(area.width() * small)), max(1, math.ceil(area.height() * small))
    flat = QImage(wide, high, QImage.Format.Format_Alpha8)
    flat.fill(0)
    p = QPainter(flat)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(small, small)
    p.translate(-area.topLeft())
    p.fillPath(bent.map(shape), QColor(0, 0, 0))
    p.end()
    row = flat.bytesPerLine()
    values = np.frombuffer(flat.constBits(), np.uint8).reshape(high, row)[:, :wide].astype(np.float32)
    image = QImage(wide, high, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    np.frombuffer(image.bits(), np.uint8).reshape(high, wide, 4)[..., 3] = _blurred(values, blur * small) + .5
    return image


def _blurred(values, radius):
    """One channel out of focus: what lies past its edges is empty."""
    reach = max(1, math.ceil(radius * 2.2))
    weights = np.exp(-(np.arange(-reach, reach + 1, dtype=np.float32) / radius) ** 2 / 2)
    weights /= weights.sum()
    for _ in range(2):
        padded = np.pad(values, ((reach, reach), (0, 0)))
        values = sum(weight * padded[k:k + values.shape[0]] for k, weight in enumerate(weights)).T
    return values


def lens(wide, high, colours):
    """The lamp's pool of light and the dark round it, to lay over the whole picture."""
    across, down = max(2, min(480, wide)), max(2, min(270, high))
    v, u = np.mgrid[0:down, 0:across].astype(np.float32)
    u, v = u / (across - 1), v / (down - 1)
    dark = np.clip((np.hypot((u - .44) / .62, (v - .40) / .60) - .62) / .72, 0, 1)
    dark = dark * dark * (3 - 2 * dark) * .9
    # Halo's own light glows on the outer few per cent of the window, so nothing there may be bright.
    beside, above = (np.clip(1 - np.minimum(at, 1 - at) / reach, 0, 1) ** 2 for at, reach in ((u, .12), (v, .16)))
    dark = 1 - (1 - dark) * (1 - .72 * beside) * (1 - .72 * above)
    glow = np.clip(1 - np.hypot((u - .3) / .5, (v - .2) / .55), 0, 1) ** 2 * .10 * (1 - dark)
    image = QImage(across, down, QImage.Format.Format_ARGB32_Premultiplied)
    pixels = np.frombuffer(image.bits(), np.uint8).reshape(down, across, 4)
    for channel, (shade, warm) in enumerate(zip(_rgb(deep(colours["main"], .004)), (205, 236, 255))):
        pixels[..., channel] = shade * dark + warm * glow
    pixels[..., 3] = np.clip((dark + glow) * 255 + .5, 0, 255)
    pixels[..., :3] = np.minimum(pixels[..., :3], pixels[..., 3:])
    return image.scaled(wide, high, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation) \
        .convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)


# --- the picture -------------------------------------------------------------------------

LOOKS = ("main", "table", "table", "cream", "black", "table", "other", "kraft", "table", "news")
BEDS = {"main": "main sheet", "other": "other sheet"}
STEPS = ((1, 0), (0, 1), (-1, 0), (0, -1))
QUIET_EVERY = 4                # one line in so many is small and plain, so that the others hit harder
TITLE = 2.2                    # seconds the title is held at least before the camera may leave it
AHEAD = .62                    # seconds: the picture opens up for words this long before they are sung
LOW = 320                      # a window lower than this many pixels shows one phrase at a time
CLOSE = 1.07                   # nearer than this the edges of the picture are out of focus
HELD = .7                      # a word sung this long gets a picture of its own
SWEPT = 4                      # photographs it takes a hand to clear the table
LATE = .025                    # seconds into a frame after which nothing is printed that can wait
FILLING = 9                    # at most so many more pieces of the cover are laid in a break
KEPT = 6                       # how many finished lines stay on the table
MEMORY = .42                   # the size they are kept at, as a share of the size they were filmed at
FOREVER = 10 ** 7              # a photograph taken after everything has landed
LARGEST = 700_000              # pixels in one printed piece
COARSE = .64                   # the cover is printed less finely than the words, by this share: a little out of focus
SHARPEST = 1.6                 # the most pixels to a table unit paper is printed at; a larger window enlarges it
NEAREST = 1.6                  # and how much closer than the whole line the camera ever comes


class Plate:
    """The table as one photograph, wider than the window, for the camera to move over until the next."""

    def __init__(self):
        self.image = QImage()
        self.left = self.top = 0
        self.scale = 1.
        self.state = self.work = None
        self.done, self.usual = 0, 8          # steps of the work, now and the last time
        self.due = 0.                         # the moment it has to be ready
        self.rough = False                    # something was not printed yet when this was taken

    def covers(self, view, w, h, scale):
        if self.image.isNull() or not .7 < scale / self.scale < 1.09:
            return False
        area = QRectF(self.left / self.scale, self.top / self.scale, self.image.width() / self.scale,
                      self.image.height() / self.scale)
        back = view.inverted()[0]
        return all(area.contains(back.map(QPointF(x, y))) for x in (0, w) for y in (0, h))

    def finish(self, steps=1000):
        while self.work is not None and steps > 0:
            steps -= 1
            self.done += 1
            if next(self.work, True):
                self.work, self.usual = None, self.done


@dataclass
class Shot:
    """What the camera is asked for at one moment."""
    index: int                     # the sheet it is on
    number: int                    # the photograph
    name: tuple                    # a new name is a new framing
    x: float
    y: float
    zoom: float                    # as a logarithm
    haste: float


class CutoutStage(Stage):
    """One lyric canvas's table."""

    def begin(self):
        self.sheets, self.order, self.takes, self.turns, self.fillings = [], None, [], [], {}
        self.plates = [Plate(), Plate()]
        self.lens = self.name = self.tint = None
        self.turn, self.on, self.laying, self.ink = False, 0, {}, None
        self.missing = self.idle = False
        self.stamps, self.jobs, self.spent, self.faces = {}, {}, 0, list(FACES)

    # Planning

    def _measure(self, f):
        """The window in the table's units, and a plan for this shape of window."""
        self.unit = min(f.w, f.h) / SHORT
        self.span = (f.w / self.unit, f.h / self.unit)
        self.made = min(SHARPEST, self.unit * f.dpr)
        order = (round(f.w / f.h, 3), f.floating)
        if order != self.order:
            self.order, self.fillings = order, {}
            self.laying.clear()
            self._plan()

    def _plan(self):
        """Where every line will be laid, on what, and how the picture gets there."""
        fw, fh = self.span
        room = (fw * SAFE[0], fh * (SAFE[2] - SAFE[1]))
        self.sheets = [Sheet(-1, 0., 0., *room, "table", "whip", -2, -99)]
        # Every line in parts; one that a line sung over it would hide is passed over.
        self.takes = [(part, k) for verse in self.script.verses for k, part in enumerate(parts(verse))]
        self.turns = [take.turn for take, _ in self.takes]
        for k in range(len(self.turns) - 2, -1, -1):
            self.turns[k] = min(self.turns[k], self.turns[k + 1])
        if self.turns and self.turns[0] < .9:
            self.sheets[0].first = -99
        x = y = 0.
        taken, looks = [(0., 0., *room)], 0
        if self.order[1]:
            # On the desktop there is no table: every phrase is laid in the same place, and taken away for the next.
            room = (fw * .93, fh * .8)
            self.sheets = [Sheet(-1, 0., 0., *room, "bare", "whip", self.sheets[0].first, -99)]
            self.sheets += [Sheet(v, 0., 0., *room, "bare", "whip", lands(verse.words[a].begin), 0, (a, b))
                            for v, (verse, _) in enumerate(self.takes) for a, b in verse.phrases]
            return
        for v, (verse, part) in enumerate(self.takes):
            count, line = len(verse.words), verse.number
            pace = (count - 1) / max(.2, verse.words[-1].begin - verse.begin)
            luck, before = Luck(line + 3 + part * .37), self.sheets[-1]
            first, free = lands(verse.begin), verse.begin - verse.turn
            quiet = line % QUIET_EVERY == 1 and 2 < count < 10 and not part
            size = (room[0] * .74, room[1] * .66) if quiet else room
            punch = -1 if quiet else self._held_word(verse)
            broken = v and verse.section != self.takes[v - 1][0].section
            if v == 0:
                way = "whip" if verse.turn > TITLE else "cut"        # the title is held long enough to be read
            elif broken or quiet or before.quiet:
                way = "whip" if free > .3 else "cut"
            elif free < .3:
                way = ("sheet", "cut")[(line + part) % 2]
            else:
                way = ("sheet", "whip", "sweep", "whip")[(line + part + int(luck() * 2)) % 4]
                way = {"sheet": "sweep", "sweep": "sheet"}.get(way, way) if way == before.way else way
            if way in ("whip", "cut"):
                look = "table" if quiet else LOOKS[(looks + 4 * bool(part)) % len(LOOKS)]
                x, y = self._spot(x, y, before, size, taken[-KEPT:], luck)
                taken.append((x, y, *size))
                comes = lands(verse.turn) - 1 if way == "whip" else first - 1
            elif way == "sheet":
                look = next(LOOKS[(looks + k) % len(LOOKS)] for k in range(len(LOOKS))
                            if LOOKS[(looks + k) % len(LOOKS)] not in ("table", before.look))
                comes = max(lands(verse.turn), first - 2)
            else:
                look, comes = before.look, max(lands(verse.turn), min(first - 1, lands(verse.turn) + 1))
            looks += way != "sweep" and not part
            self.sheets.append(Sheet(v, x, y, *size, look, way, first, comes, grows=count > 2 and pace < 4.8,
                                     quiet=quiet, punch=punch))

    def _spot(self, x, y, before, size, taken, luck):
        """A fresh place on the table beside the last line, near the ones before it and on top of none."""
        fw, fh = self.span
        middle = [sum(place[k] for place in taken) / len(taken) for k in (0, 1)]
        best, lowest = None, math.inf
        for dx, dy in STEPS:
            nx = x + dx * ((before.wide + size[0]) / 2 + fw * .17)
            ny = y + dy * ((before.high + size[1]) / 2 + fh * .34)
            crowded = sum(abs(nx - tx) * 2 < size[0] + tw and abs(ny - ty) * 2 < size[1] + th
                          for tx, ty, tw, th in taken)
            far = math.hypot((nx - middle[0]) / fw, (ny - middle[1]) / fh) + 9 * crowded + luck(0, .5)
            if far < lowest:
                best, lowest = (nx, ny), far
        return best

    def _filling(self, index):
        """Pieces of the cover laid one after another in the gaps of the table when the singing stops after this sheet,
        under everything: (first photograph, which, x, y, degrees, size)."""
        found = self.fillings.get(index)
        if found is not None:
            return found
        found = self.fillings[index] = []
        after = self.takes[index][0].section if index < len(self.takes) else None
        if index and self.takes[index - 1][0].section != after:
            fw, fh = self.span
            near = self.sheets[max(0, index - KEPT + 1):index + KEPT]
            boxes = [QRectF(s.x - s.wide / 2, s.y - s.high / 2, s.wide, s.high) for s in near]
            places = {(s.x, s.y) for s in near[:KEPT] if s in self.sheets[:index + 1]}
            x, y = (sum(place[k] for place in places) / len(places) for k in (0, 1))
            luck, first = Luck(index + 60), lands(self.takes[index - 1][0].finish) + 7
            spots = [(column, row) for column in range(-2, 3) for row in range(-2, 3)]
            for column, row in sorted(spots, key=lambda spot: math.hypot(*spot)):
                px, py = x + column * fw * .58 + luck(-60, 60), y + row * fh * .62 + luck(-50, 50)
                # Not under the middle of a line, nor where the next ones will be laid.
                wanted = any(box.contains(QPointF(px, py)) for box in boxes) or any(
                    box.adjusted(-330, -330, 330, 330).contains(QPointF(px, py)) for box in boxes[len(places):])
                if len(found) < FILLING and not wanted:
                    found.append((first + 4 * len(found), int(luck() * len(CHUNKS)), px, py, luck(-24, 24),
                                  luck(1.05, 1.4)))
        return found

    @staticmethod
    def _held_word(verse):
        """A word held so long that the picture may cut to it alone, if any."""
        ends = [word.begin for word in verse.words[1:]] + [verse.finish]
        spans = [end - word.begin for word, end in zip(verse.words, ends)]
        longest = max(range(len(spans)), key=lambda i: spans[i])
        return longest if longest > 1 and spans[longest] >= HELD and len(_plain(verse.words[longest].text)) > 1 else -1

    def words_of(self, sheet):
        if sheet.number >= 0:
            return self.takes[sheet.number][0].words[slice(*sheet.part)]
        title = re.sub(r"\s*[(\[].*?[)\]]", "", self.script.title) or self.script.title or "Halo"
        words = re.split(r"\s+[-–—]\s+", title)[0].split()[:12] or [title]
        return [SungWord(word, k / 6, (k + 1) / 6, ((len(word), 0.),)) for k, word in enumerate(words)]

    def _lay(self, sheet):
        """Compose a line now, or finish composing it."""
        for _ in self.laying.pop(id(sheet), None) or self._composing(sheet):
            pass

    def _composing(self, sheet):
        """Cut a line's words, lock them together and give each its photograph: a stage at a time, sheet.pieces last."""
        words = self.words_of(sheet)
        verse = self.takes[sheet.number][0] if sheet.number >= 0 else None
        text = " ".join(word.text for word in words)
        seed = sum(ord(ch) * (k % 7 + 1) for k, ch in enumerate(text)) % 9973 + .5
        luck, layout = Luck(seed), Luck(seed + (verse.repeat * 7.3 if verse else 0.))
        loud = [max(.62, value) for value in weights(words)] if sheet.quiet else weights(words)
        top = max(range(len(words)), key=lambda i: loud[i])
        options = []
        for cuts in self._options(words, loud, top, GROUNDS[sheet.look], luck, seed, sheet.quiet):
            options.append(cuts)
            yield
        rightwards = sum(unicodedata.bidirectional(ch) in ("R", "AL") for ch in text)
        backwards = rightwards * 2 > sum(ch.isalpha() for ch in text)
        owner = list(range(len(words)))                       # which word each thing to lay belongs to
        kind = line_symbol_kind(verse.text) if verse else "star"
        groups, pictured = self._groups(words, verse), -1
        said = next((i for i, word in enumerate(words) if symbol_kind(word.text) == kind), -1)
        roomy = 3 <= len(words) <= 9 and len(groups) == 1 and not sheet.quiet
        if roomy and kind != "star" and said >= 0 and luck() < .75:
            stock = luck.pick(GROUNDS[sheet.look][1])
            pictured = said + 1
            options.insert(pictured, [cut_picture(kind, stock, INKS[stock], "", seed)])
            owner.insert(pictured, said)
            loud.insert(pictured, luck(1., 1.5))
            groups = [(0, len(options))]
        share = [sum(len(words[owner[i]].text) ** .5 * loud[i] for i in range(a, b)) for a, b in groups]
        blocks = []
        for (a, b), part in zip(groups, share):
            best = (None, math.inf)
            for _ in range(5):
                best = lock(options[a:b], loud[a:b], sheet.wide, sheet.high * part / sum(share), layout, 24,
                            50. if len(words) < 14 else 42., best)
                yield
            cells = best[0]
            if backwards:
                cells = [(word, cut, -x - wide, y, wide, high) for word, cut, x, y, wide, high in cells]
            blocks.append([(word + a, *rest) for word, *rest in cells])
        heights = [max(c[3] + c[5] for c in block) - min(c[3] for c in block) for block in blocks]
        y, pieces = -sum(heights) / 2, []
        for block, high in zip(blocks, heights):
            for item, cut, cx, cy, cw, ch in block:
                word = owner[item]
                size = cw / cut.wide * (layout(.93, .99) if loud[item] > .6 else layout(.86, .97))
                slope = min(3.6, 700. / max(40., cw)) * (2.4 if item == pictured else 1.)
                angle = layout(-slope, slope)
                turned = QTransform().translate(cx + cw / 2, y + high / 2 + cy + ch / 2).rotate(angle).scale(size, size)
                if verse is None:
                    first = sheet.first + 2 * word + (word > 0)
                else:
                    first = lands(words[word].begin) + 2 * (item == pictured)
                for scrap in cut.scraps:
                    at = turned.map(QPointF(scrap.x, scrap.y))
                    pieces.append(Piece(scrap, -1 if item == pictured else word, at.x(), at.y(), size,
                                        angle + scrap.angle, first,
                                        seed + item * 1.7 + len(pieces) * .31, layout(.7, 1.5),
                                        (layout(-.5, .9), layout(-.5, .9))))
            y += high
        if verse is None and self.script.artist and not self.order[1]:
            pieces.append(self._artist(sheet, sum(heights), len(words)))
        for _ in clear(pieces):
            yield
        _nudge(pieces)
        yield
        sheet.boxes = []
        for i in range(len(words)):
            box = QRectF()
            for piece in pieces:
                if piece.word == i:
                    box = box.united(piece.box.translated(piece.x, piece.y))
            sheet.boxes.append(box)
        if sheet.punch != top:
            sheet.punch = -1
        for piece in pieces:
            piece.detail = self._detail(sheet, piece.word)
        yield
        self._ground(sheet, pieces, luck)
        self._underline(sheet, pieces, words, top, luck)
        sheet.pieces = pieces

    def _ground(self, sheet, pieces, luck):
        """What the words are laid on."""
        sheet.ground = None
        if sheet.look == "bare":
            sheet.chunks, sheet.bits = [], []
            return
        before = self.sheets[sheet.number]
        if sheet.way == "sweep":
            if before.pieces is None:
                self._lay(before)
            sheet.ground, sheet.creases = before.ground, before.creases
        elif sheet.look != "table":
            fw, fh = self.span
            wide, high = max(fw * .98, sheet.wide * 1.13), max(fh * .94, sheet.high * 1.24)
            cut = _polygon(snipped(QRectF(-wide / 2, -high / 2, wide, high), luck, 16.))
            sheet.ground = QTransform().rotate(luck(-2.2, 2.2)).map(cut)
            if luck() < .6:
                sheet.creases = (luck(.3, .4) if luck() < .5 else luck(.6, .7), luck(.44, .56))
        self._bed(sheet, pieces, luck)

    def _underline(self, sheet, pieces, words, top, luck):
        """Now and then the word that matters is underlined by hand, on its own paper."""
        piece = next((piece for piece in pieces if piece.word == top and piece.scrap.key[0] == "strip"), None)
        text = _plain(words[top].text)
        if piece is None or luck() > .7 or piece.scrap.print.isEmpty() or any(ch in "gjpqyQ,;" for ch in text):
            return
        letters, paper = piece.scrap.print.boundingRect(), piece.scrap.shape.boundingRect()
        gap = paper.bottom() - letters.bottom()
        if gap < 7:
            return
        y, points = letters.bottom() + gap * .46, []
        for k in range(15):
            t = k / 14
            points.append(QPointF(letters.left() + letters.width() * (t * 1.02 - .01),
                                  y + math.sin(t * 5 + luck(0, .5)) * gap * .07 - t * gap * .1))
        stock = piece.scrap.stock
        colour = next((name for name in ("main", "other") if name != stock), "main")
        sheet.stroke = (piece, piece.first + 3, points, gap * .42,
                        colour if stock in ("black", "cream", "news") else "cream")

    def _detail(self, sheet, word):
        """How close the camera will be when this word is laid."""
        if not 0 <= word < len(sheet.boxes):
            return 1.
        if word == sheet.punch:
            return max(1., self._fit(sheet.boxes[word], NEAREST))
        if sheet.grows:
            return max(1., self._fit(self._landed(sheet, word), NEAREST))
        return 1.

    def _artist(self, sheet, high, words):
        artist = self.script.artist[:60]
        cut = cut_strip(artist, "courier" if _has("courier", artist) else "plain", "cream", "black", "", 77.7, True)
        size = min(.62, self.span[0] * .6 / cut.wide)
        return Piece(cut.scraps[0], words, self.span[0] * SAFE[0] / 2 - cut.wide * size / 2 - 20,
                     high / 2 + cut.high * size * .75, size, -1.8,
                     sheet.first + 2 * words + 2, 4.4, 1., (.4, .6))

    def _groups(self, words, verse):
        """A long line in blocks of a few phrases."""
        if len(words) <= 8 or verse is None:
            return [(0, len(words))]
        groups = []
        for a, b in verse.phrases:
            for start in range(a, b, 8):
                end = min(b, start + 8)
                if groups and end - groups[-1][0] <= 8:
                    groups[-1] = (groups[-1][0], end)
                else:
                    groups.append((start, end))
        return groups

    def _options(self, words, loud, top, papers_here, luck, seed, quiet=False):
        """A few ways to cut every word. The song's colours are for one or two of them; the rest are plain paper."""
        plain, vivid, bare = papers_here
        if quiet:
            for i, word in enumerate(words):
                stock = vivid[0] if i == top else plain[0] if luck() < .7 else plain[1]
                yield self._cuts(word.text, min(.8, loud[i]), False, "quiet", stock, plain, (), luck, seed + i)
            return
        treatment = luck.pick(("bare", "letters", "loud", "round", "bare", "letters") if bare
                              else ("letters", "loud", "round"))
        accents, turn = 0, int(luck() * len(plain))
        for i, word in enumerate(words):
            turn += 1 + (luck() < .25)
            stock = plain[turn % len(plain)]
            if (i == top and treatment in ("loud", "round")) or (i != top and accents < 1 + len(words) // 7
                                                                 and luck() < .28):
                stock, accents = vivid[accents % len(vivid)], accents + 1
            yield self._cuts(word.text, loud[i], i == top, treatment, stock, plain + vivid[:1], bare, luck, seed + i)

    def _cuts(self, text, loud, top, treatment, stock, stocks, bare, luck, seed):
        text = _plain(text)
        simple = separable(text)

        def face(choices):
            for _ in range(5):
                choice = luck.pick(choices)
                if simple and _has(choice, text):
                    return choice
            return "plain"

        def said(face):
            if not simple:
                return text
            return text.upper() if luck() < CAPITALS.get(face, .12) else text.lower() if luck() < .3 else text

        if simple and top and treatment == "letters" and len(text) <= 10:
            return [cut_letters(text, stocks, INKS, seed + k) for k in range(2)]
        if bare and simple and len(text) <= 12 and (top and treatment == "bare" or not top and loud > .9
                                                    and luck() < .2):
            colour = luck.pick(bare)
            return [cut_bare(text.upper() if luck() < .75 else text,
                             face(("impact", "black", "segoe", "impact", "georgia")), colour, seed + k)
                    for k in range(3)]
        if len(text) > 14 and stackable(text):
            return [cut_rows(text.upper() if k and simple else text, face(("franklin", "narrow", "georgia")), stock,
                             INKS[stock], seed + k) for k in range(2)]
        result = []
        for k in range(3):
            chosen = face(QUIET if loud < .6 else LOUD if top else MIDDLE)
            word, ink, second = said(chosen), INKS[stock], ""
            if stock in ("cream", "news") and loud > .9 and luck() < .5:
                second = luck.pick(("main", "other"))
            if stock == "black" and luck() < .4 and treatment != "quiet":
                ink = luck.pick(("main", "other"))
            if simple and len(word) <= 14 and loud > .6 and (treatment == "round" and top or luck() < .25):
                result.append(cut_round(word, chosen, stock, ink, second, seed + k * .13))
            else:
                result.append(cut_strip(word, chosen, stock, ink, second, seed + k * .13, luck() < .34))
        return result

    def _bed(self, sheet, pieces, luck):
        """Pieces of the cover under the words, taped down here and there, and what the scissors left."""
        fw, fh = self.span
        allowed = [k for k, (paper, _, _) in enumerate(PRINTS) if paper != sheet.look]
        start, side = int(luck() * len(allowed)), 1 if luck() < .5 else -1
        # From the middle of the words: one piece behind them high on a side, one low on the other, one between.
        spots = ((-.31 * side, -.12), (.30 * side, .30), (-.08 * side, .52)) if sheet.look == "table" else ((.42 * side,
                                                                                                             -.30),
                                                                                                            (-.40
                                                                                                             * side,
                                                                                                             .42))
        bare = [piece.box.translated(piece.x, piece.y) for piece in pieces if piece.scrap.key[0] == "bare"]
        sheet.chunks, sheet.bits = [], []

        def free(shape):
            """Bare letters are read against plain paper only."""
            return not any(shape.intersects(box) for box in bare)

        if sheet.quiet:
            spots = ((.52 * side, .34),)
        for k in range(len(spots)):
            which = allowed[(start + k) % len(allowed)]
            sx, sy = spots[k]
            cx, cy = sx * max(sheet.wide, fw * .8) + luck(-30, 30), sy * max(sheet.high, fh * .8) + luck(-30, 30)
            angle, size, box = luck(-16, 16), luck(.92, 1.2), _chunk_shape(which)[0].boundingRect()
            for _ in range(5):
                place = QTransform().translate(cx, cy).rotate(angle).scale(size, size)
                if free(place.mapRect(box)):
                    break
                cx, cy = cx * 1.12 + (30 if cx > 0 else -30), cy * 1.25 + (45 if cy > 0 else -45)
            else:
                continue
            sheet.chunks.append((which, cx, cy, angle, size))
            if luck() < .6:
                corner = place.map(QPointF(box.width() * .36 * luck.pick((-1, 1)),
                                           box.height() * .4 * luck.pick((-1, 1))))
                tape = Piece(_slip(luck(95, 135), 34, "tape", luck(1, 99), 2.6), -1, corner.x(), corner.y(), 1.,
                             luck(-60, 60), -99, luck(1, 99), .35)
                sheet.bits.append(tape)
        for k in range(2 if sheet.quiet else 6):
            around, far = luck(0, math.tau), luck(.95, 1.25)
            x, y = math.cos(around) * fw * .47 * far, math.sin(around) * fh * .47 * far
            stock = luck.pick(GROUNDS[sheet.look][0] + GROUNDS[sheet.look][1])
            slip = Piece(_slip(luck(26, 90), luck(9, 34), stock, luck(1, 99)), -1, x, y, 1., luck(0, 360), -99,
                         luck(1, 99), .7)
            slip.settle()
            if free(slip.box.translated(x, y)):
                sheet.bits.append(slip)
        for bit in sheet.bits:
            bit.settle()

    # Filming

    def _landed(self, sheet, word, start=0):
        """The room taken by every word up to this one."""
        area = QRectF()
        for box in sheet.boxes[start:word + 1]:
            area = area.united(box)
        return area

    def _fit(self, area, most=1.):
        """How close the camera may be with all of this area in the safe part of the window."""
        fw, fh = self.span
        return min(most, fw * SAFE[0] / max(1., area.width()), fh * (SAFE[2] - SAFE[1]) / max(1., area.height()))

    def _shot(self, f, position, seconds):
        """Where the camera wants to be at this moment of the song."""
        number, index = held(position), bisect_right(self.turns, position)
        if index and self.sheets[index].way == "cut" and number < self.sheets[index].first:
            index -= 1
        sheet = self.sheets[index]
        if sheet.pieces is None:
            self._lay(sheet)
        fw, fh = self.span
        verse = self.takes[sheet.number][0] if sheet.number >= 0 else None
        whole = QRectF(-sheet.wide / 2, -sheet.high / 2, sheet.wide, sheet.high)
        area, most, name, haste = whole, 1., ("all", index), 7.5
        if verse:
            haste = verse.haste * (.5 + .5 * smooth((position - verse.turn) / .12)) if f.playing else 7.5
            words = verse.words
            now = max(0, sum(lands(word.begin) <= number for word in words) - 1)
            coming = max(now, sum(word.begin - max(position, verse.begin) < AHEAD for word in words) - 1)
            since = position - words[now].begin
            if self.script.rest(position) and not f.reduced:
                return self._above(index, number, seconds)
            if f.reduced:
                pass                                         # one framing that shows all of it
            elif now == sheet.punch:
                if since < 1.05:
                    area, most, name = sheet.boxes[now], NEAREST, ("punch", index)
                else:
                    name, haste = ("eased", index), 2.4
            elif not sheet.quiet and now + 1 < len(words):
                start = next((a for a, b in verse.phrases if a <= now < b), 0)
                last = coming if sheet.grows else next((b for a, b in verse.phrases if a <= coming < b), len(words)) - 1
                area, most = self._landed(sheet, last, start if f.h < LOW else 0), NEAREST
                haste = max(haste if now == 0 else 0., 6.4)
        zoom = self._fit(area, most)
        if sheet.quiet:
            zoom *= 1 + .07 * smooth((position - verse.begin) / 5)
        middle, level = area.center(), .5 - (SAFE[1] + SAFE[2]) / 2
        # A little of what is laid already, or will be, shows on the side it lies on.
        room = (fw * SAFE[0] / zoom - area.width()) / 2, (fh * (SAFE[2] - SAFE[1]) / zoom - area.height()) / 2
        x = middle.x() - max(-room[0] * .5, min(room[0] * .5, middle.x() * .3))
        y = middle.y() - max(-room[1] * .6, min(room[1] * .6, middle.y() * .3))
        return Shot(index, number, name, sheet.x + x, sheet.y + y + level * fh / zoom, math.log(zoom), haste)

    def _above(self, index, number, seconds):
        """A break: the camera rises and drifts over everything laid so far."""
        fw, fh = self.span
        places = {(sheet.x, sheet.y) for sheet in self.sheets[max(0, index - KEPT + 1):index + 1]}
        x, y = (sum(place[k] for place in places) / len(places) for k in (0, 1))
        spread = max(1.6, *(abs(px - x) * 2 / fw + .8 for px, _ in places),
                     *(abs(py - y) * 2 / fh + .8 for _, py in places))
        zoom = max(.42, min(.6, 1 / spread))
        x += math.sin(seconds * .17) * fw * .15
        y += math.cos(seconds * .13) * fh * .14
        return Shot(index, number, ("above", index), x, y, math.log(zoom), 1.7)

    def shoot(self, p, f):
        try:
            self._film(p, f)
        finally:
            self.ink = None        # a window's painter must not outlive its paint event: that ends the whole program

    def _film(self, p, f):
        if f.w < 2 or f.h < 2:
            return
        began = self.began = time.perf_counter()
        self._measure(f)
        self.colours = papers(*(colour.name() for colour in self.dye.take((f.main, f.other))))
        tint = tuple(colour.rgb() for colour in self.dye.pair)
        if tint != self.tint:
            self.jobs.clear()
        self.tint, self.cover, self.spent = tint, f.cover, 0
        if f.floating:
            self._desktop(p, f)
            self._chores(self.on, began, f)
            return
        shot, camera = self._shot(f, f.position, f.seconds), self.camera
        if f.cut or not camera.placed or self._cuts_to(shot):
            camera.place(shot.x, shot.y, shot.zoom, camera.roll)
        else:
            camera.glide(shot.x, shot.y, shot.zoom, f.elapsed, shot.haste)
        self.name, self.number = shot.name, shot.number
        scale = self._scale(f, camera, f.seconds)
        self.lean(f, shot.index, shot.name[0] == "above", -camera.vx * scale / f.w)
        view = self.view = camera.view(f.w, f.h, scale)
        travel = (0., 0.) if f.reduced or self._reading(f, shot) else smear(-camera.vx * scale, -camera.vy * scale, f.w)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        plate = None if any(travel) else self._plate(f, shot, view, scale)
        if plate is None:
            self._whip(p, f, shot, scale, travel)
        else:
            p.save()
            p.setTransform(view, True)
            p.scale(1 / plate.scale, 1 / plate.scale)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            p.drawImage(QPointF(plate.left, plate.top), plate.image)
            p.restore()
        self._light(p, f, shot.number)
        sheet = self.sheets[shot.index]
        if sheet.number >= 0:
            for box in sheet.boxes:
                self.hit(box, self.takes[sheet.number][0].line, QTransform.fromTranslate(sheet.x, sheet.y) * view)
        self._prepare(f, shot)
        if plate is not None:
            self._chores(shot.index, began, f)

    def _desktop(self, p, f):
        """Only the paper words of the phrase being sung, with their shadows and nothing behind them."""
        number, sheets = held(f.position), self.sheets
        self.on, self.number = max(0, sum(sheet.first <= number for sheet in sheets) - 1), number
        rest = self.script.rest(f.position)
        if self.on and rest or not self.on and bisect_right(self.turns, f.position):
            return
        sheet = sheets[self.on]
        if sheet.pieces is None:
            self._lay(sheet)
        self.lean(f, self.on)
        s = self.unit
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.translate(f.w / 2, f.h / 2)
        p.rotate(self.camera.roll)
        self.ink = p
        for _ in self._paint_sheet(sheet, 0., 0., s, number, None, True, not f.reduced):
            pass
        p.restore()
        if sheet.number >= 0:
            for box in sheet.boxes:
                self.hit(box, self.takes[sheet.number][0].line,
                         QTransform().translate(f.w / 2, f.h / 2).rotate(self.camera.roll).scale(s, s))

    def _reading(self, f, shot):
        """Whether the camera is only following the words of a line: they stay sharp."""
        sheet = self.sheets[shot.index]
        return (sheet.number >= 0 and shot.name[0] == "all" and shot.number > sheet.first + 2
                and not self.script.rest(f.position))

    def _cuts_to(self, shot):
        """Whether this framing is reached by a cut, with no move between."""
        if self.name is None or shot.name == self.name:
            return False
        if shot.name[1] != self.name[1]:
            return self.sheets[shot.index].way == "cut"
        return "punch" in (shot.name[0], self.name[0]) and shot.name[0] != "eased"

    def _scale(self, f, camera, seconds):
        return self.unit * math.exp(camera.zoom) * (1. if f.reduced else breath(seconds))

    def _whip(self, p, f, shot, scale, travel):
        camera, lean = self.camera, abs(math.sin(math.radians(self.camera.roll)))
        over = (math.ceil(f.h / 2 * lean), math.ceil(f.w / 2 * lean))

        def paint(ink, share, margin):
            area = QRectF(-margin, -margin, f.w + 2 * margin, f.h + 2 * margin)
            for _ in self._scene(ink, camera.x - f.w / 2 / scale, camera.y - f.h / 2 / scale, scale, area, shot.index,
                                 shot.number, f, False):
                pass
        p.save()
        p.translate(f.w / 2, f.h / 2)
        p.rotate(camera.roll)
        p.translate(-f.w / 2, -f.h / 2)
        shutter(p, f.w, f.h, f.dpr, travel, paint, over)
        p.restore()

    def _light(self, p, f, number):
        size = (round(f.w * f.dpr), round(f.h * f.dpr))
        if self.lens is None or self.lens[0] != (size, self.tint):
            image = lens(*size, self.colours)
            image.setDevicePixelRatio(f.dpr)
            self.lens = ((size, self.tint), image)
        flicker = 0. if f.reduced else .035 * chance(number * .77)
        p.save()
        p.setOpacity(max(0., 1. - flicker - .10 * f.energy))
        p.drawImage(QPointF(0, 0), self.lens[1])
        p.restore()

    # Photographs

    def _state(self, f, index, number):
        """What a photograph shows, as far as it can change: (the sheet, how many pieces have landed, which it is)."""
        sheet = self.sheets[index]
        landed = sum(number >= piece.first for piece in sheet.pieces)
        if f.reduced:
            return index, landed, FOREVER
        busy = (number - sheet.comes <= SWEPT or any(0 <= number - piece.first < 3 for piece in sheet.pieces)
                or sheet.stroke and 0 <= number - sheet.stroke[1] < 3)
        return index, landed, number if busy else number - number % 2        # paper that only trembles is held for two

    def _plate(self, f, shot, view, scale):
        """The photograph for this moment: the one being shown, the one prepared, or one taken now. None while the
        camera is coming to rest after a whip and there was no time to take one."""
        state = self._state(f, shot.index, shot.number)
        for plate in self.plates:
            if plate.state == state and plate.covers(view, f.w, f.h, scale) and not (
                    plate.rough and self.idle and (f.reduced or not f.playing)):
                if plate is not self.plates[0]:
                    self.plates.reverse()
                plate.finish()
                return plate
        if f.playing and not f.cut and self.plates[0].state is not None:
            return None
        self._take(self.plates[1], f, shot.index, shot.number, self.camera, scale)
        self.plates.reverse()
        self.plates[0].finish()
        return self.plates[0]

    def _take(self, plate, f, index, number, camera, scale):
        """Begin a photograph with the camera there."""
        s = scale * f.dpr
        lean = math.radians(abs(camera.roll))
        wide, high = f.w * math.cos(lean) + f.h * math.sin(lean), f.h * math.cos(lean) + f.w * math.sin(lean)
        s = min(s, SHARPEST * max(1., math.exp(camera.zoom)))
        if abs(math.log(s / self.made)) < .05:
            s = self.made
        size = (math.ceil(wide / scale * s * 1.14) + 8, math.ceil(high / scale * s * 1.14) + 8)
        plate.left, plate.top, plate.scale = round(camera.x * s - size[0] / 2), round(camera.y * s - size[1] / 2), s
        if (plate.image.width(), plate.image.height()) != size:
            plate.image = QImage(*size, QImage.Format.Format_RGB32)
        plate.state, plate.done, plate.rough = self._state(f, index, number), 0, False
        plate.work = self._photograph(plate, f, index, number if f.reduced else plate.state[2], math.exp(camera.zoom))

    def _photograph(self, plate, f, index, number, zoom):
        area = QRectF(0, 0, plate.image.width(), plate.image.height())
        scene = None
        while True:
            ink = QPainter(plate.image)
            ink.setRenderHint(QPainter.RenderHint.Antialiasing)
            ink.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            if scene is None:
                scene = self._scene(ink, plate.left / plate.scale, plate.top / plate.scale, plate.scale, area, index,
                                    number, f, True)
            self.ink = ink
            over = next(scene, True)
            ink.end()
            if over:
                break
            yield False
        plate.rough, self.missing = self.missing, False
        if not f.reduced and zoom > CLOSE:
            yield from self._focus(plate, zoom)
        yield True

    def _focus(self, plate, zoom):
        """A lens this close is sharp only in the middle: the edges of the photograph go soft, more the closer it is."""
        image = plate.image
        wide, high = max(2, round(image.width() / 9)), max(2, round(image.height() / 9))
        small = image.scaled(wide, high, Qt.AspectRatioMode.IgnoreAspectRatio,
                             Qt.TransformationMode.SmoothTransformation) \
            .convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        yield False
        small = soften(small, .8 + 1.2 * max(0., zoom - 1.)).scaled(wide, high)
        pixels = np.frombuffer(small.bits(), np.uint8).reshape(high, small.bytesPerLine())[:, :wide * 4].reshape(high,
                                                                                                                 wide,
                                                                                                                 4)
        v, u = np.ogrid[-1:1:high * 1j, -1:1:wide * 1j]
        level = 1.08 - .42 * min(1., max(0., zoom - .9) * 1.4)          # how far out the picture stays sharp
        mask = np.clip((np.sqrt(u * u + (v + .1) ** 2 * .9) - level) / .42, 0, 1).astype(np.float32)
        mask = mask * mask * (3 - 2 * mask)
        pixels[:] = pixels * mask[..., None] + .5
        yield False
        ink = QPainter(image)
        ink.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        half = (image.width() * level * .33, image.height() * level * .33)
        middle = QRegion(round(image.width() / 2 - half[0]), round(image.height() / 2 - half[1]), round(half[0] * 2),
                         round(half[1] * 2))
        ink.setClipRegion(QRegion(image.rect()) - middle)
        ink.drawImage(QRectF(image.rect()), small)
        ink.end()

    def _prepare(self, f, shot):
        """While this photograph is shown, take the next different one, a little in every frame."""
        if not f.playing or f.reduced:
            return
        shown, plate = self.plates
        if plate.work is None or plate.due <= f.position:
            for number in (shot.number + 1, shot.number + 2):
                flip = number / TWELVES
                ahead = flip - f.position
                after = self._shot(f, flip + 1e-4, f.seconds + ahead)
                camera, state = copy.copy(self.camera), self._state(f, after.index, after.number)
                if self._cuts_to(after):
                    camera.place(after.x, after.y, after.zoom, camera.roll)
                else:
                    camera.glide(after.x, after.y, after.zoom, ahead + .5 / TWELVES, after.haste)
                scale = self._scale(f, camera, f.seconds + ahead)
                if any(smear(camera.vx * scale, camera.vy * scale, f.w)) and not self._reading(f, after):
                    return                                   # still in a whip: there is no photograph to show
                view = camera.view(f.w, f.h, scale)
                if not any(known.state == state and known.covers(view, f.w, f.h, scale) for known in (shown, plate)):
                    self._take(plate, f, after.index, after.number, camera, scale)
                    plate.due = flip
                    break
        if plate.work is not None:
            left = max(1., (plate.due - f.position) / max(f.elapsed, 1 / 200))
            plate.finish(math.ceil(max(1, plate.usual - plate.done) / left))

    def _chores(self, index, began, f):
        """What will be needed soon, printed while nothing hurries: something every other frame, more in a quick one."""
        self.turn = not self.turn
        while self.turn or (time.perf_counter() - began) * 1000 < (4. if f.playing else 12.):
            self.turn = False
            self.idle = not self._chore(index, f.floating)
            if self.idle:
                return

    def _chore(self, now, floating):
        """One small piece of work ahead of time: whether there was any."""
        for key, job in self.jobs.items():
            image = next(job)
            if image is not None:
                del self.jobs[key]
                self._keep(key, image)
            return True
        if self.faces:
            outline("Halo", self.faces.pop())                # a face takes a while to load the first time
            return True
        for index in (now, now + 1):
            if index >= len(self.sheets):
                continue
            sheet = self.sheets[index]
            if sheet.pieces is None:
                work = self.laying.setdefault(id(sheet), self._composing(sheet))
                if next(work, True):
                    del self.laying[id(sheet)]
                return True
            for which, *_ in sheet.chunks:
                if self._chunk(which) is None and self.jobs:
                    return True
            for piece in sheet.pieces + sheet.bits:
                if self._sprites(piece, self._detail_of(piece), False):
                    return True
        done = self.sheets[now].pieces and self.number >= max(piece.first for piece in self.sheets[now].pieces) + 3
        for index in range(now - (not done), max(-1, now - KEPT), -1):
            if not floating and not self._fresh(("memory", index)):
                self.jobs["memory", index] = self._memory(index)
                return True
        return False

    # What is kept

    def _fresh(self, key):
        return key in self.store and self.stamps.get(key) == self.tint

    def _keep(self, key, image):
        old = self.store.items.pop(key, None)
        if old is not None:
            self.store.pixels -= old.width() * old.height()
        self.stamps[key] = self.tint
        return self.store.get(key, lambda: image)

    def _kept(self, key, make):
        """The print for this key. While a new song's colours glide in, the old one will do until there is time."""
        if self._fresh(key) or (key in self.store and self.spent >= 2):
            return self.store.get(key, make)
        self.spent += 1
        return self._keep(key, make())

    def _paper(self, stock):
        return self._kept(("tile", stock), lambda: _tile(self.colours[stock], stock))

    def _chunk(self, which):
        """A piece of the cover, or None while it is still being printed."""
        key = ("chunk", which, round(self.made, 3), self.cover.cacheKey())
        if not self._fresh(key) and key not in self.jobs:
            self.jobs[key] = print_chunk(which, self.cover, self.colours, self.made * COARSE)
            if self.made < .5:                               # small prints are done at once
                self._keep(key, [image for image in self.jobs.pop(key) if image is not None][-1])
        return self.store.get(key, QImage) if key in self.store else None

    def _detail_of(self, piece):
        """How many pixels to a table unit this piece is printed at: a very large one less finely."""
        area = max(1., piece.box.width() * piece.box.height())
        return round(min(self.made * piece.detail, max(self.made, math.sqrt(LARGEST / area))), 3)

    @staticmethod
    def _key(piece, detail):
        return piece.scrap.key, round(piece.size, 3), round(piece.angle, 2), detail

    def _sprites(self, piece, detail, now=True, lifted=True):
        """Print this piece, and the shadow it throws when lifted, if they are not: whether there was anything to do."""
        key, busy = self._key(piece, detail), False
        if ("shadow", *key) not in self.store and piece.first > -90 and lifted:
            _, _, reach, blur, _ = POSES[LIFTED]
            shape = QTransform().rotate(piece.angle).scale(piece.size, piece.size).map(piece.scrap.shape)
            self.store.get(("shadow", *key), lambda: cast(shape, piece.box, reach * piece.height, blur * piece.height,
                                                          piece.curl, detail))
            busy = True
        name = ("piece", *key)
        if self._fresh(name) or now and name in self.store and self.spent >= 2:
            return busy
        job = self.jobs.pop(name, None) or print_piece(piece, self.colours, self._paper, detail)
        if now:
            self.spent += 1
            self._keep(name, next(image for image in job if image is not None))
        else:
            self.jobs[name] = job
        return True

    def _memory(self, index):
        """A finished line as one small picture, for the wide shots, a few pieces at a time: None until the image."""
        sheet = self.sheets[index]
        if sheet.pieces is None:
            self._lay(sheet)
        s = self.made * MEMORY * min(1., 1.2 * self.span[0] / sheet.wide)
        wide, high = sheet.wide + 440, sheet.high + 400
        image = QImage(max(1, round(wide * s)), max(1, round(high * s)), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        steps, over = None, False
        while not over:
            ink = QPainter(image)
            ink.setRenderHint(QPainter.RenderHint.Antialiasing)
            ink.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            before, self.ink = self.ink, ink
            steps = steps or self._paint_sheet(sheet, sheet.x - wide / 2, sheet.y - high / 2, s, FOREVER, None, True,
                                               False)
            over = next(steps, True)
            ink.end()
            self.ink = before
            yield None
        yield image

    # Painting

    def _scene(self, ink, left, top, s, area, index, number, f, exact):
        """Everything on the table from the bottom up, a step at a time, on self.ink. (left, top) is at the painter's
        corner and s pixels are a unit; exact is a picture in device pixels."""
        self.ink = ink
        self._cover_with("table", area, left * s, top * s, 1. if exact else s / self.made)
        yield False
        seen = QRectF(left + area.x() / s, top + area.y() / s, area.width() / s, area.height() / s)
        for k in range(max(0, index - 2), index + 1):
            for first, which, x, y, angle, size in self._filling(k):
                if number >= first:
                    lifted = .07 * (number == first and not f.reduced)
                    self._paint_chunk(which, (x - left) * s, (y - top) * s, angle + lifted * 60, size * (1 + lifted), s)
                    yield False
        for k in range(max(0, index - KEPT + 1), index + 1):
            sheet, follower = self.sheets[k], self.sheets[k + 1] if k < index else None
            swept = follower is not None and follower.way == "sweep"
            if swept and number >= follower.comes + SWEPT:
                continue
            if not QRectF(sheet.x - sheet.wide / 2 - 220, sheet.y - sheet.high / 2 - 200, sheet.wide + 440,
                          sheet.high + 400).intersects(seen):
                continue
            # The line just left stays sharp until the next one begins.
            leaving = k == index - 1 and exact and number < self.sheets[index].first
            key = ("memory", k)
            if k < index and not swept and not leaving and key in self.store:
                wide, high = sheet.wide + 440, sheet.high + 400
                self.ink.drawImage(QRectF((sheet.x - wide / 2 - left) * s, (sheet.y - high / 2 - top) * s, wide * s,
                                          high * s), self.store.get(key, QImage))
                yield False
                continue
            if k < index - 1:
                self.missing = True                          # its small picture is still being made
                continue
            if sheet.pieces is None:
                self.missing = True
                continue
            yield from self._paint_sheet(sheet, left, top, s, number, follower if swept else None, exact, not f.reduced)

    def _cover_with(self, stock, area, x, y, grown):
        """Fill an area with paper whose grain lies still on the table."""
        brush = QBrush(self._paper(stock))
        self.ink.fillRect(area, self._still(brush, x, y, grown))

    @staticmethod
    def _still(brush, x, y, grown):
        step = GRAINS * grown
        brush.setTransform(QTransform.fromScale(grown, grown)
                           * QTransform.fromTranslate(-round(x % step), -round(y % step)))
        return brush

    def _paint_sheet(self, sheet, left, top, s, number, sweeper, exact, alive=True):
        since = number - sheet.comes
        if since < 0:
            return
        gone = max(0, number - sweeper.comes + 1) if sweeper else 0
        if sheet.ground is not None and (sheet.way != "sweep" or since >= SWEPT or not alive):
            self._paint_ground(sheet, left, top, s, 1 if sheet.way == "sheet" and since == 0 and alive else 0, exact)
            yield False
        laid = since >= 1 or sheet.way not in ("sheet", "sweep") or not alive
        for k, (which, cx, cy, angle, size) in enumerate(sheet.chunks if laid else ()):
            dx, dy, turn = self._stirred(sheet, k, number) if alive else (0., 0., 0.)
            self._paint_chunk(which, (sheet.x + cx + dx - gone * (1.4 + .3 * k) * 160 - left) * s,
                              (sheet.y + cy + dy - top) * s, angle + turn, size, s)
            yield False
        for bit in sheet.bits if laid else ():
            done = self._fresh(("piece", *self._key(bit, self._detail_of(bit))))
            if not done and time.perf_counter() - self.began > LATE:
                self.missing = True                          # tape and offcuts can wait for the next one
                continue
            self._paint_piece(bit, sheet, left, top, s, number, gone, False)
        yield False
        for k, piece in enumerate(sheet.pieces):
            if number >= piece.first:
                self._paint_piece(piece, sheet, left, top, s, number, gone, alive)
                if sheet.stroke and sheet.stroke[0] is piece and not gone:
                    self._paint_stroke(sheet, left, top, s, number, alive)
                if k % 3 == 2:
                    yield False
        yield False

    def _stirred(self, sheet, k, number):
        """Where a piece of the cover has got to: it trembles, and in a break one or another shifts by itself."""
        step = (number + k * 3) // 6
        dx, dy, turn = (chance(k * 7.1 + step * n) * 1.6 - .8 for n in (1.3, 2.1, .7))
        idle = number - sheet.pieces[-1].first - 14
        if idle > 0:
            hops = (idle // 9 + len(sheet.chunks) - 1 - k) // max(1, len(sheet.chunks))
            for hop in range(max(0, hops - 12), hops):
                dx += chance(k * 3.3 + hop * 5.9) * 26 - 13
                dy += chance(k * 4.7 + hop * 3.1) * 26 - 13
                turn += chance(k * 1.9 + hop * 7.7) * 5 - 2.5
        return dx, dy, turn * .5

    def _paint_stroke(self, sheet, left, top, s, number, alive):
        """The line under a word, drawn in three goes."""
        piece, first, points, width, colour = sheet.stroke
        shown = min(1., (number - first + 1) / 3) if alive else 1.
        if shown <= 0:
            return
        x, y, turn, *_ = self.pose(piece, number, alive)
        ink = self.ink
        ink.save()
        ink.translate((sheet.x + x - left) * s, (sheet.y + y - top) * s)
        ink.rotate(piece.angle + turn)
        ink.scale(piece.size * s, piece.size * s)
        points = points[:max(2, round(len(points) * shown))]
        upper = [QPointF(q.x(), q.y() - width * (.34 + .16 * chance(k * 1.7 + piece.seed))) for k,
                 q in enumerate(points)]
        lower = [QPointF(q.x(), q.y() + width * (.30 + .2 * chance(k * 2.3 + piece.seed))) for k,
                 q in enumerate(points)]
        ink.setPen(Qt.PenStyle.NoPen)
        ink.setBrush(self.colours[colour])
        ink.drawPolygon(QPolygonF(upper + lower[::-1]))
        ink.restore()

    def _paint_ground(self, sheet, left, top, s, lifted, exact):
        ink = self.ink
        ink.save()
        ink.translate(round((sheet.x - left) * s), round((sheet.y - top) * s))
        turned = QTransform().rotate(2.4 * lifted).scale(s * (1 + .07 * lifted), s * (1 + .07 * lifted))
        shape = turned.map(sheet.ground)
        ink.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        corners = [q for polygon in shape.toSubpathPolygons() for q in polygon]
        ink.setPen(Qt.PenStyle.NoPen)
        for k in range(4):
            off = QPointF(LAMP[0], LAMP[1]) * (3 + 15 * lifted) * (k + 1) * s
            ink.setBrush(QColor(4, 3, 8, 62 - 13 * k))
            for a, b in zip(corners, corners[1:]):
                if (b.x() - a.x()) * off.y() - (b.y() - a.y()) * off.x() < 0:        # only the edges away from the lamp
                    ink.drawPolygon(QPolygonF([a, b, b + off, a + off]))
        ink.fillPath(shape, self._still(QBrush(self._paper(BEDS.get(sheet.look, sheet.look))), 0, 0,
                                        1. if exact else s / self.made))
        self._paint_creases(ink, sheet, turned, s)
        ink.setRenderHint(QPainter.RenderHint.Antialiasing)
        ink.setPen(QPen(QColor(255, 255, 255, 84), max(1., 1.7 * s)))
        for a, b in zip(corners, corners[1:]):
            ink.drawLine(a, b)
        ink.restore()

    def _paint_creases(self, ink, sheet, turned, s):
        """A sheet that was folded in four keeps the lines."""
        if not sheet.creases:
            return
        box = sheet.ground.boundingRect()
        for share, across in zip(sheet.creases, (False, True)):
            at = (box.y() + box.height() * share) if across else (box.x() + box.width() * share)
            long = (box.x() + 14, box.right() - 14) if across else (box.y() + 14, box.bottom() - 14)
            def line(off):
                return turned.map(QPointF(long[0], at + off) if across else QPointF(at + off, long[0])), \
                    turned.map(QPointF(long[1], at + off) if across else QPointF(at + off, long[1]))
            for off, wide, colour in ((-7, 14, QColor(0, 0, 0, 13)), (-3, 6, QColor(0, 0, 0, 20)),
                                      (0, 1.6, QColor(255, 255, 255, 74)),
                                      (5, 9, QColor(255, 255, 255, 20))):
                ink.setPen(QPen(colour, max(1., wide * s), Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
                ink.drawLine(*line(off))

    def _paint_chunk(self, which, x, y, angle, size, s):
        image, ink = self._chunk(which), self.ink
        if image is None:
            self.missing = True
            return
        room, detail = _chunk_room(which), self.made * COARSE
        ink.save()
        ink.translate(x, y)
        ink.rotate(angle)
        ink.scale(size * s / detail, size * s / detail)
        ink.drawImage(QPointF(math.floor(room.left() * detail), math.floor(room.top() * detail)), image)
        ink.restore()

    def pose(self, piece, number, alive=True):
        """How a piece lies in one photograph: (x, y, degrees more, larger by, its pose), or None before its word."""
        age = number - piece.first
        if age < 0:
            return None
        x, y, turn, kind = piece.x, piece.y, 0., FLAT if age > 1 or not alive else (LIFTED, NEAR)[age]
        side = 1 if chance(piece.seed) < .5 else -1
        grown, turned, *_ = POSES[kind]
        # A large piece is lifted no higher than a small one.
        grown, turned = min(grown, 26 / max(1., piece.box.width())), turned * side * min(1.,
                                                                                         170
                                                                                         / max(1., piece.box.width()))
        if kind == LIFTED:
            return x + 7, y + 6, turned, grown, kind
        for moment, dx, dy, degrees in piece.nudges:
            if number >= moment:
                x, y, turn = x + dx, y + dy, turn + degrees
        if kind == FLAT and alive:
            wait = 2 + int(chance(piece.seed * 2.7) * 2)
            step = (number + int(chance(piece.seed) * wait)) // wait
            x += (chance(piece.seed + step * 1.31) - .5) * 1.6
            y += (chance(piece.seed + step * 2.17) - .5) * 1.6
            turn += (chance(piece.seed + step * .73) - .5) * .8
        return x, y, turn + turned, grown, kind

    def _paint_piece(self, piece, sheet, left, top, s, number, gone, alive):
        x, y, turn, grown, kind = self.pose(piece, number, alive)
        if gone:
            x -= gone * (150 + 60 * gone) * (1 + .3 * chance(piece.seed * 9))
            turn -= gone * 7 * chance(piece.seed * 4)
        detail, ink = self._detail_of(piece), self.ink
        key, image = self._key(piece, detail), None
        if number == FOREVER and not self._fresh(("piece", *key)):
            detail = s                                       # small, and only for this picture
            image = next(image for image in print_piece(piece, self.colours, self._paper, detail) if image is not None)
        else:
            self._sprites(piece, detail, lifted=kind != FLAT)
            image = self.store.get(("piece", *key), QImage)
        ink.save()
        ink.translate((sheet.x + x - left) * s, (sheet.y + y - top) * s)
        ink.rotate(turn)
        ink.scale((1 + grown) * s, (1 + grown) * s)
        if kind != FLAT:
            _, _, reach, blur, dark = POSES[LIFTED]
            area = _thrown(piece.box, reach * piece.height, blur * piece.height, piece.curl)[1]
            if kind == NEAR:
                area.translate(-LAMP[0] * reach * .62, -LAMP[1] * reach * .62)
                dark = POSES[NEAR][4]
            ink.setOpacity(dark)
            ink.drawImage(area, self.store.get(("shadow", *key), QImage))
        ink.setOpacity(.84 if piece.scrap.stock == "tape" else 1.)
        ink.scale(1 / detail, 1 / detail)
        ink.drawImage(QPointF(math.floor(piece.room.left() * detail), math.floor(piece.room.top() * detail)),
                      image)
        ink.restore()


# --- keeping every letter in sight -------------------------------------------------------

def printed(piece, room=0.):
    """The letters' own room on the table, and this much round it: what no later paper may cover."""
    scrap, room = piece.scrap, room / piece.size
    box = (scrap.shape if scrap.print.isEmpty() and not scrap.written else scrap.print if not scrap.written
           else scrap.face).boundingRect()
    box.adjust(-room, -room, room, room)
    return piece.place().map(_polygon([box.topLeft(), box.topRight(), box.bottomRight(), box.bottomLeft()]))


def clear(pieces):
    """Shrink and straighten later pieces until none of them hides a letter."""
    for _ in range(12):
        clean = True
        for j, later in enumerate(pieces):
            paper = later.place().map(later.scrap.shape)
            around = paper.boundingRect()
            for earlier in pieces[:j]:
                if earlier.word == later.word and later.scrap.key[0] == "bare":
                    continue
                letters = printed(earlier, 2.5)
                if letters.boundingRect().intersects(around) and paper.intersects(letters):
                    later.size *= .965
                    later.angle *= .7
                    if earlier.word != later.word:
                        earlier.size *= .985
                        earlier.angle *= .85
                    clean = False
                    break
        if clean:
            break
        yield
    for piece in pieces:
        piece.settle()


def _nudge(pieces):
    """Every word that lands pushes the ones it touches a little."""
    for later in pieces:
        around = later.box.translated(later.x, later.y).adjusted(-6, -6, 6, 6)
        for earlier in pieces:
            if earlier.first < later.first and around.intersects(earlier.box.translated(earlier.x, earlier.y)):
                dx, dy = earlier.x - later.x, earlier.y - later.y
                push = 1.6 * chance(later.seed + earlier.seed) / (math.hypot(dx, dy) or 1.)
                earlier.nudges.append((later.first + 1, dx * push, dy * push,
                                       chance(later.seed * 2 + earlier.seed) * 1.4 - .7))
