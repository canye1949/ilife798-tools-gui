# -*- coding: utf-8 -*-
"""账号信息总览：联网查「积分」和「钱包余额」，一次列成一张表。

跑批回答的是「任务跑成了没」，余额基线回答的是「比上次多了多少」，这个模块回答
**这个号现在能用多少分、钱包里还有多少钱**。两个都是只读 GET，不发 score-send。

关于两个积分数字（acc/score/acc-score 的 data 里同时给了）
    validScore  可用积分 —— App「积分明细」页显示的「可用积分」，能拿去兑换的余额
    totalScore  累计积分 —— 历史累计（含已花掉的），App 只用来算增量
实测同一个号 validScore=9565 / totalScore=43235：拿 totalScore 当余额会大好几倍，
所以表格主列是**可用积分**，累计积分单独一列，不做减法猜测。

    钱包余额    acc/wallet/owner?all=true 的 aw（当前钱包）
                  olCash / olGift  线上现金 / 线上赠送
                  ofCash / ofGift  线下现金 / 线下赠送
                  total            钱包合计

字段名对齐 shared/.../data/api/IlifeApi.kt 的 parseWallet：
    id=钱包 id, ep.id=eid（提现要它）, ep.name=钱包名, owner.id=归属
    ep.setting.olcharge / olrefund 决定能不能充值 / 退款

永远是实时值：没有缓存模式，也不读 balance-state.json 装成查询结果。
一个账号查失败不影响别的账号：失败的那行备注里写原因，其余照常出数。
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Dict, List, Optional

from ilife798_pc import (
    CODE_RATE_LIMITED,
    POINTS_QUERY_ATTEMPTS,
    POINTS_QUERY_RETRY_MS,
    ApiError,
    SessionExpired,
    token_pairs,
)


def _empty_result(account: Dict[str, object]) -> Dict[str, object]:
    return {
        "label": str(account.get("name") or account.get("phone") or account.get("uid") or "账号"),
        "uid": str(account.get("uid") or ""),
        "channel": "",
        "available": None,      # validScore：可用积分（就是 App 里那个余额）
        "accumulated": None,    # totalScore：历史累计，含已花掉的
        "cash": None,
        "gift": None,
        "offline_cash": None,
        "offline_gift": None,
        "wallet_total": None,
        "wallet_name": "",
        "wallet_id": "",
        "wallet_eid": "",
        "error": "",
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def _wallet_token(account: Dict[str, object]) -> str:
    """钱包端点只认 App 通道头（Kotlin 里都是 APP_TYPE_DEVICE），所以优先 app_token。"""
    pairs = token_pairs(account)
    for token, is_app in pairs:
        if is_app:
            return token
    return pairs[0][0] if pairs else ""


def _read_scores(client, account: Dict[str, object], retries: int, retry_ms: int) -> Dict[str, object]:
    """读一次 acc-score，把可用 / 累计分开返回。App 通道优先，与到账核验同口径。"""
    label = str(account.get("name") or account.get("uid") or "账号")
    uid = str(account.get("uid") or "")
    errors: List[str] = []
    for token, is_app in token_pairs(account):
        channel = "app" if is_app else "mini"
        for attempt in range(max(1, retries)):
            try:
                data = client.points_raw(token, is_app)
            except SessionExpired as exc:
                errors.append("%s 会话过期：%s" % (channel, exc))
                break
            except ApiError as exc:
                errors.append("%s %s" % (channel, exc))
                if exc.code == CODE_RATE_LIMITED and attempt + 1 < max(1, retries):
                    time.sleep(max(0, retry_ms) / 1000.0)
                    continue
                break
            except Exception as exc:
                errors.append("%s %s" % (channel, exc))
                break
            return {
                "label": label,
                "uid": uid,
                "channel": channel,
                "available": data.get("valid"),
                "accumulated": data.get("total"),
                "error": "" if data.get("valid") is not None or data.get("total") is not None
                         else "%s 响应里既没有 validScore 也没有 totalScore" % channel,
                "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
    return {
        "label": label,
        "uid": uid,
        "channel": "",
        "available": None,
        "accumulated": None,
        "error": "；".join(errors) or "没有可用 token",
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def query_one(
    client,
    account: Dict[str, object],
    retries: int = POINTS_QUERY_ATTEMPTS,
    retry_ms: int = POINTS_QUERY_RETRY_MS,
) -> Dict[str, object]:
    """查一个账号的积分 + 钱包。两段分别容错：积分挂了钱包照样显示，反之亦然。"""
    result = _empty_result(account)
    errors: List[str] = []

    scores = _read_scores(client, account, retries, retry_ms)
    result["available"] = scores.get("available")
    result["accumulated"] = scores.get("accumulated")
    result["channel"] = scores.get("channel") or ""
    if scores.get("error"):
        errors.append("积分：%s" % scores["error"])

    token = _wallet_token(account)
    if not token:
        errors.append("钱包：没有可用 token")
    else:
        for attempt in range(max(1, retries)):
            try:
                wallet = client.wallet_owner(token)
            except SessionExpired as exc:
                errors.append("钱包：会话过期（%s）" % exc)
                break
            except ApiError as exc:
                if exc.code == CODE_RATE_LIMITED and attempt + 1 < max(1, retries):
                    time.sleep(max(0, retry_ms) / 1000.0)
                    continue
                errors.append("钱包：%s" % exc)
                break
            except Exception as exc:  # 网络/解析都可能炸，别让整个表挂掉
                errors.append("钱包：%s" % exc)
                break
            active = wallet.get("active") or {}
            if not active:
                errors.append("钱包：响应里没有 aw（未开通钱包？）")
                break
            result["cash"] = active.get("cash")
            result["gift"] = active.get("gift")
            result["offline_cash"] = active.get("offline_cash")
            result["offline_gift"] = active.get("offline_gift")
            result["wallet_total"] = active.get("total")
            result["charge_enabled"] = active.get("charge_enabled")
            result["refund_enabled"] = active.get("refund_enabled")
            result["wallet_name"] = active.get("name") or ""
            result["wallet_id"] = active.get("id") or ""
            result["wallet_eid"] = active.get("eid") or ""
            break

    result["error"] = "；".join(errors)
    return result


def check_accounts(
    client_factory: Callable[[Dict[str, object]], object],
    accounts: List[Dict[str, object]],
    workers: int = 3,
    retries: int = POINTS_QUERY_ATTEMPTS,
    retry_ms: int = POINTS_QUERY_RETRY_MS,
    log_fn: Optional[Callable[[str], None]] = None,
) -> List[Dict[str, object]]:
    """并发查所有账号，保持输入顺序返回。"""
    slots = max(1, min(int(workers or 1), len(accounts) or 1))

    def one(account: Dict[str, object]) -> Dict[str, object]:
        result = query_one(client_factory(account), account, retries=retries, retry_ms=retry_ms)
        if log_fn:
            log_fn("%s 可用=%s 累计=%s 钱包=%s%s" % (
                result["label"],
                _num(result["available"]),
                _num(result["accumulated"]),
                _num(result["wallet_total"]),
                ("（%s）" % result["error"]) if result["error"] else "",
            ))
        return result

    if slots == 1 or len(accounts) <= 1:
        return [one(account) for account in accounts]
    with ThreadPoolExecutor(max_workers=slots) as pool:
        return list(pool.map(one, accounts))


def _width(text: str) -> int:
    """终端显示宽度：CJK 与全角标点算 2 列，否则表格会歪。"""
    width = 0
    for char in text:
        width += 2 if ord(char) > 0x2E80 else 1
    return width


def _pad(text: str, width: int) -> str:
    return text + " " * max(0, width - _width(text))


def _clip(text: str, limit: int) -> str:
    """按显示宽度截断（CJK 算 2 列），尾巴用 … 收。"""
    if _width(text) <= limit:
        return text
    out, used = "", 0
    for char in text:
        cost = 2 if ord(char) > 0x2E80 else 1
        if used + cost > limit - 1:
            break
        out += char
        used += cost
    return out + "…"


def _num(value: object) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return ("%.2f" % value).rstrip("0").rstrip(".") if value != int(value) else "%d" % int(value)
    return str(value)


# 给别的入口（启动器账号总览）拼表用：对外叫公开名字，别去摸下划线函数
cell_text = _num
display_width = _width
pad_cell = _pad
clip_text = _clip


def format_table(results: List[Dict[str, object]]) -> List[str]:
    """人读表格：可用积分 / 累计积分 / 钱包四项 + 备注。"""
    headers = ["账号", "通道", "可用积分", "累计积分", "现金", "赠送", "钱包合计", "钱包", "备注"]
    rows: List[List[str]] = []
    for result in results:
        rows.append([
            str(result.get("label") or "-"),
            str(result.get("channel") or "-"),
            _num(result.get("available")),
            _num(result.get("accumulated")),
            _num(result.get("cash")),
            _num(result.get("gift")),
            _num(result.get("wallet_total")),
            _clip(str(result.get("wallet_name") or "-"), 14),
            str(result.get("error") or ""),
        ])
    widths = [max([_width(headers[i])] + [_width(row[i]) for row in rows]) for i in range(len(headers))]
    lines = ["  ".join(_pad(headers[i], widths[i]) for i in range(len(headers))).rstrip()]
    lines.append("  ".join("-" * widths[i] for i in range(len(headers))))
    for row in rows:
        lines.append("  ".join(_pad(row[i], widths[i]) for i in range(len(headers))).rstrip())
    return lines


def summarize(results: List[Dict[str, object]]) -> Dict[str, object]:
    ok = [r for r in results if r.get("available") is not None]
    wallet_ok = [r for r in results if r.get("wallet_total") is not None]
    available_sum = sum(int(r["available"]) for r in ok if r.get("available") is not None)
    accumulated_sum = sum(
        int(r["accumulated"]) for r in results if r.get("accumulated") is not None
    )
    wallet_sum = sum(float(r["wallet_total"]) for r in wallet_ok if r.get("wallet_total") is not None)
    return {
        "total": len(results),
        "points_ok": len(ok),
        "wallet_ok": len(wallet_ok),
        "failed": len([r for r in results if r.get("error")]),
        "available_sum": available_sum,
        "accumulated_sum": accumulated_sum,
        "wallet_sum": round(wallet_sum, 2),
    }


def summary_line(results: List[Dict[str, object]]) -> str:
    stats = summarize(results)
    return "共 %d 个账号：积分查到 %d · 钱包查到 %d · 失败 %d，可用积分合计 %d 分，钱包合计 %s" % (
        stats["total"], stats["points_ok"], stats["wallet_ok"], stats["failed"],
        stats["available_sum"], _num(stats["wallet_sum"]),
    )


def payload(results: List[Dict[str, object]], state_path: str = "") -> Dict[str, object]:
    return {
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "state_path": state_path,
        "summary": summarize(results),
        "accounts": results,
    }
