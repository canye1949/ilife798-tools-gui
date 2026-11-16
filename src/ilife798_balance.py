# -*- coding: utf-8 -*-
"""积分余额增长检查：把「这次比上次多了多少分」做成可判定的一步。

批量跑批自己的到账核验只覆盖「本轮开始 → 本轮结束」这一小段窗口，进程一退就没了。
这个模块把每个账号的 totalScore 落成一份基线文件（默认 C:/ilife798/balance-state.json），
下一次检查时比较同一通道的增量，于是能回答一个跑批回答不了的问题：

    昨天的任务到底有没有真的到账？

    UP    增长，给出 +N
    SAME  没变（服务端还没结算，或任务被过滤没跑成）
    DOWN  下降（被扣分，或者换了通道导致口径不同）
    NEW   首次建立基线，没有可比对象
    ERROR 查询失败（token 过期、网关不通…）

状态文件按 uid 索引；查询失败的账号保留上一次的好数据，不要让一次网络抖动把基线冲掉。
"""

from __future__ import annotations

import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Dict, List, Optional, Tuple

from ilife798_pc import CODE_RATE_LIMITED, ApiError, SessionExpired, token_pairs

VERSION = 1

DEFAULT_STATE = "C:/ilife798/balance-state.json"

STATUS_NEW = "NEW"
STATUS_UP = "UP"
STATUS_SAME = "SAME"
STATUS_DOWN = "DOWN"
STATUS_ERROR = "ERROR"

STATUS_LABELS = {
    STATUS_NEW: "首次基线",
    STATUS_UP: "增长",
    STATUS_SAME: "未变",
    STATUS_DOWN: "下降",
    STATUS_ERROR: "查询失败",
}

# 这几个状态说明「还不能判定增长」，--wait 时值得再查一次
PENDING_STATUSES = (STATUS_SAME, STATUS_DOWN, STATUS_ERROR)


# ---------------------------------------------------------------- 状态文件


def resolve_state_path(path: Optional[str] = None) -> str:
    """默认 C:/ilife798/balance-state.json；顺手还原 git-bash 传来的 /c/... 形态。"""
    target = (path or "").strip().strip('"').strip("'")
    if not target:
        target = os.environ.get("ILIFE798_BALANCE_STATE") or DEFAULT_STATE
    if os.name == "nt" and len(target) > 2 and target[0] in "\\/" and target[2] in "\\/":
        target = "%s:/%s" % (target[1].upper(), target[3:].replace("\\", "/"))
    return os.path.normpath(target)


def empty_state() -> Dict[str, object]:
    return {"version": VERSION, "updated_at": "", "accounts": {}}


def load_state(path: Optional[str] = None) -> Dict[str, object]:
    """读基线。文件不存在、损坏、格式不对都退化成空基线，别让检查整个挂掉。"""
    target = resolve_state_path(path)
    if not os.path.isfile(target):
        return empty_state()
    try:
        with open(target, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except Exception:
        return empty_state()
    if not isinstance(data, dict) or not isinstance(data.get("accounts"), dict):
        return empty_state()
    data.setdefault("version", VERSION)
    data.setdefault("updated_at", "")
    state = empty_state()
    state.update(data)
    return state


def save_state(state: Dict[str, object], path: Optional[str] = None) -> str:
    """原子写：先写 .tmp 再 replace，中途被杀也不会留下半个 JSON 把基线弄坏。"""
    target = resolve_state_path(path)
    parent = os.path.dirname(target)
    if parent and not os.path.isdir(parent):
        os.makedirs(parent, exist_ok=True)
    tmp = target + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(state, handle, ensure_ascii=False, indent=2)
    os.replace(tmp, target)
    return target


def reset_state(path: Optional[str] = None) -> str:
    """清掉基线：下一次检查全部按 NEW 重新记录。"""
    target = resolve_state_path(path)
    if os.path.isfile(target):
        try:
            os.remove(target)
        except OSError:
            pass
    return target


def state_entry(result: Dict[str, object]) -> Dict[str, object]:
    """把一次成功的读取转成要落盘的基线条目。"""
    return {
        "label": result.get("label") or "",
        "uid": str(result.get("uid") or ""),
        "channel": result.get("channel") or "",
        "valid": result.get("valid"),
        "total": int(result["total"]) if result.get("total") is not None else None,
        "checked_at": result.get("checked_at") or time.strftime("%Y-%m-%d %H:%M:%S"),
    }


# ---------------------------------------------------------------- 读取 / 比较


def read_points(
    client,
    account: Dict[str, object],
    retries: int = 2,
    retry_ms: int = 5_000,
    sleep: Callable[[float], None] = time.sleep,
) -> Dict[str, object]:
    """读账号当前积分，App 通道优先 —— 与批量到账核验 _points_or_none 的口径保持一致。"""
    label = str(account.get("name") or account.get("uid") or "账号")
    uid = str(account.get("uid") or "")
    errors: List[str] = []
    for token, is_app in token_pairs(account):
        channel = "app" if is_app else "mini"
        for attempt in range(max(1, retries)):
            try:
                data = client.points(token, is_app)
            except SessionExpired as exc:
                errors.append("%s 会话过期：%s" % (channel, exc))
                break
            except ApiError as exc:
                errors.append("%s %s" % (channel, exc))
                if exc.code == CODE_RATE_LIMITED and attempt + 1 < max(1, retries):
                    sleep(max(0, retry_ms) / 1000.0)
                    continue
                break
            except Exception as exc:
                errors.append("%s %s" % (channel, exc))
                break
            total = (data or {}).get("total")
            if total is None:
                errors.append("%s 响应里没有 totalScore" % channel)
                break
            return {
                "label": label,
                "uid": uid,
                "channel": channel,
                "valid": (data or {}).get("valid"),
                "total": int(total),
                "error": "",
                "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
    return {
        "label": label,
        "uid": uid,
        "channel": "",
        "valid": None,
        "total": None,
        "error": "；".join(errors) or "没有可用 token",
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def compare(previous: Optional[Dict[str, object]], current: Dict[str, object]) -> Tuple[str, Optional[int]]:
    """返回 (状态, 增量)。通道变了或没有基线，都按 NEW 处理，免得拿两个口径硬减。"""
    if current.get("error") or current.get("total") is None:
        return STATUS_ERROR, None
    if not previous:
        return STATUS_NEW, None
    prev_total = previous.get("total")
    if prev_total is None or (previous.get("channel") or "") != (current.get("channel") or ""):
        return STATUS_NEW, None
    delta = int(current["total"]) - int(prev_total)
    if delta > 0:
        return STATUS_UP, delta
    if delta == 0:
        return STATUS_SAME, 0
    return STATUS_DOWN, delta


def check_accounts(
    client_factory: Callable[[Dict[str, object]], object],
    accounts: List[Dict[str, object]],
    state: Optional[Dict[str, object]] = None,
    workers: int = 3,
    retries: int = 2,
    retry_ms: int = 5_000,
    log_fn: Optional[Callable[[str], None]] = None,
) -> Tuple[List[Dict[str, object]], Dict[str, object]]:
    """并发查所有账号，与 state 里的基线比较；返回 (按输入顺序的结果, 新 state)。

    查询失败的账号保留旧基线条目，这样下次还能跟最后一次好数据比。
    """
    base_state = state or empty_state()
    previous_accounts = dict(base_state.get("accounts") or {})
    slots = max(1, min(int(workers or 1), len(accounts) or 1))

    def one(account: Dict[str, object]) -> Dict[str, object]:
        previous = previous_accounts.get(str(account.get("uid") or "")) or None
        current = read_points(client_factory(account), account, retries=retries, retry_ms=retry_ms)
        status, delta = compare(previous, current)
        current["status"] = status
        current["delta"] = delta
        current["previous_total"] = (previous or {}).get("total")
        current["previous_channel"] = (previous or {}).get("channel")
        if log_fn:
            log_fn(
                "%s %s：%s%s"
                % (
                    current.get("label"),
                    STATUS_LABELS.get(status, status),
                    current.get("total") if current.get("total") is not None else "-",
                    ("（%+d）" % delta) if delta else "",
                )
            )
        return current

    if slots == 1 or len(accounts) <= 1:
        results = [one(account) for account in accounts]
    else:
        with ThreadPoolExecutor(max_workers=slots) as pool:
            results = list(pool.map(one, accounts))

    new_accounts: Dict[str, object] = {}
    for result in results:
        uid = str(result.get("uid") or "")
        if not uid:
            continue
        if result.get("total") is not None:
            new_accounts[uid] = state_entry(result)
        elif uid in previous_accounts:
            new_accounts[uid] = previous_accounts[uid]
    new_state = {
        "version": VERSION,
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "accounts": new_accounts,
    }
    return results, new_state


def waiting(results: List[Dict[str, object]]) -> List[Dict[str, object]]:
    """还需要再等一等的账号：没增长、下降或查询失败。"""
    return [r for r in results if r.get("status") in PENDING_STATUSES]


# ---------------------------------------------------------------- 输出


def _width(text: str) -> int:
    """终端显示宽度：CJK 与全角标点算 2 列，否则表格会歪。"""
    width = 0
    for char in text:
        width += 2 if ord(char) > 0x2E80 else 1
    return width


def _pad(text: str, width: int) -> str:
    return text + " " * max(0, width - _width(text))


def _cell(value: object) -> str:
    if value is None:
        return "-"
    return str(value)


def format_table(results: List[Dict[str, object]]) -> List[str]:
    """人读的表格；字段顺序固定，宽度按内容算。"""
    headers = ["账号", "通道", "当前余额", "上次", "增量", "状态", "备注"]
    rows: List[List[str]] = []
    for result in results:
        delta = result.get("delta")
        rows.append(
            [
                str(result.get("label") or "-"),
                str(result.get("channel") or "-"),
                _cell(result.get("total")),
                _cell(result.get("previous_total")),
                ("%+d" % delta) if delta is not None else "-",
                STATUS_LABELS.get(str(result.get("status")), str(result.get("status"))),
                str(result.get("error") or ""),
            ]
        )
    widths = [max([_width(headers[i])] + [_width(row[i]) for row in rows]) for i in range(len(headers))]
    lines = ["  ".join(_pad(headers[i], widths[i]) for i in range(len(headers))).rstrip()]
    lines.append("  ".join("-" * widths[i] for i in range(len(headers))))
    for row in rows:
        lines.append("  ".join(_pad(row[i], widths[i]) for i in range(len(headers))).rstrip())
    return lines


def summarize(results: List[Dict[str, object]]) -> Dict[str, object]:
    counts: Dict[str, int] = {STATUS_NEW: 0, STATUS_UP: 0, STATUS_SAME: 0, STATUS_DOWN: 0, STATUS_ERROR: 0}
    gained = 0
    for result in results:
        status = str(result.get("status") or STATUS_ERROR)
        counts[status] = counts.get(status, 0) + 1
        delta = result.get("delta")
        if status == STATUS_UP and delta:
            gained += int(delta)
    return {
        "total": len(results),
        "gained": gained,
        "grown": counts[STATUS_UP],
        "unchanged": counts[STATUS_SAME],
        "dropped": counts[STATUS_DOWN],
        "fresh": counts[STATUS_NEW],
        "failed": counts[STATUS_ERROR],
    }


def summary_line(results: List[Dict[str, object]]) -> str:
    stats = summarize(results)
    return "共 %d 个账号：增长 %d · 未变 %d · 下降 %d · 首次基线 %d · 失败 %d，合计 +%d 分" % (
        stats["total"],
        stats["grown"],
        stats["unchanged"],
        stats["dropped"],
        stats["fresh"],
        stats["failed"],
        stats["gained"],
    )


def payload(
    results: List[Dict[str, object]],
    state_path: str = "",
    expect_gain: bool = False,
) -> Dict[str, object]:
    return {
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "state_path": state_path,
        "expect_gain": bool(expect_gain),
        "summary": summarize(results),
        "accounts": results,
    }


def evaluate(results: List[Dict[str, object]], expect_gain: bool = False) -> int:
    """退出码：0 正常；1 有账号查询失败；2 要求增长但有账号没增长。"""
    if not expect_gain:
        return 0
    if not results:
        return 1
    if any(r.get("status") == STATUS_ERROR for r in results):
        return 1
    if any(r.get("status") in (STATUS_SAME, STATUS_DOWN) for r in results):
        return 2
    return 0
