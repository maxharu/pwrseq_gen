from __future__ import annotations

import copy
from collections.abc import Callable, Sequence

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.cond_edit import CondEditModel, is_const_dep
from core.config_models import Parameter, PowerRail, SliceGroup
from core.constants import DEP_HIGH, DEP_LOW
from core.take_rules import (
    REL_ROW,
    ROWOFF_ALLCOL_AND,
    ROWOFF_ALLCOL_OR,
    ROWOFF_COLOFF,
    ROWOFF_SPEC_COL,
    default_form,
    form_to_take,
    take_forms,
    take_to_form,
)
from gui.qt.row_reorder import RowReorder
from gui.qt.spin_width import two_digit_spin_width
from gui.qt.vector_edit import LinkedBitCheckBox, copy_output_conditions

ConditionEdit = Callable[[PowerRail, str, CondEditModel, Callable[[], object]], None]
SliceConditionEdit = Callable[[PowerRail, Callable[[], object]], None]
# 取法形狀中，n 代表 row 偏移值；只有 ROWOFF_COLOFF 的 m 是 col 偏移值。
_ROW_OFFSET_FORMS = frozenset(
    {REL_ROW, ROWOFF_SPEC_COL, ROWOFF_ALLCOL_OR, ROWOFF_ALLCOL_AND, ROWOFF_COLOFF}
)

_USE_OPTIONS = (
    ("Node", "self"),
    ("Hi Cond", "hi"),
    ("Lo Cond", "lo"),
    ("Force Cond", "force"),
)
_INTRA_OPS = (("AND", "and"), ("OR", "or"), ("XOR", "xor"))
_KIND_LABELS = {"hi": "Hi", "lo": "Lo", "force": "Force"}


class ScalarConditionEditor(QWidget):
    """Qt editor for scalar and dimensioned output/internal conditions."""

    def __init__(
        self,
        on_edit: ConditionEdit,
        parent: QWidget | None = None,
        *,
        on_slice_edit: SliceConditionEdit,
    ):
        super().__init__(parent)
        self._on_edit = on_edit
        self._on_slice_edit = on_slice_edit
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self.sections: dict[str, ConditionSectionWidget] = {}
        self._current_kind = "hi"
        self._message: QLabel | None = None
        self._details_host: QWidget | None = None
        self._details_layout: QVBoxLayout | None = None
        self._slice_owner: PowerRail | None = None
        self._slice_rails: dict[int, PowerRail] = {}
        self._all_condition_rails: Sequence[PowerRail] = ()
        self._slice_rows: list[int] = []
        self._slice_axis = "row"
        self._slice_active_group = 0
        self._slice_next_group = 1
        self._slice_parameters: Sequence[Parameter] = ()
        self._slice_controls: QWidget | None = None
        self._slice_assignments: QGridLayout | None = None
        self._slice_group_selector: QComboBox | None = None
        self._slice_axis_selector: QComboBox | None = None
        self._slice_condition_host: QWidget | None = None
        self._slice_condition_layout: QVBoxLayout | None = None
        self._legacy_vector_rails: Sequence[PowerRail] = ()
        self._legacy_vector_checks: list[LinkedBitCheckBox] = []
        self._legacy_vector_anchor = 0

    def set_node(
        self,
        rail: PowerRail | None,
        rails: Sequence[PowerRail],
        *,
        node_rails: Sequence[PowerRail] | None = None,
        parameters: Sequence[Parameter] = (),
    ) -> None:
        if self.sections:
            current = self.findChild(QTabWidget)
            if current is not None:
                self._current_kind = current.tabText(current.currentIndex()).lower()
        self._clear()
        self.sections = {}
        self._slice_owner = None
        self._slice_rails = {}
        self._legacy_vector_rails = ()
        self._legacy_vector_checks = []
        self._all_condition_rails = rails
        self._details_host = QWidget(self)
        self._details_layout = QVBoxLayout(self._details_host)
        self._details_layout.setContentsMargins(0, 0, 0, 0)
        self._layout.addWidget(self._details_host)

        if rail is None:
            self._show_message("Select a scalar node to edit conditions.")
            return
        if rail.group_base is not None and rail.dim_params and rail.seq_type in (
            "output",
            "internal",
        ):
            self._show_slice_editor(rail, parameters)
            return

        if (
            node_rails
            and rail.group_base is not None
            and rail.seq_type in ("output", "internal")
        ):
            bit_row = QWidget(self)
            bit_layout = QHBoxLayout(bit_row)
            bit_layout.setContentsMargins(0, 0, 0, 4)
            bit_layout.addWidget(QLabel("Bit"))
            self._legacy_vector_rails = node_rails
            self._legacy_vector_anchor = 0
            for index, bit in enumerate(node_rails):
                checkbox = LinkedBitCheckBox(str(bit.bit_index), bit_row)
                checkbox.setObjectName(f"conditionBitLink-{index}")
                checkbox.setChecked(index == 0)
                checkbox.toggled.connect(
                    lambda checked, selected=index:
                    self._on_legacy_vector_bit_toggled(selected, checked)
                )
                checkbox.shiftClicked.connect(
                    lambda selected=index: self._shift_select_legacy_vector_bits(selected)
                )
                bit_layout.addWidget(checkbox)
                self._legacy_vector_checks.append(checkbox)
            bit_layout.addStretch(1)
            self._layout.insertWidget(0, bit_row)
            self._show_rail_conditions(rail, rails, self._on_legacy_vector_edit)
            return

        self._show_rail_conditions(rail, rails)

    def _show_slice_editor(
        self,
        rail: PowerRail,
        parameters: Sequence[Parameter],
    ) -> None:
        self._slice_owner = rail
        self._slice_parameters = parameters
        self._load_slice_state()

        host = QWidget(self)
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        self._slice_controls = QWidget(host)
        controls_layout = QVBoxLayout(self._slice_controls)
        controls_layout.setContentsMargins(0, 0, 0, 0)

        selector_row = QHBoxLayout()
        selector_row.setContentsMargins(0, 0, 0, 0)
        selector_row.addWidget(QLabel("Edit group"))
        self._slice_group_selector = QComboBox(self._slice_controls)
        self._slice_group_selector.setObjectName("sliceGroupSelector")
        self._slice_group_selector.currentIndexChanged.connect(
            lambda index: self._select_slice_group(
                self._slice_group_selector.itemData(index)
            )
        )
        selector_row.addWidget(self._slice_group_selector)
        axis_host = QWidget(self._slice_controls)
        axis_row = QHBoxLayout(axis_host)
        axis_row.setContentsMargins(0, 0, 0, 0)
        axis_row.addWidget(QLabel("Slice axis"))
        self._slice_axis_selector = QComboBox(self._slice_controls)
        self._slice_axis_selector.setObjectName("sliceAxisSelector")
        self._slice_axis_selector.addItem("Row", "row")
        if len(rail.dim_params or []) > 1:
            self._slice_axis_selector.addItem("Col", "col")
        self._slice_axis_selector.setCurrentIndex(
            max(0, self._slice_axis_selector.findData(self._slice_axis))
        )
        self._slice_axis_selector.currentIndexChanged.connect(
            lambda index: self._change_slice_axis(
                self._slice_axis_selector.itemData(index)
            )
        )
        axis_row.addWidget(self._slice_axis_selector)
        axis_host.setVisible(len(rail.dim_params or []) > 1)
        selector_row.addWidget(axis_host)
        selector_row.addStretch(1)
        controls_layout.addLayout(selector_row)

        assignment_host = QWidget(self._slice_controls)
        self._slice_assignments = QGridLayout(assignment_host)
        self._slice_assignments.setContentsMargins(0, 0, 0, 0)
        self._slice_assignments.setColumnStretch(1, 1)
        controls_layout.addWidget(assignment_host)
        layout.addWidget(self._slice_controls)

        self._slice_condition_host = QWidget(host)
        self._slice_condition_layout = QVBoxLayout(self._slice_condition_host)
        self._slice_condition_layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._slice_condition_host, stretch=1)
        # 切片模式不使用 _details_host（空的 0 高度 widget）；隱藏它，避免 layout spacing 把控制區往下推。
        self._details_host.setVisible(False)
        self._layout.addWidget(host)
        self._render_slice_controls()
        self._render_slice_group()

    def _slice_axis_size(self, axis: str | None = None) -> int:
        if self._slice_owner is None:
            return 1
        dims = self._slice_owner.dim_params or []
        axis_index = 1 if (axis or self._slice_axis) == "col" else 0
        if axis_index >= len(dims):
            return 1
        name = dims[axis_index]
        parameter = next(
            (item for item in self._slice_parameters if item.name == name),
            None,
        )
        return max(1, int(parameter.value)) if parameter is not None else 1

    def _load_slice_state(self) -> None:
        owner = self._slice_owner
        if owner is None:
            return
        stored = owner.cond.slices or []
        self._slice_axis = (
            "col"
            if stored and getattr(stored[0], "axis", "row") == "col"
            else "row"
        )
        else_rail = copy.deepcopy(owner)
        else_rail.cond.slices = []
        self._slice_rails = {0: else_rail}
        self._slice_rows = [0] * self._slice_axis_size()
        self._slice_next_group = 1
        for slice_group in stored:
            group_id = self._slice_next_group
            self._slice_next_group += 1
            group_rail = self._new_slice_rail(group_id)
            group_rail.cond = copy.deepcopy(slice_group.cond)
            self._slice_rails[group_id] = group_rail
            for row in slice_group.rows:
                if 0 <= row < len(self._slice_rows):
                    self._slice_rows[row] = group_id
        self._slice_active_group = 0

    def _new_slice_rail(self, group_id: int) -> PowerRail:
        owner = self._slice_owner
        if owner is None:
            return PowerRail(name=f"slice~g{group_id}", seq_type="output")
        base = owner.group_base or owner.name
        rail = PowerRail(name=f"{base}~g{group_id}", seq_type=owner.seq_type)
        rail.cell_enable = owner.cell_enable
        rail.dim_params = list(owner.dim_params or [])
        return rail

    def _present_slice_groups(self) -> list[int]:
        return sorted({group_id for group_id in self._slice_rows if group_id != 0})

    def _slice_group_labels(self) -> dict[int, str]:
        labels = {0: "else"}
        for index, group_id in enumerate(self._present_slice_groups()):
            labels[group_id] = chr(ord("A") + index) if index < 26 else f"G{group_id}"
        return labels

    def _sync_slice_model(self) -> None:
        owner = self._slice_owner
        else_rail = self._slice_rails.get(0)
        if owner is None or else_rail is None:
            return
        owner.cond = copy.deepcopy(else_rail.cond)
        owner.cond.slices = [
            SliceGroup(
                rows=[
                    index
                    for index, assigned_group in enumerate(self._slice_rows)
                    if assigned_group == group_id
                ],
                axis=self._slice_axis,
                cond=copy.deepcopy(self._slice_rails[group_id].cond),
            )
            for group_id in self._present_slice_groups()
        ]

    def _slice_edit(self, mutation: Callable[[], object]) -> None:
        owner = self._slice_owner
        if owner is None:
            return
        self._on_slice_edit(owner, mutation)

    def _change_slice_axis(self, axis: str | None) -> None:
        if axis not in ("row", "col") or axis == self._slice_axis:
            return
        else_rail = self._slice_rails.get(0)
        if else_rail is None:
            return

        def apply() -> None:
            self._slice_axis = axis
            self._slice_rails = {0: else_rail}
            self._slice_rows = [0] * self._slice_axis_size(axis)
            self._slice_active_group = 0
            self._slice_next_group = 1
            self._sync_slice_model()

        self._slice_edit(apply)
        self._render_slice_controls()
        self._render_slice_group()

    def _select_slice_group(self, group_id: object) -> None:
        if not isinstance(group_id, int) or group_id == self._slice_active_group:
            return
        if group_id not in self._slice_rails:
            return
        self._slice_active_group = group_id
        self._render_slice_group()

    def _render_slice_controls(self) -> None:
        if (
            self._slice_assignments is None
            or self._slice_group_selector is None
            or self._slice_axis_selector is None
        ):
            return
        while self._slice_assignments.count():
            item = self._slice_assignments.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        labels = self._slice_group_labels()
        present = self._present_slice_groups()
        row_values = [(labels[group_id], group_id) for group_id in present]
        row_values.extend((("else", 0), ("Add...", -1)))
        for row_index, assigned_group in enumerate(self._slice_rows):
            self._slice_assignments.addWidget(
                QLabel(f"{self._slice_axis}{row_index}"), row_index, 0
            )
            selector = QComboBox(self._slice_controls)
            selector.setObjectName(f"sliceAssignment-{row_index}")
            for label, group_id in row_values:
                selector.addItem(label, group_id)
            selector.setCurrentIndex(max(0, selector.findData(assigned_group)))
            selector.currentIndexChanged.connect(
                lambda index, selected_row=row_index, combo=selector:
                self._assign_slice_row(selected_row, combo.itemData(index))
            )
            self._slice_assignments.addWidget(selector, row_index, 1)

        with QSignalBlocker(self._slice_group_selector):
            self._slice_group_selector.clear()
            for group_id in [*present, 0]:
                self._slice_group_selector.addItem(labels[group_id], group_id)
            index = self._slice_group_selector.findData(self._slice_active_group)
            self._slice_group_selector.setCurrentIndex(max(0, index))
        self._slice_axis_selector.setCurrentIndex(
            max(0, self._slice_axis_selector.findData(self._slice_axis))
        )

    def _assign_slice_row(self, row: int, selected_group: object) -> None:
        if not isinstance(selected_group, int) or not 0 <= row < len(self._slice_rows):
            return

        def apply() -> None:
            if selected_group == -1:
                group_id = self._slice_next_group
                self._slice_next_group += 1
                self._slice_rails[group_id] = self._new_slice_rail(group_id)
            else:
                group_id = selected_group
            self._slice_rows[row] = group_id
            present = set(self._present_slice_groups())
            for existing in list(self._slice_rails):
                if existing != 0 and existing not in present:
                    del self._slice_rails[existing]
            if self._slice_active_group not in self._slice_rails:
                self._slice_active_group = 0
            self._sync_slice_model()

        self._slice_edit(apply)
        self._render_slice_controls()
        self._render_slice_group()

    def _render_slice_group(self) -> None:
        if self._slice_condition_layout is None:
            return
        while self._slice_condition_layout.count():
            item = self._slice_condition_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.sections = {}
        group_rail = self._slice_rails.get(self._slice_active_group)
        if group_rail is None:
            return
        if group_rail.seq_type == "internal" or not group_rail.cell_enable:
            kinds = ("hi",)
        else:
            kinds = ("hi", "lo", "force")
        options = [(item.name, item.name) for item in self._all_condition_rails]
        options.extend(((DEP_HIGH, "High"), (DEP_LOW, "Low")))
        tabs = QTabWidget(self._slice_condition_host)
        tabs.setObjectName("sliceConditionSegments")
        for kind in kinds:
            section = ConditionSectionWidget(
                group_rail,
                kind,
                options,
                self._all_condition_rails,
                self._on_slice_condition_edit,
                parent=self._slice_condition_host,
            )
            self.sections[kind] = section
            tabs.addTab(section, _KIND_LABELS[kind])
        self._slice_condition_layout.addWidget(tabs)

    def _on_slice_condition_edit(
        self,
        rail: PowerRail,
        kind: str,
        model: CondEditModel,
        mutation: Callable[[], object],
    ) -> None:
        def apply() -> None:
            mutation()
            model.apply_to_rail(rail, kind)
            self._sync_slice_model()

        self._slice_edit(apply)

    def _show_rail_conditions(
        self,
        rail: PowerRail,
        rails: Sequence[PowerRail],
        on_edit: ConditionEdit | None = None,
    ) -> None:
        if self._details_layout is None:
            return
        while self._details_layout.count():
            item = self._details_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.sections = {}
        self._message = None

        if rail.seq_type == "input":
            self._show_message("Configure input signal timing in the Properties tab.")
            return

        kinds = ("hi",) if rail.seq_type == "internal" or not rail.cell_enable else (
            "hi",
            "lo",
            "force",
        )
        options = [(item.name, item.name) for item in rails]
        options.extend(((DEP_HIGH, "High"), (DEP_LOW, "Low")))

        tabs = QTabWidget(self)
        tabs.setObjectName("conditionSegments")
        for kind in kinds:
            section = ConditionSectionWidget(
                rail,
                kind,
                options,
                rails,
                on_edit or self._on_edit,
                parent=self._details_host,
            )
            self.sections[kind] = section
            tabs.addTab(section, _KIND_LABELS[kind])
        target_index = next(
            (i for i in range(tabs.count()) if tabs.tabText(i).lower() == self._current_kind),
            0,
        )
        tabs.setCurrentIndex(target_index)
        self._details_layout.addWidget(tabs)

    def _on_legacy_vector_bit_toggled(self, index: int, checked: bool) -> None:
        if (
            not 0 <= index < len(self._legacy_vector_rails)
            or checked != self._legacy_vector_checks[index].isChecked()
        ):
            return
        self._legacy_vector_anchor = index
        self._select_legacy_vector_bit(index)

    def _shift_select_legacy_vector_bits(self, index: int) -> None:
        if not 0 <= index < len(self._legacy_vector_checks):
            return
        checked = not self._legacy_vector_checks[index].isChecked()
        low, high = sorted((self._legacy_vector_anchor, index))
        for selected in range(low, high + 1):
            with QSignalBlocker(self._legacy_vector_checks[selected]):
                self._legacy_vector_checks[selected].setChecked(checked)
        self._select_legacy_vector_bit(index)

    def _select_legacy_vector_bit(self, index: int) -> None:
        if not 0 <= index < len(self._legacy_vector_rails):
            return
        self._show_rail_conditions(
            self._legacy_vector_rails[index],
            self._all_condition_rails,
            self._on_legacy_vector_edit,
        )

    def _on_legacy_vector_edit(
        self,
        rail: PowerRail,
        kind: str,
        model: CondEditModel,
        mutation: Callable[[], object],
    ) -> None:
        def apply() -> None:
            mutation()
            model.apply_to_rail(rail, kind)
            source_index = rail.bit_index
            for index, checkbox in enumerate(self._legacy_vector_checks):
                target = self._legacy_vector_rails[index]
                if checkbox.isChecked() and target is not rail:
                    copy_output_conditions(
                        rail,
                        target,
                        source_index,
                        target.bit_index,
                        self._all_condition_rails,
                    )

        self._on_edit(rail, kind, model, apply)

    def _show_message(self, text: str) -> None:
        parent = self._details_host if self._details_host is not None else self
        self._message = QLabel(text, parent)
        self._message.setWordWrap(True)
        if self._details_layout is not None:
            self._details_layout.addWidget(self._message)

    def _clear(self) -> None:
        while self._layout.count():
            item = self._layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._details_host = None
        self._details_layout = None


class ConditionSectionWidget(QWidget):
    """One condition kind, rendered as searchable dependency-group cards."""

    def __init__(
        self,
        rail: PowerRail,
        kind: str,
        options: Sequence[tuple[str, str]],
        rails: Sequence[PowerRail],
        on_edit: ConditionEdit,
        parent: QWidget | None = None,
        model: CondEditModel | None = None,
    ):
        super().__init__(parent)
        self.rail = rail
        self.kind = kind
        self.model = model if model is not None else CondEditModel.from_rail(rail, kind)
        self._options = list(options)
        self._label_to_value = {label: value for value, label in self._options}
        self._all_rails = list(rails)
        self._on_edit = on_edit
        self.group_cards: list[dict] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        note_row = QHBoxLayout()
        note_row.addWidget(QLabel("Conditions inside a group use its operation; groups combine with OR."))
        note_row.addStretch(1)
        self.add_group_button = QPushButton("+ Add Group")
        self.add_group_button.setObjectName("addConditionGroup")
        self.add_group_button.clicked.connect(self._add_group)
        note_row.addWidget(self.add_group_button)
        layout.addLayout(note_row)

        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.group_host = QWidget()
        self.group_layout = QVBoxLayout(self.group_host)
        self.group_layout.setContentsMargins(2, 2, 2, 2)
        self.group_layout.setSpacing(8)
        self.scroll.setWidget(self.group_host)
        layout.addWidget(self.scroll, stretch=1)
        self._group_reorder = RowReorder(self.group_host, self._move_group)
        self._render_groups()

    def _edit(self, mutation: Callable[[], object], *, rebuild: bool = False) -> None:
        self._on_edit(self.rail, self.kind, self.model, mutation)
        if rebuild:
            self._render_groups()

    def _render_groups(self) -> None:
        while self.group_layout.count():
            item = self.group_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.group_cards.clear()
        cards: list[QWidget] = []

        for gi, group in enumerate(self.model.groups):
            card = QGroupBox(f"{_KIND_LABELS[self.kind]} Group {gi + 1}", self.group_host)
            card.setObjectName(f"conditionGroup-{gi}")
            card_layout = QVBoxLayout(card)

            picker_row = QHBoxLayout()
            picker = QComboBox(card)
            picker.setObjectName(f"dependencyPicker-{gi}")
            picker.setEditable(True)
            picker.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
            picker.setMaxVisibleItems(12)
            picker.addItem("", None)
            for value, label in self._options:
                picker.addItem(label, value)
            for value in group:
                if value not in self._label_to_value.values():
                    label = f"{value} (existing)"
                    if label not in self._label_to_value:
                        picker.addItem(label, value)
                        self._label_to_value[label] = value
            completer = picker.completer()
            if completer is not None:
                completer.setFilterMode(Qt.MatchFlag.MatchContains)
                completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)

            add_button = QPushButton("+ Add", card)
            add_button.setObjectName(f"addCondition-{gi}")
            add_button.setEnabled(False)
            search_status = QLabel(card)
            search_status.setObjectName(f"searchStatus-{gi}")
            picker.currentTextChanged.connect(
                lambda text, button=add_button, status=search_status:
                self._update_picker_state(text, button, status)
            )
            add_button.clicked.connect(
                lambda _, group_index=gi, combo=picker:
                self._add_dependency(group_index, combo)
            )
            picker_row.addWidget(picker, stretch=1)
            picker_row.addWidget(add_button)
            card_layout.addLayout(picker_row)
            card_layout.addWidget(search_status)

            controls = QHBoxLayout()
            op_selector = QComboBox(card)
            op_selector.setObjectName(f"groupOperation-{gi}")
            for label, value in _INTRA_OPS:
                op_selector.addItem(label, value)
            with QSignalBlocker(op_selector):
                op_selector.setCurrentIndex(
                    max(0, op_selector.findData(self.model.group_intra_op[gi]))
                )
            op_selector.currentIndexChanged.connect(
                lambda index, group_index=gi, selector=op_selector:
                self._set_group_operation(group_index, selector.itemData(index))
            )
            controls.addWidget(QLabel("Operation"))
            controls.addWidget(op_selector)

            group_inv = QCheckBox("Invert group", card)
            group_inv.setObjectName(f"groupInvert-{gi}")
            with QSignalBlocker(group_inv):
                group_inv.setChecked(self.model.group_inv[gi])
            group_inv.toggled.connect(
                lambda checked, group_index=gi:
                self._set_group_invert(group_index, checked)
            )
            controls.addWidget(group_inv)
            controls.addStretch(1)

            remove_group = QPushButton("Delete Group", card)
            remove_group.clicked.connect(
                lambda _, group_index=gi: self._remove_group(group_index)
            )
            controls.addWidget(remove_group)
            card_layout.addLayout(controls)

            dependency_rows: list[QWidget] = []
            for ii, name in enumerate(group):
                row = self._build_condition_row(card, gi, ii, name)
                card_layout.addWidget(row)
                dependency_rows.append(row)
            RowReorder(
                card,
                lambda source, target, group_index=gi:
                self._move_dependency(group_index, source, target),
            ).set_rows(dependency_rows)
            cards.append(card)
            self.group_layout.addWidget(card)
            self.group_cards.append(
                {
                    "card": card,
                    "picker": picker,
                    "add_button": add_button,
                    "search_status": search_status,
                    "operation": op_selector,
                    "invert": group_inv,
                }
            )
        self._group_reorder.set_rows(cards)
        self.group_layout.addStretch(1)

    def _update_picker_state(
        self,
        text: str,
        add_button: QPushButton,
        status: QLabel,
    ) -> None:
        add_button.setEnabled(text in self._label_to_value)
        matches = any(text.casefold() in label.casefold() for label in self._label_to_value)
        status.setText("No matching signals" if text and not matches else "")

    def _build_condition_row(self, parent: QWidget, gi: int, ii: int, name: str) -> QWidget:
        row = QWidget(parent)
        row.setObjectName(f"conditionRow-{gi}-{ii}")
        row_layout = QVBoxLayout(row)
        row_layout.setContentsMargins(16, 2, 2, 2)
        controls = QHBoxLayout()
        row_layout.addLayout(controls)

        display_name = "High" if name == DEP_HIGH else "Low" if name == DEP_LOW else name
        name_label = QLabel(display_name, row)
        if self.model.take[gi][ii] is not None:
            name_label.setToolTip("Has saved Take settings (preserved)")
        controls.addWidget(name_label, stretch=1)

        if not is_const_dep(name):
            invert = QCheckBox("Inv", row)
            invert.setObjectName(f"conditionInvert-{gi}-{ii}")
            with QSignalBlocker(invert):
                invert.setChecked(self.model.inv[gi][ii])
            invert.toggled.connect(
                lambda checked, group_index=gi, item_index=ii:
                self._set_item_invert(group_index, item_index, checked)
            )
            controls.addWidget(invert)

            target = next((candidate for candidate in self._all_rails if candidate.name == name), None)
            if target is not None and target.has_pseqcell:
                use = QComboBox(row)
                use.setObjectName(f"conditionUse-{gi}-{ii}")
                choices = self._allowed_use_values(name)
                current = self.model.use[gi][ii]
                for label, value in choices:
                    use.addItem(label, value)
                if current not in [value for _, value in choices]:
                    use.addItem(f"{current} (existing)", current)
                with QSignalBlocker(use):
                    use.setCurrentIndex(max(0, use.findData(current)))
                use.currentIndexChanged.connect(
                    lambda index, group_index=gi, item_index=ii, selector=use:
                    self._set_item_use(group_index, item_index, selector.itemData(index))
                )
                controls.addWidget(use)

        remove = QPushButton("Delete", row)
        remove.clicked.connect(
            lambda _, group_index=gi, item_index=ii:
            self._remove_dependency(group_index, item_index)
        )
        controls.addWidget(remove)
        take_editor = self._build_take_editor(row, gi, ii, name)
        if take_editor is not None:
            row_layout.addWidget(take_editor)
        return row

    def _build_take_editor(
        self,
        parent: QWidget,
        gi: int,
        ii: int,
        name: str,
    ) -> QWidget | None:
        owner_ndim = len(self.rail.dim_params or [])
        target = next((candidate for candidate in self._all_rails if candidate.name == name), None)
        dep_ndim = len(target.dim_params or []) if target is not None else 0
        if owner_ndim < 1 or dep_ndim < 1:
            return None

        forms = take_forms(owner_ndim, dep_ndim)
        if not forms:
            return None
        current_take = self.model.take[gi][ii]
        try:
            form_id, n, m = take_to_form(current_take)
        except (TypeError, ValueError):
            invalid = QLabel("Saved Take settings are invalid and were left unchanged.", parent)
            invalid.setWordWrap(True)
            return invalid
        form_ids = {form.id for form in forms}
        if form_id not in form_ids:
            if current_take is None:
                form_id, n, m = default_form(owner_ndim, dep_ndim)
            else:
                preserved = QLabel(
                    "Saved Take form is unavailable for these vector dimensions; it is preserved.",
                    parent,
                )
                preserved.setWordWrap(True)
                return preserved

        editor = QWidget(parent)
        editor.setObjectName(f"takeEditor-{gi}-{ii}")
        layout = QHBoxLayout(editor)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(QLabel("Take"))
        selector = QComboBox(editor)
        selector.setObjectName(f"conditionTake-{gi}-{ii}")
        for form in forms:
            selector.addItem(form.label, form.id)
        selector.setCurrentIndex(max(0, selector.findData(form_id)))
        layout.addWidget(selector)

        needs_by_id = {form.id: form.needs for form in forms}

        def field_label(form_id: str, key: str) -> str:
            if key == "n" and form_id in _ROW_OFFSET_FORMS:
                return "row offset"
            if key == "m" and form_id == ROWOFF_COLOFF:
                return "col offset"
            return dict(needs_by_id.get(form_id, ())).get(key, key)

        n_label = QLabel(editor)
        n_label.setObjectName(f"takeNLabel-{gi}-{ii}")
        n_value = QSpinBox(editor)
        n_value.setObjectName(f"takeN-{gi}-{ii}")
        n_value.setRange(-2_147_483_648, 2_147_483_647)
        n_value.setFixedWidth(two_digit_spin_width(editor))
        n_value.setValue(n)
        m_label = QLabel(editor)
        m_label.setObjectName(f"takeMLabel-{gi}-{ii}")
        m_value = QSpinBox(editor)
        m_value.setObjectName(f"takeM-{gi}-{ii}")
        m_value.setRange(-2_147_483_648, 2_147_483_647)
        m_value.setFixedWidth(two_digit_spin_width(editor))
        m_value.setValue(m)
        layout.addWidget(n_label)
        layout.addWidget(n_value)
        layout.addWidget(m_label)
        layout.addWidget(m_value)

        def update_visibility() -> None:
            form_id = selector.currentData()
            needs = needs_by_id.get(form_id, ())
            n_label.setText(field_label(form_id, "n"))
            m_label.setText(field_label(form_id, "m"))
            n_label.setVisible(any(need[0] == "n" for need in needs))
            n_value.setVisible(any(need[0] == "n" for need in needs))
            m_label.setVisible(any(need[0] == "m" for need in needs))
            m_value.setVisible(any(need[0] == "m" for need in needs))

        def commit() -> None:
            selected_form = selector.currentData()
            updated_take = form_to_take(selected_form, n_value.value(), m_value.value())
            if self.model.take[gi][ii] != updated_take:
                self._edit(
                    lambda: self.model.take[gi].__setitem__(ii, updated_take)
                )

        selector.currentIndexChanged.connect(update_visibility)
        selector.currentIndexChanged.connect(commit)
        n_value.valueChanged.connect(commit)
        m_value.valueChanged.connect(commit)
        update_visibility()
        return editor

    def _allowed_use_values(self, name: str) -> list[tuple[str, str]]:
        values = list(_USE_OPTIONS)
        if name == self.rail.name:
            values = [
                (label, value)
                for label, value in values
                if value not in ("self", self.kind)
            ]
        return values

    def _add_dependency(self, gi: int, picker: QComboBox) -> None:
        value = self._label_to_value.get(picker.currentText())
        if not value:
            return
        self._edit(lambda: self.model.add_dep(gi, value), rebuild=True)

    def _add_group(self) -> None:
        self._edit(self.model.add_group, rebuild=True)

    def _remove_group(self, gi: int) -> None:
        if 0 <= gi < len(self.model.groups):
            self._edit(lambda: self.model.remove_group(gi), rebuild=True)

    def _move_group(self, source: int, target: int) -> None:
        if 0 <= source < len(self.model.groups) and 0 <= target < len(self.model.groups):
            self._edit(lambda: self.model.reorder_groups(source, target), rebuild=True)

    def _remove_dependency(self, gi: int, ii: int) -> None:
        if 0 <= gi < len(self.model.groups) and 0 <= ii < len(self.model.groups[gi]):
            self._edit(lambda: self.model.remove_dep(gi, ii), rebuild=True)

    def _move_dependency(self, gi: int, source: int, target: int) -> None:
        if (
            0 <= gi < len(self.model.groups)
            and 0 <= source < len(self.model.groups[gi])
            and 0 <= target < len(self.model.groups[gi])
        ):
            self._edit(lambda: self.model.reorder_dep(gi, source, target), rebuild=True)

    def _set_group_operation(self, gi: int, value: str | None) -> None:
        if value and self.model.group_intra_op[gi] != value:
            self._edit(lambda: self.model.group_intra_op.__setitem__(gi, value))

    def _set_group_invert(self, gi: int, value: bool) -> None:
        if self.model.group_inv[gi] != value:
            self._edit(lambda: self.model.group_inv.__setitem__(gi, value))

    def _set_item_invert(self, gi: int, ii: int, value: bool) -> None:
        if self.model.inv[gi][ii] != value:
            self._edit(lambda: self.model.inv[gi].__setitem__(ii, value))

    def _set_item_use(self, gi: int, ii: int, value: str | None) -> None:
        if value and self.model.use[gi][ii] != value:
            self._edit(lambda: self.model.use[gi].__setitem__(ii, value))
