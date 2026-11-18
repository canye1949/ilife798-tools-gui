# -*- coding: utf-8 -*-
"""图形验证码直接在终端里显示 —— 不再弹图片查看器。

服务端返回的是 PNG，这里用纯标准库（zlib + struct）自己解出来，按「上半个方块」
两种颜色拼一个字符（▀ 的前景=上半像素、背景=下半像素），一个字符格等于 2 个像素，
所以 120×44 的验证码只占 120 列 × 22 行，控制台里看得清，也不用切窗口。

三种渲染模式：

    color   ANSI 真彩色半方块（默认，字符颜色和原图一致，抗噪点最好）
    ascii   灰度字符画（不支持 ANSI 的终端 / 重定向到文件时自动降级）
    off     只保存图片不显示

选择顺序：命令行 > 环境变量 ILIFE798_CAPTCHA_VIEW > 自动判断（tty 且有 ANSI 用 color）。
"""

from __future__ import annotations

import os
import shutil
import struct
import sys
import zlib
from typing import List, Optional, Sequence, Tuple

MODE_AUTO = "auto"
MODE_COLOR = "color"
MODE_ASCII = "ascii"
MODE_SHARP = "sharp"
MODE_OFF = "off"
MODE_FILE = "file"

ENV_MODE = "ILIFE798_CAPTCHA_VIEW"
ENV_WIDTH = "ILIFE798_CAPTCHA_WIDTH"

ASCII_RAMP = " .:-=+*#%@"


class PngError(Exception):
    """PNG 解不开（不是 PNG、交错、位深不支持…）。"""


# ---------------------------------------------------------------- PNG 解码


def _chunks(data: bytes):
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise PngError("不是 PNG 数据")
    pos = 8
    total = len(data)
    while pos + 8 <= total:
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        kind = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + length]
        yield kind, body
        pos += 12 + length


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def decode_png(data: bytes) -> Tuple[int, int, List[List[Tuple[int, int, int]]]]:
    """只支持非交错、位深 8（调色板允许 1/2/4/8）的常见 PNG，够验证码用了。"""
    header = None
    palette: List[Tuple[int, int, int]] = []
    idat = bytearray()
    trns: Optional[bytes] = None
    for kind, body in _chunks(data):
        if kind == b"IHDR":
            header = struct.unpack(">IIBBBBB", body[:13])
        elif kind == b"PLTE":
            palette = [tuple(body[i:i + 3]) for i in range(0, len(body) - 2, 3)]
        elif kind == b"tRNS":
            trns = body
        elif kind == b"IDAT":
            idat.extend(body)
        elif kind == b"IEND":
            break
    if header is None:
        raise PngError("缺少 IHDR")
    width, height, depth, color_type, compression, filter_type, interlace = header
    if interlace:
        raise PngError("不支持交错 PNG")
    if compression != 0 or filter_type != 0:
        raise PngError("压缩/过滤方法不认识")
    if color_type == 3:
        if depth not in (1, 2, 4, 8):
            raise PngError("调色板位深 %d 不支持" % depth)
        channels = 1
    else:
        if depth != 8:
            raise PngError("位深 %d 只支持 8" % depth)
        channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(color_type)
        if channels is None:
            raise PngError("颜色类型 %d 不支持" % color_type)

    raw = zlib.decompress(bytes(idat))
    if color_type == 3:
        stride = (width * depth + 7) // 8
        bpp = 1
    else:
        stride = width * channels
        bpp = channels
    expected = (stride + 1) * height
    if len(raw) < expected:
        raise PngError("像素数据不完整")

    prev = bytearray(stride)
    rows_bytes: List[bytearray] = []
    pos = 0
    for _ in range(height):
        filter_byte = raw[pos]
        pos += 1
        line = bytearray(raw[pos:pos + stride])
        pos += stride
        if filter_byte == 1:
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 0xFF
        elif filter_byte == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif filter_byte == 3:
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif filter_byte == 4:
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                upleft = prev[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + _paeth(left, prev[i], upleft)) & 0xFF
        elif filter_byte != 0:
            raise PngError("过滤类型 %d 不认识" % filter_byte)
        rows_bytes.append(line)
        prev = line

    rows: List[List[Tuple[int, int, int]]] = []
    for line in rows_bytes:
        row: List[Tuple[int, int, int]] = []
        if color_type == 3:
            mask = (1 << depth) - 1
            per_byte = 8 // depth
            for x in range(width):
                byte = line[x // per_byte]
                shift = 8 - depth * (x % per_byte + 1)
                index = (byte >> shift) & mask
                if 0 <= index < len(palette):
                    row.append(palette[index])
                else:
                    row.append((0, 0, 0))
        elif color_type == 0:
            row = [(v, v, v) for v in line]
        elif color_type == 2:
            row = [(line[i], line[i + 1], line[i + 2]) for i in range(0, len(line), 3)]
        elif color_type == 4:
            row = [(line[i], line[i], line[i]) for i in range(0, len(line), 2)]
        else:
            row = [(line[i], line[i + 1], line[i + 2]) for i in range(0, len(line), 4)]
        rows.append(row)
    return width, height, rows


# ---------------------------------------------------------------- 缩放 / 渲染


def _terminal_width(default: int = 100) -> int:
    try:
        return max(20, shutil.get_terminal_size((default, 30)).columns)
    except Exception:
        return default


def _box_scale(rows: Sequence[Sequence[Tuple[int, int, int]]], out_w: int, out_h: int) -> List[List[Tuple[int, int, int]]]:
    """按面积平均缩小：验证码的字是粗笔画，平均后比最近邻干净。"""
    src_h = len(rows)
    src_w = len(rows[0]) if rows else 0
    if src_w == 0 or src_h == 0:
        return []
    result: List[List[Tuple[int, int, int]]] = []
    for ty in range(out_h):
        y0 = ty * src_h // out_h
        y1 = max(y0 + 1, (ty + 1) * src_h // out_h)
        line: List[Tuple[int, int, int]] = []
        for tx in range(out_w):
            x0 = tx * src_w // out_w
            x1 = max(x0 + 1, (tx + 1) * src_w // out_w)
            r = g = b = 0
            count = 0
            for y in range(y0, min(y1, src_h)):
                row = rows[y]
                for x in range(x0, min(x1, src_w)):
                    pr, pg, pb = row[x]
                    r += pr
                    g += pg
                    b += pb
                    count += 1
            if count:
                line.append((r // count, g // count, b // count))
            else:
                line.append((0, 0, 0))
        result.append(line)
    return result


def render_color(width: int, height: int, rows: List[List[Tuple[int, int, int]]], columns: int) -> List[str]:
    """每格两像素：▀ 前景是上半个像素，背景是下半个像素。"""
    if not rows:
        return []
    out_w = max(1, min(width, columns))
    out_h = max(2, int(round(height * out_w / max(1, width))))
    if out_h % 2:
        out_h += 1
    scaled = _box_scale(rows, out_w, out_h)
    lines: List[str] = []
    for y in range(0, len(scaled) - 1, 2):
        top, bottom = scaled[y], scaled[y + 1]
        parts: List[str] = []
        for x in range(out_w):
            tr, tg, tb = top[x]
            br, bg, bb = bottom[x]
            parts.append("\x1b[38;2;%d;%d;%dm\x1b[48;2;%d;%d;%dm\u2580" % (tr, tg, tb, br, bg, bb))
        lines.append("".join(parts) + "\x1b[0m")
    return lines


def render_ascii(width: int, height: int, rows: List[List[Tuple[int, int, int]]], columns: int) -> List[str]:
    """灰度字符画：先在缩小时取亮度，再映射到 ASCII_RAMP。"""
    if not rows:
        return []
    out_w = max(1, min(width, columns))
    out_h = max(1, int(round(height * out_w / max(1, width) * 0.5)))
    scaled = _box_scale(rows, out_w, out_h)
    top = max(1, len(ASCII_RAMP) - 1)
    lines: List[str] = []
    for row in scaled:
        chars: List[str] = []
        for r, g, b in row:
            lum = (r * 299 + g * 587 + b * 114) // 1000
            chars.append(ASCII_RAMP[min(top, lum * top // 255)])
        lines.append("".join(chars))
    return lines


def _luma(rows: Sequence[Sequence[Tuple[int, int, int]]]) -> List[List[int]]:
    return [[(r * 299 + g * 587 + b * 114) // 1000 for (r, g, b) in row] for row in rows]


def _blur3(img: List[List[int]]) -> List[List[int]]:
    """3×3 均值模糊：验证码有干扰线，模糊一下笔画会连成整块。"""
    height = len(img)
    width = len(img[0]) if img else 0
    if not height or not width:
        return img
    out: List[List[int]] = []
    for y in range(height):
        line: List[int] = []
        for x in range(width):
            acc = 0
            count = 0
            for dy in (-1, 0, 1):
                yy = y + dy
                if yy < 0 or yy >= height:
                    continue
                ref = img[yy]
                for dx in (-1, 0, 1):
                    xx = x + dx
                    if 0 <= xx < width:
                        acc += ref[xx]
                        count += 1
            line.append(acc // count if count else 0)
        out.append(line)
    return out


def otsu_threshold(img: List[List[int]]) -> int:
    """Otsu 自动二值化阈值：验证码底色和笔画对比很大，这个比固定阈值稳。"""
    hist = [0] * 256
    total = 0
    for row in img:
        for value in row:
            hist[value] += 1
            total += 1
    if total == 0:
        return 128
    sum_all = sum(i * hist[i] for i in range(256))
    sum_b = 0.0
    weight_b = 0
    best = 0.0
    best_thr = 128
    for thr in range(256):
        weight_b += hist[thr]
        if weight_b == 0:
            continue
        weight_f = total - weight_b
        if weight_f == 0:
            break
        sum_b += thr * hist[thr]
        mean_b = sum_b / weight_b
        mean_f = (sum_all - sum_b) / weight_f
        between = weight_b * weight_f * (mean_b - mean_f) ** 2
        if between > best:
            best = between
            best_thr = thr
    return best_thr


def render_sharp(width: int, height: int, rows: List[List[Tuple[int, int, int]]], columns: int) -> List[str]:
    """1 像素 1 字符的硬二值化：笔画最清楚，宽端子首选。"""
    if not rows:
        return []
    if width <= columns:
        img = _luma(rows)
    else:
        out_w = max(1, columns)
        out_h = max(1, int(round(height * out_w / width)))
        scaled = _box_scale(rows, out_w, out_h)
        img = _luma(scaled)
    img = _blur3(img)
    values = [v for row in img for v in row]
    low, high = min(values), max(values)
    if high - low < 12:
        return []
    thr = otsu_threshold(img)
    thr = max(low + (high - low) // 6, min(thr, low + (high - low) * 3 // 4))
    lines: List[str] = []
    for row in img:
        lines.append("".join("#" if v < thr else " " for v in row).rstrip())
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    return lines


def supports_color(stream=None) -> bool:
    stream = stream or sys.stdout
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("ILIFE798_CAPTCHA_FORCE_ANSI") == "1":
        return True
    try:
        if not stream.isatty():
            return False
    except Exception:
        return False
    if os.name == "nt":
        return bool(os.environ.get("WT_SESSION") or os.environ.get("ANSICON")
                    or os.environ.get("ConEmuANSI") == "ON" or os.environ.get("TERM_PROGRAM")
                    or os.environ.get("PYTHONIOENCODING", "").lower().startswith("utf"))
    return True


def choose_mode(requested: Optional[str] = None) -> str:
    """auto 时按终端能力选；显式给的模式一律照办。"""
    mode = (requested or os.environ.get(ENV_MODE) or MODE_AUTO).strip().lower()
    if mode in (MODE_COLOR, MODE_ASCII, MODE_SHARP, MODE_OFF, MODE_FILE):
        return mode
    return MODE_SHARP


def render(
    data: bytes,
    mode: Optional[str] = None,
    columns: Optional[int] = None,
) -> List[str]:
    """把 PNG 字节渲染成要打印的行；mode=off 返回空列表。"""
    resolved = choose_mode(mode)
    if resolved == MODE_OFF:
        return []
    width, height, rows = decode_png(data)
    if columns is None:
        raw = os.environ.get(ENV_WIDTH, "").strip()
        if raw.isdigit():
            columns = int(raw)
        else:
            columns = max(20, _terminal_width() - 4)
    if resolved == MODE_SHARP:
        return render_sharp(width, height, rows, columns)
    if resolved == MODE_ASCII:
        return render_ascii(width, height, rows, columns)
    return render_color(width, height, rows, columns)


def show(
    data: bytes,
    label: str = "图形验证码",
    mode: Optional[str] = None,
    saved_path: str = "",
    columns: Optional[int] = None,
    stream=None,
) -> bool:
    """打印到终端；解不开就说明原因并让人去看文件。返回是否真的画出来了。"""
    target = stream or sys.stdout
    try:
        lines = render(data, mode=mode, columns=columns)
    except PngError as exc:
        print("（验证码没法在终端显示：%s）" % exc, file=target)
        if saved_path:
            print("  图片在：%s" % saved_path, file=target)
        return False
    except Exception as exc:
        print("（验证码渲染失败：%s）" % exc, file=target)
        if saved_path:
            print("  图片在：%s" % saved_path, file=target)
        return False
    if not lines:
        return False
    print("%s（%d 行，直接看下面这块）" % (label, len(lines)), file=target)
    for line in lines:
        print(line, file=target)
    return True


def open_with_viewer(path: str) -> bool:
    """MODE_FILE 时用系统图片查看器打开（老行为，想开就开）。"""
    try:
        if os.name == "nt":
            os.startfile(path)  # type: ignore[attr-defined]
            return True
        import subprocess
        opener = "open" if sys.platform == "darwin" else "xdg-open"
        subprocess.Popen([opener, path])
        return True
    except Exception:
        return False


def display(
    data: bytes,
    saved_path: str = "",
    label: str = "图形验证码",
    mode: Optional[str] = None,
    columns: Optional[int] = None,
    stream=None,
) -> str:
    """唯一的对外入口：控制台画出来，或者（mode=file）交给系统查看器。

    返回实际用的模式，调用方不需要关心降级细节。
    """
    target = stream or sys.stdout
    resolved = choose_mode(mode)
    if resolved == MODE_FILE:
        if saved_path and open_with_viewer(saved_path):
            print("（已用系统图片查看器打开 %s；不想再弹窗就设 ILIFE798_CAPTCHA_VIEW=color）" % saved_path,
                  file=target)
            return MODE_FILE
        print("（打不开图片查看器，改在终端显示）", file=target)
        resolved = MODE_COLOR if supports_color() else MODE_ASCII
    if resolved == MODE_OFF:
        if saved_path:
            print("（验证码图片：%s）" % saved_path, file=target)
        return MODE_OFF
    if not show(data, label=label, mode=resolved, saved_path=saved_path, columns=columns, stream=target):
        if saved_path:
            print("（终端画不出来，图片在：%s）" % saved_path, file=target)
    return resolved


def main(argv: Optional[List[str]] = None) -> int:
    """独立跑：python ilife798_captcha.py some.png [--mode ascii]"""
    args = list(sys.argv[1:] if argv is None else argv)
    mode: Optional[str] = None
    path = ""
    index = 0
    while index < len(args):
        item = args[index]
        if item == "--mode" and index + 1 < len(args):
            mode = args[index + 1]
            index += 2
            continue
        if item in ("-h", "--help"):
            print("用法：python ilife798_captcha.py <png> [--mode color|ascii|off]")
            return 0
        path = item
        index += 1
    if not path:
        print("用法：python ilife798_captcha.py <png> [--mode color|ascii|off]")
        return 2
    with open(path, "rb") as handle:
        data = handle.read()
    ok = show(data, label="验证码", mode=mode, saved_path=path)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
