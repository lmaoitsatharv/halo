"""Instrumental breaks focus empty space while retaining surrounding lyrics."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

from halo.lyric_rendering import (LYRIC_STYLES, WordTimeline, lyric_presence, card_position, BREAK_MIN, BREAK_OUT,
                                  BREAK_IN, BREAK_BLANK_STYLES)
from halo.models import Lyrics, LyricLine, LyricWord, Track, parse_lrc
from halo.widgets import LyricCanvas

CORE_STYLES = tuple(spec for spec in LYRIC_STYLES if spec[0] in {"ship_visual", "fisheye_visual", "visual"})


class LyricGapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def controller(self, style="ship", position=6):
        return SimpleNamespace(
            lyrics=Lyrics(parse_lrc("[00:00]\n[00:02]An original ocean\n"
                                    "[00:05]\n[00:07]   \n[00:10]A new quiet moon\n[00:14]")),
            track=Track(duration=20, playing=True), position=position, offset=0,
            motion_time=10., generation=1, lyric_style=style, reduced_motion=True,
            primary=QColor("#bddbd0"), secondary=QColor("#bd9ec8"),
            seek=lambda value: None)

    def canvas(self, c, surface="preview"):
        canvas = LyricCanvas(c, surface)
        canvas.resize(800, 500)
        self.addCleanup(canvas.close)
        return canvas

    def test_display_resolution_retains_consecutive_and_trailing_blank_slots(self):
        c = self.controller()
        timeline = WordTimeline(c.lyrics.lines, c.track.duration)
        for position, expected in ((0, 0), (1.9, 0), (2, 1), (5, 2), (7, 3),
                                   (9.999, 3), (10, 4), (14, 5), (20, 5)):
            with self.subTest(position=position):
                raw_index = c.lyrics.index_at(position)
                self.assertEqual(timeline.display_at(raw_index, position)[0], expected)
        self.assertEqual(c.lyrics.index_at(7), 3, "Source cues remain unmodified")

    def test_word_styles_focus_a_blank_until_the_next_real_word_start(self):
        lines = [LyricLine(1, "Our ocean", (LyricWord("Our ", 1, 2), LyricWord("ocean", 2, 3))),
                 LyricLine(4, ""), LyricLine(6, "New moon", (LyricWord("New ", 8, 9),
                                                                          LyricWord("moon", 9, 10)))]
        lyrics = Lyrics(lines)
        timeline = WordTimeline(lines, 12)
        for position, expected_line, expected_word in ((5, 1, 2), (6, 2, 3), (7.999, 2, 3),
                                                      (8, 2, 4), (9, 2, 5)):
            with self.subTest(position=position):
                result = timeline.display_at(lyrics.index_at(position), position)
                self.assertEqual(result[:2], (expected_line, expected_word))
        self.assertEqual(timeline.display_at(2, 6)[0], 2, "Whole-line modes honor line starts")

    def test_intro_is_blank_without_advancing_word_animation(self):
        c = self.controller()
        timeline = WordTimeline(c.lyrics.lines, 20)
        self.assertEqual(timeline.display_at(-1, -2), (-1, -1, 0.))
        for position in (0, 1.99):
            line, word, _ = timeline.display_at(c.lyrics.index_at(position), position)
            self.assertEqual(line, 0)
            self.assertEqual(timeline.display_words[word].text, "♪")

    def test_every_style_and_surface_focuses_blank_cues_without_waiting_dots(self):
        for style, _, _ in CORE_STYLES:
            for surface in ("preview", "floating", "immersive"):
                with self.subTest(style=style, surface=surface):
                    c = self.controller(style)
                    canvas = self.canvas(c, surface)
                    with patch.object(canvas, "_instrumental") as dots, \
                         patch.object(canvas, "_text", wraps=canvas._text) as text:
                        for position, expected in ((0, 0), (3, 1), (6, 2), (9, 3), (10, 4), (17, 5)):
                            c.position = position
                            c.motion_time += .1
                            canvas.grab()
                            self.assertEqual(canvas.visual_index, expected)
                            self.assertEqual(text.called, style != "visual" or expected in (1, 4))
                            text.reset_mock()
                        dots.assert_not_called()

    def test_blank_rows_do_not_turn_into_music_note_placeholders(self):
        for style in ("ship", "ship_visual"):
            c = self.controller(style)
            canvas = self.canvas(c)
            with patch.object(canvas, "_shape", wraps=canvas._shape) as shapes:
                canvas.grab()
                self.assertTrue(shapes.called)
                self.assertTrue(all(call.args[0].strip() and call.args[0] != "♪"
                                    for call in shapes.call_args_list))

    def test_direct_seek_into_gap_and_backwards_uses_the_correct_song_cue(self):
        for style, _, _ in CORE_STYLES:
            c = self.controller(style, 17)
            canvas = self.canvas(c)
            canvas.grab()
            self.assertEqual(canvas.visual_index, 5)
            c.position = 8
            canvas.grab()
            self.assertEqual(canvas.visual_index, 3)
            c.position = 0
            canvas.grab()
            self.assertEqual(canvas.visual_index, 0)

    def test_animated_playback_scrolls_smoothly_into_the_blank_slot(self):
        for style, _, _ in CORE_STYLES:
            with self.subTest(style=style):
                c = self.controller(style, 4.99)
                c.reduced_motion = False
                canvas = self.canvas(c)
                canvas.grab()
                previous_line = canvas.visual_index
                previous_word = canvas._word_visual
                with patch.object(canvas, "_text", wraps=canvas._text) as text, \
                     patch.object(canvas, "_instrumental") as dots:
                    for position in (5.001, 5.03, 5.1, 5.25, 5.5):
                        c.motion_time += position - c.position
                        c.position = position
                        canvas.grab()
                        self.assertGreaterEqual(canvas.visual_index, previous_line)
                        self.assertLess(canvas.visual_index, 2)
                        self.assertGreaterEqual(canvas._word_visual, previous_word)
                        self.assertLess(canvas._word_visual, 4)
                        self.assertEqual(canvas._active_word, 4)
                        self.assertEqual(text.called, style != "visual")
                        previous_line, previous_word = canvas.visual_index, canvas._word_visual
                        text.reset_mock()
                    dots.assert_not_called()

    def test_new_song_intro_never_retains_the_previous_song(self):
        for style, _, _ in CORE_STYLES:
            c = self.controller(style)
            canvas = self.canvas(c)
            canvas.grab()
            c.lyrics = Lyrics(parse_lrc("[00:00]\n[00:04]An entirely new song"))
            c.generation += 1
            c.position = 0
            with patch.object(canvas, "_shape", wraps=canvas._shape) as shapes, \
                 patch.object(canvas, "_word_shape", wraps=canvas._word_shape) as words:
                canvas.grab()
                rendered = [call.args[0] for call in shapes.call_args_list + words.call_args_list]
                self.assertEqual(bool(rendered), style != "visual")
                self.assertTrue(all("ocean" not in text and "moon" not in text for text in rendered))
            self.assertEqual(canvas.visual_index, 0)

    def test_offset_and_pause_focus_the_correct_gap(self):
        c = self.controller(position=9.5)
        c.offset = 600
        canvas = self.canvas(c)
        canvas.grab()
        self.assertEqual(canvas.visual_index, 4)
        c.offset = -600
        canvas.grab()
        self.assertEqual(canvas.visual_index, 3)
        c.track.playing = False
        before = canvas.grab().toImage()
        c.motion_time += 10
        self.assertEqual(before, canvas.grab().toImage())

    def test_blank_track_has_no_placeholder_dots_or_stale_lyrics(self):
        c = self.controller()
        canvas = self.canvas(c)
        canvas.grab()
        c.lyrics = Lyrics(parse_lrc("[00:00]\n[00:10]"))
        c.generation += 1
        with patch.object(canvas, "_empty", wraps=canvas._empty) as empty, \
             patch.object(canvas, "_text") as text, \
             patch.object(canvas, "_instrumental") as dots:
            canvas.grab()
            empty.assert_not_called()
            text.assert_not_called()
            dots.assert_not_called()
        self.assertEqual(canvas.visual_index, 0)

    def test_gap_keeps_context_above_and_below_a_clear_centre(self):
        for style, _, _ in CORE_STYLES:
            if style == "visual":
                continue  # This style intentionally shows only one word.
            for surface in ("preview", "floating", "immersive"):
                with self.subTest(style=style, surface=surface):
                    c = self.controller(style)
                    c.lyrics = Lyrics(parse_lrc("[00:02]An original ocean\n[00:05]\n[00:10]A new quiet moon"))
                    canvas = self.canvas(c, surface)
                    with patch.object(canvas, "_text", wraps=canvas._text) as text, \
                         patch.object(canvas, "_cutout") as cutout:
                        canvas.grab()
                        centres = [call.args[3] for call in text.call_args_list]
                        self.assertTrue(any(y < canvas.height() / 2 - 20 for y in centres))
                        self.assertTrue(any(y > canvas.height() / 2 + 20 for y in centres))
                        self.assertTrue(all(abs(y - canvas.height() / 2) > 20 for y in centres))
                        cutout.assert_not_called()


    def test_only_the_styles_that_framed_breaks_with_quiet_lines_go_blank(self):
        self.assertEqual(BREAK_BLANK_STYLES, {"lyric_afterimage", "lyric_cascade", "lyric_starline",
                                              "lyric_neon", "lyric_impact"})
        for style in [spec[0] for spec in LYRIC_STYLES]:
            for surface in ("preview", "floating", "immersive"):
                with self.subTest(style=style, surface=surface):
                    c = self.controller(style, 7)
                    canvas = self.canvas(c, surface)
                    with patch.object(canvas, "_paint_style") as paint:
                        canvas.grab()
                        # A break: the five show nothing; Ship, Fisheye and the rest keep their own break look.
                        self.assertEqual(paint.called, style not in BREAK_BLANK_STYLES)
                        paint.reset_mock()
                        c.position = 3
                        canvas.grab()
                        paint.assert_called()

    def test_the_quiet_line_styles_draw_no_lines_around_a_break(self):
        for style in sorted(BREAK_BLANK_STYLES):
            with self.subTest(style=style):
                c = self.controller(style, 7)
                canvas = self.canvas(c, "immersive")
                with patch.object(canvas, "_text", wraps=canvas._text) as text, \
                     patch.object(canvas, "_shape", wraps=canvas._shape) as shapes:
                    canvas.grab()
                    text.assert_not_called()
                    shapes.assert_not_called()

    def test_presence_fades_out_into_a_break_and_up_with_the_next_line(self):
        lines = parse_lrc("[00:02]An original ocean\n[00:05]\n[00:07]   \n[00:10]A new quiet moon\n"
                          "[00:12]\n[00:12.50]A quick breath\n[00:14]")
        self.assertEqual(lyric_presence(lines, 1), 0.)             # before the first line
        self.assertEqual(lyric_presence(lines, 2), 0.)             # the first words fade up...
        self.assertEqual(lyric_presence(lines, 2 + BREAK_IN), 1.)  # ...and are fully there
        self.assertEqual(lyric_presence(lines, 4.9), 1.)
        self.assertGreater(lyric_presence(lines, 5 + BREAK_OUT / 2), 0.)
        self.assertLess(lyric_presence(lines, 5 + BREAK_OUT / 2), 1.)
        for position in (5 + BREAK_OUT, 6, 7, 8, 9.99):            # two blank cues in a row are one break
            self.assertEqual(lyric_presence(lines, position), 0., position)
        self.assertEqual(lyric_presence(lines, 10), 0.)
        self.assertEqual(lyric_presence(lines, 10 + BREAK_IN), 1.)
        self.assertLess(12.5 - 12, BREAK_MIN)
        for position in (12, 12.2, 12.5, 13):                      # a pause shorter than BREAK_MIN keeps the words
            self.assertEqual(lyric_presence(lines, position), 1., position)
        self.assertEqual(lyric_presence(lines, 14 + BREAK_OUT), 0.)  # the end of the song
        # Reduced motion: no fades; the words simply go and come back.
        self.assertEqual(lyric_presence(lines, 5, reduced=True), 0.)
        self.assertEqual(lyric_presence(lines, 10, reduced=True), 1.)
        self.assertEqual(lyric_presence(lines, 2, reduced=True), 1.)
        self.assertEqual(lyric_presence(lines, 1, reduced=True), 0.)
        self.assertEqual(lyric_presence([], 3), 1.)


class CardPositionTests(unittest.TestCase):
    """A small style card follows the song, but never sits on an empty break."""
    SONG = parse_lrc("[00:00]\n[00:04]Let me hear the morning\n[00:07]Every window open\n[00:10]\n"
                     "[00:11]Paper lanterns drifting\n[00:14]\n[00:24]Back into the chorus\n[00:28]")

    def shown(self, position):
        """The line a card shows at a playback position, and whether it is fully in view."""
        held = card_position(self.SONG, position)
        line = self.SONG[Lyrics(self.SONG).index_at(held)]
        return line.text, lyric_presence(self.SONG, held)

    def test_while_words_are_sung_the_card_reads_the_song_itself(self):
        for position in (5, 8.5, 12, 25, 27.9):
            self.assertEqual(card_position(self.SONG, position), position)

    def test_before_the_first_words_the_card_waits_on_them_fully_in_view(self):
        for position in (0, 2, 3.99, 4, 4.2):
            self.assertEqual(self.shown(position), ("Let me hear the morning", 1.))
        self.assertLess(card_position(self.SONG, 0) - 4, .5)

    def test_through_a_long_break_the_card_waits_on_the_next_words(self):
        for position in (14, 19, 23.99, 24, 24.2):
            self.assertEqual(self.shown(position), ("Back into the chorus", 1.))

    def test_waiting_ends_where_the_song_catches_up_so_nothing_jumps_back(self):
        waited = card_position(self.SONG, 20)
        self.assertEqual(card_position(self.SONG, waited - .01), waited)
        self.assertEqual(card_position(self.SONG, waited + .01), waited + .01)

    def test_a_short_pause_and_the_end_of_the_song_keep_the_last_words_sung(self):
        for position in (10, 10.9):
            self.assertEqual(self.shown(position), ("Every window open", 1.))
            self.assertGreater(card_position(self.SONG, position), 9.5)
        self.assertEqual(self.shown(40), ("Back into the chorus", 1.))

    def test_the_card_waits_for_a_late_first_word(self):
        song = parse_lrc("[00:04]<00:05.00>Late <00:05.50>start\n")
        held = card_position(song, 1)
        self.assertGreater(held, 5.)
        self.assertEqual(WordTimeline(song, 10).at(0, held)[0], 0)

    def test_words_with_nothing_to_sing_are_left_alone(self):
        self.assertEqual(card_position(parse_lrc("[00:00]\n[00:05]\n"), 3), 3)
        self.assertEqual(card_position([], 3), 3)


if __name__ == "__main__":
    unittest.main()
