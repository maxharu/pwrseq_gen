"""A2 vector 模型 + 序列化測試。

守住三件事：
  1. 維度向量展開成 base[i] 並帶正確的群組 metadata（dim_vector 夾具）。
  2. 含 vector 的 config 經 to_dict→from_dict 收合/展開後 round-trip 相等。
  3. 無 vector 的既有存檔（templates/demo_json.json）載入後 to_dict 不變——
     加了群組 metadata 不能改到舊檔的序列化。
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.config_models import (
    ConditionConfig,
    PowerRail,
    PowerSeqConfig,
    eval_width,
)
from tests.vector_fixtures import dim_config, dim_vector

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEMO_JSON = os.path.join(ROOT, "templates", "demo_json.json")


def test_eval_width_integer_string():
    assert eval_width("2") == 2
    assert eval_width(" 4 ") == 4


class TestVectorRoundTrip:
    def _vector_config(self) -> PowerSeqConfig:
        head = ConditionConfig(depends_on_hi_groups=[["EN"]], depends_on_lo_groups=[["EN"]])
        rails = [PowerRail(name="EN", seq_type="input", deb_enable=True)] + dim_vector(
            "VOUT", "output", 2, head,
        )
        return dim_config(rails)

    def test_to_dict_collapses_group_to_one_entry(self):
        d = self._vector_config().to_dict()
        names = [r["name"] for r in d["rails"]]
        assert names == ["EN", "VOUT"]  # 群組收合成一筆
        vout = d["rails"][1]
        assert vout["width_expr"] == "N"
        assert vout["dim_params"] == ["N"]
        # 共用物理在頂層，條件在 head（bit 0）
        assert "cycle_hi" in vout
        assert vout["bits"][0]["depends_on_hi_groups"] == [["EN"]]

    def test_round_trip_equal_and_expands(self):
        cfg = self._vector_config()
        d1 = cfg.to_dict()
        cfg2 = PowerSeqConfig.from_dict(d1)
        d2 = cfg2.to_dict()
        assert d1 == d2
        # from_dict 展開回扁平 rails
        assert [r.name for r in cfg2.rails] == ["EN", "VOUT[0]", "VOUT[1]"]
        vout = [r for r in cfg2.rails if r.group_base == "VOUT"]
        assert [r.bit_index for r in vout] == [0, 1]
        assert vout[0].get_hi_groups() == [["EN"]]


def test_legacy_json_to_dict_unchanged():
    """無群組 metadata 的舊檔載入後 to_dict 必須與原檔邏輯一致（byte/dict 不變）。"""
    with open(DEMO_JSON, encoding="utf-8") as f:
        data = json.load(f)
    cfg = PowerSeqConfig.from_dict(data)
    assert cfg.to_dict() == data
