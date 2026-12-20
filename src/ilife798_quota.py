# -*- coding: utf-8 -*-
"""账号配额：只按日期算 —— 到期日（expires_at）+ 每天一次（last_run）。

单独成模块的原因：几个方向都要用它，而它们不能互相 import ——
    ilife798_batch.py     跑完一轮记「今天跑过了」（mark_ran），跑前过滤今天跑过的号
    ilife798_gui_pages.py 账号页 / 配额页：到期日、清理、录入时的必填校验（parse_expiry / prune）
    ilife798_store.py     upsert_entry / set_quota 落盘
逻辑落在这里，跑批与图形界面共用一份。

配额语义（v2026.11.24 起，次数制已废弃）
    新增账号            = 必须显式给到期日（YYYY-MM-DD / 「N 天」/「+Nd」）
    expires_at = 日期     = 到期当天 23:59:59 后失效，账号连同凭证一起删除
    expires_at 缺省/空    = 不过期（存量老数据保持原样；改配额里可以清空）
    每天一次             = last_run（YYYY-MM-DD）；同一账号当天跑过就不再跑，次日自动恢复
    runs_left            = 老版本字段，只在迁移时读一次，迁移完立刻删掉

「一天一次」的实现是「读 last_run + 跑完回写今天」：
    跑批前 filter_ran_today 取今天已跑的 uid 集合，调用方把它们从账号表里摘掉；
    真实跑完（非 dry-run）再 mark_ran 把这些 uid 的 last_run 写成今天。
"""

from __future__ import annotations

import json
import os
import shutil
import time
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Sequence

EXPIRY_FIELD = "expires_at"
LAST_RUN_FIELD = "last_run"
RUNS_FIELD = "runs_left"          # 兼容/迁移用：新代码不再写这个字段
EXPIRY_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y%m%d")
DATE_ONLY = "%Y-%m-%d"

# 原子替换被占用时的重试节奏（Windows 上「别人正在读」只会持续几毫秒）
ATOMIC_TRIES = 60
ATOMIC_SLEEP_SECONDS = 0.03


# ---------------------------------------------------------------- 基础文件操作


def label_of(entry: Dict[str, object]) -> str:
    for key in ("name", "phone", "uid"):
        value = str(entry.get(key) or "").strip()
        if value and value != "账号":
            return value
    return "账号"


def load_json(path: str, tries: int = ATOMIC_TRIES, sleep: float = ATOMIC_SLEEP_SECONDS):
    """读 JSON；碰上「文件正在被原子替换」的瞬时拒绝访问就退避重试。

    Windows 上 os.replace 生效的那一瞬间，别的进程 open 目标文件会拿到 PermissionError。
    读多写少的工具没必要上锁文件：读的一侧重试几十毫秒就过去了。
    """
    last_error: Optional[BaseException] = None
    for _attempt in range(max(1, tries)):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                return json.load(handle)
        except PermissionError as exc:      # 只重试「被占用」，文件真的不存在要立刻报
            last_error = exc
            time.sleep(sleep)
    raise last_error if last_error else RuntimeError("读不了 %s" % path)


def read_entries(path: str) -> List[Dict[str, object]]:
    if not os.path.exists(path):
        return []
    data = load_json(path)
    if isinstance(data, dict) and isinstance(data.get("accounts"), list):
        data = data["accounts"]
    if not isinstance(data, list):
        raise ValueError("不是账号数组：%s" % path)
    return [dict(item) for item in data if isinstance(item, dict)]


def save_entries(path: str, entries: List[Dict[str, object]]) -> str:
    """原子写数组：先留 .bak，再写 .tmp，最后 os.replace 换上去（与 ilife798_store 一致）。

    以前是 open(path, "w") 原地截断再 dump：跑批收尾写 last_run 的那一瞬间，
    另一个进程（比如 CLI accounts 查账号）正好读这个文件，就会拿到半个 JSON。
    改成原子替换后，读的一侧只会看到「旧文件」或「新文件」，永远看不到半个。
    """
    path = os.path.normpath(path)
    parent = os.path.dirname(os.path.abspath(path))
    if parent and not os.path.isdir(parent):
        os.makedirs(parent, exist_ok=True)
    if os.path.exists(path):
        try:
            shutil.copyfile(path, path + ".bak")
        except Exception:
            pass
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(entries, handle, ensure_ascii=False, indent=2)
    # Windows 上 os.replace 需要目标文件的删除权限，而 Python 的 open() 读文件时不共享删除：
    # 正好有人在读（比如另一个进程正在查账号）就会 WinError 5。读的窗口是毫秒级，
    # 退避重试几十次几乎必中；真的一直被占住才报错（调用方按「没记上」处理，不影响本轮结果）。
    for _attempt in range(ATOMIC_TRIES):
        try:
            os.replace(tmp, path)
            return path
        except PermissionError:
            time.sleep(ATOMIC_SLEEP_SECONDS)
    try:
        os.remove(tmp)
    except Exception:
        pass
    raise PermissionError("文件一直被占用，写不进去（稍后重试即可）：%s" % path)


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
    """返回 (ok, "YYYY-MM-DD" 或 "", 说明)。空字符串表示永久（不过期）。

    接受三种写法：
        2026-12-31 / 2026.12.9 这类日期
        +30d / +2w / +3m / +1y 这类相对天数
        30 这类纯数字 = 30 天（今天算第 1 天，即到 今天+29 天）
    """
    raw = (text or "").strip()
    if not raw:
        return True, "", "不过期"
    base = base or datetime.now()
    if raw.isdigit():
        days = int(raw)
        if days <= 0:
            return False, "", "天数要大于 0（留空 = 不过期）"
        target = (base + timedelta(days=days - 1)).date()
        return True, target.strftime(DATE_ONLY), "%d 天（今天算第 1 天）" % days
    if raw.startswith("+"):
        body = raw[1:].strip().lower()
        unit = body[-1:] if body else ""
        try:
            amount = int(body[:-1]) if unit.isalpha() else int(body)
        except ValueError:
            return False, "", "看不懂的写法：%s（示例 30 天 / 2026-12-31 / +30d）" % raw
        if amount <= 0:
            return False, "", "天数要大于 0（留空 = 不过期）"
        if unit in ("d", ""):
            delta = timedelta(days=amount - 1)
        elif unit == "w":
            delta = timedelta(days=7 * amount - 1)
        elif unit == "m":
            delta = timedelta(days=30 * amount - 1)
        elif unit == "y":
            delta = timedelta(days=365 * amount - 1)
        else:
            return False, "", "不支持的单位：%s（可用 d/w/m/y）" % unit
        target = (base + delta).date()
        return True, target.strftime(DATE_ONLY), "剩 %d 天" % (target - base.date()).days
    for fmt in EXPIRY_FORMATS:
        try:
            parsed = datetime.strptime(raw, fmt)
        except ValueError:
            continue
        days = (parsed.date() - base.date()).days
        if days < 0:
            return False, "", "这个日期已经过去了（%s）" % parsed.strftime(DATE_ONLY)
        return True, parsed.strftime(DATE_ONLY), "剩 %d 天" % days
    return False, "", "看不懂的写法：%s（示例 30 / 2026-12-31 / +30d）" % raw


def parse_quota(text: str, base: Optional[datetime] = None) -> tuple:
    """改配额用：解析输入，返回 (ok, expires 或 "", 说明)。

    空文本 = 清空到期日 = 不过期；其余一律当到期日解析。
    """
    raw = (text or "").strip()
    if not raw:
        return True, "", "不过期（已清空到期日）"
    ok, expires, note = parse_expiry(raw, base)
    if not ok:
        return False, "", note
    return True, expires, "到期 %s（%s）" % (expires, note)


def parse_required_expiry(text: str, base: Optional[datetime] = None) -> tuple:
    """新账号的配额：必须显式给到期日，空值不再等于「不过期」。

    返回 (ok, expires 或 "", 说明)。想建不过期的号必须走显式开关
    （resolve_expiry 的 allow_unlimited / --allow-unlimited），
    避免「新号忘了填就永久跑」这种事故。
    """
    raw = (text or "").strip()
    if not raw:
        return False, "", "必须填到期日（2026-12-31 / +30d / 30 天），留空不再等于不过期"
    ok, expires, note = parse_expiry(raw, base)
    if not ok:
        return False, "", note
    return True, expires, "到期 %s（%s）" % (expires, note)


def resolve_expiry(text: str, allow_unlimited: bool = False,
                   base: Optional[datetime] = None) -> tuple:
    """命令行参数 → (ok, expires 或 "", 说明)。

    allow_unlimited=True 时，空文本才被解释成「不过期」；
    默认空文本 = 少填了配额，直接判失败。
    base 只给测试用（固定「今天」），命令行不传就是真实今天。
    """
    raw = (text or "").strip()
    if not raw:
        if allow_unlimited:
            return True, "", "不过期（显式放行）"
        return False, "", "缺配额：请给 --expires 2026-12-31（或 --expires 30 = 30 天）"
    return parse_required_expiry(raw, base)


def ask_required_expiry(prompt_fn, prompt: str = "到期日（必填：2026-12-31 / +30d / 30 天）",
                        tries: int = 3) -> tuple:
    """反复问，直到拿到合法到期日；问满 tries 次仍不给就返回 (False, "", 原因)。

    prompt_fn 是各模块自己的 ask(prompt, default) —— 这里只管校验与重问，
    不把图形界面 / 命令行各自的输入方式绑死在一起。
    """
    note = ""
    for _ in range(max(1, int(tries))):
        text = prompt_fn(prompt if not note else "%s —— %s" % (prompt, note), "")
        if not (text or "").strip():
            return False, "", "没有填到期日（要不过期请加 --allow-unlimited）"
        ok, expires, note = parse_expiry(text)
        if ok:
            return True, expires, "到期 %s（%s）" % (expires, note)
    return False, "", note or "没有给出到期日"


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


def expiry_text(entry: Dict[str, object], now: Optional[datetime] = None) -> str:
    raw = str(entry.get(EXPIRY_FIELD) or "").strip()
    if not raw:
        return "不过期"
    left = days_left(entry, now)
    if left is None:
        return raw
    if left < 0:
        return "%s（已过期 %d 天）" % (raw, -left)
    if left == 0:
        return "%s（今天到期）" % raw
    return "%s（剩 %d 天）" % (raw, left)


def runs_left(entry: Dict[str, object]) -> Optional[int]:
    """已废弃：次数配额不复存在。只给「迁移前的老数据」留个读数入口。"""
    raw = entry.get(RUNS_FIELD)
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def last_run_date(entry: Dict[str, object]) -> str:
    return str(entry.get(LAST_RUN_FIELD) or "").strip()[:10]


def ran_today(entry: Dict[str, object], now: Optional[datetime] = None) -> bool:
    """这个账号今天是否已经跑过（last_run == 今天）。"""
    today = (now or datetime.now()).strftime(DATE_ONLY)
    return last_run_date(entry) == today


def quota_text(entry: Dict[str, object], now: Optional[datetime] = None) -> str:
    # now 必须一路传到 expiry_text：否则测试里固定「今天」只能改到「今日已跑/可跑」，
    # 到期天数仍按真实日期算，跨一天就变成「已过期 N 天」。
    today_state = "今日已跑" if ran_today(entry, now) else "今日可跑"
    return "%s · %s" % (expiry_text(entry, now), today_state)


def is_dead(entry: Dict[str, object], now: Optional[datetime] = None) -> bool:
    """不可用 = 已过期。次数制已经删掉，这里不再看 runs_left。"""
    return is_expired(entry, now)


# ---------------------------------------------------------------- 清理 / 迁移 / 打卡


def prune(path: str, now: Optional[datetime] = None, dry_run: bool = False) -> Dict[str, object]:
    """删掉已到期的条目（凭证随之消失）。写前留 .bak。"""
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


def runs_to_expiry(entry: Dict[str, object], now: Optional[datetime] = None) -> Optional[str]:
    """把老字段 runs_left = N 折算成到期日：N 次 × 一天一次 = 从今天起 N 天。

    今天算第 1 天，所以到期日 = 今天 + (N-1) 天。返回 "YYYY-MM-DD"，没有次数返回 None。
    """
    left = runs_left(entry)
    if left is None:
        return None
    base = (now or datetime.now()).date()
    return (base + timedelta(days=max(0, left - 1))).strftime(DATE_ONLY)


def migrate_entries(entries: List[Dict[str, object]], now: Optional[datetime] = None) -> tuple:
    """就地迁移一批条目：runs_left → expires_at，然后删掉 runs_left。

    返回 (moved, exhausted)：
        moved      = [(label, 次数, 原到期日, 新到期日)]，供调用方打印/写报告
        exhausted  = [label]，次数 <= 0（老语义「已用完」）的账号直接从列表里摘掉
    已有 expires_at 的条目取「更晚的那个」—— 迁移不该把原本更长的有效期缩短。
    """
    now = now or datetime.now()
    moved: List[tuple] = []
    exhausted: List[str] = []
    kept: List[Dict[str, object]] = []
    for entry in entries:
        left = runs_left(entry)
        if left is None:
            kept.append(entry)
            continue
        if left <= 0:
            exhausted.append(label_of(entry))
            continue
        converted = runs_to_expiry(entry, now) or ""
        old = str(entry.get(EXPIRY_FIELD) or "").strip()
        final = converted
        if old and final:
            final = max(old[:10], final)
        elif old and not final:
            final = old
        if final:
            entry[EXPIRY_FIELD] = final
        moved.append((label_of(entry), left, old, final))
        entry.pop(RUNS_FIELD, None)
        kept.append(entry)
    entries[:] = kept
    return moved, exhausted


def migrate_runs_to_expiry(paths: Sequence[str], now: Optional[datetime] = None,
                           dry_run: bool = False) -> Dict[str, object]:
    """扫账号数组文件：所有 runs_left 折成 expires_at 并删字段。

    返回 {"files": [...], "moved": [(label, runs, old, new)], "skipped": [...], "touched": [...]}
    """
    out: Dict[str, object] = {"files": [], "moved": [], "exhausted": [], "skipped": [], "touched": []}
    for path in dict.fromkeys(p for p in paths if p):
        if not is_plain_array_file(path):
            out["skipped"].append(path)
            continue
        try:
            entries = read_entries(path)
        except Exception as exc:
            out["skipped"].append("%s（%s）" % (path, exc))
            continue
        out["files"].append(path)
        moved, exhausted = migrate_entries(entries, now)
        if not moved and not exhausted:
            continue
        out["moved"].extend(moved)
        out["exhausted"].extend(exhausted)
        if not dry_run:
            save_entries(path, entries)
            out["touched"].append(path)
    return out


def _scan_day(paths: Sequence[str], uids: Sequence[str],
              now: Optional[datetime] = None, ledger_path: Optional[str] = None):
    """扫一遍账号数组文件：返回 (今天已跑且达标 uid, 今天已跑但未达标 uid)。

    “达标”由 ilife798_daily 判定：今日增量 ≥ 该账号通道的目标（小程序 100 / App 200 /
    双端 300，左右按 90% 算）。账本缺失、读不出来或模块异常时，未达标的判断按“未达标”
    处理——宁可多跑一轮，也不让当天没拿到积分的号被当成已跑。
    """
    wanted = {str(uid) for uid in uids if str(uid or "").strip()}
    if not wanted:
        return [], []
    daily = None
    ledger = None
    try:
        import ilife798_daily as daily          # 延迟导入：老环境没有这个模块时退回旧行为
        ledger = daily.load_ledger(ledger_path)
    except Exception:
        daily = None
    done: List[str] = []
    short: List[str] = []
    for path in dict.fromkeys(p for p in paths if p):
        if not is_plain_array_file(path):
            continue
        try:
            entries = read_entries(path)
        except Exception:
            continue
        for entry in entries:
            uid = str(entry.get("uid") or "")
            if uid not in wanted or not ran_today(entry, now):
                continue
            met = True
            if daily is not None:
                try:
                    met = daily.is_met(entry, ledger, now)
                except Exception:
                    met = False
            if met:
                if uid not in done:
                    done.append(uid)
            elif uid not in short:
                short.append(uid)
    return done, short


def filter_ran_today(paths: Sequence[str], uids: Sequence[str],
                     now: Optional[datetime] = None,
                     ledger_path: Optional[str] = None) -> List[str]:
    """返回今天已经跑过【且达到每日增量目标】的 uid（调用方把这些账号从本轮里摘掉）。

    今日已跑但没拿到对应增量的账号不在这里返回，调用方会重新执行它们。
    """
    done, _short = _scan_day(paths, uids, now, ledger_path)
    return done


def ran_today_unmet(paths: Sequence[str], uids: Sequence[str],
                    now: Optional[datetime] = None,
                    ledger_path: Optional[str] = None) -> List[str]:
    """今天已经跑过但今日增量没达标的 uid（会被重新放回本轮执行）。"""
    _done, short = _scan_day(paths, uids, now, ledger_path)
    return short


def mark_ran(paths: Sequence[str], uids: Sequence[str],
             now: Optional[datetime] = None) -> Dict[str, object]:
    """跑完一轮：把参与的账号 last_run 写成今天（一天一次靠这个字段）。

    只改 last_run，不动到期日、不动 token；没在文件里的 uid 直接忽略。
    返回 {"marked": [名字], "touched": [文件], "skipped": [文件或原因]}。
    """
    out: Dict[str, object] = {"marked": [], "touched": [], "skipped": []}
    wanted = {str(uid) for uid in uids if str(uid or "").strip()}
    if not wanted:
        return out
    today = (now or datetime.now()).strftime(DATE_ONLY)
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
        for entry in entries:
            if str(entry.get("uid") or "") not in wanted:
                continue
            if last_run_date(entry) == today:
                continue
            entry[LAST_RUN_FIELD] = today
            out["marked"].append(label_of(entry))
            changed = True
        if changed:
            save_entries(path, entries)
            out["touched"].append(path)
    return out
