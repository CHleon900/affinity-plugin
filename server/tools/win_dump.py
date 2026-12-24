import ctypes, ctypes.wintypes as wt, sys
u = ctypes.windll.user32
class RECT(ctypes.Structure):
    _fields_=[('L',ctypes.c_long),('T',ctypes.c_long),('R',ctypes.c_long),('B',ctypes.c_long)]
def cls(h):
    b=ctypes.create_unicode_buffer(256); u.GetClassNameW(h,b,256); return b.value
def ttl(h):
    n=u.GetWindowTextLengthW(h); b=ctypes.create_unicode_buffer(n+1); u.GetWindowTextW(h,b,n+1); return b.value
def pidof(h):
    p=wt.DWORD(); u.GetWindowThreadProcessId(h,ctypes.byref(p)); return p.value
pid=int(sys.argv[1])
CB=ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
def cb(h,l):
    if pidof(h)==pid:
        r=RECT(); u.GetWindowRect(h,ctypes.byref(r))
        print('hwnd',h,'cls',cls(h),'title',repr(ttl(h)),'vis',bool(u.IsWindowVisible(h)),'parent',u.GetParent(h),'owner',u.GetWindow(h,4),'rect',(r.L,r.T,r.R,r.B),'ex',hex(u.GetWindowLongW(h,-20)&0xffffffff))
    return True
u.EnumWindows(CB(cb),0)