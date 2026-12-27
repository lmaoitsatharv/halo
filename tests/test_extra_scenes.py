"""Artwork is decoded safely for the painted rooms, and only real rooms are painted."""
from types import SimpleNamespace
import unittest

from PySide6.QtCore import QBuffer, QIODevice, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from halo.models import Track
from halo.scene_extras import extra_scene_layout, paint_extra_scene, _artwork_image


class ExtraSceneTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def controller(self, playing=True, reduced=False, artwork=b""):
        return SimpleNamespace(track=Track("Original room", "Halo tests", "Colour study", 90,
                                          12, playing, True, artwork),
                               primary=QColor("#b8dcd3"), secondary=QColor("#a6a4df"),
                               reduced_motion=reduced, motion_time=12.)

    def original_art(self, size=480):
        image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(QColor("#365c9a"))
        p = QPainter(image)
        p.fillRect(QRectF(0, size * .65, size, size * .35), QColor("#dd8f9f"))
        p.setBrush(QColor("#e6cb79"))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QRectF(size * .2, size * .15, size * .6, size * .6))
        p.end()
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")
        return bytes(buffer.data())

    def test_bad_artwork_is_discarded_safely(self):
        self.assertTrue(_artwork_image(b"not an image").isNull())
        self.assertTrue(_artwork_image(b"x" * (12 * 1024 * 1024 + 1)).isNull())

    def test_artwork_decode_is_bounded_and_cached(self):
        data = self.original_art(1500)
        first = _artwork_image(data)
        self.assertLessEqual(first.width(), 640)
        self.assertLessEqual(first.height(), 640)
        self.assertEqual(first.cacheKey(), _artwork_image(data).cacheKey())
        self.assertLessEqual(_artwork_image.cache_info().currsize, 4)

    def test_unknown_scenes_are_not_claimed_and_painter_state_is_preserved(self):
        for scene in ("studio", "scene_gallery"):
            self.assertIsNone(extra_scene_layout(scene, 1000, 625))
        image = QImage(1000, 625, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        p = QPainter(image)
        p.translate(2, 3)
        before = p.transform()
        try:
            for scene in ("studio", "scene_gallery"):
                self.assertFalse(paint_extra_scene(p, 1000, 625, self.controller(), scene, 1))
                self.assertEqual(p.transform(), before)
        finally:
            p.end()


if __name__ == "__main__":
    unittest.main()
