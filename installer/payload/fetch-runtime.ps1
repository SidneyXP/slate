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

# PS 5.1 по умолчанию может согласовать только TLS 1.0/1.1, а GitHub (releases)
# отдаёт 1.2+: без этого Invoke-WebRequest падает «The underlying connection was closed».
try {
  [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
} catch { }

if (-not (Test-Path $PinsPath)) { throw "pins.json not found: $PinsPath" }
$pins = Get-Content $PinsPath -Raw | ConvertFrom-Json
# Компонент «llama» в старых пинах — это сборка PrismML в bin/: новые пины зовут
# её «prism» (id движка). Старое имя принимаем, если канонического ключа нет.
$canonical = @{ 'llama' = 'prism'; 'llama-upstream' = 'upstream' }
$pinNames = @($pins.PSObject.Properties.Name)
$want = @($Components.Split(",") | ForEach-Object { $_.Trim().ToLower() } | Where-Object { $_ } | ForEach-Object {
    $c = $_
    if ($canonical.ContainsKey($c) -and ($pinNames -contains $canonical[$c])) { $canonical[$c] } else { $c }
  })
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
  # PS 5.1: у ConvertFrom-Json нет -AsHashtable (это PS 7+). Молча падавший catch
  # сбрасывал маркер, и каждый запуск качал все компоненты заново. Конвертируем вручную.
  try {
    $m = Get-Content $markerPath -Raw | ConvertFrom-Json
    if ($m.components) {
      foreach ($p in $m.components.PSObject.Properties) {
        $entry = @{ version = [string]$p.Value.version }
        if ($p.Value.PSObject.Properties.Name -contains 'entry') { $entry.entry = [string]$p.Value.entry }
        $marker.components[$p.Name] = $entry
      }
    }
  } catch { $marker = @{ components = @{} } }
}
if (-not $marker.components) { $marker = @{ components = @{} } }

# tar.exe нужен для tar.gz (python runtime). Резолвим один раз: System32\tar.exe
# есть в Windows 10 1803+, плюс PATH (bsdtar) и Sysnative для 32-битного PS.
function Resolve-Tar {
  $t = Get-Command tar.exe -ErrorAction SilentlyContinue
  if ($t) { return $t.Source }
  foreach ($c in @((Join-Path $env:SystemRoot "System32\tar.exe"),
                   (Join-Path $env:SystemRoot "Sysnative\tar.exe"))) {
    if (Test-Path -LiteralPath $c) { return $c }
  }
  return ""
}

# Компоненты, которые едут как tar.gz: для них без tar.exe установка невозможна.
function Test-NeedsTar($PinsObj, [string[]]$Comps) {
  foreach ($c in $Comps) {
    if ($PinsObj.PSObject.Properties.Name -contains $c) {
      foreach ($a in @($PinsObj.$c.artifacts)) {
        if ([string]$a.file -match '(?i)\.(tar\.gz|tgz)$') { return $true }
      }
    }
  }
  return $false
}

# Точки входа бандла Strata: терминальная поставка - bin\strata.cmd (несёт свой
# Python внутри), старые сборки - strata.exe. Зеркало runtime-фикса a4ed4cc
# (slate_provider.find_bundle_entry): bin\ важнее корня, .cmd - .exe; .bat и
# файл без расширения тоже считаются входом.
$script:StrataEntryNames = @("strata.cmd", "strata.exe", "strata.bat", "strata")
# Рантайм/данные: точку входа там не ищем (иначе обход ~200 МБ python/ на каждый вызов).
$script:StrataSkipDirs = @("python", "site-packages", "lib", "dlls", "libs", "data",
                           "docs", "ref", "third_party", ".git", "__pycache__", "node_modules")

function Get-StrataSearchedNames {
  # Единый список для сообщения об ошибке: пользователь должен видеть, ЧТО искали.
  return "bin\strata.cmd, bin\strata.exe, strata.cmd, strata.exe, strata.bat, strata"
}

function Find-StrataEntry([string]$Root) {
  # "" - точки входа нет. Порядок: bin\ главнее корня, .cmd главнее .exe.
  if (-not $Root -or -not (Test-Path -LiteralPath $Root)) { return "" }
  # быстрый путь: типовые раскладки без обхода дерева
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

$script:tarExe = Resolve-Tar
# Проверяем tar.exe ДО скачивания: иначе гигабайты скачаются, а установка
# упадёт в середине распаковки.
if (Test-NeedsTar $pins $want) {
  if (-not $script:tarExe -and -not $WhatIf) {
    throw ("tar.exe не найден, а компоненты качаются как tar.gz (python runtime). " +
           "tar.exe есть в Windows 10 1803+ (System32\tar.exe). Варианты: включить/обновить tar; " +
           "положить zip-вариант компонента в -OfflineDir (распакуется Expand-Archive); " +
           "или поставить Python 3.12+ x64 вручную - install-core найдёт системный.")
  }
  if (-not $script:tarExe -and $WhatIf) {
    Info "WARNING: tar.exe не найден - установка tar.gz упадёт (WHATIF: не проверяю)"
  }
}

# Потоковая загрузка с прогресс-баром (Write-Progress: %, МБ, скорость, ETA).
# Invoke-WebRequest в PS 5.1 рисует свой прогресс-бар и замедляет большие файлы
# в разы, поэтому читаем поток сами и обновляем бар не чаще 4 раз в секунду.
# Поддерживает и file:/// URI (offline-тесты), и https с редиректами GitHub.
function Invoke-DownloadWithProgress([string]$Url, [string]$Dest, [string]$Label) {
  $req = [Net.WebRequest]::Create($Url)
  if ($req -is [Net.HttpWebRequest]) {
    $req.AllowAutoRedirect = $true
    $req.UserAgent = 'slate-installer'
    $req.Timeout = 60000
    $req.ReadWriteTimeout = 120000
  }
  $resp = $req.GetResponse()
  $total = $resp.ContentLength
  $inStream = $resp.GetResponseStream()
  $fs = [IO.File]::Create($Dest)
  $buf = New-Object byte[] 262144
  $done = [long]0
  $sw = [Diagnostics.Stopwatch]::StartNew()
  $lastUi = [long]0
  try {
    while (($n = $inStream.Read($buf, 0, $buf.Length)) -gt 0) {
      $fs.Write($buf, 0, $n)
      $done += $n
      $ms = $sw.ElapsedMilliseconds
      if ($ms - $lastUi -lt 250) { continue }
      $lastUi = $ms
      $speed = $done / [Math]::Max($ms / 1000.0, 0.001)
      $mb = '{0:N1}' -f ($done / 1MB)
      if ($total -gt 0) {
        $pct = [Math]::Min(99, [int](100 * $done / $total))
        $eta = if ($speed -gt 0) { [int](($total - $done) / $speed) } else { 0 }
        $op = '{0} / {1:N1} МБ, {2:N0} КБ/с, осталось ~{3} с' -f $mb, ($total / 1MB), ($speed / 1KB), $eta
        Write-Progress -Id 1 -Activity 'Рантайм Slate: скачивание' -Status $Label -CurrentOperation $op -PercentComplete $pct
      } else {
        $op = '{0} МБ, {1:N0} КБ/с' -f $mb, ($speed / 1KB)
        Write-Progress -Id 1 -Activity 'Рантайм Slate: скачивание' -Status $Label -CurrentOperation $op
      }
    }
  } finally {
    $fs.Dispose(); $inStream.Dispose(); $resp.Dispose()
    Write-Progress -Id 1 -Activity 'Рантайм Slate: скачивание' -Completed
  }
}

function Get-Pinned([string]$Url, [string]$File, [string]$Sha, [string]$WorkDir) {
  $dest = Join-Path $WorkDir $File
  $part = Join-Path $WorkDir ($Sha + ".part")
  $offline = ""
  if ($OfflineDir) { $offline = Join-Path $OfflineDir $File }
  # PS 5.1: Test-Path '' бросает ParameterBindingValidationException - онлайн-режим без -OfflineDir
  if ($offline -and (Test-Path $offline)) {
    Info "using offline: $File"
    Copy-Item $offline $dest -Force
  } else {
    Info "downloading: $Url"
    if (Test-Path $part) { Remove-Item $part -Force }
    Invoke-DownloadWithProgress -Url $Url -Dest $part -Label $File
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
  if ($Archive -match '(?i)\.zip$') {
    # zip распаковывается встроенным Expand-Archive (PS 5.1), tar не нужен
    Expand-Archive -Path $Archive -DestinationPath $OutDir -Force
  } elseif ($Archive -match '(?i)\.(tar\.gz|tgz)$') {
    $tar = $script:tarExe
    if (-not $tar) { $tar = Resolve-Tar }
    if (-not $tar) {
      throw ("tar.exe не найден для ${Archive}: нужен tar (Windows 10 1803+) " +
             "или zip-вариант компонента в -OfflineDir (Expand-Archive)")
    }
    & $tar -xzf $Archive -C $OutDir
    if ($LASTEXITCODE -ne 0) { throw "tar extract failed: $Archive (код $LASTEXITCODE)" }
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
  # без -AsHashtable: PS 5.1 его не поддерживает (см. чтение маркера выше)
  try { $runtimeLog = Get-Content $existingLog -Raw | ConvertFrom-Json } catch { }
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
  $isGgufEngine = ($comp -eq "llama" -or $comp -eq "prism" -or $comp -eq "upstream")
  if ($isGgufEngine) {
    if ($Cpu) { $arts = @($arts | Where-Object { $_.cpu_fallback -eq $true }) }
    else { $arts = @($arts | Where-Object { -not $_.cpu_fallback }) }
    if ($arts.Count -eq 0) { throw "no llama artifacts selected" }
  }

  $entryRel = ""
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
      Write-Progress -Id 1 -Activity 'Рантайм Slate: установка' -Status "$comp $version" -CurrentOperation "распаковка $file ..."
      Expand-ArchiveFile -Archive $archive -OutDir $out
      Write-Progress -Id 1 -Activity 'Рантайм Slate: установка' -Status "$comp $version" -CurrentOperation 'копирование файлов ...'

      if ($comp -eq "llama" -or $comp -eq "prism" -or $comp -eq "upstream") {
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
        # 13a: после распаковки проверяем точку входа терминального бандла
        # (bin\strata.cmd) или старой сборки (strata.exe). Ошибка называет, что
        # искали и где: иначе установка «успешна», а Slate не находит Strata.
        $entry = Find-StrataEntry $target
        if (-not $entry) {
          throw ("после распаковки Strata не найдена точка входа: искали " +
                 (Get-StrataSearchedNames) + " в " + $target)
        }
        $entryRel = $entry.Substring($InstallDir.Length).TrimStart('\')
        Info "strata entry: $entryRel"
      } else {
        # generic: copy all to target
        Ensure-Dir $target
        Copy-Tree -Src $out -Dst $target
      }

      $bytes = (Get-Item $archive).Length
      $entryInfo = @{ component = $comp; version = $version; file = $file; sha256 = $sha.ToLower(); bytes = $bytes; extract = $extract }
      if ($entryRel) { $entryInfo.entry = $entryRel }
      $runtimeLog.installed = @($runtimeLog.installed) + $entryInfo
      Info "installed $comp $file"
    } finally {
      if (Test-Path $work) { Remove-Item -Recurse -Force $work -ErrorAction SilentlyContinue }
    }
  }

  $mark = @{ version = $version; ts = (Get-Date).ToString("o") }
  if ($entryRel) { $mark.entry = $entryRel }
  $marker.components[$markKey] = $mark
}

Write-Progress -Id 1 -Activity 'Рантайм Slate: установка' -Completed

if (-not $WhatIf) {
  $runtimeLog.ts = (Get-Date).ToString("o")
  $runtimeLog | ConvertTo-Json -Depth 8 | Set-Content -Path (Join-Path $logs "runtime.json") -Encoding utf8
  $marker | ConvertTo-Json -Depth 8 | Set-Content -Path $markerPath -Encoding utf8
  Info "runtime.json written"
} else {
  Info "WHATIF done"
}