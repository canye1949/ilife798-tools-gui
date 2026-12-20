# -*- coding: utf-8 -*-
"""三个主页面：跑批、账号、设置。

页面只负责「摆控件 + 接信号」，业务一律走 ilife798_gui_workers 里的 Worker。
"""

from __future__ import annotations

import hashlib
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

import ilife798_balance as balance
import ilife798_batch as batch
import ilife798_power as power
import ilife798_reports as reports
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
    BatchWorker,
    InfoWorker,
    ScriptWorker,
    load_accounts_from,
    points_delta,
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


class BatchPage(QWidget):
    """跑批页：配置 → 跑 → 结果表 → 积分增量表。"""

    sig_log = Signal(str, str)
    sig_status = Signal(str)

    def __init__(self, source: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.source = source
        self.settings = QSettings("ilife798", "gui")
        self.worker: Optional[BatchWorker] = None
        self.results: List[object] = []
        self._started_at = 0.0
        self._total = 0
        self._done = 0
        self._dry_run = False
        self._shutdown_after = False

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 18)
        root.setSpacing(14)

        header = PageHeader("跑批", "按账号并发跑积分任务，结束后自动给出积分增量")
        self.report_button = ghost_button("打开报告目录")
        self.report_button.clicked.connect(self.open_reports)
        header.add_action(self.report_button)
        root.addWidget(header)

        stats = QHBoxLayout()
        stats.setSpacing(10)
        self.tile_accounts = StatTile("账号", "0")
        self.tile_gained = StatTile("本轮积分", "0", "accent")
        self.tile_verified = StatTile("已核验", "0/0", "ok")
        self.tile_elapsed = StatTile("耗时", "-")
        for tile in (self.tile_accounts, self.tile_gained, self.tile_verified, self.tile_elapsed):
            stats.addWidget(tile)
        stats.addStretch(1)
        root.addLayout(stats)

        config = Card("运行设置")
        config.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        root.addWidget(config)

        source_row = QHBoxLayout()
        source_row.setSpacing(8)
        source_row.addWidget(QLabel("账号源"))
        self.source_edit = QLineEdit(source)
        self.source_edit.setPlaceholderText("C:/ilife798/accounts.json（可逗号分隔多个，也认 backup.json）")
        source_row.addWidget(self.source_edit, 1)
        browse = ghost_button("选择…")
        browse.clicked.connect(self.pick_source)
        source_row.addWidget(browse)
        config.add_layout(source_row)

        option_row = QHBoxLayout()
        option_row.setSpacing(14)
        option_row.addWidget(QLabel("并发"))
        self.workers_spin = QSpinBox()
        self.workers_spin.setRange(1, batch.MAX_CONCURRENCY)
        self.workers_spin.setValue(batch.DEFAULT_CONCURRENCY)
        option_row.addWidget(self.workers_spin)
        option_row.addWidget(QLabel("模式"))
        self.mode_combo = QComboBox()
        self.mode_combo.addItems(["按账号并发", "按 uid 串行"])
        option_row.addWidget(self.mode_combo)
        option_row.addWidget(QLabel("单任务轮次上限"))
        self.rounds_spin = QSpinBox()
        self.rounds_spin.setRange(0, 100)
        self.rounds_spin.setSpecialValueText("不限")
        option_row.addWidget(self.rounds_spin)
        self.dry_check = QCheckBox("dry-run（只打印计划，不发写请求）")
        option_row.addWidget(self.dry_check)
        option_row.addStretch(1)
        self.start_button = primary_button("开始跑批")
        self.start_button.clicked.connect(self.start_batch)
        option_row.addWidget(self.start_button)
        self.stop_button = danger_button("停止")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.stop_batch)
        option_row.addWidget(self.stop_button)
        config.add_layout(option_row)

        # 跑完关机：勾选状态记在 QSettings 里，下次打开还在；
        # 一轮跑批中取消勾选 = 本轮不关机（已跑一半再勾上不会追加，避免误关）。
        power_row = QHBoxLayout()
        power_row.setSpacing(8)
        self.shutdown_check = QCheckBox("跑完自动关机")
        self.shutdown_check.setChecked(bool(self.settings.value("shutdown_after_batch", False, bool)))
        self.shutdown_check.setToolTip(power.describe(power.DEFAULT_DELAY_SECONDS))
        power_row.addWidget(self.shutdown_check)
        self.shutdown_hint = QLabel(power.describe(power.DEFAULT_DELAY_SECONDS) + "；被停止 / dry-run 不关")
        self.shutdown_hint.setObjectName("CardHint")
        power_row.addWidget(self.shutdown_hint)
        power_row.addStretch(1)
        config.add_layout(power_row)

        progress_row = QHBoxLayout()
        progress_row.setSpacing(10)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.setFormat("空闲")
        progress_row.addWidget(self.progress, 1)
        self.progress_label = QLabel("")
        self.progress_label.setObjectName("CardHint")
        progress_row.addWidget(self.progress_label)
        config.add_layout(progress_row)

        # 一张表说清「本轮跑了什么」和「比上次多了多少」：
        # 以前是两张各占一半高度的表，同一批账号在上下两处重复出现，屏幕不够用。
        self.result_card = Card("本轮结果", "状态/获得/说明来自本轮跑批；当前/上次/增量对比上次基线")
        self.result_table = make_table(
            ["账号", "通道", "状态", "获得", "累计", "上次", "增量", "说明"], stretch_column=7
        )
        self.result_card.add(self.result_table, 1)
        # 表格拿全部剩余高度：配置卡固定高度，表格自己伸缩
        root.addWidget(self.result_card, 1)

    # ------------------------------------------------------------ 交互

    def set_source(self, source: str) -> None:
        self.source = source
        self.source_edit.setText(source)

    def pick_source(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择账号文件", os.path.dirname(self.source_edit.text()) or "C:/ilife798",
            "账号文件 (*.json);;所有文件 (*.*)",
        )
        if path:
            self.source_edit.setText(path.replace("\\", "/"))

    def open_reports(self) -> None:
        path = reports.resolve_dir()
        try:
            os.makedirs(path, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        except Exception as exc:
            self.sig_log.emit("打开报告目录失败：%s" % exc, "err")

    def start_batch(self) -> None:
        # 上一轮跑完时 worker 已被 deleteLater 回收，isRunning() 会抛 RuntimeError；
        # 走 worker_running 才不会把第二次「开始跑批」卡死。
        if worker_running(self.worker):
            self.sig_log.emit("上一轮还在跑，等它结束再开始", "warn")
            return
        self.release_worker()
        source = self.source_edit.text().strip()
        if not source:
            self.sig_log.emit("先填账号源", "err")
            return
        try:
            accounts = load_accounts_from(source)
        except Exception as exc:
            self.sig_log.emit("读账号失败：%s" % exc, "err")
            return
        if not accounts:
            self.sig_log.emit("账号源里没有可用账号（缺 uid 或 token）", "err")
            return

        # 一天一次 + 每日增量目标：今天跑过且达标才跳过；跑过但没拿到
        # 小程序 100 / App 200 / 双端 300（左右按 90%）的账号放回本轮重跑。
        quota_paths = [part.strip().strip('"') for part in source.replace(";", ",").split(",") if part.strip()]
        quota_paths = [path for path in quota_paths if os.path.isfile(path)]
        uids = [str(a.get("uid") or "") for a in accounts]
        ran = set()
        short = []
        try:
            import ilife798_quota as quota
            ran = set(quota.filter_ran_today(quota_paths, uids))
            short = list(quota.ran_today_unmet(quota_paths, uids))
        except Exception as exc:
            self.sig_log.emit("配额模块不可用，跳过「今天已跑」过滤：%s" % exc, "warn")
        if short:
            short_names = [str(a.get("name") or a.get("phone") or a.get("uid") or "?")
                           for a in accounts if str(a.get("uid") or "") in short]
            self.sig_log.emit("今天跑过但未达每日增量目标，重新执行 %d 个：%s"
                              % (len(short_names), "、".join(short_names)), "warn")
        if ran:
            names = [str(a.get("name") or a.get("phone") or a.get("uid") or "?")
                     for a in accounts if str(a.get("uid") or "") in ran]
            self.sig_log.emit("今天已经达标，跳过 %d 个：%s（明天再跑）" % (len(names), "、".join(names)), "warn")
            accounts = [a for a in accounts if str(a.get("uid") or "") not in ran]
            short = [uid for uid in short if uid not in ran]
            if not accounts:
                self.sig_log.emit("本轮没有可跑账号：全部都在今天达标了（配额按天算，一天一次）", "err")
                return
        self._quota_paths = quota_paths

        self.source = source
        self.results = []
        self._total = len(accounts)
        self._done = 0
        self._started_at = time.time()
        fill_table(self.result_table, [])
        self.tile_accounts.set_value(str(len(accounts)))
        self.tile_gained.set_value("0", "accent")
        self.tile_verified.set_value("0/%d" % len(accounts))
        self.tile_elapsed.set_value("…")
        self.progress.setRange(0, len(accounts))
        self.progress.setValue(0)
        self.progress.setFormat("0/%d" % len(accounts))
        self.progress_label.setText("")
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(True)

        mode = "parallel" if self.mode_combo.currentIndex() == 0 else "sequential"
        dry = self.dry_check.isChecked()
        self._dry_run = bool(dry)
        # 本轮要不要关机以「开跑那一刻」的勾选为准；跑批中取消勾选仍然能拦住它
        self._shutdown_after = bool(self.shutdown_check.isChecked())
        self.settings.setValue("shutdown_after_batch", self._shutdown_after)
        worker = BatchWorker(
            accounts,
            workers=self.workers_spin.value(),
            mode=mode,
            dry_run=dry,
            max_rounds=self.rounds_spin.value(),
            parent=self,
        )
        worker.sig_log.connect(self.sig_log)
        worker.sig_progress.connect(self.on_progress)
        worker.sig_account_start.connect(self.on_account_start)
        worker.sig_account_done.connect(self.on_account_done)
        worker.sig_done.connect(self.on_done)
        # finished 一定要接自己的收尾：只挂 deleteLater 的话，页面上的 self.worker 会变成
        # 一个指向已销毁 C++ 对象的空壳，下一次点「开始跑批」就炸在这儿。
        worker.finished.connect(lambda w=worker: self.on_worker_finished(w))
        self.worker = worker
        self.sig_log.emit("开始跑批：%d 个账号 · %s · 并发 %d%s" % (
            len(accounts), "串行" if mode == "sequential" else "并发",
            self.workers_spin.value(), " · dry-run" if dry else ""), "accent")
        self.sig_status.emit("跑批中…")
        worker.start()

    def stop_batch(self) -> None:
        if worker_running(self.worker):
            self.worker.request_stop()
            self.stop_button.setEnabled(False)
            self.sig_log.emit("已请求停止（当前任务收尾后退出）", "warn")
        else:
            self.stop_button.setEnabled(False)

    def release_worker(self) -> None:
        """丢掉上一次的线程壳子：引用留着，下一轮判断 isRunning() 就会抛 RuntimeError。"""
        worker = self.worker
        self.worker = None
        if worker is None:
            return
        try:
            worker.deleteLater()
        except RuntimeError:
            pass

    def on_worker_finished(self, worker) -> None:
        """线程真正退出后的收尾：清引用、把按钮复位，保证「再点一次能重新开始」。

        只认「当前这一轮」的线程：上一轮的 finished 迟到（比如刚点了开始又收到旧信号）时
        直接忽略，别把新一轮的按钮状态按回「空闲」。
        """
        if self.worker is not worker:
            try:
                worker.deleteLater()
            except RuntimeError:
                pass
            return
        self.worker = None
        try:
            worker.deleteLater()
        except RuntimeError:
            pass
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        if self._done == 0:
            # 一个账号都没跑完就退出（启动即失败/启动即被停）：进度条别留在「跑批中」的样子
            self.progress.setFormat("空闲")
            self.progress.setValue(0)

    # ------------------------------------------------------------ 回调

    def on_account_start(self, index: int, total: int, label: str) -> None:
        self.progress_label.setText("正在跑 %s（%d/%d）" % (label, index, total))

    def on_progress(self, progress) -> None:
        text = progress.text(None) if hasattr(progress, "text") else str(progress)
        self.progress_label.setText(text)

    def on_account_done(self, result, index: int, total: int) -> None:
        self.results.append(result)
        self._done += 1
        self.progress.setValue(min(self._done, self._total))
        self.progress.setFormat("%d/%d" % (self._done, self._total))
        gained = int(getattr(result, "gained", 0) or 0)
        verified = bool(getattr(result, "verified", False))
        # 状态色只用于「值得注意」的结果：成功绿、无新增用主题灰白、未核验用主题白。
        # 未核验以前是橙色（warn），在深底上像报错，其实它只是「没拿到到账回执」，不是失败。
        if verified and gained > 0:
            state_text, tone, log_tone = "成功", "ok", "ok"
        elif verified:
            state_text, tone, log_tone = "无新增", "fg_dim", "info"
        else:
            state_text, tone, log_tone = "未核验", "fg", "warn"
        row = self.result_table.rowCount()
        self.result_table.insertRow(row)
        values = [
            str(getattr(result, "label", "")),
            str(getattr(result, "channel", "") or "-"),
            state_text,
            "+%d" % gained if gained else "0",
            _fmt(getattr(result, "total", None)),
            "-",                       # 上次基线：跑完算增量时回填
            "-",                       # 增量：同上
            str(getattr(result, "message", "")),
        ]
        colors = [None, None, tone, "ok" if gained else None, None, None, None, None]
        from ilife798_gui_widgets import set_row
        set_row(self.result_table, row, values, colors)
        self.result_table.scrollToBottom()
        self.tile_gained.set_value(str(sum(int(getattr(r, 'gained', 0) or 0) for r in self.results)), "accent")
        self.tile_verified.set_value("%d/%d" % (
            sum(1 for r in self.results if getattr(r, "verified", False)), self._total))
        self.sig_log.emit("%s → %s" % (getattr(result, 'label', ''), getattr(result, 'message', '')), log_tone)

    def merge_delta_rows(self, rows) -> None:
        """把增量结果按 uid 回填到本轮结果表的「上次 / 增量」两列。

        行序以跑批完成顺序为准（结果表本来就是这么排），这里只补数值；
        uid 不出现在界面上（hex 串太宽），靠 self.results 的下标对应。
        """
        by_uid = {str(row.get("uid") or ""): row for row in rows}
        for index in range(min(self.result_table.rowCount(), len(self.results))):
            uid = str(getattr(self.results[index], "uid", "") or "")
            row = by_uid.get(uid)
            if row is None:
                continue
            delta = row.get("delta")
            status = str(row.get("status") or "")
            tone = {"UP": "ok", "DOWN": "err", "ERROR": "warn", "NEW": "accent"}.get(status)
            set_cell(self.result_table, index, 5, _fmt(row.get("previous_total")))
            set_cell(self.result_table, index, 6,
                     ("%+d" % delta) if delta is not None else "-", tone)

    def on_done(self, results, stopped: bool, error: str) -> None:
        try:
            self._handle_done(results, stopped, error)
        finally:
            # 关机放在最后：报告 / 增量 / 基线全部落盘后才安排，关机不打断任何落盘
            self._shutdown_if_requested(stopped=stopped, error=error)

    def _shutdown_if_requested(self, stopped: bool = False, error: str = "") -> None:
        """跑完关机：只在本轮真的跑完时执行，关错了没法撤销。

        跳过的情况一律写日志，别让用户以为「点了没反应」。
        """
        if not getattr(self, "_shutdown_after", False):
            return
        if not self.shutdown_check.isChecked():
            self.sig_log.emit("已取消「跑完自动关机」：本轮不关机", "info")
            return
        if getattr(self, "_dry_run", False):
            self.sig_log.emit("dry-run：不执行关机（真跑才会关）", "info")
            return
        if error:
            self.sig_log.emit("跑批出错，不自动关机", "warn")
            return
        if stopped:
            self.sig_log.emit("本轮是被停止的，不自动关机（确实要关：shutdown /s /t 60）", "warn")
            return
        if not self.results:
            self.sig_log.emit("本轮一个号都没跑，不自动关机", "warn")
            return
        result = power.shutdown(power.DEFAULT_DELAY_SECONDS, log=lambda message: self.sig_log.emit(message, "warn"))
        if result.get("ok"):
            self.sig_status.emit("已安排关机")
            self.sig_log.emit("跑批结束 → 已在 %d 秒后关机（取消：shutdown /a）"
                              % power.DEFAULT_DELAY_SECONDS, "warn")
        else:
            self.sig_log.emit("自动关机失败：%s" % result.get("error"), "err")

    def _handle_done(self, results, stopped: bool, error: str) -> None:
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        elapsed = time.time() - self._started_at
        self.tile_elapsed.set_value("%.1fs" % elapsed)
        self.sig_status.emit("就绪")
        if error:
            self.progress.setFormat("失败")
            return
        if stopped:
            self.progress.setFormat("已停止")
        else:
            self.progress.setFormat("完成")
            self.progress.setValue(self._total)
        if not results:
            return
        # 一天一次：真实跑完才记 last_run（dry-run 不记，明天照常能跑）
        if not getattr(self, "_dry_run", False):
            # 先把本轮拿到（已核验）的增量记进今日账本：今天没达标的号下次会被重新执行
            try:
                import ilife798_daily as daily
                daily.record(results)
            except Exception as exc:
                self.sig_log.emit("记录今日增量失败：%s" % exc, "warn")
            try:
                import ilife798_quota as quota
                marked = quota.mark_ran(getattr(self, "_quota_paths", []),
                                        [str(getattr(r, "uid", "") or "") for r in results])
                if marked.get("marked"):
                    self.sig_log.emit("记下今天已跑 %d 个（明天自动恢复）" % len(marked["marked"]), "info")
            except Exception as exc:
                self.sig_log.emit("记录今天已跑失败：%s" % exc, "warn")
        # 兜底：万一某个跑法没逐条回调（历史 bug：并发模式只在最后 return），
        # 这里按最终 results 补齐表格行 —— 表格绝不允许「跑完了还是空的」。
        if self.result_table.rowCount() == 0:
            self.results = list(results)
            for index, item in enumerate(results, start=1):
                self.on_account_done(item, index, len(results))
        # 跑完把增量回填进同一张表（不再单开一张表），并写回基线
        try:
            rows, summary = points_delta(results)
        except Exception as exc:
            self.sig_log.emit("算积分增量失败：%s" % exc, "warn")
            return
        self.merge_delta_rows(rows)
        self.sig_log.emit(balance.summary_line(rows), "ok")


class AccountsPage(QWidget):
    """账号页：清单 + 联网积分 + 登录 / 删除 / 改配额。"""

    sig_log = Signal(str, str)
    sig_status = Signal(str)

    HEADERS = ["#", "账号", "uid", "通道", "手机", "到期", "今日", "可用积分", "钱包", "备注"]

    def __init__(self, source: str = "", parent: Optional[QWidget] = None,
                 settings: Optional[QSettings] = None) -> None:
        super().__init__(parent)
        # 账号页自己记「查积分用哪个账号文件」，与跑批页的源互不影响
        self.settings = settings or QSettings("ilife798", "gui")
        self.source = source
        self.accounts: List[Dict[str, object]] = []
        self.raw_entries: Dict[str, Dict[str, object]] = {}
        self.paths: List[str] = []
        self.info_results: List[Dict[str, object]] = []
        self.info_worker: Optional[InfoWorker] = None
        self.exchange_pending = {}  # 当前会话中，同一账号的未决兑换不能再次提交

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
        self.batch_exchange_button = ghost_button("全部账号兑换")
        self.batch_exchange_button.setToolTip("预览当前账号来源的全部账号（不受搜索筛选影响）")
        self.batch_exchange_button.clicked.connect(self.open_batch_exchange)
        header.add_action(self.batch_exchange_button)
        root.addWidget(header)

        # 查积分用哪份 accounts.json：本页独立一份，选完不影响跑批页
        source_row = QHBoxLayout()
        source_row.setSpacing(8)
        source_row.addWidget(QLabel("账号文件"))
        self.source_edit = QLineEdit(source)
        self.source_edit.setPlaceholderText("C:/ilife798/accounts.json（可逗号分隔多个，也认 backup.json）")
        self.source_edit.setToolTip("只影响本页：清单 / 查积分 / 登录 / 改配额；跑批页用自己那份")
        self.source_edit.editingFinished.connect(self.apply_source_edit)
        source_row.addWidget(self.source_edit, 1)
        self.pick_button = ghost_button("选择…")
        self.pick_button.setToolTip("选另一份 accounts.json 来看/查积分，跑批页那份不动")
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
        self.table = make_table(self.HEADERS, stretch_column=9)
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
        self.exchange_button = ghost_button("积分兑换")
        self.exchange_button.setToolTip("选中已登录 App 通道的账号后，查询钱包并确认单笔兑换")
        self.exchange_button.setEnabled(False)
        self.exchange_button.clicked.connect(self.open_exchange)
        actions.addWidget(self.exchange_button)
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
        self.sig_log.emit("账号页改用：%s（跑批页不受影响）" % (value or "(空)"), "accent")

    def pick_source(self) -> None:
        """挑一份 accounts.json 专门用来查积分 / 管账号，跑批页的源保持不变。"""
        start = os.path.dirname(self.source_edit.text()) or "C:/ilife798"
        path, _ = QFileDialog.getOpenFileName(
            self, "选择账号文件", start, "账号文件 (*.json);;所有文件 (*.*)")
        if not path:
            return
        self.set_source(path.replace("\\", "/"))
        self.sig_log.emit("账号页改用：%s（跑批页不受影响）" % self.source, "accent")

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
        try:
            import ilife798_daily as daily
            daily_ledger = daily.load_ledger()
        except Exception:
            daily = None
            daily_ledger = None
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
            if quota.ran_today(raw):
                today_text = "已跑"
                if daily is not None:
                    try:
                        st = daily.status_of(raw, daily_ledger)
                        if st["met"]:
                            today_text = "已达标 %d/%d" % (st["gained"], st["target"]) if st["target"] else "已跑"
                        else:
                            today_text = "未达标 %d/%d" % (st["gained"], st["target"])
                    except Exception:
                        today_text = "已跑"
            else:
                today_text = "可跑"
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
                today_text,
                available_text,
                _fmt(wallet),
                note,
            ])
            row_colors: List[Optional[str]] = [None] * len(rows[-1])
            if dead:
                row_colors = ["err"] * len(rows[-1])
            elif days is not None and days <= 3:
                row_colors[5] = "warn"
            elif today_text == "已跑":
                row_colors[6] = "fg_dim"
            if available is not None and not dead:
                row_colors[7] = "ok"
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
        account = self.current_account()
        has = account is not None
        for button in (self.login_button, self.quota_button, self.channel_button,
                       self.copy_button, self.delete_button):
            button.setEnabled(has)
        self.exchange_button.setEnabled(bool((account or {}).get("app_token")))

    def exchange_record(self, uid):
        key = "exchange_pending/" + hashlib.sha256(uid.encode("utf-8")).hexdigest()
        self.settings.sync()
        saved = self.settings.value(key)
        pending = self.exchange_pending.setdefault(uid, dict(saved) if isinstance(saved, dict) else {})

        def save_pending(record):
            if record:
                self.settings.setValue(key, dict(record))
            else:
                self.settings.remove(key)
            self.settings.sync()
            ok = self.settings.status() == QSettings.Status.NoError
            if ok:
                self.exchange_pending[uid] = dict(record)
            return ok

        return pending, save_pending

    def open_batch_exchange(self) -> None:
        from ilife798_gui_exchange import BatchExchangeDialog

        self.apply_source_edit()
        accounts = [{"uid": str(account.get("uid") or ""),
                     "token": str(account.get("app_token") or "").strip(),
                     "label": "%s（UID %s）" % (store.label_of(account), account.get("uid") or "—")}
                    for account in self.accounts]
        if not accounts:
            QMessageBox.information(self, "全部账号兑换", "当前账号来源没有可预览的账号。")
            return
        dialog = BatchExchangeDialog(accounts, self.exchange_record, parent=self)
        self.run_exchange_dialog(dialog)

    def open_exchange(self) -> None:
        from ilife798_gui_exchange import ExchangeDialog

        account = self.current_account() or {}
        token = str(account.get("app_token") or "").strip()
        uid = str(account.get("uid") or "")
        if not token or not uid:
            return
        pending, save_pending = self.exchange_record(uid)
        dialog = ExchangeDialog("%s（UID %s）" % (store.label_of(account), uid),
                                token, parent=self, pending=pending, save_pending=save_pending)
        self.run_exchange_dialog(dialog)

    def run_exchange_dialog(self, dialog) -> None:
        dialog.exec()
        if dialog.attempted:
            # Cached account rows can be stale after a write, including an unconfirmed one.
            self.info_results = []
            self.render()
        dialog.deleteLater()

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


class SettingsPage(QWidget):
    """设置页：路径、并发默认值、自检/probe 入口、关于。"""

    sig_log = Signal(str, str)
    sig_source_changed = Signal(str)

    def __init__(self, source: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.settings = QSettings("ilife798", "gui")
        self.source = source
        self.script_worker: Optional[ScriptWorker] = None

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 18)
        root.setSpacing(14)
        root.addWidget(PageHeader("设置", "路径与默认值；自检和 probe 的结果直接进日志面板"))

        path_card = Card("路径")
        root.addWidget(path_card)
        source_row = QHBoxLayout()
        source_row.addWidget(QLabel("默认账号源"))
        self.source_edit = QLineEdit(self.settings.value("source", source, str))
        source_row.addWidget(self.source_edit, 1)
        save_source = ghost_button("保存")
        save_source.clicked.connect(self.save_source)
        source_row.addWidget(save_source)
        path_card.add_layout(source_row)

        report_row = QHBoxLayout()
        report_row.addWidget(QLabel("报告目录"))
        self.report_edit = QLineEdit(reports.resolve_dir())
        self.report_edit.setReadOnly(True)
        report_row.addWidget(self.report_edit, 1)
        path_card.add_layout(report_row)

        keep_row = QHBoxLayout()
        keep_row.addWidget(QLabel("报告保留份数"))
        self.keep_spin = QSpinBox()
        self.keep_spin.setRange(0, 999)
        self.keep_spin.setValue(int(self.settings.value("reports_keep", reports.DEFAULT_KEEP)))
        self.keep_spin.setSpecialValueText("不限")
        keep_row.addWidget(self.keep_spin)
        save_keep = ghost_button("保存")
        save_keep.clicked.connect(self.save_keep)
        keep_row.addWidget(save_keep)
        keep_row.addStretch(1)
        path_card.add_layout(keep_row)

        health_card = Card("自检", "都是只读操作：probe 打一次网关，selftest 跑离线用例")
        root.addWidget(health_card)
        health_row = QHBoxLayout()
        health_row.setSpacing(8)
        probe = ghost_button("网关 / 盐 / token 探测")
        probe.clicked.connect(lambda: self.run_script(["probe"]))
        health_row.addWidget(probe)
        selftest = ghost_button("跑离线自检")
        selftest.clicked.connect(lambda: self.run_script(["selftest"]))
        health_row.addWidget(selftest)
        health_row.addStretch(1)
        health_card.add_layout(health_row)

        about_card = Card("关于")
        root.addWidget(about_card)
        about = QLabel(
            "ILife798 PC · PySide6 界面<br>"
            "协议与签名来自 <a href='https://github.com/ilife798/ilife798'>ilife798/ilife798</a>（慧生活 798 三方端），"
            "原项目也感谢 <a href='https://github.com/Jursin'>Jursin</a> 的工作。<br>"
            "界面只是壳子：登录、跑批、到账核验的业务代码和 CLI 完全共用。"
        )
        about.setWordWrap(True)
        about.setObjectName("CardHint")
        about.setOpenExternalLinks(True)
        about_card.add(about)

        lib_row = QHBoxLayout()
        lib_row.addWidget(QLabel("版本"))
        from PySide6 import __version__ as pyside_version
        from PySide6.QtCore import qVersion
        lib_row.addWidget(QLabel("PySide6 %s · Qt %s · Python %s" % (
            pyside_version, qVersion(), sys.version.split()[0])))
        lib_row.addStretch(1)
        about_card.add_layout(lib_row)

        root.addStretch(1)

    def save_source(self) -> None:
        value = self.source_edit.text().strip()
        self.settings.setValue("source", value)
        self.sig_source_changed.emit(value)
        self.sig_log.emit("默认账号源已保存：%s" % value, "ok")

    def save_keep(self) -> None:
        self.settings.setValue("reports_keep", self.keep_spin.value())
        self.sig_log.emit("报告保留份数：%d" % self.keep_spin.value(), "ok")

    def run_script(self, argv: List[str]) -> None:
        if worker_running(self.script_worker):
            self.sig_log.emit("上一个自检还在跑", "warn")
            return
        script = os.path.join(HERE, "ilife798_pc.py")
        command = [sys.executable, script] + argv
        self.sig_log.emit("执行：%s" % " ".join(command[1:]), "accent")
        worker = ScriptWorker(command, parent=self)
        worker.sig_log.connect(self.sig_log)
        worker.sig_done.connect(lambda code: self.sig_log.emit(
            "自检结束，退出码 %d" % code, "ok" if code == 0 else "err"))
        worker.finished.connect(worker.deleteLater)
        self.script_worker = worker
        worker.start()
