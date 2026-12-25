"""Departures: a split-flap station board in a dark hall, clattering into every line as it is sung.

The song is set on the board once, in cells: rows of single letters, page after page, each cell with the
moments it flaps and what it flaps to. So the board at any moment is worked out from the song's place alone.
A camera with a long lens goes from word to word over it, at an angle, with little in focus.
"""
from bisect import bisect_right
from dataclasses import dataclass, field
from functools import lru_cache
import math
import unicodedata
from typing import NamedTuple

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTextBoundaryFinder
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter, QPainterPath, QPen,
                           QTransform)

from .film import Stage, _pixels, alpha, breath, chance, deep, fold, luminance, settle, smear, smooth, sway
from .room_light import mix


# The board, in cells: a cell is 1 wide, and everything else is measured against that.
PITCH = 1.6                    # from one row to the next, with the rail between them
TOP, HINGE, FOOT = .07, .76, 1.45      # a cell's flaps: the upper one hangs from TOP to HINGE, the lower one to FOOT
SIDE = .035                    # the gap beside them
RAIL = FOOT + .05              # where the rail begins
CAP = .9                       # how tall a capital letter is
NARROW = .75                   # letters this much narrower than the font's own, as on real boards
WIDEST = .74                   # and never wider than this
DOUBLE = 1.5                   # cells for one Chinese, Japanese or Korean letter, or an emoji
LANDSCAPE, PORTRAIT = (22, 12), (13, 18)      # letters to a row, and rows
MARGIN = 1                     # empty cells at either end of a row, and between the time and the words
REMARKS = 4                    # empty cells after the words, where a station would add a remark
SPARE = 3                      # and rows at the foot of the board that stay empty

LEAD_IN = .38                  # a word's cells start flapping at most this long before it is sung
FLIP = .05                     # seconds for one flap while a cell runs through its letters
LANDING = .105                 # and for the last one
RIPPLE, SPREAD = .026, .1      # each letter lands this long after the one before; the last at most so long after them
BOUNCE = .1
TURN = .7                      # seconds for each row of the title, where there is only one
WAVE = .85                     # seconds for a wave of flaps to cross the whole board
COOLING = .5                   # seconds for a finished line to fade from the song's colour to white

PAPER = QColor("#f3eadb")
FLAP = QColor("#28282c")
BLACK, GLEAM = QColor("#000000"), QColor("#fff2df")
WHITE, SUNG, TIME, LIT = range(4)      # what a letter is printed in: warm white, the song's colour, its second colour;
#                                        LIT is an empty flap in full lamplight

GLIDE = .44                    # the camera looks this far ahead of the voice
READ = .32                     # the last word of a row is looked at for this long, if there is time
HURRY = .42                    # with less than this between two rows, both of them stay in the picture
RETURN = .34                  # and leaves for the next row this long before its first word
PULL = .34                     # a word is brought into focus this long before it is sung
GRASP, RELEASE = 18., 6.5      # how briskly the focus takes in the next word, and how gently it lets go of the last
SNATCH = 45.                   # and how briskly where a line begins with no time for that
RETURNS = .07                  # seconds for the crisp letters to go in a whip, and to come back after it
ROOM = .74                     # cells across the picture for each one sung in a second: quick lines are seen from afar
LENS = 1.55                    # how far away the camera stands, in widths of the picture: less is a steeper perspective
APERTURE = .072               # how soft things get with their distance from the words in focus
ASIDE = .036                   # and how far off a row counts as being for each row it is away, as a share of that distance
SOFTEST = .125                 # but never softer than this, in cells
LEAST = .8                     # how soft the small picture is itself, in its pixels, before it is enlarged
SPREAD_OUT = 1.7, 3.6, 7.2, 14.4      # and the lens's own copies of it: each half as large as the one before
CRISP = 2.                     # with this much softness, in device pixels, nothing is left of the crisp letters over it
SIZES = 480, 365, 275, 210, 160, 120, 90, 70, 55, 40, 30, 25     # pixels to a cell that lettering is kept at: a row of any
#                                                                of them is a whole number of pixels high
FINE = 200                     # cells smaller than this are drawn at least so large first, or their thin lines are lost
CLOSE = .86                    # and how much of its true size is enough to draw a cell from
STREAK = .34                   # a cell running through its letters is smeared by the fall of its flaps, this far
PASSING = 17.                  # seconds for the lamp to go along an empty board and back
LIGHT = 48                     # the lamp's light is worked out at this many places across the picture
THREE = 88                     # empty cells smaller than this are drawn three at a time
SMALL = 56                     # and a flap narrower than this is drawn in fewer strokes
FRESH = 260_000                # pixels of new cells to draw in one frame, while older ones can stand in
COARSE = 240_000               # pixels of the small picture that goes through the lens
FLAT = 900_000                 # and at most so many of the board as it lies flat, before it is stood up in that picture;
SHARP = 1.                     # what is in focus gets more in a large picture: this many for each of its pixels
LAID = 3_500_000               # but with at most so many for the whole of it, all of it is kept from frame to frame
GRID = 48                      # and the lens is worked out at this many places across it


# --- the words as flaps ------------------------------------------------------------------

class Flap(NamedTuple):
    text: str
    wide: float = 1.
    whole: bool = False        # a word that cannot be taken apart, on one long flap


class Item(NamedTuple):
    """One printed flap on its place in a row."""
    x: float
    flap: Flap
    ink: int
    land: float | None = None  # when it has to be there; None: with the wave that brings the page
    lead: float = 0.           # how long before that it may start
    due: float = -math.inf     # when the word it belongs to is sung


class Call(NamedTuple):
    """Letters sung together, usually one word: what the camera looks at."""
    begin: float
    finish: float
    row: int
    left: float
    right: float


NOTHING = Flap("")
BLANK = (NOTHING, WHITE)
EMPTY = (Flap("", 3., True), WHITE)          # three empty cells in a row


def clusters(text):
    """What a reader calls letters: accents, joined emoji and the like stay with theirs."""
    finder, raw, start, result = QTextBoundaryFinder(QTextBoundaryFinder.BoundaryType.Grapheme, text), \
        text.encode("utf-16-le", "surrogatepass"), 0, []
    while (end := finder.toNextBoundary()) > start:
        result.append(raw[start * 2:end * 2].decode("utf-16-le", "replace"))
        start = end
    return result


def _double(letter):
    return "\ufe0f" in letter or unicodedata.east_asian_width(letter[0]) in "WF" or ord(letter[0]) >= 0x1f000


def _separate(ch):
    """Whether this letter can stand on a flap of its own. Arabic, Devanagari, Thai and others join or stack."""
    code = ord(ch)
    return (code < 0x590 or 0x10a0 <= code <= 0x11ff or 0x1c80 <= code <= 0x1cbf or 0x1d00 <= code <= 0x2fff
            or unicodedata.east_asian_width(ch) in "WF" or 0xa640 <= code <= 0xa7ff or 0xab30 <= code <= 0xab6f
            or 0xfb00 <= code <= 0xfb17 or 0xfe00 <= code <= 0xfe0f or code >= 0x1f000)


def _capital(letter):
    """The letter as the board prints it; a few become two."""
    code = ord(letter[0])
    if code < 0x590 or 0x1e00 <= code <= 0x1fff or 0xfb00 <= code <= 0xfb17:
        letter = letter.upper()
    return [unicodedata.normalize("NFC", part) for part in clusters(letter)]


def _whole_face():
    face = QFont("Segoe UI")
    face.setWeight(QFont.Weight.DemiBold)
    face.setPixelSize(200)
    face.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return face


def _long(text):
    """A whole word's flap: as many cells as it needs."""
    length = QFontMetricsF(_whole_face()).horizontalAdvance(text) / 200 * 1.12
    return Flap(text, float(max(2, math.ceil(length + .45))), True)


def flaps(word, columns):
    """[(flap, place of its first letter in the word)] for a written word."""
    letters, at, result = clusters(word), 0, []
    if all(_separate(ch) for letter in letters for ch in letter[:1]):
        for letter in letters:
            if letter.strip():
                result += [(Flap(part, DOUBLE if _double(part) else 1.), at) for part in _capital(letter)]
            at += len(letter)
        return result
    whole = _long(word)
    if whole.wide <= columns or not any(0x0e00 <= ord(ch) <= 0x0eff or 0x1000 <= ord(ch) <= 0x109f
                                        or 0x1780 <= ord(ch) <= 0x17ff for ch in word):
        return [(whole._replace(wide=min(whole.wide, float(columns))), 0)]
    # Thai and its neighbours are written without spaces: a few of their letters to a flap.
    for start in range(0, len(letters), 7):
        part = "".join(letters[start:start + 7])
        result.append((_long(part), at))
        at += len(part)
    return result


class _Block(NamedTuple):
    """Flaps that stay together on a row, sung together."""
    word: int
    flaps: tuple
    width: float
    begin: float
    finish: float
    apart: bool                # a space before it, unless it starts the row


def blocks(words, columns):
    result = []
    for number, word in enumerate(words):
        printed = flaps(word.text, columns)
        long = sum(flap.wide for flap, _ in printed) > columns
        # Without spaces between words a whole line can be one "word": then every syllable has its own moment.
        spelled = any(flap.wide == DOUBLE or flap.whole for flap, _ in printed) and len(printed) > 1
        groups = []
        for flap, at in printed:
            begin = word.begin
            if spelled:
                begin = next((moment for letters, moment in word.pieces if letters > at), begin)
            closing = flap.text in "、。，．！？」』）】〉》…ー〜,.!?;:)]}\"”’'"
            wide = sum(item.wide for item in groups[-1][0]) if groups else 0
            hyphened = long and groups and groups[-1][0][-1].text in "-‐–—/"
            if groups and wide + flap.wide <= columns and not hyphened and (closing or not spelled):
                groups[-1][0].append(flap)
            else:
                groups.append(([flap], begin))
        for k, (members, begin) in enumerate(groups):
            finish = groups[k + 1][1] if k + 1 < len(groups) and groups[k + 1][1] > begin else word.finish
            result.append(_Block(number, tuple(members), sum(flap.wide for flap in members), begin, max(begin, finish),
                                 number > 0 and k == 0))
    return result


def rows_of(line, columns, ends=()):
    """The blocks of a line as rows, broken where it reads best: even lengths, and at the singer's own pauses."""
    best = [(0., 0)]
    for end in range(1, len(line) + 1):
        choices, width = [], 0.
        for start in range(end - 1, -1, -1):
            width += line[start].width + (line[start + 1].apart if start + 1 < end else 0)
            if width > columns and start < end - 1:
                break
            cost = best[start][0] + .5 + .8 * (max(0., columns - width) / columns) ** 2
            if end < len(line):
                cost += .5 * (not line[end].apart) - .22 * (line[end].word in ends)
            choices.append((cost, start))
        best.append(min(choices))
    result, end = [], len(line)
    while end:
        start = best[end][1]
        result.append(line[start:end])
        end = start
    return result[::-1]


def _backwards(text):
    first = next((kind for kind in map(unicodedata.bidirectional, text) if kind in ("L", "R", "AL")), "L")
    return first != "L"


# --- the board ---------------------------------------------------------------------------

class Flutter(NamedTuple):
    """One cell running through its letters: faces[k] falls between times[k] and times[k + 1]."""
    times: tuple
    faces: tuple               # (flap, ink) each
    due: float                 # the moment it stands for: with reduced motion it all happens then


@dataclass
class Cell:
    x: float
    wide: float
    enter: float               # when this page takes the cell over from the page before
    first: tuple
    flutters: list
    cool: float
    look: int                  # which of a few slightly different flaps it is made of
    shade: float               # and how squarely it faces the light


@dataclass
class Row:
    verse: int
    line: int
    items: list
    cool: float = math.inf     # when it is finished and turns white

    @property
    def span(self):
        words = [item for item in self.items if item.ink != TIME]
        return (words[0].x, words[-1].x + words[-1].flap.wide) if words else (0., 0.)


@dataclass
class Page:
    """Everything the board says between two waves."""
    start: float
    wave: float
    rows: dict = field(default_factory=dict)
    clear: float = math.inf    # a break empties the board
    sweep: float = 0.
    quiet: bool = False        # only what was on it is wiped: no storm of letters


class Shot(NamedTuple):
    """What the camera does for one line, for the title or through a break."""
    start: float
    end: float
    haste: float
    kind: str                  # title, giant, word, angle, low, row, board, rest
    calls: tuple
    rows: tuple                # first and last
    span: tuple                # the leftmost and rightmost letters
    number: int
    verse: int
    tight: bool = False        # no time for the camera to come back for a second row: all of it stays in view


class Board:
    """The whole song on the board."""

    def __init__(self, script, columns, rows, single=False):
        self.script, self.columns, self.rows, self.single = script, columns, rows, single
        last = max((verse.finish for verse in script.verses), default=0.)
        self.clock = 0 if single else 5 if last >= 600 else 4
        self.left = 0 if single else MARGIN * 2 + self.clock
        self.width = self.left + columns + (0 if single else REMARKS)
        self.drum = tuple("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
        self.doubles, self.wholes = (), ()
        self.pages, self.shots, self._cells, self._runs, self._resting = [], [], {}, {}, {}
        self._set()
        self.starts = [page.start for page in self.pages]
        self.cuts = [shot.start for shot in self.shots]

    # Setting the song

    def _set(self):
        script, printed = self.script, []
        for verse in script.verses:
            line = blocks(verse.words, self.columns)
            printed.append(rows_of(line, self.columns, {start for start, _ in verse.phrases}))
        used = {flap for rows in printed for row in rows for block in row for flap in block.flaps}
        own = sorted({flap.text for flap in used if flap.wide == 1. and not flap.whole and flap.text.isalpha()})
        if own and not any(letter in self.drum for letter in own):
            self.drum = tuple(own)
        self.doubles = tuple(sorted(flap.text for flap in used
                                    if flap.wide == DOUBLE and not flap.whole and not _is_picture(flap.text)))
        self.wholes = tuple(sorted({flap.text for flap in used if flap.whole}))
        first = script.verses[0] if script.verses else None
        self._title(max(first.turn, first.begin - .46) if first else math.inf)
        previous, at, before = None, 0, None
        for verse, rows in zip(script.verses, printed):
            rested = previous is None or verse.section != previous.section
            room = self.rows - SPARE if not self.single else 1
            turned = self.single
            if rested and not self.single:
                if previous is None:        # the title stands until the last moment
                    self._page(self.shots[0].end, quiet=True)
                else:
                    self._page(verse.turn - max(0., min(WAVE + .1, (verse.turn - previous.finish - .4) * .3)))
                at, turned = (2 if len(rows) < room - 2 else 1), True
            elif not self.single and at + len(rows) > room and (len(rows) <= room - 2 or at > room - 2):
                at, turned = self._page(verse.turn, before), True
            calls, placed = [], []
            for number, row in enumerate(rows):
                begin = row[0].begin
                if self.single:
                    past = self.last if self.pages[1:] or placed else -math.inf
                    self._page(max(past + .1, begin - LEAD_IN) if past + .1 < begin else begin)
                    at = 0
                elif at >= room:
                    at = self._page(min(begin, max(calls[-1].begin + .1, begin - .5)), before)
                    turned = True
                before = self._row(verse, row, at, number == 0, calls)
                placed.append((at, before))
                self.last = row[-1].begin
                at += 1
            for page in self.pages:
                for row in page.rows.values():
                    if row.verse == verse.number:
                        row.cool = min([row.cool, verse.finish + .3] if verse is script.verses[-1]
                                       else [row.cool, max(verse.words[-1].begin + .2,
                                                           script.verses[verse.number + 1].turn)])
            self._shot(verse, calls, turned and not rested)
            previous = verse
        self._breaks()

    def _title(self, until):
        """The song's name over the middle rows, and who made it under them; on a single row, one after the other."""
        page = Page(-.45, min(.8, max(.05, until * .3)))
        self.pages.append(page)
        script, wide = self.script, self.width - (0 if self.single else 2)
        written = [(script.title, WHITE), (script.artist, SUNG)]
        rows = []
        for text, ink in written:
            words = [_Heard(word, 0.) for word in text.split()]
            lines = rows_of(blocks(words, wide), wide) if words else []
            rows += [(line, ink) for line in lines[:3]]
        if self.single:
            # Each long enough to read: what there is no time for is left out.
            rows = rows[:max(1, int(min(until, 99.) / TURN))]
            pause = min(3., until / max(1, len(rows)))
        at = 0 if self.single else max(1, (self.rows - len(rows)) // 2)
        spans = []
        for number, (line, ink) in enumerate(rows):
            if at >= self.rows and not self.single:
                break
            if self.single and number:
                self._page(number * pause)
                self.last, page, at = number * pause, self.pages[-1], 0
            width = sum(block.width + (block.apart and k > 0) for k, block in enumerate(line))
            mirrored = _backwards(line[0].flaps[0].text)
            row = Row(-1, -1, self._place(line, (self.width - width) // 2, ink, mirrored, None, []))
            page.rows[at] = row
            spans.append((at, *row.span))
            at += 1
        box = ((spans[0][0], spans[-1][0]), (min(s[1] for s in spans), max(s[2] for s in spans))) if spans else \
            ((self.rows // 2,) * 2, (self.left, self.width))
        self.shots.append(Shot(-math.inf, until, 7.5, "title", (), *box, 0, -1))

    def _page(self, start, before=None, quiet=False):
        """A wave turns the board to its next page, and the line before, if any, moves up. Returns the free row."""
        start = max(start, self.pages[-1].start + .05)
        page = Page(start, .06 if self.single else .3 if quiet else WAVE, quiet=quiet)
        at = 1
        if before is not None:
            old = self.pages[-1]
            kept = [row for _, row in sorted(old.rows.items()) if row.verse == before.verse][-2:]
            for row in kept:
                items = [item._replace(land=None, ink=WHITE if item.ink == SUNG else item.ink) for item in row.items]
                page.rows[at] = Row(row.verse, row.line, items, -math.inf)
                at += 1
        self.pages.append(page)
        return at

    def _place(self, line, x, ink, mirrored, lead, calls, at=0):
        """Items for one row of blocks from column x; right to left the row is mirrored."""
        items, start = [], x
        width = sum(block.width + (block.apart and k > 0) for k, block in enumerate(line))
        for k, block in enumerate(line):
            x += block.apart and k > 0
            left = start + width - (x - start) - block.width if mirrored else x
            place, ripple = left, min(RIPPLE, SPREAD / max(1, len(block.flaps) - 1))
            for order, flap in enumerate(block.flaps):
                share = order / max(1, len(block.flaps) - 1)       # the end of a word waits for its beginning
                items.append(Item(place, flap, ink) if lead is None else
                             Item(place, flap, ink, block.begin + order * ripple, lead[k] * (1 - .42 * share),
                                  block.begin))
                place += flap.wide
            calls.append(Call(block.begin, block.finish, at, left, left + block.width))
            x += block.width
        return sorted(items)

    def _row(self, verse, line, at, first, calls):
        page, mirrored = self.pages[-1], _backwards(verse.text)
        width = sum(block.width + (block.apart and k > 0) for k, block in enumerate(line))
        x = self.left + ((self.columns - width) // 2 if self.single else self.columns - width if mirrored else 0)
        leads, past = [], calls[-1].begin if calls else verse.begin - LEAD_IN / 1.3
        for block in line:
            leads.append(min(LEAD_IN, max(.13, (block.begin - past) * 1.3)))
            past = block.begin if block.begin > past else past
        items = self._place(line, x, SUNG, mirrored, leads, calls, at)
        if first and self.clock:
            second = max(0, int(verse.begin))
            text = f"{second // 60}:{second % 60:02d}"[-self.clock:]
            land = min(verse.begin - .06, verse.turn + .45)
            items = [Item(float(MARGIN + self.clock - len(text) + k), Flap(ch), TIME, land + .04 * k, .4, verse.turn)
                     for k, ch in enumerate(text)] + items
        page.rows[at] = row = Row(verse.number, verse.line, items)
        return row

    def _shot(self, verse, calls, turned):
        """How this line is filmed: never as the line before."""
        letters = max(call.right - call.left for call in calls)
        rows = calls[0].row, max(call.row for call in calls)
        span = min(call.left for call in calls), max(call.right for call in calls)
        steps = [after.begin - before.begin for before, after in zip(calls, calls[1:])]
        jumps = [after.begin - before.begin for before, after in zip(calls, calls[1:]) if after.row != before.row]
        hurried = bool(steps) and (sum(steps) / len(steps) < .19 or min(jumps, default=1.) < .16)
        short = sum(call.right - call.left for call in calls) <= 9 and len(calls) <= 3
        past, tight = self.shots[-1].kind, min(jumps, default=1.) < HURRY
        if short and not any(step < .3 for step in steps):
            kind = "giant"
        elif turned or (hurried and rows[0] != rows[1]):
            kind = "board"
        elif hurried:
            kind = "row"
        else:
            order = ("low", "angle", "word", "board", "angle", "low", "row")
            pick = len(self.shots) % len(order)
            kind = next(k for k in order[pick:] + order[:pick] if k != past and (k != "word" or letters < 10))
        rests = {rest[1] for rest in self.script.rests}
        haste = 13. if not verse.number else max(9., verse.haste) if verse.turn not in rests else 7.5
        start = verse.turn if verse.number else self.shots[0].end
        self.shots.append(Shot(start, verse.finish, haste, kind, tuple(calls), rows, span, len(self.shots),
                               verse.number, tight))

    def _breaks(self):
        for begin, end in self.script.rests:
            if begin == -math.inf:
                continue
            page = max((p for p in self.pages if p.start <= begin), key=lambda p: p.start)
            page.clear = begin + .15
            page.sweep = min(1.9, (end - begin) * .42)
            self.shots.append(Shot(begin, end, 2.1, "rest", (), (0, self.rows - 1), (0., self.width),
                                   len(self.shots), -1))
        self.shots = [shot._replace(number=k) for k, shot in enumerate(sorted(self.shots, key=lambda shot: shot.start))]

    # What is on it when

    def _passing(self, x, row):
        """0 to 1: when a wave from the left gets to this cell."""
        return .84 * x / self.width + .1 * row / self.rows + .06 * chance(x * 3.1 + row * 17.3)

    def _through(self, flap, count, seed):
        """The letters a cell runs through on its way: those before it on the drum, as on the machine."""
        if flap.whole:
            pool = self.wholes
        elif flap.wide == DOUBLE:
            pool = self.doubles
        elif flap.text[:1].isdigit():
            pool = tuple("0123456789")
        else:
            pool = self.drum
        letter = unicodedata.normalize("NFD", flap.text)[:1]
        if flap.text in pool:
            at = pool.index(flap.text)
        else:                   # an accented letter comes after its plain one, a mark after anything
            at = pool.index(letter) + 1 if letter in pool else int(chance(seed) * 97)
        return [flap._replace(text=pool[(at - count + k) % len(pool)]) if pool else flap._replace(text="")
                for k in range(count)]

    def _flutter(self, start, land, old, new, seed, due, empty=False):
        """From one face to another by way of others: fast, each cell at its own speed, and slower at the last."""
        last = min(LANDING, (land - start) * .6)
        count = max(0, min(9, round((land - start - last) / (FLIP * (.85 + .5 * chance(seed + 2.2))))))
        paces = [.75 + .5 * chance(seed + k * 5.7) for k in range(count)]
        total, times = sum(paces) or 1., [start]
        for pace in paces:
            times.append(times[-1] + pace / total * (land - last - start))
        ink = new[1] if new[0].text else WHITE
        passed = [BLANK[0]._replace(wide=new[0].wide)] * count if empty else self._through(new[0], count, seed)
        passed = tuple((flap, ink if flap.text else WHITE) for flap in passed)
        return Flutter(tuple(times) + (land,), (old, *passed, new), due)

    def _left_on(self, page, row):
        """What each cell of a row shows as its page ends."""
        if page < 0 or self.pages[page].clear < math.inf or row not in self.pages[page].rows:
            return {}
        return {(item.x, item.flap.wide): (item.flap, item.ink) for item in self.pages[page].rows[row].items}

    def has(self, number, row):
        return (number, row) in self._cells

    def cells(self, number, row):
        """The cells of one row on one page, with all that happens to them."""
        if (number, row) in self._cells:
            return self._cells[number, row]
        page, printed = self.pages[number], self.pages[number].rows.get(row)
        old, result, x = self._left_on(number - 1, row), [], 0.
        due = [item.land for item in printed.items if item.land is not None] if printed else []
        fresh = min(due, default=math.inf) < page.start + page.wave + .7   # wiped at once, no storm between its words
        slots = []
        for item in (printed.items if printed else []):
            slots += _blanks(x, item.x) + [(item.x, item.flap.wide, item)]
            x = item.x + item.flap.wide
        for x, wide, item in slots + _blanks(x, float(self.width)):
            seed = x * 7.13 + row * 31.7 + number * 3.9
            first = old.get((x, wide), (NOTHING._replace(wide=wide), WHITE))
            blank = (NOTHING._replace(wide=wide), WHITE)
            reached = page.start + (page.wave if not fresh else min(page.wave, .2)) * self._passing(x, row)
            settled = reached + (.1 if self.single else .2 + .24 * chance(seed))
            enter, face, flutters = reached, first, []
            if item is None:
                if first[0].text or not (self.single or page.quiet):       # a space between words stays a space
                    empty = self.single or page.quiet or fresh
                    flutters.append(self._flutter(reached, settled, first, blank, seed, page.start, empty))
            elif item.land is None:
                face = item.flap, item.ink
                flutters.append(self._flutter(reached, settled + .12, first, face, seed, page.start))
            else:
                start, face = item.land - item.lead, (item.flap, item.ink)
                if settled < start - .06 and not self.single:
                    if first[0].text or not page.quiet:
                        flutters.append(self._flutter(reached, settled, first, blank, seed, page.start, page.quiet))
                    first = blank
                else:
                    start = enter = max(page.start, min(start, reached)) if not self.single else max(page.start, start)
                    start = min(start, item.land - .06)
                    enter = min(enter, start)
                flutters.append(self._flutter(start, item.land, first, face, seed + 1., item.due))
                first = old.get((x, wide), blank)
            if page.clear < math.inf:
                at = max(page.clear + page.sweep * self._passing(x, row),
                         flutters[-1].times[-1] if flutters else -math.inf)
                flutters.append(self._flutter(at, at + .22 + .3 * chance(seed + 9.), face if item else blank, blank,
                                              seed + 4., page.clear, True))
                # An empty board is never quite still.
                until = min(at + 90., self.starts[number + 1] if number + 1 < len(self.pages) else math.inf)
                at += 1.2 + 45. * chance(seed + 12.)
                while at < until - .6 and not self.single:
                    flutters.append(self._flutter(at, at + .16 + .12 * chance(at), blank, blank, seed, at, True))
                    at += 4. + 45. * chance(at + seed)
            result.append(Cell(x, wide, enter, first, flutters, printed.cool if printed else math.inf,
                               int(chance(seed * 1.7 + 5.) * LOOKS), .93 + .07 * chance(x * 5.3 + row * 11.9)))
        if len(self._cells) > self.rows * 6:
            for key in [key for key in self._cells if abs(key[0] - number) > 2]:
                del self._cells[key]
        self._cells[number, row] = result
        return result

    def run(self, x, row):
        """Three empty cells side by side, to be drawn as one."""
        if (x, row) not in self._runs:
            self._runs[x, row] = Cell(x, 3., -math.inf, EMPTY, [], math.inf, int(chance(x * 1.9 + row * 2.3) * LOOKS),
                                      .95 + .05 * chance(x * 5.3 + row * 11.9))
        return self._runs[x, row]

    def page(self, position):
        return max(0, bisect_right(self.starts, position) - 1)

    def shown(self, position, row, reduced=False):
        """The cells of a row as they are now: during a wave some still belong to the page before."""
        number = self.page(position)
        cells = self.cells(number, row)
        page = self.pages[number]
        if reduced or not number or position > page.start + page.wave * 1.05:
            return cells
        entered = [cell for cell in cells if cell.enter <= position]
        taken = {(cell.x, cell.wide) for cell in entered}
        waiting = [cell for cell in self.cells(number - 1, row) if (cell.x, cell.wide) not in taken
                   and position < page.start + page.wave * self._passing(cell.x + cell.wide, row) + .04]
        return waiting + entered

    def faces(self, position, row, reduced=False, together=False):
        """[(cell, row, face, flutter)] for a row as it is now; with `together` every three empty cells in a row are one.
        A row in which nothing moves is worked out once and stays as it is until something does."""
        key = row, reduced, together
        since, until, result = self._resting.get(key, (0., -math.inf, None))
        if since <= position < until:
            return result
        result = [(cell, row, *at_rest(cell, position, reduced)) for cell in self.shown(position, row, reduced)]
        number = self.page(position)
        page = self.pages[number]
        if not reduced and position > page.start + page.wave * 1.05 and all(each[3] is None for each in result):
            coming = [flutter.times[0] for cell, *_ in result for flutter in cell.flutters if flutter.times[0] > position]
            until = min(coming + [self.starts[number + 1] if number + 1 < len(self.pages) else math.inf])
        else:
            until = -math.inf
        if together:
            result = self._together(result)
        self._resting[key] = position, until, result
        return result

    def _together(self, found):
        """The same cells, with every three empty ones side by side as one."""
        result, k = [], 0
        while k < len(found):
            cell, row, *_ = found[k]
            run = found[k:k + 3]
            # Always the same three: a letter that starts to move must not change the look of its neighbours.
            if len(run) == 3 and not cell.x % 3 and all(
                    other.wide == 1. and other.x == cell.x + i and line == row and not face[0].text and flutter is None
                    for i, (other, line, face, flutter) in enumerate(run)):
                result.append((self.run(cell.x, row), row, EMPTY, None))
                k += 3
            else:
                result.append(found[k])
                k += 1
        return result

    def shot(self, position):
        return self.shots[max(0, bisect_right(self.cuts, position) - 1)]


class _Heard(NamedTuple):
    """A word of the title, for the same treatment as a sung one."""
    text: str
    begin: float
    finish: float = 0.
    pieces: tuple = ()


def _blanks(start, end):
    """Empty cells to fill a row between two places; half a cell where double ones leave it uneven."""
    result = []
    while start < end - 1e-6:
        wide = min(end - start, 1. if start == int(start) else .5)
        result.append((start, wide, None))
        start += wide
    return result


def at_rest(cell, position, reduced=False):
    """(the face it shows, None) or, while it moves, (the face it had, its flutter)."""
    if reduced:
        said = [flutter.faces[-1] for flutter in cell.flutters if flutter.due <= position]
        return said[-1] if said else (NOTHING._replace(wide=cell.wide), WHITE), None
    face = cell.first
    for flutter in cell.flutters:
        if position < flutter.times[0]:
            return face, None
        if position < flutter.times[-1] + BOUNCE:
            return face, flutter
        face = flutter.faces[-1]
    return face, None


def passing(flutter, position):
    """Whether the letter now giving way was only one of those on the way, not one that had been read."""
    return flutter.times[1] <= position < flutter.times[-1]


def falling(flutter, position):
    """(face in front, face coming, angle of the flap between them): 0 hangs from above, pi lies on the lower one."""
    times = flutter.times
    if position >= times[-1]:
        through = (position - times[-1]) / BOUNCE
        lifted = .34 * math.sin(math.pi * min(1., through)) * (1 - through)
        return flutter.faces[-1], flutter.faces[-1], math.pi - lifted
    k = max(0, bisect_right(times, position) - 1)
    through = (position - times[k]) / max(1e-6, times[k + 1] - times[k])
    return flutter.faces[k], flutter.faces[k + 1], math.pi * min(1., max(0., through)) ** 1.55


# --- making the flaps --------------------------------------------------------------------

LOOKS = 3


@lru_cache(maxsize=16)          # all there are, in a song with letters and words of every width: one takes 20 to 50 ms
def _wear(look, wide):
    """What years of clatter leave on a flap: grain, scuffs along it, dust. An image to lay over it."""
    size = 300
    noise = np.random.default_rng(71 + look)
    w, h = round(size * min(wide, 4.)), round(size * PITCH)
    grain = noise.normal(0, 1, (h, w)).astype(np.float32)
    # Matt plastic is uneven at every size.
    for step, share in ((3, 1.1), (9, 1.3), (40, 2.2)):
        rough = noise.normal(0, 1, (h // step + 2, w // step + 2)).astype(np.float32)
        image = QImage(np.clip(rough * 40 + 128, 0, 255).astype(np.uint8).tobytes(), rough.shape[1], rough.shape[0],
                       rough.shape[1], QImage.Format.Format_Grayscale8)
        image = image.scaled(w, h, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        grain += share * (np.frombuffer(image.bits(), np.uint8).reshape(h, image.bytesPerLine())[:, :w] / 40. - 3.2)
    value = grain * .011
    image = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    amount = np.clip(np.abs(value), 0, .22)
    light = np.where(value > 0, amount, 0.) * .8
    layers = np.stack([light * 232, light * 240, light * 255, amount * 255], -1)
    _pixels(image)[:] = np.clip(layers, 0, 255).astype(np.uint8)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    for k in range(9):          # scuffs, where a finger or the next flap has rubbed
        x, y = noise.uniform(0, w), noise.uniform(.1, 1.4) * size
        length, slant = noise.uniform(.08, .5) * size, noise.normal(0, .05)
        p.setPen(QPen(QColor(255, 246, 232, int(noise.uniform(7, 26))), noise.uniform(.6, 1.6)))
        p.drawLine(QPointF(x, y), QPointF(x + length, y + length * slant))
    p.setPen(Qt.PenStyle.NoPen)
    for k in range(16):         # dust
        p.setBrush(QColor(255, 248, 236, int(noise.uniform(14, 60))))
        radius = noise.uniform(.5, 1.5)
        p.drawEllipse(QPointF(noise.uniform(0, w), noise.uniform(0, h)), radius, radius)
    p.end()
    return image


@lru_cache(maxsize=512)
def _outline(flap):
    """A flap's lettering as an outline in cells, its middle on the hinge."""
    path = QPainterPath()
    if flap.whole or flap.wide == DOUBLE:
        path.addText(0, 0, _whole_face(), flap.text)
        box, size = path.boundingRect(), (1.12 if flap.whole else 1.06) / 200
        across = min(size, (flap.wide - .3) / max(1., box.width()))
        up = min(size, 1.16 / max(1., box.height()), across * 1.5)
        middle = HINGE - up * box.center().y() if flap.wide == DOUBLE or box.height() * up > 1. else HINGE + up * 58
        return QTransform().translate(flap.wide / 2, middle).scale(across, up).translate(-box.center().x(), 0).map(path)
    face = QFont("Arial")
    face.setWeight(QFont.Weight.Bold)
    face.setPixelSize(200)
    face.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    path.addText(0, 0, face, flap.text)
    box = path.boundingRect()
    if box.isEmpty():
        return path
    up = CAP / 143.2
    across = min(up * NARROW, WIDEST / box.width())
    lift = HINGE + CAP / 2
    highest, lowest = lift + box.top() * up, lift + box.bottom() * up
    if highest < TOP + .07:     # an accent on a capital: the letter gives way
        shrink = (lift - TOP - .07) / (lift - highest)
        up *= shrink
    elif lowest > FOOT - .06:
        lift -= lowest - FOOT + .06
    return QTransform().translate(.5, lift).scale(across, up).translate(-box.center().x(), 0).map(path)


def _streaked(image, size):
    """A cell whose letters rush past: the flaps' faces smeared up and down, the frame round them still."""
    pixels = _pixels(image)
    top, foot, reach = round(TOP * size), round(FOOT * size), max(1, round(STREAK * size / 2))
    faces = np.pad(pixels[top:foot].astype(np.float32), ((reach + 1, reach), (0, 0), (0, 0)), mode="edge").cumsum(0)
    pixels[top:foot] = ((faces[2 * reach + 1:] - faces[:-2 * reach - 1]) / (2 * reach + 1)).astype(np.uint8)
    return image


def _is_picture(text):
    return "\ufe0f" in text or any(ord(ch) >= 0x1f000 for ch in text)


def _printed(colour):
    """The colour as an ink that reads on a black flap, out at the edge of the light too."""
    for _ in range(12):
        if luminance(colour) >= .31:
            break
        colour = mix(colour, QColor("#ffffff"), .06)
    return colour


class Works:
    """Makes the pictures of cells: flaps, letters and the frame round them."""

    def __init__(self, store):
        self.store = store
        self.inks = (PAPER,) * 3
        self.rim = self.spill = PAPER
        self.bare = False
        self.papers = {}
        self.allowance = 0         # pixels that may still be drawn anew in this frame, before older pieces have to do
        self.lacking = False       # whether one had to
        self.laid, self.known = None, {}        # the board kept lying flat: what it is made for, and each row's cells on it

    def dye(self, main, other):
        inks = PAPER, _printed(main), _printed(mix(other, PAPER, .08))
        if [ink.rgb() for ink in inks] != [ink.rgb() for ink in self.inks]:
            self.inks, self.rim, self.spill = inks, mix(other, QColor("#ffffff"), .1), deep(other, .2)
            self.store.clear()
            self.laid = None

    def glint(self, size):
        """Light on the edges of one cell's flaps, and nothing else."""
        def make():
            image = QImage(size, max(1, round(PITCH * size)), QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(Qt.GlobalColor.transparent)
            p = QPainter(image)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.scale(size, size)
            for lip, thick, level in ((HINGE - .02, .036, 1.), (HINGE - .1, .12, .2), (FOOT - .03, .05, .7),
                                      (TOP + .02, .03, .45)):
                sheen = QLinearGradient(SIDE, 0, 1 - SIDE, 0)
                for place, share in ((0, 0.), (.2, .8), (.6, 1.), (1, 0.)):
                    sheen.setColorAt(place, alpha(QColor("#fff0d8"), level * share))
                p.fillRect(QRectF(SIDE, lip - thick / 2, 1 - 2 * SIDE, thick), sheen)
            p.end()
            return image
        return self.store.get(("glint", size), make)

    def sheet(self, wide, tall, use=0, larger=0):
        """A picture every frame needs again, kept so that its memory is: the one it starts on, or a copy of the lens.
        `larger`: it may be larger than that, up to so many pixels, where the size changes all the time."""
        paper = self.papers.get(use)
        if larger and paper is not None and paper.width() * paper.height() <= larger:
            wide, tall = max(wide, paper.width()), max(tall, paper.height())
        if paper is None or (paper.width(), paper.height()) != (wide, tall):
            paper = self.papers[use] = QImage(wide, tall, QImage.Format.Format_ARGB32_Premultiplied)
        return paper

    def cell(self, face, look, size, run=False, passing=False):
        """One whole cell with this face, streaked if it runs through its letters. A letter passing by can be left out."""
        size, look = _enough(size, look, run, face[0].wide, not face[0].text)
        key = "cell", face, look, size, run
        if self.allowance <= 0 and key not in self.store:
            near = next((other for streaked in (run, False) for made in SIZES for kind in range(LOOKS)
                         if (other := ("cell", face, kind, made, streaked)) in self.store), None)
            self.lacking = self.lacking or near is not None or passing
            if near:
                key = near
            elif passing and face[0].text:
                return self.cell((NOTHING._replace(wide=face[0].wide), WHITE), look, size, run)
        return self.store.get(key, lambda: self._cell(face, look, size, run))

    def has(self, face, look, size):
        size, look = _enough(size, look, False, face[0].wide, not face[0].text)
        return ("cell", face, look, size, False) in self.store

    def _cell(self, face, look, size, run=False):
        if run:
            return _streaked(self._cell(face, look, size), size)
        (text, wide, whole), ink = face
        if whole and not text:      # a run of empty cells
            image, one = self._sheet(wide, size), Flap("")
            p = QPainter(image)
            for k in range(round(wide)):
                p.drawImage(QRectF(k * size, 0, size, image.height()),
                            self._cell((one, ink), (look + k) % LOOKS, size))
            p.end()
            return image
        self.allowance -= round(size * size * wide * PITCH)
        under, over = self._body(wide, look, size)
        if not text:
            image = under.copy()
            p = QPainter(image)
        else:
            image = under.copy()
            p = QPainter(image)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
            p.save()
            p.scale(size, size)
            if _is_picture(text):
                font = QFont("Segoe UI Emoji")
                font.setPixelSize(100)
                box = QFontMetricsF(font).tightBoundingRect(text)
                scale = 1.05 / max(1., box.width(), box.height())
                p.translate(wide / 2, HINGE)
                p.scale(scale, scale)
                p.setFont(font)
                p.setPen(self.inks[ink])
                p.drawText(QPointF(-box.center().x(), -box.center().y()), text)
            else:
                p.fillPath(_outline(face[0]), self.inks[ink])
            p.restore()
        p.drawImage(0, 0, over)
        p.end()
        if not text and ink == LIT:
            pixels = _pixels(image)
            pixels[:] = np.minimum(pixels * np.array([1.62, 1.86, 2.05, 1.], np.float32), 255).astype(np.uint8)
        return image

    def _body(self, wide, look, size):
        """(the flaps themselves, the light and wear that lie over the letter as well) of an empty cell."""
        if ("over", wide, look, size) not in self.store:
            self.allowance -= round(size * size * wide * PITCH)
        under = self.store.get(("under", wide, look, size), lambda: self._fine(self._under, wide, look, size))
        over = self.store.get(("over", wide, look, size), lambda: self._fine(self._over, wide, look, size))
        return under, over

    @staticmethod
    def _fine(draw, wide, look, size):
        """A small picture is drawn larger first. The rail and the lips of the flaps are thinner than its pixels: drawn
        as small as that they would be brighter at one size than at the next, and flash as the camera comes closer."""
        times = max(1, min(math.ceil(FINE / size), int(1500 / (size * max(1., wide)))))
        image = draw(wide, look, size * times)
        return image if times == 1 else image.scaled(
            max(1, round(wide * size)), max(1, round(PITCH * size)), Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation).convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)

    def _sheet(self, wide, size):
        image = QImage(max(1, round(wide * size)), max(1, round(PITCH * size)),
                       QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent if self.bare else QColor("#070709"))
        return image

    def _halves(self, wide):
        """The two flaps' outlines: notched beside the hinge, where the pins are."""
        left, right, notch, slit = SIDE, wide - SIDE, .055, .009
        upper, lower = QPainterPath(), QPainterPath()
        upper.addRoundedRect(QRectF(left, TOP, right - left, HINGE - slit - TOP), .035, .035)
        lower.addRoundedRect(QRectF(left, HINGE + slit, right - left, FOOT - HINGE - slit), .035, .035)
        gaps = QPainterPath()
        for x in (left - .01, right - notch + .01):
            gaps.addRect(QRectF(x, HINGE - .075, notch, .15))
        return upper.subtracted(gaps), lower.subtracted(gaps)

    def _under(self, wide, look, size):
        image = self._sheet(wide, size)
        p = QPainter(image)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(size, size)
        p.setPen(Qt.PenStyle.NoPen)
        shade = (1.05, .94, 1.)[look]
        upper, lower = self._halves(wide)
        if self.bare:           # on the desktop the dark between the flaps belongs to the cell
            p.setBrush(QColor("#0a0a0c"))
            p.drawRoundedRect(QRectF(0, TOP - .05, wide, FOOT - TOP + .1), .07, .07)
        # The stacks behind: the edges of flaps still to come show above and below.
        for k in range(3):
            p.setBrush(QColor.fromRgbF(*(.1 + .025 * k,) * 2, .108 + .026 * k))
            p.drawRoundedRect(QRectF(SIDE + .012, TOP - .024 + k * .008, wide - 2 * SIDE - .024, .1), .03, .03)
            p.drawRoundedRect(QRectF(SIDE + .012, FOOT - .076 - k * .008 + .024, wide - 2 * SIDE - .024, .1), .03, .03)
        for path, ends, levels in ((upper, (TOP, HINGE), (.78, 1.16)), (lower, (HINGE, FOOT), (1.22, .84))):
            fill = QLinearGradient(0, ends[0], 0, ends[1])
            for place, level in enumerate(levels):
                fill.setColorAt(place, QColor.fromRgbF(*(min(1., v * level * shade) for v in FLAP.getRgbF()[:3])))
            p.fillPath(path, fill)
        # Brass pins the flaps turn on.
        for x in (SIDE + .004, wide - SIDE - .034):
            pin = QLinearGradient(0, HINGE - .055, 0, HINGE + .055)
            for place, colour in ((0, "#0d0c0b"), (.3, "#6b6257"), (.42, "#b9ab95"), (.6, "#4a433b"), (1, "#0b0a09")):
                pin.setColorAt(place, QColor(colour))
            p.fillRect(QRectF(x, HINGE - .055, .03, .11), pin)
        if not self.bare:
            self._rail(p, wide)
        p.end()
        return image

    @staticmethod
    def _rail(p, wide):
        """The metal between two rows, and the thin posts between two cells."""
        rail = QLinearGradient(0, FOOT + .055, 0, PITCH + .012)
        for place, colour in ((0, "#050506"), (.12, "#85868c"), (.2, "#45464c"), (.62, "#28292d"), (.9, "#19191d"),
                              (1, "#08080a")):
            rail.setColorAt(place, QColor(colour))
        p.fillRect(QRectF(0, FOOT + .055, wide, PITCH - FOOT), rail)
        for x in (0., wide - .012):
            p.fillRect(QRectF(x, 0, .012, FOOT + .05), QColor("#141418"))
        p.setBrush(QColor("#0a0a0b"))
        for x in (0., wide):
            p.drawEllipse(QPointF(x, FOOT + .115), .02, .02)

    def _over(self, wide, look, size):
        image = QImage(max(1, round(wide * size)), max(1, round(PITCH * size)),
                       QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        p = QPainter(image)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.scale(size, size)
        upper, lower = self._halves(wide)
        p.save()
        p.setClipPath(upper.united(lower))
        wear = _wear(look, min(4., max(1., wide)))
        p.drawImage(QRectF(0, 0, max(1., wide), PITCH), wear)
        # The frame shades the top of the upper flap, and the upper flap the top of the lower one.
        for top, reach, depth in ((TOP, .3, .62), (HINGE, .15, .6)):
            shadow = QLinearGradient(0, top, 0, top + reach)
            for place, level in ((0, 1.), (.35, .5), (1, 0.)):
                shadow.setColorAt(place, QColor.fromRgbF(0, 0, 0, depth * level))
            p.fillRect(QRectF(0, top, wide, reach), shadow)
        # A little gloss: the light above lies along the belly of each flap, never quite in the same place.
        shift = (.0, .1, -.07)[look]
        for top, bottom, level in ((HINGE - .56 + shift * .5, HINGE + .04, .105),
                                   (HINGE + .04, HINGE + .6 + shift, .08)):
            gloss = QLinearGradient(0, top + .06, wide * .04, bottom - .02)
            for place, share in ((0, 0.), (.3, .45), (.62, 1.), (1, 0.)):
                gloss.setColorAt(place, alpha(QColor("#fff3e2"), level * share))
            p.fillRect(QRectF(0, top, wide, bottom - top), gloss)
        # The song's colour comes from the side, and catches what stands out.
        spill = QLinearGradient(wide, 0, wide - .34, 0)
        spill.setColorAt(0, alpha(self.rim, .08))
        spill.setColorAt(1, alpha(self.rim, 0.))
        p.fillRect(QRectF(wide - .34, 0, .34, PITCH), spill)
        p.restore()
        for y, level in ((HINGE - .0135, .2), (FOOT - .008, .12)):
            p.fillRect(QRectF(SIDE + .06, y, wide - 2 * SIDE - .12, .007), alpha(QColor("#fff3e2"), level))
        p.fillRect(QRectF(wide - SIDE - .008, TOP + .05, .008, HINGE - TOP - .13), alpha(self.rim, .42))
        p.fillRect(QRectF(wide - SIDE - .008, HINGE + .08, .008, FOOT - HINGE - .13), alpha(self.rim, .42))
        p.end()
        return image


# --- filming it --------------------------------------------------------------------------

def _lens(x, y):
    """How bright a place in the picture may be, 0 to 1 across and down it: the light falls off towards the edges."""
    return np.clip(1.03 * np.exp(-np.abs((x - .5) / .57) ** 3.8 - np.abs((y - .43) / .6) ** 3.4), 0, 1)


def _between(a, b, share):
    return a + (b - a) * share


class DeparturesStage(Stage):
    def __init__(self):
        super().__init__()
        self.works = Works(self.store)
        self.board = None
        self.turned = [0., 0., 0., 0.]          # yaw and pitch in degrees, and how fast each changes
        self.focus = [0.] * 6                   # what is in focus: from and to which cell and row, how shallow, how well lit
        self.pulling = [0.] * 6                 # and how fast each of these changes
        self.crispness = 1.                     # how much of the crisp letters is seen: none in a whip
        self.swell = 0.                         # how much the lamp gives with the beat: a lamp has no hard edges in time

    def begin(self):
        self.board = None

    # The board for this window

    def _board(self, f):
        if f.floating:
            wanted = (max(6, min(24, int(f.w * .94 / max(1., f.h * .4 / (FOOT - TOP))))), 1)
        else:
            wanted = PORTRAIT if f.w < f.h * .9 else LANDSCAPE
        if self.board is None or (self.board.columns, self.board.rows) != wanted:
            self.board = Board(self.script, *wanted, f.floating)
            self.works.bare = f.floating
            self.store.clear()
            self.camera.placed = False
        return self.board

    # The camera

    @staticmethod
    def _look(shot, position):
        """Where the camera looks: (middle, row, left end, right end) of what is sung over the next moments, blended."""
        calls = shot.calls
        if not calls:
            return (sum(shot.span) / 2, sum(shot.rows) / 2, *shot.span)
        begins, total = [call.begin for call in calls], [0.] * 4
        first, last, _ = DeparturesStage._row_at(calls, position)
        for k in range(11):
            call = calls[min(last, max(first, bisect_right(begins, position + GLIDE * k / 10) - 1))]
            weight = .1 * (1 - math.cos(math.tau * (k + .5) / 11)) / 1.1
            for i, value in enumerate(((call.left + call.right) / 2, call.row, call.left, call.right)):
                total[i] += value * weight
        return tuple(total)

    @staticmethod
    def _row_at(calls, position):
        """(first call, last call, since when) of the row the camera is on; it leaves for the next at the last."""
        first, since = 0, -math.inf
        for k in range(1, len(calls)):
            if calls[k].row != calls[k - 1].row:
                past, begin = calls[k - 1].begin, calls[k].begin
                leaves = max(past + min(READ, (begin - past) * .7), begin - RETURN)
                if position < leaves:
                    return first, k - 1, since
                first, since = k, leaves
        return first, len(calls) - 1, since

    @staticmethod
    def _sharp(shot, position):
        """What is to be in focus, as one box: (left, right, first row, last row) round this word and the next one."""
        calls = shot.calls
        if not calls:
            return (*shot.span, *shot.rows)
        at = max(0, bisect_right([call.begin for call in calls], position) - 1)
        seen = [calls[at]] + [call for call in calls[at + 1:at + 5] if call.begin - position < PULL]
        return (min(call.left for call in seen), max(call.right for call in seen),
                min(call.row for call in seen), max(call.row for call in seen))

    def _pull(self, f, goal, grasp):
        """Pull the focus on. There is one zone of it, as in any lens: it opens to take in the next word, then closes
        behind the last one, so nothing between two words that are in focus can be out of it."""
        for k, wanted in enumerate(goal):
            here = self.focus[k]
            if f.cut:
                self.focus[k], self.pulling[k] = wanted, 0.
                continue
            opens = wanted < here if k in (0, 2) else wanted > here
            self.focus[k], self.pulling[k] = settle(here, self.pulling[k], wanted, f.elapsed,
                                                    grasp if opens and k != 4 else RELEASE)

    def _aim(self, f, shot):
        """(x, y, pixels to a cell, yaw, pitch, what is in focus, how shallow) the camera wants now."""
        board, side = self.board, 1. if shot.number % 2 else -1.
        x, row, left, right = self._look(shot, f.position)
        wide = shot.span[1] - shot.span[0]
        rows = shot.rows[1] - shot.rows[0] + 1
        tallest = f.h * .6 / (FOOT - TOP)
        spin = chance(shot.number * 1.3)
        kind = "board" if f.reduced and shot.calls else shot.kind
        longest = max((call.right - call.left for call in shot.calls), default=wide)
        middle, centre = sum(shot.span) / 2, sum(shot.rows) / 2
        focus, depth = self._sharp(shot, f.position), 1.
        rate = sum(call.right - call.left for call in shot.calls)
        rate /= max(.3, shot.end - shot.calls[0].begin) if shot.calls else 1.
        if kind == "giant":
            size = min(tallest * 1.16, f.w * .86 / (right - left + .2))
            yaw, pitch, depth = 9 + 9 * spin, 5 - 12 * spin, 2.2
        elif kind == "word":
            size = min(tallest * .74, f.w * .9 / max(longest + .8, 7.5, rate * ROOM))
            yaw, pitch = 13 + 8 * spin, 5 - 14 * spin
        elif kind == "angle":
            size = min(tallest * .66, f.w * .88 / max(longest + .8, 8.8, rate * ROOM))
            yaw, pitch = 28 + 7 * spin, 4 - 8 * spin
        elif kind == "low":     # from below, with what was sung before towering over it
            size = min(tallest * .62, f.w * .88 / max(longest + .8, 9.4, rate * ROOM))
            yaw, pitch, row = 22 + 8 * spin, -31., row - .13 * f.h / (size * PITCH)
        elif kind == "row":
            size = min(tallest * .6, f.w * .9 / max(min(wide + 1.2, 17.), longest + .8, 11, rate * ROOM))
            x, row = _between(middle, x, .45), row - .07 * f.h / (size * PITCH)
            yaw, pitch, depth = 12 + 10 * spin, 9 - 18 * spin, .8
        elif kind == "board":
            size = min(tallest * .5, f.w * .9 / (wide + 2.4), f.h * .66 / (rows * PITCH), f.h / (5 * PITCH))
            x, row = _between(middle, x, .2), _between(centre, row, .4) - .07 * f.h / (size * PITCH)
            yaw, pitch, depth = 15 + 6 * spin, -13., .55
        elif kind == "title":
            pushed = smooth(f.position / max(.1, min(shot.end, 6.)))
            size = min(tallest * .7, f.w * (.78 + .08 * pushed) / (wide + 1.))
            yaw, pitch, depth = 21 - 11 * pushed, -9., .8
        else:                   # a break: the whole board, from below, and slowly along it
            gone = min(1., max(0., (f.position - shot.start) / min(12., shot.end - shot.start)))
            size = min(f.w * 1.1 / board.width, f.h * .98 / (board.rows * PITCH))
            x, row = board.width * (.46 + .08 * gone * side), board.rows * .5 - 1.9
            yaw, pitch, depth = 24 - 40 * gone, -27., .5
            focus = board.width * .34, board.width * .66, 3., 3.
        if shot.tight and size > f.w * .9 / (wide + 1.6):
            size, x, depth = f.w * .9 / (wide + 1.6), _between(middle, x, .18), depth * .6
        if f.reduced:
            x, row, yaw, pitch, depth = middle, centre, yaw * .4, 0., .3
            focus = *shot.span, *shot.rows
        y = (row + .5) * PITCH
        if shot.calls and not f.reduced:
            # Not much of the dark under the board, unless what is sung would sink too low for it.
            lowest = (self._look(shot, f.position)[1] + .5) * PITCH - .27 * f.h / size
            y = min(y, max(board.rows * PITCH - .5 * f.h / size, lowest))
        return x, y, size, yaw * side, pitch, focus, depth

    def _film(self, f, shot):
        """Move the camera on: (pixels to a cell, how far the picture smears)."""
        x, y, size, yaw, pitch, focus, depth = self._aim(f, shot)
        hurried = shot.calls and shot.calls[0].begin - shot.start < .2 and f.position < shot.calls[0].begin + .3
        self._pull(f, (*focus, depth, 1. if shot.calls else 0.), SNATCH if hurried else GRASP)
        swung = self._row_at(shot.calls, f.position)[2] if shot.calls else -math.inf
        camera, turned = self.camera, self.turned
        if f.cut or not camera.placed:
            camera.place(x, y, math.log(size), camera.roll)
            turned[:] = yaw, pitch, 0., 0.
        else:
            haste = shot.haste * (.5 + .5 * smooth((f.position - shot.start) / .12) if f.playing else 1.)
            if f.position - swung < .5:
                haste = max(haste, 19.)
            elif shot.kind == "giant" and f.position > shot.start + .3:
                haste = max(haste, 15.)         # two letters fill the picture: the next word has far to go
            camera.glide(x, y, math.log(size), f.elapsed, haste)
            for k, goal in enumerate((yaw, pitch)):
                turned[k], turned[k + 2] = settle(turned[k], turned[k + 2], goal, f.elapsed, haste * .62)
        size = math.exp(camera.zoom)
        if not f.reduced:
            size *= breath(f.seconds)
        # Only a whip to another row or line smears, and less and less as it ends: following the words stays sharp.
        since = min(f.position - shot.start, f.position - swung) if shot.calls else 0.
        whipped, travel = 1 - smooth((since - .35) / .3), (0., 0.)
        if whipped > 0 and not f.reduced and not f.cut:
            travel = tuple(way * whipped for way in smear(-camera.vx * size, -camera.vy * size, f.w))
            if math.hypot(*travel) < 1.5:
                travel = 0., 0.
        if f.position - swung < .5:             # within a line the words are read on: a shorter exposure
            travel = tuple(way * .6 for way in travel)
        self.lean(f, shot.number, shot.kind in ("rest", "title"), -camera.vx * size / max(1., f.w))
        return size, travel

    def _view(self, f, size):
        """From cells to the window: the board stands at an angle, far from a long lens."""
        drift = 0. if f.reduced else f.reach
        yaw = math.radians(self.turned[0] + drift * 2.2 * sway(f.seconds * .8 + 3.))
        pitch = math.radians(self.turned[1] + drift * 1.4 * sway(f.seconds * .7 + 9.))
        far = LENS * max(f.w, f.h * .9)
        plane = QTransform(size * math.cos(yaw), -size * math.sin(yaw) * math.sin(pitch),
                           size * math.sin(yaw) * math.cos(pitch) / far,
                           0., size * math.cos(pitch), size * math.sin(pitch) / far, 0., 0., 1.)
        return (QTransform.fromTranslate(-self.camera.x, -self.camera.y) * plane
                * QTransform().translate(f.w / 2, f.h * .455).rotate(self.camera.roll))

    def shoot(self, p, f):
        f.dpr = p.device().devicePixelRatio()       # a canvas is sometimes painted into a picture of another scale
        self.swell += (f.energy - self.swell) * (1. if f.cut else 1 - math.exp(-f.elapsed / .06))
        f.energy = self.swell
        board = self._board(f)
        self.store.budget = min(9_000_000, max(2_500_000, round(f.w * f.h * f.dpr ** 2 * 7)))
        self.works.dye(*self.dye.take((f.main, f.other)))
        self.works.allowance = 10 ** 9 if f.cut else FRESH
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if f.floating:
            self._strip(p, f)
            return
        shot = board.shot(f.position)
        size, travel = self._film(f, shot)
        view = self._view(f, size)
        scene = _Scene(self, f, view, size, shot, self.focus)
        length = math.hypot(*travel)
        seen = 1 - smooth(length / 9)          # a smear that has only begun does not take the letters away
        if not f.cut:
            step = f.elapsed / RETURNS
            seen = max(self.crispness - step, min(self.crispness + step, seen))
        self.crispness = seen
        if length:
            self._whip(p, f, travel, scene)
        else:
            scene.shoot(p, seen)
        if length and seen > .02:
            scene.overlay(p, seen)
        for row, printed in board.pages[board.page(f.position)].rows.items():
            if printed.line >= 0:
                left, right = printed.span
                self.hit(QRectF(left, row * PITCH, right - left, PITCH).intersected(scene.window), printed.line, view)
        if not length and not f.reduced and scene.moving < 30:
            self._ahead(f, shot)

    @staticmethod
    def _whip(p, f, travel, scene):
        """The board rushing past. Rows of letters at an angle would show in one even smear as ghosts of
        themselves, so it is smeared twice: most in the middle of the way, fading at both ends."""
        length = math.hypot(*travel)
        share = f.dpr * (.34 if length > 40 else .5)
        pad = math.ceil(length * .6) + 2
        layer = QImage(_even((f.w + pad * 2) * share), _even((f.h + pad * 2) * share),
                       QImage.Format.Format_ARGB32_Premultiplied)
        layer.fill(QColor("#050507"))
        ink = QPainter(layer)
        ink.scale(share, share)
        ink.translate(pad, pad)
        scene.paint(ink, layer, share, pad)
        ink.end()
        moved = [fold(layer, *(-way * share * .6 for way in travel)) for _ in range(2)]
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        p.drawImage(QRectF(-pad - sum(way[0] for way in moved) / share, -pad - sum(way[1] for way in moved) / share,
                           layer.width() / share, layer.height() / share), layer)
        p.restore()

    def _ahead(self, f, shot):
        """While nothing hurries, make one of the letters the next line will need."""
        board = self.board
        number = board.page(f.position) + 1
        for row in range(board.rows if number < len(board.pages) else 0):
            if not board.has(number, row):
                board.cells(number, row)
                return
        following = shot.number + 1
        if following >= len(board.shots) or not board.shots[following].calls:
            return
        coming = board.shots[following]
        size = self._aim(f, coming)[2]
        fine, page = _kept(size * f.dpr), board.page(coming.calls[0].begin)
        wanted = [(BLANK, look, fine) for look in range(LOOKS)]
        wanted += [(BLANK, look, _kept(size * _coarse(f))) for look in range(LOOKS)]
        for row in range(coming.rows[0], coming.rows[1] + 1):
            wanted += [(cell.flutters[-1].faces[-1], cell.look, fine) for cell in board.cells(page, row)
                       if cell.flutters]
        self.works.allowance = 1
        for face, look, at in wanted:
            if not self.works.has(face, look, at):
                self.works.cell(face, look, at)
                return

    def _strip(self, p, f):
        """On the desktop: one row of flaps, and nothing round it."""
        board, position = self.board, f.position
        number = board.page(position)
        page, row = board.pages[number], board.pages[number].rows.get(0)
        if row is None:
            return
        self.lean(f, number, True)
        size = min(f.w * .94 / board.columns, f.h * .62 / (FOOT - TOP))
        view = (QTransform.fromTranslate(-board.width / 2, -HINGE) * QTransform.fromScale(size, size)
                * QTransform().translate(f.w / 2, f.h / 2).rotate(self.camera.roll))
        before = board.pages[number - 1].rows.get(0) if number else None
        if before is not None and position > board.pages[number - 1].clear + board.pages[number - 1].sweep:
            before = None
        over = 1. if f.reduced else 1 - smooth((position - page.clear - page.sweep - .5) / .4)
        if f.reduced and position > page.clear:
            return
        scene = _Scene(self, f, view, size, board.shot(position), (0., board.width, 0., 0., 0., 1.))
        pieces, veils = [], []
        for piece in scene.pieces(p.worldTransform(), f.dpr):
            middle = piece.cell.x + piece.cell.wide / 2
            inside, was = (line is not None and line.span[0] < middle < line.span[1] for line in (row, before))
            come = 1. if f.reduced else smooth((position - page.start) / .14)
            gone = 1 - smooth((position - page.start - .3) / .2)
            veil = over * (1. if inside and was else come if inside else gone if was else 0.)
            if veil > 0:
                pieces.append(piece._replace(level=1.))
                veils.append(veil)
        p.save()
        scene._draw(p, pieces, veils)
        p.restore()
        if row.line >= 0:
            self.hit(QRectF(row.span[0], TOP, row.span[1] - row.span[0], FOOT - TOP), row.line, view)


def _coarse(f, finer=1.):
    """Pixels to a canvas pixel in the small picture that goes through the lens."""
    return min(1., max(.3, math.sqrt(finer * COARSE / max(1., f.w * f.h * f.dpr ** 2)))) * f.dpr


@lru_cache(maxsize=2048)
def _enough(size, look, run, wide, empty):
    """(size, look) to make a cell with: as little as will do, so that most are made only once."""
    if run:
        return min(70, max(24, round(1500 / wide))), 0
    return min(size, max(24, round(1500 / wide))), look if empty or size >= 90 else 0


def _even(length):
    """At least this many pixels, and a number that can be halved for every copy of the lens."""
    whole = 2 ** len(SPREAD_OUT)
    return max(1, math.ceil(length / whole)) * whole


def _on(place, base):
    """The place of a cell, or of many at once, on a painter that has a place of its own already."""
    a, b, c, d, x, y = place
    m11, m12, m21, m22, dx, dy = base.m11(), base.m12(), base.m21(), base.m22(), base.dx(), base.dy()
    return (a * m11 + b * m21, a * m12 + b * m22, c * m11 + d * m21, c * m12 + d * m22,
            x * m11 + y * m21 + dx, x * m12 + y * m22 + dy)


def _lay(under, image, mode):
    """One picture over the whole of another."""
    p = QPainter(under)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.setCompositionMode(mode)
    p.drawImage(QRectF(0, 0, under.width(), under.height()), image)
    p.end()


def _soften(image):
    """A picture softer by a pixel, in place: with that it can be enlarged, and a thin line at an angle stays a line."""
    for across, down in ((1, 0), (0, 1)):       # a quarter from either side
        same = image.copy()
        p = QPainter(image)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        for side, share in ((1, 1 / 3), (-1, 1 / 4)):
            p.setOpacity(share)
            p.drawImage(side * across, side * down, same)
        p.end()


def _mask(shown):
    """0 to 1 at every place, as a picture that is that much there."""
    levels = np.repeat((shown * 255 + .5).astype(np.uint8)[..., None], 4, 2)
    return QImage(levels.tobytes(), shown.shape[1], shown.shape[0], shown.shape[1] * 4,
                  QImage.Format.Format_ARGB32_Premultiplied).copy()


def _kept(wanted):
    """The size of lettering to draw a cell of this many pixels from."""
    return next((size for size in reversed(SIZES) if size >= wanted * CLOSE), SIZES[0])


class _Piece(NamedTuple):
    """One cell as this frame draws it."""
    cell: Cell
    face: tuple                # what it shows, or showed
    flutter: Flutter | None    # and what it is doing
    place: tuple               # an affine transform to what it is painted on
    corner: tuple              # and its own corner on the board
    size: float                # pixels to a cell
    soft: float                # and how far out of focus it is, in canvas pixels
    level: float
    light: float               # how much of the lamp's light falls on it
    kept: int = 0              # the size of lettering to draw it from
    railed: bool = False       # whether the rail under it is there already

    def quick(self, position):
        """Whether it is still running through its letters, rather than landing on the one it was sent to."""
        return position < self.flutter.times[-2]


def _places(whole, x, y, wide):
    """An affine transform for each cell with its corner there, and how many pixels wide a cell is there."""
    m = whole
    cx, cy = x + wide / 2, y + PITCH / 2
    w = cx * m.m13() + cy * m.m23() + m.m33()
    sx, sy = (cx * m.m11() + cy * m.m21() + m.m31()) / w, (cx * m.m12() + cy * m.m22() + m.m32()) / w
    a, b = (m.m11() - sx * m.m13()) / w, (m.m12() - sy * m.m13()) / w
    c, d = (m.m21() - sx * m.m23()) / w, (m.m22() - sy * m.m23()) / w
    corner = sx - a * wide / 2 - c * PITCH / 2, sy - b * wide / 2 - d * PITCH / 2
    return np.stack([a, b, c, d, *corner], 1), np.hypot(a, b)


class _Scene:
    """One frame of the board."""

    def __init__(self, stage, f, view, size, shot, focus):
        self.f, self.view, self.size, self.shot, self.camera = f, view, size, shot, stage.camera
        self.board, self.works = stage.board, stage.works
        self.focus = tuple(focus)
        self.window, self.moving = QRectF(), 0
        self.flat = 0              # pixels to a cell while the board is drawn lying flat
        self.all, self.places, self.sizes = [], (), ()
        self.soft, self.ends = np.zeros(0), np.zeros((0, 2))        # how far out of focus each is, and its two ends
        before = self.board.shots[max(0, shot.number - 1)]
        self.lit = before, shot, 1. if f.reduced else smooth((f.position - shot.start) / .4)
        since = 9. if f.reduced else f.position - shot.start
        self.rested = 0.           # how much of the light is that of a break
        if shot.kind == "rest":
            self.rested = smooth(since / 1.1)
        elif before.kind == "rest":
            self.rested = 1 - smooth(since / .5)
        # Just before the singing returns the board wakes, and the hall with it; it stays awake.
        self.waking = 0.
        if self.rested and not f.reduced:
            self.waking = smooth((f.position - (shot if shot.kind == "rest" else before).end + 1.2) / .9)
        self.glow = self.rested * (1 - self.waking) if shot.kind == "rest" else 0.
        began = f.position - (shot if shot.kind == "rest" else before).start if self.rested and not f.reduced else 0.
        self.lamp_at = self.board.width * (.5 - .25 * math.cos(math.tau * began / PASSING))

    def paint(self, p, layer, share, margin):
        """The board as the lens has it, on a small picture of `share` pixels to each of the canvas's own."""
        base = p.worldTransform()
        whole, pieces = self.view * base, self.pieces(base, share, margin)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self._hall(p, whole)
        self._stood(p, whole, pieces, self.size * share)
        self._defocus(p, layer, base, margin)
        self._shine(p, base, margin)

    def _stood(self, p, whole, pieces, size, shown=None):
        """Cells of the board, first on a picture of it lying flat, then all at once in their place. So a rail is one
        straight line from end to end, at any angle; cells put there one by one would leave a step between them.
        size: about how many pixels wide a cell will be; shown: how much of each shows, at its left and right end, over
        what is there already."""
        if not pieces:
            return
        left, top = math.floor(min(piece.corner[0] for piece in pieces)), min(piece.corner[1] for piece in pieces)
        wide = max(piece.corner[0] + piece.cell.wide for piece in pieces) - left
        tall = max(piece.corner[1] for piece in pieces) + PITCH - top
        kept = self._bed(size) if shown is None else 0
        if kept:
            sheet, size, x, y, edge = self._laid(pieces, kept), kept, left * kept, top * kept, 0.
        else:
            most = FLAT if shown is None else max(FLAT, SHARP * self.f.w * self.f.h * self.f.dpr ** 2)
            size = next((kept for kept in SIZES if kept <= _kept(size) and kept * kept * wide * tall <= most), SIZES[-1])
            # Two pixels of nothing round it: so its own edges come out smooth as well.
            edge = 2 / size
            across, down, x, y = math.ceil(wide * size) + 4, round(tall * size) + 4, 2, 2
            sheet = self.works.sheet(across, down, "part", 2 * most)
            ink = QPainter(sheet)
            ink.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            ink.fillRect(0, 0, across + 1, down + 1, QColor(0, 0, 0, 0))
            ink.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            lying = self._lying(pieces, size, left - edge, top - edge)
            self._draw(ink, lying, None, size, shown is not None)
            if shown is None:
                self._glints(ink, lying)
            elif min(map(min, shown)) < .996:
                self._fade(ink, lying, shown, across, down)
            ink.end()
        # The whole board has no such border: its own end is smoothed where that is in the picture.
        ends = kept and (left <= 0 or top <= 0 or left + wide >= self.board.width or top + tall >= self.board.rows * PITCH)
        p.save()
        p.setTransform(whole)
        p.setOpacity(1.)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, bool(ends))
        for box in [QRectF(-edge, -edge, wide + 2 * edge, tall + 2 * edge)] if shown is None \
                else self._worth(pieces, left, wide, edge):
            p.drawImage(box.translated(left, top), sheet,
                        QRectF(x + box.x() * size, y + box.y() * size, box.width() * size, box.height() * size))
        p.restore()

    def _worth(self, pieces, left, wide, edge):
        """The parts of a row in focus that there is something to be seen on: of the cells still running through their
        letters that is only the rail."""
        runs = []
        for piece in pieces:
            start, finish = piece.corner[0] - left, piece.corner[0] - left + piece.cell.wide
            if piece.flutter is not None and piece.quick(self.f.position):
                continue
            if runs and runs[-1][1] >= start - 1e-6:
                runs[-1][1] = finish
            else:
                runs.append([start, finish])
        if len(runs) == 1 and runs[0][1] - runs[0][0] > wide - 1e-6:
            return [QRectF(-edge, -edge, wide + 2 * edge, PITCH + 2 * edge)]
        return [QRectF(-edge, RAIL, wide + 2 * edge, PITCH - RAIL + edge)] + [
            QRectF(start - edge, -edge, finish - start + 2 * edge, RAIL + edge) for start, finish in runs]

    @staticmethod
    def _fade(ink, lying, shown, across, down):
        """Leave of a row lying flat only as much as shows of each cell, evenly from end to end."""
        fade, hair = QLinearGradient(0, 0, across, 0), 1e-5
        for piece, (first, last) in zip(lying, shown):
            start = piece.place[4] / across
            fade.setColorAt(start + hair, alpha(BLACK, first))
            fade.setColorAt(start + piece.cell.wide * piece.kept / across - hair, alpha(BLACK, last))
        ink.setTransform(QTransform())
        ink.setOpacity(1.)
        ink.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        ink.fillRect(0, 0, across + 1, down + 1, fade)

    @staticmethod
    def _lying(pieces, size, left=0., top=0.):
        """The same cells on the flat board, which starts at this place."""
        return [piece._replace(place=(size, 0., 0., size, (piece.corner[0] - left) * size, (piece.corner[1] - top) * size),
                               kept=size) for piece in pieces]

    def _bed(self, size):
        """Pixels to a cell for keeping the whole board lying flat, or 0 where it would be too large. What there is
        already will do for a while longer."""
        laid = self.works.laid
        kept = laid[1] if laid and laid[0] is self.board and .8 < laid[1] / size < 1.25 else _kept(size)
        return kept if self.board.width * self.board.rows * PITCH * kept * kept <= LAID else 0

    def _laid(self, pieces, size):
        """The whole board lying flat, kept from frame to frame: only cells that have changed are drawn again."""
        works, board = self.works, self.board
        sheet = works.sheet(math.ceil(board.width * size), round(board.rows * PITCH * size), "flat", 2 * FLAT)
        if works.laid is None or works.laid[0] is not board or works.laid[1] != size or works.laid[2] is not sheet:
            works.laid, works.known = (board, size, sheet), {}
        changed, glow = [], round(self.glow * 255)
        for resting in (True, False):           # in the order in which they will be drawn
            for piece in pieces:
                if (piece.flutter is None) is not resting:
                    continue
                x, wide = piece.corner[0], piece.cell.wide
                known = works.known.setdefault(piece.corner[1], {})
                rail = wide, piece.cell.look, round(piece.level * 255), glow
                looks = (*rail, piece.face, round(self._cooled(piece) * 255)) if resting else rail
                was = known.get(x)
                if resting and was == looks:
                    continue
                if was is None or was[0] != wide:       # whatever else lay there is gone
                    for other in [at for at, (broad, *_) in known.items() if at < x + wide and at + broad > x]:
                        del known[other]
                known[x] = looks
                changed.append(piece._replace(railed=not resting and was is not None and was[:4] == rail))
        works.lacking = False
        ink = QPainter(sheet)
        self._draw(ink, self._lying(changed, size), None, size)
        lit = self._glints(ink, self._lying(pieces, size)) if self.rested else ()
        ink.end()
        for piece in [*lit, *(changed if works.lacking else ())]:       # these are right for this frame only
            works.known[piece.corner[1]].pop(piece.corner[0], None)
        return sheet

    def shoot(self, p, seen=1.):
        """The whole board, small, through the lens, and enlarged in one piece; then what is in focus over it."""
        f = self.f
        share = _coarse(f, 1.3 if self.shot.kind == "rest" else 1.)
        layer = self.works.sheet(_even(f.w * share), _even(f.h * share))
        layer.fill(QColor("#050507"))
        ink = QPainter(layer)
        ink.scale(share, share)
        self.paint(ink, layer, share, 0.)
        ink.end()
        p.save()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        p.drawImage(QRectF(0, 0, layer.width() / share, layer.height() / share), layer)
        p.restore()
        self.overlay(p, seen)

    def crisp(self, strength):
        """What is in focus, to be drawn once more in full detail: [(place among all, how much of it shows at its left and
        at its right end)]. It fades as it leaves the focus, evenly along a row."""
        f, chosen, written = self.f, [], set()
        ends = np.clip(self.ends * f.dpr / CRISP, 0, 1)
        ends = strength * (1 - ends * ends * (3 - 2 * ends))
        for k in np.flatnonzero(ends.max(1) > .03).tolist() if len(ends) else ():
            piece = self.all[k]
            faces = (piece.face,) if piece.flutter is None else falling(piece.flutter, f.position)[:2]
            lettered = any(flap.text for flap, _ in faces)
            chosen.append((k, lettered, ends[k].tolist()))
            if lettered:
                written.add(piece.corner[1])
        result = []
        for k, lettered, shown in chosen:
            if not lettered:
                # There is little to see on an empty flap: only on those beside words. In a break they are all alike.
                top = self.all[k].corner[1]
                veil = 1 - self.rested
                if top not in written:
                    veil *= 1 - smooth(1.6 * max(self.focus[2] - top / PITCH, top / PITCH - self.focus[3]))
                shown = [veil * share for share in shown]
            if max(shown) > .03:
                result.append((k, shown))
        return result

    def _settled(self, piece):
        """(how far a small cell in motion has settled, how bright that makes it)"""
        settled = 0. if piece.quick(self.f.position) else smooth(falling(piece.flutter, self.f.position)[2] / math.pi)
        return settled, .66 + .34 * settled

    def overlay(self, p, seen):
        """The cells in focus, in full detail, row by row."""
        whole, rows = self.view * p.worldTransform(), {}
        for k, shown in self.crisp(seen):
            piece, size = self.all[k], float(self.sizes[k])
            rows.setdefault(piece.corner[1], []).append((piece._replace(level=piece.level * piece.light, size=size), shown))
        for cells in rows.values():
            pieces, shown = zip(*sorted(cells, key=lambda each: each[0].corner[0]))
            self._stood(p, whole, pieces, sum(piece.size for piece in pieces) / len(pieces) * self.f.dpr, shown)

    def pieces(self, base, grain, margin=0.):
        """The cells in the picture, each with its softness, its light and its place on a painter that has this place on
        the canvas already, and `grain` pixels to each of the canvas's own."""
        f, board = self.f, self.board
        self.all, self.soft, self.ends = [], np.zeros(0), np.zeros((0, 2))
        back, fine = self.view.inverted()
        if not fine:
            return []
        self.window = back.mapRect(QRectF(-margin - 2, -margin - 2, f.w + 2 * margin + 4, f.h + 2 * margin + 4)) \
            .intersected(QRectF(0, 0, board.width, board.rows * PITCH))
        left, right = self.window.left(), self.window.right()
        top = max(0, math.floor(self.window.top() / PITCH))
        foot = min(board.rows - 1, math.floor(self.window.bottom() / PITCH))
        together = self.size < THREE and not f.floating
        found = [each for row in range(top, foot + 1) for each in board.faces(f.position, row, f.reduced, together)
                 if each[0].x + each[0].wide > left and each[0].x < right]
        if not found:
            return []
        x = np.array([each[0].x for each in found])
        wide = np.array([each[0].wide for each in found])
        y = np.array([each[1] for each in found]) * PITCH
        self.places, self.sizes = _places(self.view, x, y, wide)
        # At an angle many of them are beside the picture after all.
        a, b, c, d, left, top = self.places.T
        across, down = left + a * wide / 2 + c * PITCH / 2, top + b * wide / 2 + d * PITCH / 2
        reach = margin + self.sizes * (wide * .75 + PITCH * .75)
        inside = np.flatnonzero((across > -reach) & (across < f.w + reach) & (down > -reach) & (down < f.h + reach))
        if not len(inside):
            return []
        if len(inside) < len(found):
            found = [found[k] for k in inside.tolist()]
            x, wide, y, across, down = x[inside], wide[inside], y[inside], across[inside], down[inside]
            self.places, self.sizes = self.places[inside], self.sizes[inside]
        self.moving = sum(each[3] is not None for each in found)
        text = board.pages[board.page(f.position)].rows
        lit = [self._strength(row, row in text) for row in range(board.rows)]
        middle, centre = x + wide / 2, y + (TOP + FOOT) / 2
        light = self._light(middle, centre, across, down)
        self.soft, sizes = self._softness(middle, centre), self.sizes * grain
        self.ends = np.stack([self._softness(x, centre), self._softness(x + wide, centre)], 1)
        kept = np.searchsorted(-np.array(SIZES), -sizes * CLOSE, side="right") - 1
        self.all = [_Piece(cell, face, flutter, place, (cell.x, row * PITCH), size, soft, lit[row] * cell.shade, bright,
                           SIZES[max(0, at)])
                    for (cell, row, face, flutter), place, size, soft, bright, at
                    in zip(found, np.stack(_on(self.places.T, base), 1).tolist(), sizes.tolist(), self.soft.tolist(),
                           light.tolist(), kept.tolist())]
        return self.all

    def _softness(self, x, y):
        """How far out of focus places on the board are, in canvas pixels. A lens has one depth in focus, from the
        nearest of the words to the farthest: it grows softer steadily to both sides of that, without a step."""
        left, right, first, last, shallow, _ = self.focus
        top, foot = first * PITCH, (last + 1) * PITCH
        far, down = self.view.m13(), self.view.m23()
        corners = [across * far + deep_ * down for across in (left, right) for deep_ in (top, foot)]
        depth = x * far + y * down
        away = np.maximum(0., min(corners) - depth) + np.maximum(0., depth - max(corners))
        rows = (np.maximum(0., top - y) + np.maximum(0., y - foot)) / PITCH
        most = max(1e-3, SOFTEST * self.size)
        return most * (1 - np.exp(-APERTURE * self.f.w * shallow * (away + ASIDE * rows) / most))

    def _defocus(self, p, layer, base, margin):
        """Put what is painted so far out of focus, each place as much as it should be: ever softer copies of the whole
        picture are laid over it, and each shows only as far as it is needed. Every one of them is softened by a pixel
        of its own before it is enlarged, the first as well: a thin line at an angle would come out as a flight of
        stairs."""
        f, scale = self.f, base.m11()
        tall = max(2, round(GRID * f.h / max(1., f.w)))
        x, y = self._board(*np.meshgrid(np.linspace(-margin, layer.width() / scale - margin, GRID),
                                        np.linspace(-margin, layer.height() / scale - margin, tall)))[:2]
        soft, copies, before = (self._softness(x, y) * scale) ** 2, [], LEAST * LEAST
        p.end()
        _soften(layer)
        for number, reach in enumerate(SPREAD_OUT, 1):
            shown = np.clip((soft - before) / (reach * reach - before), 0, 1)
            if shown.max() < .004:
                break
            before, larger = reach * reach, copies[-1][0] if copies else layer
            copy = self.works.sheet(larger.width() // 2, larger.height() // 2, number)
            _lay(copy, larger, QPainter.CompositionMode.CompositionMode_Source)
            _soften(copy)
            copies.append((copy, shown))
        # From the softest up: each goes into the one before while that is still small.
        p.begin(layer)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        while copies:
            copy, shown = copies.pop()
            if shown.min() < .996:
                _lay(copy, _mask(shown), QPainter.CompositionMode.CompositionMode_DestinationIn)
            if copies:
                _lay(copies[-1][0], copy, QPainter.CompositionMode.CompositionMode_SourceOver)
            else:
                p.drawImage(QRectF(0, 0, layer.width(), layer.height()), copy)

    def _board(self, x, y):
        """Where on the board these places of the canvas are, and how deep in the picture."""
        back = self.view.inverted()[0]
        depth = x * back.m13() + y * back.m23() + back.m33()
        return ((x * back.m11() + y * back.m21() + back.m31()) / depth,
                (x * back.m12() + y * back.m22() + back.m32()) / depth, depth)

    def _strength(self, row, printed):
        """How lit a row is: the one being sung stands in the light, finished ones just outside it, empty ones wait."""
        def lit(rows, kind):
            return .9 if kind == "rest" else 1. if rows[0] <= row <= rows[1] else .86 if printed else .7
        before, now, share = self.lit
        return _between(lit(before.rows, before.kind), lit(now.rows, now.kind), share)

    def _lamp(self, x, y):
        """How much of the lamp's light falls on a place on the board. There is one lamp, above and in front of it:
        near what is sung, and through a break on its slow way along the empty flaps."""
        f = self.f
        seen, still = f.w / max(1e-6, self.size), self.board.rows * PITCH * .32
        near = .42 if seen > 12 else .6
        place = zip((self.camera.x, self.camera.y - .06 * seen, max(4.5, .42 * seen), .17 * seen, near),
                    (self.lamp_at, still, 9.2 + 4 * self.waking, 0., .06 + .5 * self.waking))
        across, down, away, core, least = (_between(here, empty, self.rested) for here, empty in place)
        far = np.hypot(x - across, np.where(y > down, .74, 1.25) * (y - down))
        far = np.maximum(0., far - core) ** 2
        return least + (1 - least) * (away * away / (away * away + far)) ** 1.5

    def _light(self, x, y, across, down):
        """All the light on places of the board that are at these places of the canvas: the lamp's, less towards the
        edges of the picture; but what is being sung is never left in the dark."""
        left, right, first, last, _, sung = self.focus
        aside = np.maximum(0., left - x) + np.maximum(0., x - right)
        rows = np.maximum(0., first * PITCH - y) + np.maximum(0., y - (last + 1) * PITCH)
        least = .86 * sung * np.exp(-(aside / 4.) ** 2 - (rows / 1.3) ** 2)
        light = 1 - (1 - self._lamp(x, y) * _lens(across / self.f.w, down / self.f.h)) * (1 - least)
        return light * (.94 + .06 * self.f.energy)

    def _shine(self, p, whole, margin):
        """Lay the lamp's light over what is painted: everything it does not reach goes dark."""
        f = self.f
        tall = max(2, round(LIGHT * f.h / max(1., f.w)))
        x, y = np.meshgrid(np.linspace(-margin, f.w + margin, LIGHT), np.linspace(-margin, f.h + margin, tall))
        light = self._light(*self._board(x, y)[:2], x, y)
        # The song's second colour comes from the side, a little lamplight from above.
        u, v = x / f.w, y / f.h
        side = np.exp(-((u - 1.03) / .2) ** 2 - ((v - .5) / .46) ** 2) * .1
        above = np.exp(-((u - .42) / .42) ** 2 - ((v + .06) / .34) ** 2) * .035
        colour = self.works.spill
        dark = 255 * (1 - light)
        layers = [side * near + above * warm for near, warm in zip((colour.blue(), colour.green(), colour.red()),
                                                                   (196, 226, 255))]
        shade = QImage(LIGHT, tall, QImage.Format.Format_ARGB32_Premultiplied)
        layers.append(np.maximum(dark, np.max(layers, 0)))
        _pixels(shade)[:] = np.clip(np.stack(layers, -1) + .5, 0, 255).astype(np.uint8)
        p.setTransform(whole)
        p.setOpacity(1.)
        p.drawImage(QRectF(-margin, -margin, f.w + 2 * margin, f.h + 2 * margin), shade)

    def _glints(self, p, pieces):
        """Where the lamp stands right, its light slides along the edges of the flaps."""
        if not self.rested:
            return []
        # Each on its own cell and nothing beside it: what is kept of a neighbour would grow brighter with every frame.
        cells = [(piece, step, piece.cell.wide / parts) for piece in pieces if piece.flutter is None
                 for parts in (max(1, int(piece.cell.wide)),) for step in range(parts)]
        across = np.array([piece.corner[0] + (step + .5) * wide for piece, step, wide in cells])
        down = np.array([piece.corner[1] for piece, *_ in cells])
        best = self.lamp_at + 1.4 + down * .42
        shown = .95 * self._lamp(across, down + PITCH / 2) * np.exp(-((across - best) / 3.) ** 2) * self.rested
        for k in np.flatnonzero(shown > .07).tolist():
            piece, step, wide = cells[k]
            p.setTransform(QTransform(*piece.place))
            p.setOpacity(float(shown[k]))
            p.drawImage(QRectF(step * wide, 0, wide, PITCH), self.works.glint(piece.kept))
        return [cells[k][0] for k in np.flatnonzero(shown > .07).tolist()]

    def _hall(self, p, whole):
        """The frame the board hangs in, when the camera is far enough back to see it."""
        board, tall, edge = self.board, self.board.rows * PITCH, .55
        window = self.window
        if window.left() > 0 and window.right() < board.width and window.top() > 0 and window.bottom() < tall:
            return
        p.save()
        p.setTransform(whole)
        if window.top() <= 0:
            for x in (board.width * .2, board.width * .8):
                p.fillRect(QRectF(x, -9, .16, 9), QColor("#0e0e11"))
                p.fillRect(QRectF(x + .12, -9, .04, 9), alpha(self.works.rim, .25))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        steel, wide = QColor("#101013"), board.width
        for seen, box, colour in (
                (window.top() <= 0, QRectF(-edge, -edge, wide + 2 * edge, edge), steel),
                (window.bottom() >= tall, QRectF(-edge, tall, wide + 2 * edge, edge), steel),
                (window.left() <= 0, QRectF(-edge, 0, edge, tall), steel),
                (window.right() >= wide, QRectF(wide, 0, edge, tall), steel),
                (window.top() <= 0, QRectF(-edge, -edge, wide + 2 * edge, .05), QColor("#8d867b")),
                (window.right() >= wide, QRectF(wide + edge - .05, -edge, .05, tall + 2 * edge), alpha(self.works.rim, .5))):
            if seen:
                p.fillRect(box, colour)
        p.restore()

    def _draw(self, p, pieces, veils=None, flat=0, sharp=False):
        """Cells at rest first, then the moving ones: a flap reaches over its neighbours. flat: pixels to a cell, on a
        picture of the board lying flat; sharp: of what is in focus."""
        self.flat = flat
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        bare = {} if veils is None and not self.glow else None       # pictures of the empty flaps, by kind
        veils, dark = veils or [1.] * len(pieces), QColor("#050507")
        order = [pair for pair in zip(pieces, veils) if pair[0].flutter is None]
        for piece, veil in order + [pair for pair in zip(pieces, veils) if pair[0].flutter is not None]:
            p.setTransform(QTransform(*piece.place))
            if flat:                # nothing of what lay there before shows through
                p.setOpacity(1.)
                top = RAIL if sharp and piece.flutter is not None and piece.quick(self.f.position) else 0.
                p.fillRect(QRectF(0, top, piece.cell.wide, (RAIL if piece.railed else PITCH) - top), dark)
            if bare is not None and piece.flutter is None and not piece.face[0].text:
                kind = piece.face, piece.cell.look, piece.kept      # one long flap is not three empty ones side by side
                if kind not in bare:
                    bare[kind] = (QRectF(0, 0, piece.face[0].wide + .004, PITCH + .004), self.works.cell(*kind))
                p.setOpacity(piece.level)
                self._put(p, piece, *bare[kind])
            elif piece.flutter is None:
                self._still(p, piece, veil)
            elif sharp and piece.quick(self.f.position):    # nothing on it can be read yet, but the rail goes on under it
                self._rail(p, piece)
            elif piece.size < SMALL and not self.f.floating:
                self._blink(p, piece, veil)
            else:
                self._moving(p, piece, veil)

    def _put(self, p, piece, box, image):
        """The picture of a whole cell in its place; on the board lying flat that is pixel for pixel."""
        if self.flat and image.width() == round(piece.cell.wide * self.flat):
            p.setTransform(QTransform())
            p.drawImage(QPointF(piece.place[4], piece.place[5]), image)
            p.setTransform(QTransform(*piece.place))
        else:
            p.drawImage(box, image)

    def _cooled(self, piece):
        """How far a letter has gone from the song's colour to white."""
        (flap, ink), f = piece.face, self.f
        if ink != SUNG or not flap.text or piece.cell.cool >= f.position or f.floating:
            return 0.
        return 1. if f.reduced else smooth((f.position - piece.cell.cool) / COOLING)

    def _still(self, p, piece, veil):
        (flap, ink), look, works = piece.face, piece.cell.look, self.works
        box, cooled = QRectF(0, 0, flap.wide + .004, PITCH + .004), self._cooled(piece)
        glow = 0. if self.f.floating else self.glow
        after, share = (WHITE, cooled) if flap.text else (LIT, glow)
        if not 0. < share < 1.:
            p.setOpacity(piece.level * veil)
            self._put(p, piece, box, works.cell((flap, after) if share else piece.face, look, piece.kept))
        else:                   # from one to the other, and only then as dark as it stands: two dimmed ones would add up
            p.setOpacity(1.)
            self._put(p, piece, box, works.cell(piece.face, look, piece.kept))
            p.setOpacity(share)
            self._put(p, piece, box, works.cell((flap, after), look, piece.kept))
            p.setOpacity(1 - piece.level)
            p.fillRect(QRectF(0, 0, flap.wide, PITCH), QColor("#050507"))
        if glow and flap.text:  # the last line, waiting to be cleared, stands in the same light
            p.setOpacity(piece.level * veil * glow)
            for top, foot in ((TOP, HINGE - .01), (HINGE + .01, FOOT)):
                p.fillRect(QRectF(SIDE, top, flap.wide - 2 * SIDE, foot - top), alpha(GLEAM, .17))
            self._rail(p, piece)

    def _rail(self, p, piece):
        """The rail under a cell, whatever that does: it neither blurs nor darkens with it, and is lit like the rest."""
        if piece.railed:
            return
        box = QRectF(0, RAIL, piece.cell.wide + .004, PITCH - RAIL + .004)
        for ink, share in ((WHITE, 1. if self.glow < 1. else 0.), (LIT, self.glow)):
            if share:
                image = self.works.cell((NOTHING._replace(wide=piece.cell.wide), ink), piece.cell.look, piece.kept)
                tall = image.height() / PITCH
                p.setOpacity(share)
                p.drawImage(box, image, QRectF(0, RAIL * tall, image.width(), (PITCH - RAIL) * tall))
        p.setOpacity(1 - piece.level)
        p.fillRect(box, QColor("#050507"))

    def _empty(self, face):
        """The face as it is lit now: through a break empty flaps stand in the lamp's full light."""
        return (face[0], LIT) if self.glow > .5 and not face[0].text and not self.f.floating else face

    def _blink(self, p, piece, veil):
        """A small cell in motion: too quick and too far away for more than its halves and one flap."""
        old, new, angle = falling(piece.flutter, self.f.position)
        settling, bright = self._settled(piece)
        kept, run = piece.kept, not settling
        behind = self.works.cell(self._empty(new), 0, kept, run, run)
        front = self.works.cell(self._empty(old), 0, kept, run or passing(piece.flutter, self.f.position), True)
        wide, flat = piece.cell.wide, math.cos(angle)
        p.setOpacity(piece.level * veil * bright)
        for image, top, bottom in ((behind, 0., HINGE), (front, HINGE, RAIL)):
            tall = image.height() / PITCH
            p.drawImage(QRectF(0, top, wide + .004, bottom - top + .004), image,
                        QRectF(0, top * tall, image.width(), (bottom - top) * tall))
        image, top = (front, TOP) if flat > 0 else (behind, HINGE)
        tall, across, half = image.height() / PITCH, image.width() / wide, HINGE - TOP
        target = QRectF(SIDE, HINGE - half * max(0., flat), wide - 2 * SIDE, half * abs(flat))
        p.drawImage(target, image, QRectF(SIDE * across, top * tall, (wide - 2 * SIDE) * across, half * tall))
        edge = math.sin(angle)
        p.fillRect(target, alpha(BLACK, .7 * edge) if flat > 0 else alpha(GLEAM, .22 * edge))
        lip = target.top() if flat > 0 else target.bottom()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)       # a line this fine is broken into dashes without
        p.fillRect(QRectF(SIDE, lip - .02, wide - 2 * SIDE, .045), alpha(GLEAM, .1 + .6 * edge ** 4))
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        self._rail(p, piece)

    def _moving(self, p, piece, veil):
        f, works, cell = self.f, self.works, piece.cell
        old, new, angle = falling(piece.flutter, f.position)
        kept, quick = piece.kept, piece.quick(f.position)
        look = 0 if quick else cell.look
        behind = works.cell(self._empty(new), look, kept, quick, quick)
        front = works.cell(self._empty(old), look, kept, quick or passing(piece.flutter, f.position), True)
        wide, half = cell.wide, HINGE - TOP
        def part(image, top, bottom, target, inset=0.):
            across, tall = image.width() / wide, image.height() / PITCH
            p.drawImage(target, image,
                        QRectF(inset * across, top * tall, (wide - 2 * inset) * across, (bottom - top) * tall))
        foot = PITCH if f.floating else RAIL
        upper, lower = QRectF(0, 0, wide + .004, HINGE), QRectF(0, HINGE, wide + .004, foot - HINGE + .004)
        p.setOpacity(veil)
        part(behind, 0, HINGE, upper)
        part(front, HINGE, foot, lower)
        if quick:               # the eye still sees the letter before, and already the one after
            p.setOpacity(.45 * veil)
            part(front, 0, HINGE, upper)
            part(behind, HINGE, foot, lower)
            p.setOpacity(veil)
        # The flap throws its shadow down, and keeps the light from what it uncovers.
        reach = half * min(1., math.sin(angle) * 1.3 if angle < math.pi / 2 else 1.)
        p.fillRect(QRectF(SIDE, HINGE, wide - 2 * SIDE, reach), alpha(BLACK, .62 * smooth(angle / 2.4)))
        if angle < math.pi / 2:
            bared = half * (1 - math.cos(angle))
            p.fillRect(QRectF(SIDE, TOP, wide - 2 * SIDE, bared), alpha(BLACK, .5 * math.cos(angle)))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)       # its edges cross the letters at an angle
        for turned, strength in ((max(0., angle - .75), .45), (angle, .7)) if quick else ((angle, 1.),):
            p.setOpacity(strength * veil)
            self._flap(p, part, front, behind, turned, wide, half)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        p.setOpacity(veil)
        dim = 1. - piece.level * (.6 if quick else .6 + .4 * smooth(angle / math.pi))
        if dim > .01:
            p.fillRect(QRectF(0, TOP - .05, wide, FOOT - TOP + .1) if f.floating else QRectF(0, 0, wide, RAIL),
                       alpha(QColor("#050507"), dim))
        if not f.floating:
            self._rail(p, piece)

    @staticmethod
    def _flap(p, part, front, behind, angle, wide, half):
        """The falling flap: the old letter's top in front, the new one's foot on its back."""
        flat, edge = math.cos(angle), math.sin(angle)
        grown = .06 * edge
        across = QRectF(SIDE - grown / 2, 0, wide - 2 * SIDE + grown, 0)
        if flat > 0:
            target = QRectF(across.x(), HINGE - half * flat, across.width(), half * flat)
            part(front, TOP, HINGE, target, SIDE)
            p.fillRect(target, alpha(BLACK, .78 * edge ** 1.3))
            lip = target.top()
        else:
            target = QRectF(across.x(), HINGE, across.width(), -half * flat)
            part(behind, HINGE, FOOT, target, SIDE)
            p.fillRect(target, alpha(GLEAM, .3 * edge ** 2))
            lip = target.bottom()
        # Its edge catches the lamp as it comes level.
        thick = .012 + .022 * edge
        p.fillRect(QRectF(across.x(), lip - thick / 2, across.width(), thick), alpha(GLEAM, .12 + .6 * edge ** 4))
