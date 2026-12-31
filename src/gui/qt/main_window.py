from __future__ import annotations

import copy
import json
import os
import sys
from collections.abc import Callable
from zipfile import BadZipFile

from openpyxl.utils.exceptions import InvalidFileException
from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QAction, QColor, QKeyEvent, QKeySequence, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QDockWidget,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStatusBar,
    QTabWidget,
    QToolBar,
    QVBoxLayout,
    QWidget,
)
from xlrd.biffh import XLRDError

from core.cond_edit import CondEditModel
from core.config_edit import (
    delete_nodes,
    group_rails_into_nodes,
    next_rail_name,
    node_index_to_rail_span,
    resize_list,
    set_group_metadata,
    vector_shape_label,
    width_expr_from_dims,
)
from core.config_models import DEFAULT_PULSE, PowerRail, PowerSeqConfig, normalize_pulse_name
from core.param_expr import eval_width
from core.project_session import ProjectSession
from core.validator import validate
from core.version import APP_AUTHOR, APP_NAME, APP_VERSION
from gui.app_project_io import _write_config_file
from gui.qt.condition_editor import ConditionSectionWidget, ScalarConditionEditor
from gui.qt.dimension_editor import DimensionEditor
from gui.qt.elided_label import ElidedLabel
from gui.qt.input_timing_editor import InputTimingEditor, InputWaveEditor
from gui.qt.pin_button import PinButton, set_native_topmost
from gui.qt.preview_panel import PreviewPanel
from gui.qt.pulse_editor import PulseEditor
from gui.qt.slice_assignment import SliceAssignmentEditor
from gui.qt.theme import apply_semantic_colors
from gui.settings import GuiSettings, RecentFiles
from pipeline import export as run_export

_NODE_LOCK_HINT = "Node selection is open: node editing is paused"

_FILE_ACTION_ERRORS = (
    OSError,
    ValueError,
    TypeError,
    KeyError,
    RuntimeError,
    ImportError,
    BadZipFile,
    InvalidFileException,
    XLRDError,
)


class ReorderableNodeList(QListWidget):
    orderChanged = Signal(list)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Delete:
            window = self.window()
            if isinstance(window, QtMainWindow):
                window.delete_selected_node()
                event.accept()
                return
        super().keyPressEvent(event)

    def dropEvent(self, event) -> None:
        super().dropEvent(event)
        order = [self.item(index).data(Qt.ItemDataRole.UserRole) for index in range(self.count())]
        self.orderChanged.emit(order)


class QtMainWindow(QMainWindow):
    """Power Sequence Generator's main editing window."""

    SEQ_TYPES = (("Output", "output"), ("Input", "input"), ("Internal", "internal"))

    def __init__(
        self,
        *,
        recent: RecentFiles | None = None,
        gui_settings: GuiSettings | None = None,
    ):
        super().__init__()
        self._gui_settings = gui_settings if gui_settings is not None else GuiSettings()
        self._session = ProjectSession(
            base_title="Power Sequence Generator",
            undo_limit=100,
            recent=recent if recent is not None else RecentFiles(),
        )
        self._selected_node = -1
        self._status_before_lock = ""
        self._topmost = False
        self.setMinimumSize(900, 560)
        self._build_ui()
        self._build_actions()
        self._refresh_nodes()
        self._apply_theme(self.theme_selector.currentText())
        self._update_title()

    @property
    def config(self) -> PowerSeqConfig:
        return self._session.config

    @property
    def project_path(self) -> str | None:
        return self._session.path

    @property
    def is_dirty(self) -> bool:
        return self._session.is_dirty

    def _build_ui(self) -> None:
        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.setObjectName("workspaceSplitter")
        self.workspace_splitter = splitter
        splitter.setChildrenCollapsible(True)
        self.setCentralWidget(splitter)

        self._navigator_panel = self._build_navigator()
        self._editor_panel = self._build_editor()
        splitter.addWidget(self._navigator_panel)
        splitter.addWidget(self._editor_panel)
        splitter.addWidget(self._build_preview())
        splitter.setSizes([260, 440, 360])

        toolbar = QToolBar("Workspace", self)
        toolbar.setMovable(False)
        toolbar.addWidget(QLabel("Theme: "))
        self.theme_selector = QComboBox()
        self.theme_selector.addItems(["System", "Light", "Dark"])
        self.theme_selector.setCurrentText(self._gui_settings.get_theme())
        self.theme_selector.currentTextChanged.connect(self._apply_theme)
        toolbar.addWidget(self.theme_selector)
        self.addToolBar(toolbar)

        status = QStatusBar(self)
        self.setStatusBar(status)
        self._status_label = QLabel("Ready")
        status.addPermanentWidget(self._status_label)
        self.validation_button = QPushButton("Validation")
        self.validation_button.clicked.connect(self._toggle_validation_dock)
        self.validation_button.hide()
        status.addPermanentWidget(self.validation_button)
        self.validation_dock = QDockWidget("Validation", self)
        self.validation_dock.setObjectName("validationDock")
        self.validation_list = QListWidget(self.validation_dock)
        self.validation_list.itemClicked.connect(self._jump_to_validation_error)
        self.validation_dock.setWidget(self.validation_list)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.validation_dock)
        self.validation_dock.hide()
        self._stats_label = QLabel()
        status.addWidget(self._stats_label)

    def _build_navigator(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(10, 10, 10, 10)

        heading = QLabel("Project")
        heading.setObjectName("panelHeading")
        layout.addWidget(heading)

        self.node_search = QLineEdit()
        self.node_search.setObjectName("nodeSearch")
        self.node_search.setPlaceholderText("Search nodes (Ctrl+F)")
        self.node_search.textChanged.connect(self._filter_nodes)
        layout.addWidget(self.node_search)

        node_group = QGroupBox("Nodes")
        node_layout = QVBoxLayout(node_group)
        self.node_list = ReorderableNodeList()
        self.node_list.setObjectName("nodeList")
        self.node_list.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.node_list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.node_list.currentRowChanged.connect(self._select_node)
        self.node_list.itemSelectionChanged.connect(self._update_delete_label)
        self.node_list.orderChanged.connect(self._reorder_nodes)
        node_layout.addWidget(self.node_list)

        buttons = QHBoxLayout()
        self.add_node_button = QPushButton("Add")
        self.add_node_button.clicked.connect(self.add_node)
        self.delete_node_button = QPushButton("Delete")
        self.delete_node_button.clicked.connect(self.delete_selected_node)
        buttons.addWidget(self.add_node_button)
        buttons.addWidget(self.delete_node_button)
        node_layout.addLayout(buttons)
        layout.addWidget(node_group, stretch=1)

        self.dimension_editor = DimensionEditor(self._apply_dimension_edit)
        layout.addWidget(self.dimension_editor)

        self.pulse_editor = PulseEditor(self._apply_pulses)
        layout.addWidget(self.pulse_editor)
        return panel

    def _build_editor(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 10, 12, 10)

        self.editor_heading = ElidedLabel("Node Editor")
        self.editor_heading.setObjectName("panelHeading")
        layout.addWidget(self.editor_heading)

        self.node_tabs = QTabWidget()
        self.node_tabs.setObjectName("nodeEditorTabs")
        # Properties 頁用單一捲動區，Node Properties 下方接 Timing 區塊（input/output/internal 共用）。
        properties_page = QScrollArea()
        properties_page.setWidgetResizable(True)
        properties_page.setFrameShape(QScrollArea.Shape.NoFrame)
        properties_content = QWidget()
        properties_layout = QVBoxLayout(properties_content)
        self.editor_group = QGroupBox("Node Properties")
        form = QFormLayout(self.editor_group)
        self.name_edit = QLineEdit()
        self.name_edit.setObjectName("nodeNameEdit")
        self.name_edit.editingFinished.connect(self._apply_node_name)
        self.type_selector = QComboBox()
        self.type_selector.setObjectName("nodeTypeSelector")
        for label, value in self.SEQ_TYPES:
            self.type_selector.addItem(label, value)
        self.type_selector.currentIndexChanged.connect(self._apply_node_type)
        form.addRow("Name", self.name_edit)
        form.addRow("Type", self.type_selector)
        self.dimension_count_selector = QComboBox(self.editor_group)
        self.dimension_count_selector.setObjectName("nodeDimensionCount")
        for count in range(3):
            self.dimension_count_selector.addItem(str(count), count)
        self.dimension_count_selector.currentIndexChanged.connect(
            self._apply_node_dimension_count
        )
        form.addRow("Dimension", self.dimension_count_selector)
        # Row／Col 列直接進同一張表單，與 Name／Dimension 共用欄位寬度。
        self._node_form = form
        self._node_fixed_row_count = form.rowCount()
        self.dimension_selectors: list[QComboBox] = []
        properties_layout.addWidget(self.editor_group)

        # 無框容器：讓內部的 Debounce／Signal Timing／Power Cell 框直接當作 Node Properties
        # 下方的同層區塊，避免框中框；此容器只作為整段 timing 的顯示／隱藏把手。
        self.timing_group = QWidget()
        self.timing_group.setObjectName("nodeTimingGroup")
        timing_layout = QVBoxLayout(self.timing_group)
        timing_layout.setContentsMargins(0, 0, 0, 0)
        self.input_timing_editor = InputTimingEditor(self._apply_input_timing_edit)
        timing_layout.addWidget(self.input_timing_editor)
        properties_layout.addWidget(self.timing_group)
        # Slice：維度向量的索引→群組指派（output／internal／input 共用；各群組條件在 Conditions 分頁）。
        # 放在 Timing 之下：Timing 依節點型別變高度，Slice 只隨維度出現，放最後讓 Node Properties 與 Timing 位置穩定。
        self.slice_editor = SliceAssignmentEditor(self._apply_slice_assignment_edit)
        properties_layout.addWidget(self.slice_editor)
        properties_layout.addStretch(1)

        properties_page.setWidget(properties_content)
        self.node_tabs.addTab(properties_page, "Properties")

        # Conditions 分頁：output/internal 用 ScalarConditionEditor（Hi/Lo/Force）；
        # input 用 InputWaveEditor（Signal Timing 模擬激勵）。兩個編輯器只是隱藏的頁面擁有者，
        # 依節點型別與 slice 群組數，把它們的 pages 動態放成 Properties 之後的 Conditions 分頁
        # （無群組一個、有群組每群組一個，else 最後）。
        self.condition_editor = ScalarConditionEditor(
            self._apply_condition_edit,
            panel,
            on_slice_edit=self._apply_slice_edit,
        )
        self.input_wave_editor = InputWaveEditor(self._apply_input_timing_edit, panel)
        # 目前停留的分頁位置："properties"、"else"（最後一頁）或群組序號（0 起算）；換節點時據此還原。
        self._conditions_slot: str | int = "properties"
        self._conditions_editor: ScalarConditionEditor | InputWaveEditor = self.condition_editor
        self.node_tabs.currentChanged.connect(self._on_node_tab_changed)
        layout.addWidget(self.node_tabs)
        return panel

    def _build_preview(self) -> QWidget:
        self.preview = PreviewPanel(
            on_timing_globals_changed=self._apply_timing_globals,
            on_font_size_changed=self._gui_settings.set_preview_font_size,
            initial_font_size=self._gui_settings.get_preview_font_size(),
        )
        self.preview.setObjectName("previewPanel")
        self.preview.nodeSelectionActiveChanged.connect(self._on_node_selection_active_changed)
        return self.preview

    def _on_node_selection_active_changed(self, active: bool) -> None:
        """Nodes 對話框開著時暫停節點編輯；預覽、File、View 維持可用。"""
        self._navigator_panel.setEnabled(not active)
        self._editor_panel.setEnabled(not active)
        self.validation_list.setEnabled(not active)
        for action in self._edit_menu.actions():
            action.setEnabled(not active)
        if active:
            self._status_before_lock = self._status_label.text()
            self._status_label.setText(_NODE_LOCK_HINT)
        elif self._status_label.text() == _NODE_LOCK_HINT:
            self._status_label.setText(self._status_before_lock)

    def _build_actions(self) -> None:
        file_menu = self.menuBar().addMenu("&File")
        self._add_action(file_menu, "&Open...", QKeySequence.StandardKey.Open, self._open_dialog)
        self.recent_menu = file_menu.addMenu("Recent projects")
        self.recent_menu.aboutToShow.connect(self._populate_recent_menu)
        self._add_action(file_menu, "&Save", QKeySequence.StandardKey.Save, self._save)
        self._add_action(
            file_menu,
            "Save &As...",
            QKeySequence("Ctrl+Shift+S"),
            self._save_as_dialog,
        )
        file_menu.addSeparator()
        export_menu = file_menu.addMenu("Export")
        self._add_action(export_menu, "Verilog...", QKeySequence("Ctrl+G"), lambda: self._export("verilog"))
        self._add_action(export_menu, "C source...", QKeySequence("Ctrl+Shift+G"), lambda: self._export("c"))
        self._add_action(export_menu, "Draw.io...", QKeySequence("Ctrl+E"), lambda: self._export("drawio"))
        self._add_action(export_menu, "Schemdraw...", QKeySequence("Ctrl+Shift+E"), lambda: self._export("schemdraw"))
        self._add_action(export_menu, "Excel workbook...", None, self._export_excel)
        file_menu.addSeparator()
        self._add_action(file_menu, "E&xit", QKeySequence.StandardKey.Quit, self.close)

        edit_menu = self.menuBar().addMenu("&Edit")
        self._edit_menu = edit_menu
        self._add_action(edit_menu, "Undo", QKeySequence.StandardKey.Undo, self.undo)
        self._add_action(edit_menu, "Redo", QKeySequence.StandardKey.Redo, self.redo)
        self._add_action(
            edit_menu,
            "Add Node",
            QKeySequence("Ctrl+N"),
            self.add_node,
        )
        self._add_action(edit_menu, "Delete Selected Nodes", None, self.delete_selected_node)

        view_menu = self.menuBar().addMenu("&View")
        self.preview_action = QAction("Show Preview", self)
        self.preview_action.setCheckable(True)
        self.preview_action.setChecked(True)
        self.preview_action.toggled.connect(self._toggle_preview)
        view_menu.addAction(self.preview_action)
        self.validation_action = self.validation_dock.toggleViewAction()
        view_menu.addAction(self.validation_action)
        self._add_action(view_menu, "Focus Node Search", QKeySequence("Ctrl+F"), self.node_search.setFocus)

        help_menu = self.menuBar().addMenu("&Help")
        self._add_action(help_menu, "Keyboard Shortcuts", QKeySequence("F1"), self._show_help)
        self._add_action(help_menu, "About", None, self._show_about)

        # Always on top：圖示切換鈕放在選單列最右端（視窗右上角）。
        self.pin_button = PinButton(self)
        self.pin_button.toggled.connect(self._toggle_topmost)
        self.menuBar().setCornerWidget(self.pin_button, Qt.Corner.TopRightCorner)

    @staticmethod
    def _add_action(menu, text: str, shortcut, callback) -> QAction:
        action = QAction(text, menu)
        if shortcut is not None:
            action.setShortcut(shortcut)
        action.triggered.connect(lambda _checked=False: callback())
        menu.addAction(action)
        return action

    def _populate_recent_menu(self) -> None:
        self.recent_menu.clear()
        paths = self._session.recent.list()
        if not paths:
            empty = self.recent_menu.addAction("(No recent projects)")
            empty.setEnabled(False)
            return
        for path in paths:
            action = self.recent_menu.addAction(path)
            action.triggered.connect(
                lambda _checked=False, selected=path: self._open_recent(selected)
            )

    def _open_recent(self, path: str) -> None:
        if not self._confirm_discard_changes():
            return
        try:
            self.open_project(path)
        except _FILE_ACTION_ERRORS as error:
            self._show_error("Open failed", str(error))

    def _toggle_preview(self, visible: bool) -> None:
        self.workspace_splitter.widget(2).setVisible(visible)

    def _toggle_topmost(self, enabled: bool) -> None:
        # 用 SetWindowPos 切換置頂：不走 setWindowFlag＋show()（會閃一下），也不用 QWindow.setFlag（會清掉最大化狀態）。
        # 尚未建立原生視窗時只設 Widget 旗標，等顯示時自然套用。
        self._topmost = enabled
        if self.windowHandle() is None:
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, enabled)
        else:
            set_native_topmost(int(self.winId()), enabled)

    def _toggle_validation_dock(self) -> None:
        self.validation_dock.setVisible(not self.validation_dock.isVisible())

    def _update_validation(self) -> None:
        _valid, errors = validate(self.config)
        self.validation_list.clear()
        nodes = group_rails_into_nodes(self.config.rails)
        for error in errors:
            item = QListWidgetItem(error)
            name = self._extract_quoted_name(error)
            node_index = next(
                (
                    index for index, node in enumerate(nodes)
                    if name and any(rail.name == name for rail in node)
                ),
                -1,
            )
            item.setData(Qt.ItemDataRole.UserRole, node_index)
            self.validation_list.addItem(item)
        has_errors = bool(errors)
        self.validation_button.setText(f"Validation ⚠ {len(errors)}")
        self.validation_button.setVisible(has_errors)
        if not has_errors:
            self.validation_dock.hide()

    @staticmethod
    def _extract_quoted_name(message: str) -> str | None:
        start = message.find("'")
        if start < 0:
            return None
        end = message.find("'", start + 1)
        return message[start + 1:end] if end > start + 1 else None

    def _jump_to_validation_error(self, item: QListWidgetItem) -> None:
        node_index = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(node_index, int) or node_index < 0:
            return
        self.node_search.clear()
        self.node_list.setCurrentRow(node_index)
        self.node_tabs.setCurrentIndex(1)

    def _show_help(self) -> None:
        QMessageBox.information(
            self,
            "Keyboard Shortcuts",
            "Ctrl+N  Add node\n"
            "Ctrl+O  Open project\n"
            "Ctrl+S  Save\n"
            "Ctrl+Shift+S  Save as\n"
            "Ctrl+G  Export Verilog\n"
            "Ctrl+Shift+G  Export C\n"
            "Ctrl+E  Export Draw.io\n"
            "Ctrl+Shift+E  Export Schemdraw\n"
            "Ctrl+F  Focus node search\n"
            "Ctrl+Z / Ctrl+Y  Undo / Redo\n"
            "Delete  Delete selected nodes\n"
            "F1  Show this help",
        )

    def _show_about(self) -> None:
        QMessageBox.about(
            self,
            f"About {APP_NAME}",
            f"{APP_NAME}\n{APP_VERSION}\nCopyright {APP_AUTHOR}",
        )

    def _export(self, kind: str) -> None:
        options = None
        if kind == "schemdraw":
            if not self.config.rails:
                QMessageBox.warning(self, "Schemdraw Export", "Add nodes before exporting.")
                return
            options = self.preview._timing_options(self.config)
        filters = {
            "verilog": ("Export Verilog", "Verilog (*.v)", ".v"),
            "c": ("Export C source", "C source (*.c)", ".c"),
            "drawio": ("Export Draw.io", "Draw.io XML (*.xml)", ".xml"),
            "schemdraw": (
                "Export Schemdraw",
                "SVG (*.svg);;PNG (*.png);;PDF (*.pdf)",
                ".svg",
            ),
        }
        title, file_filter, default_extension = filters[kind]
        path, selected_filter = QFileDialog.getSaveFileName(
            self, title, "", file_filter
        )
        if not path:
            return
        extension = os.path.splitext(path)[1].lower()
        if not extension:
            selected_extension = selected_filter[
                selected_filter.rfind("*.") + 1:
                selected_filter.rfind(")")
            ] if "*." in selected_filter else default_extension
            path += selected_extension or default_extension
        try:
            result = run_export(self.config, kind, path, opts=options)
        except _FILE_ACTION_ERRORS as error:
            self._show_error("Export failed", str(error))
            return
        if result.ok:
            self._status_label.setText(result.summary)
        else:
            self._update_validation()
            self.validation_dock.show()
            QMessageBox.warning(self, "Validation Failed", "\n".join(result.errors))

    def _export_excel(self) -> None:
        path, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Export Excel Workbook",
            "",
            "Excel workbook (*.xlsx);;Macro-enabled workbook (*.xlsm)",
        )
        if not path:
            return
        if not os.path.splitext(path)[1]:
            path += ".xlsm" if selected_filter.endswith("*.xlsm)") else ".xlsx"
        try:
            _write_config_file(self.config, path)
        except _FILE_ACTION_ERRORS as error:
            self._show_error("Excel export failed", str(error))
            return
        self._status_label.setText(f"Exported {os.path.basename(path)}")

    def _filter_nodes(self, query: str) -> None:
        normalized = query.strip().casefold()
        for index in range(self.node_list.count()):
            item = self.node_list.item(index)
            item.setHidden(normalized not in item.text().casefold())

    def _update_delete_label(self) -> None:
        multiple = len(self.node_list.selectedItems()) > 1
        self.delete_node_button.setText("Delete selected" if multiple else "Delete")

    def _reorder_nodes(self, order: list) -> None:
        nodes = group_rails_into_nodes(self.config.rails)
        normalized = [int(index) for index in order]
        if sorted(normalized) != list(range(len(nodes))):
            self._refresh_nodes(self._selected_node)
            return
        if normalized == list(range(len(nodes))):
            return
        selected_origin = self.node_list.currentItem()
        selected_index = (
            int(selected_origin.data(Qt.ItemDataRole.UserRole))
            if selected_origin is not None
            else 0
        )
        self._session.push_undo(self.config)
        self.config.rails = [
            rail for index in normalized for rail in nodes[index]
        ]
        self._session.mark_edited()
        new_index = normalized.index(selected_index)
        self._refresh_nodes(new_index)
        self._status_label.setText("Reordered nodes")

    def _refresh_nodes(self, selected: int | None = None) -> None:
        self._update_validation()
        self._update_stats()
        self.dimension_editor.set_from_config(self.config.parameters, self.config.dimensions)
        self.pulse_editor.set_pulses(self.config.pulses)
        nodes = group_rails_into_nodes(self.config.rails)
        blocker = QSignalBlocker(self.node_list)
        self.node_list.clear()
        for node in nodes:
            head = node[0]
            name = head.group_base or head.name
            suffix = (
                f"  [{vector_shape_label(node, self.config.parameters)}]" if head.group_base else ""
            )
            item = QListWidgetItem(f"{name}{suffix}")
            item.setData(Qt.ItemDataRole.UserRole, self.node_list.count())
            item.setData(Qt.ItemDataRole.UserRole + 1, head.seq_type)
            self.node_list.addItem(item)
        del blocker
        self._filter_nodes(self.node_search.text())
        self._update_delete_label()

        if nodes:
            index = selected if selected is not None else min(self._selected_node, len(nodes) - 1)
            self.node_list.setCurrentRow(index)
            self._select_node(index)
        else:
            self._selected_node = -1
            self._show_node_editor(None)
        self.preview.set_project(
            self.config,
            self.project_path,
            sync_timing_globals=True,
        )
        self._update_title()

    def _select_node(self, index: int) -> None:
        self._selected_node = index
        nodes = group_rails_into_nodes(self.config.rails)
        self._show_node_editor(nodes[index] if 0 <= index < len(nodes) else None)
        apply_semantic_colors(self, self.theme_selector.currentText())

    def _show_node_editor(self, node: list[PowerRail] | None) -> None:
        if not node:
            self.node_tabs.setEnabled(False)
            self.editor_group.setEnabled(False)
            self.editor_heading.setFullText("Node Editor")
            with QSignalBlocker(self.name_edit):
                self.name_edit.clear()
            self._render_node_dimension_controls([])
            self._show_condition_editors(None)
            self.slice_editor.set_node(None)
            self.input_timing_editor.set_node(None, self.config.rails, self.config.pulses)
            self.timing_group.setVisible(False)
            return

        self.node_tabs.setEnabled(True)
        head = node[0]
        self.editor_group.setEnabled(True)
        node_name = head.group_base or head.name
        self.editor_heading.setFullText(f"Node Editor: {node_name}")
        with QSignalBlocker(self.name_edit):
            self.name_edit.setText(node_name)
        with QSignalBlocker(self.type_selector):
            type_index = self.type_selector.findData(head.seq_type)
            self.type_selector.setCurrentIndex(type_index)
        self._render_node_dimension_controls(node)
        self._show_condition_editors(node)
        self.slice_editor.set_node(head, self.config.parameters)
        self.input_timing_editor.set_node(
            node,
            self.config.rails,
            self.config.pulses,
            self.config.parameters,
        )
        # internal 是純組合 wire，無 debounce／Power Cell，整個 Timing 區塊隱藏。
        self.timing_group.setVisible(head.seq_type != "internal")

    def _show_condition_editors(self, node: list[PowerRail] | None) -> None:
        # Conditions 分頁：input 顯示 Signal Timing（InputWaveEditor），其餘顯示 Hi/Lo/Force。
        head = node[0] if node else None
        is_input = head is not None and head.seq_type == "input"
        tabs = self.node_tabs
        with QSignalBlocker(tabs):
            while tabs.count() > 1:
                tabs.removeTab(1)
        if head is None or is_input:
            self.condition_editor.set_node(None, self.config.rails)
        else:
            self.condition_editor.set_node(
                head,
                self.config.rails,
                parameters=self.config.parameters,
            )
        self.input_wave_editor.set_node(
            node if is_input else None,
            self.config.rails,
            self.config.parameters,
        )
        editor = self.input_wave_editor if is_input else self.condition_editor
        self._conditions_editor = editor
        with QSignalBlocker(tabs):
            for title, page in editor.pages:
                tabs.addTab(page, title)
            tabs.setCurrentIndex(self._conditions_tab_index(len(editor.pages)))
        self._on_node_tab_changed(tabs.currentIndex())

    def _conditions_tab_index(self, page_count: int) -> int:
        """依上次停留位置決定新節點要停的分頁：同序號群組，沒有就停最後一頁（else）。"""
        slot = self._conditions_slot
        if slot == "properties":
            return 0
        if isinstance(slot, int) and slot < page_count - 1:
            return 1 + slot
        return page_count

    def _on_node_tab_changed(self, index: int) -> None:
        if index <= 0:
            self._conditions_slot = "properties"
            return
        last = self.node_tabs.count() - 1
        self._conditions_slot = "else" if index == last else index - 1
        self._conditions_editor.select_page(index - 1)

    def _clear_node_dimension_rows(self) -> None:
        # takeRow 只取出列、不刪 widget；selector 自己的 signal 會再觸發重繪，故延後釋放。
        while self._node_form.rowCount() > self._node_fixed_row_count:
            taken = self._node_form.takeRow(self._node_form.rowCount() - 1)
            for item in (taken.labelItem, taken.fieldItem):
                widget = item.widget() if item is not None else None
                if widget is not None:
                    widget.hide()
                    widget.deleteLater()

    def _render_node_dimension_controls(self, node: list[PowerRail]) -> None:
        self._clear_node_dimension_rows()
        self.dimension_selectors = []
        if not node:
            with QSignalBlocker(self.dimension_count_selector):
                self.dimension_count_selector.setCurrentIndex(0)
            return

        head = node[0]
        dimensions = list(self.config.dimensions)
        current_dims = list(head.dim_params or [])
        count = len(current_dims)
        with QSignalBlocker(self.dimension_count_selector):
            self.dimension_count_selector.setCurrentIndex(
                max(0, self.dimension_count_selector.findData(count))
            )

        for axis_index in range(count):
            selector = QComboBox(self.editor_group)
            selector.setObjectName(f"nodeDimension-{axis_index}")
            selected = current_dims[axis_index] if axis_index < len(current_dims) else None
            if not dimensions and selected is None:
                selector.addItem("(No dimensions declared)", None)
            for name in dimensions:
                selector.addItem(name, name)
            if selected and selected not in dimensions:
                selector.addItem(f"{selected} (existing)", selected)
            if selected:
                selected_index = selector.findData(selected)
            elif dimensions:
                selected_index = min(axis_index, len(dimensions) - 1)
            else:
                selected_index = 0
            with QSignalBlocker(selector):
                selector.setCurrentIndex(max(0, selected_index))
            selector.currentIndexChanged.connect(self._apply_node_dimension_selection)
            self._node_form.addRow("Row" if axis_index == 0 else "Col", selector)
            self.dimension_selectors.append(selector)

    def _apply_node_dimension_count(self, index: int) -> None:
        count = self.dimension_count_selector.itemData(index)
        node = self._selected_node_rails()
        if count is None or not node:
            return
        head = node[0]
        current_count = len(head.dim_params)
        if count == current_count:
            return
        dimensions = list(self.config.dimensions)
        if count and not dimensions:
            self._status_label.setText("Declare a global dimension before creating a vector.")
            self._render_node_dimension_controls(node)
            return
        selected = [
            str(selector.currentData())
            for selector in self.dimension_selectors
            if selector.currentData() in dimensions
        ]
        while len(selected) < count:
            selected.append(dimensions[min(len(selected), len(dimensions) - 1)])
        self._apply_node_dimensions(count, selected[:count])

    def _apply_node_dimension_selection(self, _: int) -> None:
        node = self._selected_node_rails()
        if not node:
            return
        dimensions = [
            selector.currentData()
            for selector in self.dimension_selectors
        ]
        if any(not isinstance(value, str) or not value for value in dimensions):
            self._status_label.setText("Select a declared dimension for each vector axis.")
            self._render_node_dimension_controls(node)
            return
        self._apply_node_dimensions(len(dimensions), dimensions)

    def _apply_node_dimensions(self, count: int, dimensions: list[str]) -> None:
        node = self._selected_node_rails()
        span = node_index_to_rail_span(self.config.rails, self._selected_node)
        if not node or span is None:
            return
        head = node[0]
        base = head.group_base or head.name
        if count:
            width_expr = width_expr_from_dims(dimensions)
            try:
                width = max(1, eval_width(width_expr, self.config.parameters))
            except ValueError as error:
                self._status_label.setText(f"Invalid vector dimensions: {error}")
                self._render_node_dimension_controls(node)
                return
        else:
            width_expr = "1"
            width = 1

        new_rails = resize_list(
            copy.deepcopy(node),
            width,
            lambda bit_index: PowerRail(
                name=f"{base}[{bit_index}]",
                seq_type=head.seq_type,
            ),
        )
        for bit_index, rail in enumerate(new_rails):
            rail.name = f"{base}[{bit_index}]" if count else base
            rail.seq_type = head.seq_type
        set_group_metadata(
            new_rails,
            base if count else None,
            width_expr,
            dimensions if count else None,
        )
        current_dims = list(head.dim_params or [])
        current_count = len(current_dims) if current_dims else (
            1 if head.group_base is not None else 0
        )
        if (
            count == current_count
            and (not count or dimensions == current_dims)
            and len(node) == len(new_rails)
            and all(
                old.name == new.name
                and old.group_base == new.group_base
                and old.width_expr == new.width_expr
                and old.dim_params == new.dim_params
                for old, new in zip(node, new_rails)
            )
        ):
            return

        self._session.push_undo(self.config)
        start, old_count = span
        self.config.rails[start : start + old_count] = new_rails
        self._mark_edited(f"Updated dimensions for {base}")
        self._refresh_nodes(self._selected_node)

    def _apply_dimension_edit(self, parameters, dimensions: list[str]) -> None:
        candidate = copy.deepcopy(self.config)
        candidate.parameters = list(parameters)
        candidate.dimensions = list(dimensions)
        try:
            updated = PowerSeqConfig.from_dict(candidate.to_dict())
        except (TypeError, ValueError) as error:
            self._status_label.setText(f"Cannot apply dimensions: {error}")
            self.dimension_editor.set_from_config(self.config.parameters, self.config.dimensions)
            return
        if updated.to_dict() == self.config.to_dict():
            return
        selected = self._selected_node
        self._session.push_undo(self.config)
        self._session.config = updated
        self._mark_edited("Updated project dimensions")
        self._refresh_nodes(selected)

    def add_node(self) -> None:
        name = next_rail_name([rail.name for rail in self.config.rails])
        self._session.push_undo(self.config)
        self.config.rails.append(PowerRail(name=name, seq_type="output"))
        self._session.mark_edited()
        index = len(group_rails_into_nodes(self.config.rails)) - 1
        self._refresh_nodes(index)
        self.name_edit.setFocus()
        self.name_edit.selectAll()
        self._status_label.setText(f"Added {name}")

    def delete_selected_node(self) -> None:
        selected = {
            int(item.data(Qt.ItemDataRole.UserRole))
            for item in self.node_list.selectedItems()
        }
        if not selected:
            return
        self._session.push_undo(self.config)
        deleted = delete_nodes(self.config.rails, selected)
        self._session.mark_edited()
        self._refresh_nodes(max(0, min(deleted, default=0) - 1))
        self._status_label.setText(f"Deleted {len(deleted)} node(s)")

    def _apply_node_name(self) -> None:
        node = self._selected_node_rails()
        if not node:
            return
        head = node[0]
        new_name = self.name_edit.text().strip()
        if not new_name:
            self._reject_name("Node name cannot be empty")
            return
        old_name = head.group_base or head.name
        new_names = (
            [f"{new_name}[{index}]" for index in range(len(node))]
            if head.group_base is not None
            else [new_name]
        )
        node_rail_ids = {id(rail) for rail in node}
        if any(
            rail.name in new_names and id(rail) not in node_rail_ids
            for rail in self.config.rails
        ):
            self._reject_name(f"Node name already exists: {new_name}")
            return
        if new_name == old_name:
            return
        self._session.push_undo(self.config)
        renamed = (
            self.config.rename_group(old_name, new_name)
            if head.group_base is not None
            else self.config.rename_rail(old_name, new_name)
        )
        if not renamed:
            self._reject_name(f"Could not rename node: {old_name}")
            return
        self._mark_edited(f"Renamed {old_name} to {new_name}")
        self._refresh_nodes(self._selected_node)

    def _reject_name(self, message: str) -> None:
        self._status_label.setText(message)
        self._select_node(self._selected_node)

    def _apply_node_type(self, index: int) -> None:
        node = self._selected_node_rails()
        if not node:
            return
        new_type = self.type_selector.itemData(index)
        if not new_type or new_type == node[0].seq_type:
            return
        self._session.push_undo(self.config)
        for rail in node:
            rail.seq_type = new_type
        self._mark_edited(f"Changed {node[0].group_base or node[0].name} to {new_type}")
        self._refresh_nodes(self._selected_node)

    def _selected_node_rails(self) -> list[PowerRail] | None:
        nodes = group_rails_into_nodes(self.config.rails)
        if not 0 <= self._selected_node < len(nodes):
            return None
        return nodes[self._selected_node]

    def _mark_edited(self, message: str) -> None:
        self._session.mark_edited()
        self._status_label.setText(message)
        self._update_title()
        self._update_validation()
        self._update_stats()
        self.preview.set_project(self.config, self.project_path)

    def _update_stats(self) -> None:
        rails = self.config.rails
        outputs = sum(rail.seq_type == "output" for rail in rails)
        inputs = sum(rail.seq_type == "input" for rail in rails)
        self._stats_label.setText(
            f"{len(rails)} rails · {outputs} outputs · {inputs} inputs"
        )

    def _apply_timing_globals(self, steps: int, hscale: int) -> None:
        scenario = self.config.timing_scenario or {}
        current_steps = int(scenario.get("steps", 50))
        current_hscale = int(scenario.get("hscale", scenario.get("cond_step_delay", 1)))
        if (steps, hscale) == (current_steps, current_hscale):
            return
        self._session.push_undo(self.config)
        timing_scenario = {"steps": steps}
        if hscale != 1:
            timing_scenario["hscale"] = hscale
        has_inputs = any(rail.seq_type == "input" for rail in self.config.rails)
        self.config.timing_scenario = (
            timing_scenario if has_inputs or (steps, hscale) != (50, 1) else None
        )
        self._mark_edited("Updated timing preview settings")

    def _apply_condition_edit(
        self,
        rail: PowerRail,
        kind: str,
        model: CondEditModel,
        mutation: Callable[[], object],
    ) -> None:
        if not any(candidate is rail for candidate in self.config.rails):
            return
        self._session.push_undo(self.config)
        mutation()
        model.apply_to_rail(rail, kind)
        self._mark_edited(f"Updated {kind.upper()} conditions for {rail.name}")

    def _apply_slice_edit(
        self,
        rail: PowerRail,
        mutation: Callable[[], object],
    ) -> None:
        if not any(candidate is rail for candidate in self.config.rails):
            return
        self._session.push_undo(self.config)
        mutation()
        self._mark_edited(f"Updated slice conditions for {rail.name}")

    def _apply_slice_assignment_edit(
        self,
        rail: PowerRail,
        mutation: Callable[[], object],
    ) -> None:
        if not any(candidate is rail for candidate in self.config.rails):
            return
        self._session.push_undo(self.config)
        mutation()
        self._mark_edited(f"Updated slice groups for {rail.group_base or rail.name}")
        # 群組增減會改變 Conditions 的外層分頁，重建該節點的條件編輯器。
        node = self._selected_node_rails()
        if node:
            self._show_condition_editors(node)

    def _apply_input_timing_edit(
        self,
        rail: PowerRail,
        mutation: Callable[[], object],
    ) -> None:
        if not any(candidate is rail for candidate in self.config.rails):
            return
        self._session.push_undo(self.config)
        mutation()
        self._mark_edited(f"Updated input timing for {rail.name}")

    def _apply_pulses(self, pulses: list[str]) -> None:
        normalized = [normalize_pulse_name(pulse) for pulse in pulses]
        if not normalized or normalized == (self.config.pulses or [DEFAULT_PULSE]):
            return
        self._session.push_undo(self.config)
        removed = set(self.config.pulses or [DEFAULT_PULSE]) - set(normalized)
        fallback = normalized[0] if normalized else DEFAULT_PULSE
        self.config.pulses = normalized
        for rail in self.config.rails:
            for attribute in ("pulse_hi", "pulse_lo", "pulse_force", "deb_pulse"):
                if getattr(rail, attribute, None) in removed:
                    setattr(rail, attribute, fallback)
        self._mark_edited("Updated timing signals")
        self._refresh_nodes(self._selected_node)

    def undo(self) -> None:
        if self._session.undo(self.config):
            self._refresh_nodes()
            self._status_label.setText("Undo")

    def redo(self) -> None:
        if self._session.redo(self.config):
            self._refresh_nodes()
            self._status_label.setText("Redo")

    def open_project(self, path: str) -> None:
        extension = os.path.splitext(path)[1].lower()
        if extension in {".xlsx", ".xlsm", ".xls"}:
            from excel import load_powerseq_from_excel

            config = load_powerseq_from_excel(path)
        else:
            with open(path, encoding="utf-8") as project_file:
                raw = json.load(project_file)
            if not isinstance(raw, dict):
                raise ValueError("A JSON project must contain an object at the top level.")
            config = PowerSeqConfig.from_dict(raw)
        self._session.load(os.path.abspath(path), config)
        self.preview.close_node_selection()
        self.preview.reset_node_selection()
        self._refresh_nodes(0)
        self._status_label.setText(f"Opened {os.path.basename(path)}")

    def save_project(self, path: str | None = None) -> bool:
        target = path or self._session.path
        if not target:
            return False
        if not self._session.begin_save():
            return False
        try:
            _write_config_file(self.config, target)
        except Exception:
            self._session.fail_save()
            raise
        self._session.finish_save(os.path.abspath(target), self.config)
        self.preview.set_project(self.config, self.project_path)
        self._update_title()
        self._status_label.setText(f"Saved {os.path.basename(target)}")
        return True

    def _open_dialog(self) -> None:
        if not self._confirm_discard_changes():
            return
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open Project",
            "",
            "Power Sequence projects (*.json *.xlsx *.xlsm *.xls);;"
            "JSON files (*.json);;Excel workbooks (*.xlsx *.xlsm *.xls)",
        )
        if not path:
            return
        try:
            self.open_project(path)
        except _FILE_ACTION_ERRORS as error:
            self._show_error("Open failed", str(error))

    def _save(self) -> None:
        try:
            if self.project_path and self.project_path.lower().endswith(".xls"):
                self._save_as_dialog()
                return
            if not self.save_project():
                self._save_as_dialog()
        except _FILE_ACTION_ERRORS as error:
            self._show_error("Save failed", str(error))

    def _save_as_dialog(self) -> None:
        path, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Save Project As",
            "",
            "JSON files (*.json);;Excel workbook (*.xlsx);;Macro-enabled workbook (*.xlsm)",
        )
        if not path:
            return
        extensions = {
            "JSON files (*.json)": ".json",
            "Excel workbook (*.xlsx)": ".xlsx",
            "Macro-enabled workbook (*.xlsm)": ".xlsm",
        }
        extension = os.path.splitext(path)[1].lower()
        if not extension:
            path += extensions.get(selected_filter, ".json")
        try:
            self.save_project(path)
        except _FILE_ACTION_ERRORS as error:
            self._show_error("Save failed", str(error))

    def _confirm_discard_changes(self) -> bool:
        if not self.is_dirty:
            return True
        box = QMessageBox(self)
        box.setWindowTitle("Unsaved Changes")
        box.setText("Save changes before continuing?")
        save_button = box.addButton(QMessageBox.StandardButton.Save)
        discard_button = box.addButton(QMessageBox.StandardButton.Discard)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        if box.clickedButton() is save_button:
            self._save()
            return not self.is_dirty
        return box.clickedButton() is discard_button

    def closeEvent(self, event) -> None:
        if self._confirm_discard_changes():
            self.preview.close_node_selection()
            event.accept()
        else:
            event.ignore()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        focused = QApplication.focusWidget()
        if (
            event.key() == Qt.Key.Key_Delete
            and self._navigator_panel.isEnabled()
            and not isinstance(focused, (QLineEdit, QPlainTextEdit, QAbstractSpinBox))
        ):
            self.delete_selected_node()
            event.accept()
            return
        super().keyPressEvent(event)

    def _update_title(self) -> None:
        project_name = os.path.basename(self._session.path) if self._session.path else "Untitled"
        suffix = " *" if self.is_dirty else ""
        self.setWindowTitle(f"{project_name} — Power Sequence Generator{suffix}")

    def _show_error(self, title: str, message: str) -> None:
        QMessageBox.critical(self, title, message)
        self._status_label.setText(message)

    def _apply_theme(self, theme: str) -> None:
        self._gui_settings.set_theme(theme)
        app = QApplication.instance()
        if app is None:
            return
        if theme == "System":
            app.setPalette(QApplication.style().standardPalette())
            self._recolor(theme)
            return
        palette = QPalette()
        if theme == "Dark":
            palette.setColor(QPalette.ColorRole.Window, QColor("#242424"))
            palette.setColor(QPalette.ColorRole.WindowText, QColor("#f0f0f0"))
            palette.setColor(QPalette.ColorRole.Base, QColor("#181818"))
            palette.setColor(QPalette.ColorRole.AlternateBase, QColor("#303030"))
            palette.setColor(QPalette.ColorRole.Text, QColor("#f0f0f0"))
            palette.setColor(QPalette.ColorRole.Button, QColor("#303030"))
            palette.setColor(QPalette.ColorRole.ButtonText, QColor("#f0f0f0"))
            palette.setColor(QPalette.ColorRole.Highlight, QColor("#2563eb"))
            palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
        else:
            palette.setColor(QPalette.ColorRole.Window, QColor("#f5f5f5"))
            palette.setColor(QPalette.ColorRole.WindowText, QColor("#202020"))
            palette.setColor(QPalette.ColorRole.Base, QColor("#ffffff"))
            palette.setColor(QPalette.ColorRole.AlternateBase, QColor("#eeeeee"))
            palette.setColor(QPalette.ColorRole.Text, QColor("#202020"))
            palette.setColor(QPalette.ColorRole.Button, QColor("#e8e8e8"))
            palette.setColor(QPalette.ColorRole.ButtonText, QColor("#202020"))
            palette.setColor(QPalette.ColorRole.Highlight, QColor("#2563eb"))
            palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
        app.setPalette(palette)
        self._recolor(theme)

    def _recolor(self, theme: str) -> None:
        apply_semantic_colors(self, theme)
        # 重設分頁樣式表時 Qt 會還原條件列原本的 palette，所以交替底色要在最後重算。
        for section in self.findChildren(ConditionSectionWidget):
            section.apply_row_stripes()


def run_qt_gui() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    from core.app_expiry import EXPIRY_LAST_VALID, is_expired

    if is_expired():
        QMessageBox.critical(
            None,
            "Trial Expired",
            f"Power Sequence Generator trial ended on {EXPIRY_LAST_VALID.strftime('%Y/%m/%d')}. "
            "The application cannot be used.",
        )
        return 1
    window = QtMainWindow()
    window.show()
    return app.exec()
