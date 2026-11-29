# -*- coding: utf-8 -*-
"""GUI「Actions 管理」：对话框装配 / 状态回填 / 按钮派发 / 后台 worker。

没有 PySide6 就整段跳过（和别的 GUI 测试一致）。gh 与查积分全部打桩，不联网、不上传。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    import PySide6  # noqa: F401
except Exception:
    print("skip: 没有 PySide6（pip install -r requirements.txt）")
    sys.exit(0)

from PySide6.QtWidgets import QApplication

import ilife798_action as action
import ilife798_gui_workers as workers
from ilife798_gui_dialogs import ActionsDialog

ok = True


def check(label, got, want):
    global ok
    if got != want:
        ok = False
        print("FAIL %s\n  got  %r\n  want %r" % (label, got, want))
    else:
        print("ok   %s" % label)


app = QApplication.instance() or QApplication([])

print("== 对话框装配 ==")
dialog = ActionsDialog(auto_refresh=False)
check("标题", dialog.windowTitle(), "Actions 管理")
check("刷新按钮文案", dialog.refresh_button.text(), "刷新状态")
check("同步按钮文案", dialog.sync_button.text(), "同步并上传")
check("查积分按钮文案", dialog.points_button.text(), "触发查积分")
check("跑批按钮文案", dialog.batch_button.text(), "触发跑批")
check("有日志面板", dialog.log.isReadOnly(), True)
check("初始本地标签", dialog.local_label.text(), "本地：-")
check("初始差异标签", dialog.diff_label.text(), "差异：-")

print()
print("== 状态回填 ==")
dialog.apply_status({
    "ok": True, "local_path": "C:/ilife798/accounts.json", "local_count": 44,
    "mirror_path": "C:/ilife798/action-accounts.json", "mirror_count": 44,
    "added": ["u1", "u2"], "changed": [], "removed": ["u9"],
    "remote_exists": True, "remote_updated_at": "2026-11-29T11:57:14Z",
})
check("本地行带条数", "44 条" in dialog.local_label.text(), True)
check("镜像行带路径", "action-accounts.json" in dialog.mirror_label.text(), True)
check("线上行带更新时间", "11:57:14Z" in dialog.remote_label.text(), True)
check("差异行统计正确", "待加入 2 · 待更新 0 · 镜像独有 1" in dialog.diff_label.text(), True)

dialog.apply_status({"ok": False, "error": "gh 没登录"})
check("失败时给可读提示", "读取失败" in dialog.local_label.text(), True)

dialog.apply_status({"ok": True, "local_count": 1, "mirror_count": 0,
                     "remote_exists": False, "added": [], "changed": [], "removed": []})
check("没配 secret 显示没配", "没配" in dialog.remote_label.text(), True)

print()
print("== 按钮禁用 / 启用 ==")
dialog.set_running(True)
check("运行中刷新按钮禁用", dialog.refresh_button.isEnabled(), False)
check("运行中同步按钮禁用", dialog.sync_button.isEnabled(), False)
check("运行中跑批按钮禁用", dialog.batch_button.isEnabled(), False)
dialog.set_running(False)
check("结束后恢复可用", dialog.sync_button.isEnabled(), True)

print()
print("== 按钮派发到 worker（打桩） ==")
started = []
dialog._start = lambda kind, **kwargs: started.append(kind)
dialog.refresh_button.click()
dialog.sync_button.click()
dialog.points_button.click()
check("三个按钮分别派发 status/sync/points", started, ["status", "sync", "points"])

print()
print("== 后台 worker 派发（打桩，无线程） ==")
calls = []
real_status, real_sync, real_points = action.status, action.sync, action.points


def fake_status(**kwargs):
    calls.append(("status", kwargs))
    if kwargs.get("log"):
        kwargs["log"]("本地 3 条")
    return {"ok": True, "local_path": "L", "local_count": 3, "mirror_path": "M",
            "mirror_count": 2, "added": ["u1"], "changed": [], "removed": [],
            "remote_exists": True, "remote_updated_at": "T"}


def fake_sync(**kwargs):
    calls.append(("sync", kwargs))
    return {"ok": True, "total": 3, "added": 1, "changed": 0, "error": ""}


def fake_points(**kwargs):
    calls.append(("points", kwargs))
    return {"ok": True, "path": "points.json", "payload": {"accounts": []}, "error": ""}


action.status, action.sync, action.points = fake_status, fake_sync, fake_points
try:
    logs, done = [], []
    worker = workers.ActionsWorker("status")
    worker.sig_log.connect(lambda text, level: logs.append((text, level)))
    worker.sig_done.connect(lambda kind, result: done.append((kind, result)))
    worker.run()  # 直接同步跑：不开线程，测试可复现
    check("worker 调的是 action.status", calls[-1][0], "status")
    check("worker 把 log 转成信号", len(logs), 1)
    check("log 信号带级别", logs[0][1] in ("info", "ok", "warn", "err"), True)
    check("worker 回传结果", done[0][0], "status")
    check("结果 ok", done[0][1]["ok"], True)

    done.clear()
    worker = workers.ActionsWorker("sync")
    worker.sig_done.connect(lambda kind, result: done.append((kind, result)))
    worker.run()
    check("sync 任务派发", done[0][0], "sync")

    done.clear()
    worker = workers.ActionsWorker("points", names="", workers=1, wait=True, timeout_s=60, poll_s=5)
    worker.sig_done.connect(lambda kind, result: done.append((kind, result)))
    worker.run()
    check("points 任务派发", done[0][0], "points")
    check("points 参数透传", calls[-1][1].get("workers"), 1)

    done.clear()
    fake_batch_result = {"ok": True, "workers": 32, "dry_run": True, "run_id": "1", "error": ""}
    real_trigger_batch = action.trigger_batch
    action.trigger_batch = lambda **kwargs: fake_batch_result
    try:
        worker = workers.ActionsWorker("batch", dry_run=True)
        worker.sig_done.connect(lambda kind, result: done.append((kind, result)))
        worker.run()
        check("batch 任务派发", done[0][0], "batch")
        check("batch 结果回传", done[0][1]["workers"], 32)
    finally:
        action.trigger_batch = real_trigger_batch

    done.clear()
    worker = workers.ActionsWorker("nonsense")
    worker.sig_done.connect(lambda kind, result: done.append((kind, result)))
    worker.run()
    check("未知任务给失败结果", done[0][1].get("ok"), False)
finally:
    action.status, action.sync, action.points = real_status, real_sync, real_points

print()
print("== 结果回填到界面 ==")
dialog._done("status", {"ok": True, "local_count": 7, "mirror_count": 7,
                        "remote_exists": True, "remote_updated_at": "T2",
                        "added": [], "changed": [], "removed": []})
check("status 结果回填", "7 条" in dialog.local_label.text(), True)
dialog._done("sync", {"ok": False, "error": "gh 401"})
check("同步失败写进日志", "gh 401" in dialog.log.toPlainText(), True)
dialog._done("batch", {"ok": True, "workers": 32, "dry_run": True, "run_id": "46200000000"})
check("跑批结果写进日志", "已触发跑批" in dialog.log.toPlainText(), True)

print()
print("== 页面按钮 ==")
import ilife798_gui_pages as pages
check("账号页有 Actions 管理按钮", hasattr(pages.AccountsPage, "open_actions"), True)

print()
if ok:
    print("GUI-ACTIONS PASS")
else:
    print("GUI-ACTIONS FAIL")
    sys.exit(1)
