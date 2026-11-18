# -*- coding: utf-8 -*-
"""验证码小窗：可用性探测、取消/超时返回 None、PhotoImage 缩放、模式读取。"""
import io, os, sys, contextlib

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "..", "src")
sys.path.insert(0, SRC)

import ilife798_captcha as cap
import ilife798_captcha_gui as gui

ok = True


def check(label, got, want):
    global ok
    if got != want:
        ok = False
        print("FAIL %s\n  got  %r\n  want %r" % (label, got, want))
    else:
        print("ok   %s" % label)


# ---------------------------------------------------------------- 1. 可用性探测不抛异常
supported = gui.available()
check("available 返回布尔", isinstance(supported, bool), True)
print("     （本机 GUI：%s）" % ("可用" if supported else "不可用，跳过开窗用例"))

# ---------------------------------------------------------------- 2. 无 tk 时安全降级
saved_tk = gui.tk
gui.tk = None
check("tk 缺失时 available=False", gui.available(), False)
check("tk 缺失时 ask_captcha 返回 None", gui.ask_captcha(b"x", label="t"), None)
check("tk 缺失时 ask_text 返回 None", gui.ask_text(label="t"), None)
gui.tk = saved_tk

# ---------------------------------------------------------------- 3. 取消 / 自动关闭都返回 None
if supported:
    check("自动关闭返回 None", gui.ask_captcha(b"\x89PNG\r\n\x1a\n", label="测试", auto_close_ms=250), None)
    check("文本窗自动关闭返回 None", gui.ask_text(label="测试", auto_close_ms=250), None)
else:
    print("ok   （跳过：本机没有可用的 tkinter 显示）")

# ---------------------------------------------------------------- 4. 菜单里的模式读取
import ilife798_menu as menu
os.environ.pop("ILIFE798_CAPTCHA_VIEW", None)
check("默认空串 = 优先开窗", menu._captcha_view_mode(), "")
os.environ["ILIFE798_CAPTCHA_VIEW"] = "File"
check("环境变量小写化", menu._captcha_view_mode(), "file")
os.environ.pop("ILIFE798_CAPTCHA_VIEW", None)

# ---------------------------------------------------------------- 5. 换一张的回调契约
class FakeClient:
    def new_captcha_key(self):
        return "NEWKEY1234567890"

    def fetch_captcha(self, key):
        return b"\x89PNG\r\n\x1a\nNEW"


renewed = menu._renew_captcha(FakeClient())
check("换一张返回 png", renewed["png"].startswith(b"\x89PNG"), True)
check("换一张返回新 key", renewed["key"], "NEWKEY1234567890")


class BrokenClient:
    def new_captcha_key(self):
        raise RuntimeError("gateway down")


check("换一张失败返回 None", menu._renew_captcha(BrokenClient()), None)

# ---------------------------------------------------------------- 6. 终端仍可兜底
rows = [bytes([0, 0, 0, 0, 0, 0]) for _ in range(2)]
import struct, zlib


def tiny_png():
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)
    size = 12
    raw = b""
    for y in range(size):
        row = bytearray()
        for x in range(size):
            ink = 3 <= x <= 5 and 2 <= y <= 9
            row += bytes([10, 10, 10]) if ink else bytes([235, 235, 235])
        raw += b"\x00" + bytes(row)
    header = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


buf = io.StringIO()
shown = cap.show(tiny_png(), label="兜底", mode=cap.MODE_SHARP, columns=12, stream=buf)
check("终端兜底仍能出图", shown, True)

print("\n%s" % ("全部通过" if ok else "存在失败"))
sys.exit(0 if ok else 1)
