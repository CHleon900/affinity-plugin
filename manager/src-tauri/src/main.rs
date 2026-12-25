#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::fs;
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::Duration;

use serde::{Deserialize, Serialize};
use tauri::menu::{Menu, MenuItem};
use tauri::tray::TrayIconBuilder;
use tauri::{Emitter, Manager, State};

/// 悬浮球只“贴”在 Affinity 窗口上方：不用 alwaysOnTop（那是全局置顶），
/// 而是每 600ms 把自己插到 Affinity 在 z 序里的正上方；别的应用被激活时自然盖住它。
/// Affinity 最小化/退出时隐藏。
#[cfg(windows)]
mod win_anchor {
    type Hwnd = isize;

    #[link(name = "user32")]
    extern "system" {
        fn EnumWindows(cb: extern "system" fn(Hwnd, isize) -> i32, lparam: isize) -> i32;
        fn GetWindowTextW(h: Hwnd, buf: *mut u16, n: i32) -> i32;
        fn IsWindowVisible(h: Hwnd) -> i32;
        fn IsWindow(h: Hwnd) -> i32;
        fn IsIconic(h: Hwnd) -> i32;
        fn GetWindow(h: Hwnd, cmd: u32) -> Hwnd;
        fn GetWindowLongPtrW(h: Hwnd, idx: i32) -> isize;
        fn SetWindowLongPtrW(h: Hwnd, idx: i32, val: isize) -> isize;
        fn SetWindowPos(h: Hwnd, after: Hwnd, x: i32, y: i32, cx: i32, cy: i32, flags: u32) -> i32;
        fn ShowWindow(h: Hwnd, cmd: i32) -> i32;
        fn GetWindowThreadProcessId(h: Hwnd, pid: *mut u32) -> u32;
        fn GetForegroundWindow() -> Hwnd;
        fn GetAncestor(h: Hwnd, flags: u32) -> Hwnd;
        fn GetWindowRect(h: Hwnd, r: *mut Rect) -> i32;
        fn GetDpiForWindow(h: Hwnd) -> u32;
        fn WindowFromPoint(pt: Point) -> Hwnd;
        fn GetLastInputInfo(li: *mut LastInputInfo) -> i32;
    }

    #[repr(C)]
    #[derive(Clone, Copy, Default)]
    pub struct Point { pub x: i32, pub y: i32 }

    #[repr(C)]
    #[derive(Clone, Copy, Default)]
    pub struct Rect { pub left: i32, pub top: i32, pub right: i32, pub bottom: i32 }

    #[repr(C)]
    #[derive(Clone, Copy, Default)]
    pub struct LastInputInfo { pub cb_size: u32, pub dw_time: u32 }

    #[link(name = "kernel32")]
    extern "system" {
        fn GetCurrentProcessId() -> u32;
        fn GetTickCount() -> u32;
    }

    const GW_OWNER: u32 = 4;
    const GA_ROOT: u32 = 2;
    const GWL_STYLE: i32 = -16;
    const WS_POPUP: isize = 0x8000_0000u32 as isize;
    const SWP_FRAMECHANGED: u32 = 0x0020;
    const SWP_NOZORDER: u32 = 0x0004;
    const SWP_NOSIZE: u32 = 0x0001;
    const SWP_NOMOVE: u32 = 0x0002;
    const SWP_NOACTIVATE: u32 = 0x0010;
    const SW_HIDE: i32 = 0;
    const SW_SHOWNOACTIVATE: i32 = 4;

    static TARGET_TITLE: std::sync::Mutex<Option<String>> = std::sync::Mutex::new(None);

    /// 是不是在盯真正的 Affinity（没被 AFF_ANCHOR_TARGET 换成替身窗口）。
    /// 后端 UIA 只认标题为 Affinity 的窗口，替身窗口下拿到的交界点不能用。
    pub fn default_target() -> bool {
        std::env::var("AFF_ANCHOR_TARGET").map(|v| v == "Affinity").unwrap_or(true)
    }

    /// 宿主窗口标题。默认 "Affinity"；可用环境变量 AFF_ANCHOR_TARGET 覆盖（自测时指向记事本等）。
    fn target_title() -> String {
        let mut g = TARGET_TITLE.lock().unwrap();
        if g.is_none() {
            *g = Some(std::env::var("AFF_ANCHOR_TARGET").unwrap_or_else(|_| "Affinity".to_string()));
        }
        g.clone().unwrap_or_else(|| "Affinity".to_string())
    }

    /// 屏幕某点最上层窗口的 pid。
    /// 为什么需要：用户从 dock（本机 NxDock）或别的外壳启动时，GetForegroundWindow 长期报的是外壳
    /// 自己的 pid，宿主明明在最前面也会被判成「不在前台」→ 球永远不亮。用命中的顶层窗口当兜底判据。
    pub fn topmost_pid_at(x: i32, y: i32) -> u32 {
        unsafe {
            let h = WindowFromPoint(Point { x, y });
            if h == 0 { return 0; }
            let mut pid = 0u32;
            GetWindowThreadProcessId(h, &mut pid);
            pid
        }
    }

    /// 设 AFF_ANCHOR_LOG=<文件路径> 时把每次显示/隐藏决策写成一行，便于事后核对。
    pub fn log(msg: &str) {
        if let Ok(p) = std::env::var("AFF_ANCHOR_LOG") {
            use std::io::Write;
            if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(p) {
                let _ = writeln!(f, "{}", msg);
            }
        }
    }

    extern "system" fn enum_cb(h: Hwnd, lparam: isize) -> i32 {
        let mut buf = [0u16; 256];
        let n = unsafe { GetWindowTextW(h, buf.as_mut_ptr(), buf.len() as i32) };
        if n > 0 {
            let title = String::from_utf16_lossy(&buf[..n as usize]);
            if title == target_title()
                && unsafe { IsWindowVisible(h) } != 0
                && unsafe { GetWindow(h, GW_OWNER) } == 0
            {
                unsafe { *(lparam as *mut Hwnd) = h };
                return 0;
            }
        }
        1
    }

    /// 按进程名找 pid（不碰窗口文本：对别进程窗口调 GetWindowTextW 是跨线程消息，
    /// 目标线程一卡（比如正在销毁窗口）我们就会一起挂住 —— 实测关掉 Affinity 后锚定线程就死在那）。
    pub fn pids_named(want: &str) -> Vec<u32> {
        #[repr(C)]
        struct ProcEntry {
            size: u32,
            cnt_usage: u32,
            pid: u32,
            default_heap: usize,
            module_id: u32,
            threads: u32,
            parent_pid: u32,
            pri_class: i32,
            flags: u32,
            exe: [u16; 260],
        }
        #[link(name = "kernel32")]
        extern "system" {
            fn CreateToolhelp32Snapshot(flags: u32, pid: u32) -> isize;
            fn Process32FirstW(snap: isize, entry: *mut ProcEntry) -> i32;
            fn Process32NextW(snap: isize, entry: *mut ProcEntry) -> i32;
            fn CloseHandle(h: isize) -> i32;
        }
        const TH32CS_SNAPPROCESS: u32 = 0x0000_0002;
        const INVALID: isize = -1;
        let mut out = Vec::new();
        unsafe {
            let snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
            if snap == INVALID { return out; }
            let mut e = ProcEntry { size: std::mem::size_of::<ProcEntry>() as u32, cnt_usage: 0, pid: 0,
                default_heap: 0, module_id: 0, threads: 0, parent_pid: 0, pri_class: 0, flags: 0, exe: [0; 260] };
            let mut ok = Process32FirstW(snap, &mut e);
            while ok != 0 {
                let n = e.exe.iter().position(|&c| c == 0).unwrap_or(e.exe.len());
                let name = String::from_utf16_lossy(&e.exe[..n]);
                if name.eq_ignore_ascii_case(want) { out.push(e.pid); }
                e.size = std::mem::size_of::<ProcEntry>() as u32;
                ok = Process32NextW(snap, &mut e);
            }
            CloseHandle(snap);
        }
        out
    }

    pub fn affinity_pids() -> Vec<u32> { pids_named("Affinity.exe") }

    /// 按 pid 强杀（用于收掉「上一个管理器实例留下的」后端；没有句柄关系就只能这样）。
    pub fn kill_pid(pid: u32) -> bool {
        #[link(name = "kernel32")]
        extern "system" {
            fn OpenProcess(access: u32, inherit: i32, pid: u32) -> isize;
            fn TerminateProcess(h: isize, code: u32) -> i32;
            fn CloseHandle(h: isize) -> i32;
        }
        const PROCESS_TERMINATE: u32 = 0x0001;
        unsafe {
            let h = OpenProcess(PROCESS_TERMINATE, 0, pid);
            if h == 0 { return false; }
            let ok = TerminateProcess(h, 0);
            CloseHandle(h);
            ok != 0
        }
    }

    extern "system" fn enum_affinity_cb(h: Hwnd, lparam: isize) -> i32 {
        let ctx = unsafe { &mut *(lparam as *mut (Vec<u32>, Hwnd)) };
        let pid = pid_of(h);
        if ctx.0.contains(&pid) && unsafe { IsWindowVisible(h) } != 0 && unsafe { GetWindow(h, GW_OWNER) } == 0 {
            ctx.1 = h;
            return 0;
        }
        1
    }

    /// 真宿主：按进程名认（不读窗口标题）。AFF_ANCHOR_TARGET 自测模式仍按标题，便于用替身窗口。
    /// 上次找到的宿主窗口 (hwnd, pid)。find_affinity 被提示条的 0.8s ticker 每拍调用，
    /// 而进程快照 + EnumWindows 一次要几毫秒 —— 缓存命中时只做 IsWindow + pid 校验，
    /// 实测管理器空闲 CPU 从 2% 降到 0.3% 以下。
    fn aff_cache() -> &'static std::sync::Mutex<(Hwnd, u32)> {
        static C: std::sync::OnceLock<std::sync::Mutex<(Hwnd, u32)>> = std::sync::OnceLock::new();
        C.get_or_init(|| std::sync::Mutex::new((0, 0)))
    }

    /// 真宿主：按进程名认（不读窗口标题）。AFF_ANCHOR_TARGET 自测模式仍按标题，便于用替身窗口。
    pub fn find_affinity() -> Option<Hwnd> {
        if let Ok(g) = aff_cache().lock() {
            let (h, p) = *g;
            if h != 0 && unsafe { IsWindow(h) } != 0 && pid_of(h) == p && visible(h) {
                return Some(h);
            }
        }
        let found = if !default_target() {
            let mut f: Hwnd = 0;
            unsafe { EnumWindows(enum_cb, &mut f as *mut Hwnd as isize) };
            if f != 0 { Some(f) } else { None }
        } else {
            let pids = affinity_pids();
            if pids.is_empty() { None } else {
                let mut ctx: (Vec<u32>, Hwnd) = (pids, 0);
                unsafe { EnumWindows(enum_affinity_cb, &mut ctx as *mut (Vec<u32>, Hwnd) as isize) };
                if ctx.1 != 0 { Some(ctx.1) } else { None }
            }
        };
        if let Ok(mut g) = aff_cache().lock() {
            *g = match found { Some(h) => (h, pid_of(h)), None => (0, 0) };
        }
        found
    }

    pub fn pid_of(h: Hwnd) -> u32 {
        let mut pid = 0u32;
        unsafe { GetWindowThreadProcessId(h, &mut pid) };
        pid
    }

    /// 去掉窗口的标题栏/边框，改成无边框 POPUP。
    /// 不这么做的话，Windows 会把窗口尺寸夹到系统最小跟踪尺寸（本机 136×40 逻辑像素），
    /// 40×40 的球实际会占一块 136×40 的透明矩形，既挡住下面的点击，球也不会居中。
    pub fn make_popup(me: Hwnd) {
        const WS_CAPTION: isize = 0x00C0_0000;
        const WS_THICKFRAME: isize = 0x0004_0000;
        const WS_DLGFRAME: isize = 0x0040_0000;
        const WS_BORDER: isize = 0x0080_0000;
        let st = unsafe { GetWindowLongPtrW(me, GWL_STYLE) };
        let new = (st & !(WS_CAPTION | WS_THICKFRAME | WS_DLGFRAME | WS_BORDER)) | WS_POPUP;
        unsafe {
            SetWindowLongPtrW(me, GWL_STYLE, new);
            SetWindowPos(me, 0, 0, 0, 0, 0, SWP_FRAMECHANGED | SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE);
        }
    }

    pub fn visible(h: Hwnd) -> bool { (unsafe { IsWindowVisible(h) }) != 0 }

    /// 只挪位置：不换 z 序、不改尺寸、不抢前台。自己窗口的纯移动跨线程允许（换 z 序才会被拒）。
    pub fn move_to(h: Hwnd, x: i32, y: i32) -> bool {
        unsafe { SetWindowPos(h, 0, x, y, 0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE) != 0 }
    }

    /// 窗口屏幕矩形 (left, top, width, height)
    pub fn window_rect(h: Hwnd) -> (i32, i32, i32, i32) {
        let mut r = Rect::default();
        unsafe { GetWindowRect(h, &mut r) };
        (r.left, r.top, r.right - r.left, r.bottom - r.top)
    }

    /// 窗口所在显示器的 DPI（96 = 100%）。
    pub fn dpi(h: Hwnd) -> u32 {
        let d = unsafe { GetDpiForWindow(h) };
        if d == 0 { 96 } else { d }
    }

    /// 把球钉回 40×40 逻辑像素。实测 Windows/Tauri 偶尔会把它改成 152×50（透明区比球大 3 倍），
    /// 这会让可点区域和落点都偏，所以每轮收起态都校验一次，返回 Some 表示纠正过。
    pub fn ensure_ball_size(h: Hwnd) -> Option<(i32, i32)> {
        let want = (40 * dpi(h) as i32 + 48) / 96;
        let (_, _, w, hh) = window_rect(h);
        if w == want && hh == want { return None; }
        unsafe { SetWindowPos(h, 0, 0, 0, want, want, SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE); }
        let (_, _, w2, h2) = window_rect(h);
        Some((w2, h2))
    }

    pub fn foreground() -> Hwnd { unsafe { GetForegroundWindow() } }

    /// 距上一次键盘/鼠标输入过了多少毫秒（全系统口径）。
    /// 提示条用它来省电：用户不动手时不必每 1.2s 去问 Affinity 一次文档状态
    /// （实测一次 status 要 133ms 往返、吃掉 Affinity 约 52ms 主线程）。
    pub fn idle_ms() -> u32 {
        unsafe {
            let mut li = LastInputInfo { cb_size: std::mem::size_of::<LastInputInfo>() as u32, dw_time: 0 };
            if GetLastInputInfo(&mut li) == 0 { return 0; }
            GetTickCount().wrapping_sub(li.dw_time)
        }
    }
    pub fn root_of(h: Hwnd) -> Hwnd { unsafe { GetAncestor(h, GA_ROOT) } }
    pub fn self_pid() -> u32 { unsafe { GetCurrentProcessId() } }
    pub fn show_no_activate(h: Hwnd) { unsafe { ShowWindow(h, SW_SHOWNOACTIVATE) }; }
    pub fn hide(h: Hwnd) { unsafe { ShowWindow(h, SW_HIDE) }; }
    pub fn minimized(h: Hwnd) -> bool { (unsafe { IsIconic(h) }) != 0 }

    /// 给窗口加扩展样式位（只或上新增位，不整份重写：整份重写会把剥掉的标题栏样式带回来）。
    pub fn add_exstyle(h: Hwnd, bits: isize) {
        const GWL_EXSTYLE: i32 = -20;
        let cur = unsafe { GetWindowLongPtrW(h, GWL_EXSTYLE) };
        if cur & bits == bits { return; }
        unsafe {
            SetWindowLongPtrW(h, GWL_EXSTYLE, cur | bits);
            SetWindowPos(h, 0, 0, 0, 0, 0, SWP_FRAMECHANGED | SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE);
        }
    }

    /// 直接摆位并改尺寸（不换 z 序、不抢前台），给提示条窗口用。
    pub fn place(h: Hwnd, x: i32, y: i32, w: i32, hh: i32) -> bool {
        unsafe { SetWindowPos(h, 0, x, y, w, hh, SWP_NOZORDER | SWP_NOACTIVATE) != 0 }
    }

    /// 同上，但顶到 z 序最上层（HWND_TOPMOST）：提示条没有 owner，不顶上去就被刚激活的宿主盖住（实测 Affinity 全屏时完全看不见）。
    pub fn place_top(h: Hwnd, x: i32, y: i32, w: i32, hh: i32) -> bool {
        unsafe { SetWindowPos(h, -1, x, y, w, hh, SWP_NOACTIVATE) != 0 }
    }
}

/// 工具侦探（键盘 Raw Input）：Affinity 没有「当前工具」API（实测 app.activeTool/currentTool 全 undefined、
/// 无 /tools.js、UIA 工具栏按钮没有选中态）→ 只能从键盘侧推断：Affinity 在前台、没按修饰键、
/// 焦点窗口没有文本光标时，把单字母（官方快捷键表里的工具字母）记成「当前工具」。
/// 只留最后一枚键 + 时间戳：不留历史、不存文本内容、不落盘。
#[cfg(windows)]
mod toolwatch {
    use std::collections::HashMap;
    use std::sync::atomic::{AtomicU32, Ordering};
    use std::sync::{Mutex, OnceLock};
    use std::time::Duration;

    type Hwnd = isize;

    #[repr(C)]
    #[derive(Clone, Copy, Default)]
    struct Rect { left: i32, top: i32, right: i32, bottom: i32 }

    #[repr(C)]
    #[derive(Clone, Copy)]
    struct GuiThreadInfo {
        cb_size: u32, flags: u32,
        hwnd_active: Hwnd, hwnd_focus: Hwnd, hwnd_capture: Hwnd,
        hwnd_menu_owner: Hwnd, hwnd_move_size: Hwnd, hwnd_caret: Hwnd,
        rc_caret: Rect,
    }

    #[repr(C)]
    #[derive(Clone, Copy)]
    struct Msg { hwnd: Hwnd, message: u32, w_param: usize, l_param: isize, time: u32, pt_x: i32, pt_y: i32 }

    #[repr(C)]
    struct RawInputDevice { usage_page: u16, usage: u16, flags: u32, target: Hwnd }

    #[link(name = "user32")]
    extern "system" {
        fn GetForegroundWindow() -> Hwnd;
        fn GetWindowThreadProcessId(h: Hwnd, pid: *mut u32) -> u32;
        fn GetGUIThreadInfo(tid: u32, gti: *mut GuiThreadInfo) -> i32;
        fn GetAsyncKeyState(vk: i32) -> i16;
        fn CreateWindowExW(ex: u32, class: *const u16, name: *const u16, style: u32,
                           x: i32, y: i32, w: i32, h: i32, parent: Hwnd, menu: isize,
                           inst: isize, param: *mut core::ffi::c_void) -> Hwnd;
        fn GetMessageW(msg: *mut Msg, h: Hwnd, min: u32, max: u32) -> i32;
        fn TranslateMessage(msg: *const Msg) -> i32;
        fn DispatchMessageW(msg: *const Msg) -> isize;
        fn RegisterRawInputDevices(dev: *const RawInputDevice, n: u32, size: u32) -> i32;
        fn GetRawInputData(raw: isize, cmd: u32, data: *mut u8, size: *mut u32, header: u32) -> u32;
    }

    #[link(name = "kernel32")]
    extern "system" {
        fn GetModuleHandleW(name: *const u16) -> isize;
        fn GetTickCount() -> u32;
    }

    const HWND_MESSAGE: Hwnd = -3;
    const WM_INPUT: u32 = 0x00FF;
    const RID_INPUT: u32 = 0x1000_0003;
    const RIDEV_INPUTSINK: u32 = 0x0000_0100;
    const RIM_TYPEKEYBOARD: u32 = 1;
    const RI_KEY_BREAK: u16 = 0x0001;
    const RAWKEY_VK_OFFSET: usize = 30; // RAWINPUTHEADER(x64)=24 + RAWKEYBOARD.VKey 偏移 6
    const RAWKEY_FLAGS_OFFSET: usize = 26;

    static VK: AtomicU32 = AtomicU32::new(0);
    static AT: AtomicU32 = AtomicU32::new(0);
    static HITS: AtomicU32 = AtomicU32::new(0);
    static ACCEPT: AtomicU32 = AtomicU32::new(0);
    static LAST_COMBO: Mutex<String> = Mutex::new(String::new());
    static COMBO_AT: AtomicU32 = AtomicU32::new(0);
    static COMBO_HITS: AtomicU32 = AtomicU32::new(0);
    static APP: OnceLock<tauri::AppHandle> = OnceLock::new();
    // 自学习：顶部 ContextBarHost 的控件签名 → 工具名。只存最后一枚键与签名，不存内容。
    static LAST_SIG: Mutex<String> = Mutex::new(String::new());
    static SIG_AT: AtomicU32 = AtomicU32::new(0);
    static LEARN_COUNT: AtomicU32 = AtomicU32::new(0);
    static CURRENT_LEARNED: Mutex<String> = Mutex::new(String::new());
    static LEARNED: OnceLock<Mutex<HashMap<String, String>>> = OnceLock::new();

    fn learned() -> &'static Mutex<HashMap<String, String>> {
        LEARNED.get_or_init(|| Mutex::new(HashMap::new()))
    }

    fn wide(s: &str) -> Vec<u16> { let mut v: Vec<u16> = s.encode_utf16().collect(); v.push(0); v }

    /// 工具字母 → 名字。取值只来自官方快捷键表（tmp/_affkeys.json 的 action 列）；
    /// 同一字母在「液化 / 照片 / 设计师」里含义不同时取 Photo 主界面那一条。
    pub fn name(vk: u32) -> &'static str {
        match vk {
            0x48 => "视图", 0x56 => "移动", 0x49 => "拾色器", 0x43 => "裁切",
            0x57 => "选取画笔", 0x4D => "选框", 0x4C => "徒手选取", 0x47 => "填充/渐变",
            0x42 => "画笔", 0x52 => "颜色替换", 0x59 => "像素", 0x45 => "擦除",
            0x4F => "淡化/燃烧", 0x4B => "克隆", 0x53 => "涂抹", 0x4A => "修版",
            0x50 => "钢笔/节点", 0x5A => "缩放", 0x55 => "形状", 0x54 => "文本",
            _ => "",
        }
    }

    pub fn start(app: tauri::AppHandle) {
        let _ = APP.set(app);
        std::thread::spawn(run);
    }

    fn run() {
        unsafe {
            let inst = GetModuleHandleW(core::ptr::null());
            let cls = wide("STATIC");
            let hw = CreateWindowExW(0, cls.as_ptr(), cls.as_ptr(), 0, 0, 0, 0, 0,
                                     HWND_MESSAGE, 0, inst, core::ptr::null_mut());
            if hw == 0 { crate::win_anchor::log("TOOLWATCH no-message-window"); return; }
            let dev = RawInputDevice { usage_page: 1, usage: 6, flags: RIDEV_INPUTSINK, target: hw };
            let ok = RegisterRawInputDevices(&dev, 1, std::mem::size_of::<RawInputDevice>() as u32);
            crate::win_anchor::log(&format!("TOOLWATCH register={} hwnd={}", ok, hw));
            loop {
                let mut msg: Msg = std::mem::zeroed();
                let r = GetMessageW(&mut msg, 0, 0, 0);
                if r <= 0 { break; }
                if msg.message == WM_INPUT { on_raw(msg.l_param); }
                else { TranslateMessage(&msg); DispatchMessageW(&msg); }
            }
        }
    }

    /// 只看键盘按键的「按下」；鼠标、抬起、非字母一律丢弃。
    unsafe fn on_raw(lparam: isize) {
        let mut buf = [0u8; 96];
        let mut size = buf.len() as u32;
        let n = GetRawInputData(lparam, RID_INPUT, buf.as_mut_ptr(), &mut size, 24);
        if n == 0 || n as usize > buf.len() { return; }
        let ty = u32::from_le_bytes([buf[0], buf[1], buf[2], buf[3]]);
        if ty != RIM_TYPEKEYBOARD { return; }
        let flags = u16::from_le_bytes([buf[RAWKEY_FLAGS_OFFSET], buf[RAWKEY_FLAGS_OFFSET + 1]]);
        if flags & RI_KEY_BREAK != 0 { return; }
        let vk = u16::from_le_bytes([buf[RAWKEY_VK_OFFSET], buf[RAWKEY_VK_OFFSET + 1]]) as u32;
        if vk == 0x1B {
            // Esc：退出工具/取消对话框都会按它 → 清掉「当前工具」，提示条回到按图层的内容
            if VK.swap(0, Ordering::SeqCst) != 0 {
                if let Some(app) = APP.get() { use tauri::Emitter; let _ = app.emit("tool-changed", String::new()); }
            }
            return;
        }
        HITS.fetch_add(1, Ordering::Relaxed);
        // R6 全量快捷键回显：带 Ctrl/Alt/Shift 的组合键不猜命令，原样报给前端查官方表。
        let ctrl = unsafe { (GetAsyncKeyState(0x11) as u16 & 0x8000) != 0 };
        let alt = unsafe { (GetAsyncKeyState(0x12) as u16 & 0x8000) != 0 };
        let shift = unsafe { (GetAsyncKeyState(0x10) as u16 & 0x8000) != 0 };
        if ctrl || alt || shift {
            let forced = std::env::var("AFF_TOOL_FORCE").map(|v| v == "1").unwrap_or(false);
            if forced || host_is_affinity() {
                if !forced && caret_in_focus() { return; }
                if let Some(combo) = combo_name(vk, ctrl, alt, shift) {
                    let now = unsafe { GetTickCount() };
                    if now.wrapping_sub(COMBO_AT.load(Ordering::SeqCst)) > 180 {
                        COMBO_AT.store(now, Ordering::SeqCst);
                        *LAST_COMBO.lock().unwrap() = combo.clone();
                        COMBO_HITS.fetch_add(1, Ordering::Relaxed);
                        crate::win_anchor::log(&format!("COMBO {}", combo));
                        if let Some(app) = APP.get() {
                            use tauri::Emitter;
                            let _ = app.emit("key-combo", combo);
                        }
                    }
                }
            }
            return;
        }
        if !(0x41..=0x5A).contains(&vk) { return; }
        if name(vk).is_empty() { return; }
        if modifier_down() { return; }
        let forced = std::env::var("AFF_TOOL_FORCE").map(|v| v == "1").unwrap_or(false);
        if !forced && !host_is_affinity() { return; }
        if !forced && caret_in_focus() { return; } // 在重命名等输入框里打字不算切工具
        accept(vk, true);
    }

    fn modifier_down() -> bool {
        unsafe {
            [0x10, 0x11, 0x12, 0x5B, 0x5C].iter()
                .any(|k| (GetAsyncKeyState(*k) as u16 & 0x8000) != 0)
        }
    }

    /// 组合键的可读名字，顺序与官方表规范序一致：Ctrl + Alt + Shift + 主键。
    fn combo_name(vk: u32, ctrl: bool, alt: bool, shift: bool) -> Option<String> {
        let key = match vk {
            0x41..=0x5A => char::from_u32(vk).unwrap().to_string(),
            0x30..=0x39 => char::from_u32(vk).unwrap().to_string(),
            0xBD => "-".into(), 0xBB => "=".into(), 0xBC => ",".into(),
            0xBE => ".".into(), 0xBF => "/".into(), 0xDB => "[".into(),
            0xDD => "]".into(), 0xBA => ";".into(), 0xDE => "'".into(),
            0xC0 => "`".into(), 0xDC => "\\".into(), 0x20 => "Space".into(),
            0x24 => "Home".into(), 0x23 => "End".into(),
            0x21 => "PgUp".into(), 0x22 => "PgDn".into(),
            0x25 => "Left".into(), 0x26 => "Up".into(),
            0x27 => "Right".into(), 0x28 => "Down".into(),
            _ => return None,
        };
        let mut s = String::new();
        if ctrl { s.push_str("Ctrl+"); }
        if alt { s.push_str("Alt+"); }
        if shift { s.push_str("Shift+"); }
        s.push_str(&key);
        Some(s)
    }

    pub fn combo_state() -> serde_json::Value {
        let last = LAST_COMBO.lock().unwrap().clone();
        let age = if last.is_empty() { 0 } else { unsafe { GetTickCount() }.wrapping_sub(COMBO_AT.load(Ordering::SeqCst)) };
        serde_json::json!({ "last": last, "age": age, "hits": COMBO_HITS.load(Ordering::Relaxed) })
    }

    fn host_is_affinity() -> bool {
        let fg = unsafe { GetForegroundWindow() };
        if fg == 0 { return false; }
        crate::win_anchor::find_affinity()
            .map(|h| crate::win_anchor::pid_of(h) == crate::win_anchor::pid_of(fg))
            .unwrap_or(false)
    }

    /// 焦点窗口里有文本光标 = 用户正在打字，这时候的字母不是切工具。
    fn caret_in_focus() -> bool {
        unsafe {
            let fg = GetForegroundWindow();
            if fg == 0 { return false; }
            let tid = GetWindowThreadProcessId(fg, core::ptr::null_mut());
            let mut gti: GuiThreadInfo = std::mem::zeroed();
            gti.cb_size = std::mem::size_of::<GuiThreadInfo>() as u32;
            if GetGUIThreadInfo(tid, &mut gti) == 0 { return false; }
            gti.hwnd_caret != 0
        }
    }

    fn accept(vk: u32, learn: bool) {
        VK.store(vk, Ordering::SeqCst);
        AT.store(unsafe { GetTickCount() }, Ordering::SeqCst);
        ACCEPT.fetch_add(1, Ordering::Relaxed);
        *CURRENT_LEARNED.lock().unwrap() = String::new();
        crate::win_anchor::log(&format!("TOOL accept {} {}", vk, name(vk)));
        if learn {
            let n = name(vk).to_string();
            std::thread::spawn(move || sample_and_learn(vk, &n));
        }
        if let Some(app) = APP.get() {
            use tauri::Emitter;
            let _ = app.emit("tool-changed", name(vk).to_string());
        }
    }

    /// 真实按键被接受后，后台采样一次顶部上下文条签名并攒 (signature→tool) 表。
    /// 失败不影响按键判定，日志留痕。
    fn sample_and_learn(vk: u32, tool_name: &str) {
        let Some((port, _, _)) = crate::probe_health() else { return };
        let Some(body) = crate::http_get(port, "/v1/ui/toolsig") else {
            crate::win_anchor::log("SIG sample failed: no backend");
            return;
        };
        let Ok(v) = serde_json::from_str::<serde_json::Value>(&body) else { return };
        let Some(sig) = v.get("sig").and_then(|x| x.as_str()).filter(|s| !s.is_empty()) else {
            crate::win_anchor::log(&format!("SIG sample empty: {}", v.get("err").and_then(|x| x.as_str()).unwrap_or("")));
            return;
        };
        *LAST_SIG.lock().unwrap() = sig.to_string();
        SIG_AT.store(unsafe { GetTickCount() }, Ordering::SeqCst);
        let names = v.get("names").cloned().unwrap_or(serde_json::json!([]));
        let req = serde_json::json!({ "sig": sig, "key": (vk as u8 as char).to_string(), "name": tool_name, "names": names });
        let res = crate::http_post_json(port, "/v1/ui/learn", &req.to_string());
        learned().lock().unwrap().insert(sig.to_string(), tool_name.to_string());
        LEARN_COUNT.store(learned().lock().unwrap().len() as u32, Ordering::Relaxed);
        crate::win_anchor::log(&format!("SIG learn {} {} count={} post={}", sig, tool_name, LEARN_COUNT.load(Ordering::Relaxed), res.is_some()));
    }

    /// 表里攒够 2 条后，低频按长相反查工具：此后点工具栏也能认出来，键盘只加速。
    /// AFF_TOOL_SIG_POLL=0 可关；静置超 15s 降频到 12s。
    pub fn start_sampler() {
        std::thread::spawn(|| loop {
            let idle = crate::win_anchor::idle_ms();
            std::thread::sleep(Duration::from_millis(if idle > 15000 { 12000 } else { 2500 }));
            if std::env::var("AFF_TOOL_SIG_POLL").map(|v| v == "0").unwrap_or(false) { continue; }
            if learned().lock().unwrap().len() < 2 { continue; }
            let forced = std::env::var("AFF_TOOL_FORCE").map(|v| v == "1").unwrap_or(false);
            if !forced && !host_is_affinity() { continue; }
            let Some((port, _, _)) = crate::probe_health() else { continue };
            let Some(body) = crate::http_get(port, "/v1/ui/toolsig") else { continue };
            let Ok(v) = serde_json::from_str::<serde_json::Value>(&body) else { continue };
            let Some(sig) = v.get("sig").and_then(|x| x.as_str()).filter(|s| !s.is_empty()) else { continue };
            *LAST_SIG.lock().unwrap() = sig.to_string();
            SIG_AT.store(unsafe { GetTickCount() }, Ordering::SeqCst);
            if let Some(n) = learned().lock().unwrap().get(sig).cloned() {
                if let Some((vk, age)) = last() { if age < 45000 && vk != 0 { continue; } }
                let mut cur = CURRENT_LEARNED.lock().unwrap();
                if *cur != n {
                    *cur = n.clone();
                    if let Some(app) = APP.get() {
                        use tauri::Emitter;
                        let _ = app.emit("tool-changed", n);
                    }
                }
            }
        });
    }

    /// 供 host_state 合并展示：{sig, sig_age, learn_count, learned_tool}
    pub fn sig_state() -> serde_json::Value {
        let sig = LAST_SIG.lock().unwrap().clone();
        let sig_age = if sig.is_empty() { 0 } else { unsafe { GetTickCount() }.wrapping_sub(SIG_AT.load(Ordering::SeqCst)) };
        serde_json::json!({ "sig": sig, "sig_age": sig_age,
            "learn_count": LEARN_COUNT.load(Ordering::Relaxed),
            "learned_tool": CURRENT_LEARNED.lock().unwrap().clone() })
    }

    /// 自测用：直接把当前工具设成某个字母，不经过键盘（CDP 里验渲染用）。
    pub fn force(vk: u32) { if !name(vk).is_empty() { accept(vk, false); } }

    /// (vk, 距上次切换多少毫秒)
    pub fn last() -> Option<(u32, u32)> {
        let vk = VK.load(Ordering::SeqCst);
        if vk == 0 { return None; }
        let age = unsafe { GetTickCount() }.wrapping_sub(AT.load(Ordering::SeqCst));
        Some((vk, age))
    }

    /// (收到的键盘事件数, 被认成工具切换的次数) —— 判断钩子有没有在工作
    pub fn stats() -> (u32, u32) { (HITS.load(Ordering::Relaxed), ACCEPT.load(Ordering::Relaxed)) }
}

/// 窗口事件钩子：前台切换、宿主移动/缩放/最小化/关闭都**立刻**唤醒锚定线程。
/// 只做「叫醒」，判断逻辑仍全在锚定循环里；钩子必须装在有消息泵的线程上，否则收不到事件。
#[cfg(windows)]
mod win_events {
    use std::sync::atomic::{AtomicIsize, Ordering};
    use std::sync::{Condvar, Mutex};
    use std::time::Duration;

    /// 当前宿主窗口（锚定循环每轮写入；钩子回调据此过滤海量的位置变化事件）。
    pub static HOST: AtomicIsize = AtomicIsize::new(0);

    static LOCK: Mutex<u64> = Mutex::new(0);
    static CV: Condvar = Condvar::new();

    fn wake() {
        let mut g = LOCK.lock().unwrap();
        *g = g.wrapping_add(1);
        drop(g);
        CV.notify_all();
    }

    /// 等到「有新事件」或超时（毫秒）。seen 是调用方已处理到的序号。
    pub fn wait(seen: &mut u64, ms: u64) {
        let mut g = LOCK.lock().unwrap();
        if *g == *seen {
            let (gg, _) = CV.wait_timeout(g, Duration::from_millis(ms)).unwrap();
            g = gg;
        }
        *seen = *g;
    }

    #[repr(C)]
    struct Point { x: i32, y: i32 }
    #[repr(C)]
    struct Msg { hwnd: isize, message: u32, w_param: usize, l_param: isize, time: u32, pt: Point }

    type WinEventProc = extern "system" fn(isize, u32, isize, i32, i32, u32, u32);

    #[link(name = "user32")]
    extern "system" {
        fn SetWinEventHook(min: u32, max: u32, hmod: isize, cb: WinEventProc, pid: u32, tid: u32, flags: u32) -> isize;
        fn GetMessageW(msg: *mut Msg, hwnd: isize, min: u32, max: u32) -> i32;
        fn TranslateMessage(msg: *const Msg) -> i32;
        fn DispatchMessageW(msg: *const Msg) -> isize;
    }

    const EVENT_SYSTEM_FOREGROUND: u32 = 0x0003;
    const EVENT_SYSTEM_MINIMIZESTART: u32 = 0x0016;
    const EVENT_SYSTEM_MINIMIZEEND: u32 = 0x0017;
    const EVENT_OBJECT_DESTROY: u32 = 0x8001;
    const EVENT_OBJECT_LOCATIONCHANGE: u32 = 0x800B;
    const OBJID_WINDOW: i32 = 0;

    extern "system" fn on_event(_hook: isize, ev: u32, hwnd: isize, id_obj: i32, _id_child: i32, _thr: u32, _time: u32) {
        match ev {
            EVENT_SYSTEM_FOREGROUND | EVENT_SYSTEM_MINIMIZESTART | EVENT_SYSTEM_MINIMIZEEND => wake(),
            EVENT_OBJECT_LOCATIONCHANGE => {
                // 只关心宿主顶层窗口自己的移动/缩放；子控件的位置事件每秒数百条，全部丢掉。
                if id_obj == OBJID_WINDOW && hwnd == HOST.load(Ordering::Relaxed) { wake(); }
            }
            EVENT_OBJECT_DESTROY => {
                if hwnd == HOST.load(Ordering::Relaxed) {
                    HOST.store(0, Ordering::Relaxed);
                    wake();
                }
            }
            _ => {}
        }
    }

    pub fn start() {
        std::thread::spawn(|| unsafe {
            let cb: WinEventProc = on_event;
            SetWinEventHook(EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND, 0, cb, 0, 0, 0);
            SetWinEventHook(EVENT_SYSTEM_MINIMIZESTART, EVENT_SYSTEM_MINIMIZEEND, 0, cb, 0, 0, 0);
            SetWinEventHook(EVENT_OBJECT_LOCATIONCHANGE, EVENT_OBJECT_LOCATIONCHANGE, 0, cb, 0, 0, 0);
            SetWinEventHook(EVENT_OBJECT_DESTROY, EVENT_OBJECT_DESTROY, 0, cb, 0, 0, 0);
            let mut msg: Msg = std::mem::zeroed();
            while GetMessageW(&mut msg, 0, 0, 0) > 0 {
                TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
        });
    }
}
/// 托盘「打开面板」/ 双击再启动 时置 true：此时即使 Affinity 不在前台也保持可见，
/// 直到用户把焦点交给别的应用（那一下自动收回，避免浮在无关应用上）。
#[cfg(windows)]
static MANUAL_SHOW: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

#[cfg(windows)]
fn request_manual_show(app: &tauri::AppHandle) {
    use std::sync::atomic::Ordering;
    MANUAL_SHOW.store(true, Ordering::SeqCst);
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.show();
        let _ = w.set_focus();
    }
}

#[cfg(windows)]
/// 提示条窗口（label = "hint"）：贴宿主底部的 CAD 式快捷键提示。
/// 用 Win32 直接摆位/显示，不走 Tauri 的 show()/set_size()——那会把剥掉的标题栏样式加回来，
/// 也避免经过 tao 的 window flags 把 WS_EX_* 整份重写。
#[cfg(windows)]
mod hint {
    use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};
    use std::sync::Mutex;

    static TEXT: Mutex<Option<(String, Vec<String>)>> = Mutex::new(None);
    static STYLED: AtomicBool = AtomicBool::new(false);
    static PLACED: Mutex<Option<(i32, i32, i32, i32)>> = Mutex::new(None);
    /// 提示条要按内容伸缩宽度：前端量完自然宽度推过来，0 = 还没量到（用 500 兜底）
    static WANT_W: AtomicU32 = AtomicU32::new(0);


    const WS_EX_TRANSPARENT: isize = 0x0000_0020;
    const WS_EX_TOOLWINDOW: isize = 0x0000_0080;
    const WS_EX_NOACTIVATE: isize = 0x0800_0000;
    const WS_EX_LAYERED: isize = 0x0008_0000;

    pub fn set_width(w: u32) {
        WANT_W.store(w.clamp(240, 620), Ordering::SeqCst);
    }

    pub fn set(ctx: String, items: Vec<String>) {
        let empty = ctx.is_empty() && items.is_empty();
        if let Ok(mut g) = TEXT.lock() {
            *g = if empty { None } else { Some((ctx, items)) };
        }
    }

    pub fn get() -> (String, Vec<String>) {
        match TEXT.lock() {
            Ok(g) => match g.as_ref() {
                Some((c, it)) => (c.clone(), it.clone()),
                None => (String::new(), Vec::new()),
            },
            Err(_) => (String::new(), Vec::new()),
        }
    }

    /// 锚定线程每轮调：宿主在前台且有提示内容才亮；位置 = 宿主底中（有滚动条交界点就贴在它上方）。
    pub fn sync(hw: isize, host: Option<(isize, i32, i32, i32, i32)>) {
        if !STYLED.load(Ordering::SeqCst) {
            // 不激活、不进任务栏、鼠标点穿。实测（WebView2 + 本机 Win11）：只加 WS_EX_TRANSPARENT 挡点击；
            // 必须同时加 WS_EX_LAYERED（且不调用 SetLayeredWindowAttributes——调了 WebView2 就不渲染了），
            // 系统 hit-test 才会跳过本窗、落到下面的 Affinity 上。
            crate::win_anchor::add_exstyle(hw, WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TRANSPARENT | WS_EX_LAYERED);
            STYLED.store(true, Ordering::SeqCst);
        }
        let has = TEXT.lock().map(|g| g.is_some()).unwrap_or(false);
        let cur = crate::win_anchor::visible(hw);
        let (Some((a, al, at, aw, ah)), true) = (host, has) else {
            if cur {
                crate::win_anchor::hide(hw);
                crate::win_anchor::log("HINT HIDE");
                if let Ok(mut g) = PLACED.lock() { *g = None; }
            }
            return;
        };
        let d = crate::win_anchor::dpi(a).max(96) as i32;
        let cw = { let v = WANT_W.load(Ordering::SeqCst); if v >= 240 { v as i32 } else { 500 } };
        let ww = (cw * d + 48) / 96;
        let wh = (40 * d + 48) / 96;
        let gap = (10 * d + 48) / 96;
        let x = al + (aw - ww) / 2;
        let bottom = if crate::win_anchor::default_target() {
            crate::corner_probe::corner_for(al, at, aw, ah).map(|(_, vy)| vy - gap).unwrap_or(at + ah - gap)
        } else {
            at + ah - gap
        };
        let y = bottom - wh;
        let target = (x, y, ww, wh);
        let Ok(mut placed) = PLACED.lock() else { return };
        if *placed != Some(target) || !cur {
            crate::win_anchor::place_top(hw, x, y, ww, wh);
            *placed = Some(target);
        }
        drop(placed);
        if !cur {
            crate::win_anchor::show_no_activate(hw);
            crate::win_anchor::log(&format!("HINT SHOW {}x{} at {},{}", ww, wh, x, y));
        }
        // 摆完回读一次：place 的输入与 GetWindowRect 在 125% 缩放下不一定同一套单位（实测 y 差 ~56px）。
        // 只按回读矩形挪位置，把「宿主底中 + 离底边 gap」这两个肉眼可见量修准，不改尺寸。
        let rr = crate::win_anchor::window_rect(hw);
        if rr.2 > 0 && rr.3 > 0 {
            let dx = (al + (aw - rr.2) / 2) - rr.0;
            let dy = (at + ah - gap) - (rr.1 + rr.3);
            if dx.abs() > 1 || dy.abs() > 1 {
                crate::win_anchor::place_top(hw, rr.0 + dx, rr.1 + dy, rr.2, rr.3);
                crate::win_anchor::log(&format!("HINT FIX dx={} dy={}", dx, dy));
            }
        }
    }
}

fn spawn_win_anchor(app: tauri::AppHandle) {
    use std::sync::atomic::Ordering;
    std::thread::spawn(move || {
        let mut first = true;
        // 上一次真正摆到的位置：坐标没变就不再发 SetWindowPos（少一次重绘，也少一次闪烁）。
        let mut placed: Option<(i32, i32)> = None;
        // 宿主尺寸：变了就让交界点探针立刻重算；只是移动的话靠记下的相对偏移无缝跟随。
        let mut host_size: Option<(i32, i32)> = None;
        let mut seen: u64 = 0;
        // 刚亮出来的一小段时间里密集自检：窗口会在 show 后约 20ms 被系统撑成 152×50（见 ensure_ball_size）。
        let mut burst = 0u32;
        // 随宿主退出的计时：这次运行里见过宿主之后，宿主进程真的没了就立刻退（见文件下方 autoexit 注释）。
        let mut host_seen = false;
        let mut host_gone_at: Option<std::time::Instant> = None;
        loop {
            // 事件驱动：前台切换 / 宿主移动缩放 / 最小化恢复 / 宿主销毁都会立刻唤醒（毫秒级）；
            // 250ms 兜底轮询，宿主窗口已消失的收尾段缩到 80ms，让退出更跟手。
            let wait_ms = if burst > 0 {
                40
            } else if host_seen && win_events::HOST.load(Ordering::Relaxed) == 0 {
                80
            } else {
                250
            };
            if burst > 0 { burst -= 1; }
            win_events::wait(&mut seen, wait_ms);
            let Some(w) = app.get_webview_window("main") else { return };
            let Ok(h) = w.hwnd() else { continue };
            let me = h.0 as isize;
            if first {
                first = false;
                let isz = w.inner_size().map(|s| format!("{}x{}", s.width, s.height)).unwrap_or_else(|_| "?".into());
                let osz = w.outer_size().map(|s| format!("{}x{}", s.width, s.height)).unwrap_or_else(|_| "?".into());
                let sf = w.scale_factor().unwrap_or(0.0);
                win_anchor::log(&format!("SIZE inner={} outer={} scale={}", isz, osz, sf));
            }
            // 可见性以窗口真实状态为准，不记状态位：窗口可能被别的原因藏起来。
            let vis = win_anchor::visible(me);
            let fg = win_anchor::foreground();
            let fg_pid = if fg != 0 { win_anchor::pid_of(fg) } else { 0 };
            let me_pid = win_anchor::self_pid();
            let aff = win_anchor::find_affinity();
            let aff_pid = aff.map(win_anchor::pid_of).unwrap_or(0);
            // 钩子回调靠这个值过滤位置事件（宿主换了要跟着换）。
            win_events::HOST.store(aff.unwrap_or(0), Ordering::Relaxed);

            // 随宿主退出：只有「本次运行里真的见过宿主窗口」之后才计时，单开管理器不会被误杀。
            // 判据从「窗口消失等 8s」收紧为「Affinity.exe 进程真的不在了 + 0.3s 防抖」：
            // 宿主最小化/重启时进程还在→不退出；进程真没了→0.3s 内退干净，顺带收掉自己拉起的后端。
            if autoexit_on() {
                if aff.is_some() {
                    host_seen = true;
                    host_gone_at = None;
                } else if host_seen {
                    if !win_anchor::affinity_pids().is_empty() {
                        // 进程还活着（最小化 / 宿主正在重启）：不计时。
                        host_gone_at = None;
                    } else {
                        let since = *host_gone_at.get_or_insert_with(std::time::Instant::now);
                        if since.elapsed().as_secs_f64() >= 0.3 {
                            // 最后一次复核：防抖的 0.3s 内又开了宿主就继续留着。
                            if win_anchor::find_affinity().is_some() || !win_anchor::affinity_pids().is_empty() {
                                host_gone_at = None;
                            } else {
                                win_anchor::log("EXIT  host process gone 0.3s");
                                let st = app.state::<Backend>();
                                stop_backend(&st);
                                app.exit(0);
                                return;
                            }
                        }
                    }
                }
            }

            // 手动打开（托盘/单实例）：焦点一旦交给第三方应用就收回。
            let mut manual = MANUAL_SHOW.load(Ordering::SeqCst);
            if manual && fg != 0 && fg_pid != me_pid && fg_pid != aff_pid {
                MANUAL_SHOW.store(false, Ordering::SeqCst);
                manual = false;
            }

            // 自测开关：自动化里抢不到前台，AFF_ANCHOR_FORCE=1 跳过前台判定。
            let forced = std::env::var("AFF_ANCHOR_FORCE").map(|v| v == "1").unwrap_or(false);

            // 该不该显示：手动打开 / 宿主在前台 / 宿主自己的对话框在前台 / 我们的面板在前台。
            let host_ok = match aff {
                Some(a) => {
                    if win_anchor::minimized(a) {
                        false
                    } else {
                        let front = forced
                            || (fg != 0
                                && (fg == win_anchor::root_of(a) || fg_pid == aff_pid || fg_pid == me_pid));
                        // 从 dock（本机 NxDock）/ 第三方外壳启动时，GetForegroundWindow 会一直报外壳的
                        // pid，宿主明明在最上面也被判「不在前台」→ 球永远不亮。兜底：看宿主标题栏
                        // 中间那一点命中的最上层窗口是谁，是宿主就算在前台。
                        front || {
                            let (al, at, aw, _ah) = win_anchor::window_rect(a);
                            win_anchor::topmost_pid_at(al + aw / 2, at + 12) == aff_pid
                        }
                    }
                }
                None => false,
            };
            // 提示条窗口（hint）：贴在宿主底中，宿主不在前台/最小化时跟着隐藏。
            if let Some(hw) = app.get_webview_window("hint") {
                if let Ok(hh) = hw.hwnd() {
                    let host = aff.filter(|_| host_ok).map(|a| {
                        let (al, at, aw, ah) = win_anchor::window_rect(a);
                        (a, al, at, aw, ah)
                    });
                    hint::sync(hh.0 as isize, host);
                }
            }
            // 收起态（小球）贴着宿主右下角走：宿主不是全屏时也不会飘到无关的地方。
            // 藏在后台时也照样摆位，亮出来时不会从旧坐标跳一下。
            let (mw, mh) = { let r = win_anchor::window_rect(me); (r.2, r.3) };
            if let Some(a) = aff {
                let is_min = win_anchor::minimized(a);
                let (al, at, aw, ah) = win_anchor::window_rect(a);
                // 最小化时窗口矩形是 -32000 附近的占位值（宽度还会抖动），
                // 拿它去算交界点/尺寸只会喂给 UIA 一堆垃圾请求：
                // 实测最小化期间探针被打成 ~0.5s 一轮（每轮 300ms+ CPU），球也会被算到屏幕外。
                // 所以最小化期间整段跳过，等还原后第一轮再重算。
                if is_min {
                    placed = None;
                    if host_size.take().is_some() {
                        win_anchor::log("HOST minimized: anchor paused");
                    }
                } else if host_size != Some((aw, ah)) {
                    // 宿主尺寸变了（最大化/还原/拖边框）：交界点要重算；只是移动则不必惊动探针。
                    if host_size.replace((aw, ah)).is_some() {
                        win_anchor::log(&format!("HOSTSIZE {}x{}", aw, ah));
                    }
                    if win_anchor::default_target() { corner_probe::refresh(); }
                }
                // 用高度判断收起/展开：宽度曾被系统莫名改成 152，用它当判据会把球误判成面板。
                if mh <= 100 && !win_anchor::minimized(a) {
                    // 尺寸自愈：见 ensure_ball_size 注释（曾量到 152×50）。纠完重读一次实测尺寸。
                    if let Some((w2, h2)) = win_anchor::ensure_ball_size(me) {
                        win_anchor::log(&format!("SIZE fix {}x{} (was {}x{})", w2, h2, mw, mh));
                    }
                    let (mw, mh) = { let r = win_anchor::window_rect(me); (r.2, r.3) };
                    // 首选：文档视图两根滚动条交界的内角（Affinity 窗口右下角是状态栏/面板，会压住滚动条）；
                    // 宿主只是移动时用上次记下的相对偏移立刻跟上，不必等探针。
                    let (mut x, mut y) = (al + aw - mw - 8, at + ah - mh - 8);
                    let corner = if win_anchor::default_target() { corner_probe::corner_for(al, at, aw, ah) } else { None };
                    if let Some((vx, vy)) = corner {
                        let (bx, by) = (vx - mw - 8, vy - mh - 8);
                        if bx > al && by > at && bx + mw < al + aw && by + mh < at + ah {
                            x = bx;
                            y = by;
                        }
                    }
                    if placed != Some((x, y)) {
                        // 自己窗口的纯移动可以直接从锚定线程发：被 UIPI 拒的是换 z 序，纯移位不会。
                        if win_anchor::move_to(me, x, y) { placed = Some((x, y)); }
                    }
                } else {
                    // 展开成面板后位置由 UI 自己定；收起时必须重新贴回内角。
                    placed = None;
                }
            }
            if !manual && !host_ok {
                if vis {
                    win_anchor::log(&format!("HIDE  fg={} host={:?}", fg, aff));
                    win_anchor::hide(me);
                }
                continue;
            }
            if !vis {
                win_anchor::log(&format!("SHOW  me={} host={:?}", me, aff));
                win_anchor::show_no_activate(me);
                burst = 10;
            }
        }
    });
}
struct Backend(Mutex<Option<Child>>);

#[derive(Serialize)]
struct BackendStatus {
    state: String,
    port: Option<u16>,
    version: Option<String>,
    pid: Option<u32>,
}

#[derive(Serialize, Deserialize)]
struct UiPos { x: i32, y: i32 }

fn plugin_root_pin_path() -> Option<PathBuf> {
    let base = std::env::var("APPDATA").ok()?;
    Some(PathBuf::from(base).join("com.leon.affinity-plugin-manager").join("plugin-root.txt"))
}

/// install_self 写下的插件根（有效才返回：真的含 server/effect_server.py）。
fn plugin_root_pin() -> Option<PathBuf> {
    let p = plugin_root_pin_path()?;
    let s = fs::read_to_string(p).ok()?;
    // PowerShell 5.1 的 Set-Content -Encoding UTF8 会写 BOM，trim 去不掉，必须显式剥。
    let s = s.trim_start_matches('\u{feff}').trim();
    let dir = PathBuf::from(s);
    if dir.join("server").join("effect_server.py").is_file() { Some(dir) } else { None }
}

/// 从 exe 所在目录往上找 affinity-plugin 根（含 server/effect_server.py）
fn find_plugin_root() -> Option<PathBuf> {
    let mut starts: Vec<PathBuf> = Vec::new();
    // 装到 %LOCALAPPDATA% 后 exe 旁边没有 server/，靠插件根钉子找回来。
    if let Some(p) = plugin_root_pin() { starts.push(p); }
    if let Ok(v) = std::env::var("AFFINITY_PLUGIN_ROOT") { starts.push(PathBuf::from(v)); }
    if let Ok(exe) = std::env::current_exe() {
        if let Some(p) = exe.parent() { starts.push(p.to_path_buf()); }
    }
    if let Ok(cwd) = std::env::current_dir() { starts.push(cwd); }
    for start in starts {
        let mut dir = start;
        for _ in 0..8 {
            if dir.join("server").join("effect_server.py").is_file() {
                return Some(dir);
            }
            match dir.parent() { Some(p) => dir = p.to_path_buf(), None => break }
        }
    }
    None
}

fn read_endpoint_port() -> Option<u16> {
    let p = find_plugin_root()?.join("plugin").join("config").join("endpoint.json");
    let s = fs::read_to_string(p).ok()?;
    let v: serde_json::Value = serde_json::from_str(&s).ok()?;
    v.get("port").and_then(|x| x.as_u64()).map(|n| n as u16)
}

fn http_get(port: u16, path: &str) -> Option<String> {
    let addr: SocketAddr = ([127u8, 0, 0, 1], port).into();
    let mut s = TcpStream::connect_timeout(&addr, Duration::from_millis(40)).ok()?;
    s.set_read_timeout(Some(Duration::from_millis(900))).ok()?;
    s.set_write_timeout(Some(Duration::from_millis(900))).ok()?;
    write!(s, "GET {} HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nConnection: close\r\n\r\n", path, port).ok()?;
    let mut buf = Vec::new();
    let _ = s.read_to_end(&mut buf);
    let text = String::from_utf8_lossy(&buf);
    let (head, body) = text.split_once("\r\n\r\n")?;
    if !head.lines().next().unwrap_or("").contains(" 200") { return None; }
    Some(body.to_string())
}

fn http_get_full(port: u16, path: &str) -> Option<(u16, String)> {
    let addr: SocketAddr = ([127u8, 0, 0, 1], port).into();
    let mut s = TcpStream::connect_timeout(&addr, Duration::from_millis(40)).ok()?;
    s.set_read_timeout(Some(Duration::from_secs(120))).ok()?;
    s.set_write_timeout(Some(Duration::from_millis(900))).ok()?;
    write!(s, "GET {} HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nConnection: close\r\n\r\n", path, port).ok()?;
    let mut buf = Vec::new();
    let _ = s.read_to_end(&mut buf);
    let text = String::from_utf8_lossy(&buf);
    let (head, body) = text.split_once("\r\n\r\n")?;
    let code = head.lines().next().unwrap_or("").split_whitespace().nth(1).and_then(|c| c.parse::<u16>().ok())?;
    Some((code, body.to_string()))
}


/// 取原始字节（缩略图等二进制端点）：不走 from_utf8_lossy，JPEG 不会被破坏。
fn http_get_bytes(port: u16, path: &str) -> Option<Vec<u8>> {
    let addr: SocketAddr = ([127u8, 0, 0, 1], port).into();
    let mut s = TcpStream::connect_timeout(&addr, Duration::from_millis(40)).ok()?;
    s.set_read_timeout(Some(Duration::from_secs(20))).ok()?;
    s.set_write_timeout(Some(Duration::from_millis(900))).ok()?;
    write!(s, "GET {} HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nConnection: close\r\n\r\n", path, port).ok()?;
    let mut buf = Vec::new();
    let _ = s.read_to_end(&mut buf);
    let pos = buf.windows(4).position(|w| w == b"\r\n\r\n")?;
    let head = String::from_utf8_lossy(&buf[..pos]).to_string();
    let code: u16 = head.lines().next()?.split_whitespace().nth(1)?.parse().ok()?;
    if code != 200 { return None; }
    Some(buf[pos + 4..].to_vec())
}

fn pct_encode(s: &str) -> String {
    let mut out = String::new();
    for b in s.as_bytes() {
        if b.is_ascii_alphanumeric() || matches!(*b, b'-' | b'_' | b'.' | b'~') {
            out.push(*b as char);
        } else {
            out.push_str(&format!("%{:02X}", b));
        }
    }
    out
}

fn b64_encode(input: &[u8]) -> String {
    const T: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity((input.len() + 2) / 3 * 4);
    for chunk in input.chunks(3) {
        let b0 = chunk[0] as u32;
        let b1 = if chunk.len() > 1 { chunk[1] as u32 } else { 0 };
        let b2 = if chunk.len() > 2 { chunk[2] as u32 } else { 0 };
        let n = (b0 << 16) | (b1 << 8) | b2;
        out.push(T[((n >> 18) & 63) as usize] as char);
        out.push(T[((n >> 12) & 63) as usize] as char);
        out.push(if chunk.len() > 1 { T[((n >> 6) & 63) as usize] as char } else { '=' });
        out.push(if chunk.len() > 2 { T[(n & 63) as usize] as char } else { '=' });
    }
    out
}

fn http_post_json(port: u16, path: &str, body: &str) -> Option<(u16, String)> {
    http_post_json_to(port, path, body, Duration::from_millis(1500))
}

fn http_post_json_to(port: u16, path: &str, body: &str, read_timeout: Duration) -> Option<(u16, String)> {
    let addr: SocketAddr = ([127u8, 0, 0, 1], port).into();
    let mut s = TcpStream::connect_timeout(&addr, Duration::from_millis(40)).ok()?;
    s.set_read_timeout(Some(read_timeout)).ok()?;
    s.set_write_timeout(Some(Duration::from_millis(900))).ok()?;
    write!(s, "POST {} HTTP/1.1\r\nHost: 127.0.0.1:{}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{}", path, port, body.as_bytes().len(), body).ok()?;
    let mut buf = Vec::new();
    let _ = s.read_to_end(&mut buf);
    let text = String::from_utf8_lossy(&buf);
    let (head, body) = text.split_once("\r\n\r\n")?;
    let code = head.lines().next().unwrap_or("").split_whitespace().nth(1).and_then(|c| c.parse::<u16>().ok())?;
    Some((code, body.to_string()))
}

fn probe_health() -> Option<(u16, String, Option<u32>)> {
    let mut ports: Vec<u16> = Vec::new();
    if let Some(p) = read_endpoint_port() { ports.push(p); }
    for p in 8799u16..=8815u16 { if !ports.contains(&p) { ports.push(p); } }
    for p in ports {
        if let Some(body) = http_get(p, "/health") {
            if let Ok(v) = serde_json::from_str::<serde_json::Value>(&body) {
                if v.get("service").and_then(|x| x.as_str()) == Some("affinity-effect-server") {
                    let ver = v.get("version").and_then(|x| x.as_str()).unwrap_or("?").to_string();
                    let pid = v.get("pid").and_then(|x| x.as_u64()).map(|n| n as u32);
                    return Some((p, ver, pid));
                }
            }
        }
    }
    None
}

fn child_alive(state: &Backend) -> bool {
    let mut g = state.0.lock().unwrap();
    match g.as_mut() {
        Some(c) => matches!(c.try_wait(), Ok(None)),
        None => false,
    }
}

/// 日志上限：后端每来一个请求就往 stderr 写一行，管理器 1.5s 拉一次 daemon/state，
/// 不轮转的话 backend.err.log 一天能涨到十几 MB（实测 23 分钟 200KB）。
const LOG_MAX_BYTES: u64 = 2 * 1024 * 1024;

/// append 前若超上限就把旧文件挪成 `xxx.log.1`（只留一份旧的，覆盖上一次的 .1）。
fn rotate_log(path: &std::path::Path, max: u64) {
    let Ok(md) = std::fs::metadata(path) else { return };
    if md.len() <= max { return; }
    let mut bak = path.as_os_str().to_os_string();
    bak.push(".1");
    let bak = std::path::PathBuf::from(bak);
    let _ = std::fs::remove_file(&bak);
    let _ = std::fs::rename(path, &bak);
}

fn spawn_backend(state: &Backend) -> Result<String, String> {
    // 探到已有后端时把它的 pid 记下来：spawn 这条路只收自己拉起的子进程，别的实例留下的后端
    // 会在退出后变成孤儿、一直占着 8800（§22.10）。退出路径调用 kill_adopted_backend() 收它。
    if let Some((_, _, pid)) = probe_health() {
        ADOPTED_BACKEND.store(pid.unwrap_or(0), std::sync::atomic::Ordering::SeqCst);
        return Ok("already-running".into());
    }
    let root = find_plugin_root().ok_or_else(|| "找不到 affinity-plugin 根（server/effect_server.py）".to_string())?;
    let script = root.join("server").join("effect_server.py");
    let mut g = state.0.lock().unwrap();
    if let Some(c) = g.as_mut() {
        if matches!(c.try_wait(), Ok(None)) { return Ok("already-running".into()); }
    }
    // 打包版：<root>\runtime\effect-server.exe（PyInstaller 单目录）；源码版回退到 python。
    // 两条路都注入 AFFINITY_PLUGIN_ROOT，保证 plugin/ config/ server/assets 都能定位到。
    let bundled = root.join("runtime").join("effect-server.exe");
    win_anchor::log(&format!("BACKEND spawn: root={} bundled={} exists={}", root.display(), bundled.display(), bundled.is_file()));
    let mut cmd = if bundled.is_file() {
        let mut c = Command::new(&bundled);
        c.arg("--port").arg("8799")
            .arg("--parent-pid").arg(std::process::id().to_string());
        c
    } else {
        let mut c = Command::new("python");
        c.arg("-X").arg("utf8").arg(&script).arg("--port").arg("8799")
            .arg("--parent-pid").arg(std::process::id().to_string());
        c
    };
    cmd.env("AFFINITY_PLUGIN_ROOT", &root)
        .current_dir(&root)
        .stdin(Stdio::null());
    // 后端日志落盘：以前 stdout/stderr 直接丢进 null，出问题时（比如 python 原生崩溃）
    // 现场一个字都留不下，只能靠进程列表猜。改成 append 到 logs/backend.{out,err}.log。
    let log_dir = root.join("logs");
    let _ = std::fs::create_dir_all(&log_dir);
    let out_log = log_dir.join("backend.out.log");
    let err_log = log_dir.join("backend.err.log");
    rotate_log(&out_log, LOG_MAX_BYTES);
    rotate_log(&err_log, LOG_MAX_BYTES);
    match (
        std::fs::OpenOptions::new().create(true).append(true).open(&out_log),
        std::fs::OpenOptions::new().create(true).append(true).open(&err_log),
    ) {
        (Ok(o), Ok(e)) => {
            cmd.stdout(Stdio::from(o)).stderr(Stdio::from(e));
        }
        _ => {
            cmd.stdout(Stdio::null()).stderr(Stdio::null());
        }
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
    }
    let child = cmd.spawn().map_err(|e| {
        win_anchor::log(&format!("BACKEND spawn FAIL: {}", e));
        format!("启动后端失败: {e}")
    })?;
    win_anchor::log(&format!("BACKEND spawn ok pid={}", child.id()));
    *g = Some(child);
    ADOPTED_BACKEND.store(0, std::sync::atomic::Ordering::SeqCst);
    Ok("started".into())
}

fn stop_backend(state: &Backend) {
    if let Ok(mut g) = state.0.lock() {
        if let Some(mut c) = g.take() {
            let _ = c.kill();
            // 有界等待：kill 已发出，最多等 200ms 让子进程收尾，不把退出卡在 wait() 上。
            let deadline = std::time::Instant::now() + std::time::Duration::from_millis(200);
            while std::time::Instant::now() < deadline {
                if matches!(c.try_wait(), Ok(Some(_))) { break; }
                std::thread::sleep(std::time::Duration::from_millis(20));
            }
        }
    }
    kill_adopted_backend();
}

/// 后端不是本实例拉起的（spawn 时探到 /health 就返回 already-running）时，退出只收子进程会留下
/// 一个孤儿永远占着 8800。这里按记录下来的 pid 收掉它，但要先确认两件事：
/// ① /health 报的还是这个 pid（否则那东西已经换人/已死）；② 没有别的管理器实例活着（它可能正用着）。
static ADOPTED_BACKEND: std::sync::atomic::AtomicU32 = std::sync::atomic::AtomicU32::new(0);

fn kill_adopted_backend() {
    use std::sync::atomic::Ordering;
    let pid = ADOPTED_BACKEND.swap(0, Ordering::SeqCst);
    if pid == 0 { return; }
    let still_ours = matches!(probe_health(), Some((_, _, Some(p))) if p == pid);
    if !still_ours { return; }
    let me = win_anchor::self_pid();
    let exe = std::env::current_exe().ok()
        .and_then(|p| p.file_name().map(|s| s.to_string_lossy().to_string()))
        .unwrap_or_else(|| "affinity-plugin-manager.exe".to_string());
    let others: Vec<u32> = win_anchor::pids_named(&exe).into_iter().filter(|&p| p != me).collect();
    if !others.is_empty() {
        // 别的管理器还在用它，别打断；把记录放回去，等它自己退出时再收。
        ADOPTED_BACKEND.store(pid, Ordering::SeqCst);
        win_anchor::log(&format!("ADOPTED backend pid={} kept (manager {:?} alive)", pid, others));
        return;
    }
    let ok = win_anchor::kill_pid(pid);
    win_anchor::log(&format!("ADOPTED backend pid={} killed={}", pid, ok));
}

// 后端看护：管理器是这个插件唯一入口，后端崩了不该指望用户去点「一键启动」。
// 防误伤：①连续 3 次（约 6s）探不到才动手，避让正常重启窗口；②两次拉起间隔 ≥15s 防风暴；
// ③用户手动「停止后端」置 BACKEND_PAUSED，看护立即停手直到再点启动。
// 启动时后端没起来（python 不在 PATH 等）也照样重试，所以不设「必须先见过健康」的前置。
// 单实例由后端自己的独占绑定兜底（effect_server.py 的 _Server），这里多拉几次也不会双监听。
static BACKEND_PAUSED: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

fn start_backend_watchdog(app: tauri::AppHandle) {
    std::thread::spawn(move || {
        use std::sync::atomic::Ordering;
        let mut fails = 0u32;
        let mut last_spawn: Option<std::time::Instant> = None;
        loop {
            std::thread::sleep(Duration::from_secs(2));
            if probe_health().is_some() {
                fails = 0;
                continue;
            }
            if BACKEND_PAUSED.load(Ordering::SeqCst) { continue; }
            fails += 1;
            if fails < 3 { continue; }
            if let Some(t) = last_spawn {
                if t.elapsed().as_secs() < 15 { continue; }
            }
            let st = app.state::<Backend>();
            let r = spawn_backend(&st);
            win_anchor::log(&format!("BACKEND restart: {:?}", r));
            last_spawn = Some(std::time::Instant::now());
            fails = 0;
        }
    });
}

#[tauri::command]
fn backend_status(state: State<'_, Backend>) -> BackendStatus {
    if let Some((port, version, pid)) = probe_health() {
        return BackendStatus { state: "green".into(), port: Some(port), version: Some(version), pid };
    }
    let alive = child_alive(&state);
    BackendStatus { state: if alive { "yellow".into() } else { "grey".into() }, port: None, version: None, pid: None }
}

#[tauri::command]
fn start_backend(state: State<'_, Backend>) -> Result<String, String> {
    // 手动启动 = 解除看护暂停（前端「一键启动」走这里）。
    BACKEND_PAUSED.store(false, std::sync::atomic::Ordering::SeqCst);
    spawn_backend(&state)
}

#[tauri::command]
fn stop_backend_cmd(state: State<'_, Backend>) -> bool {
    // 用户手动停 = 明确的「别管我」，看护线程停手，直到再点启动。
    BACKEND_PAUSED.store(true, std::sync::atomic::Ordering::SeqCst);
    stop_backend(&state);
    true
}
#[tauri::command]
fn get_plugins() -> Result<serde_json::Value, String> {
    let (port, _, _) = probe_health().ok_or_else(|| "后端未运行".to_string())?;
    let body = http_get(port, "/v1/plugins").ok_or_else(|| "读取 /v1/plugins 失败".to_string())?;
    serde_json::from_str(&body).map_err(|e| e.to_string())
}

#[tauri::command]
fn set_plugin_enabled(id: String, enabled: bool) -> Result<serde_json::Value, String> {
    let (port, _, _) = probe_health().ok_or_else(|| "后端未运行".to_string())?;
    let body = http_get(port, "/v1/plugins").ok_or_else(|| "读取 /v1/plugins 失败".to_string())?;
    let cur: serde_json::Value = serde_json::from_str(&body).map_err(|e| e.to_string())?;
    let items = cur.get("items").and_then(|x| x.as_array()).ok_or_else(|| "插件列表格式不对".to_string())?;
    let mut map = serde_json::Map::new();
    for it in items {
        let pid = it.get("id").and_then(|x| x.as_str()).unwrap_or("");
        if !pid.is_empty() {
            let en = it.get("enabled").and_then(|x| x.as_bool()).unwrap_or(false);
            map.insert(pid.to_string(), serde_json::Value::Bool(en));
        }
    }
    map.insert(id, serde_json::Value::Bool(enabled));
    let payload = serde_json::json!({ "enabled": map }).to_string();
    let (code, resp) = http_post_json(port, "/v1/plugins", &payload).ok_or_else(|| "POST /v1/plugins 失败".to_string())?;
    if code != 200 { return Err(format!("POST /v1/plugins {}: {}", code, resp)); }
    serde_json::from_str(&resp).map_err(|e| e.to_string())
}

fn ui_json_path(app: &tauri::AppHandle) -> PathBuf {
    match app.path().app_config_dir() {
        Ok(dir) => { let _ = fs::create_dir_all(&dir); dir.join("ui.json") }
        Err(_) => std::env::temp_dir().join("affinity-plugin-manager-ui.json"),
    }
}

fn plugins_dir_path() -> Result<PathBuf, String> {
    let root = find_plugin_root().ok_or_else(|| "找不到 affinity-plugin 根（server/effect_server.py）".to_string())?;
    let dir = root.join("plugins");
    fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    Ok(dir)
}

#[tauri::command]
fn open_plugin_dir() -> Result<String, String> {
    let dir = plugins_dir_path()?;
    Command::new("explorer.exe").arg(&dir).spawn().map_err(|e| format!("打开插件目录失败: {e}"))?;
    Ok(dir.to_string_lossy().to_string())
}

#[tauri::command]
fn install_plugin_zip(name: String, data: Vec<u8>) -> Result<serde_json::Value, String> {
    // 解包与校验只在宿主（Python）里做一份：管理器只把字节送过去，
    // 否则「面板说装好了、宿主其实没认」这种双实现迟早对不上。
    let (port, _, _) = probe_health().ok_or_else(|| "后端未运行，插件装不进去".to_string())?;
    let payload = serde_json::json!({ "name": name, "data_b64": b64_encode(&data) }).to_string();
    let (code, resp) = http_post_json_to(port, "/v1/plugins/install", &payload, Duration::from_secs(60))
        .ok_or_else(|| "POST /v1/plugins/install 失败".to_string())?;
    if code != 200 { return Err(format!("安装失败（{}）：{}", code, resp)); }
    serde_json::from_str(&resp).map_err(|e| e.to_string())
}

/// 拖动安装：webview 的原生拖放事件给的是真实路径，直接交给宿主读盘，
/// 不必把整个包读进 JS 再 base64（几十 MB 的包会卡主线程）。
#[tauri::command]
fn install_plugin_pack(path: String) -> Result<serde_json::Value, String> {
    let (port, _, _) = probe_health().ok_or_else(|| "后端未运行，插件装不进去".to_string())?;
    let payload = serde_json::json!({ "path": path }).to_string();
    let (code, resp) = http_post_json_to(port, "/v1/plugins/install", &payload, Duration::from_secs(60))
        .ok_or_else(|| "POST /v1/plugins/install 失败".to_string())?;
    if code != 200 { return Err(format!("安装失败（{}）：{}", code, resp)); }
    serde_json::from_str(&resp).map_err(|e| e.to_string())
}

#[tauri::command]
fn uninstall_plugin(id: String) -> Result<serde_json::Value, String> {
    // 同样交给宿主：它要顺手清掉装载缓存，否则刚卸载的滤镜还能被调用。
    let (port, _, _) = probe_health().ok_or_else(|| "后端未运行".to_string())?;
    let payload = serde_json::json!({ "id": id }).to_string();
    let (code, resp) = http_post_json_to(port, "/v1/plugins/uninstall", &payload, Duration::from_secs(30))
        .ok_or_else(|| "POST /v1/plugins/uninstall 失败".to_string())?;
    if code != 200 { return Err(format!("卸载失败（{}）：{}", code, resp)); }
    serde_json::from_str(&resp).map_err(|e| e.to_string())
}

#[tauri::command]
fn get_fx_catalogue() -> Result<serde_json::Value, String> {
    let (port, _, _) = probe_health().ok_or_else(|| "后端未运行".to_string())?;
    let body = http_get(port, "/v1/fx").ok_or_else(|| "读取 /v1/fx 失败".to_string())?;
    serde_json::from_str(&body).map_err(|e| e.to_string())
}

/// 预设缩略图：后端按内置样张渲染，这里转成 data URI 交给 webview（省一次跨源请求）。
#[tauri::command]
fn preset_thumb(id: String, size: Option<u32>) -> Result<String, String> {
    let (port, _, _) = probe_health().ok_or_else(|| "后端未运行".to_string())?;
    let sz = size.unwrap_or(96).clamp(48, 256);
    let path = format!("/v1/presets/thumb?id={}&size={}", pct_encode(&id), sz);
    let bytes = http_get_bytes(port, &path).ok_or_else(|| format!("缩略图读取失败：{}", id))?;
    if bytes.len() < 200 { return Err(format!("缩略图过小（{} 字节）：{}", bytes.len(), id)); }
    Ok(format!("data:image/jpeg;base64,{}", b64_encode(&bytes)))
}
#[tauri::command]
fn get_presets() -> Result<serde_json::Value, String> {
    let (port, _, _) = probe_health().ok_or_else(|| "后端未运行".to_string())?;
    let body = http_get(port, "/v1/presets").ok_or_else(|| "读取 /v1/presets 失败".to_string())?;
    serde_json::from_str(&body).map_err(|e| e.to_string())
}

/// 存一条用户预设（面板「存为预设」）：name + steps[{filter, params}]，可选 id 覆盖。
#[tauri::command]
fn preset_save(name: String, steps: serde_json::Value, id: Option<String>) -> Result<serde_json::Value, String> {
    let (port, _, _) = probe_health().ok_or_else(|| "后端未运行".to_string())?;
    let payload = serde_json::json!({ "name": name, "steps": steps,
                                      "id": id.unwrap_or_default() }).to_string();
    let (code, body) = http_post_json(port, "/v1/presets/save", &payload)
        .ok_or_else(|| "连接后端失败".to_string())?;
    if code != 200 {
        return Err(format!("后端 {}: {}", code, body.chars().take(300).collect::<String>()));
    }
    serde_json::from_str(&body).map_err(|e| e.to_string())
}

/// 删一条用户预设（内置的不许删，后端会拒）。
#[tauri::command]
fn preset_delete(id: String) -> Result<serde_json::Value, String> {
    let (port, _, _) = probe_health().ok_or_else(|| "后端未运行".to_string())?;
    let payload = serde_json::json!({ "id": id }).to_string();
    let (code, body) = http_post_json(port, "/v1/presets/delete", &payload)
        .ok_or_else(|| "连接后端失败".to_string())?;
    if code != 200 {
        return Err(format!("后端 {}: {}", code, body.chars().take(300).collect::<String>()));
    }
    serde_json::from_str(&body).map_err(|e| e.to_string())
}

#[tauri::command]
fn get_models_meta() -> Result<serde_json::Value, String> {
    let (port, _, _) = probe_health().ok_or_else(|| "后端未运行".to_string())?;
    let body = http_get(port, "/v1/models").ok_or_else(|| "读取 /v1/models 失败".to_string())?;
    serde_json::from_str(&body).map_err(|e| e.to_string())
}

#[tauri::command]
fn run_file_op(req: serde_json::Value) -> Result<serde_json::Value, String> {
    let (port, _, _) = probe_health().ok_or_else(|| "后端未运行".to_string())?;
    let op = req.get("op").and_then(|x| x.as_str()).unwrap_or("").to_string();
    let data: Vec<u8> = req.get("data").and_then(|x| x.as_array())
        .map(|a| a.iter().map(|v| v.as_u64().unwrap_or(0) as u8).collect())
        .unwrap_or_default();
    if data.is_empty() { return Err("没有图片数据".to_string()); }
    let filename = req.get("filename").and_then(|x| x.as_str()).unwrap_or("image.png").to_string();
    let raw_ext = std::path::Path::new(&filename).extension().and_then(|x| x.to_str()).unwrap_or("png").to_ascii_lowercase();
    let ext: String = raw_ext.chars().filter(|c| c.is_ascii_alphanumeric()).take(8).collect();
    let ext = if ext.is_empty() { "png".to_string() } else { ext };
    let stamp = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_millis()).unwrap_or(0);
    let tmp_in = std::env::temp_dir().join(format!("affinity-run-{}-{}.{}", std::process::id(), stamp, ext));
    fs::write(&tmp_in, &data).map_err(|e| format!("写临时输入失败: {e}"))?;
    let root = find_plugin_root().ok_or_else(|| "找不到 affinity-plugin 根".to_string())?;
    let out_dir = root.join("out");
    fs::create_dir_all(&out_dir).map_err(|e| e.to_string())?;
    let raw_stem = std::path::Path::new(&filename).file_stem().and_then(|x| x.to_str()).unwrap_or("image");
    let clean_stem: String = raw_stem.chars().filter(|c| c.is_ascii_alphanumeric() || *c == '-' || *c == '_').take(32).collect();
    let clean_stem = if clean_stem.is_empty() { "image".to_string() } else { clean_stem };
    let is_fx = op == "fx";
    let tag = if is_fx {
        format!("fx-{}", req.get("name").and_then(|x| x.as_str()).unwrap_or("filter"))
    } else {
        format!("cutout-{}", req.get("model").and_then(|x| x.as_str()).unwrap_or("auto"))
    };
    let out_path = out_dir.join(format!("{}-{}-{}.png", stamp, tag, clean_stem));
    let in_s = pct_encode(&tmp_in.to_string_lossy());
    let out_s = pct_encode(&out_path.to_string_lossy());
    let path = if is_fx {
        let name = req.get("name").and_then(|x| x.as_str()).unwrap_or("photocopy");
        let scale = req.get("scale").and_then(|x| x.as_str()).unwrap_or("down");
        let spec = req.get("spec").cloned().unwrap_or_else(|| serde_json::json!({}));
        format!("/v1/file/fx/style?in={}&out={}&name={}&scale={}&spec={}", in_s, out_s, pct_encode(name), pct_encode(scale), pct_encode(&spec.to_string()))
    } else if op == "cutout" {
        let model = req.get("model").and_then(|x| x.as_str()).unwrap_or("auto");
        let alpha = req.get("alpha").and_then(|x| x.as_str()).unwrap_or("decontaminate");
        format!("/v1/file/auto?in={}&out={}&model={}&alpha={}", in_s, out_s, pct_encode(model), pct_encode(alpha))
    } else {
        let _ = fs::remove_file(&tmp_in);
        return Err(format!("未知运行类型: {op}"));
    };
    let (code, body) = match http_get_full(port, &path) {
        Some(x) => x,
        None => { let _ = fs::remove_file(&tmp_in); return Err("连接后端失败".to_string()); }
    };
    let _ = fs::remove_file(&tmp_in);
    if code != 200 { return Err(format!("后端 {}: {}", code, body.chars().take(300).collect::<String>())); }
    let mut v: serde_json::Value = serde_json::from_str(&body).map_err(|e| e.to_string())?;
    if let Some(s) = v.get("out").and_then(|x| x.as_str()) {
        if let Ok(b) = fs::read(s) { v["preview"] = serde_json::json!(format!("data:image/png;base64,{}", b64_encode(&b))); }
    }
    v["outPath"] = serde_json::json!(out_path.to_string_lossy().to_string());
    Ok(v)
}

// ---- Affinity 直连（MCP 6767）：面板点一下就落到当前文档，不用用户先跑脚本 ----
// 提示条要「实时」：告诉前端宿主在不在、有没有被最小化、是不是前台 —— 前端据此决定显示哪一组键
#[tauri::command]
fn host_state() -> serde_json::Value {
    // 判据必须和锚定线程的 host_ok 完全一致，否则「窗口亮着但没内容」
    let aff = win_anchor::find_affinity();
    let fg = win_anchor::foreground();
    let me_pid = win_anchor::self_pid();
    let aff_pid = aff.map(win_anchor::pid_of).unwrap_or(0);
    let fg_pid = if fg != 0 { win_anchor::pid_of(fg) } else { 0 };
    let minimized = aff.map(win_anchor::minimized).unwrap_or(false);
    let forced = std::env::var("AFF_ANCHOR_FORCE").map(|v| v == "1").unwrap_or(false);
    let foreground = match aff {
        Some(a) => {
            !minimized
                && (forced
                    || (fg != 0
                        && (fg == win_anchor::root_of(a) || fg_pid == aff_pid || fg_pid == me_pid))
                    || {
                        let (al, at, aw, _ah) = win_anchor::window_rect(a);
                        win_anchor::topmost_pid_at(al + aw / 2, at + 12) == aff_pid
                    })
        }
        None => false,
    };
    let tool = toolwatch::last().and_then(|(vk, age)| {
        let n = toolwatch::name(vk);
        if n.is_empty() { return None; }
        let key = char::from_u32(vk).map(|c| c.to_string()).unwrap_or_default();
        Some(serde_json::json!({ "key": key, "name": n, "age": age, "source": "key" }))
    });
    let (hits, acc) = toolwatch::stats();
    let sig = toolwatch::sig_state();
    let tool = tool.or_else(|| {
        let n = sig["learned_tool"].as_str().unwrap_or("");
        if n.is_empty() { None }
        else { Some(serde_json::json!({ "key": "", "name": n, "age": sig["sig_age"], "source": "sig" })) }
    });
    serde_json::json!({ "present": aff.is_some(), "minimized": minimized,
                           "foreground": foreground, "pid": aff_pid,
                           "idle_ms": win_anchor::idle_ms(),
                           "tool": tool, "tool_hits": hits, "tool_accept": acc,
                           "sig": sig["sig"], "sig_age": sig["sig_age"], "learn_count": sig["learn_count"],
                           "combo": toolwatch::combo_state() })
}

/// 自测用：把「当前工具」设成某个字母（等价于用户在 Affinity 里按了这个工具键）。
#[tauri::command]
fn tool_probe(key: String) -> serde_json::Value {
    let vk = key.chars().next().map(|c| c.to_ascii_uppercase() as u32).unwrap_or(0);
    toolwatch::force(vk);
    serde_json::json!({ "vk": vk, "name": toolwatch::name(vk) })
}

#[tauri::command]
fn affinity_status() -> Result<serde_json::Value, String> {
    let (port, _, _) = probe_health().ok_or_else(|| "后端未运行".to_string())?;
    let body = http_get(port, "/v1/affinity/status").ok_or_else(|| "连接后端失败".to_string())?;
    serde_json::from_str(&body).map_err(|e| e.to_string())
}

#[tauri::command]
fn affinity_apply(plugin: String, params: serde_json::Value, preset: Option<String>,
                  overrides: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    let (port, _, _) = probe_health().ok_or_else(|| "后端未运行".to_string())?;
    let payload = serde_json::json!({ "plugin": plugin, "params": params,
                                      "preset": preset.unwrap_or_default(),
                                      "overrides": overrides.unwrap_or_else(|| serde_json::json!({})),
                                      "as_layer": true }).to_string();
    // 大图 + 重滤镜可能要十几秒，别用默认 1.5s
    let (code, body) = http_post_json_to(port, "/v1/affinity/apply", &payload, Duration::from_secs(300))
        .ok_or_else(|| "连接后端失败".to_string())?;
    if code != 200 {
        return Err(format!("后端 {}: {}", code, body.chars().take(300).collect::<String>()));
    }
    serde_json::from_str(&body).map_err(|e| e.to_string())
}

// M3.7 两段式预览：只算不落层。面板拖滑杆打这个，文档一点不动。
// src_key = 上一次预览返回的源像素指纹，回传可让后端跳过「读 Affinity 选区像素」
// （每帧一次脚本往返 + 十几 MB 传输，拖动时根本来不及）。
#[tauri::command]
fn affinity_preview(plugin: String, params: serde_json::Value, src_id: Option<String>,
                    src_key: Option<String>, preset: Option<String>,
                    overrides: Option<serde_json::Value>) -> Result<serde_json::Value, String> {
    let (port, _, _) = probe_health().ok_or_else(|| "后端未运行".to_string())?;
    let payload = serde_json::json!({
        "plugin": plugin,
        "preset": preset.unwrap_or_default(),
        "overrides": overrides.unwrap_or_else(|| serde_json::json!({})),
        "params": params,
        "src_id": src_id.unwrap_or_default(),
        "src_key": src_key.unwrap_or_default(),
    }).to_string();
    let (code, body) = http_post_json_to(port, "/v1/affinity/preview?fmt=json", &payload, Duration::from_secs(120))
        .ok_or_else(|| "连接后端失败".to_string())?;
    if code != 200 {
        return Err(format!("后端 {}: {}", code, body.chars().take(300).collect::<String>()));
    }
    serde_json::from_str(&body).map_err(|e| e.to_string())
}


// ---- 原生活滤镜（A 类）：目录 / 落层 / 改参 / 探测 / 删 / 撤销 ----
// 这些直接走 Affinity 的 JSLib，落在画布上就是原生的可编辑滤镜层，不走图像算法。
fn native_post(path: &str, payload: serde_json::Value, secs: u64) -> Result<serde_json::Value, String> {
    let (port, _, _) = probe_health().ok_or_else(|| "后端未运行".to_string())?;
    let (code, body) = http_post_json_to(port, path, &payload.to_string(), Duration::from_secs(secs))
        .ok_or_else(|| "连接后端失败".to_string())?;
    if code != 200 {
        return Err(format!("后端 {}: {}", code, body.chars().take(300).collect::<String>()));
    }
    serde_json::from_str(&body).map_err(|e| e.to_string())
}

// 滤镜链：摘掉叠加链上的某一步，后端原地重算同一层
#[tauri::command]
fn affinity_chain_remove(id: String, index: i64) -> Result<serde_json::Value, String> {
    let (port, _, _) = probe_health().ok_or_else(|| "后端未运行".to_string())?;
    let payload = serde_json::json!({ "id": id, "index": index }).to_string();
    let (code, body) = http_post_json_to(port, "/v1/affinity/chain/remove", &payload, Duration::from_secs(300))
        .ok_or_else(|| "连接后端失败".to_string())?;
    if code != 200 {
        return Err(format!("后端 {}: {}", code, body.chars().take(300).collect::<String>()));
    }
    serde_json::from_str(&body).map_err(|e| e.to_string())
}

#[tauri::command]
fn native_filters() -> Result<serde_json::Value, String> {
    let (port, _, _) = probe_health().ok_or_else(|| "后端未运行".to_string())?;
    let body = http_get(port, "/v1/native/filters").ok_or_else(|| "连接后端失败".to_string())?;
    serde_json::from_str(&body).map_err(|e| e.to_string())
}

#[tauri::command]
fn native_apply(filter: String, params: serde_json::Value) -> Result<serde_json::Value, String> {
    native_post("/v1/native/apply", serde_json::json!({ "filter": filter, "params": params }), 120)
}

#[tauri::command]
fn native_set(filter: String, params: serde_json::Value) -> Result<serde_json::Value, String> {
    native_post("/v1/native/set", serde_json::json!({ "filter": filter, "params": params }), 120)
}

#[tauri::command]
fn native_detect() -> Result<serde_json::Value, String> {
    native_post("/v1/native/detect", serde_json::json!({}), 60)
}

#[tauri::command]
fn native_remove() -> Result<serde_json::Value, String> {
    native_post("/v1/native/remove", serde_json::json!({}), 60)
}

#[tauri::command]
fn native_undo() -> Result<serde_json::Value, String> {
    native_post("/v1/native/undo", serde_json::json!({}), 60)
}

#[tauri::command]
fn open_out_dir() -> Result<String, String> {
    let root = find_plugin_root().ok_or_else(|| "找不到 affinity-plugin 根".to_string())?;
    let dir = root.join("out");
    fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    Command::new("explorer.exe").arg(&dir).spawn().map_err(|e| format!("打开输出目录失败: {e}"))?;
    Ok(dir.to_string_lossy().to_string())
}

#[tauri::command]
fn read_file_bytes(path: String) -> Result<Vec<u8>, String> {
    fs::read(&path).map_err(|e| format!("读取文件失败: {e}"))
}

fn native_bridge_script_path() -> Option<PathBuf> {
    let root = find_plugin_root()?;
    let p = root.join("plugin").join("affinity-plugins.js");
    if p.is_file() { Some(p) } else { None }
}

fn affinity_scripts_dir() -> Option<PathBuf> {
    if let Ok(v) = std::env::var("AFFINITY_SCRIPTS_DIR") {
        let p = PathBuf::from(v);
        if p.is_dir() { return Some(p); }
    }
    let appdata = std::env::var_os("APPDATA")?;
    let common = PathBuf::from(appdata).join("Affinity").join("Common");
    if let Ok(rd) = fs::read_dir(&common) {
        for e in rd.flatten() {
            let p = e.path().join("Scripts");
            if p.is_dir() { return Some(p); }
        }
    }
    None
}

fn bridge_status_json() -> serde_json::Value {
    let script = native_bridge_script_path();
    let scripts_dir = affinity_scripts_dir();
    let installed_path = scripts_dir.as_ref().map(|d| d.join("affinity-plugins.js"));
    let installed = match (&script, &installed_path) {
        (Some(s), Some(i)) => fs::read(s).ok().zip(fs::read(i).ok()).map(|(a, b)| a == b).unwrap_or(false),
        _ => false,
    };
    serde_json::json!({
        "ok": true,
        "script": script.as_ref().map(|p| p.to_string_lossy().to_string()),
        "scriptExists": script.is_some(),
        "scripts_dir": scripts_dir.as_ref().map(|p| p.to_string_lossy().to_string()),
        "installed": installed,
        "installed_path": installed_path.as_ref().map(|p| p.to_string_lossy().to_string()),
    })
}

#[tauri::command]
fn native_bridge_status() -> serde_json::Value { bridge_status_json() }

#[tauri::command]
fn install_native_bridge() -> Result<serde_json::Value, String> {
    let script = native_bridge_script_path().ok_or_else(|| "找不到 plugin/affinity-plugins.js".to_string())?;
    let dir = affinity_scripts_dir().ok_or_else(|| "找不到 Affinity Scripts 目录".to_string())?;
    fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    let dest = dir.join("affinity-plugins.js");
    fs::copy(&script, &dest).map_err(|e| format!("安装脚本失败: {e}"))?;
    Ok(bridge_status_json())
}

#[tauri::command]
fn open_scripts_dir() -> Result<String, String> {
    let dir = affinity_scripts_dir().ok_or_else(|| "找不到 Affinity Scripts 目录".to_string())?;
    Command::new("explorer.exe").arg(&dir).spawn().map_err(|e| format!("打开 Scripts 目录失败: {e}"))?;
    Ok(dir.to_string_lossy().to_string())
}

fn affinity_ps_plugins_dir() -> Option<PathBuf> {
    if let Ok(v) = std::env::var("AFFINITY_PS_PLUGINS_DIR") {
        let p = PathBuf::from(v);
        if p.is_dir() { return Some(p); }
    }
    let appdata = std::env::var_os("APPDATA")?;
    let root = PathBuf::from(appdata).join("Affinity").join("Affinity");
    if let Ok(rd) = fs::read_dir(&root) {
        for e in rd.flatten() {
            let p = e.path().join("Plugins");
            if p.is_dir() { return Some(p); }
        }
    }
    None
}

fn affinity_ps_settings_path() -> Option<PathBuf> {
    let dir = affinity_ps_plugins_dir()?;
    let parent = dir.parent()?.to_path_buf();
    Some(parent.join("Settings").join("PhotoshopPluginsPreferences.xml"))
}

fn ps_bridge_source_path() -> Option<PathBuf> {
    let root = find_plugin_root()?;
    let p = root.join("ps-filter").join("build").join("AffinityBridge.8bf");
    if p.is_file() { Some(p) } else { None }
}

fn ps_allow_unknown() -> bool {
    affinity_ps_settings_path()
        .and_then(|p| fs::read_to_string(p).ok())
        .map(|s| s.contains("<AllowUnknownPlugins>true</AllowUnknownPlugins>"))
        .unwrap_or(false)
}

fn ensure_ps_allow_unknown() -> Result<bool, String> {
    let p = affinity_ps_settings_path().ok_or_else(|| "找不到 Affinity Photoshop 插件设置文件".to_string())?;
    let s = fs::read_to_string(&p).map_err(|e| format!("读取 Photoshop 插件设置失败: {e}"))?;
    if s.contains("<AllowUnknownPlugins>true</AllowUnknownPlugins>") { return Ok(true); }
    let out = if s.contains("<AllowUnknownPlugins>false</AllowUnknownPlugins>") {
        s.replace("<AllowUnknownPlugins>false</AllowUnknownPlugins>", "<AllowUnknownPlugins>true</AllowUnknownPlugins>")
    } else if let Some(i) = s.find("<Directories") {
        format!("{}<AllowUnknownPlugins>true</AllowUnknownPlugins>\n\t{}", &s[..i], &s[i..])
    } else if let Some(i) = s.find("</Settings>") {
        format!("{}<AllowUnknownPlugins>true</AllowUnknownPlugins>\n{}", &s[..i], &s[i..])
    } else {
        return Err("PhotoshopPluginsPreferences.xml 结构不认识".to_string());
    };
    fs::write(&p, out).map_err(|e| format!("写 Photoshop 插件设置失败: {e}"))?;
    Ok(true)
}

fn ps_bridge_status_json() -> serde_json::Value {
    let source = ps_bridge_source_path();
    let dir = affinity_ps_plugins_dir();
    let installed_path = dir.as_ref().map(|d| d.join("AffinityBridge.8bf"));
    let installed = match (&source, &installed_path) {
        (Some(s), Some(i)) => fs::read(s).ok().zip(fs::read(i).ok()).map(|(a, b)| a == b).unwrap_or(false),
        _ => false,
    };
    serde_json::json!({
        "ok": true,
        "source": source.as_ref().map(|p| p.to_string_lossy().to_string()),
        "sourceExists": source.is_some(),
        "plugins_dir": dir.as_ref().map(|p| p.to_string_lossy().to_string()),
        "installed": installed,
        "installed_path": installed_path.as_ref().map(|p| p.to_string_lossy().to_string()),
        "settings_path": affinity_ps_settings_path().map(|p| p.to_string_lossy().to_string()),
        "allow_unknown": ps_allow_unknown(),
    })
}

#[tauri::command]
fn ps_bridge_status() -> serde_json::Value { ps_bridge_status_json() }

#[tauri::command]
fn install_ps_bridge() -> Result<serde_json::Value, String> {
    let source = ps_bridge_source_path().ok_or_else(|| "找不到 ps-filter/build/AffinityBridge.8bf".to_string())?;
    let dir = affinity_ps_plugins_dir().ok_or_else(|| "找不到 Affinity Plugins 目录".to_string())?;
    fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
    let dest = dir.join("AffinityBridge.8bf");
    fs::copy(&source, &dest).map_err(|e| format!("安装 .8bf 失败: {e}"))?;
    ensure_ps_allow_unknown()?;
    Ok(ps_bridge_status_json())
}

#[tauri::command]
fn open_ps_plugins_dir() -> Result<String, String> {
    let dir = affinity_ps_plugins_dir().ok_or_else(|| "找不到 Affinity Plugins 目录".to_string())?;
    Command::new("explorer.exe").arg(&dir).spawn().map_err(|e| format!("打开 Plugins 目录失败: {e}"))?;
    Ok(dir.to_string_lossy().to_string())
}

fn read_saved_pos(app: &tauri::AppHandle) -> Option<(i32, i32)> {
    let s = fs::read_to_string(ui_json_path(app)).ok()?;
    let v: UiPos = serde_json::from_str(&s).ok()?;
    Some((v.x, v.y))
}

#[tauri::command]
fn load_ui_position(app: tauri::AppHandle) -> Option<[i32; 2]> {
    read_saved_pos(&app).map(|(x, y)| [x, y])
}

#[tauri::command]
fn save_ui_position(app: tauri::AppHandle, x: i32, y: i32) -> Result<(), String> {
    let s = serde_json::to_string(&UiPos { x, y }).map_err(|e| e.to_string())?;
    let p = ui_json_path(&app);
    fs::write(&p, s).map_err(|e| {
        eprintln!("[cfg] save_ui_position FAIL {}: {}", p.display(), e);
        format!("{}: {}", p.display(), e)
    })
}

// ---------- 全局热键（Ctrl+Alt+P）· 裸 Win32 FFI ----------
mod hotkey {
    use std::sync::atomic::{AtomicBool, Ordering};
    use std::time::Duration;
    use tauri::Emitter;

    static WANT: AtomicBool = AtomicBool::new(false);
    static ENABLED: AtomicBool = AtomicBool::new(false);

    const MOD_ALT: u32 = 0x0001;
    const MOD_CONTROL: u32 = 0x0002;
    const MOD_NOREPEAT: u32 = 0x4000;
    const HOTKEY_ID: i32 = 0x4146;
    const VK_P: u32 = 0x50;
    const WM_HOTKEY: u32 = 0x0312;
    const PM_REMOVE: u32 = 0x0001;

    #[repr(C)]
    struct POINT { x: i32, y: i32 }
    #[repr(C)]
    struct MSG { hwnd: isize, message: u32, w_param: usize, l_param: isize, time: u32, pt: POINT, l_private: u32 }

    extern "system" {
        fn RegisterHotKey(h_wnd: isize, id: i32, fs_modifiers: u32, vk: u32) -> i32;
        fn UnregisterHotKey(h_wnd: isize, id: i32) -> i32;
        fn PeekMessageW(msg: *mut MSG, h_wnd: isize, min: u32, max: u32, remove: u32) -> i32;
    }

    pub fn enabled() -> bool { ENABLED.load(Ordering::SeqCst) }

    /// 给设置页用：刚启动那一瞬线程还没注册完，稍等一下再判，避免界面先显示「关」。
    pub fn state() -> bool {
        if ENABLED.load(Ordering::SeqCst) { return true; }
        if !WANT.load(Ordering::SeqCst) { return false; }
        for _ in 0..15 {
            std::thread::sleep(Duration::from_millis(30));
            if ENABLED.load(Ordering::SeqCst) { return true; }
        }
        ENABLED.load(Ordering::SeqCst)
    }

    pub fn set_enabled(on: bool) -> bool {
        WANT.store(on, Ordering::SeqCst);
        for _ in 0..20 {
            if ENABLED.load(Ordering::SeqCst) == on { return on; }
            std::thread::sleep(Duration::from_millis(30));
        }
        ENABLED.load(Ordering::SeqCst)
    }

    /// 常驻线程：每 120ms 看一次 WANT，需要时注册/注销热键并抽 WM_HOTKEY。
    pub fn start(app: tauri::AppHandle, initial_on: bool) {
        WANT.store(initial_on, Ordering::SeqCst);
        std::thread::spawn(move || {
            let mut registered = false;
            loop {
                let want = WANT.load(Ordering::SeqCst);
                if want && !registered {
                    let ok = unsafe { RegisterHotKey(0, HOTKEY_ID, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_P) } != 0;
                    registered = ok;
                    ENABLED.store(ok, Ordering::SeqCst);
                } else if !want && registered {
                    unsafe { UnregisterHotKey(0, HOTKEY_ID); }
                    registered = false;
                    ENABLED.store(false, Ordering::SeqCst);
                }
                if registered {
                    let mut msg: MSG = unsafe { std::mem::zeroed() };
                    loop {
                        let got = unsafe { PeekMessageW(&mut msg, 0, 0, 0, PM_REMOVE) };
                        if got == 0 { break; }
                        if msg.message == WM_HOTKEY && msg.w_param as i32 == HOTKEY_ID {
                            // 热键＝用户主动要看见它：宿不在前台也先亮出来（焦点交给别人后自动收回）。
                            #[cfg(windows)]
                            crate::request_manual_show(&app);
                            let _ = app.emit("affinity-hotkey", ());
                        }
                    }
                }
                std::thread::sleep(Duration::from_millis(120));
            }
        });
    }
}

// 随 Affinity 启动：由 Photoshop 桥的 .8bf 在 Affinity 启动（LoadLibrary）时读这个文件，
// 内容 = 管理器 exe 的完整路径（UTF-8 纯文本）；有就 CreateProcess 拉起来。
fn autostart_cfg_path() -> Option<PathBuf> {
    affinity_ps_plugins_dir().map(|d| d.join("affinity-autostart.txt"))
}

#[tauri::command]
fn autostart_get() -> bool {
    autostart_cfg_path()
        .and_then(|p| fs::read_to_string(p).ok())
        .map(|s| !s.trim().is_empty())
        .unwrap_or(false)
}

// 注意（2026-12-22 实测）：Affinity **不会**在启动时 LoadLibrary 我们的 .8bf（启动只解析 PE 资源填菜单），
// 所以「写 txt 等 DllMain 拉起」这条机制只在宿主真正加载 DLL 时才生效（首次打开 像素▸滤镜 菜单）。
// 开这个开关时顺手把 .8bf 装到位，并把「允许未知插件」打开，否则 txt 没有任何东西会读。
#[tauri::command]
fn autostart_set(enabled: bool) -> bool {
    let Some(p) = autostart_cfg_path() else { return false; };
    if enabled {
        ensure_ps_bridge_installed();
        let Ok(exe) = std::env::current_exe() else { return false; };
        if let Err(e) = fs::write(&p, exe.to_string_lossy().as_bytes()) {
            eprintln!("[cfg] autostart_set FAIL {}: {}", p.display(), e);
            return false;
        }
        autostart_get()
    } else {
        let _ = fs::remove_file(&p);
        // 关掉时把自己装的 .8bf 也撤掉：这条实验路径已证实在本机不会被加载，留在宿主插件目录里只是垃圾。
        remove_ps_bridge();
        !autostart_get()
    }
}

/// 撤掉「随 Affinity 加载插件启动」时装进宿主 Plugins 目录的 .8bf（没有就什么也不做）。
fn remove_ps_bridge() {
    let Some(dir) = affinity_ps_plugins_dir() else { return };
    let f = dir.join("AffinityBridge.8bf");
    if !f.is_file() { return; }
    match fs::remove_file(&f) {
        Ok(_) => eprintln!("[cfg] autostart: 移除 .8bf {}", f.display()),
        Err(e) => eprintln!("[cfg] autostart: 移除 .8bf FAIL {}: {}", f.display(), e),
    }
}

// —— 随 Windows 登录启动：这是唯一能真正做到「打开软件就有」的一环 ——
// 登录时经 HKCU\...\Run 把管理器带起来；它平时无窗常驻（球只在 Affinity 前台时才出现），
// Affinity 一开球就在，关掉球就消失。不用 WMI/服务/IFEO：会被杀软判毒（LEON 明确否掉）。
const RUN_KEY: &str = r"Software\Microsoft\Windows\CurrentVersion\Run";
const RUN_NAME: &str = "AffinityPluginManager";

fn login_cmd() -> Option<String> {
    let mut cmd = Command::new("reg.exe");
    cmd.args(["query", &format!(r"HKCU\{}", RUN_KEY), "/v", RUN_NAME]);
    #[cfg(windows)] { use std::os::windows::process::CommandExt; cmd.creation_flags(0x0800_0000); }
    let out = cmd.output().ok()?;
    if !out.status.success() { return None; }
    let text = String::from_utf8_lossy(&out.stdout).to_string();
    text.lines()
        .find(|l| l.contains(RUN_NAME))
        .and_then(|l| l.split("REG_SZ").nth(1))
        .map(|v| v.trim().to_string())
        .filter(|v| !v.is_empty())
}

#[tauri::command]
fn login_get() -> bool { login_cmd().is_some() }

fn login_set_inner(enabled: bool, exe: &std::path::Path) -> bool {
    let key = format!(r"HKCU\{}", RUN_KEY);
    let mut cmd = Command::new("reg.exe");
    if enabled {
        cmd.args(["add", &key, "/v", RUN_NAME, "/t", "REG_SZ", "/d", &exe.to_string_lossy(), "/f"]);
    } else {
        cmd.args(["delete", &key, "/v", RUN_NAME, "/f"]);
    }
    #[cfg(windows)] { use std::os::windows::process::CommandExt; cmd.creation_flags(0x0800_0000); }
    match cmd.output() {
        Ok(o) => { if !o.status.success() { eprintln!("[cfg] login_set {}: {}", enabled, String::from_utf8_lossy(&o.stderr).trim()); } }
        Err(e) => eprintln!("[cfg] login_set spawn FAIL: {}", e),
    }
    login_get() == enabled
}

#[tauri::command]
fn login_set(enabled: bool) -> bool {
    let Ok(exe) = std::env::current_exe() else { return login_get(); };
    login_set_inner(enabled, &exe)
}

// —— 随 Affinity 启动 ——
// 试过并当面否证掉的两条路：
//  1) .8bf 的 DllMain：Affinity 启动时不 LoadLibrary 第三方 .8bf（2026-12-23 三次实测，log 从未出现）；
//  2) 每用户 IFEO 的 Debugger（HKCU\…\Image File Execution Options\<exe>）：本机 Win11 不认 ——
//     拿临时复制的探针 exe 设同样的 Debugger 再启动，探针照常自己跑、管理器没被叫起来（2026-12-23 实测）。
//     要让 IFEO 生效得写 HKLM，那就是管理员权限，不在「免管理员」的交付前提里。
// 所以改成接管「用户点开 Affinity 的那几个入口」：把开始菜单 / 桌面 / 任务栏固定里的 Affinity
// 快捷方式目标改成「本 exe --launch-host <原目标>」，点它＝先起管理器，再由管理器把宿主拉起来。
// 纯用户级、可逆：原 .lnk 备份成 *.affplugin-bak，关掉开关或卸载时原样还原。
// 覆盖不到：直接双击 Affinity.exe 本身、以及双击 .afphoto（那条走文件关联）—— 这两条会绕过。
const LAUNCH_ARG: &str = "--launch-host";

fn ps_run(script: &str) -> Option<String> {
    let mut c = Command::new("powershell.exe");
    c.args(["-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script]);
    #[cfg(windows)] { use std::os::windows::process::CommandExt; c.creation_flags(0x0800_0000); }
    let out = c.output().ok()?;
    let stdout = String::from_utf8_lossy(&out.stdout).to_string();
    if !out.status.success() {
        eprintln!("[shortcut] ps FAIL: {}", String::from_utf8_lossy(&out.stderr).trim());
        return None;
    }
    Some(stdout)
}

fn shortcut_marker() -> PathBuf {
    match std::env::var("APPDATA") {
        Ok(a) => PathBuf::from(a).join("com.leon.affinity-plugin-manager").join("shortcuts.txt"),
        Err(_) => std::env::temp_dir().join("affinity-plugin-shortcuts.txt"),
    }
}

fn shortcut_on() -> bool {
    fs::read_to_string(shortcut_marker()).map(|s| !s.trim().is_empty()).unwrap_or(false)
}

/// 把四个位置里「目标是 Affinity.exe」的 .lnk 全改成指向本 exe 的 --launch-host 模式。
/// 已经是启动器的重复跑也不会套娃（TargetPath 相等就跳过）；原文件只备份一次。
fn shortcut_install() -> bool {
    let Ok(exe) = std::env::current_exe() else { return false };
    let marker = shortcut_marker();
    if let Some(p) = marker.parent() { let _ = fs::create_dir_all(p); }
    let mgr = exe.to_string_lossy().replace('\'', "''");
    let mk = marker.to_string_lossy().replace('\'', "''");
    let script = format!(
        r#"$ErrorActionPreference = 'SilentlyContinue'
$mgr = '{mgr}'
$mk  = '{mk}'
$dirs = @("$env:APPDATA\Microsoft\Windows\Start Menu\Programs", "$env:ProgramData\Microsoft\Windows\Start Menu\Programs", "$env:USERPROFILE\Desktop", "$env:PUBLIC\Desktop", "$env:ProgramData\Desktop", "$env:APPDATA\Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar")
# 桌面整理工具会把真实图标搬进自己的存储再画出来（本机 Pogget：<盘>\.pogget\user_storage\u_*\。pogget_mapping\links\*.lnk）。
# 用户点的是那份副本，不接管它 = 点图标绕过 relay。
foreach ($drv in @(Get-PSDrive -PSProvider FileSystem | ForEach-Object {{ $_.Root }})) {{
  $pp = Join-Path $drv '.pogget'
  if (Test-Path -LiteralPath $pp) {{
    foreach ($ld in @(Get-ChildItem -LiteralPath $pp -Directory -Recurse -Filter 'links' -ErrorAction SilentlyContinue)) {{
      if ($ld.FullName -like '*\.pogget_mapping\links') {{ $dirs += $ld.FullName }}
    }}
  }}
}}
$ws = New-Object -ComObject WScript.Shell
$done = New-Object System.Collections.ArrayList
$stale = New-Object System.Collections.ArrayList
foreach ($d in $dirs) {{
  if (-not (Test-Path -LiteralPath $d)) {{ continue }}
  # -Force：桌面图标被设成隐藏后（备份属性串带来的）不带 -Force 就再也扫不到它了。
  foreach ($f in @(Get-ChildItem -LiteralPath $d -Filter *.lnk -Recurse -File -Force)) {{
    $lnk = $f.FullName
    $bak = $lnk + '.affplugin-bak'
    # 先把自己上次改过的还原，再按原始目标重新接管（可重复执行、修得了改错的参数）
    if (Test-Path -LiteralPath $bak) {{
      Copy-Item -LiteralPath $bak -Destination $lnk -Force
      # Copy-Item 会把备份的 Hidden 属性一起带过来，还原时必须摘掉，否则快捷方式从桌面消失。
      $li = Get-Item -LiteralPath $lnk -Force
      if (($li.Attributes -band [IO.FileAttributes]::Hidden) -ne 0) {{ $li.Attributes = [IO.FileAttributes]::Archive }}
    }}
    $sc = $ws.CreateShortcut($lnk)
    $t = $sc.TargetPath
    if (-not $t) {{ continue }}
    if ($t -ieq $mgr) {{ [void]$done.Add($lnk); continue }}
    if ([IO.Path]::GetFileName($t) -ine 'Affinity.exe') {{ continue }}
    # 目标文件已经不存在的坏快捷方式（用户搬过安装目录留下的）不接管：
    # 接管了只会让点它的人先起管理器、然后宿主启动失败，反而更迷惑。记一行留档，让人看到。
    if (-not (Test-Path -LiteralPath $t)) {{ [void]$stale.Add('#' + $lnk + ' -> ' + $t); continue }}
    $bak = $lnk + '.affplugin-bak'
    if (-not (Test-Path -LiteralPath $bak)) {{ Copy-Item -LiteralPath $lnk -Destination $bak -Force }}
    # 备份留在原地（还原要靠它），但设成隐藏：桌面上不该多出一个 .affplugin-bak 文件。
    $fi = Get-Item -LiteralPath $bak -Force
    if (($fi.Attributes -band [IO.FileAttributes]::Hidden) -eq 0) {{ $fi.Attributes = $fi.Attributes -bor [IO.FileAttributes]::Hidden }}
    $oldArgs = $sc.Arguments
    $sc.TargetPath = $mgr
    $argLine = '{arg} ' + [char]34 + $t + [char]34
    if ($oldArgs) {{ $argLine = $argLine + ' ' + $oldArgs }}
    $sc.Arguments = $argLine
    $sc.WorkingDirectory = [IO.Path]::GetDirectoryName($t)
    $sc.IconLocation = $t + ',0'
    $sc.Save()
    [void]$done.Add($lnk)
  }}
}}
# 统一收尾：被接管的快捷方式必须是可见的（WScript.Shell 的 Save 会保留隐藏位）。
foreach ($x in $done) {{
  $fi3 = Get-Item -LiteralPath $x -Force
  if (($fi3.Attributes -band [IO.FileAttributes]::Hidden) -ne 0) {{ $fi3.Attributes = [IO.FileAttributes]::Archive }}
}}
@($done) + @($stale) | Set-Content -LiteralPath $mk -Encoding UTF8
# 额外生成一个「启动器」快捷方式：给 dock（本机 Nexus）/ 任务栏 / 开始菜单用。
# dock 记的是 exe 路径，绕过 .lnk 接管，所以把它拖进 dock 才能让「点图标」也走 relay。
$launcher = Join-Path (Split-Path $mgr) 'Affinity 插件启动器.lnk'
$host0 = $null
foreach ($x in $done) {{
  $s2 = $ws.CreateShortcut($x)
  if ($s2.Arguments -match '--launch-host\s+"([^"]+)"') {{ $host0 = $matches[1]; break }}
}}
if ($host0 -and (Test-Path -LiteralPath $host0)) {{
  $ls = $ws.CreateShortcut($launcher)
  $ls.TargetPath = $mgr
  $ls.Arguments = '{arg} ' + [char]34 + $host0 + [char]34
  $ls.WorkingDirectory = [IO.Path]::GetDirectoryName($host0)
  $ls.IconLocation = $host0 + ',0'
  $ls.Save()
  Write-Output ('launcher:' + $launcher)
}}
Write-Output ('ok:' + $done.Count + ' stale:' + $stale.Count)
"#,
        mgr = mgr, mk = mk, arg = LAUNCH_ARG
    );
    if let Some(o) = ps_run(&script) { eprintln!("[shortcut] install {}", o.trim()); }
    shortcut_on()
}

fn shortcut_remove() -> bool {
    let marker = shortcut_marker();
    let mk = marker.to_string_lossy().replace('\'', "''");
    let script = format!(
        r#"$ErrorActionPreference = 'SilentlyContinue'
$mk = '{mk}'
if (Test-Path -LiteralPath $mk) {{
  foreach ($lnk in @(Get-Content -LiteralPath $mk)) {{
    $lnk = "$lnk".Trim()
    if (-not $lnk) {{ continue }}
    if ($lnk.StartsWith('#')) {{ continue }}
    $bak = $lnk + '.affplugin-bak'
    if (Test-Path -LiteralPath $bak) {{
      Copy-Item -LiteralPath $bak -Destination $lnk -Force
      Remove-Item -LiteralPath $bak -Force
    }}
  }}
}}
Write-Output 'done'
"#,
        mk = mk
    );
    let _ = ps_run(&script);
    // 启动器是我们自己建的（不是用户的快捷方式），直接删。
    if let Ok(a) = std::env::var("LOCALAPPDATA") {
        let l = PathBuf::from(a).join("AffinityPlugin").join("Affinity 插件启动器.lnk");
        let _ = fs::remove_file(&l);
    }
    let _ = fs::remove_file(&marker);
    !shortcut_on()
}

#[tauri::command]
fn hosthook_get() -> bool { shortcut_on() }

#[tauri::command]
fn hosthook_set(enabled: bool) -> bool {
    if enabled { shortcut_install() } else { shortcut_remove() }
}

/// 被快捷方式叫起来时（argv: --launch-host <Affinity.exe> <args…>）：先把宿主拉起来，
/// 然后什么都不特殊，继续按普通启动走（球/面板/后端）。
fn launch_log(line: &str) {
    let dir = match std::env::var("APPDATA") {
        Ok(a) => PathBuf::from(a).join("com.leon.affinity-plugin-manager"),
        Err(_) => return,
    };
    let _ = fs::create_dir_all(&dir);
    let p = dir.join("launch.log");
    let stamp = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    if let Ok(mut f) = fs::OpenOptions::new().create(true).append(true).open(&p) {
        use std::io::Write;
        let _ = writeln!(f, "{} {}", stamp, line);
    }
}

fn relay_host_launch() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    launch_log(&format!("relay start argv={:?}", args));
    let Some(i) = args.iter().position(|a| a == LAUNCH_ARG) else { return };
    let rest: Vec<String> = args.iter().skip(i + 1).cloned().collect();
    let Some(host) = rest.first().cloned() else {
        eprintln!("[shortcut] --launch-host 后面没有宿主路径，按普通启动继续");
        return;
    };
    let mut c = Command::new(&host);
    if let Some(dir) = Path::new(&host).parent() { c.current_dir(dir); }
    if rest.len() > 1 { c.args(rest.iter().skip(1)); }
    #[cfg(windows)] { use std::os::windows::process::CommandExt; c.creation_flags(0x0800_0000); }
    match c.spawn() {
        Ok(ch) => {
            eprintln!("[shortcut] 已拉起宿主 {} pid={}", host, ch.id());
            launch_log(&format!("spawn host ok {} pid={}", host, ch.id()));
        }
        Err(e) => {
            eprintln!("[shortcut] 拉起宿主 FAIL {}: {}", host, e);
            launch_log(&format!("spawn host FAIL {}: {}", host, e));
        }
    }
}

/// 管理器现在跑在哪：是否已经在 %LOCALAPPDATA%\AffinityPlugin 里（设置页据此只显示状态，不再解释）。
#[tauri::command]
fn install_state() -> serde_json::Value {
    let cur = std::env::current_exe().ok();
    let dst = std::env::var("LOCALAPPDATA").ok().map(|b| PathBuf::from(b).join("AffinityPlugin").join("affinity-plugin-manager.exe"));
    let installed = match (&cur, &dst) {
        (Some(c), Some(d)) => c.as_path() == d.as_path(),
        _ => false,
    };
    serde_json::json!({
        "installed": installed,
        "path": cur.map(|p| p.to_string_lossy().to_string()).unwrap_or_default(),
        "target": dst.map(|p| p.to_string_lossy().to_string()).unwrap_or_default(),
    })
}

/// 把管理器装到 %LOCALAPPDATA%\AffinityPlugin\ 并从那里重启自己。
/// 为什么需要：工作区在 D:\ 且带 Low 完整性标签，从这里起的管理器写不了 %APPDATA% 配置、
/// 也看不见 Medium 的 Affinity 窗口（实测 level=0x1000）；装到普通目录就没有这层限制。
#[tauri::command]
fn install_self(app: tauri::AppHandle) -> Result<String, String> {
    let cur = std::env::current_exe().map_err(|e| e.to_string())?;
    let base = std::env::var("LOCALAPPDATA").map_err(|_| "LOCALAPPDATA 缺失".to_string())?;
    let dir = PathBuf::from(base).join("AffinityPlugin");
    fs::create_dir_all(&dir).map_err(|e| format!("{}: {}", dir.display(), e))?;
    let dst = dir.join("affinity-plugin-manager.exe");
    let root = find_plugin_root();
    if let Some(r) = &root {
        if let Some(p) = plugin_root_pin_path() {
            if let Some(par) = p.parent() { let _ = fs::create_dir_all(par); }
            if let Err(e) = fs::write(&p, r.to_string_lossy().as_bytes()) {
                eprintln!("[cfg] install_self: 写 plugin-root FAIL {}: {}", p.display(), e);
            }
        }
    }
    if cur != dst {
        fs::copy(&cur, &dst).map_err(|e| format!("复制到 {} 失败（目标可能正在运行，先关掉它再装）: {}", dst.display(), e))?;
    }
    let mut c = Command::new(&dst);
    if let Some(r) = &root { c.current_dir(r); }
    #[cfg(windows)] { use std::os::windows::process::CommandExt; c.creation_flags(0x0800_0000); }
    c.spawn().map_err(|e| format!("启动 {}: {}", dst.display(), e))?;
    // 「随登录常驻」已被 LEON 否掉（要随软件启停、不准随电脑开机自启）：清掉旧登录项，
    // 改挂「随 Affinity 启动」钩子，钩子指的就是刚装好的这份 exe。
    let _ = login_set_inner(false, &dst);
    if !shortcut_install() {
        eprintln!("[cfg] install_self: 接管快捷方式失败（设置页可手动开）");
    }
    eprintln!("[cfg] install_self: 装到 {} 并已挂「随 Affinity 启动」", dst.display());
    if cur != dst {
        let app2 = app.clone();
        std::thread::spawn(move || {
            std::thread::sleep(Duration::from_millis(700));
            app2.exit(0);
        });
    }
    Ok(dst.to_string_lossy().to_string())
}

/// 把 ps-filter/build/AffinityBridge.8bf 复制到 Affinity 的 Plugins 目录（缺了才复制），
/// 并尽力打开「允许使用未知插件」。失败只记日志，不阻断开关。
fn ensure_ps_bridge_installed() {
    let Some(dir) = affinity_ps_plugins_dir() else {
        eprintln!("[cfg] autostart: Affinity Plugins 目录未找到");
        return;
    };
    let _ = fs::create_dir_all(&dir);
    let dst = dir.join("AffinityBridge.8bf");
    if !dst.is_file() {
        match ps_bridge_source_path() {
            Some(src) => match fs::copy(&src, &dst) {
                Ok(n) => eprintln!("[cfg] autostart: 装入 .8bf {} ({} B)", dst.display(), n),
                Err(e) => eprintln!("[cfg] autostart: 复制 .8bf FAIL {}: {}", dst.display(), e),
            },
            None => eprintln!("[cfg] autostart: 找不到源 .8bf (ps-filter/build)"),
        }
    }
    match ensure_ps_allow_unknown() {
        Ok(_) => {}
        Err(e) => eprintln!("[cfg] autostart: 允许未知插件 未生效: {}", e),
    }
}

// 随宿主退出：Affinity 一关，管理器跟着退（LEON 红线「打开软件就是开启插件，关闭软件也是关闭插件」）。
// 默认开，设置页可关；只有「本次运行里真的见过宿主窗口」之后才会计时，
// 所以单开管理器调参数（宿主从未出现）不会被这条逻辑杀掉。
// 判据＝Affinity.exe 进程列表清空 + 0.3s 防抖（原来是窗口消失等 8s，太慢，LEON 要求缩短）。
static AUTO_EXIT: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(true);

fn autoexit_cfg_path(app: &tauri::AppHandle) -> PathBuf {
    match app.path().app_config_dir() {
        Ok(dir) => { let _ = fs::create_dir_all(&dir); dir.join("auto-exit.txt") }
        Err(_) => std::env::temp_dir().join("affinity-plugin-manager-auto-exit.txt"),
    }
}

pub fn autoexit_on() -> bool { AUTO_EXIT.load(std::sync::atomic::Ordering::SeqCst) }

#[tauri::command]
fn autoexit_get() -> bool { autoexit_on() }

#[tauri::command]
fn autoexit_set(app: tauri::AppHandle, enabled: bool) -> bool {
    AUTO_EXIT.store(enabled, std::sync::atomic::Ordering::SeqCst);
    let p = autoexit_cfg_path(&app);
    if let Err(e) = fs::write(&p, if enabled { "1" } else { "0" }) {
        // 写不进去不能装作成功：设置页的状态会骗人（下次启动又回默认）。
        eprintln!("[cfg] autoexit_set FAIL {}: {}", p.display(), e);
    }
    autoexit_on()
}


#[tauri::command]
fn hotkey_state() -> bool { hotkey::state() }

fn hotkey_cfg_path(app: &tauri::AppHandle) -> PathBuf {
    match app.path().app_config_dir() {
        Ok(dir) => { let _ = fs::create_dir_all(&dir); dir.join("hotkey.txt") }
        Err(_) => std::env::temp_dir().join("affinity-plugin-manager-hotkey.txt"),
    }
}

#[tauri::command]
fn hotkey_set(app: tauri::AppHandle, enabled: bool) -> bool {
    let ok = hotkey::set_enabled(enabled);
    let p = hotkey_cfg_path(&app);
    if let Err(e) = fs::write(&p, if enabled { "1" } else { "0" }) {
        eprintln!("[cfg] hotkey_set FAIL {}: {}", p.display(), e);
    }
    ok
}

fn hint_payload() -> serde_json::Value {
    let (ctx, items) = hint::get();
    serde_json::json!({ "ctx": ctx, "items": items })
}

/// 面板（以及收起态）把「现在能按什么键」推给提示条窗口。
#[tauri::command]
fn hint_set(app: tauri::AppHandle, ctx: String, items: Vec<String>) {
    hint::set(ctx, items);
    if let Some(w) = app.get_webview_window("hint") {
        let _ = w.emit("hint-changed", hint_payload());
    }
}

#[tauri::command]
fn hint_get() -> serde_json::Value { hint_payload() }

#[tauri::command]
fn daemon_status() -> serde_json::Value {
    if let Some((port, _, _)) = probe_health() {
        if let Some(body) = http_get(port, "/v1/daemon/state") {
            if let Ok(v) = serde_json::from_str::<serde_json::Value>(&body) { return v; }
        }
    }
    serde_json::json!({ "ok": false, "alive": false })
}

#[tauri::command]
fn hint_width_set(w: u32) {
    hint::set_width(w);
}

#[tauri::command]
async fn daemon_connect() -> Result<serde_json::Value, String> {
    tauri::async_runtime::spawn_blocking(daemon_connect_blocking)
        .await
        .map_err(|e| format!("一键连接任务失败: {e}"))?
}

// ascii.studio 等独立生成器：向 Affinity 常驻脚本邮箱投递一条指令并等回执。
#[tauri::command]
async fn daemon_send(cmd: String, args: serde_json::Value) -> Result<serde_json::Value, String> {
    tauri::async_runtime::spawn_blocking(move || daemon_send_blocking(&cmd, &args))
        .await
        .map_err(|e| format!("脚本任务失败: {e}"))?
}

fn daemon_send_blocking(cmd: &str, args: &serde_json::Value) -> Result<serde_json::Value, String> {
    let port = probe_health().map(|x| x.0).unwrap_or(8800);
    let body = serde_json::json!({ "cmd": cmd, "args": args }).to_string();
    let (code, resp) = http_post_json_to(port, "/v1/daemon/send", &body, Duration::from_secs(5))
        .ok_or_else(|| "找不到后端服务，先启动管理器".to_string())?;
    if code != 200 { return Err(format!("投递失败 {code}: {resp}")); }
    let v: serde_json::Value = serde_json::from_str(&resp).map_err(|e| e.to_string())?;
    let id = v.get("id").and_then(|x| x.as_i64()).unwrap_or(0);
    let t0 = std::time::Instant::now();
    while t0.elapsed() < Duration::from_secs(45) {
        if let Some((200, st_body)) = http_get_full(port, "/v1/daemon/state") {
            if let Ok(st) = serde_json::from_str::<serde_json::Value>(&st_body) {
                if let Some(it) = st.get("items").and_then(|x| x.as_array())
                    .and_then(|a| a.iter().find(|i| i.get("id").and_then(|n| n.as_i64()) == Some(id))) {
                    if it.get("state").and_then(|s| s.as_str()) == Some("done") {
                        return Ok(it.clone());
                    }
                }
            }
        }
        std::thread::sleep(Duration::from_millis(400));
    }
    Ok(serde_json::json!({ "ok": false, "id": id, "note": "等待 Affinity 回执超时（请确认脚本库已运行 affinity-daemon.js）" }))
}

// ascii.studio 预览：读 Affinity 选区像素并回传 PNG data URL，不修改文档。
#[tauri::command]
async fn ascii_preview(params: serde_json::Value) -> Result<serde_json::Value, String> {
    tauri::async_runtime::spawn_blocking(move || {
        let port = probe_health().map(|x| x.0).unwrap_or(8800);
        let body = serde_json::json!({ "params": params }).to_string();
        let (code, resp) = http_post_json_to(port, "/v1/ascii/preview", &body, Duration::from_secs(60))
            .ok_or_else(|| "找不到后端服务".to_string())?;
        let v: serde_json::Value = serde_json::from_str(&resp)
            .map_err(|e| format!("预览解析失败 {code}: {e}"))?;
        if code != 200 {
            let msg = v.get("hint").or_else(|| v.get("error")).and_then(|x| x.as_str()).unwrap_or("预览失败");
            return Ok(serde_json::json!({"ok": false, "error": msg}));
        }
        Ok(v)
    })
    .await
    .map_err(|e| format!("预览任务失败: {e}"))?
}

fn daemon_connect_blocking() -> Result<serde_json::Value, String> {
    let root = find_plugin_root().ok_or_else(|| "找不到 affinity-plugin 根".to_string())?;
    let script = root.join("scripts").join("uia_auto_connect.ps1");
    if !script.is_file() { return Err("找不到 scripts/uia_auto_connect.ps1".to_string()); }
    let port = probe_health().map(|x| x.0).unwrap_or(8800);
    let mut cmd = Command::new("powershell.exe");
    cmd.arg("-NoProfile").arg("-ExecutionPolicy").arg("Bypass").arg("-File").arg(&script)
        .arg("-Port").arg(port.to_string()).arg("-TimeoutSec").arg("30");
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000);
    }
    let out = cmd.output().map_err(|e| format!("运行一键连接脚本失败: {e}"))?;
    let stdout = String::from_utf8_lossy(&out.stdout).to_string();
    let stderr = String::from_utf8_lossy(&out.stderr).to_string();
    if let Some(line) = stdout.lines().map(|l| l.trim()).filter(|l| l.starts_with('{')).last() {
        if let Ok(v) = serde_json::from_str::<serde_json::Value>(line) { return Ok(v); }
    }
    Err(format!("一键连接脚本无结果: {}{}", stdout.trim(), stderr.trim()))
}

/// 文档视图右下内角（两根滚动条的交界点）：后端用 UI Automation 取，这里只轮询缓存。
/// 为什么不在 Rust 里读 UIA：从 Tauri 进程读 Affinity 的 UIA 树只拿到 1 个节点（Control/RawView 都一样），
/// python 进程里正常，所以几何交给 server/core/ui_geometry.py，经 /v1/ui/scrollcorner 取。
#[cfg(windows)]
mod corner_probe {
    use std::path::PathBuf;
    use std::sync::{Condvar, Mutex};
    use std::time::Duration;

    static CORNER: Mutex<Option<(i32, i32)>> = Mutex::new(None);
    /// 交界点相对宿主右下角的偏移表：(宿主宽, 宿主高, dx, dy)，dx/dy 为负数。
    /// 按宿主尺寸分别记（最大化/还原/测试替身窗口各不相同），宿主只是移动时球零延迟跟上，不必等 UIA（~800ms）。
    static OFFSET: Mutex<Vec<(i32, i32, i32, i32)>> = Mutex::new(Vec::new());
    static LAST: Mutex<String> = Mutex::new(String::new());
    static WAIT: Mutex<bool> = Mutex::new(false);
    static CV: Condvar = Condvar::new();

    fn save_path() -> Option<PathBuf> {
        Some(crate::find_plugin_root()?.join("plugin").join("config").join("anchor_corner.json"))
    }

    fn read_saved() -> Vec<(i32, i32, i32, i32)> {
        let Some(p) = save_path() else { return Vec::new() };
        let Ok(s) = std::fs::read_to_string(p) else { return Vec::new() };
        let Ok(v) = serde_json::from_str::<serde_json::Value>(&s) else { return Vec::new() };
        let mut out = Vec::new();
        if let Some(arr) = v.get("entries").and_then(|x| x.as_array()) {
            for it in arr {
                let g = |k: &str| it.get(k).and_then(|x| x.as_i64()).map(|n| n as i32);
                if let (Some(w), Some(h), Some(dx), Some(dy)) = (g("w"), g("h"), g("dx"), g("dy")) {
                    out.push((w, h, dx, dy));
                }
            }
        }
        out
    }

    fn write_saved(list: &[(i32, i32, i32, i32)]) {
        let Some(p) = save_path() else { return };
        let entries: Vec<serde_json::Value> = list.iter()
            .map(|(w, h, dx, dy)| serde_json::json!({ "w": w, "h": h, "dx": dx, "dy": dy }))
            .collect();
        let body = serde_json::json!({ "entries": entries }).to_string();
        let _ = std::fs::write(p, body);
    }

    /// 把一次新算出的偏移并进表里：同尺寸替换，最多留 6 条。
    fn upsert(off: (i32, i32, i32, i32)) -> bool {
        let mut g = OFFSET.lock().unwrap();
        if let Some(slot) = g.iter_mut().find(|e| (e.0 - off.0).abs() <= 1 && (e.1 - off.1).abs() <= 1) {
            if *slot == off { return false; }
            *slot = off;
        } else {
            g.push(off);
            if g.len() > 6 { g.remove(0); }
        }
        let snapshot = g.clone();
        drop(g);
        write_saved(&snapshot);
        true
    }

    /// 交界点屏幕坐标（物理像素）；拿不到返回 None。
    pub fn corner() -> Option<(i32, i32)> { *CORNER.lock().unwrap() }

    /// 给当前宿主矩形用的交界点：记过相对偏移就直接算（宿主移动零延迟跟随），没有才用上次的绝对值。
    pub fn corner_for(al: i32, at: i32, aw: i32, ah: i32) -> Option<(i32, i32)> {
        let g = OFFSET.lock().unwrap();
        // 同尺寸精确命中优先；没有就挑最接近的尺寸当估算（探针随后会纠正）。
        let best = g.iter()
            .min_by_key(|e| (e.0 - aw).abs() as i64 + (e.1 - ah).abs() as i64)
            .copied();
        drop(g);
        let pick = match best {
            Some((_w, _h, dx, dy)) => Some((al + aw + dx, at + ah + dy)),
            None => corner(),
        };
        // 宿主最小化时后端会把整棵树算到 -32000 附近，这类值一律不认。
        match pick {
            Some((x, y)) if x > al && x < al + aw && y > at && y < at + ah => Some((x, y)),
            _ => None,
        }
    }

    /// 请求立刻重算（宿主尺寸变化时由锚定线程调用）。
    pub fn refresh() {
        let mut g = WAIT.lock().unwrap();
        *g = true;
        drop(g);
        CV.notify_all();
    }

    fn nap(ms: u64) -> bool {
        let mut g = WAIT.lock().unwrap();
        if !*g {
            let (gg, _) = CV.wait_timeout(g, Duration::from_millis(ms)).unwrap();
            g = gg;
        }
        let woke = *g;
        *g = false;
        woke
    }

    fn fetch() -> (Option<(i32, i32)>, String) {
        let port = match crate::probe_health() {
            Some((p, _, _)) => p,
            None => return (None, "corner no-backend".to_string()),
        };
        let body = match crate::http_get_full(port, "/v1/ui/scrollcorner") {
            Some((200, b)) => b,
            Some((c, _)) => return (None, format!("corner http {c}")),
            None => return (None, "corner http err".to_string()),
        };
        let j: serde_json::Value = match serde_json::from_str(&body) {
            Ok(v) => v,
            Err(e) => return (None, format!("corner json err {e}")),
        };
        if j.get("ok").and_then(|x| x.as_bool()) == Some(true) {
            let x = j.get("x").and_then(|v| v.as_i64()).unwrap_or(0) as i32;
            let y = j.get("y").and_then(|v| v.as_i64()).unwrap_or(0) as i32;
            let ms = j.get("ms").and_then(|v| v.as_i64()).unwrap_or(-1);
            (Some((x, y)), format!("corner={x},{y} ms={ms}"))
        } else {
            let err = j.get("err").and_then(|v| v.as_str()).unwrap_or("?").to_string();
            (None, format!("corner none: {err}"))
        }
    }

    /// 后台线程：1.2s 一次兜底；宿主尺寸变化时立刻重算（先等 250ms 静止，避免拖边框时每帧都去算）。
    pub fn start() {
        let saved = read_saved();
        if !saved.is_empty() {
            // 上次记下的偏移：启动第一帧就能落在正确位置，不用先等一次 800ms 的 UIA 计算。
            crate::win_anchor::log(&format!("OFFSET saved={:?}", saved));
            *OFFSET.lock().unwrap() = saved;
        }
        std::thread::spawn(move || loop {
            if nap(1200) {
                // 被请求刷新：等拖动/缩放停下来（250ms 内没新请求）再算。
                while nap(250) {}
                std::thread::sleep(Duration::from_millis(60));
            }
            // 宿主最小化期间不去问 UIA：最小化窗口的矩形是 -32000 附近的占位值，
            // 算出来的交界点必然是垃圾，而一次 UIA 遍历要 300ms 以上（实测最小化时探针仍在空转）。
            // 直接清掉缓存的交界点，等还原后下一轮重算。
            {
                let host = crate::win_events::HOST.load(std::sync::atomic::Ordering::Relaxed);
                // 根本没有宿主窗口时也别问：一次 UIA 走树实测 ~500ms，这段纯属白烧 CPU
                // （会话里没有 Affinity 时探针曾每 1.2s 空转一次，后端被它拖到持续吃 CPU）。
                if host == 0 {
                    if let Ok(mut g) = CORNER.lock() { *g = None; }
                    if let Ok(mut last) = LAST.lock() { *last = "corner skipped: no host".to_string(); }
                    std::thread::sleep(Duration::from_millis(400));
                    continue;
                }
                if crate::win_anchor::minimized(host) {
                    if let Ok(mut g) = CORNER.lock() { *g = None; }
                    if let Ok(mut last) = LAST.lock() { *last = "corner skipped: host minimized".to_string(); }
                    std::thread::sleep(Duration::from_millis(400));
                    continue;
                }
            }
            let (mut next, mut note) = fetch();
            // 结果必须落在宿主窗口里才算数：最小化/过渡动画期间后端会把树算到 -32000 附近，
            // 这种「屏幕外」的交界点一旦进了缓存，球就会被摆到看不见的地方。
            if let Some((x, y)) = next {
                match crate::win_anchor::find_affinity() {
                    Some(a) => {
                        let (al, at, aw, ah) = crate::win_anchor::window_rect(a);
                        if !(x > al && x < al + aw && y > at && y < at + ah) {
                            note = format!("corner rejected {x},{y} outside host");
                            next = None;
                        }
                    }
                    None => { note = format!("corner rejected {x},{y} no host"); next = None; }
                }
            }
            {
                let mut last = LAST.lock().unwrap();
                if *last != note {
                    crate::win_anchor::log(&note);
                    *last = note.clone();
                }
            }
            if let Ok(mut g) = CORNER.lock() { *g = next; }
            if let Some((x, y)) = next {
                if crate::win_anchor::default_target() {
                    if let Some(a) = crate::win_anchor::find_affinity() {
                        let (al, at, aw, ah) = crate::win_anchor::window_rect(a);
                        let off = (aw, ah, x - (al + aw), y - (at + ah));
                        // 只在交界点确实落在宿主窗口里时才记账（最小化/异常几何一律丢弃）。
                        if x > al && x < al + aw && y > at && y < at + ah && upsert(off) {
                            crate::win_anchor::log(&format!("OFFSET new={:?}", off));
                        }
                    }
                }
            }
        });
    }
}

fn main() {
    // 被快捷方式叫起来时（--launch-host <Affinity.exe> …）：先把宿主拉起来，再照常当管理器。
    relay_host_launch();
    // 安装器 / 卸载器用这两个开关做「接管 / 还原快捷方式」，做完就退出，不起 UI。
    let argv: Vec<String> = std::env::args().collect();
    if argv.iter().any(|a| a == "--install-shortcuts") {
        let ok = shortcut_install();
        eprintln!("[shortcut] --install-shortcuts ok={}", ok);
        return;
    }
    if argv.iter().any(|a| a == "--remove-shortcuts") {
        let ok = shortcut_remove();
        eprintln!("[shortcut] --remove-shortcuts ok={}", ok);
        return;
    }
    // 运维/自测：不起 UI，只做一次「接管已有后端 → 按退出路径收掉它」。
    // 用来验证 §22.10 的孤儿后端回收（受限沙箱里起 WebView2 会报 0x8000FFFF，跑不完整体验）。
    if argv.iter().any(|a| a == "--reap-orphan") {
        let st = Backend(Mutex::new(None));
        let before = probe_health();
        let r = spawn_backend(&st);
        stop_backend(&st);
        eprintln!("[reap] before={:?} spawn={:?} after={:?}", before, r, probe_health());
        return;
    }
    // WebView2 用户数据目录固定到安装旁的 .w2（默认的 %LOCALAPPDATA%\com.leon... 目录
    // 在换 tauri 版本后会报 0x800700AA「资源在使用中」，见 2026-12-20 排障记录）
    if std::env::var_os("WEBVIEW2_USER_DATA_FOLDER").is_none() {
        if let Ok(exe) = std::env::current_exe() {
            if let Some(dir) = exe.parent() {
                let w2 = dir.join(".w2");
                let _ = fs::create_dir_all(&w2);
                std::env::set_var("WEBVIEW2_USER_DATA_FOLDER", &w2);
            }
        }
    }
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _argv, _cwd| {
            // 再点一次图标＝用户想看见它：即使宿主不在前台也先亮出来（焦点交给别人后自动收回）。
            #[cfg(windows)]
            request_manual_show(app);
        }))
        .setup(|app| {
            eprintln!("[setup] enter");
            app.manage(Backend(Mutex::new(None)));
            // 设置页关过「随 Affinity 退出」就记住。文件不存在时：装了「随登录启动」就默认常驻
            // （退出后没人能再把它叫起来，常驻才能保证下次开 Affinity 时球还在）。
            match fs::read_to_string(autoexit_cfg_path(app.handle())) {
                Ok(s) => AUTO_EXIT.store(s.trim() != "0", std::sync::atomic::Ordering::SeqCst),
                // 默认跟着宿主退（「随软件启停」的另一半）。以前默认是「装了登录常驻就不退」，
                // 登录常驻被否掉之后这个反向默认也就没意义了。
                Err(_) => AUTO_EXIT.store(true, std::sync::atomic::Ordering::SeqCst),
            }

            if let Some(win) = app.get_webview_window("main") {
                if let Some((x, y)) = read_saved_pos(app.handle()) {
                    let _ = win.set_position(tauri::PhysicalPosition::new(x, y));
                } else if let Ok(Some(mon)) = win.current_monitor() {
                    let s = mon.size();
                    let _ = win.set_position(tauri::PhysicalPosition::new(
                        s.width as i32 - 40 - 24,
                        s.height as i32 - 40 - 80,
                    ));
                }
            }

            eprintln!("[setup] position done");

            // 置顶是“只在宿主前台才显示”的配套：宿主在前台时它浮在宿主上方，
            // 宿主一失焦锚定线程就把它藏起来，所以不会浮到别的应用上。
            if let Some(win) = app.get_webview_window("main") {
                let _ = win.set_always_on_top(true);
                #[cfg(windows)]
                if let Ok(h) = win.hwnd() {
                    win_anchor::make_popup(h.0 as isize);
                    let _ = win.set_size(tauri::LogicalSize::new(40.0, 40.0));
                }
                // 先藏起来：锚定线程算出“贴着宿主右下角”的位置再亮，避免启动瞬间在旧位置闪一下。
                let _ = win.hide();
            }
            #[cfg(windows)]
            {
                // 事件钩子先装上，再开锚定线程：谁先唤醒都不丢。
                win_events::start();
                toolwatch::start(app.handle().clone());
                toolwatch::start_sampler();
                spawn_win_anchor(app.handle().clone());
            }
            corner_probe::start();
            eprintln!("[setup] anchor started");

            let show_item = MenuItem::with_id(app, "show", "打开面板", true, None::<&str>)?;
            let quit_item = MenuItem::with_id(app, "quit", "退出", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&show_item, &quit_item])?;
            eprintln!("[setup] menu done");
            if let Some(icon) = app.default_window_icon().cloned() {
                let _ = TrayIconBuilder::with_id("tray")
                    .icon(icon)
                    .tooltip("Affinity 插件")
                    .menu(&menu)
                    .show_menu_on_left_click(false)
                    .on_menu_event(|app, event| match event.id.as_ref() {
                        "show" => {
                            #[cfg(windows)]
                            request_manual_show(app);
                        }
                        "quit" => { let st = app.state::<Backend>(); stop_backend(&st); app.exit(0); }
                        _ => {}
                    })
                    .build(app);
            }

            eprintln!("[setup] tray done");
            // 默认开（用户要的是打开软件就能看到快捷键提示）；设置页可关，状态写配置文件，重启记住。
            let hk_on = fs::read_to_string(hotkey_cfg_path(app.handle())).map(|s| s.trim() != "0").unwrap_or(true);
            hotkey::start(app.handle().clone(), hk_on);
            let st = app.state::<Backend>();
            let r = spawn_backend(&st);
            eprintln!("[setup] spawn result: {:?}", r);
            win_anchor::log(&format!("BACKEND spawn: {:?}", r));
            start_backend_watchdog(app.handle().clone());
            eprintln!("[setup] watchdog done");
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            backend_status, start_backend, stop_backend_cmd, get_plugins, set_plugin_enabled, open_plugin_dir,
            install_plugin_zip, install_plugin_pack, uninstall_plugin, get_fx_catalogue, get_presets, preset_thumb, preset_save, preset_delete, get_models_meta, run_file_op, open_out_dir,
            affinity_status, affinity_apply, affinity_preview, affinity_chain_remove,
            native_filters, native_apply, native_set, native_detect, native_remove, native_undo,
            read_file_bytes, native_bridge_status, install_native_bridge, open_scripts_dir,
            ps_bridge_status, install_ps_bridge, open_ps_plugins_dir,
            load_ui_position, save_ui_position,
            autostart_get, autostart_set, autoexit_get, autoexit_set, hotkey_state, hotkey_set,
            hint_set, hint_get, hint_width_set,
            hosthook_get, hosthook_set,
            login_get, login_set, install_self, install_state,
daemon_status, daemon_connect, daemon_send, ascii_preview, host_state, tool_probe
        ])
        .build(tauri::generate_context!())
        .expect("failed to build tauri app")
        .run(|app_handle, event| match event {
            tauri::RunEvent::Exit | tauri::RunEvent::ExitRequested { .. } => {
                let st = app_handle.state::<Backend>();
                stop_backend(&st);
            }
            _ => {}
        });
}
