#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""打一个 releasable 的 zip：ilife798tools-actions-manager-<tag>.zip

结构（解压即用，只需 Python 3.8+；只有图形界面，没有命令行菜单）：
    ilife798tools-actions-manager/
    ├── run.bat           双击 → 图形界面
    ├── requirements.txt  图形界面依赖（PySide6-Essentials）
    ├── README.md
    ├── 使用说明.txt
    └── tools/            ilife798_*.py + accounts.example.json + VERSION

用法：
    python build.py                  # tag 取 VERSION 文件内容（没有就 dev）
    python build.py v2026.12.01-1    # 指定 tag
"""

from __future__ import annotations

import os
import shutil
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
PACKAGE = "ilife798tools-actions-manager"

# CI 的 Windows 控制台默认 cp1252，打印中文会直接抛 UnicodeEncodeError 把打包搞挂；
# 编码不认得就换成 ?，别让一句日志毁掉整个构建。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    except Exception:
        pass
#: 打进包里的模块：只有图形界面（账号管理 + Actions 管理），没有命令行菜单、没有跑批模块
MODULES = (
    # 核心库（纯标准库）：GUI 与 Actions 同步共用
    "ilife798_api.py",
    "ilife798_store.py",
    "ilife798_quota.py",
    "ilife798_sync.py",
    "ilife798_action.py",
    "ilife798_account_info.py",
    "ilife798_captcha.py",
    # 图形界面（需要 PySide6；exe 包已经把它打进去了）
    "ilife798_gui.py",
    "ilife798_gui_main.py",
    "ilife798_gui_actions.py",
    "ilife798_gui_pages.py",
    "ilife798_gui_dialogs.py",
    "ilife798_gui_workers.py",
    "ilife798_gui_theme.py",
    "ilife798_gui_widgets.py",
)
EXTRAS = ("accounts.example.json",)


def read_version() -> str:
    path = os.path.join(HERE, "VERSION")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            text = handle.read().strip()
        return text or "dev"
    except OSError:
        return "dev"


def build(tag: str, out_dir: str = "") -> str:
    src = os.path.join(HERE, "src")
    missing = [name for name in MODULES + EXTRAS if not os.path.exists(os.path.join(src, name))]
    if missing:
        raise SystemExit("缺文件：%s" % ", ".join(missing))
    out_dir = out_dir or HERE
    target = os.path.join(out_dir, "%s-%s.zip" % (PACKAGE, tag))
    staging = os.path.join(out_dir, "build", PACKAGE)
    if os.path.isdir(staging):
        shutil.rmtree(staging)
    os.makedirs(os.path.join(staging, "tools"))
    for name in ("run.bat", "README.md", "使用说明.txt", "requirements.txt"):
        source = os.path.join(HERE, name)
        if os.path.exists(source):
            shutil.copyfile(source, os.path.join(staging, name))
    for name in MODULES + EXTRAS:
        shutil.copyfile(os.path.join(src, name), os.path.join(staging, "tools", name))
    with open(os.path.join(staging, "tools", "VERSION"), "w", encoding="utf-8") as handle:
        handle.write(tag + "\n")
    if os.path.exists(target):
        os.remove(target)
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for base, _dirs, files in os.walk(staging):
            for name in sorted(files):
                full = os.path.join(base, name)
                archive.write(full, os.path.relpath(full, os.path.dirname(staging)))
    return target


def main(argv=None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    tag = raw[0] if raw else read_version()
    target = build(tag)
    print("已生成：%s（%d 字节）" % (target, os.path.getsize(target)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
