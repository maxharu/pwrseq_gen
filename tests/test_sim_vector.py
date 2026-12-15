"""階段F 模擬器：維度向量 output 的逐元素模擬（slice + take 材質化）。

降階後每個元素 base[i] 都是獨立 FSM，各套自己命中的分支／take 索引，
所以同一條向量的不同 index 可呈現不同波形（＝使用者要的「看到全部」）。
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.config_models import (
    ConditionConfig,
    Parameter,
    PowerRail,
    PowerSeqConfig,
    SliceGroup,
)
from core.constants import DEP_HIGH, DEP_LOW
from core.naming import internal_sig
from timing.schemdraw_export import (
    generate_schemdraw_doc,
    schemdraw_edges_forward_in_time,
)
from timing.timing_sim import default_scenario_for_config, simulate


def _run(config: PowerSeqConfig):
    return simulate(config, default_scenario_for_config(config))


def test_slice_makes_elements_differ():
    """1D 向量 OUT(NR=3)：row0 的 Hi=HIGH，其餘 else Hi=LOW → 只有 OUT[0] 拉高。"""
    head = PowerRail(
        "OUT[0]", "output", group_base="OUT", bit_index=0,
        dim_params=["NR"], width_expr="NR",
        depends_on_hi_groups=[[DEP_LOW]],
        slices=[SliceGroup(rows=[0], axis="row",
                           cond=ConditionConfig(depends_on_hi_groups=[[DEP_HIGH]]))],
    )
    rails = [head]
    for i in (1, 2):
        rails.append(PowerRail(f"OUT[{i}]", "output", group_base="OUT", bit_index=i,
                               dim_params=["NR"], width_expr="NR"))
    config = PowerSeqConfig(module_name="M", rails=rails,
                            parameters=[Parameter("NR", 3)], dimensions=["NR"])
    res = _run(config)
    assert max(res.output_values[internal_sig("OUT[0]")]) == 1
    assert max(res.output_values[internal_sig("OUT[1]")]) == 0
    assert max(res.output_values[internal_sig("OUT[2]")]) == 0


def _vec_1d_config():
    head = PowerRail("OUT[0]", "output", group_base="OUT", bit_index=0,
                     dim_params=["NR"], width_expr="NR",
                     depends_on_hi_groups=[[DEP_HIGH]])
    rails = [head,
             PowerRail("OUT[1]", "output", group_base="OUT", bit_index=1,
                       dim_params=["NR"], width_expr="NR")]
    return PowerSeqConfig(module_name="M", rails=rails,
                          parameters=[Parameter("NR", 2)], dimensions=["NR"])


def _vec_2d_config():
    head = PowerRail("OUT[0]", "output", group_base="OUT", bit_index=0,
                     dim_params=["NR", "NC"], width_expr="NR*NC",
                     depends_on_hi_groups=[[DEP_HIGH]])
    rails = [head]
    for i in (1, 2, 3):
        rails.append(PowerRail(f"OUT[{i}]", "output", group_base="OUT", bit_index=i,
                               dim_params=["NR", "NC"], width_expr="NR*NC"))
    return PowerSeqConfig(module_name="M", rails=rails,
                          parameters=[Parameter("NR", 2), Parameter("NC", 2)],
                          dimensions=["NR", "NC"])


def _vec_reduce_config(op: str):
    """1D OUT(NR)：OUT.hi = <op>-reduce(BUS 整條, use=level)，鎖 Draw.io 歸約記法 |/&BUS[N-1:0]。"""
    bus_head = PowerRail("BUS[0]", "output", group_base="BUS", bit_index=0,
                         dim_params=["NR"], width_expr="NR", depends_on_hi_groups=[[DEP_HIGH]])
    bus = [bus_head] + [PowerRail(f"BUS[{i}]", "output", group_base="BUS", bit_index=i,
                                  dim_params=["NR"], width_expr="NR") for i in (1, 2, 3)]
    out_head = PowerRail(
        "OUT[0]", "output", group_base="OUT", bit_index=0,
        dim_params=["NR"], width_expr="NR",
        depends_on_hi_groups=[["BUS[0]"]],
        depends_on_hi_use_groups=[["level"]],
        depends_on_hi_take_groups=[[{"row": {"kind": "all", "op": op, "lower": 0}}]],
    )
    out = [out_head] + [PowerRail(f"OUT[{i}]", "output", group_base="OUT", bit_index=i,
                                  dim_params=["NR"], width_expr="NR") for i in (1, 2, 3)]
    return PowerSeqConfig(module_name="M", rails=bus + out,
                          parameters=[Parameter("NR", 4)], dimensions=["NR"])


def test_drawio_1d_all_reduction_bus_notation():
    """Draw.io：收合後 1D 整條 OR 歸約以單一符號標籤 |BUS[NR-1:0] 呈現（符號 size，不再具體 [3:0]）。"""
    from drawio import generate_drawio
    assert "|BUS[NR-1:0]" in generate_drawio(_vec_reduce_config("or"))


def test_schemdraw_display_name_1d_single_bracket():
    """1D 向量元素顯示名：保留 o 前綴、0-based 單中括號 oOUT[i]。"""
    doc = generate_schemdraw_doc(_vec_1d_config())
    names = [s["name"] for s in doc["signal"]]
    assert "oOUT[0]" in names
    assert "oOUT[1]" in names
    assert schemdraw_edges_forward_in_time(doc) == []


def test_schemdraw_display_name_2d_unflattens_row_col():
    """2D 向量元素顯示名：反扁平成 oOUT[row][col]（row-major、0-based）。"""
    doc = generate_schemdraw_doc(_vec_2d_config())
    names = [s["name"] for s in doc["signal"]]
    assert "oOUT[0][0]" in names
    assert "oOUT[0][1]" in names
    assert "oOUT[1][0]" in names
    assert "oOUT[1][1]" in names
    assert schemdraw_edges_forward_in_time(doc) == []


def test_take_same_indexes_each_element():
    """OUT[i].Hi = BUS[i]（same take）：BUS[0] 高、BUS[1] 低 → OUT[0] 高、OUT[1] 低。"""
    bus_head = PowerRail(
        "BUS[0]", "output", group_base="BUS", bit_index=0,
        dim_params=["NB"], width_expr="NB",
        depends_on_hi_groups=[[DEP_LOW]],
        slices=[SliceGroup(rows=[0], axis="row",
                           cond=ConditionConfig(depends_on_hi_groups=[[DEP_HIGH]]))],
    )
    bus1 = PowerRail("BUS[1]", "output", group_base="BUS", bit_index=1,
                     dim_params=["NB"], width_expr="NB")
    out_head = PowerRail(
        "OUT[0]", "output", group_base="OUT", bit_index=0,
        dim_params=["NB"], width_expr="NB",
        depends_on_hi_groups=[["BUS[0]"]],
        depends_on_hi_use_groups=[["level"]],
        depends_on_hi_take_groups=[[{"row": {"kind": "same"}}]],
    )
    out1 = PowerRail("OUT[1]", "output", group_base="OUT", bit_index=1,
                     dim_params=["NB"], width_expr="NB")
    config = PowerSeqConfig(module_name="M", rails=[bus_head, bus1, out_head, out1],
                            parameters=[Parameter("NB", 2)], dimensions=["NB"])
    res = _run(config)
    assert max(res.output_values[internal_sig("OUT[0]")]) == 1
    assert max(res.output_values[internal_sig("OUT[1]")]) == 0
