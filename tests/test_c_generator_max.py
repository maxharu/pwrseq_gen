"""C 匯出的維度上限：陣列用 `<參數>_MAX` 宣告、迴圈用 `<參數>`，改小 `#define` 即可重新編譯。

超出目前大小的腳位讀取固定為 0；範圍歸約只算到目前大小。
"""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from codegen.c_generator import generate_c
from core.config_models import Parameter, PowerRail, PowerSeqConfig
from core.take_rules import ABS_ALLCOL_AND, ABS_ROW, form_to_take
from tests.vector_fixtures import dim_config, dim_group

VAR = "pwrseq_cap_var"


def _gen(rails: list[PowerRail], sizes: dict[str, int]) -> str:
    return generate_c(dim_config(rails, sizes), "pwrseq_cap.c")


def _owner(take: dict, use: str = "level") -> PowerRail:
    """純量輸出 OUT：Hi 條件依 take 引用 BUS 的元素。"""
    return PowerRail("OUT", "output", depends_on_hi=["BUS[0]"], depends_on_hi_groups=[["BUS[0]"]],
                     depends_on_hi_use_groups=[[use]], depends_on_hi_take_groups=[[take]])


def test_arrays_use_max_and_loops_use_the_adjustable_size():
    sizes = {"NR": 2, "NC": 3}
    rails = dim_group("BUS", "output", ["NR", "NC"], sizes) + dim_group("WIRE", "internal", ["NR"], sizes)
    out = _gen(rails, sizes)

    assert re.search(r"#define NR_MAX\s+2\b", out)
    assert re.search(r"#define NC_MAX\s+3\b", out)
    assert re.search(r"#define NR\s+2\b", out)
    assert re.search(r"pwrcell_t bus\[NR_MAX\]\[NC_MAX\]\s*;", out)
    assert "UINT8 wire[NR_MAX];" in out
    assert "static const pwrseq_gpio_ref_t bus_gpio[NR_MAX][NC_MAX] = {" in out
    assert "for (UINT8 r = 0; r < NR; r++)" in out
    assert "for (UINT8 c = 0; c < NC; c++)" in out
    assert "r < NR_MAX" not in out


def test_size_outside_one_to_max_stops_the_build():
    out = _gen(dim_group("BUS", "output", ["N"], {"N": 2}), {"N": 2})
    assert "#if N < 1 || N > N_MAX\n#error \"N must be 1..N_MAX\"\n#endif" in out
    assert "active-low" in out  # 改小前要檢查的提醒


def test_scalar_only_config_has_no_max_macro():
    cfg = PowerSeqConfig(rails=[PowerRail("OUT", "output")], parameters=[Parameter("N", 2)])
    out = generate_c(cfg, "pwrseq_cap.c")
    assert "_MAX" not in out
    assert "#error" not in out


def test_range_reduction_stops_at_the_current_size():
    sizes = {"N": 4}
    rails = dim_group("BUS", "output", ["N"], sizes)
    rails.append(_owner({"row": {"kind": "all", "op": "or", "lower": 1}}))
    out = _gen(rails, sizes)
    assert "for (r = row_start; r < row_start + row_n && r < N; r++)" in out


def test_window_reduction_stops_at_both_current_sizes():
    sizes = {"NR": 2, "NC": 3}
    rails = dim_group("BUS", "output", ["NR", "NC"], sizes)
    rails.append(_owner(form_to_take(ABS_ALLCOL_AND, 1, 0)))
    out = _gen(rails, sizes)
    assert "for (r = row_start; r < row_start + row_n && r < NR; r++)" in out
    assert "for (c = col_start; c < col_start + col_n && c < NC; c++)" in out
    # 固定 row 超出目前大小時整個結果為 0（不是空集合的 AND＝1）
    assert "(NR > 1 && pwrseq_and_bus_level(1, 1, 0, NC))" in out


def test_fixed_pin_index_beyond_size_reads_zero():
    sizes = {"N": 4}
    rails = dim_group("BUS", "output", ["N"], sizes) + [_owner(form_to_take(ABS_ROW, 2))]
    out = _gen(rails, sizes)
    assert "(N > 2 && oemgpio_DI_Get(bus_gpio[2].port, bus_gpio[2].pin))" in out


def test_index_zero_and_struct_reads_need_no_guard():
    sizes = {"N": 4}
    zero = _gen(dim_group("BUS", "output", ["N"], sizes) + [_owner(form_to_take(ABS_ROW, 0))], sizes)
    assert "&& oemgpio_DI_Get" not in zero

    member = _gen(dim_group("BUS", "output", ["N"], sizes) + [_owner(form_to_take(ABS_ROW, 2), use="hi")], sizes)
    assert f"{VAR}.bus[2].hi.condition" in member
    assert "N > 2" not in member


def test_relative_index_is_guarded_only_when_it_can_pass_the_end():
    sizes = {"N": 4}
    for index, guarded in (("gv_row+1", True), ("gv_row-1", False), ("gv_row", False)):
        own = dim_group("OWN", "output", ["N"], sizes)
        own[0].depends_on_hi = ["BUS[0]"]
        own[0].depends_on_hi_groups = [["BUS[0]"]]
        own[0].depends_on_hi_use_groups = [["level"]]
        own[0].depends_on_hi_take_groups = [[{"row": {"kind": "specific", "index": index}}]]
        out = _gen(dim_group("BUS", "output", ["N"], sizes) + own, sizes)
        c_index = index.replace("gv_row", "r")
        read = f"oemgpio_DI_Get(bus_gpio[{c_index}].port, bus_gpio[{c_index}].pin)"
        assert read in out
        assert (f"({c_index} < N && {read})" in out) is guarded, index


def test_loop_variable_is_guarded_when_owner_and_base_use_different_sizes():
    # OWN[M] 讀 BUS[N]：只調小 N 時，r 仍會走到 M
    sizes = {"M": 4, "N": 4}
    own = dim_group("OWN", "output", ["M"], sizes)
    own[0].depends_on_hi = ["BUS[0]"]
    own[0].depends_on_hi_groups = [["BUS[0]"]]
    own[0].depends_on_hi_use_groups = [["level"]]
    own[0].depends_on_hi_take_groups = [[{"row": {"kind": "same"}}]]
    out = _gen(dim_group("BUS", "output", ["N"], sizes) + own, sizes)
    assert "(r < N && oemgpio_DI_Get(bus_gpio[r].port, bus_gpio[r].pin))" in out


def test_element_named_directly_in_a_condition_is_guarded_too():
    # 條件直接寫 BUS[3]（不經 take）讀的是固定腳位巨集；2x2 的 [1][1]
    sizes = {"NR": 2, "NC": 2}
    rails = dim_group("BUS", "output", ["NR", "NC"], sizes)
    rails.append(PowerRail("OUT", "output", depends_on_hi=["BUS[3]"], depends_on_hi_groups=[["BUS[3]"]]))
    out = _gen(rails, sizes)
    assert "(NR > 1 && NC > 1 && oemgpio_DI_Get(BUS_3))" in out
