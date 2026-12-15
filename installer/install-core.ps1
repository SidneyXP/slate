# install-core.ps1 - фактическая установка Slate/llama.cpp стека.
#
# Что делает:
#   0) Останавливает свой работающий стек (трей/панель/движок/Strata из InstallDir),
#      иначе llama-server держит ggml-*.dll и Copy-Item рантайма падает с
#      «файл используется другим процессом». После успешной установки поднимает
#      стек обратно; чужие процессы не трогает.
#   1) Ставит рантайм (Python, llama.cpp, опц. Strata) через fetch-runtime.ps1
#      с проверкой SHA256; источники — installer/pins.json.
#   2) Выбирает Python: runtime\python\python.exe (предпочтительно) или системный 3.12+ x64,
#      ставит зависимости трея/монитора (pystray/Pillow/psutil/pynvml) выбранным python.
#   3) Выбирает свободные порты движка/Slate (или оставляет текущие, если это наш стек).
#   4) Создаёт api.key (если нет) и каталог models.
#   5) Копирует скрипты/монитор в InstallDir (с .bak для изменённых файлов)
#      и прописывает выбранные порты в трей/скрипты запуска.
#   6) Генерирует start-engine.bat из шаблона (или оставляет существующий).
#   7) По желанию ставит автозапуск трея в Startup.
#
# Параметры:
#   -InstallDir C:\Slate -PayloadDir <payload> -SlatePort 8090 -EnginePort 8082
#   -Components llama,python,strata -Cpu -OfflineDir <dir> -WithAutostart -Force -WhatIf

param(
  [string]$InstallDir = $(throw "InstallDir required"),
  [string]$PayloadDir = '',
  [int]$SlatePort = 8090,
  [int]$EnginePort = 8082,
  [string]$PythonExe = '',
  [string]$Components = 'llama,python',
  [switch]$Cpu,
  [string]$OfflineDir = '',
  [string]$PinsPath = '',
  [switch]$Force,
  [switch]$WithAutostart,
  [switch]$WhatIf
)

$ErrorActionPreference = 'Stop'
$logDir = Join-Path $InstallDir 'logs'
$runtimeLog = Join-Path $logDir 'runtime.json'
$env:SLATE_HOME = $InstallDir
$result = [ordered]@{ ok = $false; errors = @(); warnings = @(); install_dir = $InstallDir;
                      python = ''; pythonw = ''; key_created = $false; autostart = $false;
                      copied = @(); runtime = @(); start_bat = ''; ports = @{}; strata_entry = '';
                      stopped_stack = $false }
$stoppedStack = $false

function Add-Error([string]$Text) { $script:result.errors += $Text; Write-Host "ОШИБКА: $Text" -ForegroundColor Red }
function Add-Warn([string]$Text) { $script:result.warnings += $Text; Write-Host "Внимание: $Text" -ForegroundColor Yellow }

function Invoke-Native([string]$Exe, [string[]]$Arguments) {
  $prev = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  & $Exe @Arguments 2>&1 | ForEach-Object { Write-Host $_ }
  $code = $LASTEXITCODE; $ErrorActionPreference = $prev; return $code
}

function Test-PythonExe([string]$Exe) {
  if (-not $Exe) { return $null }
  try {
    $v = & $Exe -c "import sys; print('%d.%d.%d' % sys.version_info[:3]); print('64' if sys.maxsize>2**32 else '32')" 2>$null
    if ($LASTEXITCODE -ne 0 -or -not $v) { return $null }
    $lines = @($v)
    return [pscustomobject]@{ Path = $Exe; Version = [version]$lines[0].Trim(); Bits = [int]$lines[1].Trim() }
  } catch { return $null }
}

function Resolve-Python([string]$InstallDir) {
  # 1) runtime python (установленный fetch-runtime.ps1)
  $runtimePy = Join-Path $InstallDir 'runtime\python\python.exe'
  $r = Test-PythonExe $runtimePy
  if ($r -and $r.Version -ge [version]'3.12' -and $r.Bits -eq 64) { return $r }

  # 2) явный путь
  if ($PythonExe) {
    $r = Test-PythonExe $PythonExe
    if (-not $r) { throw "Указанный python.exe не годится: $PythonExe" }
    return $r
  }
  # 3) py launcher
  $fromPy = & py -3 -c "import sys; print(sys.executable)" 2>$null
  if ($LASTEXITCODE -eq 0 -and $fromPy) { $r = Test-PythonExe $fromPy.Trim(); if ($r) { return $r } }
  # 4) типичные user installs
  foreach ($cand in @((Join-Path $env:LOCALAPPDATA 'Programs\Python\Python313\python.exe'),
                      (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'),
                      'C:\Python313\python.exe', 'C:\Python312\python.exe')) {
    $r = Test-PythonExe $cand; if ($r) { return $r }
  }
  foreach ($c in @(Get-Command python -All -ErrorAction SilentlyContinue)) {
    $r = Test-PythonExe $c.Source; if ($r) { return $r }
  }
  throw 'Python 3.12+ (64-bit) не найден. Установщик должен был скачать runtime python, либо установите Python вручную.'
}

function Ensure-Packages([string]$Exe) {
  # зависимости трея и монитора: pystray/Pillow (трей), psutil/pynvml (метрики).
  # pynvml даёт пакет nvidia-ml-py; ставим тем же python, который выбран для стека
  $need = @('pystray', 'PIL', 'psutil', 'pynvml')
  $import = ($need | ForEach-Object { "import $_" }) -join '; '
  if ((Invoke-Native $Exe @('-c', $import)) -eq 0) { Write-Host "  зависимости уже стоят"; return }
  if ($WhatIf) { Write-Host "  будут установлены: pystray Pillow psutil nvidia-ml-py"; return }
  $pipArgs = @('-m', 'pip', 'install', '--user', 'pystray', 'Pillow', 'psutil', 'nvidia-ml-py')
  # офлайн: колёса из OfflineDir\wheels (или самого OfflineDir); нет колёс - pip по сети
  if ($OfflineDir) {
    $wheels = Join-Path $OfflineDir 'wheels'
    if (-not (Test-Path $wheels)) { $wheels = $OfflineDir }
    if (Get-ChildItem -Path $wheels -Filter *.whl -ErrorAction SilentlyContinue) {
      $pipArgs += @('--no-index', '--find-links', $wheels)
    }
  }
  Write-Host "  ставлю пакеты: $Exe $($pipArgs -join ' ')"
  $code = Invoke-Native $Exe $pipArgs
  if ($code -ne 0) {
    Add-Warn "pip install завершился с кодом $code (сеть/индекс пакетов недоступны?). Трей не запустится без pystray/Pillow. Повторите вручную: `"$Exe`" -m pip install --user pystray Pillow psutil nvidia-ml-py"
    return
  }
  if ((Invoke-Native $Exe @('-c', $import)) -ne 0) {
    Add-Warn "пакеты установлены, но не импортируются в $Exe - проверьте pip install --user для этого интерпретатора"
    return
  }
  Write-Host "  зависимости установлены"
}

function Get-PortOwner([int]$Port) {
  $line = netstat -ano -p tcp 2>$null | Select-String -Pattern "[:.]$Port\s+.*LISTENING\s+(\d+)\s*$" | Select-Object -First 1
  if (-not $line) { return $null }
  $procId = [int]($line.Matches[0].Groups[1].Value)
  $name = ''
  try { $name = (Get-Process -Id $procId -ErrorAction Stop).ProcessName } catch { $name = '' }
  $cmd = ''
  try { $cmd = (Get-CimInstance Win32_Process -Filter "ProcessId=$procId" -ErrorAction Stop).CommandLine } catch { $cmd = '' }
  return [pscustomobject]@{ Pid = $procId; Name = $name; Cmd = $cmd }
}

function Test-OwnListener($Owner, [string]$Kind, [string]$Dir) {
  if (-not $Owner) { return $false }
  $dirNorm = $Dir.TrimEnd('\') + '\'
  $cmd = ($Owner.Cmd | Out-String).ToLower()
  if ($cmd -and $cmd.Contains($dirNorm.ToLower())) { return $true }
  if ($Kind -eq 'engine' -and $Owner.Name -like 'llama-server*') { return $true }
  if ($Owner.Name -notlike 'python*') { return $false }
  if ($Kind -eq 'slate') { return $cmd.Contains('slate.py') }
  if ($Kind -eq 'engine') { return $cmd.Contains('llama-server') -or $cmd.Contains('start-engine') }
  return $false
}

function Test-PortFree([int]$Port, [string]$Kind) {
  $owner = Get-PortOwner $Port
  if (-not $owner) { return $Port }
  if (Test-OwnListener $owner $Kind $InstallDir) { return $Port }
  for ($p = $Port + 1; $p -lt ($Port + 30); $p++) { if (-not (Get-PortOwner $p)) { return $p } }
  throw "Порт $Port занят ($($owner.Name), PID $($owner.Pid)), свободного рядом нет"
}

function New-ApiKey([string]$Path) {
  $bytes = New-Object byte[] 32
  [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
  $key = ($bytes | ForEach-Object { $_.ToString('x2') }) -join ''
  [IO.File]::WriteAllText($Path, $key + "`n", (New-Object Text.UTF8Encoding($false)))
  return $key
}

function Same-File([string]$A, [string]$B) {
  if (-not (Test-Path $A) -or -not (Test-Path $B)) { return $false }
  return ((Get-FileHash -LiteralPath $A -Algorithm SHA256).Hash -eq (Get-FileHash -LiteralPath $B -Algorithm SHA256).Hash)
}

function Copy-WithBackup([string]$Source, [string]$Dest) {
  $dstFull = $Dest
  $parent = Split-Path $dstFull
  if (-not (Test-Path $parent)) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
  if ((Test-Path $dstFull) -and (Same-File $Source $dstFull)) { return $false }
  if (Test-Path $dstFull) {
    Copy-Item -LiteralPath $dstFull -Destination ("$dstFull." + (Get-Date -Format 'yyyyMMdd-HHmmss'))
  }
  Copy-Item -LiteralPath $Source -Destination $dstFull -Force
  return $true
}

function Get-FilePorts([string]$Path) {
  # порты читаем из маркеров файла, а не из констант установщика: payload
  # может приехать с любым значением по умолчанию (8080/8090/8082)
  $r = [pscustomobject]@{ Slate = 0; Engine = 0 }
  if (-not (Test-Path $Path)) { return $r }
  $t = [IO.File]::ReadAllText($Path, [Text.Encoding]::UTF8)
  $m = [regex]::Match($t, '(?m)^\s*SLATE_PORT\s*=\s*(\d+)')
  if ($m.Success) { $r.Slate = [int]$m.Groups[1].Value }
  $m = [regex]::Match($t, '(?m)^\s*LLAMA_PORT\s*=\s*(\d+)')
  if ($m.Success) { $r.Engine = [int]$m.Groups[1].Value }
  return $r
}

function Set-FilePorts([string]$Path, [int]$OldSlate, [int]$OldEngine, [int]$NewSlate, [int]$NewEngine) {
  # замена через маркеры, как в legacy install.ps1: покрывает и SLATE_PORT/LLAMA_PORT,
  # и URL, и LocalPort/Test-Port; иначе 8090->8091 и 8082->X перекраивали бы друг друга
  if (-not (Test-Path $Path)) { return $false }
  if ($OldSlate -le 0 -and $OldEngine -le 0) { return $false }
  $raw = [IO.File]::ReadAllBytes($Path)
  $hasBom = ($raw.Length -ge 3 -and $raw[0] -eq 0xEF -and $raw[1] -eq 0xBB -and $raw[2] -eq 0xBF)
  $text = [Text.Encoding]::UTF8.GetString($raw)
  if ($hasBom -and $text.Length -gt 0 -and $text[0] -eq [char]0xFEFF) { $text = $text.Substring(1) }
  $orig = $text
  # сначала в маркеры, потом в новые числа
  if ($OldSlate -gt 0) { $text = [regex]::Replace($text, "(?<!\d)$OldSlate(?!\d)", '{{SLATE_PORT}}') }
  if ($OldEngine -gt 0) { $text = [regex]::Replace($text, "(?<!\d)$OldEngine(?!\d)", '{{ENGINE_PORT}}') }
  $text = $text.Replace('{{SLATE_PORT}}', [string]$NewSlate).Replace('{{ENGINE_PORT}}', [string]$NewEngine)
  if ($text -eq $orig) { return $false }
  Copy-Item -LiteralPath $Path -Destination ("$Path." + (Get-Date -Format 'yyyyMMdd-HHmmss'))
  [IO.File]::WriteAllText($Path, $text, (New-Object Text.UTF8Encoding($hasBom)))
  return $true
}

function Write-AutostartVbs([string]$PythonPathFile, [string]$Script, [string]$Path) {
  function Quote-Vbs([string]$s) { return '"' + $s.Trim().Replace('"', '""') + '"' }
  $runtimePyw = Join-Path (Split-Path $Script) 'runtime\python\pythonw.exe'
  $lines = New-Object System.Collections.Generic.List[string]
  $lines.Add('Set sh = CreateObject("WScript.Shell")')
  $lines.Add('Set fso = CreateObject("Scripting.FileSystemObject")')
  $lines.Add('pyw = sh.ExpandEnvironmentStrings("%LLAMA_PYTHONW%")')
  $lines.Add('If pyw = "%LLAMA_PYTHONW%" Then pyw = ""')
  $lines.Add('If pyw = "" Then')
  $lines.Add('  If fso.FileExists(' + (Quote-Vbs $PythonPathFile) + ') Then')
  $lines.Add('    pyw = fso.OpenTextFile(' + (Quote-Vbs $PythonPathFile) + ', 1).ReadAll')
  $lines.Add('    pyw = Trim(Replace(Replace(pyw, vbCr, ""), vbLf, ""))')
  $lines.Add('  End If')
  $lines.Add('End If')
  $lines.Add('If pyw = "" Or Not fso.FileExists(pyw) Then')
  $lines.Add('  pyw = ' + (Quote-Vbs $runtimePyw))
  $lines.Add('End If')
  $lines.Add('If Not fso.FileExists(pyw) Then pyw = "pythonw.exe"')
  $lines.Add('cmd = """" & pyw & """ """ & ' + (Quote-Vbs $Script) + ' & """"')
  $lines.Add('sh.CurrentDirectory = ' + (Quote-Vbs (Split-Path $Script)))
  $lines.Add('sh.Run cmd, 0, False')
  $parent = Split-Path $Path
  if (-not (Test-Path $parent)) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
  [IO.File]::WriteAllText($Path, ($lines -join "`r`n") + "`r`n", (New-Object Text.UTF8Encoding($false)))
}

function Find-ModelForBat([string]$ModelsDir) {
  if (-not (Test-Path $ModelsDir)) { return $null }
  $ggufs = Get-ChildItem -LiteralPath $ModelsDir -Recurse -File -Filter *.gguf -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -notmatch '(?i)(^mmproj|[-_.]mmproj[-_.]|vocab|tokenizer|projector|[-_.]ple[-_.])' } |
    Sort-Object Length -Descending
  foreach ($g in $ggufs) { return $g.FullName }
  return $null
}

# Точки входа бандла Strata (13a): терминальная поставка - bin\strata.cmd (свой
# python внутри), старые сборки - strata.exe. Зеркало fetch-runtime.ps1 и
# slate_provider.find_bundle_entry (runtime-фикс a4ed4cc): bin\ важнее корня.
$script:StrataEntryNames = @("strata.cmd", "strata.exe", "strata.bat", "strata")
# Рантайм/данные: точку входа там не ищем (~200 МБ python/ в бандле).
$script:StrataSkipDirs = @("python", "site-packages", "lib", "dlls", "libs", "data",
                           "docs", "ref", "third_party", ".git", "__pycache__", "node_modules")

function Get-StrataSearchedNames {
  # Что именно искали - для сообщения об ошибке после распаковки.
  return "bin\strata.cmd, bin\strata.exe, strata.cmd, strata.exe, strata.bat, strata"
}

function Find-StrataEntry([string]$Root) {
  # "" - точки входа нет. Порядок: bin\ главнее корня, .cmd главнее .exe.
  if (-not $Root -or -not (Test-Path -LiteralPath $Root)) { return "" }
  foreach ($n in @("bin\strata.cmd", "bin\strata.exe", "strata.cmd", "strata.exe")) {
    $p = Join-Path $Root $n
    if (Test-Path -LiteralPath $p -PathType Leaf) { return $p }
  }
  # архив мог распаковаться в подпапку: strata-terminal-<версия>\bin\strata.cmd
  $cand = New-Object System.Collections.Generic.List[object]
  $queue = New-Object System.Collections.Queue
  $queue.Enqueue($Root)
  while ($queue.Count -gt 0) {
    $dir = [string]$queue.Dequeue()
    foreach ($f in @(Get-ChildItem -LiteralPath $dir -File -Force -ErrorAction SilentlyContinue)) {
      $kind = [Array]::IndexOf($script:StrataEntryNames, $f.Name.ToLowerInvariant())
      if ($kind -lt 0) { continue }
      $rel = $f.FullName.Substring($Root.Length).TrimStart('\')
      $parts = @($rel -split '\\' | Select-Object -SkipLast 1)
      $cand.Add([pscustomobject]@{
        Path = $f.FullName
        InBin = $(if ($parts -contains 'bin') { 0 } else { 1 })
        Depth = $parts.Count
        Kind = $kind
      })
    }
    foreach ($d in @(Get-ChildItem -LiteralPath $dir -Directory -Force -ErrorAction SilentlyContinue)) {
      if ($script:StrataSkipDirs -notcontains $d.Name.ToLowerInvariant()) { $queue.Enqueue($d.FullName) }
    }
  }
  if ($cand.Count -eq 0) { return "" }
  return [string]($cand | Sort-Object InBin, Depth, Kind, Path | Select-Object -First 1).Path
}

function Write-StartBat([string]$Path, [string]$Template, [hashtable]$Vars) {
  $t = Get-Content -LiteralPath $Template -Raw
  foreach ($k in $Vars.Keys) { $t = $t.Replace("{{$k}}", $Vars[$k]) }
  $parent = Split-Path $Path
  if (-not (Test-Path $parent)) { New-Item -ItemType Directory -Force -Path $parent | Out-Null }
  [IO.File]::WriteAllText($Path, $t, (New-Object Text.UTF8Encoding($false)))
}

function Get-OwnStackProcesses([string]$Dir) {
  # Свои процессы стека, держащие файлы InstallDir: движок (bin\llama-server),
  # трей (llama-tray.py), панель (slate.py), бандл Strata (tools\). Чужие не
  # трогаем - тот же принцип, что Test-OwnListener и uninstall.ps1.
  $dirNorm = $Dir.TrimEnd('\')
  $own = New-Object System.Collections.Generic.List[object]
  foreach ($p in @(Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe' OR Name='llama-server.exe'")) {
    $cmd = [string]$p.CommandLine
    $exe = [string]$p.ExecutablePath
    if ($p.Name -like 'llama-server*') {
      if ($exe -and $exe.StartsWith($dirNorm + '\bin\', [StringComparison]::OrdinalIgnoreCase)) { $own.Add($p) }
      continue
    }
    if ($cmd -like '*llama-tray.py*' -and $cmd -like "*$dirNorm*") { $own.Add($p); continue }
    # slate-run.bat запускает `python -u slate.py` с относительным путём.
    # Если путь не виден в командной строке, считаем процесс своим только если
    # он действительно владеет Slate-портом из этой же командной строки.
    if ($cmd -like '*slate.py*') {
      $isOwnSlate = $cmd -like "*$dirNorm*"
      if (-not $isOwnSlate -and (Test-Path (Join-Path $Dir 'monitor\slate.py'))) {
        $portMatch = [regex]::Match($cmd, '(?:--port\s+|--port=)(\d{1,5})')
        if ($portMatch.Success) {
          $portOwner = Get-PortOwner ([int]$portMatch.Groups[1].Value)
          $isOwnSlate = $portOwner -and ($portOwner.Pid -eq $p.ProcessId)
        }
      }
      if ($isOwnSlate) { $own.Add($p); continue }
    }
    if ($exe -and $exe.StartsWith($dirNorm + '\tools\', [StringComparison]::OrdinalIgnoreCase)) { $own.Add($p) }
  }
  return $own
}

function Stop-OwnStack([string]$Dir) {
  # Перед перезаписью runtime/bin: работающий llama-server держит ggml-*.dll,
  # python панели - runtime\python, и Copy-Item падает «файл используется
  # другим процессом». Штатный путь - tray --stop-stack (гасит движок и панель
  # с проверкой владельца и ждёт порты); затем добиваем свои процессы и ждём
  # их выхода, чтобы освободились handles dll. True = стек был остановлен.
  $own = @(Get-OwnStackProcesses $Dir)
  if ($own.Count -eq 0) { return $false }
  Write-Host "  останавливаю свой стек перед обновлением: $(@($own | ForEach-Object { "$($_.Name) pid $($_.ProcessId)" }) -join ', ')"
  $tray = Join-Path $Dir 'llama-tray.py'
  $pyw = ''
  $pp = Join-Path $Dir 'python.path'
  if (Test-Path $pp) { $c = (Get-Content -LiteralPath $pp -Raw).Trim(); if ($c -and (Test-Path $c)) { $pyw = $c } }
  if (-not $pyw) { $c = Join-Path $Dir 'runtime\python\python.exe'; if (Test-Path $c) { $pyw = $c } }
  if ($pyw -and (Test-Path $tray)) {
    $code = Invoke-Native $pyw @($tray, '--stop-stack')
    if ($code -ne 0) { Add-Warn "tray --stop-stack вернул код $code - останавливаю процессы напрямую" }
  }
  foreach ($p in @(Get-OwnStackProcesses $Dir)) {
    Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
  }
  $deadline = (Get-Date).AddSeconds(15)
  while ($true) {
    $left = @(Get-OwnStackProcesses $Dir)
    if ($left.Count -eq 0) { break }
    if ((Get-Date) -ge $deadline) {
      throw "не удалось остановить свои процессы стека: $(@($left | ForEach-Object { "$($_.Name) pid $($_.ProcessId)" }) -join ', '). Закройте их вручную и повторите установку."
    }
    Start-Sleep -Milliseconds 500
  }
  Write-Host "  стек остановлен, файлы свободны"
  return $true
}

function Start-OwnStack([string]$Dir, [string]$PythonW) {
  # Возврат стека после успешного обновления: трей без --no-autostart-stack
  # поднимает Slate, Slate autoload'ом возвращает модель. Второй трей из
  # задачи мастера «Запустить Slate» выйдет по mutex - дубля не будет.
  $tray = Join-Path $Dir 'llama-tray.py'
  if (-not $PythonW -or -not (Test-Path $tray)) { return }
  $cmdline = '"{0}" "{1}"' -f $PythonW, $tray
  $r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = $cmdline; CurrentDirectory = $Dir }
  if ($r.ReturnValue -ne 0) { Add-Warn "трей не запустился после обновления (WMI ReturnValue=$($r.ReturnValue)) - запустите Slate ярлыком" }
  else { Write-Host "  стек поднят обратно: трей pid $($r.ProcessId)" }
}

function Save-Result {
  $script:result.runtime = @()
  if (Test-Path $runtimeLog) {
    try { $script:result.runtime = Get-Content -LiteralPath $runtimeLog -Raw | ConvertFrom-Json } catch { }
  }
  [IO.File]::WriteAllText((Join-Path $logDir 'install-result.json'),
    ($script:result | ConvertTo-Json -Depth 8), (New-Object Text.UTF8Encoding($false)))
}

try {
  if (-not $PayloadDir) { $PayloadDir = Join-Path $PSScriptRoot 'payload' }
  # абсолютный путь: иначе Get-ChildItem FullName не сойдётся с Substring($monitorSrc.Length)
  if (Test-Path $PayloadDir) { $PayloadDir = (Resolve-Path -LiteralPath $PayloadDir).Path }
  if (-not $PinsPath) { $PinsPath = Join-Path $PSScriptRoot 'pins.json' }
  $fetch = Join-Path $PayloadDir 'fetch-runtime.ps1'
  if (-not (Test-Path $PayloadDir)) { throw "Не найдена папка payload: $PayloadDir" }
  if (-not (Test-Path $PinsPath)) { throw "Не найден pins.json: $PinsPath" }
  if (-not (Test-Path $fetch)) { throw "Не найден fetch-runtime.ps1: $fetch" }

  New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
  New-Item -ItemType Directory -Force -Path (Join-Path $InstallDir 'models') | Out-Null
  New-Item -ItemType Directory -Force -Path $logDir | Out-Null
  $transcriptPath = Join-Path $logDir 'install-core.log'
  try { Start-Transcript -Path $transcriptPath -Append -ErrorAction Stop | Out-Null } catch {}

  Write-Host "[1/7] Рантайм"
  # свой работающий стек держит dll/exe рантайма - гасим до перезаписи
  if ($WhatIf) {
    $own = @(Get-OwnStackProcesses $InstallDir)
    if ($own.Count -gt 0) { Write-Host "  будет остановлен свой стек: $(@($own | ForEach-Object { "$($_.Name) pid $($_.ProcessId)" }) -join ', ')" }
  } else {
    $stoppedStack = Stop-OwnStack $InstallDir
    $result.stopped_stack = $stoppedStack
  }
  $fetchArgs = @('-NoProfile','-ExecutionPolicy','Bypass','-File',$fetch,
    '-InstallDir',$InstallDir,'-PinsPath',$PinsPath,'-Components',$Components)
  if ($Cpu) { $fetchArgs += '-Cpu' }
  if ($OfflineDir) { $fetchArgs += @('-OfflineDir',$OfflineDir) }
  if ($Force) { $fetchArgs += '-Force' }
  if ($WhatIf) { $fetchArgs += '-WhatIf' }
  $fetchOut = & powershell @fetchArgs 2>&1
  $fetchCode = $LASTEXITCODE
  $fetchOut | ForEach-Object { Write-Host $_ }
  if ($fetchCode -ne 0) { throw "fetch-runtime.ps1 завершился с кодом $fetchCode" }

  # 13a: Strata ставится как терминальный бандл (bin\strata.cmd со своим python)
  # или старой сборкой (strata.exe). Проверяем точку входа после распаковки:
  # иначе мастер «успешен», а Slate не видит провайдера. Ошибка называет искомое.
  if (@($Components.Split(',') | ForEach-Object { $_.Trim().ToLowerInvariant() }) -contains 'strata') {
    if ($WhatIf) {
      Write-Host "  будет проверена точка входа Strata (bin\strata.cmd / strata.exe)"
    } else {
      $strataRoot = Join-Path $InstallDir 'tools\strata'
      $strataEntry = Find-StrataEntry $strataRoot
      if (-not $strataEntry) {
        throw ("Strata установлена, но точка входа не найдена: искали " +
               (Get-StrataSearchedNames) + " в " + $strataRoot)
      }
      $result.strata_entry = $strataEntry
      Write-Host "  Strata: $strataEntry"
    }
  }

  Write-Host "[2/7] Python"
  $py = Resolve-Python $InstallDir
  if ($py.Version -lt [version]'3.12') { throw "Python $($py.Version) слишком старый, нужен 3.12+" }
  if ($py.Bits -ne 64) { throw "Python 32-бит ($($py.Path)), нужен 64-битный" }
  $pythonW = Join-Path (Split-Path $py.Path) 'pythonw.exe'
  if (-not (Test-Path $pythonW)) { $pythonW = $py.Path }
  $result.python = $py.Path; $result.pythonw = $pythonW
  Write-Host "  Python: $($py.Path) ($($py.Version), $($py.Bits)-bit)"
  # зависимости трея/монитора (pystray/Pillow/psutil/pynvml) - выбранным python
  Ensure-Packages $py.Path

  Write-Host "[3/7] Порты"
  $EnginePort = Test-PortFree $EnginePort 'engine'
  $SlatePort = Test-PortFree $SlatePort 'slate'
  $result.ports = @{ engine = $EnginePort; slate = $SlatePort }
  Write-Host "  движок :$EnginePort, Slate :$SlatePort"

  Write-Host "[4/7] api.key"
  $keyPath = Join-Path $InstallDir 'api.key'
  if (Test-Path $keyPath) { Write-Host "  уже есть, оставляю" }
  elseif ($WhatIf) { Write-Host "  будет создан: $keyPath" }
  else { New-ApiKey $keyPath | Out-Null; $result.key_created = $true; Write-Host "  создан: $keyPath" }

  Write-Host "[5/7] Файлы и скрипты"
  $required = @(
    'start-engine.bat.tpl',
    'slate-run.bat.tpl',
    'stack-up.ps1',
    'slate-restart.ps1',
    'llama-tray.py',
    'llama-tray.vbs',
    'llama-tray.ico',
    'uninstall.ps1'
  )
  $optional = @(
    'dl-model.py',
    'chunked_dl.py',
    'fitprobe.py',
    'apply_fit.py',
    'fit_check.py',
    'clean-old-models.ps1',
    'bench-model.ps1',
    'tune-configs.ps1',
    'monitor\slate-restart.ps1'
  )
  foreach ($f in ($required + $optional)) {
    $src = Join-Path $PayloadDir $f
    if (-not (Test-Path $src)) {
      if ($required -contains $f) { throw "в payload нет обязательного файла: $f" }
      else { Add-Warn "в payload нет необязательного файла: $f"; continue }
    }
    $dst = Join-Path $InstallDir $f
    if ($WhatIf) { Write-Host "  будет скопирован: $f"; $result.copied += $f; continue }
    if (Copy-WithBackup $src $dst) { $result.copied += $f; Write-Host "  скопирован: $f" } else { Write-Host "  без изменений: $f" }
  }
  # monitor/ (без runtime state/logs/settings)
  $monitorSrc = Join-Path $PayloadDir 'monitor'
  if (-not (Test-Path $monitorSrc)) { throw "в payload нет папки: monitor" }
  $monitorDst = Join-Path $InstallDir 'monitor'
  if (-not $WhatIf) { New-Item -ItemType Directory -Force -Path $monitorDst | Out-Null }
  $excludeNames = @('slate.settings.json','model-settings.json','slate.state.json','models-preset.ini','provider.json','router-engine.bat','api.key')
  $excludeExt = @('.log','.out','.err','.pid','.jsonl')
  Get-ChildItem -LiteralPath $monitorSrc -Recurse -File | ForEach-Object {
    $rel = $_.FullName.Substring($monitorSrc.Length).TrimStart('\')
    if ($_.Name -eq 'slate-run.bat') { return }  # генерируется из slate-run.bat.tpl ниже
    if ($excludeNames -contains $_.Name) { return }
    if ($excludeExt -contains $_.Extension.ToLowerInvariant()) { return }
    if ($rel -match '(^|\\)(logs|__pycache__)(\\|$)') { return }
    $dst = Join-Path $monitorDst $rel
    $dstDir = Split-Path -Parent $dst
    if ($WhatIf) { Write-Host "  будет скопирован: monitor\$rel"; $result.copied += "monitor\$rel"; return }
    if (-not (Test-Path $dstDir)) { New-Item -ItemType Directory -Force -Path $dstDir | Out-Null }
    if (Copy-WithBackup $_.FullName $dst) { $result.copied += "monitor\$rel" }
  }

  # pins.json остаётся в {app}\installer: runtime-установка Strata из Slate UI
  # читает его как источник правды (без него — встроенная константа в slate.py)
  $pinsDst = Join-Path $InstallDir 'installer\pins.json'
  if ($WhatIf) { Write-Host "  будет скопирован: installer\pins.json"; $result.copied += 'installer\pins.json' }
  elseif (Copy-WithBackup $PinsPath $pinsDst) { $result.copied += 'installer\pins.json'; Write-Host "  скопирован: installer\pins.json" }

  # slate-run.bat: генерируем из шаблона с выбранными python/портами (slate.py
  # получает порты через CLI --port/--upstream, CONF не патчим). Портативный
  # fallback из payload (%~dp0 + python.path) работает и без генерации.
  $slateRunBat = Join-Path $InstallDir 'monitor\slate-run.bat'
  $slateRunVars = @{ PYTHON = $py.Path; SLATE_PORT = "$SlatePort"; ENGINE_PORT = "$EnginePort" }
  if ($WhatIf) {
    Write-Host "  будет создан: monitor\slate-run.bat (python: $($py.Path), порты $SlatePort/$EnginePort)"
    $result.copied += 'monitor\slate-run.bat'
  } else {
    $tmpBat = Join-Path $env:TEMP ('slate-run-' + [guid]::NewGuid().ToString('n') + '.bat')
    Write-StartBat $tmpBat (Join-Path $PayloadDir 'slate-run.bat.tpl') $slateRunVars
    if (Copy-WithBackup $tmpBat $slateRunBat) { $result.copied += 'monitor\slate-run.bat'; Write-Host "  создан: monitor\slate-run.bat" }
    else { Write-Host "  без изменений: monitor\slate-run.bat" }
    Remove-Item -LiteralPath $tmpBat -Force
  }

  # выбранные порты - в скопированные файлы (как legacy install.ps1:480-484).
  # Старые порты читаем из только что скопированного трея (дефолты payload),
  # а не из параметров мастера. monitor\slate.py НЕ патчим: порты он получает
  # через CLI (--port/--upstream) из сгенерированного monitor\slate-run.bat.
  $portFiles = @('llama-tray.py', 'stack-up.ps1', 'slate-restart.ps1', 'monitor\slate-restart.ps1')
  if ($WhatIf) {
    Write-Host "  будут прописаны порты Slate=$SlatePort движок=$EnginePort в: $($portFiles -join ', ')"
  } else {
    $old = Get-FilePorts (Join-Path $InstallDir 'llama-tray.py')
    foreach ($rel in $portFiles) {
      if (Set-FilePorts (Join-Path $InstallDir $rel) $old.Slate $old.Engine $SlatePort $EnginePort) {
        Write-Host "  порты прописаны: $rel"
      }
    }
  }

  Write-Host "[6/7] start-engine.bat"
  $batPath = Join-Path $InstallDir 'start-engine.bat'
  $tpl = Join-Path $PayloadDir 'start-engine.bat.tpl'
  if (Test-Path $batPath) {
    Write-Host "  уже есть, оставляю: $batPath"
    # bat - собственность Slate (модель/флаги): не переписываем, только предупреждаем
    $bm = [regex]::Match((Get-Content -LiteralPath $batPath -Raw), '(?m)(?:^|[ \t])--port[ \t]+(\d{2,5})\b')
    if ($bm.Success -and [int]$bm.Groups[1].Value -ne $EnginePort) {
      Add-Warn "start-engine.bat слушает :$($bm.Groups[1].Value), а выбран :$EnginePort - поправьте порт через Slate (Модели -> Применить)"
    }
    $result.start_bat = $batPath
  } else {
    $model = Find-ModelForBat (Join-Path $InstallDir 'models')
    if (-not $model) {
      # заглушка с понятным сообщением
      $stub = @(
        '@echo off',
        'set "SLATE_HOME=%~dp0"',
        'if "%SLATE_HOME:~-1%"=="\" set "SLATE_HOME=%SLATE_HOME:~0,-1%"',
        'echo Модель не выбрана - откройте Slate ^> Модели (http://127.0.0.1:' + $SlatePort + '/setup)',
        'echo После выбора модели нажмите "Применить" - будет создан start-engine.bat.',
        'exit /b 1'
      ) -join "`r`n"
      if ($WhatIf) { Write-Host "  будет создан stub start-engine.bat (модель не выбрана)" }
      else { [IO.File]::WriteAllText($batPath, $stub + "`r`n", (New-Object Text.UTF8Encoding($false))); Write-Host "  создан stub: $batPath" }
      $result.start_bat = $batPath
    } else {
      $vars = @{
        ENGINE_EXE = (Join-Path $InstallDir 'bin\llama-server.exe')
        MODEL = $model
        PORT = "$EnginePort"
        SLATE_PORT = "$SlatePort"
        API_KEY_FILE = (Join-Path $InstallDir 'api.key')
        SLATE_HOME = $InstallDir
      }
      if ($WhatIf) { Write-Host "  будет создан start-engine.bat из шаблона (модель: $model)" }
      else { Write-StartBat $batPath $tpl $vars; Write-Host "  создан: $batPath" }
      $result.start_bat = $batPath
    }
  }

  Write-Host "[7/7] Автозапуск"
  $startup = Join-Path ([Environment]::GetFolderPath('Startup')) 'llama-tray.vbs'
  $tray = Join-Path $InstallDir 'llama-tray.py'
  $result.autostart = $WithAutostart.IsPresent
  if ($WithAutostart) {
    if ($WhatIf) { Write-Host "  будет создан: $startup" }
    else { Write-AutostartVbs (Join-Path $InstallDir 'python.path') $tray $startup; Write-Host "  создан: $startup" }
  } else { Write-Host "  пропущен (задача не выбрана)" }

  # сохранить python.path (для tray/vbs)
  if (-not $WhatIf) {
    [IO.File]::WriteAllText((Join-Path $InstallDir 'python.path'), $pythonW + "`n", (New-Object Text.UTF8Encoding($false)))
  }

  if ($stoppedStack) { Start-OwnStack $InstallDir $result.pythonw }
  $result.ok = $true
  Save-Result
  Write-Host ""
  Write-Host "Готово. InstallDir: $InstallDir" -ForegroundColor Green
  Write-Host "Python: $($result.python)"
  Write-Host "Порты: движок $EnginePort, Slate $SlatePort"
  try { Stop-Transcript | Out-Null } catch {}
  exit 0
}
catch {
  Add-Error $_.Exception.Message
  if ($stoppedStack) { Add-Warn 'стек был остановлен для обновления и не поднят обратно - запустите Slate ярлыком после устранения ошибки' }
  # error-путь обязан оставить отчёт: без каталога логов Save-Result падал
  # вторичной ошибкой, и мастер терял настоящую причину сбоя
  if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Force -Path $logDir | Out-Null }
  Save-Result
  try { Stop-Transcript | Out-Null } catch {}
  exit 1
}
