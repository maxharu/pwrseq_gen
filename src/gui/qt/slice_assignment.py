from __future__ import annotations

from collections.abc import Callable, Sequence

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from core.config_models import (
    InputWaveSlice,
    Parameter,
    PowerRail,
    SliceGroup,
    rail_input_wave_spec,
)
from core.slice_assign import (
    ADD_GROUP,
    ELSE_GROUP,
    reassign_slice_row,
    slice_axis_size,
    slice_group_label,
    slice_row_groups,
)

SliceAssignmentEdit = Callable[[PowerRail, Callable[[], object]], None]


class SliceAssignmentEditor(QGroupBox):
    """Properties 頁的 Slice 區塊：決定每個 row／col 索引屬於哪個群組（A、B…或 else）。

    output／internal 寫 head 的 `cond.slices`、input 寫 head 的 `wave_slices`（timing-only）。
    各群組的條件／波形在 Conditions 頁以群組分頁編輯；這裡只管「哪些索引歸哪一組」與切片軸。
    只對有維度的節點顯示。
    """

    def __init__(self, on_edit: SliceAssignmentEdit, parent: QWidget | None = None):
        super().__init__("Slice", parent)
        self.setObjectName("sliceAssignmentGroup")
        self._on_edit = on_edit
        self._head: PowerRail | None = None
        self._parameters: Sequence[Parameter] = ()
        self._axis = "row"

        layout = QVBoxLayout(self)
        self._axis_host = QWidget(self)
        axis_row = QHBoxLayout(self._axis_host)
        axis_row.setContentsMargins(0, 0, 0, 0)
        axis_row.addWidget(QLabel("Slice axis"))
        self._axis_selector = QComboBox(self._axis_host)
        self._axis_selector.setObjectName("sliceAxisSelector")
        self._axis_selector.addItem("Row", "row")
        self._axis_selector.addItem("Col", "col")
        self._axis_selector.currentIndexChanged.connect(
            lambda index: self._change_axis(self._axis_selector.itemData(index))
        )
        axis_row.addWidget(self._axis_selector)
        axis_row.addStretch(1)
        layout.addWidget(self._axis_host)

        assignment_host = QWidget(self)
        self._assignments = QGridLayout(assignment_host)
        self._assignments.setContentsMargins(0, 0, 0, 0)
        self._assignments.setColumnStretch(1, 1)
        layout.addWidget(assignment_host)
        self.setVisible(False)

    def set_node(self, head: PowerRail | None, parameters: Sequence[Parameter] = ()) -> None:
        previous = self._head
        self._head = head
        self._parameters = parameters
        if head is None or head.group_base is None or not head.dim_params:
            self.setVisible(False)
            self._clear_assignments()
            return
        stored = self._slices()
        if stored:
            self._axis = "col" if getattr(stored[0], "axis", "row") == "col" else "row"
        elif previous is not head:
            self._axis = "row"
        self.setVisible(True)
        self._render()

    # --- 模型存取（output 與 input 的差別只在 slices 放哪、新群組的 payload）---

    def _is_input(self) -> bool:
        return self._head is not None and self._head.seq_type == "input"

    def _slices(self) -> list:
        head = self._head
        if head is None:
            return []
        return list((head.wave_slices if self._is_input() else head.cond.slices) or [])

    def _set_slices(self, slices: list) -> None:
        head = self._head
        if head is None:
            return
        if self._is_input():
            head.wave_slices = slices
        else:
            head.cond.slices = slices

    def _new_group(self, axis: str):
        if self._is_input():
            return InputWaveSlice(
                rows=[], axis=axis, wave=rail_input_wave_spec(PowerRail(name="wave", seq_type="input"))
            )
        return SliceGroup(rows=[], axis=axis)

    def _axis_size(self) -> int:
        head = self._head
        if head is None:
            return 1
        return slice_axis_size(head.dim_params, self._axis, self._parameters)

    # --- 編輯 ---

    def _change_axis(self, axis: object) -> None:
        if axis not in ("row", "col") or axis == self._axis or self._head is None:
            return
        self._axis = axis
        # 一個訊號的所有群組共用同一軸；換軸即清空群組，回到全部 else。
        self._on_edit(self._head, lambda: self._set_slices([]))
        self._render()

    def _assign_row(self, row: int, target: object) -> None:
        head = self._head
        if head is None or not isinstance(target, int):
            return
        axis, size = self._axis, self._axis_size()
        if not 0 <= row < size:
            return

        def apply() -> None:
            self._set_slices(
                reassign_slice_row(self._slices(), axis, size, row, target, self._new_group(axis))
            )

        self._on_edit(head, apply)
        self._render()

    # --- 版面 ---

    def _clear_assignments(self) -> None:
        while self._assignments.count():
            item = self._assignments.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def _render(self) -> None:
        head = self._head
        if head is None:
            return
        self._axis_host.setVisible(len(head.dim_params or []) > 1)
        with QSignalBlocker(self._axis_selector):
            self._axis_selector.setCurrentIndex(max(0, self._axis_selector.findData(self._axis)))
        self._clear_assignments()

        slices = self._slices()
        choices = [(slice_group_label(index), index + 1) for index in range(len(slices))]
        choices.extend((("else", ELSE_GROUP), ("Add...", ADD_GROUP)))
        assigned = slice_row_groups(slices, self._axis_size())
        for row, group_number in enumerate(assigned):
            self._assignments.addWidget(QLabel(f"{self._axis}{row}"), row, 0)
            selector = QComboBox(self)
            selector.setObjectName(f"sliceAssignment-{row}")
            for label, data in choices:
                selector.addItem(label, data)
            selector.setCurrentIndex(max(0, selector.findData(group_number)))
            selector.currentIndexChanged.connect(
                lambda index, selected_row=row, combo=selector:
                self._assign_row(selected_row, combo.itemData(index))
            )
            self._assignments.addWidget(selector, row, 1)
