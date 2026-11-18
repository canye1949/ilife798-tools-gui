# -*- coding: utf-8 -*-
"""验证码小窗：把 PNG 放大显示在自带窗口里，输完回车就关，不再借系统图片查看器。

为什么不用 os.startfile：查看器窗口大、抢焦点、看完还要手动关，输码得来回切。
这里开一个只有一个图 + 一个输入框的小窗：标题栏写着通道名，图放大 3 倍（120×40 → 360×120），
回车提交、Esc 取消、「换一张」重新拉码，提交后窗口自己销毁。

tkinter 不在（Linux 精简版没装 python3-tk、或者纯 SSH 无显示）时返回 None，
调用方退回终端字符画（ilife798_captcha.render），流程不中断。
"""

from __future__ import annotations

import base64
import sys
from typing import Callable, Dict, Optional

try:  # Linux 精简版可能没装 python3-tk，别让 import 直接炸掉
    import tkinter as tk
except Exception:  # pragma: no cover - 取决于运行环境
    tk = None  # type: ignore[assignment]

DEFAULT_ZOOM = 3
BG = "#1e1e1e"
FG = "#e6e6e6"
ACCENT = "#4ea1ff"


def available() -> bool:
    """tkinter 能不能开窗：导入 + 真建一个隐藏窗口试一下。"""
    if tk is None:
        return False
    try:
        probe = tk.Tk()
        probe.withdraw()
        probe.destroy()
        return True
    except Exception:
        return False


def _center(window: "tk.Tk", width: int, height: int) -> None:
    window.update_idletasks()
    screen_w = window.winfo_screenwidth()
    screen_h = window.winfo_screenheight()
    x = max(0, (screen_w - width) // 2)
    y = max(0, int((screen_h - height) * 0.32))
    window.geometry("%dx%d+%d+%d" % (width, height, x, y))


def _photo(png: bytes, zoom: int) -> "tk.PhotoImage":
    image = tk.PhotoImage(data=base64.b64encode(png).decode("ascii"))
    if zoom > 1:
        image = image.zoom(zoom, zoom)
    return image


class _Dialog:
    """一个窗口的通用骨架：图 + 输入框 + 按钮 + 回车/Esc。"""

    def __init__(self, title: str, hint: str, timeout: int = 300) -> None:
        self.result: Optional[str] = None
        self.cancelled = False
        self.window = tk.Tk()
        self.window.title(title)
        self.window.configure(bg=BG)
        self.window.attributes("-topmost", True)
        try:
            self.window.resizable(False, False)
        except Exception:
            pass
        self.hint_var = tk.StringVar(value=hint)
        self.entry_var = tk.StringVar()
        self._timeout = max(10, int(timeout))
        self._timer_id: Optional[str] = None

    def _tick(self) -> None:
        if self._timeout <= 0:
            self.cancelled = True
            self.close()
            return
        self._timeout -= 1
        self._timer_id = self.window.after(1000, self._tick)

    def close(self) -> None:
        if self._timer_id:
            try:
                self.window.after_cancel(self._timer_id)
            except Exception:
                pass
            self._timer_id = None
        try:
            self.window.destroy()
        except Exception:
            pass

    def _submit(self, _event=None) -> None:
        self.result = self.entry_var.get().strip()
        self.close()

    def _cancel(self, _event=None) -> None:
        self.cancelled = True
        self.result = None
        self.close()


def ask_captcha(
    png: bytes,
    key: str = "",
    label: str = "图形验证码",
    zoom: int = DEFAULT_ZOOM,
    refresh: Optional[Callable[[], Optional[Dict[str, object]]]] = None,
    timeout: int = 300,
    auto_close_ms: int = 0,
) -> Optional[Dict[str, object]]:
    """弹窗收图形码。

    返回 {"code": str, "key": str, "png": bytes}；用户取消 / 超时 / 开不了窗返回 None。
    refresh 是个回调，返回 {"png": bytes, "key": str} 或 None，点「换一张」时调用。
    """
    try:
        dialog = _Dialog("%s — ILife798" % label, "看图输入验证码，回车提交（Esc 取消）", timeout)
    except Exception:
        return None

    state = {"png": png, "key": key}
    window = dialog.window
    try:
        header = tk.Label(window, text=label, bg=BG, fg=ACCENT,
                          font=("Microsoft YaHei UI", 12, "bold"))
        header.pack(padx=14, pady=(12, 6))

        image_label = tk.Label(window, bg=BG, bd=0)
        image_label.pack(padx=14, pady=6)

        def paint() -> None:
            try:
                photo = _photo(state["png"], zoom)
            except Exception:
                photo = None
            if photo is None:
                image_label.configure(text="图片解不开，按「取消」后用终端模式查看", fg="#ff8080")
                return
            image_label.configure(image=photo)
            image_label.image = photo  # 防 GC

        paint()

        key_var = tk.StringVar(value="captcha-key=%s" % (state["key"][:16] or "-"))
        tk.Label(window, textvariable=key_var, bg=BG, fg="#7a7a7a", font=("Consolas", 8)).pack()

        entry = tk.Entry(window, textvariable=dialog.entry_var, justify="center",
                         font=("Consolas", 20, "bold"), width=10,
                         bg="#2b2b2b", fg=FG, insertbackground=ACCENT,
                         relief="flat", highlightthickness=2,
                         highlightbackground="#3a3a3a", highlightcolor=ACCENT)
        entry.pack(padx=14, pady=(6, 4), ipady=4)
        entry.focus_set()

        tk.Label(window, textvariable=dialog.hint_var, bg=BG, fg="#8a8a8a",
                 font=("Microsoft YaHei UI", 9)).pack(pady=(0, 8))

        bar = tk.Frame(window, bg=BG)
        bar.pack(padx=14, pady=(0, 14), fill="x")

        def make(text: str, command, primary: bool = False) -> "tk.Button":
            return tk.Button(bar, text=text, command=command,
                              font=("Microsoft YaHei UI", 10),
                              bg=ACCENT if primary else "#2b2b2b",
                              fg="#101010" if primary else FG,
                              activebackground="#6ab4ff" if primary else "#3a3a3a",
                              activeforeground="#101010" if primary else FG,
                              relief="flat", bd=0, padx=14, pady=6, cursor="hand2")

        ok_button = make("确定", dialog._submit, True)
        ok_button.pack(side="right")

        if refresh is not None:
            def do_refresh() -> None:
                result = refresh()
                if not result or "png" not in result:
                    dialog.hint_var.set("换一张失败，再用这张试试")
                    return
                state["png"] = result["png"]
                state["key"] = str(result.get("key") or "")
                key_var.set("captcha-key=%s" % (state["key"][:16] or "-"))
                dialog.entry_var.set("")
                dialog.hint_var.set("已换一张，重新看字输入")
                paint()
                entry.focus_set()

            make("换一张", do_refresh).pack(side="left")

        make("取消", dialog._cancel).pack(side="right", padx=(0, 8))

        window.bind("<Return>", dialog._submit)
        window.bind("<KP_Enter>", dialog._submit)
        window.bind("<Escape>", dialog._cancel)
        window.protocol("WM_DELETE_WINDOW", dialog._cancel)

        window.update_idletasks()
        _center(window, max(320, window.winfo_width() + 24), max(220, window.winfo_height() + 24))
        dialog._tick()
        if auto_close_ms > 0:
            window.after(auto_close_ms, dialog._cancel)
        window.mainloop()
    except Exception:
        dialog.close()
        return None

    code = (dialog.result or "").strip()
    if not code:
        return None
    return {"code": code, "key": state["key"], "png": state["png"]}


def ask_text(
    label: str = "短信验证码",
    hint: str = "输入手机收到的验证码，回车提交（Esc 取消）",
    timeout: int = 300,
    auto_close_ms: int = 0,
) -> Optional[str]:
    """同一个风格的纯文本输入窗（短信码用），取消返回 None。"""
    try:
        dialog = _Dialog("%s — ILife798" % label, hint, timeout)
    except Exception:
        return None
    window = dialog.window
    try:
        tk.Label(window, text=label, bg=BG, fg=ACCENT,
                 font=("Microsoft YaHei UI", 12, "bold")).pack(padx=14, pady=(14, 8))
        entry = tk.Entry(window, textvariable=dialog.entry_var, justify="center",
                         font=("Consolas", 20, "bold"), width=12,
                         bg="#2b2b2b", fg=FG, insertbackground=ACCENT,
                         relief="flat", highlightthickness=2,
                         highlightbackground="#3a3a3a", highlightcolor=ACCENT)
        entry.pack(padx=14, pady=(0, 6), ipady=4)
        entry.focus_set()
        tk.Label(window, textvariable=dialog.hint_var, bg=BG, fg="#8a8a8a",
                 font=("Microsoft YaHei UI", 9)).pack(pady=(0, 8))

        bar = tk.Frame(window, bg=BG)
        bar.pack(padx=14, pady=(0, 14), fill="x")
        tk.Button(bar, text="确定", command=dialog._submit,
                  font=("Microsoft YaHei UI", 10), bg=ACCENT, fg="#101010",
                  relief="flat", bd=0, padx=14, pady=6, cursor="hand2").pack(side="right")
        tk.Button(bar, text="取消", command=dialog._cancel,
                  font=("Microsoft YaHei UI", 10), bg="#2b2b2b", fg=FG,
                  relief="flat", bd=0, padx=14, pady=6, cursor="hand2").pack(side="right", padx=(0, 8))

        window.bind("<Return>", dialog._submit)
        window.bind("<KP_Enter>", dialog._submit)
        window.bind("<Escape>", dialog._cancel)
        window.protocol("WM_DELETE_WINDOW", dialog._cancel)

        window.update_idletasks()
        _center(window, max(320, window.winfo_width() + 24), max(200, window.winfo_height() + 24))
        dialog._tick()
        if auto_close_ms > 0:
            window.after(auto_close_ms, dialog._cancel)
        window.mainloop()
    except Exception:
        dialog.close()
        return None

    code = (dialog.result or "").strip()
    return code or None


def main(argv: Optional[list] = None) -> int:
    """自测：python ilife798_captcha_gui.py <png> 直接弹窗看图。"""
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print("用法：python ilife798_captcha_gui.py <验证码.png>")
        return 2
    with open(args[0], "rb") as handle:
        png = handle.read()
    if not available():
        print("这台机器开不了窗口（没有 tkinter 或没有显示），改用终端：python ilife798_captcha.py %s" % args[0])
        return 1
    result = ask_captcha(png, label="验证码预览")
    print("输入的是：%s" % (result["code"] if result else "（取消）"))
    return 0 if result else 1


if __name__ == "__main__":
    sys.exit(main())
