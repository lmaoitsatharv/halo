"""Orbit: two lights that circle the screen, and stay easy to tell from Aura's even wash."""
from types import SimpleNamespace
import unittest

import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from halo import orbit
from halo.glow import HALO_MODES, paint_edge_glow, paint_halo_preview

W, H = 800, 500


def controller(mode="orbit", **changes):
    values = dict(primary=QColor("#ff2020"), secondary=QColor("#2020ff"), intensity=100, pulse=0., glow_width=48,
                  rim_width=3, glow_opacity=65, primary_brightness=100, secondary_brightness=100, color_mix=60,
                  halo_mode=mode, halo_animation="flow", motion_phase=0., motion_time=0., motion_speed=45,
                  reduced_motion=False, surge=0.)
    values.update(changes)
    return SimpleNamespace(**values)


def render(c, w=W, h=H, dpr=1.):
    image = QImage(round(w * dpr), round(h * dpr), QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(dpr)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    try:
        paint_edge_glow(painter, w, h, c)
    finally:
        painter.end()
    return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.width(), 4).astype(np.float32).copy()


def round_the_rim(frame, depth):
    """Pixels at one depth, clockwise from the top left, away from the corners."""
    h, w = frame.shape[:2]
    return np.concatenate((frame[depth, 60:w - 60], frame[60:h - 60, w - 1 - depth], frame[h - 1 - depth, 60:w - 60][::-1],
                           frame[60:h - 60, depth][::-1]))


class OrbitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_lights_keep_going_round_and_never_meet(self):
        laps = np.arange(200) / 200
        where = np.unwrap(np.array([orbit.place(lap)[0] for lap in laps]), period=1.)
        steps = np.diff(where)
        self.assertGreater(steps.min(), 0.)
        self.assertAlmostEqual(where[-1] + steps[-1] - where[0], 1., delta=.01)
        apart = [abs((orbit.place(lap)[0] - orbit.place(lap + .5)[0] + .5) % 1. - .5) for lap in laps]
        self.assertGreater(min(apart), .33)

    def test_a_light_is_largest_and_fastest_at_the_bottom(self):
        (bottom, near), (top, far) = orbit.place(0.), orbit.place(.5)
        self.assertAlmostEqual(bottom, 0.)
        self.assertAlmostEqual(top, .5)
        self.assertEqual(near, 1.)
        self.assertLess(far, .75)
        self.assertGreater((orbit.place(.01)[0] - bottom) / (orbit.place(.51)[0] - top), 1.8)
        frame = render(controller(motion_phase=-orbit.START))      # the first light at the bottom, the second at the top
        middle, deep = W // 2, 20
        self.assertGreater(frame[H - 1 - deep, middle, 2], frame[deep, middle, 0] * 1.5)
        self.assertGreater(frame[H - 2, middle, 2], frame[H - 2, middle, 0] * 2)
        self.assertGreater(frame[1, middle, 0], frame[1, middle, 2] * 2)

    def test_one_colour_songs_still_tell_orbit_from_aura(self):
        # With both colours alike only shape and movement are left to tell them apart.
        same = dict(primary=QColor("#e07030"), secondary=QColor("#e07030"))
        aura = round_the_rim(render(controller("aura", **same)), 10)[:, 3]
        self.assertLess(aura.max() - aura.min(), 12)
        for phase in (0., .15, .3, .45, .6, .75, .9):
            with self.subTest(phase=phase):
                glow = round_the_rim(render(controller(motion_phase=phase, **same)), 10)[:, 3]
                self.assertGreater(np.percentile(glow, 95), np.percentile(glow, 25) * 3)

    def test_a_thin_line_joins_the_lights_all_the_way_round(self):
        for phase in (0., .3, .6):
            line = round_the_rim(render(controller(motion_phase=phase)), 0)[:, 3]
            self.assertGreater(line.min(), 60)

    def test_the_whole_light_stays_as_bright_all_the_way_round(self):
        same = dict(primary=QColor("#ffffff"), secondary=QColor("#ffffff"))
        totals = [render(controller(motion_phase=i / 12, **same))[..., 3].sum() for i in range(12)]
        self.assertLess(max(totals) / min(totals), 1.08)

    def test_colour_mix_sizes_the_lights_and_its_ends_keep_one_colour(self):
        def share(mix):
            frame = render(controller(color_mix=mix, motion_phase=.2))
            return frame[..., 2].sum() / frame[..., 0].sum()
        self.assertGreater(share(80), share(50) * 1.8)
        self.assertGreater(share(50), share(20) * 1.8)
        for mix, channel in ((0, 0), (100, 2)):
            frame = render(controller(color_mix=mix, primary=QColor("#ff0000"), secondary=QColor("#0000ff")))
            self.assertGreater(frame[..., channel].max(), 200)
            # Only the whitest part of a light has any of the other channel.
            self.assertLess(frame[..., 2 - channel].max(), frame[..., channel].max() * .4)

    def test_corners_join_without_a_step(self):
        for dpr in (1., 1.25, 2.):
            frame = render(controller(motion_phase=.05), dpr=dpr)
            for line in (frame[round(2 * dpr)], frame[-1 - round(2 * dpr)], frame[:, round(2 * dpr)], frame[:, -1 - round(2 * dpr)]):
                inside = line[round(17 * dpr):-round(17 * dpr), 3]      # past the rounded corner itself
                self.assertLess(np.abs(np.diff(inside)).max(), 14)

    def test_preview_draws_inside_its_card(self):
        image = QImage(320, 200, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        paint_halo_preview(painter, QRectF(10, 10, 300, 180), controller("aura"), "orbit", motion_phase=.17)
        painter.end()
        alpha = np.frombuffer(image.constBits(), np.uint8).reshape(200, 320, 4)[..., 3]
        self.assertGreater(alpha[10:190, 10:310].max(), 150)
        self.assertEqual(int(alpha[:10].max()) + int(alpha[190:].max()) + int(alpha[:, :10].max()) + int(alpha[:, 310:].max()), 0)

    def test_its_modes_card_does_not_look_like_auras(self):
        def card(mode):
            # As the Modes page draws it: a 1000 by 625 scene shrunk to a card.
            image = QImage(310, 194, QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(Qt.GlobalColor.transparent)
            painter = QPainter(image)
            painter.scale(.31, .31)
            same = QColor("#e07030")
            paint_halo_preview(painter, QRectF(0, 0, 1000, 625), controller(primary=same, secondary=same), mode, motion_phase=.36)
            painter.end()
            frame = np.frombuffer(image.constBits(), np.uint8).reshape(194, 310, 4).astype(np.float32)
            return round_the_rim(frame, 4)[:, 3]
        aura, own = card("aura"), card("orbit")
        self.assertGreater(np.percentile(own, 98), aura.max() * 2)
        self.assertLess(np.percentile(own, 20), np.percentile(own, 98) * .2)

    def test_it_is_still_the_second_light(self):
        self.assertEqual(HALO_MODES[1][:2], ("orbit", "Orbit"))

    def test_gpu_and_numpy_draw_the_same_light(self):
        renderer = orbit.OrbitRenderer()
        self.addCleanup(renderer.close)
        if not renderer.available:
            self.skipTest(f"No OpenGL light renderer on this PC: {renderer.reason}")
        for phase in (0., .4, .7):
            light = dict(w=640., h=420., band=44., a=np.array((1., .2, .4), np.float32), b=np.array((.2, .4, .9), np.float32),
                         strength=.8, rim=3., opacity=.65, around=orbit._around(640., 420., phase, .6))
            sx, sy, blocks = orbit.strip_layout(640., 420., 44., 1.)
            gpu = [np.array(pixels, copy=True) for _, pixels in renderer.render(light, sx, sy, blocks)]
            for fast, (_, _, slow) in zip(gpu, orbit._cpu_images(light, 1.)):
                difference = np.abs(fast.astype(np.int16) - slow.astype(np.int16))
                self.assertLessEqual(np.percentile(difference, 99), 3)
                self.assertLessEqual(difference.max(), 40)


if __name__ == "__main__":
    unittest.main()
