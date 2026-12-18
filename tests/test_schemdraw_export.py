"""Schemdraw export: extended edges from sim steps, render integration."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from core.config_models import (
    ConditionConfig,
    Parameter,
    PowerRail,
    PowerSeqConfig,
    SliceGroup,
)
from core.timing_models import InputWaveSpec, TimingScenario
from tests.vector_fixtures import dim_config, dim_group
from timing.schemdraw_export import (
    _EDGE_PALETTE,
    _TimingDiagramDualLabels,
    build_schemdraw_extended_edges,
    generate_schemdraw_doc,
    render_schemdraw,
    render_schemdraw_png_bytes,
    render_schemdraw_svg_bytes,
    schemdraw_edges_forward_in_time,
    schemdraw_selection_rows,
)
from timing.timing_export import TIMING_EDGE_HI_ONLY, TIMING_EDGE_LO_ONLY

_DEMO_JSON = Path(__file__).resolve().parents[1] / "templates" / "demo_json.json"
# 箭頭：[來源 lane:step]-~>[目標 lane:step]{來源色}
_EDGE_RE = re.compile(r"^\[(\d+):(\d+)\]-~>\[(\d+):(\d+)\](?:\{(#[0-9a-fA-F]{6})\})?$")


def test_build_schemdraw_extended_edges_uses_sim_steps():
    signals = [
        {"name": "iDEP", "wave": "01"},
        {"name": "oOUT", "wave": "01"},
    ]
    pending = [(0, 1, signals[0], signals[1], "hi")]
    edges = build_schemdraw_extended_edges(signals, pending)
    assert edges == ["[0:0]-~>[1:1]"]


def test_dual_labels_add_right_side_signal_names():
    schemdraw = pytest.importorskip("schemdraw")
    from schemdraw import logic
    from schemdraw.segments import SegmentText

    del schemdraw

    doc = {
        "signal": [
            {"name": "iTEST", "wave": "01"},
            {"name": "oOUT", "wave": "10"},
        ],
        "config": {"hscale": 1},
    }
    base = logic.TimingDiagram.from_json(json.dumps(doc))
    dual = _TimingDiagramDualLabels.from_json(json.dumps(doc))

    def right_name_labels(element) -> list[SegmentText]:
        return [
            seg for seg in element.segments
            if isinstance(seg, SegmentText) and seg.xy[0] > 0
        ]

    assert len(right_name_labels(base)) == 0
    right = right_name_labels(dual)
    assert len(right) == 2
    assert {seg.text for seg in right} == {"iTEST", "oOUT"}


@pytest.mark.skipif(not _DEMO_JSON.is_file(), reason="demo_json.json missing")
def test_render_schemdraw_pdf(tmp_path):
    pytest.importorskip("schemdraw")
    pytest.importorskip("matplotlib")

    from core.config_models import PowerSeqConfig

    cfg = PowerSeqConfig.from_dict(json.loads(_DEMO_JSON.read_text(encoding="utf-8")))
    doc = generate_schemdraw_doc(cfg)
    out = tmp_path / "timing.pdf"
    render_schemdraw(doc, str(out))
    assert out.is_file()
    assert out.stat().st_size > 500
    assert out.read_bytes()[:4] == b"%PDF"


@pytest.mark.skipif(not _DEMO_JSON.is_file(), reason="demo_json.json missing")
def test_render_schemdraw_png_bytes(tmp_path):
    schemdraw = pytest.importorskip("schemdraw")
    del schemdraw
    pytest.importorskip("PIL")

    from core.config_models import PowerSeqConfig

    cfg = PowerSeqConfig.from_dict(json.loads(_DEMO_JSON.read_text(encoding="utf-8")))
    doc = generate_schemdraw_doc(cfg)
    png = render_schemdraw_png_bytes(doc)
    assert len(png) > 500


@pytest.mark.skipif(not _DEMO_JSON.is_file(), reason="demo_json.json missing")
def test_generate_schemdraw_doc_edges_never_go_backward_in_time():
    from core.config_models import PowerSeqConfig

    cfg = PowerSeqConfig.from_dict(json.loads(_DEMO_JSON.read_text(encoding="utf-8")))
    doc = generate_schemdraw_doc(cfg)
    assert schemdraw_edges_forward_in_time(doc) == []
    assert doc.get("edge")
    assert all(_EDGE_RE.match(e) and _EDGE_RE.match(e).group(5) for e in doc["edge"])
    assert not any("node" in s for s in doc["signal"])


@pytest.mark.skipif(not _DEMO_JSON.is_file(), reason="demo_json.json missing")
def test_generate_schemdraw_include_rails_subset():
    from core.config_models import PowerSeqConfig

    cfg = PowerSeqConfig.from_dict(json.loads(_DEMO_JSON.read_text(encoding="utf-8")))
    first_out = next(r.name for r in cfg.rails if r.has_pseqcell)
    doc = generate_schemdraw_doc(cfg, include_rails=frozenset({first_out}))
    names = [s["name"] for s in doc["signal"]]
    assert len(names) == 1
    assert names[0].startswith("o")


@pytest.mark.skipif(not _DEMO_JSON.is_file(), reason="demo_json.json missing")
def test_generate_schemdraw_edge_kinds():
    from core.config_models import PowerSeqConfig

    cfg = PowerSeqConfig.from_dict(json.loads(_DEMO_JSON.read_text(encoding="utf-8")))
    doc_hi = generate_schemdraw_doc(cfg, edge_kinds=TIMING_EDGE_HI_ONLY)
    doc_lo = generate_schemdraw_doc(cfg, edge_kinds=TIMING_EDGE_LO_ONLY)
    doc_both = generate_schemdraw_doc(cfg)
    assert len(doc_hi.get("edge", [])) <= len(doc_both.get("edge", []))
    assert len(doc_lo.get("edge", [])) <= len(doc_both.get("edge", []))


def _named_edges(doc: dict) -> set[tuple[str, int, str, int]]:
    """doc["edge"] -> {(來源 lane 名, 來源 step, 目標 lane 名, 目標 step)}。"""
    names = [s["name"] for s in doc["signal"]]
    found = set()
    for edge in doc.get("edge", []):
        src, src_step, dst, dst_step = map(int, _EDGE_RE.match(edge).groups()[:4])
        found.add((names[src], src_step, names[dst], dst_step))
    return found


def _edge_colors(doc: dict) -> dict[tuple[str, str], str]:
    """doc["edge"] -> {(來源 lane 名, 目標 lane 名): 箭頭色}。"""
    names = [s["name"] for s in doc["signal"]]
    colors = {}
    for edge in doc.get("edge", []):
        src, _, dst, _, color = _EDGE_RE.match(edge).groups()
        colors[(names[int(src)], names[int(dst)])] = color
    return colors


def _rise_at_2_scenario(*names: str):
    from core.timing_models import InputWaveSpec, TimingScenario

    return TimingScenario(
        steps=16,
        inputs={
            n: InputWaveSpec(
                hi_mode="custom",
                hi_wave="0110000000000000",
                lo_mode="custom",
                lo_wave="0000000000000000",
            )
            for n in names
        },
    )


def _two_source_config():
    """A_Hi = X & Y；B_Hi = X。"""
    from core.config_models import PowerRail, PowerSeqConfig

    return PowerSeqConfig(
        pulses=["iPulse_1us"],
        rails=[
            PowerRail("X", seq_type="input"),
            PowerRail("Y", seq_type="input"),
            PowerRail("A", seq_type="output", depends_on_hi_groups=[["X", "Y"]]),
            PowerRail("B", seq_type="output", depends_on_hi_groups=[["X"]]),
        ],
    )


def test_build_schemdraw_extended_edges_appends_source_color():
    signals = [
        {"name": "iDEP", "wave": "01"},
        {"name": "oOUT", "wave": "01"},
    ]
    pending = [(0, 1, signals[0], signals[1], "hi")]
    edges = build_schemdraw_extended_edges(signals, pending, {"iDEP": "#112233"})
    assert edges == ["[0:0]-~>[1:1]{#112233}"]


def test_arrows_into_one_output_use_a_different_color_per_source():
    doc = generate_schemdraw_doc(_two_source_config(), _rise_at_2_scenario("X", "Y"))
    colors = _edge_colors(doc)
    assert colors[("iX", "oA")] != colors[("iY", "oA")]


def test_a_source_keeps_one_color_across_outputs():
    doc = generate_schemdraw_doc(_two_source_config(), _rise_at_2_scenario("X", "Y"))
    colors = _edge_colors(doc)
    assert colors[("iX", "oA")] == colors[("iX", "oB")]


def test_arrow_color_follows_the_visible_lane_order():
    cfg = _two_source_config()
    scenario = _rise_at_2_scenario("X", "Y")
    full = _edge_colors(generate_schemdraw_doc(cfg, scenario))
    subset = _edge_colors(
        generate_schemdraw_doc(cfg, scenario, include_rails=frozenset({"Y", "A"}))
    )
    assert full[("iY", "oA")] == _EDGE_PALETTE[1]
    assert subset[("iY", "oA")] == _EDGE_PALETTE[0]


def test_hiding_a_lane_leaves_no_gap_in_the_name_palette():
    doc = generate_schemdraw_doc(
        _name_color_config(), _rise_at_2_scenario("A"), include_rails=frozenset({"O", "Z"}),
    )
    colors = {lane["name"]: lane.get("namecolor") for lane in doc["signal"]}
    assert colors == {"oO": _EDGE_PALETTE[0], "oZ": _EDGE_PALETTE[1]}


def test_arrow_palette_has_16_distinct_colors_and_cycles():
    from core.config_models import PowerRail, PowerSeqConfig

    assert len(_EDGE_PALETTE) == 16
    assert len(set(_EDGE_PALETTE)) == 16
    names = [f"S{i}" for i in range(17)]
    cfg = PowerSeqConfig(
        pulses=["iPulse_1us"],
        rails=[PowerRail(n, seq_type="input") for n in names]
        + [PowerRail("A", seq_type="output", depends_on_hi_groups=[names])],
    )
    colors = _edge_colors(generate_schemdraw_doc(cfg, _rise_at_2_scenario(*names)))
    assert colors[("iS0", "oA")] == _EDGE_PALETTE[0]
    assert colors[("iS1", "oA")] == _EDGE_PALETTE[1]
    assert colors[("iS16", "oA")] == _EDGE_PALETTE[0]


def test_arrow_colors_reach_the_rendered_svg():
    pytest.importorskip("schemdraw")
    doc = generate_schemdraw_doc(_two_source_config(), _rise_at_2_scenario("X", "Y"))
    svg = render_schemdraw_svg_bytes(doc).decode("utf-8")
    used = set(_edge_colors(doc).values())
    assert len(used) >= 2
    assert all(color in svg for color in used)


def test_forward_in_time_check_still_sees_colored_edges():
    doc = {
        "signal": [{"name": "iA", "wave": "01"}, {"name": "oB", "wave": "01"}],
        "edge": ["[0:1]-~>[1:0]{#112233}"],
    }
    assert schemdraw_edges_forward_in_time(doc) == [("iA", 1, "oB", 0)]


def test_same_rail_read_as_level_and_as_lo_condition_keeps_both_arrows():
    """B 的 Lo = A.lo AND ~A(self)：同名 A 兩種讀法都要有箭頭。

    去重只比名稱時，第二項（讀 A 的準位）被當成重複丟掉，圖上就少了 oA→oB 的箭頭。
    """
    from core.config_models import PowerRail, PowerSeqConfig
    from core.timing_models import InputWaveSpec, TimingScenario

    cfg = PowerSeqConfig(
        pulses=["iPulse_1us"],
        rails=[
            PowerRail("X", seq_type="input"),
            PowerRail(
                "A",
                seq_type="output",
                depends_on_hi_groups=[["X"]],
                depends_on_lo_groups=[["X"]],
                depends_on_lo_inv_groups=[[True]],
            ),
            PowerRail(
                "B",
                seq_type="output",
                depends_on_hi_groups=[["A"]],
                depends_on_hi_use_groups=[["self"]],
                depends_on_lo_groups=[["A", "A"]],
                depends_on_lo_inv_groups=[[False, True]],
                depends_on_lo_use_groups=[["lo", "self"]],
            ),
        ],
    )
    scenario = TimingScenario(
        steps=24,
        inputs={
            "X": InputWaveSpec(
                hi_mode="custom",
                hi_wave="0110000000000000",
                lo_mode="custom",
                lo_wave="0000000010000000",
            )
        },
    )
    edges = _named_edges(generate_schemdraw_doc(cfg, scenario))
    assert ("oA", 10, "oB", 11) in edges  # ~A(self)：A 的準位下降
    assert ("iX", 9, "oB", 11) in edges  # A.lo 追到根源 X（既有行為）


def test_every_transition_of_a_signal_gets_its_arrow():
    """X 上升 2／下降 6／上升 8／下降 12，B 跟著 3／7／9／13：四次轉態都要有箭頭。

    箭頭曾只畫每個訊號「第一次上升」與「第一次下降」，第二輪起的因果在圖上沒有箭頭。
    """
    from core.config_models import PowerRail, PowerSeqConfig
    from core.timing_models import InputWaveSpec, TimingScenario

    cfg = PowerSeqConfig(
        pulses=["iPulse_1us"],
        rails=[
            PowerRail("X", seq_type="input"),
            PowerRail(
                "B",
                seq_type="output",
                depends_on_hi_groups=[["X"]],
                depends_on_lo_groups=[["X"]],
                depends_on_lo_inv_groups=[[True]],
            ),
        ],
    )
    scenario = TimingScenario(
        steps=24,
        inputs={
            "X": InputWaveSpec(
                hi_mode="custom",
                hi_wave="011000010000000000000000",
                lo_mode="custom",
                lo_wave="000001000001000000000000",
            )
        },
    )
    doc = generate_schemdraw_doc(cfg, scenario)
    signals = {s["name"]: s["wave"] for s in doc["signal"]}
    assert signals == {"iX": "0.1...0.1...0...........", "oB": "0..1...0.1...0.........."}
    assert _named_edges(doc) == {
        ("iX", 2, "oB", 3),
        ("iX", 6, "oB", 7),
        ("iX", 8, "oB", 9),
        ("iX", 12, "oB", 13),
    }
    assert schemdraw_edges_forward_in_time(doc) == []


# ---- 同 slice 元素合併成一條 lane（每個 slice 一條；波形與箭頭都相同才合併） ----

def _x_then_vector_out(n: int = 4, *, slices=None, dim_params=("N",)) -> PowerSeqConfig:
    """X（純量輸入）；OUT 向量的每個元素 Hi = X（同一條件、無相對索引）。"""
    sizes = {name: n for name in dim_params}
    cond = ConditionConfig(
        depends_on_hi_groups=[["X"]],
        depends_on_hi_use_groups=[["level"]],
        slices=slices or [],
    )
    rails = [PowerRail("X", seq_type="input")] + dim_group("OUT", "output", list(dim_params), sizes, cond)
    return dim_config(rails, sizes)


def _rel_offset_config(input_waves_differ: bool) -> tuple[PowerSeqConfig, TimingScenario]:
    """IN[0..3] 輸入；OUT[i] Hi = IN[i-1]（相對索引）。input_waves_differ 決定 IN 的波形是否相同。"""
    rel = {"row": {"kind": "specific", "index": "gv_row-1"}}
    ins = dim_group("IN", "input", ["N"], {"N": 4})
    outs = dim_group("OUT", "output", ["N"], {"N": 4}, cond=ConditionConfig(
        depends_on_hi_groups=[["IN"]],
        depends_on_hi_use_groups=[["level"]],
        depends_on_hi_take_groups=[[rel]],
    ))
    cfg = dim_config(ins + outs, {"N": 4})
    waves = (
        ["011000000000", "000110000000", "000001100000", "000000011000"]
        if input_waves_differ
        else ["011000000000"] * 4
    )
    scenario = TimingScenario(
        steps=16,
        inputs={
            f"IN[{i}]": InputWaveSpec(
                hi_mode="custom", hi_wave=waves[i], lo_mode="custom", lo_wave="1001111111111111",
            )
            for i in range(4)
        },
    )
    return cfg, scenario


def test_identical_elements_in_one_slice_merge_into_one_lane():
    cfg = _x_then_vector_out()
    doc = generate_schemdraw_doc(cfg, _rise_at_2_scenario("X"))
    assert [s["name"] for s in doc["signal"]] == ["iX", "oOUT[0-3]"]
    assert _named_edges(doc) == {("iX", 2, "oOUT[0-3]", 3)}


def test_merged_lane_draws_each_arrow_once():
    doc = generate_schemdraw_doc(_x_then_vector_out(), _rise_at_2_scenario("X"))
    assert len(doc["edge"]) == 1


def test_elements_with_different_waves_stay_separate_lanes():
    cfg, scenario = _rel_offset_config(input_waves_differ=True)
    names = [s["name"] for s in generate_schemdraw_doc(cfg, scenario)["signal"]]
    for name in ("oOUT[0]", "oOUT[1]", "oOUT[2]", "oOUT[3]"):
        assert name in names
    assert not any("-" in name for name in names if name.startswith("oOUT"))


def test_same_wave_one_to_one_arrows_merge_by_class():
    """IN 全部同波形，OUT[1..3] 各自的箭頭來自 IN[0]／IN[1]／IN[2]：箭頭比較的是對方的類別，
    IN[0..2] 同類、OUT[1..3] 同類，因此各自合併（取捨見 ROADMAP）。OUT[0] 無來源、IN[3] 無去處，各自成 lane。"""
    cfg, scenario = _rel_offset_config(input_waves_differ=False)
    names = [s["name"] for s in generate_schemdraw_doc(cfg, scenario)["signal"]]
    assert names == ["iIN[0-2]", "iIN[3]", "oOUT[0]", "oOUT[1-3]"]


def test_slice_boundary_keeps_a_slice_and_else_in_separate_lanes():
    """row 0 是 slice A，其餘是 else；兩組條件與波形都相同，但不同 slice 不可合併。"""
    slices = [SliceGroup(rows=[0], axis="row", cond=ConditionConfig(
        depends_on_hi_groups=[["X"]], depends_on_hi_use_groups=[["level"]]))]
    doc = generate_schemdraw_doc(_x_then_vector_out(slices=slices), _rise_at_2_scenario("X"))
    names = [s["name"] for s in doc["signal"]]
    assert names == ["iX", "oOUT[0]", "oOUT[1-3]"]


def test_two_dimensional_merge_names_both_index_ranges():
    cfg = _x_then_vector_out(2, dim_params=("R", "C"))
    cfg.parameters = [Parameter("R", 2), Parameter("C", 2)]
    doc = generate_schemdraw_doc(cfg, _rise_at_2_scenario("X"))
    assert [s["name"] for s in doc["signal"]] == ["iX", "oOUT[0-1][0-1]"]


def test_merged_lane_name_does_not_depend_on_lane_filter():
    cfg = _x_then_vector_out()
    scenario = _rise_at_2_scenario("X")
    full = [s["name"] for s in generate_schemdraw_doc(cfg, scenario)["signal"]]
    subset = generate_schemdraw_doc(
        cfg, scenario, include_rails=frozenset({"OUT[0]", "OUT[1]", "OUT[2]", "OUT[3]"}),
    )
    assert "oOUT[0-3]" in full
    assert [s["name"] for s in subset["signal"]] == ["oOUT[0-3]"]


def test_merged_lane_takes_the_color_of_its_first_member():
    doc = generate_schemdraw_doc(_x_then_vector_out(), _rise_at_2_scenario("X"))
    assert _edge_colors(doc) == {("iX", "oOUT[0-3]"): _EDGE_PALETTE[0]}


def test_input_vector_elements_without_consumers_merge_and_consumed_ones_do_not():
    ins = dim_group("IN", "input", ["N"], {"N": 4})
    out = PowerRail("OUT", seq_type="output", depends_on_hi_groups=[["IN[0]"]],
                    depends_on_hi_use_groups=[["level"]])
    cfg = dim_config(ins + [out], {"N": 4})
    scenario = _rise_at_2_scenario(*[f"IN[{i}]" for i in range(4)])
    names = [s["name"] for s in generate_schemdraw_doc(cfg, scenario)["signal"]]
    assert names == ["iIN[0]", "iIN[1-3]", "oOUT"]


# ---- Nodes… 的勾選單位：一個訊號一筆；向量依第一維（row）分組供逐 row 勾選 ----

def test_selection_row_of_scalar_has_no_rows():
    rails = [PowerRail("EN", seq_type="input")]
    (row,) = schemdraw_selection_rows(rails, dim_config(rails).parameters)
    assert row.label == "EN"
    assert [m.name for m in row.members] == ["EN"]
    assert row.row_members == ()


def test_selection_row_of_one_dimensional_vector_has_one_row_per_element():
    rails = dim_group("VOUT", "output", ["N"], {"N": 3}) + [PowerRail("EN", seq_type="input")]
    rows = schemdraw_selection_rows(rails, dim_config(rails, {"N": 3}).parameters)
    assert [row.label for row in rows] == ["VOUT", "EN"]
    assert [m.name for m in rows[0].members] == ["VOUT[0]", "VOUT[1]", "VOUT[2]"]
    assert [[m.name for m in r] for r in rows[0].row_members] == [
        ["VOUT[0]"], ["VOUT[1]"], ["VOUT[2]"],
    ]


def test_selection_row_of_two_dimensional_vector_groups_columns_into_rows():
    sizes = {"R": 2, "C": 3}
    rails = dim_group("VOUT", "output", ["R", "C"], sizes)
    rows = schemdraw_selection_rows(rails, dim_config(rails, sizes).parameters)
    assert [row.label for row in rows] == ["VOUT"]
    assert [[m.name for m in r] for r in rows[0].row_members] == [
        ["VOUT[0]", "VOUT[1]", "VOUT[2]"], ["VOUT[3]", "VOUT[4]", "VOUT[5]"],
    ]


def test_slice_groups_do_not_split_a_selection_row():
    slices = [SliceGroup(rows=[0], axis="row", cond=ConditionConfig(
        depends_on_hi_groups=[["X"]], depends_on_hi_use_groups=[["level"]]))]
    rails = [PowerRail("X", seq_type="input")] + dim_group(
        "OUT", "output", ["N"], {"N": 4}, ConditionConfig(slices=slices))
    rows = schemdraw_selection_rows(rails, dim_config(rails, {"N": 4}).parameters)
    assert [row.label for row in rows] == ["X", "OUT"]
    assert len(rows[1].row_members) == 4


def _same_index_config() -> tuple[PowerSeqConfig, TimingScenario]:
    """IN[0..3] 同波形輸入；OUT[i] Hi = IN[i]（同索引）。"""
    same = {"row": {"kind": "specific", "index": "gv_row"}}
    ins = dim_group("IN", "input", ["N"], {"N": 4})
    outs = dim_group("OUT", "output", ["N"], {"N": 4}, cond=ConditionConfig(
        depends_on_hi_groups=[["IN"]],
        depends_on_hi_use_groups=[["level"]],
        depends_on_hi_take_groups=[[same]],
    ))
    cfg = dim_config(ins + outs, {"N": 4})
    scenario = TimingScenario(
        steps=16,
        inputs={
            f"IN[{i}]": InputWaveSpec(
                hi_mode="custom", hi_wave="011000000000", lo_mode="custom", lo_wave="1001111111111111",
            )
            for i in range(4)
        },
    )
    return cfg, scenario


def test_inputs_merge_when_the_outputs_they_drive_merge():
    """IN[i] 只驅動 OUT[i]：兩組的箭頭都只差在對方的名字，對方合併後即一致，兩組都應合併。"""
    cfg, scenario = _same_index_config()
    names = [s["name"] for s in generate_schemdraw_doc(cfg, scenario)["signal"]]
    assert names == ["iIN[0-3]", "oOUT[0-3]"]


def test_vectors_of_different_bases_never_merge_into_one_lane():
    """A、B 兩個同波形、同 slice、無箭頭的輸入向量：各自成 lane，不可併成其中一個的名稱。"""
    rails = dim_group("A", "input", ["N"], {"N": 2}) + dim_group("B", "input", ["N"], {"N": 2})
    cfg = dim_config(rails, {"N": 2})
    scenario = TimingScenario(
        steps=16,
        inputs={
            f"{base}[{i}]": InputWaveSpec(
                hi_mode="custom", hi_wave="011000000000", lo_mode="custom", lo_wave="1001111111111111",
            )
            for base in ("A", "B")
            for i in range(2)
        },
    )
    names = [s["name"] for s in generate_schemdraw_doc(cfg, scenario)["signal"]]
    assert names == ["iA[0-1]", "iB[0-1]"]


def _through_config(mode: str) -> PowerSeqConfig:
    """A（輸入）經 internal 到 O。mode: direct＝O 直接依賴 A；one＝經 N；chain＝經 N1 再經 N2。"""
    rails = [PowerRail("A", seq_type="input")]
    if mode == "one":
        rails.append(PowerRail("N", "internal", depends_on_hi=["A"]))
        source = "N"
    elif mode == "chain":
        rails.append(PowerRail("N1", "internal", depends_on_hi=["A"]))
        rails.append(PowerRail("N2", "internal", depends_on_hi=["N1"]))
        source = "N2"
    else:
        source = "A"
    rails.append(PowerRail(
        "O", "output",
        depends_on_hi_groups=[[source]],
        depends_on_hi_use_groups=[["self"]],
        cycle_hi=1,
        cycle_lo=1,
    ))
    return PowerSeqConfig(pulses=["Pulse_1us"], rails=rails)


def _or_config() -> PowerSeqConfig:
    """N = A | B（兩個 group 的 OR），O 依賴 N。"""
    rails = [
        PowerRail("A", seq_type="input"),
        PowerRail("B", seq_type="input"),
        PowerRail("N", "internal", depends_on_hi_groups=[["A"], ["B"]]),
        PowerRail(
            "O", "output",
            depends_on_hi_groups=[["N"]],
            depends_on_hi_use_groups=[["self"]],
            cycle_hi=1,
            cycle_lo=1,
        ),
    ]
    return PowerSeqConfig(pulses=["Pulse_1us"], rails=rails)


def test_arrow_through_internal_matches_the_direct_arrow():
    scenario = _rise_at_2_scenario("A")
    direct = generate_schemdraw_doc(_through_config("direct"), scenario)
    assert _named_edges(direct)
    for mode in ("one", "chain"):
        via = generate_schemdraw_doc(_through_config(mode), scenario)
        assert _named_edges(via) == _named_edges(direct), mode


def test_only_the_input_that_flips_an_internal_gets_the_arrow():
    """N = A | B：A 先上升使 N 上升；B 之後才上升，N 已是高，不造成轉態，不應有 B 的箭頭。"""
    scenario = TimingScenario(
        steps=16,
        inputs={
            "A": InputWaveSpec(
                hi_mode="custom", hi_wave="0110000000000000",
                lo_mode="custom", lo_wave="0000000000000000",
            ),
            "B": InputWaveSpec(
                hi_mode="custom", hi_wave="0011000000000000",
                lo_mode="custom", lo_wave="0000000000000000",
            ),
        },
    )
    doc = generate_schemdraw_doc(_or_config(), scenario)
    sources = {src for src, _, dst, _ in _named_edges(doc) if dst == "oO"}
    assert sources == {"iA"}


def test_every_input_in_the_condition_that_moves_at_the_flip_gets_the_arrow():
    """N = (S & A) | (S & A & P)，A 與 P 同步上升、S 恆高：N 的轉態同時來自 A 與 P，兩者都應有箭頭。

    S 在轉態步沒有轉態，不應有箭頭。
    """
    rails = [
        PowerRail("S", seq_type="input"),
        PowerRail("A", seq_type="input"),
        PowerRail("P", seq_type="input"),
        PowerRail(
            "N", "internal",
            depends_on_hi_groups=[["S", "A"], ["S", "A", "P"]],
        ),
        PowerRail(
            "O", "output",
            depends_on_hi_groups=[["N"]],
            depends_on_hi_use_groups=[["self"]],
            cycle_hi=1,
            cycle_lo=1,
        ),
    ]
    cfg = PowerSeqConfig(pulses=["Pulse_1us"], rails=rails)
    scenario = TimingScenario(
        steps=16,
        inputs={
            "S": InputWaveSpec(
                hi_mode="custom", hi_wave="1111111111111111",
                lo_mode="custom", lo_wave="0000000000000000",
            ),
            "A": InputWaveSpec(
                hi_mode="custom", hi_wave="0011000000000000",
                lo_mode="custom", lo_wave="0000000000000000",
            ),
            "P": InputWaveSpec(
                hi_mode="custom", hi_wave="0011000000000000",
                lo_mode="custom", lo_wave="0000000000000000",
            ),
        },
    )
    doc = generate_schemdraw_doc(cfg, scenario)
    sources = {src for src, _, dst, _ in _named_edges(doc) if dst == "oO"}
    assert sources == {"iA", "iP"}


def test_hidden_source_draws_no_arrow_through_internal():
    doc = generate_schemdraw_doc(
        _through_config("one"), _rise_at_2_scenario("A"), include_rails=frozenset({"O"}),
    )
    assert _named_edges(doc) == set()


def _name_color_config() -> PowerSeqConfig:
    """A、O（依賴 A）、Z（沒有任何箭頭）：三條 lane，每一條都應有名稱色。"""
    rails = [
        PowerRail("A", seq_type="input"),
        PowerRail(
            "O", "output",
            depends_on_hi_groups=[["A"]],
            depends_on_hi_use_groups=[["self"]],
            cycle_hi=1,
            cycle_lo=1,
        ),
        PowerRail("Z", "output", cycle_hi=1, cycle_lo=1),
    ]
    return PowerSeqConfig(pulses=["Pulse_1us"], rails=rails)


def test_every_input_and_output_lane_carries_a_name_color():
    doc = generate_schemdraw_doc(_name_color_config(), _rise_at_2_scenario("A"))
    colors = {lane["name"]: lane.get("namecolor") for lane in doc["signal"]}
    assert colors == {"iA": _EDGE_PALETTE[0], "oO": _EDGE_PALETTE[1], "oZ": _EDGE_PALETTE[2]}


def test_arrow_color_equals_its_source_lane_name_color():
    doc = generate_schemdraw_doc(_name_color_config(), _rise_at_2_scenario("A"))
    namecolor = {lane["name"]: lane.get("namecolor") for lane in doc["signal"]}
    colors = _edge_colors(doc)
    assert colors
    for (src, _dst), color in colors.items():
        assert color == namecolor[src]


def test_name_labels_on_both_sides_use_the_lane_name_color():
    doc = {
        "signal": [
            {"name": "iTEST", "wave": "01", "namecolor": "#1f77b4"},
            {"name": "oOUT", "wave": "10", "namecolor": "#d62728"},
        ],
        "config": {"hscale": 1},
    }
    element = _TimingDiagramDualLabels.from_json(json.dumps(doc))
    from schemdraw.segments import SegmentText

    expected = {"iTEST": "#1f77b4", "oOUT": "#d62728"}
    for name, color in expected.items():
        labels = [seg for seg in element.segments if isinstance(seg, SegmentText) and seg.text == name]
        assert len(labels) == 2, name
        assert {seg.color for seg in labels} == {color}, name
