from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QListWidget, QTabWidget, QWidget

_TYPE_COLORS = {
    "output": (("#dbeafe", "#1e3a8a"), ("#1e3a8a", "#dbeafe")),
    "input": (("#fae8ff", "#581c87"), ("#581c87", "#fae8ff")),
    "internal": (("#ffedd5", "#7c2d12"), ("#7c2d12", "#ffedd5")),
}
_CONDITION_TEXT_COLORS = {
    "hi": ("#1a7f37", "#3fb950"),
    "lo": ("#cf222e", "#ff7b72"),
    "force": ("#9a6700", "#e3b341"),
}
CONDITION_TAB_NAMES = ("conditionSegments", "sliceConditionSegments", "inputConditionSegments")
# 資料夾式分頁：未選中分頁的底色。淺色用按鈕色（比面板暗）；深色的按鈕色 #303030 比面板 #242424 亮，故改指定色。
_FOLDER_TAB_UNSELECTED_BG = {False: "#e8e8e8", True: "#1a1a1a"}


def _is_dark(theme: str) -> bool:
    if theme == "Dark":
        return True
    if theme == "Light":
        return False
    app = QApplication.instance()
    return (
        app is not None
        and app.palette().color(QPalette.ColorRole.Window).lightness() < 128
    )


def apply_semantic_colors(root: QWidget, theme: str) -> None:
    dark = _is_dark(theme)
    type_index = int(dark)

    node_list = root.findChild(QListWidget, "nodeList")
    if node_list is not None:
        for index in range(node_list.count()):
            item = node_list.item(index)
            seq_type = item.data(Qt.ItemDataRole.UserRole + 1)
            colors = _TYPE_COLORS.get(seq_type)
            if colors is not None:
                item.setForeground(QColor(colors[type_index][1]))

    for tabs in root.findChildren(QTabWidget):
        if tabs.objectName() in CONDITION_TAB_NAMES:
            color_condition_tabs(tabs, dark)
        elif tabs.objectName() == "nodeEditorTabs":
            # 外層 Properties／Conditions 分頁沒有語意色，只套資料夾式樣式。
            tabs.setStyleSheet(condition_tab_stylesheet(dark))


def condition_tab_stylesheet(dark: bool) -> str:
    """資料夾式分頁：選中分頁與面板同色、接成一體；未選中分頁較矮（margin-top）、底色依主題指定。"""
    return (
        "QTabWidget::pane { border: 1px solid palette(mid); background: palette(window); top: -1px; }"
        f" QTabBar::tab {{ background: {_FOLDER_TAB_UNSELECTED_BG[dark]}; border: 1px solid palette(mid);"
        " border-bottom: none; border-top-left-radius: 4px; border-top-right-radius: 4px;"
        " padding: 4px 12px; margin-top: 5px; }"
        " QTabBar::tab:selected { background: palette(window); margin-top: 0px; margin-bottom: -1px; }"
    )


def color_condition_tabs(tabs: QTabWidget, dark: bool | None = None) -> None:
    """Hi/Lo/Force 分頁標題上色並套用資料夾式樣式。dark 未給定時依目前 app palette 判斷（新建分頁時使用）。"""
    if dark is None:
        dark = _is_dark("System")
    condition_index = int(dark)
    tabs.setStyleSheet(condition_tab_stylesheet(dark))
    for index in range(tabs.count()):
        kind = tabs.tabText(index).strip().lower()
        colors = _CONDITION_TEXT_COLORS.get(kind)
        if colors is not None:
            tabs.tabBar().setTabTextColor(index, QColor(colors[condition_index]))
