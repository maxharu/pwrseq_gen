"""匯出 C 時一併產生同名 `.h`：腳位定義（留空給使用者填）與函式宣告；
重新匯出只補缺的，已寫的內容一個位元組都不動。"""
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from codegen import generate_c, generate_c_header
from core.config_models import PowerRail, PowerSeqConfig
from pipeline import export
from tests.vector_fixtures import dim_config, dim_group


def _cfg(*extra: PowerRail) -> PowerSeqConfig:
    sizes = {"NR": 2, "NC": 2}
    rails = [
        PowerRail("PG", "input"),
        PowerRail("EN", "output", depends_on_hi=["PG"], depends_on_hi_groups=[["PG"]]),
        PowerRail("WIRE", "internal", depends_on_hi=["PG"], depends_on_hi_groups=[["PG"]]),
        *dim_group("BUS", "output", ["NR", "NC"], sizes),
        *extra,
    ]
    for rail in rails:
        if rail.group_base == "BUS" and rail.bit_index == 0:
            rail.depends_on_hi = ["PG"]
            rail.depends_on_hi_groups = [["PG"]]
    return dim_config(rails, sizes)


def _defines(header: str) -> list[str]:
    return re.findall(r"(?m)^#define ([io]_\w+)", header)


def test_new_header_lists_every_pin_left_empty():
    header, pins, functions = generate_c_header(_cfg(), "x15_pseq.c")

    assert _defines(header) == ["o_EN", "o_BUS_0_0", "o_BUS_0_1", "o_BUS_1_0", "o_BUS_1_1", "i_PG"]
    assert (pins, functions) == (6, 3)
    assert all(line.split()[2:] == [] for line in header.splitlines() if line.startswith("#define i_"))
    assert all(line.split()[2:] == [] for line in header.splitlines() if line.startswith("#define o_"))
    assert header.index("// Output Pins") < header.index("o_EN") < header.index("// Input Pins") < header.index("i_PG")
    assert "#ifndef X15_PSEQ_H\n#define X15_PSEQ_H\n" in header
    assert header.rstrip().endswith("#endif  //X15_PSEQ_H")
    assert "WIRE" not in header.upper()


def test_new_header_follows_the_pwrcell_layout():
    header = generate_c_header(_cfg(), "x15_pseq.c")[0]
    reference = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                             "src", "reference", "pwrcell.h")
    with open(reference, encoding="utf-8") as f:
        layout = f.read()

    def sections(text: str) -> list[str]:
        return re.findall(r"(?m)^/{60}\n// (.+?) *//\n/{60}$", text)

    assert sections(header) == sections(layout)
    assert sections(header) == ["Include File", "Definitions", "Function Declaration"]
    assert '// Include File                                           //\n' + "/" * 60 + '\n#include "_user.h"\n\n' in header
    definitions = header.split("// Definitions")[1].split("// Function Declaration")[0]
    assert "\n// Output Pins\n#define o_EN" in definitions
    assert "\n// Input Pins\n#define i_PG" in definitions


def test_source_includes_its_header_after_the_user_header():
    out = generate_c(_cfg(), "out/x15_pseq.c")
    assert '#include "_user.h"\n#include "x15_pseq.h"\n' in out


def test_scalar_pin_reads_are_parenthesized_so_an_empty_define_is_a_syntax_error():
    rails = [
        PowerRail("A", "input"),
        PowerRail("B", "input"),
        PowerRail("OUT", "output", depends_on_hi=["A", "B"], depends_on_hi_groups=[["A", "B"]],
                  depends_on_hi_inv_groups=[[True, False]]),
    ]
    out = generate_c(PowerSeqConfig(rails=rails), "p.c")
    condition = re.search(r"out\.hi\.condition += (.*);", out).group(1)
    assert "(i_A)" in condition and "(i_B)" in condition
    assert not re.search(r"(?<!\()\bi_[AB]\b", condition)


def test_merge_keeps_filled_values_and_adds_only_the_missing_pins():
    header = generate_c_header(_cfg(), "x15_pseq.c")[0]
    edited = re.sub(r"(?m)^(#define o_EN)\b.*$", r"\1    PB9    // 我的腳位", header)
    edited = re.sub(r"(?m)^#define i_PG\b.*$", "// #define i_PG    main.h 已定義", edited)

    merged, pins, functions = generate_c_header(_cfg(PowerRail("NEW", "input")), "x15_pseq.c", edited)

    assert (pins, functions) == (1, 0)
    head, tail = merged.split("#define i_NEW")
    assert head.startswith(edited[:edited.rindex("#endif")])  # 原有內容原封不動
    assert tail.strip() == "#endif  //X15_PSEQ_H"
    assert "#define i_PG" not in _defines_block(merged)  # 註解掉的定義視為已處理


def _defines_block(header: str) -> str:
    return "\n".join(line for line in header.splitlines() if line.startswith("#define"))


def test_header_declares_exactly_the_functions_the_source_defines():
    cfg = _cfg(PowerRail("SLOW", "output", pulse_hi="Pulse_1ms", depends_on_hi=["PG"],
                         depends_on_hi_groups=[["PG"]]))
    source = generate_c(cfg, "x15_pseq.c")
    header = generate_c_header(cfg, "x15_pseq.c")[0]

    defined = re.findall(r"(?m)^(void x15_pseq_\w+\(void\))$", source)
    assert "void x15_pseq_timer_1ms_ISR(void)" in defined
    assert re.findall(r"(?m)^(void \w+\(void\));$", header) == defined


def test_merge_adds_only_the_missing_declarations():
    header = generate_c_header(_cfg(), "x15_pseq.c")[0]
    # 使用者自己加過 Init、把 ISR 註解掉；mainLoop 只在註解裡被提到
    old = header.replace("void x15_pseq_mainLoop(void);", "// x15_pseq_mainLoop() 在主迴圈呼叫")
    old = old.replace("void x15_pseq_timer_1us_ISR(void);", "// void x15_pseq_timer_1us_ISR(void);")

    merged, pins, functions = generate_c_header(_cfg(), "x15_pseq.c", old)

    assert (pins, functions) == (0, 1)
    assert merged.count("void x15_pseq_Init(void);") == 1
    assert merged.count("void x15_pseq_timer_1us_ISR(void);") == 1
    assert merged.count("\nvoid x15_pseq_mainLoop(void);\n") == 1


def test_merge_with_nothing_missing_returns_no_change():
    header = generate_c_header(_cfg(), "x15_pseq.c")[0]
    assert generate_c_header(_cfg(), "x15_pseq.c", header) == (None, 0, 0)


def test_merge_appends_at_the_end_of_a_header_without_our_guard():
    merged, pins, _ = generate_c_header(_cfg(), "x15_pseq.c", "#ifdef X\n#define o_EN PB9\n#endif\n")
    assert pins == 5
    assert merged.startswith("#ifdef X\n#define o_EN PB9\n#endif\n")


def _banner(title: str) -> str:
    bar = "/" * 60
    return f"{bar}\n// {title.ljust(55)}//\n{bar}\n"


def _old_layout(tail: str) -> str:
    """加入區塊標題之前匯出的 .h。"""
    return ("#ifndef X15_PSEQ_H\n#define X15_PSEQ_H\n\n"
            "// Fill in each pin, e.g. `#define o_X PB9`. Re-export only adds missing names;\n"
            "// comment a line out if the project already defines that name.\n\n"
            + _banner("Output Pins")
            + "#define o_EN      PB9\n#define o_BUS_0_0\n#define o_BUS_0_1\n"
              "#define o_BUS_1_0\n#define o_BUS_1_1\n\n"
            + _banner("Input Pins") + "#define i_PG\n\n" + tail + "\n#endif  //X15_PSEQ_H\n")


_DECLARATIONS = ("void x15_pseq_Init(void);\nvoid x15_pseq_timer_1us_ISR(void);\n"
                 "void x15_pseq_mainLoop(void);\n")
_INCLUDE = _banner("Include File") + '#include "_user.h"\n\n' + _banner("Definitions")


def _upgraded(old: str, above_declarations: str) -> str:
    out = old.replace("// Fill in", _INCLUDE + "// Fill in")
    return out.replace(above_declarations, _banner("Function Declaration") + above_declarations, 1)


@pytest.mark.parametrize("eol", ["\n", "\r\n"])
def test_re_export_adds_the_missing_section_titles_and_nothing_else(eol):
    old = _old_layout("// Added by re-export\n" + _DECLARATIONS)
    expected = _upgraded(old, "// Added by re-export")

    merged, pins, functions = generate_c_header(_cfg(), "x15_pseq.c", old.replace("\n", eol))

    assert (pins, functions) == (0, 0)
    assert merged == expected.replace("\n", eol)
    assert generate_c_header(_cfg(), "x15_pseq.c", merged) == (None, 0, 0)


def test_titles_are_added_around_declarations_appended_in_the_same_export():
    merged, pins, functions = generate_c_header(_cfg(), "x15_pseq.c", _old_layout(""))

    assert (pins, functions) == (0, 3)
    assert merged.count(_banner("Function Declaration")
                        + "// Added by re-export\nvoid x15_pseq_Init(void);\n") == 1
    assert _INCLUDE + "// Fill in" in merged


def test_header_without_our_guard_gets_no_titles():
    foreign = "#define o_EN PB9\n"
    merged = generate_c_header(_cfg(), "x15_pseq.c", foreign)[0]
    assert "/" * 60 not in merged


def test_export_reports_a_title_only_update(tmp_path):
    header = tmp_path / "x15_pseq.h"
    header.write_bytes(_old_layout(_DECLARATIONS).encode())

    result = export(_cfg(), "c", str(tmp_path / "x15_pseq.c"))

    assert result.summary.endswith("x15_pseq.h (added section titles)")
    assert header.read_bytes().decode() == _upgraded(_old_layout(_DECLARATIONS), "void x15_pseq_Init")


def test_export_writes_the_header_and_keeps_foreign_bytes_on_re_export(tmp_path):
    source = tmp_path / "x15_pseq.c"
    header = tmp_path / "x15_pseq.h"

    result = export(_cfg(), "c", str(source))
    assert result.summary == "Generated C: x15_pseq.c, x15_pseq.h (new, 6 pins, 3 functions)"

    # 使用者用 CP950 存檔並加了中文註解，換行為 CRLF
    mine = header.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    mine = mine.replace(b"#define o_EN", "// 電源致能\r\n#define o_EN PB9".encode("cp950"), 1)
    header.write_bytes(mine)

    assert export(_cfg(), "c", str(source)).summary.endswith("x15_pseq.h (unchanged)")
    assert header.read_bytes() == mine

    result = export(_cfg(PowerRail("NEW", "input")), "c", str(source))
    assert result.summary.endswith("x15_pseq.h (added 1 pins)")
    updated = header.read_bytes()
    assert updated.startswith(mine[:mine.rindex(b"#endif")])
    assert b"#define i_NEW" in updated
    assert updated.count(b"\n") == updated.count(b"\r\n")


def test_invalid_config_writes_no_header(tmp_path):
    cfg = PowerSeqConfig(rails=[PowerRail("EN", "output"), PowerRail("o_EN", "output")])
    assert not export(cfg, "c", str(tmp_path / "x.c")).ok
    assert not (tmp_path / "x.h").exists()
