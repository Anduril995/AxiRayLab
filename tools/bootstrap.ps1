$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$env:UV_PYTHON_INSTALL_DIR = Join-Path $root '.python'
$env:UV_PYTHON_BIN_DIR = Join-Path $root '.python/bin'
$env:UV_CACHE_DIR = Join-Path $root '.cache/uv'
Push-Location $root
try {
    if (-not (Test-Path '.venv-bootstrap/Scripts/python.exe')) {
        & python -m venv .venv-bootstrap
        if ($LASTEXITCODE -ne 0) { throw 'A bootstrap Python is required' }
    }
    & ./.venv-bootstrap/Scripts/python.exe -m pip install uv==0.12.17
    if ($LASTEXITCODE -ne 0) { throw 'uv bootstrap failed' }
    & ./.venv-bootstrap/Scripts/uv.exe python install 3.12.14
    if ($LASTEXITCODE -ne 0) { throw 'Project-local Python install failed' }
    & ./.venv-bootstrap/Scripts/uv.exe sync --python 3.12.14 --frozen --extra dev
    if ($LASTEXITCODE -ne 0) { throw 'Locked environment failed' }
} finally { Pop-Location }
