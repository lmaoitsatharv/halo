"""Opening titles: every line a shot of its own, lit word by word. Script, framing, contrast, seeking and surfaces."""
from bisect import bisect_right
import os
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtCore import QEvent, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter
from PySide6.QtWidgets import QApplication

from halo import titles_lyrics as titles
from halo.film import Script
from halo.lyric_rendering import WordTimeline
from halo.models import LyricLine, LyricWord, Lyrics, Track
from halo.titles_lyrics import TitlesStage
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
    timed(2, "Stay, right here, I need you", .35),
    timed(5, "You are up late", .4),
    timed(7.5, "Every window in the city is a letter home", .3),
    timed(10.6, "Come back", .5),
    timed(12.4, "I will leave the lamp on", .3),
    LyricLine(14.4, ""),
    timed(20, "Slow down", .6),
    timed(22, "Slow down, I know you", .4),
    timed(24.4, "And it is only morning after all", .3),
)
ODD = (
    LyricLine(1, "夜の光が静かに落ちて"), LyricLine(3, "يا نور عيني يا حبيبي"), LyricLine(5, "आज रात को चलो"), LyricLine(7, "I"),
    LyricLine(8, "(hey)"), LyricLine(9, "🔥 👨‍👩‍👧 !!"), LyricLine(10, "ฉันรักเธอ มากกว่า"), LyricLine(12, "a" * 400),
    LyricLine(14, "neverending " * 166), LyricLine(20, "Ça va, señor? Größe Łódź"), LyricLine(22, "...?!"),
    LyricLine(23, "end"),
)


def controller(lines=SONG, **changes):
    c = SimpleNamespace(
        lyrics=Lyrics(list(lines)), track=Track("Night Lines", "The Harbour", "Rooms", 30, 0, True, True),
        position=0., offset=0, generation=1, motion_time=0., lyric_style="lyric_titles", reduced_motion=False,
        primary=QColor("#a0c0ff"), secondary=QColor("#ffb0d0"), halo_primary=QColor("#2f7bff"),
        halo_secondary=QColor("#ff5fb0"), pulse=0., seeks=[])
    c.seek = c.seeks.append
    for key, value in changes.items():
        setattr(c, key, value)
    return c


def staged(lines, title="Night Lines", artist="The Harbour", duration=300):
    stage = TitlesStage()
    stage.script = Script(list(lines), WordTimeline(list(lines), duration), title, artist)
    stage.begin()
    return stage


def pixels(image):
    rows = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine() // 4, 4)
    return rows[:, :image.width()].copy()


def luminance(rows):
    parts = rows[..., :3].astype(np.float32) / 255
    parts = np.where(parts <= .04045, parts / 12.92, ((parts + .055) / 1.055) ** 2.4)
    return parts @ np.array([.0722, .7152, .2126], np.float32)


def grown(mask, reach):
    """A mask spread by this many pixels each way."""
    result = np.zeros_like(mask)
    for y in range(-reach, reach + 1):
        for x in range(-reach, reach + 1):
            result = np.maximum(result, np.roll(mask, (y, x), (0, 1)))
    return result


class ScriptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ensure_system_fonts()

    def test_no_two_neighbouring_shots_are_of_the_same_kind(self):
        long = [timed(2 + i * 2.6, line, .28) for i, line in enumerate((
            "Oh", "Oh", "Run with me", "I can almost hear you now", "Every street light knows your name tonight",
            "We were made for this, we were made of light") * 5)]
        for title in ("One", "Two", "Three", "Four", "Five", "Six"):
            for lines in (SONG, ODD, long):
                kinds = [take.kind for take in staged(lines, title).takes]
                self.assertTrue(all(a != b for a, b in zip(kinds, kinds[1:])), (title, kinds))

    def test_every_word_is_in_one_shot_and_the_shots_follow_each_other(self):
        takes = [take for take in staged(SONG).takes if take.kind != titles.TITLE]
        self.assertEqual([term.text for take in takes for term in take.terms],
                         [word for line in SONG for word in line.text.split()])
        for before, after in zip(takes, takes[1:]):
            self.assertLess(before.last, after.start)
            self.assertEqual(before.end, after.start)
            self.assertLessEqual(after.start, after.begin)

    def test_the_silhouette_and_the_glossy_floor_come_within_the_first_minute(self):
        for title in ("One", "Two", "Three", "Four", "Five", "Six"):
            for pace, line in ((3.2, "I kept your voice in a tape"), (4., "And every single word I never said to you"),
                               (3., "Come back now"), (2.5, "Hold on")):
                lines = [timed(2 + i * pace, line, .25) for i in range(24)]
                early = {take.kind for take in staged(lines, title).takes if take.begin < 60}
                self.assertLessEqual({titles.SILHOUETTE, titles.LOW}, early, (title, line))

    def test_only_the_title_shows_the_lamp_itself(self):
        stage = staged(SONG, duration=30)
        f = SimpleNamespace(w=1280, h=720, reduced=False, seconds=3., energy=0., reach=1.)
        for take in stage.takes:
            f.position = take.last + .2
            plate = titles.SETTERS[take.kind](take, stage.faces, 1280, 720, 536)
            self.assertEqual(bool(stage._see(take, plate, f, 92, 536).look.star), take.kind == titles.TITLE)

    def test_a_long_line_becomes_several_shots(self):
        line = timed(2, "And when the evening comes around again I will be standing by the very same old door with all "
                        "of the letters that you never sent", .2)
        takes = [take for take in staged((line, timed(12, "End"))).takes if take.line == 0]
        self.assertGreater(len(takes), 2)
        self.assertGreater(min(after.begin - before.begin for before, after in zip(takes, takes[1:])), .9)

    def test_letters_keep_their_accents_and_shaped_scripts_stay_whole(self):
        face = titles.FACES[0]
        self.assertEqual(len(titles._outlines("e\u0301a\u0308", face)[0]), 2)
        self.assertEqual(len(titles._outlines("حبيبي", face)[0]), 1)
        self.assertEqual(len(titles._outlines("चलो", face)[0]), 1)


class CanvasTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ensure_system_fonts()

    def canvas(self, c, mode="immersive", size=(960, 540), full=True):
        canvas = LyricCanvas(c, mode)
        canvas.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        canvas.scene_mode = "lyrics"
        canvas.resize(*size)
        canvas.set_full_bleed(full and mode != "floating")
        self.addCleanup(canvas.close)
        return canvas

    def frame(self, canvas, position):
        c = canvas.controller
        c.position = position
        c.motion_time = 0. if c.reduced_motion else 50 + position
        image = QImage(canvas.size(), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        p = QPainter(image)
        canvas.paint_onto(p)
        p.end()
        return image

    def shot(self, canvas):
        """(take, plate, shot) of the last frame."""
        stage = canvas._film[1]
        take = stage.takes[bisect_right(stage.starts, canvas.controller.position) - 1]
        f = stage._frame(canvas, stage.seconds)
        bar = stage._bar(f)
        plate = stage.plates[take.number, f.w, f.h]
        return take, plate, stage._see(take, plate, f, bar, f.h - 2 * bar)

    def contrast(self, canvas, image, piece, shot, strict=True):
        """Of a word's letters with what is right round them: with the nearest to their own light there, if strict."""
        mask = QImage(canvas.size(), QImage.Format.Format_RGB32)
        mask.fill(0)
        ink = QPainter(mask)
        ink.setRenderHint(QPainter.RenderHint.Antialiasing)
        ink.setTransform(shot.view)
        for part in piece.parts:
            ink.fillPath(part.path.translated(part.spread * shot.opening, 0), QColor("#fff"))
        ink.end()
        ink = pixels(mask)[..., 0]
        light = luminance(pixels(image))
        letters, behind = np.median(light[ink > 250]), light[(grown(ink, 5) > 0) & (grown(ink, 2) == 0)]
        behind = np.percentile(behind, (85 if letters > np.median(behind) else 15) if strict else 50)
        return (max(letters, behind) + .05) / (min(letters, behind) + .05)

    def words(self, canvas):
        """Every shot of the song but the title, with each of its words."""
        self.frame(canvas, 0)
        for take in canvas._film[1].takes:
            if take.kind != titles.TITLE:
                for k, term in enumerate(take.terms):
                    yield take, k, term

    def test_words_are_lit_when_they_are_sung_and_cannot_be_read_before(self):
        for colours in (("#2f7bff", "#ff5fb0"), ("#e02020", "#ff7a30"), ("#f4e9a0", "#d8c060")):
            canvas = self.canvas(controller(halo_primary=QColor(colours[0]), halo_secondary=QColor(colours[1])))
            kinds = set()
            for take, k, term in self.words(canvas):
                if k not in (0, len(take.terms) // 2, len(take.terms) - 1):
                    continue
                if k:
                    image = self.frame(canvas, term.begin - .08)
                    now, plate, shot = self.shot(canvas)
                    piece = next(piece for piece in plate.pieces if piece.term == k)
                    if now.kind != titles.CLOSE:           # there it has not come into the frame yet
                        self.assertLess(self.contrast(canvas, image, piece, shot, False), 1.5,
                                        (colours, take.kind, term.text))
                image = self.frame(canvas, term.begin + .16)
                _, plate, shot = self.shot(canvas)
                piece = next(piece for piece in plate.pieces if piece.term == k)
                self.assertGreater(self.contrast(canvas, image, piece, shot), 4.5, (colours, take.kind, term.text))
                kinds.add(take.kind)
            self.assertIn(titles.SILHOUETTE, kinds)

    def test_the_word_being_sung_is_inside_the_frame_and_large_enough(self):
        for w, h in ((1280, 720), (900, 1400)):
            canvas = self.canvas(controller(), size=(w, h))
            for take, k, term in self.words(canvas):
                for moment in (term.begin + .05, min(term.finish, term.begin + .3)):
                    self.frame(canvas, moment)
                    now, plate, shot = self.shot(canvas)
                    if now is not take:
                        continue
                    piece = next(piece for piece in plate.pieces if piece.term == k)
                    box = QRectF()
                    for part in piece.parts:
                        box = box.united(shot.view.mapRect(part.box.translated(part.spread * shot.opening, 0)))
                    room = QRectF(w * .045, h * .1, w * .91, h * .7)
                    self.assertTrue(room.contains(box), ((w, h), take.kind, term.text, box))
                    self.assertGreaterEqual(piece.size, 34 * min(w / 1280, h / 720) * .98, (take.kind, term.text))

    def test_a_moment_looks_the_same_played_to_or_sought(self):
        canvas = self.canvas(controller())
        self.frame(canvas, 0)                             # which reads the song's words

        def paint(stage, position, clock):
            canvas.controller.position = position
            image = QImage(canvas.size(), QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(0)
            p = QPainter(image)
            stage.show(canvas, p, clock)
            p.end()
            return pixels(image).astype(int)
        played = TitlesStage()
        for moment in (2.6, 5.9, 8.2, 11.2, 13.1, 16.5, 23.):
            for i in range(30, 0, -1):
                paint(played, moment - i / 60, moment - i / 60)
            sought = TitlesStage()
            paint(sought, 28., 3.)
            apart = np.abs(paint(played, moment, moment) - paint(sought, moment, moment))
            self.assertLessEqual(int(apart.max()), 1, moment)

    def test_reduced_motion_holds_still_between_words(self):
        canvas = self.canvas(controller(reduced_motion=True))
        for moment in (2.4, 5.1, 9.05, 11.2, 17., 21.):
            self.assertEqual(self.frame(canvas, moment), self.frame(canvas, moment + .12), moment)
        self.assertNotEqual(self.frame(canvas, 5.1), self.frame(canvas, 5.5))

    def test_awkward_songs_and_every_size_paint(self):
        every = (.2, 1.4, 3.5, 5.6, 7.2, 8.2, 9.3, 10.6, 12.4, 14.3, 17., 20.5, 24, 40)
        for size, moments in (((640, 360), every), ((420, 180), (1.4, 12.4, 17., 40)), ((40, 20), (1.4, 12.4, 40)),
                              ((1, 1), (1.4, 40))):
            for full in (True, False):
                canvas = self.canvas(controller(ODD), size=size, full=full)
                for moment in moments:
                    self.frame(canvas, moment)
        floating = self.canvas(controller(ODD), "floating", (900, 200))
        for moment in every:
            self.frame(floating, moment)
        for name, artist in (("", ""), ("(Interlude)", "x"), ("夜", "夜のバンド" * 20)):
            self.frame(self.canvas(controller(track=Track(name, artist, "", 30, 0, True, True)), size=(640, 360)), 1.)

    def test_long_narrow_windows_are_filled_wherever_the_smoke_has_drifted(self):
        # The soft picture must never be longer than the square of smoke that fills it.
        canvas = self.canvas(controller(), size=(30, 16))
        canvas.setMinimumSize(1, 1)
        for size in ((30, 16), (15, 76), (60, 1400), (1900, 60), (420, 180)):
            canvas.resize(*size)
            for moment in (1.1, 2.6, 5.9, 8.2, 17., 21., 25., 60., 240., 1000., 1010.):
                image = self.frame(canvas, moment)
                self.assertEqual((image.width(), image.height()), size)
            air = next(iter(canvas._film[1].airs.values()))
            self.assertLessEqual(max(air.w, air.h), titles.SMOKE)

    def test_the_painter_is_put_back_even_after_an_error(self):
        image = QImage(20, 20, QImage.Format.Format_ARGB32_Premultiplied)
        p = QPainter(image)
        with self.assertRaises(ValueError), titles._kept(p):
            p.translate(5, 5)
            p.setOpacity(.3)
            raise ValueError
        self.assertTrue(p.transform().isIdentity())
        self.assertEqual(p.opacity(), 1.)
        p.end()

    def test_the_camera_leaves_the_words_just_sung_about_the_middle(self):
        canvas = self.canvas(controller(), size=(1280, 720))
        self.frame(canvas, 0)
        stage = canvas._film[1]
        close = [take for take in stage.takes if take.kind == titles.CLOSE]
        self.assertTrue(close)
        for take in close:
            self.frame(canvas, take.last + .3)
            _, plate, shot = self.shot(canvas)
            last = max(plate.pieces, key=lambda piece: take.terms[piece.term].begin)
            self.assertTrue(.48 < shot.view.map(last.box.center()).x() / 1280 < .8)

    def test_a_click_finds_its_line(self):
        c = controller()
        canvas = self.canvas(c)
        self.frame(canvas, 5.9)
        rect, _ = canvas._hit_rows[0]
        self.assertEqual({line for _, line in canvas._hit_rows}, {2})
        self.assertTrue(canvas.rect().contains(rect.toRect()))
        canvas.mousePressEvent(QMouseEvent(QEvent.Type.MouseButtonPress, rect.center(), rect.center(),
                                           Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                                           Qt.KeyboardModifier.NoModifier))
        self.assertEqual(c.seeks, [5])
        self.frame(canvas, 1.)
        self.assertEqual(canvas._hit_rows, [])            # the title is no line of the song

    def test_the_letters_kept_stay_within_the_budget(self):
        canvas = self.canvas(controller(), size=(1920, 1080))
        for i in range(100):
            self.frame(canvas, 1.9 + i * .24)
        stage = canvas._film[1]
        self.assertLessEqual(stage.store.pixels, stage.store.budget)
        kept = sum(image.width() * image.height() for image in stage.store.items.values())
        self.assertEqual(stage.store.pixels, kept)
        self.assertLessEqual(len(stage.plates), 4)

    def test_another_song_starts_over(self):
        c = controller()
        canvas = self.canvas(c)
        self.frame(canvas, 8.)
        c.track = Track("Other", "Someone", "", 30, 0, True, True)
        c.lyrics, c.generation = Lyrics([timed(1, "Brand new words")]), 2
        self.frame(canvas, 1.2)
        stage = canvas._film[1]
        self.assertEqual([term.text for take in stage.takes if take.kind != titles.TITLE for term in take.terms],
                         ["Brand", "new", "words"])
        self.assertEqual(len(stage.plates), 1)

    def test_the_title_opens_the_film_and_a_break_is_only_light(self):
        canvas = self.canvas(controller())
        opening = pixels(self.frame(canvas, 1.1))
        self.assertEqual([term.text for term in self.shot(canvas)[0].terms], ["The", "Harbour", "Night", "Lines"])
        self.assertGreater(int(opening[..., :3].max()), 200)
        rest = pixels(self.frame(canvas, 17.))
        self.assertEqual(canvas._hit_rows, [])
        self.assertGreater(int(rest[..., :3].max()), 60)
        dark = pixels(self.frame(canvas, 19.72))           # and black before the next word
        self.assertLess(int(dark[..., :3].max()), 45)

    def test_bars_frame_the_whole_window_only(self):
        image = pixels(self.frame(self.canvas(controller(), size=(1280, 720)), 5.9))
        self.assertEqual(int(image[:88, :, :3].max()), 0)
        self.assertEqual(int(image[-88:, :, :3].max()), 0)
        panel = pixels(self.frame(self.canvas(controller(), size=(640, 430), full=False), 5.9))
        self.assertGreater(int(panel[8, 100:-100, :3].max()), 0)

    def test_desktop_lyrics_are_only_words(self):
        canvas = self.canvas(controller(), "floating", (1000, 220))
        self.assertEqual(int(pixels(self.frame(canvas, 1.))[..., 3].max()), 0)
        image = pixels(self.frame(canvas, 6.7))
        self.assertEqual(int(image[:4, :, 3].max()), 0)
        self.assertEqual(int(image[:, :6, 3].max()), 0)
        light = luminance(image)
        self.assertGreater(float(light.max()), .7)
        self.assertEqual({line for _, line in canvas._hit_rows}, {2})
        # Right round the letters it is dark enough for them to be read on white paper.
        letters = ((light > .6) & (image[..., 3] > 250)).astype(np.uint8)
        ring = (grown(letters, 3) > 0) & (grown(letters, 2) == 0)
        on_white = image[..., 1].astype(int) + 255 - image[..., 3]
        self.assertLess(float(np.median(on_white[ring])), 120)


if __name__ == "__main__":
    unittest.main()
