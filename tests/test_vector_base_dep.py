"""第 4 步：維度向量的依賴以 base 名（如 `SIGB`）儲存，Take 決定引用的元素。

舊寫法 `SIGB[0]` + Take 仍可解析（遷移前）；base 名必須帶 Take，否則無法決定元素。
"""
import pytest

from codegen.verilog_generator import generate_verilog
from core.cond_ir import TakeRef, resolve_dep
from core.config_models import Parameter, PowerRail, PowerSeqConfig, rail_index
from core.take_rules import ABS_ROW, REL_ROW, form_to_take
from core.validator import find_circular_dependencies, validate
from gui.qt.condition_editor import dependency_options, new_dependency_take


def _vec(base: str, n: int, dims=("NUM_CPU",), seq_type="output") -> list[PowerRail]:
    width = "*".join(dims)
    return [
        PowerRail(f"{base}[{i}]", seq_type, group_base=base, bit_index=i,
                  width_expr=width, dim_params=list(dims))
        for i in range(n)
    ]


def _cfg(rails, dims=("NUM_CPU",)) -> PowerSeqConfig:
    params = [Parameter("NUM_CPU", 2), Parameter("NUM_CPU_MEM", 4)]
    return PowerSeqConfig(rails=rails, parameters=params, dimensions=list(dims))


def _ripple_cfg(dep: str, dep_take) -> PowerSeqConfig:
    """SIG1 向量（head 引用 SIGB 的一個元素；SIGB 為 2 元素 1D 向量）。"""
    sigb = _vec("SIGB", 2)
    sig1 = _vec("SIG1", 2)
    sig1[0].depends_on_hi = [dep]
    sig1[0].depends_on_hi_groups = [[dep]]
    sig1[0].depends_on_hi_use_groups = [["hi"]]
    sig1[0].depends_on_hi_take_groups = [[dep_take]]
    return _cfg(sigb + sig1)


def _assign_lines(out: str) -> list[str]:
    return [line for line in out.splitlines() if line.strip().startswith("assign")]


class TestRailIndex:
    def test_base_name_points_to_head(self):
        rails = _vec("SIGB", 2)
        idx = rail_index(rails)
        assert idx["SIGB"] is rails[0]
        assert idx["SIGB[1]"] is rails[1]

    def test_scalar_rail_is_unaffected(self):
        en = PowerRail("EN", "output")
        assert rail_index([en])["EN"] is en

    def test_no_dim_legacy_vector_has_no_base_alias(self):
        legacy = [PowerRail(f"OLD[{i}]", "output", group_base="OLD", bit_index=i) for i in range(2)]
        idx = rail_index(legacy)
        assert "OLD" not in idx
        assert idx["OLD[1]"] is legacy[1]


class TestBaseDependency:
    def test_base_dep_with_take_validates(self):
        cfg = _ripple_cfg("SIGB", form_to_take(REL_ROW, -1, 0))
        ok, errs = validate(cfg)
        assert ok, errs

    def test_base_dep_verilog_matches_element_dep(self):
        """同一張圖，base 名 + Take 與舊的元素名 + Take 產生相同的 assign。"""
        element = _ripple_cfg("SIGB[0]", form_to_take(REL_ROW, -1, 0))
        base = _ripple_cfg("SIGB", form_to_take(REL_ROW, -1, 0))
        assert _assign_lines(generate_verilog(base)) == _assign_lines(generate_verilog(element))
        assert _assign_lines(generate_verilog(base))

    def test_base_dep_without_take_is_error(self):
        cfg = _ripple_cfg("SIGB", None)
        ok, errs = validate(cfg)
        assert not ok
        assert any("SIGB" in e and "Take" in e for e in errs), errs

    def test_resolve_base_dep_yields_take_ref(self):
        cfg = _ripple_cfg("SIGB", form_to_take(REL_ROW, 0, 0))
        name_to_rail = rail_index(cfg.rails)
        leaf = resolve_dep("SIGB", "hi", name_to_rail, form_to_take(REL_ROW, 0, 0))
        assert isinstance(leaf, TakeRef)
        assert leaf.base == "SIGB" and leaf.ref_ndim == 1

    def test_resolve_base_dep_without_take_raises(self):
        cfg = _ripple_cfg("SIGB", None)
        with pytest.raises(ValueError, match="SIGB"):
            resolve_dep("SIGB", "hi", rail_index(cfg.rails), None)


class TestDependencyPicker:
    def test_vector_offers_base_name_only(self):
        rails = _vec("SIGB", 2) + [PowerRail("EN", "output")]
        values = [value for value, _ in dependency_options(rails)]
        assert "SIGB" in values and "EN" in values
        assert "SIGB[0]" not in values and "SIGB[1]" not in values

    def test_new_dependency_on_vector_writes_default_take(self):
        owner = _vec("SIG1", 2)[0]
        rails = _vec("SIGB", 2)
        take = new_dependency_take(owner, rail_index(rails), "SIGB")
        assert take == form_to_take(REL_ROW, 0, 0)

    def test_scalar_owner_on_vector_writes_fixed_index_take(self):
        owner = PowerRail("EN", "output")
        rails = _vec("SIGB", 2)
        take = new_dependency_take(owner, rail_index(rails), "SIGB")
        assert take == form_to_take(ABS_ROW, 0, 0)

    def test_scalar_dependency_has_no_take(self):
        owner = _vec("SIG1", 2)[0]
        rails = [PowerRail("EN", "output")]
        assert new_dependency_take(owner, rail_index(rails), "EN") is None


class TestBaseDependencyCycle:
    def _self_cfg(self, take) -> PowerSeqConfig:
        rails = _vec("SIGA", 2)
        rails[0].depends_on_hi = ["SIGA"]
        rails[0].depends_on_hi_groups = [["SIGA"]]
        rails[0].depends_on_hi_use_groups = [["hi"]]
        rails[0].depends_on_hi_take_groups = [[take]]
        return _cfg(rails)

    def test_same_element_self_ref_is_loop(self):
        cfg = self._self_cfg(form_to_take(REL_ROW, 0, 0))
        assert find_circular_dependencies(cfg)
        ok, _ = validate(cfg)
        assert not ok

    def test_ripple_self_ref_is_not_loop(self):
        cfg = self._self_cfg(form_to_take(REL_ROW, -1, 0))
        assert find_circular_dependencies(cfg) == []
        ok, errs = validate(cfg)
        assert ok, errs

    def test_base_loop_matches_element_loop(self):
        """base 名與元素名在循環判定上一致（同元素自環都報錯）。"""
        base = self._self_cfg(form_to_take(REL_ROW, 0, 0))
        rails = _vec("SIGA", 2)
        rails[0].depends_on_hi = ["SIGA[0]"]
        rails[0].depends_on_hi_groups = [["SIGA[0]"]]
        rails[0].depends_on_hi_use_groups = [["hi"]]
        rails[0].depends_on_hi_take_groups = [[form_to_take(REL_ROW, 0, 0)]]
        element = _cfg(rails)
        assert bool(find_circular_dependencies(base)) == bool(find_circular_dependencies(element))
