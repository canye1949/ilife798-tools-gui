# -*- coding: utf-8 -*-
"""零依赖深色 GUI 样板：只用 tkinter + ttk，自己搓主题，不装任何 pip 包。

跑法：python samples/gui_dark_ttk.py [验证码.png]
"""

from __future__ import annotations

import sys
import tkinter as tk
from tkinter import ttk

BG = "#1b1b1f"
CARD = "#242429"
CARD_HI = "#2d2d33"
BORDER = "#3a3a42"
FG = "#e8e8ea"
FG_DIM = "#9a9aa2"
ACCENT = "#5aa9ff"
ACCENT_DARK = "#3d8ce0"
OK = "#4cc38a"
ERR = "#f2707a"

FONT_UI = ("Microsoft YaHei UI", 10)
FONT_TITLE = ("Microsoft YaHei UI", 13, "bold")
FONT_MONO = ("Cascadia Mono", 9)
FONT_INPUT = ("Cascadia Mono", 18, "bold")


def apply_theme(root):
    """ttk 默认皮肤换深色扁平：clam 才允许改这些颜色属性。"""
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:
        pass
    root.configure(bg=BG)
    style.configure(".", background=BG, foreground=FG, font=FONT_UI, borderwidth=0)
    style.configure("TFrame", background=BG)
    style.configure("TLabel", background=BG, foreground=FG)
    style.configure("Primary.TButton", background=ACCENT, foreground="#0b1219",
                    borderwidth=0, padding=(16, 8), font=("Microsoft YaHei UI", 10, "bold"))
    style.map("Primary.TButton",
              background=[("active", "#79bbff"), ("pressed", ACCENT_DARK)])
    style.configure("Ghost.TButton", background=CARD_HI, foreground=FG,
                    borderwidth=0, padding=(14, 8), font=FONT_UI)
    style.map("Ghost.TButton", background=[("active", "#3a3a42"), ("pressed", "#33333a")])


class Chip(tk.Label):
    """次要信息小标签（captcha-key、通道名）。"""

    def __init__(self, master, text="", **kw):
        kw.setdefault("bg", "#26262c")
        kw.setdefault("fg", FG_DIM)
        kw.setdefault("font", FONT_MONO)
        kw.setdefault("padx", 8)
        kw.setdefault("pady", 2)
        super().__init__(master, text=text, **kw)


class FlatEntry(tk.Frame):
    """输入框 + 1px 描边 + 聚焦变蓝。"""

    def __init__(self, master, width=6, **kw):
        super().__init__(master, bg=BORDER, padx=1, pady=1, **kw)
        self.var = tk.StringVar()
        self.entry = tk.Entry(self, textvariable=self.var, width=width, justify="center",
                              font=FONT_INPUT, bg="#17171a", fg=FG, insertbackground=ACCENT,
                              relief="flat", bd=0, highlightthickness=0)
        self.entry.pack(fill="x", ipady=6, padx=1, pady=1)
        self.entry.bind("<FocusIn>", lambda _e: self.configure(bg=ACCENT))
        self.entry.bind("<FocusOut>", lambda _e: self.configure(bg=BORDER))

    def get(self):
        return self.var.get().strip()

    def focus(self):
        self.entry.focus_set()


class CaptchaCard(tk.Frame):
    """卡片：标题 + 图 + 输入 + 按钮组。"""

    def __init__(self, master, png_path="", on_submit=None, on_refresh=None):
        super().__init__(master, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        self.on_submit = on_submit
        self.on_refresh = on_refresh
        self._photo = None

        head = tk.Frame(self, bg=CARD)
        head.pack(fill="x", padx=18, pady=(16, 6))
        tk.Label(head, text="图形验证码", bg=CARD, fg=FG, font=FONT_TITLE).pack(side="left")
        self.status = tk.Label(head, text="", bg=CARD, fg=OK, font=("Microsoft YaHei UI", 9))
        self.status.pack(side="right")

        self.image = tk.Label(self, bg="#17171a", bd=0)
        self.image.pack(padx=18, pady=(4, 8), fill="x")
        if png_path:
            self.load(png_path)

        row = tk.Frame(self, bg=CARD)
        row.pack(fill="x", padx=18)
        self.chip = Chip(row, text="captcha-key = -")
        self.chip.pack(side="left")

        self.entry = FlatEntry(self, width=6)
        self.entry.pack(padx=18, pady=(10, 4), fill="x")

        tk.Label(self, text="回车提交 · Esc 取消", bg=CARD, fg=FG_DIM,
                 font=("Microsoft YaHei UI", 9)).pack(pady=(0, 10))

        bar = tk.Frame(self, bg=CARD)
        bar.pack(fill="x", padx=18, pady=(0, 16))
        ttk.Button(bar, text="换一张", style="Ghost.TButton", command=self._refresh).pack(side="left")
        ttk.Button(bar, text="确定", style="Primary.TButton", command=self._submit).pack(side="right")
        ttk.Button(bar, text="取消", style="Ghost.TButton", command=self._cancel).pack(side="right", padx=(0, 8))

        self.bind_all("<Return>", lambda _e: self._submit())
        self.bind_all("<Escape>", lambda _e: self._cancel())

    def load(self, path, key=""):
        try:
            self._photo = tk.PhotoImage(file=path)
            if self._photo.width() < 240:
                self._photo = self._photo.zoom(2, 2)
            self.image.configure(image=self._photo)
            self.status.configure(text="已就绪", fg=OK)
        except Exception:
            self.status.configure(text="图片加载失败", fg=ERR)
            return False
        if key:
            self.chip.configure(text="captcha-key = %s" % key[:16])
        return True

    def _submit(self):
        code = self.entry.get()
        if not code:
            self.status.configure(text="先看图输入", fg=ERR)
            return
        self.status.configure(text="已提交：%s" % code, fg=OK)
        if self.on_submit:
            self.on_submit(code)

    def _cancel(self):
        self.status.configure(text="已取消", fg=FG_DIM)

    def _refresh(self):
        if self.on_refresh:
            self.on_refresh()


def build_ui(png_path="", on_submit=None):
    """建窗口，返回 (root, card)。"""
    root = tk.Tk()
    root.title("ILife798 · 登录")
    apply_theme(root)
    wrap = ttk.Frame(root)
    wrap.pack(padx=22, pady=20)
    ttk.Label(wrap, text="ILife798", style="TLabel",
              font=("Microsoft YaHei UI", 16, "bold")).pack(anchor="w")
    ttk.Label(wrap, text="手机号验证码登录 · token 直接写进 accounts.json",
              style="TLabel", foreground=FG_DIM).pack(anchor="w", pady=(2, 14))
    card = CaptchaCard(wrap, png_path=png_path, on_submit=on_submit)
    card.pack(fill="x")
    ttk.Label(wrap, text="纯 tkinter/ttk，无第三方依赖", style="TLabel",
              foreground=FG_DIM).pack(anchor="w", pady=(12, 0))
    return root, card


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    root, card = build_ui(args[0] if args else "", on_submit=lambda code: print("提交：%s" % code))
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
