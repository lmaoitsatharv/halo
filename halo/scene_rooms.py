"""Rooms built from the song itself: Flow, Flow lyrics, Vinyl, Horizon and Reflection wallpaper.

Each follows the scene contract in scene_extras: a layout of native child
rectangles plus a painter for everything behind them, so the Immersive room,
the Modes library and the Settings preview all show the real room.
Nothing here is decoration for its own sake: the colours come from the cover,
the motion stops when the music stops, the swell follows the music when Halo
is listening, and Vinyl's tonearm and Horizon's sun follow the song's progress.
Reflection wallpaper, a picture under a moving water surface, is painted by water.py.
"""
from collections import OrderedDict
import math

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPixmap, QRadialGradient

from .deep_space import paint_space, space_layout
from .cassette import layout as cassette_layout, paint_cassette
from .mode_catalog import Mode
from .poster_wall import layout as poster_layout, paint_poster_wall
from .room_light import CoverField, colour, mix, paint_grain, progress, swell, vivid
from .vinyl import layout as vinyl_layout, paint_vinyl
from .wall_words import ROOMS as OWN_WORDS
from .water import paint_water


ROOM_SCENES = (
    Mode("flow", "Flow", "Your cover melts into a slow river of colour that fills the screen and swells with the music.", "Listening room"),
    Mode("flow_lyrics", "Flow lyrics", "Just the words, on Flow's river of colour poured from your cover.", "Lyrics only"),
    Mode("poster_wall", "Poster wall", "Your cover pasted up on a street wall at night. Every new song goes up over the last, and strips tear off as it plays.", "Listening room"),
    Mode("cassette", "Cassette", "A see-through tape with your cover on its label: the reels turn, and the tape winds across as the song plays.", "Listening room"),
    Mode("vinyl", "Vinyl", "A turntable on a desk in the evening, lit in your cover's colours. The words are printed on the wall, the song's name is on a note.", "Scenes"),
    Mode("horizon", "Horizon", "A sun in your song's colours sets over still water as the song plays.", "Scenes"),
    Mode("deep_space", "Deep space", "You drift past a ringed planet made of your cover, and its sun rises as the song goes on.", "Scenes"),
    Mode("water", "Reflection wallpaper", "Your cover under slow, moving water, or your own image or video.", "Lyrics only"),
)

ROOM_CAPTIONS = {
    "flow": "POURED FROM THE COVER",
    "flow_lyrics": "JUST THE WORDS, IN COLOUR",
    "poster_wall": "PASTED OVER THE LAST ONE",
    "cassette": "WOUND TO THE SONG",
    "vinyl": "ON THE TURNTABLE",
    "horizon": "TILL THE SUN GOES DOWN",
    "deep_space": "TILL THE SUN COMES UP",
    "water": "THE COVER, UNDER WATER",
}

# Rooms that are whole scenes, so your own Background (image, video or cover) does not show in them.
OWN_BACKDROP = frozenset({"vinyl", "horizon", "deep_space", "poster_wall"})
# Rooms that show your Background through something of their own, so they are handed it instead of painted over it.
THROUGH_BACKDROP = frozenset({"water"})


def _body(w, h):
    margin = max(28, min(76, round(w * .04)))
    top = 92 if h < 720 else 108
    bottom = max(top + 120, h - (140 if h < 720 else 164))
    return margin, top, bottom, bottom - top


def paint_backdrop(p, rect, scene, background, phase):
    """Your own Background in this room: painted now, or handed on for the room to show. False when there is none."""
    if scene in OWN_BACKDROP:
        return False
    if scene in THROUGH_BACKDROP:
        return background.plate(rect, phase) or False
    return background.paint(p, rect, phase)


def _rect(x, y, width, height):
    return QRect(round(x), round(y), max(1, round(width)), max(1, round(height)))


def _phase(controller, supplied):
    if getattr(controller, "reduced_motion", False):
        return 0.
    if not getattr(controller.track, "playing", False):
        return float(getattr(controller, "motion_time", 0.))
    return float(supplied)


# --- layouts ---------------------------------------------------------------------------

def _corner(w, h):
    """The song in the bottom left corner, under the menu key and level with the player bar.

    The bar stands where it does in every room for as long as both fit (from about 1470 across). In a narrower window
    it gives way: first shorter, then also off the middle.
    """
    w, h = int(w), int(h)
    margin = max(28, min(64, w // 25))          # the menu key's own
    bar_y = h - (124 if h < 720 else 140)
    width = min(940, w - 2 * margin)
    x, y = (w - width) // 2, bar_y + 15         # the glass of the bar is centred 39 down, and the cover on it
    beside = margin + 200 + 16
    if x < beside:
        x, width = beside, w - 2 * beside
        if width < 520:
            width = w - beside - margin
        if width < 440:
            # Smaller than Halo's window can be made: the bar needs the whole row, so the song stands on top of it.
            x, y, width = margin, bar_y - 68, w - 2 * margin
    text_x = margin + 62
    text_width = min(440, (x - 16 if y > bar_y else w - margin) - text_x)
    return {
        "cover": _rect(margin, y, 48, 48),
        "song": _rect(text_x, y - 2, text_width, 19),
        "artist": _rect(text_x, y + 19, text_width, 16),
        "album": _rect(text_x, y + 36, text_width, 14),
        "player": _rect(x, bar_y, width, 84),
    }


def _flow_layout(w, h):
    margin, top, bottom, body = _body(w, h)
    size = max(110, min(round(w * .27), body - 118, 460))
    x = margin + round(w * .025)
    y = top + max(8, (body - size - 104) // 2)
    song_y = y + size + 28
    lyric_x = x + size + max(48, round(w * .055))
    return {
        "cover": _rect(x, y, size, size),
        "canvas": _rect(lyric_x, top + 8, w - lyric_x - margin, body - 16),
        "song": _rect(x, song_y, size, 46),
        "artist": _rect(x, song_y + 50, size, 24),
        "album": _rect(x, song_y + 77, size, 20),
        "status": _rect(lyric_x + 8, bottom - 22, w - lyric_x - margin - 16, 18),
        "alignment": "left",
    }


def _flow_lyrics_layout(w, h):
    """Flow with only the words: no cover or credits, the lyrics wide across the middle as in Lyrics only."""
    margin, top, bottom, body = _body(w, h)
    width = min(1160, w - 2 * margin - 36)
    x = (w - width) / 2
    return {
        "canvas": _rect(x, top + 8, width, body - 16),
        "status": _rect(x + 8, bottom - 22, width - 16, 18),
        "alignment": "center",
        "words_only": True,
    }


def _water_layout(w, h):
    """Only the words, as in Flow lyrics, kept a little inside its width so the picture shows on both sides."""
    margin, top, bottom, body = _body(w, h)
    width = min(1120, w - 2 * margin - 96)
    x = (w - width) / 2
    return {
        "canvas": _rect(x, top + 8, width, body - 16),
        "status": _rect(x + 8, bottom - 22, width - 16, 18),
        "alignment": "center",
        "words_only": True,
    }


def _horizon_y(w, h):
    margin, top, bottom, body = _body(w, h)
    return top + round(body * .78)


def _sun_radius(w, h):
    margin, top, bottom, body = _body(w, h)
    return min(w * .1, body * .19)


def _horizon_layout(w, h):
    margin, top, bottom, body = _body(w, h)
    horizon = _horizon_y(w, h)
    # The words stay in the sky; the sun rises no higher than just under the line after the one being sung.
    words_bottom = horizon - _sun_radius(w, h) * 1.2
    return {
        **_corner(w, h),
        "canvas": _rect(w * .1, top + 4, w * .8, words_bottom - top - 4),
        "status": _rect(w - margin - 210, bottom - 22, 210, 18),
        "alignment": "center",
    }


LAYOUTS = {"cassette": lambda w, h: cassette_layout(w, h, *_body(w, h)[:3]),
           "flow": _flow_layout, "flow_lyrics": _flow_lyrics_layout, "vinyl": vinyl_layout, "horizon": _horizon_layout,
           "poster_wall": poster_layout,
           "deep_space": lambda w, h: {**space_layout(w, h, *_body(w, h)[:3]), **_corner(w, h)},
           "water": _water_layout}


def room_layout(scene, w, h):
    if scene not in LAYOUTS:
        return None
    return LAYOUTS[scene](max(480, int(w)), max(400, int(h)))


# --- per-surface state ----------------------------------------------------------------

_FIELDS = OrderedDict()
_LAYERS = OrderedDict()


def _bounded(store, key, make, limit):
    if key in store:
        store.move_to_end(key)
        return store[key]
    value = store[key] = make()
    while len(store) > limit:
        store.popitem(last=False)
    return value


def _field(controller, scene):
    # Each painting surface keeps its own field, so a library card never disturbs the room's crossfade.
    return _bounded(_FIELDS, (id(controller), scene), CoverField, 12)


def _layer(key, w, h, paint):
    """A cached full-size layer, rebuilt only when its size or colours change."""
    def make():
        pixmap = QPixmap(max(1, round(w)), max(1, round(h)))
        pixmap.fill(Qt.GlobalColor.transparent)
        p = QPainter(pixmap)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        paint(p)
        p.end()
        return pixmap
    return _bounded(_LAYERS, key, make, 8)


# --- Flow ------------------------------------------------------------------------------

def _soft_shadow(p, rect, alpha):
    """A shadow with no edges: an ellipse that fades out well past the rectangle it protects."""
    p.save()
    p.translate(rect.center())
    p.scale(1., rect.height() / max(1., rect.width()))
    radius = rect.width() * .72
    shade = QRadialGradient(QPointF(), radius)
    shade.setColorAt(0, QColor(0, 0, 0, alpha))
    shade.setColorAt(.6, QColor(0, 0, 0, round(alpha * .55)))
    shade.setColorAt(1, QColor(0, 0, 0, 0))
    p.fillRect(QRectF(-radius, -radius, radius * 2, radius * 2), shade)
    p.restore()


FLOW_LOOK = {"brightness": .82, "saturation": 1.65, "level": .36, "knee": .5, "glow": .34}


def _flow(p, w, h, c, phase, layout, backdrop=False):
    energy = swell(c)
    a, b = vivid(c)
    room = QRectF(0, 0, w, h)
    words_only = layout.get("words_only", False)
    if not backdrop:
        # With your own Background on, Flow keeps it and only adds its light and shading.
        # Flow lyrics shares Flow's field, so switching between the two never restarts the river.
        _field(c, "flow").paint(p, room, c, phase, energy, **FLOW_LOOK)
    words = QRectF(layout["canvas"])
    if not words_only:
        # The cover's own light gathers behind it, a little brighter on the swell.
        art = QRectF(layout["cover"])
        bloom = QRadialGradient(art.center() + QPointF(0, art.height() * .08), art.width() * .92)
        bloom.setColorAt(0, colour(mix(a, QColor("#ffffff"), .15), .3 + .14 * energy))
        bloom.setColorAt(.55, colour(b, .1 + .05 * energy))
        bloom.setColorAt(1, colour(b, 0))
        p.fillRect(art.adjusted(-art.width(), -art.height(), art.width(), art.height()), bloom)
    # The colour stays bright across the room; only a soft shadow sits right behind the words.
    p.save()
    centre = words.center()
    p.translate(centre)
    p.scale(1., words.height() / max(1., words.width()) * 1.1)
    shadow = QRadialGradient(QPointF(), words.width() * .62)
    shadow.setColorAt(0, QColor(0, 0, 0, 132))
    shadow.setColorAt(.55, QColor(0, 0, 0, 92))
    shadow.setColorAt(1, QColor(0, 0, 0, 0))
    p.fillRect(QRectF(-words.width() * .7, -words.width() * .7, words.width() * 1.4, words.width() * 1.4), shadow)
    p.restore()
    if not words_only:
        # The same soft shadow keeps the song's credits readable on bright colour.
        credits = QRectF(layout["song"]).united(QRectF(layout["album"]))
        _soft_shadow(p, credits.adjusted(-credits.width() * .08, -10, credits.width() * .08, 12), 128)
    floor = QLinearGradient(0, h * .6, 0, h)
    floor.setColorAt(0, QColor(0, 0, 0, 0))
    floor.setColorAt(1, QColor(0, 0, 0, 70))
    p.fillRect(room, floor)
    vignette = QRadialGradient(w * .5, h * .46, max(w, h) * .76)
    vignette.setColorAt(.62, QColor(0, 0, 0, 0))
    vignette.setColorAt(1, QColor(0, 0, 0, 80))
    p.fillRect(room, vignette)
    paint_grain(p, room)


# --- Horizon ---------------------------------------------------------------------------

def _stars(w, horizon, count=110):
    """Fixed star positions, so the sky is the same sky every night."""
    stars = []
    for i in range(count):
        x = ((i * 7919) % 1000) / 1000 * w
        y = (((i * 104729) % 997) / 997) ** 1.6 * (horizon * .8)
        size = .6 + ((i * 31) % 7) / 7 * 1.1
        stars.append((x, y, size, (i * 2.399) % (2 * math.pi), .25 + ((i * 13) % 11) / 11 * .9))
    return stars


def _hills(p, w, horizon, height, seed, fill):
    path = QPainterPath()
    path.moveTo(0, horizon + 2)
    steps = 96
    for i in range(steps + 1):
        x = w * i / steps
        middle = abs(x / w - .5)
        # The middle of the bay stays open for the sun and its reflection.
        shoulder = max(0., min(1., (middle - .14) / .2))
        rise = (.55 + .25 * math.sin(i * .21 + seed) + .2 * math.sin(i * .53 + seed * 2.3)) * shoulder
        path.lineTo(x, horizon - rise * height)
    path.lineTo(w, horizon + 2)
    path.closeSubpath()
    p.fillPath(path, fill)


def _horizon_back(p, w, h, c, horizon):
    a, b = vivid(c)
    sky = QLinearGradient(0, 0, 0, horizon)
    sky.setColorAt(0, mix(QColor("#04050a"), b, .1))
    sky.setColorAt(.55, mix(QColor("#070814"), b, .3))
    sky.setColorAt(1, mix(QColor("#120c14"), a, .5))
    p.fillRect(QRectF(0, 0, w, horizon + 1), sky)


def _horizon_front(p, w, h, c, horizon):
    a, b = vivid(c)
    _hills(p, w, horizon, h * .075, 1.7, mix(QColor("#0d0b14"), b, .22))
    _hills(p, w, horizon, h * .045, 4.1, mix(QColor("#060509"), a, .08))
    water = QLinearGradient(0, horizon, 0, h)
    water.setColorAt(0, mix(QColor("#0c0910"), a, .16))
    water.setColorAt(.25, mix(QColor("#07070c"), b, .12))
    water.setColorAt(1, QColor("#030305"))
    p.fillRect(QRectF(0, horizon, w, h - horizon), water)
    line = QLinearGradient(0, 0, w, 0)
    line.setColorAt(0, colour(a, 0))
    line.setColorAt(.5, colour(mix(a, QColor("#ffffff"), .4), .55))
    line.setColorAt(1, colour(a, 0))
    p.fillRect(QRectF(0, horizon - .5, w, 1.4), line)


def _horizon(p, w, h, c, phase, layout, backdrop=False):
    margin, top, bottom, body = _body(max(480, w), max(400, h))
    horizon = _horizon_y(max(480, w), max(400, h))
    a, b = vivid(c)
    energy = swell(c)
    room = QRectF(0, 0, w, h)
    key = (round(w), round(h), a.rgb(), b.rgb())
    p.drawPixmap(QPointF(0, 0), _layer(("horizon-back",) + key, w, h, lambda q: _horizon_back(q, w, h, c, horizon)))
    # Stars twinkle slowly and fade into the warm air above the horizon.
    p.setPen(Qt.PenStyle.NoPen)
    for x, y, size, seed, depth in _stars(w, horizon):
        twinkle = .55 + .45 * math.sin(phase * (.4 + depth * .5) + seed)
        fade = max(0., 1. - y / (horizon * .82))
        p.setBrush(QColor(236, 236, 255, round(150 * twinkle * fade * depth)))
        p.drawEllipse(QPointF(x, y), size * .7, size * .7)
    # The sun sets as the song plays: high at the first note, nearly gone by the last.
    sun_radius = _sun_radius(max(480, w), max(400, h))
    sun = QPointF(w * .5, horizon - sun_radius * (.55 - progress(c)))
    air = QRadialGradient(QPointF(w * .5, horizon), w * .62)
    air.setColorAt(0, colour(a, .34 + .12 * energy))
    air.setColorAt(.35, colour(mix(a, b, .5), .12 + .05 * energy))
    air.setColorAt(1, colour(b, 0))
    p.fillRect(QRectF(0, 0, w, horizon), air)
    p.save()
    p.setClipRect(QRectF(0, 0, w, horizon))
    corona = QRadialGradient(sun, sun_radius * (2.4 + .3 * energy))
    corona.setColorAt(0, colour(mix(a, QColor("#ffffff"), .3), .5))
    corona.setColorAt(.4, colour(a, .16))
    corona.setColorAt(1, colour(a, 0))
    p.fillRect(QRectF(sun.x() - sun_radius * 3, sun.y() - sun_radius * 3, sun_radius * 6, sun_radius * 6), corona)
    disc = QLinearGradient(0, sun.y() - sun_radius, 0, sun.y() + sun_radius)
    disc.setColorAt(0, mix(a, QColor("#fff4e0"), .35))
    disc.setColorAt(.6, mix(a, b, .3))
    disc.setColorAt(1, mix(b, QColor("#000000"), .25))
    p.setBrush(disc)
    p.setOpacity(.8)
    p.drawEllipse(sun, sun_radius, sun_radius)
    p.setOpacity(1.)
    p.restore()
    p.drawPixmap(QPointF(0, 0), _layer(("horizon-front",) + key, w, h, lambda q: _horizon_front(q, w, h, c, horizon)))
    # Its reflection breaks into slow ripples on the water; the music stretches them.
    visible = max(0., min(1., (horizon - (sun.y() - sun_radius)) / (2 * sun_radius)))
    if visible > 0:
        depth_room = h - horizon
        glow = QRadialGradient(QPointF(w * .5, horizon), sun_radius * 1.6)
        glow.setColorAt(0, colour(a, .3 * visible))
        glow.setColorAt(1, colour(a, 0))
        p.save()
        p.translate(w * .5, horizon)
        p.scale(1., depth_room / (sun_radius * 1.6))
        p.translate(-w * .5, -horizon)
        p.fillRect(QRectF(w * .5 - sun_radius * 1.6, horizon, sun_radius * 3.2, sun_radius * 1.6), glow)
        p.restore()
        p.setPen(Qt.PenStyle.NoPen)
        light = mix(a, QColor("#fff4e0"), .35)
        row, y = 0, horizon + 3
        while y < h and row < 24:
            fade = (1 - (y - horizon) / depth_room) ** 1.4
            reach = sun_radius * (1.0 - row * .025) * (.5 + .5 * math.sin(phase * .9 + row * 1.7)) * (1 + .3 * energy)
            if reach > 2:
                drift = math.sin(phase * .5 + row * .9) * sun_radius * .08
                thickness = 1.4 + row * .28
                streak = QLinearGradient(w * .5 - reach + drift, 0, w * .5 + reach + drift, 0)
                streak.setColorAt(0, colour(light, 0))
                streak.setColorAt(.5, colour(light, .62 * fade * visible))
                streak.setColorAt(1, colour(light, 0))
                p.setBrush(streak)
                p.drawRoundedRect(QRectF(w * .5 - reach + drift, y, reach * 2, thickness), thickness / 2, thickness / 2)
            y += 3.5 + row * 1.25
            row += 1
    vignette = QRadialGradient(w * .5, h * .55, max(w, h) * .72)
    vignette.setColorAt(.6, QColor(0, 0, 0, 0))
    vignette.setColorAt(1, QColor(0, 0, 0, 110))
    p.fillRect(room, vignette)
    paint_grain(p, room)


PAINTERS = {"cassette": paint_cassette, "flow": _flow, "flow_lyrics": _flow, "vinyl": paint_vinyl, "horizon": _horizon, "deep_space": paint_space, "poster_wall": paint_poster_wall,
            "water": paint_water}


def paint_room(p, w, h, controller, scene, phase, backdrop=False):
    """backdrop: your own Background, already painted underneath or handed on by paint_backdrop."""
    layout = room_layout(scene, w, h)
    if layout is None:
        return False
    phase = _phase(controller, phase)
    p.save()
    PAINTERS[scene](p, w, h, controller, phase, layout, backdrop)
    p.restore()
    return True
