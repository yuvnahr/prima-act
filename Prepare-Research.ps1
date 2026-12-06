[CmdletBinding()]
param(
    [ValidateSet('All', 'Verify', 'Resume', 'Report')][string]$Mode = 'All',
    [switch]$Offline,
    [switch]$PublicOnly,
    [string[]]$Card,
    [string]$DatasetRoot = 'datasets',
    [string]$OutputRoot = 'runs/research-acquisition',
    [string]$ControllerPython = '.venv/Scripts/python.exe',
    [string]$WorkerPython = '.model-venv/Scripts/python.exe',
    [ValidateSet('cpu', 'cuda')][string]$Device = 'cuda',
    [string]$RunRoot = 'runs',
    [string]$PrivateArchive,
    [string]$PrivateArchiveSha256,
    [string]$StudyAttestation,
    [string]$StudyAttestationSha256,
    [string]$TransferExposureRegistry,
    [string]$DevelopmentUseJournal,
    [ValidateRange(0, 2147483647)][int]$PreparationSeconds = 600,
    [ValidateRange(0, 2147483647)][int]$ModelSeconds = 1500,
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
        '--output', $OutputRoot, '--seconds', $WallSeconds, '--storage-bytes', $StorageBytes,
        '--device', $Device, '--worker-python', $WorkerPython, '--run-root', $RunRoot, '--preparation-seconds', $PreparationSeconds,
        '--model-seconds', $ModelSeconds)
    if ($Offline) { $arguments += '--offline' }
    if ($PublicOnly) { $arguments += '--public-only' }
    if ($PrivateArchive) { $arguments += @('--archive', $PrivateArchive) }
    if ($PrivateArchiveSha256) { $arguments += @('--archive-sha256', $PrivateArchiveSha256) }
    if ($StudyAttestation) { $arguments += @('--study-attestation', $StudyAttestation) }
    if ($StudyAttestationSha256) { $arguments += @('--study-attestation-sha256', $StudyAttestationSha256) }
    if ($TransferExposureRegistry) { $arguments += @('--exposure-registry', $TransferExposureRegistry) }
    if ($DevelopmentUseJournal) { $arguments += @('--development-use-journal', $DevelopmentUseJournal) }
    foreach ($selection in $Card) { $arguments += @('--card', $selection) }
    & $python @arguments
    $result = $LASTEXITCODE
} finally {
    $env:PYTHONPATH = $savedPythonPath
    Pop-Location
}
exit $result
