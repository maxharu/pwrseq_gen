"""階段F 降階材質化原語（core.vector_lower）。

把維度向量 head 的符號條件（含 slice / take）在具體維度尺寸下，逐元素攤成
只含 Const/Level/Cond/Group/AnyGroup/Not 的具體 CondTree（無 TakeRef）。
元素採 row-major 扁平命名 base[i]（2D：i = row*M + col），與 Verilog bus 幾何一致。
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.cond_ir import AnyGroup, Const, Group, Level, TakeRef
from core.config_models import ConditionConfig, PowerRail, SliceGroup
from core.take_expr import Take
from core.vector_lower import (
    elem_label,
    elem_name,
    materialize_take,
    materialize_tree,
    resolve_elem_condition,
)


def _levels(tree) -> list[str]:
    """收集樹中所有 Level 的名字（深度優先）。"""
    out: list[str] = []

    def walk(t):
        if isinstance(t, Level):
            out.append(t.name)
        elif isinstance(t, Group):
            for i in t.items:
                walk(i)
        elif isinstance(t, AnyGroup):
            for g in t.groups:
                walk(g)
    walk(tree)
    return out


# ---- elem_name ----
def test_elem_name_flat():
    assert elem_name("OUT", 2) == "OUT[2]"
    assert elem_name("OUT", 0) == "OUT[0]"


# ---- elem_label（反扁平顯示：1D 單括號、2D row-major 雙括號）----
def test_elem_label_1d_single_bracket():
    assert elem_label("OUT", 2, ["NR"], {"NR": 4}) == "OUT[2]"


def test_elem_label_2d_unflatten_row_col():
    # NC=2：flat 3 → row=1, col=1
    assert elem_label("BUS", 3, ["NR", "NC"], {"NR": 2, "NC": 2}) == "BUS[1][1]"
    assert elem_label("BUS", 0, ["NR", "NC"], {"NR": 2, "NC": 2}) == "BUS[0][0]"
    assert elem_label("BUS", 2, ["NR", "NC"], {"NR": 2, "NC": 2}) == "BUS[1][0]"


# ---- 1D take 材質化 ----
def test_take_1d_same():
    ref = TakeRef(base="BUS", use="level", ref_ndim=1, row=Take(kind="same"), row_size="NR")
    assert materialize_take(ref, {"NR": 4}, 2, None) == Level("BUS[2]")


def test_take_1d_specific_offset():
    ref = TakeRef(base="BUS", use="level", ref_ndim=1,
                  row=Take(kind="specific", index="gv_row-1"), row_size="NR")
    assert materialize_take(ref, {"NR": 4}, 2, None) == Level("BUS[1]")


def test_take_1d_offset_out_of_range_is_low():
    ref = TakeRef(base="BUS", use="level", ref_ndim=1,
                  row=Take(kind="specific", index="gv_row-1"), row_size="NR")
    assert materialize_take(ref, {"NR": 4}, 0, None) == Const(0)


def test_take_1d_all_with_lower_bound():
    ref = TakeRef(base="BUS", use="level", ref_ndim=1,
                  row=Take(kind="all", op="or", lo=1), row_size="NR")
    got = materialize_take(ref, {"NR": 3}, 0, None)
    assert got == Group("or", (Level("BUS[1]"), Level("BUS[2]")))


# ---- 2D take 材質化（row-major 扁平 i = row*M + col）----
def test_take_2d_rowoff_allcol_or_lower_bound():
    ref = TakeRef(base="BUS", use="level", ref_ndim=2,
                  row=Take(kind="specific", index="gv_row"),
                  col=Take(kind="all", op="or", lo=1),
                  row_size="NR", col_size="NC")
    got = materialize_take(ref, {"NR": 2, "NC": 3}, 1, 0)
    # base_row=1, col in 1..2 → flat 1*3+1=4, 1*3+2=5
    assert got == Group("or", (Level("BUS[4]"), Level("BUS[5]")))


def test_take_2d_specific_col():
    ref = TakeRef(base="BUS", use="level", ref_ndim=2,
                  row=Take(kind="specific", index="gv_row"),
                  col=Take(kind="specific", index="0"),
                  row_size="NR", col_size="NC")
    got = materialize_take(ref, {"NR": 2, "NC": 3}, 1, 0)
    assert got == Level("BUS[3]")  # 1*3 + 0


def test_take_2d_all_all_same_op():
    ref = TakeRef(base="BUS", use="level", ref_ndim=2,
                  row=Take(kind="all", op="or"), col=Take(kind="all", op="or"),
                  row_size="NR", col_size="NC")
    got = materialize_take(ref, {"NR": 2, "NC": 2}, 0, 0)
    assert got == Group("or", (Level("BUS[0]"), Level("BUS[1]"),
                               Level("BUS[2]"), Level("BUS[3]")))


# ---- materialize_tree：替換樹內的 TakeRef 葉 ----
def test_materialize_tree_replaces_takeref_in_group():
    ref = TakeRef(base="BUS", use="level", ref_ndim=1,
                  row=Take(kind="same"), row_size="NR")
    tree = AnyGroup((Group("and", (ref, Level("EN"))),))
    got = materialize_tree(tree, {"NR": 4}, 3, None)
    assert got == AnyGroup((Group("and", (Level("BUS[3]"), Level("EN"))),))


# ---- slice 逐 index 解析 ----
def _sliced_head() -> PowerRail:
    """1D 維度 output head：row0 → Hi 依 A；else → Hi 依 B。"""
    return PowerRail(
        name="OUT[0]", seq_type="output", group_base="OUT", bit_index=0,
        dim_params=["NR"], width_expr="NR",
        depends_on_hi_groups=[["B"]],
        slices=[SliceGroup(rows=[0], axis="row",
                           cond=ConditionConfig(depends_on_hi_groups=[["A"]]))],
    )


def test_resolve_elem_condition_slice_hits_branch_at_index_0():
    head = _sliced_head()
    tree = resolve_elem_condition(head, "hi", {}, {"NR": 3}, 0, None)
    assert _levels(tree) == ["A"]


def test_resolve_elem_condition_slice_falls_to_else():
    head = _sliced_head()
    tree = resolve_elem_condition(head, "hi", {}, {"NR": 3}, 1, None)
    assert _levels(tree) == ["B"]
