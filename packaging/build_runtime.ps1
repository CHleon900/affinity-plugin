# build_runtime.ps1 - 用 PyInstaller 打后端运行时（onedir）
# 为什么带 hidden-import scipy：滤镜算法在闭源插件包里，是运行时才 import 的，
# PyInstaller 静态分析看不到，不带就会「包能装、一渲染就 ModuleNotFoundError: scipy」。
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
$py = "python"
& $py -m PyInstaller --noconfirm --clean --onedir --console --name effect-server `
  --distpath (Join-Path $repo "build\pi-dist") `
  --workpath (Join-Path $repo "build\pi-work") `
  --specpath (Join-Path $repo "build") `
  --add-data ((Join-Path $repo "server\assets") + ";assets") `
  --hidden-import scipy --hidden-import scipy.ndimage --hidden-import numpy `
  --exclude-module onnxruntime --exclude-module rembg --exclude-module cv2 `
  --exclude-module numba --exclude-module llvmlite --exclude-module Pythonwin `
  --exclude-module win32com --exclude-module win32 `
  --exclude-module torch --exclude-module matplotlib --exclude-module IPython --exclude-module pytest `
  (Join-Path $repo "server\effect_server.py")
if ($LASTEXITCODE -ne 0) { throw "pyinstaller failed: $LASTEXITCODE" }
Write-Host "runtime ready: $repo\build\pi-dist\effect-server"
