# -*- coding: utf-8 -*-
"""配额只按日期算：到期日（expires_at）+ 每天一次（last_run）。次数制已删除。

锁住这些行为：
    parse_expiry         30 = 30 天（今天算第 1 天）/ 2026-12-31 / +30d
    parse_quota          空 = 清空到期日（不过期）
    mark_ran             跑完把 last_run 写成今天，第二天自动恢复
    filter_ran_today     今天跑过的 uid 会被摘掉
    prune                只删已到期的
    migrate              老 runs_left 折成到期日并删字段；<=0 的号直接删
    备份文件             绝不改写
"""
import json, os, shutil, sys, tempfile, threading
from datetime import datetime

# 测试里不弹验证码小窗：走终端/关闭模式，避免等用户输入
os.environ["ILIFE798_CAPTCHA_VIEW"] = "off"

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
import ilife798_quota as quota
import ilife798_store as store

ok = True
F = os.path.join(HERE, "_quota_out.json")
B = os.path.join(HERE, "_quota_backup.json")
NOW = datetime(2026, 11, 24, 9, 0, 0)          # 固定「今天」= 2026-11-24
TODAY = "2026-11-24"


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
    with open(F, "w", encoding="utf-8") as handle:
        json.dump(entries, handle, ensure_ascii=False, indent=2)


def disk():
    with open(F, encoding="utf-8") as handle:
        return json.load(handle)


print("== parse_expiry（只认日期/天数）==")
check("30 = 30 天（今天算第 1 天）", quota.parse_expiry("30", NOW)[:2], (True, "2026-12-23"))
check("1 = 今天就到期", quota.parse_expiry("1", NOW)[:2], (True, TODAY))
check("日期原样", quota.parse_expiry("2026-12-31", NOW)[:2], (True, "2026-12-31"))
check("+30d", quota.parse_expiry("+30d", NOW)[:2], (True, "2026-12-23"))
check("+2w", quota.parse_expiry("+2w", NOW)[:2], (True, "2026-12-07"))
check("过去的日期被拒", quota.parse_expiry("2026-11-01", NOW)[0], False)
check("0 天被拒", quota.parse_expiry("0", NOW)[0], False)
check("乱写被拒", quota.parse_expiry("三十天", NOW)[0], False)

print()
print("== parse_quota / parse_required_expiry ==")
check("空 = 清空到期日", quota.parse_quota("", NOW)[:2], (True, ""))
check("7 = 7 天", quota.parse_quota("7", NOW)[:2][1], "2026-11-30")
check("必填时空被拒", quota.parse_required_expiry("", NOW)[0], False)
check("必填时给日期通过", quota.parse_required_expiry("2026-12-31", NOW)[:2], (True, "2026-12-31"))
check("resolve 空 + 未放行 = 失败", quota.resolve_expiry("")[0], False)
check("resolve 空 + 放行 = 不过期", quota.resolve_expiry("", allow_unlimited=True)[:2], (True, ""))
check("resolve 给 20 = 20 天", quota.resolve_expiry("20", allow_unlimited=True, base=NOW)[:2][1], "2026-12-13")

print()
print("== 到期判定 / 文案 ==")
check("过期 = 不可用", quota.is_dead({"expires_at": "2026-11-01"}, NOW), True)
check("今天到期当天仍可用", quota.is_dead({"expires_at": TODAY}, NOW), False)
check("没有到期日 = 不过期", quota.is_dead({}, NOW), False)
check("老 runs_left=0 不再判死（交给迁移）", quota.is_dead({"runs_left": 0}, NOW), False)
check("剩天数", quota.days_left({"expires_at": "2026-11-27"}, NOW), 3)
check("文案含今天可跑", quota.quota_text({"expires_at": "2026-11-27"}, NOW), "2026-11-27（剩 3 天） · 今日可跑")

print()
print("== 每天一次：mark_ran / filter_ran_today ==")
reset()
write([
    {"name": "甲", "uid": "1111", "app_token": "A"},
    {"name": "乙", "uid": "2222", "app_token": "B"},
])
rep = quota.mark_ran([F], ["1111"], NOW)
check("记下 1 个", rep["marked"], ["甲"])
d = {e["name"]: e for e in disk()}
check("甲的 last_run = 今天", d["甲"]["last_run"], TODAY)
check("乙没被动", "last_run" in d["乙"], False)
# 今天跑过但没达标增量 → 重新选中（未达标不算跑完）；账本记到达标后才跳过
check("今天跑过但未达标的重新选中",
      quota.filter_ran_today([F], ["1111", "2222"], NOW), [])
check("未达标的记入重跑名单",
      quota.ran_today_unmet([F], ["1111", "2222"], NOW), ["1111"])
import ilife798_daily as daily
LEDGER = os.path.join(tempfile.mkdtemp(), "daily-gain.json")
daily.record([{"uid": "1111", "gained": 180, "channel": "app"}], LEDGER, NOW)
check("达标后今天跑过的不再选中",
      quota.filter_ran_today([F], ["1111", "2222"], NOW, ledger_path=LEDGER), ["1111"])
check("换了日期自动恢复",
      quota.filter_ran_today([F], ["1111", "2222"], datetime(2026, 11, 25, 9, 0, 0)), [])
rep2 = quota.mark_ran([F], ["1111"], NOW)
check("同一秒重复写不重复记", rep2["marked"], [])
check("标记不改到期日", "expires_at" in d["甲"], False)

print()
print("== prune：只删已到期 ==")
reset()
write([
    {"name": "过期号", "uid": "1", "app_token": "A", "expires_at": "2026-11-01"},
    {"name": "今天到期", "uid": "2", "app_token": "B", "expires_at": TODAY},
    {"name": "长久号", "uid": "3", "app_token": "C", "expires_at": "2026-12-31"},
    {"name": "不过期号", "uid": "4", "app_token": "D"},
])
rep3 = quota.prune(F, NOW)
check("只删过期号", rep3["removed"], ["过期号"])
check("其余 3 条还在", [e["name"] for e in disk()], ["今天到期", "长久号", "不过期号"])

print()
print("== migrate：次数 → 到期日 ==")
reset()
write([
    {"name": "三次号", "uid": "1", "app_token": "A", "runs_left": 3},
    {"name": "用完号", "uid": "2", "app_token": "B", "runs_left": 0},
    {"name": "长到期号", "uid": "3", "app_token": "C", "runs_left": 5, "expires_at": "2027-01-01"},
    {"name": "已是日期号", "uid": "4", "app_token": "D", "expires_at": "2026-12-31"},
])
rep4 = quota.migrate_runs_to_expiry([F], NOW)
check("迁移了 2 条", sorted(m[0] for m in rep4["moved"]), ["三次号", "长到期号"])
check("用完号被删", rep4["exhausted"], ["用完号"])
after = {e["name"]: e for e in disk()}
check("三次号 → 今天+2", after["三次号"]["expires_at"], "2026-11-26")
check("runs_left 字段已删", "runs_left" in after["三次号"], False)
check("原本更晚的到期日保留", after["长到期号"]["expires_at"], "2027-01-01")
check("已是日期号不动", after["已是日期号"]["expires_at"], "2026-12-31")
check("迁移后只剩 3 条", len(after), 3)

print()
print("== App 备份不被改写 ==")
with open(B, "w", encoding="utf-8") as handle:
    json.dump({"version": 1, "accounts": [{"uid": "1111", "token": "t", "runs_left": 5}]}, handle)
rep5 = quota.mark_ran([B], ["1111"], NOW)
check("备份被跳过", B in rep5["skipped"], True)
rep6 = quota.migrate_runs_to_expiry([B], NOW, dry_run=True)
check("迁移也不碰备份", B in rep6["skipped"], True)
with open(B, encoding="utf-8") as handle:
    check("备份内容未变", json.load(handle)["accounts"][0]["runs_left"], 5)

print()
print("== 登录落盘：新号必须带到期日，且不写 runs_left ==")
# 登录链路（GUI LoginDialog / pc.py login）最终都落到 store.upsert_entry；
# 配额只有到期日，新号缺 expires 会抛 QuotaRequired，绝不默认「不过期」。
reset()
entries = store.read_entries(F)
check("新号登录新增一条",
      store.upsert_entry(entries, "到期号", "abcdef1234567890", "T" * 32, "",
                         expires="2026-12-31"), "added")
store.save_entries(F, entries)
check("落盘 expires_at", disk()[0].get("expires_at"), "2026-12-31")
check("没有写 runs_left", "runs_left" in disk()[0], False)
try:
    store.upsert_entry(store.read_entries(F), "新号", "u-new", "T" * 32, "")
    check("新号缺到期日抛 QuotaRequired", "no-raise", "QuotaRequired")
except store.QuotaRequired:
    check("新号缺到期日抛 QuotaRequired", "raised", "raised")
check("抛错不留半条", [e["uid"] for e in disk()], ["abcdef1234567890"])

print()
print("== 原子写：并发读拿不到半个 JSON ==")
# 跑批收尾写 last_run 时，另一个进程可能正在读 accounts.json。
# 以前是原地截断写，读的一侧有概率拿到半截 JSON；改成 .tmp + os.replace 后读不到半个。
atomic_dir = tempfile.mkdtemp(prefix="ilife798-atomic-", dir=tempfile.gettempdir())
atomic_path = os.path.join(atomic_dir, "accounts.json")
atomic_entries = [{"name": "号%03d" % i, "uid": "u%03d" % i, "app_token": "t"} for i in range(200)]
quota.save_entries(atomic_path, atomic_entries)
check("首次写入是完整数组", len(json.load(open(atomic_path, encoding="utf-8"))), 200)
check("不留下 .tmp", os.path.exists(atomic_path + ".tmp"), False)

stop = threading.Event()
read_errors = []
reads = {"n": 0}


def _reader():
    while not stop.is_set():
        try:
            data = quota.load_json(atomic_path)      # 产品里就是这么读的（含被占用重试）
            if not isinstance(data, list) or len(data) != 200:
                read_errors.append("读到不完整的数组：%r" % (len(data) if isinstance(data, list) else data))
        except Exception as exc:
            read_errors.append(repr(exc))
            return
        reads["n"] += 1


reader = threading.Thread(target=_reader, daemon=True)
reader.start()
try:
    for i in range(80):
        atomic_entries[i % len(atomic_entries)]["last_run"] = "2026-11-28"
        quota.save_entries(atomic_path, atomic_entries)
finally:
    stop.set()
    reader.join(timeout=2)
check("80 次替换期间一次都没读到半个文件", read_errors[:1], [])
check("确实发生了读取", reads["n"] > 0, True)
check("写完仍是完整 200 条", len(json.load(open(atomic_path, encoding="utf-8"))), 200)
check("每轮都留了 .bak", os.path.exists(atomic_path + ".bak"), True)
shutil.rmtree(atomic_dir, ignore_errors=True)
check("临时目录已清理（不往仓库里丢东西）", os.path.exists(atomic_dir), False)

reset()
print()
print("全部通过" if ok else "存在失败")
sys.exit(0 if ok else 1)
