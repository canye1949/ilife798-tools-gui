# -*- coding: utf-8 -*-
"""code=1「用户不存在积分信息」处理回归：兜底 / 归类未开通 / 正常路径 / 钱包不受影响。"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

import ilife798_pc as pc
import ilife798_account_info as info

ACCOUNT = {"name": "测试号", "uid": "aaaa1111bbbb2222", "app_token": "tok-app", "mini_token": ""}

class FakeCode1:
    """acc-score 报 code=1，mission-lst 能给出 accScoreRsp。"""
    def __init__(self):
        self.calls = []
    def points_raw(self, token, is_app):
        self.calls.append(("acc-score", token, is_app))
        raise pc.ApiError("积分查询失败（code=1：用户不存在积分信息）", 1)
    def points_fallback(self, token, is_app):
        self.calls.append(("mission-lst", token, is_app))
        return {"valid": 10810, "total": 44480, "score": 10810, "source": "mission-lst"}
    def wallet_owner(self, token, all_wallets=True):
        return {"active": {"cash": 0.02, "gift": 0.0, "total": 0.02, "name": "默认钱包", "id": "w1", "eid": "e1"}}

class FakeMissing(FakeCode1):
    """两层都没有：真·未开通积分。"""
    def points_fallback(self, token, is_app):
        self.calls.append(("mission-lst", token, is_app))
        return None

class FakeOk:
    def points_raw(self, token, is_app):
        return {"valid": 1685, "total": 11605, "score": 1685}
    def points_fallback(self, token, is_app):
        raise AssertionError("正常路径不该走兜底")
    def wallet_owner(self, token, all_wallets=True):
        return {"active": {"cash": 1, "gift": 0.5, "total": 1.5, "name": "默认钱包", "id": "w1", "eid": "e1"}}

class FakeExpired:
    def points_raw(self, token, is_app):
        raise pc.SessionExpired("code=-99")
    def points_fallback(self, token, is_app):
        return None
    def wallet_owner(self, token, all_wallets=True):
        return {"active": {"total": 0}}

def check(label, got, want):
    status = "ok  " if got == want else "FAIL"
    print("%s %s  got=%r want=%r" % (status, label, got, want))
    return got == want

def main():
    ok = True
    c = FakeCode1()
    r = info.query_one(c, ACCOUNT)
    ok &= check("code=1 → 走兜底拿到可用积分", r["available"], 10810)
    ok &= check("code=1 → 累计积分也有", r["accumulated"], 44480)
    ok &= check("code=1 → 不算未开通", r["points_missing"], False)
    ok &= check("兜底来源标记", r["points_source"], "mission-lst")
    ok &= check("code=1 → 不算失败", r["error"], "")
    ok &= check("钱包照常", r["wallet_total"], 0.02)
    ok &= check("先 acc-score 后 mission-lst", [x[0] for x in c.calls], ["acc-score", "mission-lst"])

    lines = info.format_table([r])
    ok &= check("表格备注提示兜底", "任务列表兜底" in lines[-1], True)

    m = info.query_one(FakeMissing(), ACCOUNT)
    ok &= check("两层都空 → points_missing", m["points_missing"], True)
    ok &= check("两层都空 → 不报错误", m["error"], "")
    ok &= check("两层都空 → note 标注", m.get("note"), info.POINTS_MISSING)
    ok &= check("两层都空 → 钱包仍有值", m["wallet_total"], 0.02)
    row = info.format_table([m])[-1]
    ok &= check("表格写未开通", "未开通" in row, True)

    good = info.query_one(FakeOk(), ACCOUNT)
    ok &= check("正常号可用积分", good["available"], 1685)
    ok &= check("正常号 source", good["points_source"], "acc-score")

    exp = info.query_one(FakeExpired(), ACCOUNT)
    ok &= check("会话过期仍归失败", "会话过期" in exp["error"], True)
    ok &= check("会话过期不算未开通", exp["points_missing"], False)

    stats = info.summarize([r, m, good, exp])
    ok &= check("汇总·未开通计数", stats["points_missing"], 1)
    ok &= check("汇总·失败计数", stats["failed"], 1)
    ok &= check("汇总·积分查到数", stats["points_ok"], 2)
    print(info.summary_line([r, m, good, exp]))

    logs = []
    info.check_accounts(lambda a: FakeMissing(), [ACCOUNT], workers=1, log_fn=logs.append)
    ok &= check("日志行含未开通", "未开通积分" in logs[0], True)
    print("日志样例:", logs[0])

    print("\n%s" % ("全部通过" if ok else "存在失败"))
    return 0 if ok else 1

if __name__ == "__main__":
    sys.exit(main())