"""一次性遷移：維度向量的元素引用（`VOUT[k]`）改為 base 名（`VOUT`）＋ Take（第 5 步）。

- 已有 Take：只把名稱改成 base，Take 原樣保留（Take 本來就決定引用哪個元素）。
- 沒有 Take：補上等價的固定索引 Take（1 維 ABS_ROW k；2 維 ABS_2D row=k//M、col=k%M）。
- 涵蓋 rail 的 Hi/Lo/Force、slice 分支的條件、input 波形（含 wave_slices）的 hi/lo 條件。
- 遇到沒有維度的舊向量直接拒絕（列出名稱）；重跑是冪等的（第二次回傳 0）。
"""
from __future__ import annotations

from dataclasses import dataclass

from core.cond_edit import CondEditModel
from core.config_models import PowerSeqConfig
from core.take_rules import ABS_2D, ABS_ROW, form_to_take
from core.vector_lower import unflatten

KINDS = ("hi", "lo", "force")
INPUT_WAVE_KINDS = ("hi", "lo")


class NoDimVectorError(ValueError):
    """專案含沒有維度的舊向量，無法決定 row/col 幾何，拒絕遷移。"""

    def __init__(self, names: list[str]):
        self.names = sorted(names)
        super().__init__("沒有維度的舊向量無法遷移：" + ", ".join(self.names))


@dataclass(frozen=True)
class _ElemRef:
    base: str
    row: int
    col: int | None  # 1 維為 None


def _element_refs(cfg: PowerSeqConfig) -> dict[str, _ElemRef]:
    """節點名 → (base, row, col)。只收有維度的向量元素。"""
    no_dim = sorted({r.group_base for r in cfg.rails
                     if r.group_base is not None and not r.dim_params})
    if no_dim:
        raise NoDimVectorError(no_dim)
    refs: dict[str, _ElemRef] = {}
    for rail in cfg.rails:
        if rail.group_base is None or not rail.dim_params:
            continue
        row, col = unflatten(rail.bit_index, list(rail.dim_params), cfg.parameters)
        refs[rail.name] = _ElemRef(rail.group_base, row, col)
    return refs


def _fixed_take(ref: _ElemRef) -> dict:
    """沒有 Take 的舊引用 → 等價的固定索引 Take（讀出的元素與遷移前相同）。"""
    if ref.col is None:
        return form_to_take(ABS_ROW, ref.row)
    return form_to_take(ABS_2D, ref.row, ref.col)


def _migrate_model(model: CondEditModel, refs: dict[str, _ElemRef]) -> int:
    """就地改寫一個條件模型的依賴名（與缺少的 Take）；回傳改動筆數。"""
    changed = 0
    for gi, group in enumerate(model.groups):
        for ii, dep in enumerate(group):
            ref = refs.get(dep)
            if ref is None:
                continue
            group[ii] = ref.base
            if model.take[gi][ii] is None:
                model.take[gi][ii] = _fixed_take(ref)
            changed += 1
    return changed


def _migrate_condition_owner(owner, refs: dict[str, _ElemRef]) -> int:
    """PowerRail 或 ConditionConfig（slice 分支）的 Hi/Lo/Force。"""
    total = 0
    for kind in KINDS:
        model = CondEditModel.from_rail(owner, kind)
        n = _migrate_model(model, refs)
        if n:
            model.apply_to_rail(owner, kind)
            total += n
    return total


def _migrate_input_wave(wave, refs: dict[str, _ElemRef]) -> int:
    """input 波形的 hi/lo（PowerRail 與 InputWaveSpec 欄位同名）。"""
    total = 0
    for kind in INPUT_WAVE_KINDS:
        model = CondEditModel.from_initial(
            groups=getattr(wave, f"{kind}_groups"),
            inv_groups=getattr(wave, f"{kind}_inv_groups"),
            use_groups=getattr(wave, f"{kind}_use_groups"),
            take_groups=getattr(wave, f"{kind}_take_groups"),
            group_inv=getattr(wave, f"{kind}_group_inv"),
            group_intra_op=getattr(wave, f"{kind}_intra_op"),
        )
        n = _migrate_model(model, refs)
        if n:
            setattr(wave, f"{kind}_groups", model.to_groups())
            setattr(wave, f"{kind}_inv_groups", model.to_inv_groups())
            setattr(wave, f"{kind}_use_groups", model.to_use_groups())
            setattr(wave, f"{kind}_take_groups", model.to_take_groups())
            setattr(wave, f"{kind}_group_inv", model.to_group_inv())
            setattr(wave, f"{kind}_intra_op", model.to_group_intra_op())
            total += n
    return total


def migrate_config(cfg: PowerSeqConfig) -> int:
    """就地遷移 cfg；回傳改動的引用筆數（0 表示已是新格式）。"""
    refs = _element_refs(cfg)
    if not refs:
        return 0
    total = 0
    for rail in cfg.rails:
        total += _migrate_condition_owner(rail, refs)
        for sg in getattr(rail, "slices", None) or []:
            total += _migrate_condition_owner(sg.cond, refs)
        if rail.seq_type == "input":
            total += _migrate_input_wave(rail, refs)
        for sg in getattr(rail, "wave_slices", None) or []:
            total += _migrate_input_wave(sg.wave, refs)
    return total
