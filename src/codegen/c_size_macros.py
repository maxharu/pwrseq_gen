"""C 匯出中依維度參數展開的巨集：初始化與 GPIO 表引用參數名，改小 `#define` 即可重新編譯。

前置處理器不能做算術，所以每個大小各有一個巨集，只產生到匯出時的大小；超出範圍會留下未定義的名稱
而編譯失敗。每個進入點分兩層轉呼叫，讓參數名先展開成數字，第二層才能用 `##` 串接。
"""
from __future__ import annotations


def _dispatch(name: str, size: str, params: str, forward: str) -> list[str]:
    head = f"{size}, {params}"
    return [f"#define {name}({head}) {name}_I({size}, {forward})",
            f"#define {name}_I({head}) {name}_##{size}({forward})"]


def _align_bodies(lines: list[str]) -> list[str]:
    """展開內容對齊同一欄。名稱與 `(` 之間不能插空白（會變成物件巨集），所以只在參數列之後補。"""
    parts = [line.split(") ", 1) for line in lines]
    width = max((len(head) + 1 for head, _ in parts), default=0)
    return [f"{head + ')':<{width}} {body}" for head, body in parts]


def _series(name: str, params: str, previous: str, first: str, step, count: int) -> list[str]:
    """name_1..name_count：name_k＝name_(k-1) 接上 step(k)。"""
    lines = [f"#define {name}_1({params}) {first}"]
    for k in range(2, count + 1):
        lines.append(f"#define {name}_{k}({params}) {name}_{k - 1}({previous}), {step(k)}")
    return lines


def size_macro_lines(*, cells: int, repeat: int, pins: int, grid_rows: int, grid_cols: int) -> list[str]:
    """各家族需要的最大個數（0＝用不到，不輸出）。

    cells／repeat：pwrcell 初始值重複次數與 2 維的列數；pins：1 維腳位個數（含 2 維的 col）；
    grid_rows／grid_cols：2 維 GPIO 表，腳位依目前的 col 大小重新編號（row*col_size + col）。
    """
    lines: list[str] = []
    if cells:
        lines.append("#define PWRSEQ_CELL(h_, l_, p_) "
                     "{ .hi = {.cycle = h_}, .lo = {.cycle = l_}, .force = {.polar = p_} }")
        args = "h_, l_, p_"
        lines += _dispatch("PWRSEQ_CELLS", "n_", args, args)
        cell = f"PWRSEQ_CELL({args})"
        lines += _series("PWRSEQ_CELLS", args, args, cell, lambda k: cell, cells)
    if repeat:
        lines += _dispatch("PWRSEQ_REPEAT", "n_", "...", "__VA_ARGS__")
        row = "{ __VA_ARGS__ }"
        lines += _series("PWRSEQ_REPEAT", "...", "__VA_ARGS__", row, lambda k: row, repeat)
    if pins:
        lines.append("#define PWRSEQ_PIN(b_, i_) { b_##_##i_##_PORT, b_##_##i_##_BIT }")
        lines += _dispatch("PWRSEQ_PINS", "n_", "b_", "b_")
        lines += _series("PWRSEQ_PINS", "b_", "b_", "PWRSEQ_PIN(b_, 0)",
                         lambda k: f"PWRSEQ_PIN(b_, {k - 1})", pins)
    if grid_rows:
        args = "nc_, b_"
        lines += _dispatch("PWRSEQ_GRID", "nr_", args, args)
        lines += _series("PWRSEQ_GRID", args, args, "{ PWRSEQ_PINS(nc_, b_) }",
                         lambda k: f"{{ PWRSEQ_ROW{k - 1}(nc_, b_) }}", grid_rows)
        for r in range(1, grid_rows):
            lines += _dispatch(f"PWRSEQ_ROW{r}", "nc_", "b_", "b_")
            for nc in range(1, grid_cols + 1):
                pins_in_row = ", ".join(f"PWRSEQ_PIN(b_, {r * nc + c})" for c in range(nc))
                lines.append(f"#define PWRSEQ_ROW{r}_{nc}(b_) {pins_in_row}")
    return _align_bodies(lines)
