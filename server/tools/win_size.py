import ctypes, ctypes.wintypes as wt, sys
ctypes.windll.shcore.SetProcessDpiAwareness(2)
u = ctypes.windll.user32
u.GetClientRect.argtypes=[wt.HWND, ctypes.c_void_p]
class RECT(ctypes.Structure):
    _fields_=[('L',ctypes.c_long),('T',ctypes.c_long),('R',ctypes.c_long),('B',ctypes.c_long)]
def pidof(h):
    p=wt.DWORD(); u.GetWindowThreadProcessId(h,ctypes.byref(p)); return p.value
h=int(sys.argv[1])
r=RECT(); c=RECT()
u.GetWindowRect(h, ctypes.byref(r)); u.GetClientRect(h, ctypes.byref(c))
print('window', (r.L,r.T,r.R,r.B), 'size', (r.R-r.L, r.B-r.T))
print('client', (c.R-c.L, c.B-c.T))
print('dpi', ctypes.windll.user32.GetDpiForWindow(h), 'scale', ctypes.windll.user32.GetDpiForWindow(h)/96)