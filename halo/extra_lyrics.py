"""Optional native lyric compositions for Halo's mode library.

The catalogue is importable before lyric_rendering has finished initialising.
All glyph shaping, source timing and bounded caches stay on the shared canvas.
Afterimage and Strata are filmed: filmed.py knows their stages.
"""
from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor

from .code_lyrics import CODE, CODE_COLOUR, paint_code
from .filmed import FILMED, FILMED_LYRIC_STYLES, paint_filmed
from .mode_catalog import Mode


EXTRA_LYRIC_STYLES = (
    Mode("lyric_afterimage", "Afterimage", "Words thrown at you white-hot, and their ghosts that stay burned in your eyes.", "Edits"),
    Mode("lyric_strata", "Strata", "Solid letters in a canyon of coloured card, and a camera that flies on into it with every line.", "Edits"),
    Mode("lyric_cascade", "Cascade", "Words climb a rising stack, the newest large and lit on a bold block.", "Word by word"),
    Mode("lyric_starline", "Starline", "Each word lands as a star, and a bright thread draws the verse into a map.", "Word by word"),
    Mode("lyric_neon", "Neon", "A line of unlit glass tubes that strike on word by word in the album's colour.", "Whole lines"),
    Mode("lyric_impact", "Impact", "One huge word at a time, thrown at the screen with a shockwave and a colour split.", "Word by word"),
)
# Painted through this module like the optional ones, but part of every collection.
INCLUDED_LYRIC_STYLES = (
    Mode(CODE, "Code", "The song typed live into a code editor in orange and white, with a camera chasing the cursor.", "Edits"),
    Mode(CODE_COLOUR, "Code colour", "Code in your song's own colours, changing with every song like the rest of Halo.", "Edits"),
) + FILMED_LYRIC_STYLES


def _clamp(value, low=0., high=1.):
    return min(high, max(low, value))


def _smooth(value):
    value = _clamp(value)
    return value * value * (3 - 2 * value)


def _alpha(colour, opacity):
    value = QColor(colour)
    value.setAlphaF(_clamp(opacity))
    return value


def _mix(a, b, amount):
    amount = _clamp(amount)
    return QColor.fromRgbF(a.redF() + (b.redF() - a.redF()) * amount,
                          a.greenF() + (b.greenF() - a.greenF()) * amount,
                          a.blueF() + (b.blueF() - a.blueF()) * amount)


def _phase(canvas, style, motion):
    """One bounded decoration clock; even standalone previews freeze on pause."""
    c = canvas.controller
    key = (style, id(c.lyrics.lines), c.generation)
    state = getattr(canvas, "_extra_lyric_motion", None)
    if state is None or state[0] != key:
        phase = 0.
    else:
        phase = state[2]
        if c.track.playing and not getattr(c, "reduced_motion", False):
            phase += _clamp(motion - state[1], 0, .1)
    if getattr(c, "reduced_motion", False):
        phase = 0.
    canvas._extra_lyric_motion = (key, motion, phase)
    return phase


def _hit(canvas, shape, x, y, scale, line):
    if line < 0:
        return
    box = QRectF(x - shape.bounds.width() * scale / 2,
                 y - shape.bounds.height() * scale / 2,
                 shape.bounds.width() * scale, shape.bounds.height() * scale).adjusted(-9, -7, 9, 7)
    box = box.intersected(QRectF(canvas.rect()))
    if box.width() > 0 and box.height() > 0:
        canvas._hit_rows.append((QRectF(box.toAlignedRect()), line))


def _context(lines, index, direction):
    for _ in range(8):
        if not 0 <= index < len(lines):
            break
        if lines[index].text.strip():
            return index
        index += direction
    return None


def _neighbours(canvas, p, index, opacity=1.):
    """Quiet verses above and below, framing the word or the break between them."""
    if opacity < .012:
        return
    c = canvas.controller
    w, h = canvas.width(), canvas.height()
    for context, y in ((_context(c.lyrics.lines, index - 1, -1), h * .14),
                       (_context(c.lyrics.lines, index + 1, 1), h * .86)):
        if context is None:
            continue
        shape = canvas._shape(c.lyrics.lines[context].text, max(1, w * .82), max(1, h * .12),
                              max(10, canvas._base_size() * .34), "center")
        canvas._text(p, shape, w / 2, y, c.primary, .27 * _clamp(opacity))
        if opacity > .4:
            _hit(canvas, shape, w / 2, y, 1, context)


def paint_lyric_mode(canvas, painter, style, index, word_index, fraction, motion, transition):
    """Paint a supported optional mode, using the already advanced lyric state."""
    if style not in (CODE, CODE_COLOUR):
        canvas._code_stage = None      # its page of lettering is only worth keeping while it is shown
    if style not in FILMED:
        canvas._film = None
    if style not in {entry[0] for entry in INCLUDED_LYRIC_STYLES + EXTRA_LYRIC_STYLES}:
        return False
    phase = _phase(canvas, style, motion)
    painter.save()
    painter.setClipRect(QRectF(canvas.rect()), Qt.ClipOperation.IntersectClip)
    if style in (CODE, CODE_COLOUR):
        paint_code(canvas, painter, phase)
    elif style in FILMED:
        paint_filmed(canvas, painter, style, phase)
    else:
        # Imported here because these painters build on this module's helpers.
        from .glow_lyrics import paint_glow_mode
        paint_glow_mode(canvas, painter, style, index, word_index, phase, transition)
    painter.restore()
    return True
