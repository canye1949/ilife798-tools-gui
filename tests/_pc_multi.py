# -*- coding: utf-8 -*-
"""多账号：备份导入 + 每账号独立限流 + 真并发 + 汇总。"""
import json, os, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

sys.path.insert(0, ".")
import ilife798_pc as pc

APP = "AbCdEfGhIjKlMnOpQrStUvWxYz12345"
MINI = "K9xP2QnR5T8wY3fA7cE1gJ4mL6oU0sZ"

inflight = 0
max_inflight = 0
lock = threading.Lock()
posts = []
limiters = []
orig_init = pc.Client.__init__

def spy_init(self, *a, **kw):
    orig_init(self, *a, **kw)
    # 持有对象引用：只存 id 的话对象被回收后地址会被复用，statistics 会失真
    limiters.append(self.rate_limiter)

pc.Client.__init__ = spy_init

class FastLimiter(pc.TokenRateLimiter):
    def __init__(self, min_interval_ms=60):
        super().__init__(min_interval_ms)

pc.TokenRateLimiter = FastLimiter
pc.MISSION_INTERVAL_MS = 60

class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj):
        raw = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _enter(self):
        global inflight, max_inflight
        with lock:
            inflight += 1
            max_inflight = max(max_inflight, inflight)
        time.sleep(0.12)

    def _exit(self):
        global inflight
        with lock:
            inflight -= 1

    def do_GET(self):
        self._enter()
        try:
            p = urlparse(self.path).path.replace("/api/v1", "", 1)
            if p == "/acc/score/mission-lst":
                self._json({"code": 0, "data": {
                    "missions": [{"refId": "ad-1", "name": "看资讯", "score": 10, "limit": 1}],
                    "dailyRSP": {"adId": "ad-signin", "score": 5},
                    "accScoreRsp": {"validScore": 5, "totalScore": 100,
                                    "limits": [], "daily": {"week": 0, "ltime": 0}},
                }})
            else:
                self._json({"code": 0, "data": {"validScore": 5, "totalScore": 100}})
        finally:
            self._exit()

    def do_POST(self):
        self._enter()
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(n).decode()
            with lock:
                posts.append((self.headers.get("Authorization"), json.loads(body)))
            self._json({"code": 0, "msg": "ok"})
        finally:
            self._exit()

srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
gw = "http://127.0.0.1:%d/api/v1" % port

# 官方 App 导出的备份格式：appToken = 1,1 通道，token = 1,5 通道
backup = {"version": 1, "createdAt": 1763000000000, "accounts": [
    {"phone": "13800000001", "uid": "10000001", "token": "mini-1", "appToken": "app-1", "name": "甲"},
    {"phone": "13800000002", "uid": "10000002", "token": "", "appToken": "app-2", "name": "乙"},
    {"phone": "13800000003", "uid": "10000003", "token": "mini-3", "appToken": "", "name": "丙"},
    {"phone": "13800000003", "uid": "10000003", "token": "", "appToken": "app-3", "name": "丙"},
], "deviceNotes": {}, "deviceAliases": {}}
with open("_backup_test.json", "w", encoding="utf-8") as f:
    json.dump(backup, f, ensure_ascii=False)

def run(workers):
    global max_inflight, posts, limiters
    with lock:
        max_inflight = 0
        posts = []
        limiters = []
    t0 = time.time()
    rc = pc.main(["run", "--gateway", gw, "--app-salt", APP, "--mini-salt", MINI,
                  "--import-backup", "_backup_test.json", "--workers", str(workers)])
    return rc, time.time() - t0, max_inflight, len(posts), len(set(limiters))

rc1, seq_time, seq_conc, seq_posts, seq_lim = run(1)
rc3, par_time, par_conc, par_posts, par_lim = run(3)
srv.shutdown()

print("\n--- 结果 ---")
print("串行 : rc=%d 耗时=%.2fs 峰值并发=%d POST=%d 限流器=%d" % (rc1, seq_time, seq_conc, seq_posts, seq_lim))
print("并发 : rc=%d 耗时=%.2fs 峰值并发=%d POST=%d 限流器=%d" % (rc3, par_time, par_conc, par_posts, par_lim))

assert rc1 == 0 and rc3 == 0
# 4 条记录、3 个 uid（丙 的两条互补合并）→ 每账号 2 次 POST（签到 + 1 个任务）
assert seq_posts == 6, seq_posts
assert par_posts == 6, par_posts
assert seq_lim == 3, "每个账号必须有自己的限流器，实际 %d" % seq_lim
assert seq_conc == 1, "串行峰值并发应为 1，实际 %d" % seq_conc
assert par_conc >= 2, "并发峰值应 >=2，实际 %d" % par_conc
assert par_time < seq_time * 0.75, "并发没有提速：%.2fs vs %.2fs" % (par_time, seq_time)
os.remove("_backup_test.json")
print("\nMULTI PASS")
