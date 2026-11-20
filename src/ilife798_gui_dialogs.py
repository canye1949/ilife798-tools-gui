# -*- coding: utf-8 -*-
"""对话框：登录（图形码 + 短信码）与改配额。

登录流程和 CLI 完全一致：
    拉图形码 → 输图形码 → 发短信 → 输短信码 → 换 token → 写账号库
区别只是每一步都在 Qt 线程里跑，界面不冻；窗口关掉不影响已在跑的请求。
"""

from __future__ import annotations

from typing import Dict, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

import ilife798_quota as quota
import ilife798_store as store
from ilife798_gui_theme import PALETTE
from ilife798_gui_widgets import Card, ghost_button, primary_button
from ilife798_gui_workers import CaptchaWorker, LoginWorker, SmsWorker, save_login


class LoginDialog(QDialog):
    """一个通道的一次完整登录。成功时 self.payload 里带 uid/token/is_mini/phone。"""

    def __init__(self, target_path: str, is_mini: bool = False, phone: str = "",
                 parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.target_path = target_path
        self.is_mini = is_mini
        self.payload: Dict[str, object] = {}
        self._captcha_key = ""
        self._png = b""
        self._worker = None

        channel = "小程序 1,5" if is_mini else "App 1,1"
        self.setWindowTitle("登录 · %s" % channel)
        self.setMinimumWidth(440)
        self.setModal(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(12)

        title = QLabel("手机号登录")
        title.setObjectName("PageTitle")
        root.addWidget(title)
        sub = QLabel("第 1 步输入手机号 → 第 2 步看图输图形码 → 第 3 步输短信码")
        sub.setObjectName("PageSub")
        root.addWidget(sub)

        card = Card()
        root.addWidget(card, 1)

        phone_row = QHBoxLayout()
        phone_row.setSpacing(8)
        phone_row.addWidget(QLabel("手机号"))
        self.phone_edit = QLineEdit(phone)
        self.phone_edit.setPlaceholderText("13800000000")
        self.phone_edit.setMaxLength(11)
        phone_row.addWidget(self.phone_edit, 1)
        card.add_layout(phone_row)

        self.captcha_label = QLabel("点「换一张」拉取图形码")
        self.captcha_label.setAlignment(Qt.AlignCenter)
        self.captcha_label.setMinimumHeight(96)
        self.captcha_label.setStyleSheet(
            "background: #101114; border: 1px solid %s; border-radius: 8px;" % PALETTE["line"]
        )
        card.add(self.captcha_label)

        graph_row = QHBoxLayout()
        graph_row.setSpacing(8)
        self.graph_edit = QLineEdit()
        self.graph_edit.setPlaceholderText("图上那 4 个字符")
        self.graph_edit.setMaxLength(8)
        graph_row.addWidget(self.graph_edit, 1)
        self.refresh_button = ghost_button("换一张")
        self.refresh_button.clicked.connect(self.fetch_captcha)
        graph_row.addWidget(self.refresh_button)
        card.add_layout(graph_row)

        self.send_button = ghost_button("发送短信")
        self.send_button.clicked.connect(self.send_sms)
        card.add(self.send_button)

        sms_row = QHBoxLayout()
        sms_row.setSpacing(8)
        sms_row.addWidget(QLabel("短信码"))
        self.sms_edit = QLineEdit()
        self.sms_edit.setPlaceholderText("手机收到的 6 位数字")
        self.sms_edit.setMaxLength(10)
        sms_row.addWidget(self.sms_edit, 1)
        card.add_layout(sms_row)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        card.add(self.status_label)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = ghost_button("取消")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        self.ok_button = primary_button("登录并写入账号库")
        self.ok_button.clicked.connect(self.submit)
        buttons.addWidget(self.ok_button)
        root.addLayout(buttons)

        self.phone_edit.setFocus()
        self.fetch_captcha()

    # ------------------------------------------------------------ 小工具

    def set_status(self, text: str, tone: str = "dim") -> None:
        color = {"dim": PALETTE["fg_mute"], "ok": PALETTE["ok"],
                 "warn": PALETTE["warn"], "err": PALETTE["err"]}.get(tone, PALETTE["fg_mute"])
        self.status_label.setStyleSheet("color: %s;" % color)
        self.status_label.setText(text)

    def _busy(self, busy: bool, text: str = "") -> None:
        self.ok_button.setEnabled(not busy)
        self.send_button.setEnabled(not busy)
        self.refresh_button.setEnabled(not busy)
        if busy:
            self.set_status(text or "处理中…", "warn")

    # ------------------------------------------------------------ 步骤 1：图形码

    def fetch_captcha(self) -> None:
        self._busy(True, "正在拉取图形码…")
        worker = CaptchaWorker(self)
        worker.sig_done.connect(self._on_captcha)
        worker.finished.connect(worker.deleteLater)
        self._worker = worker
        worker.start()

    def _on_captcha(self, key: str, png: bytes, error: str) -> None:
        self._busy(False)
        if error or not png:
            self.set_status("拉取图形码失败：%s" % (error or "空响应"), "err")
            return
        self._captcha_key = key
        self._png = png
        pixmap = QPixmap()
        pixmap.loadFromData(png)
        if pixmap.isNull():
            self.set_status("图形码解码失败，换一张试试", "err")
            return
        scaled = pixmap.scaled(pixmap.width() * 2, pixmap.height() * 2,
                               Qt.KeepAspectRatio, Qt.FastTransformation)
        self.captcha_label.setPixmap(scaled)
        self.graph_edit.clear()
        self.graph_edit.setFocus()
        self.set_status("图形码就绪（key=%s），照着图输 4 个字符" % key[:12], "dim")

    # ------------------------------------------------------------ 步骤 2：短信

    def send_sms(self) -> None:
        phone = self.phone_edit.text().strip()
        graph = self.graph_edit.text().strip()
        if len(phone) < 6:
            self.set_status("手机号看起来不对", "err")
            return
        if not graph:
            self.set_status("先看图输入图形码", "err")
            return
        if not self._captcha_key:
            self.set_status("还没有图形码，点「换一张」", "err")
            return
        self._busy(True, "正在发送短信…")
        worker = SmsWorker(phone, graph, self._captcha_key, self.is_mini, self)
        worker.sig_done.connect(self._on_sms)
        worker.finished.connect(worker.deleteLater)
        self._worker = worker
        worker.start()

    def _on_sms(self, error: str) -> None:
        self._busy(False)
        if error:
            self.set_status("短信没发出去：%s" % error, "err")
            return
        self.sms_edit.setFocus()
        self.set_status("短信已发送，输入收到的验证码", "ok")

    # ------------------------------------------------------------ 步骤 3：登录

    def submit(self) -> None:
        phone = self.phone_edit.text().strip()
        sms = self.sms_edit.text().strip()
        if len(phone) < 6:
            self.set_status("手机号看起来不对", "err")
            return
        if not sms:
            self.set_status("先输入短信验证码", "err")
            return
        self._busy(True, "正在登录…")
        worker = LoginWorker(phone, sms, self.is_mini, self)
        worker.sig_done.connect(self._on_login)
        worker.finished.connect(worker.deleteLater)
        self._worker = worker
        worker.start()

    def _on_login(self, uid: str, token: str, error: str) -> None:
        if error or not token:
            self._busy(False)
            self.set_status("登录失败：%s" % (error or "空 token"), "err")
            return
        phone = self.phone_edit.text().strip()
        try:
            info = save_login(phone, uid, token, self.is_mini, self.target_path)
        except Exception as exc:
            self._busy(False)
            self.set_status("登录成功但写盘失败：%s" % exc, "err")
            return
        self.payload = {
            "uid": uid,
            "token": token,
            "phone": phone,
            "is_mini": self.is_mini,
            "action": info.get("action"),
            "count": info.get("count"),
        }
        label = {"added": "新增", "merged": "合并", "updated": "覆盖旧 token"}.get(str(info.get("action")), "写入")
        self.set_status("登录成功：uid=%s · %s · 账号库共 %s 条" % (uid, label, info.get("count")), "ok")
        self.accept()


class QuotaDialog(QDialog):
    """改一个账号的配额：数字=可运行次数，日期或 +30d=到期日，空=不限。"""

    def __init__(self, path: str, entry: Dict[str, object], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.path = path
        self.entry = entry
        self.result_runs: Optional[int] = None
        self.result_expires: str = ""
        self.cleared = False

        self.setWindowTitle("修改配额")
        self.setMinimumWidth(420)
        self.setModal(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(12)

        title = QLabel(store.label_of(entry))
        title.setObjectName("PageTitle")
        root.addWidget(title)
        sub = QLabel("当前：%s" % quota.quota_text(entry))
        sub.setObjectName("PageSub")
        root.addWidget(sub)

        card = Card(hint="数字 = 可运行次数（每跑一轮扣 1）；日期（2026-12-31）或 +30d = 到期日；回车 = 次数不限、不过期")
        root.addWidget(card, 1)
        self.edit = QLineEdit("")
        self.edit.setPlaceholderText("例如 5 / 2026-12-31 / +30d")
        card.add(self.edit)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        card.add(self.status)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = ghost_button("取消")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        ok = primary_button("保存")
        ok.clicked.connect(self.submit)
        buttons.addWidget(ok)
        root.addLayout(buttons)

    def submit(self) -> None:
        raw = self.edit.text().strip()
        ok_parse, runs, expires, note = quota.parse_quota(raw)
        if not ok_parse:
            self.status.setStyleSheet("color: %s;" % PALETTE["err"])
            self.status.setText("没看懂：%s" % note)
            return
        clear = runs is None and not expires
        uid = str(self.entry.get("uid") or "")
        try:
            preview = store.set_quota(self.path, uid, runs=runs, expires=expires,
                                     clear=clear, dry_run=True)
        except Exception as exc:
            self.status.setStyleSheet("color: %s;" % PALETTE["err"])
            self.status.setText("预览失败：%s" % exc)
            return
        if not preview.get("changed"):
            self.status.setStyleSheet("color: %s;" % PALETTE["err"])
            self.status.setText("没找到这个账号，文件未改动")
            return
        try:
            store.set_quota(self.path, uid, runs=runs, expires=expires, clear=clear)
        except Exception as exc:
            self.status.setStyleSheet("color: %s;" % PALETTE["err"])
            self.status.setText("写入失败：%s" % exc)
            return
        self.result_runs = runs
        self.result_expires = expires
        self.cleared = clear
        self.accept()
