# -*- coding: utf-8 -*-
"""主窗口：侧边栏 + 三个页面；日志单独呼出一个窗口（底部不再常驻占高度）。"""

from __future__ import annotations

import os
import sys
from typing import List, Optional

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtCore import QUrl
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
import ilife798_reports as reports
from ilife798_gui_pages import AccountsPage, BatchPage, SettingsPage
from ilife798_gui_workers import worker_running
from ilife798_gui_theme import PALETTE, mono_font
from ilife798_gui_widgets import LogView, LogWindow, ghost_button, nav_button


def program_dir() -> str:
    """程序自己所在的目录：打包后是 exe 所在目录，源码运行是 src 目录。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    here = os.path.dirname(os.path.abspath(__file__))
    # 源码放在 app/ 下时，账号文件通常在 app 的上一级（安装目录根）
    return here


def sibling_source() -> str:
    """只在「程序同目录」找账号文件——exe 旁边放 accounts.json 就优先用它。"""
    base = program_dir()
    for name in ("accounts.json", "account.json"):
        path = os.path.join(base, name)
        if os.path.isfile(path):
            return path.replace("\\", "/")
    return ""


def guess_source() -> str:
    """默认账号源，按「离程序最近的优先」找。

    1. 程序同目录的 accounts.json / account.json（放进 exe 旁边就会被读到）
    2. 程序的上一级、上两级目录（安装布局：根/exe/ILife798/ILife798.exe → 根/accounts.json）
    3. 当前工作目录
    4. C:/ilife798/accounts.json（老默认）
    5. 老 extra.json、App 备份 backup.json
    """
    names = ("accounts.json", "account.json")
    dirs: list = []
    base = program_dir()
    for _ in range(3):                      # 自己 → 上一级 → 上两级
        if base and base not in dirs:
            dirs.append(base)
        parent = os.path.dirname(base)
        if parent == base:
            break
        base = parent
    dirs.append(os.getcwd())

    for folder in dirs:
        if not folder:
            continue
        for name in names:
            path = os.path.join(folder, name)
            if os.path.isfile(path):
                return path.replace("\\", "/")

    default_dir = os.path.dirname(store.DEFAULT_ACCOUNT_FILE) or "C:/ilife798"
    for path in (store.DEFAULT_ACCOUNT_FILE,
                 os.path.join(default_dir, "extra.json"),
                 os.path.join(default_dir, "backup.json")):
        if os.path.isfile(path):
            return path.replace("\\", "/")
    return store.DEFAULT_ACCOUNT_FILE.replace("\\", "/")


class MainWindow(QMainWindow):
    def __init__(self, source: str = "", parent: Optional[QWidget] = None,
                 settings: Optional[QSettings] = None) -> None:
        super().__init__(parent)
        self.settings = settings or QSettings("ilife798", "gui")
        # 优先级：命令行 --source > 程序同目录的 accounts.json > 上次记住的源（文件还在才用）> 自动探测
        saved = str(self.settings.value("source", "", str) or "").strip()
        if saved and not os.path.isfile(saved):
            saved = ""          # 记住的源已经没了（删了/挪了），别拿它当默认
        self.source = source or sibling_source() or saved or guess_source()

        self.setWindowTitle("ILife798 · 积分任务控制台")
        self.resize(1240, 820)
        self.setMinimumSize(980, 660)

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
        self.batch_page = BatchPage(self.source)
        self.accounts_page = AccountsPage(self.remembered_accounts_source(), settings=self.settings)
        self.settings_page = SettingsPage(self.source)
        for page in (self.batch_page, self.accounts_page, self.settings_page):
            self.stack.addWidget(page)
            page.sig_log.connect(self.log)
        self.batch_page.sig_status.connect(self.set_status)
        self.accounts_page.sig_status.connect(self.set_status)
        self.settings_page.sig_source_changed.connect(self.on_source_changed)
        # 页面吃满整个右侧：以前下面常驻一块日志，跑批表格被压到只剩几行
        right_layout.addWidget(self.stack, 1)
        row.addWidget(right, 1)

        # 日志单独一个窗：不点开就不占版面，需要时一键呼出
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
        self.log("界面就绪 · 账号源 %s" % self.source, "accent")
        self.log("提醒：登录/删除/改配额只作用于直接打开的那个账号文件", "info")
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
        sub = QLabel("积分任务 · 多账号")
        sub.setObjectName("BrandSub")
        box.addWidget(sub)

        self.nav_buttons: List = []
        for index, text in enumerate(("跑批", "账号", "设置")):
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

        report_button = nav_button("  打开报告目录")
        report_button.setCheckable(False)
        report_button.clicked.connect(self.open_report_dir)
        box.addWidget(report_button)

        version = QLabel("CLI 与 Actions 仍可独立使用")
        version.setObjectName("BrandSub")
        box.addWidget(version)
        return sidebar

    # ------------------------------------------------------------ 动作

    def switch_page(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        for position, button in enumerate(self.nav_buttons):
            button.setChecked(position == index)
        if index == 1:
            self.accounts_page.reload()

    def log(self, text: str, level: str = "info") -> None:
        self.log_window.append(text, level)
        self.update_log_button()

    def toggle_log(self) -> None:
        """一键呼出/收起日志窗（收起只是隐藏，内容留着）。"""
        if self.log_window.isVisible():
            self.log_window.hide()
        else:
            self.log_window.show_window()
        self.update_log_button()

    def update_log_button(self) -> None:
        if not hasattr(self, "log_button"):
            return
        unread = self.log_window.unread
        self.log_button.setText("  日志%s" % ("（%d）" % unread if unread else ""))

    def restore_log_geometry(self) -> None:
        """记住日志窗上次的位置/大小，别每次都开在屏幕正中。"""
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
        self.source_label.setText("账号源：%s" % self.source)

    def remembered_accounts_source(self) -> str:
        """账号页上次选的账号文件（只管查积分/账号管理）；文件不在了就退回默认源。"""
        raw = str(self.settings.value("accounts_source", "", str) or "").strip()
        if not raw:
            return self.source
        paths = [part.strip().strip('"') for part in raw.replace(";", ",").split(",") if part.strip()]
        if paths and all(os.path.isfile(path) for path in paths):
            return raw
        return self.source

    def on_source_changed(self, source: str) -> None:
        self.source = source or self.source
        self.batch_page.set_source(self.source)
        self.accounts_page.set_source(self.source)
        self.update_source_label()

    def open_data_dir(self) -> None:
        path = os.path.dirname(store.DEFAULT_ACCOUNT_FILE) or "C:/ilife798"
        self._open(path)

    def open_report_dir(self) -> None:
        self._open(reports.resolve_dir())

    def _open(self, path: str) -> None:
        try:
            os.makedirs(path, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        except Exception as exc:
            self.log("打开目录失败：%s" % exc, "err")

    def export_log(self) -> None:
        from PySide6.QtWidgets import QFileDialog
        target = os.path.join(reports.resolve_dir(), "gui-log.txt")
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
        worker = self.batch_page.worker
        # worker_running 会吃掉「C++ 对象已销毁」的 RuntimeError，关窗不会因此炸掉
        if worker_running(worker):
            worker.request_stop()
            worker.wait(3000)
        self.save_log_geometry()
        self.log_window.hide()
        self.settings.setValue("source", self.source)
        super().closeEvent(event)


def build_window(source: str = "") -> MainWindow:
    """给测试/脚本用：建窗口但不进事件循环。"""
    return MainWindow(source)
