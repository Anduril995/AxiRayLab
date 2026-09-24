$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$env:PYTHONUTF8 = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
Push-Location $root
try {
    & ./.venv/Scripts/python.exe -m pytest tests -q --junitxml=docs/evidence/foundation/final-tests.xml
    if ($LASTEXITCODE -ne 0) { throw 'Tests failed' }
    & ./.venv/Scripts/python.exe tools/export_schemas.py --check
    if ($LASTEXITCODE -ne 0) { throw 'Schema drift' }
} finally { Pop-Location }
