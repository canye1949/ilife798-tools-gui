# -*- coding: utf-8 -*-
"""跑完自动关机：命令构造 / 平台分支 / dry-run / 失败处理 + GUI 勾选与收尾触发。

关机是不可撤销的操作，所以这里全部打桩：subprocess.run 换成假的，
GUI 段把 pages.power.shutdown 换成记录器 —— 跑测试绝不会真把机器关掉。
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

import ilife798_power as power

ok = True


def check(label, got, want):
    global ok
    if got != want:
        ok = False
        print("FAIL %s\n  got  %r\n  want %r" % (label, got, want))
    else:
        print("ok   %s" % label)


def fake_result(returncode=0, stdout="", stderr=""):
    return type("R", (), {"returncode": returncode, "stdout": stdout, "stderr": stderr})()


print("== 命令构造 ==")
check("windows 命令前缀", power.shutdown_command(60, "windows")[:3], ["shutdown", "/s", "/t"])
check("windows 倒计时", power.shutdown_command(60, "windows")[3], "60")
check("windows 提示里带取消方式", "shutdown /a" in power.shutdown_command(60, "windows")[5], True)
check("负数倒计时归零", power.shutdown_command(-5, "windows")[3], "0")
check("别名 nt 走 windows", power.shutdown_command(30, "nt")[0], "shutdown")
check("linux 走 systemctl", power.shutdown_command(0, "linux"), ["systemctl", "poweroff"])
check("darwin 走 osascript", power.shutdown_command(0, "darwin")[0], "osascript")
check("未知平台返回 None", power.shutdown_command(0, "java"), None)
check("平台名归一", [power.normalize_platform(x) for x in ("NT", "macos", "posix", "java")],
      ["windows", "darwin", "linux", "unknown"])
check("提示文案含秒数", "60" in power.describe(60), True)
check("提示文案含取消方式", "shutdown /a" in power.describe(60), True)

calls = []
real_run = power.subprocess.run


def fake_run(argv, **kwargs):
    calls.append(list(argv))
    return fake_result(0)


power.subprocess.run = fake_run
try:
    print()
    print("== dry-run 不碰系统 ==")
    result = power.shutdown(45, dry_run=True, platform="windows")
    check("dry-run ok", result["ok"], True)
    check("dry-run 回报命令", result["command"][:2], ["shutdown", "/s"])
    check("dry-run 不执行", calls, [])
    check("dry-run 标记", result["dry_run"], True)
    logs = []
    power.shutdown(45, dry_run=True, platform="windows", log=logs.append)
    check("dry-run 写日志", any("本应执行" in line for line in logs), True)

    print()
    print("== 真执行（打桩 subprocess） ==")
    result = power.shutdown(30, platform="windows", log=lambda _m: None)
    check("执行成功", result["ok"], True)
    check("真的调了 shutdown", calls[-1][:3], ["shutdown", "/s", "/t"])
    check("倒计时传进去", calls[-1][3], "30")

    power.subprocess.run = lambda argv, **kw: fake_result(1, stderr="拒绝访问")
    result = power.shutdown(30, platform="windows", log=lambda _m: None)
    check("非零退出算失败", result["ok"], False)
    check("错误里带原因", "拒绝访问" in str(result["error"]), True)

    def boom(argv, **kw):
        raise OSError("找不到命令")

    power.subprocess.run = boom
    result = power.shutdown(30, platform="windows", log=lambda _m: None)
    check("命令起不来也不抛异常", result["ok"], False)
    check("异常转成 error", "找不到命令" in str(result["error"]), True)

    print()
    print("== 不支持的平台 ==")
    calls.clear()
    power.subprocess.run = fake_run
    result = power.shutdown(60, platform="java", log=lambda _m: None)
    check("不支持时 ok=False", result["ok"], False)
    check("不支持时不执行任何命令", calls, [])
finally:
    power.subprocess.run = real_run

print()
print("== GUI：跑批页「跑完自动关机」 ==")
try:
    import PySide6  # noqa: F401
except Exception:
    print("skip: 没有 PySide6")
else:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    from PySide6.QtWidgets import QApplication

    import ilife798_gui_pages as pages
    from ilife798_batch import AccountResult
    from ilife798_gui_theme import apply_theme

    app = QApplication.instance() or QApplication([])
    apply_theme(app)

    demo = os.path.join(HERE, "..", "samples", "demo-accounts.json")
    page = pages.BatchPage(demo)
    check("有勾选框", page.shutdown_check.text(), "跑完自动关机")
    check("默认不勾", page.shutdown_check.isChecked(), False)
    check("提示带取消方式", "shutdown /a" in page.shutdown_hint.text(), True)

    fired = []
    real_shutdown = pages.power.shutdown
    pages.power.shutdown = lambda delay, **kwargs: (
        fired.append(delay) or {"ok": True, "command": ["shutdown"], "dry_run": False, "error": ""})
    try:
        page._shutdown_after = False
        page.shutdown_check.setChecked(False)
        page._shutdown_if_requested()
        check("没勾不关机", fired, [])

        page._shutdown_after = True
        page.shutdown_check.setChecked(True)
        page._dry_run = False
        page.results = [AccountResult("甲", "u1", 3, True, "获得 3 分", total=1003, channel="app")]
        page._shutdown_if_requested()
        check("跑完关机一次", fired, [power.DEFAULT_DELAY_SECONDS])

        fired.clear()
        page.shutdown_check.setChecked(False)
        page._shutdown_if_requested()
        check("跑批中取消勾选就不关", fired, [])

        page.shutdown_check.setChecked(True)
        for label, kwargs in (("被停止", {"stopped": True}), ("出错", {"error": "boom"})):
            fired.clear()
            page._shutdown_if_requested(**kwargs)
            check(label + "不关机", fired, [])
        fired.clear()
        page._dry_run = True
        page._shutdown_if_requested()
        check("dry-run 不关机", fired, [])

        # on_done 的 finally：提前 return 的路径也要走到关机判定
        fired.clear()
        page._dry_run = False
        page.shutdown_check.setChecked(True)
        page._total = 1
        page._started_at = time.time()
        real_delta = pages.points_delta
        pages.points_delta = lambda results: ([], {})
        try:
            page.on_done([], True, "")
            check("on_done 被停止不关机", fired, [])
            page.on_done([], False, "跑批失败")
            check("on_done 出错不关机", fired, [])
        finally:
            pages.points_delta = real_delta
    finally:
        pages.power.shutdown = real_shutdown
        page.close()

print()
print("全部通过" if ok else "存在失败")
sys.exit(0 if ok else 1)
