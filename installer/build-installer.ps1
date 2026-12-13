#Requires -Version 5.1
<#
build-installer.ps1 - собрать Setup.exe мастера (Inno Setup 6).

Что делает:
  1) синхронизирует payload\ с живыми файлами C:\llama (те же, что у zip-пакета);
  2) находит ISCC.exe (Inno Setup 6: Program Files или user-install);
  3) компилирует llama-stack.iss -> dist\LlamaStack-Setup.exe;
  4) печатает размер и SHA256.

Параметры: -InstallDir C:\llama
#>
param(
  [string]$InstallDir = 'C:\llama'
)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$payloadDir = Join-Path $root 'payload'

function Resolve-ISCC {
  $candidates = @(
    'C:\Program Files (x86)\Inno Setup 6\ISCC.exe',
    'C:\Program Files\Inno Setup 6\ISCC.exe',
    (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe')
  )
  foreach ($c in $candidates) { if (Test-Path $c) { return $c } }
  $cmd = Get-Command ISCC.exe -ErrorAction SilentlyContinue
  if ($cmd) { return $cmd.Source }
  throw 'ISCC.exe не найден. Поставьте Inno Setup 6: winget install JRSoftware.InnoSetup'
}

# --- payload: канонические файлы из InstallDir (как в build-package.ps1) ---
New-Item -ItemType Directory -Force -Path $payloadDir | Out-Null
$canonical = [ordered]@{
  'llama-tray.py' = Join-Path $InstallDir 'llama-tray.py'
  'llama-tray.vbs' = Join-Path $InstallDir 'llama-tray.vbs'
  'stack-up.ps1' = Join-Path $InstallDir 'stack-up.ps1'
  'slate-restart.ps1' = Join-Path $InstallDir 'monitor\slate-restart.ps1'
}
foreach ($name in $canonical.Keys) {
  if (-not (Test-Path $canonical[$name])) { throw "нет канонического файла: $($canonical[$name])" }
  Copy-Item -LiteralPath $canonical[$name] -Destination (Join-Path $payloadDir $name) -Force
  Write-Host "payload <= $($canonical[$name])"
}
$ico = Join-Path $InstallDir 'llama-tray.ico'
if (Test-Path $ico) { Copy-Item -LiteralPath $ico -Destination (Join-Path $payloadDir 'llama-tray.ico') -Force }

# --- Additional scripts for Python + packages + server (через галочки установщика) ---
$addScripts = @(
  'install-python.ps1',
  'install-packages.ps1',
  'download-server.ps1'
)
# Scripts live in C:\llama\installer\payload\ (relative to this build script)
$srcBase = 'C:\llama\installer\payload'
foreach ($s in $addScripts) {
  $src = Join-Path $srcBase $s
  if (Test-Path $src) {
    Copy-Item -LiteralPath $src -Destination (Join-Path $payloadDir $s) -Force
    Write-Host "payload <= $src"
  }
}

# --- Slate: полное дерево monitor\ со всеми правками, без пользовательского состояния ---
$slateSrc = Join-Path $InstallDir 'monitor'
$slateDst = Join-Path $payloadDir 'monitor'
if (-not (Test-Path -LiteralPath $slateSrc)) { throw "нет канонического каталога Slate: $slateSrc" }
if (Test-Path -LiteralPath $slateDst) { Remove-Item -LiteralPath $slateDst -Recurse -Force }
New-Item -ItemType Directory -Force -Path $slateDst | Out-Null
$excludedDirs = @('__pycache__', 'shots')
$excludedNames = @('slate.out', 'api.key', 'slate.settings.json', 'model-settings.json')
$slateFiles = @(Get-ChildItem -LiteralPath $slateSrc -Recurse -File -Force | Where-Object {
  $_.Name -notlike '*.bak' -and $_.Name -notlike '*-bak' -and
  $excludedNames -notcontains $_.Name -and
  -not (($_.FullName.Substring($slateSrc.Length) -split '\\' | Where-Object { $excludedDirs -contains $_ }).Count)
})
foreach ($f in $slateFiles) {
  $rel = $f.FullName.Substring($slateSrc.Length).TrimStart('\')
  $dest = Join-Path $slateDst $rel
  New-Item -ItemType Directory -Force -Path (Split-Path -Parent $dest) | Out-Null
  Copy-Item -LiteralPath $f.FullName -Destination $dest -Force
}
Write-Host ("payload <= {0} ({1} файлов Slate, без бэкапов/логов/настроек)" -f $slateSrc, $slateFiles.Count)

$iscc = Resolve-ISCC
Write-Host "ISCC: $iscc"
$iss = Join-Path $root 'llama-stack.iss'
& $iscc $iss
if ($LASTEXITCODE -ne 0) { throw "ISCC завершился с кодом $LASTEXITCODE" }

$exe = Join-Path $root 'dist\LlamaStack-Setup.exe'
if (-not (Test-Path $exe)) { throw "не найден результат: $exe" }
$h = (Get-FileHash $exe -Algorithm SHA256).Hash
Write-Host ''
Write-Host ("{0}  {1} bytes  sha256={2}" -f $exe, (Get-Item $exe).Length, $h) -ForegroundColor Green
