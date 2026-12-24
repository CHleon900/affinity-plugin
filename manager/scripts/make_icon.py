from pathlib import Path
from PIL import Image, ImageDraw

out = Path(__file__).resolve().parent.parent / "src-tauri" / "icons"
out.mkdir(parents=True, exist_ok=True)

S = 256
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
# 纸环底
d.ellipse((0, 0, S - 1, S - 1), fill=(245, 237, 220, 255))
# 朱心
m = 58
d.ellipse((m, m, S - m, S - m), fill=(194, 102, 47, 255))
# 三条白杠（v16 悬浮钮里的菜单字形）
w = 13
for i, yy in enumerate((100, 122, 144)):
    xx2 = 176 if i < 2 else 158
    d.rectangle((88, yy, xx2, yy + w), fill=(255, 255, 255, 255))
img.save(out / "icon.png")
img.save(out / "icon.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("icons:", list(out.iterdir()))
