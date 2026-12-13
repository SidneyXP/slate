param(
  [string]$BaseUrl = 'http://127.0.0.1:8090',
  [string]$Model = '',
  [string]$ApiKey = ''
)
$ErrorActionPreference = 'Stop'
$base = $BaseUrl.TrimEnd('/')
$deadline = (Get-Date).AddMinutes(12)
$ready = $false
while ((Get-Date) -lt $deadline) {
  try {
    $h = Invoke-RestMethod "$base/health" -TimeoutSec 5
    if ($h.status -eq 'ok') { $ready = $true; break }
  } catch {}
  Start-Sleep 5
}
if (-not $ready) { Write-Host 'SERVER NOT READY'; exit 1 }
Write-Host 'server ready'

function Chat($name, $prompt, $opts) {
  $body = @{ messages = @(@{ role = 'user'; content = $prompt }); stream = $false } + $opts
  if ($Model) { $body['model'] = $Model }
  $json = $body | ConvertTo-Json -Depth 5
  $hdrs = @{}
  if ($ApiKey) { $hdrs['Authorization'] = "Bearer $ApiKey" }
  $r = Invoke-RestMethod "$base/v1/chat/completions" -Method Post -Headers $hdrs -ContentType 'application/json' -Body ([Text.Encoding]::UTF8.GetBytes($json)) -TimeoutSec 600
  $t = $r.usage.completion_tokens
  $pt = $r.usage.prompt_tokens
  $td = $r.timing.eval_ms / 1000
  $tp = $r.timing.prompt_ms / 1000
  Write-Host ("[{0}] tokens={1} prefill={2}t ({3:N0} t/s) decode=({4:N1} t/s) wall={5:N1}s" -f $name, $t, $pt, ($pt / [math]::Max($tp, 0.001)), ($t / [math]::Max($td, 0.001)), $td)
  Write-Host ("    answer: " + ($r.choices[0].message.content -replace "`n", ' ').Substring(0, [Math]::Min(160, $r.choices[0].message.content.Length)))
}

Chat 'code-400-think' 'Write a Python function that parses a JWT without validation and returns its claims as dict. No comments needed.' @{ max_tokens = 400 }
$long = ('Describe the architecture of a modern x86 hybrid CPU. ' * 120)
Chat 'prefill-1k' $long @{ max_tokens = 1; temperature = 0 }
Chat 'short-nonthink' '21*43?' @{ max_tokens = 64; temperature = 0; reasoning_effort = 'off' }
Chat 'code-800-nonthink' 'Implement an LRU cache in TypeScript with get/put and O(1) ops. Return only the code.' @{ max_tokens = 800; reasoning_effort = 'off' }
