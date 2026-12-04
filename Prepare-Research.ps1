[CmdletBinding()]
param(
    [ValidateSet('All', 'Verify', 'Resume', 'Report')][string]$Mode = 'All',
    [switch]$Offline,
    [string[]]$Card,
    [string]$DatasetRoot = 'datasets',
    [string]$OutputRoot = 'runs/research-acquisition',
    [string]$ControllerPython = '.venv/Scripts/python.exe',
    [ValidateRange(0, 2147483647)][int]$WallSeconds = 1800,
    [ValidateRange(0, 9223372036854775807)][long]$StorageBytes = 8GB
)

$ErrorActionPreference = 'Stop'
$savedPythonPath = $env:PYTHONPATH
Push-Location -LiteralPath $PSScriptRoot
try {
    $python = (Resolve-Path -LiteralPath $ControllerPython).ProviderPath
    $env:PYTHONPATH = Join-Path $PSScriptRoot 'src'
    $arguments = @('-B', '-m', 'prima_act.benchmarks.research', $Mode, '--data', $DatasetRoot,
        '--output', $OutputRoot, '--seconds', $WallSeconds, '--storage-bytes', $StorageBytes)
    if ($Offline) { $arguments += '--offline' }
    foreach ($selection in $Card) { $arguments += @('--card', $selection) }
    & $python @arguments
    $result = $LASTEXITCODE
} finally {
    $env:PYTHONPATH = $savedPythonPath
    Pop-Location
}
exit $result
