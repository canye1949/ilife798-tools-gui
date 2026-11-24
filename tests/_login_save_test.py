# -*- coding: utf-8 -*-
"""登录落盘：pc.py login 拿到 token 后必须写进账号文件。

以前 pc.py login 只 print(token)，进程退出 token 就没了 —— 用命令行登录拿到的号
一条都进不了账号文件，跑批自然用不上。这里锁住新行为：
    新 uid 追加 / 同 uid 覆盖旧 token / 另一通道只在同一条上补字段 / --no-save 不写文件
"""
import json, os, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

import ilife798_pc as pc
import ilife798_store as store

ok = True
TMP = tempfile.mkdtemp()
TARGET = os.path.join(TMP, "extra.json")
UID = "abcdef1234567890"


def check(label, got, want):
    global ok
    if got != want:
        ok = False
        print("FAIL %s\n  got  %r\n  want %r" % (label, got, want))
    else:
        print("ok   %s" % label)


def reset():
    for path in (TARGET, TARGET + ".bak", TARGET + ".tmp"):
        if os.path.exists(path):
            os.remove(path)


def on_disk():
    if not os.path.exists(TARGET):
        return None
    with open(TARGET, encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------- 假的登录链路
class FakeClient:
    def __init__(self, *a, **kw):
        self.token_seq = 0

    def new_captcha_key(self):
        return "KEY1"

    def fetch_captcha(self, key):
        return b"PNGDATA"

    def send_sms_code(self, phone, graph, key, is_mini):
        return {"code": 0, "msg": "ok"}

    def login(self, phone, sms_code, is_mini):
        tag = "MINI" if is_mini else "APP"
        token = ("%s-%s-%s" % (tag, phone[-4:], sms_code)).ljust(32, "0")
        return {"uid": UID, "token": token, "stype": 1}


pc.Client = FakeClient


def do_login(*extra):
    """默认带 --expires 2026-12-31：新账号不给到期日会被拒（2026-11-24 起配额只按日期算）。"""
    argv = ["login", "--phone", "13800000001", "--graph-code", "AAAA",
            "--captcha-key", "KEY1", "--sms-code", "111111",
            "--expires", "2026-12-31", "--file", TARGET]
    return pc.main(argv + list(extra))


def do_login_no_expires(*extra):
    """故意不带 --expires：新账号必须被拒。"""
    argv = ["login", "--phone", "13800000001", "--graph-code", "AAAA",
            "--captcha-key", "KEY1", "--sms-code", "111111",
            "--file", TARGET]
    return pc.main(argv + list(extra))


# ---------------------------------------------------------------- 1. 以前的行为（复现问题）
reset()
# 先确认：不传 --file 时写的是默认路径，不碰临时目录
check("默认目标是账号库 accounts.json", store.DEFAULT_ACCOUNT_FILE.replace("\\", "/"), "C:/ilife798/accounts.json")

# ---------------------------------------------------------------- 2. 新 uid 登录 → 追加一条
reset()
rc = do_login()
check("登录退出码", rc, 0)
disk = on_disk()
check("文件已创建", isinstance(disk, list), True)
check("写入 1 条", len(disk), 1)
check("uid 正确", disk[0]["uid"], UID)
check("app_token 已落盘", disk[0]["app_token"].startswith("APP-0001"), True)
check("mini_token 为空", disk[0]["mini_token"], "")
check("名字默认用手机号", disk[0]["name"], "13800000001")
check("留了 .bak", os.path.exists(TARGET + ".bak"), False)   # 首次创建没有旧文件，不该有 bak
check("配额按 --expires 落盘", disk[0].get("expires_at"), "2026-12-31")

# ---------------------------------------------------------------- 2b. 新号不给到期日 → 拒写（不再是「默认不过期」）
reset()
rc = do_login_no_expires()
check("新号缺 --expires 退出码", rc, 1)
check("新号缺 --expires 不写文件", os.path.exists(TARGET), False)

# ---------------------------------------------------------------- 2c. --allow-unlimited 才允许不过期
reset()
rc = do_login_no_expires("--allow-unlimited")
check("--allow-unlimited 退出码", rc, 0)
disk = on_disk()
check("显式放行时不写 expires_at", "expires_at" in disk[0], False)

# ---------------------------------------------------------------- 3. 同 uid 再登（App 换个 token）→ 覆盖旧值
reset()
do_login()
first = on_disk()[0]["app_token"]
rc = do_login("--sms-code", "222222")
disk = on_disk()
check("仍是 1 条（未重复追加）", len(disk), 1)
check("旧 token 被覆盖", disk[0]["app_token"].startswith("APP-0001-222222"), True)
check("覆盖后与旧值不同", disk[0]["app_token"] != first, True)
check("老号重登保留原配额", disk[0].get("expires_at"), "2026-12-31")
check("覆盖时留了 .bak", os.path.exists(TARGET + ".bak"), True)
with open(TARGET + ".bak", encoding="utf-8") as f:
    bak = json.load(f)
check(".bak 保留了覆盖前的值", bak[0]["app_token"], first)

# ---------------------------------------------------------------- 4. 另一通道 → 同一条上补 mini_token
reset()
do_login()
rc = do_login("--mini", "--sms-code", "333333")
disk = on_disk()
check("两通道合并成 1 条", len(disk), 1)
check("app_token 还在", disk[0]["app_token"].startswith("APP-0001"), True)
check("mini_token 已补上", disk[0]["mini_token"].startswith("MINI-0001-333333"), True)

# ---------------------------------------------------------------- 5. --no-save 不写文件
reset()
rc = do_login("--no-save")
check("--no-save 退出码", rc, 0)
check("--no-save 不写文件", os.path.exists(TARGET), False)

# ---------------------------------------------------------------- 6. --no-save 不破坏已有文件
reset()
do_login()
before = on_disk()
rc = do_login("--no-save", "--sms-code", "999999")
check("--no-save 时已有文件不变", on_disk(), before)

# ---------------------------------------------------------------- 7. 写坏文件时不静默丢 token
reset()
with open(TARGET, "w", encoding="utf-8") as f:
    f.write("{ this is not json")
rc = do_login()
check("坏文件时报错退出", rc, 1)
check("坏文件没被覆盖", open(TARGET, encoding="utf-8").read(), "{ this is not json")

# ---------------------------------------------------------------- 8. 存储层语义（menu 录制与 pc 登录共用）
entries = []
check("新增返回 added",
      store.upsert_entry(entries, "A", "u1", "TOK1", "", expires="2026-12-31"), "added")
check("新增带上了配额", entries[0]["expires_at"], "2026-12-31")
check("同 uid 不重复追加", len(entries), 1)
check("默认不覆盖", store.upsert_entry(entries, "A", "u1", "TOK2", ""), "merged")
check("旧值保留", entries[0]["app_token"], "TOK1")
check("合并不动机已有配额", entries[0]["expires_at"], "2026-12-31")
check("overwrite 覆盖", store.upsert_entry(entries, "A", "u1", "TOK3", "", overwrite=True), "updated")
check("新值生效", entries[0]["app_token"], "TOK3")
check("空值不覆盖", store.upsert_entry(entries, "A", "u1", "", "", overwrite=True) in ("merged", "updated"), True)
check("空值后仍是 TOK3", entries[0]["app_token"], "TOK3")

# ---------------------------------------------------------------- 9. 存储层：新增必须带配额
fresh = []
try:
    store.upsert_entry(fresh, "B", "u2", "TOKX", "")
    check("新增缺配额要抛 QuotaRequired", "no-raise", "QuotaRequired")
except store.QuotaRequired:
    check("新增缺配额要抛 QuotaRequired", "raised", "raised")
check("抛错时没有写入条目", fresh, [])
check("require_expiry=False 可建不过期号",
      store.upsert_entry(fresh, "B", "u2", "TOKX", "", require_expiry=False), "added")
check("不过期号没有 expires_at", "expires_at" in fresh[0], False)

print("\n%s" % ("全部通过" if ok else "存在失败"))
sys.exit(0 if ok else 1)
