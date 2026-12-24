import ctypes, ctypes.wintypes as wt, sys, time
u = ctypes.windll.user32
class RECT(ctypes.Structure):
    _fields_=[('L',ctypes.c_long),('T',ctypes.c_long),('R',ctypes.c_long),('B',ctypes.c_long)]
def title(h):
    n=u.GetWindowTextLengthW(h); b=ctypes.create_unicode_buffer(n+1); u.GetWindowTextW(h,b,n+1); return b.value
def pidof(h):
    p=wt.DWORD(); u.GetWindowThreadProcessId(h,ctypes.byref(p)); return p.value
def top_app():
    h=u.GetTopWindow(0)
    while h:
        vis=bool(u.IsWindowVisible(h)); ex=u.GetWindowLongW(h,-20)
        tool=bool(ex & 0x80); owned=u.GetWindow(h,4)!=0
        cloaked=ctypes.c_int(0); ok=ctypes.windll.dwmapi.DwmGetWindowAttribute(h,14,ctypes.byref(cloaked),4)==0
        if vis and not tool and not owned and not (ok and cloaked.value):
            return h
        h=u.GetWindow(h,2)
    return 0
def ballwin(pid):
    res=[]
    CB=ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(h,l):
        if pidof(h)==pid:
            r=RECT(); u.GetWindowRect(h,ctypes.byref(r))
            if (r.R-r.L)>20 and (r.B-r.T)>20: res.append((h,bool(u.IsWindowVisible(h)),(r.L,r.T,r.R,r.B),title(h)))
        return True
    u.EnumWindows(CB(cb),0); return res
pid_ball=int(sys.argv[1]); aff=int(sys.argv[2]); dsh=int(sys.argv[3])
def report(tag):
    t=top_app()
    print(tag, 'topApp=', t, 'pid=', pidof(t), 'title=', repr(title(t)), '| ball=', ballwin(pid_ball))
report('T0-start')
u.SetWindowPos(aff,0,0,0,0,0,0x0001|0x0002|0x0040)
time.sleep(1.8); report('T1-raise-Affinity')
u.SetWindowPos(dsh,0,0,0,0,0,0x0001|0x0002|0x0040)
time.sleep(1.8); report('T2-raise-DSH')
u.SetWindowPos(aff,0,0,0,0,0,0x0001|0x0002|0x0040)
time.sleep(1.8); report('T3-raise-Affinity2')