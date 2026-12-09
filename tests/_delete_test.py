# -*- coding: utf-8 -*-
"""删账号：store.delete_entries（GUI 账号页删号走的就是这一层）。

锁住这几条：
    预览（dry_run）不写文件
    按 uid / 名字 / 手机号都能命中，找不到时不动文件
    删除后 token 一起消失，写前留 .bak
    空 key 不误删
"""
import json, os, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

import ilife798_store as store

ok = True
TMP = tempfile.mkdtemp()
TARGET = os.path.join(TMP, "accounts.json")


def check(label, got, want):
    global ok
    if got != want:
        ok = False
        print("FAIL %s\n  got  %r\n  want %r" % (label, got, want))
    else:
        print("ok   %s" % label)


def reset():
    store.save_entries(TARGET, [
        {"name": "甲", "uid": "u1", "app_token": "A1", "mini_token": ""},
        {"name": "乙", "uid": "u2", "app_token": "A2", "mini_token": "M2"},
        {"name": "丙", "uid": "u3", "app_token": "A3", "mini_token": ""},
    ])


def uids():
    return [e["uid"] for e in json.load(open(TARGET, encoding="utf-8"))]


# ---------------------------------------------------------------- 1. 按 uid 删
reset()
preview = store.delete_entries(TARGET, "u2", dry_run=True)
check("预览命中 1 条", preview["removed"], 1)
check("预览给出名字", preview["matched"], ["乙"])
check("预览不写文件", uids(), ["u1", "u2", "u3"])

done = store.delete_entries(TARGET, "u2")
check("实际删掉 1 条", done["removed"], 1)
check("剩下的账号", uids(), ["u1", "u3"])
check("token 一起消失", json.load(open(TARGET + ".bak", encoding="utf-8"))[1]["app_token"], "A2")
check("bak 保留删除前内容", [e["uid"] for e in json.load(open(TARGET + ".bak", encoding="utf-8"))], ["u1", "u2", "u3"])

# ---------------------------------------------------------------- 2. 按名字 / 手机号
reset()
check("按名字删", store.delete_entries(TARGET, "丙")["removed"], 1)
check("按手机号删没命中", store.delete_entries(TARGET, "13800000000")["removed"], 0)
check("没命中时不改文件", uids(), ["u1", "u2"])

reset()
with open(TARGET, "w", encoding="utf-8") as f:
    json.dump([
        {"name": "13800000001", "uid": "p1", "phone": "13800000001", "app_token": "P1"},
        {"name": "13800000002", "uid": "p2", "phone": "13800000002", "app_token": "P2"},
    ], f, ensure_ascii=False)
check("按手机号删", store.delete_entries(TARGET, "13800000002")["removed"], 1)
check("按手机号删后剩余", uids(), ["p1"])

# ---------------------------------------------------------------- 3. 空 uid / 空 key 不误删
reset()
check("空 key 不删", store.delete_entries(TARGET, "")["removed"], 0)
check("空 key 后文件不变", uids(), ["u1", "u2", "u3"])

print()
print("%s" % ("全部通过" if ok else "存在失败"))
sys.exit(0 if ok else 1)
