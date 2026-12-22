"""Reflection wallpaper: the cover, or your own Background, under slow, deep water."""
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np
from PySide6.QtCore import QBuffer, QIODevice, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from halo import water
from halo.backgrounds import BACKGROUND_DEFAULTS, OPENING, BackgroundRenderer, Plate
from halo.models import Track, parse_lrc
from halo.scene_rooms import paint_backdrop, paint_room, room_layout

TEMP_ROOT = Path(__file__).resolve().parents[1] / ".cache"
WORDS = ("[00:10.00]Let the colours find their way\n[00:14.00]Every little sound around you\n[00:18.00]\n"
         "[00:30.00]Stay a little longer\n")
SUNG, BREAK, BEFORE = 12., 25., 2.
COLOURS = ("#0a64ff", "#7a3fe0")
CLEAR = dict(background_blur=0, background_dim=0, background_tint=0, background_vignette=0, background_motion="still")


def picture(*bands, size=320):
    """A cover of upright bands, as PNG bytes."""
    image = QImage(size, size, QImage.Format.Format_RGB32)
    p = QPainter(image)
    for i, band in enumerate(bands):
        p.fillRect(QRectF(size * i / len(bands), 0, size / len(bands) + 1, size), QColor(band))
    p.end()
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


def busy(size=320):
    """Small hard squares of black, white and strong colour."""
    image = QImage(size, size, QImage.Format.Format_RGB32)
    p = QPainter(image)
    tones = ("#ffffff", "#000000", "#ffe600", "#ff0040", "#ffffff", "#00c8ff", "#101010")
    for k in range(256):
        p.fillRect(k % 16 * size // 16, k // 16 * size // 16, size // 16, size // 16, QColor(tones[k * 5 % 7]))
    p.end()
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


RED, GREEN, BLUE = picture("#d01818"), picture("#18b030"), picture("#1840d0")
COVERS = {"white": picture("#ffffff"), "black": picture("#000000"), "yellow": picture("#ffe14d", "#ffd000"),
          "pale": picture("#ffe3ea", "#d9f2ff", "#f3eee6"), "busy": busy()}


def controller(playing=True, reduced=False, position=BEFORE, colours=COLOURS, style="lyric_starline",
               lyrics=WORDS, artwork=RED, **background):
    return SimpleNamespace(**{
        **BACKGROUND_DEFAULTS, "background_artwork": b"",
        "track": Track("A song", "Halo tests", "Colour study", 90, position, playing, True, artwork),
        "primary": QColor("#b8dcd3"), "secondary": QColor("#a6a4df"), "halo_primary": QColor(colours[0]),
        "halo_secondary": QColor(colours[1]), "reduced_motion": reduced, "motion_time": 0., "position": position,
        "offset": 0, "lyric_style": style, "lyrics": SimpleNamespace(lines=parse_lrc(lyrics)), **background})


def pixels(image):
    image = image.convertToFormat(QImage.Format.Format_RGB888)
    rows = np.frombuffer(bytes(image.constBits()), np.uint8).reshape(image.height(), image.bytesPerLine())
    return rows[:, :image.width() * 3].reshape(image.height(), image.width(), 3).astype(np.float32) / 255.


def luminance(frame):
    linear = np.where(frame <= .04045, frame / 12.92, ((frame + .055) / 1.055) ** 2.4)
    return linear @ np.array([.2126, .7152, .0722], dtype=np.float32)


def paint(c, phase, width=960, height=540, backdrop=False):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("#000000"))
    p = QPainter(image)
    try:
        assert paint_room(p, width, height, c, "water", phase, backdrop)
    finally:
        p.end()
    return pixels(image)


def tone(frame):
    """Which of red, green and blue a frame is made of."""
    return "red green blue".split()[int(np.argmax(frame.mean(axis=(0, 1))))]


class WaterCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        water._ROOMS.clear()
        self.clock = 100.
        for target in ("halo.water.time", "halo.backgrounds.time"):
            patcher = mock.patch(target, SimpleNamespace(monotonic=lambda: self.clock, perf_counter=lambda: 0.))
            patcher.start()
            self.addCleanup(patcher.stop)

    def frame(self, c, phase, wait=2., **more):
        self.clock += wait      # past any change of picture and the NumPy path's 30 a second
        return paint(c, phase, **more)

    def renderer(self, c):
        renderer = BackgroundRenderer()
        self.addCleanup(renderer.close)
        renderer.sync(c, active=True)
        return renderer

    def own(self, c, renderer, phase=0., **more):
        """A frame with your own Background on, handed over as the window hands it."""
        self.clock += 2.
        rect = QRectF(0, 0, 960, 540)
        return paint(c, phase, backdrop=paint_backdrop(None, rect, "water", renderer, phase), **more)

    def file(self, data, name="mine.png"):
        TEMP_ROOT.mkdir(exist_ok=True)
        folder = tempfile.TemporaryDirectory(dir=TEMP_ROOT)
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / name
        path.write_bytes(data)
        return str(path)


class PictureTests(WaterCase):
    def test_the_cover_lies_under_the_water(self):
        for name, cover in (("red", RED), ("green", GREEN), ("blue", BLUE)):
            with self.subTest(cover=name):
                self.assertEqual(tone(self.frame(controller(artwork=cover), 3.)), name)

    def test_it_is_the_cover_filling_the_room_and_not_only_its_colour(self):
        c = controller(artwork=picture("#d01818", "#1840d0"))
        for phase in range(0, 60, 12):
            frame = self.frame(c, float(phase))
            self.assertEqual(tone(frame[:, :300]), "red")
            self.assertEqual(tone(frame[:, -300:]), "blue")
            self.assertGreater(luminance(frame)[:, :20].mean(), .01)     # no bars beside a square cover

    def test_without_a_cover_it_is_the_song_s_two_colours(self):
        for data in (b"", b"not a picture", None):
            c = controller(artwork=data, colours=("#e01010", "#1030e0"))
            frame = self.frame(c, 0.)
            self.assertEqual(tone(frame[:120]), "red")
            self.assertEqual(tone(frame[-120:]), "blue")

    def test_your_own_image_takes_the_cover_s_place(self):
        c = controller(background_source="image", background_path=self.file(GREEN), **CLEAR)
        self.assertEqual(tone(self.own(c, self.renderer(c))), "green")
        c.background_source = "ambient"      # the switch is off again, and the cover comes back in
        self.own(c, self.renderer(c))
        self.assertEqual(tone(self.own(c, self.renderer(c))), "red")

    def test_a_missing_or_broken_file_leaves_the_cover(self):
        broken, gone = self.file(b"not a picture"), self.file(GREEN)
        os.remove(gone)
        for path in (broken, gone, ""):
            with self.subTest(path=path):
                c = controller(background_source="image", background_path=path)
                self.assertEqual(tone(self.own(c, self.renderer(c))), "red")

    def test_background_settings_keep_their_meaning(self):
        c = controller(background_source="image", background_path=self.file(picture("#ffffff", "#20c040", "#ffffff")), **CLEAR)
        clear = self.own(c, self.renderer(c))
        c.background_dim = 85
        self.assertLess(luminance(self.own(c, self.renderer(c))).mean(), luminance(clear).mean() * .6)
        c.background_dim, c.background_saturation = 0, 0
        grey = self.own(c, self.renderer(c))[200:340, 380:580]
        self.assertLess(np.ptp(grey, axis=2).mean(), np.ptp(clear[200:340, 380:580], axis=2).mean() * .5)
        # The whole image, uncropped: dark beside it.
        c.background_saturation, c.background_fit = 100, "contain"
        whole = self.own(c, self.renderer(c))
        self.assertLess(luminance(whole)[150:400, :120].mean(), luminance(whole)[150:400, 300:380].mean() * .5)

    def test_a_video_about_to_start_holds_the_picture_and_its_frames_never_fade(self):
        c = controller()
        first = self.frame(c, 0.)
        self.assertEqual(tone(self.frame(c, 0., backdrop=OPENING)), tone(first))
        room = QRectF(0, 0, 960, 540)
        for data, name in ((GREEN, "green"), (BLUE, "blue")):
            clip = Plate(("video", "clip.mp4"), QImage.fromData(data), room, room, QColor(0, 0, 0, 0), video=True, chosen=True)
            last = self.frame(c, 0., wait=2. if data is GREEN else .04, backdrop=clip)
            if data is GREEN:
                self.assertNotEqual(tone(last), "blue")
                self.frame(c, 0., backdrop=clip)
        self.assertEqual(tone(last), "blue")        # the very next frame, at once

    def test_backgrounds_draw_the_same_picture_they_hand_over(self):
        c = controller(background_source="image", background_path=self.file(busy()), background_motion="drift")
        renderer, rect = self.renderer(c), QRectF(0, 0, 320, 180)
        shots = []
        for draw in (lambda p: renderer.paint(p, rect, 3.), lambda p: renderer.plate(rect, 3.).draw(p)):
            image = QImage(320, 180, QImage.Format.Format_RGB32)
            p = QPainter(image)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            draw(p)
            p.end()
            shots.append(pixels(image))
        np.testing.assert_array_equal(*shots)


class MotionTests(WaterCase):
    def test_it_bends_the_picture_slowly_and_keeps_it_recognisable(self):
        c = controller(artwork=COVERS["busy"], lyrics="")
        frames = [self.frame(c, phase) for phase in (6., 6. + 1 / 60, 9.)]
        self.assertLess(np.abs(frames[1] - frames[0]).mean(), .012)
        self.assertGreater(np.abs(frames[2] - frames[0]).mean(), .04)
        still = QImage(960, 540, QImage.Format.Format_RGB32)
        p = QPainter(still)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        water.song_plate(c, 960, 540).draw(p)
        p.end()
        # Seen small, the picture under the water is still the picture.
        small = lambda frame: frame[:528].reshape(22, 24, 40, 24, 3).mean(axis=(1, 3)).mean(axis=2).ravel()
        alike = [np.corrcoef(small(pixels(still)), small(self.frame(c, float(phase))))[0, 1] for phase in range(0, 60, 10)]
        self.assertGreater(np.median(alike), .3)

    def test_it_holds_when_paused_and_with_reduced_motion(self):
        paused, reduced = controller(playing=False), controller(reduced=True)
        paused.motion_time = 33.
        for c in (paused, reduced):
            first = self.frame(c, 1.)
            np.testing.assert_array_equal(first, self.frame(c, 80.))

    def test_a_paused_song_still_answers_to_a_seek(self):
        c = controller(playing=False, artwork=COVERS["white"])
        before = self.frame(c, 0.)
        c.position = SUNG
        self.assertGreater(np.abs(self.frame(c, 0.) - before).max(), .1)

    def test_beats_lift_the_water_without_moving_it_on(self):
        c = controller()
        c.tide = SimpleNamespace(heave=0., time=0.)
        quiet = self.frame(c, 8.)
        c.tide.heave = 1.
        lifted = self.frame(c, 8.)
        self.assertGreater(np.abs(lifted - quiet).max(), .01)
        self.assertLess(np.abs(lifted - quiet).mean(), .05)
        c.track.playing = False
        c.motion_time = 8.
        np.testing.assert_array_equal(self.frame(c, 8.), quiet)

    def test_its_clock_wraps_without_a_seam(self):
        c = controller()
        near = water.PERIOD - water.START
        self.assertLess(np.abs(self.frame(c, near - .001) - self.frame(c, near + .001)).mean(), .004)


class SongChangeTests(WaterCase):
    def play(self, c, seconds, **more):
        frames = []
        for _ in range(round(seconds * 30)):
            c.motion_time += .001
            frames.append(self.frame(c, c.motion_time, wait=1 / 30, width=480, height=270, **more))
        return frames

    def test_a_new_cover_comes_in_over_about_a_second(self):
        c = controller()
        self.play(c, .2)
        c.track.artwork = BLUE
        frames = self.play(c, 1.5)
        self.assertEqual(tone(frames[2]), "red")
        self.assertEqual(tone(frames[-1]), "blue")
        self.assertLess(np.abs(frames[40] - frames[-1]).mean(), .01)

    def test_quick_skips_carry_on_from_what_is_on_screen(self):
        c = controller()
        self.play(c, .2)
        frames = self.play(c, .1)
        for cover in (BLUE, GREEN, COVERS["white"], RED):
            c.track.artwork = cover
            frames += self.play(c, .47)
        frames += self.play(c, 1.5)
        steps = [np.abs(a - b).mean() for a, b in zip(frames, frames[1:])]
        self.assertLess(max(steps), .05)
        self.assertEqual(tone(frames[-1]), "red")
        self.assertIsNone(water._ROOMS[id(c)].before)       # nothing kept once the last one is in

    def test_the_old_cover_waits_a_moment_for_the_next_one(self):
        c = controller(colours=("#10c020", "#10c020"))
        self.play(c, .2)
        c.track.artwork = b""
        self.assertEqual(tone(self.play(c, .6)[-1]), "red")
        c.track.artwork = BLUE
        self.assertNotEqual(tone(self.play(c, 1.5)[-1]), "green")
        c.track.artwork = b""       # this one has none: the song's colours
        self.assertEqual(tone(self.play(c, 3.)[-1]), "green")

    def test_with_reduced_motion_covers_change_at_once(self):
        c = controller(reduced=True)
        self.frame(c, 0.)
        c.track.artwork = BLUE
        self.assertEqual(tone(self.frame(c, 0., wait=.01)), "blue")

    def test_resizing_keeps_the_picture_and_one_water_per_surface(self):
        c = controller()
        for width in range(400, 900, 50):
            frame = self.frame(c, 1., wait=.05, width=width, height=360)
            self.assertEqual(frame.shape, (360, width, 3))
            self.assertEqual(tone(frame), "red")
        self.assertEqual(len(water._ROOMS), 1)
        for _ in range(12):
            self.frame(controller(), 0., width=400, height=300)
        self.assertLessEqual(len(water._ROOMS), 6)


class ReadingTests(WaterCase):
    def region(self, width=960, height=540):
        """Where the sung line stands, however long it is."""
        canvas = QRect(room_layout("water", width, height)["canvas"])
        return (slice(canvas.center().y() - 90, canvas.center().y() + 90),
                slice(canvas.left() + canvas.width() // 10, canvas.right() - canvas.width() // 10))

    def test_whitened_words_read_over_every_cover(self):
        from halo.palette import artwork_light_colours, readable_accent
        from halo.widgets import _WhiterWords
        ys, xs = self.region()
        for name, cover in COVERS.items():
            for own in (False, True):
                pair = [QColor(colour) for colour in artwork_light_colours(cover)[:2]]
                c = controller(position=SUNG, colours=pair, artwork=cover)
                c.primary, c.secondary = readable_accent(*pair), readable_accent(*pair[::-1])
                words = _WhiterWords(c).primary
                ink = float(luminance(np.array([words.redF(), words.greenF(), words.blueF()], dtype=np.float32)))
                room = QRectF(0, 0, 960, 540)
                backdrop = Plate(("mine", name), QImage.fromData(cover), room, room, QColor(0, 0, 0, 0), chosen=True) if own else False
                behind = max(float(np.percentile(luminance(self.frame(c, phase, backdrop=backdrop))[ys, xs], 99))
                             for phase in range(0, 80, 16))
                with self.subTest(cover=name, own=own):
                    self.assertGreater((ink + .05) / (behind + .05), 4.5)

    def test_no_song_colour_drowns_the_words(self):
        from halo.palette import readable_accent
        from halo.widgets import _WhiterWords
        ys, xs = self.region()
        for hue in range(0, 360, 30):
            pair = [QColor.fromHsvF((hue + turn) % 360 / 360., .9, .95) for turn in (0, 25)]
            c = controller(position=SUNG, colours=pair, artwork=picture(pair[0].name(), pair[1].name()))
            c.primary, c.secondary = readable_accent(*pair), readable_accent(*pair[::-1])
            words = _WhiterWords(c).primary
            ink = float(luminance(np.array([words.redF(), words.greenF(), words.blueF()], dtype=np.float32)))
            behind = max(float(np.percentile(luminance(self.frame(c, phase))[ys, xs], 99)) for phase in (0, 24, 48, 72))
            with self.subTest(hue=hue):
                self.assertGreater((ink + .05) / (behind + .05), 4.5)

    def test_only_the_water_whitens_the_words_and_only_while_it_paints(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QWidget
        from halo.widgets import LyricCanvas
        c = controller(position=SUNG, style="ship_visual", reduced=True)
        c.generation, c.lyrics.index_at, c.pulse = 1, lambda position: 0, 0.
        c.primary = QColor("#6d6df2")
        brightest = {}
        for room in ("water", "lyrics"):
            canvas = LyricCanvas(c, "immersive")
            self.addCleanup(canvas.close)
            canvas.scene_mode = room
            canvas.resize(800, 400)
            image = QImage(800, 400, QImage.Format.Format_RGB32)
            image.fill(QColor("#000000"))
            p = QPainter(image)
            canvas.render(p, QPoint(), renderFlags=QWidget.RenderFlag.DrawChildren)
            p.end()
            brightest[room] = float(luminance(pixels(image)).max())
            self.assertIs(canvas.controller, c)
        self.assertGreater(brightest["water"], .6)
        self.assertLess(brightest["lyrics"], .35)

    def test_the_shade_has_no_edges_and_lifts_in_breaks(self):
        ys, xs = self.region()
        c = controller(artwork=COVERS["white"], position=SUNG)
        c.track.playing = False
        sung = luminance(self.frame(c, 0.))
        c.position = BREAK
        rest = luminance(self.frame(c, 0.))
        self.assertGreater(rest[ys, xs].mean(), sung[ys, xs].mean() * 1.6)
        # From one 20-pixel patch to the next, how much is taken away changes gently everywhere: no box, no band.
        patches = lambda light: light.reshape(27, 20, 48, 20).mean(axis=(1, 3))
        shade = patches(sung) / patches(rest)
        self.assertLess(np.abs(np.diff(shade, axis=0)).max(), .25)
        self.assertLess(np.abs(np.diff(shade, axis=1)).max(), .25)

    def test_dark_pictures_stay_visible_and_pale_ones_do_not_glare(self):
        dark = luminance(self.frame(controller(artwork=COVERS["black"], lyrics=""), 0.))
        self.assertGreater(np.ptp(dark), .02)
        self.assertGreater(dark.mean(), .004)
        self.assertLess(luminance(self.frame(controller(artwork=COVERS["white"], lyrics=""), 0.)).mean(), .5)

    def test_without_lyrics_or_a_player_it_still_paints(self):
        for c in (controller(lyrics=""), SimpleNamespace(
                track=Track(), primary=QColor("#b8dcd3"), secondary=QColor("#a6a4df"), halo_primary=QColor("#f28c5c"),
                halo_secondary=QColor("#4b7bd8"), reduced_motion=False, motion_time=0., position=0.)):
            self.assertGreater(np.ptp(luminance(self.frame(c, 0.))), .02)


class RendererTests(WaterCase):
    def test_numpy_takes_over_when_the_gpu_is_missing(self):
        with mock.patch.object(water, "shared_water_renderer", lambda: None):
            frame = self.frame(controller(artwork=picture("#d01818", "#1840d0")), 0.)
        self.assertEqual((tone(frame[:, :300]), tone(frame[:, -300:])), ("red", "blue"))

    def test_both_renderers_draw_the_same_water(self):
        renderer = water.shared_water_renderer()
        if not renderer.available:
            self.skipTest(f"needs a GPU ({renderer.reason})")
        c = controller(artwork=picture("#d01818", "#e8c040", "#1840d0"), position=SUNG)
        room = QRectF(0, 0, 960, 540)
        framed = Plate("framed", QImage.fromData(COVERS["busy"]), QRectF(210, 0, 540, 540), room, QColor(40, 200, 90, 60), .3, .8,
                       chosen=True)
        for phase, backdrop in ((0., False), (25., False), (60., False), (25., framed)):
            fast = self.frame(c, phase, backdrop=backdrop)
            water._ROOMS.clear()
            with mock.patch.object(water, "shared_water_renderer", lambda: None):
                slow = self.frame(c, phase, backdrop=backdrop)
            water._ROOMS.clear()
            small = lambda frame: frame.reshape(27, 20, 48, 20, 3).mean(axis=(1, 3))
            with self.subTest(phase=phase, own=bool(backdrop)):
                self.assertLess(np.abs(small(fast) - small(slow)).mean(), .03)

    def test_the_renderer_keeps_few_pictures_and_can_be_made_again(self):
        c = controller()
        for shade in range(12):
            c.track.artwork = picture(QColor.fromHsv(shade * 30, 200, 200).name())
            self.frame(c, 0.)
        renderer = water._shared
        self.assertLessEqual(len(renderer._pictures), renderer.PICTURES)
        first = self.frame(c, 0.)
        water.shutdown_water_renderer()
        self.assertEqual(len(water._ROOMS), 0)
        self.assertFalse(renderer.available)
        self.assertEqual(len(renderer._pictures), 0)
        self.assertLess(np.abs(self.frame(c, 0.) - first).mean(), .01)

    def test_the_painter_is_left_as_it_was(self):
        image = QImage(400, 300, QImage.Format.Format_ARGB32_Premultiplied)
        p = QPainter(image)
        p.translate(3, 4)
        before = p.transform()
        paint_room(p, 400, 300, controller(), "water", 0.)
        self.assertEqual(p.transform(), before)
        self.assertEqual(p.opacity(), 1.)
        self.assertFalse(p.testRenderHint(QPainter.RenderHint.SmoothPixmapTransform))
        p.end()


if __name__ == "__main__":
    unittest.main()
