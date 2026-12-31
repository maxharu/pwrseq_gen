"""GUI 外觀：配色、字型與套用。樣式表本身在 `stylesheet.py`。

外觀由 Fusion 加上整個 app 共用的一份樣式表決定，不用 Windows 原生樣式：原生樣式會自己畫顏色，
深色主題下選單列與輸入框會讀不到字。
"""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import QApplication, QListWidget, QTabWidget, QWidget

from core.paths import gui_assets_dir
from gui.qt.stylesheet import build_stylesheet

UI_FONT_FAMILY = "Fira Sans"
MONO_FONT_FAMILY = "IBM Plex Mono"
# 上面兩個字型都沒有中文字，中文改用這個字型。
CJK_FONT_FAMILY = "Microsoft JhengHei UI"
UI_FONT_POINT_SIZE = 9.5


@dataclass(frozen=True)
class Tokens:
    """一個主題的全部顏色。文字對比 ≥ 4.5:1，由 tests/test_qt_theme.py 把關。"""

    name: str
    bg: str  # 視窗與面板
    card: str  # 群組框、選單列、按鈕
    field: str  # 輸入框、清單、程式碼預覽
    alt: str  # 依賴列的交替底色
    hover: str
    pressed: str
    tab: str  # 未選中的分頁
    soft: str  # 選取列與 live 標籤的底色
    border: str
    text: str
    muted: str  # 群組標題、次要文字
    hint: str  # 輸入框的提示字
    disabled: str
    accent: str
    accent_hover: str
    on_accent: str
    focus: str  # 焦點框（深色主題下 accent 對底色不夠明顯，用較亮的藍）
    danger: str
    danger_soft: str
    hi: str
    lo: str
    force: str
    output: str
    input: str
    internal: str


LIGHT = Tokens(
    name="light",
    bg="#F1F5F9",
    card="#FFFFFF",
    field="#FFFFFF",
    alt="#F1F5F9",
    hover="#E2E8F0",
    pressed="#CBD5E1",
    tab="#E2E8F0",
    soft="#DBEAFE",
    border="#CBD5E1",
    text="#0F172A",
    muted="#475569",
    hint="#64748B",
    disabled="#7C8BA1",
    accent="#2563EB",
    accent_hover="#1D4ED8",
    on_accent="#FFFFFF",
    focus="#2563EB",
    danger="#B91C1C",
    danger_soft="#FEE2E2",
    hi="#166534",
    lo="#B91C1C",
    force="#92400E",
    output="#2563EB",
    input="#9333EA",
    internal="#EA580C",
)
DARK = Tokens(
    name="dark",
    bg="#0F172A",
    card="#1E293B",
    field="#0F172A",
    alt="#273449",
    hover="#334155",
    pressed="#475569",
    tab="#0B1220",
    soft="#1E3A6E",
    border="#3B4A61",
    text="#F1F5F9",
    muted="#A3B1C6",
    hint="#94A3B8",
    disabled="#7386A0",
    accent="#2563EB",
    accent_hover="#1D4ED8",
    on_accent="#FFFFFF",
    focus="#60A5FA",
    danger="#FF8A80",
    danger_soft="#4C1D24",
    hi="#4ADE80",
    lo="#FF8A80",
    force="#FBBF24",
    output="#60A5FA",
    input="#C084FC",
    internal="#FB923C",
)

CONDITION_TAB_NAMES = ("conditionSegments", "sliceConditionSegments", "inputConditionSegments")
_COLOR_SCHEMES = {
    "System": Qt.ColorScheme.Unknown,
    "Light": Qt.ColorScheme.Light,
    "Dark": Qt.ColorScheme.Dark,
}
TYPE_DOT_SIZE = 10
_DOT_DIAMETER = 8
_DOT_RATIO = 2.0


def install_app_style(app: QApplication) -> None:
    """啟動時呼叫一次：Fusion 樣式、載入內附字型、設定介面字型。顏色由 `apply_theme` 決定。"""
    app.setStyle("Fusion")
    for path in sorted((gui_assets_dir() / "fonts").glob("*.ttf")):
        QFontDatabase.addApplicationFont(str(path))
    font = QFont()
    font.setFamilies([UI_FONT_FAMILY, CJK_FONT_FAMILY])
    font.setPointSizeF(UI_FONT_POINT_SIZE)
    app.setFont(font)


def mono_font(point_size: float) -> QFont:
    """等寬字型；關閉連字，`<=` 才不會被畫成 ≤。"""
    font = QFont()
    font.setFamilies([MONO_FONT_FAMILY, CJK_FONT_FAMILY])
    font.setStyleHint(QFont.StyleHint.Monospace)
    font.setPointSizeF(point_size)
    font.setFeature(QFont.Tag("calt"), 0)
    return font


def _system_is_dark() -> bool:
    return QApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark


def apply_theme(app: QApplication, theme: str) -> None:
    """套用 System／Light／Dark。System 依 Windows 的深淺色設定選擇同一套配色。"""
    # 一併通知 Qt，標題列與系統對話框才會跟著變；選 System 時交還給 Windows 決定。
    app.styleHints().setColorScheme(_COLOR_SCHEMES[theme])
    tokens = DARK if theme == "Dark" or (theme == "System" and _system_is_dark()) else LIGHT
    app.setPalette(_palette(tokens))
    stylesheet = build_stylesheet(tokens)
    if app.styleSheet() != stylesheet:
        app.setStyleSheet(stylesheet)


def _palette(tokens: Tokens) -> QPalette:
    role = QPalette.ColorRole
    palette = QPalette()
    for target, color in (
        (role.Window, tokens.bg),
        (role.WindowText, tokens.text),
        (role.Base, tokens.field),
        (role.AlternateBase, tokens.alt),
        (role.Text, tokens.text),
        (role.PlaceholderText, tokens.hint),
        (role.Button, tokens.card),
        (role.ButtonText, tokens.text),
        (role.ToolTipBase, tokens.card),
        (role.ToolTipText, tokens.text),
        (role.Mid, tokens.border),
        (role.Dark, tokens.muted),
        (role.Highlight, tokens.accent),
        (role.HighlightedText, tokens.on_accent),
        (role.Link, tokens.focus),
    ):
        palette.setColor(target, QColor(color))
    for target in (role.WindowText, role.Text, role.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, target, QColor(tokens.disabled))
    return palette


def _current_tokens() -> Tokens:
    """目前套用中的配色；依 app palette 判斷，新建的元件不必知道使用者選了哪個主題。"""
    return DARK if QApplication.palette().color(QPalette.ColorRole.Window) == QColor(DARK.bg) else LIGHT


def set_role(widget: QWidget, role: str) -> None:
    """設定樣式表用的 `role`（primary／danger／live／error／idle），並立即重畫。"""
    if widget.property("role") == role:
        return
    widget.setProperty("role", role)
    # Qt 不會因為動態屬性改變而重新比對樣式表，要自己觸發。
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def _type_dot(color: str) -> QIcon:
    pixmap = QPixmap(int(TYPE_DOT_SIZE * _DOT_RATIO), int(TYPE_DOT_SIZE * _DOT_RATIO))
    pixmap.setDevicePixelRatio(_DOT_RATIO)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    inset = (TYPE_DOT_SIZE - _DOT_DIAMETER) // 2
    painter.drawEllipse(inset, inset, _DOT_DIAMETER, _DOT_DIAMETER)
    painter.end()
    icon = QIcon()
    # 選取列也用同一張圖，否則 Qt 會自動把選取狀態的圖示染色。
    icon.addPixmap(pixmap, QIcon.Mode.Normal)
    icon.addPixmap(pixmap, QIcon.Mode.Selected)
    return icon


def apply_semantic_colors(root: QWidget) -> None:
    """節點類型圓點與 Hi／Lo／Force 分頁標題的顏色。"""
    tokens = _current_tokens()
    node_list = root.findChild(QListWidget, "nodeList")
    if node_list is not None:
        dots = {kind: _type_dot(getattr(tokens, kind)) for kind in ("output", "input", "internal")}
        for index in range(node_list.count()):
            item = node_list.item(index)
            dot = dots.get(item.data(Qt.ItemDataRole.UserRole + 1))
            if dot is not None:
                item.setIcon(dot)

    for tabs in root.findChildren(QTabWidget):
        if tabs.objectName() in CONDITION_TAB_NAMES:
            color_condition_tabs(tabs)


def color_condition_tabs(tabs: QTabWidget) -> None:
    """Hi／Lo／Force 分頁標題上色；分頁外形由共用樣式表決定。"""
    tokens = _current_tokens()
    colors = {"hi": tokens.hi, "lo": tokens.lo, "force": tokens.force}
    for index in range(tabs.count()):
        color = colors.get(tabs.tabText(index).strip().lower())
        if color is not None:
            tabs.tabBar().setTabTextColor(index, QColor(color))
