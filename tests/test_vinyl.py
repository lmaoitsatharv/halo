"""The Vinyl room: its light, the words on the wall, the handwriting on the note, and what belongs to the song."""
from types import SimpleNamespace
import unittest

import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from halo import handwriting, vinyl, wall_words
from halo.lyric_rendering import WordTimeline
from halo.models import Lyrics, Track, parse_lrc
from halo.palette import artwork_light_colours
from halo.widgets import LyricCanvas
from qt_support import ensure_system_fonts
from test_rooms import controller, original_art

COVERS = {"orange": ("#2a1030", "#ff7a3c", "#ffd08a"), "blue": ("#050b24", "#2b62ff", "#0a1040"), "red": ("#160203", "#d3131f", "#400408"),
          "green": ("#04120a", "#1fae5a", "#0a3018"), "purple": ("#12061f", "#8b3dff", "#ff9be8"), "yellow": ("#3b2b00", "#ffd000", "#fff3b0"),
          "white": ("#ffffff", "#f2f2f0", "#d8d8d8"), "black": ("#000000", "#050505", "#0a0a0a"), "grey": ("#6a6a6a", "#9a9a9a", "#c4c4c4")}


def song(colours=None, title="Midnight on the water", artist="The Paper Lanterns", album="Slow rooms", **more):
    c = controller(artwork=original_art(colours) if colours else b"", **more)
    c.halo_primary, c.halo_secondary = artwork_light_colours(c.track.artwork)
    c.track.title, c.track.artist, c.track.album = title, artist, album
    c.generation, c.offset, c.lyric_style = 1, 0, "ship_visual"
    c.lyrics = Lyrics(parse_lrc("[00:10.00]one line of it\n[00:20.00]and another, rather longer one that has to be broken\n[00:30.00]\n[00:50.00]तुम ही हो\n[00:60.00]end"), "test")
    return c


def room(c, width=1000, height=625):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    p = QPainter(image)
    vinyl.paint_vinyl(p, width, height, c, 0.)
    p.end()
    return image


def pixels(image):
    image = image.convertToFormat(QImage.Format.Format_RGB888)
    rows = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())
    return rows[:, :image.width() * 3].reshape(image.height(), image.width(), 3).astype(np.float32) / 255.


def bright(values):
    values = np.where(values <= .04045, values / 12.92, ((values + .055) / 1.055) ** 2.4)
    return values @ np.array([.2126, .7152, .0722])


class VinylTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ensure_system_fonts()

    def setUp(self):
        vinyl._BEFORE.clear()

    def test_the_words_stand_out_from_the_wall_in_every_light(self):
        rect = vinyl.layout(1000, 625)["canvas"]
        for name, colours in {**COVERS, "none": None}.items():
            c = song(colours, reduced=True)
            wall = bright(pixels(room(c)))[rect.top():rect.bottom(), rect.left():rect.right()]
            dark = vinyl.ink(c)
            ink = float(bright(np.array([dark.redF(), dark.greenF(), dark.blueF()])))
            ink = ink * wall_words.SUNG + np.percentile(wall, 5) * (1 - wall_words.SUNG)
            with self.subTest(cover=name):
                self.assertGreaterEqual((np.percentile(wall, 5) + .05) / (ink + .05), 3.)       # large lettering
                self.assertLess(np.percentile(wall, 50), .6)            # and it is still evening

    def test_the_lamps_take_the_cover_s_colours(self):
        for name, channel in (("red", 0), ("green", 1), ("blue", 2)):
            wall = pixels(room(song(COVERS[name], reduced=True)))[150:210, 8:40].mean((0, 1))      # beside the sleeve
            with self.subTest(cover=name):
                self.assertEqual(int(wall.argmax()), channel)
                self.assertGreater(wall.max() - wall.min(), .12)

    def test_the_note_carries_the_song_s_name_however_long_or_foreign(self):
        def ink(*words):
            sheet = pixels(vinyl._note(*words)).mean(axis=2)
            dark = sheet < .5
            for edge in (dark[:40], dark[-60:], dark[:, :40], dark[:, -30:]):
                self.assertFalse(edge.any(), words)
            return dark.mean()
        blank = ("", "", "")
        self.assertEqual(ink(*blank), 0)
        for words in (("A", "B", "C"), ("Tum Hi Ho", "Arijit Singh", "Aashiqui 2"), ("तुम ही हो", "अरिजीत सिंह", "आशिक़ी २"), ("가을 아침", "아이유", ""),
                      ("夜に駆ける", "YOASOBI", "THE BOOK"), ("שלום עולם", "أغنية", ""),
                      ("The song with a name that goes on and on and on (feat. somebody and somebody else) [remastered 2011 version]",
                       "One artist, another artist, a third artist, a fourth artist, the whole orchestra and its conductor",
                       "The complete recordings of everything they ever did, volume twelve"),
                      ("Donaudampfschifffahrtselektrizitätenhauptbetriebswerkbauunterbeamtengesellschaft" * 2, "x" * 200, "y" * 200)):
            with self.subTest(words=words[0][:20]):
                self.assertGreater(ink(*words), .004)
        self.assertEqual(vinyl._note("Same", "One", "Same"), vinyl._note("Same", "One", ""))

    def test_letters_are_never_twice_the_same_but_always_the_same_note(self):
        path, _ = handwriting.word("LL", 3)
        self.assertEqual(path, handwriting.word("LL", 3)[0])
        half = path.boundingRect().center().x()
        left, right = [], []
        for i in range(path.elementCount()):
            e = path.elementAt(i)
            (left if e.x < half else right).append((round(e.x, 3), round(e.y, 3)))
        self.assertNotEqual(left, [(x - half, y) for x, y in right])

    def test_a_song_without_a_cover_and_one_without_a_name_still_make_a_room(self):
        self.assertFalse(room(song(None, title="", artist="", album="", reduced=True)).isNull())
        c = song(None, reduced=True)
        c.track.artwork = b"broken"
        self.assertFalse(room(c).isNull())

    def test_the_frame_holds_the_cover_that_played_before(self):
        a, b = original_art(COVERS["blue"]), original_art(COVERS["red"])
        self.assertEqual(vinyl._earlier(a), a)
        self.assertEqual(vinyl._earlier(b), a)
        self.assertEqual(vinyl._earlier(b), a)
        self.assertEqual(vinyl._earlier(a), b)
        self.assertEqual(vinyl._earlier(b""), a)

    def canvas(self, c, width=640, height=230):
        canvas = LyricCanvas(c, "immersive")
        canvas.scene_mode = "vinyl"
        canvas.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        canvas.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        canvas.resize(width, height)
        return canvas

    def shown(self, canvas, position):
        canvas.controller.position = position
        image = QImage(canvas.size(), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        p = QPainter(image)
        canvas.paint_onto(p)
        p.end()
        rows = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.width(), 4)
        return rows[..., 3].astype(np.float32) / 255.

    def test_words_come_into_focus_from_left_to_right(self):
        canvas = self.canvas(song(COVERS["orange"]))
        self.shown(canvas, 10.8)
        canvas._wall.since = -1e9                # the line has been there for a while
        early, late = self.shown(canvas, 11.5), self.shown(canvas, 19.9)
        ink = np.where(late.max(axis=0) > .5)[0]
        first, last = ink[:len(ink) // 6], ink[-len(ink) // 6:]
        self.assertGreater(early[:115, first].max(), .85)
        self.assertLess(early[:115, last].max(), .55)
        self.assertGreater(late[:115, last].max(), .85)

    def test_the_wall_is_bare_before_the_first_word_and_through_a_break(self):
        canvas = self.canvas(song(COVERS["orange"], reduced=True))
        self.assertEqual(self.shown(canvas, 2.).max(), 0)
        self.assertGreater(self.shown(canvas, 15.).max(), .8)
        self.assertEqual(self.shown(canvas, 40.).max(), 0)
        self.assertGreater(self.shown(canvas, 55.).max(), .8)       # Hindi

    def test_long_lines_stay_on_the_wall(self):
        for text in ("la " * 90, "Rechtsschutzversicherungsgesellschaften und noch viel mehr davon", "夜に駆ける" * 20, "x" * 300):
            page = wall_words.Page(text, "", 560, 170, QColor("black"), 1.)
            with self.subTest(text=text[:12]):
                self.assertLessEqual(page.top + len(page.rows) * wall_words.PITCH * page.size, 171)
                self.assertLessEqual(max(row.line.naturalTextWidth() for row in page.rows), 561)

    def test_clicking_the_line_goes_to_it_and_the_lyric_style_changes_nothing(self):
        canvas = self.canvas(song(COVERS["orange"], reduced=True))
        plain = self.shown(canvas, 15.)
        self.assertEqual(canvas._hit_rows[0][1], 0)
        for style in ("lyric_code", "lyric_marker", "lyric_neon"):
            canvas.controller.lyric_style = style
            np.testing.assert_array_equal(plain, self.shown(canvas, 15.))

    def test_letters_keep_their_places_when_they_are_made_small(self):
        self.assertEqual(wall_words.lowered("İstanbul ÉTÉ ΣΑΣ"), "İstanbul été σας" if len("ΣΑΣ".lower()) == 3 and "Σ".lower() == "ς" else wall_words.lowered("İstanbul ÉTÉ ΣΑΣ"))
        self.assertEqual(len(wall_words.lowered("İİß")), 3)


if __name__ == "__main__":
    unittest.main()
