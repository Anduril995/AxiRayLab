$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv/Scripts/python.exe'
Push-Location $root
try {
    & $python -m PyInstaller packaging/axiraylab.spec --noconfirm
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller build failed' }
    & $python tools/assemble_portable.py
    if ($LASTEXITCODE -ne 0) { throw 'Portable assembly failed' }
} finally { Pop-Location }
