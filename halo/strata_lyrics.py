"""Strata: a canyon cut through sheet after sheet of coloured card, and a camera flying down it.

Every sheet stands at its own depth and has its own opening, so the near ones slide over the far ones as the camera
moves. The words stand in the canyon as solid letters, each a stack of sheets itself: a word lies flat and unlit until
it is sung, then rises towards the lens. A new line is a flight further down, past the letters just sung.

Everything is worked out for the song's own place, so a seek always lands on the right picture. The canyon is painted
small and enlarged; letters and the nearest cut edges are drawn over it crisp.
"""
from dataclasses import dataclass, field
from functools import lru_cache
import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPolygonF, QRadialGradient, QTransform

from .film import INK, LEAD, Stage, chance, luminance, rich, smooth, sway
from .lettering import block, cut, spaces
from .room_light import mix


FACE = "Segoe UI Black"
U = 1000.                      # the window's height at the distance the words are looked at from
APART = 400.                   # from one sheet of card to the next
SHEETS = 8                     # how many are seen, down to the dark
NEAR, REST_AT = 1120., 980.    # how far off the words are when they are reached, and how far when they are left
CARD = 46.                     # how thick a sheet of card is
RISE = 150.                    # how far a word stands out once it is sung
LAYERS = 5                     # sheets in a letter
LETTERS, SECONDS = 26, .8     # a group of words: about this long, and in view for at least this long
PAINTED = 600                  # the canyon is painted this many pixels wide, and enlarged
CRISP = 1                      # of a letter's sheets, how many are drawn over it at full size
CLOSE, FAR = 760., 1400.       # what is in focus
WAITING = .32                  # how bright a word is before it is sung: about halfway, to the eye, from card to sung
# Card by its distance: how much of the song's other colour is in it, and how bright it may be.
DEPTHS = ((0., 0., .006), (.9, 0., .02), (1.5, 0., .075), (2.1, .3, .11), (2.9, .75, .13), (3.6, 1., .10),
          (4.6, 1., .03))


@dataclass
class Plate:
    """The words that stand together at one depth."""
    z: float
    placed: list                   # of lettering.Placed, in thousandths of the window's height
    begins: list                   # when each word is sung
    line: int                      # its place in the song's lines, -1 for the title
    begin: float
    leave: float = math.inf        # when the camera sets off for the next one
    turn: float = 0.               # degrees the camera stands round it
    tip: float = 0.
    kept: dict = field(default_factory=dict)

    def outline(self, words):
        """These of its words as one outline."""
        path = self.kept.get(words)
        if path is None:
            path = QPainterPath()
            path.setFillRule(Qt.FillRule.WindingFill)
            for i in words:
                path.addPath(self.placed[i].path)
            if len(self.kept) > 24:
                self.kept.clear()
            self.kept[words] = path
        return path


@dataclass
class View:
    """Where the camera is, and which way it looks."""
    x: float
    y: float
    z: float
    axes: np.ndarray               # the world's three directions as the camera sees them, as columns
    lens: float                    # pixels one unit covers at a distance of one
    w: float
    h: float

    def plane(self, z, scale=1.):
        """From the sheet at this depth to the screen."""
        a, k = self.axes, self.lens * scale
        away = -a[:, 0] * self.x - a[:, 1] * self.y + a[:, 2] * (z - self.z)
        ox, oy = self.w * scale / 2, self.h * scale / 2
        return QTransform(*(v for column in (a[:, 0], a[:, 1], away)
                            for v in (k * column[0] + ox * column[2], k * column[1] + oy * column[2], column[2])))


def bend(z):
    """Where the middle of the canyon is at this depth: it winds."""
    t = z / U
    return (250 * math.sin(t * .83) + 90 * math.sin(t * 1.9 + 1.), 105 * math.sin(t * 1.07 + 2.) + 40 * math.sin(t * 2.3))


@lru_cache(maxsize=64)
def opening(number, half_width, half_height):
    """The hole in one sheet, round its middle, as points. Neighbours are alike, as the layers of a rock are."""
    round_ = np.linspace(0, math.tau, 120, endpoint=False)
    reach = np.ones_like(round_)
    for wave, size, drift in ((2, .05, .31), (3, .085, .47), (4, .05, .71), (5, .05, .93), (7, .032, 1.3), (11, .012, 1.7)):
        reach += size * np.sin(wave * round_ + number * drift + wave * 1.7 + 1.1 * chance(number * 3 + wave))
    # A little squarer than an ellipse, so that wide words have room.
    c, s = np.cos(round_), np.sin(round_)
    square = (np.abs(c) ** 2.6 + np.abs(s) ** 2.6) ** (-1 / 2.6)
    return QPolygonF([QPointF(x, y) for x, y in zip((half_width * reach * square * c).tolist(),
                                                    (half_height * reach * square * s).tolist())])


def rise(age):
    """How far a word has come up, from 0 to 1 and a little beyond: it is up as it is sung."""
    if age <= -.10:
        return 0.
    if age < 0:
        return .75 * smooth((age + .10) / .10)
    return 1 - .25 * math.exp(-age * 9) * math.cos(age * 15) + .16 * math.exp(-age * 5) * math.sin(min(math.pi, age * 15))


def travel(t, start, end, first, last):
    """0 to 1 between two moments, setting off and arriving at the speeds the flight has before and after."""
    span = max(1e-6, end - start)
    u = min(1., max(0., (t - start) / span))
    a, b = first * span, last * span
    return ((a + b - 2) * u + (3 - 2 * a - b)) * u * u + a * u


class StrataStage(Stage):
    def begin(self):
        self.plates = self._planned = self._dyed = None
        self._finish = 0.

    # --- the way down ---------------------------------------------------------------------

    def _plan(self, f):
        """Every group of words, where it stands and when the camera is there."""
        aspect = f.w / max(1., f.h)
        self.narrow = min(1., aspect / 1.6)           # how much of its winding a window this shape has room for
        self.calm = min(1., 1.5 / aspect) if f.floating else 1.
        self.half = (max(330., aspect * 1000 * .56), 590.)
        wide = aspect * 1000 * (.74 if f.floating else .64 if aspect > 1 else .56)
        tall = 700. if f.floating else 510.
        self.plates, z = [], 0.
        script = self.script
        first = script.verses[0].turn if script.verses else math.inf
        if first > 1. and (script.title or script.artist):
            rows = [text for text in (script.title, script.artist) if text]
            placed, _ = block(rows[0].upper().split() or [rows[0]], [True] * 99, FACE, wide * .9,
                              tall * (.62 if rows[1:] else 1), 270)
            if rows[1:]:
                below, _ = block(rows[1].upper().split() or [rows[1]], [True] * 99, FACE, wide * .75, tall * .24, 92)
                foot = max(word.box.bottom() for word in placed) + 40 - min(word.box.top() for word in below)
                for word in below:
                    word.path.translate(0, foot - 60)
                    word.box.translate(0, foot - 60)
                for word in placed:
                    word.path.translate(0, -60)
                    word.box.translate(0, -60)
                placed += below
            self.plates.append(Plate(z, placed, [-1.] * len(placed), -1, -1., first, 9., -4.))
        for verse in script.verses:
            apart = spaces(verse.text, [word.text for word in verse.words])
            for number, (a, b) in enumerate(cut(verse, LETTERS, SECONDS)):
                words = verse.words[a:b]
                begin = words[0].begin
                before = self.plates[-1] if self.plates else None
                if before is not None:
                    done = before.begins[-1] + .1
                    leave = min(begin, max(done, begin - LEAD * .8))
                    rest = max(0., begin - self._finish - 2.5) if number == 0 else 0.
                    if rest:                      # through a break it flies on, slowly
                        leave = min(leave, max(done, self._finish + .5))
                    before.leave = leave
                    z = before.z + APART * (2 if number else 3 + round(min(24., rest * .9)))
                placed, _ = block([word.text.upper() for word in words], apart[a:b], FACE, wide, tall, 300, space=.36)
                k = len(self.plates)
                side = 1 if k % 2 else -1
                self.plates.append(Plate(z, placed, [word.begin for word in words], verse.line, begin, math.inf,
                                         side * (9 + 7 * chance(k * 5 + 1)), (chance(k * 7 + 2) - .5) * 13))
                self._finish = max(words[-1].begin + .3, verse.finish if b == len(verse.words) else words[-1].finish)
        if self.plates:
            self.plates[-1].leave = self._finish + 1.
        self._leaves = [plate.leave for plate in self.plates]

    def _middle(self, z):
        x, y = bend(z)
        return x * self.narrow, y

    def _path(self, t, reduced):
        """(depth looked at, distance to it, place among the plates) at this moment."""
        plates = self.plates
        k = 0
        while k < len(plates) - 1 and t >= plates[k].leave:
            k += 1
        here = plates[k]
        arrive = here.begin + .12
        stay = lambda plate: max(1.2, min(9., plate.leave - plate.begin))
        creep = lambda plate: (NEAR - REST_AT) / stay(plate)
        if reduced:
            return here.z - 1040., float(k)
        def held(plate, at):
            return plate.z - NEAR + creep(plate) * min(max(0., at - plate.begin - .12), stay(plate))
        if k and t < arrive:
            before = plates[k - 1]
            start, goal = held(before, before.leave), here.z - NEAR
            way = goal - start
            u = travel(t, before.leave, arrive, creep(before) / way, creep(here) / way)
            return start + way * u, k - 1 + smooth((t - before.leave) / max(1e-6, arrive - before.leave))
        z = held(here, t)
        if k == len(plates) - 1 and t > here.leave:         # after the last words it flies on into the canyon
            u = t - here.leave
            z += 260 * (u - 1.5 * (1 - math.exp(-u / 1.5)))
        return z, float(k)

    def _look(self, f):
        """The camera at this moment."""
        z, k = self._path(f.position, f.reduced)
        a, b = self.plates[int(k)], self.plates[min(len(self.plates) - 1, int(k) + 1)]
        part = k - int(k)
        calm = 0. if f.reduced else 1.
        reach = self.calm
        # It keeps coming round while the words are sung, so what is near and what is far never stop sliding.
        round_ = 1.2 * min(4., f.position - a.begin) * (1 - part) * (-1 if a.turn > 0 else 1)
        yaw = (a.turn + (b.turn - a.turn) * part) * reach + calm * f.reach * (4.5 * sway(f.seconds) + round_)
        pitch = (a.tip + (b.tip - a.tip) * part) * reach + calm * f.reach * 2.6 * sway(f.seconds * .83 + 40)
        bank = 5 * math.sin(math.pi * part) * (1 if b.turn > a.turn else -1)
        roll = calm * f.reach * (2.2 * sway(f.seconds * .71 + 11) + bank)
        cy, sy, cp, sp = (g(math.radians(v)) for v in (yaw, pitch) for g in (math.cos, math.sin))
        cr, sr = math.cos(math.radians(roll)), math.sin(math.radians(roll))
        axes = (np.array(((cr, -sr, 0), (sr, cr, 0), (0, 0, 1.))) @ np.array(((1, 0, 0), (0, cp, -sp), (0, sp, cp)))
                @ np.array(((cy, 0, sy), (0, 1, 0), (-sy, 0, cy))))
        distance = 1040.
        x, y = self._middle(z + distance)
        ahead = axes[2]                              # the way it looks, in the world
        lens = f.h
        eye = np.array((x, y, z + distance)) - ahead * distance
        return View(eye[0], eye[1] + (40 if not f.floating else 0), eye[2], axes, lens, f.w, f.h), z

    # --- painting -------------------------------------------------------------------------

    def _shades(self, f):
        """Card by distance: dark at the lens, the song's colour behind the words, its other colour in the deep."""
        key = f.main.rgb(), f.other.rgb()
        if key != self._dyed:
            self._dyed = key
            deep = f.other
            if deep.hsvSaturationF() < .4:               # a song of one colour goes on into the next shade of it
                hue = max(0., f.main.hsvHueF())
                deep = QColor.fromHsvF((hue + (-.07 if .08 < hue < .5 else .07)) % 1., max(.6, f.main.hsvSaturationF()), 1.)
            self._edges = rich(deep, .19), rich(f.main, .19)          # where the card is cut, and the sides of letters
            self._waiting = _tint(mix(f.main, f.other, .5), WAITING)
            blend = lambda part: mix(f.main, deep, part)
            self._stops = [(at, rich(blend(part), light)) for at, part, light in DEPTHS]
        def shade(distance):
            for (a, first), (b, second) in zip(self._stops, self._stops[1:]):
                if distance < b:
                    return mix(first, second, (distance - a) / (b - a))
            return self._stops[-1][1]
        return shade

    def _canyon(self, p, f, view, shade, share, w, h):
        """Every sheet from the deepest to the nearest, with what it throws on the ones behind it."""
        first = math.floor((view.z + 200) / APART - .5) + 1
        screen = QRectF(-4, -4, w + 8, h + 8)
        edge = [QPointF(w * i / 4, h * j / 4) for i in range(5) for j in range(5) if i in (0, 4) or j in (0, 4)]
        p.fillRect(screen, shade(9.))
        for number in range(first + SHEETS - 1, first - 1, -1):
            depth = (number + .5) * APART
            distance = (depth - view.z) / U
            if distance < .12:
                continue
            hole, (x, y) = opening(number, *self.half), self._middle(depth)
            plane = view.plane(depth, share)
            here = QTransform.fromTranslate(x, y)
            front = (here * plane).map(hole)
            if distance < 1.2 and all(front.containsPoint(corner, Qt.FillRule.OddEvenFill) for corner in edge):
                continue                                                 # all of the picture is seen through this one
            # Its shadow on what is behind it, the softer the nearer it is.
            shadows = ((.85, 56), (.95, 74)) if distance < 1.9 else ((.92, 90),) if distance < 3 else ()
            for size, dark in shadows:
                thrown = QTransform(size, 0, 0, size, x + 20, y + 34) * plane
                _sheet(p, screen, thrown.map(hole), QColor(0, 0, 0, dark))
            colour = shade(distance)
            _sheet(p, screen, (here * view.plane(depth + CARD, share)).map(hole),
                   mix(colour, self._edges[number % 2], .55 + .15 * f.energy))
            _sheet(p, screen, front, colour)

    def _lens(self, w, h):
        """What a lens takes from the corners; the halo lies on the outermost part of the window."""
        def make():
            image = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(Qt.GlobalColor.transparent)
            shade = QRadialGradient(QPointF(.5, .5), .72)
            for at, dark in ((0, 0.), (.5, 0.), (.78, .26), (1, .66)):
                shade.setColorAt(at, QColor(0, 0, 0, round(255 * dark)))
            p = QPainter(image)
            p.scale(w, h)
            p.fillRect(QRectF(0, 0, 1, 1), shade)
            p.end()
            return image
        return self.store.get(("lens", w, h), make)

    def shoot(self, p, f):
        if self.plates is None or self._planned != (f.w, f.h, f.surface):
            self._planned = f.w, f.h, f.surface
            self._plan(f)
        if not self.plates:
            if not f.floating:
                p.fillRect(QRectF(0, 0, f.w, f.h), QColor("#050508"))
            return
        view, z = self._look(f)
        shade = self._shades(f)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        base = p.transform()
        shown = [(plate, plate.z - z) for plate in reversed(self.plates) if 400 < plate.z - z < 1720]
        if f.floating:
            for plate, distance in shown:
                self._words(p, base, f, view, plate, distance, 1., 0, LAYERS)
            return
        share = min(f.dpr, math.sqrt(PAINTED * PAINTED * .5625 / max(1., f.w * f.h)))
        w, h = max(1, round(f.w * share)), max(1, round(f.h * share))
        image = QImage(w, h, QImage.Format.Format_RGB32)
        ink = QPainter(image)
        ink.setRenderHint(QPainter.RenderHint.Antialiasing)
        ink.setPen(Qt.PenStyle.NoPen)
        self._canyon(ink, f, view, shade, share, w, h)
        # Letters far off or about to pass the lens are out of focus, and so is all that is behind other letters. Of
        # those in focus only the front is crisp.
        focus = shown[-1][0] if shown and CLOSE < shown[-1][1] < FAR else None
        for plate, distance in shown:
            sharp = plate is focus
            self._words(ink, QTransform(), f, view, plate, distance, share, 0, LAYERS - CRISP if sharp else LAYERS)
        ink.drawImage(0, 0, self._lens(w, h))
        ink.end()
        p.drawImage(QRectF(0, 0, f.w, f.h), image)
        for plate, distance in shown:
            if plate is focus:
                self._words(p, base, f, view, plate, distance, 1., LAYERS - CRISP, LAYERS)

    def _words(self, p, base, f, view, plate, distance, share, lowest, highest):
        """The letters of one group, from one of their sheets to another."""
        shown = smooth((distance - 400) / 240) * (1 - smooth((distance - 1300) / 420))
        if shown < .01:
            return
        x, y = self._middle(plate.z)
        def stands(at):
            """The words' own plane, brought this far towards the lens."""
            return QTransform.fromTranslate(x, y) * view.plane(plate.z - at, share) * base
        groups = {}
        for i, begin in enumerate(plate.begins):
            up = 1. if plate.line < 0 else float(f.position >= begin) if f.reduced else rise(f.position - begin)
            groups.setdefault(round(up, 3), []).append(i)
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setOpacity(shown)
        tall = RISE * (1 + .12 * f.energy) * (1. if not f.floating else .55)
        dark, face = QColor("#000000"), mix(INK, f.main, .06)
        bands = [mix(mix(self._edges[k % 2], dark, .72), self._edges[(k + 1) % 2], .8 * k / LAYERS)
                 for k in range(LAYERS)]
        unlit = self._waiting
        for up, words in sorted(groups.items()):
            path = plate.outline(tuple(words))
            if lowest == 0 and not f.floating:
                p.setTransform(QTransform.fromTranslate(18, 30) * stands(-110))      # what they throw on the canyon
                p.fillPath(path, QColor(0, 0, 0, round(100 * max(.8, min(1., .35 + up)))))
            lit = smooth(up / .7)
            if lowest and up < .02:
                continue
            for k in range(lowest, LAYERS if up < .02 else highest):      # a word waiting for its turn is not in focus
                part = k / (LAYERS - 1)
                if 0 < k < LAYERS - 1 and (up < .02 or distance > FAR or (distance < CLOSE and k % 2)):
                    continue
                tone = mix(unlit, face, lit) if k == LAYERS - 1 else mix(mix(unlit, dark, .6), bands[k], lit)
                p.setTransform(stands((16 + tall * up) * part))
                p.fillPath(path, tone)
        p.restore()
        if highest == LAYERS and plate.line >= 0:
            flat = QTransform.fromTranslate(x, y) * view.plane(plate.z - RISE * .5)
            for word in plate.placed:
                self.hit(word.box, plate.line, flat)


def _tint(colour, level):
    """The colour at this brightness: turned down if it is brighter, paler if it is darker, as a strong blue is."""
    colour = rich(colour, level)
    shades = (mix(colour, INK, part / 40) for part in range(41))
    return next(shade for shade in shades if luminance(shade) >= level * .95)


def _sheet(p, screen, hole, colour):
    path = QPainterPath()
    path.addRect(screen)
    path.addPolygon(hole)
    p.fillPath(path, colour)
