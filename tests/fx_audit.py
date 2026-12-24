# -*- coding: utf-8 -*-
"""fx_audit.py — 27 个风格渲染器的强度体检：量化「到底变没变」，并出对照表。

方法：同一张 1600px 图，每个渲染器跑一次（spec 默认，ppm=150），算与原图平均绝对差
（0-255 尺度）与直方图相关性；同时把缩略图拼成一张 contact sheet 供肉眼复核。
输出：tmp/m1_out/fx_audit.json + fx_contact.png
"""
import io, json, os, sys, time
import numpy as np
from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server"))
from core import fx_core  # noqa: E402

OUT = os.path.join(os.path.dirname(ROOT), "tmp", "m1_out")
os.makedirs(OUT, exist_ok=True)
PHOTO = r"D:\02-Projects\hanakoplace\rhine-archive-plugin\refs-buildings\arch-1.jpg"

src = Image.open(PHOTO).convert("RGB")
k = 1600.0 / max(src.size)
base = src.resize((round(src.width * k), round(src.height * k)), Image.LANCZOS) if k < 1 else src
a0 = np.asarray(base, dtype=np.float32)
print("work image", base.size)

rows, thumbs = [], []
for name in fx_core.style_renderers():
    t = time.time()
    try:
        out = fx_core.render_style(name, base, {}, 11.811, scale="none")
        arr = np.asarray(out.convert("RGB"), dtype=np.float32)
        mad = float(np.abs(arr - a0).mean())
        corr = float(np.corrcoef(arr.reshape(-1), a0.reshape(-1))[0, 1])
        rows.append({"name": name, "mad": round(mad, 2), "corr": round(corr, 4), "seconds": round(time.time() - t, 2)})
        thumbs.append((name, out.copy()))
    except Exception as e:
        rows.append({"name": name, "error": "%s: %s" % (type(e).__name__, e)})
rows.sort(key=lambda r: -r.get("mad", -1))
json.dump(rows, open(os.path.join(OUT, "fx_audit.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
for r in rows:
    print("%-14s mad=%6s corr=%s %s" % (r["name"], r.get("mad"), r.get("corr"), r.get("error", "")))

# contact sheet: 5 列
tw, th = 300, 200
cols = 5
n = len(thumbs) + 1
rows_n = (n + cols - 1) // cols
sheet = Image.new("RGB", (cols * tw, rows_n * (th + 18)), (246, 245, 242))
d = ImageDraw.Draw(sheet)
items = [("original", base)] + thumbs
for i, (name, im) in enumerate(items):
    x, y = (i % cols) * tw, (i // cols) * (th + 18)
    sheet.paste(im.resize((tw, th), Image.LANCZOS), (x, y))
    d.text((x + 4, y + th + 3), name, fill=(17, 18, 20))
sheet.save(os.path.join(OUT, "fx_contact.png"))
print("saved", OUT)
