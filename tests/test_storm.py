"""The Storm light: when it flashes, when a bolt strikes, and what is drawn."""
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from halo import storm
from halo.glow import HALO_MODES, paint_edge_glow, paint_halo_preview
from halo.mode_catalog import BASE_MODE_KEYS, find_mode
from halo.storm import BOLT_GAP, BOLT_SECONDS, FLASH_GAP, FLASHES, KICK_GAP, REACH, UNIT, Weather, bolt_glow, bolt_light, bolt_lines

FPS = 60


def controller(**changes):
    values = dict(primary=QColor("#d94c84"), secondary=QColor("#4c72d9"), intensity=62, pulse=0., glow_width=40, rim_width=3,
                  glow_opacity=65, primary_brightness=100, secondary_brightness=100, color_mix=60, halo_mode="storm",
                  halo_animation="music", motion_phase=.31, motion_time=0., motion_speed=45, reduced_motion=False)
    return SimpleNamespace(**{**values, **changes})


def render(c, w=960, h=540, dpr=1., back=Qt.GlobalColor.transparent):
    image = QImage(round(w * dpr), round(h * dpr), QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(dpr)
    image.fill(back)
    painter = QPainter(image)
    try:
        paint_edge_glow(painter, w, h, c)
    finally:
        painter.end()
    return image


def pixels(image):
    return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.width(), 4).astype(int)


def listen(weather, seconds, every=.5, loud=lambda beat: .3, accent=1.):
    """Step through music with a hit every so often, `loud(beat)` loud; when each flash and each bolt came."""
    flashes, bolts = [], []
    for i in range(round(seconds * FPS)):
        beat, since = divmod(i / FPS + 1e-6, every)
        count, bolted = weather._count, weather.bolted
        weather.step(1 / FPS, 1., accent * np.exp(-since / .08), loud(int(beat)) * np.exp(-since / .1))
        flashes += [weather.now] * (weather._count - count)
        bolts += [weather.now] * (weather.bolted - bolted)
    return flashes, bolts


def struck(age=.02, **changes):
    """A controller some seconds after a bolt struck."""
    weather = Weather()
    listen(weather, 4., loud=lambda beat: .1, accent=0.)
    weather.step(1 / FPS, 1., 1., .3)
    for _ in range(round(age * FPS)):
        weather.step(1 / FPS, 1., 0., 0.)
    return controller(weather=weather, **changes)


class WeatherTests(unittest.TestCase):
    def test_every_beat_flashes_and_only_the_biggest_strike(self):
        # Every eighth beat is the loud one of its phrase.
        weather = Weather()
        flashes, bolts = listen(weather, 24., loud=lambda beat: .4 if beat % 8 == 0 else .25)
        self.assertGreater(len(flashes), 44)
        self.assertEqual([round(when / .5) % 8 for when in bolts], [0] * len(bolts))
        self.assertGreaterEqual(len(bolts), 5)
        self.assertGreaterEqual(min(np.diff(bolts)), BOLT_GAP)

    def test_a_hit_the_meter_hears_in_pieces_still_strikes(self):
        weather = Weather()
        listen(weather, 5., loud=lambda beat: .4)
        listen(weather, 4., accent=0.)
        before = weather.bolted
        weather.step(1 / FPS, 1., .8, .25)
        self.assertEqual(weather.bolted, before)
        dim = weather.flashes[-1].light
        weather.step(1 / FPS, 1., 1., .4)
        self.assertEqual(weather.bolted, before + 1)
        self.assertGreater(weather.flashes[-1].light, dim)

    def test_flashes_stay_under_three_a_second_and_hi_hats_do_not_hide_the_kick(self):
        flashes, _ = listen(Weather(), 10., every=.11)
        self.assertGreaterEqual(min(np.diff(flashes)), FLASH_GAP - 1e-6)
        # A soft hat just before each kick: the kick still flashes, and nothing comes closer than KICK_GAP.
        weather, kicks = Weather(), 0
        listen(weather, 2.)
        for beat in range(12):
            for i in range(30):
                accent, volume = (1., .3) if i == 15 else (.7, .12) if i == 0 else (0., .02)
                count = weather._count
                weather.step(1 / FPS, 1., accent, volume)
                kicks += i == 15 and weather._count > count
        self.assertEqual(kicks, 12)
        self.assertLess(KICK_GAP, .25)

    def test_soft_music_and_silence_stay_dark(self):
        weather = Weather()
        listen(weather, 4., loud=lambda beat: .4)
        self.assertEqual(listen(weather, 3., loud=lambda beat: .05), ([], []))
        self.assertEqual(listen(weather, 3., accent=.4), ([], []))

    def test_without_music_it_keeps_its_own_time(self):
        weather, seen = Weather(), []
        for _ in range(60 * FPS):
            count = weather._count, weather.bolted
            weather.step(1 / FPS, 1., heard=False)
            seen.append((weather._count > count[0], weather.bolted > count[1]))
        flashes, bolts = np.array(seen).sum(0)
        self.assertTrue(18 <= flashes <= 40, flashes)
        self.assertTrue(3 <= bolts <= 7, bolts)

    def test_music_never_makes_the_clouds_run_faster(self):
        calm, busy = Weather(), Weather()
        listen(calm, 5., accent=0.)
        listen(busy, 5., every=.4)
        self.assertAlmostEqual(calm.time, busy.time)

    def test_a_pause_lets_the_lightning_die_away(self):
        weather = struck().weather
        clock = weather.time
        for _ in range(2 * FPS):
            weather.step(1 / FPS, 0.)
        self.assertEqual((len(weather.bolts), len(weather.flashes), weather.time), (0, 0, clock))

    def test_the_channel_flickers_but_the_cloud_only_dips(self):
        ages = np.arange(0., BOLT_SECONDS, 1 / FPS)
        for number in range(1, 9):
            channel = np.array([bolt_light(age, number) for age in ages])
            cloud = np.array([bolt_glow(age, number) for age in ages])
            rises = lambda a, least: int(((np.diff(a) > least) & (np.r_[1., np.diff(a)[:-1]] <= least)).sum())
            self.assertGreaterEqual(rises(channel, .1), 2)
            self.assertLess(np.maximum(np.diff(cloud), 0.).max(), .5)
            self.assertLess(channel[-1], .02)

    def test_a_bolt_keeps_to_one_side_and_starts_inside_the_cloud(self):
        for number in range(1, 40):
            main = np.array(bolt_lines(number, 1536., 864., .8)[0][0])
            self.assertLess(main[0, 1], 30.)
            down = main[-1, 1] > 864 * .4
            if down:        # the ones that run along under the cloud may reach further in
                self.assertTrue((main[:, 0] < 1536 * .42).all() or (main[:, 0] > 1536 * .58).all())
            self.assertLess(main[:, 1].max(), 864.)


class StormTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def tearDown(self):
        storm.shutdown_storm_renderer()

    def test_it_is_in_the_catalogue_from_the_start(self):
        self.assertIn("storm", [spec[0] for spec in HALO_MODES])
        self.assertIn("storm", BASE_MODE_KEYS["halo"])
        self.assertTrue(find_mode("halo", "storm").included)

    def test_the_clouds_keep_to_the_edge(self):
        # They stand deeper than the glow spread, but never past their own reach or over the middle.
        for spread in (12, 40, 160):
            image = pixels(render(controller(glow_width=spread, weather=Weather())))[..., 3]
            most = int(min(REACH * spread * UNIT, .36 * 540)) + 2
            self.assertEqual(image[most:-most, most:-most].max(), 0)
            self.assertGreater(image[1, 30:-30].mean(), 200)

    def test_a_flash_lights_the_cloud_and_dies_away(self):
        light = lambda age: pixels(render(struck(age)))[..., :3].sum()
        self.assertGreater(light(.02), light(2.) * 1.5)
        self.assertGreater(light(.02), light(.35))

    def test_a_bolt_can_be_seen_on_black_and_on_white(self):
        c = struck()
        points = np.array(bolt_lines(c.weather.bolts[-1].number, 960., 540., 40 * UNIT)[0][0])
        x, y = points[len(points) * 3 // 4].astype(int)
        for back in ("#000000", "#ffffff"):
            image = pixels(render(c, back=QColor(back)))[..., :3].mean(2)
            patch_ = image[y - 6:y + 7, x - 6:x + 7]
            self.assertGreater(patch_.max() - patch_.min(), 60, back)

    def test_the_next_bolt_is_drawn_before_it_strikes(self):
        c = controller(weather=Weather())
        storm.bolt_art.cache_clear()
        render(c)
        drawn = storm.bolt_art.cache_info().misses
        c.weather._strike()
        c.weather.step(1 / FPS)
        render(c)
        self.assertEqual((drawn, storm.bolt_art.cache_info().misses), (1, 1))

    def test_a_grey_cover_makes_a_silver_storm_and_black_none(self):
        image = pixels(render(struck(primary=QColor("#777777"), secondary=QColor("#dddddd"))))
        self.assertLessEqual((image[..., :3].max(2) - image[..., :3].min(2)).max(), 2)
        self.assertEqual(pixels(render(struck(primary=QColor("#000000"), secondary=QColor("#000000")))).max(), 0)

    def test_reduce_motion_and_still_show_no_lightning(self):
        for changes in (dict(reduced_motion=True), dict(halo_animation="still")):
            self.assertEqual(render(struck(**changes)), render(struck(1.5, **changes)))
            image = pixels(render(struck(**changes)))
            self.assertEqual(image[200:-200, 200:-200].max(), 0)

    def test_the_shader_never_gets_more_flashes_than_it_has_room_for(self):
        weather = Weather()
        for i in range(12 * FPS):
            weather.step(1 / FPS, 1., 1. if i % 22 == 0 else 0., .3 if i % 22 == 0 else .01)
            light = storm._light(1536., 864., controller(weather=weather), 0., 0., True, .62)
            self.assertLessEqual(len(light["flashes"]), FLASHES)

    def test_numpy_draws_about_the_same_storm(self):
        c = struck()
        gpu = pixels(render(c))
        renderer = storm.shared_storm_renderer()
        if not renderer.available:
            self.skipTest(renderer.reason)
        storm.shutdown_storm_renderer()
        with patch.dict(os.environ, HALO_DISABLE_FIELD_GPU="1"):
            cpu = pixels(render(c))
        for channel in (3, 0):
            self.assertAlmostEqual(gpu[..., channel].sum() / cpu[..., channel].sum(), 1., delta=.3)

    def test_a_small_preview_shows_it_and_leaves_the_painter_alone(self):
        image = QImage(320, 200, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setOpacity(.8)
        paint_halo_preview(painter, QRectF(10, 10, 300, 180), controller(halo_mode="aura", halo_animation="flow"), "storm", motion_phase=.17)
        self.assertEqual(painter.opacity(), .8)
        painter.end()
        self.assertGreater(image.pixelColor(160, 11).alpha(), 60)
        self.assertEqual(image.pixelColor(160, 100).alpha(), 0)


if __name__ == "__main__":
    unittest.main()
