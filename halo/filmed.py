"""The filmed lyric styles: what they are called, and the stage each one is played on.

A filmed style is a picture of its own, so it takes the whole window in a room that shows only words, as Code
does, and is a framed panel everywhere else. On the desktop only its words are drawn. Everything they share is
in film.py; every style has a module of its own with a Stage in it.
"""
from .code_lyrics import CODE, CODE_COLOUR
from .mode_catalog import Mode


FILMED_LYRIC_STYLES = (
    Mode("lyric_marker", "Marker", "Your song on a printed page, filmed up close while a marker runs over every word.", "Edits"),
    Mode("lyric_departures", "Departures", "A station board that clatters into each line, flap by flap, as it is sung.", "Edits"),
    Mode("lyric_titles", "Opening titles", "The first minute of a film: wide lettering, light through haze, a new shot for every line.", "Edits"),
    Mode("lyric_cutout", "Cutout", "Stop-motion paper: words cut from magazines, laid over pieces of your cover.", "Edits"),
    Mode("lyric_phone", "Phone", "Your song pops up on a phone: a timer, a map, a payment, a message, a few words at a time.", "Edits"),
)
# Filmed too, but added from the library: extra_lyrics.py names them.
FILMED_EXTRAS = ("lyric_afterimage", "lyric_strata")
FILMED = frozenset(key for key, _, _ in FILMED_LYRIC_STYLES) | frozenset(FILMED_EXTRAS)

# How much of a room Code's page hides when it fills it; moving rooms still breathe through it.
PAGE_COVER = {"flow_lyrics": .8, "water": .88}


def fills(style, scene, words_only=False):
    """Whether these lyrics are a page of their own there: in a room with nothing else in it, and in Cinema."""
    return (style in FILMED or style in (CODE, CODE_COLOUR)) and (scene in ("lyrics", "cinema") or words_only)


def page_cover(style, scene):
    return 1. if style in FILMED else PAGE_COVER.get(scene, 1.)


def stage(style):
    """A new stage for this style. Imported only when it is wanted."""
    if style == "lyric_marker":
        from .marker_lyrics import MarkerStage as Stage
    elif style == "lyric_departures":
        from .departures_lyrics import DeparturesStage as Stage
    elif style == "lyric_titles":
        from .titles_lyrics import TitlesStage as Stage
    elif style == "lyric_cutout":
        from .cutout_lyrics import CutoutStage as Stage
    elif style == "lyric_phone":
        from .phone_lyrics import PhoneStage as Stage
    elif style == "lyric_strata":
        from .strata_lyrics import StrataStage as Stage
    elif style == "lyric_afterimage":
        from .afterimage_lyrics import AfterimageStage as Stage
    else:
        raise KeyError(style)
    return Stage()


def paint_filmed(canvas, p, style, phase):
    held = getattr(canvas, "_film", None)
    if held is None or held[0] != style:
        held = canvas._film = (style, stage(style))
    held[1].show(canvas, p, phase)
