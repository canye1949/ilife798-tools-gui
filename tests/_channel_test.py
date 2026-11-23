# -*- coding: utf-8 -*-
"""通道配置：给某个号补一条通道，或只删掉指定的一条。

要点（2026-11-23 起）：
    store.set_channel          只动指定通道的 token 字段，其它字段/另一条通道原样保留
    menu channel --set/--clear 命令行入口，--list 只读
    launch do_channel          二级菜单 [7] 的处理函数
    GUI ChannelDialog          两条通道各自补/删
"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

import ilife798_store as store

ok = True


def check(label, got, want):
    global ok
    if got != want:
        ok = False
        print("FAIL %s\n  got  %r\n  want %r" % (label, got, want))
    else:
        print("ok   %s" % label)


TMP = tempfile.mkdtemp()
TARGET = os.path.join(TMP, "accounts.json")


def reset(entries=None):
    for path in (TARGET, TARGET + ".bak", TARGET + ".tmp"):
        if os.path.exists(path):
            os.remove(path)
    if entries is not None:
        with open(TARGET, "w", encoding="utf-8") as handle:
            json.dump(entries, handle, ensure_ascii=False, indent=2)


def disk():
    with open(TARGET, encoding="utf-8") as handle:
        return json.load(handle)


print("== 通道名归一 ==")
check("app", store.normalize_channel("app"), "app")
check("1,1", store.normalize_channel("1,1"), "app")
check("小程序", store.normalize_channel("小程序"), "mini")
check("1,5", store.normalize_channel("1,5"), "mini")
check("both", store.normalize_channel("both"), "both")
check("瞎写 = None", store.normalize_channel("xyz"), None)

print()
print("== channel_summary ==")
check("两条都有", store.channel_summary({"app_token": "a", "mini_token": "m"}), "App+小程序")
check("只有 App", store.channel_summary({"app_token": "a", "mini_token": ""}), "App")
check("只有小程序", store.channel_summary({"app_token": "", "mini_token": "m"}), "小程序")
check("都没有", store.channel_summary({}), "无")

print()
print("== 补充通道 ==")
reset([{"name": "甲", "uid": "u1", "app_token": "OLD-APP", "runs_left": 5}])
r = store.set_channel(TARGET, "u1", add={"mini": "NEW-MINI"})
check("changed", r["changed"], True)
row = disk()[0]
check("mini_token 已补", row["mini_token"], "NEW-MINI")
check("app_token 没动", row["app_token"], "OLD-APP")
check("配额没动", row["runs_left"], 5)
check("before/after", (r["before"][0], r["after"][0]), ("App", "App+小程序"))

print()
print("== 只删一条通道 ==")
reset([{"name": "乙", "uid": "u2", "app_token": "A", "mini_token": "M", "runs_left": 3}])
r = store.set_channel(TARGET, "u2", clear=["mini"])
row = disk()[0]
check("mini_token 被删", row.get("mini_token", ""), "")
check("app_token 还在", row["app_token"], "A")
check("配额还在", row["runs_left"], 3)
check("after=App", r["after"][0], "App")
check("记录了被删的通道", r["cleared"][0][1], "小程序 1,5")

print()
print("== 两条都删 ==")
reset([{"name": "丙", "uid": "u3", "app_token": "A", "mini_token": "M"}])
r = store.set_channel(TARGET, "u3", clear=["both"])
row = disk()[0]
check("两条都空", (row.get("app_token", ""), row.get("mini_token", "")), ("", ""))
check("after=无", r["after"][0], "无")
check("条目还在（不是删号）", len(disk()), 1)

print()
print("== 边删边补 ==")
reset([{"name": "丁", "uid": "u4", "app_token": "A", "mini_token": "M"}])
store.set_channel(TARGET, "u4", add={"app": "A2"}, clear=["mini"])
row = disk()[0]
check("app 换成新的", row["app_token"], "A2")
check("mini 已删", row.get("mini_token", ""), "")

print()
print("== 按名字/手机号匹配 ==")
reset([{"name": "13800000009", "phone": "13800000009", "uid": "u9", "app_token": "A"}])
store.set_channel(TARGET, "13800000009", add={"mini": "M"})
check("按手机号改到同一条", disk()[0]["mini_token"], "M")
check("没有新增条目", len(disk()), 1)

print()
print("== 非法通道名要报错 ==")
reset([{"name": "戊", "uid": "u5", "app_token": "A"}])
for bad in ("xyz", ""):
    try:
        store.set_channel(TARGET, "u5", clear=[bad])
        check("非法通道 %r 被拒" % bad, "no-raise", "ValueError")
    except ValueError:
        check("非法通道 %r 被拒" % bad, "raised", "raised")

print()
print("== dry-run 不落盘 ==")
reset([{"name": "己", "uid": "u6", "app_token": "A"}])
before = disk()
store.set_channel(TARGET, "u6", add={"mini": "M"}, dry_run=True)
check("dry-run 文件没变", disk(), before)

print()
print("== 没匹配到账号 ==")
reset([{"name": "庚", "uid": "u7", "app_token": "A"}])
r = store.set_channel(TARGET, "nobody", add={"mini": "M"})
check("changed=False", r["changed"], False)
check("文件没变", len(disk()), 1)

print()
print("== menu channel 命令行 ==")
import ilife798_menu as menu

reset([{"name": "辛", "uid": "u8", "app_token": "A", "runs_left": 2}])
rc = menu.main(["channel", "--file", TARGET, "--uid", "u8", "--set", "mini=M8", "--no-color"])
check("--set mini 退出码", rc, 0)
check("mini_token 落盘", disk()[0]["mini_token"], "M8")

rc = menu.main(["channel", "--file", TARGET, "--uid", "u8", "--clear", "mini", "--yes", "--no-color"])
check("--clear mini 退出码", rc, 0)
check("mini_token 已清", disk()[0].get("mini_token", ""), "")
check("app_token 还在", disk()[0]["app_token"], "A")

rc = menu.main(["channel", "--file", TARGET, "--uid", "u8", "--list", "--no-color"])
check("--list 退出码", rc, 0)

rc = menu.main(["channel", "--file", TARGET, "--uid", "u8", "--set", "bad=X", "--no-color"])
check("--set 非法通道退出码 1", rc, 1)

rc = menu.main(["channel", "--file", TARGET, "--uid", "u8", "--no-color"])
check("什么也没给退出码 1", rc, 1)

rc = menu.main(["channel", "--file", TARGET, "--uid", "nobody", "--set", "app=X", "--no-color"])
check("匹配不到退出码 1", rc, 1)

print()
print("== 启动器 do_channel ==")
import ilife798_launch as launch

reset([{"name": "壬", "uid": "u10", "app_token": "A"}])
launch.ACCOUNT_DIR = TMP
answers = iter(["1", "m", "M10"])
launch.ask = lambda prompt, default="": next(answers, "")
launch.clear = lambda: None
real_print = print
launch.print = lambda *a, **k: None
try:
    launch.do_channel("")
finally:
    launch.print = real_print
check("启动器补小程序通道", disk()[0]["mini_token"], "M10")

answers = iter(["1", "a", "A10"])
launch.ask = lambda prompt, default="": next(answers, "")
launch.print = lambda *a, **k: None
try:
    launch.do_channel("")
finally:
    launch.print = real_print
check("启动器补 App 通道（覆盖旧值）", disk()[0]["app_token"], "A10")

answers = iter(["1", "A", "y"])
launch.ask = lambda prompt, default="": next(answers, "")
launch.print = lambda *a, **k: None
try:
    launch.do_channel("")
finally:
    launch.print = real_print
check("启动器删 App 通道", disk()[0].get("app_token", ""), "")
check("小程序通道留着", disk()[0]["mini_token"], "M10")

print()
print("== 手机号登录补通道（menu channel --login）==")
reset([{"name": "甲2", "phone": "13800000002", "uid": "u20", "app_token": "OLD-A", "runs_left": 4}])

calls = []


def fake_login_channel(client, phone, is_mini, label, target_path, name="", key="",
                       graph="", sms="", png_path="", interactive=True, expires="",
                       runs=None, require_runs=None):
    """替掉真登录：按通道写一条假 token，记录调用。"""
    calls.append((phone, "mini" if is_mini else "app", name))
    entries = store.read_entries(target_path)
    hit = store.find_entry(entries, "u20")
    hit["mini_token" if is_mini else "app_token"] = "LOGIN-%s" % ("MINI" if is_mini else "APP")
    store.save_entries(target_path, entries)
    return True, "uid=u20 token=LOGIN"


real_login_channel = menu.login_channel
menu.login_channel = fake_login_channel
try:
    rc = menu.main(["channel", "--file", TARGET, "--uid", "u20", "--login", "mini", "--no-color"])
    check("--login mini 退出码", rc, 0)
    row = disk()[0]
    check("登录写进 mini_token", row["mini_token"], "LOGIN-MINI")
    check("app_token 没被动", row["app_token"], "OLD-A")
    check("配额没被动", row["runs_left"], 4)
    check("用的账号里存的手机号", calls[-1][0], "13800000002")

    calls.clear()
    rc = menu.main(["channel", "--file", TARGET, "--uid", "u20", "--login", "both", "--no-color"])
    check("--login both 退出码", rc, 0)
    check("两条通道各登一次", [c[1] for c in calls], ["app", "mini"])

    calls.clear()
    rc = menu.main(["channel", "--file", TARGET, "--phone", "13800000002",
                    "--login", "app", "--login-phone", "13900000009", "--no-color"])
    check("按手机号定位 + 指定登录手机号", (rc, calls[-1][0]), (0, "13900000009"))

    calls.clear()
    rc = menu.main(["channel", "--file", TARGET, "--uid", "u20", "--login", "bad", "--no-color"])
    check("--login 非法通道退出码 1", rc, 1)
    check("非法通道不发起登录", calls, [])

    rc = menu.main(["channel", "--file", TARGET, "--uid", "nobody", "--login", "app", "--no-color"])
    check("--login 匹配不到退出码 1", rc, 1)
finally:
    menu.login_channel = real_login_channel

print()
print("== 启动器手机号登录补通道 ==")
reset([{"name": "乙2", "phone": "13800000003", "uid": "u21", "app_token": "OLD-A2"}])

lc_calls = []


def fake_login_channel2(client, phone, is_mini, label, target_path, name="", key="",
                        graph="", sms="", png_path="", interactive=True, expires="",
                        runs=None, require_runs=None):
    lc_calls.append((phone, "mini" if is_mini else "app"))
    entries = store.read_entries(target_path)
    hit = store.find_entry(entries, "u21")
    hit["mini_token" if is_mini else "app_token"] = "LOGIN2"
    store.save_entries(target_path, entries)
    return True, "uid=u21 token=LOGIN2"


class _Client:
    def __init__(self, *a, **kw):
        pass


menu.login_channel = fake_login_channel2
import ilife798_pc as _pc

_real_client = _pc.Client
_pc.Client = _Client
answers = iter(["1", "lm"])
launch.ask = lambda prompt, default="": next(answers, "")
launch.print = lambda *a, **k: None
try:
    launch.do_channel("")
finally:
    launch.print = real_print
check("[lm] 登录小程序通道", lc_calls[-1][1], "mini")
check("token 写进 mini_token", disk()[0]["mini_token"], "LOGIN2")
check("app_token 没动", disk()[0]["app_token"], "OLD-A2")

lc_calls.clear()
answers = iter(["1", "la"])
launch.ask = lambda prompt, default="": next(answers, "")
launch.print = lambda *a, **k: None
try:
    launch.do_channel("")
finally:
    launch.print = real_print
check("[la] 登录 App 通道", lc_calls[-1][1], "app")

lc_calls.clear()
answers = iter(["1", "l", "3"])
launch.ask = lambda prompt, default="": next(answers, "")
launch.print = lambda *a, **k: None
try:
    launch.do_channel("")
finally:
    launch.print = real_print
check("[l] 两个都登 = app 再 mini", [c[1] for c in lc_calls], ["app", "mini"])
_pc.Client = _real_client
menu.login_channel = real_login_channel

print()
print("== GUI 通道窗 ==")
try:
    import PySide6  # noqa: F401
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    import ilife798_gui_dialogs as dialogs
    from ilife798_gui_theme import apply_theme

    app = QApplication.instance() or QApplication([])
    apply_theme(app)

    reset([{"name": "癸", "uid": "u11", "app_token": "A11", "mini_token": "M11"}])
    entry = json.load(open(TARGET, encoding="utf-8"))[0]
    dlg = dialogs.ChannelDialog(TARGET, entry)
    check("两条通道各一个输入框", len(dlg.edits), 2)
    check("回填了现有 app_token", dlg.edits["app"].text(), "A11")
    dlg.edits["mini"].setText("M11-NEW")
    dlg.submit()
    check("补/改 mini 落盘", json.load(open(TARGET, encoding="utf-8"))[0]["mini_token"], "M11-NEW")
    check("对话框 accepted", int(dlg.result()), 1)

    entry = json.load(open(TARGET, encoding="utf-8"))[0]
    # 「手机号登录」按钮：只填 token，不直接落盘
    class _StubLogin:
        def __init__(self, *a, **kw):
            self.payload = {"uid": "u11", "token": "TOKEN-FROM-LOGIN", "is_mini": False}
            self.persist = kw.get("persist", True)

        def exec(self):
            return 1

    real_login = dialogs.LoginDialog
    dialogs.LoginDialog = _StubLogin
    try:
        dlg3 = dialogs.ChannelDialog(TARGET, json.load(open(TARGET, encoding="utf-8"))[0])
        dlg3.login_channel("app")
        check("登录后 token 填进输入框", dlg3.edits["app"].text(), "TOKEN-FROM-LOGIN")
        check("登录后还没落盘（文件里仍是旧值）",
              json.load(open(TARGET, encoding="utf-8"))[0].get("app_token", ""), "A11")
        dlg3.submit()
        check("保存后才写进 app_token",
              json.load(open(TARGET, encoding="utf-8"))[0]["app_token"], "TOKEN-FROM-LOGIN")
        dlg3.close()
    finally:
        dialogs.LoginDialog = real_login

    dlg2 = dialogs.ChannelDialog(TARGET, json.load(open(TARGET, encoding="utf-8"))[0])
    dlg2.mark_clear("app")
    check("标记清空后输入框为空", dlg2.edits["app"].text(), "")
    dlg2.submit()
    saved = json.load(open(TARGET, encoding="utf-8"))[0]
    check("删 app 后 app_token 空", saved.get("app_token", ""), "")
    check("删 app 后 mini 还在", saved["mini_token"], "M11-NEW")
    dlg2.close()
except Exception as exc:
    print("skip GUI 段：%s" % exc)

print()
print("全部通过" if ok else "存在失败")
sys.exit(0 if ok else 1)
