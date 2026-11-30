#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ILife798 API 客户端（只读版）—— 账号管理 + Actions 管理专用。

这个包**不跑批**：没有任务列表合并、没有签到、没有 score-send、没有到账核验。
留下的只有账号管理真正需要的四个动作：

    登录（手机号 + 图形码 + 短信码）   acc/login/code → acc/login
    读积分（只读 GET）                acc/score/acc-score（code=1 时用 mission-lst 兜底）
    读钱包（只读 GET）                acc/wallet/owner?all=true
    图形验证码（只读 GET）             captcha/?s=KEY

签名协议（与 Signer.kt 逐字一致，改了服务端会判「验签失败」）：
    login: md5("authCode={code}&un={phone}" + salt)

通道矩阵（ApiConfig.kt 实测定稿）：
    ApplicationType "1,1"  App     VersionCode 3.1.9                  salt=SIGN_SALT
    ApplicationType "1,5"  小程序  登录 2.0.83 / 业务 2.0.178          salt=MINI_SIGN_SALT
两通道的盐不可互换，版本号与通道必须配对。

关于两个积分数字（acc-score 的 data 里同时给了）：
    validScore  可用积分 —— App「积分明细」页显示的余额，能拿去兑换
    totalScore  累计积分 —— 历史累计（含已花掉的），App 只用来算增量
两者差别很大（实测同一个号 9565 / 43235），对外报余额必须用 validScore。
"""

import hashlib
import json
import os
import random
import string
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from email.utils import parsedate_to_datetime

# ---------------------------------------------------------------- 常量（对齐 ApiConfig.kt）

APP_TYPE_DEVICE = "1,1"
APP_TYPE_POINTS = "1,5"
VERSION_CODE = "3.1.9"
MINI_LOGIN_VERSION = "2.0.83"
MINI_VERSION = "2.0.178"
USER_AGENT = "Android_ilife798_" + VERSION_CODE

# 以下三项不在仓库里（构建期注入），是从官方 release 产物里还原出来的：
#   API_GATEWAY    https://i.ilife798.com/api/v1   （dex 字符串池；captcha 端点实测 200 image/jpeg）
#   SIGN_SALT      （源码注释明写 + Android dex + iOS shared.framework 三处一致）
#   MINI_SIGN_SALT （Android dex + iOS shared.framework 两处一致）
DEFAULT_GATEWAY = "https://i.ilife798.com/api/v1"
DEFAULT_APP_SALT = "AbCdEfGhIjKlMnOpQrStUvWxYz12345"
DEFAULT_MINI_SALT = "K9xP2QnR5T8wY3fA7cE1gJ4mL6oU0sZ"

MILLIS_THRESHOLD = 100_000_000_000

#: 同一 token 两次请求的最小间隔（对齐 TokenRateLimiter.kt），登录/查分共用。
RATE_LIMIT_MIN_INTERVAL_MS = 30_000

POINTS_QUERY_ATTEMPTS = 2
POINTS_QUERY_RETRY_MS = 5_000

CODE_OK = 0
CODE_POINTS_NOT_FOUND = 1   # acc-score：该 token 在服务端没有积分档案（号没开通过积分）
CODE_RATE_LIMITED = -98
CODE_SESSION_EXPIRED = -99


def md5(text):
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def log(msg):
    print("[%s] %s" % (time.strftime("%H:%M:%S"), msg), flush=True)


# ---------------------------------------------------------------- 签名（对齐 Signer.kt）


def sign_login(phone, code, salt):
    return md5("authCode=%s&un=%s%s" % (code, phone, salt))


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


def resolve_secrets(gateway=None, app_salt=None, mini_salt=None):
    """优先级：显式传入 > 环境变量 > 从 release 产物还原的默认值。"""
    return (
        gateway or os.environ.get("ILIFE798_API_GATEWAY") or os.environ.get("API_GATEWAY") or DEFAULT_GATEWAY,
        app_salt or os.environ.get("ILIFE798_SIGN_SALT") or os.environ.get("SIGN_SALT") or DEFAULT_APP_SALT,
        mini_salt or os.environ.get("ILIFE798_MINI_SIGN_SALT") or os.environ.get("MINI_SIGN_SALT") or DEFAULT_MINI_SALT,
    )


# ---------------------------------------------------------------- per-token 限流（对齐 TokenRateLimiter.kt）


class TokenRateLimiter:
    """同一 token 两次请求间隔不小于 min_interval_ms；不同 token 互不排队。"""

    def __init__(self, min_interval_ms=RATE_LIMIT_MIN_INTERVAL_MS):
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
        salt = self.mini_salt if is_mini else self.app_salt
        if not salt:
            raise ApiError("缺少盐：%s" % ("MINI_SIGN_SALT" if is_mini else "SIGN_SALT"))
        sign = sign_login(phone, sms_code, salt)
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
        """acc-score 原样两个数：valid=可用积分，total=累计积分（含已花掉的）。"""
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
        """向后兼容的点数查询：total 仍是 totalScore。"""
        raw = self.points_raw(token, is_app)
        return {"valid": raw["valid"], "total": raw["total"]}

    def points_fallback(self, token, is_app):
        """acc-score 报 code=1「用户不存在积分信息」时的兜底取值。

        code=1 的含义是「这个 uid 在积分账本里没有档案」：钱包照样能查（两套账），
        acc-score 直接拒绝。但同一 uid 的 mission-lst 响应里带着 accScoreRsp
        （正是 App 任务页顶部那两个数），换这个接口把数捞回来。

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

        只认 App 通道头（1,1）—— Kotlin 里两处都是 APP_TYPE_DEVICE，
        换成小程序头会拿到 code!=0。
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
