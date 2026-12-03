"""no-cell output：純組合的 output 埠（只有 Hi、無 PSEQCELL/Lo/Force/deb），cell_enable=False。

與 internal 共用組合語意（hi-only、準位引用），但仍是模組 output 埠 oXXX。
分段：資料模型 → validator → cond_ir → Verilog → Sim → lanes → Draw.io → 守門（C/Excel）。
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.config_models import PowerRail, PowerSeqConfig
from core.validator import validate


def _cfg(rails_dicts, **kw):
    return PowerSeqConfig.from_dict({"rails": rails_dicts, **kw})


# ---- 資料模型 ----
def test_no_cell_output_has_no_pseqcell():
    assert PowerRail("O", "output").has_pseqcell is True
    assert PowerRail("O", "output", cell_enable=False).has_pseqcell is False


def test_no_cell_output_roundtrip_seq_type_stays_output():
    cfg = _cfg([
        {"name": "A", "seq_type": "Input"},
        {"name": "NC", "seq_type": "Output", "cell_enable": False,
         "depends_on_hi_groups": [["A"]]},
    ])
    nc = next(r for r in cfg.rails if r.name == "NC")
    assert nc.seq_type == "output" and nc.has_pseqcell is False
    out = cfg.to_dict()
    ncd = next(r for r in out["rails"] if r["name"] == "NC")
    assert ncd["seq_type"] == "Output" and ncd["cell_enable"] is False


# ---- validator（hi-only、純組合環） ----
def test_no_cell_output_empty_hi_is_error():
    cfg = _cfg([
        {"name": "A", "seq_type": "Input"},
        {"name": "NC", "seq_type": "Output", "cell_enable": False},  # 無 Hi
    ])
    ok, errors = validate(cfg)
    assert not ok
    assert any("NC" in e and "Hi" in e for e in errors)


def test_no_cell_output_lo_force_is_error():
    cfg = _cfg([
        {"name": "A", "seq_type": "Input"},
        {"name": "NC", "seq_type": "Output", "cell_enable": False,
         "depends_on_hi_groups": [["A"]],
         "depends_on_lo_groups": [["A"]]},  # 不該有 Lo
    ])
    ok, errors = validate(cfg)
    assert not ok
    assert any("NC" in e and ("Lo" in e or "Force" in e) for e in errors)


def test_no_cell_output_pure_combinational_cycle_detected():
    cfg = _cfg([
        {"name": "N1", "seq_type": "Output", "cell_enable": False,
         "depends_on_hi_groups": [["N2"]]},
        {"name": "N2", "seq_type": "Output", "cell_enable": False,
         "depends_on_hi_groups": [["N1"]]},
    ])
    ok, errors = validate(cfg)
    assert not ok
    assert any("ircular" in e for e in errors)


def test_no_cell_output_valid_hi_only_passes():
    cfg = _cfg([
        {"name": "A", "seq_type": "Input"},
        {"name": "NC", "seq_type": "Output", "cell_enable": False,
         "depends_on_hi_groups": [["A"]]},
    ])
    ok, errors = validate(cfg)
    assert ok, errors


# ---- Verilog（output 埠 + 組合 assign、無 cell） ----
def test_verilog_scalar_no_cell_output_combinational_port():
    from codegen.verilog_generator import generate_verilog
    cfg = _cfg([
        {"name": "A", "seq_type": "Input"},
        {"name": "B", "seq_type": "Input"},
        {"name": "NC", "seq_type": "Output", "cell_enable": False,
         "depends_on_hi_groups": [["A", "B"]]},
    ])
    v = generate_verilog(cfg)
    assert "output nc" not in v                 # sanity
    assert "output oNC," in v or "output oNC\n" in v  # 是輸出埠
    assert "wire nc;" in v                       # 組合 wire
    assert "assign nc = (iA & iB);" in v         # 單一 assign（只有 Hi 值）
    assert "assign oNC = nc;" in v               # 埠由組合值驅動
    assert "nc_hi" not in v                       # 不發 _hi/_lo/_force 條件線
    assert "u_nc " not in v                       # 無 PSEQCELL 實例
    assert "PSEQCELL" not in v.split("Instance")[-1] or "u_nc" not in v


def test_verilog_no_cell_output_consumer_reads_level():
    from codegen.verilog_generator import generate_verilog
    cfg = _cfg([
        {"name": "A", "seq_type": "Input"},
        {"name": "NC", "seq_type": "Output", "cell_enable": False,
         "depends_on_hi_groups": [["A"]]},
        {"name": "OUT", "seq_type": "Output",
         "depends_on_hi_groups": [["NC"]], "cycle_hi": 1, "cycle_lo": 1},
    ])
    v = generate_verilog(cfg)
    assert "assign out_hi = (nc);" in v           # 下游以準位引用 no-cell output


def test_verilog_1d_no_cell_output_generate_for():
    from codegen.verilog_generator import generate_verilog
    cfg = _cfg(
        [
            {"name": "A", "seq_type": "Input"},
            {"name": "NC", "seq_type": "Output", "cell_enable": False,
             "width_expr": "N", "dim_params": ["N"],
             "bits": [{"depends_on_hi_groups": [["A"]]}] + [{}, {}]},
        ],
        parameters=[{"name": "N", "value": 3}],
        dimensions=["N"],
    )
    v = generate_verilog(cfg)
    assert "wire [(N)-1:0] nc;" in v
    assert "assign nc[gv_row] = (iA);" in v
    assert "assign oNC = nc;" in v
    assert "u_nc" not in v                         # 無 PSEQCELL


# ---- Sim（組合求值、產出 output 值序列） ----
def test_sim_no_cell_output_is_combinational_same_step():
    from core.timing_models import InputWaveSpec, TimingScenario
    from timing.timing_sim import simulate
    cfg = PowerSeqConfig(
        pulses=["iPulse_1us"],
        rails=[
            PowerRail("A", seq_type="input"),
            PowerRail("NC", seq_type="output", cell_enable=False, depends_on_hi=["A"]),
        ],
    )
    result = simulate(cfg, TimingScenario(
        steps=10, inputs={"A": InputWaveSpec(hi_mode="custom", hi_wave="0.1.")}))
    # 純組合：NC 當拍等於 A（無 cell 的 1 拍延遲）
    assert "nc" in result.output_values
    assert result.output_values["nc"] == result.raw_inputs["A"]


def test_sim_celled_output_gated_by_no_cell_output():
    from core.timing_models import InputWaveSpec, TimingScenario
    from timing.timing_sim import simulate
    cfg = PowerSeqConfig(
        pulses=["iPulse_1us"],
        rails=[
            PowerRail("A", seq_type="input"),
            PowerRail("NC", seq_type="output", cell_enable=False, depends_on_hi=["A"]),
            PowerRail("OUT", depends_on_hi=["NC"], depends_on_lo=["__LOW__"], init=0),
        ],
    )
    result = simulate(cfg, TimingScenario(
        steps=20, inputs={"A": InputWaveSpec(hi_mode="custom", hi_wave="0.1.")}))
    a_hi = next(i for i, v in enumerate(result.raw_inputs["A"]) if v == 1)
    out_hi = next(i for i, v in enumerate(result.output_values["out"]) if v == 1)
    # NC 當拍跟隨 A，celled OUT 下一拍翻轉
    assert out_hi == a_hi + 1


# ---- Timing lanes（Q11/Q12a：WaveDrom + Schemdraw 都納入；Q13：依賴箭頭） ----
def _lane_cfg():
    from core.timing_models import InputWaveSpec, TimingScenario
    from timing.timing_sim import simulate
    cfg = PowerSeqConfig(
        pulses=["iPulse_1us"],
        rails=[
            PowerRail("A", seq_type="input"),
            PowerRail("NC", seq_type="output", cell_enable=False, depends_on_hi=["A"]),
        ],
    )
    result = simulate(cfg, TimingScenario(
        steps=10, inputs={"A": InputWaveSpec(hi_mode="custom", hi_wave="0.1.")}))
    return cfg, result


def test_no_cell_output_appears_in_wavedrom_lanes():
    from timing.timing_export import _build_export_lanes
    cfg, result = _lane_cfg()
    signals, _ = _build_export_lanes(cfg, result, None)
    names = [s["name"] for s in signals]
    assert "iA" in names
    assert "oNC" in names  # no-cell output 也是埠 lane


def test_no_cell_output_draws_dependency_edges():
    from timing.timing_export import _build_export_lanes, _collect_condition_edge_pending
    cfg, result = _lane_cfg()
    _, lanes_by_port = _build_export_lanes(cfg, result, None)
    pending = _collect_condition_edge_pending(cfg, result, lanes_by_port)
    # NC.hi <- A：A→NC 的依賴箭頭應被收集
    assert pending, "no-cell output 應畫出依賴箭頭（Q13）"


# ---- Draw.io（Q7：gate-only block、output 樣式） ----
def test_drawio_no_cell_output_gate_only_output_styled():
    import xml.etree.ElementTree as ET

    from drawio import generate_drawio
    from drawio.drawio_cell_export import _PSEQCELL_STYLE_INNER, COND_COLOR
    cfg = PowerSeqConfig(rails=[
        PowerRail("IN_A", seq_type="input", deb_cycle_hi=1, deb_cycle_lo=1),
        PowerRail("NC", seq_type="output", cell_enable=False,
                  depends_on_hi_groups=[["IN_A"]]),
    ])
    root = ET.fromstring(generate_drawio(cfg))
    # 無 Power Cell（gate-only，比照 internal）
    assert not any(
        _PSEQCELL_STYLE_INNER in (c.get("style") or "") for c in root.iter("mxCell"))
    # 輸出名以 output 樣式（純文字、非紫色 cond）呈現
    nc_labels = [c.get("value") or "" for c in root.iter("mxCell")
                 if "NC" in (c.get("value") or "")]
    assert nc_labels, "應有 NC 名稱標籤"
    assert all(COND_COLOR not in v for v in nc_labels), \
        "no-cell output 名稱不應為紫色 cond 樣式"


def test_drawio_no_cell_output_arrow_is_black_not_red():
    import xml.etree.ElementTree as ET

    from drawio import generate_drawio
    from drawio.drawio_geometry import STROKE_DEFAULT, STROKE_HI
    cfg = PowerSeqConfig(rails=[
        PowerRail("IN_A", seq_type="input", deb_cycle_hi=1, deb_cycle_lo=1),
        PowerRail("IN_B", seq_type="input", deb_cycle_hi=1, deb_cycle_lo=1),
        PowerRail("NC", seq_type="output", cell_enable=False,
                  depends_on_hi_groups=[["IN_A", "IN_B"]]),
    ])
    root = ET.fromstring(generate_drawio(cfg))
    edge_styles = [c.get("style") or "" for c in root.iter("mxCell")
                   if c.get("edge") == "1"]
    assert edge_styles, "應有走線箭頭"
    assert not any(f"strokeColor={STROKE_HI}" in s for s in edge_styles), \
        "no-cell output 走線不應為紅色（Hi）"
    assert any(f"strokeColor={STROKE_DEFAULT}" in s for s in edge_styles), \
        "no-cell output 走線應為黑色"


# ---- GUI（Q6：Enable Cell 開關，關閉→Hi-only 編輯器） ----
def test_gui_enable_cell_toggle_switches_to_hi_only(ctk_root):
    from gui.widgets import RailEditorFrame
    ed = RailEditorFrame(
        ctk_root,
        rails=[PowerRail("NC", seq_type="output",
                         depends_on_hi_groups=[["IN_A"]],
                         depends_on_lo_groups=[["IN_A"]])],
        get_all_rails=lambda: [PowerRail("IN_A", seq_type="input")],
        get_pulses=lambda: [],
    )
    try:
        # 預設 output 有 cell → Hi/Lo/Force 三分頁、cell 參數有被 pack
        assert set(ed._cond_editor["sections"].keys()) == {"hi", "lo", "force"}
        assert ed.pseq_cell_params.winfo_manager() == "pack"
        # 關閉 Enable Cell → 只剩 Hi、cell 參數隱藏，仍是 output 埠
        ed.var_cell_enable.set(False)
        ed._on_cell_toggle()
        assert set(ed._cond_editor["sections"].keys()) == {"hi"}
        assert ed.pseq_cell_params.winfo_manager() == ""
        rails = ed.get_rails()
        assert rails[0].seq_type == "output"
        assert rails[0].has_pseqcell is False
        assert rails[0].get_hi_groups()
        assert not rails[0].get_lo_groups()
        assert not rails[0].get_force_groups()
    finally:
        ed.destroy()


# ---- 守門（Q9：C 後端遇 no-cell output → NotImplementedError） ----
def test_c_generator_rejects_no_cell_output():
    from codegen.c_generator import generate_c
    cfg = PowerSeqConfig(rails=[
        PowerRail("A", seq_type="input"),
        PowerRail("NC", seq_type="output", cell_enable=False, depends_on_hi=["A"]),
    ])
    with pytest.raises(NotImplementedError):
        generate_c(cfg)

