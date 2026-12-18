"""slice 群組的「索引 → 群組」指派（純模型邏輯，供 output／input 的 Properties 面板共用）。

output 的群組是 `SliceGroup`（payload＝cond）、input 的是 `InputWaveSlice`（payload＝wave），
兩者都有 `rows`／`axis`；本模組只動 rows／axis，不碰 payload，所以兩種共用。

群組以它在 slices 清單中的順序編號（1 起算）；0 代表 else（扁平條件，不在清單裡）。
群組標籤依順序 A、B、…（見 slice_group_label）；沒有任何索引的群組會被移除。
"""
from collections.abc import Sequence

ELSE_GROUP = 0
ADD_GROUP = -1


def slice_group_label(index: int) -> str:
    """第 index 個（0 起算）群組的標籤：A…Z，超過 26 個用 G<序號>。"""
    return chr(ord("A") + index) if index < 26 else f"G{index + 1}"


def format_index_ranges(indices: Sequence[int]) -> str:
    """索引清單壓成區間字串：[0, 1, 2, 5] → "0-2,5"（無索引回空字串）。"""
    runs: list[list[int]] = []
    for value in sorted(set(indices)):
        if runs and value == runs[-1][1] + 1:
            runs[-1][1] = value
        else:
            runs.append([value, value])
    return ",".join(str(lo) if lo == hi else f"{lo}-{hi}" for lo, hi in runs)


def slice_axis_size(dim_params: Sequence[str] | None, axis: str, parameters: Sequence) -> int:
    """切片軸（row＝第一維、col＝第二維）的長度；維度或參數不存在時為 1。"""
    dims = list(dim_params or [])
    axis_index = 1 if axis == "col" else 0
    if axis_index >= len(dims):
        return 1
    parameter = next((item for item in parameters if item.name == dims[axis_index]), None)
    return max(1, int(parameter.value)) if parameter is not None else 1


def slice_group_title(label: str, axis: str, indices: Sequence[int]) -> str:
    """Conditions 外層分頁標題：`A (row 0-2,5)`；沒有索引時只顯示標籤。"""
    ranges = format_index_ranges(indices)
    return f"{label} ({axis} {ranges})" if ranges else label


def slice_group_of(slices: Sequence, gv_row: int, gv_col: int | None) -> int:
    """元素 (gv_row, gv_col) 所屬的群組編號（1 起算）；未被任何群組涵蓋者為 ELSE_GROUP。

    axis 為 col 時看 gv_col，其餘看 gv_row（與 branch_source 的命中規則相同）。
    """
    for group_number, group in enumerate(slices, start=1):
        index = gv_col if getattr(group, "axis", "row") == "col" else gv_row
        if index in group.rows:
            return group_number
    return ELSE_GROUP


def slice_row_groups(slices: Sequence, size: int) -> list[int]:
    """每個索引（0..size-1）所屬的群組編號；未被任何群組涵蓋的索引為 0（else）。"""
    assigned = [ELSE_GROUP] * size
    for group_number, group in enumerate(slices, start=1):
        for row in group.rows:
            if 0 <= row < size:
                assigned[row] = group_number
    return assigned


def reassign_slice_row(slices: Sequence, axis: str, size: int, row: int, target: int, new_group) -> list:
    """把索引 row 改指到 target，回傳新的群組清單（既有群組物件沿用，只更新 rows／axis）。

    target：0＝else、1…n＝既有群組、ADD_GROUP＝新增群組（new_group 為呼叫端建好的空群組，接在最後）。
    不再有任何索引的群組會被移除（連同它的 payload）。
    """
    groups = list(slices)
    assigned = slice_row_groups(groups, size)
    if target == ADD_GROUP:
        groups.append(new_group)
        target = len(groups)
    assigned[row] = target
    result = []
    for group_number, group in enumerate(groups, start=1):
        rows = [index for index, owner in enumerate(assigned) if owner == group_number]
        if rows:
            group.rows = rows
            group.axis = axis
            result.append(group)
    return result
