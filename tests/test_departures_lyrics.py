"""Departures: the song on a split-flap board. What the flaps say when, the camera, the surfaces and awkward songs."""
from dataclasses import replace
import math
import os
import random
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtCore import QObject, QPointF, QRectF, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QTransform
from PySide6.QtWidgets import QApplication

from halo import departures_lyrics as departures
from halo.departures_lyrics import (BOUNCE, LANDSCAPE, PITCH, PORTRAIT, Board, DeparturesStage, clusters,
                                     flaps)
from halo.film import Script, Store
from halo.lyric_rendering import WordTimeline
from halo.models import LyricLine, Lyrics, LyricWord, Track
from halo.widgets import LyricCanvas
from qt_support import ensure_system_fonts


def timed(start, text, pace=.3):
    parts = text.split(" ")
    words = tuple(LyricWord(part + (" " if i < len(parts) - 1 else ""), start + i * pace, start + (i + 1) * pace)
                  for i, part in enumerate(parts))
    return LyricLine(start, text, words=words, end=start + len(parts) * pace)


SONG = (LyricLine(0, ""), timed(3, "Neon on the window, rain on the glass"),
        timed(6.4, "You were only passing through"),
        timed(8.6, "I kept your voice in a cassette, played it till the tape ran out", .22), LyricLine(12, ""),
        timed(17, "So run", .6), timed(19.5, "Run with me until the morning"), LyricLine(22, ""))
HURRIED = tuple(timed(1 + i * 1.7, text, .12) for i, text in enumerate((
    "Up at the crack of it, back in the thick of it, never been sick",
    "Pen in the pocket and foot on the pedal and eyes on hooks",
    "They want a minute, I give 'em a second, they give me looks",
    "I got a city that's built on a promise and written in books",
    "Hey, one more time", "Everybody talking but nobody listening, everybody shook")))
AWKWARD = (LyricLine(1, "夜の光が静かに落ちて"), LyricLine(3, "君と baby 歩く 🔥"), LyricLine(5, "يا نور عيني يا حبيبي"),
           LyricLine(7, "आज रात को चलो"),
           LyricLine(9, "Supercalifragilisticexpialidociousness forever-and-ever-and-ever"),
           LyricLine(11, "?!"), LyricLine(12, "ฉันรักเธอ มากกว่า"), LyricLine(14, "Ça va, señor? Größe Łódź"),
           LyricLine(16, " ".join(["again"] * 220)), LyricLine(40, "x" * 2000), LyricLine(48, ""))


class Player(QObject):
    trackChanged = Signal()
    lyricsChanged = Signal()
    settingChanged = Signal()

    def __init__(self, lines=SONG, title="Passing Through", artist="The Late Ferry", still=False):
        super().__init__()
        self.lyrics, self.track = Lyrics(list(lines)), Track(title, artist, "Album", 60, 0, True, True)
        self.halo_primary, self.halo_secondary = QColor("#2f7bff"), QColor("#ff5fb0")
        self.primary = self.secondary = QColor("#ffffff")
        self.lyric_style, self.reduced_motion, self.generation, self.offset = "lyric_departures", still, 1, 0
        self.position = self.motion_time = self.pulse = 0.

    def seek(self, position):
        self.position = position


def board(lines=SONG, columns=LANDSCAPE[0], rows=LANDSCAPE[1], single=False):
    return Board(Script(lines, WordTimeline(lines, 60), "Passing Through", "The Late Ferry"), columns, rows, single)


def sung(made):
    """(word, call) for every word of a song whose words all fit on a row."""
    for shot in made.shots:
        if shot.calls:
            words = made.script.verses[shot.verse].words
            assert len(words) == len(shot.calls)
            yield from zip(words, shot.calls)


def reading(made, position):
    """{row: text} as a stranger would read the board: letters at rest, with a dot for every flap still moving."""
    result = {}
    for row in range(made.rows):
        faces = [departures.at_rest(cell, position) for cell in made.shown(position, row)]
        result[row] = "".join("·" if moving else face[0].text or " " for face, moving in faces)
    return result


class Stood(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ensure_system_fonts()

    def canvas(self, player, w=640, h=360, mode="immersive", page=True):
        canvas = LyricCanvas(player, mode)
        canvas.scene_mode = "lyrics"
        canvas.resize(w, h)
        canvas.set_full_bleed(page)
        self.addCleanup(canvas.deleteLater)
        return canvas

    def frame(self, canvas, seconds):
        player = canvas.controller
        player.position = seconds
        player.motion_time = 0. if player.reduced_motion else 100. + seconds
        image = QImage(max(1, canvas.width()), max(1, canvas.height()), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0)
        p = QPainter(image)
        canvas.paint_onto(p)
        p.end()
        return image

    def stage(self, canvas):
        return canvas._film[1]


class BoardTests(Stood):
    def test_every_word_has_landed_when_it_is_sung_and_not_before(self):
        for lines in (SONG, HURRIED):
            made = board(lines)
            for word, call in sung(made):
                with self.subTest(word=word.text, at=word.begin):
                    left, right = int(call.left), int(call.right)
                    printed = word.text.upper()
                    faces = [departures.at_rest(cell, word.begin + .15 + BOUNCE)[0][0].text
                             for cell in made.shown(word.begin + .15 + BOUNCE, call.row) if left <= cell.x < right]
                    self.assertEqual("".join(faces), printed)
                    cells = [cell for cell in made.shown(word.begin + .15, call.row) if left <= cell.x < right]
                    self.assertTrue(all(cell.flutters[-1].times[-1] <= word.begin + .15
                                        or not cell.flutters[-1].faces[-1][0].text for cell in cells))
                    first = next(flutter for flutter in cells[0].flutters if flutter.faces[-1][0].text == printed[0]
                                 and abs(flutter.due - word.begin) < 1e-6)
                    self.assertLessEqual(first.times[-1], word.begin + 1e-6)
                    if len(printed) > 1:
                        self.assertNotEqual(reading(made, word.begin - .11)[call.row][left:right], printed)

    def test_letters_travel_the_drum_and_come_last_to_the_right_one(self):
        made = board()
        shot = next(shot for shot in made.shots if shot.kind == "giant")
        call = shot.calls[0]
        cell = next(cell for cell in made.cells(made.page(call.begin), call.row) if cell.x == call.left)
        faces = [face[0].text for face in cell.flutters[1].faces]
        self.assertEqual(faces[-3:], ["Q", "R", "S"])
        self.assertTrue(all(a < b for a, b in zip(cell.flutters[1].times, cell.flutters[1].times[1:])))

    def test_the_board_depends_only_on_the_place_in_the_song(self):
        moments = [k * .37 for k in range(1, 70)]
        played = board()
        forwards = {at: reading(played, at) for at in moments}
        sought = board()
        for at in sorted(moments, key=lambda at: math.sin(at * 91)):
            self.assertEqual(reading(sought, at), forwards[at])

    def test_the_title_stands_before_the_first_line_and_a_break_clears_the_board(self):
        made = board()
        text = reading(made, 2.2)
        self.assertIn("PASSING THROUGH", " ".join(text.values()))
        self.assertIn("THE LATE FERRY", " ".join(text.values()))
        self.assertFalse("".join(reading(made, 15.2).values()).replace("·", "").strip())

    def test_lines_break_between_words_and_the_time_belongs_to_the_line(self):
        made = board()
        for page in made.pages[1:]:
            for row in page.rows.values():
                self.assertLessEqual(row.span[1], made.left + made.columns)
        self.assertIn("0:08", " ".join(reading(made, 8.9).values()).replace("·", ""))

    def test_letters_keep_their_accents_and_joined_scripts_stay_whole(self):
        self.assertEqual([flap.text for flap, _ in flaps("cafe\u0301s", 22)], ["C", "A", "F", "É", "S"])
        self.assertEqual([flap.text for flap, _ in flaps("Größe", 22)], ["G", "R", "Ö", "S", "S", "E"])
        for word in ("حبيبي", "चलो", "ฉันรักเธอ"):
            self.assertEqual([flap.text for flap, _ in flaps(word, 22)], [word])
        self.assertEqual([flap.wide for flap, _ in flaps("夜の", 22)], [1.5, 1.5])
        self.assertEqual(len(clusters("👩‍🚀🔥")), 2)


class ReadingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_last_word_of_a_row_is_seen_long_enough_to_read(self):
        for made in (board(), board(columns=PORTRAIT[0], rows=PORTRAIT[1])):
            for shot in made.shots:
                for k, (last, after) in enumerate(zip(shot.calls, shot.calls[1:]), 1):
                    if last.row == after.row or shot.tight:
                        continue
                    self.assertLess(DeparturesStage._row_at(shot.calls, last.begin + .27)[0], k, (shot.verse, last))

    def test_on_a_single_row_the_whole_title_passes_and_then_the_artist(self):
        for wait, said in ((9., "PASSING THROUGH THE LATE FERRY"), (2.2, "PASSING THROUGH")):
            line = [LyricLine(wait, "here we go")]
            made, seen = board(line, 11, 1, True), []
            for k in range(round(wait * 20) - 12):
                text = reading(made, k / 20)[0]
                if "·" not in text and text.strip() and text.strip() not in seen:
                    seen.append(text.strip())
            self.assertEqual(" ".join(seen), said)


class FilmTests(Stood):
    def test_the_word_being_sung_is_in_the_picture_through_a_whole_song(self):
        for w, h in ((1280, 720), (900, 1400)):
            canvas, seen = self.canvas(Player(), w, h), []
            film, draw = DeparturesStage._view, departures._Scene.shoot
            DeparturesStage._view = lambda stage, f, size: seen.append(film(stage, f, size)) or seen[-1]
            departures._Scene.shoot = lambda scene, p, seen: scene.pieces(QTransform(), 1.)
            whip, DeparturesStage._whip = DeparturesStage._whip, staticmethod(lambda p, f, travel, scene: None)
            try:
                for k in range(round(22 * 40)):
                    at = k / 40
                    self.frame(canvas, at)
                    made = self.stage(canvas).board
                    shot = made.shot(at)
                    call = next((call for call in reversed(shot.calls) if call.begin <= at), None)
                    following = next((other.begin for other in shot.calls if other.begin > at), math.inf)
                    if call is None or at < call.begin + .15 or at > following - .3 or at > shot.end:
                        continue
                    box = seen[-1].mapRect(QRectF(call.left, call.row * PITCH + .3, call.right - call.left, .92))
                    with self.subTest(size=(w, h), at=at, kind=shot.kind):
                        self.assertGreaterEqual(box.left(), -w * .01)
                        self.assertLessEqual(box.right(), w * 1.01)
                        self.assertGreaterEqual(box.top(), h * .04)
                        self.assertLessEqual(box.bottom(), h * .82)
                        self.assertGreaterEqual(box.height(), 24)
            finally:
                DeparturesStage._view, departures._Scene.shoot, DeparturesStage._whip = film, draw, staticmethod(whip)

    def test_the_blur_is_even_and_moves_without_a_jump(self):
        """No letter is softer than both its neighbours, none much softer than the next, and none changes at once."""
        canvas, seen, inner = self.canvas(Player(), 1280, 720), {}, departures._Scene.pieces
        def pieces(scene, *a):
            result = inner(scene, *a)
            seen.update({piece.corner: piece.soft for piece in result if piece.face[0].text and piece.flutter is None})
            return result
        departures._Scene.pieces = pieces
        letters = 0
        try:
            for start, stop in ((3., 6.2), (8.4, 11.8), (17.2, 21.)):
                before = {}
                for k in range(round((stop - start) * 60)):
                    seen.clear()
                    self.frame(canvas, start + k / 60)
                    for (x, y), soft in seen.items():
                        beside = [seen[at] for at in ((x - 1, y), (x + 1, y)) if at in seen]
                        letters += len(beside)
                        self.assertLess(max((abs(soft - other) for other in beside), default=0.), 2.)
                        if len(beside) == 2:
                            self.assertLess(soft, max(beside) + .3)
                        if k > 2 and (x, y) in before:
                            self.assertLess(abs(soft - before[x, y]), 1.6, (start + k / 60, x, y))
                    before = dict(seen)
        finally:
            departures._Scene.pieces = inner
        self.assertGreater(letters, 5000)

    def scene(self, canvas, at):
        """The frame that was drawn last, to ask it where things are."""
        stage = self.stage(canvas)
        f, size = stage._frame(canvas, stage.seconds), math.exp(stage.camera.zoom)
        return departures._Scene(stage, f, stage._view(f, size * departures.breath(f.seconds)), size, stage.board.shot(at),
                                 stage.focus)

    @staticmethod
    def along(image, scene, row, column, down):
        """How bright the picture is along a line on the board, across the middle of one cell; None: outside of it."""
        view, x = scene.view, column + np.linspace(.2, .8, 25)
        y = row * PITCH + down
        depth = x * view.m13() + y * view.m23() + view.m33()
        across = (x * view.m11() + y * view.m21() + view.m31()) / depth
        height = (x * view.m12() + y * view.m22() + view.m32()) / depth
        if min(across.min(), height.min()) < 2 or across.max() > image.width() - 3 or height.max() > image.height() - 3:
            return None
        pixels = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.width(), 4)[..., :3]
        a, b = np.floor(across).astype(int), np.floor(height).astype(int)
        u, v = (across - a)[:, None], (height - b)[:, None]
        return ((pixels[b, a] * (1 - u) + pixels[b, a + 1] * u) * (1 - v)
                + (pixels[b + 1, a] * (1 - u) + pixels[b + 1, a + 1] * u) * v).mean(1)

    def test_a_rail_is_one_even_line_without_stairs(self):
        """Along a rail nothing changes from post to post, whatever its angle, in focus or out of it."""
        canvas, places, uneven = self.canvas(Player(), 1920, 1080), np.linspace(-1, 1, 25), {True: [], False: []}
        for k in range(round(7.4 * 30), round(11 * 30)):
            at = k / 30
            image = self.frame(canvas, at)
            if k % 12 or at < 8.8 or self.stage(canvas).crispness < 1:
                continue
            scene = self.scene(canvas, at)
            for row in range(scene.board.rows):
                still = {cell.x + i for cell, _, _, flutter in scene.board.faces(at, row) if flutter is None
                         for i in range(int(cell.wide))}
                for column in sorted(still):
                    for down in (departures.FOOT + .08, departures.FOOT + .11):
                        line = self.along(image, scene, row, column, down)
                        if line is not None:
                            soft = scene._softness(np.array([column + .5]), np.array([row * PITCH + down]))[0]
                            rest = line - np.polyval(np.polyfit(places, line, 2), places)
                            uneven[bool(soft < 2)].append(np.abs(rest).max())
        self.assertGreater(len(uneven[True]), 100)
        self.assertGreater(len(uneven[False]), 500)
        self.assertLess(np.quantile(uneven[False], .95), 1.9)
        self.assertLess(np.quantile(uneven[True], .95), 6.5)

    def test_a_rail_is_as_bright_at_every_size_a_cell_is_drawn(self):
        works = departures.Works(Store())
        works.allowance, found = 10 ** 9, []
        for size in departures.SIZES:
            image = works._cell(departures.BLANK, 0, size)
            pixels = departures._pixels(image)[..., :3].mean(-1)
            total = np.concatenate([[0.], pixels[:, size // 5:size * 4 // 5].mean(1).cumsum()])
            top, foot = np.interp([1.5 * size, 1.6 * size], np.arange(len(total)), total)
            found.append((foot - top) / (.1 * size))
        self.assertLess(max(found) / min(found), 1.1, found)

    def test_the_board_kept_from_frame_to_frame_is_as_if_drawn_anew(self):
        kept, anew = self.canvas(Player(), 800, 450), self.canvas(Player(), 800, 450)
        for start, stop in ((0., 1.), (3.2, 7.4), (8.4, 9.6), (11.6, 14.), (16.4, 18.)):
            for k in range(round(start * 30), round(stop * 30)):
                if k > round(start * 30):
                    self.stage(anew).works.known.clear()
                images = [self.frame(canvas, k / 30) for canvas in (kept, anew)]
                one, other = (np.frombuffer(image.constBits(), np.uint8).astype(int) for image in images)
                self.assertLess(np.abs(one - other).max(), 8, k / 30)
        self.assertTrue(self.stage(kept).works.known)

    def test_the_lamp_does_not_burn_into_half_cells_in_a_break(self):
        """Letters one and a half cells wide leave half cells at the end of a row; the lamp's light on them has to go again."""
        song = tuple(LyricLine(at, text) for at, text in ((1, "夜の光が静かに落ちて"), (3, "君と baby 歩く"), (5, "夢の中で会えたなら"),
                                                          (7, ""), (18, "終わり")))
        kept, anew = (self.canvas(Player(song, "夜 Night 夜"), 960, 540) for _ in range(2))
        halves, brightest = 0, 0
        for k in range(round(5.5 * 15), round(13.5 * 15)):
            images = []
            for canvas in (kept, anew):
                if canvas is anew and canvas.__dict__.get("_film"):
                    self.stage(anew).works.known.clear()
                images.append(self.frame(canvas, k / 15))
            one, other = (np.frombuffer(image.constBits(), np.uint8).astype(int) for image in images)
            self.assertLess(np.abs(one - other).max(), 16, k / 15)
            made = self.stage(kept).board
            halves += sum(cell.wide == .5 for row in range(made.rows) for cell in made.cells(made.page(k / 15), row))
            brightest = max(brightest, one.max())
        self.assertGreater(halves, 0)
        self.assertGreater(brightest, 60)

    def test_a_long_empty_flap_is_not_taken_for_three_short_ones(self):
        canvas = self.canvas(Player(), 640, 360)
        for k in range(20):
            self.frame(canvas, 3. + k / 30)
        scene = self.scene(canvas, 3.7)
        scene.glow, some = 0., next(piece for piece in scene.pieces(QTransform(), 1.) if piece.flutter is None)
        long, run = departures.Flap("", 3.), departures.EMPTY[0]
        pictures = []
        for faces in ((long, run), (run, long)):
            image = QImage(180, 192, QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(QColor("#050507"))
            p = QPainter(image)
            scene._draw(p, [some._replace(face=(flap, departures.WHITE), cell=replace(some.cell, wide=3., look=0), level=1.,
                                          place=(60., 0., 0., 60., 0., 96. * k), kept=60) for k, flap in enumerate(faces)], None, 60)
            p.end()
            pictures.append(departures._pixels(image).astype(int).copy())
        first, second = pictures
        self.assertGreater(np.abs(first[:96] - first[96:]).max(), 20)
        self.assertEqual(np.abs(first[:96] - second[96:]).max(), 0)

    def test_letters_in_focus_are_drawn_from_lettering_of_their_own_size(self):
        """Enlarged ones would be soft, most of all in the closest shots."""
        found, stood, drawn = {}, departures._Scene._stood, departures._Scene._draw

        def standing(scene, p, whole, pieces, size, shown=None):
            scene.wanted = size if shown is not None and any(piece.face[0].text for piece in pieces) else 0
            return stood(scene, p, whole, pieces, size, shown)

        def drawing(scene, p, pieces, veils=None, flat=0):
            if scene.wanted:
                found.setdefault(scene.shot.kind, []).append(scene.wanted / flat)
            return drawn(scene, p, pieces, veils, flat)
        canvas = self.canvas(Player(), 1920, 1080)
        with patch.object(departures._Scene, "_stood", standing), patch.object(departures._Scene, "_draw", drawing):
            for k in range(round(16.6 * 15), round(19.4 * 15)):
                self.frame(canvas, k / 15)
        self.assertIn("giant", found)
        for kind, enlarged in found.items():
            self.assertLess(np.median(enlarged), 1.2, kind)
            self.assertLess(max(enlarged), 1.5, kind)

    def test_a_letter_turns_white_without_a_flash_at_the_end(self):
        canvas = self.canvas(Player(), 1280, 720)
        for k in range(100):
            self.frame(canvas, 3. + k / 30)
        scene, pictures = self.scene(canvas, 6.3), []
        piece = next(piece for piece in scene.pieces(QTransform(), 1.)
                     if piece.face[1] == departures.SUNG and piece.flutter is None)
        piece = piece._replace(place=(60., 0., 0., 60., 0., 0.), size=60., kept=60, level=.86)
        for cooled in (.5, .998, 1.):
            scene._cooled = lambda _: cooled
            image = QImage(60, 96, QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(QColor("#050507"))
            p = QPainter(image)
            scene._draw(p, [piece], None, 60)
            p.end()
            pictures.append(departures._pixels(image).astype(int).copy())
        half, nearly, white = pictures
        self.assertLess(np.abs(nearly - white).max(), 4)
        self.assertGreater(np.abs(half - white).max(), 30)

    def test_the_rail_goes_on_under_letters_in_motion(self):
        """It has no part in what the flaps do: under them it is as bright and as sharp as beside them."""
        canvas, found = self.canvas(Player(), 1920, 1080), []
        for k in range(round(7.4 * 30), round(11 * 30)):
            at = k / 30
            image = self.frame(canvas, at)
            if at < 8.8 or self.stage(canvas).crispness < 1:
                continue
            scene = self.scene(canvas, at)
            for row in range(scene.board.rows - 1):
                cells = {cell.x: flutter for cell, _, _, flutter in scene.board.faces(at, row)}
                for x, flutter in cells.items():
                    soft = scene._softness(np.array([x - 1., x + 1.]), np.array([(row + .5) * PITCH] * 2)).max()
                    if flutter is None or soft > .2 or cells.get(x - 1, flutter) is not None:
                        continue
                    here, beside = (self.along(image, scene, row, column, departures.FOOT + .08) for column in (x, x - 1))
                    if here is not None and beside is not None:
                        found.append(here.mean() / beside.mean())
        self.assertGreater(len(found), 20)
        self.assertGreater(min(found), .8)
        self.assertLess(max(found), 1.25)

    def test_flaps_running_through_their_letters_are_as_clear_as_letters_at_rest(self):
        """They are in focus before they fall, drawn once more in full detail, and nothing smears them."""
        canvas, softest, shown = self.canvas(Player(), 1280, 720), [], []
        for k in range(round(8.6 * 60), round(11.6 * 60)):
            at = k / 60
            self.frame(canvas, at)
            if self.stage(canvas).crispness < 1:
                continue
            scene = self.scene(canvas, at)
            scene.pieces(QTransform(), 1.)
            crisp = dict(scene.crisp(1.))
            for number, piece in enumerate(scene.all):
                if piece.flutter is not None and piece.quick(at) and piece.flutter.faces[-1][1] == departures.SUNG \
                        and any(flap.text for flap, _ in departures.falling(piece.flutter, at)[:2]):
                    softest.append(piece.soft)
                    shown.append(min(crisp.get(number, (0.,))))
        self.assertGreater(len(shown), 200)
        self.assertLess(np.percentile(softest, 95), .6)
        self.assertGreater(np.percentile(shown, 5), .8)
        # The picture of a letter passed on the way is that of the same letter at rest.
        works, face = self.stage(canvas).works, (departures.Flap("K"), departures.SUNG)
        works.allowance = 10 ** 9
        self.assertEqual(works.cell(face, 0, 90, True), works.cell(face, 0, 90))

    def test_a_row_at_rest_is_remembered_only_as_long_as_it_rests(self):
        made, fresh = board(), board()
        rng = random.Random(5)
        places = [rng.uniform(-1, 26) for _ in range(500)] + [k / 30 for k in range(-20, 700)]
        for position in places:
            for row in range(made.rows):
                fresh._resting.clear()
                for together in (False, True):
                    self.assertEqual(made.faces(position, row, together=together),
                                     fresh.faces(position, row, together=together), (position, row))

    def test_smear_and_crisp_letters_come_and_go_over_several_frames(self):
        canvas, smears, crispness = self.canvas(Player(), 1280, 720), [], []
        whip = DeparturesStage.__dict__["_whip"]
        DeparturesStage._whip = staticmethod(lambda p, f, travel, scene: smears.append(math.hypot(*travel)))
        try:
            for k in range(round(1.5 * 60), round(20 * 60)):
                before = len(smears)
                self.frame(canvas, k / 60)
                if len(smears) == before:
                    smears.append(0.)
                crispness.append(self.stage(canvas).crispness)
        finally:
            DeparturesStage._whip = whip
        self.assertGreater(max(smears), 30)
        ends = [a for a, b in zip(smears, smears[1:]) if a and not b]
        self.assertLess(max(ends), 14)
        self.assertLess(max(abs(b - a) for a, b in zip(crispness, crispness[1:])), .3)

    def test_the_word_being_sung_is_in_focus_and_what_was_sung_is_not(self):
        canvas = self.canvas(Player(), 1280, 720)
        sharp, soft = [], []
        for k in range(round(8.6 * 60), round(12 * 60)):
            at = k / 60
            self.frame(canvas, at)
            stage = self.stage(canvas)
            shot = stage.board.shot(at)
            call = next((call for call in reversed(shot.calls) if call.begin <= at), None)
            if call is None:
                continue
            f = stage._frame(canvas, stage.seconds)
            scene = departures._Scene(stage, f, stage._view(f, math.exp(stage.camera.zoom)), math.exp(stage.camera.zoom),
                                      shot, stage.focus)
            y = (call.row + .5) * PITCH
            here = scene._softness(np.array([call.left + .5, call.right - .5]), np.array([y, y]))
            away = scene._softness(np.array([call.left + .5]), np.array([y - 3 * PITCH]))
            sharp.append(float(here.max()))
            soft.append(float(away.min()))
        self.assertGreater(len(sharp), 100)
        self.assertLess(max(sharp), .6)
        self.assertGreater(min(soft), 2.)

    def test_a_seek_lands_without_a_glide(self):
        here, there = self.canvas(Player()), self.canvas(Player())
        for k in range(20):
            self.frame(here, 4 + k / 60)
        for canvas in (here, there):
            self.frame(canvas, 17.8)
        one, two = self.stage(here).camera, self.stage(there).camera
        self.assertEqual((one.x, one.y, one.zoom), (two.x, two.y, two.zoom))
        self.assertAlmostEqual(one.roll, two.roll, 1)
        self.assertEqual(self.stage(here).turned, self.stage(there).turned)

    def test_reduced_motion_holds_still_and_words_are_there_at_once(self):
        canvas = self.canvas(Player(still=True))
        before, begun = self.frame(canvas, 17.59), self.frame(canvas, 17.6)
        self.assertNotEqual(before, begun)
        self.assertEqual(begun, self.frame(canvas, 17.9))
        made = self.stage(canvas).board
        for word, call in sung(made):
            for at, shown in ((word.begin - .01, False), (word.begin, True)):
                text = "".join(departures.at_rest(cell, at, True)[0][0].text for cell in made.shown(at, call.row, True)
                               if call.left <= cell.x < call.right)
                self.assertEqual(text == word.text.upper(), shown, (word.text, at))

    def test_a_click_on_a_row_finds_its_line(self):
        canvas = self.canvas(Player())
        for k in range(30):
            self.frame(canvas, 7.4 + k / 60)
        lines = {line for _, line in canvas._hit_rows}
        self.assertIn(2, lines)
        self.assertTrue(lines <= {1, 2, 3})
        stage = self.stage(canvas)
        self.assertTrue(any(line == 2 and box.contains(QPointF(320, 360 * .455)) for box, line in canvas._hit_rows),
                        (stage.camera.x, stage.camera.y))

    def test_a_new_song_starts_a_new_board(self):
        player = Player()
        canvas = self.canvas(player)
        self.frame(canvas, 7.)
        old = self.stage(canvas).board
        player.lyrics, player.track = Lyrics(list(SONG[:3])), Track("Another", "Someone", "", 60, 0, True, True)
        player.generation += 1
        self.frame(canvas, .1)
        self.assertIsNot(self.stage(canvas).board, old)
        self.assertIn("ANOTHER", " ".join(reading(self.stage(canvas).board, 2.).values()).replace("·", ""))

    def test_pictures_kept_stay_within_the_budget(self):
        canvas = self.canvas(Player(HURRIED), 960, 540)
        for k in range(240):
            self.frame(canvas, k / 24)
            store = self.stage(canvas).store
            self.assertLessEqual(store.pixels, store.budget)
        self.assertEqual(store.pixels, sum(image.width() * image.height() for image in store.items.values()))

    def test_flaps_run_through_nothing_when_a_song_has_no_other_such_letters(self):
        # The only wide letters are pictures, so there is nothing to run through but empty flaps.
        for lines in ((LyricLine(1, "🔥🔥 👨‍👩‍👧‍👦"),), (LyricLine(1, "夜"), LyricLine(3, "🎵🎵"))):
            canvas = self.canvas(Player(lines, "♪", ""), 320, 180)
            for k in range(120):
                self.frame(canvas, k / 30)

    def test_awkward_songs_and_sizes(self):
        shapes = (((640, 360), "immersive", True), ((420, 180), "immersive", False), ((40, 20), "immersive", True),
                  ((1, 1), "immersive", True), ((500, 110), "floating", False))
        for lines, title in ((AWKWARD, ""), ((LyricLine(0, "I"),), "x" * 200), ((LyricLine(0, "♪"),), "♪")):
            for (w, h), mode, page in shapes:
                canvas = self.canvas(Player(lines, title), w, h, mode, page)
                for at in (0., 1.6, 5.4, 9.7, 11.2, 12.4, 14.4, 20., 41., 55.):
                    self.frame(canvas, at)

    def test_on_the_desktop_only_the_flaps_are_drawn(self):
        canvas = self.canvas(Player(), 1000, 220, "floating", False)
        self.frame(canvas, 17.5)
        image = self.frame(canvas, 17.95)
        self.assertEqual(image.pixelColor(5, 5).alpha(), 0)
        self.assertEqual(image.pixelColor(500, 8).alpha(), 0)
        solid = [x for x in range(1000) if image.pixelColor(x, 130).alpha() > 250]
        self.assertGreater(len(solid), 300)
        self.assertGreater(max(image.pixelColor(x, 130).lightnessF() for x in solid), .5)


if __name__ == "__main__":
    unittest.main()
