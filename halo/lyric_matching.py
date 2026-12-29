"""Conservative recording identity and presentation for the lyrics catalogue."""
import math
import re
from .models import eligible_match, normalize_name, normalize_title

MAX_METADATA_CHARS = 2000


def _bracketed_labels(text):
    # Excluding openers avoids repeatedly scanning the same suffix when a
    # catalogue field contains a long run of unmatched opening brackets.
    return re.findall(r"[\[(]([^\[\]()]+)[\])]", text)


# These change the performance/edit, unlike a compilation or deluxe album name.
_VERSIONS = {
    "live": r"\blive\b", "acoustic": r"\bacoustic\b|\bunplugged\b",
    "remix": r"\bremix(?:ed)?\b", "karaoke": r"\bkaraoke\b",
    "instrumental": r"\binstrumental\b", "radio edit": r"\bradio\s+(?:edit|version)\b",
    "edit": r"\bedit(?:ed)?\b", "cover": r"\bcover(?:s)?\b|\btribute\b",
    "extended": r"\bextended\b", "slowed": r"\bslowed\b",
    "sped up": r"\bsped\s*up\b|\bspeed\s*up\b",
}


def version_labels(title, album=""):
    title = title[:MAX_METADATA_CHARS] if isinstance(title, str) else ""
    album = album[:MAX_METADATA_CHARS] if isinstance(album, str) else ""
    # Album-level Live At/From/In and explicit bracketed labels are reliable
    # hints; arbitrary words in album names (e.g. Live Through This) are not.
    album_tags = " ".join(_bracketed_labels(album))
    if re.search(r"\blive\s+(?:at|from|in)\b", album, re.I) or album.casefold().strip() == "live":
        album_tags += " live"
    if album.casefold().strip() in {"acoustic", "unplugged", "instrumental", "karaoke"}:
        album_tags += " " + album
    # A song called Live Forever is not itself a live-performance label.
    title_tags = " ".join(_bracketed_labels(title))
    title_tags += " " + " ".join(re.split(r"(?<!\s)\s+[–—-]\s+", title)[1:])
    text = title_tags + " " + album_tags
    return frozenset(name for name, pattern in _VERSIONS.items() if re.search(pattern, text, re.I))


# Words a catalogue adds to a title without changing the recording: the film it is from,
# who else sings on it, or that it was remastered.
_TITLE_NOTES = r"(?:from|feat\.?|ft\.?|featuring|with)\b|(?:\d{4}\s+)?(?:digital(?:ly)?\s+)?remaster(?:ed)?\b"
_CREDIT_BREAKS = re.compile(r"\s*[,;&/、]\s*|\s+(?:feat\.?|ft\.?|featuring|with|and|x)\s+", re.I)
RELAXED_SECONDS = 2


def plain_title(title):
    """The song's own name, without a note about its film, its guests or a remaster."""
    text = re.sub(r"\s*[\[(]\s*(?:" + _TITLE_NOTES + r")[^\[\]()]*[\])]", "", title, flags=re.I)
    text = re.sub(r"\s+[–—-]\s+(?:" + _TITLE_NOTES + r").*$", "", text, flags=re.I)
    return text.strip() or title


def credited_names(artist):
    names = (normalize_name(name) for name in _CREDIT_BREAKS.split(artist.lstrip("\ufeff")))
    return list(dict.fromkeys(name for name in names if name))


def first_credit(artist):
    """The lead artist as written, for a search that lists one name."""
    return next((name.strip() for name in _CREDIT_BREAKS.split(artist) if name.strip()), artist)


def same_credits(one, other):
    """True when one credit list is inside the other, or they share two or more artists."""
    one, other = set(credited_names(one)), set(credited_names(other))
    shared = one & other
    return bool(shared) and (len(shared) >= 2 or len(shared) == min(len(one), len(other)))


def _relaxed_match(record, track):
    """The same song when two catalogues list its artists or its film differently.

    Fewer words have to agree, so the length has to agree more closely, and must be known.
    """
    title, artist = record.get("trackName"), record.get("artistName")
    if not isinstance(title, str) or not isinstance(artist, str):
        return False
    duration = float(record.get("duration"))
    wanted = normalize_title(plain_title(track.title))
    return (bool(wanted) and math.isfinite(duration) and track.duration > 0
            and abs(duration - track.duration) <= RELAXED_SECONDS
            and normalize_title(plain_title(title)) == wanted and same_credits(artist, track.artist))


def recording_match(record, track, relaxed=False):
    """Every lookup route must pass the same artist/title/duration/version gate."""
    try:
        if not isinstance(record, dict):
            return False
        # Reject rather than truncate for identity checks, so a hidden version
        # suffix cannot turn an oversized field into an apparently exact match.
        metadata = [record.get(key) for key in ("trackName", "artistName", "albumName")]
        metadata += [track.title, track.artist, track.album]
        if any(value is not None and (not isinstance(value, str) or len(value) > MAX_METADATA_CHARS)
               for value in metadata):
            return False
        if not isinstance(track.duration, (int, float)) or not math.isfinite(track.duration) or track.duration < 0:
            return False
        if isinstance(record, dict) and isinstance(record.get("duration"), bool):
            return False
        return ((eligible_match(record, track) or (relaxed and _relaxed_match(record, track)))
                and version_labels(record.get("trackName"), record.get("albumName"))
                == version_labels(track.title, track.album))
    except (TypeError, ValueError, OverflowError):
        return False


# LRCLIB's ids are bare numbers; every other source's carry its name.
_SOURCE_ID = re.compile(r"unison:[1-9][0-9]{0,17}|lrc\.red:[A-Z0-9]{12}")


def record_id(record):
    value = record.get("id")
    if isinstance(value, bool):
        return ""
    text = str(value)
    if _SOURCE_ID.fullmatch(text):
        return text
    return text if text.isascii() and text.isdecimal() and 0 < len(text) <= 18 and int(text) > 0 else ""


def album_rank(record, track):
    album = record.get("albumName")
    album = album if isinstance(album, str) else ""
    exact = bool(track.album) and normalize_name(album) == normalize_name(track.album)
    duration = float(record["duration"])
    delta = abs(duration - track.duration) if track.duration and math.isfinite(track.duration) else 0
    return (not exact, delta, record_id(record))


def candidate_metadata(record, lyrics):
    def clean(key):
        value = record.get(key)
        return value[:500] if isinstance(value, str) else ""
    return {"id": record_id(record), "title": clean("trackName"), "artist": clean("artistName"),
            "album": clean("albumName"), "duration": float(record["duration"]),
            "timed": bool(lyrics.lines),
            "word_synced": any(bool(getattr(line, "words", ())) for line in lyrics.lines),
            "preview": " / ".join(line.text for line in lyrics.lines[:2])[:200],
            **({"credit": record["credit"]} if isinstance(record.get("credit"), dict) else {})}
