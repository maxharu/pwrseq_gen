from __future__ import annotations

import ctypes
from ctypes import wintypes

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QToolButton, QWidget

_HWND_TOPMOST = -1
_HWND_NOTOPMOST = -2
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOACTIVATE = 0x0010
_PIN_GLYPH = "\U0001F4CC"
_PIN_FONTS = ["Segoe UI Emoji", "Apple Color Emoji", "Noto Color Emoji"]
_ICON_SIZE = 18
_RENDER_RATIO = 2.0
_UNPINNED_ANGLE = 45
_UNPINNED_OPACITY = 0.45


def set_native_topmost(hwnd: int, enabled: bool) -> None:
    """以 Win32 SetWindowPos 切換置頂。只改 Z 順序：不改視窗樣式、不隱藏或重建視窗，最大化狀態保留，也不搶焦點。"""
    user32 = ctypes.windll.user32
    user32.SetWindowPos.argtypes = [
        wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT,
    ]
    insert_after = wintypes.HWND(_HWND_TOPMOST if enabled else _HWND_NOTOPMOST)
    user32.SetWindowPos(
        wintypes.HWND(hwnd), insert_after, 0, 0, 0, 0,
        _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE,
    )


def _pin_pixmap(pinned: bool) -> QPixmap:
    """未釘選：斜放且淡化；已釘選：正放且完整顯示（常見的釘選切換樣式）。"""
    pixmap = QPixmap(int(_ICON_SIZE * _RENDER_RATIO), int(_ICON_SIZE * _RENDER_RATIO))
    pixmap.setDevicePixelRatio(_RENDER_RATIO)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    painter.setOpacity(1.0 if pinned else _UNPINNED_OPACITY)
    painter.translate(_ICON_SIZE / 2, _ICON_SIZE / 2)
    if not pinned:
        painter.rotate(_UNPINNED_ANGLE)
    font = QFont()
    font.setFamilies(_PIN_FONTS)
    font.setPixelSize(int(_ICON_SIZE * 0.8))
    painter.setFont(font)
    half = _ICON_SIZE / 2
    painter.drawText(QRectF(-half, -half, _ICON_SIZE, _ICON_SIZE), Qt.AlignmentFlag.AlignCenter, _PIN_GLYPH)
    painter.end()
    return pixmap


class PinButton(QToolButton):
    """視窗右上角的 Always on top 切換鈕：只有圖示，狀態由圖示與按下效果表示。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("alwaysOnTopButton")
        self.setCheckable(True)
        self.setAutoRaise(True)
        self.setToolTip("Always on top")
        self.setAccessibleName("Always on top")
        icon = QIcon()
        icon.addPixmap(_pin_pixmap(False), QIcon.Mode.Normal, QIcon.State.Off)
        icon.addPixmap(_pin_pixmap(True), QIcon.Mode.Normal, QIcon.State.On)
        self.setIcon(icon)
        self.setIconSize(QSize(_ICON_SIZE, _ICON_SIZE))
