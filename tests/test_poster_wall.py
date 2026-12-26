"""Poster wall: what is pasted where, how it tears, a new song going up, and lettering that stays readable on it."""
from dataclasses import replace
import hashlib
import math
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from halo import poster_wall
from halo.immersive import background_hidden_by
from halo.mode_catalog import find_mode
from halo.models import LyricLine, Track
from halo.scene_extras import extra_scene_layout, paint_extra_scene

from test_rooms import original_art

COVERS = {"blue": ("#365c9a", "#dd8f9f", "#e6cb79"), "white": ("#ffffff", "#ffffff", "#ffffff"),
          "black": ("#050506", "#0c0c10", "#141418"), "neon": ("#ffef00", "#ff00c8", "#00fff0")}


def controller(position=2., cover="blue", title="Room", playing=True, reduced=False, lines=(), duration=200, pulse=0.):
    art = original_art(COVERS[cover]) if cover else b""
    return SimpleNamespace(track=Track(title, "Halo tests", "Colour study", duration, position, playing, True, art),
                           primary=QColor("#b8dcd3"), secondary=QColor("#a6a4df"), lyrics=SimpleNamespace(lines=lines),
                           halo_primary=QColor("#f28c5c"), halo_secondary=QColor("#4b7bd8"),
                           reduced_motion=reduced, motion_time=12., position=position, pulse=pulse)


def render(c, width=1000, height=625, phase=12.):
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor("#c02020"))
    p = QPainter(image)
    try:
        assert paint_extra_scene(p, width, height, c, "poster_wall", phase)
    finally:
        p.end()
    return image


def pixels(image):
    rows = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine() // 4, 4)
    return rows[:, :image.width(), 2::-1].astype(np.float32) / 255.


def digest(image):
    return hashlib.sha256(bytes(image.constBits())).hexdigest()


class Clock:
    """The time the pasting runs on, moved by hand."""
    def __init__(self):
        self.now = 1000.

    def monotonic(self):
        return self.now


class PosterWallCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        for store in (poster_wall._HEARD, poster_wall._STREETS):
            store.clear()
        self.addCleanup(poster_wall._HEARD.clear)
        self.clock = Clock()
        patcher = patch.object(poster_wall, "time", self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def made(self, c, **size):
        """The room once its wall is there and its lamp is on."""
        render(c, **size)
        street = poster_wall._street(c)
        if street.coming is not None:
            street.coming[1].result()
            render(c, **size)
            self.clock.now += poster_wall.LAMP + .1
        return render(c, **size)


class PlaceTests(PosterWallCase):
    def test_it_is_in_the_listening_room_group_and_offers_no_background(self):
        self.assertEqual(find_mode("scenes", "poster_wall").group, "Listening room")
        self.assertTrue(find_mode("scenes", "poster_wall").included)
        for style in ("ship_visual", "lyric_code", "lyric_marker"):
            self.assertEqual(background_hidden_by("poster_wall", style), "room")

    def test_the_wall_covers_whatever_was_there(self):
        c = controller(playing=False)
        image = QImage(600, 375, QImage.Format.Format_ARGB32_Premultiplied)
        seen = []
        for under in ("#ffffff", "#000000"):
            image.fill(QColor(under))
            p = QPainter(image)
            p.scale(.6, .6)
            paint_extra_scene(p, 1000, 625, c, "poster_wall", 1.)
            p.end()
            seen.append(pixels(image).copy())
        self.assertLess(float(np.abs(seen[0] - seen[1]).max()), .02)

    def test_the_cover_is_large_and_keeps_its_colours(self):
        for width, height in ((960, 640), (1536, 864), (2560, 1080)):
            layout = extra_scene_layout("poster_wall", width, height)
            with self.subTest(size=(width, height)):
                self.assertGreater(layout["cover"].width(), .28 * min(width, height * 1.6))
                self.assertGreater(layout["canvas"].width(), layout["cover"].width())
        place = extra_scene_layout("poster_wall", 1000, 625)["cover"]
        sun = QColor(render(controller(playing=False)).pixel(place.center().x(), round(place.top() + place.height() * .45)))
        self.assertGreater(sun.red(), 150)
        self.assertGreater(sun.red(), sun.blue() + 50)


class TearTests(PosterWallCase):
    def test_a_new_poster_is_whole_and_loses_strips_as_the_song_goes_on(self):
        whole = [grown for grown, _ in poster_wall.torn(controller(3.))]
        self.assertEqual(sum(whole), 0.)
        amounts = [sum(grown for grown, _ in poster_wall.torn(controller(at))) for at in range(0, 200, 2)]
        self.assertEqual(amounts, sorted(amounts))
        self.assertEqual(amounts[-1], len(poster_wall.TEARS))

    def test_the_middle_of_the_cover_never_tears(self):
        for seed in range(30):
            for tear in poster_wall.lamp_tears(seed):
                gone = tear.outline()[0]
                self.assertFalse(gone.intersects(QRectF(.42, .40, .16, .16)), (seed, tear))

    def test_torn_paper_does_not_grow_back_while_a_strip_comes_off(self):
        tear = poster_wall.lamp_tears(4)[0]
        areas = []
        for step in range(1, 11):
            image = QImage(200, 200, QImage.Format.Format_Grayscale8)
            image.fill(0)
            p = QPainter(image)
            p.scale(200, 200)
            p.fillPath(tear.outline(step / 10)[1], Qt.GlobalColor.white)
            p.end()
            areas.append(int(np.frombuffer(image.constBits(), np.uint8).astype(int).sum()))
        self.assertEqual(areas, sorted(areas))

    def test_strips_come_off_with_a_line_and_a_seek_shows_the_same_wall(self):
        lines = [LyricLine(at, "words") for at in range(0, 200, 7)]
        moments = poster_wall._moments(lines, 200., poster_wall.TEARS)
        self.assertTrue(all(moment % 7 == 0 for moment in moments))
        c = controller(100., playing=False)
        there = digest(render(c))
        for position in (3., 190.):
            c.position = position
            self.assertNotEqual(there, digest(render(c)))
        c.position = 100.
        self.assertEqual(there, digest(render(c)))

    def test_every_strip_starts_high_and_tears_downwards(self):
        for seed in range(30):
            for tear in poster_wall.lamp_tears(seed):
                self.assertLess(tear.y, .8)
                self.assertGreater(math.sin(tear.heading), .5, (seed, tear))
            for tear in poster_wall.old_tears(seed, 5)[:5]:
                self.assertGreater(math.sin(tear.heading), 0., (seed, tear))

    def test_it_tears_in_jerks(self):
        for number in range(len(poster_wall.TEARS)):
            grown = [poster_wall.ripped(number, i / 60) for i in range(round(poster_wall.RIP * 60) + 1)]
            steps = np.diff(grown)
            self.assertEqual(grown[-1], 1.)
            self.assertGreaterEqual(steps.min(), 0.)
            # It runs, and catches, and runs again.
            running = steps > .008
            starts = int((running[1:] & ~running[:-1]).sum())
            self.assertGreaterEqual(starts, 3, number)
            self.assertGreater(float((steps < .001).mean()), .2, number)

    def test_the_loose_paper_stays_joined_to_the_poster_and_hangs_down(self):
        for seed in range(6):
            for number, tear in enumerate(poster_wall.lamp_tears(seed)):
                for seconds in (1.2, 2.2, 3.1):
                    grown, skew = poster_wall.ripped(number, seconds), poster_wall.skew_of(number, seconds)
                    near, far, middle, off, *_ = poster_wall._ribbon(tear, grown, skew, 0., 0.)
                    line = poster_wall._tear_edges(tear)[0]
                    front = line[round(sum(tear.reached(grown, skew)) / 2) - 1]
                    with self.subTest(seed=seed, number=number, seconds=seconds):
                        self.assertLess(float(np.hypot(*(middle[0] - front))), .01)
                        self.assertLess(float(off[0]), .02)
                        self.assertGreaterEqual(float(off.min()), 0.)
                        self.assertLess(float(np.hypot(*np.diff(middle, axis=0).T).max()), .06)
                        if grown * tear.length > .15:
                            self.assertGreater(float(middle[-1][1]), float(middle[0][1]))

    def test_a_strip_drops_from_where_it_hung(self):
        for seed in range(4):
            for number, tear in enumerate(poster_wall.lamp_tears(seed)):
                gust = poster_wall._gust(number, poster_wall.RIP)
                hung = poster_wall._ribbon(tear, 1., 0., gust, 0.)[2]
                fell = [poster_wall._ribbon(tear, 1., 0., gust, 0., seconds)[2] for seconds in (0., .1, 1., 2.5)]
                self.assertLess(float(np.abs(hung - fell[0]).max()), .01)
                heights = [float(part[:, 1].mean()) for part in fell]
                self.assertEqual(heights, sorted(heights))
                self.assertGreater(heights[-1], 2.)

    def test_a_hanging_strip_is_the_same_painted_or_copied(self):
        c = controller(199.9, playing=False)
        render(c)
        scene = poster_wall._street(c).scene
        for number, tear in enumerate(scene.tears):
            if tear.holds:
                pictures = []
                for copied in (False, True):
                    image = QImage(scene.under.size(), QImage.Format.Format_ARGB32_Premultiplied)
                    image.fill(QColor("#406080"))
                    with poster_wall._painting(image) as p:
                        if copied:
                            scene.hang(p, tear, number, 50., 4.)
                        else:
                            poster_wall.paint_strip(p, scene, tear, number, 1., 50., 4.)
                    pictures.append(pixels(image).copy())
                self.assertGreater(float(np.abs(pictures[0] - pictures[0][0, 0]).max()), .2)
                self.assertLess(float(np.abs(pictures[0] - pictures[1]).max()), .05)

    def test_with_reduced_motion_nothing_is_ever_half_torn(self):
        for at in range(0, 200, 3):
            self.assertTrue(all(grown in (0., 1.) for grown, _ in poster_wall.torn(controller(at, reduced=True))))

    def test_odd_times_do_no_harm(self):
        for position, duration in ((None, 0), (float("nan"), 90), (5., 0), (float("inf"), 0)):
            c = controller(playing=False, duration=duration)
            c.position = position
            self.assertFalse(render(c).isNull())


class SongChangeTests(PosterWallCase):
    def change(self, c, cover="neon", title="Next"):
        c.track = replace(c.track, title=title, artwork=original_art(COVERS[cover]) if cover else b"")
        c.position = 1.

    def test_a_new_song_is_pasted_over_the_last_from_the_top_down(self):
        c = controller(150.)
        before = pixels(self.made(c)).copy()
        self.change(c)
        render(c)
        street = poster_wall._street(c)
        street.coming[1].result()
        render(c)
        place = extra_scene_layout("poster_wall", 1000, 625)["cover"]
        self.clock.now += poster_wall.UNROLL * .5
        half = pixels(render(c)).copy()
        self.clock.now += 8.
        after = pixels(render(c)).copy()
        self.assertIsNone(street.before)
        x = slice(place.left() + 60, place.right() - 60)
        top, low = slice(place.top() + 30, place.top() + 60), slice(place.bottom() - 60, place.bottom() - 30)
        far = lambda a, b, y: float(np.abs(a[y, x] - b[y, x]).mean())
        self.assertLess(far(half, after, top), far(half, before, top))
        self.assertLess(far(half, before, low), far(half, after, low))

    def test_the_last_song_shows_through_the_tears_of_the_next(self):
        neon = controller(cover="neon", title="Now", playing=False, position=199.)
        alone = digest(render(neon))
        poster_wall._STREETS.clear()
        poster_wall.heard(controller(cover="blue", title="Before").track)
        poster_wall.heard(neon.track)
        self.assertNotEqual(alone, digest(render(neon)))
        self.assertEqual([song.key[0] for song in poster_wall._street(neon).scene.songs], ["Before", "Now"])

    def test_a_song_from_the_same_album_gets_a_fresh_sheet_too(self):
        c = controller(150.)
        self.made(c)
        self.change(c, cover="blue", title="Track two")
        render(c)
        street = poster_wall._street(c)
        street.coming[1].result()
        render(c)
        self.assertIsNotNone(street.before)

    def test_a_cover_that_comes_late_is_waited_for(self):
        c = controller(150.)
        self.made(c)
        self.change(c, cover=None)
        render(c)
        street = poster_wall._street(c)
        self.assertIsNone(street.coming)
        c.track = replace(c.track, artwork=original_art(COVERS["neon"]))
        render(c)
        self.assertIsNotNone(street.coming)
        # And one that never comes does not leave the last song's poster up.
        self.change(c, cover=None, title="No cover")
        street.coming[1].result()
        render(c)
        self.clock.now += poster_wall.WAIT + .1
        render(c)
        self.assertEqual(street.song.key[0], "No cover")

    def test_paused_or_with_reduced_motion_the_new_poster_is_simply_there(self):
        for still in ({"playing": False}, {"reduced": True}):
            with self.subTest(**still):
                c = controller(**still)
                render(c)
                self.change(c)
                first = digest(render(c))
                self.assertIsNone(poster_wall._street(c).before)
                self.clock.now += 5.
                self.assertEqual(first, digest(render(c)))

    def test_what_was_heard_is_kept_short_and_keeps_the_first(self):
        for i in range(30):
            poster_wall.heard(Track(f"Song {i}", "a", "b", connected=True, artwork=b"x"))
        self.assertEqual(len(poster_wall._HEARD), poster_wall.KEPT + 1)
        self.assertEqual(poster_wall._HEARD[0][0][0], "Song 0")
        self.assertEqual(poster_wall._HEARD[-1][0][0], "Song 29")
        poster_wall.heard(Track("Nobody", connected=False))
        self.assertEqual(poster_wall._HEARD[-1][0][0], "Song 29")


class LightTests(PosterWallCase):
    def test_words_and_credits_stay_readable_with_every_cover(self):
        # White needs a background of relative luminance .183 or less for 4.5:1.
        weights = np.array([.2126, .7152, .0722], np.float32)
        for width, height in ((960, 640), (1536, 864)):
            layout = extra_scene_layout("poster_wall", width, height)
            regions = {"words": layout["canvas"], "credits": layout["song"].united(layout["album"])}
            for cover in COVERS:
                values = pixels(render(controller(150., cover=cover, playing=False), width, height))
                linear = np.where(values <= .04045, values / 12.92, ((values + .055) / 1.055) ** 2.4) @ weights
                for name, r in regions.items():
                    with self.subTest(cover=cover, region=name, size=(width, height)):
                        part = linear[r.top() + 4:r.bottom(), r.left() + 6:r.right()]
                        self.assertLessEqual(float(np.percentile(part, 98)), .10)

    def test_nothing_flashes_while_a_song_goes_up(self):
        c = controller(150., cover="black")
        self.made(c, width=480, height=400)
        c.track = replace(c.track, title="Next", artwork=original_art(COVERS["white"]))
        render(c, 480, 400)
        poster_wall._street(c).coming[1].result()
        light = []
        for _ in range(150):
            light.append(float(pixels(render(c, 480, 400)).mean()))
            self.clock.now += 1 / 30
        self.assertLess(max(abs(b - a) for a, b in zip(light, light[1:])), .02)

    def test_a_small_preview_is_right_the_first_time(self):
        c = controller(100.)
        first = render(c, 480, 300)
        self.assertGreater(float(pixels(first).mean()), .08)
        self.assertEqual(digest(first), digest(render(c, 480, 300)))

    def test_a_room_is_dark_until_its_wall_is_ready_and_then_the_lamp_comes_on(self):
        c = controller(100.)
        dark = float(pixels(render(c)).mean())
        self.assertLess(dark, .06)
        self.assertGreater(float(pixels(self.made(c)).mean()), dark + .05)

    def test_any_size_draws_and_leaves_the_painter_as_it_was(self):
        c = controller(playing=False)
        for width, height in ((1, 1), (40, 20), (420, 180), (900, 1400), (2560, 1080)):
            with self.subTest(size=(width, height)):
                self.assertFalse(render(c, width, height).isNull())
        image = QImage(500, 320, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.black)
        p = QPainter(image)
        p.scale(.5, .5)
        before = p.transform()
        try:
            self.assertTrue(paint_extra_scene(p, 1000, 625, c, "poster_wall", 3.))
            self.assertEqual((p.transform(), p.opacity(), p.compositionMode()),
                             (before, 1., QPainter.CompositionMode.CompositionMode_SourceOver))
        finally:
            p.end()

    def test_few_walls_and_sheets_are_kept(self):
        for i in range(9):
            render(controller(title=f"Song {i}", playing=False), 480, 400)
        self.assertLessEqual(len(poster_wall._STREETS), 5)
        self.assertLessEqual(len(poster_wall.PRESS.kept), poster_wall.PRESS.limit)


if __name__ == "__main__":
    unittest.main()
