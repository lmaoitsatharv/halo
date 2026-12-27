"""Equalizer: what Halo hears in each band, how the bars move, and how they are drawn."""
from types import SimpleNamespace
import unittest

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter

from halo import equalizer
from halo.audio import AudioDynamics, SPECTRUM_BANDS, SPECTRUM_RANGE
from halo.equalizer import Equalizer, EqualizerRenderer, bars, demo_bands, frame, resting
from halo.glow import HALO_MODES, paint_edge_glow
from halo.mode_catalog import BASE_MODE_KEYS


def controller(levels=None, **changes):
    values = dict(primary=QColor("#ff2d8a"), secondary=QColor("#2d6bff"), intensity=100, pulse=0., glow_width=40,
                  rim_width=3, glow_opacity=65, primary_brightness=100, secondary_brightness=100, color_mix=60,
                  halo_mode="equalizer", halo_animation="flow", motion_phase=.31, motion_time=0., motion_speed=45,
                  reduced_motion=False)
    if levels is not None:
        values["equalizer"] = SimpleNamespace(levels=levels, peaks=changes.pop("peaks", levels))
    values.update(changes)
    return SimpleNamespace(**values)


def render(c, w=640, h=420, dpr=1.):
    image = QImage(round(w * dpr), round(h * dpr), QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(dpr)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        paint_edge_glow(painter, w, h, c)
    finally:
        painter.end()
    return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.width(), 4).astype(np.float32)


def hear(samples, rate=48000):
    detector = AudioDynamics(rate)
    for start in range(0, len(samples) - 1023, 1024):
        detector.process(samples[start:start + 1024])
    return detector.spectrum.levels


def only(band, value=1.):
    levels = np.zeros(SPECTRUM_BANDS)
    levels[band] = value
    return levels


class ListeningTests(unittest.TestCase):
    def test_a_note_lights_its_own_band(self):
        t = np.arange(48000) / 48000
        edges = np.geomspace(*SPECTRUM_RANGE, SPECTRUM_BANDS + 1)
        for pitch in (110., 440., 2000., 9000.):
            with self.subTest(pitch=pitch):
                levels = hear(.2 * np.sin(2 * np.pi * pitch * t))
                self.assertLessEqual(abs(int(levels.argmax()) - int(np.searchsorted(edges, pitch) - 1)), 1)
                self.assertGreater(levels.max(), .9)
                # Everything an octave away stays dark.
                away = 12
                self.assertLess(np.delete(levels, slice(max(0, levels.argmax() - away), levels.argmax() + away)).max(), .3)

    def test_quiet_and_loud_playback_look_the_same(self):
        noise = np.random.default_rng(3).normal(0, .1, 48000)
        self.assertTrue(np.allclose(hear(noise), hear(noise * .02), atol=.01))

    def test_silence_is_dark(self):
        self.assertEqual(hear(np.zeros(8192)).max(), 0.)
        self.assertEqual(hear(np.r_[np.random.default_rng(3).normal(0, .1, 9000), np.zeros(48000)]).max(), 0.)


class MovementTests(unittest.TestCase):
    def test_bars_jump_and_fall_back_and_leave_their_peak_behind(self):
        meter = Equalizer()
        for _ in range(120):
            meter.step(1 / 60, 1., np.zeros(SPECTRUM_BANDS))
        self.assertLess(meter.levels.max(), .01)
        for _ in range(5):
            meter.step(1 / 60, 1., only(10))
        self.assertGreater(meter.levels[10], .95)
        for _ in range(15):
            meter.step(1 / 60, 1., np.zeros(SPECTRUM_BANDS))
        self.assertLess(meter.levels[10], .8)
        self.assertGreater(meter.peaks[10], .95)
        for _ in range(120):
            meter.step(1 / 60, 1., np.zeros(SPECTRUM_BANDS))
        self.assertLess(meter.peaks[10], .02)

    def test_the_fall_does_not_depend_on_the_frame_rate(self):
        falls = []
        for rate in (30, 144):
            meter = Equalizer()
            meter.levels, meter.peaks = np.ones(SPECTRUM_BANDS), np.ones(SPECTRUM_BANDS)
            for _ in range(round(rate * .2)):
                meter.step(1 / rate, 1., np.zeros(SPECTRUM_BANDS))
            falls.append(meter.levels[0])
        self.assertLess(abs(falls[0] - falls[1]), .05)

    def test_without_sound_the_bars_rest_in_slow_swells(self):
        moments = np.array([resting(t / 10) for t in range(400)])
        self.assertGreater(moments.min(), .05)
        self.assertLess(moments.max(), .9)
        self.assertLess(np.abs(np.diff(moments, axis=0)).max(), .15)
        demo = np.array([demo_bands(t / 30, t % 15 < 2) for t in range(300)])
        self.assertTrue(((demo >= 0.) & (demo <= 1.)).all())


class DrawingTests(unittest.TestCase):
    def test_it_is_in_the_list_and_included(self):
        self.assertIn("equalizer", [mode[0] for mode in HALO_MODES])
        self.assertIn("equalizer", BASE_MODE_KEYS["halo"])

    def test_bass_stands_at_the_bottom_and_treble_at_the_top_on_both_sides(self):
        low, high = (render(controller(levels))[..., 3] for levels in
                     (np.r_[np.ones(20), np.zeros(SPECTRUM_BANDS - 20)], np.r_[np.zeros(SPECTRUM_BANDS - 20), np.ones(20)]))
        inner = slice(14, 34)
        top, bottom = (lambda image: image[inner, 250:390].mean()), (lambda image: image[::-1][inner, 250:390].mean())
        self.assertGreater(bottom(low), top(low) * 4)
        self.assertGreater(top(high), bottom(high) * 4)
        for image in (low, high):
            self.assertLess(np.abs(image - image[:, ::-1]).max(), 6)

    def test_a_taller_level_reaches_further_and_never_past_the_glow_spread(self):
        reaches = []
        for level in (0., .3, .6, 1.):
            image = render(controller(np.full(SPECTRUM_BANDS, level)))[..., 3]
            column = image[:60, 320]
            reaches.append(int(np.flatnonzero(column > 120).max()))
            self.assertEqual(column[41:].max(), 0)
        self.assertEqual(reaches, sorted(reaches))
        self.assertGreater(reaches[-1], reaches[0] + 20)

    def test_the_peak_floats_above_its_bar(self):
        image = render(controller(np.full(SPECTRUM_BANDS, .2), peaks=np.full(SPECTRUM_BANDS, .95)))
        column = image[:40, 320]
        cap = int(column[16:, 3].argmax()) + 16
        self.assertGreater(column[cap, 3], 200)
        self.assertLess(column[14:cap - 4, 3].min(), 90)
        self.assertGreater(column[cap, 0], column[cap, 2])      # in the second colour: more blue than red

    def test_colour_share_ends_keep_one_colour(self):
        full = np.ones(SPECTRUM_BANDS)
        for share, strong, weak in ((100, 2, 0), (0, 0, 2)):
            image = render(controller(full, color_mix=share))
            self.assertGreater(image[:40, :, strong].sum(), image[:40, :, weak].sum() * 1.2)

    def test_screens_of_any_shape_draw_evenly_spaced_bars(self):
        for w, h, band in ((640., 420., 40.), (3440., 1440., 40.), (1080., 1920., 90.), (7680., 4320., 20.), (150., 90., 18.), (60., 40., 40.)):
            with self.subTest(size=(w, h), band=band):
                radius, half, count, pitch = frame(w, h, band)
                self.assertLessEqual(count, equalizer.TABLE - 2)
                self.assertLessEqual(radius, min(w, h) / 2)
                self.assertAlmostEqual(pitch * count, half)
                table = bars(np.ones(SPECTRUM_BANDS), np.ones(SPECTRUM_BANDS), count)
                self.assertGreater(table[:, 0].min(), .5)
        self.assertGreater(render(controller(np.ones(SPECTRUM_BANDS), glow_width=18), 150, 90).max(), 200)

    def test_gpu_and_numpy_paths_match(self):
        from PySide6.QtWidgets import QApplication
        self.app = QApplication.instance() or QApplication([])
        renderer = EqualizerRenderer()
        self.addCleanup(renderer.close)
        if not renderer.available:
            self.skipTest(f"No OpenGL light renderer on this PC: {renderer.reason}")
        for changes in (dict(), dict(color_mix=100), dict(color_mix=0), dict(glow_width=70, rim_width=8, glow_opacity=20)):
            with self.subTest(**changes):
                levels = resting(3.)
                light = equalizer.light_of(640., 420., controller(levels, peaks=levels + .2, **changes), .31, .75)
                sx, sy, blocks = equalizer.strip_layout(640., 420., light["band"], 1.)
                gpu = [np.array(pixels, copy=True) for _, pixels in renderer.render(light, sx, sy, blocks)]
                for fast, (_, _, slow) in zip(gpu, equalizer._cpu_images(light, 1.)):
                    difference = np.abs(fast.astype(np.int16) - slow.astype(np.int16))
                    self.assertLessEqual(np.percentile(difference, 99), 3)
                    self.assertLessEqual(difference.max(), 60)


class ControllerTests(unittest.TestCase):
    def test_the_bars_follow_what_halo_hears_and_hold_when_the_song_pauses(self):
        from pathlib import Path
        import tempfile
        from unittest.mock import patch
        from PySide6.QtCore import QSettings
        from PySide6.QtWidgets import QApplication
        from halo.app import Controller
        from halo.models import Track
        self.app = QApplication.instance() or QApplication([])
        scratch = Path(__file__).resolve().parents[1] / ".cache"
        scratch.mkdir(exist_ok=True)
        temp = tempfile.TemporaryDirectory(prefix="halo-equalizer-", dir=scratch)
        self.addCleanup(temp.cleanup)
        now = [500.]
        clock = patch("halo.app.time", SimpleNamespace(monotonic=lambda: now[0]))
        clock.start()
        self.addCleanup(clock.stop)
        c = Controller(QSettings(str(Path(temp.name) / "settings.ini"), QSettings.Format.IniFormat), offline=True)
        c.timer.stop()
        self.addCleanup(lambda: (c.close(), c.audio.thread.join(1)))
        c.requestLyrics.disconnect(c.lyrics_worker.fetch)
        c.audio.stop_event.set()        # the sound here is the test's own
        c.audio.thread.join(2)

        def run(seconds, bands):
            for _ in range(round(seconds * 60)):
                now[0] += 1 / 60
                c.audio.bands = bands
                c.tick()
        c.set("halo_mode", "equalizer")     # choosing it is enough to have it listen
        self.assertEqual((c.reactive, c.halo_animation), (True, "momentum"))
        c.accept_track(Track("Song", "Artist", "Album", 200, 30, True, True, observed_at=now[0]))
        run(1.5, only(20))
        self.assertGreater(c.equalizer.levels[20], .95)
        self.assertLess(c.equalizer.levels[60], .01)
        c.accept_track(Track("Song", "Artist", "Album", 200, 32, False, True, observed_at=now[0]))
        held = c.equalizer.levels.copy()
        run(.5, None)
        self.assertTrue((c.equalizer.levels == held).all())
        c.set("reactive", False)
        c.accept_track(Track("Song", "Artist", "Album", 200, 33, True, True, observed_at=now[0]))
        run(2., only(20))
        self.assertGreater(c.equalizer.levels[60], .05)
        self.assertFalse(c.reactive)        # switched off by hand, it stays off
        c.set("halo_mode", "orbit")
        c.set("halo_mode", "equalizer")
        c.set("halo_mode", "orbit")
        self.assertEqual((c.reactive, c.halo_animation), (False, "flow"))
        c.set("halo_animation", "music")
        c.set("halo_mode", "equalizer")
        c.set("halo_mode", "orbit")
        self.assertEqual(c.halo_animation, "music")


if __name__ == "__main__":
    unittest.main()
