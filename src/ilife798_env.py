# -*- coding: utf-8 -*-
"""运行环境自检 + 自动补全：`python ilife798_env.py` 一条命令把能自动修的都修掉。

检查项（顺序执行，互不短路，一次把问题全说出来）：

    python  解释器版本 >= 3.8（硬门槛，不满足直接退出 2）
    encoding 控制台编码 / PYTHONUTF8，中文输出不乱码
    stdlib  纯标准库依赖是否齐全（urllib / json / hashlib / ssl …）
    modules 同目录的 ilife798_*.py 是否都在（缺了就是压缩包没解全）
    dirs    C:/ilife798 与 reports 子目录，能建能写
    files   accounts.json / balance-state.json 是否存在、是不是合法 JSON
    network 网关 TCP+TLS 连通性（只做提示，不通不算失败）

能自动补的：

    - 建 C:/ilife798 与 C:/ilife798/reports
    - accounts.json 不存在就写一个空数组模板（不会被当成真账号）
    - balance-state.json 损坏就备份成 .broken 并重建
    - 生成/刷新 C:/ilife798/env.bat（UTF-8 环境变量，双击跑脚本不设置也能用）
    - 写一份 C:/ilife798/env-report.json 便于排查

退出码：0 全部通过；1 有项目已自动修复；2 有硬门槛不满足（比如 Python 太老）。
"""

from __future__ import annotations

import json
import os
import socket
import ssl
import sys
import time
from typing import Dict, List, Optional, Tuple

MIN_PYTHON = (3, 8)

DATA_DIR = os.environ.get("ILIFE798_DATA_DIR") or "C:/ilife798"
ACCOUNTS_FILE = "accounts.json"
BALANCE_FILE = "balance-state.json"
REPORTS_DIR = "reports"
ENV_BAT = "env.bat"
REPORT_FILE = "env-report.json"

GATEWAY_HOST = "i.ilife798.com"
GATEWAY_PORT = 443

OK = "OK"
FIXED = "FIXED"
WARN = "WARN"
FAIL = "FAIL"

STATUS_ORDER = {OK: 0, FIXED: 1, WARN: 2, FAIL: 3}

REQUIRED_MODULES = ("urllib.request", "urllib.parse", "json", "hashlib", "ssl", "threading", "concurrent.futures")
SIBLING_MODULES = ("ilife798_pc", "ilife798_batch", "ilife798_store", "ilife798_quota", "ilife798_reports", "ilife798_balance", "ilife798_account_info", "ilife798_captcha",
                   "ilife798_power", "ilife798_sync", "ilife798_action", "ilife798_exe",
                   "ilife798_gui", "ilife798_gui_main", "ilife798_gui_pages", "ilife798_gui_dialogs",
                   "ilife798_gui_workers", "ilife798_gui_widgets", "ilife798_gui_theme")


class Row:
    """一行检查结果。"""

    def __init__(self, item: str, status: str, detail: str, fix: str = "") -> None:
        self.item = item
        self.status = status
        self.detail = detail
        self.fix = fix

    def as_dict(self) -> Dict[str, object]:
        return {"item": self.item, "status": self.status, "detail": self.detail, "fix": self.fix}


def _width(text: str) -> int:
    width = 0
    for char in text:
        width += 2 if ord(char) > 0x2E80 else 1
    return width


def _pad(text: str, width: int) -> str:
    return text + " " * max(0, width - _width(text))


def _norm(path: str) -> str:
    path = (path or "").strip().strip('"').strip("'")
    if os.name == "nt" and len(path) > 2 and path[0] in "\\/" and path[2] in "\\/":
        path = "%s:/%s" % (path[1].upper(), path[3:].replace("\\", "/"))
    return os.path.normpath(path)


# ---------------------------------------------------------------- 检查项


def check_python() -> Row:
    """解释器版本：唯一的硬门槛。"""
    version = sys.version_info
    text = "%d.%d.%d" % (version.major, version.minor, version.micro)
    if version[:2] < MIN_PYTHON:
        return Row("python", FAIL, "%s 太老，需要 %d.%d+" % (text, MIN_PYTHON[0], MIN_PYTHON[1]),
                   "到 https://www.python.org/downloads/ 装新版，安装时勾选 Add python.exe to PATH")
    if version[:2] >= (3, 13):
        return Row("python", WARN, "%s 很新，脚本仍按 3.8 语法写，正常可用" % text)
    return Row("python", OK, text)


def check_encoding() -> Tuple[Row, bool]:
    """控制台编码：中文乱码的根因，顺手记下要不要写 env.bat。"""
    stdout_enc = (getattr(sys.stdout, "encoding", "") or "").lower()
    utf8_mode = bool(getattr(sys.flags, "utf8_mode", 0))
    env_utf8 = os.environ.get("PYTHONUTF8") == "1"
    detail = "stdout=%s utf8_mode=%s PYTHONUTF8=%s" % (stdout_enc or "?", "on" if utf8_mode else "off",
                                                          "1" if env_utf8 else "off")
    if utf8_mode or env_utf8 or stdout_enc in ("utf-8", "utf8"):
        return Row("encoding", OK, detail), False
    return Row("encoding", WARN, detail, "已生成 env.bat（PYTHONUTF8=1 + chcp 65001），用它启动就不会乱码"), True


def check_stdlib() -> Row:
    """标准库依赖：本工具声称零第三方依赖，这里就是验收。"""
    missing: List[str] = []
    for name in REQUIRED_MODULES:
        try:
            __import__(name)
        except Exception:
            missing.append(name)
    if missing:
        return Row("stdlib", FAIL, "缺少标准库模块：%s" % "、".join(missing),
                   "标准库缺失通常是 Python 装残了，重装一遍官方安装包")
    return Row("stdlib", OK, "%d 个模块齐全（无第三方依赖）" % len(REQUIRED_MODULES))


def check_modules() -> Row:
    """同目录的脚本：压缩包没解全、或者被 antivirus 吃掉一个，都在这里暴露。"""
    here = os.path.dirname(os.path.abspath(__file__))
    missing = [name + ".py" for name in SIBLING_MODULES
               if not os.path.isfile(os.path.join(here, name + ".py"))]
    if missing:
        return Row("modules", FAIL, "同目录缺：%s" % "、".join(missing),
                   "重新解压 release 压缩包，tools 目录要和启动脚本放在一起")
    return Row("modules", OK, "%d 个脚本齐全（%s）" % (len(SIBLING_MODULES), here))


def ensure_dir(path: str) -> Tuple[bool, str]:
    try:
        os.makedirs(path, exist_ok=True)
    except Exception as exc:
        return False, str(exc)
    probe = os.path.join(path, ".write-test")
    try:
        with open(probe, "w", encoding="utf-8") as handle:
            handle.write("ok")
        os.remove(probe)
    except Exception as exc:
        return False, str(exc)
    return True, path


def check_dirs() -> List[Row]:
    """数据目录：不存在就建，建不了才是失败。"""
    rows: List[Row] = []
    root = _norm(DATA_DIR)
    ok, detail = ensure_dir(root)
    if ok:
        rows.append(Row("data dir", OK, root))
    else:
        rows.append(Row("data dir", FAIL, "%s 建不了/写不进：%s" % (root, detail),
                        "换成有写权限的目录，或先设 ILIFE798_DATA_DIR 环境变量"))
    reports = os.path.join(root, REPORTS_DIR)
    ok2, detail2 = ensure_dir(reports)
    if ok2:
        rows.append(Row("reports", OK, reports))
    else:
        rows.append(Row("reports", FAIL, "%s 建不了/写不进：%s" % (reports, detail2), "同上"))
    return rows


def check_accounts() -> Row:
    """accounts.json：不存在就放一个空数组，别让第一次跑批报「找不到账号源」。"""
    path = os.path.join(_norm(DATA_DIR), ACCOUNTS_FILE)
    if not os.path.isfile(path):
        try:
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("[]\n")
        except Exception as exc:
            return Row("accounts.json", FAIL, "建不出来：%s" % exc, "检查 C:/ilife798 的写权限")
        return Row("accounts.json", FIXED, "原来不存在，已建空模板 %s" % path,
                   "打开图形界面（gui.bat），在账号页「录入」/「登录」把号填进去")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except Exception as exc:
        return Row("accounts.json", FAIL, "不是合法 JSON：%s" % exc, "修复或删掉这个文件，再跑一次本检查")
    if isinstance(data, list):
        if not data:
            return Row("accounts.json", WARN, "0 个账号（合法但空）", "打开图形界面，在账号页「录入」/「登录」")
        return Row("accounts.json", OK, "%d 个账号" % len(data))
    if isinstance(data, dict):
        return Row("accounts.json", OK, "App 备份格式（对象）")
    return Row("accounts.json", WARN, "认不出的类型：%s" % type(data).__name__, "确认文件没被别的工具改坏")


def check_balance_state() -> Row:
    """积分基线：损坏就挪走重建，别让跑批因为一个坏 JSON 少打一段增量。"""
    path = os.path.join(_norm(DATA_DIR), BALANCE_FILE)
    if not os.path.isfile(path):
        return Row("balance-state.json", OK, "还没有（第一次跑批结束会自动建）")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        accounts = data.get("accounts") if isinstance(data, dict) else None
        count = len(accounts) if isinstance(accounts, dict) else 0
        return Row("balance-state.json", OK, "%d 个账号的基线" % count)
    except Exception as exc:
        broken = path + ".broken"
        try:
            os.replace(path, broken)
            return Row("balance-state.json", FIXED, "原文件损坏（%s），已挪到 %s" % (exc, broken),
                       "下次跑批会重建基线；第一次会全部记「首次基线」")
        except Exception as exc2:
            return Row("balance-state.json", FAIL, "损坏且挪不动：%s / %s" % (exc, exc2), "手工删掉这个文件")


def write_env_bat() -> Row:
    """生成 env.bat：把 UTF-8 三件套固化下来，双击脚本不设置也正常。"""
    path = os.path.join(_norm(DATA_DIR), ENV_BAT)
    lines = [
        "@echo off",
        "rem 由 ilife798_env.py 生成：在这个窗口里跑 python 脚本不会有中文乱码",
        "chcp 65001 >nul",
        "set PYTHONUTF8=1",
        "set PYTHONIOENCODING=utf-8",
        "echo [ilife798] UTF-8 环境已就绪，可以直接跑 python 脚本。",
    ]
    try:
        with open(path, "w", encoding="utf-8", newline="\r\n") as handle:
            handle.write("\r\n".join(lines) + "\r\n")
    except Exception as exc:
        return Row("env.bat", WARN, "写不出来：%s" % exc, "没有也不影响，脚本自己会降级")
    return Row("env.bat", OK, path)


def check_network(host: str = GATEWAY_HOST, port: int = GATEWAY_PORT, timeout: float = 6.0) -> Row:
    """网关连通性：只提示不判死，机房维护时不该卡住本地自检。"""
    try:
        raw = socket.create_connection((host, port), timeout=timeout)
    except Exception as exc:
        return Row("network", WARN, "连不上 %s:%d（%s）" % (host, port, exc),
                   "查代理/防火墙；离线用 --offline 跳过这项")
    try:
        context = ssl.create_default_context()
        with context.wrap_socket(raw, server_hostname=host) as tls:
            cipher = tls.cipher()
            return Row("network", OK, "%s:%d TLS 握手成功（%s）" % (host, port, cipher[0] if cipher else "?"))
    except Exception as exc:
        return Row("network", WARN, "TCP 通了但 TLS 失败：%s" % exc, "系统证书/中间人代理问题")
    finally:
        try:
            raw.close()
        except Exception:
            pass


# ---------------------------------------------------------------- 输出


def render(rows: List[Row]) -> List[str]:
    headers = ["检查项", "状态", "结果", "怎么办"]
    table = []
    for row in rows:
        table.append([row.item, row.status, row.detail, row.fix or ""])
    widths = [max([_width(headers[i])] + [_width(r[i]) for r in table]) for i in range(len(headers))]
    lines = ["  ".join(_pad(headers[i], widths[i]) for i in range(len(headers))).rstrip()]
    lines.append("  ".join("-" * widths[i] for i in range(len(headers))))
    for r in table:
        lines.append("  ".join(_pad(r[i], widths[i]) for i in range(len(headers))).rstrip())
    return lines


def summarize(rows: List[Row]) -> Dict[str, int]:
    counts = {OK: 0, FIXED: 0, WARN: 0, FAIL: 0}
    for row in rows:
        counts[row.status] = counts.get(row.status, 0) + 1
    return counts


def save_report(rows: List[Row], path: Optional[str] = None) -> str:
    target = path or os.path.join(_norm(DATA_DIR), REPORT_FILE)
    payload = {
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "python": sys.version,
        "executable": sys.executable,
        "cwd": os.getcwd(),
        "data_dir": _norm(DATA_DIR),
        "summary": summarize(rows),
        "items": [row.as_dict() for row in rows],
    }
    try:
        parent = os.path.dirname(target)
        if parent and not os.path.isdir(parent):
            os.makedirs(parent, exist_ok=True)
        with open(target, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
    except Exception:
        return ""
    return target


def run_checks(offline: bool = False, gateway: str = GATEWAY_HOST) -> List[Row]:
    rows: List[Row] = []
    python_row = check_python()
    rows.append(python_row)
    if python_row.status != FAIL:
        encoding_row, _needs_env_bat = check_encoding()
        rows.append(encoding_row)
    rows.append(check_stdlib())
    rows.append(check_modules())
    rows.extend(check_dirs())
    rows.append(check_accounts())
    rows.append(check_balance_state())
    rows.append(write_env_bat())
    if not offline:
        rows.append(check_network(gateway))
    return rows


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    offline = "--offline" in args
    quiet = "--quiet" in args
    gateway = GATEWAY_HOST
    for index, item in enumerate(args):
        if item == "--host" and index + 1 < len(args):
            gateway = args[index + 1]

    rows = run_checks(offline=offline, gateway=gateway)
    counts = summarize(rows)

    if not quiet:
        print("===== 运行环境自检 =====")
        for line in render(rows):
            print(line)
        print("")
        print("通过 %d · 已修复 %d · 提示 %d · 失败 %d" % (counts[OK], counts[FIXED], counts[WARN], counts[FAIL]))

    blocking = [row for row in rows if row.status == FAIL]
    for row in blocking:
        if not quiet:
            print("  卡住：%s —— %s" % (row.item, row.fix or row.detail))

    report = save_report(rows)
    if report and not quiet:
        print("报告：%s" % report)

    if blocking:
        return 2
    if counts[FIXED]:
        if not quiet:
            print("已自动补全 %d 项，重跑一遍确认全部通过即可。" % counts[FIXED])
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
