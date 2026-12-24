# -*- coding: utf-8 -*-
"""Affinity 插件安装器（打包成 Setup.exe 用）。

做的事，按顺序：
  1. 找 Affinity 的 Scripts 目录（自动探测 + 用户确认，找不到就让用户粘贴路径）
  2. 把插件宿主 affinity-plugins.js 拷进去（覆盖旧版）
  3. 把后端 effect-server.exe + plugin/catalog.json + config 释放到安装目录
  4. 建桌面与开始菜单快捷方式「Affinity 插件后端」（只建快捷方式，不自动开机启动）
  5. 写 uninstall.cmd

它不装服务、不注册表写启动项、不改 Affinity 安装目录——卸载就是删目录 + 删那个 js。
"""
import json
import os
import shutil
import subprocess
import sys
import winreg

# 控制台是 GBK，打印任何非 GBK 字符（如 ▸）都会 UnicodeEncodeError 直接崩掉安装。
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

APP_NAME = "AffinityPlugin"
BACKEND_NAME = "effect-server.exe"
HOST_JS = "affinity-plugins.js"

DEFAULT_INSTALL_DIR = r"D:\AI AGENT\AffinityPlugin"


def bundle(*parts):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, *parts)


def ask(prompt, default=""):
    try:
        raw = input(prompt + (" [%s]" % default if default else "") + ": ").strip()
    except EOFError:
        raw = ""
    return raw or default


def confirm(prompt, default=True):
    d = "Y/n" if default else "y/N"
    try:
        raw = input("%s (%s): " % (prompt, d)).strip().lower()
    except EOFError:
        raw = ""
    if not raw:
        return default
    return raw in ("y", "yes", "是")


def affinity_roots():
    appdata = os.environ.get("APPDATA", "")
    local = os.environ.get("LOCALAPPDATA", "")
    home = os.path.expanduser("~")
    roots = []
    for base in (appdata, local):
        if not base:
            continue
        a = os.path.join(base, "Affinity")
        if not os.path.isdir(a):
            continue
        roots.append(a)
        for name in sorted(os.listdir(a)):
            sub = os.path.join(a, name)
            if os.path.isdir(sub):
                roots.append(sub)
    roots.append(os.path.join(home, "Documents", "Affinity"))
    return [r for r in roots if os.path.isdir(r)]


def find_scripts_dirs():
    """Affinity 的脚本目录没有固定公开路径，这里按已有安装结构猜，全部列给用户确认。"""
    found = []
    for root in affinity_roots():
        for cand in ("Scripts", "scripts"):
            p = os.path.join(root, cand)
            if os.path.isdir(p):
                found.append(p)
        # 版本子目录下再探一层
        for name in sorted(os.listdir(root)) if os.path.isdir(root) else []:
            sub = os.path.join(root, name)
            if not os.path.isdir(sub):
                continue
            for cand in ("Scripts", "scripts"):
                p = os.path.join(sub, cand)
                if os.path.isdir(p):
                    found.append(p)
    seen = []
    for p in found:
        if p not in seen:
            seen.append(p)
    return seen


def default_scripts_guess():
    appdata = os.environ.get("APPDATA", "")
    return os.path.join(appdata, "Affinity", "Common", "3.0 CN", "Scripts")


def make_shortcut(lnk_path, target, workdir, desc):
    ps = (
        "$w=New-Object -ComObject WScript.Shell;"
        "$s=$w.CreateShortcut('%s');"
        "$s.TargetPath='%s';$s.WorkingDirectory='%s';$s.Description='%s';"
        "$s.Save()" % (lnk_path, target, workdir, desc)
    )
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                       check=False, capture_output=True, timeout=30)
        return os.path.isfile(lnk_path)
    except Exception:
        return False


def parse_args(argv):
    import argparse

    ap = argparse.ArgumentParser(add_help=True)
    ap.add_argument("--install-dir", default="")
    ap.add_argument("--scripts-dir", default="")
    ap.add_argument("--yes", action="store_true", help="不问，直接按默认/参数安装（供自动测试）")
    ap.add_argument("--no-shortcuts", action="store_true")
    return ap.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    print("=" * 62)
    print(" Affinity 插件安装器")
    print("=" * 62)

    install_dir = args.install_dir or (DEFAULT_INSTALL_DIR if args.yes else ask("安装目录（放后端与配置）", DEFAULT_INSTALL_DIR))
    if not install_dir:
        print("没有安装目录，退出。")
        return 1

    cands = find_scripts_dirs()
    print("\n探测到的 Affinity 脚本目录：")
    if cands:
        for i, p in enumerate(cands, 1):
            print("  %d) %s" % (i, p))
    else:
        print("  （没有找到；Affinity 里 Edit > Settings > Scripts 能看到真实路径）")
    guess = cands[0] if cands else default_scripts_guess()
    scripts_dir = args.scripts_dir or (guess if args.yes else ask("插件入口要放进哪个 Scripts 目录（可粘贴完整路径）", guess))
    if not scripts_dir:
        print("没有脚本目录，退出。")
        return 1

    print("\n将执行：")
    print("  安装目录 : %s" % install_dir)
    print("  脚本目录 : %s" % scripts_dir)
    print("  后端     : %s" % os.path.join(install_dir, "backend", BACKEND_NAME))
    if not args.yes and not confirm("继续？", True):
        print("已取消。")
        return 1

    os.makedirs(install_dir, exist_ok=True)
    os.makedirs(os.path.join(install_dir, "config"), exist_ok=True)

    # 1) 后端（onedir：exe + _internal 整个目录）
    src_backend = bundle("backend", BACKEND_NAME)
    if not os.path.isfile(src_backend):
        src_backend = bundle(BACKEND_NAME)
    if not os.path.isfile(src_backend):
        print("安装包不完整：缺少后端程序")
        return 2
    backend_dst = os.path.join(install_dir, "backend")
    if os.path.isdir(backend_dst):
        shutil.rmtree(backend_dst)
    src_dir = os.path.dirname(src_backend)
    shutil.copytree(src_dir, backend_dst)
    exe_path = os.path.join(backend_dst, BACKEND_NAME)
    print("[ok] 后端 → %s" % exe_path)

    # 2) 清单与默认配置
    cat_src = bundle("catalog.json")
    if os.path.isfile(cat_src):
        shutil.copy2(cat_src, os.path.join(install_dir, "catalog.json"))
    cfg_path = os.path.join(install_dir, "config", "plugins.json")
    if not os.path.isfile(cfg_path):
        catalog = {}
        try:
            with open(os.path.join(install_dir, "catalog.json"), "r", encoding="utf-8") as f:
                catalog = json.load(f)
        except Exception:
            catalog = {"plugins": []}
        enabled = {}
        for p in catalog.get("plugins", []):
            enabled[str(p.get("id"))] = p.get("available", True) is not False
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "enabled": enabled}, f, ensure_ascii=False, indent=2)
            f.write("\n")
    # 上一次装的后端可能留下旧端口，删掉免得插件面板连到空气
    stale_ep = os.path.join(install_dir, "config", "endpoint.json")
    if os.path.isfile(stale_ep):
        try:
            os.remove(stale_ep)
        except OSError:
            pass
    print("[ok] 清单/配置 → %s" % install_dir)

    # 3) 插件入口 js
    host_src = bundle(HOST_JS)
    if not os.path.isfile(host_src):
        print("安装包不完整：缺少 %s" % host_src)
        return 2
    # 宿主里的绝对路径按安装目录改写，避免用户装到别处后找不到后端/清单
    with open(host_src, "r", encoding="utf-8") as f:
        js = f.read()
    js = js.replace(r"D:\\02-Projects\\dshplace\\affinity-plugin\\plugin\\catalog.json",
                    os.path.join(install_dir, "catalog.json").replace("\\", "\\\\"))
    js = js.replace(r"D:\\02-Projects\\dshplace\\affinity-plugin\\plugin\\config\\plugins.json",
                    os.path.join(install_dir, "config", "plugins.json").replace("\\", "\\\\"))
    js = js.replace(r"D:\\02-Projects\\dshplace\\affinity-plugin\\_work",
                    os.path.join(install_dir, "work").replace("\\", "\\\\"))
    os.makedirs(os.path.join(install_dir, "work"), exist_ok=True)
    os.makedirs(scripts_dir, exist_ok=True)
    js_path = os.path.join(scripts_dir, HOST_JS)
    with open(js_path, "w", encoding="utf-8", newline="\n") as f:
        f.write(js)
    print("[ok] 插件入口 → %s" % js_path)

    # 4) 启动脚本 + 快捷方式
    # 后端要找 <install>\catalog.json 与 <install>\config\plugins.json（插件入口 js 也读写这两份），
    # 所以用 .cmd 显式设环境变量再起 exe——快捷方式直接指 exe 的话它会去 exe 隔壁找 plugin\。
    backend_exe = os.path.join(install_dir, "backend", BACKEND_NAME)
    starter = os.path.join(install_dir, "start-backend.cmd")
    with open(starter, "w", encoding="utf-8", newline="\r\n") as f:
        for line in ("@echo off",
                     "title Affinity 插件后端",
                     'set "AFFINITY_PLUGIN_DIR=%~dp0"',
                     'set "AFFINITY_PLUGIN_CONFIG=%~dp0config\\plugins.json"',
                     "echo Affinity 插件后端启动中，请不要关闭这个窗口。",
                     '"%s" --port 8799' % backend_exe,
                     "pause"):
            f.write(line + "\n")
    print("[ok] 启动脚本 → %s" % starter)

    lnk_ok = []
    desktop = os.path.join(os.path.expanduser("~"), "Desktop")
    start_menu = os.path.join(os.environ.get("APPDATA", ""),
                              "Microsoft", "Windows", "Start Menu", "Programs")
    for base in (desktop, start_menu):
        if args.no_shortcuts:
            break
        if os.path.isdir(base):
            lnk = os.path.join(base, "Affinity 插件后端.lnk")
            if make_shortcut(lnk, starter, install_dir, "Affinity 插件效果后端"):
                lnk_ok.append(lnk)
    print("[ok] 快捷方式 %d 个" % len(lnk_ok))

    # 5) 卸载脚本
    uninstall = os.path.join(install_dir, "uninstall.cmd")
    with open(uninstall, "w", encoding="utf-8", newline="\r\n") as f:
        for line in ("@echo off",
                     "echo 删除插件入口 %s" % js_path,
                     'del /q "%s" 2>nul' % js_path,
                     "echo 删除快捷方式",
                     'del /q "%s" 2>nul' % os.path.join(desktop, "Affinity 插件后端.lnk"),
                     'del /q "%s" 2>nul' % os.path.join(start_menu, "Affinity 插件后端.lnk"),
                     "echo 删除安装目录 %s" % install_dir,
                     "cd /d %TEMP%",
                     'rmdir /s /q "%s" 2>nul' % install_dir,
                     "echo 完成。",
                     "pause"):
            f.write(line + "\n")
    print("[ok] 卸载 → %s" % uninstall)

    print("\n" + "=" * 62)
    print(" 装好了。下一步：")
    print("  1) 双击桌面「Affinity 插件后端」，保持那个黑窗口开着（后端端口 8799）")
    print("  2) 打开 Affinity → 菜单里的 Scripts → 运行 %s" % HOST_JS)
    print("  3) 选图层 → 运行插件 → 选滤镜/抠图")
    print("=" * 62)
    return 0


if __name__ == "__main__":
    sys.exit(main())
