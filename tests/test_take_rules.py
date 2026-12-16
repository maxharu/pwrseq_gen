"""take_rules 規則表測試（§3.4 / §3.5 / §6）。"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.take_expr import take_expr, take_from_dict
from core.take_rules import (
    ABS_2D,
    ABS_ALLCOL_AND,
    ABS_ALLCOL_OR,
    ABS_ROW,
    ALL_ROW_AND,
    ALL_ROW_OR,
    REL_ROW,
    ROWOFF_ALLCOL_AND,
    ROWOFF_ALLCOL_OR,
    ROWOFF_COLOFF,
    ROWOFF_SPEC_COL,
    default_form,
    default_take,
    form_to_take,
    has_upper_bound,
    take_forms,
    take_to_form,
    take_upper,
)


def _ids(out_ndim, dep_ndim):
    return [f.id for f in take_forms(out_ndim, dep_ndim)]


class TestTakeForms:
    def test_dep0_empty(self):
        assert take_forms(1, 0) == []
        assert take_forms(2, 0) == []

    def test_dep1_four_forms(self):
        for out in (1, 2):
            assert _ids(out, 1) == [REL_ROW, ABS_ROW, ALL_ROW_AND, ALL_ROW_OR]

    def test_dep2_out1_no_coloff(self):
        # §3.4：輸出 1 維沒有 gv_col，不得出現 col 偏移
        ids = _ids(1, 2)
        assert ids == [ROWOFF_SPEC_COL, ROWOFF_ALLCOL_OR, ROWOFF_ALLCOL_AND, ABS_2D]
        assert ROWOFF_COLOFF not in ids

    def test_dep2_out2_has_coloff(self):
        ids = _ids(2, 2)
        assert ids == [ROWOFF_SPEC_COL, ROWOFF_ALLCOL_OR, ROWOFF_ALLCOL_AND, ROWOFF_COLOFF, ABS_2D]

    def test_strided_all_row_never_listed(self):
        # §3.5：2 維 dep 的清單不含任何「All row」形狀
        for out in (1, 2):
            for f in take_forms(out, 2):
                assert "all_row" not in f.id


class TestAbsoluteForms:
    # 純量 owner 沒有 gv：1D 可用固定索引與 All AND/OR；2D 可用固定索引與「固定 row + All col」AND/OR。
    def test_scalar_owner_forms(self):
        assert _ids(0, 1) == [ABS_ROW, ALL_ROW_AND, ALL_ROW_OR]
        assert _ids(0, 2) == [ABS_2D, ABS_ALLCOL_OR, ABS_ALLCOL_AND]

    def test_scalar_owner_never_lists_gv_forms(self):
        for dep in (1, 2):
            ids = _ids(0, dep)
            assert REL_ROW not in ids
            assert not {ROWOFF_SPEC_COL, ROWOFF_ALLCOL_OR, ROWOFF_ALLCOL_AND, ROWOFF_COLOFF} & set(ids)

    def test_abs_allcol_form_fields(self):
        forms = {f.id: f for f in take_forms(0, 2)}
        for fid in (ABS_ALLCOL_OR, ABS_ALLCOL_AND):
            assert forms[fid].needs == (("n", "Row index"), ("m", "Col lower"))
        assert forms[ABS_ALLCOL_OR].label == "Abs row + all col OR"
        assert forms[ABS_ALLCOL_AND].label == "Abs row + all col AND"

    def test_abs_allcol_not_offered_to_dimensioned_owners(self):
        for out in (1, 2):
            assert ABS_ALLCOL_OR not in _ids(out, 2)
            assert ABS_ALLCOL_AND not in _ids(out, 2)

    def test_abs_allcol_round_trip(self):
        for fid, op in ((ABS_ALLCOL_OR, "or"), (ABS_ALLCOL_AND, "and")):
            take = form_to_take(fid, 1, 0)
            assert take == {"row": {"kind": "specific", "index": "1"}, "col": {"kind": "all", "op": op}}
            assert take_to_form(take) == (fid, 1, 0)
            take = form_to_take(fid, 1, 2, upper=3)
            assert take["col"] == {"kind": "all", "op": op, "lower": 2, "upper": 3}
            assert take_to_form(take) == (fid, 1, 2)
            assert take_upper(take) == 3

    def test_abs_allcol_has_upper_bound(self):
        assert has_upper_bound(ABS_ALLCOL_OR) and has_upper_bound(ABS_ALLCOL_AND)

    def test_relative_row_allcol_still_maps_to_rowoff(self):
        take = form_to_take(ROWOFF_ALLCOL_OR, 1, 0)
        assert take_to_form(take) == (ROWOFF_ALLCOL_OR, 1, 0)

    def test_abs_2d_listed_for_every_2d_dep(self):
        assert _ids(1, 2) == [ROWOFF_SPEC_COL, ROWOFF_ALLCOL_OR, ROWOFF_ALLCOL_AND, ABS_2D]
        assert _ids(2, 2) == [ROWOFF_SPEC_COL, ROWOFF_ALLCOL_OR, ROWOFF_ALLCOL_AND,
                              ROWOFF_COLOFF, ABS_2D]

    def test_abs_2d_form_fields(self):
        forms = {f.id: f for f in take_forms(0, 2)}
        assert forms[ABS_2D].needs == (("n", "Row index"), ("m", "Col index"))

    def test_abs_2d_round_trip(self):
        take = form_to_take(ABS_2D, 1, 2)
        assert take == {"row": {"kind": "specific", "index": "1"},
                        "col": {"kind": "specific", "index": "2"}}
        assert take_to_form(take) == (ABS_2D, 1, 2)

    def test_fixed_row_with_non_fixed_col_is_rejected(self):
        # 固定 row 索引必須配固定 col 索引，否則無法對應任何形狀，不靜默解讀
        take = {"row": {"kind": "specific", "index": "1"}, "col": {"kind": "same"}}
        with pytest.raises(ValueError):
            take_to_form(take)

    def test_abs_2d_zero_index_round_trip(self):
        take = form_to_take(ABS_2D, 0, 0)
        assert take_to_form(take) == (ABS_2D, 0, 0)

    def test_abs_2d_expr_is_row_major_fixed_element(self):
        # 2D 固定索引產生 bus[row*NC + col]，與既有 take_expr 的 row/col 固定索引規則一致
        row = take_from_dict({"kind": "specific", "index": "1"})
        col = take_from_dict({"kind": "specific", "index": "2"})
        assert take_expr("BUS", 2, row=row, col=col, col_size="NC") == "BUS[1*NC + 2]"


class TestAllRowLowerBound:
    def test_all_forms_expose_lower_bound_field(self):
        # 1D All 歸約的 n 是 row 下界（|oneDim[NUM_ROW-1 : n]），UI 要有數字欄
        forms = {f.id: f for f in take_forms(1, 1)}
        assert forms[ALL_ROW_AND].needs == (("n", "Lower"),)
        assert forms[ALL_ROW_OR].needs == (("n", "Lower"),)

    def test_all_col_forms_expose_col_lower_bound_field(self):
        # 2D All col 歸約複用 m slot 當 col 下界（Q5），UI 要有第二欄
        forms = {f.id: f for f in take_forms(1, 2)}
        assert forms[ROWOFF_ALLCOL_OR].needs == (("n", "Row offset"), ("m", "Col lower"))
        assert forms[ROWOFF_ALLCOL_AND].needs == (("n", "Row offset"), ("m", "Col lower"))

    def test_all_col_lower_bound_round_trip(self):
        # form_to_take 寫 col.lower、take_to_form 回填 m；lower=0 不寫出
        t = form_to_take(ROWOFF_ALLCOL_OR, 0, 2)
        assert t["col"]["lower"] == 2
        assert take_to_form(t) == (ROWOFF_ALLCOL_OR, 0, 2)
        t0 = form_to_take(ROWOFF_ALLCOL_AND, -1, 0)
        assert "lower" not in t0["col"]
        assert take_to_form(t0) == (ROWOFF_ALLCOL_AND, -1, 0)

    def test_all_forms_default_zero(self):
        assert default_form(1, 1) == (REL_ROW, 0, 0)
        assert form_to_take(ALL_ROW_OR)["row"] == {"kind": "all", "op": "or"}


class TestUpperBoundRules:
    # 上界 upper 只掛在 All 軸（1D row、2D col）；None＝不限上界，不寫出 key。

    def test_all_row_writes_lower_and_upper(self):
        assert form_to_take(ALL_ROW_OR, 1, upper=4) == {
            "row": {"kind": "all", "op": "or", "lower": 1, "upper": 4}}

    def test_unlimited_upper_is_not_written(self):
        assert "upper" not in form_to_take(ALL_ROW_OR, 1)["row"]
        assert "upper" not in form_to_take(ROWOFF_ALLCOL_OR, 0, 2)["col"]

    def test_all_col_writes_upper_on_col_axis(self):
        t = form_to_take(ROWOFF_ALLCOL_AND, -1, 1, upper=3)
        assert t["col"] == {"kind": "all", "op": "and", "lower": 1, "upper": 3}
        assert t["row"] == {"kind": "specific", "index": "gv_row-1"}

    def test_upper_round_trips_form_and_numbers(self):
        assert take_to_form(form_to_take(ALL_ROW_OR, 1, upper=4)) == (ALL_ROW_OR, 1, 0)
        assert take_to_form(form_to_take(ROWOFF_ALLCOL_OR, 0, 2, upper=5)) == (ROWOFF_ALLCOL_OR, 0, 2)

    def test_take_upper_reads_all_axis(self):
        assert take_upper(form_to_take(ALL_ROW_OR, 1, upper=4)) == 4
        assert take_upper(form_to_take(ROWOFF_ALLCOL_AND, 0, 1, upper=2)) == 2
        assert take_upper(form_to_take(ALL_ROW_OR, 1)) is None
        assert take_upper(form_to_take(REL_ROW, 1)) is None
        assert take_upper(None) is None

    def test_upper_on_form_without_all_axis_rejected(self):
        with pytest.raises(ValueError):
            form_to_take(ROWOFF_COLOFF, 0, 0, upper=2)
        with pytest.raises(ValueError):
            form_to_take(ROWOFF_SPEC_COL, 0, 0, upper=2)

    def test_old_lo_key_is_invalid_saved_take(self):
        # Q13 a：舊鍵 lo 不可被 UI 靜默讀成 0；回報為無效的已存取法
        with pytest.raises(ValueError):
            take_to_form({"row": {"kind": "all", "op": "or", "lo": 1}})

    def test_upper_integration_renders_explicit_range(self):
        t = form_to_take(ALL_ROW_OR, 1, upper=4)
        assert take_expr("bus", 1, take_from_dict(t["row"])) == "|bus[4 : 1]"


class TestDefault:
    def test_dep1_default_aligned_row(self):
        assert default_form(1, 1) == (REL_ROW, 0, 0)
        assert default_form(2, 1) == (REL_ROW, 0, 0)

    def test_dep2_default_owner1_specific_col0(self):
        assert default_form(1, 2) == (ROWOFF_SPEC_COL, 0, 0)

    def test_dep2_default_owner2_same_position(self):
        # Q4 a：owner 2D 時預設與 owner 同位（row 偏移 0、col 偏移 0）
        assert default_form(2, 2) == (ROWOFF_COLOFF, 0, 0)

    def test_scalar_owner_default_fixed_index_zero(self):
        # Q3/Q8：純量 owner 只能固定索引，預設索引 0
        assert default_form(0, 1) == (ABS_ROW, 0, 0)
        assert default_form(0, 2) == (ABS_2D, 0, 0)

    def test_dep0_none(self):
        assert default_form(1, 0) == (None, 0, 0)

    def test_default_is_always_a_listed_form(self):
        for out in (0, 1, 2):
            for dep in (1, 2):
                form_id, _, _ = default_form(out, dep)
                assert form_id in _ids(out, dep), (out, dep, form_id)

    def test_default_take_dict(self):
        assert default_take(1, 1) == {"row": {"kind": "specific", "index": "gv_row"}}
        assert default_take(0, 1) == {"row": {"kind": "specific", "index": "0"}}
        assert default_take(0, 2) == {"row": {"kind": "specific", "index": "0"},
                                      "col": {"kind": "specific", "index": "0"}}
        assert default_take(1, 0) is None


class TestRoundTrip:
    def test_1d_forms(self):
        for form, n in [(REL_ROW, 0), (REL_ROW, -1), (REL_ROW, 2), (ABS_ROW, 3),
                        (ALL_ROW_AND, 0), (ALL_ROW_OR, 0), (ALL_ROW_AND, 1), (ALL_ROW_OR, 2)]:
            take = form_to_take(form, n, 0)
            assert take_to_form(take) == (form, n, 0)

    def test_2d_forms(self):
        for form, n, m in [(ROWOFF_SPEC_COL, 0, 0), (ROWOFF_SPEC_COL, -1, 2),
                           (ROWOFF_ALLCOL_OR, 0, 0), (ROWOFF_ALLCOL_AND, -2, 0),
                           (ROWOFF_COLOFF, 0, 0), (ROWOFF_COLOFF, 1, -1)]:
            take = form_to_take(form, n, m)
            assert take_to_form(take) == (form, n, m)

    def test_none(self):
        assert form_to_take(None) is None
        assert take_to_form(None) == (None, 0, 0)


class TestTakeExprIntegration:
    """form_to_take → take_from_dict → take_expr 要產出 §6 的片段。"""

    def _expr(self, form, n, m, ref_ndim, bus="bus", col_size="C", row_size="R"):
        t = form_to_take(form, n, m)
        return take_expr(bus, ref_ndim,
                         take_from_dict(t.get("row")),
                         take_from_dict(t.get("col")) if "col" in t else None,
                         col_size=col_size, row_size=row_size)

    def test_1d(self):
        assert self._expr(REL_ROW, 0, 0, 1) == "bus[gv_row]"
        assert self._expr(REL_ROW, -1, 0, 1) == "bus[gv_row-1]"
        assert self._expr(ABS_ROW, 3, 0, 1) == "bus[3]"
        assert self._expr(ALL_ROW_AND, 0, 0, 1) == "&bus"
        assert self._expr(ALL_ROW_OR, 0, 0, 1) == "|bus"

    def test_1d_all_with_lower_bound(self):
        # §6 延伸：|oneDim[NUM_ROW-1 : n]；CPU_PRSNT 的 |oCPU_PRSNT[NUM_CPU-1:1] 即 n=1
        assert self._expr(ALL_ROW_OR, 1, 0, 1, bus="prsnt", row_size="NUM_CPU") == "|prsnt[NUM_CPU-1 : 1]"
        assert self._expr(ALL_ROW_AND, 2, 0, 1, bus="x", row_size="NUM_ROW") == "&x[NUM_ROW-1 : 2]"

    def test_2d(self):
        assert self._expr(ROWOFF_SPEC_COL, 0, 0, 2) == "bus[gv_row*C + 0]"
        assert self._expr(ROWOFF_SPEC_COL, -1, 2, 2) == "bus[(gv_row-1)*C + 2]"
        assert self._expr(ROWOFF_ALLCOL_OR, 0, 0, 2) == "|bus[gv_row*C +: C]"
        assert self._expr(ROWOFF_ALLCOL_AND, -1, 0, 2) == "&bus[(gv_row-1)*C +: C]"
        assert self._expr(ROWOFF_COLOFF, 0, 0, 2) == "bus[gv_row*C + gv_col]"
        assert self._expr(ROWOFF_COLOFF, 0, -1, 2) == "bus[gv_row*C + (gv_col-1)]"
