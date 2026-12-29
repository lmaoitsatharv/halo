"""Four spacious listening scenes sharing a single lyric surface and transport."""
import math
from pathlib import Path

import time

from PySide6.QtCore import Qt, Signal, QEvent, QTimer, QRect, QRectF, QPoint, QPointF, QPropertyAnimation
from PySide6.QtGui import (QColor, QFont, QFontMetrics, QPainter, QPen, QPixmap,
                          QRadialGradient, QLinearGradient, QShortcut,
                          QKeySequence)
from PySide6.QtWidgets import (QWidget, QLabel, QPushButton, QFrame, QSlider,
                              QComboBox, QHBoxLayout, QGraphicsOpacityEffect,
                              QGraphicsDropShadowEffect)

from .widgets import Artwork, LyricCanvas, tint
from .code_lyrics import paint_editor_ground
from .film import duet, rich
from .filmed import fills, page_cover
from .glow import HALO_MODES, paint_edge_glow
from .taskbar import allow_taskbar_reveal
from .backgrounds import BackgroundRenderer, VIDEO_EXTENSIONS
from .lyric_rendering import LYRIC_STYLES, canonical_lyric_style
from .mode_catalog import Mode, available_specs, mode_group
from .glass import GlassPanel, GlassSlider, SeekSlider
from .gallery import HandsetButton, mix, song_light
from .scene_extras import COMPACT_CREDITS, EXTRA_SCENES, SCENE_CAPTIONS, extra_scene_layout, paint_extra_scene
from .poster_wall import heard
from .scene_rooms import OWN_BACKDROP, OWN_WORDS, ROOM_SCENES, paint_backdrop
from .room_menu import RoomMenu, MenuButton, MenuEntry, grouped, separator
from .room_light import mix as blend, swell, vivid


IMMERSIVE_SCENES = (
    Mode("studio", "Listening room", "Album art and words, in a quiet room of colour.", "Listening room"),
    Mode("lyrics", "Lyrics only", "Just the words. Move your mouse to reveal the controls.", "Lyrics only"),
    Mode("cinema", "Cinema", "The lyrics fill the whole screen, and everything else fades away.", "Listening room"),
) + ROOM_SCENES + EXTRA_SCENES
# What can lie behind the words. "ambient" is whatever the room paints by itself, which is seldom plain light.
BACKGROUND_NAMES = {"ambient": "Room's own", "artwork": "Album artwork", "image": "Your image", "video": "Your video"}


def background_hidden_by(scene, style, words=True):
    """What leaves no trace of your background there: the "room", a whole scene of its own; the "lyrics", a page
    over all of it (words: the song has some); or None where it shows."""
    if scene in OWN_BACKDROP:
        return "room"
    layout = extra_scene_layout(scene, 1000, 625) or {}
    page = words and fills(canonical_lyric_style(style), scene, layout.get("words_only", False))
    return "lyrics" if page and page_cover(canonical_lyric_style(style), scene) >= 1 else None


SCENE_STYLE = """
QWidget#immersiveRoom { color: #f5f3fa; font-family: 'Segoe UI Variable', 'Segoe UI'; }
QLabel { background: transparent; }
QLabel#roomBrand { color: #f3effb; font-size: 15px; font-weight: 600; letter-spacing: 5px; }
QLabel#roomCaption { color: #aaa4b8; font-size: 10px; letter-spacing: 2px; }
QLabel#roomSong { color: #f5f3fa; font-weight: 600; }
QLabel#roomArtist { color: #c9c2d4; font-size: 15px; }
QLabel#roomAlbum { color: #9892a5; font-size: 11px; }
QLabel#roomStatus { color: #9892a5; font-size: 10px; }
QPushButton#roomExit { background: rgba(20, 30, 27, 175); color: #ded7eb; border: 1px solid rgba(240, 232, 255, 36); border-radius: 14px; padding: 7px 13px; font-size: 11px; }
QPushButton#roomExit:hover { background: rgba(183, 228, 173, 30); border-color: rgba(229, 214, 255, 90); }
QPushButton:focus { border: 1px solid #b7e4ad; }
QPushButton:disabled { color: #716b7d; }
QComboBox#roomSelect { color: #d3cbdf; background: rgba(20, 30, 27, 200); border: 1px solid rgba(240, 232, 255, 34); border-radius: 12px; padding: 7px 12px; font-size: 11px; }
QComboBox#roomSelect:hover { background: rgba(43, 59, 54, 210); border-color: rgba(229, 214, 255, 72); }
QComboBox#roomSelect::drop-down { border: none; width: 24px; }
QComboBox QAbstractItemView { background: #1c2a26; color: #f0eaf8; border: 1px solid #3a4c46; selection-background-color: #2f4a42; padding: 4px; }
QSlider::groove:horizontal { height: 3px; background: rgba(242, 244, 239, 46); border-radius: 1px; }
QSlider::sub-page:horizontal { background: #b7e4ad; border-radius: 1px; }
QSlider::handle:horizontal { width: 9px; margin: -4px 0; border-radius: 4px; background: #d3f1cb; }
"""


# Cinema's keys and bar are slimmer than the handset of the other rooms.
SLIM_BAR, SLIM_PLAY, SLIM_KEY = 66, 46, 36
# How dark the top and the foot are while the controls show (at the edge, on the way, further in), and how far in.
SHADE = ((0, .62), (.45, .34), (1, 0.)), 150., 210.
CINEMA_SHADE = ((0, .72), (.4, .6), (.7, .24), (1, 0.)), 118., 210.


def _label(parent, text, name):
    widget = QLabel(text, parent)
    widget.setObjectName(name)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    return widget


class Immersive(QWidget):
    exited = Signal()
    backgroundRequested = Signal()
    modesRequested = Signal()
    miniRequested = Signal()
    IDLE_INTERVAL = 1500

    def __init__(self, controller, parent=None, embedded=False):
        super().__init__(parent)
        self.controller = controller
        self.embedded = embedded
        self.setObjectName("immersiveRoom")
        self.setWindowTitle("Halo · immersive listening")
        if embedded:
            self.setWindowFlags(Qt.WindowType.Widget)
            self.setMinimumSize(0, 0)
        else:
            self.setWindowFlag(Qt.WindowType.FramelessWindowHint)
            self.setMinimumSize(800, 580)
        self.setStyleSheet(SCENE_STYLE)
        self.scene = "studio"
        self.scene_key = None
        self._page, self._page_at = 0., 0.
        self.backdrop = QPixmap()
        self.media_background = BackgroundRenderer(self)
        self.media_background.changed.connect(self.update)
        self.header = QWidget(self)
        header = QHBoxLayout(self.header)
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(12)
        # Every room control lives behind one menu key at the top left; the room itself stays clear.
        self.menu_button = MenuButton(self.header, controller)
        self.menu_button.clicked.connect(self.open_menu)
        header.addWidget(self.menu_button)
        header.addSpacing(4)
        self.menu = None
        self._menu_closed_at = 0.
        self.brand = _label(self.header, "H A L O", "roomBrand")
        header.addWidget(self.brand)
        header.addSpacing(14)
        self.scene_caption = _label(self.header, "THE LISTENING ROOM", "roomCaption")
        header.addWidget(self.scene_caption)
        header.addStretch(1)
        # The room and lyric-style lists stay as models for the menu and the rest of the app.
        self.scene_select = QComboBox(self)
        self.scene_select.setObjectName("roomSelect")
        self.scene_select.setAccessibleName("Immersive scene")
        for scene, name, description in available_specs(controller, "immersive_mode", IMMERSIVE_SCENES):
            self.scene_select.addItem(name, scene)
            self.scene_select.setItemData(self.scene_select.count() - 1, description, Qt.ItemDataRole.ToolTipRole)
        self.scene_select.setFixedWidth(144)
        self.scene_select.currentIndexChanged.connect(self._select_scene)
        self.scene_select.hide()
        self.style_select = QComboBox(self)
        self.style_select.setObjectName("roomSelect")
        self.style_select.setAccessibleName("Lyric animation style")
        self.style_select.setFixedWidth(146)
        self._populate_styles()
        self.style_select.currentIndexChanged.connect(self._select_style)
        self.style_select.hide()
        self.background_status = ""

        self.left_column = QWidget(self)
        self.cover = Artwork(controller, 280)
        self.cover.setParent(self)
        self.credit_effects = []
        self._shade_cover()
        self.title = _label(self, "", "roomSong")
        self.song = self.title
        self.title.setWordWrap(True)
        self.artist = _label(self, "", "roomArtist")
        self.album = _label(self, "", "roomAlbum")
        self.artist.setWordWrap(True)
        self.album.setWordWrap(True)
        # Kept for layout code and older tests, but never shown: the cover and the words need no captions.
        self.now_label = _label(self, "NOW LISTENING", "roomCaption")
        self.words_label = _label(self, "IN THE WORDS", "roomCaption")
        self.now_label.hide()
        self.words_label.hide()
        self.canvas = LyricCanvas(controller, "immersive")
        self.canvas.setParent(self)
        self.canvas.setMinimumHeight(100)
        # The timing note ("LINE SYNCED", "LEARNING WORD TIMING") is kept up to date but never
        # shown in the rooms: Immersive carries no small print.
        self.lyrics_status = _label(self, "", "roomStatus")
        self.lyrics_status.hide()

        # The same audio-guide handset as the main window: raised keys, the song-lit timeline,
        # and on the right the mini player and the way back out (where the main window has the way in).
        self.player = GlassPanel(self, radius=26, variant="player")
        self.player.setObjectName("roomPlayer")
        self.player_layout = player_layout = QHBoxLayout(self.player)
        self._slim = self._paged = False
        player_layout.setContentsMargins(16, 8, 16, 14)
        player_layout.setSpacing(10)
        self.previous = HandsetButton("previous", lambda: self._transport("previous"), controller, "Ctrl+Left")
        self.play = HandsetButton("play", lambda: self._transport("toggle"), controller, "Space")
        self.next = HandsetButton("next", lambda: self._transport("next"), controller, "Ctrl+Right")
        for control in (self.previous, self.play, self.next):
            player_layout.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        player_layout.addSpacing(8)
        self.elapsed = QLabel("0:00", self.player)
        self.total = QLabel("0:00", self.player)
        for label in (self.elapsed, self.total):
            label.setStyleSheet("font-size: 12px; color: #aab7b1; background: transparent;")
            label.setMinimumWidth(38)
        self.elapsed.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        player_layout.addWidget(self.elapsed)
        self.progress = SeekSlider(self.player)
        self.progress.setRange(0, 1000)
        self.progress.setAccessibleName("Track position")
        self.progress.setToolTip("Track position  ·  drag, or use the arrow keys")
        self.progress.sliderReleased.connect(self._seek)
        player_layout.addWidget(self.progress, 1)
        player_layout.addWidget(self.total)
        player_layout.addSpacing(6)
        self.mini_button = HandsetButton("mini", self._open_mini, controller, "Ctrl+Shift+M")
        self.leave_button = HandsetButton("exit-fullscreen", self.leave, controller, "Esc or F11")
        for control in (self.mini_button, self.leave_button):
            player_layout.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        self.chrome_effects = []
        self.chrome_animations = []
        for widget in (self.header, self.player):
            effect = QGraphicsOpacityEffect(widget)
            effect.setOpacity(1.0)
            widget.setGraphicsEffect(effect)
            animation = QPropertyAnimation(effect, b"opacity", self)
            animation.setDuration(320)
            self.chrome_effects.append(effect)
            self.chrome_animations.append(animation)
        self.chrome_effects[1].opacityChanged.connect(self._credits_follow)
        self.chrome_visible = True
        self._last_mouse_position = None
        self._pointer_pressed = False
        self._pressed_keys = set()
        self._keyboard_navigation = False
        self._idle_deferred = False
        self._cursor_hidden = False
        self._saved_cursors = []
        self.idle = QTimer(self)
        self.idle.setSingleShot(True)
        self.idle.setInterval(self.IDLE_INTERVAL)
        self.idle.timeout.connect(self._hide_chrome)
        self.escape = QShortcut(QKeySequence("Esc"), self)
        self.escape.activated.connect(self.leave)
        self.space = QShortcut(QKeySequence("Space"), self)
        self.space.activated.connect(lambda: self._transport("toggle") if controller.track.connected else None)
        popup_widgets = []
        for combo in (self.scene_select, self.style_select):
            view = combo.view()
            popup_widgets.extend((view, view.viewport(), view.window()))
        self._popup_widgets = popup_widgets
        for widget in [self, *self.findChildren(QWidget), *popup_widgets]:
            widget.setMouseTracking(True)
            widget.installEventFilter(self)
        if embedded and parent is not None:
            # Activation and minimization belong to the containing app window.
            # A child page does not receive the window-state events itself.
            self.window().installEventFilter(self)
        controller.trackChanged.connect(self.changed)
        controller.lyricsChanged.connect(self.changed)
        controller.settingChanged.connect(self.changed)
        if hasattr(controller, "modeLibraryChanged"):
            controller.modeLibraryChanged.connect(self._refresh_mode_options)
        if hasattr(controller, "backgroundChanged"):
            controller.backgroundChanged.connect(self._sync_background)
        if not embedded:
            self.resize(1280, 800)
        self.changed()

    def _populate_styles(self):
        for entry in available_specs(self.controller, "lyric_style", LYRIC_STYLES):
            self.style_select.addItem(entry[1], entry[0])
            if len(entry) > 2:
                self.style_select.setItemData(self.style_select.count() - 1, entry[2], Qt.ItemDataRole.ToolTipRole)

    def _refresh_mode_options(self):
        for combo in (self.scene_select, self.style_select):
            combo.blockSignals(True)
            combo.clear()
        for key, name, description in available_specs(self.controller, "immersive_mode", IMMERSIVE_SCENES):
            self.scene_select.addItem(name, key)
            self.scene_select.setItemData(self.scene_select.count() - 1, description, Qt.ItemDataRole.ToolTipRole)
        self._populate_styles()
        for combo in (self.scene_select, self.style_select):
            combo.blockSignals(False)
        self.changed()

    def _open_mini(self):
        self._wake_chrome()
        self.miniRequested.emit()

    def _transport(self, action):
        self._wake_chrome()
        self.controller.transport(action)

    def _seek(self):
        self._wake_chrome()
        self.controller.seek(self.progress.value() / 1000 * self.controller.track.duration)

    def _select_scene(self):
        self.controller.set("immersive_mode", self.scene_select.currentData())

    def _select_style(self):
        self.controller.set("lyric_style", self.style_select.currentData())

    def _open_background(self):
        self._wake_chrome()
        self.backgroundRequested.emit()

    # --- the room menu ----------------------------------------------------------------

    def background_shows(self):
        """Whether a background of yours can be seen in this room, with these lyrics."""
        c = self.controller
        return background_hidden_by(self.scene, getattr(c, "lyric_style", "ship"), bool(c.lyrics.lines)) is None

    def _own_file(self):
        """"image" or "video" for the file you chose, while it is still there."""
        path = getattr(self.controller, "background_path", "")
        if not path or not Path(path).is_file():
            return None
        return "video" if Path(path).suffix.lower() in VIDEO_EXTENSIONS else "image"

    def background_choice(self):
        source = getattr(self.controller, "background_source", "ambient")
        # Without its file, an image or a video leaves the room as it is.
        return source if source == "artwork" or source == self._own_file() else "ambient"

    def _background_choices(self):
        own = self._own_file()
        return [MenuEntry("radio", BACKGROUND_NAMES[key],
                          run=lambda key=key: self.controller.set("background_source", key),
                          checked=lambda key=key: self.background_choice() == key)
                for key in ("ambient", "artwork", own) if key] + [
            separator(),
            MenuEntry("action", "Background settings…", run=self._open_background)]

    def _choices(self, combo, setting):
        def current():
            value = getattr(self.controller, setting, None)
            return canonical_lyric_style(value or "ship") if setting == "lyric_style" else value

        def build():
            choices = []
            for index in range(combo.count()):
                key = combo.itemData(index)
                row = MenuEntry("radio", combo.itemText(index),
                                run=lambda key=key: self.controller.set(setting, key),
                                checked=lambda key=key: current() == key,
                                tip=str(combo.itemData(index, Qt.ItemDataRole.ToolTipRole) or ""))
                choices.append((mode_group(setting, key), row))
            return grouped(choices)
        return build

    def lighting_on(self):
        return bool(getattr(self.controller, "glow", False))

    def toggle_lighting(self):
        self.controller.set("glow", not self.lighting_on())

    def _lighting_name(self):
        if not self.lighting_on():
            return "Off"
        key = getattr(self.controller, "halo_mode", None)
        return next((spec[1] for spec in HALO_MODES if spec[0] == key), "")

    def _lighting_choices(self):
        """The light around the screen: a switch for it, then every light mode you have."""
        entries = [MenuEntry("toggle", "Screen-edge light", run=self.toggle_lighting, checked=self.lighting_on,
                             tip="The light around the edges of your screen"),
                   separator()]
        choices = []
        for spec in available_specs(self.controller, "halo_mode", HALO_MODES):
            key = spec[0]
            choices.append((mode_group("halo_mode", key),
                            MenuEntry("radio", spec[1],
                                      run=lambda key=key: self.controller.set("halo_mode", key),
                                      checked=lambda key=key: getattr(self.controller, "halo_mode", None) == key,
                                      tip=spec[2] if len(spec) > 2 else "")))
        return entries + grouped(choices)

    def menu_entries(self):
        # Background is there only where one can be seen: a control that changes nothing has no place in the menu.
        background = [MenuEntry("submenu", "Background", "image", submenu=self._background_choices,
                                detail=lambda: BACKGROUND_NAMES[self.background_choice()])]
        return [
            MenuEntry("submenu", "Room", "listening", submenu=self._choices(self.scene_select, "immersive_mode"),
                      detail=lambda: self.scene_select.currentText()),
            # A room that writes the words in its own way has no use for a lyric style.
            *(() if self.scene in OWN_WORDS else (
                MenuEntry("submenu", "Lyric style", "lyrics", submenu=self._choices(self.style_select, "lyric_style"),
                          detail=lambda: self.style_select.currentText()),)),
            # The same goes for the light round the edge, which Cinema leaves out.
            *(() if self.scene == "cinema" else (
                MenuEntry("submenu", "Lighting", "halo", submenu=self._lighting_choices, detail=self._lighting_name),)),
            separator(),
            *(background if self.background_shows() else ()),
            MenuEntry("action", "Browse modes", "modes", run=self.modesRequested.emit),
            separator(),
            MenuEntry("action", "Return to Halo", "back", run=self.leave, shortcut="Esc"),
        ]

    def open_menu(self):
        if self.menu_open():
            self.menu.close()
            return
        if time.monotonic() - self._menu_closed_at < .25:
            # The click that closed the menu should not open it again.
            return
        self._wake_chrome()
        self.menu = RoomMenu(self.menu_entries, self, title="Room menu")
        self.menu.closed.connect(self._menu_closed)
        self.menu_button.open = True
        self.menu_button.update()
        self.menu.open_at(self.menu_button.mapToGlobal(QPoint(0, self.menu_button.height() + 8)))

    def _menu_closed(self):
        self._menu_closed_at = time.monotonic()
        self.menu_button.open = False
        self.menu_button.update()
        menu, self.menu = self.menu, None
        if menu is not None:
            menu.deleteLater()
        if self.isVisible():
            self._wake_chrome()

    def menu_open(self):
        return self.menu is not None and self.menu.isVisible()

    def _sync_background(self):
        host = self.window()
        # A video background rests while the room or a page of lyrics hides it.
        self.media_background.sync(self.controller, active=(
            self.isVisible() and host.isActiveWindow() and not host.isMinimized()
            and self.background_shows()))
        self.background_status = self.media_background.status or ""
        self.update()

    def changed(self, *_):
        c = self.controller
        heard(c.track)          # Poster wall shows the songs before this one where it is torn
        scene = getattr(c, "immersive_mode", "studio")
        scene = scene if scene in {item[0] for item in IMMERSIVE_SCENES} else "studio"
        scene_changed = self.scene != scene
        self.scene = scene
        self.canvas.scene_mode = scene
        self.canvas.setProperty("immersiveScene", scene)
        if hasattr(self.canvas, "set_alignment"):
            self.canvas.set_alignment("center" if scene in ("lyrics", "cinema") else "left")
        for combo, value in ((self.scene_select, scene),
                             (self.style_select, canonical_lyric_style(getattr(c, "lyric_style", "ship")))):
            combo.blockSignals(True)
            index = combo.findData(value)
            if index >= 0:
                combo.setCurrentIndex(index)
            combo.blockSignals(False)
        self.scene_caption.setText({"studio": "THE LISTENING ROOM", "lyrics": "JUST THE WORDS", "cinema": "WIDE OPEN SOUND", **SCENE_CAPTIONS}[scene])
        self.title.setText(c.track.title)
        self.artist.setText(c.track.artist)
        self.album.setText(c.track.album or "Sound in colour")
        for label in (self.title, self.artist, self.album):
            label.setToolTip(label.text())
        timed = [bool(line.words) for line in c.lyrics.lines if line.text.strip()]
        timing_label = (getattr(c, "timing_label", str)().upper() or
                        ("WORD SYNCED" if timed and all(timed) else "WORD + LINE SYNCED" if any(timed)
                         else "LINE SYNCED" if c.lyrics.lines else ""))
        self.lyrics_status.setText("ORIGINAL DEMO · LINE SYNCED" if getattr(c, "demo", False) else timing_label)
        self.play.setText("Ⅱ" if c.track.playing else "▶")
        for control in (self.play, self.previous, self.next, self.progress):
            control.setEnabled(c.track.connected)
        self.cover.track_changed()
        self._sync_background()
        if scene_changed:
            self.scene_key = None
            self._wake_chrome()
        if getattr(c, "reduced_motion", False):
            self._fade_chrome(self.chrome_visible)
        self._arrange()
        self.canvas.update()
        self.update()

    refresh = changed

    # --- Cinema: the picture takes the screen, and everything else comes and goes together ---

    def _shade_cover(self):
        shadow = QGraphicsDropShadowEffect(self.cover)
        shadow.setBlurRadius(52)
        shadow.setOffset(0, 14)
        shadow.setColor(QColor(0, 0, 0, 165))
        self.cover.setGraphicsEffect(shadow)

    def _dress(self, cinema):
        """A slim bar of clear glass, and credits that fade with it, in Cinema; the usual handset elsewhere."""
        if cinema == self._slim:
            return
        self._slim = cinema
        credits = (self.cover, self.title, self.artist, self.album)
        if cinema:
            for widget in credits:
                effect = QGraphicsOpacityEffect(widget)
                effect.setOpacity(self.chrome_effects[1].opacity())
                widget.setGraphicsEffect(effect)
                self.credit_effects.append(effect)
        else:
            self.credit_effects = []
            for widget in credits:
                widget.setGraphicsEffect(None)
            self._shade_cover()
        for key in (self.previous, self.play, self.next, self.mini_button, self.leave_button):
            size = (SLIM_PLAY if cinema else 54) if key is self.play else (SLIM_KEY if cinema else 42)
            key.setFixedSize(size, size + 4)
            key.light = None
        self.player_layout.setContentsMargins(*((16, 4, 16, 10) if cinema else (16, 8, 16, 14)))
        self.player.tone = self.menu_button.tone = None
        for label in (self.elapsed, self.total):
            label.setStyleSheet(f"font-size: 12px; color: {'#e9e9ee' if cinema else '#aab7b1'}; background: transparent;")
        self._tint_bar()

    def _tint_bar(self):
        """The bar, its keys and the menu key take the song's colour in Cinema, and glide with it."""
        if not self._slim:
            return
        light = duet(self.controller)[0]
        ground = rich(light, .012)
        if ground == self.player.tone and light == self.play.light:
            return
        self.player.tone = self.menu_button.tone = ground
        for key in (self.previous, self.play, self.next, self.mini_button, self.leave_button):
            key.light = light
        self.player.update()
        self.menu_button.update()

    def _credits_follow(self, opacity):
        for effect in self.credit_effects:
            effect.setOpacity(opacity)

    def fit_title(self):
        height = max(1, self.title.height())
        width = max(1, self.title.width())
        text = self.controller.track.title
        if self.scene in COMPACT_CREDITS:
            pixels = 16 if self.scene == "cinema" else 14
            face = QFont("Segoe UI")
            face.setPixelSize(pixels)
            face.setWeight(QFont.Weight.DemiBold)
            self.title.setStyleSheet(f"font-size: {pixels}px;")
            self.title.setText(QFontMetrics(face).elidedText(text, Qt.TextElideMode.ElideRight, width))
            return
        maximum = 34 if self.scene == "studio" else 22
        for size in range(maximum, 15, -1):
            candidate = QFont("Segoe UI")
            candidate.setPixelSize(size)
            candidate.setWeight(QFont.Weight.DemiBold)
            rect = QFontMetrics(candidate).boundingRect(QRect(0, 0, width, 1000), int(Qt.TextFlag.TextWordWrap), text)
            if rect.height() <= height:
                break
        metrics = QFontMetrics(candidate)
        # Bound unusually long credits while keeping the complete title in its tooltip.
        if rect.height() > height:
            low, high = 0, len(text)
            while low < high:
                middle = (low + high + 1) // 2
                bounds = metrics.boundingRect(QRect(0, 0, width, 1000), int(Qt.TextFlag.TextWordWrap), text[:middle].rstrip() + "…")
                if bounds.height() <= height:
                    low = middle
                else:
                    high = middle - 1
            text = text[:low].rstrip() + "…"
        self.title.setText(text)
        self.title.setStyleSheet(f"font-size: {size}px;")

    def _arrange(self):
        if not hasattr(self, "canvas"):
            return
        w, h = self.width(), self.height()
        margin = max(28, min(64, w // 25))
        compact = h < 720
        self._dress(self.scene == "cinema")
        self.header.setGeometry(margin, 19 if compact else 27, w - 2 * margin, 44)
        # The room's name is in the menu; no small caption beside the wordmark.
        self.scene_caption.setVisible(False)
        footer_width = min(940, w - 2 * margin)
        # 84px tall like the main window's handset; it keeps the old bar's distance from the bottom edge.
        self.player.setGeometry((w - footer_width) // 2, h - 124 if compact else h - 140, footer_width, 84)
        top, bottom = (88 if compact else 108), self.player.y() - (22 if compact else 32)
        body_height = max(200, bottom - top)
        extra_layout = extra_scene_layout(self.scene, w, h)
        # Lyrics only, and rooms that show only the words (Flow lyrics), hide the cover and credits.
        lyrics_only = self.scene == "lyrics" or bool(extra_layout and extra_layout.get("words_only"))
        painted_credits = bool(extra_layout and extra_layout.get("paints_credits"))       # Vinyl's are on its note
        self.cover.setVisible(not lyrics_only)
        for widget in (self.title, self.artist, self.album):
            widget.setVisible(not lyrics_only and not painted_credits)
        self.left_column.setVisible(False)
        compact_credits = self.scene in COMPACT_CREDITS
        self.title.setWordWrap(not compact_credits)
        self.artist.setStyleSheet("font-size: 11px; color: #9da9a5;" if compact_credits else "")
        self.album.setStyleSheet("font-size: 10px;" if compact_credits else "")
        shadow = self.cover.graphicsEffect()
        if isinstance(shadow, QGraphicsDropShadowEffect):
            shadow.setBlurRadius(18 if compact_credits else 52)
            shadow.setOffset(0, 3 if compact_credits else 14)
        if extra_layout is not None:
            if not lyrics_only:
                self.cover.setFixedSize(extra_layout["cover"].size())
                self.cover.move(extra_layout["cover"].topLeft())
                for key, widget in (("song", self.title), ("artist", self.artist), ("album", self.album)):
                    widget.setGeometry(extra_layout[key])
            if "player" in extra_layout:
                # The song and the bar share the row at the foot of the room.
                self.player.setGeometry(extra_layout["player"])
                # Light enough to read over a white cover's sky too.
                self.artist.setStyleSheet("font-size: 11px; color: #c6ccca;")
                self.album.setStyleSheet("font-size: 10px; color: #b9b9c4;")
            self.canvas.setGeometry(extra_layout["canvas"])
            self.lyrics_status.setGeometry(extra_layout["status"])
            self.canvas.set_alignment(extra_layout["alignment"])
            # A room that paints the artwork itself (on Vinyl's sleeve) hides the flat cover.
            self.cover.setVisible(not lyrics_only and not extra_layout.get("paints_cover", False))
            self.now_label.hide()
            self.words_label.hide()
        elif self.scene == "lyrics":
            width = min(1160, w - 2 * margin - 36)
            canvas_height = max(200, self.player.y() - 112)
            self.canvas.setGeometry((w - width) // 2, (h - canvas_height) // 2, width, canvas_height)
        elif self.scene == "studio":
            column_width = max(230, min(382, int(w * .29)))
            art_size = max(108, min(column_width - 12, int(body_height * .59), body_height - (186 if compact else 210), 320))
            x = margin + max(0, (column_width - art_size) // 2)
            content_top = top + max(0, (body_height - art_size - (186 if compact else 210)) // 2)
            self.now_label.setGeometry(x, content_top, column_width, 20)
            self.cover.setFixedSize(art_size, art_size)
            self.cover.move(x, content_top + 32)
            metadata_top = self.cover.y() + art_size + 22
            self.title.setGeometry(x, metadata_top, column_width, 62 if compact else 84)
            self.artist.setGeometry(x, self.title.geometry().bottom() + 5, column_width, 24 if compact else 28)
            self.album.setGeometry(x, self.artist.geometry().bottom() + 3, column_width, 24 if compact else 30)
            lyric_x = margin + column_width + max(30, w // 24)
            lyric_width = w - lyric_x - margin
            self.words_label.setGeometry(lyric_x + 24, top + 14, lyric_width - 48, 20)
            self.canvas.setGeometry(lyric_x, top + 40, lyric_width, body_height - 72)
            self.lyrics_status.setGeometry(lyric_x + 24, bottom - 22, lyric_width - 48, 20)
        elif self.scene == "cinema":
            # The words have the whole window. The credits and the bar share one row at its foot, clear of them.
            size = 48 if compact else 52
            corner_margin = 28 if compact else 36
            rail_width = min(300 if compact else 340, w - 2 * corner_margin)
            beside = corner_margin + max(200, min(rail_width, w // 5)) + 24
            row_width = min(940, w - 2 * beside)
            row_x = (w - row_width) // 2
            if row_width < 520:
                # Too narrow to stand in the middle: the bar takes what the credits leave.
                row_x, row_width = beside, w - beside - corner_margin
            one_row = row_width >= 460
            if one_row:
                rail_width = min(rail_width, row_x - corner_margin - 24)
            x = corner_margin
            y = h - corner_margin - size
            self.cover.setFixedSize(size, size)
            self.cover.move(x, y)
            text_x, text_width = x + size + 12, rail_width - size - 12
            foot = y + size
            self.title.setGeometry(text_x, foot - 51, text_width, 21)
            self.artist.setGeometry(text_x, foot - 31, text_width, 16)
            self.album.setGeometry(text_x, foot - 15, text_width, 15)
            self.artist.setStyleSheet("font-size: 13px; color: #dedee6;")
            self.album.setStyleSheet("font-size: 12px; color: #b9b9c4;")
            if one_row:
                # Its glass, a little above the middle of the panel, is level with the cover.
                self.player.setGeometry(row_x, y + size // 2 - SLIM_BAR // 2 + 3, row_width, SLIM_BAR)
            else:
                self.player.setGeometry(self.player.x(), y - SLIM_BAR - 12, footer_width, SLIM_BAR)
            self.now_label.hide()
            self.words_label.hide()
            self.lyrics_status.hide()
        # Code and the filmed styles are pages of their own: with nothing else in the room they take the whole window,
        # under the controls.
        # In Cinema every style does, over the room's own light where it brings no picture.
        style = canonical_lyric_style(getattr(self.controller, "lyric_style", "ship"))
        cinema = self.scene == "cinema"
        self._paged = fills(style, self.scene, lyrics_only)
        self.canvas.set_full_bleed(cinema or self._paged)
        self.canvas.in_room = self.canvas.full_bleed and (cinema or self.canvas.filmed())
        if self.canvas.full_bleed:
            self.canvas.setGeometry(self.rect())
            for widget in ((self.cover, self.title, self.artist, self.album) if cinema else ()) + (self.header, self.player):
                widget.raise_()
        self.now_label.setAlignment(Qt.AlignmentFlag.AlignLeft)
        left = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        if extra_layout and "player" in extra_layout:
            left |= Qt.AlignmentFlag.AlignAbsolute      # Arabic and Hebrew names stay beside the cover too
        for label in (self.title, self.artist, self.album):
            label.setAlignment(left)
        self.fit_title()
        for widget, text in ((self.artist, self.controller.track.artist), (self.album, self.controller.track.album or "Sound in colour")):
            widget.setText(QFontMetrics(widget.font()).elidedText(text, Qt.TextElideMode.ElideRight, widget.width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.scene_key = None
        self._arrange()

    def event(self, event):
        if event.type() == QEvent.Type.WinIdChange and not getattr(self, "embedded", False):
            allow_taskbar_reveal(self.effectiveWinId())
        return super().event(event)

    def showEvent(self, event):
        super().showEvent(event)
        self.changed()
        self._wake_chrome()

    def hideEvent(self, event):
        if self.menu_open():
            self.menu.close()
        self.media_background.set_active(False)
        self._set_cursor_hidden(False)
        self.idle.stop()
        self._pointer_pressed = False
        self._pressed_keys.clear()
        self._keyboard_navigation = False
        self._last_mouse_position = None
        super().hideEvent(event)

    def leave(self):
        self.hide()
        self.exited.emit()

    def closeEvent(self, event):
        event.ignore()
        self.leave()

    def eventFilter(self, obj, event):
        kind = event.type()
        host_event = self.embedded and obj is self.window()
        if host_event and kind not in (QEvent.Type.WindowActivate,
                                       QEvent.Type.WindowDeactivate,
                                       QEvent.Type.WindowStateChange):
            return super().eventFilter(obj, event)
        if kind == QEvent.Type.MouseMove:
            position = event.globalPosition()
            point = (position.x(), position.y())
            if point != self._last_mouse_position:
                self._last_mouse_position = point
                self._keyboard_navigation = False
                self._wake_chrome()
        elif kind == QEvent.Type.MouseButtonPress:
            self._pointer_pressed = True
            self._keyboard_navigation = False
            self._wake_chrome()
        elif kind == QEvent.Type.MouseButtonRelease:
            self._pointer_pressed = False
            self._wake_chrome()
        elif kind == QEvent.Type.Wheel:
            self._keyboard_navigation = False
            self._wake_chrome()
        elif kind == QEvent.Type.KeyPress:
            if not event.isAutoRepeat():
                self._pressed_keys.add(event.key())
            if self._is_chrome_widget(obj) or event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
                self._wake_chrome()
        elif kind == QEvent.Type.KeyRelease and not event.isAutoRepeat():
            self._pressed_keys.discard(event.key())
            self._wake_chrome()
        elif kind == QEvent.Type.FocusIn:
            if self._is_chrome_widget(obj) and event.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason, Qt.FocusReason.ShortcutFocusReason):
                self._keyboard_navigation = True
                self._wake_chrome()
        elif kind == QEvent.Type.FocusOut:
            QTimer.singleShot(0, self._focus_changed)
        elif (obj is self or host_event) and kind == QEvent.Type.WindowDeactivate:
            self.media_background.set_active(False)
            self._pointer_pressed = False
            self._pressed_keys.clear()
            self._keyboard_navigation = False
            self._wake_chrome()
        elif (obj is self or host_event) and kind == QEvent.Type.WindowActivate:
            self._sync_background()
            if self.isVisible():
                self._wake_chrome()
        elif host_event and kind == QEvent.Type.WindowStateChange:
            if obj.isMinimized():
                self.media_background.set_active(False)
                self._set_cursor_hidden(False)
                self.idle.stop()
            elif self.isVisible():
                self._sync_background()
                self._wake_chrome()
        elif obj in self._popup_widgets and kind in (QEvent.Type.Show, QEvent.Type.Hide):
            # Closing a menu starts a fresh quiet interval rather than using
            # the already-expired timeout from while the menu was open.
            self._wake_chrome()
        return super().eventFilter(obj, event)

    def _is_chrome_widget(self, widget):
        if not isinstance(widget, QWidget):
            return False
        return any(parent is widget or parent.isAncestorOf(widget) for parent in (self.header, self.player, self.scene_select.view(), self.style_select.view()))

    def _focus_changed(self):
        if self._keyboard_navigation and not self._is_chrome_widget(self.focusWidget()):
            self._keyboard_navigation = False
            self._wake_chrome()

    def _interaction_active(self):
        return (self._pointer_pressed or bool(self._pressed_keys) or self.progress.isSliderDown()
                or self.scene_select.view().isVisible() or self.style_select.view().isVisible() or self.menu_open()
                or (self._keyboard_navigation and self._is_chrome_widget(self.focusWidget())))

    def _wake_chrome(self):
        self._set_cursor_hidden(False)
        self._fade_chrome(True)
        self._idle_deferred = False
        if self.isVisible() and not self.window().isMinimized():
            self.idle.start(self.IDLE_INTERVAL)

    def _hide_chrome(self):
        if self._interaction_active():
            self._idle_deferred = True
            self.idle.start(100)
            return
        if self._idle_deferred:
            self._idle_deferred = False
            self.idle.start(self.IDLE_INTERVAL)
            return
        self._fade_chrome(False)
        self._set_cursor_hidden(True)

    def _set_cursor_hidden(self, hidden):
        if hidden == self._cursor_hidden:
            return
        if hidden:
            if not self.isVisible() or not self.window().isActiveWindow() or self.window().isMinimized():
                return
            # Children such as the lyric canvas have their own hand cursor.
            # Save explicit/inherited cursors before blanking this window only.
            self._saved_cursors = [(widget, widget.testAttribute(Qt.WidgetAttribute.WA_SetCursor), widget.cursor())
                                   for widget in [self, *self.findChildren(QWidget)]]
            for widget, _, _ in self._saved_cursors:
                widget.setCursor(Qt.CursorShape.BlankCursor)
        else:
            for widget, explicit, cursor in self._saved_cursors:
                try:
                    if explicit:
                        widget.setCursor(cursor)
                    else:
                        widget.unsetCursor()
                except RuntimeError:
                    pass  # A popup child may have been destroyed while idle.
            self._saved_cursors.clear()
        self._cursor_hidden = hidden

    def _fade_chrome(self, visible):
        if self.chrome_visible == visible:
            if getattr(self.controller, "reduced_motion", False):
                for effect, animation in zip(self.chrome_effects, self.chrome_animations):
                    animation.stop()
                    effect.setOpacity(1.0 if visible else 0.0)
            return
        self.chrome_visible = visible
        for effect, animation in zip(self.chrome_effects, self.chrome_animations):
            animation.stop()
            animation.setDuration(0 if getattr(self.controller, "reduced_motion", False) else 320)
            animation.setStartValue(effect.opacity())
            animation.setEndValue(1.0 if visible else 0.0)
            animation.start()

    def tick(self):
        c = self.controller
        def stamp(seconds):
            value = max(0, int(seconds))
            return f"{value // 60}:{value % 60:02}"
        self.elapsed.setText(stamp(c.position))
        self.total.setText(stamp(c.track.duration))
        self._tint_bar()
        # What has played takes the song's light, as on the main window's timeline.
        self.progress.fill_colour = mix(self.play.light or song_light(c), QColor("#ffffff"), .22)
        if not self.progress.isSliderDown():
            self.progress.setValue(max(0, min(1000, int(1000 * c.position / c.track.duration))) if c.track.duration else 0)
        self.canvas.update()
        self.update()

    def _prepare_backdrop(self):
        c, w, h = self.controller, self.width(), self.height()
        # The rooms are lit by the song's own vivid colours, softened a little towards the lyric tints.
        if self.scene == "cinema":
            # As in the filmed styles, held down so far that words in the song's own colour stand out.
            first, second = (rich(colour, .04) for colour in duet(c))
        else:
            first, second = (blend(soft, strong, .65) for soft, strong in zip((c.primary, c.secondary), vivid(c)))
        key = (self.scene, w, h, first.rgba(), second.rgba())
        if key == self.scene_key:
            return
        self.scene_key = key
        self.backdrop = QPixmap(w, h)
        self.backdrop.fill(rich(first, .006) if self.scene == "cinema"
                           else QColor("#080e10" if self.scene != "lyrics" else "#080b10"))
        painter = QPainter(self.backdrop)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        atmospheres = {
            "studio": [(.18, .53, .6, first, 50), (.85, .22, .75, second, 34), (.8, 1.2, .65, first, 22)],
            "lyrics": [(.14, .85, .62, second, 22), (.85, .2, .72, first, 16)],
            "cinema": [(.5, -.1, .85, first, 235), (-.02, .85, .62, second, 200), (1.02, .85, .62, second, 200)],
        }
        for x, y, radius, color, alpha in atmospheres.get(self.scene, atmospheres["studio"]):
            gradient = QRadialGradient(w * x, h * y, w * radius)
            gradient.setColorAt(0, tint(color, alpha))
            gradient.setColorAt(.48, tint(color, alpha * .34))
            gradient.setColorAt(1, tint(color, 0))
            painter.fillRect(self.backdrop.rect(), gradient)
        # Restrained, deterministic grain gives the gradients a material surface.
        painter.setPen(QColor(220, 233, 226, 5 if self.scene == "lyrics" else 7))
        for y in range(0, h, 9):
            for x in range((y * 7) % 11, w, 11):
                if (x * 13 + y * 7) % 5 == 0:
                    painter.drawPoint(x, y)
        painter.end()

    def _page_level(self):
        """How far a page of lyrics covers the room; it comes and goes with the words, without a cut."""
        now = time.monotonic()
        elapsed, self._page_at = now - self._page_at, now
        shown = self._paged and bool(self.controller.lyrics.lines)
        if getattr(self.controller, "reduced_motion", False):
            self._page = float(shown)
        else:
            self._page = min(1., max(0., self._page + (elapsed if shown else -elapsed) / .35))
        return self._page

    def paintEvent(self, event):
        c, w, h = self.controller, self.width(), self.height()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        page = self._page_level() * page_cover(getattr(c, "lyric_style", ""), self.scene)
        cinema, filmed = self.scene == "cinema", self.canvas.filmed()
        if cinema and not self._paged:
            page = 0        # from a page to words over the room: straight there, not through Code's ground
        if page < 1:
            self._paint_room(p, w, h)
        if page > 0 and self.canvas.in_room and filmed:
            self._paint_film(p, page)
        elif page > 0:
            paint_editor_ground(p, self.rect(), c, page)
        if cinema and not filmed and c.lyrics.lines:
            p.save()
            self.canvas.paint_onto(p)
            p.restore()
        shown = max(effect.opacity() for effect in self.chrome_effects)
        if cinema:
            self._paint_shade(p, shown, *CINEMA_SHADE)
        elif self.canvas.in_room:
            self._paint_shade(p, shown * page, *SHADE)
        # A light round the edge would put a frame back on Cinema's picture.
        if not cinema and getattr(c, "glow", False) and c.track.connected and c.track.playing and getattr(c, "intensity", 0) > 0:
            paint_edge_glow(p, w, h, c)

    def _paint_film(self, p, page):
        """A filmed lyric style over the whole window."""
        w, h = self.width(), self.height()
        if page < 1 or not self.controller.lyrics.lines:
            p.save()
            p.setOpacity(page)
            if self.controller.lyrics.lines:
                dpr = self.devicePixelRatioF()
                picture = QPixmap(max(1, round(w * dpr)), max(1, round(h * dpr)))
                picture.setDevicePixelRatio(dpr)
                picture.fill(QColor("#08080c"))
                ink = QPainter(picture)
                self.canvas.paint_onto(ink)
                ink.end()
                p.drawPixmap(0, 0, picture)
            else:
                p.fillRect(self.rect(), QColor("#08080c"))
            p.restore()
        else:
            p.save()
            self.canvas.paint_onto(p)
            p.restore()

    def _paint_shade(self, p, shown, levels, top, foot):
        """The top and the foot of the picture go dark while the controls show there."""
        if shown <= .01:
            return
        w, h = self.width(), self.height()
        for edge, end, reach in ((0, 1, top), (h, -1, foot)):
            reach = min(reach, h * .3)
            shade = QLinearGradient(0, edge, 0, edge + end * reach)
            for place, level in levels:
                shade.setColorAt(place, tint(QColor("#050508"), 255 * level * shown))
            p.fillRect(QRectF(0, min(edge, edge + end * reach), w, reach), shade)

    def _paint_room(self, p, w, h):
        self._prepare_backdrop()
        c = self.controller
        p.drawPixmap(0, 0, self.backdrop)
        phase = 0 if getattr(c, "reduced_motion", False) else getattr(c, "motion_time", 0.0)
        # Vinyl and Horizon paint a whole scene, so your Background is not drawn under them; the water takes it in.
        backdrop = paint_backdrop(p, QRectF(self.rect()), self.scene, self.media_background, phase)
        paint_extra_scene(p, w, h, c, self.scene, phase, backdrop)
        self._paint_breath(p, w, h, phase)
        if self.scene == "studio":
            center = self.cover.geometry().center()
            for i in range(5):
                radius = self.cover.width() * (.72 + i * .065)
                p.setPen(QPen(tint(c.primary, 6 - i), 1))
                p.drawEllipse(QPointF(center), radius, radius)
        elif self.scene == "cinema":
            haze = QRadialGradient(w * (.5 + math.sin(phase * .06) * .035), h * .24, w * .48)
            haze.setColorAt(0, tint(c.primary, 8))
            haze.setColorAt(1, tint(c.primary, 0))
            p.fillRect(self.rect(), haze)

    def _paint_breath(self, p, w, h, phase):
        """A light in the song's colour that drifts slowly and swells with the music in the original rooms."""
        if self.scene not in ("studio", "lyrics", "cinema"):
            return
        c = self.controller
        energy = swell(c)
        light = vivid(c)[0]
        if self.scene == "studio" and self.cover.isVisible():
            art = QRectF(self.cover.geometry())
            centre = art.center() + QPointF(math.sin(phase * .21) * art.width() * .06, math.cos(phase * .17) * art.width() * .05)
            radius = art.width() * (1.15 + .12 * energy)
            alpha = 30 + 34 * energy
        else:
            centre = QPointF(w * (.5 + .22 * math.sin(phase * .07)), h * (.42 + .12 * math.cos(phase * .053)))
            radius = max(w, h) * (.42 + .05 * energy)
            alpha = (16 if self.scene == "lyrics" else 12) + 22 * energy
        pool = QRadialGradient(centre, radius)
        pool.setColorAt(0, tint(light, alpha))
        pool.setColorAt(.5, tint(light, alpha * .3))
        pool.setColorAt(1, tint(light, 0))
        p.fillRect(QRectF(centre.x() - radius, centre.y() - radius, radius * 2, radius * 2), pool)
