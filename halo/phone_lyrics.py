"""Phone: every few words arrive in another piece of a phone's screen: a timer, a map, a payment, a message.

The pieces are one long column on black, seen through a window that is as tall as one of them. A new piece
springs up from below and pushes the last one out through the window's soft upper edge. Everything is a function
of the song's place alone, so a seek or a pause always shows the right moment. Sizes are pixels of a 1920 x 1080
picture.
"""
from bisect import bisect_right
from dataclasses import dataclass, field
from functools import lru_cache
import math

from PySide6.QtCore import QPointF, QRectF, Qt, QTextBoundaryFinder
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter, QPainterPath, QPen,
                           QPolygonF, QRadialGradient, QTransform)

from .film import Stage, alpha, chance, fold, smooth
from .lyric_rendering import symbol_kind
from .room_light import mix


# --- the column --------------------------------------------------------------------------

WIDE = 1054.                   # the widest piece; messages and the cash card stand at its right edge
LEFT, RIGHT = 960 - WIDE / 2, 960 + WIDE / 2
TOP, FOOT = 308., 733.         # the window the column is seen through
FADE = 36.                     # how softly it ends at the top
GAP = 28.                      # between two pieces
MAP, PAY, TIMER, CARD, CASH = 968., 1054., 965., 601., 721.      # how wide each piece is

# --- in time -----------------------------------------------------------------------------

AHEAD = .12                    # a piece sets off this long before its first word
WORD_AHEAD = .1                # and a word this long before it is sung, so that it stands there in time
BRIEF = .5                     # a piece that would be up for less takes the next few words as well
MOST = 7                       # but never more words than this
BREAK = 3.                     # a wait at least this long gets a timer of its own
HELD = .8                      # a last word held this long sends a ring out from its piece
SHUTTER = 1 / 60
RISE = .85                     # how far below its line a word starts, in sizes of its lettering

# How long each spring takes to swing, and how much of its swing it loses: (response, damping).
SCROLL, GROW, WORD, WORD_GROW, POP = (.48, .72), (.51, .47), (.24, .5), (.22, .36), (.32, .5)

# --- its colours -------------------------------------------------------------------------

BLACK, WHITE, SOFT = QColor("#000000"), QColor("#f7f7fb"), QColor("#b9bac6")
PANEL, DARK = QColor("#1b1c25"), QColor("#0e0f15")
BLUE, BUTTON, GREEN = QColor("#3570e6"), QColor("#4d8df7"), QColor("#4fd68b")
PURPLE, CYAN, ORANGE = QColor("#b266e6"), QColor("#6bcdf0"), QColor("#ff9f43")
SLATE = QColor("#2c3350")

# The order the pieces come in, and each one's colour.
ORDER = (("timer", PURPLE), ("timer", GREEN), ("timer", CYAN), ("map", PURPLE), ("pay", BUTTON), ("message", BLUE),
         ("map", CYAN), ("timer", CYAN), ("cash", GREEN), ("pay", BUTTON), ("card", BLUE), ("message", BLUE),
         ("map", ORANGE), ("timer", CYAN), ("cash", GREEN), ("message", BLUE))

# Each piece's lettering: (size, weight, the longest row).
LETTERS = {"timer": (52., 600, 770.), "map": (50., 600, 700.), "pay": (76., 500, 800.), "message": (52., 400, 860.),
           "cash": (118., 700, 640.), "card": (42., 500, 510.)}
PICTURED = {"you": "user-round", "body": "person-standing", "go": "flame"}      # where a phone would show something else
SMALLEST = .74                 # words that would have to be smaller than this share go into a message instead


@lru_cache(maxsize=256)
def face(size, weight):
    # Of the lettering every Windows has, this is the nearest to a phone's. It has no weights between plain and bold.
    font = QFont("Arial")
    font.setFamilies(["Arial", "Segoe UI", "Segoe UI Emoji"])
    font.setPixelSize(max(1, round(size)))
    font.setWeight(QFont.Weight.Bold if weight >= 600 else QFont.Weight.Normal)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 97.5)
    return font


@lru_cache(maxsize=4096)
def measure(text, size, weight):
    return QFontMetricsF(face(size, weight)).horizontalAdvance(text)


def write(p, x, y, text, size, weight):
    """Letters on a baseline; a middling weight is plain lettering put down twice, a hair apart."""
    p.setFont(face(size, weight))
    p.drawText(QPointF(x, y), text)
    if weight == 500:
        p.drawText(QPointF(x + size * .016, y), text)


def sprung(t, spring):
    """0 to 1 on a spring let go at 0: past 1, and back."""
    if t <= 0:
        return 0.
    response, damping = spring
    pull = math.tau / response
    swing = pull * math.sqrt(1 - damping * damping)
    lost = math.exp(-damping * pull * t)
    return 1 - lost * (math.cos(swing * t) + damping * pull / swing * math.sin(swing * t)) if lost > 1e-4 else 1.


@dataclass
class Word:
    """One word where it stands in its piece."""
    text: str
    moment: float                  # when it sets off
    x: float = 0.
    y: float = 0.                  # its baseline
    wide: float = 0.


@dataclass
class Piece:
    kind: str
    tint: QColor
    words: list
    line: int                      # a click seeks here; -1 for a title or a wait
    start: float                   # sets off
    end: float                     # the next one does, or its words are over
    leaves: float                  # the next one does
    number: int
    size: float = 0.               # of its lettering
    x: float = 0.
    wide: float = 0.
    high: float = 0.
    above: float = 0.              # empty room kept over and under it
    below: float = 0.
    top: float = 0.                # its place in the column
    icons: list = field(default_factory=list)      # (from when, which symbol)

    @property
    def foot(self):
        return self.top + self.high + self.below

    def icon(self, position):
        """The symbol shown now, and since when."""
        return next((entry for entry in reversed(self.icons) if entry[0] <= position), self.icons[0])

    @property
    def held(self):
        """When a ring goes out from it: with a last word that is held. None without one."""
        last = self.words[-1].moment if self.words else math.inf
        return last if self.line >= 0 and self.leaves - last >= HELD else None


# --- the song in pieces ------------------------------------------------------------------

def _joints(verse):
    """What is written between each word of a verse and the next: a space, or nothing in scripts without them."""
    place, joints = 0, []
    for i, word in enumerate(verse.words):
        found = verse.text.find(word.text, place)
        if found < 0:
            return [" "] * len(verse.words)
        if i:
            joints.append(" " if found > place else "")
        place = found + len(word.text)
    return joints + [" "]


def _groups(verse):
    """The verse's phrases; those that would be gone before they are read are joined with the next."""
    groups = []
    for first, last in verse.phrases:
        if groups:
            begun = groups[-1][0]
            brief = verse.words[first].begin - verse.words[begun].begin < BRIEF
            if brief and last - begun <= MOST:
                groups[-1] = (begun, last)
                continue
        groups.append((first, last))
    if len(groups) > 1 and verse.finish - verse.words[groups[-1][0]].begin < BRIEF * .6 \
            and groups[-1][1] - groups[-2][0] <= MOST:
        groups[-2:] = [(groups[-2][0], groups[-1][1])]
    return groups


def _letters(text):
    """What a reader calls letters: accents and joined emoji stay whole."""
    finder = QTextBoundaryFinder(QTextBoundaryFinder.BoundaryType.Grapheme, text)
    cuts = [0]
    while (cut := finder.toNextBoundary()) > 0:
        cuts.append(cut)
    data = text.encode("utf-16-le")
    return [data[a * 2:b * 2].decode("utf-16-le", "replace") for a, b in zip(cuts, cuts[1:])]


def _broken(words, joints, size, weight, room):
    """Words longer than a row, cut into rows of their own."""
    result, between = [], []
    for word, joint in zip(words, joints):
        if measure(word.text, size, weight) <= room:
            result.append(word)
            between.append(joint)
            continue
        row = ""
        for letter in _letters(word.text):
            if row and measure(row + letter, size, weight) > room:
                result.append(Word(row, word.moment))
                between.append("")
                row = ""
            row += letter
        result.append(Word(row, word.moment))
        between.append(joint)
    return result, between


def _rows(words, joints, size, weight, room):
    """Places the words from (0, 0), in as many rows as they need: how wide and how many."""
    space = measure(" ", size, weight)
    rows, x = [[]], 0.
    for i, word in enumerate(words):
        word.wide = measure(word.text, size, weight)
        gap = space if rows[-1] and joints[i - 1] else 0.
        if rows[-1] and x + gap + word.wide > room:
            rows.append([])
            x = gap = 0.
        word.x, word.y = x + gap, len(rows) - 1.
        x = word.x + word.wide
        rows[-1].append(word)
    wide = max(row[-1].x + row[-1].wide for row in rows)
    if words and "".join(word.text for word in words).strip() and _leftward(words):
        for row in rows:
            for word in row:
                word.x = wide - word.x - word.wide
    return wide, len(rows)


def _leftward(words):
    """Whether they are read from right to left."""
    for word in words:
        for letter in word.text:
            if "\u0590" <= letter <= "\u08ff" or "\ufb1d" <= letter <= "\ufefc":
                return True
            if letter.isalpha():
                return False
    return False


def _fits(kind, words, joints):
    """The size at which these words stand in one row of this piece, as a share of its own size."""
    size, weight, room = LETTERS[kind]
    whole = "".join(word.text + joint for word, joint in zip(words, joints)).rstrip()
    return min(1., room / max(1., measure(whole, size, weight)))


def _lay(piece, joints):
    """Give the piece its size and its words their places."""
    size, weight, room = LETTERS[piece.kind]
    words = piece.words
    if piece.kind == "message":
        for share in (1., .85, .7, .58, .46, .36, .28, .2, .14):
            type_ = size * share
            laid, between = _broken(words, joints, type_, weight, room)
            wide, rows = _rows(laid, between, type_, weight, room)
            pitch = type_ * 1.26
            piece.high = max(118., rows * pitch + 52)
            if piece.high <= FOOT - TOP - 60:
                break
        piece.size, piece.words = type_, laid
        piece.wide = max(150., wide + 84)
        piece.x = RIGHT - piece.wide
        first = (piece.high - rows * pitch) / 2 + pitch * .5 + type_ * .355
        for word in laid:
            word.x += (piece.wide - wide) / 2
            word.y = first + word.y * pitch
        piece.below = 0.
        return
    piece.size = size = size * _fits(piece.kind, words, joints)
    wide, _ = _rows(words, joints, size, weight, math.inf)
    left, base = {"timer": (176., 58.), "map": (39., 298.), "pay": (38., 190.), "card": (44., 232.),
                  "cash": ((CASH - wide) / 2, 262.)}[piece.kind]
    for word in words:
        word.x += left
        word.y = base
    piece.wide, piece.high = {"timer": (TIMER, 244.), "map": (MAP, 400.), "pay": (PAY, 257.), "card": (CARD, 362.),
                              "cash": (CASH, 341.)}[piece.kind]
    piece.x = RIGHT - CASH if piece.kind == "cash" else 960 - piece.wide / 2
    if piece.kind == "timer":
        piece.above, piece.below = 84., 50.


def _icons(piece):
    """Which symbols a timer or a map pin shows: one for every word that can be pictured, from when it is sung."""
    said = [(word.moment, PICTURED.get(word.text.lower().strip(".,!?;:'\"()"), symbol_kind(word.text)))
            for word in piece.words]
    drawn = [(moment, kind) for moment, kind in said if kind != "star"]
    spare = "flame" if chance(piece.number * 5 + 2) > .66 else "heart"
    if piece.kind == "map":
        spare = "map-pin"
    icons = [(piece.start, drawn[0][1] if drawn and drawn[0][0] <= piece.start + .2 else spare)]
    for moment, kind in drawn:
        if kind != icons[-1][1]:
            icons.append((moment, kind))
    return icons


def pieces(script):
    """The whole song as a column of pieces, in the order they come."""
    column = []
    title = script.title or script.artist
    first = script.verses[0].begin - AHEAD if script.verses else math.inf

    def said(texts, start, step=.16):
        return [Word(text, start + i * step) for i, text in enumerate(texts)]

    def add(kind, tint, words, joints, line, start, over=math.inf):
        piece = Piece(kind, tint, words, line, start, over, math.inf, len(column))
        if kind != "message" and _fits(kind, words, joints) < SMALLEST:
            wider = "timer" if line < 0 else "message"
            if kind != wider and (wider == "message" or _fits("timer", words, joints) >= SMALLEST):
                piece.kind, piece.tint = wider, CYAN if wider == "timer" else BLUE
            elif line < 0:
                piece.kind, piece.tint = "message", BLUE
        _lay(piece, joints)
        piece.icons = _icons(piece)
        column.append(piece)

    if title and first > .8:
        texts = title.split()
        add("pay", BUTTON, said(texts, .12), [" "] * len(texts), -1, .02)
    step = 0
    for number, verse in enumerate(script.verses):
        joints = _joints(verse)
        for a, b in _groups(verse):
            kind, tint = ORDER[step % len(ORDER)]
            step += 1
            words = [Word(word.text, word.begin - WORD_AHEAD) for word in verse.words[a:b]]
            add(kind, tint, words, joints[a:b], verse.line, verse.words[a].begin - AHEAD)
        over = verse.finish + .9
        following = script.verses[number + 1].begin - AHEAD if number + 1 < len(script.verses) else math.inf
        if title and following - over >= BREAK:
            texts = title.split()
            if math.isinf(following):
                add("pay", BUTTON, said(texts, over + .1), [" "] * len(texts), -1, over, over + 1.2)
            else:
                add("timer", CYAN, said(texts, over + .1), [" "] * len(texts), -1, over)
                column[-1].icons = [(over, "music")]
    for before, after in zip(column, column[1:]):
        # Voices that sing over each other still take turns here.
        after.start = max(after.start, before.start + .2)
    place = 0.
    for before, after in zip(column, column[1:] + [None]):
        before.top = place + before.above
        place = before.foot + GAP
        if after is not None:
            before.leaves = after.start
        # A timer is over, and a payment made, when its words are: the next piece may be a long way off.
        spoken = before.words[-1].moment + 1.6 if before.words and before.line >= 0 else math.inf
        before.end = min(before.end, before.leaves, spoken)
    return column


# --- drawn pieces ------------------------------------------------------------------------

def _symbol(kind, size, colour):
    """A phone's kind of symbol: a filled shape with its details left out, from Lucide's outlines."""
    from .lucide_data import ICONS
    from .svg_path import element_path
    from .symbol_lexicon import KINDS
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    parts = [element_path(tag, attrs) for tag, attrs in ICONS[KINDS.get(kind, "heart")]]
    around = QRectF()
    for path in parts:
        around = around.united(path.boundingRect())
    around.adjust(-1.6, -1.6, 1.6, 1.6)
    p.translate(size / 2, size / 2)
    grown = min(size / around.width(), size * .8 / around.height())
    p.scale(grown, grown)
    p.translate(-around.center())
    if kind == "user-round":
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(colour)
        p.drawEllipse(QPointF(12, 7.6), 4.9, 4.9)
        body = QPainterPath(QPointF(2.6, 21.4))
        body.cubicTo(2.6, 11.6, 21.4, 11.6, 21.4, 21.4)
        body.closeSubpath()
        p.drawPath(body)
        p.end()
        return image

    def closed(path):
        last = path.elementAt(path.elementCount() - 1)
        return path.elementCount() > 3 and math.hypot(path.elementAt(0).x - last.x, path.elementAt(0).y - last.y) < .6

    whole = max(parts, key=lambda path: path.boundingRect().width() * path.boundingRect().height())
    solid = closed(whole)
    inside = whole.boundingRect().adjusted(1.5, 1.5, -1.5, -1.5)
    pen = QPen(colour, 2.2 if solid else 3.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    for path in sorted(parts, key=lambda path: path is not whole):
        cut = solid and path is not whole and inside.contains(path.boundingRect())
        p.setBrush(colour if solid and path is whole else Qt.BrushStyle.NoBrush)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut if cut else
                             QPainter.CompositionMode.CompositionMode_SourceOver)
        p.drawPath(path)
    p.end()
    return image


TOWN = QRectF(-200, -30, 1368, 290)      # how much of the map there is, around the card that shows it


@lru_cache(maxsize=3)
def _town(scale):
    """A bay at night on a phone's map, seen at a slant: water, parks, an expressway and three towers."""
    image = QImage(max(1, round(TOWN.width() * scale)), max(1, round(TOWN.height() * scale)), QImage.Format.Format_RGB32)
    image.fill(QColor("#4c74a6"))
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(scale, scale)
    p.translate(-TOWN.topLeft())

    def shape(colour, *points):
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(colour))
        p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in points]))

    def road(colour, wide, start, *curves):
        path = QPainterPath(QPointF(*start))
        for first, second, end in curves:
            path.cubicTo(QPointF(*first), QPointF(*second), QPointF(*end))
        p.setPen(QPen(QColor(colour), wide, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

    shape("#37938f", (-200, -30), (80, -30), (52, 260), (-200, 260))
    shape("#474bb8", (66, -30), (292, -30), (276, 110), (250, 260), (40, 260))
    shape("#37938f", (292, -30), (1168, -30), (1168, 66), (720, 62), (500, 78), (268, 118))
    for k in range(18):
        x, y = 740 + chance(k) * 400, -22 + chance(k + 40) * 80
        shape("#44679f" if k % 2 else "#2f7f92", (x, y), (x + 74, y + 7), (x + 68, y + 17), (x - 6, y + 9))
    shape("#4f8fa2", (268, 118), (420, 98), (420, 146), (276, 160))
    shape("#9184a8", (282, 150), (430, 128), (610, 130), (740, 158), (842, 190), (880, 260), (246, 260))
    shape("#9b8eae", (350, 176), (560, 160), (700, 186), (740, 260), (300, 260))
    shape("#2f927d", (668, 108), (822, 126), (838, 172), (652, 154))
    shape("#6f9bd6", (262, 198), (330, 206), (322, 226), (246, 226))
    road("#6d86c4", 24, (-210, 176), ((-20, 142), (180, 102), (430, 76)), ((640, 58), (860, 82), (1180, 142)))
    road("#9db0e2", 14, (-210, 176), ((-20, 142), (180, 102), (430, 76)), ((640, 58), (860, 82), (1180, 142)))
    road("#aab8e6", 3.5, (96, 196), ((140, 166), (200, 158), (262, 172)))
    road("#aab8e6", 3, (860, 150), ((930, 136), (1010, 150), (1180, 196)))
    road("#e3e8ff", 3, (640, 122), ((646, 112), (650, 100), (654, 92)))
    road("#e3e8ff", 3, (196, 140), ((220, 134), (240, 131), (262, 129)))
    for k, x in enumerate((388, 476, 562)):
        shape("#6b7dbd", (x, -30), (x + 52, -30), (x + 62, 134), (x + 8, 130))
        shape("#8794cb", (x, -30), (x + 26, -30), (x + 38, 132), (x + 8, 130))
        for i in range(60):
            across, down = chance(i + k * 71), chance(i + k * 71 + 500)
            left, top = x + 4 + across * 42 + down * 8, -28 + down * 150
            shape("#b9c3ee" if i % 3 else "#52629f", (left, top), (left + 5, top), (left + 5, top + 4), (left, top + 4))
    p.end()
    return image


def _ring_mark(p, x, y, size, colour):
    """Halo's own mark, where a phone puts its maker's."""
    p.setPen(QPen(colour, size * .17))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QPointF(x + size * .5, y), size * .38, size * .38)


def _tick(p, x, y, size, colour, wide):
    p.setPen(QPen(colour, wide, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPolyline(QPolygonF([QPointF(x - size * .42, y + size * .06), QPointF(x - size * .12, y + size * .4),
                              QPointF(x + size * .44, y - size * .42)]))


def _bubble(wide, high):
    """A message with its tail at the lower right."""
    corner = min(59., high / 2)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, wide, high), corner, corner)
    tail = QPainterPath(QPointF(wide - 74, high - 14))
    tail.cubicTo(wide - 52, high + 2, wide - 40, high + 14, wide - 20, high + 20)
    tail.cubicTo(wide - 27, high + 4, wide - 26, high - 8, wide - 14, high - 30)
    tail.closeSubpath()
    return path.united(tail)


# --- the stage ---------------------------------------------------------------------------

class PhoneStage(Stage):
    def begin(self):
        self.column = pieces(self.script)
        self.starts = [piece.start for piece in self.column]

    def _scale(self, f):
        """Canvas pixels to one of ours. The whole window shows the picture as large as it was made; small ones fill up."""
        tall = {"page": f.h / 1080, "panel": f.h / 640, "floating": f.h / 470}[f.surface]
        return max(1e-4, min(tall, f.w * .92 / WIDE))

    def _scroll(self, position, reduced):
        """How far the column has moved, and how fast: every piece adds a spring of its own to those still swinging."""
        last = bisect_right(self.starts, position) - 1
        if last < 0:
            return 0., 0
        if reduced:
            return self.column[last].foot, last
        first = last
        while first > 0 and position - self.starts[first] < 1.4:
            first -= 1
        place = self.column[first].foot
        for i in range(first + 1, last + 1):
            place += (self.column[i].foot - self.column[i - 1].foot) * sprung(position - self.starts[i], SCROLL)
        if first == 0:
            place += (FOOT - TOP) * .7 * (sprung(position - self.starts[0], SCROLL) - 1)
        return place, last

    def shoot(self, p, f):
        if not f.floating:
            p.fillRect(QRectF(0, 0, f.w, f.h), BLACK)
        if not self.column:
            return
        scale, position = self._scale(f), f.position
        place, last = self._scroll(position, f.reduced)
        if not last and position < self.starts[0]:
            return
        speed = 0. if f.reduced or f.cut else (place - self._scroll(position - 1 / 240, False)[0]) * 240 * scale
        travel = min(abs(speed) * SHUTTER, 70 * scale)
        middle = 540 if f.surface == "page" else (TOP + FOOT) / 2 + 6
        view = QTransform().translate(f.w / 2, f.h / 2).scale(scale, scale).translate(-960, -middle)
        self.shown = []
        for i in range(last, max(-1, last - 6), -1):
            piece = self.column[i]
            if FOOT + piece.top + piece.high - place < TOP - 4:
                break
            self.shown.append(piece)

        # Only the column is ever drawn, on a sheet of its own: it is smeared as one, and it fades as one.
        area = view.mapRect(QRectF(LEFT - 70, TOP - 70, WIDE + 140, FOOT - TOP + 430)).intersected(QRectF(0, 0, f.w, f.h))
        if area.width() < 1 or area.height() < 1:
            return
        share = f.dpr * (1. if travel * f.dpr < 9 else .6)
        sheet = QImage(max(1, math.ceil(area.width() * share)), max(1, math.ceil(area.height() * share)),
                       QImage.Format.Format_ARGB32_Premultiplied)
        sheet.fill(Qt.GlobalColor.transparent)
        ink = QPainter(sheet)
        ink.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        ink.scale(share, share)
        ink.translate(-area.x(), -area.y())
        ink.setTransform(view, True)
        self.grain = scale * f.dpr
        # The map is a little soft, as it is far away; it is drawn once, before the first one is wanted.
        self.coarse = max(.05, math.ceil(self.grain * .7 * 10) / 10)
        _town(self.coarse)
        for piece in reversed(self.shown):
            self._piece(ink, f, piece, FOOT + piece.top - place, position, view)
        ink.end()
        moved = fold(sheet, 0, travel * share)[1] if travel * share >= 2 else 0.
        ink = QPainter(sheet)
        ink.scale(share, share)
        ink.translate(-area.x(), -area.y())
        ink.setTransform(view, True)
        # The window's soft upper edge.
        soft = QLinearGradient(0, TOP, 0, TOP + FADE)
        soft.setColorAt(0, QColor(0, 0, 0, 0))
        soft.setColorAt(.5, QColor(0, 0, 0, 150))
        soft.setColorAt(1, QColor(0, 0, 0, 255))
        ink.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        ink.fillRect(QRectF(-4000, TOP - 4000, 12000, 4000 + FADE), soft)
        ink.end()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.drawImage(QRectF(area.x(), area.y() - moved / share, sheet.width() / share, sheet.height() / share), sheet)

    # --- one piece ---

    def _piece(self, p, f, piece, y, now, view):
        since, still = now - piece.start, f.reduced
        grown, x, seen = 1., piece.x, 1.
        if not still:
            seen = smooth(since / .11)
            grown = .6 + .4 * sprung(since, GROW)
            pushed = now - piece.leaves
            if 0 < pushed < .2:
                grown += .035 * math.sin(math.pi * pushed / .2)       # it gives a little as the next one meets it
            if piece.kind == "cash":
                x += 210 * (1 - sprung(since, (.36, .95)))
        across = piece.wide - 59 if piece.kind == "message" else piece.wide / 2
        turned = (QTransform().translate(x + across, y + piece.high / 2).scale(grown, grown)
                  .translate(-across, -piece.high / 2))
        p.save()
        p.setTransform(turned, True)
        p.setOpacity(seen)
        getattr(self, "_" + piece.kind)(p, f, piece, now)
        self._words(p, piece, now, still, seen)
        p.restore()
        box = QRectF(x, max(TOP, y), piece.wide, y + piece.high - max(TOP, y))
        if box.height() > 0:
            self.hit(box, piece.line, view)

    def _words(self, p, piece, now, still, seen):
        weight = LETTERS[piece.kind][1]
        ink = SLATE if piece.kind == "card" else WHITE
        for word in piece.words:
            since = now - word.moment
            if since < 0:
                continue
            if still or since > .9:
                p.setOpacity(seen)
                p.setPen(ink)
                write(p, word.x, word.y, word.text, piece.size, weight)
                continue
            risen = sprung(since, WORD)
            low = piece.size * RISE * (1 - risen)
            grown = .62 + .38 * sprung(since, WORD_GROW)
            p.save()
            p.translate(word.x, word.y + low)
            p.translate(0, -piece.size * .3)
            p.scale(grown, grown)
            p.translate(0, piece.size * .3)
            p.setPen(ink)
            here = smooth(since / .085)
            # Out of focus while it rushes up: a few faint copies of itself along the way.
            rush = (sprung(since + .008, WORD) - risen) * piece.size * RISE
            if rush > piece.size * .02:
                p.setOpacity(seen * here * .42)
                for k in (-1.5, -.5, .5, 1.5):
                    write(p, 0, k * rush, word.text, piece.size, weight)
            else:
                p.setOpacity(seen * here)
                write(p, 0, 0, word.text, piece.size, weight)
            p.restore()
        p.setOpacity(seen)

    def _symbol(self, p, kind, x, y, size, colour):
        pixels = max(4, math.ceil(size * self.grain * 1.15 / 8) * 8)
        image = self.store.get(("symbol", kind, pixels, colour.name(QColor.NameFormat.HexArgb)), lambda: _symbol(kind, pixels, colour))
        p.drawImage(QRectF(x - size / 2, y - size / 2, size, size), image)

    def _changing(self, p, piece, now, still, x, y, size, colour):
        """The piece's symbol; when a word brings another, the old one shrinks away and the new one pops up."""
        moment, kind = piece.icon(now)
        since = now - moment - (.03 if moment == piece.start else 0.)
        if still:
            self._symbol(p, kind, x, y, size, colour)
            return
        place = piece.icons.index((moment, kind))
        if place and since < .07:
            self._symbol(p, piece.icons[place - 1][1], x, y, size * max(.02, 1 - since / .07), colour)
        elif (grown := sprung(since - (.05 if place else 0.), POP)) > .02:
            self._symbol(p, kind, x, y, size * grown, colour)

    def _panel(self, p, rect, corner, colour, edge=.3):
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(colour)
        p.drawRoundedRect(rect, corner, corner)
        light = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        light.setColorAt(0, alpha(WHITE, edge))
        light.setColorAt(.35, alpha(WHITE, edge * .36))
        light.setColorAt(1, alpha(WHITE, edge * .5))
        p.setPen(QPen(light, 2.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect.adjusted(1, 1, -1, -1), corner - 1, corner - 1)

    def _pulse(self, p, piece, now, still, colour, corner):
        """A ring that leaves the piece once, with a word that is held."""
        since = now - piece.held + .02 if piece.held is not None and not still else -1.
        if not 0 < since < .42:
            return
        out = 34 * (1 - (1 - since / .42) ** 2.4)
        p.setPen(QPen(alpha(colour, 1 - smooth((since - .08) / .3)), 5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(-out, -out, piece.wide + 2 * out, piece.high + 2 * out), corner + out, corner + out)

    def _timer(self, p, f, piece, now):
        still = f.reduced
        if f.floating:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(DARK)
            p.drawRoundedRect(QRectF(-26, -34, TIMER + 52, 304), 78, 78)
        self._changing(p, piece, now, still, 85, 38, 108, piece.tint)
        pill = QRectF(0, 120, TIMER, 124)
        run = piece.end - piece.start
        filled = min(1., max(0., (now - piece.start) / run)) if math.isfinite(run) and run > 0 else 0.
        shape = QPainterPath()
        shape.addRoundedRect(pill, 62, 62)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(mix(BLACK, piece.tint, .24))
        p.drawPath(shape)
        if filled > 0:
            # Cut from the pill itself, so that its round end stays smooth.
            body = QLinearGradient(0, 0, TIMER, 0)
            colour, clear = mix(BLACK, piece.tint, .58), mix(BLACK, piece.tint, .24)
            edge = min(.999, filled)
            body.setColorAt(0, colour)
            body.setColorAt(max(0., edge - .012), colour)
            body.setColorAt(edge, colour if filled >= 1 else clear)
            body.setColorAt(1, colour if filled >= 1 else clear)
            p.setBrush(body)
            p.drawPath(shape)
        done = now - piece.end
        seen = p.opacity()
        p.setFont(face(43, 600))
        if done < 0:
            whole = max(0, int(piece.start + AHEAD))
            text = f"{whole // 60}:{whole % 60:02d}"
            wide = 58 + measure(text, 43, 600)
            x = (TIMER - wide) / 2
            p.setPen(QPen(alpha(WHITE, .92), 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            for k, tall in enumerate((9, 21, 34, 24, 38, 18, 8)):
                p.drawLine(QPointF(x + k * 7, 182 - tall / 2), QPointF(x + k * 7, 182 + tall / 2))
            p.drawText(QPointF(x + 58, 197), text)
        else:
            come = 1. if still else smooth(done / .1)
            p.save()
            p.translate(TIMER / 2, 182)
            size = .75 + .25 * (1. if still else sprung(done, POP))
            p.scale(size, size)
            p.setOpacity(seen * come)
            wide = 50 + measure("Done", 43, 600)
            _tick(p, -wide / 2 + 15, 0, 32, WHITE, 5)
            p.setPen(WHITE)
            p.drawText(QPointF(-wide / 2 + 50, 15), "Done")
            p.restore()

    def _map(self, p, f, piece, now):
        since, still = now - piece.start, f.reduced
        self._panel(p, QRectF(0, 0, MAP, 400), 54, PANEL)
        # The map comes in close and settles back.
        rest = 1. if still else 1 - (1 - min(1., since / .55)) ** 3
        near = 1.24 - .24 * rest
        aside = (chance(piece.number * 3 + 1) - .5) * 90 - 80 * (1 - rest)
        pin = QPointF(512 + (chance(piece.number * 3 + 1) - .5) * 90, 153)
        window = QPainterPath()
        window.moveTo(2, 224)
        window.lineTo(2, 54)
        window.arcTo(QRectF(2, 2, 104, 104), 180, -90)
        window.lineTo(MAP - 54, 2)
        window.arcTo(QRectF(MAP - 106, 2, 104, 104), 90, -90)
        window.lineTo(MAP - 2, 224)
        window.closeSubpath()
        p.save()
        p.setClipPath(window)
        p.translate(MAP / 2 + aside, 112)
        p.scale(near, near)
        p.translate(-MAP / 2, -112)
        p.drawImage(TOWN, _town(self.coarse))
        p.restore()
        seen = p.opacity()
        ring = since - .2
        if not still and 0 < ring < .75:
            out = 1 - (1 - min(1., ring / .5)) ** 2.2
            p.setPen(QPen(alpha(WHITE, .9 * (1 - smooth((ring - .22) / .5))), 4.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(pin, 20 + 66 * out, 10 + 32 * out)
        up = 1. if still else sprung(since - .28, POP)
        if up > .03:
            p.save()
            p.translate(pin)
            p.scale(up, up)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(piece.tint)
            drop = QPainterPath(QPointF(0, 0))
            drop.cubicTo(-6, -14, -16, -20, -28, -34)
            drop.lineTo(28, -34)
            drop.cubicTo(16, -20, 6, -14, 0, 0)
            p.drawPath(drop)
            p.drawEllipse(QPointF(0, -63), 43, 43)
            if piece.icon(now)[1] == "map-pin":
                p.setBrush(WHITE)
                p.drawEllipse(QPointF(0, -63), 15, 15)
            else:
                self._changing(p, piece, now, still, 0, -63, 62, WHITE)
            p.restore()
        _ring_mark(p, 30, 195, 24, alpha(WHITE, .85))
        p.setPen(alpha(WHITE, .85))
        p.setFont(face(25, 600))
        p.drawText(QPointF(58, 204), "Maps")
        self._maker(p, MAP - 39, 321, "Pay", 48)
        place = self.script.artist or self.script.title
        if piece.line >= 0 and place:
            p.setOpacity(seen * (1. if still else smooth((since - .28) / .4)))
            arrow = QPolygonF([QPointF(39, 344), QPointF(70, 328), QPointF(55, 360), QPointF(53, 347)])
            p.setPen(QPen(SOFT, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.setBrush(SOFT)
            p.drawPolygon(arrow)
            p.setPen(SOFT)
            write(p, 88, 356, _short(place, 35, 500, 620), 35, 500)
            p.setOpacity(seen)

    def _maker(self, p, right, base, text, size):
        wide = measure(text, size, 600) + size * .92
        _ring_mark(p, right - wide, base - size * .35, size * .84, WHITE)
        p.setPen(WHITE)
        p.setFont(face(size, 600))
        p.drawText(QPointF(right - wide + size * .92, base), text)

    def _pay(self, p, f, piece, now):
        still = f.reduced
        self._pulse(p, piece, now, still, BUTTON, 60)
        self._panel(p, QRectF(0, 0, PAY, 257), 60, PANEL, .62)
        p.setPen(SOFT)
        whom = self.script.artist if piece.line >= 0 or self.script.title else ""
        write(p, 38, 97, _short(f"Pay {whom}".strip(), 43, 500, 800), 43, 500)
        paid = piece.end - (.3 if piece.end - piece.start > 1.1 else 0.)
        since = now - paid
        centre, seen = QPointF(PAY - 106, 107), p.opacity()
        if since < .05 and not (still and since >= 0):
            p.save()
            p.translate(centre)
            size = 1. if since < 0 or still else 1 - since / .05
            p.scale(max(.02, size), max(.02, size))
            pen = QPen(BUTTON, 6.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(0, 0), 43, 43)
            p.drawLine(QPointF(-19, 0), QPointF(9, 0))
            p.drawPolyline(QPolygonF([QPointF(-2, -12), QPointF(10, 0), QPointF(-2, 12)]))
            p.drawLine(QPointF(19, -13), QPointF(19, 13))
            p.restore()
            return
        p.save()
        p.translate(centre)
        size = 1. if still else max(.02, sprung(since - .02, POP))
        p.scale(size, size)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(BUTTON)
        p.drawEllipse(QPointF(0, 0), 46, 46)
        _tick(p, 0, 0, 40, WHITE, 6)
        p.restore()
        p.setOpacity(seen * (1. if still else smooth((since - .07) / .12)))
        p.setPen(WHITE)
        p.setFont(face(37, 600))
        p.drawText(QPointF(centre.x() - measure("Done", 37, 600) / 2, 206), "Done")
        p.setOpacity(seen)

    def _message(self, p, f, piece, now):
        self._pulse(p, piece, now, f.reduced, SOFT, min(59., piece.high / 2))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(BLUE)
        p.drawPath(_bubble(piece.wide, piece.high))

    def _cash(self, p, f, piece, now):
        still = f.reduced
        self._panel(p, QRectF(0, 0, CASH, 341), 52, DARK, .42)
        wide = measure("Cash", 47, 700) + 47 * .92
        self._maker(p, 41 + wide, 95, "Cash", 47)
        paid, spot = now - piece.end, QPointF(CASH - 66, 78)
        if paid < 0:
            self._changing(p, piece, now, still, spot.x(), spot.y(), 60, WHITE)
            return
        p.save()
        p.translate(spot)
        size = 1. if still else max(.02, sprung(paid, POP))
        p.scale(size, size)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(GREEN)
        p.drawEllipse(QPointF(0, 0), 32, 32)
        _tick(p, 0, 0, 27, DARK, 5)
        p.restore()

    def _card(self, p, f, piece, now):
        """A white card that takes on colour, the way one does the more it is used."""
        since = now - piece.start
        bloom = 1. if f.reduced else smooth((since - .12) / .75)
        step = round(bloom * 24)
        pixels = max(16, math.ceil(CARD * self.grain * .5 / 16) * 16)
        cloth = self.store.get(("card", step, pixels), lambda: _clouds(step / 24, pixels))
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(0, 0, CARD, 362), 17, 17)
        # Painted as a brush, so that its corners stay smooth.
        p.save()
        body = QBrush(cloth)
        body.setTransform(QTransform.fromScale(CARD / cloth.width(), 362 / cloth.height()))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(body)
        p.drawPath(shape)
        p.restore()
        _ring_mark(p, 42, 58, 42, alpha(WHITE, .8))
        self._symbol(p, piece.icons[-1][1], CARD - 66, 300, 54, alpha(WHITE, .5))


def _short(text, size, weight, room):
    return QFontMetricsF(face(size, weight)).elidedText(text, Qt.TextElideMode.ElideRight, room)


def _clouds(bloom, wide):
    """The card's colours, from white to violet above, blue below on the left and pink on the right."""
    high = max(1, round(wide * 362 / CARD))
    image = QImage(wide, high, QImage.Format.Format_RGB32)
    image.fill(QColor("#e4edfb"))
    p = QPainter(image)
    for x, y, reach, colour, share in ((.44, .22, .5, "#b79cf0", min(1., bloom * 1.9)),
                                       (.14, .95, .62, "#7fc0f2", max(0., bloom * 1.6 - .6)),
                                       (.99, .7, .52, "#f06fae", min(1., bloom * 1.25))):
        glow = QRadialGradient(QPointF(x * wide, y * high), reach * wide)
        for at in (0., .2, .4, .6, .8, 1.):
            glow.setColorAt(at, alpha(QColor(colour), share * .95 * (1 - smooth(at))))
        p.fillRect(image.rect(), glow)
    p.end()
    return image
