# -*- coding: utf-8 -*-
"""plugin_packs.py — 可拖动安装的插件包（闭源插件）装载器。

为什么要有这一层：管理器与宿主（本 server）是开源的，滤镜/特效的**算法**不开源。
算法以打包文件（.affpkg，就是一个 zip）分发，拖进管理器即安装；server 只负责
解包、校验、登记、调用，不认识任何具体滤镜。

包格式（API v1，manifest.json 在包根或唯一一级子目录里）：
  {
    "schema": "affinity-plugin/1",
    "id": "fx.gallery",              # [A-Za-z0-9._-]，装到 plugins/<id>/
    "name": "滤镜特效包",
    "version": "1.0.0",
    "kind": "filter",
    "entry": "lib/gallery.py",        # 相对包根
    "api": 1,
    "provides": {
      "pixel_filters": [
        {"key": "photocopy", "name": "影印", "group": "素描",
         "params": [{"key": "intensity", "name": "强度", "type": "num",
                     "min": 0, "max": 100, "step": 1, "default": 60}]}
      ]
    }
  }

entry 模块约定（二选一，推荐前者）：
  FILTERS = {"photocopy": fn}          # fn(image, params) -> Image/ndarray
  def apply(key, image, params): ...    # 统一入口

安全边界：只接受白名单后缀（.py/.json/.txt/.md/图片/.npy/.pyd 等），拒绝
绝对路径与 ..（zip slip），单包解压上限 64MB / 4000 条目；安装是「先解到
.staging，再原子换名」，失败不留半个插件。插件代码由用户自己拖入 = 用户信任它。
"""

import importlib.util
import json
import os
import shutil
import sys
import threading
import time
import zipfile

from PIL import Image

from . import plugins_core

SCHEMA = "affinity-plugin/1"
API_VERSION = 1
MAX_BYTES = 64 * 1024 * 1024
MAX_ENTRIES = 4000
ALLOWED_EXT = {".py", ".json", ".txt", ".md", ".png", ".jpg", ".jpeg", ".webp",
               ".gif", ".bmp", ".npy", ".npz", ".bin", ".pyd", ".so", ".dll"}
PACK_EXTS = (".affpkg", ".zip")

_LOCK = threading.RLock()
_REG = {"filters": {}, "packs": [], "errors": [], "stamp": 0}


def packs_dir():
    """插件包安装目录。默认就是 plugins/（与 plugins_core 同一真源）。"""
    return os.environ.get("AFFINITY_PACKS_DIR") or plugins_core.plugins_dir()


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _valid_id(s):
    return bool(s) and all(c.isascii() and (c.isalnum() or c in "._-") for c in s)


def _norm_rel(name):
    """zip 内路径规范化；返回 None 表示不安全（绝对路径 / 上跳 / 空名）。"""
    n = name.replace("\\", "/").strip("/")
    if not n or n.startswith("/") or ":" in n.split("/")[0]:
        return None
    parts = [p for p in n.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        return None
    return "/".join(parts)


def _safe_ext(rel):
    ext = os.path.splitext(rel)[1].lower()
    return ext in ALLOWED_EXT


def _manifest_of(root):
    """包根或唯一一级子目录里的 manifest.json。"""
    mf = os.path.join(root, "manifest.json")
    if os.path.isfile(mf):
        return mf
    subs = [d for d in os.listdir(root) if os.path.isdir(os.path.join(root, d))]
    if len(subs) == 1:
        mf = os.path.join(root, subs[0], "manifest.json")
        if os.path.isfile(mf):
            return mf
    return None


def _check_manifest(m):
    """返回 (ok, 错误串)。只做结构与 API 版本校验，不执行任何代码。"""
    if not isinstance(m, dict):
        return False, "manifest.json 不是 JSON 对象"
    if m.get("schema") and m["schema"] != SCHEMA:
        return False, "不认识的 schema：%s（本版只认 %s）" % (m["schema"], SCHEMA)
    pid = str(m.get("id") or "").strip()
    if not _valid_id(pid):
        return False, "manifest 缺少合法 id（只允许字母数字 . _ -）"
    try:
        api = int(m.get("api", 1))
    except (TypeError, ValueError):
        return False, "api 必须是整数"
    if api > API_VERSION:
        return False, "插件需要更新的宿主（api=%d > %d）" % (api, API_VERSION)
    entry = str(m.get("entry") or "").strip()
    if not entry or _norm_rel(entry) != entry.replace("\\", "/").strip("/"):
        return False, "entry 必须是包内相对路径"
    return True, ""


def _extract_zip(zip_path, stage):
    """白名单 + 大小/条目上限地解包；越界或后缀不允许直接抛 ValueError。"""
    total = 0
    with zipfile.ZipFile(zip_path) as z:
        infos = z.infolist()
        if len(infos) > MAX_ENTRIES:
            raise ValueError("包内条目过多（%d > %d）" % (len(infos), MAX_ENTRIES))
        for it in infos:
            rel = _norm_rel(it.filename)
            if rel is None:
                raise ValueError("包内路径不安全：%r" % it.filename)
            if it.is_dir():
                continue
            if not _safe_ext(rel):
                raise ValueError("包内不允许的文件类型：%s" % rel)
            total += it.file_size
            if total > MAX_BYTES:
                raise ValueError("解压后超过 %d MB" % (MAX_BYTES // 1024 // 1024))
            dst = os.path.join(stage, *rel.split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with z.open(it) as src, open(dst, "wb") as out:
                shutil.copyfileobj(src, out)


def install_from_zip(zip_path, allow_upgrade=True):
    """安装一个 .affpkg/.zip：解到 .staging → 校验 → 原子换成 plugins/<id>。"""
    if not os.path.isfile(zip_path):
        raise ValueError("找不到安装包：%s" % zip_path)
    if os.path.getsize(zip_path) > MAX_BYTES:
        raise ValueError("安装包超过 %d MB" % (MAX_BYTES // 1024 // 1024))
    root = packs_dir()
    os.makedirs(root, exist_ok=True)
    stamp = "%d-%d" % (int(time.time() * 1000), os.getpid())
    stage = os.path.join(root, ".staging-" + stamp)
    shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage)
    try:
        _extract_zip(zip_path, stage)
        mf = _manifest_of(stage)
        if not mf:
            raise ValueError("包里没有 manifest.json")
        m = _read_json(mf)
        ok, err = _check_manifest(m)
        if not ok:
            raise ValueError(err)
        pid = str(m["id"]).strip()
        src = os.path.dirname(mf)
        dest = os.path.join(root, pid)
        if os.path.isdir(dest) and not allow_upgrade:
            raise ValueError("插件 %s 已安装" % pid)
        # 先把新包挪到同盘的暂存名，再换掉旧目录：任何一步失败旧版本还在。
        ready = os.path.join(root, ".ready-" + stamp)
        if os.path.abspath(src) == os.path.abspath(stage):
            os.rename(stage, ready)
        else:
            os.rename(src, ready)
        trash = None
        if os.path.isdir(dest):
            trash = os.path.join(root, ".trash-" + stamp)
            os.rename(dest, trash)
        try:
            os.rename(ready, dest)
        except OSError:
            if trash:
                os.rename(trash, dest)
            raise
        if trash:
            shutil.rmtree(trash, ignore_errors=True)
        invalidate()
        return {"ok": True, "id": pid, "name": m.get("name") or pid,
                "version": m.get("version"), "dir": dest,
                "upgraded": bool(trash)}
    finally:
        shutil.rmtree(stage, ignore_errors=True)
        for d in os.listdir(root):
            if d.startswith(".ready-") and d.endswith(stamp):
                shutil.rmtree(os.path.join(root, d), ignore_errors=True)


def install_from_bytes(data, filename="plugin.affpkg"):
    """面板拖文件进来（webview 拿不到真实路径时）用：先落临时文件再走同一条路。"""
    ext = os.path.splitext(filename or "")[1].lower()
    if ext and ext not in PACK_EXTS:
        raise ValueError("只支持 %s（你给的是 %s）" % ("/".join(PACK_EXTS), ext))
    tmpdir = os.path.join(packs_dir(), ".inbox")
    os.makedirs(tmpdir, exist_ok=True)
    tmp = os.path.join(tmpdir, "%d-%d.zip" % (int(time.time() * 1000), os.getpid()))
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        return install_from_zip(tmp)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def uninstall(pid, remove_dir=True):
    """卸载：只删 plugins/<id>，不碰用户其它文件。"""
    if not _valid_id(str(pid or "")):
        raise ValueError("非法插件 id：%r" % pid)
    dest = os.path.join(packs_dir(), pid)
    if not os.path.isdir(dest):
        raise ValueError("没有安装插件 %s" % pid)
    if remove_dir:
        shutil.rmtree(dest)
    invalidate()
    return {"ok": True, "id": pid, "removed": remove_dir}


# --------------------------------------------------------------- 装载与注册表
def _enabled_map():
    try:
        return dict(plugins_core.load_config().get("enabled") or {})
    except Exception:  # noqa: BLE001
        return {}


def _load_module(pack_dir, entry, pid):
    path = os.path.join(pack_dir, *entry.replace("\\", "/").split("/"))
    if not os.path.isfile(path):
        raise ValueError("entry 不存在：%s" % entry)
    name = "affpkg_" + "".join(c if c.isalnum() else "_" for c in pid)
    if pack_dir not in sys.path:
        sys.path.insert(0, pack_dir)  # 让 entry 能 import 同包内的兄弟模块
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _fill_defaults(params, given):
    out = {}
    for p in params or []:
        k = p.get("key")
        if not k:
            continue
        out[k] = p.get("default")
    for k, v in (given or {}).items():
        if v is not None:
            out[k] = v  # 保留宿主保留键（_ppm 等），插件自己知道要不要读
    return out


def _as_image(obj):
    if isinstance(obj, Image.Image):
        return obj
    try:
        import numpy as np
        if isinstance(obj, np.ndarray):
            return Image.fromarray(obj)
    except Exception:  # noqa: BLE001
        pass
    raise ValueError("插件滤镜返回值不是图像（%s）" % type(obj).__name__)


def registry(force=False):
    """扫描 plugins/，装载已启用的包，返回 {filters, packs, errors}。带缓存。"""
    with _LOCK:
        if _REG["stamp"] and not force:
            return _REG
        enabled = _enabled_map()
        filters, packs, errors = {}, [], []
        root = packs_dir()
        names = []
        if os.path.isdir(root):
            names = sorted(n for n in os.listdir(root)
                           if not n.startswith(".") and os.path.isdir(os.path.join(root, n)))
        for name in names:
            d = os.path.join(root, name)
            m = _read_json(os.path.join(d, "manifest.json"))
            if not isinstance(m, dict):
                continue
            pid = str(m.get("id") or name)
            ok, err = _check_manifest(m)
            info = {"id": pid, "name": m.get("name") or pid, "version": m.get("version"),
                    "kind": m.get("kind"), "about": m.get("about"), "dir": d,
                    "enabled": bool(enabled.get(pid, True)), "filters": []}
            if not ok:
                # 老的「目录型插件」（fx.filters / ps.bridge，只有 id/params 没有 schema/entry）
                # 也住在 plugins\ 下，但它们不是可安装包：不报错、不列进 packs，由 plugins_core 负责。
                if not m.get("schema") and not str(m.get("entry") or "").strip():
                    continue
                info["error"] = err
                errors.append({"id": pid, "error": err})
                packs.append(info)
                continue
            spec = (m.get("provides") or {}).get("pixel_filters")
            if isinstance(spec, list):
                info["filters"] = [str(s.get("key")) for s in spec if s.get("key")]
            elif spec == "*":
                info["filters"] = ["*"]  # 装载后按模块 FILTERS 展开
            packs.append(info)
            if not info["enabled"]:
                continue
            if spec is not None and spec != "*" and not spec:
                continue
            try:
                mod = _load_module(d, str(m["entry"]), pid)
            except Exception as e:  # noqa: BLE001
                msg = "装载失败：%s: %s" % (type(e).__name__, e)
                info["error"] = msg
                errors.append({"id": pid, "error": msg})
                continue
            fn_map = getattr(mod, "FILTERS", None)
            meta = getattr(mod, "META", None) or {}
            if spec == "*":
                # 算法自报清单：包里有几个滤镜，manifest 不必跟着手抄一遍（少一处会漂移的真相）
                keys = list(fn_map.keys()) if isinstance(fn_map, dict) else list(meta.keys())
                spec = [{"key": k} for k in keys]
                info["filters"] = keys
            for s in spec:
                key = str(s.get("key") or "")
                if not key:
                    continue
                fn = None
                if isinstance(fn_map, dict):
                    fn = fn_map.get(key)
                if fn is None and hasattr(mod, "apply"):
                    fn = (lambda mm, kk: (lambda img, params: mm.apply(kk, img, params)))(mod, key)
                if fn is None:
                    errors.append({"id": pid, "error": "缺少滤镜实现：%s" % key})
                    continue
                if key in filters:
                    errors.append({"id": pid, "error": "滤镜 key 与 %s 冲突：%s"
                                   % (filters[key]["pack"], key)})
                    continue
                mm = meta.get(key) if isinstance(meta, dict) else None
                mm = mm if isinstance(mm, dict) else {}
                filters[key] = {
                    "key": key, "pack": pid,
                    "name": s.get("name") or mm.get("name") or key,
                    "group": s.get("group") or mm.get("group") or "插件",
                    "params": s.get("params") or mm.get("params") or [],
                    # hidden：预设/AI 内部积木（如模糊、去色），不进用户滤镜清单
                    "hidden": bool(s.get("hidden", mm.get("hidden", False))),
                    "about": s.get("about") or mm.get("about"), "fn": fn}
        _REG.update({"filters": filters, "packs": packs, "errors": errors,
                     "stamp": int(time.time() * 1000)})
        return _REG


def invalidate():
    with _LOCK:
        _REG.update({"filters": {}, "packs": [], "errors": [], "stamp": 0})


def filter_meta(include_hidden=False):
    reg = registry()
    return [{k: v for k, v in f.items() if k != "fn"}
            for f in reg["filters"].values() if include_hidden or not f.get("hidden")]


def has_filter(key):
    return key in registry()["filters"]


def render(key, image, params=None):
    reg = registry()
    f = reg["filters"].get(key)
    if not f:
        raise ValueError("没有这个插件滤镜：%s" % key)
    vals = _fill_defaults(f.get("params"), params)
    out = f["fn"](image, vals)
    return _as_image(out)


def packs_overview():
    reg = registry(force=True)
    return {"ok": True, "packs_dir": packs_dir(), "api": API_VERSION,
            "packs": reg["packs"], "filters": filter_meta(include_hidden=True),
            "errors": reg["errors"],
            "time": time.strftime("%Y-%m-%d %H:%M:%S")}
