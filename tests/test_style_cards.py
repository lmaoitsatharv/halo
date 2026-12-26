"""Each lyric style and room card shows itself, drawn by its real renderer.

Cards follow the song that is playing. With no song, or a song without timed words, they play the sample verse,
though a room card still shows the song's own title and cover.
"""
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

import numpy as np
from PySide6.QtCore import QBuffer, QEvent, QIODevice, QRect, QRectF, QSettings
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from qt_support import ensure_system_fonts
from halo.app import Controller
from halo.frontend import ModeTile
from halo.immersive import IMMERSIVE_SCENES
from halo.lyric_rendering import LYRIC_STYLES
from halo.lyric_rendering import card_position
from halo.mode_library import CARD_CLOCK, CARD_LOOP
from halo.models import Lyrics, Track, parse_lrc


LYRIC_PREVIEW = QRect(9, 7, 312, 45)
ROOM_PREVIEW = QRect(53, 7, 224, 140)
SONG = ("[00:00]\n[00:04]Let me hear the morning\n[00:07]Every window open\n[00:10]\n"
        "[00:11]Paper lanterns drifting\n[00:14]\n[00:24]Back into the chorus\n[00:28]")


def contrast(frame):
    pixels = np.frombuffer(frame, np.uint8).reshape(-1, 4)[:, :3]
    return int(pixels.max()) - int(pixels.min())


class StyleCardTests(unittest.TestCase):
    SETTING, SPECS, PREVIEW = "lyric_style", LYRIC_STYLES, LYRIC_PREVIEW

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ensure_system_fonts()

    def setUp(self):
        scratch = Path(__file__).resolve().parents[1] / ".cache"
        scratch.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="halo-style-cards-", dir=scratch)
        path = str(Path(self.temp.name) / "settings.ini")
        self.c = Controller(QSettings(path, QSettings.Format.IniFormat), offline=True)
        self.c.reduced_motion = True
        self.tiles = []
        CARD_CLOCK.elapsed, CARD_CLOCK.last = 6., None

    def tearDown(self):
        for tile in self.tiles:
            tile.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.c.close()
        self.c.audio.thread.join(1)
        self.temp.cleanup()

    def tile(self, spec):
        tile = ModeTile(self.c, self.SETTING, spec)
        tile.resize(330, tile.height())
        self.tiles.append(tile)
        return tile

    def frame(self, tile):
        # The image has to outlive the read, since the bits are only borrowed from it.
        image = tile.grab().toImage()
        scale = image.devicePixelRatio()       # the preview's place is in the card's own units, the image in pixels
        image = image.copy(QRectF(self.PREVIEW.x() * scale, self.PREVIEW.y() * scale, self.PREVIEW.width() * scale,
                                  self.PREVIEW.height() * scale).toRect())
        return bytes(image.constBits())

    def thumbnail(self, spec):
        return self.frame(self.tile(spec))

    def fresh_frame(self, tile):
        tile.preview_cache_at = 0.
        return self.frame(tile)

    def test_no_two_styles_share_a_card(self):
        cards = {spec[1]: self.thumbnail(spec) for spec in self.SPECS}
        self.assertEqual(len(set(cards.values())), len(self.SPECS), sorted(cards))

    def test_a_card_shows_its_own_style_not_the_chosen_one(self):
        neon = next(spec for spec in LYRIC_STYLES if spec[0] == "lyric_neon")
        self.c.lyric_style = "ship_visual"
        before = self.thumbnail(neon)
        self.c.lyric_style = "lyric_impact"
        self.assertEqual(self.thumbnail(neon), before)

    def play(self, position, words=SONG):
        self.c.track = Track("Song", "Band", "Album", 32, position, False, True)
        self.c.lyrics = Lyrics(parse_lrc(words))
        self.c.position = position

    def test_cards_show_the_words_being_sung(self):
        spec = self.SPECS[0]
        sample = self.thumbnail(spec)
        self.play(5)
        morning = self.thumbnail(spec)
        self.assertNotEqual(morning, sample)
        self.play(12)
        self.assertNotEqual(self.thumbnail(spec), morning)
        self.play(5, SONG.replace("Let me hear the morning", "Somebody else is singing"))
        self.assertNotEqual(self.thumbnail(spec), morning)

    def test_a_card_follows_the_song_with_reduced_motion(self):
        self.play(5)
        tile = self.tile(self.SPECS[0])
        first = self.fresh_frame(tile)
        self.assertEqual(self.fresh_frame(tile), first)
        self.c.position = 12
        self.assertNotEqual(self.fresh_frame(tile), first)

    def test_a_song_without_timed_words_keeps_the_sample(self):
        spec = self.SPECS[0]
        sample = self.thumbnail(spec)
        self.play(5, "[00:00]\n[00:30]")
        self.assertEqual(self.thumbnail(spec), sample)
        self.c.lyrics = Lyrics([])
        self.assertEqual(self.thumbnail(spec), sample)

    def test_a_lyric_card_is_never_empty_through_a_song(self):
        self.c.reduced_motion = False
        self.play(0)
        self.c.track = Track("Song", "Band", "Album", 32, 0, True, True)
        for spec in self.SPECS:
            tile = self.tile(spec)
            # Intro, singing, a short pause, a long break and the end, at a real card's pace.
            for step in range(0, 32 * 4):
                self.c.position = step / 4
                CARD_CLOCK.elapsed, CARD_CLOCK.last = 6 + step / 4, None
                with self.subTest(spec[1], at=step / 4):
                    self.assertGreater(contrast(self.fresh_frame(tile)), 60)

    def test_cards_never_touch_a_song_playing(self):
        self.play(12)
        before = (self.c.track, self.c.lyrics, self.c.position, self.c.generation, self.c.offset)
        for spec in self.SPECS:
            self.thumbnail(spec)
        self.assertEqual((self.c.track, self.c.lyrics, self.c.position, self.c.generation, self.c.offset), before)

    def test_cards_never_touch_playback(self):
        before = (self.c.track, self.c.lyrics, self.c.position, self.c.generation, self.c.lyric_style, self.c.immersive_mode)
        for spec in self.SPECS:
            self.thumbnail(spec)
        self.assertEqual((self.c.track, self.c.lyrics, self.c.position, self.c.generation, self.c.lyric_style, self.c.immersive_mode), before)

    def test_cards_move(self):
        self.c.reduced_motion = False
        tile = self.tile(self.SPECS[1])
        first = self.fresh_frame(tile)
        CARD_CLOCK.elapsed += 2.
        self.assertNotEqual(self.fresh_frame(tile), first)

    def test_reduced_motion_holds_a_card_still(self):
        tile = self.tile(self.SPECS[1])
        first = self.fresh_frame(tile)
        for _ in range(3):
            CARD_CLOCK.last -= 1.
            self.assertEqual(self.fresh_frame(tile), first)

    def test_a_card_is_never_empty_through_its_loop(self):
        self.c.reduced_motion = False
        for spec in self.SPECS:
            tile = self.tile(spec)
            # Steps as small as a real card's, starting just after the first word's own entrance.
            for step in range(1, int(CARD_LOOP) * 10):
                CARD_CLOCK.elapsed, CARD_CLOCK.last = step / 10, None
                with self.subTest(spec[1], at=step / 10):
                    self.assertGreater(contrast(self.fresh_frame(tile)), 60)


class RoomCardTests(StyleCardTests):
    SETTING, SPECS, PREVIEW = "immersive_mode", IMMERSIVE_SCENES, ROOM_PREVIEW
    # A room's scene always fills its card; the words inside wait through breaks by the rule the lyric cards test.
    test_a_lyric_card_is_never_empty_through_a_song = None

    def studio(self):
        return next(spec for spec in IMMERSIVE_SCENES if spec[0] == "studio")

    def test_a_room_card_shows_the_song_title_and_cover(self):
        self.play(5)
        named = self.thumbnail(self.studio())
        self.c.track = replace(self.c.track, title="Another title")
        retitled = self.thumbnail(self.studio())
        self.assertNotEqual(retitled, named)
        cover = QImage(64, 64, QImage.Format.Format_RGB32)
        cover.fill(QColor("#d04a2f"))
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        cover.save(buffer, "PNG")
        self.c.track = replace(self.c.track, artwork=bytes(buffer.data()))
        self.assertNotEqual(self.thumbnail(self.studio()), retitled)

    def test_a_song_without_timed_words_keeps_the_sample(self):
        sample = self.thumbnail(self.studio())
        self.play(5, "[00:00]\n[00:30]")
        tile = self.tile(self.studio())
        frame = self.frame(tile)
        room, words = tile.live_card.preview.proxy, tile.live_card.preview.words.controller
        self.assertEqual((room.track.title, words.uses_live), ("Song", False))
        self.assertNotEqual(frame, sample)

    def test_the_room_keeps_the_song_s_own_time_while_its_words_wait(self):
        horizon = next(spec for spec in IMMERSIVE_SCENES if spec[0] == "horizon")
        self.play(20)  # in the long break; the words wait on the line at 0:24
        tile = self.tile(horizon)
        self.frame(tile)
        room, words = tile.live_card.preview.proxy, tile.live_card.preview.words.controller
        self.assertEqual(room.position, 20)
        self.assertEqual(words.position, card_position(self.c.lyrics.lines, 20))
        self.assertGreater(words.position, 24)

    def test_a_card_shows_its_own_style_not_the_chosen_one(self):
        orbit = next(spec for spec in IMMERSIVE_SCENES if spec[0] == "orbit")
        self.c.immersive_mode = "studio"
        before = self.thumbnail(orbit)
        self.c.immersive_mode = "cinema"
        self.assertEqual(self.thumbnail(orbit), before)

    def test_a_room_card_shows_the_whole_room(self):
        self.assertGreater(self.tile(IMMERSIVE_SCENES[0]).height(), 140)

    def test_a_narrow_room_card_stays_inside_its_border(self):
        tile = self.tile(IMMERSIVE_SCENES[0])
        tile.resize(130, tile.height())
        tile.grab()
        # The picture is made in the screen's own pixels, so at 125 % scaling it is 140 of them for a card 112 wide.
        self.assertEqual(round(tile.preview_cache.deviceIndependentSize().width()), 112)

    def test_a_room_card_uses_the_chosen_lyric_style(self):
        tile = self.tile(IMMERSIVE_SCENES[1])
        first = self.fresh_frame(tile)
        self.c.lyric_style = "lyric_neon"
        self.assertNotEqual(self.fresh_frame(tile), first)


if __name__ == "__main__":
    unittest.main()
