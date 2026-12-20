#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ILife798 PC —— 多账号并行跑任务（TaskBackgroundRunner + TaskBatchController 的 Python 移植）

原实现在 Android 端 Kotlin（shared/src/commonMain/.../data/viewmodel/），这一份把它逐条搬到 PC，
只用标准库；签名 / HTTP / 任务列表解析复用同目录的 ilife798_pc.py，不重复实现协议层。

Kotlin -> Python 对照
--------------------------------------------------------------------------
TaskBackgroundRunner.runAll()      BatchRunner.run_parallel()      按账号并发
  Semaphore(min(concurrency,n))      threading.Semaphore(slots)      许可数 = min(并发度, 账号数)
  async/awaitAll                     ThreadPoolExecutor + as_completed
  throwIfStopped() -> CancellationException   StopToken.check() -> Stopped
TaskBackgroundRunner.runAccount()  AccountRunner.run()
  fetchMergedMissions                AccountRunner._fetch_merged()
  runDailySignin                     AccountRunner._run_daily_signin()
  runMission                         AccountRunner._run_mission()
  verifyDelta / pointsOrNull         AccountRunner._verify_delta / _points_or_none
  onProgress(TaskProgress, String?)  on_progress(TaskProgress, label|None)
TaskBatchController.start()        BatchRunner.run_sequential()     按 uid 锚定、逐个跑
  SWITCH_DELAY_MS 1500               SWITCH_DELAY_MS
  POST_RUN_DELAY_MS 1000             POST_RUN_DELAY_MS
  MAX_WAIT_ROUNDS 1200 / 500ms       WAIT_TICK_MS（PC 端 run 同步阻塞，等待退化为占位）
  TaskKeepAlive.begin()/end()        KeepAlive.begin()/end()
TokenRateLimiter                   ilife798_pc.TokenRateLimiter（每账号独立实例）
TaskProgress.bodyLines(label)      TaskProgress.body_lines(label)

并发单位只能是「账号」
--------------------------------------------------------------------------
服务端的 -98 频控、30 秒签名时间桶、到账核验（acc-score 读账号级累计积分）全部按 token 计，
同一账号内并发只会互相抢配额并把增量核验算错。不同账号的 token 互不相干，所以按账号并发安全。
同一个 Client 的 TokenRateLimiter 若被多账号共用，会让不同账号互相排队并产生写竞争，
因此每个账号一个 Client、一份限流器。

用法
--------------------------------------------------------------------------
    python ilife798_batch.py selftest
    python ilife798_batch.py run --accounts accounts.json --workers 3
    python ilife798_batch.py run --source accounts.json --mode sequential
    python ilife798_batch.py run --source "backup.json,accounts.json"   # 自动识别，可混给
    python ilife798_batch.py run --accounts accounts.json --names 账号A,652663612 --dry-run
    python ilife798_batch.py run --accounts accounts.json --stop-file STOP --report out.json
    python ilife798_batch.py run --accounts accounts.json --shutdown-after   # 跑完自动关机（默认倒计时 60s）

accounts.json 与 ilife798_pc.py 完全一致：
    [
      {"name": "账号A", "uid": "652663612", "app_token": "...", "mini_token": "..."},
      {"name": "账号B", "uid": "...", "app_token": "...", "mini_token": ""}
    ]
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import ilife798_reports as reports  # noqa: E402
from ilife798_pc import (  # noqa: E402
    CODE_OK,
    CODE_POINTS_NOT_FOUND,
    CODE_RATE_LIMITED,
    FINANCE_KEYWORDS,
    MISSION_INTERVAL_MS,
    POINTS_QUERY_ATTEMPTS,
    POINTS_QUERY_RETRY_MS,
    RATE_LIMIT_BACKOFF_MS,
    ApiError,
    Client,
    SessionExpired,
    TokenRateLimiter,
    _load_secrets,
    current_weekday,
    load_accounts,
    log,
    merge_missions,
)

# ---------------------------------------------------------------- 常量（对齐 TaskBackgroundRunner / TaskBatchController）

SIGNIN_LABEL = "每日签到"
RATE_LIMIT_RETRIES = 2
DEFAULT_CONCURRENCY = 3  # 与 Kotlin DEFAULT_CONCURRENCY 一致：对同一出口 IP 也有频控，开更高只会多吃退避
MAX_CONCURRENCY = 32

SWITCH_DELAY_MS = 1_500  # TaskBatchController.SWITCH_DELAY_MS
POST_RUN_DELAY_MS = 1_000  # TaskBatchController.POST_RUN_DELAY_MS
MAX_WAIT_ROUNDS = 1_200  # 500ms x 1200 = 10 分钟
WAIT_TICK_MS = 500
SLEEP_SLICE_MS = 250  # Kotlin delay 可被取消，Python sleep 不能，切成小片才有停止响应


# ---------------------------------------------------------------- 停止语义（对齐 CancellationException）


class Stopped(RuntimeError):
    """用户请求停止。对齐 kotlinx 的 CancellationException：必须穿透到上层，
    不能被当成普通失败吞掉，否则「停止」会变成一句莫名其妙的错误提示。"""


class StopToken:
    """跨线程停止标志；watchdog 线程或信号处理只调 request()。"""

    def __init__(self) -> None:
        self._event = threading.Event()
        self.reason = ""
        self._lock = threading.Lock()

    def request(self, reason: str = "用户已请求停止") -> None:
        with self._lock:
            if not self._event.is_set():
                self.reason = reason
                self._event.set()

    @property
    def stopped(self) -> bool:
        return self._event.is_set()

    def check(self) -> None:
        if self._event.is_set():
            raise Stopped(self.reason or "用户已请求停止")

    def wait(self, timeout_ms: int) -> bool:
        return self._event.wait(max(0, timeout_ms) / 1000.0)


# ---------------------------------------------------------------- 保活（对齐 TaskKeepAlive）


_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001


def _default_keepalive_hook(enabled: bool) -> None:
    """移动端用静音音频让进程活着；PC 上等价手段是阻止系统睡眠。
    非 Windows 或调用失败时静默退化为纯计数。"""
    if os.name != "nt":
        return
    try:
        import ctypes

        flags = _ES_CONTINUOUS | (_ES_SYSTEM_REQUIRED if enabled else 0)
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
    except Exception:
        pass


class KeepAlive:
    """计数保活：只有最后一个持有者释放时才真正关闭平台通道。

    批量运行自己也持有一份：每个账号跑完会释放自己那份，若批量不持有，
    账号之间的间隙就会把保活关掉再开一次，保活出现断续。
    """

    _count = 0
    _lock = threading.Lock()
    hook: Callable[[bool], None] = staticmethod(_default_keepalive_hook)

    @classmethod
    def begin(cls) -> None:
        with cls._lock:
            cls._count += 1
            if cls._count == 1:
                cls.hook(True)

    @classmethod
    def end(cls) -> None:
        with cls._lock:
            if cls._count == 0:
                return
            cls._count -= 1
            if cls._count == 0:
                cls.hook(False)

    @classmethod
    def active_count(cls) -> int:
        with cls._lock:
            return cls._count

    @classmethod
    def reset(cls) -> None:
        with cls._lock:
            cls._count = 0


# ---------------------------------------------------------------- 进度（对齐 TaskProgress.kt）


@dataclass(frozen=True)
class TaskProgress:
    """积分任务进度的快照：第一行积分，第二行当前任务与轮次。"""

    gained: int = 0
    mission_name: str = ""
    round: int = 0
    total: int = 0

    @property
    def points_line(self) -> str:
        return "积分:%d" % self.gained

    @property
    def mission_line(self) -> str:
        if not self.mission_name or self.total <= 0:
            return ""
        return "%s (%d/%d)" % (self.mission_name, self.round, self.total)

    def body_lines(self, account_label: Optional[str] = None) -> List[str]:
        label = (account_label or "").strip()
        first = self.points_line if not label else "%s | %s" % (label, self.points_line)
        lines = [first]
        mission_line = self.mission_line
        if mission_line:
            lines.append(mission_line)
        return lines

    def text(self, account_label: Optional[str] = None) -> str:
        return " / ".join(self.body_lines(account_label))


@dataclass
class AccountResult:
    """单账号跑完一轮的结果（对齐 BackgroundAccountResult）。"""

    label: str
    uid: str = ""
    gained: int = 0
    verified: bool = False
    message: str = ""
    total: Optional[int] = None       # 跑完时服务端返回的累计积分（写基线用）
    previous_total: Optional[int] = None
    channel: str = ""                 # app / mini：两条通道的 total 不能互相减

    def as_dict(self) -> Dict[str, object]:
        return {
            "label": self.label,
            "uid": self.uid,
            "gained": self.gained,
            "verified": self.verified,
            "message": self.message,
            "total": self.total,
            "previous_total": self.previous_total,
            "channel": self.channel,
        }


def label_of(entry: Dict[str, object]) -> str:
    """账号显示名：昵称 > 手机号 > uid > 账号（对齐 TaskBackgroundRunner.labelOf）。"""
    for key in ("name", "phone", "uid"):
        value = str(entry.get(key) or "").strip()
        if value and value != "账号":
            return value
    return "账号"


def merge_missions_max(per_channel: Sequence[Dict[str, object]]) -> List[Dict[str, object]]:
    """按 adId 合并两通道任务，limit / score / done 一律取大（对齐 fetchMergedMissions 的 maxOf）。

    与 ilife798_pc.merge_missions（界面路径，先出现的非零 limit 胜出）不同：后台路径要的是
    两个通道里更宽松的那份上限，否则 App 通道 limit=1 会把小程序通道的 limit=3 压掉，少跑两轮。
    """
    merged: Dict[str, Dict[str, object]] = {}
    order: List[str] = []
    for result in per_channel:
        for mission in result.get("missions") or []:
            ad_id = str(mission["ad_id"])
            existing = merged.get(ad_id)
            if existing is None:
                merged[ad_id] = dict(mission)
                order.append(ad_id)
            else:
                existing["limit"] = max(int(existing["limit"]), int(mission["limit"]))
                existing["score"] = max(int(existing["score"]), int(mission["score"]))
                existing["done"] = max(int(existing["done"]), int(mission["done"]))
    return [merged[k] for k in order]


# ---------------------------------------------------------------- 单账号执行器（对齐 TaskBackgroundRunner）


class AccountRunner:
    """一个账号跑一轮积分任务。

    client 只注入「该账号自己的」客户端：points / mission_list / execute_mission / sign_in
    四个方法 + rate_limiter 属性，鸭子类型即可，便于用假客户端做离线验证。
    """

    def __init__(
        self,
        client,
        *,
        stop: Optional[StopToken] = None,
        on_progress: Optional[Callable[[TaskProgress], None]] = None,
        on_log: Optional[Callable[[str], None]] = None,
        mission_interval_ms: int = MISSION_INTERVAL_MS,
        rate_limit_backoff_ms: int = RATE_LIMIT_BACKOFF_MS,
        rate_limit_retries: int = RATE_LIMIT_RETRIES,
        points_query_attempts: int = POINTS_QUERY_ATTEMPTS,
        points_query_retry_ms: int = POINTS_QUERY_RETRY_MS,
        max_rounds: int = 0,
        dry_run: bool = False,
    ) -> None:
        self.client = client
        self.stop = stop or StopToken()
        self._on_progress = on_progress
        self._on_log = on_log
        self.mission_interval_ms = mission_interval_ms
        self.rate_limit_backoff_ms = rate_limit_backoff_ms
        self.rate_limit_retries = max(1, rate_limit_retries)
        self.points_query_attempts = max(1, points_query_attempts)
        self.points_query_retry_ms = points_query_retry_ms
        self.max_rounds = max_rounds
        self.dry_run = dry_run
        self.label = "账号"
        self.final_points: Optional[Dict[str, object]] = None

    # ---- 基础设施

    def _log(self, msg: str) -> None:
        (self._on_log or log)("%s %s" % (self.label, msg))

    def _emit(self, progress: TaskProgress) -> None:
        if self._on_progress:
            self._on_progress(progress)

    def _sleep_ms(self, ms: int) -> None:
        """切片等待：每片检查停止标志，等价于 kotlinx delay 的可取消语义。"""
        remaining = max(0, ms)
        while remaining > 0:
            self.stop.check()
            chunk = min(SLEEP_SLICE_MS, remaining)
            time.sleep(chunk / 1000.0)
            remaining -= chunk
        self.stop.check()

    def _pace(self, token: str, label: str = "") -> None:
        """同 token 两次请求间隔不小于 min_interval（对齐 TokenRateLimiter）。"""
        wait = self.client.rate_limiter.reserve_delay(token, int(time.time() * 1000))
        if wait > 0:
            self._log("%s等待 %.1f 秒（同 token 限流）" % (label, wait / 1000.0))
            self._sleep_ms(int(wait))

    @staticmethod
    def _token_pairs(account: Dict[str, object]) -> List[Tuple[str, bool]]:
        pairs: List[Tuple[str, bool]] = []
        app_token = str(account.get("app_token") or "")
        mini_token = str(account.get("mini_token") or "")
        if app_token:
            pairs.append((app_token, True))
        if mini_token and mini_token != app_token:
            pairs.append((mini_token, False))
        return pairs

    # ---- 任务列表合并（对齐 fetchMergedMissions）

    def _fetch_merged(self, account: Dict[str, object]) -> Dict[str, object]:
        per_channel = []
        week_mask = 0
        daily_ad_id = ""
        daily_score = 0
        daily_token = ""
        daily_is_app = True
        for token, is_app in self._token_pairs(account):
            try:
                result = self.client.mission_list(token, is_app)
            except Stopped:
                raise
            except SessionExpired:
                raise
            except Exception as exc:  # 单通道失败不影响其它通道
                self._log("读取任务进度失败（%s）：%s" % ("App" if is_app else "小程序", exc))
                continue
            per_channel.append(result)
            week_mask |= int(result.get("week_mask") or 0)
            if result.get("daily_ad_id") and not daily_token:
                daily_ad_id = str(result["daily_ad_id"])
                daily_score = int(result.get("daily_score") or 0)
                daily_token = token
                daily_is_app = is_app
        if not per_channel:
            raise ApiError("未能读取任何渠道的任务进度")
        return {
            "missions": merge_missions_max(per_channel),
            "week_mask": week_mask,
            "daily_ad_id": daily_ad_id,
            "daily_score": daily_score,
            "daily_token": daily_token,
            "daily_is_app": daily_is_app,
            "tokens": [t for t, _ in self._token_pairs(account)],
        }

    # ---- 每日签到（对齐 runDailySignin）

    def _run_daily_signin(self, account: Dict[str, object], merged: Dict[str, object]) -> Optional[int]:
        if not merged["daily_ad_id"] or not merged["daily_token"]:
            return None
        weekday = current_weekday()
        if int(merged["week_mask"]) & (1 << (weekday - 1)):
            self._log("每日签到：今日已签到")
            return None
        if self.dry_run:
            self._log("[dry-run] %s（adId=%s，%d 分）" % (SIGNIN_LABEL, merged["daily_ad_id"], merged["daily_score"]))
            return 0
        self._emit(TaskProgress(0, SIGNIN_LABEL, 1, 1))
        token = str(merged["daily_token"])
        is_app = bool(merged["daily_is_app"])
        for attempt in range(self.rate_limit_retries):
            self.stop.check()
            self._pace(token)
            try:
                result = self.client.sign_in(
                    token,
                    str(account.get("uid") or ""),
                    weekday,
                    str(merged["daily_ad_id"]),
                    int(merged["daily_score"]),
                    is_app,
                )
            except Stopped:
                raise
            except SessionExpired:
                raise
            except Exception as exc:
                self._log("签到异常：%s" % exc)
                return None
            if result.get("success"):
                self._log("签到成功")
                return int(merged["daily_score"])
            if result.get("code") != CODE_RATE_LIMITED or attempt == self.rate_limit_retries - 1:
                self._log("签到失败：%s" % result.get("msg"))
                return None
            self._log("签到请求频繁，%d 秒后重试" % (self.rate_limit_backoff_ms // 1000))
            self._sleep_ms(self.rate_limit_backoff_ms)
        return None

    # ---- 单任务多轮（对齐 runMission）

    def _run_mission(
        self,
        account: Dict[str, object],
        mission: Dict[str, object],
        on_round: Callable[[int, int, int], None],
    ) -> int:
        max_count = int(mission["limit"])
        done = int(mission["done"])
        name = str(mission["name"])
        if done >= max_count:
            self._log("%s 已完成，跳过" % name)
            return 0
        if self.max_rounds and done >= self.max_rounds:
            self._log("%s 已达 --max-rounds 上限" % name)
            return 0
        uid = str(account.get("uid") or "")
        exec_token = str(account.get("app_token") if mission["is_app"] else account.get("mini_token") or "")
        if not exec_token:
            self._log("%s 缺少对应通道 token，跳过" % name)
            return 0
        is_app = bool(mission["is_app"])
        round_no = done
        gained = 0
        while round_no < max_count:
            self.stop.check()
            round_no += 1
            if self.max_rounds and round_no > self.max_rounds:
                self._log("%s 达到 --max-rounds 上限" % name)
                break
            if self.dry_run:
                self._log("[dry-run] %s (%d/%d)" % (name, round_no, max_count))
                on_round(round_no, max_count, gained)
                continue
            self._log("%s (%d/%d) 执行中…" % (name, round_no, max_count))
            on_round(round_no, max_count, gained)
            self._sleep_ms(self.mission_interval_ms)
            self._pace(exec_token)
            try:
                result = self.client.execute_mission(exec_token, uid, str(mission["ad_id"]), int(mission["score"]), is_app)
            except Stopped:
                raise
            except SessionExpired:
                raise
            except Exception as exc:
                self._log("%s (%d/%d) 结果不明确，停止该任务：%s" % (name, round_no, max_count, exc))
                return gained
            if not result.get("success") and result.get("code") == CODE_RATE_LIMITED:
                self._log("%s 请求频繁，%d 秒后重试" % (name, self.rate_limit_backoff_ms // 1000))
                self._sleep_ms(self.rate_limit_backoff_ms)
                try:
                    result = self.client.execute_mission(
                        exec_token, uid, str(mission["ad_id"]), int(mission["score"]), is_app
                    )
                except Stopped:
                    raise
                except Exception as exc:
                    self._log("%s 重试失败：%s" % (name, exc))
                    return gained
            if not result.get("success"):
                if result.get("code") == CODE_RATE_LIMITED:
                    self._log("请求频繁，跳过剩余任务")
                    return gained
                self._log("%s (%d/%d) 失败：%s" % (name, round_no, max_count, result.get("msg")))
                return gained
            gained += int(mission["score"])
        return gained

    # ---- 到账核验（对齐 verifyDelta / pointsOrNull）

    def _points_or_none(self, account: Dict[str, object]) -> Optional[Dict[str, object]]:
        pairs = self._token_pairs(account)
        if not pairs:
            return None
        last_error: Optional[Exception] = None
        for token, is_app in pairs:
            for attempt in range(self.points_query_attempts):
                try:
                    data = self.client.points(token, is_app)
                    if isinstance(data, dict):
                        data = dict(data)
                        data["channel"] = "app" if is_app else "mini"
                    return data
                except Stopped:
                    raise
                except SessionExpired as exc:
                    last_error = exc
                    return None
                except ApiError as exc:
                    last_error = exc
                    if exc.code == CODE_POINTS_NOT_FOUND:
                        # 该通道没有积分档案：换下一个 token；都换完再走任务列表兜底
                        break
                    if exc.code != CODE_RATE_LIMITED:
                        return None
                    if attempt < self.points_query_attempts - 1:
                        self._sleep_ms(self.points_query_retry_ms)
                except Exception as exc:
                    last_error = exc
                    return None
        # acc-score 全通道 code=1：改读 mission-lst 的 accScoreRsp，拿到同样的 validScore/totalScore
        for token, is_app in pairs:
            data = self.client.points_fallback(token, is_app)
            if data:
                data = dict(data)
                data["channel"] = "app" if is_app else "mini"
                self._log("积分档案缺失，取自任务列表兜底（%s）" % data["channel"])
                return data
        if last_error is not None:
            self._log("积分查询失败：%s" % last_error)
        return None

    def _verify_delta(
        self,
        account: Dict[str, object],
        before: Optional[Dict[str, object]],
        fallback: int,
    ) -> Optional[int]:
        base = (before or {}).get("total")
        if base is None:
            return None
        after = self._points_or_none(account)
        if after and after.get("total") is not None:
            # 顺手留下跑完时的余额：批量结束时写进基线文件，下次余额检查就有可比对象
            self.final_points = {
                "total": int(after["total"]),
                "channel": str(after.get("channel") or ""),
            }
        total = (after or {}).get("total")
        if total is None:
            return None
        delta = int(total) - int(base)
        if delta < 0:
            return None
        if delta == 0 and fallback > 0:
            self._log("累计积分未变化（本地估算 %d 分），以服务端为准" % fallback)
        return delta

    # ---- 一轮

    def run(self, account: Dict[str, object]) -> AccountResult:
        self.label = label_of(account)
        uid = str(account.get("uid") or "")
        if not self._token_pairs(account):
            self._log("没有可用 token，跳过")
            return AccountResult(self.label, uid, 0, False, "没有可用 token")
        if not uid:
            self._log("缺少 uid（签名要 uid 后 8 位），跳过")
            return AccountResult(self.label, uid, 0, False, "缺少 uid")

        self._emit(TaskProgress(0))
        gained = 0
        try:
            merged = self._fetch_merged(account)
        except Stopped:
            raise
        except Exception as exc:
            self._log("任务进度读取失败：%s" % exc)
            return AccountResult(self.label, uid, 0, False, "任务进度读取失败")

        before = self._points_or_none(account)
        query_failed = before is None or before.get("total") is None
        if query_failed:
            self._log("本轮开始时没有积分基准，无法核验增量")

        signin = self._run_daily_signin(account, merged)
        if signin:
            gained += signin

        daily_ad_id = str(merged["daily_ad_id"])
        valid_missions = [
            m
            for m in merged["missions"]
            if m["ad_id"] != daily_ad_id
            and int(m["limit"]) > 0
            and int(m["score"]) > 0
            and int(m["done"]) < int(m["limit"])
            and all(keyword not in str(m["name"]) for keyword in FINANCE_KEYWORDS)
        ]
        if valid_missions:
            self._log("共 %d 个可执行任务" % len(valid_missions))
        else:
            self._log("没有可执行任务")

        for mission in valid_missions:
            base = gained

            def on_round(round_no: int, total: int, mission_gained: int, _base: int = base, _m: Dict[str, object] = mission) -> None:
                # 把本任务已拿到的分数一起算进去，多轮任务在跑完前通知里的积分不会一直不动
                self._emit(TaskProgress(_base + mission_gained, str(_m["name"]), round_no, total))

            gained += self._run_mission(account, mission, on_round)

        if self.dry_run:
            self._emit(TaskProgress(0))
            return AccountResult(self.label, uid, 0, False, "[dry-run]")

        delta = self._verify_delta(account, before, gained)
        if delta is None:
            query_failed = True
        verified_points = gained if delta is None else delta
        self._emit(TaskProgress(verified_points))

        if not valid_missions and verified_points == 0:
            message = "没有可执行任务"
        elif query_failed:
            message = "到账核验失败，已核验 %d 分" % verified_points
        elif verified_points > 0:
            message = "获得 %d 分" % verified_points
        else:
            message = "任务已执行，本轮无新增积分"
        self._log("完成：%s" % message)
        final = self.final_points or {}
        return AccountResult(
            self.label,
            uid,
            verified_points,
            not query_failed,
            message,
            total=final.get("total"),
            previous_total=(before or {}).get("total"),
            channel=str(final.get("channel") or (before or {}).get("channel") or ""),
        )


# ---------------------------------------------------------------- 批量（对齐 TaskBackgroundRunner.runAll / TaskBatchController）


class BatchRunner:
    """多账号批量执行。

    mode="parallel"   按账号并发（对齐 TaskBackgroundRunner：定时任务后台路径）
    mode="sequential" 按 uid 锚定逐个执行（对齐 TaskBatchController：任务页「运行选中账号」）
    """

    def __init__(
        self,
        client_factory: Optional[Callable[[Dict[str, object]], object]] = None,
        *,
        concurrency: int = DEFAULT_CONCURRENCY,
        stop: Optional[StopToken] = None,
        switch_delay_ms: int = SWITCH_DELAY_MS,
        post_run_delay_ms: int = POST_RUN_DELAY_MS,
        on_progress: Optional[Callable[[TaskProgress, Optional[str]], None]] = None,
        on_account_start: Optional[Callable[[int, int, str], None]] = None,
        on_account_done: Optional[Callable[[AccountResult, int, int], None]] = None,
        on_log: Optional[Callable[[str], None]] = None,
        **runner_kwargs,
    ) -> None:
        self.client_factory = client_factory
        self.concurrency = max(1, min(int(concurrency), MAX_CONCURRENCY))
        self.stop = stop or StopToken()
        self.switch_delay_ms = int(switch_delay_ms)
        self.post_run_delay_ms = int(post_run_delay_ms)
        self._on_progress = on_progress
        self._on_account_start = on_account_start
        self._on_account_done = on_account_done
        self._on_log = on_log or log
        self._runner_kwargs = runner_kwargs
        self._accounts: List[Dict[str, object]] = []
        self._lock = threading.Lock()

    # ---- 工具

    def _log(self, msg: str) -> None:
        self._on_log(msg)

    def _sleep_ms(self, ms: int) -> None:
        remaining = max(0, int(ms))
        while remaining > 0:
            self.stop.check()
            chunk = min(SLEEP_SLICE_MS, remaining)
            time.sleep(chunk / 1000.0)
            remaining -= chunk
        self.stop.check()

    def _factory(self, account: Dict[str, object]):
        if self.client_factory is not None:
            return self.client_factory(account)
        raise RuntimeError("client_factory 未设置：需要网关与盐才能建立 Client")

    def _targets(self, entries: Sequence[Dict[str, object]]) -> List[Dict[str, object]]:
        out = []
        for entry in entries:
            if str(entry.get("uid") or "") and (entry.get("app_token") or entry.get("mini_token")):
                out.append(entry)
        return out

    def _run_one(self, entry: Dict[str, object], show_label: bool) -> AccountResult:
        """一个账号 = 一个 Client = 一份限流器（共用会让并行账号互相排队并写竞争）。"""
        label = label_of(entry)
        prefix = label if show_label else None

        def on_progress(progress: TaskProgress, _prefix=prefix) -> None:
            if self._on_progress:
                self._on_progress(progress, _prefix)

        runner = AccountRunner(
            self._factory(entry),
            stop=self.stop,
            on_progress=on_progress,
            on_log=self._on_log,
            **self._runner_kwargs,
        )
        try:
            return runner.run(entry)
        except Stopped:
            raise
        except SessionExpired as exc:
            self._log("%s 执行失败：会话过期：%s" % (label, exc))
            return AccountResult(label, str(entry.get("uid") or ""), 0, False, "会话过期")
        except Exception as exc:
            self._log("%s 执行失败：%s" % (label, exc))
            return AccountResult(label, str(entry.get("uid") or ""), 0, False, "执行失败")

    # ---- 并发（对齐 TaskBackgroundRunner.runAll）

    def run_parallel(self, entries: Sequence[Dict[str, object]]) -> List[AccountResult]:
        targets = self._targets(entries)
        if not targets:
            self._log("没有可执行的账号（缺少 uid 或 token）")
            return []
        # 并发模式也必须逐账号回调：GUI 的「本轮结果」就是靠它一行一行插的，
        # 只在最后把 results 一次性交给界面的话，跑到一半什么都看不到（2026-11-24 修）。
        show_label = len(targets) > 1
        # 并发度不超过账号数：多出来的许可没用，只会让日志里的「第 N 个」乱序
        slots = max(1, min(self.concurrency, len(targets)))
        semaphore = threading.Semaphore(slots)
        results: List[Optional[AccountResult]] = [None] * len(targets)

        def task(index: int, entry: Dict[str, object]) -> None:
            with semaphore:
                if self.stop.stopped:
                    return
                label = label_of(entry)
                if self._on_account_start:
                    self._on_account_start(index + 1, len(targets), label)
                self._log("开始执行 %s" % label)
                try:
                    results[index] = self._run_one(entry, show_label)
                except Stopped:
                    return

        self._log("并发度 %d（账号 %d 个）" % (slots, len(targets)))
        with ThreadPoolExecutor(max_workers=slots) as pool:
            futures = [pool.submit(task, i, entry) for i, entry in enumerate(targets)]
            finished = 0
            for future in as_completed(futures):
                try:
                    future.result()
                except Stopped:
                    self.stop.request("批量执行被停止")
                except Exception as exc:
                    self._log("工作线程异常：%s" % exc)
                finished += 1
                # 按完成顺序逐条回调（不是只在最后一次性给全量）：
                # GUI 的「本轮结果」一行一行插，跑到一半也能看到已完成账号。
                slot = futures.index(future) if future in futures else -1
                done_one = results[slot] if 0 <= slot < len(results) else None
                if done_one is not None and self._on_account_done:
                    self._on_account_done(done_one, finished, len(targets))
        done = [r for r in results if r is not None]
        return done

    # ---- 串行（对齐 TaskBatchController）

    def run_sequential(self, entries: Sequence[Dict[str, object]]) -> List[AccountResult]:
        targets = self._targets(entries)
        if not targets:
            self._log("没有可执行的账号（缺少 uid 或 token）")
            return []
        with self._lock:
            self._accounts = list(entries)
        show_label = len(targets) > 1
        total = len(targets)
        origin_uid = str(targets[0].get("uid") or "")
        current_index = 0
        results: List[AccountResult] = []
        try:
            for position, target in enumerate(targets, start=1):
                self.stop.check()
                uid = str(target.get("uid") or "")
                index = self._index_of_uid(uid)
                if index < 0:
                    self._log("账号 uid=%s 已从列表中消失，跳过" % uid)
                    continue
                if index != current_index:
                    # 账号下标在批量运行期间可能因增删账号而偏移，切号前按 uid 反查当前下标
                    current_index = index
                    self._sleep_ms(self.switch_delay_ms)
                if self._on_account_start:
                    self._on_account_start(position, total, label_of(target))
                self._log("开始执行 %s" % label_of(target))
                try:
                    result = self._run_one(target, show_label)
                except Stopped:
                    raise
                # 跑完一个账号就等积分流水落库，再单独汇总它，账号行立刻反映到账结果；
                # 只刷这一个账号，避免一次对全站发起大量 mission-lst 撞 -98
                self._sleep_ms(self.post_run_delay_ms)
                results.append(result)
                if self._on_account_done:
                    self._on_account_done(result, position, total)
        finally:
            # 无论正常结束还是被停止，都切回原账号语义并把批量状态收干净
            back = self._index_of_uid(origin_uid)
            if back >= 0:
                current_index = back
            with self._lock:
                self._accounts = []
        return results

    def _index_of_uid(self, uid: str) -> int:
        if not uid:
            return -1
        with self._lock:
            for i, entry in enumerate(self._accounts):
                if str(entry.get("uid") or "") == uid:
                    return i
        return -1

    # ---- 统一入口

    def run(self, entries: Sequence[Dict[str, object]], mode: str = "parallel") -> List[AccountResult]:
        if mode == "sequential":
            return self.run_sequential(entries)
        return self.run_parallel(entries)


class BatchController:
    """批量状态机（对齐 TaskBatchController 的 batching / start / stop 语义）。

    批量期间自己持有一份 KeepAlive：账号之间的间隙不会让保活断续。
    """

    def __init__(self, runner: BatchRunner) -> None:
        self.runner = runner
        self.stop_token = runner.stop
        self._batching = False
        self._lock = threading.Lock()

    @property
    def batching(self) -> bool:
        with self._lock:
            return self._batching

    def start(self, accounts: Sequence[Dict[str, object]], mode: str = "parallel") -> List[AccountResult]:
        if self.batching:
            self.runner._log("已在批量运行中，忽略本次启动")
            return []
        with self._lock:
            self._batching = True
        KeepAlive.begin()
        try:
            return self.runner.run(accounts, mode=mode)
        finally:
            KeepAlive.end()
            with self._lock:
                self._batching = False

    def stop(self) -> None:
        self.stop_token.request()


# ---------------------------------------------------------------- 离线假客户端（selftest 用）


class _FakeClient:
    """按 ilife798_pc.Client 的四个方法签名返回可控响应的假客户端。"""

    # 全局并发量规：跨账号统计同时进行的请求数，用于验证并发上限
    GAUGE = {"active": 0, "peak": 0}

    def __init__(self, state: Dict[str, object], lock: threading.Lock) -> None:
        self.state = state
        self.lock = lock
        self.rate_limiter = TokenRateLimiter(min_interval_ms=0)

    def mission_list(self, token: str, is_app: bool) -> Dict[str, object]:
        gauge = _FakeClient.GAUGE
        with self.lock:
            gauge["active"] = int(gauge["active"]) + 1
            gauge["peak"] = max(int(gauge["peak"]), int(gauge["active"]))
        try:
            time.sleep(float(self.state.get("latency", 0.02)))
        finally:
            with self.lock:
                gauge["active"] = int(gauge["active"]) - 1
        with self.lock:
            self.state["mission_list_calls"] = int(self.state.get("mission_list_calls", 0)) + 1
        return {
            "missions": [
                {"ad_id": "m-%s" % self.state["name"], "name": "任务A %s" % self.state["name"], "score": 3, "limit": 2, "done": 0, "is_app": is_app},
                {"ad_id": "m-shared", "name": "共享任务", "score": 2, "limit": 1, "done": 0, "is_app": is_app},
                {"ad_id": "m-finance", "name": "借贷福利", "score": 9, "limit": 1, "done": 0, "is_app": is_app},
                {"ad_id": "m-done", "name": "已完成任务", "score": 5, "limit": 1, "done": 1, "is_app": is_app},
            ],
            "week_mask": 0,
            "daily_ad_id": "signin-ad",
            "daily_score": 5,
            "is_app": is_app,
            "valid": 100,
            "total": int(self.state.get("total", 0)),
        }

    def points(self, token: str, is_app: bool) -> Dict[str, object]:
        with self.lock:
            self.state["points_calls"] = int(self.state.get("points_calls", 0)) + 1
            return {"valid": 100, "total": int(self.state.get("total", 0))}

    def execute_mission(self, token: str, uid: str, ad_id: str, score: int, is_app: bool) -> Dict[str, object]:
        with self.lock:
            self.state["total"] = int(self.state.get("total", 0)) + int(score)
            self.state["exec_calls"] = int(self.state.get("exec_calls", 0)) + 1
        return {"success": True, "code": CODE_OK, "msg": ""}

    def sign_in(self, token: str, uid: str, weekday: int, ad_id: str, score: int, is_app: bool) -> Dict[str, object]:
        with self.lock:
            if self.state.get("signed"):
                return {"success": False, "code": 1, "msg": "duplicate"}
            self.state["signed"] = True
            self.state["total"] = int(self.state.get("total", 0)) + int(score)
        return {"success": True, "code": CODE_OK, "msg": ""}


# ---------------------------------------------------------------- 命令


def _make_factory(gateway: str, app_salt: str, mini_salt: str) -> Callable[[Dict[str, object]], object]:
    def factory(_account: Dict[str, object]):
        return Client(gateway, app_salt, mini_salt)

    return factory


def clear_stop_flag(path: str) -> bool:
    """删掉遗留的停止标志；返回是否真的删了东西。

    停止标志是「文件在就等于按了停止」。上一轮停了但文件没删，下一轮一开始看到它
    就立刻停 —— 表现就是「跑完一次之后再也跑不起来」。开跑前和收尾各清一次。
    """
    if not path:
        return False
    try:
        if os.path.exists(path):
            os.remove(path)
            return True
    except OSError as exc:
        log("清理停止标志失败（%s）：%s" % (path, exc))
    return False


def start_stop_watch(path: str, stop: StopToken) -> Optional[threading.Thread]:
    """监视停止标志文件；文件出现即请求停止（等价于用户按下「停止」）。"""
    if not path:
        return None
    if clear_stop_flag(path):
        log("清掉上一轮遗留的停止标志 %s（不然这一轮刚开跑就被叫停）" % path)

    def loop() -> None:
        while not stop.stopped:
            if os.path.exists(path):
                stop.request("检测到停止标志文件 %s" % path)
                clear_stop_flag(path)  # 用掉就删，下一轮别被它秒停
                return
            time.sleep(0.5)

    thread = threading.Thread(target=loop, name="stop-watch", daemon=True)
    thread.start()
    return thread


def _classify_sources(raw: str):
    """按文件内容判断每个路径是 App 备份（对象）还是账号数组，分开交给 load_accounts。

    以前调用方必须自己分清 --import-backup / --accounts，猜错就报「缺少 accounts 数组」；
    现在给 --source 一个路径（或多个，逗号分隔），这里自己看内容决定，猜不错。
    """
    files, backups, missing = [], [], []
    for part in str(raw or "").replace(";", ",").replace("，", ",").split(","):
        path = part.strip().strip('"').strip("'")
        if not path:
            continue
        if os.name == "nt" and len(path) > 2 and path[0] in "\\/" and path[2] in "\\/":
            path = "%s:/%s" % (path[1].upper(), path[3:].replace("\\", "/"))
        if not os.path.exists(path):
            missing.append(path)
            continue
        try:
            import ilife798_quota as _quota      # 正在被原子替换时读会瞬时被拒，重试几次
            data = _quota.load_json(path)
        except Exception as exc:
            raise SystemExit("%s 不是有效 JSON：%s" % (path, exc))
        if isinstance(data, dict) and isinstance(data.get("accounts"), list):
            backups.append(path)
        elif isinstance(data, list):
            files.append(path)
        else:
            raise SystemExit("%s 认不出格式（要 App 备份或账号数组）：%s" % (path, type(data).__name__))
    if missing:
        raise SystemExit("找不到文件：%s" % "、".join(missing))
    return files, backups


def cmd_run(args) -> int:
    _load_secrets(args)
    files = list(args.accounts or [])
    backups = list(args.import_backup or [])
    if args.source:
        extra_files, extra_backups = _classify_sources(args.source)
        files += extra_files
        backups += extra_backups
    if not files and not backups:
        raise SystemExit("至少给一个账号来源：--source / --accounts / --import-backup")

    accounts = load_accounts(files, backups, args.names)
    # 一天一次 + 每日增量目标：今天跑过且达标才跳过；跑过但没拿到
    # 小程序 100 / App 200 / 双端 300（左右按 90% 算）的账号放回本轮重跑。
    try:
        import ilife798_quota as quota
        uids = [str(a.get("uid") or "") for a in accounts]
        ran = set(quota.filter_ran_today(files, uids, ledger_path=getattr(args, "daily_gain", None)))
        short = quota.ran_today_unmet(files, uids, ledger_path=getattr(args, "daily_gain", None))
    except Exception as exc:
        ran = set()
        short = []
        log("配额模块不可用，跳过「今天已跑」过滤：%s" % exc)
    if short:
        short_names = [label_of(a) for a in accounts if str(a.get("uid") or "") in short]
        log("今天跑过但未达每日增量目标，重新执行 %d 个：%s"
            % (len(short_names), "、".join(short_names)))
    if ran:
        skipped_names = [label_of(a) for a in accounts if str(a.get("uid") or "") in ran]
        log("今天已经达标，跳过 %d 个：%s（明天再跑一次即可）"
            % (len(skipped_names), "、".join(skipped_names)))
        accounts = [a for a in accounts if str(a.get("uid") or "") not in ran]
        if not accounts:
            log("本轮没有可跑账号：全部都在今天达标了（配额按天算，一天一次）")
            if args.shutdown_after:
                log("本轮一个号都没跑，不自动关机（避免白关一次机器）")
            return 0
    log("载入 %d 个账号：%s" % (len(accounts), "、".join(label_of(a) for a in accounts)))
    for account in accounts:
        channels = "+".join(name for name, key in (("App", "app_token"), ("小程序", "mini_token")) if account.get(key))
        log("  %s  uid=%s  通道=%s" % (label_of(account), account.get("uid") or "?", channels or "无"))

    workers = max(1, min(args.workers, len(accounts), MAX_CONCURRENCY))
    mode = args.mode
    log("模式 %s（%s）" % ("并发" if mode == "parallel" else "串行", "并发度 %d" % workers if mode == "parallel" else "按 uid 逐个执行"))
    if args.dry_run:
        log("dry-run：只打印计划，不发 score-send")

    stop = StopToken()
    start_stop_watch(args.stop_file, stop)
    started_at = int(time.time() * 1000)

    def on_progress(progress: TaskProgress, label: Optional[str]) -> None:
        line = progress.text(label)
        if args.progress_lines:
            print("  %s" % line, flush=True)

    def on_account_start(index: int, total: int, label: str) -> None:
        log("[%d/%d] %s" % (index, total, label))

    def on_account_done(result: AccountResult, index: int, total: int) -> None:
        log("[%d/%d] %s -> %s" % (index, total, result.label, result.message))

    runner = BatchRunner(
        _make_factory(args.gateway, args.app_salt, args.mini_salt),
        concurrency=workers,
        stop=stop,
        on_progress=on_progress if args.progress_lines else None,
        on_account_start=on_account_start,
        on_account_done=on_account_done if mode == "sequential" else None,
        max_rounds=args.max_rounds,
        dry_run=args.dry_run,
    )
    controller = BatchController(runner)

    results: List[AccountResult] = []
    stopped = False
    try:
        results = controller.start(accounts, mode=mode)
    except Stopped as exc:
        stopped = True
        log("已停止：%s" % exc)
    except KeyboardInterrupt:
        controller.stop()
        stopped = True
        log("已停止：收到 Ctrl+C")
    except SessionExpired as exc:
        log("会话过期：%s" % exc)
        if args.shutdown_after:
            log("会话过期导致中断，不自动关机")
        return 1

    elapsed_ms = int(time.time() * 1000) - started_at
    print("\n===== 汇总 =====")
    total_gained = 0
    for result in results:
        total_gained += int(result.gained or 0)
        flag = "" if result.verified else "（未核验）"
        print("%s：%s%s" % (result.label, result.message, flag))
    print("合计：%d 分，耗时 %.1f 秒%s" % (total_gained, elapsed_ms / 1000.0, "，已停止" if stopped else ""))

    if not args.dry_run and results:
        try:
            import ilife798_daily as daily
            daily.record(results, path=getattr(args, "daily_gain", None))
        except Exception as exc:
            log("记录今日增量失败：%s" % exc)
        _mark_ran(files, results)

    if not args.dry_run and results and not args.no_balance_state:
        _report_points_delta(results, args.balance_state)

    if args.no_report:
        _shutdown_after_batch(args, stopped)
        return 0

    report = {
        "mode": mode,
        "workers": workers,
        "dry_run": bool(args.dry_run),
        "stopped": stopped,
        "elapsed_ms": elapsed_ms,
        "total_gained": total_gained,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "accounts": [r.as_dict() for r in results],
    }
    removed = []
    if args.report:
        parent = os.path.dirname(os.path.abspath(args.report))
        if parent and not os.path.isdir(parent):
            os.makedirs(parent, exist_ok=True)
        with open(args.report, "w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
        log("报告已写入 %s" % args.report)
        removed = reports.prune_reports(parent, args.reports_keep)
    else:
        path, removed = reports.write_report(report, args.reports_dir, args.reports_keep)
        log("报告已写入 %s" % path)
    if removed:
        preview = "、".join(removed[:5]) + ("…" if len(removed) > 5 else "")
        log("按上限清理旧报告 %d 份：%s" % (len(removed), preview))
    clear_stop_flag(args.stop_file)
    _shutdown_after_batch(args, stopped)
    return 0


def _report_points_delta(results: List[AccountResult], path: Optional[str]) -> None:
    """跑批结束后自动显示积分增量：拿本轮跑完的累计积分和上次基线比，顺手把新基线写回去。

    只更新拿到真实累计积分的账号；没拿到数的保留旧基线，避免一次抖动把「上次」冲掉。
    """
    try:
        import ilife798_balance as balance
    except Exception as exc:
        log("积分基线模块不可用，跳过增量显示：%s" % exc)
        return

    state = balance.load_state(path)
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

    print("\n===== 积分增量（对比上次基线） =====")
    for line in balance.format_table(rows):
        print(line)
    print(balance.summary_line(rows))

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
            "source": "batch",
        }
        updated += 1
    if not updated:
        log("本轮没有拿到累计积分，积分基线未改动")
        return
    state["accounts"] = accounts
    state["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        target = balance.save_state(state, path)
        log("积分基线已更新 %d 个账号 → %s" % (updated, target))
    except Exception as exc:
        log("积分基线写入失败：%s" % exc)


def _shutdown_after_batch(args, stopped: bool = False) -> None:
    """跑批收尾的关机：放在报告 / 基线都写完之后，绝不让关机打断落盘。

    只有「真的跑完了」才关：被停止、dry-run、一个号都没跑、报错中断，一律跳过。
    """
    if not getattr(args, "shutdown_after", False):
        return
    try:
        import ilife798_power as power
    except Exception as exc:
        log("关机模块不可用，跳过关机：%s" % exc)
        return
    delay = int(getattr(args, "shutdown_delay", 0) or power.DEFAULT_DELAY_SECONDS)
    if getattr(args, "dry_run", False):
        # dry-run 连关机也只预览命令：--shutdown-after --dry-run 就能看会执行什么
        power.shutdown(delay, dry_run=True, log=lambda message: log(message))
        return
    if stopped:
        log("本轮是被停止的，不自动关机（确实要关：shutdown /s /t 60）")
        return
    result = power.shutdown(delay, log=lambda message: log(message))
    if not result.get("ok"):
        log("自动关机没成功：%s" % result.get("error"))


def _build_check_client(args) -> Callable[[Dict[str, object]], object]:
    def factory(_account: Dict[str, object]):
        return Client(args.gateway, args.app_salt, args.mini_salt)

    return factory


def cmd_accounts(args) -> int:
    """查账号积分 + 钱包余额（只读：两个 GET，不发 score-send）。

    只回答「现在到底有多少」：积分 + 钱包现金/赠送一起列；
    「比上次多了多少」不在这里 —— 跑批结束会自动算好并显示积分增量。

    永远联网实时查：不读 balance-state.json 冒充查询结果，所以不会出现「上次的数」。
    """
    import ilife798_account_info as info

    files = list(args.accounts or [])
    backups = list(args.import_backup or [])
    if args.source:
        extra_files, extra_backups = _classify_sources(args.source)
        files += extra_files
        backups += extra_backups
    if not files and not backups:
        raise SystemExit("至少给一个账号来源：--source / --accounts / --import-backup")

    accounts = load_accounts(files, backups, args.names)
    log("载入 %d 个账号（联网实时查询）" % len(accounts))

    _load_secrets(args)
    import ilife798_balance as balance
    state_path = balance.resolve_state_path(args.state)
    results = info.check_accounts(
        _build_check_client(args),
        accounts,
        workers=args.workers,
        retries=POINTS_QUERY_ATTEMPTS,
        retry_ms=POINTS_QUERY_RETRY_MS,
        log_fn=log,
    )
    if not args.no_state:
        # 顺手把查到的积分写回基线：下次跑批结束就有了「上次」可比
        state = balance.load_state(state_path)
        entries = dict(state.get("accounts") or {})
        for result in results:
            # 基线里的 total 必须仍是 totalScore：跑批的积分增量靠它算，
            # 换成可用积分会让「跑一轮该涨多少」全算错。
            if result.get("accumulated") is None or not result.get("uid"):
                continue
            entries[result["uid"]] = {
                "label": result["label"],
                "uid": result["uid"],
                "channel": result.get("channel") or "",
                "valid": result.get("available"),
                "total": int(result["accumulated"]),
                "checked_at": result.get("checked_at") or time.strftime("%Y-%m-%d %H:%M:%S"),
                "source": "accounts",
            }
        if entries:
            state["accounts"] = entries
            state["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            try:
                saved = balance.save_state(state, state_path)
                log("积分基线已更新 → %s" % saved)
            except Exception as exc:
                log("基线写入失败：%s" % exc)

    print("\n===== 账号积分与余额 =====")
    for line in info.format_table(results):
        print(line)
    print(info.summary_line(results))

    if args.json:
        text = json.dumps(info.payload(results, state_path),
                          ensure_ascii=False, indent=2)
        if args.json == "-":
            print(text)
        else:
            parent = os.path.dirname(os.path.abspath(args.json))
            if parent and not os.path.isdir(parent):
                os.makedirs(parent, exist_ok=True)
            with open(args.json, "w", encoding="utf-8") as handle:
                handle.write(text)
            log("查询结果已写入 %s" % args.json)

    if not args.no_report:
        report = info.payload(results, state_path)
        report["mode"] = "accounts"
        report["workers"] = max(1, min(int(args.workers or 1), len(accounts) or 1))
        report["dry_run"] = True
        report["stopped"] = False
        report["elapsed_ms"] = 0
        report["total_gained"] = report["summary"]["available_sum"]
        try:
            path, removed = reports.write_report(report, args.reports_dir, args.reports_keep, prefix="accounts")
            log("报告已写入 %s" % path)
            if removed:
                log("按上限清理旧报告 %d 份" % len(removed))
        except Exception as exc:
            log("报告写入失败：%s" % exc)

    return 0 if info.summarize(results)["failed"] == 0 else 1


def _mark_ran(paths, results):
    """跑完一轮后记「今天跑过了」：只写 last_run，不动到期日、不动 token。

    只在真实运行（非 dry-run）且确有账号跑过时调用。
    配额是纯日期制（到期日 + 一天一次），这里不再扣次数、也不再删账号。
    """
    try:
        import ilife798_quota as quota
    except Exception as exc:
        log("配额模块不可用，跳过记录今天已跑：%s" % exc)
        return
    uids = [str(getattr(item, "uid", "") or "") for item in results]
    try:
        report = quota.mark_ran(list(paths or []), uids)
    except Exception as exc:
        # 写 last_run 失败不该让「已经跑完的一轮」在收尾时崩掉：最坏是今天能重跑一次
        log("记录「今天已跑」失败（不影响本轮结果）：%s" % exc)
        return
    for label in report["marked"]:
        log("%s 记下今天已跑（明天自动恢复）" % label)


def cmd_selftest(_args) -> int:
    ok = True

    def check(label: str, got, want) -> None:
        nonlocal ok
        if got != want:
            ok = False
            print("FAIL %s\n  got  %r\n  want %r" % (label, got, want))
        else:
            print("ok   %s" % label)

    # 1. 进度文案（对齐 TaskProgress.kt 的 bodyLines）
    check("单账号进度只有一行", TaskProgress(0).body_lines(None), ["积分:0"])
    check("多账号第一行带账号前缀", TaskProgress(12).body_lines("账号A"), ["账号A | 积分:12"])
    check("空白账号名不加前缀", TaskProgress(12).body_lines("   "), ["积分:12"])
    check("进度单行文本", TaskProgress(7, "任务A", 1, 2).text("账号A"), "账号A | 积分:7 / 任务A (1/2)")
    check("任务行格式", TaskProgress(12, "任务A", 2, 3).body_lines(None), ["积分:12", "任务A (2/3)"])
    check("total=0 时不显示任务行", TaskProgress(5, "任务A", 1, 0).body_lines(None), ["积分:5"])

    # 2. 保活计数（对齐 TaskKeepAlive：最后一个持有者才真正关闭）
    KeepAlive.reset()
    states: List[bool] = []
    original_hook = KeepAlive.hook
    KeepAlive.hook = staticmethod(lambda enabled: states.append(enabled))
    try:
        KeepAlive.begin()
        KeepAlive.begin()
        check("两层持有保活", KeepAlive.active_count(), 2)
        check("只开一次平台通道", states, [True])
        KeepAlive.end()
        check("中间层释放不断开", states, [True])
        KeepAlive.end()
        check("最后一层释放才关闭", states, [True, False])
        KeepAlive.end()
        check("未持有时释放不减成负数", KeepAlive.active_count(), 0)
    finally:
        KeepAlive.hook = original_hook
        KeepAlive.reset()

    # 3. 停止语义
    token = StopToken()
    token.request("测试停止")
    try:
        token.check()
        check("停止后 check 抛 Stopped", "no-raise", "raise")
    except Stopped:
        check("停止后 check 抛 Stopped", "raise", "raise")

    # 3b. 停止标志用后即删：上一轮的 STOP 文件不能把下一轮秒停
    _flag_dir = tempfile.mkdtemp(prefix="ilife798-stop-")
    _flag = os.path.join(_flag_dir, "STOP")
    with open(_flag, "w", encoding="utf-8") as _handle:
        _handle.write("stop")
    _token = StopToken()
    start_stop_watch(_flag, _token)
    time.sleep(0.2)
    check("遗留 STOP 在开跑时被清掉", os.path.exists(_flag), False)
    check("清掉遗留标志不算停止", _token.stopped, False)
    with open(_flag, "w", encoding="utf-8") as _handle:
        _handle.write("stop")
    time.sleep(0.7)
    check("跑中出现的 STOP 会停止", _token.stopped, True)
    check("跑中的 STOP 用掉就删", os.path.exists(_flag), False)
    shutil.rmtree(_flag_dir, ignore_errors=True)

    # 4. 并发上限与合并去重
    lock = threading.Lock()
    peak = {"value": 0}

    # 每个账号独立 state：积分各自累计，才能验到账增量
    states_by_name: Dict[str, Dict[str, object]] = {}

    def factory_isolated(account: Dict[str, object]):
        name = str(account.get("name") or "?")
        with lock:
            st = states_by_name.setdefault(name, {"name": name, "total": 0, "latency": 0.05})
        return _FakeClient(st, lock)

    accounts = [
        {"name": "账号A", "uid": "652663612", "app_token": "tokenA-app-12345678"},
        {"name": "账号B", "uid": "652663613", "app_token": "tokenB-app-87654321"},
        {"name": "账号C", "uid": "652663614", "app_token": "tokenC-app-11112222"},
        {"name": "无token", "uid": "", "app_token": ""},
    ]
    runner = BatchRunner(
        factory_isolated,
        concurrency=2,
        mission_interval_ms=0,
        rate_limit_backoff_ms=0,
        points_query_retry_ms=0,
        on_log=lambda _m: None,
    )
    results = runner.run_parallel(accounts)
    check("按账号过滤掉无 token 的条目", len(results), 3)
    check("并发上限 = min(workers, 账号数) = 2", _FakeClient.GAUGE["peak"], 2)
    check("每个账号都核验了到账", [r.verified for r in results], [True, True, True])
    # 每账号：签到 5 + 任务A 3x2=6 + 共享任务 2x1=2（合并后按 adId 只跑一次）= 13；借贷福利与已完成任务被过滤
    check("单账号到账 13 分", sorted(r.gained for r in results), [13, 13, 13])
    check("账号名出现在结果里", sorted(r.label for r in results), ["账号A", "账号B", "账号C"])

    # 5. 合并去重：两通道同名任务只保留一条，limit 取大
    merged = merge_missions_max([
        {"missions": [{"ad_id": "x", "name": "任务", "score": 2, "limit": 1, "done": 0, "is_app": True}]},
        {"missions": [{"ad_id": "x", "name": "任务", "score": 3, "limit": 2, "done": 1, "is_app": False}]},
    ])
    check("合并后只剩一条", len(merged), 1)
    check("limit 取大、score 取大、done 取大", (merged[0]["limit"], merged[0]["score"], merged[0]["done"]), (2, 3, 1))

    # 6. 串行模式：按 uid 锚定、逐个执行、结果顺序与输入一致
    states_by_name.clear()
    _FakeClient.GAUGE.update(active=0, peak=0)
    runner2 = BatchRunner(factory_isolated, concurrency=3, switch_delay_ms=0, post_run_delay_ms=0,
                          mission_interval_ms=0, rate_limit_backoff_ms=0, points_query_retry_ms=0,
                          on_log=lambda _m: None)
    seq = runner2.run_sequential(accounts)
    check("串行结果条数", len(seq), 3)
    check("串行结果顺序", [r.label for r in seq], ["账号A", "账号B", "账号C"])
    check("串行同时只跑一个账号（peak=1）", _FakeClient.GAUGE["peak"], 1)

    # 7. 停止后一个账号都不再启动
    states_by_name.clear()
    stop2 = StopToken()
    stop2.request("测试预停止")
    calls = {"n": 0}

    def factory_stop(account: Dict[str, object]):
        calls["n"] += 1
        with lock:
            st = states_by_name.setdefault("stop", {"name": "stop", "total": 0, "latency": 0.0})
        return _FakeClient(st, lock)

    runner3 = BatchRunner(factory_stop, concurrency=1, stop=stop2, switch_delay_ms=0,
                          post_run_delay_ms=0, mission_interval_ms=0,
                          rate_limit_backoff_ms=0, points_query_retry_ms=0,
                          on_log=lambda _m: None)
    try:
        runner3.run_sequential(accounts[:2])
        check("停止后 run_sequential 抛 Stopped", "no-raise", "raise")
    except Stopped:
        check("停止后 run_sequential 抛 Stopped", "raise", "raise")
    check("停止后没有创建任何账号客户端", calls["n"], 0)
    check("停止后并行批量不返回结果", runner3.run_parallel(accounts[:2]), [])

    # 8. dry-run 不发写请求
    states_by_name.clear()
    runner4 = BatchRunner(factory_isolated, concurrency=1, switch_delay_ms=0, post_run_delay_ms=0,
                          mission_interval_ms=0, rate_limit_backoff_ms=0, points_query_retry_ms=0,
                          dry_run=True, on_log=lambda _m: None)
    dry = runner4.run_parallel(accounts[:1])
    check("dry-run 结果文案", [r.message for r in dry], ["[dry-run]"])
    check("dry-run 未加分", states_by_name["账号A"]["total"], 0)

    print("\n%s" % ("全部通过" if ok else "存在失败"))
    return 0 if ok else 1


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(description="ILife798 PC 多账号并行跑任务")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def common(sp) -> None:
        sp.add_argument("--gateway", help="API 网关，如 https://i.ilife798.com/api/v1")
        sp.add_argument("--app-salt", help="SIGN_SALT（ApplicationType 1,1）")
        sp.add_argument("--mini-salt", help="MINI_SIGN_SALT（ApplicationType 1,5）")

    s0 = sub.add_parser("selftest", help="离线校验进度文案 / 保活 / 并发 / 合并 / 停止")
    s0.set_defaults(func=cmd_selftest)

    s1 = sub.add_parser("run", help="多账号跑积分任务")
    common(s1)
    s1.add_argument("--accounts", nargs="*", default=[], help="accounts.json 路径，可多个")
    s1.add_argument("--import-backup", action="append", default=[],
                    help="直接导入 App 导出的备份 JSON（传 - 从标准输入读）")
    s1.add_argument("--names", help="只跑指定账号，逗号分隔（名字或 uid）")
    s1.add_argument("--mode", default="parallel", choices=["parallel", "sequential"],
                    help="parallel=按账号并发（默认）；sequential=按 uid 逐个执行")
    s1.add_argument("--workers", type=int, default=DEFAULT_CONCURRENCY, help="账号级并发数，默认 3")
    s1.add_argument("--max-rounds", type=int, default=0, help="单任务最多执行轮次，0 不限")
    s1.add_argument("--dry-run", action="store_true", help="只打印计划，不发 score-send")
    s1.add_argument("--stop-file", help="出现该文件即停止（等价于按「停止」）")
    s1.add_argument("--source", help="账号源，自动识别备份/数组，多个用逗号分隔")
    s1.add_argument("--report", help="报告文件路径；不给则写到固定目录的报告文件夹")
    s1.add_argument("--reports-dir", help="报告目录，默认 C:/ilife798/reports")
    s1.add_argument("--reports-keep", type=int, default=30, help="报告最多保留几份，0=不限，默认 30")
    s1.add_argument("--no-report", action="store_true", help="不写报告")
    s1.add_argument("--progress-lines", action="store_true", help="逐条打印进度行（通知正文格式）")
    s1.add_argument("--balance-state", help="积分基线文件（跑批结束按它算增量），默认 C:/ilife798/balance-state.json")
    s1.add_argument("--no-balance-state", action="store_true", help="不读也不写积分基线（不显示对比上次的增量）")
    s1.add_argument("--daily-gain", help="每日增量账本文件，默认 C:/ilife798/daily-gain.json；"
                                         "目标：小程序 100 / App 200 / 双端 300（左右按 90%% 算达标）")
    s1.add_argument("--shutdown-after", action="store_true",
                    help="跑批结束后关机（Windows 用 shutdown /s；被停止或 dry-run 时不关）")
    s1.add_argument("--shutdown-delay", type=int, default=60,
                    help="关机倒计时秒数，默认 60；期间可 shutdown /a 取消")
    s1.set_defaults(func=cmd_run)


    s3 = sub.add_parser("accounts", help="查账号积分 + 钱包余额（只读，不发 score-send）")
    common(s3)
    s3.add_argument("--accounts", nargs="*", default=[], help="accounts.json 路径，可多个")
    s3.add_argument("--import-backup", action="append", default=[],
                    help="直接导入 App 导出的备份 JSON（传 - 从标准输入读）")
    s3.add_argument("--source", help="账号源，自动识别备份/数组，多个用逗号分隔")
    s3.add_argument("--names", help="只查指定账号，逗号分隔（名字或 uid）")
    s3.add_argument("--workers", type=int, default=DEFAULT_CONCURRENCY, help="账号级并发数，默认 3")
    s3.add_argument("--state", help="基线文件，默认 C:/ilife798/balance-state.json")
    s3.add_argument("--no-state", action="store_true", help="只读不写：不更新积分基线")
    s3.add_argument("--json", nargs="?", const="-", help="把结果写成 JSON；不给值则打到标准输出")
    s3.add_argument("--reports-dir", help="报告目录，默认 C:/ilife798/reports")
    s3.add_argument("--reports-keep", type=int, default=30, help="报告最多保留几份，0=不限，默认 30")
    s3.add_argument("--no-report", action="store_true", help="不写报告")
    s3.set_defaults(func=cmd_accounts)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
