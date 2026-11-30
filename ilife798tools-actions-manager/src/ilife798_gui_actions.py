# -*- coding: utf-8 -*-
"""Actions 页：本地账号库 / 本地镜像 / 线上 secret 三边对数 + 同步 + 镜像增删 + 触发查积分。

和命令行里 ilife798_actions.py 的 actions 子命令是同一套实现（ilife798_action），
gh 调用全部丢进 ActionsWorker（QThread），界面不冻；日志逐行进 LogView。
这里**没有**触发跑批：跑批功能在这个程序里已经去掉了。
"""

from __future__ import annotations

import json
import os
from typing import Dict, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

import ilife798_action as action
from ilife798_gui_theme import PALETTE
from ilife798_gui_widgets import Card, LogView, PageHeader, ghost_button, primary_button
from ilife798_gui_workers import ActionsWorker


class ActionsPage(QWidget):
    """Actions 管理页（不是对话框：常驻一页，切过去就能看状态）。"""

    sig_log = Signal(str, str)
    sig_status = Signal(str)

    def __init__(self, parent: Optional[QWidget] = None, auto_refresh: bool = True) -> None:
        super().__init__(parent)
        self.worker: Optional[ActionsWorker] = None
        self.last_points: Optional[Dict[str, object]] = None

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 18)
        root.setSpacing(14)

        header = PageHeader("Actions", "secret 只写不读：线上名单以本地镜像 action-accounts.json 为准")
        self.refresh_button = ghost_button("刷新状态")
        self.refresh_button.clicked.connect(self.refresh)
        header.add_action(self.refresh_button)
        self.sync_button = primary_button("同步并上传")
        self.sync_button.clicked.connect(self.sync_now)
        header.add_action(self.sync_button)
        self.points_button = ghost_button("触发查积分")
        self.points_button.clicked.connect(self.run_points)
        header.add_action(self.points_button)
        root.addWidget(header)

        card = Card(hint="同步 = 本地账号库并进镜像 → 上传成仓库 secret；查积分是只读查询，不发任何写请求")
        root.addWidget(card, 1)

        self.local_label = QLabel("本地：-")
        self.mirror_label = QLabel("镜像：-")
        self.remote_label = QLabel("线上：-")
        self.diff_label = QLabel("差异：-")
        for line in (self.local_label, self.mirror_label, self.remote_label, self.diff_label):
            line.setTextInteractionFlags(Qt.TextSelectableByMouse)
            line.setWordWrap(True)
            card.add(line)

        mirror_row = QHBoxLayout()
        mirror_row.setSpacing(8)
        mirror_row.addWidget(QLabel("镜像增删"))
        self.selector_edit = QLineEdit()
        self.selector_edit.setPlaceholderText("uid / 名字 / 手机号")
        self.selector_edit.setClearButtonEnabled(True)
        mirror_row.addWidget(self.selector_edit, 1)
        self.add_button = ghost_button("加进镜像")
        self.add_button.setToolTip("把本地这个号并进镜像（不自动上传；要生效再点「同步并上传」）")
        self.add_button.clicked.connect(self.add_mirror)
        mirror_row.addWidget(self.add_button)
        self.remove_button = ghost_button("移出镜像")
        self.remove_button.setToolTip("从镜像里删掉这个号（下次同步就不带它了）")
        self.remove_button.clicked.connect(self.remove_mirror)
        mirror_row.addWidget(self.remove_button)
        self.last_button = ghost_button("看最近结果")
        self.last_button.clicked.connect(self.show_last_points)
        mirror_row.addWidget(self.last_button)
        card.add_layout(mirror_row)

        self.hint_label = QLabel("")
        self.hint_label.setObjectName("CardHint")
        card.add(self.hint_label)

        self.log = LogView()
        self.log.setPlaceholderText("刷新 / 同步 / 查积分的输出都会出现在这里")
        card.add(self.log, 1)

        if auto_refresh:
            self.refresh()

    # ---------------------------------------------------------------- 展示

    def append_log(self, text: str, level: str = "info") -> None:
        self.log.append(str(text), level)
        self.sig_log.emit(str(text), level)

    def apply_status(self, info: Optional[Dict[str, object]]) -> None:
        """把 action.status() 的结果摊到四行标签上（纯展示，方便离屏测试）。"""
        if not info or not info.get("ok", True):
            self.local_label.setText("本地：读取失败（原因见日志）")
            self.mirror_label.setText("镜像：-")
            self.remote_label.setText("线上：-")
            self.diff_label.setText("差异：-")
            return
        self.local_label.setText("本地：%s（%d 条）" % (info.get("local_path"), info.get("local_count") or 0))
        self.mirror_label.setText("镜像：%s（%d 条）" % (info.get("mirror_path"), info.get("mirror_count") or 0))
        self.remote_label.setText("线上：%s · 更新时间 %s" % (
            "已配置" if info.get("remote_exists") else "没配", info.get("remote_updated_at") or "-"))
        self.diff_label.setText("差异：待加入 %d · 待更新 %d · 镜像独有 %d" % (
            len(info.get("added") or []), len(info.get("changed") or []), len(info.get("removed") or [])))

    def set_running(self, running: bool) -> None:
        for widget in (self.refresh_button, self.sync_button, self.points_button,
                       self.add_button, self.remove_button, self.last_button):
            widget.setEnabled(not running)

    # ---------------------------------------------------------------- 动作

    def refresh(self) -> None:
        self._start("status")

    def sync_now(self) -> None:
        self._start("sync")

    def run_points(self) -> None:
        self._start("points", names="", workers=3, wait=True, timeout_s=1800, poll_s=10)

    def add_mirror(self) -> None:
        selector = self.selector_edit.text().strip()
        if not selector:
            selector, ok = QInputDialog.getText(self, "加进镜像", "uid / 名字 / 手机号：")
            if not ok or not selector.strip():
                return
            selector = selector.strip()
        self._start("add", selector=selector)

    def remove_mirror(self) -> None:
        selector = self.selector_edit.text().strip()
        if not selector:
            selector, ok = QInputDialog.getText(self, "移出镜像", "uid / 名字 / 手机号：")
            if not ok or not selector.strip():
                return
            selector = selector.strip()
        self._start("remove", selector=selector)

    def show_last_points(self) -> None:
        """看最近一次下载到本地的 points.json（目录名就是 run id）。"""
        root = action.points_dir()
        if not os.path.isdir(root):
            self.append_log("还没有本地结果；先点「触发查积分」", "warn")
            return
        runs = sorted([name for name in os.listdir(root) if name.isdigit()], key=int, reverse=True)
        if not runs:
            self.append_log("还没有本地结果；先点「触发查积分」", "warn")
            return
        path = os.path.join(root, runs[0], action.POINTS_FILE)
        if not os.path.exists(path):
            self.append_log("最近一次（run %s）没留下 %s" % (runs[0], action.POINTS_FILE), "warn")
            return
        try:
            with open(path, encoding="utf-8") as handle:
                payload = json.load(handle)
        except Exception as exc:
            self.append_log("读不了 %s：%s" % (path, exc), "err")
            return
        lines = action.format_points(payload)
        if lines:
            self.log.append_block(lines, "fg")
        self.append_log("来源：%s" % path, "dim")

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt 约定
        """关窗时等 gh 任务收个尾：结果本来就写盘，但别让 QThread 被析构时炸掉进程。"""
        worker = self.worker
        if worker is not None and worker.isRunning():
            for signal in (worker.sig_log, worker.sig_done):
                try:
                    signal.disconnect()
                except Exception:
                    pass
            worker.wait(3000)
        super().closeEvent(event)

    def _start(self, kind: str, **kwargs) -> None:
        if self.worker is not None and self.worker.isRunning():
            self.append_log("还有任务在跑，等它结束再点", "warn")
            return
        self.worker = ActionsWorker(kind, **kwargs)
        self.worker.sig_log.connect(self.append_log)
        self.worker.sig_done.connect(self._done)
        self.set_running(True)
        self.hint_label.setText({
            "status": "读取中…",
            "sync": "同步中…",
            "points": "已触发，等 Actions 跑完（可能几分钟）",
            "add": "加进镜像…",
            "remove": "移出镜像…",
        }.get(kind, ""))
        if kind == "sync":
            self.append_log("开始同步：本地 → 镜像 → secret", "accent")
        self.worker.start()

    def _done(self, kind: str, result) -> None:
        self.set_running(False)
        self.hint_label.setText("")
        result = result or {}
        if kind == "status":
            self.apply_status(result)
            if result.get("ok"):
                self.append_log("状态已刷新", "ok")
            else:
                self.append_log("状态读取失败：%s" % (result.get("error") or "-"), "err")
        elif kind == "sync":
            if result.get("ok"):
                self.append_log("已上传：镜像 %s 条（新增 %s · 更新 %s）" % (
                    result.get("total"), result.get("added"), result.get("changed")), "ok")
                self.refresh()
            else:
                self.append_log("同步失败：%s" % (result.get("error") or "-"), "err")
        elif kind in ("add", "remove"):
            if result.get("ok"):
                self.append_log("镜像已更新（现 %s 条）" % result.get("total"), "ok")
                self.refresh()
            else:
                self.append_log("操作失败：%s" % (result.get("error") or "-"), "err")
        elif kind == "points":
            if not result.get("ok"):
                self.append_log("查积分失败：%s" % (result.get("error") or "-"), "err")
                return
            payload = result.get("payload")
            self.last_points = payload if isinstance(payload, dict) else None
            lines = action.format_points(self.last_points)
            if lines:
                self.log.append_block(lines, "fg")
            if result.get("path"):
                self.append_log("结果文件：%s" % result["path"], "dim")
