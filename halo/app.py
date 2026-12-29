import argparse
import json
import hashlib
import logging
import math
import os
from pathlib import Path
import sys
import time
from dataclasses import replace
from PySide6.QtCore import QObject, Signal, QTimer, Qt, QSettings, QLockFile, QThread, QEvent, QSize, QPoint, QPointF, QRect
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QCursor, QShortcut, QKeySequence, QActionGroup
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QLabel, QCheckBox, QSlider,
    QFileDialog, QSystemTrayIcon, QMenu, QMessageBox, QDialog, QVBoxLayout,
    QPushButton, QTextEdit)
from . import __version__
from .models import Track, Lyrics, parse_lrc, load_lrc, DEMO_LRC, FLOATING_SIZES
from .spotify import SpotifyWorker
from .lyrics import LyricsWorker
from .lyric_sources import credit_html, default_sources
from .lyric_store import LyricStore, recording_key, MAX_OFFSET_MS
from .learned_timing import LearnedStore, merge
from .word_timer import WordTimer
from .word_timing import line_plan
from .audio import AudioMeter
from .artwork import ArtworkWorker
from .widgets import EdgeOverlay, FloatingLyrics, AmbientBackdrop
from .glass import DesktopBackdrop, GlassButton, GlassSlider
from .taskbar import allow_taskbar_reveal
from .titlebar import (EXPANDED, TITLE_STRIP, WORKSPACE_FLAGS, strip_height, handle_message,
                       redraw as redraw_title_strip)
from .positioning import PositionDialog
from .mini_player import MINI_STYLES, MINI_STYLE_KEYS
from .mini_styles import create_mini
from .smooth_scroll import SmoothList
from .wheel_guard import install as install_wheel_guard
from .gallery import song_light, mix
from . import theme
from .share_card import ShareCardDialog
from .updates import UpdateService, UpdatePrompt, UpdateHistory

from .frontend import STYLE, build_main
from .immersive import Immersive, IMMERSIVE_SCENES
from .glow import HALO_MODES
from .lens import shutdown_lens
from .glow_field_gpu import shutdown_field_renderer
from .eclipse import Corona, shutdown_eclipse_renderer
from .equalizer import Equalizer, demo_bands, shutdown_equalizer_renderer
from .deep_space import shutdown_space_renderer
from .storm import Weather, hears_music, shutdown_storm_renderer
from .water import shutdown_water_renderer
from .lyric_rendering import LYRIC_STYLES, LYRIC_STYLE_ALIASES, canonical_lyric_style
from .mode_catalog import MODE_FIELDS, all_modes, find_mode, read_collection
from .palette import PaletteTransition, valid_colour, readable_accent, envelope, artwork_light_colours
from .liquid import Tide, water_rate
from .fireflies import Swarm, firefly_rate
from .momentum import Momentum
from .orbit import shutdown_orbit_renderer
from .backgrounds import (BACKGROUND_DEFAULTS, BACKGROUND_PRESETS, BACKGROUND_RANGES,
                          validate_background_file)

HALO_ANIMATIONS = (("flow", "Flow"), ("music", "Music sync"), ("momentum", "Momentum"),
                   ("idle", "Idle"), ("still", "Still"))
# Animations that listen to the output audio; the "React to audio" switch mirrors them.
AUDIO_ANIMATIONS = {"music", "momentum"}

BACKGROUND_CHOICES = {
    "background_source": {"ambient", "artwork", "image", "video"},
    "background_fit": {"cover", "contain"},
    "background_motion": {"still", "drift", "breathe"},
    "background_playback": {"music", "always"},
    "background_art_source": {"spotify", "online"},
}
def background_value(name, value):
    default = BACKGROUND_DEFAULTS[name]
    if name in BACKGROUND_CHOICES:
        return value if isinstance(value, str) and value in BACKGROUND_CHOICES[name] else default
    if name in BACKGROUND_RANGES:
        try:
            number = int(value) if not isinstance(value, bool) else default
        except (TypeError, ValueError, OverflowError):
            number = default
        low, high = BACKGROUND_RANGES[name]
        return max(low, min(high, number))
    return value[:4096] if isinstance(value, str) else default



def label(text, name=None):
    item = QLabel(text)
    if name:
        item.setObjectName(name)
    return item


def make_icon():
    image = QPixmap(64, 64)
    image.fill(QColor("#15251b"))
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(QPen(QColor("#c8e8ad"), 4))
    p.drawEllipse(12, 12, 40, 40)
    p.setPen(QPen(QColor("#67b9a0"), 3))
    p.drawArc(20, 20, 24, 24, 30 * 16, 220 * 16)
    p.end()
    return QIcon(image)


class Controller(QObject):
    trackChanged = Signal()
    lyricsChanged = Signal()
    requestLyrics = Signal(object, int)
    requestChoices = Signal(object, int)
    requestLyricSelection = Signal(object, int, str)
    lyricChoicesChanged = Signal()
    requestArtwork = Signal(object)
    settingChanged = Signal()
    paletteChanged = Signal()
    backgroundChanged = Signal()
    modeLibraryChanged = Signal()

    def __init__(self, settings, offline=False):
        super().__init__()
        self.settings = settings
        self.track = Track()
        self.live_track = Track()
        self.lyrics = Lyrics()
        self.position = 0.0
        self.generation = 0
        self.lookup_signature = None
        self.demo = False
        self.demo_anchor = time.monotonic()
        self.demo_position = 0.0
        self.demo_playing = True
        self.primary = QColor("#b7e4ad")
        self.secondary = QColor("#54ad9f")
        self.halo_primary = QColor(self.primary)
        self.halo_secondary = QColor(self.secondary)
        self.palette_transition = PaletteTransition(self.halo_primary, self.halo_secondary, time.monotonic())
        self.palette_initialized = False
        self.artwork_online = settings.value("artwork_online", False, type=bool)
        self.artwork_fallback = None
        self.artwork_pending = None
        self.artwork_retry_at = 0.
        self.background_artwork = b""
        self.background_error = ""
        for name, default in BACKGROUND_DEFAULTS.items():
            setattr(self, name, background_value(name, settings.value(name, default)))
        self.glow = settings.value("glow", True, type=bool)
        self.floating = settings.value("floating", False, type=bool)
        self.floating_x = max(0, min(100, settings.value("floating_x", 50, type=int)))
        self.floating_y = max(0, min(100, settings.value("floating_y", 90, type=int)))
        self.floating_size = max(FLOATING_SIZES[0], min(FLOATING_SIZES[1], settings.value("floating_size", 100, type=int)))
        self.floating_screen = settings.value("floating_screen", "", type=str)
        self.reactive = settings.value("reactive", False, type=bool)
        self.intensity = max(0, min(100, settings.value("intensity", 62, type=int)))
        self.glow_width = max(12, min(160, settings.value("width", 40, type=int)))
        self.rim_width = max(1, min(12, settings.value("rim_width", 3, type=int)))
        self.glow_opacity = max(0, min(100, settings.value("glow_opacity", 65, type=int)))
        self.primary_brightness = max(0, min(100, settings.value("primary_brightness", 100, type=int)))
        self.secondary_brightness = max(0, min(100, settings.value("secondary_brightness", 100, type=int)))
        self.color_mix = max(0, min(100, settings.value("color_mix", 60, type=int)))
        self.custom_primary = valid_colour(settings.value("custom_primary", "#0a0d14", type=str), "#0a0d14").name()
        self.custom_secondary = valid_colour(settings.value("custom_secondary", "#005dff", type=str), "#005dff").name()
        # Existing installation-wide calibration remains the baseline. New
        # corrections belong only to this exact recording.
        self.global_offset = max(-3000, min(3000, settings.value("offset", 0, type=int)))
        self.song_offset = 0
        self.offset = self.global_offset
        self.lyric_store = LyricStore(Path(settings.fileName()).parent / "saved-lyrics")
        self.learned_store = LearnedStore(Path(settings.fileName()).parent / "learned-timing")
        self.learn_word_timing = settings.value("learn_word_timing", False, type=bool)
        self.hide_learn_word_timing_notice = settings.value("hide_learn_word_timing_notice", False, type=bool)
        self.word_timer = None
        self.timing_session = None
        self.unlearned_lyrics = None
        self.saved_lyric_kind = ""
        self.lyric_save_error = ""
        self.lyric_choices = []
        self.lyric_choices_status = ""
        self.selection_generation = None
        self.choice_generation = None
        self.palette = settings.value("palette", "Album colours", type=str)
        self.halo_mode = self.choice("halo_mode", HALO_MODES, "orbit")
        if settings.value("halo_mode", "orbit", type=str) != self.halo_mode:
            # A light Halo no longer has, such as Silk or Laser: whoever used it gets Orbit.
            settings.setValue("halo_mode", self.halo_mode)
        saved_style = settings.value("lyric_style", "fisheye_visual", type=str)
        self.lyric_style = canonical_lyric_style(saved_style)
        if saved_style != self.lyric_style:
            settings.setValue("lyric_style", self.lyric_style)
        self.immersive_mode = self.choice("immersive_mode", IMMERSIVE_SCENES, "studio")
        if settings.value("immersive_mode", "studio", type=str) != self.immersive_mode:
            # A room Halo no longer has, such as Orbit: whoever used it gets Listening room.
            settings.setValue("immersive_mode", self.immersive_mode)
        self.added_modes = read_collection(settings.value("added_modes", "{}", type=str))
        recovered_mode = False
        for kind, field in MODE_FIELDS.items():
            selected = find_mode(kind, getattr(self, field))
            if selected and not selected.included and selected.key not in self.added_modes[kind]:
                self.added_modes[kind].append(selected.key)
                recovered_mode = True
        if recovered_mode:
            self._save_mode_collection()
        self.motion_speed = max(0, min(100, settings.value("motion_speed", 45, type=int)))
        self.halo_animation = self.choice("halo_animation", HALO_ANIMATIONS, "music" if self.reactive else "flow")
        self.reactive = self.halo_animation in AUDIO_ANIMATIONS
        self.reduced_motion = settings.value("reduced_motion", False, type=bool)
        self.appearance = self.choice("appearance", theme.APPEARANCES, "system")
        self.mini_style = self.choice("mini_style", MINI_STYLES, MINI_STYLE_KEYS[0])
        self.mini_song_accent = settings.value("mini_song_accent", False, type=bool)
        self.update_auto = settings.value("update_auto", True, type=bool)
        self.motion_time = 0.0
        self.motion_phase = 0.0
        # The same animation clock, never wrapped, for effects that should not repeat each loop.
        self.motion_cycles = 0.0
        # When the halo last struck on (song change or a new light): Neon's tubes flicker on from here.
        self.halo_struck_at = None
        self.last_tick_at = time.monotonic()
        self.pulse = 0.0
        # Momentum's push, 0 at rest and 1 at the crest of a beat.
        self.momentum = Momentum()
        self.tide = Tide()
        self.corona = Corona()
        self.weather = Weather()
        self.swarm = Swarm()
        self.equalizer = Equalizer()
        self.surge = 0.0
        self.error = ""
        self.audio = AudioMeter()
        self.audio.listener = self._hear_output
        self.lyrics_thread = QThread()
        self.lyrics_worker = LyricsWorker(default_sources())
        self.lyrics_worker.moveToThread(self.lyrics_thread)
        self.requestLyrics.connect(self.lyrics_worker.fetch)
        self.requestChoices.connect(self.lyrics_worker.list_choices)
        self.requestLyricSelection.connect(self.lyrics_worker.select_candidate)
        self.lyrics_worker.choices_ready.connect(self.accept_lyric_choices)
        self.lyrics_worker.ready.connect(self.accept_lyrics)
        self.lyrics_thread.finished.connect(self.lyrics_worker.deleteLater)
        self.lyrics_thread.start()
        self.artwork_thread = QThread()
        self.artwork_worker = ArtworkWorker()
        self.artwork_worker.moveToThread(self.artwork_thread)
        self.requestArtwork.connect(self.artwork_worker.fetch)
        self.artwork_worker.ready.connect(self.accept_artwork)
        self.artwork_thread.finished.connect(self.artwork_worker.deleteLater)
        self.artwork_thread.start()
        self.spotify = SpotifyWorker()
        self.spotify.changed.connect(self.accept_track)
        self.spotify.status.connect(self.accept_status)
        if not offline:
            self.spotify.start()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(16)
        self.update_palette()

    def choice(self, setting, choices, default):
        value = self.settings.value(setting, default, type=str)
        return value if value in {item[0] for item in choices} else default

    def _save_mode_collection(self):
        self.settings.setValue("added_modes", json.dumps(self.added_modes, sort_keys=True))

    def mode_specs(self, field):
        return tuple((spec.key, spec.title, spec.description) for spec in all_modes()
                     if spec.field == field and self.has_mode(spec.kind, spec.key))

    def has_mode(self, kind, key):
        spec = find_mode(kind, key)
        return bool(spec and (spec.included or key in self.added_modes.get(kind, [])))

    def add_mode(self, kind, key):
        spec = find_mode(kind, key)
        if spec is None:
            return False
        if not self.has_mode(kind, key):
            self.added_modes[kind].append(key)
            self.added_modes[kind].sort()
            self._save_mode_collection()
            self.modeLibraryChanged.emit()
        return True

    def remove_mode(self, kind, key):
        spec = find_mode(kind, key)
        if spec is None or spec.included or not self.has_mode(kind, key):
            return False
        self.added_modes[kind].remove(key)
        self._save_mode_collection()
        if getattr(self, spec.field) == key:
            default = {"lyrics": "ship_visual", "scenes": "studio", "halo": "orbit"}[kind]
            self.set(spec.field, default)
        self.modeLibraryChanged.emit()
        return True

    def accept_status(self, message):
        self.error = message

    def accept_track(self, track):
        self.live_track = track
        if self.demo:
            return
        self.artwork_worker.latest_key = track.key if (self.artwork_online or self._background_online_enabled()) and track.connected else None
        if self.artwork_fallback and self.artwork_fallback[0] != track.key:
            self.artwork_fallback = None
        if not track.artwork and track.connected and self.artwork_fallback:
            track = replace(track, artwork=self.artwork_fallback[1])
        previous = self.track
        changed = (previous.key != track.key or previous.connected != track.connected
                   or recording_key(previous) != recording_key(track))
        artwork_changed = previous.artwork != track.artwork
        self.track = track
        self.error = ""
        if changed:
            if track.connected:
                self.halo_struck_at = time.monotonic()
            self.background_artwork = b""
            saved = self.lyric_store.load(track)
            self.song_offset = saved.get("offset", 0)
            self.offset = self.global_offset + self.song_offset
            self.saved_lyric_kind = saved.get("kind", "")
            self.lyric_save_error = ""
            self.lyric_choices = []
            self.lyric_choices_status = ""
            self.selection_generation = self.choice_generation = None
            self.artwork_pending = None
            self.artwork_retry_at = 0.
            self.update_palette()
            self.generation += 1
            self.lookup_signature = None
            self.lyrics = self._with_learned(saved.get("lyrics") or Lyrics(message="Finding timed lyrics…" if track.connected else
                                 "Play a song in Spotify, a browser or any player, or try the demo below."))
            self._restart_word_timing()
            self.trackChanged.emit()
            self.lyricsChanged.emit()
            self.settingChanged.emit()
            self.lyricChoicesChanged.emit()
            self.backgroundChanged.emit()
        elif artwork_changed:
            self.update_palette()
            self.trackChanged.emit()
        elif previous.playing != track.playing:
            self.trackChanged.emit()
        # Wait for a useful duration before matching. Never query on every poll.
        signature = (*track.key, round(track.duration))
        if track.connected and track.title and signature != self.lookup_signature:
            self.lookup_signature = signature
            if not self.saved_lyric_kind:
                self.generation += 1
                self.lyrics_worker.latest_generation = self.generation
                self.requestLyrics.emit(track, self.generation)
        self.find_artwork()

    def find_artwork(self):
        track = self.track
        wants_background = self._background_online_enabled() and not self.background_artwork
        wants_cover = self.artwork_online and not track.artwork
        if (self.demo or not (wants_background or wants_cover) or not track.connected
                or not 1 <= track.duration <= 3600 or not track.album or not track.artist
                or self.artwork_pending == track.key or time.monotonic() < self.artwork_retry_at):
            return
        self.artwork_worker.latest_key = track.key
        self.artwork_pending = track.key
        self.requestArtwork.emit(track)

    def accept_artwork(self, key, data):
        if self.artwork_pending == key:
            self.artwork_pending = None
        if self.demo or not (self.artwork_online or self._background_online_enabled()) or not self.track.connected or self.track.key != key:
            return
        if not data:
            self.artwork_retry_at = time.monotonic() + 60.
        else:
            if self._background_online_enabled():
                self.background_artwork = data
                self.backgroundChanged.emit()
            if self.artwork_online and not self.track.artwork:
                self.artwork_fallback = (key, data)
                self.accept_track(replace(self.track, artwork=data))

    def _background_online_enabled(self):
        return self.background_source == "artwork" and self.background_art_source == "online"

    def _background_lookup_changed(self):
        self.artwork_worker.latest_key = self.track.key if (self.artwork_online or self._background_online_enabled()) and not self.demo else None
        self.artwork_pending = None
        self.artwork_retry_at = 0.
        if not self._background_online_enabled():
            self.background_artwork = b""
        self.find_artwork()

    def set_background_file(self, filename, source):
        try:
            path = validate_background_file(filename, source)
        except (OSError, ValueError) as error:
            self.background_error = str(error)
            self.backgroundChanged.emit()
            raise ValueError(str(error)) from error
        self.background_path, self.background_source = path, source
        self.settings.setValue("background_path", path)
        self.settings.setValue("background_source", source)
        self.background_error = ""
        self._background_lookup_changed()
        self.settingChanged.emit()
        self.backgroundChanged.emit()

    def apply_background_preset(self, key):
        values = next((entry[2] for entry in BACKGROUND_PRESETS if entry[0] == key), None)
        if values is None:
            return
        for name, value in values.items():
            if name in BACKGROUND_DEFAULTS and name not in {"background_source", "background_path", "background_art_source"}:
                value = background_value(name, value)
                setattr(self, name, value)
                self.settings.setValue(name, value)
        self.settingChanged.emit()
        self.backgroundChanged.emit()

    def reset_background(self):
        for name, default in BACKGROUND_DEFAULTS.items():
            setattr(self, name, default)
            self.settings.setValue(name, default)
        self.background_error = ""
        self._background_lookup_changed()
        self.settingChanged.emit()
        self.backgroundChanged.emit()

    def accept_lyrics(self, generation, lyrics):
        if generation == self.generation and not self.demo:
            if generation == self.selection_generation:
                self.selection_generation = None
                if not lyrics.lines:
                    self.lyric_choices_status = lyrics.message
                    self.lyricChoicesChanged.emit()
                    return
                try:
                    self.lyric_store.save(self.track, self.song_offset, lyrics, "selected")
                except (OSError, ValueError, TypeError) as error:
                    self.lyric_choices_status = f"Could not save this choice: {error}"
                    self.lyricChoicesChanged.emit()
                    return
                self.saved_lyric_kind = "selected"
                self.lyric_save_error = ""
                self.lyric_choices_status = "Saved for this recording."
                self.lyricChoicesChanged.emit()
            self.lyrics = self._with_learned(lyrics)
            self._restart_word_timing()
            self.lyricsChanged.emit()

    def can_correct_lyrics(self):
        return not self.demo and recording_key(self.track) is not None

    def set_song_offset(self, value):
        if not self.can_correct_lyrics():
            return
        value = max(-MAX_OFFSET_MS, min(MAX_OFFSET_MS, int(value)))
        saved = self.lyric_store.load(self.track)
        try:
            self.lyric_store.save(self.track, value, saved.get("lyrics"), saved.get("kind", "selected"))
        except (OSError, ValueError, TypeError) as error:
            self.lyric_save_error = self.error = f"Could not save lyric timing: {error}"
            self.settingChanged.emit()
            return
        self.song_offset = value
        self.lyric_save_error = ""
        self.offset = self.global_offset + value
        self.settingChanged.emit()

    def adjust_lyrics(self, milliseconds):
        self.set_song_offset(self.song_offset + milliseconds)

    def find_lyric_choices(self):
        if not self.can_correct_lyrics():
            return
        self.generation += 1
        self.lyrics_worker.latest_generation = self.generation
        self.choice_generation = self.generation
        self.selection_generation = None
        self.lyric_choices = []
        self.lyric_choices_status = "Looking for matching recordings…"
        self.lyricChoicesChanged.emit()
        self.requestChoices.emit(self.track, self.generation)

    def accept_lyric_choices(self, generation, choices):
        if generation != self.generation or generation != self.choice_generation or self.demo:
            return
        self.lyric_choices = choices
        self.lyric_choices_status = "Choose the lyrics that match this recording." if choices else "No other matching timed lyrics found. Try importing a corrected lyric file."
        self.lyricChoicesChanged.emit()
        # Opening the picker supersedes an in-flight automatic lookup. If no
        # result was displayed yet, continue it so closing the picker cannot
        # leave the main view permanently saying "Finding timed lyrics".
        if (generation == self.generation and not self.saved_lyric_kind
                and not self.lyrics.lines and self.lyrics.message.startswith("Finding")):
            self.requestLyrics.emit(self.track, generation)

    def select_lyric_source(self, source_id):
        if not self.can_correct_lyrics() or not any(str(item["id"]) == str(source_id) for item in self.lyric_choices):
            return
        self.generation += 1
        self.lyrics_worker.latest_generation = self.generation
        self.selection_generation = self.generation
        self.lyric_choices_status = "Loading your choice…"
        self.lyricChoicesChanged.emit()
        self.requestLyricSelection.emit(self.track, self.generation, str(source_id))

    def import_lyrics(self, filename):
        from .word_lyrics import load_lyrics_file
        if not self.can_correct_lyrics():
            raise ValueError("Play a song and wait for its length to show before importing lyrics.")
        lyrics = load_lyrics_file(filename)
        if not lyrics.lines:
            raise ValueError("This file has no valid timed lyrics.")
        self.lyric_store.save(self.track, self.song_offset, lyrics, "imported")
        self.generation += 1
        self.lyrics_worker.latest_generation = self.generation
        self.selection_generation = self.choice_generation = None
        self.saved_lyric_kind = "imported"
        self.lyric_save_error = ""
        self.lyrics = self._with_learned(lyrics)
        self._restart_word_timing()
        self.lyricsChanged.emit()

    def use_automatic_lyrics(self):
        if not self.can_correct_lyrics():
            return
        try:
            self.lyric_store.clear_lyrics(self.track, self.song_offset)
        except (OSError, ValueError) as error:
            self.lyric_save_error = self.error = f"Could not reset saved lyrics: {error}"
            self.settingChanged.emit()
            return
        self.saved_lyric_kind = ""
        self.lyric_save_error = ""
        self.retry_lyrics()

    def retry_lyrics(self):
        if self.demo or not self.track.connected:
            return
        # Retrying a network lookup never discards a deliberate saved choice.
        if self.saved_lyric_kind:
            self.lyricsChanged.emit()
            return
        self.generation += 1
        self.lyrics_worker.latest_generation = self.generation
        self.selection_generation = self.choice_generation = None
        self.lyric_choices_status = ""
        self.lyrics = self._with_learned(Lyrics(message="Finding timed lyrics…"))
        self._restart_word_timing()
        self.lyricsChanged.emit()
        self.lyricChoicesChanged.emit()
        self.requestLyrics.emit(self.track, self.generation)

    def update_palette(self):
        palettes = {"Violet hour": ("#d4b5ff", "#7576eb"),
                    "Sea glass": ("#a9ead4", "#5498cb"),
                    "Ember": ("#ffcb93", "#c36381")}
        if self.palette == "Custom":
            a, b = QColor(self.custom_primary), QColor(self.custom_secondary)
        elif self.palette in palettes:
            a, b = palettes[self.palette]
            a, b = QColor(a), QColor(b)
        else:
            # Album covers light the rim with their vivid tones, and lyrics tint from the same pair.
            a, b = artwork_light_colours(self.track.artwork)
        now = time.monotonic()
        self.palette_transition.retarget(a, b, now, immediate=not self.palette_initialized)
        self.palette_initialized = True
        self.halo_primary, self.halo_secondary = self.palette_transition.at(now)
        self.primary, self.secondary = readable_accent(a, b), readable_accent(b, a)
        self.paletteChanged.emit()

    def _hear_for(self, light):
        """Equalizer shows the sound itself, so choosing it from Flow turns React to audio on; leaving it goes back."""
        if light == "equalizer" and self.halo_animation == "flow":
            self.set("halo_animation", "momentum")
            self.settings.setValue("flow_before_equalizer", True)
        elif light != "equalizer" and self.settings.value("flow_before_equalizer", False, type=bool):
            if self.halo_animation == "momentum":
                self.set("halo_animation", "flow")
            self.settings.setValue("flow_before_equalizer", False)

    def set(self, name, value):
        if name == "lyric_style":
            value = canonical_lyric_style(value)
        if name == "halo_mode":
            self.halo_struck_at = time.monotonic()
        kind = next((kind for kind, field in MODE_FIELDS.items() if field == name), None)
        if kind is not None:
            if find_mode(kind, value) is None:
                return
            self.add_mode(kind, value)
        if name in BACKGROUND_DEFAULTS:
            value = background_value(name, value)
            setattr(self, name, value)
            self.settings.setValue(name, value)
            self.background_error = ""
            if name in {"background_source", "background_art_source"}:
                self._background_lookup_changed()
            self.settingChanged.emit()
            self.backgroundChanged.emit()
            return
        if name == "song_offset":
            self.set_song_offset(value)
            return
        if name == "mini_style" and value not in MINI_STYLE_KEYS:
            return
        if name == "floating_size":
            value = max(FLOATING_SIZES[0], min(FLOATING_SIZES[1], int(value)))
        if name == "offset":
            self.set_song_offset(int(value) - self.global_offset)
            return
        setattr(self, name, value)
        self.settings.setValue("width" if name == "glow_width" else name, value)
        if name == "halo_animation":
            self.reactive = value in AUDIO_ANIMATIONS
            self.settings.setValue("reactive", self.reactive)
            self.settings.setValue("flow_before_equalizer", False)
            self.momentum.reset()
            self.tide.reset()
            self.corona.reset()
            self.weather.reset()
            self.swarm.reset()
            self.surge = 0.
        elif name == "halo_mode":
            self._hear_for(value)
        elif name == "reactive":
            if not value:
                self.halo_animation = "flow"
            elif self.halo_animation not in AUDIO_ANIMATIONS:
                self.halo_animation = "music"
            self.settings.setValue("halo_animation", self.halo_animation)
        elif name == "artwork_online":
            self._background_lookup_changed()
        elif name == "learn_word_timing":
            self._relearn_lyrics()
        if name in {"palette", "custom_primary", "custom_secondary"}:
            self.update_palette()
        self.settingChanged.emit()

    def _can_learn(self, lyrics):
        """Imports have no stable source to tie timing to, so they are left as the listener made them."""
        return (self.learn_word_timing and not self.demo and self.saved_lyric_kind != "imported"
                and recording_key(self.track) is not None and bool(lyrics.lines))

    def _with_learned(self, lyrics):
        self.unlearned_lyrics = lyrics
        if not self._can_learn(lyrics):
            return lyrics
        placed = self.learned_store.load(self.track, self.learned_source(lyrics))
        return merge(lyrics, placed) if placed else lyrics

    @staticmethod
    def learned_source(lyrics):
        """Line numbers only mean something for these exact lines, so the text is part of the identity."""
        text = "\n".join(line.text for line in lyrics.lines)
        return lyrics.source_id + ":" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]

    def _relearn_lyrics(self):
        """Apply a change to learning to the song in progress."""
        if self.unlearned_lyrics is not None:
            self.lyrics = self._with_learned(self.unlearned_lyrics)
        self._restart_word_timing()
        if not self.learn_word_timing and self.word_timer is not None:
            self.word_timer.close()
            self.word_timer = None
        self.lyricsChanged.emit()

    def _restart_word_timing(self):
        if self.timing_session is not None:
            self.timing_session = None
            self.word_timer.finish_song()
        lyrics = self.lyrics
        if not self._can_learn(lyrics) or not any(not line.words and line.text.strip() and line_plan(line.text)
                                                  for line in lyrics.lines):
            return
        if self.word_timer is None:
            self.word_timer = WordTimer()
        self.timing_session = (self.track, self.learned_source(lyrics))
        self.word_timer.start_song(self.timing_session, lyrics.lines, self._save_learned, self.track.duration)

    def _close_word_timing(self):
        if self.timing_session is not None:
            self.timing_session = None
            self.word_timer.finish_song()
        self.word_timer.close()

    def _save_learned(self, session, placed):
        """Runs on the timer's thread."""
        try:
            self.learned_store.save(session[0], session[1], placed)
        except (OSError, ValueError, TypeError):
            logging.warning("Could not save learned word timing", exc_info=True)

    def _hear_output(self, samples, rate):
        """Runs on the capture thread. The block ended now, and lyrics run on the corrected clock."""
        timer = self.word_timer
        if timer is not None and self.timing_session is not None:
            timer.feed(samples, rate, self.position + self.offset / 1000 - len(samples) / rate, self.track.playing)

    def timing_label(self):
        """What learning is doing for this song, or nothing when it is not involved."""
        if self.lyrics.timing_source == "learned":
            return "Word timing learned on this PC"
        following = self.timing_session is not None and not self.audio.error
        return "Line synced · learning word timing" if following else ""

    def forget_learned_timing(self, all_songs=False):
        # This listen must not save itself again.
        if self.timing_session is not None:
            self.timing_session = None
            self.word_timer.abandon_song()
        try:
            if all_songs:
                self.learned_store.forget_all()
            else:
                self.learned_store.forget(self.track)
        except OSError as error:
            self.lyric_save_error = self.error = f"Could not forget word timing: {error}"
            self.settingChanged.emit()
            return
        self._relearn_lyrics()

    def set_demo(self, enabled):
        self.demo = enabled
        self.generation += 1
        if enabled:
            self.background_artwork = b""
            self.song_offset = 0
            self.offset = self.global_offset
            self.saved_lyric_kind = ""
            self.artwork_worker.latest_key = None
            self.artwork_pending = None
            self.demo_position = 8.0
            self.demo_anchor = time.monotonic()
            self.demo_playing = True
            self.halo_struck_at = time.monotonic()
            self.track = Track("In the light we made", "Halo Studio · visual demo", "Sound in colour",
                               60, 8, True, True, observed_at=time.monotonic())
            self.lyrics = self._with_learned(Lyrics(parse_lrc(DEMO_LRC), "Original demo text · line-synced"))
            self._restart_word_timing()
        else:
            self.lookup_signature = None
            self.track = Track()
            self.accept_track(self.live_track)
        self.update_palette()
        self.trackChanged.emit()
        self.lyricsChanged.emit()
        self.settingChanged.emit()

    def transport(self, action):
        if self.demo:
            if action == "toggle":
                self.demo_position = self.position
                self.demo_anchor = time.monotonic()
                self.demo_playing = not self.demo_playing
                self.track.playing = self.demo_playing
            else:
                self.demo_position = (self.position + (5 if action == "next" else -5)) % 60
                self.demo_anchor = time.monotonic()
            self.trackChanged.emit()
        else:
            self.spotify.command(action)

    def seek(self, seconds):
        if self.demo:
            self.demo_position = seconds
            self.demo_anchor = time.monotonic()
        else:
            self.spotify.command("seek", seconds)

    def tick(self):
        now = time.monotonic()
        elapsed = max(0, min(.1, now - self.last_tick_at))
        self.last_tick_at = now
        if self.track.connected and self.track.playing and not self.reduced_motion:
            self.motion_time += elapsed
            if self.halo_animation == "momentum":
                rate = self.momentum.rate(self.motion_speed)
            elif self.halo_animation != "still":
                rate = self.motion_speed / 45 / 26.28
                if self.halo_animation == "idle":
                    rate *= .18
                elif self.halo_animation == "music":
                    rate *= .4 + 1.4 * self.pulse
            if self.halo_animation != "still":
                self.motion_phase = (self.motion_phase + elapsed * rate) % 1.
                self.motion_cycles += elapsed * rate
        self.halo_primary, self.halo_secondary = self.palette_transition.at(now)
        if self.demo:
            self.position = (self.demo_position + (now - self.demo_anchor if self.demo_playing else 0)) % 60
        else:
            self.position = self.track.position + (max(0, now - self.track.observed_at) if self.track.playing else 0)
            if self.track.duration:
                self.position = min(self.position, self.track.duration)
        # Stop capturing output when the player is paused, absent, or demo is active.
        if self.timing_session is not None and self.word_timer.failed:
            self.timing_session = None
            self.lyricsChanged.emit()
        reacting = (self.reactive and self.track.playing and not self.demo
                    and not self.reduced_motion and self.halo_animation != "still")
        self.audio.enabled = reacting or (self.timing_session is not None and self.track.playing)
        target = self.audio.level if reacting and not self.audio.error else 0.
        accent = self.audio.accent if reacting and not self.audio.error else 0.
        bands = self.audio.bands if reacting and not self.audio.error else None
        if self.demo and self.demo_playing:
            target = accent = .25 + .65 * max(0, math.sin(now * 3.6)) ** 6
            bands = demo_bands(now, accent)
        if not self.reduced_motion:
            if self.halo_animation == "music":
                # Round each accent into a swell, with a lingering light trail.
                self.pulse = envelope(self.pulse, target, elapsed, attack=.045, release=.22)
            else:
                self.pulse = envelope(self.pulse, target, elapsed)
            if self.halo_animation == "momentum":
                self.surge = self.momentum.step(elapsed, accent)
            if self.track.connected and self.track.playing:
                self.tide.step(elapsed, water_rate(self), accent)
                self.corona.step(elapsed, water_rate(self), accent, None if self.demo else self.audio.raw_level)
                self.swarm.step(elapsed, firefly_rate(self), accent)
                self.equalizer.step(elapsed, water_rate(self), bands)
                self.weather.step(elapsed, water_rate(self), accent, None if self.demo else self.audio.raw_level, hears_music(self))
            else:
                self.weather.step(elapsed, 0.)      # a song paused in mid-strike must not hold the lightning still

    def close(self):
        self.timer.stop()
        self.audio.close()
        if self.word_timer is not None:
            self._close_word_timing()
        self.spotify.stop()
        self.spotify.wait(5500)
        self.artwork_worker.closing = True
        self.artwork_thread.quit()
        self.artwork_thread.wait(22000)
        self.lyrics_worker.closing = True
        self.lyrics_thread.quit()
        self.lyrics_thread.wait(18000)
        self.settings.sync()
        shutdown_lens()
        shutdown_field_renderer()
        shutdown_eclipse_renderer()
        shutdown_orbit_renderer()
        shutdown_storm_renderer()
        shutdown_equalizer_renderer()
        shutdown_water_renderer()
        shutdown_space_renderer()


class LyricChoiceDialog(QDialog):
    """Inspect alternate sources without replacing the playing song's lyrics."""
    def __init__(self, owner, controller):
        super().__init__(owner)
        self.c = controller
        self.setWindowTitle("Halo · Choose lyrics")
        self.setMinimumSize(560, 420)
        self.resize(660, 500)
        layout = QVBoxLayout(self)
        self.song = label("")
        self.song.setTextFormat(Qt.TextFormat.PlainText)
        self.song.setWordWrap(True)
        layout.addWidget(self.song)
        self.status = label("")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.choices = SmoothList()
        self.choices.setAccessibleName("Matching lyric recordings")
        self.choices.currentRowChanged.connect(self.preview_choice)
        layout.addWidget(self.choices, 1)
        self.preview = QTextEdit()         # QPlainTextEdit can only scroll by whole lines
        self.preview.setReadOnly(True)
        self.preview.setAccessibleName("Selected lyric text preview")
        self.preview.setMaximumHeight(150)
        layout.addWidget(self.preview)
        buttons = QHBoxLayout()
        self.choose = QPushButton("Use these lyrics")
        self.choose.clicked.connect(self.save_choice)
        buttons.addWidget(self.choose)
        buttons.addStretch()
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        buttons.addWidget(close)
        layout.addLayout(buttons)
        self._choice_ids = []
        self.c.lyricChoicesChanged.connect(self.sync)
        self.c.trackChanged.connect(self.sync)
        self.c.lyricsChanged.connect(self.sync)
        self.sync()

    def sync(self):
        self.song.setText(f"{self.c.track.title} · {self.c.track.artist}")
        self.status.setText(self.c.lyric_choices_status)
        ids = [str(item["id"]) for item in self.c.lyric_choices]
        if ids != self._choice_ids:
            self._choice_ids = ids
            self.choices.clear()
            for item in self.c.lyric_choices:
                seconds = max(0, round(item.get("duration", 0)))
                duration = f"{seconds // 60}:{seconds % 60:02}"
                timing = "Word timed" if item.get("word_synced") else "Line timed" if item.get("timed") else "No timed lyrics"
                if item.get("credit"):
                    timing += f" · {item['credit']['source']}"
                self.choices.addItem(f"{item.get('title', '')}\n{item.get('artist', '')} · {item.get('album') or 'Album not supplied'} · {duration} · {timing}")
            if ids:
                self.choices.setCurrentRow(0)
            else:
                self.preview.clear()
        self.preview_choice(self.choices.currentRow())

    def preview_choice(self, index):
        valid = 0 <= index < len(self.c.lyric_choices)
        self.choose.setEnabled(valid and self.c.lyric_choices[index].get("timed", False)
                               and self.c.can_correct_lyrics() and self.c.selection_generation is None)
        self.preview.setPlainText(str(self.c.lyric_choices[index].get("preview", "")) if valid else "")

    def save_choice(self):
        index = self.choices.currentRow()
        if 0 <= index < len(self.c.lyric_choices):
            self.c.select_lyric_source(self.c.lyric_choices[index]["id"])


class MainWindow(DesktopBackdrop):
    def __init__(self, controller):
        super().__init__(controller)
        self.c = controller
        self.exiting = False
        self.position_dialog = None
        self.lyric_choice_dialog = None
        self.mode_library = None
        self._mode_return_settings = None
        self._mode_return_immersive = False
        self._return_to_immersive_settings = False
        self._workspace_geometry = None
        self._immersive_return_page = "listening"
        self._initial_placed = False
        self._placing_initial = False
        self._return_maximized = controller.settings.value("window_maximized", False, type=bool)
        self.mini_player = None
        self.share_dialog = None
        self._light_key = None
        self._light_at = 0.
        self._light_rect = None
        # The taskbar and Alt+Tab say "Halo"; the window itself shows no title (see titlebar.py).
        self.setWindowTitle("Halo")
        self.setWindowIcon(make_icon())
        # Scrolling a page scrolls it, smoothly; sliders and dropdowns take the wheel only once clicked.
        self.wheel_guard = install_wheel_guard(self, lambda: controller.reduced_motion)
        # Settings shows the update state, so the service exists before the pages are built.
        self.updates = UpdateService(controller, parent=self)
        self.update_prompt = None
        self.update_history = None
        self._update_dot_shown = ""
        build_main(self, controller)
        # Windows' ordinary frame, kept for the fullscreen room; the workspace lets the wall run to the top.
        self._framed_flags = self.windowFlags()
        # Qt's safe-area margin uses 96-DPI metrics; Halo measures the strip itself (_fit_title_strip).
        self.setAttribute(Qt.WidgetAttribute.WA_ContentsMarginsRespectsSafeArea, False)
        self._title_strip(True)
        self.settings_shortcut = QShortcut(QKeySequence("Ctrl+,"), self)
        self.settings_shortcut.activated.connect(self.open_settings)
        # Every place and action has a key; tooltips show them.
        self.place_shortcuts = []
        for number, key in enumerate(("listening", "modes", "halo", "lyrics", "scenes"), start=1):
            shortcut = QShortcut(QKeySequence(f"Ctrl+{number}"), self)
            shortcut.activated.connect(lambda key=key: self.nav_buttons[key].click())
            self.place_shortcuts.append(shortcut)
        for sequence, callback in (("F11", self.toggle_immersive), ("Ctrl+Shift+M", self.open_mini_player),
                                   ("Ctrl+Shift+S", self.open_share_card),
                                   ("Ctrl+Left", lambda: self.c.transport("previous") if self.c.track.connected else None),
                                   ("Ctrl+Right", lambda: self.c.transport("next") if self.c.track.connected else None)):
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.activated.connect(callback)
            self.place_shortcuts.append(shortcut)

        self.immersive = Immersive(controller, parent=self, embedded=True)
        self.app_stack.addWidget(self.immersive)
        self.immersive.setWindowIcon(self.windowIcon())
        self.immersive.exited.connect(self._leave_immersive)
        self.immersive.backgroundRequested.connect(self.open_background_settings)
        self.immersive.modesRequested.connect(lambda: self.open_modes("scenes"))
        self.immersive.miniRequested.connect(self.open_mini_player)
        self.settings_dialog.finished.connect(self._restore_immersive_after_settings)
        self.settings_dialog.pages.currentChanged.connect(lambda _index: self.sync_navigation())
        self.overlay = FloatingLyrics(controller)
        self.edges = []
        self.rebuild_edges()
        QApplication.instance().screenAdded.connect(lambda _: self.rebuild_edges())
        QApplication.instance().screenRemoved.connect(lambda _: self.rebuild_edges())
        self.tray = QSystemTrayIcon(make_icon(), self)
        self.tray.setToolTip("Halo · music companion")
        menu = QMenu()
        menu.addAction("Open Halo", self.reopen)
        menu.addAction("Settings", self.open_settings)
        menu.addAction("Modes", self.open_modes)
        menu.addAction("Immersive view", self.fullscreen)
        menu.addAction("Mini player", self.open_mini_player)
        styles = menu.addMenu("Mini player style")
        group = QActionGroup(styles)
        self.tray_mini_styles = {}
        for key, name, description in MINI_STYLES:
            action = styles.addAction(name)
            action.setCheckable(True)
            action.setToolTip(description)
            action.setChecked(controller.mini_style == key)
            action.triggered.connect(lambda _checked=False, key=key: self.choose_mini_style(key))
            group.addAction(action)
            self.tray_mini_styles[key] = action
        menu.addSeparator()
        self.tray_glow = menu.addAction("Screen-edge glow")
        self.tray_glow.setCheckable(True)
        self.tray_glow.setChecked(controller.glow)
        self.tray_glow.triggered.connect(self.glow.setChecked)
        menu.addSeparator()
        self.tray_update = menu.addAction(self.updates.action_text(), self.update_clicked)
        menu.addAction("Update history", self.open_update_history)
        menu.addAction("Quit Halo", self.quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda reason: self.reopen() if reason == QSystemTrayIcon.ActivationReason.Trigger else None)
        self.tray.show()
        self.tray.messageClicked.connect(self._tray_message_clicked)
        self.updates.changed.connect(self._sync_update_action)
        self.updates.offer.connect(self.offer_update)
        self.updates.notice.connect(self._update_notice)
        self.updates.quitRequested.connect(self.quit)
        controller.trackChanged.connect(self.refresh)
        controller.lyricsChanged.connect(self.refresh_lyrics)
        controller.settingChanged.connect(lambda: self.tray_glow.setChecked(controller.glow))
        controller.settingChanged.connect(self._sync_mini_style)
        controller.settingChanged.connect(self.place_overlay)
        controller.settingChanged.connect(self.sync_navigation)
        controller.paletteChanged.connect(self.update)
        # The wall's light: set once at launch, then changed by the Appearance setting or by Windows.
        self._appearance = getattr(controller, "appearance", "system")
        controller.settingChanged.connect(self.sync_theme)
        QApplication.styleHints().colorSchemeChanged.connect(lambda *_: self.sync_theme(force=True))
        self.draw_timer = QTimer(self)
        self.draw_timer.timeout.connect(self.draw)
        self.draw_timer.start(16)
        self.refresh()
        self.refresh_lyrics()
        self.sync_navigation()
        self.page_escape = QShortcut(QKeySequence("Esc"), self)
        self.page_escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.page_escape.activated.connect(self._escape_page)
        self.player_shortcut = QShortcut(QKeySequence("Space"), self.player)
        self.player_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.player_shortcut.activated.connect(lambda: self.c.transport("toggle") if self.c.track.connected else None)
        self.listening_space = QShortcut(QKeySequence("Space"), self.listening_page)
        self.listening_space.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.listening_space.activated.connect(lambda: self.c.transport("toggle") if self.c.track.connected else None)

    def _title_strip(self, on):
        """The wall runs up under Windows' own keys; the fullscreen room has no strip at all."""
        if TITLE_STRIP:
            flags = WORKSPACE_FLAGS if on else self._framed_flags
            if self.windowFlags() != flags:
                # Windows reports the window's state again after its frame changes. That late report can
                # say "not maximised" (always, for a window that isn't on screen); changeEvent undoes it.
                self._strip_echo = True
                QTimer.singleShot(400, self, self._strip_settled)
                # overrideWindowFlags keeps the window (no re-creation, no hide) and lets the title hint stay off.
                self.overrideWindowFlags(flags)
                if self.windowHandle() is not None:
                    self.windowHandle().setFlags(flags)
        self._fit_title_strip()

    def _strip_settled(self):
        self._strip_echo = False

    def title_strip_height(self):
        return strip_height(self) if TITLE_STRIP and self.windowFlags() & EXPANDED else 0

    def _fit_title_strip(self):
        # The header sits just under the keys; without the strip it keeps its old breathing room.
        strip = self.title_strip_height()
        self.shell_layout.setContentsMargins(22, strip + 4 if strip else 14, 22, 6)

    def sync_theme(self, force=False):
        appearance = getattr(self.c, "appearance", "system")
        if appearance == self._appearance and not force:
            return
        if appearance != self._appearance:
            self._appearance = appearance
            theme.follow(appearance)
        if theme.apply(theme.resolve(appearance)) and hasattr(self, "lyrics_badge"):
            self.refresh_lyrics()       # a credit's links carry their colour in the text
        # Windows' keys sit on the wall: dark keys on the light wall, light keys after hours.
        redraw_title_strip(self)

    def _immersive_active(self):
        return hasattr(self, "immersive") and self.app_stack.currentWidget() is self.immersive

    def _sync_preview_activity(self):
        if hasattr(self, "settings_dialog"):
            self.settings_dialog.sync_visibility()
        if self.mode_library is not None:
            self.mode_library._sync_timer()

    def _show_workspace(self):
        self.app_stack.setCurrentWidget(self.shell)
        if hasattr(self, "page_escape"):
            self.page_escape.setEnabled(True)
        if self.isFullScreen():
            maximized = self._return_maximized
            placing = self._placing_initial
            self._placing_initial = True
            self._leaving_room = True
            try:
                self.showNormal()
                # The strip goes back on before the window is placed. Its saved place was measured with the
                # strip, and when the strip returns Windows keeps the frame where it is and grows the wall up
                # into the old title bar, so placing first left the window that much too high.
                self._title_strip(True)
                if maximized:
                    self.showMaximized()
                elif self._workspace_geometry is not None:
                    target = QRect(self._workspace_geometry)
                    self.setGeometry(target)
                    # Qt is still working from the old frame's margins for a moment, which leaves the window a
                    # few pixels off and creeping further each trip; place it again once the new frame is known.
                    QTimer.singleShot(0, self, lambda: self._settle_workspace_geometry(target))
            finally:
                self._return_maximized = maximized
                self._placing_initial = placing
                self._leaving_room = False
        self._title_strip(True)

    def _settle_workspace_geometry(self, target):
        if (not self.exiting and not self.isFullScreen() and not self.isMaximized() and not self.isMinimized()
                and self.geometry() != target):
            self.setGeometry(target)

    def navigate(self, page):
        """Change the visible page; no dialog or second native window is opened."""
        widgets = {"listening": self.listening_page, "settings": self.settings_dialog,
                   "modes": self.mode_library}
        target = widgets.get(page)
        if target is None or self.exiting:
            return
        if self.sheet.isVisible():
            self.sheet.dismiss()
        self._show_workspace()
        self.current_page = page
        self.page_stack.setCurrentWidget(target)
        target.show()
        self.sync_navigation()
        self._sync_preview_activity()

    def sync_navigation(self):
        if not hasattr(self, "nav_buttons"):
            return
        section = getattr(self.settings_dialog, "section", "general")
        selected = (section if section != "general" else "settings") if self.current_page == "settings" else self.current_page
        for key, button in self.nav_buttons.items():
            button.setChecked(key == selected)
        if hasattr(self, "now_playing"):
            # The museum label already names the song on the Listening wall.
            self.now_playing.setVisible(self.current_page != "listening")
        for button in self.findChildren(GlassButton):
            if button.c is None:
                button.c = self.c
            button._settle_motion()
        if hasattr(self, "atmosphere_label"):
            spec = find_mode("halo", self.c.halo_mode)
            self.atmosphere_label.setText(f"{self.c.palette} · {spec.title if spec else self.c.halo_mode}")

    def _escape_page(self):
        if self.sheet.isVisible():
            self.sheet.dismiss()
        elif self._immersive_active():
            self.immersive.leave()
        elif self.current_page == "modes" and self.mode_library is not None:
            self.mode_library.reject()
        elif self.current_page == "settings":
            self.settings_dialog.reject()

    def show_sheet(self, dialog, title):
        if not getattr(dialog, "_halo_sheet_connected", False):
            dialog.finished.connect(lambda _result, item=dialog: self.sheet.finished(item))
            dialog._halo_sheet_connected = True
        self.sheet.present(dialog, title)

    def _leave_immersive(self):
        if self.exiting:
            return
        self._show_workspace()
        self.navigate(self._immersive_return_page)
        self.reopen()

    def checkbox(self, text, setting, layout, tooltip):
        check = QCheckBox(text)
        check.setChecked(getattr(self.c, setting))
        check.setToolTip(tooltip)
        check.toggled.connect(lambda value: self.c.set(setting, value))
        layout.addWidget(check)
        self.setting_controls[setting] = check
        return check

    def slider(self, layout, text, name, low, high, suffix):
        row = QHBoxLayout()
        row.addWidget(label(text, "muted"))
        row.addStretch()
        value_label = label(str(getattr(self.c, name)) + suffix, "muted")
        row.addWidget(value_label)
        layout.addLayout(row)
        slider = GlassSlider(Qt.Orientation.Horizontal)
        slider.setAccessibleName(text)
        slider.setRange(low, high)
        slider.setValue(getattr(self.c, name))
        slider.valueChanged.connect(lambda value: (self.c.set(name, value), value_label.setText(str(getattr(self.c, name)) + suffix)))
        layout.addWidget(slider)

    def rebuild_edges(self):
        for edge in self.edges:
            edge.close()
            edge.deleteLater()
        self.edges = [EdgeOverlay(self.c, screen) for screen in QApplication.screens()]
        self.place_overlay()

    def overlay_screen(self):
        return next((screen for screen in QApplication.screens() if screen.name() == self.c.floating_screen),
                    QApplication.primaryScreen())

    def place_overlay(self):
        self.overlay.place(self.overlay_screen())

    def open_position_settings(self):
        if self.position_dialog is None:
            self.position_dialog = PositionDialog(self.c, self)
            self.position_dialog.setStyleSheet("QDialog#positionDialog { background: transparent; }")
        self.show_sheet(self.position_dialog, "Lyric placement")

    def open_settings(self):
        # Lighting, Lyrics and Immersive are sections of Settings too; the Settings key always goes to General.
        there = (self.current_page == "settings" and not self._immersive_active()
                 and getattr(self.settings_dialog, "section", "general") == "general")
        if there:
            self.reopen()
            self.sync_navigation()
        else:
            self.open_settings_section("general")
        # The first time Settings opens while the key carries the update dot, show what the dot is about.
        if self.updates.state == "ready" and self.updates.release is not None:
            version = self.updates.release.version
            if self._update_dot_shown != version:
                self._update_dot_shown = version
                self.settings_dialog.show_updates(glide=there)

    def open_settings_section(self, section="general"):
        if self._immersive_active():
            self._return_to_immersive_settings = True
        self.navigate("settings")
        self.settings_dialog.open_studio(section)
        self.sync_navigation()
        if not self.isVisible() or self.isMinimized():
            self.reopen()

    def open_modes(self, kind="all"):
        from .mode_library import ModeLibrary
        kind = kind if isinstance(kind, str) else "all"
        if self.mode_library is None:
            self.mode_library = ModeLibrary(self, self.c, embedded=True)
            self.page_stack.addWidget(self.mode_library)
            self.mode_library.finished.connect(self._restore_after_modes)
        if self.current_page != "modes" or self._immersive_active():
            self._mode_return_settings = self.settings_dialog.section if self.current_page == "settings" and not self._immersive_active() else None
            self._mode_return_immersive = self._immersive_active()
        self.navigate("modes")
        self.mode_library.open_page(kind)
        if not self.isVisible() or self.isMinimized():
            self.reopen()

    def _restore_after_modes(self, *_):
        settings_section = self._mode_return_settings
        return_immersive = self._mode_return_immersive
        self._mode_return_settings = None
        self._mode_return_immersive = False
        if not self.exiting:
            if settings_section:
                self.open_settings_section(settings_section)
            elif return_immersive:
                self.fullscreen()
            else:
                self.navigate("listening")

    def open_background_settings(self):
        self._return_to_immersive_settings = self._immersive_active()
        self.navigate("settings")
        self.settings_dialog.open_backgrounds()
        self.sync_navigation()

    def _restore_immersive_after_settings(self, *_):
        return_immersive = self._return_to_immersive_settings
        self._return_to_immersive_settings = False
        if self.exiting:
            return
        if return_immersive:
            self.fullscreen()
        else:
            self.navigate("listening")

    def refresh(self):
        song = (self.c.track.key, self.c.track.connected, self.c.demo)
        if getattr(self, "_label_song", None) not in (None, song):
            self.museum_label.turn()
        self._label_song = song
        self.title.setText(self.c.track.title)
        self.artist.setText(self.c.track.artist)
        self.player_title.setText(self.c.track.title)
        self.player_artist.setText(self.c.track.artist)
        source = self.c.track.source or "Your player"
        self.album_label.setText(self.c.track.album)
        self.album_label.setVisible(bool(self.c.track.album))
        # Which player it is, once there is one; the title already says when Halo is waiting.
        playing_from = self.c.track.connected and not self.c.demo
        self.badge.setText(source if playing_from else "")
        self.badge.setAccessibleName(f"Playing from {source}" if playing_from else "")
        self.badge.setVisible(playing_from)
        self.status_dot.setVisible(playing_from)
        self.play.setText("Ⅱ" if self.c.track.playing else "▶")
        for item in [self.play, self.previous, self.next, self.progress]:
            item.setEnabled(self.c.track.connected)
        self.share_button.setEnabled(self.c.track.connected)
        self.demo_button.setText("Back to your music" if self.c.demo else "Try the visual demo")
        self.demo_button.setVisible(self.c.demo or not self.c.track.connected)
        self.listening_page.fit_label()
        self.immersive.refresh()
        if self.mini_player is not None:
            self.mini_player.refresh()

    def refresh_lyrics(self):
        message = self.c.lyrics.message
        if self.c.demo:
            status = "Demo lyrics"
        elif self.c.lyrics.lines:
            word_lines = sum(bool(getattr(line, "words", ())) for line in self.c.lyrics.lines if line.text.strip())
            line_count = sum(bool(line.text.strip()) for line in self.c.lyrics.lines)
            status = (self.c.timing_label() or ("Word synced" if word_lines and word_lines == line_count
                      else "Mixed timing" if word_lines else "Line synced · words estimated"))
        elif not self.c.track.connected:
            status = "Waiting for a song"
        elif message.startswith("Finding"):
            status = "Finding lyrics…"
        elif "untimed" in message:
            status = "Untimed lyrics only"
        elif "instrumental" in message:
            status = "Instrumental"
        elif "busy" in message or "unavailable" in message or "reach" in message:
            status = "Service unavailable"
        else:
            status = "No synced lyrics"
        # Some sources ask for their name, linked, beside the lyrics they gave.
        self.lyrics_badge.setText((not self.c.demo and credit_html(self.c.lyrics, theme.hexc("#55625e").name())) or status)
        self.lyrics_badge.setToolTip(message)
        self.retry_button.setEnabled(self.c.track.connected and not self.c.demo)

    def draw(self):
        c = self.c
        visible = c.track.connected and c.track.playing
        main_visible = self.isVisible() and not self.isMinimized()
        immersive_visible = main_visible and self._immersive_active()
        modes_visible = main_visible and self.mode_library is not None and self.mode_library.isVisible()
        for edge in self.edges:
            should_show = c.glow and visible and not immersive_visible and c.intensity > 0
            if should_show != edge.isVisible():
                edge.setVisible(should_show)
            if should_show:
                edge.update()
        preview = bool(self.position_dialog and self.position_dialog.isVisible()
                       and self.position_dialog.desktop_preview.isChecked())
        self.overlay.previewing = preview
        mini_visible = self.mini_player is not None and self.mini_player.isVisible()
        # The mini player already shows the line being sung; never letter it twice.
        should_float = not immersive_visible and not modes_visible and not mini_visible and (preview or
                       (c.floating and visible and bool(c.lyrics.lines) and not main_visible))
        if should_float != self.overlay.isVisible():
            self.overlay.setVisible(should_float)
        if should_float:
            self.overlay.update()
        if mini_visible:
            self.mini_player.tick()
        if main_visible:
            self.mark.update()
            for tile in self.mode_tiles:
                if tile.isVisible():
                    tile.update()
            self.canvas.update()
            if not self.progress.isSliderDown():
                self.progress.setValue(int(1000 * c.position / c.track.duration) if c.track.duration else 0)
            def stamp(seconds):
                value = max(0, int(seconds))
                return f"{value // 60}:{value % 60:02}"
            self.progress.fill_colour = mix(song_light(c), QColor("#ffffff"), .22)
            self.time_label.setText(stamp(c.position))
            self.duration_label.setText(stamp(c.track.duration))
            message = c.error or (c.audio.error if c.reactive and not c.demo else "")
            self.footer.setText(message or "No login needed · close to keep Halo in the tray")
            if not immersive_visible:
                self._refresh_light()
        if immersive_visible:
            self.immersive.tick()

    def spotlight(self):
        """The song's light on the wall: behind the print on Listening, a quiet wash elsewhere."""
        page = getattr(self, "listening_page", None)
        if page is None or not hasattr(self, "app_stack") or self.app_stack.currentWidget() is not self.shell:
            return None
        c = self.c
        if self.page_stack.currentWidget() is page:
            centre, radius = page.spotlight()
            origin = page.mapTo(self, QPoint(0, 0))
            breath = .5 + .5 * math.sin(c.motion_time * .55)
            strength = .82 + .09 * breath + .14 * min(1., c.pulse)
            return centre + QPointF(origin), radius, strength, c.motion_time
        return QPointF(self.width() / 2, -self.height() * .12), self.width() * .36, .42, 0.

    def _refresh_light(self):
        """Repaint only the spotlight's square, at most 30 times a second, and only when it changed."""
        light = self.spotlight()
        if light is None:
            return
        centre, radius, strength, drift = light
        key = (round(centre.x()), round(centre.y()), round(radius), round(strength * 96), round(drift * 20),
               self.c.halo_primary.rgba(), self.c.halo_secondary.rgba())
        now = time.monotonic()
        if key == self._light_key or now - self._light_at < 1 / 30:
            return
        self._light_key, self._light_at = key, now
        rect = self.spotlight_bounds(centre, radius).toAlignedRect().adjusted(-2, -2, 2, 2)
        self.museum_label.follow_light()
        self.update(rect if self._light_rect is None else rect.united(self._light_rect))
        self._light_rect = rect

    def open_mini_player(self):
        """Rest the window and keep playback at hand in a small always-on-top card."""
        if self.exiting:
            return
        self._remember_window_state()
        if self.sheet.isVisible():
            self.sheet.dismiss()
        if self._immersive_active():
            self._show_workspace()
            self.navigate(self._immersive_return_page)
        self.hide()
        self._show_mini()
        self._sync_preview_activity()

    def _show_mini(self, previous=None):
        """Show the mini player in the chosen style; in another style's place when one is given."""
        if self.mini_player is None:
            self.mini_player = create_mini(self.c)
            self.mini_player.setWindowIcon(self.windowIcon())
            self.mini_player.restoreRequested.connect(self.restore_from_mini)
            self.mini_player.closeRequested.connect(self.close_mini_player)
        self.mini_player.refresh()
        if previous is not None:
            self.mini_player.place_like(previous)
            self.mini_player.remember()
        else:
            self.mini_player.place()
        self.mini_player.show()
        self.mini_player.raise_()

    def choose_mini_style(self, key):
        """Pick a mini player style from the tray, and show the mini player in it."""
        self.c.set("mini_style", key)
        if self.mini_player is None or not self.mini_player.isVisible():
            self.open_mini_player()

    def _sync_mini_style(self):
        """Swap the mini player for the newly chosen style, in the same corner of the screen."""
        for key, action in getattr(self, "tray_mini_styles", {}).items():
            if action.isChecked() != (self.c.mini_style == key):
                action.setChecked(self.c.mini_style == key)
        mini = self.mini_player
        if mini is None or mini.STYLE == self.c.mini_style:
            return
        visible = mini.isVisible() and not self.exiting
        previous = mini.frameGeometry() if visible else None
        mini.hide()
        mini.deleteLater()
        self.mini_player = None
        if visible:
            self._show_mini(previous)

    def restore_from_mini(self):
        self.close_mini_player()
        self.reopen()

    def close_mini_player(self):
        if self.mini_player is not None and self.mini_player.isVisible():
            self.mini_player.remember()
            self.mini_player.hide()

    def open_share_card(self):
        """Make a picture of a lyric line, in the gallery's style, to copy or save."""
        if self.exiting or not self.c.track.connected:
            return
        if self.share_dialog is None:
            self.share_dialog = ShareCardDialog(self, self.c)
        if self._immersive_active():
            self._show_workspace()
            self.navigate(self._immersive_return_page)
        if not self.isVisible() or self.isMinimized():
            self.reopen()
        self.share_dialog.start()
        self.show_sheet(self.share_dialog, "Share a lyric card")

    def toggle_immersive(self):
        """F11 goes into Immersive and, from inside the room, back out again."""
        if self._immersive_active() and self.isFullScreen():
            self.immersive.leave()
        else:
            self.fullscreen()

    def fullscreen(self):
        if self._immersive_active() and self.isFullScreen():
            return
        self._remember_window_state()
        if not self.isFullScreen() and not self.isMaximized():
            self._workspace_geometry = self.geometry()
        self._immersive_return_page = "listening"
        if self.sheet.isVisible():
            self.sheet.dismiss()
        self.immersive.refresh()
        self.app_stack.setCurrentWidget(self.immersive)
        self.page_escape.setEnabled(False)
        self.immersive.show()
        self._title_strip(False)
        self.showFullScreen()
        self.activateWindow()
        self._sync_preview_activity()

    def open_update_history(self):
        """Every version in one short line, newest first, with any waiting update on top."""
        if self.exiting:
            return
        if self._immersive_active():
            self.immersive.leave()
        if not self.isVisible() or self.isMinimized():
            self.reopen()
        if self.update_history is None:
            self.update_history = UpdateHistory(self.updates, self)
        self.update_history.sync()
        self.show_sheet(self.update_history, "Update history")

    def update_clicked(self):
        """The tray's and Settings' update key: check now, or open the update that is waiting."""
        if self.updates.state in ("ready", "available"):
            self.offer_update(True)
        elif not self.updates.busy():
            self.updates.check(manual=True)

    def offer_update(self, asked=False):
        """Ask before installing, in the window's sheet. Unasked, never over the room or another sheet."""
        if self.updates.state not in ("ready", "available") or self.exiting:
            return
        on_screen = self.isVisible() and not self.isMinimized() and not self._immersive_active()
        if asked or (on_screen and not self.sheet.isVisible()):
            if self._immersive_active():
                self.immersive.leave()
            if not self.isVisible() or self.isMinimized():
                self.reopen()
            if self.update_prompt is None:
                self.update_prompt = UpdatePrompt(self.updates, self)
            self.update_prompt.sync()
            self.show_sheet(self.update_prompt, self.update_prompt.title())
        elif self.updates.state == "ready":
            # Out of sight (tray, Immersive, another sheet): say so, and open the card on a click.
            self.tray.showMessage(f"Halo {self.updates.release.version} is ready",
                                  "Click to see what's new and install it.", make_icon(), 10000)

    def _tray_message_clicked(self):
        # Halo's only tray notifications are about updates; a click opens the one that is waiting.
        if self.updates.state in ("ready", "available"):
            self.offer_update(True)

    def _update_notice(self, title, message):
        """Results of a check or an update. Settings shows them on its own page; elsewhere the tray does."""
        on_settings = (self.isVisible() and not self.isMinimized() and self.current_page == "settings"
                       and getattr(self.settings_dialog, "section", "") == "general")
        if not on_settings:
            self.tray.showMessage(title, message, make_icon(), 8000)

    def _sync_update_action(self):
        self.tray_update.setText(self.updates.action_text())
        self.tray_update.setEnabled(not self.updates.busy())
        # A red dot on the Settings key for as long as a downloaded, checked update waits to be installed.
        ready = self.updates.state == "ready" and self.updates.release is not None
        self.settings_button.set_badge(ready, f"Halo {self.updates.release.version} is ready to install" if ready else "")

    def import_lrc(self):
        filename, _ = QFileDialog.getOpenFileName(self, "Import timed lyrics for this song", "", "Timed lyrics (*.lrc *.elrc *.lyricsfile.yaml *.yaml *.yml)")
        if not filename:
            return
        try:
            self.c.import_lyrics(filename)
        except Exception as error:
            QMessageBox.warning(self, "Couldn't import lyrics", str(error))

    def choose_lyrics(self):
        if not self.c.can_correct_lyrics():
            return
        if self.lyric_choice_dialog is None:
            self.lyric_choice_dialog = LyricChoiceDialog(self, self.c)
        self.show_sheet(self.lyric_choice_dialog, "Choose a lyric match")
        self.c.find_lyric_choices()

    def reopen(self):
        if self.mini_player is not None and self.mini_player.isVisible():
            self.close_mini_player()
        if self._immersive_active():
            self._title_strip(False)
            self.showFullScreen()
        else:
            self.showMaximized() if self._return_maximized else self.showNormal()
        self.raise_()
        self.activateWindow()
        self._sync_preview_activity()

    def _remember_window_state(self):
        if self._immersive_active():
            return
        if not self.isMinimized() and not self.isFullScreen():
            self._return_maximized = self.isMaximized()
        self.c.settings.setValue("window_maximized", self._return_maximized)

    def showEvent(self, event):
        super().showEvent(event)
        self._fit_title_strip()
        if not self._initial_placed:
            self._initial_placed = True
            requested_maximized = self._return_maximized or self.isMaximized()
            screen = QApplication.screenAt(QCursor.pos()) or self.screen() or QApplication.primaryScreen()
            area = screen.availableGeometry()
            self._placing_initial = True
            try:
                # Small or highly scaled displays can be narrower than the
                # workspace minimum; never let the first window spill off-screen.
                fit = QSize(max(1, area.width() - 64), max(1, area.height() - 80))
                self.setMinimumSize(self.minimumSize().boundedTo(fit))
                self.resize(self.size().boundedTo(fit))
                bounds = self.frameGeometry()
                bounds.moveCenter(area.center())
                self.move(bounds.topLeft())
            finally:
                self._placing_initial = False
            self._return_maximized = requested_maximized
            if requested_maximized:
                QTimer.singleShot(0, self, self.showMaximized)
        QTimer.singleShot(0, self, self._sync_preview_activity)

    def changeEvent(self, event):
        if (event.type() == QEvent.Type.WindowStateChange and getattr(self, "_strip_echo", False)
                and not event.oldState() & Qt.WindowState.WindowFullScreen
                and not self._immersive_active() and self._return_maximized
                and not self.isMaximized() and not self.isMinimized() and not self.isFullScreen()):
            # The late report after a title-strip switch: keep the workspace maximised.
            self._strip_echo = False
            super().changeEvent(event)
            self.showMaximized()
            return
        if (event.type() == QEvent.Type.WindowStateChange and hasattr(self, "_return_maximized")
                and event.oldState() & Qt.WindowState.WindowFullScreen):
            # Windows can deliver its final fullscreen-exit event after Qt has
            # already restored the workspace. Preserve the workspace preference
            # through that native transition and reassert its maximized state.
            maximized, placing = self._return_maximized, self._placing_initial
            self._placing_initial = True
            try:
                super().changeEvent(event)
                # While _show_workspace is leaving the room it maximises the window itself, after the strip
                # is back; maximising here first would place the window with the room's frame.
                if (not self._immersive_active() and not self.isMinimized() and not getattr(self, "_leaving_room", False)
                        and maximized and not self.isMaximized()):
                    self.showMaximized()
            finally:
                self._return_maximized = maximized
                self._placing_initial = placing
            QTimer.singleShot(0, self, self._sync_preview_activity)
            return
        super().changeEvent(event)
        if event.type() in (QEvent.Type.ActivationChange, QEvent.Type.WindowStateChange):
            # A safety net: repaint the whole wall, so nothing Windows drew at the top can linger.
            self.update()
        if (event.type() == QEvent.Type.WindowStateChange and hasattr(self, "_return_maximized")
                and not self._placing_initial):
            self._remember_window_state()
            QTimer.singleShot(0, self, self._sync_preview_activity)

    def hideEvent(self, event):
        super().hideEvent(event)
        self._sync_preview_activity()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "sheet"):
            self.sheet.setGeometry(self.rect())

    def nativeEvent(self, event_type, message):
        # Keep Windows' old fallback caption from ever being painted over the wall (titlebar.handle_message).
        if self.windowFlags() & EXPANDED and bytes(event_type) == b"windows_generic_MSG":
            handled, result = handle_message(message)
            if handled:
                return True, result
        # QWidget's own nativeEvent only answers "not handled" on Windows.
        return False, 0

    def event(self, event):
        if event.type() == QEvent.Type.WinIdChange:
            allow_taskbar_reveal(self.effectiveWinId())
        elif event.type() == QEvent.Type.DevicePixelRatioChange:
            # Another monitor, another scale: the strip's height changes with it.
            QTimer.singleShot(0, self, self._fit_title_strip)
        return super().event(event)

    def quit(self):
        self._remember_window_state()
        self.exiting = True
        self._return_to_immersive_settings = False
        self._mode_return_settings = None
        self._mode_return_immersive = False
        if self.sheet.isVisible():
            self.sheet.dismiss()
        if self.mode_library is not None:
            self.mode_library.hide()
        self.settings_dialog.hide()
        self.immersive.hide()
        self.immersive.media_background.close()
        self.overlay.hide()
        if self.mini_player is not None:
            self.mini_player.hide()
        for edge in self.edges:
            edge.hide()
        QApplication.quit()

    def closeEvent(self, event):
        self._remember_window_state()
        if not self.exiting and self.tray.isSystemTrayAvailable():
            event.ignore()
            if self.sheet.isVisible():
                self.sheet.dismiss()
            self.hide()
        else:
            self.quit()
            event.accept()


def main():
    parser = argparse.ArgumentParser(description="Halo · Windows music companion")
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--offline", action="store_true", help="Disable the Windows media bridge")
    parser.add_argument("--settings", action="store_true", help="Open Halo settings on launch")
    parser.add_argument("--modes", action="store_true", help="Open the Modes library on launch")
    parser.add_argument("--mode-category", choices=("all", "lyrics", "scenes", "halo", "mine"), default="all")
    parser.add_argument("--snapshot", help="Save a UI preview and quit (for development)")
    parser.add_argument("--snapshot-view", choices=("main", "immersive", "position", "settings", "modes", "share", "mini"), default="main",
                        help="Choose the view for a development snapshot")
    parser.add_argument("--settings-section", choices=("general", "halo", "lyrics", "scenes"), default="general",
                        help="Choose a settings section for a development snapshot")
    parser.add_argument("--report", help="Write a live validation report and quit after 12 seconds")
    parser.add_argument("--halo-mode", choices=[item[0] for item in HALO_MODES], help="Choose a halo mode")
    parser.add_argument("--lyric-style", type=lambda value: LYRIC_STYLE_ALIASES.get(value, value),
                        choices=[item[0] for item in LYRIC_STYLES], help="Choose a lyric animation")
    parser.add_argument("--immersive-mode", choices=[item[0] for item in IMMERSIVE_SCENES], help="Choose an immersive scene")
    parser.add_argument("--appearance", choices=[item[0] for item in theme.APPEARANCES], help="Light wall, dark wall, or match Windows")
    parser.add_argument("--mini-style", choices=MINI_STYLE_KEYS, help="Choose how the mini player looks")
    args = parser.parse_args()
    source_root = Path(__file__).resolve().parent.parent
    default_data = Path(os.getenv("LOCALAPPDATA", str(source_root))) / "Halo" if getattr(sys, "frozen", False) else source_root / ".data"
    data_dir = Path(os.getenv("HALO_DATA_DIR", str(default_data)))
    data_dir.mkdir(parents=True, exist_ok=True)
    from logging.handlers import RotatingFileHandler
    logging.basicConfig(level=logging.INFO, handlers=[RotatingFileHandler(data_dir / "halo.log", maxBytes=500_000, backupCount=2)])
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Halo")
    app.setOrganizationName("Halo")
    app.setApplicationVersion(__version__)
    app.setQuitOnLastWindowClosed(False)
    lock = QLockFile(str(data_dir / "instance.lock"))
    if not lock.tryLock(100):
        QMessageBox.information(None, "Halo is already running", "Open Halo from the system tray next to the clock.")
        return 0
    settings = QSettings(str(data_dir / "settings.ini"), QSettings.Format.IniFormat)
    c = Controller(settings, offline=args.offline)
    for setting in ("halo_mode", "lyric_style", "immersive_mode", "appearance", "mini_style"):
        if getattr(args, setting):
            c.set(setting, getattr(args, setting))
    theme.follow(c.appearance)
    theme.apply(theme.resolve(c.appearance))
    window = MainWindow(c)
    app.aboutToQuit.connect(c.close)
    app.aboutToQuit.connect(window.updates.close)
    window.show()
    if not (args.snapshot or args.report):
        # Finish an update that just happened, then check GitHub on schedule (packaged app only).
        window.updates.start()
    if args.settings:
        QTimer.singleShot(0, window.open_settings)
    if args.modes and not args.snapshot:
        QTimer.singleShot(0, lambda: window.open_modes(args.mode_category))
    if args.demo:
        c.set_demo(True)
    if args.snapshot and not args.report:
        if args.snapshot_view == "immersive":
            window.fullscreen()
        elif args.snapshot_view == "position":
            window.open_position_settings()
        elif args.snapshot_view == "settings":
            window.open_settings()
            index = [section[0] for section in window.settings_dialog.SECTIONS].index(args.settings_section)
            window.settings_dialog.select(index)
        elif args.snapshot_view == "modes":
            window.open_modes(args.mode_category)
        elif args.snapshot_view == "share":
            QTimer.singleShot(300, window.open_share_card)
        elif args.snapshot_view == "mini":
            QTimer.singleShot(300, window.open_mini_player)
        def snapshot():
            target = window.mini_player if args.snapshot_view == "mini" and window.mini_player is not None else window
            target.grab().save(args.snapshot)
            window.quit()
        QTimer.singleShot(2300 if args.snapshot_view == "immersive" else 1600, snapshot)
    if args.report:
        def report():
            result = {"connected": c.track.connected, "playing": c.track.playing,
                      "title": c.track.title, "duration": c.track.duration,
                      "position": c.position, "artwork_bytes": len(c.track.artwork),
                      "lyrics_lines": len(c.lyrics.lines), "lyrics_status": c.lyrics.message,
                      "media_error": c.error, "audio_error": c.audio.error}
            Path(args.report).write_text(json.dumps(result, indent=2), encoding="utf-8")
            if args.snapshot:
                window.grab().save(args.snapshot)
            window.quit()
        QTimer.singleShot(12000, report)
    result = app.exec()
    lock.unlock()
    return result
