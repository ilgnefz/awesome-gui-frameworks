#!/usr/bin/env python3
"""推断图标是不是「亮色 / 暗色」的单色 logo，供前台在会隐身的主题里翻转。

纯白 logo 放进浅色主题、纯黑 logo 放进深色主题都会看不见，界面需要一个信号来
决定要不要给 <img> 加反相滤镜。这里在构建时就把结论算好写进 frameworks.json 的
`iconTone` 字段，而不是让浏览器去读 canvas 像素——隐私插件会拦掉 canvas readback，
那样功能就静默失效了。

判定规则：
  - 图标自带底色（PNG 四角不透明且同色 / SVG 有铺满画布的 rect）→ 不翻，它自己
    有前景对比，翻了反而更怪
  - 彩色图标 → 不翻
  - 剩下的灰度 logo：平均亮度 ≥ 0.5 记 light，否则记 dark
  - SVG 读不到面积，用最深的那一笔当依据
  - PNG 支持 1/2/4/8 位、调色板 / 灰度 / RGB(A)、Adam7 隔行；其它格式不判断

源文件里可以手写 `"iconTone": "light"` / `"dark"` 覆盖判断结果，写 `"none"` 关掉翻转。
"""
from __future__ import annotations

import atexit
import json
import re
import struct
import tempfile
import zlib
from pathlib import Path

COLOR_ATTR = re.compile(r'(?:fill|stroke)\s*=\s*"([^"]*)"', re.I)
HEX = re.compile(r"^#(?:[0-9a-f]{3}|[0-9a-f]{6})$", re.I)
RGB_FN = re.compile(r"^rgba?\(\s*(\d+)\s*[,\s]\s*(\d+)\s*[,\s]\s*(\d+)\s*[,)]", re.I)
NAMED = {"white": (255, 255, 255), "black": (0, 0, 0)}

TAG = re.compile(r"<(svg|rect)\b([^>]*)>", re.I)
ATTR = re.compile(r'([\w:-]+)\s*=\s*"([^"]*)"')
NUMBER = re.compile(r"-?\d+(?:\.\d+)?")

COLORFUL_SPREAD = 40     # 单色三通道差超过它就算彩色
ALPHA_FLOOR = 40         # 低于它的像素当成透明，不计入平均
OPAQUE_FLOOR = 200       # 高于它才算「实心」角落
SAMPLE_LIMIT = 160       # 大图抽样，别为了几个图标把构建拖慢


def _parse_color(text: str) -> tuple[int, int, int] | None:
    value = text.strip().lower()
    if value in NAMED:
        return NAMED[value]
    match = RGB_FN.match(value)
    if match:
        return tuple(min(255, int(n)) for n in match.groups())  # type: ignore[return-value]
    if not HEX.match(value):
        return None
    digits = value[1:]
    if len(digits) == 3:
        digits = "".join(ch * 2 for ch in digits)
    return tuple(int(digits[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def _spread(rgb: tuple[float, ...]) -> float:
    return max(rgb) - min(rgb)


def _luminance(rgb: tuple[float, ...]) -> float:
    r, g, b = rgb[0], rgb[1], rgb[2]
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255


def _number(value: str | None, fallback: float = 0.0) -> float:
    if not value:
        return fallback
    match = NUMBER.search(value)
    return float(match.group()) if match else fallback


# ---------------- SVG ----------------

def _svg_has_background(text: str) -> bool:
    """有铺满画布的 <rect> 说明 logo 自带底色，别整体反相。"""
    canvas_w = canvas_h = 0.0
    rects: list[dict[str, str]] = []
    for match in TAG.finditer(text):
        attrs = {name.lower(): value for name, value in ATTR.findall(match.group(2))}
        if match.group(1).lower() == "svg":
            canvas_w = _number(attrs.get("width"))
            canvas_h = _number(attrs.get("height"))
            viewbox = [float(n) for n in NUMBER.findall(attrs.get("viewbox", ""))]
            if (not canvas_w or not canvas_h) and len(viewbox) == 4:
                canvas_w, canvas_h = viewbox[2], viewbox[3]
        else:
            rects.append(attrs)
    for attrs in rects:
        if _number(attrs.get("x")) > 1 or _number(attrs.get("y")) > 1:
            continue
        width, height = attrs.get("width", ""), attrs.get("height", "")
        if not width or not height:
            continue
        if "%" not in width and canvas_w and _number(width) < canvas_w * 0.9:
            continue
        if "%" not in height and canvas_h and _number(height) < canvas_h * 0.9:
            continue
        if "%" in width and _number(width) < 90:
            continue
        if "%" in height and _number(height) < 90:
            continue
        return True
    return False


def _svg_tone(text: str) -> str | None:
    if _svg_has_background(text):
        return None
    colors = [c for c in (_parse_color(m.group(1)) for m in COLOR_ATTR.finditer(text)) if c]
    if not colors:
        return None
    if any(_spread(c) > COLORFUL_SPREAD for c in colors):
        return None
    # SVG 读不到每个颜色占多大面积，用最深的那一笔当依据：最深的墨在深色主题里最先消失
    darkest = min(colors, key=_luminance)
    return "dark" if _luminance(darkest) < 0.5 else "light"


# ---------------- PNG ----------------

# PNG 颜色类型 → 每像素通道数
PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
# Adam7 隔行的 7 趟：(x 起点, y 起点, x 步长, y 步长)
ADAM7 = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
         (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))
BIG_PIXELS = 400_000     # 超过这个像素数的图只解前几十行，见 _read_png
MAX_ROWS_BIG = 96        # 大图解码的行数上限（够判断明暗，别为一张 2800px 的 logo 等十秒）


def _unfilter(mode: int, line: bytearray, prev: bytearray, bpp: int) -> bytearray:
    """就地还原一行。滤波只依赖左邻和上一行，必须逐字节算——这是热点，内联最快的那套写法。"""
    n = len(line)
    if mode == 1:
        for i in range(bpp, n):
            line[i] = (line[i] + line[i - bpp]) & 0xFF
    elif mode == 2:
        for i in range(n):
            line[i] = (line[i] + prev[i]) & 0xFF
    elif mode == 3:
        for i in range(n):
            left = line[i - bpp] if i >= bpp else 0
            line[i] = (line[i] + ((left + prev[i]) >> 1)) & 0xFF
    elif mode == 4:
        for i in range(n):
            a = line[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            p = a + b - c
            pa = p - a if p > a else a - p
            pb = p - b if p > b else b - p
            pc = p - c if p > c else c - p
            line[i] = (line[i] + (a if pa <= pb and pa <= pc else (b if pb <= pc else c))) & 0xFF
    return line


def _channel(line: bytearray, col: int, chan: int, channels: int, depth: int) -> int:
    """取第 col 个像素的第 chan 个通道，按位深对齐到 0-255。"""
    shift = (col * channels + chan) * depth
    by, off = divmod(shift, 8)
    if by >= len(line):
        return 0
    if depth == 8:
        return line[by]
    take = min(depth, 8 - off)
    value = (line[by] >> off) & ((1 << take) - 1)
    if take < depth and by + 1 < len(line):
        value = (value << (depth - take)) | (line[by + 1] >> (8 - (depth - take)))
    return value * (255 // ((1 << depth) - 1))


def _pixel(line: bytearray, col: int, channels: int, depth: int, kind: int,
           palette: list, trns: bytes):
    """解一个像素，返回 ((r,g,b), alpha)。"""
    if kind == 3:                                   # 调色板
        by, off = divmod(col * depth, 8)
        index = ((line[by] >> (8 - off - depth)) & ((1 << depth) - 1)) if by < len(line) else 0
        rgb = palette[index] if index < len(palette) else (0, 0, 0)
        alpha = trns[index] if index < len(trns) else 255
        return rgb, alpha
    if kind == 0:                                   # 灰度
        grey = _channel(line, col, 0, channels, depth)
        return (grey, grey, grey), 255
    if kind == 2:                                   # RGB
        return tuple(_channel(line, col, c, channels, depth) for c in range(3)), 255
    if kind == 4:                                   # 灰度 + 透明
        grey = _channel(line, col, 0, channels, depth)
        return (grey, grey, grey), _channel(line, col, 1, channels, depth)
    return (tuple(_channel(line, col, c, channels, depth) for c in range(3)),
            _channel(line, col, 3, channels, depth))  # RGBA


def _read_png(data: bytes):
    """返回 (宽, 高, 抽样点 {(x,y): ((r,g,b), a)}, 已解码行数)。

    只看抽样点而不是整张图：capacitor.png 是 2800×840（235 万像素），逐像素建
    dict 会把一次构建拖到十几秒，建站时看着像卡死了。判断明暗有张缩略图就够。
    支持 1/2/4/8 位、调色板 / 灰度 / RGB(A) 与 Adam7 隔行。
    """
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    pos, idat, palette, trns = 8, b"", [], b""
    width = height = depth = kind = interlace = None
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        name = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + length]
        if name == b"IHDR":
            width, height, depth, kind, _comp, _filter, interlace = struct.unpack(">IIBBBBB", chunk[:13])
        elif name == b"PLTE":
            palette = [tuple(chunk[i:i + 3]) for i in range(0, len(chunk) - 2, 3)]
        elif name == b"tRNS":
            trns = chunk
        elif name == b"IDAT":
            idat += chunk
        elif name == b"IEND":
            break
        pos += 12 + length
    if not width or not height or interlace not in (0, 1):
        return None
    channels = PNG_CHANNELS.get(kind)
    if not channels or depth not in (1, 2, 4, 8):
        return None
    if kind == 3 and not palette:
        return None
    raw = zlib.decompress(idat)

    x_step = max(1, width // SAMPLE_LIMIT)
    want_x = set(range(0, width, x_step))
    want_x.update((0, width - 1))                    # 四角要用来判断「自带底色」
    pixels: dict[tuple[int, int], tuple[tuple[int, int, int], int]] = {}
    cursor = 0
    rows_done = 0
    if interlace:
        passes, row_limit = ADAM7, height
    else:
        passes = ((0, 0, 1, 1),)
        row_limit = height if width * height <= BIG_PIXELS else min(height, MAX_ROWS_BIG)

    for x0, y0, dx, dy in passes:
        pw = (width - x0 + dx - 1) // dx if width > x0 else 0
        ph = (height - y0 + dy - 1) // dy if height > y0 else 0
        if pw <= 0 or ph <= 0:
            continue
        stride = (pw * channels * depth + 7) // 8
        bpp = max(1, (channels * depth + 7) // 8)
        prev = bytearray(stride)
        for row in range(ph):
            y = y0 + row * dy
            if y >= row_limit:                       # 大图看到这里就够了
                break
            mode = raw[cursor]
            cursor += 1
            line = bytearray(raw[cursor:cursor + stride])
            cursor += stride
            if len(line) < stride:
                return None
            line = _unfilter(mode, line, prev, bpp)
            prev = line
            rows_done = max(rows_done, y + 1)
            for col in range(pw):
                x = x0 + col * dx
                if x in want_x:
                    pixels[(x, y)] = _pixel(line, col, channels, depth, kind, palette, trns)
    if not pixels:
        return None
    return width, height, pixels, rows_done


def _png_tone(data: bytes) -> str | None:
    parsed = _read_png(data)
    if not parsed:
        return None
    width, height, pixels, rows_done = parsed
    bottom = max(0, rows_done - 1)

    def pixel(x: int, y: int):
        return pixels.get((x, y), ((0, 0, 0), 0))

    corners = [pixel(0, 0), pixel(width - 1, 0), pixel(0, bottom), pixel(width - 1, bottom)]
    if all(alpha >= OPAQUE_FLOOR for _rgb, alpha in corners):
        first = corners[0][0]
        same_bg = all(_spread(tuple(c - f for c, f in zip(rgb, first))) <= 24 for rgb, _a in corners[1:])
        # 彩色实心底：图形本身有对比，不翻。灰度实心底（黑/白/灰）仍按亮度判断，
        # 否则黑底图标会在深色主题、白底图标会在浅色主题里融进背景。
        if same_bg and _spread(first) > COLORFUL_SPREAD:
            return None

    total = [0.0, 0.0, 0.0]
    count = 0
    for rgb, alpha in pixels.values():               # 已经抽样过，直接遍历
        if alpha < ALPHA_FLOOR:
            continue
        if _spread(rgb) > COLORFUL_SPREAD:
            return None
        total[0] += rgb[0]; total[1] += rgb[1]; total[2] += rgb[2]
        count += 1
    if not count:
        return None
    average = tuple(value / count for value in total)
    return "light" if _luminance(average) >= 0.5 else "dark"


# ---------------- 入口 ----------------

# 图标不常改，按「文件名 + 大小 + 纳秒 mtime」缓存结论到临时目录：一次算完，
# 以后改 JSON 触发的重建不必再把几十个 PNG 重新解一遍。
_CACHE_NAME = "awesome-gui-icon-tone.json"
_cache: dict[str, str | None] | None = None
_cache_dirty = False


def _cache_file() -> Path:
    return Path(tempfile.gettempdir()) / _CACHE_NAME


def _load_cache() -> dict[str, str | None]:
    global _cache
    if _cache is None:
        try:
            loaded = json.loads(_cache_file().read_text(encoding="utf-8"))
            _cache = loaded if isinstance(loaded, dict) else {}
        except (OSError, ValueError):
            _cache = {}
    return _cache


def _save_cache() -> None:
    global _cache_dirty
    if not _cache_dirty or _cache is None:
        return
    try:
        _cache_file().write_text(json.dumps(_cache, ensure_ascii=False), encoding="utf-8")
        _cache_dirty = False
    except OSError:
        pass


atexit.register(_save_cache)


def find_icon(icon_dir: Path, name: str) -> Path | None:
    """在图标目录里大小写不敏感地找文件，返回磁盘上的真实文件。"""
    if not icon_dir.is_dir():
        return None
    target = name.casefold()
    for path in icon_dir.iterdir():
        if path.is_file() and path.name.casefold() == target:
            return path
    return None


def _detect(path: Path) -> str | None:
    try:
        suffix = path.suffix.lower()
        if suffix == ".svg":
            return _svg_tone(path.read_text(encoding="utf-8", errors="ignore"))
        if suffix == ".png":
            return _png_tone(path.read_bytes())
    except (OSError, ValueError, zlib.error, struct.error, IndexError):
        return None
    return None


def tone_for(path: Path) -> str | None:
    """读图标文件判断亮 / 暗；判断不了就返回 None（保持原样）。"""
    global _cache_dirty
    try:
        stat = path.stat()
    except OSError:
        return None
    key = f"{path.name}|{stat.st_size}|{stat.st_mtime_ns}"
    cache = _load_cache()
    if key in cache:
        return cache[key]
    tone = _detect(path)
    cache[key] = tone
    _cache_dirty = True
    return tone
