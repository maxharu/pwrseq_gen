"""internal 訊號類型（組合 wire、只有 Hi、無 cell/deb、不進埠）。

分段：資料模型 → validator → Verilog → Sim → Draw.io → 守門（C/Excel）。
"""
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.config_models import PowerRail, PowerSeqConfig, _normalize_seq_type
from core.validator import validate


# ---- 增量 1：資料模型 ----
def test_normalize_recognizes_internal():
    assert _normalize_seq_type("Internal") == "internal"
    assert _normalize_seq_type("internal") == "internal"
    # legacy / 未知仍折成 output、external→input 不受影響
    assert _normalize_seq_type("signal") == "output"
    assert _normalize_seq_type("external") == "input"


def test_has_pseqcell_only_output():
    assert PowerRail("O", "output").has_pseqcell is True
    assert PowerRail("I", "input").has_pseqcell is False
    assert PowerRail("W", "internal").has_pseqcell is False


def test_roundtrip_internal_seq_type():
    d = {
        "rails": [
            {"name": "A", "seq_type": "Input"},
            {"name": "W", "seq_type": "Internal",
             "depends_on_hi_groups": [["A"]]},
        ]
    }
    cfg = PowerSeqConfig.from_dict(d)
    w = next(r for r in cfg.rails if r.name == "W")
    assert w.seq_type == "internal"
    out = cfg.to_dict()
    wd = next(r for r in out["rails"] if r["name"] == "W")
    assert wd["seq_type"] == "Internal"
    # 二次 round-trip 保持
    cfg2 = PowerSeqConfig.from_dict(out)
    assert next(r for r in cfg2.rails if r.name == "W").seq_type == "internal"


def test_internal_vector_expands_to_elements():
    d = {
        "parameters": [{"name": "N", "value": 3}],
        "dimensions": ["N"],
        "rails": [
            {"name": "W", "seq_type": "Internal", "width_expr": "N",
             "dim_params": ["N"], "bits": [{} for _ in range(3)]},
        ],
    }
    cfg = PowerSeqConfig.from_dict(d)
    elems = [r for r in cfg.rails if r.group_base == "W"]
    assert len(elems) == 3
    assert all(r.seq_type == "internal" for r in elems)


# ---- 增量 2：validator（hi-only、純 internal 組合環） ----
def _cfg(rails_dicts, **kw):
    return PowerSeqConfig.from_dict({"rails": rails_dicts, **kw})


def test_internal_empty_hi_is_error():
    cfg = _cfg([
        {"name": "A", "seq_type": "Input"},
        {"name": "W", "seq_type": "Internal"},  # 無 Hi
    ])
    ok, errors = validate(cfg)
    assert not ok
    assert any("W" in e and "Hi" in e for e in errors)


def test_internal_lo_force_is_error():
    cfg = _cfg([
        {"name": "A", "seq_type": "Input"},
        {"name": "W", "seq_type": "Internal",
         "depends_on_hi_groups": [["A"]],
         "depends_on_lo_groups": [["A"]]},  # 不該有 Lo
    ])
    ok, errors = validate(cfg)
    assert not ok
    assert any("W" in e and ("Lo" in e or "Force" in e) for e in errors)


def test_internal_pure_combinational_cycle_detected():
    # W1.hi <- W2, W2.hi <- W1（純 internal 互引）→ 組合環
    cfg = _cfg([
        {"name": "W1", "seq_type": "Internal", "depends_on_hi_groups": [["W2"]]},
        {"name": "W2", "seq_type": "Internal", "depends_on_hi_groups": [["W1"]]},
    ])
    ok, errors = validate(cfg)
    assert not ok
    assert any("ircular" in e for e in errors)


def test_internal_through_output_different_column_allowed():
    # W.hi <- OUT（準位）、OUT.lo <- W：欄位分離 → 不算組合環
    cfg = _cfg([
        {"name": "A", "seq_type": "Input"},
        {"name": "W", "seq_type": "Internal", "depends_on_hi_groups": [["OUT"]]},
        {"name": "OUT", "seq_type": "Output",
         "depends_on_hi_groups": [["A"]],
         "depends_on_lo_groups": [["W"]]},
    ])
    ok, errors = validate(cfg)
    assert not any("ircular" in e for e in errors)


# ---- 增量 3：Verilog（wire + 單一 assign、無 cell/deb、不進埠） ----
def test_verilog_scalar_internal_wire_assign_no_cell_no_port():
    from codegen.verilog_generator import generate_verilog
    cfg = _cfg([
        {"name": "A", "seq_type": "Input"},
        {"name": "B", "seq_type": "Input"},
        {"name": "W", "seq_type": "Internal", "depends_on_hi_groups": [["A", "B"]]},
        {"name": "OUT", "seq_type": "Output", "depends_on_hi_groups": [["W"]]},
    ])
    v = generate_verilog(cfg)
    assert "wire w;" in v                     # 組合 wire 宣告
    assert "assign w = (iA & iB);" in v       # 單一 assign（只有 Hi 值）
    assert "assign out_hi = (w);" in v        # OUT 以準位引用 internal
    assert "w_hi" not in v                    # 不發 _hi 條件線
    assert "u_w " not in v                    # 無 PSEQCELL 實例
    assert "oW" not in v                      # 不是輸出埠


def test_verilog_1d_internal_generate_for():
    from codegen.verilog_generator import generate_verilog
    cfg = _cfg(
        [
            {"name": "A", "seq_type": "Input"},
            {"name": "W", "seq_type": "Internal", "width_expr": "N",
             "dim_params": ["N"], "bits": [{"depends_on_hi_groups": [["A"]]}] + [{}, {}]},
            {"name": "OUT", "seq_type": "Output", "width_expr": "N",
             "dim_params": ["N"], "bits": [{"depends_on_hi_groups": [["W"]],
                                            "depends_on_hi_take_groups": [[{"row": {"kind": "specific", "index": "gv_row"}}]]}] + [{}, {}]},
        ],
        parameters=[{"name": "N", "value": 3}],
        dimensions=["N"],
    )
    v = generate_verilog(cfg)
    assert "genvar gv_row;" in v
    assert "assign w[gv_row] = (iA);" in v
    assert "wire [(N)-1:0] w;" in v


def test_verilog_genvar_declared_last_in_internal_signal_section():
    # genvar 集中宣告在 Internal Signal Declare 區段最後（PSEQCELL 條件 wire 之後、Task Define 之前），
    # 頂格、與前面的 wire 之間隔一空行；Design 區段內不再有 genvar（Q1 Yes、Q2 b、Q3 Yes）。
    from codegen.verilog_generator import generate_verilog
    cfg = _cfg(
        [
            {"name": "A", "seq_type": "Input"},
            {"name": "W", "seq_type": "Internal", "width_expr": "N",
             "dim_params": ["N"], "bits": [{"depends_on_hi_groups": [["A"]]}] + [{}, {}]},
            {"name": "OUT", "seq_type": "Output", "width_expr": "N",
             "dim_params": ["N"], "bits": [{"depends_on_hi_groups": [["W"]],
                                            "depends_on_hi_take_groups": [[{"row": {"kind": "specific", "index": "gv_row"}}]]}] + [{}, {}]},
        ],
        parameters=[{"name": "N", "value": 3}],
        dimensions=["N"],
    )
    lines = generate_verilog(cfg).splitlines()
    internal_idx = next(i for i, line in enumerate(lines) if "Internal Signal Declare" in line)
    task_idx = next(i for i, line in enumerate(lines) if "Task Define" in line)
    design_idx = next(i for i, line in enumerate(lines) if line.startswith("// Design"))
    genvar_idx = [i for i, line in enumerate(lines) if line.startswith("genvar ")]

    assert [lines[i] for i in genvar_idx] == ["genvar gv_row;"]
    assert internal_idx < genvar_idx[0] < task_idx - 1
    assert all(i < design_idx for i in genvar_idx)
    assert not any(line.startswith("    genvar ") for line in lines)
    # genvar 之後到 Task Define 區段的分隔線之前只允許空行。
    assert all(line == "" for line in lines[genvar_idx[-1] + 1 : task_idx - 1])
    assert lines[genvar_idx[0] - 1] == ""


# ---- 增量 4：Sim（internal 組合求值、供依賴者讀取） ----
def test_sim_output_gated_by_internal_follows_input():
    from core.timing_models import InputWaveSpec, TimingScenario
    from timing.timing_sim import simulate
    cfg = PowerSeqConfig(
        pulses=["iPulse_1us"],
        rails=[
            PowerRail("A", seq_type="input"),
            PowerRail("W", seq_type="internal", depends_on_hi=["A"]),
            PowerRail("OUT", depends_on_hi=["W"], depends_on_lo=["__LOW__"], init=0),
        ],
    )
    scenario = TimingScenario(
        steps=20, inputs={"A": InputWaveSpec(hi_mode="custom", hi_wave="0.1.")})
    result = simulate(cfg, scenario)
    a_hi = next(i for i, v in enumerate(result.raw_inputs["A"]) if v == 1)
    # internal W 組合值 = A；OUT 下一步才翻轉。若 internal 未被求值（恆 0），OUT 永不升起。
    out_hi = next(i for i, v in enumerate(result.output_values["out"]) if v == 1)
    assert out_hi == a_hi + 1


def test_sim_internal_not_in_lanes():
    from core.timing_models import InputWaveSpec, TimingScenario
    from timing.timing_export import _build_export_lanes
    from timing.timing_sim import simulate
    cfg = PowerSeqConfig(
        pulses=["iPulse_1us"],
        rails=[
            PowerRail("A", seq_type="input"),
            PowerRail("W", seq_type="internal", depends_on_hi=["A"]),
            PowerRail("OUT", depends_on_hi=["W"], depends_on_lo=["__LOW__"], init=0),
        ],
    )
    result = simulate(cfg, TimingScenario(
        steps=10, inputs={"A": InputWaveSpec(hi_mode="custom", hi_wave="0.1.")}))
    signals, _ = _build_export_lanes(cfg, result, None)
    names = [s["name"] for s in signals]
    assert "iA" in names
    assert "oOUT" in names
    assert not any(n.lower() == "w" for n in names)  # internal 無 lane


# ---- 增量 5：Draw.io（gate-only block、準位形紫標） ----
def test_drawio_internal_block_has_no_cell():
    import xml.etree.ElementTree as ET

    from drawio import generate_drawio
    from drawio.drawio_cell_export import _PSEQCELL_STYLE_INNER, COND_COLOR
    cfg = PowerSeqConfig(rails=[
        PowerRail("IN_A", seq_type="input", deb_cycle_hi=1, deb_cycle_lo=1),
        PowerRail("W", seq_type="internal", depends_on_hi_groups=[["IN_A"]]),
    ])
    root = ET.fromstring(generate_drawio(cfg))
    # internal 不建 Power Cell
    assert not any(
        _PSEQCELL_STYLE_INNER in (c.get("style") or "") for c in root.iter("mxCell"))
    # 輸出網名以準位形（無後綴）＋ cond 紫色呈現
    net = [c for c in root.iter("mxCell")
           if COND_COLOR in (c.get("value") or "") and ">W<" in (c.get("value") or "")]
    assert net, "internal 應畫出紫色準位形網名標籤 W"


def test_drawio_internal_consumer_label_is_purple():
    import xml.etree.ElementTree as ET

    from drawio import generate_drawio
    from drawio.drawio_cell_export import COND_COLOR
    cfg = PowerSeqConfig(rails=[
        PowerRail("IN_A", seq_type="input", deb_cycle_hi=1, deb_cycle_lo=1),
        PowerRail("W", seq_type="internal", depends_on_hi_groups=[["IN_A"]]),
        PowerRail("OUT", seq_type="output",
                  depends_on_hi_groups=[["W"]], cycle_hi=1, cycle_lo=1),
    ])
    root = ET.fromstring(generate_drawio(cfg))
    # 生產端網名 + 消費端引用標籤，兩者同字串（W）同 cond 紫色
    purple_w = [c for c in root.iter("mxCell")
                if COND_COLOR in (c.get("value") or "") and ">W<" in (c.get("value") or "")]
    assert len(purple_w) >= 2


def test_drawio_reduce_ref_internal_is_cond():
    """`&internal[hi:lo]` 歸約引用，type（顏色）要跟 output hi/lo cond 一樣（紫色）。"""
    from drawio.drawio_cell_export import _DrawioCond, _ReduceRef

    internal = PowerRail("W[0]", seq_type="internal")
    internal.group_base = "W"
    internal.dim_params = ["N"]
    out = PowerRail("B[0]", seq_type="output")
    out.group_base = "B"
    out.dim_params = ["N"]
    v = _DrawioCond(valid=set(), name_to_rail={"W[0]": internal, "B[0]": out}, params={})

    # internal 歸約 → cond 紫色
    assert v.reduce_ref(_ReduceRef("W", None, 0, 3, "and")).is_cond is True
    # output level 歸約維持非 cond（與單一 level 引用一致）
    assert v.reduce_ref(_ReduceRef("B", None, 0, 3, "and")).is_cond is False


def test_clear_lo_force_keeps_hi():
    # internal 套用時用的 model-level 清理：保留 Hi，抹除所有 Lo/Force 欄位。
    rail = PowerRail(
        "R", seq_type="output",
        depends_on_hi_groups=[["A"]],
        depends_on_lo_groups=[["B"]],
        depends_on_force_groups=[["C"]],
    )
    rail.cond.clear_lo_force()
    assert rail.get_hi_groups() == [["A"]]
    assert rail.get_lo_groups() == []
    assert rail.get_force_groups() == []


# ---- slice internal 端到端（validator + Verilog 分支） ----
def test_sliced_internal_validates_and_emits_branches():
    from codegen.verilog_generator import generate_verilog
    from core.config_models import ConditionConfig, Parameter, SliceGroup
    # row0 用 iB（slice 群組），其餘 row（else 扁平）用 iA。
    head = PowerRail(
        "W[0]", seq_type="internal",
        depends_on_hi_groups=[["iA"]],
        group_base="W", bit_index=0, width_expr="NUM_CPU", dim_params=["NUM_CPU"],
    )
    head.cond.slices = [SliceGroup(
        rows=[0], axis="row",
        cond=ConditionConfig(depends_on_hi_groups=[["iB"]]))]
    cfg = PowerSeqConfig(
        parameters=[Parameter("NUM_CPU", 2)], dimensions=["NUM_CPU"],
        rails=[
            PowerRail("iA", seq_type="input"),
            PowerRail("iB", seq_type="input"),
            head,
            PowerRail("W[1]", seq_type="internal", group_base="W", bit_index=1,
                      width_expr="NUM_CPU", dim_params=["NUM_CPU"]),
        ],
    )
    ok, errs = validate(cfg)
    assert ok, errs
    v = generate_verilog(cfg)
    assert "gv_row==0" in v          # slice 分支述詞
    assert "iB" in v and "iA" in v   # 群組與 else 條件都在


# ---- 增量 7：守門（Excel 匯入遇 internal → NotImplementedError；C 已於 C generator Step 1 支援） ----
def test_c_generator_emits_internal():
    from codegen.c_generator import generate_c
    cfg = PowerSeqConfig(rails=[
        PowerRail("A", seq_type="input"),
        PowerRail("W", seq_type="internal", depends_on_hi=["A"]),
        PowerRail("OUT", depends_on_hi=["W"], depends_on_lo=["__LOW__"]),
    ])
    out = generate_c(cfg)
    assert re.search(r"UINT8 +w *;", out)
    assert "w = (oemgpio_DI_Get(A));" in out


def test_excel_import_rejects_internal():
    from excel.excel_import import _parse_nodes
    row = ("SIG", "Internal") + (None,) * 12
    with pytest.raises(NotImplementedError):
        _parse_nodes([row], {})
