"""Gallery: the walk through the song, the pictures made from its cover, and the room they hang in."""
import hashlib
import time
from types import SimpleNamespace
import unittest

import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from halo import exhibition
from halo.models import LyricLine, LyricWord, Track
from halo.scene_extras import extra_scene_layout, paint_extra_scene
from halo.scene_rooms import OWN_BACKDROP

from test_rooms import original_art

SONG = [LyricLine(2, "one", end=5.), LyricLine(6, "two", end=9.), LyricLine(10, "three", end=13.), LyricLine(14, ""),
        LyricLine(20, "four", end=23.), LyricLine(24, "five", end=27.), LyricLine(28, "six", end=31.),
        LyricLine(32, "seven", end=35.), LyricLine(36, "eight", end=39.), LyricLine(40, "nine", end=43.)]
COVERS = {"blue": ("#365c9a", "#dd8f9f", "#e6cb79"), "pale": ("#f4efe6", "#ffffff", "#e9dcc4"),
          "white": ("#ffffff", "#ffffff", "#ffffff"), "black": ("#050506", "#0c0c10", "#141418"),
          "neon": ("#ffef00", "#ff00c8", "#00fff0")}


def controller(position=16., cover="blue", lines=SONG, reduced=False, playing=True, pulse=0., colours=("#f28c5c", "#4b7bd8")):
    art = original_art(COVERS[cover]) if cover else b""
    return SimpleNamespace(track=Track("Room", "Halo tests", "Colour study", 90, position, playing, True, art),
                           primary=QColor("#b8dcd3"), secondary=QColor("#a6a4df"), lyrics=SimpleNamespace(lines=lines),
                           halo_primary=QColor(colours[0]), halo_secondary=QColor(colours[1]),
                           reduced_motion=reduced, motion_time=12., position=position, pulse=pulse)


def render(c, width=1000, height=625, phase=12., backdrop=False, under="#0c1018"):
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor(under))
    p = QPainter(image)
    try:
        assert paint_extra_scene(p, width, height, c, "scene_gallery", phase, backdrop)
    finally:
        p.end()
    return image


def pixels(image):
    rows = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine() // 4, 4)
    return rows[:, :image.width(), 2::-1].astype(np.float32) / 255.


def digest(image):
    return hashlib.sha256(bytes(image.constBits())).hexdigest()


class WalkTests(unittest.TestCase):
    def test_you_walk_on_while_the_song_takes_a_breath_and_have_arrived_when_it_goes_on(self):
        self.assertEqual(exhibition.walked(SONG, 13.), 0.)
        self.assertEqual(exhibition.walked(SONG, 20.), 1.)
        self.assertTrue(0. < exhibition.walked(SONG, 18.5) < 1.)

    def test_a_song_that_never_stops_still_moves_on_but_not_often(self):
        lines = [LyricLine(i * 2., "words", end=i * 2. + 1.9) for i in range(60)]
        moments = exhibition.stops(lines)
        self.assertGreaterEqual(len(moments), 4)
        self.assertGreaterEqual(min(b - a for a, b in zip([0., *moments], moments)), exhibition.STAY)

    def test_the_walk_only_goes_forward_and_never_jumps(self):
        for lines in (SONG, ()):
            steps = [exhibition.walked(lines, i / 30) for i in range(1500)]
            moves = [b - a for a, b in zip(steps, steps[1:])]
            self.assertGreaterEqual(min(moves), 0.)
            self.assertLess(max(moves), .05)
            self.assertGreaterEqual(steps[-1], 2.)

    def test_the_words_of_a_line_count_as_its_end(self):
        lines = [LyricLine(2, "one word", words=(LyricWord("one ", 2., 9.), LyricWord("word", 9., 14.)), end=None),
                 LyricLine(20, "two")]
        self.assertTrue(exhibition.stops(lines)[0] >= 9.)


class PictureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_every_picture_is_its_own_and_made_of_the_cover(self):
        made = {}
        for cover in ("blue", "neon"):
            c = controller(cover=cover)
            render(c)
            works = exhibition._hanging(c).works
            made[cover] = {name: digest(works.get(name).image) for name in set(exhibition.SHOW)}
            self.assertEqual(len(set(made[cover].values())), 5)
        for name in made["blue"]:
            self.assertNotEqual(made["blue"][name], made["neon"][name], name)

    def test_the_cover_itself_opens_the_show_and_keeps_coming_back(self):
        self.assertEqual(exhibition.SHOW[0], "cover")
        self.assertGreaterEqual(exhibition.SHOW.count("cover"), 2)

    def test_a_song_without_a_cover_or_with_a_broken_one_gets_its_colours(self):
        c = controller(cover=None)
        plain = render(c)
        c.track.artwork = b"not an image"
        self.assertEqual(digest(plain), digest(render(c)))
        self.assertGreater(float(pixels(plain)[100:350, 60:300].std()), .05)

    def test_few_covers_are_kept(self):
        for i in range(8):
            c = controller(cover=None, colours=(QColor(20 * i, 90, 120).name(), "#4b7bd8"))
            render(c)
        self.assertLessEqual(len(exhibition._KEPT), 4)


class GalleryRoomTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_picture_hangs_where_the_layout_says(self):
        for width, height in ((960, 640), (1536, 864), (2560, 1080)):
            place = extra_scene_layout("scene_gallery", width, height)["cover"]
            view = exhibition.View(width, height, QRectF(place), 3.)
            corners = view.quad(0., off=view.size * exhibition.THICK)
            with self.subTest(size=(width, height)):
                self.assertAlmostEqual((corners[0].x() + corners[3].x()) / 2, place.left(), delta=6)
                self.assertAlmostEqual((corners[1].x() + corners[2].x()) / 2, place.left() + place.width(), delta=6)
                self.assertGreater(place.width(), .30 * min(width, height * 1.5))

    def test_a_seek_shows_the_same_picture_as_playing_there(self):
        c = controller(18.5)
        there = digest(render(c))
        for position in (3., 42.):
            c.position = position
            render(c)
        c.position = 18.5
        self.assertEqual(there, digest(render(c)))

    def test_reduced_motion_stays_with_the_cover_and_holds_still(self):
        still = digest(render(controller(3., reduced=True), phase=1.))
        self.assertEqual(still, digest(render(controller(41., reduced=True), phase=50.)))

    def test_words_and_credits_stay_readable_with_every_cover_all_the_way(self):
        # White needs a background of relative luminance .183 or less for 4.5:1.
        layout = extra_scene_layout("scene_gallery", 1000, 625)
        words, credits = layout["canvas"], layout["song"].united(layout["album"])
        weights = np.array([.2126, .7152, .0722], np.float32)
        for cover in COVERS:
            c = controller(cover=cover, pulse=.9)
            for position in (3., 20., 32., 33.):
                c.position = position
                values = pixels(render(c))
                linear = np.where(values <= .04045, values / 12.92, ((values + .055) / 1.055) ** 2.4) @ weights
                for name, r in (("words", words), ("credits", credits)):
                    with self.subTest(cover=cover, position=position, region=name):
                        part = linear[r.top() + 6:r.bottom(), r.left() + 10:r.right()]
                        self.assertLessEqual(float(np.percentile(part, 97)), .183)

    def test_only_the_picture_you_stand_at_is_fully_lit(self):
        c = controller(3.)
        render(c)
        picture = exhibition._hanging(c).works.get("cover")
        self.assertEqual(exhibition._level(0., picture), 1.)
        levels = [exhibition._level(place / 10, picture) for place in range(0, 50)]
        self.assertEqual(levels, sorted(levels, reverse=True))
        self.assertLessEqual(exhibition._level(1., picture), exhibition.DIM[0])

    def test_your_own_background_shows_as_the_wall(self):
        self.assertNotIn("scene_gallery", OWN_BACKDROP)
        c = controller(3.)
        red, blue = (pixels(render(c, backdrop=True, under=under)) for under in ("#c02020", "#2030c0"))
        self.assertGreater(float((red - blue)[..., 0].mean()), .1)
        covered = pixels(render(c, under="#c02020"))
        self.assertLess(float(np.abs(covered - pixels(render(c, under="#2030c0"))).max()), .02)

    def test_a_new_songs_pictures_go_up_together_and_their_lights_come_on(self):
        c = controller(3., cover="blue")
        render(c)
        hanging = exhibition._hanging(c)
        old = hanging.works
        c.track.artwork = original_art(("#103a20", "#e0e060", "#ff4040"))
        self.assertIs(hanging.look(c)[0], old)
        until = time.monotonic() + 8.
        while hanging.look(c)[0] is old and time.monotonic() < until:
            time.sleep(.01)
        works, level = hanging.look(c)
        self.assertIsNot(works, old)
        self.assertTrue(works.ready())
        self.assertLess(level, .5)

    def test_nothing_flashes_while_you_walk(self):
        c = controller(16.)
        light = []
        for i in range(120):
            c.position = 16. + i / 30
            light.append(float(pixels(render(c, 320, 200)).mean()))
        self.assertLess(max(abs(b - a) for a, b in zip(light, light[1:])), .012)

    def test_any_size_draws_and_leaves_the_painter_as_it_was(self):
        c = controller(18.5)
        for width, height in ((1, 1), (40, 20), (420, 180), (900, 1400), (2560, 1080)):
            with self.subTest(size=(width, height)):
                self.assertFalse(render(c, width, height).isNull())
        image = QImage(500, 320, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.black)
        p = QPainter(image)
        p.scale(.5, .5)
        before = p.transform()
        try:
            self.assertTrue(paint_extra_scene(p, 1000, 625, c, "scene_gallery", 3.))
            self.assertEqual((p.transform(), p.opacity(), p.compositionMode()),
                             (before, 1., QPainter.CompositionMode.CompositionMode_SourceOver))
        finally:
            p.end()

    def test_a_position_that_is_not_a_number_yet_does_no_harm(self):
        c = controller()
        c.position = None
        self.assertFalse(render(c).isNull())


if __name__ == "__main__":
    unittest.main()
