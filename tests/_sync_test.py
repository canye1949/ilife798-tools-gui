# -*- coding: utf-8 -*-
"""同步到 GitHub Actions：命令构造 / 结构校验 / 体积上限 / 过期过滤 / secret 状态 / 触发跑批。

gh 全部打桩（fake_run 记录 argv 和 stdin），跑测试不会真上传 secret、不会真触发 Actions。
"""
import datetime
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

import ilife798_sync as sync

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
    """记录每次调用，按队列返回；默认成功。"""

    def __init__(self, results=None):
        self.calls = []
        self.results = list(results or [])

    def __call__(self, argv, **kwargs):
        self.calls.append({"argv": list(argv), "input": kwargs.get("input")})
        if self.results:
            return self.results.pop(0)
        return FakeCompleted(0, b"ILIFE798_ACCOUNTS\t2026-11-29T11:21:46Z\n", b"")


TMP = tempfile.mkdtemp(prefix="ilife798-sync-")
NOW = datetime.date(2026, 11, 29)

ALIVE = {"name": "a", "uid": "u1", "app_token": "tok-alive", "expires_at": "2026-12-31"}
ALIVE2 = {"name": "b", "uid": "u2", "mini_token": "tok-alive2", "expires_at": "2027-01-31"}
EXPIRED = {"name": "c", "uid": "u3", "app_token": "tok-dead", "expires_at": "2026-11-01"}
NO_TOKEN = {"name": "d", "uid": "u4", "expires_at": "2027-01-31"}


def write_json(name, data):
    path = os.path.join(TMP, name)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False)
    return path


print("== 概况与过期判定 ==")
check("条数", sync.summarize([ALIVE, ALIVE2, EXPIRED, NO_TOKEN], NOW)["total"], 4)
check("带 token 条数", sync.summarize([ALIVE, ALIVE2, EXPIRED, NO_TOKEN], NOW)["with_token"], 3)
check("已过期条数", sync.summarize([ALIVE, ALIVE2, EXPIRED, NO_TOKEN], NOW)["expired"], 1)
check("到期日当天仍算有效", sync._expired({"expires_at": "2026-11-29"}, NOW), False)
check("没有到期日不算过期", sync._expired({"expires_at": ""}, NOW), False)
check("坏日期不崩", sync._expired({"expires_at": "不是日期"}, NOW), False)

kept, dropped = sync.prune_expired([ALIVE, EXPIRED, NO_TOKEN], NOW)
check("过滤后剩几条", len(kept), 1)
check("过滤掉几条", dropped, 2)

print()
print("== 读文件与结构校验 ==")
good = write_json("good.json", [ALIVE, ALIVE2])
check("读得到数组", len(sync.load_entries(good)), 2)
check("兼容 {accounts: []}", len(sync.parse_entries(b'{"accounts": [{"uid": "x"}]}')), 1)
bad = write_json("bad.json", {"oops": 1})
check("不是数组要报错", "不是账号数组" in sync.push(bad, runner=FakeGh())["error"], True)
broken = os.path.join(TMP, "broken.json")
with open(broken, "w", encoding="utf-8") as handle:
    handle.write("{not json")
check("坏 JSON 报解析错", "JSON" in sync.push(broken, runner=FakeGh())["error"], True)
check("文件不存在报错", "不存在" in sync.push(os.path.join(TMP, "nope.json"), runner=FakeGh())["error"], True)

print()
print("== 上传命令与 dry-run ==")
gh = FakeGh()
result = sync.push(good, dry_run=True, runner=gh)
check("dry-run ok", result["ok"], True)
check("dry-run 不调用 gh", len(gh.calls), 0)
check("默认 secret 名", result["command"][3], "ILIFE798_ACCOUNTS")
check("命令是 gh secret set", result["command"][:3], ["gh", "secret", "set"])
check("默认仓库", result["command"][5], "canye1949/ilife798-tools")

print()
print("== 真上传 ==")
gh = FakeGh()
result = sync.push(good, runner=gh)
check("上传 ok", result["ok"], True)
check("调用一次 gh", len(gh.calls), 1)
check("argv 正确", gh.calls[0]["argv"][:3], ["gh", "secret", "set"])
uploaded = json.loads(gh.calls[0]["input"].decode("utf-8"))
check("stdin 是紧凑 JSON 数组", [item["uid"] for item in uploaded], ["u1", "u2"])
check("上传条数", result["with_token"], 2)
check("体积就是字节数", result["bytes"], len(gh.calls[0]["input"]))

prunable = write_json("prunable.json", [ALIVE, EXPIRED, NO_TOKEN])
gh = FakeGh()
result = sync.push(prunable, prune=True, runner=gh)
check("prune 只传剩下的", len(json.loads(gh.calls[0]["input"].decode("utf-8"))), 1)
check("prune 掉了两条", result["dropped"], 2)

gh = FakeGh([FakeCompleted(1, b"", b"HTTP 422")])
check("gh 报错要透传", "HTTP 422" in sync.push(good, runner=gh)["error"], True)

def boom(_argv, **_kwargs):
    raise FileNotFoundError("gh 不在 PATH")

check("gh 起不来要报错", "gh 没跑起来" in sync.push(good, runner=boom)["error"], True)

print()
print("== 体积上限 ==")
fat = [{"uid": "u%d" % i, "app_token": "t" * 120, "expires_at": "2027-01-31"} for i in range(600)]
fat_path = write_json("fat.json", fat)
fat_result = sync.push(fat_path, runner=FakeGh())
check("超过 48KB 要拦住", fat_result["ok"], False)
check("错误里说明上限", "48" in fat_result["error"], True)

print()
print("== 线上状态 ==")
gh = FakeGh([FakeCompleted(0, b"OTHER_SECRET\t2026-01-01T00:00:00Z\nILIFE798_ACCOUNTS\t2026-11-29T11:21:46Z\n")])
info = sync.status(good, runner=gh)
check("status ok", info["ok"], True)
check("找到 secret", info["exists"], True)
check("解析更新时间", info["updated_at"], "2026-11-29T11:21:46Z")
check("status 命令", gh.calls[0]["argv"][:3], ["gh", "secret", "list"])
check("本地条数", info["total"], 2)

gh = FakeGh([FakeCompleted(0, b"", b"")])
info = sync.status(good, runner=gh)
check("没配 secret 时 exists=False", info["exists"], False)
check("没配时不报错", info["ok"], True)

gh = FakeGh([FakeCompleted(1, b"", b"not logged in")])
check("查列表失败要报错", "not logged in" in sync.status(good, runner=gh)["error"], True)

print()
print("== 触发跑批 ==")
gh = FakeGh()
result = sync.run_workflow(runner=gh)
check("默认 dry-run", result["dry_run"], True)
check("触发命令", gh.calls[0]["argv"][:3], ["gh", "workflow", "run"])
check("workflow 名", gh.calls[0]["argv"][3], "ilife798.yml")
check("带 dry_run 输入", "dry_run=true" in gh.calls[0]["argv"], True)
check("带 workers 输入", "workers=1" in gh.calls[0]["argv"], True)
check("max_rounds=0 不传", any(arg.startswith("max_rounds") for arg in gh.calls[0]["argv"]), False)

gh = FakeGh()
sync.run_workflow(dry_run=False, workers=3, max_rounds=2, runner=gh)
check("live 传 dry_run=false", "dry_run=false" in gh.calls[0]["argv"], True)
check("workers 生效", "workers=3" in gh.calls[0]["argv"], True)
check("max_rounds 生效", "max_rounds=2" in gh.calls[0]["argv"], True)

print()
print("== 不泄漏 token ==")
leaked = False
for payload in (sync.push(good, runner=FakeGh()), sync.status(good, runner=FakeGh())):
    if "tok-alive" in json.dumps(payload, ensure_ascii=False):
        leaked = True
check("返回的 dict 里不含 token", leaked, False)

print()
print("== CLI 入口 ==")
check("push --dry-run 退出码 0", sync.main(["push", "--dry-run", "--file", good]), 0)
check("省略子命令默认 push", sync.main(["--dry-run", "--file", good]), 0)

# status 会真调 gh：CI 的 runner 上没装 gh，所以这里也打桩（否则测试依赖外部环境）
real_run = sync.subprocess.run
sync.subprocess.run = lambda argv, **kwargs: FakeCompleted(
    0, b"ILIFE798_ACCOUNTS\t2026-11-29T11:21:46Z\n", b"")
try:
    check("status 退出码 0", sync.main(["status", "--file", good]), 0)
finally:
    sync.subprocess.run = real_run

print()
if ok:
    print("SYNC PASS")
else:
    print("SYNC FAIL")
    sys.exit(1)
