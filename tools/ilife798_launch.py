#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ILife798 启动器 —— 一个入口管所有脚本。

把原先四个分散入口收进一张菜单：
    控制台 / 快速跑批 / 账号总览 / 录入账号 / 登录账号 / 单账号检查 / 自检 / 打开目录

子进程方式调用既有脚本（ilife798_menu.py / ilife798_batch.py / ilife798_pc.py），
每个入口都还是原来那份实现，行为一致；只有「登录」和「单账号检查」因为要跨步骤
传状态，在本进程内直接复用 ilife798_pc / ilife798_menu 的函数。

用法：
    python ilife798_launch.py                    # 进菜单
    python ilife798_launch.py --source "a.json,b.json"
    双击 C:\ilife798\run.bat 也行
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import types
from typing import Dict, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
ACCOUNT_DIR = "C:/ilife798"
CONFIG = os.path.join(os.path.expanduser("~"), ".ilife798_menu.json")
PY = sys.executable or "python"

ANSI = True


# ---------------------------------------------------------------- 终端小工具


def enable_ansi() -> bool:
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


def rule(char: str = "-", width: int = 72) -> None:
    print(c(char * width, "90"))


def ask(prompt: str, default: str = "") -> str:
    hint = " [回车=%s]" % default if default else ""
    try:
        raw = input("%s%s> " % (prompt, hint))
    except EOFError:
        raise KeyboardInterrupt
    raw = raw.strip()
    return raw if raw else default


def pause() -> None:
    try:
        input(c("\n回车返回菜单> ", "90"))
    except EOFError:
        raise KeyboardInterrupt


# ---------------------------------------------------------------- 账号源探测


def split_paths(raw: str) -> List[str]:
    cleaned = (raw or "").replace(";", ",").replace("，", ",")
    out = []
    for part in cleaned.split(","):
        path = part.strip().strip('"').strip("'")
        if path:
            out.append(path.replace("\\", "/") if os.name == "nt" else path)
    return out


def detect_source(explicit: str = "") -> str:
    """优先用命令行给的；其次用控制台上次记下的；最后按目录里有什么拼。"""
    if explicit:
        return explicit
    try:
        with open(CONFIG, "r", encoding="utf-8") as handle:
            remembered = (json.load(handle).get("source_path") or "").strip()
        if remembered and all(os.path.exists(p) for p in split_paths(remembered)):
            return remembered
    except Exception:
        pass
    # accounts.json 是整理过的账号库（含到期日/次数），优先用它；
    # extra.json 放后补的号；都没有才退回 App 原始备份。
    main = os.path.join(ACCOUNT_DIR, "accounts.json")
    extra = os.path.join(ACCOUNT_DIR, "extra.json")
    if os.path.exists(main):
        parts = [main]
        if os.path.exists(extra):
            parts.append(extra)
        return ",".join(parts)
    parts = []
    for name in ("backup.json", "extra.json"):
        path = os.path.join(ACCOUNT_DIR, name)
        if os.path.exists(path):
            parts.append(path)
    return ",".join(parts)


def load_accounts_auto(source: str) -> Optional[List[Dict[str, object]]]:
    import ilife798_pc as pc

    files, backups = [], []
    for path in split_paths(source):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except Exception as exc:
            print(c("读不了 %s：%s" % (path, exc), "31"))
            return None
        if isinstance(data, dict) and isinstance(data.get("accounts"), list):
            backups.append(path)
        elif isinstance(data, list):
            files.append(path)
        else:
            print(c("认不出的格式：%s" % path, "31"))
            return None
    if not backups and not files:
        return None
    try:
        return pc.load_accounts(files, backups, None)
    except SystemExit as exc:
        print(c("没有可用账号：%s" % exc, "33"))
        return None
    except Exception as exc:
        print(c("解析失败：%s" % exc, "31"))
        return None


def channel_text(account: Dict[str, object]) -> str:
    parts = []
    if account.get("app_token"):
        parts.append("App")
    if account.get("mini_token"):
        parts.append("小程序")
    return "+".join(parts) or "无"


def display_name(account: Dict[str, object]) -> str:
    for key in ("name", "phone", "uid"):
        value = str(account.get(key) or "").strip()
        if value and value != "账号":
            return value
    return "账号"


# ---------------------------------------------------------------- 账号来源


def _secrets() -> tuple:
    import ilife798_pc as pc

    gateway = os.environ.get("ILIFE798_API_GATEWAY") or os.environ.get("API_GATEWAY") or pc.DEFAULT_GATEWAY
    app_salt = os.environ.get("ILIFE798_SIGN_SALT") or os.environ.get("SIGN_SALT") or pc.DEFAULT_APP_SALT
    mini_salt = os.environ.get("ILIFE798_MINI_SIGN_SALT") or os.environ.get("MINI_SIGN_SALT") or pc.DEFAULT_MINI_SALT
    return gateway, app_salt, mini_salt


# ---------------------------------------------------------------- 菜单项


def do_console(source: str) -> None:
    argv = [PY, os.path.join(HERE, "ilife798_menu.py")]
    if source:
        argv += ["--import-backup", source]
    code = subprocess.call(argv, cwd=HERE)
    if code:
        print(c("控制台退出码 %d" % code, "33"))


def do_batch(source: str) -> None:
    if not source:
        print(c("先有账号源（C:\\ilife798\\backup.json）", "33"))
        return
    workers = ask("并发度 1-8", "3")
    try:
        workers = max(1, min(int(workers), 8))
    except ValueError:
        workers = 3
    dry = ask("dry-run？y/n", "n").lower() in ("y", "yes", "是")
    import ilife798_reports as reports

    report_dir = ask("报告目录", reports.resolve_dir())
    keep_raw = ask("报告最多保留几份（0=不限）", str(reports.DEFAULT_KEEP))
    try:
        keep = max(0, int(keep_raw))
    except ValueError:
        keep = reports.DEFAULT_KEEP
    argv = [PY, os.path.join(HERE, "ilife798_batch.py"), "run", "--source", source,
            "--workers", str(workers), "--reports-dir", report_dir, "--reports-keep", str(keep)]
    if dry:
        argv.append("--dry-run")
    print(c("执行：" + " ".join(argv[1:]), "90"), flush=True)
    code = subprocess.call(argv, cwd=HERE)
    if code:
        print(c("跑批退出码 %d" % code, "33"))


def do_overview(source: str) -> None:
    accounts = load_accounts_auto(source) if source else None
    if not accounts:
        print(c("没有可显示的账号", "33"))
        return
    clear()
    print(bold("账号总览") + c("  来源：%s" % source, "90"))
    rule("=")
    for index, account in enumerate(accounts, start=1):
        uid = str(account.get("uid") or "")
        short = (uid[:10] + "…") if len(uid) > 10 else (uid or "-")
        phone = str(account.get("phone") or "")
        masked = (phone[:3] + "****" + phone[-4:]) if len(phone) > 7 else (phone or "-")
        print(" %2d %-14s %-14s %-10s %s" % (index, display_name(account), short, channel_text(account), c(masked, "90")))
    rule("=")
    dual = sum(1 for a in accounts if a.get("app_token") and a.get("mini_token"))
    only_app = sum(1 for a in accounts if a.get("app_token") and not a.get("mini_token"))
    only_mini = sum(1 for a in accounts if a.get("mini_token") and not a.get("app_token"))
    print("共 %d 个 · 双通道 %d · 仅 App %d · 仅小程序 %d" % (len(accounts), dual, only_app, only_mini))


def do_add() -> None:
    target = os.path.join(ACCOUNT_DIR, "extra.json")
    argv = [PY, os.path.join(HERE, "ilife798_menu.py"), "add", "--file", target]
    code = subprocess.call(argv, cwd=HERE)
    if code:
        print(c("录入退出码 %d" % code, "33"))


def do_login() -> None:
    """登录：选通道后逐个跑完整流程 —— 每轮各自拉图形码、各自发一条短信。"""
    import ilife798_pc as pc
    import ilife798_menu as menu

    phone = ask("手机号")
    if not phone:
        return
    pick = ask("通道 1=App  2=小程序  3=两个都登(各来一次)", "3").strip()
    if pick in ("3", "both", "两个都登", "两个都要"):
        channels = [(False, "App 1,1"), (True, "小程序 1,5")]
    elif pick == "2":
        channels = [(True, "小程序 1,5")]
    else:
        channels = [(False, "App 1,1")]

    target = os.path.join(ACCOUNT_DIR, "extra.json")
    gateway, app_salt, mini_salt = _secrets()
    client = pc.Client(gateway, app_salt, mini_salt)

    runs = None
    expires = ""
    raw_quota = ask("可运行次数（回车=不限；数字如 5，也可填日期 2026-12-31 / +30d）", "")
    if raw_quota:
        ok_parse, parsed_runs, parsed_expires, note = menu.parse_quota(raw_quota)
        if ok_parse:
            runs = parsed_runs
            expires = parsed_expires
            print(c("配额：%s（用完或到期后自动删除该账号）" % note, "33"))
        else:
            print(c("没看懂：%s，本次按不限处理" % note, "33"))

    results = []
    for index, (is_mini, label) in enumerate(channels, start=1):
        print()
        print(bold("=== 第 %d/%d 轮：%s ===" % (index, len(channels), label)))
        print(c("每轮都有自己的图形码和短信码，短信会再发一条。", "90"))
        ok, detail = menu.login_channel(client, phone, is_mini, label, target, phone,
                                        interactive=True, expires=expires, runs=runs)
        print("  %s  %s" % (c("成功", "32") if ok else c("失败", "33"), detail))
        results.append((label, ok, detail))
        if not ok and index < len(channels):
            if ask("这一轮没成功，继续下一轮？y/n", "y") not in ("y", "yes", "是"):
                break

    succeeded = [item for item in results if item[1]]
    print()
    rule("=")
    print(bold("=== 登录结果 ==="))
    for label, ok, detail in results:
        print("  %-12s %s  %s" % (label, c("成功", "32") if ok else c("失败", "33"), detail))
    print("写入  : %s" % c(target, "36"))
    if not succeeded:
        print(c("没有任何通道成功，检查图形码/短信码是否填错。", "33"))
    elif len(succeeded) < len(channels):
        print(c("补缺的通道再选一次本项即可（已成功的会按 uid 合并）。", "90"))


def purge_on_start(source: str) -> None:
    """启动时把到期账号连同凭证一起删掉，删了就说一声。"""
    import ilife798_menu as menu

    for path in dict.fromkeys(split_paths(source)):
        try:
            report = menu.purge_expired(path)
        except Exception as exc:
            print(c("[ilife798] 清理 %s 失败：%s" % (path, exc), "33"))
            continue
        if report["removed"]:
            print(c("[ilife798] %s 已删除 %d 个到期账号：%s" % (
                os.path.basename(path), len(report["removed"]), "、".join(report["removed"])), "33"))


def do_quota_view(source: str) -> None:
    """列出各账号到期时间；确认后删除已过期账号（token 一并消失）。"""
    import ilife798_menu as menu

    import ilife798_quota as quota

    clear()
    print(bold("配额与到期") + c("  次数用完或到期后，该账号连同凭证一起删除", "90"))
    rule("=")
    rows = []
    for path in dict.fromkeys(split_paths(source)):
        if not os.path.exists(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except Exception as exc:
            print(c("读不了 %s：%s" % (path, exc), "31"))
            continue
        if not isinstance(data, list):
            print(c("%s：App 备份格式，没有到期字段（无需处理）" % os.path.basename(path), "90"))
            continue
        for entry in data:
            if isinstance(entry, dict):
                rows.append((path, entry))

    if not rows:
        print(c("没有带到期字段的账号文件（只对 accounts.json / extra.json 生效）", "33"))
        return

    expired = 0
    for index, (_path, entry) in enumerate(rows, start=1):
        left = quota.days_left(entry)
        remaining = quota.runs_left(entry)
        if quota.is_dead(entry):
            state = c("不可用", "31")
            expired += 1
        elif (left is not None and left <= 3) or (remaining is not None and remaining <= 2):
            state = c("快用尽", "33")
        else:
            state = c("可用", "32")
        uid = str(entry.get("uid") or "")
        print(" %2d %-14s %-12s %-30s %s" % (
            index, display_name(entry), (uid[:10] + "…") if len(uid) > 10 else (uid or "-"),
            quota.quota_text(entry), state))
    rule("=")
    print("共 %d 条，不可用 %d 条" % (len(rows), expired))
    if not expired:
        return
    if ask("现在删除这些账号的凭证？y/n", "n").lower() not in ("y", "yes", "是"):
        return
    removed_sum = []
    for path in dict.fromkeys(item[0] for item in rows):
        report = menu.purge_expired(path)
        if report["removed"]:
            removed_sum.extend(report["removed"])
            print("  %s：删除 %d 条（剩 %d）" % (os.path.basename(path), len(report["removed"]), report["kept"]))
    print(c("已删除 %d 个账号：%s" % (len(removed_sum), "、".join(removed_sum)), "31"))


def do_probe(source: str) -> None:
    import ilife798_pc as pc

    accounts = load_accounts_auto(source) if source else None
    if not accounts:
        print(c("没有账号可查，先只验证网关与盐：", "33"))
        args = types.SimpleNamespace(gateway=None, app_salt=None, mini_salt=None, token=None, uid=None, channel="app")
        pc.cmd_probe(args)
        return
    print(c("选择要验的账号序号（直接回车 = 只验网关和盐）", "90"))
    selected = ask("序号", "")
    if not selected:
        args = types.SimpleNamespace(gateway=None, app_salt=None, mini_salt=None, token=None, uid=None, channel="app")
        pc.cmd_probe(args)
        return
    try:
        index = int(selected) - 1
    except ValueError:
        return
    if not (0 <= index < len(accounts)):
        print(c("序号越界", "33"))
        return
    account = accounts[index]
    use_app = bool(account.get("app_token"))
    token = account.get("app_token") if use_app else account.get("mini_token")
    args = types.SimpleNamespace(
        gateway=None, app_salt=None, mini_salt=None,
        token=token, uid=account.get("uid"), channel="app" if use_app else "mini",
    )
    print(c("验证 %s（%s 通道）" % (display_name(account), "App" if use_app else "小程序"), "36"))
    pc.cmd_probe(args)


def do_selftest() -> None:
    argv = [PY, os.path.join(HERE, "ilife798_batch.py"), "selftest"]
    code = subprocess.call(argv, cwd=HERE)
    if code:
        print(c("自检退出码 %d" % code, "33"))


def do_open_dir() -> None:
    try:
        os.startfile(ACCOUNT_DIR)
    except Exception as exc:
        print(c("打不开目录：%s" % exc, "33"))


# ---------------------------------------------------------------- 渲染 / 主循环


def render(source: str) -> None:
    clear()
    print(bold("=== ILife798 启动器 ==="))
    rule("=")
    print("账号源 : %s" % (c(source, "36") if source else c("未找到（C:\\ilife798\\backup.json）", "33")))
    print("Python : %s" % sys.version.split()[0])
    print("脚本目录: %s" % c(HERE, "90"))
    rule("=")
    print(" %s  批量任务控制台   " % c("[1]", "32") + c("交互调参、选账号、跑批（最常用）", "90"))
    print(" %s  快速跑批         " % c("[2]", "32") + c("问 3 个问题直接跑，不进菜单", "90"))
    print(" %s  账号总览         " % c("[3]", "36") + c("列出 uid / 通道 / 名字", "90"))
    print(" %s  录入账号         " % c("[4]", "36") + c("手工 token → extra.json", "90"))
    print(" %s  登录账号         " % c("[5]", "36") + c("手机号登录，可选 App / 小程序 / 两个各登一次", "90"))
    print(" %s  单账号检查       " % c("[6]", "36") + c("probe：网关 / 盐 / token 是否可用", "90"))
    print(" %s  自检             " % c("[7]", "36") + c("selftest，离线不联网", "90"))
    print(" %s  配额与到期       " % c("[e]", "36") + c("看剩余次数/天数，清理用完的账号", "90"))
    print(" %s  打开账号目录     " % c("[8]", "36") + "C:\\ilife798")
    print(" %s  换账号源         " % c("[s]", "36") + c("多个文件用逗号分隔", "90"))
    print(" %s  退出" % c("[0]", "90"))
    rule("-")


def main(argv: List[str]) -> int:
    global ANSI

    parser = argparse.ArgumentParser(description="ILife798 启动器（所有入口统一菜单）")
    parser.add_argument("--source", default="", help="账号源，多个用逗号分隔")
    parser.add_argument("--no-color", action="store_true")
    args = parser.parse_args(argv)

    ANSI = (not args.no_color) and enable_ansi()
    source = detect_source(args.source)
    purge_on_start(source)  # 到期即删：启动先把过期账号的凭证清掉

    while True:
        try:
            render(source)
            choice = input("选择> ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print("\n已退出。")
            return 0

        if choice in ("0", "q", "quit", "exit"):
            print("已退出。")
            return 0

        try:
            if choice in ("", ""):
                continue
            if choice == "1":
                do_console(source)
            elif choice == "2":
                do_batch(source)
            elif choice == "3":
                do_overview(source)
                pause()
            elif choice == "4":
                do_add()
                pause()
            elif choice == "5":
                do_login()
                pause()
            elif choice == "6":
                do_probe(source)
                pause()
            elif choice == "7":
                do_selftest()
                pause()
            elif choice == "e":
                do_quota_view(source)
                pause()
            elif choice == "8":
                do_open_dir()
            elif choice == "s":
                new = ask("新的账号源（多个用逗号分隔）", source)
                source = new
            else:
                print(c("没有这个选项：%s" % choice, "33"))
                time.sleep(0.8)
        except KeyboardInterrupt:
            print(c("\n（已取消当前操作）", "33"))
        except Exception as exc:  # 菜单不能因为某个入口炸掉就整个退出
            print(c("\n出错了：%s" % exc, "31"))
            pause()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
