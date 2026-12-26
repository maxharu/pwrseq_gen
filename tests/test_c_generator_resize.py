"""改小維度 `#define` 即可重新編譯：宣告、初始化、GPIO 表、迴圈都引用參數。

用 pcpp（純 Python 的 C 前置處理器）實際展開產出的 .c 檢查巨集結果；它不做編譯。
超出目前大小的讀取（腳位與 struct 成員）固定為 0。
"""
import io
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from pcpp import Preprocessor

from codegen.c_generator import generate_c
from core.config_models import Parameter, PowerRail, PowerSeqConfig
from core.take_rules import ABS_ALLCOL_AND, ABS_ROW, form_to_take
from tests.vector_fixtures import dim_config, dim_group

VAR = "pwrseq_cap_var"


def _gen(rails: list[PowerRail], sizes: dict[str, int]) -> str:
    return generate_c(dim_config(rails, sizes), "pwrseq_cap.c")


def _expand(code: str, **sizes: int) -> str:
    """把指定參數改成新值後展開巨集，回傳壓成單一空白的文字。"""
    for name, value in sizes.items():
        code, n = re.subn(rf"(?m)^(#define {name}\s+)\d+$", rf"\g<1>{value}", code)
        assert n == 1, name
    pp = Preprocessor()
    pp.line_directive = None
    pp.parse(re.sub(r"(?m)^#include.*$", "", code))
    out = io.StringIO()
    pp.write(out)
    assert pp.return_code == 0
    return " ".join(out.getvalue().split())


def _table_pins(expanded: str, base: str) -> list[list[str]]:
    """GPIO 表展開後的腳位巨集名；1 維回傳一列，2 維每個 row 一列。"""
    body = re.search(rf"\b{base}_gpio(?: ?\[[^\]]*\])+ ?= ?(\{{.*?\}}) ?;", expanded).group(1)
    two_dim = re.match(r"\{ ?\{ ?\{", body)
    rows = re.split(r"\} ?\} ?, ?\{ ?\{", body) if two_dim else [body]
    pins = []
    for row in rows:
        ports = re.findall(r"(\w+)_PORT\b", row)
        assert ports == re.findall(r"(\w+)_BIT\b", row)
        pins.append(ports)
    return pins


def _init_rows(expanded: str, base: str) -> list[int]:
    """初始化區塊中該成員每一列的 cell 個數；1 維回傳一列。"""
    start = expanded.index(f".{base} ")
    start = expanded.index("{", start)
    depth = 0
    for end in range(start, len(expanded)):
        depth += {"{": 1, "}": -1}.get(expanded[end], 0)
        if depth == 0:
            break
    body = expanded[start + 1:end]
    level, rows, current = 0, [], 0
    two_dim = re.match(r" ?\{ ?\{", body) is not None
    for i, ch in enumerate(body):
        if ch == "{":
            level += 1
        elif ch == "}":
            level -= 1
            if two_dim and level == 0:
                rows.append(current)
                current = 0
        elif body.startswith(".hi", i):
            current += 1
    return rows if two_dim else [current]


def _owner(take: dict | None, use: str = "level", name: str = "BUS[0]") -> PowerRail:
    """純量輸出 OUT：Hi 條件引用 BUS 的元素。"""
    kwargs = {"depends_on_hi": [name], "depends_on_hi_groups": [[name]],
              "depends_on_hi_use_groups": [[use]]}
    if take is not None:
        kwargs["depends_on_hi_take_groups"] = [[take]]
    return PowerRail("OUT", "output", **kwargs)


def _two_dim_rails(sizes):
    return (dim_group("BUS", "output", ["NR", "NC"], sizes)
            + dim_group("SENSE", "input", ["NR"], sizes)
            + dim_group("WIRE", "internal", ["NR", "NC"], sizes)
            + [PowerRail("LONE", "output")])


def test_declarations_and_loops_reference_the_parameters():
    sizes = {"NR": 2, "NC": 3}
    out = _gen(_two_dim_rails(sizes), sizes)

    assert "_MAX" not in out
    assert "#error" not in out
    assert re.search(r"pwrcell_t bus\s*\[NR\]\[NC\];", out)
    assert re.search(r"UINT8 +wire *\[NR\]\[NC\];", out)
    assert re.search(r"bus_gpio +\[NR\]\[NC\] = \{ PWRSEQ_GRID\(NR, NC, BUS\) +\};", out)
    assert re.search(r"sense_gpio *\[NR\] += \{ PWRSEQ_PINS\(NR, SENSE\) +\};", out)
    assert re.search(r"\.bus\s+= \{ PWRSEQ_REPEAT\(NR, PWRSEQ_CELLS\(NC, 8, 4, 0\)\) \}", out)
    assert "for (UINT8 r = 0; r < NR; r++)" in out


def test_expansion_at_the_exported_size_lists_every_element():
    sizes = {"NR": 2, "NC": 3}
    text = _expand(_gen(_two_dim_rails(sizes), sizes))

    assert "PWRSEQ_" not in text
    assert _init_rows(text, "bus") == [3, 3]
    assert _table_pins(text, "bus") == [["BUS_0", "BUS_1", "BUS_2"], ["BUS_3", "BUS_4", "BUS_5"]]
    assert _table_pins(text, "sense") == [["SENSE_0", "SENSE_1"]]
    assert ".cycle = 8" in text and ".cycle = 4" in text and ".polar = 0" in text


def test_lowering_the_second_dimension_renumbers_the_pins():
    sizes = {"NR": 3, "NC": 4}
    text = _expand(_gen(_two_dim_rails(sizes), sizes), NC=2)

    assert "PWRSEQ_" not in text
    assert _init_rows(text, "bus") == [2, 2, 2]
    assert _table_pins(text, "bus") == [["BUS_0", "BUS_1"], ["BUS_2", "BUS_3"], ["BUS_4", "BUS_5"]]


def test_lowering_the_first_dimension_drops_rows():
    sizes = {"NR": 3, "NC": 4}
    text = _expand(_gen(_two_dim_rails(sizes), sizes), NR=1)

    assert "PWRSEQ_" not in text
    assert _init_rows(text, "bus") == [4]
    assert _table_pins(text, "bus") == [["BUS_0", "BUS_1", "BUS_2", "BUS_3"]]
    assert _table_pins(text, "sense") == [["SENSE_0"]]


def test_one_dimension_vector_follows_its_parameter():
    sizes = {"N": 4}
    code = _gen(dim_group("BUS", "output", ["N"], sizes), sizes)
    for n in (1, 3, 4):
        text = _expand(code, N=n)
        assert "PWRSEQ_" not in text
        assert _init_rows(text, "bus") == [n]
        assert _table_pins(text, "bus") == [[f"BUS_{i}" for i in range(n)]]


def test_size_outside_the_exported_range_leaves_an_unknown_macro():
    sizes = {"N": 2}
    code = _gen(dim_group("BUS", "output", ["N"], sizes), sizes)
    assert "PWRSEQ_CELLS_0" in _expand(code, N=0)
    assert "PWRSEQ_CELLS_3" in _expand(code, N=3)


def test_scalar_only_config_has_no_size_macros():
    cfg = PowerSeqConfig(rails=[PowerRail("OUT", "output")], parameters=[Parameter("N", 2)])
    assert "PWRSEQ_CELL" not in generate_c(cfg, "pwrseq_cap.c")


def test_header_warns_what_lowering_changes():
    sizes = {"NR": 2, "NC": 2}
    out = _gen(dim_group("BUS", "output", ["NR", "NC"], sizes), sizes)
    assert "active-low" in out
    assert "renumbers" in out and "_user.h" in out

    one_dim = _gen(dim_group("BUS", "output", ["N"], {"N": 2}), {"N": 2})
    assert "renumbers" not in one_dim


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


def test_fixed_index_beyond_size_reads_zero_for_pins_and_struct_members():
    sizes = {"N": 4}
    bus = dim_group("BUS", "output", ["N"], sizes)
    pin = _gen(bus + [_owner(form_to_take(ABS_ROW, 2))], sizes)
    assert "(N > 2 && oemgpio_DI_Get(bus_gpio[2].port, bus_gpio[2].pin))" in pin

    member = _gen(bus + [_owner(form_to_take(ABS_ROW, 2), use="hi")], sizes)
    assert f"(N > 2 && {VAR}.bus[2].hi.condition)" in member

    wire = dim_group("BUS", "internal", ["N"], sizes)
    internal = _gen(wire + [_owner(form_to_take(ABS_ROW, 2))], sizes)
    assert f"(N > 2 && {VAR}.bus[2])" in internal


def test_index_zero_needs_no_guard():
    sizes = {"N": 4}
    out = _gen(dim_group("BUS", "output", ["N"], sizes) + [_owner(form_to_take(ABS_ROW, 0))], sizes)
    assert "&& oemgpio_DI_Get" not in out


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


def test_element_named_directly_follows_its_row_and_col():
    # 條件直接寫 BUS[3]（不經 take）：2x2 的 [1][1]，改走 GPIO 表才能跟著重新編號
    sizes = {"NR": 2, "NC": 2}
    rails = dim_group("BUS", "output", ["NR", "NC"], sizes)
    rails.append(_owner(None, name="BUS[3]"))
    out = _gen(rails, sizes)
    assert "(NR > 1 && NC > 1 && oemgpio_DI_Get(bus_gpio[1][1].port, bus_gpio[1][1].pin))" in out
    assert "oemgpio_DI_Get(BUS_3)" not in out


def test_struct_members_and_gpio_tables_are_column_aligned():
    # 型別、名稱、[大小] 各一欄；GPIO 表的 `=` 與結尾 `};` 也對齊
    sizes = {"NR": 2, "NC": 3}
    rails = (dim_group("BUS", "output", ["NR", "NC"], sizes)
             + dim_group("SENSE_LONG", "input", ["NR"], sizes)
             + dim_group("ALL_PRIM_VR_ON", "internal", ["NR"], sizes)
             + [PowerRail("PSU_EN", "output"), PowerRail("MULTI", "internal")])
    out = _gen(rails, sizes)

    assert ("    pwrcell_t bus           [NR][NC];\n"
            "    UINT8     all_prim_vr_on[NR]    ;\n"
            "    pwrcell_t psu_en                ;\n"
            "    UINT8     multi                 ;\n") in out
    assert ("static const pwrseq_gpio_ref_t bus_gpio       [NR][NC] = { PWRSEQ_GRID(NR, NC, BUS)    };\n"
            "static const pwrseq_gpio_ref_t sense_long_gpio[NR]     = { PWRSEQ_PINS(NR, SENSE_LONG) };\n") in out


def test_size_macro_bodies_start_in_one_column():
    sizes = {"NR": 2, "NC": 3}
    out = _gen(_two_dim_rails(sizes), sizes)
    # 名稱與 `(` 之間不能有空白（會變成物件巨集），所以只對齊展開內容
    heads = [re.match(r"#define PWRSEQ_\w+\([^)]*\) +", line)
             for line in out.splitlines() if line.startswith("#define PWRSEQ_") and "(" in line]
    assert heads and all(heads)
    assert len({m.end() for m in heads}) == 1
