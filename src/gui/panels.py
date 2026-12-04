import tkinter as tk
from tkinter import messagebox
from typing import Callable, Optional

import customtkinter as ctk

from core.config_edit import vector_shape_label
from core.config_models import (
    DEFAULT_PULSE,
    Parameter,
    PowerRail,
    normalize_pulse_name,
)
from gui.panels_preview import PreviewPanel
from gui.theme import *
from gui.widgets import *

# ============================================================
# NodeListPanel — 左側節點列表（A5 / B5）
# ============================================================

class NodeListPanel(ctk.CTkFrame):
    """左側節點列表：搜尋 + Scrollable + 拖拉重排 + 多選。

    多選：Ctrl+Click toggle。Shift+range 暫不支援。
    """

    def __init__(self, master,
                 on_select: Callable[[int], None],
                 on_reorder: Callable[[int, int], None],
                 on_multi_change: Callable[[set[int]], None],
                 on_add: Callable[[], None],
                 on_delete_btn: Callable[[], None],
                 on_delete: Callable[[], None],
                 on_activate: Callable[[], None],
                 on_disarm: Callable[[], None],
                 get_parameters: Optional[Callable[[], list]] = None,
                 **kwargs):
        super().__init__(master, **kwargs)
        self.on_select = on_select
        self.on_reorder = on_reorder
        self.on_multi_change = on_multi_change
        self.on_add = on_add
        self.on_delete_btn = on_delete_btn
        self.on_delete = on_delete
        self.on_activate = on_activate
        self.on_disarm = on_disarm
        self._get_parameters = get_parameters
        self._nodes: list[list[PowerRail]] = []  # 一個節點 = 一個或多個 bit rails（vector 不展開）
        self._selected: set[int] = set()
        self._primary_idx: Optional[int] = None
        self._row_widgets: dict[int, ctk.CTkFrame] = {}
        self._drag_from: Optional[int] = None  # data index of the dragged row
        self._drag_to: Optional[int] = None  # visual position (0..n-1)
        self._drag_to_di: Optional[int] = None  # data index of row under cursor (for border)
        self._drag_ghost: Optional[tk.Toplevel] = None  # 拖拉跟游標的半透明虛影
        self._build_ui()

    def _build_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)
        self.grid_rowconfigure(4, weight=0)

        ctk.CTkLabel(self, text="Sequence Node", font=FONT_TITLE).grid(
            row=0, column=0, sticky="ew", padx=S_SM, pady=(S_MD, S_SM))
        self.search_var = ctk.StringVar()
        self.search_entry = ctk.CTkEntry(self, placeholder_text="Search node (Ctrl+F)",
                                         textvariable=self.search_var)
        self.search_entry.grid(row=1, column=0, sticky="ew", padx=S_SM, pady=(0, S_SM))
        self.search_entry.bind("<FocusIn>", lambda _e: self.on_disarm(), add="+")
        self.search_var.trace_add("write", lambda *_: self._render())

        self.scroll = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.scroll.grid(row=2, column=0, sticky="nsew", padx=S_XS, pady=0)

        self.multi_status = ctk.CTkLabel(self, text="", font=FONT_HINT, text_color="gray")
        self.multi_status.grid(row=3, column=0, sticky="ew", padx=S_SM, pady=0)

        self._btn_row = ctk.CTkFrame(self, fg_color="transparent")
        self._btn_row.grid(row=4, column=0, sticky="ew", padx=S_SM, pady=(S_XS, S_SM))
        self._btn_row.columnconfigure(0, weight=1)
        self._btn_row.columnconfigure(1, weight=1)
        ctk.CTkButton(self._btn_row, text="+ Add", command=self.on_add).grid(
            row=0, column=0, sticky="ew", padx=(0, S_XS))
        ctk.CTkButton(self._btn_row, text="- Delete", command=self.on_delete_btn).grid(
            row=0, column=1, sticky="ew", padx=(S_XS, 0))

        self.bind("<Delete>", self._on_delete_key)
        self.scroll.bind("<Delete>", self._on_delete_key)
        self.bind("<Configure>", self._on_panel_configure, add="+")

    def _on_panel_configure(self, event=None):
        if event is not None and event.widget is not self:
            return
        self.after_idle(self._sync_scroll_height)

    def _sync_scroll_height(self):
        """CTkScrollableFrame 需手動對齊 grid 分配高度，才會貼近下方 Add/Delete。"""
        try:
            self.update_idletasks()
            bottom = self._btn_row.winfo_y()
            if self.multi_status.winfo_ismapped():
                bottom = min(bottom, self.multi_status.winfo_y())
            h = bottom - self.scroll.winfo_y() - 2
            if h < 40:
                return
            if int(self.scroll.cget("height")) != int(h):
                self.scroll.configure(height=int(h))
        except Exception:
            pass

    def _on_delete_key(self, _event):
        if not self._selected:
            return
        self.on_delete()
        return "break"

    @staticmethod
    def _node_base(node: list[PowerRail]) -> tuple[str, bool]:
        head = node[0]
        if head.group_base is not None:
            return head.group_base, True
        return head.name, False

    def _node_label(self, node: list[PowerRail]) -> str:
        base, is_vec = self._node_base(node)
        if not is_vec:
            return base
        params = self._get_parameters() if self._get_parameters else []
        return f"{base} [{vector_shape_label(node, params)}]"

    def node_labels(self) -> list[str]:
        """各節點的顯示字串（vector 以 `base [×N]` 或 2 維 `base [row×col]` 標記）。"""
        return [self._node_label(n) for n in self._nodes]

    def set_nodes(self, nodes: list[list[PowerRail]], primary_idx: Optional[int] = None):
        self._nodes = [list(n) for n in nodes]
        if primary_idx is not None and 0 <= primary_idx < len(self._nodes):
            self._primary_idx = primary_idx
        elif self._primary_idx is not None and self._primary_idx >= len(self._nodes):
            self._primary_idx = None
        self._selected = {i for i in self._selected if 0 <= i < len(self._nodes)}
        self._render()

    def focus_search(self):
        self.search_entry.focus_set()

    def get_selection(self) -> set[int]:
        return set(self._selected)

    def get_primary(self) -> Optional[int]:
        return self._primary_idx

    def clear_selection(self):
        self._selected.clear()
        self._apply_row_bgs()

    def _render(self):
        for w in self.scroll.winfo_children():
            w.destroy()
        self._row_widgets.clear()
        ft = self.search_var.get().strip().lower()
        for idx, node in enumerate(self._nodes):
            base, _ = self._node_base(node)
            if ft and ft not in base.lower():
                continue
            self._make_row(idx, node)
        self._update_multi_status()
        self.after_idle(self._sync_scroll_height)

    def _apply_row_bgs(self):
        """輕量更新：只改既有 row 的 fg_color，不 destroy/重建。
        用於 selection / primary 變化等不影響 row 集合的情境，避免按下時整列重繪卡頓。"""
        for i, row in self._row_widgets.items():
            try:
                row.configure(fg_color=self._row_bg(i))
            except Exception:
                pass
        self._update_multi_status()

    def _update_multi_status(self):
        n = len(self._selected)
        if n <= 1:
            self.multi_status.configure(text="")
            self.multi_status.grid_remove()
        else:
            self.multi_status.configure(text=f"{n} nodes selected")
            self.multi_status.grid(row=3, column=0, sticky="ew", padx=S_SM, pady=0)
        self.after_idle(self._sync_scroll_height)

    def _row_bg(self, idx: int) -> tuple[str, str]:
        if idx == self._primary_idx and idx in self._selected:
            return ("#9ec5ff", "#1f6feb")
        if idx == self._primary_idx:
            return ("#cfe0ff", "#264c80")
        if idx in self._selected:
            return ("#dde6f1", "#2a3a52")
        return ("gray86", "gray22")

    def _make_row(self, idx: int, node: list[PowerRail]):
        bg = self._row_bg(idx)
        row = ctk.CTkFrame(self.scroll, fg_color=bg, corner_radius=4, height=28)
        row.pack(fill="x", pady=1, padx=S_XS)
        self._row_widgets[idx] = row

        head = node[0]
        type_label = SEQ_TYPE_LABELS.get(head.seq_type, head.seq_type)[:6]
        pill = make_pill(row, type_label, head.seq_type)
        pill.pack(side="left", padx=(S_SM, S_XS), pady=2)

        name = ctk.CTkLabel(row, text=self._node_label(node), font=FONT_BODY, anchor="w")
        name.pack(side="left", fill="x", expand=True, padx=(S_XS, S_SM), pady=2)

        for w in (row, pill, name):
            w.bind("<ButtonPress-1>", lambda e, i=idx: self._on_press(i, e))
            w.bind("<B1-Motion>", lambda e, i=idx: self._on_motion(i, e))
            w.bind("<ButtonRelease-1>", lambda e, i=idx: self._on_release(i, e))

    def _on_press(self, idx: int, event):
        self.on_activate()
        ctrl = (event.state & 0x0004) != 0
        if ctrl:
            if idx in self._selected:
                self._selected.discard(idx)
                if self._primary_idx == idx:
                    self._primary_idx = next(iter(self._selected), None)
            else:
                self._selected.add(idx)
                self._primary_idx = idx
            # 只變顏色不重建 row（row 集合不變）
            self._apply_row_bgs()
            self.on_multi_change(set(self._selected))
            self.focus_set()
            return
        # 普通 click：單選 + 開始拖拉（拖拉提交延後到 release）
        self._selected = {idx}
        self._primary_idx = idx
        self._drag_from = idx
        self._drag_to = idx  # 初始 visual position = data index（_render 後一致）
        self._drag_to_di = idx
        self._apply_row_bgs()
        self.on_multi_change(set(self._selected))
        self.on_select(idx)
        self.focus_set()
        # 預備虛影（lazy：第一次 motion 才真正顯示，避免按下沒拖也建 Toplevel）
        self._ghost_pending_node = self._nodes[idx] if 0 <= idx < len(self._nodes) else None

    def _on_motion(self, _idx: int, event):
        if self._drag_from is None:
            return
        # 虛影：第一次 motion 才真正建立 Toplevel
        if self._drag_ghost is None and getattr(self, "_ghost_pending_node", None) is not None:
            node = self._ghost_pending_node
            type_short = SEQ_TYPE_LABELS.get(node[0].seq_type, node[0].seq_type)[:6]
            self._drag_ghost = DragGhost.create(self, f"[{type_short}] {self._node_label(node)}")
            self._ghost_pending_node = None
        DragGhost.move(self._drag_ghost, event.x_root, event.y_root)
        result = self._find_row_target_idx(event.y_root)
        if result is None:
            return
        target_vp, target_di = result
        if target_vp == self._drag_to:
            return
        # 即時換位視覺效果（不動 data；release 才寫入）
        self._move_row_visually(self._drag_from, target_vp)
        # 還原前一個 target 的邊框；新增當前 target 邊框（用 data index 查 widget）
        prev_di = self._drag_to_di
        if prev_di is not None and prev_di != self._drag_from and prev_di in self._row_widgets:
            try:
                self._row_widgets[prev_di].configure(border_width=0)
            except Exception:
                pass
        if target_di != self._drag_from and target_di in self._row_widgets:
            try:
                self._row_widgets[target_di].configure(
                    border_width=2, border_color=("#1f6feb", "#58a6ff"))
            except Exception:
                pass
        self._drag_to = target_vp
        self._drag_to_di = target_di

    def _move_row_visually(self, from_di: int, target_vp: int):
        """重排 scroll 內 row 的 pack 順序，使 from_di 視覺上位於 target_vp。

        不動 self._rails（data）；release 才呼叫 on_reorder 寫入。
        """
        if not self._row_widgets:
            return
        # 取當前可見 row 的 data index list，按 winfo_y 排序
        pairs = []
        for di, row in self._row_widgets.items():
            try:
                pairs.append((di, row.winfo_rooty()))
            except Exception:
                continue
        if not pairs:
            return
        pairs.sort(key=lambda x: x[1])
        order = [di for di, _y in pairs]
        if from_di not in order:
            return
        from_vp = order.index(from_di)
        if not (0 <= target_vp < len(order)):
            return
        if from_vp == target_vp:
            return
        moved = order.pop(from_vp)
        order.insert(target_vp, moved)
        for di in order:
            row = self._row_widgets.get(di)
            if row is None:
                continue
            try:
                row.pack_forget()
                row.pack(fill="x", pady=1, padx=S_XS)
            except Exception:
                pass

    def _destroy_drag_ghost(self):
        DragGhost.destroy(self._drag_ghost)
        self._drag_ghost = None
        self._ghost_pending_node = None

    def _on_release(self, _idx: int, _event):
        f, t_vp = self._drag_from, self._drag_to
        self._drag_from = None
        self._drag_to = None
        self._drag_to_di = None
        self._destroy_drag_ghost()
        if f is None or t_vp is None or f == t_vp:
            # 還原邊框（即便沒移動，可能因 motion 加過邊框）
            for row in self._row_widgets.values():
                try:
                    row.configure(border_width=0)
                except Exception:
                    pass
            return
        # 還原所有 row 邊框
        for row in self._row_widgets.values():
            try:
                row.configure(border_width=0)
            except Exception:
                pass
        # t_vp 是 visual position（_rails.pop(f) 後 insert(t_vp, …) 的位置），
        # 與 _move_row_visually 解讀及 _on_node_reordered 內 pop+insert 一致。
        self.on_reorder(f, t_vp)

    def _find_row_target_idx(self, py: int) -> Optional[tuple[int, int]]:
        """回傳 (visual_position, data_index)。

        visual_position：游標所在 row 在 y 排序後的 index (0..n-1)。
        以 visual_position 比較 prev/target 可避免「換位 → row 物理位置變 → 同 y 命中
        不同 data index」造成的震盪。
        """
        cands = []
        for i, row in self._row_widgets.items():
            try:
                top = row.winfo_rooty()
                h = row.winfo_height()
            except Exception:
                continue
            if h <= 0:
                continue
            cands.append((i, top, top + h))
        if not cands:
            return None
        cands.sort(key=lambda x: x[1])
        for vp, (di, _t, b) in enumerate(cands):
            if py < b:
                return (vp, di)
        return (len(cands) - 1, cands[-1][0])


# ============================================================
# PulsePanel — Pulse 訊號區
# ============================================================

class PulsePanel(ctk.CTkFrame):
    """左側 Pulse 訊號管理區（列式 UI，風格對齊 NodeListPanel）。"""

    _ROW_H = 30
    _MAX_SCROLL_H = 150  # 約 5 列；超出可捲動

    def __init__(self, master, on_change: Callable[[list[str]], None], **kwargs):
        super().__init__(master, **kwargs)
        self.on_change = on_change
        self._pulses: list[str] = [DEFAULT_PULSE]
        self._selected_idx: Optional[int] = None
        self._row_widgets: dict[int, ctk.CTkFrame] = {}
        self._build_ui()
        self._render()

    def _build_ui(self):
        ctk.CTkLabel(self, text="Timing Signals", font=FONT_TITLE).pack(pady=(S_XS, S_SM))
        self.entry = ctk.CTkEntry(self, placeholder_text="New signal (Enter to add)")
        self.entry.pack(fill="x", padx=S_SM, pady=(0, S_SM))
        self.entry.bind("<Return>", lambda _e: self._on_add())
        self.entry.bind("<KP_Enter>", lambda _e: self._on_add())

        self.scroll = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.scroll.pack(fill="x", padx=S_XS, pady=(0, S_SM))

        btn_row = ctk.CTkFrame(self, fg_color="transparent")
        btn_row.pack(fill="x", padx=S_SM, pady=(0, S_SM))
        btn_row.columnconfigure(0, weight=1)
        btn_row.columnconfigure(1, weight=1)
        ctk.CTkButton(btn_row, text="+ Add", command=self._on_add).grid(
            row=0, column=0, sticky="ew", padx=(0, S_XS))
        ctk.CTkButton(btn_row, text="- Delete", command=self._on_del).grid(
            row=0, column=1, sticky="ew", padx=(S_XS, 0))

    def _row_bg(self, idx: int) -> tuple[str, str]:
        if idx == self._selected_idx:
            return ("#cfe0ff", "#264c80")
        return ("gray86", "gray22")

    def _update_scroll_height(self):
        n = max(1, len(self._pulses))
        h = min(max(self._ROW_H + 6, n * self._ROW_H + 6), self._MAX_SCROLL_H)
        try:
            self.scroll.configure(height=h)
        except Exception:
            pass

    def _render(self):
        for w in self.scroll.winfo_children():
            w.destroy()
        self._row_widgets.clear()
        for idx, name in enumerate(self._pulses):
            bg = self._row_bg(idx)
            row = ctk.CTkFrame(self.scroll, fg_color=bg, corner_radius=4, height=28)
            row.pack(fill="x", pady=1, padx=S_XS)
            self._row_widgets[idx] = row
            lbl = ctk.CTkLabel(row, text=name, font=FONT_MONO, anchor="w")
            lbl.pack(side="left", fill="x", expand=True, padx=(S_SM, S_SM), pady=2)
            for w in (row, lbl):
                w.bind("<ButtonPress-1>", lambda _e, i=idx: self._on_row_press(i))
        self._update_scroll_height()

    def _on_row_press(self, idx: int):
        self._selected_idx = idx
        for i, row in self._row_widgets.items():
            try:
                row.configure(fg_color=self._row_bg(i))
            except Exception:
                pass

    def set_pulses(self, pulses: list[str]):
        self._pulses = list(pulses) if pulses else [DEFAULT_PULSE]
        if self._selected_idx is not None and self._selected_idx >= len(self._pulses):
            self._selected_idx = None
        self._render()

    def _on_add(self):
        name = normalize_pulse_name(self.entry.get().strip())
        if not name or name == "High":
            messagebox.showwarning("Notice", "Enter pulse name")
            return
        if name in self._pulses:
            messagebox.showwarning("Notice", f"Pulse '{name}' already exists")
            return
        new_list = self._pulses + [name]
        self.on_change(new_list)
        self.entry.delete(0, tk.END)

    def _on_del(self):
        if self._selected_idx is None:
            messagebox.showinfo("Notice", "Select a pulse to delete")
            return
        idx = self._selected_idx
        if len(self._pulses) <= 1:
            messagebox.showwarning("Notice", "At least one pulse required")
            return
        new_list = [p for i, p in enumerate(self._pulses) if i != idx]
        self._selected_idx = None
        self.on_change(new_list)


# ============================================================
# ParameterPanel — 左側 parameter 清單（C11，name=value）
# ============================================================

class ParameterPanel(ctk.CTkFrame):
    """左側全域維度設定區（對齊 PseqGeneratorNewFunction.txt §1）。

    維度即 parameter：選「維度個數 N(0~2)」後直接長出 N 列「名稱＋最大值」欄位，填了就同時
    建立該 parameter 並標記為維度1(row)/維度2(col)——不需先去別處新增 parameter。本應用的
    parameter 就是維度本身（dims-only）。on_change 回傳 (parameters, dimensions)，兩者同序。
    """

    _DIM_AXES = ("row", "col")
    _DEFAULT_MAX = 2  # 新維度預設最大值（≥1；使用者再改）

    def __init__(
        self,
        master,
        on_change: Callable[[list, list], None],
        **kwargs,
    ):
        super().__init__(master, **kwargs)
        self.on_change = on_change
        self._params: list[Parameter] = []  # 維度 parameter（同時即 dimensions，依序 row、col）
        self._name_entries: list[ctk.CTkEntry] = []
        self._val_entries: list[ctk.CTkEntry] = []
        self._build_ui()
        self._render_rows()

    def _build_ui(self):
        dim_row = ctk.CTkFrame(self, fg_color="transparent")
        dim_row.pack(fill="x", padx=S_SM, pady=(0, S_SM))
        ctk.CTkLabel(dim_row, text="維度個數").pack(side="left")
        self.opt_dim_count = ctk.CTkOptionMenu(
            dim_row, values=["0", "1", "2"], width=56, command=self._on_dim_count)
        self.opt_dim_count.set("0")
        self.opt_dim_count.pack(side="left", padx=(S_XS, 0))
        self.dim_hint = ctk.CTkLabel(dim_row, text="", font=FONT_HINT, text_color="gray")
        self.dim_hint.pack(side="left", padx=(S_SM, 0))

        self.rows_host = ctk.CTkFrame(self, fg_color="transparent")
        self.rows_host.pack(fill="x", padx=S_SM, pady=(0, S_SM))

    # ---- helpers ----
    def _default_name(self, taken: set[str]) -> str:
        i = 1
        while f"P{i}" in taken:
            i += 1
        return f"P{i}"

    def _dimensions(self) -> list[str]:
        return [p.name for p in self._params]

    def _emit(self):
        self.on_change(list(self._params), self._dimensions())

    def _render_rows(self):
        for w in self.rows_host.winfo_children():
            w.destroy()
        self._name_entries = []
        self._val_entries = []
        for idx, p in enumerate(self._params):
            row = ctk.CTkFrame(self.rows_host, fg_color="transparent")
            row.pack(fill="x", pady=2)
            axis = self._DIM_AXES[idx] if idx < len(self._DIM_AXES) else ""
            ctk.CTkLabel(row, text=f"維度{idx + 1}（{axis}）", font=FONT_BODY,
                         width=92, anchor="w").pack(side="left")
            name_e = ctk.CTkEntry(row, placeholder_text="名稱")
            name_e.insert(0, p.name)
            name_e.pack(side="left", fill="x", expand=True, padx=(0, S_XS))
            ctk.CTkLabel(row, text="最大", font=FONT_HINT).pack(side="left", padx=(0, S_XS))
            val_e = ctk.CTkEntry(row, width=56)
            val_e.insert(0, str(p.value))
            val_e.pack(side="left")
            for e in (name_e, val_e):
                e.bind("<Return>", lambda _ev: self._commit_rows())
                e.bind("<KP_Enter>", lambda _ev: self._commit_rows())
                e.bind("<FocusOut>", lambda _ev: self._commit_rows())
            self._name_entries.append(name_e)
            self._val_entries.append(val_e)
        self._update_dim_hint()

    def _update_dim_hint(self):
        self.dim_hint.configure(
            text="選維度個數即新增維度（row／col）" if not self._params else "")

    def _commit_rows(self):
        """把各列的名稱／最大值讀回 self._params（名稱空白沿用舊值、最大值非正整數沿用舊值），再 emit。"""
        changed = False
        taken: set[str] = set()
        for idx, p in enumerate(self._params):
            if idx >= len(self._name_entries):
                break
            name = self._name_entries[idx].get().strip() or p.name
            if name in taken:  # 名稱重複：暫沿用舊值，交由 validator 提示
                name = p.name
            taken.add(name)
            raw = self._val_entries[idx].get().strip()
            try:
                value = int(raw)
                if value < 1:
                    value = p.value
            except ValueError:
                value = p.value
            if name != p.name or value != p.value:
                changed = True
            self._params[idx] = Parameter(name=name, value=value)
        if changed:
            self._emit()

    def _on_dim_count(self, value: str):
        count = int(value)
        self._commit_rows()  # 先把目前欄位值收回，避免切換時丟失
        params = self._params[:count]
        taken = {p.name for p in params}
        while len(params) < count:
            name = self._default_name(taken)
            taken.add(name)
            params.append(Parameter(name=name, value=self._DEFAULT_MAX))
        self._params = params
        self._render_rows()
        self._emit()

    def set_from_config(self, params: list, dims: list):
        """由 config 載入（開檔／undo／新建）：依 dims 順序取維度 parameter，同步個數下拉與欄位。"""
        lookup = {p.name: p.value for p in (params or [])}
        names = [d for d in (dims or []) if isinstance(d, str) and d][:2]
        self._params = [Parameter(name=n, value=int(lookup.get(n, self._DEFAULT_MAX))) for n in names]
        self.opt_dim_count.set(str(len(self._params)))
        self._render_rows()


# ============================================================
# ValidationPanel — 驗證結果（A4，可點擊跳轉）
# ============================================================

class ValidationPanel(ctk.CTkFrame):
    """底部驗證面板：✓ OK / ✕ N errors，錯誤可點擊跳到對應節點。"""

    def __init__(self, master, on_jump: Callable[[str], None], **kwargs):
        super().__init__(master, **kwargs)
        self.on_jump = on_jump
        self._collapsed = False
        self._build_ui()

    def _build_ui(self):
        self._header = ctk.CTkFrame(self, fg_color="transparent")
        self._header.pack(fill="x", padx=S_SM, pady=(S_SM, 0))
        self._toggle_btn = ctk.CTkLabel(self._header, text="\u25BC", width=20,
                                         cursor="hand2", font=FONT_BODY)
        self._toggle_btn.pack(side="left")
        self._toggle_btn.bind("<Button-1>", lambda _: self._toggle())
        self._status = ctk.CTkLabel(self._header, text="", font=FONT_SECTION, anchor="w")
        self._status.pack(side="left", padx=(S_SM, 0))
        self._body = ctk.CTkScrollableFrame(self, fg_color="transparent", height=80)
        self._body.pack(fill="x", padx=S_SM, pady=(0, S_SM))

    def _toggle(self):
        self._collapsed = not self._collapsed
        self._toggle_btn.configure(text="\u25B6" if self._collapsed else "\u25BC")
        if self._collapsed:
            self._body.pack_forget()
        else:
            self._body.pack(fill="x", padx=S_SM, pady=(0, S_SM))

    def set_result(self, ok: bool, errors: list[str]):
        for w in self._body.winfo_children():
            w.destroy()
        if ok:
            self._status.configure(text="\u2713 OK", text_color=("#1a7f37", "#3fb950"))
            return
        self._status.configure(
            text=f"\u2717 {len(errors)} error{'s' if len(errors) != 1 else ''}",
            text_color=("#cf222e", "#ff7b72"),
        )
        for err in errors:
            target = self._extract_rail_name(err)
            row = ctk.CTkFrame(self._body, fg_color="transparent")
            row.pack(fill="x", pady=1)
            if target:
                lbl = ctk.CTkLabel(row, text=f"\u2022 {err}", font=FONT_HINT,
                                   anchor="w", cursor="hand2",
                                   text_color=("#1f6feb", "#58a6ff"))
                lbl.pack(side="left", fill="x", expand=True)
                lbl.bind("<Button-1>", lambda _e, n=target: self.on_jump(n))
            else:
                ctk.CTkLabel(row, text=f"\u2022 {err}", font=FONT_HINT,
                             anchor="w").pack(side="left", fill="x", expand=True)

    @staticmethod
    def _extract_rail_name(err: str) -> Optional[str]:
        # 抓字串中第一個 'XXX' 作為 rail 名（名字不一定在開頭，例如循環訊息有前綴）。
        start = err.find("'")
        if start == -1:
            return None
        end = err.find("'", start + 1)
        if end > start + 1:
            return err[start + 1:end]
        return None




# ============================================================
# BatchPanel — 多選批次操作（B5）
# ============================================================

class BatchPanel(ctk.CTkFrame):
    """多選時顯示的批次操作工具列。"""

    def __init__(self, master,
                 on_delete: Callable[[], None],
                 on_set_type: Callable[[str], None],
                 **kwargs):
        super().__init__(master, fg_color=("gray90", "gray19"), corner_radius=6, **kwargs)
        self.on_delete = on_delete
        self.on_set_type = on_set_type
        self._build_ui()

    def _build_ui(self):
        self._label = ctk.CTkLabel(self, text="", font=FONT_SECTION)
        self._label.pack(side="left", padx=S_MD, pady=S_SM)
        ctk.CTkButton(self, text="Set Type \u2192 Output", width=140,
                      command=lambda: self.on_set_type("output")).pack(side="left", padx=S_XS)
        ctk.CTkButton(self, text="Set Type \u2192 Input", width=140,
                      command=lambda: self.on_set_type("input")).pack(side="left", padx=S_XS)
        ctk.CTkButton(self, text="Delete Selected", width=120,
                      fg_color=("#cf222e", "#a40e26"), hover_color=("#a40e26", "#7d0a1c"),
                      command=self.on_delete).pack(side="right", padx=S_MD)

    def set_count(self, n: int):
        self._label.configure(text=f"{n} nodes selected")


__all__ = [
    "NodeListPanel", "PulsePanel", "ParameterPanel", "ValidationPanel",
    "PreviewPanel", "BatchPanel",
]


