"""Lyrics beyond LRCLIB, asked at the same time as it whenever a song starts.

Each source returns records in LRCLIB's shape, so every one passes the same recording check.

Unison: https://docs.betterlyrics.org/unison (free for people and unsold projects; credit required)
lrc.red, formerly BiniLyrics: https://lrc.red/api (needs a contact address; credit required)
"""
from difflib import SequenceMatcher
from html import escape
import json
import logging
import re
import time
from statistics import median
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from .lyric_matching import first_credit, plain_title, recording_match
from .models import LyricLine, LyricWord

log = logging.getLogger(__name__)
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
TIMEOUT = 5
QUIET_SECONDS = 60
USER_AGENT = "Halo (Windows music companion)"

# lrc.red asks every app for a link and an email address. This is the only place they are set;
# leaving it empty turns lrc.red off.
LRC_RED_CONTACT = "https://github.com/lmaoitsatharv/halo; halo.musicapp@gmail.com"


class LyricsSource:
    """One service. After a failure it is left alone for a while, so it never holds up a song."""
    name = ""
    agent = USER_AGENT

    def __init__(self):
        self.quiet_until = 0.0

    def request(self, url):
        request = Request(url, headers={"User-Agent": self.agent, "Accept": "*/*"})
        with urlopen(request, timeout=TIMEOUT) as response:
            data = response.read(MAX_RESPONSE_BYTES + 1)
        if len(data) > MAX_RESPONSE_BYTES:
            raise ValueError("The lyrics response is too large.")
        return data.decode("utf-8")

    def find(self, track, stop=lambda: False):
        """The service's record of this recording, or None. Never raises.

        stop says the answer is no longer needed, so a lookup in several steps can end early.
        """
        if time.monotonic() < self.quiet_until or not track.title or not track.artist:
            return None
        try:
            record = self.lookup(track, stop)
        except HTTPError as error:
            if error.code != 404:
                self._rest(error)
            return None
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as error:
            self._rest(error)
            return None
        return record if record and recording_match(record, track, relaxed=True) else None

    def _rest(self, error):
        wait = QUIET_SECONDS
        if isinstance(error, HTTPError):
            try:
                wait = min(3600, max(1, float(error.headers.get("Retry-After", wait))))
            except (TypeError, ValueError, AttributeError):
                pass
        self.quiet_until = time.monotonic() + wait
        log.warning("%s lookup failed: %s", self.name, type(error).__name__)

    def lookup(self, track, stop):
        raise NotImplementedError


class Unison(LyricsSource):
    name = "Unison"
    site = "https://unison.betterlyrics.org"

    def lookup(self, track, stop):
        for title in dict.fromkeys((track.title, plain_title(track.title))):
            if stop():
                return None
            params = {"song": title, "artist": first_credit(track.artist)}
            if track.duration:
                params["duration"] = round(track.duration)
            try:
                answer = json.loads(self.request(self.site + "/lyrics?" + urlencode(params)))
            except HTTPError as error:
                if error.code == 404:
                    continue
                raise
            record = self.record(answer["data"], track)
            if record:
                return record
        return None

    def record(self, data, track):
        number, words, kind = data["id"], data.get("lyrics"), data.get("format")
        if (data.get("matchedBy") != "song_artist" or type(number) is not int or not isinstance(words, str)
                or data.get("syncType") not in ("richsync", "linesync") or kind not in ("ttml", "lrc")):
            return None
        # Unison compares the length itself (within two seconds) and does not send it back.
        return {"id": f"unison:{number}", "trackName": data.get("song"), "artistName": data.get("artist"),
                "albumName": data.get("album"), "duration": track.duration,
                "ttml" if kind == "ttml" else "syncedLyrics": words, "credit": self.credit(data)}

    def credit(self, data):
        video, person = data.get("videoId"), data.get("submitter") or {}
        credit = {"source": "Unison", "url": self.site}
        if isinstance(video, str) and re.fullmatch(r"[\w-]{5,20}", video, re.ASCII):
            credit["url"] = f"{self.site}/song/{video}"
        name, key = person.get("displayName"), person.get("keyId")
        if isinstance(name, str) and name.strip():
            credit["by"] = " ".join(name.split())[:60]
            if isinstance(key, str) and re.fullmatch(r"[0-9a-f]{16,128}", key):
                credit["by_url"] = f"{self.site}/curator/{key}"
        return credit


class LrcRed(LyricsSource):
    name = "lrc.red"
    site = "https://lrc.red"

    def __init__(self, contact):
        super().__init__()
        self.agent = f"Halo ({contact})"

    def lookup(self, track, stop):
        query = f"{plain_title(track.title)} {first_credit(track.artist)}"
        hits = json.loads(self.request(f"{self.site}/search.json?q={quote(query)}"))["hits"]
        records = [record for record in map(self.record, hits[:50])
                   if record and recording_match(record, track, relaxed=True)]
        records.sort(key=lambda record: abs(record["duration"] - track.duration) if track.duration else 0)
        for record in records[:2]:
            if stop():
                return None
            code = record["id"].partition(":")[2]
            text = self.request(f"{self.site}/s/{code}.lyricsfile.yaml")
            if re.search(r"^lines:", text, re.M):
                return {**record, "lyricsfile": text}
        return None

    def record(self, hit):
        code = hit.get("isrc")
        if not isinstance(code, str) or not re.fullmatch(r"[A-Z0-9]{12}", code):
            return None
        return {"id": f"lrc.red:{code}", "trackName": hit.get("title"), "artistName": hit.get("artist"),
                "albumName": hit.get("album"), "duration": float(hit["duration"]),
                "credit": {"source": "lrc.red", "url": f"{self.site}/s/{code}"}}


def default_sources():
    return [Unison(), *([LrcRed(LRC_RED_CONTACT)] if LRC_RED_CONTACT else [])]


# --- Is a word-timed version the same performance as the line-timed one already showing? ---

_CJK = "\u3040-\u30ff\u3400-\u9fff"


def _spoken(text):
    """The words of a line; Japanese and Chinese, written without spaces, go character by character."""
    return re.findall(rf"[{_CJK}]|[^\W{_CJK}]+", text.casefold().replace("'", "").replace("’", ""))


def agrees(candidate, shown):
    """True when both have the same words at the same moments, so swapping them only adds detail."""
    theirs, times = [], []
    for line in candidate:
        for piece in line.words or (LyricWord(line.text, line.time),):
            for word in _spoken(piece.text):
                theirs.append(word)
                times.append(piece.start)
    ours, starts = [], {}
    for line in shown:
        words = _spoken(line.text)
        if words:
            starts[len(ours)] = line.time
            ours.extend(words)
    if not ours or not theirs or len(ours) > 5000 or len(theirs) > 5000:
        return False
    blocks = SequenceMatcher(None, ours, theirs, autojunk=False).get_matching_blocks()
    # It may add backing vocals, but not drop much of what is showing.
    shared = sum(block.size for block in blocks)
    if shared < .75 * len(ours) or shared < .7 * len(theirs):
        return False
    drift = [abs(times[block.b + at - block.a] - starts[at])
             for block in blocks for at in range(block.a, block.a + block.size) if at in starts]
    return (len(drift) >= max(2, .5 * len(starts)) and median(drift) <= .6
            and sum(value <= 1.5 for value in drift) >= .95 * len(drift))


# --- Credit, which both services ask for wherever their lyrics are shown ---

def _credit(lyrics):
    credit = getattr(lyrics, "selected_record", {}).get("credit")
    return credit if isinstance(credit, dict) and isinstance(credit.get("source"), str) else None


def credit_text(credit):
    by = credit.get("by")
    return f"Lyrics from {credit['source']}" + (f", submitted by {by}" if isinstance(by, str) and by else "")


def credit_line(lines, credit, duration):
    """The credit as the closing line, a moment after the last words, in whichever style is on."""
    if not lines:
        return lines
    last = max(max(line.end or 0, line.time, *(word.end or word.start for word in line.words)) for line in lines)
    if not any(line.end or line.words for line in lines):
        last += 4       # only line starts are known: let the last one be sung
    room = duration - last if duration else 10
    start = last + (2 if room >= 6 else max(.2, room / 4) if room > 0 else .2)
    text = credit_text(credit)
    pieces = re.findall(r"\S+\s*", text)
    # Word times only beside other word times: line-synced lyrics must still count as line-synced.
    words = tuple(LyricWord(piece, start + index * .12, start + (index + 1) * .12)
                  for index, piece in enumerate(pieces)) if any(line.words for line in lines) else ()
    return [*lines, LyricLine(start, text, words, start + 6)]


def credit_html(lyrics, color="#55625e"):
    """The same credit with its links, or an empty string for lyrics that need none."""
    credit = _credit(lyrics)
    if credit is None or not lyrics.lines:
        return ""

    def link(url, text):
        safe = isinstance(url, str) and re.fullmatch(r"https://(?:unison\.betterlyrics\.org|lrc\.red)(?:/[\w./-]*)?",
                                                     url, re.ASCII)
        return f'<a href="{url}" style="color: {color};">{escape(text)}</a>' if safe else escape(text)
    by = credit.get("by")
    return (link(credit.get("url"), f"Lyrics from {credit['source']}")
            + (f" · submitted by {link(credit.get('by_url'), by)}" if isinstance(by, str) and by else ""))
