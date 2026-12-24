import ctypes, ctypes.wintypes as wt, sys
u = ctypes.windll.user32
h = int(sys.argv[1])
pid = wt.DWORD(); u.GetWindowThreadProcessId(h, ctypes.byref(pid))
n = u.GetWindowTextLengthW(h); b = ctypes.create_unicode_buffer(n+1); u.GetWindowTextW(h, b, n+1)
import subprocess
try:
    out = subprocess.run(["tasklist","/FI",f"PID eq {pid.value}","/FO","CSV","/NH"], capture_output=True, text=True).stdout.strip()
except Exception as e:
    out = str(e)
root = u.GetAncestor(h, 2)
print("hwnd", h, "pid", pid.value, "title", repr(b.value), "root", root, "proc", out)
