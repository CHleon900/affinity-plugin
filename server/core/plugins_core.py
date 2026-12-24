"""插件清单与启停状态（供 Affinity 内宿主脚本与 DSH 侧统一面板共用一份）。

M3 真源：plugins/<id>/manifest.json —— 目录里有 manifest.json 就是一个插件，加插件=加目录。
旧 plugin/catalog.json 只在 plugins/ 没有任何 manifest 时兜底（兼容旧脚本/旧测试）。
配置：plugin/config/plugins.json（启停状态，路径不变）。
"""

import json
import os
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.environ.get("AFFINITY_PLUGIN_ROOT") or os.path.abspath(os.path.join(HERE, "..", ".."))
PLUGIN_DIR = os.path.join(ROOT_DIR, "plugin")


def plugin_dir():
    return os.environ.get("AFFINITY_PLUGIN_DIR") or PLUGIN_DIR


def plugins_dir():
    """M3 真源目录：plugins/<id>/manifest.json。"""
    # AFFINITY_PACKS_DIR 是同一份真源的别名（plugin_packs 用这个名字），
    # 两个变量写哪个都得落在同一个目录，否则「装好了但面板看不见」。
    return (os.environ.get("AFFINITY_PLUGINS_DIR")
            or os.environ.get("AFFINITY_PACKS_DIR")
            or os.path.join(ROOT_DIR, "plugins"))


def catalog_path():
    """旧清单，仅作兜底。"""
    return os.path.join(plugin_dir(), "catalog.json")


def config_path():
    return os.environ.get("AFFINITY_PLUGIN_CONFIG") or os.path.join(plugin_dir(), "config", "plugins.json")


def _read_json(path, fallback):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return fallback


def _load_plugins_dir():
    """读 plugins/<id>/manifest.json。id 缺省用目录名；按 order 再按 id 排。"""
    root = plugins_dir()
    if not os.path.isdir(root):
        return []
    try:
        names = os.listdir(root)
    except OSError:
        return []
    items = []
    for name in names:
        d = os.path.join(root, name)
        mf = os.path.join(d, "manifest.json")
        if not os.path.isdir(d) or not os.path.isfile(mf):
            continue
        p = _read_json(mf, None)
        if not isinstance(p, dict):
            continue
        q = dict(p)
        q.setdefault("id", name)
        q["dir"] = d
        items.append(q)
    def _key(p):
        try:
            return (int(p.get("order", 9999)), str(p.get("id", "")))
        except (TypeError, ValueError):
            return (9999, str(p.get("id", "")))
    items.sort(key=_key)
    return items


def load_catalog():
    items = _load_plugins_dir()
    if items:
        return {"version": 1, "source": "plugins", "plugins": items}
    cat = _read_json(catalog_path(), {"version": 1, "plugins": []})
    if not isinstance(cat, dict) or not isinstance(cat.get("plugins"), list):
        return {"version": 1, "plugins": [], "source": "legacy-catalog"}
    out = dict(cat)
    out["source"] = "legacy-catalog"
    for p in out.get("plugins") or []:
        if isinstance(p, dict):
            p.setdefault("dir", os.path.join(plugins_dir(), str(p.get("id", ""))))
    return out


def default_config(catalog=None):
    cat = catalog or load_catalog()
    enabled = {}
    for p in cat.get("plugins") or []:
        enabled[str(p.get("id"))] = p.get("available", True) is not False
    return {"version": 1, "enabled": enabled}


def load_config():
    cat = load_catalog()
    cfg = _read_json(config_path(), None)
    if not isinstance(cfg, dict) or not isinstance(cfg.get("enabled"), dict):
        return default_config(cat)
    # 新装插件若不在旧配置里，按可用性补默认值（不清掉用户已有的开关）
    for p in cat.get("plugins") or []:
        pid = str(p.get("id"))
        cfg["enabled"].setdefault(pid, p.get("available", True) is not False)
    return cfg


def save_config(cfg):
    cat = load_catalog()
    if not isinstance(cfg, dict) or not isinstance(cfg.get("enabled"), dict):
        raise ValueError("config must be {'enabled': {pluginId: bool}}")
    known = {str(p.get("id")): p for p in cat.get("plugins") or []}
    unknown = sorted(k for k in cfg["enabled"] if k not in known)
    if unknown:
        raise ValueError("unknown plugin id(s): " + ", ".join(unknown))
    norm = {"version": 1, "enabled": {}}
    for pid, p in known.items():
        val = bool(cfg["enabled"].get(pid, p.get("available", True) is not False))
        if p.get("available", True) is False:
            val = False  # 未实现的插件不允许被打开
        norm["enabled"][pid] = val
    path = config_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(norm, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)
    return norm


def _filters_of(pid, p):
    """manifest 里像素滤镜清单：可以是列表，也可以是 "*"（由插件装载后自报）。
    "*" 的情况去 plugin_packs 的注册表取，取不到就返回空——不在这里猜。"""
    spec = (p.get("provides") or {}).get("pixel_filters")
    if isinstance(spec, list):
        return [{"key": s.get("key"), "name": s.get("name"), "group": s.get("group")}
                for s in spec if isinstance(s, dict)]
    if spec == "*":
        try:
            from . import plugin_packs
            reg = plugin_packs.registry()
            return [{"key": f["key"], "name": f.get("name"), "group": f.get("group"),
                     "hidden": bool(f.get("hidden"))}
                    for f in reg["filters"].values() if f.get("pack") == pid]
        except Exception:  # noqa: BLE001
            return []
    return []


def overview():
    cat = load_catalog()
    cfg = load_config()
    items = []
    for p in cat.get("plugins") or []:
        pid = str(p.get("id"))
        d = p.get("dir")
        items.append({
            "id": pid,
            "name": p.get("name"),
            "version": p.get("version"),
            "kind": p.get("kind"),
            "about": p.get("about"),
            "available": p.get("available", True) is not False,
            "enabled": bool(cfg["enabled"].get(pid)),
            "params": p.get("params") or [],
            "schema": p.get("schema"),
            "entry": p.get("entry"),
            "filters": _filters_of(pid, p),
            "order": p.get("order", 9999),
            "dir": d,
            "manifest": os.path.join(d, "manifest.json") if d else None,
        })
    return {
        "ok": True,
        "source": cat.get("source", "plugins"),
        "plugins_dir": plugins_dir(),
        "catalog": catalog_path(),
        "config": config_path(),
        "version": cat.get("version", 1),
        "updated": cat.get("updated"),
        "items": items,
        "enabled_count": sum(1 for i in items if i["enabled"]),
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
