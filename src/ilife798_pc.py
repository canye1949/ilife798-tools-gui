#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ILife798 PC —— 积分任务移植版（不含设备控制）

把 Android 端 shared/src/commonMain/.../data/api + data/viewmodel 里的「积分任务」
链路原样搬到 PC，仅用标准库：

    登录（手机号+短信码 / 直接给 token）
      -> 合并双通道任务列表（acc/score/mission-lst，1,1 与 1,5 各一份）
      -> 每日签到（score-send，签到请求体字段名按通道变化）
      -> 逐任务逐轮 score-send（30 秒节奏 + -98 退避）
      -> acc/score/acc-score 的 totalScore 增量核验到账

签名协议（与 Signer.kt 逐字一致）：
    login: md5("authCode={code}&un={phone}" + salt)
    task : md5(adId + bucket + token[-8:] + uid[-8:] + salt)
           bucket = 30 * (now_ms // 30000)

通道矩阵（ApiConfig.kt 实测定稿）：
    ApplicationType "1,1"  App     VersionCode 3.1.12                 salt=--app-salt
    ApplicationType "1,5"  小程序  登录 2.0.83 / 业务 2.0.178          salt=--mini-salt
    两通道的盐不可互换，版本号与通道必须配对，否则服务端判「验签失败」。
    服务端按 UA 前缀选盐，UA 固定 Android_ilife798_3.1.12（App 通道签名 3.1.11+ 为 BLAKE3 keyed）。

用法：
    python ilife798_pc.py selftest
    python ilife798_pc.py login --gateway URL --app-salt S --phone 13800000000
    python ilife798_pc.py login --gateway URL --app-salt S --phone 13800000000 \
        --captcha-key KEY --graph-code AB12 --sms-code 123456
    python ilife798_pc.py run --gateway URL --app-salt S --mini-salt M \
        --accounts accounts.json --workers 3

accounts.json:
    [
      {"name": "账号A", "uid": "652663612", "app_token": "...", "mini_token": "..."},
      {"name": "账号B", "uid": "...", "app_token": "...", "mini_token": ""}
    ]
"""

import argparse
import hashlib
import json
import os
import random
import string
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from email.utils import parsedate_to_datetime

# ---------------------------------------------------------------- 常量（对齐 ApiConfig.kt）

APP_TYPE_DEVICE = "1,1"
APP_TYPE_POINTS = "1,5"
VERSION_CODE = "3.1.12"
MINI_LOGIN_VERSION = "2.0.83"
MINI_VERSION = "2.0.178"
USER_AGENT = "Android_ilife798_" + VERSION_CODE

# 以下三项不在仓库里（构建期注入），是从官方 release 产物里还原出来的：
#   API_GATEWAY  https://i.ilife798.com/api/v1   （dex 字符串池；captcha 端点实测 200 image/jpeg）
#   SIGN_SALT    AbCdEfGhIjKlMnOpQrStUvWxYz12345  （源码注释明写 + Android dex + iOS shared.framework 三处一致）
#   MINI_SIGN_SALT K9xP2QnR5T8wY3fA7cE1gJ4mL6oU0sZ（Android dex + iOS shared.framework 两处一致）
DEFAULT_GATEWAY = "https://i.ilife798.com/api/v1"
DEFAULT_APP_SALT = "AbCdEfGhIjKlMnOpQrStUvWxYz12345"
DEFAULT_MINI_SALT = "K9xP2QnR5T8wY3fA7cE1gJ4mL6oU0sZ"

MISSION_EXEC_TYPE = 101
ADD_SCORE_TYPE_SIGN_IN = 1
ADD_SCORE_TYPE_VIDEO = 2
ADD_SCORE_TYPE_MISSION = 4
VIDEO_TASK_AD_ID = "1705776998"

MISSION_INTERVAL_MS = 30_000
RATE_LIMIT_BACKOFF_MS = 60_000
POINTS_QUERY_ATTEMPTS = 2
POINTS_QUERY_RETRY_MS = 5_000
MILLIS_THRESHOLD = 100_000_000_000

FINANCE_KEYWORDS = ("免费权益", "借贷", "贷款")

CODE_OK = 0
CODE_POINTS_NOT_FOUND = 1   # acc-score：该 token 在服务端没有积分档案（号没开通过积分）
CODE_RATE_LIMITED = -98
CODE_SESSION_EXPIRED = -99


def md5(text):
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def log(msg):
    print("[%s] %s" % (time.strftime("%H:%M:%S"), msg), flush=True)


# ---------------------------------------------------------------- 签名（对齐 Signer.kt）


def sign_login(phone, code, salt=None, is_app=True, time_ms=None):
    """登录签名。

    App 通道（3.1.11+ 官方包）：BLAKE3 keyed，key = K8 || a(tv) || b(phone) || c(path)，
    c('/api/v1/acc/login') = 'acclogin'，data = 'authCode=<code>&un=<phone>'（按参数名排序），
    输出 16 字节 hex；tv = 30 * (time_ms // 30000)。
    小程序通道：md5('authCode=<code>&un=<phone>' + salt)。
    """
    data = "authCode=%s&un=%s" % (code, phone)
    if not is_app:
        return md5(data + (salt or ""))
    if time_ms is None:
        time_ms = int(time.time() * 1000)
    else:
        time_ms = int(time_ms)
    tv = str(30 * (time_ms // 30000))
    key32 = (_APP_SIGN_K8 + _a_of_tv(tv).encode() + _b_of_token(phone).encode()
             + _APP_SIGN_C_LOGIN.encode())
    return _b3_keyed_16(key32, data.encode()).hex()


def _b3_keyed_16(key32, data):
    """纯 Python BLAKE3 keyed hash，16 字节输出（3.1.11+ App 通道签名用；不依赖 blake3 包）。"""
    _IV = [0x6A09E667, 0xBB67AE85, 0x3C6EF372, 0xA54FF53A,
           0x510E527F, 0x9B05688C, 0x1F83D9AB, 0x5BE0CD19]
    _PERM = [2, 6, 3, 10, 7, 0, 4, 13, 1, 11, 12, 5, 9, 14, 15, 8]
    _M32 = 0xFFFFFFFF

    def _rotr(x, n):
        return ((x >> n) | (x << (32 - n))) & _M32

    def _g(s, a, b, c, d, mx, my):
        s[a] = (s[a] + s[b] + mx) & _M32
        s[d] = _rotr(s[d] ^ s[a], 16)
        s[c] = (s[c] + s[d]) & _M32
        s[b] = _rotr(s[b] ^ s[c], 12)
        s[a] = (s[a] + s[b] + my) & _M32
        s[d] = _rotr(s[d] ^ s[a], 8)
        s[c] = (s[c] + s[d]) & _M32
        s[b] = _rotr(s[b] ^ s[c], 7)

    def _round(s, m):
        _g(s, 0, 4, 8, 12, m[0], m[1])
        _g(s, 1, 5, 9, 13, m[2], m[3])
        _g(s, 2, 6, 10, 14, m[4], m[5])
        _g(s, 3, 7, 11, 15, m[6], m[7])
        _g(s, 0, 5, 10, 15, m[8], m[9])
        _g(s, 1, 6, 11, 12, m[10], m[11])
        _g(s, 2, 7, 8, 13, m[12], m[13])
        _g(s, 3, 4, 9, 14, m[14], m[15])

    def _compress(cv, block_words, counter, block_len, flags):
        st = list(cv) + _IV[:4] + [counter & _M32, (counter >> 32) & _M32, block_len, flags]
        m = list(block_words)
        for r in range(7):
            _round(st, m)
            if r != 6:
                m = [m[i] for i in _PERM]
        return [st[i] ^ st[i + 8] for i in range(8)] + [st[i + 8] ^ cv[i] for i in range(8)]

    def _words(b):
        return [int.from_bytes(b[i:i + 4], "little") for i in range(0, len(b), 4)]

    kw = _words(key32)[:8]
    flags = 16                                   # BLAKE3 KEYED_HASH
    cv = list(kw)
    blen = len(data)
    nblocks = max(1, (blen + 63) // 64)
    for i in range(nblocks):
        raw = data[i * 64:(i + 1) * 64]
        last = i == nblocks - 1
        bf = flags | (1 if i == 0 else 0) | (2 if last else 0) | (8 if last else 0)
        blk = raw + bytes(64 - len(raw))
        out = _compress(cv, _words(blk), 0, len(raw), bf)
        if last:
            return b"".join(out[w].to_bytes(4, "little") for w in range(4))
        cv = out[:8]
    return b""


def _a_of_tv(tv):
    return str(tv).rjust(8, "0")[-8:]


def _b_of_token(token):
    token = token or ""
    if len(token) < 8:
        return token.rjust(8, "0")
    i = (len(token) - 8) // 2
    return token[i:i + 8]


# 3.1.11+ App 通道签名密钥：K8(8 字节) || a(tv)(8) || b(token)(8) || c(path)(8)
# c('/api/v1/acc/score/score-send') = 'coresend'
_APP_SIGN_K8 = bytes.fromhex("59733379783d6a37")
_APP_SIGN_C = "coresend"
_APP_SIGN_C_LOGIN = "acclogin"   # c('/api/v1/acc/login')：小写去符号后补零取末 8 位


def sign_at(ad_id, token, uid, time_ms, salt, is_app=None):
    """任务签名。

    App 通道（3.1.11+ 官方包）：BLAKE3 keyed，key = K8 || a(tv) || b(token) || c(path)，
    输出 16 字节 hex；tv = 30 * (time_ms // 30000)。
    小程序通道：md5(adId + bucket + token[-8:] + uid[-8:] + salt)，bucket 同 tv。
    is_app=None 时按「salt 是否为小程序盐」判断（兼容只有旧调用点的测试）。
    """
    bucket = 30 * (time_ms // 30000)
    if is_app is None:
        is_app = salt != DEFAULT_MINI_SALT
    if not is_app:
        return md5("%s%d%s%s%s" % (ad_id, bucket, token[-8:], uid[-8:], salt))
    tv = str(bucket)
    str4 = "%s%s%s%s" % (ad_id, tv, token[-8:], uid[-8:])
    key32 = _APP_SIGN_K8 + _a_of_tv(tv).encode() + _b_of_token(token).encode() + _APP_SIGN_C.encode()
    return _b3_keyed_16(key32, str4.encode()).hex()


def current_weekday():
    return datetime.now().isoweekday()


def token_pairs(account):
    """账号可用的 (token, is_app) 列表；App 通道优先，重复 token 只留一份。"""
    pairs = []
    app_token = str((account or {}).get("app_token") or "")
    mini_token = str((account or {}).get("mini_token") or "")
    if app_token:
        pairs.append((app_token, True))
    if mini_token and mini_token != app_token:
        pairs.append((mini_token, False))
    return pairs


def week_start_ms(now_ms):
    now = datetime.fromtimestamp(now_ms / 1000.0)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return int((today.timestamp() - (now.isoweekday() - 1) * 86400) * 1000)


# ---------------------------------------------------------------- per-token 限流（对齐 TokenRateLimiter.kt）


class TokenRateLimiter:
    """同一 token 两次请求间隔不小于 min_interval_ms；不同 token 互不排队。"""

    def __init__(self, min_interval_ms=MISSION_INTERVAL_MS):
        self.min_interval_ms = min_interval_ms
        self._next_allowed = {}
        self._lock = threading.Lock()

    def reserve_delay(self, token, now_ms):
        with self._lock:
            allowed_at = self._next_allowed.get(token, now_ms)
            scheduled = max(now_ms, allowed_at)
            self._next_allowed[token] = scheduled + self.min_interval_ms
            return scheduled - now_ms

    def clear(self):
        with self._lock:
            self._next_allowed.clear()


# ---------------------------------------------------------------- HTTP


class ApiError(Exception):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


class SessionExpired(Exception):
    pass


class Client:
    def __init__(self, gateway, app_salt, mini_salt, timeout=30):
        self.gateway = gateway.rstrip("/") + "/"
        self.app_salt = app_salt
        self.mini_salt = mini_salt
        self.timeout = timeout
        self.time_offset_ms = 0
        self.rate_limiter = TokenRateLimiter()
        self._lock = threading.Lock()

    def _headers(self, token=None, app_type=APP_TYPE_DEVICE, version=None):
        h = {
            "Accept": "application/json",
            "Accept-Language": "zh-Hans-CN;q=1",
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json; charset=UTF-8",
            "VersionCode": version or VERSION_CODE,
        }
        if token:
            h["Authorization"] = token
        if app_type:
            h["ApplicationType"] = app_type
        return h

    def _score_headers(self, token, is_app):
        return self._headers(
            token,
            APP_TYPE_DEVICE if is_app else APP_TYPE_POINTS,
            VERSION_CODE if is_app else MINI_VERSION,
        )

    def _call(self, method, path, headers, body=None, binary=False):
        url = self.gateway + path.lstrip("/")
        data = None
        if body is not None:
            data = body.encode("utf-8") if isinstance(body, str) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                self._calibrate(headers, resp.headers.get("Date"))
                raw = resp.read()
                return raw if binary else raw.decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            raw = e.read()
            raise ApiError("HTTP %d %s: %s" % (e.code, url, raw.decode("utf-8", "replace")[:200]), e.code)
        except urllib.error.URLError as e:
            raise ApiError("网络失败 %s: %s" % (url, e.reason))

    def _calibrate(self, headers, date_header):
        if headers.get("ApplicationType") != APP_TYPE_DEVICE or not date_header:
            return
        try:
            server_ms = int(parsedate_to_datetime(date_header).timestamp() * 1000)
        except Exception:
            return
        with self._lock:
            self.time_offset_ms = server_ms - int(time.time() * 1000)

    def _now_for_sign(self, is_app):
        now = int(time.time() * 1000)
        return now + (self.time_offset_ms if is_app else 0)

    def _body_json(self, text, token=None):
        try:
            body = json.loads(text)
        except Exception:
            raise ApiError("响应不是 JSON: %s" % text[:200])
        if body.get("code") == CODE_SESSION_EXPIRED:
            raise SessionExpired("会话已过期（code=-99），请重新登录：%s" % body.get("msg", ""))
        return body

    # ---- 登录

    def new_captcha_key(self):
        chars = string.ascii_letters + string.digits
        return "".join(random.choice(chars) for _ in range(10))

    def fetch_captcha(self, key):
        ts = int(time.time() * 1000)
        return self._call("GET", "captcha/?s=%s&r=%d" % (urllib.parse.quote(key), ts),
                          self._headers(version=VERSION_CODE), binary=True)

    def send_sms_code(self, phone, graph_code, captcha_key, is_mini=False):
        body = {"un": phone, "authCode": graph_code, "s": captcha_key}
        headers = self._headers(
            app_type=APP_TYPE_POINTS if is_mini else APP_TYPE_DEVICE,
            version=MINI_LOGIN_VERSION if is_mini else VERSION_CODE,
        )
        return self._body_json(self._call("POST", "acc/login/code", headers, body))

    def login(self, phone, sms_code, is_mini=False):
        if is_mini:
            if not self.mini_salt:
                raise ApiError("缺少盐：MINI_SIGN_SALT")
            sign = sign_login(phone, sms_code, self.mini_salt, is_app=False)
        else:
            # App 1,1 登录与任务签名一致：BLAKE3 keyed，不再用 SIGN_SALT
            sign = sign_login(phone, sms_code, is_app=True,
                              time_ms=self._now_for_sign(True))
        headers = self._headers(
            app_type=APP_TYPE_POINTS if is_mini else APP_TYPE_DEVICE,
            version=MINI_LOGIN_VERSION if is_mini else VERSION_CODE,
        )
        payload = self._body_json(self._call("POST", "acc/login?sign=" + sign, headers,
                                             {"authCode": sms_code, "un": phone}))
        if payload.get("code") != CODE_OK:
            raise ApiError("登录失败：%s" % payload.get("msg", "未知错误"), payload.get("code"))
        al = (payload.get("data") or {}).get("al") or {}
        return {"token": al.get("token", ""), "uid": al.get("uid", ""), "stype": al.get("stype")}

    # ---- 只读

    def points_raw(self, token, is_app):
        """acc-score 原样两个数：valid=可用积分，total=累计积分（含已花掉的）。

        App「积分明细」页的「可用积分」取的是 validScore，「累计积分」取的是 totalScore。
        两个数字差别很大（实测同一号 9565 / 43235），对外报余额必须用 valid。
        """
        body = self._body_json(self._call("GET", "acc/score/acc-score", self._score_headers(token, is_app)), token)
        if body.get("code") != CODE_OK:
            raise ApiError("积分查询失败（code=%s：%s）" % (body.get("code"), body.get("msg")), body.get("code"))
        data = body.get("data") or {}
        return {
            "valid": _as_int(data.get("validScore")),
            "total": _as_int(data.get("totalScore")),
            "score": _as_int(data.get("score")),
        }

    def points(self, token, is_app):
        """向后兼容的点数查询：total 仍是 totalScore（到账核验算增量要用累计值）。"""
        raw = self.points_raw(token, is_app)
        return {"valid": raw["valid"], "total": raw["total"]}

    def points_fallback(self, token, is_app):
        """acc-score 报 code=1「用户不存在积分信息」时的兜底取值。

        code=1 的含义是「这个 token 的 uid 在积分账本里没有档案」：Wallet 照样能查
        （钱包和积分是两套账），acc-score 直接拒绝。但同一 uid 的
        acc/score/mission-lst 响应里带着 accScoreRsp（正是 App 任务页顶部那两个数），
        实测里面有 validScore / totalScore —— 换这个接口把数捞回来。

        返回 {"valid","total","score","source":"mission-lst"}；兜不住就 None。
        """
        try:
            body = self._body_json(
                self._call("GET", "acc/score/mission-lst", self._score_headers(token, is_app)), token
            )
        except (ApiError, SessionExpired):
            return None
        except Exception:
            return None
        if body.get("code") != CODE_OK:
            return None
        data = body.get("data") or {}
        acc = data.get("accScoreRsp") if isinstance(data.get("accScoreRsp"), dict) else {}
        valid = _as_int(acc.get("validScore")) if acc.get("validScore") is not None else _as_int(data.get("validScore"))
        total = _as_int(acc.get("totalScore")) if acc.get("totalScore") is not None else _as_int(data.get("totalScore"))
        if valid is None and total is None:
            return None
        return {"valid": valid, "total": total, "score": _as_int(acc.get("score")), "source": "mission-lst"}

    def wallet_owner(self, token, all_wallets=True):
        """钱包总览：GET acc/wallet/owner?all=true（对齐 IlifeApi.getWalletOwner）。

        只认 App 通道头（APPLICATION_TYPE 1,1）—— Kotlin 里两处都是 APP_TYPE_DEVICE，
        换成小程序头会拿到 code!=0。返回 {"active": 当前钱包, "wallets": [其他钱包],
        "refund_progress": 退款进度}，解析规则对齐 parseWallet。
        """
        path = "acc/wallet/owner" + ("?all=true" if all_wallets else "")
        headers = self._headers(token, APP_TYPE_DEVICE, VERSION_CODE)
        body = self._body_json(self._call("GET", path, headers), token)
        if body.get("code") != CODE_OK:
            raise ApiError("钱包查询失败（code=%s：%s）" % (body.get("code"), body.get("msg")), body.get("code"))
        data = body.get("data") or {}
        active = parse_wallet(data.get("aw") or {})
        wallets = [parse_wallet(item) for item in (data.get("eps") or []) if isinstance(item, dict)]
        progress = data.get("rfdProg") or {}
        return {
            "active": active,
            "wallets": wallets,
            "refund_progress": {
                "ctime": progress.get("ctime"),
                "count": progress.get("count"),
                "total": progress.get("total"),
                "fail": progress.get("fail"),
            } if isinstance(progress, dict) else {},
        }

    def exchange_score(self, token, eid, score):
        """Submit one App-channel exchange. Never retry a POST with an unknown outcome."""
        if not isinstance(token, str) or not token.strip() or not isinstance(eid, str) or not eid.strip():
            raise ValueError("缺少 App 登录态或钱包端点")
        if type(score) is not int or score <= 0:
            raise ValueError("兑换积分必须为正整数")
        headers = self._score_headers(token, True)
        request = {"ep": {"id": eid}, "score": score, "type": 1}
        try:
            body = self._body_json(self._call("POST", "acc/score/score-use", headers, request), token)
        except SessionExpired:
            return {"state": "expired", "bill_id": ""}
        except Exception:
            return {"state": "pending", "bill_id": ""}
        code = body.get("code")
        if code is not None and type(code) is int and code != CODE_OK:
            return {"state": "rejected", "bill_id": "", "code": code}
        data = body.get("data")
        sn = data.get("sn") if isinstance(data, dict) else None
        valid_id = isinstance(sn, (str, int)) and not isinstance(sn, bool)
        bill_id = str(sn).strip() if code == CODE_OK and type(code) is int and valid_id else ""
        if bill_id.lower() == "null":
            bill_id = ""
        return {"state": "pending", "bill_id": bill_id}

    def exchange_bill_completed(self, token, bill_id):
        """Verify this exact bill; an unreadable or incomplete bill is not success."""
        if not bill_id:
            return False
        path = "bill/view-full?" + urllib.parse.urlencode({"id": bill_id})
        body = self._body_json(self._call("GET", path, self._score_headers(token, True)), token)
        data = body.get("data")
        bill = data.get("bill") if isinstance(data, dict) else None
        return (body.get("code") == CODE_OK and isinstance(bill, dict)
                and str(bill.get("id")) == bill_id and str(bill.get("status")) == "3")

    def mission_list(self, token, is_app):
        body = self._body_json(self._call("GET", "acc/score/mission-lst", self._score_headers(token, is_app)), token)
        if body.get("code") != CODE_OK:
            raise ApiError("任务列表失败（code=%s：%s）" % (body.get("code"), body.get("msg")), body.get("code"))
        return parse_mission_list(body.get("data") or {}, is_app)

    # ---- 写

    def _post_score_send(self, token, uid, ad_id, body, is_app):
        salt = self.app_salt if is_app else self.mini_salt
        if not salt:
            raise ApiError("缺少盐：%s" % ("SIGN_SALT" if is_app else "MINI_SIGN_SALT"))
        sign = sign_at(ad_id, token, uid, self._now_for_sign(is_app), salt, is_app)
        path = "acc/score/score-send?sign=%s%s" % (sign, "&s=1" if is_app else "")
        payload = self._body_json(self._call("POST", path, self._score_headers(token, is_app), body), token)
        return {"success": payload.get("code") == CODE_OK, "code": payload.get("code", -1), "msg": payload.get("msg", "")}

    def execute_mission(self, token, uid, ad_id, score, is_app):
        body = {"adId": ad_id, "type": MISSION_EXEC_TYPE}
        if is_app:
            body["addScore"] = score
            body["addScoreType"] = ADD_SCORE_TYPE_VIDEO if ad_id == VIDEO_TASK_AD_ID else ADD_SCORE_TYPE_MISSION
        return self._post_score_send(token, uid, ad_id, body, is_app)

    def sign_in(self, token, uid, weekday, ad_id, score, is_app):
        # 字段名按通道变化：App 用 weekday，小程序用 weekDay，写错会被静默忽略
        body = {"weekday" if is_app else "weekDay": weekday, "adId": ad_id}
        if is_app:
            body["addScore"] = score
            body["addScoreType"] = ADD_SCORE_TYPE_SIGN_IN
        return self._post_score_send(token, uid, ad_id, body, is_app)

    def pace(self, token, label):
        wait = self.rate_limiter.reserve_delay(token, int(time.time() * 1000))
        if wait > 0:
            log("%s 等待 %.0f 秒（同 token 限流）" % (label, wait / 1000.0))
            time.sleep(wait / 1000.0)


def _as_int(value):
    """服务端把积分当字符串发（"9565"），这里统一转 int；空/无法转就是 None。"""
    if value is None or value == "":
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def parse_wallet(obj):
    """钱包对象 → 平铺字段（对齐 Kotlin parseWallet，字段名一个不差）。

        ep.id / ep.name    端点 id（提现要用 eid）与钱包名
        owner.id           归属账号
        olCash/olGift      线上现金 / 线上赠送
        ofCash/ofGift      线下现金 / 线下赠送
        total              钱包合计
        ep.setting.olcharge / olrefund  能不能充值 / 能不能退款
    """
    if not isinstance(obj, dict) or not obj:
        return {}
    ep = obj.get("ep") if isinstance(obj.get("ep"), dict) else {}
    setting = ep.get("setting") if isinstance(ep.get("setting"), dict) else {}
    owner = obj.get("owner") if isinstance(obj.get("owner"), dict) else {}

    def num(value):
        try:
            return float(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    cash = num(obj.get("olCash"))
    gift = num(obj.get("olGift"))
    of_cash = num(obj.get("ofCash"))
    of_gift = num(obj.get("ofGift"))
    total = num(obj.get("total"))
    if total is None:
        parts = [v for v in (cash, gift, of_cash, of_gift) if v is not None]
        total = round(sum(parts), 2) if parts else None
    charge = setting.get("olcharge")
    refund = setting.get("olrefund")
    return {
        "id": obj.get("id") or "",
        "eid": ep.get("id") or "",
        "name": ep.get("name") or obj.get("name") or "",
        "owner_id": owner.get("id") or "",
        "cash": cash,
        "gift": gift,
        "offline_cash": of_cash,
        "offline_gift": of_gift,
        "total": total,
        "auth": bool(obj.get("auth")),
        "charge_enabled": (1 if charge is None else int(charge)) == 1,
        "refund_enabled": (1 if refund is None else int(refund)) == 1,
    }


# ---------------------------------------------------------------- 任务列表解析（对齐 getMissionList）


def to_millis(value):
    if not value or value <= 0:
        return 0
    return int(value) * 1000 if value < MILLIS_THRESHOLD else int(value)


def weekly_sign_mask(week, sign_time_ms, now_ms):
    """签到位图只对签到所在那一周有效；跨周整段作废。"""
    if week is None:
        return 0
    mask = int(week)
    if mask == 0:
        return 0
    if not sign_time_ms:
        return mask
    return 0 if sign_time_ms < week_start_ms(now_ms) else mask


def parse_mission_list(data, is_app):
    acc = data.get("accScoreRsp") or {}
    if isinstance(acc.get("limits"), list):
        progress = acc
    elif isinstance(data.get("limits"), list):
        progress = data
    else:
        progress = None

    daily = (progress or {}).get("daily") or {}
    week_mask = weekly_sign_mask(daily.get("week"), to_millis(daily.get("ltime")), int(time.time() * 1000))

    daily_rsp = data.get("dailyRSP") or {}
    daily_ad_id = daily_rsp.get("adId") or ""
    daily_score = daily_rsp.get("score")
    daily_score = 5 if daily_score is None else int(daily_score)

    limits = {}
    for item in (progress or {}).get("limits") or []:
        ref = item.get("refId")
        if ref:
            limits[ref] = item.get("limit")

    missions = []
    seen = set()
    for item in data.get("missions") or []:
        ad_id = item.get("refId") or ""
        if not ad_id or ad_id in seen:
            continue
        seen.add(ad_id)
        limit = item.get("limit")
        score = item.get("score")
        if limit is None or score is None:
            continue
        limit = int(limit)
        if limit <= 0:
            continue
        raw_done = limits.get(ad_id)
        if raw_done is None:
            done = 0
        elif int(raw_done) < 0:
            done = limit
        else:
            done = int(raw_done)
        missions.append({
            "ad_id": ad_id,
            "name": item.get("name") or item.get("title") or "任务",
            "score": int(score),
            "limit": limit,
            "done": done,
            "is_app": is_app,
        })

    return {
        "missions": missions,
        "week_mask": week_mask,
        "daily_ad_id": daily_ad_id,
        "daily_score": daily_score,
        "is_app": is_app,
        "valid": acc.get("validScore") if acc.get("validScore") is not None else data.get("validScore"),
        "total": acc.get("totalScore") if acc.get("totalScore") is not None else data.get("totalScore"),
    }


def merge_missions(per_channel):
    """按 adId 合并两通道任务；token 与通道同进同出。"""
    merged = {}
    order = []
    for result in per_channel:
        for m in result["missions"]:
            key = m["ad_id"]
            if key not in merged:
                merged[key] = dict(m)
                order.append(key)
            else:
                cur = merged[key]
                keep = cur["limit"] > 0 or m["limit"] <= 0
                cur["score"] = max(cur["score"], m["score"])
                if not keep:
                    cur["limit"] = m["limit"]
                    cur["is_app"] = m["is_app"]
                cur["done"] = max(cur["done"], m["done"])
                if not cur["name"] or cur["name"] == "任务":
                    cur["name"] = m["name"]
    return [merged[k] for k in order]


# ---------------------------------------------------------------- 单账号执行


def run_account(client, account, args):
    name = account.get("name") or account.get("uid") or "账号"
    uid = account.get("uid") or ""
    tokens = token_pairs(account)
    if not tokens:
        log("%s 没有可用 token，跳过" % name)
        return {"name": name, "gained": 0, "message": "没有可用 token"}
    if not uid:
        log("%s 缺少 uid（签名要 uid 后 8 位），跳过" % name)
        return {"name": name, "gained": 0, "message": "缺少 uid"}

    client.rate_limiter.clear()

    results = []
    for token, is_app in tokens:
        try:
            results.append(client.mission_list(token, is_app))
        except SessionExpired:
            raise
        except ApiError as e:
            log("%s 读取任务列表失败（%s）：%s" % (name, "App" if is_app else "小程序", e))
    if not results:
        return {"name": name, "gained": 0, "message": "任务列表读取失败"}

    missions = merge_missions(results)
    week_mask = 0
    daily_ad_id = ""
    daily_score = 5
    daily_token = ""
    daily_is_app = True
    for r in results:
        week_mask |= r["week_mask"]
        if not daily_ad_id and r.get("daily_ad_id"):
            daily_ad_id = r["daily_ad_id"]
            daily_score = r["daily_score"]
            daily_is_app = r["is_app"]
            daily_token = account["app_token"] if r["is_app"] else account["mini_token"]

    before = None
    before_channel = ""
    for token, is_app in tokens:
        try:
            before = client.points(token, is_app)
            before_channel = "app" if is_app else "mini"
            break
        except (ApiError, SessionExpired) as e:
            log("%s 积分基线查询失败：%s" % (name, e))
    if before is None:
        log("%s 没有积分基线，本轮不做到账核验" % name)

    gained = 0

    # 每日签到
    if daily_ad_id and daily_token:
        today_bit = 1 << (current_weekday() - 1)
        if week_mask & today_bit:
            log("%s 每日签到：今日已签到" % name)
        elif args.dry_run:
            log("%s [dry-run] 每日签到（adId=%s，%d 分）" % (name, daily_ad_id, daily_score))
        else:
            client.pace(daily_token, name)
            log("%s 每日签到 执行中…" % name)
            try:
                r = client.sign_in(daily_token, uid, current_weekday(), daily_ad_id, daily_score, daily_is_app)
                if r["success"]:
                    log("%s 每日签到 成功" % name)
                elif r["code"] == CODE_RATE_LIMITED:
                    log("%s 每日签到 请求频繁，60 秒后重试" % name)
                    time.sleep(RATE_LIMIT_BACKOFF_MS / 1000.0)
                    r = client.sign_in(daily_token, uid, current_weekday(), daily_ad_id, daily_score, daily_is_app)
                    log("%s 每日签到 %s" % (name, "成功" if r["success"] else "失败：" + r["msg"]))
                else:
                    log("%s 每日签到 失败：%s" % (name, r["msg"]))
            except ApiError as e:
                log("%s 每日签到 异常：%s" % (name, e))

    runnable = [
        m for m in missions
        if all(k not in m["name"] for k in FINANCE_KEYWORDS)
        and m["limit"] > 0 and m["score"] > 0 and m["done"] < m["limit"]
    ]
    log("%s %s" % (name, "没有可执行任务" if not runnable else "共 %d 个可执行任务" % len(runnable)))

    for m in runnable:
        token = account["app_token"] if m["is_app"] else account["mini_token"]
        if not token:
            log("%s %s 缺少对应通道 token，跳过" % (name, m["name"]))
            continue
        round_no = m["done"]
        while round_no < m["limit"]:
            round_no += 1
            if args.max_rounds and round_no > args.max_rounds:
                log("%s %s 达到 --max-rounds 上限" % (name, m["name"]))
                break
            if args.dry_run:
                log("%s [dry-run] %s (%d/%d)" % (name, m["name"], round_no, m["limit"]))
                continue
            time.sleep(MISSION_INTERVAL_MS / 1000.0)
            client.pace(token, name)
            try:
                r = client.execute_mission(token, uid, m["ad_id"], m["score"], m["is_app"])
            except SessionExpired:
                raise
            except ApiError as e:
                log("%s %s (%d/%d) 结果不明确，停止该任务：%s" % (name, m["name"], round_no, m["limit"], e))
                break
            if not r["success"] and r["code"] == CODE_RATE_LIMITED:
                log("%s %s 请求频繁，60 秒后重试" % (name, m["name"]))
                time.sleep(RATE_LIMIT_BACKOFF_MS / 1000.0)
                try:
                    r = client.execute_mission(token, uid, m["ad_id"], m["score"], m["is_app"])
                except ApiError as e:
                    log("%s %s 重试失败：%s" % (name, m["name"], e))
                    break
            if r["success"]:
                gained += m["score"]
                log("%s %s (%d/%d) 请求成功" % (name, m["name"], round_no, m["limit"]))
            elif r["code"] == CODE_RATE_LIMITED:
                log("%s 请求频繁，跳过剩余任务" % name)
                break
            else:
                log("%s %s (%d/%d) 失败：%s" % (name, m["name"], round_no, m["limit"], r["msg"]))
                break

    if args.dry_run:
        return {"name": name, "gained": 0, "message": "[dry-run]"}

    verified = None
    if before and before.get("total") is not None:
        for _ in range(POINTS_QUERY_ATTEMPTS):
            after = None
            for token, is_app in tokens:
                try:
                    after = client.points(token, is_app)
                    break
                except (ApiError, SessionExpired):
                    continue
            if after and after.get("total") is not None:
                delta = int(after["total"]) - int(before["total"])
                if delta >= 0:
                    verified = delta
                    break
            time.sleep(POINTS_QUERY_RETRY_MS / 1000.0)

    msg = ("到账核验失败，本地估算 %d 分" % gained) if verified is None \
        else ("到账 +%d 分（本地估算 %d 分）" % (verified, gained))
    log("%s 完成：%s" % (name, msg))
    return {"name": name, "uid": uid, "channel": before_channel,
            "gained": verified if verified is not None else gained, "message": msg}


# ---------------------------------------------------------------- 命令


def cmd_selftest(_args):
    ok = True

    def check(label, got, want):
        nonlocal ok
        if got != want:
            ok = False
            print("FAIL %s\n  got  %r\n  want %r" % (label, got, want))
        else:
            print("ok   %s" % label)

    check("md5('')", md5(""), "d41d8cd98f00b204e9800998ecf8427e")
    check("md5('abc')", md5("abc"), "900150983cd24fb0d6963f7d28e17f72")
    check("md5('hello')", md5("hello"), "5d41402abc4b2a76b9719d911017c592")

    salt = "AbCdEfGhIjKlMnOpQrStUvWxYz12345"
    # 对齐到 30 秒时间桶的起点，才能验证「桶内 29999ms 不变、跨 30000ms 变化」
    base = (1_700_000_000_000 // 30000) * 30000

    # 小程序登录仍是 MD5；App 登录对齐官方 3.1.11+ 的 BLAKE3 keyed
    check("login sign（小程序 md5）",
          sign_login("13800000000", "1234", salt, is_app=False),
          md5("authCode=1234&un=13800000000" + salt))
    # 固定向量：tv=1699999980 → a=99999980、b(phone)=38001380、c=acclogin
    check("login sign（App BLAKE3 keyed）",
          sign_login("13800138000", "1234", time_ms=base),
          "045a78715d87195cea6543cbff9a1b72")
    check("login sign App 桶内相同",
          sign_login("13800138000", "1234", time_ms=base),
          sign_login("13800138000", "1234", time_ms=base + 29999))
    check("login sign App 跨桶变化",
          sign_login("13800138000", "1234", time_ms=base)
          != sign_login("13800138000", "1234", time_ms=base + 30000), True)
    a = sign_at("ad-1", "token-abcdefgh", "uid-12345678", base, salt)
    b = sign_at("ad-1", "token-abcdefgh", "uid-12345678", base + 29999, salt)
    c = sign_at("ad-1", "token-abcdefgh", "uid-12345678", base + 30000, salt)
    check("30s 桶内相同", a, b)
    check("跨桶变化", a != c, True)

    # App 通道 3.1.11+ 换成 BLAKE3 keyed（固定向量：tv=1699999980 → a=99999980、b=ken-abcd、c=coresend）
    check("App 签名（BLAKE3 keyed）",
          sign_at("ad", "token-abcdefgh", "uid-12345678", base, salt),
          "ed743b260361bd479609fd562c728a3d")
    mini_salt = "K9xP2QnR5T8wY3fA7cE1gJ4mL6oU0sZ"
    check("小程序签名（md5，未变）",
          sign_at("ad", "token-abcdefgh", "uid-12345678", base, mini_salt),
          md5("ad%d%s%s%s" % (30 * (base // 30000), "abcdefgh", "12345678", mini_salt)))
    check("小程序签名桶内相同",
          sign_at("ad", "token-abcdefgh", "uid-12345678", base, mini_salt),
          sign_at("ad", "token-abcdefgh", "uid-12345678", base + 29999, mini_salt, False))

    lim = TokenRateLimiter(1000)
    now = 1_000_000
    check("限流首次不等待", lim.reserve_delay("t1", now), 0)
    check("限流第二次等 1000ms", lim.reserve_delay("t1", now), 1000)
    check("另一 token 不排队", lim.reserve_delay("t2", now), 0)

    print("\n%s" % ("全部通过" if ok else "存在失败"))
    return 0 if ok else 1


def _load_secrets(args):
    """优先级：命令行 > 环境变量 > 从 release 产物还原的默认值。"""
    args.gateway = (args.gateway or os.environ.get("ILIFE798_API_GATEWAY")
                    or os.environ.get("API_GATEWAY") or DEFAULT_GATEWAY)
    args.app_salt = (args.app_salt or os.environ.get("ILIFE798_SIGN_SALT")
                     or os.environ.get("SIGN_SALT") or DEFAULT_APP_SALT)
    args.mini_salt = (args.mini_salt or os.environ.get("ILIFE798_MINI_SIGN_SALT")
                      or os.environ.get("MINI_SIGN_SALT") or DEFAULT_MINI_SALT)


def cmd_login(args):
    _load_secrets(args)
    client = Client(args.gateway, args.app_salt, args.mini_salt)

    if args.captcha_key and args.graph_code:
        resp = client.send_sms_code(args.phone, args.graph_code, args.captcha_key, args.mini)
        log("发送短信验证码：%s" % json.dumps(resp, ensure_ascii=False))
        if resp.get("code") != CODE_OK:
            return 1
    elif not args.sms_code:
        key = args.captcha_key or client.new_captcha_key()
        png = client.fetch_captcha(key)
        out = args.captcha_save or "captcha.png"
        with open(out, "wb") as f:
            f.write(png)
        print("图形验证码已保存：%s（%d 字节）" % (out, len(png)))
        print("captcha-key = %s" % key)
        try:
            import ilife798_captcha as captcha
            captcha.display(png, saved_path=out, label="图形验证码")
        except Exception as exc:
            print("（终端显示失败：%s）" % exc)
        print("看图后重新执行：")
        print("  python %s login --phone %s --captcha-key %s --graph-code <图中字符> --sms-code <短信码>"
              % (os.path.basename(sys.argv[0]), args.phone, key))
        return 0

    if not args.sms_code:
        return 0

    result = client.login(args.phone, args.sms_code, args.mini)
    channel = "小程序 1,5" if args.mini else "App 1,1"
    print("通道：%s" % channel)
    print("uid   = %s" % result["uid"])
    print("stype = %s" % result.get("stype"))
    print("token = %s" % result["token"])

    if args.no_save:
        print("\n--no-save：没有写文件。要保留请加 --file，或把上面的 token 手工填进账号文件。")
        return 0

    try:
        import ilife798_store as store
    except Exception as exc:  # 独立跑单文件时也不该因为少个模块就丢掉 token
        print("\n[警告] 账号文件模块不可用（%s），token 只打印不落盘。" % exc)
        return 0

    path = store.DEFAULT_ACCOUNT_FILE if not args.file else args.file
    if os.name == "nt" and len(path) > 2 and path[0] in "\\/" and path[2] in "\\/":
        path = "%s:/%s" % (path[1].upper(), path[3:].replace("\\", "/"))
    path = os.path.normpath(path)
    try:
        entries = store.read_entries(path)
    except Exception as exc:
        print("\n[错误] 读不了 %s：%s（token 未保存）" % (path, exc))
        return 1
    before = store.find_entry(entries, result["uid"])
    # 配额：只有到期日一个维度。新账号必须显式给；老账号沿用原值（不重填、不覆盖）
    expires = str(getattr(args, "expires", "") or "").strip()
    allow_unlimited = bool(getattr(args, "allow_unlimited", False))
    # uid 或手机号任一命中就算老号：老号重登不该被要求重填到期日
    known = before is not None or any(
        str(item.get("phone") or "").strip() == str(args.phone).strip()
        or str(item.get("name") or "").strip() == str(args.phone).strip()
        for item in entries
    )
    if expires:
        try:
            import ilife798_quota as quota
        except Exception:
            quota = None
        if quota is not None:
            ok_exp, normalized, note = quota.parse_expiry(expires)
            if not ok_exp:
                print("\n[错误] 到期日没看懂：%s（token 未保存）" % note)
                return 1
            expires = normalized
            print("配额：到期 %s（%s），到期后删除该账号" % (expires, note))
    elif allow_unlimited:
        expires = ""
        print("配额：不过期（--allow-unlimited 显式放行）")
    elif known:
        print("配额：沿用该账号原有的到期日（老号重登不重填）")
    else:
        print("\n[错误] 新账号必须给 --expires 日期（或 --allow-unlimited）：uid=%s 不在 %s 里"
              % (result["uid"], path))
        return 1
    try:
        action = store.upsert_entry(
            entries,
            args.name or args.phone,
            result["uid"],
            "" if args.mini else result["token"],
            result["token"] if args.mini else "",
            expires=expires,
            overwrite=True,
            require_expiry=not allow_unlimited,
        )
    except store.QuotaRequired as exc:
        print("\n[错误] 新账号必须给 --expires 日期：%s（token 未保存）" % exc)
        return 1
    try:
        saved = store.save_entries(path, entries)
    except Exception as exc:
        print("\n[错误] 写入 %s 失败：%s（token 未保存）" % (path, exc))
        return 1
    label = {"added": "新增", "merged": "合并", "updated": "覆盖旧 token"}.get(action, action)
    print("\n已写入 %s（%s，%d 条）：%s 的 %s = %s"
          % (saved, label, len(entries), result["uid"],
             "mini_token" if args.mini else "app_token", store.mask_token(result["token"])))
    if before and not args.mini and before.get("app_token") and before.get("app_token") != result["token"]:
        print("（旧的 app_token 已被新值替换）")
    if before and args.mini and before.get("mini_token") and before.get("mini_token") != result["token"]:
        print("（旧的 mini_token 已被新值替换）")
    print("跑批时加上这个文件即可：--source %s" % saved.replace("\\", "/"))
    if os.path.normcase(os.path.abspath(saved)) != os.path.normcase(os.path.abspath(store.DEFAULT_ACCOUNT_FILE)):
        print("（提示：默认写的是账号库 %s，这次因为 --file 写了别处）" % store.DEFAULT_ACCOUNT_FILE.replace("\\", "/"))
    return 0


def _normalize_account(obj):
    """同时接受 accounts.json 的条目与官方备份里的 BackupAccount（appToken/token）。"""
    return {
        "name": obj.get("name") or obj.get("phone") or obj.get("uid") or "账号",
        "uid": str(obj.get("uid") or ""),
        "phone": obj.get("phone") or "",
        "app_token": obj.get("app_token") or obj.get("appToken") or "",
        "mini_token": obj.get("mini_token") or obj.get("token") or "",
    }


def load_accounts(paths, backups, names=None):
    """汇总多个来源并按 uid 合并；同一账号的 App / 小程序 token 互补。"""
    import ilife798_quota as _quota      # 只为了 load_json 的「被替换时重试」

    raw = []
    for p in paths or []:
        data = _quota.load_json(p)
        items = data if isinstance(data, list) else (data.get("accounts") or [])
        raw.extend(items)
    for p in backups or []:
        text = sys.stdin.read() if p == "-" else open(p, "r", encoding="utf-8").read()
        doc = json.loads(text)
        if not isinstance(doc, dict) or not isinstance(doc.get("accounts"), list):
            raise SystemExit("%s 不是有效备份：缺少 accounts 数组" % p)
        log("备份导入 %d 个账号（version=%s）" % (len(doc["accounts"]), doc.get("version")))
        raw.extend(doc["accounts"])

    want = set(x.strip() for x in names.split(",") if x.strip()) if names else None
    merged, order, skipped = {}, [], 0
    for item in raw:
        acc = _normalize_account(item)
        if not acc["uid"] or not (acc["app_token"] or acc["mini_token"]):
            skipped += 1
            continue
        if want and acc["name"] not in want and acc["uid"] not in want:
            continue
        cur = merged.get(acc["uid"])
        if cur is None:
            merged[acc["uid"]] = acc
            order.append(acc["uid"])
        else:
            if acc["app_token"] and not cur["app_token"]:
                cur["app_token"] = acc["app_token"]
            if acc["mini_token"] and not cur["mini_token"]:
                cur["mini_token"] = acc["mini_token"]
            if cur["name"] == "账号" and acc["name"] != "账号":
                cur["name"] = acc["name"]
            log("同一账号多条记录已合并：%s（uid=%s）" % (cur["name"], cur["uid"]))
    if skipped:
        log("跳过 %d 条缺少 uid 或 token 的条目" % skipped)
    accounts = [merged[u] for u in order]
    if not accounts:
        raise SystemExit("没有可用账号：检查 uid / token 是否为空，或 --names 是否过滤过严")
    return accounts


def cmd_run(args):
    _load_secrets(args)
    if not args.accounts and not args.import_backup:
        raise SystemExit("至少给一个账号来源：--accounts 或 --import-backup")
    missing = [n for n, v in (("SIGN_SALT", args.app_salt), ("MINI_SIGN_SALT", args.mini_salt)) if not v]
    if missing:
        log("警告：缺少 %s，对应通道的 score-send 会验签失败" % "、".join(missing))

    accounts = load_accounts(args.accounts, args.import_backup, args.names)
    # 一天一次 + 每日增量目标：今天跑过且达标才跳过；跑过但没拿到
    # 小程序 100 / App 200 / 双端 300（左右按 90% 算）的账号放回本轮重跑。
    try:
        import ilife798_quota as quota
        uids = [str(a.get("uid") or "") for a in accounts]
        ran = set(quota.filter_ran_today(list(args.accounts or []), uids))
        short = quota.ran_today_unmet(list(args.accounts or []), uids)
    except Exception as exc:
        ran = set()
        short = []
        log("配额模块不可用，跳过「今天已跑」过滤：%s" % exc)
    if short:
        short_names = [a["name"] for a in accounts if str(a.get("uid") or "") in short]
        log("今天跑过但未达每日增量目标，重新执行 %d 个：%s" % (len(short_names), "、".join(short_names)))
    if ran:
        skipped = [a["name"] for a in accounts if str(a.get("uid") or "") in ran]
        log("今天已经达标，跳过 %d 个：%s（明天再跑）" % (len(skipped), "、".join(skipped)))
        accounts = [a for a in accounts if str(a.get("uid") or "") not in ran]
        if not accounts:
            log("本轮没有可跑账号：全部都在今天达标了")
            return 0
    log("载入 %d 个账号：%s" % (len(accounts), "、".join(a["name"] for a in accounts)))
    for a in accounts:
        log("  %s  uid=%s  通道=%s" % (a["name"], a["uid"],
            "+".join(c for c, k in (("App", "app_token"), ("小程序", "mini_token")) if a[k]) or "无"))

    if args.dry_run:
        log("dry-run：只打印计划，不发 score-send")

    workers = max(1, min(args.workers, len(accounts)))
    log("并发度 %d" % workers)
    results = []
    lock = threading.Lock()

    def work(acc):
        # 每个账号一个 Client：限流器必须独立，共用一份会让并行账号互相打乱 30 秒节奏
        client = Client(args.gateway, args.app_salt, args.mini_salt)
        try:
            r = run_account(client, acc, args)
        except SessionExpired as e:
            r = {"name": acc.get("name", "?"), "gained": 0, "message": "会话过期：%s" % e}
        except Exception as e:
            r = {"name": acc.get("name", "?"), "gained": 0, "message": "执行失败：%s" % e}
        with lock:
            results.append(r)
        return r

    if workers == 1:
        for acc in accounts:
            work(acc)
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(work, accounts))

    print("\n===== 汇总 =====")
    total = 0
    for r in results:
        total += int(r.get("gained") or 0)
        print("%s：%s" % (r["name"], r["message"]))
    print("合计：%d 分" % total)

    if not args.dry_run and results:
        try:
            import ilife798_daily as daily
            daily.record(results)
        except Exception as exc:
            log("记录今日增量失败：%s" % exc)
        try:
            import ilife798_quota as quota
            marked = quota.mark_ran(list(args.accounts or []),
                                    [str(r.get("uid") or "") for r in results])
            if marked["marked"]:
                print("记下今天已跑 %d 个（明天自动恢复）" % len(marked["marked"]))
        except Exception as exc:
            log("记录今天已跑失败：%s" % exc)
    return 0


def cmd_probe(args):
    """连通性与凭证自检：网关、盐、token 三层依次验证。"""
    _load_secrets(args)
    client = Client(args.gateway, args.app_salt, args.mini_salt)
    png = client.fetch_captcha("probe00001")
    print("网关  : %s  ✓（captcha %d 字节）" % (args.gateway, len(png)))
    print("App盐 : %s（%d 位）" % (args.app_salt, len(args.app_salt)))
    print("mini盐: %s（%d 位）" % (args.mini_salt, len(args.mini_salt)))
    if not args.token:
        print("\n未提供 --token，跳过鉴权接口验证")
        return 0
    is_app = args.channel == "app"
    try:
        print("积分  : %s" % client.points(args.token, is_app))
        m = client.mission_list(args.token, is_app)
        print("任务  : %d 个，签到任务=%s，week_mask=%d"
              % (len(m["missions"]), m["daily_ad_id"] or "无", m["week_mask"]))
        for x in m["missions"][:8]:
            print("        %s  %2d 分  %d/%d  %s"
                  % (x["ad_id"], x["score"], x["done"], x["limit"], x["name"]))
    except SessionExpired as e:
        print("会话  : 已过期（%s）" % e)
        return 1
    except ApiError as e:
        print("接口  : 失败（%s）" % e)
        return 1
    if args.uid:
        salt = args.app_salt if is_app else args.mini_salt
        sample = sign_at("__probe__", args.token, args.uid, int(time.time() * 1000), salt)
        print("签名  : %s（adId=__probe__ 本地样本，仅校验算法可运行）" % sample)
    return 0


def main(argv):
    p = argparse.ArgumentParser(description="ILife798 PC 积分任务（不含设备控制）")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp):
        sp.add_argument("--gateway", help="API 网关，如 https://i.ilife798.com/")
        sp.add_argument("--app-salt", help="SIGN_SALT（ApplicationType 1,1）")
        sp.add_argument("--mini-salt", help="MINI_SIGN_SALT（ApplicationType 1,5）")

    s0 = sub.add_parser("selftest", help="校验签名与限流实现")
    s0.set_defaults(func=cmd_selftest)

    s1 = sub.add_parser("login", help="手机号验证码登录，拿 token")
    common(s1)
    s1.add_argument("--phone", required=True)
    s1.add_argument("--graph-code", help="图形验证码字符")
    s1.add_argument("--captcha-key", help="图形验证码 key；先不带此参数跑一次即可获得")
    s1.add_argument("--captcha-save", help="图形验证码保存路径，默认 captcha.png")
    s1.add_argument("--sms-code", help="收到的短信验证码")
    s1.add_argument("--mini", action="store_true", help="走小程序通道 1,5（积分登录）")
    s1.add_argument("--file", default="", help="登录成功后写入的账号文件，默认 C:/ilife798/accounts.json（账号库）")
    s1.add_argument("--name", default="", help="账号显示名，默认用手机号")
    s1.add_argument("--expires", default="",
                    help="到期日（新账号必填：2026-12-31 / 30 = 30 天 / +30d），到期自动删除")
    s1.add_argument("--allow-unlimited", dest="allow_unlimited", action="store_true",
                    help="显式写入「不过期」（默认新账号必须给 --expires）")
    s1.add_argument("--no-save", action="store_true", help="只打印 token，不写文件")
    s1.set_defaults(func=cmd_login)

    s3 = sub.add_parser("probe", help="自检网关/盐/token 是否可用")
    common(s3)
    s3.add_argument("--token", help="已有 token，带上则可验证鉴权接口")
    s3.add_argument("--uid", help="账号 uid")
    s3.add_argument("--channel", default="app", choices=["app", "mini"], help="token 所属通道")
    s3.set_defaults(func=cmd_probe)

    s2 = sub.add_parser("run", help="执行积分任务")
    common(s2)
    s2.add_argument("--accounts", nargs="*", default=[], help="accounts.json 路径，可多个")
    s2.add_argument("--import-backup", action="append", default=[],
                    help="直接导入 App 导出的备份 JSON（传 - 从标准输入读），免逐个登录")
    s2.add_argument("--names", help="只跑指定账号，逗号分隔（名字或 uid）")
    s2.add_argument("--workers", type=int, default=3, help="账号级并发数，默认 3")
    s2.add_argument("--max-rounds", type=int, default=0, help="单任务最多执行轮次，0 不限")
    s2.add_argument("--dry-run", action="store_true", help="只打印计划，不发请求")
    s2.set_defaults(func=cmd_run)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
