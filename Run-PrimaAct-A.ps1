[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('Inventory', 'Plan', 'Run', 'Status', 'Stop', 'Verify', 'Resume',
        'InitializeAnchor', 'CloseAndScore', 'Export', 'Reproduce', 'Merge', 'Request',
        'CompileSplit', 'BuildSplit', 'Prepare', 'ApplyDecision', 'AuthorizeRetry', 'ResolveOrphan', 'SealSide', 'Reconcile')][string]$Mode,
    [ValidateSet('qualification-v3', 'final-campaign-v1', 'vm-qualification-v1')][string]$Profile = 'qualification-v3',
    [string]$Config,
    [string]$RunPath,
    [ValidateSet('A','B','C','D','E','F','G','H')][string]$Phase,
    [string]$Destination,
    [string]$Bundle,
    [string]$TrustedDigest,
    [ValidateRange(1, 9223372036854775807)][long]$StorageBytes = 2147483648,
    [string]$ControllerPython,
    [string[]]$Route,
    [string[]]$SessionPath,
    [string[]]$SessionDigest,
    [string]$Operation,
    [ValidateRange(1, 2147483647)][int]$BudgetSeconds = 18000,
    [switch]$EnableFiveHour,
    [switch]$EnableFinalMeasurement,
    [switch]$EnableVmQualification,
    [string]$SplitPlan,
    [string]$SplitDigest,
    [string]$SideConfig,
    [string]$PeerReceipt,
    [string]$SplitInputs,
    [string]$WorkId,
    [string]$PublicSchedule,
    [string]$Registration,
    [string]$CaptureClosure,
    [string]$CaptureClosureDigest,
    [string[]]$ObservationPath,
    [string[]]$ObservationDigest,
    [string[]]$CaptureArchive,
    [string[]]$VerificationArchive,
    [string[]]$SideHeadDigest,
    [string]$Truth,
    [string]$RestrictedDestination,
    [switch]$DownloadAssets,
    [ValidateSet('Auto','Plain','Off')][string]$ProgressMode = 'Auto',
    [switch]$Watch,
    [switch]$FullTimetable
)

$entered = [Diagnostics.Stopwatch]::GetTimestamp()
$enteredNs = [long][math]::Floor([decimal]$entered * 1000000000 / [Diagnostics.Stopwatch]::Frequency)
$ErrorActionPreference = 'Stop'
$pathOptions = @('Config', 'RunPath', 'Destination', 'Bundle', 'ControllerPython', 'SplitPlan', 'SideConfig',
    'PeerReceipt', 'SplitInputs', 'PublicSchedule', 'Registration', 'CaptureClosure', 'Truth', 'RestrictedDestination')
$bound = @{}
foreach ($entry in $PSBoundParameters.GetEnumerator()) {
    if ($entry.Key -in $pathOptions) {
        $bound[$entry.Key] = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($entry.Value)
    } elseif ($entry.Key -in @('SessionPath', 'ObservationPath', 'CaptureArchive', 'VerificationArchive')) {
        $bound[$entry.Key] = @($entry.Value | ForEach-Object {
            $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($_)
        })
    } elseif ($entry.Value -is [System.Management.Automation.SwitchParameter]) {
        $bound[$entry.Key] = [bool]$entry.Value
    } else {
        $bound[$entry.Key] = $entry.Value
    }
}
$python = if ($ControllerPython) { $bound.ControllerPython } else { Join-Path $PSScriptRoot '.venv/Scripts/python.exe' }
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Provide a CPython 3.14 controller venv with -ControllerPython or run setup.ps1.'
}
$payload = @{bound = $bound; powershell = (Get-Process -Id $PID).Path; entered_ns = $enteredNs} | ConvertTo-Json -Depth 5 -Compress
$oldPythonPath = $env:PYTHONPATH
$oldPayload = $env:PRIMA_SPLIT_WRAPPER
try {
    $env:PYTHONPATH = Join-Path $PSScriptRoot 'src'
    $env:PRIMA_SPLIT_WRAPPER = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($payload))
    $ErrorActionPreference = 'Continue'
    $PSNativeCommandUseErrorActionPreference = $false
    & $python -B -m prima_act.benchmarks.split_campaign A
    $code = $LASTEXITCODE
} finally {
    $env:PRIMA_SPLIT_WRAPPER = $oldPayload
    $env:PYTHONPATH = $oldPythonPath
}
exit $code
