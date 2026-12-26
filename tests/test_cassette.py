"""Cassette: how the tape is wound, that it stands beside readable words, and that a new song is a new tape."""
import math
import time
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from halo import cassette
from halo.cassette import CORE, FULL, SPEED, Winding, reels, turns
from halo.immersive import background_hidden_by
from halo.mode_catalog import find_mode
from halo.models import Track
from halo.scene_extras import extra_scene_layout, paint_extra_scene
from halo.scene_rooms import OWN_BACKDROP

from test_rooms import SIZES, digest, original_art


def controller(playing=True, reduced=False, artwork=b"", position=30., title="Original room", colours=("#f28c5c", "#4b7bd8")):
    return SimpleNamespace(track=Track(title, "Halo tests", "Colour study", 90, position, playing, True, artwork),
                           primary=QColor("#b8dcd3"), secondary=QColor("#a6a4df"),
                           halo_primary=QColor(colours[0]), halo_secondary=QColor(colours[1]),
                           reduced_motion=reduced, motion_time=12., position=position, pulse=0.)


def render(c, phase=12., width=1000, height=625, under="#000000", backdrop=False):
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor(under))
    p = QPainter(image)
    try:
        assert paint_extra_scene(p, width, height, c, "cassette", phase, backdrop)
    finally:
        p.end()
    return image


def pixels(image):
    image = image.convertToFormat(QImage.Format.Format_RGB888)
    rows = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())
    return rows[:, :image.width() * 3].reshape(image.height(), image.width(), 3).astype(np.float32) / 255.


def light(values):
    linear = np.where(values <= .04045, values / 12.92, ((values + .055) / 1.055) ** 2.4)
    return linear @ np.array([.2126, .7152, .0722], np.float32)


class WindingTests(unittest.TestCase):
    def test_the_tape_goes_from_the_left_reel_to_the_right_one_and_none_is_lost(self):
        self.assertEqual(reels(0.), (FULL, CORE))
        self.assertEqual(reels(1.), (CORE, FULL))
        whole = FULL ** 2 + CORE ** 2
        for part in (-1., .2, .5, .9, 3.):
            left, right = reels(part)
            self.assertAlmostEqual(left ** 2 + right ** 2, whole, places=6)
        # Neither runs into the other, nor through the shell.
        (x0, y), (x1, _) = cassette.REELS
        self.assertLess(max(sum(reels(i / 50)) for i in range(51)), x1 - x0)
        self.assertGreater(min(x0, y) - FULL, 1.)

    def test_the_fuller_reel_turns_slower_and_both_calmly(self):
        for duration in (0., 60., 210., 3600.):
            def pace(at):
                one, two = turns(at, duration), turns(at + .01, duration)
                return [(b - a) / .01 for a, b in zip(one, two)]
            left, right = pace(1.)
            self.assertAlmostEqual(left, SPEED / FULL, delta=.05)
            self.assertAlmostEqual(right, SPEED / CORE, delta=.05)
            for at in (1., duration / 2, max(1., duration - 1.)):
                self.assertLess(max(pace(at)), math.tau / 3.9)      # never a turn in less than about four seconds

    def test_a_skip_winds_the_tape_there_and_a_pause_stops_it(self):
        winding, now = Winding(), 100.
        self.assertEqual(winding.look("a", 10., 200., False, now), 10.)
        shown = []
        for i in range(1, 121):
            shown.append(winding.look("a", 120. + i / 60, 200., False, now + i / 60))
        self.assertLess(shown[0], 12.)
        self.assertEqual(shown, sorted(shown))
        self.assertAlmostEqual(shown[-1], 122., places=6)
        self.assertGreater(max(b - a for a, b in zip(shown, shown[1:])), .5)
        for i in range(121, 130):
            self.assertAlmostEqual(winding.look("a", 122., 200., False, now + i / 60), 122., places=6)
        self.assertEqual(winding.speed, 0.)
        # Back again, and with reduced motion or another song at once.
        self.assertGreater(winding.look("a", 5., 200., False, now + 3), 100.)
        self.assertEqual(winding.look("a", 5., 200., True, now + 3.01), 5.)
        self.assertEqual(winding.look("b", 60., 200., False, now + 3.02), 60.)

    def test_a_hair_back_in_the_player_s_clock_does_not_turn_the_reels_back(self):
        winding = Winding()
        winding.look("a", 10., 200., False, 1.)
        self.assertEqual(winding.look("a", 9.8, 200., False, 1.02), 10.)
        self.assertEqual(winding.look("a", 10.1, 200., False, 1.3), 10.1)

    def test_the_tape_touches_reels_and_rollers_and_never_doubles_back(self):
        for part in (0., .3, 1.):
            left, right = reels(part)
            way = cassette._way(left, right)
            for (x, y), (cx, cy), r in ((way[0], cassette.REELS[0], left), (way[-1], cassette.REELS[1], right),
                                        (way[1], cassette.ROLLERS[0], cassette.ROLLER), (way[-2], cassette.ROLLERS[1], cassette.ROLLER)):
                self.assertAlmostEqual(math.hypot(x - cx, y - cy), r, places=5)
            self.assertTrue(all(0 < x < cassette.WIDE and 0 < y < cassette.TALL for x, y in way))
            self.assertLess(max(math.dist(a, b) for a, b in zip(way[1:7], way[2:8])), 2.5)


class CassetteRoomTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        cassette._SHELVES.clear()

    def test_it_is_a_listening_room_with_the_cover_as_its_label(self):
        mode = find_mode("scenes", "cassette")
        self.assertTrue(mode.included)
        self.assertEqual(mode.group, "Listening room")
        for width, height in SIZES + ((800, 580),):
            with self.subTest(size=(width, height)):
                layout = extra_scene_layout("cassette", width, height)
                tape, words = QRectF(layout["cover"]), QRectF(layout["canvas"])
                self.assertTrue(layout["paints_cover"])
                self.assertGreater(tape.width(), width * .38)
                self.assertGreater(words.left(), tape.right() + 20)
                self.assertGreater(words.width(), width * .37)
                self.assertGreater(layout["song"].top(), tape.bottom())
        plain, printed = render(controller(reduced=True)), render(controller(reduced=True, artwork=original_art()))
        self.assertNotEqual(digest(plain), digest(printed))

    def test_the_picture_follows_the_song_and_rests_with_it(self):
        paused = controller(playing=False)
        first = digest(render(paused, 1.))
        self.assertEqual(first, digest(render(paused, 50.)))
        paused.position = 80.
        cassette._SHELVES.clear()
        self.assertNotEqual(first, digest(render(paused, 1.)))
        # The dark of the tape moves from the left half of the window in the label to the right one.
        def dark(position):
            cassette._SHELVES.clear()
            values = light(pixels(render(controller(reduced=True, position=position))))
            stand = cassette.Stand(extra_scene_layout("cassette", 1000, 625)["cover"].width())
            corner = extra_scene_layout("cassette", 1000, 625)["cover"].topLeft()
            seen = []
            for x in (43.5, 57.5):
                q = stand.at(x, cassette.REELS[0][1], 0.)
                seen.append(float(values[round(corner.y() + q.y()), round(corner.x() + q.x())]))
            return seen
        (left0, right0), (left1, right1) = dark(2.), dark(88.)
        self.assertLess(left0, right0)
        self.assertGreater(left1, right1)

    def test_words_and_credits_are_readable_in_front_of_it(self):
        layout = extra_scene_layout("cassette", 1000, 625)
        for colours in (("#f28c5c", "#4b7bd8"), ("#ffe14d", "#fff2a8"), ("#ffffff", "#f4f4f4"), ("#1dd9d5", "#2bff66"), ("#c0182a", "#101014")):
            for under in (None, "#ffffff"):      # the room's own ground, and a white picture of yours
                cassette._SHELVES.clear()
                image = render(controller(reduced=True, colours=colours), under=under or "#000000", backdrop=under is not None)
                values = light(pixels(image))
                for key in ("canvas", "song", "artist", "album"):
                    rect = layout[key]
                    # The middle of the words' room, and the credits as far as a usual title goes.
                    if key == "canvas":
                        part = values[rect.top() + rect.height() // 4:rect.bottom() - rect.height() // 4, rect.left() + 12:rect.right() - 12]
                    else:
                        part = values[rect.top():rect.bottom(), rect.left():rect.left() + rect.width() * 6 // 10]
                    with self.subTest(colours=colours, under=under, part=key):
                        self.assertLessEqual(float(np.percentile(part, 95)), .183)      # 4.5:1 for white

    def test_your_background_is_seen_behind_it_and_so_it_is_offered(self):
        self.assertNotIn("cassette", OWN_BACKDROP)
        for style in ("ship_visual", "lyric_code", "lyric_marker"):
            self.assertIsNone(background_hidden_by("cassette", style))
        red, green = (pixels(render(controller(reduced=True), under=tone, backdrop=True)) for tone in ("#d02020", "#20c020"))
        self.assertGreater(float((np.abs(red - green).max(axis=2) > .03).mean()), .4)

    def test_a_new_song_is_a_new_tape(self):
        clock = [1000.]
        with mock.patch.object(cassette.time, "monotonic", lambda: clock[0]):
            shelf, one, two = cassette.Shelf(), QImage(8, 8, QImage.Format.Format_RGB32), QImage(8, 8, QImage.Format.Format_RGB32)
            one.fill(QColor("red")); two.fill(QColor("blue"))
            tones = QColor("#f28c5c"), QColor("#4b7bd8")
            behind = QImage(8, 8, QImage.Format.Format_RGB32)
            behind.fill(QColor("#403a48"))
            tape, old, _ = shelf.look(300, one, *tones, False, behind)
            self.assertIsNotNone(tape)           # the first is there at once
            self.assertIsNone(old)
            clock[0] += 5.
            self.assertIs(shelf.look(300, two, *tones, False, behind)[0], tape)     # the old one stays until the next is ready
            shelf.coming[1].result()
            fresh, old, since = shelf.look(300, two, *tones, False, behind)
            self.assertIs(old, tape)
            self.assertIsNot(fresh, tape)
            self.assertEqual(since, 0.)
            clock[0] += cassette.OUT + cassette.IN + .1
            self.assertIsNone(shelf.look(300, two, *tones, False, behind)[1])
            # Other colours or another size: the same tape, nothing is lifted out.
            for wide, pair in ((300, tones[::-1]), (320, tones[::-1])):
                clock[0] += 1.
                shelf.look(wide, two, *pair, False, behind)
                shelf.coming[1].result()
                self.assertIsNone(shelf.look(wide, two, *pair, False, behind)[1])
            # While nothing moves, a new one is there at once.
            self.assertIsNone(shelf.look(320, one, *tones, True, behind)[1])
            self.assertEqual(shelf.key[1], one.cacheKey())

    def test_it_is_drawn_whatever_the_player_says(self):
        for position, duration in ((float("nan"), 90.), (5., 0.), (500., 90.), (-3., 90.), (4., float("inf"))):
            c = controller(position=position, artwork=b"not a picture")
            c.track.duration = duration
            with self.subTest(position=position, duration=duration):
                self.assertFalse(render(c, width=480, height=400).isNull())

    def test_a_frame_changes_nothing_in_the_painter_and_leaves_no_light_above_its_cover(self):
        from qt_support import channels_over_alpha
        image = QImage(1000, 625, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        p = QPainter(image)
        p.translate(3, 2)
        before = p.transform()
        paint_extra_scene(p, 1000, 625, controller(), "cassette", 4.)
        self.assertEqual((p.transform(), p.opacity()), (before, 1.))
        p.end()
        tape = next(iter(cassette._SHELVES.values())).tape
        for part in (tape.back, tape.front, tape.mirror, tape.shadow, tape.packs):
            self.assertEqual(channels_over_alpha(part), 0)


if __name__ == "__main__":
    unittest.main()
