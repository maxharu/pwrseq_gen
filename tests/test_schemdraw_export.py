"""Schemdraw export: extended edges from sim steps, render integration."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from timing.schemdraw_export import (
    _TimingDiagramDualLabels,
    build_schemdraw_extended_edges,
    generate_schemdraw_doc,
    render_schemdraw,
    render_schemdraw_png_bytes,
    schemdraw_edges_forward_in_time,
)
from timing.timing_export import TIMING_EDGE_HI_ONLY, TIMING_EDGE_LO_ONLY

_DEMO_JSON = Path(__file__).resolve().parents[1] / "templates" / "demo_json.json"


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
    assert all(re.match(r"^\[\d+:\d+\]-~>\[\d+:\d+\]$", e) for e in doc["edge"])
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
        src, src_step, dst, dst_step = map(
            int, re.match(r"^\[(\d+):(\d+)\]-~>\[(\d+):(\d+)\]$", edge).groups()
        )
        found.add((names[src], src_step, names[dst], dst_step))
    return found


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
