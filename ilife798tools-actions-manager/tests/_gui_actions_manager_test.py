# -*- coding: utf-8 -*-
"""图形界面回归（离屏，不联网）：页面结构 / 账号表 / Actions 标签 / 不跑批的契约 / --smoke 冒烟。

没有 PySide6 时整份跳过（返回 0 并打印 SKIP），这样没装 Qt 的环境也能跑别的测试。
gh 与接口调用一律不触发：只建窗、填假数据、读控件状态。
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "src")
DEMO = os.path.join(HERE, "..", "..", "samples", "demo-accounts.json")
sys.path.insert(0, SRC)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("PYTHONUTF8", "1")

ok = True


def check(label, got, want):
    global ok
    if got != want:
        ok = False
        print("FAIL %s\n  got  %r\n  want %r" % (label, got, want))
    else:
        print("ok   %s" % label)


try:
    from PySide6.QtWidgets import QApplication
    from PySide6 import __version__ as pyside_version
except Exception as exc:  # pragma: no cover - 没装 Qt 的环境
    print("SKIP 图形界面测试（没装 PySide6：%s）" % exc)
    sys.exit(0)

import ilife798_gui_dialogs as dialogs
import ilife798_gui_pages as pages
import ilife798_gui_workers as workers
from ilife798_gui_actions import ActionsPage
from ilife798_gui_dialogs import ChannelDialog, LoginDialog, QuotaDialog
from ilife798_gui_main import MainWindow
from ilife798_gui_theme import apply_theme

print("PySide6 %s，离屏模式 %s" % (pyside_version, os.environ.get("QT_QPA_PLATFORM")))

app = QApplication.instance() or QApplication([])
apply_theme(app)

print()
print("== 主窗与两页 ==")
window = MainWindow(DEMO)
window.resize(1280, 860)
window.show()
for _ in range(3):
    app.processEvents()

check("页面数", window.stack.count(), 2)
check("导航项", len(window.nav_buttons), 2)
check("默认在账号页", window.stack.currentIndex(), 0)
check("账号表行数", window.accounts_page.table.rowCount(), 4)
check("账号表列数", window.accounts_page.table.columnCount(), 9)
check("没有「今日」列（不跑批）", "今日" in window.accounts_page.HEADERS, False)
check("账号页标题", window.windowTitle(), "ilife798tools-actions-manager")

print()
print("== 切到 Actions 页不触发 gh ==")
window.switch_page(1)
for _ in range(2):
    app.processEvents()
check("当前页是 Actions", window.stack.currentIndex(), 1)
check("切页没有起 worker（不自动联网）", window.actions_page.worker, None)
check("Actions 页有刷新/同步/查积分按钮",
      all(hasattr(window.actions_page, name) for name in ("refresh_button", "sync_button", "points_button")), True)
check("Actions 页没有跑批按钮", hasattr(window.actions_page, "batch_button"), False)
check("账号页「Actions 管理」按钮存在", hasattr(window.accounts_page, "actions_button"), True)

print()
print("== Actions 页状态渲染 ==")
window.actions_page.apply_status({
    "ok": True, "local_path": "C:/ilife798/accounts.json", "local_count": 45,
    "mirror_path": "C:/ilife798/action-accounts.json", "mirror_count": 40,
    "remote_exists": True, "remote_updated_at": "2026-11-30T00:00:00Z",
    "added": ["u1", "u2"], "changed": ["u3"], "removed": [],
})
check("本地行", window.actions_page.local_label.text(), "本地：C:/ilife798/accounts.json（45 条）")
check("镜像行", window.actions_page.mirror_label.text(), "镜像：C:/ilife798/action-accounts.json（40 条）")
check("线上行", "已配置" in window.actions_page.remote_label.text(), True)
check("差异行", window.actions_page.diff_label.text(), "差异：待加入 2 · 待更新 1 · 镜像独有 0")
window.actions_page.apply_status({"ok": False, "error": "gh 没装"})
check("失败时降级成一行", window.actions_page.local_label.text(), "本地：读取失败（原因见日志）")

print()
print("== 对话框（不点网络按钮）==")
entry = {"name": "演示号A", "uid": "1000000000000001", "app_token": "a", "mini_token": "m",
         "expires_at": "2026-12-05"}
class _Sig:
    """替身信号：只接 connect / disconnect，不真派发。"""

    def connect(self, *_args, **_kwargs):
        pass

    def disconnect(self, *_args, **_kwargs):
        pass


class _StubCaptchaWorker:
    """登录窗一打开就会拉图形码（真网络）；测试里换成这个，一个字节都不发。"""

    def __init__(self, *_args, **_kwargs) -> None:
        self.sig_done = _Sig()
        self.finished = _Sig()

    def start(self) -> None:
        pass

    def deleteLater(self) -> None:
        pass

    def isRunning(self) -> bool:
        return False

    def wait(self, *_args) -> bool:
        return True


real_captcha = dialogs.CaptchaWorker
dialogs.CaptchaWorker = _StubCaptchaWorker
try:
    login = LoginDialog(DEMO)
    check("登录对话框可建", isinstance(login, LoginDialog), True)
    check("登录窗有关闭收线（_stop_worker）", hasattr(login, "_stop_worker"), True)
    login.reject()                      # 走一遍关窗收线，不能崩
finally:
    dialogs.CaptchaWorker = real_captcha
check("配额对话框可建", isinstance(QuotaDialog(DEMO, dict(entry)), QuotaDialog), True)
check("通道对话框可建", isinstance(ChannelDialog(DEMO, dict(entry)), ChannelDialog), True)

print()
print("== 契约：GUI 里也没有跑批 ==")
check("pages 只有 AccountsPage", sorted(name for name in dir(pages)
      if name[0].isupper() and name.endswith("Page")), ["AccountsPage"])
check("workers 没有 BatchWorker", hasattr(workers, "BatchWorker"), False)
check("workers 没有 points_delta", hasattr(workers, "points_delta"), False)
check("ActionWorker 不再有 batch 分支",
      'self.kind == "batch"' in open(os.path.join(SRC, "ilife798_gui_workers.py"), encoding="utf-8").read(), False)
check("不依赖 ilife798_batch 模块", "ilife798_batch" in sys.modules, False)
check("不依赖 ilife798_pc 模块", "ilife798_pc" in sys.modules, False)

window.close()
app.processEvents()

print()
print("== --smoke 端到端（子进程，和 CI 打包自检同一条路径）==")
target = os.path.join(tempfile.mkdtemp(prefix="am-gui-smoke-"), "shot.png")
proc = subprocess.run([sys.executable, os.path.join(SRC, "ilife798_gui.py"), "--smoke", target, "--source", DEMO],
                      capture_output=True, timeout=180)
text = ""
if os.path.exists(target + ".txt"):
    with open(target + ".txt", encoding="utf-8") as handle:
        text = handle.read()
check("smoke 退出码", proc.returncode, 0)
check("smoke status=OK", "status=OK" in text, True)
check("smoke 两页截图", text.count("shot="), 2)
check("smoke 读到 4 个账号", "accounts=4" in text, True)

print()
if ok:
    print("GUI PASS")
else:
    print("GUI FAIL")
    sys.exit(1)
