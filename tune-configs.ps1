param(
  [Parameter(Mandatory=$true)][string]$Model,
  [int]$Port = 8080,
  [string[]]$ExtraArgs = @()
)
$ErrorActionPreference = 'Continue'
$exe = 'C:\llama\bin\llama-server.exe'
$model = $Model
# ВНИМАНИЕ: скрипт сам стартует/гасит llama-server (Stop-Server гасит ВСЕ процессы
# llama-server) - не запускать, пока нужен живой роутер/Slate-движок.
$os = Get-CimInstance Win32_OperatingSystem

$configs = @(
  @{ name='C: mmap ncmoe40 cache3072'; args=@('--load-mode','mmap','-ngl','99','-ncmoe','40','--moe-cache-mib','3072') },
  @{ name='D: load-none cache3072';    args=@('--load-mode','none','-ngl','99','-ncmoe','40','--moe-cache-mib','3072') },
  @{ name='E: load-none cache1024';    args=@('--load-mode','none','-ngl','99','-ncmoe','40','--moe-cache-mib','1024') },
  @{ name='F: cpu-only ngl0 mmap';     args=@('--load-mode','mmap','-ngl','0') }
)

$common = @('--model',$model,'--lazy-mode','on',
            '--spec-type','draft-mtp','--spec-draft-n-max','2','-fa','on','-c','8192',
            '--cache-type-k','q8_0','--cache-type-v','q8_0',
            '--host','127.0.0.1','--port',"$Port",'--parallel','1',
            '--temp','1.0','--top-p','0.95','--top-k','20','--min-p','0.0') + $ExtraArgs

$big = ('Describe the layers of the OSI model. ' * 60)
$preBody = ([pscustomobject]@{ messages=@(@{role='user';content=$big}); stream=$false; max_tokens=1; reasoning_effort='off' }) | ConvertTo-Json -Depth 5
$decBody = ([pscustomobject]@{ messages=@(@{role='user';content='List 60 popular movie titles, one per line.'}); stream=$false; max_tokens=220; reasoning_effort='off' }) | ConvertTo-Json -Depth 5

function Stop-Server {
  Get-Process llama-server -ErrorAction SilentlyContinue | Stop-Process -Force
  Start-Sleep 4
}
function Wait-Ready {
  $d = (Get-Date).AddMinutes(5)
  while ((Get-Date) -lt $d) {
    try { if ((Invoke-RestMethod 'http://127.0.0.1:8080/health' -TimeoutSec 4).status -eq 'ok') { return $true } } catch {}
    Start-Sleep 3
  }
  return $false
}

foreach ($c in $configs) {
  Stop-Server
  $free = [math]::Round($os.FreePhysicalMemory/1MB,1)
  Write-Host "--- [$($c.name)] (RAM free before start: $free GB)"
  $p = Start-Process $exe -ArgumentList ($common + $c.args) -PassThru -WindowStyle Hidden
  if (-not (Wait-Ready)) { Write-Host 'NOT READY, skip'; Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue; continue }
  Start-Sleep 3
  try {
    $r1 = Invoke-RestMethod 'http://127.0.0.1:8080/v1/chat/completions' -Method Post -ContentType 'application/json' -Body ([Text.Encoding]::UTF8.GetBytes($preBody)) -TimeoutSec 900
    $r1b = Invoke-RestMethod 'http://127.0.0.1:8080/v1/chat/completions' -Method Post -ContentType 'application/json' -Body ([Text.Encoding]::UTF8.GetBytes($preBody)) -TimeoutSec 900
    $r2 = Invoke-RestMethod 'http://127.0.0.1:8080/v1/chat/completions' -Method Post -ContentType 'application/json' -Body ([Text.Encoding]::UTF8.GetBytes($decBody)) -TimeoutSec 900
    Write-Host ("    prefill hot: {0:N0} t/s | decode: {1:N1} t/s | draft acc: {2}/{3}" -f $r1b.timings.prompt_per_second, $r2.timings.predicted_per_second, $r2.timings.draft_n_accepted, $r2.timings.draft_n)
  } catch { Write-Host "    request failed: $_" }
  $os.Refresh()
  Write-Host ("    RAM free after bench: {0:N1} GB" -f ($os.FreePhysicalMemory/1MB))
  Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
  Start-Sleep 3
}
Stop-Server
Write-Host 'ALL-DONE'
