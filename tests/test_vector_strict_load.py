"""第 6 步：嚴格載入。

- 沒有維度的舊向量（有 width_expr、無 dim_params）載入即報錯，列出名稱。
- 維度向量的元素名引用（`VOUT[k]`）為 validator 錯誤，訊息指向遷移腳本。
"""
import pytest

from core.config_models import Parameter, PowerRail, PowerSeqConfig
from core.take_rules import REL_ROW, form_to_take
from core.validator import validate


def _load(rails_dicts):
    return PowerSeqConfig.from_dict({
        "parameters": [{"name": "NUM_CPU", "value": 2}],
        "dimensions": ["NUM_CPU"],
        "rails": rails_dicts,
    })


class TestNoDimLegacyLoad:
    def test_loading_no_dim_vector_is_rejected_with_name(self):
        with pytest.raises(ValueError) as exc:
            _load([{"name": "OLD", "seq_type": "output", "width_expr": "NUM_CPU",
                    "bits": [{}, {}]}])
        assert "OLD" in str(exc.value)

    def test_dimensioned_vector_loads(self):
        cfg = _load([{"name": "NEW", "seq_type": "output", "width_expr": "NUM_CPU",
                      "dim_params": ["NUM_CPU"], "bits": [{}, {}]}])
        assert [r.name for r in cfg.rails] == ["NEW[0]", "NEW[1]"]


class TestElementRefIsValidatorError:
    def _cfg(self, dep, take):
        rails = [PowerRail(f"SIGB[{i}]", "output", group_base="SIGB", bit_index=i,
                           width_expr="NUM_CPU", dim_params=["NUM_CPU"]) for i in range(2)]
        owner = PowerRail("SIG1", "output")
        owner.depends_on_hi = [dep]
        owner.depends_on_hi_groups = [[dep]]
        owner.depends_on_hi_use_groups = [["hi"]]
        owner.depends_on_hi_take_groups = [[take]]
        return PowerSeqConfig(rails=rails + [owner], parameters=[Parameter("NUM_CPU", 2)],
                              dimensions=["NUM_CPU"])

    def test_element_name_ref_is_error_pointing_to_migration(self):
        cfg = self._cfg("SIGB[1]", form_to_take(REL_ROW, 0, 0))
        ok, errs = validate(cfg)
        assert not ok
        assert any("SIGB[1]" in e and "migrate_vector_refs" in e for e in errs), errs

    def test_base_name_with_take_is_clean(self):
        cfg = self._cfg("SIGB", form_to_take(REL_ROW, 0, 0))
        ok, errs = validate(cfg)
        assert ok, errs
