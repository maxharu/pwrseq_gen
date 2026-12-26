"""維度向量的產生器測試（1D 維度 N=2）。

守住兩件事：
  1. Verilog 遇群組 rail 只在 bit 0 收合輸出一條 bus（port/wire/cond wire/PSEQCELL/DEB 皆加寬
     WIDTH=(N)），其餘 bit 不另外產生訊號；condition assign 依 gv_row 展開（每 bit 渲染自己的條件）。
  2. C 逐 rail 自然產生 N 個 pwrcell（陣列宣告 pwrcell_t base[N]，條件逐 bit 索引）。

無 vector 的 demo.v / demo.c byte 不變由 tests/test_golden_exports.py 把關，不在此重複。
"""
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from codegen.c_generator import generate_c
from codegen.verilog_generator import generate_verilog
from core.config_models import ConditionConfig, PowerRail, PowerSeqConfig
from tests.vector_fixtures import dim_config, dim_vector


def _vector_config() -> PowerSeqConfig:
    """一個 scalar input（EN）、一個 vector input（VIN，含 debounce）、一個 vector output（VOUT）。"""
    en = PowerRail("EN", seq_type="input", deb_enable=False)
    vin = dim_vector("VIN", "input", 2)
    vout = dim_vector("VOUT", "output", 2, ConditionConfig(depends_on_hi_groups=[["EN"]]))
    return dim_config([en] + vin + vout)


class TestVerilogVectorCollapse:
    def test_output_bus_port_and_wire(self):
        out = generate_verilog(_vector_config())
        # VOUT 為最後一個 port（結尾逗號會被去除），只斷言 bus 宣告本體
        assert "output [(N)-1:0] oVOUT" in out
        assert "wire [(N)-1:0] vout;" in out
        assert "wire [(N)-1:0] vout_hi" in out

    def test_single_pseqcell_width_k(self):
        out = generate_verilog(_vector_config())
        # 只有一個 PSEQCELL 實例代表整個群組，WIDTH=(N)
        assert out.count("u_vout ") == 1
        pseq_line = next(ln for ln in out.splitlines() if "u_vout " in ln)
        assert ".WIDTH((N))" in pseq_line
        # 其餘 bit 不另外產生訊號
        assert "vout_1" not in out
        assert "u_vout_0" not in out

    def test_output_body_assign_per_gv_row(self):
        out = generate_verilog(_vector_config())
        # 條件依 gv_row 展開（取代整條 bus 的單一 assign）
        assert "for (gv_row=0; gv_row<N; gv_row=gv_row+1) begin : g_vout" in out
        assert "    assign vout_hi   [gv_row] = (iEN);" in out
        assert "    assign vout_lo   [gv_row] = 1'b0;  // No Lo condition" in out
        assert "    assign vout_force[gv_row] = 1'b0;  // No Force condition" in out
        # 舊的整條 bus assign 消失
        assert "assign vout_hi = " not in out

    def test_continuous_assignment_bus(self):
        out = generate_verilog(_vector_config())
        assert re.search(r"assign oVOUT\s*=\s*vout;", out)

    def test_input_vector_deb_bus_width_k(self):
        out = generate_verilog(_vector_config())
        assert "input  [(N)-1:0] iVIN," in out
        assert "wire [(N)-1:0] vin_deb;" in out
        assert out.count("u_deb_vin ") == 1
        deb_line = next(ln for ln in out.splitlines() if "u_deb_vin " in ln)
        assert ".WIDTH((N))" in deb_line
        assert "vin_1" not in out


class TestCVectorArray:
    """群組收合成陣列宣告 `pwrcell_t base[N];` + 所有引用改索引 `base[i]`；條件仍逐 bit。"""

    def test_array_declaration_replaces_per_bit_members(self):
        out = generate_c(_vector_config())
        assert "pwrcell_t vout[N_MAX];" in out
        # 不再有逐 bit 的成員名
        assert "pwrcell_t vout_0" not in out
        assert "pwrcell_t vout_1" not in out
        assert "vout_0" not in out
        assert "vout_1" not in out

    def test_handle_loop_with_gpio_table(self):
        out = generate_c(_vector_config())
        # 專屬 typedef（自成一體，不要求改 firmware）
        assert "typedef struct { GPIO_T* port; UINT32 pin; } pwrseq_gpio_ref_t;" in out
        # 每個 vector base 一張 GPIO 表，用 header 既有的 _PORT / _BIT 符號
        assert (
            "static const pwrseq_gpio_ref_t vout_gpio[N_MAX] = "
            "{ { VOUT_0_PORT, VOUT_0_BIT }, { VOUT_1_PORT, VOUT_1_BIT } };"
        ) in out
        # for 迴圈取代 N 行離散 handle；GPIO 由表索引取代單一 macro
        assert "for (UINT8 r = 0; r < N; r++)" in out
        assert "pwrcell_handle(&power_var.vout[r]," in out
        assert "vout_gpio[r].port, vout_gpio[r].pin" in out
        # 舊的逐行離散 handle 消失
        assert "pwrcell_handle(&power_var.vout[0]" not in out
        assert "pwrcell_handle(&power_var.vout[1]" not in out

    def test_condition_loop_uses_head_for_all_bits(self):
        # 維度向量條件以 head（bit0）為準、整組一個 for 迴圈（ROADMAP「C generator 補齊」Step 1）；
        # 舊的逐 bit 各自條件已取消，bit1 的 force 不再輸出。
        out = generate_c(_vector_config())
        assert "for (UINT8 r = 0; r < N; r++)" in out
        assert "power_var.vout[r].hi.condition" in out
        assert "power_var.vout[1].force" not in out

    def test_init_uses_for_loop_for_vector(self):
        out = generate_c(_vector_config())
        init = out.split("void power_Init(void)")[1].split("\n}\n")[0]
        assert "    for (UINT8 r = 0; r < N; r++)\n        pwrcell_Init(&power_var.vout[r]);" in init
        # 逐元素的 Init 呼叫消失（static 初始化區塊仍逐元素列出，不在 Init 內）
        assert "pwrcell_Init(&power_var.vout[0]" not in out
        assert "pwrcell_Init(&power_var.vout[1]" not in out


def _vector_and_scalar_cond_config() -> PowerSeqConfig:
    """同時含 vector（有 width 前綴 `[(N)-1:0]`）與純量 cond head，用來驗證 condition wire 對齊。"""
    en_a = dim_vector("EN_A", "output", 2)
    en_b = PowerRail("EN_B", seq_type="output")
    return dim_config(en_a + [en_b])


class TestVerilogCondWireAlign:
    """condition signal wire 宣告：純量行在 `wire` 後補等寬空白，使 `_hi` 名稱與 vector 行對齊。"""

    def test_scalar_wire_aligns_with_vector(self):
        out = generate_verilog(_vector_and_scalar_cond_config())
        lines = out.splitlines()
        vline = next(line for line in lines if "en_a_hi" in line)
        sline = next(line for line in lines if "en_b_hi" in line)
        # 純量行 `wire` 後補了空白（不是緊接名稱）
        assert sline.startswith("wire  ")
        # 兩行的 `_hi` 名稱起始欄位相同
        assert vline.index("en_a_hi") == sline.index("en_b_hi")
