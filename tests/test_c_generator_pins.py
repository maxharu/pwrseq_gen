"""腳位用單一 token（`#define o_X PB9`）：output → o_NAME、input → i_NAME，直接讀寫，不經 oemgpio_*。"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from codegen.c_generator import generate_c
from core.config_models import PowerRail, PowerSeqConfig
from core.validator import check_generated_identifier_collisions
from tests.vector_fixtures import dim_config, dim_group

VAR = "pwrseq_pin_var"


def _gen(rails: list[PowerRail]) -> str:
    return generate_c(PowerSeqConfig(rails=rails), "pwrseq_pin.c")


def _cond_on(name: str, seq_type: str, dep: str, **kwargs) -> PowerRail:
    return PowerRail(name, seq_type, depends_on_hi=[dep], depends_on_hi_groups=[[dep]], **kwargs)


def test_scalar_pins_are_read_and_written_directly():
    out = _gen([
        PowerRail("PG", "input"),
        _cond_on("EN", "output", "PG"),
        _cond_on("NEXT", "output", "EN"),
        _cond_on("LED", "output", "PG", cell_enable=False),
    ])

    assert "= ((i_PG));" in out
    assert "= ((o_EN));" in out  # 讀回自己的 output 腳位
    assert re.search(r"pwrcell_handle\(&pwrseq_pin_var\.en +, [\w.]+, [\w.]+, &o_EN +\);", out)
    assert "if (((i_PG))) o_LED = 1; else o_LED = 0;" in out
    for gone in ("oemgpio", "_PORT", "_BIT", "GPIO_T"):
        assert gone not in out


def test_prefix_already_in_the_name_is_not_repeated():
    out = _gen([
        PowerRail("i_PB6_ADC", "input"),
        PowerRail("o_Mismatch", "input"),  # 前綴和類型不符：照樣加上類型的前綴
        _cond_on("o_EROT_EN", "output", "i_PB6_ADC"),
        _cond_on("X", "output", "o_Mismatch"),
    ])

    assert "= ((i_PB6_ADC));" in out
    assert "&o_EROT_EN" in out
    assert "= ((i_O_MISMATCH));" in out
    assert "i_I_" not in out and "o_O_" not in out


def test_two_signals_sharing_one_pin_name_are_rejected():
    cfg = PowerSeqConfig(rails=[PowerRail("EN", "output"), PowerRail("o_EN", "output")])
    errors = check_generated_identifier_collisions(cfg)
    assert errors == ["'o_EN' and 'EN' both generate C pin name 'o_EN'"]


def test_two_dimensional_pin_names_are_checked_by_row_and_col():
    sizes = {"NR": 2, "NC": 2}
    bus = dim_group("BUS", "output", ["NR", "NC"], sizes)
    cfg = dim_config(bus + [PowerRail("BUS_1_1", "output")], sizes)
    assert check_generated_identifier_collisions(cfg) == [
        "'BUS_1_1' and 'BUS[3]' both generate C pin name 'o_BUS_1_1'"]


def test_vector_tables_hold_pin_register_pointers():
    sizes = {"N": 2}
    bus = dim_group("BUS", "output", ["N"], sizes)
    nc = dim_group("NC", "output", ["N"], sizes)
    for r in nc:
        r.cell_enable = False
    for r in bus + nc:
        r.depends_on_hi = ["OUT"]
        r.depends_on_hi_groups = [["OUT"]]
    rails = bus + nc + [_cond_on("OUT", "output", "BUS[1]")]
    out = generate_c(dim_config(rails, sizes), "pwrseq_pin.c")

    assert re.search(r"static volatile uint32_t\* const bus_gpio\[N\] = \{ PWRSEQ_PINS\(N, o_BUS\) \};", out)
    assert re.search(r"#define PWRSEQ_PIN\(b_, i_\) +&b_##_##i_\n", out)
    assert "typedef struct { GPIO_T*" not in out and "pwrseq_gpio_ref_t" not in out
    assert "&& *bus_gpio[1])" in out
    assert re.search(r"pwrcell_handle\(&pwrseq_pin_var\.bus\[r\], [\w.]+, [\w.]+, bus_gpio\[r\]\);", out)
    assert "*nc_gpio[r] = 1;" in out and "else *nc_gpio[r] = 0;" in out


def test_vector_without_parameters_lists_pointers():
    rails = [PowerRail(f"VOUT[{i}]", "output", group_base="VOUT", bit_index=i, width_expr="2") for i in range(2)]
    out = _gen(rails)
    assert re.search(r"vout_gpio\[2\] = \{ &o_VOUT_0, &o_VOUT_1 \};", out)


def test_reference_pwrcell_takes_one_pin_pointer():
    signatures = []
    for name in ("pwrcell.h", "pwrcell.c"):
        with open(os.path.join(ROOT, "src", "reference", name), encoding="utf-8") as f:
            text = f.read()
        assert "oemgpio" not in text and "GPIO_T" not in text
        signatures.append(re.search(r"void pwrcell_handle\(([^)]*)\)", text).group(1))

    assert signatures[0] == signatures[1]
    assert signatures[0].split(", ")[1:] == ["const UINT8 t_hi", "const UINT8 t_lo",
                                             "volatile uint32_t* pin"]
