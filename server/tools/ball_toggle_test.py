import ctypes, ctypes.wintypes as wt, sys, time
u = ctypes.windll.user32
class RECT(ctypes.Structure):
    _fields_ = [("L", ctypes.c_long), ("T", ctypes.c_long), ("R", ctypes.c_long), ("B", ctypes.c_long)]

def title(h):
    n = u.GetWindowTextLengthW(h); b = ctypes.create_unicode_buffer(n+1); u.GetWindowTextW(h,b,n+1); return b.value

def balls(pid):
    out = []
    CB = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(h,l):
        p = wt.DWORD(); u.GetWindowThreadProcessId(h, ctypes.byref(p))
        if p.value == pid:
            r = RECT(); u.GetWindowRect(h, ctypes.byref(r))
            if (r.R-r.L) > 20:
                out.append((h, bool(u.IsWindowVisible(h)), (r.L,r.T,r.R,r.B), title(h)))
        return True
    u.EnumWindows(CB(cb), 0)
    return out

def activate(h):
    u.ShowWindow(h, 9)
    fg = u.GetForegroundWindow()
    t1 = u.GetWindowThreadProcessId(fg, None)
    import ctypes as c
    cur = c.windll.kernel32.GetCurrentThreadId()
    u.AttachThreadInput(cur, t1, True)
    ok = u.SetForegroundWindow(h)
    u.AttachThreadInput(cur, t1, False)
    return ok

pid_ball = int(sys.argv[1]); aff = int(sys.argv[2]); dsh = int(sys.argv[3])
print("T0 dsh foreground:", u.GetForegroundWindow() == dsh, "| balls:", balls(pid_ball))
activate(aff); time.sleep(1.6)
print("T1 after activate Affinity(ok):", u.GetForegroundWindow() == aff, "| balls:", balls(pid_ball))
activate(dsh); time.sleep(1.6)
print("T2 after activate DSH:", u.GetForegroundWindow() == dsh, "| balls:", balls(pid_ball))
