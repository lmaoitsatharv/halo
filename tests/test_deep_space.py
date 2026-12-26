"""Deep space: the sunrise that follows the song, the planet made of its cover, and words that stay readable."""
import time
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np
from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from halo import deep_space
from halo.immersive import background_hidden_by
from halo.mode_catalog import find_mode
from halo.models import Track
from halo.scene_extras import extra_scene_layout, paint_extra_scene

from test_rooms import original_art

SIZES = ((800, 580), (960, 640), (1280, 800), (1536, 864), (1920, 1080), (2560, 1080), (3440, 1440))
COVERS = {"bright": (("#365c9a", "#dd8f9f", "#e6cb79"), "#e6cb79", "#365c9a"), "dark": (("#050505", "#0b0b0e", "#c0182a"), "#c0182a", "#40506a"),
          "white": (("#ffffff", "#f4f4f4", "#e8e8e8"), "#f4f4f4", "#ffffff"), "yellow": (("#ffe14d", "#ffd000", "#fff2a8"), "#ffd000", "#fff2a8")}


def controller(place=.5, cover=None, playing=True, reduced=False, duration=200):
    colours, first, second = COVERS[cover or "bright"]
    return SimpleNamespace(track=Track("Song", "Artist", "Album", duration, place * duration, playing, True, original_art(colours)),
                           position=place * duration, halo_primary=QColor(first), halo_secondary=QColor(second),
                           primary=QColor("#b8dcd3"), secondary=QColor("#a6a4df"), reduced_motion=reduced, motion_time=0., pulse=0.)


def frame(c, phase=12., size=(960, 640)):
    w, h = size
    image = QImage(w, h, QImage.Format.Format_RGB32)
    p = QPainter(image)
    paint_extra_scene(p, w, h, c, "deep_space", phase)
    p.end()
    return np.frombuffer(image.constBits(), np.uint8).reshape(h, w, 4)[..., 2::-1].astype(np.float32) / 255.


def luminance(pixels):
    return np.where(pixels <= .04045, pixels / 12.92, ((pixels + .055) / 1.055) ** 2.4) @ np.float32([.2126, .7152, .0722])


class SpaceCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        deep_space._ROOMS.clear()


class SunriseTests(SpaceCase):
    def test_it_is_a_scene_that_comes_with_halo_and_hides_your_background(self):
        mode = find_mode("scenes", "deep_space")
        self.assertEqual((mode.title, mode.group, mode.included), ("Deep space", "Scenes", True))
        self.assertEqual(background_hidden_by("deep_space", "ship_visual"), "room")

    def test_the_sun_starts_behind_the_planet_and_climbs_inside_the_picture(self):
        for w, h in SIZES:
            places = [deep_space.sky(place, 0., w / h) for place in np.linspace(0., 1., 41)]
            with self.subTest(size=(w, h)):
                self.assertEqual(places[0]["risen"], 0.)
                self.assertEqual(places[-1]["risen"], 1.)
                heights = [view["sun"][1] for view in places]
                self.assertEqual(heights, sorted(heights, reverse=True))
                for view in places:
                    if view["risen"] > 0:
                        self.assertLess(abs(view["sun"][0]), w / h / 2)
                        self.assertGreater(view["sun"][1], -.5)

    def test_daylight_spreads_over_the_planet_as_the_song_goes_on(self):
        lit = [float((luminance(frame(controller(place, reduced=True)))[:, 480:] > .12).mean()) for place in (0., .25, .5, .75, 1.)]
        self.assertEqual(lit, sorted(lit))
        self.assertGreater(lit[-1], lit[0] + .25)

    def test_a_skip_carries_the_sun_to_its_new_place_and_back(self):
        room = deep_space.Space()
        self.assertEqual(room.stand(.2, True, 10.), .2)
        self.assertAlmostEqual(room.stand(.2002, True, 10.03), .2002)       # just playing: no lag at all
        first = room.stand(.8, True, 10.06)
        self.assertLess(first, .25)
        halfway = room.stand(.8, True, 10.06 + deep_space.GLIDE / 2)
        self.assertAlmostEqual(halfway, .5, delta=.02)
        back = room.stand(.1, True, 10.07 + deep_space.GLIDE / 2)           # skipping again on the way: from where it is
        self.assertAlmostEqual(back, halfway, delta=.02)
        self.assertEqual(room.stand(.1, True, 20.), .1)
        self.assertEqual(room.stand(.9, False, 20.1), .9)                   # reduced motion: there at once

    def test_a_skip_while_paused_shows_in_the_picture(self):
        c = controller(.2, playing=False)
        before = frame(c)
        c.position = 180.
        with mock.patch.object(deep_space, "GLIDE", 1e-9):
            frame(c)
            time.sleep(.04)     # past one tick of the clock
            after = frame(c)
        self.assertGreater(np.abs(after - before).mean(), .02)

    def test_a_song_of_unknown_length_has_a_sun(self):
        for duration in (0, None):
            c = controller(duration=100)
            c.track.duration = duration
            self.assertEqual(deep_space._place(c), deep_space.UNKNOWN)
        self.assertEqual(deep_space.sky(deep_space.UNKNOWN, 0., 1.6)["risen"], 1.)

    def test_it_stands_still_when_paused_and_with_reduced_motion(self):
        for settings in ({"playing": False}, {"reduced": True}):
            c = controller(.5, **settings)
            np.testing.assert_array_equal(frame(c, 1.), frame(c, 60.))


class NebulaTests(SpaceCase):
    def test_every_nebula_is_there_and_every_song_keeps_its_own(self):
        for name in deep_space.NEBULAS:
            sky = deep_space.nebula(name)
            self.assertEqual(len(sky.slabs), len(deep_space.SKY_DEPTHS))
            for slab in sky.slabs:
                self.assertEqual(slab.shape[2], 4)
                self.assertGreater(float(slab[..., :3].std()), 2.)
        self.assertLessEqual(len(deep_space._nebulas), 2)       # unpacked they are big: only two are kept
        songs = [SimpleNamespace(track=Track(f"Song {i}", "Artist", "", 200, 0, True, True)) for i in range(30)]
        chosen = [deep_space._which(song) for song in songs]
        self.assertEqual(set(chosen), set(deep_space.NEBULAS))
        self.assertEqual(chosen, [deep_space._which(song) for song in songs])

    def test_the_next_song_s_nebula_lights_up_once_the_old_one_has_gone_out(self):
        room = deep_space.Space()
        room.nebula, first = deep_space.nebula("heart"), deep_space.nebula("heart")
        sky, shines = room.look_up("veil", True, 10.)
        self.assertIs(sky, first)
        self.assertEqual(shines, 1.)
        room._unpacking[1].result(timeout=20)
        sky, shines = room.look_up("veil", True, 10. + deep_space.FADE * .25)
        self.assertIs(sky, first)
        self.assertTrue(.3 < shines < .7)
        sky, shines = room.look_up("veil", True, 10. + deep_space.FADE)
        self.assertEqual((sky.name, shines), ("veil", 0.))
        self.assertEqual(room.look_up("veil", True, 10. + deep_space.FADE * 2.1)[1], 1.)
        self.assertEqual(room.look_up("cliffs", False, 30.), (deep_space.nebula("cliffs"), 1.))     # paused: there at once

    def test_near_gas_slides_past_far_gas_and_never_runs_out(self):
        eyes = np.array([deep_space.sky(.5, seconds, 1.78)["eye"] for seconds in np.linspace(0., 3000., 4000)])
        for depth in deep_space.SKY_DEPTHS:
            for half, reach, eye in ((21 / 9 / 2, deep_space.SKY_HALF[0], eyes[:, 0]), (.5, deep_space.SKY_HALF[1], eyes[:, 1])):
                edge = half * (1. + np.abs(eyes[:, 2]).max() / depth) + np.abs(eye).max() * deep_space.LENS / depth
                self.assertLess(edge, reach + .34)       # past its edge it is mirrored, which a little of never shows
        first, later = eyes[100], eyes[110]
        slides = [abs(later[0] - first[0]) * deep_space.LENS / depth for depth in deep_space.SKY_DEPTHS]
        self.assertEqual(slides, sorted(slides, reverse=True))
        self.assertGreater(slides[0], slides[-1] * 2)

    def test_it_breathes_with_the_music_and_never_blinks_with_the_beat(self):
        room, before = deep_space.Space(), 0.
        room.breathe(0., 10.)
        for step in range(1, 90):
            now = room.breathe(1. if step % 15 < 5 else 0., 10. + step / 30)
            self.assertLess(abs(now - before), .05)
            before = now
        self.assertTrue(.2 < before < .5)
        self.assertGreater(room.breathe(1., 30.), .99)

    def test_a_nebula_is_never_one_hue_nor_brighter_for_one_song_than_another(self):
        for first, second in (("#ffb347", "#e2574c"), ("#2f7bff", "#36c9d6"), ("#6fd18b", "#f1e27a"), ("#8c8c8c", "#c4c4c4"), ("#000000", "#000000"),
                              ("#ffffff", "#ffffff"), ("#8a5cff", "#ff7ac8"), ("#e8283c", "#7a1020")):
            hot, body, cool = deep_space.palette(QColor(first), QColor(second))
            with self.subTest(song=(first, second)):
                self.assertTrue(all(np.isfinite(tone).all() and (tone >= 0.).all() for tone in (hot, body, cool)))
                luma = np.float32(deep_space.LUMA)
                self.assertTrue(.15 < float(body @ luma) < .27)
                self.assertTrue(.06 < float(cool @ luma) < .14)
                self.assertGreater(np.abs(body / body.max() - cool / cool.max()).max(), .3)


class PictureTests(SpaceCase):
    def test_words_and_credits_stay_readable_through_the_whole_sunrise(self):
        for gpu in (True, False):
            for size in ((800, 580), (1600, 900)) if gpu else ((960, 640),):
                layout = extra_scene_layout("deep_space", *size)
                boxes = {"words": layout["canvas"], "credits": layout["song"].united(layout["album"])}
                for name in COVERS:
                    for place in (.05, .15, .5, 1.) if gpu else (.5, 1.):
                        deep_space._ROOMS.clear()
                        with mock.patch.object(deep_space, "shared_space_renderer", deep_space.shared_space_renderer if gpu else lambda: None):
                            light = luminance(frame(controller(place, name, reduced=True), size=size))
                        for part, box in boxes.items():
                            behind = light[box.top():box.bottom(), box.left():box.right()]
                            with self.subTest(gpu=gpu, size=size, cover=name, place=place, part=part):
                                # White needs 0.183 or less behind it for 4.5:1; single stars may be brighter.
                                self.assertLessEqual(float(np.percentile(behind, 99.5)), .183)

    def test_the_planet_wears_the_cover(self):
        tones = {}
        for name, colours in {"red": ("#d01818",) * 3, "blue": ("#1840d0",) * 3}.items():
            c = controller(1., reduced=True)
            c.track.artwork = original_art(colours)
            c.halo_primary = c.halo_secondary = QColor("#808080")
            tones[name] = frame(c)[180:420, 650:900].mean(axis=(0, 1))
        self.assertGreater(tones["red"][0], tones["red"][2] * 1.5)
        self.assertGreater(tones["blue"][2], tones["blue"][0] * 1.5)

    def test_without_a_cover_it_wears_the_song_s_colours(self):
        c = controller(1., reduced=True)
        c.halo_primary = c.halo_secondary = QColor("#18b030")
        for artwork in (b"", b"not an image"):
            c.track.artwork = artwork
            tone = frame(c)[180:420, 650:900].mean(axis=(0, 1))
            self.assertGreater(tone[1], tone[0] * 1.3)

    def test_nothing_flickers(self):
        c, before = controller(.4), None
        with mock.patch.object(deep_space, "FRAME_RATE", 1e9), mock.patch.object(deep_space, "FADE", 1e-9):
            frame(c, 11.9)
            deep_space._worker().submit(int).result(timeout=20)     # once its nebula is unpacked and has lit up
            for step in range(3):
                time.sleep(.02)
                frame(c, 11.93 + step * .02)
            for step in range(20):
                c.position += .033
                now = frame(c, 12. + step * .033)
                if before is not None:
                    self.assertLess(abs(float(now.mean() - before.mean())), .002)
                    self.assertLess(float(np.abs(now - before).mean()), .012)
                before = now

    def test_numpy_draws_the_same_picture_as_the_gpu(self):
        renderer = deep_space.shared_space_renderer()
        if not renderer.available:
            self.skipTest(f"needs a GPU ({renderer.reason})")
        small = lambda picture: picture.reshape(32, 20, 48, 20, 3).mean(axis=(1, 3))
        for place in (.03, .12, .6, 1.):
            deep_space._ROOMS.clear()
            fast = frame(controller(place, reduced=True))
            deep_space._ROOMS.clear()
            with mock.patch.object(deep_space, "shared_space_renderer", lambda: None):
                slow = frame(controller(place, reduced=True))
            with self.subTest(place=place):
                self.assertLess(np.abs(small(fast) - small(slow)).mean(), .02)

    def test_numpy_works_beside_the_words_while_the_song_plays(self):
        c = controller(.4)
        with mock.patch.object(deep_space, "shared_space_renderer", lambda: None), mock.patch.object(deep_space, "CPU_RATE", 1e9):
            frame(c, 1.)
            room = deep_space._ROOMS[id(c)]
            first = room._image.cacheKey()
            frame(c, 9.)
            self.assertEqual(room._image.cacheKey(), first)     # the last picture stays while the next is made
            room._coming.result(timeout=10)
            frame(c, 9.1)
            self.assertNotEqual(room._image.cacheKey(), first)

    def test_the_renderer_can_be_closed_and_made_again(self):
        c = controller(.6, reduced=True)
        first = frame(c)
        renderer = deep_space._shared
        deep_space.shutdown_space_renderer()
        self.assertFalse(renderer.available)
        self.assertLess(np.abs(frame(c) - first).mean(), .01)

    def test_the_painter_is_left_as_it_was(self):
        image = QImage(400, 300, QImage.Format.Format_ARGB32_Premultiplied)
        p = QPainter(image)
        p.translate(3, 4)
        before = p.transform(), p.pen(), p.brush()
        paint_extra_scene(p, 400, 300, controller(), "deep_space", 0.)
        self.assertEqual((p.transform(), p.pen(), p.brush()), before)
        p.end()


if __name__ == "__main__":
    unittest.main()
