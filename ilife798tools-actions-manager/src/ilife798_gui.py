#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ilife798tools-actions-manager · PySide6 图形界面入口。

用法：
    python ilife798_gui.py                                   # 自动找账号库
    python ilife798_gui.py --source C:/ilife798/accounts.json
    python ilife798_gui.py --smoke shot.png                  # 自检：离屏建窗、截图、退出（CI 用）

界面只是壳：账号读写、登录、查积分、Actions 同步全部复用 ilife798_*.py；
本程序只有图形界面（run.bat / ILife798ActionsManager.exe），没有命令行菜单。
"""

from __future__ import annotations

import argparse
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
if getattr(sys, "frozen", False):
    # PyInstaller 里 PySide6/lib/fonts 是空的，Qt 会画成豆腐块；指回系统字体目录
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", "C:/Windows"), "Fonts"))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def _safe_streams() -> None:
    """windowed 打包（console=False）下 stdout/stderr 是 None，print 会炸；给它们黑洞。"""
    class _Sink:
        encoding = "utf-8"

        def write(self, _text: str) -> int:
            return 0

        def flush(self) -> None:
            return None

        def isatty(self) -> bool:
            return False

    for name in ("stdout", "stderr"):
        if getattr(sys, name, None) is None:
            setattr(sys, name, _Sink())


def _write_failure(stage: str) -> None:
    """打包版没有控制台：启动失败写到 C:/ilife798/actions-manager-error.log。"""
    try:
        folder = os.path.dirname(os.environ.get("ILIFE798_ACCOUNT_FILE", "C:/ilife798/accounts.json"))
    except Exception:
        folder = "C:/ilife798"
    try:
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "actions-manager-error.log")
        with open(path, "a", encoding="utf-8") as handle:
            import time
            handle.write("\n===== %s %s =====\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), stage))
            handle.write(traceback.format_exc())
            handle.write("python: %s\nfrozen: %s\n" % (sys.version, getattr(sys, "frozen", False)))
    except Exception:
        pass


def run_smoke(target: str, source: str) -> int:
    """离屏建窗 + 两页截图 + 校验表格行数，结果写进 target 旁边的 .txt。

    用途：打包后的 exe 自证能跑（CI 里也用它，不必开桌面）。
    """
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    lines = []
    code = 0
    try:
        from PySide6.QtWidgets import QApplication
        from PySide6 import __version__ as pyside_version
        from PySide6.QtCore import qVersion

        from ilife798_gui_theme import apply_theme
        from ilife798_gui_main import MainWindow

        app = QApplication([])
        apply_theme(app)
        window = MainWindow(source)
        window.resize(1280, 860)
        window.show()
        for _ in range(3):
            app.processEvents()
        lines.append("pyside=%s qt=%s python=%s" % (pyside_version, qVersion(), sys.version.split()[0]))
        lines.append("pages=%d nav=%d accounts=%d" % (
            window.stack.count(), len(window.nav_buttons), window.accounts_page.table.rowCount()))
        base, _ext = os.path.splitext(target)
        for index, name in enumerate(("accounts", "actions")):
            window.switch_page(index)
            for _ in range(2):
                app.processEvents()
            path = "%s-%s.png" % (base, name)
            window.grab().save(path)
            lines.append("shot=%s" % path)
        window.close()
        app.processEvents()
        lines.append("status=OK")
    except Exception:
        lines.append("status=FAIL")
        lines.append(traceback.format_exc())
        code = 1
    parent = os.path.dirname(os.path.abspath(target))
    if parent and not os.path.isdir(parent):
        try:
            os.makedirs(parent, exist_ok=True)
        except Exception:
            pass
    try:
        with open(target + ".txt", "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    except Exception:
        pass
    return code


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="ilife798tools-actions-manager 图形界面（PySide6）")
    parser.add_argument("--source", default="", help="账号库路径（默认 C:/ilife798/accounts.json）")
    parser.add_argument("--smoke", default="", help="自检：离屏建窗、截图到该路径、打印结果并退出")
    args, _unknown = parser.parse_known_args(list(sys.argv[1:] if argv is None else argv))

    _safe_streams()

    if args.smoke:
        return run_smoke(args.smoke, args.source)

    try:
        from PySide6.QtWidgets import QApplication
    except Exception:
        _write_failure("import PySide6")
        message = ("缺少 PySide6。\n\n安装：pip install -r requirements.txt\n"
                   "（本版本只提供图形界面，没有命令行菜单可退）")
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, message, "ilife798tools-actions-manager", 0x10)
        except Exception:
            pass
        return 2

    try:
        from ilife798_gui_theme import apply_theme
        from ilife798_gui_main import MainWindow

        app = QApplication(sys.argv[:1])
        app.setApplicationName("ilife798tools-actions-manager")
        app.setOrganizationName("ilife798")
        apply_theme(app)
        window = MainWindow(args.source)
        window.show()
        return app.exec()
    except Exception:
        _write_failure("startup")
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(
                0,
                "启动失败，详情见 C:/ilife798/actions-manager-error.log",
                "ilife798tools-actions-manager",
                0x10,
            )
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    sys.exit(main())
