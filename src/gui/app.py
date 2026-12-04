import tkinter as tk
from tkinter import messagebox
from typing import Optional

import customtkinter as ctk

from core.app_expiry import ensure_not_expired
from core.applog import get_logger
from core.config_edit import (
    delete_nodes,
    flatten_node_rails,
    group_rails_into_nodes,
    move_node,
    next_rail_name,
    node_index_to_rail_span,
    node_spans,
    remap_index_after_move,
)
from core.config_models import (
    DEFAULT_PULSE,
    PowerRail,
    PowerSeqConfig,
    build_timing_scenario,
)
from core.project_session import ProjectSession
from core.timing_models import TimingScenario
from gui.app_preview import PreviewMixin
from gui.app_project import ProjectMixin
from gui.app_project_io import _write_config_file as _write_config_file
from gui.dialogs import *
from gui.panels import *
from gui.settings import GuiSettings, RecentFiles
from gui.theme import *
from gui.widgets import *
from timing import (
    TimingExportOptions,
)

logger = get_logger(__name__)




class PowerSeqGUI(PreviewMixin, ProjectMixin, ctk.CTk):
    def __init__(self):
        super().__init__()
        # 文件狀態（內容、路徑、dirty、undo/redo、存檔點、存檔中旗標）全歸 session；
        # 其餘 self.* 是貨真價實的 UI（widget、算繪世代、拖曳狀態）。
        self._session = ProjectSession(
            base_title=f"{APP_NAME} {APP_VERSION}",
            undo_limit=UNDO_LIMIT,
            recent=RecentFiles(),
        )
        self.title(self._session.title())
        self.geometry("1400x850")
        self.minsize(1000, 650)

        self._topmost = False
        self._inspect_mode = True
        self._show_preview = True
        self._preview_pane_in_paned = False
        self._paned_sash_drag = False
        self._preview_after_id: Optional[str] = None
        self._preview_render_gen = 0
        self._schemdraw_preview_after_id: Optional[str] = None
        self._schemdraw_render_gen = 0
        self._schemdraw_preview_opts: TimingExportOptions | None = None
        self._gui_settings = GuiSettings()
        self._tooltips: list[Tooltip] = []  # 強引用，避免 GC
        self._node_list_delete_armed = False

        self._build_ui()
        self._bind_shortcuts()
        self._refresh_all()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after_idle(self._apply_paned_layout)
        self.after_idle(self.node_list._sync_scroll_height)

    # config_obj 的實體狀態歸 session；保留這個名稱當 alias，讓既有的 node 編輯 handler
    # 不必全部改寫（它們讀寫的是文件內容，概念上就是 session.config）。
    @property
    def config_obj(self) -> PowerSeqConfig:
        return self._session.config

    @config_obj.setter
    def config_obj(self, value: PowerSeqConfig) -> None:
        self._session.config = value

    def _on_close(self) -> None:
        # 存檔中關閉會硬砍 daemon thread → 檔案可能寫一半損毀，先擋下。
        if self._session.saving:
            self._status_msg("Saving… please wait before closing", level="warn")
            return
        self.destroy()

    # ---- UI ----
    def _tt(self, widget, text: str):
        """Attach tooltip; keep reference to avoid GC."""
        self._tooltips.append(Tooltip(widget, text))

    def _make_collapsible_header(self, parent, title: str, body_getter):
        """左欄區塊的可收合標題：點擊切換下方 body 的 grid 顯示（預設展開）。"""
        hdr = ctk.CTkFrame(parent, fg_color="transparent")
        state = {"open": True}
        arrow = ctk.CTkLabel(hdr, text="\u25BC", width=18, cursor="hand2", font=FONT_BODY)
        arrow.pack(side="left", padx=(S_XS, S_XS))
        lbl = ctk.CTkLabel(hdr, text=title, font=FONT_SECTION, cursor="hand2", anchor="w")
        lbl.pack(side="left")

        def _toggle(_e=None):
            state["open"] = not state["open"]
            arrow.configure(text="\u25BC" if state["open"] else "\u25B6")
            body = body_getter()
            if state["open"]:
                body.grid()
            else:
                body.grid_remove()

        for w in (hdr, arrow, lbl):
            w.bind("<Button-1>", _toggle)
        return hdr

    def _sep(self, parent):
        """Toolbar 視覺分隔線。

        注意：CTkFrame 預設 height=200，若不顯式指定且 fill='y'，會把整個
        toolbar 撐高到 200+，按鈕變成中段一條、上下大片空白。固定 height=22
        與按鈕視覺對齊。
        """
        s = ctk.CTkFrame(parent, width=1, height=22, fg_color=("gray70", "gray30"))
        s.pack(side="left", fill="y", padx=S_SM, pady=S_XS)
        return s

    # 主動作（產出）著色
    ACCENT_FG = ("#2563eb", "#1d4ed8")
    ACCENT_HOVER = ("#1d4ed8", "#1e40af")
    _GEN_MENU_LABEL = "Generate"
    _GEN_MENU_ITEMS = ("Verilog", "C")
    _EXPORT_MENU_LABEL = "Export"
    _EXPORT_MENU_ITEMS = ("Draw.io", "Schemdraw")
    _REF_PANED_WIDTH = 1400 - 2 * S_MD
    _DEFAULT_LEFT_WIDTH = 260
    _DEFAULT_MID_WIDTH = 800
    _DEFAULT_PREVIEW_WIDTH = 320
    _PANED_SASH_WIDTH = 8
    _PANED_SASH_HANDLE_SIZE = 12
    _PANED_SASH_HIT_PAD = 4
    _PANED_SASH_CURSOR = "sb_h_double_arrow"

    def _build_ui(self):
        # ----- Toolbar -----
        toolbar = ctk.CTkFrame(self, fg_color="transparent")
        toolbar.pack(fill="x", padx=S_MD, pady=(S_MD, S_SM))

        # group: file
        self._open_btn = ctk.CTkButton(toolbar, text="Open", width=70, command=self._load_json)
        self._open_btn.pack(side="left", padx=(0, S_XS))
        self._tt(self._open_btn, "Open JSON or Excel  (Ctrl+O)")
        self._recent_btn = ctk.CTkButton(toolbar, text="\u25BC", width=24, command=self._show_recent_menu)
        self._recent_btn.pack(side="left", padx=(0, S_SM))
        self._tt(self._recent_btn, "Recent files")
        self._save_btn = ctk.CTkButton(toolbar, text="Save", width=70, command=self._save_json)
        self._save_btn.pack(side="left", padx=(0, S_XS))
        self._tt(self._save_btn, "Save JSON or Excel  (Ctrl+S)")
        self._saveas_btn = ctk.CTkButton(toolbar, text="Save As...", width=80, command=self._save_json_as)
        self._saveas_btn.pack(side="left", padx=(0, S_SM))
        self._tt(self._saveas_btn, "Save As JSON or Excel  (Ctrl+Shift+S)")

        self._sep(toolbar)

        # group: history
        self._undo_btn = ctk.CTkButton(toolbar, text="\u21B6", width=36, command=self._undo)
        self._undo_btn.pack(side="left", padx=(0, S_XS))
        self._tt(self._undo_btn, "Undo  (Ctrl+Z)")
        self._redo_btn = ctk.CTkButton(toolbar, text="\u21B7", width=36, command=self._redo)
        self._redo_btn.pack(side="left", padx=(0, S_SM))
        self._tt(self._redo_btn, "Redo  (Ctrl+Y)")

        self._sep(toolbar)

        # group: view toggles
        self._inspect_var = tk.BooleanVar(value=True)
        cb_ins = ctk.CTkCheckBox(toolbar, text="Inspect", variable=self._inspect_var,
                                  width=80, command=self._toggle_inspect)
        cb_ins.pack(side="left", padx=(0, S_SM))
        self._tt(cb_ins, "Show only selected node, fully expanded")
        self._preview_var = tk.BooleanVar(value=True)
        cb_pv = ctk.CTkCheckBox(toolbar, text="Preview", variable=self._preview_var,
                                 width=80, command=self._toggle_preview)
        cb_pv.pack(side="left", padx=(0, S_SM))
        self._tt(cb_pv, "Toggle right-side preview (Verilog, C, or Schemdraw timing)")

        # right side: pin / theme / help / validation badge / main actions
        self._pin_btn = ctk.CTkButton(toolbar, text="Pin", width=44, command=self._toggle_topmost)
        self._pin_btn.pack(side="right")
        self._tt(self._pin_btn, "Toggle always-on-top")

        self._theme_var = tk.StringVar(value="Dark")
        theme_menu = ctk.CTkOptionMenu(
            toolbar, values=["Dark", "Light", "System"], width=90,
            variable=self._theme_var, command=self._apply_theme,
        )
        theme_menu.pack(side="right", padx=(0, S_SM))
        self._tt(theme_menu, "Appearance mode")

        b_about = ctk.CTkButton(toolbar, text="About", width=56, command=self._open_about)
        b_about.pack(side="right", padx=(0, S_XS))
        self._tt(b_about, "About this application")
        b_help = ctk.CTkButton(toolbar, text="?", width=28, command=self._open_help)
        b_help.pack(side="right", padx=(0, S_SM))
        self._tt(b_help, "Keyboard shortcuts  (F1)")

        # validation badge：0 errors 隱藏，否則紅色 ⚠ N
        self._validation_badge = ctk.CTkLabel(
            toolbar, text="", font=FONT_CHIP, width=50, corner_radius=10,
            fg_color=("#fee2e2", "#7f1d1d"),
            text_color=("#991b1b", "#fecaca"),
            cursor="hand2",
        )
        # 不立即 pack；_update_validation 中根據錯誤數顯示 / 隱藏
        self._validation_badge.bind("<Button-1>", lambda _e: self._focus_validation())

        export_menu = ctk.CTkOptionMenu(
            toolbar, values=list(self._EXPORT_MENU_ITEMS), width=110,
            command=self._on_export_menu,
            fg_color=self.ACCENT_FG, button_color=self.ACCENT_FG,
            button_hover_color=self.ACCENT_HOVER,
        )
        export_menu.set(self._EXPORT_MENU_LABEL)
        export_menu.pack(side="right", padx=(0, S_SM))
        self._export_menu = export_menu
        self._tt(export_menu, "Export Draw.io (Ctrl+E) or Schemdraw timing (Ctrl+Shift+E)")
        gen_menu = ctk.CTkOptionMenu(
            toolbar, values=list(self._GEN_MENU_ITEMS), width=110,
            command=self._on_generate_menu,
            fg_color=self.ACCENT_FG, button_color=self.ACCENT_FG,
            button_hover_color=self.ACCENT_HOVER,
        )
        gen_menu.set(self._GEN_MENU_LABEL)
        gen_menu.pack(side="right", padx=(0, S_SM))
        self._gen_menu = gen_menu
        self._tt(gen_menu, "Generate Verilog (Ctrl+G) or C (Ctrl+Shift+G)")

        # ----- Body (3-col, resizable) -----
        body_wrap = ctk.CTkFrame(self, fg_color="transparent")
        body_wrap.pack(fill="both", expand=True, padx=S_MD, pady=(0, 0))

        # 用 tk.PanedWindow 提供拖拉分隔；內嵌 ctk frame
        # opaqueresize=False：拖時只顯示分隔線，放手才 reflow，避免 ctk widgets 持續重繪造成卡頓
        sash_bg = "#374151"
        paned = tk.PanedWindow(
            body_wrap, orient=tk.HORIZONTAL,
            sashrelief="flat",
            sashwidth=self._PANED_SASH_WIDTH,
            showhandle=True,
            handlesize=self._PANED_SASH_HANDLE_SIZE,
            bg=sash_bg, bd=0,
            opaqueresize=False,
        )
        paned.pack(fill="both", expand=True)
        self._paned = paned
        self._bind_paned_sash_interaction()

        # left — Nodes 撐滿上方；Timing Signals 貼底。兩區各有可收合標題（預設展開）。
        # Parameters 區留待 C11。
        left_wrap = ctk.CTkFrame(paned, fg_color=("gray90", "gray17"), width=260)
        paned.add(left_wrap, minsize=200, stretch="never", width=260)
        left_wrap.grid_rowconfigure(1, weight=1)  # node_list 吸收額外空間
        left_wrap.grid_rowconfigure(3, weight=0)
        left_wrap.grid_columnconfigure(0, weight=1)

        self.node_list = NodeListPanel(
            left_wrap, fg_color="transparent",
            on_select=self._on_node_selected,
            on_reorder=self._on_node_reordered,
            on_multi_change=self._on_multi_changed,
            on_add=self._add_rail,
            on_delete_btn=self._delete_selected,
            on_delete=self._delete_selected_from_node_list,
            on_activate=self._arm_node_list_delete,
            on_disarm=self._disarm_node_list_delete,
            get_parameters=self._get_parameters,
        )
        self._nodes_header = self._make_collapsible_header(
            left_wrap, "Nodes", lambda: self.node_list)
        self._nodes_header.grid(row=0, column=0, sticky="ew", padx=S_XS, pady=(S_XS, 0))
        self.node_list.grid(row=1, column=0, sticky="nsew", padx=S_XS, pady=(S_XS, 0))

        self.parameter_panel = ParameterPanel(
            left_wrap,
            on_change=self._on_param_dims_changed,
        )
        self._param_header = self._make_collapsible_header(
            left_wrap, "Parameters", lambda: self.parameter_panel)
        self._param_header.grid(row=2, column=0, sticky="ew", padx=S_XS, pady=(S_SM, 0))
        self.parameter_panel.grid(row=3, column=0, sticky="ew", padx=S_XS, pady=(0, S_SM))

        self.pulse_panel = PulsePanel(left_wrap, on_change=self._on_pulses_changed)
        self._timing_header = self._make_collapsible_header(
            left_wrap, "Timing Signals", lambda: self.pulse_panel)
        self._timing_header.grid(row=4, column=0, sticky="ew", padx=S_XS, pady=(S_SM, 0))
        self.pulse_panel.grid(row=5, column=0, sticky="ew", padx=S_XS, pady=(0, S_SM))
        self.pulse_panel.entry.bind(
            "<FocusIn>", lambda _e: self._disarm_node_list_delete(), add="+")

        # middle — stretch="never"：視窗變寬時不把額外空間給編輯區
        mid = ctk.CTkFrame(paned, fg_color="transparent")
        paned.add(mid, minsize=480, stretch="never")
        mid.grid_rowconfigure(2, weight=1)
        mid.grid_columnconfigure(0, weight=1)

        # editor mini header：Expand all / Collapse all
        editor_hdr = ctk.CTkFrame(mid, fg_color="transparent")
        editor_hdr.grid(row=0, column=0, sticky="ew", pady=(0, S_XS))
        ctk.CTkLabel(editor_hdr, text="Nodes", font=FONT_SECTION).pack(side="left", padx=(S_XS, S_MD))
        b_exp = ctk.CTkButton(editor_hdr, text="Expand all", width=90, height=24,
                               fg_color="transparent", border_width=1,
                               command=self._expand_all)
        b_exp.pack(side="right", padx=(S_XS, 0))
        b_col = ctk.CTkButton(editor_hdr, text="Collapse all", width=100, height=24,
                               fg_color="transparent", border_width=1,
                               command=self._collapse_all)
        b_col.pack(side="right", padx=(S_XS, 0))

        self.batch_panel = BatchPanel(
            mid, on_delete=self._batch_delete, on_set_type=self._batch_set_type,
        )
        self.batch_panel.grid(row=1, column=0, sticky="ew", pady=(0, S_SM))
        self.batch_panel.grid_remove()  # 初始隱藏

        self.editor_scroll = ctk.CTkScrollableFrame(mid, fg_color="transparent")
        self.editor_scroll.grid(row=2, column=0, sticky="nsew")
        self.collapsible_frames: list[CollapsibleRailFrame] = []

        self.validation = ValidationPanel(
            mid, on_jump=self._jump_to_rail,
            fg_color=("gray90", "gray17"),
        )
        self.validation.grid(row=3, column=0, sticky="ew", pady=(S_SM, 0))

        # right (preview) — 預設略窄，把空間留給中間編輯區（Inv 等）
        self.preview_wrap = ctk.CTkFrame(paned, fg_color=("gray90", "gray17"), width=320)
        paned.add(self.preview_wrap, minsize=240, stretch="always", width=320)
        self._preview_pane_in_paned = True
        self.preview = PreviewPanel(
            self.preview_wrap, fg_color="transparent",
            on_lang_change=self._schedule_preview,
            on_font_size_change=self._gui_settings.set_preview_font_size,
            on_schemdraw_refresh=self._schedule_schemdraw_preview,
            on_schemdraw_select_nodes=self._open_schemdraw_preview_nodes,
            on_timing_globals_changed=self._on_timing_globals_changed,
            tooltip_fn=self._tt,
            initial_font_size=self._gui_settings.get_preview_font_size(),
        )
        self.preview.pack(fill="both", expand=True)

        # ----- Status bar -----
        self._status = StatusBar(self)
        self._status.pack(side="bottom", fill="x")
        self._status._author_lbl.bind("<Button-1>", lambda _e: self._open_about())
        self._status._author_lbl.configure(cursor="hand2")
        self._tt(self._status._author_lbl, "About this application")

    def _bind_shortcuts(self):
        self.bind_all("<Control-s>", lambda _e: self._save_json())
        self.bind_all("<Control-S>", lambda _e: self._save_json())
        self.bind_all("<Control-Shift-s>", lambda _e: self._save_json_as())
        self.bind_all("<Control-Shift-S>", lambda _e: self._save_json_as())
        self.bind_all("<Control-o>", lambda _e: self._load_json())
        self.bind_all("<Control-O>", lambda _e: self._load_json())
        self.bind_all("<F1>", lambda _e: self._open_help())
        self.bind_all("<Control-n>", lambda _e: self._add_rail())
        self.bind_all("<Control-N>", lambda _e: self._add_rail())
        self.bind_all("<Control-g>", lambda _e: self._generate_verilog())
        self.bind_all("<Control-G>", lambda _e: self._generate_verilog())
        self.bind_all("<Control-Shift-g>", lambda _e: self._generate_c())
        self.bind_all("<Control-Shift-G>", lambda _e: self._generate_c())
        self.bind_all("<Control-e>", lambda _e: self._export_drawio())
        self.bind_all("<Control-E>", lambda _e: self._export_drawio())
        self.bind_all("<Control-Shift-e>", lambda _e: self._export_schemdraw())
        self.bind_all("<Control-Shift-E>", lambda _e: self._export_schemdraw())
        self.bind_all("<Control-f>", lambda _e: self.node_list.focus_search())
        self.bind_all("<Control-F>", lambda _e: self.node_list.focus_search())
        self.bind_all("<Control-z>", lambda _e: self._undo())
        self.bind_all("<Control-Z>", lambda _e: self._undo())
        self.bind_all("<Control-y>", lambda _e: self._redo())
        self.bind_all("<Control-Y>", lambda _e: self._redo())
        # Delete：僅在左側 Node 列表點選後生效（避免編輯 Entry 時誤刪）
        self.bind_all("<Delete>", self._on_delete_key)

    def _arm_node_list_delete(self):
        self._node_list_delete_armed = True

    def _disarm_node_list_delete(self):
        self._node_list_delete_armed = False

    def _delete_selected_from_node_list(self):
        if not self._node_list_delete_armed:
            return
        self._delete_selected()

    def _on_delete_key(self, _event):
        # 焦點在任何輸入框時，Delete 交給 Entry/Text 自己刪字元，不刪 node
        focused = self.focus_get()
        if isinstance(focused, (tk.Entry, tk.Text)):
            return
        if not self._node_list_delete_armed:
            return
        if not self.node_list.get_selection():
            return
        self._delete_selected_from_node_list()
        return "break"

    # ---- title / dirty ----
    def _mark_dirty(self):
        if not self._session.is_dirty:
            self._session.mark_edited()
            self._update_title()

    def _update_title(self):
        self.title(self._session.title())
        if hasattr(self, "_status"):
            self._status.set_file(self._session.path, self._session.is_dirty)

    def _update_stats(self):
        if not hasattr(self, "_status"):
            return
        n = len(self.config_obj.rails)
        n_out = sum(1 for r in self.config_obj.rails if r.seq_type == "output")
        n_in = sum(1 for r in self.config_obj.rails if r.seq_type == "input")
        self._status.set_stats(n, n_out, n_in)

    def _status_msg(self, msg: str, level: str = "info", auto_clear_ms: int = 5000):
        if hasattr(self, "_status"):
            self._status.set_message(msg, level, auto_clear_ms=auto_clear_ms)

    # ---- undo / redo ----
    def _push_undo(self):
        self._session.push_undo(self._collect_config())
        self._update_undo_btns()

    def _undo(self):
        if not self._session.undo(self._collect_config()):
            return
        self._refresh_all()
        self._update_title()
        self._update_undo_btns()

    def _redo(self):
        if not self._session.redo(self._collect_config()):
            return
        self._refresh_all()
        self._update_title()
        self._update_undo_btns()

    def _update_undo_btns(self):
        self._undo_btn.configure(state="normal" if self._session.can_undo else "disabled")
        self._redo_btn.configure(state="normal" if self._session.can_redo else "disabled")

    # ---- per-node Apply ----
    def _apply_node_frame(self, cf) -> None:
        """Apply by frame identity（重排後 index 仍正確）。"""
        try:
            idx = self.collapsible_frames.index(cf)
        except ValueError:
            return
        self._apply_node(idx)

    def _make_collapsible_node(self, rails, *, expanded: bool = False):
        """建立節點卡片（vector = N 個 bit rails）；on_apply 綁定 frame，不綁死 index。"""
        holder: list = []

        def _on_apply() -> None:
            if holder:
                self._apply_node_frame(holder[0])

        cf = CollapsibleRailFrame(
            self.editor_scroll,
            rails,
            get_all_rails=self._get_all_rails,
            get_pulses=self._get_pulses,
            on_apply=_on_apply,
            expanded=expanded,
            get_parameters=self._get_parameters,
            get_dimensions=self._get_dimensions,
        )
        holder.append(cf)
        return cf

    def _apply_node(self, idx: int):
        """將單一節點編輯器內容寫回 config（vector 攤成 N 個 bit rails）。

        base 改名時先用 A4 的 rename_group / rename_rail 更新外部引用，再把該節點的 rail 區段
        整段換成新 rails；因此引用一致性只有一份規則（core），Tk 只負責收集與顯示。
        """
        if idx < 0 or idx >= len(self.collapsible_frames):
            return
        cf = self.collapsible_frames[idx]
        if cf.editor is None:
            return
        if not cf.editor.entry_name.get().strip():
            messagebox.showwarning("Notice", "Name cannot be empty")
            return

        span = node_index_to_rail_span(self.config_obj.rails, idx)
        if span is None:
            return
        start, old_count = span
        old_head = self.config_obj.rails[start]
        old_is_group = old_head.group_base is not None
        old_base = old_head.group_base if old_is_group else old_head.name

        new_rails = cf.get_rails()
        new_base = cf.base_name()
        others = [
            r.name for i, r in enumerate(self.config_obj.rails)
            if i < start or i >= start + old_count
        ]
        for r in new_rails:
            if r.name in others:
                messagebox.showerror("Error", f"Name '{r.name}' already exists")
                return

        self._push_undo()
        if new_base != old_base:
            if old_is_group:
                self.config_obj.rename_group(old_base, new_base)
            else:
                self.config_obj.rename_rail(old_base, new_base)
        self.config_obj.rails[start:start + old_count] = new_rails
        cf.rails = new_rails
        self._mark_dirty()

        cf.update_summary()
        primary = self.node_list.get_primary()
        self.node_list.set_nodes(
            group_rails_into_nodes(self.config_obj.rails), primary_idx=primary)
        self._refresh_all_dep_options()
        self._update_validation()
        self._schedule_preview()
        self._update_stats()

    def _timing_globals_from_toolbar(self) -> tuple[int, int]:
        return self.preview.get_timing_globals()

    def _sync_timing_toolbar_from_config(self) -> None:
        wd = self.config_obj.timing_scenario or {}
        steps = int(wd.get("steps", 50))
        hscale = int(wd.get("hscale", wd.get("cond_step_delay", 1)))
        self.preview.set_timing_globals(steps, hscale)

    def _on_timing_globals_changed(self, _event=None):
        steps, hscale = self.preview.get_timing_globals()
        self.preview.set_timing_globals(steps, hscale)
        self._mark_dirty()

    def _timing_scenario_for_export(self, cfg: PowerSeqConfig) -> TimingScenario:
        return build_timing_scenario(cfg)

    # ---- collect ----
    def _collect_config(self) -> PowerSeqConfig:
        # 純建構器：只讀各卡片狀態組出並回傳 PowerSeqConfig，不就地改寫 self.config_obj。
        # （曾在此 `self.config_obj.rails = rails`，但 _apply_node 會先依『改動前的
        #  config』算出 rail span，若 _push_undo() 內部的本函式中途覆寫 config.rails，
        #  span 便過期、slice 會殘留重複 bit。改動點一律由呼叫端用回傳值提交。）
        rails = flatten_node_rails(cf.get_rails() for cf in self.collapsible_frames)
        steps, hscale = self._timing_globals_from_toolbar()
        has_input = any(r.seq_type == "input" for r in rails)
        timing_scenario = None
        if has_input or steps != 50 or hscale != 1:
            timing_scenario = {"steps": steps}
            if hscale != 1:
                timing_scenario["hscale"] = hscale
        return PowerSeqConfig(
            rails=rails,
            module_name=self.config_obj.module_name,
            clock_freq_mhz=self.config_obj.clock_freq_mhz,
            pulse_period_ns=self.config_obj.pulse_period_ns,
            pulses=getattr(self.config_obj, "pulses", None) or [DEFAULT_PULSE],
            parameters=list(getattr(self.config_obj, "parameters", None) or []),
            dimensions=list(getattr(self.config_obj, "dimensions", None) or []),
            timing_scenario=timing_scenario,
        )

    def _get_parameters(self) -> list:
        return list(getattr(self.config_obj, "parameters", None) or [])

    def _get_dimensions(self) -> list:
        return list(getattr(self.config_obj, "dimensions", None) or [])

    def _get_pulses(self) -> list[str]:
        return getattr(self.config_obj, "pulses", None) or [DEFAULT_PULSE]

    def _get_all_rails(self) -> list[PowerRail]:
        return self.config_obj.rails

    def _refresh_all_dep_options(self) -> None:
        """只更新已開啟編輯器的 Cond signal 下拉 values（非整頁重建）。"""
        for cf in self.collapsible_frames:
            if cf.editor is not None:
                cf.editor.refresh_dep_options()

    # ---- refresh ----
    def _refresh_all(self):
        # 收集當前 expanded 集合（以 base 名為鍵），refresh 後保留
        prev_expanded: set[str] = set()
        for cf in self.collapsible_frames:
            if cf._expanded:
                prev_expanded.add(cf.base_name())

        # validation / preview 會 _collect_config()，須先讓 preview timing 與 config 一致
        self._sync_timing_toolbar_from_config()

        for w in self.editor_scroll.winfo_children():
            w.destroy()
        self.collapsible_frames = []
        nodes = group_rails_into_nodes(self.config_obj.rails)
        for node in nodes:
            head = node[0]
            base = head.group_base if head.group_base is not None else head.name
            cf = self._make_collapsible_node(node, expanded=base in prev_expanded)
            # pack 由 _apply_inspect_mode 統一處理（避免 inspect toggle 後順序錯亂）
            self.collapsible_frames.append(cf)

        primary = self.node_list.get_primary()
        self.node_list.set_nodes(nodes, primary_idx=primary)
        self.parameter_panel.set_from_config(self._get_parameters(), self._get_dimensions())
        self.pulse_panel.set_pulses(self._get_pulses())
        self._apply_inspect_mode()
        self._update_validation()
        self._schedule_preview()
        self._update_undo_btns()
        self._update_stats()

    def _apply_inspect_mode(self):
        # 先全部 pack_forget 再依序重新 pack，避免 toggle 後順序錯亂
        for cf in self.collapsible_frames:
            cf.pack_forget()
        if self._inspect_mode:
            primary = self.node_list.get_primary()
            for i, cf in enumerate(self.collapsible_frames):
                if primary is not None and i == primary:
                    cf.pack(fill="x", pady=S_XS, padx=S_XS)
                    cf.expand()
        else:
            for cf in self.collapsible_frames:
                cf.pack(fill="x", pady=S_XS, padx=S_XS)

    # ---- node list callbacks ----
    def _on_node_selected(self, idx: int):
        if not (0 <= idx < len(self.collapsible_frames)):
            return
        cf = self.collapsible_frames[idx]
        if self._inspect_mode:
            self._apply_inspect_mode()
            return
        cf.expand()
        self.after(50, lambda: self._scroll_to_widget(cf))

    def _on_node_reordered(self, from_idx: int, to_idx: int):
        n = len(self.collapsible_frames)
        if not (0 <= from_idx < n) or not (0 <= to_idx < n):
            return
        self._push_undo()
        # 重排前先 collect 一次，避免改順序時遺失目前 widget 內未提交的編輯
        self.config_obj = self._collect_config()
        if not move_node(self.config_obj.rails, from_idx, to_idx):
            return
        cf = self.collapsible_frames.pop(from_idx)
        self.collapsible_frames.insert(to_idx, cf)
        self._mark_dirty()

        # 左側列表重建便宜；中間編輯器只改 pack 順序，不 destroy
        primary = remap_index_after_move(
            self.node_list.get_primary(), from_idx, to_idx,
        )
        selected = {
            remapped
            for i in self.node_list.get_selection()
            if (remapped := remap_index_after_move(i, from_idx, to_idx)) is not None
        }
        self.node_list.set_nodes(
            group_rails_into_nodes(self.config_obj.rails), primary_idx=primary)
        self.node_list._selected = selected
        self.node_list._apply_row_bgs()
        self.node_list.on_multi_change(set(selected))
        self._apply_inspect_mode()
        self._refresh_all_dep_options()
        self._update_stats()
        self._schedule_preview()

    def _on_multi_changed(self, selected: set[int]):
        if len(selected) > 1:
            self.batch_panel.set_count(len(selected))
            self.batch_panel.grid()
        else:
            self.batch_panel.grid_remove()

    def _scroll_to_widget(self, widget):
        canvas = self.editor_scroll._parent_canvas
        canvas.update_idletasks()
        try:
            widget_y = widget.winfo_y()
            scroll_height = canvas.winfo_height()
            region = canvas.bbox("all")
            if region is None:
                return
            total_height = region[3]
            if total_height <= scroll_height:
                return
            target = max(0.0, min(1.0, widget_y / total_height))
            canvas.yview_moveto(target)
        except Exception:
            pass

    # ---- rail mutations (commit points) ----
    def _add_rail(self):
        self._push_undo()
        self.config_obj = self._collect_config()
        name = next_rail_name([r.name for r in self.config_obj.rails])
        rail = PowerRail(name=name, seq_type="output")
        self.config_obj.rails.append(rail)
        cf = self._make_collapsible_node([rail], expanded=True)
        self.collapsible_frames.append(cf)
        self._mark_dirty()
        primary = len(self.collapsible_frames) - 1
        self.node_list.set_nodes(
            group_rails_into_nodes(self.config_obj.rails), primary_idx=primary)
        self.node_list._selected = {primary}
        self.node_list._apply_row_bgs()
        self._apply_inspect_mode()
        self._refresh_all_dep_options()
        self._update_validation()
        self._schedule_preview()
        self._update_stats()
        self.after(50, lambda: self._scroll_to_widget(cf))

    def _delete_selected(self):
        selection = self.node_list.get_selection()
        if not selection:
            messagebox.showinfo("Notice", "Select a node to delete")
            return
        self._push_undo()
        self.config_obj = self._collect_config()
        for ni in delete_nodes(self.config_obj.rails, selection):
            cf = self.collapsible_frames.pop(ni)
            cf.pack_forget()
            cf.destroy()
        self.node_list.clear_selection()
        self._mark_dirty()
        self.node_list.set_nodes(
            group_rails_into_nodes(self.config_obj.rails), primary_idx=None)
        self._apply_inspect_mode()
        self._refresh_all_dep_options()
        self._update_validation()
        self._schedule_preview()
        self._update_stats()

    def _batch_delete(self):
        self._delete_selected()

    def _batch_set_type(self, new_type: str):
        selection = self.node_list.get_selection()
        if not selection:
            return
        self._push_undo()
        self.config_obj = self._collect_config()
        spans = node_spans(self.config_obj.rails)
        for ni in selection:
            if 0 <= ni < len(spans):
                start, count = spans[ni]
                for r in self.config_obj.rails[start:start + count]:
                    r.seq_type = new_type
        self._mark_dirty()
        # type 變更需重建受影響的編輯器欄位；只重建選中節點
        for ni in sorted(selection):
            if not (0 <= ni < len(self.collapsible_frames)) or not (0 <= ni < len(spans)):
                continue
            was_expanded = self.collapsible_frames[ni]._expanded
            old = self.collapsible_frames[ni]
            old.pack_forget()
            old.destroy()
            start, count = spans[ni]
            self.collapsible_frames[ni] = self._make_collapsible_node(
                self.config_obj.rails[start:start + count], expanded=was_expanded,
            )
        primary = self.node_list.get_primary()
        self.node_list.set_nodes(
            group_rails_into_nodes(self.config_obj.rails), primary_idx=primary)
        self._apply_inspect_mode()
        self._refresh_all_dep_options()
        self._update_validation()
        self._schedule_preview()
        self._update_stats()

    # ---- pulses ----
    def _on_param_dims_changed(self, new_params: list, new_dims: list):
        """維度 parameter（＝全域維度）變更：同時更新 parameters 與 dimensions。

        值/清單變更 → 經序列化 round-trip 以新 parameters 重算各群組展開 N（維度 parameter 的
        最大值變更時，引用它的向量寬度會跟著重算）。無效引用交由 validator 回報，不中斷 UI。"""
        self._push_undo()
        self.config_obj = self._collect_config()
        self.config_obj.parameters = list(new_params)
        self.config_obj.dimensions = list(new_dims)
        try:
            self.config_obj = PowerSeqConfig.from_dict(self.config_obj.to_dict())
        except (ValueError, TypeError):
            pass
        self._mark_dirty()
        self._refresh_all()

    def _on_pulses_changed(self, new_pulses: list[str]):
        self._push_undo()
        self.config_obj = self._collect_config()
        old_pulses = list(self._get_pulses())
        self.config_obj.pulses = new_pulses
        fallback = new_pulses[0] if new_pulses else DEFAULT_PULSE
        removed = set(old_pulses) - set(new_pulses)
        if removed:
            for r in self.config_obj.rails:
                if getattr(r, "pulse_hi", None) in removed:
                    r.pulse_hi = fallback
                if getattr(r, "pulse_lo", None) in removed:
                    r.pulse_lo = fallback
                if getattr(r, "pulse_force", None) in removed:
                    r.pulse_force = fallback
                if getattr(r, "deb_pulse", None) in removed:
                    r.deb_pulse = fallback
        self._mark_dirty()
        self._refresh_all()

    # ---- inspect / preview toggles ----

    # ---- file ops ----


def run_gui():
    if not ensure_not_expired():
        return
    app = PowerSeqGUI()
    app.mainloop()


if __name__ == "__main__":
    run_gui()
