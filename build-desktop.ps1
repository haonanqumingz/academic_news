# Run from a checkout with a Windows x64 Python environment and requirements-desktop.txt.
param([string]$Python = (Join-Path $PSScriptRoot '.venv\Scripts\python.exe'))

$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    & $Python -c "import platform, sys; assert sys.platform == 'win32' and platform.machine() == 'AMD64' and sys.maxsize > 2**32"
    if ($LASTEXITCODE) { throw 'Use Windows and an x64 Python interpreter.' }
    & $Python -m PyInstaller --noconfirm packaging\windows\LabBrief.spec
    if ($LASTEXITCODE) { throw 'PyInstaller failed.' }
    $zip = Join-Path $PSScriptRoot 'dist\LabBrief-0.11.0-windows-x64.zip'
    Compress-Archive -LiteralPath @('dist\LabBrief.exe', 'docs\Windows-Readme.txt') -DestinationPath $zip -Force
    Get-Item -LiteralPath $zip
}
finally {
    Pop-Location
}
