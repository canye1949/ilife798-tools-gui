# -*- coding: utf-8 -*-
"""后台任务：所有会卡住界面的事都丢进 QThread，界面只接信号。

这个程序不跑批，所以这里只有三类 worker：
    InfoWorker    联网只读查 acc-score + 钱包
    ActionsWorker 三边对数 / 同步上传 / 触发查积分（gh 调用都在这里）
    CaptchaWorker / SmsWorker / LoginWorker   手机号登录三步

约定：
    - 业务函数（ilife798_action / ilife798_account_info / …）一行不改，这里只做「包一层」；
    - 线程里绝不碰控件，只 emit 信号；界面侧在主线程更新。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QThread, Signal

import ilife798_account_info as info
import ilife798_action as action
import ilife798_api as api
import ilife798_store as store

HERE = os.path.dirname(os.path.abspath(__file__))


def resolve_secrets() -> Tuple[str, str, str]:
    """网关 + 两把盐：环境变量优先，其次用内置还原值。"""
    gateway = os.environ.get("ILIFE798_API_GATEWAY") or os.environ.get("API_GATEWAY") or api.DEFAULT_GATEWAY
    app_salt = os.environ.get("ILIFE798_SIGN_SALT") or os.environ.get("SIGN_SALT") or api.DEFAULT_APP_SALT
    mini_salt = (os.environ.get("ILIFE798_MINI_SIGN_SALT") or os.environ.get("MINI_SIGN_SALT")
                 or api.DEFAULT_MINI_SALT)
    return gateway, app_salt, mini_salt


def make_client_factory():
    """每个账号一个 Client（限流器不能跨账号共用）。"""
    gateway, app_salt, mini_salt = resolve_secrets()

    def factory(_account: Dict[str, object]):
        return api.Client(gateway, app_salt, mini_salt)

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
    entries: List[Dict[str, object]] = []
    index: Dict[str, int] = {}
    for path in files + backups:
        try:
            items = store.read_entries(path)      # 数组或 {accounts: [...]} 都认
        except Exception as exc:
            raise ValueError("读不了 %s：%s" % (path, exc))
        for item in items:
            uid = str(item.get("uid") or "").strip()
            if not uid:
                continue
            record = dict(item)
            record["uid"] = uid
            if uid in index:
                entries[index[uid]] = record      # 同 uid 以靠后的文件为准
            else:
                index[uid] = len(entries)
                entries.append(record)
    if not entries:
        raise ValueError("账号文件里没有带 uid 的条目：%s" % source)
    return entries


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


class ActionsWorker(QThread):
    """Actions 管理：给 ilife798_action 的 status / sync / points / 镜像增删包一层线程。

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
            elif self.kind == "add":
                result = action.add_account(self.kwargs.get("selector", ""),
                                            log=self._emit_log)
            elif self.kind == "remove":
                result = action.remove_account(self.kwargs.get("selector", ""),
                                               log=self._emit_log)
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
            client = api.Client(*resolve_secrets())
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
            client = api.Client(*resolve_secrets())
            resp = client.send_sms_code(self.phone, self.graph_code, self.captcha_key, self.is_mini)
            if resp.get("code") != api.CODE_OK:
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
            client = api.Client(*resolve_secrets())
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

