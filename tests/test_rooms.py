"""Flow, Vinyl, Horizon and Reflection wallpaper: rooms built from the song, and the light they share."""
import hashlib
import math
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

import numpy as np
from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from halo import room_light, scene_rooms, vinyl, vinyl_light
from halo.immersive import IMMERSIVE_SCENES, Immersive
from halo.mode_catalog import BASE_MODE_KEYS
from halo.models import Track
from halo.room_light import CoverField, FIELD_CROSSFADE, cover_texture, exposure, field_pixels, swell
from halo.scene_extras import COMPACT_CREDITS, EXTRA_SCENES, SCENE_CAPTIONS, extra_scene_layout, paint_extra_scene
from halo.scene_rooms import ROOM_SCENES

from test_immersive_idle import DemoController

ROOMS = [key for key, _, _ in ROOM_SCENES]
SIZES = ((960, 640), (1000, 625), (1280, 800), (1536, 864), (1920, 1080), (2560, 1440))


def original_art(colours=("#365c9a", "#dd8f9f", "#e6cb79"), size=480):
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor(colours[0]))
    p = QPainter(image)
    p.fillRect(QRectF(0, size * .65, size, size * .35), QColor(colours[1]))
    p.setBrush(QColor(colours[2]))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(QRectF(size * .2, size * .15, size * .6, size * .6))
    p.end()
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


def controller(playing=True, reduced=False, artwork=b"", position=30., pulse=0.):
    return SimpleNamespace(track=Track("Original room", "Halo tests", "Colour study", 90, position, playing, True, artwork),
                           primary=QColor("#b8dcd3"), secondary=QColor("#a6a4df"),
                           halo_primary=QColor("#f28c5c"), halo_secondary=QColor("#4b7bd8"),
                           reduced_motion=reduced, motion_time=12., position=position, pulse=pulse)


def render(scene, c, phase=12, width=1000, height=625):
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(QColor("#0c1018"))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    try:
        assert paint_extra_scene(painter, width, height, c, scene, phase)
    finally:
        painter.end()
    return image


def digest(image):
    return hashlib.sha256(bytes(image.constBits())).hexdigest()


def luminance(pixels):
    return (pixels.astype(np.float32) / 255.) @ np.array([.2126, .7152, .0722], dtype=np.float32)


class RoomCatalogueTests(unittest.TestCase):
    def test_the_new_rooms_are_included_after_the_original_three(self):
        self.assertEqual(ROOMS, ["flow", "flow_lyrics", "poster_wall", "cassette", "vinyl", "horizon", "deep_space", "water"])
        self.assertEqual(BASE_MODE_KEYS["scenes"],
                         ("studio", "lyrics", "cinema", "flow", "flow_lyrics", "poster_wall", "cassette", "vinyl", "horizon", "deep_space",
                          "water"))
        self.assertEqual([key for key, _, _ in IMMERSIVE_SCENES],
                         ["studio", "lyrics", "cinema", *ROOMS, *(key for key, _, _ in EXTRA_SCENES)])
        for key in ROOMS:
            self.assertIn(key, SCENE_CAPTIONS)
        self.assertIn("horizon", COMPACT_CREDITS)
        self.assertIn("deep_space", COMPACT_CREDITS)


class RoomLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_every_room_keeps_its_parts_on_screen_apart_and_clear_of_the_handset(self):
        for width, height in SIZES:
            canvases = set()
            for scene in ROOMS:
                with self.subTest(scene=scene, size=(width, height)):
                    layout = extra_scene_layout(scene, width, height)
                    parts = ("canvas", "status") if layout.get("words_only") else (
                        "cover", "canvas", "song", "artist", "album", "status")
                    for key in parts:
                        rect = layout[key]
                        self.assertGreater(rect.width(), 0)
                        self.assertGreaterEqual(rect.left(), 0)
                        self.assertGreaterEqual(rect.top(), 65)
                        self.assertLess(rect.right(), width)
                        if "player" in layout and key not in ("canvas", "status"):
                            self.assertFalse(rect.intersects(layout["player"]), key)       # beside the bar, not above it
                        else:
                            self.assertLess(rect.bottom(), height - 120)
                    for key in set(parts) - {"canvas", "status"}:
                        self.assertFalse(layout[key].intersects(layout["canvas"]), key)
                    self.assertGreaterEqual(layout["canvas"].height(), 160)
                    canvases.add(tuple(layout["canvas"].getRect()))
            self.assertEqual(len(canvases), len(ROOMS))

    def test_the_song_stands_in_the_corner_level_with_the_bar(self):
        for scene in ("horizon", "deep_space"):
            for width, height in ((800, 580), *SIZES, (1366, 768), (3440, 1440)):
                with self.subTest(scene=scene, size=(width, height)):
                    layout = extra_scene_layout(scene, width, height)
                    cover, bar = layout["cover"], layout["player"]
                    self.assertEqual(cover.left(), max(28, min(64, width // 25)))
                    self.assertEqual(cover.top() + cover.height() // 2, bar.top() + 39)     # the middle of its glass
                    for key in ("song", "artist", "album"):
                        self.assertGreater(layout[key].left(), cover.right())
                        self.assertGreaterEqual(layout[key].width(), 138)
                        self.assertLess(layout[key].right() + 12, bar.left())
                        self.assertTrue(bar.top() <= layout[key].top() and layout[key].bottom() <= bar.bottom() - 8)
                    self.assertLess(bar.right(), width - 24)
                    self.assertGreaterEqual(bar.width(), 520)
                    if width >= 1500:
                        # Room for both: the bar is the one every other room has.
                        self.assertEqual((bar.width(), bar.left()), (940, (width - 940) // 2))

    def test_flow_lyrics_is_just_the_words_across_the_middle(self):
        for width, height in SIZES:
            with self.subTest(size=(width, height)):
                layout = extra_scene_layout("flow_lyrics", width, height)
                flow = extra_scene_layout("flow", width, height)
                self.assertTrue(layout["words_only"])
                for key in ("cover", "song", "artist", "album"):
                    self.assertNotIn(key, layout)
                self.assertFalse(flow.get("words_only", False))
                canvas = layout["canvas"]
                self.assertEqual(layout["alignment"], "center")
                self.assertLessEqual(abs(canvas.center().x() - width / 2), 1)
                # As wide as Lyrics only's words: most of the screen, up to 1160 px.
                self.assertGreaterEqual(canvas.width(), min(1160, width * .8))
                self.assertLessEqual(canvas.width(), 1160)
                self.assertEqual((canvas.top(), canvas.bottom()), (flow["canvas"].top(), flow["canvas"].bottom()))

    def test_the_vinyl_room_shows_all_of_its_things_in_every_window(self):
        for width, height in (*SIZES, (800, 580), (1366, 768), (1200, 1200), (3440, 1440), (5120, 1440)):
            with self.subTest(size=(width, height)):
                seen, layout = vinyl.view(width, height), extra_scene_layout("vinyl", width, height)
                self.assertAlmostEqual(seen.width() / seen.height(), width / height, places=6)
                # Nothing beyond what was traced, and the sleeve, the frame's foot, the lamp and the note all inside.
                left, top, right, bottom = vinyl_light.VIEW
                self.assertTrue(QRectF(QPointF(left, top), QPointF(right, bottom)).adjusted(-.01, -.01, .01, .01).contains(seen))
                for corner in (*vinyl.SLEEVE, *vinyl.NOTE, *(vinyl.PRINT[2:] if width < 3 * height else ())):
                    self.assertTrue(seen.contains(corner), corner)
                self.assertTrue(layout["paints_cover"] and layout["paints_credits"])
                # The words are on the wall over the sleeve and left of the frame; the song's name is on the note.
                self.assertLess(layout["canvas"].bottom(), layout["cover"].top())
                scale = width / seen.width()
                self.assertLess(layout["canvas"].right(), (vinyl.PRINT[3].x() - seen.left()) * scale - 40 * scale)
                for key in ("song", "artist", "album"):
                    self.assertGreater(layout[key].left(), layout["canvas"].right())

    def test_the_horizon_sun_never_rises_into_the_line_being_sung(self):
        for width, height in SIZES:
            with self.subTest(size=(width, height)):
                layout = extra_scene_layout("horizon", width, height)
                horizon = scene_rooms._horizon_y(width, height)
                radius = scene_rooms._sun_radius(width, height)
                highest_sun_top = horizon - radius * 1.55
                self.assertGreater(highest_sun_top, layout["canvas"].center().y() + 20)
                self.assertLess(layout["canvas"].bottom(), horizon)
                self.assertGreater(layout["cover"].top(), horizon)


class RoomPaintingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_each_room_is_its_own_picture(self):
        art = original_art()
        self.assertEqual(len({digest(render(scene, controller(artwork=art))) for scene in ROOMS}), len(ROOMS))

    def test_rooms_move_while_playing_and_hold_still_when_paused_or_reduced(self):
        art = original_art()
        for scene in ROOMS:
            with self.subTest(scene=scene):
                self.assertNotEqual(digest(render(scene, controller(artwork=art), phase=1)),
                                    digest(render(scene, controller(artwork=art), phase=6)))
                still = controller(artwork=art, reduced=True)
                self.assertEqual(digest(render(scene, still, phase=1)), digest(render(scene, still, phase=6)))
                paused = controller(artwork=art, playing=False)
                self.assertEqual(digest(render(scene, paused, phase=1)), digest(render(scene, paused, phase=99)))

    def test_rooms_use_the_actual_cover_and_ignore_a_broken_one(self):
        art = original_art()
        for scene in ("flow", "flow_lyrics", "poster_wall", "cassette", "vinyl", "water"):
            with self.subTest(scene=scene):
                none = digest(render(scene, controller(reduced=True)))
                self.assertNotEqual(none, digest(render(scene, controller(reduced=True, artwork=art))))
                self.assertEqual(none, digest(render(scene, controller(reduced=True, artwork=b"not an image"))))

    def test_vinyl_tonearm_follows_the_song_from_the_outer_groove_inwards(self):
        angles = [vinyl.arm_angle(fraction) for fraction in np.linspace(0, 1, 9)]
        self.assertEqual(angles, sorted(angles, reverse=angles[0] > angles[-1]))
        self.assertGreater(abs(angles[-1] - angles[0]), math.radians(15))
        start = digest(render("vinyl", controller(reduced=True, position=0)))
        end = digest(render("vinyl", controller(reduced=True, position=90)))
        self.assertNotEqual(start, end)

    def test_the_arm_is_lifted_to_another_place_and_rests_while_nothing_plays(self):
        arm = vinyl.Arm()
        self.assertEqual(arm.look(.6, False, 10.), (.6, 0.))
        self.assertEqual(arm.look(.61, False, 10.1), (.61, 0.))         # with the song it only drifts in
        self.assertEqual(arm.look(0., False, 11.)[0], .61)
        at, lifted = arm.look(0., False, 11.4)
        self.assertTrue(0. < at < .61 and lifted > .9)
        self.assertEqual(arm.look(0., False, 14.), (0., 0.))
        self.assertEqual(arm.look(.9, True, 14.1), (.9, 0.))            # paused, or with Reduce motion: straight there

    def test_the_record_turns_slowly_once_every_seven_and_a_half_seconds(self):
        self.assertEqual(vinyl.RPM, 8)
        art = original_art()
        start = digest(render("vinyl", controller(artwork=art), phase=3))
        self.assertNotEqual(start, digest(render("vinyl", controller(artwork=art), phase=4)))
        self.assertEqual(start, digest(render("vinyl", controller(artwork=art), phase=3 + 7.5)))

    def test_horizon_sun_sets_as_the_song_plays(self):
        early = render("horizon", controller(reduced=True, position=5))
        late = render("horizon", controller(reduced=True, position=85))
        self.assertNotEqual(digest(early), digest(late))
        # Just above the horizon, in the middle of the bay, the late sky holds less sunlight.
        horizon = scene_rooms._horizon_y(1000, 625)
        radius = scene_rooms._sun_radius(1000, 625)
        y = round(horizon - radius * 1.2)
        self.assertGreater(QColor(early.pixel(500, y)).lightness(), QColor(late.pixel(500, y)).lightness() + 20)

    def test_flow_keeps_your_own_background_and_whole_scene_rooms_cover_it(self):
        c = controller(artwork=original_art(), reduced=True)
        def over_red(scene, backdrop):
            image = QImage(1000, 625, QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(QColor("#d02020"))
            painter = QPainter(image)
            paint_extra_scene(painter, 1000, 625, c, scene, 0, backdrop)
            painter.end()
            return QColor(image.pixel(700, 120))
        for scene in ("flow", "flow_lyrics"):
            with self.subTest(scene=scene):
                kept = over_red(scene, True)
                self.assertGreater(kept.red(), kept.green() + 40)
                self.assertNotEqual(over_red(scene, False).rgb(), kept.rgb())
        for scene in ("vinyl", "horizon", "deep_space"):
            with self.subTest(scene=scene):
                self.assertEqual(over_red(scene, True).rgb(), over_red(scene, False).rgb())

    def flow_frames(self, art, frames=range(0, 60, 6), width=1000, height=625, scene="flow"):
        """Flow's backdrop for one listener over a minute of play, as display values."""
        scene_rooms._FIELDS.clear()
        c = controller(artwork=art, pulse=.8)
        for phase in frames:
            image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(QColor("#000000"))
            painter = QPainter(image)
            paint_extra_scene(painter, width, height, c, scene, float(phase))
            painter.end()
            image = image.convertToFormat(QImage.Format.Format_RGB888)
            rows = np.frombuffer(bytes(image.constBits()), np.uint8).reshape(height, image.bytesPerLine())
            yield rows[:, :width * 3].reshape(height, width, 3).astype(np.float32) / 255.

    def test_flow_is_colourful_and_dark_covers_glow_instead_of_going_black(self):
        for scene in ("flow", "flow_lyrics"):
            for name, colours in (("bright", ("#365c9a", "#dd8f9f", "#e6cb79")), ("dark", ("#050505", "#0b0b0e", "#c0182a"))):
                with self.subTest(scene=scene, cover=name):
                    frames = list(self.flow_frames(original_art(colours), range(0, 60, 12), scene=scene))
                    level = np.mean([frame.mean() for frame in frames])
                    chroma = np.mean([(frame.max(axis=2) - frame.min(axis=2)).mean() for frame in frames])
                    self.assertGreater(level, .2)
                    self.assertGreater(chroma, .2)

    def test_flow_keeps_words_and_credits_readable(self):
        # White text needs the background's relative luminance at or under 0.183 for 4.5:1.
        layout = extra_scene_layout("flow", 1000, 625)
        words, credits = layout["canvas"], layout["song"].united(layout["album"])
        regions = {
            "words": (slice(words.center().y() - 35, words.center().y() + 35),
                      slice(words.left() + words.width() // 5, words.right() - words.width() // 5)),
            "credits": (slice(credits.top(), credits.bottom()),
                        slice(credits.left(), credits.left() + credits.width() * 7 // 10)),
        }
        weights = np.array([.2126, .7152, .0722], dtype=np.float32)
        covers = {"bright": ("#365c9a", "#dd8f9f", "#e6cb79"), "dark": ("#050505", "#0b0b0e", "#c0182a"),
                  "white": ("#ffffff", "#f4f4f4", "#e8e8e8"), "yellow": ("#ffe14d", "#ffd000", "#fff2a8")}
        for name, colours in covers.items():
            worst = dict.fromkeys(regions, 0.)
            for frame in self.flow_frames(original_art(colours)):
                linear = np.where(frame <= .04045, frame / 12.92, ((frame + .055) / 1.055) ** 2.4) @ weights
                for key, (ys, xs) in regions.items():
                    worst[key] = max(worst[key], float(np.percentile(linear[ys, xs], 90)))
            for key, value in worst.items():
                with self.subTest(cover=name, region=key):
                    self.assertLessEqual(value, .183)

    def test_flow_lyrics_keeps_the_words_readable(self):
        words = extra_scene_layout("flow_lyrics", 1000, 625)["canvas"]
        # The middle line and the lines either side of it, across the centre of the words.
        ys = slice(words.center().y() - 70, words.center().y() + 70)
        xs = slice(words.left() + words.width() // 6, words.right() - words.width() // 6)
        weights = np.array([.2126, .7152, .0722], dtype=np.float32)
        covers = {"bright": ("#365c9a", "#dd8f9f", "#e6cb79"), "dark": ("#050505", "#0b0b0e", "#c0182a"),
                  "white": ("#ffffff", "#f4f4f4", "#e8e8e8"), "yellow": ("#ffe14d", "#ffd000", "#fff2a8")}
        for name, colours in covers.items():
            worst = 0.
            for frame in self.flow_frames(original_art(colours), scene="flow_lyrics"):
                linear = np.where(frame <= .04045, frame / 12.92, ((frame + .055) / 1.055) ** 2.4) @ weights
                worst = max(worst, float(np.percentile(linear[ys, xs], 90)))
            with self.subTest(cover=name):
                self.assertLessEqual(worst, .183)

    def test_flow_lyrics_is_flow_without_the_cover_s_glow(self):
        # The same river of colour, and nothing gathered where Flow's cover would be.
        c = controller(artwork=original_art(), reduced=True)
        flow, words = render("flow", c), render("flow_lyrics", c)
        cover = extra_scene_layout("flow", 1000, 625)["cover"]
        corner = QPointF(30, 600).toPoint()
        self.assertLess(abs(QColor(flow.pixel(corner)).lightness() - QColor(words.pixel(corner)).lightness()), 6)
        self.assertGreater(QColor(flow.pixel(cover.center())).lightness(),
                           QColor(words.pixel(cover.center())).lightness() + 8)

    def test_painter_state_is_preserved(self):
        image = QImage(1000, 625, QImage.Format.Format_ARGB32_Premultiplied)
        p = QPainter(image)
        p.translate(2, 3)
        before = p.transform()
        try:
            for scene in ROOMS:
                self.assertTrue(paint_extra_scene(p, 1000, 625, controller(), scene, 1))
                self.assertEqual(p.transform(), before)
                self.assertEqual(p.opacity(), 1.)
        finally:
            p.end()


class RoomLightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_swell_is_quiet_unless_the_music_is_moving(self):
        self.assertEqual(swell(controller(pulse=.7)), .7)
        self.assertEqual(swell(controller(pulse=.7, playing=False)), 0.)
        self.assertEqual(swell(controller(pulse=.7, reduced=True)), 0.)
        self.assertEqual(swell(controller(pulse=float("nan"))), 0.)
        self.assertEqual(swell(controller(pulse=4.)), 1.)
        self.assertEqual(swell(SimpleNamespace(track=Track(playing=True))), 0.)

    def test_progress_handles_unknown_lengths(self):
        self.assertAlmostEqual(room_light.progress(controller(position=45)), .5)
        c = controller(position=45)
        c.track.duration = 0
        self.assertEqual(room_light.progress(c), 0.)
        c.track.duration = 90
        c.position = float("inf")
        self.assertEqual(room_light.progress(c), 0.)

    def test_the_field_reads_behind_white_words_for_pale_dark_and_bright_covers(self):
        covers = {"pale": ("#f1ece2", "#e9e1d4", "#d7cbb8"), "dark": ("#050505", "#0b0b0e", "#c0182a"),
                  "bright": ("#ffd23f", "#ff4f79", "#3bceac")}
        means = {}
        for name, colours in covers.items():
            texture = cover_texture(original_art(colours))
            pixels = field_pixels(texture, 96, 54, 12., 0., exposure(texture, .68))
            level = luminance(pixels)
            means[name] = float(level.mean())
            with self.subTest(cover=name):
                self.assertLess(level.mean(), .34)
                self.assertLess(level.max(), .66)
        # A pale cover is pulled down, a dark one lifted, towards the same level.
        self.assertLess(abs(means["pale"] - means["dark"]), .2)
        self.assertGreater(means["dark"], .05)

    def test_glow_fills_the_dark_folds_with_the_song_colours(self):
        black = np.zeros((8, 8, 3), dtype=np.float32)
        plain = field_pixels(black, 48, 27, 3.)
        self.assertEqual(int(plain.max()), 0)
        orange, blue = np.array([1., .5, .2], dtype=np.float32), np.array([.2, .4, 1.], dtype=np.float32)
        lit = field_pixels(black, 48, 27, 3., glow=(.34, orange, blue)).astype(float) / 255.
        self.assertGreater(lit.mean(), .08)
        self.assertGreater((lit.max(axis=2) - lit.min(axis=2)).mean(), .08)

    def test_a_new_cover_pours_into_the_field_while_playing(self):
        first, second = original_art(), original_art(("#2b6f77", "#e07a5f", "#efe9df"))
        c = controller(artwork=first)
        field = CoverField(columns=48)
        before = field.image(c, 480, 270, 3., now=100.).copy()
        c.track.artwork = second
        # The pour starts from the frame on screen when the new cover arrives.
        self.assertEqual(digest(field.image(c, 480, 270, 3., now=100.3)), digest(before))
        during = field.image(c, 480, 270, 3., now=100.3 + FIELD_CROSSFADE / 2).copy()
        after = field.image(c, 480, 270, 3., now=100.3 + FIELD_CROSSFADE + .5).copy()
        fresh = CoverField(columns=48).image(c, 480, 270, 3., now=0.)
        self.assertNotEqual(digest(during), digest(before))
        self.assertNotEqual(digest(during), digest(fresh))
        self.assertEqual(digest(after), digest(fresh))

    def test_without_a_cover_the_field_pours_from_the_song_colours(self):
        c = controller()
        image = CoverField(columns=32).image(c, 320, 180, 0., now=0.)
        self.assertFalse(image.isNull())
        self.assertEqual(image.width(), 32)

    def test_the_field_updates_at_thirty_frames_a_second_but_never_holds_a_jump(self):
        c = controller(artwork=original_art())
        field = CoverField(columns=32)
        first = digest(field.image(c, 320, 180, 10., now=50.))
        self.assertEqual(digest(field.image(c, 320, 180, 10.016, now=50.016)), first)
        self.assertNotEqual(digest(field.image(c, 320, 180, 10.04, now=50.04)), first)
        self.assertNotEqual(digest(field.image(c, 320, 180, 15., now=50.05)), first)

    def test_the_field_is_computed_small(self):
        c = controller(artwork=original_art())
        image = CoverField().image(c, 3840, 2160, 5., now=0.)
        self.assertLessEqual(image.width() * image.height(), 168 * 95)


class ImmersiveRoomTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.c = DemoController()
        self.c.track.artwork = original_art()
        self.window = Immersive(self.c)
        self.window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        self.window.show()

    def tearDown(self):
        self.window.hide()
        self.window.media_background.close()
        self.window.deleteLater()
        self.app.processEvents()

    def test_rooms_place_the_real_widgets_and_vinyl_paints_its_own(self):
        for scene in ROOMS:
            self.c.set("immersive_mode", scene)
            for width, height in ((960, 640), (1920, 1080)):
                with self.subTest(scene=scene, size=(width, height)):
                    self.window.resize(width, height)
                    self.window._arrange()
                    layout = extra_scene_layout(scene, width, height)
                    self.assertEqual(self.window.canvas.geometry(), layout["canvas"])
                    if "player" in layout:
                        self.assertEqual(self.window.player.geometry(), layout["player"])
                        self.assertEqual(self.window.cover.x(), self.window.header.x())
                        self.assertGreater(self.window.progress.width(), 200)
                    else:
                        self.assertEqual(self.window.player.width(), min(940, width - 2 * self.window.header.x()))
                    self.assertEqual(self.window.cover.isVisible(), scene not in ("cassette", "vinyl", "poster_wall", "flow_lyrics", "water"))
                    for label in (self.window.title, self.window.artist, self.window.album):
                        self.assertEqual(label.isVisible(), scene not in ("flow_lyrics", "vinyl", "water"))
                    self.assertLess(self.window.canvas.geometry().bottom(), self.window.player.geometry().top())
                    self.assertEqual(self.window.scene_caption.text(), SCENE_CAPTIONS[scene])
                    self.assertFalse(self.window.scene_caption.isVisible())
                    self.assertTrue(self.window.title.alignment() & Qt.AlignmentFlag.AlignLeft)
                    self.assertFalse(self.window.grab().isNull())

    def test_no_room_shows_small_print_even_with_the_controls_up(self):
        self.c.lyrics.message = "Line synced"
        for scene, _, _ in IMMERSIVE_SCENES:
            for width in (960, 1536):
                with self.subTest(scene=scene, width=width):
                    self.c.set("immersive_mode", scene)
                    self.window.resize(width, 864)
                    self.window._arrange()
                    self.window._wake_chrome()
                    self.assertTrue(self.window.lyrics_status.text())
                    for label in (self.window.lyrics_status, self.window.scene_caption,
                                  self.window.now_label, self.window.words_label):
                        self.assertFalse(label.isVisible(), label.text())

    def test_listening_room_drops_its_captions(self):
        self.c.set("immersive_mode", "studio")
        self.window.resize(1280, 800)
        self.window._arrange()
        self.assertFalse(self.window.now_label.isVisible())
        self.assertFalse(self.window.words_label.isVisible())
        self.assertTrue(self.window.cover.isVisible())

    def test_the_menu_offers_a_background_exactly_where_one_can_be_seen(self):
        self.c.reduced_motion = True        # still pictures, and pages of lyrics that are there at once
        self.window.resize(480, 300)
        def picture():
            self.window.grab()
            self.window.grab()
            vinyl.settle()          # its fine picture follows the first one
            image = self.window.grab().toImage().convertToFormat(QImage.Format.Format_RGB32)
            return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.width(), 4)[..., :3].astype(int)
        for scene, _, _ in IMMERSIVE_SCENES:
            for style in ("ship_visual", "lyric_code", "lyric_marker"):
                with self.subTest(scene=scene, style=style):
                    self.c.set("immersive_mode", scene)
                    self.c.set("lyric_style", style)
                    frames = []
                    for source in ("ambient", "artwork"):
                        self.c.background_source = source
                        self.window.changed()
                        frames.append(picture())
                    seen = (np.abs(frames[1] - frames[0]).max(axis=2) > 6).mean() > .02
                    offered = any(item.text == "Background" for item in self.window.menu_entries())
                    self.assertEqual(offered, bool(seen))
                    if not offered:
                        self.assertFalse(self.window.media_background._active)

    def test_reflection_wallpaper_takes_your_own_background_through_the_window(self):
        def red_and_green():
            image = self.window.grab().toImage()
            shades = [QColor(image.pixel(x * image.width() // 10, image.height() // 8)) for x in range(1, 10)]
            return sum(shade.red() for shade in shades), sum(shade.green() for shade in shades)
        self.c.track.artwork = original_art(("#d01818", "#d01818", "#d01818"))
        self.c.reduced_motion = True        # so that one picture replaces another at once
        self.c.set("immersive_mode", "water")
        red, green = red_and_green()
        self.assertGreater(red, green * 1.5)
        scratch = Path(__file__).resolve().parents[1] / ".cache"
        scratch.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch) as folder:
            mine = Path(folder) / "mine.png"
            mine.write_bytes(original_art(("#18b030", "#18b030", "#18b030")))
            self.c.background_source, self.c.background_path = "image", str(mine)
            self.window.media_background.sync(self.c, active=True)
            red, green = red_and_green()
        self.assertGreater(green, red * 1.5)
        self.c.background_source = "ambient"
        self.window.media_background.sync(self.c, active=True)
        red, green = red_and_green()
        self.assertGreater(red, green * 1.5)

    def test_flow_lyrics_draws_the_words_as_large_as_lyrics_only(self):
        sizes = {}
        for scene in ("lyrics", "flow_lyrics", "water", "flow"):
            self.c.set("immersive_mode", scene)
            self.window.canvas.resize(1100, 700)
            sizes[scene] = self.window.canvas._base_size()
        self.assertEqual(sizes["flow_lyrics"], sizes["lyrics"])
        self.assertEqual(sizes["water"], sizes["lyrics"])
        self.assertGreater(sizes["flow_lyrics"], sizes["flow"])

    def test_rooms_are_in_the_room_menu(self):
        names = [self.window.scene_select.itemData(i) for i in range(self.window.scene_select.count())]
        for scene in ROOMS:
            self.assertIn(scene, names)


if __name__ == "__main__":
    unittest.main()
