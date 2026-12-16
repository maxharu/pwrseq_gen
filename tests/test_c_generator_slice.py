"""C generator Step 3：output 條件 slice（row／col）→ `if / else if / else` 鏈。

對應 ROADMAP「進行中（C generator 補齊）」Step 3：
- slice 群組依序為 `if / else if`，else（扁平條件）恆在最後；三個 kind 共用同一組述詞。
- 在代表 N 下不可達的 slice 群組不輸出（Q16 a）；全部不可達時與不切片的輸出位元組相同。
- 每個元素實際選中的分支，與共用模型 `branch_source`（Verilog／Sim／Draw.io 同源）一致。
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import pytest

from codegen.c_generator import _CCond, _slice_branches, generate_c
from core.cond_ir import resolve_condition
from core.config_models import ConditionConfig, Parameter, PowerRail, PowerSeqConfig, SliceGroup, rail_index
from core.vector_lower import branch_source

VAR = "pwrseq_sl_var"
FILE = "pwrseq_sl.c"


def _vec(base: str, seq_type: str, dims: list[str], sizes: list[int], **kw) -> list[PowerRail]:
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


def _slice_rows(head: PowerRail, rows: list[int], axis: str = "row", cond_groups=None) -> None:
    """把 head 的 slice 群組設成：rows 命中時 Hi 依賴 cond_groups（預設 __HIGH__ 常數）。"""
    head.cond.slices = [SliceGroup(rows=rows, axis=axis, cond=ConditionConfig(
        depends_on_hi_groups=cond_groups or [["__HIGH__"]]))]


def _row_cfg(rows: list[int], seq_type: str = "output", **kw) -> PowerSeqConfig:
    """EN(input) + 4 元素 1D 向量 FOO；head 的 else Hi 依賴 EN，rows 命中時 Hi 為常數 1。"""
    rails = [PowerRail("EN", seq_type="input")]
    foo = _vec("FOO", seq_type, ["N"], [4], **kw)
    foo[0].depends_on_hi_groups = [["EN"]]
    if rows:
        _slice_rows(foo[0], rows)
    rails += foo
    return _cfg(rails, {"N": 4})


def _line_index(out: str, needle: str) -> int:
    for idx, line in enumerate(out.splitlines()):
        if needle in line:
            return idx
    raise AssertionError(f"missing line containing {needle!r}")


# ---- 1D row：cell 向量 ----
class TestRowChainCellVector:
    def test_loop_emits_if_else_chain_on_row(self):
        out = generate_c(_row_cfg([0]), FILE)
        assert "if (i == 0)" in out
        assert "else" in out
        assert _line_index(out, "if (i == 0)") < _line_index(out, "else")

    def test_each_branch_assigns_all_three_conditions(self):
        out = generate_c(_row_cfg([0]), FILE)
        # 兩個分支 × 三個 kind = 六行條件賦值（else 扁平條件也完整三行）。
        assert out.count(f"{VAR}.foo[i].hi.condition") == 2
        assert out.count(f"{VAR}.foo[i].lo.condition") == 2
        assert out.count(f"{VAR}.foo[i].force.condition") == 2

    def test_slice_branch_uses_its_own_condition(self):
        out = generate_c(_row_cfg([0]), FILE)
        assert f"{VAR}.foo[i].hi.condition    = (1);" in out
        assert f"{VAR}.foo[i].hi.condition    = (oemgpio_DI_Get(EN));" in out

    def test_multiple_rows_joined_with_or(self):
        out = generate_c(_row_cfg([0, 2]), FILE)
        assert "if (i == 0 || i == 2)" in out

    def test_unreachable_group_emits_nothing(self):
        # N=4：row 7 不可達 → 與完全不切片的輸出位元組相同（Q16 a）。
        assert generate_c(_row_cfg([7]), FILE) == generate_c(_row_cfg([]), FILE)

    def test_partially_reachable_keeps_only_reachable_rows(self):
        out = generate_c(_row_cfg([1, 7]), FILE)
        assert "if (i == 1)" in out
        assert "i == 7" not in out


# ---- 其他 kind：internal 向量、no-cell 向量 ----
class TestRowChainOtherKinds:
    def test_internal_vector_chain_assigns_uint8_elements(self):
        out = generate_c(_row_cfg([0], seq_type="internal"), FILE)
        assert "if (i == 0)" in out
        assert f"{VAR}.foo[i] = (1);" in out
        assert f"{VAR}.foo[i] = (oemgpio_DI_Get(EN));" in out

    def test_no_cell_vector_chain_drives_per_branch(self):
        out = generate_c(_row_cfg([0], cell_enable=False), FILE)
        assert "if (i == 0)" in out
        drives = [ln for ln in out.splitlines() if "oemgpio_DO_High(foo_gpio[i].port" in ln]
        assert len(drives) == 2


# ---- 2 維：row 與 col 軸 ----
class TestTwoDimAxes:
    def _cfg2(self, rows: list[int], axis: str) -> PowerSeqConfig:
        rails = [PowerRail("EN", seq_type="input")]
        vv = _vec("VV", "output", ["NR", "NC"], [2, 4], depends_on_hi_groups=[["EN"]])
        _slice_rows(vv[0], rows, axis=axis)
        rails += vv
        return _cfg(rails, {"NR": 2, "NC": 4})

    def test_col_axis_uses_col_term(self):
        out = generate_c(self._cfg2([0], "col"), FILE)
        assert "if (c == 0)" in out
        assert "(i % 4)" not in out

    def test_row_axis_uses_row_term(self):
        out = generate_c(self._cfg2([1], "row"), FILE)
        assert "if (r == 1)" in out
        assert "(i / 4)" not in out


# ---- 共用模型一致性：每個元素選中的 C 分支 == branch_source 的分支 ----
class TestConsistencyWithSharedModel:
    @pytest.mark.parametrize("dims,sizes,params,axis,rows", [
        (["N"], [4], {"N": 4}, "row", [0, 2]),
        (["NR", "NC"], [2, 3], {"NR": 2, "NC": 3}, "row", [1]),
        (["NR", "NC"], [2, 3], {"NR": 2, "NC": 3}, "col", [0, 2]),
    ])
    def test_selected_branch_matches_branch_source(self, dims, sizes, params, axis, rows):
        rails = [PowerRail("EN", seq_type="input")]
        vec = _vec("VV", "output", dims, sizes, depends_on_hi_groups=[["EN"]])
        _slice_rows(vec[0], rows, axis=axis, cond_groups=[["EN"]])
        rails += vec
        cfg = _cfg(rails, params)
        n2r = rail_index(cfg.rails)
        head = n2r["VV"]
        two_d = len(dims) == 2
        for bit in range(vec[-1].bit_index + 1):
            r, c = (bit // sizes[-1], bit % sizes[-1]) if two_d else (bit, None)
            renderer = _CCond(VAR, n2r, params=cfg.parameters,
                              row_c=str(r), col_c=None if c is None else str(c), helpers={})
            selected = None
            for pred, payload in _slice_branches(head, ("hi",), n2r, renderer, cfg.parameters):
                if pred is None or eval(pred.replace("||", "or")):  # C 的 || 對應 Python 的 or（字面索引）
                    selected = payload["hi"]
                    break
            src = branch_source(head, r, c)
            assert selected == resolve_condition(src, "hi", n2r).accept(renderer), (r, c)


# ---- 守門翻正：C 不再因 slice 丟 NotImplementedError ----
class TestCNoLongerGuardsSlices:
    def test_generate_c_accepts_slices(self):
        generate_c(_row_cfg([0]), FILE)  # 不應拋出例外
