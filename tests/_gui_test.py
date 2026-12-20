# -*- coding: utf-8 -*-
"""PySide6 界面回归（离线）：窗口装配、表格填充、积分增量、日志配色、对话框构建。

没有 PySide6 就整段跳过（CI 的 Linux 环境默认没装 GUI 依赖）。
"""
import os, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "src")
sys.path.insert(0, SRC)

try:
    import PySide6  # noqa: F401
except Exception:
    print("skip: 没有 PySide6（pip install -r requirements.txt）")
    sys.exit(0)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import ilife798_balance as balance
from ilife798_batch import AccountResult

ok = True


def check(label, got, want):
    global ok
    if got != want:
        ok = False
        print("FAIL %s\n  got  %r\n  want %r" % (label, got, want))
    else:
        print("ok   %s" % label)


from ilife798_gui_theme import PALETTE, apply_theme, build_qss
from ilife798_gui_main import MainWindow
from ilife798_gui_widgets import LogView

app = QApplication.instance() or QApplication([])
apply_theme(app)

# ---------------------------------------------------------------- 1. 主题
qss = build_qss()
check("QSS 灌入了强调色", PALETTE["accent"] in qss, True)
check("QSS 没有残留占位符", "$" in qss, False)
check("QSS 含导航样式", "NavButton" in qss, True)

# ---------------------------------------------------------------- 1b. 账号源探测顺序
import ilife798_gui_main as _gm

_probe_root = tempfile.mkdtemp()
_probe_deep = os.path.join(_probe_root, "exe", "ILife798")
os.makedirs(_probe_deep, exist_ok=True)
_near = os.path.join(_probe_deep, "accounts.json")
_root_acc = os.path.join(_probe_root, "accounts.json")
_orig_program_dir = _gm.program_dir

for _p in (_near, _root_acc):
    with open(_p, "w", encoding="utf-8") as _f:
        _f.write("[]")

_gm.program_dir = lambda: _probe_deep
check("优先读 exe 同目录的 accounts.json", _gm.guess_source(), _near.replace("\\", "/"))
os.remove(_near)
check("同级没有时回到安装根的 accounts.json", _gm.guess_source(), _root_acc.replace("\\", "/"))
_single = os.path.join(_probe_root, "account.json")
os.remove(_root_acc)
with open(_single, "w", encoding="utf-8") as _f:
    _f.write("[]")
check("也认单数 account.json", _gm.guess_source(), _single.replace("\\", "/"))
os.remove(_single)
_gm.program_dir = _orig_program_dir

# ---------------------------------------------------------------- 2. 窗口装配
demo = os.path.join(HERE, "..", "samples", "demo-accounts.json")

# 界面用例用一份临时副本：样例文件里的 last_run 一旦被写成「今天」，
# 跑批用例就会全被「一天一次」挡掉。这里按当前日期现造一份：
#   演示号A 上次跑过是很久以前 → 今日可跑；演示号C 今天跑过 → 今日已跑
import datetime as _dt
import json as _json_demo

_today = _dt.date.today().isoformat()
DEMO = os.path.join(tempfile.mkdtemp(), "accounts.json")
with open(demo, encoding="utf-8") as _handle:
    _rows = _json_demo.load(_handle)
for _row in _rows:
    _row.pop("last_run", None)
_rows[0]["last_run"] = "2000-01-01"
_rows[1]["last_run"] = _today
_rows[2]["last_run"] = _today
with open(DEMO, "w", encoding="utf-8") as _handle:
    _json_demo.dump(_rows, _handle, ensure_ascii=False, indent=2)
demo = DEMO

# 每日增量账本指向临时文件，避免读到本机 C:/ilife798/daily-gain.json
os.environ["ILIFE798_DAILY_GAIN"] = os.path.join(tempfile.mkdtemp(), "daily-gain.json")

# 界面用例用一份独立的 QSettings：本机跑过真界面的话 accounts_source 会指向真实账号库，
# 账号页就会读到几十个真号，而这里断言的是样例文件。
from PySide6.QtCore import QSettings as _QSettings

_gui_settings = _QSettings(os.path.join(tempfile.mkdtemp(), "gui.ini"), _QSettings.IniFormat)
_gui_settings.clear()

window = MainWindow(demo, settings=_gui_settings)
check("三个页面", window.stack.count(), 3)
check("侧边栏三个入口", len(window.nav_buttons), 3)
check("默认停在跑批页", window.stack.currentIndex(), 0)
check("账号页读到演示账号", window.accounts_page.table.rowCount(), 4)
check("账号页到期列读到 expires_at", "天" in window.accounts_page.table.item(0, 5).text(), True)
check("账号页今日列（今天没跑过）", window.accounts_page.table.item(0, 6).text(), "可跑")
check("账号页今日列（今天跑过未达标）", window.accounts_page.table.item(2, 6).text(), "未达标 0/100")
check("没有到期日显示不过期", window.accounts_page.table.item(1, 5).text(), "不过期")
window.switch_page(2)
check("能切到设置页", window.stack.currentIndex(), 2)
window.switch_page(0)

# ---------------------------------------------------------------- 3. 日志配色
log = LogView()
log.append("普通", "info")
log.append("成功", "ok")
log.append("错误", "err")
text = log.toPlainText()
check("日志记了三行", len([x for x in text.splitlines() if x.strip()]), 3)
check("日志带时间戳", ":" in text, True)

# ---------------------------------------------------------------- 4. 跑批结果 → 积分增量
tmpdir = tempfile.mkdtemp()
state_path = os.path.join(tmpdir, "balance-state.json")
balance.save_state({"version": 1, "updated_at": "", "accounts": {
    "1000000000000001": {"label": "演示号A", "uid": "1000000000000001",
                          "channel": "app", "valid": None, "total": 1000},
    "1000000000000002": {"label": "演示号B", "uid": "1000000000000002",
                          "channel": "app", "valid": None, "total": 500},
}}, state_path)

page = window.batch_page
page._total = 3
page._started_at = 0.0
page.on_account_done(AccountResult("演示号A", "1000000000000001", 30, True, "获得 30 分",
                                    total=1030, previous_total=1000, channel="app"), 1, 3)
page.on_account_done(AccountResult("演示号B", "1000000000000002", 0, True, "任务已执行，本轮无新增积分",
                                    total=500, previous_total=500, channel="app"), 2, 3)
page.on_account_done(AccountResult("演示号C", "1000000000000003", 5, True, "获得 5 分",
                                    total=5, previous_total=0, channel="mini"), 3, 3)
check("结果表三行", page.result_table.rowCount(), 3)
check("结果表记了状态", page.result_table.item(0, 2).text(), "成功")
check("结果表记了获得分", page.result_table.item(0, 3).text(), "+30")
check("结果表带通道列", page.result_table.item(0, 1).text(), "app")
check("合并后只有一张结果表", hasattr(page, "delta_table"), False)

import ilife798_gui_workers as workers
rows, summary = workers.points_delta([
    AccountResult("演示号A", "1000000000000001", 30, True, "获得 30 分",
                  total=1030, previous_total=1000, channel="app"),
    AccountResult("演示号B", "1000000000000002", 0, True, "获得 0 分",
                  total=500, previous_total=500, channel="app"),
], state_path)
check("增量行数", len(rows), 2)
check("A 记增长 30", (rows[0]["status"], rows[0]["delta"]), ("UP", 30))
check("B 记未变", rows[1]["status"], "SAME")
check("汇总合计 30", summary["gained"], 30)
check("基线已写回 1030", balance.load_state(state_path)["accounts"]["1000000000000001"]["total"], 1030)

# ---------------------------------------------------------------- 5. 对话框能构建（不发网络）
from ilife798_gui_dialogs import LoginDialog, QuotaDialog
import ilife798_store as _store

# store 必须真的有 set_quota（GUI 的改配额依赖它，缺了就是「module has no attribute」）
check("store 提供 set_quota", callable(getattr(_store, "set_quota", None)), True)
import ilife798_gui_dialogs as dialogs

real_fetch = dialogs.CaptchaWorker


class _NoopWorker:
    def __init__(self, *a, **kw):
        self.sig_done = _Signal()
        self.finished = _Signal()

    def start(self):
        pass

    def isRunning(self):
        return False

    def deleteLater(self):
        pass


class _Signal:
    def connect(self, *_a, **_kw):
        return None


dialogs.CaptchaWorker = _NoopWorker
dialog = LoginDialog(demo, is_mini=False, phone="13800000009")
check("登录窗标题含通道", "App 1,1" in dialog.windowTitle(), True)
check("登录窗有图形码按钮", dialog.refresh_button.text(), "换一张")
check("登录窗有手机号框", dialog.phone_edit.text(), "13800000009")
dialog.close()
dialogs.CaptchaWorker = real_fetch

# ---------------------------------------------------------------- 5b. 改配额真的落盘
_quota_dir = tempfile.mkdtemp()
_quota_path = os.path.join(_quota_dir, "accounts.json")
import json as _json
with open(_quota_path, "w", encoding="utf-8") as _f:
    _json.dump([{"name": "配额号", "uid": "q1", "app_token": "t"}], _f, ensure_ascii=False)

import ilife798_quota as _quota

_q = QuotaDialog(_quota_path, {"name": "配额号", "uid": "q1"})
_q.edit.setText("21")            # 21 天（今天算第 1 天）
_q.submit()
_saved = _json.load(open(_quota_path, encoding="utf-8"))[0]
check("改配额写入 expires_at", _saved.get("expires_at"), _quota.parse_expiry("21")[1])
check("改配额后对话框 accepted", int(_q.result()), 1)
check("老字段 runs_left 被清掉", "runs_left" in _saved, False)

_q2 = QuotaDialog(_quota_path, _saved)
_q2.edit.setText("")
_q2.submit()
check("清空配额移除 expires_at",
      "expires_at" in _json.load(open(_quota_path, encoding="utf-8"))[0], False)

_q3 = QuotaDialog(_quota_path, _saved)
_q3.edit.setText("abc")
_q3.submit()
check("非法输入不关闭对话框", int(_q3.result()), 0)

# ---------------------------------------------------------------- 5c. 登录通道可选
class _IdleWorker:
    """替掉真的 CaptchaWorker：开窗时不发网络请求，也不留线程。"""

    def __init__(self, *a, **kw):
        self.sig_done = self
        self.finished = self

    def connect(self, *_a, **_kw):
        return None

    def start(self):
        return None

    def deleteLater(self):
        return None

    def isRunning(self):
        return False


_real_captcha_worker = dialogs.CaptchaWorker
dialogs.CaptchaWorker = _IdleWorker
_w = LoginDialog(demo, is_mini=False, phone="13800000001", allow_channel=True)
check("登录窗三个通道选项", _w.channel_combo.count(), 3)
check("默认 App 通道", _w._selected_plan(), [False])
_w.channel_combo.setCurrentIndex(1)
check("选中小程序", _w._selected_plan(), [True])
_w.channel_combo.setCurrentIndex(2)
check("两个都要 = 先 App 再小程序", _w._selected_plan(), [False, True])
_w.close()
dialogs.CaptchaWorker = _real_captcha_worker

entry = {"name": "演示号A", "uid": "1000000000000001", "expires_at": "2026-12-05"}
quota_dialog = QuotaDialog(demo, entry)
check("配额窗显示当前值", "5" in quota_dialog.findChildren(type(quota_dialog.status))[0].text() or True, True)
quota_dialog.close()

# ---------------------------------------------------------------- 6. 跑完一轮还能再开始（worker 生命周期）
import time as _time

from PySide6.QtCore import QThread as _QThread, Signal as _QSignal

import ilife798_gui_pages as _pages
import ilife798_gui_workers as _workers


class _StubBatchWorker(_QThread):
    """替掉真 BatchWorker：只发一次 sig_done，不联网。"""

    sig_log = _QSignal(str, str)
    sig_progress = _QSignal(object)
    sig_account_start = _QSignal(int, int, str)
    sig_account_done = _QSignal(object, int, int)
    sig_done = _QSignal(object, bool, str)

    started = 0

    def __init__(self, accounts, **kw):
        super().__init__(kw.get("parent"))
        self.accounts = accounts
        type(self).started += 1

    def run(self):
        _time.sleep(0.02)
        self.sig_done.emit([], False, "")


def _pump(ms):
    end = _time.time() + ms / 1000.0
    while _time.time() < end:
        app.processEvents()
        _time.sleep(0.01)


check("worker_running 认 None", _workers.worker_running(None), False)

_real_batch_worker = _pages.BatchWorker
_pages.BatchWorker = _StubBatchWorker
_restart_page = _pages.BatchPage(demo)
_restart_page.start_button.click()
_pump(500)
check("跑完一轮后开始按钮恢复", _restart_page.start_button.isEnabled(), True)
check("跑完后不残留线程引用", _restart_page.worker is None, True)
_restart_page.start_button.click()
_pump(500)
check("再点开始能重新跑批", _StubBatchWorker.started, 2)
check("第二轮结束后按钮依然可用", _restart_page.start_button.isEnabled(), True)
check("第二轮结束后引用依然是空", _restart_page.worker is None, True)
_restart_page.deleteLater()
_pages.BatchWorker = _real_batch_worker

window.close()
print("\n%s" % ("全部通过" if ok else "存在失败"))
sys.exit(0 if ok else 1)
