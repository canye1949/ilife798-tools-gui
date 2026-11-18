# -*- coding: utf-8 -*-
"""积分基线：把每个账号的 totalScore 落成一份文件，跑批结束时用来自动算增量。

跑批自己的到账核验只覆盖「本轮开始 → 本轮结束」这一小段窗口，进程一退就没了；
基线把这批数字留下来，下次跑批结束就能回答跑批回答不了的问题：

    从上次跑批到现在，这个号到底涨了多少？

    UP    增长，给出 +N
    SAME  没变（服务端还没结算，或任务被过滤没跑成）
    DOWN  下降（被扣分，或者换了通道导致口径不同）
    NEW   首次建立基线，没有可比对象
    ERROR 本轮没拿到累计积分（token 过期、网关不通…）

状态文件按 uid 索引；没拿到数的账号保留上一次的好数据，别让一次网络抖动把基线冲掉。
写入用 .tmp + os.replace 原子替换，中途被杀不会留下半个 JSON。
"""

from __future__ import annotations

import json
import os
import time
from typing import Dict, List, Optional, Tuple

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
    """读基线。文件不存在、损坏、格式不对都退化成空基线，别让跑批整个挂掉。"""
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


# ---------------------------------------------------------------- 比较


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
    headers = ["账号", "通道", "当前积分", "上次", "增量", "状态", "备注"]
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
