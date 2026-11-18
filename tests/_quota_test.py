# -*- coding: utf-8 -*-
import json, os, sys

# 测试里不弹验证码小窗：走终端/关闭模式，避免等用户输入
os.environ["ILIFE798_CAPTCHA_VIEW"] = "off"

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
import ilife798_quota as quota
import ilife798_menu as menu

ok = True
F = os.path.join(HERE, "_quota_out.json")
B = os.path.join(HERE, "_quota_backup.json")


def check(label, got, want):
    global ok
    if got != want:
        ok = False
        print("FAIL %s\n  got  %r\n  want %r" % (label, got, want))
    else:
        print("ok   %s" % label)


def reset():
    for p in (F, F + ".bak", B):
        if os.path.exists(p):
            os.remove(p)


def write(entries):
    json.dump(entries, open(F, "w", encoding="utf-8"), ensure_ascii=False, indent=2)


print("== parse_quota（数字=次数）==")
check("5 = 5 次", quota.parse_quota("5")[:3], (True, 5, ""))
check("1 = 1 次", quota.parse_quota("1")[:3], (True, 1, ""))
check("空 = 不限", quota.parse_quota("")[:3], (True, None, ""))
check("0 被拒", quota.parse_quota("0")[0], False)
check("-3 走日期解析→被拒", quota.parse_quota("-3")[0], False)
check("日期仍可用", quota.parse_quota("2026-12-31")[:3][1:], (None, "2026-12-31"))
check("+30d 仍可用", quota.parse_quota("+30d")[:3][1:], (None, quota.parse_expiry("+30d")[1]))

print()
print("== 扣次数 ==")
reset()
write([
    {"name": "两次号", "uid": "1111", "app_token": "A", "runs_left": 2},
    {"name": "无限号", "uid": "2222", "app_token": "B"},
    {"name": "一次号", "uid": "3333", "app_token": "C", "runs_left": 1},
])
rep = quota.consume_runs([F], ["1111", "2222", "3333"], 1)
check("两次号 2→1", [d for d in rep["decayed"] if d[0] == "两次号"], [("两次号", 1)])
check("一次号用完被删", rep["removed"], ["一次号"])
check("无限号不进 decayed", [d[0] for d in rep["decayed"]], ["两次号"])
disk = {e["name"]: e for e in json.load(open(F, encoding="utf-8"))}
check("文件里剩 2 条", sorted(disk), ["两次号", "无限号"])
check("两次号 runs_left=1", disk["两次号"]["runs_left"], 1)
check("无限号没有 runs_left 字段", "runs_left" in disk["无限号"], False)

print()
print("== 再跑一轮：两次号归零被删 ==")
rep2 = quota.consume_runs([F], ["1111"], 1)
check("归零即删", rep2["removed"], ["两次号"])
check("只剩无限号", [e["name"] for e in json.load(open(F, encoding="utf-8"))], ["无限号"])

print()
print("== 没参与的账号不动 ==")
reset()
write([{"name": "旁观号", "uid": "9999", "app_token": "Z", "runs_left": 3}])
quota.consume_runs([F], ["other-uid"], 1)
check("旁观号仍是 3", json.load(open(F, encoding="utf-8"))[0]["runs_left"], 3)

print()
print("== App 备份不被扣 ==")
json.dump({"version": 1, "accounts": [{"uid": "1111", "token": "t", "runs_left": 5}]},
          open(B, "w", encoding="utf-8"), ensure_ascii=False)
rep3 = quota.consume_runs([B], ["1111"], 1)
check("备份文件被跳过", B in rep3["skipped"], True)
check("备份内容未变", json.load(open(B, encoding="utf-8"))["accounts"][0]["runs_left"], 5)

print()
print("== prune 清理用完/到期的 ==")
reset()
write([
    {"name": "用完号", "uid": "1", "app_token": "A", "runs_left": 0},
    {"name": "过期号", "uid": "2", "app_token": "B", "expires_at": "2026-01-01"},
    {"name": "正常号", "uid": "3", "app_token": "C", "runs_left": 1, "expires_at": "2026-12-31"},
])
rep4 = quota.prune(F)
check("删掉用完+过期", sorted(rep4["removed"]), ["用完号", "过期号"])
check("留下正常号", [e["name"] for e in json.load(open(F, encoding="utf-8"))], ["正常号"])
check("quota_text 正常号", quota.quota_text({"runs_left": 1, "expires_at": "2026-12-31"}).startswith("剩 1 次"), True)

print()
print("== 登录时写 runs ==")


class FakeClient:
    def new_captcha_key(self):
        return "K"

    def fetch_captcha(self, key):
        return b"PNG"

    def send_sms_code(self, phone, graph, key, is_mini):
        return {"code": 0, "msg": "ok"}

    def login(self, phone, sms_code, is_mini):
        return {"uid": "abcdef1234567890", "token": "T" * 32}


reset()
r = menu.login_channel(FakeClient(), "13800000001", False, "App 1,1", F, "次数号",
                       graph="AAAA", sms="111111", interactive=False, runs=3)
check("登录成功", r[0], True)
check("返回带可跑轮数", "可跑 3 轮" in r[1], True)
check("落盘 runs_left=3", json.load(open(F, encoding="utf-8"))[0].get("runs_left"), 3)

reset()
print()
print("全部通过" if ok else "存在失败")
sys.exit(0 if ok else 1)
