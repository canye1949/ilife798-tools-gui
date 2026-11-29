# -*- coding: utf-8 -*-
"""GitHub Actions 侧的账号快照管理 + 手动触发「查积分」。

先把两条硬约束写清楚，否则这层会做成幻觉：

1. **GitHub secret 只写不读**。没有任何 API 能把仓库 secret ILIFE798_ACCOUNTS 读回来，
   所以「Actions 上现在到底有哪些号」只能靠本机留一份**镜像**（默认
   C:/ilife798/action-accounts.json）：每次上传成功后由本程序写回。
   镜像 = Actions 侧账号数据的本地权威副本，清单/差异/删号都基于它算。

2. **镜像不代表本地账号库**。本地跑批读 accounts.json，Actions 读 secret 快照；
   两边可以不一样（只在本地试跑的号不该白占 Actions 的额度），所以由 `sync`
   按 uid 把本地新增/改过的号并进镜像，而不是整份覆盖。`--prune` 才会把
   本地已经删掉的号从镜像里也去掉。

命令：
    python ilife798_action.py                    # 交互菜单
    python ilife798_action.py status             # 本地 / 镜像 / 线上 三边对数
    python ilife798_action.py sync [--prune]     # 本地 → 镜像 → secret（可 --dry-run）
    python ilife798_action.py add --uid X        # 把本地某个号加进镜像（不自动上传）
    python ilife798_action.py remove --uid X     # 从镜像删掉某个号（不自动上传）
    python ilife798_action.py push               # 只上传镜像
    python ilife798_action.py points [--names ..] [--wait]   # 触发查积分并取回结果
    python ilife798_action.py batch [--live] [--workers N]   # 触发跑批（默认 dry-run，并发默认最大）

这一层只做「编排 + 对数」，真正上传仍走 ilife798_sync（不重复实现一次 gh 调用）。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from typing import Callable, Dict, List, Optional, Tuple

import ilife798_store as store
import ilife798_sync as sync_client

#: 镜像文件名：Actions 侧账号数据的本地副本，和本地 accounts.json 分开存。
MIRROR_NAME = "action-accounts.json"

#: 查积分的 workflow 与它上传的 artifact 名（和 .github/workflows/points.yml 对齐）。
POINTS_WORKFLOW = "points.yml"
BATCH_WORKFLOW = "ilife798.yml"
POINTS_ARTIFACT = "points-report"
POINTS_FILE = "points.json"

#: 查积分结果下载到哪（每个 run 一个子目录，保留历史对比）。
POINTS_DIR_NAME = "action-points"


# ---------------------------------------------------------------- 路径

def data_dir() -> str:
    return (os.environ.get("ILIFE798_DATA_DIR") or "C:/ilife798").replace("\\", "/")


def _join(base: str, name: str) -> str:
    return base.replace("\\", "/").rstrip("/") + "/" + name


def mirror_path(path: Optional[str] = None) -> str:
    """镜像路径：显式给 > ILIFE798_ACTION_FILE > C:/ilife798/action-accounts.json。"""
    if path:
        return path
    return os.environ.get("ILIFE798_ACTION_FILE") or _join(data_dir(), MIRROR_NAME)


def local_path(path: Optional[str] = None) -> str:
    """本地账号库路径（本地跑批读的那份）：交给 ilife798_sync 统一解析 DATA_DIR。"""
    return sync_client.accounts_path(path)


def points_dir(path: Optional[str] = None) -> str:
    return path or _join(data_dir(), POINTS_DIR_NAME)


# ---------------------------------------------------------------- 镜像读写

def load_mirror(path: Optional[str] = None) -> List[Dict[str, object]]:
    """读镜像；文件不存在返回空列表（第一次 sync 会把本地全并进来）。"""
    target = mirror_path(path)
    if not os.path.exists(target):
        return []
    return store.read_entries(target)


def save_mirror(entries: List[Dict[str, object]], path: Optional[str] = None) -> str:
    """原子写镜像（沿用 store.save_entries：.bak + .tmp + os.replace）。"""
    return store.save_entries(mirror_path(path), entries)


# ---------------------------------------------------------------- 对数与合并

def _token_pair(entry: Dict[str, object]) -> Tuple[str, str]:
    return (str(entry.get("app_token") or ""), str(entry.get("mini_token") or ""))


def _same_entry(left: Dict[str, object], right: Dict[str, object]) -> bool:
    """两条号是不是「同一条数据」：uid 匹配的前提下比 token 与到期日。"""
    if _token_pair(left) != _token_pair(right):
        return False
    return str(left.get("expires_at") or "") == str(right.get("expires_at") or "")


def diff_entries(local: List[Dict[str, object]],
                 mirror: List[Dict[str, object]]) -> Dict[str, List[str]]:
    """本地 vs 镜像的差异：added（本地有、镜像没有）/ removed（镜像有、本地没有）/ changed（两边都有但内容不同）。"""
    local_by_uid = {str(e.get("uid") or ""): e for e in local if str(e.get("uid") or "")}
    mirror_by_uid = {str(e.get("uid") or ""): e for e in mirror if str(e.get("uid") or "")}
    added = [uid for uid in local_by_uid if uid not in mirror_by_uid]
    removed = [uid for uid in mirror_by_uid if uid not in local_by_uid]
    changed = [uid for uid in local_by_uid
               if uid in mirror_by_uid and not _same_entry(local_by_uid[uid], mirror_by_uid[uid])]
    return {"added": added, "removed": removed, "changed": changed}


def merge_entries(local: List[Dict[str, object]],
                  mirror: List[Dict[str, object]],
                  prune: bool = False) -> Tuple[List[Dict[str, object]], Dict[str, int]]:
    """把本地并进镜像，返回 (新镜像, 统计)。

    - 本地有、镜像没有：新增
    - 两边都有：用本地这份替换（token 刷新 / 到期日改动都算），未变的保持原对象
    - 镜像有、本地没有：默认保留（Actions 独有号不因本地换源就消失），prune=True 才删
    """
    merged: List[Dict[str, object]] = []
    seen = set()
    added = changed = kept = dropped = 0
    local_by_uid = {str(e.get("uid") or ""): e for e in local if str(e.get("uid") or "")}

    for entry in mirror:
        uid = str(entry.get("uid") or "")
        if not uid:
            continue
        current = local_by_uid.get(uid)
        if current is None:
            if prune:
                dropped += 1
                continue
            merged.append(entry)
            seen.add(uid)
            continue
        if _same_entry(current, entry):
            merged.append(entry)
            kept += 1
        else:
            merged.append(dict(current))
            changed += 1
        seen.add(uid)

    for entry in local:
        uid = str(entry.get("uid") or "")
        if not uid or uid in seen:
            continue
        merged.append(dict(entry))
        seen.add(uid)
        added += 1

    stats = {"added": added, "changed": changed, "kept": kept, "dropped": dropped, "total": len(merged)}
    return merged, stats


# ---------------------------------------------------------------- 上传

def push_mirror(mirror_file: Optional[str] = None, repo: Optional[str] = None,
                secret: Optional[str] = None, dry_run: bool = False, log=None,
                pusher=None) -> Dict[str, object]:
    """把镜像上传成仓库 secret。pusher 可注入（测试用），默认走 ilife798_sync.push。"""
    emit = log or (lambda _message: None)
    target = mirror_path(mirror_file)
    if not os.path.exists(target):
        message = "镜像还不存在：%s（先跑 sync 把本地并进来）" % target
        emit(message)
        return {"ok": False, "bytes": 0, "total": 0, "error": message}
    sender = pusher or sync_client.push
    return sender(path=target, repo=repo or sync_client.DEFAULT_REPO, secret=secret or sync_client.DEFAULT_SECRET,
                  dry_run=dry_run, log=emit)


# ---------------------------------------------------------------- 单条增删

def find_entry(entries: List[Dict[str, object]], selector: str) -> Optional[Dict[str, object]]:
    """按 uid / name / phone 精确找一条；都不中再按名字/手机号包含匹配（同 store.match_entries）。"""
    index = store.match_entries(entries, selector)
    if not index:
        return None
    return entries[index[0]]


def add_account(selector: str, local_file: Optional[str] = None, mirror_file: Optional[str] = None,
                log=None) -> Dict[str, object]:
    """把本地某个号加进镜像（按 uid/名字/手机号定位），不自动上传。"""
    emit = log or (lambda _message: None)
    local = store.read_entries(local_path(local_file))
    entry = find_entry(local, selector)
    if entry is None:
        message = "本地账号库找不到「%s」（按 uid / 名字 / 手机号找）" % selector
        emit(message)
        return {"ok": False, "action": "", "uid": "", "error": message}
    uid = str(entry.get("uid") or "")
    mirror = load_mirror(mirror_file)
    existing = find_entry(mirror, uid)
    if existing is None:
        mirror.append(dict(entry))
        action = "added"
    else:
        for key, value in entry.items():
            if value or key not in existing:
                existing[key] = value
        action = "updated"
    save_mirror(mirror, mirror_file)
    emit("%s %s（镜像现 %d 条）" % ("+ 新增" if action == "added" else "~ 更新", uid, len(mirror)))
    return {"ok": True, "action": action, "uid": uid, "total": len(mirror), "error": ""}


def remove_account(selector: str, mirror_file: Optional[str] = None, log=None) -> Dict[str, object]:
    """从镜像删掉某个号（Actions 下次跑批就不带它了）。"""
    emit = log or (lambda _message: None)
    mirror = load_mirror(mirror_file)
    index = store.match_entries(mirror, selector)
    if not index:
        message = "镜像里找不到「%s」" % selector
        emit(message)
        return {"ok": False, "removed": 0, "error": message}
    removed = [mirror[i] for i in index]
    for i in sorted(index, reverse=True):
        del mirror[i]
    save_mirror(mirror, mirror_file)
    uids = [str(item.get("uid") or "") for item in removed]
    emit("删掉 %d 条：%s（镜像现 %d 条）" % (len(uids), ", ".join(uids) or "-", len(mirror)))
    return {"ok": True, "removed": len(uids), "uids": uids, "total": len(mirror), "error": ""}


# ---------------------------------------------------------------- 同步 / 状态

def sync(local_file: Optional[str] = None, mirror_file: Optional[str] = None, prune: bool = False,
         push: bool = True, dry_run: bool = False, log=None, pusher=None) -> Dict[str, object]:
    """本地 → 镜像 → secret。dry_run 只算不写、不上传。"""
    emit = log or (lambda _message: None)
    local = store.read_entries(local_path(local_file))
    mirror = load_mirror(mirror_file)
    if not local:
        message = "本地账号库是空的：%s" % local_path(local_file)
        emit(message)
        return {"ok": False, "added": 0, "changed": 0, "dropped": 0, "total": 0,
                "pushed": False, "error": message}
    merged, stats = merge_entries(local, mirror, prune=prune)
    emit("本地 %d 条 → 镜像 %d 条：新增 %d · 更新 %d · 未变 %d%s" % (
        len(local), stats["total"], stats["added"], stats["changed"], stats["kept"],
        (" · 去掉 %d" % stats["dropped"]) if prune else ""))
    result: Dict[str, object] = {
        "ok": True, "added": stats["added"], "changed": stats["changed"],
        "dropped": stats["dropped"], "total": stats["total"], "pushed": False,
        "dry_run": bool(dry_run), "error": "",
    }
    if dry_run:
        emit("dry-run：没有写镜像，也没有上传")
        return result
    save_mirror(merged, mirror_file)
    if not push:
        emit("已写镜像（未上传；要上传再跑 push）")
        return result
    pushed = push_mirror(mirror_file, dry_run=False, log=emit, pusher=pusher)
    result["pushed"] = bool(pushed.get("ok"))
    if not pushed.get("ok"):
        result.update({"ok": False, "error": pushed.get("error") or "上传失败"})
    else:
        emit("已上传 %s 个号（%s 字节）" % (pushed.get("with_token"), pushed.get("bytes")))
    return result


def status(local_file: Optional[str] = None, mirror_file: Optional[str] = None,
           repo: Optional[str] = None, secret: Optional[str] = None,
           log=None, runner=None) -> Dict[str, object]:
    """本地 / 镜像 / 线上 secret 三边对数。runner 可注入（测试用）。"""
    emit = log or (lambda _message: None)
    local = store.read_entries(local_path(local_file))
    mirror = load_mirror(mirror_file)
    diff = diff_entries(local, mirror)
    remote = sync_client.status(path=mirror_path(mirror_file), repo=repo or sync_client.DEFAULT_REPO,
                         secret=secret or sync_client.DEFAULT_SECRET, log=emit, runner=runner)
    return {
        "ok": bool(remote.get("ok")),
        "local_path": local_path(local_file),
        "mirror_path": mirror_path(mirror_file),
        "local_count": len(local),
        "mirror_count": len(mirror),
        "added": diff["added"],
        "removed": diff["removed"],
        "changed": diff["changed"],
        "remote_exists": bool(remote.get("exists")),
        "remote_updated_at": remote.get("updated_at") or "",
        "error": remote.get("error") or "",
    }


# ---------------------------------------------------------------- gh 调用

def _call(argv: List[str], runner=None) -> Tuple[bool, str, str]:
    """跑一条 gh 命令，返回 (ok, stdout, error)。永不抛异常。"""
    call = runner or subprocess.run
    try:
        completed = call(argv, capture_output=True, check=False)
    except Exception as exc:
        return False, "", "gh 没跑起来：%s（先装 GitHub CLI 并 gh auth login）" % exc
    out = getattr(completed, "stdout", b"") or b""
    err = getattr(completed, "stderr", b"") or b""
    if isinstance(out, bytes):
        out = out.decode("utf-8", "replace")
    if isinstance(err, bytes):
        err = err.decode("utf-8", "replace")
    ok = getattr(completed, "returncode", 0) == 0
    return ok, str(out), str(err).strip()


def _gh_json(argv: List[str], runner=None) -> Tuple[bool, object, str]:
    ok, out, err = _call(argv, runner)
    if not ok:
        return False, None, err or "gh 失败"
    try:
        return True, json.loads(out), ""
    except Exception as exc:
        return False, None, "gh 输出不是 JSON：%s" % exc


# ---------------------------------------------------------------- 查积分

def max_parallel() -> int:
    """并发上限：和 ilife798_batch.MAX_CONCURRENCY 保持一致（跑批那边还会再兜底一次）。"""
    try:
        import ilife798_batch as batch
        return int(getattr(batch, "MAX_CONCURRENCY", 32) or 32)
    except Exception:
        return 32


def batch_workers_default(mirror_file: Optional[str] = None) -> int:
    """默认并发 = 最大：镜像里带 token 的账号数，再按并发上限封顶。

    「最大」不是无限：同一出口 IP 有频控，batch 内部也按 MAX_CONCURRENCY 截断，
    这里提前算好，界面/日志里显示的数字就是真正会用的并发。
    """
    entries = load_mirror(mirror_file)
    ready = [e for e in entries if str(e.get("app_token") or "") or str(e.get("mini_token") or "")]
    return max(1, min(len(ready) or len(entries) or 1, max_parallel()))


def _latest_run_id(workflow: str, repo: str, runner=None) -> str:
    """刚触发的 workflow 的 run id（按创建时间取第一条）。"""
    ok, data, _err = _gh_json([sync_client.gh_binary(), "run", "list", "--repo", repo,
                               "--workflow", workflow, "-L", "1",
                               "--json", "databaseId,status,createdAt"], runner)
    if ok and isinstance(data, list) and data:
        return str(data[0].get("databaseId") or "")
    return ""


def trigger_batch(dry_run: bool = True, workers: Optional[int] = None, names: str = "",
                  max_rounds: int = 0, repo: Optional[str] = None,
                  workflow: str = BATCH_WORKFLOW, mirror_file: Optional[str] = None,
                  runner=None, log=None) -> Dict[str, object]:
    """触发跑批（ilife798.yml 的 run job）。默认 dry-run；并发默认取最大。"""
    emit = log or (lambda _message: None)
    target_repo = repo or sync_client.DEFAULT_REPO
    default = batch_workers_default(mirror_file)
    chosen = max(1, min(int(workers or default), max_parallel()))
    argv = [sync_client.gh_binary(), "workflow", "run", workflow, "--repo", target_repo,
            "-F", "dry_run=%s" % ("true" if dry_run else "false"),
            "-F", "workers=%d" % chosen]
    if names:
        argv += ["-F", "names=%s" % names]
    if max_rounds:
        argv += ["-F", "max_rounds=%d" % max_rounds]
    ok, out, err = _call(argv, runner)
    if not ok:
        message = "触发跑批失败：%s" % (err or out or "未知原因")
        emit(message)
        return {"ok": False, "run_id": "", "workers": chosen, "dry_run": bool(dry_run),
                "command": argv, "error": message}
    run_id = _latest_run_id(workflow, target_repo, runner)
    emit("已触发跑批（dry_run=%s，并发=%d）%s" % (
        "true" if dry_run else "false", chosen, ("run %s" % run_id) if run_id else ""))
    return {"ok": True, "run_id": run_id, "workers": chosen, "dry_run": bool(dry_run),
            "command": argv, "error": ""}


def trigger_points(names: str = "", workers: int = 3, repo: Optional[str] = None,
                   workflow: str = POINTS_WORKFLOW, runner=None, log=None) -> Dict[str, object]:
    """触发查积分 workflow，返回刚触发的 run id（Actions 上能立刻看到）。"""
    emit = log or (lambda _message: None)
    target_repo = repo or sync_client.DEFAULT_REPO
    argv = [sync_client.gh_binary(), "workflow", "run", workflow, "--repo", target_repo,
            "-F", "names=%s" % (names or ""), "-F", "workers=%d" % max(1, int(workers or 1))]
    ok, out, err = _call(argv, runner)
    if not ok:
        message = "触发失败：%s" % (err or out or "未知原因")
        emit(message)
        return {"ok": False, "run_id": "", "command": argv, "error": message}

    ok2, data, err2 = _gh_json([sync_client.gh_binary(), "run", "list", "--repo", target_repo,
                                "--workflow", workflow, "-L", "1",
                                "--json", "databaseId,status,createdAt"], runner)
    run_id = ""
    if ok2 and isinstance(data, list) and data:
        run_id = str(data[0].get("databaseId") or "")
    emit("已触发 %s%s" % (workflow, ("（run %s）" % run_id) if run_id else ""))
    return {"ok": True, "run_id": run_id, "command": argv, "error": err2 if not ok2 else ""}


def wait_run(run_id: str, repo: Optional[str] = None, timeout_s: int = 1800,
             poll_s: int = 10, runner=None, log=None, sleep=None) -> Dict[str, object]:
    """等一次 run 跑完；返回 {ok, conclusion, error}。超时/失败都不抛异常。"""
    emit = log or (lambda _message: None)
    target_repo = repo or sync_client.DEFAULT_REPO
    sleeper = sleep or time.sleep
    deadline = time.time() + max(30, int(timeout_s))
    while True:
        ok, data, err = _gh_json([sync_client.gh_binary(), "run", "view", run_id, "--repo", target_repo,
                                  "--json", "status,conclusion"], runner)
        if not ok:
            return {"ok": False, "conclusion": "", "error": err}
        status = str((data or {}).get("status") or "")
        if status == "completed":
            conclusion = str((data or {}).get("conclusion") or "")
            if conclusion == "success":
                emit("run %s 成功" % run_id)
                return {"ok": True, "conclusion": conclusion, "error": ""}
            message = "run %s 结论 %s（看 Actions 日志）" % (run_id, conclusion or "-")
            emit(message)
            return {"ok": False, "conclusion": conclusion, "error": message}
        if time.time() >= deadline:
            message = "等 run %s 超时（%d 秒），Actions 还在跑" % (run_id, timeout_s)
            emit(message)
            return {"ok": False, "conclusion": "", "error": message}
        sleeper(max(1, int(poll_s)))


def fetch_points(run_id: str, repo: Optional[str] = None, target_dir: Optional[str] = None,
                 runner=None, log=None) -> Dict[str, object]:
    """下载 points-report artifact 并读出 points.json。"""
    emit = log or (lambda _message: None)
    target_repo = repo or sync_client.DEFAULT_REPO
    target = target_dir or os.path.join(points_dir(), str(run_id))
    os.makedirs(target, exist_ok=True)
    ok, out, err = _call([sync_client.gh_binary(), "run", "download", str(run_id), "--repo", target_repo,
                          "-n", POINTS_ARTIFACT, "-D", target], runner)
    if not ok:
        message = "下载 artifact 失败：%s" % (err or out or "未知原因")
        emit(message)
        return {"ok": False, "path": "", "payload": None, "error": message}
    found = ""
    for base, _dirs, files in os.walk(target):
        if POINTS_FILE in files:
            found = os.path.join(base, POINTS_FILE)
            break
    if not found:
        message = "artifact 里没有 %s（workflow 的查询步骤可能失败了）" % POINTS_FILE
        emit(message)
        return {"ok": False, "path": "", "payload": None, "error": message}
    try:
        payload = json.load(open(found, encoding="utf-8"))
    except Exception as exc:
        message = "读不了 %s：%s" % (found, exc)
        emit(message)
        return {"ok": False, "path": found, "payload": None, "error": message}
    return {"ok": True, "path": found, "payload": payload, "error": ""}


def format_points(payload: Optional[Dict[str, object]]) -> List[str]:
    """把 points.json 渲染成表格行（复用 ilife798_account_info 的排版，不另写一套）。"""
    if not payload or not isinstance(payload.get("accounts"), list):
        return []
    try:
        import ilife798_account_info as info
    except Exception:
        return []
    results = [item for item in payload["accounts"] if isinstance(item, dict)]
    return list(info.format_table(results)) + [info.summary_line(results)]


def points(names: str = "", workers: int = 3, repo: Optional[str] = None,
           workflow: str = POINTS_WORKFLOW, wait: bool = True, timeout_s: int = 1800,
           poll_s: int = 10, fetch: bool = True, target_dir: Optional[str] = None,
           runner=None, log=None, sleep=None) -> Dict[str, object]:
    """触发查积分（可选等结果并下载 points.json）。"""
    emit = log or (lambda _message: None)
    triggered = trigger_points(names=names, workers=workers, repo=repo, workflow=workflow,
                               runner=runner, log=emit)
    if not triggered.get("ok"):
        return triggered
    run_id = str(triggered.get("run_id") or "")
    result: Dict[str, object] = {"ok": True, "run_id": run_id, "conclusion": "", "payload": None,
                                 "path": "", "error": ""}
    if not wait:
        return result
    if not run_id:
        result.update({"ok": False, "error": "没拿到 run id，去 Actions 页面看结果"})
        return result
    finished = wait_run(run_id, repo=repo, timeout_s=timeout_s, poll_s=poll_s,
                        runner=runner, log=emit, sleep=sleep)
    result["conclusion"] = finished.get("conclusion") or ""
    if not finished.get("ok"):
        result.update({"ok": False, "error": finished.get("error") or ""})
        return result
    if not fetch:
        return result
    downloaded = fetch_points(run_id, repo=repo, target_dir=target_dir, runner=runner, log=emit)
    result.update({"ok": bool(downloaded.get("ok")), "payload": downloaded.get("payload"),
                   "path": downloaded.get("path") or "", "error": downloaded.get("error") or ""})
    return result


# ---------------------------------------------------------------- CLI

def _logger(args):
    """--quiet 时不打印过程（post-commit 钩子用它，避免污染终端）；返回 print 或空回调。"""
    return (lambda _message: None) if getattr(args, "quiet", False) else print


def cmd_status(args) -> int:
    info = status(local_file=args.local, mirror_file=args.file, repo=args.repo,
                  secret=args.secret, log=_logger(args))
    print("本地账号库：%s（%d 条）" % (info["local_path"], info["local_count"]))
    print("Actions 镜像：%s（%d 条）" % (info["mirror_path"], info["mirror_count"]))
    print("线上 secret ：%s · 更新时间 %s" % (
        "已配置" if info["remote_exists"] else "没配",
        info["remote_updated_at"] or "-"))
    print("差异：本地待加入 %d · 镜像待更新 %d · 镜像独有 %d" % (
        len(info["added"]), len(info["changed"]), len(info["removed"])))
    for label, key in (("  待加入", "added"), ("  待更新", "changed"), ("  镜像独有", "removed")):
        for uid in info[key]:
            print("%s %s" % (label, uid))
    if not info["ok"]:
        print("注意：%s" % info["error"])
        return 1
    if info["added"] or info["changed"]:
        print("下一步：python ilife798_action.py sync")
    return 0


def cmd_sync(args) -> int:
    result = sync(local_file=args.local, mirror_file=args.file, prune=args.prune,
                  push=not args.no_push, dry_run=args.dry_run, log=_logger(args))
    return 0 if result["ok"] else 1


def cmd_push(args) -> int:
    result = push_mirror(mirror_file=args.file, repo=args.repo, secret=args.secret,
                         dry_run=args.dry_run, log=_logger(args))
    return 0 if result["ok"] else 1


def cmd_add(args) -> int:
    result = add_account(args.uid, local_file=args.local, mirror_file=args.file, log=_logger(args))
    return 0 if result["ok"] else 1


def cmd_remove(args) -> int:
    result = remove_account(args.uid, mirror_file=args.file, log=_logger(args))
    return 0 if result["ok"] else 1


def cmd_batch(args) -> int:
    result = trigger_batch(dry_run=not getattr(args, "live", False),
                           workers=getattr(args, "workers", 0) or None,
                           names=getattr(args, "names", ""),
                           max_rounds=getattr(args, "max_rounds", 0),
                           repo=getattr(args, "repo", None),
                           workflow=getattr(args, "workflow", BATCH_WORKFLOW),
                           mirror_file=getattr(args, "file", None) or None,
                           log=_logger(args))
    if not result["ok"]:
        print("失败：%s" % result["error"])
        return 1
    print("已触发跑批：dry_run=%s · 并发=%d%s" % (
        "true" if result["dry_run"] else "false", result["workers"],
        (" · run %s" % result["run_id"]) if result.get("run_id") else ""))
    return 0


def cmd_points(args) -> int:
    result = points(names=args.names, workers=args.workers, repo=args.repo,
                    workflow=args.workflow, wait=not args.no_wait,
                    timeout_s=args.timeout, poll_s=args.poll, fetch=not args.no_fetch,
                    target_dir=args.out or None, log=_logger(args))
    if not result["ok"]:
        print("失败：%s" % result["error"])
        return 1
    table = format_points(result.get("payload"))
    if table:
        print()
        for line in table:
            print(line)
    if result.get("path"):
        print("\n结果文件：%s" % result["path"])
    if not table and result.get("run_id"):
        print("\n去 Actions 看这次运行：run %s" % result["run_id"])
    return 0


def menu(argv: Optional[List[str]] = None) -> int:
    """交互菜单：三边对数 / 同步 / 单条增删 / 查积分。"""
    def pause() -> None:
        try:
            input("\n回车返回菜单> ")
        except EOFError:
            raise KeyboardInterrupt

    while True:
        print()
        print("=== Actions 账号快照 ===")
        print(" [1] 三边对数（本地 / 镜像 / 线上）")
        print(" [2] 同步本地 → 镜像 → Actions")
        print(" [3] 把某个号加进 Actions（按 uid / 名字 / 手机号）")
        print(" [4] 从 Actions 删掉某个号")
        print(" [5] 触发查积分 workflow")
        print(" [6] 看最近一次查积分结果")
        print(" [7] 触发跑批（默认 dry-run，并发=最大）")
        print(" [0] 退出")
        try:
            choice = input("选择> ").strip().lower()
        except EOFError:
            return 0
        if choice in ("0", "q", ""):
            return 0
        if choice == "1":
            cmd_status(argparse.Namespace(local=None, file=None, repo=None, secret=None))
            pause()
        elif choice == "2":
            cmd_sync(argparse.Namespace(local=None, file=None, prune=False, no_push=False, dry_run=False))
            pause()
        elif choice == "3":
            selector = input("uid / 名字 / 手机号> ").strip()
            if selector:
                cmd_add(argparse.Namespace(uid=selector, local=None, file=None))
            pause()
        elif choice == "4":
            selector = input("要删的 uid / 名字 / 手机号> ").strip()
            if selector:
                cmd_remove(argparse.Namespace(uid=selector, file=None))
            pause()
        elif choice == "5":
            names = input("只查指定账号（回车=全部）> ").strip()
            cmd_points(argparse.Namespace(names=names, workers=3, repo=None, workflow=POINTS_WORKFLOW,
                                          no_wait=False, timeout=1800, poll=10, no_fetch=False, out=""))
            pause()
        elif choice == "6":
            show_last_points()
            pause()
        elif choice == "7":
            live = input("真跑？直接回车 = dry-run，输入 live 真跑> ").strip().lower() == "live"
            cmd_batch(argparse.Namespace(dry_run=not live, live=live, workers=0, names="",
                                        max_rounds=0, repo=None, workflow=BATCH_WORKFLOW,
                                        file=None, quiet=False))
            pause()
        else:
            print("没有这个选项：%s" % choice)


def show_last_points() -> int:
    """看最近一次下载到本地的 points.json（按目录名 run id 排序）。"""
    root = points_dir()
    if not os.path.isdir(root):
        print("还没有本地结果；先跑 [5] 触发一次查积分")
        return 1
    runs = sorted([name for name in os.listdir(root) if name.isdigit()], key=lambda x: int(x), reverse=True)
    if not runs:
        print("还没有本地结果；先跑 [5] 触发一次查积分")
        return 1
    path = os.path.join(root, runs[0], POINTS_FILE)
    if not os.path.exists(path):
        print("最近一次（run %s）没留下 %s" % (runs[0], POINTS_FILE))
        return 1
    try:
        payload = json.load(open(path, encoding="utf-8"))
    except Exception as exc:
        print("读不了 %s：%s" % (path, exc))
        return 1
    for line in format_points(payload):
        print(line)
    print("\n来源：%s" % path)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ilife798_action", description="管理 Actions 侧账号快照 + 手动查积分")
    sub = parser.add_subparsers(dest="command")

    def common(node) -> None:
        node.add_argument("--local", default="", help="本地账号库（默认 C:/ilife798/accounts.json）")
        node.add_argument("--file", default="", help="镜像文件（默认 C:/ilife798/action-accounts.json）")
        node.add_argument("--repo", default=sync_client.DEFAULT_REPO, help="owner/name（默认 %s）" % sync_client.DEFAULT_REPO)
        node.add_argument("--secret", default=sync_client.DEFAULT_SECRET, help="secret 名（默认 %s）" % sync_client.DEFAULT_SECRET)
        node.add_argument("--quiet", action="store_true", help="不打印过程（post-commit 钩子用）")

    st = sub.add_parser("status", help="本地 / 镜像 / 线上三边对数")
    common(st)

    sy = sub.add_parser("sync", help="本地 → 镜像 → secret")
    common(sy)
    sy.add_argument("--prune", action="store_true", help="本地已删掉的号也从镜像去掉")
    sy.add_argument("--no-push", action="store_true", help="只写镜像，不上传")
    sy.add_argument("--dry-run", action="store_true", help="只算差异，不写不上传")

    pu = sub.add_parser("push", help="只上传镜像")
    common(pu)
    pu.add_argument("--dry-run", action="store_true", help="只报会执行什么，不上传")

    ad = sub.add_parser("add", help="把本地某个号加进镜像")
    common(ad)
    ad.add_argument("--uid", required=True, help="uid / 名字 / 手机号")

    rm = sub.add_parser("remove", help="从镜像删掉某个号")
    common(rm)
    rm.add_argument("--uid", required=True, help="uid / 名字 / 手机号")

    bt = sub.add_parser("batch", help="触发跑批（默认 dry-run，并发默认最大）")
    common(bt)
    bt.add_argument("--dry-run", action="store_true", help="只预演（默认行为）")
    bt.add_argument("--live", action="store_true", help="真跑（会发 score-send）")
    bt.add_argument("--workers", type=int, default=0, help="并发数，0=最大（min(账号数, %d)）" % max_parallel())
    bt.add_argument("--names", default="", help="只跑指定账号（名字 / uid / 手机号，逗号分隔）")
    bt.add_argument("--max-rounds", type=int, default=0, help="单任务最多轮次（0=不限）")
    bt.add_argument("--workflow", default=BATCH_WORKFLOW, help="workflow 文件名（默认 %s）" % BATCH_WORKFLOW)

    pt = sub.add_parser("points", help="触发查积分 workflow 并取回结果")
    common(pt)
    pt.add_argument("--names", default="", help="只查指定账号（名字 / uid / 手机号，逗号分隔）")
    pt.add_argument("--workers", type=int, default=3, help="并发数")
    pt.add_argument("--workflow", default=POINTS_WORKFLOW, help="workflow 文件名（默认 %s）" % POINTS_WORKFLOW)
    pt.add_argument("--no-wait", action="store_true", help="只触发，不等结果")
    pt.add_argument("--no-fetch", action="store_true", help="等完不下载 artifact")
    pt.add_argument("--timeout", type=int, default=1800, help="等结果的总秒数（默认 1800）")
    pt.add_argument("--poll", type=int, default=10, help="轮询间隔秒（默认 10）")
    pt.add_argument("--out", default="", help="结果下载目录（默认 C:/ilife798/action-points/<run id>）")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if not raw:
        try:
            return menu()
        except KeyboardInterrupt:
            return 0
    args = build_parser().parse_args(raw)
    handlers = {"status": cmd_status, "sync": cmd_sync, "push": cmd_push,
                "add": cmd_add, "remove": cmd_remove, "points": cmd_points,
                "batch": cmd_batch}
    handler = handlers.get(args.command)
    if handler is None:
        build_parser().print_help()
        return 2
    return handler(args)


if __name__ == "__main__":
    sys.exit(main())
