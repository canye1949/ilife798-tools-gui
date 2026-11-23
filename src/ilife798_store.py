# -*- coding: utf-8 -*-
"""账号文件读写：读数组、按 uid 合并写入、原子落盘。

单独成模块的原因和 ilife798_quota 一样：多条入口都要写账号文件，而它们不能互相 import ——
    ilife798_menu.py   登录/录入账号
    ilife798_pc.py     login 子命令
    ilife798_launch.py 启动器
menu 已经 import batch，batch 不能再 import menu；把规则放这里，三边共用一份，
避免「菜单登录会存、命令行登录不存」这类实现漂移。

写入语义
    同 uid 存在：只补空字段；带 overwrite=True 时用新 token 覆盖旧的（重新登录就是为了换掉过期 token）
    新 uid：追加一条
    落盘前把旧文件复制成 .bak；写文件用 .tmp + os.replace，中途被杀不会留下半个 JSON
"""

from __future__ import annotations

import json
import os
import shutil
from typing import Dict, List, Optional

from ilife798_quota import EXPIRY_FIELD, RUNS_FIELD, quota_text

# 登录/录入默认写这里：和账号库是同一个文件，跑批不用再拼第二个来源。
# 老的 C:/ilife798/extra.json 仍然被启动器认（没有 accounts.json 时它顶上来），
# 但新写入一律走这个路径。
DEFAULT_ACCOUNT_FILE = "C:/ilife798/accounts.json"


def read_entries(path: str) -> List[Dict[str, object]]:
    """读账号数组；也接受 App 备份那种 {accounts: [...]} 对象。文件不存在返回空列表。"""
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if isinstance(data, dict) and isinstance(data.get("accounts"), list):
        data = data["accounts"]
    if not isinstance(data, list):
        raise ValueError("不是账号数组：%s" % path)
    return [dict(item) for item in data if isinstance(item, dict)]


def phone_display_value(phone: str, uid: str = "", mask: bool = True) -> str:
    """配额/删除这类界面上的「手机号」列：有手机号就打码显示，没有退回 uid 短串。

    mask=True（默认）打码成 138****0001，和账号总览 [2] 的「手机」列同一规则：
    列表只要认得出是哪个号就够，不必把整串手机号印在屏幕上。
    没有手机号的账号（老备份里常见）显示 uid 前 10 位 —— uid 是 16 位 hex，
    全串印出来比手机号还长，缩写反而好认。
    """
    phone = str(phone or "").strip()
    if phone:
        if mask and len(phone) > 7:
            return phone[:3] + "****" + phone[-4:]
        return phone
    uid = str(uid or "").strip()
    if not uid:
        return "-"
    return (uid[:10] + "…") if len(uid) > 10 else uid


def phone_display(entry: Dict[str, object], mask: bool = True) -> str:
    """按账号条目取「手机号」显示值（没有手机号就退回 uid 短串）。"""
    return phone_display_value(str(entry.get("phone") or ""), str(entry.get("uid") or ""), mask)


def find_entry(entries: List[Dict[str, object]], uid: str) -> Optional[Dict[str, object]]:
    uid = (uid or "").strip()
    if not uid:
        return None
    for entry in entries:
        if str(entry.get("uid") or "").strip() == uid:
            return entry
    return None


class QuotaRequired(ValueError):
    """新增账号没给可运行次数 —— 以前这种情况会写出一条「次数不限」的号。"""


def upsert_entry(
    entries: List[Dict[str, object]],
    name: str,
    uid: str,
    app_token: str,
    mini_token: str,
    expires: str = "",
    runs: Optional[int] = None,
    overwrite: bool = False,
    require_runs: bool = True,
) -> str:
    """同 uid 合并、新 uid 追加，返回 added / merged / updated。

    overwrite=False（默认，录入用）：只补空字段，不覆盖已有 token。
    overwrite=True（登录用）：本次拿到的非空 token 直接覆盖 —— 重新登录通常就是旧 token 失效了，
    留在文件里只会让跑批一直报会话过期。

    expires 非空时写入/刷到期日；runs 非 None 时写可运行次数；传空/None 不动已有值。

    require_runs=True（默认）：**新增**条目必须带 runs，否则抛 QuotaRequired。
    合并已有条目不受影响（老号重登不会因为没填次数就报错，也不会把原有次数抹掉）。
    确实要建一条不限次数的号，调用方显式传 require_runs=False（对应 --allow-unlimited）。
    """
    uid = (uid or "").strip()
    app_token = (app_token or "").strip()
    mini_token = (mini_token or "").strip()
    name = (name or "").strip()
    expires = (expires or "").strip()

    existing = find_entry(entries, uid)
    if existing is not None:
        touched = False
        for field, value in (("app_token", app_token), ("mini_token", mini_token)):
            if not value:
                continue
            if overwrite or not existing.get(field):
                existing[field] = value
                touched = True
        if name and not existing.get("name"):
            existing["name"] = name
            touched = True
        if expires:
            existing[EXPIRY_FIELD] = expires
        if runs is not None:
            existing[RUNS_FIELD] = runs
        return "updated" if (touched and overwrite) else "merged"

    if require_runs and runs is None:
        raise QuotaRequired(
            "新账号必须给可运行次数（runs_left）：%s" % (name or uid)
        )

    record: Dict[str, object] = {
        "name": name or uid,
        "uid": uid,
        "app_token": app_token,
        "mini_token": mini_token,
    }
    if expires:
        record[EXPIRY_FIELD] = expires
    if runs is not None:
        record[RUNS_FIELD] = runs
    entries.append(record)
    return "added"


def save_entries(path: str, entries: List[Dict[str, object]]) -> str:
    """原子写数组；写之前把旧文件留一份 .bak。返回实际写入路径。"""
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
    os.replace(tmp, path)
    return path


def label_of(entry: Dict[str, object]) -> str:
    """给人看的账号名：name → phone → uid，都没有就写「账号」。"""
    for key in ("name", "phone", "uid"):
        value = str(entry.get(key) or "").strip()
        if value:
            return value
    return "账号"


def match_entries(entries: List[Dict[str, object]], key: str) -> List[int]:
    """找要删的条目下标：先按 uid 精确，再按 name / phone 精确，最后按包含匹配。

    返回命中下标列表（可能多条），找不到返回空列表。删除前调用方应先拿它做预览。
    """
    key = (key or "").strip()
    if not key:
        return []
    for field in ("uid", "name", "phone"):
        hits = [i for i, entry in enumerate(entries) if str(entry.get(field) or "").strip() == key]
        if hits:
            return hits
    lowered = key.lower()
    for field in ("name", "phone"):
        hits = [i for i, entry in enumerate(entries)
                if lowered in str(entry.get(field) or "").lower()]
        if hits:
            return hits
    return []


def delete_entries(path: str, key: str, dry_run: bool = False) -> Dict[str, object]:
    """按 uid / 名字 / 手机号删账号（token 一起消失）。写前留 .bak。

    返回 {"path", "matched": [名字], "uids": [uid], "removed": 数量, "kept": 剩余条数,
    "dry_run": bool}。dry_run=True 只算不写，交互式确认前先用它预览。
    """
    result: Dict[str, object] = {
        "path": path, "matched": [], "uids": [], "removed": 0, "kept": 0, "dry_run": bool(dry_run),
    }
    path = os.path.normpath(path)
    if not key or not str(key).strip():
        return result
    entries = read_entries(path)
    indexes = sorted(set(match_entries(entries, str(key))))
    if not indexes:
        result["kept"] = len(entries)
        return result
    result["matched"] = [label_of(entries[i]) for i in indexes]
    result["uids"] = [str(entries[i].get("uid") or "") for i in indexes]
    kept = [entry for i, entry in enumerate(entries) if i not in set(indexes)]
    result["removed"] = len(entries) - len(kept)
    result["kept"] = len(kept)
    if not dry_run:
        save_entries(path, kept)
    return result


def set_quota(
    path: str,
    key: str,
    runs: Optional[int] = None,
    expires: Optional[str] = None,
    clear: bool = False,
    dry_run: bool = False,
) -> Dict[str, object]:
    """改某个账号的配额：runs_left / expires_at。匹配顺序同 delete_entries。

    clear=True    把两个字段都删掉 = 次数不限、不过期（此时忽略 runs / expires）
    runs 非 None  写可运行次数；<= 0 表示已用完，下次启动或跑批清理时会删掉该账号
    expires 非空  写到期日（YYYY-MM-DD；写法解析交给 ilife798_quota.parse_* 做）
    三个都不给    不改任何东西（changed=False）—— 别让「确认框里直接回车」把配额清空

    只改填了的那一项：给了次数就保留到期日，给了日期就保留次数。
    写前留 .bak。返回 {"path","matched":[名字],"uids":[...],"phones":[...],"changed",
    "before":[...],"after":[...],"dry_run"}。
    phones 是原始手机号（可能为空串），调用方用 phone_display_value 打成「手机号优先、
    没手机号退回 uid 短串」的显示值 —— 界面上不再直接印 uid/token 那种 hex 串。
    """
    result: Dict[str, object] = {
        "path": path, "matched": [], "uids": [], "phones": [], "changed": False,
        "before": [], "after": [], "dry_run": bool(dry_run),
    }
    if not clear and runs is None and not str(expires or "").strip():
        return result
    path = os.path.normpath(path)
    entries = read_entries(path)
    indexes = sorted(set(match_entries(entries, str(key or ""))))
    if not indexes:
        return result
    for index in indexes:
        entry = entries[index]
        result["matched"].append(label_of(entry))
        result["uids"].append(str(entry.get("uid") or ""))
        result["phones"].append(str(entry.get("phone") or ""))
        result["before"].append(quota_text(entry))
        if clear:
            entry.pop(RUNS_FIELD, None)
            entry.pop(EXPIRY_FIELD, None)
        else:
            if runs is not None:
                entry[RUNS_FIELD] = int(runs)
            if str(expires or "").strip():
                entry[EXPIRY_FIELD] = str(expires).strip()
        result["after"].append(quota_text(entry))
        result["changed"] = True
    if result["changed"] and not dry_run:
        save_entries(path, entries)
    return result


# ---------------------------------------------------------------- 通道（App 1,1 / 小程序 1,5）
#
# 一个账号最多两条通道，各存一个 token：app_token / mini_token。跑批按「有哪个用哪个」，
# 所以「补充通道」= 单独给某一条填 token，「删除通道」= 只清那一条的 token，另一条不动。
# 两条都清掉等于这个号没有可用凭证 —— 允许（有时就是先停掉某个通道），跑批会自动跳过。

CHANNEL_FIELDS = (("app", "app_token", "App 1,1"), ("mini", "mini_token", "小程序 1,5"))
CHANNEL_ALIASES = {
    "app": "app", "1,1": "app", "11": "app", "a": "app", "安卓": "app", "设备": "app",
    "mini": "mini", "1,5": "mini", "15": "mini", "m": "mini", "小程序": "mini", "积分": "mini",
    "both": "both", "两个": "both", "全部": "both",
}


def normalize_channel(name: str) -> Optional[str]:
    """把用户写的通道名归一成 app / mini / both；认不出来返回 None。"""
    return CHANNEL_ALIASES.get(str(name or "").strip().lower())


def channel_field(channel: str) -> str:
    """app → app_token，mini → mini_token。"""
    for key, field, _label in CHANNEL_FIELDS:
        if key == channel:
            return field
    raise ValueError("未知通道：%s（只有 app / mini）" % channel)


def channel_label(channel: str) -> str:
    for key, _field, label in CHANNEL_FIELDS:
        if key == channel:
            return label
    return str(channel)


def channel_token(entry: Dict[str, object], channel: str) -> str:
    return str(entry.get(channel_field(channel)) or "").strip()


def channel_summary(entry: Dict[str, object]) -> str:
    """给人看的通道列：App / 小程序 / App+小程序 / 无。"""
    names = [label.split(" ")[0] if label.startswith("App") else "小程序"
             for key, field, label in CHANNEL_FIELDS if str(entry.get(field) or "").strip()]
    return "+".join(names) or "无"


def set_channel(
    path: str,
    key: str,
    add: Optional[Dict[str, str]] = None,
    clear: Optional[List[str]] = None,
    dry_run: bool = False,
) -> Dict[str, object]:
    """补充 / 删除某账号指定通道的 token，其它通道原样保留。

    add   {"app": "TOKEN", "mini": "TOKEN"} —— 只写给了 token 的那条（会覆盖旧 token）
    clear ["app"] / ["mini"] / ["both"]     —— 只清那一条的字段
    匹配顺序同 set_quota（uid → 名字 → 手机号）。写前留 .bak。
    返回 {"path","matched","uids","before","after","added","cleared","changed","dry_run"}。
    """
    add = {str(k): str(v).strip() for k, v in dict(add or {}).items() if str(v).strip()}
    targets: List[str] = []
    for name in list(clear or []):
        target = normalize_channel(name)
        if target is None:
            raise ValueError("未知通道：%s（只有 app / mini / both）" % name)
        if target == "both":
            targets.extend(key for key, _f, _l in CHANNEL_FIELDS)
        else:
            targets.append(target)
    targets = list(dict.fromkeys(targets))
    for name in add:
        if normalize_channel(name) not in ("app", "mini"):
            raise ValueError("add 里的通道只认 app / mini：%s" % name)

    result: Dict[str, object] = {
        "path": path, "matched": [], "uids": [], "before": [], "after": [],
        "added": [], "cleared": [], "changed": False, "dry_run": bool(dry_run),
    }
    if not add and not targets:
        return result

    path = os.path.normpath(path)
    entries = read_entries(path)
    indexes = sorted(set(match_entries(entries, str(key or ""))))
    if not indexes:
        return result

    for index in indexes:
        entry = entries[index]
        result["matched"].append(label_of(entry))
        result["uids"].append(str(entry.get("uid") or ""))
        result["before"].append(channel_summary(entry))
        for name, token in add.items():
            entry[channel_field(normalize_channel(name))] = token
            result["added"].append((label_of(entry), channel_label(normalize_channel(name))))
        for target in targets:
            field = channel_field(target)
            if str(entry.get(field) or "").strip():
                result["cleared"].append((label_of(entry), channel_label(target)))
            entry.pop(field, None)
        # 保持字段顺序稳定：app_token 在前，mini_token 在后（缺的补空串，方便人眼扫文件）
        entry.setdefault("app_token", "")
        entry.setdefault("mini_token", "")
        result["after"].append(channel_summary(entry))
        result["changed"] = True
    if result["changed"] and not dry_run:
        save_entries(path, entries)
    return result


def mask_token(token: str) -> str:
    """日志里只露头尾，避免整串 token 被截屏/写进报告。"""
    token = str(token or "")
    if len(token) <= 10:
        return token
    return "%s…%s" % (token[:6], token[-4:])
