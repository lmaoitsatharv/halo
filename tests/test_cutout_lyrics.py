"""Cutout: paper words laid down in stop motion. Timing, composition, contrast, framing and what is kept."""
import math
import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, QRectF, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QTransform
from PySide6.QtWidgets import QApplication

from halo import cutout_lyrics as cutout
from halo.film import _duet
from halo.models import LyricLine, Lyrics, LyricWord, Track
from halo.widgets import LyricCanvas
from qt_support import ensure_system_fonts


def timed(start, text, pace=.3):
    """A line whose words are sung one after another, `pace` seconds each."""
    parts = text.split(" ")
    words = tuple(LyricWord(part + (" " if i < len(parts) - 1 else ""), start + i * pace, start + (i + 1) * pace)
                  for i, part in enumerate(parts))
    return LyricLine(start, text, words=words, end=start + len(parts) * pace)


SONG = (
    LyricLine(0, ""),
    timed(2, "Paper on the table, light in the room"),
    timed(5, "You were always leaving early"),
    timed(7.4, "I cut your name from a magazine and kept it by the door", .22),
    timed(11, "Now every window knows your name"),
    LyricLine(13.2, ""),
    timed(17, "Hold on", .6),
    timed(18.6, "Never been, never seen, never mean to let it go, look", .125),
    timed(20.3, "One more time around the block and up the stairs we go", .125),
    LyricLine(23, ""),
)
SONGS_COLOURS = (("#2f7bff", "#ff5fb0"), ("#e02020", "#ff7a30"), ("#f4e9a0", "#d8c060"), ("#808080", "#606060"), ("#101080", "#103010"))


class Player(QObject):
    """A controller that is only a clock."""
    trackChanged = Signal()
    lyricsChanged = Signal()
    settingChanged = Signal()

    def __init__(self, lines=SONG, title="Scissors", artist="The Late Ferry", reduced=False, playing=True, colours=SONGS_COLOURS[0]):
        super().__init__()
        self.lyrics, self.track = Lyrics(list(lines)), Track(title, artist, "Night Ferry", 40, 0, playing, True)
        self.halo_primary, self.halo_secondary = self.primary, self.secondary = tuple(QColor(value) for value in colours)
        self.lyric_style, self.reduced_motion, self.generation, self.offset, self.seeks = "lyric_cutout", reduced, 1, 0, []
        self.position = self.motion_time = self.pulse = 0.

    def seek(self, position):
        self.seeks.append(position)


class Table:
    """A canvas with the style on it, painted at chosen moments."""

    def __init__(self, player=None, size=(320, 180), mode="immersive"):
        self.player = player or Player()
        self.canvas = LyricCanvas(self.player, mode)
        self.canvas.scene_mode = "lyrics"
        self.canvas.resize(*size)
        self.canvas.set_full_bleed(mode != "floating")
        self.size = size

    def at(self, seconds):
        self.player.position = seconds
        self.player.motion_time = 0. if self.player.reduced_motion else 100. + seconds
        image = QImage(*self.size, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        p = QPainter(image)
        self.canvas.paint_onto(p)
        p.end()
        return image

    def play(self, start, end, rate=30):
        for k in range(round((end - start) * rate) + 1):
            yield start + k / rate, self.at(start + k / rate)

    @property
    def stage(self):
        return self.canvas._film[1]

    def sheets(self):
        """Every line, laid out."""
        for sheet in self.stage.sheets:
            if sheet.pieces is None:
                self.stage._lay(sheet)
        return self.stage.sheets


class CutoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ensure_system_fonts()
        cls.table = Table()
        cls.table.at(0.)
        cls.sheets = cls.table.sheets()

    def lines(self, table=None):
        stage = (table or self.table).stage
        return [(sheet, stage.takes[sheet.number][0]) for sheet in stage.sheets if sheet.number >= 0]

    def test_a_word_lands_when_it_is_sung(self):
        for sheet, verse in self.lines():
            for piece in sheet.pieces:
                if piece.word < 0:
                    continue
                begin = verse.words[piece.word].begin
                self.assertLessEqual(abs(piece.first / cutout.TWELVES - begin), .05)
                self.assertIsNone(self.table.stage.pose(piece, cutout.held(begin - .06)))
                self.assertIsNotNone(self.table.stage.pose(piece, cutout.held(begin + .05)))

    def test_no_paper_hides_a_letter(self):
        for sheet in self.sheets:
            for j, later in enumerate(sheet.pieces):
                paper = later.place().map(later.scrap.shape)
                for earlier in sheet.pieces[:j]:
                    if earlier.word == later.word:
                        continue
                    self.assertFalse(paper.intersects(cutout.printed(earlier)),
                                     f"{later.scrap.key[:2]} hides {earlier.scrap.key[:2]} in line {sheet.number}")

    def test_a_line_reads_left_to_right_and_down(self):
        for sheet in self.sheets:
            for before, after in zip(sheet.boxes, sheet.boxes[1:]):
                beside = after.center().x() > before.center().x() and after.bottom() > before.top()
                self.assertTrue(beside or after.center().y() > before.center().y())

    def test_right_to_left_lines_are_mirrored(self):
        table = Table(Player((LyricLine(1, "يا نور عيني"), LyricLine(6, ""))))
        table.at(1.)
        boxes = table.sheets()[1].boxes
        for before, after in zip(boxes, boxes[1:]):
            self.assertTrue(after.center().x() < before.center().x() or after.center().y() > before.center().y())

    def test_print_can_be_read_on_its_paper_in_any_colours(self):
        for first, second in SONGS_COLOURS:
            main, other = _duet(QColor(first).rgb(), QColor(second).rgb())
            colours = cutout.papers(main.name(), other.name())
            for stock, ink in cutout.INKS.items():
                for name in {ink, "main", "other"} if stock == "black" else {ink}:
                    print_ = cutout.readable(cutout.BLACK if name == "black" else colours[name], colours[stock])
                    self.assertGreaterEqual(cutout.contrast(print_, colours[stock]), 4.5, (first, stock, name))
            for ground, (_, _, bare) in cutout.GROUNDS.items():
                for stock in bare:
                    under = colours[cutout.BEDS.get(ground, ground)]
                    self.assertGreaterEqual(cutout.contrast(colours[stock], under), 4.5, (first, "bare", stock, ground))

    def test_a_pale_song_has_two_papers_that_can_be_told_apart(self):
        for main, other in (("#f4e9a0", "#d8c060"), ("#ffe9b0", "#f5dd98"), ("#c8f5c0", "#b0e8a0"), ("#2f7bff", "#ff5fb0")):
            colours = cutout.papers(main, other)
            first, second = colours["main"], colours["other"]
            apart = max(abs(a - b) for a, b in zip(first.getRgb()[:3], second.getRgb()[:3]))
            self.assertGreater(apart, 50, (main, first.name(), second.name()))
            self.assertGreater(first.hsvSaturationF(), .4, (main, first.name()))

    def test_letters_without_paper_lie_on_nothing_but_the_ground(self):
        for sheet in self.sheets:
            for piece in sheet.pieces:
                if piece.scrap.key[0] != "bare":
                    continue
                box = piece.box.translated(piece.x, piece.y)
                for which, x, y, angle, size in sheet.chunks:
                    place = QTransform().translate(x, y).rotate(angle).scale(size, size)
                    self.assertFalse(place.mapRect(cutout._chunk_shape(which)[0].boundingRect()).intersects(box))

    def test_the_words_being_sung_are_in_the_picture_and_large_enough(self):
        table = Table()
        for now, _ in table.play(1.5, 22.5):
            stage = table.stage
            index = sum(turn <= now for turn in stage.turns)
            if not index or now < stage.takes[index - 1][0].begin or stage.script.rest(now):
                continue                    # before the first word, or on the way to the next line
            verse, sheet = stage.takes[index - 1][0], stage.sheets[index]
            word = sum(sung.begin <= now for sung in verse.words) - 1
            if not verse.words[word].begin + .05 <= now < verse.words[word].finish:
                continue
            seen = (QTransform.fromTranslate(sheet.x, sheet.y) * stage.view).mapRect(sheet.boxes[word])
            self.assertTrue(QRectF(-4, -4, 328, 188).contains(seen), (now, verse.words[word].text, seen))
            scale = math.exp(stage.camera.zoom)
            type_size = min(cutout.EM * piece.size * scale for piece in sheet.pieces if piece.word == word)
            self.assertGreaterEqual(type_size, 32, (now, verse.words[word].text))

    def test_paper_moves_only_at_twelfths_while_the_camera_glides(self):
        table, poses, places = Table(), {}, []
        for now, _ in table.play(2.5, 3.5, 60):
            stage, number = table.stage, cutout.held(now)
            state = tuple(stage.pose(piece, number) for piece in stage.sheets[1].pieces)
            self.assertEqual(poses.setdefault(number, state), state)
            places.append((stage.camera.x, stage.camera.zoom, stage.camera.roll))
        self.assertGreater(len(set(poses.values())), 6)
        self.assertGreater(len(set(places)), 55)

    def test_the_table_is_the_same_played_to_or_sought(self):
        played, sought = Table(), Table()
        for _ in played.play(8., 12.4):
            pass
        sought.at(12.4)
        number = cutout.held(12.4)
        for a, b in zip(played.stage.sheets[:5], sought.sheets()):
            if a.pieces is None:
                played.stage._lay(a)
            self.assertEqual([played.stage.pose(piece, number) for piece in a.pieces], [sought.stage.pose(piece, number) for piece in b.pieces])

    def test_reduced_motion_holds_still(self):
        table = Table(Player(reduced=True))
        table.at(2.98)
        self.assertEqual(table.at(3.0), table.at(3.14))
        first = (table.stage.camera.x, table.stage.camera.y, table.stage.camera.zoom, table.stage.camera.roll)
        table.at(3.9)
        self.assertEqual(first, (table.stage.camera.x, table.stage.camera.y, table.stage.camera.zoom, table.stage.camera.roll))
        self.assertEqual(table.stage.camera.roll, 0.)

    def test_the_title_is_held_until_the_first_word(self):
        table = Table()
        table.at(1.8)
        self.assertEqual(table.stage.name[1], 0)
        table.at(2.05)
        self.assertEqual(table.stage.name[1], 1)

    def test_awkward_songs_and_sizes(self):
        lines = (LyricLine(1, "夜の光が静かに落ちて"), LyricLine(2, "君と baby 歩く 🔥"), LyricLine(3, "आज रात को चलो"), LyricLine(4, "I"),
                 LyricLine(5, "a" * 300), LyricLine(6, "every single word of it " * 40), LyricLine(9, "(hold on)"), LyricLine(10, "… — !"),
                 LyricLine(11, "ฉันรักเธอ มากกว่า"), LyricLine(12, "don't-stop / 24/7 “yeah”"), LyricLine(14, ""))
        for size, mode in (((320, 180), "immersive"), ((90, 140), "immersive"), ((40, 20), "immersive"), ((1, 1), "immersive"),
                           ((300, 66), "floating")):
            table = Table(Player(lines, "", ""), size, mode)
            for now in (0., 1.2, 2.4, 3.3, 4.2, 5.4, 6.8, 8.6, 9.3, 10.2, 11.3, 12.6, 20.):
                table.at(now)

    def test_a_line_stays_until_the_next_covers_it(self):
        covering = [index for index, sheet in enumerate(self.sheets) if sheet.way == "sheet"]
        self.assertTrue(covering)
        for index in covering:
            table, turn = Table(), self.table.stage.turns[index - 1]
            table.at(turn - .1)
            table.stage._chores = lambda *rest: None       # a computer too busy to print anything ahead of time
            for now, image in table.play(turn - .1, self.sheets[index].comes / cutout.TWELVES - .02, 60):
                grey = image.scaled(16, 9).convertToFormat(QImage.Format.Format_Grayscale8)
                light = max(grey.pixelColor(x, y).lightness() for x in range(16) for y in range(9))
                self.assertGreater(light, 90, (index, now))

    def test_a_long_line_is_laid_in_parts(self):
        lines = (LyricLine(1, "word " * 250), LyricLine(40, "x" * 1900), LyricLine(60, "ok"))
        table = Table(Player(lines), (640, 360))
        table.at(0.)
        takes = [take for take, _ in table.stage.takes]
        self.assertTrue(all(len(take.words) <= 14 for take in takes))
        self.assertEqual("".join(word.text for take in takes for word in take.words), "word" * 250 + "x" * 1900 + "ok")
        begins = [word.begin for take in takes for word in take.words]
        self.assertEqual(begins, sorted(begins))
        for now in (17.3, 52.1, 24.8):                     # only what is near is laid out, and no picture waits for long
            began = time.perf_counter()
            table.at(now)
            self.assertLess(time.perf_counter() - began, .4)
        self.assertLess(sum(sheet.pieces is not None for sheet in table.stage.sheets), 12)

    def test_joined_scripts_stay_whole(self):
        for text in ("يا", "حبيبي", "चलो", "ฉันรักเธอ", "e\u0301", "가"):
            self.assertFalse(cutout.separable(text), text)
        table = Table(Player((LyricLine(1, "يا نور عيني يا حبيبي"), LyricLine(5, "आज रात को चलो"), LyricLine(9, ""))))
        table.at(1.)
        for sheet in table.sheets()[1:]:
            words = [piece.word for piece in sheet.pieces if piece.word >= 0]
            self.assertEqual(len(words), len(set(words)))

    def test_a_click_finds_its_line(self):
        table = Table()
        for _ in table.play(2., 4.):
            pass
        self.assertTrue(table.canvas._hit_rows)
        self.assertEqual({line for _, line in table.canvas._hit_rows}, {1})

    def test_the_desktop_shows_only_the_phrase(self):
        table = Table(size=(400, 88), mode="floating")
        self.assertEqual(table.at(3.).pixelColor(1, 1).alpha(), 0)
        image = table.at(15.)                              # a break: nothing at all
        self.assertTrue(all(image.pixelColor(x, y).alpha() == 0 for x in range(0, 400, 9) for y in range(0, 88, 7)))
        self.assertTrue(all(piece.scrap.key[0] != "bare" for sheet in table.sheets() for piece in sheet.pieces))

    def test_the_store_stays_within_its_budget(self):
        table = Table(size=(640, 360))
        for _ in table.play(2., 9., 20):
            self.assertLessEqual(table.stage.store.pixels, table.stage.store.budget)
        kept = sum(image.width() * image.height() for image in table.stage.store.items.values())
        self.assertEqual(kept, table.stage.store.pixels)

    def test_a_new_song_starts_with_a_clean_table(self):
        table = Table()
        table.at(5.)
        sheets, store = table.stage.sheets, table.stage.store
        table.player.lyrics, table.player.generation = Lyrics([timed(1, "Something else entirely"), LyricLine(4, "")]), 2
        table.player.track = Track("Another", "Someone", "", 20, 0, True, True)
        table.at(1.2)
        self.assertIsNot(table.stage.sheets, sheets)
        self.assertEqual(len(table.stage.sheets), 2)
        self.assertFalse(any(key[0] == "memory" and key[1] > 1 for key in store.items))


if __name__ == "__main__":
    unittest.main()
