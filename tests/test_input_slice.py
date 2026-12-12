"""Input slice（input 條件切片）：資料模型、序列化、scenario 降解、驗證。

input 的 Signal Timing 是 timing-only 模擬激勵（非 Verilog），故 input slice 只影響
build_timing_scenario 把哪一份 InputWaveSpec 指給每個 bit，不碰 golden 輸出。對照 output
slice（core.config_models.SliceGroup / cond.slices）：
  - 每組 payload 是一整份 InputWaveSpec（而非 ConditionConfig）。
  - 切片存在 head（bit0）的 rail.wave_slices；扁平 hi_*/lo_* 即 else 組。
  - 不切片時序列化不輸出 wave_slices 鍵（舊檔 byte 不變）。
  - 單軸（row 預設；col 僅 2D）；col 軸用在 1D → 結構性錯誤。
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.config_models import (
    InputWaveSlice,
    Parameter,
    PowerRail,
    PowerSeqConfig,
    build_timing_scenario,
    merge_scenario_for_config,
)
from core.timing_models import InputWaveSpec, TimingScenario
from core.validator import check_slice_reachability, validate


def _sliced_1d_input_config() -> PowerSeqConfig:
    """1D input VIN[gv_row]（NUM=4）：else hi=constant_0；row {0,1} 一組 hi=constant_1。"""
    head = PowerRail(
        "VIN[0]", "input", group_base="VIN", bit_index=0,
        width_expr="NUM", dim_params=["NUM"], hi_mode="constant_0",
    )
    head.wave_slices = [
        InputWaveSlice(rows=[0, 1], axis="row", wave=InputWaveSpec(hi_mode="constant_1")),
    ]
    rails = [head] + [
        PowerRail(
            f"VIN[{i}]", "input", group_base="VIN", bit_index=i,
            width_expr="NUM", dim_params=["NUM"], hi_mode="constant_0",
        )
        for i in range(1, 4)
    ]
    return PowerSeqConfig(
        rails=rails, parameters=[Parameter("NUM", 4)], dimensions=["NUM"])


def _sliced_2d_input_config() -> PowerSeqConfig:
    """2D input VIN[r][c]（ROWS=2, COLS=3）：else hi=constant_0；col {0} 一組 hi=constant_1。"""
    rails = []
    for i in range(6):  # row-major 2x3
        rail = PowerRail(
            f"VIN[{i}]", "input", group_base="VIN", bit_index=i,
            width_expr="ROWS*COLS", dim_params=["ROWS", "COLS"], hi_mode="constant_0",
        )
        rails.append(rail)
    rails[0].wave_slices = [
        InputWaveSlice(rows=[0], axis="col", wave=InputWaveSpec(hi_mode="constant_1")),
    ]
    return PowerSeqConfig(
        rails=rails,
        parameters=[Parameter("ROWS", 2), Parameter("COLS", 3)],
        dimensions=["ROWS", "COLS"],
    )


class TestInputWaveSliceModel:
    def test_defaults(self):
        sg = InputWaveSlice()
        assert sg.rows == []
        assert sg.axis == "row"
        assert isinstance(sg.wave, InputWaveSpec)

    def test_rail_default_wave_slices_empty(self):
        assert PowerRail("VIN", "input").wave_slices == []


class TestInputSliceSerialization:
    def test_round_trip_preserves_wave_slices(self):
        back = PowerSeqConfig.from_dict(_sliced_1d_input_config().to_dict())
        head = next(r for r in back.rails if r.name == "VIN[0]")
        assert len(head.wave_slices) == 1
        sg = head.wave_slices[0]
        assert sg.rows == [0, 1]
        assert sg.axis == "row"
        assert sg.wave.hi_mode == "constant_1"
        # else（扁平）仍是 constant_0
        assert head.hi_mode == "constant_0"

    def test_wave_slices_on_head_only(self):
        d = _sliced_1d_input_config().to_dict()
        vin = next(r for r in d["rails"] if r["name"] == "VIN")
        assert "wave_slices" in vin["bits"][0]
        assert vin["bits"][0]["wave_slices"][0]["rows"] == [0, 1]
        assert "wave_slices" not in vin["bits"][1]

    def test_col_axis_serialized(self):
        d = _sliced_2d_input_config().to_dict()
        vin = next(r for r in d["rails"] if r["name"] == "VIN")
        assert vin["bits"][0]["wave_slices"][0]["axis"] == "col"

    def test_no_slices_omits_key(self):
        rail = PowerRail("VIN", "input", hi_mode="constant_1")
        d = PowerSeqConfig(rails=[rail]).to_dict()
        rail_d = next(r for r in d["rails"] if r["name"] == "VIN")
        assert "wave_slices" not in rail_d

    def test_old_json_without_wave_slices_not_sliced(self):
        d = {"rails": [{"name": "VIN", "seq_type": "Input", "hi_mode": "constant_1"}]}
        back = PowerSeqConfig.from_dict(d)
        assert back.rails[0].wave_slices == []


class TestInputSliceLowering:
    def test_1d_group_bits_use_group_wave_else_flat(self):
        scenario = build_timing_scenario(_sliced_1d_input_config())
        # row 0,1 命中組 → constant_1
        assert scenario.inputs["VIN[0]"].hi_mode == "constant_1"
        assert scenario.inputs["VIN[1]"].hi_mode == "constant_1"
        # row 2,3 落 else → 扁平 constant_0
        assert scenario.inputs["VIN[2]"].hi_mode == "constant_0"
        assert scenario.inputs["VIN[3]"].hi_mode == "constant_0"

    def test_2d_col_group_crosses_rows(self):
        scenario = build_timing_scenario(_sliced_2d_input_config())
        # col 0 這組橫跨兩 row：bit0=(r0,c0)、bit3=(r1,c0)
        assert scenario.inputs["VIN[0]"].hi_mode == "constant_1"
        assert scenario.inputs["VIN[3]"].hi_mode == "constant_1"
        # 其他 col 落 else
        assert scenario.inputs["VIN[1]"].hi_mode == "constant_0"
        assert scenario.inputs["VIN[4]"].hi_mode == "constant_0"

    def test_no_slices_keeps_per_bit(self):
        """無 wave_slices：維持逐 bit（byte 相容），各 bit 用自己的欄位。"""
        rails = [
            PowerRail("VIN[0]", "input", group_base="VIN", bit_index=0,
                      width_expr="NUM", dim_params=["NUM"], hi_mode="constant_1"),
            PowerRail("VIN[1]", "input", group_base="VIN", bit_index=1,
                      width_expr="NUM", dim_params=["NUM"], hi_mode="constant_0"),
        ]
        config = PowerSeqConfig(
            rails=rails, parameters=[Parameter("NUM", 2)], dimensions=["NUM"])
        scenario = build_timing_scenario(config)
        assert scenario.inputs["VIN[0]"].hi_mode == "constant_1"
        assert scenario.inputs["VIN[1]"].hi_mode == "constant_0"


class TestInputSliceScenarioMerge:
    """載入外部/內嵌 scenario 合併時，slice 不得被攤平（else 扁平不被覆蓋）。"""

    def test_merge_without_loaded_entry_keeps_slice_resolved(self):
        config = _sliced_1d_input_config()
        # 外部 scenario 沒有 VIN 的任何 entry（只有不相干的 input）。
        loaded = TimingScenario(steps=30, inputs={})
        merged = merge_scenario_for_config(loaded, config)
        # 回傳的 scenario 仍 slice 解析正確。
        assert merged.inputs["VIN[0]"].hi_mode == "constant_1"
        assert merged.inputs["VIN[2]"].hi_mode == "constant_0"
        # 關鍵：head 的 wave_slices 與 else 扁平不被寫回覆蓋。
        head = config.rails[0]
        assert len(head.wave_slices) == 1
        assert head.hi_mode == "constant_0"

    def test_merge_loaded_entry_overrides_that_bit(self):
        config = _sliced_1d_input_config()
        loaded = TimingScenario(
            steps=30,
            inputs={"VIN[2]": InputWaveSpec(hi_mode="custom", hi_wave="1{3}0")},
        )
        merged = merge_scenario_for_config(loaded, config)
        # 外部明確給的 bit 以外部為準。
        assert merged.inputs["VIN[2]"].hi_mode == "custom"
        assert merged.inputs["VIN[2]"].hi_wave == "1{3}0"
        # 其餘仍走 slice 解析，head slice/else 不被破壞。
        assert merged.inputs["VIN[0]"].hi_mode == "constant_1"
        assert len(config.rails[0].wave_slices) == 1
        assert config.rails[0].hi_mode == "constant_0"


class TestInputSliceValidation:
    def test_col_axis_on_1d_input_is_error(self):
        config = _sliced_1d_input_config()
        config.rails[0].wave_slices[0].axis = "col"
        ok, errors = validate(config)
        assert not ok
        assert any("col-axis slice" in e for e in errors)

    def test_unreachable_row_index_warns(self):
        config = _sliced_1d_input_config()
        # NUM=4，指派到 row 9 不可達
        config.rails[0].wave_slices[0].rows = [9]
        warnings = check_slice_reachability(config)
        assert any("unreachable" in w for w in warnings)
