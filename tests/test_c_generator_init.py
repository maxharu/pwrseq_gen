"""cycle／polar 由 `_Init()` 傳給 `pwrcell_Init`，結構變數宣告不帶初值。

純量逐行；vector 依第一維併成一個迴圈，2 維在內層依第二維再分。
"""
import os
import re
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "src"))

from codegen.c_generator import generate_c
from core.config_models import PowerRail
from tests.vector_fixtures import dim_config, dim_group

FILE = "pwrseq_init.c"
VAR = "pwrseq_init_var"
SIZES = {"NR": 2, "NC": 3, "M": 4}
TIME_CLEAR = (f"\n\n    {VAR}.time_isr.t_1us = 0;\n"
              f"    {VAR}.time.t_1us     = 0;")


def _gen(rails: list[PowerRail]) -> str:
    return generate_c(dim_config(rails, SIZES), FILE)


def _init_body(out: str) -> str:
    return out.split("void pwrseq_init_Init(void)\n{\n")[1].split("\n}\n")[0]


def test_variable_is_declared_without_initial_values():
    out = _gen(dim_group("BUS", "output", ["NR", "NC"], SIZES) + [PowerRail("A", "output")])

    assert f"\n_{VAR} {VAR};\n" in out
    assert ".cycle" not in out and ".polar" not in out
    assert "PWRSEQ_CELL" not in out and "PWRSEQ_REPEAT" not in out


def test_scalars_first_then_one_loop_per_first_dimension():
    rails = (dim_group("BUS", "output", ["NR", "NC"], SIZES)
             + [PowerRail("PSU_EN", "output", cycle_hi=12, cycle_lo=3, force_val=1)]
             + dim_group("LONG_NAME", "output", ["NR"], SIZES)
             + dim_group("GRID2", "output", ["NR", "NC"], SIZES)
             + dim_group("VV", "output", ["NR"], SIZES)
             + [PowerRail("B", "output")])

    assert _init_body(_gen(rails)) == (
        f"    pwrcell_Init(&{VAR}.psu_en, 12, 3, 1);\n"
        f"    pwrcell_Init(&{VAR}.b,       8, 4, 0);\n"
        "\n"
        "    for (UINT8 r = 0; r < NR; r++)\n"
        "    {\n"
        f"        pwrcell_Init(&{VAR}.long_name[r],  8, 4, 0);\n"
        f"        pwrcell_Init(&{VAR}.vv[r],         8, 4, 0);\n"
        "        for (UINT8 c = 0; c < NC; c++)\n"
        "        {\n"
        f"            pwrcell_Init(&{VAR}.bus[r][c],    8, 4, 0);\n"
        f"            pwrcell_Init(&{VAR}.grid2[r][c],  8, 4, 0);\n"
        "        }\n"
        "    }" + TIME_CLEAR
    )


def test_vectors_with_different_first_dimension_get_their_own_loop():
    rails = dim_group("A", "output", ["NR"], SIZES) + dim_group("B", "output", ["M"], SIZES)

    assert _init_body(_gen(rails)) == (
        "    for (UINT8 r = 0; r < NR; r++)\n"
        f"        pwrcell_Init(&{VAR}.a[r], 8, 4, 0);\n"
        "\n"
        "    for (UINT8 r = 0; r < M; r++)\n"
        f"        pwrcell_Init(&{VAR}.b[r], 8, 4, 0);" + TIME_CLEAR
    )


def test_reference_pwrcell_accepts_the_values():
    signature = ("void pwrcell_Init(pwrcell_t* info, const UINT8 cycle_hi, "
                 "const UINT8 cycle_lo, const UINT8 polar)")
    reference = os.path.join(_ROOT, "src", "reference")
    with open(os.path.join(reference, "pwrcell.h"), encoding="utf-8") as f:
        header = f.read()
    with open(os.path.join(reference, "pwrcell.c"), encoding="utf-8") as f:
        source = f.read()

    assert f"{signature};" in header
    assert signature in source
    assert "const UINT8 cycle;" not in header and "const UINT8 polar;" not in header
    for field, value in (("hi.cycle", "cycle_hi"), ("lo.cycle", "cycle_lo"), ("force.polar", "polar")):
        assert re.search(rf"info->{re.escape(field)} += {value};", source)
