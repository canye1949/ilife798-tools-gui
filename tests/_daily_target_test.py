# -*- coding: utf-8 -*-
"""每日增量目标：mini 100 / app 200 / both 300（左右按 90% 算），
今天跑过但没达标 → 不跳过、重新执行。"""
import os
import sys
import tempfile
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
import ilife798_daily as daily
import ilife798_quota as quota

NOW = datetime(2026, 12, 20, 15, 0, 0)
TODAY = "2026-12-20"

both = {"name": "双端号", "uid": "1001", "app_token": "a" * 32, "mini_token": "m" * 32}
mini = {"name": "小程序号", "uid": "1002", "app_token": "", "mini_token": "m" * 32}
app = {"name": "App号", "uid": "1003", "app_token": "a" * 32, "mini_token": ""}

# 目标口径
assert daily.target_of(both)["target"] == 300 and daily.target_of(both)["threshold"] == 270
assert daily.target_of(mini)["target"] == 100 and daily.target_of(mini)["threshold"] == 90
assert daily.target_of(app)["target"] == 200 and daily.target_of(app)["threshold"] == 180
assert daily.threshold_for(100) == 90 and daily.threshold_for(200) == 180 and daily.threshold_for(300) == 270

with tempfile.TemporaryDirectory() as tmp:
    ledger = os.path.join(tmp, "daily-gain.json")
    accounts = os.path.join(tmp, "accounts.json")

    # 账本不存在：今天跑过也不算达标（重跑）
    assert daily.status_of(both, daily.load_ledger(ledger), NOW)["met"] is False
    assert daily.should_skip_today(both, daily.load_ledger(ledger), True, NOW) is False
    assert daily.should_skip_today(both, daily.load_ledger(ledger), False, NOW) is False

    # 增量累加：小程序 50 + App 120 = 170 < 270 未达标
    daily.record([{"uid": "1001", "gained": 50, "channel": "mini", "label": "双端号"}], ledger, NOW)
    daily.record([{"uid": "1001", "gained": 120, "channel": "app", "label": "双端号"}], ledger, NOW)
    led = daily.load_ledger(ledger)
    g = daily.gains_of(led, "1001", NOW)
    assert g == {"app": 120, "mini": 50, "total": 170}, g
    assert daily.status_of(both, led, NOW)["text"] == "170/300"
    assert daily.is_met(both, led, NOW) is False

    # 双端按「总增量」达标：再拿 100 → 270 达标
    daily.record([{"uid": "1001", "gained": 100, "channel": "app"}], ledger, NOW)
    led = daily.load_ledger(ledger)
    assert daily.is_met(both, led, NOW) is True
    assert daily.is_met(mini, led, NOW) is False         # 无记录：gained 0 < 90
    assert daily.should_skip_today(both, led, True, NOW) is True

    # 小程序号：80 < 90 未达标；90 达标
    daily.record([{"uid": "1002", "gained": 80, "channel": "mini"}], ledger, NOW)
    led = daily.load_ledger(ledger)
    assert daily.is_met(mini, led, NOW) is False
    daily.record([{"uid": "1002", "gained": 10, "channel": "mini"}], ledger, NOW)
    led = daily.load_ledger(ledger)
    assert daily.is_met(mini, led, NOW) is True

    # 未达标/无记录不记增量：gained <= 0 跳过写账本
    daily.record([{"uid": "1003", "gained": 0, "channel": "app"}], ledger, NOW)
    led = daily.load_ledger(ledger)
    assert daily.gains_of(led, "1003", NOW)["total"] == 0

    # 跨天：昨天的账本不影响今天
    daily.record([{"uid": "1003", "gained": 200, "channel": "app"}], ledger, datetime(2026, 12, 19, 15, 0))
    led = daily.load_ledger(ledger)
    assert daily.is_met(app, led, NOW) is False
    assert daily.is_met(app, led, datetime(2026, 12, 19, 15, 0)) is True

    # quota 联动：今天已跑 + 未达标 → 重新执行；达标 → 跳过
    entries = [
        dict(both, last_run=TODAY),
        dict(mini, last_run=TODAY),
        dict(app, last_run=TODAY),
    ]
    import json
    with open(accounts, "w", encoding="utf-8") as fh:
        json.dump(entries, fh, ensure_ascii=False)
    ledger = os.path.join(tmp, "daily-gain-2.json")     # 新账本：前面用例已给 1002 记过 90
    daily.record([{"uid": "1001", "gained": 270, "channel": "app"},
                  {"uid": "1002", "gained": 45, "channel": "mini"},
                  {"uid": "1003", "gained": 200, "channel": "app"}], ledger, NOW)
    done = quota.filter_ran_today([accounts], ["1001", "1002", "1003"], NOW, ledger)
    short = quota.ran_today_unmet([accounts], ["1001", "1002", "1003"], NOW, ledger)
    assert done == ["1001", "1003"], done
    assert short == ["1002"], short

    # 账本缺失时按「未达标」处理（宁可多跑）
    done = quota.filter_ran_today([accounts], ["1001", "1002", "1003"], NOW, os.path.join(tmp, "missing.json"))
    short = quota.ran_today_unmet([accounts], ["1001", "1002", "1003"], NOW, os.path.join(tmp, "missing.json"))
    assert done == [] and short == ["1001", "1002", "1003"], (done, short)

    # 没跑过的号不会被算进 done
    assert quota.filter_ran_today([accounts], ["9999"], NOW, ledger) == []

print("DAILY TARGET PASS")
