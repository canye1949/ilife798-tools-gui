# -*- coding: utf-8 -*-
"""账号页搜手机号：只过滤表格；选中 / 删除仍然落在真实账号上，不会删错号。"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

try:
    import PySide6  # noqa: F401
except Exception:
    print("skip: 没有 PySide6")
    sys.exit(0)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox

import ilife798_gui_pages as pages
from ilife798_gui_theme import apply_theme

ok = True


def check(label, got, want):
    global ok
    if got != want:
        ok = False
        print("FAIL %s\n  got  %r\n  want %r" % (label, got, want))
    else:
        print("ok   %s" % label)


app = QApplication.instance() or QApplication([])
apply_theme(app)

TMP = tempfile.mkdtemp(prefix="ilife798-search-")
PATH = os.path.join(TMP, "accounts.json")

ACCOUNTS = [
    {"name": "小号甲", "uid": "aaaa1111bbbb2222", "phone": "13800138000", "app_token": "t1"},
    {"name": "小号乙", "uid": "cccc3333dddd4444", "phone": "13912345678", "mini_token": "t2"},
    {"name": "无手机号", "uid": "eeee5555ffff6666", "app_token": "t3"},
    {"name": "小号丁", "uid": "gggg7777hhhh8888", "phone": "18577023391", "app_token": "t4"},
]


def write(items):
    with open(PATH, "w", encoding="utf-8") as handle:
        json.dump(items, handle, ensure_ascii=False)


def uids():
    with open(PATH, encoding="utf-8") as handle:
        return [item.get("uid") for item in json.load(handle)]


write(ACCOUNTS)
settings = QSettings(os.path.join(TMP, "gui.ini"), QSettings.IniFormat)
settings.clear()

page = pages.AccountsPage(PATH, settings=settings)
logs = []
page.sig_log.connect(lambda text, tone: logs.append((text, tone)))
page.reload()


def search(text):
    page.search_edit.setText(text)


print("== 搜索框长在账号页 ==")
check("提示里写明搜手机号", "手机号" in page.search_edit.placeholderText(), True)
check("带一键清空", page.search_edit.isClearButtonEnabled(), True)
check("初始 4 行", page.table.rowCount(), 4)
check("初始没有提示文字", page.search_hint.text(), "")

print()
print("== 手机号任意几位都能命中 ==")
search("13800")
check("前几位搜：只剩 1 行", page.table.rowCount(), 1)
check("序号还是文件里的第 1 个", page.table.item(0, 0).text(), "1")
check("账号列", page.table.item(0, 1).text(), "小号甲")
check("手机列仍然打码", page.table.item(0, 4).text(), "138****8000")
check("提示写了匹配数", page.search_hint.text(), "匹配 1 / 共 4")

search("1234")
check("中间几位搜：命中 139 号", page.table.item(0, 1).text(), "小号乙")

search("23391")
check("后 5 位搜：命中 185 号", page.table.item(0, 1).text(), "小号丁")

search("139 1234")
check("中间带空格也认", page.table.rowCount(), 1)

print()
print("== 没有手机号的号不会被数字误伤 ==")
search("5555")
check("5555 来自 uid，仍算命中", page.table.rowCount(), 1)
check("命中的是无手机号那条", page.table.item(0, 1).text(), "无手机号")
search("1270")
check("谁都对不上就 0 行", page.table.rowCount(), 0)
check("0 行时提示写明总数", page.search_hint.text(), "没有匹配（共 4 个账号）")

print()
print("== 选中映射：表格第几行 != 账号列表第几个 ==")
search("139")
page.table.selectRow(0)
check("选中过滤后的第 1 行 = 真实的 139 号", page.current_account().get("uid"), "cccc3333dddd4444")
check("选中后删除按钮可用", page.delete_button.isEnabled(), True)

logs.clear()
page.locate_first_match()
check("回车定位会选中那一行", page.current_account().get("uid"), "cccc3333dddd4444")
check("回车会写一条日志", any("找到 小号乙" in text for text, _tone in logs), True)

print()
print("== 清空就恢复全部 ==")
search("")
check("清空后 4 行", page.table.rowCount(), 4)
check("提示也清掉", page.search_hint.text(), "")
check("清空后没有选中", page.current_account(), None)
check("按钮跟着禁用", page.delete_button.isEnabled(), False)

print()
print("== uid / 备注也能搜（不是纯数字的搜索词）==")
search("cccc")
check("uid 片段命中", page.table.rowCount(), 1)
search("小号丁")
check("备注命中", page.table.item(0, 1).text(), "小号丁")

print()
print("== 刷新不清搜索词 ==")
search("185")
page.reload()
check("reload 后仍只看命中的", page.table.rowCount(), 1)
check("reload 后行号还是原始位置", page.table.item(0, 0).text(), "4")

print()
print("== 筛选状态下删除：只删命中的那个号 ==")
asked = []
real_question = QMessageBox.question


def fake_question(_parent, _title, text, *_args, **_kwargs):
    asked.append(text)
    return QMessageBox.Yes


QMessageBox.question = staticmethod(fake_question)
try:
    search("185")
    page.table.selectRow(0)
    page.delete_selected()
finally:
    QMessageBox.question = real_question

check("确认框问的是 185 号", "小号丁" in (asked[0] if asked else ""), True)
check("文件里只剩另外 3 个号", uids(), ["aaaa1111bbbb2222", "cccc3333dddd4444", "eeee5555ffff6666"])
check("删完搜索词还在，0 行", page.table.rowCount(), 0)
check("删完提示没有匹配", page.search_hint.text(), "没有匹配（共 3 个账号）")

search("")
check("清空后 3 行", page.table.rowCount(), 3)

page.close()
shutil.rmtree(TMP, ignore_errors=True)      # 别在仓库目录里留临时账号文件
print()
print("全部通过" if ok else "存在失败")
sys.exit(0 if ok else 1)
