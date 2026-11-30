# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：one-folder，窗口程序，排除用不到的 Qt 模块。

用法（在 ilife798tools-actions-manager/ 目录下）：
    python -m PyInstaller --clean --noconfirm ilife798_actions_manager.spec

产物：dist/ILife798ActionsManager/ILife798ActionsManager.exe（双击即用，不需要装 Python / PySide6）。
"""

import os

HERE = os.path.abspath(os.path.dirname(SPEC))  # noqa: F821 - PyInstaller 注入
SRC = os.path.join(HERE, "src")

block_cipher = None

# 这些 Qt 模块本项目用不到，剔掉能省三四十 MB
EXCLUDES = [
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtQuick",
    "PySide6.QtQuick3D",
    "PySide6.QtQml",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtBluetooth",
    "PySide6.QtNfc",
    "PySide6.QtPositioning",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtSql",
    "PySide6.QtTest",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "tkinter",
    "unittest",
    "pydoc",
]

a = Analysis(
    [os.path.join(SRC, "ilife798_gui.py")],
    pathex=[SRC],
    binaries=[],
    datas=[],  # 账号库在 C:/ilife798，不打进包
    hiddenimports=[
        "ilife798_api",
        "ilife798_store",
        "ilife798_quota",
        "ilife798_sync",
        "ilife798_action",
        "ilife798_account_info",
        "ilife798_captcha",
        "ilife798_captcha_gui",
        "ilife798_gui_theme",
        "ilife798_gui_widgets",
        "ilife798_gui_workers",
        "ilife798_gui_dialogs",
        "ilife798_gui_pages",
        "ilife798_gui_actions",
        "ilife798_gui_main",
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=EXCLUDES,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ILife798ActionsManager",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,          # 窗口程序：不弹黑框
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="ILife798ActionsManager",
)
