from __future__ import annotations

from collections.abc import Callable, Sequence

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.config_models import DEFAULT_PULSE, normalize_pulse_name


class PulseEditor(QGroupBox):
    def __init__(
        self,
        on_edit: Callable[[list[str]], None],
        parent: QWidget | None = None,
    ):
        super().__init__("Timing Signals", parent)
        self._on_edit = on_edit
        layout = QVBoxLayout(self)
        self.signal_list = QListWidget(self)
        self.signal_list.setObjectName("pulseList")
        layout.addWidget(self.signal_list)
        self.name_edit = QLineEdit(self)
        self.name_edit.setObjectName("pulseName")
        self.name_edit.setPlaceholderText("New signal name")
        self.name_edit.returnPressed.connect(self._add)
        layout.addWidget(self.name_edit)
        buttons = QHBoxLayout()
        add_button = QPushButton("Add", self)
        add_button.clicked.connect(self._add)
        buttons.addWidget(add_button)
        self.delete_button = QPushButton("Delete", self)
        self.delete_button.clicked.connect(self._delete)
        buttons.addWidget(self.delete_button)
        layout.addLayout(buttons)
        self.error_label = QLabel(self)
        self.error_label.setObjectName("pulseError")
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)
        self.set_pulses([DEFAULT_PULSE])

    def set_pulses(self, pulses: Sequence[str]) -> None:
        values = list(pulses) or [DEFAULT_PULSE]
        with QSignalBlocker(self.signal_list):
            self.signal_list.clear()
            self.signal_list.addItems(values)
        self.delete_button.setEnabled(len(values) > 1)
        self.error_label.clear()

    def _add(self) -> None:
        name = normalize_pulse_name(self.name_edit.text().strip())
        current = [
            self.signal_list.item(index).text()
            for index in range(self.signal_list.count())
        ]
        if not name or name == "High":
            self.error_label.setText("Enter a valid signal name.")
            return
        if name in current:
            self.error_label.setText(f"Signal already exists: {name}")
            return
        self._on_edit(current + [name])
        self.name_edit.clear()

    def _delete(self) -> None:
        row = self.signal_list.currentRow()
        if row < 0:
            self.error_label.setText("Select a signal to delete.")
            return
        current = [
            self.signal_list.item(index).text()
            for index in range(self.signal_list.count())
        ]
        if len(current) <= 1:
            self.error_label.setText("At least one signal is required.")
            return
        self._on_edit(current[:row] + current[row + 1:])
