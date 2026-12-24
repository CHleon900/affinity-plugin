# -*- coding: utf-8 -*-
param([string]$Target = "$env:LOCALAPPDATA\AffinityPlugin")
$ErrorActionPreference = "Continue"

Write-Host "卸载：$Target"
Get-Process affinity-plugin-manager -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq (Join-Path $Target "affinity-plugin-manager.exe") } | Stop-Process -Force
Start-Sleep -Milliseconds 800

# 后端（打包版）
Get-Process effect-server -ErrorAction SilentlyContinue | ForEach-Object {
    if ($_.Path -and $_.Path.StartsWith($Target)) { $_.Kill() }
}
Start-Sleep -Milliseconds 400

# 先把被接管的快捷方式还原（要删安装目录前做，启动器就在那里面）
$exe = Join-Path $Target "affinity-plugin-manager.exe"
if (Test-Path $exe) {
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $exe
    $psi.Arguments = "--remove-shortcuts"
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    try {
        $proc = [System.Diagnostics.Process]::Start($psi)
        [void]$proc.WaitForExit(15000)
        Write-Host "  已还原被接管的 Affinity 快捷方式"
    } catch { Write-Host "  快捷方式还原失败（可手动改回）：$($_.Exception.Message)" }
}
# 兜底：任何残留的 .affplugin-bak 都还原
$dirs = @("$env:APPDATA\Microsoft\Windows\Start Menu\Programs", "$env:USERPROFILE\Desktop", "$env:PUBLIC\Desktop", "$env:APPDATA\Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar")
foreach ($d in $dirs) {
    if (-not (Test-Path -LiteralPath $d)) { continue }
    foreach ($b in @(Get-ChildItem -LiteralPath $d -Filter *.affplugin-bak -Recurse -File -ErrorAction SilentlyContinue)) {
        $orig = $b.FullName.Substring(0, $b.FullName.Length - '.affplugin-bak'.Length)
        Copy-Item -LiteralPath $b.FullName -Destination $orig -Force -ErrorAction SilentlyContinue
        Remove-Item -LiteralPath $b.FullName -Force -ErrorAction SilentlyContinue
    }
}

# 旧的登录项（历史版本写过，顺手清掉）
$runKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
if (Get-ItemProperty -Path $runKey -Name "AffinityPluginManager" -ErrorAction SilentlyContinue) {
    Remove-ItemProperty -Path $runKey -Name "AffinityPluginManager" -Force
    Write-Host "  已移除登录启动项"
}

# 程序目录
if (Test-Path $Target) {
    Remove-Item $Target -Recurse -Force -ErrorAction SilentlyContinue
    Write-Host "  已删除 $Target"
}

# 配置目录（位置钉子/开关）
$cfgDir = Join-Path $env:APPDATA "com.leon.affinity-plugin-manager"
if (Test-Path $cfgDir) {
    Remove-Item $cfgDir -Recurse -Force -ErrorAction SilentlyContinue
    Write-Host "  已删除 $cfgDir"
}

Write-Host "卸载完成。"
