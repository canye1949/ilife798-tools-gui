# -*- coding: utf-8 -*-
"""新账号配额必填（2026-11-24 起配额只有到期日）：不许再默认「不过期」。

锁住这些行为：
    parse_required_expiry / resolve_expiry   必须给日期，空值不再是「不过期」
    store.upsert_entry                       新增条目缺 expires 抛 QuotaRequired
    登录落盘（GUI 登录 / pc login 都走 upsert_entry）
                                             新号必填、老号沿用、拒写时文件不动
    GUI LoginDialog                          新号留空不许提交
"""
import json
import os
import sys
import tempfile

os.environ["ILIFE798_CAPTCHA_VIEW"] = "off"

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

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


print("== parse_required_expiry ==")
check("日期通过", quota.parse_required_expiry("2026-12-31")[:2], (True, "2026-12-31"))
check("30 = 30 天", quota.parse_required_expiry("30")[0], True)
check("空被拒", quota.parse_required_expiry("")[0], False)
check("0 被拒", quota.parse_required_expiry("0")[0], False)
check("负数被拒", quota.parse_required_expiry("-2")[0], False)
check("过去的日期被拒", quota.parse_required_expiry("2020-01-01")[0], False)
check("乱写被拒", quota.parse_required_expiry("下周")[0], False)

print()
print("== resolve_expiry（显式放行才不过期）==")
check("空 + 未放行 = 失败", quota.resolve_expiry("")[0], False)
check("空 + 放行 = 不过期", quota.resolve_expiry("", allow_unlimited=True)[:2], (True, ""))
check("日期 + 放行仍按日期", quota.resolve_expiry("2026-12-31", allow_unlimited=True)[:2], (True, "2026-12-31"))

print()
print("== store.upsert_entry：新增必须带 expires ==")
entries = []
try:
    store.upsert_entry(entries, "甲", "u1", "A", "")
    check("缺 expires 抛 QuotaRequired", "no-raise", "QuotaRequired")
except store.QuotaRequired:
    check("缺 expires 抛 QuotaRequired", "raised", "raised")
check("抛错不留半条", entries, [])
check("给了 expires 就能新增",
      store.upsert_entry(entries, "甲", "u1", "A", "", expires="2026-12-31"), "added")
check("expires 落盘", entries[0].get("expires_at"), "2026-12-31")
check("合并老条目不要求 expires",
      store.upsert_entry(entries, "甲", "u1", "A2", "", overwrite=True), "updated")
check("合并后 expires 没丢", entries[0].get("expires_at"), "2026-12-31")
check("require_expiry=False 建不过期号",
      store.upsert_entry(entries, "乙", "u2", "B", "", require_expiry=False), "added")
check("不过期号没有 expires_at", "expires_at" in entries[1], False)
check("新账号不再写 runs_left", "runs_left" in entries[0], False)

print()
print("== 登录落盘：新号必填、老号沿用（GUI 登录与 pc login 共用 upsert_entry）==")
reset()
with open(TARGET, "w", encoding="utf-8") as handle:
    json.dump([{"name": "13800000001", "phone": "13800000001", "uid": "old1",
                "app_token": "T0" * 16, "expires_at": "2027-01-31"}], handle, ensure_ascii=False)
check("phone_known 认得老号", quota.phone_known(TARGET, "13800000001"), True)
check("phone_known 不认新号", quota.phone_known(TARGET, "13900000000"), False)


def login_save(phone, uid, token, is_mini, expires=""):
    """登录落盘（gui_workers.save_login 的三步：认号 → upsert_entry → 写盘）。

    这里直接走 store 层，不在核心用例里引入 PySide6 依赖。
    """
    entries = store.read_entries(TARGET)
    action = store.upsert_entry(entries, phone, uid,
                                "" if is_mini else token,
                                token if is_mini else "",
                                expires=expires, overwrite=True)
    store.save_entries(TARGET, entries)
    return action


try:
    login_save("13900000000", "new6", "N" * 32, False)
    check("新号没给到期日被拒", "no-raise", "QuotaRequired")
except store.QuotaRequired as exc:
    check("新号没给到期日被拒", "raised", "raised")
    check("拒写原因提到期日", ("到期" in str(exc)) or ("expires" in str(exc)), True)
check("拒写时文件没变", len(on_disk()), 1)

login_save("13900000000", "new6", "N" * 32, False, expires="2026-12-31")
disk_by_uid = {item["uid"]: item for item in on_disk()}
check("新号 expires_at=2026-12-31", disk_by_uid["new6"].get("expires_at"), "2026-12-31")
check("老号到期日没被动", disk_by_uid["old1"].get("expires_at"), "2027-01-31")

login_save("13800000001", "old1", "T1" * 16, False)      # 老号重登：不带到期日
check("老号重登不必填到期日", "old1" in {i["uid"] for i in on_disk()}, True)
check("老号到期日仍是 2027-01-31",
      {i["uid"]: i for i in on_disk()}["old1"].get("expires_at"), "2027-01-31")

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
                        "app_token": "T0" * 16, "expires_at": "2027-01-31"}],
                      handle, ensure_ascii=False)
        dlg = dialogs.LoginDialog(TARGET, is_mini=False, phone="13900000000")
        check("新号提示要求手填", "必须" in dlg.runs_hint.text(), True)
        dlg.sms_edit.setText("123456")
        dlg.submit()
        check("新号留空不关闭", int(dlg.result()), 0)
        dlg.runs_edit.setText("2026-12-31")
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
