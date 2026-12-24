# -*- coding: utf-8 -*-
"""cutout_core.py — 整图/批量抠图（core 层，纯函数 + 受控会话缓存）。

算法与模型清单全部来自 LEON 现成工具链（cutout.py），本文件只做三件事：
  1) 模型会话的懒加载与「同时只驻留一个大模型」的内存策略；
  2) 把 PIL.Image 进 / PIL.Image 出 的纯函数接口暴露给传输层；
  3) 把模型清单整理成机器可读结构（/v1/models 用）。

硬约束（继承自上游 README，一条都不放宽）：
  - 绝不自动下载模型；
  - 不用 rembg 默认的 bria-rmbg（CC BY-NC，非商用）；
  - 输出 straight alpha；
  - 不并发跑 birefnet-general（内存峰值 ~4.4GB）——传输层的串行队列负责保证。
"""
import os
import threading

from PIL import Image

from . import tools_bridge

_LOCK = threading.RLock()
_SESSION = None
_SESSION_MODEL = None

ALPHA_MODES = ("decontaminate", "straight", "naive", "mask")

_META_CACHE = None


def models_meta(force=False):
    """Return the model catalogue with on-disk availability (no download, ever).

    结果缓存：/v1/models 是插件面板每次打开都会调的热路径，而冷启动时要 import
    rembg（连带 onnxruntime/numba），打包成 exe 后第一次要十几秒。服务启动时由
    warm() 在后台线程里先跑一次，用户打开面板时命中的是缓存。
    """
    global _META_CACHE
    if _META_CACHE is not None and not force:
        return _META_CACHE
    _META_CACHE = _models_meta_uncached()
    return _META_CACHE


def warm():
    """Warm the heavy imports off the request path (frozen exe cold start)."""
    try:
        models_meta()
        tools_bridge.cutout()
    except Exception:
        pass
    try:  # rembg 的 import 才是真贵（onnxruntime/numba），先付掉，别让第一次抠图等它
        import rembg  # noqa: F401
        from rembg.sessions import sessions_class  # noqa: F401
    except Exception:
        pass


def _models_meta_uncached():
    cut = tools_bridge.cutout()

    # 不走 cut.available_models()：那会 import rembg（连带 onnxruntime/numba），
    # 打包成 exe 后冷启动要 30s+，而这里只需要「文件在不在」。
    # rembg 的查找规则就是 <REMBG_HOME>/models/<name>/<name>.onnx，直接照抄。
    home = os.path.join(str(getattr(cut, "MODELS_HOME", "")), "models")

    def _on_disk(name):
        return os.path.isfile(os.path.join(home, name, name + ".onnx"))

    rows = []
    for name, info in sorted(cut.MODEL_INFO.items()):
        size, lic, commercial, note = info
        on_disk = _on_disk(name)
        if not on_disk and size == 0:
            continue  # 远程 API 类，不列
        rows.append({
            "name": name,
            "on_disk": on_disk,
            "bytes": size,
            "license": lic,
            "commercial_ok": bool(commercial),
            "note": note,
            "auto_order": name in cut.AUTO_ORDER,
        })
    return {"tool_dir": tools_bridge.tools_dir(), "models": rows}


def resolve_model(requested="auto"):
    """Resolve 'auto' or a name to a downloaded, commercially usable local model."""
    cut = tools_bridge.cutout()
    avail = {r["name"]: r["on_disk"] for r in models_meta().get("models", [])}
    if requested and requested != "auto":
        info = cut.MODEL_INFO.get(requested)
        if info is None:
            raise ValueError("unknown model: %s" % requested)
        if not info[2]:
            raise ValueError("model %s is not cleared for commercial use (%s)" % (requested, info[1]))
        if not avail.get(requested):
            raise ValueError("model %s is not downloaded (~%d MB); run cutout.py --download %s"
                             % (requested, info[0] / 1e6, requested))
        return requested
    for name in cut.AUTO_ORDER:
        if avail.get(name) and cut.MODEL_INFO.get(name, (0, "", False))[2]:
            return name
    raise RuntimeError("no usable model on disk; run cutout.py --list")


def get_session(model):
    """Lazy session cache that keeps exactly ONE model resident at a time.

    切换模型时旧会话被显式丢弃：birefnet-general 单模型峰值约 4.4GB，
    同时驻留两个大模型在 16GB 笔记本上没有意义。
    """
    global _SESSION, _SESSION_MODEL
    with _LOCK:
        if _SESSION is not None and _SESSION_MODEL == model:
            return _SESSION
        import onnxruntime as ort
        from rembg import new_session

        # 上游实测：CPU arena 只增不减，批量大图会把堆碎片化到 "bad allocation"
        opts = ort.SessionOptions()
        opts.enable_cpu_mem_arena = False
        opts.enable_mem_pattern = False

        if _SESSION is not None:
            _SESSION = None
            _SESSION_MODEL = None
            import gc
            gc.collect()

        _SESSION = new_session(model, sess_opts=opts)
        _SESSION_MODEL = model
        return _SESSION


def cutout_image(img, model="auto", alpha_mode="decontaminate", decon_max_side=1600,
                 max_side=None, trim=False, flatten_white=False):
    """RGBA (or L mask) cutout of a PIL image. Pure function: input image, output image."""
    if alpha_mode not in ALPHA_MODES:
        raise ValueError("alpha_mode must be one of %s" % (ALPHA_MODES,))
    model = resolve_model(model)
    cut = tools_bridge.cutout()
    session = get_session(model)

    res = cut.cutout_image(img, session, alpha_mode, decon_max_side)

    if max_side and not flatten_white:
        w, h = res.size
        s = float(max_side) / max(w, h)
        if s < 1.0:
            res = res.resize((round(w * s), round(h * s)), Image.LANCZOS)

    if flatten_white and alpha_mode != "mask":
        bg = Image.new("RGB", res.size, (255, 255, 255))
        bg.paste(res, mask=res.getchannel("A"))
        res = bg
    elif trim and alpha_mode != "mask":
        box = res.getbbox()
        if box:
            res = res.crop(box)

    res.info["model"] = model
    return res, model
