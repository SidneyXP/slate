#Requires -Version 5.1
<#
build-package.ps1 - пересобрать установочный пакет Llama Tray из живых файлов C:\llama.

Что делает:
  1) синхронизирует payload\ с каноническими файлами в -InstallDir
     (llama-tray.py/.vbs, stack-up.ps1, monitor\slate-restart.ps1);
  2) перерисовывает llama-tray.ico (make-icon.py, Pillow);
  3) собирает stage\ (плоская папка пакета) и LlamaTray-Setup.zip;
  4) печатает размеры и SHA256 готовых артефактов.

SFX-exe (IExpress) по умолчанию НЕ собирается: Касперский завершает такие
самораспаковщики как PDM:Trojan.Win32.Generic (ложное срабатывание на
извлечение CAB). Основной путь поставки - zip + install.bat, всё прозрачно.

Параметры: -InstallDir C:\llama | -WithSfx (опционально, legacy-сборка exe)
#>
param(
  [string]$InstallDir = 'C:\llama',
  [switch]$WithSfx
)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$payloadDir = Join-Path $root 'payload'
$stageDir = Join-Path $root 'stage'

function Resolve-PythonExe {
  $candidates = @(
    'C:\Python315\python.exe',
    (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python313\python.exe'),
    (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe')
  )
  foreach ($c in $candidates) { if (Test-Path $c) { return $c } }
  $cmd = Get-Command python -ErrorAction SilentlyContinue
  if ($cmd -and $cmd.Source -notlike '*\WindowsApps\*') { return $cmd.Source }
  throw 'Python не найден для make-icon.py'
}

# --- stage пересоздаём с нуля (только внутри папки установщика) ---
if (Test-Path $stageDir) {
  $resolvedStage = (Resolve-Path $stageDir).Path
  if (-not $resolvedStage.StartsWith($root, [StringComparison]::OrdinalIgnoreCase)) {
    throw "stage вне папки пакета, отказываюсь удалять: $resolvedStage"
  }
  Remove-Item -LiteralPath $stageDir -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $stageDir, $payloadDir | Out-Null

# --- канонические файлы из InstallDir ---
$canonical = [ordered]@{
  'llama-tray.py' = Join-Path $InstallDir 'llama-tray.py'
  'llama-tray.vbs' = Join-Path $InstallDir 'llama-tray.vbs'
  'stack-up.ps1' = Join-Path $InstallDir 'stack-up.ps1'
  'slate-restart.ps1' = Join-Path $InstallDir 'monitor\slate-restart.ps1'
}
foreach ($name in $canonical.Keys) {
  if (-not (Test-Path $canonical[$name])) { throw "нет канонического файла: $($canonical[$name])" }
  Copy-Item -LiteralPath $canonical[$name] -Destination (Join-Path $payloadDir $name) -Force
  Copy-Item -LiteralPath $canonical[$name] -Destination (Join-Path $stageDir $name) -Force
  Write-Host "payload+stage <= $($canonical[$name])"
}

# --- иконка: в канонику, payload и stage ---
$pythonExe = Resolve-PythonExe
$icoCanonical = Join-Path $InstallDir 'llama-tray.ico'
& $pythonExe (Join-Path $root 'make-icon.py') $icoCanonical
if ($LASTEXITCODE -ne 0) { throw "make-icon.py провалился (код $LASTEXITCODE)" }
Copy-Item -LiteralPath $icoCanonical -Destination (Join-Path $payloadDir 'llama-tray.ico') -Force
Copy-Item -LiteralPath $icoCanonical -Destination (Join-Path $stageDir 'llama-tray.ico') -Force

# --- файлы самого установщика в stage ---
foreach ($f in @('install.ps1', 'uninstall.ps1', 'install.bat', 'uninstall.bat', 'README.md', 'make-icon.py', 'build-package.ps1')) {
  Copy-Item -LiteralPath (Join-Path $root $f) -Destination (Join-Path $stageDir $f) -Force
}

# --- zip ---
$zipPath = Join-Path $root 'LlamaTray-Setup.zip'
Compress-Archive -Path (Join-Path $stageDir '*') -DestinationPath $zipPath -Force
Write-Host "zip: $zipPath"

# --- SFX exe через IExpress (.sed генерируется здесь же; только по явному -WithSfx) ---
if ($WithSfx) {
  Write-Warning 'Собираешь IExpress SFX: Касперский может завершить exe как PDM:Trojan.Win32.Generic (ложный детект на самораспаковку CAB).'
  $exePath = Join-Path $root 'LlamaTray-Setup.exe'
  $sedPath = Join-Path $root 'LlamaTray-Setup.sed'
  $stageFiles = @(Get-ChildItem -LiteralPath $stageDir -File | Sort-Object Name)
  $sb = New-Object Text.StringBuilder
  $add = { param([string]$s) [void]$sb.AppendLine($s) }
  & $add '[Version]'
  & $add 'Class=IEXPRESS'
  & $add 'SEDVersion=3'
  & $add '[Options]'
  & $add 'PackagePurpose=InstallApp'
  & $add 'ShowInstallProgramWindow=1'
  & $add 'HideExtractAnimation=1'
  & $add 'UseLongFileName=1'
  & $add 'InsideCompressed=0'
  & $add 'CAB_FixedSize=0'
  & $add 'CAB_ResvCodeSigning=0'
  & $add 'RebootMode=N'
  & $add 'InstallPrompt=%InstallPrompt%'
  & $add 'DisplayLicense=%DisplayLicense%'
  & $add 'FinishMessage=%FinishMessage%'
  & $add 'TargetName=%TargetName%'
  & $add 'FriendlyName=%FriendlyName%'
  & $add 'AppLaunched=%AppLaunched%'
  & $add 'PostInstallCmd=%PostInstallCmd%'
  & $add 'AdminQuietInstCmd=%AdminQuietInstCmd%'
  & $add 'UserQuietInstCmd=%UserQuietInstCmd%'
  & $add 'SourceFiles=SourceFiles'
  & $add '[Strings]'
  & $add 'InstallPrompt='
  & $add 'DisplayLicense='
  & $add 'FinishMessage='
  & $add "TargetName=$exePath"
  & $add 'FriendlyName=Llama Tray Setup'
  & $add 'AppLaunched=powershell -NoProfile -ExecutionPolicy Bypass -File install.ps1'
  & $add 'PostInstallCmd=<None>'
  & $add 'AdminQuietInstCmd='
  & $add 'UserQuietInstCmd='
  for ($i = 0; $i -lt $stageFiles.Count; $i++) { & $add ('FILE{0}="{1}"' -f $i, $stageFiles[$i].Name) }
  & $add '[SourceFiles]'
  $stageForSed = $stageDir
  if (-not $stageForSed.EndsWith('\')) { $stageForSed += '\' }
  & $add "SourceFiles0=$stageForSed"
  & $add '[SourceFiles0]'
  for ($i = 0; $i -lt $stageFiles.Count; $i++) { & $add ("%FILE{0}%=" -f $i) }
  [IO.File]::WriteAllText($sedPath, $sb.ToString(), [Text.Encoding]::ASCII)
  Write-Host "sed: $sedPath (файлов в пакете: $($stageFiles.Count))"
  $buildStart = Get-Date
  & iexpress.exe /Q /N $sedPath
  # iexpress /Q возвращается сразу, сборка идёт в фоне - ждём новый exe
  $built = $false
  for ($i = 1; $i -le 90; $i++) {
    if ((Test-Path $exePath) -and (Get-Item $exePath).LastWriteTime -ge $buildStart) { $built = $true; break }
    Start-Sleep -Seconds 1
  }
  Get-ChildItem -LiteralPath $root -Filter '~*.DDF' -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue
  if (-not $built) { throw "IExpress не создал $exePath за 90 секунд - смотри $sedPath" }
  Write-Host "exe: $exePath"
}

Write-Host '== Артефакты =='
foreach ($art in @($zipPath, (Join-Path $root 'LlamaTray-Setup.exe'))) {
  if (Test-Path $art) {
    $h = (Get-FileHash $art -Algorithm SHA256).Hash
    Write-Host ("{0}  {1} bytes  sha256={2}" -f $art, (Get-Item $art).Length, $h)
  }
}
Write-Host 'Готово. Основной артефакт - zip (install.bat внутри); exe собирается только с -WithSfx и может ложно ловиться антивирусами.'
