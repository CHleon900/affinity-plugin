# -*- coding: utf-8 -*-
"""tools_bridge.py — 把 LEON 现成的抠图工具链（cutout.py / selectcut.py / sam2_engine.py）挂进来。

为什么不复制一份源码：
  那两个脚本是活的（还在被改进），复制会产生两套实现漂移。这里只在 sys.path 上挂目录、
  直接 import 它们的纯函数，保证「单一真源」。将来若要自包含发布，只改本文件（把 import
  换成 vendored 副本），上层 core 与 transport 一行不动。

目录优先级：
  1) 环境变量 AFFINITY_FX_TOOLS_DIR
  2) 默认 D:/02-Projects/we together/tools
"""
import os
import sys
import threading

# 外部抠图工具链所在目录：机器相关，必须由 AFFINITY_FX_TOOLS_DIR 指定；未设置时视为未配置。
DEFAULT_TOOLS_DIR = os.environ.get("AFFINITY_FX_TOOLS_DIR", "")

_LOCK = threading.Lock()
_CACHE = {}


def tools_dir():
    return os.environ.get("AFFINITY_FX_TOOLS_DIR", DEFAULT_TOOLS_DIR)


def _ensure_path():
    d = tools_dir()
    if not os.path.isdir(d):
        raise RuntimeError(
            "cutout tools dir not found: %s\n"
            "set AFFINITY_FX_TOOLS_DIR to the folder containing cutout.py / selectcut.py"
            % d
        )
    if d not in sys.path:
        sys.path.insert(0, d)
    return d


def load(name):
    """Import one of the vendored-free tool modules (cutout / selectcut / sam2_engine)."""
    with _LOCK:
        if name in _CACHE:
            return _CACHE[name]
        _ensure_path()
        mod = __import__(name)
        _CACHE[name] = mod
        return mod


def cutout():
    return load("cutout")


def selectcut():
    return load("selectcut")
