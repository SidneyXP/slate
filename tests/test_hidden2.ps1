$ErrorActionPreference = 'Continue'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$tmp = Join-Path $env:TEMP ('slate-hidden2-' + [guid]::NewGuid().ToString('n'))
New-Item -ItemType Directory -Force -Path $tmp | Out-Null
$pyw = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
if (-not $pyw) { $pyw = (Get-Command python.exe -ErrorAction Stop).Source }

Add-Type @'
using System;
using System.Text;
using System.Runtime.InteropServices;
public class WinEnum2 {
  public delegate bool EnumProc(IntPtr h, IntPtr l);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr l);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
}
'@
function Get-WT {
  $hs = New-Object System.Collections.Generic.List[string]
  $cb = [WinEnum2+EnumProc]{
    param($h,$l)
    if ([WinEnum2]::IsWindowVisible($h)) {
      $procId = 0
      [void][WinEnum2]::GetWindowThreadProcessId($h,[ref]$procId)
      try { $pn = (Get-Process -Id $procId -ErrorAction SilentlyContinue).ProcessName } catch { $pn = '' }
      if ($pn -eq 'WindowsTerminal') { $hs.Add(('0x{0:X}' -f $h.ToInt64())) }
    }
    return $true
  }
  [void][WinEnum2]::EnumWindows($cb, [IntPtr]::Zero)
  return $hs
}
function Kill-Timeout {
  Get-CimInstance Win32_Process -Filter "Name='cmd.exe'" | Where-Object { $_.CommandLine -like '*timeout /t 60*' } | ForEach-Object {
    Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
  }
  Get-CimInstance Win32_Process -Filter "Name='ping.exe'" | Where-Object { $_.CommandLine -like '*-n 60*' } | ForEach-Object {
    Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
  }
}
function Test-Method {
  param([string]$Label, [scriptblock]$Launch)
  Kill-Timeout
  Start-Sleep -Milliseconds 600
  $before = @(Get-WT)
  $info = & $Launch
  Start-Sleep -Seconds 2
  $after = @(Get-WT)
  $newH = $after | Where-Object { $before -notcontains $_ }
  Write-Output ("{0}: info={1} WT before={2} after={3} NEW=[{4}]" -f $Label, $info, $before.Count, $after.Count, ($newH -join ','))
  Kill-Timeout
  Start-Sleep -Milliseconds 800
}

# control M2 WMI (current stack-up way) - expect NEW window
Test-Method 'M2-WMI' {
  $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = 'cmd.exe /c timeout /t 60 /nobreak >nul'; CurrentDirectory = $tmp }
  return "pid=$($r.ProcessId)"
}

# M1 Start-Process Hidden
Test-Method 'M1-StartProcess-Hidden' {
  $p = Start-Process cmd.exe -ArgumentList '/c timeout /t 60 /nobreak >nul' -WindowStyle Hidden -PassThru
  return "pid=$($p.Id)"
}

# M3 WScript 0
Test-Method 'M3-WScript0' {
  $ws = New-Object -ComObject WScript.Shell
  $null = $ws.Run('cmd.exe /c timeout /t 60 /nobreak >nul', 0, $false)
  $c = Get-CimInstance Win32_Process -Filter "Name='cmd.exe'" | Where-Object { $_.CommandLine -like '*timeout /t 60*' } | Select-Object -First 1
  return "pid=$($c.ProcessId)"
}

# M4 pythonw CREATE_NO_WINDOW -> cmd
$py4 = @'
import os, subprocess
p = subprocess.Popen(["cmd.exe","/c","timeout","/t","60","/nobreak"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
open(os.path.splitext(__file__)[0] + ".pid", "w").write(str(p.pid))
'@
[IO.File]::WriteAllText((Join-Path $tmp 'm4.py'), $py4)
Test-Method 'M4-pythonw-CREATE_NO_WINDOW-cmd' {
  Start-Process $pyw -ArgumentList (Join-Path $tmp 'm4.py') -WindowStyle Hidden
  Start-Sleep -Milliseconds 500
  return "pid=$(Get-Content (Join-Path $tmp 'm4.pid') -ErrorAction SilentlyContinue)"
}

# M5 pythonw CREATE_NO_WINDOW -> ping (stand-in console exe direct)
$py5 = @'
import os, subprocess
here = os.path.dirname(__file__)
with open(os.path.join(here, "ping.out"), "w") as f:
    p = subprocess.Popen(["ping.exe","-n","60","127.0.0.1"], stdout=f, stderr=f, stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
open(os.path.splitext(__file__)[0] + ".pid", "w").write(str(p.pid))
'@
[IO.File]::WriteAllText((Join-Path $tmp 'm5.py'), $py5)
Test-Method 'M5-pythonw-CREATE_NO_WINDOW-ping' {
  Start-Process $pyw -ArgumentList (Join-Path $tmp 'm5.py') -WindowStyle Hidden
  Start-Sleep -Milliseconds 500
  return "pid=$(Get-Content (Join-Path $tmp 'm5.pid') -ErrorAction SilentlyContinue)"
}

# M6 pythonw without flag -> ping (expect visible, proves flag matters)
$py6 = $py5.Replace('creationflags=subprocess.CREATE_NO_WINDOW', '')
[IO.File]::WriteAllText((Join-Path $tmp 'm6.py'), $py6)
Test-Method 'M6-pythonw-NOFLAG-ping' {
  Start-Process $pyw -ArgumentList (Join-Path $tmp 'm6.py') -WindowStyle Hidden
  Start-Sleep -Milliseconds 500
  return "pid=$(Get-Content (Join-Path $tmp 'm6.pid') -ErrorAction SilentlyContinue)"
}

Write-Output 'DONE2'