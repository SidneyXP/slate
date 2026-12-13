#Requires -Version 5.1
<#
stop-tray.ps1 - остановить трей Llama Stack (иконку у часов) при удалении пакета.
Движок и Slate не трогает: они не собственность установщика.

-InstallDir обязателен: без него скрипт мог бы убить трей другой установки
(например, при удалении тестовой копии в C:\llama-insttest).
#>
param(
  [Parameter(Mandatory = $true)][string]$InstallDir
)
$ErrorActionPreference = 'SilentlyContinue'
$dir = $InstallDir.TrimEnd('\')
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" |
  Where-Object { $_.CommandLine -like '*llama-tray.py*' -and $_.CommandLine -like "*$dir*" } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
exit 0
