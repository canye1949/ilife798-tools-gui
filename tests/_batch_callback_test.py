# -*- coding: utf-8 -*-
"""并行跑批必须逐账号回调 on_account_done。

2026-11-24 的 bug：GUI「本轮结果」一直是空的。
根因 —— BatchRunner.run_parallel 只在最后 return 全量 results，
on_account_done 只有 run_sequential 里才调；GUI 用默认的「按账号并发」，
于是 sig_account_done 一次都没发，表格永远 0 行（跑完也只在日志里有一句汇总）。
这里用真线程池 + 假 _run_one 锁住「并发也逐条回调、且按完成顺序」。
"""
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

import ilife798_batch as batch

ok = True


def check(label, got, want):
    global ok
    if got != want:
        ok = False
        print("FAIL %s\n  got  %r\n  want %r" % (label, got, want))
    else:
        print("ok   %s" % label)


ENTRIES = [
    {"name": "快号", "uid": "u1", "app_token": "T1"},
    {"name": "慢号", "uid": "u2", "app_token": "T2"},
    {"name": "中号", "uid": "u3", "app_token": "T3"},
]
DELAY = {"u1": 0.01, "u2": 0.25, "u3": 0.08}


def make_runner(done_log, start_log, workers=2):
    runner = batch.BatchRunner(
        client_factory=lambda acc: None,
        concurrency=workers,
        on_account_done=lambda r, i, total: done_log.append((r.label, i, total)),
        on_account_start=lambda i, total, label: start_log.append((i, total, label)),
    )

    def fake_run_one(entry, show_label):
        time.sleep(DELAY[str(entry.get("uid"))])
        return batch.AccountResult(label=str(entry.get("name")), uid=str(entry.get("uid")),
                                    gained=1, verified=True, message="ok")

    runner._run_one = fake_run_one
    return runner


print("== 并发模式逐账号回调 ==")
done, started = [], []
runner = make_runner(done, started, workers=2)
results = runner.run(list(ENTRIES), mode="parallel")
check("三个账号都有结果", len(results), 3)
check("回调次数 = 账号数", len(done), 3)
check("started 也是三个", len(started), 3)

print()
print("== 回调顺序按完成时间（快的先到）==")
labels = [item[0] for item in done]
check("第一个回调是最快的号", labels[0], "快号")
check("最后一个是最慢的号", labels[-1], "慢号")

print()
print("== 进度计数递增且不超过总数 ==")
check("序号递增", [item[1] for item in done], [1, 2, 3])
check("总数一致", {item[2] for item in done}, {3})

print()
print("== 串行模式仍然逐条回调 ==")
done2, started2 = [], []
runner2 = make_runner(done2, started2, workers=1)
results2 = runner2.run(list(ENTRIES), mode="sequential")
check("串行也回调三次", len(done2), 3)
check("串行按列表顺序", [item[0] for item in done2], ["快号", "慢号", "中号"])

print()
print("== 没有 token 的账号不进回调 ==")
done3 = []
runner3 = make_runner(done3, [], workers=2)
runner3.run([{"name": "空号", "uid": "u9", "app_token": ""}], mode="parallel")
check("空 token 不回调", done3, [])

print()
print("全部通过" if ok else "存在失败")
sys.exit(0 if ok else 1)
