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


def color_condition_tabs(tabs: QTabWidget, dark: bool | None = None) -> None:
    """Hi/Lo/Force 分頁標題上色。dark 未給定時依目前 app palette 判斷（新建分頁時使用）。"""
    if dark is None:
        dark = _is_dark("System")
    condition_index = int(dark)
    for index in range(tabs.count()):
        kind = tabs.tabText(index).strip().lower()
        colors = _CONDITION_TEXT_COLORS.get(kind)
        if colors is not None:
            tabs.tabBar().setTabTextColor(index, QColor(colors[condition_index]))
