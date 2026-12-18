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
from core.config_models import Parameter, PowerRail, PowerSeqConfig, build_timing_scenario
from core.timing_models import norm_hscale
from core.validator import validate
from core.vector_lower import elem_label
from gui.preferences import PREVIEW_FONT_SIZE_DEFAULT, PREVIEW_FONT_SIZES
from timing import (
    TIMING_EDGE_BOTH,
    TIMING_EDGE_HI_ONLY,
    TIMING_EDGE_LO_ONLY,
    SelectionRow,
    TimingExportOptions,
    generate_schemdraw_doc,
    render_schemdraw_svg_bytes,
    schemdraw_selection_rows,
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
    """名稱欄：點擊等同點對應的 checkbox。"""

    activated = Signal()

    def __init__(self, text: str, parent: QWidget | None = None):
        super().__init__(text, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.activated.emit()
        super().mouseReleaseEvent(event)


# 搜尋符合的列以半透明底色標示（深淺色主題下都可讀）。
_MATCH_STYLE = "background-color: rgba(255, 210, 60, 110);"


class _NodeCheckBox(QCheckBox):
    """可顯示部分勾選的勾選框；點擊時未勾或部分勾選 → 全勾，全勾 → 全取消。"""

    def __init__(self, text: str, parent: QWidget | None = None):
        super().__init__(text, parent)
        self.setTristate(True)

    def nextCheckState(self) -> None:
        self.setCheckState(
            Qt.CheckState.Unchecked
            if self.checkState() == Qt.CheckState.Checked
            else Qt.CheckState.Checked
        )


class _NodeSelectionDialog(QDialog):
    """Apply 把目前勾選回報給 on_apply 並保持開啟；Cancel／關閉不回報，放棄上次 Apply 之後的變更。

    一個訊號一行：純量 `[] name`；向量 `[] name [] row0 [] row1 …`，名稱勾選框負責全選／全取消，
    row 勾選框依欄對齊（所有向量的 row0 在同一欄）。清單上方釘著表頭 `[] All [] row0 [] row1 …`，
    批次控制所有訊號的名稱勾選框與各 rown；清單太寬時水平捲動，表頭同步。
    """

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
        self._rows: list[SelectionRow] = schemdraw_selection_rows(list(rails), parameters)
        self._checks: list[_NodeCheckBox] = []
        self._row_checks: list[list[QCheckBox]] = []
        self._labels: list[_NameLabel] = []
        self._row_header_checks: list[_NodeCheckBox] = []
        # 搜尋用文字：每個勾選單位（向量的一個 row，或純量本身）一組，內含元素顯示名與類型。
        self._unit_texts: list[list[tuple[str, ...]]] = []
        self._edge_buttons: dict[str, QRadioButton] = {}

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Simulation uses all nodes; only diagram lanes are filtered."))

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
        # 表頭釘在清單上方（不在捲動區內）；左右邊界對齊清單可視區（扣掉捲動區外框）。
        self.header_clip = QWidget(self)
        self.header_host = QWidget(self.header_clip)
        self.header_layout = QGridLayout(self.header_host)
        self.header_layout.setContentsMargins(2, 2, 2, 2)
        header_row = QHBoxLayout()
        header_row.setContentsMargins(self.scroll.frameWidth(), 0, self.scroll.frameWidth(), 0)
        header_row.addWidget(self.header_clip)
        layout.addLayout(header_row)

        self.rows_host = QWidget()
        self.rows_layout = QGridLayout(self.rows_host)
        self.rows_layout.setContentsMargins(2, 2, 2, 2)
        # 第 0、1 欄（名稱勾選框、名稱）與各 row 欄都維持內容寬度；多餘寬度留在最右側。
        widest = max((len(row.row_members) for row in self._rows), default=0)
        self.rows_layout.setColumnStretch(2 + widest, 1)
        self.scroll.setWidget(self.rows_host)
        layout.addWidget(self.scroll, stretch=1)

        for index, row in enumerate(self._rows):
            self._add_row(index, row, options.include_rails)
        self.rows_layout.setRowStretch(self.rows_layout.rowCount(), 1)
        self._build_header(widest)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Apply
            | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        # Apply 不是 AcceptRole，QDialogButtonBox 不會發出 accepted；這裡直接連接 clicked。
        buttons.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self._apply)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._refresh_summary()

    def _apply(self) -> None:
        options = self.export_options()
        if options is not None:
            self._on_apply(options)

    def _element_name(self, rail: PowerRail) -> str:
        """圖上顯示的元素名（2 維為 `base[row][col]`），搜尋以它為準。"""
        if rail.group_base is not None and rail.dim_params:
            return elem_label(rail.group_base, rail.bit_index, rail.dim_params, self._parameters)
        return rail.name

    def _add_row(self, index: int, row: SelectionRow, selected: frozenset[str]) -> None:
        name_check = _NodeCheckBox("", self.rows_host)
        name_check.setObjectName(f"schemdrawNode-{index}")
        label = _NameLabel(row.label, self.rows_host)
        line = self.rows_layout.rowCount()
        self.rows_layout.addWidget(name_check, line, 0)
        self.rows_layout.addWidget(label, line, 1)
        boxes: list[QCheckBox] = []
        for number, members in enumerate(row.row_members):
            box = QCheckBox(f"row{number}", self.rows_host)
            box.setObjectName(f"schemdrawNode-{index}-row{number}")
            box.setChecked(all(member.name in selected for member in members))
            self.rows_layout.addWidget(box, line, 2 + number)
            boxes.append(box)
        units = row.row_members or (row.members,)
        self._unit_texts.append([
            (*(self._element_name(member).casefold() for member in unit), unit[0].seq_type.casefold())
            for unit in units
        ])
        self._checks.append(name_check)
        self._row_checks.append(boxes)
        self._labels.append(label)
        if boxes:
            self._sync_name_check(index)
        else:
            name_check.setChecked(all(member.name in selected for member in row.members))
        for box in boxes:
            box.toggled.connect(lambda _checked, i=index: self._row_toggled(i))
        name_check.toggled.connect(lambda _checked: self._refresh_summary())
        name_check.clicked.connect(lambda _checked=False, i=index: self._name_clicked(i))
        label.activated.connect(lambda i=index: self._checks[i].click())

    def _build_header(self, widest: int) -> None:
        """表頭 `[] All [] row0 [] row1 …`：欄寬取清單各欄的內容寬度，與清單逐欄對齊。"""
        self._all_check = _NodeCheckBox("", self.header_host)
        self._all_label = _NameLabel("All", self.header_host)
        self.header_layout.addWidget(self._all_check, 0, 0)
        self.header_layout.addWidget(self._all_label, 0, 1)
        self._all_check.clicked.connect(
            lambda _checked=False: self._set_filtered(self._all_check.checkState() == Qt.CheckState.Checked)
        )
        self._all_label.activated.connect(self._all_check.click)
        widths = [
            self._all_check.sizeHint().width(),
            max(label.sizeHint().width() for label in [self._all_label, *self._labels]),
        ]
        for number in range(widest):
            header = _NodeCheckBox(f"row{number}", self.header_host)
            header.clicked.connect(lambda _checked=False, n=number: self._row_header_clicked(n))
            self.header_layout.addWidget(header, 0, 2 + number)
            self._row_header_checks.append(header)
            widths.append(max(
                box.sizeHint().width()
                for box in [header, *(boxes[number] for boxes in self._row_checks if len(boxes) > number)]
            ))
        for column, width in enumerate(widths):
            self.header_layout.setColumnMinimumWidth(column, width)
        self.header_host.adjustSize()
        self.header_clip.setFixedHeight(self.header_host.height())
        self.scroll.horizontalScrollBar().valueChanged.connect(
            lambda value: self.header_host.move(-value, 0)
        )

    def _sync_name_check(self, index: int) -> None:
        boxes = self._row_checks[index]
        checked = [box.isChecked() for box in boxes]
        state = (
            Qt.CheckState.Checked
            if all(checked)
            else Qt.CheckState.PartiallyChecked
            if any(checked)
            else Qt.CheckState.Unchecked
        )
        with QSignalBlocker(self._checks[index]):
            self._checks[index].setCheckState(state)

    def _row_toggled(self, index: int) -> None:
        self._sync_name_check(index)
        self._refresh_summary()

    def _name_clicked(self, index: int) -> None:
        self._set_node(index, self._checks[index].checkState() == Qt.CheckState.Checked)
        self._refresh_summary()

    def _row_header_clicked(self, number: int) -> None:
        """表頭 rown：把所有符合搜尋、且有該 row 的向量的 rown 設成表頭點擊後的狀態。"""
        checked = self._row_header_checks[number].checkState() == Qt.CheckState.Checked
        for index, boxes in enumerate(self._row_checks):
            if number < len(boxes) and self._unit_matches(index, number):
                with QSignalBlocker(boxes[number]):
                    boxes[number].setChecked(checked)
                self._sync_name_check(index)
        self._refresh_summary()

    def _set_node(self, index: int, checked: bool) -> None:
        """把符合搜尋的 row（純量則是它自己）設成 checked；不符合者不動。"""
        boxes = self._row_checks[index]
        if boxes:
            for number, box in enumerate(boxes):
                if self._unit_matches(index, number):
                    with QSignalBlocker(box):
                        box.setChecked(checked)
            self._sync_name_check(index)
        elif self._unit_matches(index, 0):
            with QSignalBlocker(self._checks[index]):
                self._checks[index].setChecked(checked)

    def _unit_matches(self, index: int, unit: int) -> bool:
        query = self.search.text().strip().casefold()
        if not query:
            return True
        return any(query in text for text in self._unit_texts[index][unit])

    def _node_matches(self, index: int) -> bool:
        return any(self._unit_matches(index, unit) for unit in range(len(self._unit_texts[index])))

    def _apply_filter(self, _query: str) -> None:
        searching = bool(self.search.text().strip())
        for index, label in enumerate(self._labels):
            matched = self._node_matches(index)
            label.setStyleSheet(_MATCH_STYLE if searching and matched else "")
            self._checks[index].setEnabled(matched)
            for number, box in enumerate(self._row_checks[index]):
                box.setEnabled(self._unit_matches(index, number))
        self._refresh_summary()

    def _set_filtered(self, selected: bool) -> None:
        for index in range(len(self._checks)):
            self._set_node(index, selected)
        self._refresh_summary()

    def _selected_names(self) -> frozenset[str]:
        names: set[str] = set()
        for row, name_check, boxes in zip(self._rows, self._checks, self._row_checks):
            if boxes:
                for members, box in zip(row.row_members, boxes):
                    if box.isChecked():
                        names.update(member.name for member in members)
            elif name_check.checkState() == Qt.CheckState.Checked:
                names.update(member.name for member in row.members)
        return frozenset(names)

    def _refresh_summary(self) -> None:
        total = sum(len(row.members) for row in self._rows)
        self.count_label.setText(f"{len(self._selected_names())} / {total} nodes selected")
        self._sync_headers()

    def _sync_headers(self) -> None:
        """表頭狀態只依符合搜尋、可被操作的勾選單位計算；沒有可操作單位時停用。"""
        all_units: list[bool] = []
        per_row: list[list[bool]] = [[] for _ in self._row_header_checks]
        for index, boxes in enumerate(self._row_checks):
            if boxes:
                for number, box in enumerate(boxes):
                    if self._unit_matches(index, number):
                        all_units.append(box.isChecked())
                        per_row[number].append(box.isChecked())
            elif self._unit_matches(index, 0):
                all_units.append(self._checks[index].checkState() == Qt.CheckState.Checked)
        self._set_header(self._all_check, all_units)
        self._all_label.setEnabled(bool(all_units))
        for header, units in zip(self._row_header_checks, per_row):
            self._set_header(header, units)

    @staticmethod
    def _set_header(header: _NodeCheckBox, units: list[bool]) -> None:
        header.setEnabled(bool(units))
        header.setCheckState(
            Qt.CheckState.Checked
            if units and all(units)
            else Qt.CheckState.PartiallyChecked
            if any(units)
            else Qt.CheckState.Unchecked
        )

    def export_options(self) -> TimingExportOptions | None:
        selected = self._selected_names()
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
