# -*- coding: utf-8 -*-
"""跑批结束后的自动关机：只造命令 + 执行，什么时候关由调用方（PySide6 图形界面 / 跑批子命令）决定。

为什么单独一个模块：
    - 关机是所有入口共用的一步，但它是「有副作用且不可撤销」的操作，不能散在各处写死；
    - 只在被明确要求时才执行，测试可以整体打桩（shutdown() 默认 dry_run=False，
      但 unit test 会把 subprocess.run 换成假的），不会真把跑测试的机器关掉；
    - Windows 用 shutdown /s /t <秒> /c <提示>：留倒计时，反悔就 shutdown /a；
    - 别的平台按各自命令走，不认识的平台直接返回失败，绝不猜。

约定：模块里不 print，日志一律走调用方给的回调（GUI 接到日志窗、CLI 接 print）。
"""

from __future__ import annotations

import os
import subprocess
import sys
from typing import Dict, List, Optional

#: 倒计时默认 60 秒：够看清「已安排关机」，又不会让人等太久；期间 shutdown /a 可取消。
DEFAULT_DELAY_SECONDS = 60

#: 写进系统关机提示框的一句话（Windows 只认 /c 后面的文本）。
SHUTDOWN_MESSAGE = "ILife798 跑批结束，%d 秒后关机（取消：shutdown /a）"


def current_platform() -> str:
    """粗分平台：windows / darwin / linux；其余原样返回 os.name（比如 java）。"""
    if os.name == "nt":
        return "windows"
    if sys.platform == "darwin":
        return "darwin"
    if sys.platform.startswith("linux"):
        return "linux"
    return os.name or "unknown"


def normalize_platform(name: Optional[str]) -> str:
    """把 os.name / sys.platform / 人写的别名统一成 windows / darwin / linux / unknown。"""
    value = str(name or "").strip().lower()
    if value in ("nt", "win", "win32", "windows", "cygwin", "msys"):
        return "windows"
    if value in ("darwin", "mac", "macos", "osx"):
        return "darwin"
    if value in ("posix", "linux", "linux2", "unix"):
        return "linux"
    return "unknown"


def shutdown_command(delay: int = DEFAULT_DELAY_SECONDS,
                     platform: Optional[str] = None) -> Optional[List[str]]:
    """给出关机命令行；不认识的平台返回 None（调用方据此报「不支持」，别瞎猜命令）。"""
    seconds = max(0, int(delay or 0))
    target = normalize_platform(platform if platform is not None else current_platform())
    if target == "windows":
        return ["shutdown", "/s", "/t", str(seconds), "/c", SHUTDOWN_MESSAGE % seconds]
    if target == "darwin":
        # macOS 没有「带倒计时的关机」命令，交给 System Events；反悔就直接点取消
        return ["osascript", "-e", 'tell application "System Events" to shut down']
    if target == "linux":
        return ["systemctl", "poweroff"]
    return None


def describe(delay: int = DEFAULT_DELAY_SECONDS) -> str:
    """给界面提示用的一句话，别让用户猜「关机」到底怎么关。"""
    seconds = max(0, int(delay or 0))
    return "跑完 %d 秒后关机，期间可用 shutdown /a 取消" % seconds


def shutdown(delay: int = DEFAULT_DELAY_SECONDS, dry_run: bool = False,
             log=None, platform: Optional[str] = None) -> Dict[str, object]:
    """执行关机。返回 {ok, command, dry_run, error}，永不抛异常。

    dry_run=True 只回报「本该执行什么」，不碰系统 —— 测试和 GUI 预览都走这条。
    """
    emit = log or (lambda _message: None)
    command = shutdown_command(delay, platform)
    if not command:
        message = "当前平台不支持自动关机（platform=%s）" % (platform or current_platform())
        emit(message)
        return {"ok": False, "command": None, "dry_run": bool(dry_run), "error": message}
    if dry_run:
        emit("dry-run：本应执行 %s" % " ".join(command))
        return {"ok": True, "command": command, "dry_run": True, "error": ""}
    try:
        completed = subprocess.run(command, check=False, capture_output=True, text=True)
    except Exception as exc:  # 命令不存在 / 没权限 / 被安全软件拦
        message = "关机命令没跑起来：%s" % exc
        emit(message)
        return {"ok": False, "command": command, "dry_run": False, "error": message}
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        message = "关机命令退出码 %d%s" % (completed.returncode, ("：" + detail) if detail else "")
        emit(message)
        return {"ok": False, "command": command, "dry_run": False, "error": message}
    emit("已安排关机：%s（取消：shutdown /a）" % " ".join(command))
    return {"ok": True, "command": command, "dry_run": False, "error": ""}
