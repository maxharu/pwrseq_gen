from __future__ import annotations

import copy
from collections.abc import Callable, Sequence

from PySide6.QtCore import QEvent, QSignalBlocker, Qt
from PySide6.QtGui import QFontMetrics, QPalette
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.cond_edit import CondEditModel, is_const_dep
from core.config_models import Parameter, PowerRail, SliceGroup, rail_index
from core.constants import DEP_HIGH, DEP_LOW
from core.take_rules import (
    ABS_2D,
    ABS_ALLCOL_AND,
    ABS_ALLCOL_OR,
    ABS_ROW,
    ALL_ROW_AND,
    ALL_ROW_OR,
    REL_ROW,
    ROWOFF_ALLCOL_AND,
    ROWOFF_ALLCOL_OR,
    ROWOFF_COLOFF,
    ROWOFF_SPEC_COL,
    all_forms,
    default_form,
    default_take,
    form_to_take,
    has_upper_bound,
    take_forms,
    take_to_form,
    take_upper,
)
from gui.qt.dual_range_slider import DualRangeSlider
from gui.qt.row_reorder import RowReorder
from gui.qt.spin_width import two_digit_spin_width
from gui.qt.theme import color_condition_tabs

# Take 列內所有區段與控件之間的統一間距（px）。
TAKE_GAP = 6
ConditionEdit = Callable[[PowerRail, str, CondEditModel, Callable[[], object]], None]
SliceConditionEdit = Callable[[PowerRail, Callable[[], object]], None]
# 取法列由左到右的區段：S1、S2、滑桿（僅 All 形狀）、S3；值為該區段的欄位（n／m／upper），None 為不用。
# S1、S2 不用時仍保留寬度，讓同一區段在各列的 x 位置一致；S3 不用時不佔空間。
_TAKE_LAYOUT: dict[str, tuple[str | None, str | None, str | None]] = {
    REL_ROW: ("n", None, None),
    ABS_ROW: ("n", None, None),
    ALL_ROW_AND: (None, "upper", "n"),
    ALL_ROW_OR: (None, "upper", "n"),
    ROWOFF_SPEC_COL: ("n", "m", None),
    ROWOFF_ALLCOL_OR: ("n", "upper", "m"),
    ROWOFF_ALLCOL_AND: ("n", "upper", "m"),
    ROWOFF_COLOFF: ("n", "m", None),
    ABS_2D: ("n", "m", None),
    ABS_ALLCOL_OR: ("n", "upper", "m"),
    ABS_ALLCOL_AND: ("n", "upper", "m"),
}
_FORM_BY_ID = {form.id: form for form in all_forms()}
_FORM_HELP = {
    REL_ROW: "Relative offset：取 gv_row 位置偏移 n 的元素（n 為 0 即同位）",
    ABS_ROW: "Absolute：取固定索引 n 的元素",
    ALL_ROW_AND: "All AND：取 row 下界 n 到上界之間的 AND（上界預設為最後一列）",
    ALL_ROW_OR: "All OR：取 row 下界 n 到上界之間的 OR（上界預設為最後一列）",
    ROWOFF_SPEC_COL: "Row + col index：row 偏移 n，col 固定為索引 m",
    ROWOFF_ALLCOL_OR: "Row + all col OR：row 偏移 n 後，取該列 col 下界 m 到上界之間的 OR",
    ROWOFF_ALLCOL_AND: "Row + all col AND：row 偏移 n 後，取該列 col 下界 m 到上界之間的 AND",
    ROWOFF_COLOFF: "Row + col offset：row 偏移 n，col 偏移 m",
    ABS_2D: "Absolute row+col：row 固定索引 n，col 固定索引 m",
    ABS_ALLCOL_OR: "Abs row + all col OR：row 固定索引 n，取該列 col 下界 m 到上界之間的 OR",
    ABS_ALLCOL_AND: "Abs row + all col AND：row 固定索引 n，取該列 col 下界 m 到上界之間的 AND",
}
# All 軸下界的欄位：1D 全 AND/OR 用 n，2D 全 col 用 m；上下界限制在 0..Max-1。
_ONE_DIM_ALL_FORMS = frozenset({ALL_ROW_AND, ALL_ROW_OR})
_COL_ALL_FORMS = frozenset({ROWOFF_ALLCOL_AND, ROWOFF_ALLCOL_OR, ABS_ALLCOL_AND, ABS_ALLCOL_OR})
_INT32_MIN = -2_147_483_648
_INT32_MAX = 2_147_483_647


def dependency_options(rails: Sequence[PowerRail]) -> list[tuple[str, str]]:
    """引用清單：有維度的向量只列 base 名（元素由 Take 選），其餘列節點名。"""
    options: list[tuple[str, str]] = []
    for rail in rails:
        if rail.group_base is not None and rail.dim_params:
            if rail.bit_index == 0:
                options.append((rail.group_base, rail.group_base))
            continue
        options.append((rail.name, rail.name))
    return options


def new_dependency_take(owner: PowerRail, rail_by_name: dict[str, PowerRail], name: str) -> dict | None:
    """加入引用時寫入的預設 Take：形狀依 owner 與被引用向量的維度決定（Q4 a）。"""
    target = rail_by_name.get(name)
    dep_ndim = len(target.dim_params or []) if target is not None else 0
    return default_take(len(owner.dim_params or []), dep_ndim)

def _take_field_label(form_id: str, field: str) -> str:
    if field == "upper":
        return "Col upper" if form_id in _COL_ALL_FORMS else "Upper"
    return dict(_FORM_BY_ID[form_id].needs)[field]


def _take_slot_label_widths(font_metrics: QFontMetrics) -> tuple[int, int, int]:
    """S1／S2／S3 各區段標籤的寬度：取該區段在所有形狀中最寬的文字，與目前形狀無關。"""
    widths: list[int] = []
    for slot in range(3):
        texts = [
            _take_field_label(form_id, fields[slot])
            for form_id, fields in _TAKE_LAYOUT.items()
            if fields[slot] is not None
        ]
        widths.append(max(font_metrics.horizontalAdvance(text) for text in texts))
    return widths[0], widths[1], widths[2]


def _take_dropdown_width(font) -> int:
    """取法下拉的寬度：所有形狀中最寬的項目決定，各列一致。"""
    probe = QComboBox()
    probe.setFont(font)
    probe.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
    for form in all_forms():
        probe.addItem(form.label)
    return probe.sizeHint().width()


def _take_tooltip(form_id: str) -> str:
    return f"Take\n{_FORM_HELP[form_id]}"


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
        self._parameters: Sequence[Parameter] = ()
        self._slice_controls: QWidget | None = None
        self._slice_assignments: QGridLayout | None = None
        self._slice_group_selector: QComboBox | None = None
        self._slice_axis_selector: QComboBox | None = None
        self._slice_condition_host: QWidget | None = None
        self._slice_condition_layout: QVBoxLayout | None = None

    def set_node(
        self,
        rail: PowerRail | None,
        rails: Sequence[PowerRail],
        *,
        parameters: Sequence[Parameter] = (),
    ) -> None:
        self._clear()
        self.sections = {}
        self._slice_owner = None
        self._slice_rails = {}
        self._all_condition_rails = rails
        self._parameters = parameters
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
        options = dependency_options(self._all_condition_rails)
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
                parameters=self._parameters,
            )
            self.sections[kind] = section
            tabs.addTab(section, _KIND_LABELS[kind])
        self._restore_kind_tab(tabs)
        color_condition_tabs(tabs)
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
        options = dependency_options(rails)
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
                parameters=self._parameters,
            )
            self.sections[kind] = section
            tabs.addTab(section, _KIND_LABELS[kind])
        self._restore_kind_tab(tabs)
        color_condition_tabs(tabs)
        self._details_layout.addWidget(tabs)

    def _restore_kind_tab(self, tabs: QTabWidget) -> None:
        # 還原使用者選的 Hi/Lo/Force 分頁；該組沒有此類（如 internal 只有 Hi）時暫顯首個分頁，
        # 但記憶不變，之後換到有該類的節點／群組即恢復。須在設定完 index 後才連線，避免退回被當成使用者選擇。
        index = next(
            (i for i in range(tabs.count()) if tabs.tabText(i).lower() == self._current_kind),
            0,
        )
        tabs.setCurrentIndex(index)
        tabs.currentChanged.connect(lambda i: self._remember_kind(tabs.tabText(i)))

    def _remember_kind(self, tab_text: str) -> None:
        self._current_kind = tab_text.lower()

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
        parameters: Sequence[Parameter] = (),
    ):
        super().__init__(parent)
        self.rail = rail
        self.kind = kind
        self.model = model if model is not None else CondEditModel.from_rail(rail, kind)
        self._parameter_values = {item.name: int(item.value) for item in parameters}
        self._options = list(options)
        self._label_to_value = {label: value for value, label in self._options}
        self._all_rails = list(rails)
        self._rail_by_name = rail_index(self._all_rails)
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

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange:
            self._apply_row_stripes()

    def _apply_row_stripes(self) -> None:
        """依賴列交替底色：每個群組卡片內從第一列重新計算（偶數列 Base、奇數列 AlternateBase）。"""
        for row in self.findChildren(QWidget):
            name = row.objectName()
            if not name.startswith("conditionRow-"):
                continue
            ii = int(name.rsplit("-", 1)[1])
            role = QPalette.ColorRole.Base if ii % 2 == 0 else QPalette.ColorRole.AlternateBase
            palette = QPalette()
            palette.setColor(QPalette.ColorRole.Window, self.palette().color(role))
            row.setAutoFillBackground(True)
            row.setPalette(palette)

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

            # 依賴區塊放在無間距的子版面：區塊之間相接；卡片內其他列與第一個區塊之間的間距仍由 card_layout 決定。
            blocks_layout = QVBoxLayout()
            blocks_layout.setContentsMargins(0, 0, 0, 0)
            blocks_layout.setSpacing(0)
            card_layout.addLayout(blocks_layout)
            dependency_rows: list[QWidget] = []
            for ii, name in enumerate(group):
                row = self._build_condition_row(card, gi, ii, name)
                blocks_layout.addWidget(row)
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
        self._apply_row_stripes()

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
            # 順序：名稱 → 取法下拉（有才顯示）→ Inv → Delete，Inv 永遠緊貼 Delete。
            target = self._rail_by_name.get(name)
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

            invert = QCheckBox("Inv", row)
            invert.setObjectName(f"conditionInvert-{gi}-{ii}")
            with QSignalBlocker(invert):
                invert.setChecked(self.model.inv[gi][ii])
            invert.toggled.connect(
                lambda checked, group_index=gi, item_index=ii:
                self._set_item_invert(group_index, item_index, checked)
            )
            controls.addWidget(invert)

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
        target = self._rail_by_name.get(name)
        dep_ndim = len(target.dim_params or []) if target is not None else 0
        if dep_ndim < 1:
            return None

        # 純量 owner 沒有 gv 迴圈變數，take_forms 只回固定索引與 All 形狀（無相對偏移），預設為固定索引 0。
        forms = take_forms(owner_ndim, dep_ndim)
        if not forms:
            return None
        current_take = self.model.take[gi][ii]
        try:
            form_id, n, m = take_to_form(current_take)
            upper = take_upper(current_take)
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
        layout.setSpacing(TAKE_GAP)

        selector = QComboBox(editor)
        selector.setObjectName(f"conditionTake-{gi}-{ii}")
        for form in forms:
            selector.addItem(form.label, form.id)
        selector.setCurrentIndex(max(0, selector.findData(form_id)))
        selector.setFixedWidth(_take_dropdown_width(editor.font()))
        layout.addWidget(selector)

        # S1、S2 為固定寬度的區段（標籤＋數值框）；寬度取所有形狀中最寬者，讓各列欄位位置一致。
        slot_label_widths = _take_slot_label_widths(QFontMetrics(editor.font()))
        spin_width = two_digit_spin_width(editor)
        slot_widgets: list[QWidget] = []
        slot_layouts: list[QHBoxLayout] = []
        for slot, label_width in enumerate(slot_label_widths):
            slot_widget = QWidget(editor)
            slot_widget.setFixedWidth(label_width + TAKE_GAP + spin_width)
            slot_layout = QHBoxLayout(slot_widget)
            slot_layout.setContentsMargins(0, 0, 0, 0)
            slot_layout.setSpacing(TAKE_GAP)
            slot_widgets.append(slot_widget)
            slot_layouts.append(slot_layout)

        n_label = QLabel(editor)
        n_label.setObjectName(f"takeNLabel-{gi}-{ii}")
        n_value = QSpinBox(editor)
        n_value.setObjectName(f"takeN-{gi}-{ii}")
        n_value.setFixedWidth(spin_width)
        m_label = QLabel(editor)
        m_label.setObjectName(f"takeMLabel-{gi}-{ii}")
        m_value = QSpinBox(editor)
        m_value.setObjectName(f"takeM-{gi}-{ii}")
        m_value.setFixedWidth(spin_width)
        upper_label = QLabel(editor)
        upper_label.setObjectName(f"takeUpperLabel-{gi}-{ii}")
        upper_value = QSpinBox(editor)
        upper_value.setObjectName(f"takeUpper-{gi}-{ii}")
        upper_value.setFixedWidth(spin_width)
        fields = {
            "n": (n_label, n_value),
            "m": (m_label, m_value),
            "upper": (upper_label, upper_value),
        }
        # All 軸是依賴向量的最後一維（1D：row；2D：col）；上限為該維度 parameter 的 Max-1，未知則不設限。
        axis_dim = list(target.dim_params or [])[-1]
        axis_max = self._parameter_values.get(axis_dim)
        top = axis_max - 1 if axis_max is not None and axis_max >= 1 else _INT32_MAX
        slider = DualRangeSlider(top, editor)
        slider.setObjectName(f"takeRange-{gi}-{ii}")
        # 滑桿不用時由右側填充吸收剩餘寬度，讓 S1～S3 固定靠左。
        filler = QWidget(editor)
        filler.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        layout.addWidget(slot_widgets[0])
        layout.addWidget(slot_widgets[1])
        layout.addWidget(slider, stretch=1)
        layout.addWidget(slot_widgets[2])
        layout.addWidget(filler)
        editor.setFixedHeight(max(
            widget.sizeHint().height()
            for widget in (selector, n_label, n_value, m_label, m_value, upper_label, upper_value, slider)
        ))

        def apply_form_ranges(form_id: str) -> None:
            """依形狀設定數值框範圍（不發出編輯）：All 軸的下界與上界限制在 0..top，其餘維持 32 位元範圍。"""
            n_range = (0, top) if form_id in _ONE_DIM_ALL_FORMS else (_INT32_MIN, _INT32_MAX)
            m_range = (0, top) if form_id in _COL_ALL_FORMS else (_INT32_MIN, _INT32_MAX)
            for spin, value_range in (
                (n_value, n_range),
                (m_value, m_range),
                (upper_value, (0, top)),
            ):
                with QSignalBlocker(spin):
                    spin.setRange(*value_range)

        def lower_spin_for(form_id: str) -> QSpinBox:
            return n_value if form_id in _ONE_DIM_ALL_FORMS else m_value

        def constrain_range() -> None:
            """All 形狀的上下界互相限制（下界 ≤ 上界）並同步滑桿；不發出編輯。"""
            form_id = selector.currentData()
            if not has_upper_bound(form_id):
                return
            lower_spin = lower_spin_for(form_id)
            with QSignalBlocker(lower_spin), QSignalBlocker(upper_value):
                upper_value.setMinimum(lower_spin.value())
                lower_spin.setMaximum(upper_value.value())
            slider.set_values(lower_spin.value(), upper_value.value())

        def write_range(lower: int, upper: int) -> None:
            """滑桿拖動：一次寫入上下界，數值框與模型各只發出一次編輯（一步 undo）。"""
            lower_spin = lower_spin_for(selector.currentData())
            with QSignalBlocker(lower_spin), QSignalBlocker(upper_value):
                lower_spin.setMaximum(top)
                upper_value.setMinimum(0)
                lower_spin.setValue(lower)
                upper_value.setValue(upper)
            constrain_range()
            commit()

        def arrange_widgets(form_id: str) -> None:
            """依形狀把欄位放進 S1／S2／S3，並設定滑桿顯示與 Tab 順序（視覺順序：S1 → S2 → 滑桿 → S3）。"""
            spec = _TAKE_LAYOUT[form_id]
            ranged = has_upper_bound(form_id)
            for label, spin in fields.values():
                label.hide()
                spin.hide()
            for slot, field in enumerate(spec):
                while slot_layouts[slot].count():
                    slot_layouts[slot].takeAt(0)
                slot_widgets[slot].setVisible(slot < 2 or field is not None)
                if field is None:
                    continue
                label, spin = fields[field]
                label.setText(_take_field_label(form_id, field))
                label.setFixedWidth(slot_label_widths[slot])
                slot_layouts[slot].addWidget(label)
                slot_layouts[slot].addWidget(spin)
                label.show()
                spin.show()
            slider.setVisible(ranged)
            filler.setVisible(not ranged)
            chain = [fields[field][1] for field in spec[:2] if field is not None]
            if ranged:
                chain.append(slider)
            if spec[2] is not None:
                chain.append(fields[spec[2]][1])
            for before, after in zip(chain, chain[1:]):
                QWidget.setTabOrder(before, after)

        def update_visibility() -> None:
            form_id = selector.currentData()
            selector.setToolTip(_take_tooltip(form_id))
            arrange_widgets(form_id)
            apply_form_ranges(form_id)
            constrain_range()

        def commit() -> None:
            selected_form = selector.currentData()
            upper = None
            if has_upper_bound(selected_form) and upper_value.value() < top:
                upper = upper_value.value()  # 等於 top（Max-1）即為不限上界，不寫 upper 鍵
            updated_take = form_to_take(
                selected_form, n_value.value(), m_value.value(), upper,
            )
            if self.model.take[gi][ii] != updated_take:
                self._edit(
                    lambda: self.model.take[gi].__setitem__(ii, updated_take)
                )

        def on_spin_changed(*_: object) -> None:
            constrain_range()
            commit()

        # 先設範圍再設值：存檔的值不會被預設的 32 位元範圍或 All 範圍錯誤截斷。
        apply_form_ranges(form_id)
        n_value.setValue(n)
        m_value.setValue(m)
        upper_value.setValue(top if upper is None else upper)

        selector.currentIndexChanged.connect(update_visibility)
        selector.currentIndexChanged.connect(commit)
        n_value.valueChanged.connect(on_spin_changed)
        m_value.valueChanged.connect(on_spin_changed)
        upper_value.valueChanged.connect(on_spin_changed)
        slider.rangeChanged.connect(write_range)
        update_visibility()
        return editor

    def _allowed_use_values(self, name: str) -> list[tuple[str, str]]:
        values = list(_USE_OPTIONS)
        if name in (self.rail.name, self.rail.group_base):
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
        take = new_dependency_take(self.rail, self._rail_by_name, value)
        self._edit(lambda: self.model.add_dep(gi, value, take=take), rebuild=True)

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
