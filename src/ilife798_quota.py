# -*- coding: utf-8 -*-
"""账号配额：可运行次数（runs_left）与到期日（expires_at）。

单独成模块的原因：两个方向都要用它，而它们不能互相 import ——
    ilife798_batch.py  跑完一轮后扣次数（consume_runs）
    ilife798_menu.py   录入/登录时设配额、加载时过滤（parse_quota / prune）
    ilife798_launch.py 启动清理、[e] 配额管理
menu 已经 import batch，所以 batch 不能再 import menu；逻辑落在这里两边都能用。

配额语义
    新增账号            = 必须显式给 runs_left（1 以上的整数），不再默认不限
    存量账号没有该字段   = 次数不限（历史数据保持原样；改配额里可手动清空）
    runs_left = N        = 还能跑 N 轮；每轮批量执行对每个账号扣 1
    runs_left <= 0       = 已用完，直接删掉该账号及其 token
    expires_at = 日期     = 到期当天 23:59:59 后失效
    两者可以同时存在，任一触发即删除。
"""

from __future__ import annotations

import json
import os
import shutil
from datetime import datetime, timedelta
from typing import Dict, List, Optional

RUNS_FIELD = "runs_left"
EXPIRY_FIELD = "expires_at"
EXPIRY_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y%m%d")


# ---------------------------------------------------------------- 基础文件操作


def label_of(entry: Dict[str, object]) -> str:
    for key in ("name", "phone", "uid"):
        value = str(entry.get(key) or "").strip()
        if value and value != "账号":
            return value
    return "账号"


def read_entries(path: str) -> List[Dict[str, object]]:
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if isinstance(data, dict) and isinstance(data.get("accounts"), list):
        data = data["accounts"]
    if not isinstance(data, list):
        raise ValueError("不是账号数组：%s" % path)
    return [dict(item) for item in data if isinstance(item, dict)]


def save_entries(path: str, entries: List[Dict[str, object]]) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    if parent and not os.path.isdir(parent):
        os.makedirs(parent, exist_ok=True)
    if os.path.exists(path):
        try:
            shutil.copyfile(path, path + ".bak")
        except Exception:
            pass
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(entries, handle, ensure_ascii=False, indent=2)


def is_plain_array_file(path: str) -> bool:
    """只有顶层数组的账号文件才可读写；App 备份是对象格式，绝不改写。"""
    if not os.path.exists(path):
        return False
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return isinstance(json.load(handle), list)
    except Exception:
        return False


# ---------------------------------------------------------------- 解析


def parse_expiry(text: str, base: Optional[datetime] = None) -> tuple:
    """返回 (ok, "YYYY-MM-DD" 或 "", 说明)。空字符串表示永久。"""
    raw = (text or "").strip()
    if not raw:
        return True, "", "永久"
    base = base or datetime.now()
    if raw.startswith("+"):
        body = raw[1:].strip().lower()
        unit = body[-1:] if body else ""
        try:
            amount = int(body[:-1]) if unit.isalpha() else int(body)
        except ValueError:
            return False, "", "看不懂的写法：%s（示例 +30d / +2w / 5）" % raw
        if unit in ("d", ""):
            target = base + timedelta(days=amount)
        elif unit == "w":
            target = base + timedelta(weeks=amount)
        elif unit == "m":
            target = base + timedelta(days=30 * amount)
        elif unit == "y":
            target = base + timedelta(days=365 * amount)
        else:
            return False, "", "不支持的单位：%s（可用 d/w/m/y）" % unit
        return True, target.strftime("%Y-%m-%d"), "剩 %d 天" % (target.date() - base.date()).days
    for fmt in EXPIRY_FORMATS:
        try:
            parsed = datetime.strptime(raw, fmt)
        except ValueError:
            continue
        days = (parsed.date() - base.date()).days
        if days < 0:
            return False, "", "这个日期已经过去了（%s）" % parsed.strftime("%Y-%m-%d")
        return True, parsed.strftime("%Y-%m-%d"), "剩 %d 天" % days
    return False, "", "看不懂的写法：%s（示例 5 / 2026-12-31 / +30d）" % raw


def parse_quota(text: str, base: Optional[datetime] = None) -> tuple:
    """解析配额输入，返回 (ok, runs 或 None, expires 或 "", 说明)。

    纯数字 => 可运行次数；日期或 +Nd => 到期日；空 => 都不限。
    """
    raw = (text or "").strip()
    if not raw:
        return True, None, "", "不限（次数不设限、不过期）"
    if raw.isdigit():
        runs = int(raw)
        if runs <= 0:
            return False, None, "", "次数要大于 0（留空表示不限）"
        return True, runs, "", "可跑 %d 轮（每跑一次批量扣 1）" % runs
    ok, expires, note = parse_expiry(raw, base)
    if not ok:
        return False, None, "", note
    return True, None, expires, "到期 %s（%s）" % (expires, note)


def parse_required_runs(text: str) -> tuple:
    """新账号的配额：必须显式给次数，空值不再等于「不限」。

    返回 (ok, runs 或 None, 说明)。只接受 1 以上的整数 —— 想给无限额度必须走
    显式开关（resolve_runs 的 allow_unlimited / --allow-unlimited），
    避免「新号忘了填就永久跑」这种事故。
    """
    raw = (text or "").strip()
    if not raw:
        return False, None, "必须填可运行次数（1 以上的整数），留空不再等于不限"
    if not raw.isdigit():
        return False, None, "只接受 1 以上的整数（收到 %r）" % raw
    runs = int(raw)
    if runs <= 0:
        return False, None, "次数要大于 0（1 以上）"
    return True, runs, "可跑 %d 轮（每跑一次批量扣 1）" % runs


def resolve_runs(text: str, allow_unlimited: bool = False) -> tuple:
    """命令行参数 → (ok, runs 或 None, 说明)。

    allow_unlimited=True 时，空文本才被解释成「次数不限」；
    默认空文本 = 少填了配额，直接判失败。
    """
    raw = (text or "").strip()
    if not raw:
        if allow_unlimited:
            return True, None, "次数不限（显式放行）"
        return False, None, "缺配额：请给 --runs N（1 以上的整数）"
    return parse_required_runs(raw)


def ask_required_runs(prompt_fn, prompt: str = "可运行次数（必填，1 以上的整数）",
                      tries: int = 3) -> tuple:
    """反复问，直到拿到合法次数；问满 tries 次仍不给就返回 (False, None, 原因)。

    prompt_fn 是各模块自己的 ask(prompt, default) —— 这里只管校验与重问，
    不把 menu / launch / gui 的输入方式绑死在一起。
    """
    note = ""
    for _ in range(max(1, int(tries))):
        text = prompt_fn(prompt if not note else "%s —— %s" % (prompt, note), "")
        ok, runs, note = parse_required_runs(text)
        if ok:
            return True, runs, note
    return False, None, note or "没有给出配额"


def phone_known(path: str, phone: str) -> bool:
    """账号库里是否已有这个手机号（老号重登不必重填配额，按原值保留）。"""
    phone = (phone or "").strip()
    if not phone:
        return False
    try:
        entries = read_entries(path)
    except Exception:
        return False
    for entry in entries:
        if str(entry.get("phone") or "").strip() == phone:
            return True
        if str(entry.get("name") or "").strip() == phone:
            return True
    return False


# ---------------------------------------------------------------- 判定


def runs_left(entry: Dict[str, object]) -> Optional[int]:
    raw = entry.get(RUNS_FIELD)
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def is_exhausted(entry: Dict[str, object]) -> bool:
    left = runs_left(entry)
    return left is not None and left <= 0


def expiry_deadline(entry: Dict[str, object]) -> Optional[datetime]:
    raw = str(entry.get(EXPIRY_FIELD) or "").strip()
    if not raw:
        return None
    for fmt in EXPIRY_FORMATS:
        try:
            return datetime.strptime(raw, fmt).replace(hour=23, minute=59, second=59)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def is_expired(entry: Dict[str, object], now: Optional[datetime] = None) -> bool:
    deadline = expiry_deadline(entry)
    if deadline is None:
        return False
    return (now or datetime.now()) > deadline


def days_left(entry: Dict[str, object], now: Optional[datetime] = None) -> Optional[int]:
    deadline = expiry_deadline(entry)
    if deadline is None:
        return None
    return (deadline.date() - (now or datetime.now()).date()).days


def expiry_text(entry: Dict[str, object]) -> str:
    raw = str(entry.get(EXPIRY_FIELD) or "").strip()
    if not raw:
        return "不过期"
    left = days_left(entry)
    if left is None:
        return raw
    if left < 0:
        return "%s（已过期 %d 天）" % (raw, -left)
    if left == 0:
        return "%s（今天到期）" % raw
    return "%s（剩 %d 天）" % (raw, left)


def quota_text(entry: Dict[str, object]) -> str:
    left = runs_left(entry)
    if left is None:
        runs_part = "次数不限"
    elif left <= 0:
        runs_part = "已用完"
    else:
        runs_part = "剩 %d 次" % left
    return "%s · %s" % (runs_part, expiry_text(entry))


def is_dead(entry: Dict[str, object], now: Optional[datetime] = None) -> bool:
    return is_exhausted(entry) or is_expired(entry, now)


# ---------------------------------------------------------------- 清理 / 扣减


def prune(path: str, now: Optional[datetime] = None, dry_run: bool = False) -> Dict[str, object]:
    """删掉已到期或用完次数的条目（凭证随之消失）。写前留 .bak。"""
    result = {"path": path, "removed": [], "kept": 0, "skipped": ""}
    if not os.path.exists(path):
        result["skipped"] = "文件不存在"
        return result
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except Exception as exc:
        result["skipped"] = "读取失败：%s" % exc
        return result
    if isinstance(data, dict):
        result["skipped"] = "App 备份格式（不改写）"
        return result
    if not isinstance(data, list):
        result["skipped"] = "不是账号数组"
        return result

    now = now or datetime.now()
    kept, removed = [], []
    for item in data:
        if not isinstance(item, dict):
            continue
        if is_dead(item, now):
            removed.append(label_of(item))
        else:
            kept.append(item)
    result["removed"] = removed
    result["kept"] = len(kept)
    if removed and not dry_run:
        save_entries(path, kept)
    return result


def consume_runs(paths: List[str], uids: List[str], amount: int = 1) -> Dict[str, object]:
    """每跑完一轮，对参与的账号各扣一次；扣到 0 的立刻从文件里删掉。

    没有 runs_left 字段的账号（次数不限）什么都不做，文件也不会被改写。
    返回 {"decayed": [(名字, 剩余)], "removed": [名字], "touched": [文件]}。
    """
    out: Dict[str, object] = {"decayed": [], "removed": [], "touched": [], "skipped": []}
    wanted = {str(uid) for uid in uids if str(uid or "").strip()}
    if not wanted or amount <= 0:
        return out

    for path in dict.fromkeys(p for p in paths if p):
        if not is_plain_array_file(path):
            out["skipped"].append(path)
            continue
        try:
            entries = read_entries(path)
        except Exception as exc:
            out["skipped"].append("%s（%s）" % (path, exc))
            continue

        changed = False
        kept: List[Dict[str, object]] = []
        for entry in entries:
            uid = str(entry.get("uid") or "")
            left = runs_left(entry)
            if uid not in wanted or left is None:
                kept.append(entry)
                continue
            changed = True
            remaining = left - amount
            if remaining <= 0:
                out["removed"].append(label_of(entry))
                continue
            entry[RUNS_FIELD] = remaining
            out["decayed"].append((label_of(entry), remaining))
            kept.append(entry)

        if changed:
            save_entries(path, kept)
            out["touched"].append(path)
    return out
