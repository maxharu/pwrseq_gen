import os
import threading
import tkinter as tk
from io import BytesIO

from PIL import Image

from codegen import generate_c, generate_verilog
from core.config_edit import rail_index_to_node_index
from core.config_models import PowerSeqConfig
from core.validator import validate
from gui.dialogs import TimingNodeSelectDialog
from gui.theme import S_SM
from timing import (
    TIMING_EDGE_BOTH,
    TIMING_EDGE_HI_ONLY,
    TIMING_EDGE_LO_ONLY,
    TimingExportOptions,
    generate_schemdraw_doc,
    render_schemdraw_png_bytes,
)


class PreviewMixin:
    def _toggle_inspect(self):
        self._inspect_mode = bool(self._inspect_var.get())
        self._apply_inspect_mode()
    def _paned_sash_total(self) -> int:
        try:
            sw = int(self._paned.cget("sashwidth"))
            n = max(0, len(self._paned.panes()) - 1)
            return n * sw
        except tk.TclError:
            return 2 * self._PANED_SASH_WIDTH
    def _paned_sash_at(self, x: int) -> int | None:
        """回傳 x 座標附近的 sash 索引（加大 hit 區域）。"""
        paned = self._paned
        try:
            sw = int(paned.cget("sashwidth"))
            half = sw // 2 + self._PANED_SASH_HIT_PAD
            for idx in range(len(paned.panes()) - 1):
                sx, _ = paned.sash_coord(idx)
                if abs(x - sx) <= half:
                    return idx
        except tk.TclError:
            pass
        return None
    def _pointer_over_paned_sash(self) -> bool:
        paned = self._paned
        try:
            px = paned.winfo_pointerx() - paned.winfo_rootx()
            return self._paned_sash_at(px) is not None
        except tk.TclError:
            return False
    def _update_paned_hover_cursor(self, _event=None):
        """依全域座標判斷是否在分隔線上；僅該區域顯示 ↔。"""
        if self._paned_sash_drag:
            return
        try:
            cur = self._PANED_SASH_CURSOR if self._pointer_over_paned_sash() else ""
            self.configure(cursor=cur)
        except tk.TclError:
            pass
    def _bind_paned_sash_interaction(self):
        """加寬 sash 仍難點中時，用座標判斷；拖曳全程維持 ↔ 游標。"""
        paned = self._paned

        def _on_press(event):
            if self._paned_sash_at(event.x) is None:
                return
            self._paned_sash_drag = True
            self.configure(cursor=self._PANED_SASH_CURSOR)
            self._paned_drag_motion_bind = self.bind_all("<B1-Motion>", _on_drag, add="+")
            self._paned_drag_release_bind = self.bind_all("<ButtonRelease-1>", _on_release, add="+")

        def _on_drag(_event):
            if self._paned_sash_drag:
                self.configure(cursor=self._PANED_SASH_CURSOR)

        def _on_release(_event):
            if not self._paned_sash_drag:
                return
            self._paned_sash_drag = False
            for bid in (getattr(self, "_paned_drag_motion_bind", None),
                        getattr(self, "_paned_drag_release_bind", None)):
                if bid:
                    try:
                        self.unbind(bid)
                    except tk.TclError:
                        pass
            self._paned_drag_motion_bind = None
            self._paned_drag_release_bind = None
            self.configure(cursor="")
            self._update_paned_hover_cursor()

        self.bind("<Motion>", self._update_paned_hover_cursor, add="+")
        paned.bind("<ButtonPress-1>", _on_press, add="+")
    def _apply_paned_layout(self):
        """套用預設欄寬：中間編輯區固定較寬；視窗更寬時多出的空間給 preview。"""
        paned = self._paned
        try:
            paned.update_idletasks()
            total = paned.winfo_width()
            if total < 200:
                return
            left = self._DEFAULT_LEFT_WIDTH
            extra = max(0, total - self._REF_PANED_WIDTH)
            preview = max(240, self._DEFAULT_PREVIEW_WIDTH + extra)
            sash_total = self._paned_sash_total()
            mid = total - left - preview - sash_total
            if mid < 480:
                mid = 480
                preview = max(240, total - left - mid - sash_total)
            _, y1 = paned.sash_coord(1)
            paned.sash_place(1, left + mid, y1)
        except (tk.TclError, AttributeError):
            pass
    def _toggle_preview(self):
        self._show_preview = bool(self._preview_var.get())
        paned = self._paned
        if self._show_preview:
            if not self._preview_pane_in_paned:
                paned.add(
                    self.preview_wrap,
                    minsize=240,
                    stretch="always",
                    width=self._DEFAULT_PREVIEW_WIDTH,
                )
                self._preview_pane_in_paned = True
            self.after_idle(self._apply_paned_layout)
            self._schedule_preview()
        elif self._preview_pane_in_paned:
            try:
                paned.forget(self.preview_wrap)
            except tk.TclError:
                pass
            self._preview_pane_in_paned = False
    def _schedule_preview(self):
        if not self._show_preview:
            return
        if self.preview.get_lang() == "Schemdraw":
            self._schedule_schemdraw_preview()
            return
        if self._preview_after_id is not None:
            try:
                self.after_cancel(self._preview_after_id)
            except Exception:
                pass
        self._preview_after_id = self.after(300, self._render_preview)
    def _exportable_rail_names(self, cfg: PowerSeqConfig) -> frozenset[str]:
        return frozenset(
            r.name for r in cfg.rails
            if r.seq_type in ("input", "output")
        )
    def _schemdraw_edge_label(self, edge_kinds: frozenset[str]) -> str:
        if edge_kinds == TIMING_EDGE_HI_ONLY:
            return "Hi arrows"
        if edge_kinds == TIMING_EDGE_LO_ONLY:
            return "Lo arrows"
        return "Hi+Lo arrows"
    def _schemdraw_preview_options(self, cfg: PowerSeqConfig) -> TimingExportOptions:
        exportable = self._exportable_rail_names(cfg)
        if self._schemdraw_preview_opts is None:
            return TimingExportOptions(
                include_rails=exportable,
                edge_kinds=TIMING_EDGE_BOTH,
            )
        kept = frozenset(
            n for n in self._schemdraw_preview_opts.include_rails if n in exportable
        )
        if not kept:
            kept = exportable
        return TimingExportOptions(
            include_rails=kept,
            edge_kinds=self._schemdraw_preview_opts.edge_kinds,
        )
    def _open_schemdraw_preview_nodes(self):
        cfg = self._collect_config()
        if not cfg.rails:
            self._status_msg("No nodes. Add rails first.", level="warn")
            return
        existing = getattr(self, "_schemdraw_preview_nodes_dlg", None)
        if existing is not None and existing.winfo_exists():
            existing.lift()
            existing.focus_force()
            return
        initial = self._schemdraw_preview_options(cfg)
        dlg = TimingNodeSelectDialog(
            self,
            cfg.rails,
            self._on_schemdraw_preview_nodes_selected,
            title="Schemdraw Preview — Select Nodes",
            select_hint="Select nodes to include in the Schemdraw preview.",
            action_label="Apply",
            initial_options=initial,
        )
        self._schemdraw_preview_nodes_dlg = dlg
    def _on_schemdraw_preview_nodes_selected(self, opts: TimingExportOptions) -> None:
        self._schemdraw_preview_opts = opts
        self._schedule_schemdraw_preview()
    def _schedule_schemdraw_preview(self):
        if not self._show_preview:
            return
        if self.preview.get_lang() != "Schemdraw":
            return
        if self._schemdraw_preview_after_id is not None:
            try:
                self.after_cancel(self._schemdraw_preview_after_id)
            except Exception:
                pass
        self._schemdraw_preview_after_id = self.after(600, self._start_schemdraw_preview)
    def _start_schemdraw_preview(self):
        self._schemdraw_preview_after_id = None
        if not self._show_preview or self.preview.get_lang() != "Schemdraw":
            return
        try:
            cfg = self._collect_config()
            ok, errs = validate(cfg)
            status = "live" if ok else f"{len(errs)} error{'s' if len(errs) != 1 else ''}"
            scenario = self._timing_scenario_for_export(cfg)
            opts = self._schemdraw_preview_options(cfg)
        except Exception as e:
            self.preview.set_schemdraw_error(str(e))
            return
        if not opts.include_rails:
            self.preview.set_schemdraw_error("No nodes selected. Press Nodes… to choose lanes.")
            return

        self._schemdraw_render_gen += 1
        gen = self._schemdraw_render_gen
        edge_label = self._schemdraw_edge_label(opts.edge_kinds)
        n_nodes = len(opts.include_rails)
        exportable = len(self._exportable_rail_names(cfg))
        self.preview.set_schemdraw_status(
            f"rendering… ({n_nodes}/{exportable} nodes, {edge_label})",
        )

        def worker() -> None:
            try:
                doc = generate_schemdraw_doc(
                    cfg,
                    scenario,
                    output_filename="preview",
                    include_rails=opts.include_rails,
                    edge_kinds=opts.edge_kinds,
                )
                png = render_schemdraw_png_bytes(doc)
                image = Image.open(BytesIO(png))
                edges = len(doc.get("edge", []))
                detail = f"{n_nodes}/{exportable} nodes, {edge_label}, {edges} arrows"
                self.after(
                    0,
                    lambda: self._apply_schemdraw_preview(
                        gen, image, f"{status} · {detail}",
                    ),
                )
            except Exception as e:
                # lambda 是延後執行的，但 except 區塊結束時 Python 會 del e，
                # 所以訊息必須在這裡就取出來
                msg = str(e)
                self.after(0, lambda: self._apply_schemdraw_preview_error(gen, msg))

        threading.Thread(target=worker, daemon=True).start()
    def _apply_schemdraw_preview(self, gen: int, image: Image.Image, status: str) -> None:
        if gen != self._schemdraw_render_gen:
            return
        if not self._show_preview or self.preview.get_lang() != "Schemdraw":
            return
        self.preview.set_schemdraw_image(image, status=status)
    def _apply_schemdraw_preview_error(self, gen: int, msg: str) -> None:
        if gen != self._schemdraw_render_gen:
            return
        if not self._show_preview or self.preview.get_lang() != "Schemdraw":
            return
        self.preview.set_schemdraw_error(msg)
    def _preview_c_filename(self) -> str:
        """預覽 C 時決定 output_filename（影響 guard / 函式前綴）。"""
        path = self._session.path
        if path and path.lower().endswith(".json"):
            return os.path.splitext(path)[0] + ".c"
        return "power.c"
    def _render_preview(self):
        self._preview_after_id = None
        if not self._show_preview:
            return
        if self.preview.get_lang() == "Schemdraw":
            return
        try:
            cfg = self._collect_config()
            ok, errs = validate(cfg)
            status = "live" if ok else f"{len(errs)} error{'s' if len(errs) != 1 else ''}"
            lang = self.preview.get_lang()
            c_name = self._preview_c_filename()
            v_path = None
            if self._session.path and self._session.path.lower().endswith(".json"):
                v_path = os.path.splitext(self._session.path)[0] + ".v"
        except Exception as e:
            self.preview.set_error(str(e))
            return

        self._preview_render_gen += 1
        gen = self._preview_render_gen

        def worker() -> None:
            try:
                if lang == "C":
                    code = generate_c(cfg, output_filename=c_name)
                else:
                    code = generate_verilog(cfg, output_filename=v_path)
                self.after(0, lambda: self._apply_code_preview(gen, code, status))
            except Exception as e:
                msg = str(e)
                self.after(0, lambda: self._apply_code_preview_error(gen, msg))

        threading.Thread(target=worker, daemon=True).start()
    def _apply_code_preview(self, gen: int, code: str, status: str) -> None:
        if gen != self._preview_render_gen:
            return
        if not self._show_preview or self.preview.get_lang() == "Schemdraw":
            return
        self.preview.set_code(code, status=status)
    def _apply_code_preview_error(self, gen: int, msg: str) -> None:
        if gen != self._preview_render_gen:
            return
        if not self._show_preview or self.preview.get_lang() == "Schemdraw":
            return
        self.preview.set_error(msg)
    def _update_validation(self):
        cfg = self._collect_config()
        ok, errs = validate(cfg)
        self.validation.set_result(ok, errs)
        # 同步 toolbar badge
        if hasattr(self, "_validation_badge"):
            if ok:
                self._validation_badge.pack_forget()
            else:
                n = len(errs)
                self._validation_badge.configure(text=f"\u26A0 {n}")
                # 確保只 pack 一次
                if not self._validation_badge.winfo_ismapped():
                    self._validation_badge.pack(side="right", padx=(0, S_SM))
    def _focus_validation(self):
        """點 validation badge 時，確保 validation panel 展開並把焦點移到第一個錯誤。"""
        if hasattr(self, "validation") and getattr(self.validation, "_collapsed", False):
            self.validation._toggle()
    def _jump_to_rail(self, name: str):
        for idx, r in enumerate(self.config_obj.rails):
            if r.name == name:
                ni = rail_index_to_node_index(self.config_obj.rails, idx)
                if ni is None:
                    return
                self.node_list._selected = {ni}
                self.node_list._primary_idx = ni
                self.node_list._render()
                self._on_node_selected(ni)
                return
