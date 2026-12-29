"""Everything in Halo that scrolls glides to where it is going.

Qt moves a page by whole wheel steps. Here each step moves a target instead, and the page follows it on a
critically damped spring: quick ticks add up, a turn back answers at once, and the page never overshoots.
The same glide serves Page Up and Page Down, Home and End, and a click beside a scroll bar's handle.

What already moves finely is left alone: touchpads and free-spinning wheels go straight to the page, and a
dragged handle stays under the pointer. With Reduce motion on, everything lands where it is going at once.

wheel_guard adopts every scrolling widget as it first appears, so a new page needs nothing of its own.
"""
from contextlib import contextmanager
import math
from time import perf_counter

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QAbstractScrollArea, QAbstractSlider, QApplication,
                               QListWidget, QPlainTextEdit, QScrollArea, QTextEdit)


STIFFNESS = 24.         # per second; a single step is 95% done in a fifth of a second
FIRST_FRAME = .016
NOTCH = 120             # what one step of an ordinary wheel reports
FINE_STREAM = .15       # a touchpad's stream may hold a delta that looks like a notch
END_HOLD = .25          # a spin that reaches the end stops there, and doesn't run on into the page behind
Action = QAbstractSlider.SliderAction
STEPS = (Action.SliderSingleStepAdd, Action.SliderSingleStepSub, Action.SliderPageStepAdd, Action.SliderPageStepSub)
ENDS = (Action.SliderToMinimum, Action.SliderToMaximum)


def spring(gap, velocity, seconds):
    """The distance left to the target, and the speed towards it, after some seconds."""
    decay = math.exp(-STIFFNESS * seconds)
    lead = STIFFNESS * gap - velocity
    return (gap + lead * seconds) * decay, (velocity + STIFFNESS * lead * seconds) * decay


class Glide(QObject):
    """One scroll bar of one scrolling widget. It lives and ends with that widget."""

    def __init__(self, area, bar, reduced):
        super().__init__(area)
        self.area, self.bar, self.reduced = area, bar, reduced
        self.position = self.target = float(bar.value())
        self.velocity = 0.
        self._written = bar.value()
        self._stepped = self._fine_at = self._wheel_at = 0.
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self._tick)
        area.viewport().installEventFilter(self)
        bar.installEventFilter(self)
        bar.actionTriggered.connect(self._action)
        bar.sliderPressed.connect(self.stop)

    # --- motion ------------------------------------------------------------------------------

    def gliding(self):
        """Whether a glide is under way. Anything else that moves the bar ends it."""
        if self.timer.isActive() and self.bar.value() != self._written:
            self.stop()
        return self.timer.isActive()

    def stop(self):
        self.timer.stop()
        self.velocity = 0.

    def glide_to(self, target):
        target = float(min(self.bar.maximum(), max(self.bar.minimum(), target)))
        if self.reduced() or not self.area.isVisible():
            self.stop()
            self.bar.setValue(round(target))
            return
        moving = self.gliding()
        if not moving:
            self.position, self.velocity = float(self.bar.value()), 0.
        elif (target - self.position) * self.velocity < 0:
            self.velocity = 0.
        self.target = target
        if moving or target == self.position:
            return
        rate = self.area.screen().refreshRate() or 60.
        frame = max(4, int(1000 / rate))
        self._written = self.bar.value()
        self._stepped = perf_counter() - FIRST_FRAME        # the wheel itself already moves the page a little
        self.timer.start(frame)
        self._tick()

    def _tick(self):
        if not self.gliding():
            return
        now = perf_counter()
        seconds, self._stepped = min(.1, max(0., now - self._stepped)), now
        self.target = min(float(self.bar.maximum()), max(float(self.bar.minimum()), self.target))
        gap, self.velocity = spring(self.target - self.position, self.velocity, seconds)
        self.position = self.target - gap
        if abs(gap) < .5 and abs(self.velocity) < 30 or self.reduced() or not self.area.isVisible():
            self.stop()
            self.position = self.target
        self._written = round(self.position)
        self.bar.setValue(self._written)

    # --- what starts it ----------------------------------------------------------------------

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Wheel and self._wheel(obj, event):
            event.accept()
            return True
        return False

    def _wheel(self, obj, event):
        """Take an ordinary wheel step; False leaves the event to Qt."""
        delta = event.angleDelta()
        across = abs(delta.x()) > abs(delta.y())
        if obj is not self.bar and across != (self.bar.orientation() == Qt.Orientation.Horizontal):
            return False
        turned = delta.x() if across else delta.y()
        now = perf_counter()
        if (not event.pixelDelta().isNull() or event.phase() != Qt.ScrollPhase.NoScrollPhase
                or turned % NOTCH or now - self._fine_at < FINE_STREAM):
            self._fine_at = now
            self.stop()
            return False
        zooms = (isinstance(self.area, (QPlainTextEdit, QTextEdit))
                 and event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        if not turned or event.inverted() or zooms or self.reduced() or self.bar.isSliderDown():
            return False
        way = -1 if turned > 0 else 1
        moving = self.gliding()
        place = self.target if moving and (self.target - self.position) * way >= 0 else float(self.bar.value())
        if place >= self.bar.maximum() if way > 0 else place <= self.bar.minimum():
            held = moving or now - self._wheel_at < END_HOLD
            if held:
                self._wheel_at = now
            return held
        self._wheel_at = now
        page, lines = self.bar.pageStep(), QApplication.wheelScrollLines()
        by_page = event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        step = page if by_page or lines <= 0 else min(page, lines * self.bar.singleStep())
        self.glide_to(place - turned / NOTCH * step)
        return True

    def _action(self, action):
        """Page keys, Home and End, and clicks beside the handle: Qt has the new place, but hasn't gone there."""
        action = Action(action)
        if action not in STEPS + ENDS or self.reduced() or self.bar.isSliderDown() or not self.area.isVisible():
            return
        value, place = self.bar.value(), self.bar.sliderPosition()
        # A held click repeats until the handle reaches the pointer, so it can't run ahead of the handle.
        held = bool(QApplication.mouseButtons() & Qt.MouseButton.LeftButton)
        if action in STEPS and not held and self.gliding() and (self.target - value) * (place - value) > 0:
            place = self.target + place - value
        self.bar.setSliderPosition(value)
        self.glide_to(place)


def glides(area):
    return area.findChildren(Glide, options=Qt.FindChildOption.FindDirectChildrenOnly)


def adopt(area, reduced):
    """Make a scrolling widget glide."""
    if glides(area):
        return
    if isinstance(area, QAbstractItemView):         # these otherwise move by whole rows
        area.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        area.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    for bar in (area.verticalScrollBar(), area.horizontalScrollBar()):
        Glide(area, bar, reduced)


@contextmanager
def gliding(area):
    """Whatever Qt scrolls to inside this block is glided to instead of jumped to."""
    found = [(glide, glide.bar.value()) for glide in glides(area)] if area.isVisible() else []
    for glide, _ in found:
        if glide.gliding():
            glide.bar.setValue(round(glide.target))     # judge from where the page is going
    yield
    for glide, value in found:
        place = glide.bar.value()
        glide.bar.setValue(value)
        glide.glide_to(place)


class SmoothArea(QScrollArea):
    """A page that also glides when Tab moves to a control out of view."""

    def focusNextPrevChild(self, forward):
        with gliding(self):
            return super().focusNextPrevChild(forward)


class SmoothList(QListWidget):
    """A list that also glides when the arrow keys move to a row out of view."""

    def scrollTo(self, index, hint=QAbstractItemView.ScrollHint.EnsureVisible):
        with gliding(self):
            super().scrollTo(index, hint)
