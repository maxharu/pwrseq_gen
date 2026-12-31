import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import json
import subprocess
import sys
import time

import pytest
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, Qt
from PySide6.QtGui import (
    QAction,
    QColor,
    QFont,
    QIcon,
    QMouseEvent,
    QPalette,
    QTextCursor,
    QWheelEvent,
)
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialogButtonBox,
    QGroupBox,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QToolButton,
    QWidget,
)

from core.config_edit import set_group_metadata
from core.config_models import (
    DEFAULT_PULSE,
    Parameter,
    PowerRail,
    PowerSeqConfig,
    SliceGroup,
    build_timing_scenario,
)
from core.constants import DEP_HIGH
from core.take_rules import (
    ABS_2D,
    ABS_ALLCOL_AND,
    ABS_ALLCOL_OR,
    ABS_ROW,
    ALL_ROW_AND,
    ALL_ROW_OR,
    ROWOFF_ALLCOL_OR,
    ROWOFF_COLOFF,
    ROWOFF_SPEC_COL,
    form_to_take,
)
from gui.qt.condition_editor import TAKE_GAP
from gui.qt.dimension_editor import DimensionEditor
from gui.qt.dual_range_slider import DualRangeSlider
from gui.qt.main_window import QtMainWindow
from gui.qt.preview_panel import _NodeSelectionDialog
from gui.settings import GuiSettings, RecentFiles
from tests.vector_fixtures import dim_config, dim_group, dim_vector
from timing import TIMING_EDGE_BOTH, TIMING_EDGE_HI_ONLY, TimingExportOptions


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def window(qapp, tmp_path):
    recent = RecentFiles(base_dir=str(tmp_path / "settings"))
    gui_settings = GuiSettings(base_dir=str(tmp_path / "settings"))
    widget = QtMainWindow(recent=recent, gui_settings=gui_settings)
    yield widget
    widget._session.set_saved_point(widget.config)
    widget.close()
    widget.deleteLater()


def _wait_for_preview(preview, check, timeout_ms=10000):
    for _ in range(timeout_ms // 50):
        QApplication.processEvents()
        if check():
            return
        time.sleep(0.05)
    QApplication.processEvents()
    assert check()


def test_shell_has_three_panes_and_theme_options(window):
    splitter = window.findChild(QSplitter, "workspaceSplitter")
    assert splitter is not None
    assert splitter.count() == 3
    assert splitter.isCollapsible(2)
    assert [window.theme_selector.itemText(i) for i in range(3)] == [
        "System",
        "Light",
        "Dark",
    ]

    window.theme_selector.setCurrentText("Dark")
    assert window.theme_selector.currentText() == "Dark"
    window.theme_selector.setCurrentText("System")


def test_semantic_colors_follow_node_type_and_theme(window):
    window._session.config = PowerSeqConfig(
        rails=[
            PowerRail("OUT", seq_type="output", depends_on_hi=["High"]),
            PowerRail("IN", seq_type="input"),
            PowerRail("WIRE", seq_type="internal", depends_on_hi=["IN"]),
        ]
    )
    window._refresh_nodes(0)
    window.theme_selector.setCurrentText("Light")

    assert window.node_list.item(0).foreground().color().name() == "#1e3a8a"
    assert window.node_list.item(1).foreground().color().name() == "#581c87"
    assert window.node_list.item(2).foreground().color().name() == "#7c2d12"
    tabs = window.node_tabs.findChild(QTabWidget, "conditionSegments")
    assert tabs is not None
    assert tabs.tabBar().tabTextColor(0).name() == "#1a7f37"
    assert tabs.tabBar().tabTextColor(1).name() == "#cf222e"
    assert tabs.tabBar().tabTextColor(2).name() == "#9a6700"

    window.theme_selector.setCurrentText("Dark")
    assert window.node_list.item(0).foreground().color().name() == "#dbeafe"
    assert tabs.tabBar().tabTextColor(0).name() == "#3fb950"


_CONDITION_TAB_COLORS = {
    "Light": {"Hi": "#1a7f37", "Lo": "#cf222e", "Force": "#9a6700"},
    "Dark": {"Hi": "#3fb950", "Lo": "#ff7b72", "Force": "#e3b341"},
}


def _assert_condition_tab_colors(tabs, theme):
    assert tabs is not None
    assert tabs.count() > 0
    for index in range(tabs.count()):
        label = tabs.tabText(index)
        assert tabs.tabBar().tabTextColor(index).name() == _CONDITION_TAB_COLORS[theme][label], (theme, label)


def _conditions_pages(window):
    """最上層 Conditions 分頁（Properties 之後的所有分頁）的頁面。"""
    tabs = window.node_tabs
    return [tabs.widget(i) for i in range(1, tabs.count())]


def _assert_all_condition_tab_colors(window, name, theme):
    pages = _conditions_pages(window)
    assert len(pages) >= 2  # 每個群組各一個 Conditions 分頁
    for page in pages:
        assert page.objectName() == name
        _assert_condition_tab_colors(page, theme)


def _select_group_tab(window, label):
    """切到該群組的 Conditions 分頁（標題如 "Conditions A (row 0)"、"Conditions else (row 1-2)"）。"""
    tabs = window.node_tabs
    index = next(i for i in range(1, tabs.count()) if tabs.tabText(i).split(" ")[1] == label)
    tabs.setCurrentIndex(index)
    _settle_layout()


@pytest.mark.parametrize("theme", ["Light", "Dark"])
def test_output_condition_tabs_keep_colors_on_group_switch(window, tmp_path, theme):
    rails = dim_group("OUT", "output", ["R", "C"], _SLICE_SIZES)
    _open_input_signal_timing(window, tmp_path, dim_config(rails, _SLICE_SIZES), f"tab-color-out-{theme}.json")
    window.theme_selector.setCurrentText(theme)
    window.node_list.setCurrentRow(0)
    window.node_tabs.setCurrentIndex(1)
    _settle_layout()
    try:
        _pick(window.slice_editor, "sliceAssignment-1", -1)  # 新增群組 A
        _assert_all_condition_tab_colors(window, "sliceConditionSegments", theme)
        _select_group_tab(window, "A")  # 切換群組分頁
        _assert_all_condition_tab_colors(window, "sliceConditionSegments", theme)
        _pick(window.slice_editor, "sliceAssignment-2", 1)  # 重新指派 row
        _assert_all_condition_tab_colors(window, "sliceConditionSegments", theme)
    finally:
        window.theme_selector.setCurrentText("System")


@pytest.mark.parametrize("theme", ["Light", "Dark"])
def test_input_condition_tabs_colored_and_keep_colors_on_group_switch(window, tmp_path, theme):
    rails = dim_group("VIN", "input", ["R", "C"], _SLICE_SIZES)
    _open_input_signal_timing(window, tmp_path, dim_config(rails, _SLICE_SIZES), f"tab-color-in-{theme}.json")
    window.theme_selector.setCurrentText(theme)
    window.node_list.setCurrentRow(0)
    window.node_tabs.setCurrentIndex(1)
    _settle_layout()
    wave = window.input_wave_editor
    try:
        _assert_condition_tab_colors(wave.wave_tabs, theme)
        _pick(window.slice_editor, "sliceAssignment-1", -1)  # 新增群組 A
        _assert_condition_tab_colors(wave.wave_tabs, theme)
        _select_group_tab(window, "A")  # 切換群組分頁
        _assert_condition_tab_colors(wave.wave_tabs, theme)
    finally:
        window.theme_selector.setCurrentText("System")


def test_condition_tab_colors_follow_theme_switch_for_output_and_input(window, tmp_path):
    rails = [*dim_group("OUT", "output", ["R"], _SLICE_SIZES), *dim_group("VIN", "input", ["R"], _SLICE_SIZES)]
    _open_input_signal_timing(window, tmp_path, dim_config(rails, _SLICE_SIZES), "tab-color-switch.json")
    window.theme_selector.setCurrentText("Light")
    window.node_tabs.setCurrentIndex(1)
    try:
        window.node_list.setCurrentRow(0)  # output：新增群組後切換主題
        _settle_layout()
        _pick(window.slice_editor, "sliceAssignment-1", -1)
        window.theme_selector.setCurrentText("Dark")
        _assert_all_condition_tab_colors(window, "sliceConditionSegments", "Dark")

        window.node_list.setCurrentRow(1)  # input：新增群組後切換主題
        _settle_layout()
        _pick(window.slice_editor, "sliceAssignment-1", -1)
        window.theme_selector.setCurrentText("Light")
        _assert_condition_tab_colors(window.input_wave_editor.wave_tabs, "Light")
        window.theme_selector.setCurrentText("Dark")
        _assert_condition_tab_colors(window.input_wave_editor.wave_tabs, "Dark")
    finally:
        window.theme_selector.setCurrentText("System")


def test_preview_generates_code_and_persists_timing_globals(window, tmp_path):
    rails = [
        PowerRail("IN", seq_type="input"),
        PowerRail("OUT", seq_type="output", depends_on_hi_groups=[["IN"]]),
    ]
    source_path = tmp_path / "preview.json"
    source_path.write_text(
        json.dumps(PowerSeqConfig(rails=rails).to_dict()),
        encoding="utf-8",
    )
    window.open_project(str(source_path))
    _wait_for_preview(
        window.preview,
        lambda: window.preview.status_label.text() not in ("waiting...", "rendering..."),
    )
    assert "module" in window.preview.code_view.toPlainText()

    window.preview.language_selector.setCurrentText("C")
    _wait_for_preview(
        window.preview,
        lambda: window.preview.status_label.text() not in ("waiting...", "rendering..."),
    )
    assert window.preview.code_view.toPlainText()

    window.preview.steps_spin.setValue(60)
    window.preview.steps_spin.editingFinished.emit()
    assert window.config.timing_scenario == {"steps": 60}
    window.undo()
    assert window.config.timing_scenario is None


def test_preview_renders_schemdraw_and_shows_timing_controls(window, tmp_path):
    config = PowerSeqConfig(
        rails=[
            PowerRail("IN", seq_type="input"),
            PowerRail("OUT", seq_type="output", depends_on_hi_groups=[["IN"]]),
        ]
    )
    source_path = tmp_path / "schemdraw-preview.json"
    source_path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
    window.open_project(str(source_path))

    window.preview.language_selector.setCurrentText("Schemdraw")
    assert not window.preview.timing_options.isHidden()
    _wait_for_preview(
        window.preview,
        lambda: not window.preview._source_image.isNull()
        or window.preview.status_label.text() == "error",
        timeout_ms=15000,
    )
    assert window.preview._source_image.isNull() is False


def test_opening_another_project_resets_schemdraw_node_selection(window, tmp_path):
    config = PowerSeqConfig(
        rails=[
            PowerRail("IN", seq_type="input"),
            PowerRail("OUT", seq_type="output", depends_on_hi_groups=[["IN"]]),
        ]
    )
    first_path = tmp_path / "first.json"
    first_path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
    second_path = tmp_path / "second.json"
    second_path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
    window.open_project(str(first_path))
    window.preview._selected_rails = frozenset({"IN"})  # 模擬在 Nodes... 只勾選 IN

    window.open_project(str(second_path))

    options = window.preview._timing_options(window.preview._config)
    assert options.include_rails == frozenset({"IN", "OUT"})


def test_opening_another_project_resets_schemdraw_arrow_kinds(window, tmp_path):
    config = PowerSeqConfig(
        rails=[
            PowerRail("IN", seq_type="input"),
            PowerRail("OUT", seq_type="output", depends_on_hi_groups=[["IN"]]),
        ]
    )
    first_path = tmp_path / "first-kinds.json"
    first_path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
    second_path = tmp_path / "second-kinds.json"
    second_path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
    window.open_project(str(first_path))
    window.preview._edge_kinds = TIMING_EDGE_HI_ONLY

    window.open_project(str(second_path))

    assert window.preview._edge_kinds == TIMING_EDGE_BOTH


def test_node_dialog_apply_reports_selection_and_stays_open(window):
    rails = [PowerRail("IN", seq_type="input"), PowerRail("OUT", seq_type="output")]
    applied: list[TimingExportOptions] = []
    dialog = _NodeSelectionDialog(
        rails,
        TimingExportOptions(include_rails=frozenset({"IN", "OUT"})),
        window,
        on_apply=applied.append,
    )
    dialog.show()
    dialog._checks[1].setChecked(False)  # 取消勾選 OUT
    dialog._edge_buttons["hi"].setChecked(True)
    dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Apply).click()

    assert len(applied) == 1
    assert applied[0].include_rails == frozenset({"IN"})
    assert applied[0].edge_kinds == TIMING_EDGE_HI_ONLY
    assert dialog.isVisible()
    dialog.close()


def test_node_dialog_cancel_discards_changes_since_last_apply(window):
    rails = [PowerRail("IN", seq_type="input"), PowerRail("OUT", seq_type="output")]
    applied: list[TimingExportOptions] = []
    dialog = _NodeSelectionDialog(
        rails,
        TimingExportOptions(include_rails=frozenset({"IN", "OUT"})),
        window,
        on_apply=applied.append,
    )
    dialog.show()
    dialog._checks[1].setChecked(False)  # 未按 Apply 就取消
    dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Cancel).click()

    assert applied == []
    assert not dialog.isVisible()


def _dialog_with_rails(window, rails, parameters, selected=None):
    names = {rail.name for rail in rails} if selected is None else set(selected)
    dialog = _NodeSelectionDialog(
        rails,
        TimingExportOptions(include_rails=frozenset(names)),
        window,
        on_apply=lambda _options: None,
        parameters=parameters,
    )
    dialog.show()
    return dialog


def _name_label(dialog, text):
    return next((label for label in dialog.findChildren(QLabel) if label.text() == text), None)


def _states(checks):
    return [check.checkState() == Qt.CheckState.Checked for check in checks]


def test_vector_line_has_a_name_checkbox_and_one_checkbox_per_row(window):
    rails = dim_vector("VOUT", "output", n=3) + [PowerRail("EN", seq_type="input")]
    dialog = _dialog_with_rails(window, rails, dim_config(rails, {"N": 3}).parameters)

    assert len(dialog._checks) == 2  # VOUT、EN 各一個名稱勾選框
    assert [check.text() for check in dialog._row_checks[0]] == ["row0", "row1", "row2"]
    assert dialog._row_checks[1] == []  # 純量沒有 row
    assert _name_label(dialog, "VOUT") is not None
    assert _name_label(dialog, "EN") is not None
    assert _name_label(dialog, "[input] EN") is None  # 純量不顯示類型前綴，與向量一致
    dialog.close()


def test_checking_one_row_reports_only_that_rows_elements(window):
    rails = dim_vector("VOUT", "output", n=4)
    dialog = _dialog_with_rails(window, rails, dim_config(rails, {"N": 4}).parameters, selected=[])

    dialog._row_checks[0][1].click()

    assert dialog.export_options().include_rails == frozenset({"VOUT[1]"})
    dialog.close()


def test_name_checkbox_selects_and_clears_every_row(window):
    rails = dim_vector("VOUT", "output", n=3)
    dialog = _dialog_with_rails(window, rails, dim_config(rails, {"N": 3}).parameters, selected=[])

    dialog._checks[0].click()
    assert _states(dialog._row_checks[0]) == [True, True, True]
    dialog._checks[0].click()
    assert _states(dialog._row_checks[0]) == [False, False, False]
    dialog.close()


def test_name_checkbox_is_partial_when_only_some_rows_are_checked(window):
    rails = dim_vector("VOUT", "output", n=3)
    dialog = _dialog_with_rails(
        window, rails, dim_config(rails, {"N": 3}).parameters, selected=["VOUT[0]"]
    )

    assert dialog._checks[0].checkState() == Qt.CheckState.PartiallyChecked
    dialog._checks[0].click()  # 部分勾選 → 全勾
    assert _states(dialog._row_checks[0]) == [True, True, True]
    assert dialog._checks[0].checkState() == Qt.CheckState.Checked
    dialog._row_checks[0][2].click()
    assert dialog._checks[0].checkState() == Qt.CheckState.PartiallyChecked
    dialog.close()


def test_clicking_a_vector_name_toggles_all_of_its_rows(window):
    rails = dim_vector("VOUT", "output", n=3)
    dialog = _dialog_with_rails(window, rails, dim_config(rails, {"N": 3}).parameters, selected=[])

    QTest.mouseClick(_name_label(dialog, "VOUT"), Qt.MouseButton.LeftButton)

    assert _states(dialog._row_checks[0]) == [True, True, True]
    dialog.close()


def test_two_dimensional_vector_has_one_checkbox_per_row_covering_its_columns(window):
    sizes = {"R": 2, "C": 3}
    rails = dim_group("VOUT", "output", ["R", "C"], sizes)
    dialog = _dialog_with_rails(window, rails, dim_config(rails, sizes).parameters, selected=[])

    assert [check.text() for check in dialog._row_checks[0]] == ["row0", "row1"]
    dialog._row_checks[0][1].click()

    assert dialog.export_options().include_rails == frozenset({"VOUT[3]", "VOUT[4]", "VOUT[5]"})
    dialog.close()


def test_row_checkboxes_align_in_the_same_column_across_vectors(window):
    rails = dim_group("A", "output", ["N"], {"N": 2}) + dim_group("B", "output", ["M"], {"M": 3})
    dialog = _dialog_with_rails(window, rails, dim_config(rails, {"N": 2, "M": 3}).parameters)
    QApplication.processEvents()

    a, b = dialog._row_checks
    assert a[0].x() == b[0].x()
    assert a[1].x() == b[1].x()
    assert a[0].x() < a[1].x() < b[2].x()
    dialog.close()


def test_many_rows_scroll_horizontally(window):
    rails = dim_vector("VOUT", "output", n=40)
    dialog = _dialog_with_rails(window, rails, dim_config(rails, {"N": 40}).parameters)
    dialog.resize(420, 400)
    QApplication.processEvents()

    assert dialog.scroll.horizontalScrollBar().maximum() > 0
    dialog.close()


def test_search_enables_only_rows_with_a_matching_element(window):
    rails = (
        dim_vector("A", "output", n=4) + dim_vector("B", "output", n=4)
        + [PowerRail("S", seq_type="input")]
    )
    dialog = _dialog_with_rails(window, rails, dim_config(rails, {"N": 4}).parameters)
    dialog.search.setText("A[2]")

    assert [check.isEnabled() for check in dialog._row_checks[0]] == [False, False, True, False]
    assert dialog._checks[0].isEnabled()
    assert not any(check.isEnabled() for check in dialog._row_checks[1])
    assert not dialog._checks[1].isEnabled()
    assert not dialog._checks[2].isEnabled()
    assert "background-color" in _name_label(dialog, "A").styleSheet()
    assert "background-color" not in _name_label(dialog, "B").styleSheet()
    dialog.close()


def test_search_matches_two_dimensional_elements_by_their_displayed_names(window):
    sizes = {"R": 2, "C": 2}
    rails = dim_group("BUS", "output", ["R", "C"], sizes)
    dialog = _dialog_with_rails(window, rails, dim_config(rails, sizes).parameters)
    dialog.search.setText("BUS[1]")

    assert [check.isEnabled() for check in dialog._row_checks[0]] == [False, True]
    dialog.close()


def test_all_and_none_only_touch_rows_matching_search(window):
    rails = dim_vector("A", "output", n=4) + dim_vector("B", "output", n=4)
    dialog = _dialog_with_rails(
        window, rails, dim_config(rails, {"N": 4}).parameters, selected=["A[0]"]
    )
    dialog.search.setText("B[1]")
    all_button = next(b for b in dialog.findChildren(QPushButton) if b.text() == "All")
    none_button = next(b for b in dialog.findChildren(QPushButton) if b.text() == "None")

    all_button.click()
    assert _states(dialog._row_checks[0]) == [True, False, False, False]
    assert _states(dialog._row_checks[1]) == [False, True, False, False]

    none_button.click()
    assert _states(dialog._row_checks[0]) == [True, False, False, False]
    assert _states(dialog._row_checks[1]) == [False, False, False, False]
    dialog.close()


def test_shift_click_on_a_name_behaves_like_a_plain_click(window):
    rails = (
        dim_vector("A", "output", n=2)
        + [PowerRail("S", seq_type="input")]
        + dim_vector("B", "output", n=2)
    )
    dialog = _dialog_with_rails(window, rails, dim_config(rails, {"N": 2}).parameters, selected=[])
    dialog._checks[0].click()

    QTest.mouseClick(
        _name_label(dialog, "B"), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier
    )

    assert _states(dialog._checks) == [True, False, True]  # 沒有範圍選取：S 不會被勾上
    dialog.close()


def _x_in(dialog, widget):
    return widget.mapTo(dialog, QPoint(0, 0)).x()


def test_header_has_an_all_box_and_one_box_per_row_column(window):
    rails = dim_group("A", "output", ["N"], {"N": 2}) + dim_group("B", "output", ["M"], {"M": 3})
    dialog = _dialog_with_rails(window, rails, dim_config(rails, {"N": 2, "M": 3}).parameters)

    assert [box.text() for box in dialog._row_header_checks] == ["row0", "row1", "row2"]
    assert _name_label(dialog, "All") is not None
    dialog.close()


def test_header_is_pinned_outside_the_scrolling_list(window):
    rails = dim_vector("VOUT", "output", n=2)
    dialog = _dialog_with_rails(window, rails, dim_config(rails, {"N": 2}).parameters)

    assert dialog.header_clip.isAncestorOf(dialog._all_check)
    assert not dialog.scroll.isAncestorOf(dialog._all_check)
    dialog.close()


def test_header_all_box_checks_and_clears_every_signal(window):
    rails = dim_vector("A", "output", n=2) + [PowerRail("S", seq_type="input")]
    dialog = _dialog_with_rails(window, rails, dim_config(rails, {"N": 2}).parameters, selected=[])

    dialog._all_check.click()
    assert _states(dialog._row_checks[0]) == [True, True]
    assert _states([dialog._checks[1]]) == [True]
    dialog._all_check.click()
    assert _states(dialog._row_checks[0]) == [False, False]
    assert _states([dialog._checks[1]]) == [False]
    dialog.close()


def test_header_row_box_controls_that_row_of_every_vector(window):
    rails = (
        dim_vector("A", "output", n=3) + dim_vector("B", "output", n=3)
        + [PowerRail("S", seq_type="input")]
    )
    dialog = _dialog_with_rails(window, rails, dim_config(rails, {"N": 3}).parameters, selected=[])

    dialog._row_header_checks[1].click()
    assert dialog.export_options().include_rails == frozenset({"A[1]", "B[1]"})
    dialog._row_header_checks[1].click()
    assert _states(dialog._row_checks[0]) == [False, False, False]
    assert _states(dialog._row_checks[1]) == [False, False, False]
    dialog.close()


def test_header_boxes_show_three_states(window):
    rails = dim_vector("A", "output", n=2) + dim_vector("B", "output", n=2)
    dialog = _dialog_with_rails(
        window, rails, dim_config(rails, {"N": 2}).parameters, selected=["A[0]"]
    )
    partial, checked, unchecked = (
        Qt.CheckState.PartiallyChecked, Qt.CheckState.Checked, Qt.CheckState.Unchecked,
    )

    assert dialog._all_check.checkState() == partial
    assert dialog._row_header_checks[0].checkState() == partial
    assert dialog._row_header_checks[1].checkState() == unchecked
    dialog._row_header_checks[0].click()  # 部分勾選 → 全勾
    assert dialog._row_header_checks[0].checkState() == checked
    assert dialog._all_check.checkState() == partial
    dialog._row_checks[0][0].click()  # 手動取消 A 的 row0 → 表頭 row0 回到部分勾選
    assert dialog._row_header_checks[0].checkState() == partial
    dialog.close()


def test_header_only_acts_on_rows_matching_search(window):
    rails = dim_vector("A", "output", n=4) + dim_vector("B", "output", n=4)
    dialog = _dialog_with_rails(window, rails, dim_config(rails, {"N": 4}).parameters, selected=[])
    dialog.search.setText("B[1]")

    assert [box.isEnabled() for box in dialog._row_header_checks] == [False, True, False, False]
    dialog._row_header_checks[1].click()

    assert _states(dialog._row_checks[0]) == [False, False, False, False]
    assert _states(dialog._row_checks[1]) == [False, True, False, False]
    # 狀態只依符合搜尋的項目計算：符合的 B row1 已勾 → 表頭 row1 為全勾
    assert dialog._row_header_checks[1].checkState() == Qt.CheckState.Checked
    assert dialog._all_check.checkState() == Qt.CheckState.Checked
    dialog.close()


def test_header_boxes_are_disabled_when_nothing_matches_search(window):
    rails = dim_vector("A", "output", n=2)
    dialog = _dialog_with_rails(window, rails, dim_config(rails, {"N": 2}).parameters)
    dialog.search.setText("zzz")

    assert not dialog._all_check.isEnabled()
    assert not any(box.isEnabled() for box in dialog._row_header_checks)
    dialog.close()


def test_clicking_the_header_all_text_toggles_every_signal(window):
    rails = dim_vector("A", "output", n=2)
    dialog = _dialog_with_rails(window, rails, dim_config(rails, {"N": 2}).parameters, selected=[])

    label = _name_label(dialog, "All")
    assert label is not None
    QTest.mouseClick(label, Qt.MouseButton.LeftButton)

    assert _states(dialog._row_checks[0]) == [True, True]
    dialog.close()


def test_header_columns_align_with_the_list(window):
    rails = (
        dim_group("A", "output", ["N"], {"N": 2})
        + dim_group("LONGER_SIGNAL_NAME", "output", ["M"], {"M": 3})
        + [PowerRail("S", seq_type="input")]
    )
    dialog = _dialog_with_rails(window, rails, dim_config(rails, {"N": 2, "M": 3}).parameters)
    QApplication.processEvents()

    assert _x_in(dialog, dialog._all_check) == _x_in(dialog, dialog._checks[0])
    assert _x_in(dialog, _name_label(dialog, "All")) == _x_in(dialog, dialog._labels[0])
    for number, header in enumerate(dialog._row_header_checks):
        owner = next(boxes[number] for boxes in dialog._row_checks if len(boxes) > number)
        assert _x_in(dialog, header) == _x_in(dialog, owner)
    dialog.close()


def test_header_scrolls_horizontally_with_the_list(window):
    rails = dim_vector("VOUT", "output", n=40)
    dialog = _dialog_with_rails(window, rails, dim_config(rails, {"N": 40}).parameters)
    dialog.resize(420, 400)
    QApplication.processEvents()
    bar = dialog.scroll.horizontalScrollBar()
    bar.setValue(bar.maximum() // 2)
    QApplication.processEvents()

    assert bar.value() > 0
    for number in (0, 20, 39):
        assert _x_in(dialog, dialog._row_header_checks[number]) == _x_in(
            dialog, dialog._row_checks[0][number]
        )
    dialog.close()


def test_count_label_counts_elements(window):
    rails = dim_vector("VOUT", "output", n=4) + [PowerRail("EN", seq_type="input")]
    dialog = _dialog_with_rails(
        window, rails, dim_config(rails, {"N": 4}).parameters, selected=["VOUT[0]", "VOUT[1]"]
    )

    assert dialog.count_label.text() == "2 / 5 nodes selected"
    dialog._row_checks[0][2].click()
    assert dialog.count_label.text() == "3 / 5 nodes selected"
    dialog.close()


def test_clicking_a_scalar_name_toggles_its_checkbox(window):
    rails = [PowerRail("EN", seq_type="input")]
    dialog = _dialog_with_rails(window, rails, dim_config(rails).parameters, selected=[])

    label = _name_label(dialog, "EN")
    assert label is not None
    QTest.mouseClick(label, Qt.MouseButton.LeftButton)

    assert dialog._checks[0].isChecked()
    dialog.close()


def test_name_label_fits_its_full_text(window):
    rails = dim_vector("VERY_LONG_SIGNAL_NAME_FOR_FIT", "output", n=2)
    dialog = _dialog_with_rails(window, rails, dim_config(rails, {"N": 2}).parameters)
    QApplication.processEvents()

    label = _name_label(dialog, "VERY_LONG_SIGNAL_NAME_FOR_FIT")
    assert label is not None
    assert label.width() >= label.sizeHint().width()
    dialog.close()


def _two_node_project(tmp_path, name):
    config = PowerSeqConfig(
        rails=[
            PowerRail("IN", seq_type="input"),
            PowerRail("OUT", seq_type="output", depends_on_hi_groups=[["IN"]]),
        ]
    )
    path = tmp_path / name
    path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
    return str(path)


def _edit_menu_actions(window):
    edit_menu = next(action.menu() for action in window.menuBar().actions() if action.text() == "&Edit")
    return edit_menu.actions()


def test_node_dialog_is_non_modal_so_preview_stays_operable(window, tmp_path):
    window.open_project(_two_node_project(tmp_path, "non-modal.json"))
    window.preview._select_nodes()
    dialog = window.preview._node_dialog

    assert dialog.isVisible()
    assert dialog.windowModality() == Qt.WindowModality.NonModal
    dialog.close()


def test_opening_node_dialog_again_raises_the_open_one(window, tmp_path):
    window.open_project(_two_node_project(tmp_path, "singleton.json"))
    window.preview._select_nodes()
    first = window.preview._node_dialog
    window.preview._select_nodes()

    assert window.preview._node_dialog is first
    assert len(window.preview.findChildren(_NodeSelectionDialog)) == 1
    first.close()


def test_node_dialog_locks_node_editing_until_it_closes(window, tmp_path):
    window.open_project(_two_node_project(tmp_path, "locks.json"))
    window.preview._select_nodes()
    dialog = window.preview._node_dialog

    assert not window.node_list.isEnabled()
    assert not window.node_tabs.isEnabled()
    assert not window.preview.steps_spin.isEnabled()
    assert not window.preview.hscale_spin.isEnabled()
    assert window.preview.isEnabled()
    assert _edit_menu_actions(window)
    assert all(not action.isEnabled() for action in _edit_menu_actions(window))
    assert "paused" in window._status_label.text()

    dialog.close()

    assert window.node_list.isEnabled()
    assert window.node_tabs.isEnabled()
    assert window.preview.steps_spin.isEnabled()
    assert window.preview.hscale_spin.isEnabled()
    assert all(action.isEnabled() for action in _edit_menu_actions(window))
    assert "paused" not in window._status_label.text()


def test_delete_key_does_not_delete_nodes_while_node_dialog_open(window, tmp_path):
    window.open_project(_two_node_project(tmp_path, "delete-key.json"))
    window.preview._select_nodes()
    dialog = window.preview._node_dialog
    rail_count = len(window.config.rails)

    QTest.keyClick(window, Qt.Key.Key_Delete)

    assert len(window.config.rails) == rail_count
    dialog.close()


def test_opening_another_project_closes_node_dialog(window, tmp_path):
    window.open_project(_two_node_project(tmp_path, "first-dialog.json"))
    window.preview._select_nodes()
    dialog = window.preview._node_dialog

    window.open_project(_two_node_project(tmp_path, "second-dialog.json"))

    assert not dialog.isVisible()
    assert window.preview._node_dialog is None


def test_closing_main_window_closes_node_dialog(window, tmp_path):
    window.open_project(_two_node_project(tmp_path, "close-dialog.json"))
    window.preview._select_nodes()
    dialog = window.preview._node_dialog

    window.close()

    assert not dialog.isVisible()


def _send_wheel(widget, modifiers, dy, pos=QPoint(10, 10)):
    event = QWheelEvent(
        QPointF(pos),
        widget.mapToGlobal(pos),
        QPoint(0, 0),
        QPoint(0, dy),
        Qt.MouseButton.NoButton,
        modifiers,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    QApplication.sendEvent(widget, event)


def test_schemdraw_ctrl_wheel_zooms_and_plain_wheel_only_scrolls(window, tmp_path):
    config = PowerSeqConfig(
        rails=[
            PowerRail("IN", seq_type="input"),
            PowerRail("OUT", seq_type="output", depends_on_hi_groups=[["IN"]]),
        ]
    )
    source_path = tmp_path / "schemdraw-wheel.json"
    source_path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
    window.open_project(str(source_path))
    window.preview.language_selector.setCurrentText("Schemdraw")
    _wait_for_preview(
        window.preview,
        lambda: not window.preview._source_image.isNull()
        or window.preview.status_label.text() == "error",
        timeout_ms=15000,
    )
    viewport = window.preview.image_scroll.viewport()
    window.preview._zoom = 1.0
    window.preview._refresh_image()

    _send_wheel(viewport, Qt.KeyboardModifier.ControlModifier, 120)
    assert window.preview._zoom == pytest.approx(1.2)

    _send_wheel(viewport, Qt.KeyboardModifier.ControlModifier, -120)
    assert window.preview._zoom == pytest.approx(1.0)

    _send_wheel(viewport, Qt.KeyboardModifier.NoModifier, -120)
    _send_wheel(viewport, Qt.KeyboardModifier.ShiftModifier, -120)
    _send_wheel(viewport, Qt.KeyboardModifier.AltModifier, -120)
    assert window.preview._zoom == pytest.approx(1.0)


def _shrink_window_for_vertical_scroll(window):
    # Schemdraw 圖片較寬較矮，預設視窗高度下垂直方向不會出現捲軸；視窗最小高度為 560（可視區約 403），
    # 圖高需超過可視區，因此測試改在 3.6 倍以上驗證垂直錨點。
    window.resize(1100, 560)
    QApplication.processEvents()


def _set_zoom(preview, zoom):
    preview._zoom = zoom
    preview._refresh_image()
    QApplication.processEvents()


def _assert_both_axes_scrollable(preview):
    hbar = preview.image_scroll.horizontalScrollBar()
    vbar = preview.image_scroll.verticalScrollBar()
    assert hbar.maximum() > 0 and vbar.maximum() > 0, "水平與垂直都需可捲動才能驗證錨點"


def _image_offset(preview, pos):
    """viewport 座標 pos 對應的圖片座標（以目前縮放比例換算）。"""
    origin = preview.image_label.mapTo(preview.image_scroll.viewport(), QPoint(0, 0))
    zoom = preview._effective_zoom()
    return ((pos.x() - origin.x()) / zoom, (pos.y() - origin.y()) / zoom)


def _assert_anchored(preview, pos, image_xy, tol=2.0):
    """同一個圖片座標在縮放後仍落在 viewport 的 pos（容許 tol 像素誤差）。"""
    origin = preview.image_label.mapTo(preview.image_scroll.viewport(), QPoint(0, 0))
    zoom = preview._effective_zoom()
    x = origin.x() + image_xy[0] * zoom
    y = origin.y() + image_xy[1] * zoom
    assert abs(x - pos.x()) <= tol and abs(y - pos.y()) <= tol, (x, y, pos)


def test_ctrl_wheel_keeps_image_point_under_cursor(window, tmp_path):
    preview = _open_schemdraw_preview(window, tmp_path, "anchor-wheel.json")
    _shrink_window_for_vertical_scroll(window)
    viewport = preview.image_scroll.viewport()
    _set_zoom(preview, 3.6)
    _assert_both_axes_scrollable(preview)

    pos = QPoint(150, 120)
    before = _image_offset(preview, pos)
    _send_wheel(viewport, Qt.KeyboardModifier.ControlModifier, 120, pos)
    assert preview._zoom == pytest.approx(4.32)
    _assert_anchored(preview, pos, before)

    pos = QPoint(120, 100)  # 離左上邊界夠遠，縮小時錨點不會被捲動範圍夾住
    before = _image_offset(preview, pos)
    _send_wheel(viewport, Qt.KeyboardModifier.ControlModifier, -120, pos)
    assert preview._zoom == pytest.approx(3.6)
    _assert_anchored(preview, pos, before)


def test_ctrl_wheel_at_zoom_limit_stops_and_keeps_anchor(window, tmp_path):
    preview = _open_schemdraw_preview(window, tmp_path, "anchor-limit.json")
    _shrink_window_for_vertical_scroll(window)
    viewport = preview.image_scroll.viewport()
    _set_zoom(preview, 5.0)
    _assert_both_axes_scrollable(preview)

    pos = QPoint(300, 200)
    before = _image_offset(preview, pos)
    _send_wheel(viewport, Qt.KeyboardModifier.ControlModifier, 120, pos)
    assert preview._zoom == pytest.approx(5.0)
    _assert_anchored(preview, pos, before)


def test_toolbar_zoom_keeps_viewport_center(window, tmp_path):
    preview = _open_schemdraw_preview(window, tmp_path, "anchor-toolbar.json")
    _shrink_window_for_vertical_scroll(window)
    viewport = preview.image_scroll.viewport()
    _set_zoom(preview, 3.6)
    _assert_both_axes_scrollable(preview)

    center = QPoint(viewport.width() // 2, viewport.height() // 2)
    before = _image_offset(preview, center)
    preview.findChild(QPushButton, "previewZoomIn").click()
    assert preview._zoom == pytest.approx(4.32)
    _assert_anchored(preview, center, before)


def test_zoom_out_past_fit_size_stays_numeric_and_does_not_scroll(window, tmp_path):
    preview = _open_schemdraw_preview(window, tmp_path, "anchor-out.json")
    viewport = preview.image_scroll.viewport()
    _set_zoom(preview, 1.0)

    for _ in range(20):
        _send_wheel(viewport, Qt.KeyboardModifier.ControlModifier, -120, QPoint(100, 100))
    assert preview._zoom == pytest.approx(0.1)
    assert preview.zoom_label.text() == "10%"
    hbar = preview.image_scroll.horizontalScrollBar()
    vbar = preview.image_scroll.verticalScrollBar()
    assert hbar.maximum() == 0 and vbar.maximum() == 0


def _send_mouse(widget, event_type, pos, button, buttons):
    event = QMouseEvent(
        event_type,
        QPointF(pos),
        QPointF(widget.mapToGlobal(pos)),
        button,
        buttons,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(widget, event)


def _open_schemdraw_preview(window, tmp_path, name):
    config = PowerSeqConfig(
        rails=[
            PowerRail("IN", seq_type="input"),
            PowerRail("OUT", seq_type="output", depends_on_hi_groups=[["IN"]]),
        ]
    )
    source_path = tmp_path / name
    source_path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
    window.open_project(str(source_path))
    window.resize(1100, 820)
    window.show()
    window.preview.language_selector.setCurrentText("Schemdraw")
    _wait_for_preview(
        window.preview,
        lambda: not window.preview._source_image.isNull()
        or window.preview.status_label.text() == "error",
        timeout_ms=15000,
    )
    QApplication.processEvents()
    return window.preview


def test_schemdraw_left_drag_pans_when_zoomed_in(window, tmp_path):
    _open_schemdraw_preview(window, tmp_path, "schemdraw-pan.json")
    preview = window.preview
    preview._zoom = 10.0
    preview._refresh_image()
    QApplication.processEvents()
    hbar = preview.image_scroll.horizontalScrollBar()
    vbar = preview.image_scroll.verticalScrollBar()
    assert hbar.maximum() >= 30 and vbar.maximum() >= 30
    hbar.setValue(0)
    vbar.setValue(0)

    # 拖曳時內容跟著滑鼠走：往左上拖 → 捲軸往右下前進（反向位移）。
    _send_mouse(preview.image_label, QEvent.Type.MouseButtonPress, QPoint(100, 100), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton)
    _send_mouse(preview.image_label, QEvent.Type.MouseMove, QPoint(80, 70), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton)
    assert hbar.value() == 20
    assert vbar.value() == 30
    _send_mouse(preview.image_label, QEvent.Type.MouseButtonRelease, QPoint(80, 70), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton)

    # 放開後移動不再平移。
    _send_mouse(preview.image_label, QEvent.Type.MouseMove, QPoint(10, 10), Qt.MouseButton.NoButton, Qt.MouseButton.NoButton)
    assert hbar.value() == 20
    assert vbar.value() == 30


def test_schemdraw_drag_is_ignored_for_middle_button_and_when_fitting(window, tmp_path):
    _open_schemdraw_preview(window, tmp_path, "schemdraw-pan-fit.json")
    preview = window.preview
    hbar = preview.image_scroll.horizontalScrollBar()
    vbar = preview.image_scroll.verticalScrollBar()

    # Fit 模式圖完整顯示，拖曳沒有作用。
    assert preview._zoom is None
    _send_mouse(preview.image_label, QEvent.Type.MouseButtonPress, QPoint(100, 100), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton)
    _send_mouse(preview.image_label, QEvent.Type.MouseMove, QPoint(60, 60), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton)
    _send_mouse(preview.image_label, QEvent.Type.MouseButtonRelease, QPoint(60, 60), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton)
    assert hbar.value() == 0 and vbar.value() == 0

    # 放大後改用中鍵拖曳：不平移（Q3 只用左鍵）。
    preview._zoom = 10.0
    preview._refresh_image()
    QApplication.processEvents()
    _send_mouse(preview.image_label, QEvent.Type.MouseButtonPress, QPoint(100, 100), Qt.MouseButton.MiddleButton, Qt.MouseButton.MiddleButton)
    _send_mouse(preview.image_label, QEvent.Type.MouseMove, QPoint(60, 60), Qt.MouseButton.NoButton, Qt.MouseButton.MiddleButton)
    _send_mouse(preview.image_label, QEvent.Type.MouseButtonRelease, QPoint(60, 60), Qt.MouseButton.MiddleButton, Qt.MouseButton.NoButton)
    assert hbar.value() == 0 and vbar.value() == 0


def test_schemdraw_hand_cursor_only_when_image_overflows(window, tmp_path):
    _open_schemdraw_preview(window, tmp_path, "schemdraw-pan-cursor.json")
    preview = window.preview
    viewport = preview.image_scroll.viewport()
    assert viewport.cursor().shape() != Qt.CursorShape.OpenHandCursor

    preview._zoom = 10.0
    preview._refresh_image()
    QApplication.processEvents()
    assert viewport.cursor().shape() == Qt.CursorShape.OpenHandCursor

    preview._zoom_fit()
    QApplication.processEvents()
    assert viewport.cursor().shape() != Qt.CursorShape.OpenHandCursor


def test_schemdraw_rerender_keeps_scroll_position_when_still_overflowing(window, tmp_path):
    _open_schemdraw_preview(window, tmp_path, "schemdraw-pan-keep.json")
    preview = window.preview
    preview._zoom = 10.0
    preview._refresh_image()
    QApplication.processEvents()
    hbar = preview.image_scroll.horizontalScrollBar()
    vbar = preview.image_scroll.verticalScrollBar()
    hbar.setValue(30)
    vbar.setValue(30)

    # Q5 (a)：重新渲染不主動重設捲動位置。
    preview._refresh_image()
    QApplication.processEvents()
    assert hbar.value() == 30
    assert vbar.value() == 30


def test_qt_package_import_does_not_load_tk():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = os.environ.copy()
    env["PYTHONPATH"] = os.path.join(root, "src")
    env["QT_QPA_PLATFORM"] = "offscreen"
    subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys, tempfile\n"
                "from PySide6.QtWidgets import QApplication\n"
                "from gui import QtMainWindow, run_gui\n"
                "from gui.qt import run_qt_gui\n"
                "from gui.settings import GuiSettings, RecentFiles\n"
                "assert run_gui is run_qt_gui\n"
                "app = QApplication([])\n"
                "settings_dir = tempfile.mkdtemp()\n"
                "window = QtMainWindow(\n"
                "    recent=RecentFiles(base_dir=settings_dir),\n"
                "    gui_settings=GuiSettings(base_dir=settings_dir),\n"
                ")\n"
                "assert 'tkinter' not in sys.modules\n"
                "assert 'customtkinter' not in sys.modules\n"
                "window.close()\n"
            ),
        ],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )


def test_qt_launch_blocks_expired_trial(qapp, monkeypatch):
    import core.app_expiry

    messages = []
    monkeypatch.setattr(core.app_expiry, "is_expired", lambda: True)
    monkeypatch.setattr(
        "gui.qt.main_window.QMessageBox.critical",
        lambda _parent, title, message: messages.append((title, message)),
    )

    from gui import run_gui

    assert run_gui() == 1
    assert messages and messages[0][0] == "Trial Expired"


def test_node_list_shows_vector_shape_like_tk_version(window, tmp_path):
    # Node 清單顯示維度形狀：2 維→`[row×col]`、1 維→`[×N]`（與 Tk 版 vector_shape_label 一致，Q1 a、Q2 a）。
    # 2 維：ROWS=2、COLS=4 共 8 bits → "2×4"；不再顯示 "8 bits"。
    vin = dim_group("VIN", "input", ["ROWS", "COLS"], {"ROWS": 2, "COLS": 4})
    config = PowerSeqConfig(
        rails=vin,
        parameters=[Parameter("ROWS", 2), Parameter("COLS", 4)],
        dimensions=["ROWS", "COLS"],
    )
    source_path = tmp_path / "shape-2d.json"
    source_path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
    window.open_project(str(source_path))
    assert window.node_list.item(0).text() == "VIN  [2\u00d74]"

    # 1 維：NUM=3 共 3 bits → "×3"。
    vout = dim_vector("VOUT", "output", 3, dim="NUM")
    config = PowerSeqConfig(
        rails=vout,
        parameters=[Parameter("NUM", 3)],
        dimensions=["NUM"],
    )
    source_path = tmp_path / "shape-1d.json"
    source_path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
    window.open_project(str(source_path))
    assert window.node_list.item(0).text() == "VOUT  [\u00d73]"


def test_node_search_and_reorder(window, tmp_path):
    config = PowerSeqConfig(
        rails=[
            PowerRail("A", seq_type="input"),
            PowerRail("B", seq_type="output"),
            PowerRail("C", seq_type="output"),
        ]
    )
    source_path = tmp_path / "nodes.json"
    source_path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
    window.open_project(str(source_path))

    window.node_search.setText("B")
    assert window.node_list.item(0).isHidden()
    assert not window.node_list.item(1).isHidden()
    window.node_search.clear()

    window._reorder_nodes([2, 0, 1])
    assert [rail.name for rail in window.config.rails] == ["C", "A", "B"]


def test_delete_button_becomes_delete_selected_for_multiple_nodes(window, tmp_path):
    config = PowerSeqConfig(
        rails=[
            PowerRail("A", seq_type="input"),
            PowerRail("B", seq_type="output"),
            PowerRail("C", seq_type="output"),
        ]
    )
    source_path = tmp_path / "delete-selected.json"
    source_path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
    window.open_project(str(source_path))

    for name in ("batchDelete", "batchNodeType", "batchApply"):
        assert window.findChild(QWidget, name) is None
    assert window.delete_node_button.text() == "Delete"

    window.node_list.item(0).setSelected(True)
    window.node_list.item(1).setSelected(True)
    assert window.delete_node_button.text() == "Delete selected"

    window.delete_node_button.click()
    assert [rail.name for rail in window.config.rails] == ["C"]
    assert window.delete_node_button.text() == "Delete"


def test_export_action_uses_validated_pipeline(window, tmp_path, monkeypatch):
    config = PowerSeqConfig(
        rails=[
            PowerRail("IN", seq_type="input"),
            PowerRail("OUT", seq_type="output", depends_on_hi_groups=[["IN"]]),
        ]
    )
    source_path = tmp_path / "export-source.json"
    source_path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
    window.open_project(str(source_path))
    target_path = tmp_path / "generated.v"
    monkeypatch.setattr(
        "gui.qt.main_window.QFileDialog.getSaveFileName",
        lambda *_args, **_kwargs: (str(target_path), "Verilog (*.v)"),
    )

    window._export("verilog")

    assert target_path.is_file()
    assert "module" in target_path.read_text(encoding="utf-8")


def test_excel_export_open_round_trip_and_recent_projects(window, tmp_path, monkeypatch):
    window._session.config = PowerSeqConfig(
        rails=[
            PowerRail("IN", seq_type="input"),
            PowerRail("OUT", depends_on_hi_groups=[["IN"]]),
        ]
    )
    window._refresh_nodes()
    workbook_path = tmp_path / "roundtrip.xlsx"
    errors = []
    monkeypatch.setattr(
        "gui.qt.main_window.QFileDialog.getSaveFileName",
        lambda *_args, **_kwargs: (str(workbook_path), "Excel workbook (*.xlsx)"),
    )
    monkeypatch.setattr(
        "gui.qt.main_window.QMessageBox.critical",
        lambda _parent, title, message: errors.append((title, message)),
    )

    window._export_excel()
    assert not errors, errors
    assert workbook_path.is_file()
    window.open_project(str(workbook_path))

    assert [rail.name for rail in window.config.rails] == ["IN", "OUT"]
    window._populate_recent_menu()
    assert window.recent_menu.actions()[0].text() == str(workbook_path)


def test_invalid_workbook_open_shows_an_error(window, tmp_path, monkeypatch):
    invalid_path = tmp_path / "invalid.xlsx"
    invalid_path.write_text("not an Excel workbook", encoding="utf-8")
    errors = []
    monkeypatch.setattr(
        "gui.qt.main_window.QFileDialog.getOpenFileName",
        lambda *_args, **_kwargs: (str(invalid_path), ""),
    )
    monkeypatch.setattr(
        "gui.qt.main_window.QMessageBox.critical",
        lambda _parent, title, message: errors.append((title, message)),
    )

    window._open_dialog()

    assert errors and errors[0][0] == "Open failed"
    assert errors[0][1]


def test_pulse_editor_updates_project_and_remaps_deleted_signal(window):
    config = PowerSeqConfig(
        rails=[
            PowerRail(
                "IN",
                seq_type="output",
                pulse_hi=DEFAULT_PULSE,
                pulse_lo="clk",
            ),
        ],
        pulses=[DEFAULT_PULSE, "clk"],
    )
    window._session.config = config
    window._refresh_nodes()
    window.pulse_editor.name_edit.setText("sync")
    window.pulse_editor._add()
    assert window.config.pulses == [DEFAULT_PULSE, "clk", "sync"]

    window.pulse_editor.signal_list.setCurrentRow(1)
    window.pulse_editor._delete()
    assert window.config.pulses == [DEFAULT_PULSE, "sync"]
    assert window.config.rails[0].pulse_lo == DEFAULT_PULSE
    window.undo()
    assert window.config.pulses == [DEFAULT_PULSE, "clk", "sync"]
    assert window.config.rails[0].pulse_lo == "clk"


def test_timing_signal_list_grows_with_count_and_caps_at_three_rows(window):
    editor = window.pulse_editor
    heights = {}
    for count in (1, 2, 3, 5):
        editor.set_pulses([f"S{index}" for index in range(count)])
        _settle_layout()
        heights[count] = editor.signal_list.height()
    row = editor.signal_list.sizeHintForRow(0)
    frame = editor.signal_list.frameWidth() * 2
    assert heights[1] == row + frame
    assert heights[2] == 2 * row + frame
    assert heights[3] == 3 * row + frame
    assert heights[5] == 3 * row + frame
    window._refresh_nodes()


def test_empty_error_labels_are_hidden_until_an_error_appears(window):
    pulse_editor = window.pulse_editor
    dimension_editor = window.dimension_editor
    window._refresh_nodes()
    assert pulse_editor.error_label.isHidden()
    assert dimension_editor.error_label.isHidden()

    pulse_editor.name_edit.setText("High")
    pulse_editor._add()
    assert not pulse_editor.error_label.isHidden()
    pulse_editor.set_pulses(window.config.pulses)
    assert pulse_editor.error_label.isHidden()

    dimension_editor.set_from_config(
        [Parameter("A", 2), Parameter("B", 2)], ["A", "B"]
    )
    dimension_editor._name_edits[1].setText("A")
    dimension_editor._commit_rows()
    assert not dimension_editor.error_label.isHidden()
    window._refresh_nodes()
    assert dimension_editor.error_label.isHidden()


def test_validation_dock_links_errors_to_nodes(window):
    window._session.config = PowerSeqConfig(
        rails=[
            PowerRail(
                "BAD",
                seq_type="output",
                depends_on_hi_groups=[["MISSING"]],
            )
        ]
    )
    window._refresh_nodes()

    assert window.validation_list.count() > 0
    assert not window.validation_button.isHidden()
    first_error = window.validation_list.item(0)
    assert first_error.data(Qt.ItemDataRole.UserRole) == 0
    window.validation_dock.show()
    window._jump_to_validation_error(first_error)
    assert window.node_list.currentRow() == 0
    assert window.node_tabs.currentIndex() == 1


def test_node_crud_and_undo_redo(window):
    window.add_node()
    assert [rail.name for rail in window.config.rails] == ["SIG_1"]
    assert window.is_dirty

    window.name_edit.setText("READY")
    window._apply_node_name()
    assert window.config.rails[0].name == "READY"

    window.type_selector.setCurrentIndex(window.type_selector.findData("input"))
    assert window.config.rails[0].seq_type == "input"

    window.undo()
    assert window.config.rails[0].seq_type == "output"
    window.redo()
    assert window.config.rails[0].seq_type == "input"

    window.delete_selected_node()
    assert window.config.rails == []
    window.undo()
    assert [(rail.name, rail.seq_type) for rail in window.config.rails] == [
        ("READY", "input")
    ]


def test_json_open_save_preserves_vector_config_and_sets_saved_point(window, tmp_path):
    vector_rails = dim_vector("BUS", "output", 2, dim="ROWS")
    rails = [
        PowerRail("ENABLE", seq_type="input"),
        *vector_rails,
    ]
    source_config = PowerSeqConfig(
        rails=rails,
        parameters=[Parameter("ROWS", 2)],
        dimensions=["ROWS"],
    )
    expected = source_config.to_dict()
    source_path = tmp_path / "source.json"
    source_path.write_text(json.dumps(expected), encoding="utf-8")

    window.open_project(str(source_path))
    assert window.config.to_dict() == expected
    assert not window.is_dirty
    assert window.node_list.count() == 2
    window.node_list.setCurrentRow(1)
    assert window.editor_group.isEnabled()
    assert window.slice_editor.findChild(QComboBox, "sliceAxisSelector") is not None

    window.add_node()
    destination = tmp_path / "saved.json"
    assert window.save_project(str(destination))
    assert json.loads(destination.read_text(encoding="utf-8")) == window.config.to_dict()
    assert not window.is_dirty
    assert window.project_path == str(destination)


def test_duplicate_rename_is_rejected_without_changing_config(window):
    window.config.rails.extend(
        [PowerRail("FIRST"), PowerRail("SECOND")]
    )
    window._refresh_nodes(1)
    window.name_edit.setText("FIRST")
    window._apply_node_name()

    assert [rail.name for rail in window.config.rails] == ["FIRST", "SECOND"]
    assert window.name_edit.text() == "SECOND"
    assert "already exists" in window._status_label.text()


def test_scalar_conditions_edit_groups_and_undo(window, tmp_path):
    rails = [
        PowerRail("ENABLE", seq_type="input"),
        PowerRail("READY", seq_type="output"),
        PowerRail("OUT", seq_type="output", depends_on_hi_groups=[["ENABLE"]]),
    ]
    source_path = tmp_path / "conditions.json"
    source_path.write_text(
        json.dumps(PowerSeqConfig(rails=rails).to_dict()),
        encoding="utf-8",
    )
    window.open_project(str(source_path))
    window.node_list.setCurrentRow(2)
    window.node_tabs.setCurrentIndex(1)

    editor = window.condition_editor
    assert list(editor.sections) == ["hi", "lo", "force"]
    section = editor.sections["hi"]
    picker = section.group_cards[0]["picker"]
    assert picker.completer().filterMode() == Qt.MatchFlag.MatchContains
    add_button = section.group_cards[0]["add_button"]
    search_status = section.group_cards[0]["search_status"]
    picker.setEditText("ead")
    assert not add_button.isEnabled()
    assert search_status.text() == ""
    picker.setEditText("missing")
    assert not add_button.isEnabled()
    assert search_status.text() == "No matching signals"
    picker.setEditText("READY")
    assert add_button.isEnabled()
    add_button.click()

    section = editor.sections["hi"]
    section.group_cards[0]["operation"].setCurrentIndex(
        section.group_cards[0]["operation"].findData("xor")
    )
    section.group_cards[0]["invert"].setChecked(True)
    section.findChild(QCheckBox, "conditionInvert-0-0").setChecked(True)
    use_selector = section.findChild(QComboBox, "conditionUse-0-1")
    assert use_selector is not None
    use_selector.setCurrentIndex(use_selector.findData("lo"))

    out = next(rail for rail in window.config.rails if rail.name == "OUT")
    assert out.depends_on_hi_groups == [["ENABLE", "READY"]]
    assert out.depends_on_hi_inv_groups == [[True, False]]
    assert out.depends_on_hi_use_groups == [["self", "lo"]]
    assert out.depends_on_hi_group_inv == [True]
    assert out.depends_on_hi_intra_op == ["xor"]
    assert window.is_dirty

    output_path = tmp_path / "saved-conditions.json"
    assert window.save_project(str(output_path))
    serialized = json.loads(output_path.read_text(encoding="utf-8"))["rails"][2]
    assert serialized["depends_on_hi_groups"] == [["ENABLE", "READY"]]
    assert serialized["depends_on_hi_inv_groups"] == [[True, False]]
    assert serialized["depends_on_hi_use_groups"] == [["self", "lo"]]
    assert serialized["depends_on_hi_group_inv"] == [True]
    assert serialized["depends_on_hi_intra_op"] == ["xor"]

    window.undo()
    assert window.is_dirty
    restored = next(rail for rail in window.config.rails if rail.name == "OUT")
    assert restored.depends_on_hi_use_groups == [["self", "self"]]
    window.redo()
    assert not window.is_dirty
    restored = next(rail for rail in window.config.rails if rail.name == "OUT")
    assert restored.depends_on_hi_use_groups == [["self", "lo"]]

    section = window.condition_editor.sections["hi"]
    section.add_group_button.click()
    assert len(section.group_cards) == 2
    picker = section.group_cards[1]["picker"]
    picker.setEditText("High")
    section.group_cards[1]["add_button"].click()
    restored = next(rail for rail in window.config.rails if rail.name == "OUT")
    assert restored.depends_on_hi_groups[1] == [DEP_HIGH]
    assert section.findChild(QCheckBox, "conditionInvert-1-0") is None


def test_condition_sections_follow_node_type(window):
    window.config.rails = [
        PowerRail("CELL", seq_type="output"),
        PowerRail("WIRE", seq_type="internal"),
        PowerRail("COMB", seq_type="output", cell_enable=False),
        PowerRail("INPUT", seq_type="input"),
    ]
    window._refresh_nodes(0)

    assert list(window.condition_editor.sections) == ["hi", "lo", "force"]
    window.node_list.setCurrentRow(1)
    assert list(window.condition_editor.sections) == ["hi"]
    window.node_list.setCurrentRow(2)
    assert list(window.condition_editor.sections) == ["hi"]
    window.node_list.setCurrentRow(3)
    # input 的條件在 Conditions 分頁改由 InputWaveEditor（Signal Timing）呈現。
    assert window.node_tabs.widget(1) is window.input_wave_editor.pages[0][1]
    assert set(window.input_wave_editor.side_editors) == {"hi", "lo"}


def test_input_timing_edits_wave_debounce_and_undo(window, tmp_path):
    take = {"row": {"kind": "specific", "index": "gv_row-1"}}
    rails = [
        PowerRail(
            "IN",
            seq_type="input",
            deb_enable=True,
            deb_init=1,
            deb_cycle_hi=4,
            deb_cycle_lo=5,
            deb_cycle_sync=3,
            deb_pulse="Pulse_10us",
            hi_mode="custom",
            hi_wave="010",
            lo_mode="depends",
            lo_groups=[["OUT"]],
            lo_inv_groups=[[False]],
            lo_take_groups=[[take]],
        ),
        PowerRail("OUT", seq_type="output"),
    ]
    source_path = tmp_path / "input-timing.json"
    source_path.write_text(
        json.dumps(PowerSeqConfig(rails=rails, pulses=["Pulse_1us", "Pulse_10us"]).to_dict()),
        encoding="utf-8",
    )
    window.open_project(str(source_path))
    window.node_list.setCurrentRow(0)

    timing = window.input_timing_editor
    wave = window.input_wave_editor
    assert set(wave.side_editors) == {"hi", "lo"}
    assert timing.debounce_enabled.isChecked()
    assert timing.debounce_init.currentText() == "1"
    assert timing.debounce_cycle_hi.value() == 4
    assert timing.debounce_pulse.currentText() == "Pulse_10us"

    wave.side_editors["hi"].wave_edit.setText("1{3}0")
    wave.side_editors["hi"].wave_edit.editingFinished.emit()
    timing.debounce_cycle_hi.setValue(8)
    lo_section = wave.side_editors["lo"].condition_section
    invert = lo_section.findChild(QCheckBox, "conditionInvert-0-0")
    assert invert is not None
    invert.setChecked(True)

    input_rail = window.config.rails[0]
    assert input_rail.hi_wave == "1{3}0"
    assert input_rail.deb_cycle_hi == 8
    assert input_rail.lo_inv_groups == [[True]]
    assert input_rail.lo_take_groups == [[take]]
    assert window.is_dirty

    saved_path = tmp_path / "saved-input-timing.json"
    assert window.save_project(str(saved_path))
    saved_rail = json.loads(saved_path.read_text(encoding="utf-8"))["rails"][0]
    assert saved_rail["hi_wave"] == "1{3}0"
    assert saved_rail["deb_cycle_hi"] == 8
    assert saved_rail["lo_inv_groups"] == [[True]]
    assert saved_rail["lo_take_groups"] == [[take]]

    lo_mode = wave.side_editors["lo"].mode_selector
    lo_mode.setCurrentIndex(lo_mode.findData("constant_1"))
    assert input_rail.lo_mode == "constant_1"
    assert input_rail.lo_groups == []
    assert input_rail.lo_take_groups == []
    window.undo()
    restored = window.config.rails[0]
    assert restored.lo_mode == "depends"
    assert restored.lo_groups == [["OUT"]]
    assert restored.lo_take_groups == [[take]]
    window.redo()
    assert window.config.rails[0].lo_mode == "constant_1"
    assert window.config.rails[0].lo_groups == []


def test_dimensioned_output_slice_conditions_take_and_undo(window, tmp_path):
    enable = PowerRail("ENABLE", seq_type="input")
    dependency_bits = dim_group("DEP", "output", ["ROWS"], {"ROWS": 3})
    output_bits = dim_group("OUT", "output", ["ROWS"], {"ROWS": 3})
    config = PowerSeqConfig(
        rails=[enable, *dependency_bits, *output_bits],
        parameters=[Parameter("ROWS", 3)],
        dimensions=["ROWS"],
    )
    source_path = tmp_path / "dimensioned-output-slices.json"
    source_path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
    window.open_project(str(source_path))
    window.node_list.setCurrentRow(2)
    window.node_tabs.setCurrentIndex(1)

    assignment = window.slice_editor.findChild(QComboBox, "sliceAssignment-0")
    assert assignment is not None
    assignment.setCurrentIndex(assignment.findData(-1))
    _select_group_tab(window, "A")

    section = window.condition_editor.sections["hi"]
    picker = section.group_cards[0]["picker"]
    picker.setEditText("DEP")
    section.group_cards[0]["add_button"].click()
    section = window.condition_editor.sections["hi"]
    take_selector = section.findChild(QComboBox, "conditionTake-0-0")
    assert take_selector is not None
    take_selector.setCurrentIndex(take_selector.findData(ABS_ROW))
    take_index = section.findChild(QSpinBox, "takeN-0-0")
    assert take_index is not None
    take_index.setValue(1)

    output_head = window.config.rails[4]
    assert output_head.cond.slices[0].rows == [0]
    assert output_head.cond.slices[0].cond.depends_on_hi_groups == [["DEP"]]
    assert output_head.cond.slices[0].cond.depends_on_hi_take_groups == [
        [{"row": {"kind": "specific", "index": "1"}}]
    ]
    saved_path = tmp_path / "saved-output-slices.json"
    assert window.save_project(str(saved_path))
    saved_slice = json.loads(saved_path.read_text(encoding="utf-8"))["rails"][2]["bits"][0]["slices"][0]
    assert saved_slice["depends_on_hi_take_groups"] == [
        [{"row": {"kind": "specific", "index": "1"}}]
    ]

    window.undo()
    restored_head = window.config.rails[4]
    assert restored_head.cond.slices[0].cond.depends_on_hi_take_groups == [
        [{"row": {"kind": "specific", "index": "0"}}]
    ]
    window.redo()
    assert window.config.rails[4].cond.slices[0].cond.depends_on_hi_take_groups == [
        [{"row": {"kind": "specific", "index": "1"}}]
    ]


def test_two_dimensional_slice_axis_switch_resets_groups_and_undoes(window, tmp_path):
    output_bits = dim_group("BUS", "output", ["ROWS", "COLS"], {"ROWS": 2, "COLS": 3})
    config = PowerSeqConfig(
        rails=output_bits,
        parameters=[Parameter("ROWS", 2), Parameter("COLS", 3)],
        dimensions=["ROWS", "COLS"],
    )
    source_path = tmp_path / "two-dimensional-slices.json"
    source_path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
    window.open_project(str(source_path))
    window.node_tabs.setCurrentIndex(1)

    axis_selector = window.slice_editor.findChild(QComboBox, "sliceAxisSelector")
    assert axis_selector is not None
    axis_selector.setCurrentIndex(axis_selector.findData("col"))
    assert window.slice_editor.findChild(QComboBox, "sliceAssignment-2") is not None

    assignment = window.slice_editor.findChild(QComboBox, "sliceAssignment-2")
    assert assignment is not None
    assignment.setCurrentIndex(assignment.findData(-1))
    assert window.config.rails[0].cond.slices[0].axis == "col"
    assert window.config.rails[0].cond.slices[0].rows == [2]

    axis_selector = window.slice_editor.findChild(QComboBox, "sliceAxisSelector")
    assert axis_selector is not None
    axis_selector.setCurrentIndex(axis_selector.findData("row"))
    assert window.config.rails[0].cond.slices == []
    window.undo()
    assert window.config.rails[0].cond.slices[0].axis == "col"
    assert window.config.rails[0].cond.slices[0].rows == [2]


def test_two_dimensional_input_slice_col_group_and_lowering(window, tmp_path):
    """2D input 改用 slice：col 軸把 col0 指成一組，組內 Hi 套用到該 col 的所有 row。"""
    input_bits = dim_group("VIN", "input", ["ROWS", "COLS"], {"ROWS": 2, "COLS": 3})
    for index, rail in enumerate(input_bits):
        rail.hi_mode = "custom"
        rail.hi_wave = f"bit{index}"
    config = PowerSeqConfig(
        rails=input_bits,
        parameters=[Parameter("ROWS", 2), Parameter("COLS", 3)],
        dimensions=["ROWS", "COLS"],
    )
    source_path = tmp_path / "input-2d-slice.json"
    source_path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
    window.open_project(str(source_path))
    window.node_tabs.setCurrentIndex(1)

    wave = window.input_wave_editor
    # 切到 col 軸，再把 col0 指派到新群組 A。
    axis = window.slice_editor.findChild(QComboBox, "sliceAxisSelector")
    axis.setCurrentIndex(axis.findData("col"))
    assign0 = window.slice_editor.findChild(QComboBox, "sliceAssignment-0")
    assert assign0 is not None
    assign0.setCurrentIndex(assign0.findData(-1))  # Add...
    # 編輯群組 A 的 Hi（custom 波形）。
    _select_group_tab(window, "A")
    hi = wave.side_editors["hi"]
    hi.mode_selector.setCurrentIndex(hi.mode_selector.findData("custom"))
    hi.wave_edit.setText("111")
    hi.wave_edit.editingFinished.emit()

    head = window.config.rails[0]
    assert len(head.wave_slices) == 1
    sg = head.wave_slices[0]
    assert sg.axis == "col"
    assert sg.rows == [0]
    assert sg.wave.hi_wave == "111"
    # else（扁平）仍是 head 原波形。
    assert head.hi_wave == "bit0"

    # 降解：col0 橫跨兩 row（bit0=r0c0、bit3=r1c0）都套群組；其餘落 else。
    scenario = build_timing_scenario(window.config)
    assert scenario.inputs["VIN[0]"].hi_wave == "111"
    assert scenario.inputs["VIN[3]"].hi_wave == "111"
    assert scenario.inputs["VIN[1]"].hi_wave == "bit0"

    # 單次 undo 只回退最後一步（輸入 "111"），波形回到群組建立時的 "0"。
    window.undo()
    assert window.config.rails[0].wave_slices[0].wave.hi_wave == "0"


def test_input_vector_timing_take_is_editable_and_serialized(window, tmp_path):
    input_bits = [
        PowerRail(
            "VIN[0]",
            seq_type="input",
            hi_mode="depends",
            hi_groups=[["VOUT[0]"]],
        ),
        PowerRail("VIN[1]", seq_type="input", hi_mode="depends"),
    ]
    output_bits = [
        PowerRail("VOUT[0]", seq_type="output"),
        PowerRail("VOUT[1]", seq_type="output"),
    ]
    set_group_metadata(input_bits, "VIN", "ROW", ["ROW"])
    set_group_metadata(output_bits, "VOUT", "ROW", ["ROW"])
    config = PowerSeqConfig(
        rails=[*input_bits, *output_bits],
        parameters=[Parameter("ROW", 2)],
        dimensions=["ROW"],
    )
    source_path = tmp_path / "input-vector-take.json"
    source_path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
    window.open_project(str(source_path))
    window.node_tabs.setCurrentIndex(1)

    section = window.input_wave_editor.side_editors["hi"].condition_section
    selector = section.findChild(QComboBox, "conditionTake-0-0")
    assert selector is not None
    selector.setCurrentIndex(selector.findData(ABS_ROW))
    take_index = section.findChild(QSpinBox, "takeN-0-0")
    assert take_index is not None
    take_index.setValue(1)

    input_rail = window.config.rails[0]
    assert input_rail.hi_take_groups == [
        [{"row": {"kind": "specific", "index": "1"}}]
    ]
    output_path = tmp_path / "saved-input-vector-take.json"
    assert window.save_project(str(output_path))
    saved_group = json.loads(output_path.read_text(encoding="utf-8"))["rails"][0]
    assert saved_group["bits"][0]["hi_take_groups"] == [
        [{"row": {"kind": "specific", "index": "1"}}]
    ]


def test_dimension_max_spin_fits_two_digits_at_larger_font(window):
    # 寬度以 Qt 自己的兩位數自然寬度為下限（字型變大也不切字）；範圍仍是 1..2147483647。
    app = QApplication.instance()
    original_font = app.font()
    larger = QFont(original_font)
    larger.setPointSize(14)
    app.setFont(larger)
    try:
        _settle_layout()
        dimension_editor = DimensionEditor(lambda parameters, names: None)
        dimension_editor.set_from_config(
            [Parameter("R", 2), Parameter("C", 2)], ["R", "C"]
        )
        dimension_editor.show()
        _settle_layout()
        probe = QSpinBox()
        probe.setFont(larger)
        probe.setPrefix("Max ")
        probe.setRange(1, 99)
        natural_two_digit = probe.sizeHint().width()
        assert len(dimension_editor._value_edits) == 2
        for spin in dimension_editor._value_edits:
            assert spin.width() >= natural_two_digit
            assert spin.maximum() == 2_147_483_647
    finally:
        app.setFont(original_font)
        _settle_layout()


def _open_two_d_take_input(window, tmp_path, name):
    # 2D 維度的輸入 Hi 條件，依賴 VOUT[0]（2D 向量），會出現 Take 列（含 n／m 欄）。
    vin = dim_group("VIN", "input", ["ROWS", "COLS"], {"ROWS": 2, "COLS": 2})
    vout = dim_group("VOUT", "output", ["ROWS", "COLS"], {"ROWS": 2, "COLS": 2})
    for rail in vin:
        rail.hi_mode = "depends"
        rail.hi_groups = [["VOUT[0]"]]
    config = PowerSeqConfig(
        rails=[*vin, *vout],
        parameters=[Parameter("ROWS", 2), Parameter("COLS", 2)],
        dimensions=["ROWS", "COLS"],
    )
    source_path = tmp_path / name
    source_path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
    window.open_project(str(source_path))
    window.node_tabs.setCurrentIndex(1)
    window.show()
    return window.input_wave_editor.side_editors["hi"].condition_section


def test_take_offset_labels_follow_form_meaning(window, tmp_path):
    # n／m 標籤依取法形狀顯示英文（Q7 統一英文）：偏移欄位用 Row offset／Col offset。
    section = _open_two_d_take_input(window, tmp_path, "take-labels.json")
    selector = section.findChild(QComboBox, "conditionTake-0-0")
    n_label = section.findChild(QLabel, "takeNLabel-0-0")
    m_label = section.findChild(QLabel, "takeMLabel-0-0")
    assert n_label is not None and m_label is not None

    selector.setCurrentIndex(selector.findData(ROWOFF_COLOFF))
    assert (n_label.text(), m_label.text()) == ("Row offset", "Col offset")
    assert not n_label.isHidden() and not m_label.isHidden()

    selector.setCurrentIndex(selector.findData(ROWOFF_ALLCOL_OR))
    assert (n_label.text(), m_label.text()) == ("Row offset", "Col lower")

    selector.setCurrentIndex(selector.findData(ROWOFF_SPEC_COL))
    assert (n_label.text(), m_label.text()) == ("Row offset", "Col index")


def test_take_offset_spins_fit_two_digits_at_larger_font(window, tmp_path):
    # Take 的 n／m 數值框寬度比照 Dimensions：至少是 Qt 的兩位數自然寬度（字型變大也不切字），
    # 但不再依 32 位元範圍寬度撐開（Q1 a、Q2 Yes）。
    app = QApplication.instance()
    original_font = app.font()
    larger = QFont(original_font)
    larger.setPointSize(14)
    app.setFont(larger)
    try:
        _settle_layout()
        section = _open_two_d_take_input(window, tmp_path, "take-width.json")
        _settle_layout()
        probe = QSpinBox()
        probe.setFont(larger)
        probe.setRange(1, 99)
        natural_two_digit = probe.sizeHint().width()
        full_range = QSpinBox()
        full_range.setFont(larger)
        full_range.setRange(-2_147_483_648, 2_147_483_647)
        full_width = full_range.sizeHint().width()
        for name in ("takeN-0-0", "takeM-0-0"):
            spin = section.findChild(QSpinBox, name)
            assert spin is not None
            assert natural_two_digit <= spin.width() < full_width
            assert spin.minimum() == -2_147_483_648 and spin.maximum() == 2_147_483_647
    finally:
        app.setFont(original_font)
        _settle_layout()


def _open_vector_take_input(window, tmp_path, name, dims, parameters, take=None):
    # 輸入 VIN 的 Hi 條件依賴向量 VOUT[0]；dims 為維度名、parameters 提供各維度上限，take 可預先存入既有取法。
    sizes = {param.name: param.value for param in parameters}
    vin = dim_group("VIN", "input", dims, sizes)
    vout = dim_group("VOUT", "output", dims, sizes)
    for rail in vin:
        rail.hi_mode = "depends"
        rail.hi_groups = [["VOUT[0]"]]
    if take is not None:
        vin[0].hi_take_groups = [[take]]
    config = PowerSeqConfig(
        rails=[*vin, *vout],
        parameters=parameters,
        dimensions=list(dims),
    )
    source_path = tmp_path / name
    source_path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
    window.open_project(str(source_path))
    window.node_tabs.setCurrentIndex(1)
    window.show()
    return window.input_wave_editor.side_editors["hi"].condition_section


def test_all_row_take_shows_lower_slider_and_upper_controls(window, tmp_path):
    # 1D 全 OR：下界沿用 n 欄，右側出現滑桿與上界數值框；上下界範圍皆為 0..Max-1，m 欄隱藏。
    section = _open_vector_take_input(
        window, tmp_path, "all-row-range.json", ["ROW"], [Parameter("ROW", 8)],
    )
    selector = section.findChild(QComboBox, "conditionTake-0-0")
    selector.setCurrentIndex(selector.findData(ALL_ROW_OR))
    lower = section.findChild(QSpinBox, "takeN-0-0")
    upper = section.findChild(QSpinBox, "takeUpper-0-0")
    slider = section.findChild(DualRangeSlider, "takeRange-0-0")
    assert lower is not None and upper is not None and slider is not None
    assert section.findChild(QLabel, "takeNLabel-0-0").text() == "Lower"
    assert section.findChild(QLabel, "takeUpperLabel-0-0").text() == "Upper"
    assert (lower.minimum(), lower.maximum()) == (0, 7)
    assert (upper.minimum(), upper.maximum()) == (0, 7)
    assert not slider.isHidden() and not upper.isHidden()
    assert section.findChild(QSpinBox, "takeM-0-0").isHidden()


def _x_in(container, widget):
    # 以 container 左上角為原點的 x 座標；跨列比對時 container 皆為 Take 列，左緣一致。
    return widget.mapTo(container, QPoint(0, 0)).x()


def _next_focus_outside(widget):
    # QSpinBox 的焦點鏈會先經過其內部 QLineEdit，跳過自身子元件後才是畫面上的下一個控件。
    following = widget.nextInFocusChain()
    while widget.isAncestorOf(following):
        following = following.nextInFocusChain()
    return following


def test_all_row_take_places_upper_left_of_slider_and_lower_right(window, tmp_path):
    # 1D 全 OR：版面為 上界［spin］—滑桿—下界［spin］（上界在左、下界在右）。
    section = _open_vector_take_input(
        window, tmp_path, "all-row-order-layout.json", ["ROW"], [Parameter("ROW", 8)],
    )
    selector = section.findChild(QComboBox, "conditionTake-0-0")
    selector.setCurrentIndex(selector.findData(ALL_ROW_OR))
    editor = section.findChild(QWidget, "takeEditor-0-0")
    upper_label = section.findChild(QLabel, "takeUpperLabel-0-0")
    upper = section.findChild(QSpinBox, "takeUpper-0-0")
    slider = section.findChild(DualRangeSlider, "takeRange-0-0")
    lower_label = section.findChild(QLabel, "takeNLabel-0-0")
    lower = section.findChild(QSpinBox, "takeN-0-0")
    _settle_layout()
    assert _x_in(editor, upper_label) < _x_in(editor, upper) < _x_in(editor, slider)
    assert _x_in(editor, slider) < _x_in(editor, lower_label) < _x_in(editor, lower)


def test_two_d_col_all_take_places_row_offset_first_then_col_upper_left(window, tmp_path):
    # 2D row 偏移＋全 col：row偏移［n］ col上界［spin］—滑桿—col下界［m］。
    section = _open_vector_take_input(
        window, tmp_path, "col-range-layout.json", ["ROWS", "COLS"],
        [Parameter("ROWS", 2), Parameter("COLS", 5)],
    )
    selector = section.findChild(QComboBox, "conditionTake-0-0")
    selector.setCurrentIndex(selector.findData(ROWOFF_ALLCOL_OR))
    editor = section.findChild(QWidget, "takeEditor-0-0")
    row_offset = section.findChild(QSpinBox, "takeN-0-0")
    upper = section.findChild(QSpinBox, "takeUpper-0-0")
    slider = section.findChild(DualRangeSlider, "takeRange-0-0")
    col_lower_label = section.findChild(QLabel, "takeMLabel-0-0")
    col_lower = section.findChild(QSpinBox, "takeM-0-0")
    _settle_layout()
    assert _x_in(editor, row_offset) < _x_in(editor, upper) < _x_in(editor, slider)
    assert _x_in(editor, slider) < _x_in(editor, col_lower_label) < _x_in(editor, col_lower)


def test_all_row_tab_order_visits_upper_then_slider_then_lower(window, tmp_path):
    # Tab 焦點順序跟畫面一致：上界 → 滑桿（上界把手、下界把手）→ 下界。
    section = _open_vector_take_input(
        window, tmp_path, "all-row-tab-order.json", ["ROW"], [Parameter("ROW", 8)],
    )
    selector = section.findChild(QComboBox, "conditionTake-0-0")
    selector.setCurrentIndex(selector.findData(ALL_ROW_OR))
    upper = section.findChild(QSpinBox, "takeUpper-0-0")
    slider = section.findChild(DualRangeSlider, "takeRange-0-0")
    lower = section.findChild(QSpinBox, "takeN-0-0")
    assert _next_focus_outside(upper) is slider
    assert _next_focus_outside(slider) is lower


def test_all_row_upper_defaults_to_unlimited_and_bounds_write_keys(window, tmp_path):
    # 預設上界＝Max-1（不限上界，不寫 upper 鍵）；設定下界／上界才寫入對應鍵。
    section = _open_vector_take_input(
        window, tmp_path, "all-row-keys.json", ["ROW"], [Parameter("ROW", 8)],
    )
    selector = section.findChild(QComboBox, "conditionTake-0-0")
    selector.setCurrentIndex(selector.findData(ALL_ROW_OR))
    lower = section.findChild(QSpinBox, "takeN-0-0")
    upper = section.findChild(QSpinBox, "takeUpper-0-0")
    assert upper.value() == 7
    assert window.config.rails[0].hi_take_groups == [[{"row": {"kind": "all", "op": "or"}}]]

    lower.setValue(1)
    upper.setValue(3)
    assert window.config.rails[0].hi_take_groups == [
        [{"row": {"kind": "all", "op": "or", "lower": 1, "upper": 3}}]
    ]
    upper.setValue(7)  # 最右端（Max-1）＝不限上界
    assert window.config.rails[0].hi_take_groups == [
        [{"row": {"kind": "all", "op": "or", "lower": 1}}]
    ]


def test_lower_spin_cannot_exceed_upper(window, tmp_path):
    section = _open_vector_take_input(
        window, tmp_path, "all-row-order.json", ["ROW"], [Parameter("ROW", 8)],
    )
    selector = section.findChild(QComboBox, "conditionTake-0-0")
    selector.setCurrentIndex(selector.findData(ALL_ROW_OR))
    lower = section.findChild(QSpinBox, "takeN-0-0")
    upper = section.findChild(QSpinBox, "takeUpper-0-0")
    upper.setValue(2)
    lower.setValue(5)
    # 下界被夾到上界 2；upper == lower 是允許的（Q6）
    assert lower.value() == 2
    assert window.config.rails[0].hi_take_groups == [
        [{"row": {"kind": "all", "op": "or", "lower": 2, "upper": 2}}]
    ]


def test_slider_drag_writes_both_bounds_as_one_undo_step(window, tmp_path):
    section = _open_vector_take_input(
        window, tmp_path, "all-row-slider.json", ["ROW"], [Parameter("ROW", 8)],
    )
    selector = section.findChild(QComboBox, "conditionTake-0-0")
    selector.setCurrentIndex(selector.findData(ALL_ROW_OR))
    lower = section.findChild(QSpinBox, "takeN-0-0")
    upper = section.findChild(QSpinBox, "takeUpper-0-0")
    slider = section.findChild(DualRangeSlider, "takeRange-0-0")
    before = window.config.rails[0].hi_take_groups

    slider.rangeChanged.emit(2, 5)
    assert (lower.value(), upper.value()) == (2, 5)
    assert window.config.rails[0].hi_take_groups == [
        [{"row": {"kind": "all", "op": "or", "lower": 2, "upper": 5}}]
    ]
    window.undo()
    assert window.config.rails[0].hi_take_groups == before


def test_slider_rightmost_means_unlimited_upper(window, tmp_path):
    section = _open_vector_take_input(
        window, tmp_path, "all-row-rightmost.json", ["ROW"], [Parameter("ROW", 8)],
    )
    selector = section.findChild(QComboBox, "conditionTake-0-0")
    selector.setCurrentIndex(selector.findData(ALL_ROW_OR))
    slider = section.findChild(DualRangeSlider, "takeRange-0-0")
    slider.rangeChanged.emit(1, 3)
    slider.rangeChanged.emit(1, 7)
    assert window.config.rails[0].hi_take_groups == [
        [{"row": {"kind": "all", "op": "or", "lower": 1}}]
    ]


def test_two_d_col_all_take_shows_col_bounds(window, tmp_path):
    # 2D row 偏移＋全 col：m 欄為 col 下界、右側為 col 上界；n 仍是 row 偏移（不受上下界範圍限制）。
    section = _open_vector_take_input(
        window, tmp_path, "col-range.json", ["ROWS", "COLS"],
        [Parameter("ROWS", 2), Parameter("COLS", 5)],
    )
    selector = section.findChild(QComboBox, "conditionTake-0-0")
    selector.setCurrentIndex(selector.findData(ROWOFF_ALLCOL_OR))
    assert section.findChild(QLabel, "takeMLabel-0-0").text() == "Col lower"
    assert section.findChild(QLabel, "takeUpperLabel-0-0").text() == "Col upper"
    m_value = section.findChild(QSpinBox, "takeM-0-0")
    upper = section.findChild(QSpinBox, "takeUpper-0-0")
    n_value = section.findChild(QSpinBox, "takeN-0-0")
    assert (m_value.minimum(), m_value.maximum()) == (0, 4)
    assert (upper.minimum(), upper.maximum()) == (0, 4)
    assert n_value.minimum() == -2_147_483_648
    assert not section.findChild(DualRangeSlider, "takeRange-0-0").isHidden()

    m_value.setValue(1)
    upper.setValue(3)
    assert window.config.rails[0].hi_take_groups == [[{
        "row": {"kind": "specific", "index": "gv_row"},
        "col": {"kind": "all", "op": "or", "lower": 1, "upper": 3},
    }]]


def test_non_all_take_form_hides_slider_and_upper(window, tmp_path):
    section = _open_vector_take_input(
        window, tmp_path, "non-all-range.json", ["ROW"], [Parameter("ROW", 8)],
    )
    selector = section.findChild(QComboBox, "conditionTake-0-0")
    selector.setCurrentIndex(selector.findData(ABS_ROW))
    assert section.findChild(DualRangeSlider, "takeRange-0-0").isHidden()
    assert section.findChild(QSpinBox, "takeUpper-0-0").isHidden()
    assert section.findChild(QLabel, "takeUpperLabel-0-0").isHidden()


def test_saved_bounds_are_restored_into_controls(window, tmp_path):
    section = _open_vector_take_input(
        window, tmp_path, "saved-range.json", ["ROW"], [Parameter("ROW", 8)],
        take={"row": {"kind": "all", "op": "and", "lower": 1, "upper": 3}},
    )
    selector = section.findChild(QComboBox, "conditionTake-0-0")
    assert selector.currentData() == ALL_ROW_AND
    assert section.findChild(QSpinBox, "takeN-0-0").value() == 1
    assert section.findChild(QSpinBox, "takeUpper-0-0").value() == 3


def test_large_max_slider_rightmost_is_unlimited(window, tmp_path):
    # Max=250：滑桿以 100 格映射，精確值靠數值框；最右端仍是不限上界（不寫 upper）。
    section = _open_vector_take_input(
        window, tmp_path, "large-max-range.json", ["ROW"], [Parameter("ROW", 250)],
    )
    selector = section.findChild(QComboBox, "conditionTake-0-0")
    selector.setCurrentIndex(selector.findData(ALL_ROW_OR))
    upper = section.findChild(QSpinBox, "takeUpper-0-0")
    assert upper.maximum() == 249
    slider = section.findChild(DualRangeSlider, "takeRange-0-0")
    slider.rangeChanged.emit(0, 100)
    assert window.config.rails[0].hi_take_groups == [
        [{"row": {"kind": "all", "op": "or", "upper": 100}}]
    ]
    slider.rangeChanged.emit(0, 249)
    assert window.config.rails[0].hi_take_groups == [
        [{"row": {"kind": "all", "op": "or"}}]
    ]


def test_dimension_name_fields_align_when_axis_labels_differ_in_width(window):
    # 模擬 Col 標籤比 Row 寬（字型不同）：兩列的名稱欄左緣仍須對齊。
    editor = DimensionEditor(lambda parameters, names: None)
    editor.set_from_config([Parameter("R", 2), Parameter("C", 2)], ["R", "C"])
    wide_label = editor.findChild(QLabel, "dimensionAxis-1")
    wide_font = QFont(wide_label.font())
    wide_font.setBold(True)
    wide_font.setPointSize(wide_font.pointSize() + 6)
    wide_label.setFont(wide_font)
    editor.resize(400, 200)
    editor.show()
    _settle_layout()
    name_x = [
        editor.findChild(QLineEdit, f"dimensionName-{index}").mapTo(editor, QPoint(0, 0)).x()
        for index in range(2)
    ]
    assert name_x[0] == name_x[1]
    editor.close()


def test_node_dimension_rows_align_with_property_fields(window, tmp_path):
    # Row／Col 列的 combo 須與 Name／Dimension 欄位同左緣、同寬（標籤留在標籤欄）。
    rails = [
        PowerRail(f"BUS[{i}]", seq_type="output", group_base="BUS", bit_index=i,
                  width_expr="P1", dim_params=["P1", "P2"])
        for i in range(2)
    ]
    config = PowerSeqConfig(
        rails=rails,
        parameters=[Parameter("P1", 2), Parameter("P2", 2)],
        dimensions=["P1", "P2"],
    )
    path = tmp_path / "node-dims-align.json"
    path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
    window.open_project(str(path))
    window._refresh_nodes(0)
    window.resize(1100, 820)
    window.show()
    _settle_layout()

    def field_geometry(name):
        widget = window.editor_group.findChild(QWidget, name)
        return widget.mapTo(window.editor_group, QPoint(0, 0)).x(), widget.width()

    reference = field_geometry("nodeNameEdit")
    assert field_geometry("nodeDimensionCount") == reference
    assert field_geometry("nodeDimension-0") == reference
    assert field_geometry("nodeDimension-1") == reference


def test_dimension_rows_are_removed_when_count_changes_or_a_file_opens(window, tmp_path):
    # 步驟：把 Dimension 設為 2 → 開啟無維度檔 → 舊 Row/Col 列不得殘留；
    # 再由 2 維檔開成 1 維檔，也只剩一列。
    rows_host = window.dimension_editor.rows_host
    window.dimension_editor.count_selector.setCurrentIndex(2)
    _settle_layout()
    assert len(rows_host.findChildren(QSpinBox)) == 2

    no_dims = PowerSeqConfig(rails=[PowerRail("A", seq_type="input")])
    path = tmp_path / "no-dims-dimension-rows.json"
    path.write_text(json.dumps(no_dims.to_dict()), encoding="utf-8")
    window.open_project(str(path))
    _settle_layout()
    assert rows_host.findChildren(QWidget) == []

    two_dims = PowerSeqConfig(
        rails=[PowerRail("A", seq_type="input")],
        parameters=[Parameter("R", 2), Parameter("C", 2)],
        dimensions=["R", "C"],
    )
    path = tmp_path / "two-dims-dimension-rows.json"
    path.write_text(json.dumps(two_dims.to_dict()), encoding="utf-8")
    window.open_project(str(path))
    _settle_layout()
    assert len(rows_host.findChildren(QSpinBox)) == 2

    one_dim = PowerSeqConfig(
        rails=[PowerRail("A", seq_type="input")],
        parameters=[Parameter("R", 2)],
        dimensions=["R"],
    )
    path = tmp_path / "one-dim-dimension-rows.json"
    path.write_text(json.dumps(one_dim.to_dict()), encoding="utf-8")
    window.open_project(str(path))
    _settle_layout()
    assert len(rows_host.findChildren(QSpinBox)) == 1
    assert len(rows_host.findChildren(QLabel)) == 1


def test_dimensions_resize_rename_and_collapse_vector_nodes(window, tmp_path):
    # 沒有維度的向量已不再支援，所以起點是已宣告 P1 的 1D 維度向量。
    bus = [
        PowerRail(f"BUS[{i}]", seq_type="output", group_base="BUS", bit_index=i,
                  width_expr="P1", dim_params=["P1"])
        for i in range(2)
    ]
    rails = [*bus, PowerRail("OUT", seq_type="output", depends_on_hi=["BUS[0]"])]
    config = PowerSeqConfig(rails=rails, parameters=[Parameter("P1", 2)], dimensions=["P1"])
    path = tmp_path / "dims-resize.json"
    path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
    window.open_project(str(path))
    window._refresh_nodes(0)
    window.name_edit.setText("BUS_RENAMED")
    window._apply_node_name()
    assert [rail.name for rail in window.config.rails[:2]] == [
        "BUS_RENAMED[0]",
        "BUS_RENAMED[1]",
    ]
    assert window.config.rails[2].depends_on_hi == ["BUS_RENAMED[0]"]

    dimension_selector = window.dimension_selectors[0]
    dimension_selector.setCurrentIndex(dimension_selector.findData("P1"))
    assert all(rail.dim_params == ["P1"] for rail in window.config.rails[:2])

    maximum = window.dimension_editor._value_edits[0]
    maximum.setValue(4)
    maximum.editingFinished.emit()
    assert [rail.name for rail in window.config.rails[:4]] == [
        "BUS_RENAMED[0]",
        "BUS_RENAMED[1]",
        "BUS_RENAMED[2]",
        "BUS_RENAMED[3]",
    ]
    assert len(window.config.rails) == 5
    window.undo()
    assert len(window.config.rails) == 3
    window.redo()
    assert len(window.config.rails) == 5

    window.dimension_count_selector.setCurrentIndex(
        window.dimension_count_selector.findData(0)
    )
    assert [rail.name for rail in window.config.rails[:1]] == ["BUS_RENAMED"]
    assert window.config.rails[0].group_base is None


def test_node_editor_merges_timing_into_properties(window):
    window.config.rails = [PowerRail("OUT", seq_type="output")]
    window._refresh_nodes(0)
    tabs = window.node_tabs
    assert [tabs.tabText(i) for i in range(tabs.count())] == ["Properties", "Conditions"]
    # 外層 Timing 不再是有框有標題的 GroupBox，避免與內部的 Power Cell／Debounce 框雙層巢狀。
    assert not isinstance(window.timing_group, QGroupBox)


def test_timing_boxes_share_node_properties_edges(window, tmp_path):
    # Debounce／Power Cell 框的左右邊界須與 Node Properties 相同，不可再內縮（否則寬度較窄、邊界對不齊）。
    rails = [PowerRail("IN", seq_type="input"), PowerRail("OUT", seq_type="output", cell_enable=True)]
    _open_input_signal_timing(window, tmp_path, PowerSeqConfig(rails=rails), "timing-edges.json")
    page = window.editor_group.parentWidget()

    def settle():
        # 版面需多輪事件迴圈才穩定（單次 processEvents 會量到舊寬度）。
        for _ in range(5):
            QApplication.processEvents()
            QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def horizontal_span(widget):
        left = widget.mapTo(page, QPoint(0, 0)).x()
        return left, left + widget.width()

    window.node_list.setCurrentRow(0)
    settle()
    debounce = window.input_timing_editor.findChild(QGroupBox, "inputDebounce")
    assert horizontal_span(debounce) == horizontal_span(window.editor_group)

    window.node_list.setCurrentRow(1)
    settle()
    cell = window.input_timing_editor.findChild(QGroupBox, "outputCell")
    assert horizontal_span(cell) == horizontal_span(window.editor_group)


def test_output_timing_edits_cell_and_pulses_and_undo(window, tmp_path):
    rails = [PowerRail("OUT", seq_type="output", cell_enable=True, pulse_hi="Pulse_1us")]
    source_path = tmp_path / "output-timing.json"
    source_path.write_text(
        json.dumps(
            PowerSeqConfig(rails=rails, pulses=["Pulse_1us", "Pulse_10us"]).to_dict()
        ),
        encoding="utf-8",
    )
    window.open_project(str(source_path))
    window.node_list.setCurrentRow(0)

    assert not window.timing_group.isHidden()
    editor = window.input_timing_editor
    assert editor.cell_enabled.isChecked()
    assert not editor.cell_parameters.isHidden()

    editor.pulse_hi.setCurrentText("Pulse_10us")
    assert window.config.rails[0].pulse_hi == "Pulse_10us"
    window.undo()
    assert window.config.rails[0].pulse_hi == "Pulse_1us"

    editor.cell_enabled.setChecked(False)
    assert window.config.rails[0].cell_enable is False
    assert editor.cell_parameters.isHidden()


def test_output_vector_timing_cell_and_pulse_shared(window, tmp_path):
    vector_rails = dim_vector("VOUT", "output", 2)
    for rail in vector_rails:
        rail.pulse_hi = "Pulse_1us"
    source_path = tmp_path / "output-vector-timing.json"
    source_path.write_text(
        json.dumps(
            PowerSeqConfig(
                rails=vector_rails, pulses=["Pulse_1us", "Pulse_10us"],
                parameters=[Parameter("N", 2)], dimensions=["N"],
            ).to_dict()
        ),
        encoding="utf-8",
    )
    window.open_project(str(source_path))
    window.node_list.setCurrentRow(0)

    editor = window.input_timing_editor
    editor.pulse_hi.setCurrentText("Pulse_10us")
    assert [rail.pulse_hi for rail in window.config.rails] == ["Pulse_10us", "Pulse_10us"]

    editor.cell_enabled.setChecked(False)
    assert [rail.cell_enable for rail in window.config.rails] == [False, False]


def test_output_cell_cycle_fields_sit_beside_pulses_and_share_vector(window, tmp_path):
    # Power Cell 的 CYCLE_HI／LO／FORCE 與對應 Pulse_xx 同列（右側）；向量全 bit 共用、可 undo；
    # 只能是 0 以上整數；隨 Enable Cell 一起顯示／隱藏。
    vector_rails = dim_vector("VOUT", "output", 2)
    for rail in vector_rails:
        rail.cell_enable = True
    source_path = tmp_path / "output-cycle-fields.json"
    source_path.write_text(
        json.dumps(
            PowerSeqConfig(
                rails=vector_rails, parameters=[Parameter("N", 2)], dimensions=["N"],
            ).to_dict()
        ),
        encoding="utf-8",
    )
    window.open_project(str(source_path))
    window.node_list.setCurrentRow(0)
    editor = window.input_timing_editor

    pairs = [
        ("outputPulseHi", "outputCycleHi", "cycle_hi"),
        ("outputPulseLo", "outputCycleLo", "cycle_lo"),
        ("outputPulseForce", "outputCycleForce", "cycle_force"),
    ]
    for pulse_name, cycle_name, field in pairs:
        pulse = editor.findChild(QComboBox, pulse_name)
        cycle = editor.findChild(QSpinBox, cycle_name)
        assert cycle is not None
        assert cycle.parentWidget() is pulse.parentWidget()
        row_layout = cycle.parentWidget().layout()
        assert row_layout.indexOf(cycle) > row_layout.indexOf(pulse)
        assert cycle.minimum() == 0
        original = getattr(window.config.rails[0], field)
        assert cycle.value() == original

        cycle.setValue(5)
        assert [getattr(rail, field) for rail in window.config.rails] == [5, 5]
        window.undo()
        assert [getattr(rail, field) for rail in window.config.rails] == [original, original]

    editor.cell_enabled.setChecked(False)
    assert editor.cell_parameters.isHidden()


def test_output_cell_pulse_rows_align_columns(window, tmp_path):
    # Pulse_Hi／Lo／Force 三列須共用欄位：下拉框寬度與 x 一致、CYCLE 標籤 x 一致、數字框 x 與寬度一致。
    rails = [PowerRail("OUT", seq_type="output", cell_enable=True, pulse_hi="Pulse_1us")]
    source_path = tmp_path / "output-cell-align.json"
    source_path.write_text(
        json.dumps(
            PowerSeqConfig(rails=rails, pulses=["Pulse_1us", "Pulse_10us"]).to_dict()
        ),
        encoding="utf-8",
    )
    window.open_project(str(source_path))
    window.resize(1100, 820)
    window.show()
    window.node_list.setCurrentRow(0)
    _settle_layout()

    editor = window.input_timing_editor
    parent = editor.cell_parameters

    def geometry(widget):
        return widget.mapTo(parent, QPoint(0, 0)).x(), widget.width()

    pulses = [
        editor.findChild(QComboBox, name)
        for name in ("outputPulseHi", "outputPulseLo", "outputPulseForce")
    ]
    cycles = [
        editor.findChild(QSpinBox, name)
        for name in ("outputCycleHi", "outputCycleLo", "outputCycleForce")
    ]
    cycle_labels = [
        next(label for label in parent.findChildren(QLabel) if label.text() == text)
        for text in ("CYCLE_HI", "CYCLE_LO", "CYCLE_FORCE")
    ]
    assert len({geometry(pulse) for pulse in pulses}) == 1
    assert len({geometry(label)[0] for label in cycle_labels}) == 1
    assert len({geometry(cycle) for cycle in cycles}) == 1


def test_output_cell_force_value_row_aligns_and_edits_all_bits(window, tmp_path):
    # FORCE（force_val：0=Low、1=High）下拉位於 Power Cell grid 最下列，與 Pulse 下拉同欄對齊；
    # 向量全 bit 共用、可 undo；Enable Cell 關閉時隱藏。
    vector_rails = dim_vector("VOUT", "output", 2)
    for rail in vector_rails:
        rail.cell_enable = True
        rail.force_val = 0
    source_path = tmp_path / "output-force-value.json"
    source_path.write_text(
        json.dumps(
            PowerSeqConfig(
                rails=vector_rails, parameters=[Parameter("N", 2)], dimensions=["N"],
            ).to_dict()
        ),
        encoding="utf-8",
    )
    window.open_project(str(source_path))
    window.resize(1100, 820)
    window.show()
    window.node_list.setCurrentRow(0)
    _settle_layout()

    editor = window.input_timing_editor
    parent = editor.cell_parameters
    force_combo = editor.findChild(QComboBox, "outputForceValue")
    assert force_combo is not None

    def geometry(widget):
        return widget.mapTo(parent, QPoint(0, 0)).x(), widget.width()

    assert geometry(force_combo) == geometry(editor.pulse_hi)

    force_combo.setCurrentIndex(1)
    assert [rail.force_val for rail in window.config.rails] == [1, 1]
    window.undo()
    assert [rail.force_val for rail in window.config.rails] == [0, 0]

    editor.cell_enabled.setChecked(False)
    assert editor.cell_parameters.isHidden()


def test_internal_node_hides_timing_block(window):
    window.config.rails = [PowerRail("SIG", seq_type="internal")]
    window._refresh_nodes(0)
    assert window.timing_group.isHidden()


def test_switch_input_output_input_rebuilds_timing(window):
    # input→output→input：舊的 Signal Timing wave_tabs 被 deleteLater 回收後，
    # 再選 input 不可打到已刪物件（RuntimeError），否則 _show_node_editor 會中斷、
    # 導致 input 的 Properties 殘留上一個 output 的 Power Cell 框。
    window.config.rails = [
        PowerRail("IN", seq_type="input"),
        PowerRail("OUT", seq_type="output"),
    ]
    window._refresh_nodes(0)
    window.node_list.setCurrentRow(1)
    # 強制處理 deleteLater（真實事件迴圈會做），讓上一輪的 wave_tabs C++ 物件真的被刪，
    # 重現使用者遇到的 "already deleted" 狀況。
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    window.node_list.setCurrentRow(0)
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    timing = window.input_timing_editor
    group_names = [
        timing.content_layout.itemAt(i).widget().objectName()
        for i in range(timing.content_layout.count())
        if isinstance(timing.content_layout.itemAt(i).widget(), QGroupBox)
    ]
    assert group_names == ["inputDebounce"]
    assert set(window.input_wave_editor.side_editors) == {"hi", "lo"}


def _open_output_with_dep_groups(window, tmp_path, name="condition-rows.json"):
    rails = [
        PowerRail("A", seq_type="input"),
        PowerRail("B", seq_type="input"),
        PowerRail("C", seq_type="input"),
        PowerRail(
            "OUT",
            seq_type="output",
            depends_on_hi_groups=[["A", "B", "C"], ["A"]],
            depends_on_hi_inv_groups=[[False, False, False], [False]],
            depends_on_hi_use_groups=[["self", "self", "self"], ["self"]],
        ),
    ]
    path = tmp_path / name
    path.write_text(json.dumps(PowerSeqConfig(rails=rails).to_dict()), encoding="utf-8")
    window.open_project(str(path))
    window.node_list.setCurrentRow(3)
    window.node_tabs.setCurrentIndex(1)
    return window.condition_editor.sections["hi"]


def _row_label(section, group_index, text):
    row = section.findChild(QWidget, f"conditionRow-{group_index}-0")
    return next(label for label in row.findChildren(QLabel) if label.text() == text)


def test_condition_rows_and_groups_have_no_up_down_buttons(window, tmp_path):
    section = _open_output_with_dep_groups(window, tmp_path)
    texts = [button.text() for button in section.findChildren(QPushButton)]
    assert "Up" not in texts
    assert "Down" not in texts
    assert "Delete Group" in texts


def test_saved_take_is_marked_by_tooltip_instead_of_more_button(window, tmp_path):
    take = {"row": {"kind": "specific", "index": "1"}}
    rails = [
        PowerRail("A", seq_type="input"),
        PowerRail(
            "OUT",
            seq_type="output",
            depends_on_hi_groups=[["A"]],
            depends_on_hi_inv_groups=[[False]],
            depends_on_hi_use_groups=[["self"]],
            depends_on_hi_take_groups=[[take]],
        ),
    ]
    path = tmp_path / "saved-take.json"
    path.write_text(json.dumps(PowerSeqConfig(rails=rails).to_dict()), encoding="utf-8")
    window.open_project(str(path))
    window.node_list.setCurrentRow(1)
    window.node_tabs.setCurrentIndex(1)
    section = window.condition_editor.sections["hi"]

    assert [b for b in section.findChildren(QToolButton) if b.text() == "More"] == []
    assert section.model.take[0][0] is not None
    assert "Take" in _row_label(section, 0, "A").toolTip()


def test_one_dimensional_slice_axis_row_is_hidden_for_output_and_input(window, tmp_path):
    output_bits = dim_vector("FOO", "output", 2, dim="NUM")
    input_bits = dim_vector("VIN", "input", 2, dim="NUM")
    config = PowerSeqConfig(
        rails=[*input_bits, *output_bits],
        parameters=[Parameter("NUM", 2)],
        dimensions=["NUM"],
    )
    path = tmp_path / "one-dim-slices.json"
    path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
    window.open_project(str(path))

    axis = window.slice_editor.findChild(QComboBox, "sliceAxisSelector")
    for row in (window.node_list.count() - 1, 0):  # output、input 共用同一個 Slice 區塊
        window.node_list.setCurrentRow(row)
        assert window.slice_editor.isVisibleTo(window.node_tabs.widget(0))
        assert not axis.isVisibleTo(window.slice_editor)


def test_two_dimensional_slice_axis_row_stays_visible(window, tmp_path):
    bits = dim_group("FOO", "output", ["ROWS", "COLS"], {"ROWS": 2, "COLS": 2})
    config = PowerSeqConfig(
        rails=bits,
        parameters=[Parameter("ROWS", 2), Parameter("COLS", 2)],
        dimensions=["ROWS", "COLS"],
    )
    path = tmp_path / "two-dim-slices.json"
    path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
    window.open_project(str(path))
    window.node_list.setCurrentRow(0)
    axis = window.slice_editor.findChild(QComboBox, "sliceAxisSelector")
    assert axis.isVisibleTo(window.slice_editor)


def test_input_condition_area_stretches_like_output(window, tmp_path):
    rails = [
        PowerRail("A", seq_type="input"),
        PowerRail("B", seq_type="input", depends_on_hi_groups=[["A"]], depends_on_hi_inv_groups=[[False]], depends_on_hi_use_groups=[["self"]]),
    ]
    path = tmp_path / "input-stretch.json"
    path.write_text(json.dumps(PowerSeqConfig(rails=rails).to_dict()), encoding="utf-8")
    window.open_project(str(path))
    window.node_list.setCurrentRow(1)
    window.node_tabs.setCurrentIndex(1)

    wave = window.input_wave_editor
    layout = wave.wave_tabs.parentWidget().layout()
    assert layout.itemAt(layout.count() - 1).spacerItem() is None
    assert layout.stretch(layout.indexOf(wave.wave_tabs)) == 1
    hi_side = wave.side_editors["hi"]
    side_layout = hi_side.layout()
    assert side_layout.stretch(side_layout.indexOf(hi_side.condition_section)) == 1


def test_drag_dependency_row_reorders_with_single_undo(window, tmp_path):
    section = _open_output_with_dep_groups(window, tmp_path)
    window.show()
    QApplication.processEvents()
    row_a = section.findChild(QWidget, "conditionRow-0-0")
    row_c = section.findChild(QWidget, "conditionRow-0-2")

    QTest.mousePress(_row_label(section, 0, "A"), Qt.MouseButton.LeftButton, pos=QPoint(4, 4))
    QTest.mouseMove(row_c, QPoint(4, row_c.height() - 2))
    QTest.mouseRelease(row_c, Qt.MouseButton.LeftButton, pos=QPoint(4, row_c.height() - 2))

    assert section.model.groups[0] == ["B", "C", "A"]
    assert row_a is not None
    window.undo()
    restored = next(rail for rail in window.config.rails if rail.name == "OUT")
    assert restored.depends_on_hi_groups[0] == ["A", "B", "C"]


def test_drag_group_card_reorders_with_single_undo(window, tmp_path):
    section = _open_output_with_dep_groups(window, tmp_path)
    window.show()
    QApplication.processEvents()
    first_card = section.group_cards[0]["card"]
    second_card = section.group_cards[1]["card"]

    QTest.mousePress(first_card, Qt.MouseButton.LeftButton, pos=QPoint(30, 5))
    QTest.mouseMove(second_card, QPoint(30, second_card.height() - 3))
    QTest.mouseRelease(second_card, Qt.MouseButton.LeftButton, pos=QPoint(30, second_card.height() - 3))

    assert section.model.groups == [["A"], ["A", "B", "C"]]
    window.undo()
    restored = next(rail for rail in window.config.rails if rail.name == "OUT")
    assert restored.depends_on_hi_groups == [["A", "B", "C"], ["A"]]


def _open_input_signal_timing(window, tmp_path, config, name):
    path = tmp_path / name
    path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
    window.open_project(str(path))
    window.resize(1100, 820)
    window.show()
    QApplication.processEvents()


def test_input_signal_timing_compacts_unless_signal_cond_per_tab(window, tmp_path):
    rails = [
        PowerRail("A", seq_type="input"),
        PowerRail(
            "B",
            seq_type="input",
            hi_mode="constant_0",
            lo_mode="depends",
            depends_on_lo_groups=[["A"]],
            depends_on_lo_inv_groups=[[False]],
            depends_on_lo_use_groups=[["self"]],
        ),
    ]
    _open_input_signal_timing(window, tmp_path, PowerSeqConfig(rails=rails), "input-compact.json")
    window.node_list.setCurrentRow(1)
    window.node_tabs.setCurrentIndex(1)
    QApplication.processEvents()

    wave = window.input_wave_editor
    box = wave.wave_tabs
    wave.wave_tabs.setCurrentIndex(0)
    QApplication.processEvents()
    hi_compact = box.height()
    wave.wave_tabs.setCurrentIndex(1)
    QApplication.processEvents()
    lo_filled = box.height()
    assert lo_filled > hi_compact * 2

    wave.wave_tabs.setCurrentIndex(0)
    QApplication.processEvents()
    assert box.height() < lo_filled // 2


def test_input_signal_timing_follows_mode_change(window, tmp_path):
    rails = [PowerRail("A", seq_type="input"), PowerRail("B", seq_type="input", hi_mode="constant_0")]
    _open_input_signal_timing(window, tmp_path, PowerSeqConfig(rails=rails), "input-mode.json")
    window.node_list.setCurrentRow(1)
    window.node_tabs.setCurrentIndex(1)
    QApplication.processEvents()

    wave = window.input_wave_editor
    box = wave.wave_tabs
    hi = wave.side_editors["hi"]
    compact = box.height()
    hi.mode_selector.setCurrentIndex(hi.mode_selector.findData("depends"))
    QApplication.processEvents()
    assert box.height() > compact * 2

    hi.mode_selector.setCurrentIndex(hi.mode_selector.findData("constant_1"))
    QApplication.processEvents()
    assert box.height() < compact * 2


def test_compact_scalar_signal_timing_sits_at_top(window, tmp_path):
    rails = [
        PowerRail("A", seq_type="input"),
        PowerRail("B", seq_type="input", hi_mode="constant_0", lo_mode="constant_0"),
    ]
    _open_input_signal_timing(window, tmp_path, PowerSeqConfig(rails=rails), "input-top.json")
    window.node_list.setCurrentRow(1)
    window.node_tabs.setCurrentIndex(1)
    QApplication.processEvents()

    wave = window.input_wave_editor
    page = wave.wave_tabs.parentWidget()
    top = wave.wave_tabs.mapTo(page, QPoint(0, 0)).y()
    assert top <= page.layout().contentsMargins().top()


def test_compact_dimensioned_signal_timing_sits_at_top(window, tmp_path):
    bits = dim_vector("VIN", "input", 2, dim="NUM")
    bits[0].hi_mode = "constant_0"
    bits[0].lo_mode = "constant_0"
    config = PowerSeqConfig(rails=bits, parameters=[Parameter("NUM", 2)], dimensions=["NUM"])
    _open_input_signal_timing(window, tmp_path, config, "input-slice-top.json")
    window.node_list.setCurrentRow(0)
    window.node_tabs.setCurrentIndex(1)
    QApplication.processEvents()

    wave = window.input_wave_editor
    page = wave.wave_tabs.parentWidget()
    top = wave.wave_tabs.mapTo(page, QPoint(0, 0)).y()
    assert top <= page.layout().contentsMargins().top()


def test_dimensioned_input_signal_timing_compacts_unless_signal_cond(window, tmp_path):
    bits = dim_vector("VIN", "input", 2, dim="NUM")
    bits[0].hi_mode = "constant_0"
    bits[0].lo_mode = "depends"
    config = PowerSeqConfig(rails=bits, parameters=[Parameter("NUM", 2)], dimensions=["NUM"])
    _open_input_signal_timing(window, tmp_path, config, "input-slice-compact.json")
    window.node_list.setCurrentRow(0)
    window.node_tabs.setCurrentIndex(1)
    QApplication.processEvents()

    wave = window.input_wave_editor
    box = wave.wave_tabs
    wave.wave_tabs.setCurrentIndex(0)
    QApplication.processEvents()
    hi_compact = box.height()
    wave.wave_tabs.setCurrentIndex(1)
    QApplication.processEvents()
    assert box.height() > hi_compact * 2


@pytest.mark.parametrize("kind", ["scalar", "dimensioned"])
def test_input_conditions_have_no_outer_frame_and_cond_tabs(window, tmp_path, kind):
    # input 的 Conditions 比照 output：無 Signal Timing 外框、無說明文字，Hi/Lo 分頁標籤為 Hi／Lo（與 output 一致），
    # 分頁內保留 Mode 列。兩條路徑（純量、dimensioned slice）一致。
    if kind == "scalar":
        config = PowerSeqConfig(rails=[PowerRail("A", seq_type="input"), PowerRail("B", seq_type="input")])
        node_row = 1
    else:
        bits = dim_vector("VIN", "input", 2, dim="NUM")
        config = PowerSeqConfig(rails=bits, parameters=[Parameter("NUM", 2)], dimensions=["NUM"])
        node_row = 0
    _open_input_signal_timing(window, tmp_path, config, f"input-frameless-{kind}.json")
    window.node_list.setCurrentRow(node_row)
    window.node_tabs.setCurrentIndex(1)
    QApplication.processEvents()

    wave = window.input_wave_editor
    page = wave.wave_tabs.parentWidget()
    assert not isinstance(page, QGroupBox)
    assert not any("Timing simulation only" in label.text() for label in page.findChildren(QLabel))
    assert [wave.wave_tabs.tabText(i) for i in range(wave.wave_tabs.count())] == ["Hi", "Lo"]
    assert wave.wave_tabs.widget(0).mode_selector.objectName() == "inputHiMode"


_SLICE_SIZES = {"R": 4, "C": 3}


def _output_kind_tab(editor):
    # 各分頁內容的上上層即 QTabWidget（section → QStackedWidget → QTabWidget）。
    tabs = editor.sections["hi"].parentWidget().parentWidget()
    assert isinstance(tabs, QTabWidget)
    return tabs


def _pick(root, name, data):
    combo = root.findChild(QComboBox, name)
    assert combo is not None, name
    combo.setCurrentIndex(combo.findData(data))
    _settle_layout()


def test_output_slice_keeps_condition_tab_when_editing_group(window, tmp_path):
    rails = dim_group("OUT", "output", ["R", "C"], _SLICE_SIZES)
    _open_input_signal_timing(window, tmp_path, dim_config(rails, _SLICE_SIZES), "tab-keep-out.json")
    window.node_list.setCurrentRow(0)
    window.node_tabs.setCurrentIndex(1)
    _settle_layout()
    editor = window.condition_editor
    _pick(window.slice_editor, "sliceAssignment-1", -1)  # 新增群組 A（id 1）
    tabs = _output_kind_tab(editor)
    tabs.setCurrentIndex(tabs.indexOf(editor.sections["lo"]))

    _select_group_tab(window, "A")  # 切換群組分頁
    tabs = _output_kind_tab(editor)
    assert tabs.tabText(tabs.currentIndex()) == "Lo"

    _pick(window.slice_editor, "sliceAssignment-2", 1)  # 重新指派 row
    tabs = _output_kind_tab(editor)
    assert tabs.tabText(tabs.currentIndex()) == "Lo"

    _pick(window.slice_editor, "sliceAxisSelector", "col")  # 變更 Slice 軸
    tabs = _output_kind_tab(editor)
    assert tabs.tabText(tabs.currentIndex()) == "Lo"


def _conditions_tab_titles(window):
    """Properties 之後所有 Conditions 分頁的標題。"""
    tabs = window.node_tabs
    return [tabs.tabText(i) for i in range(1, tabs.count())]


def test_output_conditions_get_one_top_level_tab_per_group_else_last(window, tmp_path):
    rails = dim_group("OUT", "output", ["R"], _SLICE_SIZES)  # R=4
    _open_input_signal_timing(window, tmp_path, dim_config(rails, _SLICE_SIZES), "group-tabs-out.json")
    window.node_list.setCurrentRow(0)
    _settle_layout()
    block = window.slice_editor

    # 沒有群組：與純量節點相同，只有一個 Conditions 分頁（Hi/Lo/Force）。
    assert [window.node_tabs.tabText(i) for i in range(window.node_tabs.count())] == ["Properties", "Conditions"]
    assert window.node_tabs.widget(1).objectName() == "conditionSegments"

    _pick(block, "sliceAssignment-0", -1)
    for row in (1, 2):
        _pick(block, f"sliceAssignment-{row}", 1)
    assert _conditions_tab_titles(window) == ["Conditions A (row 0-2)", "Conditions else (row 3)"]

    _pick(block, "sliceAssignment-1", 0)
    assert _conditions_tab_titles(window) == ["Conditions A (row 0,2)", "Conditions else (row 1,3)"]

    # 群組失去全部索引即消失（連同它的條件），回到單一 Conditions 分頁。
    _pick(block, "sliceAssignment-0", 0)
    _pick(block, "sliceAssignment-2", 0)
    assert window.config.rails[0].cond.slices == []
    assert _conditions_tab_titles(window) == ["Conditions"]
    assert window.node_tabs.widget(1).objectName() == "conditionSegments"


def test_input_conditions_group_tabs_use_col_axis_and_keep_active_group(window, tmp_path):
    rails = dim_group("VIN", "input", ["R", "C"], _SLICE_SIZES)
    _open_input_signal_timing(window, tmp_path, dim_config(rails, _SLICE_SIZES), "group-tabs-in.json")
    window.node_list.setCurrentRow(0)
    _settle_layout()
    block = window.slice_editor
    assert _conditions_tab_titles(window) == ["Conditions"]

    _pick(block, "sliceAxisSelector", "col")
    _pick(block, "sliceAssignment-0", -1)
    assert _conditions_tab_titles(window) == ["Conditions A (col 0)", "Conditions else (col 1-2)"]

    _select_group_tab(window, "A")
    _pick(block, "sliceAssignment-1", 1)  # 重新指派後仍停在 A
    assert window.node_tabs.tabText(window.node_tabs.currentIndex()) == "Conditions A (col 0-1)"


def test_conditions_tab_selection_follows_slot_rules(window, tmp_path):
    two_groups = dim_group("TWO", "output", ["R"], _SLICE_SIZES)
    two_groups[0].cond.slices = [SliceGroup(rows=[0]), SliceGroup(rows=[1])]
    plain = dim_group("PLAIN", "output", ["R"], _SLICE_SIZES)
    one_group = dim_group("ONE", "output", ["R"], _SLICE_SIZES)
    one_group[0].cond.slices = [SliceGroup(rows=[0])]
    config = dim_config([*two_groups, *plain, *one_group], _SLICE_SIZES)
    _open_input_signal_timing(window, tmp_path, config, "slot-rules.json")
    tabs = window.node_tabs

    def current():
        return tabs.tabText(tabs.currentIndex())

    window.node_list.setCurrentRow(0)
    assert _conditions_tab_titles(window) == [
        "Conditions A (row 0)", "Conditions B (row 1)", "Conditions else (row 2-3)",
    ]
    assert current() == "Properties"  # 預設停在 Properties，換節點也不動
    window.node_list.setCurrentRow(2)
    assert current() == "Properties"

    window.node_list.setCurrentRow(0)
    tabs.setCurrentIndex(2)  # 第二個群組 B
    window.node_list.setCurrentRow(1)  # 無群組：只有一個 Conditions
    assert current() == "Conditions"
    window.node_list.setCurrentRow(2)  # 只有 A + else：沒有序號 1 的群組 → 停 else
    assert current() == "Conditions else (row 1-3)"
    window.node_list.setCurrentRow(0)
    assert current() == "Conditions else (row 2-3)"  # else 記為 else，不是序號

    _select_group_tab(window, "A")
    window.node_list.setCurrentRow(2)
    assert current() == "Conditions A (row 0)"  # 同序號群組


@pytest.mark.parametrize("seq_type", ["output", "internal", "input"])
def test_properties_slice_block_only_for_dimensioned_nodes(window, tmp_path, seq_type):
    scalar = PowerRail("S", seq_type=seq_type)
    vector = dim_group("V", seq_type, ["R"], _SLICE_SIZES)
    _open_input_signal_timing(window, tmp_path, dim_config([scalar, *vector], _SLICE_SIZES), f"slice-block-{seq_type}.json")
    window.node_tabs.setCurrentIndex(0)
    page = window.node_tabs.widget(0)

    window.node_list.setCurrentRow(0)
    _settle_layout()
    assert not window.slice_editor.isVisibleTo(page)
    window.node_list.setCurrentRow(1)
    _settle_layout()
    assert window.slice_editor.isVisibleTo(page)


def _properties_top(window, widget):
    # Properties 頁內容（捲動區的 widget）座標下，widget 的頂端 y。
    content = window.node_tabs.widget(0).widget()
    return widget.mapTo(content, QPoint(0, 0)).y()


@pytest.mark.parametrize("seq_type", ["output", "input"])
def test_slice_block_sits_below_timing_on_properties(window, tmp_path, seq_type):
    # Node Properties → Debounce／Power Cell → Slice：Slice 是隨維度變化的部分，放最下面。
    vector = dim_group("V", seq_type, ["R"], _SLICE_SIZES)
    _open_input_signal_timing(window, tmp_path, dim_config(vector, _SLICE_SIZES), f"slice-below-timing-{seq_type}.json")
    window.node_list.setCurrentRow(0)
    _settle_layout()

    editor_top = _properties_top(window, window.editor_group)
    timing_top = _properties_top(window, window.timing_group)
    slice_top = _properties_top(window, window.slice_editor)
    assert window.timing_group.isVisible()
    assert window.slice_editor.isVisible()
    assert editor_top < timing_top < slice_top


def test_internal_vector_slice_follows_node_properties_directly(window, tmp_path):
    # internal 沒有 Debounce／Power Cell，Slice 緊接在 Node Properties 下方。
    vector = dim_group("W", "internal", ["R"], _SLICE_SIZES)
    _open_input_signal_timing(window, tmp_path, dim_config(vector, _SLICE_SIZES), "slice-below-node-internal.json")
    window.node_list.setCurrentRow(0)
    _settle_layout()

    assert window.timing_group.isHidden()
    assert window.slice_editor.isVisible()
    editor_bottom = _properties_top(window, window.editor_group) + window.editor_group.height()
    slice_top = _properties_top(window, window.slice_editor)
    assert editor_bottom <= slice_top <= editor_bottom + 12


def test_output_vector_nodes_share_remembered_condition_tab(window, tmp_path):
    rails = [
        *dim_group("OUTA", "output", ["R"], _SLICE_SIZES),
        *dim_group("OUTB", "output", ["R"], _SLICE_SIZES),
        *dim_group("INTV", "internal", ["R"], _SLICE_SIZES),
    ]
    _open_input_signal_timing(window, tmp_path, dim_config(rails, _SLICE_SIZES), "tab-keep-nodes.json")
    window.node_tabs.setCurrentIndex(1)
    editor = window.condition_editor

    def current_text():
        tabs = _output_kind_tab(editor)
        return tabs.tabText(tabs.currentIndex())

    window.node_list.setCurrentRow(0)
    _settle_layout()
    tabs = _output_kind_tab(editor)
    tabs.setCurrentIndex(tabs.indexOf(editor.sections["force"]))

    window.node_list.setCurrentRow(1)  # 另一個 output 向量：沿用 Force
    _settle_layout()
    assert current_text() == "Force"

    window.node_list.setCurrentRow(2)  # internal 只有 Hi：退回第一個分頁
    _settle_layout()
    assert _output_kind_tab(editor).count() == 1
    assert current_text() == "Hi"

    window.node_list.setCurrentRow(0)  # 但記憶保留：回到有 Force 的節點即恢復
    _settle_layout()
    assert current_text() == "Force"


def test_input_slice_keeps_side_tab_when_editing_group(window, tmp_path):
    rails = dim_group("VIN", "input", ["R", "C"], _SLICE_SIZES)
    _open_input_signal_timing(window, tmp_path, dim_config(rails, _SLICE_SIZES), "tab-keep-in.json")
    window.node_list.setCurrentRow(0)
    window.node_tabs.setCurrentIndex(1)
    _settle_layout()
    wave = window.input_wave_editor
    _pick(window.slice_editor, "sliceAssignment-1", -1)  # 新增群組 A（id 1）
    wave.wave_tabs.setCurrentIndex(1)

    _select_group_tab(window, "A")
    assert wave.wave_tabs.tabText(wave.wave_tabs.currentIndex()) == "Lo"

    _pick(window.slice_editor, "sliceAssignment-2", 1)
    assert wave.wave_tabs.tabText(wave.wave_tabs.currentIndex()) == "Lo"

    _pick(window.slice_editor, "sliceAxisSelector", "col")
    assert wave.wave_tabs.tabText(wave.wave_tabs.currentIndex()) == "Lo"


def test_input_nodes_share_remembered_side_tab(window, tmp_path):
    rails = [
        PowerRail("A", seq_type="input"),
        PowerRail("B", seq_type="input"),
        *dim_group("VIN", "input", ["R"], _SLICE_SIZES),
    ]
    _open_input_signal_timing(window, tmp_path, dim_config(rails, _SLICE_SIZES), "tab-keep-in-nodes.json")
    window.node_tabs.setCurrentIndex(1)
    wave = window.input_wave_editor
    window.node_list.setCurrentRow(0)
    _settle_layout()
    wave.wave_tabs.setCurrentIndex(1)

    for row in (1, 2):  # 純量 → 純量 → 向量，皆沿用 Lo
        window.node_list.setCurrentRow(row)
        _settle_layout()
        assert wave.wave_tabs.tabText(wave.wave_tabs.currentIndex()) == "Lo"


def test_output_and_input_remember_condition_tabs_independently(window, tmp_path):
    rails = [
        *dim_group("OUT", "output", ["R"], _SLICE_SIZES),
        *dim_group("VIN", "input", ["R"], _SLICE_SIZES),
    ]
    _open_input_signal_timing(window, tmp_path, dim_config(rails, _SLICE_SIZES), "tab-keep-indep.json")
    window.node_tabs.setCurrentIndex(1)
    window.node_list.setCurrentRow(0)
    _settle_layout()
    tabs = _output_kind_tab(window.condition_editor)
    tabs.setCurrentIndex(tabs.indexOf(window.condition_editor.sections["force"]))

    window.node_list.setCurrentRow(1)
    _settle_layout()
    assert window.input_wave_editor.wave_tabs.currentIndex() == 0  # input 不受 output 的 Force 影響


def _settle_layout():
    # 版面需多輪事件迴圈才穩定（單次 processEvents 會量到舊位置）。
    for _ in range(5):
        QApplication.processEvents()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _visible_in(root, cls, name=None):
    return next(
        w for w in root.findChildren(cls, name) if w.isVisible()
    )


@pytest.mark.parametrize("kind", ["scalar", "dimensioned"])
def test_input_conditions_align_with_output_edges(window, tmp_path, kind):
    # input 的 Hi／Lo 分頁、條件群組卡片與 output 同一版面：分頁左緣、卡片左緣一致；
    # Mode 列與 wave 輸入框對齊卡片左緣，且與分頁頂端留 8px。
    if kind == "scalar":
        rails = [
            PowerRail("A", seq_type="input"),
            PowerRail(
                "IN",
                seq_type="input",
                hi_mode="depends",
                depends_on_hi_groups=[["A"]],
                depends_on_hi_inv_groups=[[False]],
                depends_on_hi_use_groups=[["self"]],
            ),
            PowerRail(
                "OUT",
                seq_type="output",
                depends_on_hi_groups=[["A"]],
                depends_on_hi_inv_groups=[[False]],
                depends_on_hi_use_groups=[["self"]],
            ),
        ]
        config = PowerSeqConfig(rails=rails)
    else:
        vin = dim_vector("VIN", "input", 2, dim="NUM")
        vout = dim_vector("VOUT", "output", 2, dim="NUM")
        for rail in vin:
            rail.hi_mode = "depends"
            rail.depends_on_hi_groups = [["A"]]
            rail.depends_on_hi_inv_groups = [[False]]
            rail.depends_on_hi_use_groups = [["self"]]
        for rail in vout:
            rail.depends_on_hi_groups = [["A"]]
            rail.depends_on_hi_inv_groups = [[False]]
            rail.depends_on_hi_use_groups = [["self"]]
        rails = [PowerRail("A", seq_type="input")] + vin + vout
        config = PowerSeqConfig(rails=rails, parameters=[Parameter("NUM", 2)], dimensions=["NUM"])
    _open_input_signal_timing(window, tmp_path, config, f"input-align-{kind}.json")
    page = window.node_tabs  # 切換節點會重建 Conditions 頁，以不變的上層當座標基準
    window.node_tabs.setCurrentIndex(1)

    def pos(widget, ref):
        return widget.mapTo(ref, widget.rect().topLeft())

    window.node_list.setCurrentRow(2)  # output
    _settle_layout()
    out_tabs = next(
        t for t in window.node_tabs.findChildren(QTabWidget)
        if t.isVisible() and t.objectName() in ("conditionSegments", "sliceConditionSegments")
    )
    out_card = _visible_in(out_tabs.currentWidget(), QGroupBox, "conditionGroup-0")
    # 切換節點會重建 output 的分頁，先記下座標數字再切到 input。
    out_tabs_x = pos(out_tabs, page).x()
    out_card_x = pos(out_card, page).x()

    window.node_list.setCurrentRow(1)  # input
    _settle_layout()
    wave = window.input_wave_editor
    wave.wave_tabs.setCurrentIndex(0)
    _settle_layout()
    in_side = wave.wave_tabs.currentWidget()
    in_card = _visible_in(in_side, QGroupBox, "conditionGroup-0")

    assert pos(wave.wave_tabs, page).x() == out_tabs_x
    assert pos(in_card, page).x() == out_card_x
    mode_label = next(label for label in in_side.findChildren(QLabel) if label.text() == "Mode")
    assert pos(mode_label, page).x() == out_card_x
    assert pos(mode_label, in_side).y() == 8

    # wave 輸入框只在 custom 模式顯示，切換後檢查它與卡片左緣對齊。
    in_side.mode_selector.setCurrentIndex(in_side.mode_selector.findData("custom"))
    _settle_layout()
    assert in_side.wave_edit.isVisible()
    assert pos(in_side.wave_edit, page).x() == out_card_x


def _visible_label(root, text):
    return next(
        (label for label in root.findChildren(QLabel) if label.text() == text and label.isVisible()),
        None,
    )


def _page_pos(widget, page):
    return widget.mapTo(page, QPoint(0, 0))


def _slice_config(kind):
    dims = ["NUM"] if kind == "1D" else ["ROWS", "COLS"]
    params = [Parameter("NUM", 2)] if kind == "1D" else [Parameter("ROWS", 2), Parameter("COLS", 2)]
    sizes = {param.name: param.value for param in params}
    vin = dim_group("VIN", "input", dims, sizes)
    vout = dim_group("VOUT", "output", dims, sizes)
    for rail in vin:
        rail.hi_mode = "depends"
        rail.depends_on_hi_groups = [["A"]]
        rail.depends_on_hi_inv_groups = [[False]]
        rail.depends_on_hi_use_groups = [["self"]]
    for rail in vout:
        rail.depends_on_hi_groups = [["A"]]
        rail.depends_on_hi_inv_groups = [[False]]
        rail.depends_on_hi_use_groups = [["self"]]
    return PowerSeqConfig(
        rails=[PowerRail("A", seq_type="input")] + vin + vout,
        parameters=params,
        dimensions=dims,
    )


@pytest.mark.parametrize("kind", ["1D", "2D"])
@pytest.mark.parametrize("side", ["output", "input"])
def test_slice_block_on_properties_hugs_row_selectors(window, tmp_path, kind, side):
    # Properties 的 Slice 區塊：Slice axis 只在 2D 顯示；rowX 下拉緊接標籤，且左緣對齊。
    _open_input_signal_timing(window, tmp_path, _slice_config(kind), f"slice-controls-{side}-{kind}.json")
    window.resize(1500, 860)
    window.node_list.setCurrentRow(2 if side == "output" else 1)
    window.node_tabs.setCurrentIndex(0)
    block = window.slice_editor
    _settle_layout()

    assert block.isVisible()
    axis = _visible_label(block, "Slice axis")
    row0 = _visible_label(block, "row0")
    row1 = _visible_label(block, "row1")
    sel0 = _visible_in(block, QComboBox, "sliceAssignment-0")
    sel1 = _visible_in(block, QComboBox, "sliceAssignment-1")
    assert row0 is not None and row1 is not None
    assert (axis is None) == (kind == "1D")

    assert _page_pos(sel0, block).x() == _page_pos(sel1, block).x()
    # 標籤不得被撐寬（多餘寬度會變成標籤與下拉之間的空白）。
    assert row0.width() == row0.sizeHint().width()
    assert _page_pos(sel0, block).x() - (_page_pos(row0, block).x() + row0.width()) <= 8


def _conditions_tabs_top(window):
    # 目前 Conditions 分頁內 Hi／Lo(／Force) 分頁的頂端，以 node_tabs 為座標基準。
    tabs = window.node_tabs.currentWidget()
    if not isinstance(tabs, QTabWidget):
        tabs = tabs.findChild(QTabWidget)
    return tabs.mapTo(window.node_tabs, tabs.rect().topLeft()).y()


@pytest.mark.parametrize(
    "kind, grouped",
    [("0D", False), ("1D", False), ("2D", False), ("1D", True), ("2D", True)],
)
def test_output_and_input_conditions_share_top_edge(window, tmp_path, kind, grouped):
    # 0D／1D／2D（含有 slice 群組）的 output 與 input 條件頁，最上方分頁須同高（以 input 為準）。
    rails_a = PowerRail("A", seq_type="input")
    if kind == "0D":
        in_rail = PowerRail("IN", seq_type="input", hi_mode="depends",
                            depends_on_hi_groups=[["A"]], depends_on_hi_inv_groups=[[False]],
                            depends_on_hi_use_groups=[["self"]])
        out_rail = PowerRail("OUT", seq_type="output", depends_on_hi_groups=[["A"]],
                             depends_on_hi_inv_groups=[[False]], depends_on_hi_use_groups=[["self"]])
        config = PowerSeqConfig(rails=[rails_a, in_rail, out_rail])
    else:
        dims = ["NUM"] if kind == "1D" else ["ROWS", "COLS"]
        params = [Parameter("NUM", 2)] if kind == "1D" else [Parameter("ROWS", 2), Parameter("COLS", 2)]
        sizes = {param.name: param.value for param in params}
        vin = dim_group("VIN", "input", dims, sizes)
        vout = dim_group("VOUT", "output", dims, sizes)
        for rail in vin:
            rail.hi_mode = "depends"
            rail.depends_on_hi_groups = [["A"]]
            rail.depends_on_hi_inv_groups = [[False]]
            rail.depends_on_hi_use_groups = [["self"]]
        for rail in vout:
            rail.depends_on_hi_groups = [["A"]]
            rail.depends_on_hi_inv_groups = [[False]]
            rail.depends_on_hi_use_groups = [["self"]]
        config = PowerSeqConfig(rails=[rails_a] + vin + vout, parameters=params, dimensions=dims)
    _open_input_signal_timing(window, tmp_path, config, f"vertical-edge-{kind}-{grouped}.json")
    if grouped:  # 各加一個群組：Conditions 變成每群組一個分頁
        for row in (2, 1):
            window.node_list.setCurrentRow(row)
            _pick(window.slice_editor, "sliceAssignment-1", -1)
    window.node_tabs.setCurrentIndex(1)

    window.node_list.setCurrentRow(2)  # output
    _settle_layout()
    out_top = _conditions_tabs_top(window)

    window.node_list.setCurrentRow(1)  # input（以 input 為準）
    _settle_layout()
    in_top = _conditions_tabs_top(window)

    assert out_top == in_top


def test_code_view_keeps_top_line_and_selection_when_lines_shift(window):
    # 條件編輯會重新渲染 Verilog：捲動位置、游標與選取範圍須依「行內容」保留，
    # 上方插入幾行時仍停在同一段程式碼，不可跳回頂端。
    window.resize(1100, 500)
    window.show()
    QApplication.processEvents()
    preview = window.preview
    preview.language_selector.setCurrentText("Verilog")
    view = preview.code_view
    old_lines = [f"line{i}" for i in range(100)]
    preview._render_succeeded(preview._generation, "Verilog", "\n".join(old_lines), "live")
    QApplication.processEvents()

    view.verticalScrollBar().setValue(50)
    QApplication.processEvents()
    assert view.firstVisibleBlock().blockNumber() == 50
    cursor = view.textCursor()
    cursor.setPosition(view.document().findBlockByNumber(52).position())
    cursor.movePosition(QTextCursor.MoveOperation.EndOfLine, QTextCursor.MoveMode.KeepAnchor)
    view.setTextCursor(cursor)
    assert view.textCursor().selectedText() == "line52"

    shifted = [f"new{j}" for j in range(5)] + old_lines
    preview._render_succeeded(preview._generation, "Verilog", "\n".join(shifted), "live")
    QApplication.processEvents()
    assert view.firstVisibleBlock().blockNumber() == 55
    assert view.textCursor().selectedText() == "line52"


def _long_code_lines(count, width):
    return [f"wire w{i} = " + "x" * width + ";" for i in range(count)]


@pytest.mark.parametrize("language", ["Verilog", "C"])
def test_code_view_keeps_horizontal_scroll_when_rerendering(window, language):
    # 條件調整後重新渲染：水平捲動位置須保留，不可因游標在行首而跳回最左邊（Q1 a、Q2）。
    window.resize(1100, 500)
    window.show()
    QApplication.processEvents()
    preview = window.preview
    preview.language_selector.setCurrentText(language)
    view = preview.code_view
    old_lines = _long_code_lines(100, 200)
    preview._render_succeeded(preview._generation, language, "\n".join(old_lines), "live")
    QApplication.processEvents()

    horizontal = view.horizontalScrollBar()
    assert horizontal.maximum() >= 120
    horizontal.setValue(120)
    view.verticalScrollBar().setValue(50)
    QApplication.processEvents()
    assert horizontal.value() == 120

    shifted = ["// condition changed"] + old_lines
    preview._render_succeeded(preview._generation, language, "\n".join(shifted), "live")
    QApplication.processEvents()
    assert horizontal.value() == 120


def test_code_view_horizontal_scroll_clamps_when_new_text_is_narrower(window):
    # 新文字變窄、原位置捲不到時，停在最右可捲範圍（Q1 a）。
    window.resize(1100, 500)
    window.show()
    QApplication.processEvents()
    preview = window.preview
    preview.language_selector.setCurrentText("Verilog")
    view = preview.code_view
    preview._render_succeeded(preview._generation, "Verilog", "\n".join(_long_code_lines(100, 400)), "live")
    QApplication.processEvents()

    horizontal = view.horizontalScrollBar()
    horizontal.setValue(horizontal.maximum())
    QApplication.processEvents()
    narrow = _long_code_lines(100, 150)
    preview._render_succeeded(preview._generation, "Verilog", "\n".join(narrow), "live")
    QApplication.processEvents()
    assert horizontal.maximum() > 0
    assert horizontal.value() == horizontal.maximum()


def test_always_on_top_is_an_icon_button_at_menu_bar_top_right(window):
    # Always on top 改為圖示鈕，放在選單列最右端（視窗右上角）；工具列不再有文字項目（Q1 a、Q3、Q4）。
    window.resize(1100, 700)
    window.show()
    QApplication.processEvents()
    menu_bar = window.menuBar()
    button = menu_bar.cornerWidget(Qt.Corner.TopRightCorner)

    assert button is not None and button is window.pin_button
    assert isinstance(button, QToolButton)
    assert button.text() == ""
    assert not button.icon().isNull()
    assert button.toolTip() == "Always on top"
    assert button.isVisible()
    assert menu_bar.width() - (button.x() + button.width()) <= 8
    assert button.y() >= 0 and button.y() + button.height() <= menu_bar.height()
    assert not any(action.text() == "Always on top" for action in window.findChildren(QAction))


def test_always_on_top_button_toggles_window_flag_and_uses_different_icons(window):
    # 啟用／停用的圖示不同（未釘選＝斜放淡化、已釘選＝正放完整），不記憶狀態（Q5）。
    window.show()
    QApplication.processEvents()
    button = window.pin_button
    icon = button.icon()
    off = icon.pixmap(20, 20, QIcon.Mode.Normal, QIcon.State.Off).toImage()
    on = icon.pixmap(20, 20, QIcon.Mode.Normal, QIcon.State.On).toImage()
    assert off != on

    button.click()
    assert button.isChecked()
    button.click()
    assert not button.isChecked()


_NATIVE_TOPMOST_PROBE = """
import ctypes, json, sys, time
from ctypes import wintypes
from PySide6.QtWidgets import QApplication
from gui.qt.main_window import QtMainWindow
from gui.settings import GuiSettings, RecentFiles

settings_dir = sys.argv[1]
app = QApplication([])
win = QtMainWindow(recent=RecentFiles(base_dir=settings_dir), gui_settings=GuiSettings(base_dir=settings_dir))
win.resize(1100, 700)
win.show()
user32 = ctypes.windll.user32
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.IsZoomed.argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]


def pump():
    for _ in range(20):
        app.processEvents()
        time.sleep(0.02)


def native_state():
    hwnd = wintypes.HWND(int(win.winId()))
    return {
        "zoomed": bool(user32.IsZoomed(hwnd)),
        "topmost": bool(user32.GetWindowLongPtrW(hwnd, -20) & 0x8),
    }


pump()
user32.ShowWindow(wintypes.HWND(int(win.winId())), 3)  # SW_MAXIMIZE：與使用者按最大化鈕相同
pump()
states = {"start": native_state()}
win.pin_button.click()
pump()
states["on"] = native_state()
win.pin_button.click()
pump()
states["off"] = native_state()
win.close()
print(json.dumps(states))
"""


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 視窗狀態只在 Windows 驗證")
def test_always_on_top_sets_native_topmost_and_keeps_maximized_window(tmp_path):
    # 置頂切換不可讓最大化視窗變成一般視窗（Win32 IsZoomed）；置頂以原生樣式判斷（Q1 b、Q2 Yes）。
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = os.environ.copy()
    env["PYTHONPATH"] = os.path.join(root, "src")
    env.pop("QT_QPA_PLATFORM", None)
    result = subprocess.run(
        [sys.executable, "-c", _NATIVE_TOPMOST_PROBE, str(tmp_path)],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    states = json.loads(result.stdout.strip().splitlines()[-1])
    assert states["start"]["zoomed"] is True
    assert states["on"] == {"zoomed": True, "topmost": True}
    assert states["off"] == {"zoomed": True, "topmost": False}


class _WindowLifecycleRecorder(QObject):
    # 記錄會造成視窗閃爍的事件：隱藏、顯示、原生視窗重建。
    FLASH_EVENTS = {QEvent.Type.Hide, QEvent.Type.Show, QEvent.Type.WinIdChange}

    def __init__(self):
        super().__init__()
        self.flashes = []

    def eventFilter(self, watched, event):
        if event.type() in self.FLASH_EVENTS:
            self.flashes.append(event.type())
        return False


def test_always_on_top_toggle_does_not_recreate_native_window(window):
    # 切換置頂不可重建原生視窗（會閃一下）：不得出現 Hide／Show／WinIdChange（Q1 a）。
    window.resize(1100, 700)
    window.show()
    QApplication.processEvents()
    recorder = _WindowLifecycleRecorder()
    window.installEventFilter(recorder)

    window.pin_button.click()
    QApplication.processEvents()
    assert window.isVisible()
    window.pin_button.click()
    QApplication.processEvents()
    assert window.isVisible()
    assert recorder.flashes == []


def test_always_on_top_before_show_sets_flag_without_showing(window):
    # 視窗尚未建立原生視窗（windowHandle 為 None）時切換：只設旗標，不顯示視窗（Q2 Yes）。
    assert window.windowHandle() is None
    window.pin_button.setChecked(True)
    assert window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    assert not window.isVisible()


def test_scalar_owner_take_dropdown_offers_fixed_index_and_all_for_1d(window, tmp_path):
    # 純量 owner 也能設定 Take：依賴為 1 維向量時下拉有固定索引與 All AND／OR（無相對偏移），改索引會寫回 Take。
    out = PowerRail(
        "OUT", seq_type="output", depends_on_hi_groups=[["VOUT"]],
        depends_on_hi_take_groups=[[form_to_take(ABS_ROW, 0, 0)]],
    )
    config = dim_config([out, *dim_vector("VOUT", "output", 3, dim="NUM")], {"NUM": 3})
    path = tmp_path / "scalar-owner-take.json"
    path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
    window.open_project(str(path))
    window.node_list.setCurrentRow(0)
    window.node_tabs.setCurrentIndex(1)

    selector = window.node_tabs.findChild(QComboBox, "conditionTake-0-0")
    assert selector is not None
    assert [selector.itemData(i) for i in range(selector.count())] == [ABS_ROW, ALL_ROW_AND, ALL_ROW_OR]
    take_index = window.node_tabs.findChild(QSpinBox, "takeN-0-0")
    assert take_index is not None
    take_index.setValue(2)
    assert window.config.rails[0].depends_on_hi_take_groups == [[form_to_take(ABS_ROW, 2, 0)]]
    selector.setCurrentIndex(selector.findData(ALL_ROW_OR))
    assert window.config.rails[0].depends_on_hi_take_groups == [[form_to_take(ALL_ROW_OR, 2, 0)]]


def test_scalar_owner_take_dropdown_offers_fixed_row_all_col_for_2d(window, tmp_path):
    # 純量 owner 引用 2 維向量：固定索引 + 「固定 row + All col」AND／OR（Row index、Col lower、Col upper）。
    sizes = {"R": 3, "C": 4}
    out = PowerRail(
        "OUT", seq_type="output", depends_on_hi_groups=[["BUS"]],
        depends_on_hi_take_groups=[[form_to_take(ABS_2D, 0, 0)]],
    )
    config = dim_config([out, *dim_group("BUS", "output", ["R", "C"], sizes)], sizes)
    path = tmp_path / "scalar-owner-take-2d.json"
    path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
    window.open_project(str(path))
    window.node_list.setCurrentRow(0)
    window.node_tabs.setCurrentIndex(1)

    selector = window.node_tabs.findChild(QComboBox, "conditionTake-0-0")
    assert [selector.itemData(i) for i in range(selector.count())] == [ABS_2D, ABS_ALLCOL_OR, ABS_ALLCOL_AND]
    selector.setCurrentIndex(selector.findData(ABS_ALLCOL_AND))
    row_index = window.node_tabs.findChild(QSpinBox, "takeN-0-0")
    col_lower = window.node_tabs.findChild(QSpinBox, "takeM-0-0")
    assert window.node_tabs.findChild(QLabel, "takeNLabel-0-0").text() == "Row index"
    assert window.node_tabs.findChild(QLabel, "takeMLabel-0-0").text() == "Col lower"
    row_index.setValue(2)
    col_lower.setValue(1)
    assert window.config.rails[0].depends_on_hi_take_groups == [[form_to_take(ABS_ALLCOL_AND, 2, 1)]]
    upper = window.node_tabs.findChild(QSpinBox, "takeUpper-0-0")
    upper.setValue(2)
    assert window.config.rails[0].depends_on_hi_take_groups == [[form_to_take(ABS_ALLCOL_AND, 2, 1, 2)]]


def _open_mixed_take_owner(window, tmp_path, name):
    # 向量 OUT[0] 的 hi 條件：第一組 A（1D）、B（2D）、CV（1D）並列，第二組只有 A；
    # 讓不同形狀的取法同時出現在畫面上，才能比對跨列的排板。
    sizes = {"R": 4, "C": 5}
    rails = [
        *dim_group("A", "output", ["R"], sizes),
        *dim_group("B", "output", ["R", "C"], sizes),
        *dim_group("CV", "output", ["R"], sizes),
        *dim_group("OUT", "output", ["R"], sizes),
    ]
    take_a = form_to_take(ALL_ROW_OR, 1, 0)
    take_b = form_to_take(ROWOFF_ALLCOL_OR, 1, 2)
    take_c = form_to_take(ABS_ROW, 2, 0)
    out_head = rails[-4]
    out_head.depends_on_hi_groups = [["A[0]", "B[0]", "CV[0]"], ["A[0]"]]
    out_head.depends_on_hi_inv_groups = [[False, False, False], [False]]
    out_head.depends_on_hi_use_groups = [["self", "self", "self"], ["self"]]
    out_head.depends_on_hi_take_groups = [[take_a, take_b, take_c], [take_a]]
    config = PowerSeqConfig(
        rails=rails,
        parameters=[Parameter("R", 4), Parameter("C", 5)],
        dimensions=["R", "C"],
    )
    path = tmp_path / name
    path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
    window.open_project(str(path))
    out_row = next(
        index for index in range(window.node_list.count())
        if window.node_list.item(index).text().startswith("OUT")
    )
    window.node_list.setCurrentRow(out_row)
    window.node_tabs.setCurrentIndex(1)
    window.show()
    _settle_layout()
    return window.condition_editor.sections["hi"]


def test_take_row_has_no_take_label_and_tooltip_names_take(window, tmp_path):
    section = _open_mixed_take_owner(window, tmp_path, "take-tooltip.json")
    selector = section.findChild(QComboBox, "conditionTake-0-0")
    editor = section.findChild(QWidget, "takeEditor-0-0")
    assert selector is not None
    assert not [label for label in editor.findChildren(QLabel) if label.text() == "Take"]
    assert selector.toolTip().splitlines()[0] == "Take"


def test_take_dropdown_items_and_labels_are_english(window, tmp_path):
    section = _open_mixed_take_owner(window, tmp_path, "take-english.json")
    selector_a = section.findChild(QComboBox, "conditionTake-0-0")
    selector_b = section.findChild(QComboBox, "conditionTake-0-1")
    assert [selector_a.itemText(i) for i in range(selector_a.count())] == [
        "Relative offset", "Absolute", "All AND", "All OR",
    ]
    assert [selector_b.itemText(i) for i in range(selector_b.count())] == [
        "Row + col index", "Row + all col OR", "Row + all col AND", "Absolute row+col",
    ]
    assert section.findChild(QLabel, "takeNLabel-0-0").text() == "Lower"
    assert section.findChild(QLabel, "takeUpperLabel-0-0").text() == "Upper"
    assert section.findChild(QLabel, "takeNLabel-0-1").text() == "Row offset"
    assert section.findChild(QLabel, "takeMLabel-0-1").text() == "Col lower"
    assert section.findChild(QLabel, "takeUpperLabel-0-1").text() == "Col upper"


def test_take_sections_align_across_rows(window, tmp_path):
    section = _open_mixed_take_owner(window, tmp_path, "take-align.json")
    editors = [section.findChild(QWidget, f"takeEditor-0-{ii}") for ii in range(3)]
    # 1D 全 OR 的上界 vs 2D 全 col OR 的 col 上界：同一個右側區段，x 必須一致。
    assert _x_in(editors[0], section.findChild(QSpinBox, "takeUpper-0-0")) == _x_in(
        editors[1], section.findChild(QSpinBox, "takeUpper-0-1"),
    )
    # 下界（1D 的 n 欄 vs 2D 的 col 下界 m 欄）位於右側區段，x 一致。
    assert _x_in(editors[0], section.findChild(QSpinBox, "takeN-0-0")) == _x_in(
        editors[1], section.findChild(QSpinBox, "takeM-0-1"),
    )
    # 左側區段：2D 的 row 偏移（n）vs 指定索引（n）x 一致。
    assert _x_in(editors[1], section.findChild(QSpinBox, "takeN-0-1")) == _x_in(
        editors[2], section.findChild(QSpinBox, "takeN-0-2"),
    )


def test_take_dropdowns_spins_and_rows_share_one_size(window, tmp_path):
    section = _open_mixed_take_owner(window, tmp_path, "take-sizes.json")
    editors = [section.findChild(QWidget, f"takeEditor-0-{ii}") for ii in range(3)]
    selectors = [section.findChild(QComboBox, f"conditionTake-0-{ii}") for ii in range(3)]
    spins = [
        section.findChild(QSpinBox, "takeN-0-0"),
        section.findChild(QSpinBox, "takeN-0-1"),
        section.findChild(QSpinBox, "takeM-0-1"),
    ]
    assert len({selector.width() for selector in selectors}) == 1
    assert len({spin.width() for spin in spins}) == 1
    assert len({editor.height() for editor in editors}) == 1
    assert all(editor.minimumHeight() == editor.maximumHeight() for editor in editors)


def test_take_row_spacing_uses_the_shared_gap_constant(window, tmp_path):
    section = _open_mixed_take_owner(window, tmp_path, "take-gap.json")
    editor = section.findChild(QWidget, "takeEditor-0-1")
    assert editor.layout().spacing() == TAKE_GAP


def test_inv_sits_between_dropdown_and_delete_on_output_rows(window, tmp_path):
    section = _open_mixed_take_owner(window, tmp_path, "name-row-order.json")
    row = section.findChild(QWidget, "conditionRow-0-0")
    use = section.findChild(QComboBox, "conditionUse-0-0")
    invert = section.findChild(QCheckBox, "conditionInvert-0-0")
    delete = next(button for button in row.findChildren(QPushButton) if button.text() == "Delete")
    assert use is not None and invert is not None
    assert _x_in(row, use) < _x_in(row, invert) < _x_in(row, delete)


def test_dependency_rows_alternate_background_within_each_group(window, tmp_path):
    section = _open_mixed_take_owner(window, tmp_path, "row-stripes.json")
    base = section.palette().color(QPalette.ColorRole.Base)
    alternate = section.palette().color(QPalette.ColorRole.AlternateBase)
    assert base != alternate

    def stripe(gi, ii):
        row = section.findChild(QWidget, f"conditionRow-{gi}-{ii}")
        return row.palette().color(QPalette.ColorRole.Window)

    assert [stripe(0, ii) for ii in range(3)] == [base, alternate, base]
    assert stripe(1, 0) == base


def _open_heading_project(window, tmp_path, name, config, selected):
    path = tmp_path / name
    path.write_text(json.dumps(config.to_dict()), encoding="utf-8")
    window.open_project(str(path))
    window.node_list.setCurrentRow(selected)
    window.show()
    _settle_layout()
    return window.editor_heading


def test_node_editor_heading_is_plain_without_selection(window):
    heading = window.editor_heading
    assert heading is not None
    assert heading.text() == "Node Editor"


def test_node_editor_heading_shows_selected_node_name(window, tmp_path):
    rails = [PowerRail("SIG_A", seq_type="input"), PowerRail("SIG_B", seq_type="input")]
    heading = _open_heading_project(
        window, tmp_path, "heading-name.json", PowerSeqConfig(rails=rails), 1,
    )
    assert heading.text() == "Node Editor: SIG_B"
    assert heading.toolTip() == "Node Editor: SIG_B"


def test_node_editor_heading_uses_vector_base_name_without_shape(window, tmp_path):
    sizes = {"R": 4}
    rails = dim_group("VIN", "input", ["R"], sizes)
    config = PowerSeqConfig(
        rails=rails, parameters=[Parameter("R", 4)], dimensions=["R"],
    )
    heading = _open_heading_project(window, tmp_path, "heading-vector.json", config, 0)
    assert heading.text() == "Node Editor: VIN"


def test_node_editor_heading_follows_rename_and_ignores_rejected_rename(window, tmp_path):
    rails = [PowerRail("SIG_A", seq_type="input"), PowerRail("SIG_B", seq_type="input")]
    heading = _open_heading_project(
        window, tmp_path, "heading-rename.json", PowerSeqConfig(rails=rails), 1,
    )
    window.name_edit.setText("SIG_NEW")
    window.name_edit.editingFinished.emit()
    assert heading.fullText() == "Node Editor: SIG_NEW"

    window.name_edit.setText("SIG_A")
    window.name_edit.editingFinished.emit()
    assert heading.fullText() == "Node Editor: SIG_NEW"

    window.undo()
    assert heading.fullText() == "Node Editor: SIG_B"


def test_node_editor_heading_elides_long_name_and_keeps_full_tooltip(window, tmp_path):
    long_name = "VERY_LONG_SIGNAL_NAME_" * 4
    rails = [PowerRail(long_name, seq_type="input")]
    heading = _open_heading_project(
        window, tmp_path, "heading-elide.json", PowerSeqConfig(rails=rails), 0,
    )
    full = f"Node Editor: {long_name}"
    heading.setFixedWidth(140)
    _settle_layout()
    assert heading.text().endswith("…")
    assert heading.text() != full
    assert heading.toolTip() == full

    heading.setFixedWidth(2000)
    _settle_layout()
    assert heading.text() == full


def test_dependency_blocks_touch_without_gap(window, tmp_path):
    # 同一群組內相鄰依賴區塊之間不留間隔（交替底色直接相接）；群組內其他列與第一個區塊之間的間距保留。
    section = _open_mixed_take_owner(window, tmp_path, "block-gap.json")
    card = section.findChild(QGroupBox, "conditionGroup-0")
    rows = [section.findChild(QWidget, f"conditionRow-0-{ii}") for ii in range(3)]
    tops = [row.mapTo(card, QPoint(0, 0)).y() for row in rows]
    bottoms = [top + row.height() for top, row in zip(tops, rows)]
    assert tops[1] == bottoms[0]
    assert tops[2] == bottoms[1]
    operation = section.findChild(QComboBox, "groupOperation-0")
    operation_bottom = operation.mapTo(card, QPoint(0, operation.height())).y()
    assert tops[0] > operation_bottom


def test_row_stripes_follow_theme_palette(window, tmp_path):
    app = QApplication.instance()
    original = QPalette(app.palette())
    themed = QPalette(original)
    themed.setColor(QPalette.ColorRole.Base, QColor("#181818"))
    themed.setColor(QPalette.ColorRole.AlternateBase, QColor("#303030"))
    section = _open_mixed_take_owner(window, tmp_path, "row-stripes-theme.json")
    try:
        app.setPalette(themed)
        _settle_layout()
        row0 = section.findChild(QWidget, "conditionRow-0-0")
        row1 = section.findChild(QWidget, "conditionRow-0-1")
        assert row0.palette().color(QPalette.ColorRole.Window) == QColor("#181818")
        assert row1.palette().color(QPalette.ColorRole.Window) == QColor("#303030")
    finally:
        app.setPalette(original)
        _settle_layout()


def test_row_stripes_follow_the_theme_selector(window, tmp_path):
    """切換主題後條件列立刻換底色，不必重新選取節點。"""
    window.theme_selector.setCurrentText("Dark")
    section = _open_mixed_take_owner(window, tmp_path, "row-stripes-selector.json")
    for theme in ("Light", "Dark", "System", "Light"):
        window.theme_selector.setCurrentText(theme)
        _settle_layout()
        palette = QApplication.instance().palette()
        for ii, role in enumerate((QPalette.ColorRole.Base, QPalette.ColorRole.AlternateBase)):
            row = section.findChild(QWidget, f"conditionRow-0-{ii}")
            assert row.palette().color(QPalette.ColorRole.Window) == palette.color(role), (theme, ii)
    window.theme_selector.setCurrentText("System")


def test_checkbox_sits_right_next_to_its_name(window):
    rails = dim_vector("VOUT", "output", n=3) + [PowerRail("EN", seq_type="input")]
    dialog = _dialog_with_rails(window, rails, dim_config(rails, {"N": 3}).parameters)
    dialog.resize(600, 400)
    for checkbox, label in zip(dialog._checks, dialog._labels):
        assert checkbox.width() == checkbox.sizeHint().width()
        assert label.x() - (checkbox.x() + checkbox.width()) <= 12
    dialog.close()


def test_condition_tabs_use_folder_style_per_theme(window):
    """資料夾式分頁：選中分頁與面板接成一體，未選中分頁較矮、底色依主題指定（深色比面板暗）。"""
    window._session.config = PowerSeqConfig(rails=[PowerRail("OUT", seq_type="output")])
    window._refresh_nodes(0)
    tabs = window.node_tabs.findChild(QTabWidget, "conditionSegments")
    assert tabs is not None

    window.theme_selector.setCurrentText("Light")
    light = tabs.styleSheet()
    assert "QTabBar::tab:selected" in light
    assert "#e8e8e8" in light

    window.theme_selector.setCurrentText("Dark")
    dark = tabs.styleSheet()
    assert "QTabBar::tab:selected" in dark
    assert "#1a1a1a" in dark
    assert "#e8e8e8" not in dark
    window.theme_selector.setCurrentText("System")


def test_input_condition_tabs_use_folder_style_per_theme(window):
    window._session.config = PowerSeqConfig(rails=[PowerRail("IN", seq_type="input")])
    window._refresh_nodes(0)
    window.node_list.setCurrentRow(0)
    window.node_tabs.setCurrentIndex(1)
    _settle_layout()
    tabs = window.input_wave_editor.wave_tabs

    window.theme_selector.setCurrentText("Dark")
    assert "QTabBar::tab:selected" in tabs.styleSheet()
    assert "#1a1a1a" in tabs.styleSheet()
    window.theme_selector.setCurrentText("System")


def test_outer_node_tabs_use_folder_style_per_theme(window):
    window._session.config = PowerSeqConfig(rails=[PowerRail("OUT", seq_type="output")])
    window._refresh_nodes(0)
    window.theme_selector.setCurrentText("Light")
    assert "QTabBar::tab:selected" in window.node_tabs.styleSheet()
    assert "#e8e8e8" in window.node_tabs.styleSheet()

    window.theme_selector.setCurrentText("Dark")
    assert "#1a1a1a" in window.node_tabs.styleSheet()
    assert "#e8e8e8" not in window.node_tabs.styleSheet()
    window.theme_selector.setCurrentText("System")
