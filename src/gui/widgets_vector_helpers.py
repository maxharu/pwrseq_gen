from core.config_models import PowerRail


class _VecDepHelper:
    """注入 CondSectionFrame 的 vector 相依展開器。

    由 RailEditorFrame 建立（唯一知道 vector 結構／目前 active bit 的地方）。CondSectionFrame
    只透過這三個方法與 vector 互動，不自行理解群組結構。"""

    def __init__(self, width_of, owner_is_vector, expand,
                 owner_ndim=None, dep_ndim=None):
        self.width_of = width_of              # (sel) -> int | None
        self.owner_is_vector = owner_is_vector  # () -> bool
        self.expand = expand                  # (sel, mode, bit) -> (names, group_op, take)
        self.owner_ndim = owner_ndim or (lambda: 0)         # () -> int：owner 維度數
        self.dep_ndim = dep_ndim or (lambda _name: 0)       # (name) -> int：dep 維度數

def _node_base_of(rails: list[PowerRail]) -> tuple[str, bool]:
    """(base 名, 是否 vector)；vector 取 group_base，scalar 取節點名。"""
    head = rails[0]
    if head.group_base is not None:
        return head.group_base, True
    return head.name, False
