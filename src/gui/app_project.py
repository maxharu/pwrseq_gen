import json
import os
import threading
import tkinter as tk
from tkinter import filedialog, messagebox
from typing import Optional

import customtkinter as ctk

from core.applog import get_logger
from core.config_models import PowerSeqConfig
from gui.app_project_io import _write_config_file
from gui.dialogs import AboutDialog, HelpDialog
from gui.theme import *
from pipeline import export as run_export
from timing import TimingExportOptions

logger = get_logger(__name__)


class ProjectMixin:
    def _toggle_topmost(self):
        self._topmost = not self._topmost
        self.attributes("-topmost", self._topmost)
        self._pin_btn.configure(
            fg_color=("#10b981", "#059669") if self._topmost
            else ctk.ThemeManager.theme["CTkButton"]["fg_color"]
        )
        self._status_msg("Pinned on top" if self._topmost else "Unpinned")
    def _apply_theme(self, value: str):
        mode = (value or "Dark").lower()
        if mode not in ("dark", "light", "system"):
            mode = "dark"
        ctk.set_appearance_mode(mode)
        self._status_msg(f"Theme: {value}")
    def _open_about(self):
        AboutDialog(self)
    def _open_help(self):
        shortcuts = [
            ("Ctrl+N",        "Add new node"),
            ("Delete",        "Delete selected nodes"),
            ("Ctrl+O",        "Open JSON"),
            ("Ctrl+S",        "Save (overwrite if path known)"),
            ("Ctrl+Shift+S",  "Save As..."),
            ("Ctrl+G",        "Generate Verilog"),
            ("Ctrl+Shift+G",  "Generate C"),
            ("Ctrl+Shift+E",  "Export Schemdraw timing"),
            ("Ctrl+E",        "Export Draw.io"),
            ("Ctrl+F",        "Focus node search"),
            ("Ctrl+Z",        "Undo"),
            ("Ctrl+Y",        "Redo"),
            ("F1",            "Show this dialog"),
        ]
        HelpDialog(self, shortcuts)
    def _show_recent_menu(self):
        items = self._session.recent.list()
        menu = tk.Menu(self, tearoff=0)
        if not items:
            menu.add_command(label="(no recent files)", state="disabled")
        else:
            for p in items:
                menu.add_command(label=p, command=lambda _p=p: self._open_path(_p))
        x = self._recent_btn.winfo_rootx()
        y = self._recent_btn.winfo_rooty() + self._recent_btn.winfo_height()
        try:
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()
    def _open_path(self, path: str):
        if not os.path.isfile(path):
            self._status_msg(f"Not found: {path}", level="error")
            return
        try:
            ext = os.path.splitext(path)[1].lower()
            if ext in (".xlsx", ".xlsm", ".xls"):
                from excel import load_powerseq_from_excel

                cfg = load_powerseq_from_excel(path)
            else:
                with open(path, encoding="utf-8") as f:
                    cfg = PowerSeqConfig.from_dict(json.load(f))
            self._session.load(path, cfg)
            self._refresh_all()
            # 用正規化後的顯示內容重新錨定存檔點（_collect_config 會補預設、清空欄位，
            # 和 undo 比對用的是同一把尺），否則 undo 回到此狀態 dirty 會誤判。
            self._session.set_saved_point(self._collect_config())
            self._update_title()
            self._status_msg(f"Loaded: {os.path.basename(path)}", level="success")
        except Exception as e:
            logger.exception("Load failed")
            messagebox.showerror("Error", str(e))
            self._status_msg(f"Load failed: {e}", level="error")
    def _expand_all(self):
        for cf in self.collapsible_frames:
            cf.expand()
    def _collapse_all(self):
        for cf in self.collapsible_frames:
            if hasattr(cf, "collapse"):
                cf.collapse()
            elif getattr(cf, "_expanded", False):
                cf._toggle()
    def _load_json(self):
        path = filedialog.askopenfilename(
            filetypes=[
                ("PowerSeq config", "*.json;*.xlsx;*.xlsm"),
                ("JSON", "*.json"),
                ("Excel", "*.xlsx;*.xlsm"),
                ("All files", "*.*"),
            ]
        )
        if not path:
            return
        self._open_path(path)
    def _save_json(self):
        """Save to current path if known, else fall back to Save As."""
        if self._session.path:
            return self._save_to(self._session.path)
        return self._save_json_as()
    def _save_json_as(self):
        if self._session.saving:
            self._status_msg("Saving in progress… please wait", level="warn")
            return
        cfg = self._collect_config()
        cur_path = self._session.path
        initial = os.path.basename(cur_path) if cur_path else "powerseq.json"
        cur_ext = os.path.splitext(cur_path or "")[1].lower()
        if cur_ext in (".xlsx", ".xlsm"):
            default_ext = cur_ext.lstrip(".")
        else:
            default_ext = "json"
        path = filedialog.asksaveasfilename(
            defaultextension=default_ext,
            initialfile=initial,
            filetypes=[
                ("JSON", "*.json"),
                ("Excel macro-enabled", "*.xlsm"),
                ("Excel workbook", "*.xlsx"),
                ("All files", "*.*"),
            ],
        )
        if not path:
            return
        return self._save_to(path, cfg)
    def _save_to(self, path: str, cfg: Optional[PowerSeqConfig] = None):
        # collect 必須在主緒（讀取 widget）；檔案 I/O 才丟背景緒。
        if cfg is None:
            cfg = self._collect_config()
        ext = os.path.splitext(path)[1].lower()

        if not self._session.begin_save():
            self._status_msg("Saving in progress… please wait", level="warn")
            return
        self._set_save_enabled(False)
        if hasattr(self, "_status"):
            self._status.set_busy(True)
        self._status_msg(f"Saving: {os.path.basename(path)}…", level="info", auto_clear_ms=0)

        def worker() -> None:
            com_inited = False
            try:
                if ext == ".xlsm":
                    # win32com 為 apartment-threaded，背景緒須先 CoInitialize。
                    try:
                        import pythoncom  # type: ignore[import-untyped]

                        pythoncom.CoInitialize()
                        com_inited = True
                    except Exception:
                        com_inited = False
                _write_config_file(cfg, path)
                self.after(0, lambda: self._on_save_done(path, cfg))
            except Exception as e:
                logger.exception("Save failed")
                self.after(0, lambda err=e: self._on_save_error(err))
            finally:
                if com_inited:
                    try:
                        import pythoncom  # type: ignore[import-untyped]

                        pythoncom.CoUninitialize()
                    except Exception:
                        pass

        threading.Thread(target=worker, daemon=True).start()
    def _on_save_done(self, path: str, cfg: PowerSeqConfig) -> None:
        self._session.finish_save(path, cfg)
        self._set_save_enabled(True)
        if hasattr(self, "_status"):
            self._status.set_busy(False)
        self._update_title()
        self._status_msg(f"Saved: {os.path.basename(path)}", level="success")
    def _on_save_error(self, e: Exception) -> None:
        self._session.fail_save()
        self._set_save_enabled(True)
        if hasattr(self, "_status"):
            self._status.set_busy(False)
        messagebox.showerror("Error", str(e))
        self._status_msg(f"Save failed: {e}", level="error")
    def _set_save_enabled(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        for name in ("_save_btn", "_saveas_btn"):
            btn = getattr(self, name, None)
            if btn is not None:
                try:
                    btn.configure(state=state)
                except Exception:
                    pass
    def _on_generate_menu(self, choice: str):
        if choice == "Verilog":
            self._generate_verilog()
        elif choice == "C":
            self._generate_c()
        self._gen_menu.set(self._GEN_MENU_LABEL)
    def _on_export_menu(self, choice: str):
        if choice == "Draw.io":
            self._export_drawio()
        elif choice == "Schemdraw":
            self._export_schemdraw()
        self._export_menu.set(self._EXPORT_MENU_LABEL)
    def _generate_verilog(self):
        self._write_export("verilog", ".v", [("Verilog", "*.v")])
    def _generate_c(self):
        self._write_export("c", ".c", [("C source", "*.c")])
    def _write_export(self, kind: str, ext: str, filetypes, *, require_rails: bool = False):
        """選路徑 → 經 pipeline 寫檔 → 回報。validate 由 pipeline 把關，是唯一且繞不過的閘。"""
        cfg = self._collect_config()
        if require_rails and not cfg.rails:
            self._status_msg("No nodes. Add rails first.", level="warn")
            return
        path = filedialog.asksaveasfilename(defaultextension=ext, filetypes=filetypes)
        if not path:
            return
        try:
            result = run_export(cfg, kind, path)
        except Exception as e:
            logger.exception("Export %s failed", kind)
            messagebox.showerror("Error", str(e))
            self._status_msg(f"Export {kind} failed: {e}", level="error")
            return
        self._render_export_result(result)
    def _render_export_result(self, result) -> None:
        if not result.ok:
            messagebox.showerror("Validation Failed", "\n".join(result.errors))
            self._status_msg(result.summary, level="error")
            return
        self._status_msg(result.summary, level="success")
    def _run_schemdraw_export(
        self, cfg: PowerSeqConfig, export_opts: TimingExportOptions
    ) -> None:
        path = filedialog.asksaveasfilename(
            defaultextension=".svg",
            filetypes=[
                ("SVG", "*.svg"),
                ("PNG", "*.png"),
                ("PDF", "*.pdf"),
                ("All", "*"),
            ],
        )
        if not path:
            return
        try:
            result = run_export(cfg, "schemdraw", path, opts=export_opts)
        except ImportError as e:
            messagebox.showerror("Schemdraw Missing", str(e))
            self._status_msg("Schemdraw export failed: package not installed", level="error")
            return
        except Exception as e:
            logger.exception("Schemdraw export failed")
            messagebox.showerror("Error", str(e))
            self._status_msg(f"Schemdraw export failed: {e}", level="error")
            return
        self._render_export_result(result)
    def _export_schemdraw(self):
        cfg = self._collect_config()
        if not cfg.rails:
            self._status_msg("No nodes. Add rails first.", level="warn")
            return
        opts = self._schemdraw_preview_options(cfg)
        if not opts.include_rails:
            messagebox.showwarning(
                "Schemdraw Export",
                "No nodes selected. Open Preview → Schemdraw and press Nodes… to choose lanes.",
            )
            self._status_msg("Schemdraw export cancelled: no nodes selected", level="warn")
            return
        self._run_schemdraw_export(cfg, opts)
    def _export_drawio(self):
        self._write_export(
            "drawio", ".xml", [("Draw.io XML", "*.xml"), ("All", "*.*")],
            require_rails=True,
        )
