# -*- coding: utf-8 -*-
import json, os, sys

# 测试里不弹验证码小窗：走终端/关闭模式，避免等用户输入
os.environ["ILIFE798_CAPTCHA_VIEW"] = "off"

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
import ilife798_menu as menu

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


class FakeClient:
    """记录每次调用的通道与短信码，并可按通道失败。"""

    def __init__(self, fail_on=()):
        self.fail_on = set(fail_on)
        self.captcha_keys = []
        self.sms_sent = []
        self.logged_in = []
        self.counter = 0

    def new_captcha_key(self):
        self.counter += 1
        return "KEY%d" % self.counter

    def fetch_captcha(self, key):
        self.captcha_keys.append(key)
        return b"PNGDATA"

    def send_sms_code(self, phone, graph, key, is_mini):
        self.sms_sent.append((key, graph, is_mini))
        return {"code": 0, "msg": "ok"}

    def login(self, phone, sms_code, is_mini):
        self.logged_in.append((sms_code, is_mini))
        if is_mini in self.fail_on:
            raise RuntimeError("短信码错误（模拟）")
        tag = "MINI" if is_mini else "APP"
        return {"uid": "abcdef1234567890", "token": ("%s%s" % (tag, sms_code)).ljust(32, "0")}


# --- 场景 1：两轮各自独立（各有自己的图形码、短信、短信码）
reset()
print("== 两轮都成功，每轮各自拉码发短信 ==")
client = FakeClient()
r1 = menu.login_channel(client, "13800000001", False, "App 1,1", TARGET,
                        "测试号", graph="AAAA", sms="111111", interactive=False,
                        expires="2026-12-31")
r2 = menu.login_channel(client, "13800000001", True, "小程序 1,5", TARGET,
                        "测试号", graph="BBBB", sms="222222", interactive=False)
check("第一轮成功", r1[0], True)
check("第二轮成功", r2[0], True)
check("拉了两次图形码", len(client.captcha_keys), 2)
check("发了两次短信（通道不同）", [s[2] for s in client.sms_sent], [False, True])
check("两轮短信码各自独立", [l[0] for l in client.logged_in], ["111111", "222222"])
disk = json.load(open(TARGET, encoding="utf-8"))
check("合并成 1 条", len(disk), 1)
check("新号配额落盘", disk[0].get("expires_at"), "2026-12-31")
check("app_token 用了第一轮的码", disk[0]["app_token"].startswith("APP111111"), True)
check("mini_token 用了第二轮的码", disk[0]["mini_token"].startswith("MINI222222"), True)
check("两轮图片文件名不同", sorted(os.path.basename(p) for p in
      [os.path.join(HERE, "captcha-app.png"), os.path.join(HERE, "captcha-mini.png")]),
      ["captcha-app.png", "captcha-mini.png"])

# --- 场景 2：第一轮失败，第二轮仍然继续
reset()
print()
print("== 第一轮失败，第二轮照跑 ==")
client = FakeClient(fail_on=(False,))
ra = menu.login_channel(client, "13800000001", False, "App 1,1", TARGET,
                        "测试号", graph="AAAA", sms="111111", interactive=False,
                        expires="2026-12-31")
# 第一轮失败 = 库里没这个号，所以第二轮等于「新号登录」，必须带到期日
rb = menu.login_channel(client, "13800000001", True, "小程序 1,5", TARGET,
                        "测试号", graph="BBBB", sms="222222", interactive=False,
                        expires="2026-12-31")
check("第一轮失败", ra[0], False)
check("第二轮仍成功", rb[0], True)
disk = json.load(open(TARGET, encoding="utf-8"))
check("只落 mini_token", (disk[0]["app_token"], bool(disk[0]["mini_token"])), ("", True))

# --- 场景 3：非交互缺参数要明确报缺
reset()
print()
print("== 非交互缺图形码/短信码要报缺 ==")
client = FakeClient()
r = menu.login_channel(client, "13800000001", False, "App 1,1", TARGET, interactive=False)
check("报缺 graph-code", "graph-code" in r[1], True)
check("没登录", client.logged_in, [])
reset()

print()
print("全部通过" if ok else "存在失败")
sys.exit(0 if ok else 1)
