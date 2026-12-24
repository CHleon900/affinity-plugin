# uia_auto_connect.ps1 — 面板「一键连接」用的 Affinity 脚本自动点火（UIA）
# 幂等：daemon 已 alive 立即返回 already；否则 窗口▸脚本▸脚本库 → 点「Affinity 常驻」条目 → 关掉「常驻服务已点火」提示框。
param([int]$Port = 8800, [int]$TimeoutSec = 25)

$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

function Out-Result($o) { Write-Output ($o | ConvertTo-Json -Compress) }

function Get-DState {
  try { return ((Invoke-WebRequest -UseBasicParsing -Uri ("http://127.0.0.1:$Port/v1/daemon/state") -TimeoutSec 3).Content | ConvertFrom-Json) } catch { return $null }
}

$s0 = Get-DState
if ($null -eq $s0) { Out-Result @{ ok=$false; error='effect-server-not-running' }; exit 2 }
if ($s0.alive -eq $true) { Out-Result @{ ok=$true; alive=$true; already=$true }; exit 0 }

Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class AcNative {
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint dx, uint dy, uint d, UIntPtr e);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int n);
  [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr h);
  [DllImport("user32.dll")] public static extern IntPtr SetFocus(IntPtr h);
  [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint a, uint b, bool f);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
  [DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr e);
  public static void Act(IntPtr h) {
    IntPtr fg = GetForegroundWindow(); uint p; uint tp = GetWindowThreadProcessId(fg, out p); uint ct = GetCurrentThreadId();
    AttachThreadInput(ct, tp, true); ShowWindow(h, 9); SetForegroundWindow(h); BringWindowToTop(h); SetFocus(h); AttachThreadInput(ct, tp, false);
  }
  public static void AltW() { keybd_event(0x12,0,0,UIntPtr.Zero); keybd_event(0x57,0,0,UIntPtr.Zero); keybd_event(0x57,0,2,UIntPtr.Zero); keybd_event(0x12,0,2,UIntPtr.Zero); }
  public static void Click(int x, int y) { SetCursorPos(x, y); mouse_event(2,0,0,0,UIntPtr.Zero); System.Threading.Thread.Sleep(60); mouse_event(4,0,0,0,UIntPtr.Zero); }
  public static void Enter() { keybd_event(0x0D,0,0,UIntPtr.Zero); keybd_event(0x0D,0,2,UIntPtr.Zero); }
  public static void Ctrl(byte vk) { keybd_event(0x11,0,0,UIntPtr.Zero); keybd_event(vk,0,0,UIntPtr.Zero); keybd_event(vk,0,2,UIntPtr.Zero); keybd_event(0x11,0,2,UIntPtr.Zero); }
}
"@

$p = Get-Process Affinity -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $p) { Out-Result @{ ok=$false; error='affinity-not-running' }; exit 3 }

$root = [System.Windows.Automation.AutomationElement]::RootElement
$cond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ProcessIdProperty, $p.Id)
$win = $root.FindFirst([System.Windows.Automation.TreeScope]::Children, $cond)
if (-not $win) { Out-Result @{ ok=$false; error='no-affinity-window' }; exit 3 }

function Get-AllDesc {
  for ($k = 0; $k -lt 12; $k++) {
    try { return $win.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition) }
    catch { Start-Sleep -Milliseconds 250 }
  }
  return @()
}
function Find-Editor {
  $all = Get-AllDesc
  foreach ($e in $all) {
    if ($e.Current.ControlType.ProgrammaticName -eq 'ControlType.Window' -and $e.Current.Name -like 'StudioFloatSite*') { return $e }
  }
  return $null
}
function Find-MenuItem([string]$name) {
  $all = Get-AllDesc
  foreach ($e in $all) {
    if ($e.Current.ControlType.ProgrammaticName -match 'MenuItem' -and $e.Current.Name -eq $name) { return $e }
  }
  return $null
}
function Wait-MenuItem([string]$name) {
  for ($i = 0; $i -lt 30; $i++) {
    $x = Find-MenuItem $name
    if ($x) {
      try {
        $r = $x.Current.BoundingRectangle
        if (-not [double]::IsNaN($r.X) -and $r.Width -gt 0 -and -not $x.Current.IsOffscreen) { return $x }
      } catch {}
    }
    Start-Sleep -Milliseconds 200
  }
  return $null
}

function Click-El($e) {
  $r = $e.Current.BoundingRectangle
  [AcNative]::Click([int]($r.X + $r.Width / 2), [int]($r.Y + $r.Height / 2))
}

[AcNative]::Act([IntPtr]$win.Current.NativeWindowHandle)
Start-Sleep -Milliseconds 400

function Find-LibTab {
  $all = Get-AllDesc
  foreach ($e in $all) {
    if ($e.Current.ControlType.ProgrammaticName -eq 'ControlType.TabItem' -and $e.Current.Name -like 'StudioPage, Title = 脚本库*') { return $e }
  }
  return $null
}

$tab = Find-LibTab
if (-not $tab) {
  [AcNative]::AltW()
  $m = Wait-MenuItem '脚本'
  if (-not $m) { Out-Result @{ ok=$false; error='menu-script-not-found' }; exit 4 }
  Click-El $m
  $ml = Wait-MenuItem '脚本库'
  if (-not $ml) { Out-Result @{ ok=$false; error='menu-library-not-found' }; exit 4 }
  Click-El $ml; Start-Sleep -Milliseconds 900
  $tab = Find-LibTab
}
if (-not $tab) { Out-Result @{ ok=$false; error='library-not-open' }; exit 4 }

# 在脚本库列表里点「Affinity 常驻」条目（文本在 tab 下约 211px）。
# 它一跑 = 常驻服务点火（弹「Affinity 常驻服务已点火」提示框）。
$clicked = $false
try {
  $all2 = Get-AllDesc
  foreach ($e in $all2) {
    if ($e.Current.ControlType.ProgrammaticName -eq 'ControlType.Text' -and $e.Current.Name -eq 'Affinity 常驻') {
      $rr = $e.Current.BoundingRectangle
      if (-not [double]::IsNaN($rr.X) -and $rr.Width -gt 0) { [AcNative]::Click([int]($rr.X + $rr.Width / 2), [int]($rr.Y + $rr.Height / 2)); $clicked = $true; break }
    }
  }
} catch {}
if (-not $clicked) { $tb = $tab.Current.BoundingRectangle; [AcNative]::Click([int]($tb.X + 2), [int]($tb.Y + 211)) }

$deadline = (Get-Date).AddSeconds($TimeoutSec)
$t0 = Get-Date
$dismissed = $false
$entered = $false
while ((Get-Date) -lt $deadline) {
  Start-Sleep -Milliseconds 300
  $st = Get-DState
  if ($st -and $st.alive -eq $true) {
    Out-Result @{ ok=$true; alive=$true; already=$false; via='script-library'; dismissed=$dismissed }
    exit 0
  }
  if (-not $dismissed) {
    $tops = $root.FindAll([System.Windows.Automation.TreeScope]::Children, $cond)
    foreach ($tw in $tops) {
      $btnCond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Button)
      $btns = $tw.FindAll([System.Windows.Automation.TreeScope]::Descendants, $btnCond)
      foreach ($b in $btns) {
        $bn = $b.Current.Name
        if ($bn -match '^确定') {
          try { $b.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke(); $dismissed = $true } catch {}
        }
      }
    }
  }
  if (-not $dismissed -and -not $entered -and ((Get-Date) - $t0).TotalMilliseconds -gt 3500) { [AcNative]::Enter(); $entered = $true }
}
Out-Result @{ ok=$false; error='daemon-not-alive-after-run'; dismissed=$dismissed; entered=$entered }
exit 1
