"""Rendered checks for the native halo modes and their accessibility controls."""
import unittest
from types import SimpleNamespace

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from halo.glow import HALO_MODES, paint_edge_glow, paint_halo_preview


def render(mode="orbit", seconds=0., speed=45, reduced=False, intensity=100,
           pulse=0., dpr=1., width=52, animation="flow"):
    image = QImage(round(640 * dpr), round(420 * dpr), QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(dpr)
    image.fill(Qt.GlobalColor.transparent)
    controller = SimpleNamespace(
        primary=QColor("#ef227a"), secondary=QColor("#124079"),
        intensity=intensity, pulse=pulse, glow_width=width,
        halo_mode=mode, motion_time=seconds, motion_speed=speed,
        reduced_motion=reduced,
        halo_animation=animation,
    )
    painter = QPainter(image)
    try:
        paint_edge_glow(painter, 640, 420, controller)
    finally:
        painter.end()
    return image


def lit(image, x, y):
    """How much light a place gives off. For every light that is its alpha, but Storm's clouds are solid and dark."""
    colour = image.pixelColor(x, y)
    return max(colour.red(), colour.green(), colour.blue()) * colour.alphaF()


def fingerprint(image):
    return bytes(image.constBits())


class HaloModeTests(unittest.TestCase):
    def test_each_animated_mode_changes_the_rendered_rim(self):
        for mode, _, _ in HALO_MODES:
            if mode == "aura":
                continue
            with self.subTest(mode=mode):
                initial, later = render(mode), render(mode, seconds=4.)
                self.assertNotEqual(fingerprint(initial), fingerprint(later))
                if mode == "neon":
                    # Neon's tubes hold their colours like a real sign; its gas
                    # striations travel along the tube instead, so light moves
                    # unevenly, not as one change of the whole rim's opacity.
                    changes = {initial.pixelColor(x, 6).alpha() - later.pixelColor(x, 6).alpha()
                               for x in range(100, 540, 9)}
                    self.assertGreater(max(changes) - min(changes), 8)
                    continue
                # Flow moves actual colour, not just the entire rim's opacity.
                colours = [(320, 8), (631, 210), (320, 411), (8, 210)]
                self.assertTrue(any(initial.pixelColor(x, y).rgb()
                                    != later.pixelColor(x, y).rgb() for x, y in colours))

    def test_modes_have_distinct_visual_output(self):
        frames = [fingerprint(render(mode, seconds=2.7)) for mode, _, _ in HALO_MODES]
        self.assertEqual(len(set(frames)), len(HALO_MODES))

    def test_aura_and_unknown_mode_keep_a_compatible_static_glow(self):
        aura = fingerprint(render("aura"))
        self.assertEqual(aura, fingerprint(render("aura", seconds=15.)))
        self.assertEqual(aura, fingerprint(render("unknown")))

    def test_reduced_motion_and_zero_speed_freeze_every_animated_mode(self):
        for mode, _, _ in HALO_MODES:
            with self.subTest(mode=mode):
                self.assertEqual(fingerprint(render(mode, seconds=0., reduced=True)),
                                 fingerprint(render(mode, seconds=11., reduced=True)))
                self.assertEqual(fingerprint(render(mode, seconds=0., speed=0)),
                                 fingerprint(render(mode, seconds=11., speed=0)))

    def test_motion_speed_changes_flow_without_changing_mask_geometry(self):
        for mode in ("orbit", "wave", "prism"):
            with self.subTest(mode=mode):
                slow, fast = render(mode, seconds=3., speed=20), render(mode, seconds=3., speed=85)
                self.assertNotEqual(fingerprint(slow), fingerprint(fast))
                for frame in (slow, fast):
                    self.assertEqual(frame.pixelColor(320, 53).alpha(), 0)
                    self.assertGreater(frame.pixelColor(320, 1).alpha(), 0)

    def test_centre_and_beyond_the_band_stay_transparent_at_display_scales(self):
        for dpr in (1., 1.25, 1.5, 2.):
            for mode, _, _ in HALO_MODES:
                with self.subTest(dpr=dpr, mode=mode):
                    image = render(mode, seconds=1.8, dpr=dpr)
                    # Storm's clouds stand deeper than the glow spread, by its own measure (test_storm).
                    beside = () if mode == "storm" else ((320, 54), (54, 210), (580, 210))
                    for x, y in ((320, 210), *beside):
                        self.assertEqual(image.pixelColor(round(x * dpr), round(y * dpr)).alpha(), 0)

    def test_intensity_audio_and_no_corner_hotspot(self):
        for mode, _, _ in HALO_MODES:
            with self.subTest(mode=mode):
                off, low, quiet, loud = (render(mode, intensity=0), render(mode, intensity=25, animation="music"),
                                         render(mode, animation="music"), render(mode, pulse=1., animation="music"))
                self.assertEqual(lit(off, 320, 8), 0)
                self.assertLess(lit(low, 320, 1), lit(quiet, 320, 1))
                self.assertGreater(lit(loud, 320, 8), lit(quiet, 320, 8))
                self.assertGreater(lit(quiet, 320, 1), 0)
                # Spatial highlights can vary, but the corner never stacks two glows.
                self.assertLessEqual(lit(quiet, 10, 10), 205)

    def test_pulse_blooms_inward_while_its_centre_stays_clear(self):
        narrow, broad = render("pulse", seconds=0.), render("pulse", seconds=4.36)
        self.assertGreater(broad.pixelColor(320, 28).alpha(), narrow.pixelColor(320, 28).alpha() * 2)
        self.assertEqual(broad.pixelColor(320, 210).alpha(), 0)

    def test_music_sync_has_a_visible_brightness_range_in_every_mode(self):
        for mode, _, _ in HALO_MODES:
            with self.subTest(mode=mode):
                quiet = render(mode, pulse=0., animation="music")
                loud = render(mode, pulse=1., animation="music")
                self.assertGreater(lit(loud, 320, 1),
                                   lit(quiet, 320, 1) * 3)
                # Ordinary mid-range output levels must also visibly differ.
                soft = render(mode, pulse=.15, animation="music")
                strong = render(mode, pulse=.65, animation="music")
                self.assertGreater(lit(strong, 320, 1),
                                   lit(soft, 320, 1) * 1.6)

    def test_pulse_audio_bloom_is_not_masked_by_the_breathing_peak(self):
        # At this phase the free-running breath is already fully expanded.
        seconds = 90 / 13.7
        soft = render("pulse", seconds=seconds, pulse=.15, animation="music")
        strong = render("pulse", seconds=seconds, pulse=.65, animation="music")
        self.assertGreater(strong.pixelColor(320, 20).alpha(),
                           soft.pixelColor(320, 20).alpha() * 3)
        self.assertEqual(strong.pixelColor(320, 210).alpha(), 0)
        self.assertEqual(strong.pixelColor(320, 54).alpha(), 0)

    def test_music_energy_does_not_override_reduce_motion_or_other_animations(self):
        for mode, _, _ in HALO_MODES:
            for animation in ("flow", "idle", "still"):
                with self.subTest(mode=mode, animation=animation):
                    self.assertEqual(render(mode, pulse=0., animation=animation),
                                     render(mode, pulse=1., animation=animation))
            self.assertEqual(render(mode, pulse=0., animation="music", reduced=True),
                             render(mode, pulse=1., animation="music", reduced=True))

    def test_thumbnail_uses_the_same_modes_and_restores_painter_state(self):
        image = QImage(300, 160, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        controller = SimpleNamespace(primary=QColor("#ef227a"), secondary=QColor("#124079"),
                                     halo_mode="orbit", motion_time=0., intensity=100, pulse=.2)
        painter = QPainter(image)
        try:
            painter.setOpacity(.7)
            transform = painter.transform()
            paint_halo_preview(painter, QRectF(20, 20, 200, 110), controller, "wave", 2.)
            self.assertEqual(painter.transform(), transform)
            self.assertEqual(painter.opacity(), .7)
        finally:
            painter.end()
        self.assertGreater(image.pixelColor(120, 24).alpha(), 50)
        self.assertEqual(image.pixelColor(120, 75).alpha(), 0)
        self.assertEqual(controller.halo_mode, "orbit")
        self.assertEqual(controller.motion_time, 0.)


if __name__ == "__main__":
    unittest.main()
