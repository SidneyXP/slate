# stack-up.ps1 - поднять весь стек локального инференса одним запуском
#   1) трей llama-tray.py (pythonw, иконка в трее) - если уже жив, второй не стартует
#   2) pythonw llama-tray.py --start-stack скрыто (CREATE_NO_WINDOW) поднимает недостающее:
#        llama-server (start-engine.bat, 8082) и Slate (slate-run.bat, 8090);
#      уже слушающее подхватывается и НЕ перезапускается
#      (явный перезапуск Slate - monitor\slate-restart.ps1 или меню трея).
# Трей заводится через WMI+pythonw: pythonw - GUI-процесс без консоли (окна нет),
# WMI-родитель вне job-объекта shell - переживает закрытие любого терминала.
# (Старый путь "WMI -> cmd.exe" плодил видимые окна Windows Terminal.)
$ErrorActionPreference = "Stop"

# каталог установки - папка этого скрипта (InstallDir может быть любым)
$trayScript = Join-Path $PSScriptRoot 'llama-tray.py'

function Test-Port([int]$port) {
  (Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue) -ne $null
}
function Get-PortOwner([int]$port) {
  # владелец LISTENING-порта: PID + имя + cmdline + путь (CIM), иначе $null
  $c = Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue | Select-Object -First 1
  if (-not $c) { return $null }
  $procId = $c.OwningProcess
  $name = ''; $cmd = ''; $path = ''
  try { $p = Get-Process -Id $procId -ErrorAction Stop; $name = $p.ProcessName; $path = $p.Path } catch { }
  try { $cmd = (Get-CimInstance Win32_Process -Filter "ProcessId=$procId" -ErrorAction Stop).CommandLine } catch { }
  return [pscustomobject]@{ Pid = $procId; Name = $name; Cmd = $cmd; Path = $path }
}
function Test-OwnListener($owner, [string]$kind) {
  # свой ли слушатель: llama-server.exe / python со slate.py из папки этого скрипта.
  # Чужой процесс на нашем порту не трогаем и «поднятым стеком» не считаем.
  if (-not $owner) { return $false }
  $dir = $PSScriptRoot
  if ($kind -eq 'engine') {
    if ($owner.Name -notlike 'llama-server*') { return $false }
    if ($owner.Path -and $owner.Path.StartsWith($dir, [StringComparison]::OrdinalIgnoreCase)) { return $true }
    return ($owner.Cmd -like "*$dir*")
  }
  if ($owner.Name -notlike 'python*') { return $false }
  if ($owner.Cmd -notlike '*slate.py*') { return $false }
  if ($owner.Cmd -like "*$dir*") { return $true }
  # относительный запуск (slate-run.bat: python -u slate.py из monitor):
  # интерпретатор из python.path + наш monitor\slate.py
  $pp = Join-Path $dir 'python.path'
  if ((Test-Path $pp) -and (Test-Path (Join-Path $dir 'monitor\slate.py'))) {
    $py = (Get-Content -LiteralPath $pp -Raw).Trim()
    if ($py -and $owner.Cmd -like "*$(Split-Path $py)*") { return $true }
  }
  return $false
}
function Resolve-PythonW {
  # Порядок: LLAMA_PYTHONW -> python.path (его пишет установщик) -> pythonw рядом
  # с python из PATH -> pythonw из PATH. C:\Python315 больше не приоритет:
  # на другой машине такого пути нет.
  if ($env:LLAMA_PYTHONW -and (Test-Path $env:LLAMA_PYTHONW)) { return $env:LLAMA_PYTHONW }
  $pp = Join-Path $PSScriptRoot 'python.path'
  if (Test-Path $pp) {
    $fromFile = (Get-Content -LiteralPath $pp -Raw).Trim()
    if ($fromFile -and (Test-Path $fromFile)) { return $fromFile }
  }
  $py = Get-Command python -ErrorAction SilentlyContinue | Where-Object { $_.Source -notmatch 'WindowsApps' } | Select-Object -First 1
  if ($py) {
    $cand = Join-Path (Split-Path $py.Source) 'pythonw.exe'
    if (Test-Path $cand) { return $cand }
  }
  $pw = Get-Command pythonw -ErrorAction SilentlyContinue | Where-Object { $_.Source -notmatch 'WindowsApps' } | Select-Object -First 1
  if ($pw) { return $pw.Source }
  throw 'pythonw.exe не найден: установите Python 3.12+ с python.org или задайте LLAMA_PYTHONW=<путь>'
}
function Start-TrayHidden {
  # --no-autostart-stack: трей только обеспечивает иконку; старт стека делает
  # отдельный --start-stack ниже. Иначе при уже запущенном трее вторая копия
  # выходит по mutex, а при новом трее оба процесса могли бы стартовать стек.
  $cmdline = '"{0}" "{1}" --no-autostart-stack' -f (Resolve-PythonW), $trayScript
  $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $cmdline; CurrentDirectory = $PSScriptRoot }
  if ($r.ReturnValue -ne 0) { throw "не удалось запустить трей '$cmdline' (ReturnValue=$($r.ReturnValue))" }
  return $r.ProcessId
}
function Start-StackHidden {
  $cmdline = '"{0}" "{1}" --start-stack' -f (Resolve-PythonW), $trayScript
  $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $cmdline; CurrentDirectory = $PSScriptRoot }
  if ($r.ReturnValue -ne 0) { throw "не удалось запустить стек '$cmdline' (ReturnValue=$($r.ReturnValue))" }
  return $r.ProcessId
}

# --- трей (поднимает недостающие сервисы скрыто) ---
# «стек уже слушает» - только если владельцы портов НАШИ (чужие не трогаем)
$engineOwner = Get-PortOwner 8082
$slateOwner = Get-PortOwner 8090
$engineOwn = (Test-Port 8082) -and (Test-OwnListener $engineOwner 'engine')
$slateOwn = (Test-Port 8090) -and (Test-OwnListener $slateOwner 'slate')
if ((Test-Port 8082) -and -not $engineOwn) {
  Write-Host "порт 8082 занят чужим процессом ($($engineOwner.Name), pid $($engineOwner.Pid)) - не трогаю" -ForegroundColor Yellow
}
if ((Test-Port 8090) -and -not $slateOwn) {
  Write-Host "порт 8090 занят чужим процессом ($($slateOwner.Name), pid $($slateOwner.Pid)) - не трогаю" -ForegroundColor Yellow
}
if ($engineOwn -and $slateOwn) {
  Write-Host "стек уже слушает 8082+8090 - подхватываю трей без перезапуска" -ForegroundColor DarkGray
} else {
  Write-Host "поднимаю стек через трей (скрыто, иконка в трее)..."
}
$pidTray = Start-TrayHidden
Write-Host "трей: pythonw pid $pidTray (второй экземпляр сам выйдет по mutex)"
$pidStack = Start-StackHidden
Write-Host "старт стека: pythonw pid $pidStack (поднимет только недостающее)"

# --- ждём llama-server (чужой порт не опрашиваем: /health ответил бы чужой сервис) ---
if ((Test-Port 8082) -and -not $engineOwn) {
  Write-Host "движок: порт 8082 занят чужим процессом - ожидание /health пропущено" -ForegroundColor Yellow
} else {
  $ok = $false
  for ($i = 1; $i -le 90; $i++) {
    try {
      $h = (Invoke-RestMethod "http://127.0.0.1:8082/health" -TimeoutSec 5)
      if ($h.status -eq "ok") { $ok = $true; break }
    } catch { }
    if ($i -lt 90) { Start-Sleep -Seconds 4 }
  }
  if ($ok) { Write-Host "движок готов (8082)" -ForegroundColor Green } else { Write-Host "движок не поднялся - смотри $(Join-Path $PSScriptRoot 'logs\server.log') и tray.log" -ForegroundColor Red }
}

# --- ждём Slate (чужой порт не опрашиваем) ---
if ((Test-Port 8090) -and -not $slateOwn) {
  Write-Host "Slate: порт 8090 занят чужим процессом - ожидание /api/state пропущено" -ForegroundColor Yellow
} else {
  for ($i = 1; $i -le 20; $i++) {
    Start-Sleep -Milliseconds 700
    try { Invoke-RestMethod "http://127.0.0.1:8090/api/state" -TimeoutSec 3 | Out-Null; break } catch { }
  }
}
Write-Host "Slate: http://127.0.0.1:8090/  (иконка трея - рядом с часами)" -ForegroundColor Green
Write-Host "     http://127.0.0.1:8090/api-monitor - история запросов" -ForegroundColor DarkGray
