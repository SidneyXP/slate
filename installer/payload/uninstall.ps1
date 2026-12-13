param(
  [string]$InstallDir = $env:SLATE_HOME,
  [switch]$RemoveModels
)
$ErrorActionPreference = "SilentlyContinue"
if (-not $InstallDir) { $InstallDir = Split-Path -Parent $PSScriptRoot }
$logs = 
[slim: 2.4 KB of this argument elided]