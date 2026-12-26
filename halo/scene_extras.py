"""Optional listening spaces, painted natively behind real artwork and lyrics.

These are complete scene compositions rather than colour presets. Layout and
painting share the same geometry so both the immersive window and the Modes
library can render the real scene at their own logical reference size.
"""
from .exhibition import layout as gallery_layout, paint_exhibition
from .mode_catalog import Mode
from .room_light import _artwork_image      # the Modes library and the tests take it from here
from .scene_rooms import ROOM_CAPTIONS, ROOM_SCENES, paint_room, room_layout


EXTRA_SCENES = (
    Mode("scene_gallery", "Gallery", "An exhibition made from your cover: it hangs large and lit, and you walk on to the next picture as the song goes on.", "Listening room"),
)

_EXTRA_CAPTIONS = {
    "scene_gallery": "THE SOUND GALLERY",
}
# Every room drawn by a scene painter (the built-in Flow, Flow lyrics, Vinyl and Horizon, and the extras).
SCENE_CAPTIONS = {**ROOM_CAPTIONS, **_EXTRA_CAPTIONS}
PAINTED_SCENES = tuple(ROOM_SCENES) + EXTRA_SCENES
# Rooms that keep the song's credits small in a lower corner, beside a thumbnail.
COMPACT_CREDITS = frozenset({"cinema", "horizon", "deep_space"})


def _phase(controller, supplied):
    if getattr(controller, "reduced_motion", False):
        return 0.
    if not getattr(controller.track, "playing", False):
        return float(getattr(controller, "motion_time", 0.))
    return float(supplied)


def _body(w, h):
    margin = max(28, min(76, round(w * .04)))
    top = 92 if h < 720 else 108
    bottom = max(top + 120, h - (140 if h < 720 else 164))
    return margin, top, bottom, bottom - top


def extra_scene_layout(scene, w, h):
    """Return native child geometry, or None for a scene owned by Halo itself.

    Header and transport remain owned by Immersive. Rectangles are logical
    pixels; the library may paint them at a scaled reference resolution.
    """
    room = room_layout(scene, w, h)
    if room is not None:
        return room
    if scene not in _EXTRA_CAPTIONS:
        return None
    w, h = max(480, int(w)), max(400, int(h))
    margin, top, bottom, body = _body(w, h)
    return gallery_layout(w, h, margin, top, bottom)


def paint_extra_scene(p, w, h, controller, scene, phase, backdrop=False):
    """Paint an optional scene behind the real native cover, text and controls."""
    if room_layout(scene, w, h) is not None:
        return paint_room(p, w, h, controller, scene, phase, backdrop)
    layout = extra_scene_layout(scene, w, h)
    if layout is None:
        return False
    phase = _phase(controller, phase)
    p.save()
    paint_exhibition(p, w, h, controller, phase, layout, backdrop)
    p.restore()
    return True
