# slate-restart.ps1 - перезапуск Slate скрыто (без окна cmd), вне дерева
# процессов вызывающей shell-сессии: WMI -> pythonw llama-tray.py --restart-slate.
# pythonw не имеет консоли, а tray-режим меняет только владельца порта 8090
# (CREATE_NO_WINDOW), поэтому новое окно Windows Terminal не появляется.
$ErrorActionPreference = "Stop"

# каталог установки: скрипт лежит в корне InstallDir или в monitor\ -
# определяем по наличию llama-tray.py (InstallDir может быть любым)
$homeDir = $PSScriptRoot
if (-not (Test-Path (Join-Path $homeDir 'llama-tray.py'))) { $homeDir = Split-Path $homeDir -Parent }

$oldOwner = (Get-NetTCPConnection -State Listen -LocalPort 8090 -ErrorAction SilentlyContinue | Select-Object -First 1).OwningProcess
if ($oldOwner) { Write-Output ("stop slate pid " + $oldOwner + " (через tray --restart-slate)") }

$pythonw = $env:LLAMA_PYTHONW
if (-not $pythonw -or -not (Test-Path $pythonw)) {
  $pythonw = $null
  # python.path пишет установщик: <InstallDir>\python.path
  $pp = Join-Path $homeDir 'python.path'
  if (Test-Path $pp) {
    $fromFile = (Get-Content -LiteralPath $pp -Raw).Trim()
    if ($fromFile -and (Test-Path $fromFile)) { $pythonw = $fromFile }
  }
  if (-not $pythonw) {
    $py = Get-Command python -ErrorAction SilentlyContinue | Where-Object { $_.Source -notmatch 'WindowsApps' } | Select-Object -First 1
    if ($py) {
      $cand = Join-Path (Split-Path $py.Source) 'pythonw.exe'
      if (Test-Path $cand) { $pythonw = $cand }
    }
  }
  if (-not $pythonw) {
    $pw = Get-Command pythonw -ErrorAction SilentlyContinue | Where-Object { $_.Source -notmatch 'WindowsApps' } | Select-Object -First 1
    if ($pw) { $pythonw = $pw.Source }
  }
}
if (-not $pythonw) { throw 'pythonw.exe не найден: установите Python 3.12+ с python.org или задайте LLAMA_PYTHONW=<путь>' }
$cmdline = '"{0}" "{1}" --restart-slate' -f $pythonw, (Join-Path $homeDir 'llama-tray.py')
$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
  CommandLine = $cmdline; CurrentDirectory = $homeDir
}
if ($r.ReturnValue -ne 0) { throw "не удалось запустить перезапуск Slate (ReturnValue=$($r.ReturnValue))" }
Write-Output ("start: ReturnValue=" + $r.ReturnValue + " pythonw pid=" + $r.ProcessId)

foreach ($i in 1..30) {
  Start-Sleep -Milliseconds 500
  $owner = (Get-NetTCPConnection -State Listen -LocalPort 8090 -ErrorAction SilentlyContinue | Select-Object -First 1).OwningProcess
  if ($oldOwner -and $owner -eq $oldOwner) { continue }   # ещё старый Slate
  try {
    $s = Invoke-RestMethod "http://127.0.0.1:8090/api/state" -TimeoutSec 3
    Write-Output ("up after " + $i + " tries; owner pid=" + $owner + "; state=" + $s.live.state)
    break
  } catch { }
}
