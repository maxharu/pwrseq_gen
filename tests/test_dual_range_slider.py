"""Tests for gui/qt/dual_range_slider.py：Take 全 AND/OR 的上下界雙把手滑桿（上界在左、下界在右）。"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from gui.qt.dual_range_slider import (
    MAX_STEPS,
    DualRangeSlider,
    slider_steps,
    step_to_value,
    value_to_step,
)

_HANDLE_RADIUS = 6  # 與 widget 內的把手半徑一致（測試以像素定位把手）


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def slider(qapp):
    # top = 9（Max=10）：一格一值，格數 9；鏡射後左端＝9（不限上界），右端＝0
    widget = DualRangeSlider(9)
    widget.setFixedWidth(300)
    widget.show()
    QTest.qWaitForWindowExposed(widget)
    yield widget
    widget.close()
    widget.deleteLater()


def _x(widget: DualRangeSlider, value_step: int, top: int = 9) -> int:
    """數值格數 → 像素 x：value_step 越大越靠左（上界在左、下界在右）。"""
    steps = slider_steps(top)
    track = widget.width() - 2 * _HANDLE_RADIUS
    return round(_HANDLE_RADIUS + (steps - value_step) * track / steps)


def _center_y(widget: DualRangeSlider) -> int:
    return widget.height() // 2


class TestMapping:
    def test_one_step_per_value_when_top_within_limit(self):
        assert slider_steps(5) == 5
        assert slider_steps(MAX_STEPS) == MAX_STEPS
        for value in range(6):
            assert value_to_step(value, 5) == value
            assert step_to_value(value, 5) == value

    def test_steps_capped_at_limit_when_top_is_large(self):
        assert slider_steps(249) == MAX_STEPS

    def test_top_value_is_unlimited_for_large_top(self):
        # Max=250 → top=249：最大格（畫面最左）必須對應 249（＝不限上界）
        assert step_to_value(MAX_STEPS, 249) == 249
        assert value_to_step(249, 249) == MAX_STEPS

    def test_zero_top_has_no_movement(self):
        assert slider_steps(0) == 0
        assert value_to_step(0, 0) == 0
        assert step_to_value(0, 0) == 0


class TestDualRangeSlider:
    def test_set_values_does_not_emit(self, slider):
        emitted = []
        slider.rangeChanged.connect(lambda lo, up: emitted.append((lo, up)))
        slider.set_values(2, 6)
        assert emitted == []

    def test_drag_lower_handle_emits_new_lower(self, slider):
        emitted = []
        slider.rangeChanged.connect(lambda lo, up: emitted.append((lo, up)))
        slider.set_values(0, 9)
        y = _center_y(slider)
        QTest.mousePress(slider, Qt.LeftButton, Qt.NoModifier, QPoint(_x(slider, 0), y))
        QTest.mouseMove(slider, QPoint(_x(slider, 4), y))
        QTest.mouseRelease(slider, Qt.LeftButton, Qt.NoModifier, QPoint(_x(slider, 4), y))
        assert emitted[-1] == (4, 9)

    def test_dragging_lower_past_upper_pushes_upper_handle(self, slider):
        emitted = []
        slider.rangeChanged.connect(lambda lo, up: emitted.append((lo, up)))
        slider.set_values(2, 4)
        y = _center_y(slider)
        QTest.mousePress(slider, Qt.LeftButton, Qt.NoModifier, QPoint(_x(slider, 2), y))
        QTest.mouseMove(slider, QPoint(_x(slider, 7), y))
        QTest.mouseRelease(slider, Qt.LeftButton, Qt.NoModifier, QPoint(_x(slider, 7), y))
        # 上界不會小於下界：拖過上界時，下界停在原地、上界接續移動
        assert emitted[-1] == (2, 7)
        assert all(lo <= up for lo, up in emitted)

    def test_dragging_upper_below_lower_pushes_lower_handle(self, slider):
        emitted = []
        slider.rangeChanged.connect(lambda lo, up: emitted.append((lo, up)))
        slider.set_values(3, 6)
        y = _center_y(slider)
        QTest.mousePress(slider, Qt.LeftButton, Qt.NoModifier, QPoint(_x(slider, 6), y))
        QTest.mouseMove(slider, QPoint(_x(slider, 1), y))
        QTest.mouseRelease(slider, Qt.LeftButton, Qt.NoModifier, QPoint(_x(slider, 1), y))
        assert emitted[-1] == (1, 6)
        assert all(lo <= up for lo, up in emitted)

    def test_upper_dragged_to_leftmost_means_top_value(self, slider):
        # 最左端＝不限上界（top），因此上界拖到最左要發出 9
        emitted = []
        slider.rangeChanged.connect(lambda lo, up: emitted.append((lo, up)))
        slider.set_values(0, 4)
        y = _center_y(slider)
        QTest.mousePress(slider, Qt.LeftButton, Qt.NoModifier, QPoint(_x(slider, 4), y))
        QTest.mouseMove(slider, QPoint(_x(slider, 9), y))
        QTest.mouseRelease(slider, Qt.LeftButton, Qt.NoModifier, QPoint(_x(slider, 9), y))
        assert emitted[-1] == (0, 9)

    def test_click_moves_nearest_handle(self, slider):
        emitted = []
        slider.rangeChanged.connect(lambda lo, up: emitted.append((lo, up)))
        slider.set_values(1, 8)
        y = _center_y(slider)
        QTest.mouseClick(slider, Qt.LeftButton, Qt.NoModifier, QPoint(_x(slider, 7), y))
        assert emitted[-1] == (1, 7)
        QTest.mouseClick(slider, Qt.LeftButton, Qt.NoModifier, QPoint(_x(slider, 2), y))
        assert emitted[-1] == (2, 7)

    def test_default_active_handle_is_upper_and_left_moves_it_up(self, slider):
        emitted = []
        slider.rangeChanged.connect(lambda lo, up: emitted.append((lo, up)))
        slider.set_values(2, 5)
        QTest.keyClick(slider, Qt.Key_Left)  # 往左＝數值變大
        assert emitted[-1] == (2, 6)
        for _ in range(10):
            QTest.keyClick(slider, Qt.Key_Left)
        assert emitted[-1] == (2, 9)  # 不超過 top（不限上界）
        for _ in range(10):
            QTest.keyClick(slider, Qt.Key_Right)
        assert emitted[-1] == (2, 2)  # 上界不可低於下界

    def test_right_moves_active_lower_handle_down(self, slider):
        emitted = []
        slider.rangeChanged.connect(lambda lo, up: emitted.append((lo, up)))
        slider.set_values(2, 5)
        QTest.keyClick(slider, Qt.Key_Tab)  # 切到下界
        QTest.keyClick(slider, Qt.Key_Right)  # 往右＝數值變小
        assert emitted[-1] == (1, 5)
        for _ in range(10):
            QTest.keyClick(slider, Qt.Key_Right)
        assert emitted[-1] == (0, 5)  # 下界不可低於 0

    def test_page_keys_move_active_handle_by_ten(self, slider):
        emitted = []
        slider.rangeChanged.connect(lambda lo, up: emitted.append((lo, up)))
        slider.set_values(0, 9)
        QTest.keyClick(slider, Qt.Key_PageDown)  # 上界 -10，受下界限制
        assert emitted[-1] == (0, 0)
        QTest.keyClick(slider, Qt.Key_PageUp)  # 上界 +10，受 top 限制
        assert emitted[-1] == (0, 9)

    def test_tab_switches_active_handle_to_lower_then_leaves(self, slider):
        emitted = []
        slider.rangeChanged.connect(lambda lo, up: emitted.append((lo, up)))
        slider.set_values(2, 5)
        QTest.keyClick(slider, Qt.Key_Tab)
        QTest.keyClick(slider, Qt.Key_Right)
        assert emitted[-1] == (1, 5)

    def test_home_and_end_move_active_handle_to_visual_ends(self, slider):
        emitted = []
        slider.rangeChanged.connect(lambda lo, up: emitted.append((lo, up)))
        slider.set_values(2, 5)
        QTest.keyClick(slider, Qt.Key_Home)  # 上界移到最左（top）
        assert emitted[-1] == (2, 9)
        QTest.keyClick(slider, Qt.Key_End)  # 上界移到最右，受下界限制
        assert emitted[-1] == (2, 2)
