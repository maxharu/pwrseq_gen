"""後端實際產生的識別子撞名檢查（validator.check_generated_identifier_collisions）。

後端除了節點本身的 wire／C 成員，還會衍生：
- 有 cell 的 output：`<名>_hi`／`_lo`／`_force` 條件線；
- 有 Debounce 的 input：`<名>_deb`；
- 埠 `i<名>`／`o<名>`（Verilog 區分大小寫），以及固定埠 `iRst`／`iClk_Core`／pulse 埠；
- C 的固定成員 `time`／`time_isr`。
wire 與 C 成員一律轉小寫（`internal_sig`），所以只差大小寫也會撞。
只在名稱「實際會被產生」時才報錯（no-cell output、沒開 Debounce 的 input 不產生衍生名）。
向量以 base 名比對。
錯誤訊息沿用「以 'name' 開頭」的可點擊跳轉格式。
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import pytest

from core.config_models import PowerRail, PowerSeqConfig
from core.validator import check_generated_identifier_collisions, validate
from tests.vector_fixtures import dim_config, dim_group

HIGH = ["__HIGH__"]


def _out(name: str, **kw) -> PowerRail:
    return PowerRail(name, seq_type="output", depends_on_hi=HIGH, **kw)


def _internal(name: str) -> PowerRail:
    return PowerRail(name, seq_type="internal", depends_on_hi=HIGH)


def _inp(name: str, **kw) -> PowerRail:
    return PowerRail(name, seq_type="input", **kw)


def _collisions(*rails: PowerRail, **cfg_kw) -> list[str]:
    return check_generated_identifier_collisions(PowerSeqConfig(rails=list(rails), **cfg_kw))


class TestDerivedConditionSignals:
    @pytest.mark.parametrize("suffix", ["hi", "lo", "force"])
    def test_internal_named_like_condition_wire_collides(self, suffix):
        # 回報的案例：output VCCD_HV_EN（有 cell）會產生 vccd_hv_en_hi/lo/force
        errs = _collisions(_out("VCCD_HV_EN"), _internal(f"vccd_hv_en_{suffix}"))
        assert len(errs) == 1
        assert f"'vccd_hv_en_{suffix}'" in errs[0] and "'VCCD_HV_EN'" in errs[0]
        assert f"identifier 'vccd_hv_en_{suffix}'" in errs[0]

    def test_upper_case_name_collides_after_lowercasing(self):
        assert _collisions(_out("VCCD_HV_EN"), _internal("VCCD_HV_EN_HI"))

    def test_output_with_cell_named_like_condition_wire_collides(self):
        assert _collisions(_out("VCCD_HV_EN"), _out("VCCD_HV_EN_LO"))

    def test_validate_reports_the_case_and_is_clickable(self):
        cfg = PowerSeqConfig(rails=[_out("VCCD_HV_EN"), _internal("vccd_hv_en_hi")])
        ok, errs = validate(cfg)
        assert ok is False
        assert any(e.startswith("'") and "vccd_hv_en_hi" in e for e in errs)

    def test_no_cell_output_does_not_generate_condition_wires(self):
        assert _collisions(_out("VCCD_HV_EN", cell_enable=False), _internal("vccd_hv_en_hi")) == []

    def test_internal_does_not_generate_condition_wires(self):
        assert _collisions(_internal("FOO"), _internal("foo_hi")) == []


class TestCaseOnlyCollision:
    def test_names_differing_only_by_case_collide(self):
        errs = _collisions(_out("VCCD_HV_EN"), _internal("vccd_hv_en"))
        assert len(errs) == 1
        assert "identifier 'vccd_hv_en'" in errs[0]

    def test_input_without_debounce_has_no_wire(self):
        # input 只有埠 iEN（區分大小寫）；沒有 wire en，所以不和 internal `en` 撞
        assert _collisions(_inp("EN", deb_enable=False), _internal("en")) == []


class TestDebounceWire:
    def test_debounced_input_collides_with_deb_wire(self):
        errs = _collisions(_inp("EN", deb_enable=True), _internal("en_deb"))
        assert len(errs) == 1
        assert "'en_deb'" in errs[0] and "'EN'" in errs[0]

    def test_input_without_debounce_does_not_generate_deb_wire(self):
        assert _collisions(_inp("EN", deb_enable=False), _internal("en_deb")) == []


class TestFixedNames:
    @pytest.mark.parametrize("name", ["Rst", "Clk_Core", "Pulse_1us"])
    def test_input_colliding_with_fixed_port(self, name):
        errs = _collisions(_inp(name))
        assert len(errs) == 1
        assert f"'{name}'" in errs[0] and f"identifier 'i{name}'" in errs[0]

    def test_output_with_same_name_does_not_collide_with_input_port(self):
        assert _collisions(_out("Rst")) == []

    def test_input_colliding_with_custom_pulse_port(self):
        assert _collisions(_inp("Pulse_X"), pulses=["Pulse_1us", "Pulse_X"])
        assert _collisions(_inp("Pulse_X")) == []

    def test_high_pulse_has_no_port(self):
        assert _collisions(_inp("High"), pulses=["Pulse_1us", "High"]) == []

    @pytest.mark.parametrize("name", ["time", "TIME", "time_isr"])
    def test_wire_named_like_c_time_member_collides(self, name):
        errs = _collisions(_out(name))
        assert len(errs) == 1 and f"'{name}'" in errs[0]

    def test_input_named_time_is_fine(self):
        # input 不是 C 的 struct 成員
        assert _collisions(_inp("time")) == []


class TestVectorUsesBaseName:
    def test_vector_base_derived_wire_collides(self):
        sizes = {"N": 2}
        cfg = dim_config([*dim_group("BUS", "output", ["N"], sizes), _internal("bus_hi")], sizes)
        errs = check_generated_identifier_collisions(cfg)
        assert len(errs) == 1
        assert "'bus_hi'" in errs[0] and "'BUS'" in errs[0]

    def test_vector_elements_are_not_reported_individually(self):
        sizes = {"N": 3}
        cfg = dim_config([*dim_group("BUS", "output", ["N"], sizes), _internal("other")], sizes)
        assert check_generated_identifier_collisions(cfg) == []

    def test_vector_with_no_cell_has_no_condition_wires(self):
        sizes = {"N": 2}
        rails = dim_group("BUS", "output", ["N"], sizes)
        rails[0].cell_enable = False
        assert check_generated_identifier_collisions(dim_config([*rails, _internal("bus_hi")], sizes)) == []


class TestNoFalsePositives:
    def test_distinct_names_pass(self):
        assert _collisions(_inp("EN", deb_enable=True), _out("VOUT"), _internal("MID")) == []

    def test_pair_already_reported_by_safe_name_check_is_not_duplicated(self):
        # FOO[2] 與 FOO_2 由既有的 safe_name 檢查負責，這裡不重複回報
        assert _collisions(_out("FOO[2]"), _out("FOO_2")) == []
