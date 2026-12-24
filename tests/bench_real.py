# -*- coding: utf-8 -*-
"""bench_real.py — 真图跑一遍：计时 + 存视觉对照图（人工/视觉验收用）。"""
import io, json, os, socket, subprocess, sys, time, urllib.parse, urllib.request
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER = os.path.join(ROOT, "server", "effect_server.py")
OUT = os.path.join(os.path.dirname(ROOT), "tmp", "m1_out")
os.makedirs(OUT, exist_ok=True)
PHOTO = r"D:\02-Projects\hanakoplace\rhine-archive-plugin\refs-buildings\arch-1.jpg"

def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p

port = free_port(); base = "http://127.0.0.1:%d" % port
proc = subprocess.Popen([sys.executable, "-X", "utf8", SERVER, "--port", str(port)], cwd=ROOT,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
for _ in range(120):
    try:
        socket.create_connection(("127.0.0.1", port), timeout=0.5).close(); break
    except OSError: time.sleep(0.25)

def post(path, data, ctype="image/jpeg", timeout=900):
    r = urllib.request.Request(base + path, data=data, method="POST")
    r.add_header("Content-Type", ctype)
    t0 = time.time()
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        b = resp.read(); return resp.status, resp.headers, b, time.time() - t0

raw = open(PHOTO, "rb").read()
img = Image.open(io.BytesIO(raw)); print("input", img.size, img.mode, len(raw) // 1024, "KB")

s, h, b, dt = post("/v1/auto?model=birefnet-general-lite&alpha=decontaminate", raw)
out = Image.open(io.BytesIO(b)); out.save(os.path.join(OUT, "cut_lite.png"))
print("auto/lite        %6.1fs  %s %s" % (dt, out.size, h.get("X-Affinity-Model")))

s, h, b, dt = post("/v1/fx/style/watercolor?ppm=150&spec=" + urllib.parse.quote(json.dumps({"intensity": 1.0})), raw)
Image.open(io.BytesIO(b)).save(os.path.join(OUT, "fx_watercolor.png"))
print("fx/watercolor    %6.1fs" % dt)

s, h, b, dt = post("/v1/fx/halftone/dot?params=" + urllib.parse.quote(json.dumps({"spacing_mm": 4, "angle": 45, "pixels_per_mm": 6})), raw)
Image.open(io.BytesIO(b)).save(os.path.join(OUT, "fx_halftone.png"))
print("fx/halftone/dot  %6.1fs" % dt)

s, h, b, dt = post("/v1/select/preview?clicks=%d,%d&engine=sam2&model=birefnet-general-lite" % (img.width // 2, int(img.height * 0.7)), raw)
j = json.loads(b); print("select/preview   %6.1fs  %s" % (dt, j["meta"]))
Image.open(io.BytesIO(__import__("base64").b64decode(j["mask_b64"]))).save(os.path.join(OUT, "sel_mask.png"))

proc.terminate(); proc.wait(10)
print("saved →", OUT)
