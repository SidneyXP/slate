#Requires -Version 5.1
<#
build-installer.ps1 - собрать Setup.exe мастера (Inno Setup 6).

Источник payload - git-checkout/worktree (по умолчанию $PSScriptRoot\..), а НЕ
живой C:\llama: сборка с живого дерева утаскивала в релиз локальное состояние
и расходилась с закоммиченным кодом (аудит Task 13b). Живую папку можно указать
явно через -SourceDir, но это осознанный выбор, а не дефолт.

Что делает:
  1) синхронизирует payload\ из -SourceDir (исключая local state, как установщик);
  2) структурно проверяет [Files] .iss: каждый Source существует (собран payload);
  3) если ISCC найден - компилирует llama-stack.iss -> dist\Slate-Setup.exe;
     если нет - печатает "ISCC absent" и структурный отчёт (Inno Setup ставит
     человек отдельно, этот скрипт его НЕ устанавливает);
  4) печатает размер и SHA256.

Параметры: -SourceDir <worktree> (по умолчанию ..\ от installer\),
           -CheckOnly (только синхронизация+структурные проверки),
           -SkipCompile (без компиляции)
#>
param(
  [string]$SourceDir = (Join-Path $PSScriptRoot '..'),
  [switch]$CheckOnly,
  [switch]$SkipCompile
)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$payloadDir = Join-Path $root 'payload'

function Resolve-ISCC {
  # $null - Inno Setup 6 не установлен: это НЕ повод ставить его из скрипта,
  # а повод отдать структурный отчёт «ISCC absent» (13e).
  $candidates = @(
    'C:\Program Files (x86)\Inno Setup 6\ISCC.exe',
    'C:\Program Files\Inno Setup 6\ISCC.exe',
    (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe')
  )
  foreach ($c in $candidates) { if (Test-Path $c) { return $c } }
  $cmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue
  if ($cmd) { return $cmd.Source }
  return $null
}

function Test-IssSources {
  # Структурная проверка без компилятора: все Source из [Files] на месте.
  $iss = Join-Path $root 'llama-stack.iss'
  if (-not (Test-Path -LiteralPath $iss)) { throw "нет .iss: $iss" }
  $text = [IO.File]::ReadAllText($iss)
  $all = [regex]::Matches($text, '(?m)^\s*Source:\s*"([^"]+)"')
  $missing = @()
  foreach ($m in $all) {
    $rel = $m.Groups[1].Value
    $full = Join-Path $root $rel
    if ($rel -match '[*?]') {
      $exists = @(Get-ChildItem -Path $full -Force -ErrorAction SilentlyContinue).Count -gt 0
    } else {
      $exists = Test-Path -LiteralPath $full
    }
    if (-not $exists) { $missing += $rel }
  }
  if ($missing.Count) {
    throw ("в .iss ссылки на отсутствующие файлы: " + ($missing -join ', '))
  }
  Write-Host ("структурная проверка: все Source .iss на месте ({0})" -f $all.Count)
}

# --- источник: checkout/worktree, не живая установка ---
if (-not (Test-Path -LiteralPath $SourceDir)) { throw "нет каталога -SourceDir: $SourceDir" }
$SourceDir = (Resolve-Path -LiteralPath $SourceDir).Path
if (-not (Test-Path -LiteralPath (Join-Path $SourceDir 'monitor\slate.py'))) {
  throw "SourceDir не похож на checkout Slate (нет monitor\slate.py): $SourceDir"
}
Write-Host "источник payload: $SourceDir"

# --- payload: канонические файлы из checkout ---
New-Item -ItemType Directory -Force -Path $payloadDir | Out-Null
$canonical = [ordered]@{
  'llama-tray.py' = Join-Path $SourceDir 'llama-tray.py'
  'stack-up.ps1' = Join-Path $SourceDir 'stack-up.ps1'
  'slate-restart.ps1' = Join-Path $SourceDir 'monitor\slate-restart.ps1'
}
foreach ($name in $canonical.Keys) {
  if (-not (Test-Path $canonical[$name])) { throw "нет канонического файла: $($canonical[$name])" }
  Copy-Item -LiteralPath $canonical[$name] -Destination (Join-Path $payloadDir $name) -Force
  Write-Host "payload <= $($canonical[$name])"
}
# llama-tray.vbs в checkout нет (он в .gitignore: при установке его пишет ядро),
# поэтому источник - committed payload. Если в SourceDir он есть (явно указана
# живая установка) - обновляем копию, как раньше.
$vbsSrc = Join-Path $SourceDir 'llama-tray.vbs'
$vbsDst = Join-Path $payloadDir 'llama-tray.vbs'
if (Test-Path $vbsSrc) {
  Copy-Item -LiteralPath $vbsSrc -Destination $vbsDst -Force
  Write-Host "payload <= $vbsSrc"
} elseif (-not (Test-Path $vbsDst)) {
  throw "нет llama-tray.vbs ни в SourceDir, ни в payload: $vbsDst"
}
$ico = Join-Path $SourceDir 'llama-tray.ico'
if (Test-Path $ico) { Copy-Item -LiteralPath $ico -Destination (Join-Path $payloadDir 'llama-tray.ico') -Force }

# --- Скрипты установки (онлайн-рантайм, без тяжёлых бинарников) ---
# fetch-runtime.ps1 живёт только в payload (это и есть источник); остальные
# проверяем, чтобы .iss не сослался на отсутствующий файл.
$payloadScripts = @(
  (Join-Path $payloadDir 'fetch-runtime.ps1'),
  (Join-Path $payloadDir 'start-engine.bat.tpl'),
  (Join-Path $payloadDir 'uninstall.ps1')
)
foreach ($src in $payloadScripts) {
  if (-not (Test-Path -LiteralPath $src)) { throw "Нет файла payload: $src" }
  Write-Host "payload ok: $src"
}
# pins.json проверяем: .iss кладёт его из папки установщика прямо во временный
# payload (payload\pins.json не нужен - не плодим untracked артефакт)
$pins = Join-Path $root 'pins.json'
if (-not (Test-Path $pins)) { throw "Нет pins.json: $pins" }
Write-Host "pins ok: $pins"

# --- Slate: полное дерево monitor\ из checkout, без пользовательского состояния ---
$slateSrc = Join-Path $SourceDir 'monitor'
$slateDst = Join-Path $payloadDir 'monitor'
if (-not (Test-Path -LiteralPath $slateSrc)) { throw "нет monitor\ в SourceDir: $slateSrc" }
New-Item -ItemType Directory -Force -Path $slateDst | Out-Null
$excludedDirs = @('__pycache__', 'shots', 'logs')
# payload-only файлы: committed портативный fallback slate-run.bat генерируется
# install-core из шаблона, в worktree его нет - поэтому каталог НЕ стираем.
$preserved = @('slate-run.bat')
$excludedNames = @(
  'slate.out', 'api.key', 'slate.settings.json', 'model-settings.json', 'slate-run.bat',
  'provider.json', 'models-preset.ini', 'slate.state.json', 'router-engine.bat',
  'components-state.json', 'update-backup.json', '.update-argv.json',
  'Thumbs.db', '.DS_Store'
)
$excludedPatterns = @(
  'fit-*', 'setup-bench-*', '*.jsonl', '*.out', '*.out.old', '*.dir', '*.err',
  '*.tmp', '*.log', '.update-backup-*',
  'slate.settings.json.*', 'slate.state.json.*', 'model-settings.json.*',
  'start-engine.bat.*'
)
# dev-инструменты дерева разработки в релиз не едут (аудит Task 11/13b):
# это не runtime-модули, их не импортирует slate.py/slate_setup.py/slate_update.py.
$devOnly = @(
  'REVIEW.md', 'apply_fit.py', 'authcheck.py', 'cdpshot.py', 'enc_check.py',
  'final_bench.py', 'find_patches.py', 'fit_ab.py', 'fit_check.py', 'fit_note.py',
  'fit_probe_layers.py', 'fitinit.py', 'fitprobe.py', 'fix_mojibake.py', 'look.py',
  'occupancy_plan_test.py', 'occupancy_test.py', 'setup_bench.py', 'smoke.py',
  'smoke_pages.py', 'streamcheck.py', 'trtools.py', 'wire_pages.py', 'NEXT-PROMPT.md'
)
function Test-ExcludedName([string]$Name) {
  if ($excludedNames -contains $Name) { return $true }
  if ($devOnly -contains $Name) { return $true }
  foreach ($pat in $excludedPatterns) { if ($Name -like $pat) { return $true } }
  return $false
}
$slateFiles = @(Get-ChildItem -LiteralPath $slateSrc -Recurse -File -Force | Where-Object {
  $_.Name -notlike '*.bak' -and $_.Name -notlike '*-bak' -and
  -not (Test-ExcludedName $_.Name) -and
  -not (($_.FullName.Substring($slateSrc.Length) -split '\\' | Where-Object { $excludedDirs -contains $_ }).Count)
})
foreach ($f in $slateFiles) {
  $rel = $f.FullName.Substring($slateSrc.Length).TrimStart('\')
  $dest = Join-Path $slateDst $rel
  New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dest) | Out-Null
  Copy-Item -LiteralPath $f.FullName -Destination $dest -Force
}
Write-Host ("payload <= {0} ({1} файлов Slate, без бэкапов/логов/настроек)" -f $slateSrc, $slateFiles.Count)
# устаревшие файлы payload\monitor (кроме payload-only) - предупреждение, не удаление
$stale = @(Get-ChildItem -LiteralPath $slateDst -Recurse -File -Force | Where-Object {
  $rel = $_.FullName.Substring($slateDst.Length).TrimStart('\')
  -not (Test-Path -LiteralPath (Join-Path $slateSrc $rel)) -and -not ($preserved -contains $_.Name)
})
if ($stale.Count) {
  Write-Warning ("в payload\monitor есть файлы, которых нет в SourceDir: " +
    (($stale | ForEach-Object { $_.FullName.Substring($slateDst.Length).TrimStart('\') }) -join ', '))
}

# --- структурные проверки: без ISCC и без компиляции ---
Test-IssSources

if ($CheckOnly) { Write-Host 'CheckOnly: компиляция пропущена'; exit 0 }
if ($SkipCompile) { Write-Host 'SkipCompile: компиляция пропущена'; exit 0 }

$iscc = Resolve-ISCC
if (-not $iscc) {
  # 13e: Inno Setup ставит человек/контроллер, скрипт его НЕ устанавливает.
  Write-Warning ("ISCC absent: Inno Setup 6 не найден. Setup.exe не собран; " +
    "структурные проверки пройдены. Установите Inno Setup 6 отдельно и повторите: " +
    "winget install JRSoftware.InnoSetup")
  Write-Host 'ISCC absent'
  exit 0
}
Write-Host "ISCC: $iscc"
$iss = Join-Path $root 'llama-stack.iss'
$out = @(& $iscc $iss 2>&1)
$code = $LASTEXITCODE
$out | ForEach-Object { Write-Host $_ }
$compiled = @($out | Select-String -SimpleMatch 'Successful compile').Count -gt 0
if ($code -ne 0 -or -not $compiled) {
  throw "ISCC не скомпилировал .iss (код $code): ищите ошибку в выводе выше"
}

$exe = Join-Path $root 'dist\Slate-Setup.exe'
if (-not (Test-Path $exe)) { throw "не найден результат: $exe" }
$h = (Get-FileHash $exe -Algorithm SHA256).Hash
Write-Host ''
Write-Host ("{0}  {1} bytes  sha256={2}" -f $exe, (Get-Item $exe).Length, $h) -ForegroundColor Green