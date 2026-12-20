# -*- coding: utf-8 -*-
"""端到端：本地 mock 服务端按 Kotlin 公式独立验签，检查 URL/头/请求体。"""
import hashlib, json, sys, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, ".")
import ilife798_pc as pc

SALT = "APP-SALT-XYZ"
MINI = "MINI-SALT-XYZ"
TOKEN = "tok-abcdefgh1234"
UID = "652663612"
seen = []

def expect_sign(ad_id, t):
    # 3.1.12 App 通道：BLAKE3 keyed（固定向量由 pc selftest 覆盖，这里核对 HTTP 透传）
    return pc.sign_at(ad_id, TOKEN, UID, t, SALT, True)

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
        u = urlparse(self.path)
        seen.append(("GET", u.path, dict(self.headers)))
        if u.path == "/acc/score/mission-lst":
            assert self.headers["ApplicationType"] == "1,1", self.headers["ApplicationType"]
            assert self.headers["VersionCode"] == "3.1.12", self.headers["VersionCode"]
            assert self.headers["Authorization"] == TOKEN
            self._json({"code": 0, "data": {
                "missions": [
                    {"refId": "1705776998", "name": "视频30秒", "score": 30, "limit": 2},
                    {"refId": "ad-news", "name": "看资讯", "score": 10, "limit": 1},
                ],
                "dailyRSP": {"adId": "ad-signin", "score": 5},
                "accScoreRsp": {"validScore": 10, "totalScore": 500,
                                "limits": [{"refId": "ad-news", "limit": 1}],
                                "daily": {"week": 0, "ltime": 0}},
            }})
        elif u.path == "/acc/score/acc-score":
            n = sum(1 for s in seen if s[1] == "/acc/score/acc-score")
            self._json({"code": 0, "data": {"validScore": 10, "totalScore": 500 if n == 1 else 535}})
        else:
            self._json({"code": -1, "msg": "no route " + u.path}, 404)

    def do_POST(self):
        u = urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length).decode()
        seen.append(("POST", u.path, dict(self.headers), body))
        assert u.path == "/acc/score/score-send", u.path
        q = parse_qs(u.query)
        sign = q.get("sign", [""])[0]
        assert q.get("s") == ["1"], "App 通道必须带 &s=1"
        assert self.headers["ApplicationType"] == "1,1"
        assert self.headers["VersionCode"] == "3.1.12"
        payload = json.loads(body)
        ad_id = payload["adId"]
        now = int(time.time() * 1000)
        cands = {expect_sign(ad_id, now), expect_sign(ad_id, now - 30000), expect_sign(ad_id, now + 30000)}
        assert sign in cands, "sign 不匹配，got=%s" % sign
        if ad_id == "ad-signin":
            assert payload == {"weekday": payload["weekday"], "adId": "ad-signin",
                               "addScore": 5, "addScoreType": 1}, payload
        elif ad_id == "1705776998":
            assert payload["addScoreType"] == 2 and payload["type"] == 101, payload
        else:
            assert payload["addScoreType"] == 4, payload
        self._json({"code": 0, "msg": "ok"})

srv = HTTPServer(("127.0.0.1", 0), H)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()

pc.MISSION_INTERVAL_MS = 0
client = pc.Client("http://127.0.0.1:%d/" % port, SALT, MINI)
client.rate_limiter = pc.TokenRateLimiter(0)

class Args:
    dry_run = False
    max_rounds = 0

res = pc.run_account(client, {"name": "测试号", "uid": UID, "app_token": TOKEN, "mini_token": ""}, Args)
srv.shutdown()

posts = [s for s in seen if s[0] == "POST"]
print("POST 次数:", len(posts))
print("结果:", res)
assert res["gained"] == 35, res          # 500 -> 535
# 1 次签到 + 视频任务 2 轮；ad-news 服务端已完成，必须跳过
assert len(posts) == 3, len(posts)
print("E2E PASS")
