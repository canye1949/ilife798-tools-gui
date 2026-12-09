# -*- coding: utf-8 -*-
"""登录落盘：两个通道各登一次，同一个 uid 合并成一条。

GUI 登录窗跑完一轮后落盘走的是 gui_workers.save_login（认号 → store.upsert_entry → 写盘）；
这里直接测它落到 store 层的那三步，锁住这些行为：
    每轮只写自己通道的 token，另一条通道原样保留
    同一条目上合并，不会重复追加
    老号重登只换 token，不动原有到期日
    第一轮没成功（没拿到 token 就不落盘）时第二轮照跑，按「新号」要求带到期日
"""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
import ilife798_store as store

TARGET = os.path.join(HERE, "_rounds_out.json")
ok = True


def check(label, got, want):
    global ok
    if got != want:
        ok = False
        print("FAIL %s\n  got  %r\n  want %r" % (label, got, want))
    else:
        print("ok   %s" % label)


def reset():
    for path in (TARGET, TARGET + ".bak"):
        if os.path.exists(path):
            os.remove(path)


def login_save(phone, uid, token, is_mini, expires=""):
    """登录落盘：gui_workers.save_login 的三步，直接走 store 层（不需要 PySide6）。"""
    entries = store.read_entries(TARGET)
    action = store.upsert_entry(entries, phone, uid,
                                "" if is_mini else token,
                                token if is_mini else "",
                                expires=expires, overwrite=True)
    store.save_entries(TARGET, entries)
    return action


TOKEN_APP = "A1" * 16
TOKEN_MINI = "M2" * 16
UID = "abcdef1234567890"


# --- 场景 1：两轮各自写自己的通道
reset()
print("== 两轮都成功，各写自己的通道 ==")
check("第一轮新增", login_save("13800000001", UID, TOKEN_APP, False, expires="2026-12-31"), "added")
check("第二轮覆盖到同一条", login_save("13800000001", UID, TOKEN_MINI, True), "updated")
disk = json.load(open(TARGET, encoding="utf-8"))
check("合并成 1 条", len(disk), 1)
check("新号配额落盘", disk[0].get("expires_at"), "2026-12-31")
check("app_token 用第一轮的 token", disk[0]["app_token"], TOKEN_APP)
check("mini_token 用第二轮的 token", disk[0]["mini_token"], TOKEN_MINI)
check("两条通道的 token 互不覆盖", disk[0]["app_token"] != disk[0]["mini_token"], True)

# --- 场景 2：第一轮没成功，第二轮仍然继续
reset()
print()
print("== 第一轮没成功，第二轮照跑 ==")
# 第一轮登录失败 = 没拿到 token，压根不落盘；库里没这个号，所以第二轮算「新号登录」，必须带到期日
check("第二轮按新号新增",
      login_save("13800000001", UID, TOKEN_MINI, True, expires="2026-12-31"), "added")
disk = json.load(open(TARGET, encoding="utf-8"))
check("只落 mini_token", (disk[0]["app_token"], bool(disk[0]["mini_token"])), ("", True))
check("到期日照样落盘", disk[0].get("expires_at"), "2026-12-31")

# --- 场景 3：同一通道重登 = 覆盖旧 token，不重复追加、不动到期日
reset()
print()
print("== 同一通道重登覆盖旧 token ==")
login_save("13800000001", UID, TOKEN_APP, False, expires="2026-12-31")
login_save("13800000001", UID, TOKEN_APP + "NEW", False)
disk = json.load(open(TARGET, encoding="utf-8"))
check("仍是 1 条（不重复追加）", len(disk), 1)
check("token 换成新的", disk[0]["app_token"], TOKEN_APP + "NEW")
check("到期日没被动", disk[0].get("expires_at"), "2026-12-31")
reset()

print()
print("全部通过" if ok else "存在失败")
sys.exit(0 if ok else 1)
