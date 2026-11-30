# -*- coding: utf-8 -*-
"""主窗口：侧边栏两页（账号 / Actions）+ 单独呼出的日志窗。

这个程序不跑批，所以没有跑批页与设置页；账号文件就是唯一数据源。
"""

from __future__ import annotations

import os
import sys
from typing import List, Optional

from PySide6.QtCore import QSettings, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

import ilife798_store as store
from ilife798_gui_actions import ActionsPage
from ilife798_gui_pages import AccountsPage
from ilife798_gui_widgets import LogView, LogWindow, nav_button


def program_dir() -> str:
    """程序自己所在的目录：打包后是 exe 所在目录，源码运行是 src 目录。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def guess_source() -> str:
    """默认账号库：程序同目录 / 上两级 → 当前目录 → C:/ilife798/accounts.json。"""
    names = ("accounts.json", "account.json")
    dirs: List[str] = []
    base = program_dir()
    for _ in range(3):
        if base and base not in dirs:
            dirs.append(base)
        parent = os.path.dirname(base)
        if parent == base:
            break
        base = parent
    dirs.append(os.getcwd())
    for folder in dirs:
        for name in names:
            path = os.path.join(folder, name)
            if os.path.isfile(path):
                return path.replace("\\", "/")
    return store.DEFAULT_ACCOUNT_FILE.replace("\\", "/")


class MainWindow(QMainWindow):
    def __init__(self, source: str = "", parent: Optional[QWidget] = None,
                 settings: Optional[QSettings] = None) -> None:
        super().__init__(parent)
        self.settings = settings or QSettings("ilife798", "actions-manager")
        saved = str(self.settings.value("accounts_source", "", str) or "").strip()
        if saved and not os.path.isfile(saved.split(",")[0].strip()):
            saved = ""
        self.source = source or saved or guess_source()

        self.setWindowTitle("ilife798tools-actions-manager")
        self.resize(1200, 800)
        self.setMinimumSize(960, 640)

        central = QWidget()
        self.setCentralWidget(central)
        row = QHBoxLayout(central)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self.build_sidebar())

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)

        self.stack = QStackedWidget()
        self.accounts_page = AccountsPage(self.source, settings=self.settings)
        self.actions_page = ActionsPage(auto_refresh=False)
        for page in (self.accounts_page, self.actions_page):
            self.stack.addWidget(page)
            page.sig_log.connect(self.log)
            page.sig_status.connect(self.set_status)
        self.accounts_page.sig_open_actions.connect(lambda: self.switch_page(1))
        right_layout.addWidget(self.stack, 1)
        row.addWidget(right, 1)

        self.log_window = LogWindow(self)
        self.log_window.export_button.clicked.connect(self.export_log)
        self.log_window.pin_check.stateChanged.connect(lambda _s: self.log_window.apply_pin())
        self.log_view: LogView = self.log_window.view

        self.source_label = QLabel()
        self.source_label.setObjectName("CardHint")
        self.status_label = QLabel("就绪")
        self.status_label.setObjectName("CardHint")
        bar = self.statusBar()
        bar.addWidget(self.source_label, 1)
        bar.addPermanentWidget(self.status_label)
        self.update_source_label()

        self.nav_buttons[0].setChecked(True)
        self.switch_page(0)
        self.restore_log_geometry()
        self.log("界面就绪 · 账号库 %s" % self.source, "accent")
        self.log("本程序不含跑批：只做账号管理与 GitHub Actions 管理", "info")
        self.accounts_page.reload()

    # ------------------------------------------------------------ 侧边栏

    def build_sidebar(self) -> QFrame:
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(210)
        box = QVBoxLayout(sidebar)
        box.setContentsMargins(0, 0, 0, 12)
        box.setSpacing(2)

        brand = QLabel("ILife798")
        brand.setObjectName("Brand")
        box.addWidget(brand)
        sub = QLabel("账号 · Actions")
        sub.setObjectName("BrandSub")
        box.addWidget(sub)

        self.nav_buttons: List = []
        for index, text in enumerate(("账号", "Actions")):
            button = nav_button("  %s" % text)
            button.clicked.connect(lambda _checked=False, i=index: self.switch_page(i))
            box.addWidget(button)
            self.nav_buttons.append(button)

        box.addStretch(1)

        self.log_button = nav_button("  日志")
        self.log_button.setCheckable(False)
        self.log_button.clicked.connect(self.toggle_log)
        box.addWidget(self.log_button)

        data_button = nav_button("  打开数据目录")
        data_button.setCheckable(False)
        data_button.clicked.connect(self.open_data_dir)
        box.addWidget(data_button)

        hint = QLabel("命令行仍可用：run.bat")
        hint.setObjectName("BrandSub")
        box.addWidget(hint)
        return sidebar

    # ------------------------------------------------------------ 动作

    def switch_page(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        for position, button in enumerate(self.nav_buttons):
            button.setChecked(position == index)
        if index == 0:
            self.accounts_page.reload()
        # Actions 页不自动刷：那一刷要调 gh（会联网），用户点「刷新状态」才动

    def log(self, text: str, level: str = "info") -> None:
        self.log_window.append(text, level)
        self.update_log_button()

    def toggle_log(self) -> None:
        if self.log_window.isVisible():
            self.log_window.hide()
        else:
            self.log_window.show_window()
        self.update_log_button()

    def update_log_button(self) -> None:
        if not hasattr(self, "log_button"):
            return
        unread = self.log_window.unread
        self.log_button.setText("  日志%s" % (("（%d）" % unread) if unread else ""))

    def restore_log_geometry(self) -> None:
        geometry = self.settings.value("log_geometry")
        if geometry:
            try:
                self.log_window.restoreGeometry(geometry)
            except Exception:
                pass

    def save_log_geometry(self) -> None:
        try:
            self.settings.setValue("log_geometry", self.log_window.saveGeometry())
        except Exception:
            pass

    def set_status(self, text: str) -> None:
        self.status_label.setText(text)

    def update_source_label(self) -> None:
        self.source_label.setText("账号库：%s" % self.source)

    def open_data_dir(self) -> None:
        path = os.path.dirname(store.DEFAULT_ACCOUNT_FILE) or "C:/ilife798"
        if path != os.path.dirname(store.DEFAULT_ACCOUNT_FILE):
            path = os.path.dirname(store.DEFAULT_ACCOUNT_FILE)
        try:
            os.makedirs(path, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        except Exception as exc:
            self.log("打开目录失败：%s" % exc, "err")

    def export_log(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        target = os.path.join(os.path.dirname(store.DEFAULT_ACCOUNT_FILE) or ".", "actions-manager-log.txt")
        path, _ = QFileDialog.getSaveFileName(self, "导出日志", target, "文本 (*.txt)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(self.log_view.toPlainText())
            self.log("日志已导出：%s" % path, "ok")
        except Exception as exc:
            self.log("导出失败：%s" % exc, "err")

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        self.save_log_geometry()
        self.log_window.hide()
        self.settings.setValue("accounts_source", self.source)
        super().closeEvent(event)
