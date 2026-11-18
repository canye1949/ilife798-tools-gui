# -*- coding: utf-8 -*-
"""跑批结束自动显示积分增量：基线对比（UP / SAME / DOWN / NEW / ERROR）+ 落盘规则。

不联网：直接用 AccountResult 喂进批量收尾函数，服务端那部分由 _pc_e2e 覆盖。
"""
import contextlib, io, os, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

import ilife798_balance as balance
import ilife798_batch as batch
from ilife798_batch import AccountResult

ok = True


def check(label, got, want):
    global ok
    if got != want:
        ok = False
        print("FAIL %s\n  got  %r\n  want %r" % (label, got, want))
    else:
        print("ok   %s" % label)


def quiet(fn, *a, **kw):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn(*a, **kw)
    return buf.getvalue()


# ---------------------------------------------------------------- 1. 比较规则
prev = {"total": 1000, "channel": "app"}
check("同通道增长", balance.compare(prev, {"total": 1040, "channel": "app"}), ("UP", 40))
check("同通道未变", balance.compare(prev, {"total": 1000, "channel": "app"}), ("SAME", 0))
check("同通道下降", balance.compare(prev, {"total": 970, "channel": "app"}), ("DOWN", -30))
check("换通道按 NEW", balance.compare(prev, {"total": 1040, "channel": "mini"}), ("NEW", None))
check("没有基线按 NEW", balance.compare(None, {"total": 10, "channel": "app"}), ("NEW", None))
check("旧基线没 total 按 NEW", balance.compare({"total": None, "channel": "app"}, {"total": 10, "channel": "app"}), ("NEW", None))
check("本轮没拿到数按 ERROR", balance.compare(prev, {"total": None, "channel": "app", "error": "token 过期"}), ("ERROR", None))
check("汇总行文案", balance.summary_line([
    {"status": "UP", "delta": 40}, {"status": "SAME", "delta": 0}, {"status": "NEW", "delta": None},
]), "共 3 个账号：增长 1 · 未变 1 · 下降 0 · 首次基线 1 · 失败 0，合计 +40 分")

# ---------------------------------------------------------------- 2. 跑批收尾：写基线 + 打印增量
TMP = tempfile.mkdtemp()
STATE = os.path.join(TMP, "balance-state.json")
balance.save_state({"version": 1, "updated_at": "", "accounts": {
    "u1": {"label": "甲", "uid": "u1", "channel": "app", "valid": None, "total": 1000},
    "u2": {"label": "乙", "uid": "u2", "channel": "mini", "valid": None, "total": 500},
}}, STATE)

text = quiet(batch._report_points_delta, [
    AccountResult("甲", "u1", 30, True, "获得 30 分", total=1030, previous_total=1000, channel="app"),
    AccountResult("乙", "u2", 0, True, "任务已执行，本轮无新增积分", total=500, previous_total=500, channel="mini"),
    AccountResult("丙", "u3", 5, True, "获得 5 分", total=5, previous_total=0, channel="app"),
    AccountResult("丁", "u4", 0, False, "到账核验失败，已核验 0 分", total=None, previous_total=None, channel=""),
], STATE)
check("表头写积分增量", "积分增量" in text, True)
check("甲那行有 +30", "+30" in text, True)
check("丙那行标首次基线", "首次基线" in text, True)
check("丁那行标查询失败", "查询失败" in text, True)
check("合计只算增长的", "合计 +30 分" in text, True)

saved = balance.load_state(STATE)
check("基线写入 3 个账号", len(saved["accounts"]), 3)
check("甲更新到 1030", saved["accounts"]["u1"]["total"], 1030)
check("乙按 mini 通道落盘", saved["accounts"]["u2"]["channel"], "mini")
check("没拿到数的丁不写基线", "u4" in saved["accounts"], False)
check("基线记来源 batch", saved["accounts"]["u1"]["source"], "batch")

# ---------------------------------------------------------------- 3. 再跑一轮：同一账号连续比
text = quiet(batch._report_points_delta, [
    AccountResult("甲", "u1", 10, True, "获得 10 分", total=1040, previous_total=1030, channel="app"),
    AccountResult("乙", "u2", 3, True, "获得 3 分", total=503, previous_total=500, channel="app"),
], STATE)
check("甲第二次 +10", "+10" in text, True)
check("乙换通道按首次基线", "首次基线" in text, True)
check("换了通道也照样落盘", balance.load_state(STATE)["accounts"]["u2"]["channel"], "app")

# ---------------------------------------------------------------- 4. 空结果不炸
text = quiet(batch._report_points_delta, [], STATE)
check("没有账号时汇总 0 个", "共 0 个账号" in text, True)

# ---------------------------------------------------------------- 5. CLI 面：check-balance 已删除、run 保留基线开关
help_text = quiet(batch.main, ["--help"]) if False else ""
exited = False
try:
    batch.main(["check-balance"])
except SystemExit:
    exited = True
check("check-balance 子命令已删除", exited, True)
check("批量收尾函数存在", callable(getattr(batch, "_report_points_delta", None)), True)
check("旧的写基线函数已删除", callable(getattr(batch, "_save_balance_state", None)), False)

print("\n%s" % ("全部通过" if ok else "存在失败"))
sys.exit(0 if ok else 1)
