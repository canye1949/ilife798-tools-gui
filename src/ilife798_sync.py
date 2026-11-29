# -*- coding: utf-8 -*-
"""把本地账号库同步成 GitHub Actions 的仓库 secret：加完号跑一下，新号也能在 Actions 上跑。

为什么单独一个模块：
    - 「加号」有四个入口（启动器录入 / 启动器登录 / menu add / menu login、GUI 登录窗），
      但它们最终都写同一个 accounts.json，而 Actions 读的是仓库 secret ILIFE798_ACCOUNTS ——
      一份**静态快照**，本地加了号它不会自己变。这个模块就是那次「重新拍快照」的动作。
    - 上传只依赖 gh CLI（不引入第三方库），CLI / 启动器 / 以后可能的 GUI 共用这一份实现，
      避免「菜单同步了、命令行没同步」这类漂移。
    - 真上传前先校验：JSON 能解析、至少一个带 token、体积不超过 GitHub 的 48 KB secret 上限；
      校验不过就报清楚原因，绝不把半个文件传上去。

约定（和 ilife798_power 一样）：
    - 模块里不 print，日志一律走调用方给的 log 回调；
    - 只读本地账号文件 + 调 gh，不写账号文件、不改配额；
    - 返回 dict，永不抛异常（except 包在入口处，测试可以整体打桩 subprocess.run）。

用法：
    python ilife798_sync.py                 # = push，把本地账号库推成 secret
    python ilife798_sync.py push --dry-run  # 只报「会执行什么命令」，不上传
    python ilife798_sync.py status          # 看本地条数 / 体积 / 线上 secret 更新时间
    python ilife798_sync.py run             # 上传后立刻触发一轮（默认 dry-run）
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import subprocess
import sys
from typing import Dict, List, Optional, Tuple

#: 默认仓库与 secret 名：和 .github/workflows/ilife798.yml 里的 env 保持一致。
DEFAULT_REPO = os.environ.get("ILIFE798_REPO") or "canye1949/ilife798-tools"
DEFAULT_SECRET = os.environ.get("ILIFE798_SYNC_SECRET") or "ILIFE798_ACCOUNTS"
DEFAULT_WORKFLOW = "ilife798.yml"

#: GitHub 单个 secret 的体积上限（48 KB），超了 gh 会报 422，这里提前拦住。
SECRET_SIZE_LIMIT = 48 * 1024

#: 账号文件位置：以 ilife798_store 的默认为准（它已支持 ILIFE798_DATA_DIR 覆盖）。
try:  # pragma: no cover - 只为了少一处硬编码
    from ilife798_store import DEFAULT_ACCOUNT_FILE as DEFAULT_ACCOUNTS
except Exception:  # pragma: no cover
    DEFAULT_ACCOUNTS = "C:/ilife798/accounts.json"


def gh_binary() -> str:
    """gh 可执行文件：默认走 PATH，测试/特殊环境可用 ILIFE798_GH 换掉。"""
    return os.environ.get("ILIFE798_GH") or "gh"


def _join(base: str, name: str) -> str:
    """按项目习惯拼正斜杠路径（C:/ilife798/xxx），避免 Windows 上混出一半反斜杠。"""
    return base.replace("\\", "/").rstrip("/") + "/" + name


def accounts_path(path: Optional[str] = None) -> str:
    """账号文件路径：显式给 > 环境变量 DATA_DIR > 默认 C:/ilife798/accounts.json。"""
    if path:
        return path
    data_dir = os.environ.get("ILIFE798_DATA_DIR")
    if data_dir:
        return _join(data_dir, "accounts.json")
    return DEFAULT_ACCOUNTS


def load_entries(path: str) -> List[Dict[str, object]]:
    """读账号数组，顺便兼容 {accounts: [...]} 那种备份形态；读不了就抛 ValueError。"""
    if not os.path.exists(path):
        raise ValueError("账号文件不存在：%s" % path)
    try:
        raw = open(path, "rb").read()
    except OSError as exc:
        raise ValueError("读不了账号文件 %s：%s" % (path, exc))
    return parse_entries(raw, path)


def parse_entries(raw: bytes, path: str = "accounts.json") -> List[Dict[str, object]]:
    """从字节解析账号数组；解析失败抛 ValueError，绝不返回半截数据。"""
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except Exception as exc:
        raise ValueError("账号文件不是合法 JSON（%s）：%s" % (path, exc))
    if isinstance(data, dict) and isinstance(data.get("accounts"), list):
        data = data["accounts"]
    if not isinstance(data, list):
        raise ValueError("不是账号数组：%s" % path)
    return [dict(item) for item in data if isinstance(item, dict)]


def _today() -> datetime.date:
    return datetime.date.today()


def _expired(entry: Dict[str, object], today: Optional[datetime.date] = None) -> bool:
    """到期日只按日期比：expires_at 当天仍算有效（和 ilife798_quota 同一语义）。"""
    value = str(entry.get("expires_at") or "").strip()
    if not value:
        return False
    try:
        return datetime.date.fromisoformat(value) < (today or _today())
    except ValueError:
        return False


def summarize(entries: List[Dict[str, object]],
              today: Optional[datetime.date] = None) -> Dict[str, int]:
    """本地快照概况：条数 / 带 token 的条数 / 已过期的条数。界面和 status 都用它。"""
    ready = [e for e in entries if str(e.get("app_token") or "") or str(e.get("mini_token") or "")]
    expired = [e for e in ready if _expired(e, today)]
    return {"total": len(entries), "with_token": len(ready), "expired": len(expired)}


def prune_expired(entries: List[Dict[str, object]],
                  today: Optional[datetime.date] = None) -> Tuple[List[Dict[str, object]], int]:
    """去掉已过期 / 两条通道都空的号；返回 (保留的, 去掉几条)。只影响这次上传的快照。"""
    kept: List[Dict[str, object]] = []
    dropped = 0
    for entry in entries:
        if _expired(entry, today) or not (str(entry.get("app_token") or "") or str(entry.get("mini_token") or "")):
            dropped += 1
            continue
        kept.append(entry)
    return kept, dropped


def push_command(repo: str = DEFAULT_REPO, secret: str = DEFAULT_SECRET) -> List[str]:
    """上传 secret 的命令行；内容从 stdin 灌进去，避免 token 出现在命令行/进程列表里。"""
    return [gh_binary(), "secret", "set", secret, "--repo", repo]


def build_payload(entries: List[Dict[str, object]]) -> bytes:
    """要上传的 JSON 字节：紧凑格式，省 secret 体积。"""
    return json.dumps(entries, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def push(path: Optional[str] = None, repo: str = DEFAULT_REPO, secret: str = DEFAULT_SECRET,
         dry_run: bool = False, prune: bool = False, log=None,
         runner=None) -> Dict[str, object]:
    """把本地账号库推成仓库 secret。返回 {ok, command, bytes, total, with_token, dry_run, error}。

    dry_run=True 只回报「会执行什么」，不调 gh —— 启动器预览和测试都走这条。
    """
    emit = log or (lambda _message: None)
    target = accounts_path(path)
    command = push_command(repo, secret)

    try:
        entries = load_entries(target)
    except ValueError as exc:
        emit(str(exc))
        return {"ok": False, "command": command, "bytes": 0, "total": 0,
                "with_token": 0, "dry_run": bool(dry_run), "error": str(exc)}

    stats = summarize(entries)
    if not stats["with_token"]:
        message = "账号文件里没有任何带 token 的号，上传了 Actions 也跑不动（%s）" % target
        emit(message)
        return {"ok": False, "command": command, "bytes": 0, "total": stats["total"],
                "with_token": 0, "dry_run": bool(dry_run), "error": message}

    dropped = 0
    if prune:
        entries, dropped = prune_expired(entries)
        if not entries:
            message = "按 --prune 过滤后一个号都不剩，拒绝上传（先补号或去掉 --prune）"
            emit(message)
            return {"ok": False, "command": command, "bytes": 0, "total": stats["total"],
                    "with_token": 0, "dry_run": bool(dry_run), "error": message}
        stats = summarize(entries)

    payload = build_payload(entries)
    result: Dict[str, object] = {
        "ok": True, "command": command, "bytes": len(payload),
        "total": stats["total"], "with_token": stats["with_token"],
        "dry_run": bool(dry_run), "error": "", "dropped": dropped,
    }

    if len(payload) > SECRET_SIZE_LIMIT:
        message = ("账号文件 %d 字节，超过 GitHub secret 上限 %d 字节（48 KB）—— "
                   "先删掉过期/停用的号再传（--prune）" % (len(payload), SECRET_SIZE_LIMIT))
        emit(message)
        result.update({"ok": False, "error": message})
        return result

    if dry_run:
        emit("dry-run：本应执行 %s（stdin %d 字节，%d 个号）"
             % (" ".join(command), len(payload), stats["with_token"]))
        return result

    call = runner or subprocess.run
    try:
        completed = call(command, input=payload, capture_output=True, check=False)
    except Exception as exc:  # gh 没装 / 没登录 / 被安全软件拦
        message = "gh 没跑起来：%s（先装 GitHub CLI 并 gh auth login）" % exc
        emit(message)
        result.update({"ok": False, "error": message})
        return result

    if getattr(completed, "returncode", 0) != 0:
        detail = (getattr(completed, "stderr", b"") or getattr(completed, "stdout", b"") or b"")
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        message = "上传失败（exit %s）%s" % (completed.returncode, (("：" + detail.strip()) if detail.strip() else ""))
        emit(message)
        result.update({"ok": False, "error": message})
        return result

    emit("已上传：%d 个号 / %d 字节 → %s" % (stats["with_token"], len(payload), secret))
    return result


def status(path: Optional[str] = None, repo: str = DEFAULT_REPO, secret: str = DEFAULT_SECRET,
           log=None, runner=None) -> Dict[str, object]:
    """对比本地快照与线上 secret：本地条数/体积、线上是否存在与更新时间。永不抛异常。"""
    emit = log or (lambda _message: None)
    target = accounts_path(path)
    result: Dict[str, object] = {
        "ok": True, "path": target, "repo": repo, "secret": secret,
        "total": 0, "with_token": 0, "expired": 0, "bytes": 0, "limit": SECRET_SIZE_LIMIT,
        "exists": False, "updated_at": "", "error": "",
    }
    try:
        entries = load_entries(target)
    except ValueError as exc:
        result.update({"ok": False, "error": str(exc)})
        emit(str(exc))
        entries = []
    if entries:
        stats = summarize(entries)
        payload = build_payload(entries)
        result.update({"total": stats["total"], "with_token": stats["with_token"],
                       "expired": stats["expired"], "bytes": len(payload)})

    call = runner or subprocess.run
    command = [gh_binary(), "secret", "list", "--repo", repo]
    try:
        completed = call(command, capture_output=True, check=False)
    except Exception as exc:
        message = "查不了 secret 列表：%s（gh 没装或没登录）" % exc
        result.update({"ok": False, "error": message})
        emit(message)
        return result
    if getattr(completed, "returncode", 0) != 0:
        detail = getattr(completed, "stderr", b"") or b""
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        message = "查不了 secret 列表（exit %s）：%s" % (completed.returncode, detail.strip())
        result.update({"ok": False, "error": message})
        emit(message)
        return result

    text = getattr(completed, "stdout", b"") or b""
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    for line in str(text).splitlines():
        parts = [p for p in line.replace("\t", " ").split(" ") if p]
        if parts and parts[0] == secret:
            result.update({"exists": True, "updated_at": parts[1] if len(parts) > 1 else ""})
            break
    return result


def run_workflow(repo: str = DEFAULT_REPO, workflow: str = DEFAULT_WORKFLOW,
                 dry_run: bool = True, workers: int = 1, max_rounds: int = 0,
                 log=None, runner=None) -> Dict[str, object]:
    """触发一次 Actions 跑批：上传后想马上验证新号就调它。默认 dry-run，不真发请求。"""
    emit = log or (lambda _message: None)
    command = [gh_binary(), "workflow", "run", workflow, "--repo", repo,
               "-F", "dry_run=%s" % ("true" if dry_run else "false"),
               "-F", "workers=%d" % max(1, int(workers))]
    if max_rounds:
        command += ["-F", "max_rounds=%d" % int(max_rounds)]
    result: Dict[str, object] = {"ok": True, "command": command, "error": "", "dry_run": bool(dry_run)}
    call = runner or subprocess.run
    try:
        completed = call(command, capture_output=True, check=False)
    except Exception as exc:
        message = "触发失败：%s" % exc
        result.update({"ok": False, "error": message})
        emit(message)
        return result
    if getattr(completed, "returncode", 0) != 0:
        detail = getattr(completed, "stderr", b"") or b""
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", "replace")
        message = "触发失败（exit %s）：%s" % (completed.returncode, detail.strip())
        result.update({"ok": False, "error": message})
        emit(message)
        return result
    emit("已触发 %s（dry_run=%s）；进度看 Actions 页面或 gh run list" % (workflow, dry_run))
    return result


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="ilife798_sync", description="把本地账号库同步到 GitHub Actions")
    sub = parser.add_subparsers(dest="command")

    push_p = sub.add_parser("push", help="上传 accounts.json → 仓库 secret")
    push_p.add_argument("--file", default="", help="账号文件（默认 C:/ilife798/accounts.json）")
    push_p.add_argument("--repo", default=DEFAULT_REPO, help="owner/name（默认 %s）" % DEFAULT_REPO)
    push_p.add_argument("--secret", default=DEFAULT_SECRET, help="secret 名（默认 %s）" % DEFAULT_SECRET)
    push_p.add_argument("--dry-run", action="store_true", help="只报会执行什么，不上传")
    push_p.add_argument("--prune", action="store_true", help="上传前去掉过期/无 token 的号")
    push_p.add_argument("--no-verify", action="store_true", help="上传后不复查 secret 列表")

    st_p = sub.add_parser("status", help="看本地快照与线上 secret 状态")
    st_p.add_argument("--file", default="")
    st_p.add_argument("--repo", default=DEFAULT_REPO)
    st_p.add_argument("--secret", default=DEFAULT_SECRET)

    run_p = sub.add_parser("run", help="触发一次 Actions 跑批")
    run_p.add_argument("--repo", default=DEFAULT_REPO)
    run_p.add_argument("--workflow", default=DEFAULT_WORKFLOW)
    run_p.add_argument("--live", action="store_true", help="真跑（不加 = dry-run）")
    run_p.add_argument("--workers", type=int, default=1)
    run_p.add_argument("--max-rounds", type=int, default=0)

    raw = list(sys.argv[1:] if argv is None else argv)
    # 省略子命令时默认 push：python ilife798_sync.py --dry-run 也要能跑
    if not raw or raw[0] not in ("push", "status", "run"):
        raw = ["push"] + raw
    args = parser.parse_args(raw)
    action = args.command
    if action == "push":
        info = push(path=args.file or None, repo=args.repo, secret=args.secret,
                    dry_run=args.dry_run, prune=args.prune, log=print)
        if not info["ok"]:
            return 1
        print("本地：%d 条 / 带 token %d 条 / %d 字节（上限 %d）"
              % (info["total"], info["with_token"], info["bytes"], SECRET_SIZE_LIMIT))
        if not args.dry_run and not args.no_verify:
            check = status(path=args.file or None, repo=args.repo, secret=args.secret, log=print)
            if check["ok"]:
                print("线上：%s · 更新时间 %s"
                      % ("已存在" if check["exists"] else "没查到", check["updated_at"] or "-"))
        print("下一步：Actions 页面手动 Run workflow，或 python ilife798_sync.py run --live")
        return 0
    if action == "status":
        info = status(path=args.file or None, repo=args.repo, secret=args.secret, log=print)
        if not info["ok"]:
            return 1
        print("本地：%s" % info["path"])
        print("  条数 %d / 带 token %d / 已过期 %d / %d 字节（上限 %d）"
              % (info["total"], info["with_token"], info["expired"], info["bytes"], info["limit"]))
        print("线上：%s · secret %s · 更新时间 %s"
              % (info["repo"], info["secret"], (info["updated_at"] or "-") if info["exists"] else "未配置"))
        if not info["exists"]:
            print("提示：线上还没有这个 secret，先跑 python ilife798_sync.py push")
        elif info["bytes"] and info["bytes"] > info["limit"]:
            print("警告：本地快照已超过 secret 上限，下一次 push 会被拦下")
        return 0
    if action == "run":
        info = run_workflow(repo=args.repo, workflow=args.workflow, dry_run=not args.live,
                            workers=args.workers, max_rounds=args.max_rounds, log=print)
        return 0 if info["ok"] else 1
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
