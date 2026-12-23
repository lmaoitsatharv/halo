"""Opening titles: every line of the song is a shot from the first minute of a film.

The lettering stands in a dark, hazy space with one light behind it. A word that is
sung is lit: the light comes through it and its rays pour towards the lens. A new
line is a cut to another shot. Everything soft (light, smoke, rays) is worked out in
one small picture and scaled up; the letters are crisp and drawn over it.
"""
from bisect import bisect_right
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, replace
from functools import lru_cache
import math
import re
import unicodedata
import zlib

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTextBoundaryFinder
from PySide6.QtGui import (QBrush, QColor, QFont, QImage, QLinearGradient, QPainter, QPainterPath, QRadialGradient,
                           QTextLayout, QTextOption, QTransform)

from .film import Stage, _pixels, alpha as faded, chance, luminance, smooth, soften, sway, tilt
from .room_light import mix


WIDE, CLOSE, STACK, SINGLE, SILHOUETTE, LOW, TITLE = "wide", "close", "stack", "single", "silhouette", "low", "title"
KINDS = (WIDE, CLOSE, STACK, SINGLE, SILHOUETTE, LOW)
BLACK, HARD, DIP, FLASH, SWEEP, PUSH = "black", "hard", "dip", "flash", "sweep", "push"
# What lights a shot: a lamp in the haze, a hard-edged beam from outside the frame, a bar of light passing by, a
# broad glow behind smoke, footlights under the frame, or the horizon. A silhouette's opening is Look.fill.
LAMP, BEAM, BAR_OF_LIGHT, SOFT, BELOW, HORIZON = "lamp", "beam", "bar", "soft", "below", "horizon"

SCOPE = 2.39                   # the frame's shape: bars above and below leave this much
BAR = .13                      # but never cover more than this share of the height
AIR_PIXELS = 48_000            # the soft picture's size; the window's is thirty times that
SMOKE = 512                    # and the side of the square of smoke in it, which repeats
ARRIVE = .12                   # seconds for the light to come through a word
HEAD = .045                    # it sets out this long before the word, to be seen on the beat
SETTLE = .24                   # and for its overshoot to die down
WARM = QColor("#fff7ec")       # the light on the letters' faces
DARK = .115                    # the light right behind words comes near this, and never past it
SEEN = .74                     # a close-up frames as many of the words just sung as fill this much of its width
WAITING = .045                 # how much of an unsung word can be made out: a shape in the dark, not a word
UNIT = 100.                    # type size the lettering is laid out at
FACES = (("Segoe UI", QFont.Weight.Light), ("Georgia", QFont.Weight.Normal), ("Palatino Linotype", QFont.Weight.Normal),
         ("Constantia", QFont.Weight.Normal), ("Bahnschrift", QFont.Weight.Light))
HARD_FACES = (("Bahnschrift", QFont.Weight.Bold), ("Franklin Gothic Medium", QFont.Weight.Normal))


# --- lettering ---------------------------------------------------------------------------

def _joined(text):
    """Scripts whose letters are shaped together, and must never be spaced out or taken apart."""
    return any(0x0590 <= ord(ch) <= 0x08ff or 0x0900 <= ord(ch) <= 0x0dff or 0x0f00 <= ord(ch) <= 0x109f
               or 0x1780 <= ord(ch) <= 0x18af or 0xfb1d <= ord(ch) <= 0xfdff or 0xfe70 <= ord(ch) <= 0xfeff
               or ord(ch) == 0x200d or 0x1f1e6 <= ord(ch) <= 0x1f1ff for ch in text)


def _unspaced(text):
    """Written without spaces between words: Chinese, Japanese, Thai, Lao, Khmer, Burmese."""
    return any(0x3040 <= ord(ch) <= 0x30ff or 0x3400 <= ord(ch) <= 0x9fff or 0xf900 <= ord(ch) <= 0xfaff
               or 0x0e00 <= ord(ch) <= 0x0eff or 0x1000 <= ord(ch) <= 0x109f or 0x1780 <= ord(ch) <= 0x17ff
               or 0x20000 <= ord(ch) <= 0x3ffff for ch in text)


def _backwards(text):
    """Whether this text runs from right to left: decided by its first strong letter."""
    return next((kind != "L" for kind in map(unicodedata.bidirectional, text) if kind in ("L", "R", "AL")), False)


def _capitals(text):
    """In capitals, unless some of it is in a script that has none."""
    plain = all(ord(ch) <= 0x24f or 0x370 <= ord(ch) <= 0x52f or unicodedata.category(ch)[0] != "L" for ch in text)
    return text.upper() if plain else text


def _clusters(text):
    """Where every written letter with its accents begins, and the end."""
    finder = QTextBoundaryFinder(QTextBoundaryFinder.BoundaryType.Grapheme, text)
    marks = [0]
    while finder.toNextBoundary() >= 0:
        marks.append(finder.position())
    return marks


@contextmanager
def _kept(p):
    """What is changed on the painter in here is put back, whatever happens."""
    p.save()
    try:
        yield
    finally:
        p.restore()


def _face(name, weight):
    face = QFont(name)
    face.setPixelSize(round(UNIT))
    face.setWeight(weight)
    face.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return face


def _line(text, face):
    layout = QTextLayout(text, face)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.NoWrap)
    option.setTextDirection(Qt.LayoutDirection.RightToLeft if _backwards(text) else Qt.LayoutDirection.LeftToRight)
    layout.setTextOption(option)
    layout.beginLayout()
    line = layout.createLine()
    line.setLineWidth(1e6)
    layout.endLayout()
    return layout, line


@lru_cache(maxsize=512)
def _outlines(text, face):
    """The outlines of a word's letters, where they stand from its left edge on a baseline at 0; and its width.

    A shaped script comes back in one piece.
    """
    layout, line = _line(text, _face(*face))
    wide, ascent = line.naturalTextWidth(), line.ascent()
    shaped = _joined(text)
    marks = _clusters(text)
    flags = QTextLayout.GlyphRunRetrievalFlag.RetrieveAll
    origin = min(line.cursorToX(0)[0], line.cursorToX(len(text))[0])
    paths = OrderedDict()
    for run in layout.glyphRuns(-1, -1, flags):
        raw = run.rawFont()
        for glyph, place, index in zip(run.glyphIndexes(), run.positions(), run.stringIndexes()):
            k = 0 if shaped else max(0, bisect_right(marks, index) - 1)
            shape = raw.pathForGlyph(glyph)
            shape.translate(place.x() - origin, place.y() - ascent)
            paths.setdefault(k, QPainterPath()).addPath(shape)
    for path in paths.values():
        path.setFillRule(Qt.FillRule.WindingFill)     # some fonts' strokes overlap, and would cut holes in each other
    if shaped:
        return list(paths.values()), wide
    return [paths.get(k, QPainterPath()) for k in range(len(marks) - 1)], wide


@dataclass
class Part:
    """A letter, or a whole word of a shaped script: its outline in the shot's own space."""
    path: QPainterPath
    box: QRectF
    spread: float = 0.             # how far it moves for every unit the tracking opens


@dataclass
class Piece:
    """One word of a shot, standing where it stands."""
    term: int
    parts: list
    box: QRectF
    size: float                    # its type size


def _move(piece, x, y):
    for part in piece.parts:
        part.path.translate(x, y)
        part.box.translate(x, y)
    piece.box.translate(x, y)


def _place(terms, first, face, size, track, x, baseline, apart=False):
    """The words of one row, their left end at x. Returns (pieces, right end)."""
    words = list(enumerate(terms, first))
    if _backwards(" ".join(term.text for term in terms)):
        words.reverse()
    scale, pieces, order = size / UNIT, [], 0
    gap = (.27 + track * 1.5) * size
    for at, (number, term) in enumerate(words):
        if at and not (term.glued or words[at - 1][1].glued and words[at - 1][0] > number):
            x += gap
            order += 1.5
        elif at:
            x += track * size
        outlines, wide = _outlines(term.text, face)
        shaped = len(outlines) == 1
        whole, parts, left = QPainterPath(), [], x
        whole.setFillRule(Qt.FillRule.WindingFill)
        for k, path in enumerate(outlines):
            path = QTransform(scale, 0, 0, scale, x + k * track * size, baseline).map(path)
            if apart and not shaped:
                if not path.isEmpty():
                    parts.append(Part(path, path.boundingRect(), order + k))
            else:
                whole.addPath(path)
        if not (apart and not shaped):
            parts = [Part(whole, whole.boundingRect(), order)]
        x += wide * scale + (len(outlines) - 1) * track * size
        order += len(outlines)
        pieces.append(Piece(number, parts, QRectF(left, baseline - size * .74, x - left, size * .78), size))
    for piece in pieces:
        for part in piece.parts:
            part.spread -= order / 2
    return pieces, x


def _measure(terms, face, track):
    """A row's width at type size 1."""
    return _place(terms, 0, face, 1., track, 0., 0.)[1]


# --- the script cut into takes -----------------------------------------------------------

@dataclass(frozen=True)
class Term:
    """A word as it is set: a written word, or part of one that has no spaces."""
    text: str
    begin: float
    finish: float
    glued: bool = False            # no space before it
    faint: bool = False            # the artist, over the title


@dataclass
class Take:
    """One shot: a line of the song, or a part of a long one."""
    number: int
    line: int
    terms: tuple
    start: float                   # the cut to it
    end: float                     # and to the next, or the break
    kind: str = WIDE
    cut: str = HARD
    seed: float = 0.
    rest: float = math.inf         # when the break after it begins, if one does
    flares: bool = False           # its light catches the lens
    turn: int = 0                  # how many shots of its kind came before

    @property
    def begin(self):
        return self.terms[0].begin

    @property
    def last(self):
        return max(term.begin for term in self.terms)

    @property
    def finish(self):
        return max(term.finish for term in self.terms)


def _terms(verse):
    result = []
    for word in verse.words:
        marks = _clusters(word.text)
        if _unspaced(word.text) and len(word.pieces) > 1 and not _joined(word.text):
            begin_at, bits = 0, []
            for letters, moment in word.pieces:
                end = next((mark for mark in marks if mark >= letters), len(word.text))
                if end > begin_at:
                    bits.append((word.text[begin_at:end].strip(), moment))
                begin_at = max(begin_at, end)
            bits = [bit for bit in bits if bit[0]]
            for k, (text, moment) in enumerate(bits):
                until = bits[k + 1][1] if k + 1 < len(bits) else word.finish
                result.append(Term(text, moment, max(moment, until), k > 0))
        elif len(marks) > 41 and not _joined(word.text):
            for k in range(0, len(marks) - 1, 20):
                part = word.text[marks[k]:marks[min(len(marks) - 1, k + 20)]]
                result.append(Term(part, word.begin, word.finish, k > 0))
        else:
            result.append(Term(word.text, word.begin, word.finish))
    return result


def _letters(terms):
    return sum(len(term.text) + (not term.glued) for term in terms)


def _divide(terms, count, bounds):
    """Cut a line into `count` runs of about the same length, at the singer's pauses where there is one near."""
    total, cuts, at = _letters(terms), [], 0
    share = [0]
    for term in terms:
        share.append(share[-1] + len(term.text) + (not term.glued))
    for k in range(1, count):
        goal = total * k / count
        options = [i for i in range(at + 1, len(terms) - (count - k) + 1)]
        if not options:
            break
        at = min(options, key=lambda i: abs(share[i] - goal) - (total / count * .4 if i in bounds else 0))
        cuts.append(at)
    edges = [0] + cuts + [len(terms)]
    return [terms[a:b] for a, b in zip(edges, edges[1:]) if b > a]


def _takes(script, seed):
    takes = []
    for verse in script.verses:
        terms = _terms(verse)
        # Phrase boundaries, by the moment their first word is sung.
        moments = {verse.words[first].begin for first, _ in verse.phrases if first}
        bounds = {i for i, term in enumerate(terms) if term.begin in moments and not term.glued}
        letters, lasts = _letters(terms), max(.1, verse.finish - verse.begin)
        count = max(1, min(round(letters / 38), int(lasts / 1.45)), math.ceil(letters / 95))
        for run in _divide(terms, min(count, len(terms)), bounds):
            takes.append(Take(len(takes), verse.line, tuple(run), run[0].begin, math.inf))
    for take, following in zip(takes, takes[1:]):
        take.end = following.start
    for take in takes:
        take.seed = seed + take.number * 7.3
    ages = {kind: 3 for kind in KINDS}
    seen = set()
    for k, take in enumerate(takes):
        before = takes[k - 1] if k else None
        take.kind = _choose(take, before, ages, seen)
        seen.add(take.kind)
        ages = {kind: 0 if kind == take.kind else age + 1 for kind, age in ages.items()}
    return takes


def _choose(take, before, ages, seen):
    """The kind of shot that suits these words, and not the one before's."""
    words, letters = len(take.terms), _letters(take.terms)
    lasts = max(.1, min(take.end, take.finish + 1.5) - take.begin)
    pace = words / lasts
    glued = any(term.glued for term in take.terms)
    fit = dict.fromkeys(KINDS, 0.)
    fit[WIDE] = 1. if letters <= 30 else .7 if letters <= 46 else .05
    fit[STACK] = (.02 if words < 3 else 1. if letters <= 44 else .9)
    if words <= 2 and letters <= 16:
        fit[SINGLE] = 2.
        fit[WIDE] = .5
    if 3 <= words <= 9 and pace <= 3.4 and letters <= 46 and not glued:
        fit[CLOSE] = 1.15
    if letters <= 32:
        fit[SILHOUETTE] = 1.3
    if letters <= 26:
        fit[LOW] = 1.3
    # The two strongest pictures come early in every song, whatever its lines are like, and the first of them soon.
    for kind, most in ((SILHOUETTE, 90), (LOW, 50)):
        if kind not in seen and take.number and letters <= most:
            fit[kind] = max(.6, fit[kind]) * (1.5 + .5 * take.number)
    score = {}
    for i, kind in enumerate(KINDS):
        age = ages[kind]
        fresh = 0. if not age else min(1.6, .3 + .23 * age)
        if kind == SILHOUETTE and age < 3:
            fresh = 0.
        score[kind] = fit[kind] * fresh * (.55 + .9 * chance(take.seed + i * 13.7))
    best = max(KINDS, key=score.get)
    if score[best] > 0:
        return best
    return WIDE if before is None or before.kind != WIDE else STACK


def _plan_cuts(script, takes, seed):
    """How each shot begins, by how long the last word before it has been up."""
    since = {kind: 9 for kind in (DIP, FLASH, SWEEP, PUSH)}
    for k, take in enumerate(takes):
        before = takes[k - 1] if k else None
        if before is None or any(before.finish <= rest[0] < take.begin for rest in script.rests):
            take.cut, take.start = BLACK, take.begin - .3
        else:
            room = take.begin - before.last
            fit = {HARD: .9, DIP: 1. * (room > .34), FLASH: 1.1 * (room > .2),
                   SWEEP: 1.5 * (room > .85 and before.kind != SILHOUETTE),
                   PUSH: 1.7 * (room > .95 and before.kind in (SINGLE, SILHOUETTE, STACK, WIDE))}
            score = {cut: value * (.4 + chance(take.seed + 3.1 + i * 5.9)) * min(1., since.get(cut, 2) / 3)
                     for i, (cut, value) in enumerate(fit.items())}
            take.cut = max(score, key=score.get)
            take.start = take.begin - {HARD: .045, DIP: .06, FLASH: .03, SWEEP: .03, PUSH: .02}[take.cut]
        since = {cut: 0 if cut == take.cut else age + 1 for cut, age in since.items()}
        if before is not None:
            before.end = take.start
        take.rest = next((rest[0] for rest in script.rests if rest[0] >= take.finish - .01
                          and (k + 1 == len(takes) or rest[0] < takes[k + 1].begin)), math.inf)
        take.turn = sum(other.kind == take.kind for other in takes[:k]) + int(chance(seed + 5.5) * 2)
        take.flares = take.kind in (SINGLE, LOW)


# --- shots as lettering ------------------------------------------------------------------

@dataclass
class Plate:
    """A take's words set for this size of window, in pixels from the middle of the frame."""
    pieces: list
    box: QRectF
    opens: float = 0.              # how many pixels a spread of one moves when the tracking opens fully
    drawn: float = 1.              # the closest the camera comes: the size letters are kept at
    faint: int = 0                 # this many of its first words are small print: lit, but without rays
    heart: QPointF = None          # inside a stroke of its last word: see _heart
    apart: float = 0.              # and that letter's spread
    lamp: QPointF = None           # where its light stands: see _lamp_place
    aims: list = None              # what the camera looks at in a close-up: see _aims


def _rows(terms, count):
    return _divide(list(terms), min(count, len(terms)), set())


def _set(rows, face, sizes, track, leading, align=0., apart=False):
    """Rows of type under each other round the origin. align is -1 left, 0 middle, 1 right."""
    pieces, first, widths, y = [], 0, [], 0.
    set_rows = []
    for row, size in zip(rows, sizes):
        placed, right = _place(row, first, face, size, track, 0., 0., apart)
        widths.append(right)
        set_rows.append((placed, size))
        first += len(row)
    block = max(widths, default=0.)
    for (placed, size), wide in zip(set_rows, widths):
        y += size * .72
        shift = (block - wide) * (align + 1) / 2 - block / 2
        for piece in placed:
            _move(piece, shift, y)
        pieces += placed
        y += leading * size
    height = y - leading * sizes[-1] if sizes else 0.
    for piece in pieces:
        _move(piece, 0., -height / 2)
    return pieces, QRectF(-block / 2, -height / 2, block, height)


def _capped(take_terms, capitals=True):
    """The words as they are set: in capitals where the script has them, without a comma left hanging at the end."""
    terms = [Term(_capitals(term.text) if capitals else term.text, term.begin, term.finish, term.glued)
             for term in take_terms]
    last = terms[-1].text.rstrip(",;")
    if last:
        terms[-1] = Term(last, terms[-1].begin, terms[-1].finish, terms[-1].glued)
    return terms


def _best_rows(terms, face, track, width, height, leading, enough, most=5):
    """(rows, size): as few rows as give type of at least `enough`, or the largest type there is."""
    best = None
    for count in range(1, min(most, len(terms)) + 1):
        rows = _rows(terms, count)
        size = min(width / max(.01, max(_measure(row, face, track) for row in rows)),
                   height / (.72 * len(rows) + leading * (len(rows) - 1)))
        if best is None or size > best[1] * 1.12:
            best = rows, size
        if size >= enough:
            break
    return best


def _set_wide(take, faces, w, h, tall):
    face, terms = faces[0], _capped(take.terms)
    for track, enough in ((.46, .078), (.3, .07), (.2, .068)):
        rows, size = _best_rows(terms, face, track, w * .82, tall * .6, .95, h * enough, 1)
        if size >= h * enough:
            break
    else:
        for track in (.34, .2, .1):
            rows, size = _best_rows(terms, face, track, w * .8, tall * .6, .95, h * .085)
            if size >= h * .07:
                break
    size = min(size, tall * .17)
    pieces, box = _set(rows, face, [size] * len(rows), track, .95, 0., True)
    return Plate(pieces, box, size * .035, 1.04)


def _aims(pieces, terms, room):
    """What the camera looks at as each word is sung, as (place, moment), for pieces in the order they are sung.

    It is the middle of that word and as many before it as `room` holds, so what can be read fills the frame evenly.
    """
    aims = []
    for k, piece in enumerate(pieces):
        seen = piece.box
        for before in reversed(pieces[:k]):
            wider = seen.united(before.box)
            if wider.width() > room:
                break
            seen = wider
        aims.append((seen.center().x(), terms[piece.term].begin))
    return aims


def _follow(aims, t, still=False):
    """Where along a row the camera looks, by one smooth curve from aim to aim."""
    x = goal = None
    for aim, begin in aims:
        since = t - begin
        x = aim if x is None else x + (aim - goal) * (since >= 0 if still else smooth((since + .27) / .56))
        goal = aim
    return x


def _set_close(take, faces, w, h, tall):
    face, terms = faces[0], _capped(take.terms, False)
    # While a word is sung, all of it is in the frame: how much room that takes at a type size of one.
    pieces, _ = _set([terms], face, [1.], 0., 0.)
    pieces.sort(key=lambda piece: terms[piece.term].begin)
    # The words may pass no faster than the eye can follow.
    travel = _measure(terms, face, 0.) - (_measure(terms[:1], face, 0.) + _measure(terms[-1:], face, 0.)) / 2
    lasts = max(.4, take.last - take.begin)
    size = min(tall * .54, max(h * .15, 1.1 * w * lasts / max(.01, travel)))
    for _ in range(16):
        aims, needs = _aims(pieces, terms, w * SEEN / size), .01
        for k, piece in enumerate(pieces):
            begin = aims[k][1]
            until = min(begin + .35, aims[k + 1][1] if k + 1 < len(aims) else math.inf)
            for moment in (begin, (begin + until) / 2, until):
                needs = max(needs, abs(piece.box.center().x() - _follow(aims, moment)) + piece.box.width() / 2)
        if size * needs <= w * .44:
            break
        size = max(w * .44 / needs, size * .88)            # smaller letters leave room for more of them
    pieces, box = _set([terms], face, [size], 0., 0.)
    aims = _aims(sorted(pieces, key=lambda piece: terms[piece.term].begin), terms, w * SEEN)
    return Plate(pieces, box, 0., 1.06, aims=aims)


def _set_stack(take, faces, w, h, tall):
    face, terms = faces[1], _capped(take.terms)
    best = None
    for count in range(min(2, len(terms)), min(6, len(terms)) + 1):
        rows = _rows(terms, count)
        lengths = [_measure(row, face, .01) for row in rows]
        longest = max(lengths)
        ratios = [min(longest / length, 2.5) for length in lengths]       # of the longest row's size
        wide = longest
        high = sum(ratios) * .72 + sum(ratios[:-1]) * .2
        unit = min(w * .74 / wide, tall * .7 / high)
        area = unit * min(ratios)
        if best is None or area > best[0] * 1.02:
            best = area, rows, [unit * ratio for ratio in ratios]
    _, rows, sizes = best
    pieces, box = _set(rows, face, sizes, .01, .2, -1. if chance(take.seed + 1.7) < .5 else 1.)
    return Plate(pieces, box, 0., 1.05)


def _set_single(take, faces, w, h, tall):
    face, terms = faces[2], _capped(take.terms)
    rows, size = _best_rows(terms, face, .06, w * .8, tall * .62, .3, h * .3, 2)
    size = min(size, tall * .56)
    pieces, box = _set(rows, face, [size] * len(rows), .06, .3)
    return Plate(pieces, box, 0., 1.1)


def _set_silhouette(take, faces, w, h, tall):
    face, terms = faces[1], _capped(take.terms)
    rows, size = _best_rows(terms, face, .0, w * .84, tall * .74, .22, h * .3, 3)
    size = min(size, tall * .62)
    pieces, box = _set(rows, face, [size] * len(rows), 0., .22)
    return Plate(pieces, box, 0., 1.05)


def _set_low(take, faces, w, h, tall):
    face, terms = faces[1], _capped(take.terms)
    rows, size = _best_rows(terms, face, .03, w * .8, tall * .5, .24, h * .15, 2)
    size = min(size, tall * .5)
    pieces, box = _set(rows, face, [size] * len(rows), .03, .24)
    # They stand on the floor: the lowest baseline is the origin.
    for piece in pieces:
        _move(piece, 0., -box.bottom())
    return Plate(pieces, box.translated(0, -box.bottom()), 0., 1.35)


def _set_title(take, faces, w, h, tall):
    """The artist, small, over the song's name as the name of the film."""
    face, faint = faces[0], sum(term.faint for term in take.terms)
    small = _capped(take.terms[:faint]) if faint else []
    name = _capped(take.terms[faint:]) if take.terms[faint:] else []
    pieces, box, size = [], QRectF(), 0.
    if name:
        for track in (.42, .3, .18, .08):
            rows, size = _best_rows(name, face, track, w * .8, tall * .5, .8, h * .11, 3)
            if size >= h * .1:
                break
        size = min(size, tall * .26)
        pieces, box = _set(rows, face, [size] * len(rows), track, .8, 0., True)
        for piece in pieces:
            piece.term += faint
    if small:
        rows, least = _best_rows(small, face, .5, w * .7, tall * .2, .9, h * .036, 2)
        least = min(least, h * .036)
        above, top = _set(rows, face, [least] * len(rows), .5, .9, 0., True)
        shift = box.top() - max(size * .62, h * .06) - top.bottom() if name else 0.
        for piece in above:
            _move(piece, 0., shift)
        pieces, box = above + pieces, box.united(top.translated(0, shift))
    for piece in pieces:
        _move(piece, 0., -box.center().y())
    return Plate(pieces, box.translated(0, -box.center().y()), size * .05, 1.08, faint=faint)


def _heart(part, size):
    """A point well inside one of its strokes."""
    best, spot = -1, part.box.center()
    for k in range(96):
        tried = QPointF(part.box.left() + part.box.width() * (k % 12 + .5) / 12,
                        part.box.top() + part.box.height() * (k // 12 + .5) / 8)
        room = sum(part.path.contains(tried + QPointF(x * size * reach, y * size * reach))
                   for reach in (0., .02, .035, .05) for x, y in ((1, 0), (-1, 0), (0, 1), (0, -1)))
        if room > best:
            best, spot = room, tried
    return spot


SETTERS = {TITLE: _set_title, WIDE: _set_wide, CLOSE: _set_close, STACK: _set_stack, SINGLE: _set_single,
           SILHOUETTE: _set_silhouette,
           LOW: _set_low}


# --- the light ---------------------------------------------------------------------------

@lru_cache(maxsize=1)
def _smoke():
    """A square of smoke that repeats: wisps, not clouds. 1 on average."""
    size = SMOKE
    rng = np.random.default_rng(12)
    fy, fx = np.fft.fftfreq(size)[:, None] * size, np.fft.rfftfreq(size)[None] * size
    radius = np.hypot(fx, fy * 1.35)
    radius[0, 0] = 1.

    def field(power, low):
        wave = np.fft.rfft2(rng.standard_normal((size, size))) * radius ** -power * (radius > low)
        value = np.fft.irfft2(wave, (size, size))
        return value / value.std()
    pull_x, pull_y, base = field(2.6, .5), field(2.6, .5), field(1.75, 1.5)
    y, x = np.mgrid[0:size, 0:size]
    base = base[(y + pull_y * 26).astype(int) % size, (x + pull_x * 34).astype(int) % size]
    fine = np.fft.irfft2(np.fft.rfft2(base) * np.exp(-(radius / 60) ** 2), (size, size))
    level = (1 / (1 + np.exp(-1.5 * fine / fine.std()))) ** 1.6
    level = (level / level.mean()).astype(np.float32)
    level.setflags(write=False)
    return level


@lru_cache(maxsize=1)
def _padded():
    """The same square with its beginning again past its ends, so a view of it is one slice."""
    return np.pad(_smoke(), ((0, SMOKE + 1), (0, SMOKE + 1)), mode="wrap")


def _window(x, y, w, h):
    """A view of the smoke from (x, y), at most SMOKE a side; between its pixels too, so that slow drift is smooth."""
    x, y = x % SMOKE, y % SMOKE
    x0, y0 = int(x), int(y)
    fx, fy = np.float32(x - x0), np.float32(y - y0)
    part = _padded()[y0:y0 + h + 1, x0:x0 + w + 1]
    part = part[:, :-1] * (1 - fx) + part[:, 1:] * fx
    return part[:-1] * (1 - fy) + part[1:] * fy


@lru_cache(maxsize=1)
def _streaks():
    """How much light each direction round a lamp lets through, twice: they turn past each other. 1 on average."""
    fine = np.arange(4096) / 8
    rows = [np.interp(fine, np.arange(513), np.append(row, row[0])) for row in (_smoke()[40], _smoke()[300])]
    return [row.astype(np.float32) / 2 for row in rows]


def _shafts(image, channel, centre, reach, fall):
    """Light pouring out of a small picture away from `centre`, weaker by `fall` at the far end of its reach.

    Each fold lays a larger copy over everything so far, so six of them make 64 steps; a long reach would show
    those, and takes a seventh. The light left at the far end is worth less than one step of an ordinary picture,
    so this is done with sixteen bits. Returns one channel, red 0 or blue 2.
    """
    image = image.convertToFormat(QImage.Format.Format_RGBX64)
    for k in range(1, 7 if reach < 2.7 else 8):
        step = 1 / 2 ** k
        grown, kept = reach ** step, math.exp(-fall * step)
        copy = image.copy()
        ink = QPainter(image)
        ink.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        ink.setOpacity(kept / (1 + kept))
        ink.translate(*centre)
        ink.scale(grown, grown)
        ink.drawImage(QPointF(-centre[0], -centre[1]), copy)
        ink.end()
    pixels = np.frombuffer(image.constBits(), np.uint16).reshape(image.height(), image.bytesPerLine() // 2)
    return pixels[:, channel:image.width() * 4:4] * np.float32(1 / 65535)


def _channel(image, place):
    """Blue 0, green 1 or red 2 of a small picture, 0 to 1."""
    return _pixels(image)[..., place].astype(np.float32) * np.float32(1 / 255)


HOTTEST, COOLEST = 6., 1.5      # the most light of the first and of the second colour that is told apart
STEPS, FINE = 512, 128


@lru_cache(maxsize=4)
def _exposure(main, other):
    """What a film shows for so much light of each colour: hot light burns out to white, and nothing ever clips."""
    def linear(rgb):
        return np.array([rgb & 255, rgb >> 8 & 255, rgb >> 16 & 255], np.float32)[None, None] ** 2 / 65025
    first = (np.arange(STEPS, dtype=np.float32) / (STEPS - 1))[:, None, None] ** 2 * HOTTEST
    second = (np.arange(FINE, dtype=np.float32) / (FINE - 1))[None, :, None] ** 2 * COOLEST
    white = np.array([.2, .26, .33], np.float32)              # a little warm, as the letters are
    light = first * linear(main) + second * linear(other) + first ** 3 / (first * first + 4) * white
    light = np.sqrt(light / (1 + .45 * light))
    pixels = np.full((STEPS, FINE, 4), 255, np.uint8)
    pixels[..., :3] = np.minimum(light * 255 + .5, 255)
    return pixels.view(np.uint32).reshape(-1)


@lru_cache(maxsize=16)
def _purer(rgb):
    colour = QColor(rgb)
    grey = 1 - colour.hsvSaturationF()
    full = min(1., 1 - grey * (1 - .7 * (1 - grey)))
    return QColor.fromHsvF(max(0., colour.hsvHueF()), full, max(.96, colour.valueF()))


def _pure(colour):
    """The colour as light: song colours come paled for lettering, and in the dark that looks like dust."""
    return _purer(colour.rgb())


def _picture(first, second, main, other):
    """The small picture for this much light of the song's two colours."""
    h, w = first.shape
    place = np.sqrt(np.minimum(first, HOTTEST) * np.float32(1 / HOTTEST)) * np.float32(STEPS - 1)
    cooler = np.sqrt(np.minimum(second, COOLEST) * np.float32(1 / COOLEST)) * np.float32(FINE - 1)
    pixels = _exposure(main.rgb(), other.rgb()).take(place.astype(np.int32) * FINE + cooler.astype(np.int32))
    return QImage(pixels.tobytes(), w, h, w * 4, QImage.Format.Format_RGB32)


@dataclass
class Look:
    """How one moment is lit. Places are in picture heights from the middle of the frame."""
    x: float = 0.
    y: float = 0.
    haze: float = 1.               # light hanging in the air round the source
    lamp: str = LAMP
    star: float = 0.               # how much of the lamp itself is seen: one shot in a song shows it
    size: float = .16              # how far the haze round it reaches
    span: float = .45              # and the light that comes through the letters
    aim: tuple = (0., 0.)          # where a beam from outside the frame is pointed
    rays: float = 1.               # light coming through the letters
    reach: float = 3.
    fall: float = 3.4
    wash: float = .004             # the second light, from the other side
    fill: float = 0.               # how full of light an opening is, for letters that stand black against it
    pool: tuple = (1., .5)         # and how far it reaches from the middle
    fade: float = 1.
    floor: float = None            # where a glossy floor begins
    drift: tuple = (0., 0.)        # how far the smoke has been carried
    melt: float = 0.               # 0 to 1: the letters are turning into smoke
    cover: tuple = None            # what lights the haze through a break: see _blurred
    glow: float = 0.               # how much of it
    window: tuple = (0., -.3)      # where it hangs
    breath: float = 1.             # and how large it is just now
    flood: float = 0.              # light over everything, at a cut
    bodies: bool = False           # some letters are out of focus, or turning to smoke
    thin: bool = False             # fine lettering, which needs as much dark behind it as heavy letters do
    row: float = 0.                # the words pass along one row, and the haze is thinner this far above and below it


class Air:
    """The soft picture: everything behind the letters."""

    def __init__(self, w, h):
        self.w, self.h = w, h
        self.x = ((np.arange(w, dtype=np.float32) + .5) / h - w / h / 2)[None, :]
        self.y = ((np.arange(h, dtype=np.float32) + .5) / h - .5)[:, None]
        edge = np.clip((self.x * h / w * 2) ** 2 * .8 + (self.y * 2) ** 2 * .4, 0, 1)
        self.vignette = 1 - .75 * edge ** 1.3
        self.light = np.zeros((h, w), np.float32)
        self.small = max(1, w // 7), max(1, h // 7)
        self.rows, self.columns = (self._between(size, few) for size, few in ((h, self.small[1]), (w, self.small[0])))

    @staticmethod
    def _between(size, few):
        """For each of `size` pixels, the two of a picture `few` across that it lies between, and how far along."""
        place = np.clip((np.arange(size, dtype=np.float32) + .5) * few / size - .5, 0, few - 1)
        first = place.astype(np.int32)
        return first, np.minimum(first + 1, few - 1), place - first

    def mask(self):
        """An empty picture for the letters: red is light coming through, green soft bodies, blue where they stand."""
        image = QImage(self.w, self.h, QImage.Format.Format_RGB32)
        image.fill(0)
        return image

    def expose(self, look, mask, main, other):
        w, h = self.w, self.h
        main, other = _pure(main), _pure(other)
        ox, oy = look.drift
        near = _window(ox * h, oy * h, w, h)
        far = _window(211 - ox * h * .55, 97 + oy * h * .4, w, h)
        if look.melt >= 1 and not look.haze:
            # Well into a break: no words, no lamp, only the cover's light in the smoke.
            picture = _picture(np.zeros_like(near), look.wash * far, main, other)
            self._window_light(picture, look, near, far)
            self.light = near / (.6 + near) * .3 * look.fade
            return picture
        dx, dy = self.x - look.x, self.y - look.y
        away = dx * dx + dy * dy
        soft, stands = self._soft(mask)
        bloom = _channel(soft, 2)
        stands = np.minimum(stands * 1.3 / (stands + (.008 if look.thin else .045)), 1)
        stood = _channel(mask, 0) if look.floor is not None else None
        bodies = _channel(mask, 1) if look.bodies else None
        if look.melt and look.bodies:
            bodies = bodies * (1 - look.melt) + _channel(soft, 1) * look.melt
            bodies *= np.clip(.5 + near - 1.7 * look.melt, 0, 1)
        source = (look.x + w / h / 2) * h, (look.y + .5) * h
        shafts = _shafts(mask, 2 if look.fill else 0, source, look.reach, look.fall)
        first_lum, second_lum = max(.02, luminance(main)), luminance(other)
        if look.fill:
            # An opening full of light behind the words, their shadows falling through the haze towards the lens.
            beams = self._beams(dx, dy, oy * 9)
            shade = 1 - .85 * np.minimum(shafts * 1.8, 1)
            out = (self.x / look.pool[0]) ** 2 + (self.y / look.pool[1]) ** 2
            heart = 1 / (1 + (dx * dx * .3 + dy * dy) / (look.size * look.size))
            first = (13. * heart * heart * (.4 + .6 * beams) + .3 * near) * near / (.4 + near) * shade
            dusk = 1 - (1 - stands) * .6 * np.clip(1.3 - near, 0, 1)     # smoke in front, but not of a word
            first = (first + min(1.6, .34 / first_lum) * dusk) * look.fill / (1 + (1 - .8 * stands) * out ** 4)
            # The second colour burns round its hot core, and again in the smoke at the corners.
            second = 5. * heart * heart * (1 - heart) * (.4 + .6 * beams) * near / (.4 + near) * shade
            second = (second + .2 * np.clip(out - .7, 0, 1) * near / (1 + out * out * .3)) * look.fill
        else:
            # A pale colour gives far more light than a deep one: its haze is thinner, or the words drown in it.
            first = look.haze * min(1., .42 / first_lum) ** .6 * self._haze(look, dx, dy, away, near, far)
            wide = 1 / (1 + away / look.span)
            rays = look.rays * (3.8 * shafts * (.3 + .7 * near) * (.12 + .88 * wide * wide) + .2 * bloom)
            cool = np.clip((away * (.45 / look.span) - .1) * .35, 0, .5)
            first += rays * (1 - cool)
            side = np.clip(.4 - dx * (.5 if look.x > 0 else -.5), 0, 1)
            second = rays * cool + look.wash * side * side * far
            # What is right behind the words stays dark enough to read them, but it keeps its shape there.
            if look.row:
                stands = np.maximum(stands, np.exp(-(self.y / look.row) ** 4))
            lum = first * first_lum + second * second_lum
            hold = 1 - stands * lum / (lum + DARK)
            first *= hold
            second *= hold
        if look.flood:
            first += look.flood * (.3 + 1.2 / (1 + away / .45)) * (1 - .6 * stands)
        if bodies is not None:
            first += bodies * (2.6 - 1.8 * look.melt)
        first *= self.vignette
        second *= self.vignette
        if look.floor is not None:
            self._reflect(first, look.floor, stood)
            self._reflect(second, look.floor, None)
        if look.fade != 1.:
            first *= look.fade
            second *= look.fade
        self.light = first
        picture = _picture(first, second, main, other)
        if look.glow:
            self._window_light(picture, look, near, far)
        return picture

    def _haze(self, look, dx, dy, away, near, far):
        """How the air itself is lit, by the kind of light."""
        if look.lamp == BEAM:
            # From a source outside the frame: one edge as hard as a door's, the other lost in the haze.
            ax, ay = look.aim[0] - look.x, look.aim[1] - look.y
            length = math.hypot(ax, ay) or 1.
            along = (dx * ax + dy * ay) / length
            lean = (dx * ay - dy * ax) / length / np.maximum(along, .05)
            if look.x > 0:
                lean = -lean
            edge = np.clip((lean + .2) * 38, 0, 1) * np.clip(1 - (lean + .2) * 1.5, 0, 1)
            streaks = .5 + .5 * self._beams(dx, dy, look.drift[1] * 9)
            return .34 * edge * (.25 + .5 * near + .25 * near * far) * streaks / (.55 + .45 * along) + .012 * near
        if look.lamp == BAR_OF_LIGHT:
            place = np.abs(dx + dy * .16) / look.size
            return (.75 / (1 + place ** 4) + .16 / (1 + place * place * .3)) * (.35 + .4 * near + .25 * near * far)
        if look.lamp == SOFT:
            glow = 1 / (1 + (dx * dx * .55 + dy * dy) / (look.size * look.size))
            return .5 * glow * glow * near * (.25 + .75 * far) + .1 * glow * near
        if look.lamp == BELOW:
            rise = 1 / (1 + (dx * dx * .3 + dy * dy) / (look.size * look.size))
            return .8 * rise * rise * (.3 + .7 * near) * (.35 + .65 * self._beams(dx, dy, look.drift[1] * 9))
        if look.lamp == HORIZON:
            reach = 1 / (1 + dx * dx / (look.size * look.size * 9))
            high = np.abs(dy) / look.size
            return reach * (.3 / (1 + high * high) ** 2 * (.35 + .65 * near) + 1.3 * reach / (1 + (high * 16) ** 2))
        glow = look.size / (np.sqrt(away) + look.size)
        glow *= glow * glow                 # as round a lamp in fog: a small heart, long faint skirts
        streaked = glow * (.3 + .7 * near * far)
        if look.star:
            streaked = streaked * (.45 + .55 * self._beams(dx, dy, look.drift[1] * 9)) \
                + look.star * 1.5 / (1 + away * 1600) ** 2
        return streaked

    def _soft(self, mask):
        """The letters far out of focus, for what glows round them; and how much of a word stands near each pixel."""
        shape = Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
        small = mask.scaled(*self.small, *shape)
        small = small.convertToFormat(QImage.Format.Format_RGB32)
        pixels = _pixels(small)
        # Where the words stand is wanted wider, so that the dark kept behind them has no edge; and finer than the
        # 256 steps of a picture, which would show as squares of light where it begins.
        stands = np.pad(pixels[..., 0].astype(np.float32), 5, mode="edge")
        values = np.pad(pixels.astype(np.uint16), ((2, 2), (2, 2), (0, 0)), mode="edge")
        for _ in range(2):
            values = values[:-2] + 2 * values[1:-1] + values[2:]
            values = values[:, :-2] + 2 * values[:, 1:-1] + values[:, 2:] + 8 >> 4
        pixels[:] = values
        for _ in range(5):
            stands = stands[:-2] + 2 * stands[1:-1] + stands[2:]
            stands = (stands[:, :-2] + 2 * stands[:, 1:-1] + stands[:, 2:]) * np.float32(1 / 16)
        above, below, along = self.rows
        stands = stands[above] + (stands[below] - stands[above]) * along[:, None]
        left, right, along = self.columns
        stands = stands[:, left] + (stands[:, right] - stands[:, left]) * along
        return small.scaled(self.w, self.h, *shape), stands * np.float32(1 / 255)

    def _beams(self, dx, dy, turn):
        """Streaks round the lamp, as the smoke between it and the lens lets some directions through."""
        lean = dy / (np.abs(dx) + np.abs(dy) + np.float32(1e-4))
        around = np.where(dx < 0, 2 - lean, lean) * 1024 + 4096         # an angle without the trigonometry
        one, two = _streaks()
        table = np.roll(one, -round(turn * 90)) + np.roll(two, round(turn * 54))
        return table.take(around.astype(np.int32) & 4095)

    def _window_light(self, picture, look, near, far):
        """The cover as a lit window high in the haze, far out of focus: its colours fall across the room in shafts."""
        w, h = self.w, self.h
        cover, strip = look.cover
        dx, dy = self.x - look.window[0], self.y - look.window[1]
        slant = .5 if look.window[0] > 0 else -.5       # the light comes from beyond the window, over its far side
        run = np.maximum(dy + .62, .05)                 # and falls this far, the window being .62 below its source
        across = ((dx - slant) / run * .62 + slant) / .4
        inside = np.clip(1.35 - np.abs(across), 0, .9) / .9
        inside = inside * inside * (3 - 2 * inside) * np.clip((dy + .2) * 2.2, 0, 1)
        turn = look.drift[1] * 160
        streaks = (_streaks()[0].take((across * 900 + 6144 + turn).astype(np.int32) & 4095)
                   + _streaks()[1].take((across * 1300 + 6144 - turn * .7).astype(np.int32) & 4095))
        streaks = np.maximum(streaks - .3, .08)
        smoke = near / (.6 + near) * (.62 + .38 * far)
        level = inside * streaks / (.6 + streaks) * (.35 + 1.4 * smoke) * (.62 / run) ** .6 * 1.45
        light = strip.take(np.clip((across + 1.35) * 23, 0, 63).astype(np.int32), axis=0) * level[..., None]
        # The rest of the room is not empty either: its smoke is just caught by the light that is left.
        light += strip.mean(axis=0) * (smoke * smoke * .55 / (1 + (dx * dx + dy * dy) * 1.2))[..., None]
        lamp = QImage(w, h, QImage.Format.Format_RGB32)
        lamp.fill(0)
        ink = QPainter(lamp)
        ink.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        side = h * 1.5 * look.breath
        left, top = (look.window[0] + w / h / 2) * h - side / 2, (look.window[1] + .5) * h - side / 2
        ink.drawImage(QRectF(left, top, side, side), cover)
        ink.end()
        light += _pixels(lamp)[..., :3] * ((.25 + .7 * smoke) / 255)[..., None]
        light *= look.glow * look.fade * 255 * min(1., (w / h / 2) ** .5)
        pixels = _pixels(picture)
        light += pixels[..., :3]
        pixels[..., :3] = np.minimum(light, 255)

    def _reflect(self, light, floor, stood):
        """A glossy floor: everything above it again, upside down, fading and a little smeared."""
        top = min(self.h - 1, max(1, round((floor + .5) * self.h)))
        rows = min(self.h - top, top)
        above = light[top - rows:top]
        if stood is not None:
            above = above + stood[top - rows:top] * .5
        above = above[::-1]
        smeared = (above + np.roll(above, 1, axis=0) + np.roll(above, 2, axis=1) + np.roll(above, -2, axis=1)) * .25
        light[top:] *= .15
        down = np.arange(rows, dtype=np.float32) / self.h
        fade = np.exp(-down / .17) * np.clip((.5 - floor - .05 - down) / .1, 0, 1)       # gone before the frame ends
        light[top:top + rows] += smeared * fade[:, None] * .6


@lru_cache(maxsize=1)
def _grain():
    """Film grain: a square of faint light and dark specks."""
    size = 512
    noise = np.random.default_rng(7).standard_normal((size, size)).astype(np.float32)
    noise = (noise + np.roll(noise, 1, 0) * .5 + np.roll(noise, 1, 1) * .5) / 1.22
    pixels = np.zeros((size, size, 4), np.uint8)
    level = np.clip(np.abs(noise) * 7.5, 0, 40).astype(np.uint8)
    pixels[..., 3] = level
    pixels[..., :3] = np.where(noise > 0, level, 0)[..., None]
    return QImage(pixels.tobytes(), size, size, size * 4, QImage.Format.Format_ARGB32_Premultiplied).copy()


# --- the stage ---------------------------------------------------------------------------

@lru_cache(maxsize=64)
def _white(rgb, tint):
    colour = QColor(rgb)
    while tint > 0 and luminance(mix(WARM, colour, tint)) < .62:
        tint -= .03
    return mix(WARM, colour, max(0., tint))


def _lit(colour, tint):
    """Warm white with this much of the colour in it, and never too little light to read by."""
    return _white(colour.rgb(), tint)


def _blurred(cover, main, other):
    """The cover as a lamp: a soft square of its colours on black, and those colours from side to side.

    Without a cover it has the song's two.
    """
    size = 96
    lamp = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    lamp.fill(QColor("#000"))
    ink = QPainter(lamp)
    ink.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    inner = QRectF(size * .3, size * .3, size * .4, size * .4)
    if cover.isNull():
        shade = QLinearGradient(inner.topLeft(), inner.bottomRight())
        shade.setColorAt(.2, main)
        shade.setColorAt(.9, other)
        ink.fillRect(inner, shade)
    else:
        ink.drawImage(inner, cover.scaled(size, size, Qt.AspectRatioMode.IgnoreAspectRatio,
                                          Qt.TransformationMode.SmoothTransformation))
    ink.end()
    middle = slice(round(size * .32), round(size * .68))
    inside = _pixels(lamp)[middle, middle, :3].astype(np.float32)
    row = (inside ** 2).mean(axis=0) ** .5 / 255                       # bright parts of the cover count for more
    row *= .8 / max(.25, float(row.max()))
    fine = np.linspace(-.12, 1.12, 64) * (len(row) - 1)
    strip = np.stack([np.interp(fine, np.arange(len(row)), row[:, k]) for k in range(3)], axis=1).astype(np.float32)
    kernel = np.ones(9) / 9
    strip = np.stack([np.convolve(np.pad(strip[:, k], 4, mode="edge"), kernel, mode="valid") for k in range(3)], axis=1)
    return soften(lamp, 5.), strip.astype(np.float32)


@lru_cache(maxsize=8)
def _streak(rgb):
    """The thin line of light an anamorphic lens draws through a lamp."""
    w, h = 512, 31
    x = np.abs(np.linspace(-1, 1, w, dtype=np.float32))[None]
    y = np.linspace(-1, 1, h, dtype=np.float32)[:, None]
    line = np.exp(-(y / .1) ** 2) * (1 - x) ** 2.2 + .22 * np.exp(-(y / .4) ** 2) * (1 - x) ** 4
    white = np.exp(-(y / .06) ** 2) * (1 - x) ** 7
    colour = np.array([rgb & 255, rgb >> 8 & 255, rgb >> 16 & 255], np.float32) / 255
    pixels = np.empty((h, w, 4), np.uint8)
    level = np.clip(line[..., None] * colour + white[..., None], 0, 1)
    pixels[..., :3] = level * 255
    pixels[..., 3] = pixels[..., :3].max(axis=2)
    return QImage(pixels.tobytes(), w, h, w * 4, QImage.Format.Format_ARGB32_Premultiplied).copy()


@lru_cache(maxsize=16)
def _disc(rgb, sharp):
    """A speck out of focus: a flat disc with a slightly brighter rim, or with sharp off only a soft dot."""
    size = 96 if sharp else 24
    place = np.linspace(-1, 1, size, dtype=np.float32)
    r = np.hypot(place[None], place[:, None])
    if sharp:
        level = np.clip((.94 - r) / .08, 0, 1) * (.55 + .45 * np.clip(r, 0, 1) ** 5)
    else:
        level = np.clip(1 - r, 0, 1) ** 1.6
    colour = np.array([rgb & 255, rgb >> 8 & 255, rgb >> 16 & 255, 255], np.float32)
    pixels = (level[..., None] * colour).astype(np.uint8)
    return QImage(pixels.tobytes(), size, size, size * 4, QImage.Format.Format_ARGB32_Premultiplied).copy()


def _depth(size, tall, black):
    """How far a letter's lit edges show past its face."""
    return 0. if black else min(size * .016, tall * .0065)


def _ink(p, part, depth, dye, black, lamp, tall):
    """A letter: a warm white face, its near edge in the light's colour and its far one in the song's second."""
    if black:
        p.fillPath(part.path, QColor("#020203"))
        return
    away = part.box.center() - lamp
    far = max(1., math.hypot(away.x(), away.y()))
    x, y = away.x() / far * depth, away.y() / far * depth
    p.fillPath(part.path.translated(x, y), dye[1])
    p.fillPath(part.path.translated(-x * .55, -y * .55), dye[0])
    face = QRadialGradient(lamp, max(tall * .9, far * 1.4))
    face.setColorAt(0, WARM)
    face.setColorAt(1, _lit(dye[0], .13))
    p.fillPath(part.path, face)


@dataclass
class Shot:
    """One moment of a take, as the camera sees it."""
    view: QTransform               # from the shot's own space to the canvas
    look: Look
    opening: float = 0.            # how far the tracking has opened, in pixels for a spread of one
    black: bool = False            # the letters are dark against the light
    edges: bool = False            # what leaves the middle goes out of focus


class TitlesStage(Stage):
    def __init__(self):
        super().__init__()
        self.takes, self.starts, self.plates, self.airs = [], [], OrderedDict(), {}
        self.faces, self.seed, self.lamp = (), 0, None

    def begin(self):
        name = f"{self.script.title}|{self.script.artist}"
        self.seed = zlib.crc32(name.encode()) % 997
        self.takes = _takes(self.script, self.seed)
        _plan_cuts(self.script, self.takes, self.seed)
        opening = self._opening()
        self.takes = ([opening] if opening else []) + self.takes
        for number, take in enumerate(self.takes):
            take.number = number
        self.starts = [take.start for take in self.takes]
        self.plates.clear()
        self.lamp = None
        quiet = FACES[int(chance(self.seed + .3) * len(FACES))]
        hard = HARD_FACES[0] if quiet[0] == "Bahnschrift" else HARD_FACES[int(chance(self.seed + .7) * len(HARD_FACES))]
        self.faces = quiet, hard, quiet if chance(self.seed + .9) < .55 else hard

    def _opening(self):
        """The first seconds: who it is by, small, then its name as the film's."""
        until = self.takes[0].begin if self.takes else math.inf
        name = re.sub(r"\s*[(\[].*?[)\]]", "", self.script.title).strip() or self.script.title
        artist = self.script.artist.split()
        if until < .7 or not (name or artist):
            return None
        roomy = until > 5.
        shown, pace = (1.9, .22) if roomy else (min(.4, until * .16), .07)
        terms = [Term(word, -.1 if not roomy else .4 + i * .08, 99., False, True) for i, word in enumerate(artist)]
        terms += [Term(word, shown + i * pace, 99.) for i, word in enumerate(name.split())]
        take = Take(0, -1, tuple(terms), -math.inf, self.takes[0].start if self.takes else math.inf, TITLE, BLACK,
                    self.seed + 77.7, flares=True)
        if until > 11.:
            take.rest = max(7.5, terms[-1].begin + 4.)
        return take

    def shoot(self, p, f):
        if f.w < 8 or f.h < 8:
            return
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        # What the painter really does with a canvas pixel: a preview is painted smaller than its canvas says.
        f = replace(f, dpr=min(4., max(.1, math.hypot(p.deviceTransform().m11(), p.deviceTransform().m12()))))
        if f.floating:
            self._float(p, f)
            return
        k = bisect_right(self.starts, f.position) - 1
        bar = self._bar(f)
        if k < 0:
            p.fillRect(QRectF(0, 0, f.w, f.h), QColor("#000"))
            return
        following = self.takes[k + 1] if k + 1 < len(self.takes) else None
        self._film(p, f, self.takes[k], following, bar, f.h - bar * 2)
        self._finish(p, f, bar, f.h - bar * 2)

    def _bar(self, f):
        if f.surface != "page" or f.h < 400:
            return 0.
        return round(min(f.h * BAR, max(0., (f.h - f.w / SCOPE) / 2)))

    def _air(self, w, tall):
        # Never finer than the window, nor longer than the square of smoke that fills it.
        scale = min(1., math.sqrt(AIR_PIXELS / (w * tall)), SMOKE / max(w, tall))
        size = max(8, round(w * scale)), max(8, round(tall * scale))
        if size not in self.airs:
            self.airs = {size: Air(*size)}
        return self.airs[size]

    def _plate(self, take, f, tall):
        key = take.number, f.w, f.h
        if key not in self.plates:
            self.plates[key] = SETTERS[take.kind](take, self.faces, f.w, f.h, tall)
            while len(self.plates) > 4:
                self.plates.popitem(last=False)
        self.plates.move_to_end(key)
        return self.plates[key]

    # The camera and the light of each kind of shot

    def _camera(self, take, f, tall, bar, focus=(0., 0.), push=.014, turn=None):
        """A heavy camera on a dolly: a slow push, a trace of sway, a tilt of its own for every shot."""
        age = max(0., f.position - max(0., take.start))
        still = 0. if f.reduced else 1.
        zoom = math.exp(still * push * min(age, 12.))
        x = f.w / 2 + still * tall * .008 * sway(f.seconds * .6 + take.seed)
        y = bar + tall / 2 + still * tall * .006 * sway(f.seconds * .5 + take.seed + 3.)
        roll = still * f.reach * .45 * tilt(f.seconds * .5, take.number)
        view = QTransform().translate(x, y).rotate(roll).scale(zoom, zoom)
        if turn is not None:
            view = turn * view
        return QTransform().translate(-focus[0], -focus[1]) * view

    def _see(self, take, plate, f, bar, tall):
        """Where the camera and the light are for this moment of a take. Every kind of shot is lit in its own way."""
        t, asp = f.position, f.w / tall
        age = 0. if f.reduced else max(0., t - max(0., take.start))
        side = 1 if chance(take.seed + 2.2) < .5 else -1
        u = min(1.5, age / max(2.5, min(7., take.end - max(0., take.start))))
        look = Look(drift=(f.seconds * .028 + take.number * 1.31, f.seconds * .011 + take.number * .77))
        full = float(t >= take.last) if f.reduced else smooth((t - take.last) / .3)
        shot = Shot(None, look)
        if take.kind == TITLE:
            grown = smooth(age / 2.2)
            look.x, look.y, look.size, look.star = side * asp * (.2 - .028 * min(9., age)), .13 - .05 * grown, .2, 1.
            look.rays, look.haze = .7 + .9 * full, .35 + .65 * grown
            shot.opening = plate.opens * (1 - math.exp(-age / 5))
            shot.view = self._camera(take, f, tall, bar, push=.011)
        elif take.kind == WIDE:
            look.thin, shot.opening = True, plate.opens * min(1.4, u)
            shot.view = self._camera(take, f, tall, bar)
            if take.turn % 2:
                # A bar of light, as from a door or a passing car, crosses behind the words while they are sung.
                look.lamp, look.size, look.x, look.y = BAR_OF_LIGHT, .1, side * asp * (.46 - .78 * u), -.04
                look.rays, look.span, look.reach = 1.5, .6, 2.6
            else:
                look.lamp, look.x, look.y = BEAM, side * asp * (.44 + .05 * u), -.98
                look.aim, look.rays = (-side * asp * (.12 - .12 * u), .1), 2.6
                look.span, look.reach, look.fall = 3.4, 2.2, 2.6
        elif take.kind == CLOSE:
            x = _follow(plate.aims, t, f.reduced)
            look.lamp, look.x, look.y, look.size = SOFT, side * asp * .16 - x / tall * .04, -.16, .55
            look.haze, look.rays, look.reach, look.fall, look.span = 1.25, .8, 1.9, 2.6, .8
            look.row = plate.pieces[0].size / tall * 1.1
            shot.view, shot.edges = self._camera(take, f, tall, bar, (x, 0.), .01), True
        elif take.kind == STACK:
            shot.view = self._camera(take, f, tall, bar, push=-.012)
            if take.turn % 2:
                look.lamp, look.x, look.y = BEAM, side * asp * .78, -.42 + .1 * u
                look.aim, look.rays = (-side * asp * .1, .02 + .08 * u), 2.4
                look.span, look.reach, look.fall = 3., 2.1, 2.4
            else:
                look.lamp, look.x, look.y, look.size = BELOW, side * asp * (.12 - .16 * u), .78, .46
                look.haze, look.rays, look.span, look.reach, look.fall = 1.1, 2.6, 1.5, 2.2, 2.8
        elif take.kind == SINGLE:
            # The lamp stands right behind a letter, so only what gets round it is seen.
            shot.view = self._camera(take, f, tall, bar, push=.026)
            heart = shot.view.map(self._heart(plate, take))
            look.x, look.y = (heart.x() - f.w / 2) / tall, (heart.y() - bar) / tall - .5
            look.size, look.reach, look.rays, look.haze = .3, 4., 1.5, 1.3
        elif take.kind == SILHOUETTE:
            look.x, look.y, look.fill, look.size = side * asp * (.14 - .12 * u), .12 - .12 * u, 1., .2
            look.pool = max(.5, plate.box.width() / tall * .74), max(.4, plate.box.height() / tall * .92)
            shot.view, shot.black = self._camera(take, f, tall, bar, push=.018), True
        elif take.kind == LOW:
            angle = side * math.radians(27 - 1.6 * min(6., age))
            shape = QTransform(math.cos(angle), 0, math.sin(angle) / (tall * 1.9), 0, 1, 0, 0, 0, 1)
            seen = shape.mapRect(plate.box)                    # the near end comes closer: keep all of it in the frame
            shape *= QTransform().translate(-seen.center().x(), 0)
            shape *= QTransform.fromScale(*[min(1.25, f.w * .8 / seen.width(), tall * .6 / seen.height())] * 2)
            shot.view = self._camera(take, f, tall, bar, push=.01, turn=shape * QTransform().translate(0, tall * .23))
            look.lamp, look.x, look.y, look.size, look.floor = HORIZON, -side * asp * (.16 - .1 * u), .215, .16, .23
            look.rays, look.reach, look.fall, look.span = 2.4, 5., 5., .6
        look.haze *= .8 + .4 * full + .3 * f.energy
        look.rays *= .85 + .3 * full + .15 * f.energy
        if not f.reduced and take.kind == SINGLE:
            # It bursts on the word.
            look.haze *= 1 + 1.5 * math.exp(-max(0., t - take.last) / .35) * (t >= take.last)
        return shot

    def _heart(self, plate, take):
        """The point inside its last word where a lamp can hide and a camera can fly in."""
        if plate.heart is None:
            piece = max(plate.pieces, key=lambda piece: take.terms[piece.term].begin)
            part = max(piece.parts, key=lambda part: part.box.width() * part.box.height())
            plate.heart, plate.apart = _heart(part, piece.size), part.spread
        return plate.heart

    # Painting

    def _film(self, p, f, take, following, bar, tall):
        t, plate, air = f.position, self._plate(take, f, tall), self._air(f.w, tall)
        shot = self._see(take, plate, f, bar, tall)
        look, asp = shot.look, f.w / tall
        since_cut = t - take.start
        flood = 0.
        ending = following.cut if following is not None and not f.reduced else HARD
        left = following.start - t if following is not None else math.inf
        least = 0. if f.surface == "page" and f.h >= 240 else .45      # a small picture that goes black looks broken
        gone = dark = 0.                           # how far the light has swept past; how far we are inside a letter
        if not f.reduced:
            if take.cut == BLACK and take.kind != TITLE:
                look.fade = smooth((t - take.begin + .08) / .3)
            elif take.cut in (FLASH, PUSH, SWEEP):
                flash = math.exp(-since_cut / .05)
                look.haze *= 1 + 2.5 * flash
                look.rays *= 1 + 2 * flash
                flood = flash * {FLASH: .4, PUSH: .85, SWEEP: .15}[take.cut]
            if take.cut == DIP:
                look.fade *= least + (1 - least) * smooth((t - take.begin + .035) / .03)
        if ending == DIP:
            look.fade *= least + (1 - least) * smooth((left - .045) / .03)
        elif ending == BLACK:
            look.fade *= smooth((left - .02) / .4)
        elif ending == SWEEP and left < .36:
            gone = 1 - left / .36
            side = 1 if chance(take.seed + 6.1) < .5 else -1
            look.x, look.y, look.lamp, look.size = side * asp * (1.24 * smooth(gone) - .62), 0., BAR_OF_LIGHT, .13
            look.haze, look.rays, look.span, look.reach, look.fall = 1.9, 3., .5, 3., 3.4
        elif ending == PUSH and left < .34:
            into = 1 - left / .34
            shot.view = self._dive(take, plate, shot.view, shot.opening, f, bar, tall, into)
            if not shot.black:
                flood, dark = max(flood, smooth((into - .55) / .45)), .8 * smooth((into - .62) / .35)
        # The break: the letters turn to smoke, and what is left is the light itself.
        melt = 0. if t < take.rest else 1. if f.reduced else smooth((t - take.rest) / 1.5)
        look.melt = melt
        if melt:
            calm = smooth((t - take.rest - .2) / 2.6) if not f.reduced else 1.
            clock = f.seconds
            breathing = 1 + .07 * math.sin(clock * .55) + .1 * f.energy
            look.window = asp * (.16 + .1 * math.sin(clock * .083)) * (1 if chance(take.seed + 2.2) < .5 else -1), -.3
            look.breath = breathing
            look.haze *= 1 - calm
            look.fill *= 1 - calm
            look.glow = calm * breathing
            look.cover = self._lamp(f)
            if look.floor is not None and calm >= 1:
                look.floor = None
        view = shot.view
        mask = air.mask()
        ink = QPainter(mask)
        ink.setRenderHint(QPainter.RenderHint.Antialiasing)
        small = QTransform().translate(0, -bar) * QTransform().scale(air.w / f.w, air.h / tall)
        ink.setTransform(view * small)
        lit, swell = [], 0.
        waits = take.kind in (WIDE, STACK, LOW)
        for index, piece in enumerate(plate.pieces):
            term = take.terms[piece.term]
            since = t - term.begin
            if since < (0. if f.reduced else -HEAD) or melt >= 1:
                if waits and melt < 1:
                    lit.append((index, piece, 0.))
                continue
            arrive = .5 if take.kind == TITLE else ARRIVE
            level = 1. if f.reduced else smooth((since + HEAD) / arrive)
            heat = .62 + (0. if f.reduced else .38 * math.exp(-max(0., since - arrive) / SETTLE))
            lasts = term.finish - term.begin
            if .55 < lasts < 20 and not f.reduced:
                held = smooth(since / lasts) * math.exp(-max(0., since - lasts) / .5)
                heat, swell = max(heat, .62 + .36 * held), max(swell, held * (lasts > .9))
            away = 0.
            x = view.map(piece.box.center()).x() / f.w
            if shot.edges and piece.term + 1 < len(take.terms):
                # Only a word that has been sung goes out of focus at the edge, never the one being sung.
                passed = t - take.terms[piece.term + 1].begin
                away = smooth((abs(x - .5) - .3) / .25) * (passed >= 0 if f.reduced else smooth(passed / .25))
            if gone:
                level *= 1 - smooth((gone * 1.5 - (x if side > 0 else 1 - x)) / .25)
            if piece.term < plate.faint:
                heat *= .16
            crisp = level * (1 - away) * (1 - smooth(melt * 2.4))
            lit.append((index, piece, crisp))
            colour = QColor(round(255 * level * heat * (1 - melt)), round(255 * level * max(away, min(1., melt * 4))),
                            round(255 * level * (1 - melt)))
            for part in piece.parts:
                ink.fillPath(part.path.translated(part.spread * shot.opening, 0) if shot.opening else part.path, colour)
        ink.end()
        look.flood, look.bodies = flood, bool(shot.edges or melt)
        frame = QRectF(0, bar, f.w, tall)
        p.drawImage(frame, air.expose(look, mask, f.main, f.other))
        dye = self.dye.take((f.main, f.other), f.cut)
        lamp = self._lamp_place(take, plate, f, bar, tall)
        # Flying into a letter, its kept picture would show its pixels: there the outline itself is drawn.
        near = math.hypot(view.m11(), view.m12()) > plate.drawn * 1.2 and take.kind != LOW
        with _kept(p):
            p.setTransform(view, True)
            for index, piece, level in lit:
                waiting = WAITING * (1 - melt) if waits else 0.
                if max(level, waiting) <= .01:
                    continue
                p.setOpacity(max(level, waiting) * min(1., look.fade * 1.3))
                for k, part in enumerate(piece.parts):
                    shift = part.spread * shot.opening
                    if near:
                        if view.mapRect(part.box.translated(shift, 0)).intersects(frame):
                            p.translate(shift, 0)
                            _ink(p, part, _depth(piece.size, tall, shot.black), dye, shot.black, lamp, tall)
                            p.translate(-shift, 0)
                    else:
                        self._letter(p, f, (take.number, index, k), part, piece.size, plate.drawn, dye, shot.black,
                                     lamp, tall, shift)
                if level > .01:
                    self.hit(piece.box, take.line, view)
        if dark:
            p.fillRect(frame, faded(mix(f.main, QColor("#000000"), .25), dark))
        self._dust(p, f, air, look, bar, tall)
        if take.flares:
            since = t - (take.last if take.kind == TITLE else take.begin)
            struck = math.exp(-since / .55) if since >= 0 else 0.
            self._flare(p, f, look, max(struck, .55 * swell) * look.fade * (1 - melt), bar, tall)
        if following is not None and not gone and since_cut > .25 and not f.reduced:
            self._prepare(f, following, bar, tall)

    def _lamp_place(self, take, plate, f, bar, tall):
        """Where the light is when the shot begins, in its own space: that is how the letters are lit for all of it."""
        if plate.lamp is None:
            shot = self._see(take, plate, replace(f, position=max(0., take.start), seconds=0., energy=0.), bar, tall)
            back, possible = shot.view.inverted()
            place = QPointF(f.w / 2 + shot.look.x * tall, bar + tall / 2 + shot.look.y * tall)
            plate.lamp = back.map(place) if possible else QPointF()
        return plate.lamp

    def _dive(self, take, plate, view, opening, f, bar, tall, into):
        """The camera flying into a letter, until its light is all there is."""
        heart = self._heart(plate, take)
        size = plate.pieces[-1].size
        target = view.map(heart + QPointF(plate.apart * opening, 0))
        grown = math.exp(math.log(16 * f.w / max(1., size)) * into ** 2.6)
        off, middle = 1 - smooth(into), bar + tall / 2
        x, y = f.w / 2 + (target.x() - f.w / 2) * off, middle + (target.y() - middle) * off
        return view * QTransform().translate(-target.x(), -target.y()) * QTransform().scale(grown, grown) \
            * QTransform().translate(x, y)

    def _prepare(self, f, take, bar, tall):
        """While nothing hurries, draw one letter or word of the next shot."""
        plate = self._plate(take, f, tall)
        lamp, black = self._lamp_place(take, plate, f, bar, tall), take.kind == SILHOUETTE
        for index, piece in enumerate(plate.pieces):
            for k, part in enumerate(piece.parts):
                key = self._key(f, (take.number, index, k), plate.drawn, self.dye.pair)
                if not part.box.isEmpty() and key not in self.store:
                    self._letter(None, f, (take.number, index, k), part, piece.size, plate.drawn, self.dye.pair, black,
                                 lamp, tall, 0.)
                    return

    def _key(self, f, key, drawn, dye):
        return key + (f.w, f.h, f.dpr * drawn, dye[0].rgb(), dye[1].rgb())

    def _letter(self, p, f, key, part, size, drawn, dye, black, lamp, tall, shift):
        if part.box.isEmpty():
            return
        depth = _depth(size, tall, black)
        pad = depth + 2.
        box = part.box.adjusted(-pad, -pad, pad, pad)
        scale = f.dpr * drawn

        def cut():
            image = QImage(max(1, math.ceil(box.width() * scale)), max(1, math.ceil(box.height() * scale)),
                           QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(Qt.GlobalColor.transparent)
            ink = QPainter(image)
            ink.setRenderHint(QPainter.RenderHint.Antialiasing)
            ink.scale(scale, scale)
            ink.translate(-box.topLeft())
            _ink(ink, part, depth, dye, black, lamp, tall)
            ink.end()
            return image
        image = self.store.get(self._key(f, key, drawn, dye), cut)
        if p is not None:
            p.drawImage(QRectF(box.x() + shift, box.y(), image.width() / scale, image.height() / scale), image)

    def _lamp(self, f):
        key = f.cover.cacheKey(), *(() if not f.cover.isNull() else (f.main.rgb(), f.other.rgb()))
        if self.lamp is None or self.lamp[0] != key:
            self.lamp = key, _blurred(f.cover, f.main, f.other)
        return self.lamp[1]

    def _dust(self, p, f, air, look, bar, tall):
        """Specks in the air: near ones huge and out of focus, all of them seen only where there is light."""
        unit = tall / 560
        tint = mix(f.main, QColor("#ffffff"), .5).rgb()
        for i in range(34):
            large = i < 6
            depth = 1.6 if large else .35 + .65 * chance(i + .5)
            x = (chance(i + 11.3) + f.seconds * .006 * depth * (1 if i % 3 else -.6) - look.x * .05 * depth) % 1.
            bob = .02 * math.sin(f.seconds * (.12 + .1 * chance(i)) + i)
            y = (chance(i + 23.9) + bob - f.seconds * .003 * depth) % 1.
            level = min(1., 1.4 * math.sqrt(air.light[min(air.h - 1, int(y * air.h)), min(air.w - 1, int(x * air.w))]))
            twinkle = .5 + .5 * math.sin(f.seconds * .4 + i * 2.1) ** 2
            strength = level * ((.1 + .1 * look.melt) if large else .8) * twinkle * look.fade
            if strength < .02:
                continue
            radius = (16 + 34 * chance(i + 3.3)) * unit if large else (1.3 + 2.6 * chance(i + 7.7) ** 2) * unit * 1.2
            p.setOpacity(min(1., strength))
            p.drawImage(QRectF(x * f.w - radius, bar + y * tall - radius, radius * 2, radius * 2), _disc(tint, large))
        p.setOpacity(1.)

    def _flare(self, p, f, look, strength, bar, tall):
        """The lamp catching an anamorphic lens: a thin line across the frame and two faint ghosts beyond its middle."""
        if strength < .02 or f.reduced:
            return
        x, y = f.w / 2 + look.x * tall, bar + tall / 2 + look.y * tall
        rgb = mix(f.main, f.other, .3).rgb()
        with _kept(p):
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
            p.setOpacity(min(1., strength * .8))
            wide, high = f.w * (.55 + .45 * strength), tall * .055
            p.drawImage(QRectF(x - wide, y - high / 2, wide * 2, high), _streak(rgb))
            for place, radius, level in ((-.62, .05, .09), (-1.25, .1, .05)):
                p.setOpacity(min(1., strength * level))
                r = radius * tall
                ghost = QPointF(f.w / 2 + look.x * tall * place, bar + tall / 2 + look.y * tall * place)
                p.drawImage(QRectF(ghost.x() - r, ghost.y() - r, r * 2, r * 2), _disc(f.other.rgb(), True))

    def _finish(self, p, f, bar, tall):
        """The film itself: its grain, and the frame's bars."""
        tick = 0 if f.reduced else math.floor(f.seconds * 24) % 997
        grain = QBrush(_grain())
        grain.setTransform(QTransform.fromTranslate(int(chance(tick + .2) * 512), int(chance(tick + .6) * 512))
                           * QTransform.fromScale(1 / f.dpr, 1 / f.dpr))
        p.fillRect(QRectF(0, bar, f.w, tall), grain)
        if bar:
            soft = f.h * .022
            for edge, end in ((bar, 1), (f.h - bar, -1)):
                shade = QLinearGradient(0, edge, 0, edge + end * soft)
                shade.setColorAt(0, QColor(0, 0, 0))
                shade.setColorAt(1, QColor(0, 0, 0, 0))
                p.fillRect(QRectF(0, min(edge, edge + end * soft), f.w, soft), shade)
            p.fillRect(QRectF(0, 0, f.w, bar), QColor("#000"))
            p.fillRect(QRectF(0, f.h - bar, f.w, bar), QColor("#000"))

    # Desktop lyrics

    def _float(self, p, f):
        """Only the words: lit as they are sung, with enough dark round them to read on white."""
        k = bisect_right(self.starts, f.position) - 1
        if k < 0 or self.takes[k].kind == TITLE:
            return
        take = self.takes[k]
        gone = smooth((f.position - take.rest) / .8)
        if gone >= 1:
            return
        key = "float", take.number, f.w, f.h
        if key not in self.plates:
            face, terms = self.faces[1], _capped(take.terms)
            rows, size = _best_rows(terms, face, .06, f.w * .86, f.h * .62, .5, f.h * .2, 4)
            size = min(size, f.h * .36)
            pieces, box = _set(rows, face, [size] * len(rows), .06, .5)
            self.plates[key] = Plate(pieces, box)
            while len(self.plates) > 4:
                self.plates.popitem(last=False)
        plate = self.plates[key]
        dye = self.dye.take((f.main, f.other), f.cut)
        view = QTransform().translate(f.w / 2, f.h / 2)
        with _kept(p):
            p.setTransform(view, True)
            for index, piece in enumerate(plate.pieces):
                since = f.position - take.terms[piece.term].begin
                if since < (0. if f.reduced else -HEAD):
                    continue
                level = 1. if f.reduced else smooth((since + HEAD) / ARRIVE)
                fresh = 0. if f.reduced else math.exp(-max(0., since) / .35)
                part = piece.parts[0]
                if part.box.isEmpty():
                    continue
                pad = piece.size * .42
                box = part.box.adjusted(-pad, -pad, pad, pad)
                for glow in (False, True):
                    image = self.store.get((key, index, glow, f.dpr, dye[0].rgb()),
                                           lambda: self._plaque(part, box, f.dpr, dye, glow, pad))
                    p.setOpacity(level * (1 - gone) * ((.25 + .5 * fresh) if glow else 1.))
                    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus if glow
                                         else QPainter.CompositionMode.CompositionMode_SourceOver)
                    if glow:
                        p.drawImage(box, image)
                    else:
                        p.drawImage(QRectF(box.x(), box.y(), image.width() / f.dpr, image.height() / f.dpr), image)
                self.hit(piece.box, take.line, view)

    def _plaque(self, part, box, dpr, dye, glow, pad):
        """A word in soft dark, or only the light it gives off."""
        image = QImage(max(1, math.ceil(box.width() * dpr)), max(1, math.ceil(box.height() * dpr)),
                       QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)

        def ink(colour):
            pen = QPainter(image)
            pen.setRenderHint(QPainter.RenderHint.Antialiasing)
            pen.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            pen.scale(dpr, dpr)
            pen.translate(-box.topLeft())
            pen.fillPath(part.path, colour)
            return pen
        ink(dye[0] if glow else QColor("#000")).end()
        shade = soften(image, pad * dpr * .2)
        if glow:
            return shade
        image.fill(Qt.GlobalColor.transparent)
        pen = QPainter(image)
        pen.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        for _ in range(3):
            pen.drawImage(QRectF(image.rect()), shade)
        pen.end()
        pen = ink(_lit(dye[0], .12))
        pen.end()
        return image
