#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""effect_server.py — Affinity 插件效果后端（M1）。

传输层只做三件事：HTTP 解析、串行排队、把 core 的 PIL 结果编码成响应。
任何像素逻辑都在 core/ 里，任何模型都只由 core 加载；本文件不 import numpy。

为什么是串行队列而不是线程池：
  birefnet-general 单次推理内存峰值约 4.4GB，并发跑两个会直接把 16GB 机器打爆。
  这里所有重活进同一个 worker 线程，天然保证「同一时刻只有一个推理在跑」，
  多开几个插件窗口也不会互相挤爆。

端点（全部 /v1 前缀，便于以后换语言实现而不动插件层）：
  GET  /health
  GET  /v1/ping                      插件侧连通性探测（不排队、不碰模型）
  GET  /v1/models
  GET  /v1/fx
  GET  /v1/file/auto                 ?in=<raw.rgba>&out=<png>&w=&h=&fmt=rgba&model=&alpha=
  GET  /v1/file/fx/style             ?in=&out=&w=&h=&fmt=rgba&name=photocopy&ppm=&scale=&spec=
  GET  /v1/file/fx/halftone          ?in=&out=&w=&h=&fmt=rgba&kind=dot&params=
  GET  /v1/file/select/commit        ?in=&out=&w=&h=&fmt=rgba&clicks=&box=&engine=
  POST /v1/auto                      ?model=auto&alpha=decontaminate&trim=0&max_side=0&format=png|json
  POST /v1/select/preview            ?clicks=x,y,label;...&box=x0,y0,x1,y1&engine=sam2&iters=6
  POST /v1/select/commit             同上，返回 RGBA PNG
  POST /v1/fx/style/<name>           ?ppm=300&spec={"intensity":0.6}
  POST /v1/fx/halftone/<kind>        ?params={"spacing_mm":1.6,"angle":45}
  POST /v1/batch                     JSON {"images":[b64,...],"model":"auto","alpha":"straight"}
  GET  /v1/plugins                   插件清单 + 启停状态（与 Affinity 内宿主共用 catalog.json）
  POST /v1/plugins                   JSON {"enabled":{pluginId:bool}} → 写 config/plugins.json
  GET  /v1/jobs/<id>  /v1/jobs/<id>/result
  任意 POST 加 ?async=1 → 202 {job_id}，适用于 40s 级的大图/质量档

请求体：二进制图片字节（PNG/JPG/WEBP 均可），Content-Type 用 image/* 或
application/octet-stream。坐标一律为「原图像素」。

/v1/file/* 是给 Affinity 插件用的「文件传输」通道（M2 PoC 实测需要）：
  SDK 的 HttpRequest 只有 setHeaderValue/do/doAsync，**没有设置请求体的 API**
  （JSLib/network.js 全文实证），所以插件无法 POST 像素。两边都在同一台机器上，
  就改成「插件把像素写成 raw 文件 + GET 传路径，服务读文件、写 PNG、回 JSON」。
  raw 格式 = 紧密排列的 8bit 通道，fmt=rgba|rgb|gray，行序自上而下，无行对齐填充。
  输出固定写 PNG（插件用 Bitmap.loadFromFile 直接吃）。
"""
import argparse
import base64
import io
import json
import os
import queue
import socket
import sys
import threading
import time
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

def _root_dir():
    """插件根：打包后用 AFFINITY_PLUGIN_ROOT 指定，源码运行按 __file__ 推。"""
    r = os.environ.get("AFFINITY_PLUGIN_ROOT")
    if r:
        return os.path.abspath(r)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _server_dir():
    if os.environ.get("AFFINITY_PLUGIN_ROOT"):
        return os.path.join(_root_dir(), "server")
    return os.path.dirname(os.path.abspath(__file__))



def _strip_numba_cache():
    """把 njit(cache=True) 的 cache 参数摘掉（JIT 照开，只是不落磁盘）。

    两种场合用得上：①PyInstaller 冻结后 numba 找不到源文件定位器
    （RuntimeError: cannot cache function '_make_tree': no locator available）；
    ②连一个可写缓存目录都拿不到时（见 _prepare_numba_cache）。
    """
    try:
        import numba

        orig = numba.njit

        def njit(*args, **kwargs):
            kwargs.pop("cache", None)
            return orig(*args, **kwargs)

        numba.njit = njit
    except Exception:  # numba 缺失时不影响只有滤镜/无抠图的用法
        pass


def _pick_numba_cache_dir():
    """找一个真能写文件的 numba 缓存目录；都不行返回 None。

    为什么必须自己挑：numba 默认把 @njit(cache=True) 的产物写在**源码旁边**的
    __pycache__（如 site-packages\\pymatting\\util\\__pycache__）。只要那个位置
    不可写（装在 Program Files / 只读挂载 / 受限令牌 / 应用沙箱），tempfile 就会
    撞上 CPython 的一个死循环：Windows 上 _os.open 抛 PermissionError，
    tempfile 用 os.access(dir, W_OK) 判「目录可写」——它只看只读属性、不看 ACL，
    于是判成可写 → continue → 换名重试，永远退不出来。实测该线程 steady 吃满
    半个核（50% CPU）且永不结束，整个 warm 线程就此报废。
    所以这里改成「产品自己的 cache 目录优先」，把缓存从只读位置搬走。
    """
    import tempfile

    root = _root_dir()                                        # 插件根（打包时由环境变量指定）
    local = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    cands = [
        os.path.join(root, "cache", "numba"),
        os.path.join(local, "affinity-plugin", "numba"),
        os.path.join(tempfile.gettempdir(), "affinity-plugin-numba"),
    ]
    for d in cands:
        try:
            os.makedirs(d, exist_ok=True)
            with tempfile.TemporaryFile(dir=d):
                pass
            return d
        except OSError:
            continue
    return None


def _prepare_numba_cache():
    """在 import numba / pymatting 之前定好缓存目录（numba 只在 import 时读 env）。"""
    want = _pick_numba_cache_dir()
    cur = os.environ.get("NUMBA_CACHE_DIR")
    if cur:
        # 外部已经指定：只有它真的写得进去才认，否则覆盖——不然就是上面那个死循环。
        try:
            import tempfile

            os.makedirs(cur, exist_ok=True)
            with tempfile.TemporaryFile(dir=cur):
                pass
        except OSError:
            cur = None
    if not cur and want:
        os.environ["NUMBA_CACHE_DIR"] = want
    elif not want and not cur:
        # 连临时目录都写不进：退化成「不落磁盘缓存」，绝不让它去撞死循环。
        _strip_numba_cache()
    if getattr(sys, "frozen", False):
        _strip_numba_cache()


_prepare_numba_cache()

NUMBA_CACHE_DIR = os.environ.get("NUMBA_CACHE_DIR") or "(磁盘缓存已关闭)"

from core import (ascii_core, cutout_core, fx_core, plugin_packs, plugins_core, presets,  # noqa: E402
                  select_core, tool_signature, ui_geometry)

VERSION = "1.0.0"
MAX_BODY = int(os.environ.get("AFFINITY_FX_MAX_BODY", str(256 * 1024 * 1024)))
TOKEN = os.environ.get("AFFINITY_FX_TOKEN", "")


# --------------------------------------------------------------------------- queue
class Serial:
    """Single-worker queue: every heavy call is serialized, result handed back by Event."""

    def __init__(self):
        self.q = queue.Queue()
        self.pending = 0
        self.running = None
        self._lock = threading.Lock()
        threading.Thread(target=self._loop, name="affinity-worker", daemon=True).start()

    def _loop(self):
        while True:
            item = self.q.get()
            if item is None:
                return
            fn, box = item
            with self._lock:
                self.pending -= 1
                self.running = getattr(fn, "__name__", "job")
            try:
                box["value"] = fn()
                box["ok"] = True
            except Exception as e:  # noqa: BLE001 - 错误要原样回给调用方
                box["ok"] = False
                box["exc"] = e            # 保留原异常类型：400/415 不能被包装成 500
                box["error"] = "%s: %s" % (type(e).__name__, e)
                box["trace"] = traceback.format_exc(limit=6)
            finally:
                with self._lock:
                    self.running = None
                box["event"].set()

    def submit(self, fn, wait=True, timeout=1800.0):
        box = {"event": threading.Event(), "ok": False}
        with self._lock:
            self.pending += 1
        self.q.put((fn, box))
        if not wait:
            return box
        if not box["event"].wait(timeout):
            raise TimeoutError("queue timeout after %.0fs (still running)" % timeout)
        if not box["ok"]:
            exc = box.get("exc")
            if exc is not None:
                raise exc
            raise RuntimeError(box.get("error", "unknown error"))
        return box

    def status(self):
        with self._lock:
            return {"pending": self.pending, "running": self.running}


SERIAL = Serial()
JOBS = {}
JOBS_LOCK = threading.Lock()


# --------------------------------------------------------------------------- helpers
def parse_json_param(qs, key, default):
    raw = (qs.get(key) or [""])[0]
    if not raw:
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError as e:
        raise ValueError("%s is not valid JSON: %s" % (key, e))


def parse_bool(qs, key, default=False):
    raw = (qs.get(key) or [""])[0].lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


def parse_int(qs, key, default=0):
    raw = (qs.get(key) or [""])[0]
    try:
        return int(raw) if raw else default
    except ValueError:
        raise ValueError("%s must be an integer" % key)


def parse_clicks(qs):
    raw = (qs.get("clicks") or [""])[0]
    clicks = []
    for part in raw.split(";"):
        part = part.strip()
        if not part:
            continue
        nums = [x for x in part.replace(" ", "").split(",") if x != ""]
        clicks.append([float(n) for n in nums])
    box = None
    raw_box = (qs.get("box") or [""])[0]
    if raw_box:
        box = [float(x) for x in raw_box.replace(" ", "").split(",") if x != ""]
    return clicks, box


def png_bytes(img, fmt="PNG"):
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def open_image(data):
    img = Image.open(io.BytesIO(data))
    img.load()
    return img


RAW_MODES = {"rgba": ("RGBA", 4), "rgb": ("RGB", 3), "gray": ("L", 1), "l": ("L", 1)}


def read_image_path(path, qs):
    """Read an image from disk. fmt=rgba|rgb|gray reads a raw planar-free buffer, else any PIL format."""
    if not path:
        raise ValueError("missing 'in' path")
    if not os.path.isfile(path):
        raise ValueError("input file not found: %s" % path)
    fmt = (qs.get("fmt") or [""])[0].lower()
    if fmt in RAW_MODES:
        mode, channels = RAW_MODES[fmt]
        w = parse_int(qs, "w")
        h = parse_int(qs, "h")
        if w <= 0 or h <= 0:
            raise ValueError("raw input needs w and h")
        with open(path, "rb") as f:
            data = f.read()
        need = w * h * channels
        if len(data) != need:
            raise ValueError("raw size mismatch: %d bytes, expected %d (%dx%d %s)"
                             % (len(data), need, w, h, fmt))
        return Image.frombytes(mode, (w, h), data), fmt
    img = Image.open(path)
    img.load()
    return img, "file"


def write_png_path(img, path):
    if not path:
        raise ValueError("missing 'out' path")
    d = os.path.dirname(os.path.abspath(path))
    if d and not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
    img.save(path, format="PNG")
    return os.path.getsize(path)


class Reply:
    def __init__(self, status, body, ctype="application/json; charset=utf-8", extra=None):
        self.status = status
        self.body = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.ctype = ctype
        self.extra = extra or {}


# --------------------------------------------------------------------------- operations
def op_auto(body, qs):
    img = open_image(body)
    alpha = (qs.get("alpha") or ["decontaminate"])[0]
    model = (qs.get("model") or ["auto"])[0]
    trim = parse_bool(qs, "trim")
    max_side = parse_int(qs, "max_side")
    out, used = cutout_core.cutout_image(
        img, model=model, alpha_mode=alpha,
        decon_max_side=parse_int(qs, "decon_max_side", 1600),
        max_side=max_side or None, trim=trim)
    if (qs.get("format") or ["png"])[0] == "json":
        return Reply(200, {
            "ok": True, "model": used, "alpha": alpha,
            "width": out.width, "height": out.height,
            "png_b64": base64.b64encode(png_bytes(out)).decode("ascii"),
        })
    return Reply(200, png_bytes(out), "image/png",
                 {"X-Affinity-Model": used, "X-Affinity-Alpha": alpha})


def op_select_preview(body, qs):
    clicks, box = parse_clicks(qs)
    engine = (qs.get("engine") or ["sam2"])[0]
    model = (qs.get("model") or ["auto"])[0]

    def run(path):
        return select_core.preview(path, clicks, box, engine=engine, model=model,
                                   iters=parse_int(qs, "iters", 6))

    meta, mask = select_core.with_uploaded_bytes(body, ".png", run)
    payload = {"ok": True, "engine": engine, "meta": meta,
               "mask_b64": base64.b64encode(png_bytes(mask)).decode("ascii"),
               "mask_width": mask.width, "mask_height": mask.height}
    return Reply(200, payload)


def op_select_commit(body, qs):
    clicks, box = parse_clicks(qs)
    engine = (qs.get("engine") or ["sam2"])[0]
    model = (qs.get("model") or ["auto"])[0]

    def run(path):
        return select_core.commit(path, clicks, box, engine=engine, model=model,
                                  iters=parse_int(qs, "iters", 6))

    rgba, mask, meta = select_core.with_uploaded_bytes(body, ".png", run)
    if (qs.get("format") or ["png"])[0] == "json":
        return Reply(200, {"ok": True, "engine": engine, "meta": meta,
                           "png_b64": base64.b64encode(png_bytes(rgba)).decode("ascii"),
                           "mask_b64": base64.b64encode(png_bytes(mask)).decode("ascii")})
    return Reply(200, png_bytes(rgba), "image/png",
                 {"X-Affinity-Engine": engine, "X-Affinity-Meta": json.dumps(meta)[:900]})


def op_fx_style(body, qs, name):
    img = open_image(body)
    spec = parse_json_param(qs, "spec", {})
    # ppm 口径 = 每毫米像素数（一格全家的约定），不是 DPI。
    # 300dpi ≈ 11.81 px/mm；写成 300 会让网点半径放大约 25 倍（实测整幅变巨大圆点）。
    ppm = float((qs.get("ppm") or ["11.811"])[0])
    scale = (qs.get("scale") or ["down"])[0]
    ref = parse_int(qs, "ref_side", 0) or None
    out = fx_core.render_style(name, img, spec, ppm, scale=scale, ref_side=ref)
    return Reply(200, png_bytes(out), "image/png",
                 {"X-Affinity-Filter": "style/" + name,
                  "X-Affinity-Scale": out.info.get("render_scale", scale)})


def op_fx_halftone(body, qs, kind):
    img = open_image(body)
    params = parse_json_param(qs, "params", {})
    out = fx_core.render_halftone(kind, img, params)
    return Reply(200, png_bytes(out), "image/png", {"X-Affinity-Filter": "halftone/" + kind})


def op_batch(body, qs):
    payload = json.loads(body.decode("utf-8"))
    imgs = payload.get("images") or []
    model = payload.get("model", "auto")
    alpha = payload.get("alpha", "straight")
    out = []
    for i, b64 in enumerate(imgs):
        try:
            img = open_image(base64.b64decode(b64))
            res, used = cutout_core.cutout_image(img, model=model, alpha_mode=alpha)
            out.append({"index": i, "ok": True, "model": used,
                        "png_b64": base64.b64encode(png_bytes(res)).decode("ascii")})
        except Exception as e:  # noqa: BLE001
            out.append({"index": i, "ok": False, "error": "%s: %s" % (type(e).__name__, e)})
    return Reply(200, {"ok": True, "count": len(out), "results": out})


OPS = {
    "/v1/auto": op_auto,
    "/v1/select/preview": op_select_preview,
    "/v1/select/commit": op_select_commit,
}


# --------------------------------------------------------------------------- file ops (M2)
def _file_common(qs):
    return (qs.get("in") or [""])[0], (qs.get("out") or [""])[0]


def op_file_auto(qs):
    src, dst = _file_common(qs)
    img, how = read_image_path(src, qs)
    alpha = (qs.get("alpha") or ["decontaminate"])[0]
    model = (qs.get("model") or ["auto"])[0]
    out, used = cutout_core.cutout_image(
        img, model=model, alpha_mode=alpha,
        decon_max_side=parse_int(qs, "decon_max_side", 1600),
        max_side=parse_int(qs, "max_side") or None,
        trim=parse_bool(qs, "trim"))
    size = write_png_path(out, dst)
    return Reply(200, {"ok": True, "model": used, "alpha": alpha, "src": how,
                       "out": dst, "bytes": size, "width": out.width, "height": out.height})


def op_file_fx_style(qs):
    src, dst = _file_common(qs)
    name = (qs.get("name") or [""])[0]
    if not name:
        raise ValueError("missing 'name' (filter), see GET /v1/fx")
    img, how = read_image_path(src, qs)
    spec = parse_json_param(qs, "spec", {})
    ppm = float((qs.get("ppm") or ["11.811"])[0])
    scale = (qs.get("scale") or ["down"])[0]
    ref = parse_int(qs, "ref_side", 0) or None
    t0 = time.time()
    out = fx_core.render_style(name, img, spec, ppm, scale=scale, ref_side=ref)
    size = write_png_path(out, dst)
    return Reply(200, {"ok": True, "filter": "style/" + name, "src": how,
                       "out": dst, "bytes": size, "width": out.width, "height": out.height,
                       "render_scale": out.info.get("render_scale", scale),
                       "ms": int((time.time() - t0) * 1000)})


def op_file_fx_halftone(qs):
    src, dst = _file_common(qs)
    kind = (qs.get("kind") or ["dot"])[0]
    img, how = read_image_path(src, qs)
    params = parse_json_param(qs, "params", {})
    t0 = time.time()
    out = fx_core.render_halftone(kind, img, params)
    size = write_png_path(out, dst)
    return Reply(200, {"ok": True, "filter": "halftone/" + kind, "src": how,
                       "out": dst, "bytes": size, "width": out.width, "height": out.height,
                       "ms": int((time.time() - t0) * 1000)})


def op_file_select_commit(qs):
    src, dst = _file_common(qs)
    clicks, box = parse_clicks(qs)
    engine = (qs.get("engine") or ["sam2"])[0]
    model = (qs.get("model") or ["auto"])[0]
    if not os.path.isfile(src):
        raise ValueError("input file not found: %s" % src)
    rgba, mask, meta = select_core.commit(src, clicks, box, engine=engine, model=model,
                                          iters=parse_int(qs, "iters", 6))
    size = write_png_path(rgba, dst)
    mask_path = ""
    if (qs.get("mask_out") or [""])[0]:
        mask_path = (qs.get("mask_out") or [""])[0]
        write_png_path(mask, mask_path)
    return Reply(200, {"ok": True, "engine": engine, "src": "file", "out": dst,
                       "mask_out": mask_path, "bytes": size, "meta": meta})


FILE_OPS = {
    "/v1/file/auto": op_file_auto,
    "/v1/file/fx/style": op_file_fx_style,
    "/v1/file/fx/halftone": op_file_fx_halftone,
    "/v1/file/select/commit": op_file_select_commit,
}


# --------------------------------------------------------------------------- affinity MCP (M4)
# 与上面 /v1/file/* 的区别：那条路要用户在 Affinity 里跑一次脚本把像素送出来；
# 这条路是「后端主动拨号」——用 Affinity 3.2+ 自带的本地 MCP（127.0.0.1:6767）
# 让脚本引擎直接读当前选区像素、跑完效果再把 PNG 落成新图层（非破坏）。
# 沙箱：MCP 脚本只能写桌面根目录，所以像素往返走桌面临时文件，用完即删。
_AFF = {"session": None}
_AFF_LOCK = threading.Lock()


def _aff_reset():
    s = _AFF.pop("session", None)
    if s is not None:
        try:
            s.close()
        except Exception:  # noqa: BLE001
            pass


def _aff_call(fn):
    with _AFF_LOCK:
        s = _AFF.get("session")
        if s is None:
            from core import affinity_mcp as aff
            # 宿主窗口没出来之前不要开会话：那时 execute_script 会把 Affinity 搞崩
            # （见 _warm_affinity 的说明）。宁可让调用方拿到一句「还在启动」。
            if not aff.ui_ready(max_wait=0.0):
                raise RuntimeError("Affinity 还在启动，脚本引擎没就绪，等窗口出来再点")
            s = aff.AffinitySession()
            _AFF["session"] = s
        try:
            return fn(s)
        except Exception:  # noqa: BLE001
            # 会话级错误（脚本引擎重启 / 连接断）→ 丢弃，下次重建
            _aff_reset()
            raise


def op_affinity_status(qs):
    from core import affinity_mcp as aff
    pr = aff.probe()
    if not pr.get("listening"):
        return Reply(200, {"ok": True, "mcp": "down",
                           "hint": "Affinity 没在运行（或 MCP 6767 未监听）"})
    st = _aff_call(lambda s: s.status())
    out = {"ok": True, "mcp": "up"}
    out.update(st)
    return Reply(200, out)


def _aff_make_out(session, png_img, stamp):
    """把结果 PNG 写到桌面根目录（MCP 脚本能读到的唯一位置）。"""
    st = session.status()
    desktop = (st.get("desktop") or "").rstrip("\\/")
    if not desktop:
        raise ValueError("Affinity 没报告桌面路径，无法回传结果图")
    path = os.path.join(desktop, "afxp_out_%s.png" % stamp)
    png_img.save(path, "PNG")
    return path


# ---- 效果登记表：让「效果层」能反复调，而不是一次烧死 ---------------------
# 每条记录 = 一个真实存在于文档里的像素层：
#   {id, doc(会话uuid), node(节点id), src(源像素快照png), recipe, w, h, label, ts}
# 「重调」= 用 src 重新渲染 → createReplaceBitmap 原地换像素（图层不增、nodeId 不变）
_EFFECTS = {"data": None}


def _fx_cache_dir():
    d = os.path.join(_server_dir(), "cache")
    os.makedirs(os.path.join(d, "affinity_src"), exist_ok=True)
    return d


def _fx_registry_path():
    return os.path.join(_fx_cache_dir(), "affinity_effects.json")


def _fx_load():
    if _EFFECTS["data"] is None:
        try:
            with open(_fx_registry_path(), "r", encoding="utf-8") as f:
                _EFFECTS["data"] = json.load(f)
        except (OSError, ValueError):
            _EFFECTS["data"] = {"effects": {}}
    return _EFFECTS["data"]


def _fx_save():
    data = _fx_load()
    try:
        with open(_fx_registry_path(), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
    except OSError:
        pass


def _fx_new_id():
    return "eff_%s" % uuid.uuid4().hex[:12]


def _aff_render(plugin, params, img, preview=False):
    """插件分发：返回 (out_image, head_label)。apply / adjust / preview 共用。"""
    if plugin == "fx.filters":
        name = params.get("filter") or params.get("name")
        if not name:
            raise ValueError("fx.filters 需要 params.filter（见 GET /v1/fx）")
        spec = params.get("spec")
        if spec is None:
            spec = {k: v for k, v in params.items()
                    if k not in ("filter", "name", "ppm", "scale", "ref_side")}
        kw = {}
        if preview:
            kw["ref_side"] = int(params.get("ref_side", 512) or 0) or None
        out = fx_core.render_style(name, img, spec, float(params.get("ppm", 11.811)),
                                   scale=params.get("scale", "down"), **kw)
        return out, "fx·%s" % name
    if plugin == "fx.halftone":
        p = dict(params)
        kind = p.pop("kind", "dot")
        return fx_core.render_halftone(kind, img, p), "halftone·%s" % kind
    if plugin == "cutout.auto":
        out, used = cutout_core.cutout_image(
            img, model=params.get("model", "auto"),
            alpha_mode=params.get("alpha", "decontaminate"))
        return out, "cutout·%s" % used
    raise ValueError("unknown plugin: %r" % plugin)


def op_affinity_apply(body, qs):
    """POST /v1/affinity/apply  JSON {plugin, params, name, as_layer}

    流程：MCP 读选中图层像素 → 桌面 raw → 本服务跑 core → 桌面 png
          → MCP 落成新图层（userDescription 里写配方，可解析回参数）
    """
    from core import affinity_mcp as aff
    try:
        req = json.loads(body.decode("utf-8")) if body else {}
    except Exception:  # noqa: BLE001
        return Reply(400, {"error": "bad json"})
    # 同一个效果再按一次「应用」= 原地改参数，而不是再叠一层新的。
    # effect_id 可能被面板塞在顶层，也可能混在 params 里（JS 侧就是这么塞的），两处都认。
    if isinstance(req, dict):
        params0 = req.get("params") or {}
        eid0 = req.get("effect_id") or (params0.get("effect_id") if isinstance(params0, dict) else None)
        if eid0:
            clean = {k: v for k, v in params0.items() if k != "effect_id"} if isinstance(params0, dict) else {}
            payload = {"id": eid0, "params": clean, "plugin": req.get("plugin")}
            return op_affinity_adjust(json.dumps(payload, ensure_ascii=False).encode("utf-8"), "")
    plugin = str(req.get("plugin") or "fx.filters")
    params = req.get("params") or {}
    preset_id = str(req.get("preset") or "")
    if preset_id and not presets.get(preset_id):
        return Reply(400, {"error": "unknown preset: %s" % preset_id})
    overrides = req.get("overrides") or {}
    as_layer = req.get("as_layer", True)
    fresh = bool(req.get("fresh"))          # true = 强制新建一层（不接管已有效果）
    # 先探一下 Affinity 的本地 MCP 在不在：不在就直接回一句人话，
    # 别让连接异常冒成 InvalidURL / traceback（面板会把整段错误显示给用户）。
    if not aff.probe().get("listening"):
        return Reply(503, {"error": "没连上 Affinity：先打开 Affinity（本地 MCP ::1:6767 需在运行）",
                           "hint": "open-affinity"})
    t0 = time.time()

    def work(session):
        info = session.read_selected_pixels()
        mode = {"rgba": "RGBA", "rgb": "RGB", "gray": "L"}.get(info.get("fmt"), "RGBA")
        with open(info["path"], "rb") as f:
            raw = f.read()
        img = Image.frombytes(mode, (info["w"], info["h"]), raw)
        if mode != "RGBA":
            img = img.convert("RGBA")

        # 预设 = 一串步骤；像素类参数按这张图的宽度缩放（1500px 标定）
        if preset_id:
            steps = presets.steps_for(preset_id, max(info["w"], info["h"]), overrides)
            # 图层名用英文滤镜名拼（中文写进 Affinity 元数据会被 mangle 成「?」）
            head_name = " → ".join(s["params"].get("filter") or "" for s in steps)
        else:
            steps = [{"plugin": plugin, "params": dict(params)}]
            head_name = params.get("filter") or params.get("kind") or ""
        doc = info.get("docUuid") or ""
        sel_node = info.get("nodeId") or ""
        eid, rec = (None, None) if fresh else _fx_by_node(doc, sel_node)
        # 选中层已经是效果层 → 把新滤镜接在它后面（PS 滤镜库那样一条链），
        # 源像素仍是这条链最初的那张快照，所以反复叠加也不会越糊越偏。
        if rec:
            chain = _fx_chain(rec) + steps
            src_path = rec.get("src") or ""
            base = Image.open(src_path).convert("RGBA") if os.path.isfile(src_path) else img
            if not os.path.isfile(src_path):
                chain = list(steps)
            out = _fx_render_chain(chain, base)
            names = _fx_names(chain)
            stamp = "%d_%d" % (int(time.time() * 1000), os.getpid())
            png_path = _aff_make_out(session, out, stamp)
            recipe = {"plugin": plugin, "name": " → ".join(names),
                      "params": ({"preset": preset_id} if preset_id else dict(params)),
                      "preset": preset_id, "src": "", "w": info["w"], "h": info["h"],
                      "fmt": info["fmt"]}
            desc = aff.build_description(recipe)
            try:
                session.replace_png(rec.get("doc"), rec["node"], png_path, desc)
            finally:
                for q in (info["path"], png_path):
                    try:
                        if q and os.path.isfile(q):
                            os.remove(q)
                    except OSError:
                        pass
            rec.update({"chain": chain, "plugin": plugin,
                        "params": ({"preset": preset_id} if preset_id else dict(params)),
                        "preset": preset_id,
                        "label": " → ".join(names), "desc": desc, "ts": int(time.time())})
            _fx_save()
            return {"ok": True, "plugin": plugin, "filter": " → ".join(names),
                    "width": out.width, "height": out.height,
                    "src_w": info["w"], "src_h": info["h"],
                    "doc": info.get("docName", ""), "as_layer": True,
                    "description": desc, "effect_id": eid, "node_id": rec["node"],
                    "stacked": len(chain), "steps": names, "chained": True,
                    "ms": int((time.time() - t0) * 1000)}

        chain = list(steps)
        out = _fx_render_chain(chain, img)
        names = _fx_names(chain)
        stamp = "%d_%d" % (int(time.time() * 1000), os.getpid())
        png_path = _aff_make_out(session, out, stamp)
        recipe = {"plugin": plugin, "name": head_name,
                  "params": ({"preset": preset_id} if preset_id else params),
                  "preset": preset_id, "src": "", "w": info["w"], "h": info["h"],
                  "fmt": info["fmt"]}
        desc = aff.build_description(recipe)
        node_id = None
        try:
            if as_layer:
                added = session.add_png_layer(png_path, desc)
                node_id = added.get("nodeId")
        finally:
            # 桌面上的临时文件由本进程（Python）删，别指望脚本引擎的 fs 沙箱承诺：
            # 实测 File.delete 不存在、promises.remove 是异步的，删不干净会堆桌面
            for p in (info["path"], png_path):
                try:
                    if p and os.path.isfile(p):
                        os.remove(p)
                except OSError:
                    pass
        # 存源像素快照 + 登记效果：之后调参就能从这个快照重算，不变形不叠影
        effect_id = None
        head = " → ".join(names)
        if as_layer and node_id is not None:
            try:
                effect_id = _fx_register(
                    info, node_id, img, plugin,
                    ({"preset": preset_id} if preset_id else params), head, desc,
                    chain=chain)
            except Exception:  # noqa: BLE001  登记失败不影响出图
                traceback.print_exc()
        return {"ok": True, "plugin": plugin, "filter": " → ".join(names),
                "width": out.width, "height": out.height,
                "src_w": info["w"], "src_h": info["h"],
                "doc": info.get("docName", ""), "as_layer": bool(as_layer),
                "description": desc, "effect_id": effect_id, "node_id": node_id,
                "stacked": len(chain), "steps": names, "chained": False,
                "ms": int((time.time() - t0) * 1000)}

    return Reply(200, _aff_call(work))


def op_affinity_render(qs):
    """GET /v1/affinity/render?spread=0 → 文档整幅 JPEG（面板预览用）。"""
    which = (qs.get("which") or ["spread"])[0]
    idx = parse_int(qs, "spread", 0)

    def work(session):
        st = session.status()
        docs = st.get("documents") or []
        if not docs:
            raise ValueError("Affinity 里没有打开的文档")
        uuid_ = docs[0]["uuid"]
        if which == "selection":
            data = session._bridge.render_selection(uuid_)
        else:
            data = session._bridge.render_spread(uuid_, idx)
        return Reply(200, data, "image/jpeg")

    return _aff_call(work)


# 预览源像素缓存：key=尺寸+前64KB 的哈希 → PIL 图。只留最近 4 张，180 秒过期。
# 拖动滑杆时面板回传 src_key，本服务命中缓存就不再走 Affinity 读像素。
_PREVIEW_SRC = {}
_PREVIEW_TTL = 180.0


def _preview_src_get(key):
    rec = _PREVIEW_SRC.get(key)
    if not rec:
        return None
    if time.time() - rec["t"] > _PREVIEW_TTL:
        _PREVIEW_SRC.pop(key, None)
        return None
    return rec["img"]


def _preview_src_put(img):
    """给「这一张源像素」一个指纹：尺寸 + 前 64KB 内容的哈希。

    拖动滑杆时面板把指纹回传，本服务直接命中缓存、**不再去碰 Affinity**
    （每帧读选区像素要走一次脚本往返，实测 42ms + 17MB 传输，白花钱）。
    """
    import hashlib
    raw = img.tobytes()
    h = hashlib.sha1(("%dx%d" % img.size).encode() + raw[:65536])
    key = h.hexdigest()[:16]
    _PREVIEW_SRC[key] = {"img": img, "t": time.time()}
    while len(_PREVIEW_SRC) > 4:
        oldest = min(_PREVIEW_SRC, key=lambda k: _PREVIEW_SRC[k]["t"])
        _PREVIEW_SRC.pop(oldest, None)
    return key


def op_affinity_preview(body, qs):
    """POST /v1/affinity/preview  JSON {plugin, params, src_id, src_key}

    面板拖滑块时打这个：读选区像素 → 跑 core → 直接回图，文档一点不动。
    ?fmt=json 时回 JSON（含 base64 图与 src_key），给管理器一条命令取回；
    不带 fmt 仍是裸 JPEG（旧调用方不变）。
    预览只算 512 边小图：keep_small=True 不再放大回原尺寸，fast=True 用 BOX 降采样。
    """
    try:
        req = json.loads(body.decode("utf-8")) if body else {}
    except ValueError as e:
        raise ValueError("bad json: %s" % e)
    plugin = str(req.get("plugin") or "fx.filters")
    params = req.get("params") or {}
    src_id = str(req.get("src_id") or "")
    src_key = str(req.get("src_key") or "")
    preset_id = str(req.get("preset") or "")
    if preset_id and not presets.get(preset_id):
        raise ValueError("unknown preset: %s" % preset_id)
    overrides = req.get("overrides") or {}
    want_json = ((qs.get("fmt") or [""])[0] or "").lower() == "json"
    # 没有 Affinity 就别往下走（否则异常会冒成 InvalidURL，面板里显示成一大段 traceback）。
    # 例外：手上已经有「上次读到的选区像素」缓存时，离线也还能预览。
    from core import affinity_mcp as _aff_probe
    if not _aff_probe.probe().get("listening") and not (src_key and _preview_src_get(src_key) is not None):
        return Reply(400, {"ok": False, "error": "没连上 Affinity：先打开 Affinity（本地 MCP ::1:6767 需在运行）",
                           "hint": "无选区 · 请先在 Affinity 选中图片图层"})
    t0 = time.time()

    def work(session):
        tmp_raw = None
        key = ""
        eid = ""
        base_chain = []
        cached = _preview_src_get(src_key) if src_key else None
        if src_id:
            # 已经应用过：预览必须从「源像素快照」算，才能和 commit 出来的结果一致
            rec = (_fx_load().get("effects") or {}).get(src_id)
            if not rec or not os.path.isfile(rec.get("src") or ""):
                raise ValueError("预览源丢了（id=%s）" % src_id)
            img = Image.open(rec["src"]).convert("RGBA")
            eid = src_id
            base_chain = _fx_chain(rec)
        elif cached is not None:
            img = cached
        else:
            info = session.read_selected_pixels()
            tmp_raw = info["path"]
            mode = {"rgba": "RGBA", "rgb": "RGB", "gray": "L"}.get(info.get("fmt"), "RGBA")
            with open(info["path"], "rb") as fh:
                img = Image.frombytes(mode, (info["w"], info["h"]), fh.read()).convert("RGBA")
            # 选中的这一层本身是效果层 → 预览要把已有的链一起算上（看到的就是叠加后的样子）
            eid_x, rec_x = _fx_by_node(info.get("docUuid"), info.get("nodeId"))
            if rec_x and os.path.isfile(rec_x.get("src") or ""):
                eid = eid_x
                img = Image.open(rec_x["src"]).convert("RGBA")
                base_chain = _fx_chain(rec_x)
            else:
                key = _preview_src_put(img)
        ref_side = int(params.get("ref_side", 512) or 0) or None
        try:
            if base_chain:
                for c in base_chain:
                    img, _head = _aff_render(c.get("plugin") or "fx.filters",
                                             dict(c.get("params") or {}), img, preview=True)
            if preset_id:
                # 预设预览 = 整串步骤顺跑，和 commit 走同一批渲染器
                # 参数按「实际渲染的长边」缩放：预览渲染 512，就不能拿原图 1920 去算
                work_edge = min(max(img.size), ref_side or 512)
                for st in presets.steps_for(preset_id, work_edge, overrides):
                    sp = st["params"]
                    nm = sp.get("filter") or "photocopy"
                    spec_p = {k: v for k, v in sp.items() if k != "filter"}
                    img = fx_core.render_style(
                        nm, img, spec_p, 11.811, scale="down", ref_side=ref_side,
                        keep_small=True, fast=True)
                out = img
            elif plugin == "fx.filters":
                name = params.get("filter") or params.get("name") or "photocopy"
                spec = params.get("spec")
                if spec is None:
                    spec = {k: v for k, v in params.items()
                            if k not in ("filter", "name", "ppm", "scale", "ref_side", "src_key")}
                out = fx_core.render_style(
                    name, img, spec, float(params.get("ppm", 11.811)),
                    scale=params.get("scale", "down"), ref_side=ref_side,
                    keep_small=True, fast=True)
            elif plugin == "fx.halftone":
                p = dict(params)
                kind = p.pop("kind", "dot")
                out = fx_core.render_halftone(kind, img, p)
            elif plugin == "cutout.auto":
                out, _ = cutout_core.cutout_image(
                    img, model=params.get("model", "auto"),
                    alpha_mode=params.get("alpha", "decontaminate"))
            else:
                raise ValueError("unknown plugin: %r" % plugin)
        finally:
            try:
                if tmp_raw:
                    os.remove(tmp_raw)
            except OSError:
                pass
        buf = io.BytesIO()
        out.convert("RGB").save(buf, "JPEG", quality=88)
        jpg = buf.getvalue()
        ms = int((time.time() - t0) * 1000)
        if want_json:
            payload = {"ok": True, "image": "data:image/jpeg;base64," + base64.b64encode(jpg).decode("ascii"),
                       "w": out.width, "h": out.height, "ms": ms, "src_key": key or src_key,
                       "src_id": eid, "base": _fx_names(base_chain),
                       "stacked": len(base_chain) + (len(presets.steps_for(preset_id, 1500)) if preset_id else 1)}
            return Reply(200, json.dumps(payload).encode("utf-8"), "application/json")
        return Reply(200, jpg, "image/jpeg",
                     {"x-width": str(out.width), "x-height": str(out.height),
                      "x-ms": str(ms), "x-src-key": key or src_key})

    return _aff_call(work)

# --------------------------------------------------------------------------- ascii.studio (独立插件，矢量通道)
def _op_ascii_build(qs):
    """GET /v1/ascii/build?in=<raw>&w=&h=&fmt=rgba&cfg=<json>&out=<shapes.json>

    daemon 把选中像素写成 raw 后调这条：Python 算 5 种模式的矢量形状，
    落盘 JSON 供 JSLib File.readAll 取回，daemon 在 Affinity 里建可编辑矢量节点。
    """
    src, _dst = _file_common(qs)
    if not os.path.isfile(src):
        raise FileNotFoundError("input file not found: %s" % src)
    cfg = parse_json_param(qs, "cfg", {})
    img, how = read_image_path(src, qs)
    res = ascii_core.build(img, cfg, preview_w=0)
    out = (qs.get("out") or [""])[0] or (src + ".ascii.json")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump({"ok": True, "meta": res["meta"], "shapes": res["shapes"]}, fh, separators=(",", ":"))
    return Reply(200, {"ok": True, "shapes_file": out, "src": how,
                       "meta": res["meta"], "bytes": os.path.getsize(out)})


def _op_ascii_preview(payload):
    """POST /v1/ascii/preview JSON {params, src_key?, image_b64?} → PNG data URL。

    image_b64 用于离线/自测；否则从 Affinity MCP 读当前选区像素（与 fx 预览同源）。
    """
    cfg = payload.get("params") or {}
    b64 = str(payload.get("image_b64") or "")
    src_key = str(payload.get("src_key") or "")
    t0 = time.time()
    if b64:
        raw = base64.b64decode(b64.split(",", 1)[-1])
        img = Image.open(io.BytesIO(raw)).convert("RGBA")
        res = ascii_core.build(img, cfg)
        return Reply(200, {"ok": True, "image": "data:image/png;base64," + res["preview_png_b64"],
                           "meta": res["meta"], "ms": int((time.time() - t0) * 1000)})
    from core import affinity_mcp as _aff_probe
    if not _aff_probe.probe().get("listening") and not (src_key and _preview_src_get(src_key) is not None):
        return Reply(400, {"ok": False, "error": "没连上 Affinity：先打开 Affinity（本地 MCP ::1:6767 需在运行）",
                           "hint": "无选区 · 请先在 Affinity 选中图片图层"})

    def work(session):
        tmp_raw = None
        try:
            cached = _preview_src_get(src_key) if src_key else None
            if cached is not None:
                img = cached
            else:
                info = session.read_selected_pixels()
                tmp_raw = info["path"]
                mode = {"rgba": "RGBA", "rgb": "RGB", "gray": "L"}.get(info.get("fmt"), "RGBA")
                with open(info["path"], "rb") as fh:
                    img = Image.frombytes(mode, (info["w"], info["h"]), fh.read()).convert("RGBA")
            res = ascii_core.build(img, cfg)
            return Reply(200, {"ok": True, "image": "data:image/png;base64," + res["preview_png_b64"],
                               "meta": res["meta"], "ms": int((time.time() - t0) * 1000),
                               "src_key": src_key})
        finally:
            try:
                if tmp_raw:
                    os.remove(tmp_raw)
            except OSError:
                pass
    try:
        return _aff_call(work)
    except Exception as e:  # noqa: BLE001
        # 选区不在/脚本引擎重启等必须回结构化 400，不能让 HTTP 线程断连
        # （前端会把 RemoteDisconnected 误报成「后端未连接」，与底栏真实状态矛盾）。
        msg = str(e) or type(e).__name__
        return Reply(400, {"ok": False, "error": msg,
                           "hint": "无选区 · 请先在 Affinity 选中图片图层" if "选中" in msg else msg})

def _fx_register(info, node_id, src_img, plugin, params, head, desc, chain=None):
    """把「这一层是谁、源像素长什么样、配方是什么」记下来，供后续重调。"""
    eid = _fx_new_id()
    src_path = os.path.join(_fx_cache_dir(), "affinity_src", eid + ".png")
    src_img.save(src_path, "PNG")
    data = _fx_load()
    data.setdefault("effects", {})[eid] = {
        "id": eid,
        "doc": info.get("docUuid") or "",
        "node": int(node_id),
        "src": src_path,
        "plugin": plugin,
        "params": params,
        "chain": chain or [{"plugin": plugin, "params": dict(params)}],
        "label": head,
        "desc": desc,
        "w": info["w"],
        "h": info["h"],
        "fmt": info.get("fmt"),
        "ts": int(time.time()),
    }
    _fx_save()
    return eid


def _fx_drop(eid):
    data = _fx_load()
    rec = data.get("effects", {}).pop(eid, None)
    if rec:
        _fx_save()
        try:
            if os.path.isfile(rec.get("src") or ""):
                os.remove(rec["src"])
        except OSError:
            pass


def _fx_chain(rec):
    """一条效果的滤镜链。老记录只有单步（plugin/params），按单步读。"""
    chain = rec.get("chain") or []
    if not chain:
        chain = [{"plugin": rec.get("plugin") or "fx.filters",
                  "params": dict(rec.get("params") or {})}]
    return [dict(c) for c in chain]


def _fx_names(chain):
    out = []
    for c in chain:
        p = c.get("params") or {}
        out.append(p.get("filter") or p.get("kind") or "fx")
    return out


def _fx_by_node(doc, node):
    """选中的这一层是不是我们登记过的效果层（是 → 接着往上叠）。"""
    if not node:
        return None, None
    for eid, rec in (_fx_load().get("effects") or {}).items():
        if str(rec.get("node")) == str(node) and (not doc or rec.get("doc") == doc):
            return eid, rec
    return None, None


def _fx_render_chain(chain, img, preview=False):
    """按顺序跑完整条链：上一步的结果就是下一步的输入。"""
    out = img
    for c in chain:
        out, _head = _aff_render(c.get("plugin") or "fx.filters",
                                 dict(c.get("params") or {}), out, preview=preview)
    return out


def op_affinity_chain_remove(body, qs):
    """POST /v1/affinity/chain/remove  JSON {id, index} → 摘掉链上某一步并原地重算。"""
    from core import affinity_mcp as aff
    try:
        req = json.loads(body.decode("utf-8")) if body else {}
    except ValueError as e:
        raise ValueError("bad json: %s" % e)
    eid = str(req.get("id") or "")
    if not eid:
        raise ValueError("chain/remove 需要 id")
    t0 = time.time()

    def work(session):
        data = _fx_load()
        rec = (data.get("effects") or {}).get(eid)
        if not rec:
            raise ValueError("没有这个效果（id=%s）" % eid)
        chain = _fx_chain(rec)
        idx = int(req.get("index", len(chain) - 1))
        if len(chain) <= 1:
            raise ValueError("只剩一个滤镜了，要撤就用「撤销这层」")
        if idx < 0 or idx >= len(chain):
            raise ValueError("步骤序号越界：%d" % idx)
        chain.pop(idx)
        src_path = rec.get("src") or ""
        if not os.path.isfile(src_path):
            raise ValueError("源像素快照丢了，只能重新应用")
        out = _fx_render_chain(chain, Image.open(src_path).convert("RGBA"))
        names = _fx_names(chain)
        recipe = {"plugin": rec.get("plugin") or "fx.filters", "name": " → ".join(names),
                  "params": dict(chain[-1].get("params") or {}), "src": "",
                  "w": rec.get("w"), "h": rec.get("h"), "fmt": rec.get("fmt")}
        desc = aff.build_description(recipe)
        stamp = "%d_%d" % (int(time.time() * 1000), os.getpid())
        png_path = _aff_make_out(session, out, stamp)
        try:
            session.replace_png(rec.get("doc"), rec["node"], png_path, desc)
        finally:
            try:
                if os.path.isfile(png_path):
                    os.remove(png_path)
            except OSError:
                pass
        rec.update({"chain": chain, "params": dict(chain[-1].get("params") or {}),
                    "plugin": chain[-1].get("plugin") or rec.get("plugin"),
                    "label": " → ".join(names), "desc": desc, "ts": int(time.time())})
        _fx_save()
        return {"ok": True, "id": eid, "filter": " → ".join(names), "steps": names,
                "stacked": len(chain), "ms": int((time.time() - t0) * 1000)}

    return Reply(200, _aff_call(work))


def op_affinity_effects(qs):
    """GET /v1/affinity/effects?doc=<uuid> → 已登记的效果层（可重调的那些）。"""
    want = (qs.get("doc") or [""])[0]
    data = _fx_load()
    rows = []
    for rec in data.get("effects", {}).values():
        if want and rec.get("doc") != want:
            continue
        rows.append({k: rec.get(k) for k in
                     ("id", "doc", "node", "label", "plugin", "w", "h", "ts")})
    rows.sort(key=lambda r: r.get("ts") or 0, reverse=True)
    return Reply(200, {"ok": True, "count": len(rows), "effects": rows})


def op_affinity_adjust(body, qs):
    """POST /v1/affinity/adjust  JSON {id, params} → 原地重算同一个效果层。

    与 apply 的区别：不新建层、不动别的层，只把这一层的像素换成新参数的结果。
    源像素来自登记表里的快照 —— 反复调也不会「效果叠效果」。
    """
    from core import affinity_mcp as aff
    try:
        req = json.loads(body.decode("utf-8")) if body else {}
    except ValueError as e:
        raise ValueError("bad json: %s" % e)
    eid = str(req.get("id") or "")
    if not eid:
        raise ValueError("adjust 需要 id（apply 返回值里的 effect_id）")
    t0 = time.time()

    def work(session):
        data = _fx_load()
        rec = (data.get("effects") or {}).get(eid)
        if not rec:
            raise ValueError("没有这个效果（id=%s），可能已被删除或换了文档" % eid)
        src_path = rec.get("src") or ""
        if not os.path.isfile(src_path):
            raise ValueError("源像素快照丢了（%s），只能重新应用" % src_path)
        src = Image.open(src_path).convert("RGBA")
        plugin = req.get("plugin") or rec.get("plugin") or "fx.filters"
        chain = _fx_chain(rec)
        idx = int(req.get("index", len(chain) - 1))
        if idx < 0 or idx >= len(chain):
            idx = len(chain) - 1
        step = dict(chain[idx])
        if req.get("plugin"):
            step["plugin"] = req["plugin"]
        sp = dict(step.get("params") or {})
        sp.update(req.get("params") or {})
        step["params"] = sp
        chain[idx] = step
        params = sp
        out = _fx_render_chain(chain, src)
        names = _fx_names(chain)
        head = " → ".join(names)
        recipe = {"plugin": plugin, "name": " → ".join(names),
                  "params": params, "src": "", "w": rec.get("w"), "h": rec.get("h"),
                  "fmt": rec.get("fmt")}
        desc = aff.build_description(recipe)
        stamp = "%d_%d" % (int(time.time() * 1000), os.getpid())
        png_path = _aff_make_out(session, out, stamp)
        try:
            session.replace_png(rec.get("doc"), rec["node"], png_path, desc)
        except aff.McpError as e:
            if "NODE_GONE" in str(e) or "已经不在了" in str(e):
                _fx_drop(eid)
            raise
        finally:
            try:
                if os.path.isfile(png_path):
                    os.remove(png_path)
            except OSError:
                pass
        rec.update({"params": params, "label": head, "desc": desc, "chain": chain,
                    "ts": int(time.time()), "plugin": plugin})
        _fx_save()
        return {"ok": True, "id": eid, "filter": head, "node_id": rec["node"],
                "width": out.width, "height": out.height, "steps": names,
                "stacked": len(chain), "index": idx,
                "description": desc, "ms": int((time.time() - t0) * 1000)}

    return Reply(200, _aff_call(work))


# ---- 原生（A 类）活滤镜：目录 / 落层 / 改参 / 探测 / 删 ---------------------------------
def op_native_filters(qs):
    from core import native_filters as nf
    return Reply(200, {"ok": True, "count": len(nf.FILTERS), "filters": nf.FILTERS})


def _native_req(body):
    try:
        req = json.loads(body.decode("utf-8")) if body else {}
    except ValueError as e:
        raise ValueError("bad json: %s" % e)
    if not isinstance(req, dict):
        raise ValueError("body 必须是 JSON 对象")
    return req


def _native_vals(key, params):
    """按目录里的默认值补齐，再盖上调用方给的参数（只保留目录暴露的项）。"""
    from core import native_filters as nf
    meta = nf.BY_KEY.get(key)
    if not meta:
        raise ValueError("没有这个原生滤镜：%s" % key)
    vals = dict(nf.defaults(key))
    for k, v in (params or {}).items():
        if k in vals and v is not None:
            vals[k] = int(v) if isinstance(v, bool) else (float(v) if isinstance(v, (int, float)) else v)
    return meta, vals


def op_native_apply(body, qs):
    """POST /v1/native/apply  JSON {filter, params} —— 在选中像素层上挂原生滤镜节点。"""
    req = _native_req(body)
    key = str(req.get("filter") or "")
    meta, vals = _native_vals(key, req.get("params"))
    t0 = time.time()
    info = _aff_call(lambda s: s.native_apply(key, vals))
    info["ms"] = int((time.time() - t0) * 1000)
    info["filter"] = key
    info["name"] = meta["name"]
    return Reply(200, info)


def op_native_set(body, qs):
    """POST /v1/native/set  JSON {filter, params} —— 改当前选中滤镜层的参数（合并写法）。"""
    req = _native_req(body)
    key = str(req.get("filter") or "")
    meta = None
    params = req.get("params") or {}
    from core import native_filters as nf
    meta = nf.BY_KEY.get(key)
    if not meta:
        raise ValueError("没有这个原生滤镜：%s" % key)
    vals = {k: v for k, v in params.items() if v is not None}
    t0 = time.time()
    info = _aff_call(lambda s: s.native_set(key, vals))
    info["ms"] = int((time.time() - t0) * 1000)
    info["filter"] = key
    info["name"] = meta["name"]
    return Reply(200, info)


def op_native_detect(body, qs):
    """POST /v1/native/detect —— 当前文档/选中图层是什么（滤镜层会带 filterKey 与参数）。"""
    t0 = time.time()
    info = _aff_call(lambda s: s.native_detect())
    info["ms"] = int((time.time() - t0) * 1000)
    return Reply(200, info)


def op_native_remove(body, qs):
    """POST /v1/native/remove —— 删掉当前选中的原生滤镜层（撤销一步即可还原）。"""
    t0 = time.time()
    info = _aff_call(lambda s: s.native_remove())
    info["ms"] = int((time.time() - t0) * 1000)
    return Reply(200, info)


def op_native_undo(body, qs):
    t0 = time.time()
    info = _aff_call(lambda s: s.native_undo())
    info["ms"] = int((time.time() - t0) * 1000)
    return Reply(200, info)

def op_presets(qs):
    """GET /v1/presets —— 快捷预设清单（面板用；参数按 1500px 标定值展示）。"""
    return Reply(200, {"presets": presets.catalogue(1500)})


def op_presets_save(body, qs):
    """POST /v1/presets/save  JSON {id?, name, steps:[{filter, params}]} —— 存/改一条用户预设。

    面板「存为预设」把当前滑杆值原样交过来（用户预设在执行时不缩放，
    所以再点开应用就是他现在看到的那张图）。
    """
    req = _native_req(body)
    rec = presets.save_user(req.get("name"), req.get("steps"), req.get("id"))
    return Reply(200, {"ok": True, "preset": rec, "total": len(presets.all_presets())})


def op_presets_delete(body, qs):
    """POST /v1/presets/delete  JSON {id} —— 删一条用户预设（内置的不许删）。"""
    req = _native_req(body)
    pid = str(req.get("id") or "")
    if not pid:
        raise ValueError("要删哪一条？")
    gone = presets.delete_user(pid)
    return Reply(200, {"ok": True, "id": pid, "deleted": gone, "total": len(presets.all_presets())})

# 预设缩略图：内置样张渲染成小图，面板预设组每行一张，不打开文档也能看出这档风格。
# 样张固定（assets/preset_sample.jpg：白墙/棕榈/条纹遮阳篷/海面高光，六档风格都能看出差别），
# 渲染边长取 size*4 再 LANCZOS 收小 —— 细颗粒（胶片颗粒）和细线（霓虹线稿）在小尺寸下才不糊。
_SERVER_DIR = _server_dir()
_PRESET_SAMPLE = os.path.join(_SERVER_DIR, "assets", "preset_sample.jpg")
_THUMB_DIR = os.path.join(_SERVER_DIR, "cache", "thumbs")
_SAMPLE_LOCK = threading.Lock()
_SAMPLE_CACHE = {}


def _preset_sample(edge):
    """样张按边长缓存（居中裁方 + LANCZOS）；缺文件就明确报错，不静默换图。"""
    key = int(edge)
    with _SAMPLE_LOCK:
        im = _SAMPLE_CACHE.get(key)
        if im is not None:
            return im
        if not os.path.isfile(_PRESET_SAMPLE):
            raise ValueError("缺少预设样张：%s" % _PRESET_SAMPLE)
        im = Image.open(_PRESET_SAMPLE).convert("RGBA")
        s = min(im.size)
        left = (im.width - s) // 2
        top = (im.height - s) // 2
        im = im.crop((left, top, left + s, top + s)).resize((key, key), Image.LANCZOS)
        _SAMPLE_CACHE[key] = im
        return im


def op_preset_thumb(qs):
    """GET /v1/presets/thumb?id=<preset>&size=96 —— 预设缩略图（JPEG，落盘缓存）。

    缓存 cache/thumbs/<id>_<size>.jpg；样张或预设定义比缓存新就重算（改了参数立刻生效）。
    """
    pid = (qs.get("id") or [""])[0]
    if not presets.get(pid):
        raise ValueError("unknown preset: %r" % pid)
    size = max(48, min(256, parse_int(qs, "size", 96)))
    os.makedirs(_THUMB_DIR, exist_ok=True)
    path = os.path.join(_THUMB_DIR, "%s_%d.jpg" % (pid, size))
    deps = [presets.__file__, fx_core.__file__, _PRESET_SAMPLE, presets.USER_PATH]
    newest = max(os.path.getmtime(x) for x in deps if os.path.isfile(x))
    if os.path.isfile(path) and os.path.getmtime(path) >= newest:
        with open(path, "rb") as f:
            data = f.read()
        return Reply(200, data, "image/jpeg",
                     {"x-preset": pid, "x-cache": "hit", "x-width": str(size)})
    t0 = time.time()
    edge = size * 4
    img = _preset_sample(edge)
    for st in presets.steps_for(pid, edge):
        sp = st["params"]
        nm = sp.get("filter") or "photocopy"
        spec = {k: v for k, v in sp.items() if k != "filter"}
        img = fx_core.render_style(nm, img, spec, 11.811, scale="down", ref_side=edge,
                                   keep_small=True, fast=True)
    buf = io.BytesIO()
    img.convert("RGB").resize((size, size), Image.LANCZOS).save(buf, "JPEG", quality=86)
    data = buf.getvalue()
    with open(path, "wb") as f:
        f.write(data)
    return Reply(200, data, "image/jpeg",
                 {"x-preset": pid, "x-cache": "miss", "x-width": str(size),
                  "x-ms": str(int((time.time() - t0) * 1000))})


_AFF_GET_OPS = {
    "/v1/presets": op_presets,
    "/v1/presets/thumb": op_preset_thumb,
    "/v1/affinity/status": op_affinity_status,
    "/v1/affinity/render": op_affinity_render,
    "/v1/affinity/effects": op_affinity_effects,
    "/v1/native/filters": op_native_filters,
}
_AFF_POST_OPS = {
    "/v1/affinity/apply": op_affinity_apply,
    "/v1/affinity/preview": op_affinity_preview,
    "/v1/affinity/adjust": op_affinity_adjust,
    "/v1/affinity/chain/remove": op_affinity_chain_remove,
    "/v1/native/apply": op_native_apply,
    "/v1/native/set": op_native_set,
    "/v1/native/detect": op_native_detect,
    "/v1/native/remove": op_native_remove,
    "/v1/native/undo": op_native_undo,
    "/v1/presets/save": op_presets_save,
    "/v1/presets/delete": op_presets_delete,
}


# --------------------------------------------------------------------------- daemon mailbox (M3.5 点火)
# Affinity 的脚本引擎没有「外部调用」入口（MCP 在 CN 3.3.1 被人工隐藏、改 XML 无效）。
# 折中：① 用户在 Affinity 脚本面板手动「运行」一次 affinity-daemon.js（唯一一次手动点火）；
#       ② 该脚本用 JSLib 的 setInterval 常驻，每 500ms 来 GET /v1/daemon/poll；
#       ③ 管理器 POST /v1/daemon/send 投一条指令，脚本下次 poll 取走 → 执行 → GET /v1/daemon/ack 回执。
# 全部内存态：服务重启即清空（重启也意味着管理器一起重开）。
class _DaemonMailbox:
    def __init__(self):
        self.lock = threading.Lock()
        self.items = {}
        self.next_id = 1
        self.last_poll = 0.0
        self.polls = 0
        self.script = ""
        # 每次进程启动换一个实例标识：脚本端的命令游标靠它判断「后端换人了、id 从头算了」
        self.instance = uuid.uuid4().hex[:12]

    # 长跑不涨：done 的命令只留最近 KEEP_DONE 条。
    # 以前 items 只增不删，而 state() 会把整张表吐给调用方（管理器每 1.5s 拉一次），
    # 跑一天后响应体越来越肥、内存也只涨不降。pending/sent 一律不动（还没被取走）。
    KEEP_DONE = 60

    def _prune(self):
        done = [it for it in self.items.values() if it["state"] == "done"]
        if len(done) <= self.KEEP_DONE:
            return
        done.sort(key=lambda x: x["id"])
        for it in done[:-self.KEEP_DONE]:
            self.items.pop(it["id"], None)

    def send(self, cmd, args=None):
        with self.lock:
            self._prune()
            i = self.next_id
            self.next_id += 1
            self.items[i] = {"id": i, "cmd": cmd, "args": args or {}, "ts": time.time(),
                             "state": "pending", "acked": None, "ok": None, "note": "", "result": None}
            return i

    def poll(self, after, script=""):
        with self.lock:
            self.polls += 1
            self.last_poll = time.time()
            if script:
                self.script = script
            out = []
            for it in sorted(self.items.values(), key=lambda x: x["id"]):
                # 只按「尚未投递」判定，不再用 id > after 过滤：脚本端游标一旦跨进程重启就对不上，
                # 会把 pending 的命令永久饿死（实测：后端换实例后 fx 一直躺着不动）。
                if it["state"] == "pending":
                    it["state"] = "sent"
                    out.append(dict(it))
            return out, self.next_id - 1, self.instance

    def ack(self, i, ok, note="", result=None):
        with self.lock:
            it = self.items.get(i)
            if not it:
                return False
            it["state"] = "done"
            it["acked"] = time.time()
            it["ok"] = bool(ok)
            it["note"] = note or ""
            it["result"] = result
            return True

    def state(self):
        with self.lock:
            now = time.time()
            return {
                "ok": True,
                "alive": bool(self.last_poll and now - self.last_poll < 3),
                "lastPollAgoMs": None if not self.last_poll else int((now - self.last_poll) * 1000),
                "polls": self.polls,
                "script": self.script,
                "instance": self.instance,
                "pending": sum(1 for it in self.items.values() if it["state"] == "pending"),
                # 只回最近 20 条：调用方（管理器 UI）只用 alive，回执明细看最近的就够了。
                "items": [dict(it) for it in sorted(self.items.values(), key=lambda x: x["id"])[-20:]],
            }


DAEMON = _DaemonMailbox()


# --------------------------------------------------------------------------- handler
class Handler(BaseHTTPRequestHandler):
    server_version = "AffinityFx/" + VERSION
    protocol_version = "HTTP/1.1"

    # 访问日志降噪：/health 每 2s 一次（管理器看护探活）、/v1/daemon/state 每 1.5–6s 一次（面板轮询），
    # 两条加起来一天约 8 万行、十几 MB，把真问题的现场淹掉。这两条只在「不是 200」时记。
    _QUIET_LOG = ("/health", "/v1/daemon/state")

    def log_request(self, code="-", size="-"):
        try:
            if str(code) == "200" and self.path.split("?")[0] in self._QUIET_LOG:
                return
        except Exception:
            pass
        BaseHTTPRequestHandler.log_request(self, code, size)

    def log_message(self, fmt, *args):
        sys.stderr.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), fmt % args))

    # -- plumbing ----------------------------------------------------------
    def _send(self, reply):
        self.send_response(reply.status)
        self.send_header("Content-Type", reply.ctype)
        self.send_header("Content-Length", str(len(reply.body)))
        self.send_header("X-Affinity-Service", "effect-server/" + VERSION)
        for k, v in reply.extra.items():
            self.send_header(k, str(v))
        self.end_headers()
        self.wfile.write(reply.body)

    def _json_error(self, status, msg, trace=None):
        body = {"ok": False, "error": msg}
        if trace:
            body["trace"] = trace
        self._send(Reply(status, body))

    def _read_body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0:
            return b""
        if n > MAX_BODY:
            raise ValueError("body too large: %d > %d" % (n, MAX_BODY))
        return self.rfile.read(n)

    def _guard(self):
        """本地服务的最小防线：跨站浏览器请求默认拒绝（需要 token 才放行）。"""
        origin = self.headers.get("Origin")
        if origin and not TOKEN:
            return "cross-origin request refused (set AFFINITY_FX_TOKEN to allow)"
        if TOKEN and self.headers.get("X-Affinity-Token") != TOKEN:
            return "bad or missing X-Affinity-Token"
        return None

    def _async_or_sync(self, qs, fn, name):
        if parse_bool(qs, "async"):
            jid = uuid.uuid4().hex[:12]
            with JOBS_LOCK:
                JOBS[jid] = {"id": jid, "status": "queued", "created": time.time(),
                             "op": name, "result": None, "error": None}
            def run_and_store():
                j = JOBS[jid]
                j["status"] = "running"
                try:
                    rep = fn()
                    j["result"] = {"status": rep.status, "body": rep.body,
                                   "ctype": rep.ctype, "extra": rep.extra}
                    j["status"] = "done"
                except Exception as e:  # noqa: BLE001
                    j["error"] = "%s: %s" % (type(e).__name__, e)
                    j["status"] = "error"
                finally:
                    j["finished"] = time.time()
            SERIAL.submit(run_and_store, wait=False)
            return Reply(202, {"ok": True, "job_id": jid, "poll": "/v1/jobs/" + jid})
        box = SERIAL.submit(fn)
        return box["value"]

    # -- routes ------------------------------------------------------------
    def do_GET(self):
        u = urlparse(self.path)
        p = u.path.rstrip("/") or "/"
        qs = parse_qs(u.query)
        try:
            if p == "/v1/ping":
                return self._send(Reply(200, {
                    "ok": True, "service": "affinity-effect-server", "version": VERSION,
                    "time": time.strftime("%Y-%m-%d %H:%M:%S"), "queue": SERIAL.status(),
                }))
            if p == "/health":
                return self._send(Reply(200, {
                    "ok": True, "service": "affinity-effect-server", "version": VERSION,
                    "queue": SERIAL.status(), "pid": os.getpid(),
                    "tools_dir": __import__("core.tools_bridge", fromlist=["x"]).tools_dir(),
                    "gewai_dir": fx_core.gewai_dir_env(),
                }))
            if p == "/v1/models":
                return self._send(Reply(200, cutout_core.models_meta()))
            if p == "/v1/fx":
                return self._send(Reply(200, fx_core.catalogue()))
            if p == "/v1/ascii/meta":
                return self._send(Reply(200, ascii_core.META))
            if p == "/v1/ascii/build":
                bad = self._guard()
                if bad:
                    return self._json_error(403, bad)
                return self._send(_op_ascii_build(qs))
            if p == "/v1/ui/scrollcorner":
                # 悬浮球落点：Affinity 文档视图两根滚动条的交界内角（UIA 取，带缓存）
                return self._send(Reply(200, ui_geometry.scroll_corner(parse_bool(qs, "force"))))
            if p == "/v1/ui/toolsig":
                # 顶部上下文工具条的控件签名（按键时采样，长相即工具）
                return self._send(Reply(200, tool_signature.context_signature()))
            if p == "/v1/ui/learn":
                return self._send(Reply(200, tool_signature.table()))
            if p == "/v1/ui/learn/lookup":
                return self._send(Reply(200, tool_signature.lookup(qs.get("sig", [""])[0])))
            if p == "/v1/plugins":
                return self._send(Reply(200, plugins_core.overview()))
            if p == "/v1/plugins/packs":
                return self._send(Reply(200, plugin_packs.packs_overview()))
            if p.startswith("/v1/jobs/"):
                rest = p[len("/v1/jobs/"):].split("/")
                jid = rest[0]
                j = JOBS.get(jid)
                if not j:
                    return self._json_error(404, "no such job: " + jid)
                if len(rest) > 1 and rest[1] == "result":
                    if j["status"] != "done":
                        return self._json_error(409, "job %s is %s" % (jid, j["status"]))
                    r = j["result"]
                    return self._send(Reply(r["status"], r["body"], r["ctype"], r["extra"]))
                info = {k: v for k, v in j.items() if k != "result"}
                return self._send(Reply(200, info))
            if p == "/v1/daemon/state":
                bad = self._guard()
                if bad:
                    return self._json_error(403, bad)
                return self._send(Reply(200, DAEMON.state()))
            if p == "/v1/daemon/poll":
                bad = self._guard()
                if bad:
                    return self._json_error(403, bad)
                items, last, inst = DAEMON.poll(parse_int(qs, "after", 0), (qs.get("script") or [""])[0])
                return self._send(Reply(200, {"ok": True, "now": time.time(), "items": items, "last": last, "instance": inst}))
            if p == "/v1/daemon/ack":
                bad = self._guard()
                if bad:
                    return self._json_error(403, bad)
                result = None
                if qs.get("result"):
                    try:
                        result = json.loads(qs["result"][0])
                    except ValueError:
                        result = qs["result"][0]
                if not DAEMON.ack(parse_int(qs, "id", 0), parse_bool(qs, "ok"), (qs.get("note") or [""])[0], result):
                    return self._json_error(404, "no such daemon command")
                return self._send(Reply(200, {"ok": True}))
            if p in FILE_OPS:
                # 文件通道要读写磁盘，跨站请求一律拒绝（与 POST 同一把锁）
                bad = self._guard()
                if bad:
                    return self._json_error(403, bad)
                fn = lambda: FILE_OPS[p](qs)
                return self._send(self._async_or_sync(qs, fn, p))
            if p in _AFF_GET_OPS:
                bad = self._guard()
                if bad:
                    return self._json_error(403, bad)
                return self._send(_AFF_GET_OPS[p](qs))
            return self._json_error(404, "not found: " + p)
        except ValueError as e:
            return self._json_error(400, str(e))
        except (FileNotFoundError, PermissionError) as e:
            return self._json_error(400, "%s: %s" % (type(e).__name__, e))
        except TimeoutError as e:
            return self._json_error(504, str(e))
        except Exception as e:  # noqa: BLE001
            return self._json_error(500, "%s: %s" % (type(e).__name__, e), traceback.format_exc(limit=4))

    def do_POST(self):
        u = urlparse(self.path)
        p = u.path.rstrip("/")
        qs = parse_qs(u.query)
        bad = self._guard()
        if bad:
            return self._json_error(403, bad)
        ctype = (self.headers.get("Content-Type") or "").lower()
        is_batch = p == "/v1/batch"
        if p == "/v1/daemon/send":
            try:
                payload = json.loads(self._read_body().decode("utf-8") or "{}")
            except ValueError as e:
                return self._json_error(400, "bad json: %s" % e)
            cmd = str(payload.get("cmd") or "")
            if not cmd:
                return self._json_error(400, "missing cmd")
            i = DAEMON.send(cmd, payload.get("args") or {})
            return self._send(Reply(200, {"ok": True, "id": i}))
        if p == "/v1/ui/learn":
            if not ctype.startswith("application/json"):
                return self._json_error(415, "expected application/json")
            try:
                payload = json.loads(self._read_body().decode("utf-8") or "{}")
            except ValueError as e:
                return self._json_error(400, "bad json: %s" % e)
            return self._send(Reply(200, tool_signature.learn(
                str(payload.get("sig") or ""), str(payload.get("key") or ""),
                str(payload.get("name") or ""), payload.get("names") or [])))
        if p == "/v1/ascii/preview":
            try:
                payload = json.loads(self._read_body().decode("utf-8") or "{}")
            except ValueError as e:
                return self._json_error(400, "bad json: %s" % e)
            return self._send(_op_ascii_preview(payload))
        if p in ("/v1/plugins/install", "/v1/plugins/uninstall"):
            # 安装接口要读磁盘/写插件目录，跨站请求一律拒绝（与文件通道同一把锁）。
            if not ctype.startswith("application/json"):
                return self._json_error(415, "expected application/json, got %r"
                                        % self.headers.get("Content-Type"))
            try:
                req = json.loads(self._read_body().decode("utf-8") or "{}")
            except ValueError as e:
                return self._json_error(400, "bad json: %s" % e)
            try:
                if p.endswith("/uninstall"):
                    out = plugin_packs.uninstall(str(req.get("id") or ""))
                    out["plugins"] = plugins_core.overview()
                    return self._send(Reply(200, out))
                path = str(req.get("path") or "").strip()
                if path:
                    out = plugin_packs.install_from_zip(path)
                elif req.get("data_b64"):
                    raw = base64.b64decode(req["data_b64"])
                    out = plugin_packs.install_from_bytes(raw, str(req.get("name") or "plugin.affpkg"))
                else:
                    return self._json_error(400, "需要 path 或 data_b64")
                out["plugins"] = plugins_core.overview()
                out["packs"] = plugin_packs.packs_overview()
                return self._send(Reply(200, out))
            except ValueError as e:
                return self._json_error(400, str(e))
            except Exception as e:  # noqa: BLE001
                return self._json_error(500, "%s: %s" % (type(e).__name__, e),
                                        traceback.format_exc(limit=4))
        if p in _AFF_POST_OPS:
            if not ctype.startswith("application/json"):
                return self._json_error(415, "expected application/json, got %r"
                                        % self.headers.get("Content-Type"))
            try:
                body0 = self._read_body()
                fn = lambda: _AFF_POST_OPS[p](body0, qs)
                return self._send(self._async_or_sync(qs, fn, p))
            except ValueError as e:
                return self._json_error(400, str(e))
            except Exception as e:  # noqa: BLE001
                return self._json_error(500, "%s: %s" % (type(e).__name__, e),
                                        traceback.format_exc(limit=4))
        if p in OPS or p.startswith("/v1/fx/") or is_batch:
            if not (ctype.startswith("image/") or ctype.startswith("application/octet-stream")
                    or (is_batch and ctype.startswith("application/json"))):
                return self._json_error(415, "unsupported Content-Type: %r (use image/* or "
                                             "application/octet-stream)" % self.headers.get("Content-Type"))
        try:
            body = self._read_body()
            if p in OPS:
                fn = lambda: OPS[p](body, qs)
                return self._send(self._async_or_sync(qs, fn, p))
            if p.startswith("/v1/fx/style/"):
                name = p[len("/v1/fx/style/"):]
                return self._send(self._async_or_sync(qs, lambda: op_fx_style(body, qs, name), p))
            if p.startswith("/v1/fx/halftone/"):
                kind = p[len("/v1/fx/halftone/"):]
                return self._send(self._async_or_sync(qs, lambda: op_fx_halftone(body, qs, kind), p))
            if is_batch:
                return self._send(self._async_or_sync(qs, lambda: op_batch(body, qs), p))
            if p == "/v1/plugins":
                if not ctype.startswith("application/json"):
                    return self._json_error(415, "expected application/json, got %r"
                                            % self.headers.get("Content-Type"))
                try:
                    cfg = json.loads(body.decode("utf-8")) if body else {}
                except ValueError as e:
                    return self._json_error(400, "bad json: %s" % e)
                saved = plugins_core.save_config(cfg)
                plugin_packs.invalidate()  # 开关一变，装载表立刻作废
                out = plugins_core.overview()
                out["saved"] = saved
                return self._send(Reply(200, out))
            return self._json_error(404, "not found: " + p)
        except ValueError as e:
            return self._json_error(400, str(e))
        except TimeoutError as e:
            return self._json_error(504, str(e))
        except Exception as e:  # noqa: BLE001
            return self._json_error(500, "%s: %s" % (type(e).__name__, e), traceback.format_exc(limit=4))


def _port_owner(host, port, timeout=1.2):
    """端口上是谁：返回 ("us", pid) / ("other", None) / ("silent", None)。

    独占绑定失败（WinError 10048）只说明端口被占，还要分清占它的是「另一个本项目
    实例」还是「别的程序」：前者立刻退出（单实例），后者换下一个端口。"silent"
    = 连上了却答不出 /health —— 通常是刚抢到端口的同类实例还没来得及 serve_forever，
    调用方应稍等重试，而不是当成别人的端口。
    """
    import http.client

    try:
        c = http.client.HTTPConnection(host, port, timeout=timeout)
        c.request("GET", "/health")
        raw = c.getresponse().read(8192)
        c.close()
    except OSError:
        return "silent", None
    try:
        j = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return "other", None
    if str(j.get("service") or "") == "affinity-effect-server":
        return "us", j.get("pid")
    return "other", None


class _Server(ThreadingHTTPServer):
    """独占绑定端口的 HTTP server（Windows 单实例保护）。

    Windows 的 SO_REUSEADDR 允许两个进程同时 bind+listen 同一端口（Linux 不会），
    而 ThreadingHTTPServer 的 allow_reuse_address 默认为 True：两个实例同时启动时
    两边都 bind 成功，请求随机落到其中一个，面板就「时好时坏」—— 这就是本机 8800
    双监听的成因。2026-12-22 用裸 socket 复现：第一个监听在位时，第二个 SO_REUSEADDR
    绑定仍然成功；换成 SO_EXCLUSIVEADDRUSE 则报 10048。故关掉 REUSEADDR 并显式
    EXCLUSIVE，让第二次绑定必然失败，再靠 _our_health 判断占用者是谁。
    """

    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def _warm_affinity():
    """后台把 Affinity 的脚本会话先建起来。

    建连（SSE + initialize + 读 preamble）实测 5.5 s，如果等用户第一次点「应用」
    才建，界面上就是「点了 6 秒没动静」。Affinity 没开时直接跳过，不报错。
    """
    try:
        from core import affinity_mcp as aff
        if not aff.probe().get("listening"):
            return
        # 宿主刚起来时 6767 已经在听，但脚本引擎还没就绪：此时 execute_script 会把
        # Affinity 整个搞崩（2026-12-23 实测：快捷方式拉起后 5 s 宿主消失，日志停在
        # "Installed"）。所以先等它的主窗口可见，再动脚本。
        if not aff.ui_ready():
            sys.stderr.write("affinity mcp: 宿主窗口没等到，跳过预热\n")
            return
        time.sleep(1.5)  # 窗口刚出来那一秒内部还在初始化，再让一步
        for attempt in (1, 2, 3):
            t0 = time.time()
            try:
                _aff_call(lambda s: s.status())
                sys.stderr.write("affinity mcp session ready in %.1fs\n" % (time.time() - t0))
                return
            except Exception as e:  # noqa: BLE001
                sys.stderr.write("affinity mcp not ready (try %d): %s\n" % (attempt, e))
                if attempt < 3:
                    time.sleep(3.0)
                if not aff.probe().get("listening"):
                    return
    except Exception as e:  # noqa: BLE001
        sys.stderr.write("affinity mcp warm failed: %s\n" % e)


def _warm_fx():
    """后台把 27 个风格 + 半调预热一遍。

    第一个吃螃蟹的滤镜要 5–6 s（native 模块 import + numba 编译），用户拖滑块
    第一下就卡在「点了没反应」上体验极差；8×8 小图跑一遍把代价挪到启动后。
    """
    try:
        tiny = Image.new("RGB", (8, 8), (200, 120, 60))
        names = [it["name"] for it in fx_core.catalogue().get("styles", [])]
    except Exception:  # noqa: BLE001
        tiny = Image.new("RGB", (8, 8), (200, 120, 60))
        names = ["photocopy", "risograph", "watercolor"]
    t0 = time.time()
    for n in names:
        try:
            fx_core.render_style(n, tiny, {}, 11.811, scale="down", ref_side=16)
        except Exception:  # noqa: BLE001
            pass
    for k in ("dot", "color", "line", "radial"):
        try:
            fx_core.render_halftone(k, tiny, {"spacing_mm": 1.6})
        except Exception:  # noqa: BLE001
            pass
    sys.stderr.write("warmed %d styles + halftone in %.1fs\n" % (len(names), time.time() - t0))


def _watch_parent(pid):
    """父进程（管理器）一走就自己退。

    为什么要有这条：后端是管理器拉起的子进程，管理器正常退出会 kill 它；但管理器被强杀
    （崩溃 / 任务管理器结束任务）时没有任何人能收它，它会一直占着端口变成孤儿。用户对
    「工具随软件自启自退、关了不该有东西留在后台」是硬要求，所以这里自己盯父进程句柄
    （Windows 用 WaitForSingleObject，等价于「父进程退出即唤醒」），不轮询、不占 CPU。
    只在显式传 --parent-pid 时启用：手动 python effect_server.py 调试不受影响。"""
    if not pid or pid <= 0:
        return
    if os.name == "nt":
        try:
            import ctypes
            k32 = ctypes.windll.kernel32
            h = k32.OpenProcess(0x00100000, False, int(pid))  # SYNCHRONIZE
        except Exception as e:  # noqa: BLE001
            sys.stderr.write("parent watch unavailable: %s\n" % e)
            return
        if not h:          # 拿不到句柄 = 父进程已经不在了
            os._exit(0)
        if k32.WaitForSingleObject(h, 0xFFFFFFFF) == 0:
            sys.stderr.write("parent %d exited; stop server\n" % pid)
            sys.stderr.flush()
            os._exit(0)
        return
    while True:
        try:
            os.kill(int(pid), 0)
        except OSError:
            os._exit(0)
        time.sleep(2)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Affinity plugin effect server (M1)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=int(os.environ.get("AFFINITY_FX_PORT", "8799")))
    ap.add_argument("--warm", default="", help="model to preload, e.g. birefnet-general-lite")
    ap.add_argument("--parent-pid", type=int, default=0,
                    help="父进程 pid：它退出时本进程自动退出（管理器用，防强杀留孤儿）")
    args = ap.parse_args(argv)
    if args.parent_pid:
        threading.Thread(target=_watch_parent, args=(args.parent_pid,),
                         name="parent-watch", daemon=True).start()

    if args.warm:
        t0 = time.time()
        cutout_core.get_session(cutout_core.resolve_model(args.warm))
        sys.stderr.write("warmed %s in %.1fs\n" % (args.warm, time.time() - t0))

    # 端口可能被别的程序占着（本机 8799 就长期被另一个项目的 http.server 用掉）。
    # 依次往后试，把最终端口写进 config/endpoint.json，插件面板读它就知道该连哪儿。
    # 不做「先探连接」：探测有竞态（两个实例同时探都会判空闲），独占绑定结果才是权威判据。
    srv = None
    port = args.port
    for cand in range(args.port, args.port + 16):
        try:
            srv = _Server((args.host, cand), Handler)
        except OSError as e:
            # 连上但暂时答不出 /health = 同类实例刚抢到端口还没起 serve_forever，
            # 等它（最多 ~4s）再判，免得两个进程同时启动时双双占住两个端口。
            owner, other_pid = "silent", None
            for _ in range(5):
                owner, other_pid = _port_owner(args.host, cand)
                if owner != "silent":
                    break
                time.sleep(0.8)
            if owner == "us":
                sys.stderr.write("port %d already served by this project (pid %s); exit\n"
                                 % (cand, other_pid))
                return 0
            sys.stderr.write("port %d taken (%s), trying next\n" % (cand, e))
            continue
        port = cand
        break
    if srv is None:
        sys.stderr.write("no free port in %d..%d\n" % (args.port, args.port + 15))
        return 2
    srv.daemon_threads = True
    try:
        ep = os.path.join(os.path.dirname(plugins_core.config_path()), "endpoint.json")
        os.makedirs(os.path.dirname(ep), exist_ok=True)
        with open(ep, "w", encoding="utf-8") as f:
            json.dump({"port": port, "version": VERSION, "pid": os.getpid()}, f)
    except OSError:
        pass
    # 打包成 exe 后 rembg/onnxruntime 的冷 import 要十几秒，放到后台线程里做，
    # 否则用户第一次打开插件面板（会调 /v1/models）会觉得「插件没反应」。
    threading.Thread(target=cutout_core.warm, name="warm", daemon=True).start()
    threading.Thread(target=_warm_fx, name="warm-fx", daemon=True).start()
    threading.Thread(target=_warm_affinity, name="warm-aff", daemon=True).start()
    sys.stderr.write("affinity effect server %s on http://%s:%d\n" % (VERSION, args.host, port))
    sys.stderr.write("numba cache: %s\n" % NUMBA_CACHE_DIR)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
