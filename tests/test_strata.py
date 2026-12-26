"""Strata: the way down the canyon, letters that rise as they are sung, and room for every word."""
import math
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QTransform
from PySide6.QtWidgets import QApplication

from halo.lettering import block, cut, outline, spaces
from halo.lyric_rendering import WordTimeline
from halo.film import INK, Script, luminance
from halo.models import LyricLine, Lyrics
from halo.strata_lyrics import FACE, RISE, rise, travel
from halo.widgets import LyricCanvas
from qt_support import ensure_system_fonts
from test_code_lyrics import SONG, controller, timed

LONG = (LyricLine(0, ""), timed(3, "Every small horizon opens on a new and brighter morning sky tonight", .25),
        timed(6.6, "and", .3), timed(7.1, "we keep the slow river moving through the valley", .2), LyricLine(10, ""),
        timed(18, "after dark", .5))


def script(lines):
    return Script(list(lines), WordTimeline(list(lines), 60), "Night Lines", "The Harbour")


class FilmedCase(unittest.TestCase):
    style = "lyric_strata"

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ensure_system_fonts()

    def canvas(self, lines=LONG, mode="immersive", size=(960, 540), full=True, **changes):
        c = controller(lyric_style=self.style, **changes)
        c.lyrics = Lyrics(list(lines))
        canvas = LyricCanvas(c, mode)
        canvas.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        canvas.resize(*size)
        canvas.set_full_bleed(full)
        self.addCleanup(canvas.close)
        return canvas

    def show(self, canvas, position, motion=None):
        c = canvas.controller
        c.position, c.motion_time = position, position if motion is None else motion
        image = QImage(canvas.width(), canvas.height(), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        p = QPainter(image)
        canvas.paint_onto(p)
        p.end()
        return image

    def stage(self, canvas):
        return canvas._film[1]

    @staticmethod
    def white(image):
        """The share of the picture that is the white of sung words."""
        spots = [image.pixelColor(x, y) for x in range(0, image.width(), 6) for y in range(0, image.height(), 6)]
        return sum(min(s.red(), s.green(), s.blue()) > 215 for s in spots) / len(spots)


class LetteringTests(FilmedCase):
    def test_a_verse_is_cut_into_pieces_that_hold_every_word_once(self):
        for lines in (SONG, LONG, [timed(1, "one two three four five six seven eight nine ten", .1), timed(9, "end")]):
            for verse in script(lines).verses:
                for letters in (13, 26):
                    parts = cut(verse, letters, .42)
                    self.assertEqual((parts[0][0], parts[-1][1]), (0, len(verse.words)))
                    self.assertTrue(all(a[1] == b[0] and a[0] < a[1] for a, b in zip(parts, parts[1:])))

    def test_a_block_stays_in_its_room_and_its_words_apart(self):
        for texts in (["ONE"], "EVERY SMALL HORIZON OPENS ON A NEW MORNING".split(), ["X" * 300], ["夜の", "光が"]):
            placed, _ = block(texts, [True] * len(texts), FACE, 900, 500, 300)
            self.assertEqual(len(placed), len(texts))
            for i, word in enumerate(placed):
                self.assertTrue(QRectF(-451, -251, 902, 502).contains(word.path.boundingRect()), texts)
                for other in placed[i + 1:]:
                    self.assertFalse(word.path.boundingRect().adjusted(1, 1, -1, -1).intersects(
                        other.path.boundingRect().adjusted(1, 1, -1, -1)), texts)

    def test_arabic_runs_from_the_right(self):
        placed, _ = block(["يا", "نور"], [True, True], FACE, 900, 200, 200)
        self.assertGreater(placed[0].box.center().x(), placed[1].box.center().x())

    def test_scripts_without_spaces_are_set_without_them(self):
        self.assertEqual(spaces("夜の光 baby", ["夜の", "光", "baby"]), [False, False, True])

    def test_a_word_of_nothing_visible_does_no_harm(self):
        self.assertTrue(outline("\u200b", FACE)[1] > 0)


class StrataTests(FilmedCase):
    def test_a_word_is_up_as_it_is_sung_and_comes_to_rest(self):
        self.assertEqual(rise(-.2), 0)
        self.assertGreater(rise(0), .7)
        self.assertAlmostEqual(rise(3), 1, places=3)
        self.assertLess(max(rise(i / 100) for i in range(300)), 1.25)
        steps = [rise(i / 120) for i in range(-20, 200)]
        self.assertLess(max(abs(b - a) for a, b in zip(steps, steps[1:])), .16)

    def test_the_flight_starts_and_ends_at_the_speeds_beside_it(self):
        self.assertEqual(travel(0, 0, 1, .1, .1), 0)
        self.assertAlmostEqual(travel(1, 0, 1, .1, .1), 1)
        self.assertAlmostEqual(travel(.001, 0, 1, .1, .1) / .001, .1, places=2)

    def test_the_camera_only_ever_goes_further_down(self):
        canvas = self.canvas()
        self.show(canvas, 0)
        stage = self.stage(canvas)
        depths = [stage._path(i / 60, False)[0] for i in range(60 * 26)]
        self.assertTrue(all(b >= a - 1e-6 for a, b in zip(depths, depths[1:])))
        self.assertLess(max(b - a for a, b in zip(depths, depths[1:])), 200)
        self.assertGreater(depths[-1], stage.plates[-1].z - 1000)

    def test_groups_stand_behind_one_another_and_a_break_is_a_longer_way(self):
        canvas = self.canvas()
        self.show(canvas, 0)
        plates = self.stage(canvas).plates
        ways = [b.z - a.z for a, b in zip(plates, plates[1:])]
        self.assertTrue(all(way >= 800 for way in ways))
        self.assertEqual(max(ways), ways[-1])

    def test_every_word_being_sung_is_inside_the_picture(self):
        for mode, size, full in (("immersive", (1280, 720), True), ("immersive", (420, 900), True),
                                 ("immersive", (640, 430), False), ("floating", (900, 200), False)):
            canvas = self.canvas(mode=mode, size=size, full=full)
            self.show(canvas, 0)
            stage = self.stage(canvas)
            for plate in stage.plates:
                for word, begin in zip(plate.placed, plate.begins):
                    self.show(canvas, max(0, begin) + .1)
                    frame = stage._frame(canvas, max(0, begin) + .1)
                    view, _ = stage._look(frame)
                    x, y = stage._middle(plate.z)
                    box = (QTransform.fromTranslate(x, y) * view.plane(plate.z - RISE)).mapRect(word.path.boundingRect())
                    self.assertTrue(QRectF(0, 0, *size).adjusted(-2, -2, 2, 2).contains(box), (mode, size, begin, box))

    def test_words_light_up_one_after_the_other(self):
        canvas = self.canvas([timed(3, "slow river moving", 1.), LyricLine(8, "")])
        levels = [self.white(self.show(canvas, at, 0)) for at in (2.7, 3.8, 4.8, 5.8)]
        self.assertLess(levels[0], .002)
        self.assertTrue(all(b > a + .01 for a, b in zip(levels, levels[1:])), levels)

    def test_words_still_to_come_can_be_read_and_sung_ones_lead(self):
        contrast = lambda a, b: (luminance(a) + .05) / (luminance(b) + .05)
        for main, other in (("#2f5bff", "#6a3bff"), ("#f4e9a0", "#f4e9a0"), ("#808080", "#606060"), ("#d02020", "#401010"),
                            ("#20d060", "#f0e020"), ("#0000ff", "#0000ff")):
            canvas = self.canvas(halo_primary=QColor(main), halo_secondary=QColor(other))
            self.show(canvas, 4)
            stage = self.stage(canvas)
            shade = stage._shades(stage._frame(canvas, 4))
            card = max((shade(1 + i / 20) for i in range(60)), key=luminance)      # the brightest there is behind them
            self.assertGreater(contrast(stage._waiting, card), 1.9, main)
            self.assertGreater(contrast(INK, stage._waiting), 2, main)

    def test_the_canyon_has_depth(self):
        # Moving the camera slides what is near further than what is far.
        canvas = self.canvas()
        self.show(canvas, 4)
        stage = self.stage(canvas)
        frame = stage._frame(canvas, 4)
        one, _ = stage._look(frame)
        frame.seconds += 2.2
        two, _ = stage._look(frame)
        def slide(ahead):
            z = one.z + ahead
            a, b = (view.plane(z).map(QPointF(*stage._middle(z))) for view in (one, two))
            return a, b
        slides = [math.hypot(b.x() - a.x(), b.y() - a.y()) for a, b in map(slide, (600, 1040, 2600))]
        self.assertGreater(max(slides[0], slides[2]), slides[1] * 1.5)

    def test_reduced_motion_only_changes_with_the_words(self):
        canvas = self.canvas(reduced_motion=True)
        self.assertEqual(self.show(canvas, 3.26, 0), self.show(canvas, 3.40, 9))
        self.assertNotEqual(self.show(canvas, 3.40, 0), self.show(canvas, 3.60, 0))

    def test_only_words_are_drawn_on_the_desktop(self):
        image = self.show(self.canvas(mode="floating", size=(900, 200), full=False), 4)
        self.assertEqual([image.pixelColor(*at).alpha() for at in ((2, 2), (897, 197), (2, 197))], [0, 0, 0])
        self.assertGreater(self.white(image), .01)

    def test_a_click_finds_the_line(self):
        canvas = self.canvas()
        self.show(canvas, 4)
        self.assertEqual({line for _, line in canvas._hit_rows}, {1})
        middle = QPointF(480, 250)
        self.assertTrue(any(box.adjusted(-60, -60, 60, 60).contains(middle) for box, _ in canvas._hit_rows))

    def test_awkward_songs_and_sizes_are_drawn(self):
        songs = ([LyricLine(0, "")], [LyricLine(0, "♪"), LyricLine(3, "...")], [LyricLine(1, "x" * 400), LyricLine(5, "ok")],
                 [LyricLine(1, "夜の光が静かに落ちて"), LyricLine(4, "يا نور عيني")], [LyricLine(3, "a b"), LyricLine(3, "c d")])
        for lines in songs:
            for size in ((1, 1), (40, 20), (300, 90), (900, 500)):
                canvas = self.canvas(lines, size=size)
                for at in (0, 1.1, 3.05, 6, 400):
                    self.show(canvas, at)

    def test_the_picture_follows_the_songs_colours(self):
        looks = []
        for colour in ("#2f7bff", "#ff3020"):
            image = self.show(self.canvas(halo_primary=QColor(colour), halo_secondary=QColor(colour)), 4)
            looks.append(image.scaled(1, 1, Qt.AspectRatioMode.IgnoreAspectRatio,
                                      Qt.TransformationMode.SmoothTransformation).pixelColor(0, 0))
        self.assertGreater(looks[0].blue(), looks[0].red())
        self.assertGreater(looks[1].red(), looks[1].blue())


if __name__ == "__main__":
    unittest.main()
