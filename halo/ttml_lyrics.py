"""Bounded reader for TTML lyrics: line, word and syllable timing."""
from dataclasses import replace
import re
import xml.etree.ElementTree as ElementTree

from .models import (LyricLine, LyricWord, LyricsLimitError, validate_lyric_lines, MAX_LYRIC_CUES,
                     MAX_LYRIC_LINE_CHARS, MAX_LYRIC_WORDS_PER_LINE)

MAX_TTML_BYTES = 1024 * 1024
MAX_DEPTH = 12
_CLOCK = re.compile(r"(?:(\d{1,2}):)?(?:(\d{1,3}):)?(\d{1,5}(?:\.\d{1,6})?)")
_OFFSET = re.compile(r"(\d{1,8}(?:\.\d{1,6})?)(h|ms|m|s)")
_UNITS = {"h": 3600, "m": 60, "s": 1, "ms": .001}
# Translations and romanised copies repeat the line; background vocals overlap it.
_COPIES = {"x-translation", "x-roman"}
_BACKGROUND = "x-bg"


def seconds(value):
    """A TTML time: 1:02:03.4, 2:03.4, 3.4, 3.4s or 340ms. None when absent or unreadable."""
    value = (value or "").strip()
    offset = _OFFSET.fullmatch(value)
    if offset:
        return float(offset.group(1)) * _UNITS[offset.group(2)]
    clock = _CLOCK.fullmatch(value)
    if not clock:
        return None
    first, second, last = clock.groups()
    if second is None:
        first, second = None, first
    return int(first or 0) * 3600 + int(second or 0) * 60 + float(last)


def _local(name):
    return name.rsplit("}", 1)[-1] if isinstance(name, str) else ""


def _role(element):
    return next((value for key, value in element.attrib.items() if _local(key) == "role"), "")


def _pieces(element, background, depth=0):
    """The line's text in order, as [text, start, end]; start is None for text outside a timed span."""
    if depth > MAX_DEPTH:
        raise LyricsLimitError()
    if element.text:
        yield [element.text, None, None]
    for child in element:
        role = _role(child)
        if role in _COPIES or (role == _BACKGROUND and not background):
            pass
        elif _local(child.tag) == "br":
            yield [" ", None, None]
        elif seconds(child.get("begin")) is not None and not any(
                seconds(item.get("begin")) is not None for item in child.iter() if item is not child):
            yield ["".join(child.itertext()), seconds(child.get("begin")), seconds(child.get("end"))]
        else:
            yield from _pieces(child, background, depth + 1)
        if child.tail:
            yield [child.tail, None, None]


def _segments(element, background):
    """Join untimed text (the spaces between words) onto the timed piece before it."""
    result, lead = [], ""
    for text, start, end in _pieces(element, background):
        text = re.sub(r"\s+", " ", text)
        if start is None:
            if result:
                result[-1][0] += text
            else:
                lead += text
        elif text:
            result.append([lead + text, start, end])
            lead = ""
        if len(result) > MAX_LYRIC_WORDS_PER_LINE:
            raise LyricsLimitError()
    if not result:
        return re.sub(r"\s+", " ", lead).strip(), []
    # One space at most where two pieces meet, and none at either end of the line.
    for before, after in zip(result, result[1:]):
        if before[0].endswith(" "):
            after[0] = after[0].lstrip(" ")
    result[0][0] = result[0][0].lstrip(" ")
    result[-1][0] = result[-1][0].rstrip(" ")
    result = [piece for piece in result if piece[0]]
    return "".join(piece[0] for piece in result), result


# Scripts written without spaces: Thai to Myanmar, Khmer, Japanese and Chinese.
_UNSPACED = re.compile(r"[\u0e00-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff]")


def whole_words(line):
    """Join the syllables of each word: Halo's lyric styles show and light one word at a time."""
    words = []
    for piece in line.words:
        before = words[-1] if words else None
        if (before is not None and before.text and piece.text and not before.text[-1].isspace()
                and not piece.text[0].isspace() and not _UNSPACED.match(before.text[-1])
                and not _UNSPACED.match(piece.text[0])):
            words[-1] = LyricWord(before.text + piece.text, before.start, piece.end)
        else:
            words.append(piece)
    return replace(line, words=tuple(words))


def _line(element):
    text, pieces = _segments(element, background=False)
    if not text:
        text, pieces = _segments(element, background=True)
    if len(text) > MAX_LYRIC_LINE_CHARS:
        raise LyricsLimitError()
    start, end = seconds(element.get("begin")), seconds(element.get("end"))
    if start is None and pieces:
        start = pieces[0][1]
    if start is None or not text:
        return None
    if end is not None and end < start:
        end = None
    words, previous = [], -1
    for piece, begin, finish in pieces:
        if begin < previous or (finish is not None and finish < begin):
            words = []      # unusable word times: keep the line's own
            break
        previous = begin
        words.append(LyricWord(piece, begin, finish))
    return LyricLine(start, text, tuple(words), end)


def parse_ttml(text):
    """Every timed line, in order. Untimed TTML gives an empty list."""
    if not isinstance(text, str) or len(text) > MAX_TTML_BYTES or len(text.encode("utf-8")) > MAX_TTML_BYTES:
        raise LyricsLimitError()
    # Lyrics never need a document type, and one is how an XML file expands without limit.
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)", text, re.I):
        raise ValueError("TTML document types are unsupported.")
    try:
        root = ElementTree.fromstring(text.lstrip("\ufeff \r\n\t"))
    except ElementTree.ParseError as error:
        raise ValueError("Invalid TTML.") from error
    lines = []
    for element in root.iter():
        if _local(element.tag) == "p":
            line = _line(element)
            if line is not None:
                lines.append(line)
                if len(lines) > MAX_LYRIC_CUES:
                    raise LyricsLimitError()
    lines.sort(key=lambda line: line.time)
    validate_lyric_lines(lines)
    return lines
