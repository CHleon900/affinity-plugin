# -*- coding: utf-8 -*-
"""ASCII 矢量生成器（affinity-plugin 自有插件 ascii.studio）。

移植并改造自 @电波苏打 的 ASCII 生成器 v1.00：
- 保留发行版 5 种模式（字符化 / 点阵织纹 / 浮点 / 字符线描 / 线框）与 4 种配色；
- 去掉拼豆/拼豆图纸、Dialog 弹窗与 260 色卡；
- 模式 0/5 的字形恢复原版 Menlo 转曲管线：Python 只算网格与颜色并出平滑字形预览，
  Affinity daemon 用 StoryBuilder + createConvertToCurves 生成真实字符轮廓、按墨迹面积挑字；
- 模式 1/4/6 仍由 Python 输出归一化矢量形状供 daemon 建可编辑节点。
"""
import base64
import io
import math
import os
import numpy as np
from PIL import Image, ImageDraw, ImageFont

FILTERS = [("0", "字符化"), ("1", "点阵织纹"), ("4", "浮点"), ("5", "字符线描"), ("6", "线框")]
STYLES = ["原色透明底", "黑白透明底", "原色深底", "黑白深底"]
BAYER = [0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5]
# 8x8 位图字形：每行 8 位，纯矢量行段合并拼装，不依赖系统字体。
# 43 个常用 ASCII 字符覆盖 4..44 共 25 级墨量，比原 5x7 的 9 级细密得多。
FONT = {
    ".": ["00000000", "00000000", "00000000", "00000000", "00000000", "00110000", "00110000", "00000000"],
    "`": ["01100000", "00110000", "00000000", "00000000", "00000000", "00000000", "00000000", "00000000"],
    ",": ["00000000", "00000000", "00000000", "00000000", "00110000", "00110000", "01100000", "00000000"],
    "'": ["01100000", "01100000", "01100000", "00000000", "00000000", "00000000", "00000000", "00000000"],
    ":": ["00000000", "01100000", "01100000", "00000000", "01100000", "01100000", "00000000", "00000000"],
    ";": ["00000000", "01100000", "01100000", "00000000", "01100000", "01100000", "01100000", "00000000"],
    "-": ["00000000", "00000000", "00000000", "01111000", "00000000", "00000000", "00000000", "00000000"],
    "_": ["00000000", "00000000", "00000000", "00000000", "00000000", "00000000", "00000000", "11111111"],
    "~": ["00000000", "00000000", "01100110", "10011001", "00000000", "00000000", "00000000", "00000000"],
    "^": ["00011000", "00100100", "01000010", "00000000", "00000000", "00000000", "00000000", "00000000"],
    "!": ["00110000", "00110000", "00110000", "00110000", "00110000", "00000000", "00110000", "00000000"],
    "|": ["00011000", "00011000", "00011000", "00011000", "00011000", "00011000", "00011000", "00011000"],
    "/": ["00000001", "00000011", "00000110", "00001100", "00011000", "00110000", "01100000", "10000000"],
    "\\": ["10000000", "01100000", "00110000", "00011000", "00001100", "00000110", "00000011", "00000001"],
    "(": ["00001100", "00011000", "00110000", "00110000", "00110000", "00011000", "00001100", "00000000"],
    ")": ["00110000", "00011000", "00001100", "00001100", "00001100", "00011000", "00110000", "00000000"],
    "+": ["00000000", "00011000", "00011000", "11111111", "00011000", "00011000", "00000000", "00000000"],
    "=": ["00000000", "00000000", "11111111", "00000000", "11111111", "00000000", "00000000", "00000000"],
    "*": ["00000000", "10011001", "01111110", "00111100", "01111110", "10011001", "00000000", "00000000"],
    "i": ["00110000", "00000000", "01110000", "00110000", "00110000", "00110000", "01111000", "00000000"],
    "t": ["00011000", "00011000", "11111111", "00011000", "00011000", "00011000", "00001110", "00000000"],
    "r": ["00000000", "01111100", "11000110", "11000000", "11000000", "11000000", "11000000", "00000000"],
    "c": ["00000000", "01111100", "11000000", "11000000", "11000000", "11000000", "01111100", "00000000"],
    "7": ["11111111", "00000110", "00001100", "00011000", "00110000", "00110000", "00110000", "00000000"],
    "v": ["00000000", "11000011", "11000011", "11000011", "01100110", "01100110", "00111100", "00000000"],
    "x": ["00000000", "11000011", "01100110", "00111100", "00111100", "01100110", "11000011", "00000000"],
    "z": ["00000000", "11111111", "00000110", "00001100", "00011000", "00110000", "11111111", "00000000"],
    "s": ["00000000", "01111100", "11000000", "11000000", "01111100", "00000011", "11111100", "00000000"],
    "%": ["11000011", "11100110", "00011100", "00111000", "01110000", "11001110", "11000011", "00000000"],
    "n": ["00000000", "01111100", "11000011", "11000011", "11000011", "11000011", "11000011", "00000000"],
    "u": ["00000000", "11000011", "11000011", "11000011", "11000011", "11000011", "01111110", "00000000"],
    "&": ["01110000", "11001000", "11001000", "01110000", "11010110", "11001100", "01111011", "00000000"],
    "3": ["01111100", "11000011", "00000011", "00011110", "00000011", "00000011", "11000011", "01111100"],
    "o": ["00000000", "01111110", "11000011", "11000011", "11000011", "11000011", "01111110", "00000000"],
    "e": ["00000000", "01111110", "11000011", "11111111", "11000000", "11000000", "01111110", "00000000"],
    "a": ["00000000", "01111100", "00000011", "01111111", "11000011", "11000011", "01111111", "00000000"],
    "$": ["00110000", "01111110", "11011000", "01111110", "00011011", "11111100", "00110000", "00000000"],
    "B": ["11111100", "11000110", "11000110", "11111100", "11000110", "11000110", "11000110", "11111100"],
    "8": ["01111110", "11000011", "11000011", "01111110", "11000011", "11000011", "11000011", "01111110"],
    "@": ["01111110", "11000011", "11011110", "11010111", "11011110", "11000000", "01111110", "00011000"],
    "#": ["00110011", "00110011", "11111111", "00110011", "00110011", "11111111", "00110011", "00110011"],
    "M": ["11000011", "11100111", "11111111", "11111111", "11011011", "11000011", "11000011", "11000011"],
    "W": ["11000011", "11000011", "11000011", "11011011", "11111111", "11111111", "11100111", "11000011"],
}
CHAR_RAMP = [".", "`", ",", "'", ":", ";", "!", "/", "i", "|", "r", "c", "7", "t", "s", "%",
             "*", "n", "u", "&", "3", "o", "a", "$", "B", "8", "@", "#", "M", "W"]
CONTOUR_CHARS = ["_", "-", "\\", "|", "/", ".", ":", "(", ")"]
# 原版 Menlo 转曲字形表：mode 0 按真实墨迹面积排序，mode 5 按方向选字
ORIG_CHARS_0 = [".", ":", "/", "(", ")", "+", "%", "#", "@"]
ORIG_CHARS_5 = [".", ":", "-", "_", "|", "/", "\\", "(", ")"]
# 与字形 ink 覆盖率对应（8x8 点阵实心像素数），按密度升序挑字
RAMP_BY_AREA = sorted(set(CHAR_RAMP), key=lambda c: (sum(row.count("1") for row in FONT[c]), c))
FONT_AREA = {c: sum(row.count("1") for row in FONT[c]) for c in set(CHAR_RAMP) | set(CONTOUR_CHARS)}

META = {
    "id": "ascii.studio",
    "name": "ASCII 矢量生成器",
    "filters": [{"id": int(i), "name": n} for i, n in FILTERS],
    "styles": STYLES,
    "params": [
        {"key": "filter", "label": "模式", "type": "select", "def": 0,
         "items": [{"v": int(i), "t": n} for i, n in FILTERS]},
        {"key": "style", "label": "配色", "type": "select", "def": 0,
         "items": [{"v": i, "t": n} for i, n in enumerate(STYLES)]},
        {"key": "cols", "label": "网格列数", "type": "range", "def": 88, "min": 16, "max": 160, "step": 1},
        {"key": "contrast", "label": "对比度 %", "type": "range", "def": 100, "min": 25, "max": 200, "step": 1},
        {"key": "floatThreshold", "label": "浮点阈值 %", "type": "range", "def": 28, "min": 0, "max": 90, "step": 1},
        {"key": "lineThreshold", "label": "轮廓阈值 %", "type": "range", "def": 8, "min": 1, "max": 90, "step": 1},
        {"key": "regionLevels", "label": "轮廓层数", "type": "range", "def": 4, "min": 2, "max": 8, "step": 1},
        {"key": "wireColor", "label": "线框配色", "type": "select", "def": 0,
         "items": [{"v": 0, "t": "黑色"}, {"v": 1, "t": "白色"}]},
    ],
    "font": FONT,
}


def _cfg(raw):
    c = dict(raw or {})
    out = {"filter": int(c.get("filter", 0)), "style": int(c.get("style", 0)),
           "cols": int(c.get("cols", 88)), "contrast": int(c.get("contrast", 100)),
           "floatThreshold": int(c.get("floatThreshold", 28)),
            "lineThreshold": int(c.get("lineThreshold", 8)),
            "regionLevels": int(c.get("regionLevels", 4)),
            "wireColor": int(c.get("wireColor", 0)),
            "glyphSource": str(c.get("glyphSource", "affinity"))}
    valid = {0, 1, 4, 5, 6}
    if out["filter"] not in valid:
        raise ValueError("不支持的模式: %s" % out["filter"])
    out["style"] = max(0, min(3, out["style"]))
    out["cols"] = max(16, min(160, out["cols"]))
    out["contrast"] = max(25, min(200, out["contrast"]))
    out["floatThreshold"] = max(0, min(90, out["floatThreshold"]))
    out["lineThreshold"] = max(1, min(90, out["lineThreshold"]))
    out["regionLevels"] = max(2, min(8, out["regionLevels"]))
    out["wireColor"] = 0 if out["wireColor"] == 0 else 1
    if out["glyphSource"] not in ("affinity", "bitmap"):
        out["glyphSource"] = "affinity"
    return out


def _cell_stats(arr, cols, rows):
    """按格求 alpha 加权平均 RGB 与亮度；返回 cells(list)、luminances、lo/hi。"""
    h, w, _ = arr.shape
    R = arr[:, :, 0].astype(np.float64)
    G = arr[:, :, 1].astype(np.float64)
    B = arr[:, :, 2].astype(np.float64)
    A = arr[:, :, 3].astype(np.float64)
    pR, pG, pB = R * A, G * A, B * A
    xs = np.floor(np.arange(cols + 1) * w / cols).astype(int)
    ys = np.floor(np.arange(rows + 1) * h / rows).astype(int)
    xs[1:] = np.maximum(xs[1:], xs[:-1] + 1)
    ys[1:] = np.maximum(ys[1:], ys[:-1] + 1)
    xs[-1] = min(xs[-1], w); ys[-1] = min(ys[-1], h)
    cells = []
    for row in range(rows):
        y0, y1 = ys[row], ys[row + 1]
        for col in range(cols):
            x0, x1 = xs[col], xs[col + 1]
            count = (x1 - x0) * (y1 - y0)
            a = A[y0:y1, x0:x1].sum()
            if a / max(1, count) < 32:
                continue
            cells.append({"row": row, "col": col,
                          "r": pR[y0:y1, x0:x1].sum() / a,
                          "g": pG[y0:y1, x0:x1].sum() / a,
                          "b": pB[y0:y1, x0:x1].sum() / a,
                          "l": (0.2126 * pR[y0:y1, x0:x1].sum()
                                + 0.7152 * pG[y0:y1, x0:x1].sum()
                                + 0.0722 * pB[y0:y1, x0:x1].sum()) / (a * 255)})
    if not cells:
        return [], 0.0, 1.0
    lum = sorted(c["l"] for c in cells)
    lo, hi = lum[int(len(lum) * 0.02)], lum[int(len(lum) * 0.98)]
    if hi - lo < 0.05:
        lo, hi = 0.0, 1.0
    return cells, lo, hi


def _glyph_rings(ch, x, y, w, h):
    """8x8 字形逐行合并连续亮段为归一化矩形；x,y,w,h 是格子的归一化外接框。"""
    rows = FONT.get(ch, FONT["."])
    sx, sy = w / 8.0, h / 8.0
    rings = []
    for r, line in enumerate(rows):
        c = 0
        while c < len(line):
            if line[c] != "1":
                c += 1
                continue
            start = c
            while c < len(line) and line[c] == "1":
                c += 1
            x0, y0 = x + start * sx, y + r * sy
            x1 = x + c * sx
            rings.append([[x0, y0], [x1, y0], [x1, y0 + sy], [x0, y0 + sy]])
    return rings

def _circle_ring(cx, cy, radius, n=16):
    return [[cx + radius * math.cos(2 * math.pi * i / n),
             cy + radius * math.sin(2 * math.pi * i / n)] for i in range(n)]


def _weave_rings(idx, x, y, w, h):
    """点阵织纹的 8 级 tiles：留白/微方/方点/交织1-5/实心（归一化多边形）。"""
    if idx == 0:
        return []
    if idx in (1, 2, 7):
        side = {1: 0.16, 2: 0.28, 7: 1.0}[idx]
        x0 = x + (1 - side) * w / 2; y0 = y + (1 - side) * h / 2
        return [[[x0, y0], [x0 + side * w, y0],
                 [x0 + side * w, y0 + side * h], [x0, y0 + side * h]]]
    t = {3: 0.05, 4: 0.10, 5: 0.17, 6: 0.27}[idx]
    pts = [[0, 0], [t, 0], [.5, .5 - t], [1 - t, 0], [1, 0], [1, t],
           [.5 + t, .5], [1, 1 - t], [1, 1], [1 - t, 1], [.5, .5 + t],
           [t, 1], [0, 1], [0, 1 - t], [.5 - t, .5], [0, t]]
    return [[[x + px * w, y + py * h] for px, py in pts]]


def _weave_index(coverage, col, row):
    tone = max(0.0, min(1.0, coverage))
    if tone <= 0.08:
        return 0
    areas = [0, 0.0256, 0.0784, 0.19, 0.36, 0.548, 0.7884, 1.0]
    upper = next((i for i, a in enumerate(areas) if a >= tone), 7)
    if upper <= 0:
        return 0
    low, high = areas[upper - 1], areas[upper]
    frac = (tone - low) / max(1e-9, high - low)
    thr = (BAYER[(row % 4) * 4 + (col % 4)] + 0.5) / 16
    return upper if frac > thr else upper - 1


def _exterior_mask(arr):
    """边缘连通近白/透明泛洪（numpy BFS）。"""
    h, w, _ = arr.shape
    low = arr[:, :, :3].min(axis=2)
    high = arr[:, :, :3].max(axis=2)
    state = np.where((arr[:, :, 3] < 32) | ((low >= 225) & ((high - low) <= 30)), 1, 0).astype(np.uint8)
    queue = []
    def visit(y, x):
        if 0 <= y < h and 0 <= x < w and state[y, x] == 1:
            state[y, x] = 2; queue.append((y, x))
    for x in range(w):
        visit(0, x); visit(h - 1, x)
    for y in range(h):
        visit(y, 0); visit(y, w - 1)
    head = 0
    while head < len(queue):
        y, x = queue[head]; head += 1
        visit(y - 1, x); visit(y + 1, x); visit(y, x - 1); visit(y, x + 1)
    return arr, state


def _blur(field):
    p = np.pad(field, 1, mode="edge")
    return (4 * p[1:-1, 1:-1] + 2 * (p[:-2, 1:-1] + p[2:, 1:-1] + p[1:-1, :-2] + p[1:-1, 2:])
            + (p[:-2, :-2] + p[:-2, 2:] + p[2:, :-2] + p[2:, 2:])) / 16.0


def _contour_cells(arr, cols, rows, threshold):
    w, h = cols * 2, rows * 2
    luma = np.zeros((h, w), dtype=np.float64)
    alpha = np.zeros((h, w), dtype=np.float64)
    rgb = np.zeros((h, w, 3), dtype=np.float64)
    sh, sw, _ = arr.shape
    xs = np.minimum(sw - 1, np.floor(np.arange(w + 1) * sw / w).astype(int))
    ys = np.minimum(sh - 1, np.floor(np.arange(h + 1) * sh / h).astype(int))
    xs[1:] = np.maximum(xs[1:], xs[:-1] + 1); ys[1:] = np.maximum(ys[1:], ys[:-1] + 1)
    A = arr[:, :, 3].astype(np.float64) / 255.0
    for y in range(h):
        y0, y1 = min(ys[y], sh - 1), min(max(ys[y] + 1, ys[y + 1]), sh)
        for x in range(w):
            x0, x1 = min(xs[x], sw - 1), min(max(xs[x] + 1, xs[x + 1]), sw)
            a = A[y0:y1, x0:x1].sum(); n = max(1, (x1 - x0) * (y1 - y0))
            alpha[y, x] = a / n
            for k in range(3):
                rgb[y, x, k] = (arr[y0:y1, x0:x1, k].astype(np.float64) * A[y0:y1, x0:x1]).sum() / max(1e-9, a)
            luma[y, x] = (0.2126 * rgb[y, x, 0] + 0.7152 * rgb[y, x, 1] + 0.0722 * rgb[y, x, 2]) / 255 * alpha[y, x] + 1 - alpha[y, x]
    lum, al = _blur(luma), _blur(alpha)
    gx = np.zeros_like(lum); gy = np.zeros_like(lum); mag = np.zeros_like(lum)
    gxl = np.zeros_like(lum); gyl = np.zeros_like(lum)
    gxl[:, 1:-1] = lum[:, 2:] - lum[:, :-2]
    gyl[1:-1, :] = lum[2:, :] - lum[:-2, :]
    gxa = np.zeros_like(lum); gya = np.zeros_like(lum)
    gxa[:, 1:-1] = al[:, 2:] - al[:, :-2]
    gya[1:-1, :] = al[2:, :] - al[:-2, :]
    use_a = np.hypot(gxa, gya) > np.hypot(gxl, gyl)
    gx[1:-1, 1:-1] = np.where(use_a[1:-1, 1:-1], gxa[1:-1, 1:-1], gxl[1:-1, 1:-1])
    gy[1:-1, 1:-1] = np.where(use_a[1:-1, 1:-1], gya[1:-1, 1:-1], gyl[1:-1, 1:-1])
    mag = np.hypot(gx, gy) / 4.0
    thin = np.zeros_like(lum)
    for y in range(1, h - 1):
        for x in range(1, w - 1):
            angle = (math.degrees(math.atan2(gy[y, x], gx[y, x])) + 180) % 180
            if angle < 22.5 or angle >= 157.5:
                i, j = y * w + x - 1, y * w + x + 1
            elif angle < 67.5:
                i, j = (y - 1) * w + x - 1, (y + 1) * w + x + 1
            elif angle < 112.5:
                i, j = (y - 1) * w + x, (y + 1) * w + x
            else:
                i, j = (y - 1) * w + x + 1, (y + 1) * w + x - 1
            a, b = mag.flat[i], mag.flat[j]
            if mag[y, x] >= a and mag[y, x] >= b:
                thin[y, x] = mag[y, x]
    high = max(0.012, threshold / 100.0 * 0.7); low = high * 0.45
    keep = (thin >= high).astype(np.uint8)
    q = list(zip(*np.where(keep > 0)))
    head = 0
    while head < len(q):
        y, x = q[head]; head += 1
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                yy, xx = y + dy, x + dx
                if 1 <= xx < w - 1 and 1 <= yy < h - 1 and not keep[yy, xx] and thin[yy, xx] >= low:
                    keep[yy, xx] = 1; q.append((yy, xx))
    physical = (sh / rows) / (sw / cols)
    cells = []
    for row in range(rows):
        for col in range(cols):
            best, bs = None, -1
            for dy in (0, 1):
                for dx in (0, 1):
                    yy, xx = row * 2 + dy, col * 2 + dx
                    if keep[yy, xx] and thin[yy, xx] > bs:
                        best, bs = (yy, xx), thin[yy, xx]
            if best is None:
                continue
            yy, xx = best
            tx, ty = -gy[yy, xx] / physical, gx[yy, xx]
            angle = (math.degrees(math.atan2(ty, tx)) + 180) % 180
            if angle < 22.5 or angle >= 157.5:
                ch = "_" if bs < high * 1.2 else "-"
            elif angle < 67.5:
                ch = "\\"
            elif angle < 112.5:
                ch = ":" if bs < high * 1.6 else "|"
            else:
                ch = "/"
            nb = [(yy + dy) * w + xx + dx for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1))
                  if 0 <= yy + dy < h and 0 <= xx + dx < w and keep[yy + dy, xx + dx]]
            if len(nb) <= 1 and bs < high * 1.4:
                ch = "."
            if 67.5 <= angle < 112.5:
                for j in nb:
                    jy, jx = divmod(j, w)
                    denom = math.hypot(gx[yy, xx], gy[yy, xx]) * math.hypot(gx[jy, jx], gy[jy, jx]) or 1
                    if abs(gx[yy, xx] * gy[jy, jx] - gy[yy, xx] * gx[jy, jx]) / denom > 0.45:
                        ch = ")" if gx[yy, xx] > 0 else "("; break
            ink = best
            for j in ((yy, xx - 1), (yy, xx + 1), (yy - 1, xx), (yy + 1, xx)):
                jy, jx = j
                if 0 <= jy < h and 0 <= jx < w and al[jy, jx] > 0.1 and lum[jy, jx] < lum[ink]:
                    ink = j
            cells.append({"row": row, "col": col, "r": rgb[ink[0], ink[1], 0],
                          "g": rgb[ink[0], ink[1], 1], "b": rgb[ink[0], ink[1], 2],
                          "l": (0.2126 * rgb[ink[0], ink[1], 0] + 0.7152 * rgb[ink[0], ink[1], 1] + 0.0722 * rgb[ink[0], ink[1], 2]) / 255,
                          "lineChar": ch})
    # Zhang-Suen 细化去冗余
    grid = np.zeros((rows, cols), dtype=np.uint8)
    for c in cells:
        grid[c["row"], c["col"]] = 1
    for _ in range(cols + rows):
        changed = False
        for phase in (0, 1):
            rm = []
            for y in range(1, rows - 1):
                for x in range(1, cols - 1):
                    if not grid[y, x]:
                        continue
                    p = [grid[y - 1, x], grid[y - 1, x + 1], grid[y, x + 1], grid[y + 1, x + 1],
                         grid[y + 1, x], grid[y + 1, x - 1], grid[y, x - 1], grid[y - 1, x - 1]]
                    b = sum(p); a = sum(1 for k in range(8) if not p[k] and p[(k + 1) % 8])
                    if b < 2 or b > 6 or a != 1:
                        continue
                    f1 = p[0] * p[2] * p[4] if phase == 0 else p[0] * p[2] * p[6]
                    f2 = p[2] * p[4] * p[6] if phase == 0 else p[0] * p[4] * p[6]
                    if not f1 and not f2:
                        rm.append((y, x))
            for y, x in rm:
                grid[y, x] = 0
            changed |= bool(rm)
        if not changed:
            break
    return [c for c in cells if grid[c["row"], c["col"]]]


def _rdp(pts):
    if len(pts) <= 3:
        return pts
    keep = np.zeros(len(pts), dtype=bool); keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        a, b = stack.pop(); A, B = pts[a], pts[b]
        dx, dy = B[0] - A[0], B[1] - A[1]; length = dx * dx + dy * dy
        idx, best = -1, 1.21
        for i in range(a + 1, b):
            p = pts[i]
            t = max(0.0, min(1.0, ((p[0] - A[0]) * dx + (p[1] - A[1]) * dy) / length)) if length else 0.0
            d = (p[0] - A[0] - t * dx) ** 2 + (p[1] - A[1] - t * dy) ** 2
            if d > best:
                best, idx = d, i
        if idx >= 0:
            keep[idx] = True; stack.append((a, idx)); stack.append((idx, b))
    return [p for i, p in enumerate(pts) if keep[i]]


def _wireframe(arr, cols, rows, levels):
    w, h = cols * 3, rows * 3
    cleaned_arr, mask = _exterior_mask(arr)
    lum = np.full((h, w), -1.0, dtype=np.float64)
    sh, sw, _ = arr.shape
    xs = np.minimum(sw - 1, np.floor(np.arange(w + 1) * sw / w).astype(int))
    ys = np.minimum(sh - 1, np.floor(np.arange(h + 1) * sh / h).astype(int))
    xs[1:] = np.maximum(xs[1:], xs[:-1] + 1); ys[1:] = np.maximum(ys[1:], ys[:-1] + 1)
    samples = []
    for y in range(h):
        y0, y1 = min(ys[y], sh - 1), min(max(ys[y] + 1, ys[y + 1]), sh)
        for x in range(w):
            x0, x1 = min(xs[x], sw - 1), min(max(xs[x] + 1, xs[x + 1]), sw)
            cnt = (x1 - x0) * (y1 - y0)
            sub = arr[y0:y1, x0:x1]; sm = mask[y0:y1, x0:x1]
            a = (sub[:, :, 3].astype(np.float64) / 255 * (sm != 2)).sum()
            if cnt == 0 or a / cnt < 0.35:
                continue
            r = (sub[:, :, 0].astype(np.float64) * (sub[:, :, 3] / 255) * (sm != 2)).sum() / a
            g = (sub[:, :, 1].astype(np.float64) * (sub[:, :, 3] / 255) * (sm != 2)).sum() / a
            b = (sub[:, :, 2].astype(np.float64) * (sub[:, :, 3] / 255) * (sm != 2)).sum() / a
            lum[y, x] = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255
            samples.append(lum[y, x])
    if not samples:
        return [], []
    samples.sort()
    lo, hi = samples[int(len(samples) * 0.02)], samples[int(len(samples) * 0.98)]
    if hi - lo < 0.08:
        lo, hi = 0.0, 1.0
    field = np.where(lum >= 0, 0, -1).astype(np.int16)
    padded = np.pad(lum, 1, mode="edge")
    blur = np.zeros_like(lum)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            k = (2 if dx == 0 else 1) * (2 if dy == 0 else 1)
            blur += padded[1 + dy:1 + dy + h, 1 + dx:1 + dx + w] * k
    blur /= 16.0
    field = np.where(lum >= 0, np.minimum(levels - 1, np.maximum(0, np.floor((1 - (blur - lo) / (hi - lo)) * levels))), -1).astype(np.int16)
    clean = field.copy()
    for y in range(1, h - 1):
        for x in range(1, w - 1):
            if field[y, x] < 0:
                continue
            votes = {}
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    v = int(field[y + dy, x + dx]); votes[v] = votes.get(v, 0) + 1
            for v, cnt in votes.items():
                if cnt >= 6:
                    clean[y, x] = v; break
    graph = {}; edges = []
    def vertex(x, y):
        return y * (w + 1) + x
    def edge(a, b):
        i = len(edges); edges.append((a, b))
        graph.setdefault(a, []).append(i); graph.setdefault(b, []).append(i)
    for y in range(h):
        for x in range(w):
            i = y * w + x; v = int(clean[y, x])
            if v < 0:
                continue
            if y == 0 or clean[y - 1, x] < 0:
                edge(vertex(x, y), vertex(x + 1, y))
            if x == 0 or clean[y, x - 1] < 0:
                edge(vertex(x, y), vertex(x, y + 1))
            if x == w - 1 or clean[y, x + 1] != v:
                edge(vertex(x + 1, y), vertex(x + 1, y + 1))
            if y == h - 1 or clean[y + 1, x] != v:
                edge(vertex(x, y + 1), vertex(x + 1, y + 1))
    if len(edges) > 100000:
        raise ValueError("分区轮廓过于复杂，请减少列数或层数")
    def point(vid):
        return (vid % (w + 1), vid // (w + 1))
    visited = set(); paths = []
    def trace(start, eidx):
        pts = [list(point(start))]; v, e = start, eidx
        while e not in visited:
            visited.add(e)
            a, b = edges[e]; v = b if a == v else a
            pts.append(list(point(v)))
            if v == start or len(graph.get(v, [])) != 2:
                break
            nxt = next((j for j in graph.get(v, []) if j not in visited), None)
            if nxt is None:
                break
            e = nxt
        if len(pts) >= 3:
            paths.append(_rdp(pts))
    for v, lst in graph.items():
        if len(lst) != 2:
            for i in lst:
                if i not in visited:
                    trace(v, i)
    for i in range(len(edges)):
        if i not in visited:
            trace(edges[i][0], i)
    return paths, (w, h)


def _ink(r, g, b, cfg, style=None):
    st = cfg["style"] if style is None else style
    mono, dark = st % 2 == 1, st >= 2
    if mono:
        return [239, 243, 248] if dark else [22, 29, 42]
    q = lambda v: max(0, min(255, int(round(v / 8) * 8)))
    if dark:
        return [q(70 + r * 0.72), q(70 + g * 0.72), q(70 + b * 0.72)]
    return [q(r), q(g), q(b)]


_FONT_GLYPH_CACHE = {}


def _font_glyph_templates(chars, bold):
    """用本机等宽字体生成平滑字形轮廓，供面板预览（最终矢量在 Affinity 里转曲）。"""
    key = (tuple(chars), bold)
    if key in _FONT_GLYPH_CACHE:
        return _FONT_GLYPH_CACHE[key]
    font = None
    for name in (("consolab.ttf", "consola.ttf") if bold else ("consola.ttf", "consolab.ttf")):
        path = os.path.join(os.environ.get("WINDIR", "C:/Windows"), "Fonts", name)
        if os.path.isfile(path):
            try:
                font = ImageFont.truetype(path, 64)
                break
            except OSError:
                pass
    if font is None:
        font = ImageFont.load_default()
    out = []
    for ch in chars:
        mask = font.getmask(ch, mode="L")
        box = mask.getbbox()
        if box is None:
            out.append({"char": ch, "area": 0, "img": Image.new("L", (1, 1))})
            continue
        im = Image.fromarray(np.asarray(mask, dtype=np.uint8)).crop(box)
        area = float(np.asarray(im, dtype=np.float64).sum()) / 255.0
        out.append({"char": ch, "area": area, "img": im})
    out.sort(key=lambda g: g["area"])
    _FONT_GLYPH_CACHE[key] = out
    return out


def _font_glyph_preview(plan, chars, mode, cfg, cols, rows, preview_w, bg):
    """按 Affinity 原版面积映射画平滑字形预览 PNG（与 daemon 转曲结果同源公式）。"""
    ph = max(1, round(preview_w * rows / cols))
    canvas = Image.new("RGBA", (preview_w, ph), (0, 0, 0, 0))
    dr = ImageDraw.Draw(canvas)
    if bg:
        dr.rectangle([0, 0, preview_w - 1, ph - 1], fill=tuple(int(v) for v in bg) + (255,))
    glyphs = _font_glyph_templates(chars, bold=(mode == 0))
    by_char = {g["char"]: g for g in glyphs}
    max_w = max(g["img"].width for g in glyphs)
    max_h = max(g["img"].height for g in glyphs)
    min_area = glyphs[0]["area"]
    max_area = glyphs[-1]["area"]
    dark = cfg["style"] >= 2
    mono = cfg["style"] % 2 == 1
    cw, ch = 1.0 / cols, 1.0 / rows
    quant = lambda v: max(0, min(255, round(v / 8) * 8))
    for c in plan:
        col, row = c["row"], c["col"]
        rgb = c["c"]
        if mode == 5:
            glyph = by_char.get(c["lineChar"]) or glyphs[0]
            ink = [239, 243, 248] if mono and dark else ([30, 35, 56] if mono else [quant(dark and 80 + v * 0.65 or v) for v in rgb])
            sx, sy = cw * 0.88 / max_w * preview_w, ch * 0.90 / max_h * ph
        else:
            light = c["l"]
            coverage = (light ** 0.85) if dark else (1 - light ** 0.85)
            target = min_area + coverage * (max_area - min_area)
            glyph = min(glyphs, key=lambda g: abs(g["area"] - target))
            if glyph["char"] in ("(", ")"):
                glyph = by_char["(" if (col + row) % 2 else ")"]
            ink = [239, 243, 248] if mono and dark else ([22, 29, 42] if mono else [quant(70 + v * 0.72 if dark else v) for v in rgb])
            sx, sy = cw * 0.88 / max_w * preview_w, ch * 0.86 / max_h * ph
        tw, th = max(1, round(sx)), max(1, round(sy))
        gimg = glyph["img"].resize((tw, th), Image.Resampling.LANCZOS)
        cx, cy = (col + 0.5) * cw * preview_w, (row + 0.5) * ch * ph
        tint = Image.new("RGBA", (tw, th), tuple(int(v) for v in ink) + (255,))
        canvas.paste(tint, (round(cx - tw / 2), round(cy - th / 2)), gimg)
    buf = io.BytesIO()
    canvas.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def build(img, cfg_raw, preview_w=640):
    """RGBA PIL.Image + 参数 → {ok, shapes, meta, preview_png_b64}。"""
    cfg = _cfg(cfg_raw)
    img = img.convert("RGBA")
    w, h = img.size
    if w <= 0 or h <= 0:
        raise ValueError("图片尺寸无效")
    mode = cfg["filter"]
    aspect = h / w * (0.56 if mode == 5 else 1.0)
    cols = min(cfg["cols"], int(math.sqrt(6000 / max(1e-9, aspect))))
    while cols > 16 and cols * max(1, round(cols * aspect)) > 6000:
        cols -= 1
    cols = max(16, cols)
    rows = max(1, round(cols * aspect))
    if cols * rows > 6000:
        raise ValueError("网格 %dx%d 超过 6000 格上限" % (cols, rows))
    arr = np.asarray(img, dtype=np.uint8)
    dark = cfg["style"] >= 2
    shapes = []
    counts = {}
    emitted = 0
    glyph_plan = None
    glyph_chars = None
    mono = cfg["style"] % 2 == 1
    quant = lambda v: max(0, min(255, round(v / 8) * 8))
    cw, ch = 1.0 / cols, 1.0 / rows
    t0 = __import__("time").time()

    if mode == 6:
        paths, (pw, ph) = _wireframe(arr, cols, rows, cfg["regionLevels"])
        ink = [255, 255, 255] if cfg["wireColor"] == 1 else [0, 0, 0]
        sw = min(cw, ch) * 0.055  # 归一化线宽；实际 spread 线宽由 daemon 按 0.2pt 下限换算
        for path in paths:
            shapes.append({"k": "l", "pts": [[x / pw, y / ph] for x, y in path], "c": ink, "w": sw})
        emitted = len(paths); counts["轮廓"] = emitted
    elif mode == 5:
        cells = _contour_cells(arr, cols, rows, cfg["lineThreshold"])
        if cfg["glyphSource"] == "affinity":
            glyph_chars = ORIG_CHARS_5
            glyph_plan = []
        for c in cells:
            if glyph_plan is not None:
                rgb = c["r"], c["g"], c["b"]
                ink = ([239, 243, 248] if dark else [30, 35, 56]) if mono else (
                    [quant(80 + v * 0.65) for v in rgb] if dark else [quant(v) for v in rgb])
                glyph_plan.append({"row": c["row"], "col": c["col"],
                                   "lineChar": c["lineChar"], "c": ink})
                emitted += 1; counts[c["lineChar"]] = counts.get(c["lineChar"], 0) + 1
            else:
                x = c["col"] * cw; y = c["row"] * ch
                rings = _glyph_rings(c["lineChar"], x + cw * 0.06, y + ch * 0.05, cw * 0.88, ch * 0.90)
                shapes.append({"k": "p", "rings": rings, "c": _ink(c["r"], c["g"], c["b"], cfg)})
                emitted += 1; counts[c["lineChar"]] = counts.get(c["lineChar"], 0) + 1
    else:
        cells, lo, hi = _cell_stats(arr, cols, rows)
        if not cells:
            raise ValueError("图片没有可见像素")
        if mode == 0 and cfg["glyphSource"] == "affinity":
            glyph_chars = ORIG_CHARS_0
            glyph_plan = []
        for c in cells:
            x, y = c["col"] * cw, c["row"] * ch
            cx, cy = x + cw / 2, y + ch / 2
            normalized = (c["l"] - lo) / max(0.05, hi - lo)
            light = max(0.0, min(1.0, (normalized - 0.5) * (cfg["contrast"] / 100.0) + 0.5))
            if mode in (0, 1) and not dark and (c["l"] >= 0.96 or light >= 0.98):
                continue
            color = _ink(c["r"], c["g"], c["b"], cfg)
            if mode == 4:
                tone = light if dark else 1 - light
                thr = cfg["floatThreshold"] / 100.0
                strength = max(0.0, min(1.0, (tone - thr) / max(1e-9, 1 - thr)))
                if strength <= 0:
                    continue
                occupancy = min(1.0, strength * 4)
                rank = (BAYER[(c["row"] % 4) * 4 + (c["col"] % 4)] + 0.5) / 16
                if rank >= occupancy:
                    continue
                level = round(strength * 31)
                diameter = 0.10 + 0.72 * math.sqrt(level / 31.0)
                radius = min(cw, ch) * diameter / 2
                shapes.append({"k": "p", "rings": [_circle_ring(cx, cy, radius)], "c": color})
                emitted += 1; counts["圆点"] = counts.get("圆点", 0) + 1
                continue
            if mode == 1:
                coverage = (1 - light) if dark else light
                ti = _weave_index(coverage, c["col"], c["row"])
                rings = _weave_rings(ti, x, y, cw, ch)
                if not rings:
                    continue
                shapes.append({"k": "p", "rings": rings, "c": color})
                emitted += 1; counts["织纹%d" % ti] = counts.get("织纹%d" % ti, 0) + 1
                continue
            if glyph_plan is not None:
                rgb = c["r"], c["g"], c["b"]
                ink = ([239, 243, 248] if dark else [22, 29, 42]) if mono else (
                    [quant(70 + v * 0.72) for v in rgb] if dark else [quant(v) for v in rgb])
                glyph_plan.append({"row": c["row"], "col": c["col"], "l": light, "c": ink})
                emitted += 1
                continue
            coverage = (light ** 0.85) if dark else (1 - light ** 0.85)
            target = FONT_AREA[RAMP_BY_AREA[0]] * (1 - coverage) + FONT_AREA[RAMP_BY_AREA[-1]] * coverage
            ch_sym = min(RAMP_BY_AREA, key=lambda k: abs(FONT_AREA[k] - target))
            rings = _glyph_rings(ch_sym, x + cw * 0.06, y + ch * 0.07, cw * 0.88, ch * 0.86)
            shapes.append({"k": "p", "rings": rings, "c": color})
            emitted += 1; counts[ch_sym] = counts.get(ch_sym, 0) + 1

    if mode == 4 and cfg["style"] == 2 and cells:
        darkest = sorted(cells, key=lambda c: c["l"])[:max(1, math.ceil(len(cells) * 0.15))]
        bg = [max(0, min(40, round(sum(c[k] for c in darkest) / len(darkest) * 0.55))) for k in ("r", "g", "b")]
    elif dark and mode != 6:
        bg = [12, 18, 30]
    else:
        bg = None
    if bg:
        shapes.insert(0, {"k": "bg", "c": bg})
    if not emitted and not bg:
        raise ValueError("当前参数没有可见内容，请调整阈值或对比度")

    png_b64 = ""
    if preview_w > 0:
        if glyph_plan is not None:
            png_b64 = _font_glyph_preview(glyph_plan, glyph_chars, mode, cfg, cols, rows, preview_w, bg)
        else:
            ph = max(1, round(preview_w * rows / cols))
            canvas = Image.new("RGBA", (preview_w, ph), (0, 0, 0, 0))
            dr = ImageDraw.Draw(canvas)
            for s in shapes:
                col = tuple(int(max(0, min(255, v))) for v in s["c"]) + (255,)
                if s["k"] == "bg":
                    dr.rectangle([0, 0, preview_w - 1, ph - 1], fill=col)
                elif s["k"] == "p":
                    for ring in s["rings"]:
                        dr.polygon([(px * preview_w, py * ph) for px, py in ring], fill=col)
                elif s["k"] == "l":
                    pts = [(px * preview_w, py * ph) for px, py in s["pts"]]
                    for i in range(len(pts) - 1):
                        dr.line([pts[i], pts[i + 1]], fill=col, width=max(1, int(round(s["w"] * preview_w))))
            buf = io.BytesIO(); canvas.save(buf, format="PNG")
            png_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    meta = {"plugin": "ascii.studio", "filter": mode,
            "filterName": dict((int(i), n) for i, n in FILTERS)[mode],
            "style": cfg["style"], "cols": cols, "rows": rows,
            "elements": emitted, "counts": counts, "transparent": bg is None,
            "ms": int((__import__("time").time() - t0) * 1000)}
    if glyph_plan is not None:
        meta.update({"glyphSource": "affinity", "chars": glyph_chars, "glyphPlan": glyph_plan})
    return {"ok": True, "shapes": shapes, "meta": meta, "preview_png_b64": png_b64}
