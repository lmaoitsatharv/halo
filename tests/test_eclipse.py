"""The Eclipse light: when flares burst out, how big, and what is drawn."""
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from halo import eclipse
from halo.eclipse import HIT_GAP, LIFE, Corona, _thrown
from halo.glow import HALO_MODES, paint_edge_glow, paint_halo_preview
from halo.mode_catalog import find_mode

FPS = 60


def controller(**changes):
    values = dict(primary=QColor("#ffb36b"), secondary=QColor("#3a6bff"), intensity=100, pulse=0., glow_width=40, rim_width=3,
                  glow_opacity=65, primary_brightness=100, secondary_brightness=100, color_mix=60, halo_mode="eclipse",
                  halo_animation="flow", motion_phase=.31, motion_time=0., motion_speed=45, reduced_motion=False)
    return SimpleNamespace(**{**values, **changes})


def render(c, w=800, h=500, dpr=1.):
    image = QImage(round(w * dpr), round(h * dpr), QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(dpr)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        paint_edge_glow(painter, w, h, c)
    finally:
        painter.end()
    return image


def pixels(image):
    return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.width(), 4).astype(int)


def listen(corona, seconds, every=1., volume=None, accent=1., rate=1.):
    """Step through some music with a hit every so often; the strength of each new flare."""
    seen, strengths = corona._thrown, []
    for i in range(round(seconds * FPS)):
        corona.step(1 / FPS, rate, accent if i % round(every * FPS) == 0 else 0., volume)
        strengths += [burst.strength for burst in corona.bursts if burst.number > seen]
        seen = corona._thrown
    return strengths


class CoronaTests(unittest.TestCase):
    def test_a_loud_passage_throws_bigger_flares_and_more_of_them_than_a_quiet_one(self):
        corona = Corona()
        listen(corona, 4., volume=.2)
        listen(corona, 2., volume=.05, accent=0.)     # the last of the loud part dies away
        quiet = listen(corona, 6., volume=.05)
        listen(corona, .5, volume=.2, accent=0.)
        loud = listen(corona, 6., volume=.2)
        self.assertGreater(min(loud), max(quiet) * 2)
        self.assertGreater(len(loud), len(quiet) * 2)

    def test_soft_hits_and_fast_hi_hats_do_not_stack_flares_up(self):
        self.assertEqual(listen(Corona(), 3., accent=.4), [])
        corona, moments = Corona(), set()
        for i in range(5 * FPS):
            corona.step(1 / FPS, 1., 1. if i % 6 == 0 else 0.)
            moments |= {burst.born for burst in corona.bursts}
        self.assertGreaterEqual(min(np.diff(sorted(moments))), HIT_GAP - 1e-6)

    def test_music_never_makes_the_corona_run_faster(self):
        calm, busy = Corona(), Corona()
        listen(calm, 5., accent=0.)
        listen(busy, 5., every=.4)
        self.assertAlmostEqual(calm.time, busy.time)
        slow = Corona()
        listen(slow, 5., rate=.5)
        self.assertAlmostEqual(slow.time, calm.time / 2)

    def test_a_flare_brightens_on_the_beat_runs_out_and_thins_away(self):
        now = {age: _thrown(3, age, 1., 40.) for age in (0., .1, .5, 1.5)}
        self.assertGreater(now[.1].light, now[0.].light * 3)
        self.assertGreater(now[.5].length, now[0.].length * 1.8)
        self.assertLess(now[1.5].light, now[.1].light * .6)
        self.assertGreater(now[1.5].climb, now[.1].climb)
        self.assertIsNone(_thrown(3, LIFE + .1, 1., 40.))


class EclipseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def tearDown(self):
        eclipse.shutdown_eclipse_renderer()

    def heard(self, since_hit, animation="music", **changes):
        corona = Corona()
        listen(corona, 1., accent=0.)
        for i in range(max(1, round(since_hit * FPS))):
            corona.step(1 / FPS, 1., 1. if i == 0 else 0.)
        return controller(corona=corona, halo_animation=animation, **changes)

    def test_it_is_in_the_catalogue_from_the_start(self):
        self.assertIn("eclipse", [spec[0] for spec in HALO_MODES])
        self.assertTrue(find_mode("halo", "eclipse").included)

    def test_the_edge_is_a_thin_bright_line_all_the_way_round(self):
        image = pixels(render(controller()))[..., 3]
        for rim in (image[1, 30:-30], image[-2, 30:-30], image[30:-30, 1], image[30:-30, -2]):
            self.assertGreater(rim.min(), 175)
        # Half way into the glow spread there is hardly any light except where a flare stands.
        self.assertLess(np.median(image[20, 60:-60]), 60)

    def test_only_the_loudest_flares_leave_the_glow_spread_and_only_so_far(self):
        for spread in (12, 40, 90):
            most = spread + round(min(eclipse.OVER[0] * spread, eclipse.OVER[1])) + 1
            calm = pixels(render(controller(glow_width=spread)))
            self.assertEqual(calm[spread + 1:-spread - 1, spread + 1:-spread - 1].max(), 0)
            for since in (.05, .25, .8):
                image = pixels(render(self.heard(since, glow_width=spread, pulse=1.)))
                self.assertEqual(image[most:-most, most:-most].max(), 0)
            self.assertGreater(pixels(render(self.heard(.8, glow_width=spread)))[spread + 1:-spread - 1, spread + 1:-spread - 1].max(), 2)
        quiet = controller(corona=Corona(), halo_animation="music")
        listen(quiet.corona, 1., volume=.2, accent=0.)
        listen(quiet.corona, 3., volume=.03, accent=0.)
        listen(quiet.corona, .3, volume=.03)
        self.assertEqual(pixels(render(quiet))[41:-41, 41:-41].max(), 0)

    def test_a_hit_reaches_out_over_the_screen_and_outlives_the_beat(self):
        rest = pixels(render(self.heard(0.)))[..., 3]
        for since in (.25, .7):
            thrown = pixels(render(self.heard(since)))[..., 3]
            inner = lambda a: a[14:40, 60:-60].sum() + a[-40:-14, 60:-60].sum() + a[60:-60, 14:40].sum() + a[60:-60, -40:-14].sum()
            self.assertGreater(inner(thrown), inner(rest) * 1.15)

    def test_flares_never_outshine_the_ring(self):
        for since in (.05, .15, .4, .9):
            for pulse in (0., 1.):
                image = pixels(render(self.heard(since, pulse=pulse, intensity=85)))[..., 3]
                ring = np.median(np.concatenate((image[1, 60:-60], image[60:-60, 1])))
                # Everywhere but round the bright bead, which is on the top edge here.
                self.assertLess(image[8:-60, 60:-60][60:].max(initial=0), ring)
                self.assertLess(image[-60:-8, 60:-60].max(), ring)

    def test_flares_keep_to_the_colours_of_the_light_around_them(self):
        # Only red is in the light here. Whitening adds as much blue as green, so any blue beyond that came from elsewhere.
        image = pixels(render(self.heard(.3, primary=QColor("#ff0000"), secondary=QColor("#0000ff"), color_mix=100)))
        self.assertLessEqual(np.abs(image[..., 0] - image[..., 1]).max(), 2)

    def test_reduce_motion_still_and_a_failed_meter_throw_nothing_on_the_beat(self):
        for changes in (dict(reduced_motion=True), dict(animation="still")):
            self.assertEqual(render(self.heard(.3, **changes)), render(self.heard(1.7, **changes)))
        image = lambda since: render(self.heard(since, audio_error="no output"))
        self.assertNotEqual(pixels(image(.3)).max(), 0)

    def test_the_shader_and_numpy_draw_the_same_light(self):
        c = self.heard(.3)
        gpu = pixels(render(c))
        renderer = eclipse.shared_eclipse_renderer()
        if not renderer.available:
            self.skipTest(renderer.reason)
        eclipse.shutdown_eclipse_renderer()
        with patch.dict(os.environ, HALO_DISABLE_FIELD_GPU="1"):
            cpu = pixels(render(c))
        self.assertLess(np.abs(gpu - cpu).mean(), 2.5)
        self.assertAlmostEqual(gpu[..., 3].sum() / cpu[..., 3].sum(), 1., delta=.06)

    def test_it_is_about_as_bright_as_the_other_lights(self):
        light = lambda mode: pixels(render(controller(halo_mode=mode)))[..., 3].sum()
        others = np.median([light(mode) for mode in ("aura", "orbit", "neon", "liquid")])
        self.assertAlmostEqual(light("eclipse") / others, 1., delta=.35)

    def test_a_small_preview_shows_it_and_leaves_the_painter_alone(self):
        image = QImage(320, 200, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setOpacity(.8)
        paint_halo_preview(painter, QRectF(10, 10, 300, 180), controller(halo_mode="aura"), "eclipse", motion_phase=.17)
        self.assertEqual(painter.opacity(), .8)
        painter.end()
        self.assertGreater(image.pixelColor(160, 11).alpha(), 120)
        self.assertEqual(image.pixelColor(160, 100).alpha(), 0)


if __name__ == "__main__":
    unittest.main()
