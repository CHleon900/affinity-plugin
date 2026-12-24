import ctypes, ctypes.wintypes as wt, sys
u = ctypes.windll.user32
class RECT(ctypes.Structure):
    _fields_=[("L",ctypes.c_long),("T",ctypes.c_long),("R",ctypes.c_long),("B",ctypes.c_long)]
class POINT(ctypes.Structure):
    _fields_=[("X",ctypes.c_long),("Y",ctypes.c_long)]
aff=int(sys.argv[1]); ball=int(sys.argv[2])
r=RECT(); u.GetWindowRect(aff, ctypes.byref(r))
px=(r.L+r.R)//2; py=r.T+14
p=POINT(px,py)
h=u.WindowFromPoint(p); root=u.GetAncestor(h,2)
print(f"aff rect={r.L},{r.T},{r.R},{r.B} probe={px},{py} winFromPoint={h} root={root} isAff={root==aff}")
b=RECT(); u.GetWindowRect(ball, ctypes.byref(b))
print("ball rect",(b.L,b.T,b.R,b.B),"visible",bool(u.IsWindowVisible(ball)))
