"""GUI 外觀契約：配色對比、字型、主題切換，以及不因換外觀而改變的操作方式。"""
import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import pytest
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QColor, QFont, QFontInfo, QFontMetricsF, QPalette, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QLabel,
    QMessageBox,
    QPushButton,
    QStyle,
    QStyleOptionComboBox,
)

from core.config_models import PowerRail, PowerSeqConfig
from core.paths import gui_assets_dir
from gui.qt import theme as theme_module
from gui.qt.main_window import QtMainWindow
from gui.qt.theme import DARK, LIGHT, install_app_style
from gui.settings import GuiSettings, RecentFiles


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    install_app_style(app)
    yield app


@pytest.fixture
def window(qapp, tmp_path):
    base = str(tmp_path / "settings")
    widget = QtMainWindow(recent=RecentFiles(base_dir=base), gui_settings=GuiSettings(base_dir=base))
    widget._session.config = PowerSeqConfig(
        rails=[
            PowerRail("OUT", seq_type="output", depends_on_hi=["IN"]),
            PowerRail("IN", seq_type="input"),
            PowerRail("WIRE", seq_type="internal", depends_on_hi=["IN"]),
        ]
    )
    widget._refresh_nodes(0)
    yield widget
    widget.theme_selector.setCurrentText("System")
    widget._session.set_saved_point(widget.config)
    widget.close()
    widget.deleteLater()
    # 沒有事件迴圈時 deleteLater 不會執行；殘留的視窗會跟著重套樣式表，拖慢後面每個測試。
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _luminance(color):
    channels = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(first, second):
    high, low = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


# (文字, 會出現在哪些底色上)
_TEXT_ON = (
    ("text", ("bg", "card", "field", "alt", "hover", "pressed", "tab", "soft")),
    ("muted", ("bg", "card")),
    ("hint", ("field",)),
    ("on_accent", ("accent", "accent_hover")),
    ("danger", ("card", "field", "alt", "danger_soft")),
    ("hi", ("bg", "tab", "hover")),
    ("lo", ("bg", "tab", "hover")),
    ("force", ("bg", "tab", "hover")),
)


@pytest.mark.parametrize("tokens", [LIGHT, DARK], ids=["light", "dark"])
def test_text_contrast_meets_wcag_aa(tokens):
    low = [
        (text, surface, round(_contrast(getattr(tokens, text), getattr(tokens, surface)), 2))
        for text, surfaces in _TEXT_ON
        for surface in surfaces
        if _contrast(getattr(tokens, text), getattr(tokens, surface)) < 4.5
    ]
    assert low == []


@pytest.mark.parametrize("tokens", [LIGHT, DARK], ids=["light", "dark"])
def test_graphics_contrast_is_at_least_three(tokens):
    """焦點框、節點類型圓點與停用文字不是一般內文，門檻為 3:1。"""
    low = [
        (name, surface, round(_contrast(getattr(tokens, name), getattr(tokens, surface)), 2))
        for name in ("focus", "output", "input", "internal", "disabled")
        for surface in ("field", "card")
        if _contrast(getattr(tokens, name), getattr(tokens, surface)) < 3
    ]
    assert low == []


def test_bundled_fonts_are_loaded_and_used(window):
    assert QFontInfo(QApplication.font()).family() == "Fira Sans"
    assert QFontInfo(window.node_list.font()).family() == "IBM Plex Mono"
    assert QFontInfo(window.preview.code_view.font()).family() == "IBM Plex Mono"


def test_menus_and_dialogs_use_the_same_font(window):
    """Windows 對選單與對話框另外指定系統字型，要確認它們也換成新字型。"""
    box = QMessageBox(window)
    box.setText("Save changes?")
    label = box.findChild(QLabel, "qt_msgbox_label")
    for widget in (window.menuBar(), window.recent_menu, window._status_label, box, label):
        widget.ensurePolished()
        assert QFontInfo(widget.font()).family() == "Fira Sans", widget
    box.deleteLater()


def test_timing_diagram_has_a_white_page_in_dark_theme(window):
    """時序圖是黑線、透明底；深色主題下沒有白底就看不到波形。"""
    window.theme_selector.setCurrentText("Dark")
    preview = window.preview
    preview.language_selector.setCurrentText("Schemdraw")
    preview._source_image = QPixmap(40, 40)
    preview._source_image.fill(Qt.GlobalColor.transparent)
    preview._refresh_image()
    assert preview.image_label.grab().toImage().pixelColor(20, 20) == QColor("#ffffff")


def test_chinese_text_has_a_fallback_font(qapp):
    assert "Microsoft JhengHei UI" in QApplication.font().families()


@pytest.mark.parametrize("size", ["9", "14"])
def test_preview_never_draws_ligatures(window, size):
    """程式碼的 `<=` 必須照原樣顯示，不能連成 ≤；切換字級後也一樣。"""
    window.preview.font_selector.setCurrentText(size)
    font = window.preview.code_view.font()
    assert font.isFeatureSet(QFont.Tag("calt"))
    assert font.featureValue(QFont.Tag("calt")) == 0
    metrics = QFontMetricsF(font)
    for text in ("<=", "fi", "fl", "!="):
        assert metrics.horizontalAdvance(text) == pytest.approx(2 * metrics.horizontalAdvance("x")), text


def test_every_font_ships_with_its_licence():
    fonts = gui_assets_dir() / "fonts"
    assert {path.name for path in fonts.glob("*.ttf")} == {
        "IBMPlexMono-Regular.ttf",
        "IBMPlexMono-SemiBold.ttf",
        "FiraSans-Regular.ttf",
        "FiraSans-Medium.ttf",
        "FiraSans-SemiBold.ttf",
    }
    for name in ("IBMPlexMono-OFL.txt", "FiraSans-OFL.txt"):
        assert "SIL OPEN FONT LICENSE" in (fonts / name).read_text(encoding="utf-8")


def _icon_color(item):
    image = item.icon().pixmap(16, 16).toImage()
    return image.pixelColor(image.width() // 2, image.height() // 2).name()


@pytest.mark.parametrize("theme, tokens", [("Light", LIGHT), ("Dark", DARK)])
def test_node_type_is_a_coloured_dot_and_the_name_uses_normal_text(window, theme, tokens):
    window.theme_selector.setCurrentText(theme)
    items = [window.node_list.item(i) for i in range(3)]
    assert [_icon_color(item) for item in items] == [
        tokens.output.lower(),
        tokens.input.lower(),
        tokens.internal.lower(),
    ]
    assert all(item.foreground().style() == Qt.BrushStyle.NoBrush for item in items)
    assert window.node_list.palette().color(QPalette.ColorRole.Text) == QColor(tokens.text)


def test_dot_follows_a_type_change(window):
    window.theme_selector.setCurrentText("Light")
    window.type_selector.setCurrentIndex(window.type_selector.findData("internal"))
    assert _icon_color(window.node_list.item(0)) == LIGHT.internal.lower()


def test_node_rows_stay_compact(window):
    """改版前（windows11 樣式、9pt）每列 30 px；新字型不可讓清單少看到節點。"""
    assert window.node_list.sizeHintForRow(0) <= 30


def test_button_roles(window):
    window.node_tabs.setCurrentIndex(1)
    assert window.add_node_button.property("role") == "primary"
    for button in window.findChildren(QPushButton):
        is_delete = button.text().startswith("Delete")
        assert (button.property("role") == "danger") == is_delete, button.text()


def test_delete_button_turns_red_on_screen(window):
    """role 屬性要真的影響畫面，不只是設了屬性。"""
    window.theme_selector.setCurrentText("Light")
    window.show()
    QApplication.processEvents()
    for button, expected in (
        (window.add_node_button, QColor(LIGHT.accent)),
        (window.delete_node_button, QColor(LIGHT.card)),
    ):
        image = button.grab().toImage()
        assert image.pixelColor(12, image.height() // 2) == expected


@pytest.mark.parametrize(
    "status, role",
    [
        ("live", "live"),
        ("live · 3 nodes, Hi arrows, 2 arrows", "live"),
        ("2 validation error(s)", "error"),
    ],
)
def test_preview_status_pill(window, status, role):
    preview = window.preview
    preview._render_succeeded(preview._generation, "Verilog", "x", status)
    assert preview.status_label.text() == status
    assert preview.status_label.property("role") == role


def test_preview_status_pill_on_failure_and_while_waiting(window):
    preview = window.preview
    preview._render_failed(preview._generation, "Verilog", "boom")
    assert (preview.status_label.text(), preview.status_label.property("role")) == ("error", "error")
    preview.schedule_preview()
    assert (preview.status_label.text(), preview.status_label.property("role")) == ("waiting...", "idle")


def test_preview_status_pill_changes_colour_on_screen(window):
    window.theme_selector.setCurrentText("Light")
    window.show()
    preview = window.preview
    for show, expected in (
        (lambda: preview._render_succeeded(preview._generation, "Verilog", "x", "live"), LIGHT.soft),
        (lambda: preview._render_failed(preview._generation, "Verilog", "boom"), LIGHT.danger_soft),
    ):
        show()
        QApplication.processEvents()
        image = preview.status_label.grab().toImage()
        assert image.pixelColor(4, image.height() // 2) == QColor(expected)


def test_system_theme_follows_windows_even_while_running(window, monkeypatch):
    dark = False
    monkeypatch.setattr(theme_module, "_system_is_dark", lambda: dark)
    app = QApplication.instance()
    window.theme_selector.setCurrentText("Dark")
    window.theme_selector.setCurrentText("System")
    assert app.palette().color(QPalette.ColorRole.Window) == QColor(LIGHT.bg)

    dark = True  # 執行中把 Windows 切成深色
    app.styleHints().colorSchemeChanged.emit(Qt.ColorScheme.Dark)
    assert app.palette().color(QPalette.ColorRole.Window) == QColor(DARK.bg)
    assert window._gui_settings.get_theme() == "System"

    window.theme_selector.setCurrentText("Light")  # 明確選了主題就不跟著 Windows 變
    app.styleHints().colorSchemeChanged.emit(Qt.ColorScheme.Dark)
    assert app.palette().color(QPalette.ColorRole.Window) == QColor(LIGHT.bg)


def test_combo_list_still_drops_down_below_the_field(window):
    """Fusion 預設把清單蓋在欄位上（像選單）；操作方式不變，維持往下展開。"""
    combos = window.findChildren(QComboBox)
    assert combos
    for combo in combos:
        option = QStyleOptionComboBox()
        combo.initStyleOption(option)
        assert not combo.style().styleHint(QStyle.StyleHint.SH_ComboBox_Popup, option, combo)


def test_controls_are_not_clipped_at_the_minimum_window_size(window):
    window.resize(window.minimumSize())
    window.show()
    for index in range(window.node_tabs.count()):
        window.node_tabs.setCurrentIndex(index)
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QApplication.processEvents()
        for widget in (*window.findChildren(QPushButton), *window.findChildren(QComboBox)):
            if widget.isVisible():
                needed = widget.minimumSizeHint().height()
                assert widget.height() >= needed, (widget.objectName(), widget.height(), needed)
    assert window.size() == window.minimumSize()
    assert window.pin_button.mapTo(window, QPoint(0, 0)).x() < window.width()
