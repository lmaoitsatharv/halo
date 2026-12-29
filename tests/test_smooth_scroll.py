"""Scrolling glides everywhere: wheel steps, page keys and reveals, but never touchpads or a dragged handle."""
import time
import unittest

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QLineEdit, QTextEdit, QVBoxLayout, QWidget)

from halo import smooth_scroll
from halo.smooth_scroll import Glide, SmoothArea, SmoothList, glides, spring
from halo.wheel_guard import install


class SpringTests(unittest.TestCase):
    def test_it_closes_in_without_passing_the_target_at_any_frame_rate(self):
        for rate in (30, 60, 144):
            gap, speed, seconds = 100., 0., 0.
            while seconds < .5:
                last = gap
                gap, speed = spring(gap, speed, 1 / rate)
                seconds += 1 / rate
                self.assertGreaterEqual(gap, 0.)
                self.assertLess(gap, last)
            self.assertLess(gap, .5)

    def test_the_frame_rate_does_not_change_the_motion(self):
        one = spring(100., 200., .1)
        many = 100., 200.
        for _ in range(10):
            many = spring(*many, .01)
        self.assertAlmostEqual(one[0], many[0], places=6)
        self.assertAlmostEqual(one[1], many[1], places=6)


class ScrollCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.reduced = False
        self.root = QWidget()
        self.guard = install(self.root, lambda: self.reduced)
        self.root.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.layout = QVBoxLayout(self.root)

    def tearDown(self):
        self.root.hide()
        self.root.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def show(self, *widgets):
        for widget in widgets:
            self.layout.addWidget(widget)
        self.root.resize(400, 400)
        self.root.show()
        self.app.processEvents()

    def page(self, height=4000):
        area = SmoothArea()
        content = QWidget()
        content.setFixedHeight(height)
        area.setWidgetResizable(True)
        area.setWidget(content)
        self.show(area)
        return area, area.verticalScrollBar()

    def wheel(self, widget, angle=-120, pixels=QPoint()):
        at = QPointF(widget.mapTo(widget.window(), widget.rect().center())) * widget.devicePixelRatio()
        QTest.wheelEvent(widget.window().windowHandle(), at, QPoint(0, angle), pixels)

    def settle(self, area):
        end = time.monotonic() + 3
        while any(glide.gliding() for glide in glides(area)):
            self.assertLess(time.monotonic(), end, "the glide never ended")
            QTest.qWait(5)

    def notch(self, bar):
        return min(bar.pageStep(), self.app.wheelScrollLines() * bar.singleStep())


class WheelTests(ScrollCase):
    def test_a_step_glides_the_same_distance_it_used_to_jump(self):
        area, bar = self.page()
        seen = []
        bar.valueChanged.connect(seen.append)
        self.wheel(area.viewport())
        self.assertGreater(bar.value(), 0)              # it answers at once
        self.assertLess(bar.value(), self.notch(bar) / 2)
        self.settle(area)
        self.assertEqual(bar.value(), self.notch(bar))
        self.assertGreater(len(seen), 4)
        self.assertEqual(seen, sorted(seen))

    def test_quick_steps_add_up(self):
        area, bar = self.page()
        for _ in range(6):
            self.wheel(area.viewport())
            QTest.qWait(10)
        self.settle(area)
        self.assertEqual(bar.value(), 6 * self.notch(bar))

    def test_turning_back_answers_at_once(self):
        area, bar = self.page()
        bar.setValue(1000)
        for _ in range(8):
            self.wheel(area.viewport())
        QTest.qWait(60)
        turned, seen = bar.value(), []
        self.assertGreater(turned, 1000)
        bar.valueChanged.connect(seen.append)
        self.wheel(area.viewport(), 120)
        self.settle(area)
        peak = max([turned, *seen])                     # a frame may pass before the step arrives
        after = seen[seen.index(peak) + 1:] if peak in seen else seen
        self.assertEqual(after, sorted(after, reverse=True))
        self.assertLessEqual(len(seen) - len(after), 3)
        self.assertAlmostEqual(bar.value(), peak - self.notch(bar), delta=15)

    def test_it_stops_at_the_end(self):
        area, bar = self.page(700)
        for _ in range(30):
            self.wheel(area.viewport())
        self.settle(area)
        self.assertEqual(bar.value(), bar.maximum())

    def test_a_touchpad_moves_the_page_directly(self):
        area, bar = self.page()
        for _ in range(4):
            self.wheel(area.viewport(), -30)
        self.assertFalse(any(glide.gliding() for glide in glides(area)))
        self.assertEqual(bar.value(), self.notch(bar))
        self.wheel(area.viewport(), -120)               # a fast swipe can add up to a whole step
        self.assertEqual(bar.value(), 2 * self.notch(bar))

    def test_a_touchpad_takes_over_from_a_glide(self):
        area, bar = self.page()
        for _ in range(5):
            self.wheel(area.viewport())
        QTest.qWait(30)
        self.wheel(area.viewport(), -60)
        place = bar.value()
        QTest.qWait(60)
        self.assertEqual(bar.value(), place)

    def test_reduced_motion_lands_at_once(self):
        area, bar = self.page()
        self.reduced = True
        self.wheel(area.viewport())
        self.assertEqual(bar.value(), self.notch(bar))
        QTest.keyClick(area, Qt.Key.Key_PageDown)
        self.assertEqual(bar.value(), self.notch(bar) + bar.pageStep())

    def test_a_list_inside_a_page_holds_the_spin_that_reached_its_end(self):
        inner = SmoothList()
        inner.addItems([f"Row {n}" for n in range(30)])
        inner.setFixedHeight(150)
        area = SmoothArea()
        content = QWidget()
        content.setFixedHeight(3000)
        QVBoxLayout(content).addWidget(inner, 0, Qt.AlignmentFlag.AlignTop)
        area.setWidgetResizable(True)
        area.setWidget(content)
        self.show(area)
        for _ in range(40):
            self.wheel(inner.viewport())
        self.settle(inner)
        self.assertEqual(inner.verticalScrollBar().value(), inner.verticalScrollBar().maximum())
        self.assertEqual(area.verticalScrollBar().value(), 0)
        QTest.qWait(round(smooth_scroll.END_HOLD * 1000) + 40)
        self.wheel(inner.viewport())                    # a new spin moves the page behind
        self.settle(area)
        self.assertGreater(area.verticalScrollBar().value(), 0)


class OtherWaysTests(ScrollCase):
    def test_page_keys_and_ends_glide(self):
        area, bar = self.page()
        QTest.keyClick(area, Qt.Key.Key_PageDown)
        self.assertLess(bar.value(), bar.pageStep() / 2)
        QTest.keyClick(area, Qt.Key.Key_PageDown)
        self.settle(area)
        self.assertEqual(bar.value(), 2 * bar.pageStep())
        bar.triggerAction(bar.SliderAction.SliderToMaximum)
        self.assertLess(bar.value(), bar.maximum())
        self.settle(area)
        self.assertEqual(bar.value(), bar.maximum())

    def test_moving_the_bar_itself_ends_the_glide(self):
        area, bar = self.page()
        for _ in range(5):
            self.wheel(area.viewport())
        bar.setValue(2000)
        QTest.qWait(80)
        self.assertEqual(bar.value(), 2000)
        self.wheel(area.viewport())
        QTest.qWait(20)
        bar.setSliderDown(True)
        bar.setSliderPosition(500)
        QTest.qWait(60)
        self.assertEqual(bar.value(), 500)
        bar.setSliderDown(False)

    def test_holding_the_groove_stops_at_the_pointer(self):
        area, bar = self.page(12000)
        at = QPoint(bar.width() // 2, bar.height() // 2)
        QTest.mousePress(bar, Qt.MouseButton.LeftButton, pos=at)
        QTest.qWait(3200)
        QTest.mouseRelease(bar, Qt.MouseButton.LeftButton, pos=at)
        self.settle(area)
        self.assertAlmostEqual(bar.value(), bar.maximum() / 2, delta=2 * bar.pageStep())

    def test_tab_glides_to_a_control_out_of_view(self):
        area, bar = self.page()
        first, last = QLineEdit(area.widget()), QLineEdit(area.widget())
        first.move(10, 10)
        last.move(10, 1500)
        first.show()
        last.show()
        self.root.activateWindow()
        first.setFocus()
        area.focusNextPrevChild(True)
        self.assertIs(self.root.focusWidget(), last)
        self.assertLess(bar.value(), 600)
        self.settle(area)
        self.assertTrue(area.viewport().rect().contains(last.mapTo(area.viewport(), last.rect().center())))

    def test_arrow_keys_glide_through_a_list(self):
        rows = SmoothList()
        rows.addItems([f"Row {n}" for n in range(60)])
        self.show(rows)
        rows.setCurrentRow(40)
        self.assertLess(rows.verticalScrollBar().value(), rows.verticalScrollBar().maximum() / 3)
        self.settle(rows)
        self.assertTrue(rows.viewport().rect().contains(rows.visualItemRect(rows.item(40))))


class AdoptionTests(ScrollCase):
    def test_every_scrolling_widget_is_adopted_as_it_appears(self):
        area, _ = self.page()
        text = QTextEdit()
        text.setPlainText("\n".join(map(str, range(300))))
        rows = SmoothList()
        self.show(text, rows)
        for widget in (area, text, rows):
            self.assertEqual(len(glides(widget)), 2, type(widget).__name__)
        self.assertEqual(rows.verticalScrollMode(), QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.wheel(text.viewport())
        self.assertGreater(text.verticalScrollBar().value(), 0)
        self.assertLess(text.verticalScrollBar().value(), self.notch(text.verticalScrollBar()))

    def test_a_long_dropdown_glides_and_opens_on_its_choice(self):
        combo = QComboBox()
        combo.setMaxVisibleItems(8)
        combo.setStyleSheet("QComboBox { combobox-popup: 0; }")
        combo.addItems([f"Choice {n}" for n in range(60)])
        combo.setCurrentIndex(30)
        self.show(combo)
        combo.view().window().setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        combo.showPopup()
        self.app.processEvents()
        view = combo.view()
        self.assertEqual(len(glides(view)), 2)
        self.assertTrue(view.viewport().rect().contains(view.visualRect(combo.model().index(30, 0)).center()))
        bar = view.verticalScrollBar()
        start = bar.value()
        at = QPointF(view.viewport().rect().center())
        QApplication.sendEvent(view.viewport(), QWheelEvent(
            at, QPointF(view.viewport().mapToGlobal(at.toPoint())), QPoint(), QPoint(0, -120), Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))
        self.assertLess(bar.value() - start, self.notch(bar) / 2)
        self.settle(view)
        self.assertEqual(bar.value() - start, self.notch(bar))
        self.assertEqual(combo.currentIndex(), 30)
        combo.hidePopup()

    def test_closing_a_page_mid_glide_is_safe(self):
        area, _ = self.page()
        self.wheel(area.viewport())
        self.assertTrue(area.findChildren(Glide))
        area.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QTest.qWait(40)


if __name__ == "__main__":
    unittest.main()
