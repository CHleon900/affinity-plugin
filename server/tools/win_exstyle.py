import ctypes, ctypes.wintypes as wt, sys
u = ctypes.windll.user32
for name, h in [('aff', int(sys.argv[1])), ('dsh', int(sys.argv[2]))]:
    ex = u.GetWindowLongW(h, -20)
    print(name, 'exstyle=', hex(ex & 0xffffffff), 'topmost=', bool(ex & 8), 'appwindow=', bool(ex & 0x40000))