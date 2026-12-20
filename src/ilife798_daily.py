# -*- coding: utf-8 -*-
"""每日积分增量目标：小程序 100 / App 200 / 双端 300，“左右”按 90% 算达标线。

与 quota.py 的关系：
    quota.filter_ran_today 只认 last_run（今天跑过就跳过）；
    本模块回答“今天跑过但没拿到目标增量怎么办”——没达标就当作没跑完，
    调用方（GUI 跑批页 / CLI）会把这种账号重新放回本轮执行。

账本文件 daily-gain.json：
    {"version":1, "updated_at":"", "days":{"YYYY-MM-DD":{"<uid>":{"label":"", "app":0, "mini":0, "total":0}}}}
    按 uid → 日期记录；只保留最近 KEEP_DAYS 天。

目标口径（按账号可用通道算）：
    只有 mini_token        → 小程序端，目标 100
    只有 app_token         → App 端，目标 200
    两个 token 都有        → 双端，目标 300
    都没 token             → 无目标，不参与过滤
“左右”用 TOLERANCE=0.9：达标线 = ceil(目标 × 0.9)（100→90，200→180，300→270）。
可用环境变量覆盖：ILIFE798_TARGET_MINI / ILIFE798_TARGET_APP / ILIFE798_TARGET_BOTH /
ILIFE798_TARGET_TOLERANCE / ILIFE798_DAILY_GAIN。
"""

from __future__ import annotations

import json
import math
import os
import time
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Sequence

VERSION = 1
DATE_ONLY = "%Y-%m-%d"

DEFAULT_TARGET_MINI = 100
DEFAULT_TARGET_APP = 200
DEFAULT_TARGET_BOTH = 300
DEFAULT_TOLERANCE = 0.9
KEEP_DAYS = 7

DEFAULT_LEDGER = "C:/ilife798/daily-gain.json"

KIND_MINI = "mini"
KIND_APP = "app"
KIND_BOTH = "both"
KIND_NONE = ""

KIND_LABELS = {KIND_MINI: "小程序", KIND_APP: "App", KIND_BOTH: "双端", KIND_NONE: "无"}


# ---------------------------------------------------------------- 路径与读写


def resolve_ledger_path(path: Optional[str] = None) -> str:
    target = (path or "").strip().strip('"').strip("'")
    if not target:
        target = os.environ.get("ILIFE798_DAILY_GAIN") or DEFAULT_LEDGER
    if os.name == "nt" and len(target) > 2 and target[0] in "\\/" and target[2] in "\\/":
        target = "%s:/%s" % (target[1].upper(), target[3:].replace("\\", "/"))
    return os.path.normpath(target)


def empty_ledger() -> Dict[str, object]:
    return {"version": VERSION, "updated_at": "", "days": {}}


def load_ledger(path: Optional[str] = None) -> Dict[str, object]:
    """读账本；不存在 / 损坏 / 格式不对一律退化成空账本，绝不让跑批挂掉。"""
    target = resolve_ledger_path(path)
    try:
        with open(target, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except Exception:
        return empty_ledger()
    if not isinstance(data, dict) or not isinstance(data.get("days"), dict):
        return empty_ledger()
    ledger = empty_ledger()
    ledger.update(data)
    return ledger


def save_ledger(ledger: Dict[str, object], path: Optional[str] = None) -> str:
    target = resolve_ledger_path(path)
    parent = os.path.dirname(target)
    if parent and not os.path.isdir(parent):
        os.makedirs(parent, exist_ok=True)
    tmp = target + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(ledger, handle, ensure_ascii=False, indent=2)
    os.replace(tmp, target)
    return target


def _prune(ledger: Dict[str, object], now: Optional[datetime] = None) -> None:
    today = (now or datetime.now()).date()
    oldest = (today - timedelta(days=KEEP_DAYS - 1)).strftime(DATE_ONLY)
    days = ledger.get("days")
    if not isinstance(days, dict):
        ledger["days"] = {}
        return
    for day in list(days.keys()):
        if str(day) < oldest:
            days.pop(day, None)


# ---------------------------------------------------------------- 目标


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return default
    return value if 0 < value <= 1 else default


def targets() -> Dict[str, int]:
    return {
        KIND_MINI: _env_int("ILIFE798_TARGET_MINI", DEFAULT_TARGET_MINI),
        KIND_APP: _env_int("ILIFE798_TARGET_APP", DEFAULT_TARGET_APP),
        KIND_BOTH: _env_int("ILIFE798_TARGET_BOTH", DEFAULT_TARGET_BOTH),
    }


def tolerance() -> float:
    return _env_float("ILIFE798_TARGET_TOLERANCE", DEFAULT_TOLERANCE)


def kind_of(entry: Dict[str, object]) -> str:
    app_token = str((entry or {}).get("app_token") or "")
    mini_token = str((entry or {}).get("mini_token") or "")
    if app_token and mini_token:
        return KIND_BOTH
    if app_token:
        return KIND_APP
    if mini_token:
        return KIND_MINI
    return KIND_NONE


def threshold_for(target: int, ratio: Optional[float] = None) -> int:
    ratio = tolerance() if ratio is None else ratio
    return max(1, int(math.ceil(int(target) * float(ratio))))


def target_of(entry: Dict[str, object]) -> Dict[str, object]:
    """返回 {"kind", "label", "target", "threshold"}；无通道时 target=0。"""
    kind = kind_of(entry)
    table = targets()
    target = int(table.get(kind, 0)) if kind else 0
    return {
        "kind": kind,
        "label": KIND_LABELS.get(kind, "无"),
        "target": target,
        "threshold": threshold_for(target) if target else 0,
    }


# ---------------------------------------------------------------- 账本查询 / 记录


def _day_bucket(ledger: Dict[str, object], day: str, create: bool = False) -> Dict[str, object]:
    days = ledger.setdefault("days", {}) if create else (ledger.get("days") or {})
    if not isinstance(days, dict):
        return {}
    bucket = days.get(day)
    if not isinstance(bucket, dict):
        if not create:
            return {}
        bucket = {}
        days[day] = bucket
    return bucket


def gains_of(ledger: Dict[str, object], uid: str, now: Optional[datetime] = None) -> Dict[str, int]:
    day = (now or datetime.now()).strftime(DATE_ONLY)
    entry = _day_bucket(ledger, day).get(str(uid or ""))
    if not isinstance(entry, dict):
        return {"app": 0, "mini": 0, "total": 0}
    app = int(entry.get("app") or 0)
    mini = int(entry.get("mini") or 0)
    total = int(entry.get("total") if entry.get("total") is not None else app + mini)
    return {"app": app, "mini": mini, "total": total}


def record(results: Sequence[object], path: Optional[str] = None,
           now: Optional[datetime] = None) -> Dict[str, object]:
    """把本轮各账号的 gained 累加进今日账本。

    results 既可以是 AccountResult 对象（有 uid / gained / channel 属性），
    也可以是 {"uid": ..., "gained": ..., "channel": ...} 字典。
    channel 是 "app" 或 "mini" 时同时记进分通道桶；total 始终累加。
    """
    ledger = load_ledger(path)
    day = (now or datetime.now()).strftime(DATE_ONLY)
    bucket = _day_bucket(ledger, day, create=True)
    touched: Dict[str, int] = {}
    for result in results or []:
        if isinstance(result, dict):
            uid = str(result.get("uid") or "")
            gained = int(result.get("gained") or 0)
            channel = str(result.get("channel") or "")
            label = str(result.get("label") or result.get("name") or "")
        else:
            uid = str(getattr(result, "uid", "") or "")
            gained = int(getattr(result, "gained", 0) or 0)
            channel = str(getattr(result, "channel", "") or "")
            label = str(getattr(result, "label", "") or "")
        if not uid or gained <= 0:
            continue
        item = bucket.get(uid)
        if not isinstance(item, dict):
            item = {"label": label, "app": 0, "mini": 0, "total": 0}
            bucket[uid] = item
        if label:
            item["label"] = label
        item["total"] = int(item.get("total") or 0) + gained
        if channel in (KIND_APP, KIND_MINI):
            item[channel] = int(item.get(channel) or 0) + gained
        touched[uid] = int(item["total"])
    if touched:
        _prune(ledger, now)
        ledger["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        try:
            save_ledger(ledger, path)
        except Exception:
            pass
    return {"day": day, "touched": touched}


# ---------------------------------------------------------------- 状态判断


def status_of(entry: Dict[str, object], ledger: Optional[Dict[str, object]] = None,
              now: Optional[datetime] = None) -> Dict[str, object]:
    """今日增量 vs 目标：返回 kind/target/threshold/gained/app/mini/met/text。"""
    uid = str((entry or {}).get("uid") or "")
    info = target_of(entry)
    gains = gains_of(ledger or empty_ledger(), uid, now)
    target = int(info["target"])
    threshold = int(info["threshold"])
    gained = int(gains["total"])
    met = target <= 0 or gained >= threshold
    return {
        "uid": uid,
        "kind": info["kind"],
        "label": info["label"],
        "target": target,
        "threshold": threshold,
        "gained": gained,
        "app": int(gains["app"]),
        "mini": int(gains["mini"]),
        "met": bool(met),
        "text": "%d/%d" % (gained, target) if target else "无目标",
    }


def is_met(entry: Dict[str, object], ledger: Optional[Dict[str, object]] = None,
           now: Optional[datetime] = None) -> bool:
    return bool(status_of(entry, ledger, now)["met"])


def should_skip_today(entry: Dict[str, object], ledger: Optional[Dict[str, object]] = None,
                     ran_today: bool = False, now: Optional[datetime] = None) -> bool:
    """今天跑过且达到目标增量 → 跳过；跑过但没达标（或没记录）→ 重新执行。"""
    if not ran_today:
        return False
    return is_met(entry, ledger, now)


def summary_line(entries: Sequence[Dict[str, object]], ledger: Optional[Dict[str, object]] = None,
                 now: Optional[datetime] = None) -> str:
    ledger = ledger if ledger is not None else load_ledger()
    ok = 0
    short = 0
    for entry in entries or []:
        st = status_of(entry, ledger, now)
        if st["met"]:
            ok += 1
        else:
            short += 1
    return "今日差量：达标 %d 个 · 未达标 %d 个（未达标的账号下次会重新执行）" % (ok, short)
