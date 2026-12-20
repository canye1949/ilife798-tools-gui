# -*- coding: utf-8 -*-
"""GUI 跑批端到端：「本轮结果」必须真的出现行。

2026-11-24 的 bug：并发模式下 BatchRunner 不调 on_account_done，
sig_account_done 一次没发，表格永远空白。
这里直接把 _run_one 打桩（不联网），点「开始跑批」，pump 事件，断言表格出行。
"""
import datetime
import json
import os
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

try:
    import PySide6  # noqa: F401
except Exception:
    print("skip: 没有 PySide6")
    sys.exit(0)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import ilife798_batch as batch
import ilife798_gui_pages as pages
import ilife798_gui_workers as workers
from ilife798_gui_theme import apply_theme

ok = True


def check(label, got, want):
    global ok
    if got != want:
        ok = False
        print("FAIL %s\n  got  %r\n  want %r" % (label, got, want))
    else:
        print("ok   %s" % label)


app = QApplication.instance() or QApplication([])
apply_theme(app)

DEMO = os.path.join(HERE, "..", "samples", "demo-accounts.json")

# 跑批用例单独造一份「今天都没跑过」的账号表：demo-accounts.json 里有两个号
# 故意标了今天跑过（给账号页的「今日」列用），拿它跑批会被一天一次过滤掉。
TMP = tempfile.mkdtemp()
FOUR = os.path.join(TMP, "accounts.json")
with open(FOUR, "w", encoding="utf-8") as handle:
    json.dump([
        {"name": "甲", "uid": "u-1", "app_token": "t1", "expires_at": "2027-01-31", "last_run": "2026-11-20"},
        {"name": "乙", "uid": "u-2", "app_token": "t2", "expires_at": "2027-01-31"},
        {"name": "丙", "uid": "u-3", "mini_token": "t3"},
        {"name": "丁", "uid": "u-4", "app_token": "t4", "mini_token": "t4b"},
    ], handle, ensure_ascii=False)


def pump(ms):
    end = time.time() + ms / 1000.0
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


# --- 打桩：不联网，每个账号 30ms 返回一条成功结果
real_run_one = batch.BatchRunner._run_one


def fake_run_one(self, entry, show_label):
    time.sleep(0.03)
    return batch.AccountResult(
        label=str(entry.get("name") or entry.get("uid")),
        uid=str(entry.get("uid") or ""),
        gained=3, verified=True, message="获得 3 分", total=1003, channel="app",
    )


batch.BatchRunner._run_one = fake_run_one
real_delta = pages.points_delta
pages.points_delta = lambda results: ([
    {"label": getattr(r, "label", ""), "channel": "app",
     "total": getattr(r, "total", None), "previous_total": 1000,
     "delta": 3, "status": "UP", "uid": getattr(r, "uid", "")}
    for r in results
], {"gained": 3 * len(results)})

try:
    real_factory = workers.make_client_factory
    workers.make_client_factory = lambda: (lambda account: None)

    page = pages.BatchPage(FOUR)
    page.resize(1100, 700)
    page.show()
    pump(80)
    check("开始前表格是空的", page.result_table.rowCount(), 0)

    page.start_button.click()
    pump(1400)

    check("跑批后表格有行", page.result_table.rowCount(), 4)
    check("第一行有账号名", bool(page.result_table.item(0, 0).text()), True)
    check("状态列有内容", page.result_table.item(0, 2).text() in ("成功", "无新增", "未核验"), True)
    check("进度条走完", page.progress.value(), 4)
    check("开始按钮复位", page.start_button.isEnabled(), True)

    # 增量回填：打桩的 points_delta 给了 +3
    check("上次列被回填", page.result_table.item(0, 5).text(), "1000")
    check("增量列被回填", page.result_table.item(0, 6).text(), "+3")
    # 状态配色：未核验不再是橙色（warn），改成主题白；无新增用灰白
    from ilife798_gui_theme import PALETTE
    page3 = pages.BatchPage(DEMO)
    page3._total = 3
    page3._started_at = time.time()
    page3.on_account_done(batch.AccountResult("绿号", "u-ok", 5, True, "获得 5 分",
                                              total=100, channel="app"), 1, 3)
    page3.on_account_done(batch.AccountResult("灰号", "u-same", 0, True, "无新增",
                                              total=100, channel="app"), 2, 3)
    page3.on_account_done(batch.AccountResult("白号", "u-unk", 0, False, "没拿到到账回执",
                                              total=None, channel="app"), 3, 3)
    check("成功仍用绿色", page3.result_table.item(0, 2).foreground().color().name(),
          PALETTE["ok"].lower())
    check("无新增用主题灰白", page3.result_table.item(1, 2).foreground().color().name(),
          PALETTE["fg_dim"].lower())
    check("未核验用主题白（不是橙色）", page3.result_table.item(2, 2).foreground().color().name(),
          PALETTE["fg"].lower())
    check("未核验不再等于 warn 色", PALETTE["fg"].lower() != PALETTE["warn"].lower(), True)
    page3.close()

    # 兜底分支：模拟「一个 on_account_done 都没发」（老 bug 的样子），
    # on_done 必须按最终 results 自己把行补齐。
    page2 = pages.BatchPage(DEMO)
    page2._total = 2
    page2._started_at = time.time()
    page2.results = []
    fake_results = [
        batch.AccountResult("兜底A", "u-a", 1, True, "获得 1 分", total=11, channel="app"),
        batch.AccountResult("兜底B", "u-b", 2, True, "获得 2 分", total=12, channel="mini"),
    ]
    page2.on_done(fake_results, False, "")
    check("没有逐条回调时也补齐了行", page2.result_table.rowCount(), 2)
    check("兜底行有账号名", page2.result_table.item(0, 0).text(), "兜底A")
    check("兜底行有状态", page2.result_table.item(1, 2).text(), "成功")
    page2.close()

    # 一天一次：今天跑过的号不进本轮，跑完的号写回 last_run
    today = datetime.date.today().isoformat()
    TODAY_FILE = os.path.join(tempfile.mkdtemp(), "accounts.json")
    with open(TODAY_FILE, "w", encoding="utf-8") as handle:
        json.dump([
            {"name": "今天跑过", "uid": "u-run", "app_token": "t", "last_run": today},
            {"name": "今天没跑", "uid": "u-idle", "app_token": "t"},
        ], handle, ensure_ascii=False)
    import ilife798_daily as daily
    LEDGER = os.path.join(tempfile.mkdtemp(), "daily-gain.json")
    os.environ["ILIFE798_DAILY_GAIN"] = LEDGER
    daily.record([{"uid": "u-run", "gained": 200, "channel": "app"}], LEDGER)
    page4 = pages.BatchPage(TODAY_FILE)
    page4.show()
    pump(80)
    page4.start_button.click()
    pump(900)
    check("今天跑过的号被跳过", page4.result_table.rowCount(), 1)
    check("跑的是今天没跑的号", page4.result_table.item(0, 0).text(), "今天没跑")
    with open(TODAY_FILE, encoding="utf-8") as handle:
        after = {item["name"]: item for item in json.load(handle)}
    check("跑完写回 last_run", after["今天没跑"].get("last_run"), today)
    check("今天跑过的 last_run 不变", after["今天跑过"].get("last_run"), today)
    page4.close()

    page.close()
finally:
    batch.BatchRunner._run_one = real_run_one
    pages.points_delta = real_delta

print()
print("全部通过" if ok else "存在失败")
sys.exit(0 if ok else 1)
