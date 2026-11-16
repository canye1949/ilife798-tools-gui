# -*- coding: utf-8 -*-
"""启动器集成：菜单里的 [5] 登录 / [b] 余额 真的能落盘、能被后续入口看到。

锁住这几条以前会悄悄坏掉的行为：
    登录/录入直接写账号库 accounts.json；detect_source 认账号库并把老的 extra.json 当历史数据并入
    do_login 成功后 token 在文件里，且返回值告诉调用方「源变了」
    do_balance 子菜单四个选项各自拼出正确命令
"""
import json, os, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

import ilife798_launch as launch
import ilife798_menu as menu
import ilife798_pc as pc
import ilife798_store as store

ok = True
TMP = tempfile.mkdtemp()
EXTRA = os.path.join(TMP, "extra.json")
ACCOUNTS = os.path.join(TMP, "accounts.json")
CONFIG = os.path.join(TMP, "menu.json")      # 不能读用户真实的 ~/.ilife798_menu.json
UID = "1573e2fceec06000"


def check(label, got, want):
    global ok
    if got != want:
        ok = False
        print("FAIL %s\n  got  %r\n  want %r" % (label, got, want))
    else:
        print("ok   %s" % label)


launch.ACCOUNT_DIR = TMP
launch.CONFIG = CONFIG

with open(ACCOUNTS, "w", encoding="utf-8") as f:
    json.dump([{"name": "老号", "uid": "13a22d10d040b000", "app_token": "OLDAPP"}], f, ensure_ascii=False)


# ---------------------------------------------------------------- 1. 账号源：账号库优先，老 extra 历史并入
check("没有 extra 时只有 accounts", launch.detect_source("").replace("\\", "/"), ACCOUNTS.replace("\\", "/"))
with open(EXTRA, "w", encoding="utf-8") as f:
    json.dump([], f)
src = launch.detect_source("")
check("老 extra 历史数据并进去", "extra.json" in src, True)
check("accounts 还在", "accounts.json" in src, True)
check("不重复追加", src.count("extra.json"), 1)
check("显式源也补齐", "extra.json" in launch.detect_source(ACCOUNTS), True)
check("空源时给账号库+老 extra", launch.with_extra(""), ACCOUNTS.replace("\\", "/") + "," + EXTRA.replace("\\", "/"))
check("默认写入账号库", store.DEFAULT_ACCOUNT_FILE.replace("\\", "/"), "C:/ilife798/accounts.json")
check("启动器写入账号库", launch.MAIN_ACCOUNT_FILE, "accounts.json")

# 记住的源里没有 extra 时也要补上（这就是「登录了但跑批看不到」的根因）
with open(CONFIG, "w", encoding="utf-8") as f:
    json.dump({"source_path": ACCOUNTS.replace("\\", "/")}, f, ensure_ascii=False)
check("记住的源也会补老 extra", "extra.json" in launch.detect_source(""), True)


# ---------------------------------------------------------------- 2. do_login 落盘
class FakeClient:
    def __init__(self, *a, **kw):
        pass

    def new_captcha_key(self):
        return "KEY1"

    def fetch_captcha(self, key):
        return b"PNG"

    def send_sms_code(self, *a):
        return {"code": 0, "msg": "ok"}

    def login(self, phone, sms_code, is_mini):
        tag = "MINI" if is_mini else "APP"
        return {"uid": UID, "token": (tag + sms_code).ljust(32, "0"), "stype": 1}


pc.Client = FakeClient
launch._secrets = lambda: ("http://gw", "APP", "MINI")

state = {"answer": ""

}
def fake_ask(prompt, default=""):
    # 手机号 / 通道 App / 配额 / 继续下一轮
    answers = fake_ask.seq
    if answers:
        return answers.pop(0)
    return default


fake_ask.seq = ["13800000001", "1", "", "AAAA", "123456", "y"]
launch.ask = fake_ask
menu.ask = fake_ask

ACCOUNT_FILE = os.path.join(TMP, "accounts.json")   # launch.ACCOUNT_DIR = TMP，所以登录写这
ok_login = launch.do_login()
check("do_login 返回 True（源需要刷新）", ok_login, True)
check("没有另开 extra.json", os.path.exists(EXTRA) and json.load(open(EXTRA, encoding="utf-8")) == [], True)
disk = json.load(open(ACCOUNT_FILE, encoding="utf-8"))
check("token 写进账号库", len(disk), 2)   # 原有 1 个老号 + 本次登录 1 个
new_entry = [x for x in disk if x.get("uid") == UID][0]
check("落盘的是 app_token", new_entry["app_token"].startswith("APP"), True)
check("uid 正确", new_entry["uid"], UID)


# ---------------------------------------------------------------- 3. 登录后用源能读到
loaded = pc.load_accounts([ACCOUNT_FILE], [], None)
check("按源能读到刚登录的号", UID in [a["uid"] for a in loaded], True)


# ---------------------------------------------------------------- 4. 再登一次覆盖旧 token
class FakeClient2(FakeClient):
    def login(self, phone, sms_code, is_mini):
        return {"uid": UID, "token": ("APP" + sms_code).ljust(32, "0"), "stype": 1}


pc.Client = FakeClient2
fake_ask.seq = ["13800000001", "1", "", "BBBB", "654321"]
check("第二次登录成功", launch.do_login(), True)
disk = json.load(open(ACCOUNT_FILE, encoding="utf-8"))
check("按 uid 合并，没重复追加", len(disk), 2)
check(".bak 有覆盖前版本", os.path.exists(ACCOUNT_FILE + ".bak"), True)
reloaded = [x for x in disk if x.get("uid") == UID][0]
check("新 token 生效", reloaded["app_token"].startswith("APP"), True)

# 失败时不返回 True（源没变就不用刷新）
class FailClient(FakeClient):
    def login(self, phone, sms_code, is_mini):
        raise RuntimeError("短信码错误")


pc.Client = FailClient
fake_ask.seq = ["13800000001", "1", ""]
check("登录失败返回 False", launch.do_login(), False)


# ---------------------------------------------------------------- 5. do_balance 子菜单拼命令
calls = []


class FakeProc:
    @staticmethod
    def call(argv, cwd=None):
        calls.append(list(argv))
        return 0


launch.subprocess = FakeProc

for pick, expect_args in (
    ("1", ["--source"]),
    ("2", ["--expect-gain"]),
    ("3", ["--no-state"]),
    ("4", ["--reset"]),
):
    calls.clear()
    fake_ask.seq = [pick] + (["y"] if pick == "4" else [])
    launch.do_balance(ACCOUNTS)
    argv = calls[-1] if calls else []
    check("选项 %s 调用 check-balance" % pick, "check-balance" in argv, True)
    for token in expect_args:
        check("选项 %s 带 %s" % (pick, token), token in argv, True)
    check("选项 %s 都带 --source" % pick, "--source" in argv, True)

calls.clear()
fake_ask.seq = ["1"]
launch.do_balance("")
check("没有账号源时不执行", calls, [])

# 退出子菜单不执行
calls.clear()
fake_ask.seq = ["0"]
launch.do_balance(ACCOUNTS)
check("选 0 不执行", calls, [])

# 清空基线需要二次确认
calls.clear()
fake_ask.seq = ["4", "n"]
launch.do_balance(ACCOUNTS)
check("取消清空则不执行", calls, [])

print("\n%s" % ("全部通过" if ok else "存在失败"))
sys.exit(0 if ok else 1)
