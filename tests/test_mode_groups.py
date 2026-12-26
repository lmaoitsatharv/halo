"""Rooms and lyric styles come in groups, which every mode names for itself."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint, QPointF, QRect, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from qt_support import ensure_system_fonts
from halo import immersive, mode_catalog, theme
from halo.app import Controller, MainWindow
from halo.mode_catalog import Mode, all_modes, find_mode
from halo.mode_library import ModeLibrary
from halo.room_menu import MenuEntry, RoomMenu, grouped
from tests.test_mode_library_ui import LibraryController

ROOMS = {
    "Listening room": ["Listening room", "Cinema", "Flow", "Cassette", "Poster wall", "Gallery"],
    "Lyrics only": ["Lyrics only", "Flow lyrics", "Reflection wallpaper"],
    "Scenes": ["Vinyl", "Horizon", "Deep space"],
}
STYLES = {
    "Whole lines": ["Ship", "Neon"],
    "Word by word": ["Fisheye", "Cascade", "Starline", "Impact"],
    "Edits": ["Code", "Code colour", "Marker", "Departures", "Opening titles", "Cutout", "Phone", "Afterimage", "Strata"],
}


def screen_of(area):
    """Have menus open on a screen of this size, whatever screen the tests run on (it is 800 wide without one)."""
    screen = SimpleNamespace(availableGeometry=lambda: QRect(area))
    return patch("halo.room_menu.QGuiApplication", SimpleNamespace(screenAt=lambda point: screen, primaryScreen=lambda: screen))


def by_group(kind):
    groups = {}
    for spec in all_modes():
        if spec.kind == kind:
            groups.setdefault(spec.group, []).append(spec.title)
    return groups


class GroupTests(unittest.TestCase):
    def test_every_room_and_lyric_style_names_its_group(self):
        for kind, wanted in (("scenes", ROOMS), ("lyrics", STYLES)):
            found = by_group(kind)
            self.assertNotIn("", found, "a mode lost its group where it is defined")
            for group, titles in wanted.items():
                for title in titles:
                    self.assertIn(title, found[group])

    def test_a_mode_still_unpacks_as_key_title_and_description(self):
        key, title, description = Mode("a", "A", "First.", "Edits")
        self.assertEqual((key, title, description), Mode("a", "A", "First."))

    def test_rows_group_themselves_and_the_rest_follow(self):
        row = lambda name: MenuEntry("radio", name, checked=lambda: name == "b")
        rows = grouped([("One", row("a")), ("", row("loose")), ("Two", row("b")), ("One", row("c"))])
        self.assertEqual([(entry.kind, entry.text) for entry in rows],
                         [("submenu", "One"), ("submenu", "Two"), ("separator", ""), ("radio", "loose")])
        self.assertEqual([entry.text for entry in rows[0].submenu()], ["a", "c"])
        self.assertEqual([entry.is_on() for entry in rows], [False, True, False, False])
        # Nothing to tell apart: a plain list, with or without a name for it.
        for group in ("", "One"):
            self.assertEqual([entry.kind for entry in grouped([(group, row("a")), (group, row("b"))])], ["radio", "radio"])


class GroupedMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        ensure_system_fonts()

    def start(self, **saved):
        scratch = Path(__file__).resolve().parents[1] / ".cache"
        scratch.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(prefix="halo-mode-groups-", dir=scratch)
        settings = QSettings(str(Path(self.temp.name) / "settings.ini"), QSettings.Format.IniFormat)
        for name, value in {"glow": False, "floating": False, "appearance": "light", **saved}.items():
            settings.setValue(name, value)
        self.c = Controller(settings, offline=True)
        self.c.timer.stop()
        self.c.set_demo(True)
        self.c.tick()
        theme.apply(False)
        self.window = MainWindow(self.c)
        self.window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.window.draw_timer.stop()
        self.window.show()
        self.window.resize(960, 640)
        QTest.qWait(30)
        self.room = self.window.immersive
        self.addCleanup(self.finish)

    def finish(self):
        if self.room.menu_open():
            self.room.menu.close()
        self.window.exiting = True
        self.window.hide()
        self.window.tray.hide()
        self.room.media_background.close()
        self.c.close()
        self.c.audio.thread.join(1)
        for widget in (self.window.overlay, *self.window.edges, self.window):
            widget.hide()
            widget.deleteLater()
        QApplication.processEvents()
        QTest.qWait(60)
        self.temp.cleanup()

    def open(self, *path):
        """Open the menu and hover down a path of rows; the last box opened."""
        if self.room.menu_open():
            self.room.menu.close()
        self.room._menu_closed_at = 0.
        self.room.open_menu()
        menu = self.room.menu
        for text in path:
            index = [entry.text for entry in menu.entries].index(text)
            menu._hover_at(dict(menu.rows())[index].center().toPoint())
            menu = menu.child
        return menu

    def rows(self, menu):
        return [entry.text for entry in menu.entries]

    def test_a_saved_choice_still_opens_and_the_dots_lead_to_it(self):
        self.start(immersive_mode="flow_lyrics", lyric_style="lyric_strata")
        self.assertEqual((self.c.immersive_mode, self.c.lyric_style), ("flow_lyrics", "lyric_strata"))
        for row, group, name in (("Room", "Lyrics only", "Flow lyrics"), ("Lyric style", "Edits", "Strata")):
            for path, wanted in (((row,), group), ((row, group), name)):
                box = self.open(*path)
                self.assertEqual([entry.text for entry in box.entries if entry.is_on()], [wanted])

    def test_an_added_mode_lands_in_its_group_and_leaves_it(self):
        self.start()
        self.assertEqual(self.rows(self.open("Room")), ["Listening room", "Lyrics only", "Scenes"])
        self.assertEqual(self.rows(self.open("Lyric style")), ["Whole lines", "Word by word", "Edits"])
        self.assertNotIn("Neon", self.rows(self.open("Lyric style", "Whole lines")))
        self.c.add_mode("lyrics", "lyric_neon")
        self.assertEqual(self.rows(self.open("Lyric style", "Whole lines")), ["Ship", "Neon"])
        self.c.remove_mode("lyrics", "lyric_neon")
        self.assertEqual(self.rows(self.open("Lyric style", "Whole lines")), ["Ship"])

    def test_a_new_mode_needs_no_menu_edit_with_or_without_a_group(self):
        extra = (Mode("new_scene", "Lighthouse", "A new one.", "Scenes"), Mode("new_loose", "Attic", "Another."),
                 ("new_plain", "Cellar", "As modes used to be written."))
        base = {**mode_catalog.BASE_MODE_KEYS, "scenes": mode_catalog.BASE_MODE_KEYS["scenes"] + tuple(m[0] for m in extra)}
        all_modes.cache_clear()
        self.addCleanup(all_modes.cache_clear)
        with patch.object(immersive, "IMMERSIVE_SCENES", immersive.IMMERSIVE_SCENES + extra), \
                patch.object(mode_catalog, "BASE_MODE_KEYS", base):
            self.start()
            self.assertEqual(self.rows(self.open("Room")), ["Listening room", "Lyrics only", "Scenes", "", "Attic", "Cellar"])
            self.assertIn("Lighthouse", self.rows(self.open("Room", "Scenes")))
        all_modes.cache_clear()

    def test_three_boxes_stand_side_by_side_inside_the_smallest_window(self):
        self.start(added_modes='{"lyrics": ["lyric_afterimage", "lyric_strata"], "scenes": [], "halo": []}')
        self.window.app_stack.setCurrentWidget(self.room)
        QTest.qWait(30)
        area = self.window.rect().translated(self.window.mapToGlobal(QPoint(0, 0)))
        self.enterContext(screen_of(area))
        for row, groups in (("Room", ROOMS), ("Lyric style", STYLES)):
            for group in groups:
                last = self.open(row, group)
                boxes = [menu.panel().translated(QPointF(menu.mapToGlobal(QPoint(0, 0)))) for menu in last.chain()]
                self.assertEqual(len(boxes), 3)
                for left, right in zip(boxes, boxes[1:]):
                    self.assertGreaterEqual(right.left(), left.right() - 4)
                self.assertLessEqual(boxes[-1].right(), area.right())
                self.assertLessEqual(max(box.bottom() for box in boxes), area.bottom())


    def test_without_room_on_the_right_the_third_box_opens_on_the_left(self):
        self.start()
        self.window.app_stack.setCurrentWidget(self.room)
        QTest.qWait(30)
        area = QRect(self.window.mapToGlobal(QPoint(0, 0)), self.window.size())
        area.setWidth(800)
        self.enterContext(screen_of(area))
        rooms = self.open("Room", "Listening room")
        groups = rooms.parent_menu
        left, right = (menu.panel().translated(QPointF(menu.mapToGlobal(QPoint(0, 0)))) for menu in (rooms, groups))
        self.assertLessEqual(left.right(), right.left() + 8)
        self.assertGreaterEqual(left.left(), area.left())
        # It lies over the first box: the pointer is in the third one there, and a choice still works.
        spot = rooms.mapToGlobal(dict(rooms.rows())[1].center().toPoint())
        self.assertIs(self.room.menu._menu_at(spot), rooms)
        rooms._hover_at(rooms.mapFromGlobal(spot))
        self.assertIs(groups.child, rooms)
        rooms.activate(rooms.hover)
        self.assertEqual(self.c.immersive_mode, "cinema")


class ThirdBoxAimTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_a_diagonal_from_the_second_box_to_the_third_keeps_it_open(self):
        host = QWidget()
        host.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        host.show()
        self.addCleanup(host.deleteLater)
        many = lambda: [MenuEntry("radio", f"Style {n}") for n in range(9)]
        groups = lambda: [MenuEntry("submenu", name, submenu=many) for name in ("Whole lines", "Word by word", "Edits")]
        menu = RoomMenu(lambda: [MenuEntry("submenu", "Lyric style", submenu=groups), MenuEntry("action", "Browse")], host)
        menu.open_at(QPoint(60, 60))
        self.addCleanup(menu.close)
        menu._hover_at(dict(menu.rows())[0].center().toPoint())
        second = menu.child
        row = dict(second.rows())[0]
        start = QPointF(row.right() - 40, row.center().y())
        second._hover_at(start.toPoint())
        third = second.child
        # Down and across, over "Word by word" and "Edits", to a row low in the third box.
        target = QPointF(second.mapFromGlobal(third.mapToGlobal(dict(third.rows())[4].center().toPoint())))
        crossed = set()
        for step in range(1, 25):
            point = (start + (target - start) * step / 24).toPoint()
            under = menu._menu_at(second.mapToGlobal(point))
            if under is second:
                crossed.add(second.row_at(point))
            if under is not None:
                under._hover_at(under.mapFromGlobal(second.mapToGlobal(point)))
            self.assertIs(menu.child, second)
            self.assertIs(second.child, third, step)
        self.assertGreater(len(crossed - {0}), 0)
        self.assertEqual(third.hover, 4)
        self.assertEqual((menu.hover, second.hover), (0, 0))
        # Straight down in the second box switches at once.
        second._hover_at(dict(second.rows())[0].center().toPoint())
        second._hover_at(dict(second.rows())[1].center().toPoint())
        self.assertEqual(second.child.owner_index, 1)


class GroupedLibraryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.owner = QWidget()
        self.owner.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.c = LibraryController()
        self.library = ModeLibrary(self.owner, self.c)
        self.library.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)

    def tearDown(self):
        self.library.hide()
        self.library.deleteLater()
        self.owner.deleteLater()
        self.app.processEvents()

    def sections(self, kind):
        """The page read from the top: each heading with the cards under it."""
        self.library.open_page(kind)
        self.app.processEvents()
        found, titles = {}, {card: card.spec.title for card in self.library.cards.values()}
        grid = self.library.grid
        places = sorted((grid.getItemPosition(i)[:2], grid.itemAt(i).widget()) for i in range(grid.count()))
        heading = None
        for _, widget in places:
            self.assertTrue(widget.isVisible())
            if widget in titles:
                found.setdefault(heading, set()).add(titles[widget])
            else:
                heading = widget.text()
        return found

    def test_browse_modes_has_the_menus_groups(self):
        for kind, wanted in (("scenes", ROOMS), ("lyrics", STYLES)):
            sections = self.sections(kind)
            self.assertEqual(list(sections), list(wanted))
            self.assertEqual(sections, {group: set(titles) for group, titles in by_group(kind).items()})
        # The lights are one plain list, here as in the menu.
        self.assertEqual(list(self.sections("halo")), [None])
        self.assertEqual(list(self.sections("all")), [*("Lyrics · " + group for group in STYLES),
                                                      *("Immersive · " + group for group in ROOMS), "Halo light"])

    def test_a_group_can_be_searched_and_an_emptied_one_loses_its_heading(self):
        self.library.open_page("scenes")
        self.library.search.setText("scenes")
        self.app.processEvents()
        self.assertEqual({spec.title for spec in self.library.filtered_specs}, set(ROOMS["Scenes"]))
        self.assertEqual([label.text() for label in self.library.group_labels.values() if label.isVisible()], ["Scenes"])

    def test_adding_a_mode_says_where_it_went(self):
        self.library.open_page("lyrics")
        self.library.select_mode(find_mode("lyrics", "lyric_strata"), animate=False)
        self.library.add_selected()
        self.assertIn("under Edits", self.library.status_label.text())


if __name__ == "__main__":
    unittest.main()
