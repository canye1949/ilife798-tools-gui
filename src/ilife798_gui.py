#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ILife798 · PySide6 图形界面入口。

用法：
    python ilife798_gui.py                       # 自动找账号源
    python ilife798_gui.py --source C:/ilife798/accounts.json

界面只是壳：登录、跑批、到账核验、账号读写全部复用 ilife798_*.py，
命令行和 GitHub Actions 的用法一点没变。
"""

from __future__ import annotations

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="ILife798 图形界面（PySide6）")
    parser.add_argument("--source", default="", help="账号源，多个用逗号分隔，认 accounts.json 与 backup.json")
    parser.add_argument("--no-color", action="store_true", help="保留参数兼容（GUI 恒为深色主题）")
    args, _unknown = parser.parse_known_args(list(sys.argv[1:] if argv is None else argv))

    try:
        from PySide6.QtWidgets import QApplication
    except Exception as exc:
        print("缺少 PySide6：%s" % exc)
        print("安装：pip install -r requirements.txt")
        print("不装也能用命令行：python ilife798_launch.py")
        return 2

    from ilife798_gui_theme import apply_theme
    from ilife798_gui_main import MainWindow

    app = QApplication(sys.argv[:1])
    app.setApplicationName("ILife798")
    app.setOrganizationName("ilife798")
    apply_theme(app)

    window = MainWindow(args.source)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
