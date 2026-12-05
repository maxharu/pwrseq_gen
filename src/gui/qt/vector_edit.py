from __future__ import annotations

import copy
import re
from collections.abc import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QCheckBox, QWidget

from core.config_models import PowerRail

_INDEXED_NAME = re.compile(r"^(?P<base>.+)\[(?P<index>\d+)\]$")


class LinkedBitCheckBox(QCheckBox):
    shiftClicked = Signal()

    def __init__(self, text: str, parent: QWidget | None = None):
        super().__init__(text, parent)
        self._shift_click = False

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._shift_click = (
            event.button() == Qt.MouseButton.LeftButton
            and bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        )
        if self._shift_click:
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._shift_click:
            self._shift_click = False
            if event.button() == Qt.MouseButton.LeftButton:
                self.shiftClicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)


def _reindex_name(
    name: str,
    source_index: int,
    target_index: int,
    rails: Sequence[PowerRail],
) -> str:
    match = _INDEXED_NAME.fullmatch(name)
    if match is None or int(match.group("index")) != source_index:
        return name
    base = match.group("base")
    if not any(rail.group_base == base for rail in rails):
        return name
    return f"{base}[{target_index}]"


def copy_input_timing(
    source: PowerRail,
    target: PowerRail,
    source_index: int,
    target_index: int,
    rails: Sequence[PowerRail],
) -> None:
    """Copy simulation timing fields, reindexing same-index vector references."""
    for side in ("hi", "lo"):
        for field in (
            "mode",
            "wave",
            "inv_groups",
            "use_groups",
            "take_groups",
            "group_inv",
            "intra_op",
        ):
            name = f"{side}_{field}"
            setattr(target, name, copy.deepcopy(getattr(source, name)))
        groups = getattr(source, f"{side}_groups")
        setattr(
            target,
            f"{side}_groups",
            [
                [
                    _reindex_name(name, source_index, target_index, rails)
                    for name in group
                ]
                for group in groups
            ],
        )


def copy_output_conditions(
    source: PowerRail,
    target: PowerRail,
    source_index: int,
    target_index: int,
    rails: Sequence[PowerRail],
) -> None:
    """Copy condition data, reindexing same-index vector dependencies."""
    target.cond = copy.deepcopy(source.cond)
    for kind in ("hi", "lo", "force"):
        flat_name = f"depends_on_{kind}"
        setattr(
            target,
            flat_name,
            [
                _reindex_name(name, source_index, target_index, rails)
                for name in getattr(source, flat_name)
            ],
        )
        groups_name = f"{flat_name}_groups"
        setattr(
            target,
            groups_name,
            [
                [
                    _reindex_name(name, source_index, target_index, rails)
                    for name in group
                ]
                for group in getattr(source, groups_name)
            ],
        )
        for suffix in ("inv", "use"):
            field = f"{flat_name}_{suffix}"
            values = getattr(source, field)
            setattr(
                target,
                field,
                {
                    _reindex_name(name, source_index, target_index, rails): value
                    for name, value in values.items()
                },
            )
        for suffix in (
            "inv_groups",
            "use_groups",
            "take_groups",
            "group_inv",
            "intra_op",
        ):
            field = f"{flat_name}_{suffix}"
            setattr(target, field, copy.deepcopy(getattr(source, field)))
    target.depends_on = list(target.depends_on_hi)
