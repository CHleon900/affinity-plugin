import ctypes, ctypes.wintypes as wt, time, subprocess
ctypes.windll.shcore.SetProcessDpiAwareness(2)
u = ctypes.windll.user32
p = subprocess.Popen(['notepad.exe'], stdin=subprocess.DEVNULL)
time.sleep(2.5)
def ttl(h):
    n=u.GetWindowTextLengthW(h); b=ctypes.create_unicode_buffer(n+1); u.GetWindowTextW(h,b,n+1); return b.value
def cls(h):
    b=ctypes.create_unicode_buffer(128); u.GetClassNameW(h,b,128); return b.value
def pidof(h):
    q=wt.DWORD(); u.GetWindowThreadProcessId(h,ctypes.byref(q)); return q.value
CB=ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
rows=[]
def cb(h,l):
    if pidof(h)==p.pid:
        rows.append((h, cls(h), ttl(h), bool(u.IsWindowVisible(h))))
    return True
u.EnumWindows(CB(cb),0)
print('notepad pid', p.pid, rows)
p.terminate()