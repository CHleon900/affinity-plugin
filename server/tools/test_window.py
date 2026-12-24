import ctypes, ctypes.wintypes as wt, time, threading, sys
ctypes.windll.shcore.SetProcessDpiAwareness(2)
u = ctypes.windll.user32; k = ctypes.windll.kernel32
LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
class WNDCLASS(ctypes.Structure):
    _fields_=[('style',wt.UINT),('lpfnWndProc',WNDPROC),('cbClsExtra',ctypes.c_int),('cbWndExtra',ctypes.c_int),('hInstance',wt.HINSTANCE),('hIcon',wt.HICON),('hCursor',wt.HANDLE),('hbrBackground',wt.HBRUSH),('lpszMenuName',wt.LPCWSTR),('lpszClassName',wt.LPCWSTR)]
u.DefWindowProcW.argtypes=[wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]; u.DefWindowProcW.restype=LRESULT
u.CreateWindowExW.argtypes=[wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]; u.CreateWindowExW.restype=wt.HWND
def wndproc(h,m,w,l):
    if m==0x0010: u.PostQuitMessage(0); return 0
    return u.DefWindowProcW(h,m,w,l)
proc=WNDPROC(wndproc)
wc=WNDCLASS(0,proc,0,0,k.GetModuleHandleW(None),0,0,0,None,'AnchorTestWnd')
u.RegisterClassW(ctypes.byref(wc))
name=sys.argv[1]; x=int(sys.argv[2]); y=int(sys.argv[3])
h=u.CreateWindowExW(0,'AnchorTestWnd',name,0x00CF0000,x,y,420,300,0,0,0,0)
u.ShowWindow(h,5)
print('HWND',h,flush=True)
m=wt.MSG()
while u.GetMessageW(ctypes.byref(m),0,0,0)>0: u.TranslateMessage(ctypes.byref(m)); u.DispatchMessageW(ctypes.byref(m))