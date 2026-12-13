$ErrorActionPreference = 'Continue'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$root = Split-Path -Parent $PSScriptRoot
$tmp = Join-Path $env:TEMP ('slate-launch-' + [guid]::NewGuid().ToString('n'))
New-Item -ItemType Directory -Force -Path $tmp | Out-Null
$pyw = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
if (-not $pyw) { $pyw = (Get-Command python.exe -ErrorAction Stop).Source }
$tray = Join-Path $root 'llama-tray.py'
$pidFile = Join-Path $tmp 'launch.pid'
Add-Type @'
using System;
using System.Text;
using System.Runtime.InteropServices;
public class WinEnum3 {
  public delegate bool EnumProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr l);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
}
'@
function Get-WT {
  $hs = New-Object System.Collections.Generic.List[string]
  $cb = [WinEnum3+EnumProc]{
    param($h,$l)
    if ([WinEnum3]::IsWindowVisible($h)) {
      $procId = 0
      [void][WinEnum3]::GetWindowThreadProcessId($h,[ref]$procId)
      try { $pn = (Get-Process -Id $procId -ErrorAction SilentlyContinue).ProcessName } catch { $pn = '' }
      if ($pn -eq 'WindowsTerminal') { $hs.Add(('0x{0:X}' -f $h.ToInt64())) }
    }
    return $true
  }
  [void][WinEnum3]::EnumWindows($cb, [IntPtr]::Zero)
  return $hs
}
$mode = $args[0]
$before = @(Get-WT)
Write-Output "before WT=$($before.Count) [$($before -join ',')] tmp=$tmp"
if ($mode -eq 'wmi-ps') {
  $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = 'powershell.exe -NoProfile -WindowStyle Hidden -Command "Start-Sleep 90"'; CurrentDirectory = $tmp }
  Write-Output "wmi-ps pid=$($r.ProcessId) rv=$($r.ReturnValue)"
  [IO.File]::WriteAllText($pidFile, [string]$r.ProcessId)
} elseif ($mode -eq 'wmi-pythonw') {
  $sleeperPy = Join-Path $tmp 'sleeper.py'
  Remove-Item (Join-Path $tmp 'sleeper.pid') -ErrorAction SilentlyContinue
  $code = @'
import os, time
open(os.path.join(os.path.dirname(__file__), "sleeper.pid"), "w").write(str(os.getpid()))
time.sleep(90)
'@
  [IO.File]::WriteAllText($sleeperPy, $code)
  $cmd = ('"{0}" "{1}"' -f $pyw, $sleeperPy)
  $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $cmd; CurrentDirectory = $tmp }
  Write-Output "wmi-pythonw cmdpid=$($r.ProcessId) rv=$($r.ReturnValue)"
  Start-Sleep -Milliseconds 800
  $sp = Get-Content (Join-Path $tmp 'sleeper.pid') -ErrorAction SilentlyContinue
  Write-Output "sleeper pid=$sp"
  [IO.File]::WriteAllText($pidFile, [string]$sp)
} elseif ($mode -eq 'startproc-pythonw') {
  $sleeperPy = Join-Path $tmp 'sleeper.py'
  Remove-Item (Join-Path $tmp 'sleeper.pid') -ErrorAction SilentlyContinue
  $code = @'
import os, time
open(os.path.join(os.path.dirname(__file__), "sleeper.pid"), "w").write(str(os.getpid()))
time.sleep(90)
'@
  [IO.File]::WriteAllText($sleeperPy, $code)
  $p = Start-Process $pyw -ArgumentList $sleeperPy -WindowStyle Hidden -PassThru
  Write-Output "startproc-pythonw pid=$($p.Id)"
  [IO.File]::WriteAllText($pidFile, [string]$p.Id)
} elseif ($mode -eq 'wmi-tray') {
  $cmd = ('"{0}" "{1}"' -f $pyw, $tray)
  $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $cmd; CurrentDirectory = $root }
  Write-Output "wmi-tray pid=$($r.ProcessId) rv=$($r.ReturnValue)"
  [IO.File]::WriteAllText($pidFile, [string]$r.ProcessId)
} elseif ($mode -eq 'wmi-tray-restart') {
  $cmd = ('"{0}" "{1}" --restart-stack' -f $pyw, $tray)
  $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $cmd; CurrentDirectory = $root }
  Write-Output "wmi-tray-restart pid=$($r.ProcessId) rv=$($r.ReturnValue)"
  [IO.File]::WriteAllText($pidFile, [string]$r.ProcessId)
} elseif ($mode -eq 'wmi-ps-sleepfile') {
  $psSleep = Join-Path $tmp 'ps_sleep.ps1'
  [IO.File]::WriteAllText($psSleep, 'Start-Sleep -Seconds 90')
  $cmd = ('powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "{0}"' -f $psSleep)
  $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $cmd; CurrentDirectory = $tmp }
  Write-Output "wmi-ps-file pid=$($r.ProcessId) rv=$($r.ReturnValue)"
  [IO.File]::WriteAllText($pidFile, [string]$r.ProcessId)
}
Start-Sleep -Seconds 2
$after = @(Get-WT)
$newH = $after | Where-Object { $before -notcontains $_ }
Write-Output "after WT=$($after.Count) NEW=[$($newH -join ',')]"