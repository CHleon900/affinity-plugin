import ctypes, ctypes.wintypes as wt, sys
u = ctypes.windll.user32
class RECT(ctypes.Structure):
    _fields_ = [("L", ctypes.c_long), ("T", ctypes.c_long), ("R", ctypes.c_long), ("B", ctypes.c_long)]

def text(h):
    n = u.GetWindowTextLengthW(h)
    b = ctypes.create_unicode_buffer(n + 1)
    u.GetWindowTextW(h, b, n + 1)
    return b.value

target_pid = int(sys.argv[1]) if len(sys.argv) > 1 else 0
rows = []
CB = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
def cb(h, l):
    pid = wt.DWORD()
    u.GetWindowThreadProcessId(h, ctypes.byref(pid))
    if pid.value == target_pid:
        r = RECT()
        u.GetWindowRect(h, ctypes.byref(r))
        ex = u.GetWindowLongW(h, -20)
        rows.append(dict(hwnd=h, vis=bool(u.IsWindowVisible(h)), topmost=bool(ex & 8),
                         owner=u.GetWindow(h, 4), rect=(r.L, r.T, r.R, r.B), title=text(h),
                         exstyle=hex(ex & 0xffffffff)))
    return True
u.EnumWindows(CB(cb), 0)
for r in rows:
    print(r)
