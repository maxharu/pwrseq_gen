import os
import tkinter as tk
from typing import Optional

import customtkinter as ctk

from gui.theme import *

# Tooltip / StatusBar / RecentFiles / HelpDialog — UI 共用元件
# ============================================================

class Tooltip:
    """簡易 hover tooltip：游標停留 delay ms 後彈出 tk.Toplevel 小標籤。"""

    def __init__(self, widget, text: str, delay: int = 500):
        self.widget = widget
        self.text = text
        self.delay = delay
        self._tip: Optional[tk.Toplevel] = None
        self._after_id: Optional[str] = None
        widget.bind("<Enter>", self._on_enter, add="+")
        widget.bind("<Leave>", self._on_leave, add="+")
        widget.bind("<ButtonPress>", self._on_leave, add="+")

    def _on_enter(self, _e=None):
        self._cancel_pending()
        self._after_id = self.widget.after(self.delay, self._show)

    def _on_leave(self, _e=None):
        self._cancel_pending()
        if self._tip is not None:
            try:
                self._tip.destroy()
            except Exception:
                pass
            self._tip = None

    def _cancel_pending(self):
        if self._after_id is not None:
            try:
                self.widget.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None

    def _show(self):
        if not self.widget.winfo_exists():
            return
        x = self.widget.winfo_rootx() + self.widget.winfo_width() // 2
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        tip = tk.Toplevel(self.widget)
        tip.wm_overrideredirect(True)
        tip.wm_geometry(f"+{x}+{y}")
        lbl = tk.Label(
            tip, text=self.text, bg="#1f2937", fg="#f9fafb",
            padx=8, pady=4, font=("", 9), bd=0,
        )
        lbl.pack()
        self._tip = tip


class DragGhost:
    """Drag preview overlay：alpha=0.7 無邊框 Toplevel，跟游標走。

    用法：
        ghost = DragGhost.create(parent, "label text")
        DragGhost.move(ghost, x_root, y_root)
        DragGhost.destroy(ghost)
    """

    @staticmethod
    def create(parent, text: str, bg: str = "#1f6feb") -> Optional[tk.Toplevel]:
        try:
            top = tk.Toplevel(parent)
            top.wm_overrideredirect(True)
            try:
                top.wm_attributes("-alpha", 0.7)
            except tk.TclError:
                pass
            try:
                top.wm_attributes("-topmost", True)
            except tk.TclError:
                pass
            frame = tk.Frame(top, bg=bg, bd=0, padx=8, pady=4)
            frame.pack()
            tk.Label(frame, text=text, bg=bg, fg="#ffffff",
                     font=("", 10, "bold"), bd=0).pack()
            return top
        except Exception:
            return None

    @staticmethod
    def move(ghost: Optional[tk.Toplevel], x_root: int, y_root: int):
        if ghost is None:
            return
        try:
            ghost.geometry(f"+{x_root + 12}+{y_root + 8}")
        except Exception:
            pass

    @staticmethod
    def destroy(ghost: Optional[tk.Toplevel]):
        if ghost is None:
            return
        try:
            ghost.destroy()
        except Exception:
            pass


class StatusBar(ctk.CTkFrame):
    """底部 status bar：左=檔名+dirty / 中=節點統計 / 右=作者+訊息（toast 文字）。"""

    def __init__(self, master, **kwargs):
        super().__init__(master, height=24, fg_color=("gray85", "gray18"),
                         corner_radius=0, **kwargs)
        self.pack_propagate(False)
        self._file_lbl = ctk.CTkLabel(self, text="(unsaved)", font=FONT_HINT, anchor="w")
        self._file_lbl.pack(side="left", padx=(S_MD, S_SM))
        self._stat_lbl = ctk.CTkLabel(self, text="", font=FONT_HINT, anchor="w",
                                       text_color=("gray35", "gray65"))
        self._stat_lbl.pack(side="left", padx=S_SM)
        self._msg_lbl = ctk.CTkLabel(self, text="", font=FONT_HINT, anchor="e",
                                      text_color=("gray35", "gray65"))
        self._msg_lbl.pack(side="right", padx=(S_SM, S_MD))
        self._author_lbl = ctk.CTkLabel(
            self, text=f"Author: {APP_AUTHOR}", font=FONT_HINT, anchor="e",
            text_color=("gray35", "gray65"),
        )
        self._author_lbl.pack(side="right", padx=(S_SM, 0))
        self._progress = ctk.CTkProgressBar(self, width=90, height=10, mode="indeterminate")
        self._msg_after_id: Optional[str] = None

    def set_busy(self, on: bool):
        """存檔等背景工作時顯示不定量進度條。"""
        try:
            if on:
                self._progress.pack(side="right", padx=(S_SM, 0))
                self._progress.start()
            else:
                self._progress.stop()
                self._progress.pack_forget()
        except Exception:
            pass

    def set_file(self, path: Optional[str], dirty: bool):
        if path is None:
            text = "(unsaved)" + (" *" if dirty else "")
        else:
            text = os.path.basename(path) + (" *" if dirty else "")
        self._file_lbl.configure(text=text)

    def set_stats(self, n_total: int, n_output: int, n_input: int):
        self._stat_lbl.configure(text=f"Nodes: {n_total}  (Output: {n_output}, Input: {n_input})")

    def set_message(self, msg: str, level: str = "info", auto_clear_ms: int = 5000):
        color_map = {
            "info":    ("gray25", "#9ca3af"),
            "success": ("#1a7f37", "#3fb950"),
            "warn":    ("#9a6700", "#e3b341"),
            "error":   ("#cf222e", "#ff7b72"),
        }
        self._msg_lbl.configure(text=msg, text_color=color_map.get(level, color_map["info"]))
        if self._msg_after_id is not None:
            try:
                self.after_cancel(self._msg_after_id)
            except Exception:
                pass
            self._msg_after_id = None
        if auto_clear_ms > 0:
            self._msg_after_id = self.after(auto_clear_ms, lambda: self._msg_lbl.configure(text=""))
