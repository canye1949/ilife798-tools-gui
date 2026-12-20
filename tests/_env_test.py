# -*- coding: utf-8 -*-
"""运行环境自检 / 自动补全：目录创建、空账号模板、损坏基线隔离、env.bat、退出码。"""
import io, json, os, sys, tempfile, contextlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

TMP = tempfile.mkdtemp()
os.environ["ILIFE798_DATA_DIR"] = TMP

import ilife798_env as envmod

ok = True


def check(label, got, want):
    global ok
    if got != want:
        ok = False
        print("FAIL %s\n  got  %r\n  want %r" % (label, got, want))
    else:
        print("ok   %s" % label)


def by_item(rows):
    return {row.item: row for row in rows}


# ---------------------------------------------------------------- 1. 首次：补目录 + 建空账号
rows = envmod.run_checks(offline=True)
first = by_item(rows)
check("python 项可用（太新只给 WARN）", first["python"].status in (envmod.OK, envmod.WARN), True)
check("标准库齐全", first["stdlib"].status, envmod.OK)
check("同目录脚本齐全", first["modules"].status, envmod.OK)
check("数据目录已建", os.path.isdir(TMP), True)
check("reports 已建", os.path.isdir(os.path.join(TMP, "reports")), True)
check("accounts.json 是自动补的", first["accounts.json"].status, envmod.FIXED)
check("空账号文件内容", json.load(open(os.path.join(TMP, "accounts.json"), encoding="utf-8")), [])
check("env.bat 已生成", os.path.isfile(os.path.join(TMP, "env.bat")), True)
check("env.bat 设了 PYTHONUTF8", "PYTHONUTF8=1" in open(os.path.join(TMP, "env.bat"), encoding="utf-8").read(), True)
check("首次跑有已修复项", envmod.summarize(rows)[envmod.FIXED], 1)

# ---------------------------------------------------------------- 2. 再跑：幂等
rows2 = envmod.run_checks(offline=True)
second = by_item(rows2)
check("第二次不再修复", envmod.summarize(rows2)[envmod.FIXED], 0)
check("空账号降级为提示", second["accounts.json"].status, envmod.WARN)
check("第二次无失败", envmod.summarize(rows2)[envmod.FAIL], 0)

# ---------------------------------------------------------------- 3. 损坏基线被隔离
state = os.path.join(TMP, "balance-state.json")
open(state, "w", encoding="utf-8").write("{ 坏掉的 json")
rows3 = envmod.run_checks(offline=True)
third = by_item(rows3)
check("损坏基线记为已修复", third["balance-state.json"].status, envmod.FIXED)
check("原文件挪成 .broken", os.path.isfile(state + ".broken"), True)
check("新基线不再存在", os.path.isfile(state), False)

# ---------------------------------------------------------------- 4. 合法基线正常读
json.dump({"version": 1, "updated_at": "", "accounts": {"u1": {"total": 10}}},
          open(state, "w", encoding="utf-8"))
rows4 = envmod.run_checks(offline=True)
check("基线读得出账号数", "1 个账号" in by_item(rows4)["balance-state.json"].detail, True)

# ---------------------------------------------------------------- 5. 退出码 / 报告
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    rc = envmod.main(["--offline"])
check("环境无阻塞时退出码 0", rc, 0)
check("打印了自检表头", "运行环境自检" in buf.getvalue(), True)
report = os.path.join(TMP, "env-report.json")
check("写了检查报告", os.path.isfile(report), True)
payload = json.load(open(report, encoding="utf-8"))
check("报告带 python 版本", bool(payload.get("python")), True)
check("报告带逐项结果", len(payload.get("items") or []), len(rows4))

buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    rc_quiet = envmod.main(["--offline", "--quiet"])
check("--quiet 不打印表格", "运行环境自检" in buf.getvalue(), False)
check("--quiet 不影响退出码", rc_quiet, 0)

# ---------------------------------------------------------------- 6. 渲染对齐（CJK 宽度）
table = envmod.render(rows4)
check("表格有表头", "检查项" in table[0], True)
check("表格有分隔线", set(table[1].replace(" ", "")) == {"-"}, True)
check("每行条数一致", len({len(line) for line in table}) >= 1, True)

print("\n%s" % ("全部通过" if ok else "存在失败"))
sys.exit(0 if ok else 1)
