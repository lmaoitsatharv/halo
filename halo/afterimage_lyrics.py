"""Afterimage: words so bright that they stay in your eyes.

A few words at a time are thrown at you white-hot, in a burst of exposures. When the next ones land your gaze jumps, and
what you have just seen is left behind: first the letters still glowing, then their negative, dark in a glow of the
song's other colour, sliding further off with every jump. Between two lines you blink, and only the ghosts are there.

The eye's side of it (the glow, the ghosts, the bloom) is painted very small and enlarged, since it is all soft; the
words and their exposures are drawn over it crisp. Whole-screen light never flashes, and words never change more than
two or three times a second.
"""
from dataclasses import dataclass, field
import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QRadialGradient, QTransform

from .film import INK, Stage, chance, rich, smooth, soften, sway
from .lettering import block, cut, spaces
from .room_light import mix


FACE = "Impact"
U = 1000.                      # the window's height
LETTERS, SECONDS = 13, .42     # a burst: about this many letters, and on view for at least this long
PAINTED = 480                  # the soft picture is this many pixels wide
JUMP = 150.                    # how far the gaze jumps for a burst
EXPOSURES = 6                  # how often a landing word is caught on its way
CRISP = 1                      # of those, how many are drawn sharp: the last
THROW = 330.                   # how far away the first of those is
GHOSTS = 4                     # how many bursts are still seen
FADE = 3.4                     # seconds until one is gone
BLINK = .34                    # seconds
LAND = .07                     # a word sets out this long before it is sung
WHITE = mix(QColor("#ffffff"), INK, .5)


@dataclass
class Burst:
    """The words that are thrown together."""
    placed: list                   # of lettering.Placed, in thousandths of the window's height
    begins: list                   # when each is sung
    line: int                      # its place in the song's lines, -1 for the title
    leave: float                   # when it turns into a ghost
    way: tuple                     # which way the gaze jumps as it lands
    lean: float                    # degrees
    number: int
    path: QPainterPath = field(default_factory=QPainterPath)

    @property
    def begin(self):
        return self.begins[0]


class AfterimageStage(Stage):
    def begin(self):
        self.bursts = self._planned = None
        self.blinks = []

    def _burst(self, texts, apart, begins, line, leave, shot, tall=1.):
        """One burst, set as large as it goes and a little off the middle."""
        k = len(self.bursts)
        wide, high = self.room
        high *= tall * (.78 + .22 * chance(k * 3 + 1))
        placed, _ = block([text.upper() for text in texts], apart, FACE, wide, high, 560, leading=1.02, space=.24)
        box = placed[0].box
        for word in placed:
            box = box.united(word.box)
        dx = (chance(k * 7 + 3) - .5) * max(0., wide - box.width()) * .7
        dy = (chance(k * 11 + 5) - .5) * max(0., self.room[1] - box.height()) * .5 - (0. if self._floating else 45.)
        angle = math.tau * chance(shot * 5 + 2) + (chance(k * 13) - .5) * .7      # one way for a line, more or less
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.WindingFill)
        for word in placed:
            word.path.translate(dx, dy)
            word.box.translate(dx, dy)
            path.addPath(word.path)
        self.bursts.append(Burst(placed, begins, line, leave, (math.cos(angle), math.sin(angle) * .62),
                                 (chance(k * 17 + 4) - .5) * (3. if self._floating else 9.), k, path))

    def _plan(self, f):
        aspect = f.w / max(1., f.h)
        self._floating = f.floating
        self.room = aspect * U * (.86 if f.floating else .80), 760. if f.floating else 560.
        self.bursts, self.blinks = [], []
        script = self.script
        first = script.verses[0].turn if script.verses else math.inf
        names = [text for text in (script.title, script.artist) if text]
        if first > 1. and names:
            half = min(first * .55, 3.) if len(names) > 1 else first
            for i, text in enumerate(names):
                words = text.split() or [text]
                self._burst(words, [True] * len(words), [-1. if i == 0 else half] * len(words), -1,
                            half if i == 0 else first, i, 1. if i == 0 else .62)
        for verse in script.verses:
            apart = spaces(verse.text, [word.text for word in verse.words])
            parts = cut(verse, LETTERS, SECONDS)
            for number, (a, b) in enumerate(parts):
                words = verse.words[a:b]
                begin = words[0].begin
                if self.bursts:
                    before = self.bursts[-1]
                    before.leave = min(before.leave, begin - self._ahead(f))
                    if not number:                                    # a blink between two lines, when there is time
                        before.leave = min(before.leave, max(before.begins[-1] + .12, begin - .8 * BLINK))
                        if begin - before.leave > .16:
                            self.blinks.append((before.leave - .06, min(begin, before.leave + 1.2 * BLINK) + .02))
                last = words[-1]
                leave = math.inf if b < len(verse.words) else max(last.finish, verse.finish) + .35
                self._burst([word.text for word in words], apart[a:b], [word.begin for word in words], verse.line,
                            leave, verse.number + 9)

    @staticmethod
    def _ahead(f):
        """How long before it is sung a word sets out."""
        return 0. if f.reduced else LAND

    # --- the eye --------------------------------------------------------------------------

    def _open(self, t, reduced):
        """How far the eye is open."""
        if reduced:
            return 1.
        for start, end in self.blinks:
            if start < t < end:
                u = (t - start) / (end - start)
                return 1 - min(1., 1.25 * math.sin(math.pi * u) ** 1.5)
        return 1.

    def _soft(self, burst, kind, share, colour, word=None):
        """A burst, or one of its words, out of focus and small: (picture, where its corner is).

        `kind` is glow, bloom, negative or dark.
        """
        path = burst.path if word is None else burst.placed[word].path
        spread = {"glow": 1.5, "bloom": 11., "negative": 8., "dark": 5.}[kind]
        room = math.ceil(spread * 2.6) + 2
        box = path.boundingRect()
        corner = QPointF(box.left() * share - room, box.top() * share - room)

        def cut_out(ink, tone):
            ink.setRenderHint(QPainter.RenderHint.Antialiasing)
            ink.translate(-corner)
            ink.scale(share, share)
            ink.fillPath(path, tone)
            ink.end()

        def make():
            size = max(1, math.ceil(box.width() * share + room * 2)), max(1, math.ceil(box.height() * share + room * 2))
            image = QImage(*size, QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(Qt.GlobalColor.transparent)
            cut_out(QPainter(image), colour)
            soft = soften(image, spread)
            if soft.size() != image.size():
                soft = soft.scaled(*size, Qt.AspectRatioMode.IgnoreAspectRatio,
                                   Qt.TransformationMode.SmoothTransformation)
            if kind == "negative":
                hole = QPainter(soft)
                hole.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut)
                cut_out(hole, QColor(0, 0, 0, 225))
                soft = soften(soft, 1.1)
            return soft
        return self.store.get((kind, burst.number, word, round(share, 5), colour.rgb()), make), corner

    def _glow(self, colour):
        """The light an open eye sees with nothing in front of it."""
        def make():
            image = QImage(160, 90, QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(Qt.GlobalColor.transparent)
            light = QRadialGradient(QPointF(.5, .5), .5)
            for i in range(9):
                tone = QColor(colour)
                tone.setAlphaF(smooth(1 - i / 8))
                light.setColorAt(i / 8, tone)
            p = QPainter(image)
            p.scale(160, 90)
            p.fillRect(QRectF(0, 0, 1, 1), light)
            p.end()
            return image
        return self.store.get(("glow", colour.rgb()), make)

    def _gaze(self, since, until, t, reduced):
        """How far a ghost has slid by now: every jump of the gaze after its own burst moves it on."""
        x = y = 0.
        for burst in self.bursts[since + 1:until + 1]:
            part = 1. if reduced else 1 - math.exp(-max(0., t - burst.begin + LAND) * 11)
            x, y = x - burst.way[0] * JUMP * part, y - burst.way[1] * JUMP * part
        return x, y

    def shoot(self, p, f):
        if self.bursts is None or self._planned != (f.w, f.h, f.surface, f.reduced):
            self._planned = f.w, f.h, f.surface, f.reduced
            self.store.clear()
            self._plan(f)
        t, k, ahead = f.position, -1, self._ahead(f)
        for burst in self.bursts:
            if t < burst.begin - ahead:
                break
            k = burst.number
        main, other = self.dye.take((f.main, f.other), f.cut)
        opened = self._open(t, f.reduced)
        self._see(p, f, t, k, main, other, opened)
        if k < 0:
            return
        burst = self.bursts[k]
        gone = smooth((t - burst.leave) / .10) if not f.reduced else float(t >= burst.leave)
        if gone < 1:
            self._words(p, f, burst, t, 1 - gone, main, other)
        # The soft copies of what comes next are made one a frame, while this is being looked at.
        if k + 1 < len(self.bursts) and t > burst.begin + .1:
            self._ready(f, self.bursts[k + 1], main, other)

    def _tones(self, main, other):
        return {"glow": rich(main, .16), "bloom": rich(main, .10), "negative": rich(other, .17),
                "dark": QColor("#000000")}

    def _ready(self, f, burst, main, other):
        share, tones = self._share(f), self._tones(main, other)
        words = [(kind, i) for i in range(len(burst.placed)) for kind in ("bloom", "dark")]
        for kind, word in words + [("glow", None), ("negative", None)]:
            if (kind, burst.number, word, round(share, 5), tones[kind].rgb()) not in self.store:
                self._soft(burst, kind, share, tones[kind], word)
                return

    @staticmethod
    def _share(f):
        """Pixels of the soft picture to a thousandth of the window's height."""
        return min(1., PAINTED / math.sqrt(f.w * f.h / .5625)) * f.h / U

    def _see(self, p, f, t, k, main, other, opened):
        """All that is soft: the eye's own light, the ghosts, and the glow round the words."""
        share, tones = self._share(f), self._tones(main, other)
        w, h = max(1, math.ceil(f.w * share * U / f.h)), max(1, math.ceil(share * U))
        image = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied if f.floating else QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.transparent if f.floating else mix(QColor("#000000"), rich(main, .02), .35))
        ink = QPainter(image)
        ink.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if not f.floating:
            ink.setCompositionMode(QPainter.CompositionMode.CompositionMode_Screen)
            wander = (0., 0.) if f.reduced else (sway(f.seconds * .6) * .05 * w, sway(f.seconds * .5 + 30) * .06 * h)
            for tone, place, size in ((rich(main, .055), (.42, .44), 1.25), (rich(other, .045), (.66, .60), .95)):
                tall = h * size * opened
                if tall > 1:
                    ink.setOpacity(.85 + .15 * f.energy)
                    ink.drawImage(QRectF((place[0] - size / 2) * w + wander[0], place[1] * h - tall / 2 + wander[1],
                                         w * size, tall), self._glow(tone))

        def stamp(burst, kind, opacity, x=0., y=0., size=1., word=None):
            if opacity < .012:
                return
            picture, corner = self._soft(burst, kind, share, tones[kind], word)
            ink.setOpacity(min(1., opacity))
            ink.setTransform(QTransform().translate(w / 2 + x * share, h / 2 + y * share).rotate(self._lean(f, burst))
                             .scale(size, size))
            ink.drawImage(corner, picture)
            ink.resetTransform()

        for number in range(max(0, k - GHOSTS), k + 1):
            burst = self.bursts[number]
            age = t - burst.leave
            if age < -1e-9:
                continue
            following = self.bursts[number + 1].begin if number + 1 < len(self.bursts) else math.inf
            resting = number == k and following - burst.leave > 1.5         # nothing new to look at: it stays longer
            life = FADE * (2.6 if resting else 1.)
            left = max(0., 1 - age / life) ** 1.4
            x, y = self._gaze(number, k, t, f.reduced)
            drift = 0. if f.reduced else 16 * age
            x += (0. if f.reduced else 14 * sway(f.seconds + number)) - burst.way[0] * drift
            y -= burst.way[1] * drift
            grown = 1. if f.reduced else 1 + .035 * age
            turned = smooth((age - .12) / .6)
            if number < k - 1:                    # two bursts on, only its negative is left, however fast they come
                turned = max(turned, smooth((t - self.bursts[number + 2].begin + LAND) / .2))
            stamp(burst, "glow", (1 - turned) * left * 1.0, x, y, grown)
            stamp(burst, "negative", (turned * 1.0 + .25 * (1 - turned)) * left, x, y, grown)
        if k >= 0 and t < self.bursts[k].leave + .10:
            burst = self.bursts[k]
            there = 1 - smooth((t - burst.leave) / .10)
            landed = [(i, t - begin) for i, begin in enumerate(burst.begins) if t >= begin - self._ahead(f)]
            ink.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            for i, age in landed:
                stamp(burst, "dark", .95 * there, word=i)
            if not f.floating:
                ink.setCompositionMode(QPainter.CompositionMode.CompositionMode_Screen)
            for i, age in landed:
                struck = 0. if f.reduced else max(0., 1 - max(0., age) / .5) ** 2
                stamp(burst, "bloom", there * (.55 + .45 * struck + .15 * f.energy), word=i)
            ink.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            self._exposures(ink, f, burst, t, there, main, other, self._stands(f, burst, t, share, w, h),
                            range(EXPOSURES, CRISP, -1))
        ink.end()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.setOpacity(1.)
        p.drawImage(QRectF(0, 0, f.w, f.h), image)

    def _lean(self, f, burst):
        return 0. if f.reduced else burst.lean + 1.6 * f.reach * sway(f.seconds)

    def _exposures(self, p, f, burst, t, there, main, other, base, which):
        """The moments the landing words were caught in on their way: the song's other colour first, then its own."""
        first, last = rich(main, .15), rich(other, .15)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for word, begin in zip(burst.placed, burst.begins):
            age = t - begin
            if f.reduced or t < begin - self._ahead(f) or age > .6:
                continue
            middle = word.box.center()
            for k in which:
                far = k / EXPOSURES
                seen = age + LAND * far                              # since this one was taken
                fade = max(0., 1 - seen / (.60 - .22 * far)) ** 1.6 * (.9 - .35 * far)
                if fade < .02:
                    continue
                away, size = THROW * far ** 1.25 * (1 + .10 * seen), 1 + .16 * far
                p.setTransform(QTransform().translate(middle.x() + burst.way[0] * away, middle.y() + burst.way[1] * away)
                               .scale(size, size).translate(-middle.x(), -middle.y()) * base)
                p.setOpacity(fade * there)
                p.fillPath(word.path, mix(first, last, far))
        p.resetTransform()

    def _stands(self, f, burst, t, scale, w, h):
        """From the burst's own space to a picture of w by h: while it is looked at it comes ever so slowly closer."""
        near = scale * (1 + (0. if f.reduced else .012 * min(4., max(0., t - burst.begin))))
        return QTransform().translate(w / 2, h / 2).rotate(self._lean(f, burst)).scale(near, near)

    def _words(self, p, f, burst, t, there, main, other):
        """The words that are being looked at, white-hot, with their last exposures."""
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        turned = self._stands(f, burst, t, f.h / U, f.w, f.h)
        base = turned * p.transform()
        self._exposures(p, f, burst, t, there, main, other, base, range(CRISP, 0, -1))
        close = QPainterPath()
        close.setFillRule(Qt.FillRule.WindingFill)
        for word, begin in zip(burst.placed, burst.begins):
            age = t - begin
            if t < begin - self._ahead(f):
                continue
            if not f.reduced and age < .2:                           # it lands larger than it is
                size = 1 + .13 * (1 - max(0., age + LAND) / (.2 + LAND)) ** 2.4
                middle = (word.box if burst.begins[0] < burst.begins[-1] else burst.path.boundingRect()).center()
                close.addPath(QTransform().translate(middle.x(), middle.y()).scale(size, size)
                              .translate(-middle.x(), -middle.y()).map(word.path))
            else:
                close.addPath(word.path)
        p.setTransform(base)
        p.setOpacity(there)
        p.fillPath(close, WHITE)
        p.restore()
        for word in burst.placed:
            self.hit(word.box, burst.line, turned)
