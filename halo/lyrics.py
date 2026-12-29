import json
import logging
import math
import threading
import time
from concurrent.futures import Future, FIRST_COMPLETED, wait
from dataclasses import replace
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from PySide6.QtCore import QObject, Signal, Slot
from .models import Track, Lyrics, title_search_variants, LyricsLimitError
from .lyric_matching import (recording_match, record_id, album_rank, candidate_metadata, plain_title,
                             first_credit)
from .lyric_sources import agrees, credit_line

log = logging.getLogger(__name__)
MAX_LYRICS_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_SEARCH_RECORDS = 200
MAX_CHOICES = 30
UNREACHABLE_SECONDS = 30
SHOW_WITHIN = 2.0       # how long a song may wait for better lyrics than the ones already found
SKIPPING_SECONDS = 1.5  # songs changing faster than this are being skipped through
SETTLE_SECONDS = .4


def in_background(work, *args):
    """Run work on its own thread, which never keeps Halo from closing."""
    future = Future()

    def run():
        try:
            future.set_result(work(*args))
        except BaseException as error:
            future.set_exception(error)
    threading.Thread(target=run, name="lyrics-lookup", daemon=True).start()
    return future


class LyricsWorker(QObject):
    ready = Signal(object, object)
    choices_ready = Signal(int, object)

    def __init__(self, sources=()):
        """sources are the services asked together with LRCLIB; its own lyrics win where they are as good."""
        super().__init__()
        self.sources = list(sources)
        self.lrclib = threading.Lock()      # one LRCLIB lookup at a time, spaced as it asks
        self.last_fetch = 0.0
        self.cache = {}
        self.retry_after = 0.0
        self.last_request = 0.0
        self.latest_generation = None
        self.closing = False
        self.choice_key = None
        self.choice_records = {}
        self.choice_loose = False
        self.choice_relaxed = False

    def obsolete(self, generation):
        return self.closing or (self.latest_generation is not None and generation != self.latest_generation)

    @staticmethod
    def parse(record):
        from .word_lyrics import parse_lyrics_record
        from .ttml_lyrics import parse_ttml, whole_words
        if not record.get("ttml"):
            result = parse_lyrics_record(record)
            if record.get("credit"):
                result.lines = [whole_words(line) for line in result.lines]
            return result
        result = Lyrics([whole_words(line) for line in parse_ttml(record["ttml"])])
        result.message = ("Word-synced lyrics" if result.has_word_timing
                          else "Line-synced lyrics · word timing estimated")
        return result

    @staticmethod
    def timed_lines(record):
        try:
            lines = LyricsWorker.parse(record or {}).lines
        except LyricsLimitError:
            return []
        # One line can still be synchronized when it includes real word cues.
        return lines if (any(line.words for line in lines)
                         or len({line.time for line in lines if line.text}) >= 2) else []

    @staticmethod
    def track_key(track):
        try:
            duration = float(track.duration)
            duration = round(duration) if math.isfinite(duration) and duration >= 0 else 0
        except (TypeError, ValueError, OverflowError):
            duration = 0
        return (*track.key, duration)

    @staticmethod
    def result_for(record):
        if not record:
            return Lyrics(message="No timed lyrics found. You can import a lyrics file.")
        result = LyricsWorker.parse(record)
        # One line at one instant cannot synchronize a complete recording.
        if not result.has_word_timing and len({line.time for line in result.lines if line.text}) < 2:
            result.lines = []
            if record.get("instrumental"):
                result.message = "No words needed. This track is instrumental."
            elif record.get("plainLyrics") or record.get("syncedLyrics"):
                result.message = "Only untimed lyrics are available. Import a lyrics file to sync this track."
            else:
                result.message = "No timed lyrics found. You can import a lyrics file."
        result.source_id = record_id(record)
        result.selected_record = candidate_metadata(record, result)
        if isinstance(record.get("credit"), dict):
            result.lines = credit_line(result.lines, record["credit"], record["duration"])
        return result

    def gather(self, track, generation, all_choices=False):
        """The strict lookup, then the same song under other credits, then without trusting its length.

        Catalogues disagree about how a song's artists are listed and whether its title names the
        film it is from, so a song with no timed match is asked for once more by its plain title
        and lead artist, with its length held closer.

        The last pass is for a web player only.

        A browser tab can report a length far from the recording's (Brave gave 12:41 for a 5:35
        song), which the three-second gate would reject. The relaxed pass still demands the same
        title, artist and version, and is never used for an app that reports its own length.
        """
        memo = {}
        pairs = self.collect(track, generation, all_choices, memo=memo)
        if pairs is not None and track.duration and not any(result.lines for _, result in pairs):
            strict_state = self.choice_state()
            relaxed = self.collect(track, generation, all_choices, memo=memo, relaxed=True)
            if relaxed is None:
                return None
            if any(result.lines for _, result in relaxed):
                return relaxed
            self.restore_choices(strict_state)
        if (pairs is None or not getattr(track, "browser", False) or not track.duration
                or any(result.lines for _, result in pairs) or self.obsolete(generation)):
            return pairs
        strict_state = self.choice_state()
        loose = self.collect(track, generation, all_choices, loose=True, memo=memo)
        if loose is not None and any(result.lines for _, result in loose):
            return loose
        self.restore_choices(strict_state)
        return pairs if loose is not None else None

    def choice_state(self):
        return self.choice_key, self.choice_records, self.choice_loose, self.choice_relaxed

    def restore_choices(self, state):
        self.choice_key, self.choice_records, self.choice_loose, self.choice_relaxed = state

    def collect(self, track, generation, all_choices=False, loose=False, memo=None, relaxed=False):
        """Bound requests and retained payloads, and keep stale work off the UI."""
        match = replace(track, duration=0) if loose else track
        memo = {} if memo is None else memo

        def request(endpoint, params):
            key = (endpoint, tuple(sorted(params.items())))
            if key not in memo:
                memo[key] = self.request(endpoint, params)
            return memo[key]
        records_by_key = {}
        parsed = {}
        record_sizes = {}
        payload_bytes = 0

        def candidate_rank(identity, record, result):
            return (not bool(result.lines), *album_rank(record, match)[:2],
                    not result.has_word_timing, not bool(record.get("instrumental")),
                    not bool(record.get("plainLyrics")), str(identity))

        def add(record):
            nonlocal payload_bytes
            if not recording_match(record, match, relaxed):
                return
            album = record.get("albumName")
            identity = record_id(record) or (record["trackName"], record["artistName"],
                                              album if isinstance(album, str) else "", float(record["duration"]))
            if identity in records_by_key:
                return
            size = len(json.dumps(record, ensure_ascii=False).encode("utf-8"))
            if size > MAX_LYRICS_RESPONSE_BYTES:
                return
            try:
                result = self.result_for(record)
            except (LyricsLimitError, ValueError, TypeError):
                return
            worst = None
            if len(records_by_key) >= MAX_CHOICES:
                worst = max(records_by_key, key=lambda key:
                            candidate_rank(key, records_by_key[key], parsed[key]))
                if candidate_rank(identity, record, result) >= candidate_rank(worst, records_by_key[worst], parsed[worst]):
                    return
            released = record_sizes[worst] if worst is not None else 0
            if payload_bytes - released + size > MAX_LYRICS_RESPONSE_BYTES:
                return
            if worst is not None:
                payload_bytes -= record_sizes.pop(worst)
                del records_by_key[worst]
                del parsed[worst]
            payload_bytes += size
            records_by_key[identity] = record
            parsed[identity] = result
            record_sizes[identity] = size

        artist = first_credit(track.artist) if relaxed else track.artist
        variants = list(dict.fromkeys((plain_title(track.title), track.title))) if relaxed else title_search_variants(track.title)[:3]
        for variant in variants:
            if self.obsolete(generation):
                return None
            records = request("search", {"track_name": variant, "artist_name": artist}) or []
            if self.obsolete(generation):
                return None
            if isinstance(records, list):
                eligible = [item for item in records[:MAX_SEARCH_RECORDS] if recording_match(item, match, relaxed)]
                for record in sorted(eligible, key=lambda item: album_rank(item, match)):
                    add(record)
            if not all_choices and any(item.lines for item in parsed.values()):
                break
        if not relaxed and not any(item.lines for item in parsed.values()):
            if self.obsolete(generation):
                return None
            params = {"track_name": track.title, "artist_name": track.artist}
            if track.album:
                params["album_name"] = track.album
            if 1 <= match.duration <= 3600:
                params["duration"] = round(match.duration, 3)
            add(request("get", params))
            if self.obsolete(generation):
                return None
        ordered = sorted(records_by_key, key=lambda key:
                         candidate_rank(key, records_by_key[key], parsed[key]))
        pairs = [(records_by_key[key], parsed[key]) for key in ordered]
        if self.obsolete(generation):
            return None
        # Only the current recording's alternatives are retained: no growing
        # catalogue cache of raw lyric responses across a listening session.
        self.choice_key = self.track_key(track)
        self.choice_records = {record_id(record): record for record, _ in pairs if record_id(record)}
        self.choice_loose = loose
        self.choice_relaxed = relaxed
        return pairs

    def ask(self, source, track, stop):
        """One other source's version of this recording, as (record, lyrics), or None."""
        record = source.find(track, stop)
        if record is None and getattr(track, "browser", False) and track.duration and not stop():
            record = source.find(replace(track, duration=0), stop)   # as in gather: a tab's length may be wrong
        if record is None:
            return None
        try:
            result = self.result_for(record)
        except (LyricsLimitError, ValueError, TypeError):
            log.warning("%s sent lyrics Halo cannot read", source.name)
            return None
        return (record, result) if result.lines else None

    def ask_all(self, track, stop):
        return [in_background(self.ask, source, track, stop) for source in self.sources]

    @staticmethod
    def answers(futures):
        """What the finished lookups found, in the sources' own order."""
        found = [future.result() for future in futures if future.done() and future.exception() is None]
        return [answer for answer in found if answer is not None]

    @classmethod
    def word_timed(cls, record):
        return any(line.words for line in cls.timed_lines(record))

    def choose(self, lrclib, others, waiting, late):
        """The lyrics to show from the answers so far, or None to keep waiting.

        lrclib is None until it answers; waiting says another source has yet to; late that the song
        has waited long enough for better ones. Whatever is shown stays for the whole song.
        """
        timed = next((result for record, result in others if self.word_timed(record)), None)
        if lrclib is None:
            # A song LRCLIB lacks takes it several searches to say so.
            return (timed or (others[0][1] if others else None)) if late else None
        result, failed = lrclib
        if result is None:
            return None     # the song changed while it was answering
        if result.lines:
            if result.has_word_timing:
                return result
            for record, other in others:
                if self.word_timed(record) and agrees(self.timed_lines(record), result.lines):
                    other.candidates = result.candidates
                    return other
            return result if late or not waiting else None
        if not failed and "instrumental" in result.message:
            return result
        if timed or (others and (late or not waiting)):
            return timed or others[0][1]
        return None if waiting else result

    @Slot(object, int)
    def list_choices(self, track, generation):
        if self.obsolete(generation):
            return
        pairs = []
        asked = self.ask_all(track, lambda: self.obsolete(generation))
        if time.monotonic() >= self.retry_after:
            try:
                with self.lrclib:
                    pairs = self.gather(track, generation, all_choices=True)
                if pairs is None or self.obsolete(generation):
                    return
            except Exception:
                log.exception("Lyrics alternatives lookup failed")
                pairs = []
        while not self.obsolete(generation) and wait(asked, timeout=.1).not_done:
            pass
        if self.obsolete(generation):
            return
        others = sorted(self.answers(asked), key=lambda pair: not self.word_timed(pair[0]))
        if self.choice_key != self.track_key(track) or not pairs:
            self.choice_key, self.choice_records, self.choice_loose = self.track_key(track), {}, False
        self.choice_records = {**self.choice_records, **{record_id(record): record for record, _ in others}}
        choices = [candidate_metadata(record, lyrics) for record, lyrics in [*pairs[:1], *others, *pairs[1:]]
                   if record_id(record)]
        if not self.obsolete(generation):
            self.choices_ready.emit(generation, choices)

    @Slot(object, int, str)
    def select_candidate(self, track, generation, identity):
        if self.obsolete(generation):
            return
        record = self.choice_records.get(str(identity)) if self.choice_key == self.track_key(track) else None
        # Another source's record passed its own check for this same recording when it was found.
        if not record or (not record.get("credit") and not recording_match(
                record, replace(track, duration=0) if self.choice_loose else track, self.choice_relaxed)):
            result = Lyrics(message="That lyrics choice is no longer available. Open Wrong lyrics again.")
        else:
            try:
                result = self.result_for(record)
                result.candidates = [candidate_metadata(item, self.result_for(item))
                                     for item in self.choice_records.values()]
            except (LyricsLimitError, ValueError, TypeError):
                result = Lyrics(message="That lyrics choice could not be loaded. Try another version.")
        if not self.obsolete(generation):
            self.ready.emit(generation, result)

    def trim_cache(self):
        while len(self.cache) > 80:
            self.cache.pop(next(iter(self.cache)))

    def request(self, endpoint, params):
        from urllib.parse import urlencode
        delay = self.last_request + .3 - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        self.last_request = time.monotonic()
        request = Request("https://lrclib.net/api/" + endpoint + "?" + urlencode(params),
                          headers={"User-Agent": "Halo/0.1 (Windows music companion; https://lrclib.net/docs)",
                                   "Accept": "application/json"})
        try:
            with urlopen(request, timeout=8) as response:
                data = response.read(MAX_LYRICS_RESPONSE_BYTES + 1)
                if len(data) > MAX_LYRICS_RESPONSE_BYTES:
                    raise LyricsLimitError()
                return json.loads(data)
        except HTTPError as error:
            if error.code == 404:
                return None
            if error.code in (429, 503):
                try:
                    seconds = max(1, float(error.headers.get("Retry-After", "60")))
                except ValueError:
                    seconds = 60
                self.retry_after = time.monotonic() + seconds
            raise

    @Slot(object, int)
    def fetch(self, track: Track, generation: int):
        # Requests are serialized in this worker. UI rejects obsolete generations.
        if self.obsolete(generation):
            return
        key = self.track_key(track)
        if key in self.cache:
            self.ready.emit(generation, self.cache[key])
            return
        if not self.sources:
            result, _ = self.from_lrclib(track, generation)
            complete = True
        else:
            result, complete = self.together(track, generation)
        if result is None or self.obsolete(generation):
            return
        # A song shown before every source had answered is looked up afresh the next time it plays.
        if complete and (result.lines or "instrumental" in result.message):
            self.cache[key] = result
        self.trim_cache()
        self.ready.emit(generation, result)

    def together(self, track, generation):
        """Ask every source at once: (the lyrics to show, whether every answer was considered)."""
        started = time.monotonic()
        skipping, self.last_fetch = started - self.last_fetch < SKIPPING_SECONDS, started
        while skipping and time.monotonic() - started < SETTLE_SECONDS:
            # Songs being skipped through are not worth three services' time.
            if self.obsolete(generation):
                return None, False
            time.sleep(.05)
        settled = threading.Event()

        def stop():
            return settled.is_set() or self.obsolete(generation)
        try:
            lrclib = in_background(self.from_lrclib, track, generation, stop)
            asked = self.ask_all(track, stop)
            show_at = started + SHOW_WITHIN
            while not self.obsolete(generation):
                pending = [future for future in (lrclib, *asked) if not future.done()]
                late = time.monotonic() >= show_at
                result = self.choose(lrclib.result() if lrclib.done() else None, self.answers(asked),
                                     any(future in pending for future in asked), late)
                if result is not None:
                    return result, not pending or result.has_word_timing
                if not pending:
                    break
                left = show_at - time.monotonic()
                wait(pending, timeout=min(.1, left) if left > 0 else .1, return_when=FIRST_COMPLETED)
            return None, False
        finally:
            settled.set()

    def from_lrclib(self, track, generation, stop=lambda: False):
        """(lyrics, whether the service failed); no lyrics at all when the song has already changed."""
        if time.monotonic() < self.retry_after:
            return Lyrics(message="Lyrics service is busy. Try again shortly."), True
        try:
            with self.lrclib:
                pairs = None if stop() else self.gather(track, generation)
            if pairs is None or self.obsolete(generation):
                return None, False
            record, result = pairs[0] if pairs else (None, self.result_for(None))
            result.candidates = [candidate_metadata(item, lyrics) for item, lyrics in pairs if record_id(item)]
            return result, False
        except LyricsLimitError as error:
            result = Lyrics(message=str(error))
        except HTTPError as error:
            log.warning("Lyrics service returned HTTP %s", error.code)
            result = Lyrics(message="Lyrics service is temporarily unavailable. Use Retry lyrics in a moment."
                            if error.code in (429, 503) else "Lyrics lookup failed. Try again or import an .lrc file.")
        except Exception as error:
            log.exception("Lyrics lookup failed")
            if self.sources and isinstance(error, OSError):
                # Unreachable: let the next songs go straight to the other sources for a moment.
                self.retry_after = time.monotonic() + UNREACHABLE_SECONDS
            result = Lyrics(message="Couldn't reach the lyrics service. Check your connection or import an .lrc file.")
        return result, True
