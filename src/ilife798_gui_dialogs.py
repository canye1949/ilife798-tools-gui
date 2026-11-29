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
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

import ilife798_quota as quota
import ilife798_store as store
from ilife798_gui_theme import PALETTE
from ilife798_gui_widgets import Card, LogView, ghost_button, primary_button
from ilife798_gui_workers import ActionsWorker, CaptchaWorker, LoginWorker, SmsWorker, save_login


class LoginDialog(QDialog):
    """一个通道的一次完整登录。成功时 self.payload 里带 uid/token/is_mini/phone。"""

    # 通道选项：(下拉显示文案, 计划里的通道值)；"both" 表示先 App 再小程序各登一次
    CHANNELS = (
        ("App 1,1（安卓端）", False),
        ("小程序 1,5", True),
        ("两个都要（先 App 再小程序）", "both"),
    )

    def __init__(self, target_path: str, is_mini: bool = False, phone: str = "",
                 allow_channel: bool = True, parent: Optional[QWidget] = None,
                 persist: bool = True) -> None:
        super().__init__(parent)
        self.target_path = target_path
        # persist=False：只登录拿 token，不写账号库 —— 通道管理窗用它来「登录补齐这条通道」，
        # 落盘统一由 ChannelDialog 的 set_channel 做，避免两个入口各写一遍。
        self.persist = persist
        self.is_mini = is_mini
        self.payload: Dict[str, object] = {}
        self._captcha_key = ""
        self._png = b""
        self._worker = None
        self._allow_channel = allow_channel
        self._plan: list = [is_mini]
        self._round = 0
        self._results: list = []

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

        self.channel_row = QHBoxLayout()
        self.channel_row.setSpacing(8)
        self.channel_row.addWidget(QLabel("登录通道"))
        self.channel_combo = QComboBox()
        for text, _value in self.CHANNELS:
            self.channel_combo.addItem(text)
        self.channel_combo.setCurrentIndex(1 if is_mini else 0)
        self.channel_combo.setEnabled(allow_channel)
        self.channel_combo.currentIndexChanged.connect(self._on_channel_changed)
        self.channel_row.addWidget(self.channel_combo, 1)
        card.add_layout(self.channel_row)

        phone_row = QHBoxLayout()
        phone_row.setSpacing(8)
        phone_row.addWidget(QLabel("手机号"))
        self.phone_edit = QLineEdit(phone)
        self.phone_edit.setPlaceholderText("13800000000")
        self.phone_edit.setMaxLength(11)
        phone_row.addWidget(self.phone_edit, 1)
        card.add_layout(phone_row)

        quota_row = QHBoxLayout()
        quota_row.setSpacing(8)
        quota_row.addWidget(QLabel("到期日"))
        self.runs_edit = QLineEdit("")
        self.runs_edit.setPlaceholderText("必填，例如 2026-12-31 或 30（= 30 天）")
        self.runs_edit.setMaxLength(12)
        quota_row.addWidget(self.runs_edit, 1)
        card.add_layout(quota_row)
        self.runs_hint = QLabel("")
        self.runs_hint.setObjectName("PageSub")
        self.runs_hint.setWordWrap(True)
        card.add(self.runs_hint)
        # 提示与占位符跟着手机号走：已填的号先算一次，之后随输入变化刷新
        self._refresh_runs_hint()
        self.phone_edit.textChanged.connect(self._refresh_runs_hint)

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

    def _is_known_phone(self) -> bool:
        """这个手机号在账号库里有没有（有 = 老号重登，配额可以留空沿用）。"""
        phone = self.phone_edit.text().strip()
        if not phone:
            return False
        try:
            return quota.phone_known(self.target_path, phone)
        except Exception:
            return False

    def _refresh_runs_hint(self, *_args) -> None:
        """老号提示「留空=沿用原配额」，新号明确要求手填次数。"""
        if not hasattr(self, "runs_hint") or not hasattr(self, "runs_edit"):
            return
        if self._is_known_phone():
            self.runs_hint.setText("这个号已在账号库里：留空 = 沿用原到期日；填日期 = 改成该到期日")
            self.runs_edit.setPlaceholderText("留空 = 沿用原到期日（也可填 2026-12-31 改期）")
        else:
            self.runs_hint.setText("新号必须填到期日；配额按天算，一天跑一次")
            self.runs_edit.setPlaceholderText("必填，例如 2026-12-31 或 30（= 30 天）")

    def set_status(self, text: str, tone: str = "dim") -> None:
        color = {"dim": PALETTE["fg_mute"], "ok": PALETTE["ok"],
                 "warn": PALETTE["warn"], "err": PALETTE["err"]}.get(tone, PALETTE["fg_mute"])
        self.status_label.setStyleSheet("color: %s;" % color)
        self.status_label.setText(text)

    def _busy(self, busy: bool, text: str = "") -> None:
        self.ok_button.setEnabled(not busy)
        self.send_button.setEnabled(not busy)
        self.refresh_button.setEnabled(not busy)
        self.channel_combo.setEnabled(self._allow_channel and not busy)
        if busy:
            self.set_status(text or "处理中…", "warn")

    # ------------------------------------------------------------ 通道选择

    def _selected_plan(self) -> list:
        """把下拉选项翻译成要跑的通道序列。"""
        value = self.CHANNELS[max(0, self.channel_combo.currentIndex())][1]
        if value == "both":
            return [False, True]
        return [bool(value)]

    def _on_channel_changed(self, _index: int) -> None:
        """换通道：重排计划、清掉上一轮的码，重新拉图形码。"""
        self._plan = self._selected_plan()
        self._round = 0
        self._results = []
        self.is_mini = self._plan[0]
        self._update_title()
        self.sms_edit.clear()
        self.fetch_captcha()

    def _update_title(self) -> None:
        total = len(self._plan)
        if total <= 1:
            tail = "小程序 1,5" if self._plan[0] else "App 1,1"
        else:
            tail = "第 %d/%d 轮 · %s" % (self._round + 1, total,
                                         "小程序 1,5" if self.is_mini else "App 1,1")
        self.setWindowTitle("登录 · %s" % tail)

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
        raw_expiry = self.runs_edit.text().strip()
        known = self._is_known_phone()
        if raw_expiry:
            ok_exp, expires, note = quota.parse_required_expiry(raw_expiry)
            if not ok_exp:
                self.set_status("配额：%s" % note, "err")
                return
        elif known:
            expires = ""           # 老号：沿用文件里原有的到期日
            note = "沿用原配额"
        else:
            self.set_status("新号必须填到期日（2026-12-31 / 30 = 30 天 / +30d）", "err")
            self.runs_edit.setFocus()
            return
        self._planned_expires = expires
        self._requires_expiry = not known
        self.set_status("配额：%s，正在登录…" % note, "warn")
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
        if not getattr(self, "persist", True):
            # 只取 token：调用方（通道管理）自己写通道字段，账号库这里一个字都不动
            result = {"uid": uid, "token": token, "phone": phone, "is_mini": self.is_mini,
                      "action": "login-only", "count": 0}
            self._results.append(result)
            self.payload = result
            self.accept()
            return
        try:
            info = save_login(phone, uid, token, self.is_mini, self.target_path,
                              expires=getattr(self, "_planned_expires", ""),
                              require_expiry=getattr(self, "_requires_expiry", True))
        except store.QuotaRequired as exc:
            self._busy(False)
            self.set_status("新号没有到期日，未写入：%s" % exc, "err")
            self.runs_edit.setFocus()
            return
        except Exception as exc:
            self._busy(False)
            self.set_status("登录成功但写盘失败：%s" % exc, "err")
            return
        result = {
            "uid": uid,
            "token": token,
            "phone": phone,
            "is_mini": self.is_mini,
            "action": info.get("action"),
            "count": info.get("count"),
        }
        self._results.append(result)
        self.payload = result
        label = {"added": "新增", "merged": "合并", "updated": "覆盖旧 token"}.get(str(info.get("action")), "写入")
        channel_text = "小程序 1,5" if self.is_mini else "App 1,1"

        self._round += 1
        if self._round < len(self._plan):
            # 双端模式：这一轮成功了，接着跑下一个通道（要重新拉码、再发一条短信）
            self.is_mini = self._plan[self._round]
            self._captcha_key = ""
            self._png = b""
            self.graph_edit.clear()
            self.sms_edit.clear()
            self._update_title()
            self.set_status(
                "%s 登录成功（%s，%s）· 接着跑第 %d/%d 轮：%s，请重新看图形码"
                % (uid, channel_text, label, self._round + 1, len(self._plan),
                   "小程序 1,5" if self.is_mini else "App 1,1"),
                "ok",
            )
            self.fetch_captcha()
            return

        self._update_title()
        done = "、".join("小程序" if item["is_mini"] else "App" for item in self._results)
        self.set_status(
            "登录成功：uid=%s · %s · 完成通道：%s · 账号库共 %s 条"
            % (uid, label, done or channel_text, info.get("count")),
            "ok",
        )
        self.accept()


#: 关窗时仍在跑的 ActionsWorker 要留住引用，否则 Python 会回收它、线程里接着用已销毁的对象。
_DETACHED_WORKERS: list = []


class ActionsDialog(QDialog):
    """Actions 管理：三边对数、同步上传、触发查积分。

    和启动器 [7] 是同一套实现（ilife798_action），只是把 gh 调用与查积分丢进 ActionsWorker：
    界面不冻，日志逐行进 LogView，结果回填到状态标签。
    关窗时任务还没跑完会先问一句；确认后断开信号、worker 记到模块级列表等它自己结束 ——
    points.json 和镜像都是写盘的，关窗不会丢结果。
    """

    def __init__(self, parent: Optional[QWidget] = None, auto_refresh: bool = True) -> None:
        super().__init__(parent)
        self.setWindowTitle("Actions 管理")
        self.setMinimumSize(760, 580)
        self.setModal(True)
        self.worker: Optional[ActionsWorker] = None
        self.last_points: Optional[Dict[str, object]] = None

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(12)

        title = QLabel("GitHub Actions")
        title.setObjectName("PageTitle")
        root.addWidget(title)
        sub = QLabel("secret 只写不读：线上名单以本地镜像 action-accounts.json 为准")
        sub.setObjectName("PageSub")
        sub.setWordWrap(True)
        root.addWidget(sub)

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

        row = QHBoxLayout()
        row.setSpacing(8)
        self.refresh_button = ghost_button("刷新状态")
        self.refresh_button.clicked.connect(self.refresh)
        self.sync_button = primary_button("同步并上传")
        self.sync_button.clicked.connect(self.sync_now)
        self.points_button = ghost_button("触发查积分")
        self.points_button.clicked.connect(self.run_points)
        self.batch_button = primary_button("触发跑批")
        self.batch_button.setToolTip("并发默认最大（按账号数，最多 32）；可选 dry-run 预演或真跑")
        self.batch_button.clicked.connect(self.run_batch)
        for widget in (self.refresh_button, self.sync_button, self.points_button, self.batch_button):
            row.addWidget(widget)
        row.addStretch(1)
        self.hint_label = QLabel("")
        self.hint_label.setObjectName("CardHint")
        row.addWidget(self.hint_label)
        card.add_layout(row)

        self.log = LogView()
        self.log.setPlaceholderText("刷新 / 同步 / 查积分的输出都会出现在这里")
        card.add(self.log, 1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        close = ghost_button("关闭")
        close.clicked.connect(self.close)
        buttons.addWidget(close)
        root.addLayout(buttons)

        if auto_refresh:
            self.refresh()

    # ---------------------------------------------------------------- 展示

    def append_log(self, text: str, level: str = "info") -> None:
        self.log.append(str(text), level)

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
        for widget in (self.refresh_button, self.sync_button, self.points_button, self.batch_button):
            widget.setEnabled(not running)

    # ---------------------------------------------------------------- 动作

    def refresh(self) -> None:
        self._start("status")

    def sync_now(self) -> None:
        self._start("sync")

    def run_points(self) -> None:
        self._start("points", names="", workers=3, wait=True, timeout_s=1800, poll_s=10)

    def run_batch(self) -> None:
        """触发跑批：先问 dry-run 还是真跑（真跑会消耗配额，默认按钮不替你决定）。"""
        box = QMessageBox(self)
        box.setWindowTitle("触发跑批")
        box.setText("并发按账号数取最大（最多 32）。要预演还是真跑？")
        dry = box.addButton("dry-run 预演", QMessageBox.AcceptRole)
        live = box.addButton("真跑（会发请求）", QMessageBox.DestructiveRole)
        box.addButton("取消", QMessageBox.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is dry:
            self._start("batch", dry_run=True)
        elif clicked is live:
            self._start("batch", dry_run=False)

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
            "batch": "已触发跑批，进度看 Actions 页面",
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
        elif kind == "batch":
            if result.get("ok"):
                self.append_log("已触发跑批：dry_run=%s · 并发=%s%s" % (
                    "true" if result.get("dry_run") else "false", result.get("workers"),
                    (" · run %s" % result["run_id"]) if result.get("run_id") else ""), "ok")
            else:
                self.append_log("触发跑批失败：%s" % (result.get("error") or "-"), "err")
        elif kind == "points":
            if not result.get("ok"):
                self.append_log("查积分失败：%s" % (result.get("error") or "-"), "err")
                return
            payload = result.get("payload")
            self.last_points = payload if isinstance(payload, dict) else None
            lines = []
            try:
                import ilife798_action as action
                lines = action.format_points(self.last_points)
            except Exception as exc:
                self.append_log("结果排版失败：%s" % exc, "err")
            if lines:
                self.log.append_block(lines, "fg")
            if result.get("path"):
                self.append_log("结果文件：%s" % result["path"], "dim")

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt 约定
        worker = self.worker
        if worker is not None and worker.isRunning():
            answer = QMessageBox.question(
                self, "任务还在跑",
                "当前任务还没结束。关闭窗口不会中断它（结果仍会写盘），要现在关掉吗？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                event.ignore()
                return
            for signal in (worker.sig_log, worker.sig_done):
                try:
                    signal.disconnect()
                except Exception:
                    pass
            _DETACHED_WORKERS.append(worker)
            worker.finished.connect(self._forget_worker)
        super().closeEvent(event)

    def _forget_worker(self) -> None:
        worker = self.sender()
        if worker in _DETACHED_WORKERS:
            _DETACHED_WORKERS.remove(worker)


class QuotaDialog(QDialog):
    """改一个账号的配额（只有到期日）：日期 / 30=30 天 / +30d，空 = 不过期。"""

    def __init__(self, path: str, entry: Dict[str, object], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.path = path
        self.entry = entry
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

        card = Card(hint="日期 2026-12-31 / 30（= 30 天）/ +30d = 到期日；回车 = 清空到期日（不过期）。配额按天算，一天跑一次")
        root.addWidget(card, 1)
        self.edit = QLineEdit("")
        self.edit.setPlaceholderText("例如 2026-12-31 / 30 / +30d")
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
        ok_parse, expires, note = quota.parse_quota(raw)
        if not ok_parse:
            self.status.setStyleSheet("color: %s;" % PALETTE["err"])
            self.status.setText("没看懂：%s" % note)
            return
        clear = not expires
        uid = str(self.entry.get("uid") or "")
        try:
            preview = store.set_quota(self.path, uid, expires=expires,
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
            store.set_quota(self.path, uid, expires=expires, clear=clear)
        except Exception as exc:
            self.status.setStyleSheet("color: %s;" % PALETTE["err"])
            self.status.setText("写入失败：%s" % exc)
            return
        self.result_expires = expires
        self.cleared = clear
        self.accept()


class ChannelDialog(QDialog):
    """改一个账号的通道：App 1,1 与 小程序 1,5 各自一份 token。

    两条通道独立：可以只补一条、只删一条，另一条完全不动。
    删除在保存时才落盘 —— 点「删除这条」只是把输入框清空并标记，点「取消」全家不变。
    """

    def __init__(self, path: str, entry: Dict[str, object], parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.path = path
        self.entry = entry
        self.setWindowTitle("通道管理")
        self.setMinimumWidth(520)
        self.setModal(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 18, 18, 18)
        root.setSpacing(12)

        title = QLabel(store.label_of(entry))
        title.setObjectName("PageTitle")
        root.addWidget(title)
        sub = QLabel("当前通道：%s" % store.channel_summary(entry))
        sub.setObjectName("PageSub")
        root.addWidget(sub)

        card = Card(hint="两条通道各一个 token：留空 = 这条不通；点「删除这条」清掉该通道，另一条不受影响")
        root.addWidget(card, 1)

        self.edits: Dict[str, QLineEdit] = {}
        self.originals: Dict[str, str] = {}
        self.marked: Dict[str, bool] = {}
        for key, field, label in store.CHANNEL_FIELDS:
            row = QHBoxLayout()
            row.setSpacing(8)
            name = QLabel(label)
            name.setMinimumWidth(96)
            row.addWidget(name)
            edit = QLineEdit(str(entry.get(field) or ""))
            edit.setPlaceholderText("未配置（留空）")
            row.addWidget(edit, 1)
            signin = ghost_button("手机号登录")
            signin.clicked.connect(lambda _c=False, k=key: self.login_channel(k))
            row.addWidget(signin)
            drop = ghost_button("删除这条")
            drop.clicked.connect(lambda _c=False, k=key: self.mark_clear(k))
            row.addWidget(drop)
            card.add_layout(row)
            self.edits[key] = edit
            self.originals[key] = str(entry.get(field) or "").strip()
            self.marked[key] = False

        self.status = QLabel("")
        self.status.setWordWrap(True)
        card.add(self.status)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = ghost_button("取消")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(cancel)
        ok = primary_button("保存通道")
        ok.clicked.connect(self.submit)
        buttons.addWidget(ok)
        root.addLayout(buttons)

    def login_channel(self, channel: str) -> None:
        """用手机号登录这条通道：成功后只把 token 填进输入框，点保存才落盘。"""
        phone = str(self.entry.get("phone") or "")
        dialog = LoginDialog(self.path, is_mini=(channel == "mini"), phone=phone,
                             allow_channel=False, parent=self, persist=False)
        if not dialog.exec():
            return
        payload = dict(dialog.payload or {})
        token = str(payload.get("token") or "")
        if not token:
            self.set_status("登录没有拿到 token", "err")
            return
        self.edits[channel].setText(token)
        self.marked[channel] = False
        note = "" if str(payload.get("uid") or "") == str(self.entry.get("uid") or "")             else "（注意：登录返回的 uid 与这条不一致）"
        self.set_status("%s 已登录并填入新 token%s，点「保存通道」写入"
                        % (store.channel_label(channel), note), "ok")

    def mark_clear(self, channel: str) -> None:
        """把某条通道标记为「删除」：输入框清空，等保存时一起落盘。"""
        self.edits[channel].clear()
        self.marked[channel] = True
        self.set_status("%s 将在保存后清空" % store.channel_label(channel), "warn")

    def set_status(self, text: str, tone: str = "dim") -> None:
        color = {"dim": PALETTE["fg_mute"], "ok": PALETTE["ok"],
                 "warn": PALETTE["warn"], "err": PALETTE["err"]}.get(tone, PALETTE["fg_mute"])
        self.status.setStyleSheet("color: %s;" % color)
        self.status.setText(text)

    def _plan(self) -> tuple:
        """算出 (add, clear)：只把真正变了的写进去。"""
        add: Dict[str, str] = {}
        clear: list = []
        for key, _field, _label in store.CHANNEL_FIELDS:
            new = self.edits[key].text().strip()
            old = self.originals[key]
            if new and new != old:
                add[key] = new
            elif not new and old:
                clear.append(key)
        return add, clear

    def submit(self) -> None:
        add, clear = self._plan()
        if not add and not clear:
            self.set_status("通道没有变化", "dim")
            self.reject()
            return
        uid = str(self.entry.get("uid") or "")
        try:
            preview = store.set_channel(self.path, uid, add=add, clear=clear, dry_run=True)
        except Exception as exc:
            self.set_status("预览失败：%s" % exc, "err")
            return
        if not preview.get("changed"):
            self.set_status("没找到这个账号，文件未改动", "err")
            return
        try:
            store.set_channel(self.path, uid, add=add, clear=clear)
        except Exception as exc:
            self.set_status("写入失败：%s" % exc, "err")
            return
        self.result_added = add
        self.result_cleared = clear
        self.accept()
