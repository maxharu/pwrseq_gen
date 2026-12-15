from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QCheckBox, QWidget


class LinkedBitCheckBox(QCheckBox):
    shiftClicked = Signal()

    def __init__(self, text: str, parent: QWidget | None = None):
        super().__init__(text, parent)
        self._shift_click = False

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._shift_click = (
            event.button() == Qt.MouseButton.LeftButton
            and bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        )
        if self._shift_click:
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._shift_click:
            self._shift_click = False
            if event.button() == Qt.MouseButton.LeftButton:
                self.shiftClicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)
