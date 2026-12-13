# install-python.ps1 - Установить Python 3.12+ если нет, и задать python.path
$python_exe = 'python.exe'
$pythonw_exe = 'pythonw.exe'
$target_dir = 'C:\llama'
$python_path_file = Join-Path $target_dir 'python.path'

# Check if Python is already installed and usable
$py = Get-Command $python_exe -ErrorAction SilentlyContinue
if ($py) {
  $ver = $py.Version
  if ($ver.Major -ge 12) {
    Write-Output "Python $($ver.Major).$($ver.Minor) already installed at $($py.Path)"
    # Ensure python.path exists and points to this python
    if (-not (Test-Path $python_path_file)) {
      Set-Content -Path $python_path_file -Value $py.Path -Encoding UTF8
      Write-Output "Created $python_path_file pointing to $($py.Path)"
    } else {
      Write-Output "python.path already exists"
    }
    exit 0
  } else {
    Write-Output "Python found but version $($ver.Major).$($ver.Minor) < 12, will reinstall"
  }
} else {
  Write-Output "Python not found, will attempt installation"
}

# Try to install Python (this is a placeholder - real install needs admin/EXE)
Write-Output "!!! Manual step: Install Python 3.12+ from https://python.org and rerun !!!
exit 1