#Requires -Version 5.1
<#
install-core.ps1 - ядро установки для мастера (llama-stack.iss).

Мастер (Setup.exe) отвечает за окна, папку, ярлыки, деинсталлятор и запись в
«Приложения и возможности». Этот скрипт делает то, что в окне не покажешь:

  1) находит Python (-PythonExe -> py -3 -> user-installs -> PATH, без заглушки
     WindowsApps), проверяет 3.12+ и 64 бит, пишет <InstallDir>\python.path;
  2) ставит зависимости: pystray pillow psutil pynvml nvidia-ml-py;
  3) создаёт <InstallDir>\api.key, если его нет (64 символа, только чтение);
  4) копирует payload в <InstallDir> с бэкапами .<дата-время>;
  5) прописывает выбранные порты в llama-tray.py, monitor\slate.py,
     monitor\slate-restart.ps1, stack-up.ps1, monitor\slate-run.bat,
     monitor\smoke_pages.py;
  6) по флагу -WithAutostart кладёт vbs в Startup (читает python.path);
  7) пишет итог в <InstallDir>\logs\install-result.json - мастер показывает его
     на последней странице.

Параметры: -InstallDir C:\llama -PayloadDir <папка payload> -SlatePort 8080
           -EnginePort 8082 -PythonExe PATH -WithAutostart [-WhatIf]
Код возврата: 0 - успех, 1 - ошибка (текст в result-json и в stderr).
#>
param(
  [string]$InstallDir = 'C:\llama',
  [string]$PayloadDir = '',
  [int]$SlatePort = 8080,
  [int]$EnginePort = 8082,
  [string]$PythonExe = '',
  [switch]$WithAutostart,
  [switch]$WhatIf
)
$ErrorActionPreference = 'Stop'
$result = [ordered]@{ ok = $false; install_dir = $InstallDir; slate_port = $SlatePort; engine_port = $EnginePort
                      python = ''; pythonw = ''; key_created = $false; autostart = $false
                      copied = @(); patched = @(); errors = @(); warnings = @() }

function Add-Error([string]$Text) { $result.errors += $Text; Write-Host "ОШИБКА: $Text" -ForegroundColor Red }
function Add-Warn([string]$Text) { $result.warnings += $Text; Write-Host "предупреждение: $Text" -ForegroundColor Yellow }

# ---------------------------------------------------------------- Python
function Invoke-Native([string]$Exe, [string[]]$Arguments) {
  $saved = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try { & $Exe @Arguments 2>&1 | Out-Null; return $LASTEXITCODE } finally { $ErrorActionPreference = $saved }
}

function Test-PythonExe([string]$Exe) {
  if (-not $Exe -or -not (Test-Path $Exe) -or $Exe -like '*\WindowsApps\*') { return $null }
  $saved = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try {
    $info = & $Exe -c "import sys,struct;print('%d.%d %d' % (sys.version_info[0], sys.version_info[1], struct.calcsize('P')*8))" 2>$null
    $code = $LASTEXITCODE
  } finally { $ErrorActionPreference = $saved }
  if ($code -ne 0 -or -not $info) { return $null }
  $parts = ($info -split ' ')
  return [pscustomobject]@{ Path = $Exe; Version = [version]$parts[0]; Bits = [int]$parts[1] }
}

function Resolve-Python {
  if ($PythonExe) {
    $r = Test-PythonExe $PythonExe
    if (-not $r) { throw "указанный python.exe не запускается: $PythonExe" }
    return $r
  }
  $py = Get-Command py -ErrorAction SilentlyContinue
  if ($py) {
    $saved = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try { $fromPy = & $py.Source -3 -c "import sys;print(sys.executable)" 2>$null } finally { $ErrorActionPreference = $saved }
    if ($fromPy) { $r = Test-PythonExe $fromPy.Trim(); if ($r) { return $r } }
  }
  foreach ($cand in @((Join-Path $env:LOCALAPPDATA 'Programs\Python\Python313\python.exe'),
                      (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'),
                      'C:\Python313\python.exe', 'C:\Python312\python.exe')) {
    $r = Test-PythonExe $cand; if ($r) { return $r }
  }
  foreach ($c in @(Get-Command python -All -ErrorAction SilentlyContinue)) {
    $r = Test-PythonExe $c.Source; if ($r) { return $r }
  }
  throw 'Python 3.12+ (64-bit) не найден. Поставьте: winget install Python.Python.3.13 или python.org'
}

# ---------------------------------------------------------------- порты
function Get-PortOwner([int]$Port) {
  $c = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue | Select-Object -First 1
  if (-not $c) { return $null }
  $proc = Get-Process -Id $c.OwningProcess -ErrorAction SilentlyContinue
  $cl = ''
  try { $cl = (Get-CimInstance Win32_Process -Filter "ProcessId=$($c.OwningProcess)" -ErrorAction Stop).CommandLine } catch { }
  return [pscustomobject]@{ Port = $Port; Pid = $c.OwningProcess
                           Name = $(if ($proc) { $proc.ProcessName } else { '?' })
                           Path = $(if ($proc) { $proc.Path } else { '' }); Cmd = $cl }
}

function Test-OwnListener($Owner, [string]$Kind, [string]$Dir) {
  if (-not $Owner) { return $false }
  if ($Kind -eq 'engine') {
    return ($Owner.Name -like 'llama-server*') -and $Owner.Path -and
           $Owner.Path.StartsWith($Dir, [StringComparison]::OrdinalIgnoreCase)
  }
  if ($Owner.Name -notlike 'python*') { return $false }
  $cmd = $Owner.Cmd
  if (-not $cmd) { return $false }
  if (($cmd -like '*slate.py*' -or $cmd -like '*llama-tray.py*') -and $cmd -like "*$Dir*") { return $true }
  if ($cmd -like '*slate.py*' -and (Test-Path (Join-Path $Dir 'monitor\slate.py'))) { return $true }
  if ($cmd -like '*llama-tray.py*' -and (Test-Path (Join-Path $Dir 'llama-tray.py'))) { return $true }
  return $false
}

function Test-PortFree([int]$Port, [string]$Kind) {
  $o = Get-PortOwner $Port
  if (-not $o) { return $true }
  if (Test-OwnListener $o $Kind $InstallDir) { return $true }
  throw ("порт {0} занят: {1} (pid {2}) {3}" -f $Port, $o.Name, $o.Pid, $o.Path)
}

# ---------------------------------------------------------------- api.key
function New-ApiKey([string]$Path) {
  $bytes = New-Object byte[] 48
  [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
  $key = [Convert]::ToBase64String($bytes).Replace('+', '-').Replace('/', '_').TrimEnd('=')
  [IO.File]::WriteAllText($Path, $key + "`n", (New-Object Text.UTF8Encoding($false)))
  try { & icacls $Path /inheritance:r /grant:r "$($env:USERNAME):(R)" | Out-Null } catch { Add-Warn "не удалось сузить права на api.key" }
  Write-Host "  api.key создан ($($key.Length) символов)"
}

# ---------------------------------------------------------------- копии и порты
# Сравнение по байтам: Get-FileHash берётся из модуля Microsoft.PowerShell.Utility,
# а у процесса, запущенного установщиком, автозагрузка модулей может быть недоступна
# (чужой PSModulePath) - тогда командлет "не распознан" и установка падает.
function Same-File([string]$A, [string]$B) {
  $x = [IO.File]::ReadAllBytes($A); $y = [IO.File]::ReadAllBytes($B)
  if ($x.Length -ne $y.Length) { return $false }
  for ($i = 0; $i -lt $x.Length; $i++) { if ($x[$i] -ne $y[$i]) { return $false } }
  return $true
}

function Copy-WithBackup([string]$Source, [string]$Dest) {
  $dstFull = [IO.Path]::GetFullPath($Dest)
  New-Item -ItemType Directory -Force -Path (Split-Path $dstFull) | Out-Null
  if (Test-Path $dstFull) {
    if (Same-File $Source $dstFull) { return $false }
    Copy-Item -LiteralPath $dstFull -Destination ("$dstFull." + (Get-Date -Format 'yyyyMMdd-HHmmss'))
  }
  Copy-Item -LiteralPath $Source -Destination $dstFull -Force
  Write-Host "  установлен: $Dest"
  return $true
}

function Get-FilePorts([string]$Path) {
  $res = [pscustomobject]@{ Slate = 0; Engine = 0 }
  if (-not (Test-Path $Path)) { return $res }
  $text = [IO.File]::ReadAllText($Path, [Text.Encoding]::UTF8)
  $m = [regex]::Match($text, '(?m)^\s*SLATE_PORT\s*=\s*(\d+)'); if ($m.Success) { $res.Slate = [int]$m.Groups[1].Value }
  $m = [regex]::Match($text, '(?m)^\s*LLAMA_PORT\s*=\s*(\d+)'); if ($m.Success) { $res.Engine = [int]$m.Groups[1].Value }
  if (-not $res.Slate) { $m = [regex]::Match($text, '"listen_port"\s*:\s*(\d+)'); if ($m.Success) { $res.Slate = [int]$m.Groups[1].Value } }
  if (-not $res.Engine) { $m = [regex]::Match($text, '"upstream_port"\s*:\s*(\d+)'); if ($m.Success) { $res.Engine = [int]$m.Groups[1].Value } }
  return $res
}

function Set-FilePorts([string]$Path, [int]$OldSlate, [int]$OldEngine, [int]$NewSlate, [int]$NewEngine) {
  if (-not (Test-Path $Path) -or ($OldSlate -le 0 -and $OldEngine -le 0)) { return $false }
  $raw = [IO.File]::ReadAllBytes($Path)
  $hasBom = ($raw.Length -ge 3 -and $raw[0] -eq 0xEF -and $raw[1] -eq 0xBB -and $raw[2] -eq 0xBF)
  $text = [Text.Encoding]::UTF8.GetString($raw)
  if ($hasBom -and $text.Length -gt 0 -and $text[0] -eq [char]0xFEFF) { $text = $text.Substring(1) }
  $orig = $text
  if ($OldSlate -gt 0) { $text = [regex]::Replace($text, "(?<!\d)$OldSlate(?!\d)", '{{SLATE_PORT}}') }
  if ($OldEngine -gt 0) { $text = [regex]::Replace($text, "(?<!\d)$OldEngine(?!\d)", '{{ENGINE_PORT}}') }
  $text = $text.Replace('{{SLATE_PORT}}', [string]$NewSlate).Replace('{{ENGINE_PORT}}', [string]$NewEngine)
  if ($text -eq $orig) { return $false }
  Copy-Item -LiteralPath $Path -Destination ("$Path." + (Get-Date -Format 'yyyyMMdd-HHmmss'))
  [IO.File]::WriteAllText($Path, $text, (New-Object Text.UTF8Encoding($hasBom)))
  Write-Host "  порты прописаны: $Path"
  return $true
}

function Write-AutostartVbs([string]$PythonPathFile, [string]$Script, [string]$Path) {
  function Quote-Vbs([string]$s) { return '"' + $s.Trim().Replace('"', '""') + '"' }
  $run = 'sh.Run {0} & pyw & {1} {1} & {2} & {0}, 0, False' -f ('"' * 4), ('"' * 3), (Quote-Vbs $Script)
  $lines = New-Object 'System.Collections.Generic.List[string]'
  $lines.Add("' llama-tray.vbs - автозапуск Llama Stack (создан установщиком)")
  $lines.Add("Option Explicit")
  $lines.Add("Dim sh, pyw, fso")
  $lines.Add("Set sh = CreateObject(""WScript.Shell"")")
  $lines.Add("Set fso = CreateObject(""Scripting.FileSystemObject"")")
  $lines.Add("pyw = sh.ExpandEnvironmentStrings(""%LLAMA_PYTHONW%"")")
  $lines.Add("If pyw = ""%LLAMA_PYTHONW%"" Then pyw = """"")
  $lines.Add("If pyw = """" Then")
  $lines.Add("  If fso.FileExists(" + (Quote-Vbs $PythonPathFile) + ") Then")
  $lines.Add("    pyw = fso.OpenTextFile(" + (Quote-Vbs $PythonPathFile) + ", 1).ReadAll")
  $lines.Add("    pyw = Trim(pyw)")
  $lines.Add("  End If")
  $lines.Add("End If")
  $lines.Add("If pyw = """" Or Not fso.FileExists(pyw) Then")
  $lines.Add("  pyw = sh.ExpandEnvironmentStrings(""%LOCALAPPDATA%\Programs\Python\Python313\pythonw.exe"")")
  $lines.Add("End If")
  $lines.Add("If Not fso.FileExists(pyw) Then WScript.Quit 0")
  $lines.Add($run)
  [IO.File]::WriteAllText($Path, ([string]::Join("`r`n", $lines) + "`r`n"), (New-Object Text.UTF8Encoding($false)))
  Write-Host "  автозапуск: $Path"
}

# ---------------------------------------------------------------- работа
$logDir = Join-Path $InstallDir 'logs'
$resultPath = Join-Path $logDir 'install-result.json'
# транскрипт: если мастер покажет «код 1», причина останется в logs\install-core.log
try {
  New-Item -ItemType Directory -Force -Path $logDir | Out-Null
  Start-Transcript -Path (Join-Path $logDir 'install-core.log') -Append -Force | Out-Null
} catch { }

function Save-Result {
  try {
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    ($result | ConvertTo-Json -Depth 4) | Set-Content -LiteralPath $resultPath -Encoding UTF8
  } catch { }
}

try {
  if (-not $PayloadDir -or -not (Test-Path $PayloadDir)) { throw "не найдена папка payload: $PayloadDir" }
  Write-Host "== Llama Stack: настройка $InstallDir =="
  Write-Host "[1/6] Python"
  $py = Resolve-Python
  if ($py.Version -lt [version]'3.12') { throw "Python $($py.Version) найден, нужен 3.12+" }
  if ($py.Bits -ne 64) { throw "Python 32-бит ($($py.Path)), нужен 64-битный" }
  $pythonW = Join-Path (Split-Path $py.Path) 'pythonw.exe'
  if (-not (Test-Path $pythonW)) { $pythonW = $py.Path }
  $result.python = $py.Path; $result.pythonw = $pythonW
  Write-Host "  $($py.Path) ($($py.Version), $($py.Bits)-bit)"

  Write-Host "[2/6] Зависимости"
  $import = 'import pystray; import PIL; import psutil; import pynvml'
  if ((Invoke-Native $py.Path @('-c', $import)) -ne 0) {
    $code = Invoke-Native $py.Path @('-m', 'pip', 'install', '--user', 'pystray', 'pillow', 'psutil', 'pynvml', 'nvidia-ml-py')
    if ($code -ne 0) { throw "pip install провалился (код $code)" }
    if ((Invoke-Native $py.Path @('-c', $import)) -ne 0) { throw 'пакеты не импортируются после установки' }
  }
  Write-Host '  готово'

  Write-Host "[3/6] Порты"
  if (-not $WhatIf) {
    [void](Test-PortFree $SlatePort 'slate')
    [void](Test-PortFree $EnginePort 'engine')
  }
  Write-Host "  Slate :$SlatePort, движок :$EnginePort"

  Write-Host "[4/6] api.key"
  New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
  New-Item -ItemType Directory -Force -Path $logDir | Out-Null
  $keyPath = Join-Path $InstallDir 'api.key'
  if (Test-Path $keyPath) { Write-Host '  уже есть, не трогаю' }
  else { if (-not $WhatIf) { New-ApiKey $keyPath }; $result.key_created = $true }

  Write-Host "[5/6] Файлы и порты"
  if (-not $WhatIf) {
    [IO.File]::WriteAllText((Join-Path $InstallDir 'python.path'), $pythonW + "`n", (New-Object Text.UTF8Encoding($false)))
  }
  foreach ($f in @('llama-tray.py', 'llama-tray.vbs', 'llama-tray.ico', 'stack-up.ps1')) {
    $src = Join-Path $PayloadDir $f
    if (-not (Test-Path $src)) { throw "в payload нет $f" }
    if ($WhatIf) { Write-Host "  скопировал бы: $f" }
    elseif (Copy-WithBackup $src (Join-Path $InstallDir $f)) { $result.copied += $f }
  }
  $rr = Join-Path $PayloadDir 'slate-restart.ps1'
  if (Test-Path $rr) {
    if ($WhatIf) { Write-Host '  скопировал бы: monitor\slate-restart.ps1' }
    elseif (Copy-WithBackup $rr (Join-Path $InstallDir 'monitor\slate-restart.ps1')) { $result.copied += 'monitor\slate-restart.ps1' }
  } else { Add-Warn 'в payload нет slate-restart.ps1' }

  $tray = Join-Path $InstallDir 'llama-tray.py'
  $old = Get-FilePorts $tray
  Write-Host "  в payload: Slate :$($old.Slate), движок :$($old.Engine)"
  if (-not $WhatIf) {
    foreach ($rel in @('llama-tray.py', 'monitor\slate.py', 'monitor\slate-restart.ps1', 'stack-up.ps1',
                       'monitor\slate-run.bat', 'monitor\smoke_pages.py')) {
      if (Set-FilePorts (Join-Path $InstallDir $rel) $old.Slate $old.Engine $SlatePort $EnginePort) { $result.patched += $rel }
    }
  }
  if (-not (Test-Path (Join-Path $InstallDir 'bin\llama-server.exe'))) {
    Add-Warn "нет $InstallDir\bin\llama-server.exe - оболочка поставлена, движку нечем стартовать"
  }

  Write-Host '[6/6] Автозапуск'
  if ($WithAutostart) {
    $startup = Join-Path ([Environment]::GetFolderPath('Startup')) 'llama-tray.vbs'
    if (-not $WhatIf) { Write-AutostartVbs (Join-Path $InstallDir 'python.path') $tray $startup }
    $result.autostart = $true
  } else { Write-Host '  не включён' }

  $result.ok = $true
  Save-Result
  Write-Host '== Готово ==' -ForegroundColor Green
  exit 0
} catch {
  Add-Error $_.Exception.Message
  Save-Result
  [Console]::Error.WriteLine($_.Exception.Message)
  exit 1
}
