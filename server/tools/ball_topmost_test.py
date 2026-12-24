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
        if vis and not (ex & 0x80) and u.GetWindow(h,4)==0:
            return h
        h=u.GetWindow(h,2)
    return 0
def ballwin(pid):
    res=[]
    CB=ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(h,l):
        if pidof(h)==pid:
            r=RECT(); u.GetWindowRect(h,ctypes.byref(r))
            if (r.R-r.L)>20 and (r.B-r.T)>20: res.append((h,bool(u.IsWindowVisible(h))))
        return True
    u.EnumWindows(CB(cb),0); return res
pid_ball=int(sys.argv[1]); aff=int(sys.argv[2])
def rep(tag):
    t=top_app(); print(tag,'top=',t,'pid=',pidof(t),'| ball=',ballwin(pid_ball))
rep('T0')
ok=u.SetWindowPos(aff,-1,0,0,0,0,0x0001|0x0002|0x0010)
print('aff->TOPMOST ok=',ok,'err=',ctypes.get_last_error())
time.sleep(1.8); rep('T1-aff-topmost')
ok=u.SetWindowPos(aff,-2,0,0,0,0,0x0001|0x0002|0x0010)
print('aff->NOTOPMOST ok=',ok)
time.sleep(1.8); rep('T2-reverted')