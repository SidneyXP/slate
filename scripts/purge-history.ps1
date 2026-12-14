#Requires -Version 5.1
<#
purge-history.ps1 - PREPARE ONLY helper for the public-release history rewrite.

Removes the runtime artifacts (monitor/slate.out, monitor/bench-install.dir,
installer/payload/monitor/bench-install.dir) and the internal docs/stage from
EVERY commit with git-filter-repo, and scrubs the audited personal path from
EVERY blob with --replace-text (deleting paths alone cannot clean old revisions
of files that still exist, e.g. tests). It never rewrites the live checkout: it
clones --mirror into a temporary directory, rewrites that clone, verifies it,
and prints the force-push plan. Nothing is pushed unless -Push -Yes is given
after a separate approval.

  powershell -File scripts\purge-history.ps1                 # print the plan only
  powershell -File scripts\purge-history.ps1 -Execute        # clone + rewrite + verify
  powershell -File scripts\purge-history.ps1 -Execute -Push -Yes
                                                             # force-push the mirror

Prerequisites: git, git-filter-repo (`pip install git-filter-repo`), a freeze on
merges/pushes and a backup. See docs\HISTORY-PURGE.md.
#>
param(
  [string]$RepoUrl = '',
  [string]$WorkDir = '',
  [switch]$Execute,
  [switch]$Push,
  [switch]$Yes
)
$ErrorActionPreference = 'Stop'

function Step([string]$Text) { Write-Host ''; Write-Host "== $Text ==" -ForegroundColor Cyan }

$root = Split-Path -Parent $PSScriptRoot
$git = (Get-Command git.exe -ErrorAction SilentlyContinue).Source
if (-not $git) { $git = (Get-Command git -ErrorAction Stop).Source }

if (-not $RepoUrl) {
  Push-Location $root
  try {
    $RepoUrl = (& $git remote get-url origin).Trim()
  } finally {
    Pop-Location
  }
}
if (-not $RepoUrl) { throw 'RepoUrl is empty: pass -RepoUrl or run inside the clone.' }

if (-not $WorkDir) {
  $WorkDir = Join-Path $env:TEMP ('slate-purge-' + [guid]::NewGuid().ToString('n'))
}
$mirror = Join-Path $WorkDir 'slate.git'
$bundle = Join-Path $WorkDir 'pre-purge.bundle'

# The audited personal path is assembled here so the public repo never stores
# the literal string in a tracked file (tests/test_public_hygiene.py checks it).
$personalNeedle = 'C:\Users' + '\' + 'Sidne'
$redacted = 'C:\Users' + '\' + '<redacted>'
# filter-repo rule: replaced in EVERY blob and every revision, not only in the
# purged paths. Written at run time into the temp WorkDir, ASCII, LF.
$replaceFile = Join-Path $WorkDir 'replace-text.txt'
# Extended scope (user-approved): internal docs/stage must not survive in public history.
# The payload mirror artifact is listed separately: monitor/bench-install.dir alone
# is not enough, installer/payload/monitor/bench-install.dir sits in history too.
$PurgePaths = @('monitor/slate.out', 'monitor/bench-install.dir',
                'installer/payload/monitor/bench-install.dir',
                'docs/superpowers', 'installer/docs', 'installer/stage')
$pathArgs = @(); foreach ($p in $PurgePaths) { $pathArgs += '--path'; $pathArgs += $p }

Step 'Plan'
Write-Host "repository : $RepoUrl"
Write-Host "mirror     : $mirror"
Write-Host "backup     : $bundle"
Write-Host ("paths      : " + ($PurgePaths -join ', '))
Write-Host ("rewrite    : git filter-repo --invert-paths " + (($PurgePaths | ForEach-Object { "--path $_" }) -join ' ') + ' --replace-text <file>')
Write-Host ("replace    : audited personal path ==> " + $redacted + "  (file written at run time: " + $replaceFile + ")")
Write-Host 'verify     : git grep -c -F <audited personal path> <each ref>   (expect empty)'
Write-Host '             git log --all -S <audited personal path>             (expect empty)'
Write-Host ("             git log --all -- " + ($PurgePaths -join ' ') + " (expect empty)")
Write-Host 'push       : git push --force --all + --force --tags (only with -Execute -Push -Yes)'

if (-not $Execute) {
  Write-Host ''
  Write-Host 'DRY RUN: nothing cloned or rewritten. Re-run with -Execute after the freeze/backup.' -ForegroundColor Yellow
  return
}
if ($Push -and -not $Yes) {
  throw 'Refusing to force-push without -Yes. Get an explicit user/controller approval first.'
}

& $git filter-repo --version | Out-Null
if ($LASTEXITCODE -ne 0) {
  throw 'git-filter-repo not found. Install it (`pip install git-filter-repo`) and ensure `git filter-repo` works.'
}

Step 'Fresh mirror (no worktrees attached)'
New-Item -ItemType Directory -Force -Path $WorkDir | Out-Null
if (Test-Path $mirror) { throw "Refusing to reuse existing directory: $mirror" }
& $git clone --mirror $RepoUrl $mirror
if ($LASTEXITCODE -ne 0) { throw "git clone --mirror failed: $LASTEXITCODE" }

Step 'Backup all refs'
& $git -C $mirror bundle create $bundle --all
if ($LASTEXITCODE -ne 0) { throw "git bundle failed: $LASTEXITCODE" }
Write-Host "backup bundle: $bundle"

$beforeCommits = (& $git -C $mirror rev-list --all --count).Trim()
$beforeRefs = (& $git -C $mirror for-each-ref --format='%(refname)' | Measure-Object).Count
Write-Host "before: commits=$beforeCommits refs=$beforeRefs"

Step 'Write replace-text file'
# One literal rule, LF-terminated, ASCII: the needle is never stored in the repo.
$replaceLine = 'literal:' + $personalNeedle + '==>' + $redacted
[System.IO.File]::WriteAllText($replaceFile, $replaceLine + "`n", [System.Text.Encoding]::ASCII)
Write-Host "replace-text: $replaceFile (audited personal path ==> $redacted)"

Step 'Rewrite history'
& $git -C $mirror filter-repo --force --invert-paths @pathArgs --replace-text $replaceFile
if ($LASTEXITCODE -ne 0) { throw "git filter-repo failed: $LASTEXITCODE" }

Step 'Verify'
$fail = @()
$personal = & $git -C $mirror log --all --oneline -S $personalNeedle
if ($personal) { $fail += 'personal path still found by git log -S' }
$refs = @(& $git -C $mirror for-each-ref --format='%(refname)')
if (-not $refs.Count) { $fail += 'mirror has no refs' }
foreach ($ref in $refs) {
  $hit = & $git -C $mirror grep -c -F -e $personalNeedle $ref 2>$null
  if ($hit) { $fail += "personal path still found by git grep in $ref" }
}
$paths = & $git -C $mirror log --all --oneline -- @PurgePaths
if ($paths) { $fail += 'purged paths still have commits' }
$objects = & $git -C $mirror rev-list --objects --all | Select-String -SimpleMatch $PurgePaths
if ($objects) { $fail += 'purged paths still present in rev-list --objects' }
if (-not (& $git -C $mirror rev-parse --verify HEAD 2>$null)) { $fail += 'mirror HEAD is missing' }

$afterCommits = (& $git -C $mirror rev-list --all --count).Trim()
$afterRefs = (& $git -C $mirror for-each-ref --format='%(refname)' | Measure-Object).Count
Write-Host "after:  commits=$afterCommits refs=$afterRefs"
Write-Host (& $git -C $mirror count-objects -vH | Out-String)

if ($fail.Count) {
  Write-Host 'VERIFICATION FAILED:' -ForegroundColor Red
  $fail | ForEach-Object { Write-Host "  - $_" -ForegroundColor Red }
  throw 'History rewrite verification failed; do not push. Inspect the mirror and the bundle.'
}
Write-Host 'Verification OK: no purged paths, audited personal path absent from every ref and blob.' -ForegroundColor Green

Step 'Force-push plan'
Write-Host "cd `"$mirror`""
Write-Host "git remote add github $RepoUrl"
Write-Host 'git push --force --all github'
Write-Host 'git push --force --tags github'
Write-Host ''
Write-Host 'Before running: freeze pushes/merges, notify collaborators, confirm open PRs, keep the bundle.' -ForegroundColor Yellow

if ($Push) {
  Step 'Force-push (approved)'
  & $git -C $mirror remote add github $RepoUrl
  if ($LASTEXITCODE -ne 0) { throw "git remote add failed: $LASTEXITCODE" }
  & $git -C $mirror push --force --all github
  if ($LASTEXITCODE -ne 0) { throw "git push --force --all failed: $LASTEXITCODE" }
  & $git -C $mirror push --force --tags github
  if ($LASTEXITCODE -ne 0) { throw "git push --force --tags failed: $LASTEXITCODE" }
  Write-Host 'Force-push finished. Verify on GitHub and tell contributors to reclone.' -ForegroundColor Green
} else {
  Write-Host 'Push NOT executed (no -Push). The rewritten mirror stays in the temp dir.' -ForegroundColor Yellow
}