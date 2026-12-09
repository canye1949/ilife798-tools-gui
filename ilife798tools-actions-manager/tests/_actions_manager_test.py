# -*- coding: utf-8 -*-
"""ilife798tools-actions-manager 回归测试（全离线，不需要图形界面）。

覆盖：
    账号管理   store/quota 的增删改查：录入 / 同 uid 合并 / 到期日 / 通道 / 删除（GUI 调的就是这些）
    Actions   镜像对数/合并、同步、上传（gh 打桩）、查积分编排（gh 打桩）
    契约       没有任何本地跑批入口（score-send / trigger_batch / run_workflow 都不在），
               也没有命令行入口（ilife798_actions.py / menu.bat / ilife798_captcha_gui.py 已移除）

gh 调用一律走 FakeGh，测试不会碰真实仓库 secret，也不会触发 Actions。
图形界面另有 _gui_actions_manager_test.py（没装 PySide6 时它自己 SKIP，本文件照跑）。
"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

import ilife798_account_info as info  # noqa: E402
import ilife798_action as action  # noqa: E402
import ilife798_api as api  # noqa: E402
import ilife798_quota as quota  # noqa: E402
import ilife798_store as store  # noqa: E402
import ilife798_sync as sync_client  # noqa: E402

ok = True


def check(label, got, want):
    global ok
    if got != want:
        ok = False
        print("FAIL %s\n  got  %r\n  want %r" % (label, got, want))
    else:
        print("ok   %s" % label)


def raises(fn):
    """跑一下 fn，返回抛出的异常类名（没抛就返回 NO-RAISE）。"""
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 - 只为了拿类名做断言
        return type(exc).__name__
    return "NO-RAISE"


class FakeCompleted:
    def __init__(self, returncode=0, stdout=b"", stderr=b""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class FakeGh:
    """按 argv 决定回什么；记录每次调用，用来断言「该调的命令调了」。"""

    def __init__(self, secret_list="ILIFE798_ACCOUNTS 2026-11-30T00:00:00Z", points=None):
        self.calls = []
        self.secret_list = secret_list
        self.points = points if points is not None else {"accounts": [{
            "label": "测试号B", "channel": "app", "available": 12, "accumulated": 30,
            "cash": 0.02, "gift": 0.0, "wallet_total": 0.02, "wallet_name": "主钱包",
            "points_missing": False, "points_source": "", "error": "",
        }]}
        self.pushed_stdin = b""

    def __call__(self, argv, **kwargs):
        self.calls.append(list(argv))
        joined = " ".join(str(part) for part in argv)
        if "secret" in argv and "list" in argv:
            return FakeCompleted(stdout=self.secret_list.encode("utf-8"))
        if "secret" in argv and "set" in argv:
            self.pushed_stdin = kwargs.get("input") or b""
            return FakeCompleted()
        if "workflow" in argv and "run" in argv:
            return FakeCompleted()
        if argv[1:3] == ["run", "list"]:
            return FakeCompleted(stdout=json.dumps([{"databaseId": 4321, "status": "queued"}]).encode("utf-8"))
        if argv[1:3] == ["run", "view"]:
            return FakeCompleted(stdout=json.dumps({"status": "completed", "conclusion": "success"}).encode("utf-8"))
        if "run" in argv and "download" in argv:
            target = argv[argv.index("-D") + 1]
            os.makedirs(target, exist_ok=True)
            with open(os.path.join(target, action.POINTS_FILE), "w", encoding="utf-8") as handle:
                json.dump(self.points, handle, ensure_ascii=False)
            return FakeCompleted()
        del joined
        return FakeCompleted()


def write(path, entries):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(entries, handle, ensure_ascii=False, indent=2)


TMP = tempfile.mkdtemp(prefix="am-test-")
os.environ["ILIFE798_DATA_DIR"] = TMP
LOCAL = os.path.join(TMP, "accounts.json")
MIRROR = os.path.join(TMP, "action-accounts.json")
os.environ["ILIFE798_ACTION_FILE"] = MIRROR

print("== 路径 ==")
check("账号库默认跟 DATA_DIR", sync_client.accounts_path(None).replace("\\", "/"), LOCAL.replace("\\", "/"))
check("镜像默认跟 ACTION_FILE", action.mirror_path(None).replace("\\", "/"), MIRROR.replace("\\", "/"))

print()
print("== 账号管理 ==")
entries = []
check("upsert 新号", store.upsert_entry(entries, "号A", "u1", "app-a", "", expires="2026-12-31"), "added")
check("upsert 同 uid 合并", store.upsert_entry(entries, "号A", "u1", "", "mini-a", expires=""), "merged")
store.save_entries(LOCAL, entries)
saved = store.read_entries(LOCAL)
check("落盘条数", len(saved), 1)
check("补通道后两个 token 都在", (saved[0]["app_token"], saved[0]["mini_token"]), ("app-a", "mini-a"))

check("新增缺到期日被拦", raises(lambda: store.upsert_entry(entries, "号C", "u3", "app-c", "")),
      "QuotaRequired")
check("显式允许才建不过期的号", store.upsert_entry(entries, "号C", "u3", "app-c", "",
                                                 require_expiry=False), "added")
entries.pop()   # 只是验一下开关，不留这条
check("再加一个号", store.upsert_entry(entries, "号B", "u2", "app-b", "", expires="2027-01-31"), "added")
store.save_entries(LOCAL, entries)
check("两个号都落盘", len(store.read_entries(LOCAL)), 2)

quota_result = store.set_quota(LOCAL, "u2", expires="2027-02-28")
check("改配额命中", (quota_result["changed"], quota_result["uids"]), (True, ["u2"]))
check("改配额生效", str(store.find_entry(store.read_entries(LOCAL), "u2")["expires_at"]), "2027-02-28")
check("改配额只动一条", len(store.read_entries(LOCAL)), 2)
channel_result = store.set_channel(LOCAL, "u2", add={"app": "app-b2"})
check("补通道回执", channel_result["added"], [("号B", "App 1,1")])
check("补通道生效", store.find_entry(store.read_entries(LOCAL), "u2")["app_token"], "app-b2")
cleared = store.set_channel(LOCAL, "u2", clear=["mini"])
check("删小程序（本来没有也不报错）", (cleared["changed"], cleared["cleared"]), (True, []))
preview = store.delete_entries(LOCAL, "号B", dry_run=True)
check("删除预览不写盘", (preview["removed"], len(store.read_entries(LOCAL))), (1, 2))
check("删除", store.delete_entries(LOCAL, "号B")["removed"], 1)
check("删除后只剩一条", len(store.read_entries(LOCAL)), 1)

check("配额解析：天数", quota.parse_expiry("30")[0], True)
check("配额文本不过期", quota.expiry_text({}), "不过期")
check("筛选命中", len(store.match_entries(store.read_entries(LOCAL), "u1")), 1)

print()
print("== Actions：镜像与对数 ==")
local = [{"uid": "u1", "app_token": "app-a"}, {"uid": "u2", "app_token": "app-b"}]
mirror = [{"uid": "u1", "app_token": "old"}, {"uid": "u9", "app_token": "from-actions"}]
check("diff", action.diff_entries(local, mirror),
      {"added": ["u2"], "removed": ["u9"], "changed": ["u1"]})
merged, stats = action.merge_entries(local, mirror)
check("merge 保留镜像独有", [e["uid"] for e in merged], ["u1", "u9", "u2"])
check("merge 统计", (stats["added"], stats["changed"], stats["kept"], stats["dropped"]), (1, 1, 0, 0))
pruned, stats2 = action.merge_entries(local, mirror, prune=True)
check("merge --prune", [e["uid"] for e in pruned], ["u1", "u2"])
check("merge --prune 统计", stats2["dropped"], 1)

write(LOCAL, local)
write(MIRROR, mirror)
added = action.add_account("u2", local_file=LOCAL, mirror_file=MIRROR)
check("镜像增", (added["ok"], added["action"]), (True, "added"))
check("镜像增后条数", len(action.load_mirror(MIRROR)), 3)
check("镜像增找不到的号", action.add_account("nobody", local_file=LOCAL, mirror_file=MIRROR)["ok"], False)
check("镜像删", action.remove_account("u9", mirror_file=MIRROR)["removed"], 1)
check("镜像删后条数", len(action.load_mirror(MIRROR)), 2)
check("镜像删不存在的号", action.remove_account("who", mirror_file=MIRROR)["ok"], False)

print()
print("== Actions：同步 / 上传 / 对数（gh 打桩）==")
write(LOCAL, local)
write(MIRROR, [])
pushed = {}

def fake_pusher(**kwargs):
    pushed.update(kwargs)
    return {"ok": kwargs.get("dry_run", False) is False, "bytes": 42, "with_token": 2, "error": ""}

dry = action.sync(local_file=LOCAL, mirror_file=MIRROR, dry_run=True, pusher=fake_pusher)
check("sync dry-run 不写镜像", (dry["ok"], os.path.exists(MIRROR) and action.load_mirror(MIRROR)), (True, []))
check("sync dry-run 不上传", dry["pushed"], False)

real = action.sync(local_file=LOCAL, mirror_file=MIRROR, pusher=fake_pusher)
check("sync 真同步后镜像 2 条", len(action.load_mirror(MIRROR)), 2)
check("sync 标记已上传", real["pushed"], True)
check("pusher 收到了镜像路径", os.path.basename(str(pushed.get("path"))), "action-accounts.json")

fake = FakeGh()
info_status = action.status(local_file=LOCAL, mirror_file=MIRROR, runner=fake)
check("status 三边计数", (info_status["local_count"], info_status["mirror_count"]), (2, 2))
check("status 看到线上 secret", (info_status["remote_exists"], info_status["remote_updated_at"]),
      (True, "2026-11-30T00:00:00Z"))
check("status 调了 gh secret list", any(c[1:3] == ["secret", "list"] for c in fake.calls), True)

fake = FakeGh()
push_result = sync_client.push(path=LOCAL, runner=fake)
check("push 成功", push_result["ok"], True)
payload = json.loads(fake.pushed_stdin.decode("utf-8"))
check("push 内容 2 个号", len(payload), 2)
check("push 没把内容放命令行", any("app-a" in " ".join(c) for c in fake.calls), False)

check("sync --no-push 只写镜像", action.sync(local_file=LOCAL, mirror_file=MIRROR, push=False)["pushed"], False)

print()
print("== Actions：查积分编排（gh 打桩）==")
result = action.points(workers=2, target_dir=os.path.join(TMP, "points-run"), runner=FakeGh(),
                       log=lambda _m: None, sleep=lambda _s: None)
check("points 成功", result["ok"], True)
check("points 拿到 run id", result["run_id"], "4321")
check("points 取回 payload", isinstance(result["payload"], dict), True)
lines = action.format_points(result["payload"])
check("payload 能渲染成表", lines[0].startswith("账号"), True)
check("summary 行", lines[-1].startswith("共 1 个账号"), True)

print()
print("== 契约：这个包里没有本地跑批 ==")
for banned in ("run_account", "cmd_run", "parse_mission_list", "merge_missions"):
    check("api 没有 %s" % banned, hasattr(api, banned), False)
for banned in ("execute_mission", "sign_in", "_post_score_send", "pace"):
    check("Client 没有 %s" % banned, hasattr(api.Client, banned), False)
for banned in ("trigger_batch", "batch_workers_default", "max_parallel", "cmd_batch"):
    check("action 没有 %s" % banned, hasattr(action, banned), False)
check("sync 没有 run_workflow", hasattr(sync_client, "run_workflow"), False)
check("action 子命令没有 batch", "batch" in action.build_parser()._subparsers._group_actions[0].choices, False)
check("不依赖 batch 模块", "ilife798_batch" in sys.modules, False)
check("不依赖 pc 模块", "ilife798_pc" in sys.modules, False)

print()
print("== 契约：命令行入口已移除，只剩图形界面 ==")
PKG = os.path.abspath(os.path.join(HERE, ".."))
SRC = os.path.join(PKG, "src")
for gone in ("ilife798_actions.py", "ilife798_captcha_gui.py"):
    check("src 里没有 %s" % gone, os.path.exists(os.path.join(SRC, gone)), False)
check("没有 menu.bat", os.path.exists(os.path.join(PKG, "menu.bat")), False)
check("ilife798_actions 不再可 import", raises(lambda: __import__("ilife798_actions")),
      "ModuleNotFoundError")
check("GUI 入口还在", os.path.exists(os.path.join(SRC, "ilife798_gui.py")), True)

print()
if ok:
    print("ACTIONS-MANAGER PASS")
else:
    print("ACTIONS-MANAGER FAIL")
    sys.exit(1)
