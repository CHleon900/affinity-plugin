# -*- coding: utf-8 -*-
"""select_core.py — PS 式「点哪抠哪」两步流程（core 层）。

底层完全复用 LEON 的 selectcut.py（SAM2 点提示 + BiRefNet 柔边 + GrabCut）。
本文件只负责：把 HTTP 的点击/框/引擎参数翻译成 selectcut 的调用，并把
byte → PIL 的转换收在一处，方便以后单独对拍。

坐标系约定：clicks / box 一律是「原图像素坐标」，与 SDK 端 getBitmap 得到的
像素坐标同一口径；缩放交给 selectcut 内部（PREVIEW_WORK=1024）。
"""
import io
import os
import tempfile

from PIL import Image

from . import tools_bridge

ENGINES = ("sam2", "soft", "grab")


def _save_temp(path_hint, data):
    ext = os.path.splitext(path_hint or "")[1].lower() or ".png"
    fd, p = tempfile.mkstemp(prefix="aff_fx_", suffix=ext)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    return p


def normalize_prompts(clicks=None, box=None):
    """Accept JSON-ish clicks [[x,y,label], ...] and box [x0,y0,x1,y1]."""
    cs = []
    for c in clicks or []:
        if len(c) < 2:
            continue
        x, y = int(round(float(c[0]))), int(round(float(c[1])))
        label = int(c[2]) if len(c) > 2 else 1
        cs.append((x, y, label))
    bx = None
    if box and len(box) == 4:
        bx = tuple(int(round(float(v))) for v in box)
    return tuple(cs), bx


def preview(image_path, clicks=None, box=None, engine="sam2", model="auto", iters=6):
    if engine not in ENGINES:
        raise ValueError("engine must be one of %s" % (ENGINES,))
    sc = tools_bridge.selectcut()
    cs, bx = normalize_prompts(clicks, box)
    meta, mask = sc.preview_selection(image_path, clicks=cs, box=bx, iters=iters,
                                      model=model if model != "auto" else "birefnet-general-lite",
                                      engine=engine)
    return meta, Image.fromarray(mask)


def commit(image_path, clicks=None, box=None, engine="sam2", model="auto", iters=6):
    if engine not in ENGINES:
        raise ValueError("engine must be one of %s" % (ENGINES,))
    sc = tools_bridge.selectcut()
    cs, bx = normalize_prompts(clicks, box)
    rgba_png, mask_png, meta = sc.cutout_from_clicks(
        image_path, clicks=cs, box=bx, iters=iters,
        model=model if model != "auto" else "birefnet-general-lite", engine=engine)
    return Image.open(io.BytesIO(rgba_png)), Image.open(io.BytesIO(mask_png)), meta


def with_uploaded_bytes(data, filename_hint, fn):
    """Run fn(path) with a temp file holding data, then always clean up."""
    p = _save_temp(filename_hint, data)
    try:
        return fn(p)
    finally:
        try:
            os.unlink(p)
        except OSError:
            pass


def save_upload(data, filename_hint):
    return _save_temp(filename_hint, data)
