#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Affinity 插件 · 悬浮窗界面（φ40 悬浮钮 + 300×420 面板）"""
import json
import urllib.request
from pathlib import Path
import ctypes
import tkinter as tk

# 让 Tk 拿到物理像素坐标（本机 125% 缩放下 Tk 默认只看到 1536×864，会把窗口放到屏幕外）
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

PAPER = "#F5EDDC"
PANEL = "#F3EFE5"
INK = "#181818"
DIM = "#57534C"
WEAK = "#8F8B81"
ACCENT = "#C2662F"
BORDER = "#D1CDC0"
FONT = "Microsoft YaHei UI"

import sys

if getattr(sys, "frozen", False):   # PyInstaller：exe 就在安装目录里
    HERE = Path(sys.executable).resolve().parent
    ROOT = HERE
else:                               # 源码运行：ui/ 的上一层是安装目录
    HERE = Path(__file__).resolve().parent
    ROOT = HERE.parent


def _port():
    for c in (ROOT / "config" / "endpoint.json", Path("D:/AI AGENT/AffinityPlugin/config/endpoint.json")):
        try:
            return int(json.loads(c.read_text(encoding="utf-8")).get("port", 8799))
        except Exception:
            pass
    return 8799


PORT = _port()


def api_json(path, timeout=3):
    with urllib.request.urlopen("http://127.0.0.1:%d%s" % (PORT, path), timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def fetch_plugins():
    try:
        return api_json("/v1/plugins")
    except Exception as e:
        return {"ok": False, "error": str(e), "items": []}


class FloatUI:
    def __init__(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.panel = None
        self.active = 0
        self.data = fetch_plugins()
        self._drag = None
        self._pd = None
        self.make_button()
        self.root.after(3000, self.refresh)

    # ---------- 悬浮钮 φ40 ----------
    def make_button(self):
        s = 40
        self.btn = tk.Toplevel(self.root)
        self.btn.overrideredirect(True)
        self.btn.attributes("-topmost", True)
        self.btn.geometry("%dx%d+%d+%d" % (s, s, 1860, 1010))
        key = "#FF00FE"
        self.btn.configure(bg=key)
        try:
            self.btn.attributes("-transparentcolor", key)
        except Exception:
            pass
        self.btn_c = tk.Canvas(self.btn, width=s, height=s, highlightthickness=0, bg=key)
        self.btn_c.pack()
        self.btn_c.create_oval(1, 1, s - 1, s - 1, fill=PAPER, outline=BORDER)
        self.btn_c.create_oval(8, 8, s - 8, s - 8, fill=ACCENT, outline="")
        self.btn_c.create_text(s // 2, s // 2, text="\u2261", fill="#FFFFFF", font=(FONT, 12, "bold"))
        self.btn_c.configure(cursor="hand2")
        self.btn_c.bind("<ButtonPress-1>", self.drag_start)
        self.btn_c.bind("<B1-Motion>", self.drag_move)
        self.btn_c.bind("<ButtonRelease-1>", self.drag_end)
        self.btn_c.bind("<Double-Button-1>", lambda e: self.btn.geometry("+1860+1010"))
        self.btn_c.bind("<Button-3>", self.popmenu)

    def popmenu(self, e):
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label="退出", command=self.root.destroy)
        m.tk_popup(e.x_root, e.y_root)

    def drag_start(self, e):
        self._drag = (e.x_root, e.y_root, self.btn.winfo_x(), self.btn.winfo_y(), True)

    def drag_move(self, e):
        if not self._drag:
            return
        x0, y0, wx, wy, click = self._drag
        dx, dy = e.x_root - x0, e.y_root - y0
        if abs(dx) > 3 or abs(dy) > 3:
            self._drag = (x0, y0, wx, wy, False)
            self.btn.geometry("+%d+%d" % (wx + dx, wy + dy))

    def drag_end(self, e):
        was_click = bool(self._drag and self._drag[4])
        self._drag = None
        if was_click:
            self.toggle()
            return
        x, y = self.btn.winfo_x(), self.btn.winfo_y()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        if x < 16: x = 12
        if y < 16: y = 12
        if x + 40 > sw - 16: x = sw - 52
        if y + 40 > sh - 16: y = sh - 52
        self.btn.geometry("+%d+%d" % (x, y))
        self.place_panel()

    # ---------- 面板 300×420 ----------
    def toggle(self):
        if self.panel:
            self.panel.destroy(); self.panel = None
        else:
            self.open_panel()

    def place_panel(self):
        if not self.panel: return
        bx, by = self.btn.winfo_x(), self.btn.winfo_y()
        x = bx - 300 - 12
        if x < 8: x = bx + 52
        y = by - 420 + 40
        if y < 8: y = 8
        self.panel.geometry("300x420+%d+%d" % (x, y))

    def open_panel(self):
        p = tk.Toplevel(self.root)
        p.overrideredirect(True)
        p.attributes("-topmost", True)
        p.configure(bg=PAPER)
        self.panel = p
        bar = tk.Frame(p, bg=PAPER, height=38)
        bar.pack(fill="x")
        bar.pack_propagate(False)
        self.tabs = []
        for i, nm in enumerate(["插件", "滤镜库", "运行", "设置"]):
            f = tk.Frame(bar, bg=PAPER)
            f.pack(side="left", padx=(10 if i == 0 else 2, 2))
            lbl = tk.Label(f, text=nm, font=(FONT, 10), bg=PAPER, fg=DIM, pady=8, cursor="hand2")
            lbl.pack()
            line = tk.Frame(f, bg=PAPER, height=2)
            line.pack(fill="x")
            lbl.bind("<Button-1>", lambda e, i=i: self.show_tab(i))
            self.tabs.append((lbl, line))
        xb = tk.Label(bar, text="\u2715", font=(FONT, 10), bg=PAPER, fg=WEAK, cursor="hand2")
        xb.pack(side="right", padx=10)
        xb.bind("<Button-1>", lambda e: self.toggle())
        tk.Frame(p, bg=BORDER, height=1).pack(fill="x")
        self.body = tk.Frame(p, bg=PANEL)
        self.body.pack(fill="both", expand=True)
        self.status = tk.Label(p, text="", anchor="w", bg=PAPER, fg=WEAK, font=(FONT, 8))
        self.status.pack(fill="x")
        bar.bind("<ButtonPress-1>", self.pdrag_start)
        bar.bind("<B1-Motion>", self.pdrag_move)
        self.place_panel()
        self.show_tab(self.active)

    def pdrag_start(self, e):
        self._pd = (e.x_root, e.y_root, self.panel.winfo_x(), self.panel.winfo_y())

    def pdrag_move(self, e):
        if self._pd:
            x0, y0, wx, wy = self._pd
            self.panel.geometry("+%d+%d" % (wx + e.x_root - x0, wy + e.y_root - y0))

    def show_tab(self, i):
        self.active = i
        for j, (lbl, line) in enumerate(self.tabs):
            lbl.configure(fg=INK if j == i else DIM)
            line.configure(bg=ACCENT if j == i else PAPER)
        for w in self.body.winfo_children():
            w.destroy()
        if i == 0:
            self.build_plugins()
        elif i == 1:
            self.build_filters()
        elif i == 2:
            self.build_run()
        else:
            self.build_settings()
        self.status.configure(text="  \u25cf 后端 127.0.0.1:%d" % PORT)

    def build_plugins(self):
        items = self.data.get("items", [])
        n_on = sum(1 for x in items if x.get("enabled"))
        tk.Label(self.body, text="PLUGIN DECK   %d 载入 · %d 启用" % (len(items), n_on),
                 bg=PANEL, fg=WEAK, font=(FONT, 8), anchor="w").pack(fill="x", padx=12, pady=(10, 4))
        for it in items:
            row = tk.Frame(self.body, bg=PANEL)
            row.pack(fill="x", padx=12, pady=(4, 0))
            tk.Label(row, text=it.get("name", ""), bg=PANEL,
                     fg=INK if it.get("available") else WEAK, font=(FONT, 10, "bold")).pack(side="left")
            tk.Label(row, text=("\u25cf" if it.get("enabled") else "\u25cb"), bg=PANEL,
                     fg=ACCENT if it.get("enabled") else BORDER, font=(FONT, 12)).pack(side="right")
            tk.Label(self.body, text=it.get("about", ""), bg=PANEL, fg=DIM, font=(FONT, 8),
                     anchor="w", justify="left", wraplength=270).pack(fill="x", padx=12)

    def build_filters(self):
        names = []
        for it in self.data.get("items", []):
            if it.get("id") == "fx.filters":
                for p in it.get("params", []):
                    if p.get("key") == "filter":
                        names = p.get("items", [])
        tk.Label(self.body, text="\u6ee4\u955c\u5e93 · \u4e00\u683c 27 \u98ce\u683c\uff08\u9996\u6279 8 \u4e2a\uff09",
                 bg=PANEL, fg=WEAK, font=(FONT, 8), anchor="w").pack(fill="x", padx=12, pady=(10, 6))
        grid = tk.Frame(self.body, bg=PANEL)
        grid.pack(fill="x", padx=10)
        for i, nm in enumerate(names):
            cell = tk.Frame(grid, bg=PAPER, highlightbackground=BORDER, highlightthickness=1)
            cell.grid(row=i // 2, column=i % 2, padx=3, pady=3, sticky="nsew")
            tk.Label(cell, text=nm, bg=PAPER, fg=INK, font=(FONT, 9)).pack(padx=8, pady=6)
        grid.grid_columnconfigure(0, weight=1)
        grid.grid_columnconfigure(1, weight=1)

    def build_run(self):
        tk.Label(self.body, text="\u9009\u4e2d\u6ee4\u955c\u7684\u53c2\u6570\u533a", bg=PANEL, fg=WEAK,
                 font=(FONT, 8), anchor="w").pack(fill="x", padx=12, pady=(10, 6))
        tk.Label(self.body, text="\u6ee4\u955c\u7279\u6548 · photocopy", bg=PANEL, fg=INK,
                 font=(FONT, 10, "bold"), anchor="w").pack(fill="x", padx=12)
        for label, val in [("\u5f3a\u5ea6 %", "60"), ("\u5c3a\u5ea6", "down")]:
            row = tk.Frame(self.body, bg=PANEL)
            row.pack(fill="x", padx=12, pady=4)
            tk.Label(row, text=label, bg=PANEL, fg=DIM, font=(FONT, 9)).pack(side="left")
            tk.Label(row, text=val, bg=PAPER, fg=INK, font=(FONT, 9), width=10,
                     highlightbackground=BORDER, highlightthickness=1).pack(side="right")
        tk.Label(self.body, text="\u25b6 \u5e94\u7528\u5230\u5f53\u524d\u9009\u4e2d\u56fe\u5c42", bg=ACCENT, fg="#FFFFFF",
                 font=(FONT, 10), pady=6, cursor="hand2").pack(fill="x", padx=12, pady=(14, 0))

    def build_settings(self):
        tk.Label(self.body, text="\u8bbe\u7f6e", bg=PANEL, fg=WEAK, font=(FONT, 8),
                 anchor="w").pack(fill="x", padx=12, pady=(10, 6))
        for k, v in [("\u540e\u7aef\u7aef\u53e3", str(PORT)),
                     ("\u63d2\u4ef6\u76ee\u5f55", ROOT.name),
                     ("\u72b6\u6001", "\u5728\u7ebf" if self.data.get("ok") else "\u79bb\u7ebf")]:
            row = tk.Frame(self.body, bg=PANEL)
            row.pack(fill="x", padx=12, pady=3)
            tk.Label(row, text=k, bg=PANEL, fg=DIM, font=(FONT, 9)).pack(side="left")
            tk.Label(row, text=v, bg=PANEL, fg=INK, font=(FONT, 9)).pack(side="right")

    def refresh(self):
        self.data = fetch_plugins()
        if self.panel:
            self.show_tab(self.active)
        self.root.after(5000, self.refresh)


if __name__ == "__main__":
    FloatUI().root.mainloop()