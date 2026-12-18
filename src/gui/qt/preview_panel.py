from __future__ import annotations

import copy
import os
from collections.abc import Callable, Sequence

from PySide6.QtCore import (
    QByteArray,
    QEvent,
    QObject,
    QPoint,
    QRunnable,
    QSignalBlocker,
    Qt,
    QThreadPool,
    QTimer,
    Signal,
)
from PySide6.QtGui import QFont, QImage, QMouseEvent, QPainter, QPixmap, QTextCursor
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from codegen import generate_c, generate_verilog
from core.config_edit import group_rails_into_nodes
from core.config_models import Parameter, PowerRail, PowerSeqConfig, build_timing_scenario
from core.param_expr import ParamExprError, eval_width
from core.timing_models import norm_hscale
from core.validator import validate
from gui.preferences import PREVIEW_FONT_SIZE_DEFAULT, PREVIEW_FONT_SIZES
from gui.qt.vector_edit import LinkedBitCheckBox
from timing import (
    TIMING_EDGE_BOTH,
    TIMING_EDGE_HI_ONLY,
    TIMING_EDGE_LO_ONLY,
    TimingExportOptions,
    generate_schemdraw_doc,
    render_schemdraw_svg_bytes,
)

PREVIEW_FONT_FAMILY = "Consolas"
PreviewGlobalsEdit = Callable[[int, int], None]
PreviewFontEdit = Callable[[int], None]


def _nearest_same_line(lines: Sequence[str], text: str, line: int) -> int:
    """回傳內容與 text 相同、且最接近 line 的行號；找不到時夾在 line 附近（不超過最後一行）。"""
    candidates = [index for index, value in enumerate(lines) if value == text]
    if not candidates:
        return min(line, len(lines) - 1)
    return min(candidates, key=lambda index: abs(index - line))


def _offset_key(document, offset: int) -> tuple[int, str, int]:
    block = document.findBlock(offset)
    return block.blockNumber(), block.text(), offset - block.position()


def _restore_offset(document, lines: Sequence[str], key: tuple[int, str, int]) -> int:
    line, text, column = key
    target = _nearest_same_line(lines, text, line)
    return document.findBlockByNumber(target).position() + min(column, len(lines[target]))


class _PreviewSignals(QObject):
    succeeded = Signal(int, str, object, str)
    failed = Signal(int, str, str)
    finished = Signal(object)


class _PreviewTask(QRunnable):
    def __init__(
        self,
        generation: int,
        language: str,
        config: PowerSeqConfig,
        project_path: str | None,
        options: TimingExportOptions,
    ):
        super().__init__()
        self.generation = generation
        self.language = language
        self.config = config
        self.project_path = project_path
        self.options = options
        self.signals = _PreviewSignals()

    def run(self) -> None:
        try:
            valid, errors = validate(self.config)
            status = "live" if valid else f"{len(errors)} validation error(s)"
            if self.language == "C":
                filename = self._c_filename()
                content = generate_c(self.config, output_filename=filename)
            elif self.language == "Verilog":
                filename = self._verilog_filename()
                content = generate_verilog(self.config, output_filename=filename)
            else:
                if not self.options.include_rails:
                    raise ValueError("No nodes selected. Choose lanes to preview.")
                scenario = build_timing_scenario(self.config)
                doc = generate_schemdraw_doc(
                    self.config,
                    scenario,
                    output_filename="preview",
                    include_rails=self.options.include_rails,
                    edge_kinds=self.options.edge_kinds,
                )
                content = render_schemdraw_svg_bytes(doc)
                edge_label = self._edge_label(self.options.edge_kinds)
                status = (
                    f"{status} · {len(self.options.include_rails)} nodes, "
                    f"{edge_label}, {len(doc.get('edge', []))} arrows"
                )
            self.signals.succeeded.emit(
                self.generation,
                self.language,
                content,
                status,
            )
        except Exception as error:
            self.signals.failed.emit(
                self.generation,
                self.language,
                str(error),
            )
        finally:
            self.signals.finished.emit(self)

    @staticmethod
    def _edge_label(edge_kinds: frozenset[str]) -> str:
        if edge_kinds == TIMING_EDGE_HI_ONLY:
            return "Hi arrows"
        if edge_kinds == TIMING_EDGE_LO_ONLY:
            return "Lo arrows"
        return "Hi+Lo arrows"

    def _c_filename(self) -> str:
        if self.project_path and self.project_path.lower().endswith(".json"):
            return os.path.splitext(self.project_path)[0] + ".c"
        return "power.c"

    def _verilog_filename(self) -> str | None:
        if self.project_path and self.project_path.lower().endswith(".json"):
            return os.path.splitext(self.project_path)[0] + ".v"
        return None


class _NameLabel(QLabel):
    """名稱欄：點擊等同點對應的 checkbox；Shift+點擊以 shift=True 回報（範圍選取）。"""

    activated = Signal(bool)

    def __init__(self, text: str, parent: QWidget | None = None):
        super().__init__(text, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.activated.emit(bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
        super().mouseReleaseEvent(event)


# 清單是一張格狀表：0 checkbox、1 名稱、2 row 文字（2 維）、3 起為元素欄；所有群組共用欄位，故會對齊。
_ROW_LABEL_COLUMN = 2
_ELEMENT_COLUMN = 3

# 搜尋符合的元素以半透明底色標示（深淺色主題下都可讀）。
_MATCH_STYLE = "background-color: rgba(255, 210, 60, 110);"


class _NodeSelectionDialog(QDialog):
    """Apply 把目前勾選回報給 on_apply 並保持開啟；Cancel／關閉不回報，放棄上次 Apply 之後的變更。"""

    def __init__(
        self,
        rails: Sequence[PowerRail],
        options: TimingExportOptions,
        parent: QWidget,
        *,
        on_apply: Callable[[TimingExportOptions], None],
        parameters: Sequence[Parameter] = (),
    ):
        super().__init__(parent)
        self.setWindowTitle("Schemdraw Preview — Select Nodes")
        self.setMinimumSize(420, 480)
        self._on_apply = on_apply
        self._parameters = parameters
        self._rails = list(rails)
        self._checks: list[LinkedBitCheckBox] = []
        # 搜尋標示的目標（元素的 checkbox；純量則是名稱欄，因為它的 checkbox 沒有文字）。
        self._highlights: list[QWidget] = []
        # 群組 checkbox（1 維一個、2 維每行一個）與它控制的元素在 _checks 中的索引。
        self._headers: list[tuple[QCheckBox, list[int]]] = []
        self._anchor_index = 0
        self._edge_buttons: dict[str, QRadioButton] = {}

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Simulation uses all nodes; only diagram lanes are filtered."))
        layout.addWidget(QLabel("Shift-click selects a range from the most recent unshifted click."))

        filter_row = QHBoxLayout()
        self.search = QLineEdit(self)
        self.search.setObjectName("schemdrawNodeSearch")
        self.search.setPlaceholderText("Search node")
        self.search.textChanged.connect(self._apply_filter)
        filter_row.addWidget(self.search, stretch=1)
        select_all = QPushButton("All", self)
        select_all.clicked.connect(lambda: self._set_filtered(True))
        filter_row.addWidget(select_all)
        select_none = QPushButton("None", self)
        select_none.clicked.connect(lambda: self._set_filtered(False))
        filter_row.addWidget(select_none)
        layout.addLayout(filter_row)

        self.count_label = QLabel(self)
        layout.addWidget(self.count_label)
        edge_group = QGroupBox("Condition arrows", self)
        edge_layout = QHBoxLayout(edge_group)
        selected_edge = (
            "hi"
            if options.edge_kinds == TIMING_EDGE_HI_ONLY
            else "lo"
            if options.edge_kinds == TIMING_EDGE_LO_ONLY
            else "both"
        )
        for key, label in (
            ("both", "Hi and Lo"),
            ("hi", "Hi only"),
            ("lo", "Lo only"),
        ):
            button = QRadioButton(label, edge_group)
            button.setObjectName(f"schemdrawEdge-{key}")
            button.setChecked(key == selected_edge)
            self._edge_buttons[key] = button
            edge_layout.addWidget(button)
        layout.addWidget(edge_group)

        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.rows_host = QWidget()
        self.rows_layout = QGridLayout(self.rows_host)
        self.rows_layout.setContentsMargins(2, 2, 2, 2)
        self.scroll.setWidget(self.rows_host)
        layout.addWidget(self.scroll, stretch=1)

        selected_rails = options.include_rails
        for node in group_rails_into_nodes(self._rails):
            head = node[0]
            if getattr(head, "group_base", None) is None:
                self._add_scalar(head, selected_rails)
            else:
                self._add_group(node, selected_rails)
        self.rows_layout.setRowStretch(self.rows_layout.rowCount(), 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Apply
            | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        # Apply 不是 AcceptRole，QDialogButtonBox 不會發出 accepted；這裡直接連接 clicked。
        buttons.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self._apply)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._sync_headers()
        self._update_count()

    def _apply(self) -> None:
        options = self.export_options()
        if options is not None:
            self._on_apply(options)

    def _node_toggled(self, index: int, checked: bool) -> None:
        if not 0 <= index < len(self._checks) or checked != self._checks[index].isChecked():
            return
        self._anchor_index = index
        self._sync_headers()
        self._update_count()

    def _shift_select_nodes(self, index: int) -> None:
        if not 0 <= index < len(self._checks):
            return
        checked = not self._checks[index].isChecked()
        low, high = sorted((self._anchor_index, index))
        for selected in range(low, high + 1):
            if not self._matches(selected):
                continue
            with QSignalBlocker(self._checks[selected]):
                self._checks[selected].setChecked(checked)
        self._sync_headers()
        self._update_count()

    def _matches(self, index: int) -> bool:
        query = self.search.text().strip().casefold()
        if not query:
            return True
        rail = self._rails[index]
        return query in rail.name.casefold() or query in rail.seq_type.casefold()

    def _apply_filter(self, _query: str) -> None:
        searching = bool(self.search.text().strip())
        for index, widget in enumerate(self._highlights):
            widget.setStyleSheet(_MATCH_STYLE if searching and self._matches(index) else "")
        self._sync_headers()

    def _set_filtered(self, selected: bool) -> None:
        for index, checkbox in enumerate(self._checks):
            if self._matches(index):
                checkbox.setChecked(selected)
        self._sync_headers()
        self._update_count()

    def _make_checkbox(
        self,
        rail: PowerRail,
        text: str,
        selected_rails: frozenset[str],
        highlight: QWidget | None = None,
    ) -> LinkedBitCheckBox:
        checkbox = LinkedBitCheckBox(text, self.rows_host)
        index = len(self._checks)
        checkbox.setObjectName(f"schemdrawNode-{index}")
        checkbox.setChecked(rail.name in selected_rails)
        checkbox.toggled.connect(
            lambda checked, selected=index: self._node_toggled(selected, checked)
        )
        checkbox.shiftClicked.connect(
            lambda selected=index: self._shift_select_nodes(selected)
        )
        self._checks.append(checkbox)
        self._highlights.append(highlight if highlight is not None else checkbox)
        return checkbox

    def _add_scalar(self, rail: PowerRail, selected_rails: frozenset[str]) -> None:
        row = self.rows_layout.rowCount()
        label = _NameLabel(f"[{rail.seq_type}] {rail.name}", self.rows_host)
        checkbox = self._make_checkbox(rail, "", selected_rails, highlight=label)
        index = len(self._checks) - 1
        label.activated.connect(
            lambda shift: self._shift_select_nodes(index) if shift else checkbox.toggle()
        )
        self.rows_layout.addWidget(checkbox, row, 0)
        self.rows_layout.addWidget(label, row, 1)

    def _add_header(self, row: int, base: str, indices: list[int]) -> None:
        """群組 checkbox（欄 0）與訊號名（欄 1）；它只控制 indices 那些元素。"""
        entry = len(self._headers)
        header = QCheckBox(self.rows_host)
        header.setObjectName(f"schemdrawGroup-{base}")
        header.setTristate(True)
        header.clicked.connect(lambda _checked=False, entry=entry: self._header_clicked(entry))
        self._headers.append((header, indices))
        name = _NameLabel(base, self.rows_host)
        name.activated.connect(lambda _shift=False: header.click())
        self.rows_layout.addWidget(header, row, 0)
        self.rows_layout.addWidget(name, row, 1)

    def _add_group(self, node: list[PowerRail], selected_rails: frozenset[str]) -> None:
        """向量群組：1 維整組一行、checkbox 控制整組；2 維每個 row 一行、行首 checkbox 只控制該行。"""
        base = node[0].group_base
        first = len(self._checks)
        dims = list(node[0].dim_params or [])
        cols = self._column_count(node, dims)
        if cols is None:
            row = self.rows_layout.rowCount()
            self._add_header(row, base, list(range(first, first + len(node))))
            for offset, rail in enumerate(node):
                label = f"row{offset}" if len(dims) == 1 else f"[{offset}]"
                checkbox = self._make_checkbox(rail, label, selected_rails)
                self.rows_layout.addWidget(checkbox, row, _ELEMENT_COLUMN + offset)
            return
        for row_index in range(len(node) // cols):
            row = self.rows_layout.rowCount()
            start = first + row_index * cols
            self._add_header(row, base, list(range(start, start + cols)))
            self.rows_layout.addWidget(QLabel(f"row{row_index}", self.rows_host), row, _ROW_LABEL_COLUMN)
            for col in range(cols):
                checkbox = self._make_checkbox(node[row_index * cols + col], f"col{col}", selected_rails)
                self.rows_layout.addWidget(checkbox, row, _ELEMENT_COLUMN + col)

    def _column_count(self, node: list[PowerRail], dims: list[str]) -> int | None:
        """2 維且能以 parameter 求出列數、整除元素數時回傳每列的欄數；否則 None（退回一行排完）。"""
        if len(dims) != 2:
            return None
        try:
            rows = eval_width(dims[0], self._parameters)
        except ParamExprError:
            return None
        if rows <= 0 or len(node) % rows:
            return None
        return len(node) // rows

    def _header_clicked(self, entry: int) -> None:
        _header, indices = self._headers[entry]
        targets = [index for index in indices if self._matches(index)]
        if not targets:
            return
        # 依元素目前狀態決定方向（不看 header 已被 Qt 切換過的狀態）：未全選就全選，已全選就全取消。
        checked = not all(self._checks[index].isChecked() for index in targets)
        for index in targets:
            with QSignalBlocker(self._checks[index]):
                self._checks[index].setChecked(checked)
        self._sync_headers()
        self._update_count()

    def _sync_headers(self) -> None:
        """依各自控制的元素（符合搜尋者）更新群組 checkbox：全選打勾、部分半選、全未選空白；沒有符合者時停用。"""
        for header, indices in self._headers:
            targets = [index for index in indices if self._matches(index)]
            states = [self._checks[index].isChecked() for index in (targets or indices)]
            if all(states):
                state = Qt.CheckState.Checked
            elif not any(states):
                state = Qt.CheckState.Unchecked
            else:
                state = Qt.CheckState.PartiallyChecked
            header.setEnabled(bool(targets))
            with QSignalBlocker(header):
                header.setCheckState(state)

    def _update_count(self) -> None:
        selected = sum(checkbox.isChecked() for checkbox in self._checks)
        self.count_label.setText(f"{selected} / {len(self._checks)} nodes selected")

    def export_options(self) -> TimingExportOptions | None:
        selected = frozenset(
            rail.name
            for rail, checkbox in zip(self._rails, self._checks)
            if checkbox.isChecked()
        )
        if not selected:
            QMessageBox.warning(self, "No Nodes Selected", "Select at least one node.")
            return None
        edge_kinds = (
            TIMING_EDGE_HI_ONLY
            if self._edge_buttons["hi"].isChecked()
            else TIMING_EDGE_LO_ONLY
            if self._edge_buttons["lo"].isChecked()
            else TIMING_EDGE_BOTH
        )
        return TimingExportOptions(include_rails=selected, edge_kinds=edge_kinds)


class PreviewPanel(QWidget):
    """Asynchronous Verilog, C, and Schemdraw preview panel."""

    renderCompleted = Signal(str, str)
    # Nodes 對話框開啟／關閉時發出，主視窗據此暫停節點編輯。
    nodeSelectionActiveChanged = Signal(bool)

    def __init__(
        self,
        *,
        on_timing_globals_changed: PreviewGlobalsEdit,
        on_font_size_changed: PreviewFontEdit,
        initial_font_size: int = PREVIEW_FONT_SIZE_DEFAULT,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self._on_timing_globals_changed = on_timing_globals_changed
        self._on_font_size_changed = on_font_size_changed
        self._config: PowerSeqConfig | None = None
        self._project_path: str | None = None
        self._selected_rails: frozenset[str] | None = None
        self._node_dialog: _NodeSelectionDialog | None = None
        self._edge_kinds = TIMING_EDGE_BOTH
        self._generation = 0
        self._workers: set[_PreviewTask] = set()
        self._source_image = QPixmap()
        self._zoom: float | None = None
        # 左鍵拖曳平移：按下時的滑鼠位置與捲軸值（僅在圖片溢出可視範圍時啟用）。
        self._pan_origin: QPoint | None = None
        self._pan_scroll = (0, 0)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._start_render)
        self._build_ui(initial_font_size)
        self._set_view_mode()

    def _build_ui(self, initial_font_size: int) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        header = QHBoxLayout()
        title = QLabel("Preview", self)
        title.setObjectName("panelHeading")
        header.addWidget(title)

        self.language_selector = QComboBox(self)
        self.language_selector.setObjectName("previewLanguage")
        self.language_selector.addItems(["Verilog", "C", "Schemdraw"])
        self.language_selector.currentTextChanged.connect(self._language_changed)
        header.addWidget(self.language_selector)

        self.font_selector = QComboBox(self)
        self.font_selector.setObjectName("previewFontSize")
        self.font_selector.addItems([str(size) for size in PREVIEW_FONT_SIZES])
        selected_font = (
            initial_font_size
            if initial_font_size in PREVIEW_FONT_SIZES
            else PREVIEW_FONT_SIZE_DEFAULT
        )
        self.font_selector.setCurrentText(str(selected_font))
        header.addWidget(self.font_selector)
        self.font_selector.currentTextChanged.connect(self._font_size_changed)

        self.timing_options = QWidget(self)
        timing_layout = QHBoxLayout(self.timing_options)
        timing_layout.setContentsMargins(0, 0, 0, 0)
        timing_layout.addWidget(QLabel("Steps"))
        self.steps_spin = QSpinBox(self.timing_options)
        self.steps_spin.setObjectName("previewSteps")
        self.steps_spin.setRange(10, 100000)
        self.steps_spin.setValue(50)
        timing_layout.addWidget(self.steps_spin)
        timing_layout.addWidget(QLabel("hscale"))
        self.hscale_spin = QSpinBox(self.timing_options)
        self.hscale_spin.setObjectName("previewHscale")
        self.hscale_spin.setRange(1, 100)
        self.hscale_spin.setValue(1)
        timing_layout.addWidget(self.hscale_spin)
        self.steps_spin.editingFinished.connect(self._commit_timing_globals)
        self.hscale_spin.editingFinished.connect(self._commit_timing_globals)
        header.addWidget(self.timing_options)

        self.nodes_button = QPushButton("Nodes...", self)
        self.nodes_button.setObjectName("previewNodes")
        self.nodes_button.clicked.connect(self._select_nodes)
        header.addWidget(self.nodes_button)
        self.refresh_button = QPushButton("Refresh", self)
        self.refresh_button.setObjectName("previewRefresh")
        self.refresh_button.clicked.connect(self.schedule_preview)
        header.addWidget(self.refresh_button)

        header.addStretch(1)
        self.status_label = QLabel(self)
        self.status_label.setObjectName("previewStatus")
        header.addWidget(self.status_label)
        layout.addLayout(header)

        self.code_view = QPlainTextEdit(self)
        self.code_view.setObjectName("previewCode")
        self.code_view.setReadOnly(True)
        self.code_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        layout.addWidget(self.code_view, stretch=1)

        self.image_scroll = QScrollArea(self)
        self.image_scroll.setObjectName("previewImageScroll")
        self.image_scroll.setWidgetResizable(False)
        self.image_scroll.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.image_label = QLabel(self.image_scroll)
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.image_scroll.setWidget(self.image_label)
        layout.addWidget(self.image_scroll, stretch=1)

        self.zoom_bar = QWidget(self)
        zoom_layout = QHBoxLayout(self.zoom_bar)
        zoom_layout.setContentsMargins(0, 0, 0, 0)
        zoom_layout.addWidget(QLabel("Zoom"))
        zoom_out = QPushButton("−", self.zoom_bar)
        zoom_out.setObjectName("previewZoomOut")
        zoom_out.clicked.connect(lambda: self._zoom_step(-1))
        zoom_layout.addWidget(zoom_out)
        self.zoom_label = QLabel("Fit", self.zoom_bar)
        self.zoom_label.setMinimumWidth(48)
        self.zoom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        zoom_layout.addWidget(self.zoom_label)
        zoom_in = QPushButton("+", self.zoom_bar)
        zoom_in.setObjectName("previewZoomIn")
        zoom_in.clicked.connect(lambda: self._zoom_step(1))
        zoom_layout.addWidget(zoom_in)
        fit = QPushButton("Fit", self.zoom_bar)
        fit.clicked.connect(self._zoom_fit)
        zoom_layout.addWidget(fit)
        zoom_layout.addStretch(1)
        layout.insertWidget(1, self.zoom_bar)
        # Ctrl＋滾輪以滑鼠位置為錨點縮放；工具列按鈕以可視區中心為錨點。其餘滾輪事件交回 QScrollArea 預設（垂直／Alt 水平捲動）。
        self.image_scroll.viewport().installEventFilter(self)
        self._set_font_size(selected_font, persist=False)

    def set_project(
        self,
        config: PowerSeqConfig,
        project_path: str | None,
        *,
        sync_timing_globals: bool = False,
    ) -> None:
        self._config = copy.deepcopy(config)
        self._project_path = project_path
        if sync_timing_globals:
            scenario = config.timing_scenario or {}
            steps = max(10, int(scenario.get("steps", 50)))
            hscale = norm_hscale(scenario.get("hscale", scenario.get("cond_step_delay", 1)))
            with QSignalBlocker(self.steps_spin), QSignalBlocker(self.hscale_spin):
                self.steps_spin.setValue(steps)
                self.hscale_spin.setValue(hscale)
        self.schedule_preview()

    def schedule_preview(self) -> None:
        if self._config is None:
            return
        self._generation += 1
        self.status_label.setStyleSheet("")
        self.status_label.setText("waiting...")
        self._timer.start(600 if self.language_selector.currentText() == "Schemdraw" else 300)

    def _language_changed(self, _language: str) -> None:
        self._set_view_mode()
        self.schedule_preview()

    def _set_view_mode(self) -> None:
        is_schemdraw = self.language_selector.currentText() == "Schemdraw"
        self.code_view.setVisible(not is_schemdraw)
        self.image_scroll.setVisible(is_schemdraw)
        self.zoom_bar.setVisible(is_schemdraw)
        self.timing_options.setVisible(is_schemdraw)
        self.nodes_button.setVisible(is_schemdraw)
        self.refresh_button.setVisible(is_schemdraw)
        self.font_selector.setVisible(not is_schemdraw)
        self.zoom_label.setText("Fit" if self._zoom is None else f"{round(self._zoom * 100)}%")

    def _font_size_changed(self, value: str) -> None:
        try:
            size = int(value)
        except ValueError:
            return
        self._set_font_size(size)

    def _set_font_size(self, size: int, *, persist: bool = True) -> None:
        if size not in PREVIEW_FONT_SIZES:
            size = PREVIEW_FONT_SIZE_DEFAULT
        font = QFont(PREVIEW_FONT_FAMILY)
        font.setStyleHint(QFont.StyleHint.Monospace)
        font.setPointSize(size)
        self.code_view.setFont(font)
        if persist:
            self._on_font_size_changed(size)

    def _commit_timing_globals(self) -> None:
        steps = max(10, self.steps_spin.value())
        hscale = norm_hscale(self.hscale_spin.value())
        with QSignalBlocker(self.steps_spin), QSignalBlocker(self.hscale_spin):
            self.steps_spin.setValue(steps)
            self.hscale_spin.setValue(hscale)
        self._on_timing_globals_changed(steps, hscale)

    def _select_nodes(self) -> None:
        if self._node_dialog is not None:
            self._node_dialog.raise_()
            self._node_dialog.activateWindow()
            return
        config = self._config
        if config is None:
            return
        rails = [
            rail for rail in config.rails
            if rail.seq_type in ("input", "output")
        ]
        if not rails:
            QMessageBox.warning(self, "No Nodes", "There are no Input or Output nodes to display.")
            return
        options = self._timing_options(config)
        dialog = _NodeSelectionDialog(
            rails,
            options,
            self,
            on_apply=self._apply_node_options,
            parameters=config.parameters,
        )
        dialog.finished.connect(self._on_node_dialog_finished)
        self._node_dialog = dialog
        self._set_node_selection_active(True)
        dialog.show()

    def _on_node_dialog_finished(self, _result: int) -> None:
        dialog = self._node_dialog
        self._node_dialog = None
        self._set_node_selection_active(False)
        if dialog is not None:
            dialog.deleteLater()

    def _set_node_selection_active(self, active: bool) -> None:
        self.timing_options.setEnabled(not active)
        self.nodeSelectionActiveChanged.emit(active)

    def close_node_selection(self) -> None:
        """關閉 Nodes 對話框（等同 Cancel，不回報未 Apply 的變更）。"""
        if self._node_dialog is not None:
            self._node_dialog.reject()

    def _apply_node_options(self, selected: TimingExportOptions) -> None:
        self._selected_rails = selected.include_rails
        self._edge_kinds = selected.edge_kinds
        self.schedule_preview()

    def reset_node_selection(self) -> None:
        """開啟另一個專案時呼叫：訊號選擇與箭頭種類回到預設，不沿用上一個專案的設定。"""
        self._selected_rails = None
        self._edge_kinds = TIMING_EDGE_BOTH

    def _timing_options(self, config: PowerSeqConfig) -> TimingExportOptions:
        exportable = frozenset(
            rail.name
            for rail in config.rails
            if rail.seq_type in ("input", "output")
        )
        selected = exportable if self._selected_rails is None else (
            self._selected_rails & exportable
        )
        if not selected:
            selected = exportable
        return TimingExportOptions(include_rails=selected, edge_kinds=self._edge_kinds)

    def _start_render(self) -> None:
        if self._config is None:
            return
        generation = self._generation
        language = self.language_selector.currentText()
        config = copy.deepcopy(self._config)
        options = self._timing_options(config)
        task = _PreviewTask(
            generation,
            language,
            config,
            self._project_path,
            options,
        )
        task.signals.succeeded.connect(self._render_succeeded)
        task.signals.failed.connect(self._render_failed)
        task.signals.finished.connect(self._discard_worker)
        self._workers.add(task)
        self.status_label.setText("rendering...")
        self._pool.start(task)

    def _discard_worker(self, worker: object) -> None:
        if isinstance(worker, _PreviewTask):
            self._workers.discard(worker)

    def _replace_code_text(self, text: str) -> None:
        # 重新渲染時保留捲動、游標與選取：依「行內容」對應到新文字的行，行數變動時仍停在同一段程式碼。
        view = self.code_view
        document = view.document()
        cursor = view.textCursor()
        anchor_key = _offset_key(document, cursor.anchor())
        position_key = _offset_key(document, cursor.position())
        top = view.firstVisibleBlock()
        top_line, top_text = top.blockNumber(), top.text()
        left = view.horizontalScrollBar().value()
        view.setPlainText(text)
        lines = text.split("\n")
        document = view.document()
        restored = QTextCursor(document)
        restored.setPosition(_restore_offset(document, lines, anchor_key))
        restored.setPosition(
            _restore_offset(document, lines, position_key), QTextCursor.MoveMode.KeepAnchor
        )
        view.setTextCursor(restored)
        # setTextCursor 會捲到游標位置，因此最後才設定捲動，讓最上方的行優先。
        view.verticalScrollBar().setValue(_nearest_same_line(lines, top_text, top_line))
        # 水平捲軸最後還原：setPlainText 會歸零，setTextCursor 會捲到游標欄位（游標常在行首）；
        # 超出新文字範圍時由 Qt 夾在最右可捲範圍。
        view.horizontalScrollBar().setValue(left)

    def _render_succeeded(
        self,
        generation: int,
        language: str,
        payload: object,
        status: str,
    ) -> None:
        if generation != self._generation or language != self.language_selector.currentText():
            return
        if language == "Schemdraw":
            renderer = QSvgRenderer(QByteArray(payload))
            size = renderer.defaultSize()
            if not renderer.isValid() or not size.isValid():
                self._render_failed(generation, language, "Could not decode the generated image.")
                return
            image = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(Qt.GlobalColor.transparent)
            painter = QPainter(image)
            renderer.render(painter)
            painter.end()
            if image.isNull():
                self._render_failed(generation, language, "Could not decode the generated image.")
                return
            self._source_image = QPixmap.fromImage(image)
            self._zoom = None
            self._refresh_image()
        else:
            self._replace_code_text(str(payload))
        self.status_label.setStyleSheet("")
        self.status_label.setText(status)
        self.renderCompleted.emit(language, status)

    def _render_failed(self, generation: int, language: str, message: str) -> None:
        if generation != self._generation or language != self.language_selector.currentText():
            return
        self.status_label.setStyleSheet("color: #cf222e;")
        self.status_label.setText("error")
        if language == "Schemdraw":
            self._source_image = QPixmap()
            self.image_label.setPixmap(QPixmap())
            self.image_label.setText(f"無法預覽：\n{message}")
            self.image_label.adjustSize()
            self.zoom_label.setText("—")
        else:
            self._replace_code_text(f"// 無法預覽：\n// {message}")
        self._update_pan_cursor()
        self.renderCompleted.emit(language, "error")

    def _zoom_step(self, direction: int, anchor: QPoint | None = None) -> None:
        """以 anchor（viewport 座標，預設為可視區中心）為錨點縮放一步。"""
        if self._source_image.isNull():
            return
        viewport = self.image_scroll.viewport()
        if anchor is None:
            anchor = QPoint(viewport.width() // 2, viewport.height() // 2)
        current = self._effective_zoom()
        factor = 1.2 if direction > 0 else 1 / 1.2
        new_zoom = max(0.1, min(5.0, current * factor))
        # 縮放前記下錨點對應的圖片座標，縮放後捲到同一位置，使該點維持在錨點下方。
        origin = self.image_label.mapTo(viewport, QPoint(0, 0))
        image_x = (anchor.x() - origin.x()) / current
        image_y = (anchor.y() - origin.y()) / current
        self._zoom = new_zoom
        self._refresh_image()
        self.image_scroll.horizontalScrollBar().setValue(round(image_x * new_zoom) - anchor.x())
        self.image_scroll.verticalScrollBar().setValue(round(image_y * new_zoom) - anchor.y())

    def _zoom_fit(self) -> None:
        self._zoom = None
        self._refresh_image()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.image_scroll.viewport():
            if (
                event.type() == QEvent.Type.Wheel
                and event.modifiers() & Qt.KeyboardModifier.ControlModifier
                and event.angleDelta().y() != 0
            ):
                self._zoom_step(
                    1 if event.angleDelta().y() > 0 else -1,
                    event.position().toPoint(),
                )
                return True
            if event.type() == QEvent.Type.Resize:
                self._update_pan_cursor()
            elif self._handle_pan_event(event):
                return True
        return super().eventFilter(watched, event)

    def _handle_pan_event(self, event: QEvent) -> bool:
        scroll = self.image_scroll
        if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            if not self._can_pan():
                return False
            self._pan_origin = event.position().toPoint()
            self._pan_scroll = (scroll.horizontalScrollBar().value(), scroll.verticalScrollBar().value())
            scroll.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            return True
        if event.type() == QEvent.Type.MouseMove and self._pan_origin is not None:
            delta = event.position().toPoint() - self._pan_origin
            scroll.horizontalScrollBar().setValue(self._pan_scroll[0] - delta.x())
            scroll.verticalScrollBar().setValue(self._pan_scroll[1] - delta.y())
            return True
        if (
            event.type() == QEvent.Type.MouseButtonRelease
            and event.button() == Qt.MouseButton.LeftButton
            and self._pan_origin is not None
        ):
            self._pan_origin = None
            self._update_pan_cursor()
            return True
        return False

    def _can_pan(self) -> bool:
        if self._source_image.isNull():
            return False
        viewport = self.image_scroll.viewport()
        return self.image_label.width() > viewport.width() or self.image_label.height() > viewport.height()

    def _update_pan_cursor(self) -> None:
        viewport = self.image_scroll.viewport()
        if self._can_pan():
            viewport.setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            viewport.unsetCursor()

    def _effective_zoom(self) -> float:
        if self._source_image.isNull():
            return 1.0
        if self._zoom is not None:
            return self._zoom
        viewport_width = max(1, self.image_scroll.viewport().width() - 8)
        return min(1.0, viewport_width / self._source_image.width())

    def _refresh_image(self) -> None:
        if self._source_image.isNull():
            return
        zoom = self._effective_zoom()
        size = self._source_image.size() * zoom
        scaled = self._source_image.scaled(
            size,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.image_label.setPixmap(scaled)
        self.image_label.resize(scaled.size())
        self.zoom_label.setText(
            "Fit" if self._zoom is None else f"{round(zoom * 100)}%"
        )
        self._update_pan_cursor()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._zoom is None and not self._source_image.isNull():
            self._refresh_image()
