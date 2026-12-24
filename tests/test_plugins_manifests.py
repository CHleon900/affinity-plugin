#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""plugins_core 的 M3 真源回归：plugins/<id>/manifest.json、order 排序、老 catalog 兜底。

跑法：python tests/test_plugins_manifests.py
"""
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "server"))
from core import plugins_core as pc  # noqa: E402

old = dict(os.environ)


def wr(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False)


def main():
    x = pc.overview()
    assert x["source"] == "plugins", x["source"]
    assert [i["id"] for i in x["items"]] == ["fx.filters", "ps.bridge"], x["items"]
    assert x["items"][0]["manifest"].endswith("manifest.json")

    tmp = tempfile.mkdtemp(prefix="affinity-manifests-")
    os.environ["AFFINITY_PLUGINS_DIR"] = tmp
    wr(os.path.join(tmp, "alpha", "manifest.json"), {"id": "alpha", "name": "A", "order": 20, "available": True})
    wr(os.path.join(tmp, "beta", "manifest.json"), {"name": "B", "order": 10, "available": False})
    os.makedirs(os.path.join(tmp, "noise"))  # no manifest -> ignored
    y = pc.overview()
    assert [i["id"] for i in y["items"]] == ["beta", "alpha"], [i["id"] for i in y["items"]]
    assert y["items"][1]["available"] is True and y["items"][0]["available"] is False
    assert y["source"] == "plugins", y["source"]

    os.environ["AFFINITY_PLUGINS_DIR"] = os.path.join(tmp, "does-not-exist")
    os.environ["AFFINITY_PLUGIN_DIR"] = tmp
    wr(os.path.join(tmp, "catalog.json"), {"version": 1, "plugins": [{"id": "old.one", "name": "O"}]})
    z = pc.overview()
    assert z["source"] == "legacy-catalog" and z["items"][0]["id"] == "old.one", z["items"]

    os.environ.clear(); os.environ.update(old)
    print("PASS  plugins manifests source / order / fallback")


if __name__ == "__main__":
    main()
