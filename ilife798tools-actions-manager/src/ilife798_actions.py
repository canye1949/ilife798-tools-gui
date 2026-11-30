#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ilife798tools-actions-manager —— 只管两件事：账号管理 + Actions 管理。

**没有本地跑批**：这个程序不发 score-send、不跑任务、不签到、不关机、不写报告。
任务执行仍然在 GitHub Actions 上（或原来的 ilife798-pc 跑批程序里）。

留下的是什么
    账号管理
        清单 / 录入 / 手机号登录 / 删除 / 改到期日 / 补·删通道 / 换账号源
        积分与余额明细（只读 GET：acc-score + wallet，直连查，不落盘）
    Actions 管理
        三边对数（本地 / 镜像 / 线上 secret）
        同步（本地账号库 → 镜像 → 仓库 secret ILIFE798_ACCOUNTS）
        镜像单条增删 / 只上传镜像
        触发「查积分」workflow 并取回 points.json 结果
        （不提供触发跑批：那是跑批功能，已经去掉了）

用法
    python ilife798_actions.py                 # 交互菜单
    python ilife798_actions.py list            # 账号清单
    python ilife798_actions.py info            # 积分 + 钱包（联网只读）
    python ilife798_actions.py add --uid X --app-token T --expires 2026-12-31
    python ilife798_actions.py login --phone 13800000000 --both
    python ilife798_actions.py delete --key 13800000000
    python ilife798_actions.py quota --key 13800000000 --expires +30d
    python ilife798_actions.py channel --key 13800000000 --add-mini TOKEN
    python ilife798_actions.py status          # Actions 三边对数
    python ilife798_actions.py sync            # 本地 → 镜像 → secret
    python ilife798_actions.py push            # 只上传镜像
    python ilife798_actions.py actions-add --uid X
    python ilife798_actions.py actions-remove --uid X
    python ilife798_actions.py points          # 触发 Actions 查积分并取结果
    python ilife798_actions.py selftest        # 离线自检

账号库默认 C:/ilife798/accounts.json，Actions 镜像默认 C:/ilife798/action-accounts.json，
换目录用 ILIFE798_DATA_DIR；本程序不会碰 balance-state.json 之类的跑批基线。
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import Dict, List, Optional, Tuple

import ilife798_account_info as info
import ilife798_action as action
import ilife798_api as api
import ilife798_captcha as captcha
import ilife798_quota as quota
import ilife798_store as store
import ilife798_sync as sync_client

TITLE = "ilife798tools-actions-manager"
DESCRIPTION = "账号管理 + GitHub Actions 管理（不含本地跑批）"

HERE = os.path.dirname(os.path.abspath(__file__))

# 终端宽度排版沿用账号总览那一套，别在这里再写一份 CJK 宽度算法
_width = info.display_width
_pad = info.pad_cell
_clip = info.clip_text
_num = info.cell_text


# ---------------------------------------------------------------- 小工具


def version() -> str:
    """VERSION 文件由发版脚本写入；源码目录里跑就是「dev」。"""
    for name in ("VERSION", os.path.join(os.pardir, "VERSION")):
        path = os.path.join(HERE, name)
        try:
            with open(path, "r", encoding="utf-8") as handle:
                text = handle.read().strip()
            if text:
                return text
        except OSError:
            continue
    return "dev"


def ask(prompt: str, default: str = "") -> str:
    """读一行输入；EOF/Ctrl-C 当成「空」处理，菜单不会因为管道输入直接崩。"""
    suffix = " [%s]" % default if default else ""
    try:
        raw = input("%s%s> " % (prompt, suffix))
    except (EOFError, KeyboardInterrupt):
        return ""
    raw = raw.strip()
    return raw or default


def pause() -> None:
    try:
        input("\n回车返回菜单> ")
    except (EOFError, KeyboardInterrupt):
        raise SystemExit(0)


def account_path(path: Optional[str] = None) -> str:
    """账号库路径：显式 --file > ILIFE798_DATA_DIR > C:/ilife798/accounts.json。"""
    return sync_client.accounts_path(path or None)


def load_accounts(path: Optional[str] = None) -> List[Dict[str, object]]:
    return store.read_entries(account_path(path))


def mask_phone(value: str) -> str:
    return store.phone_display_value(value)


def entry_line(index: int, entry: Dict[str, object]) -> str:
    """账号清单一行：序号 名字 手机 通道 到期 剩余。"""
    label = _clip(str(entry.get("name") or entry.get("uid") or "账号"), 18)
    phone = mask_phone(str(entry.get("phone") or ""))
    return "%2d  %s  %s  %s  %s  %s" % (
        index,
        _pad(label, 18),
        _pad(phone, 14),
        _pad(store.channel_summary(entry), 10),
        _pad(str(entry.get("expires_at") or "不过期"), 14),
        _days_left_text(entry),
    )


def _days_left_text(entry: Dict[str, object]) -> str:
    """还剩几天；没有到期日写「不过期」，已过期写「已过期」。"""
    days = quota.days_left(entry)
    if days is None:
        return "不过期"
    if days < 0:
        return "已过期 %d 天" % (-days)
    return "剩 %d 天" % days


def _match_one(entries: List[Dict[str, object]], key: str) -> Optional[Dict[str, object]]:
    """按 uid / 名字 / 手机号找第一条命中的（只读预览用）。"""
    hits = store.match_entries(entries, key)
    return entries[hits[0]] if hits else None


def _quota_only(text: str) -> str:
    """store.set_quota 给的是 quota_text（带「今日已跑/可跑」）；本程序不跑批，只留到期那半句。"""
    return str(text).split(" · ")[0]


HEADER = "  #  账号                手机            通道        到期日        状态"
RULE = "-" * len(HEADER)


def print_accounts(entries: List[Dict[str, object]]) -> None:
    print(HEADER)
    print(RULE)
    for index, entry in enumerate(entries, 1):
        print(entry_line(index, entry))
    print(RULE)
    print("共 %d 个账号｜App 通道 %d · 小程序通道 %d · 无凭证 %d" % (
        len(entries),
        len([e for e in entries if str(e.get("app_token") or "").strip()]),
        len([e for e in entries if str(e.get("mini_token") or "").strip()]),
        len([e for e in entries if store.channel_summary(e) == "无"]),
    ))


# ---------------------------------------------------------------- 账号：清单 / 积分


def do_list(path: Optional[str] = None) -> int:
    entries = load_accounts(path)
    print("账号库：%s" % account_path(path))
    if not entries:
        print("（空：先 [4] 录入 或 [5] 手机号登录）")
        return 0
    print_accounts(entries)
    return 0


def _match_filter(entries: List[Dict[str, object]], text: str) -> List[Dict[str, object]]:
    """--names 用的简单筛选：逗号分隔，命中 名字 / uid / 手机号 任一即可。"""
    keys = [part.strip() for part in (text or "").split(",") if part.strip()]
    if not keys:
        return entries
    picked = []
    for entry in entries:
        haystack = [str(entry.get(field) or "") for field in ("name", "uid", "phone")]
        if any(key == value or key in value for key in keys for value in haystack):
            picked.append(entry)
    return picked


def do_info(path: Optional[str] = None, names: str = "", workers: int = 3) -> int:
    """积分 + 钱包明细：两条只读 GET，直连查，不缓存、不写基线。"""
    entries = _match_filter(load_accounts(path), names)
    if not entries:
        print("没有可查的账号（账号库为空或 --names 没命中）")
        return 1
    gateway, app_salt, mini_salt = api.resolve_secrets()
    print("查 %d 个账号（只读 GET：acc-score + wallet）…" % len(entries))

    def factory(_account: Dict[str, object]):
        return api.Client(gateway, app_salt, mini_salt)

    results = info.check_accounts(factory, entries, workers=workers)
    for line in info.format_table(results):
        print(line)
    print()
    print(info.summary_line(results))
    return 0 if any(r.get("available") is not None or r.get("wallet_total") is not None for r in results) else 1


# ---------------------------------------------------------------- 账号：录入 / 登录


def do_add(args) -> int:
    path = account_path(args.file)
    entries = store.read_entries(path)
    expires = (args.expires or "").strip()
    if not args.allow_unlimited:
        ok, expires, note = quota.resolve_expiry(expires, False)
        if not ok:
            print(note)
            return 1
        print("配额：%s" % note)
    else:
        expires = ""
        print("配额：不过期（--allow-unlimited 显式放行）")
    try:
        result = store.upsert_entry(entries, args.name, args.uid, args.app_token,
                                    args.mini_token, expires=expires,
                                    require_expiry=not args.allow_unlimited)
    except store.QuotaRequired as exc:
        print("新账号必须给到期日：%s" % exc)
        return 1
    if args.phone:
        found = store.find_entry(entries, args.uid)
        if found is not None:
            found["phone"] = args.phone.strip()
            found.setdefault("name", args.phone.strip())
    store.save_entries(path, entries)
    print("%s %s（账号库现 %d 条）→ %s" % (
        "+ 新增" if result == "added" else "~ 合并", args.name or args.uid, len(entries), path))
    return 0


def do_add_interactive(path: Optional[str] = None) -> int:
    target = account_path(path)
    entries = store.read_entries(target)
    print("当前账号库：%s（%d 条）" % (target, len(entries)))
    wrote = 0
    while True:
        print()
        name = ask("账号名（空 = 结束录入）", "")
        if not name:
            break
        uid = ask("uid（签名要用后 8 位，必填）", "")
        if not uid:
            print("  uid 为空这条会被过滤，先跳过")
            continue
        phone = ask("手机号（可空，用于打码显示）", "")
        app_token = ask("app_token（App 通道 1,1，可空）", "")
        mini_token = ask("mini_token（小程序通道 1,5，可空）", "")
        if not app_token and not mini_token:
            print("  两个 token 都空，任何通道都用不了，先跳过")
            continue
        ok, expires, note = quota.ask_required_expiry(ask, "到期日（必填：2026-12-31 / 30 = 30 天 / +30d）")
        if not ok:
            print("  %s，这条先跳过（新账号必须有到期日）" % note)
            continue
        result = store.upsert_entry(entries, name, uid, app_token, mini_token, expires=expires)
        if phone:
            found = store.find_entry(entries, uid)
            if found is not None:
                found["phone"] = phone
        store.save_entries(target, entries)
        wrote += 1
        print("  %s %s（现 %d 条）" % ("+ 新增" if result == "added" else "~ 合并", name, len(entries)))
    if wrote:
        print("\n已写入 %s（%d 条）" % (target, len(entries)))
        print("提示：Actions 侧也要这批号的话，跑 [a] → [2] 同步")
    else:
        print("没有录入任何账号，文件未改动")
    return 0


def _captcha_ask(client: api.Client, label: str) -> Tuple[str, str]:
    """拉一张图形码，弹小窗（没有窗口就终端画字），返回 (captcha_key, 图形码)。"""
    import tempfile

    key = client.new_captcha_key()
    png = client.fetch_captcha(key)
    saved = os.path.join(tempfile.gettempdir(), "ilife798-captcha-%s.png" % ("mini" if "小程序" in label else "app"))
    try:
        with open(saved, "wb") as handle:
            handle.write(png)
        print("图形验证码：%s（%d 字节，captcha-key=%s）" % (saved, len(png), key))
    except OSError as exc:
        print("验证码图片保存失败：%s" % exc)
    answered = None
    try:
        import ilife798_captcha_gui as gui
        if gui.available():
            answered = gui.ask_captcha(png, key=key, label="%s 图形验证码" % label)
    except Exception as exc:
        print("（验证码窗口不可用：%s，改用终端）" % exc)
    if answered:
        return str(answered.get("key") or key), str(answered.get("code") or "")
    try:
        captcha.display(png, saved_path=saved, label="%s 图形验证码" % label)
    except Exception as exc:
        print("（终端画图失败：%s，直接打开 %s 看）" % (exc, saved))
    return key, ask("%s 看图输入图形码" % label, "")


def login_channel(client: api.Client, phone: str, is_mini: bool, target: str,
                  name: str = "", expires: str = "", graph: str = "",
                  key: str = "", sms: str = "") -> Tuple[bool, str]:
    """一个通道的完整登录：图形码 → 短信 → token → 写账号库。"""
    label = "小程序 1,5" if is_mini else "App 1,1"
    if not graph:
        key, graph = _captcha_ask(client, label)
        if not graph:
            return False, "没有输入图形码"
    try:
        resp = client.send_sms_code(phone, graph, key, is_mini)
    except Exception as exc:
        return False, "发送短信失败：%s" % exc
    if resp.get("code") != api.CODE_OK:
        return False, "发送短信被拒：%s" % (resp.get("msg") or resp)
    print("短信已发到 %s" % phone)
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
    entries = store.read_entries(target)
    existed = store.find_entry(entries, uid) is not None or any(
        str(item.get("phone") or "").strip() == phone or str(item.get("name") or "").strip() == phone
        for item in entries
    )
    try:
        changed = store.upsert_entry(entries, name or phone, uid,
                                     "" if is_mini else token, token if is_mini else "",
                                     expires=expires, overwrite=True, require_expiry=not existed)
    except store.QuotaRequired as exc:
        return False, "新账号必须先给到期日（--expires）：%s" % exc
    store.save_entries(target, entries)
    found = store.find_entry(entries, uid)
    if found is not None and not found.get("phone"):
        found["phone"] = phone
        store.save_entries(target, entries)
    tag = {"added": "新增", "merged": "合并", "updated": "覆盖旧 token"}.get(changed, changed)
    tail = ("到期 %s" % expires) if expires else ("沿用原到期日" if existed else "不过期")
    return True, "uid=%s  token=%s  %s · %s（共 %d 条）" % (
        uid, store.mask_token(token), tag, tail, len(entries))


def do_login(args) -> int:
    target = account_path(args.file)
    gateway, app_salt, mini_salt = api.resolve_secrets(args.gateway, args.app_salt, args.mini_salt)
    client = api.Client(gateway, app_salt, mini_salt)
    phone = (args.phone or "").strip() or ask("手机号", "")
    if not phone:
        print("没有手机号，未登录")
        return 1

    expires = (args.expires or "").strip()
    known = quota.phone_known(target, phone)
    if expires:
        ok, expires, note = quota.resolve_expiry(expires, args.allow_unlimited)
        if not ok:
            print(note)
            return 1
        print("配额：%s" % note)
    elif known:
        print("配额：沿用该手机号原有的到期日（老号重登不重填）")
    elif args.allow_unlimited:
        expires = ""
        print("配额：不过期（--allow-unlimited 显式放行）")
    elif sys.stdin.isatty():
        ok, expires, note = quota.ask_required_expiry(ask, "到期日（必填：2026-12-31 / 30 = 30 天 / +30d）")
        if not ok:
            print("%s，本次未登录" % note)
            return 1
        print("配额：%s" % note)
    else:
        print("新号码需要 --expires（YYYY-MM-DD / 30 / +30d）")
        return 1

    # App 通道先登，小程序第二；两个通道各一条短信，不是拿一个码换两个 token
    channels: List[bool] = [False, True] if args.both else ([True] if args.mini else [False])
    ok_any = False
    for is_mini in channels:
        label = "小程序 1,5" if is_mini else "App 1,1"
        print("\n=== %s 登录 %s ===" % (label, phone))
        ok, message = login_channel(
            client, phone, is_mini, target, name=args.name, expires=expires,
            graph=args.graph_code if not is_mini else args.graph_code2,
            key=args.captcha_key if not is_mini else args.captcha_key2,
            sms=args.sms_code if not is_mini else args.sms_code2,
        )
        print(("  ok  " if ok else "  失败 ") + message)
        ok_any = ok_any or ok
    if ok_any:
        print("\ntoken 已写进 %s" % target)
        print("提示：Actions 侧要换新 token，跑 [a] → [2] 同步")
    return 0 if ok_any else 1


def do_login_interactive(path: Optional[str] = None) -> int:
    phone = ask("手机号", "")
    if not phone:
        return 0
    pick = ask("通道 1=App  2=小程序  3=两个都登（各一条短信）", "3").strip()
    if pick in ("3", "both", "两个都登", "两个都要"):
        both, mini = True, False
    elif pick == "2":
        both, mini = False, True
    else:
        both, mini = False, False
    target = account_path(path)
    print("登录成功后 token 自动写进：%s（同 uid 覆盖旧 token）" % target)
    gateway, app_salt, mini_salt = api.resolve_secrets()
    client = api.Client(gateway, app_salt, mini_salt)
    expires = ""
    if quota.phone_known(target, phone):
        answer = ask("要改到期日吗（回车=保持原值；2026-12-31 / 30 = 30 天）", "")
        if answer:
            ok, parsed, note = quota.parse_expiry(answer)
            if ok and parsed:
                expires = parsed
                print("配额：到期 %s（%s）" % (expires, note))
            else:
                print("没看懂：%s，保持原值" % note)
    else:
        ok, expires, note = quota.ask_required_expiry(ask, "到期日（必填：2026-12-31 / 30 = 30 天 / +30d）")
        if not ok:
            print("%s，本次未登录" % note)
            return 0
        print("配额：%s" % note)
    channels = [False, True] if both else [mini]
    for is_mini in channels:
        label = "小程序 1,5" if is_mini else "App 1,1"
        print("\n=== %s 登录 %s ===" % (label, phone))
        ok, message = login_channel(client, phone, is_mini, target, name=phone, expires=expires)
        print(("  ok  " if ok else "  失败 ") + message)
    return 0


# ---------------------------------------------------------------- 账号：删除 / 配额 / 通道


def do_delete(args) -> int:
    path = account_path(getattr(args, "file", None))
    key = (getattr(args, "key", "") or "").strip() or ask("要删的 uid / 名字 / 手机号", "")
    if not key:
        print("没有指定要删的账号")
        return 1
    preview = store.delete_entries(path, key, dry_run=True)
    if not preview["removed"]:
        print("账号库里找不到「%s」" % key)
        return 1
    print("将删除 %d 条：%s（剩 %d 条）" % (
        preview["removed"], "、".join(preview["matched"]), preview["kept"]))
    if not getattr(args, "yes", False):
        if ask("确认删除？(y/N)", "n").lower() not in ("y", "yes"):
            print("已取消")
            return 0
    result = store.delete_entries(path, key, dry_run=False)
    print("已删除 %d 条（账号库现 %d 条）→ %s" % (result["removed"], result["kept"], path))
    print("提示：Actions 镜像里还在的话，去 [a] 里删掉，或同步时加 --prune")
    return 0


def do_quota(args) -> int:
    path = account_path(getattr(args, "file", None))
    key = getattr(args, "key", None) or ask("账号（uid / 名字 / 手机号）", "")
    if not key:
        return 0
    clear = bool(getattr(args, "clear", False))
    expires = (getattr(args, "expires", "") or "").strip()
    if not clear and not expires:
        entries = store.read_entries(path)
        found = _match_one(entries, key)
        current = quota.expiry_text(found) if found else "-"
        print("当前到期：%s（%s）" % (current, _days_left_text(found or {})))
        expires = ask("新的到期日（2026-12-31 / 30 = 30 天 / clear = 改回不过期）", "")
        if expires.lower() in ("clear", "none", "不过期", "-"):
            clear, expires = True, ""
        elif not expires:
            print("没有改动")
            return 0
        ok, parsed, note = quota.parse_expiry(expires)
        if not ok:
            print(note)
            return 1
        expires = parsed
        print("配额：到期 %s（%s）" % (expires, note))
    if not clear:
        ok, expires, note = quota.parse_expiry(expires)
        if not ok:
            print(note)
            return 1
    result = store.set_quota(path, key, expires=expires, clear=clear)
    if not result["changed"]:
        print("账号库里找不到「%s」" % key)
        return 1
    for index, name in enumerate(result["matched"]):
        print("%s：%s → %s" % (name, _quota_only(result["before"][index]), _quota_only(result["after"][index])))
    return 0


def do_channel(args) -> int:
    path = account_path(getattr(args, "file", None))
    key = getattr(args, "key", None) or ask("账号（uid / 名字 / 手机号）", "")
    if not key:
        return 0
    add: Dict[str, str] = {}
    if getattr(args, "add_app", ""):
        add["app"] = args.add_app
    if getattr(args, "add_mini", ""):
        add["mini"] = args.add_mini
    clear: List[str] = list(getattr(args, "clear", []) or [])
    if not add and not clear:
        # 交互式：先看当前通道，再问补还是删
        entries = store.read_entries(path)
        found = _match_one(entries, key)
        if found is not None:
            print("当前通道：%s（App=%s，小程序=%s）" % (
                store.channel_summary(found),
                store.mask_token(str(found.get("app_token") or "")) or "-",
                store.mask_token(str(found.get("mini_token") or "")) or "-"))
        choice = ask("补通道(1=App 2=小程序 3=两个) / 删通道(4=App 5=小程序 6=两个) / 回车=取消", "")
        token = ""
        if choice in ("1", "2", "3"):
            token = ask("新的 token", "")
            if not token:
                print("没有 token，未改动")
                return 0
            if choice == "3":
                add = {"app": token, "mini": token}
            else:
                add = {"app": token} if choice == "1" else {"mini": token}
        elif choice in ("4", "5", "6"):
            clear = [{"4": "app", "5": "mini", "6": "both"}[choice]]
        else:
            print("未改动")
            return 0
    try:
        result = store.set_channel(path, key, add=add, clear=clear)
    except ValueError as exc:
        print(str(exc))
        return 1
    if not result["changed"]:
        print("账号库里找不到「%s」" % key)
        return 1
    for index, name in enumerate(result["matched"]):
        print("%s：%s → %s" % (name, result["before"][index], result["after"][index]))
    for name, label in result["added"]:
        print("  补充 %s 的 %s" % (name, label))
    for name, label in result["cleared"]:
        print("  删除 %s 的 %s" % (name, label))
    return 0


# ---------------------------------------------------------------- Actions


def do_status(args) -> int:
    result = action.status(local_file=getattr(args, "local", None) or None,
                           mirror_file=getattr(args, "file", None) or None,
                           repo=getattr(args, "repo", None), secret=getattr(args, "secret", None),
                           log=print)
    print()
    print("本地账号库：%s（%d 条）" % (result["local_path"], result["local_count"]))
    print("Actions 镜像：%s（%d 条）" % (result["mirror_path"], result["mirror_count"]))
    print("线上 secret ：%s%s" % (
        "已配置" if result["remote_exists"] else "没配",
        (" · 更新时间 %s" % result["remote_updated_at"]) if result["remote_updated_at"] else ""))
    print("差异：待加入 %d · 待更新 %d · 镜像独有 %d" % (
        len(result["added"]), len(result["changed"]), len(result["removed"])))
    for label, key in (("待加入", "added"), ("待更新", "changed"), ("镜像独有", "removed")):
        for uid in result[key]:
            print("  %s %s" % (label, uid))
    if not result["ok"] and result["error"]:
        print("注意：%s" % result["error"])
    return 0 if result["ok"] else 1


def do_sync(args) -> int:
    result = action.sync(local_file=getattr(args, "local", None) or None,
                         mirror_file=getattr(args, "file", None) or None,
                         prune=getattr(args, "prune", False),
                         push=not getattr(args, "no_push", False),
                         dry_run=getattr(args, "dry_run", False), log=print)
    if not result["ok"]:
        print("同步失败：%s" % result.get("error"))
        return 1
    print("完成：镜像 %d 条（新增 %d · 更新 %d%s）%s" % (
        result["total"], result["added"], result["changed"],
        (" · 去掉 %d" % result["dropped"]) if result.get("dropped") else "",
        " · 已上传" if result.get("pushed") else ""))
    return 0


def do_push(args) -> int:
    result = action.push_mirror(mirror_file=getattr(args, "file", None) or None,
                                repo=getattr(args, "repo", None), secret=getattr(args, "secret", None),
                                dry_run=getattr(args, "dry_run", False), log=print)
    if not result["ok"]:
        print("上传失败：%s" % result.get("error"))
        return 1
    print("已上传 %s 个号（%s 字节）" % (result.get("with_token"), result.get("bytes")))
    return 0


def do_actions_add(args) -> int:
    result = action.add_account(args.uid, local_file=getattr(args, "local", None) or None,
                                mirror_file=getattr(args, "file", None) or None, log=print)
    if not result["ok"]:
        print("失败：%s" % result["error"])
        return 1
    return 0


def do_actions_remove(args) -> int:
    result = action.remove_account(args.uid, mirror_file=getattr(args, "file", None) or None, log=print)
    if not result["ok"]:
        print("失败：%s" % result["error"])
        return 1
    return 0


def do_points(args) -> int:
    result = action.points(names=getattr(args, "names", ""), workers=getattr(args, "workers", 3),
                           repo=getattr(args, "repo", None), wait=not getattr(args, "no_wait", False),
                           timeout_s=getattr(args, "timeout", 1800), poll_s=getattr(args, "poll", 10),
                           fetch=not getattr(args, "no_fetch", False),
                           target_dir=getattr(args, "out", "") or None, log=print)
    if not result["ok"]:
        print("失败：%s" % result["error"])
        return 1
    table = action.format_points(result.get("payload"))
    if table:
        print()
        for line in table:
            print(line)
    if result.get("path"):
        print("\n结果文件：%s" % result["path"])
    if not table and result.get("run_id"):
        print("\n去 Actions 看这次运行：run %s" % result["run_id"])
    return 0


def show_last_points() -> int:
    """看最近一次下载到本地的 points.json（目录名就是 run id）。"""
    import json

    root = action.points_dir()
    if not os.path.isdir(root):
        print("还没有本地结果；先跑 [5] 触发一次查积分")
        return 1
    runs = sorted([name for name in os.listdir(root) if name.isdigit()], key=int, reverse=True)
    if not runs:
        print("还没有本地结果；先跑 [5] 触发一次查积分")
        return 1
    path = os.path.join(root, runs[0], action.POINTS_FILE)
    if not os.path.exists(path):
        print("最近一次（run %s）没留下 %s" % (runs[0], action.POINTS_FILE))
        return 1
    try:
        with open(path, encoding="utf-8") as handle:
            payload = json.load(handle)
    except Exception as exc:
        print("读不了 %s：%s" % (path, exc))
        return 1
    for line in action.format_points(payload):
        print(line)
    print("\n来源：%s" % path)
    return 0


def actions_menu() -> None:
    while True:
        print()
        print("=== Actions 管理（仓库 secret 快照）===")
        print(" [1] 三边对数（本地 / 镜像 / 线上）")
        print(" [2] 同步本地 → 镜像 → Actions")
        print(" [3] 把某个号加进镜像")
        print(" [4] 从镜像删掉某个号")
        print(" [5] 触发查积分 workflow（等结果并取回）")
        print(" [6] 看最近一次查积分结果")
        print(" [0] 返回")
        choice = ask("选择", "0").lower()
        if choice in ("0", "q", ""):
            return
        if choice == "1":
            do_status(argparse.Namespace(local=None, file=None, repo=None, secret=None))
        elif choice == "2":
            do_sync(argparse.Namespace(local=None, file=None, prune=False, no_push=False, dry_run=False))
        elif choice == "3":
            selector = ask("uid / 名字 / 手机号", "")
            if selector:
                do_actions_add(argparse.Namespace(uid=selector, local=None, file=None))
        elif choice == "4":
            selector = ask("要删的 uid / 名字 / 手机号", "")
            if selector:
                do_actions_remove(argparse.Namespace(uid=selector, file=None))
        elif choice == "5":
            names = ask("只查指定账号（回车=全部）", "")
            do_points(argparse.Namespace(names=names, workers=3, repo=None, no_wait=False,
                                         timeout=1800, poll=10, no_fetch=False, out=""))
        elif choice == "6":
            show_last_points()
        else:
            print("没有这个选项：%s" % choice)
        pause()


# ---------------------------------------------------------------- 交互菜单


def menu() -> int:
    source = ""
    while True:
        try:
            entries = load_accounts(source)
        except Exception as exc:
            entries = []
            print("账号库读不了：%s" % exc)
        print()
        print("=== %s %s ===" % (TITLE, version()))
        print("%s" % DESCRIPTION)
        print("账号库：%s（%d 条）" % (account_path(source), len(entries)))
        print(" [1] 账号清单                [2] 积分与余额明细（联网只读）")
        print(" [3] 配额与到期              [4] 录入账号")
        print(" [5] 手机号登录              [6] 删除账号")
        print(" [7] 修改到期日              [8] 补 / 删通道")
        print(" [9] 换账号源                [a] Actions 管理")
        print(" [s] 自检                    [0] 退出")
        choice = ask("选择", "0").lower()
        try:
            if choice in ("0", "q", ""):
                return 0
            if choice == "1":
                do_list(source)
            elif choice == "2":
                do_info(source, ask("只查指定账号（逗号分隔，回车=全部）", ""),
                        int(ask("并发数", "3") or 3))
            elif choice == "3":
                print("账号库：%s" % account_path(source))
                for index, entry in enumerate(entries, 1):
                    print("%2d  %s  %s  %s" % (
                        index, _pad(_clip(str(entry.get("name") or entry.get("uid") or "账号"), 18), 18),
                        _pad(quota.expiry_text(entry), 22), _days_left_text(entry)))
            elif choice == "4":
                do_add_interactive(source)
            elif choice == "5":
                do_login_interactive(source)
            elif choice == "6":
                do_delete(argparse.Namespace(key="", file=source))
            elif choice == "7":
                do_quota(argparse.Namespace(key="", expires="", clear=False, file=source))
            elif choice == "8":
                do_channel(argparse.Namespace(key="", add_app="", add_mini="", clear=[], file=source))
            elif choice == "9":
                new = ask("新的账号库路径（回车保持）", source or "")
                source = new
            elif choice == "a":
                actions_menu()
                continue
            elif choice == "s":
                do_selftest(argparse.Namespace(quiet=False))
            else:
                print("没有这个选项：%s" % choice)
        except SystemExit:
            raise
        except KeyboardInterrupt:
            print("\n已中断")
            return 0
        pause()


# ---------------------------------------------------------------- 自检


def do_selftest(args) -> int:
    """离线自检：签名、账号读写、配额解析、镜像合并、只读约束。"""
    quiet = bool(getattr(args, "quiet", False))
    failures: List[str] = []

    def check(label: str, got, want) -> None:
        if got != want:
            failures.append("%s：got %r want %r" % (label, got, want))
            if not quiet:
                print("FAIL %s（got %r，want %r）" % (label, got, want))
        elif not quiet:
            print("ok   %s" % label)

    import tempfile

    check("md5('')", api.md5(""), "d41d8cd98f00b204e9800998ecf8427e")
    salt = "AbCdEfGhIjKlMnOpQrStUvWxYz12345"
    check("login sign", api.sign_login("13800000000", "1234", salt),
          api.md5("authCode=1234&un=13800000000" + salt))
    check("token_pairs 去重", api.token_pairs({"app_token": "t", "mini_token": "t"}), [("t", True)])
    check("token_pairs 双通道", api.token_pairs({"app_token": "a", "mini_token": "m"}),
          [("a", True), ("m", False)])

    # 只读约束：这个程序不许出现任何写分数的入口
    for banned in ("execute_mission", "sign_in", "send_score", "_post_score_send"):
        check("Client 无 %s" % banned, hasattr(api.Client, banned), False)

    tmp = tempfile.mkdtemp(prefix="am-selftest-")
    path = os.path.join(tmp, "accounts.json")
    entries: List[Dict[str, object]] = []
    check("upsert 新增", store.upsert_entry(entries, "A", "uid-a", "at", "mt", expires="2026-12-31"), "added")
    check("upsert 合并", store.upsert_entry(entries, "A", "uid-a", "at2", "", expires="2026-12-31"), "merged")
    check("upsert 条件覆盖", store.upsert_entry(entries, "A", "uid-a", "at3", "", expires="",
                                                overwrite=True), "updated")
    store.save_entries(path, entries)
    check("落盘回读条数", len(store.read_entries(path)), 1)
    check("token 被覆盖", store.read_entries(path)[0].get("app_token"), "at3")
    try:
        store.upsert_entry([], "B", "uid-b", "t", "", expires="")
        check("新号必须给到期日", "没抛", "抛 QuotaRequired")
    except store.QuotaRequired:
        check("新号必须给到期日", "抛 QuotaRequired", "抛 QuotaRequired")
    check("set_quota", _quota_only(store.set_quota(path, "uid-a", expires="2027-01-31")["after"][0]).startswith("2027-01-31"),
          True)
    check("set_channel 补", store.set_channel(path, "uid-a", add={"mini": "m2"})["after"], ["App+小程序"])
    check("set_channel 删", store.set_channel(path, "uid-a", clear=["app"])["after"], ["小程序"])
    check("delete", store.delete_entries(path, "uid-a")["removed"], 1)

    check("parse_expiry 天数", quota.parse_expiry("30")[0], True)
    check("parse_expiry 绝对", quota.parse_expiry("2026-12-31")[1], "2026-12-31")
    check("expiry_text 不过期", quota.expiry_text({}), "不过期")
    check("days_left 不过期", quota.days_left({}), None)

    local = [{"uid": "1", "app_token": "a"}, {"uid": "2", "app_token": "b"}]
    mirror = [{"uid": "1", "app_token": "x"}, {"uid": "3", "app_token": "c"}]
    check("diff", action.diff_entries(local, mirror),
          {"added": ["2"], "removed": ["3"], "changed": ["1"]})
    merged, stats = action.merge_entries(local, mirror, prune=False)
    check("merge 保留镜像独有", [e["uid"] for e in merged], ["1", "3", "2"])
    check("merge 用本地覆盖", stats["changed"], 1)
    merged_pruned, _ = action.merge_entries(local, mirror, prune=True)
    check("merge --prune 去掉镜像独有", [e["uid"] for e in merged_pruned], ["1", "2"])

    rows = info.format_table([{
        "label": "A", "channel": "app", "available": 10, "accumulated": 20,
        "cash": 0.02, "gift": 0.0, "wallet_total": 0.02, "wallet_name": "钱包",
        "points_missing": False, "points_source": "", "error": "",
    }])
    check("积分表格有表头", rows[0].startswith("账号"), True)
    check("积分汇总行", info.summary_line([{"available": 10, "accumulated": 20, "wallet_total": 0.02}]).startswith("共 1 个账号"), True)

    choices = command_choices()
    for command in ("list", "info", "add", "login", "delete", "quota", "channel",
                    "status", "sync", "push", "actions-add", "actions-remove", "points", "selftest"):
        check("子命令 %s 存在" % command, command in choices, True)
    check("没有跑批子命令", "batch" in choices, False)
    # 模块级残留检查：跑批相关的入口不该被这个包带进来
    for module_name in ("ilife798_batch", "ilife798_pc", "ilife798_reports", "ilife798_power"):
        check("不依赖 %s" % module_name, module_name in sys.modules, False)

    if failures:
        print("\n自检失败 %d 项" % len(failures))
        return 1
    print("\n全部通过（%s %s，离线）" % (TITLE, version()))
    return 0


# ---------------------------------------------------------------- CLI


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ilife798_actions", description="%s —— %s" % (TITLE, DESCRIPTION))
    parser.add_argument("--version", action="version", version="%s %s" % (TITLE, version()))
    sub = parser.add_subparsers(dest="command")

    def common(node, with_repo: bool = False) -> None:
        node.add_argument("--file", default="", help="账号库 / 镜像文件（动作同名参数含义按子命令）")
        if with_repo:
            node.add_argument("--repo", default=sync_client.DEFAULT_REPO, help="owner/name")
            node.add_argument("--secret", default=sync_client.DEFAULT_SECRET, help="secret 名")

    li = sub.add_parser("list", help="账号清单")
    common(li)

    inf = sub.add_parser("info", help="积分 + 钱包明细（联网只读）")
    common(inf)
    inf.add_argument("--names", default="", help="只查这些账号（名字 / uid / 手机号，逗号分隔）")
    inf.add_argument("--workers", type=int, default=3, help="并发数（默认 3）")

    ad = sub.add_parser("add", help="录入账号（同 uid 只补空 token）")
    common(ad)
    ad.add_argument("--name", default="")
    ad.add_argument("--phone", default="")
    ad.add_argument("--uid", default="")
    ad.add_argument("--app-token", dest="app_token", default="")
    ad.add_argument("--mini-token", dest="mini_token", default="")
    ad.add_argument("--expires", default="", help="到期日（2026-12-31 / 30 / +30d）")
    ad.add_argument("--allow-unlimited", dest="allow_unlimited", action="store_true",
                    help="显式建一条不过期的号")

    lo = sub.add_parser("login", help="手机号验证码登录，token 直接写进账号库")
    common(lo)
    lo.add_argument("--phone", default="")
    lo.add_argument("--name", default="")
    lo.add_argument("--mini", action="store_true", help="只登小程序通道 1,5")
    lo.add_argument("--both", action="store_true", help="两个通道各登一次（各一条短信）")
    lo.add_argument("--captcha-key", default="", help="第 1 轮图形码 key")
    lo.add_argument("--graph-code", default="", help="第 1 轮图形码")
    lo.add_argument("--sms-code", default="", help="第 1 轮短信码")
    lo.add_argument("--captcha-key2", default="", help="第 2 轮图形码 key")
    lo.add_argument("--graph-code2", default="", help="第 2 轮图形码")
    lo.add_argument("--sms-code2", default="", help="第 2 轮短信码")
    lo.add_argument("--expires", default="", help="到期日（新号必填）")
    lo.add_argument("--allow-unlimited", dest="allow_unlimited", action="store_true")
    lo.add_argument("--gateway", default="")
    lo.add_argument("--app-salt", dest="app_salt", default="")
    lo.add_argument("--mini-salt", dest="mini_salt", default="")

    de = sub.add_parser("delete", help="删除账号（token 一起删）")
    common(de)
    de.add_argument("--key", default="", help="uid / 名字 / 手机号")
    de.add_argument("--yes", action="store_true", help="不确认，直接删")

    qu = sub.add_parser("quota", help="改到期日")
    common(qu)
    qu.add_argument("--key", default="", help="uid / 名字 / 手机号")
    qu.add_argument("--expires", default="", help="新的到期日（2026-12-31 / 30 / +30d）")
    qu.add_argument("--clear", action="store_true", help="改回不过期")

    ch = sub.add_parser("channel", help="补 / 删通道 token")
    common(ch)
    ch.add_argument("--key", default="", help="uid / 名字 / 手机号")
    ch.add_argument("--add-app", dest="add_app", default="", help="补 App 通道 token")
    ch.add_argument("--add-mini", dest="add_mini", default="", help="补小程序通道 token")
    ch.add_argument("--clear", action="append", default=[], help="删通道：app / mini / both（可重复）")

    st = sub.add_parser("status", help="Actions 三边对数（本地 / 镜像 / 线上）")
    common(st, with_repo=True)
    st.add_argument("--local", default="", help="本地账号库")

    sy = sub.add_parser("sync", help="本地 → 镜像 → secret")
    common(sy, with_repo=True)
    sy.add_argument("--local", default="")
    sy.add_argument("--prune", action="store_true", help="本地已删掉的号也从镜像去掉")
    sy.add_argument("--no-push", action="store_true", help="只写镜像，不上传")
    sy.add_argument("--dry-run", action="store_true", help="只算差异，不写不上传")

    pe = sub.add_parser("push", help="只上传镜像")
    common(pe, with_repo=True)
    pe.add_argument("--dry-run", action="store_true", help="只报会执行什么")

    aa = sub.add_parser("actions-add", help="把本地某个号加进镜像")
    common(aa, with_repo=True)
    aa.add_argument("--uid", required=True, help="uid / 名字 / 手机号")
    aa.add_argument("--local", default="")

    ar = sub.add_parser("actions-remove", help="从镜像删掉某个号")
    common(ar, with_repo=True)
    ar.add_argument("--uid", required=True, help="uid / 名字 / 手机号")

    pt = sub.add_parser("points", help="触发 Actions 查积分 workflow 并取回结果")
    common(pt, with_repo=True)
    pt.add_argument("--names", default="")
    pt.add_argument("--workers", type=int, default=3)
    pt.add_argument("--no-wait", action="store_true")
    pt.add_argument("--no-fetch", action="store_true")
    pt.add_argument("--timeout", type=int, default=1800)
    pt.add_argument("--poll", type=int, default=10)
    pt.add_argument("--out", default="")

    se = sub.add_parser("selftest", help="离线自检")
    se.add_argument("--quiet", action="store_true")
    return parser


def command_choices() -> List[str]:
    """子命令名（自检用；不碰 argparse 的私有结构）。"""
    return sorted(HANDLERS)


HANDLERS = {
    "list": lambda args: do_list(args.file or None),
    "info": lambda args: do_info(args.file or None, args.names, args.workers),
    "add": do_add,
    "login": do_login,
    "delete": do_delete,
    "quota": do_quota,
    "channel": do_channel,
    "status": do_status,
    "sync": do_sync,
    "push": do_push,
    "actions-add": do_actions_add,
    "actions-remove": do_actions_remove,
    "points": do_points,
    "selftest": do_selftest,
}


def _safe_stdio() -> None:
    """控制台编码放不下中文时退化成 ?，别让打印把命令搞挂（CI / 英文 Windows 常见）。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass


def main(argv: Optional[List[str]] = None) -> int:
    _safe_stdio()
    raw = list(sys.argv[1:] if argv is None else argv)
    if not raw:
        try:
            return menu()
        except KeyboardInterrupt:
            return 0
    args = build_parser().parse_args(raw)
    handler = HANDLERS.get(args.command)
    if handler is None:
        build_parser().print_help()
        return 2
    try:
        return handler(args)
    except KeyboardInterrupt:
        print("\n已中断")
        return 130


if __name__ == "__main__":
    sys.exit(main())
