"""The Fireflies light: how the swarm wanders, gathers and flashes, and what it draws."""
from types import SimpleNamespace
import unittest

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter

from halo.fireflies import (BURST, HIT_GAP, OWN_CYCLE, WANDER, Swarm, _perimeter, _place, fireflies, firefly_rate,
                            own_time, swarm_of)
from halo.glow import HALO_MODES, paint_edge_glow
from halo.mode_catalog import find_mode
from qt_support import channels_over_alpha

W, H, BAND = 1920., 1080., 40.
FPS = 60


def play(swarm, seconds, beat_every=None, rate=1.):
    """Step a swarm through some music; every frame's (along, depth, radius, level, flash) and gathering."""
    frames, gathered = [], []
    for i in range(round(seconds * FPS)):
        hit = beat_every is not None and i % round(beat_every * FPS) == 0
        swarm.step(1 / FPS, rate, 1. if hit else 0.)
        frames.append(fireflies(W, H, BAND, swarm.time, swarm.gather, tuple(swarm.flashes)))
        gathered.append(swarm.gather)
    return [np.array(part) for part in zip(*frames)], np.array(gathered)


def crowding(along):
    """How bunched they are: the mean distance to the third nearest neighbour, smaller when gathered."""
    _, length = _perimeter(W, H)
    apart = np.abs(along[:, None] - along[None, :])
    return np.sort(np.minimum(apart, length - apart), axis=1)[:, 3].mean()


def controller(**changes):
    values = dict(primary=QColor("#ffb347"), secondary=QColor("#3a6bff"), intensity=100, pulse=0., glow_width=40, rim_width=3,
                  glow_opacity=65, primary_brightness=100, secondary_brightness=100, color_mix=60, halo_mode="fireflies",
                  halo_animation="flow", motion_time=1., motion_speed=45, reduced_motion=False)
    return SimpleNamespace(**{**values, **changes})


def render(c, w=960, h=600, dpr=1.):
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


class SwarmTests(unittest.TestCase):
    def test_beats_draw_them_together_and_then_they_part_again(self):
        swarm = Swarm()
        (along, *_), gathered = play(swarm, (BURST + WANDER) * .6, beat_every=.6)
        together, apart = round(BURST * .6 * FPS) - 1, len(along) - 1
        self.assertGreater(gathered[together], .9)
        self.assertLess(gathered[apart], .15)
        self.assertLess(crowding(along[together]), .6 * crowding(along[0]))
        self.assertGreater(crowding(along[apart]), .75 * crowding(along[0]))

    def test_gathered_they_flash_as_one_on_the_beat(self):
        swarm = Swarm()
        (*_, level, flash), _ = play(swarm, 4.3, beat_every=.8)
        beat = round(4. * FPS)
        self.assertGreater(np.median(flash[beat + 9]), .7)          # within 150 ms of the beat
        self.assertGreater(level[beat + 9].mean(), 2. * level[beat - 1].mean())

    def test_apart_only_some_answer_each_beat(self):
        swarm = Swarm()
        (*_, flash), _ = play(swarm, (BURST + WANDER) * .6 - .3, beat_every=.6)
        last = round((BURST + WANDER - 1) * .6 * FPS)
        answered = (flash[last + 9] > .3).mean()
        self.assertGreater(answered, .1)
        self.assertLess(answered, .7)

    def test_they_never_flash_faster_than_is_comfortable(self):
        swarm = Swarm()
        for i in range(10 * FPS):
            swarm.step(1 / FPS, 1., 1. if i % 6 == 0 else 0.)
        self.assertLessEqual(swarm._beats, 10 / HIT_GAP)
        self.assertGreater(HIT_GAP, 1 / 3)

    def test_nothing_jumps(self):
        swarm = Swarm()
        (along, depth, _, level, _), _ = play(swarm, 24., beat_every=.6)
        x, y = zip(*(_place(a, d, W, H) for a, d in zip(along, depth)))
        moved = np.hypot(np.diff(np.array(x), axis=0), np.diff(np.array(y), axis=0))
        self.assertLess(moved.max() * FPS, 420)                     # pixels a second, at the height of a gathering
        self.assertLess(np.median(moved) * FPS, 60)                 # and usually an idle drift
        self.assertLess(np.abs(np.diff(level, axis=0)).max(), .45)  # a flash swells over a few frames

    def test_a_busy_song_never_makes_them_fly_faster(self):
        calm, busy = Swarm(), Swarm()
        play(calm, 3.), play(busy, 3., beat_every=.4)
        self.assertAlmostEqual(calm.time, busy.time)

    def test_they_let_go_when_the_music_stops_beating(self):
        swarm = Swarm()
        play(swarm, 3., beat_every=.6)
        self.assertGreater(swarm.gather, .8)
        play(swarm, 12.)
        self.assertLess(swarm.gather, .05)
        self.assertEqual(len(swarm.flashes), 0)

    def test_without_music_they_still_gather_now_and_then(self):
        times = np.arange(0., 3 * OWN_CYCLE, 1 / FPS)
        gather = np.array([own_time(t)[0] for t in times])
        self.assertGreater(gather.max(), .95)
        self.assertGreater((gather < .02).mean(), .25)
        self.assertLess(np.abs(np.diff(gather)).max(), .02)

    def test_which_rhythm_they_follow(self):
        swarm = Swarm()
        swarm.step(.01, 1., 1.)
        c = controller(halo_animation="music", swarm=swarm, audio_error="")
        self.assertEqual(len(swarm_of(c, 0.)[2]), 1)
        c.audio_error = "no output"
        self.assertEqual(swarm_of(c, 0.), (swarm.time, *own_time(swarm.time)))
        c.audio_error, c.reduced_motion = "", True
        self.assertEqual(swarm_of(c, .25)[0], swarm_of(controller(halo_animation="still"), .25)[0])
        self.assertEqual(firefly_rate(controller(halo_animation="still")), 0.)
        self.assertAlmostEqual(firefly_rate(controller(halo_animation="idle", motion_speed=90)), .36)

    def test_every_light_stays_inside_the_glow_spread(self):
        for gather in (0., .5, 1.):
            for time in (0., 40., 3600.):
                along, depth, radius, level, _ = fireflies(W, H, BAND, time, gather, own_time(6.1)[1], 12.)
                self.assertLessEqual((depth + radius).max(), BAND + 1e-6)
                self.assertGreaterEqual(depth.min(), 0.)
                self.assertTrue(((level >= 0) & (level <= 1)).all())

    def test_the_path_round_a_corner_is_unbroken(self):
        _, length = _perimeter(W, H)
        along = np.linspace(0., length, 20000)
        for depth in (2., 16., 36.):
            x, y = _place(along, np.full_like(along, depth), W, H)
            self.assertLess(np.hypot(np.diff(x), np.diff(y)).max(), 1.)


class FireflyPictureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def test_it_is_in_the_lights_included_with_halo(self):
        self.assertIn("fireflies", [key for key, _, _ in HALO_MODES])
        self.assertTrue(find_mode("halo", "fireflies").included)

    def test_the_middle_of_the_screen_stays_clear(self):
        for dpr in (1., 1.25, 2.):
            for time in (1., 7.87):
                image = render(controller(motion_time=time), dpr=dpr)
                edge = int(np.ceil(41 * dpr))
                self.assertFalse(pixels(image)[edge:-edge, edge:-edge].any())
                self.assertEqual(channels_over_alpha(image), 0)

    def test_a_flash_lights_the_edge(self):
        swarm = Swarm()
        for i in range(3 * FPS):
            swarm.step(1 / FPS, 1., 1. if i % 48 == 0 else 0.)
        before = pixels(render(controller(halo_animation="music", swarm=swarm)))[..., 3].sum()
        for i in range(FPS):
            swarm.step(1 / FPS, 1., 1. if i == 0 else 0.)
            if i == 8:
                break
        lit = pixels(render(controller(halo_animation="music", swarm=swarm, pulse=1.)))[..., 3].sum()
        self.assertGreater(lit, 1.8 * before)

    def test_colours_come_from_the_song(self):
        blue = pixels(render(controller(primary=QColor("#0000ff"), color_mix=100)))
        self.assertGreater(blue[..., 0].sum(), 20 * blue[..., 2].sum() * .5)
        self.assertFalse(pixels(render(controller(primary=QColor("#000000"), secondary=QColor("#000000")))).any())
        self.assertLess(pixels(render(controller(primary_brightness=20, secondary_brightness=20)))[..., 3].sum(),
                        .35 * pixels(render(controller()))[..., 3].sum())

    def test_a_paused_song_holds_its_frame(self):
        swarm = Swarm()
        play(swarm, 1.5, beat_every=.5)
        c = controller(halo_animation="music", swarm=swarm)
        self.assertEqual(render(c), render(c))


if __name__ == "__main__":
    unittest.main()
