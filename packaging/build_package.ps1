# build_package.ps1 - assemble the distributable folder (payload + scripts + README)
$ErrorActionPreference = "Stop"
$repo = "D:\02-Projects\dshplace\affinity-plugin"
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

# 闭源滤镜包：算法不在开源仓里（repo 外的 affinity-plugin-closed）。
# 优先编成 .pyd 的 packs\fx.gallery-pyd（只含二进制，不露 .py 源码），
# 找不到时回落 .py 源码包；公开构建把 AFFINITY_PLUGIN_CLOSED 指空目录即可。
$closed = if ($env:AFFINITY_PLUGIN_CLOSED) { $env:AFFINITY_PLUGIN_CLOSED } else { "D:\02-Projects\dshplace\affinity-plugin-closed" }
$pydSrc = Join-Path $closed "packs\fx.gallery-pyd"
$pydPkg = Join-Path $closed "dist\fx.gallery-pyd.affpkg"
$packSrc = if (Test-Path $pydSrc) { $pydSrc } else { Join-Path $closed "packs\fx.gallery" }
$packPkg = if (Test-Path $pydPkg) { $pydPkg } else { Join-Path $closed "dist\fx.gallery.affpkg" }
if (-not (Test-Path $packSrc)) {
    Write-Warning "closed pack missing ($packSrc) - building WITHOUT the filter library (expected for the public build)"
} else {
    $dstPack = Join-Path (Join-Path $app "plugins") "fx.gallery"
    Copy-Item $packSrc $dstPack -Recurse -Force
    Get-ChildItem $dstPack -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
    if (Test-Path $packPkg) {
        New-Item -ItemType Directory -Force -Path (Join-Path $payload "packs") | Out-Null
        Copy-Item $packPkg (Join-Path $payload "packs") -Force
        Write-Host "closed pack bundled ($(Split-Path $packSrc -Leaf): plugins\fx.gallery + payload\packs)"
    } else {
        Write-Warning "closed pack zip missing ($packPkg) - only the unpacked copy is bundled"
    }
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

# 第三方许可与闭源包条款（随安装包分发，缺一不可）
Copy-Item (Join-Path $repo 'packaging\THIRD_PARTY_LICENSES.txt') $out -Force
Copy-Item (Join-Path $repo 'packaging\EULA.txt') $out -Force
if (Test-Path (Join-Path $repo 'packaging\LICENSE-fx.gallery.txt')) {
    Copy-Item (Join-Path $repo 'packaging\LICENSE-fx.gallery.txt') $out -Force
}
# installer scripts + readme
Copy-Item (Join-Path $repo "packaging\installer\install.ps1") $out -Force
Copy-Item (Join-Path $repo "packaging\installer\uninstall.ps1") $out -Force
Copy-Item (Join-Path $repo "packaging\installer\install.bat") $out -Force
Copy-Item (Join-Path $repo "packaging\installer\uninstall.bat") $out -Force
Copy-Item (Join-Path $repo "packaging\installer\README.txt") $out -Force

# BOM for every UTF-8 text file (PowerShell 5.1 needs it for Chinese)
$enc = New-Object System.Text.UTF8Encoding($true)
foreach ($n in "install.ps1", "uninstall.ps1", "README.txt", "EULA.txt", "THIRD_PARTY_LICENSES.txt", "LICENSE-fx.gallery.txt") {
    $p = Join-Path $out $n
    $text = [System.IO.File]::ReadAllText($p, [System.Text.Encoding]::UTF8)
    [System.IO.File]::WriteAllText($p, $text, $enc)
}

$size = [math]::Round(((Get-ChildItem $out -Recurse -File | Measure-Object Length -Sum).Sum / 1MB), 1)
Write-Host ""
Write-Host "package ready: $out ($size MB)"
Get-ChildItem $out | Select-Object Name, Length | Format-Table -AutoSize | Out-String -Width 120
