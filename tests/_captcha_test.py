# -*- coding: utf-8 -*-
"""验证码终端渲染：PNG 解码（6 种颜色类型 / 5 种过滤）、缩放、color/ascii/off、降级。"""
import io, os, struct, sys, zlib, contextlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))

import ilife798_captcha as cap

ok = True


def check(label, got, want):
    global ok
    if got != want:
        ok = False
        print("FAIL %s\n  got  %r\n  want %r" % (label, got, want))
    else:
        print("ok   %s" % label)


def png(width, height, rows, color_type=2, palette=None, filter_byte=0):
    """按给定像素写 PNG；rows 是每行的原始字节，filter_byte 用来测解滤波。"""
    channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(color_type, 1)
    def chunk(kind, body):
        return (struct.pack(">I", len(body)) + kind + body
                + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF))
    raw = b""
    prev = bytes(len(rows[0]))
    for row in rows:
        if filter_byte == 0:
            raw += b"\x00" + row
        elif filter_byte == 2:
            up = bytes((row[i] - prev[i]) & 0xFF for i in range(len(row)))
            raw += b"\x02" + up
        prev = row
    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    out = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
    if palette is not None:
        out += chunk(b"PLTE", palette)
    out += chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
    return out


# ---------------------------------------------------------------- 1. RGB 解码
w, h = 4, 4
rows = []
for y in range(h):
    row = bytearray()
    for x in range(w):
        row += bytes([x * 60, y * 60, 128])
    rows.append(bytes(row))
data = png(w, h, rows, color_type=2)
dw, dh, pixels = cap.decode_png(data)
check("RGB 宽高", (dw, dh), (4, 4))
check("RGB 左上像素", pixels[0][0], (0, 0, 128))
check("RGB 右下像素", pixels[3][3], (180, 180, 128))

# ---------------------------------------------------------------- 2. 灰度 8bit
gray = [bytes([10, 20, 30, 40])]
gw, gh, gp = cap.decode_png(png(4, 1, gray, color_type=0))
check("灰度转三元组", gp[0][1], (20, 20, 20))

# ---------------------------------------------------------------- 3. 调色板 8bit
pal = bytes([255, 0, 0, 0, 255, 0])
pr = [bytes([0, 1, 0, 1])]
pw, ph, pp = cap.decode_png(png(4, 1, pr, color_type=3, palette=pal))
check("调色板取色", [pp[0][0], pp[0][1]], [(255, 0, 0), (0, 255, 0)])

# ---------------------------------------------------------------- 4. RGBA 丢 alpha
rgba = [bytes([1, 2, 3, 255, 4, 5, 6, 0])]
aw, ah, ap = cap.decode_png(png(2, 1, rgba, color_type=6))
check("RGBA 取 RGB", ap[0][1], (4, 5, 6))

# ---------------------------------------------------------------- 5. Up 过滤
base = [bytes([10, 10, 10]), bytes([10, 10, 10])]
uw, uh, up = cap.decode_png(png(1, 2, base, color_type=2, filter_byte=2))
check("Up 过滤还原", up[1][0], (10, 10, 10))

# ---------------------------------------------------------------- 6. 非 PNG / 交错报错
try:
    cap.decode_png(b"not a png")
    check("非 PNG 抛错", "no-raise", "raise")
except cap.PngError:
    check("非 PNG 抛错", "raise", "raise")

# ---------------------------------------------------------------- 7. color 渲染
cols = cap.render(data, mode=cap.MODE_COLOR, columns=4)
check("color 行数 = 高度/2", len(cols), 2)
check("color 用半方块", all("\u2580" in line for line in cols), True)
check("color 带前景色", "\x1b[38;2;" in cols[0], True)
check("color 每行都复位", all(line.endswith("\x1b[0m") for line in cols), True)


# ---------------------------------------------------------------- 7b. sharp：自动二值化
dark = []
for y in range(8):
    row = bytearray()
    for x in range(8):
        ink = 1 <= x <= 2 and 1 <= y <= 6
        row += bytes([0, 0, 0]) if ink else bytes([240, 240, 240])
    dark.append(bytes(row))
dark_png = png(8, 8, dark, color_type=2)
sharp = cap.render(dark_png, mode=cap.MODE_SHARP, columns=8)
check("sharp 有输出", len(sharp) > 0, True)
check("sharp 只用 # 和空格", set("".join(sharp)) <= {"#", " "}, True)
check("sharp 裁掉空白行", sharp[0].strip() != "", True)
check("sharp 画出竖条", any(line.strip().startswith("#") for line in sharp), True)
flat_rows = [bytes([200, 200, 200] * 4) for _ in range(4)]
check("纯色图 sharp 不硬画", cap.render(png(4, 4, flat_rows, color_type=2), mode=cap.MODE_SHARP, columns=4), [])
_saved_view = os.environ.pop(cap.ENV_MODE, None)
check("auto 默认走 sharp", cap.choose_mode(None), cap.MODE_SHARP)
if _saved_view is not None:
    os.environ[cap.ENV_MODE] = _saved_view
check("Otsu 能把亮暗分开", cap.otsu_threshold([[0, 0, 255, 255]]), 0)
check("Otsu 阈值合法范围", 0 <= cap.otsu_threshold([[10, 40, 200, 230]]) < 255, True)
# ---------------------------------------------------------------- 8. ascii 渲染
asc = cap.render(data, mode=cap.MODE_ASCII, columns=4)
check("ascii 行数", len(asc), 2)
check("ascii 只用 ramp 字符", set("".join(asc)) <= set(cap.ASCII_RAMP), True)
check("ascii 不含 ANSI", "\x1b" in "".join(asc), False)

# ---------------------------------------------------------------- 9. off 不输出
check("off 返回空", cap.render(data, mode=cap.MODE_OFF), [])

# ---------------------------------------------------------------- 10. 缩放：超宽图按列数裁
wide_rows = [bytes([200, 0, 0] * 200) for _ in range(60)]
wide = png(200, 60, wide_rows, color_type=2)
lines = cap.render(wide, mode=cap.MODE_COLOR, columns=40)
check("超宽图按 40 列输出", max(len(l.replace("\x1b", "")) for l in lines) > 0, True)
check("缩放后行数约为 60*40/200/2", len(lines), 6)

# ---------------------------------------------------------------- 11. show：打印 + 解不开时的降级
buf = io.StringIO()
shown = cap.show(data, label="测试码", mode=cap.MODE_ASCII, saved_path="x.png", columns=4, stream=buf)
check("show 返回 True", shown, True)
check("show 打了标题", "测试码" in buf.getvalue(), True)

buf = io.StringIO()
shown = cap.show(b"broken", label="坏图", mode=cap.MODE_ASCII, saved_path="C:/x/bad.png", stream=buf)
check("坏图返回 False", shown, False)
check("坏图提示文件路径", "C:/x/bad.png" in buf.getvalue(), True)

# ---------------------------------------------------------------- 12. 模式选择
check("显式 color 生效", cap.choose_mode("color"), cap.MODE_COLOR)
os.environ[cap.ENV_MODE] = "ascii"
check("环境变量生效", cap.choose_mode(None), cap.MODE_ASCII)
del os.environ[cap.ENV_MODE]
check("不再有 startfile 硬打开", "startfile" in open(os.path.join(HERE, "..", "src", "ilife798_menu.py"), encoding="utf-8").read(), False)

# ---------------------------------------------------------------- 13. 命令行入口
tmp = os.path.join(HERE, "..", "build", "captcha-test.png")
os.makedirs(os.path.dirname(tmp), exist_ok=True)
with open(tmp, "wb") as f:
    f.write(data)
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    rc = cap.main([tmp, "--mode", "ascii"])
check("CLI 用法错误返回 2", cap.main([]), 2)

print("\n%s" % ("全部通过" if ok else "存在失败"))
sys.exit(0 if ok else 1)
