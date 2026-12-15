#Requires -Version 5.1
<#
install.ps1 - установщик пакета "Slate" (скрытый запуск llama-server + панель).

Что делает:
  1) находит Python: -PythonExe -> py -3 -> python.exe из PATH (заглушка
     WindowsApps отбрасывается). Проверяет версию (3.12+) и разрядность (64),
     путь пишет в <InstallDir>\python.path
  2) ставит зависимости трея и панели: pystray pillow psutil pynvml nvidia-ml-py
  3) проверяет порты: -SlatePort (по умолчанию 8090) и -EnginePort (8082).
     Занятый порт чужого процесса не отбирается: установщик показывает владельца
     (pid, процесс) и берёт свободный (-AutoPort) или спрашивает пользователя.
     Свои процессы (llama-server из <InstallDir>\bin, python со slate.py или
     llama-tray.py) конфликтом не считаются
  4) создаёт <InstallDir>\api.key, если его нет (64 символа, только чтение для
     пользователя). Существующий ключ не перезаписывается
  5) копирует payload в -InstallDir (по умолчанию C:\llama) и прописывает в
     скопированные файлы выбранные порты: llama-tray.py, monitor\slate.py,
     monitor\slate-restart.ps1, stack-up.ps1, monitor\slate-run.bat,
     monitor\smoke_pages.py. Существующие файлы с другим содержимым сначала
     бэкапятся суффиксом .<дата-время>
  6) создаёт ярлыки (Рабочий стол, меню Пуск) и, с -WithAutostart, автозапуск
  7) шаг подбора модели: план по железу и локальным GGUF; замер - только с
     -Benchmark или «y»; запись в start-engine.bat - только с -ApplyModel или «y»
  8) по умолчанию запускает трей скрыто (WMI -> pythonw) и поднимает стек

bat не переписывается без -FixBat: с ним установщик правит --port движка и
--cors-origins под Slate (бэкап делается). Модель, квант, --n-cpu-moe и прочее
в bat не трогаются никогда - это делает slate_setup.py --write.

Параметры: -InstallDir C:\llama | -PythonExe PATH | -SlatePort 8090 | -EnginePort 8082
           -AutoPort | -WhatIf | -NoLaunch | -NoShortcuts | -WithAutostart
           -Mode balanced|speed|quality | -SkipModelSetup | -Benchmark | -ApplyModel
           -FixBat | -RotateApiKey
Откат: uninstall.ps1 в этой же папке.
#>
param(
  [string]$InstallDir = 'C:\llama',
  [string]$PythonExe = '',
  [int]$SlatePort = 8090,
  [int]$EnginePort = 8082,
  [switch]$AutoPort,
  [switch]$WhatIf,
  [switch]$NoLaunch,
  [switch]$NoShortcuts,
  [switch]$WithAutostart,
  [ValidateSet('balanced', 'speed', 'quality')][string]$Mode = 'balanced',
  [switch]$SkipModelSetup,
  [switch]$Benchmark,
  [switch]$ApplyModel,
  [switch]$FixBat,
  [switch]$RotateApiKey,
  [switch]$NoPrompt
)
$ErrorActionPreference = 'Stop'
$script:NoPrompt = $NoPrompt.IsPresent

$BAT = Join-Path $InstallDir 'start-engine.bat'
$ApiKeyPath = Join-Path $InstallDir 'api.key'
$PythonPathFile = Join-Path $InstallDir 'python.path'

function Write-Step([string]$Text) { Write-Host ''; Write-Host "== $Text ==" -ForegroundColor Cyan }

# ---------------------------------------------------------------- Python
function Invoke-Native([string]$Exe, [string[]]$Arguments) {
  # нативные программы пишут прогресс/предупреждения в stderr; при
  # ErrorActionPreference='Stop' PowerShell 5.1 превращает это в исключение,
  # поэтому на время вызова глушим его и смотрим только код возврата
  $saved = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try {
    & $Exe @Arguments 2>&1 | Out-Null
    return $LASTEXITCODE
  } finally {
    $ErrorActionPreference = $saved
  }
}

function Test-PythonExe([string]$Exe) {
  if (-not $Exe -or -not (Test-Path $Exe)) { return $null }
  if ($Exe -like '*\WindowsApps\*') { return $null }
  $saved = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try {
    $info = & $Exe -c "import sys,struct;print('%d.%d %d' % (sys.version_info[0], sys.version_info[1], struct.calcsize('P')*8))" 2>$null
    $code = $LASTEXITCODE
  } finally {
    $ErrorActionPreference = $saved
  }
  if ($code -ne 0 -or -not $info) { return $null }
  $parts = ($info -split ' ')
  $ver = [version]$parts[0]
  $bits = [int]$parts[1]
  return [pscustomobject]@{ Path = $Exe; Version = $ver; Bits = $bits }
}

function Invoke-PythonVisible([string]$Exe, [string[]]$Arguments) {
  # вывод показываем пользователю, но в возвращаемое значение он не попадает
  # (иначе массив строк сравнивался бы с кодом возврата); stderr python не должен валить установку
  $saved = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try {
    & $Exe @Arguments | Out-Host
    return $LASTEXITCODE
  } finally {
    $ErrorActionPreference = $saved
  }
}

function Resolve-Python {
  if ($PythonExe) {
    $r = Test-PythonExe $PythonExe
    if (-not $r) { throw "указанный -PythonExe не запускается или это заглушка магазина: $PythonExe" }
    return $r
  }
  $tried = @()
  $py = Get-Command py -ErrorAction SilentlyContinue
  if ($py) {
    $saved = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try { $fromPy = & $py.Source -3 -c "import sys;print(sys.executable)" 2>$null } finally { $ErrorActionPreference = $saved }
    if ($fromPy) {
      $r = Test-PythonExe $fromPy.Trim()
      if ($r) { return $r }
    }
    $tried += 'py -3'
  }
  foreach ($cand in @(
      (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python313\python.exe'),
      (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'),
      'C:\Python313\python.exe',
      'C:\Python312\python.exe')) {
    $r = Test-PythonExe $cand
    if ($r) { return $r }
  }
  foreach ($c in @(Get-Command python -All -ErrorAction SilentlyContinue)) {
    if ($c.Source -like '*\WindowsApps\*') { $tried += "отброшена заглушка $($c.Source)"; continue }
    $r = Test-PythonExe $c.Source
    if ($r) { return $r }
  }
  $msg = 'Python 3.12+ (64-bit) не найден.'
  if ($tried) { $msg += " Проверено: " + ($tried -join '; ') }
  $msg += " Поставьте: winget install Python.Python.3.13 (или python.org), затем повторите установку."
  throw $msg
}

function Get-PythonW([string]$Exe) {
  $w = Join-Path (Split-Path $Exe) 'pythonw.exe'
  if (Test-Path $w) { return $w }
  $cmd = Get-Command pythonw -ErrorAction SilentlyContinue | Where-Object { $_.Source -notlike '*\WindowsApps\*' } | Select-Object -First 1
  if ($cmd) { return $cmd.Source }
  Write-Warning 'pythonw.exe рядом не найден, трей запустится через python.exe (может мелькнуть консоль)'
  return $Exe
}

function Ensure-Packages([string]$Exe) {
  $need = @('pystray', 'PIL', 'psutil', 'pynvml')
  $import = ($need | ForEach-Object { "import $_" }) -join '; '
  if ((Invoke-Native $Exe @('-c', $import)) -eq 0) { Write-Host "зависимости уже стоят для $Exe"; return }
  Write-Host 'Ставлю зависимости: pip install --user pystray pillow psutil pynvml nvidia-ml-py ...'
  $code = Invoke-Native $Exe @('-m', 'pip', 'install', '--user', 'pystray', 'pillow', 'psutil', 'pynvml', 'nvidia-ml-py')
  if ($code -ne 0) { throw "pip install провалился (код $code). Сеть/индекс пакетов недоступны?" }
  if ((Invoke-Native $Exe @('-c', $import)) -ne 0) {
    throw 'пакеты установились, но не импортируются - проверь pip install --user в этом интерпретаторе.'
  }
  Write-Host '  зависимости установлены'
}

# ---------------------------------------------------------------- порты
function Get-PortOwner([int]$Port) {
  $c = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue | Select-Object -First 1
  if (-not $c) { return $null }
  $proc = Get-Process -Id $c.OwningProcess -ErrorAction SilentlyContinue
  $cl = ''
  try { $cl = (Get-CimInstance Win32_Process -Filter "ProcessId=$($c.OwningProcess)" -ErrorAction Stop).CommandLine } catch { }
  return [pscustomobject]@{ Port = $Port; Pid = $c.OwningProcess; Name = $(if ($proc) { $proc.ProcessName } else { '?' })
                           Path = $(if ($proc) { $proc.Path } else { '' }); Cmd = $cl }
}

# свой ли это процесс: движок из <InstallDir>\bin или python со slate.py/llama-tray.py из <InstallDir>
function Test-OwnListener($Owner, [string]$Kind, [string]$Dir) {
  if (-not $Owner) { return $false }
  if ($Kind -eq 'engine') {
    return ($Owner.Name -like 'llama-server*') -and $Owner.Path -and
           $Owner.Path.StartsWith($Dir, [StringComparison]::OrdinalIgnoreCase)
  }
  if ($Owner.Name -notlike 'python*') { return $false }
  $cmd = $Owner.Cmd
  if (-not $cmd) { return $false }
  # абсолютный путь в командной строке - самый надёжный признак
  if (($cmd -like '*slate.py*' -or $cmd -like '*llama-tray.py*') -and $cmd -like "*$Dir*") { return $true }
  # slate-run.bat запускает `python -u slate.py` с рабочим каталогом <InstallDir>\monitor,
  # поэтому путь в командной строке относительный. Тогда верим имени скрипта, но только
  # если такой скрипт действительно лежит в <InstallDir> - иначе это чужой проект
  if ($cmd -like '*slate.py*' -and (Test-Path (Join-Path $Dir 'monitor\slate.py'))) { return $true }
  if ($cmd -like '*llama-tray.py*' -and (Test-Path (Join-Path $Dir 'llama-tray.py'))) { return $true }
  return $false
}

function Find-FreePort([int]$From = 8080, [int]$To = 8099, [int[]]$Avoid = @()) {
  for ($p = $From; $p -le $To; $p++) {
    if ($Avoid -contains $p) { continue }
    if (-not (Get-PortOwner $p)) { return $p }
  }
  return 0
}

function Resolve-OnePort([int]$Port, [string]$Kind, [string]$Title, [int[]]$Avoid) {
  $owner = Get-PortOwner $Port
  if (-not $owner) { Write-Host "  $Title :$Port свободен"; return $Port }
  if (Test-OwnListener $owner $Kind $InstallDir) {
    Write-Host "  $Title :$Port занят нашим процессом ($($owner.Name), pid $($owner.Pid)) - это нормально"
    return $Port
  }
  $who = "$($owner.Name) (pid $($owner.Pid))" + $(if ($owner.Path) { " $($owner.Path)" } else { '' })
  Write-Warning "  $Title :$Port занят чужим процессом: $who"
  $free = Find-FreePort -Avoid ($Avoid + $Port)
  if ($AutoPort) {
    if (-not $free) { throw "нет свободного порта в 8080-8099 для $Title" }
    Write-Host "  -> -AutoPort: беру свободный $free" -ForegroundColor Yellow
    return $free
  }
  if (-not $script:NoPrompt -and [Environment]::UserInteractive) {
    $answer = Read-Host "  Взять :$free вместо :$Port? [y/N] (или введите номер порта)"
    if ($answer -match '^\d+$') {
      $chosen = [int]$answer
      $busy = Get-PortOwner $chosen
      if ($busy) { throw "порт $chosen тоже занят ($($busy.Name), pid $($busy.Pid))" }
      return $chosen
    }
    if ($answer -match '^(y|д|yes|да)$') { return $free }
  }
  throw "$Title :$Port занят ($who). Укажите свободный: -$(if ($Kind -eq 'engine') {'EnginePort'} else {'SlatePort'}) <номер> или -AutoPort."
}

# ---------------------------------------------------------------- api.key
function New-ApiKey([string]$Path) {
  $bytes = New-Object byte[] 48
  [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
  $key = [Convert]::ToBase64String($bytes).Replace('+', '-').Replace('/', '_').TrimEnd('=')
  [IO.File]::WriteAllText($Path, $key + "`n", (New-Object Text.UTF8Encoding($false)))
  try {
    & icacls $Path /inheritance:r /grant:r "$($env:USERNAME):(R)" | Out-Null
  } catch {
    Write-Warning "не удалось сузить права на $Path (ключ всё равно создан)"
  }
  Write-Host "  api.key создан: $Path ($($key.Length) символов, права: только чтение для $env:USERNAME)"
}

# ---------------------------------------------------------------- копии и порты
function Copy-WithBackup([string]$Source, [string]$Dest) {
  $srcFull = [IO.Path]::GetFullPath($Source)
  $dstFull = [IO.Path]::GetFullPath($Dest)
  if ($srcFull -eq $dstFull) { Write-Host "уже на месте: $Dest"; return }
  New-Item -ItemType Directory -Force -Path (Split-Path $dstFull) | Out-Null
  if (Test-Path $dstFull) {
    $same = (Get-FileHash $srcFull).Hash -eq (Get-FileHash $dstFull).Hash
    if ($same) { Write-Host "без изменений: $Dest"; return }
    $backup = "$dstFull." + (Get-Date -Format 'yyyyMMdd-HHmmss')
    Copy-Item -LiteralPath $dstFull -Destination $backup
    Write-Host "бэкап старого файла: $backup"
  }
  Copy-Item -LiteralPath $srcFull -Destination $dstFull -Force
  Write-Host "установлен: $Dest"
}

# порты, которые сейчас прописаны в файле: читаем из маркеров, а не из констант установщика,
# поэтому payload может приехать с любым значением по умолчанию (8080 или 8090)
function Get-FilePorts([string]$Path) {
  $res = [pscustomobject]@{ Slate = 0; Engine = 0 }
  if (-not (Test-Path $Path)) { return $res }
  $text = [IO.File]::ReadAllText($Path, [Text.Encoding]::UTF8)
  $m = [regex]::Match($text, '(?m)^\s*SLATE_PORT\s*=\s*(\d+)')
  if ($m.Success) { $res.Slate = [int]$m.Groups[1].Value }
  $m = [regex]::Match($text, '(?m)^\s*LLAMA_PORT\s*=\s*(\d+)')
  if ($m.Success) { $res.Engine = [int]$m.Groups[1].Value }
  if (-not $res.Slate) {
    $m = [regex]::Match($text, '"listen_port"\s*:\s*(\d+)')
    if ($m.Success) { $res.Slate = [int]$m.Groups[1].Value }
  }
  if (-not $res.Engine) {
    $m = [regex]::Match($text, '"upstream_port"\s*:\s*(\d+)')
    if ($m.Success) { $res.Engine = [int]$m.Groups[1].Value }
  }
  return $res
}

function Set-FilePorts([string]$Path, [int]$OldSlate, [int]$OldEngine, [int]$NewSlate, [int]$NewEngine) {
  if (-not (Test-Path $Path)) { return $false }
  if ($OldSlate -le 0 -and $OldEngine -le 0) { return $false }
  $raw = [IO.File]::ReadAllBytes($Path)
  $hasBom = ($raw.Length -ge 3 -and $raw[0] -eq 0xEF -and $raw[1] -eq 0xBB -and $raw[2] -eq 0xBF)
  $text = [Text.Encoding]::UTF8.GetString($raw)
  if ($hasBom -and $text.Length -gt 0 -and $text[0] -eq [char]0xFEFF) { $text = $text.Substring(1) }
  $orig = $text
  # сначала в маркеры, потом в новые числа: иначе 8090->8082 и 8082->X перекраивали бы друг друга
  if ($OldSlate -gt 0) { $text = [regex]::Replace($text, "(?<!\d)$OldSlate(?!\d)", '{{SLATE_PORT}}') }
  if ($OldEngine -gt 0) { $text = [regex]::Replace($text, "(?<!\d)$OldEngine(?!\d)", '{{ENGINE_PORT}}') }
  $text = $text.Replace('{{SLATE_PORT}}', [string]$NewSlate).Replace('{{ENGINE_PORT}}', [string]$NewEngine)
  if ($text -eq $orig) { return $false }
  $backup = "$Path." + (Get-Date -Format 'yyyyMMdd-HHmmss')
  Copy-Item -LiteralPath $Path -Destination $backup
  [IO.File]::WriteAllText($Path, $text, (New-Object Text.UTF8Encoding($hasBom)))
  Write-Host "порты прописаны: $Path (бэкап $(Split-Path $backup -Leaf))"
  return $true
}

function Set-BatPorts([string]$Path, [int]$EnginePort, [int]$SlatePort) {
  if (-not (Test-Path $Path)) { return }
  $bytes = [IO.File]::ReadAllBytes($Path)
  # bat бывает в UTF-8 (его писала панель) и в cp1251 (исходный с другой машины):
  # строгий UTF-8 даёт однозначный ответ, иначе читаем как cp1251 и так же пишем
  $hasBom = ($bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF)
  $strict = New-Object Text.UTF8Encoding($false, $true)
  try {
    $text = $strict.GetString($bytes)
    if ($hasBom -and $text.Length -gt 0 -and $text[0] -eq [char]0xFEFF) { $text = $text.Substring(1) }
    $enc = New-Object Text.UTF8Encoding($hasBom)
    $codec = 'utf-8'
  } catch {
    $enc = [Text.Encoding]::GetEncoding(1251)
    $text = $enc.GetString($bytes)
    $codec = 'cp1251'
  }
  $orig = $text
  $text = [regex]::Replace($text, '(?m)^(\s*--port\s+)\d+', "`${1}$EnginePort")
  $text = [regex]::Replace($text, '(--cors-origins\s+)[^\r\n^]+', "`${1}http://127.0.0.1:$SlatePort,http://localhost:$SlatePort ")
  if ($text -eq $orig) { Write-Host '  bat: порт движка и CORS уже совпадают, правка не нужна'; return }
  $backup = "$Path." + (Get-Date -Format 'yyyyMMdd-HHmmss')
  Copy-Item -LiteralPath $Path -Destination $backup
  [IO.File]::WriteAllBytes($Path, $enc.GetBytes($text))
  Write-Host "  bat обновлён ($codec): --port $EnginePort, --cors-origins :$SlatePort (бэкап $(Split-Path $backup -Leaf))"
}

# ---------------------------------------------------------------- ярлыки
function New-LaunchShortcut([string]$Path, [string]$PythonW, [string]$Script, [string]$Icon, [string]$WorkingDir) {
  $ws = New-Object -ComObject WScript.Shell
  $sc = $ws.CreateShortcut($Path)
  $sc.TargetPath = $PythonW
  $sc.Arguments = '"{0}"' -f $Script
  $sc.WorkingDirectory = $WorkingDir
  $sc.IconLocation = "{0},0" -f $Icon
  $sc.Description = 'Slate - запустить llama-server и панель скрыто (иконка в трее)'
  $sc.Save()
  Write-Host "ярлык: $Path"
}

# автозапуск: путь к pythonw берём из python.path при каждом входе в систему,
# чтобы переустановка Python не оставляла мёртвый абсолютный путь в Startup
function Write-AutostartVbs([string]$PythonPathFile, [string]$Script, [string]$Path) {
  function Quote-Vbs([string]$s) { return '"' + $s.Trim().Replace('"', '""') + '"' }
  $runtimePyw = Join-Path (Split-Path $Script) 'runtime\python\pythonw.exe'
  $run = 'sh.Run {0} & pyw & {1} {1} & {2} & {0}, 0, False' -f ('"' * 4), ('"' * 3), (Quote-Vbs $Script)
  $lines = New-Object 'System.Collections.Generic.List[string]'
  $lines.Add("' llama-tray.vbs - автозапуск Slate (создан install.ps1)")
  $lines.Add("Option Explicit")
  $lines.Add("Dim sh, pyw, fso")
  $lines.Add("Set sh = CreateObject(""WScript.Shell"")")
  $lines.Add("Set fso = CreateObject(""Scripting.FileSystemObject"")")
  $lines.Add("pyw = sh.ExpandEnvironmentStrings(""%LLAMA_PYTHONW%"")")
  $lines.Add("If pyw = ""%LLAMA_PYTHONW%"" Then pyw = """"")
  $lines.Add("If pyw = """" Then")
  $lines.Add("  If fso.FileExists(" + (Quote-Vbs $PythonPathFile) + ") Then")
  $lines.Add("    pyw = fso.OpenTextFile(" + (Quote-Vbs $PythonPathFile) + ", 1).ReadAll")
  $lines.Add("    pyw = Trim(Replace(Replace(pyw, vbCr, """"), vbLf, """"))")
  $lines.Add("  End If")
  $lines.Add("End If")
  $lines.Add("If pyw = """" Or Not fso.FileExists(pyw) Then")
  $lines.Add("  pyw = " + (Quote-Vbs $runtimePyw))
  $lines.Add("End If")
  $lines.Add("If Not fso.FileExists(pyw) Then WScript.Quit 0")
  $lines.Add($run)
  [IO.File]::WriteAllText($Path, ([string]::Join("`r`n", $lines) + "`r`n"), (New-Object Text.UTF8Encoding($false)))
  Write-Host "автозапуск: $Path"
}

# ---------------------------------------------------------------- шаг подбора модели
function Invoke-ModelSetup([string]$PythonExe, [string]$Dir, [string]$Mode, [bool]$Bench, [bool]$Apply) {
  $setup = Join-Path $Dir 'monitor\slate_setup.py'
  if (-not (Test-Path $setup)) {
    Write-Warning "подбор модели пропущен: нет $setup (нужен монитор Slate в $Dir\monitor)"
    return
  }
  $interactive = (-not $script:NoPrompt) -and [Environment]::UserInteractive
  Write-Host "== Анализ ТТХ и план (режим: $Mode). Это ещё НЕ рекомендация: план не проверен на машине =="
  $code = Invoke-PythonVisible $PythonExe @($setup, '--report', '--mode', $Mode)
  if ($code -ne 0) { Write-Warning "план не построен (код $code). start-engine.bat не тронут."; return }

  if (-not $Bench -and $interactive) {
    $a = Read-Host 'Проверить план замером на этой машине (~10 мин; движок на 8082 будет остановлен и поднят обратно)? [y/N]'
    $Bench = ($a -match '^(y|д|yes|да)$')
  }
  if (-not $Bench) {
    Write-Host 'Замер не выполнен: рекомендация не проверена. Запустите установку с -Benchmark или выполните: python monitor\slate_setup.py --bench --stop-engine'
    return
  }
  Write-Host '== Замер: эталон и планы на этой машине =='
  $code = Invoke-PythonVisible $PythonExe @($setup, '--bench', '--stop-engine')
  if ($code -ne 0) { Write-Warning "замер не завершён (код $code). start-engine.bat не тронут."; return }
  Write-Host '== Рекомендация по результатам замера =='

  if ($Apply) {
    [void](Invoke-PythonVisible $PythonExe @($setup, '--write', '--yes', '--from-bench'))
    return
  }
  if ($interactive) {
    $answer = Read-Host 'Записать конфигурацию, выбранную замером, в start-engine.bat (старый сохранится бэкапом)? [y/N]'
    if ($answer -match '^(y|д|yes|да)$') { [void](Invoke-PythonVisible $PythonExe @($setup, '--write', '--yes', '--from-bench')) }
    else { Write-Host 'start-engine.bat не изменён. Позже: python monitor\slate_setup.py --write --yes --from-bench' }
  } else {
    Write-Host 'Неинтерактивный запуск: результат замера показан, запись нужна -ApplyModel.'
  }
}

# ================================================================ план и проверки
Write-Host "== Slate: установка в $InstallDir =="

$payloadDir = Join-Path $PSScriptRoot 'payload'
if (Test-Path (Join-Path $payloadDir 'llama-tray.py')) { $srcDir = $payloadDir } else { $srcDir = $PSScriptRoot }
$payloadFiles = @('llama-tray.py', 'llama-tray.vbs', 'llama-tray.ico', 'stack-up.ps1', 'slate-restart.ps1')
foreach ($f in $payloadFiles) {
  if (-not (Test-Path (Join-Path $srcDir $f))) { throw "в payload нет файла $f (искал в $srcDir)" }
}

Write-Step '1. Python'
$py = Resolve-Python
if ($py.Version -lt [version]'3.12') {
  throw "Python $($py.Version) найден ($($py.Path)), нужен 3.12+. Поставьте: winget install Python.Python.3.13"
}
if ($py.Bits -ne 64) { throw "Python $($py.Path) - $($py.Bits)-бит, нужен 64-битный (llama.cpp и nvidia-ml-py только x64)." }
$pythonW = Get-PythonW $py.Path
Write-Host "  python : $($py.Path)  ($($py.Version), $($py.Bits)-bit)"
Write-Host "  pythonw: $pythonW"

Write-Step '2. Порты'
$slate = Resolve-OnePort $SlatePort 'slate' 'Slate' @()
$engine = Resolve-OnePort $EnginePort 'engine' 'Движок' @($slate)
if ($slate -eq $engine) { throw "Slate и движок не могут слушать один порт ($slate)" }
Write-Host "  итог: Slate :$slate, движок :$engine" -ForegroundColor Green
# сдвинутый порт движка доезжает до офлайн-подбора/замера (slate_setup/slate_bench)
$env:LLAMA_ENGINE_PORT = "$engine"

Write-Step '3. api.key'
$keyExists = Test-Path $ApiKeyPath
$needKey = (-not $keyExists) -or $RotateApiKey
if ($needKey) { Write-Host "  $ApiKeyPath $(if ($keyExists) {'будет перегенерирован (-RotateApiKey)'} else {'будет создан'})" }
else { Write-Host "  уже есть, не трогаю: $ApiKeyPath" }

if ($WhatIf) {
  Write-Step 'Что было бы сделано (-WhatIf)'
  Write-Host "  скопировать: $($payloadFiles -join ', ')"
  Write-Host "  прописать порты ($slate/$engine): llama-tray.py, monitor\slate.py, monitor\slate-restart.ps1,"
  Write-Host "    stack-up.ps1, monitor\slate-run.bat, monitor\smoke_pages.py (если есть)"
  Write-Host "  bat: $(if ($FixBat) {'обновить --port и --cors-origins'} else {'не тронут (нужен -FixBat)'})"
  Write-Host "  ярлыки: $(if ($NoShortcuts) {'нет'} else {'Рабочий стол + меню Пуск'}), автозапуск: $(if ($WithAutostart) {'да'} else {'нет'})"
  Write-Host "  запуск трея: $(if ($NoLaunch) {'нет'} else {'да'})"
  Write-Host '  Ничего не изменено.'
  exit 0
}

Write-Step '4. Зависимости'
Ensure-Packages $py.Path

New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $InstallDir 'logs') | Out-Null
[IO.File]::WriteAllText($PythonPathFile, $pythonW + "`n", (New-Object Text.UTF8Encoding($false)))
Write-Host "  путь к pythonw сохранён: $PythonPathFile"

Write-Step '5. api.key'
if ($needKey) { New-ApiKey $ApiKeyPath } else { Write-Host "  оставлен как есть" }

Write-Step '6. Файлы и порты'
Copy-WithBackup (Join-Path $srcDir 'llama-tray.py') (Join-Path $InstallDir 'llama-tray.py')
Copy-WithBackup (Join-Path $srcDir 'llama-tray.vbs') (Join-Path $InstallDir 'llama-tray.vbs')
Copy-WithBackup (Join-Path $srcDir 'llama-tray.ico') (Join-Path $InstallDir 'llama-tray.ico')
Copy-WithBackup (Join-Path $srcDir 'stack-up.ps1') (Join-Path $InstallDir 'stack-up.ps1')
Copy-WithBackup (Join-Path $srcDir 'slate-restart.ps1') (Join-Path $InstallDir 'monitor\slate-restart.ps1')

$trayScript = Join-Path $InstallDir 'llama-tray.py'
$old = Get-FilePorts $trayScript
Write-Host "  в payload сейчас: Slate :$($old.Slate), движок :$($old.Engine)"
$patched = @()
foreach ($rel in @('llama-tray.py', 'monitor\slate.py', 'monitor\slate-restart.ps1', 'stack-up.ps1',
                   'monitor\slate-run.bat', 'monitor\smoke_pages.py')) {
  $p = Join-Path $InstallDir $rel
  if (Set-FilePorts $p $old.Slate $old.Engine $slate $engine) { $patched += $rel }
}
if ($patched.Count -eq 0) { Write-Host '  порты в файлах уже совпадают с выбранными' }

if ($FixBat) {
  Set-BatPorts $BAT $engine $slate
} elseif (Test-Path $BAT) {
  $batPorts = Get-FilePorts $BAT
  if ($batPorts.Engine -and $batPorts.Engine -ne $engine) {
    Write-Warning "  start-engine.bat слушает :$($batPorts.Engine), а выбран :$engine - запустите с -FixBat, чтобы поправить (bat не переписан)"
  }
  if ($engine -eq 8082) { Write-Host '  bat: порт движка 8082 совпадает, правка не нужна' }
} else {
  Write-Warning "  нет $BAT - движку нечем стартовать; положите bat в $InstallDir"
}

Write-Step '7. Ярлыки и автозапуск'
$trayIcon = Join-Path $InstallDir 'llama-tray.ico'
if (-not $NoShortcuts) {
  $desktopLnk = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Slate.lnk'
  New-LaunchShortcut $desktopLnk $pythonW $trayScript $trayIcon $InstallDir
  $startDir = Join-Path ([Environment]::GetFolderPath('Programs')) 'Slate'
  New-Item -ItemType Directory -Force -Path $startDir | Out-Null
  New-LaunchShortcut (Join-Path $startDir 'Slate.lnk') $pythonW $trayScript $trayIcon $InstallDir
} else { Write-Host '  ярлыки: пропущены (-NoShortcuts)' }
if ($WithAutostart) {
  Write-AutostartVbs $PythonPathFile $trayScript (Join-Path ([Environment]::GetFolderPath('Startup')) 'llama-tray.vbs')
} else { Write-Host '  автозапуск: не включён (нужен -WithAutostart)' }

if (-not $SkipModelSetup) { Invoke-ModelSetup $py.Path $InstallDir $Mode $Benchmark.IsPresent $ApplyModel.IsPresent }

Write-Step '8. Запуск'
if (-not $NoLaunch) {
  Write-Host 'Запускаю трей скрыто (WMI -> pythonw, переживёт закрытие установщика)...'
  $cmdline = '"{0}" "{1}" --no-autostart-stack' -f $pythonW, $trayScript
  $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $cmdline; CurrentDirectory = $InstallDir }
  if ($r.ReturnValue -ne 0) { throw "трей не запустился (WMI ReturnValue=$($r.ReturnValue)), смотри $InstallDir\logs\tray.log" }
  Write-Host "трей: pythonw pid $($r.ProcessId) (иконка - в трее у часов; второй запуск сам выйдет по mutex)"
  $cmdline2 = '"{0}" "{1}" --start-stack' -f $pythonW, $trayScript
  $r2 = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $cmdline2; CurrentDirectory = $InstallDir }
  if ($r2.ReturnValue -ne 0) { throw "старт стека не запустился (WMI ReturnValue=$($r2.ReturnValue)), смотри $InstallDir\logs\tray.log" }
  Write-Host "старт стека: pythonw pid $($r2.ProcessId) (поднимет только недостающее)"
  $llamaExe = Join-Path $InstallDir 'bin\llama-server.exe'
  if (Test-Path $llamaExe) {
    $ok = $false
    for ($i = 1; $i -le 120; $i++) {
      try { $h = Invoke-RestMethod "http://127.0.0.1:$engine/health" -TimeoutSec 3; if ($h.status -eq 'ok') { $ok = $true; break } } catch { }
      if ($i -lt 120) { Start-Sleep -Seconds 3 }
    }
    if ($ok) { Write-Host "llama-server готов (http://127.0.0.1:$engine/health = ok)" -ForegroundColor Green }
    else { Write-Warning "llama-server ещё грузится или не поднялся - смотри $InstallDir\logs\server.log и tray.log" }
    for ($i = 1; $i -le 20; $i++) {
      try { Invoke-RestMethod "http://127.0.0.1:$slate/api/state" -TimeoutSec 3 | Out-Null; break } catch { }
      if ($i -lt 20) { Start-Sleep -Milliseconds 700 }
    }
    Write-Host "Slate: http://127.0.0.1:$slate/"
  } else {
    Write-Warning "llama-server не найден ($llamaExe) - поставлена только оболочка трея. Положи llama.cpp в $InstallDir\bin и модели, затем запусти ярлык ещё раз."
  }
} else { Write-Host '  запуск: пропущен (-NoLaunch)' }

Write-Host ''
Write-Host '== Готово. Управление стеком - иконка в трее (двойной клик открывает Slate). ==' -ForegroundColor Green
Write-Host "   Slate :$slate   движок :$engine   Python: $($py.Path)"
