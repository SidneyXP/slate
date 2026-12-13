param(
  [Parameter(Mandatory=$true)][string]$InstallDir,
  [Parameter(Mandatory=$true)][string]$PinsPath,
  [string]$Components = "llama,python",
  [switch]$Cpu,
  [string]$OfflineDir = "",
  [switch]$Force,
  [switch]$WhatIf
)

$ErrorActionPreference = "Stop"
function Info([string]$m) { Write-Host "[fetch-runtime] $m" }
function Ensure-Dir([string]$p) { if (-not (Test-Path $p)) { New-Item -ItemType Directory -Force -Path $p | Out-Null } }

if (-not (Test-Path $PinsPath)) { throw "pins.json not found: $PinsPath" }
$pins = Get-Content $PinsPath -Raw | ConvertFrom-Json
$want = @($Components.Split(",") | ForEach-Object { $_.Trim().ToLower() } | Where-Object { $_ })
if ($want.Count -eq 0) { throw "no components requested" }

$logs = Join-Path $InstallDir "logs"
$runtimeDir = Join-Path $InstallDir "runtime"
$markerPath = Join-Path $runtimeDir ".installed.json"
$tempRoot = Join-Path $env:TEMP "slate-install"
Ensure-Dir $logs
Ensure-Dir $runtimeDir
Ensure-Dir $tempRoot

$marker = @{ components = @{} }
if (Test-Path $markerPath) {
  try { $marker = Get-Content $markerPath -Raw | ConvertFrom-Json -AsHashtable } catch { $marker = @{ components = @{} } }
}
if (-not $marker.components) { $marker = @{ components = @{} } }

function Get-Pinned([string]$Url, [string]$File, [string]$Sha, [string]$WorkDir) {
  $dest = Join-Path $WorkDir $File
  $part = Join-Path $WorkDir ($Sha + ".part")
  $offline = ""
  if ($OfflineDir) { $offline = Join-Path $OfflineDir $File }
  if (Test-Path $offline) {
    Info "using offline: $File"
    Copy-Item $offline $dest -Force
  } else {
    Info "downloading: $Url"
    if (Test-Path $part) { Remove-Item $part -Force }
    Invoke-WebRequest -Uri $Url -OutFile $part -UseBasicParsing
    Move-Item $part $dest -Force
  }
  $got = (Get-FileHash $dest -Algorithm SHA256).Hash.ToLower()
  if ($got -ne $Sha.ToLower()) {
    if (Test-Path $dest) { Remove-Item $dest -Force }
    if (Test-Path $part) { Remove-Item $part -Force }
    throw "sha256 не совпал: $File (expected $Sha, got $got)"
  }
  return $dest
}

function Expand-ArchiveFile([string]$Archive, [string]$OutDir) {
  if (Test-Path $OutDir) { Remove-Item -Recurse -Force $OutDir }
  Ensure-Dir $OutDir
  if ($Archive -match '\.zip$') {
    Expand-Archive -Path $Archive -DestinationPath $OutDir -Force
  } elseif ($Archive -match '\.(tar\.gz|tgz)$') {
    # tar.exe is available on modern Windows; use it.
    $tar = Get-Command tar.exe -ErrorAction SilentlyContinue
    if (-not $tar) { throw "tar.exe not found for $Archive" }
    & $tar.Source -xzf $Archive -C $OutDir
    if ($LASTEXITCODE -ne 0) { throw "tar extract failed: $Archive" }
  } else {
    throw "unsupported archive: $Archive"
  }
}

function Copy-Tree([string]$Src, [string]$Dst) {
  Ensure-Dir $Dst
  Get-ChildItem -Path $Src -Force | ForEach-Object {
    Copy-Item -Path $_.FullName -Destination (Join-Path $Dst $_.Name) -Recurse -Force
  }
}

$runtimeLog = @{ installed = @(); ts = (Get-Date).ToString("o") }
$existingLog = Join-Path $logs "runtime.json"
if (Test-Path $existingLog) {
  try { $runtimeLog = Get-Content $existingLog -Raw | ConvertFrom-Json -AsHashtable } catch { }
  if (-not $runtimeLog.installed) { $runtimeLog = @{ installed = @(); ts = (Get-Date).ToString("o") } }
}

foreach ($comp in $want) {
  if (-not ($pins.PSObject.Properties.Name -contains $comp)) { throw "unknown component in pins: $comp" }
  $spec = $pins.$comp
  $version = [string]$spec.version
  $markKey = $comp
  $prev = $null
  if ($marker.components.ContainsKey($markKey)) { $prev = $marker.components[$markKey] }
  if (-not $Force -and $prev -and $prev.version -eq $version) {
    Info "$comp $version already installed (skip; use -Force to reinstall)"
    continue
  }

  $arts = @($spec.artifacts)
  if ($comp -eq "llama") {
    if ($Cpu) { $arts = @($arts | Where-Object { $_.cpu_fallback -eq $true }) }
    else { $arts = @($arts | Where-Object { -not $_.cpu_fallback }) }
    if ($arts.Count -eq 0) { throw "no llama artifacts selected" }
  }

  foreach ($art in $arts) {
    $file = [string]$art.file
    $url = [string]$art.url
    $sha = [string]$art.sha256
    $extract = [string]$art.extract
    $target = Join-Path $InstallDir $extract
    if ($WhatIf) {
      Info "WHATIF $comp $version $file -> $target"
      continue
    }
    $work = Join-Path $tempRoot ([guid]::NewGuid().ToString("n"))
    Ensure-Dir $work
    try {
      $archive = Get-Pinned -Url $url -File $file -Sha $sha -WorkDir $work
      $out = Join-Path $work "out"
      Expand-ArchiveFile -Archive $archive -OutDir $out

      if ($comp -eq "llama") {
        Ensure-Dir $target
        # copy exes and dlls from archive
        Get-ChildItem -Path $out -Recurse -File | Where-Object { $_.Extension -in ".exe",".dll" } | ForEach-Object {
          Copy-Item $_.FullName -Destination (Join-Path $target $_.Name) -Force
        }
      } elseif ($comp -eq "python") {
        # archive contains python/* ; copy its contents to runtime/python
        $src = $out
        $pyDir = Join-Path $out "python"
        if (Test-Path $pyDir) { $src = $pyDir }
        Ensure-Dir $target
        Copy-Tree -Src $src -Dst $target
      } elseif ($comp -eq "strata") {
        Ensure-Dir $target
        Copy-Tree -Src $out -Dst $target
      } else {
        # generic: copy all to target
        Ensure-Dir $target
        Copy-Tree -Src $out -Dst $target
      }

      $bytes = (Get-Item $archive).Length
      $runtimeLog.installed += @{ component = $comp; version = $version; file = $file; sha256 = $sha.ToLower(); bytes = $bytes; extract = $extract }
      Info "installed $comp $file"
    } finally {
      if (Test-Path $work) { Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue }
    }
  }

  $marker.components[$markKey] = @{ version = $version; ts = (Get-Date).ToString("o") }
}

if (-not $WhatIf) {
  $runtimeLog.ts = (Get-Date).ToString("o")
  $runtimeLog | ConvertTo-Json -Depth 8 | Set-Content -Path (Join-Path $logs "runtime.json") -Encoding utf8
  $marker | ConvertTo-Json -Depth 8 | Set-Content -Path $markerPath -Encoding utf8
  Info "runtime.json written"
} else {
  Info "WHATIF done"
}
