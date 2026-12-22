"""Code: lyrics typed live into an editor. Grammar, timing, camera, surfaces and the rooms it fills."""
import math
import os
import time
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QMouseEvent, QPainter
from PySide6.QtWidgets import QApplication, QWidget

from halo import code_lyrics
from halo.code_lyrics import Document, accent, paint_editor_ground, slug, tokens, write_line
from halo.immersive import Immersive
from halo.lyric_rendering import BREAK_BLANK_STYLES, LYRIC_STYLES, WordTimeline
from halo.mode_catalog import BASE_MODE_KEYS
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
    timed(2, "Stay, right here, I need you"),
    timed(6, "You are up late, I hear you"),
    LyricLine(9, ""),
    timed(13, "Slow down, I know you, come home now"),
    timed(17, "I will wait for you out here until the morning finds us both"),
)


def controller(lines=SONG, **changes):
    c = SimpleNamespace(
        lyrics=Lyrics(list(lines)), track=Track("Night Lines", "The Harbour", "Rooms", 30, 0, True, True),
        position=0., offset=0, generation=1, motion_time=0., lyric_style="lyric_code", reduced_motion=False,
        primary=QColor("#ffb0a0"), secondary=QColor("#ffd0a0"), halo_primary=QColor("#ff5a4f"),
        halo_secondary=QColor("#ff9a3a"), pulse=0., seeks=[])
    c.seek = c.seeks.append
    for key, value in changes.items():
        setattr(c, key, value)
    return c


def written(text):
    """A line-synced lyric as it appears in the editor."""
    timeline = WordTimeline([LyricLine(1, text), LyricLine(9, "end")], 12)
    start, end = timeline.ranges[0]
    return write_line(tokens(timeline.words[start:end]), text, False)[0]


def document(lines=SONG, title="Night Lines", artist="The Harbour", duration=30):
    return Document(list(lines), WordTimeline(list(lines), duration), title, artist)


class GrammarTests(unittest.TestCase):
    def test_phrases_become_statements(self):
        for lyric, code in (
                ("See?", "see();"),
                ("Right now.", "right.now();"),
                ("I need you", "i.need(you);"),
                ("I'll meet you somewhere now", "ill.meet(you.somewhere(now));"),
                ("I'll hold out until now", "ill.hold(out.until(now));"),
                ("Slow down, be cool, I miss you, come here now",
                 "slow.down(); be.cool(); i.miss(you); come.here(now);"),
                ("And oh, it's hard to see you", "and(); oh(); its.hard(to.see(you));")):
            with self.subTest(lyric=lyric):
                self.assertEqual(written(lyric), code)

    def test_brackets_balance_and_every_word_survives_in_order(self):
        for lyric in ("one", "one two", "a b c d e f g h i j k l m n o p", "Don't stop — won't stop! (hey, hey) it's 24/7",
                      "we were running through the city with our hands up in the air and singing every word"):
            with self.subTest(lyric=lyric):
                code = written(lyric)
                self.assertEqual(code.count("("), code.count(")"))
                self.assertTrue(code.endswith(";"))
                bare = "".join(ch for ch in lyric.lower() if ch.isalnum())
                self.assertEqual("".join(ch for ch in code if ch.isalnum()), bare)
                depth = 0
                for ch in code:
                    depth += (ch == "(") - (ch == ")")
                    self.assertGreaterEqual(depth, 0)

    def test_dashes_and_apostrophes(self):
        self.assertEqual(written("won't"), "wont();")
        self.assertEqual(written("stop—won’t"), "stop_wont();")
        self.assertEqual(written("re-start"), "re_start();")

    def test_other_scripts_stay_whole_and_in_order(self):
        self.assertEqual(written("يا نور عيني"), '"يا نور عيني";')
        self.assertEqual(written("夜の光が 静かに"), '"夜の光が"; "静かに";')
        self.assertEqual(written("君と baby go home"), '"君と"; "baby go home";')
        self.assertEqual(written("आज रात को"), "आज.रात(को);")      # vowel signs are part of the word

    def test_syllables_of_one_word_are_joined(self):
        line = LyricLine(1, "Tonight now", words=(
            LyricWord("To", 1, 1.4), LyricWord("night ", 1.4, 2), LyricWord("now", 2, 2.5)), end=2.5)
        row = document([line], duration=5).rows[2]
        self.assertEqual(row.text, "tonight.now();")
        self.assertAlmostEqual(row.typed[2], 1.4)       # the second syllable is typed when it is sung

    def test_first_words_alternate_between_accent_and_white(self):
        row = next(row for row in document().rows if row.text.startswith("stay"))
        starts = [0, row.text.index("right"), row.text.index("i.need")]
        self.assertEqual([row.roles[k] for k in starts],
                         [code_lyrics.OBJECT, code_lyrics.OTHER, code_lyrics.OBJECT])
        self.assertEqual(code_lyrics.ORANGE.inks[code_lyrics.OTHER], code_lyrics.INK.name())
        self.assertEqual(row.roles[row.text.index("here")], code_lyrics.OTHER_METHOD)
        self.assertEqual(row.roles[row.text.index("you")], code_lyrics.PLAIN)

    def test_a_rest_in_the_singing_ends_a_statement(self):
        words = (("hold", 1), ("me", 1.3), ("close", 2.6), ("tonight", 2.9))
        line = LyricLine(1, "hold me close tonight", words=tuple(
            LyricWord(word + (" " if word != "tonight" else ""), at, at + .3) for word, at in words), end=3.4)
        self.assertEqual(document([line], duration=6).rows[2].text, "hold.me(); close.tonight();")
        self.assertEqual(written("hold me close tonight"), "hold.me(close.tonight());")

    def test_file_names(self):
        for title, name in (("Night Lines", "night-lines.js"), ("Glow (feat. Noé)", "glow.js"), ("", "lyrics.js"),
                            ("Harbour - Live at the Pier", "harbour.js"), ("!!!", "lyrics.js"), ("(Intro)", "intro.js")):
            self.assertEqual(slug(title), name)
        self.assertLessEqual(len(slug("a very long title that never seems to want to end")), 25)


class DocumentTests(unittest.TestCase):
    def test_comments_rows_breaks_and_authors(self):
        rows = document().rows
        self.assertEqual([row.text for row in rows[:2]], ["// night lines", "// the harbour"])
        self.assertEqual([row.number for row in rows], list(range(1, len(rows) + 1)))
        self.assertEqual([row.line for row in rows], [-1, -1, 1, 2, -1, 4, 5])
        self.assertEqual([row.author for row in rows], [-1, -1, 0, 1, -1, 0, 1])
        self.assertEqual(rows[4].text, "")               # the break is an empty numbered line

    def test_letters_come_one_at_a_time_in_time_with_the_words(self):
        d = document()
        for row in d.rows[2:]:
            self.assertEqual(row.typed, sorted(row.typed))
            self.assertEqual(len(row.typed), len(row.text))
        row = d.rows[2]                                  # Stay, right here, I need you
        for k, word in enumerate(("stay", "right", "here", "i.", "need", "you")):
            at, word = row.text.index(word), word.rstrip(".")
            begin = 2 + k * .3
            # The bracket or dot before a word is typed with it; its last letter is in before the next word is sung.
            self.assertLessEqual(begin - 1e-6, row.typed[at])
            self.assertLess(row.typed[at], begin + .1)
            self.assertLess(row.typed[at + len(word) - 1], begin + .3)

    def test_line_synced_lyrics_type_across_their_line(self):
        d = document([LyricLine(1, "one two three four"), LyricLine(5, "five")], duration=8)
        typed = d.rows[2].typed
        self.assertGreaterEqual(typed[0], 1)
        self.assertLess(typed[-1], 5)
        self.assertGreater(typed[-1] - typed[0], .8)

    def test_a_line_is_never_opened_after_its_first_word_nor_left_before_its_last(self):
        crowded = [timed(1 + i * 2.1, "never going to stop until I see the light", .23) for i in range(6)]
        for lines in (SONG, crowded):
            rows = document(lines).rows[2:]
            for before, row in zip(rows, rows[1:]):
                self.assertLessEqual(row.turned, row.opened)
                self.assertLessEqual(row.opened, row.begun)
                if before.whole:
                    self.assertGreater(row.turned, before.whole[-1])

    def test_empty_and_wordless_songs(self):
        for lines in ([LyricLine(0, "")], [LyricLine(0, ""), LyricLine(3, "♪")], [LyricLine(0, "...")]):
            d = document(lines, "", "")
            self.assertEqual([row.text for row in d.rows], ["// lyrics", "// unknown artist"])
            self.assertEqual(d.focus(5), 1)


class ColourTests(unittest.TestCase):
    def test_accent_follows_the_song_and_falls_back_to_coral(self):
        blue = controller(halo_primary=QColor("#3a7bff"), halo_secondary=QColor("#30c0ff"),
                          primary=QColor("#a0c0ff"), secondary=QColor("#a0e0ff"))
        self.assertTrue(180 < accent(blue).hue() < 250)
        grey = controller(halo_primary=QColor("#8a8a8a"), halo_secondary=QColor("#707070"),
                          primary=QColor("#b0b0b0"), secondary=QColor("#a0a0a0"))
        self.assertLess(min(accent(grey).hue(), 360 - accent(grey).hue()), 12)

    def test_code_is_always_orange_and_code_colour_follows_the_song(self):
        blue = dict(halo_primary=QColor("#3a7bff"), halo_secondary=QColor("#30c0ff"))
        plain, coloured = controller(**blue), controller(lyric_style="lyric_code_colour", **blue)
        self.assertIs(code_lyrics.dress(plain), code_lyrics.ORANGE)
        look = code_lyrics.dress(coloured)
        self.assertEqual(look.main, accent(coloured))
        # Nothing on that page keeps Code's orange, its yellow icon or its plain white label.
        for name in ("main", "other", "person", "square", "number", "row"):
            with self.subTest(part=name):
                self.assertTrue(180 < getattr(look, name).hue() < 250)
                self.assertNotEqual(getattr(look, name), getattr(code_lyrics.ORANGE, name))
        self.assertTrue(all(180 < colour.hue() < 250 for colour in look.ground + look.pools))

    def test_both_song_colours_take_turns_and_stay_readable(self):
        for first, second in (("#1a0a6b", "#ff2010"), ("#fff04a", "#30ff60"), ("#808080", "#707070"), ("#ff2010", "#ff2414")):
            look = code_lyrics.dress(controller(lyric_style="lyric_code_colour", halo_primary=QColor(first),
                                                halo_secondary=QColor(second)))
            self.assertNotEqual(look.inks[code_lyrics.OBJECT], look.inks[code_lyrics.OTHER])
            # The brightest the page gets: both lights at their strongest over it.
            behind = max(map(code_lyrics._luminance, look.ground + look.pools))
            self.assertLess(behind, .09)
            for ink in look.inks:
                contrast = (code_lyrics._luminance(QColor(ink)) + .05) / (code_lyrics._luminance(look.ground[0]) + .05)
                self.assertGreater(contrast, 3.9, (first, second, ink))

    def test_the_light_under_the_page_moves_and_swells_with_the_music(self):
        c = controller(lyric_style="lyric_code_colour", halo_primary=QColor("#3a7bff"), halo_secondary=QColor("#30c0ff"))

        def ground(**now):
            for key, value in now.items():
                setattr(c, key, value)
            image = QImage(160, 90, QImage.Format.Format_RGB32)
            p = QPainter(image)
            paint_editor_ground(p, image.rect(), c)
            p.end()
            return image
        level = lambda image: sum(image.pixelColor(x, y).value() for x in range(0, 160, 4) for y in range(0, 90, 4))
        quiet = ground(motion_time=2., pulse=0.)
        self.assertNotEqual(quiet, ground(motion_time=9.))
        self.assertGreater(level(ground(motion_time=2., pulse=1.)), level(quiet) * 1.1)
        still = ground(reduced_motion=True, motion_time=2., pulse=0.)
        self.assertEqual(still, ground(motion_time=9., pulse=1.))
        # Code's own page stays as it is, whatever plays.
        c.lyric_style, c.reduced_motion = "lyric_code", False
        self.assertEqual(ground(motion_time=2., pulse=0.), ground(motion_time=9., pulse=1.))

    def test_accent_can_always_be_read_on_the_page(self):
        for name in ("#1a0a6b", "#5a0010", "#003a10", "#ff0000", "#fff04a"):
            c = controller(halo_primary=QColor(name), halo_secondary=QColor(name),
                           primary=QColor(name), secondary=QColor(name))
            ground = code_lyrics._luminance(code_lyrics.GROUND)
            contrast = (code_lyrics._luminance(accent(c)) + .05) / (ground + .05)
            self.assertGreater(contrast, 4.4, name)


class CanvasTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ensure_system_fonts()

    def canvas(self, c, mode="immersive", size=(960, 540)):
        canvas = LyricCanvas(c, mode)
        canvas.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        canvas.resize(*size)
        self.addCleanup(canvas.close)
        return canvas

    def frame(self, canvas, position=None, back=0):
        c = canvas.controller
        if position is not None:
            c.position = position
            c.motion_time = 50 + position
        image = QImage(canvas.size(), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(back)
        p = QPainter(image)
        canvas.render(p, QPoint(), renderFlags=QWidget.RenderFlag.DrawChildren)
        p.end()
        return image

    def play(self, canvas, start, end, fps=60):
        image = None
        for i in range(round((end - start) * fps) + 1):
            image = self.frame(canvas, start + i / fps)
        return image

    def cursor(self, canvas):
        """Where the text ends on the line being typed, as a share of the canvas."""
        stage = canvas._code_stage
        row = stage.document.rows[stage.document.focus(canvas.controller.position)]
        scale = code_lyrics._page_scale(canvas)[0] * math.exp(stage.camera.zoom)
        count = stage.document.count(row, canvas.controller.position)
        x = (code_lyrics._cursor_x(stage, row, count) - stage.camera.x) * scale / canvas.width() + .5
        y = ((row.number - .5) * code_lyrics.ROW - stage.camera.y) * scale / canvas.height() + .5
        return x, y

    def test_it_is_an_included_style(self):
        self.assertIn("lyric_code", BASE_MODE_KEYS["lyrics"])
        self.assertEqual(BASE_MODE_KEYS["lyrics"][-2:], ("lyric_code", "lyric_code_colour"))
        names = [entry[:2] for entry in LYRIC_STYLES]
        for style in (("lyric_code", "Code"), ("lyric_code_colour", "Code colour")):
            self.assertIn(style, names)
            self.assertNotIn(style[0], BREAK_BLANK_STYLES)

    def hues(self, image):
        """The share of strongly coloured pixels that are orange, and that are blue."""
        found = [image.pixelColor(x, y) for x in range(0, image.width(), 3) for y in range(0, image.height(), 3)]
        strong = [c.hue() for c in found if c.saturationF() > .45 and c.valueF() > .6]
        return (sum(h < 40 or h > 345 for h in strong) / max(1, len(strong)),
                sum(190 < h < 250 for h in strong) / max(1, len(strong)))

    def test_the_two_code_styles_are_one_page_in_different_colours(self):
        c = controller(halo_primary=QColor("#3a7bff"), halo_secondary=QColor("#30c0ff"))
        canvas = self.canvas(c)
        orange, blue = self.hues(self.play(canvas, 2, 4, 30))
        self.assertGreater(orange, .9)
        self.assertEqual(blue, 0)
        stage, place = canvas._code_stage, canvas._code_stage.camera.x
        c.lyric_style = "lyric_code_colour"
        image = self.frame(canvas)
        orange, blue = self.hues(image)
        self.assertGreater(blue, .9)
        self.assertEqual(orange, 0)
        # Changing between them only recolours: the same file, with the camera where it was.
        self.assertIs(canvas._code_stage, stage)
        self.assertAlmostEqual(stage.camera.x, place, delta=1)
        # And the next song's colours come in without a new start either.
        c.halo_primary, c.halo_secondary = QColor("#ff8a20"), QColor("#ffb020")
        orange, blue = self.hues(self.frame(canvas))
        self.assertGreater(orange, .9)

    def test_the_cursor_stays_in_view_and_near_the_middle(self):
        for mode, size in (("immersive", (1280, 720)), ("immersive", (420, 220)), ("floating", (860, 220))):
            canvas = self.canvas(controller(), mode, size)
            self.frame(canvas, 0)
            seen = []
            for i in range(round(20.5 * 60)):
                self.frame(canvas, i / 60)
                row = canvas._code_stage.document.rows[canvas._code_stage.document.focus(i / 60)]
                # The camera may still be arriving with the first few letters, or already leaving on the last.
                if row.typed and row.begun + .25 < i / 60 < row.whole[-1]:
                    seen.append(self.cursor(canvas))
            self.assertGreater(len(seen), 200)
            with self.subTest(mode=mode, size=size):
                self.assertGreater(min(x for x, _ in seen), 0)
                self.assertLess(max(x for x, _ in seen), .92)
                self.assertTrue(all(.45 < y < .8 for _, y in seen))

    def test_new_lines_smear_and_the_typing_stays_sharp(self):
        lines = [timed(1, "Stay up now, I see you, I hear you, take care of me tonight", .28),
                 timed(5.2, "Slow down, be calm, I know you", .28)]
        canvas = self.canvas(controller(lines), size=(1280, 720))
        smears = {}
        for i in range(60 * 8):
            self.frame(canvas, i / 60)
            smears[i / 60] = canvas._code_stage.blurred / 1280
        turned = canvas._code_stage.document.rows[3].turned
        whip = [v for t, v in smears.items() if turned <= t < turned + .7]
        # A whip smears the page across a good part of the screen for a moment, as a real camera would.
        self.assertGreater(max(whip), .05)
        self.assertLessEqual(max(whip), code_lyrics.SMEAR)
        self.assertLess(sum(v > 0 for v in whip), 60 * .55)
        self.assertEqual(max(v for t, v in smears.items() if not turned <= t < turned + .7), 0)

    def test_the_page_tips_one_way_and_then_the_other(self):
        canvas = self.canvas(controller(), size=(1280, 720))
        self.frame(canvas, 0)
        rolls = []
        for i in range(60 * 21):
            self.frame(canvas, i / 60)
            rolls.append(canvas._code_stage.camera.roll)
        self.assertLess(min(rolls), -1.5)
        self.assertGreater(max(rolls), 1.5)
        self.assertLess(max(map(abs, rolls)), 9)
        # A turn, never a jolt: under a fifth of a degree from one frame to the next.
        self.assertLess(max(abs(b - a) for a, b in zip(rolls, rolls[1:])), .2)

    def test_each_line_leans_by_its_own_amount_and_the_same_every_time(self):
        leans = [code_lyrics.tilt(4., line) - code_lyrics.SWAY * code_lyrics.sway(4.) for line in range(3, 40)]
        self.assertTrue(all((a > 0) != (b > 0) for a, b in zip(leans, leans[1:])))
        self.assertGreater(len({round(abs(lean), 2) for lean in leans}), 25)
        self.assertEqual(leans[0], code_lyrics.tilt(4., 3) - code_lyrics.SWAY * code_lyrics.sway(4.))
        self.assertLessEqual(max(abs(code_lyrics.sway(t / 10)) for t in range(6000)), 1.1)

    def test_a_turned_page_reaches_every_corner_and_its_lines_can_still_be_clicked(self):
        canvas = self.canvas(controller(), size=(1280, 720))
        self.play(canvas, 6.6, 7.4)
        stage = canvas._code_stage
        for roll in (-6., 6.):
            stage.camera.place(stage.camera.x, stage.camera.y, stage.camera.zoom, roll)
            canvas.controller.track.playing = False
            image = self.frame(canvas)
            turned = stage.camera.roll
            self.assertGreater(abs(turned), 5)
            # The row of light behind the first typist's line runs from one side of the window to the other.
            at = stage.document.last_of(0, stage.document.focus(7.4))
            scale = code_lyrics._page_scale(canvas)[0] * math.exp(stage.camera.zoom) * code_lyrics.breath(canvas.controller.motion_time)
            middle = 360 + ((at + .5) * code_lyrics.ROW - stage.camera.y) * scale
            for x in (3, 1276):
                y = round(360 + (middle - 360) / math.cos(math.radians(turned)) + (x - 640) * math.tan(math.radians(turned)))
                self.assertNotEqual(image.pixelColor(x, y).rgb(), image.pixelColor(x, min(719, y + 90)).rgb())
            boxes = [rect for rect, line in canvas._hit_rows if line == 2]
            self.assertGreater(len(boxes), 2)
            self.assertLess(max(rect.height() for rect in boxes), 90)
            canvas.controller.track.playing = True

    def test_breaks_pull_back_and_leave_the_words_on_screen(self):
        canvas = self.canvas(controller())
        self.play(canvas, 7.5, 11.5)
        stage = canvas._code_stage
        self.assertAlmostEqual(math.exp(stage.camera.zoom),
                               code_lyrics.RESTING_ZOOM ** code_lyrics._page_scale(canvas)[1], 2)
        self.assertGreaterEqual(len({index for _, index in canvas._hit_rows}), 2)

    def test_seeking_cuts_without_a_smear_and_pausing_settles(self):
        c = controller()
        canvas = self.canvas(c)
        self.play(canvas, 5, 7)
        self.frame(canvas, 18.5)
        self.assertEqual(canvas._code_stage.blurred, 0)
        x, y = self.cursor(canvas)
        self.assertTrue(.05 < x < .9 and .5 < y < .7)
        self.frame(canvas, 2.4)
        self.assertEqual(canvas._code_stage.document.focus(2.4), 2)
        self.assertEqual(canvas._code_stage.camera.vx, 0)
        # Pause in the middle of a whip: the page finishes its move, sharp, and then nothing moves.
        turned = canvas._code_stage.document.rows[3].turned
        self.play(canvas, 5, turned + .2)
        self.assertGreater(abs(canvas._code_stage.camera.vx), 1)
        c.track.playing = False
        until = time.monotonic() + 5
        while time.monotonic() < until and (abs(canvas._code_stage.camera.vx) > .05
                                            or abs(canvas._code_stage.camera.vzoom) > 0):
            self.frame(canvas)
        self.assertEqual(canvas._code_stage.blurred, 0)
        self.assertEqual(self.frame(canvas), self.frame(canvas))

    def test_a_small_correction_from_the_player_takes_no_letters_back(self):
        canvas = self.canvas(controller())
        self.play(canvas, 2, 3)
        stage = canvas._code_stage
        self.frame(canvas, 2.93)
        self.assertGreaterEqual(stage.position, 3 - 1e-6)

    def test_changing_song_starts_a_new_file(self):
        c = controller()
        canvas = self.canvas(c)
        self.play(canvas, 6, 7)
        c.lyrics = Lyrics([LyricLine(3, "brand new words")])
        c.track = Track("Other", "Someone", "", 20, 0, True, True)
        c.generation += 1
        self.frame(canvas, 0)
        self.assertEqual([row.text for row in canvas._code_stage.document.rows],
                         ["// other", "// someone", "brand.new(words);"])
        c.lyrics = Lyrics([])
        self.frame(canvas, 1)
        self.assertEqual(canvas._hit_rows, [])

    def test_leaving_the_style_lets_its_page_go(self):
        c = controller()
        canvas = self.canvas(c)
        self.frame(canvas, 3)
        self.assertIsNotNone(canvas._code_stage)
        c.lyric_style = "ship_visual"
        self.frame(canvas, 3)
        self.assertIsNone(canvas._code_stage)

    def test_lettering_kept_in_memory_is_bounded(self):
        canvas = self.canvas(controller(), size=(1280, 720))
        self.play(canvas, 0, 21, 20)
        lettering = canvas._code_stage.lettering
        self.assertLessEqual(lettering.pixels, lettering.budget)
        self.assertEqual(lettering.pixels, sum(i.width() * i.height() for i in lettering.tiles.values()))

    def test_reduced_motion_shows_whole_words_and_holds_still(self):
        canvas = self.canvas(controller(reduced_motion=True))
        self.frame(canvas, 2.62)
        stage = canvas._code_stage
        row = stage.document.rows[2]
        for position in (2.05, 2.31, 2.62, 3.0, 3.22):
            count = stage.document.count(row, position, True)
            self.assertTrue(count == len(row.text) or not (row.text[count - 1].isalnum() and row.text[count].isalnum()))
        place = stage.camera.x, stage.camera.y, stage.camera.zoom
        first = self.frame(canvas, 2.62)
        self.assertEqual(first, self.frame(canvas, 2.68))       # nothing blinks, drifts or rings between words
        self.frame(canvas, 3.2)
        self.assertEqual(place, (stage.camera.x, stage.camera.y, stage.camera.zoom))
        self.assertEqual((stage.blurred, stage.camera.roll), (0, 0))

    def test_very_long_lines_are_followed(self):
        long = "and we were running through the city with our hands up in the air and singing every word we knew " * 2
        for reduced in (False, True):
            c = controller([LyricLine(1, long.strip()), LyricLine(16, "done")], reduced_motion=reduced)
            canvas = self.canvas(c, size=(700, 400))
            for position in (4, 8, 12):
                self.play(canvas, position - 1, position, 30)
                self.assertTrue(0 < self.cursor(canvas)[0] < 1)

    def test_clicking_a_line_seeks_to_it(self):
        c = controller(offset=200)
        canvas = self.canvas(c)
        self.play(canvas, 7, 8)
        rect, index = next((rect, index) for rect, index in canvas._hit_rows if index == 1)
        self.assertTrue(canvas.rect().contains(rect.toRect()))
        event = QMouseEvent(QEvent.Type.MouseButtonPress, rect.center(), rect.center(), Qt.MouseButton.LeftButton,
                            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        canvas.mousePressEvent(event)
        self.assertEqual(c.seeks, [2 - .2])

    def test_letters_keep_their_width_at_every_size(self):
        # Qt drops a font's stretch above 64 px, which left close shots with thin, spread-out letters.
        lettering = code_lyrics.Lettering()
        lettering.dye(code_lyrics._colours(QColor("#ff5a4f")))
        row = code_lyrics.Row(1, 0, 0, "o", [code_lyrics.PLAIN])
        shares = []
        for scale in (.6, .9, 1.1, 1.6):
            tile = lettering.tile(row, 0, scale)
            lit = [x for x in range(tile.width()) if any(tile.pixelColor(x, y).alpha() > 128 for y in range(tile.height()))]
            shares.append((lit[-1] - lit[0] + 1) / scale / lettering.layout(row)[1][-1])
        self.assertLess(max(shares) - min(shares), .06, shares)

    def test_floating_lyrics_have_no_page_behind_them(self):
        canvas = self.canvas(controller(), "floating", (860, 220))
        image = self.play(canvas, 2, 3.4)
        corners = [image.pixelColor(x, y).alpha() for x in (2, 857) for y in (2, 217)]
        self.assertEqual(corners, [0, 0, 0, 0])
        self.assertGreater(max(image.pixelColor(x, 130).alpha() for x in range(860)), 200)
        clear = sum(image.pixelColor(x, y).alpha() == 0 for x in range(0, 860, 7) for y in range(0, 220, 7))
        self.assertGreater(clear, 1500)

    def test_a_panel_paints_its_page_and_a_whole_room_does_not(self):
        canvas = self.canvas(controller())
        self.assertGreater(self.frame(canvas, 1).pixelColor(480, 500).alpha(), 250)
        canvas.set_full_bleed(True)
        self.assertEqual(self.frame(canvas, 1).pixelColor(480, 500).alpha(), 0)

    def test_ground_opacity(self):
        image = QImage(40, 40, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        p = QPainter(image)
        paint_editor_ground(p, image.rect(), controller(), .5)
        p.end()
        self.assertAlmostEqual(image.pixelColor(20, 20).alphaF(), .5, 1)


class RoomController(QObject):
    trackChanged = Signal()
    lyricsChanged = Signal()
    settingChanged = Signal()

    def __init__(self, room, style="lyric_code", lines=SONG):
        super().__init__()
        self.__dict__.update(controller(lines).__dict__)
        self.immersive_mode, self.lyric_style, self.halo_mode = room, style, "aura"
        self.glow, self.intensity, self.glow_width, self.motion_speed = True, 40, 40, 45
        self.position = 7.

    def set(self, name, value):
        setattr(self, name, value)
        self.settingChanged.emit()


class PreviewTests(unittest.TestCase):
    """Settings and Modes show the page the way the rooms do."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ensure_system_fonts()

    def test_the_page_fills_rooms_of_words_only(self):
        self.assertTrue(code_lyrics.fills("lyric_code", "lyrics"))
        self.assertTrue(code_lyrics.fills("lyric_code", "water", True))
        self.assertTrue(code_lyrics.fills("lyric_code_colour", "lyrics"))
        self.assertFalse(code_lyrics.fills("lyric_code", "studio"))
        self.assertFalse(code_lyrics.fills("visual", "lyrics"))

    def test_a_style_card_keeps_its_own_rounded_corners(self):
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QPainterPath
        from halo.mode_library import StyleCard
        owner = QWidget()
        self.addCleanup(owner.close)
        card = StyleCard(RoomController("lyrics"), "lyric_code", owner)
        image = QImage(300, 100, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        p = QPainter(image)
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(0, 0, 300, 100), 20, 20)
        p.setClipPath(shape)
        card.paint(p, QRectF(0, 0, 300, 100))
        p.end()
        for x, y in ((1, 1), (298, 1), (1, 98), (298, 98)):
            self.assertEqual(image.pixelColor(x, y).alpha(), 0)
        self.assertEqual(image.pixelColor(150, 95).alpha(), 255)


class RoomTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ensure_system_fonts()

    def room(self, *args, **kwargs):
        window = Immersive(RoomController(*args, **kwargs))
        window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        window.resize(1100, 700)
        window.show()
        self.app.processEvents()
        self.addCleanup(window.close)
        return window

    def test_rooms_of_words_are_filled_and_others_keep_a_panel(self):
        for room in ("lyrics", "flow_lyrics"):
            window = self.room(room)
            self.assertTrue(window.canvas.full_bleed, room)
            self.assertEqual(window.canvas.geometry(), window.rect())
            # The controls stay on top of the page.
            order = window.children()
            self.assertLess(order.index(window.canvas), order.index(window.header))
            self.assertLess(order.index(window.canvas), order.index(window.player))
        for room in ("studio", "cinema", "orbit"):
            window = self.room(room)
            self.assertFalse(window.canvas.full_bleed, room)
            self.assertNotEqual(window.canvas.geometry(), window.rect())

    def test_changing_style_gives_the_room_back(self):
        window = self.room("lyrics")
        window.controller.set("lyric_style", "visual")
        self.assertFalse(window.canvas.full_bleed)
        self.assertLess(window.canvas.height(), window.height())
        self.assertEqual(window.canvas.cursor().shape(), Qt.CursorShape.PointingHandCursor)
        window.controller.set("lyric_style", "lyric_code")
        self.assertEqual(window.canvas.geometry(), window.rect())

    def test_the_page_comes_with_the_words_and_leaves_with_them(self):
        window = self.room("lyrics")
        window._page, window._page_at = 0., time.monotonic() - .1
        level = window._page_level()
        self.assertTrue(0 < level < 1)
        window._page_at -= 1
        self.assertEqual(window._page_level(), 1)
        window.controller.lyrics = Lyrics([])
        window._page_at -= 1
        self.assertEqual(window._page_level(), 0)
        window.controller.reduced_motion = True
        window.controller.lyrics = Lyrics(list(SONG))
        self.assertEqual(window._page_level(), 1)

    def test_the_hand_shows_only_over_a_line(self):
        window = self.room("lyrics")
        window.grab()
        canvas = window.canvas
        rect = next(rect for rect, _ in canvas._hit_rows)

        def move(point):
            canvas.mouseMoveEvent(QMouseEvent(QEvent.Type.MouseMove, point, point, Qt.MouseButton.NoButton,
                                              Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))
            return canvas.cursor().shape()
        self.assertEqual(move(rect.center()), Qt.CursorShape.PointingHandCursor)
        self.assertEqual(move(QPointF(window.width() / 2, window.height() - 30)), Qt.CursorShape.ArrowCursor)
        canvas.setCursor(Qt.CursorShape.BlankCursor)            # hidden while nobody moves the mouse
        self.assertEqual(move(rect.center()), Qt.CursorShape.BlankCursor)


if __name__ == "__main__":
    unittest.main()
