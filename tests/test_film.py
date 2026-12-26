"""What the filmed lyric styles share: the script, the clock, the lens, the store, and the rooms they fill."""
import math
import os
import time
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QTransform
from PySide6.QtWidgets import QApplication, QWidget

from halo import film, filmed
from halo.film import Dye, Frame, Script, Stage, Store, duet, fold, luminance, smear, soften, stream
from halo.filmed import FILMED, FILMED_EXTRAS, FILMED_LYRIC_STYLES, fills, page_cover
from halo.immersive import Immersive
from halo.lyric_rendering import LYRIC_STYLES, WordTimeline
from halo.mode_catalog import BASE_MODE_KEYS
from halo.models import LyricLine, Lyrics, LyricWord
from halo.widgets import LyricCanvas
from qt_support import ensure_system_fonts
from test_code_lyrics import SONG, RoomController, controller, timed


def script(lines, duration=60, title="Night Lines", artist="The Harbour"):
    return Script(list(lines), WordTimeline(list(lines), duration), title, artist)


class ScriptTests(unittest.TestCase):
    def test_verses_are_the_sung_lines_in_order_with_their_place_in_the_song(self):
        song = script(SONG)
        self.assertEqual([verse.line for verse in song.verses], [1, 2, 4, 5])
        self.assertEqual([verse.number for verse in song.verses], [0, 1, 2, 3])
        self.assertEqual([word.text for word in song.verses[0].words], ["Stay,", "right", "here,", "I", "need", "you"])

    def test_the_camera_turns_before_the_first_word_and_never_cuts_off_the_last(self):
        for lines in (SONG, [timed(i * 1.3 + 1, "one two three four", .3) for i in range(6)],
                      [LyricLine(i * 2 + 1, "words without their own times") for i in range(6)]):
            song = script(lines)
            for before, verse in zip(song.verses, song.verses[1:]):
                self.assertLessEqual(verse.turn, verse.begin)
                self.assertGreaterEqual(verse.turn, min(verse.begin, before.words[-1].begin))
                self.assertLessEqual(before.finish, verse.begin)
                self.assertTrue(7.5 <= verse.haste <= 16)
            self.assertEqual(song.shot(song.verses[1].turn), 1)
            self.assertEqual(song.verse(song.verses[1].turn - .01), 0)

    def test_breaks_are_rests_and_start_a_new_section(self):
        song = script(SONG)
        self.assertEqual([verse.section for verse in song.verses], [0, 0, 1, 1])
        self.assertIsNotNone(song.rest(0.))             # before the first word
        self.assertIsNone(song.rest(2.5))
        begin, end = song.rest(10.)
        self.assertTrue(begin < 10 < end)
        self.assertEqual(end, song.verses[2].turn)
        self.assertEqual(song.rest(500.)[1], math.inf)

    def test_repeated_words_are_counted_whatever_their_punctuation(self):
        song = script([timed(1, "Run with me"), timed(4, "Hold on"), timed(7, "run, with me!"), timed(10, "Run with me")])
        self.assertEqual([verse.repeat for verse in song.verses], [0, 0, 1, 2])

    def test_syllables_join_into_words_and_are_heard_one_by_one(self):
        line = LyricLine(1, "until morning", words=(LyricWord("until ", 1, 1.4), LyricWord("morn", 1.4, 1.8),
                                                   LyricWord("ing", 1.8, 2.2)), end=2.2)
        word = script([line]).verses[0].words[1]
        self.assertEqual((word.text, word.begin, word.finish), ("morning", 1.4, 2.2))
        self.assertEqual([word.heard(at) for at in (1.3, 1.5, 1.9)], [0, 4, 7])

    def test_loose_marks_stay_with_the_word_before_and_emoji_are_words(self):
        song = script([LyricLine(1, "wait — for me 🔥"), LyricLine(5, "…"), LyricLine(7, "♪")])
        self.assertEqual([word.text for word in song.verses[0].words], ["wait —", "for", "me", "🔥"])
        self.assertEqual(len(song.verses), 1)

    def test_phrases_cover_every_word_once(self):
        for text in ("Slow down, I know you, come home now", "one", "I will wait for you out here until the morning finds us both"):
            verse = script([timed(1, text), timed(20, "end")]).verses[0]
            self.assertEqual(verse.phrases[0][0], 0)
            self.assertEqual(verse.phrases[-1][1], len(verse.words))
            for (_, end), (start, _) in zip(verse.phrases, verse.phrases[1:]):
                self.assertEqual(end, start)

    def test_songs_without_words_have_no_verses(self):
        for lines in ([LyricLine(0, "")], [LyricLine(1, "♪"), LyricLine(4, "...")]):
            song = script(lines)
            self.assertEqual(song.verses, [])
            self.assertEqual((song.shot(3), song.verse(3)), (-1, -1))

    def test_every_moment_is_finite_enough_to_draw(self):
        song = script([LyricLine(3, "last words"), LyricLine(3, "same moment"), LyricLine(3.01, "and again")], duration=0)
        for verse in song.verses:
            self.assertTrue(all(map(math.isfinite, (verse.begin, verse.finish, verse.turn, verse.haste))))


class LensTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def picture(self, w=120, h=80):
        image = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        p = QPainter(image)
        p.fillRect(QRectF(w * .4, h * .4, w * .2, h * .2), QColor("#ffffff"))
        p.end()
        return image

    def light(self, image):
        whole = image.scaled(1, 1, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
        return whole.pixelColor(0, 0).alphaF()

    def test_soften_spreads_light_without_making_or_losing_any(self):
        sharp = self.picture()
        soft = soften(sharp, 8)
        self.assertLess(soft.width(), sharp.width())
        self.assertAlmostEqual(self.light(soft), self.light(sharp), delta=.012)
        self.assertLess(soft.pixelColor(soft.width() // 2, soft.height() // 2).alphaF(), .95)
        self.assertIs(soften(sharp, .2), sharp)

    def test_streaming_light_reaches_away_from_its_source(self):
        streamed = stream(self.picture(), (60, 40), 2.)
        self.assertGreater(streamed.pixelColor(60, 53).alpha(), 0)
        self.assertEqual(streamed.pixelColor(2, 2).alpha(), 0)

    def test_folding_reports_how_far_it_moved_the_picture(self):
        layer = self.picture()
        moved = fold(layer, 32, 0)
        columns = [layer.pixelColor(x, 40).alpha() for x in range(layer.width())]
        centre = sum(x * level for x, level in enumerate(columns)) / sum(columns)
        self.assertAlmostEqual(centre, 59.5 + moved[0], delta=1.5)

    def test_only_a_whip_smears(self):
        self.assertEqual(smear(400, 0, 1000), (0., 0.))
        self.assertGreater(smear(-2000, 0, 1000)[0], -1000 * film.SMEAR - 1e-6)
        self.assertLess(smear(-2000, 0, 1000)[0], -20)

    def test_the_store_forgets_the_oldest_first(self):
        store = Store(budget=250)
        square = lambda: QImage(10, 10, QImage.Format.Format_ARGB32_Premultiplied)
        store.get("a", square), store.get("b", square), store.get("a", square), store.get("c", square)
        self.assertEqual(list(store.items), ["a", "c"])
        self.assertEqual(store.pixels, 200)

    def test_kept_pieces_take_a_new_colour_in_a_few_steps(self):
        dye, seen = Dye(), []
        for i in range(61):
            pair = QColor(i * 4, 20, 20), QColor(20, 20, 200)
            seen.append(dye.take(pair)[0].rgb())
        self.assertLess(len(set(seen)), 16)
        self.assertEqual(dye.take(pair)[0].rgb(), pair[0].rgb())       # and end exactly on it

    def test_the_two_colours_can_be_read_and_told_apart(self):
        for first, second in (("#2f7bff", "#ff5fb0"), ("#200000", "#200000"), ("#808080", "#707070"), ("#f4e9a0", "#f4e9a0")):
            main, other = duet(controller(halo_primary=QColor(first), halo_secondary=QColor(second)))
            self.assertGreaterEqual(luminance(main), .2)
            self.assertGreaterEqual(luminance(other), .2)
            self.assertNotEqual(main.rgb(), other.rgb())


class Notes(Stage):
    """A stage that only writes down what it is given."""

    def begin(self):
        self.begun = getattr(self, "begun", 0) + 1

    def shoot(self, p, f):
        self.last = f
        self.frames = getattr(self, "frames", []) + [f]
        self.lean(f, 3)
        p.fillRect(QRectF(0, 0, f.w, f.h), QColor("#c03040"))


class StageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ensure_system_fonts()

    def setUp(self):
        original = filmed.stage
        filmed.stage = lambda style: Notes()
        self.addCleanup(setattr, filmed, "stage", original)

    def canvas(self, mode="immersive", size=(640, 360), full=True, **changes):
        canvas = LyricCanvas(controller(lyric_style="lyric_marker", **changes), mode)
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
        return image, canvas._film[1].last

    def test_the_clock_glides_while_playing_and_cuts_on_a_seek(self):
        canvas = self.canvas()
        self.assertTrue(self.show(canvas, 3.)[1].cut)
        frame = self.show(canvas, 3.05)[1]
        self.assertFalse(frame.cut)
        self.assertAlmostEqual(frame.elapsed, .05, places=6)
        self.assertEqual(self.show(canvas, 2.98)[1].position, 3.05)      # a small correction takes nothing back
        self.assertTrue(self.show(canvas, 9., 3.1)[1].cut)
        self.assertTrue(self.show(canvas, 4., 3.2)[1].cut)

    def test_a_paused_song_lets_the_picture_come_to_rest(self):
        canvas = self.canvas()
        self.show(canvas, 3.)
        canvas.controller.track.playing = False
        time.sleep(.04)
        frame = self.show(canvas, 3.)[1]
        self.assertTrue(0 < frame.elapsed <= .05)

    def test_reduced_motion_holds_still(self):
        canvas = self.canvas(reduced_motion=True)
        frames = [self.show(canvas, at)[1] for at in (3., 3.1, 3.2)]
        self.assertTrue(all(frame.cut and frame.reduced and frame.seconds == 0 for frame in frames))
        self.assertEqual(canvas._film[1].camera.roll, 0.)

    def test_a_new_song_begins_again(self):
        canvas = self.canvas()
        self.show(canvas, 3.)
        self.show(canvas, 3.1)
        stage = canvas._film[1]
        self.assertEqual(stage.begun, 1)
        canvas.controller.lyrics = Lyrics([timed(1, "Another song now")])
        canvas.controller.generation += 1
        self.show(canvas, 3.2)
        self.assertEqual(stage.begun, 2)
        self.assertEqual(stage.script.verses[0].text, "Another song now")

    def test_surfaces_and_corners(self):
        page, frame = self.show(self.canvas(), 3.)
        self.assertEqual((frame.surface, page.pixelColor(0, 0).alpha()), ("page", 255))
        panel, frame = self.show(self.canvas(full=False), 3.)
        self.assertEqual((frame.surface, panel.pixelColor(0, 0).alpha()), ("panel", 0))
        self.assertEqual(self.show(self.canvas("floating", full=False), 3.)[1].surface, "floating")

    def test_leaving_the_style_lets_the_stage_go(self):
        canvas = self.canvas()
        self.show(canvas, 3.)
        canvas.controller.lyric_style = "ship_visual"
        canvas.controller.position = 3.1
        image = QImage(640, 360, QImage.Format.Format_ARGB32_Premultiplied)
        p = QPainter(image)
        canvas.paint_onto(p)
        p.end()
        self.assertIsNone(canvas._film)

    def test_turned_lines_are_clicked_where_they_are_drawn(self):
        stage = Notes()
        stage.size = (640, 360)
        turned = QTransform().translate(320, 180).rotate(8).translate(-320, -180)
        box = QRectF(60, 170, 500, 20)
        stage.hit(box, 4, turned)
        for x in (80, 320, 540):
            point = turned.map(QPointF(x, 180))
            self.assertTrue(any(area.contains(point) for area, _ in stage.hits))
        self.assertFalse(any(area.contains(QPointF(80, 260)) for area, _ in stage.hits))
        self.assertEqual({line for _, line in stage.hits}, {4})


class CatalogueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ensure_system_fonts()

    def test_they_come_with_halo_after_code(self):
        keys = [key for key, _, _ in LYRIC_STYLES]
        self.assertEqual(tuple(keys[2:4]), ("lyric_code", "lyric_code_colour"))
        self.assertEqual(keys[4:4 + len(FILMED_LYRIC_STYLES)], [key for key, _, _ in FILMED_LYRIC_STYLES])
        self.assertTrue(FILMED - set(FILMED_EXTRAS) <= set(BASE_MODE_KEYS["lyrics"]))
        self.assertFalse(set(FILMED_EXTRAS) & set(BASE_MODE_KEYS["lyrics"]))      # those are added from the library

    def test_every_style_has_a_stage(self):
        for style in FILMED:
            self.assertIsInstance(filmed.stage(style), Stage)
        self.assertRaises(KeyError, filmed.stage, "fisheye_visual")

    def test_no_style_keeps_the_painter_it_was_given(self):
        # A window's painter that outlives its paint event takes the whole program down with it.
        for style in sorted(FILMED):
            for mode, size, full in (("immersive", (640, 360), True), ("immersive", (640, 360), False),
                                     ("floating", (700, 160), False)):
                c = RoomController("lyrics", style)
                canvas = LyricCanvas(c, mode)
                self.addCleanup(canvas.close)
                canvas.resize(*size)
                canvas.set_full_bleed(full)
                for moment in (0., 1., 1.02, 1.04, 4., 4.02, 4.04):
                    c.position = moment
                    image = QImage(*size, QImage.Format.Format_ARGB32_Premultiplied)
                    p = QPainter(image)
                    held = sys.getrefcount(p)
                    canvas.paint_onto(p)
                    kept = sys.getrefcount(p) - held
                    p.end()
                    self.assertEqual(kept, 0, (style, mode, full, moment))

    def test_they_fill_rooms_of_words_and_replace_the_room(self):
        for style in FILMED:
            self.assertTrue(fills(style, "lyrics"))
            self.assertTrue(fills(style, "cinema"))
            self.assertTrue(fills(style, "water", True))
            self.assertFalse(fills(style, "studio"))
            self.assertEqual(page_cover(style, "flow_lyrics"), 1.)

    def test_a_card_keeps_its_rounded_corners(self):
        from halo.mode_library import StyleCard
        owner = QWidget()
        self.addCleanup(owner.close)
        for style in sorted(FILMED):
            card = StyleCard(RoomController("lyrics", style), style, owner)
            image = QImage(300, 100, QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(0)
            p = QPainter(image)
            shape = QPainterPath()
            shape.addRoundedRect(QRectF(0, 0, 300, 100), 20, 20)
            p.setClipPath(shape)
            card.paint(p, QRectF(0, 0, 300, 100))
            p.end()
            for x, y in ((1, 1), (298, 1), (1, 98), (298, 98)):
                self.assertEqual(image.pixelColor(x, y).alpha(), 0, style)
            self.assertEqual(image.pixelColor(150, 95).alpha(), 255, style)


class RoomTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ensure_system_fonts()

    def setUp(self):
        original = filmed.stage
        filmed.stage = lambda style: Notes()
        self.addCleanup(setattr, filmed, "stage", original)

    def room(self, name="lyrics", style="lyric_marker", **changes):
        c = RoomController(name, style)
        for key, value in changes.items():
            setattr(c, key, value)
        window = Immersive(c)
        window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        window.resize(1100, 700)
        window.show()
        self.app.processEvents()
        window._page, window._page_at = 1., time.monotonic()
        self.addCleanup(window.close)
        return window

    def bare(self, window):
        for effect in window.chrome_effects:
            effect.setOpacity(0.)
        image = window.grab().toImage()
        image.setDevicePixelRatio(1.)
        return image

    def test_the_picture_lies_under_the_halo(self):
        window = self.room()
        self.assertTrue(window.canvas.full_bleed and window.canvas.in_room)
        lit = self.bare(window)
        window.controller.glow = False
        plain = self.bare(window)
        middle = lit.width() // 2, lit.height() // 2
        self.assertEqual(lit.pixelColor(*middle).name(), "#c03040")
        self.assertEqual(plain.pixelColor(2, middle[1]).name(), "#c03040")
        self.assertNotEqual(lit.pixelColor(2, middle[1]).name(), "#c03040")

    def test_it_is_drawn_once_a_frame(self):
        window = self.room()
        self.bare(window)
        stage = window.canvas._film[1]
        before = len(stage.frames)
        self.bare(window)
        self.assertEqual(len(stage.frames), before + 1)

    def test_the_picture_is_shaded_only_while_the_controls_show(self):
        window = self.room(glow=False)
        bare = self.bare(window)
        window.chrome_effects[0].setOpacity(1.)
        shaded = window.grab().toImage()
        shaded.setDevicePixelRatio(1.)
        x = shaded.width() // 2
        self.assertLess(shaded.pixelColor(x, 3).red(), bare.pixelColor(x, 3).red() - 60)
        self.assertEqual(shaded.pixelColor(x, shaded.height() // 2).name(), bare.pixelColor(x, bare.height() // 2).name())

    def test_other_rooms_keep_a_panel_and_other_styles_their_canvas(self):
        window = self.room("studio")
        self.assertFalse(window.canvas.full_bleed or window.canvas.in_room)
        self.assertEqual(self.bare(window).pixelColor(3, window.height() // 2).red() > 150, False)
        window = self.room()
        window.controller.set("lyric_style", "ship_visual")
        self.assertFalse(window.canvas.in_room)
        window.controller.set("lyric_style", "lyric_code")
        self.assertTrue(window.canvas.full_bleed)
        self.assertFalse(window.canvas.in_room)

    def test_it_comes_and_goes_with_the_words(self):
        window = self.room(glow=False)
        window._page, window._page_at = 0., time.monotonic() - .15
        image = self.bare(window)
        red = image.pixelColor(image.width() // 2, image.height() // 2).red()
        self.assertTrue(10 < red < 0xc0)
        window.controller.lyrics = Lyrics([])
        self.bare(window)              # no words: the room comes back and says so, without an error


if __name__ == "__main__":
    unittest.main()
