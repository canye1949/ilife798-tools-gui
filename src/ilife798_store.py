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

from ilife798_quota import EXPIRY_FIELD, RUNS_FIELD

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


def find_entry(entries: List[Dict[str, object]], uid: str) -> Optional[Dict[str, object]]:
    uid = (uid or "").strip()
    if not uid:
        return None
    for entry in entries:
        if str(entry.get("uid") or "").strip() == uid:
            return entry
    return None


def upsert_entry(
    entries: List[Dict[str, object]],
    name: str,
    uid: str,
    app_token: str,
    mini_token: str,
    expires: str = "",
    runs: Optional[int] = None,
    overwrite: bool = False,
) -> str:
    """同 uid 合并、新 uid 追加，返回 added / merged / updated。

    overwrite=False（默认，录入用）：只补空字段，不覆盖已有 token。
    overwrite=True（登录用）：本次拿到的非空 token 直接覆盖 —— 重新登录通常就是旧 token 失效了，
    留在文件里只会让跑批一直报会话过期。

    expires 非空时写入/刷到期日；runs 非 None 时写可运行次数；传空/None 不动已有值。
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


def mask_token(token: str) -> str:
    """日志里只露头尾，避免整串 token 被截屏/写进报告。"""
    token = str(token or "")
    if len(token) <= 10:
        return token
    return "%s…%s" % (token[:6], token[-4:])
