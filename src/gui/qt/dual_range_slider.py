"""Take 全 AND/OR 的上下界雙把手滑桿。

值域為整數 0..top（top = 維度最大值 − 1）。畫面為鏡射：最左端（top）代表「不限上界」，最右端（0）為最小下界。
上界把手在左、下界把手在右。
- top ≤ 100：一格一值。
- top > 100：等比映射到 100 格；精確值由旁邊的數值框輸入。

上界不會小於下界：拖過另一把手時，由被拖的把手接續移動（另一把手停住）。
鍵盤（跟畫面方向）：Tab 先到上界再到下界（Shift+Tab 反向）；←／↑ 增加數值（往左）、→／↓ 減少數值（往右）；
PageUp／PageDown 移動十格；Home 移到最左、End 移到最右（受另一把手限制）。
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QFocusEvent, QKeyEvent, QMouseEvent, QPainter, QPalette, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

MAX_STEPS = 100
_HANDLE_RADIUS = 6
_PAGE_STEP = 10


def slider_steps(top: int) -> int:
    """滑桿格數：top ≤ 100 時等於 top（一格一值）；否則固定 MAX_STEPS 格。"""
    return min(top, MAX_STEPS)


def value_to_step(value: int, top: int) -> int:
    """數值 → 格數（四捨五入）；top ≤ 0 時恆為 0。"""
    if top <= 0:
        return 0
    return round(value * slider_steps(top) / top)


def step_to_value(step: int, top: int) -> int:
    """格數 → 數值（四捨五入）；最右格恆對應 top。"""
    steps = slider_steps(top)
    if steps <= 0:
        return 0
    return round(step * top / steps)


class DualRangeSlider(QWidget):
    """兩把手滑桿；拖動或鍵盤操作時以「數值」發出 rangeChanged(lower, upper)。"""

    rangeChanged = Signal(int, int)

    def __init__(self, top: int, parent: QWidget | None = None):
        super().__init__(parent)
        self._top = max(top, 0)
        self._steps = slider_steps(self._top)
        self._lower_step = 0
        self._upper_step = self._steps
        self._active = "upper"
        self._dragging = False
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumWidth(120)
        self.setFixedHeight(22)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_values(self, lower: int, upper: int) -> None:
        """設定目前的上下界（不發出 rangeChanged）。"""
        self._lower_step = value_to_step(lower, self._top)
        self._upper_step = max(self._lower_step, value_to_step(upper, self._top))
        self.update()

    def _values(self) -> tuple[int, int]:
        return (step_to_value(self._lower_step, self._top),
                step_to_value(self._upper_step, self._top))

    def _emit_values(self, before: tuple[int, int]) -> None:
        after = self._values()
        if after != before:
            self.rangeChanged.emit(*after)

    def _track_width(self) -> int:
        return max(1, self.width() - 2 * _HANDLE_RADIUS)

    def _x_of(self, step: int) -> float:
        """格數 → 像素 x（鏡射：格數越大越靠左，最左為 top、最右為 0）。"""
        if self._steps == 0:
            return float(_HANDLE_RADIUS)
        return _HANDLE_RADIUS + (self._steps - step) * self._track_width() / self._steps

    def _step_at(self, x: float) -> int:
        """像素 x → 格數（鏡射，與 _x_of 互逆）。"""
        if self._steps == 0:
            return 0
        return self._steps - round((x - _HANDLE_RADIUS) * self._steps / self._track_width())

    def _drag_to(self, step: int) -> None:
        """滑鼠拖動：被拖的把手移到 step；越過另一把手時改由另一把手接續。"""
        before = self._values()
        step = max(0, min(step, self._steps))
        if self._active == "lower":
            if step > self._upper_step:
                self._active = "upper"
                self._upper_step = step
            else:
                self._lower_step = step
        else:
            if step < self._lower_step:
                self._active = "lower"
                self._lower_step = step
            else:
                self._upper_step = step
        self.update()
        self._emit_values(before)

    def _move_active(self, target: int) -> None:
        """鍵盤移動：目前把手移到 target，並限制在不越過另一把手的範圍內。"""
        before = self._values()
        if self._active == "lower":
            self._lower_step = max(0, min(target, self._upper_step))
        else:
            self._upper_step = max(self._lower_step, min(target, self._steps))
        self.update()
        self._emit_values(before)

    def _active_step(self) -> int:
        return self._lower_step if self._active == "lower" else self._upper_step

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.LeftButton:
            super().mousePressEvent(event)
            return
        x = event.position().x()
        lower_x = self._x_of(self._lower_step)
        upper_x = self._x_of(self._upper_step)
        if abs(x - lower_x) < abs(x - upper_x):
            self._active = "lower"
        elif abs(x - lower_x) > abs(x - upper_x):
            self._active = "upper"
        else:
            # 兩把手重疊：點在右側就取下界（畫面右把手），否則取上界（畫面左把手）
            self._active = "lower" if x > lower_x else "upper"
        self._dragging = True
        self.setFocus(Qt.MouseFocusReason)
        self._drag_to(self._step_at(x))

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging:
            self._drag_to(self._step_at(event.position().x()))
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._dragging = False
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        step = self._active_step()
        # 鏡射：往左＝數值變大（格數增加），往右＝數值變小
        if key in (Qt.Key_Left, Qt.Key_Up):
            self._move_active(step + 1)
        elif key in (Qt.Key_Right, Qt.Key_Down):
            self._move_active(step - 1)
        elif key == Qt.Key_PageUp:
            self._move_active(step + _PAGE_STEP)
        elif key == Qt.Key_PageDown:
            self._move_active(step - _PAGE_STEP)
        elif key == Qt.Key_Home:
            self._move_active(self._steps)
        elif key == Qt.Key_End:
            self._move_active(0)
        else:
            super().keyPressEvent(event)

    def focusInEvent(self, event: QFocusEvent) -> None:
        # Tab 進入先停在上界（畫面左側）；Shift+Tab 反向進入停在下界（畫面右側）
        if event.reason() == Qt.FocusReason.TabFocusReason:
            self._active = "upper"
        elif event.reason() == Qt.FocusReason.BacktabFocusReason:
            self._active = "lower"
        self.update()
        super().focusInEvent(event)

    def focusNextPrevChild(self, next_child: bool) -> bool:
        """Tab 依畫面順序：上界（左）→ 下界（右）→ 離開元件；Shift+Tab 反向。"""
        target = "lower" if next_child else "upper"
        if self._active != target:
            self._active = target
            self.update()
            return True
        return super().focusNextPrevChild(next_child)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = self.palette()
        y = self.height() / 2
        left = float(_HANDLE_RADIUS)
        right = float(self.width() - _HANDLE_RADIUS)
        lower_x = self._x_of(self._lower_step)
        upper_x = self._x_of(self._upper_step)

        painter.setPen(QPen(palette.color(QPalette.ColorRole.Mid), 4,
                            Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(left, y), QPointF(right, y))
        painter.setPen(QPen(palette.color(QPalette.ColorRole.Highlight), 4,
                            Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(lower_x, y), QPointF(upper_x, y))

        for name, x in (("lower", lower_x), ("upper", upper_x)):
            is_active = self.hasFocus() and self._active == name
            border = palette.color(
                QPalette.ColorRole.Highlight if is_active else QPalette.ColorRole.Dark
            )
            painter.setPen(QPen(border, 2 if is_active else 1))
            painter.setBrush(palette.color(QPalette.ColorRole.Button))
            painter.drawEllipse(QPointF(x, y), _HANDLE_RADIUS, _HANDLE_RADIUS)
        painter.end()
