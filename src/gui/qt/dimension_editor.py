from __future__ import annotations

from collections.abc import Callable, Sequence

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.config_models import Parameter

DimensionEdit = Callable[[list[Parameter], list[str]], None]
_AXES = ("row", "col")


def _two_digit_spin_width(parent: QWidget) -> int:
    # 讓 Qt 依目前字型與樣式量測「Max 99」的自然寬度（含箭頭與框線）；
    # 數值範圍（1 到 2147483647）不變，寬度只為兩位數顯示。
    probe = QSpinBox(parent)
    probe.setPrefix("Max ")
    probe.setRange(1, 99)
    width = probe.sizeHint().width()
    probe.deleteLater()
    return width


class DimensionEditor(QGroupBox):
    """Edit the project's zero, one, or two global dimensions."""

    def __init__(self, on_edit: DimensionEdit, parent: QWidget | None = None):
        super().__init__("Dimensions", parent)
        self._on_edit = on_edit
        self._parameters: list[Parameter] = []
        self._name_edits: list[QLineEdit] = []
        self._value_edits: list[QSpinBox] = []

        layout = QVBoxLayout(self)
        count_row = QHBoxLayout()
        count_row.addWidget(QLabel("Dimension count"))
        self.count_selector = QComboBox(self)
        self.count_selector.setObjectName("dimensionCount")
        for count in range(3):
            self.count_selector.addItem(str(count), count)
        count_row.addWidget(self.count_selector)
        count_row.addStretch(1)
        layout.addLayout(count_row)

        self.rows_host = QWidget(self)
        self.rows_layout = QGridLayout(self.rows_host)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setColumnStretch(1, 1)
        layout.addWidget(self.rows_host)
        self.error_label = QLabel(self)
        self.error_label.setObjectName("dimensionError")
        self.error_label.setWordWrap(True)
        layout.addWidget(self.error_label)
        self.count_selector.currentIndexChanged.connect(self._change_count)
        self._set_error("")
        self._render_rows()

    def set_from_config(self, parameters: Sequence[Parameter], dimensions: Sequence[str]) -> None:
        values = {parameter.name: parameter.value for parameter in parameters}
        self._parameters = [
            Parameter(name=name, value=int(values.get(name, 2)))
            for name in dimensions[:2]
        ]
        with QSignalBlocker(self.count_selector):
            self.count_selector.setCurrentIndex(
                max(0, self.count_selector.findData(len(self._parameters)))
            )
        self._set_error("")
        self._render_rows()

    def _set_error(self, text: str) -> None:
        self.error_label.setText(text)
        self.error_label.setVisible(bool(text))

    def _render_rows(self) -> None:
        while self.rows_layout.count():
            item = self.rows_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._name_edits = []
        self._value_edits = []

        for index, parameter in enumerate(self._parameters):
            axis_label = QLabel(f"{_AXES[index].title()}", self.rows_host)
            axis_label.setObjectName(f"dimensionAxis-{index}")
            name_edit = QLineEdit(parameter.name, self.rows_host)
            name_edit.setObjectName(f"dimensionName-{index}")
            name_edit.setPlaceholderText("Name")
            value_edit = QSpinBox(self.rows_host)
            value_edit.setObjectName(f"dimensionMaximum-{index}")
            value_edit.setRange(1, 2_147_483_647)
            value_edit.setValue(parameter.value)
            value_edit.setPrefix("Max ")
            value_edit.setFixedWidth(_two_digit_spin_width(self.rows_host))
            self.rows_layout.addWidget(axis_label, index, 0)
            self.rows_layout.addWidget(name_edit, index, 1)
            self.rows_layout.addWidget(value_edit, index, 2)
            name_edit.editingFinished.connect(self._commit_rows)
            value_edit.editingFinished.connect(self._commit_rows)
            self._name_edits.append(name_edit)
            self._value_edits.append(value_edit)

    def _read_rows(self) -> list[Parameter] | None:
        parameters: list[Parameter] = []
        names: set[str] = set()
        for index, existing in enumerate(self._parameters):
            name = self._name_edits[index].text().strip() or existing.name
            if name in names:
                self._set_error(f"Dimension name already exists: {name}")
                return None
            names.add(name)
            parameters.append(Parameter(name=name, value=self._value_edits[index].value()))
        return parameters

    def _commit_rows(self) -> None:
        parameters = self._read_rows()
        if parameters is None:
            return
        self._set_error("")
        if parameters != self._parameters:
            self._emit(parameters)

    def _change_count(self, index: int) -> None:
        count = self.count_selector.itemData(index)
        if count is None:
            return
        current = self._read_rows()
        if current is None:
            self._restore_count()
            return
        parameters = current[:count]
        taken = {parameter.name for parameter in parameters}
        next_index = 1
        while len(parameters) < count:
            name = f"P{next_index}"
            next_index += 1
            if name in taken:
                continue
            taken.add(name)
            parameters.append(Parameter(name=name, value=2))
        self._set_error("")
        if parameters != self._parameters:
            self._emit(parameters)

    def _restore_count(self) -> None:
        with QSignalBlocker(self.count_selector):
            self.count_selector.setCurrentIndex(
                max(0, self.count_selector.findData(len(self._parameters)))
            )

    def _emit(self, parameters: list[Parameter]) -> None:
        self._parameters = parameters
        self._on_edit(list(parameters), [parameter.name for parameter in parameters])
