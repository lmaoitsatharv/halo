"""The water behind the Liquid light: its clock, its surface and how a beat disturbs it."""
from types import SimpleNamespace
import unittest

import numpy as np

from halo.liquid import HIGHEST, LOWEST, RIPPLE_LIFE, SAMPLES, Tide, surface, tide_of, water_rate, web_time

W, H, BAND = 1920., 1080., 70.


def play(tide, seconds, beat_every=None, rate=1., fps=60):
    """Step a tide through some music and return the surface at every frame."""
    frames = []
    for i in range(round(seconds * fps)):
        hit = beat_every is not None and i % round(beat_every * fps) == 0
        tide.step(1 / fps, rate, 1. if hit else 0.)
        frames.append(surface(W, H, BAND, tide.time, tide.heave, tuple(tide.ripples))[0])
    return np.array(frames)


class SurfaceTests(unittest.TestCase):
    def test_the_water_joins_up_round_the_rim_and_stays_in_the_glow_spread(self):
        for time in (0., 7.3, 61., 3600.):
            height, slope = surface(W, H, BAND, time, 1.)
            self.assertEqual(height.shape, (SAMPLES,))
            self.assertGreaterEqual(height.min(), LOWEST * BAND - 1e-3)
            self.assertLessEqual(height.max(), HIGHEST * BAND + 1e-3)
            steps = np.abs(np.diff(np.r_[height, height[0]]))
            self.assertLess(steps[-1], steps[:-1].max() + 1e-3)
            self.assertLess(np.abs(slope).max(), 1.2)

    def test_the_surface_has_real_waves(self):
        height, _ = surface(W, H, BAND, 12.)
        self.assertGreater(height.max() - height.min(), .25 * BAND)

    def test_small_waves_repeat_exactly_where_their_clock_wraps(self):
        period = 2 * np.pi / .05
        for rate in (.45, .35, .4, .25):
            self.assertAlmostEqual(np.sin(rate * (period + 3.)), np.sin(rate * web_time(period + 3.)), places=9)


class TideTests(unittest.TestCase):
    def test_a_busy_song_never_makes_the_water_run_faster(self):
        calm, busy = Tide(), Tide()
        play(calm, 6.), play(busy, 6., beat_every=.4)
        self.assertAlmostEqual(calm.time, busy.time)

    def test_the_surface_never_jumps_even_on_hard_beats(self):
        frames = play(Tide(), 8., beat_every=.5)
        # Pixels a second anywhere on the rim: a swell, not a flicker.
        self.assertLess(np.abs(np.diff(frames, axis=0)).max() * 60, 90)

    def test_ripples_start_without_a_crease(self):
        flat, struck = Tide(), Tide()
        calm, moved = play(flat, 1.), play(struck, 1., beat_every=5.)
        bend = lambda rows: np.abs(np.diff(rows, n=2, axis=1)).max()
        self.assertLess(bend(moved - calm), .5)

    def test_a_beat_lifts_the_water_and_leaves_ripples_that_settle(self):
        calm, struck = Tide(), Tide()
        still = play(calm, 7.)
        moved = play(struck, 1., beat_every=5.)
        after = play(struck, 6.)
        apart = np.abs(np.concatenate((moved, after)) - still).max(axis=1)
        self.assertGreater(apart[:90].max(), .06 * BAND)
        self.assertLess(apart[-1], .01 * BAND)

    def test_a_steady_kick_is_not_a_ripple_every_time(self):
        tide = Tide()
        play(tide, RIPPLE_LIFE, beat_every=.3)
        self.assertLessEqual(len(tide.ripples), 4)

    def test_reset_calms_the_water_without_moving_it(self):
        tide = Tide()
        play(tide, 2., beat_every=.5)
        time = tide.time
        tide.reset()
        self.assertEqual((tide.time, tide.heave, len(tide.ripples)), (time, 0., 0))

    def test_only_the_motion_speed_sets_the_pace(self):
        c = SimpleNamespace(halo_animation="flow", motion_speed=45)
        self.assertEqual(water_rate(c), 1.)
        c.halo_animation = "momentum"
        self.assertEqual(water_rate(c), 1.)
        c.motion_speed = 90
        self.assertEqual(water_rate(c), 2.)
        c.halo_animation = "idle"
        self.assertAlmostEqual(water_rate(c), .36)
        c.halo_animation = "still"
        self.assertEqual(water_rate(c), 0.)

    def test_previews_without_a_tide_follow_their_own_clock(self):
        c = SimpleNamespace(halo_animation="flow", motion_speed=45, motion_time=4.)
        self.assertEqual(tide_of(c, .5, 26.)[0], 4.)
        c.motion_time = 0.
        self.assertEqual(tide_of(c, .5, 26.)[0], 13.)
        c.halo_animation = "still"
        self.assertEqual(tide_of(c, 0., 26.), (0., 0., ()))
        c.halo_animation, c.tide, c.reduced_motion = "flow", Tide(), True
        c.tide.step(3.)
        self.assertEqual(tide_of(c, 0., 26.), (0., 0., ()))


if __name__ == "__main__":
    unittest.main()
