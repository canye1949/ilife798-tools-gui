# -*- coding: utf-8 -*-
"""报告输出：固定目录 + 保留份数上限。

两个入口（batch 跑批子命令 / PySide6 图形界面）都走这里，保证报告落在同一个文件夹，
并且只留最近 N 份，免得半年后目录里堆几千个 report-*.json。

命名规则 report-YYYYmmdd-HHMMSS.json；只清理符合这个规则的文件，别的东西不碰。
"""

from __future__ import annotations

import glob
import json
import os
import time
from typing import Dict, List, Optional, Tuple

REPORTS_DIR = "C:/ilife798/reports"
DEFAULT_KEEP = 30
PATTERN = "report-*.json"


def resolve_dir(path: Optional[str] = None) -> str:
    """统一成 Windows 风格路径；顺手还原 git-bash 传进来的 /c/... 形态。"""
    target = (path or "").strip().strip('"').strip("'")
    if not target:
        target = REPORTS_DIR
    if os.name == "nt" and len(target) > 2 and target[0] in "\\/" and target[2] in "\\/":
        target = "%s:/%s" % (target[1].upper(), target[3:].replace("\\", "/"))
    return os.path.normpath(target)


def ensure_dir(path: Optional[str] = None) -> str:
    target = resolve_dir(path)
    os.makedirs(target, exist_ok=True)
    return target


def new_path(dir_path: Optional[str] = None, prefix: str = "report", when: Optional[time.struct_time] = None) -> str:
    """生成一个不重名的报告路径（同一秒多次生成会加序号）。"""
    folder = ensure_dir(dir_path)
    now = time.time() if when is None else time.mktime(when)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    millis = int(round((now - int(now)) * 1000)) % 1000
    candidate = os.path.join(folder, "%s-%s-%03d.json" % (prefix, stamp, millis))
    index = 1
    while os.path.exists(candidate):
        index += 1
        candidate = os.path.join(folder, "%s-%s-%03d-%d.json" % (prefix, stamp, millis, index))
    return candidate


def list_reports(dir_path: Optional[str] = None) -> List[str]:
    """按时间从新到旧列出报告文件。"""
    folder = resolve_dir(dir_path)
    if not os.path.isdir(folder):
        return []
    files = [item for item in glob.glob(os.path.join(folder, PATTERN)) if os.path.isfile(item)]
    files.sort(key=lambda item: (os.path.getmtime(item), os.path.basename(item)), reverse=True)
    return files


def prune_reports(dir_path: Optional[str] = None, keep: int = DEFAULT_KEEP) -> List[str]:
    """只保留最新 keep 份；keep <= 0 表示不限制。返回被删掉的文件名。"""
    try:
        limit = int(keep)
    except (TypeError, ValueError):
        limit = DEFAULT_KEEP
    if limit <= 0:
        return []
    removed = []
    for path in list_reports(dir_path)[limit:]:
        try:
            os.remove(path)
            removed.append(os.path.basename(path))
        except OSError:
            pass
    return removed


def write_report(
    payload: Dict[str, object],
    dir_path: Optional[str] = None,
    keep: int = DEFAULT_KEEP,
    prefix: str = "report",
) -> Tuple[str, List[str]]:
    """写一份报告并按上限清理旧报告，返回 (路径, 被清理的文件名列表)。"""
    path = new_path(dir_path, prefix)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
    return path, prune_reports(dir_path, keep)


def summarize(dir_path: Optional[str] = None) -> str:
    """给界面用的一句话：目录 + 现有份数。"""
    folder = resolve_dir(dir_path)
    return "%s（现有 %d 份）" % (folder, len(list_reports(folder)))
