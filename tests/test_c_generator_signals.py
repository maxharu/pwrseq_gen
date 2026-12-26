"""C generator Step 1：internal、no-cell output 與維度向量條件迴圈化。

對應 ROADMAP「進行中（C generator 補齊）」Step 1：
- internal（純量／向量）：struct 成員 + 依 rails 順序的條件賦值（不排序）。
- no-cell output：每拍依 Hi 條件驅動腳位，不經 pwrcell。
- 維度向量：條件以 head（bit0）為準、以 `for` 迴圈輸出（非 head bit 的條件不生效）。
"""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from codegen.c_generator import _CCond, generate_c
from core.cond_ir import resolve_condition
from core.config_models import Parameter, PowerRail, PowerSeqConfig, rail_index

VAR = "pwrseq_sig_var"
FILE = "pwrseq_sig.c"


def _gen(cfg: PowerSeqConfig) -> str:
    return generate_c(cfg, FILE)


def _dim_cfg(rails: list[PowerRail]) -> PowerSeqConfig:
    return PowerSeqConfig(rails=rails, parameters=[Parameter("N", 2)], dimensions=["N"])


def _elems(base: str, seq_type: str, n: int, head_kw: dict | None = None, **kw) -> list[PowerRail]:
    """維度向量元素：條件只放 head（bit0），其餘 bit 與 head 共用同一條件。"""
    rails = []
    for i in range(n):
        extra = dict(head_kw or {}) if i == 0 else {}
        rails.append(PowerRail(f"{base}[{i}]", seq_type, group_base=base, bit_index=i,
                               width_expr="N", dim_params=["N"], **extra, **kw))
    return rails


def _line_index(out: str, needle: str) -> int:
    for idx, line in enumerate(out.splitlines()):
        if needle in line:
            return idx
    raise AssertionError(f"missing line containing {needle!r}")


# ---- internal（純量） ----
class TestInternalScalar:
    def _cfg(self, out_first: bool) -> PowerSeqConfig:
        out_rail = PowerRail("OUT", "output", depends_on_hi=["W"])
        w_rail = PowerRail("W", "internal", depends_on_hi=["A"])
        rails = [PowerRail("A", seq_type="input"), out_rail, w_rail] if out_first \
            else [PowerRail("A", seq_type="input"), w_rail, out_rail]
        return PowerSeqConfig(rails=rails)

    def test_struct_member_and_assignment_emitted(self):
        out = _gen(self._cfg(out_first=False))
        assert re.search(r"    UINT8 +w *;", out)
        assert f"{VAR}.w = ((i_A));" in out

    def test_output_reads_internal_as_variable_not_gpio(self):
        out = _gen(self._cfg(out_first=False))
        assert f"{VAR}.w)" in out
        assert "i_W" not in out

    def test_assignments_follow_rails_order_without_sorting(self):
        # OUT 先宣告、讀取 W；W 後寫入 → 依 rails 順序寫，讀到上一拍的值（預期，不排序）。
        out = _gen(self._cfg(out_first=True))
        assert _line_index(out, ".out.hi.condition") < _line_index(out, "w = ((i_A));")


# ---- no-cell output（純量） ----
class TestNoCellOutputScalar:
    def _cfg(self) -> PowerSeqConfig:
        return PowerSeqConfig(rails=[
            PowerRail("A", seq_type="input"),
            PowerRail("NC", "output", cell_enable=False, depends_on_hi=["A"]),
            PowerRail("OUT", "output", depends_on_hi=["NC"]),
        ])

    def test_drives_pin_each_pass_without_pwrcell(self):
        out = _gen(self._cfg())
        drive = [ln for ln in out.splitlines() if "o_NC = 1;" in ln]
        assert len(drive) == 1
        assert drive[0].lstrip().startswith("if (")
        assert "i_A" in drive[0]
        assert "else o_NC = 0;" in out

    def test_no_struct_member_or_handle_for_no_cell_output(self):
        out = _gen(self._cfg())
        assert "pwrcell_t nc" not in out
        assert f"&{VAR}.nc" not in out
        assert not any("pwrcell_handle(" in ln and "NC" in ln for ln in out.splitlines())

    def test_reference_to_no_cell_output_reads_level(self):
        out = _gen(self._cfg())
        assert f"{VAR}.out.hi.condition" in out
        assert "(o_NC)" in out


# ---- 維度向量：head 為準、迴圈輸出 ----
class TestDimVectorLoops:
    def test_cell_vector_loop_uses_head_condition_only(self):
        rails = [PowerRail("EN", seq_type="input")]
        rails += _elems("VOUT", "output", 2,
                        head_kw=dict(depends_on_hi_groups=[["EN"]]))
        rails[-1].depends_on_force_groups = [["EN"]]  # bit1 自己的 force：不生效
        out = _gen(_dim_cfg(rails))
        assert "for (UINT8 r = 0; r < N; r++)" in out
        assert "vout[r].force.condition" in out
        assert "vout[1].force" not in out
        assert "vout[0].hi" not in out

    def test_cell_vector_loop_body_matches_render_of_head_tree(self):
        rails = [PowerRail("EN", seq_type="input")]
        rails += _elems("VOUT", "output", 2, head_kw=dict(depends_on_hi_groups=[["EN"]]))
        cfg = _dim_cfg(rails)
        expected = resolve_condition(rails[1], "hi", rail_index(cfg.rails)).accept(
            _CCond(VAR, rail_index(cfg.rails)))
        out = _gen(cfg)
        assert f"{VAR}.vout[r].hi.condition" in out
        assert expected in out

    def test_internal_vector_is_uint8_array_with_loop(self):
        rails = [PowerRail("EN", seq_type="input")]
        rails += _elems("W", "internal", 2, head_kw=dict(depends_on_hi_groups=[["EN"]]))
        rails.append(PowerRail("OUT", "output", depends_on_hi=["EN"]))
        out = _gen(_dim_cfg(rails))
        assert re.search(r"UINT8 +w *\[N\];", out)
        assert "for (UINT8 r = 0; r < N; r++)" in out
        assert f"{VAR}.w[r] = ((i_EN));" in out

    def test_no_cell_vector_drives_through_gpio_table_loop(self):
        rails = [PowerRail("EN", seq_type="input")]
        rails += _elems("NV", "output", 2, head_kw=dict(depends_on_hi_groups=[["EN"]]),
                        cell_enable=False)
        out = _gen(_dim_cfg(rails))
        assert "static volatile uint32_t* const nv_gpio[N] = " in out
        assert "for (UINT8 r = 0; r < N; r++)" in out
        drive = [ln for ln in out.splitlines() if "*nv_gpio[r] = 1;" in ln]
        assert len(drive) == 1
        assert "i_EN" in drive[0]
        assert "else *nv_gpio[r] = 0;" in out
