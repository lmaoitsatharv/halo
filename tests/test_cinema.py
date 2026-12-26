"""Cinema: the lyrics fill the window, and the controls, the credits and the shade come and go together."""
import time
import unittest

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QGraphicsDropShadowEffect

import halo.immersive as immersive
from halo.film import luminance
from halo.immersive import Immersive
from halo.lyric_rendering import LYRIC_STYLES
from halo.models import Lyrics
from qt_support import ensure_system_fonts
from test_film import RoomController

SIZES = ((800, 580), (960, 640), (1100, 700), (1280, 720), (1536, 864), (1920, 1080), (2560, 1080))
SONGS = (("#2f7bff", "#ff5fb0"), ("#d92b2b", "#7a1010"), ("#f5e9a0", "#f0d8c0"), ("#808080", "#606060"), ("#1a2bd0", "#101a60"))


class CinemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ensure_system_fonts()

    def room(self, style="ship_visual", size=(1280, 720), name="cinema", **changes):
        c = RoomController(name, style)
        for key, value in changes.items():
            setattr(c, key, value)
        window = Immersive(c)
        window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        window.resize(*size)
        window.show()
        self.app.processEvents()
        window._page, window._page_at = 1., time.monotonic()
        self.addCleanup(window.close)
        return window

    def controls(self, window, level):
        for animation, effect in zip(window.chrome_animations, window.chrome_effects):
            animation.stop()
            effect.setOpacity(level)

    def picture(self, window, level):
        self.controls(window, level)
        image = window.grab().toImage()
        image.setDevicePixelRatio(1.)
        return image

    def test_every_style_has_the_whole_window(self):
        for style, *_ in LYRIC_STYLES:
            window = self.room(style)
            self.assertEqual(window.canvas.geometry(), window.rect(), style)
            self.assertTrue(window.canvas.full_bleed and window.canvas.in_room, style)
            self.assertFalse(self.picture(window, 1.).isNull())

    def test_the_words_are_drawn_once(self):
        window = self.room()
        calls = []
        paint = window.canvas.paint_onto
        window.canvas.paint_onto = lambda p: (calls.append(1), paint(p))
        self.picture(window, 0.)
        self.assertEqual(len(calls), 1)

    def test_the_credits_go_with_the_controls_and_come_back(self):
        window = self.room()
        credits = window.cover, window.title, window.artist, window.album
        for level in (0., .5, 1.):
            self.controls(window, level)
            self.assertEqual([round(widget.graphicsEffect().opacity(), 3) for widget in credits], [level] * 4)
        self.controls(window, 0.)
        window.controller.set("immersive_mode", "studio")
        self.assertIsInstance(window.cover.graphicsEffect(), QGraphicsDropShadowEffect)
        self.assertIsNone(window.title.graphicsEffect())
        window.controller.set("immersive_mode", "cinema")
        self.assertEqual(len(window.credit_effects), 4)

    def test_leaving_cinema_gives_the_handset_back(self):
        window = self.room()
        self.assertIsNotNone(window.player.tone)
        self.assertLess(window.player.height(), 84)
        window.controller.set("immersive_mode", "studio")
        self.assertEqual(window.player.height(), 84)
        self.assertEqual((window.play.width(), window.next.width()), (54, 42))
        self.assertIsNone(window.player.tone)
        self.assertIsNone(window.menu_button.tone)
        self.assertIsNone(window.play.light)

    def test_the_bar_takes_the_colour_of_each_song(self):
        window = self.room()
        window.controller.halo_primary, window.controller.halo_secondary = QColor("#d92b2b"), QColor("#7a1010")
        window.tick()
        red = QColor(window.player.tone)
        window.controller.halo_primary, window.controller.halo_secondary = QColor("#2f7bff"), QColor("#10307a")
        window.tick()
        blue = QColor(window.player.tone)
        self.assertGreater(red.red(), red.blue())
        self.assertGreater(blue.blue(), blue.red())

    def test_the_bar_and_the_credits_keep_apart_and_low(self):
        for size in SIZES:
            window = self.room(size=size)
            bar = window.player.geometry()
            for widget in (window.cover, window.title, window.artist, window.album):
                self.assertFalse(bar.intersects(widget.geometry()), size)
                self.assertTrue(window.rect().contains(widget.geometry()), size)
            self.assertTrue(window.rect().contains(bar), size)
            self.assertGreater(bar.top(), window.height() * .8, size)
            self.assertGreater(window.progress.width(), 100, size)

    def test_the_edge_light_stays_out_of_cinema_only(self):
        painted = []
        original = immersive.paint_edge_glow
        immersive.paint_edge_glow = lambda *args: painted.append(1)
        self.addCleanup(setattr, immersive, "paint_edge_glow", original)
        window = self.room(glow=True, intensity=100)
        self.picture(window, 0.)
        self.assertEqual(painted, [])
        self.assertNotIn("Lighting", [entry.text for entry in window.menu_entries()])
        window.controller.set("immersive_mode", "studio")
        self.picture(window, 0.)
        self.assertTrue(painted)
        self.assertIn("Lighting", [entry.text for entry in window.menu_entries()])

    def test_nothing_covers_the_line_being_sung_while_the_controls_show(self):
        window = self.room("lyric_strata", glow=False)
        bare, shown = self.picture(window, 0.), self.picture(window, 1.)
        # In the picture's own pixels, which are more than the window's on a scaled screen.
        for y in range(round(bare.height() * .2), round(bare.height() * .7), 20):
            for x in range(0, bare.width(), 40):
                self.assertEqual(bare.pixelColor(x, y).name(), shown.pixelColor(x, y).name(), (x, y))

    def test_words_stand_out_from_the_room_in_every_kind_of_song(self):
        from halo.palette import readable_accent
        from halo.widgets import _WhiterWords
        for first, second in SONGS:
            a, b = QColor(first), QColor(second)
            words = readable_accent(a, b)
            window = self.room(glow=False, pulse=1., halo_primary=a, halo_secondary=b, primary=words,
                               secondary=readable_accent(b, a))
            words = _WhiterWords(window.controller, "cinema").primary
            window.canvas.paint_onto = lambda p: None
            image = self.picture(window, 0.)
            brightest = max(luminance(image.pixelColor(x, y)) for x in range(0, image.width(), 40)
                            for y in range(0, image.height(), 40))
            self.assertGreaterEqual((luminance(words) + .05) / (brightest + .05), 4.5, (first, second))

    def test_no_words_leaves_the_room_and_its_controls(self):
        window = self.room("lyric_strata")
        window.controller.lyrics = Lyrics([])
        window._page = 0.
        self.assertFalse(self.picture(window, 1.).isNull())


if __name__ == "__main__":
    unittest.main()
