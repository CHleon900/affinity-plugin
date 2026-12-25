# -*- coding: utf-8 -*-
"""读 Affinity 顶部上下文工具条（ContextBarHost）的控件签名，给「长相即工具」用。

依据：2026-12-25 真机实测（Affinity 3.3.4.5118，125% DPI）：
- ContextBarHost 是 Affinity 主窗的直接子节点，ClassName="ContextBarHost"，y≈108–147；
- 直接取它的子节点只要 ~106 ms（找 host 65 ms + 读 21 个子节点 41 ms），不必走 236 节点的全树；
- 画笔家族有 CheckBox「稳定器」与「笔画宽度 / 不透明度」，控件集随工具家族变化。

纪律：所有 UIA 调用必须走 ui_geometry._in_uia（单常驻 COM 线程），否则后端会 AV 崩溃（见 §14.3）。
签名不含用户正在输入的数值（12 px / 100 % / 25 归一成 #N），不含坐标，不含笔画内容。
"""

import hashlib
import json
import os
import re
import time

from . import ui_geometry

_NUM = re.compile(r"^\s*[-+]?\d+(?:[.,]\d+)?\s*(?:px|pt|%|mm|cm)?\s*$", re.I)
_TYPE_SHORT = {
    "ButtonControl": "B",
    "CheckBoxControl": "C",
    "ComboBoxControl": "O",
    "TextControl": "T",
    "SeparatorControl": "S",
    "ToolBarControl": "W",
    "EditControl": "E",
    "SliderControl": "L",
    "CustomControl": "X",
}
_TABLE_FILE = "tool_signatures.json"


def _table_path():
    root = os.environ.get("AFFINITY_PLUGIN_ROOT")
    if not root:
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    cfg = os.path.join(root, "config")
    os.makedirs(cfg, exist_ok=True)
    return os.path.join(cfg, _TABLE_FILE)


def _read_table():
    try:
        with open(_table_path(), "r", encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and isinstance(d.get("map"), dict):
            return d
    except (OSError, ValueError):
        pass
    return {"version": 1, "map": {}, "samples": 0}


def _write_table(d):
    tmp = _table_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, _table_path())


def _sig_in_uia(hwnd):
    """在常驻 UIA 线程内读 ContextBarHost 子控件集合 → (sig, names, err)。"""
    import uiautomation as auto

    win = auto.ControlFromHandle(hwnd)
    host = None
    for ch in win.GetChildren():
        try:
            if (ch.ClassName or "") == "ContextBarHost":
                host = ch
                break
        except Exception:
            continue
    if host is None:
        return "", [], "no-ContextBarHost"
    items, names = [], []
    for ch in host.GetChildren():
        try:
            r = ch.BoundingRectangle
            if r.width() <= 0 or r.height() <= 0:
                continue
            ct = ch.ControlTypeName or ""
            aid = ch.AutomationId or ""
            nm = (ch.Name or "").strip()
            if _NUM.match(nm):
                nm = "#N"
            if nm and nm not in names:
                names.append(nm)
            items.append("%s:%s:%s" % (_TYPE_SHORT.get(ct, ct), aid, nm))
        except Exception:
            continue
    if not items:
        return "", names, "empty-ContextBarHost"
    raw = "|".join(items)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12], names, ""


def context_signature(hwnd=0):
    """返回 {ok, sig, names, ms, err}；hwnd=0 时自己找 Affinity 主窗。"""
    t0 = time.time()
    if not hwnd:
        hwnd = ui_geometry._find_hwnd()
    if not hwnd:
        return {"ok": False, "sig": "", "names": [], "ms": int((time.time() - t0) * 1000), "err": "no-affinity-window"}
    try:
        sig, names, err = ui_geometry._in_uia(lambda: _sig_in_uia(hwnd), timeout=6.0)
    except Exception as e:
        sig, names, err = "", [], "%s: %s" % (type(e).__name__, e)
    return {"ok": bool(sig), "sig": sig, "names": names,
            "ms": int((time.time() - t0) * 1000), "err": err}


def learn(sig, key, name, names=None):
    """攒 (signature→tool) 表。只存工具名/键位与控件名，不存画布内容。"""
    sig = (sig or "").strip()
    key = (key or "").strip().upper()
    name = (name or "").strip()
    if not sig or not name:
        return {"ok": False, "err": "missing sig/name", "count": len(_read_table()["map"])}
    d = _read_table()
    old = d["map"].get(sig)
    is_new = old is None
    d["map"][sig] = {"key": key, "name": name, "names": names or [], "at": int(time.time()), "samples": (old or {}).get("samples", 0) + 1}
    d["samples"] = d.get("samples", 0) + 1
    _write_table(d)
    return {"ok": True, "new": is_new, "count": len(d["map"]), "sig": sig, "name": name}


def lookup(sig):
    d = _read_table()
    row = d["map"].get((sig or "").strip())
    return {"ok": bool(row), "tool": row, "count": len(d["map"])}


def table():
    d = _read_table()
    return {"ok": True, "count": len(d["map"]), "samples": d.get("samples", 0), "map": d["map"]}