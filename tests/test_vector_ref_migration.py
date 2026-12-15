"""第 5 步：一次性遷移 `VOUT[k]` 元素引用 → base 名 `VOUT` ＋ Take。

有 Take：只改名（Take 本來就決定元素）；無 Take：補上等價的固定索引 Take。
輸出的 assign 必須與遷移前逐行相同。
"""
import copy

import pytest

from codegen.verilog_generator import generate_verilog
from core.config_models import Parameter, PowerRail, PowerSeqConfig
from core.take_rules import ABS_2D, ABS_ROW, REL_ROW, form_to_take
from core.vector_ref_migration import NoDimVectorError, migrate_config


def _vec(base, n, dims=("NUM_CPU",)):
    width = "*".join(dims)
    return [
        PowerRail(f"{base}[{i}]", "output", group_base=base, bit_index=i,
                  width_expr=width, dim_params=list(dims))
        for i in range(n)
    ]


def _cfg(rails, dims=("NUM_CPU",)):
    params = [Parameter("NUM_CPU", 2), Parameter("NUM_CPU_MEM", 4)]
    return PowerSeqConfig(rails=rails, parameters=params, dimensions=list(dims))


def _assign_lines(cfg):
    return [line for line in generate_verilog(cfg).splitlines() if line.strip().startswith("assign")]


def _owner_with_hi(dep, take=None):
    """SIG1[0] 的 Hi 條件引用 dep（可帶 take）。"""
    rails = _vec("SIGB", 2) + _vec("SIG1", 2)
    rails[2].depends_on_hi = [dep]
    rails[2].depends_on_hi_groups = [[dep]]
    rails[2].depends_on_hi_use_groups = [["hi"]]
    rails[2].depends_on_hi_take_groups = [[take]]
    return _cfg(rails)


class TestElementRefMigration:
    def test_no_take_becomes_base_with_fixed_index(self):
        cfg = _owner_with_hi("SIGB[1]", take=None)
        before = _assign_lines(cfg)
        n = migrate_config(cfg)
        owner = cfg.rails[2]
        assert n == 1
        assert owner.depends_on_hi_groups == [["SIGB"]]
        assert owner.depends_on_hi_take_groups == [[form_to_take(ABS_ROW, 1)]]
        assert _assign_lines(cfg) == before

    def test_existing_take_is_kept_and_name_becomes_base(self):
        take = form_to_take(REL_ROW, -1, 0)
        cfg = _owner_with_hi("SIGB[0]", take=take)
        migrate_config(cfg)
        owner = cfg.rails[2]
        assert owner.depends_on_hi_groups == [["SIGB"]]
        assert owner.depends_on_hi_take_groups == [[take]]

    def test_2d_element_without_take_uses_row_col(self):
        rails = _vec("SIG4", 8, ("NUM_CPU", "NUM_CPU_MEM"))
        owner = PowerRail("EN", "output")
        owner.depends_on_hi = ["SIG4[5]"]
        owner.depends_on_hi_groups = [["SIG4[5]"]]
        owner.depends_on_hi_use_groups = [["hi"]]
        owner.depends_on_hi_take_groups = [[None]]
        cfg = _cfg(rails + [owner], dims=("NUM_CPU", "NUM_CPU_MEM"))
        migrate_config(cfg)
        # 5 = 1*4 + 1 → row 1、col 1。數值與舊的 [5] 相同，但文字是符號式 row*M+col，
        # 所以 CLI 的 Verilog 比對閘門會拒絕這類文字變動的專案（真實專案目前沒有）。
        assert cfg.rails[-1].depends_on_hi_groups == [["SIG4"]]
        assert cfg.rails[-1].depends_on_hi_take_groups == [[form_to_take(ABS_2D, 1, 1)]]
        assert any("assign en_hi = (sig4_hi[1*NUM_CPU_MEM + 1]);" in line for line in _assign_lines(cfg))

    def test_scalar_owner_element_ref_is_fixed_index(self):
        cfg = _cfg(_vec("SIGB", 2) + [PowerRail("EN", "output")])
        cfg.rails[-1].depends_on_hi = ["SIGB[1]"]
        cfg.rails[-1].depends_on_hi_groups = [["SIGB[1]"]]
        cfg.rails[-1].depends_on_hi_use_groups = [["hi"]]
        cfg.rails[-1].depends_on_hi_take_groups = [[None]]
        before = _assign_lines(cfg)
        migrate_config(cfg)
        assert cfg.rails[-1].depends_on_hi_groups == [["SIGB"]]
        assert _assign_lines(cfg) == before


class TestCoverage:
    def test_slice_condition_is_migrated(self):
        from core.config_models import SliceGroup
        cfg = _cfg(_vec("SIGB", 2) + _vec("SIG1", 2))
        owner = cfg.rails[2]
        owner.slices = [SliceGroup(rows=[0], cond=copy.deepcopy(owner.cond))]
        owner.slices[0].cond.depends_on_hi = ["SIGB[1]"]
        owner.slices[0].cond.depends_on_hi_groups = [["SIGB[1]"]]
        owner.slices[0].cond.depends_on_hi_use_groups = [["hi"]]
        owner.slices[0].cond.depends_on_hi_take_groups = [[None]]
        migrate_config(cfg)
        assert owner.slices[0].cond.depends_on_hi_groups == [["SIGB"]]
        assert owner.slices[0].cond.depends_on_hi_take_groups == [[form_to_take(ABS_ROW, 1)]]

    def test_input_wave_condition_is_migrated(self):
        cfg = _cfg(_vec("SIGB", 2) + [PowerRail("INP", "input")])
        inp = cfg.rails[-1]
        inp.hi_groups = [["SIGB[1]"]]
        inp.hi_use_groups = [["hi"]]
        inp.hi_take_groups = [[None]]
        n = migrate_config(cfg)
        assert n == 1
        assert inp.hi_groups == [["SIGB"]]
        assert inp.hi_take_groups == [[form_to_take(ABS_ROW, 1)]]


class TestContract:
    def test_second_run_changes_nothing(self):
        cfg = _owner_with_hi("SIGB[1]", take=None)
        assert migrate_config(cfg) == 1
        assert migrate_config(cfg) == 0

    def test_no_dim_vector_is_rejected_with_names(self):
        legacy = [PowerRail(f"OLD[{i}]", "output", group_base="OLD", bit_index=i) for i in range(2)]
        cfg = _cfg(legacy)
        with pytest.raises(NoDimVectorError) as exc:
            migrate_config(cfg)
        assert "OLD" in str(exc.value)

    def test_unrelated_refs_are_untouched(self):
        cfg = _owner_with_hi("SIGB", take=form_to_take(REL_ROW, 0, 0))
        assert migrate_config(cfg) == 0
        assert cfg.rails[2].depends_on_hi_groups == [["SIGB"]]
