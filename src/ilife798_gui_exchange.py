# -*- coding: utf-8 -*-
"""Points exchange: explicit confirmation, serial submission, and bill verification."""
from PySide6.QtCore import Qt, QThread, QTimer
from PySide6.QtWidgets import (
    QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QMessageBox, QSpinBox,
    QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from ilife798_gui_widgets import ghost_button, primary_button
from ilife798_gui_workers import make_client_factory
from ilife798_pc import SessionExpired

# Reference clients use these denominations; server rules still apply.
MIN_POINTS = 100
POINTS_PER_YUAN = 1000
MAX_SCORE = 2_147_483_647  # score is an Int in the reference clients


def exchange_amount(mode, quantity, available):
    """Return the points to submit; zero means the selection is not payable."""
    if type(available) is not int or available < MIN_POINTS:
        return 0
    if mode == "small":
        score = MIN_POINTS
    elif mode == "whole" and type(quantity) is int and quantity > 0:
        score = quantity * POINTS_PER_YUAN
    elif mode == "all":
        score = min(available, MAX_SCORE) // MIN_POINTS * MIN_POINTS
    else:
        return 0
    return score if 0 < score <= min(available, MAX_SCORE) else 0


def estimated_value(score):
    return "%d.%02d" % (score // POINTS_PER_YUAN, score % POINTS_PER_YUAN // 10)


def wallet_options(summary):
    """Use the wallet endpoint ID, not the wallet record ID. Skip ambiguous endpoints."""
    options = {}
    ambiguous = set()
    for wallet in [summary.get("active")] + list(summary.get("wallets") or []):
        if not isinstance(wallet, dict):
            continue
        eid = str(wallet.get("eid") or "").strip()
        if not eid or eid.lower() == "null":
            continue
        previous = options.get(eid)
        if previous is None:
            options[eid] = dict(wallet, eid=eid)
        elif any(previous.get(key) and wallet.get(key) and
                 str(previous[key]) != str(wallet[key]) for key in ("owner_id", "id")):
            ambiguous.add(eid)
    return [wallet for eid, wallet in options.items() if eid not in ambiguous]


class ExchangeWorker(QThread):
    def __init__(self, factory, token, operation, parent, eid="", score=0, bill_id="", all_points=False,
                 expected_active=None):
        super().__init__(parent)
        self.factory, self.token, self.operation = factory, token, operation
        self.eid, self.score, self.bill_id = eid, score, bill_id
        self.all_points = all_points
        self.expected_active = expected_active
        self.result = {}

    def run(self):
        try:
            client = self.factory()
            if self.operation == "load":
                self.result = self._snapshot(client)
                return
            if self.operation == "submit":
                # Recheck the chosen wallet and available points immediately before the write.
                before = self._snapshot(client)
                if self.expected_active is not None and before["active"] != self.expected_active:
                    self.result = {"state": "unavailable"}
                    return
                if self.eid not in {wallet["eid"] for wallet in before["wallets"]}:
                    self.result = {"state": "unavailable"}
                    return
                if before["available"] is None or self.score > before["available"]:
                    self.result = {"state": "insufficient", "snapshot": before}
                    return
                if self.all_points and exchange_amount("all", 1, before["available"]) != self.score:
                    self.result = {"state": "changed", "snapshot": before}
                    return
                self.result = {"state": "pending", "bill_id": ""}
                self.result = client.exchange_score(self.token, self.eid, self.score)
            else:
                self.result = {"state": "pending", "bill_id": self.bill_id}
            bill_id = self.result.get("bill_id")
            if bill_id and client.exchange_bill_completed(self.token, bill_id):
                self.result["state"] = "completed"
                self.result["snapshot"] = self._snapshot(client)
        except SessionExpired:
            if not self.result:
                self.result = {"state": "expired"}
        except Exception:
            if not self.result:
                self.result = {"state": "read_error"}

    def _snapshot(self, client):
        available = client.points_raw(self.token, True)["valid"]
        summary = client.wallet_owner(self.token)
        wallets = wallet_options(summary)
        active = summary.get("active") or {}
        identity = wallet_identity(active)
        return {"available": available, "wallets": wallets,
                "active": identity if identity[0] and any(wallet_identity(w) == identity for w in wallets) else None}


def wallet_identity(wallet):
    return tuple(str(wallet.get(key) or "").strip() for key in ("eid", "id", "owner_id"))


class BatchExchangeDialog(QDialog):
    """Preview all accounts, then run the confirmed plan one account at a time."""

    def __init__(self, accounts, pending_for, parent=None, factory=None):
        super().__init__(parent)
        self.setWindowTitle("全部账号兑换")
        self.resize(810, 500)
        self.pending_for = pending_for
        self.factory = factory or (lambda: make_client_factory()({}))
        self.worker = None
        self.active = False
        self.stopping = False
        self.attempted = False
        self.phase = "preview"
        self.queue = []
        self.rows = []
        layout = QVBoxLayout(self)
        hint = QLabel("范围：账号页当前来源的全部账号，包含被搜索隐藏的账号。只向各账号当前钱包兑换；按 100 积分向下取整。")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["账号", "目标钱包", "扣积分", "参考金额", "预计剩余", "状态"])
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        self.stop = ghost_button("停止后续操作")
        self.stop.clicked.connect(self.request_stop)
        buttons.addWidget(self.stop)
        self.cancel = ghost_button("关闭")
        self.cancel.clicked.connect(self.reject)
        buttons.addWidget(self.cancel)
        self.submit = primary_button("确认全部兑换…")
        self.submit.clicked.connect(self.confirm)
        buttons.addWidget(self.submit)
        for button in (self.stop, self.cancel, self.submit):
            button.setAutoDefault(False)
            button.setDefault(False)
        layout.addLayout(buttons)

        counts = {}
        for account in accounts:
            token = account["token"]
            counts[token] = counts.get(token, 0) + 1
        for account in accounts:
            row = dict(account, score=0, state="skip")
            index = len(self.rows)
            self.rows.append(row)
            self.table.insertRow(index)
            self.table.setItem(index, 0, QTableWidgetItem(row["label"]))
            if not row["uid"] or not row["token"]:
                self.set_status(index, "跳过：缺少 UID 或 App 登录")
            elif counts[row["token"]] > 1:
                self.set_status(index, "跳过：多个账号共用 App 登录态")
            elif self.pending_for(row["uid"])[0]:
                self.set_status(index, "跳过：请在单账号兑换窗口核验上一笔")
            else:
                row["state"] = "queued"
                self.queue.append(index)
                self.set_status(index, "等待查询")
        self.active = True
        self.status.setText("正在查询积分和当前钱包；预览不会扣分。")
        self.update_buttons()
        QTimer.singleShot(0, self, self.advance)

    def set_status(self, index, text):
        self.table.setItem(index, 5, QTableWidgetItem(text))

    def ready(self):
        return [i for i, row in enumerate(self.rows) if row["state"] == "ready"]

    def update_buttons(self):
        self.cancel.setEnabled(not self.active)
        self.stop.setEnabled(self.active and not self.stopping)
        self.submit.setEnabled(not self.active and self.phase == "preview" and bool(self.ready()))

    def request_stop(self):
        if self.active:
            self.stopping = True
            self.status.setText("已请求停止；当前请求结束后不再处理后续账号。")
            self.update_buttons()

    def finish(self):
        for index in self.queue:
            self.set_status(index, "未执行：批量流程已停止")
            if self.phase == "submit":
                self.rows[index]["state"] = "not_run"
        self.queue.clear()
        self.active = False
        if self.phase == "preview" and not self.stopping:
            ready = self.ready()
            score = sum(self.rows[index]["score"] for index in ready)
            self.status.setText("预览完成：%d / %d 个账号可兑换，共 %d 积分（约 ¥%s）。"
                                % (len(ready), len(self.rows), score, estimated_value(score)))
        elif self.phase == "preview":
            self.phase = "done"
            self.status.setText("预览已停止，没有提交兑换。关闭后可重新预览。")
        else:
            self.phase = "done"
            completed = sum(row["state"] == "completed" for row in self.rows)
            pending = sum(row["state"] == "pending" for row in self.rows)
            self.status.setText("已核验完成 %d 个，待核验 %d 个。%s"
                                % (completed, pending, "如有待核验账单，请从单账号兑换入口核对。"
                                   if pending else "其他账号的结果请看状态列。"))
        self.update_buttons()

    def confirm(self):
        if self.active or self.phase != "preview":
            return
        ready = self.ready()
        if not ready:
            return
        score = sum(self.rows[index]["score"] for index in ready)
        answer = QMessageBox.question(
            self, "确认全部账号兑换",
            "将按预览中的钱包逐个提交 %d 个账号，共扣除 %d 积分（约 ¥%s）。\n"
            "每个账号只提交一次；遇到未确认结果即停止，已完成的兑换不会撤销。\n\n确认提交？"
            % (len(ready), score, estimated_value(score)),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self.phase = "submit"
        self.queue = ready
        self.active = True
        self.update_buttons()
        self.advance()

    def advance(self):
        if self.stopping or not self.queue:
            self.finish()
            return
        index = self.queue.pop(0)
        row = self.rows[index]
        if self.phase == "submit":
            pending, save = self.pending_for(row["uid"])
            if pending:
                row["state"] = "skip"
                self.set_status(index, "跳过：已有待核验记录")
                QTimer.singleShot(0, self, self.advance)
                return
            record = {"eid": row["active"][0], "bill_id": ""}
            if not save(record):
                row["state"] = "skip"
                self.set_status(index, "未提交：无法保存待核验记录")
                self.stopping = True
                self.finish()
                return
            self.attempted = True
            self.status.setText("正在逐个复核并提交；需要时可停止后续账号。")
            self.set_status(index, "正在复核并兑换")
            worker = ExchangeWorker(self.factory, row["token"], "submit", self,
                                    eid=record["eid"], score=row["score"], all_points=True,
                                    expected_active=row["active"])
        else:
            self.set_status(index, "查询中")
            worker = ExchangeWorker(self.factory, row["token"], "load", self)
        self.index = index
        self.worker = worker
        worker.finished.connect(self.on_finished)
        worker.start()

    def on_finished(self):
        worker, index = self.worker, self.index
        row = self.rows[index]
        result = worker.result
        self.worker = None
        worker.deleteLater()
        if self.phase == "preview":
            self.read_preview(index, row, result)
        else:
            self.read_exchange(index, row, result)
        QTimer.singleShot(0, self, self.advance)

    def read_preview(self, index, row, result):
        row["state"] = "skip"
        if "wallets" not in result:
            self.set_status(index, "跳过：App 登录过期" if result.get("state") == "expired"
                            else "跳过：查询积分或钱包失败")
            return
        identity = result["active"]
        wallet = next((w for w in result["wallets"] if wallet_identity(w) == identity), None)
        if wallet is None:
            self.set_status(index, "跳过：没有明确的当前钱包")
            return
        self.table.setItem(index, 1, QTableWidgetItem("%s（%s）" % (wallet.get("name") or "未命名", identity[0])))
        available = result["available"]
        score = exchange_amount("all", 1, available)
        if not score:
            self.set_status(index, "跳过：可用积分不足 100 或未查到")
            return
        row.update(score=score, active=identity, state="ready")
        for column, text in enumerate((str(score), "¥" + estimated_value(score), str(available - score)), 2):
            self.table.setItem(index, column, QTableWidgetItem(text))
        self.set_status(index, "待确认")

    def read_exchange(self, index, row, result):
        state = result.get("state", "pending")
        row["state"] = state
        bill = result.get("bill_id", "")
        _, save = self.pending_for(row["uid"])
        if state == "pending":
            saved = save({"eid": row["active"][0], "bill_id": bill})
            message = "待核验，批量已停止" + (" · 账单 " + bill if bill else " · 未拿到账单号")
            self.stopping = True
        else:
            saved = save({})
            message = {
                "completed": "已核验完成 · 账单 " + bill,
                "rejected": "服务端明确拒绝（代码 %s）" % result.get("code"),
                "expired": "未兑换：App 登录过期",
                "unavailable": "未提交：当前钱包已变化或不可用",
                "changed": "未提交：可兑金额已变化",
                "insufficient": "未提交：可用积分不足或未查到",
                "read_error": "未提交：查询积分或钱包失败",
            }.get(state, "未完成")
        if not saved:
            message += " · 本机记录更新失败，已停止"
            self.stopping = True
        self.set_status(index, message)

    def reject(self):
        if not self.active:
            super().reject()

    def closeEvent(self, event):
        if self.active:
            event.ignore()
        else:
            super().closeEvent(event)


class ExchangeDialog(QDialog):
    def __init__(self, account_label, token, parent=None, factory=None, pending=None, save_pending=None):
        super().__init__(parent)
        self.setWindowTitle("积分兑换")
        self.setMinimumWidth(470)
        self.token = token
        self.factory = factory or (lambda: make_client_factory()({}))
        self.pending = pending if pending is not None else {}
        self.save_pending = save_pending or (lambda _pending: True)
        self.worker = None
        self.available = None
        self.completed = False
        self.attempted = False
        self.account_label = account_label
        self.target_eid = self.pending.get("eid", "")
        layout = QVBoxLayout(self)
        account = QLabel("账号：" + account_label)
        account.setTextFormat(Qt.PlainText)
        layout.addWidget(account)
        layout.addWidget(QLabel("选择目标钱包："))
        self.wallet = QComboBox()
        layout.addWidget(self.wallet)
        layout.addWidget(QLabel("选择兑换方式（金额仅供参考，不可当作现金）："))
        self.amount = QComboBox()
        self.amount.addItem("100 积分（约 ¥0.10）", "small")
        self.amount.addItem("整数元批量兑换（每 1 元需 1000 积分）", "whole")
        self.amount.addItem("兑换全部可兑积分（按 100 积分取整）", "all")
        self.amount.setCurrentIndex(-1)
        layout.addWidget(self.amount)
        self.quantity = QSpinBox()
        self.quantity.setRange(1, MAX_SCORE // POINTS_PER_YUAN)
        self.quantity.setPrefix("兑换 ")
        self.quantity.setSuffix(" 元")
        layout.addWidget(self.quantity)
        self.details = QLabel()
        self.details.setTextFormat(Qt.PlainText)
        self.details.setWordWrap(True)
        layout.addWidget(self.details)
        self.status = QLabel()
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.status)
        buttons = QHBoxLayout()
        self.refresh = ghost_button("刷新积分和钱包")
        self.refresh.clicked.connect(self.load)
        buttons.addWidget(self.refresh)
        self.check = ghost_button("核验账单")
        self.check.clicked.connect(self.recheck)
        buttons.addWidget(self.check)
        self.resolve = ghost_button("已在官方 App 核对…")
        self.resolve.clicked.connect(self.clear_after_review)
        buttons.addWidget(self.resolve)
        self.cancel = ghost_button("关闭")
        self.cancel.clicked.connect(self.reject)
        buttons.addWidget(self.cancel)
        self.submit = primary_button("确认兑换…")
        self.submit.clicked.connect(self.confirm)
        buttons.addWidget(self.submit)
        for button in (self.refresh, self.check, self.resolve, self.cancel, self.submit):
            button.setAutoDefault(False)
            button.setDefault(False)
        layout.addLayout(buttons)
        self.wallet.currentIndexChanged.connect(self.update_controls)
        self.amount.currentIndexChanged.connect(self.update_controls)
        self.quantity.valueChanged.connect(self.update_controls)
        if self.pending:
            self.status.setText(self.pending_message())
            self.update_controls()
        else:
            self.load()

    def pending_message(self):
        bill = self.pending.get("bill_id")
        suffix = "账单号：%s。可再次核验账单。" % bill if bill else "没有拿到账单号，请在官方 App 核对记录。"
        return "兑换结果待确认，勿重复兑换。" + suffix

    def update_controls(self):
        idle = self.worker is None
        editable = idle and not self.pending and not self.completed
        wallet, mode = self.wallet.currentData(), self.amount.currentData()
        score = exchange_amount(mode, self.quantity.value(), self.available)
        self.wallet.setEnabled(editable)
        self.amount.setEnabled(editable)
        self.quantity.setVisible(mode == "whole")
        self.quantity.setEnabled(editable and mode == "whole")
        self.refresh.setEnabled(editable)
        self.check.setVisible(bool(self.pending.get("bill_id")))
        self.check.setEnabled(idle and bool(self.pending.get("bill_id")))
        self.resolve.setVisible(bool(self.pending))
        self.resolve.setEnabled(idle and bool(self.pending))
        self.cancel.setEnabled(idle)
        self.submit.setEnabled(editable and wallet is not None and score > 0)
        points = str(self.available) if self.available is not None else "未查到"
        gift = wallet.get("gift") if wallet else None
        summary = "可用积分：" + points + (" · 钱包线上赠额：¥%.2f" % gift if gift is not None else "")
        if score:
            summary += "\n本次扣除 %d 积分 · 约 ¥%s · 预计剩余 %d 积分" % (
                score, estimated_value(score), self.available - score)
        elif mode and self.available is not None:
            summary += "\n当前可用积分不足以按所选方式兑换。"
        self.details.setText(summary)

    def load(self):
        if self.worker is None and not self.pending and not self.completed:
            self._start("load", "正在查询 App 通道积分和钱包…")

    def recheck(self):
        if self.worker is None and self.pending.get("bill_id"):
            self._start("check", "正在核验账单…", bill_id=self.pending["bill_id"])

    def clear_after_review(self):
        if self.worker is not None or not self.pending:
            return
        choice = QMessageBox.question(
            self, "解除待核验状态",
            "请先在官方 App 核对上一笔兑换的最终结果。\n"
            "只有确认上一笔已完成或明确失败时，才解除本机的待核验状态。\n"
            "此操作不会提交兑换或取消上一笔交易。确定已核对？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if choice != QMessageBox.Yes:
            return
        if not self.save_pending({}):
            self.status.setText("未能更新本机待核验记录，仍不会提交兑换。")
            return
        self.pending.clear()
        self.completed = True
        self.status.setText("已解除待核验状态。请关闭窗口；如需新一笔兑换，请重新打开。")
        self.update_controls()

    def confirm(self):
        if not self.submit.isEnabled():
            return
        wallet, mode = self.wallet.currentData(), self.amount.currentData()
        score = exchange_amount(mode, self.quantity.value(), self.available)
        box = QMessageBox(QMessageBox.Question, "确认积分兑换", "", parent=self)
        box.setTextFormat(Qt.PlainText)
        box.setText("账号：%s\n钱包：%s\n本次扣除：%d 积分（约 ¥%s）\n预计剩余：%d 积分\n\n是否提交这一笔兑换？"
                    % (self.account_label, self.wallet.currentText(), score,
                       estimated_value(score), self.available - score))
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        box.setDefaultButton(QMessageBox.No)
        if box.exec() != QMessageBox.Yes:
            return
        self.target_eid = wallet["eid"]
        self.pending.update(eid=self.target_eid, bill_id="")
        if not self.save_pending(self.pending):
            self.pending.clear()
            self.status.setText("无法保存待核验状态，本次没有提交。请检查本机设置的写权限。")
            self.update_controls()
            return
        self._start("submit", "正在复核积分并提交一笔兑换…", eid=self.target_eid, score=score,
                    all_points=(mode == "all"))

    def _start(self, operation, message, **kwargs):
        self.status.setText(message)
        self.worker = ExchangeWorker(self.factory, self.token, operation, self, **kwargs)
        self.worker.finished.connect(self._on_finished)
        self.update_controls()
        self.worker.start()

    def _show_snapshot(self, snapshot):
        self.available = snapshot["available"]
        chosen = self.target_eid or (self.wallet.currentData() or {}).get("eid")
        self.wallet.clear()
        for entry in snapshot["wallets"]:
            self.wallet.addItem("%s（端点 %s）" % (entry.get("name") or "未命名钱包", entry["eid"]), entry)
        self.wallet.setCurrentIndex(next((index for index in range(self.wallet.count())
                                          if self.wallet.itemData(index)["eid"] == chosen), -1))

    def _on_finished(self):
        worker = self.worker
        result, operation = worker.result, worker.operation
        self.worker = None
        worker.deleteLater()
        state = result.get("state")
        if "wallets" in result:
            self._show_snapshot(result)
            message = ("请选择钱包和档位。" if result["wallets"] else "未找到可选择的钱包，请到官方 App 核对。")
        else:
            snapshot = result.get("snapshot")
            if snapshot is not None:
                self._show_snapshot(snapshot)
            if state == "completed":
                self.pending.clear()
                self.save_pending(self.pending)
                self.completed = self.attempted = True
                note = "积分和钱包已刷新。" if snapshot is not None else "刷新未完成，请到账号页或官方 App 核对。"
                message = "账单 %s 已确认完成。%s" % (result["bill_id"], note)
            elif state == "pending":
                self.attempted = True
                self.pending.update(eid=self.target_eid, bill_id=result.get("bill_id", ""))
                self.save_pending(self.pending)
                message = self.pending_message()
            else:
                if operation == "submit":
                    self.pending.clear()
                    self.save_pending(self.pending)
                if operation == "load" or state in ("unavailable", "expired"):
                    self.available = None
                message = {
                    "rejected": "服务端未接受兑换（代码 %s）。请核对官方规则及当前档位。" % result.get("code"),
                    "expired": "App 登录态已过期，请关闭后重新登录 App 通道。",
                    "unavailable": "目标钱包已不可选，本次没有提交。请刷新后重选。",
                    "insufficient": "可用积分不足或未查到，本次没有提交。",
                    "changed": "可兑积分已变化，已重新计算，本次没有提交。请核对新金额后再确认。",
                    "read_error": "未能查询积分或钱包，本次没有提交。请刷新后再试。",
                }.get(state, "无法读取兑换结果，请核对官方记录。")
        self.status.setText(message)
        self.update_controls()

    def reject(self):
        if self.worker is None:
            super().reject()

    def closeEvent(self, event):
        if self.worker is not None:
            event.ignore()
        else:
            super().closeEvent(event)
