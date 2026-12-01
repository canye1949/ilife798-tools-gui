# -*- coding: utf-8 -*-
"""Actions 账号快照管理：路径 / 对数 / 合并 / 增删 / 上传注入 / 查积分编排。

gh 与 secret 上传全部打桩：跑测试不会真动仓库 secret，也不会真触发 Actions。
"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

import ilife798_account_info as info
import ilife798_action as action

ok = True


def check(label, got, want):
    global ok
    if got != want:
        ok = False
        print("FAIL %s\n  got  %r\n  want %r" % (label, got, want))
    else:
        print("ok   %s" % label)


class FakeCompleted:
    def __init__(self, returncode=0, stdout=b"", stderr=b""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class FakeGh:
    """按队列返回结果并记录 argv。"""

    def __init__(self, results=None):
        self.calls = []
        self.results = list(results or [])

    def __call__(self, argv, **kwargs):
        self.calls.append(list(argv))
        if self.results:
            return self.results.pop(0)
        return FakeCompleted(0, b"", b"")


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += max(0.0, float(seconds))


TMP = tempfile.mkdtemp(prefix="ilife798-actions-")
LOCAL = os.path.join(TMP, "accounts.json")
MIRROR = os.path.join(TMP, "action-accounts.json")


def entry(uid, name, app="", mini="", expires="2027-01-31"):
    record = {"name": name, "uid": uid}
    if app:
        record["app_token"] = app
    if mini:
        record["mini_token"] = mini
    if expires:
        record["expires_at"] = expires
    return record


def write(path, data):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False)
    return path


print("== 路径解析 ==")
os.environ["ILIFE798_DATA_DIR"] = TMP
POSIX = TMP.replace("\\", "/")
check("镜像默认跟 DATA_DIR", action.mirror_path(), POSIX + "/action-accounts.json")
check("本地库跟 DATA_DIR", action.local_path(), POSIX + "/accounts.json")
check("查积分结果目录", action.points_dir(), POSIX + "/action-points")
os.environ["ILIFE798_ACTION_FILE"] = os.path.join(TMP, "custom.json")
check("镜像可单独覆盖", action.mirror_path(), os.path.join(TMP, "custom.json"))
os.environ.pop("ILIFE798_ACTION_FILE")
check("显式路径优先", action.mirror_path("/x/y.json"), "/x/y.json")
os.environ.pop("ILIFE798_DATA_DIR")

print()
print("== 三边对数 ==")
local = [entry("u1", "甲", app="tok-a"), entry("u2", "乙", mini="tok-b")]
mirror = [entry("u2", "乙", mini="tok-OLD"), entry("u3", "丙", app="tok-c")]
diff = action.diff_entries(local, mirror)
check("本地有镜像没有 = added", diff["added"], ["u1"])
check("镜像有本地没有 = removed", diff["removed"], ["u3"])
check("两边都有但变了 = changed", diff["changed"], ["u2"])
check("空镜像时全是新增", len(action.diff_entries(local, [])["added"]), 2)
check("完全一致时无差异", action.diff_entries(local, [dict(x) for x in local]),
      {"added": [], "removed": [], "changed": []})

print()
print("== 合并 ==")
merged, stats = action.merge_entries(local, mirror)
by_uid = {str(item["uid"]): item for item in merged}
check("新增数", stats["added"], 1)
check("更新数", stats["changed"], 1)
check("保留数", stats["kept"], 0)
check("镜像独有默认保留", "u3" in by_uid, True)
check("本地 token 覆盖镜像旧值", by_uid["u2"].get("mini_token"), "tok-b")
check("合并后总数", stats["total"], 3)

pruned, pstats = action.merge_entries(local, mirror, prune=True)
check("prune 去掉镜像独有", [str(x["uid"]) for x in pruned], ["u2", "u1"])
check("prune 计数", pstats["dropped"], 1)

unchanged, ustats = action.merge_entries(local, [dict(x) for x in local])
check("完全一致时 updated=0", ustats["changed"], 0)
check("完全一致时 kept=2", ustats["kept"], 2)

print()
print("== 镜像读写 ==")
check("镜像不存在返回空", action.load_mirror(MIRROR), [])
saved = action.save_mirror(local, MIRROR)
check("写镜像落盘", os.path.exists(saved), True)
check("读回条数", len(action.load_mirror(MIRROR)), 2)
check("写镜像留 .bak", os.path.exists(MIRROR + ".bak"), False)  # 首次写没有旧文件

write(LOCAL, local)
write(MIRROR, mirror)

print()
print("== sync（本地 → 镜像） ==")
pushed = []


def fake_push(**kwargs):
    pushed.append(kwargs)
    return {"ok": True, "with_token": 3, "bytes": 300, "total": 3}


result = action.sync(local_file=LOCAL, mirror_file=MIRROR, pusher=fake_push)
check("sync ok", result["ok"], True)
check("sync 已上传", result["pushed"], True)
check("上传的是镜像文件", pushed[0]["path"], MIRROR)
check("镜像被更新为 3 条", len(action.load_mirror(MIRROR)), 3)
check("push 走默认 secret", pushed[0]["secret"], action.sync_client.DEFAULT_SECRET)

write(MIRROR, mirror)
result = action.sync(local_file=LOCAL, mirror_file=MIRROR, dry_run=True, pusher=fake_push)
check("dry-run 不写镜像", len(action.load_mirror(MIRROR)), 2)
check("dry-run 不推送", pushed[-1]["path"] == MIRROR and result["pushed"], False)
check("dry-run 仍报告差异", result["added"], 1)

write(MIRROR, mirror)
result = action.sync(local_file=LOCAL, mirror_file=MIRROR, push=False)
check("--no-push 只写镜像", result["pushed"], False)
check("--no-push 镜像已更新", len(action.load_mirror(MIRROR)), 3)

write(MIRROR, mirror)
action.sync(local_file=LOCAL, mirror_file=MIRROR, prune=True, push=False)
check("prune 后只留本地有的", [str(x["uid"]) for x in action.load_mirror(MIRROR)], ["u2", "u1"])

print()
print("== 单条增删 ==")
write(MIRROR, mirror)
added = action.add_account("u1", local_file=LOCAL, mirror_file=MIRROR)
check("按 uid 加进镜像", added["ok"], True)
check("新增动作", added["action"], "added")
check("镜像现在 3 条", len(action.load_mirror(MIRROR)), 3)
again = action.add_account("甲", local_file=LOCAL, mirror_file=MIRROR)
check("按名字再点一次是更新", again["action"], "updated")
missing = action.add_account("不存在", local_file=LOCAL, mirror_file=MIRROR)
check("找不到就失败", missing["ok"], False)
check("失败不会写坏镜像", len(action.load_mirror(MIRROR)), 3)

removed = action.remove_account("u1", mirror_file=MIRROR)
check("删一条", removed["removed"], 1)
check("删完剩 2 条", len(action.load_mirror(MIRROR)), 2)
check("删不存在的报错", action.remove_account("u1", mirror_file=MIRROR)["ok"], False)

print()
print("== push_mirror ==")
check("镜像不存在要报错", action.push_mirror(os.path.join(TMP, "nope.json"), pusher=fake_push)["ok"], False)
write(MIRROR, local)
check("镜像在就上传", action.push_mirror(MIRROR, pusher=fake_push)["ok"], True)

print()
print("== 状态（gh 打桩） ==")
write(LOCAL, local)
write(MIRROR, mirror)
gh = FakeGh([FakeCompleted(0, b"ILIFE798_ACCOUNTS\t2026-11-29T11:29:02Z\n")])
info_state = action.status(local_file=LOCAL, mirror_file=MIRROR, runner=gh)
check("本地条数", info_state["local_count"], 2)
check("镜像条数", info_state["mirror_count"], 2)
check("待加入", info_state["added"], ["u1"])
check("线上存在", info_state["remote_exists"], True)
check("线上更新时间", info_state["remote_updated_at"], "2026-11-29T11:29:02Z")
check("status 调的是 secret list", gh.calls[0][:3], ["gh", "secret", "list"])

print()
print("== 查积分编排 ==")
gh = FakeGh([
    FakeCompleted(0, b"", b""),
    FakeCompleted(0, b'[{"databaseId": 4242, "status": "queued", "createdAt": "2026-11-29T12:00:00Z"}]', b""),
])
triggered = action.trigger_points(names="甲,乙", workers=2, runner=gh)
check("触发 ok", triggered["ok"], True)
check("拿到 run id", triggered["run_id"], "4242")
check("触发命令", gh.calls[0][:4], ["gh", "workflow", "run", "points.yml"])
check("names 透传", "names=甲,乙" in gh.calls[0], True)
check("workers 透传", "workers=2" in gh.calls[0], True)
check("用 run list 找刚触发的 run", gh.calls[1][:3], ["gh", "run", "list"])

gh = FakeGh([FakeCompleted(0, b'{"status": "completed", "conclusion": "success"}', b"")])
check("等 run 成功", action.wait_run("4242", runner=gh, sleep=lambda s: None)["ok"], True)

gh = FakeGh([FakeCompleted(0, b'{"status": "completed", "conclusion": "failure"}', b"")])
failed = action.wait_run("4242", runner=gh, sleep=lambda s: None)
check("等 run 失败要报出来", failed["ok"], False)
check("失败带结论", failed["conclusion"], "failure")

fake_clock = FakeClock()
real_time = action.time
action.time = fake_clock
try:
    gh = FakeGh([FakeCompleted(0, b'{"status": "in_progress", "conclusion": null}', b"")] * 10)
    timeout = action.wait_run("4242", runner=gh, timeout_s=30, poll_s=10, sleep=fake_clock.sleep)
    check("超时要报错", timeout["ok"], False)
    check("超时文案", "超时" in timeout["error"], True)
finally:
    action.time = real_time

print()
print("== 下载结果 ==")
gh = FakeGh([FakeCompleted(0, b"", b"")])
check("artifact 缺文件要报错", action.fetch_points("4242", target_dir=os.path.join(TMP, "dl1"), runner=gh)["ok"], False)

target = os.path.join(TMP, "dl2")
os.makedirs(target, exist_ok=True)
sample = info.payload([info._empty_result({"uid": "u1", "name": "甲"})])
with open(os.path.join(target, "points.json"), "w", encoding="utf-8") as handle:
    json.dump(sample, handle, ensure_ascii=False)
got = action.fetch_points("4242", target_dir=target, runner=FakeGh([FakeCompleted(0, b"", b"")]))
check("下载成功", got["ok"], True)
check("读出账号数", len(got["payload"]["accounts"]), 1)

payload = got["payload"]
check("无结果时不渲染", action.format_points(None), [])
check("有结果时渲染出表", len(action.format_points(payload)) > 1, True)
check("渲染含表头", "账号" in "".join(action.format_points(payload)), True)

print()
print("== 触发跑批（batch，并发默认最大） ==")
batch_mirror = write(os.path.join(TMP, "batch-mirror.json"), [
    entry("u1", "甲", app="t1"), entry("u2", "乙", mini="t2"), {"name": "无token", "uid": "u9"}])
check("默认并发=带 token 的账号数", action.batch_workers_default(batch_mirror), 2)
big = [entry("u%d" % i, "n%d" % i, app="t") for i in range(50)]
big_path = write(os.path.join(TMP, "batch-big.json"), big)
check("并发按上限封顶", action.batch_workers_default(big_path), min(50, action.max_parallel()))
check("上限至少 1", action.max_parallel() >= 1, True)

gh = FakeGh([FakeCompleted(0, b"", b""),
             FakeCompleted(0, b'[{"databaseId": 777, "status": "queued", "createdAt": "x"}]', b"")])
res = action.trigger_batch(dry_run=True, mirror_file=batch_mirror, runner=gh)
check("batch 触发 ok", res["ok"], True)
check("默认 dry-run", res["dry_run"], True)
check("dry_run=true 透传", "dry_run=true" in gh.calls[0], True)
check("workers 默认 2", "workers=2" in gh.calls[0], True)
check("拿到 batch run id", res["run_id"], "777")
check("跑的是 ilife798.yml", gh.calls[0][3], "ilife798.yml")

gh = FakeGh([FakeCompleted(0, b"", b""),
             FakeCompleted(0, b'[{"databaseId": 778, "status": "queued", "createdAt": "x"}]', b"")])
live = action.trigger_batch(dry_run=False, workers=5, names="甲", max_rounds=2,
                           mirror_file=batch_mirror, runner=gh)
check("live dry_run=false", "dry_run=false" in gh.calls[0], True)
check("指定 workers=5", "workers=5" in gh.calls[0], True)
check("names 透传", "names=甲" in gh.calls[0], True)
check("max_rounds 透传", "max_rounds=2" in gh.calls[0], True)

gh = FakeGh([FakeCompleted(1, b"", b"HTTP 403")])
check("触发失败带原因", "HTTP 403" in action.trigger_batch(mirror_file=batch_mirror, runner=gh)["error"], True)

workflow_text = open(os.path.join(HERE, "..", ".github", "workflows", "ilife798.yml"), encoding="utf-8").read()
check("定时改到北京 23:30（UTC15:30）", 'cron: "30 15 * * *"' in workflow_text, True)
check("workflow 默认 workers=0（最大）", 'default: "0"' in workflow_text, True)
check("跑完发通知：workflow 有 GitHub Issue 通知步骤", "发通知（GitHub Issue）" in workflow_text and "gh issue create" in workflow_text, True)

real_trigger_batch = action.trigger_batch
action.trigger_batch = lambda **kwargs: {"ok": True, "run_id": "9", "workers": 3,
                                         "dry_run": True, "error": ""}
try:
    check("batch CLI 退出码 0", action.main(["batch", "--dry-run", "--file", batch_mirror]), 0)
finally:
    action.trigger_batch = real_trigger_batch

print()
print("== CLI ==")
write(LOCAL, local)
write(MIRROR, mirror)
check("add 退出码 0",
      action.main(["add", "--uid", "u1", "--local", LOCAL, "--file", MIRROR]), 0)
check("remove 退出码 0",
      action.main(["remove", "--uid", "u1", "--file", MIRROR]), 0)
check("add 找不到退出码 1",
      action.main(["add", "--uid", "who", "--local", LOCAL, "--file", MIRROR]), 1)
check("sync --no-push 退出码 0",
      action.main(["sync", "--local", LOCAL, "--file", MIRROR, "--no-push"]), 0)
check("push --dry-run 退出码 0",
      action.main(["push", "--file", MIRROR, "--dry-run"]), 0)

print()
if ok:
    print("ACTION PASS")
else:
    print("ACTION FAIL")
    sys.exit(1)
