# -*- coding: utf-8 -*-
"""查积分 + 钱包余额：可用/累计两个数、容错、表格、离线快照。

锁住这几条（第一条是 2026-11-16 修过的真 bug）：
    **可用积分取 validScore，不是 totalScore** —— totalScore 是历史累计（含已花掉的），
      实测同一号 9565 / 43235，拿累计当余额会大好几倍
    钱包响应字段按 parseWallet 正确摊平（olCash/olGift/ofCash/ofGift/total/ep.id）
    积分挂了钱包照样出数，钱包挂了积分照样出数（错误只写进备注）
    钱包只认 App 通道头；没有 app_token 时退回 mini
    离线模式完全不联网，只读基线，没有基线要明说
    points() 仍然返回 totalScore（到账核验算增量靠累计值，不能被改坏）
"""
import json, os, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

import ilife798_account_info as info
import ilife798_balance as balance
import ilife798_pc as pc

ok = True


def check(label, got, want):
    global ok
    if got != want:
        ok = False
        print("FAIL %s\n  got  %r\n  want %r" % (label, got, want))
    else:
        print("ok   %s" % label)


# 假数据：uid / 钱包 id 都是编的，不要用真实账号的
WALLET = {
    "id": "0123456789abcdef0123456789abcdef",
    "ep": {"id": "0123456789abcdef", "name": "示例学院",
           "setting": {"olcharge": 0, "olrefund": 1}},
    "owner": {"id": "fedcba9876543210", "name": "示例用户"},
    "olCash": 12.5, "olGift": 3.0, "ofCash": 0.5, "ofGift": 0.0,
    "total": 16.0, "auth": True,
}


# ---------------------------------------------------------------- 1. parseWallet 字段
wallet = pc.parse_wallet(WALLET)
check("钱包 id", wallet["id"], "0123456789abcdef0123456789abcdef")
check("提现用 eid 取 ep.id", wallet["eid"], "0123456789abcdef")
check("钱包名", wallet["name"], "示例学院")
check("归属 uid", wallet["owner_id"], "fedcba9876543210")
check("线上现金", wallet["cash"], 12.5)
check("线上赠送", wallet["gift"], 3.0)
check("线下现金", wallet["offline_cash"], 0.5)
check("合计", wallet["total"], 16.0)
check("可充值（olcharge=0）", wallet["charge_enabled"], False)
check("可退款（olrefund=1）", wallet["refund_enabled"], True)
check("空对象退化成 {}", pc.parse_wallet({}), {})
check("total 缺失时按四项相加", pc.parse_wallet({k: v for k, v in WALLET.items() if k != "total"})["total"], 16.0)


# ---------------------------------------------------------------- 2. 服务端字符串积分
check("字符串积分转 int", pc._as_int("9565"), 9565)
check("空串转 None", pc._as_int(""), None)
check("None 转 None", pc._as_int(None), None)
check("小数形态也能转", pc._as_int("9565.0"), 9565)
check("乱码转 None", pc._as_int("abc"), None)


# ---------------------------------------------------------------- 3. 假客户端
class FakeClient:
    """points_raw 返回服务端原始三件套：valid=可用、total=累计。"""

    def __init__(self, points_ok=True, wallet_ok=True, valid=9565, total=43235, wallet=None):
        self.points_ok = points_ok
        self.wallet_ok = wallet_ok
        self.valid = valid
        self.total = total
        self.wallet = wallet if wallet is not None else WALLET
        self.calls = []

    def points_raw(self, token, is_app):
        self.calls.append(("points_raw", is_app))
        if not self.points_ok:
            raise pc.ApiError("积分接口 500")
        return {"valid": self.valid, "total": self.total, "score": self.valid}

    def wallet_owner(self, token):
        self.calls.append(("wallet", token))
        if not self.wallet_ok:
            raise pc.ApiError("钱包接口 500")
        return {"active": pc.parse_wallet(self.wallet), "wallets": [], "refund_progress": {}}


ACCOUNT = {"name": "甲", "uid": "u1", "app_token": "APPA1", "mini_token": "MINIM1"}

result = info.query_one(FakeClient(), ACCOUNT)
check("可用积分取 validScore", result["available"], 9565)
check("累计积分取 totalScore", result["accumulated"], 43235)
check("可用不等于累计（不是拿累计当余额）", result["available"] != result["accumulated"], True)
check("通道是 app（有 app_token 优先）", result["channel"], "app")
check("钱包合计", result["wallet_total"], 16.0)
check("钱包现金", result["cash"], 12.5)
check("钱包名", result["wallet_name"], "示例学院")
check("正常时无备注", result["error"], "")

result = info.query_one(FakeClient(points_ok=False), ACCOUNT)
check("积分挂了 -> 可用为 None", result["available"], None)
check("积分挂了 -> 钱包照出数", result["wallet_total"], 16.0)
check("积分挂了 -> 备注写原因", "积分：" in result["error"], True)

result = info.query_one(FakeClient(wallet_ok=False), ACCOUNT)
check("钱包挂了 -> 可用积分照出数", result["available"], 9565)
check("钱包挂了 -> 合计为 None", result["wallet_total"], None)
check("钱包挂了 -> 备注写原因", "钱包：" in result["error"], True)

# 只有 mini_token 时也要能查钱包
mini_only = {"name": "乙", "uid": "u2", "app_token": "", "mini_token": "MINIM2"}
cliented = []


def factory(acc):
    c = FakeClient()
    cliented.append(c)
    return c


results = info.check_accounts(factory, [mini_only], workers=1)
check("只用 mini 也能查钱包", results[0]["wallet_total"], 16.0)
check("只用 mini 查钱包用的是 mini token", cliented[0].calls[-1][1], "MINIM2")

# 并发多账号保持输入顺序
accounts = [{"name": "号%d" % i, "uid": "u%d" % i, "app_token": "T%d" % i} for i in range(5)]
results = info.check_accounts(lambda a: FakeClient(), accounts, workers=4)
check("并发保持输入顺序", [r["uid"] for r in results], ["u%d" % i for i in range(5)])


# ---------------------------------------------------------------- 4. points() 兼容性
class RawClient(FakeClient):
    def points(self, token, is_app):
        raw = self.points_raw(token, is_app)
        return {"valid": raw["valid"], "total": raw["total"]}


legacy = pc.Client.points(RawClient(), "T", True)
check("points() 仍返回 totalScore（到账核验靠它算增量）", legacy["total"], 43235)
check("points() 的 valid 是可用积分", legacy["valid"], 9565)


# ---------------------------------------------------------------- 5. 表格与汇总
results = info.check_accounts(lambda a: FakeClient(), [ACCOUNT], workers=1)
lines = info.format_table(results)
check("表头有可用积分列", "可用积分" in lines[0], True)
check("表头有累计积分列", "累计积分" in lines[0], True)
check("表头含 9 个字段名", len(lines[0].split()), 9)
check("表里有账号名", "甲" in lines[2], True)
check("表里的可用积分是 validScore", "9565" in lines[2], True)
summary = info.summarize(results)
check("汇总总数", summary["total"], 1)
check("汇总用可用积分", summary["available_sum"], 9565)
check("汇总另记累计积分", summary["accumulated_sum"], 43235)
check("汇总钱包合计", summary["wallet_sum"], 16.0)
check("汇总行说的是可用积分", "可用积分合计" in info.summary_line(results), True)
check("汇总行不带离线字样", "离线" in info.summary_line(results), False)


# ---------------------------------------------------------------- 6. 只有实时查询，没有缓存模式
check("模块不再提供离线查基线", hasattr(info, "from_state"), False)
check("format_table 不再接受 mode 参数", "mode" in info.format_table.__code__.co_varnames, False)
check("summarize 不再接受 mode 参数", "mode" in info.summarize.__code__.co_varnames, False)
check("summary_line 不再接受 mode 参数", "mode" in info.summary_line.__code__.co_varnames, False)
payload = info.payload(results, "C:/ilife798/balance-state.json")
check("payload 里没有 query_mode 字段", "query_mode" in payload, False)
check("payload 带账号明细", len(payload["accounts"]), 1)
check("payload 带汇总", payload["summary"]["available_sum"], 9565)


# ---------------------------------------------------------------- 7. 命令行不再有 --offline
import ilife798_batch as batch
help_text = []
try:
    batch.main(["accounts", "--help"])
except SystemExit:
    pass


def parse_accounts(extra):
    """直接跑 argparse，看 --offline 是否还被接受。"""
    import argparse
    captured = {}
    real = argparse.ArgumentParser.parse_args

    def fake(self, args=None, namespace=None):
        captured["ok"] = real(self, args, namespace)
        return captured["ok"]

    argparse.ArgumentParser.parse_args = fake
    try:
        batch.main(["accounts", "--source", "C:/ilife798/accounts.json"] + extra)
    except SystemExit as exc:
        captured["code"] = exc.code
    except Exception:
        captured["code"] = "error"
    finally:
        argparse.ArgumentParser.parse_args = real
    return captured


captured = parse_accounts([])
check("不带 --offline 能解析", hasattr(captured.get("ok"), "names"), True)
check("解析结果里没有 offline 属性", hasattr(captured.get("ok"), "offline"), False)

captured = parse_accounts(["--offline"])
check("--offline 已被移除（解析失败退出）", captured.get("code"), 2)

print()
print("%s" % ("全部通过" if ok else "存在失败"))
sys.exit(0 if ok else 1)
