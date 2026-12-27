"""The painted listening spaces, drawn natively behind real artwork and lyrics.

These are complete scene compositions rather than colour presets. Layout and
painting share the same geometry so both the immersive window and the Modes
library can render the real scene at their own logical reference size.
"""
from .room_light import _artwork_image      # the Modes library and the tests take it from here
from .scene_rooms import ROOM_CAPTIONS, ROOM_SCENES, paint_room, room_layout


# Rooms offered only in the Modes library, each a mode_catalog.Mode. There are none now: every room comes with Halo.
EXTRA_SCENES = ()
# Every room drawn by a scene painter (the built-in Flow, Flow lyrics, Vinyl and Horizon, and the extras).
SCENE_CAPTIONS = dict(ROOM_CAPTIONS)
PAINTED_SCENES = tuple(ROOM_SCENES) + EXTRA_SCENES
# Rooms that keep the song's credits small in a lower corner, beside a thumbnail.
COMPACT_CREDITS = frozenset({"cinema", "horizon", "deep_space"})


def extra_scene_layout(scene, w, h):
    """Return native child geometry, or None for a scene owned by Halo itself.

    Header and transport remain owned by Immersive. Rectangles are logical
    pixels; the library may paint them at a scaled reference resolution.
    """
    return room_layout(scene, w, h)


def paint_extra_scene(p, w, h, controller, scene, phase, backdrop=False):
    """Paint a scene behind the real native cover, text and controls; False for one Halo owns itself."""
    if room_layout(scene, w, h) is None:
        return False
    return paint_room(p, w, h, controller, scene, phase, backdrop)
