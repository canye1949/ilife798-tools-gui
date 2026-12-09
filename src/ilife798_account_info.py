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
    CODE_POINTS_NOT_FOUND,
    CODE_RATE_LIMITED,
    POINTS_QUERY_ATTEMPTS,
    POINTS_QUERY_RETRY_MS,
    ApiError,
    SessionExpired,
    token_pairs,
)

# code=1「用户不存在积分信息」不是故障，是这个 uid 在积分账本里没有档案：
# 钱包（另一套账）照样 0.02 元查得到，acc-score 直接拒。单独归类，别混进「失败」。
POINTS_MISSING = "未开通积分"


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
        "points_missing": False,   # True = 服务端没有这个号的积分档案（code=1）
        "points_source": "",       # acc-score / mission-lst（兜底命中时标出来）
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
    """读一次积分：acc-score 为主，code=1 时用任务列表的 accScoreRsp 兜底。

    三层取值顺序（每一层都按 App 通道优先、与到账核验同口径）：
        1. acc/score/acc-score            —— 正路，validScore / totalScore 都在
        2. code=1「用户不存在积分信息」    —— 换另一个通道的 token 再试一次
        3. 仍是 code=1                    —— 改读 mission-lst 的 accScoreRsp（同一份账，App 任务页就是这么显示的）
    三层都没有，才算「该号未开通积分」，且不算查询失败。
    """
    label = str(account.get("name") or account.get("uid") or "账号")
    uid = str(account.get("uid") or "")
    errors: List[str] = []
    missing: List[str] = []

    def hit(channel: str, data: Dict[str, object], source: str) -> Dict[str, object]:
        return {
            "label": label,
            "uid": uid,
            "channel": channel,
            "available": data.get("valid"),
            "accumulated": data.get("total"),
            "points_missing": False,
            "points_source": source,
            "error": "" if data.get("valid") is not None or data.get("total") is not None
                     else "%s 响应里既没有 validScore 也没有 totalScore" % channel,
            "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }

    for token, is_app in token_pairs(account):
        channel = "app" if is_app else "mini"
        for attempt in range(max(1, retries)):
            try:
                data = client.points_raw(token, is_app)
            except SessionExpired as exc:
                errors.append("%s 会话过期：%s" % (channel, exc))
                break
            except ApiError as exc:
                if exc.code == CODE_POINTS_NOT_FOUND:
                    # 这个通道没档案：先记下来，别当故障，换下一个 token；都换完再兜底
                    missing.append(channel)
                    break
                errors.append("%s %s" % (channel, exc))
                if exc.code == CODE_RATE_LIMITED and attempt + 1 < max(1, retries):
                    time.sleep(max(0, retry_ms) / 1000.0)
                    continue
                break
            except Exception as exc:
                errors.append("%s %s" % (channel, exc))
                break
            return hit(channel, data, "acc-score")

    # 兜底：所有通道都报 code=1（账号只有单通道时第一次就到这里）
    if missing and not errors:
        for token, is_app in token_pairs(account):
            channel = "app" if is_app else "mini"
            data = client.points_fallback(token, is_app)
            if data:
                result = hit(channel, data, str(data.get("source") or "mission-lst"))
                if result["available"] is not None or result["accumulated"] is not None:
                    return result
        return {
            "label": label,
            "uid": uid,
            "channel": "",
            "available": None,
            "accumulated": None,
            "points_missing": True,
            "points_source": "",
            "error": "",
            "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }

    return {
        "label": label,
        "uid": uid,
        "channel": "",
        "available": None,
        "accumulated": None,
        "points_missing": False,
        "points_source": "",
        "error": "；".join(errors) or ("%s（服务端无积分档案，钱包不受影响）" % POINTS_MISSING if missing else "没有可用 token"),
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
    result["points_missing"] = bool(scores.get("points_missing"))
    result["points_source"] = str(scores.get("points_source") or "")
    if scores.get("error"):
        errors.append("积分：%s" % scores["error"])
    elif result["points_missing"]:
        result["note"] = POINTS_MISSING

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
            if result.get("points_missing"):
                points_text = "未开通积分"
            else:
                points_text = "可用=%s 累计=%s" % (_num(result["available"]), _num(result["accumulated"]))
            log_fn("%s %s 钱包=%s%s" % (
                result["label"],
                points_text,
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


# 给别的入口（图形界面账号总览）拼表用：对外叫公开名字，别去摸下划线函数
cell_text = _num
display_width = _width
pad_cell = _pad
clip_text = _clip


def format_table(results: List[Dict[str, object]]) -> List[str]:
    """人读表格：可用积分 / 累计积分 / 钱包四项 + 备注。"""
    headers = ["账号", "通道", "可用积分", "累计积分", "现金", "赠送", "钱包合计", "钱包", "备注"]
    rows: List[List[str]] = []
    for result in results:
        # 未开通积分：数字列写「未开通」而不是「-」，一眼能和查失败区分开
        if result.get("points_missing"):
            available_text = "未开通"
            accumulated_text = "未开通"
        else:
            available_text = _num(result.get("available"))
            accumulated_text = _num(result.get("accumulated"))
        note = str(result.get("error") or "")
        if not note and result.get("points_missing"):
            note = POINTS_MISSING
        elif not note and result.get("points_source") == "mission-lst":
            note = "积分取自任务列表兜底"
        rows.append([
            str(result.get("label") or "-"),
            str(result.get("channel") or "-"),
            available_text,
            accumulated_text,
            _num(result.get("cash")),
            _num(result.get("gift")),
            _num(result.get("wallet_total")),
            _clip(str(result.get("wallet_name") or "-"), 14),
            note,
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
        "points_missing": len([r for r in results if r.get("points_missing")]),
        "failed": len([r for r in results if r.get("error")]),
        "available_sum": available_sum,
        "accumulated_sum": accumulated_sum,
        "wallet_sum": round(wallet_sum, 2),
    }


def summary_line(results: List[Dict[str, object]]) -> str:
    stats = summarize(results)
    tail = "，另有 %d 个号未开通积分" % stats["points_missing"] if stats["points_missing"] else ""
    return "共 %d 个账号：积分查到 %d · 钱包查到 %d · 失败 %d%s，可用积分合计 %d 分，钱包合计 %s" % (
        stats["total"], stats["points_ok"], stats["wallet_ok"], stats["failed"], tail,
        stats["available_sum"], _num(stats["wallet_sum"]),
    )


def payload(results: List[Dict[str, object]], state_path: str = "") -> Dict[str, object]:
    return {
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "state_path": state_path,
        "summary": summarize(results),
        "accounts": results,
    }
