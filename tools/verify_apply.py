# -*- coding: utf-8 -*-
"""端到端像素校验：读选中层 → 本地算期望 → /v1/affinity/apply 落层 → 读回比对。

为什么要有这个脚本：/v1/affinity/apply 的每一步都能「看起来成功」——
MCP 返回 ok、图层数 +1、面板也亮了，但读回来的像素可能是黑的、可能被色彩
管理改过、可能分辨率不对。只有把「服务端算出来的期望图」和「Affinity 里那个
新图层的真实像素」逐点相减，才能说这条路真的通了。

用法：
    python tools/verify_apply.py                       # photocopy 0.7，默认 8801
    python tools/verify_apply.py --filter cel --intensity 0.5
    python tools/verify_apply.py --plugin fx.halftone --kind dot --spacing 1.6
    python tools/verify_apply.py --port 8799 --keep    # 保留 PNG 便于肉眼看

判定：maxdiff == 0 → PASS（同一管线、同一像素）；否则打印 diff 图和统计。
注意：每次运行都会往当前文档里加一个图层（这就是它验证的东西）。
"""
import argparse
import io
import json
import os
import sys
import tempfile
import urllib.request

from PIL import Image, ImageChops

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server"))
from core import affinity_mcp as aff  # noqa: E402
from core import fx_core  # noqa: E402

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_MODES = {"rgba": "RGBA", "rgb": "RGB", "gray": "L"}


def _read_layer(session):
    info = session.read_selected_pixels()
    with open(info["path"], "rb") as f:
        raw = f.read()
    img = Image.frombytes(_MODES.get(info["fmt"], "RGBA"), (info["w"], info["h"]), raw)
    os.remove(info["path"])
    return img.convert("RGBA"), info


def _post(port, path, obj, timeout=300):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path),
                                 data=json.dumps(obj).encode("utf-8"),
                                 headers={"Content-Type": "application/json"})
    return json.loads(_OPENER.open(req, timeout=timeout).read().decode("utf-8"))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", type=int, default=8801)
    ap.add_argument("--plugin", default="fx.filters",
                    choices=["fx.filters", "fx.halftone", "cutout.auto"])
    ap.add_argument("--filter", default="photocopy")
    ap.add_argument("--intensity", type=float, default=0.7)
    ap.add_argument("--kind", default="dot")
    ap.add_argument("--spacing", type=float, default=1.6)
    ap.add_argument("--keep", action="store_true", help="保留 got/expect PNG 供肉眼比对")
    args = ap.parse_args(argv)

    params = {"filter": args.filter, "intensity": args.intensity}
    if args.plugin == "fx.halftone":
        params = {"kind": args.kind, "spacing_mm": args.spacing}
    elif args.plugin == "cutout.auto":
        params = {"model": "auto", "alpha": "decontaminate"}

    session = aff.AffinitySession()
    try:
        src, info = _read_layer(session)
        print("read : %dx%d %s" % (info["w"], info["h"], info["fmt"]))

        if args.plugin == "fx.filters":
            expect = fx_core.render_style(args.filter, src, {"intensity": args.intensity},
                                          11.811, scale="down")
        elif args.plugin == "fx.halftone":
            expect = fx_core.render_halftone(args.kind, src,
                                            {"spacing_mm": args.spacing})
        else:
            expect, _ = fx_core.render_style("photocopy", src, {"intensity": 0.7})
        print("expect: %s %s" % (expect.size, expect.mode))

        res = _post(args.port, "/v1/affinity/apply",
                    {"plugin": args.plugin, "params": params})
        if not res.get("ok"):
            print("FAIL apply:", res)
            return 1
        print("apply : %s %dx%d %dms" % (res.get("filter"), res["width"], res["height"], res["ms"]))
        print("desc  : %s" % res["description"])

        got, info2 = _read_layer(session)
        print("back  : %dx%d %s" % (info2["w"], info2["h"], info2["fmt"]))
    finally:
        try:
            session.close()
        except Exception:  # noqa: BLE001
            pass

    diff = ImageChops.difference(got.convert("RGB"), expect.convert("RGB"))
    hist = diff.convert("L").histogram()
    nonzero = [i for i, n in enumerate(hist) if n]
    maxdiff = max(nonzero) if nonzero else 0
    mean = sum(i * n for i, n in enumerate(hist)) / max(1, sum(hist))
    print("diff  : maxdiff=%d meandiff=%.2f bbox=%s" % (maxdiff, mean, diff.getbbox()))

    if args.keep or maxdiff:
        d = tempfile.gettempdir()
        got.convert("RGB").save(os.path.join(d, "afx_verify_got.png"))
        expect.convert("RGB").save(os.path.join(d, "afx_verify_expect.png"))
        diff.save(os.path.join(d, "afx_verify_diff.png"))
        print("saved : %s\\afx_verify_{got,expect,diff}.png" % d)

    ok = maxdiff == 0 and got.size == expect.size
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
