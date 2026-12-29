import json
import threading
import time
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

from halo.lyric_matching import plain_title, record_id, recording_match, same_credits
from halo.lyric_sources import (LrcRed, LyricsSource, Unison, agrees, credit_html, default_sources)
from halo.lyric_store import lyrics_from_data, lyrics_to_data
from halo.lyrics import LyricsWorker
from halo.models import Track, parse_lrc
from halo.ttml_lyrics import parse_ttml, seconds, whole_words

TTML = """<tt xmlns="http://www.w3.org/ns/ttml" xmlns:ttm="http://www.w3.org/ns/ttml#metadata">
<head><metadata><ttm:title>Original</ttm:title></metadata></head><body dur="2:00.000"><div>
  <p begin="0:02.000" end="0:04.000"><span begin="0:02.000" end="0:02.500">First</span> <span begin="0:02.500" end="0:03.000">ori</span><span begin="0:03.000" end="0:03.400">ginal</span> <span begin="0:03.400" end="0:04.000">line</span><span ttm:role="x-bg"><span begin="0:03.500" end="0:03.900">(ooh)</span></span><span ttm:role="x-translation">Another tongue</span></p>
  <p begin="7s" end="9s">Second original line</p>
</div></body></tt>"""


def unison_answer(**changes):
    data = {"id": 77, "videoId": "Ugr4KKK_SqY", "song": "Moonlight", "artist": "Example Artist, Guest", "album": "Release",
            "lyrics": TTML, "format": "ttml", "syncType": "richsync", "matchedBy": "song_artist",
            "submitter": {"displayName": "A <b>Fan</b>", "keyId": "ab" * 32}, **changes}
    return json.dumps({"success": True, "data": data})


def error(code, headers=None):
    return HTTPError("https://example.invalid", code, "no", headers or {}, None)


class TtmlTests(unittest.TestCase):
    def test_words_syllables_and_spaces_are_kept_without_backing_or_translation(self):
        first, second = parse_ttml(TTML)
        self.assertEqual(first.text, "First original line")
        self.assertEqual([word.text for word in first.words], ["First ", "ori", "ginal ", "line"])
        self.assertEqual((first.time, first.end, first.words[1].start), (2, 4, 2.5))
        self.assertEqual((second.time, second.text, second.words), (7, "Second original line", ()))

    def test_syllables_join_into_words_but_unspaced_scripts_stay_apart(self):
        first = whole_words(parse_ttml(TTML)[0])
        self.assertEqual([(word.text, word.start, word.end) for word in first.words],
                         [("First ", 2, 2.5), ("original ", 2.5, 3.4), ("line", 3.4, 4)])
        line, = parse_ttml('<tt><p begin="1.0"><span begin="1.0">君</span><span begin="2.0">が</span></p></tt>')
        self.assertEqual(len(whole_words(line).words), 2)

    def test_times_in_every_ttml_form(self):
        for text, value in (("1:02:03.5", 3723.5), ("2:03.4", 123.4), ("9.615", 9.615), ("3.4s", 3.4), ("340ms", .34)):
            self.assertAlmostEqual(seconds(text), value)
        for text in ("", None, "soon", "-1", "1:2:3:4"):
            self.assertIsNone(seconds(text))

    def test_a_backing_only_line_is_shown_and_untimed_lines_are_not(self):
        text = ('<tt><body><p begin="1.0" end="2.0"><span role="x-bg"><span begin="1.0" end="2.0">Ooh</span></span></p>'
                '<p>No time</p></body></tt>')
        self.assertEqual([line.text for line in parse_ttml(text)], ["Ooh"])

    def test_words_out_of_order_leave_a_line_timed_line(self):
        line, = parse_ttml('<tt><p begin="1.0"><span begin="3.0">b</span> <span begin="1.0">a</span></p></tt>')
        self.assertEqual((line.text, line.words), ("b a", ()))

    def test_expanding_and_broken_documents_are_refused(self):
        for text in ('<!DOCTYPE tt [<!ENTITY a "aaaa">]><tt><p begin="1.0">&a;</p></tt>', "<tt><p>", "not xml"):
            with self.assertRaises(ValueError):
                parse_ttml(text)


class MatchingTests(unittest.TestCase):
    def test_film_guest_and_remaster_notes_are_not_part_of_the_name(self):
        for title in ('Moonlight (From "A Film")', 'Moonlight - From "A Film"', "Moonlight (feat. Guest)",
                      "Moonlight - Remastered 2011", "Moonlight (2011 Remaster)", 'Moonlight (feat. Guest) [From "A Film"]'):
            self.assertEqual(plain_title(title), "Moonlight")
        for title in ("Moonlight (Live)", "Moonlight - Slowed", "Moonlight (Taylor's Version)", "From Now On"):
            self.assertEqual(plain_title(title), title)

    def test_credits_match_when_one_list_is_inside_the_other(self):
        self.assertTrue(same_credits("Pritam, Arijit Singh & Amitabh Bhattacharya", "Pritam"))
        self.assertTrue(same_credits("A, B, C", "B, C, D"))
        self.assertFalse(same_credits("A, B", "B, D"))
        self.assertFalse(same_credits("Cover Artist", "Pritam"))

    def test_relaxed_match_still_guards_length_and_version(self):
        track = Track('Moonlight (From "A Film")', "Lead, Guest", "", 120)
        record = {"trackName": "Moonlight", "artistName": "Lead", "albumName": "", "duration": 121}
        self.assertFalse(recording_match(record, track))
        self.assertTrue(recording_match(record, track, relaxed=True))
        for change in ({"duration": 123}, {"trackName": "Moonlight (Live)"}, {"trackName": "Moonlight - Sped Up"},
                       {"artistName": "Cover Artist"}, {"trackName": "Moonlight (Remix)"}, {"duration": None}):
            self.assertFalse(recording_match({**record, **change}, track, relaxed=True), change)
        self.assertFalse(recording_match(record, Track(track.title, track.artist), relaxed=True))

    def test_source_ids_are_recognised_exactly(self):
        for value in ("unison:77", "lrc.red:GBAYE1101143", 12):
            self.assertEqual(record_id({"id": value}), str(value))
        for value in ("unison:0", "unison:x", "other:1", "lrc.red:../../x"):
            self.assertEqual(record_id({"id": value}), "")


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.track = Track("Moonlight", "Example Artist", "Release", 120)
        self.unison = Unison()

    def test_unison_record_carries_its_credit(self):
        self.unison.request = Mock(return_value=unison_answer())
        lyrics = LyricsWorker.result_for(self.unison.find(self.track))
        self.assertEqual(lyrics.source_id, "unison:77")
        self.assertTrue(lyrics.has_word_timing)
        self.assertEqual(lyrics.lines[-1].text, "Lyrics from Unison, submitted by A <b>Fan</b>")
        self.assertGreater(lyrics.lines[-1].time, lyrics.lines[-2].end)
        html = credit_html(lyrics)
        self.assertIn('href="https://unison.betterlyrics.org/song/Ugr4KKK_SqY"', html)
        self.assertIn(f'href="https://unison.betterlyrics.org/curator/{"ab" * 32}"', html)
        self.assertIn("A &lt;b&gt;Fan&lt;/b&gt;", html)
        saved = lyrics_from_data(json.loads(json.dumps(lyrics_to_data(lyrics))))
        self.assertEqual(credit_html(saved), html)

    def test_line_synced_lyrics_stay_line_synced_with_a_credit(self):
        self.unison.request = Mock(return_value=unison_answer(
            format="lrc", syncType="linesync", lyrics="[00:02]First\n[00:07]Second"))
        lyrics = LyricsWorker.result_for(self.unison.find(self.track))
        self.assertFalse(lyrics.has_word_timing)
        self.assertEqual(len(lyrics.lines), 3)

    def test_a_link_from_a_saved_file_must_be_the_sources_own(self):
        self.unison.request = Mock(return_value=unison_answer())
        lyrics = LyricsWorker.result_for(self.unison.find(self.track))
        lyrics.selected_record["credit"]["url"] = 'https://example.invalid/"onclick'
        self.assertNotIn("example.invalid", credit_html(lyrics))

    def test_wrong_song_untimed_or_unverified_answers_are_refused(self):
        for change in ({"song": "Moonlight (Live)"}, {"artist": "Cover Artist"}, {"syncType": "plain"},
                       {"matchedBy": "linked_video"}, {"lyrics": None}):
            self.unison.request = Mock(return_value=unison_answer(**change))
            self.assertIsNone(self.unison.find(self.track), change)

    def test_not_found_is_quiet_but_a_failure_rests_the_source(self):
        self.unison.request = Mock(side_effect=error(404))
        self.assertIsNone(self.unison.find(self.track))
        self.assertIsNone(self.unison.find(self.track))
        self.assertEqual(self.unison.request.call_count, 2)
        for failure in (error(429, {"Retry-After": "30"}), URLError("down"), TimeoutError()):
            source = Unison()
            source.request = Mock(side_effect=failure)
            self.assertIsNone(source.find(self.track))
            self.assertIsNone(source.find(self.track))
            self.assertEqual(source.request.call_count, 1)

    def test_lrc_red_is_off_until_a_contact_address_is_set(self):
        with patch("halo.lyric_sources.LRC_RED_CONTACT", ""):
            self.assertEqual([source.name for source in default_sources()], ["Unison"])
        with patch("halo.lyric_sources.LRC_RED_CONTACT", "https://app.example; me@app.example"):
            unison, red = default_sources()
            self.assertEqual(red.agent, "Halo (https://app.example; me@app.example)")

    def test_lrc_red_reads_the_closest_timed_recording(self):
        red = LrcRed("test")
        hit = {"title": "Moonlight", "artist": "Example Artist", "album": "Release"}
        hits = [{**hit, "isrc": "AAAAA0000001", "duration": 121.5}, {**hit, "isrc": "AAAAA0000002", "duration": 120.1},
                {**hit, "isrc": "AAAAA0000003", "duration": 160}, {**hit, "isrc": "bad", "duration": 120}]
        song = ("version: '1.0'\nmetadata:\n  title: Moonlight\n  artist: Example Artist\nlines:\n"
                "- text: First\n  start_ms: 2000\n- text: Second\n  start_ms: 7000\n")
        red.request = Mock(side_effect=lambda url: json.dumps({"hits": hits}) if "search.json" in url
                           else song if "0002" in url else self.fail(url))
        lyrics = LyricsWorker.result_for(red.find(self.track))
        self.assertEqual([line.text for line in lyrics.lines], ["First", "Second", "Lyrics from lrc.red"])
        self.assertIn('href="https://lrc.red/s/AAAAA0000002"', credit_html(lyrics))


class AgreementTests(unittest.TestCase):
    def setUp(self):
        self.shown = parse_lrc("[00:02]First original line\n[00:07]Second original line")

    def test_same_words_at_the_same_moments_agree(self):
        self.assertTrue(agrees(parse_ttml(TTML), self.shown))

    def test_other_timing_words_or_script_do_not(self):
        self.assertFalse(agrees(parse_ttml(TTML), parse_lrc("[00:05]First original line\n[00:10]Second original line")))
        self.assertFalse(agrees(parse_ttml(TTML), parse_lrc("[00:02]Quite different words\n[00:07]All through here")))
        self.assertFalse(agrees(parse_ttml(TTML), []))

    def test_unspaced_japanese_is_compared_by_character(self):
        self.assertTrue(agrees(parse_lrc("[00:01]素直 で いたら\n[00:05]君が 笑う"), parse_lrc("[00:01]素直でいたら\n[00:05]君が笑う")))


class FallbackTests(unittest.TestCase):
    def setUp(self):
        self.track = Track("Moonlight", "Example Artist", "Release", 120)
        self.source = Unison()
        self.source.request = Mock(return_value=unison_answer())
        self.worker = LyricsWorker([self.source])
        self.results = []
        self.worker.ready.connect(lambda generation, result: self.results.append(result))
        self.lines = {"id": 5, "trackName": "Moonlight", "artistName": "Example Artist", "albumName": "Release",
                      "duration": 120, "syncedLyrics": "[00:02]First original line\n[00:07]Second original line"}

    def lrclib(self, *records):
        self.worker.request = Mock(side_effect=lambda endpoint, params: None if endpoint == "get" else list(records))

    def shown(self):
        return [result.source_id for result in self.results]

    def held(self, answer):
        """A request that waits to be let go, as a slow service would."""
        gate = threading.Event()
        self.addCleanup(gate.set)

        def request(*_):
            gate.wait(10)
            return answer
        return gate, Mock(side_effect=request)

    def test_every_source_is_asked_before_any_has_answered(self):
        together = threading.Barrier(3, timeout=5)

        def lrclib(endpoint, params):
            together.wait()
            return [self.lines]

        def other(url):
            together.wait()
            return unison_answer()
        second = Unison()
        self.worker.sources = [self.source, second]
        self.source.request, second.request = Mock(side_effect=other), Mock(side_effect=other)
        self.worker.request = Mock(side_effect=lrclib)
        self.worker.fetch(self.track, 1)
        self.assertFalse(together.broken)
        self.assertEqual(self.shown(), ["unison:77"])

    def test_lrclib_words_show_without_waiting_for_the_others(self):
        self.lrclib({**self.lines, "syncedLyrics": "[00:02]<00:02>First <00:03>line\n[00:07]<00:07>Second <00:08>line"})
        _, self.source.request = self.held(unison_answer())
        self.worker.fetch(self.track, 1)
        self.assertEqual(self.shown(), ["5"])

    def test_agreeing_words_show_once_and_are_kept(self):
        self.lrclib(self.lines)
        self.worker.fetch(self.track, 1)
        self.assertEqual(self.shown(), ["unison:77"])
        self.worker.fetch(self.track, 2)
        self.assertEqual(self.shown(), ["unison:77"] * 2)
        self.assertEqual(self.source.request.call_count, 1)

    def test_a_slow_source_neither_delays_the_song_nor_changes_it_later(self):
        self.lrclib(self.lines)
        gate, self.source.request = self.held(unison_answer())
        with patch("halo.lyrics.SHOW_WITHIN", .1), patch("halo.lyrics.SKIPPING_SECONDS", 0):
            self.worker.fetch(self.track, 1)
            self.assertEqual(self.shown(), ["5"])
            gate.set()
            time.sleep(.1)
            self.assertEqual(self.shown(), ["5"])
            self.worker.fetch(self.track, 2)       # its words are ready the next time the song plays
        self.assertEqual(self.shown(), ["5", "unison:77"])

    def test_a_slow_lrclib_does_not_hold_up_lyrics_already_found(self):
        _, self.worker.request = self.held([])
        with patch("halo.lyrics.SHOW_WITHIN", .1):
            self.worker.fetch(self.track, 1)
        self.assertEqual(self.shown(), ["unison:77"])

    def test_a_song_skipped_at_once_asks_no_service(self):
        self.lrclib(self.lines)
        self.worker.last_fetch = time.monotonic()
        self.worker.latest_generation = 1
        threading.Timer(.1, setattr, (self.worker, "latest_generation", 2)).start()
        self.worker.fetch(self.track, 1)
        self.assertEqual(self.shown(), [])
        self.worker.request.assert_not_called()
        self.source.request.assert_not_called()

    def test_lrclib_lines_are_kept_when_the_words_differ_or_are_only_line_timed(self):
        self.lrclib({**self.lines, "syncedLyrics": "[00:02]Something else entirely\n[00:07]Not that song at all"})
        self.worker.fetch(self.track, 1)
        self.source.request.return_value = unison_answer(format="lrc", syncType="linesync",
                                                         lyrics=self.lines["syncedLyrics"])
        self.lrclib(self.lines)
        self.worker.cache.clear()
        self.worker.fetch(self.track, 2)
        self.assertEqual(self.shown(), ["5", "5"])

    def test_a_song_lrclib_lacks_or_has_untimed_uses_the_source(self):
        for records in ((), ({**self.lines, "syncedLyrics": None, "plainLyrics": "First"},)):
            self.results.clear()
            self.worker.cache.clear()
            self.lrclib(*records)
            self.worker.fetch(self.track, 1)
            self.assertEqual([result.source_id for result in self.results], ["unison:77"])

    def test_a_source_that_disagrees_does_not_stop_the_next(self):
        other = Unison()
        other.request = Mock(return_value=unison_answer(id=78, lyrics=TTML.replace("original", "changed").replace(
            "First", "Another").replace(">ori<", ">al<").replace(">ginal<", ">tered<")))
        self.worker.sources = [other, self.source]
        self.lrclib(self.lines)
        self.worker.fetch(self.track, 1)
        self.assertEqual(self.shown(), ["unison:77"])
        other.request.assert_called_once()

    def test_an_instrumental_stays_an_instrumental(self):
        self.lrclib({**self.lines, "syncedLyrics": None, "instrumental": True})
        self.worker.fetch(self.track, 1)
        self.assertIn("instrumental", self.results[0].message)

    def test_lrclib_being_down_does_not_stop_the_others(self):
        self.worker.request = Mock(side_effect=URLError("down"))
        self.worker.fetch(self.track, 1)
        self.worker.fetch(Track("Moonlight", "Example Artist", "Release", 121), 2)
        self.assertEqual([result.source_id for result in self.results], ["unison:77"] * 2)
        self.assertEqual(self.worker.request.call_count, 1)

    def test_a_failing_source_leaves_lrclib_as_it_was(self):
        self.source.request = Mock(side_effect=URLError("down"))
        self.lrclib(self.lines)
        self.worker.fetch(self.track, 1)
        self.assertEqual([result.source_id for result in self.results], ["5"])

    def test_a_song_change_during_the_lookups_shows_nothing(self):
        self.lrclib(self.lines)
        self.worker.latest_generation = 1

        def request(url):
            self.worker.latest_generation = 2
            return unison_answer()
        self.source.request = Mock(side_effect=request)
        self.worker.fetch(self.track, 1)
        self.assertEqual(self.shown(), [])

    def test_choices_list_and_select_the_other_source(self):
        choices = []
        self.worker.choices_ready.connect(lambda generation, items: choices.append(items))
        self.lrclib(self.lines)
        self.worker.list_choices(self.track, 1)
        self.assertEqual([choice["id"] for choice in choices[0]], ["5", "unison:77"])
        self.assertEqual(choices[0][1]["credit"]["source"], "Unison")
        self.worker.select_candidate(self.track, 2, "unison:77")
        self.assertEqual(self.results[-1].source_id, "unison:77")
        self.worker.select_candidate(Track("Other", "Example Artist", "", 120), 3, "unison:77")
        self.assertFalse(self.results[-1].lines)

    def test_lrclib_is_searched_again_by_plain_title_and_lead_artist(self):
        track = Track('Moonlight (From "A Film")', "Example Artist, Guest", "A Film", 120)
        self.worker.request = Mock(side_effect=lambda endpoint, params: [self.lines] if params == {
            "track_name": "Moonlight", "artist_name": "Example Artist"} else None)
        self.worker.sources = []
        self.worker.fetch(track, 1)
        self.assertEqual(self.results[0].source_id, "5")


if __name__ == "__main__":
    unittest.main()
