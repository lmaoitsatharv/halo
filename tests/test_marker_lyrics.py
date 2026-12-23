"""Marker: the song in print under a highlighter. When words are marked, where they are, and what is kept."""
import math
import os
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from halo import marker_lyrics
from halo.film import luminance
from halo.marker_lyrics import EM, KINDS, Lens, fluorescent
from halo.models import LyricLine, Lyrics, LyricWord, Track
from halo.widgets import LyricCanvas
from qt_support import ensure_system_fonts


def timed(start, text, pace=.3):
    parts = text.split(" ")
    words = tuple(LyricWord(part + (" " if i < len(parts) - 1 else ""), start + i * pace, start + (i + 1) * pace)
                  for i, part in enumerate(parts))
    return LyricLine(start, text, words=words, end=start + len(parts) * pace)


SONG = (
    LyricLine(0, ""),
    timed(3, "Paper boats along the river, lanterns in the trees"),
    timed(6.5, "You were humming something slowly"),
    timed(9, "Come back"),
    LyricLine(11, ""),
    timed(15, "Every letter that you sent me, every single word I kept, folded up inside a book"),
    timed(20, "Come back", .6),
    timed(22, "Hold the light a little longer", .35),
    timed(25, "One two three four five six seven eight", .125),
)
AWKWARD = ("a" * 200, "word " * 150, "夜の光が静かに落ちて", "يا نور عيني يا حبيبي", "आज रात को चलो", "君と baby 歩く 🔥", "ฉันรักเธอ มากกว่า",
           "(hold on)", "!!!", "I", "مرحبا hello يا")


def controller(lines=SONG, **changes):
    c = SimpleNamespace(
        lyrics=Lyrics(list(lines)), track=Track("Folded Letters", "The Harbour", "Rooms", 30, 0, True, True),
        position=0., offset=0, generation=1, motion_time=0., lyric_style="lyric_marker", reduced_motion=False,
        primary=QColor("#8fb8ff"), secondary=QColor("#ffb0d8"), halo_primary=QColor("#2f7bff"),
        halo_secondary=QColor("#ff5fb0"), pulse=0., seeks=[])
    c.seek = c.seeks.append
    for key, value in changes.items():
        setattr(c, key, value)
    return c


class MarkerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ensure_system_fonts()

    def canvas(self, c, size=(640, 360), mode="immersive"):
        canvas = LyricCanvas(c, mode)
        canvas.scene_mode = "lyrics"
        canvas.resize(*size)
        canvas.set_full_bleed(True)
        self.addCleanup(canvas.deleteLater)
        return canvas

    def show(self, canvas, position):
        c = canvas.controller
        c.position, c.motion_time = position, 0. if c.reduced_motion else 50. + position
        image = QImage(max(1, canvas.width()), max(1, canvas.height()), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        p = QPainter(image)
        try:
            canvas.paint_onto(p)
        finally:
            p.end()
        return image

    def stage(self, canvas):
        return canvas._film[1]

    def picture(self, canvas):
        """The last frame again, to ask where things are."""
        stage = self.stage(canvas)
        frame = stage._frame(canvas, canvas.controller.motion_time)
        frame.cut = True
        return marker_lyrics._Picture(stage, frame, stage.clock)


class EditTests(MarkerCase):
    def test_every_word_is_marked_from_the_moment_it_is_sung(self):
        canvas = self.canvas(controller())
        self.show(canvas, 1.)
        stage = self.stage(canvas)
        for sheet in stage.sheets:
            for number, rows in sheet.of.items():
                bits = [bit for row in rows for bit in row.bits]
                verse = stage.script.verses[number]
                self.assertEqual([bit.begin for bit in bits], [m for word in verse.words for _, m in word.pieces])
                for row in rows:
                    for stroke in row.strokes:
                        self.assertIsNone(stroke.nib(stroke.begins[0] - .01))
                        for bit in stroke.bits:
                            self.assertAlmostEqual(stroke.nib(bit.begin), bit.a, delta=.5)
                            self.assertAlmostEqual(stroke.nib(bit.finish - 1e-6), bit.b, delta=1.)
                            self.assertEqual(stroke.nib(bit.begin, True), bit.b)      # reduced motion: at once

    def test_the_ink_is_on_the_page_when_the_word_is_sung_and_not_before(self):
        c = controller()
        canvas = self.canvas(c, (960, 540))
        self.show(canvas, 9.9)
        stage = self.stage(canvas)
        shot = stage.shots[stage.lens.shot(9.02)]
        middles = {bit.word: QPointF((bit.a + bit.b) / 2, shot.row.y - shot.row.size * .74) for bit in shot.row.bits}
        ink = fluorescent(stage.colour(shot.row.verse))[0]
        def tinted(position, word):
            image = self.show(canvas, position)
            spot = self.picture(canvas).view.map(middles[word]).toPoint()
            seen = QColor(image.pixel(spot))
            return abs(seen.hsvHueF() - ink.hsvHueF()) < .09 and seen.hsvSaturationF() > .3
        self.assertFalse(tinted(8.95, 0))
        self.assertTrue(tinted(9.32, 0))
        self.assertFalse(tinted(9.28, 1))
        self.assertTrue(tinted(9.7, 1))

    def test_the_word_being_sung_is_in_the_picture_all_through_the_song(self):
        for size in ((1280, 720), (900, 1400), (600, 200)):
            canvas = self.canvas(controller(), size)
            self.show(canvas, 1.)
            stage = self.stage(canvas)
            lens = Lens(stage.sheets, stage.shots, *size, False)
            for verse in stage.script.verses:
                for i, word in enumerate(verse.words):
                    end = min(word.finish, verse.words[i + 1].begin if i + 1 < len(verse.words) else word.finish)
                    for t in np.linspace(word.begin + (end - word.begin) * .5, end - .02, 3):
                        k = lens.shot(t)
                        shot = stage.shots[k]
                        spots = [value for bit in shot.row.bits if bit.word == i for value in (bit.a, bit.b)]
                        if shot.row.verse != verse.number or not spots:
                            continue
                        x, y, zoom = lens.pose(k, t)
                        scale = np.exp(zoom)
                        with self.subTest(size=size, word=word.text, t=round(float(t), 2)):
                            left, right = (((value - x) * scale + size[0] / 2) / size[0]
                                           for value in (min(spots), max(spots)))
                            self.assertGreater(left, .02)
                            self.assertLess(right, .98)
                            row = ((shot.row.middle - y) * scale + size[1] / 2) / size[1]
                            self.assertTrue(.2 < row < .75, row)

    def test_a_repeated_line_is_cut_between_documents_on_its_words(self):
        canvas = self.canvas(controller())
        self.show(canvas, 1.)
        stage = self.stage(canvas)
        repeated = next(verse for verse in stage.script.verses if verse.repeat)
        shots = [shot for shot in stage.shots if shot.row.verse == repeated.number and not shot.wide]
        self.assertGreater(len({stage.sheets[shot.sheet].kind.name for shot in shots}), 1)
        self.assertEqual(shots[1].turn, repeated.words[shots[1].match].begin)
        self.assertEqual([shot.glide for shot in shots], [0.] * len(shots))

    def test_shots_come_in_order_and_never_after_their_first_word(self):
        canvas = self.canvas(controller())
        self.show(canvas, 1.)
        shots = self.stage(canvas).shots
        self.assertEqual([shot.turn for shot in shots], sorted(shot.turn for shot in shots))
        for shot in shots:
            if not shot.wide and shot.row.verse >= 0:
                self.assertLessEqual(shot.turn, shot.begin + 1e-6)


    def test_a_song_that_begins_at_once_opens_on_its_first_line(self):
        for begin in (0., .3, .9, 1.4):
            canvas = self.canvas(controller([timed(begin, "up before the morning"), timed(begin + 3, "gone by the night")]))
            self.show(canvas, 0.)
            lens = self.stage(canvas).lens
            for moment in (0., .02, .1, .4, .8, 1.2):
                k = lens.shot(moment)
                self.assertLess(abs(lens.pose(k, moment)[2] - lens.own(k, moment)[2]), 1., (begin, moment))
            paper = np.frombuffer(self.show(canvas, .05).constBits(), np.uint8).reshape(360, 640, 4)[60:300, 160:480, :3]
            self.assertGreater(float(paper.mean()), 60, begin)


class PictureTests(MarkerCase):
    def test_print_is_easy_to_read_on_the_ink(self):
        for value in ("#2f7bff", "#ff5fb0", "#e02020", "#ff7a30", "#f4e9a0", "#d8c060", "#808080", "#101060", "#18e060"):
            thin, _ = fluorescent(QColor(value).rgb())
            for kind in KINDS:
                with self.subTest(colour=value, kind=kind.name):
                    self.assertGreaterEqual((luminance(thin) + .05) / (luminance(QColor(*kind.ink)) + .05), 5.)

    def test_every_sung_word_of_the_row_can_be_read_in_the_finished_picture_until_the_row_is_done(self):
        def light(rows):
            parts = rows[..., 2::-1].astype(float) / 255
            parts = np.where(parts <= .04045, parts / 12.92, ((parts + .055) / 1.055) ** 2.4)
            return parts @ np.array([.2126, .7152, .0722])
        measured = 0
        for size, pair in (((1280, 720), ("#2f7bff", "#ff5fb0")), ((600, 200), ("#e02020", "#ff7a30"))):
            canvas = self.canvas(controller(halo_primary=QColor(pair[0]), halo_secondary=QColor(pair[1])), size)
            self.show(canvas, 1.)
            stage = self.stage(canvas)
            for shot in [shot for shot in stage.shots if not shot.wide and shot.row.verse >= 0]:
                bits = shot.row.bits
                stage.clock = None                 # as if the song had played up to here
                image = self.show(canvas, bits[-1].finish - .03).convertToFormat(QImage.Format.Format_RGB32)
                picture = self.picture(canvas)
                if picture.shot.row is not shot.row:
                    continue
                pixels = np.frombuffer(image.constBits(), np.uint8).reshape(size[1], size[0], 4)
                for number in sorted({bit.word for bit in bits})[:-1]:              # the pen is still on the last one
                    edges = [value for bit in bits if bit.word == number for value in (bit.a, bit.b)]
                    half = shot.row.size / 2
                    word = QRectF(min(edges), shot.row.y - half, max(edges) - min(edges), half)
                    box = picture.view.mapRect(word)
                    if box.left() < size[0] * .05 or box.right() > size[0] * .95:
                        continue
                    seen = light(pixels[int(box.top()):int(box.bottom()) + 1, int(box.left()):int(box.right()) + 1])
                    paper, ink = np.percentile(seen, 85), np.percentile(seen, 3)
                    measured += 1
                    with self.subTest(size=size, text=shot.row.text, word=number):
                        self.assertGreaterEqual((paper + .05) / (ink + .05), 4.5)
        self.assertGreater(measured, 20)

    def test_nothing_changes_at_once_on_the_way_to_the_next_row(self):
        """The old row goes out of focus over several frames, and neither the light nor the smear is there in one."""
        canvas = self.canvas(controller(), (960, 540))
        self.show(canvas, 1.)
        stage = self.stage(canvas)
        turns = [shot.turn for shot in stage.shots] + [math.inf]          # a cut may change everything: keep clear of them
        ways = [k for k, shot in enumerate(stage.shots) if shot.glide and k and shot.turn > 1. and not shot.wide
                and shot.turn - turns[k - 1] > .5 and turns[k + 1] - shot.turn > .6]
        self.assertGreater(len(ways), 4)
        smears, inner = [], marker_lyrics._Picture.paint
        def noted(picture, p):
            smears.append((picture.k, math.hypot(*picture.smeared)))
            inner(picture, p)
        marker_lyrics._Picture.paint = noted
        try:
            for k in ways[:7]:
                turn, seen = stage.shots[k].turn, []
                smears.clear()
                for i in range(-12, 32):
                    image = self.show(canvas, turn + (i + .5) / 60).convertToFormat(QImage.Format.Format_RGB32)
                    seen.append(float(np.frombuffer(image.constBits(), np.uint8)[1::4].mean()))
                with self.subTest(turn=turn):
                    self.assertLess(np.abs(np.diff(seen)).max(), .06 * max(seen))
                    self.assertLess(max([length for number, length in smears if number == k][:4]), 12)
        finally:
            marker_lyrics._Picture.paint = inner

    def test_small_type_goes_out_of_focus_too(self):
        """In a small window the last of an old row was its sharp letters, until they went in one frame."""
        canvas = self.canvas(controller(), (360, 240))
        self.show(canvas, 1.)
        stage = self.stage(canvas)
        painted, inner, checked = [], marker_lyrics._Picture._row, 0
        def noted(picture, p, row, opacity, k, leaving=False):
            painted.append((row, leaving, p.device() is canvas_image[0]))
            inner(picture, p, row, opacity, k, leaving)
        for k, shot in enumerate(stage.shots):
            before = stage.shots[k - 1] if k else None
            if not shot.glide or shot.wide or before.wide or before.row.verse < 0:
                continue
            at = shot.turn + .8 * marker_lyrics.LET_GO
            if stage.lens.shot(at) != k:
                continue
            stage.clock = None
            c = canvas.controller
            c.position, c.motion_time = at, 50. + at
            image = QImage(360, 240, QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(0)
            canvas_image = [image]
            painted.clear()
            marker_lyrics._Picture._row = noted
            p = QPainter(image)
            try:
                canvas.paint_onto(p)
            finally:
                p.end()
                marker_lyrics._Picture._row = inner
            self.assertFalse([row for row, leaving, sharp in painted if leaving and sharp], shot.turn)
            checked += 1
        self.assertGreater(checked, 3)

    def test_a_break_opens_without_a_step(self):
        canvas = self.canvas(controller(), (960, 540))
        self.show(canvas, 1.)
        stage, scales = self.stage(canvas), []
        for shot in [shot for shot in stage.shots if shot.wide and shot.glide]:
            inner = marker_lyrics._Picture.paint
            marker_lyrics._Picture.paint = lambda picture, p: scales.append(picture.scale)
            try:
                scales.clear()
                for i in range(-6, 12):
                    self.show(canvas, shot.turn + (i + .5) / 60)
            finally:
                marker_lyrics._Picture.paint = inner
            self.assertLess(max(abs(b / a - 1) for a, b in zip(scales[1:], scales[2:])), .006)

    def test_the_lens_loses_the_last_row_slowly_and_finds_the_next_one_in_time(self):
        canvas = self.canvas(controller(), (960, 540))
        self.show(canvas, 1.)
        stage = self.stage(canvas)
        softness, inner = [], marker_lyrics._Picture._defocused
        def noted(picture, p, area, soft, *rest):
            softness.append((area.top(), soft / EM))
            inner(picture, p, area, soft, *rest)
        checked = 0
        for k, shot in enumerate(stage.shots):
            before = stage.shots[k - 1] if k else None
            if not shot.glide or shot.wide or before.wide or before.row.verse < 0 or shot.begin - shot.turn < .1:
                continue
            old, steps = stage.spread(before.row).top(), []
            marker_lyrics._Picture._defocused = noted
            try:
                for i in range(31):
                    at = shot.turn + i / 60 + 1e-4
                    if stage.lens.shot(at) != k:
                        break
                    softness.clear()
                    stage.clock = None
                    self.show(canvas, at)
                    steps.append(max((soft for top, soft in softness if abs(top - old) < 1e-6), default=None))
                    if at >= shot.begin - .01:
                        self.assertLess(max((soft for top, soft in softness if top > old + 1e-6), default=0.), .03)
            finally:
                marker_lyrics._Picture._defocused = inner
            steps = [step for step in steps if step is not None]
            with self.subTest(turn=shot.turn):
                self.assertLess(steps[0], .002)
                self.assertEqual(steps, sorted(steps))
                self.assertLess(max(np.diff(steps), default=0.), .02)
            checked += 1
        self.assertGreater(checked, 3)

    def test_the_paper_is_lit_and_dies_away_towards_the_edges(self):
        for size in ((960, 540), (420, 180)):
            image = self.show(self.canvas(controller(), size), 6.45).convertToFormat(QImage.Format.Format_RGB32)
            pixels = np.frombuffer(image.constBits(), np.uint8).reshape(size[1], size[0], 4)[..., :3].mean(axis=2)
            middle = pixels[int(size[1] * .3):int(size[1] * .6), int(size[0] * .3):int(size[0] * .7)]
            self.assertGreater(middle.mean(), 70)
            self.assertLess(pixels[:3].mean(), 55)
            self.assertLess(pixels[-3:].mean(), 25)
            self.assertLess(pixels.max(), 236)

    def test_a_seek_lands_at_once(self):
        c = controller()
        first, second = self.canvas(c), self.canvas(controller())
        for t in np.arange(3., 4., 1 / 30):
            self.show(first, float(t))
        self.show(first, 16.2)
        self.show(second, 16.2)
        self.assertEqual(self.stage(first).clock, 16.2)
        a, b = self.picture(first), self.picture(second)
        places = [(each.k, round(each.x, 3), round(each.y, 3), round(each.scale, 4)) for each in (a, b)]
        self.assertEqual(*places)

    def test_reduced_motion_holds_still(self):
        canvas = self.canvas(controller(reduced_motion=True))
        self.assertEqual(self.show(canvas, 7.15), self.show(canvas, 7.35))         # within one word nothing changes
        self.assertNotEqual(self.show(canvas, 7.15), self.show(canvas, 7.45))
        picture = self.picture(canvas)
        self.assertIsNone(picture._nib(picture.k))

    def test_awkward_lines_and_tiny_canvases(self):
        lines = [LyricLine(1 + i * 2, text) for i, text in enumerate(AWKWARD)] + [LyricLine(30, "")]
        for size, mode in (((640, 360), "immersive"), ((420, 180), "immersive"), ((500, 110), "floating")):
            canvas = self.canvas(controller(lines), size, mode)
            for i in range(len(AWKWARD)):
                self.show(canvas, 1.3 + i * 2)
        for size in ((40, 20), (3, 3), (1, 1)):
            for mode in ("immersive", "floating"):
                self.show(self.canvas(controller(), size, mode), 3.4)
        self.show(self.canvas(controller([LyricLine(0, "")])), 1.)

    def test_a_click_on_a_line_finds_it(self):
        canvas = self.canvas(controller(), (960, 540))
        self.show(canvas, 7.5)
        stage = self.stage(canvas)
        row = stage.shots[stage.lens.shot(7.5)].row
        spot = self.picture(canvas).view.map(QPointF(row.x + row.width / 2, row.middle))
        found = {line for box, line in canvas._hit_rows if QRectF(box).contains(spot)}
        self.assertEqual(found, {stage.script.verses[row.verse].line})

    def test_the_desktop_shows_only_the_words(self):
        canvas = self.canvas(controller(), (800, 180), "floating")
        image = self.show(canvas, 7.6)
        corners = [image.pixelColor(x, y).alpha() for x in (1, 798) for y in (1, 178)]
        self.assertEqual(corners, [0] * 4)
        self.assertGreater(image.pixelColor(400, 92).alpha() + image.pixelColor(300, 92).alpha(), 200)
        self.assertTrue(canvas._hit_rows)

    def test_the_desktop_never_shows_an_older_line_again(self):
        lines = [timed(1 + i * 2, f"Line {name} goes here") for i, name in enumerate(
            ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"))]
        played = self.canvas(controller(lines), (800, 180), "floating")
        for i in range(12):
            for t in (1.3, 2.4):
                self.show(played, t + i * 2)
            fresh = self.canvas(controller(lines), (800, 180), "floating")
            self.show(fresh, 2.4 + i * 2)
            kept, drawn = self.stage(played).store.items, self.stage(fresh).store.items
            keys = [key for key in self.stage(played).live if key[0] == "slip"]
            with self.subTest(line=i):
                self.assertTrue(keys)
                for key in keys:
                    self.assertEqual(kept[key], drawn[key])


class KeepingTests(MarkerCase):
    def test_the_store_stays_within_its_budget_and_a_new_song_starts_afresh(self):
        c = controller()
        canvas = self.canvas(c)
        for t in np.arange(6., 10., 1 / 20):
            self.show(canvas, float(t))
            stage = self.stage(canvas)
            self.assertLessEqual(stage.store.pixels, stage.store.budget)
            self.assertLessEqual(len(stage.veils), 7)
        sheets = stage.sheets
        c.track = Track("Another", "Someone", "Rooms", 30, 0, True, True)
        c.lyrics, c.generation = Lyrics([timed(1, "A different song")]), 2
        canvas._timeline_key = None
        self.show(canvas, 1.2)
        self.assertIsNot(stage.sheets, sheets)
        self.assertEqual(stage.script.title, "Another")
        self.assertEqual(len(stage.script.verses), 1)


if __name__ == "__main__":
    unittest.main()
