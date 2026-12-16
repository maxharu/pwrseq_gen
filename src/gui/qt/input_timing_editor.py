from __future__ import annotations

import copy
from collections.abc import Callable, Sequence

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSizePolicy,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.cond_edit import CondEditModel
from core.config_models import (
    DEFAULT_PULSE,
    InputWaveSlice,
    Parameter,
    PowerRail,
    apply_input_wave_dict,
    rail_input_wave_spec,
)
from core.constants import DEP_HIGH, DEP_LOW
from core.slice_assign import slice_axis_size, slice_group_label, slice_group_title
from gui.qt.condition_editor import ConditionSectionWidget, dependency_options
from gui.qt.theme import color_condition_tabs

InputTimingEdit = Callable[[PowerRail, Callable[[], object]], None]
_UNLIMITED_HEIGHT = 16777215  # Qt 的 QWIDGETSIZE_MAX（PySide6 未匯出此常數）
# 分頁內 Mode 列與 wave 輸入框的內縮：左右對齊條件群組卡片左緣（output 卡片偏移 10px），上方留 8px。
_WAVE_SIDE_INSET = 10
_WAVE_SIDE_TOP = 8

_WAVE_MODES = (
    ("Low (0)", "constant_0"),
    ("High (1)", "constant_1"),
    ("Custom wave", "custom"),
    ("Signal cond.", "depends"),
)
_CONDITION_FIELDS = (
    "groups",
    "inv_groups",
    "use_groups",
    "take_groups",
    "group_inv",
    "intra_op",
)


class InputTimingEditor(QWidget):
    """Node Properties 下方的 timing 設定：input 的 Debounce 與 output 的 Power Cell。

    input 的 Signal Timing（模擬激勵）語意上是 input 的條件，改由 Conditions 分頁的
    InputWaveEditor 負責，不在這裡。
    """

    def __init__(self, on_edit: InputTimingEdit, parent: QWidget | None = None):
        super().__init__(parent)
        self._on_edit = on_edit
        # 外層已由 Properties 頁的單一捲動區負責，這裡不再自帶 QScrollArea，避免雙層捲動。
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.content = QWidget(self)
        self.content_layout = QVBoxLayout(self.content)
        # 左右不內縮，讓 Debounce／Power Cell 框與 Node Properties 同寬、邊界對齊；上下保留間距。
        self.content_layout.setContentsMargins(0, 4, 0, 4)
        layout.addWidget(self.content)
        self._node_rails: list[PowerRail] = []
        self._show_message("Select a node to configure timing.")

    def set_node(
        self,
        node: Sequence[PowerRail] | None,
        rails: Sequence[PowerRail],
        pulses: Sequence[str],
        parameters: Sequence[Parameter] = (),
    ) -> None:
        self._clear()
        self._node_rails = list(node or [])
        if not self._node_rails:
            self._show_message("Select a node to configure timing.")
            return
        rail = self._node_rails[0]
        if rail.seq_type == "input":
            self._build_input_timing(rail, pulses)
        elif rail.seq_type == "output":
            self._build_output_timing(rail, pulses)
        # internal 節點無 timing 設定；外層（Properties 頁）會把 Timing 區塊整個隱藏。

    def _build_input_timing(self, rail: PowerRail, pulses: Sequence[str]) -> None:
        debounce = QGroupBox("Debounce", self.content)
        debounce.setObjectName("inputDebounce")
        form = QFormLayout(debounce)
        self.debounce_enabled = QCheckBox("Enable Debounce", debounce)
        self.debounce_enabled.setObjectName("debounceEnabled")
        self.debounce_enabled.setChecked(rail.deb_enable)
        form.addRow(self.debounce_enabled)

        self.debounce_parameters = QWidget(debounce)
        parameter_form = QFormLayout(self.debounce_parameters)
        self.debounce_init = QComboBox(self.debounce_parameters)
        self.debounce_init.setObjectName("debounceInit")
        self.debounce_init.addItems(["0", "1"])
        self.debounce_init.setCurrentText("1" if rail.deb_init == 1 else "0")
        parameter_form.addRow("INIT", self.debounce_init)

        self.debounce_cycle_hi = self._spinbox("debounceCycleHi", rail.deb_cycle_hi)
        self.debounce_cycle_lo = self._spinbox("debounceCycleLo", rail.deb_cycle_lo)
        self.debounce_cycle_sync = self._spinbox("debounceCycleSync", rail.deb_cycle_sync)
        parameter_form.addRow("CYCLE_HI", self.debounce_cycle_hi)
        parameter_form.addRow("CYCLE_LO", self.debounce_cycle_lo)
        parameter_form.addRow("CYCLE_SYNC", self.debounce_cycle_sync)

        current_pulse = rail.deb_pulse or DEFAULT_PULSE
        pulse_values = list(pulses) + ["High"]
        if current_pulse not in pulse_values:
            pulse_values.append(current_pulse)
        self.debounce_pulse = QComboBox(self.debounce_parameters)
        self.debounce_pulse.setObjectName("debouncePulse")
        self.debounce_pulse.addItems(pulse_values)
        self.debounce_pulse.setCurrentText(current_pulse)
        parameter_form.addRow("Timing Deb", self.debounce_pulse)
        form.addRow(self.debounce_parameters)
        self.debounce_parameters.setVisible(rail.deb_enable)
        self.content_layout.addWidget(debounce)

        self.debounce_enabled.toggled.connect(self._set_debounce_enabled)
        self.debounce_init.currentTextChanged.connect(
            lambda value: self._set_debounce_field("deb_init", int(value))
        )
        self.debounce_cycle_hi.valueChanged.connect(
            lambda value: self._set_debounce_field("deb_cycle_hi", value)
        )
        self.debounce_cycle_lo.valueChanged.connect(
            lambda value: self._set_debounce_field("deb_cycle_lo", value)
        )
        self.debounce_cycle_sync.valueChanged.connect(
            lambda value: self._set_debounce_field("deb_cycle_sync", value)
        )
        self.debounce_pulse.currentTextChanged.connect(
            lambda value: self._set_debounce_field("deb_pulse", value)
        )
        self.content_layout.addStretch(1)

    def _set_debounce_enabled(self, enabled: bool) -> None:
        self.debounce_parameters.setVisible(enabled)
        self._set_debounce_field("deb_enable", enabled)

    def _set_debounce_field(self, field: str, value: object) -> None:
        self._set_shared_field(field, value)

    def _build_output_timing(self, rail: PowerRail, pulses: Sequence[str]) -> None:
        """Output 的 Power Cell 設定：Enable Cell 與 Hi/Lo/Force 三個取樣 pulse。

        vector 時全 bit 共用（寫入所有 _node_rails），與 Input Debounce 一致。
        """
        cell = QGroupBox("Power Cell", self.content)
        cell.setObjectName("outputCell")
        form = QFormLayout(cell)
        self.cell_enabled = QCheckBox("Enable Cell", cell)
        self.cell_enabled.setObjectName("outputCellEnable")
        self.cell_enabled.setChecked(rail.cell_enable)
        form.addRow(self.cell_enabled)

        self.cell_parameters = QWidget(cell)
        pulse_form = QFormLayout(self.cell_parameters)
        self.pulse_hi = self._pulse_combo("outputPulseHi", rail.pulse_hi, pulses)
        self.pulse_lo = self._pulse_combo("outputPulseLo", rail.pulse_lo, pulses)
        self.pulse_force = self._pulse_combo("outputPulseForce", rail.pulse_force, pulses)
        pulse_form.addRow("Pulse_Hi", self.pulse_hi)
        pulse_form.addRow("Pulse_Lo", self.pulse_lo)
        pulse_form.addRow("Pulse_Force", self.pulse_force)
        form.addRow(self.cell_parameters)
        self.cell_parameters.setVisible(rail.cell_enable)
        self.content_layout.addWidget(cell)
        self.content_layout.addStretch(1)

        self.cell_enabled.toggled.connect(self._set_cell_enabled)
        self.pulse_hi.currentTextChanged.connect(
            lambda value: self._set_shared_field("pulse_hi", value)
        )
        self.pulse_lo.currentTextChanged.connect(
            lambda value: self._set_shared_field("pulse_lo", value)
        )
        self.pulse_force.currentTextChanged.connect(
            lambda value: self._set_shared_field("pulse_force", value)
        )

    def _pulse_combo(self, object_name: str, current: str, pulses: Sequence[str]) -> QComboBox:
        combo = QComboBox(self.cell_parameters)
        combo.setObjectName(object_name)
        values = list(pulses) + ["High"]
        current = current or DEFAULT_PULSE
        if current not in values:
            values.append(current)
        combo.addItems(values)
        combo.setCurrentText(current)
        return combo

    def _set_cell_enabled(self, enabled: bool) -> None:
        self.cell_parameters.setVisible(enabled)
        self._set_shared_field("cell_enable", enabled)

    def _set_shared_field(self, field: str, value: object) -> None:
        """把欄位值寫入節點所有 bit（純量＝單一 rail）；值未變則不動。"""
        if not self._node_rails or all(getattr(rail, field) == value for rail in self._node_rails):
            return

        def apply() -> None:
            for rail in self._node_rails:
                setattr(rail, field, value)

        self._on_edit(self._node_rails[0], apply)

    @staticmethod
    def _spinbox(object_name: str, value: int) -> QSpinBox:
        spinbox = QSpinBox()
        spinbox.setObjectName(object_name)
        spinbox.setRange(-2_147_483_648, 2_147_483_647)
        spinbox.setValue(value)
        return spinbox

    def _show_message(self, text: str) -> None:
        label = QLabel(text, self.content)
        label.setObjectName("inputTimingNotice")
        label.setWordWrap(True)
        self.content_layout.addWidget(label)
        self.content_layout.addStretch(1)

    def _clear(self) -> None:
        while self.content_layout.count():
            item = self.content_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()


class InputWaveEditor(QWidget):
    """Conditions 分頁中 input 的 Signal Timing（Hi/Lo 模擬激勵）。

    純量 input（或沒有 slice 群組的向量）：直接編輯該 rail 的 Hi/Lo。有 slice 群組的向量：
    外層一個分頁一個群組（else 最後），內層才是 Hi/Lo；扁平 hi_*/lo_* 即 else 組。群組指派在
    Properties 的 Slice 區塊。切片存在 head（bit0）的 wave_slices，屬 timing-only 模擬激勵、不進 Verilog。
    """

    def __init__(self, on_edit: InputTimingEdit, parent: QWidget | None = None):
        super().__init__(parent)
        self._on_edit = on_edit
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.content = QWidget(self)
        self.content_layout = QVBoxLayout(self.content)
        self.content_layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.content, stretch=1)
        self._node_rails: list[PowerRail] = []
        self._all_rails: Sequence[PowerRail] = ()
        self._parameters: Sequence[Parameter] = ()
        # 目前顯示中（有群組時為使用中群組）的 Hi/Lo 分頁與編輯器。
        self.side_editors: dict[str, InputWaveSideWidget] = {}
        self._wave_group: QWidget | None = None
        self.wave_tabs: QTabWidget | None = None
        self._side_tabs: list[QTabWidget] = []
        # 使用者選的 Hi/Lo 分頁：切換節點、群組時沿用（與 output 各自記憶）。
        self._current_side = "hi"
        # slice 群組狀態（只在有群組的維度向量使用；鏡射 ScalarConditionEditor）。
        self._slice_owner: PowerRail | None = None
        self._slice_rails: dict[int, PowerRail] = {}
        self._slice_rows: dict[int, list[int]] = {}
        self._slice_axis = "row"
        self._slice_active_group = 0
        self._group_side: dict[int, tuple[QTabWidget, dict[str, InputWaveSideWidget]]] = {}
        self._slice_outer: QTabWidget | None = None

    def set_node(
        self,
        node: Sequence[PowerRail] | None,
        rails: Sequence[PowerRail],
        parameters: Sequence[Parameter] = (),
    ) -> None:
        previous_owner = self._slice_owner
        self._clear()
        self._node_rails = list(node or [])
        self._all_rails = rails
        self._parameters = parameters
        self.side_editors = {}
        self._wave_group = None
        self.wave_tabs = None
        self._side_tabs = []
        self._slice_owner = None
        self._slice_rails = {}
        self._slice_rows = {}
        self._group_side = {}
        self._slice_outer = None
        if not self._node_rails:
            return
        rail = self._node_rails[0]
        # 無框容器：Conditions 比照 output 直接呈現 Hi/Lo 分頁，不再包一層 Signal Timing 外框。
        wave_group = QWidget(self.content)
        self._wave_group = wave_group
        wave_layout = QVBoxLayout(wave_group)
        wave_layout.setContentsMargins(0, 0, 0, 0)
        self.content_layout.addWidget(wave_group, stretch=1)
        if rail.group_base is not None and rail.dim_params and rail.wave_slices:
            self._show_slice_groups(rail, wave_layout, previous_owner is rail)
        else:
            self._show_scalar_wave(rail, wave_layout)

    def _wave_options(self) -> list[tuple[str, str]]:
        options = dependency_options(self._all_rails)
        options.extend(((DEP_HIGH, "High"), (DEP_LOW, "Low")))
        return options

    def _build_side_tabs(
        self,
        rail: PowerRail,
        parent: QWidget,
        on_edit: InputTimingEdit,
    ) -> tuple[QTabWidget, dict[str, InputWaveSideWidget]]:
        """建 Hi/Lo 兩個 InputWaveSideWidget 分頁（純量與 slice 群組共用）。"""
        tabs = QTabWidget(parent)
        tabs.setObjectName("inputConditionSegments")
        editors: dict[str, InputWaveSideWidget] = {}
        options = self._wave_options()
        sides = ("hi", "lo")
        for side in sides:
            editor = InputWaveSideWidget(
                rail, side, options, self._all_rails, on_edit, parent=tabs,
                parameters=self._parameters,
            )
            editors[side] = editor
            tabs.addTab(editor, side.title())
            editor.mode_selector.currentIndexChanged.connect(lambda _index: self._sync_fill())
        tabs.setCurrentIndex(sides.index(self._current_side))
        color_condition_tabs(tabs)
        tabs.currentChanged.connect(lambda index: self._select_side(tabs, sides[index]))
        self._side_tabs.append(tabs)
        return tabs, editors

    def _select_side(self, source: QTabWidget, side: str) -> None:
        self._current_side = side
        # 各群組的 Hi/Lo 分頁同步：換一組時仍停在同一邊。
        for other in self._side_tabs:
            if other is not source:
                with QSignalBlocker(other):
                    other.setCurrentIndex(source.currentIndex())
        self._sync_fill()

    def _sync_fill(self) -> None:
        """Signal Timing 只在目前分頁的 Mode 為 Signal cond. 時撐滿高度，其餘 Mode 貼頂不留白。"""
        for tabs in self._side_tabs:
            side = tabs.currentWidget()
            fill = self._fills(side)
            policy = QSizePolicy.Policy.Expanding if fill else QSizePolicy.Policy.Maximum
            tabs.setSizePolicy(QSizePolicy.Policy.Preferred, policy)
            # QTabWidget 的 sizeHint 取所有分頁的最大值，隱藏中的 Lo 條件區會撐大 Hi；貼頂時上限改為目前分頁。
            if fill or not isinstance(side, InputWaveSideWidget):
                tabs.setMaximumHeight(_UNLIMITED_HEIGHT)
            else:
                tabs.setMaximumHeight(tabs.tabBar().sizeHint().height() + side.sizeHint().height())
        active = self.wave_tabs
        fill = active is not None and self._fills(active.currentWidget())
        policy = QSizePolicy.Policy.Expanding if fill else QSizePolicy.Policy.Maximum
        for widget in (self._wave_group, self._slice_outer):
            if widget is not None:
                widget.setSizePolicy(QSizePolicy.Policy.Preferred, policy)
        if self._wave_group is not None:
            # 貼頂時必須頂對齊；否則 box layout 會把不肯長大的 widget 置中，上下都留白。
            alignment = Qt.AlignmentFlag(0) if fill else Qt.AlignmentFlag.AlignTop
            self.content_layout.setAlignment(self._wave_group, alignment)

    @staticmethod
    def _fills(side: QWidget | None) -> bool:
        return isinstance(side, InputWaveSideWidget) and side.mode_selector.currentData() == "depends"

    def _show_scalar_wave(self, rail: PowerRail, layout: QVBoxLayout) -> None:
        self.wave_tabs, self.side_editors = self._build_side_tabs(rail, self._wave_group, self._on_edit)
        layout.addWidget(self.wave_tabs, stretch=1)
        self._sync_fill()

    # --- 維度向量 slice 群組（payload 是 InputWaveSpec）---

    def _show_slice_groups(self, rail: PowerRail, layout: QVBoxLayout, keep_active_group: bool) -> None:
        stored = rail.wave_slices or []
        self._slice_owner = rail
        self._slice_axis = "col" if getattr(stored[0], "axis", "row") == "col" else "row"
        else_rail = self._new_slice_rail(0)
        apply_input_wave_dict(else_rail, rail_input_wave_spec(rail).to_dict())
        self._slice_rails = {0: else_rail}
        self._slice_rows = {}
        covered: set[int] = set()
        for group_id, slice_group in enumerate(stored, start=1):
            group_rail = self._new_slice_rail(group_id)
            apply_input_wave_dict(group_rail, copy.deepcopy(slice_group.wave).to_dict())
            self._slice_rails[group_id] = group_rail
            self._slice_rows[group_id] = list(slice_group.rows)
            covered.update(slice_group.rows)
        size = slice_axis_size(rail.dim_params, self._slice_axis, self._parameters)
        self._slice_rows[0] = [index for index in range(size) if index not in covered]
        if not (keep_active_group and self._slice_active_group in self._slice_rails):
            self._slice_active_group = 0

        outer = QTabWidget(self._wave_group)
        outer.setObjectName("waveSliceGroupTabs")
        self._slice_outer = outer
        group_ids = [*range(1, len(stored) + 1), 0]
        for group_id in group_ids:
            page = QWidget(outer)
            page_layout = QVBoxLayout(page)
            page_layout.setContentsMargins(0, 0, 0, 0)
            tabs, editors = self._build_side_tabs(
                self._slice_rails[group_id], page, self._slice_wave_edit
            )
            page_layout.addWidget(tabs, stretch=1)
            self._group_side[group_id] = (tabs, editors)
            outer.addTab(page, self._slice_group_title(group_id))
        outer.setCurrentIndex(group_ids.index(self._slice_active_group))
        self.wave_tabs, self.side_editors = self._group_side[self._slice_active_group]
        outer.currentChanged.connect(lambda index: self._select_slice_group(group_ids[index]))
        layout.addWidget(outer, stretch=1)
        self._sync_fill()

    def _slice_group_title(self, group_id: int) -> str:
        label = "else" if group_id == 0 else slice_group_label(group_id - 1)
        return slice_group_title(label, self._slice_axis, self._slice_rows[group_id])

    def _select_slice_group(self, group_id: int) -> None:
        self._slice_active_group = group_id
        self.wave_tabs, self.side_editors = self._group_side[group_id]
        self._sync_fill()

    def _new_slice_rail(self, group_id: int) -> PowerRail:
        owner = self._slice_owner
        base = (owner.group_base or owner.name) if owner is not None else "wave"
        rail = PowerRail(name=f"{base}~wg{group_id}", seq_type="input")
        if owner is not None:
            rail.dim_params = list(owner.dim_params or [])
        return rail

    def _sync_slice_model(self) -> None:
        owner = self._slice_owner
        else_rail = self._slice_rails.get(0)
        if owner is None or else_rail is None:
            return
        # else（扁平）回寫 owner 的 hi_*/lo_*；非 else 群組 → wave_slices。
        apply_input_wave_dict(owner, rail_input_wave_spec(else_rail).to_dict())
        owner.wave_slices = [
            InputWaveSlice(
                rows=list(self._slice_rows[group_id]),
                axis=self._slice_axis,
                wave=rail_input_wave_spec(self._slice_rails[group_id]),
            )
            for group_id in sorted(self._slice_rails)
            if group_id != 0
        ]

    def _slice_wave_edit(self, rail: PowerRail, mutation: Callable[[], object]) -> None:
        """InputWaveSideWidget 的編輯：改群組暫存 rail → 同步回 owner.wave_slices/扁平。"""
        owner = self._slice_owner
        if owner is None:
            return

        def apply() -> None:
            mutation()
            self._sync_slice_model()

        self._on_edit(owner, apply)

    def _clear(self) -> None:
        while self.content_layout.count():
            item = self.content_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()


class InputWaveSideWidget(QWidget):
    """Mode, custom wave, or grouped signal conditions for one input edge."""

    def __init__(
        self,
        rail: PowerRail,
        side: str,
        options: Sequence[tuple[str, str]],
        rails: Sequence[PowerRail],
        on_edit: InputTimingEdit,
        parent: QWidget | None = None,
        parameters: Sequence[Parameter] = (),
    ):
        super().__init__(parent)
        self.rail = rail
        self.side = side
        self._on_edit = on_edit
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        # Mode 列與 wave 輸入框收進同一個子 layout 做內縮；條件區不套用此內縮，維持與 output 相同的位置。
        head = QVBoxLayout()
        head.setContentsMargins(_WAVE_SIDE_INSET, _WAVE_SIDE_TOP, _WAVE_SIDE_INSET, 0)
        layout.addLayout(head)

        mode_row = QHBoxLayout()
        mode_row.addWidget(QLabel("Mode"))
        self.mode_selector = QComboBox(self)
        self.mode_selector.setObjectName(f"input{side.title()}Mode")
        for label, value in _WAVE_MODES:
            self.mode_selector.addItem(label, value)
        mode = getattr(rail, f"{side}_mode")
        index = self.mode_selector.findData(mode)
        if index < 0:
            index = self.mode_selector.findData("depends")
        self.mode_selector.setCurrentIndex(index)
        mode_row.addWidget(self.mode_selector)
        mode_row.addStretch(1)
        head.addLayout(mode_row)

        self.wave_edit = QLineEdit(getattr(rail, f"{side}_wave") or "0", self)
        self.wave_edit.setObjectName(f"input{side.title()}Wave")
        self.wave_edit.setPlaceholderText("0{29}1")
        head.addWidget(self.wave_edit)

        model = CondEditModel.from_initial(
            groups=getattr(rail, f"{side}_groups"),
            inv_groups=getattr(rail, f"{side}_inv_groups"),
            use_groups=getattr(rail, f"{side}_use_groups"),
            take_groups=getattr(rail, f"{side}_take_groups"),
            group_inv=getattr(rail, f"{side}_group_inv"),
            group_intra_op=getattr(rail, f"{side}_intra_op"),
        )
        self.condition_section = ConditionSectionWidget(
            rail,
            side,
            options,
            rails,
            self._apply_condition_edit,
            parent=self,
            model=model,
            parameters=parameters,
        )
        layout.addWidget(self.condition_section, stretch=1)

        self.mode_selector.currentIndexChanged.connect(self._change_mode)
        self.wave_edit.editingFinished.connect(self._commit_wave)
        self._sync_mode_visibility()

    def _change_mode(self, index: int) -> None:
        mode = self.mode_selector.itemData(index)
        if not mode or getattr(self.rail, f"{self.side}_mode") == mode:
            return

        def apply() -> None:
            setattr(self.rail, f"{self.side}_mode", mode)
            if mode != "custom":
                setattr(self.rail, f"{self.side}_wave", "0")
            if mode != "depends":
                for field in _CONDITION_FIELDS:
                    setattr(self.rail, f"{self.side}_{field}", [])
                self.condition_section.model = CondEditModel()
                self.condition_section._render_groups()

        self._on_edit(self.rail, apply)
        self._sync_mode_visibility()

    def _commit_wave(self) -> None:
        if self.mode_selector.currentData() != "custom":
            return
        wave = self.wave_edit.text().strip() or "0"
        self.wave_edit.setText(wave)
        field = f"{self.side}_wave"
        if getattr(self.rail, field) != wave:
            self._on_edit(self.rail, lambda: setattr(self.rail, field, wave))

    def _apply_condition_edit(
        self,
        rail: PowerRail,
        _: str,
        model: CondEditModel,
        mutation: Callable[[], object],
    ) -> None:
        def apply() -> None:
            mutation()
            for field, value in (
                ("groups", model.to_groups()),
                ("inv_groups", model.to_inv_groups()),
                ("use_groups", model.to_use_groups()),
                ("take_groups", model.to_take_groups()),
                ("group_inv", model.to_group_inv()),
                ("intra_op", model.to_group_intra_op()),
            ):
                setattr(rail, f"{self.side}_{field}", value)

        self._on_edit(rail, apply)

    def _sync_mode_visibility(self) -> None:
        mode = self.mode_selector.currentData()
        self.wave_edit.setVisible(mode == "custom")
        self.condition_section.setVisible(mode == "depends")
