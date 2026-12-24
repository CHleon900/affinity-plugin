import ctypes, ctypes.wintypes as wt, time, subprocess
ctypes.windll.shcore.SetProcessDpiAwareness(2)
u = ctypes.windll.user32
PS = r'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe'
code = "$h=(Get-Host);$h.UI.RawUI.WindowTitle='anchor-test-host'; Start-Sleep -Seconds 120"
host = subprocess.Popen([PS,'-NoProfile','-Command',code], stdin=subprocess.DEVNULL)
time.sleep(4)
class RECT(ctypes.Structure):
    _fields_=[('L',ctypes.c_long),('T',ctypes.c_long),('R',ctypes.c_long),('B',ctypes.c_long)]
def ttl(h):
    n=u.GetWindowTextLengthW(h); b=ctypes.create_unicode_buffer(n+1); u.GetWindowTextW(h,b,n+1); return b.value
def cls(h):
    b=ctypes.create_unicode_buffer(128); u.GetClassNameW(h,b,128); return b.value
def pidof(h):
    p=wt.DWORD(); u.GetWindowThreadProcessId(h,ctypes.byref(p)); return p.value
print('host pid', host.pid, 'alive', host.poll())
CB=ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
rows=[]
def cb(h,l):
    if u.IsWindowVisible(h):
        r=RECT(); u.GetWindowRect(h,ctypes.byref(r))
        if (r.R-r.L)>30: rows.append((pidof(h), cls(h), ttl(h), (r.L,r.T,r.R-r.L,r.B-r.T)))
    return True
u.EnumWindows(CB(cb),0)
for x in rows[:40]: print(x)
host.kill()