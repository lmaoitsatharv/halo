"""Phone: words in pieces of a phone's screen. Timing, order, what fits where, contrast, and what is shown when."""
import math
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from halo import phone_lyrics as phone
from halo.film import luminance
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
    timed(2, "Paper on the table, light in the room"),
    timed(5, "You were always leaving early"),
    timed(7.4, "I kept your name in a magazine and read it by the door", .22),
    timed(11, "Now every window knows your name"),
    LyricLine(13.2, ""),
    timed(19, "Hold on", .6),
    timed(21.5, "Never been, never seen, never mean to let it go, look", .125),
    timed(22.6, "One more time around the block and up the stairs we go", .125),
    LyricLine(26, ""),
)
ODD = (LyricLine(1, "夜の光が静かに落ちて"), LyricLine(4, "يا نور عيني يا حبيبي"), LyricLine(7, "a" * 2000), LyricLine(9, "落" * 240),
       LyricLine(11, "🔥"), LyricLine(13, "(...) !!"), LyricLine(15, "forever-and-ever-and-ever " * 12), LyricLine(20, ""))


class Player(QObject):
    trackChanged = Signal()
    lyricsChanged = Signal()
    settingChanged = Signal()

    def __init__(self, lines=SONG, title="Signal", artist="The Late Ferry", reduced=False):
        super().__init__()
        self.lyrics, self.track = Lyrics(list(lines)), Track(title, artist, "Night Ferry", 40, 0, True, True)
        self.halo_primary = self.primary = QColor("#2f7bff")
        self.halo_secondary = self.secondary = QColor("#ff5fb0")
        self.lyric_style, self.reduced_motion, self.generation, self.offset, self.seeks = "lyric_phone", reduced, 1, 0, []
        self.position = self.motion_time = self.pulse = 0.

    def seek(self, position):
        self.seeks.append(position)


class Screen:
    def __init__(self, player=None, size=(960, 540), mode="immersive"):
        self.player, self.size = player or Player(), size
        self.canvas = LyricCanvas(self.player, mode)
        self.canvas.scene_mode = "lyrics"
        self.canvas.resize(*size)
        self.canvas.set_full_bleed(mode != "floating")

    def at(self, seconds):
        self.player.position = seconds
        self.player.motion_time = 0. if self.player.reduced_motion else 100. + seconds
        image = QImage(*self.size, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        p = QPainter(image)
        self.canvas.paint_onto(p)
        p.end()
        return image

    @property
    def stage(self):
        return self.canvas._film[1]

    @property
    def column(self):
        if getattr(self.canvas, "_film", None) is None:
            self.at(0.)
        return self.stage.column


def contrast(a, b):
    light, dark = sorted((luminance(QColor(a)), luminance(QColor(b))), reverse=True)
    return (light + .05) / (dark + .05)


class PhoneTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ensure_system_fonts()
        cls.screen = Screen()
        cls.column = cls.screen.column

    def sung(self, column=None):
        return [piece for piece in column or self.column if piece.line >= 0]

    def test_every_word_is_shown_once_and_in_order(self):
        said = " ".join(word.text for piece in self.sung() for word in piece.words)
        self.assertEqual(said.split(), " ".join(line.text for line in SONG).split())

    def test_a_word_stands_on_its_line_when_it_is_sung(self):
        spoken = [word.begin for verse in self.screen.stage.script.verses for word in verse.words]
        for word, begin in zip((word for piece in self.sung() for word in piece.words), spoken):
            self.assertLessEqual(word.moment, begin - .09)
            self.assertGreater(phone.sprung(begin - word.moment, phone.WORD), .75)

    def test_pieces_take_turns_even_when_lines_overlap(self):
        for before, after in zip(self.column, self.column[1:]):
            self.assertGreaterEqual(after.start - before.start, .2 - 1e-6)
            self.assertEqual(before.leaves, after.start)
            self.assertLessEqual(before.end, before.leaves)
            self.assertGreater(before.end, before.start)
            self.assertGreaterEqual(after.top - (before.top + before.high), phone.GAP)

    def test_the_pieces_come_in_the_order_of_the_clip(self):
        lines = [timed(1 + i, "so it", .3) for i in range(16)]
        kinds = [piece.kind for piece in self.sung(Screen(Player(lines)).column)]
        self.assertEqual(kinds, [kind for kind, _ in phone.ORDER])

    def test_words_fit_inside_their_piece(self):
        for lines in (SONG, ODD):
            for piece in self.sung(Screen(Player(lines)).column):
                for word in piece.words:
                    self.assertGreaterEqual(word.x, 0)
                    self.assertLessEqual(word.x + word.wide, piece.wide + 1)
                    self.assertLess(word.y, piece.high)
                self.assertGreaterEqual(piece.x, phone.LEFT - 1)
                self.assertLessEqual(piece.x + piece.wide, phone.RIGHT + 1)
                self.assertLessEqual(piece.high, phone.FOOT - phone.TOP)

    def test_right_to_left_words_are_mirrored(self):
        piece = next(piece for piece in self.sung(Screen(Player(ODD)).column) if "نور" in [w.text for w in piece.words])
        places = [word.x for word in piece.words]
        self.assertEqual(places, sorted(places, reverse=True))

    def test_lettering_can_be_read(self):
        for ground in (phone.PANEL, phone.DARK, phone.BLUE):
            self.assertGreaterEqual(contrast(phone.WHITE, ground), 4.2 if ground == phone.BLUE else 7)
        for step in (0, .5, 1.):
            cloth = phone._clouds(step, 200)
            for x in range(14, 170, 12):
                self.assertGreaterEqual(contrast(phone.SLATE, cloth.pixelColor(x, 72)), 4.5)

    def test_a_spring_lands_where_it_should(self):
        for spring in (phone.SCROLL, phone.GROW, phone.WORD, phone.WORD_GROW, phone.POP):
            self.assertEqual(phone.sprung(0, spring), 0)
            self.assertGreater(max(phone.sprung(k / 100, spring) for k in range(100)), 1.02)
            self.assertAlmostEqual(phone.sprung(3, spring), 1, places=3)

    def test_the_column_moves_without_a_jump(self):
        stage, before = self.screen.stage, None
        for k in range(0, 27 * 60):
            place = stage._scroll(k / 60, False)[0]
            if before is not None:
                self.assertLess(abs(place - before), 110, k / 60)
            before = place

    def test_a_long_wait_gets_a_timer_that_runs_to_the_next_line(self):
        wait = next(piece for piece in self.column if piece.icons[0][1] == "music")
        self.assertEqual((wait.kind, wait.line), ("timer", -1))
        self.assertAlmostEqual(wait.end, 19 - phone.AHEAD, places=3)

    def test_a_seek_shows_what_playing_there_shows(self):
        played, sought = Screen(), Screen()
        for k in range(30):
            shown = played.at(8.5 + k / 30)
        self.assertEqual(shown, (sought.at(2.), sought.at(8.5 + 29 / 30))[1])

    def test_reduced_motion_holds_still(self):
        still = Screen(Player(reduced=True))
        still.at(5.5)
        piece = next(piece for piece in still.column if piece.kind != "timer" and piece.end - piece.words[-1].moment > .35)
        moment = piece.words[-1].moment
        self.assertEqual(still.at(moment + .02), still.at(moment + .3))

    def test_a_click_seeks_to_the_line_that_is_shown(self):
        self.screen.at(5.9)
        self.assertIn(2, [line for _, line in self.screen.canvas._hit_rows])

    def test_the_desktop_keeps_its_background(self):
        image = Screen(size=(1000, 220), mode="floating").at(2.9)
        self.assertEqual(image.pixelColor(4, 110).alpha(), 0)
        self.assertGreater(max(image.pixelColor(x, 110).alpha() for x in range(200, 800, 5)), 200)

    def test_awkward_songs_and_sizes(self):
        for lines, title, artist in ((ODD, "", ""), ((), "Signal", ""), (SONG, "word " * 90, "name " * 60)):
            for size in ((640, 430), (420, 180), (40, 20), (1, 1)):
                screen = Screen(Player(lines, title, artist), size)
                for moment in (0., .3, 1.2, 4.1, 7.2, 9.4, 11.1, 16., 25., math.pi * 20):
                    screen.at(moment)

    def test_every_symbol_can_be_drawn(self):
        from halo.symbol_lexicon import KINDS
        for kind in (*KINDS, "user-round", "unknown"):
            image = phone._symbol(kind, 32, QColor("#ffffff"))
            self.assertTrue(any(image.pixelColor(x, y).alpha() > 80 for x in range(0, 32, 2) for y in range(0, 32, 2)), kind)


if __name__ == "__main__":
    unittest.main()
