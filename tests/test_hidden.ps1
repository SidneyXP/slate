$ErrorActionPreference = 'Continue'
$tmp = Join-Path $env:TEMP ('slate-hidden-' + [guid]::NewGuid().ToString('n'))
New-Item -ItemType Directory -Force -Path $tmp | Out-Null
$pyw = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
if (-not $pyw) { $pyw = (Get-Command python.exe -ErrorAction Stop).Source }

function Show-Proc {
  param([string]$Label, [int]$Id)
  Start-Sleep -Milliseconds 800
  $p = Get-Process -Id $Id -ErrorAction SilentlyContinue
  if ($null -eq $p) { Write-Output "$Label pid=$Id NOT RUNNING"; return }
  Write-Output ("{0} pid={1} MainWindowHandle={2} MainWindowTitle='{3}'" -f $Label, $Id, $p.MainWindowHandle, $p.MainWindowTitle)
}

# Method 1: Start-Process -WindowStyle Hidden
try {
  $p1 = Start-Process cmd.exe -ArgumentList '/c timeout /t 20 /nobreak >nul' -WindowStyle Hidden -PassThru
  Show-Proc 'M1 Start-Process-Hidden cmd' $p1.Id
  Stop-Process -Id $p1.Id -Force -ErrorAction SilentlyContinue
} catch { Write-Output "M1 FAIL $_" }

# Method 2: WMI Win32_Process.Create (current stack-up.ps1 way)
try {
  $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = 'cmd.exe /c timeout /t 20 /nobreak >nul'; CurrentDirectory = $tmp }
  Show-Proc 'M2 WMI cmd' $r.ProcessId
  Stop-Process -Id $r.ProcessId -Force -ErrorAction SilentlyContinue
} catch { Write-Output "M2 FAIL $_" }

# Method 3: WScript.Shell.Run hidden (0)
try {
  $ws = New-Object -ComObject WScript.Shell
  $ret = $ws.Run('cmd.exe /c timeout /t 20 /nobreak >nul', 0, $false)
  Start-Sleep -Milliseconds 800
  $c = Get-CimInstance Win32_Process -Filter "Name='cmd.exe'" | Where-Object { $_.CommandLine -like '*timeout /t 20*' } | Select-Object -First 1
  if ($c) { Show-Proc 'M3 WScript-Hidden cmd' $c.ProcessId; Stop-Process -Id $c.ProcessId -Force -ErrorAction SilentlyContinue }
  else { Write-Output 'M3 cmd not found' }
} catch { Write-Output "M3 FAIL $_" }

# Method 4: pythonw + CREATE_NO_WINDOW launching cmd
try {
  $py = @'
import os, subprocess, time
flags = subprocess.CREATE_NO_WINDOW
out = open(os.path.join(os.path.dirname(__file__), "m4.out"), "w")
p = subprocess.Popen(["cmd.exe","/c","timeout","/t","20","/nobreak"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags, text=True)
out.write(str(p.pid)); out.close()
'@
  $tmpPy = Join-Path $tmp 'test_hidden.py'
  [IO.File]::WriteAllText($tmpPy, $py)
  &  $tmpPy
  Start-Sleep -Milliseconds 500
  $pid4 = [int](Get-Content (Join-Path $tmp 'm4.out'))
  Show-Proc 'M4 pythonw CREATE_NO_WINDOW cmd' $pid4
  Stop-Process -Id $pid4 -Force -ErrorAction SilentlyContinue
} catch { Write-Output "M4 FAIL $_" }

# Method 5: pythonw launching a console exe directly (ping as stand-in for llama-server)
try {
  $py2 = @'
import os, subprocess
here = os.path.dirname(__file__)
out = open(os.path.join(here, "ping.out"), "w")
p = subprocess.Popen(["ping.exe","-n","30","127.0.0.1"], stdout=out, stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
open(os.path.join(here, "m5.out"), "w").write(str(p.pid))
'@
  $tmp2 = Join-Path $tmp 'test_hidden2.py'
  [IO.File]::WriteAllText($tmp2, $py2)
  &  $tmp2
  Start-Sleep -Milliseconds 500
  $pid5 = [int](Get-Content (Join-Path $tmp 'm5.out'))
  Show-Proc 'M5 pythonw CREATE_NO_WINDOW ping' $pid5
  Stop-Process -Id $pid5 -Force -ErrorAction SilentlyContinue
} catch { Write-Output "M5 FAIL $_" }

Write-Output 'DONE'