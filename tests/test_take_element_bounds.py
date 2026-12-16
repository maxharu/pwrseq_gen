"""validator：gv 相對式 take 的越界檢查（Q15 c_only）。

只檢查「實際被分支管轄的元素」所引用的索引：未被 slice 覆蓋、gv 偏移後落在維度外者報錯。
固定索引（純數字）的越界仍由 check_take_bounds 負責；此檢查不涉及 slice 警告（check_slice_reachability）。
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.config_models import ConditionConfig, Parameter, PowerRail, PowerSeqConfig, SliceGroup
from core.take_rules import REL_ROW, ROWOFF_COLOFF, form_to_take
from core.validator import check_take_element_bounds, validate


def _sigb_rails(n: int, dims: list[str], width: str) -> list[PowerRail]:
    return [PowerRail(f"SIGB[{i}]", "output", group_base="SIGB", bit_index=i,
                      width_expr=width, dim_params=list(dims)) for i in range(n)]


def _ripple_cfg(row0_covered: bool) -> PowerSeqConfig:
    """SIG1[gv_row] 引用 SIGB[gv_row-1]（ripple）。row0_covered：row 0 由 slice 覆蓋（不讀 SIGB[-1]）。"""
    rails = _sigb_rails(4, ["NUM_CPU"], "NUM_CPU")
    sig1 = PowerRail(
        "SIG1[0]", "output", group_base="SIG1", bit_index=0,
        width_expr="NUM_CPU", dim_params=["NUM_CPU"],
        depends_on_hi=["SIGB[0]"], depends_on_hi_groups=[["SIGB[0]"]],
        depends_on_hi_use_groups=[["hi"]],
        depends_on_hi_take_groups=[[form_to_take(REL_ROW, -1, 0)]],
    )
    if row0_covered:
        sig1.cond.slices = [SliceGroup(rows=[0], cond=ConditionConfig(
            depends_on_hi_groups=[["__HIGH__"]]))]
    rails.append(sig1)
    rails += [PowerRail(f"SIG1[{i}]", "output", group_base="SIG1", bit_index=i,
                        width_expr="NUM_CPU", dim_params=["NUM_CPU"]) for i in range(1, 4)]
    return PowerSeqConfig(rails=rails, parameters=[Parameter("NUM_CPU", 4)],
                          dimensions=["NUM_CPU"])


class TestRelativeRowRipple:
    def test_unsliced_ripple_reads_minus_one_is_rejected(self):
        errs = check_take_element_bounds(_ripple_cfg(row0_covered=False))
        assert len(errs) == 1
        assert "SIG1" in errs[0] and "SIGB" in errs[0] and "-1" in errs[0]

    def test_row0_covered_by_slice_is_accepted(self):
        assert check_take_element_bounds(_ripple_cfg(row0_covered=True)) == []

    def test_validate_gate_blocks_unsliced_ripple(self):
        ok, errs = validate(_ripple_cfg(row0_covered=False))
        assert ok is False
        assert any("out of range" in e for e in errs)

    def test_validate_gate_passes_sliced_ripple_for_this_check(self):
        _, errs = validate(_ripple_cfg(row0_covered=True))
        assert not any("out of range" in e for e in errs)


class TestRelativeColOffset:
    def _cfg(self, m: int) -> PowerSeqConfig:
        """2×2 vector 引用 2×2：row=gv_row、col=gv_col+m。m=1 時最後一欄越界。"""
        rails = _sigb_rails(4, ["NR", "NC"], "NR*NC")
        owner = [PowerRail(f"OWN[{i}]", "output", group_base="OWN", bit_index=i,
                           width_expr="NR*NC", dim_params=["NR", "NC"]) for i in range(4)]
        owner[0].depends_on_hi = ["SIGB[0]"]
        owner[0].depends_on_hi_groups = [["SIGB[0]"]]
        owner[0].depends_on_hi_use_groups = [["hi"]]
        owner[0].depends_on_hi_take_groups = [[form_to_take(ROWOFF_COLOFF, 0, m)]]
        return PowerSeqConfig(rails=rails + owner,
                              parameters=[Parameter("NR", 2), Parameter("NC", 2)],
                              dimensions=["NR", "NC"])

    def test_col_offset_past_last_column_is_rejected(self):
        errs = check_take_element_bounds(self._cfg(m=1))
        assert len(errs) == 1
        assert "OWN" in errs[0] and "SIGB" in errs[0]

    def test_in_range_col_offset_is_accepted(self):
        assert check_take_element_bounds(self._cfg(m=0)) == []


class TestScalarOwnerUntouched:
    def test_scalar_owner_without_gv_is_not_checked_here(self):
        rails = _sigb_rails(4, ["N"], "N")
        out = PowerRail("OUT", "output", depends_on_hi=["SIGB[0]"],
                        depends_on_hi_groups=[["SIGB[0]"]],
                        depends_on_hi_use_groups=[["hi"]],
                        depends_on_hi_take_groups=[[form_to_take(REL_ROW, -1, 0)]])
        cfg = PowerSeqConfig(rails=rails + [out], parameters=[Parameter("N", 4)],
                             dimensions=["N"])
        assert check_take_element_bounds(cfg) == []
