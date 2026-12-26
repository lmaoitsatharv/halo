"""Afterimage: bursts of words on time, ghosts that stay behind, and no flashing."""
import unittest

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor
from halo.afterimage_lyrics import GHOSTS, LAND
from halo.film import luminance
from halo.models import LyricLine
from test_code_lyrics import timed
from test_strata import LONG, FilmedCase

RAP = tuple(timed(1 + i * 1.3, "running up the ladder never looking at the ground", .125) for i in range(6))


class AfterimageTests(FilmedCase):
    style = "lyric_afterimage"

    def bursts(self, canvas):
        self.show(canvas, 0)
        return self.stage(canvas).bursts

    def test_every_word_is_there_as_it_is_sung(self):
        for lines in (LONG, RAP):
            canvas = self.canvas(lines)
            for burst in self.bursts(canvas):
                for begin in burst.begins:
                    if begin > 0:
                        self.assertLess(begin, burst.leave)
                        self.assertGreater(self.white(self.show(canvas, begin)), .004, begin)

    def test_the_words_never_change_more_than_three_times_a_second(self):
        # Faster than that, large bright changes can harm people with photosensitive epilepsy.
        for lines in (LONG, RAP):
            begins = [burst.begin for burst in self.bursts(self.canvas(lines)) if burst.line >= 0]
            for a, b in zip(begins, begins[3:]):
                self.assertGreaterEqual(b - a, 1.)

    def test_no_frame_is_left_without_words_between_two_bursts(self):
        canvas = self.canvas(RAP)
        for before, after in zip(self.bursts(canvas), self.stage(canvas).bursts[1:]):
            if before.line == after.line:
                for step in range(-2, 3):
                    self.assertGreater(self.white(self.show(canvas, after.begin - LAND + step / 60)), .004)

    def test_a_ghost_stays_and_slides_away_as_the_gaze_jumps(self):
        canvas = self.canvas(LONG)
        bursts = self.bursts(canvas)
        stage = self.stage(canvas)
        far = [sum(v * v for v in stage._gaze(1, k, bursts[k].begin + .5, False)) for k in (1, 2, 3)]
        self.assertEqual(far[0], 0)
        self.assertGreater(far[1], 80 ** 2)
        self.assertGreater(far[2], far[1])
        self.assertGreaterEqual(GHOSTS, 3)

    def test_the_last_words_stay_burned_in_through_a_break(self):
        canvas = self.canvas(LONG)
        image = self.show(canvas, 11.5)
        self.assertLess(self.white(image), .001)
        spots = [luminance(image.pixelColor(x, y)) for x in range(0, 960, 8) for y in range(0, 540, 8)]
        self.assertGreater(max(spots), 2.5 * sorted(spots)[len(spots) // 2])

    def test_the_whole_picture_never_flashes(self):
        canvas = self.canvas(LONG)
        def edge(at):
            image = self.show(canvas, at)
            return max(luminance(image.pixelColor(x, y)) for x, y in ((8, 8), (950, 8), (8, 530), (950, 530)))
        self.assertLess(max(edge(i / 12) for i in range(36, 120)), .1)

    def test_every_word_is_inside_the_picture(self):
        for mode, size, full in (("immersive", (1280, 720), True), ("immersive", (420, 900), True),
                                 ("immersive", (640, 430), False), ("floating", (900, 200), False)):
            canvas = self.canvas(mode=mode, size=size, full=full)
            for burst in self.bursts(canvas):
                at = max(0, burst.begins[-1]) + .3
                self.show(canvas, at)
                stage = self.stage(canvas)
                turned = stage._stands(stage._frame(canvas, at), burst, at, size[1] / 1000, *size)
                self.assertTrue(QRectF(0, 0, *size).contains(turned.mapRect(burst.path.boundingRect())), (size, burst.begin))

    def test_reduced_motion_only_changes_with_the_words(self):
        canvas = self.canvas(LONG, reduced_motion=True)
        self.assertEqual(self.white(self.show(canvas, 3.02, 0)), self.white(self.show(canvas, 3.2, 9)))
        stage = self.stage(canvas)
        self.assertEqual(stage._lean(stage._frame(canvas, 0), stage.bursts[1]), 0)

    def test_the_desktop_stays_clear_away_from_the_words(self):
        image = self.show(self.canvas(mode="floating", size=(900, 200), full=False), 3.3)
        self.assertEqual(image.pixelColor(1, 1).alpha(), 0)
        self.assertGreater(self.white(image), .01)

    def test_the_store_stays_within_its_budget(self):
        canvas = self.canvas(LONG)
        for i in range(200):
            self.show(canvas, i / 10)
        store = self.stage(canvas).store
        self.assertLessEqual(store.pixels, store.budget)

    def test_awkward_songs_and_sizes_are_drawn(self):
        songs = ([LyricLine(0, "")], [LyricLine(0, "♪"), LyricLine(3, "...")], [LyricLine(1, "x" * 400), LyricLine(5, "ok")],
                 [LyricLine(1, "夜の光が静かに落ちて"), LyricLine(4, "يا نور عيني")], [LyricLine(3, "a b"), LyricLine(3, "c d")])
        for lines in songs:
            for size in ((1, 1), (40, 20), (300, 90), (900, 500)):
                canvas = self.canvas(lines, size=size)
                for at in (0, 1.1, 3.05, 6, 400):
                    self.show(canvas, at)

    def test_the_ghosts_wear_the_songs_colours(self):
        image = self.show(self.canvas(LONG, halo_primary=QColor("#20c050"), halo_secondary=QColor("#20c050")), 11.2)
        tone = image.scaled(1, 1, Qt.AspectRatioMode.IgnoreAspectRatio,
                            Qt.TransformationMode.SmoothTransformation).pixelColor(0, 0)
        self.assertGreater(tone.green(), tone.red())


if __name__ == "__main__":
    unittest.main()
