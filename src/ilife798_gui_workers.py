# -*- coding: utf-8 -*-
"""后台任务：所有会卡住界面的事都丢进 QThread，界面只接信号。

约定：
    - 业务函数（ilife798_pc / ilife798_batch / …）一行不改，这里只做「包一层」；
    - 线程里绝不碰控件，只 emit 信号；界面侧在主线程更新；
    - 每个 Worker 都支持 request_stop()，跑批用 StopToken 穿透到业务层。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QThread, Signal

import ilife798_balance as balance
import ilife798_batch as batch
import ilife798_pc as pc
import ilife798_store as store
from ilife798_batch import AccountResult, BatchController, BatchRunner, StopToken, Stopped, TaskProgress

HERE = os.path.dirname(os.path.abspath(__file__))


def resolve_secrets() -> Tuple[str, str, str]:
    """网关 + 两把盐：环境变量优先，其次用内置还原值。"""
    gateway = os.environ.get("ILIFE798_API_GATEWAY") or os.environ.get("API_GATEWAY") or pc.DEFAULT_GATEWAY
    app_salt = os.environ.get("ILIFE798_SIGN_SALT") or os.environ.get("SIGN_SALT") or pc.DEFAULT_APP_SALT
    mini_salt = (os.environ.get("ILIFE798_MINI_SIGN_SALT") or os.environ.get("MINI_SIGN_SALT")
                 or pc.DEFAULT_MINI_SALT)
    return gateway, app_salt, mini_salt


def make_client_factory():
    """每个账号一个 Client（限流器不能跨账号共用）。"""
    gateway, app_salt, mini_salt = resolve_secrets()

    def factory(_account: Dict[str, object]):
        return pc.Client(gateway, app_salt, mini_salt)

    return factory


def split_source(source: str) -> Tuple[List[str], List[str]]:
    """把「账号数组文件 / App 备份对象」分开，交给 load_accounts 各自的通道。"""
    files: List[str] = []
    backups: List[str] = []
    for part in (source or "").replace(";", ",").replace("，", ",").split(","):
        path = part.strip().strip(chr(34)).strip("'")
        if not path:
            continue
        if os.name == "nt" and len(path) > 2 and path[0] in "\\/" and path[2] in "\\/":
            path = "%s:/%s" % (path[1].upper(), path[3:].replace("\\", "/"))
        if not os.path.isfile(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except Exception:
            continue
        if isinstance(data, dict) and isinstance(data.get("accounts"), list):
            backups.append(path)
        elif isinstance(data, list):
            files.append(path)
    return files, backups


def load_accounts_from(source: str) -> List[Dict[str, object]]:
    """按源加载账号；异常统一转成 ValueError，界面好显示。"""
    files, backups = split_source(source)
    if not files and not backups:
        raise ValueError("没有可读的账号文件：%s" % (source or "(空)"))
    try:
        return pc.load_accounts(files, backups, None)
    except SystemExit as exc:
        raise ValueError(str(exc))


def points_delta(results: List[AccountResult], state_path: Optional[str] = None) -> Tuple[List[Dict[str, object]], Dict[str, object]]:
    """跑批结束的积分增量：读基线 → 逐个比 → 写回新基线。返回 (行, 汇总)。

    和 CLI 的 _report_points_delta 同一口径：只写回拿到累计积分的账号，
    没拿到数的保留旧基线，避免一次抖动把「上次」冲掉。
    """
    state = balance.load_state(state_path)
    previous = dict(state.get("accounts") or {})
    rows: List[Dict[str, object]] = []
    for result in results:
        uid = str(result.uid or "")
        old = dict(previous.get(uid) or {})
        current = {
            "label": result.label,
            "uid": uid,
            "channel": result.channel or "",
            "valid": None,
            "total": None if result.total is None else int(result.total),
            "error": "" if result.total is not None else "本轮没拿到累计积分",
        }
        status, delta = balance.compare(old or None, current)
        current["status"] = status
        current["delta"] = delta
        current["previous_total"] = old.get("total")
        rows.append(current)

    accounts = dict(previous)
    updated = 0
    for row in rows:
        uid = str(row.get("uid") or "")
        if not uid or row.get("total") is None:
            continue
        accounts[uid] = {
            "label": row.get("label") or "",
            "uid": uid,
            "channel": row.get("channel") or "",
            "valid": row.get("valid"),
            "total": int(row["total"]),
            "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "source": "gui",
        }
        updated += 1
    if updated:
        state["accounts"] = accounts
        state["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        try:
            balance.save_state(state, state_path)
        except Exception:
            pass
    return rows, balance.summarize(rows)


def worker_running(worker) -> bool:
    """QThread 是否还在跑；已经被 deleteLater 回收的 QThread 一律算「没在跑」。

    坑在这里：上一轮跑完时 finished 信号连了 deleteLater，C++ 对象已经销毁，
    但 Python 侧（页面上的 self.worker）还留着那个壳子。再调 isRunning() 会抛
    RuntimeError（Internal C++ object already deleted）；异常从槽里冒出来，
    start_batch() 剩下的代码一行都不执行 —— 表现就是「跑完一轮后再点开始没反应」。
    判断统一走这个函数，别再直接 isRunning()。
    """
    if worker is None:
        return False
    try:
        return bool(worker.isRunning())
    except RuntimeError:
        return False


class BatchWorker(QThread):
    """跑批：包装 BatchRunner + BatchController，只往外发信号。"""

    sig_log = Signal(str, str)
    sig_progress = Signal(object)
    sig_account_start = Signal(int, int, str)
    sig_account_done = Signal(object, int, int)
    sig_done = Signal(object, bool, str)

    def __init__(self, accounts: List[Dict[str, object]], *, workers: int = 3,
                 mode: str = "parallel", dry_run: bool = False, max_rounds: int = 0,
                 parent=None) -> None:
        super().__init__(parent)
        self.accounts = accounts
        self.workers = max(1, min(int(workers or 1), batch.MAX_CONCURRENCY))
        self.mode = mode
        self.dry_run = dry_run
        self.max_rounds = int(max_rounds or 0)
        self.stop_token = StopToken()
        self._controller: Optional[BatchController] = None

    def request_stop(self) -> None:
        self.stop_token.request("界面点了停止")

    def run(self) -> None:  # noqa: D401 - QThread 入口
        stopped = False
        error = ""
        results: List[AccountResult] = []
        try:
            runner = BatchRunner(
                make_client_factory(),
                concurrency=self.workers,
                stop=self.stop_token,
                on_progress=lambda p, label: self.sig_progress.emit(p),
                on_account_start=lambda i, total, label: self.sig_account_start.emit(i, total, label),
                on_account_done=lambda r, i, total: self.sig_account_done.emit(r, i, total),
                max_rounds=self.max_rounds,
                dry_run=self.dry_run,
            )
            self._controller = BatchController(runner)
            results = self._controller.start(self.accounts, mode=self.mode)
        except Stopped as exc:
            stopped = True
            self.sig_log.emit("已停止：%s" % exc, "warn")
        except Exception as exc:
            error = str(exc)
            self.sig_log.emit("跑批失败：%s" % exc, "err")
        self.sig_done.emit(results, stopped, error)


class InfoWorker(QThread):
    """联网查积分 + 钱包：只读两路 GET，不动账号文件。"""

    sig_log = Signal(str, str)
    sig_done = Signal(object, str)

    def __init__(self, accounts: List[Dict[str, object]], workers: int = 3, parent=None) -> None:
        super().__init__(parent)
        self.accounts = accounts
        self.workers = max(1, int(workers or 1))

    def run(self) -> None:
        try:
            import ilife798_account_info as info
            results = info.check_accounts(
                make_client_factory(),
                self.accounts,
                workers=self.workers,
                log_fn=lambda line: self.sig_log.emit(line, "info"),
            )
            self.sig_done.emit(results, "")
        except Exception as exc:
            self.sig_done.emit([], str(exc))


class ScriptWorker(QThread):
    """跑现成的命令行子命令（selftest / probe），把输出逐行喂给日志面板。"""

    sig_log = Signal(str, str)
    sig_done = Signal(int)

    def __init__(self, argv: List[str], extra_env: Optional[Dict[str, str]] = None, parent=None) -> None:
        super().__init__(parent)
        self.argv = argv
        self.extra_env = extra_env or {}

    def run(self) -> None:
        env = dict(os.environ)
        env.update(self.extra_env)
        env.setdefault("PYTHONUTF8", "1")
        env.setdefault("PYTHONIOENCODING", "utf-8")
        env["PYTHONPATH"] = HERE + os.pathsep + env.get("PYTHONPATH", "")
        try:
            proc = subprocess.Popen(
                self.argv,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                cwd=HERE,
                env=env,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
            assert proc.stdout is not None
            for line in proc.stdout:
                text = line.rstrip("\r\n")
                if not text:
                    continue
                level = "err" if text.startswith("FAIL") else ("ok" if text.startswith("ok ") else "info")
                self.sig_log.emit(text, level)
            code = proc.wait()
            self.sig_done.emit(code)
        except Exception as exc:
            self.sig_log.emit("执行失败：%s" % exc, "err")
            self.sig_done.emit(-1)


class ActionsWorker(QThread):
    """Actions 管理：给 ilife798_action 的 status / sync / points 包一层线程。

    约定同其它 Worker：业务函数一行不改，线程里只调现成函数并把 log 回调转成 sig_log；
    界面（主线程）只接信号，绝不在这里碰控件。
    """

    sig_log = Signal(str, str)
    sig_done = Signal(str, object)   # (kind, result_dict)

    def __init__(self, kind: str, **kwargs) -> None:
        super().__init__()
        self.kind = kind
        self.kwargs = dict(kwargs)

    def _emit_log(self, message: str) -> None:
        text = str(message or "").strip()
        if not text:
            return
        lowered = text.lower()
        if ("失败" in text) or ("错误" in text) or ("error" in lowered) or ("超时" in text):
            level = "err"
        elif ("已上传" in text) or ("成功" in text) or ("已刷新" in text):
            level = "ok"
        elif ("dry-run" in lowered) or ("注意" in text) or ("待加入" in text):
            level = "warn"
        else:
            level = "info"
        self.sig_log.emit(text, level)

    def run(self) -> None:  # noqa: D401 - QThread 入口
        result: Dict[str, object] = {"ok": False, "error": "未知任务：%s" % self.kind}
        try:
            import ilife798_action as action
        except Exception as exc:
            self.sig_log.emit("Actions 模块加载失败：%s" % exc, "err")
            self.sig_done.emit(self.kind, result)
            return
        try:
            if self.kind == "status":
                result = action.status(log=self._emit_log, **self.kwargs)
            elif self.kind == "sync":
                kwargs = dict(self.kwargs)
                kwargs.setdefault("push", True)
                result = action.sync(log=self._emit_log, **kwargs)
            elif self.kind == "points":
                result = action.points(log=self._emit_log, **self.kwargs)
            elif self.kind == "batch":
                result = action.trigger_batch(log=self._emit_log, **self.kwargs)
            else:
                self.sig_log.emit(str(result["error"]), "err")
        except Exception as exc:
            self.sig_log.emit("执行失败：%s" % exc, "err")
            result = {"ok": False, "error": str(exc)}
        self.sig_done.emit(self.kind, result)


class CaptchaWorker(QThread):
    """拉一张图形码；界面拿到 (key, png_bytes) 后显示。"""

    sig_done = Signal(str, bytes, str)

    def run(self) -> None:
        try:
            client = pc.Client(*resolve_secrets())
            key = client.new_captcha_key()
            png = client.fetch_captcha(key)
            self.sig_done.emit(key, png, "")
        except Exception as exc:
            self.sig_done.emit("", b"", str(exc))


class SmsWorker(QThread):
    """用图形码换一条短信。"""

    sig_done = Signal(str)

    def __init__(self, phone: str, graph_code: str, captcha_key: str,
                 is_mini: bool = False, parent=None) -> None:
        super().__init__(parent)
        self.phone = phone
        self.graph_code = graph_code
        self.captcha_key = captcha_key
        self.is_mini = is_mini

    def run(self) -> None:
        try:
            client = pc.Client(*resolve_secrets())
            resp = client.send_sms_code(self.phone, self.graph_code, self.captcha_key, self.is_mini)
            if resp.get("code") != pc.CODE_OK:
                self.sig_done.emit("发送短信被拒：%s" % (resp.get("msg") or resp))
                return
            self.sig_done.emit("")
        except Exception as exc:
            self.sig_done.emit(str(exc))


class LoginWorker(QThread):
    """短信码换 token。成功只回 (uid, token)，写盘交给界面（主线程）做。"""

    sig_done = Signal(str, str, str)

    def __init__(self, phone: str, sms_code: str, is_mini: bool = False, parent=None) -> None:
        super().__init__(parent)
        self.phone = phone
        self.sms_code = sms_code
        self.is_mini = is_mini

    def run(self) -> None:
        try:
            client = pc.Client(*resolve_secrets())
            result = client.login(self.phone, self.sms_code, self.is_mini)
            uid = str(result.get("uid") or "")
            token = str(result.get("token") or "")
            if not token:
                self.sig_done.emit("", "", "登录返回空 token")
                return
            self.sig_done.emit(uid, token, "")
        except Exception as exc:
            self.sig_done.emit("", "", str(exc))


def save_login(phone: str, uid: str, token: str, is_mini: bool, target: str,
               name: str = "", expires: str = "",
               require_expiry: bool = True) -> Dict[str, object]:
    """把登录结果写进账号库（同 uid 覆盖旧 token，写前留 .bak）。

    expires 是这个号的配额（只有到期日）：新账号必须给（require_expiry=True 时缺了会抛
    store.QuotaRequired），老账号传空串就保留文件里原有的到期日。
    次数配额已废弃，迁移见 ilife798_quota.migrate_runs_to_expiry。
    """
    entries = store.read_entries(target)
    action = store.upsert_entry(
        entries,
        name or phone,
        uid,
        "" if is_mini else token,
        token if is_mini else "",
        expires=expires,
        overwrite=True,
        require_expiry=require_expiry,
    )
    store.save_entries(target, entries)
    return {"action": action, "count": len(entries), "path": target}
