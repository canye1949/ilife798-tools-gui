# -*- coding: utf-8 -*-
"""账号页可以单独选「查积分用哪份 accounts.json」，且完全不影响跑批页的源。"""
import json
import os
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
from PySide6.QtWidgets import QApplication

import ilife798_gui_pages as pages
from ilife798_gui_main import MainWindow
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

TMP = tempfile.mkdtemp(prefix="ilife798-accsrc-")
A = os.path.join(TMP, "a.json").replace("\\", "/")
B = os.path.join(TMP, "b.json").replace("\\", "/")


def write(path, count):
    rows = [{"name": "号%d" % i, "uid": "u%03d" % i, "app_token": "t%d" % i} for i in range(count)]
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(rows, handle, ensure_ascii=False)


write(A, 2)
write(B, 3)

INI = os.path.join(TMP, "gui.ini")
settings = QSettings(INI, QSettings.IniFormat)
settings.clear()

print("== 账号页自己选文件 ==")
page = pages.AccountsPage(A, settings=settings)
page.reload()
check("路径框显示当前文件", page.source_edit.text(), A)
check("有选择按钮", page.pick_button.text(), "选择…")
check("初始读到 2 个账号", page.table.rowCount(), 2)
check("还没记过账号页的源", settings.value("accounts_source", "", str), "")


class _FakeDialog:
    path = B

    @staticmethod
    def getOpenFileName(*_args, **_kwargs):
        return _FakeDialog.path, ""


real_dialog = pages.QFileDialog
pages.QFileDialog = _FakeDialog
try:
    page.pick_button.click()
finally:
    pages.QFileDialog = real_dialog
check("选完改用新文件", page.source, B)
check("表格换成新文件的 3 行", page.table.rowCount(), 3)
check("路径框跟着变", page.source_edit.text(), B)
check("记进 QSettings", settings.value("accounts_source", "", str), B)

print()
print("== 手输路径 + 回车 ==")
page.source_edit.setText(A)
page.source_edit.editingFinished.emit()
check("回车后切回 A", page.source, A)
check("表格回到 2 行", page.table.rowCount(), 2)

print()
print("== 重启后：账号页用记住的文件，跑批页仍用默认源 ==")
settings.setValue("accounts_source", B)
window = MainWindow(A, settings=settings)
check("账号页用记住的文件", window.accounts_page.source, B)
check("账号页表格 3 行", window.accounts_page.table.rowCount(), 3)
check("跑批页仍是默认源", window.batch_page.source, A)

print()
print("== 记住的文件被删 → 退回默认源 ==")
settings.setValue("accounts_source", os.path.join(TMP, "gone.json").replace("\\", "/"))
window2 = MainWindow(A, settings=settings)
check("文件不在了就退回默认源", window2.accounts_page.source, A)
check("表格回到 2 行", window2.accounts_page.table.rowCount(), 2)

window.close()
window2.close()
page.close()
print()
print("全部通过" if ok else "存在失败")
sys.exit(0 if ok else 1)
