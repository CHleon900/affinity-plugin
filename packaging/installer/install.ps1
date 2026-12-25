# -*- coding: utf-8 -*-
# Affinity 插件安装器（免管理员，装到当前用户）
# 用法：powershell -ExecutionPolicy Bypass -File install.ps1 [-Target <安装目录>] [-NoStart]
param(
    [string]$Target = "$env:LOCALAPPDATA\AffinityPlugin",
    [switch]$NoStart
)
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$payload = Join-Path $here "payload"
if (-not (Test-Path $payload)) { throw "payload 目录缺失：$payload" }

Write-Host "安装到：$Target"
# 1. 停掉正在跑的管理器（同路径的才停，别误杀开发中的）
Get-Process affinity-plugin-manager -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq (Join-Path $Target "affinity-plugin-manager.exe") } | Stop-Process -Force
Start-Sleep -Milliseconds 600

# 2. 铺文件
New-Item -ItemType Directory -Force -Path $Target | Out-Null
$app = Join-Path $Target "app"
if (Test-Path $app) { Remove-Item $app -Recurse -Force }
New-Item -ItemType Directory -Force -Path $app | Out-Null
Copy-Item (Join-Path $payload "affinity-plugin-manager.exe") $Target -Force
Copy-Item (Join-Path $payload "app\*") $app -Recurse -Force
foreach ($doc in "EULA.txt", "THIRD_PARTY_LICENSES.txt", "LICENSE-fx.gallery.txt", "README.txt") {
    $f = Join-Path $here $doc
    if (Test-Path $f) { Copy-Item $f $Target -Force }
}
# 插件包原件也放一份：面板里卸载了/想升级时，可以直接拖这个 .affpkg 回去
$packsSrc = Join-Path $payload "packs"
if (Test-Path $packsSrc) {
    $packsDst = Join-Path $Target "packs"
    New-Item -ItemType Directory -Force -Path $packsDst | Out-Null
    Copy-Item (Join-Path $packsSrc "*") $packsDst -Recurse -Force
}

# 3. 目录钉子：管理器靠它找到插件根（server/plugin/config）
$cfgDir = Join-Path $env:APPDATA "com.leon.affinity-plugin-manager"
New-Item -ItemType Directory -Force -Path $cfgDir | Out-Null
# 不带 BOM 写（PS5.1 的 -Encoding UTF8 会加 BOM，管理器读路径就会带上前导 U+FEFF）
[System.IO.File]::WriteAllText((Join-Path $cfgDir "plugin-root.txt"), $app, (New-Object System.Text.UTF8Encoding($false)))
if (-not (Test-Path (Join-Path $cfgDir "auto-exit.txt"))) {
    Set-Content -Path (Join-Path $cfgDir "auto-exit.txt") -Value "1" -Encoding ASCII
}

# 4. 随 Affinity 启动：接管开始菜单 / 桌面 / 任务栏固定里的 Affinity 快捷方式
#    （管理器 --install-shortcuts，原 .lnk 备份成 *.affplugin-bak，卸载时还原）。
#    不写登录启动 —— 要求是随软件启停，不是随电脑开机。
$exe = Join-Path $Target "affinity-plugin-manager.exe"
$runKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
Remove-ItemProperty -Path $runKey -Name "AffinityPluginManager" -ErrorAction SilentlyContinue
$hookPsi = New-Object System.Diagnostics.ProcessStartInfo
$hookPsi.FileName = $exe
$hookPsi.Arguments = "--install-shortcuts"
$hookPsi.WorkingDirectory = $app
$hookPsi.UseShellExecute = $false
$hookPsi.CreateNoWindow = $true
$hookProc = [System.Diagnostics.Process]::Start($hookPsi)
[void]$hookProc.WaitForExit(15000)

# 5. 启动（隐藏窗口，别让安装窗口等它）
if (-not $NoStart) {
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $exe
    $psi.WorkingDirectory = $app
    $psi.UseShellExecute = $true
    $psi.WindowStyle = "Hidden"
    [System.Diagnostics.Process]::Start($psi) | Out-Null
}

Write-Host ""
Write-Host "安装完成。"
Write-Host "  安装目录：$Target"
Write-Host "  插件根  ：$app"
Write-Host "  随软件启动：已接管 Affinity 快捷方式（开始菜单/桌面/任务栏固定）"
Write-Host "  卸载    ：运行同目录的 uninstall.bat"
Write-Host ""
Write-Host "之后每次打开 Affinity，管理器会自动跟着起来，右下角出现小球；关掉 Affinity 它会自己退出。"
Write-Host ""
Write-Host "注意：只有从「被接管的 Affinity 快捷方式」启动才会跟着起来（含 Pogget 这类桌面整理工具映射的图标）。"
Write-Host "     如果桌面整理工具重排过桌面导致失效，点一下面板里的「随 Affinity 启动」开关即可重新接管。"
Write-Host "如果你习惯用 dock（Nexus 等）或自己建的快捷方式，请把下面这个拖进去当图标用："
Write-Host ("  " + (Join-Path $Target "Affinity 插件启动器.lnk"))
