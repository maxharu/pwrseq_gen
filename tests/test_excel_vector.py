"""Excel 與向量（Q20 a）。

Excel 尚未支援維度向量，所以：
  1. 匯入 Width/Bits 大於 1 的節點直接報錯（本檔守住）。
  2. 匯出含向量的專案由匯出閘門阻擋（第 9 步另有測試）。
core 的 rail→node 切分 group_rails_into_nodes 對維度向量仍正確（本檔守住）。
"""
import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.config_edit import group_rails_into_nodes
from core.config_models import ConditionConfig, PowerRail, PowerSeqConfig
from tests.vector_fixtures import dim_vector

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_TEMPLATES = (
    "powerseq_nodes_template.xlsx",
    "powerseq_nodes_template_new.xlsm",
    "powerseq_nodes_template_fixed.xlsm",
    "powerseq_nodes_template.xlsm",
)
HAS_TEMPLATE = any(os.path.isfile(os.path.join(ROOT, "templates", n)) for n in _TEMPLATES)


class TestGroupRailsIntoNodes:
    def test_scalar_and_vector_split(self):
        en = PowerRail("EN", seq_type="input")
        vout = dim_vector("VOUT", "output", 2, ConditionConfig())
        nodes = group_rails_into_nodes([en] + vout)
        assert [len(n) for n in nodes] == [1, 2]
        assert nodes[0][0].name == "EN"
        assert [r.name for r in nodes[1]] == ["VOUT[0]", "VOUT[1]"]


@pytest.mark.skipif(not HAS_TEMPLATE, reason="excel template missing")
class TestExcelVectorImportRejected:
    def test_width_greater_than_one_is_rejected(self):
        pytest.importorskip("openpyxl")
        from openpyxl import load_workbook

        from excel.excel_export import export_powerseq_to_excel
        from excel.excel_import import load_powerseq_from_excel

        # 先匯出純量專案，再把 EN 的 Width/Bits（第 11 欄，第一個節點列）改成 2 模擬向量。
        scalar = PowerSeqConfig(module_name="VEC", pulses=["Pulse_1us"],
                                rails=[PowerRail("EN", seq_type="input", deb_enable=False)])
        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as f:
            path = f.name
        try:
            export_powerseq_to_excel(scalar, path)
            wb = load_workbook(path)
            ws = wb["Nodes"]
            assert ws.cell(4, 1).value == "EN"
            ws.cell(4, 11).value = 2
            wb.save(path)
            with pytest.raises(ValueError, match="暫不支援向量"):
                load_powerseq_from_excel(path)
        finally:
            os.unlink(path)

