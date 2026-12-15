from __future__ import annotations

from PySide6.QtWidgets import QSpinBox, QWidget


def two_digit_spin_width(parent: QWidget, prefix: str = "") -> int:
    # 讓 Qt 依目前字型與樣式量測兩位數（含箭頭與框線）的自然寬度；
    # 只用於設定固定寬度，呼叫端的數值範圍不因此收窄。
    probe = QSpinBox(parent)
    probe.setPrefix(prefix)
    probe.setRange(1, 99)
    width = probe.sizeHint().width()
    probe.deleteLater()
    return width
