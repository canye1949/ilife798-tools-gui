# -*- coding: utf-8 -*-
"""账号页：清单 + 配额 + 登录 / 删除 / 改通道 + 联网查积分。

页面只负责「摆控件 + 接信号」，业务一律走 ilife798_gui_workers 里的 Worker。
这个程序不跑批，所以没有跑批页和设置页。
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QSettings, Qt, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

import ilife798_store as store
from ilife798_gui_theme import PALETTE, mono_font
from ilife798_gui_widgets import (
    Card,
    PageHeader,
    set_cell,
    StatTile,
    danger_button,
    fill_table,
    ghost_button,
    make_table,
    primary_button,
    selected_row,
)
from ilife798_gui_workers import (
    InfoWorker,
    load_accounts_from,
    resolve_secrets,
    worker_running,
)

HERE = os.path.dirname(os.path.abspath(__file__))


def _fmt(value: object, suffix: str = "") -> str:
    """None 显示成 -，其余原样加后缀。"""
    if value is None or value == "":
        return "-"
    return "%s%s" % (value, suffix)


def _mask_phone(phone: str) -> str:
    """列表里的手机号打码成 138****0001：认得出是哪个号就够，不把整串印在屏幕上。"""
    phone = str(phone or "")
    return phone[:3] + "****" + phone[-4:] if len(phone) > 7 else phone




class AccountsPage(QWidget):
    """账号页：清单 + 联网积分 + 登录 / 删除 / 改配额。"""

    sig_log = Signal(str, str)
    sig_status = Signal(str)
    sig_open_actions = Signal()

    HEADERS = ["#", "账号", "uid", "通道", "手机", "到期", "可用积分", "钱包", "备注"]

    def __init__(self, source: str = "", parent: Optional[QWidget] = None,
                 settings: Optional[QSettings] = None) -> None:
        super().__init__(parent)
        # 账号页自己记「查积分用哪个账号文件」，和 Actions 那边互不影响
        self.settings = settings or QSettings("ilife798", "gui")
        self.source = source
        self.accounts: List[Dict[str, object]] = []
        self.raw_entries: Dict[str, Dict[str, object]] = {}
        self.paths: List[str] = []
        self.info_results: List[Dict[str, object]] = []
        self.info_worker: Optional[InfoWorker] = None

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 18)
        root.setSpacing(14)

        header = PageHeader("账号", "清单、配额、积分都在这里；登录/删除/改配额都作用于下面这个文件")
        self.refresh_button = ghost_button("刷新清单")
        self.refresh_button.clicked.connect(self.reload)
        header.add_action(self.refresh_button)
        self.info_button = primary_button("联网查积分")
        self.info_button.clicked.connect(self.fetch_info)
        header.add_action(self.info_button)
        root.addWidget(header)

        # 查积分用哪份 accounts.json：本页独立一份，选完不影响别处
        source_row = QHBoxLayout()
        source_row.setSpacing(8)
        source_row.addWidget(QLabel("账号文件"))
        self.source_edit = QLineEdit(source)
        self.source_edit.setPlaceholderText("C:/ilife798/accounts.json（可逗号分隔多个，也认 backup.json）")
        self.source_edit.setToolTip("只影响本页：清单 / 查积分 / 登录 / 改配额 / 改通道")
        self.source_edit.editingFinished.connect(self.apply_source_edit)
        source_row.addWidget(self.source_edit, 1)
        self.pick_button = ghost_button("选择…")
        self.pick_button.setToolTip("选另一份 accounts.json 来看 / 查积分，别处不动")
        self.pick_button.clicked.connect(self.pick_source)
        source_row.addWidget(self.pick_button)
        root.addLayout(source_row)

        stats = QHBoxLayout()
        stats.setSpacing(10)
        self.tile_total = StatTile("账号总数", "0")
        self.tile_dual = StatTile("双通道", "0", "accent")
        self.tile_points = StatTile("可用积分合计", "-", "ok")
        self.tile_quota = StatTile("即将到期", "0")
        for tile in (self.tile_total, self.tile_dual, self.tile_points, self.tile_quota):
            stats.addWidget(tile)
        stats.addStretch(1)
        root.addLayout(stats)

        # 搜手机号：只过滤下面这张表，不改账号文件；删除/改配额仍落在真实条目上
        search_row = QHBoxLayout()
        search_row.setSpacing(8)
        search_row.addWidget(QLabel("搜手机号"))
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("手机号任意几位都行（1380 / 后 4 位 / 中间几位），也认 uid 和备注")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setToolTip("只过滤下表，不动账号文件；清空即恢复全部；回车定位第一个命中")
        self.search_edit.textChanged.connect(self.on_search_changed)
        self.search_edit.returnPressed.connect(self.locate_first_match)
        search_row.addWidget(self.search_edit, 1)
        self.search_hint = QLabel("")
        self.search_hint.setObjectName("CardHint")
        search_row.addWidget(self.search_hint)
        root.addLayout(search_row)

        card = Card()
        root.addWidget(card, 1)
        self.table = make_table(self.HEADERS, stretch_column=8)
        self.table.itemSelectionChanged.connect(self.on_selection)
        card.add(self.table, 1)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.login_button = primary_button("登录选中账号")
        self.login_button.clicked.connect(self.login_selected)
        actions.addWidget(self.login_button)
        self.login_new_button = ghost_button("登录新账号")
        self.login_new_button.clicked.connect(self.login_new)
        actions.addWidget(self.login_new_button)
        self.quota_button = ghost_button("改配额")
        self.quota_button.clicked.connect(self.edit_quota)
        actions.addWidget(self.quota_button)
        self.channel_button = ghost_button("改通道")
        self.channel_button.clicked.connect(self.edit_channels)
        actions.addWidget(self.channel_button)
        self.copy_button = ghost_button("复制 uid")
        self.copy_button.clicked.connect(self.copy_uid)
        actions.addWidget(self.copy_button)
        actions.addStretch(1)
        self.delete_button = danger_button("删除选中账号")
        self.delete_button.clicked.connect(self.delete_selected)
        actions.addWidget(self.delete_button)
        self.dir_button = ghost_button("打开数据目录")
        self.dir_button.clicked.connect(self.open_data_dir)
        actions.addWidget(self.dir_button)
        self.actions_button = ghost_button("Actions 管理")
        self.actions_button.setToolTip("镜像 / 三边对数 / 同步上传 / 触发查积分（后台线程，界面不冻）")
        self.actions_button.clicked.connect(self.open_actions)
        actions.addWidget(self.actions_button)
        card.add_layout(actions)

    # ------------------------------------------------------------ 数据

    def set_source(self, source: str, remember: bool = True) -> None:
        """本页改用另一个账号文件。remember=True 时记进 QSettings，下次打开还用它。"""
        self.source = source
        self.source_edit.setText(source)
        if remember:
            self.settings.setValue("accounts_source", source)
        self.reload()

    def apply_source_edit(self) -> None:
        """手输路径 + 回车：和点「选择…」等价，路径没变就不重读。"""
        value = self.source_edit.text().strip()
        if value == self.source:
            return
        self.set_source(value)
        self.sig_log.emit("账号页改用：%s" % (value or "(空)"), "accent")

    def pick_source(self) -> None:
        """挑一份 accounts.json 专门用来查积分 / 管账号。"""
        start = os.path.dirname(self.source_edit.text()) or "C:/ilife798"
        path, _ = QFileDialog.getOpenFileName(
            self, "选择账号文件", start, "账号文件 (*.json);;所有文件 (*.*)")
        if not path:
            return
        self.set_source(path.replace("\\", "/"))
        self.sig_log.emit("账号页改用：%s" % self.source, "accent")

    def reload(self) -> None:
        try:
            self.accounts = load_accounts_from(self.source) if self.source else []
        except Exception as exc:
            self.accounts = []
            self.sig_log.emit("读账号失败：%s" % exc, "err")
        self.paths = []
        for part in (self.source or "").replace(";", ",").split(","):
            path = part.strip().strip('"')
            if path and os.path.isfile(path):
                self.paths.append(path)
        self.raw_entries = self._read_raw_entries()
        self.info_results = []
        self.render()

    def _read_raw_entries(self) -> Dict[str, Dict[str, object]]:
        """直接读账号文件的原始条目：load_accounts 只保留 uid/token，配额字段会丢。"""
        entries: Dict[str, Dict[str, object]] = {}
        import ilife798_quota as quota
        for path in self.paths:
            try:
                data = quota.load_json(path)      # 正被原子替换时会瞬时被拒，重试几次
            except Exception:
                continue
            items = data if isinstance(data, list) else (data.get('accounts') or [])
            for item in items:
                if isinstance(item, dict) and item.get('uid'):
                    entries[str(item['uid'])] = item
        return entries

    def render(self) -> None:
        rows: List[List[str]] = []
        colors: List[List[Optional[str]]] = []
        tooltips: List[str] = []
        # 只画命中的号；index 仍是 self.accounts 里的原始位置，查积分结果按它对齐
        for index, account in self.visible_accounts():
            uid = str(account.get("uid") or "")
            phone = _mask_phone(self._phone_of(account))
            channels = "+".join(
                name for name, key in (("App", "app_token"), ("小程序", "mini_token")) if account.get(key)
            ) or "无"
            import ilife798_quota as quota
            raw = self.raw_entries.get(uid) or account
            days = quota.days_left(raw)
            dead = quota.is_dead(raw)
            info = self.info_results[index] if index < len(self.info_results) else {}
            available = info.get("available")
            wallet = info.get("wallet_total")
            note = str(info.get("error") or "")
            if not note and info.get("points_missing"):
                note = "未开通积分"
            elif not note and info.get("points_source") == "mission-lst":
                note = "积分取自任务列表"
            available_text = "未开通" if info.get("points_missing") else _fmt(available)
            rows.append([
                str(index + 1),
                store.label_of(account),
                (uid[:10] + "…") if len(uid) > 10 else (uid or "-"),
                channels,
                phone or "-",
                _fmt(days, " 天") if days is not None else "不过期",
                available_text,
                _fmt(wallet),
                note,
            ])
            row_colors: List[Optional[str]] = [None] * len(rows[-1])
            if dead:
                row_colors = ["err"] * len(rows[-1])
            elif days is not None and days <= 3:
                row_colors[5] = "warn"
            if available is not None and not dead:
                row_colors[6] = "ok"
            colors.append(row_colors)
            tooltips.append("uid=%s" % uid)
        fill_table(self.table, rows, colors, tooltips)
        self.update_search_hint(len(rows))
        dual = sum(1 for a in self.accounts if a.get("app_token") and a.get("mini_token"))
        near = 0
        import ilife798_quota as quota2
        for account in self.accounts:
            uid = str(account.get("uid") or "")
            raw = self.raw_entries.get(uid) or account
            days = quota2.days_left(raw)
            if days is not None and days <= 3:
                near += 1
        total_points = sum(int(r.get("available") or 0) for r in self.info_results if r.get("available"))
        self.tile_total.set_value(str(len(self.accounts)))
        self.tile_dual.set_value(str(dual), "accent")
        self.tile_points.set_value(str(total_points) if self.info_results else "-", "ok")
        self.tile_quota.set_value(str(near), "ok" if near == 0 else "normal")
        if self.search_text():
            self.sig_status.emit("账号 %d 个 · 筛出 %d 个" % (len(self.accounts), len(rows)))
        else:
            self.sig_status.emit("账号 %d 个" % len(self.accounts))

    # ------------------------------------------------------------ 搜手机号

    def search_text(self) -> str:
        return self.search_edit.text().strip()

    def _phone_of(self, account: Dict[str, object]) -> str:
        """手机号优先取账号文件的原始条目：load_accounts 只留 uid/token，别的字段会丢。"""
        uid = str(account.get("uid") or "")
        raw = self.raw_entries.get(uid) or account
        return str(raw.get("phone") or account.get("phone") or "")

    def match_account(self, account: Dict[str, object]) -> bool:
        """搜索词里的数字按「包含」匹配手机号（1380 / 后 4 位 / 中间几位都行）；
        带字母等非数字时同时认 uid 与备注（备注就是 name 列）。"""
        query = self.search_text()
        if not query:
            return True
        digits = "".join(ch for ch in query if ch.isdigit())
        phone_digits = "".join(ch for ch in self._phone_of(account) if ch.isdigit())
        if digits and digits in phone_digits:
            return True
        needle = query.lower()
        uid = str(account.get("uid") or "").lower()
        return needle in uid or needle in str(store.label_of(account)).lower()

    def visible_accounts(self) -> List[Tuple[int, Dict[str, object]]]:
        """(原始下标, 账号)。表格行号 → 账号一律走这里，筛选后行号已经不等于列表下标。"""
        return [(index, account) for index, account in enumerate(self.accounts)
                if self.match_account(account)]

    def on_search_changed(self, _text: str = "") -> None:
        """搜索词一变就重画。先清选择：行号会变，留着旧选择会指到另一个号上。"""
        self.table.clearSelection()
        self.render()
        self.on_selection()

    def locate_first_match(self) -> None:
        """回车：选中第一个命中的行并滚到可见处，省得自己找。"""
        if self.table.rowCount() == 0:
            self.sig_log.emit("没有匹配「%s」的账号" % self.search_text(), "warn")
            return
        self.table.selectRow(0)
        self.table.scrollToItem(self.table.item(0, 0))
        account = self.current_account()
        if account is not None:
            self.sig_log.emit("找到 %s（手机 %s）" % (
                store.label_of(account), _mask_phone(self._phone_of(account)) or "-"), "ok")

    def update_search_hint(self, matched: int) -> None:
        if not self.search_text():
            self.search_hint.setText("")
            return
        if matched:
            self.search_hint.setText("匹配 %d / 共 %d" % (matched, len(self.accounts)))
        else:
            self.search_hint.setText("没有匹配（共 %d 个账号）" % len(self.accounts))

    # ------------------------------------------------------------ 联网查积分

    def fetch_info(self) -> None:
        if not self.accounts:
            self.sig_log.emit("没有账号可查", "err")
            return
        if worker_running(self.info_worker):
            return
        self.info_worker = None
        self.info_button.setEnabled(False)
        self.sig_log.emit("联网查询 %d 个账号的积分与钱包…" % len(self.accounts), "accent")
        worker = InfoWorker(self.accounts, workers=3, parent=self)
        worker.sig_log.connect(self.sig_log)
        worker.sig_done.connect(self.on_info)
        worker.finished.connect(worker.deleteLater)
        self.info_worker = worker
        worker.start()

    def on_info(self, results, error: str) -> None:
        self.info_button.setEnabled(True)
        if error:
            self.sig_log.emit("查询失败：%s" % error, "err")
            return
        self.info_results = list(results or [])
        self.render()
        ok_count = sum(1 for r in self.info_results if r.get("available") is not None)
        self.sig_log.emit("查询完成：%d/%d 个账号拿到可用积分" % (ok_count, len(self.info_results)), "ok")

    # ------------------------------------------------------------ 选中操作

    def current_account(self) -> Optional[Dict[str, object]]:
        row = selected_row(self.table)
        visible = self.visible_accounts()      # 选中的是「表里第几行」，不是账号列表下标
        if 0 <= row < len(visible):
            return visible[row][1]
        return None

    def on_selection(self) -> None:
        has = self.current_account() is not None
        for button in (self.login_button, self.quota_button, self.channel_button,
                       self.copy_button, self.delete_button):
            button.setEnabled(has)

    def target_path(self) -> str:
        """写操作落到第一个可写的普通数组文件；没有就用默认账号库。"""
        for path in self.paths:
            try:
                import ilife798_quota as quota
                if quota.is_plain_array_file(path):
                    return path
            except Exception:
                continue
        return store.DEFAULT_ACCOUNT_FILE

    def login_selected(self) -> None:
        """登录账号：通道由对话框里的下拉决定（App / 小程序 / 两个都要）。"""
        from ilife798_gui_dialogs import LoginDialog
        account = self.current_account()
        phone = str((account or {}).get("phone") or "")
        # 默认选中该号已有 token 的通道；两个通道都有就默认「两个都要」的前半段
        is_mini = bool((account or {}).get("mini_token")) and not bool((account or {}).get("app_token"))
        dialog = LoginDialog(self.target_path(), is_mini=is_mini, phone=phone,
                             allow_channel=True, parent=self)
        if dialog.exec():
            payload = dialog.payload
            self.sig_log.emit("登录成功：uid=%s，已写入账号库" % payload.get("uid"), "ok")
            self.reload()

    def login_new(self) -> None:
        """不选账号，直接开登录窗（通道同样可选，含「两个都要」）。"""
        from ilife798_gui_dialogs import LoginDialog
        dialog = LoginDialog(self.target_path(), is_mini=False, phone="",
                             allow_channel=True, parent=self)
        if dialog.exec():
            payload = dialog.payload
            self.sig_log.emit("登录成功：uid=%s，已写入账号库" % payload.get("uid"), "ok")
            self.reload()

    def edit_quota(self) -> None:
        from ilife798_gui_dialogs import QuotaDialog
        account = self.current_account()
        if account is None:
            return
        path = self.target_path()
        dialog = QuotaDialog(path, account, parent=self)
        if dialog.exec():
            self.sig_log.emit("配额已更新：%s" % store.label_of(account), "ok")
            self.reload()

    def edit_channels(self) -> None:
        """改通道：App / 小程序 各自补 token 或单独删掉一条。"""
        from ilife798_gui_dialogs import ChannelDialog
        account = self.current_account()
        if account is None:
            return
        path = self.target_path()
        uid = str(account.get("uid") or "")
        entry = dict(self.raw_entries.get(uid) or account)
        dialog = ChannelDialog(path, entry, parent=self)
        if dialog.exec():
            added = "、".join(store.channel_label(k) for k in getattr(dialog, "result_added", {}))
            cleared = "、".join(store.channel_label(k) for k in getattr(dialog, "result_cleared", []))
            parts = []
            if added:
                parts.append("补上 %s" % added)
            if cleared:
                parts.append("删掉 %s" % cleared)
            self.sig_log.emit("%s：%s" % (store.label_of(account), "，".join(parts) or "通道已更新"), "ok")
            self.reload()

    def copy_uid(self) -> None:
        account = self.current_account()
        if account is None:
            return
        from PySide6.QtWidgets import QApplication
        QApplication.clipboard().setText(str(account.get("uid") or ""))
        self.sig_log.emit("已复制 uid：%s" % account.get("uid"), "info")

    def open_actions(self) -> None:
        """切到 Actions 页（镜像 / 三边对数 / 同步上传 / 触发查积分）。

        Actions 单独占一页：gh 调用在 ActionsWorker（QThread）里跑，界面不冻。
        """
        self.sig_open_actions.emit()

    def delete_selected(self) -> None:
        account = self.current_account()
        if account is None:
            return
        label = store.label_of(account)
        confirm = QMessageBox.question(
            self, "删除账号",
            "确定删除 %s？\n\n它的 app_token / mini_token 会一起消失，旧文件会留 .bak。" % label,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if confirm != QMessageBox.Yes:
            return
        path = self.target_path()
        try:
            result = store.delete_entries(path, str(account.get("uid") or ""))
        except Exception as exc:
            self.sig_log.emit("删除失败：%s" % exc, "err")
            return
        if result.get("removed"):
            self.sig_log.emit("已删除 %s（剩 %s 条）" % (label, result.get("kept")), "warn")
        else:
            self.sig_log.emit("没删到 %s" % label, "err")
        self.reload()

    def open_data_dir(self) -> None:
        path = os.path.dirname(store.DEFAULT_ACCOUNT_FILE) or "C:/ilife798"
        try:
            os.makedirs(path, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        except Exception as exc:
            self.sig_log.emit("打开目录失败：%s" % exc, "err")


