$ErrorActionPreference = 'Continue'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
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
Write-Output "before WT=$($before.Count) [$($before -join ',')]"
if ($mode -eq 'wmi-ps') {
  $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = 'powershell.exe -NoProfile -WindowStyle Hidden -Command "Start-Sleep 90"'; CurrentDirectory = 'C:\temp2' }
  Write-Output "wmi-ps pid=$($r.ProcessId) rv=$($r.ReturnValue)"
  [IO.File]::WriteAllText('C:\Users\<redacted>\AppData\Local\Temp\opencode\launch.pid', [string]$r.ProcessId)
} elseif ($mode -eq 'wmi-pythonw') {
  Remove-Item 'C:\Users\<redacted>\AppData\Local\Temp\opencode\sleeper.pid' -ErrorAction SilentlyContinue
  $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = 'C:\Python315\pythonw.exe C:\Users\<redacted>\AppData\Local\Temp\opencode\sleeper.py'; CurrentDirectory = 'C:\temp2' }
  Write-Output "wmi-pythonw cmdpid=$($r.ProcessId) rv=$($r.ReturnValue)"
  Start-Sleep -Milliseconds 800
  $sp = Get-Content 'C:\Users\<redacted>\AppData\Local\Temp\opencode\sleeper.pid' -ErrorAction SilentlyContinue
  Write-Output "sleeper pid=$sp"
  [IO.File]::WriteAllText('C:\Users\<redacted>\AppData\Local\Temp\opencode\launch.pid', [string]$sp)
} elseif ($mode -eq 'startproc-pythonw') {
  Remove-Item 'C:\Users\<redacted>\AppData\Local\Temp\opencode\sleeper.pid' -ErrorAction SilentlyContinue
  $p = Start-Process C:\Python315\pythonw.exe -ArgumentList 'C:\Users\<redacted>\AppData\Local\Temp\opencode\sleeper.py' -WindowStyle Hidden -PassThru
  Write-Output "startproc-pythonw pid=$($p.Id)"
  [IO.File]::WriteAllText('C:\Users\<redacted>\AppData\Local\Temp\opencode\launch.pid', [string]$p.Id)
} elseif ($mode -eq 'wmi-tray') {
  $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = 'C:\Python315\pythonw.exe C:\llama\llama-tray.py'; CurrentDirectory = 'C:\llama' }
  Write-Output "wmi-tray pid=$($r.ProcessId) rv=$($r.ReturnValue)"
  [IO.File]::WriteAllText('C:\Users\<redacted>\AppData\Local\Temp\opencode\launch.pid', [string]$r.ProcessId)
} elseif ($mode -eq 'wmi-tray-restart') {
  $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = 'C:\Python315\pythonw.exe C:\llama\llama-tray.py --restart-stack'; CurrentDirectory = 'C:\llama' }
  Write-Output "wmi-tray-restart pid=$($r.ProcessId) rv=$($r.ReturnValue)"
  [IO.File]::WriteAllText('C:\Users\<redacted>\AppData\Local\Temp\opencode\launch.pid', [string]$r.ProcessId)
} elseif ($mode -eq 'wmi-ps-sleepfile') {
  $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = 'powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File C:\Users\<redacted>\AppData\Local\Temp\opencode\ps_sleep.ps1'; CurrentDirectory = 'C:\temp2' }
  Write-Output "wmi-ps-file pid=$($r.ProcessId) rv=$($r.ReturnValue)"
  [IO.File]::WriteAllText('C:\Users\<redacted>\AppData\Local\Temp\opencode\launch.pid', [string]$r.ProcessId)
}
Start-Sleep -Seconds 2
$after = @(Get-WT)
$newH = $after | Where-Object { $before -notcontains $_ }
Write-Output "after WT=$($after.Count) NEW=[$($newH -join ',')]"
