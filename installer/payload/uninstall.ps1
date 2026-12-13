#Requires -Version 5.1
<#
uninstall.ps1 - откат пакета "Slate" (см. install.ps1).

По умолчанию:
  - удаляет ярлыки (Рабочий стол + меню Пуск) и автозапуск из Startup;
  - останавливает процесс трея (pythonw llama-tray.py);
  - НЕ останавливает llama-server/Slate и НЕ удаляет файлы в C:\llama:
    llama.cpp, модели и логи - не собственность этого пакета.

Опции:
  -StopStack    дополнительно остановить llama-server (:8082) и Slate (:8090)
                (порты можно задать: -SlatePort 8090 -EnginePort 8082)
  -RemoveFiles  дополнительно удалить llama-tray.py/.vbs/.ico из -InstallDir
                (stack-up.ps1 и slate-restart.ps1 остаются; вернуть старые
                 версии можно из бэкапов .<дата-время> рядом с ними)
#>
param(
  [string]$InstallDir = $env:SLATE_HOME,
  [int]$SlatePort = 8090,
  [int]$EnginePort = 8082,
  [switch]$StopStack,
  [switch]$RemoveFiles
)
$ErrorActionPreference = 'Stop'

# эту копию install-core кладёт в корень InstallDir: без параметра и без
# SLATE_HOME откатываем свой каталог (мастер вызывает installer\uninstall.ps1
# с явным -InstallDir, см. llama-stack.iss [UninstallRun])
if (-not $InstallDir) { $InstallDir = $PSScriptRoot }

function Remove-IfExists([string]$Path, [string]$Label) {
  if (Test-Path $Path) {
    Remove-Item -LiteralPath $Path -Force
    Write-Host "удалено ($Label): $Path"
  } else {
    Write-Host "уже нет ($Label): $Path"
  }
}

function Resolve-PythonW {
  $fromFile = Join-Path $InstallDir 'python.path'
  if (Test-Path $fromFile) {
    $p = (Get-Content -LiteralPath $fromFile -Raw).Trim()
    if ($p -and (Test-Path $p)) { return $p }
  }
  if ($env:LLAMA_PYTHONW -and (Test-Path $env:LLAMA_PYTHONW)) { return $env:LLAMA_PYTHONW }
  $py = Get-Command python -ErrorAction SilentlyContinue | Where-Object { $_.Source -notlike '*\WindowsApps\*' } | Select-Object -First 1
  if ($py) {
    $cand = Join-Path (Split-Path $py.Source) 'pythonw.exe'
    if (Test-Path $cand) { return $cand }
  }
  $pw = Get-Command pythonw -ErrorAction SilentlyContinue | Where-Object { $_.Source -notlike '*\WindowsApps\*' } | Select-Object -First 1
  if ($pw) { return $pw.Source }
  throw "pythonw не найден - не могу выполнить --stop-stack. Останови порты $SlatePort/$EnginePort вручную."
}

Write-Host "== Slate: удаление (InstallDir=$InstallDir) =="

$trayScript = Join-Path $InstallDir 'llama-tray.py'
if ($StopStack) {
  if (-not (Test-Path $trayScript)) { throw "нет $trayScript - нечем выполнять --stop-stack" }
  $pythonW = Resolve-PythonW
  $cmdline = '"{0}" "{1}" --stop-stack' -f $pythonW, $trayScript
  $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $cmdline; CurrentDirectory = $InstallDir }
  if ($r.ReturnValue -ne 0) { throw "остановка стека не запустилась (WMI ReturnValue=$($r.ReturnValue))" }
  Write-Host "останавливаю стек через tray --stop-stack (pythonw pid $($r.ProcessId))..."
  for ($i = 1; $i -le 20; $i++) {
    $busy = Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object { $_.LocalPort -in @($SlatePort, $EnginePort) }
    if (-not $busy) { break }
    Start-Sleep -Milliseconds 500
  }
  Write-Host "стек остановлен (порты $SlatePort/$EnginePort свободны)" -ForegroundColor Green
}

# процесс трея (иконка в трее) - только долговременный pythonw с нашим скриптом
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" |
  Where-Object { $_.CommandLine -like '*llama-tray.py*' } |
  ForEach-Object {
    Write-Host "останавливаю трей pid $($_.ProcessId)"
    Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
  }

Remove-IfExists (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Slate.lnk') 'ярлык на Рабочем столе'
Remove-IfExists (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Llama Stack.lnk') 'старый ярлык на Рабочем столе'
$startFile = Join-Path ([Environment]::GetFolderPath('Programs')) 'Slate\Slate.lnk'
Remove-IfExists $startFile 'ярлык в меню Пуск'
$legacyStart = Join-Path ([Environment]::GetFolderPath('Programs')) 'Llama Stack\Llama Stack.lnk'
Remove-IfExists $legacyStart 'старый ярлык в меню Пуск'
$startDir = Split-Path $startFile
if ((Test-Path $startDir) -and -not (Get-ChildItem $startDir -ErrorAction SilentlyContinue)) {
  Remove-Item -LiteralPath $startDir -Force
  Write-Host "удалена пустая папка меню Пуск: $startDir"
}
Remove-IfExists (Join-Path ([Environment]::GetFolderPath('Startup')) 'llama-tray.vbs') 'автозапуск'

if ($RemoveFiles) {
  foreach ($f in @('llama-tray.py', 'llama-tray.vbs', 'llama-tray.ico')) {
    Remove-IfExists (Join-Path $InstallDir $f) 'файл пакета'
  }
  Write-Host 'stack-up.ps1 и monitor\slate-restart.ps1 оставлены (бэкапы .<дата-время> рядом - верни ими старые версии при желании)'
} else {
  Write-Host "файлы в $InstallDir оставлены; для полного удаления пакета запусти uninstall.ps1 -RemoveFiles"
}
if (-not $StopStack) {
  Write-Host 'ВНИМАНИЕ: llama-server/Slate не останавливались и продолжают работать в фоне без трея. Для остановки: uninstall.ps1 -StopStack'
}
Write-Host '== Готово. =='
