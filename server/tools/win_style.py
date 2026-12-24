import ctypes, ctypes.wintypes as wt, sys
ctypes.windll.shcore.SetProcessDpiAwareness(2)
u = ctypes.windll.user32
print('SM_CXMINTRACK', u.GetSystemMetrics(28), 'SM_CYMINTRACK', u.GetSystemMetrics(29))
def pidof(h):
    p=wt.DWORD(); u.GetWindowThreadProcessId(h,ctypes.byref(p)); return p.value
def cls(h):
    b=ctypes.create_unicode_buffer(128); u.GetClassNameW(h,b,128); return b.value
pid=int(sys.argv[1])
CB=ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
def cb(h,l):
    if pidof(h)==pid and cls(h)=='Tauri Window':
        st=u.GetWindowLongW(h,-16); ex=u.GetWindowLongW(h,-20)
        print('hwnd',h,'style',hex(st&0xffffffff),'exstyle',hex(ex&0xffffffff),'POPUP',bool(st&0x80000000),'THICKFRAME',bool(st&0x40000),'CAPTION',bool(st&0xc00000))
    return True
u.EnumWindows(CB(cb),0)