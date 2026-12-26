"""C generator Step 4：2 維向量輸出成 `[row][col]`，陣列大小與迴圈上限使用參數名。

對應 ROADMAP「進行中（C generator 補齊）」Step 4：
- 2 維：結構成員、static 初始化、`pwrcell_Init`、`pwrcell_handle`、GPIO 表、條件迴圈、no-cell 驅動、
  take 讀取、slice 述詞全部以 `[row][col]` 表示；迴圈為巢狀 `for (r…) for (c…)`。
- 陣列大小與迴圈上限取 `dim_params` 的參數名（`[NR][NC]`、`r < N`），不展開成數字。
- GPIO 巨集名維持流水號（`VV_0_PORT…`），表依 row-major 排成二維。
"""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from codegen.c_generator import generate_c
from core.config_models import ConditionConfig, PowerRail
from core.take_rules import REL_ROW, ROWOFF_SPEC_COL, form_to_take
from tests.vector_fixtures import dim_config, dim_group

VAR = "pwrseq_2d_var"
FILE = "pwrseq_2d.c"
SIZES = {"NR": 2, "NC": 3}


def _vv(seq_type: str = "output", cond: ConditionConfig | None = None, base: str = "VV") -> list[PowerRail]:
    return dim_group(base, seq_type, ["NR", "NC"], SIZES, cond)


def _gen(rails: list[PowerRail], sizes: dict[str, int] | None = None) -> str:
    return generate_c(dim_config(rails, sizes or SIZES), FILE)


def _init_body(out: str) -> str:
    """`pwrseq_2d_Init` 函式本體（不含最外層大括號後的結尾）。"""
    return out.split("void pwrseq_2d_Init(void)")[1].split("\n}\n")[0]


def _line_index(out: str, needle: str) -> int:
    for idx, line in enumerate(out.splitlines()):
        if needle in line:
            return idx
    raise AssertionError(f"missing line containing {needle!r}")


# ---- 宣告、初始化、GPIO 表 ----
class TestTwoDimDeclarations:
    def test_struct_member_is_two_dimensional_with_parameter_names(self):
        out = _gen(_vv())
        assert "pwrcell_t vv[NR_MAX][NC_MAX];" in out
        assert "vv[6]" not in out

    def test_static_initializer_uses_row_col(self):
        out = _gen(_vv())
        assert ".vv[0][0]" in out
        assert ".vv[1][2]" in out
        assert ".vv[5]" not in out

    def test_init_uses_nested_for_loop(self):
        init = _init_body(_gen(_vv()))
        assert ("    for (UINT8 r = 0; r < NR; r++)\n"
                "        for (UINT8 c = 0; c < NC; c++)\n"
                f"            pwrcell_Init(&{VAR}.vv[r][c]);") in init
        assert "vv[0][0]" not in init
        assert "vv[1][2]" not in init

    def test_init_keeps_rails_order_and_aligns_scalars_independently(self):
        # 純量 A、向量 VV、純量 B：迴圈位於向量第一個元素原本的位置；
        # 純量行只依純量成員名對齊（不被 vv[1][2] 這類向量元素名撐寬）。
        rails = [PowerRail("A", "output")] + _vv() + [PowerRail("B", "output")]
        init = _init_body(_gen(rails))
        a_line = _line_index(init, f"pwrcell_Init(&{VAR}.a);")
        loop_line = _line_index(init, "for (UINT8 r = 0; r < NR; r++)")
        b_line = _line_index(init, f"pwrcell_Init(&{VAR}.b);")
        assert a_line < loop_line < b_line

    def test_gpio_table_is_two_dimensional_one_row_per_line(self):
        out = _gen(_vv())
        table = (
            "static const pwrseq_gpio_ref_t vv_gpio[NR_MAX][NC_MAX] = {\n"
            "    { { VV_0_PORT, VV_0_BIT }, { VV_1_PORT, VV_1_BIT }, { VV_2_PORT, VV_2_BIT } },\n"
            "    { { VV_3_PORT, VV_3_BIT }, { VV_4_PORT, VV_4_BIT }, { VV_5_PORT, VV_5_BIT } }\n"
            "};"
        )
        assert table in out

    def test_internal_vector_is_two_dimensional_uint8(self):
        out = _gen(_vv("internal", base="W"))
        assert "UINT8 w[NR_MAX][NC_MAX];" in out


# ---- 迴圈 ----
class TestTwoDimLoops:
    def test_condition_loop_is_nested_and_uses_row_col(self):
        out = _gen(_vv(cond=ConditionConfig(depends_on_hi_groups=[["__HIGH__"]])))
        r_line = _line_index(out, "for (UINT8 r = 0; r < NR; r++)")
        c_line = _line_index(out, "for (UINT8 c = 0; c < NC; c++)")
        assert r_line < c_line
        assert f"{VAR}.vv[r][c].hi.condition" in out

    def test_handle_loop_passes_row_col_and_gpio_table_entry(self):
        out = _gen(_vv())
        assert (f"pwrcell_handle(&{VAR}.vv[r][c], ") in out
        assert "vv_gpio[r][c].port, vv_gpio[r][c].pin" in out

    def test_no_flat_index_left_in_output(self):
        out = _gen(_vv(cond=ConditionConfig(depends_on_hi_groups=[["__HIGH__"]])))
        assert "vv[i]" not in out
        assert "(i / " not in out
        assert "(i % " not in out

    def test_internal_assignment_uses_row_col(self):
        out = _gen(_vv("internal", ConditionConfig(depends_on_hi_groups=[["__HIGH__"]]), base="W"))
        assert f"{VAR}.w[r][c] = (1);" in out

    def test_no_cell_output_drives_through_two_dimensional_table(self):
        vv = _vv("output", ConditionConfig(depends_on_hi_groups=[["__HIGH__"]]), base="NV")
        for rail in vv:
            rail.cell_enable = False
        out = _gen(vv)
        assert "static const pwrseq_gpio_ref_t nv_gpio[NR_MAX][NC_MAX] = {" in out
        assert "oemgpio_DO_High(nv_gpio[r][c].port, nv_gpio[r][c].pin)" in out
        assert "oemgpio_DO_Low(nv_gpio[r][c].port, nv_gpio[r][c].pin)" in out
        assert "pwrcell_t nv" not in out


# ---- 引用：單一元素與 take ----
class TestTwoDimReferences:
    def test_direct_condition_reference_uses_row_col(self):
        out_rail = PowerRail("OUT", "output", depends_on_hi=["VV[5]"],
                             depends_on_hi_groups=[["VV[5]"]], depends_on_hi_use_groups=[["hi"]])
        out = _gen(_vv() + [out_rail])
        assert f"{VAR}.vv[1][2].hi.condition" in out

    def test_internal_level_reference_uses_row_col(self):
        out_rail = PowerRail("OUT", "output", depends_on_hi=["W[4]"],
                             depends_on_hi_groups=[["W[4]"]], depends_on_hi_use_groups=[["level"]])
        out = _gen(_vv("internal", base="W") + [out_rail])
        assert f"{VAR}.w[1][1]" in out

    def test_take_with_row_offset_reads_nested_index(self):
        owner = _vv(base="OWN")
        owner[0].depends_on_hi = ["BUS[0]"]
        owner[0].depends_on_hi_groups = [["BUS[0]"]]
        owner[0].depends_on_hi_use_groups = [["level"]]
        owner[0].depends_on_hi_take_groups = [[form_to_take(ROWOFF_SPEC_COL, -1, 1)]]
        out = _gen(_vv(base="BUS") + owner)
        assert "bus_gpio[r-1][1].port" in out

    def test_two_dim_owner_reading_one_dim_base_uses_row_loop_variable(self):
        bus = dim_group("BUS", "output", ["NR"], SIZES)
        owner = _vv(base="OWN")
        owner[0].depends_on_hi = ["BUS[0]"]
        owner[0].depends_on_hi_groups = [["BUS[0]"]]
        owner[0].depends_on_hi_use_groups = [["level"]]
        owner[0].depends_on_hi_take_groups = [[form_to_take(REL_ROW, 0)]]
        out = _gen(bus + owner)
        assert "bus_gpio[r].port" in out
        assert re.search(r"pwrcell_t bus\[NR_MAX\]\s*;", out)  # 成員宣告會依最長名稱補空白對齊
