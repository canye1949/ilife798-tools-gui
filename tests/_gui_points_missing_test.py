# -*- coding: utf-8 -*-
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.abspath(os.path.join(HERE, "..", "src"))
sys.path.insert(0, SRC)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")
try:
    from PySide6.QtWidgets import QApplication
except Exception:
    print("skip: 没有 PySide6（pip install -r requirements.txt）")
    sys.exit(0)
app = QApplication(sys.argv)
import ilife798_gui_pages as pages

accts = [
    {"name": "甲", "uid": "aaaaaaaaaaaa1111", "app_token": "T1", "phone": "13800000001"},
    {"name": "乙", "uid": "bbbbbbbbbbbb2222", "app_token": "T2", "phone": "13800000002"},
]
page = pages.AccountsPage()
page.accounts = accts
page.raw_entries = {a["uid"]: a for a in accts}
page.info_results = [
    {"label": "甲", "uid": accts[0]["uid"], "available": None, "accumulated": None, "wallet_total": 0.02,
     "points_missing": True, "points_source": "", "error": ""},
    {"label": "乙", "uid": accts[1]["uid"], "available": 10810, "accumulated": 44480, "wallet_total": 1.5,
     "points_missing": False, "points_source": "mission-lst", "error": ""},
]
page.render()
t = page.table
rows = []
for r in range(t.rowCount()):
    rows.append([t.item(r, c).text() if t.item(r, c) else "" for c in range(t.columnCount())])
ok = True
def check(label, got, want):
    global ok
    good = got == want
    ok = ok and good
    print(("ok   " if good else "FAIL ") + label + "  got=%r want=%r" % (got, want))

check("第1行可用积分列", rows[0][7], "未开通")
check("第1行备注", rows[0][9], "未开通积分")
check("第2行可用积分", rows[1][7], "10810")
check("第2行备注", rows[1][9], "积分取自任务列表")
print("\n%s" % ("全部通过" if ok else "存在失败"))
sys.exit(0 if ok else 1)