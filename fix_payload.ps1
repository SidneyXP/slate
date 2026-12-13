# Fix payload directory for build
$p = 'C:\llama\installer\payload'
$files = Get-ChildItem -LiteralPath $p -Recurse -Force
foreach ($f in $files) {
    if ($f.Extension -eq '.ps1' -or $f.Extension -eq '.py' -or $f.Extension -eq '.vbs') {
        try {
            [System.IO.File]::SetAttributes($f.FullName, [System.IO.FileAttributes]::Normal)
        } catch {}
    }
}
Write-Output ("Fixed " + ($files.Count) + " files")

# Try copy
$src = Join-Path $p 'install-python.ps1'
$dst = Join-Path $env:TEMP 'tp.ps1'
Copy-Item -LiteralPath $src -Destination $dst -Force
Write-Output ("Copy exit: " + $LASTEXITCODE)
if (Test-Path $dst) {
    Write-Output ("Size: " + (Get-Item $dst).Length + " bytes")
    Remove-Item $dst -Force
}