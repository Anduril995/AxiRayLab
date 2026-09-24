$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$evidence = Join-Path $root 'docs/evidence/gui-portable'
$project = Join-Path $root ('.runtime/便携 中文 ' + [Guid]::NewGuid().ToString('N') + '.olm')
$exe = Join-Path $root 'dist/AxiRayLab/AxiRayLab.exe'
New-Item -ItemType Directory -Force $evidence | Out-Null
# 等待实际窗口闭环完成；隐藏启动器，应用窗口由Qt自行展示。
$args = @('gui', '--smoke', ('"' + $project + '"'), '--evidence', ('"' + $evidence + '"'))
$process = Start-Process -FilePath $exe -ArgumentList $args -WindowStyle Hidden -PassThru
if (-not $process.WaitForExit(240000)) { $process.Kill(); throw 'Portable smoke timed out' }
if ($process.ExitCode -ne 0) { throw 'Portable smoke failed' }
if (-not (Test-Path (Join-Path $evidence 'gui-workflow.json'))) { throw 'No workflow evidence' }
if (-not (Test-Path (Join-Path $evidence 'gui.png'))) { throw 'No real screenshot' }
Write-Output 'Portable GUI workflow and screenshot completed'
