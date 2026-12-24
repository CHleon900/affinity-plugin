# -*- coding: utf-8 -*-
"""presets.py — 快捷预设（D 类）。

一条预设 = 一串滤镜步骤（顺序执行，前一步的输出是下一步的输入），
与滤镜库共用同一条算法链（fx.filters），所以同样能预览、能叠加、能摘步。

参数口径：像素类参数（模糊半径、抖动、线宽、格子大小）按「1500px 宽」标定，
实际执行时按图像宽度等比缩放 —— 否则 512 的预览看着糊成一片、落到 4000px 原图又几乎没效果。

两类预设：
  builtin  内置 6 条（PRESETS），参数按 1500px 标定，执行时随图宽缩放；
  user     用户自己攒的（config/presets_user.json），参数就是他面板滑杆上的原值（不缩放），
           所以「存为预设 → 再点开应用」跟他当初认可的那张预览完全一致。
"""

import json
import os
import threading
import time

# 像素类参数：按图像宽度与 REF_WIDTH 的比例缩放。
REF_WIDTH = 1500.0
PIXEL_KEYS = frozenset(("radius", "blur", "jitter", "width", "cell", "size", "distance",
                         "period", "amp", "pre", "lens", "glow", "smooth"))

PRESETS = [
    {
        "id": "frosted-glass",
        "name": "磨砂玻璃",
        "source": "小红书 69eb59870000000036030bda（14 磨砂玻璃）",
        "note": "PS：高斯模糊 7px + 玻璃（扭曲度16/平滑3/磨砂纹理/缩放100%）。这里用「模糊 + 细颗粒抖动」复刻同一观感。",
        "steps": [
            {"filter": "frostedGlass", "params": {"blur": 14.0, "jitter": 4.0, "grain": 1.0, "seed": 3}},
        ],
    },
    {
        "id": "plant-lineart",
        "name": "植物线稿",
        "source": "小红书 6a054a6f00000000070209a1（77 植物PS排版）",
        "note": "PS：去饱和 → 最小值13.7 → 等高线174 → 添加杂色。等高线在本机实现里只取单一亮度等值线，实测出来是断续的点（见 tmp/preset_line2.jpg），换成墨线渲染器出连续的轮廓线。",
        "steps": [
            {"filter": "desaturate", "params": {"amount": 1.0}},
            {"filter": "inkOutlines", "params": {"levels": 6}},
            {"filter": "filmGrain", "params": {"amount": 0.12, "seed": 1}},
        ],
    },
    {
        "id": "stripe-glass",
        "name": "条纹玻璃",
        "source": "小红书 692bb7b9000000001f00c393（82 PS条纹玻璃滤镜）",
        "note": "PS：黑白条纹渐变当自定义玻璃纹理 + 扭曲16/平滑2/缩放134% + 蒙版。这里用严格周期的横向正弦位移 + 横向散焦 + 高光带复刻长虹玻璃。",
        "steps": [
            {"filter": "stripedGlass", "params": {"period": 72.0, "amp": 17.0, "pre": 3.4,
                                                  "lens": 3.4, "highlight": 0.08, "soft": 1.0}},
        ],
    },
    {
        "id": "sen-path-blur",
        "name": "森系虚化",
        "source": "小红书 6a0c10f60000000035020928（97 森系3教程）",
        "note": "PS：路径模糊 速度50 / 锥度0 / 居中 / 距离163px + 添加杂色 25-50-100。这里用圆弧路径模糊 + 轻胶片颗粒，颗粒别开大（0.22 就成盐粒了）。",
        "steps": [
            {"filter": "path-blur", "params": {"distance": 260.0, "curve": 0.35, "angle": -10.0}},
            {"filter": "filmGrain", "params": {"amount": 0.10, "seed": 3}},
        ],
    },
    {
        "id": "neon-lineart",
        "name": "霓虹线稿",
        "source": "小红书 68e325960000000004006e77（2 PS海螺钟海报设计）",
        "note": "PS：等高线 162 → 照亮边缘 → Ctrl+I 反相 → 添加杂色（反相 = 黑底亮线才是霓虹）。等高线在本机实测是断续的点，改用霓虹线稿算子：丢掉原图、从边缘合成暗底 + 单色辉光线，亮调照片也能出霓虹海报。",
        "steps": [
            {"filter": "neonLineart", "params": {"hue": 190.0, "smooth": 2.4, "threshold": 0.26,
                                                 "gain": 3.2, "glow": 5.0, "base": 0.02}},
        ],
    },
    {
        "id": "two-tone-illustration",
        "name": "二分插画",
        "source": "小红书 6a2e95400000000017009f2c（89 照片转插画）",
        "note": "PS：阈值（二值/四值）+ 查找边缘 15% 正片叠底 + 外发光。这里用 4 级色调分离得到平涂块面，再叠一层墨线轮廓（3 级丢掉太多中间调，6 级块面碎）。",
        "steps": [
            {"filter": "cutout", "params": {"levels": 4}},
            {"filter": "inkOutlines", "params": {"levels": 4}},
        ],
    },
]


# 用户预设存放处（插件根/config/presets_user.json）：只放用户自己攒的配方，
# 内置 6 条永远在代码里，不写盘 —— 升级插件不会覆盖用户的东西。
_ROOT = os.environ.get("AFFINITY_PLUGIN_ROOT") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
USER_PATH = os.path.join(_ROOT, "config", "presets_user.json")
_LOCK = threading.RLock()   # save/delete 里会再进 _read_user/_write_user，必须可重入
_CACHE = {"mtime": None, "list": []}


def user_mtime():
    """用户预设文件的 mtime（缩略图缓存要靠它判失效）。文件不存在返回 0。"""
    try:
        return os.stat(USER_PATH).st_mtime
    except OSError:
        return 0.0


def _read_user():
    """读用户预设；按 mtime 缓存，外部手改文件也能立刻读到。"""
    mt = user_mtime()
    with _LOCK:
        if _CACHE["mtime"] == mt:
            return _CACHE["list"]
    items = []
    if mt:
        try:
            with open(USER_PATH, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                raw = raw.get("presets") or []
            for p in raw if isinstance(raw, list) else []:
                if not isinstance(p, dict):
                    continue
                sid = str(p.get("id") or "")
                steps = p.get("steps") or []
                if not sid or not steps:
                    continue
                items.append({
                    "id": sid,
                    "name": str(p.get("name") or sid),
                    "source": str(p.get("source") or "自定义"),
                    "note": str(p.get("note") or ""),
                    "scaled": False,          # 用户预设：参数就是他滑杆上的原值，不再按图宽缩放
                    "steps": [{"filter": str(s.get("filter") or ""),
                               "params": dict(s.get("params") or {})} for s in steps if s.get("filter")],
                })
        except (OSError, ValueError):
            items = []
    with _LOCK:
        _CACHE["mtime"] = mt
        _CACHE["list"] = items
    return items


def _write_user(items):
    d = os.path.dirname(USER_PATH)
    if d and not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
    tmp = USER_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"presets": items}, f, ensure_ascii=False, indent=1)
    os.replace(tmp, USER_PATH)
    with _LOCK:
        _CACHE["mtime"] = None      # 下次读重新加载


def save_user(name, steps, pid=None):
    """存一条用户预设。pid 有值 = 覆盖同 id 的那条（用于「改完再存」）。"""
    name = str(name or "").strip()
    if not name:
        raise ValueError("预设要有名字")
    clean = []
    for s in steps or []:
        nm = str((s or {}).get("filter") or "").strip()
        if not nm:
            continue
        params = {}
        for k, v in ((s or {}).get("params") or {}).items():
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                continue
            params[str(k)] = float(v)
        clean.append({"filter": nm, "params": params})
    if not clean:
        raise ValueError("预设里没有可用的步骤")
    pid = str(pid or "").strip() or ("u-%d" % int(time.time() * 1000))
    if not pid.startswith("u-"):
        raise ValueError("内置预设不能覆盖")
    with _LOCK:
        items = [dict(p) for p in _read_user()]
        rec = {"id": pid, "name": name, "source": "自定义", "note": "",
               "steps": clean}
        hit = False
        for i, p in enumerate(items):
            if p.get("id") == pid:
                items[i] = rec
                hit = True
                break
        if not hit:
            items.append(rec)
        _write_user(items)
    return rec


def delete_user(pid):
    pid = str(pid or "").strip()
    if not pid.startswith("u-"):
        raise ValueError("内置预设不能删")
    with _LOCK:
        items = [dict(p) for p in _read_user()]
        keep = [p for p in items if p.get("id") != pid]
        if len(keep) == len(items):
            return False
        _write_user(keep)
    return True


def all_presets():
    """用户的在前、内置的在后（自己攒的应该先看见）。"""
    out = []
    for p in _read_user():
        out.append(dict(p, builtin=False))
    for p in PRESETS:
        out.append(dict(p, builtin=True, scaled=True))
    return out


def _scale(step, width, scaled=True):
    """把一步的像素参数按 width/REF_WIDTH 缩放（用户预设不缩放）。"""
    if not scaled:
        return dict(step.get("params") or {})
    k = max(0.15, float(width or REF_WIDTH) / REF_WIDTH)
    out = {}
    for key, val in (step.get("params") or {}).items():
        if key in PIXEL_KEYS and isinstance(val, (int, float)):
            v = float(val) * k
            out[key] = round(v, 2) if key not in ("grain", "size") else max(1, int(round(v)))
        else:
            out[key] = val
    return out


def get(pid):
    for p in all_presets():
        if p["id"] == pid:
            return p
    return None


def steps_for(pid, width=None, overrides=None):
    """给 /apply、/preview 用：[{plugin, params:{filter, ...}}]。

    overrides 是面板调过的值：{"0": {"blur": 20}, "1": {...}}（按步骤序号），
    builtin 预设里这些值仍是 1500px 标定口径，所以和原参数一起缩放；
    user 预设本来就是原值，直接覆盖。
    """
    p = get(pid)
    if not p:
        raise ValueError("unknown preset: %r" % pid)
    scaled = bool(p.get("scaled", True))
    ov = overrides or {}
    out = []
    for i, st in enumerate(p["steps"]):
        merged = dict(st.get("params") or {})
        patch = ov.get(str(i)) or ov.get(i) or {}
        if isinstance(patch, dict):
            for k, v in patch.items():
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    merged[str(k)] = float(v)
        params = {"filter": st["filter"]}
        params.update(_scale({"params": merged}, width, scaled))
        out.append({"plugin": "fx.filters", "params": params})
    return out


def catalogue(width=None):
    """给面板：预设清单（含步骤名，供显示成「A → B」，以及每步参数供调数值）。"""
    out = []
    for p in all_presets():
        scaled = bool(p.get("scaled", True))
        out.append({
            "id": p["id"],
            "name": p["name"],
            "source": p.get("source") or "",
            "note": p.get("note") or "",
            "builtin": bool(p.get("builtin", True)),
            "scaled": scaled,
            "steps": [s["filter"] for s in p["steps"]],
            "params": [dict({"filter": s["filter"]}, **_scale(s, width, scaled)) for s in p["steps"]],
        })
    return out
