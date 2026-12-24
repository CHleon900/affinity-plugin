import ctypes, ctypes.wintypes as wt, time, os, subprocess, sys
ctypes.windll.shcore.SetProcessDpiAwareness(2)
u=ctypes.windll.user32
EXE=r'D:\02-Projects\dshplace\affinity-plugin\manager\src-tauri\target\release\affinity-plugin-manager.exe'
mgr=subprocess.Popen([EXE]); time.sleep(3.5)
def ball():
    res=[]
    CB=ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(h,l):
        p=wt.DWORD(); u.GetWindowThreadProcessId(h,ctypes.byref(p))
        if p.value==mgr.pid and u.IsWindowVisible(h): res.append(h)
        return True
    u.EnumWindows(CB(cb),0)
    return res[0] if res else 0
def rect(h):
    r=wt.RECT(); u.GetWindowRect(h,ctypes.byref(r)); return (r.left,r.top,r.right-r.left,r.bottom-r.top)
class MOUSEINPUT(ctypes.Structure):
    _fields_=[('dx',ctypes.c_long),('dy',ctypes.c_long),('mouseData',ctypes.c_ulong),('dwFlags',ctypes.c_ulong),('time',ctypes.c_ulong),('dwExtraInfo',ctypes.POINTER(ctypes.c_ulong))]
class INPUT(ctypes.Structure):
    _fields_=[('type',ctypes.c_ulong),('mi',MOUSEINPUT)]
def click(x,y):
    u.SetCursorPos(x,y); time.sleep(0.12)
    for flag in (0x0002,0x0004):
        inp=INPUT(0,MOUSEINPUT(0,0,0,flag,0,None))
        u.SendInput(1,ctypes.byref(inp),ctypes.sizeof(INPUT)); time.sleep(0.05)
b=ball(); r0=rect(b); print('collapsed rect', r0)
cx=r0[0]+r0[2]//2; cy=r0[1]+r0[3]//2
click(cx,cy); time.sleep(1.2)
print('after click ball rect', rect(b))
click(900,1000); time.sleep(1.2)
print('after click blank rect', rect(b))
mgr.terminate()