# -*- coding: utf-8 -*-
"""主窗口：侧边栏 + 三个页面 + 底部日志。"""

from __future__ import annotations

import os
from typing import List, Optional

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

import ilife798_store as store
import ilife798_reports as reports
from ilife798_gui_pages import AccountsPage, BatchPage, SettingsPage
from ilife798_gui_theme import PALETTE, mono_font
from ilife798_gui_widgets import LogView, ghost_button, nav_button


def guess_source() -> str:
    """默认账号源：账号库 → 老 extra.json → App 备份。"""
    candidates = [
        store.DEFAULT_ACCOUNT_FILE,
        os.path.join(os.path.dirname(store.DEFAULT_ACCOUNT_FILE) or "C:/ilife798", "extra.json"),
        os.path.join(os.path.dirname(store.DEFAULT_ACCOUNT_FILE) or "C:/ilife798", "backup.json"),
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path.replace("\\", "/")
    return candidates[0].replace("\\", "/")


class MainWindow(QMainWindow):
    def __init__(self, source: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.settings = QSettings("ilife798", "gui")
        self.source = source or str(self.settings.value("source", "", str)) or guess_source()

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

        self.splitter = QSplitter(Qt.Vertical)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(1)

        self.stack = QStackedWidget()
        self.batch_page = BatchPage(self.source)
        self.accounts_page = AccountsPage(self.source)
        self.settings_page = SettingsPage(self.source)
        for page in (self.batch_page, self.accounts_page, self.settings_page):
            self.stack.addWidget(page)
            page.sig_log.connect(self.log)
        self.batch_page.sig_status.connect(self.set_status)
        self.accounts_page.sig_status.connect(self.set_status)
        self.settings_page.sig_source_changed.connect(self.on_source_changed)
        self.splitter.addWidget(self.stack)

        self.log_view = LogView()
        log_wrap = QWidget()
        log_layout = QVBoxLayout(log_wrap)
        log_layout.setContentsMargins(18, 10, 18, 12)
        log_layout.setSpacing(8)
        log_header = QHBoxLayout()
        log_header.setSpacing(8)
        log_title = QLabel("日志")
        log_title.setObjectName("CardTitle")
        log_header.addWidget(log_title)
        log_header.addStretch(1)
        clear_button = ghost_button("清空")
        clear_button.clicked.connect(self.log_view.clear_log)
        log_header.addWidget(clear_button)
        save_button = ghost_button("导出")
        save_button.clicked.connect(self.export_log)
        log_header.addWidget(save_button)
        log_layout.addLayout(log_header)
        log_layout.addWidget(self.log_view, 1)
        self.splitter.addWidget(log_wrap)
        self.splitter.setSizes([620, 200])

        right_layout.addWidget(self.splitter, 1)
        row.addWidget(right, 1)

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
        self.log_view.append(text, level)

    def set_status(self, text: str) -> None:
        self.status_label.setText(text)

    def update_source_label(self) -> None:
        self.source_label.setText("账号源：%s" % self.source)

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
        if worker is not None and worker.isRunning():
            worker.request_stop()
            worker.wait(3000)
        self.settings.setValue("source", self.source)
        super().closeEvent(event)


def build_window(source: str = "") -> MainWindow:
    """给测试/脚本用：建窗口但不进事件循环。"""
    return MainWindow(source)
