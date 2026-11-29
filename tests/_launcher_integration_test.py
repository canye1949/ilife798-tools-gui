# -*- coding: utf-8 -*-
"""启动器集成：菜单里的 [5] 登录真的能落盘、能被后续入口看到；余额增长入口已删除。

锁住这几条以前会悄悄坏掉的行为：
    登录/录入直接写账号库 accounts.json；detect_source 认账号库并把老的 extra.json 当历史数据并入
    do_login 成功后 token 在文件里，且返回值告诉调用方「源变了」
    一级菜单不再有 [b] 余额增长：增量改由跑批结束自动打印
"""
import contextlib, io, json, os, sys, tempfile

# 测试里不弹验证码小窗：走终端/关闭模式，避免等用户输入
os.environ["ILIFE798_CAPTCHA_VIEW"] = "off"

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

import ilife798_batch as batch
import ilife798_launch as launch
import ilife798_menu as menu
import ilife798_pc as pc
import ilife798_store as store

ok = True
TMP = tempfile.mkdtemp()
EXTRA = os.path.join(TMP, "extra.json")
ACCOUNTS = os.path.join(TMP, "accounts.json")
CONFIG = os.path.join(TMP, "menu.json")      # 不能读用户真实的 ~/.ilife798_menu.json
UID = "0123456789abcdef"          # 编的 uid，别用真实账号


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
    json.dump([{"name": "老号", "uid": "fedcba9876543210", "app_token": "OLDAPP"}], f, ensure_ascii=False)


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


# 手机号 / 通道 / 新号必填到期日 / 图形码 / 短信码（配额只有日期一个维度）
fake_ask.seq = ["13800000001", "1", "2026-12-31", "AAAA", "123456", "y"]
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
check("新号按答的日期写入配额", new_entry.get("expires_at"), "2026-12-31")


# ---------------------------------------------------------------- 3. 登录后用源能读到
loaded = pc.load_accounts([ACCOUNT_FILE], [], None)
check("按源能读到刚登录的号", UID in [a["uid"] for a in loaded], True)


# ---------------------------------------------------------------- 4. 再登一次覆盖旧 token
class FakeClient2(FakeClient):
    def login(self, phone, sms_code, is_mini):
        return {"uid": UID, "token": ("APP" + sms_code).ljust(32, "0"), "stype": 1}


pc.Client = FakeClient2
# 老号重登：到期日一问回车 = 沿用原值，再给图形码 / 短信码
fake_ask.seq = ["13800000001", "1", "", "BBBB", "654321"]
check("第二次登录成功", launch.do_login(), True)
disk = json.load(open(ACCOUNT_FILE, encoding="utf-8"))
check("按 uid 合并，没重复追加", len(disk), 2)
check(".bak 有覆盖前版本", os.path.exists(ACCOUNT_FILE + ".bak"), True)
reloaded = [x for x in disk if x.get("uid") == UID][0]
check("新 token 生效", reloaded["app_token"].startswith("APP"), True)
check("老号重登不动配额", reloaded.get("expires_at"), "2026-12-31")

# 失败时不返回 True（源没变就不用刷新）
class FailClient(FakeClient):
    def login(self, phone, sms_code, is_mini):
        raise RuntimeError("短信码错误")


pc.Client = FailClient
fake_ask.seq = ["13800000001", "1", "", ""]
check("登录失败返回 False", launch.do_login(), False)


# ---------------------------------------------------------------- 5. 余额增长入口已删除，增量改在跑批结束自动显示
check("启动器不再有 do_balance", hasattr(launch, "do_balance"), False)
check("跑批不再有 check-balance 子命令", callable(getattr(batch, "cmd_check_balance", None)), False)
out_buf = io.StringIO()
with contextlib.redirect_stdout(out_buf):
    launch.render(ACCOUNTS)
menu_text = out_buf.getvalue()
check("一级菜单不再列余额增长", "余额增长" in menu_text, False)
check("快速跑批入口还在", "[2]" in menu_text, True)
check("账号管理入口还在", "[3]" in menu_text, True)
check("Actions 管理入口在 [7]", "Actions 管理" in menu_text and "[7]" in menu_text, True)

# ---------------------------------------------------------------- 6. 一级菜单只剩 [3] 账号管理
seq_backup = launch.ask
import builtins
real_input = builtins.input
launch.pause = lambda: None
launch.render = lambda source: None

real_overview = launch.do_overview          # 第 7 节还要用真的实现
real_account_menu = launch.do_account_menu
real_quota_view = launch.do_quota_view
real_accounts = launch.do_accounts
real_add = launch.do_add
real_delete = launch.do_delete
real_login = launch.do_login

hub_calls = []
launch.do_account_menu = lambda source: (hub_calls.append(source), source)[1]

launch.load_accounts_auto = lambda source: [{"name": "甲", "uid": "u1", "app_token": "A1"}]
launch.detect_source = lambda explicit="": "fake-source"

inputs = iter(["3", "0"])
builtins.input = lambda prompt="": next(inputs, "0")
try:
    code = launch.main([])
finally:
    builtins.input = real_input
check("按 3 进账号管理二级菜单", len(hub_calls), 1)

# 老的一级快捷键（录入/登录/删除/换源/配额/积分）不再直接执行，只提示已并入 [3]
handled = []
launch.do_quota_view = lambda source: handled.append(("quota", source))
launch.do_accounts = lambda source: handled.append(("accounts", source))
launch.do_overview = lambda source, with_balance=True: handled.append(("overview", with_balance))
launch.do_add = lambda: handled.append(("add",))
launch.do_delete = lambda source: handled.append(("delete", source))
launch.do_login = lambda: (handled.append(("login",)), False)[1]
launch.time.sleep = lambda s: None
hub_calls.clear()

for key in ("e", "q", "l", "d", "s"):
    inputs = iter([key, "0"])
    builtins.input = lambda prompt="": next(inputs, "0")
    try:
        check("按 %s 不退出菜单" % key, launch.main([]), 0)
    finally:
        builtins.input = real_input
check("按 e/q/l/d/s 不再直接调功能", handled, [])
check("按 e/q/l/d/s 也不进 [3]", hub_calls, [])

# [7] 进 Actions 管理（子进程入口，这里打桩，不真起进程）
actions_calls = []
real_actions_menu = launch.do_actions_menu
launch.do_actions_menu = lambda: actions_calls.append(True)
inputs = iter(["7", "0"])
builtins.input = lambda prompt="": next(inputs, "0")
try:
    check("按 7 不退出菜单", launch.main([]), 0)
finally:
    builtins.input = real_input
    launch.do_actions_menu = real_actions_menu
check("按 7 进 Actions 管理一次", len(actions_calls), 1)

# [0] / quit / exit 仍然退出
for key in ("0", "quit", "exit"):
    inputs = iter([key])
    builtins.input = lambda prompt="": next(inputs, "0")
    try:
        check("按 %s 退出" % key, launch.main([]), 0)
    finally:
        builtins.input = real_input

launch.do_overview = real_overview
launch.do_account_menu = real_account_menu
launch.do_quota_view = real_quota_view
launch.do_accounts = real_accounts
launch.do_add = real_add
launch.do_delete = real_delete
launch.do_login = real_login

# ---------------------------------------------------------------- 7. 账号总览带可用积分与钱包
import ilife798_account_info as info


class OverviewClient:
    """总览用假客户端：第一个号全好，第二个号积分挂、第三个号钱包挂。"""

    modes = iter(["ok", "points_fail", "wallet_fail"])

    def __init__(self, mode):
        self.mode = mode

    def points_raw(self, token, is_app):
        if self.mode == "points_fail":
            raise pc.ApiError("积分接口 500")
        return {"valid": 9565, "total": 43235, "score": 9565}

    def wallet_owner(self, token):
        if self.mode == "wallet_fail":
            raise pc.ApiError("钱包接口 500")
        return {"active": pc.parse_wallet({"id": "W1", "ep": {"id": "E1", "name": "示例学院"},
                                           "olCash": 0.02, "olGift": 0.0, "total": 0.02}),
                "wallets": [], "refund_progress": {}}


overview_accounts = [
    {"name": "甲", "uid": "u1", "app_token": "A1", "phone": "13800000001"},
    {"name": "乙", "uid": "u2", "app_token": "A2"},
    {"name": "丙", "uid": "u3", "app_token": "A3"},
]

launch.load_accounts_auto = lambda source: overview_accounts
launch._secrets = lambda: ("gw", "a", "m")

real_check = info.check_accounts


def fake_check(factory, accounts, workers=3, log_fn=None):
    return [info.query_one(factory(a), a) for a in accounts]


info.check_accounts = lambda factory, accounts, workers=3, log_fn=None: [
    info.query_one(OverviewClient(m), a)
    for a, m in zip(accounts, ["ok", "points_fail", "wallet_fail"])
]

out = []
real_print = print
launch.print = lambda *a, **k: out.append(" ".join(str(x) for x in a))


class AnyStr(str):
    pass


try:
    launch.do_overview("fake", with_balance=True)
    text = "\n".join(out)
    out.clear()
    launch.do_overview("fake", with_balance=False)
    text_list = "\n".join(out)
finally:
    import builtins
    launch.print = builtins.print
    info.check_accounts = real_check

check("总览表头有可用积分列", "可用积分" in text, True)
check("总览表头有钱包合计列", "钱包合计" in text, True)
check("总览里出现可用积分 9565", "9565" in text, True)
check("总览里有查询失败原因", "积分接口 500" in text or "积分：" in text, True)
check("总览表头没有累计积分（总览只报可用）", "累计积分" in text, False)
check("清单模式不联网查余额（没有钱包合计列）", "钱包合计" in text_list, False)
check("清单模式不出现余额数字", "9565" in text_list, False)
check("清单模式仍有账号名", "甲" in text_list, True)
check("清单模式仍统计通道", "共 3 个" in text_list, True)

launch.load_accounts_auto = lambda source: []
out.clear()
launch.print = lambda *a, **k: out.append(" ".join(str(x) for x in a))
try:
    launch.do_overview("fake", with_balance=True)
finally:
    import builtins
    launch.print = builtins.print
check("没有账号时不崩", "没有可显示的账号" in "\n".join(out), True)

# ---------------------------------------------------------------- 8. 一级菜单只有 [3]，八个入口全在二级菜单
launch.load_accounts_auto = lambda source: [{"name": "甲", "uid": "u1", "app_token": "A1"}]
launch.clear = lambda: None
real_time_sleep = launch.time.sleep
launch.time.sleep = lambda s: None
launch.pause = lambda: None
real_detect_source = launch.detect_source

dispatch = []
launch.do_overview = lambda source, with_balance=True: dispatch.append(("overview", with_balance))
launch.do_quota_view = lambda source: dispatch.append(("quota", source))
launch.do_accounts = lambda source: dispatch.append(("accounts", source))
launch.do_add = lambda: dispatch.append(("add",))
launch.do_delete = lambda source: dispatch.append(("delete", source))
launch.do_channel = lambda source: dispatch.append(("channel", source))
launch.do_login = lambda: (dispatch.append(("login",)), True)[1]
launch.detect_source = lambda explicit="": "after-login-source"

seq = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "0"]
launch.ask = lambda prompt, default="": seq.pop(0) if seq else "0"
returned = launch.do_account_menu("orig")
check("二级 1 进纯清单", dispatch[0], ("overview", False))
check("二级 2 进清单+余额", dispatch[1], ("overview", True))
check("二级 3 进配额与到期", dispatch[2][0], "quota")
check("二级 4 进积分与余额明细", dispatch[3][0], "accounts")
check("二级 5 进录入账号", dispatch[4][0], "add")
check("二级 6 进登录账号", dispatch[5][0], "login")
check("二级 7 进通道管理", dispatch[6][0], "channel")
check("二级 8 进删除账号（用登录后的新源）", dispatch[7], ("delete", "after-login-source"))
check("九个入口各调一次", len(dispatch), 8)   # 9=换源不调函数，只改返回值
check("换源后返回值跟着变", returned, "0")     # 序列用完返回 "0"，正常退出

# 换源真的改变返回值（调用方靠它回写一级菜单）
seq = ["9", "0"]
answers = iter(["9", "C:/new/accounts.json", "0"])
launch.ask = lambda prompt, default="": next(answers, "0")
launch.detect_source = real_detect_source
switched = launch.do_account_menu("orig")
check("二级 9 换账号源后返回新源", switched, "C:/new/accounts.json")

# 0 直接返回，不调任何视图
dispatch.clear()
seq = ["0"]
launch.ask = lambda prompt, default="": seq.pop(0) if seq else "0"
before = launch.do_account_menu("keep-me")
check("按 0 直接返回且源不变", before, "keep-me")
check("按 0 不调任何入口", dispatch, [])

# 非法输入不炸、能继续
dispatch.clear()
seq = ["zz", "3", "0"]
launch.ask = lambda prompt, default="": seq.pop(0) if seq else "0"
launch.do_account_menu("fake")
check("非法输入后仍可继续", dispatch[0][0], "quota")

# 没有账号源时不崩
dispatch.clear()
launch.do_account_menu("")
check("没有账号源时也能进菜单（提示后仍可用）", dispatch, [])

launch.time.sleep = real_time_sleep

print("\n%s" % ("全部通过" if ok else "存在失败"))
sys.exit(0 if ok else 1)
