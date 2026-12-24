# -*- coding: utf-8 -*-
"""fx_core.py — 滤镜/特效算子注册表（core 层）。

算法真源是一格（edit-ppt）里已经在生产用的模块，本文件不重写任何像素算法：
  - style_effects.RENDERERS  27 个风格渲染器，统一签名 render(image, spec, ppm)
  - native_halftone          半调/彩色半调/线网/径向网点/绘图笔
  - native_sketch            素描族（M1 先暴露已确认可用的入口）

纪律（写死在代码里，不靠自觉）：
  - 一格模块只 import、不修改；不复制其源码；
  - 参数透传，运算符自己决定 ppi / 网点间距 / 网角，这里不替它写死；
  - 一格侧的可选键（spec）原样透传，未知键返回 400 而不是静默忽略。
"""
import inspect
import os
import threading

from PIL import Image

GEWAI_DEFAULT = r"D:\03-Design-Assets\Images\PPT\edit-ppt"

_LOCK = threading.Lock()
_CACHE = {}


def gewai_dir_env():
    return os.environ.get("AFFINITY_FX_GEWAI_DIR", GEWAI_DEFAULT)


def _module(name):
    with _LOCK:
        if name in _CACHE:
            return _CACHE[name]
        import os
        import sys
        d = gewai_dir_env()
        if not os.path.isdir(d):
            raise RuntimeError("gewai dir not found: %s (set AFFINITY_FX_GEWAI_DIR)" % d)
        if d not in sys.path:
            sys.path.insert(0, d)
        mod = __import__(name)
        _CACHE[name] = mod
        return mod


def style_renderers():
    names = set(_module("style_effects").RENDERERS.keys())
    try:
        from . import plugin_packs
        names |= set(plugin_packs.registry()["filters"].keys())
    except Exception:  # noqa: BLE001  插件层坏了不该拖垮内置滤镜
        pass
    return sorted(names)


class _EmptyGallery:
    """滤镜算法不在开源仓里：由闭源插件包 fx.gallery 提供。
    没装包时这里必须是空表而不是 ImportError——管理器、面板、预设都得能启动。"""
    RENDERERS = {}
    CATEGORY = {}
    NAMES = {}
    INTERNAL = ()


def _gallery():
    try:
        from . import gallery_core  # 仅开发态（闭源源文件在同一目录时才存在）
        return gallery_core
    except Exception:  # noqa: BLE001
        return _EmptyGallery()


def is_gallery(name):
    return name in _gallery().RENDERERS


def _as_rgb(img):
    return img.convert("RGB") if img.mode not in ("RGB", "L") else img


# 一格渲染器的空间常数（blur=2.2、cell、半径…）是按 ~1500px 工作图调的，
# 直接喂 4184px 照片时水彩/颗粒等效果会被平均掉（实测：水彩看起来像原图）。
# 这不是 bug 而是「参数口径是像素」的必然结果，插件侧给出两种口径：
#   scale="down" —— 超 ref_side 先降采样再渲染、结果放回原尺寸（风格可见，细节让位）
#   scale="none" —— 原尺寸直接渲染（保留细节，空间类效果随分辨率变弱）
# 两种都在响应头里回 X-Affinity-Scale，绝不偷偷替调用方决定。
REF_SIDE = int(os.environ.get("AFFINITY_FX_REF_SIDE", "1600"))

# 一格里这 12 个「风格」其实都是 native_sketch.render_sketch 的分身，靠 spec["kind"] 分派；
# 不注入 kind 就会抛「未知素描效果 kind=」。这是上游的调用约定（R216 起如此），
# 插件端必须照办，否则这 12 个滤镜全是 500。
SKETCH_FAMILY = frozenset((
    "photocopy", "stamp", "charcoal", "chalkCharcoal", "notePaper", "plaster",
    "reticulation", "basRelief", "chrome", "conteCrayon", "tornEdges", "waterPaper",
))


def _prepare_spec(name, spec):
    s = dict(spec or {})
    if name in SKETCH_FAMILY:
        s.setdefault("kind", name)
    # 面板只给 intensity（catalog 里就这一个滑块），但多数风格根本不读它 ——
    # 于是「拖滑块没反应」。这里做一次诚实的翻译：该风格源码不读 intensity 时，
    # 把 intensity 映射成它真正用的整体混合强度 blend（0..1）。
    if "intensity" in s:
        try:
            fn = _module("style_effects").RENDERERS.get(name)
            src = inspect.getsource(fn) if fn else ""
        except Exception:  # noqa: BLE001
            src = ""
        if src and 'spec.get("intensity"' not in src:
            v = float(s["intensity"])
            if v > 1.0:
                v = v / 100.0
            s.setdefault("blend", max(0.0, min(1.0, v)))
    return s


def _render_down(fn, image, spec, ppm, scale, ref_side, keep_small, fast, source):
    """统一的「降采样→渲染→（放回）」外壳，插件滤镜与内置风格共用一套口径。"""
    ref = int(ref_side or REF_SIDE)
    src = image
    w, h = src.size
    if scale == "down" and max(w, h) > ref and ref > 0:
        k = float(ref) / max(w, h)
        rs = Image.BOX if fast else Image.LANCZOS
        small = src.resize((max(1, round(w * k)), max(1, round(h * k))), rs)
        out = fn(small, spec, float(ppm))
        out = out if isinstance(out, Image.Image) else Image.fromarray(out)
        if keep_small:
            out = out.convert("RGB")
            out.info["render_scale"] = "down@%d" % ref
            out.info["render_source"] = source
            return out
        out = out.convert("RGB").resize((w, h), Image.LANCZOS)
        out.info["render_scale"] = "down@%d" % ref
        out.info["render_source"] = source
        return out
    out = fn(src, spec, float(ppm))
    out = out if isinstance(out, Image.Image) else Image.fromarray(out)
    out = out.convert("RGB") if isinstance(out, Image.Image) else out
    out.info["render_scale"] = "none"
    out.info["render_source"] = source
    return out


def render_style(name, image, spec=None, ppm=11.811, scale="down", ref_side=None,
                 keep_small=False, fast=False):
    """ppm = pixels per millimetre (一格约定). 300 dpi ≈ 11.811 px/mm.

    keep_small=True 时不再把降采样结果放大回原尺寸（面板预览要的就是小图：
    原尺寸图为 4000×3000 时，放大动作既慢又白费，回传还多出几百 KB）。
    fast=True 时降采样用 BOX（实测 21ms，LANCZOS 162ms；预览只要「像不像」）。
    """
    # 插件包里的滤镜优先：算法在包内，宿主只调用（闭源分发的落点）。
    try:
        from . import plugin_packs
        if plugin_packs.has_filter(name):
            reg = plugin_packs.registry()
            raw = reg["filters"][name]["fn"]
            # 插件契约是 fn(image, params)，宿主这套外壳是 fn(image, spec, ppm)：
            # 在这里做唯一一次适配，插件作者不必知道 ppm 的存在。
            # _ppm 给插件：gallery 系列按 mm 算线宽/间距，缺了会退化到默认 11.811
            fn = lambda img, sp, pp: raw(img, dict(sp or {}, _ppm=pp))  # noqa: E731
            if scale not in ("down", "none"):
                raise ValueError("scale must be 'down' or 'none'")
            return _render_down(fn, image, dict(spec or {}), ppm, scale,
                                ref_side, keep_small, fast, source="pack:" + reg["filters"][name]["pack"])
    except ValueError:
        raise
    except Exception as e:  # noqa: BLE001
        raise RuntimeError("插件滤镜装载失败：%s: %s" % (type(e).__name__, e))

    gal = _gallery()
    if name in gal.RENDERERS:  # 仅开发态；正式分发的 gallery 走上面的插件包分支
        fn = gal.RENDERERS[name]
        prep = lambda s: dict(s or {})  # noqa: E731  gallery 不吃一格的合成键
    else:
        fn = _module("style_effects").RENDERERS.get(name)
        prep = lambda s: _prepare_spec(name, s)  # noqa: E731
    if fn is None:
        raise ValueError("unknown style: %s" % name)
    if scale not in ("down", "none"):
        raise ValueError("scale must be 'down' or 'none'")
    ref = int(ref_side or REF_SIDE)
    src = image
    w, h = src.size
    if scale == "down" and max(w, h) > ref and ref > 0:
        k = float(ref) / max(w, h)
        rs = Image.BOX if fast else Image.LANCZOS
        small = src.resize((max(1, round(w * k)), max(1, round(h * k))), rs)
        out = fn(small, prep(spec), float(ppm))
        out = out if isinstance(out, Image.Image) else Image.fromarray(out)
        if keep_small:
            out = out.convert("RGB")
            out.info["render_scale"] = "down@%d" % ref
            return out
        out = out.convert("RGB").resize((w, h), Image.LANCZOS)
        out.info["render_scale"] = "down@%d" % ref
        return out
    out = fn(src, prep(spec), float(ppm))
    out = out if isinstance(out, Image.Image) else Image.fromarray(out)
    out.info["render_scale"] = "none"
    return out


def render_halftone(kind, image, params=None):
    nh = _module("native_halftone")
    p = dict(params or {})
    img = _as_rgb(image)
    if kind == "dot":
        return nh.render(img, p.pop("spacing_mm", 1.6), p.pop("angle", 45.0),
                         p.pop("pixels_per_mm", 300.0 / 25.4), **p)
    if kind == "color":
        return nh.render_color_halftone(img, p.pop("max_radius_mm", 1.2),
                                        p.pop("angles", (15, 75, 0, 45)),
                                        p.pop("pixels_per_mm", 300.0 / 25.4), **p)
    if kind == "line":
        return nh.render_flat_line_halftone(img, p.pop("spacing_mm", 1.6),
                                            p.pop("pixels_per_mm", 300.0 / 25.4), **p)
    if kind == "radial":
        return nh.render_radial_dot_halftone(img, p.pop("spacing_mm", 1.6),
                                             p.pop("pixels_per_mm", 300.0 / 25.4),
                                             p.pop("color", "#111214"), **p)
    if kind == "pen":
        return nh.render_graphic_pen(img, **p)
    raise ValueError("unknown halftone kind: %s (dot|color|line|radial|pen)" % kind)


# 原来点名的四个「真缺口」已在 gallery_core 落地（M2 完成）。
# PLANNED 只留尚未做的，让插件端能灰掉而不是调了才发现 404。
PLANNED = {
    "path-blur-vector": "路径模糊·手绘路径版（需面板传路径控制点，未做）",
}


def _dev_params(n):
    """开发态（闭源文件还在本机）才有参数目录；分发版没有这个模块。"""
    try:
        from . import fx_params
        return fx_params.params_of(n)
    except Exception:  # noqa: BLE001
        return []


def catalogue():
    gal = _gallery()
    from . import plugin_packs
    # 插件包贡献的滤镜与内置滤镜同一张表：UI 不需要知道谁是谁，点击都走 /v1/fx/style/<key>。
    packs = plugin_packs.filter_meta()
    pack_keys = {p["key"] for p in packs}
    return {
        "styles": [{"name": n, "endpoint": "/v1/fx/style/%s" % n} for n in style_renderers()],
        "gallery": ([{"name": n,
                      "category": gal.CATEGORY.get(n, "其他"),
                      "label": gal.NAMES.get(n, n) if hasattr(gal, "NAMES") else n,
                      "params": _dev_params(n),
                      "source": "buildin",
                      "endpoint": "/v1/fx/style/%s" % n}
                     for n in sorted(gal.RENDERERS)
                     if n not in getattr(gal, "INTERNAL", ()) and n not in pack_keys]
                    + [{"name": p["key"],
                        "category": p.get("group") or "插件",
                        "label": p.get("name") or p["key"],
                        "params": p.get("params") or [],
                        "source": "pack:" + p["pack"],
                        "pack": p["pack"],
                        "endpoint": "/v1/fx/style/%s" % p["key"]}
                       for p in packs]),
        "halftone": [{"name": k, "endpoint": "/v1/fx/halftone/%s" % k} for k in ("dot", "color", "line", "radial", "pen")],
        "planned": [{"name": k, "note": v} for k, v in PLANNED.items()],
    }
