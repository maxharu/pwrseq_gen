"""internal 訊號類型（組合 wire、只有 Hi、無 cell/deb、不進埠）。

分段：資料模型 → validator → Verilog → Sim → Draw.io → 守門（C/Excel）。
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.config_models import PowerRail, PowerSeqConfig, _normalize_seq_type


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
