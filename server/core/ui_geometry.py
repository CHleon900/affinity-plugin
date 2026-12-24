"""读 Affinity 文档视图两根滚动条的交界点（画布可视区右下内角），给悬浮球定位用。

为什么不用窗口矩形：Affinity 窗口右下角是右侧面板和状态栏，球停在那儿会压住滚动条；
用户要求球「贴在这两个滚动条交界的靠里位置」。窗口内部几何只有 UI Automation 拿得到，
而 UIA 从 Tauri 的 Rust 进程里只看到 1 个节点（Control/RawView 都一样），从 python 进程里正常，
所以这一段放在后端做：Rust 每 1.2s 轮询 /v1/ui/scrollcorner。

成本控制：一次 UIA 走树约 0.6s（236 个节点），窗口查找约 0.11s，所以只在「窗口矩形变了 / 缓存超过 5s /
窗口句柄失效」时才重算；平时只做一次 GetWindowRect（微秒级）。

**为什么所有 UIA 调用都塞进一个专职线程**：后端是 ThreadingHTTPServer，每个请求一个新线程，
而 uiautomation / COM 是 apartment 模型——文档（uiautomation.py:10252）明确要求「在新线程里先调
InitializeUIAutomationInCurrentThread」，且「不能把某线程创建的 Control/Pattern 拿到另一线程用」。
早期实现直接在请求线程里走树，实测 python.exe 会以 access violation 死掉（故障模块 _ctypes.pyd、
异常码 0xc0000005、偏移 0x7e0d），进程整个消失 → 管理器看护再拉起 → 「后端每十几秒崩一次」。
改成「一个常驻线程 + 队列」后，COM 只在这一个 apartment 里初始化与使用，跨线程只传整数句柄。
"""

import ctypes
import queue
import threading
import time
from ctypes import wintypes

_LOCK = threading.Lock()
_CACHE = {"t": 0.0, "val": None, "hwnd": 0, "rect": None}
_TTL = 5.0

_WORKER_LOCK = threading.Lock()
_JOBS = queue.Queue()
_WORKER = {"thread": None}


def _user32():
    u = ctypes.windll.user32
    u.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    u.GetWindowRect.restype = ctypes.c_bool
    u.IsWindow.argtypes = [wintypes.HWND]
    u.IsWindow.restype = ctypes.c_bool
    return u


def _rect_of(hwnd):
    r = wintypes.RECT()
    if not _user32().GetWindowRect(hwnd, ctypes.byref(r)):
        return None
    return (r.left, r.top, r.right - r.left, r.bottom - r.top)


def _uia_thread():
    """常驻 UIA 线程：本线程内初始化 COM，之后所有 UIA 调用都在这里跑。"""
    try:
        import uiautomation as auto

        auto.InitializeUIAutomationInCurrentThread()
    except Exception:  # UIA 不可用就让具体调用自己报错，线程继续活着接活
        pass
    while True:
        fn, box, done = _JOBS.get()
        try:
            box["v"] = fn()
        except BaseException as e:  # noqa: BLE001 —— 原样带回调用方
            box["e"] = e
        finally:
            done.set()


def _in_uia(fn, timeout=15.0):
    """把 fn 丢给常驻 UIA 线程执行，等结果（超时抛 TimeoutError）。"""
    with _WORKER_LOCK:
        t = _WORKER["thread"]
        if t is None or not t.is_alive():
            t = threading.Thread(target=_uia_thread, name="uia", daemon=True)
            t.start()
            _WORKER["thread"] = t
    box, done = {}, threading.Event()
    _JOBS.put((fn, box, done))
    if not done.wait(timeout):
        raise TimeoutError("uia job timeout after %.1fs" % timeout)
    if "e" in box:
        raise box["e"]
    return box.get("v")


def _find_hwnd_in_uia():
    """标题精确等于 Affinity 的主窗；找不到返回 0。"""
    import uiautomation as auto

    win = auto.WindowControl(searchDepth=1, Name="Affinity")
    if not win.Exists(0.4):
        return 0
    return int(win.NativeWindowHandle or 0)


def _scroll_corner_in_uia(hwnd):
    """返回 (x, y, vrect, hrect) 或 None；x,y = 竖条左缘 + 横条顶边（画布右下内角）。"""
    import uiautomation as auto

    win = auto.ControlFromHandle(hwnd)
    verts, hors = [], []
    budget = [5000]

    def walk(c, depth):
        if depth > 12 or budget[0] <= 0:
            return
        for ch in c.GetChildren():
            budget[0] -= 1
            if budget[0] <= 0:
                return
            try:
                if ch.ControlTypeName == "ScrollBarControl":
                    r = ch.BoundingRectangle
                    w, h = r.width(), r.height()
                    if w > 0 and h > 0:
                        (verts if h > w else hors).append((r.left, r.top, w, h))
            except Exception:
                pass
            walk(ch, depth + 1)

    walk(win, 0)
    best, best_area = None, 0
    for v in verts:
        for h in hors:
            if abs((h[0] + h[2]) - v[0]) > 4:  # 横条右缘贴着竖条左缘（两者交于角落）
                continue
            if h[1] < v[1] or h[1] > v[1] + v[3] + 4:  # 横条顶边落在竖条纵向范围内
                continue
            area = v[2] * v[3] + h[2] * h[3]
            if area > best_area:
                best_area, best = area, (v[0], h[1], v, h)
    return best


def _find_hwnd():
    return _in_uia(_find_hwnd_in_uia, timeout=6.0)


def _scroll_corner(hwnd):
    return _in_uia(lambda: _scroll_corner_in_uia(hwnd), timeout=15.0)


def scroll_corner(force=False):
    """返回 {ok, x, y, v, h, ms, err, cached}。x,y = 两根滚动条交界点（物理像素）。"""
    t0 = time.time()
    with _LOCK:
        hwnd = _CACHE["hwnd"]
        if not hwnd or not _user32().IsWindow(hwnd):
            hwnd = _find_hwnd()
            _CACHE["hwnd"] = hwnd
            _CACHE["rect"] = None
            _CACHE["val"] = None
        if not hwnd:
            _CACHE["val"] = {"ok": False, "x": 0, "y": 0, "err": "no-affinity-window"}
            return dict(_CACHE["val"], ms=int((time.time() - t0) * 1000), cached=False)
        rect = _rect_of(hwnd)
        fresh = _CACHE["val"] is not None and (time.time() - _CACHE["t"]) < _TTL
        if not force and fresh and rect is not None and rect == _CACHE["rect"]:
            v = dict(_CACHE["val"])
            v["cached"] = True
            v["ms"] = int((time.time() - t0) * 1000)
            return v
        try:
            best = _scroll_corner(hwnd)
        except Exception as e:  # uiautomation 缺失 / UIA 访问失败 / 线程超时
            best, err = None, "%s: %s" % (type(e).__name__, e)
        else:
            err = "" if best else "no-scrollbar-pair"
        if best:
            val = {"ok": True, "x": best[0], "y": best[1], "v": best[2], "h": best[3], "err": ""}
        else:
            val = {"ok": False, "x": 0, "y": 0, "err": err}
        val["ms"] = int((time.time() - t0) * 1000)
        val["cached"] = False
        _CACHE["t"] = time.time()
        _CACHE["val"] = val
        _CACHE["rect"] = rect
        return dict(val)
