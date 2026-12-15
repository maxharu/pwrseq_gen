"""測試用的維度向量夾具。

沒有維度的向量已不再支援（第 6、7 步），所以測試一律用有維度的向量：
`dim_group` 依 dim_params（0～2 個維度名）與各維大小展開元素 base[i]，寬度公式與 GUI 相同
（1 維 "N"、2 維 "ROWS*COLS"）；`dim_vector` 是 1 維的簡寫；`dim_config` 把對應的
parameter 與全域維度宣告進 config。

維度向量的條件只由 head（bit 0）決定，其餘元素由 head 加上 slice／Take 材質化；
因此 `cond` 只給 head，非 head 元素一律是空條件。
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence

from core.config_edit import width_expr_from_dims
from core.config_models import ConditionConfig, Parameter, PowerRail, PowerSeqConfig


def dim_group(
    base: str,
    seq_type: str,
    dim_params: Sequence[str],
    sizes: Mapping[str, int],
    cond: ConditionConfig | None = None,
) -> list[PowerRail]:
    """依 dim_params 展開 base[0..N-1]（N＝各維大小乘積）；條件只放在 head（bit 0）。"""
    dims = list(dim_params)
    count = 1
    for name in dims:
        count *= sizes[name]
    width_expr = width_expr_from_dims(dims)
    rails: list[PowerRail] = []
    for i in range(count):
        rail = PowerRail(
            name=f"{base}[{i}]",
            seq_type=seq_type,
            group_base=base,
            bit_index=i,
            width_expr=width_expr,
            dim_params=list(dims),
        )
        rail.cond = cond if (i == 0 and cond is not None) else ConditionConfig()
        rails.append(rail)
    return rails


def dim_vector(
    base: str,
    seq_type: str = "output",
    n: int = 2,
    cond: ConditionConfig | None = None,
    dim: str = "N",
) -> list[PowerRail]:
    """1 維向量 base[0..n-1]，維度名為 dim。"""
    return dim_group(base, seq_type, [dim], {dim: n}, cond)


def dim_config(rails: Sequence[PowerRail], sizes: dict[str, int] | None = None,
               **kwargs) -> PowerSeqConfig:
    """宣告 sizes（維度名→大小）為 parameter 與全域維度；預設 {"N": 2}。"""
    sizes = sizes if sizes is not None else {"N": 2}
    return PowerSeqConfig(
        rails=list(rails),
        parameters=[Parameter(name, value) for name, value in sizes.items()],
        dimensions=list(sizes),
        **kwargs,
    )
