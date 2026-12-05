"""Compatibility exports for GUI widgets; implementations live in focused modules."""

from gui.widgets_common import DragGhost, StatusBar, Tooltip
from gui.widgets_condition import (
    VEC_MODE_ALL as VEC_MODE_ALL,
)
from gui.widgets_condition import (
    VEC_MODE_ANY as VEC_MODE_ANY,
)
from gui.widgets_condition import (
    VEC_MODE_PICK as VEC_MODE_PICK,
)
from gui.widgets_condition import (
    VEC_MODE_SAME as VEC_MODE_SAME,
)
from gui.widgets_condition import (
    VEC_MODES as VEC_MODES,
)
from gui.widgets_condition import (
    CondSectionFrame,
)
from gui.widgets_editor import (
    COND_TAB as COND_TAB,
)
from gui.widgets_editor import (
    DECL_TAB as DECL_TAB,
)
from gui.widgets_editor import (
    RailEditorFrame,
)
from gui.widgets_input_wave import InputWaveCondFrame, InputWaveSidePanel
from gui.widgets_rail_card import CollapsibleRailFrame

__all__ = [
    "CondSectionFrame", "InputWaveSidePanel", "InputWaveCondFrame",
    "RailEditorFrame", "CollapsibleRailFrame",
    "Tooltip", "DragGhost", "StatusBar",
]
