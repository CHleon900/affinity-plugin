#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""smoke_server.py — M1 效果后端冒烟测试（进程内起服务，真发 HTTP，不 mock）。

跑法：python tests/smoke_server.py
判定：每项打印 PASS/FAIL，最后汇总；任一 FAIL → 退出码 1。
"""
import base64
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER = os.path.join(ROOT, "server", "effect_server.py")
BASE = None
PROC = None
RESULTS = []


HAVE_TOOLS = bool(os.environ.get("AFFINITY_FX_TOOLS_DIR", "").strip())
HAVE_MODELS = any(os.scandir(os.path.join(ROOT, "models"))) if os.path.isdir(os.path.join(ROOT, "models")) else False


def check(name, fn):
    if not HAVE_MODELS and "models" in name:
        RESULTS.append((name, True, "skip: 模型权重未下载"))
        print("SKIP  " + name + "（模型权重未下载，见 docs/install.md）")
        return
    if not HAVE_TOOLS and ("cutout" in name or "sam2" in name or "auto" in name or "select" in name or "batch" in name):
        RESULTS.append((name, True, "skip: 未设置 AFFINITY_FX_TOOLS_DIR"))
        print("SKIP  " + name + "（抠图依赖外部工具链，未配置）")
        return
    try:
        fn()
        RESULTS.append((name, True, ""))
        print("PASS  " + name)
    except Exception as e:  # noqa: BLE001
        RESULTS.append((name, False, "%s: %s" % (type(e).__name__, e)))
        print("FAIL  %s → %s: %s" % (name, type(e).__name__, e))


def req(path, data=None, ctype=None, method=None, timeout=600):
    url = BASE + path
    r = urllib.request.Request(url, data=data, method=method or ("POST" if data is not None else "GET"))
    if ctype:
        r.add_header("Content-Type", ctype)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def jget(path):
    s, h, b = req(path)
    return s, json.loads(b.decode("utf-8"))


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def make_test_image():
    img = Image.new("RGB", (256, 256), (238, 236, 231))
    d = ImageDraw.Draw(img)
    d.ellipse((70, 60, 190, 200), fill=(220, 60, 40))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return img, buf.getvalue()


IMG, PNG = make_test_image()
WORK = tempfile.mkdtemp(prefix="affinity-fx-smoke-")


def q(path, **kw):
    return path + "?" + urllib.parse.urlencode(kw)


def write_raw(name, img, mode="rgba"):
    path = os.path.join(WORK, name)
    data = img.convert("RGBA").tobytes() if mode == "rgba" else img.convert("RGB").tobytes()
    with open(path, "wb") as f:
        f.write(data)
    return path, img.width, img.height


def main():
    global BASE, PROC
    port = free_port()
    BASE = "http://127.0.0.1:%d" % port
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    # 插件启停写到临时目录，别动真实 config/plugins.json
    env["AFFINITY_PLUGIN_CONFIG"] = os.path.join(WORK, "plugins.json")
    PROC = subprocess.Popen([sys.executable, "-X", "utf8", SERVER, "--port", str(port)],
                            cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    # 等端口
    for _ in range(120):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
            break
        except OSError:
            time.sleep(0.25)
    else:
        raise SystemExit("server did not start")

    check("health", lambda: health())
    check("models catalogue", lambda: models())
    check("fx catalogue styles + params", lambda: fxcat())
    check("auto cutout (u2netp straight)", lambda: auto())
    check("auto cutout json shape", lambda: auto_json())
    check("style/flat", lambda: style_flat())
    check("halftone/dot", lambda: halftone())
    check("style/photocopy (sketch family kind)", lambda: style_sketch())
    check("unknown style → 400", lambda: unknown_style())
    check("missing content-type → 415", lambda: bad_ctype())
    check("async job (auto/cutout)", lambda: async_job())
    check("select preview (sam2)", lambda: sel_preview())
    check("select commit (sam2)", lambda: sel_commit())
    check("batch 2 images", lambda: batch())
    check("ping (plugin probe)", lambda: ping())
    check("file/fx/style from raw rgba", lambda: file_style())
    check("file/auto from raw rgba", lambda: file_auto())
    check("file/fx/halftone from raw rgba", lambda: file_halftone())
    check("file transport guards", lambda: file_guards())
    check("plugins catalogue + enable/disable", lambda: plugins_api())
    check("endpoint.json (port handshake)", lambda: endpoint_file())

    PROC.terminate()
    try:
        PROC.wait(10)
    except subprocess.TimeoutExpired:
        PROC.kill()

    ok = sum(1 for _, p, _ in RESULTS if p)
    print("\n%d/%d PASS" % (ok, len(RESULTS)))
    return 0 if ok == len(RESULTS) else 1


def health():
    s, j = jget("/health")
    assert s == 200, s
    assert j["ok"] and j["service"] == "affinity-effect-server", j
    assert "queue" in j


def models():
    s, j = jget("/v1/models")
    assert s == 200
    rows = {m["name"]: m for m in j["models"]}
    assert rows["u2netp"]["on_disk"], "u2netp missing"
    assert rows["birefnet-general-lite"]["on_disk"]
    assert any(m["commercial_ok"] for m in j["models"])


def fxcat():
    s, j = jget("/v1/fx")
    assert s == 200
    assert len(j["styles"]) >= 26, len(j["styles"])
    assert [h["name"] for h in j["halftone"]] == ["dot", "color", "line", "radial", "pen"]
    # gallery 现在由闭源插件包 fx.gallery 提供（算法不在开源仓）：
    #   装了包 → 38 条用户可见滤镜（43 条注册，5 条 hidden）；
    #   没装包 → 空表，但 services 照常可用（这就是开源仓单独跑的状态）。
    gal = {p["name"]: p for p in j["gallery"]}
    assert len(gal) in (0,) or len(gal) >= 38, len(gal)
    if gal:
        assert "contour" in gal and "glass" in gal, sorted(gal)[:5]
        keys = [x["key"] for x in (gal["contour"].get("params") or [])]
        assert "level" in keys and "width" in keys, keys
        assert gal["contour"].get("source", "").startswith("pack:"), gal["contour"]
    else:
        print("  (gallery empty: fx.gallery pack not installed - open-source-only run)")


def auto():
    s, h, b = req("/v1/auto?model=u2netp&alpha=straight", PNG, "image/png")
    assert s == 200, (s, b[:300])
    assert h.get("X-Affinity-Model") == "u2netp"
    im = Image.open(io.BytesIO(b))
    assert im.mode == "RGBA", im.mode
    a = im.getchannel("A")
    lo, hi = a.getextrema()
    assert lo < 10 and hi > 200, (lo, hi)


def auto_json():
    s, h, b = req("/v1/auto?model=u2netp&alpha=straight&format=json", PNG, "image/png")
    assert s == 200, s
    j = json.loads(b)
    assert j["ok"] and j["model"] == "u2netp" and j["width"] == 256
    im = Image.open(io.BytesIO(base64.b64decode(j["png_b64"])))
    assert im.size == (256, 256)


def style_flat():
    s, h, b = req("/v1/fx/style/flat?ppm=96&spec=" + urllib.parse.quote(json.dumps({"levels": 4})), PNG, "image/png")
    assert s == 200, (s, b[:400])
    im = Image.open(io.BytesIO(b))
    assert im.size == (256, 256)


def halftone():
    s, h, b = req("/v1/fx/halftone/dot?params=" + urllib.parse.quote(json.dumps(
        {"spacing_mm": 3.0, "angle": 45, "pixels_per_mm": 4})), PNG, "image/png")
    assert s == 200, (s, b[:400])
    im = Image.open(io.BytesIO(b))
    assert im.width > 0 and im.height > 0


def style_sketch():
    # 12 个素描族滤镜靠 spec["kind"] 分派，服务端不注入就是 500（回归护栏）
    s, h, b = req("/v1/fx/style/photocopy?ppm=11.811", PNG, "image/png")
    assert s == 200, (s, b[:400])
    im = Image.open(io.BytesIO(b))
    assert im.size == (256, 256)


def unknown_style():
    s, h, b = req("/v1/fx/style/nope", PNG, "image/png")
    assert s == 400, s
    assert b"unknown style" in b


def bad_ctype():
    s, h, b = req("/v1/auto", PNG, "text/plain")
    assert s == 415, s


def async_job():
    s, h, b = req("/v1/auto?model=u2netp&alpha=mask&async=1", PNG, "image/png")
    assert s == 202, (s, b[:300])
    jid = json.loads(b)["job_id"]
    for _ in range(240):
        s2, j = jget("/v1/jobs/" + jid)
        if j["status"] in ("done", "error"):
            break
        time.sleep(0.25)
    assert j["status"] == "done", j
    s3, h3, b3 = req("/v1/jobs/%s/result" % jid, method="GET")
    assert s3 == 200 and Image.open(io.BytesIO(b3)).mode == "L"


def sel_preview():
    s, h, b = req("/v1/select/preview?clicks=130,130&engine=sam2&model=u2netp", PNG, "image/png")
    assert s == 200, (s, b[:500])
    j = json.loads(b)
    assert j["ok"] and j["meta"]["fg_pct"] > 0.02, j["meta"]
    m = Image.open(io.BytesIO(base64.b64decode(j["mask_b64"])))
    assert m.width > 0


def sel_commit():
    s, h, b = req("/v1/select/commit?clicks=130,130&engine=sam2&model=u2netp", PNG, "image/png")
    assert s == 200, (s, b[:500])
    im = Image.open(io.BytesIO(b))
    assert im.mode == "RGBA"


def batch():
    payload = json.dumps({"images": [base64.b64encode(PNG).decode(), base64.b64encode(PNG).decode()],
                          "model": "u2netp", "alpha": "straight"}).encode()
    s, h, b = req("/v1/batch", payload, "application/json")
    assert s == 200, (s, b[:400])
    j = json.loads(b)
    assert j["count"] == 2 and all(r["ok"] for r in j["results"])


def ping():
    s, j = jget("/v1/ping")
    assert s == 200 and j["ok"] and j["service"] == "affinity-effect-server", j


def file_style():
    raw, w, h = write_raw("style_in.raw", IMG)
    out = os.path.join(WORK, "style_out.png")
    s, j = jget(q("/v1/file/fx/style", **{"in": raw, "out": out, "w": w, "h": h, "fmt": "rgba",
                                          "name": "photocopy", "ppm": 11.811, "scale": "down",
                                          "spec": json.dumps({"intensity": 0.5})}))
    assert s == 200 and j["ok"], j
    assert j["width"] == w and j["height"] == h, j
    assert os.path.isfile(out) and os.path.getsize(out) > 500
    im = Image.open(out)
    assert im.format == "PNG"


def file_auto():
    raw, w, h = write_raw("auto_in.raw", IMG)
    out = os.path.join(WORK, "auto_out.png")
    s, j = jget(q("/v1/file/auto", **{"in": raw, "out": out, "w": w, "h": h, "fmt": "rgba",
                                      "model": "u2netp", "alpha": "straight"}))
    assert s == 200 and j["ok"] and j["model"] == "u2netp", j
    im = Image.open(out)
    assert im.mode == "RGBA", im.mode
    lo, hi = im.getchannel("A").getextrema()
    assert lo < 10 and hi > 200, (lo, hi)


def file_halftone():
    raw, w, h = write_raw("half_in.raw", IMG)
    out = os.path.join(WORK, "half_out.png")
    s, j = jget(q("/v1/file/fx/halftone", **{"in": raw, "out": out, "w": w, "h": h, "fmt": "rgba",
                                             "kind": "dot",
                                             "params": json.dumps({"spacing_mm": 3.0, "pixels_per_mm": 4})}))
    assert s == 200 and j["ok"], j
    assert os.path.isfile(out) and os.path.getsize(out) > 500


def plugins_api():
    s, j = jget("/v1/plugins")
    assert s == 200 and j["ok"], j
    assert j.get("source") == "plugins", j.get("source")
    assert j.get("plugins_dir") and os.path.isdir(j["plugins_dir"]), j.get("plugins_dir")
    ff = [i for i in j["items"] if i["id"] == "fx.filters"][0]
    assert ff.get("dir") and os.path.isfile(ff.get("manifest") or ""), ff
    ids = [i["id"] for i in j["items"]]
    assert "fx.filters" in ids and "ps.bridge" in ids, ids
    assert all(i["enabled"] for i in j["items"] if i["available"]), j["items"]
    assert all(not i["enabled"] for i in j["items"] if not i["available"]), j["items"]

    # 关掉 fx.filters，其余保持
    cfg = {"enabled": {i["id"]: i["enabled"] for i in j["items"]}}
    cfg["enabled"]["fx.filters"] = False
    s, hdr, b = req("/v1/plugins", json.dumps(cfg).encode(), "application/json")
    assert s == 200, (s, b[:200])
    j2 = json.loads(b)
    assert j2["saved"]["enabled"]["fx.filters"] is False, j2["saved"]
    assert j2["enabled_count"] == j["enabled_count"] - 1, (j["enabled_count"], j2["enabled_count"])
    assert os.path.isfile(os.path.join(WORK, "plugins.json"))

    # 未实现的插件不许被打开（当前没有这类插件时，靠上面 available 断言兜底）
    unavail = [i["id"] for i in j["items"] if not i["available"]]
    if unavail:
        cfg["enabled"][unavail[0]] = True
        s, hdr, b = req("/v1/plugins", json.dumps(cfg).encode(), "application/json")
        assert s == 200, (s, b[:200])
        assert json.loads(b)["saved"]["enabled"][unavail[0]] is False

    # 未知插件 id 必须 400，而不是静默丢弃
    s, hdr, b = req("/v1/plugins", json.dumps({"enabled": {"nope.x": True}}).encode(), "application/json")
    assert s == 400 and b"unknown plugin" in b, (s, b[:200])

    # 非 JSON 一律 415
    s, hdr, b = req("/v1/plugins", b"x", "text/plain")
    assert s == 415, s


def endpoint_file():
    # 插件面板靠这份文件找端口：默认端口被占时后端会往后挪，文件必须写实际端口
    p = os.path.join(WORK, "endpoint.json")
    assert os.path.isfile(p), "endpoint.json missing"
    j = json.loads(open(p, encoding="utf-8").read())
    assert j["port"] == int(BASE.rsplit(":", 1)[1]), j


def file_guards():
    # 尺寸不符的 raw 必须 400，不能拿半张图去算
    bad = os.path.join(WORK, "bad.raw")
    with open(bad, "wb") as f:
        f.write(b"\x00" * 64)
    s, hdr, b = req(q("/v1/file/fx/style", **{"in": bad, "out": os.path.join(WORK, "x.png"),
                                             "w": 100, "h": 100, "fmt": "rgba", "name": "flat"}))
    assert s == 400 and b"size mismatch" in b, (s, b[:200])
    # 不存在的输入
    s, hdr, b = req(q("/v1/file/auto", **{"in": os.path.join(WORK, "nope.raw"),
                                          "out": os.path.join(WORK, "y.png"), "w": 8, "h": 8, "fmt": "rgba"}))
    assert s == 400 and b"not found" in b, (s, b[:200])
    # 缺 out 参数
    raw, w, h = write_raw("noout.raw", IMG)
    s, hdr, b = req(q("/v1/file/fx/style", **{"in": raw, "w": w, "h": h, "fmt": "rgba", "name": "flat"}))
    assert s == 400 and b"missing 'out'" in b, (s, b[:200])


if __name__ == "__main__":
    sys.exit(main())
