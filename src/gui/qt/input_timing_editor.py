from __future__ import annotations

from collections.abc import Callable, Sequence

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.cond_edit import CondEditModel
from core.config_models import DEFAULT_PULSE, Parameter, PowerRail
from core.constants import DEP_HIGH, DEP_LOW
from gui.qt.condition_editor import ConditionSectionWidget
from gui.qt.vector_edit import LinkedBitCheckBox, copy_input_timing

InputTimingEdit = Callable[[PowerRail, Callable[[], object]], None]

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
        self.content_layout.setContentsMargins(4, 4, 4, 4)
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
    """Conditions 分頁中 input 的 Signal Timing（Hi/Lo 模擬激勵）：bit 選擇器 + Hi/Lo 分頁。

    屬 timing-only 模擬激勵，不進 Verilog 條件；但語意上是 input 的「條件」，故與 output
    的 Hi/Lo/Force 並列在 Conditions 分頁。
    """

    def __init__(self, on_edit: InputTimingEdit, parent: QWidget | None = None):
        super().__init__(parent)
        self._on_edit = on_edit
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.content = QWidget(self)
        self.content_layout = QVBoxLayout(self.content)
        self.content_layout.setContentsMargins(4, 4, 4, 4)
        layout.addWidget(self.content)
        self._active_rail: PowerRail | None = None
        self._node_rails: list[PowerRail] = []
        self._bit_checks: list[LinkedBitCheckBox] = []
        self._bit_anchor = 0
        self._all_rails: Sequence[PowerRail] = ()
        self._parameters: Sequence[Parameter] = ()
        self.side_editors: dict[str, InputWaveSideWidget] = {}
        self._wave_layout: QVBoxLayout | None = None
        self._wave_group: QWidget | None = None
        self.wave_tabs: QTabWidget | None = None

    def set_node(
        self,
        node: Sequence[PowerRail] | None,
        rails: Sequence[PowerRail],
        parameters: Sequence[Parameter] = (),
    ) -> None:
        self._clear()
        self._node_rails = list(node or [])
        self._bit_checks = []
        self._bit_anchor = 0
        self._all_rails = rails
        self._parameters = parameters
        self.side_editors = {}
        # _clear() 已把上一個 wave_group（連同 wave_tabs）排入 deleteLater；
        # 舊參照可能已失效，先清掉，避免 _build_wave_tabs 對已刪物件呼叫 removeWidget。
        self._wave_layout = None
        self._wave_group = None
        self.wave_tabs = None
        self._active_rail = self._node_rails[0] if self._node_rails else None
        if not self._node_rails:
            return
        rail = self._node_rails[0]
        wave_group = QGroupBox("Signal Timing", self.content)
        self._wave_group = wave_group
        wave_layout = QVBoxLayout(wave_group)
        wave_layout.addWidget(
            QLabel("Timing simulation only; these settings do not change Verilog conditions.")
        )
        options = [(candidate.name, candidate.name) for candidate in rails]
        options.extend(((DEP_HIGH, "High"), (DEP_LOW, "Low")))
        if rail.group_base is not None:
            self._build_bit_selector(wave_layout, wave_group)
        self._wave_layout = wave_layout
        self._build_wave_tabs(options, rails)
        self.content_layout.addWidget(wave_group)
        self.content_layout.addStretch(1)

    def _select_bit(self, index: int) -> None:
        if not 0 <= index < len(self._node_rails):
            return
        self._active_rail = self._node_rails[index]
        if hasattr(self, "_wave_options"):
            self._build_wave_tabs(self._wave_options, self._all_rails)

    def _build_bit_selector(self, layout: QVBoxLayout, parent: QWidget) -> None:
        row = QHBoxLayout()
        row.addWidget(QLabel("Bit"))
        columns = self._input_grid_columns()
        if columns is None:
            for index, bit in enumerate(self._node_rails):
                checkbox = self._make_bit_checkbox(index, bit, parent)
                row.addWidget(checkbox)
        else:
            grid_host = QWidget(parent)
            grid = QGridLayout(grid_host)
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setHorizontalSpacing(8)
            grid.setVerticalSpacing(2)
            for index, bit in enumerate(self._node_rails):
                checkbox = self._make_bit_checkbox(index, bit, grid_host)
                row_index, column_index = divmod(index, columns)
                checkbox.setToolTip(f"row {row_index}, col {column_index}")
                grid.addWidget(checkbox, row_index, column_index)
            row.addWidget(grid_host)
        row.addStretch(1)
        layout.addLayout(row)

    def _make_bit_checkbox(
        self,
        index: int,
        bit: PowerRail,
        parent: QWidget,
    ) -> LinkedBitCheckBox:
        checkbox = LinkedBitCheckBox(str(bit.bit_index), parent)
        checkbox.setObjectName(f"inputTimingBit-{index}")
        checkbox.setChecked(index == 0)
        checkbox.toggled.connect(
            lambda checked, selected=index:
            self._on_bit_toggled(selected, checked)
        )
        checkbox.shiftClicked.connect(
            lambda selected=index: self._shift_select_bits(selected)
        )
        self._bit_checks.append(checkbox)
        return checkbox

    def _on_bit_toggled(self, index: int, checked: bool) -> None:
        if not 0 <= index < len(self._bit_checks) or checked != self._bit_checks[index].isChecked():
            return
        self._bit_anchor = index
        self._select_bit(index)

    def _shift_select_bits(self, index: int) -> None:
        if not 0 <= index < len(self._bit_checks):
            return
        checked = not self._bit_checks[index].isChecked()
        low, high = sorted((self._bit_anchor, index))
        for selected in range(low, high + 1):
            with QSignalBlocker(self._bit_checks[selected]):
                self._bit_checks[selected].setChecked(checked)
        self._select_bit(index)

    def _input_grid_columns(self) -> int | None:
        if not self._node_rails or len(self._node_rails[0].dim_params or []) < 2:
            return None
        column_dimension = self._node_rails[0].dim_params[1]
        parameter = next(
            (item for item in self._parameters if getattr(item, "name", None) == column_dimension),
            None,
        )
        if parameter is None:
            return None
        return max(1, min(len(self._node_rails), int(parameter.value)))

    def _apply_linked_edit(self, rail: PowerRail, mutation: Callable[[], object]) -> None:
        def apply() -> None:
            mutation()
            for index, checkbox in enumerate(self._bit_checks):
                target = self._node_rails[index]
                if checkbox.isChecked() and target is not rail:
                    copy_input_timing(
                        rail,
                        target,
                        rail.bit_index,
                        target.bit_index,
                        self._all_rails,
                    )

        self._on_edit(rail, apply)

    def _build_wave_tabs(
        self,
        options: Sequence[tuple[str, str]],
        rails: Sequence[PowerRail],
    ) -> None:
        self._wave_options = options
        self._all_rails = rails
        if self._wave_layout is not None and self.wave_tabs is not None:
            self._wave_layout.removeWidget(self.wave_tabs)
            self.wave_tabs.deleteLater()
            self.wave_tabs = None
        if self._active_rail is None:
            return
        self.side_editors = {}
        self.wave_tabs = QTabWidget(self._wave_group)
        for side in ("hi", "lo"):
            editor = InputWaveSideWidget(
                self._active_rail,
                side,
                options,
                rails,
                self._apply_linked_edit,
                parent=self.wave_tabs,
            )
            self.side_editors[side] = editor
            self.wave_tabs.addTab(editor, side.upper())
        self._wave_layout.addWidget(self.wave_tabs)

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
    ):
        super().__init__(parent)
        self.rail = rail
        self.side = side
        self._on_edit = on_edit
        layout = QVBoxLayout(self)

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
        layout.addLayout(mode_row)

        self.wave_edit = QLineEdit(getattr(rail, f"{side}_wave") or "0", self)
        self.wave_edit.setObjectName(f"input{side.title()}Wave")
        self.wave_edit.setPlaceholderText("0{29}1")
        layout.addWidget(self.wave_edit)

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
        )
        layout.addWidget(self.condition_section)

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
