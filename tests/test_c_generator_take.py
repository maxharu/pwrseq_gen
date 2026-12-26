"""C generator Step 2：take（維度 vector 引用）與 All 歸約輔助函式。

對應 ROADMAP「進行中（C generator 補齊）」Step 2：
- 單一元素（Same／Specific）→ 直接索引：internal 讀成員、output 讀 GPIO 參考表、cond 讀 `.condition`。
- All 歸約 → static 輔助函式 `pwrseq_<op>_<base>_<use>`：1 維 `(row_start, row_n)`、2 維矩形視窗
  `(row_start, row_n, col_start, col_n)`（Step 4）；只在用到時輸出、同名只輸出一次。
- 逐元素的 C 索引與共用 take 模型（vector_lower.materialize_take）一致。
"""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import pytest

from codegen.c_generator import _CCond, generate_c
from core.cond_ir import Group, Level, resolve_condition
from core.config_models import Parameter, PowerRail, PowerSeqConfig, rail_index
from core.take_rules import (
    ABS_ALLCOL_AND,
    ABS_ROW,
    ROWOFF_ALLCOL_OR,
    ROWOFF_COLOFF,
    ROWOFF_SPEC_COL,
    form_to_take,
)
from core.vector_lower import materialize_take

VAR = "pwrseq_take_var"
FILE = "pwrseq_take.c"


def _vec(base: str, seq_type: str, dims: list[str], sizes: list[int], **kw) -> list[PowerRail]:
    """維度向量：每個元素一條 rail（bit 順序為 row-major）。條件由呼叫端放到 head。"""
    total = 1
    for s in sizes:
        total *= s
    width = "*".join(dims)
    return [PowerRail(f"{base}[{i}]", seq_type, group_base=base, bit_index=i,
                      width_expr=width, dim_params=list(dims), **kw)
            for i in range(total)]


def _cfg(rails: list[PowerRail], params: dict[str, int]) -> PowerSeqConfig:
    return PowerSeqConfig(
        rails=rails,
        parameters=[Parameter(k, v) for k, v in params.items()],
        dimensions=list(params.keys()),
    )


def _scalar_owner(take: dict, base: str = "BUS", use: str = "level") -> PowerRail:
    """純量輸出 OUT：Hi 條件引用 `base[0]` 的元素（take 決定實際元素）。"""
    return PowerRail("OUT", "output", depends_on_hi=[f"{base}[0]"],
                     depends_on_hi_groups=[[f"{base}[0]"]],
                     depends_on_hi_use_groups=[[use]],
                     depends_on_hi_take_groups=[[take]])


def _gen(cfg: PowerSeqConfig) -> str:
    return generate_c(cfg, FILE)


# ---- 單一元素讀取 ----
class TestSingleElement:
    def test_level_of_cell_output_element_reads_gpio_table(self):
        rails = _vec("BUS", "output", ["N"], [4])
        rails.append(_scalar_owner(form_to_take(ABS_ROW, 2)))
        out = _gen(_cfg(rails, {"N": 4}))
        assert "oemgpio_DI_Get(bus_gpio[2].port, bus_gpio[2].pin)" in out

    def test_cond_use_reads_element_condition_member(self):
        rails = _vec("BUS", "output", ["N"], [4])
        rails.append(_scalar_owner(form_to_take(ABS_ROW, 2), use="hi"))
        out = _gen(_cfg(rails, {"N": 4}))
        assert f"{VAR}.bus[2].hi.condition" in out

    def test_internal_element_level_reads_struct_member(self):
        rails = _vec("BUS", "internal", ["N"], [4])
        rails.append(_scalar_owner(form_to_take(ABS_ROW, 2)))
        out = _gen(_cfg(rails, {"N": 4}))
        assert f"{VAR}.bus[2])" in out
        assert "static UINT8 pwrseq_" not in out

    def test_single_element_emits_no_helper(self):
        rails = _vec("BUS", "output", ["N"], [4])
        rails.append(_scalar_owner(form_to_take(ABS_ROW, 1)))
        out = _gen(_cfg(rails, {"N": 4}))
        assert "Take Reduction Helpers" not in out
        assert "static UINT8 pwrseq_" not in out


# ---- All 歸約 → static 輔助函式 ----
class TestAllReduceHelper:
    def _cfg_all(self, op: str, lower: int = 0, upper: int | None = None, base_internal=False):
        rails = _vec("BUS", "internal" if base_internal else "output", ["N"], [4])
        take = {"row": {"kind": "all", "op": op, "lower": lower}}
        if upper is not None:
            take["row"]["upper"] = upper
        rails.append(_scalar_owner(take))
        return _cfg(rails, {"N": 4})

    def test_all_or_calls_helper_with_start_and_count(self):
        out = _gen(self._cfg_all("or"))
        assert "pwrseq_or_bus_level(0, N)" in out  # 整條軸的個數用參數名（Step 4）

    def test_helper_defined_once_before_mainloop(self):
        out = _gen(self._cfg_all("or"))
        sig = "static UINT8 pwrseq_or_bus_level(UINT8 row_start, UINT8 row_n)"
        assert out.count(sig) == 1
        assert out.index(sig) < out.index("void pwrseq_take_mainLoop(void)")

    def test_lower_bound_sets_start_and_count(self):
        out = _gen(self._cfg_all("and", lower=1))
        assert "pwrseq_and_bus_level(1, 3)" in out

    def test_upper_bound_sets_count(self):
        out = _gen(self._cfg_all("and", lower=1, upper=2))
        assert "pwrseq_and_bus_level(1, 2)" in out

    def test_cell_level_helper_reads_gpio_table_per_element(self):
        out = _gen(self._cfg_all("or"))
        assert "oemgpio_DI_Get(bus_gpio[r].port, bus_gpio[r].pin)" in out

    def test_internal_level_helper_reads_struct_member_per_element(self):
        out = _gen(self._cfg_all("or", base_internal=True))
        assert f"if ({VAR}.bus[r]) return 1;" in out

    def test_and_helper_returns_zero_on_first_false(self):
        out = _gen(self._cfg_all("and"))
        assert ("if (!(oemgpio_DI_Get(bus_gpio[r].port, bus_gpio[r].pin))) "
                "return 0;") in out
        assert "    return 1;\n}" in out

    def test_lower_bound_does_not_offset_the_index_twice(self):
        # r 已從 row_start 起算，下標再加 row_start 會越界
        out = _gen(self._cfg_all("or", lower=1))
        assert "for (r = row_start; r < row_start + row_n" in out
        assert "[row_start + r]" not in out

    def test_helper_shared_by_two_owners(self):
        rails = _vec("BUS", "output", ["N"], [4])
        rails.append(_scalar_owner({"row": {"kind": "all", "op": "or"}}))
        second = _scalar_owner({"row": {"kind": "all", "op": "or"}})
        second.name = "OUT2"
        rails.append(second)
        out = _gen(_cfg(rails, {"N": 4}))
        assert out.count("static UINT8 pwrseq_or_bus_level(") == 1
        assert out.count("pwrseq_or_bus_level(0, N)") == 2


# ---- 2 維：row/col 幾何 ----
class TestTwoDim:
    def test_all_col_window_start_follows_row_term(self):
        rails = _vec("BUS", "internal", ["NR", "NC"], [2, 2])
        owner = _vec("OWN", "output", ["NR", "NC"], [2, 2])
        owner[0].depends_on_hi = ["BUS[0]"]
        owner[0].depends_on_hi_groups = [["BUS[0]"]]
        owner[0].depends_on_hi_use_groups = [["level"]]
        owner[0].depends_on_hi_take_groups = [[form_to_take(ROWOFF_ALLCOL_OR, 0, 0)]]
        out = _gen(_cfg(rails + owner, {"NR": 2, "NC": 2}))
        # row 單點（沿迴圈的 r）、col 整條軸（參數名 NC）→ 矩形視窗 (row_start, row_n, col_start, col_n)
        assert "pwrseq_or_bus_level(r, 1, 0, NC)" in out

    def test_two_dim_helper_walks_rectangle_with_nested_index(self):
        rails = _vec("BUS", "output", ["NR", "NC"], [2, 2])
        owner = _vec("OWN", "output", ["NR", "NC"], [2, 2])
        owner[0].depends_on_hi = ["BUS[0]"]
        owner[0].depends_on_hi_groups = [["BUS[0]"]]
        owner[0].depends_on_hi_use_groups = [["level"]]
        owner[0].depends_on_hi_take_groups = [[form_to_take(ROWOFF_ALLCOL_OR, 0, 0)]]
        out = _gen(_cfg(rails + owner, {"NR": 2, "NC": 2}))
        assert ("static UINT8 pwrseq_or_bus_level"
                "(UINT8 row_start, UINT8 row_n, UINT8 col_start, UINT8 col_n)") in out
        assert "oemgpio_DI_Get(bus_gpio[r][c].port, bus_gpio[r][c].pin)" in out
        assert "[row_start + r]" not in out

    def test_scalar_owner_fixed_row_all_col_calls_window_helper(self):
        # 純量 owner 沒有迴圈：固定 row 索引直接進視窗的 row_start，col 整條軸用參數名 NC
        rails = _vec("BUS", "output", ["NR", "NC"], [2, 3])
        rails.append(_scalar_owner(form_to_take(ABS_ALLCOL_AND, 1, 0)))
        out = _gen(_cfg(rails, {"NR": 2, "NC": 3}))
        assert "pwrseq_and_bus_level(1, 1, 0, NC)" in out

    def test_scalar_owner_fixed_row_all_col_honors_col_bounds(self):
        rails = _vec("BUS", "output", ["NR", "NC"], [2, 3])
        rails.append(_scalar_owner(form_to_take(ABS_ALLCOL_AND, 1, 1, upper=2)))
        out = _gen(_cfg(rails, {"NR": 2, "NC": 3}))
        assert "pwrseq_and_bus_level(1, 1, 1, 2)" in out

    def test_row_col_offset_element_index_in_loop(self):
        rails = _vec("BUS", "output", ["NR", "NC"], [2, 2])
        owner = _vec("OWN", "output", ["NR", "NC"], [2, 2])
        owner[0].depends_on_hi = ["BUS[0]"]
        owner[0].depends_on_hi_groups = [["BUS[0]"]]
        owner[0].depends_on_hi_use_groups = [["level"]]
        owner[0].depends_on_hi_take_groups = [[form_to_take(ROWOFF_COLOFF, 0, 0)]]
        out = _gen(_cfg(rails + owner, {"NR": 2, "NC": 2}))
        assert "bus_gpio[r][c].port" in out
        assert "(i / 2)" not in out

    def test_scalar_relative_index_without_loop_is_rejected(self):
        rails = _vec("BUS", "output", ["N"], [4])
        owner = _scalar_owner(form_to_take(ABS_ROW, 0))
        owner.depends_on_hi_take_groups = [[{"row": {"kind": "specific", "index": "gv_row-1"}}]]
        n2r = rail_index(rails + [owner])
        item = resolve_condition(owner, "hi", n2r).groups[0].items[0]
        with pytest.raises(ValueError):
            item.accept(_CCond(VAR, n2r, params=[Parameter("N", 4)]))


# ---- 與共用 take 模型一致（Q6）：C 的索引 == materialize_take 的葉元素 ----
def _eval_c_index(text: str, ncols: int = 1) -> int:
    """取出 bus_gpio[..] 或 bus[..] 的下標（1 個或 2 個）求值，回傳 row-major 的扁平索引。

    只含整數與 + - * // % 的受控字串；2 維為 [row][col] → row*ncols + col。
    """
    m = re.search(r"(?:bus_gpio|pwrseq_take_var\.bus)((?:\[[^\]]+\])+)", text)
    assert m, text
    subs = [int(eval(s.replace("/", "//"))) for s in re.findall(r"\[([^\]]+)\]", m.group(1))]
    return subs[0] if len(subs) == 1 else subs[0] * ncols + subs[1]


class TestConsistencyWithSharedModel:
    @pytest.mark.parametrize("form,n,m", [
        (ROWOFF_COLOFF, 0, 0),
        (ROWOFF_SPEC_COL, 0, 1),
    ])
    def test_element_index_matches_materialize_take(self, form, n, m):
        params = {"NR": 2, "NC": 2}
        bus = _vec("BUS", "output", ["NR", "NC"], [2, 2])
        owner = _vec("OWN", "output", ["NR", "NC"], [2, 2])
        owner[0].depends_on_hi = ["BUS[0]"]
        owner[0].depends_on_hi_groups = [["BUS[0]"]]
        owner[0].depends_on_hi_use_groups = [["level"]]
        owner[0].depends_on_hi_take_groups = [[form_to_take(form, n, m)]]
        cfg = _cfg(bus + owner, params)
        n2r = rail_index(cfg.rails)
        item = resolve_condition(owner[0], "hi", n2r).groups[0].items[0]
        for r in range(2):
            for c in range(2):
                text = item.accept(_CCond(VAR, n2r, params=cfg.parameters,
                                          row_c=str(r), col_c=str(c)))
                leaf = materialize_take(item, params, r, c)
                assert isinstance(leaf, Level)
                want = int(leaf.name[len("BUS["):-1])
                assert _eval_c_index(text, ncols=2) == want, (r, c, text)

    def test_all_col_window_matches_materialize_take_group(self):
        params = {"NR": 2, "NC": 2}
        bus = _vec("BUS", "output", ["NR", "NC"], [2, 2])
        owner = _vec("OWN", "output", ["NR", "NC"], [2, 2])
        owner[0].depends_on_hi = ["BUS[0]"]
        owner[0].depends_on_hi_groups = [["BUS[0]"]]
        owner[0].depends_on_hi_use_groups = [["level"]]
        owner[0].depends_on_hi_take_groups = [[form_to_take(ROWOFF_ALLCOL_OR, 0, 0)]]
        cfg = _cfg(bus + owner, params)
        n2r = rail_index(cfg.rails)
        item = resolve_condition(owner[0], "hi", n2r).groups[0].items[0]
        for r in range(2):
            text = item.accept(_CCond(VAR, n2r, params=cfg.parameters,
                                      row_c=str(r), col_c="0", helpers={}))
            m = re.search(r"pwrseq_or_bus_level\((.+), (.+), (.+), (.+)\)$", text)
            assert m, text
            row_start, row_n, col_start, col_n = (int(eval(g, {}, params)) for g in m.groups())
            group = materialize_take(item, params, r, 0)
            assert isinstance(group, Group)
            want = [int(leaf.name[len("BUS["):-1]) for leaf in group.items]
            got = [row * params["NC"] + col
                   for row in range(row_start, row_start + row_n)
                   for col in range(col_start, col_start + col_n)]
            assert got == want
