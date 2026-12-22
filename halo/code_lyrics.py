"""Code: the song typed live into an editor, by two people at once.

Every lyric line becomes a line of code and every phrase a statement, so "I need
you, right now" reads i.need(you); right.now();. Letters are typed as they are
sung. The page is laid out once in its own units; a camera follows the cursor
over it, whips back for each new line and leans in or out from line to line.
"""
from bisect import bisect_right
from collections import OrderedDict
from dataclasses import dataclass, field
from functools import lru_cache
import math
import re
import time
import unicodedata

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter, QPainterPath, QPen,
                           QRadialGradient, QTextCharFormat, QTextLayout, QTextOption, QTransform)

from .room_light import mix, swell, vivid


CODE, CODE_COLOUR = "lyric_code", "lyric_code_colour"       # the same editor: always orange, or in the song's own colours
CORAL, AMBER = QColor("#ff5a4f"), QColor("#ff9a3a")      # Code's own pair, and what songs without a colour get
INK = QColor("#f4f1f3")
GROUND = QColor("#1c1a25")
UNIT = 64.                     # type size the page is laid out at; the camera scales it to the screen
BROAD = 1.18                   # letters this much wider than the font's own; drawn so, as Qt forgets a font's stretch above 64 px
ROW = UNIT * 1.56
TAB = -ROW * 1.03                # where the editor's top edge is, above the first line
PLAIN, OBJECT, METHOD, QUOTE, OTHER, OTHER_METHOD = range(6)      # the others are every second statement's

KEYSTROKE = .058               # seconds a letter takes when the singing leaves room for it
PHRASE_GAP = .55               # a pause this long between two words starts a new statement
BREAK_ROW = 1.5                # a blank cue this long leaves an empty line in the file
LEAD = .85                     # the camera sets off for a new line this long before its first word
HURRY = .34                    # and when the lines run into each other, no later than this
OPEN = .22                     # and the cursor lands on it this long before
ZOOMS = (.8, .78, 1.28, .92, 1.2, .8, 1.42, .66, 1.16, 1.)
WIDE = .82                     # shots this wide keep the left edge of the file in view
LEVEL = .63                    # how far down the screen the line being typed sits
RESTING_ZOOM = .6             # through a break, and after the last line
SWAY, LEAN, BANK = 3.1, 2.9, 1.   # degrees of tilt: the slow roll, each new line's own lean, and per width a second of a whip
BREATH = .03                   # and how far the camera eases in and out meanwhile
RING_SECONDS = .5
BLINK = .53
SHUTTER = 1 / 32               # seconds
SMEAR = .085                   # the longest smear of a whip, as a share of the canvas's width
STEADY, WHIP = .75, 1.3        # canvas widths a second: slower is the camera following the typing, and stays sharp; faster smears fully
TILE = 1024
TILE_PIXELS = 9_000_000        # the most lettering a canvas keeps, at four bytes a pixel
SOFTNESS = (1., 1.6, 2.4, 3.4, 4.8, 6.5)

# Words a new phrase tends to start with, exclamations that stand alone, and words a phrase never ends on.
_STARTERS = frozenset("""i i'm i've i'll i'd you're you've you'll we we're we've we'll they they're he he's she she's
    it's and but or so if when while where why how who what cause 'cause because that this once don't can't won't
    never take come give tell let let's""".split())
_ALONE = frozenset("oh ooh yeah yes hey no uh ah la na whoa woah please baby".split())
_LEANING = frozenset("a an the my your our his her their to of and but or so if in on at for with from is are i'm it's".split())
_ENDING = ",.!?;:…—–)]}\"”"


def _smooth(value):
    value = min(1., max(0., value))
    return value * value * (3 - 2 * value)


def _alpha(colour, opacity):
    value = QColor(colour)
    value.setAlphaF(min(1., max(0., opacity)))
    return value


# --- words into code ---------------------------------------------------------------------

@dataclass
class Token:
    """One written word: its letters as code, each with the sung piece it belongs to."""
    letters: str
    raw: str
    pieces: list               # (when it is sung) for every syllable or word-timed part
    owner: list                # which piece each letter came from
    spelled: list              # the same for the word as written
    ends: bool = False         # the lyric itself pauses here: a comma, a full stop, a closing bracket
    opens: bool = False


def _letters(raw):
    """A word as it would be named in code: small letters, no apostrophes, dashes as underscores."""
    kept = []
    for i, ch in enumerate(raw):
        kind = unicodedata.category(ch)[0]
        if kind in "LNM":
            kept += [(out, i) for out in ch.lower()]
        elif ch in "-‐‑–—…/_&+" and kept and any(unicodedata.category(rest)[0] in "LN" for rest in raw[i + 1:]):
            if kept[-1][0] != "_":
                kept.append(("_", i))
    return kept


def tokens(line_words):
    """The line's written words; timed syllables of one word are joined, each keeping its own moment."""
    groups = []
    for word in line_words:
        if word.text == "♪" and word.start == word.end:
            continue
        if groups and groups[-1][-1].end == word.start:
            groups[-1].append(word)
        else:
            groups.append([word])
    result = []
    for group in groups:
        raw = "".join(word.text for word in group)
        owner_of = [k for k, word in enumerate(group) for _ in word.text]
        kept = _letters(raw)
        if not kept:
            if result and raw.strip()[-1:] in _ENDING + "-":
                result[-1].ends = True
            continue
        result.append(Token("".join(ch for ch, _ in kept), raw, [word.begin for word in group],
                            [owner_of[i] for _, i in kept], owner_of, raw[-1] in _ENDING, raw[0] in "([{\"“"))
    return result


def _written_whole(text):
    """Text that a chain of names and brackets would scramble: right-to-left, or written without spaces."""
    for ch in text:
        if unicodedata.bidirectional(ch) in ("R", "AL"):
            return True
        code = ord(ch)
        if (0x3040 <= code <= 0x30ff or 0x3400 <= code <= 0x9fff or 0xf900 <= code <= 0xfaff
                or 0x0e00 <= code <= 0x0eff or 0x1000 <= code <= 0x109f or 0x1780 <= code <= 0x17ff
                or 0x20000 <= code <= 0x3ffff):
            return True
    return False


def pauses(line, sung=True):
    """Split a line's tokens where the singer stops: at punctuation, brackets and, when every word has its own
    time, gaps that stand out in the line."""
    gaps = [after.pieces[0] - before.pieces[-1] for before, after in zip(line, line[1:])]
    usual = sorted(gaps)[len(gaps) // 2] if gaps else 0.
    chunks, current = [], []
    for i, token in enumerate(line):
        if current and token.opens:
            chunks.append(current)
            current = []
        current.append(token)
        rest = sung and i < len(gaps) and gaps[i] > max(PHRASE_GAP + KEYSTROKE * len(token.letters), usual * 1.7)
        if token.ends or rest:
            chunks.append(current)
            current = []
    return chunks + [current] if current else chunks


def phrases(line, sung=True):
    """The words of each statement: a line split at its pauses, then two to five words at a time."""
    return [words for chunk in pauses(line, sung) for words in _divide(chunk)]


def _divide(chunk):
    """The least awkward way to cut a run of words into statements."""
    size_cost = {1: 2.6, 2: .55, 3: 0., 4: .15, 5: .3, 6: 1.3}
    said = [token.raw.lower().replace("’", "'").strip(".,!?;:\"()[]…") for token in chunk]
    best = [(0., 0)] + [(math.inf, 0)] * len(chunk)
    for end in range(1, len(chunk) + 1):
        for size in range(1, min(6, end) + 1):
            start = end - size
            alone = size == 1 and (said[start] in _ALONE or (not start and len(said) > 1 and said[1] in _ALONE))
            cost = best[start][0] + (.1 if alone else size_cost[size])
            if start and (said[start] in _STARTERS or said[start - 1] in _ALONE):
                cost -= .5
            if end < len(chunk) and said[end - 1] in _LEANING and not alone:
                cost += 1.2
            if cost < best[end][0]:
                best[end] = (cost, start)
    cuts, end = [], len(chunk)
    while end:
        start = best[end][1]
        cuts.append(chunk[start:end])
        end = start
    return cuts[::-1]


def _spaced(group):
    """Scripts written without spaces between words put one between phrases, so each phrase is its own string."""
    parts = [[group[0]]]
    for before, token in zip(group, group[1:]):
        if _written_whole(before.raw) or _written_whole(token.raw):
            parts.append([])
        parts[-1].append(token)
    return parts


@dataclass
class Row:
    number: int
    line: int = -1             # the lyric line it was typed from; -1 for comments and empty lines
    author: int = -1           # 0 types with the block cursor, 1 is "you"
    text: str = ""
    roles: list = field(default_factory=list)      # per letter, one of the roles above
    typed: list = field(default_factory=list)      # when each letter appears
    whole: list = field(default_factory=list)      # when its whole word appears, for reduced motion
    turned: float = -math.inf  # when the camera sets off for it
    opened: float = -math.inf  # when the cursor lands on it
    haste: float = 7.5         # how briskly the camera has to come, for its first letters to be seen
    zoom: float = 1.

    @property
    def begun(self):
        return self.typed[0] if self.typed else self.opened

    @property
    def finished(self):
        return self.typed[-1] if self.typed else self.opened


class _Typist:
    """Collects a line's letters with their colours, and later gives each its moment."""

    def __init__(self):
        self.text, self.roles, self.marks = [], [], []

    def add(self, letters, role, mark):
        for i, ch in enumerate(letters):
            self.text.append(ch)
            self.roles.append(role)
            self.marks.append(mark[i] if isinstance(mark, list) else mark)


def _statement(typist, words, first, accented):
    """i need you -> i.need(you); leading words nest, as in ill.meet(you.somewhere(now));"""
    def name(k, prefix, role):
        token = words[k]
        ids = [(first + k, piece) for piece in token.owner]
        typist.add(prefix, PLAIN, ids[0])
        typist.add(token.letters, role, ids)
        return ids[-1]
    k, depth, last = 0, 0, None
    while k < len(words):
        role = (OBJECT if accented else OTHER) if k == 0 else PLAIN
        last = name(k, "(" if k else "", role)
        depth += bool(k)
        k += 1
        if k < len(words):
            last = name(k, ".", METHOD if accented else OTHER_METHOD)
            k += 1
            if k == len(words):
                typist.add("()", PLAIN, last)
        elif k == 1:
            typist.add("()", PLAIN, last)
    typist.add(")" * depth + ";", PLAIN, last)


def write_line(line, text, sung=True):
    """(text, roles, marks) of a lyric line as code; a mark is the (token, piece) a letter is typed with."""
    typist = _Typist()
    if _written_whole(text):
        # A string keeps the words in their own order and direction.
        right_to_left = any(unicodedata.bidirectional(ch) in ("R", "AL") for ch in text)
        groups = [line] if right_to_left else [part for group in pauses(line, sung) for part in _spaced(group)]
        first = 0
        for group in groups:
            start = (first, 0)
            typist.add((" " if first else "") + '"', QUOTE, start)
            for k, token in enumerate(group):
                kept = [(ch, piece) for ch, piece in zip(token.raw, token.spelled) if ch not in '"“”']
                typist.add(" " if k else "", PLAIN, (first + k, 0))
                typist.add("".join(ch for ch, _ in kept), PLAIN, [(first + k, piece) for _, piece in kept])
            first += len(group)
            end = (first - 1, len(group[-1].pieces) - 1)
            typist.add('"', QUOTE, end)
            typist.add(";", PLAIN, end)
        return "".join(typist.text), typist.roles, typist.marks
    first = 0
    for number, words in enumerate(phrases(line, sung)):
        if number:
            typist.add(" ", PLAIN, (first, 0))
        _statement(typist, words, first, number % 2 == 0)
        first += len(words)
    return "".join(typist.text), typist.roles, typist.marks


def keystrokes(line, marks, following):
    """(letter times, word times): every word is typed before the next one is sung."""
    typed, whole = [], []
    starts = [begin for token in line for begin in token.pieces]
    offset, order = {}, 0
    for t, token in enumerate(line):
        for piece in range(len(token.pieces)):
            offset[t, piece] = order
            order += 1
    k = 0
    while k < len(marks):
        end = k
        while end < len(marks) and marks[end] == marks[k]:
            end += 1
        order = offset[marks[k]]
        begin = starts[order]
        limit = next((value for value in starts[order + 1:] if value > begin), following)
        # A line's last word is typed a little early, before the page has to turn.
        room = .9 if end < len(marks) else .55
        step = max(0., min(KEYSTROKE, room * (limit - begin) / (end - k)))
        for i in range(end - k):
            typed.append(max(typed[-1] if typed else -math.inf, begin + i * step))
            whole.append(max(whole[-1] if whole else -math.inf, line[marks[k][0]].pieces[0]))
        k = end
    return typed, whole


def slug(title):
    """A song title as a file name: "Right Now (feat. Someone)" -> right-now.js"""
    title = re.sub(r"\s*[(\[].*?[)\]]", "", title or "") or (title or "")
    title = re.split(r"\s+[-–—]\s+", title)[0]
    name = "".join(ch for ch, _ in _letters(re.sub(r"\s+", "-", title.strip()))).strip("_").replace("_", "-")
    if len(name) > 22:
        name = name[:22].rsplit("-", 1)[0] if "-" in name[8:22] else name[:22]
    return (name or "lyrics") + ".js"


def _comment(text, accent_first):
    """// and the words, with the first or the last one in the accent colour."""
    text = " ".join((text or "").split()).lower()[:80]
    words = text.split(" ")
    at = 0 if accent_first else len(words) - 1
    roles = [PLAIN] * 3
    for i, word in enumerate(words):
        roles += [PLAIN] * bool(i) + [OBJECT if i == at else PLAIN] * len(word)
    return "// " + text, roles


class Document:
    """The whole file: comments, one row per sung line, empty rows for the breaks, and when each is typed."""

    def __init__(self, lines, timeline, title="", artist=""):
        self.name = slug(title)
        self.rows = []
        for text, first in ((title or "lyrics", True), (artist or "unknown artist", False)):
            text, roles = _comment(text, first)
            self.rows.append(Row(len(self.rows) + 1, text=text, roles=roles, typed=[-math.inf] * len(text),
                                 whole=[-math.inf] * len(text), zoom=ZOOMS[0]))
        written = [tokens(timeline.words[start:end]) for start, end in timeline.ranges]
        sung = [i for i, line in enumerate(written) if line]
        shots = 0
        for order, i in enumerate(sung):
            if order:
                self._break(lines, sung[order - 1], i, written[i])
            following = written[sung[order + 1]][0].pieces[0] if order + 1 < len(sung) else math.inf
            text, roles, marks = write_line(written[i], lines[i].text, bool(lines[i].words))
            typed, whole = keystrokes(written[i], marks, following)
            row = Row(len(self.rows) + 1, i, order % 2, text, roles, typed, whole, zoom=ZOOMS[shots % len(ZOOMS)])
            if order:
                # The camera waits for the last word of the line before to be typed, unless the next one is upon it.
                before = self.rows[-1]
                last = (max(before.whole[-1] + .1, min(before.finished - .03, typed[0] - HURRY)) if before.whole
                        else before.opened + .3)
                row.opened = min(typed[0], max(before.finished + .02, typed[0] - OPEN))
                row.turned = min(row.opened, max(last, typed[0] - LEAD))
                row.haste = min(16., max(7.5, 5.4 / (typed[0] + .12 - row.turned)))
            self.rows.append(row)
            shots += 1
        self.opened = [row.opened for row in self.rows]
        self.turned = [row.turned for row in self.rows]
        self.second = next((row.opened for row in self.rows if row.author == 1), math.inf)
        self.ended = self.rows[-1].finished

    def _break(self, lines, before, after, words):
        blank = next((lines[k].time for k in range(before + 1, after) if not lines[k].text.strip()), None)
        if blank is not None and words[0].pieces[0] - blank >= BREAK_ROW:
            opened = max(blank + .25, self.rows[-1].finished + .3)
            if opened < words[0].pieces[0] - LEAD - .2:
                self.rows.append(Row(len(self.rows) + 1, turned=opened, opened=opened, zoom=RESTING_ZOOM))

    def focus(self, position):
        """The newest row: the one being typed, or waiting for its first word."""
        return max(min(2, len(self.rows) - 1), bisect_right(self.opened, position) - 1)

    def shot(self, position):
        """The row the camera is on, or on its way to."""
        return max(min(2, len(self.rows) - 1), bisect_right(self.turned, position) - 1)

    def last_of(self, author, focus):
        """The row this person last typed on, or None before they joined."""
        for i in range(focus, -1, -1):
            if self.rows[i].author == author:
                return i
        return None

    def count(self, row, position, reduced=False):
        return bisect_right(row.whole if reduced else row.typed, position)


# --- the page as lettering ---------------------------------------------------------------

def _face(size, weight=QFont.Weight.DemiBold, stretch=100):
    face = QFont("Segoe UI Variable Display")
    face.setPixelSize(round(size))
    face.setWeight(weight)
    face.setStretch(stretch)
    face.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return face


class Lettering:
    """Laid-out rows, and tiles of them drawn at the sizes the camera asks for."""

    def __init__(self):
        self.layouts = {}
        self.tiles = OrderedDict()
        self.pixels = 0
        self.budget = TILE_PIXELS
        self.colours = ()

    def dye(self, colours):
        """New colours mean new lettering."""
        if colours != self.colours:
            self.clear()
            self.colours = colours

    def clear(self):
        self.layouts.clear()
        self.tiles.clear()
        self.pixels = 0

    def layout(self, row, count=None):
        """(layout, x of every letter's left edge plus the end); count lays out only what is typed so far."""
        key = (row.number, count)
        entry = self.layouts.get(key)
        if entry is None:
            text = row.text if count is None else row.text[:count]
            layout = QTextLayout(text, _face(UNIT))
            option = QTextOption()
            option.setWrapMode(QTextOption.WrapMode.NoWrap)
            option.setTextDirection(Qt.LayoutDirection.LeftToRight)
            layout.setTextOption(option)
            layout.setFormats(self._formats(row.roles[:len(text)]))
            layout.beginLayout()
            line = layout.createLine()
            line.setLineWidth(1e6)
            layout.endLayout()
            edges = [line.cursorToX(k)[0] * BROAD for k in range(len(text) + 1)]
            edges[-1] = max(edges[-1], line.naturalTextWidth() * BROAD)
            entry = self.layouts[key] = (layout, edges, line.ascent())
            if count is not None:
                # Only the line being typed is laid out letter by letter; its older states are never needed again.
                for old in [k for k in self.layouts if k[1] is not None and k != key][:-2]:
                    del self.layouts[old]
        return entry

    def has(self, row, index, scale):
        return (row.number, None, index, round(scale, 4), False) in self.tiles

    def tile(self, row, index, scale, outline=False, count=None):
        """One TILE-wide piece of a row at this scale, baseline-aligned in a box ROW high."""
        key = (row.number, count, index, round(scale, 4), outline)
        image = self.tiles.get(key)
        if image is not None:
            self.tiles.move_to_end(key)
            return image
        layout, edges, ascent = self.layout(row, count)
        length = max(edges) * scale + 6
        width = max(1, min(TILE, math.ceil(length) - index * TILE))
        height = max(1, math.ceil(ROW * scale))
        image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        p = QPainter(image)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.translate(-index * TILE, 0)
        p.scale(scale, scale)
        origin = QPointF(0, ROW / 2 + UNIT * .35 - ascent)
        if outline:
            path = QPainterPath()
            for run in layout.glyphRuns():
                raw = run.rawFont()
                for glyph, place in zip(run.glyphIndexes(), run.positions()):
                    shape = raw.pathForGlyph(glyph)
                    shape.translate(place + origin)
                    path.addPath(shape)
            path = QTransform.fromScale(BROAD, 1.).map(path)
            p.translate(0, 1.5 / scale)
            p.strokePath(path, QPen(QColor(0, 0, 0, 205), 3.8 / scale, Qt.PenStyle.SolidLine,
                                    Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.translate(0, -1.5 / scale)
        p.scale(BROAD, 1.)
        p.setPen(INK)
        layout.draw(p, origin)
        p.end()
        self.tiles[key] = image
        self.pixels += width * height
        while self.pixels > self.budget and len(self.tiles) > 1:
            _, old = self.tiles.popitem(last=False)
            self.pixels -= old.width() * old.height()
        return image

    def _formats(self, roles):
        ranges, start = [], 0
        for k in range(1, len(roles) + 1):
            if k == len(roles) or roles[k] != roles[start]:
                span = QTextLayout.FormatRange()
                span.start, span.length = start, k - start
                look = QTextCharFormat()
                look.setForeground(QColor(self.colours[roles[start]]))
                span.format = look
                ranges.append(span)
                start = k
        return ranges


# --- the camera --------------------------------------------------------------------------

def _settle(value, velocity, target, elapsed, frequency):
    """A critically damped spring, exact for any frame rate."""
    if elapsed <= 0:
        return value, velocity
    delta = value - target
    impulse = velocity + frequency * delta
    decay = math.exp(-frequency * elapsed)
    return target + (delta + impulse * elapsed) * decay, (velocity - frequency * impulse * elapsed) * decay


def _chance(number):
    """0 to 1, scattered, and the same for the same line every time."""
    value = math.sin(number * 91.7 + 4.1) * 47453.5453
    return value - math.floor(value)


def sway(seconds):
    """A hand-held camera's slow roll, about -1 to 1: swings of eight to ten seconds with smaller ones inside."""
    return (.58 * math.sin(math.tau * seconds / 9.1 + .6) + .34 * math.sin(math.tau * seconds / 6.7 + 2.1)
            + .16 * math.sin(math.tau * seconds / 3.7 + 4.))


def tilt(seconds, line, resting=False):
    """Degrees the page is turned, clockwise positive. Every line tips it the other way, never by the same amount."""
    side = (1 if line % 2 else -1) * (.35 + .65 * _chance(line))
    return (SWAY * sway(seconds) + LEAN * side) * (.55 if resting else 1.)


def breath(seconds):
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
        self.roll, self.vroll = _settle(self.roll, self.vroll, roll, elapsed, 3.2)
        if abs(self.roll - roll) < .004 and abs(self.vroll) < .02:
            self.roll, self.vroll = roll, 0.

    def follow(self, x, y, zoom, elapsed, haste, span):
        # Slow to follow the typing, so the cursor runs a little ahead; quick to come back for a new line.
        behind = (x - self.x) * math.exp(self.zoom) / span
        pace = haste if behind < 0 else min(haste, 4.2 + 18 * max(0., behind - .08))
        self.x, self.vx = _settle(self.x, self.vx, x, elapsed, pace)
        self.y, self.vy = _settle(self.y, self.vy, y, elapsed, haste)
        self.zoom, self.vzoom = _settle(self.zoom, self.vzoom, zoom, elapsed, haste * .76)
        if abs(self.zoom - zoom) < .0012 and abs(self.vzoom) < .01:
            self.zoom, self.vzoom = zoom, 0.   # settled lettering is drawn pixel for pixel


# --- painting ----------------------------------------------------------------------------

def _lift(colour):
    """The colour, bright enough to read on the editor."""
    colour = QColor(colour)
    for _ in range(12):
        if _luminance(colour) >= .24:
            break
        colour = mix(colour, QColor("#ffffff"), .1)
    return colour


def _strong(colour):
    return colour.isValid() and colour.hsvSaturationF() > .16 and colour.valueF() > .1


def accent(controller):
    """The song's own colour, bright enough to read on the editor, or coral when it has none."""
    return _lift(next((colour for colour in vivid(controller) if _strong(colour)), CORAL))


def _luminance(colour):
    parts = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4
             for v in (colour.redF(), colour.greenF(), colour.blueF())]
    return .2126 * parts[0] + .7152 * parts[1] + .0722 * parts[2]


def _deep(colour, level):
    """The colour turned down until it is no brighter than this: a dye for the page, never a light in the eyes."""
    colour = QColor.fromHsvF(max(0., colour.hsvHueF()), min(.86, colour.hsvSaturationF()), colour.valueF())
    for _ in range(40):
        if _luminance(colour) <= level:
            break
        colour = QColor.fromHsvF(max(0., colour.hsvHueF()), colour.hsvSaturationF(), colour.valueF() * .92)
    return colour


@dataclass(frozen=True)
class Dress:
    """Every colour on the page."""
    main: QColor               # the block cursor, the tab's edge and the first words
    other: QColor              # the light above the page
    inks: tuple                # the lettering, by role
    person: QColor             # the one called "you"
    square: QColor             # the file's icon
    number: QColor
    row: QColor                # behind the line of the first typist
    ground: tuple              # the page, top and bottom
    pools: tuple = ()          # two lights moving under the page; only a page in the song's colours has them


def _colours(main, other=None):
    """The page's inks by role. With one colour, white takes turns with it; with two, they take turns."""
    def soft(colour):
        return mix(mix(colour, INK, .38), GROUND, .1).name()
    if other is None:
        return INK.name(), main.name(), soft(main), soft(main), INK.name(), soft(main)
    return mix(INK, main, .1).name(), main.name(), soft(main), soft(main), other.name(), soft(other)


ORANGE = Dress(CORAL, AMBER, _colours(CORAL), INK, QColor("#f2c230"), QColor("#a7a3b4"), QColor(132, 142, 186, 30),
               (mix(QColor("#221d2d"), CORAL, .02), mix(QColor("#181521"), CORAL, .015)))


@lru_cache(maxsize=64)
def _song_dress(first, second):
    first, second = QColor(first), QColor(second)
    main = _lift(first if _strong(first) else second if _strong(second) else CORAL)
    # A song of one colour, or none, takes turns with a paler kind of it.
    other = _lift(second) if _strong(second) and _strong(first) else mix(main, INK, .5)
    if max(abs(main.red() - other.red()), abs(main.green() - other.green()), abs(main.blue() - other.blue())) < 40:
        other = mix(main, INK, .5)
    return Dress(main, other, _colours(main, other), mix(other, INK, .25), other, mix(QColor("#a7a3b4"), main, .3),
                 _alpha(mix(main, QColor("#8f97b8"), .35), .15),
                 (_deep(main, .011), _deep(other, .006)), (_deep(main, .085), _deep(other, .085)))


def dress(controller):
    """Code's own orange and white, or the song's colours as they are this moment in Code colour."""
    if getattr(controller, "lyric_style", CODE) != CODE_COLOUR:
        return ORANGE
    return _song_dress(*(colour.rgb() for colour in vivid(controller)))


def _pool_places(controller, w, h):
    """Where the two lights under the page are now, how wide and how strong: they drift, and swell with the music."""
    seconds = 0. if getattr(controller, "reduced_motion", False) else float(getattr(controller, "motion_time", 0.) or 0.)
    energy = swell(controller)
    return ((w * (.80 + .11 * math.sin(seconds * .19 + .5)), h * (.20 + .13 * math.cos(seconds * .16)),
             max(w, h) * (.46 + .07 * energy), .62 + .38 * energy),
            (w * (.17 + .11 * math.sin(seconds * .15 + 2.6)), h * (.86 + .10 * math.sin(seconds * .21 + 1.)),
             max(w, h) * (.44 + .07 * energy), .55 + .38 * energy))


def paint_editor_ground(p, rect, controller, opacity=1., radius=0.):
    """The dark page behind the code; in Code colour it is dyed by the song, with two of its lights moving under it."""
    rect, look = QRectF(rect), dress(controller)
    shade = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    shade.setColorAt(0, _alpha(look.ground[0], opacity))
    shade.setColorAt(1, _alpha(look.ground[1], opacity))
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    brushes = [shade]
    for colour, (x, y, reach, strength) in zip(look.pools, _pool_places(controller, rect.width(), rect.height())):
        light = QRadialGradient(rect.topLeft() + QPointF(x, y), reach)
        for place, level in ((0, 1.), (.35, .62), (.7, .17), (1, 0.)):
            light.setColorAt(place, _alpha(colour, strength * level * opacity))
        brushes.append(light)
    if radius:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
    for brush in brushes:
        p.setBrush(brush)
        if radius:
            p.drawRoundedRect(rect, radius, radius)
        else:
            p.drawRect(rect)
    p.restore()


# How much of a room the page hides when it fills it; moving rooms still breathe through it.
PAGE_COVER = {"flow_lyrics": .8, "water": .88}


def fills(style, scene, words_only=False):
    """Whether these lyrics are a page of their own there: Code, in a room with nothing else in it."""
    return style in (CODE, CODE_COLOUR) and (scene == "lyrics" or words_only)


class Stage:
    """Everything one lyric canvas remembers between frames."""

    def __init__(self):
        self.document = None
        self.key = None
        self.lettering = Lettering()
        self.camera = Camera()
        self.phase = self.position = None
        self.seen = 0.
        self.size = None
        self.scales = (1., 1.)
        self.focus = None
        self.blurred = 0.       # how far the last frame was smeared, in pixels
        self.inked = self.coming = None

    def tint(self, controller):
        """The page's colours now. A new song's glide in; the lettering takes them in a few steps, not every frame."""
        look = dress(controller)
        pair = look.main, look.other
        if self.inked is None:
            self.inked = pair
        apart = max(abs(x - y) for new, old in zip(pair, self.inked) for x, y in zip(new.getRgb()[:3], old.getRgb()[:3]))
        settled = self.coming is not None and all(new.rgb() == old.rgb() for new, old in zip(pair, self.coming))
        if apart >= 20 or (apart and settled) or look.inks == ORANGE.inks:
            self.inked = pair
        self.coming = pair
        self.lettering.dye(ORANGE.inks if look is ORANGE else _colours(*self.inked))
        return look

    def read(self, canvas):
        c = canvas.controller
        key = (canvas._timeline_key, c.track.title, c.track.artist)
        if key != self.key:
            self.key = key
            self.document = Document(c.lyrics.lines, canvas.timeline, c.track.title, c.track.artist)
            self.lettering.clear()
            self.camera.placed = False
            self.position = None
        return self.document


def stage_of(canvas):
    stage = getattr(canvas, "_code_stage", None)
    if stage is None:
        stage = canvas._code_stage = Stage()
    return stage


def _page_scale(canvas):
    """Screen pixels per page unit at a zoom of one, and how much of the zooming this canvas has room for."""
    w, h = canvas.width(), canvas.height()
    if canvas.mode == "floating":
        return canvas._base_size() * 1.5 / ROW, .25
    pitch = max(21., min(h * .118, w * .085))
    return pitch / ROW, min(1., max(.45, h / 620))


def _shot(stage, canvas, position, reduced):
    """Where the camera wants to be: (x, y, log zoom) and the scale of settled lettering."""
    doc, w, h = stage.document, canvas.width(), canvas.height()
    unit, reach = _page_scale(canvas)
    index = doc.shot(position)
    row = doc.rows[index]
    resting = row.author < 0 or (index == len(doc.rows) - 1 and position > doc.ended + 2.)
    zoom = (RESTING_ZOOM if resting else row.zoom) ** reach
    _, edges, _ = stage.lettering.layout(row)
    if reduced and row.text:
        # Still: one framing per line that shows all of it when it can, and turns a page when it can't.
        zoom = min(1., max(.62, (w * .8) / (max(edges) * unit + 1)))
    scale = unit * zoom
    count = doc.count(row, position, reduced)
    here = _cursor_x(stage, row, count)
    if not reduced and 0 <= count < len(row.typed) and not _written_whole(row.text):
        # Between two keystrokes the camera glides on, so its path is a curve and not a staircase.
        gap = row.typed[count] - (row.typed[count - 1] if count else row.typed[count] - .12)
        lead = min(.12, max(1e-3, gap))
        here += (edges[count + 1] - edges[count]) * _smooth((position - row.typed[count] + lead) / lead)
    left = (.5 - .12) * w / scale - UNIT * 1.75
    if reduced:
        page = w * .8 / scale
        x = left + page * .82 * max(0, math.ceil((here - page) / (page * .82)))
    elif canvas.mode == "floating":
        x = max((.5 - .06) * w / scale, here - .06 * w / scale)
    elif resting or row.zoom <= WIDE:
        x = max(left, here - .03 * w / scale) if not resting else left
    else:
        x = here
    return x, (index + .5) * ROW - (LEVEL - .5) * h / scale, math.log(zoom), scale


def _cursor_x(stage, row, count):
    """Just after the last typed letter, wherever that is when a line runs right to left."""
    if _written_whole(row.text) and 0 < count < len(row.text):
        return max(stage.lettering.layout(row, count)[1])
    return stage.lettering.layout(row)[1][count]


def paint_code(canvas, p, phase):
    c = canvas.controller
    stage = stage_of(canvas)
    doc = stage.read(canvas)
    position = c.position + c.offset / 1000
    reduced = bool(getattr(c, "reduced_motion", False))
    w, h = canvas.width(), canvas.height()
    floating = canvas.mode == "floating"
    full = bool(getattr(canvas, "full_bleed", False))
    dpr = canvas.devicePixelRatioF()
    playing = bool(c.track.playing)
    if stage.position is not None and 0 < stage.position - position < .15:
        position = stage.position         # a small correction from the player must not take letters back
    now = time.monotonic()
    elapsed = max(0., phase - stage.phase) if stage.phase is not None else 0.
    if not playing:
        elapsed = min(.05, now - stage.seen)        # the song's clock stands still, but a page on its way comes to rest
    stage.seen = now
    jumped = (stage.position is None or position < stage.position - .15
              or position - stage.position > max(.85, elapsed * 2 + .35))
    look = stage.tint(c)
    unit, _ = _page_scale(canvas)
    stage.lettering.budget = min(TILE_PIXELS, max(1_500_000, round(w * h * dpr * dpr * 10)))
    x, y, zoom, settled = _shot(stage, canvas, position, reduced)
    camera = stage.camera
    row = doc.rows[doc.shot(position)]
    # Small canvases have less room to turn in; desktop lyrics, a long low strip, hardly any.
    room = 0. if reduced else _page_scale(canvas)[1]
    roll = room * tilt(phase, row.number, row.author < 0)
    if reduced or jumped or not camera.placed or stage.size != (w, h):
        camera.place(x, y, zoom, roll)
        stage.scales = (settled, settled)
    else:
        # A whip gathers speed over its first few frames.
        haste = row.haste * (.5 + .5 * _smooth((position - row.turned) / .12) if playing else 1.)
        camera.follow(x, y, zoom, elapsed, haste, w / unit)
        # The camera banks into a whip, as one does when it is swung round.
        swung = camera.vx * unit * math.exp(camera.zoom) / w
        camera.turn(roll + room * BANK * max(-3.5, min(3.5, swung + STEADY if swung < -STEADY else 0.)), elapsed)
    stage.phase, stage.position, stage.size = phase, position, (w, h)
    if abs(settled - stage.scales[1]) > 1e-6:
        stage.scales = (stage.scales[1], settled)
    rested = camera.zoom == zoom
    scale = settled if rested else unit * math.exp(camera.zoom)
    if not reduced:
        scale *= breath(phase)
    focus = doc.focus(position)
    view = _View(stage, w, h, scale, dpr, focus, position, reduced, floating, look, playing, camera.roll, rested)
    view.energy = swell(c) if look.pools else 0.

    # How far the page moves while the shutter is open. Following the typing stays sharp; only a whip smears.
    smear, speed = (0., 0.), math.hypot(camera.vx, camera.vy) * scale
    travel = speed * SHUTTER
    length = 0. if reduced else min(w * SMEAR, travel * _smooth((speed / w - STEADY) / (WHIP - STEADY)))
    if length < 1.5:
        length = 0.
    else:
        smear = tuple(way * scale * SHUTTER * length / travel for way in (camera.vx, camera.vy))
    stage.blurred = length

    p.save()
    if not floating:
        if not full:
            paint_editor_ground(p, QRectF(0, 0, w, h), c, 1., min(18., h * .06))
        view.turn(p)
        view.paint_top(p, full)
        view.paint_current_line(p)
    if floating:
        _through_fade(p, w, h, dpr, view)
    elif length:
        _through_shutter(p, w, h, dpr, view, smear, length)
    else:
        view.paint_page(p)
    p.restore()
    canvas._hit_rows += view.hits
    if not reduced and not length:
        view.prepare_next(canvas)


def _through_shutter(p, w, h, dpr, view, smear, length):
    """The page while it whips past: drawn once, then folded onto itself along its path."""
    share = dpr * (.34 if length > 40 else .5 if length > 7 else .75)     # a long smear hides what is left out
    pad = math.ceil(length / 2) + 2
    across, down = pad + view.over_x, pad + view.over_y
    bottom = min(h + view.over_y, view.at_y((view.focus + 1) * ROW)) + pad      # there is nothing to smear below the last line
    if bottom <= -down:
        return
    layer = QImage(max(1, round((w + across * 2) * share)), max(1, round((bottom + down) * share)),
                   QImage.Format.Format_ARGB32_Premultiplied)
    layer.fill(Qt.GlobalColor.transparent)
    ink = QPainter(layer)
    ink.setRenderHint(QPainter.RenderHint.Antialiasing)
    ink.scale(share, share)
    ink.translate(across, down)
    view.device, view.margin = share, across
    view.paint_page(ink)
    ink.end()
    dx, dy = -smear[0] * share, -smear[1] * share
    moved = [0., 0.]
    for k in range(1, max(1, min(6, math.ceil(math.log2(max(2., length * share))))) + 1):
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
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    p.drawImage(QRectF(-across - moved[0] / share, -down - moved[1] / share, layer.width() / share,
                       layer.height() / share), layer)


def _through_fade(p, w, h, dpr, view):
    """On the desktop there is no page: the code itself thins out towards the edges."""
    layer = QImage(max(1, round(w * dpr)), max(1, round(h * dpr)), QImage.Format.Format_ARGB32_Premultiplied)
    layer.setDevicePixelRatio(dpr)
    layer.fill(Qt.GlobalColor.transparent)
    ink = QPainter(layer)
    ink.setRenderHint(QPainter.RenderHint.Antialiasing)
    ink.save()
    view.turn(ink)
    view.paint_page(ink)
    ink.restore()
    ink.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
    for end, margin in ((QPointF(w, 0), min(.08, 60 / max(1, w))), (QPointF(0, h), .16)):
        fade = QLinearGradient(QPointF(0, 0), end)
        for place, level in ((0, 0), (margin, 255), (1 - margin, 255), (1, 0)):
            fade.setColorAt(place, QColor(0, 0, 0, level))
        ink.fillRect(QRectF(0, 0, w, h), fade)
    ink.end()
    p.drawImage(QPointF(0, 0), layer)


class _View:
    """One frame of the page as the camera sees it."""

    def __init__(self, stage, w, h, scale, dpr, focus, position, reduced, floating, look, playing, roll=0., rested=True):
        self.stage, self.doc, self.w, self.h = stage, stage.document, w, h
        self.scale, self.device, self.focus, self.position = scale, dpr, focus, position
        self.reduced, self.floating, self.playing = reduced, floating, playing
        self.look, self.energy = look, 0.          # energy: how much the music is swelling, for a page that shows it
        self.hits = []
        self.dpr = dpr
        self.unit = UNIT * scale
        self.pitch = ROW * scale
        self.shot = self.doc.shot(position)
        self.roll, self.rested = roll, rested
        lean = abs(math.sin(math.radians(roll)))
        self.over_x, self.over_y = math.ceil(h / 2 * lean), math.ceil(w / 2 * lean)    # what a turned page shows past the edges
        self.margin = self.over_x                       # how far past the window's sides lettering is needed
        self.left = w / 2 - stage.camera.x * scale      # where the page's own corner is on the screen
        self.top = h / 2 - stage.camera.y * scale
        if reduced and scale == stage.scales[1]:
            # At rest the page moves by whole device pixels, letters and cursor together.
            self.left, self.top = round(self.left * dpr) / dpr, round(self.top * dpr) / dpr

    def at_x(self, x):
        return x * self.scale + self.left

    def at_y(self, y):
        return y * self.scale + self.top

    def turn(self, p):
        """Turn what is painted next about the middle of the window."""
        if self.roll:
            p.setTransform(self.turned(), True)

    def turned(self):
        return QTransform().translate(self.w / 2, self.h / 2).rotate(self.roll).translate(-self.w / 2, -self.h / 2)

    # Behind the lettering

    def paint_top(self, p, full):
        """The top edge of the editor, with the room's light resting on it."""
        top = self.at_y(TAB)
        if top < 1 - self.over_y or top > self.h * 1.3:
            return
        look, lift = self.look, 1. + .7 * self.energy
        warm = mix(look.main, look.other, .5)
        reach = max(self.h * .3, 60.) if full else min(self.h * .3, max(20., top))      # a panel's light ends inside it
        p.save()
        p.translate(self.w / 2, top)
        p.scale(self.w * .46 / reach, 1.)
        light = QRadialGradient(QPointF(), reach)
        light.setColorAt(0, _alpha(warm, .4 * lift))
        light.setColorAt(.4, _alpha(warm, .19 * lift))
        light.setColorAt(1, _alpha(warm, 0))
        p.fillRect(QRectF(-reach * 1.2, -reach, reach * 2.4, reach), light)
        p.restore()
        edge = QLinearGradient(0, 0, self.w, 0)
        # In the song's colours the line runs from one of them to the other.
        ends = (look.main, warm, look.other) if look.pools else (warm,) * 3
        for colour, place, level in zip(ends, (0, .5, 1), (.1, .6, .1)):
            edge.setColorAt(place, _alpha(colour, min(1., (level + (.25 if look.pools and level < .5 else 0.)) * lift)))
        p.fillRect(QRectF(-self.over_x, top, self.w + 2 * self.over_x, max(1., self.scale)), edge)

    def paint_current_line(self, p):
        at = self.doc.last_of(0, self.focus)
        if at is not None:
            y = self.at_y(at * ROW)
            if -self.pitch - self.over_y < y < self.h + self.over_y:
                p.fillRect(QRectF(-self.over_x, y, self.w + 2 * self.over_x, self.pitch), self.look.row)

    # The lettering

    def softness(self, y):
        """Lines well above the one being typed fall out of focus."""
        if self.reduced or self.floating:
            return 1.
        away = LEVEL - y / self.h - .3
        radius = max(0., away) * .05 * self.h * min(1.2, math.exp(self.stage.camera.zoom)) * self.dpr
        return min(SOFTNESS[-1], 1. + radius * .55)

    def strength(self, index):
        """A finished line rests a little darker than the one being typed."""
        if index == self.focus:
            return 1.
        behind = self.focus - index
        turned = _smooth((self.position - self.doc.rows[self.focus].opened) / .5) if not self.reduced else 1.
        level = lambda distance: 1. if distance <= 0 else max(.6, .93 - .055 * (distance - 1))
        return level(behind - 1) + (level(behind) - level(behind - 1)) * turned

    def paint_page(self, p):
        p.save()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        first = max(0, math.floor((self.stage.camera.y - (self.h / 2 + self.over_y) / self.scale) / ROW))
        for index in range(first, self.focus + 1):
            self._row(p, index)
        if not self.floating:
            self._tab(p)
        for author in (0, 1):
            self._cursor(p, author)
        p.restore()

    def _row(self, p, index):
        row = self.doc.rows[index]
        y = self.at_y(index * ROW)
        if y > self.h + self.over_y or y + self.pitch < -self.over_y:
            return
        opacity, soft = self.strength(index), self.softness(y + self.pitch / 2)
        if not self.floating:
            self._number(p, row, y, opacity, soft)
        if not row.text:
            return
        count = self.doc.count(row, self.position, self.reduced)
        if not count:
            return
        whole = _written_whole(row.text)
        typing = count < len(row.text)
        _, edges, _ = self.stage.lettering.layout(row, count if whole and typing else None)
        end = max(edges) if whole or not typing else edges[count]
        # Lettering is kept at a few degrees of blur, faded into each other as a line drifts out of focus.
        step = bisect_right(SOFTNESS, soft) - 1
        further = (soft - SOFTNESS[step]) / (SOFTNESS[step + 1] - SOFTNESS[step]) if step + 1 < len(SOFTNESS) else 0.
        for level, share in ((step, 1 - further), (step + 1, further)):
            if share > .06:
                self._letters(p, row, y, end, opacity * share, SOFTNESS[level], count if whole and typing else None,
                              clipped=typing and not whole)
        left, right = self.at_x(0), self.at_x(end)
        if row.line >= 0:
            self._touch(QRectF(left - 9, y, right - left + 18, self.pitch), row.line)

    def _touch(self, box, line):
        """Where a click finds this line: a turned line is a row of short upright boxes."""
        window = QRectF(0, 0, self.w, self.h)
        if not self.roll:
            parts = [box]
        else:
            box = box.intersected(window.adjusted(-self.over_x, -self.over_y, self.over_x, self.over_y))
            count, turned = max(1, math.ceil(box.width() / max(40., self.pitch * 2))), self.turned()
            wide = box.width() / count
            parts = [turned.mapRect(QRectF(box.x() + i * wide, box.y(), wide, box.height())) for i in range(count)]
        for part in parts:
            part = part.intersected(window)
            if part.width() > 0 and part.height() > 0:
                self.hits.append((QRectF(part.toAlignedRect()), line))

    def lettering_scale(self):
        """The size to draw letters at: that of the settled shot before or after, whichever holds the detail."""
        before, after = self.stage.scales
        enough = [size for size in (before, after) if size >= self.scale * .985]
        return min(enough) if enough else max(before, after)

    def _letters(self, p, row, y, end, opacity, soft, count, clipped):
        made = self.lettering_scale() * self.dpr
        if soft > 1.:
            made = 1.3 ** round(math.log(made / soft, 1.3))     # near enough, and shared between shots
        ratio = self.scale / made                       # canvas pixels per tile pixel
        x0 = self.at_x(0)
        exact = abs(ratio * self.device - 1.) < 1e-6
        if exact:
            # Whole device pixels keep settled lettering crisp.
            x0, y = round(x0 * self.device) / self.device, round(y * self.device) / self.device
        limit = end * made + (0 if clipped else 6)
        first = max(0, math.floor((-self.margin - x0) / ratio / TILE))
        last = min(math.ceil(limit / TILE) - 1, math.floor((self.w + self.margin - x0) / ratio / TILE))
        p.setOpacity(opacity)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        for index in range(first, last + 1):
            image = self.stage.lettering.tile(row, index, made, self.floating, count)
            wide = min(image.width(), limit - index * TILE)
            if wide > 0:
                p.drawImage(QRectF(x0 + index * TILE * ratio, y, wide * ratio, image.height() * ratio), image,
                            QRectF(0, 0, wide, image.height()))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(1.)

    def _number(self, p, row, y, opacity, soft):
        right = self.at_x(-UNIT * .62)
        if right < -self.over_x or right > self.w + self.over_x + self.unit * 2 or soft > 3.:
            return
        size = self.unit * .7
        face = _face(max(5., size), QFont.Weight.Normal, 104)
        p.setFont(face)
        p.setPen(_alpha(self.look.number, .74 * opacity / soft))
        p.drawText(QRectF(right - self.unit * 3, y, self.unit * 3, self.pitch),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, str(row.number))

    def _tab(self, p):
        """The file's tab, and how many people are in it."""
        top = self.at_y(TAB)
        height = ROW * .68 * self.scale
        if top + height < -self.over_y or top > self.h + self.over_y:
            return
        soft = self.softness(top + height / 2)
        opacity = max(.2, 1.2 - .2 * soft) * self.strength(0)
        u = self.unit
        face = _face(max(5., u * .74), QFont.Weight.Medium, 104)
        metrics = QFontMetricsF(face)
        left = self.at_x(-UNIT * 1.75)
        name = metrics.horizontalAdvance(self.doc.name)
        width = u * .92 + name + u * 1.55
        p.fillRect(QRectF(left, top, width, height), _alpha(QColor("#3a3846"), .62 * opacity))
        p.fillRect(QRectF(left, top, width, max(1.5, u * .05)), _alpha(self.look.main, opacity))
        middle = top + height / 2
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_alpha(self.look.square, opacity))
        p.drawRoundedRect(QRectF(left + u * .28, middle - u * .19, u * .34, u * .38), u * .04, u * .04)
        p.setFont(face)
        p.setPen(_alpha(INK, .92 * opacity))
        text = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        p.drawText(QRectF(left + u * .84, top, name + u, height), text, self.doc.name)
        x, arm = left + width - u * .48, u * .16
        p.setPen(QPen(_alpha(INK, .8 * opacity), max(1., u * .055), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(x - arm, middle - arm), QPointF(x + arm, middle + arm))
        p.drawLine(QPointF(x - arm, middle + arm), QPointF(x + arm, middle - arm))
        joined = 1. if self.reduced and self.position >= self.doc.second else _smooth((self.position - self.doc.second) / .3)
        x = left + width + u * .62
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_alpha(self.look.main, opacity))
        p.drawEllipse(QPointF(x, middle), u * .16, u * .16)
        if joined > 0:
            p.setBrush(_alpha(self.look.person, opacity * joined))
            p.drawEllipse(QPointF(x + u * .24 * joined, middle), u * .16, u * .16)
        p.setPen(_alpha(INK, .9 * opacity))
        p.drawText(QRectF(x + u * (.34 + .24 * joined), top, u * 6, height), text, "2 here" if joined > .5 else "1 here")

    # The people typing

    def _blinks_off(self, row, count):
        if self.reduced or not self.playing:
            return False
        latest = row.typed[count - 1] if count else row.opened
        idle = self.position - (latest if math.isfinite(latest) else 0.)
        return idle > BLINK and int(idle / BLINK) % 2 == 1

    def _cursor(self, p, author):
        at = self.doc.last_of(author, self.focus)
        if at is None:
            return
        row = self.doc.rows[at]
        y = self.at_y(at * ROW)
        if y + self.pitch < -self.over_y or y > self.h + self.over_y:
            return
        count = self.doc.count(row, self.position, self.reduced)
        u, middle = self.unit, y + self.pitch / 2
        x = self.at_x(_cursor_x(self.stage, row, count))
        if author:
            since = self.position - row.begun + .16
            if 0 < since < RING_SECONDS and not self.reduced:
                grown = since / RING_SECONDS
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(_alpha(self.look.person, (1 - grown) ** .7), max(1.5, u * .06)))
                radius = u * (.25 + .75 * (1 - (1 - grown) ** 3))
                p.drawEllipse(QPointF(self.at_x(-UNIT * .1), middle), radius, radius)
        if self._blinks_off(row, count):
            return
        if author:
            thin = max(1.5, u * .055)
            face = _face(max(5., u * .6), QFont.Weight.DemiBold, 104)
            wide = QFontMetricsF(face).horizontalAdvance("you") + u * .36
            tag = QRectF(x + thin + u * .06, middle - u * .39, wide, u * .78)
            if self.floating:
                p.fillRect(tag.adjusted(-u * .1, -1.5, 1.5, 2.5), QColor(0, 0, 0, 120))
            p.fillRect(QRectF(x + u * .03, middle - u * .56, thin, u * 1.12), self.look.person)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self.look.person)
            p.drawRoundedRect(tag, u * .05, u * .05)
            p.setFont(face)
            p.setPen(QColor("#2a2733"))
            p.drawText(tag, Qt.AlignmentFlag.AlignCenter, "you")
            return
        block = QRectF(x + u * .05, middle - u * .56, u * .46, u * 1.12)
        bright = mix(self.look.main, QColor("#ffffff"), .1)
        p.setPen(Qt.PenStyle.NoPen)
        if self.floating:
            p.fillRect(block.adjusted(-1.5, -1.5, 1.5, 2.5), QColor(0, 0, 0, 120))
        else:
            glow = QRadialGradient(block.center(), u * .95)
            glow.setColorAt(0, _alpha(bright, .3 + .4 * self.energy))
            glow.setColorAt(1, _alpha(bright, 0))
            p.fillRect(QRectF(block.center().x() - u, middle - u, u * 2, u * 2), glow)
        p.setBrush(bright)
        p.drawRoundedRect(block, u * .04, u * .04)

    def prepare_next(self, canvas):
        """While nothing hurries, draw one tile of the next shot, so a closer or wider line starts smoothly."""
        rows, following = self.doc.rows, self.shot + 1
        if following >= len(rows) or self.floating or not self.rested:
            return
        unit, reach = _page_scale(canvas)
        made = unit * rows[following].zoom ** reach * self.dpr
        if abs(made - self.stage.scales[1] * self.dpr) < 1e-6:
            return
        across = math.ceil(self.w * .6 * self.dpr / TILE)
        for index in range(following, max(-1, following - 5), -1):
            row = rows[index]
            if not row.text or _written_whole(row.text):
                continue
            length = math.ceil((max(self.stage.lettering.layout(row)[1]) * made + 6) / TILE)
            for tile in range(min(across, length)):
                if not self.stage.lettering.has(row, tile, made):
                    self.stage.lettering.tile(row, tile, made)
                    return
