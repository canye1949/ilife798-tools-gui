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

import ilife798_store as store

HERE = os.path.dirname(os.path.abspath(__file__))
ACCOUNT_DIR = "C:/ilife798"
# 账号库文件名：登录/录入/配额都写这个文件（以 ilife798_store 的默认为准，只借它的文件名）
MAIN_ACCOUNT_FILE = os.path.basename(store.DEFAULT_ACCOUNT_FILE)
LEGACY_EXTRA_FILE = "extra.json"   # 老版本登录写的补充文件，只作历史数据并入
BACKUP_FILE = "backup.json"        # App 原始备份，两个账号文件都没有时才用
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


def with_extra(source: str) -> str:
    """把账号库和老的 extra.json 补齐进账号源。

    登录/录入现在直接写账号库（store.DEFAULT_ACCOUNT_FILE = accounts.json），所以
    「登录完跑批看不到」不再靠这里兜底；但老的 extra.json 里还有以前登录的号，
    继续认它，升级后那些号不会凭空消失。已经包含的文件不重复加。
    """
    parts = split_paths(source)
    have = set()
    for path in parts:
        have.add(os.path.normcase(os.path.abspath(path)))
    for name in (MAIN_ACCOUNT_FILE, LEGACY_EXTRA_FILE):
        path = os.path.join(ACCOUNT_DIR, name).replace("\\", "/")
        key = os.path.normcase(os.path.abspath(path))
        if key in have or not os.path.exists(path):
            continue
        parts.append(path)
        have.add(key)
    return ",".join(parts)


def detect_source(explicit: str = "") -> str:
    """优先用命令行给的；其次用控制台上次记下的；最后按目录里有什么拼。

    账号库 accounts.json 是主源（登录/录入/配额都写在它上面），老的 extra.json 只作
    历史数据并入；两个都没有才退回 App 原始备份 backup.json。
    """
    if explicit:
        return with_extra(explicit)
    try:
        with open(CONFIG, "r", encoding="utf-8") as handle:
            remembered = (json.load(handle).get("source_path") or "").strip()
        if remembered and all(os.path.exists(p) for p in split_paths(remembered)):
            return with_extra(remembered)
    except Exception:
        pass

    def _p(name: str) -> str:
        return os.path.join(ACCOUNT_DIR, name).replace("\\", "/")

    parts = []
    for name in (MAIN_ACCOUNT_FILE, LEGACY_EXTRA_FILE):
        path = _p(name)
        if os.path.exists(path):
            parts.append(path)
    if not parts and os.path.exists(_p(BACKUP_FILE)):
        parts.append(_p(BACKUP_FILE))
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
    shutdown = ask("跑完自动关机？y/n", "n").lower() in ("y", "yes", "是")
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
    if shutdown:
        if dry:
            print(c("dry-run 不会关机，已忽略「跑完自动关机」", "33"))
        else:
            argv.append("--shutdown-after")
    print(c("执行：" + " ".join(argv[1:]), "90"), flush=True)
    code = subprocess.call(argv, cwd=HERE)
    if code:
        print(c("跑批退出码 %d" % code, "33"))


def _mask_phone(account: Dict[str, object]) -> str:
    phone = str(account.get("phone") or "")
    if len(phone) > 7:
        return phone[:3] + "****" + phone[-4:]
    return phone


def fetch_balances(accounts: List[Dict[str, object]], workers: int = 3) -> Optional[List[Dict[str, object]]]:
    """联网查这批账号的可用积分 + 钱包；失败返回 None（调用方退化成只看清单）。

    故意做成独立函数：账号总览和别的入口都要用它，而它要么全成功要么全退化成 None，
    不让半张表混着实时值和空格。
    """
    try:
        import ilife798_account_info as info
        import ilife798_pc as pc
    except Exception as exc:
        print(c("余额模块不可用：%s" % exc, "33"))
        return None

    gateway, app_salt, mini_salt = _secrets()

    def factory(_account: Dict[str, object]):
        return pc.Client(gateway, app_salt, mini_salt)

    total = len(accounts)
    slots = max(1, min(int(workers or 3), total))
    seen = {"n": 0}

    def progress(line: str) -> None:
        seen["n"] += 1
        # 括号必须包住整个格式化表达式：.ljust 绑到元组上会炸（'tuple' object has no attribute 'ljust'）
        text = "\r  查询中 %d/%d  %s" % (seen["n"], total, line[:56])
        print(text.ljust(72)[:72], end="", flush=True)

    try:
        results = info.check_accounts(factory, accounts, workers=slots, log_fn=progress)
    except KeyboardInterrupt:
        print("\r" + " " * 72 + "\r", end="")
        raise
    except Exception as exc:
        print("\r" + " " * 72 + "\r", end="")
        print(c("余额查询失败：%s" % exc, "33"))
        return None
    print("\r" + " " * 72 + "\r", end="")
    return results


def do_overview(source: str, with_balance: bool = True) -> None:
    """账号总览：账号清单 + 联网查到的可用积分与钱包余额，一张表看全。

    余额是实时值（每个号两个只读 GET，不发 score-send），查不到就在备注列写原因，
    绝不拿 balance-state.json 里的旧数顶上。查询失败时退化成只剩清单，不影响看号。
    """
    accounts = load_accounts_auto(source) if source else None
    if not accounts:
        print(c("没有可显示的账号", "33"))
        return

    clear()
    print(bold("账号总览") + c("  来源：%s" % source, "90"))
    if with_balance:
        print(c("正在联网查可用积分与钱包（%d 个账号）…" % len(accounts), "90"), flush=True)

    results = fetch_balances(accounts) if with_balance else None
    if with_balance and results is None:
        print(c("（余额没查到，下面只有账号清单；网络或网关问题解决后再按 [3]）", "33"))

    import ilife798_account_info as info

    has_phone = any(str(a.get("phone") or "") for a in accounts)
    has_balance = results is not None and any(
        r.get("available") is not None or r.get("wallet_total") is not None for r in results
    )

    headers = ["#", "账号", "uid", "通道"]
    if has_phone:
        headers.append("手机")
    if has_balance:
        headers += ["可用积分", "钱包合计", "钱包"]
    # 备注只在有余额结果时才有意义（写的是查询失败原因），清单模式不摆空列
    if has_balance:
        headers.append("备注")

    rows: List[List[str]] = []
    for index, account in enumerate(accounts, start=1):
        uid = str(account.get("uid") or "")
        row = [
            str(index),
            display_name(account),
            (uid[:10] + "…") if uid and len(uid) > 10 else (uid or "-"),
            channel_text(account),
        ]
        if has_phone:
            row.append(_mask_phone(account) or "-")
        if has_balance:
            result = results[index - 1] if index - 1 < len(results) else {}
            row.append(info.cell_text(result.get("available")))
            row.append(info.cell_text(result.get("wallet_total")))
            row.append(info.clip_text(str(result.get("wallet_name") or "-"), 14))
            row.append(str(result.get("error") or ""))
        rows.append(row)

    widths = [max([info.display_width(headers[i])] + [info.display_width(r[i]) for r in rows])
              for i in range(len(headers))]
    line = "  ".join(info.pad_cell(headers[i], widths[i]) for i in range(len(headers))).rstrip()
    print(c(line, "1"))
    print(c("  ".join("-" * w for w in widths), "90"))
    for row in rows:
        print("  ".join(info.pad_cell(row[i], widths[i]) for i in range(len(headers))).rstrip())

    rule("=")
    dual = sum(1 for a in accounts if a.get("app_token") and a.get("mini_token"))
    only_app = sum(1 for a in accounts if a.get("app_token") and not a.get("mini_token"))
    only_mini = sum(1 for a in accounts if a.get("mini_token") and not a.get("app_token"))
    print("共 %d 个 · 双通道 %d · 仅 App %d · 仅小程序 %d" % (len(accounts), dual, only_app, only_mini))
    if has_balance:
        print(info.summary_line(results))
    elif with_balance:
        print(c("（本表无余额：查询失败）", "33"))
    else:
        print(c("（清单模式：不联网。要看可用积分和钱包，回菜单按 [3]）", "90"))


def do_account_menu(source: str) -> str:
    """账号管理（二级菜单）：看数据 + 改账号，全部收在这一层。

    查看类              清单 / 清单+余额 / 配额与到期 / 积分与余额明细
    维护类              录入账号 / 登录账号 / 通道管理 / 删除账号 / 换账号源

    一级菜单只留「账号管理」一个入口 —— 这些都动的是同一批账号，没必要在首页各占一行。
    返回（可能被换掉的）账号源：换源和登录都会改它，调用方要接住，否则回一级菜单还是旧源。
    子菜单自己负责 pause，返回后重绘一级菜单。
    """
    while True:
        accounts = load_accounts_auto(source) if source else None
        count = len(accounts) if accounts else 0

        clear()
        print(bold("=== 账号管理 ==="))
        rule("=")
        print("账号源: %s" % (c(source, "36") if source else c("未设置（按 [9] 选一个）", "33")))
        print("账号数: %s" % (c("%d 个" % count, "32") if count else c("读不到（检查账号文件）", "33")))
        rule("-")
        print(" %s  清单             " % c("[1]", "36") + c("不联网，只列 uid / 通道 / 手机", "90"))
        print(" %s  清单 + 余额      " % c("[2]", "32") + c("联网查可用积分 + 钱包合计（默认最常用）", "90"))
        print(" %s  配额与到期       " % c("[3]", "36") + c("到期日 + 今天跑没跑，可清理到期账号", "90"))
        print(" %s  积分与余额明细   " % c("[4]", "36") + c("可用/累计积分 + 钱包明细，可只查指定号 / 存 JSON", "90"))
        rule("-")
        print(" %s  录入账号         " % c("[5]", "36") + c("手工填 token → accounts.json（同 uid 只补空）", "90"))
        print(" %s  登录账号         " % c("[6]", "36") + c("手机号登录，token 自动写进 accounts.json（覆盖旧值）", "90"))
        print(" %s  通道管理         " % c("[7]", "36") + c("给某个号补 App / 小程序 token，或只删某一条通道", "90"))
        print(" %s  删除账号         " % c("[8]", "36") + c("按序号删掉一个号（token 一起删，留 .bak）", "90"))
        print(" %s  换账号源         " % c("[9]", "36") + c("多个文件用逗号分隔", "90"))
        print(" %s  同步到 Actions    " % c("[a]", "36") + c("把账号库推成仓库 secret（新号才能上 Actions）", "90"))
        print(" %s  返回上一级" % c("[0]", "90"))
        rule("-")
        choice = ask("选择", "2").strip().lower()
        if choice in ("0", "q", "back", ""):
            return source

        if choice == "1":
            do_overview(source, with_balance=False)
            pause()
        elif choice == "2":
            do_overview(source, with_balance=True)
            pause()
        elif choice == "3":
            do_quota_view(source)
            pause()
        elif choice == "4":
            do_accounts(source)
            pause()
        elif choice == "5":
            do_add()
            pause()
        elif choice == "6":
            if do_login():
                # 登录写的是账号库本身；仍然重拼一次，兼顾客人从别处换来的账号源
                source = detect_source("")
            pause()
        elif choice == "7":
            do_channel(source)
            pause()
        elif choice == "8":
            do_delete(source)
            pause()
        elif choice == "9":
            new = ask("新的账号源（多个用逗号分隔）", source or "")
            if new:
                source = new
        elif choice == "a":
            do_sync_actions()
            pause()
        else:
            print(c("没有这个选项：%s" % choice, "33"))
            time.sleep(0.8)


def do_sync_actions() -> None:
    """把账号库并进镜像，再上传成仓库 secret（Actions 的快照要手动补）。

    为什么要有这一步：Actions 读的是仓库 secret 里的**静态快照**（ILIFE798_ACCOUNTS），
    本地录入/登录只会改 accounts.json，不会自己跟过去；不补这一下，新号只在本地跑。

    走的是 ilife798_action.sync（本地 → 镜像 → secret），和 post-commit 钩子、命令行同一份实现 ——
    以前这里直接 push(accounts.json) 会绕过镜像，导致「已经上传却显示待加入」的假差异。
    """
    import ilife798_action as actions

    clear()
    print(bold("同步到 GitHub Actions") + c("  accounts.json → 镜像 → 仓库 secret ILIFE798_ACCOUNTS", "90"))
    rule("=")
    info = actions.status(log=print)
    if not info["ok"]:
        print(c("先解决 gh 这边的问题再同步：%s" % info["error"], "31"))
        return

    print("本地：%s（%d 条）" % (c(info["local_path"], "36"), info["local_count"]))
    print("镜像：%s（%d 条）" % (c(info["mirror_path"], "36"), info["mirror_count"]))
    print("差异：待加入 %d · 待更新 %d · 镜像独有 %d%s" % (
        len(info["added"]), len(info["changed"]), len(info["removed"]),
        "（镜像独有默认保留，要删去 [7] Actions 管理）" if info["removed"] else ""))
    for uid in info["added"][:6]:
        print("  %s 待加入 %s" % (c("+", "32"), uid))
    for uid in info["changed"][:6]:
        print("  %s 待更新 %s" % (c("~", "33"), uid))
    if info["remote_exists"]:
        print("线上：已存在，上次更新 %s" % c(info["remote_updated_at"] or "-", "36"))
    else:
        print(c("线上：还没配（这次上传就是第一次）", "33"))
    rule("=")
    if ask("同步并上传？(y/N)", "n").strip().lower() not in ("y", "yes"):
        print(c("已取消", "90"))
        return
    result = actions.sync(log=print)
    if not result["ok"]:
        print(c("同步失败：%s" % result["error"], "31"))
        return
    print(c("已上传：镜像 %d 条（新增 %d · 更新 %d）" % (
        result["total"], result["added"], result["changed"]), "32"))
    if ask("现在触发一轮验证（dry-run）？(y/N)", "n").strip().lower() in ("y", "yes"):
        import ilife798_sync as sync_client
        sync_client.run_workflow(dry_run=True, log=print)
    print(c("不用手动改 workflow：每天 08:17 的定时任务会自动带上这些号", "90"))


# 老名字保留：外部脚本/测试还在 import do_overview_menu
def do_overview_menu(source: str) -> str:
    return do_account_menu(source)


def do_add() -> None:
    target = os.path.join(ACCOUNT_DIR, MAIN_ACCOUNT_FILE).replace("\\", "/")
    argv = [PY, os.path.join(HERE, "ilife798_menu.py"), "add", "--file", target]
    code = subprocess.call(argv, cwd=HERE)
    if code:
        print(c("录入退出码 %d" % code, "33"))


def do_login() -> bool:
    """登录：选通道后逐个跑完整流程 —— 每轮各自拉图形码、各自发一条短信。

    成功后 token 由 ilife798_store 直接写进账号文件（同 uid 覆盖旧 token），
    不需要手抄；返回值表示「账号文件可能变了」，调用方据此刷新账号源。
    """
    import ilife798_pc as pc
    import ilife798_menu as menu

    phone = ask("手机号")
    if not phone:
        return False
    pick = ask("通道 1=App  2=小程序  3=两个都登(各来一次)", "3").strip()
    if pick in ("3", "both", "两个都登", "两个都要"):
        channels = [(False, "App 1,1"), (True, "小程序 1,5")]
    elif pick == "2":
        channels = [(True, "小程序 1,5")]
    else:
        channels = [(False, "App 1,1")]

    target = os.path.join(ACCOUNT_DIR, MAIN_ACCOUNT_FILE).replace("\\", "/")
    print(c("登录成功后 token 自动写进：%s（同 uid 覆盖旧 token）" % target, "90"))
    gateway, app_salt, mini_salt = _secrets()
    client = pc.Client(gateway, app_salt, mini_salt)

    expires = ""
    import ilife798_quota as quota

    if quota.phone_known(target, phone):
        # 老号重登：到期日沿用原值，只给个可选的修改入口
        answer = ask("要改到期日吗（回车=保持原值；2026-12-31 / 30 = 30 天 / +30d）", "")
        if answer:
            ok_parse, parsed_expires, note = quota.parse_expiry(answer)
            if ok_parse and parsed_expires:
                expires = parsed_expires
                print(c("配额：到期 %s（%s）" % (expires, note), "33"))
            else:
                print(c("没看懂：%s，保持原到期日" % note, "33"))
        else:
            print(c("配额：沿用该手机号原有的到期日（老号重登不重填）", "90"))
    else:
        ok_exp, expires, expires_note = quota.ask_required_expiry(
            ask, "到期日（新账号必填：2026-12-31 / 30 = 30 天 / +30d）")
        if not ok_exp:
            print(c("%s，本次未登录。" % expires_note, "31"))
            return False
        print(c("配额：%s（配额按天算，一天跑一次；到期后自动删除该账号）" % expires_note, "33"))

    results = []
    for index, (is_mini, label) in enumerate(channels, start=1):
        print()
        print(bold("=== 第 %d/%d 轮：%s ===" % (index, len(channels), label)))
        print(c("每轮都有自己的图形码和短信码，短信会再发一条。", "90"))
        ok, detail = menu.login_channel(client, phone, is_mini, label, target, phone,
                                        interactive=True, expires=expires)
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
    print("账号文件: %s" % c(target, "36"))
    if not succeeded:
        print(c("没有任何通道成功，检查图形码/短信码是否填错。", "33"))
        return False

    # 落盘后回读一次，让用户当场确认 token 真的在文件里（以前只打印，进程一退就没了）
    try:
        import ilife798_store as store
        entries = store.read_entries(target)
        hit = [x for x in entries if str(x.get("uid") or "") == str(entries[-1].get("uid") or "")]
        print(c("已保存 %d 条账号记录；token 已写盘，可直接跑批。" % len(entries), "32"))
        if hit:
            last = hit[-1]
            print(c("  uid=%s  app_token=%s  mini_token=%s" % (
                last.get("uid"),
                store.mask_token(str(last.get("app_token") or "")) or "(空)",
                store.mask_token(str(last.get("mini_token") or "")) or "(空)"), "90"))
    except Exception as exc:
        print(c("回读账号文件失败（token 可能已写入）：%s" % exc, "33"))

    if len(succeeded) < len(channels):
        print(c("补缺的通道再选一次本项即可（同 uid 会合并，另一通道 token 保留）。", "90"))
    print(c("提示：账号总览 [3] 里能看到这个号；跑批 [2] 会自动带上 %s" % os.path.basename(target), "90"))
    return True


def purge_on_start(source: str) -> None:
    """启动时先迁移老的次数配额，再把到期账号连同凭证一起删掉，删了就说一声。"""
    import ilife798_menu as menu
    import ilife798_quota as quota

    paths = list(dict.fromkeys(split_paths(source)))
    # 老数据里可能还留着 runs_left（次数制）：N 次 = 从今天起 N 天，顺手折成到期日
    try:
        migrated = quota.migrate_runs_to_expiry(paths)
    except Exception as exc:
        migrated = {"moved": [], "skipped": [str(exc)]}
        print(c("[ilife798] 次数配额迁移失败：%s" % exc, "33"))
    if migrated.get("moved"):
        print(c("[ilife798] 已把 %d 个账号的剩余次数折成到期日（N 次 = 从今天起 N 天）" % len(migrated["moved"]), "33"))

    for path in paths:
        try:
            report = menu.purge_expired(path)
        except Exception as exc:
            print(c("[ilife798] 清理 %s 失败：%s" % (path, exc), "33"))
            continue
        if report["removed"]:
            print(c("[ilife798] %s 已删除 %d 个到期账号：%s" % (
                os.path.basename(path), len(report["removed"]), "、".join(report["removed"])), "33"))


def do_delete(source: str) -> None:
    """按序号删账号：列出账号源里的号，选一个，确认后从账号文件里删掉。

    只删普通数组格式的账号文件（accounts.json 这类）；App 备份 backup.json 是对象格式，
    绝不改写 —— 跳过它并说明原因。
    """
    import ilife798_store as store

    paths = [p for p in dict.fromkeys(split_paths(source)) if os.path.exists(p)]
    if not paths:
        print(c("没有账号源可删", "33"))
        return

    rows = []
    for path in paths:
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except Exception as exc:
            print(c("读不了 %s：%s" % (path, exc), "31"))
            continue
        if not isinstance(data, list):
            print(c("%s：App 备份格式，不改写（跳过）" % os.path.basename(path), "90"))
            continue
        for entry in data:
            if isinstance(entry, dict):
                rows.append((path, entry))
    if not rows:
        print(c("账号源里没有可删除的条目", "33"))
        return

    clear()
    print(bold("删除账号") + c("  删掉的条目连同 token 一起消失；写前自动留 .bak", "90"))
    rule("=")
    for index, (path, entry) in enumerate(rows, start=1):
        uid = str(entry.get("uid") or "")
        print(" %2d %-16s %-14s %s" % (
            index, display_name(entry), (uid[:10] + "…") if len(uid) > 10 else (uid or "-"),
            c(os.path.basename(path), "90")))
    rule("=")
    print("共 %d 条" % len(rows))
    selected = ask("要删第几个（回车=取消）", "").strip()
    if not selected:
        return
    try:
        index = int(selected) - 1
        if not 0 <= index < len(rows):
            raise ValueError
    except ValueError:
        print(c("序号不合法：%s" % selected, "31"))
        return

    path, entry = rows[index]
    uid = str(entry.get("uid") or "").strip()
    if not uid:
        print(c("这条没有 uid，无法精确删除，去文件里手工处理", "31"))
        return
    name = display_name(entry)
    print()
    print("要删的是：%s（uid=%s，文件 %s）" % (c(name, "33"), uid, os.path.basename(path)))
    if ask("确认删除？y/n", "n").lower() not in ("y", "yes", "是"):
        print(c("已取消。", "90"))
        return
    try:
        result = store.delete_entries(path, uid)
    except Exception as exc:
        print(c("删除失败：%s" % exc, "31"))
        return
    if result["removed"]:
        print(c("已删除 %s（文件现有 %d 条，旧文件留了 .bak）" % (name, result["kept"]), "31"))
    else:
        print(c("没删到：%s" % name, "33"))


def do_channel(source: str) -> None:
    """按序号给某个号补通道 / 删通道：只动指定的那一条 token。

    通道数据一律读账号库（accounts.json）本身 —— 登录/录入/配额也都写它，
    所以改完跑批立刻生效，不用再换源。
    """
    import ilife798_store as store

    target = os.path.join(ACCOUNT_DIR, MAIN_ACCOUNT_FILE).replace("\\", "/")
    if not os.path.exists(target):
        print(c("账号库不存在：%s（先录入或登录一个号）" % target, "33"))
        return
    try:
        entries = store.read_entries(target)
    except Exception as exc:
        print(c("读不了 %s：%s" % (target, exc), "31"))
        return
    if not entries:
        print(c("账号库是空的：%s" % target, "33"))
        return

    clear()
    print(bold("通道管理") + c("  一个号最多两条：App 1,1 与 小程序 1,5；改的只是 token 字段", "90"))
    rule("=")
    for index, entry in enumerate(entries, start=1):
        uid = str(entry.get("uid") or "")
        print(" %2d %-16s %-12s %-9s app=%-14s mini=%s" % (
            index, display_name(entry)[:16],
            (uid[:10] + "…") if len(uid) > 10 else (uid or "-"),
            store.channel_summary(entry),
            store.mask_token(str(entry.get("app_token") or "")) or "-",
            store.mask_token(str(entry.get("mini_token") or "")) or "-",
        ))
    rule("=")
    print("共 %d 条；[a] 只看清单改动  [b] 返回" % len(entries))
    selected = ask("要改第几个（回车=取消）", "").strip()
    if not selected:
        return
    try:
        index = int(selected) - 1
        if not 0 <= index < len(entries):
            raise ValueError
    except ValueError:
        print(c("序号不合法：%s" % selected, "31"))
        return

    entry = entries[index]
    uid = str(entry.get("uid") or "").strip()
    if not uid:
        print(c("这条没有 uid，无法精确定位，去文件里手工处理", "31"))
        return
    name = display_name(entry)
    print()
    print("选中的是：%s（uid=%s）" % (c(name, "33"), uid))
    print("当前通道：%s · app=%s · mini=%s" % (
        store.channel_summary(entry),
        store.mask_token(str(entry.get("app_token") or "")) or "空",
        store.mask_token(str(entry.get("mini_token") or "")) or "空"))
    print()
    print(" %s  补 App 通道 token       %s" % (c("[a]", "36"), c("app_token（1,1），手工粘贴", "90")))
    print(" %s  补小程序通道 token     %s" % (c("[m]", "36"), c("mini_token（1,5），手工粘贴", "90")))
    print(" %s  手机号登录 App 通道    %s" % (c("[la]", "32"), c("走图形码 + 短信，token 自动填进 app_token", "90")))
    print(" %s  手机号登录小程序通道  %s" % (c("[lm]", "32"), c("走图形码 + 短信，token 自动填进 mini_token", "90")))
    print(" %s  删 App 通道            %s" % (c("[A]", "31"), c("只清 app_token，小程序留着", "90")))
    print(" %s  删小程序通道           %s" % (c("[M]", "31"), c("只清 mini_token，App 留着", "90")))
    print(" %s  两条都删               %s" % (c("[x]", "31"), c("这个号没有可用凭证，跑批会跳过", "90")))
    print(" %s  返回" % c("[0]", "90"))
    action = ask("选择", "0").strip()

    adds: Dict[str, str] = {}
    clears: List[str] = []
    if action in ("la", "lm", "l", "login"):
        if action == "l" or action == "login":
            which = ask("登哪个通道 1=App  2=小程序  3=两个都登", "3").strip()
            channels = ["app", "mini"] if which in ("3", "both", "两个都登", "两个") else \
                       (["mini"] if which == "2" else ["app"])
        else:
            channels = ["app"] if action == "la" else ["mini"]
        _login_channels(target, entry, channels)
        return
    if action == "a":
        token = ask("app_token（粘贴整串，回车=取消）", "").strip()
        if not token:
            print(c("没填 token，未改动。", "90"))
            return
        adds["app"] = token
    elif action == "m":
        token = ask("mini_token（粘贴整串，回车=取消）", "").strip()
        if not token:
            print(c("没填 token，未改动。", "90"))
            return
        adds["mini"] = token
    elif action == "A":
        clears = ["app"]
    elif action == "M":
        clears = ["mini"]
    elif action == "x":
        clears = ["both"]
    else:
        print(c("已取消。", "90"))
        return

    try:
        preview = store.set_channel(target, uid, add=adds, clear=clears, dry_run=True)
    except ValueError as exc:
        print(c(str(exc), "31"))
        return
    if not preview["changed"]:
        print(c("没找到这个号，文件未改动。", "31"))
        return
    print()
    print("改后：%s → %s" % (preview["before"][0], c(preview["after"][0], "32")))
    if clears and ask("确认删除这个通道？y/n", "n").lower() not in ("y", "yes", "是"):
        print(c("已取消，文件未改动。", "90"))
        return
    try:
        store.set_channel(target, uid, add=adds, clear=clears)
    except ValueError as exc:
        print(c(str(exc), "31"))
        return
    print(c("已写入 %s（旧文件留了 .bak）" % target, "32"))
    if not (store.channel_token(entry, "app") or store.channel_token(entry, "mini")):
        print(c("注意：这个号现在没有任何通道，跑批会直接跳过它", "33"))


def _login_channels(target: str, entry: Dict[str, object], channels: List[str]) -> None:
    """给某条账号的手机号登录指定通道：每个通道一条短信，token 只写对应字段。"""
    import ilife798_menu as menu
    import ilife798_pc as pc
    import ilife798_store as store

    uid = str(entry.get("uid") or "").strip()
    phone = str(entry.get("phone") or "").strip()
    if not phone and str(entry.get("name") or "").strip().isdigit():
        phone = str(entry.get("name")).strip()
    if not phone:
        phone = ask("这条账号没存手机号，登录手机号是", "").strip()
    if not phone:
        print(c("没有手机号，未登录。", "31"))
        return
    gateway, app_salt, mini_salt = _secrets()
    client = pc.Client(gateway, app_salt, mini_salt)
    print()
    print(c("手机号 %s；每个通道各要一条短信，token 只写对应通道" % phone, "90"))
    succeeded = 0
    for index, channel in enumerate(channels, start=1):
        is_mini = channel == "mini"
        label = store.channel_label(channel)
        print()
        print(bold("--- 第 %d/%d 轮：%s ---" % (index, len(channels), label)))
        ok, detail = menu.login_channel(
            client, phone, is_mini, label, target, str(entry.get("name") or ""),
            interactive=True,
        )
        print("  %s  %s" % (c("成功", "32") if ok else c("失败", "33"), detail))
        if not ok:
            continue
        succeeded += 1
    try:
        after = {str(item.get("uid") or ""): item for item in store.read_entries(target)}.get(uid)
    except Exception:
        after = None
    if after is not None:
        print()
        print("这条账号现在的通道：%s" % c(store.channel_summary(after), "32"))
    if not succeeded:
        print(c("所有通道都登录失败，检查图形码 / 短信码", "33"))


def do_accounts(source: str) -> None:
    """联网查积分 + 钱包余额：两个只读 GET，不发 score-send。

    查到的积分会顺手写回余额基线，所以下次跑批结束就有了「上次」可比。
    """
    if not source:
        print(c("先有账号源（C:\\ilife798\\accounts.json）", "33"))
        return

    print()
    print(bold("=== 账号积分与余额 ==="))
    print("账号源: %s" % c(source, "36"))
    rule("-")
    print(" [1] 查全部账号（积分 + 钱包现金/赠送，默认）")
    print(" [2] 只查指定账号（名字或 uid，逗号分隔）")
    print(" [0] 返回")
    rule("-")
    choice = ask("选择", "1").strip().lower()
    if choice in ("0", "q", ""):
        return

    argv = [PY, os.path.join(HERE, "ilife798_batch.py"), "accounts", "--source", source,
            "--workers", "3", "--no-report"]
    label = "accounts"
    if choice == "2":
        names = ask("账号名或 uid（逗号分隔，回车=全部）", "")
        if names:
            argv += ["--names", names]
            label = "accounts --names %s" % names

    print()
    print(c("执行：%s（只读，不跑任务）" % label, "90"), flush=True)
    code = subprocess.call(argv, cwd=HERE)
    print()
    if code == 0:
        print(c("查询完成。", "32"))
    else:
        print(c("查询退出码 %d（有账号查失败：token 过期、会话过期或网关不通）" % code, "33"))


def do_quota_view(source: str) -> None:
    """列出各账号到期时间；确认后删除已过期账号（token 一并消失）。"""
    import ilife798_menu as menu

    import ilife798_quota as quota

    clear()
    print(bold("配额与到期") + c("  配额只按日期算：到期后账号连同凭证一起删除；每天最多跑一次", "90"))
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
        if quota.is_dead(entry):
            state = c("已到期", "31")
            expired += 1
        elif left is not None and left <= 3:
            state = c("快到期", "33")
        elif quota.ran_today(entry):
            state = c("今日已跑", "90")
        else:
            state = c("今日可跑", "32")
        uid = str(entry.get("uid") or "")
        print(" %2d %-14s %-12s %-30s %s" % (
            index, display_name(entry), (uid[:10] + "…") if len(uid) > 10 else (uid or "-"),
            quota.quota_text(entry), state))
    rule("=")
    print("共 %d 条，已到期 %d 条（配额按天：到期即删，一天一次）" % (len(rows), expired))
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


def do_actions_menu() -> None:
    """Actions 管理：把 ilife798_action 的菜单原样接进来。

    用子进程而不是在本进程 import 后调用：那边是一整套独立菜单（三边对数 / 同步 / 单号增删 /
    查积分），有自己的 input 循环和 pause；嵌套进来会和启动器的菜单循环互相抢输入。
    和 do_add / do_channel 的做法一致 —— 每个入口还是原来那份实现，行为不变。
    """
    argv = [PY, os.path.join(HERE, "ilife798_action.py")]
    subprocess.call(argv, cwd=HERE)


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
    print(" %s  账号管理         " % c("[3]", "32") + c("账号都在这里：余额 / 配额 / 录入 / 登录 / 删除 / 换源", "90"))
    print(" %s  单账号检查       " % c("[4]", "36") + c("probe：网关 / 盐 / token 是否可用", "90"))
    print(" %s  自检             " % c("[5]", "36") + c("selftest，离线不联网", "90"))
    print(" %s  打开账号目录     " % c("[6]", "36") + "C:\\ilife798")
    print(" %s  Actions 管理     " % c("[7]", "32") + c("镜像 / 三边对数 / 单号增删 / 触发跑批 / 查积分", "90"))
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

        # 退出只认 0 / quit / exit。q 不在退出集合里：它以前是「积分与余额」的快捷键，
        # 现在按 q 会提示「已并进 [3] 账号总览」，而不是让人一脚踩空退出程序。
        if choice in ("0", "quit", "exit"):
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
                # 账号管理：看数据 + 录入/登录/删除/换源全在二级菜单里
                source = do_account_menu(source)
                pause()
            elif choice == "4":
                do_probe(source)
                pause()
            elif choice == "5":
                do_selftest()
                pause()
            elif choice == "6":
                do_open_dir()
            elif choice == "7":
                do_actions_menu()
                pause()
            elif choice in ("e", "q", "l", "d", "s"):
                # 这些入口已经并进 [3] 账号管理：给个指路的提示，别让人以为按错了
                print(c("录入 / 登录 / 删除 / 换源 / 配额 / 积分明细 都已经并进 [3] 账号管理，进去再选。", "33"))
                time.sleep(1.2)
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
