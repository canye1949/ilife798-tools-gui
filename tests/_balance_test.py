# -*- coding: utf-8 -*-
"""余额增长检查：基线建立 → 增长 → 未变 → 下降 → 通道切换 → 查询失败 → CLI 退出码。

用本地 mock 服务端，不联网：服务端按 uid 记账，测试自己决定加多少分。
"""
import json, os, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ilife798_balance as balance
import ilife798_batch as batch
import ilife798_pc as pc

ok = True


def check(label, got, want):
    global ok
    if got != want:
        ok = False
        print("FAIL %s\n  got  %r\n  want %r" % (label, got, want))
    else:
        print("ok   %s" % label)


# ---------------------------------------------------------------- mock 服务端

SCORES = {}          # uid -> totalScore
BROKEN = set()       # 这些 uid 返回错误，模拟 token 过期 / 网关抖动

APP = pc.DEFAULT_APP_SALT
MINI = pc.DEFAULT_MINI_SALT


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        raw = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        path = urlparse(self.path).path.replace("/api/v1", "", 1)
        token = self.headers.get("Authorization") or ""
        uid = token.split("-")[-1]
        if path != "/acc/score/acc-score":
            self._json({"code": -1, "msg": "no route " + path}, 404)
            return
        if uid in BROKEN:
            self._json({"code": -99, "msg": "会话已过期"}, 200)
            return
        if uid not in SCORES:
            self._json({"code": -1, "msg": "unknown uid " + uid}, 200)
            return
        self._json({"code": 0, "data": {"validScore": 10, "totalScore": SCORES[uid]}})


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
GW = "http://127.0.0.1:%d/api/v1" % port

TMP = tempfile.mkdtemp()
STATE = os.path.join(TMP, "balance-state.json")
ACC_FILE = os.path.join(TMP, "accounts.json")
REPORTS = os.path.join(TMP, "reports")


def write_accounts():
    data = [
        {"name": "甲", "uid": "10000001", "app_token": "app-token-10000001"},
        {"name": "乙", "uid": "10000002", "app_token": "app-token-10000002"},
        {"name": "丙", "uid": "10000003", "mini_token": "mini-token-10000003"},
    ]
    with open(ACC_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


def run_check(*extra):
    argv = ["check-balance", "--gateway", GW, "--app-salt", APP, "--mini-salt", MINI,
            "--accounts", ACC_FILE, "--state", STATE, "--reports-dir", REPORTS,
            "--reports-keep", "0", "--json", os.path.join(TMP, "out.json")]
    argv += list(extra)
    return pc_main(argv)


def pc_main(argv):
    return batch.main(argv)


# ---------------------------------------------------------------- 1. 首次：全 NEW
write_accounts()
SCORES.update({"10000001": 500, "10000002": 300, "10000003": 200})
rc = run_check()
check("首次检查退出码", rc, 0)
state = balance.load_state(STATE)
check("首次落盘 3 个账号", len(state["accounts"]), 3)
check("首次基线记录余额", state["accounts"]["10000001"]["total"], 500)
check("小程序账号记为 mini 通道", state["accounts"]["10000003"]["channel"], "mini")
with open(os.path.join(TMP, "out.json"), encoding="utf-8") as f:
    out = json.load(f)
check("首次全部 NEW", sorted({a["status"] for a in out["accounts"]}), ["NEW"])
check("首次 summary 无增长", out["summary"]["gained"], 0)

# ---------------------------------------------------------------- 2. 增长
SCORES["10000001"] = 545   # +45
SCORES["10000002"] = 335   # +35
SCORES["10000003"] = 200   # 没变
rc = run_check()
check("增长检查退出码", rc, 0)
with open(os.path.join(TMP, "out.json"), encoding="utf-8") as f:
    out = json.load(f)
by_uid = {a["uid"]: a for a in out["accounts"]}
check("甲 UP", by_uid["10000001"]["status"], "UP")
check("甲增量 45", by_uid["10000001"]["delta"], 45)
check("乙增量 35", by_uid["10000002"]["delta"], 35)
check("丙 SAME", by_uid["10000003"]["status"], "SAME")
check("合计增长 80", out["summary"]["gained"], 80)
check("summary 计数", (out["summary"]["grown"], out["summary"]["unchanged"]), (2, 1))

# ---------------------------------------------------------------- 3. 下降
SCORES["10000002"] = 300
rc = run_check()
with open(os.path.join(TMP, "out.json"), encoding="utf-8") as f:
    out = json.load(f)
by_uid = {a["uid"]: a for a in out["accounts"]}
check("乙 DOWN", by_uid["10000002"]["status"], "DOWN")
check("乙增量为负", by_uid["10000002"]["delta"], -35)

# ---------------------------------------------------------------- 4. 通道切换按 NEW（口径不同不能硬减）
SCORES["10000003"] = 260
state = balance.load_state(STATE)
state["accounts"]["10000003"]["channel"] = "app"   # 伪造上次是 App 通道
balance.save_state(state, STATE)
rc = run_check()
with open(os.path.join(TMP, "out.json"), encoding="utf-8") as f:
    out = json.load(f)
by_uid = {a["uid"]: a for a in out["accounts"]}
check("通道变了按 NEW", by_uid["10000003"]["status"], "NEW")

# ---------------------------------------------------------------- 5. 查询失败保留旧基线
SCORES["10000001"] = 600
BROKEN.add("10000002")
rc = run_check()
with open(os.path.join(TMP, "out.json"), encoding="utf-8") as f:
    out = json.load(f)
by_uid = {a["uid"]: a for a in out["accounts"]}
check("乙 ERROR", by_uid["10000002"]["status"], "ERROR")
check("ERROR 带错误信息", bool(by_uid["10000002"]["error"]), True)
state = balance.load_state(STATE)
check("失败账号保留旧基线", state["accounts"]["10000002"]["total"], 300)
check("成功账号基线已更新", state["accounts"]["10000001"]["total"], 600)
BROKEN.clear()

# ---------------------------------------------------------------- 6. --expect-gain 退出码
SCORES["10000001"] = 650   # 600 -> 650
SCORES["10000002"] = 400   # 300 -> 400
SCORES["10000003"] = 300   # 260 -> 300，三个账号都增长
rc = run_check("--expect-gain")
check("全部增长时 expect-gain 退出码", rc, 0)

SCORES["10000003"] = 300   # 原地不动
rc = run_check("--expect-gain")
check("有账号未增长时退出码 2", rc, 2)

BROKEN.add("10000001")
rc = run_check("--expect-gain")
check("有账号查询失败时退出码 1", rc, 1)
BROKEN.clear()

# ---------------------------------------------------------------- 7. --no-state 纯查询
before = balance.load_state(STATE)
SCORES["10000002"] = 999
rc = run_check("--no-state")
after = balance.load_state(STATE)
check("--no-state 不改基线", after["accounts"]["10000002"]["total"], before["accounts"]["10000002"]["total"])

# ---------------------------------------------------------------- 8. --reset 清空基线
rc = run_check("--reset")
with open(os.path.join(TMP, "out.json"), encoding="utf-8") as f:
    out = json.load(f)
check("--reset 后全部 NEW", sorted({a["status"] for a in out["accounts"]}), ["NEW"])

# ---------------------------------------------------------------- 9. 批量跑完写基线
SCORES.update({"10000001": 700, "10000002": 800, "10000003": 900})
before_dry = balance.load_state(STATE)["accounts"]["10000001"]["total"]
batch.main(["run", "--gateway", GW, "--app-salt", APP, "--mini-salt", MINI,
            "--accounts", ACC_FILE, "--workers", "1", "--no-report",
            "--balance-state", STATE, "--dry-run"])
state = balance.load_state(STATE)
check("dry-run 不写基线", state["accounts"]["10000001"]["total"], before_dry)

# 真跑（非 dry-run）时批量要把余额写回基线：这里直接调内部函数，避开真实 score-send
from ilife798_batch import AccountResult
batch._save_balance_state(
    [AccountResult("丁", "10000009", 12, True, "获得 12 分", total=912, previous_total=900, channel="app")],
    STATE,
)
state = balance.load_state(STATE)
check("批量跑完写基线", state["accounts"]["10000009"]["total"], 912)
check("批量基线带通道", state["accounts"]["10000009"]["channel"], "app")

# ---------------------------------------------------------------- 10. 报告写入
files = [n for n in os.listdir(REPORTS) if n.startswith("balance-")] if os.path.isdir(REPORTS) else []
check("生成了 balance 报告", len(files) > 0, True)

# ---------------------------------------------------------------- 11. 基线与批量口径一致（app 优先）
pairs = pc.token_pairs({"app_token": "a", "mini_token": "b"})
check("token_pairs App 优先", pairs, [("a", True), ("b", False)])
check("token_pairs 去重", pc.token_pairs({"app_token": "x", "mini_token": "x"}), [("x", True)])

srv.shutdown()
print("\n%s" % ("全部通过" if ok else "存在失败"))
sys.exit(0 if ok else 1)
