"""Drag-to-reorder for stacked rows, matching the Node list feel.

Press on a row's non-interactive area (label, blank space), drag past the
system drag distance, and release at a target slot. Child widgets that accept
mouse events (combo boxes, check boxes, buttons) keep handling their own clicks,
so drags only start from label or blank areas.

The move is reported once on release as ``on_move(source, target)``; callers
wrap it in a single undo step.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from PySide6.QtCore import QEvent, QObject, QPoint, Qt
from PySide6.QtWidgets import QApplication, QFrame, QWidget

MoveCallback = Callable[[int, int], None]


class RowReorder(QObject):
    """Reorders the given rows (children of ``container``) by mouse drag."""

    def __init__(self, container: QWidget, on_move: MoveCallback) -> None:
        super().__init__(container)
        self._container = container
        self._on_move = on_move
        self._rows: list[QWidget] = []
        self._source: int | None = None
        self._press: QPoint | None = None
        self._dragging = False
        self._slot: int | None = None
        self._indicator = QFrame(container)
        self._indicator.setObjectName("reorderIndicator")
        self._indicator.setFixedHeight(2)
        self._indicator.setStyleSheet("background-color: palette(highlight);")
        self._indicator.hide()

    def set_rows(self, rows: Sequence[QWidget]) -> None:
        self._rows = list(rows)
        for row in self._rows:
            row.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if not isinstance(watched, QWidget) or watched not in self._rows:
            return False
        event_type = event.type()
        if event_type == QEvent.Type.MouseButtonPress:
            if event.button() != Qt.MouseButton.LeftButton:
                return False
            self._source = self._rows.index(watched)
            self._press = self._to_container(watched, event.position().toPoint())
            self._dragging = False
            return True
        if self._source is None:
            return False
        if event_type == QEvent.Type.MouseMove:
            position = self._to_container(watched, event.position().toPoint())
            if not self._dragging:
                if (position - self._press).manhattanLength() < QApplication.startDragDistance():
                    return True
                self._dragging = True
            self._slot = self._slot_at(position.y())
            self._show_indicator(self._slot)
            return True
        if event_type == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            source, slot, dragging = self._source, self._slot, self._dragging
            self._reset()
            if dragging and slot is not None:
                target = slot - 1 if slot > source else slot
                if target != source:
                    self._on_move(source, target)
            return True
        return False

    def _to_container(self, row: QWidget, position: QPoint) -> QPoint:
        return row.mapTo(self._container, position)

    def _slot_at(self, y: int) -> int:
        for index, row in enumerate(self._rows):
            top = row.mapTo(self._container, QPoint(0, 0)).y()
            if y < top + row.height() // 2:
                return index
        return len(self._rows)

    def _show_indicator(self, slot: int) -> None:
        if not self._rows:
            return
        if slot < len(self._rows):
            anchor = self._rows[slot]
            y = anchor.mapTo(self._container, QPoint(0, 0)).y()
        else:
            anchor = self._rows[-1]
            y = anchor.mapTo(self._container, QPoint(0, anchor.height())).y()
        x = anchor.mapTo(self._container, QPoint(0, 0)).x()
        self._indicator.setGeometry(x, y - 1, anchor.width(), 2)
        self._indicator.raise_()
        self._indicator.show()

    def _reset(self) -> None:
        self._source = None
        self._press = None
        self._dragging = False
        self._slot = None
        self._indicator.hide()
