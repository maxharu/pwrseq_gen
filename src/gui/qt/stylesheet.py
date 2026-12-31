"""整個 app 共用的 Qt 樣式表（顏色取自 `theme.Tokens`）。

不寫 `QWidget { background: … }` 這種通用規則：依賴列的交替底色靠 palette，會被它蓋掉。
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from core.paths import gui_assets_dir

if TYPE_CHECKING:
    from gui.qt.theme import Tokens


def _icon(name: str) -> str:
    return f'url("{(gui_assets_dir() / "icons" / name).as_posix()}")'


def build_stylesheet(t: Tokens) -> str:
    chevron_down = _icon(f"chevron-down-{t.name}.svg")
    chevron_up = _icon(f"chevron-up-{t.name}.svg")
    check = _icon("check.svg")
    minus = _icon("minus.svg")
    menu_check = _icon(f"menu-check-{t.name}.svg")
    return f"""
/* Windows 對這些元件另外指定系統字型，不會跟著 QApplication.setFont 改變。 */
QMenuBar, QMenu, QMessageBox, QMessageBox QLabel, QStatusBar, QStatusBar QLabel, QToolTip, QDockWidget {{
    font-family: "Fira Sans", "Microsoft JhengHei UI"; font-size: 9.5pt;
}}
QMenuBar, QToolBar, QStatusBar {{ background: {t.card}; color: {t.text}; border: none; }}
QMenuBar {{ border-bottom: 1px solid {t.border}; }}
QToolBar {{ border-bottom: 1px solid {t.border}; padding: 2px 8px; }}
QStatusBar {{ border-top: 1px solid {t.border}; }}
QStatusBar::item {{ border: none; }}
QMenuBar::item {{ padding: 5px 10px; background: transparent; border-radius: 4px; }}
QMenuBar::item:selected {{ background: {t.hover}; }}
QMenu {{ background: {t.card}; color: {t.text}; border: 1px solid {t.border}; padding: 4px; }}
QMenu::item {{ padding: 5px 28px 5px 28px; border-radius: 4px; }}
QMenu::item:selected {{ background: {t.hover}; }}
QMenu::item:disabled {{ color: {t.disabled}; }}
QMenu::separator {{ height: 1px; background: {t.border}; margin: 4px 8px; }}
QMenu::indicator {{ width: 14px; height: 14px; left: 8px; }}
QMenu::indicator:checked {{ image: {menu_check}; }}
QToolTip {{ background: {t.card}; color: {t.text}; border: 1px solid {t.border}; padding: 4px 6px; }}

QLabel#panelHeading {{ font-family: "IBM Plex Mono", "Microsoft JhengHei UI"; font-size: 12pt; font-weight: 600; }}
QGroupBox {{
    background: {t.card}; border: 1px solid {t.border}; border-radius: 8px;
    margin-top: 22px; font-weight: 600;
}}
QGroupBox::title {{ subcontrol-origin: margin; left: 4px; color: {t.muted}; }}
QGroupBox::title:disabled {{ color: {t.disabled}; }}

QLineEdit, QComboBox, QSpinBox {{
    background: {t.field}; color: {t.text}; border: 1px solid {t.border}; border-radius: 6px;
    padding: 2px 6px; min-height: 20px;
    selection-background-color: {t.accent}; selection-color: {t.on_accent};
}}
QLineEdit {{ placeholder-text-color: {t.hint}; }}
QLineEdit:hover, QComboBox:hover, QSpinBox:hover {{ border-color: {t.hint}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{ border-color: {t.focus}; }}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {{ background: {t.bg}; color: {t.disabled}; border-color: {t.border}; }}
QComboBox QLineEdit {{ border: none; border-radius: 0; padding: 0; background: transparent; }}
/* 0：清單往下展開。Fusion 預設會像選單一樣蓋在欄位上，與改版前的操作方式不同。 */
QComboBox {{ combobox-popup: 0; }}
QComboBox::drop-down {{ border: none; width: 20px; }}
QComboBox::down-arrow {{ image: {chevron_down}; width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{
    background: {t.card}; color: {t.text}; border: 1px solid {t.border}; outline: none;
    selection-background-color: {t.soft}; selection-color: {t.text};
}}
QComboBox QAbstractItemView::item {{ min-height: 24px; padding: 0 6px; }}
QComboBox QAbstractItemView::item:selected {{ background: {t.soft}; color: {t.text}; }}
QSpinBox {{ padding: 0px 0px 0px 6px; }}
QSpinBox::up-button, QSpinBox::down-button {{ border: none; width: 16px; background: transparent; }}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {{ background: {t.hover}; }}
QSpinBox::up-arrow {{ image: {chevron_up}; width: 10px; height: 10px; }}
QSpinBox::down-arrow {{ image: {chevron_down}; width: 10px; height: 10px; }}

QPushButton {{
    background: {t.card}; color: {t.text}; border: 1px solid {t.border}; border-radius: 6px;
    padding: 2px 12px; min-height: 20px;
}}
QPushButton:hover {{ background: {t.hover}; }}
QPushButton:pressed {{ background: {t.pressed}; }}
QPushButton:default, QPushButton:focus {{ border-color: {t.focus}; }}
QPushButton[role="primary"] {{
    background: {t.accent}; color: {t.on_accent}; border-color: {t.accent}; font-weight: 600;
}}
QPushButton[role="primary"]:hover, QPushButton[role="primary"]:pressed {{ background: {t.accent_hover}; }}
QPushButton[role="primary"]:focus {{ border-color: {t.text}; }}
QPushButton[role="danger"] {{ color: {t.danger}; }}
QPushButton[role="danger"]:hover, QPushButton[role="danger"]:pressed {{
    background: {t.danger_soft}; border-color: {t.danger};
}}
QPushButton:disabled, QPushButton[role="primary"]:disabled, QPushButton[role="danger"]:disabled {{
    background: {t.bg}; color: {t.disabled}; border-color: {t.border};
}}
QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 4px; padding: 2px; }}
QToolButton:hover {{ background: {t.hover}; }}
QToolButton:checked {{ background: {t.soft}; }}
QToolButton:focus {{ border-color: {t.focus}; }}

QCheckBox, QRadioButton {{ spacing: 6px; }}
QCheckBox::indicator, QRadioButton::indicator {{
    width: 14px; height: 14px; border: 1px solid {t.hint}; background: {t.field};
}}
QCheckBox::indicator {{ border-radius: 4px; }}
QRadioButton::indicator {{ border-radius: 8px; }}
QCheckBox::indicator:hover, QRadioButton::indicator:hover,
QCheckBox::indicator:focus, QRadioButton::indicator:focus {{ border-color: {t.focus}; }}
QCheckBox::indicator:checked {{ background: {t.accent}; border-color: {t.accent}; image: {check}; }}
QCheckBox::indicator:indeterminate {{ background: {t.accent}; border-color: {t.accent}; image: {minus}; }}
QRadioButton::indicator:checked {{ width: 6px; height: 6px; border: 5px solid {t.accent}; background: {t.on_accent}; }}
QCheckBox:focus, QRadioButton:focus {{ color: {t.focus}; }}
QCheckBox:disabled, QRadioButton:disabled {{ color: {t.disabled}; }}
QCheckBox::indicator:disabled {{ border-color: {t.border}; background: {t.bg}; }}
QCheckBox::indicator:checked:disabled, QCheckBox::indicator:indeterminate:disabled {{
    background: {t.disabled}; border-color: {t.disabled};
}}
QRadioButton::indicator:disabled {{ border-color: {t.border}; }}

QListWidget, QPlainTextEdit {{
    background: {t.field}; color: {t.text}; border: 1px solid {t.border}; border-radius: 6px; outline: none;
    selection-background-color: {t.accent}; selection-color: {t.on_accent};
}}
QListWidget:focus, QPlainTextEdit:focus {{ border-color: {t.focus}; }}
QListWidget::item {{ padding: 4px 4px; border-left: 3px solid transparent; color: {t.text}; }}
QListWidget::item:hover {{ background: {t.hover}; }}
QListWidget::item:selected {{ background: {t.soft}; color: {t.text}; border-left-color: {t.focus}; }}
QListWidget::item:disabled {{ color: {t.disabled}; }}

/* 資料夾式分頁：選中的分頁與面板同色、接成一體；未選中的較矮、底色較暗。文字色由 setTabTextColor 決定。 */
QTabWidget::pane {{ border: 1px solid {t.border}; background: {t.bg}; top: -1px; }}
QTabBar::tab {{
    background: {t.tab}; border: 1px solid {t.border}; border-bottom: none;
    border-top-left-radius: 6px; border-top-right-radius: 6px; padding: 4px 12px; margin-top: 5px;
}}
QTabBar::tab:hover {{ background: {t.hover}; }}
QTabBar::tab:selected {{ background: {t.bg}; margin-top: 0px; margin-bottom: -1px; }}

QLabel[role] {{ border-radius: 8px; padding: 2px 8px; }}
QLabel[role="live"] {{ background: {t.soft}; color: {t.text}; }}
QLabel[role="error"] {{ background: {t.danger_soft}; color: {t.danger}; }}
QLabel[role="idle"] {{ color: {t.muted}; }}

/* 時序圖是黑線、透明底，和匯出檔一樣墊白底，深色主題下才看得到波形。 */
QLabel#previewImage {{ background: #FFFFFF; color: #0F172A; }}

QSplitter::handle {{ background: transparent; }}
QSplitter::handle:hover {{ background: {t.border}; }}
QDockWidget::title {{ background: {t.card}; border-top: 1px solid {t.border}; padding: 5px 8px; }}
QScrollBar:vertical {{ width: 10px; background: transparent; margin: 0; }}
QScrollBar:horizontal {{ height: 10px; background: transparent; margin: 0; }}
QScrollBar::handle {{ background: {t.pressed}; border-radius: 4px; margin: 1px; }}
QScrollBar::handle:vertical {{ min-height: 24px; }}
QScrollBar::handle:horizontal {{ min-width: 24px; }}
QScrollBar::handle:hover {{ background: {t.hint}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QAbstractScrollArea::corner {{ background: transparent; }}
"""
