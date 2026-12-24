# build_package.ps1 - assemble the distributable folder (payload + scripts + README)
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
$out  = Join-Path $repo "packaging\out\AffinityPlugin-Setup"
$payload = Join-Path $out "payload"
$app = Join-Path $payload "app"

Write-Host "out = $out"
if (Test-Path $out) { Remove-Item $out -Recurse -Force }
New-Item -ItemType Directory -Force -Path $app | Out-Null

# manager exe
$mgr = Join-Path $repo "manager\src-tauri\target\release\affinity-plugin-manager.exe"
if (-not (Test-Path $mgr)) { throw "manager exe missing: $mgr" }
Copy-Item $mgr $payload -Force

# backend source tree (dev fallback + data)
$files = Get-ChildItem (Join-Path $repo "server") -Recurse -File | Where-Object {
    $_.Extension -in ".py", ".jpg", ".png", ".json" -and $_.FullName -notmatch "\\__pycache__\\" -and $_.FullName -notmatch "\\cache\\" -and $_.FullName -notmatch "\\_test_gallery\\"
}
foreach ($f in $files) {
    $rel = $f.FullName.Substring((Join-Path $repo "server").Length).TrimStart("\")
    $dst = Join-Path (Join-Path $app "server") $rel
    New-Item -ItemType Directory -Force -Path (Split-Path $dst) | Out-Null
    Copy-Item $f.FullName $dst -Force
}

# plugin / plugins / config
foreach ($d in "plugin", "plugins") {
    $src = Join-Path $repo $d
    if (Test-Path $src) { Copy-Item $src (Join-Path $app $d) -Recurse -Force }
}

# 闭源滤镜包：算法不在开源仓里（repo 外的 affinity-plugin-closed），
# 装好即自带滤镜库；不随包带上，装完就是空的滤镜库。
# 默认取同级目录 affinity-plugin-closed，可用环境变量 AFFINITY_PLUGIN_CLOSED 覆盖
$ClosedRoot = if ($env:AFFINITY_PLUGIN_CLOSED) { $env:AFFINITY_PLUGIN_CLOSED } else { Join-Path (Split-Path -Parent $repo) "affinity-plugin-closed" }
$closed = $ClosedRoot
$packSrc = Join-Path $closed "packs\fx.gallery"
$packPkg = Join-Path $closed "dist\fx.gallery.affpkg"
$dstPack = Join-Path (Join-Path $app "plugins") "fx.gallery"
if (-not (Test-Path $packSrc)) {
    Write-Host "closed pack not found at $packSrc -> building WITHOUT filter library (open-source default)" -ForegroundColor Yellow
} else {
    Copy-Item $packSrc $dstPack -Recurse -Force
    Get-ChildItem $dstPack -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
}
if (Test-Path $packPkg) {
    New-Item -ItemType Directory -Force -Path (Join-Path $payload "packs") | Out-Null
    Copy-Item $packPkg (Join-Path $payload "packs") -Force
    Write-Host "closed pack bundled (plugins\fx.gallery + payload\packs)"
} else {
    Write-Warning "closed pack zip missing ($packPkg) - only the unpacked copy is bundled"
}
New-Item -ItemType Directory -Force -Path (Join-Path $app "config") | Out-Null
$pu = Join-Path $repo "config\presets_user.json"
if (Test-Path $pu) { Copy-Item $pu (Join-Path $app "config") -Force } else { Set-Content -Path (Join-Path $app "config\presets_user.json") -Value "{`"presets`": []}" -Encoding UTF8 }

# bundled runtime (PyInstaller onedir)
$rt = Join-Path $repo "build\pi-dist\effect-server"
if (Test-Path $rt) {
    Copy-Item $rt (Join-Path $app "runtime") -Recurse -Force
    Write-Host "runtime bundled"
} else {
    Write-Warning "runtime missing ($rt) - package will fall back to system python"
}

# 许可与条款（随安装包分发）
Copy-Item (Join-Path $repo "packaging\THIRD_PARTY_LICENSES.txt") $out -Force
if (Test-Path (Join-Path $repo "packaging\LICENSE-fx.gallery.txt")) { Copy-Item (Join-Path $repo "packaging\LICENSE-fx.gallery.txt") $out -Force }

# installer scripts + readme
Copy-Item (Join-Path $repo "packaging\installer\install.ps1") $out -Force
Copy-Item (Join-Path $repo "packaging\installer\uninstall.ps1") $out -Force
Copy-Item (Join-Path $repo "packaging\installer\install.bat") $out -Force
Copy-Item (Join-Path $repo "packaging\installer\uninstall.bat") $out -Force
Copy-Item (Join-Path $repo "packaging\installer\README.txt") $out -Force

# BOM for every UTF-8 text file (PowerShell 5.1 needs it for Chinese)
$enc = New-Object System.Text.UTF8Encoding($true)
foreach ($n in "install.ps1", "uninstall.ps1", "README.txt", "THIRD_PARTY_LICENSES.txt", "LICENSE-fx.gallery.txt") {
    $p = Join-Path $out $n
    $text = [System.IO.File]::ReadAllText($p, [System.Text.Encoding]::UTF8)
    [System.IO.File]::WriteAllText($p, $text, $enc)
}

$size = [math]::Round(((Get-ChildItem $out -Recurse -File | Measure-Object Length -Sum).Sum / 1MB), 1)
Write-Host ""
Write-Host "package ready: $out ($size MB)"
Get-ChildItem $out | Select-Object Name, Length | Format-Table -AutoSize | Out-String -Width 120
