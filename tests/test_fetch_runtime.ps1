$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$fetch = Join-Path $root "installer\payload\fetch-runtime.ps1"
if (-not (Test-Path $fetch)) { throw "missing fetch-runtime.ps1" }

function New-Tmp([string]$name) {
  $d = Join-Path $env:TEMP ("slate-test-" + $name + "-" + [guid]::NewGuid().ToString("n"))
  New-Item -ItemType Directory -Force -Path $d | Out-Null
  return $d
}

# --- case 1: good hash, offline dir, extraction ---
$tmp = New-Tmp "ok"
try {
  $payload = Join-Path $tmp "payload"
  New-Item -ItemType Directory -Force -Path $payload | Out-Null
  Set-Content -Path (Join-Path $payload "llama-server.exe") -Value "BIN" -Encoding ascii
  Set-Content -Path (Join-Path $payload "llama.dll") -Value "DLL" -Encoding ascii
  $zip = Join-Path $tmp "pkg.zip"
  Compress-Archive -Path (Join-Path $payload "*") -DestinationPath $zip -Force
  $sha = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()

  $pins = @{
    llama = @{
      version = "test1"
      artifacts = @(@{
        file = "pkg.zip"; url = "https://example.invalid/pkg.zip"; sha256 = $sha; extract = "bin/"
      })
    }
  } | ConvertTo-Json -Depth 6
  $pinsPath = Join-Path $tmp "pins.json"
  Set-Content -Path $pinsPath -Value $pins -Encoding utf8

  $install = Join-Path $tmp "app"
  & powershell -NoProfile -ExecutionPolicy Bypass -File $fetch -InstallDir $install -PinsPath $pinsPath -Components llama -OfflineDir $tmp
  if ($LASTEXITCODE -ne 0) { throw "fetch-runtime failed: $LASTEXITCODE" }

  if (-not (Test-Path (Join-Path $install "bin\llama-server.exe"))) { throw "exe not extracted" }
  if (-not (Test-Path (Join-Path $install "bin\llama.dll"))) { throw "dll not extracted" }
  $rt = Join-Path $install "logs\runtime.json"
  if (-not (Test-Path $rt)) { throw "runtime.json missing" }
  $j = Get-Content $rt -Raw | ConvertFrom-Json
  if ($j.installed.Count -lt 1) { throw "runtime.json empty" }
  if ($j.installed[0].sha256 -ne $sha) { throw "sha mismatch in runtime.json" }
  Write-Host "ok good hash"
} finally { Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue }

# --- case 2: bad hash -> fails, no extracted files ---
$tmp = New-Tmp "bad"
try {
  $payload = Join-Path $tmp "payload"
  New-Item -ItemType Directory -Force -Path $payload | Out-Null
  Set-Content -Path (Join-Path $payload "llama-server.exe") -Value "BIN" -Encoding ascii
  $zip = Join-Path $tmp "pkg.zip"
  Compress-Archive -Path (Join-Path $payload "*") -DestinationPath $zip -Force
  $pins = @{
    llama = @{
      version = "test1"
      artifacts = @(@{
        file = "pkg.zip"; url = "https://example.invalid/pkg.zip"; sha256 = ("0" * 64); extract = "bin/"
      })
    }
  } | ConvertTo-Json -Depth 6
  $pinsPath = Join-Path $tmp "pins.json"
  Set-Content -Path $pinsPath -Value $pins -Encoding utf8
  $install = Join-Path $tmp "app"
  $prevEAP = $ErrorActionPreference
  $ErrorActionPreference = "Continue"
  & powershell -NoProfile -ExecutionPolicy Bypass -File $fetch -InstallDir $install -PinsPath $pinsPath -Components llama -OfflineDir $tmp 2>$null | Out-Null
  $code = $LASTEXITCODE
  $ErrorActionPreference = $prevEAP
  if ($code -eq 0) { throw "bad hash should fail" }
  if (Test-Path (Join-Path $install "bin\llama-server.exe")) { throw "bad hash must not extract" }
  Write-Host "ok bad hash"
} finally { Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue }

# --- case 3: online branch, NO -OfflineDir (regression: Test-Path "" in PS 5.1) ---
# Get-Pinned до 52ac1ac делала `if (Test-Path $offline)` при $offline = "",
# и PS 5.1 бросал ParameterBindingValidationException - онлайн-установка
# падала на шаге 1/7. Сеть не нужна: artifact отдаётся file:/// URI.
$tmp = New-Tmp "online"
try {
  $payload = Join-Path $tmp "payload"
  New-Item -ItemType Directory -Force -Path $payload | Out-Null
  Set-Content -Path (Join-Path $payload "llama-server.exe") -Value "BIN" -Encoding ascii
  Set-Content -Path (Join-Path $payload "llama.dll") -Value "DLL" -Encoding ascii
  $zip = Join-Path $tmp "pkg.zip"
  Compress-Archive -Path (Join-Path $payload "*") -DestinationPath $zip -Force
  $sha = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
  $zipUri = "file:///" + $zip.Replace("\", "/")

  $pins = @{
    llama = @{
      version = "test-online"
      artifacts = @(@{
        file = "pkg.zip"; url = $zipUri; sha256 = $sha; extract = "bin/"
      })
    }
  } | ConvertTo-Json -Depth 6
  $pinsPath = Join-Path $tmp "pins.json"
  Set-Content -Path $pinsPath -Value $pins -Encoding utf8

  $install = Join-Path $tmp "app"
  & powershell -NoProfile -ExecutionPolicy Bypass -File $fetch -InstallDir $install -PinsPath $pinsPath -Components llama
  if ($LASTEXITCODE -ne 0) { throw "online fetch (no -OfflineDir) failed: $LASTEXITCODE" }
  if (-not (Test-Path (Join-Path $install "bin\llama-server.exe"))) { throw "online: exe not extracted" }
  if (-not (Test-Path (Join-Path $install "bin\llama.dll"))) { throw "online: dll not extracted" }
  Write-Host "ok online no offline dir"
} finally { Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue }

# --- case 4: rerun with same versions -> skip WITHOUT network (regression:
# ConvertFrom-Json -AsHashtable не существует в PS 5.1, catch сбрасывал маркер,
# и повторная установка качала все компоненты заново) ---
$tmp = New-Tmp "skip"
try {
  $payload = Join-Path $tmp "payload"
  New-Item -ItemType Directory -Force -Path $payload | Out-Null
  Set-Content -Path (Join-Path $payload "llama-server.exe") -Value "BIN" -Encoding ascii
  $zip = Join-Path $tmp "pkg.zip"
  Compress-Archive -Path (Join-Path $payload "*") -DestinationPath $zip -Force
  $sha = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
  $pins = @{
    llama = @{
      version = "test-skip"
      artifacts = @(@{
        file = "pkg.zip"; url = "https://example.invalid/pkg.zip"; sha256 = $sha; extract = "bin/"
      })
    }
  } | ConvertTo-Json -Depth 6
  $pinsPath = Join-Path $tmp "pins.json"
  Set-Content -Path $pinsPath -Value $pins -Encoding utf8

  $install = Join-Path $tmp "app"
  & powershell -NoProfile -ExecutionPolicy Bypass -File $fetch -InstallDir $install -PinsPath $pinsPath -Components llama -OfflineDir $tmp
  if ($LASTEXITCODE -ne 0) { throw "skip-case: first install failed: $LASTEXITCODE" }

  # второй запуск без -OfflineDir и с недоступным URL: обязан пропустить по маркеру
  $out = & powershell -NoProfile -ExecutionPolicy Bypass -File $fetch -InstallDir $install -PinsPath $pinsPath -Components llama 2>&1
  if ($LASTEXITCODE -ne 0) { throw "skip-case: rerun must skip without network, got $LASTEXITCODE" }
  if (-not (($out -join "`n") -match 'already installed')) { throw "skip-case: no skip message in output" }
  Write-Host "ok rerun skips installed"
} finally { Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue }

Write-Host "fetch-runtime tests ok"

# Явный успех: case 2 намеренно запускает powershell, который падает по bad hash,
# и оставляет $LASTEXITCODE = 1. GitHub Actions запускает шаг как
# `pwsh -Command ". '<script>'"`, а такой процесс наследует ненулевой
# $LASTEXITCODE последней native-команды — шаг краснел бы при зелёных тестах.
exit 0
