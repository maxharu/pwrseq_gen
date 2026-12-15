import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.config_models import PowerRail, PowerSeqConfig
from core.timing_models import InputWaveSpec, TimingScenario
from timing.timing_scenario_io import (
    load_scenario_file,
    resolve_scenario,
    save_scenario_file,
    scenario_from_dict,
)


def test_roundtrip_file():
    scenario = TimingScenario(
        steps=100,
        hscale=2,
        inputs={"A": InputWaveSpec(hi_mode="custom", hi_wave="0.1.")},
    )
    with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as f:
        path = f.name
    try:
        save_scenario_file(path, scenario)
        loaded = load_scenario_file(path)
        assert loaded.steps == 100
        assert loaded.hscale == 2
        assert loaded.inputs["A"].hi_wave == "0.1."
    finally:
        os.unlink(path)


def test_load_wrapped_in_project_dict():
    wrapped = {"timing_scenario": {"steps": 50, "inputs": {}}}
    s = scenario_from_dict(wrapped)
    assert s.steps == 50


def test_from_dict_legacy_cond_step_delay_maps_to_hscale():
    s = scenario_from_dict({"steps": 10, "cond_step_delay": 3, "inputs": {}})
    assert s.hscale == 3


def test_to_dict_omits_unused_waves():
    spec = InputWaveSpec(hi_mode="constant_1", lo_mode="constant_0")
    d = spec.to_dict()
    assert d == {"hi_mode": "constant_1", "lo_mode": "constant_0"}
    assert "hi_wave" not in d


def test_take_groups_roundtrip_in_timing_scenario():
    hi_take = {"row": {"kind": "specific", "index": "gv_row-1"}}
    lo_take = {"row": {"kind": "all", "op": "or", "lower": 1}}
    scenario = TimingScenario(
        inputs={
            "IN[0]": InputWaveSpec(
                hi_mode="depends",
                hi_groups=[["OUT[0]"]],
                hi_use_groups=[["hi"]],
                hi_take_groups=[[hi_take]],
                lo_mode="depends",
                lo_groups=[["OUT[0]"]],
                lo_use_groups=[["force"]],
                lo_take_groups=[[lo_take]],
            ),
        },
    )

    restored = TimingScenario.from_dict(scenario.to_dict())

    assert restored.inputs["IN[0]"].hi_take_groups == [[hi_take]]
    assert restored.inputs["IN[0]"].lo_take_groups == [[lo_take]]


def test_resolve_sidecar(tmp_path):
    proj = tmp_path / "board_pseq.json"
    proj.write_text(json.dumps({"rails": [], "module_name": "T"}), encoding="utf-8")
    sidecar = tmp_path / "board_pseq_timing_scenario.json"
    save_scenario_file(
        str(sidecar),
        TimingScenario(
            steps=10,
            inputs={"EKEY": InputWaveSpec(hi_mode="constant_1")},
        ),
    )
    cfg = PowerSeqConfig(
        rails=[PowerRail("EKEY", seq_type="input")],
        module_name="T",
    )
    resolved = resolve_scenario(cfg, str(proj))
    assert resolved.inputs["EKEY"].hi_mode == "constant_1"
