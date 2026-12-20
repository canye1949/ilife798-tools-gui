# -*- coding: utf-8 -*-
"""登录签名：App 1,1 走 BLAKE3 keyed，mini 1,5 仍走 MD5；锁住 login() 的透传接线。"""
import hashlib, json, os, sys
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
import ilife798_pc as pc

ok = True

APP_SALT = "APP-SALT-XYZ"
MINI_SALT = "MINI-SALT-XYZ"
PHONE = "13800138000"
CODE = "1234"
BASE = (1_700_000_000_000 // 30000) * 30000


def check(label, got, want):
    global ok
    if got != want:
        ok = False
        print("FAIL %s\n  got  %r\n  want %r" % (label, got, want))
    else:
        print("ok   %s" % label)


def make_client(app_salt=APP_SALT):
    client = pc.Client("https://example.invalid", app_salt, MINI_SALT)
    calls = []

    def fake(method, path, headers, body=None, binary=False):
        calls.append({"method": method, "path": path, "headers": headers, "body": body})
        return json.dumps({"code": 0, "data": {"al": {"token": "tok-1", "uid": "uid-1", "stype": 1}}})

    client._call = fake
    client._now_for_sign = lambda is_app: BASE
    return client, calls


# ---- App 通道：官方 3.1.11+ BLAKE3 keyed
client, calls = make_client()
res = client.login(PHONE, CODE)
check("App 登录返回 token", (res["token"], res["uid"]), ("tok-1", "uid-1"))
check("App 登录只发一次请求", len(calls), 1)
call = calls[0]
u = urlparse(call["path"])
check("App 登录路径", u.path, "acc/login")
sign = parse_qs(u.query)["sign"][0]
check("App 登录签名（固定向量）", sign, "045a78715d87195cea6543cbff9a1b72")
check("App 登录 ApplicationType", call["headers"]["ApplicationType"], "1,1")
check("App 登录 VersionCode", call["headers"]["VersionCode"], "3.1.12")
check("App 登录请求体", call["body"], {"authCode": CODE, "un": PHONE})

# App 登录已经不用 SIGN_SALT，空 app_salt 也必须能签
client, calls = make_client(app_salt="")
client.login(PHONE, CODE)
sign = parse_qs(urlparse(calls[0]["path"]).query)["sign"][0]
check("App 登录不依赖 SIGN_SALT", sign, "045a78715d87195cea6543cbff9a1b72")

# ---- 小程序通道：保持 MD5 + mini salt
client, calls = make_client()
client.login(PHONE, CODE, is_mini=True)
mini_q = parse_qs(urlparse(calls[0]["path"]).query)
mini_sign = mini_q["sign"][0]
want = hashlib.md5(("authCode=1234&un=13800138000" + MINI_SALT).encode("utf-8")).hexdigest()
check("小程序登录签名（md5）", mini_sign, want)
check("小程序登录 ApplicationType", calls[0]["headers"]["ApplicationType"], pc.APP_TYPE_POINTS)
check("小程序登录 VersionCode", calls[0]["headers"]["VersionCode"], pc.MINI_LOGIN_VERSION)
check("两种通道签名不同", mini_sign != "045a78715d87195cea6543cbff9a1b72", True)

# ---- mini salt 缺失时仍要给出明确错误
client, calls = make_client()
client.mini_salt = ""
try:
    client.login(PHONE, CODE, is_mini=True)
    check("小程序缺盐抛错", "no-raise", "raise")
except pc.ApiError as e:
    check("小程序缺盐抛错", "MINI_SIGN_SALT" in str(e), True)

print()
print("全部通过" if ok else "存在失败")
sys.exit(0 if ok else 1)
