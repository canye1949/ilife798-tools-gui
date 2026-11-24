#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ILife798 批量任务控制台 —— 交互式调参，不用记参数。

跑批逻辑全部复用 ilife798_batch.py（BatchRunner / BatchController），这里只做三件事：
账号选择、参数配置、结果汇总。纯标准库，Windows / macOS / Linux 都能跑。

用法：
    python ilife798_menu.py                                  # 进入菜单，记住上次的账号源与参数
    python ilife798_menu.py --import-backup backup.json      # 指定账号源直接进菜单
    python ilife798_menu.py --accounts accounts.json
    python ilife798_menu.py --config my.conf.json

菜单里 [9] 会打印等价的一行命令，可直接复制进 crontab / schtasks。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Set

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import ilife798_pc as pc  # noqa: E402
import ilife798_quota as quota  # noqa: E402
import ilife798_reports as reports  # noqa: E402
import ilife798_store as store  # noqa: E402
from ilife798_quota import (  # noqa: E402
    EXPIRY_FIELD,
    LAST_RUN_FIELD,
    days_left,
    expiry_text,
    is_dead,
    is_expired,
    parse_expiry,
    parse_quota,
    quota_text,
    ran_today,
)
from ilife798_quota import prune as purge_expired  # noqa: E402
from ilife798_batch import (  # noqa: E402
    DEFAULT_CONCURRENCY,
    MAX_CONCURRENCY,
    AccountResult,
    BatchController,
    BatchRunner,
    Stopped,
    StopToken,
    TaskProgress,
    label_of,
    start_stop_watch,
)

DEFAULT_CONFIG = os.path.join(os.path.expanduser("~"), ".ilife798_menu.json")

# ---------------------------------------------------------------- 终端

ANSI = True


def normalize_path(raw: str) -> str:
    """清洗用户输入的路径，并还原 git-bash / MSYS 把 POSIX 路径扭成 Windows 形式时的残留。

    MSYS 在把斜杠开头的 POSIX 路径传给 python.exe 时可能扭成反斜杠形态（逗号分隔的多路径更容易中招），
    Python 在这个形状下认不出盘符；这里统一还原成 "C:/Users/x"，两种写法都能用。
    """
    path = (raw or "").strip().strip('"').strip("'")
    if os.name == "nt":
        match = re.match(r"^[\\/]([A-Za-z])[\\/](.+)$", path)
        if match:
            path = "%s:/%s" % (match.group(1).upper(), match.group(2).replace("\\", "/"))
        else:
            path = path.replace("\\", "/")
    return path


def enable_ansi() -> bool:
    """Win10+ 打开 VT 处理，让 \033[...m 生效；失败就退化成纯文本。"""
    if os.name != "nt":
        return True
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))
    except Exception:
        return False


def c(text: str, code: str) -> str:
    return "\033[%sm%s\033[0m" % (code, text) if ANSI else text


def bold(text: str) -> str:
    return c(text, "1")


def clear() -> None:
    if ANSI:
        print("\033[2J\033[H", end="")
    else:
        print()


def rule(char: str = "-", width: int = 68) -> None:
    print(c(char * width, "90"))


# ---------------------------------------------------------------- 配置


class Ctx:
    def __init__(self) -> None:
        self.config_path = DEFAULT_CONFIG
        self.source_path = ""
        self.source_kind = ""
        self.backup_files: List[str] = []
        self.account_files: List[str] = []
        self.accounts: List[Dict[str, object]] = []
        self.selected: Set[int] = set()
        self.mode = "parallel"
        self.workers = DEFAULT_CONCURRENCY
        self.max_rounds = 0
        self.dry_run = False
        self.report_enabled = True
        self.report_dir = reports.REPORTS_DIR
        self.reports_keep = reports.DEFAULT_KEEP
        self.stop_enabled = False
        self.stop_path = ""

    # ---- 持久化

    def to_dict(self) -> Dict[str, object]:
        return {
            "source_path": self.source_path,
            "mode": self.mode,
            "workers": self.workers,
            "max_rounds": self.max_rounds,
            "dry_run": self.dry_run,
            "report_enabled": self.report_enabled,
            "report_dir": self.report_dir,
            "reports_keep": self.reports_keep,
            "stop_enabled": self.stop_enabled,
            "stop_path": self.stop_path,
        }

    def load_config(self) -> None:
        if not os.path.exists(self.config_path):
            return
        try:
            with open(self.config_path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except Exception:
            return
        for key in ("source_path", "mode", "workers", "max_rounds", "dry_run",
                    "report_enabled", "report_dir", "reports_keep", "stop_enabled", "stop_path"):
            if key in data:
                setattr(self, key, data[key])
        self.workers = max(1, min(int(self.workers or DEFAULT_CONCURRENCY), MAX_CONCURRENCY))
        self.reports_keep = int(self.reports_keep or reports.DEFAULT_KEEP)
        if not self.report_dir:
            self.report_dir = reports.REPORTS_DIR
        if self.mode not in ("parallel", "sequential"):
            self.mode = "parallel"

    def save_config(self) -> None:
        try:
            with open(self.config_path, "w", encoding="utf-8") as handle:
                json.dump(self.to_dict(), handle, ensure_ascii=False, indent=2, sort_keys=True)
        except Exception as exc:
            print(c("配置保存失败：%s" % exc, "33"))

    # ---- 账号源

    def load_source(self, raw: str) -> bool:
        """可以一次给多个文件（逗号或分号分隔），按 uid 合并成一份账号表。

        典型用法：App 导出的备份 + 手工补 token 的 accounts.json 一起喂进来。
        同一 uid 的多条记录会互补（一边有 App token、一边有小程序 token 就都留下），
        新 uid 直接追加；两边都有的 uid 只补齐空字段，不覆盖已有值。
        """
        cleaned = (raw or "").replace(";", ",").replace("，", ",")
        paths = [normalize_path(p) for p in cleaned.split(",")]
        paths = [p for p in paths if p]
        if not paths:
            return False
        missing = [p for p in paths if not os.path.exists(p)]
        if missing:
            print(c("找不到文件：%s" % "、".join(missing), "31"))
            return False

        backups: List[str] = []
        files: List[str] = []
        for path in paths:
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    probe = json.load(handle)
            except Exception as exc:
                print(c("不是有效 JSON：%s（%s）" % (path, exc), "31"))
                return False
            if isinstance(probe, dict) and isinstance(probe.get("accounts"), list):
                backups.append(path)
            elif isinstance(probe, list):
                files.append(path)
            else:
                print(c("认不出这个文件的格式（要备份 JSON 或 accounts.json 数组）：%s" % path, "31"))
                return False

        try:
            accounts = pc.load_accounts(files, backups, None)
        except SystemExit as exc:  # load_accounts 用 SystemExit 报没有可用账号
            print(c("解析失败：%s" % exc, "31"))
            return False
        except Exception as exc:
            print(c("解析失败：%s" % exc, "31"))
            return False

        # ilife798_pc 的账号标准化只保留已知字段，会把 expires_at 丢掉；
        # 这里按 uid 从原始文件把到期日补回来，再做过期过滤。
        quota_by_uid: Dict[str, Dict[str, object]] = {}
        for path in files:
            try:
                with open(path, "r", encoding="utf-8") as handle:
                    for item in json.load(handle):
                        if not isinstance(item, dict) or not item.get("uid"):
                            continue
                        extra = {}
                        if item.get(EXPIRY_FIELD):
                            extra[EXPIRY_FIELD] = item[EXPIRY_FIELD]
                        if item.get(LAST_RUN_FIELD):
                            extra[LAST_RUN_FIELD] = item[LAST_RUN_FIELD]
                        if extra:
                            quota_by_uid[str(item["uid"])] = extra
            except Exception:
                continue
        for account in accounts:
            extra = quota_by_uid.get(str(account.get("uid") or ""))
            if extra:
                account.update(extra)

        dead = [item for item in accounts if is_dead(item)]
        if dead:
            print(c("跳过 %d 个已到期账号：%s" % (
                len(dead), "、".join(label_of(item) for item in dead)), "33"))
            accounts = [item for item in accounts if not is_dead(item)]
            if not accounts:
                print(c("全部账号都已到期：在启动器 [3] 账号管理里清理，或重新登录续期", "31"))
                return False

        kinds = []
        if backups:
            kinds.append("备份×%d" % len(backups))
        if files:
            kinds.append("accounts×%d" % len(files))
        self.backup_files = backups
        self.account_files = files
        self.source_path = ",".join(paths)
        self.source_kind = " + ".join(kinds)
        self.accounts = accounts
        self.selected = set(range(len(accounts)))
        base = os.path.dirname(os.path.abspath(paths[0])) or "."
        self.stop_path = os.path.join(base, "STOP")
        return True

    # ---- 派生

    @property
    def chosen(self) -> List[Dict[str, object]]:
        return [self.accounts[i] for i in sorted(self.selected)]

    def channels(self, account: Dict[str, object]) -> str:
        parts = []
        if account.get("app_token"):
            parts.append("App")
        if account.get("mini_token"):
            parts.append("小程序")
        return "+".join(parts) or "无"


# ---------------------------------------------------------------- 渲染


def render(ctx: Ctx) -> None:
    clear()
    print(bold("=== ILife798 批量任务控制台 ==="))
    rule("=")
    if ctx.accounts:
        paths = [p for p in (ctx.source_path or "").split(",") if p]
        shown = paths[0] if len(paths) == 1 else " + ".join(os.path.basename(p) for p in paths)
        print("账号源 : %s  %s" % (c(shown or "未载入", "36"), c("（%s）" % (ctx.source_kind or "-"), "90")))
        print("账号数 : %s / %s 已选" % (c(str(len(ctx.selected)), "32" if ctx.selected else "33"), len(ctx.accounts)))
    else:
        print(c("账号源 : 未载入（先按 [8] 选文件）", "33"))
    print("模式   : %s   %s" % (
        c("并行" if ctx.mode == "parallel" else "串行", "36"),
        "并发度 %d" % ctx.workers if ctx.mode == "parallel" else "按 uid 逐个执行",
    ))
    print("轮次   : %s" % ("不限" if ctx.max_rounds == 0 else "每个任务最多 %d 轮" % ctx.max_rounds))
    print("dry-run: %s" % (c("开（只读，不发 score-send）", "33") if ctx.dry_run else c("关（真跑）", "32")))
    if ctx.report_enabled:
        print("报告   : %s  保留 %s 份" % (
            c(ctx.report_dir, "36"),
            "全部" if ctx.reports_keep <= 0 else "%d" % ctx.reports_keep))
    else:
        print("报告   : %s" % c("不写", "90"))
    print("停止   : %s" % (ctx.stop_path if ctx.stop_enabled else c("不可外部中止（Ctrl+C 仍可用）", "90")))
    rule("=")
    print(" [1] 选择账号 (%d/%d)" % (len(ctx.selected), len(ctx.accounts)))
    print(" [2] 切换模式  并行 / 串行")
    print(" [3] 并发度    (%d)" % ctx.workers)
    print(" [4] 单任务最大轮次 (%s)" % ("不限" if ctx.max_rounds == 0 else ctx.max_rounds))
    print(" [5] dry-run   (%s)" % ("开" if ctx.dry_run else "关"))
    print(" [6] 报告目录 / 保留份数")
    print(" [7] 停止文件")
    print(" [8] 切换账号源 (可逗号分隔多个文件)")
    print(" [9] 预览等价命令")
    print(" %s  运行" % c("[r]", "32"))
    print(" %s  退出" % c("[q]", "90"))
    rule("-")


# ---------------------------------------------------------------- 各菜单项


def ask(prompt: str, default: str = "") -> str:
    hint = " [回车=%s]" % default if default else ""
    try:
        raw = input("%s%s> " % (prompt, hint))
    except EOFError:
        raise KeyboardInterrupt
    raw = raw.strip()
    return raw if raw else default


def parse_selection(text: str, total: int) -> Set[int]:
    picked: Set[int] = set()
    for part in text.replace(" ", "").split(","):
        if not part:
            continue
        if "-" in part:
            left, _, right = part.partition("-")
            try:
                a, b = int(left), int(right)
            except ValueError:
                continue
            if a > b:
                a, b = b, a
            picked.update(x for x in range(a, b + 1) if 1 <= x <= total)
        else:
            try:
                value = int(part)
            except ValueError:
                continue
            if 1 <= value <= total:
                picked.add(value)
    return picked


def choose_accounts(ctx: Ctx) -> None:
    if not ctx.accounts:
        print(c("先按 [8] 载入账号源", "33"))
        time.sleep(1.2)
        return
    while True:
        clear()
        print(bold("选择账号") + c("  （a 全选 · n 全不选 · i 反选 · 1,3-5 切换 · 回车返回）", "90"))
        rule("=")
        for index, account in enumerate(ctx.accounts, start=1):
            mark = c("[x]", "32") if (index - 1) in ctx.selected else "[ ]"
            uid = str(account.get("uid") or "")
            short = (uid[:10] + "…") if len(uid) > 10 else (uid or "-")
            print(" %2d %s %-14s %-14s %-10s %s" % (
                index, mark, label_of(account), short, ctx.channels(account),
                c(str(account.get("phone") or ""), "90"),
            ))
        rule("=")
        print("已选 %d / %d" % (len(ctx.selected), len(ctx.accounts)))
        try:
            raw = input("操作> ").strip().lower()
        except EOFError:
            return
        if not raw:
            return
        if raw == "a":
            ctx.selected = set(range(len(ctx.accounts)))
        elif raw == "n":
            ctx.selected = set()
        elif raw == "i":
            ctx.selected = set(range(len(ctx.accounts))) - ctx.selected
        else:
            picked = parse_selection(raw, len(ctx.accounts))
            if not picked:
                print(c("没看懂这个输入：%s" % raw, "33"))
                time.sleep(1)
                continue
            for one_based in picked:
                index = one_based - 1
                if index in ctx.selected:
                    ctx.selected.discard(index)
                else:
                    ctx.selected.add(index)


def set_workers(ctx: Ctx) -> None:
    raw = ask("并发度 1-%d" % MAX_CONCURRENCY, str(ctx.workers))
    try:
        value = int(raw)
    except ValueError:
        return
    ctx.workers = max(1, min(value, MAX_CONCURRENCY))


def set_max_rounds(ctx: Ctx) -> None:
    raw = ask("每个任务最多执行轮次（0=不限）", str(ctx.max_rounds))
    try:
        ctx.max_rounds = max(0, int(raw))
    except ValueError:
        return


def edit_text(ctx: Ctx, attr: str, title: str) -> None:
    current = getattr(ctx, attr) or ""
    raw = ask(title, current)
    setattr(ctx, attr, raw)


def change_source(ctx: Ctx) -> None:
    default = ctx.source_path or "/c/ilife798/backup.json"
    raw = ask("账号源路径（多个用逗号分隔）", default)
    if not raw:
        return
    if ctx.load_source(raw):
        print(c("载入 %d 个账号，全部已选" % len(ctx.accounts), "32"))
        time.sleep(0.8)


def preview_command(ctx: Ctx) -> None:
    parts = ["python", "ilife798_batch.py", "run"]
    if not ctx.source_path:
        print(c("先载入账号源", "33"))
        time.sleep(1)
        return
    # 统一用 --source：batch 自己按文件内容判断是备份还是账号数组，沾到路径写法也不会猜错
    if ctx.source_path:
        parts += ["--source", ctx.source_path]
    parts += ["--mode", ctx.mode]
    if ctx.mode == "parallel":
        parts += ["--workers", str(ctx.workers)]
    if ctx.max_rounds:
        parts += ["--max-rounds", str(ctx.max_rounds)]
    if ctx.dry_run:
        parts += ["--dry-run"]
    if ctx.report_enabled:
        parts += ["--reports-dir", ctx.report_dir, "--reports-keep", str(ctx.reports_keep)]
    else:
        parts += ["--no-report"]
    if ctx.stop_enabled and ctx.stop_path:
        parts += ["--stop-file", ctx.stop_path]
    uids = [str(a.get("uid") or "") for a in ctx.chosen if a.get("uid")]
    if len(uids) < len(ctx.accounts):
        parts += ["--names", ",".join(uids)]

    clear()
    print(bold("等价命令") + c("  （复制即可，含当前所有参数）", "90"))
    rule("=")
    print(" ".join(parts))
    rule("=")
    print(c("注意：--names 用 uid，因为备份里可能有同名账号。", "90"))
    try:
        input("回车返回> ")
    except EOFError:
        pass


def plan_lines(ctx: Ctx) -> List[str]:
    lines = [
        "账号 %d 个（共 %d）" % (len(ctx.chosen), len(ctx.accounts)),
        "模式 %s%s" % ("并行 · 并发度 %d" % ctx.workers if ctx.mode == "parallel" else "串行 · 按 uid 逐个",
                      ""),
        "轮次 %s" % ("不限" if ctx.max_rounds == 0 else "每个任务最多 %d 轮" % ctx.max_rounds),
        "dry-run %s" % ("开" if ctx.dry_run else "关"),
    ]
    if ctx.report_enabled:
        lines.append("报告 %s（保留 %s 份）" % (
            ctx.report_dir, "全部" if ctx.reports_keep <= 0 else ctx.reports_keep))
    if ctx.stop_enabled and ctx.stop_path:
        lines.append("停止文件 %s" % ctx.stop_path)
    return lines


def write_report(ctx: Ctx, results: List[AccountResult], elapsed_ms: int, stopped: bool) -> None:
    if not ctx.report_enabled:
        return
    payload = {
        "mode": ctx.mode,
        "workers": ctx.workers,
        "dry_run": ctx.dry_run,
        "stopped": stopped,
        "elapsed_ms": elapsed_ms,
        "total_gained": sum(int(r.gained or 0) for r in results),
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "accounts": [r.as_dict() for r in results],
    }
    try:
        path, removed = reports.write_report(payload, ctx.report_dir, ctx.reports_keep)
        print(c("报告已写入 %s" % path, "90"))
        if removed:
            print(c("按上限清理旧报告 %d 份" % len(removed), "90"))
    except Exception as exc:
        print(c("报告写入失败：%s" % exc, "33"))


def uniquify(targets: List[Dict[str, object]]) -> List[Dict[str, object]]:
    """备份里常有同名账号（例如 4 个「26.12.12」），日志和汇总会分不清是哪一个。

    只在出现重名时给显示名追加 uid 前 6 位，唯一名字保持原样，报告里也能一眼对上。
    """
    counts: Dict[str, int] = {}
    for account in targets:
        name = label_of(account)
        counts[name] = counts.get(name, 0) + 1
    out: List[Dict[str, object]] = []
    for account in targets:
        name = label_of(account)
        if counts[name] > 1:
            clone = dict(account)
            clone["name"] = "%s·%s" % (name, str(account.get("uid") or "")[:6])
            out.append(clone)
        else:
            out.append(account)
    return out


def do_run(ctx: Ctx) -> None:
    if not ctx.accounts:
        print(c("先按 [8] 载入账号源", "33"))
        time.sleep(1.2)
        return
    targets = uniquify(ctx.chosen)
    if not targets:
        print(c("一个账号都没选", "33"))
        time.sleep(1.2)
        return

    # 一天一次：今天跑过的号本轮直接摘掉（配额 = 到期日 + 每天一次）
    blocked = [item for item in targets if ran_today(item)]
    if blocked:
        print(c("今天已经跑过（一天一次），本轮跳过 %d 个：%s" % (
            len(blocked), "、".join(label_of(item) for item in blocked)), "33"))
        blocked_uids = {str(item.get("uid") or "") for item in blocked}
        targets = [item for item in targets if str(item.get("uid") or "") not in blocked_uids]
        if not targets:
            print(c("没有可跑的账号：全部都在今天跑过了，明天再来", "33"))
            time.sleep(1.6)
            return

    clear()
    print(bold("即将执行"))
    rule("=")
    for line in plan_lines(ctx):
        print("  " + line)
    rule("=")
    answer = ask("确认开始？(y=开始，其他=返回)", "y")
    if answer.lower() not in ("y", "yes", "是"):
        return

    gateway = os.environ.get("ILIFE798_API_GATEWAY") or os.environ.get("API_GATEWAY") or pc.DEFAULT_GATEWAY
    app_salt = os.environ.get("ILIFE798_SIGN_SALT") or os.environ.get("SIGN_SALT") or pc.DEFAULT_APP_SALT
    mini_salt = os.environ.get("ILIFE798_MINI_SIGN_SALT") or os.environ.get("MINI_SIGN_SALT") or pc.DEFAULT_MINI_SALT

    def factory(_account: Dict[str, object]):
        return pc.Client(gateway, app_salt, mini_salt)

    stop = StopToken()
    if ctx.stop_enabled and ctx.stop_path:
        start_stop_watch(ctx.stop_path, stop)

    last: Dict[str, tuple] = {}

    def on_progress(progress: TaskProgress, label: Optional[str]) -> None:
        key = label or "-"
        signature = (progress.mission_name, progress.round, progress.total, progress.gained)
        if last.get(key) == signature:
            return
        last[key] = signature
        print("    " + progress.text(label))

    def on_account_start(index: int, total: int, label: str) -> None:
        print(c("[%d/%d] %s" % (index, total, label), "36"))

    def on_account_done(result: AccountResult, index: int, total: int) -> None:
        print("  [%d/%d] %s -> %s" % (index, total, result.label, result.message))

    runner = BatchRunner(
        factory,
        concurrency=ctx.workers,
        stop=stop,
        on_progress=on_progress,
        on_account_start=on_account_start,
        on_account_done=on_account_done,
        max_rounds=ctx.max_rounds,
        dry_run=ctx.dry_run,
    )
    controller = BatchController(runner)

    print()
    rule("=")
    started = int(time.time() * 1000)
    results: List[AccountResult] = []
    stopped = False
    try:
        results = controller.start(targets, mode=ctx.mode)
    except Stopped as exc:
        stopped = True
        print(c("已停止：%s" % exc, "33"))
    except KeyboardInterrupt:
        controller.stop()
        stopped = True
        print(c("\n已停止（收到中断；其它账号正在收尾）", "33"))
    except pc.SessionExpired as exc:
        stopped = True
        print(c("会话过期：%s" % exc, "31"))
    elapsed_ms = int(time.time() * 1000) - started

    print()
    rule("=")
    print(bold("汇总"))
    if not ctx.dry_run and results:
        # 一天一次：真实跑完才把 last_run 写成今天（dry-run 不算，明天还能照常跑）
        paths = [part.strip() for part in (ctx.source_path or "").split(",") if part.strip()]
        marked = quota.mark_ran(paths, [str(getattr(r, "uid", "") or "") for r in results])
        if marked["marked"]:
            print(c("记下今天已跑 %d 个（明天自动恢复）" % len(marked["marked"]), "90"))
    total = 0
    for result in results:
        total += int(result.gained or 0)
        flag = "" if result.verified else c("（未核验）", "90")
        print("  %-14s %s%s" % (result.label, result.message, flag))
    print("  合计 %s 分，耗时 %.1f 秒%s" % (
        c(str(total), "32"), elapsed_ms / 1000.0, c("，已停止", "33") if stopped else "",
    ))
    write_report(ctx, results, elapsed_ms, stopped)
    rule("=")
    try:
        input("回车返回菜单> ")
    except EOFError:
        pass


# 到期日 / 每天一次的实现统一放在 ilife798_quota.py（batch 与启动器都要用）


# ---------------------------------------------------------------- add 子命令（录入账号）


def read_entries(path: str) -> List[Dict[str, object]]:
    """读账号数组；规则在 ilife798_store，这里只负责把错误翻成中文提示。"""
    try:
        return store.read_entries(path)
    except ValueError as exc:
        print(c("现有文件不是有效账号数组，先修好再录：%s（%s）" % (path, exc), "31"))
        raise SystemExit(1)
    except Exception as exc:
        print(c("现有文件不是有效 JSON，先修好再录：%s（%s）" % (path, exc), "31"))
        raise SystemExit(1)


def upsert_entry(entries: List[Dict[str, object]], name: str, uid: str, app_token: str,
                 mini_token: str, expires: str = "",
                 overwrite: bool = False, require_expiry: bool = True) -> str:
    """同 uid 合并、新 uid 追加。规则详见 ilife798_store.upsert_entry。

    overwrite=False（录入路径）：只补空字段，不覆盖已有 token。
    overwrite=True（登录路径）：新 token 直接覆盖，重新登录就是为了换掉过期的那个。
    """
    return store.upsert_entry(entries, name, uid, app_token, mini_token,
                              expires=expires, overwrite=overwrite,
                              require_expiry=require_expiry)


def warn_shape(uid: str, app_token: str, mini_token: str) -> None:
    """形状软校验：只提醒不拦截（服务端格式变了也不该把用户卡死）。"""
    for label, value, width in (
        ("uid", uid or "", 16),
        ("app_token", app_token or "", 32),
        ("mini_token", mini_token or "", 32),
    ):
        if value and len(value) != width:
            print(c("  ! %s 长度 %d，常见是 %d 位，确认没复制漏" % (label, len(value), width), "33"))


def save_entries(path: str, entries: List[Dict[str, object]]) -> None:
    """原子写数组（写前留 .bak）。规则在 ilife798_store。"""
    store.save_entries(path, entries)


def cmd_add(argv: List[str]) -> int:
    global ANSI

    parser = argparse.ArgumentParser(
        prog="ilife798_menu.py add",
        description="把账号录进账号库（同 uid 自动合并补 token，不覆盖已有值）",
    )
    parser.add_argument("--file", default=None,
                        help="目标文件，默认 %s（账号库本身）" % store.DEFAULT_ACCOUNT_FILE)
    parser.add_argument("--name", default="")
    parser.add_argument("--uid", default="")
    parser.add_argument("--app-token", dest="app_token", default="", help="App 通道 token（1,1）")
    parser.add_argument("--mini-token", dest="mini_token", default="", help="小程序积分通道 token（1,5）")
    parser.add_argument("--expires", default="",
                        help="到期日（必填：2026-12-31 / 30 = 30 天 / +30d），到期后连凭证一起删")
    parser.add_argument("--allow-unlimited", dest="allow_unlimited", action="store_true",
                        help="显式建一条「不过期」的号（默认必须给 --expires）")
    parser.add_argument("--no-color", action="store_true")
    args = parser.parse_args(argv)

    ANSI = (not args.no_color) and enable_ansi()
    path = normalize_path(args.file or store.DEFAULT_ACCOUNT_FILE)
    entries = read_entries(path)

    print(bold("=== 录入账号 → %s ===" % path))
    print(c("现有 %d 条；同 uid 只补空 token，不覆盖已有值。" % len(entries), "90"))
    rule("=")

    wrote = 0
    if args.uid or args.app_token or args.mini_token:
        ok_exp, expires, expires_note = quota.resolve_expiry(args.expires, args.allow_unlimited)
        if not ok_exp:
            print(c(expires_note, "31"))
            return 1
        print(c("配额：%s" % expires_note, "33"))
        action = upsert_entry(entries, args.name, args.uid, args.app_token, args.mini_token,
                              expires=expires,
                              require_expiry=not args.allow_unlimited)
        warn_shape(args.uid, args.app_token, args.mini_token)
        save_entries(path, entries)
        wrote += 1
        print("  %s %s（现 %d 条）" % (
            c("+ 新增" if action == "added" else "~ 合并", "32"), args.name or args.uid, len(entries),
        ))
    else:
        while True:
            print()
            name = ask("账号名（空 = 结束录入）", "")
            if not name:
                break
            uid = ask("uid（签名要后 8 位，必填）", "")
            if not uid:
                print(c("  uid 为空会被整条过滤，这条先跳过", "33"))
                continue
            app_token = ask("app_token（App 通道 1,1，可空）", "")
            mini_token = ask("mini_token（小程序通道 1,5，可空）", "")
            if not app_token and not mini_token:
                print(c("  两个 token 都空，任何通道都跑不了，这条先跳过", "33"))
                continue
            warn_shape(uid, app_token, mini_token)
            ok_exp, expires, expires_note = quota.ask_required_expiry(
                ask, "到期日（必填：2026-12-31 / 30 = 30 天 / +30d）")
            if not ok_exp:
                print(c("  %s，这条先跳过（新账号必须有到期日）" % expires_note, "33"))
                continue
            print(c("  %s" % expires_note, "90"))
            action = upsert_entry(entries, name, uid, app_token, mini_token,
                                  expires=expires)
            save_entries(path, entries)
            wrote += 1
            print("  %s %s（现 %d 条）" % (
                c("+ 新增" if action == "added" else "~ 合并", "32"), name, len(entries),
            ))

    if not wrote:
        print(c("没有录入任何账号，文件未改动。", "90"))
        return 0

    rule("=")
    print("已写入 %s（共 %d 条）" % (c(path, "36"), len(entries)))
    print("菜单里按 [8] 填这个组合（用逗号分隔）：")
    print(bold("  C:\\ilife798\\backup.json,%s" % path.replace("/", "\\")))
    print(c("或直接启动：python ilife798_menu.py --accounts \"%s\"" % path, "90"))
    return 0


# ---------------------------------------------------------------- map-expiry 子命令（备注日期 → 到期日）


def read_entries_any(path: str) -> List[Dict[str, object]]:
    """备份（对象带 accounts）和账号数组都能读。"""
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if isinstance(data, dict):
        data = data.get("accounts") or []
    if not isinstance(data, list):
        raise ValueError("不是账号数据：%s" % path)
    return [dict(item) for item in data if isinstance(item, dict)]


def parse_remark_date(text: str) -> tuple:
    """把备注里的日期解析成 "YYYY-MM-DD"（返回 (ok, 日期, 说明)）。

    支持 26.12.9 / 2026.12.9 / 2026-12-09 / 26/12/09 / 261209 / 20261209；
    两位年按 20xx 处理。允许已过去的日期（只提示，不拦）。
    """
    raw = (text or "").strip()
    if not raw:
        return False, "", "备注为空"
    for pattern, two_digit in (
        (r"^(\d{4})[.\-/](\d{1,2})[.\-/](\d{1,2})$", False),
        (r"^(\d{2})[.\-/](\d{1,2})[.\-/](\d{1,2})$", True),
        (r"^(\d{4})(\d{2})(\d{2})$", False),
        (r"^(\d{2})(\d{2})(\d{2})$", True),
    ):
        match = re.match(pattern, raw)
        if not match:
            continue
        year = int(match.group(1)) + (2000 if two_digit else 0)
        try:
            parsed = datetime(year, int(match.group(2)), int(match.group(3)))
        except ValueError:
            return False, "", "日期不合法：%s" % raw
        return True, parsed.strftime("%Y-%m-%d"), ""
    return False, "", "备注里没有日期：%s" % raw


def cmd_map_expiry(argv: List[str]) -> int:
    """把账号备注（name）里的日期写成 expires_at。

    读 --from（App 备份或账号数组），写 --to（默认 C:/ilife798/accounts.json）。
    目标文件不存在就按 --from 的账号新建；已存在则按 uid 更新到期日、只补空的 token。
    """
    global ANSI

    parser = argparse.ArgumentParser(
        prog="ilife798_menu.py map-expiry",
        description="把备注里的日期写成账号的到期日（expires_at）",
    )
    parser.add_argument("--from", dest="src", required=True, help="来源：备份 JSON 或账号数组")
    parser.add_argument("--to", dest="dst", default="C:/ilife798/accounts.json", help="目标账号数组文件")
    parser.add_argument("--dry-run", action="store_true", help="只预览，不写文件")
    parser.add_argument("--no-color", action="store_true")
    args = parser.parse_args(argv)

    ANSI = (not args.no_color) and enable_ansi()
    src = normalize_path(args.src)
    dst = normalize_path(args.dst)
    if not os.path.exists(src):
        print(c("找不到来源文件：%s" % src, "31"))
        return 1

    try:
        source = read_entries_any(src)
    except Exception as exc:
        print(c("读取来源失败：%s" % exc, "31"))
        return 1

    target = read_entries(dst) if os.path.exists(dst) else []
    by_uid = {str(item.get("uid") or ""): item for item in target if item.get("uid")}

    rows = []
    added = reused = parsed_ok = 0
    for item in source:
        uid = str(item.get("uid") or "").strip()
        if not uid:
            continue
        name = str(item.get("name") or item.get("phone") or uid)
        ok_date, date_value, note = parse_remark_date(name)
        app_token = item.get("app_token") or item.get("appToken") or ""
        mini_token = item.get("mini_token") or item.get("token") or ""
        entry = by_uid.get(uid)
        if entry is None:
            entry = {"name": name, "uid": uid, "app_token": app_token, "mini_token": mini_token}
            if item.get("phone"):
                entry["phone"] = item["phone"]
            target.append(entry)
            by_uid[uid] = entry
            added += 1
        else:
            if not entry.get("app_token"):
                entry["app_token"] = app_token
            if not entry.get("mini_token"):
                entry["mini_token"] = mini_token
            reused += 1
        if ok_date:
            entry[EXPIRY_FIELD] = date_value
            parsed_ok += 1
        rows.append((name, uid, date_value if ok_date else "—", note))

    print(bold("备注日期 → 到期日") + c("  来源 %s" % os.path.basename(src), "90"))
    rule("=")
    for index, (name, uid, date_value, note) in enumerate(rows, start=1):
        flag = c(date_value, "32") if date_value != "—" else c("跳过", "33")
        print(" %2d %-14s %-12s %s %s" % (
            index, name, (uid[:10] + "…") if len(uid) > 10 else uid, flag,
            c(note, "90") if note else ""))
    rule("=")
    print("可写 %d 条（新增 %d / 已有 %d），解析出日期 %d 条" % (len(rows), added, reused, parsed_ok))

    today = datetime.now().date()
    past = [r[0] for r in rows if r[2] != "—" and datetime.strptime(r[2], "%Y-%m-%d").date() < today]
    if past:
        print(c("注意：%d 条日期已过去，写入后会被当作已到期清理：%s" % (len(past), "、".join(past)), "33"))

    if args.dry_run:
        print(c("[dry-run] 未写入 %s" % dst, "33"))
        return 0
    if not rows:
        print(c("来源里没有带 uid 的账号", "31"))
        return 1

    save_entries(dst, target)
    print("已写入 %s（%d 条）" % (c(dst, "36"), len(target)))
    print(c("启动器/控制台把账号源指向这个文件即可；backup.json 保持原样不动。", "90"))
    return 0


# ---------------------------------------------------------------- delete 子命令（按 uid/名字/手机号删账号）


def cmd_delete(argv: List[str]) -> int:
    """删账号：--uid / --name / --phone 任给一个，删掉的条目连同 token 一起消失。

    默认先预览再问一次；--yes 用于脚本/非交互，不确认直接删；--dry-run 只预览。
    写之前 ilife798_store 会自动留 .bak，删错了可以从 .bak 恢复。
    """
    global ANSI

    parser = argparse.ArgumentParser(
        prog="ilife798_menu.py delete",
        description="从账号库删除账号（凭证一起删，写前自动留 .bak）",
    )
    parser.add_argument("--file", default=None,
                        help="账号文件，默认 %s（账号库本身）" % store.DEFAULT_ACCOUNT_FILE)
    parser.add_argument("--uid", default="", help="按 uid 删")
    parser.add_argument("--name", default="", help="按显示名删（支持包含匹配）")
    parser.add_argument("--phone", default="", help="按手机号删（支持包含匹配）")
    parser.add_argument("--yes", action="store_true", help="不确认直接删（脚本用）")
    parser.add_argument("--dry-run", action="store_true", help="只预览，不写文件")
    parser.add_argument("--no-color", action="store_true")
    args = parser.parse_args(argv)

    ANSI = (not args.no_color) and enable_ansi()
    path = normalize_path(args.file or store.DEFAULT_ACCOUNT_FILE)
    key = (args.uid or args.name or args.phone or "").strip()
    if not key:
        print(c("要给 --uid / --name / --phone 里的一个", "31"))
        return 1
    if not os.path.exists(path):
        print(c("账号文件不存在：%s" % path, "31"))
        return 1

    preview = store.delete_entries(path, key, dry_run=True)
    if not preview["removed"]:
        print(c("没有匹配到账号：%s（文件 %s 未改动）" % (key, path), "33"))
        return 1

    print(bold("=== 删除账号 ===") + c("  文件 %s" % path, "90"))
    rule("=")
    for name, uid in zip(preview["matched"], preview["uids"]):
        print("  %-16s %s" % (name, (uid[:10] + "…") if len(uid) > 10 else (uid or "-")))
    rule("=")
    print("将删除 %d 条，剩 %d 条；token 一起消失。" % (preview["removed"], preview["kept"]))
    if args.dry_run:
        print(c("[dry-run] 未写入 %s" % path, "33"))
        return 0
    if not args.yes:
        if not sys.stdin.isatty():
            print(c("非交互环境请加 --yes 确认删除", "31"))
            return 1
        if input("确认删除？y/n [n]> ").strip().lower() not in ("y", "yes", "是"):
            print(c("已取消，文件未改动。", "90"))
            return 0

    result = store.delete_entries(path, key, dry_run=False)
    print(c("已删除 %d 条：%s" % (result["removed"], "、".join(result["matched"])), "31"))
    print("文件 %s 现有 %d 条（旧文件留了 .bak）" % (c(path, "36"), result["kept"]))
    return 0


# ---------------------------------------------------------------- channel 子命令（补充 / 删除通道）


def cmd_channel(argv: List[str]) -> int:
    """按通道补 token / 删通道：只动指定的那一条，另一条通道保持原样。

    用法：
        channel --uid X --set app=TOKEN          只补 App 通道（手工粘 token）
        channel --uid X --set mini=TOKEN --set app=TOKEN
        channel --uid X --login mini             手机号登录小程序通道，token 自动写进这条
        channel --uid X --login both             两条通道各登一次（各一条短信）
        channel --uid X --clear mini             只删小程序通道（App 通道留着）
        channel --uid X --clear both             两条都清（跑批会跳过这个号）
        channel --list                           看每个号现在有哪几条通道
    """
    global ANSI

    parser = argparse.ArgumentParser(
        prog="ilife798_menu.py channel",
        description="补充或删除账号的通道（app / mini），其余字段不动",
    )
    parser.add_argument("--file", default=None,
                        help="账号文件，默认 %s（账号库本身）" % store.DEFAULT_ACCOUNT_FILE)
    parser.add_argument("--uid", default="", help="按 uid 改")
    parser.add_argument("--name", default="", help="按显示名改（支持包含匹配）")
    parser.add_argument("--phone", default="", help="按手机号改（支持包含匹配）")
    parser.add_argument("--set", dest="sets", action="append", default=[], metavar="通道=TOKEN",
                        help="补通道：app=TOKEN / mini=TOKEN，可重复给多次")
    parser.add_argument("--clear", action="append", default=[], metavar="通道",
                        help="删通道：app / mini / both，可重复")
    parser.add_argument("--login", action="append", default=[], metavar="通道",
                        help="手机号登录补通道：app / mini / both，可重复；token 自动写进这条通道")
    parser.add_argument("--login-phone", dest="login_phone", default="",
                        help="登录用手机号，默认取账号里存的那个（没有就必须给）")
    parser.add_argument("--login-name", dest="login_name", default="",
                        help="登录后写入的备注名，默认沿用原条目")
    parser.add_argument("--captcha-key", default="", help="图形码 key（不给则自动拉图）")
    parser.add_argument("--graph-code", default="", help="图形验证码字符")
    parser.add_argument("--sms-code", default="", help="短信验证码（交互终端可现场输）")
    parser.add_argument("--list", action="store_true", help="只列每个号的通道，不改文件")
    parser.add_argument("--yes", action="store_true", help="删除通道时不确认（脚本用）")
    parser.add_argument("--dry-run", action="store_true", help="只预览，不写文件")
    parser.add_argument("--no-color", action="store_true")
    args = parser.parse_args(argv)

    ANSI = (not args.no_color) and enable_ansi()
    path = normalize_path(args.file or store.DEFAULT_ACCOUNT_FILE)
    if not os.path.exists(path):
        print(c("账号文件不存在：%s" % path, "31"))
        return 1

    if args.list:
        try:
            entries = store.read_entries(path)
        except Exception as exc:
            print(c("读不了 %s：%s" % (path, exc), "31"))
            return 1
        print(bold("=== 通道清单 ===") + c("  %s" % path, "90"))
        rule("=")
        print(" %2s %-16s %-12s %-10s %-12s %s" % ("#", "账号", "uid", "通道", "App", "小程序"))
        for index, entry in enumerate(entries, start=1):
            uid = str(entry.get("uid") or "")
            print(" %2d %-16s %-12s %-10s %-12s %s" % (
                index, store.label_of(entry)[:16],
                (uid[:10] + "…") if len(uid) > 10 else (uid or "-"),
                store.channel_summary(entry),
                store.mask_token(str(entry.get("app_token") or "")) or "-",
                store.mask_token(str(entry.get("mini_token") or "")) or "-",
            ))
        rule("=")
        dual = sum(1 for e in entries if store.channel_token(e, "app") and store.channel_token(e, "mini"))
        only_app = sum(1 for e in entries if store.channel_token(e, "app") and not store.channel_token(e, "mini"))
        only_mini = sum(1 for e in entries if store.channel_token(e, "mini") and not store.channel_token(e, "app"))
        none = sum(1 for e in entries if not store.channel_token(e, "app") and not store.channel_token(e, "mini"))
        print("共 %d 条：双通道 %d · 仅 App %d · 仅小程序 %d · 无通道 %d" % (
            len(entries), dual, only_app, only_mini, none))
        return 0

    key = (args.uid or args.name or args.phone or "").strip()
    if not key:
        print(c("要给 --uid / --name / --phone 里的一个（或者用 --list 只看不改）", "31"))
        return 1

    if args.login:
        return channel_login(path, key, args)

    adds: Dict[str, str] = {}
    for item in args.sets:
        name, sep, token = str(item).partition("=")
        if not sep or not token.strip():
            print(c("--set 要写成 app=TOKEN 或 mini=TOKEN（收到 %r）" % item, "31"))
            return 1
        channel = store.normalize_channel(name)
        if channel not in ("app", "mini"):
            print(c("--set 的通道只认 app / mini（收到 %r）" % name, "31"))
            return 1
        adds[channel] = token.strip()
    clears = [str(item).strip() for item in args.clear if str(item).strip()]
    if not adds and not clears:
        print(c("没有要改的东西：用 --set 通道=TOKEN 补，或 --clear 通道 删", "31"))
        return 1

    try:
        preview = store.set_channel(path, key, add=adds, clear=clears, dry_run=True)
    except ValueError as exc:
        print(c(str(exc), "31"))
        return 1
    if not preview["changed"]:
        print(c("没有匹配到账号：%s（文件 %s 未改动）" % (key, path), "33"))
        return 1

    print(bold("=== 通道调整 ===") + c("  文件 %s" % path, "90"))
    rule("=")
    for name, before, after in zip(preview["matched"], preview["before"], preview["after"]):
        print("  %-16s %s → %s" % (name, before, c(after, "32")))
    for name, label in preview["added"]:
        print("  %s %s 写入新 token" % (c("+", "32"), label) + c("（%s）" % name, "90"))
    for name, label in preview["cleared"]:
        print("  %s %s 通道已删除" % (c("-", "31"), label) + c("（%s）" % name, "90"))
    rule("=")

    if args.dry_run:
        print(c("[dry-run] 未写入 %s" % path, "33"))
        return 0
    if clears and not args.yes:
        if not sys.stdin.isatty():
            print(c("非交互环境删通道请加 --yes 确认", "31"))
            return 1
        if input("确认删除上面这些通道？y/n [n]> ").strip().lower() not in ("y", "yes", "是"):
            print(c("已取消，文件未改动。", "90"))
            return 0

    try:
        result = store.set_channel(path, key, add=adds, clear=clears)
    except ValueError as exc:
        print(c(str(exc), "31"))
        return 1
    if not any(store.channel_token(e, "app") or store.channel_token(e, "mini")
               for e in store.read_entries(path)):
        print(c("注意：现在没有任何账号带 token，跑批会直接跳过它们", "33"))
    print("已写入 %s（旧文件留了 .bak）" % c(path, "36"))
    return 0


def channel_login(path: str, key: str, args) -> int:
    """手机号登录某个通道：拿到的 token 只写该通道，另一条通道完全不动。

    和 login 子命令共用 login_channel（图形码 → 短信 → 短信码 → 换 token → 落盘），
    区别是这里会先按 --uid/--name/--phone 定位到那一条账号，登录完再核对 uid 是否一致。
    """
    import ilife798_pc as pc

    targets: List[str] = []
    for name in args.login:
        channel = store.normalize_channel(name)
        if channel is None:
            print(c("--login 的通道只认 app / mini / both（收到 %r）" % name, "31"))
            return 1
        if channel == "both":
            targets.extend(key_ for key_ in ("app", "mini"))
        else:
            targets.append(channel)
    targets = list(dict.fromkeys(targets))

    try:
        entries = store.read_entries(path)
    except Exception as exc:
        print(c("读不了 %s：%s" % (path, exc), "31"))
        return 1
    indexes = store.match_entries(entries, key)
    if not indexes:
        print(c("没有匹配到账号：%s（文件 %s 未改动）" % (key, path), "33"))
        return 1
    entry = entries[indexes[0]]
    uid = str(entry.get("uid") or "").strip()
    if not uid:
        print(c("这条没有 uid，登录会落成新条目，先去文件里补上 uid", "31"))
        return 1
    name = args.login_name or str(entry.get("name") or "")
    phone = (args.login_phone or str(entry.get("phone") or "")).strip()
    interactive = sys.stdin.isatty()
    if not phone:
        if not interactive:
            print(c("这个号没有存手机号，请给 --login-phone 138xxxxxxxx", "31"))
            return 1
        phone = ask("登录手机号（这条没存，必须填）", "").strip()
        if not phone:
            print(c("没有手机号，未登录。", "31"))
            return 1

    print(bold("=== 手机号登录补通道 ===") + c("  账号 %s / uid=%s" % (store.label_of(entry), uid), "90"))
    print(c("要登录：%s；每个通道各一条短信，token 只写对应通道，另一条不动" % (
        "、".join(store.channel_label(t) for t in targets)), "90"))
    gateway, app_salt, mini_salt = _secrets()
    client = pc.Client(gateway, app_salt, mini_salt)
    results = []
    for index, target in enumerate(targets, start=1):
        is_mini = target == "mini"
        label = store.channel_label(target)
        print()
        print(bold("--- 第 %d/%d 轮：%s ---" % (index, len(targets), label)))
        ok, detail = login_channel(
            client, phone, is_mini, label, path, name,
            key=args.captcha_key if index == 1 else "",
            graph=args.graph_code if index == 1 else "",
            sms=args.sms_code if index == 1 else "",
            interactive=interactive,
        )
        print("  %s  %s" % (c("成功", "32") if ok else c("失败", "33"), detail))
        results.append((label, ok, detail))

    after = {str(item.get("uid") or ""): item for item in store.read_entries(path)}
    hit = after.get(uid)
    if hit is None:
        print(c("注意：登录写进来的是别的 uid，没能合并到这条账号上", "33"))
    else:
        got = [store.channel_label(t) for t in targets if store.channel_token(hit, t)]
        print()
        print("现在这条账号的通道：%s（%s）" % (store.channel_summary(hit), "、".join(got) or "无"))
    if not any(item[1] for item in results):
        print(c("所有通道都登录失败，检查图形码 / 短信码", "33"))
        return 1
    return 0


# ---------------------------------------------------------------- login 子命令（登录即落盘）


def _secrets() -> tuple:
    gateway = os.environ.get("ILIFE798_API_GATEWAY") or os.environ.get("API_GATEWAY") or pc.DEFAULT_GATEWAY
    app_salt = os.environ.get("ILIFE798_SIGN_SALT") or os.environ.get("SIGN_SALT") or pc.DEFAULT_APP_SALT
    mini_salt = os.environ.get("ILIFE798_MINI_SIGN_SALT") or os.environ.get("MINI_SIGN_SALT") or pc.DEFAULT_MINI_SALT
    return gateway, app_salt, mini_salt


def mask_token(token: str) -> str:
    return store.mask_token(token)







def _renew_captcha(client) -> Optional[dict]:
    """给 GUI 的「换一张」用：重新拉一次图形码，失败返回 None。"""
    try:
        key = client.new_captcha_key()
        png = client.fetch_captcha(key)
        return {"png": png, "key": key}
    except Exception:
        return None


def _captcha_view_mode() -> str:
    """验证码显示方式：环境变量优先，默认 gui（开不了窗会自动退回终端）。"""
    return (os.environ.get("ILIFE798_CAPTCHA_VIEW") or "").strip().lower()

def login_channel(client, phone: str, is_mini: bool, label: str, target_path: str,
                  name: str = "", key: str = "", graph: str = "", sms: str = "",
                  png_path: str = "", interactive: bool = True, expires: str = "",
                  require_expiry: Optional[bool] = None) -> tuple:
    """一个通道的完整登录：拉图形码 → 发短信 → 收短信 → 登录 → 落盘。

    两个通道各要一条独立短信（图形码也是各用各的），所以「两个都要」= 本函数跑两次，
    不是拿一个码去换两个 token。任一通道失败只返回 (False, 原因)，不影响另一个继续。
    """
    view_mode = _captcha_view_mode()
    answered = None
    png_path = png_path or os.path.join(
        os.path.dirname(os.path.abspath(target_path)) or ".",
        "captcha-%s.png" % ("mini" if is_mini else "app"),
    )

    if not key or not graph:
        key = key or client.new_captcha_key()
        try:
            png = client.fetch_captcha(key)
        except Exception as exc:
            return False, "拉图形验证码失败：%s" % exc
        try:
            with open(png_path, "wb") as handle:
                handle.write(png)
            print("图形验证码：%s（%d 字节，captcha-key=%s）" % (
                c(png_path, "36"), len(png), c(key, "33")))
            # 直接在终端里画出来，不弹图片查看器；
            # ILIFE798_CAPTCHA_VIEW=file 可以退回老行为（系统查看器打开）。
            # 优先弹小窗（lo-fi GUI 壳子），开不了窗就退回终端字符画。
            answered = None
            try:
                import ilife798_captcha_gui as gui
                if interactive and view_mode in ("", "gui", "window", "auto") and gui.available():
                    answered = gui.ask_captcha(png, key=key, label="%s 图形验证码" % label,
                                               refresh=lambda: _renew_captcha(client))
                    if not answered:
                        print(c("（窗口关掉了，改用终端输入）", "90"))
            except Exception as exc:
                print(c("（窗口不可用：%s，改用终端）" % exc, "90"))
            if not answered:
                try:
                    import ilife798_captcha as captcha
                    captcha.display(png, saved_path=png_path, label="图形验证码")
                except Exception as exc:
                    print(c("（终端显示失败：%s）" % exc, "33"))
        except Exception as exc:
            return False, "验证码图片保存失败：%s" % exc
        if not graph:
            if not interactive:
                return False, "需要 --graph-code（图形码）"
            if answered:
                graph = answered["code"]
                key = str(answered.get("key") or key)
            else:
                graph = ask("%s 看图输入图形码" % label, "")
            if not graph:
                return False, "没有输入图形码"

    try:
        resp = client.send_sms_code(phone, graph, key, is_mini)
    except Exception as exc:
        return False, "发送短信失败：%s" % exc
    if resp.get("code") != pc.CODE_OK:
        return False, "发送短信被拒：%s" % (resp.get("msg") or resp)
    print(c("短信已发送到 %s" % phone, "90"))

    if not sms:
        if not interactive:
            return False, "需要 --sms-code（短信码）"
        sms = ""
        if view_mode in ("", "gui", "window", "auto"):
            try:
                import ilife798_captcha_gui as gui
                if gui.available():
                    sms = gui.ask_text(label="%s 短信验证码" % label) or ""
            except Exception:
                sms = ""
        if not sms:
            sms = ask("%s 输入收到的短信码" % label, "")
        if not sms:
            return False, "没有输入短信码"

    try:
        result = client.login(phone, sms, is_mini)
    except Exception as exc:
        return False, "登录失败：%s" % exc

    uid = str(result.get("uid") or "")
    token = str(result.get("token") or "")
    if not token:
        return False, "登录返回空 token"
    entries = read_entries(target_path)
    # 新号（uid 与手机号都不在库里）默认必须有到期日；老号不重填，沿用原值
    needed = require_expiry
    if needed is None:
        existed = store.find_entry(entries, uid) is not None or any(
            str(item.get("phone") or "").strip() == phone
            or str(item.get("name") or "").strip() == phone
            for item in entries
        )
        needed = not existed
    # 登录一律覆盖：重新登录通常就是因为旧 token 失效了，留着旧值只会让跑批一直报会话过期
    try:
        action = upsert_entry(entries, name or phone, uid,
                              "" if is_mini else token, token if is_mini else "",
                              expires=expires, overwrite=True,
                              require_expiry=bool(needed))
    except store.QuotaRequired as exc:
        return False, "新账号必须先给到期日（expires）：%s" % exc
    save_entries(target_path, entries)
    tail = ("到期 %s" % expires) if expires else "不过期"
    if ran_today(store.find_entry(entries, uid) or {}):
        tail += " · 今日已跑"
    action_text = {"added": "新增", "merged": "合并", "updated": "覆盖旧 token"}.get(action, action)
    return True, "uid=%s  token=%s  %s · %s（共 %d 条）" % (
        uid, mask_token(token), action_text, tail, len(entries))


def cmd_login(argv: List[str]) -> int:
    """手机号验证码登录，成功后直接把 token 写进账号库 —— 不用手抄。

    --both 是「依次跑两次完整登录」，不是拿一个码换两个 token：
      第 1 轮 App 1,1     拉图形码 → 发短信 → 输码 → 落盘 app_token
      第 2 轮 小程序 1,5   再拉一次图形码 → 再发一条短信 → 输码 → 落盘 mini_token

    交互终端里缺哪一步就现场问；非交互（管道/脚本）缺参数会直说缺哪一项。
    """
    global ANSI

    parser = argparse.ArgumentParser(
        prog="ilife798_menu.py login",
        description="手机号验证码登录，并把拿到的 token 直接写进账号库",
    )
    parser.add_argument("--file", default=None,
                        help="写入目标，默认 %s（账号库本身）" % store.DEFAULT_ACCOUNT_FILE)
    parser.add_argument("--phone", required=True)
    parser.add_argument("--name", default="", help="显示名，默认用手机号")
    parser.add_argument("--mini", action="store_true", help="走小程序积分通道 1,5（不加则走 App 通道 1,1）")
    parser.add_argument("--both", action="store_true",
                        help="依次登两个通道（各用自己的一条短信）：第 1 轮 App 1,1，第 2 轮 小程序 1,5")
    parser.add_argument("--captcha-key", default="", help="第 1 轮图形码 key（不给则自动拉图）")
    parser.add_argument("--graph-code", default="", help="第 1 轮图形验证码字符")
    parser.add_argument("--sms-code", default="", help="第 1 轮短信验证码")
    parser.add_argument("--captcha-key2", default="", help="第 2 轮图形码 key")
    parser.add_argument("--graph-code2", default="", help="第 2 轮图形验证码字符")
    parser.add_argument("--sms-code2", default="", help="第 2 轮短信验证码")
    parser.add_argument("--expires", default="",
                        help="到期日（新账号必填：2026-12-31 / 30 = 30 天 / +30d），到期后连同凭证一起删掉")
    parser.add_argument("--allow-unlimited", dest="allow_unlimited", action="store_true",
                        help="显式建一条「不过期」的号（默认新号必须给 --expires）")
    parser.add_argument("--no-color", action="store_true")
    args = parser.parse_args(argv)

    ANSI = (not args.no_color) and enable_ansi()
    path = normalize_path(args.file or store.DEFAULT_ACCOUNT_FILE)
    gateway, app_salt, mini_salt = _secrets()
    client = pc.Client(gateway, app_salt, mini_salt)
    # 交互终端里缺参数就现场问；管道/脚本场景直接报缺哪一项
    interactive = sys.stdin.isatty()

    expires = (args.expires or "").strip()
    known = quota.phone_known(path, args.phone)
    if expires:
        ok_parse, normalized, note = parse_expiry(expires)
        if not ok_parse:
            print(c("到期日没看懂：%s" % note, "31"))
            return 1
        expires = normalized
        print(c("配额：到期 %s（%s），到期后自动删除该账号" % (expires, note), "33"))
    elif args.allow_unlimited:
        expires = ""
        print(c("配额：不过期（--allow-unlimited 显式放行）", "33"))
    elif known:
        print(c("配额：沿用该手机号原有的到期日（老号重登不重填）", "90"))
        answer = ask("要改到期日吗（回车=保持原值；2026-12-31 / 30 = 30 天）", "")
        if answer:
            ok_parse, parsed_expires, note = parse_expiry(answer)
            if ok_parse and parsed_expires:
                expires = parsed_expires
                print(c("配额：到期 %s（%s）" % (expires, note), "33"))
            else:
                print(c("没看懂：%s，保持原到期日" % note, "33"))
    elif interactive:
        ok_exp, expires, expires_note = quota.ask_required_expiry(
            ask, "到期日（必填：2026-12-31 / 30 = 30 天 / +30d）")
        if not ok_exp:
            print(c("%s，本次未登录。" % expires_note, "31"))
            return 1
        print(c("配额：%s" % expires_note, "33"))
    else:
        print(c("新账号必须给 --expires 日期（或 --allow-unlimited）：%s 不在账号库里" % args.phone, "31"))
        return 1

    if args.both:
        channels = [
            (False, "App 1,1", args.captcha_key, args.graph_code, args.sms_code),
            (True, "小程序 1,5", args.captcha_key2, args.graph_code2, args.sms_code2),
        ]
    elif args.mini:
        channels = [(True, "小程序 1,5", args.captcha_key, args.graph_code, args.sms_code)]
    else:
        channels = [(False, "App 1,1", args.captcha_key, args.graph_code, args.sms_code)]

    results = []
    for index, (is_mini, label, key, graph, sms) in enumerate(channels, start=1):
        print()
        print(bold("=== 第 %d/%d 轮：%s（%s）===" % (index, len(channels), label, args.phone)))
        ok, detail = login_channel(
            client, args.phone, is_mini, label, path, args.name,
            key=key, graph=graph, sms=sms, interactive=interactive, expires=expires,
        )
        print("  %s  %s" % (c("成功", "32") if ok else c("失败", "33"), detail))
        results.append((label, ok, detail))

    succeeded = [item for item in results if item[1]]
    print()
    rule("=")
    print(bold("=== 登录结果 ==="))
    for label, ok, detail in results:
        print("  %-12s %s  %s" % (label, c("成功", "32") if ok else c("失败", "33"), detail))
    print("目标  : %s" % c(path, "36"))
    if not succeeded:
        print(c("%d 个通道都没拿到 token，检查图形码/短信码是否过期或填错。" % len(channels), "33"))
        return 1
    if len(succeeded) < len(channels):
        print(c("只成功 %d/%d 个通道；重跑本命令补缺的通道即可（已成功的会按 uid 合并）。"
                % (len(succeeded), len(channels)), "90"))
    return 0


# ---------------------------------------------------------------- migrate-runs 子命令（次数 → 到期日）


def cmd_migrate_runs(argv: List[str]) -> int:
    """把握着的 runs_left（可运行次数）批量折成到期日，然后删掉老字段。

    折算规则：一天一次 ⇒ N 次 = 从今天起 N 天，到期日 = 今天 + (N-1)。
    原本已有 expires_at 的账号取「更晚的那个」，迁移不会缩短有效期。
    """
    global ANSI

    parser = argparse.ArgumentParser(
        prog="ilife798_menu.py migrate-runs",
        description="把老的 runs_left（可运行次数）折成到期日：N 次 = 从今天起 N 天",
    )
    parser.add_argument("--file", default=None,
                        help="目标文件，默认 %s；多个用逗号分隔" % store.DEFAULT_ACCOUNT_FILE)
    parser.add_argument("--dry-run", action="store_true", help="只预览，不写文件")
    parser.add_argument("--no-color", action="store_true")
    args = parser.parse_args(argv)

    ANSI = (not args.no_color) and enable_ansi()
    raw = args.file or store.DEFAULT_ACCOUNT_FILE
    paths = [normalize_path(part) for part in str(raw).replace(";", ",").split(",") if part.strip()]
    report = quota.migrate_runs_to_expiry(paths, dry_run=args.dry_run)

    print(bold("=== 次数配额 → 到期日 ==="))
    print(c("规则：一天一次，N 次 = 从今天起 N 天（到期日 = 今天 + N-1）", "90"))
    rule("=")
    if not report["moved"]:
        print(c("没有需要迁移的账号（文件里已经没有 runs_left）", "32"))
    for label, left, old, new in report["moved"]:
        print("  %-14s %3d 次 → 到期 %s%s" % (
            label, left, c(new or "-", "36"),
            c("（原 %s，取更晚的）" % old, "90") if old and old[:10] != new else ""))
    if report["skipped"]:
        print(c("跳过：%s" % "、".join(str(x) for x in report["skipped"]), "33"))
    rule("=")
    print("共 %d 个账号，写入 %d 个文件%s" % (
        len(report["moved"]), len(report["touched"]), c("（--dry-run，未落盘）", "33") if args.dry_run else ""))
    return 0


# ---------------------------------------------------------------- 主循环


def main(argv: List[str]) -> int:
    global ANSI

    if argv and argv[0] == "add":
        return cmd_add(argv[1:])
    if argv and argv[0] == "login":
        return cmd_login(argv[1:])
    if argv and argv[0] in ("map-expiry", "sync-expiry"):
        return cmd_map_expiry(argv[1:])
    if argv and argv[0] in ("delete", "remove", "rm"):
        return cmd_delete(argv[1:])
    if argv and argv[0] in ("channel", "chan", "channels"):
        return cmd_channel(argv[1:])
    if argv and argv[0] in ("migrate-runs", "migrate"):
        return cmd_migrate_runs(argv[1:])

    parser = argparse.ArgumentParser(description="ILife798 批量任务控制台（交互式）")
    parser.add_argument("--import-backup", help="App 导出的备份 JSON（也接受账号数组，自动识别）")
    parser.add_argument("--accounts", help="accounts.json")
    parser.add_argument("--config", default=DEFAULT_CONFIG, help="配置文件路径，默认 ~/.ilife798_menu.json")
    parser.add_argument("--no-color", action="store_true", help="关闭 ANSI 颜色")
    args = parser.parse_args(argv)

    ANSI = (not args.no_color) and enable_ansi()
    ctx = Ctx()
    ctx.config_path = args.config
    ctx.load_config()

    # --import-backup / --accounts 只是入口名，实际按文件内容判断（load_source 会分辨）
    if args.import_backup:
        ctx.load_source(args.import_backup)
    elif args.accounts:
        ctx.load_source(args.accounts)
    elif ctx.source_path and os.path.exists(ctx.source_path):
        ctx.load_source(ctx.source_path)

    if not ctx.accounts:
        clear()
        print(bold("=== ILife798 批量任务控制台 ==="))
        print(c("还没有账号源。", "33"))
        default = "/c/ilife798/backup.json" if os.path.exists("/c/ilife798/backup.json") else ""
        raw = ask("账号源路径（备份 JSON 或 accounts.json）", default)
        if raw:
            ctx.load_source(raw)

    while True:
        try:
            render(ctx)
            command = input("选择> ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            ctx.save_config()
            print("\n已退出。")
            return 0

        try:
            if command in ("q", "quit", "exit"):
                ctx.save_config()
                print("已退出。配置存于 %s" % ctx.config_path)
                return 0
            if command == "":
                continue
            if command == "1":
                choose_accounts(ctx)
            elif command == "2":
                ctx.mode = "sequential" if ctx.mode == "parallel" else "parallel"
            elif command == "3":
                set_workers(ctx)
            elif command == "4":
                set_max_rounds(ctx)
            elif command == "5":
                ctx.dry_run = not ctx.dry_run
            elif command == "6":
                ctx.report_enabled = True
                edit_text(ctx, "report_dir", "报告目录")
                raw_keep = ask("最多保留几份报告（0=不限）", str(ctx.reports_keep))
                try:
                    ctx.reports_keep = max(0, int(raw_keep))
                except ValueError:
                    pass
            elif command == "7":
                ctx.stop_enabled = not ctx.stop_enabled
                if ctx.stop_enabled:
                    edit_text(ctx, "stop_path", "停止文件路径")
            elif command == "8":
                change_source(ctx)
            elif command == "9":
                preview_command(ctx)
            elif command in ("r", "run"):
                do_run(ctx)
            else:
                print(c("没有这个选项：%s" % command, "33"))
                time.sleep(0.8)
        except KeyboardInterrupt:
            print(c("\n（已取消当前操作）", "33"))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
