"""Tests for validator.py"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.config_models import (
    ConditionConfig,
    Parameter,
    PowerRail,
    PowerSeqConfig,
    SliceGroup,
)
from core.validator import (
    check_circular_dependency,
    check_duplicate_names,
    check_missing_deps,
    check_take_bounds,
    find_circular_dependencies,
    validate,
)


def _row_bound_config(lo, dims=("NUM_CPU",), max_value=4, row_kind="all", take_op="or", upper=None):
    """SIG2 以 1D All 歸約引用 SIG4（dims 維度向量）的 hi 條件，row 下界為 lo（上界 upper 缺省＝不限）。"""
    sig4 = PowerRail(
        "SIG4[0]", "output", group_base="SIG4", bit_index=0,
        width_expr="NUM_CPU", dim_params=list(dims),
    )
    row = {"kind": row_kind, "op": take_op, "lower": lo}
    if upper is not None:
        row["upper"] = upper
    sig2 = PowerRail(
        "SIG2[0]", "output",
        depends_on_hi=["SIG4[0]"],
        depends_on_hi_groups=[["SIG4[0]"]],
        depends_on_hi_use_groups=[["hi"]],
        depends_on_hi_take_groups=[[{"row": row}]],
    )
    return PowerSeqConfig(
        parameters=[Parameter("NUM_CPU", max_value)],
        dimensions=["NUM_CPU"],
        rails=[sig4, sig2],
    )


def _col_bound_config(lo, col_max=4, col_kind="all", dims=("NUM_CPU", "NUM_CPU_MEM"), upper=None):
    """SIG2（1D）以 All col 歸約引用 SIG4（2D）的 hi 條件，col 下界為 lo（上界 upper 缺省＝不限）。"""
    sig4 = PowerRail(
        "SIG4[0]", "output", group_base="SIG4", bit_index=0,
        width_expr="NUM_CPU*NUM_CPU_MEM", dim_params=list(dims),
    )
    col = {"kind": col_kind, "op": "or", "lower": lo}
    if upper is not None:
        col["upper"] = upper
    take = {"row": {"kind": "same"}, "col": col}
    sig2 = PowerRail(
        "SIG2[0]", "output",
        depends_on_hi=["SIG4[0]"],
        depends_on_hi_groups=[["SIG4[0]"]],
        depends_on_hi_use_groups=[["hi"]],
        depends_on_hi_take_groups=[[take]],
    )
    return PowerSeqConfig(
        parameters=[Parameter("NUM_CPU", 2), Parameter("NUM_CPU_MEM", col_max)],
        dimensions=["NUM_CPU", "NUM_CPU_MEM"],
        rails=[sig4, sig2],
    )


class TestCheckDuplicateNames:
    def test_no_duplicates(self):
        cfg = PowerSeqConfig(rails=[
            PowerRail("A"),
            PowerRail("B"),
        ])
        assert check_duplicate_names(cfg) == []

    def test_has_duplicates(self):
        cfg = PowerSeqConfig(rails=[
            PowerRail("A"),
            PowerRail("B"),
            PowerRail("A"),
        ])
        assert check_duplicate_names(cfg) == ["A"]


class TestCheckMissingDeps:
    def test_all_exist(self):
        cfg = PowerSeqConfig(rails=[
            PowerRail("A", depends_on_hi=["__HIGH__"]),
            PowerRail("B", depends_on_hi=["A"]),
        ])
        assert check_missing_deps(cfg) == []

    def test_missing_dep(self):
        cfg = PowerSeqConfig(rails=[
            PowerRail("A", depends_on_hi=["NOT_EXIST"]),
        ])
        assert check_missing_deps(cfg) == [("A", "NOT_EXIST")]

    def test_high_low_constants_ignored(self):
        cfg = PowerSeqConfig(rails=[
            PowerRail("A", depends_on_hi=["__HIGH__"], depends_on_lo=["__LOW__"]),
        ])
        assert check_missing_deps(cfg) == []


class TestCheckCircularDependency:
    def test_no_cycle(self):
        cfg = PowerSeqConfig(rails=[
            PowerRail("A", depends_on_hi=["__HIGH__"]),
            PowerRail("B", depends_on_hi=["A"]),
        ])
        assert check_circular_dependency(cfg) is False

    def test_cycle_in_hi(self):
        cfg = PowerSeqConfig(rails=[
            PowerRail("A", depends_on_hi=["B"]),
            PowerRail("B", depends_on_hi=["A"]),
        ])
        assert check_circular_dependency(cfg) is True

    def test_cycle_in_lo(self):
        cfg = PowerSeqConfig(rails=[
            PowerRail("A", depends_on_hi=["__HIGH__"], depends_on_lo=["B"]),
            PowerRail("B", depends_on_hi=["__HIGH__"], depends_on_lo=["A"]),
        ])
        assert check_circular_dependency(cfg) is True

    def test_hi_lo_cross_no_cycle(self):
        """SIG_3 iHi 依賴 SIG_2、SIG_2 iLo 依賴 SIG_3 不形成環"""
        cfg = PowerSeqConfig(rails=[
            PowerRail("SIG_2", depends_on_hi=["__HIGH__"], depends_on_lo=["SIG_3"]),
            PowerRail("SIG_3", depends_on_hi=["SIG_2"], depends_on_lo=["__LOW__"]),
        ])
        assert check_circular_dependency(cfg) is False


class TestCircularDependencyMessage:
    """循環錯誤要帶成環的節點＋欄位，且第一個 'name' 可供 ValidationPanel 點擊跳轉。"""

    def test_find_returns_nodes_with_fields(self):
        cfg = PowerSeqConfig(rails=[
            PowerRail("A", depends_on_hi=["B"]),
            PowerRail("B", depends_on_hi=["A"]),
        ])
        cycles = find_circular_dependencies(cfg)
        assert len(cycles) == 1
        # 每個節點是 (rail_name, 欄位)
        assert set(cycles[0]) == {("A", "hi"), ("B", "hi")}

    def test_validate_message_names_rails_and_field(self):
        cfg = PowerSeqConfig(rails=[
            PowerRail("A", depends_on_hi=["B"]),
            PowerRail("B", depends_on_hi=["A"]),
        ])
        ok, errs = validate(cfg)
        assert not ok
        msg = next(e for e in errs if "A" in e and "B" in e and "→" in e)
        assert msg.startswith("Circular dependency:")
        assert "'A'(Hi)" in msg and "'B'(Hi)" in msg
        # 可點擊：第一個引號名是合法 rail
        assert msg[msg.index("'") + 1: msg.index("'", msg.index("'") + 1)] in ("A", "B")

    def test_self_loop_special_message(self):
        cfg = PowerSeqConfig(rails=[PowerRail("EN", depends_on_hi=["EN"])])
        ok, errs = validate(cfg)
        assert not ok
        msg = next(e for e in errs if e.startswith("'EN'"))
        assert "Hi" in msg and "自己" in msg

    def test_two_independent_cycles_each_reported(self):
        cfg = PowerSeqConfig(rails=[
            PowerRail("A", depends_on_hi=["B"]),
            PowerRail("B", depends_on_hi=["A"]),
            PowerRail("C", depends_on_hi=["D"]),
            PowerRail("D", depends_on_hi=["C"]),
        ])
        cycles = find_circular_dependencies(cfg)
        assert len(cycles) == 2
        ok, errs = validate(cfg)
        circ = [e for e in errs if "Circular" in e or "自己" in e]
        assert len(circ) == 2

    def test_old_generic_message_gone(self):
        cfg = PowerSeqConfig(rails=[
            PowerRail("A", depends_on_hi=["B"]),
            PowerRail("B", depends_on_hi=["A"]),
        ])
        _, errs = validate(cfg)
        assert "Circular dependency detected in depends_on" not in errs


def _dim_self_ref_config(self_index, slice_rows):
    """維度向量 CPU[NUM_CPU]：else 分支以 take index=self_index 引用自己 CPU[0]；
    slice_rows 非 None 時加一個 row 軸 slice（無自引用）覆蓋這些 row。"""
    cond = ConditionConfig(
        depends_on_hi=["CPU[0]"],
        depends_on_hi_groups=[["CPU[0]"]],
        depends_on_hi_inv_groups=[[False]],
        depends_on_hi_use_groups=[["self"]],
        depends_on_hi_take_groups=[[{"row": {"kind": "specific", "index": self_index}}]],
    )
    if slice_rows is not None:
        cond.slices = [SliceGroup(
            rows=list(slice_rows), axis="row",
            cond=ConditionConfig(depends_on_hi=["__HIGH__"], depends_on_hi_groups=[["__HIGH__"]]),
        )]
    head = PowerRail("CPU[0]", "output", group_base="CPU", bit_index=0,
                     width_expr="NUM_CPU", dim_params=["NUM_CPU"])
    head.cond = cond
    return PowerSeqConfig(
        parameters=[Parameter("NUM_CPU", 4)], dimensions=["NUM_CPU"], rails=[head],
    )


def _dim_slice_self_ref_config(slice_rows, slice_self_index):
    """維度向量 CPU[NUM_CPU]：一個 row 軸 slice（覆蓋 slice_rows）的條件以 take index=slice_self_index
    引用自己 CPU[0]；else 分支只引用 __HIGH__（無自引用）。用來測 slice 分支內的自環。"""
    slice_cond = ConditionConfig(
        depends_on_hi=["CPU[0]"],
        depends_on_hi_groups=[["CPU[0]"]],
        depends_on_hi_inv_groups=[[False]],
        depends_on_hi_use_groups=[["self"]],
        depends_on_hi_take_groups=[[{"row": {"kind": "specific", "index": slice_self_index}}]],
    )
    cond = ConditionConfig(depends_on_hi=["__HIGH__"], depends_on_hi_groups=[["__HIGH__"]])
    cond.slices = [SliceGroup(rows=list(slice_rows), axis="row", cond=slice_cond)]
    head = PowerRail("CPU[0]", "output", group_base="CPU", bit_index=0,
                     width_expr="NUM_CPU", dim_params=["NUM_CPU"])
    head.cond = cond
    return PowerSeqConfig(
        parameters=[Parameter("NUM_CPU", 4)], dimensions=["NUM_CPU"], rails=[head],
    )


class TestDimVectorSelfReference:
    """維度向量 else 分支引用自己時，環檢查要認 slice／take 索引，否則把前向引用誤判成自環。"""

    def test_slice_overridden_specific_self_ref_not_cycle(self):
        # else 引用絕對 CPU[0]，但 row 0 由 slice 覆蓋（CPU[0] 走 slice、不引用自己）→ 前向、非自環
        cfg = _dim_self_ref_config(self_index="0", slice_rows=[0])
        assert check_circular_dependency(cfg) is False
        assert find_circular_dependencies(cfg) == []

    def test_same_row_self_ref_is_cycle(self):
        # else 引用同列 CPU[gv_row] → B[i] 依賴 B[i] → 真組合自環，仍要抓到
        cfg = _dim_self_ref_config(self_index="gv_row", slice_rows=[0])
        assert check_circular_dependency(cfg) is True

    def test_specific_uncovered_self_ref_is_cycle(self):
        # else 引用絕對 CPU[1]，但沒有 slice 覆蓋 row 1 → else 管轄 row 1 → B[1] 自環，仍要抓到
        cfg = _dim_self_ref_config(self_index="1", slice_rows=[0])
        assert check_circular_dependency(cfg) is True

    def test_else_offset_self_ref_not_cycle(self):
        # else 引用 CPU[gv_row-1]（前一列）→ B[i] 依賴 B[i-1]，是前向鏈、非同元素自環
        cfg = _dim_self_ref_config(self_index="gv_row-1", slice_rows=None)
        assert check_circular_dependency(cfg) is False

    def test_slice_branch_same_row_self_ref_is_cycle(self):
        # slice（rows=[1]）分支引用同列 CPU[gv_row] → B[1] 依賴 B[1] → slice 分支內的自環也要抓到
        cfg = _dim_slice_self_ref_config(slice_rows=[1], slice_self_index="gv_row")
        assert check_circular_dependency(cfg) is True

    def test_slice_branch_specific_self_ref_in_governed_is_cycle(self):
        # slice（rows=[2]）分支引用絕對 CPU[2]，2 ∈ 本 slice 管轄 → B[2] 自環，要抓到
        cfg = _dim_slice_self_ref_config(slice_rows=[2], slice_self_index="2")
        assert check_circular_dependency(cfg) is True

    def test_slice_branch_specific_self_ref_outside_governed_not_cycle(self):
        # slice（rows=[2]）分支引用絕對 CPU[0]，0 ∉ 本 slice 管轄（row 0 走 else、無自引用）→ 前向、非自環
        cfg = _dim_slice_self_ref_config(slice_rows=[2], slice_self_index="0")
        assert check_circular_dependency(cfg) is False


class TestValidate:
    def test_valid_config(self):
        cfg = PowerSeqConfig(rails=[
            PowerRail("A", depends_on_hi=["__HIGH__"]),
            PowerRail("B", depends_on_hi=["A"]),
        ])
        ok, errs = validate(cfg)
        assert ok is True
        assert errs == []

    def test_duplicate_fails(self):
        cfg = PowerSeqConfig(rails=[
            PowerRail("A"),
            PowerRail("A"),
        ])
        ok, errs = validate(cfg)
        assert ok is False
        assert any("Duplicate" in e for e in errs)

    def test_missing_dep_fails(self):
        cfg = PowerSeqConfig(rails=[
            PowerRail("A", depends_on_hi=["MISSING"]),
        ])
        ok, errs = validate(cfg)
        assert ok is False
        assert any("non-existent" in e for e in errs)

    def test_circular_fails(self):
        cfg = PowerSeqConfig(rails=[
            PowerRail("A", depends_on_hi=["B"]),
            PowerRail("B", depends_on_hi=["A"]),
        ])
        ok, errs = validate(cfg)
        assert ok is False
        assert any("Circular" in e for e in errs)

    def test_empty_name_fails(self):
        cfg = PowerSeqConfig(rails=[
            PowerRail("", depends_on_hi=["__HIGH__"]),
        ])
        ok, errs = validate(cfg)
        assert ok is False
        assert any("empty" in e for e in errs)

class TestTakeLowerBound:
    """1D All 歸約的 row 下界 lo：|oneDim[NUM_ROW-1 : lo]，需 0 <= lo < 最大 NUM_ROW。"""

    def test_valid_lower_bound_passes(self):
        assert check_take_bounds(_row_bound_config(lo=1)) == []

    def test_zero_lower_bound_passes(self):
        assert check_take_bounds(_row_bound_config(lo=0)) == []

    def test_lower_bound_at_max_rejected(self):
        # NUM_ROW > lo：lo == 最大值時範圍為空，不允許
        errs = check_take_bounds(_row_bound_config(lo=4, max_value=4))
        assert len(errs) == 1 and "SIG2[0]" in errs[0]

    def test_negative_lower_bound_rejected(self):
        errs = check_take_bounds(_row_bound_config(lo=-1))
        assert len(errs) == 1

    def test_non_integer_lower_bound_rejected(self):
        errs = check_take_bounds(_row_bound_config(lo="1"))
        assert len(errs) == 1

    def test_validate_surfaces_lower_bound_error(self):
        ok, errors = validate(_row_bound_config(lo=9, max_value=4))
        assert not ok
        assert any("SIG2[0]" in e for e in errors)

    def test_non_all_kind_with_lower_bound_rejected(self):
        errs = check_take_bounds(_row_bound_config(lo=1, row_kind="specific"))
        assert len(errs) == 1

    def test_two_dim_source_rejected(self):
        # 2D row 範圍是跨步歸約（3.5），不允許
        cfg = _row_bound_config(lo=1, dims=("NUM_CPU", "NUM_CPU"))
        cfg.parameters.append(Parameter("NUM_CPU_MEM", 8))
        cfg.dimensions = ["NUM_CPU", "NUM_CPU_MEM"]
        cfg.rails[0].dim_params = ["NUM_CPU", "NUM_CPU_MEM"]
        errs = check_take_bounds(cfg)
        assert len(errs) == 1


class TestTakeColLowerBound:
    """2D All col 歸約的 col 下界 lo：|bus[...NUM_COL-1 : ...lo]，需 0 <= lo < 最大 NUM_COL。"""

    def test_valid_col_lower_bound_passes(self):
        assert check_take_bounds(_col_bound_config(lo=1)) == []

    def test_zero_col_lower_bound_passes(self):
        assert check_take_bounds(_col_bound_config(lo=0)) == []

    def test_col_lower_bound_at_max_rejected(self):
        errs = check_take_bounds(_col_bound_config(lo=4, col_max=4))
        assert len(errs) == 1 and "SIG2[0]" in errs[0]

    def test_negative_col_lower_bound_rejected(self):
        errs = check_take_bounds(_col_bound_config(lo=-1))
        assert len(errs) == 1

    def test_non_all_col_kind_with_lower_bound_rejected(self):
        errs = check_take_bounds(_col_bound_config(lo=1, col_kind="specific"))
        assert len(errs) == 1

    def test_validate_surfaces_col_lower_bound_error(self):
        ok, errors = validate(_col_bound_config(lo=9, col_max=4))
        assert not ok
        assert any("SIG2[0]" in e for e in errors)


class TestTakeUpperBound:
    """上界 upper：缺省＝不限上界（不檢查）；有值時須為整數、lower <= upper < 對應維度最大值。"""

    def test_valid_row_upper_passes(self):
        assert check_take_bounds(_row_bound_config(lo=1, upper=3)) == []

    def test_row_upper_equal_lower_passes(self):
        # Q6：允許 hi == lo（單一元素）
        assert check_take_bounds(_row_bound_config(lo=2, upper=2)) == []

    def test_row_upper_at_max_rejected(self):
        # upper 須 < 維度最大值（max 4 → 最大索引 3）
        errs = check_take_bounds(_row_bound_config(lo=0, upper=4))
        assert len(errs) == 1 and "SIG2[0]" in errs[0] and "upper" in errs[0]

    def test_row_upper_below_lower_rejected(self):
        errs = check_take_bounds(_row_bound_config(lo=2, upper=1))
        assert len(errs) == 1 and "upper" in errs[0]

    def test_row_upper_non_integer_rejected(self):
        errs = check_take_bounds(_row_bound_config(lo=0, upper="2"))
        assert len(errs) == 1

    def test_row_upper_on_non_all_rejected(self):
        errs = check_take_bounds(_row_bound_config(lo=0, upper=1, row_kind="specific"))
        assert len(errs) == 1

    def test_row_upper_on_two_dim_source_rejected(self):
        cfg = _row_bound_config(lo=0, upper=1, dims=("NUM_CPU", "NUM_CPU"))
        cfg.parameters.append(Parameter("NUM_CPU_MEM", 8))
        cfg.dimensions = ["NUM_CPU", "NUM_CPU_MEM"]
        cfg.rails[0].dim_params = ["NUM_CPU", "NUM_CPU_MEM"]
        assert len(check_take_bounds(cfg)) == 1

    def test_col_upper_valid_passes(self):
        assert check_take_bounds(_col_bound_config(lo=1, upper=2, col_max=4)) == []

    def test_col_upper_at_max_rejected(self):
        errs = check_take_bounds(_col_bound_config(lo=0, upper=4, col_max=4))
        assert len(errs) == 1 and "SIG2[0]" in errs[0]

    def test_col_upper_below_lower_rejected(self):
        errs = check_take_bounds(_col_bound_config(lo=2, upper=1, col_max=4))
        assert len(errs) == 1

    def test_validate_surfaces_upper_error(self):
        ok, errors = validate(_row_bound_config(lo=0, upper=4, max_value=4))
        assert not ok
        assert any("SIG2[0]" in e for e in errors)


class TestAllRowWithColRangeRejected:
    """row=All 且 col=All 時整條 bus 歸約會忽略 col 範圍，驗證器必須報錯阻擋匯出（不默默輸出錯誤邏輯）。"""

    def _both_all_config(self, col):
        cfg = _col_bound_config(lo=0)
        cfg.rails[1].depends_on_hi_take_groups = [[{"row": {"kind": "all", "op": "or"}, "col": col}]]
        return cfg

    def test_all_row_with_col_lower_rejected(self):
        errs = check_take_bounds(self._both_all_config({"kind": "all", "op": "or", "lower": 1}))
        assert len(errs) == 1 and "SIG2[0]" in errs[0] and "row=All" in errs[0]

    def test_all_row_with_col_upper_rejected(self):
        errs = check_take_bounds(self._both_all_config({"kind": "all", "op": "or", "upper": 2}))
        assert len(errs) == 1 and "row=All" in errs[0]

    def test_all_row_with_default_whole_col_passes(self):
        assert check_take_bounds(self._both_all_config({"kind": "all", "op": "or"})) == []

    def test_all_row_with_col_lower_zero_passes(self):
        assert check_take_bounds(self._both_all_config({"kind": "all", "op": "or", "lower": 0})) == []

    def test_validate_blocks_all_row_with_col_range(self):
        ok, errors = validate(self._both_all_config({"kind": "all", "op": "or", "lower": 1}))
        assert not ok
        assert any("row=All" in e for e in errors)


class TestOldLowerKeyRejected:
    """Q13 a：舊鍵 lo 不可靜默當作 0，驗證器報錯、匯出閘門擋下。"""

    def test_old_lo_key_reports_rename(self):
        cfg = _row_bound_config(lo=0)
        cfg.rails[1].depends_on_hi_take_groups = [[{"row": {"kind": "all", "op": "or", "lo": 1}}]]
        errs = check_take_bounds(cfg)
        assert len(errs) == 1
        assert "'lo'" in errs[0] and "lower" in errs[0]

    def test_old_lo_key_blocks_validate(self):
        cfg = _row_bound_config(lo=0)
        cfg.rails[1].depends_on_hi_take_groups = [[{"row": {"kind": "all", "op": "or", "lo": 1}}]]
        ok, _ = validate(cfg)
        assert not ok


def _abs_index_config(row_take, col_take=None):
    """SIG2 以固定索引引用 SIG4（NUM_CPU=2、NUM_CPU_MEM=4）：row_take／col_take 為 take 的 take 軸 dict。"""
    sig4 = PowerRail(
        "SIG4[0]", "output", group_base="SIG4", bit_index=0,
        width_expr="NUM_CPU*NUM_CPU_MEM", dim_params=["NUM_CPU", "NUM_CPU_MEM"],
    )
    take = {"row": row_take}
    if col_take is not None:
        take["col"] = col_take
    sig2 = PowerRail(
        "SIG2[0]", "output",
        depends_on_hi=["SIG4[0]"],
        depends_on_hi_groups=[["SIG4[0]"]],
        depends_on_hi_use_groups=[["hi"]],
        depends_on_hi_take_groups=[[take]],
    )
    return PowerSeqConfig(
        parameters=[Parameter("NUM_CPU", 2), Parameter("NUM_CPU_MEM", 4)],
        dimensions=["NUM_CPU", "NUM_CPU_MEM"],
        rails=[sig4, sig2],
    )


class TestAbsoluteIndexRange:
    # Q9：固定索引（數字）必須落在對應維度內，越界報錯、不靜默夾值。
    def test_row_index_out_of_range_reports(self):
        cfg = _abs_index_config({"kind": "specific", "index": "2"}, {"kind": "specific", "index": "1"})
        errs = check_take_bounds(cfg)
        assert len(errs) == 1
        assert "row" in errs[0] and "NUM_CPU" in errs[0]

    def test_col_index_out_of_range_reports(self):
        cfg = _abs_index_config({"kind": "specific", "index": "1"}, {"kind": "specific", "index": "4"})
        errs = check_take_bounds(cfg)
        assert len(errs) == 1
        assert "col" in errs[0] and "NUM_CPU_MEM" in errs[0]

    def test_negative_index_reports(self):
        cfg = _abs_index_config({"kind": "specific", "index": "-1"}, {"kind": "specific", "index": "0"})
        assert check_take_bounds(cfg)

    def test_in_range_index_is_clean(self):
        cfg = _abs_index_config({"kind": "specific", "index": "1"}, {"kind": "specific", "index": "3"})
        assert check_take_bounds(cfg) == []

    def test_symbolic_relative_index_is_not_range_checked(self):
        # gv 相對偏移不是固定數字，不在這裡檢查（由 gv 範圍負責）
        cfg = _abs_index_config({"kind": "specific", "index": "gv_row-1"}, {"kind": "same"})
        assert check_take_bounds(cfg) == []
