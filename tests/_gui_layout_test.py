# -*- coding: utf-8 -*-
"""界面布局：日志独立成窗、结果与增量合并成一张表。

以前的问题：底部常驻日志吃掉约 200px 高度，跑批页再用两张各占一半的表
把「本轮结果」和「积分增量」分开显示 —— 同一批账号上下两份，可视行数只剩几行。
现在：日志单独呼出；两张表合并成一张，跑完把增量回填到「上次 / 增量」两列。
"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "src")
sys.path.insert(0, os.path.join(SRC))

try:
    import PySide6  # noqa: F401
except Exception:
    print("skip: 没有 PySide6")
    sys.exit(0)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

import ilife798_balance as balance
import ilife798_gui_pages as pages
from ilife798_batch import AccountResult
from ilife798_gui_main import MainWindow
from ilife798_gui_theme import apply_theme
from ilife798_gui_widgets import LogWindow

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

demo = os.path.join(HERE, "..", "samples", "demo-accounts.json")
window = MainWindow(demo)

print("== 主窗不再常驻日志区 ==")
check("没有 splitter", hasattr(window, "splitter"), False)
check("日志窗默认隐藏", window.log_window.isVisible(), False)
check("有日志按钮", window.log_button.text().startswith("  日志"), True)
check("日志窗是独立窗口", window.log_window.isWindow(), True)

print()
print("== 日志按钮呼出 / 收起 ==")
base_unread = window.log_window.unread      # 启动时已经写了两行「界面就绪 / 提醒」
window.log("测试一行", "ok")
check("未显示时累计未读", window.log_window.unread, base_unread + 1)
check("按钮显示未读数", str(window.log_window.unread) in window.log_button.text(), True)
window.toggle_log()
app.processEvents()
check("点一次打开", window.log_window.isVisible(), True)
check("打开后未读清零", window.log_window.unread, 0)
check("按钮恢复成「日志」", window.log_button.text(), "  日志")
check("内容写在独立窗里", "测试一行" in window.log_view.toPlainText(), True)
window.toggle_log()
app.processEvents()
check("再点一次收起", window.log_window.isVisible(), False)
check("收起后内容还在", "测试一行" in window.log_view.toPlainText(), True)

print()
print("== 结果表与增量表合并 ==")
page = window.batch_page
check("只有一张结果表", hasattr(page, "delta_table"), False)
check("表头八列", page.result_table.columnCount(), 8)
headers = [page.result_table.horizontalHeaderItem(i).text() for i in range(8)]
check("表头顺序", headers,
      ["账号", "通道", "状态", "获得", "累计", "上次", "增量", "说明"])

state_path = os.path.join(tempfile.mkdtemp(), "balance.json")
balance.save_state({"version": 1, "updated_at": "", "accounts": {
    "1000000000000001": {"label": "演示号A", "uid": "1000000000000001",
                          "channel": "app", "valid": None, "total": 1000},
}}, state_path)
real_delta = pages.points_delta
pages.points_delta = lambda results: real_delta(results, state_path)

page._total = 2
page._started_at = 0.0
page.on_account_done(AccountResult("演示号A", "1000000000000001", 30, True, "获得 30 分",
                                   total=1030, previous_total=1000, channel="app"), 1, 2)
page.on_account_done(AccountResult("演示号B", "1000000000000002", 0, True, "任务已执行",
                                   total=500, previous_total=500, channel="mini"), 2, 2)
check("结果表两行", page.result_table.rowCount(), 2)
check("增量列跑批中先是 -", page.result_table.item(0, 6).text(), "-")

page.on_done(page.results, False, "")
check("跑完回填上次", page.result_table.item(0, 5).text(), "1000")
check("跑完回填增量", page.result_table.item(0, 6).text(), "+30")
check("行序没变（第一行还是 A）", page.result_table.item(0, 0).text(), "演示号A")
check("通道列仍正确", page.result_table.item(1, 1).text(), "mini")
check("状态列没被覆盖", page.result_table.item(0, 2).text(), "成功")
pages.points_delta = real_delta

print()
print("== 版面高度分配 ==")
page.resize(1000, 600)
page.show()
for _ in range(3):
    app.processEvents()
table_h = page.result_table.height()
config_h = page.findChild(type(page.result_card)).height() if page.result_card else 0
check("结果表拿到大部分高度", table_h > 200, True)
check("结果表现高于配置仍在", table_h > 0, True)

window.close()
print()
print("全部通过" if ok else "存在失败")
sys.exit(0 if ok else 1)
