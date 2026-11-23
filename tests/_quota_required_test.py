# -*- coding: utf-8 -*-
"""新账号配额必填：不许再默认「次数不限」。

2026-11-23 之前的语义是「没有 runs_left 字段 = 不限」，于是录入/登录忘填次数
就会写出一条永久有效的号。这里锁住新行为：
    parse_required_runs / resolve_runs   只收 1 以上的整数，空值不再是「不限」
    store.upsert_entry                   新增条目缺 runs 抛 QuotaRequired
    menu add --runs                      缺了退出码 1，不写文件
    menu login / launch do_login         新号必填、老号沿用
    GUI LoginDialog                      新号留空不许提交
"""
import json
import os
import sys
import tempfile

os.environ["ILIFE798_CAPTCHA_VIEW"] = "off"

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

import ilife798_menu as menu
import ilife798_quota as quota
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


def reset():
    for path in (TARGET, TARGET + ".bak", TARGET + ".tmp"):
        if os.path.exists(path):
            os.remove(path)


def on_disk():
    if not os.path.exists(TARGET):
        return None
    with open(TARGET, encoding="utf-8") as handle:
        return json.load(handle)


print("== parse_required_runs ==")
check("5 通过", quota.parse_required_runs("5")[:2], (True, 5))
check("1 通过", quota.parse_required_runs("1")[:2], (True, 1))
check("空被拒", quota.parse_required_runs("")[0], False)
check("0 被拒", quota.parse_required_runs("0")[0], False)
check("负数被拒", quota.parse_required_runs("-2")[0], False)
check("小数被拒", quota.parse_required_runs("2.5")[0], False)
check("日期不再当配额", quota.parse_required_runs("2026-12-31")[0], False)

print()
print("== resolve_runs（显式放行才不限）==")
check("空 + 未放行 = 失败", quota.resolve_runs("")[0], False)
check("空 + 放行 = 不限", quota.resolve_runs("", allow_unlimited=True)[:2], (True, None))
check("7 + 放行仍按 7", quota.resolve_runs("7", allow_unlimited=True)[:2], (True, 7))

print()
print("== store.upsert_entry：新增必须带 runs ==")
entries = []
try:
    store.upsert_entry(entries, "甲", "u1", "A", "")
    check("缺 runs 抛 QuotaRequired", "no-raise", "QuotaRequired")
except store.QuotaRequired:
    check("缺 runs 抛 QuotaRequired", "raised", "raised")
check("抛错不留半条", entries, [])
check("给了 runs 就能新增", store.upsert_entry(entries, "甲", "u1", "A", "", runs=4), "added")
check("runs 落盘", entries[0].get("runs_left"), 4)
check("合并老条目不要求 runs", store.upsert_entry(entries, "甲", "u1", "A2", "", overwrite=True), "updated")
check("合并后 runs 没丢", entries[0].get("runs_left"), 4)
check("require_runs=False 建不限号",
      store.upsert_entry(entries, "乙", "u2", "B", "", require_runs=False), "added")
check("不限号没有 runs_left", "runs_left" in entries[1], False)

print()
print("== menu add：--runs 必填 ==")
reset()
rc = menu.main(["add", "--file", TARGET, "--name", "丙", "--uid", "u3", "--app-token", "C", "--no-color"])
check("缺 --runs 退出码 1", rc, 1)
check("缺 --runs 不写文件", os.path.exists(TARGET), False)

reset()
rc = menu.main(["add", "--file", TARGET, "--name", "丙", "--uid", "u3",
                "--app-token", "C", "--runs", "6", "--no-color"])
check("给 --runs 退出码 0", rc, 0)
disk = on_disk()
check("写入 1 条", len(disk), 1)
check("runs_left=6", disk[0].get("runs_left"), 6)

reset()
rc = menu.main(["add", "--file", TARGET, "--name", "丁", "--uid", "u4",
                "--app-token", "D", "--allow-unlimited", "--no-color"])
check("--allow-unlimited 退出码 0", rc, 0)
disk = on_disk()
check("显式不限时不写 runs_left", "runs_left" in disk[0], False)

reset()
rc = menu.main(["add", "--file", TARGET, "--name", "戊", "--uid", "u5",
                "--app-token", "E", "--runs", "0", "--no-color"])
check("--runs 0 被拒", rc, 1)

print()
print("== menu login：新号必填、老号沿用 ==")
reset()
with open(TARGET, "w", encoding="utf-8") as handle:
    json.dump([{"name": "13800000001", "phone": "13800000001", "uid": "old1",
                "app_token": "T0" * 16, "runs_left": 9}], handle, ensure_ascii=False)
check("phone_known 认得老号", quota.phone_known(TARGET, "13800000001"), True)
check("phone_known 不认新号", quota.phone_known(TARGET, "13900000000"), False)


class FakeClient:
    def new_captcha_key(self):
        return "K"

    def fetch_captcha(self, key):
        return b"PNG"

    def send_sms_code(self, *a):
        return {"code": 0, "msg": "ok"}

    def login(self, phone, sms_code, is_mini):
        return {"uid": "new%d" % len(sms_code), "token": "N" * 32}


r = menu.login_channel(FakeClient(), "13900000000", False, "App 1,1", TARGET,
                       "新号", graph="AAAA", sms="111111", interactive=False)
check("新号没给 runs 被拒", r[0], False)
check("拒写原因提配额", ("次数" in r[1]) or ("runs" in r[1]), True)
check("拒写时文件没变", len(on_disk()), 1)

r = menu.login_channel(FakeClient(), "13900000000", False, "App 1,1", TARGET,
                       "新号", graph="AAAA", sms="111111", interactive=False, runs=2)
check("新号给 runs 成功", r[0], True)
disk = {item["uid"]: item for item in on_disk()}
check("新号 runs_left=2", disk["new6"].get("runs_left"), 2)
check("老号配额没被动", disk["old1"].get("runs_left"), 9)

r = menu.login_channel(FakeClient(), "13800000001", False, "App 1,1", TARGET,
                       "13800000001", graph="AAAA", sms="999999", interactive=False)
check("老号重登不必填配额", r[0], True)
check("老号配额仍是 9", {i["uid"]: i for i in on_disk()}["old1"].get("runs_left"), 9)

print()
print("== GUI 登录窗：新号留空不许提交 ==")
try:
    import PySide6  # noqa: F401
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    import ilife798_gui_dialogs as dialogs

    app = QApplication.instance() or QApplication([])

    class _Idle:
        def __init__(self, *a, **kw):
            self.sig_done = self
            self.finished = self

        def connect(self, *_a, **_kw):
            return None

        def start(self):
            return None

        def deleteLater(self):
            return None

        def isRunning(self):
            return False

    real = dialogs.CaptchaWorker
    dialogs.CaptchaWorker = _Idle
    try:
        reset()
        with open(TARGET, "w", encoding="utf-8") as handle:
            json.dump([{"name": "13800000001", "phone": "13800000001", "uid": "old1",
                        "app_token": "T0" * 16, "runs_left": 9}], handle, ensure_ascii=False)
        dlg = dialogs.LoginDialog(TARGET, is_mini=False, phone="13900000000")
        check("新号提示要求手填", "必须" in dlg.runs_hint.text(), True)
        dlg.sms_edit.setText("123456")
        dlg.submit()
        check("新号留空不关闭", int(dlg.result()), 0)
        dlg.runs_edit.setText("3")
        dlg.close()

        dlg2 = dialogs.LoginDialog(TARGET, is_mini=False, phone="13800000001")
        check("老号提示可沿用", "沿用" in dlg2.runs_hint.text(), True)
        dlg2.close()
    finally:
        dialogs.CaptchaWorker = real
except Exception as exc:
    print("skip GUI 段：%s" % exc)

print()
print("全部通过" if ok else "存在失败")
sys.exit(0 if ok else 1)
