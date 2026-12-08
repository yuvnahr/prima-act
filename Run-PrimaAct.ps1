[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('Inventory', 'Plan', 'Run', 'Status', 'Stop', 'Verify', 'Resume',
        'InitializeAnchor', 'CloseAndScore', 'Export', 'Reproduce', 'Merge', 'Request')][string]$Mode,
    [ValidateSet('qualification-v3', 'final-campaign-v1')][string]$Profile = 'qualification-v3',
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
    [switch]$EnableFinalMeasurement
)

$entered = [Diagnostics.Stopwatch]::GetTimestamp()
$tick = [Environment]::TickCount
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$python = if ($ControllerPython) { [IO.Path]::GetFullPath($ControllerPython) } else { Join-Path $root '.venv/Scripts/python.exe' }
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Provide a CPython 3.14 controller venv with -ControllerPython or run setup.ps1.'
}
$enteredNs = [long][math]::Floor([decimal]$entered * 1000000000 / [Diagnostics.Stopwatch]::Frequency)
$arguments = @('-B', '-m', 'prima_act.benchmarks.campaign', $Mode.ToLowerInvariant(), '--profile', $Profile,
    '--budget-seconds', "$BudgetSeconds", '--entered-ns', "$enteredNs", '--boot-tick', "$tick", '--storage-bytes', "$StorageBytes")
if ($Config) { $arguments += @('--config', [IO.Path]::GetFullPath($Config)) }
if ($RunPath) { $arguments += @('--run-path', [IO.Path]::GetFullPath($RunPath)) }
if ($Phase) { $arguments += @('--phase', $Phase) }
if ($Destination) { $arguments += @('--destination', [IO.Path]::GetFullPath($Destination)) }
if ($Bundle) { $arguments += @('--bundle', [IO.Path]::GetFullPath($Bundle)) }
if ($TrustedDigest) { $arguments += @('--trusted-digest', $TrustedDigest) }
if ($EnableFiveHour) { $arguments += '--enable-five-hour' }
if ($EnableFinalMeasurement) { $arguments += '--enable-final-measurement' }
if ($Operation) { $arguments += @('--operation', $Operation) }
foreach ($name in $Route) { $arguments += @('--route', $name) }
foreach ($name in $SessionPath) { $arguments += @('--session-path', [IO.Path]::GetFullPath($name)) }
foreach ($sha in $SessionDigest) { $arguments += @('--session-digest', $sha) }
$old = $env:PYTHONPATH
try {
    $env:PYTHONPATH = Join-Path $root 'src'
    if ($Mode -in @('Run', 'Resume') -and $RunPath) {
        $watchdog = @('-B', '-m', 'prima_act.benchmarks.campaign_watchdog', '--controller', $python,
            '--run-path', [IO.Path]::GetFullPath($RunPath), '--entered-ns', "$enteredNs", '--boot-tick', "$tick",
            '--budget-seconds', "$BudgetSeconds")
        if ($Profile -eq 'qualification-v3') {
            $watchdog += '--qualification'
            if ($Mode -eq 'Resume') {
                $watchdog += '--resume'
                if ($TrustedDigest) { $watchdog += @('--previous-watchdog', $TrustedDigest) }
            }
        }
        $watchdog += '--'
        $arguments = $watchdog + $arguments[3..($arguments.Count - 1)]
    }
    # Preserve the controller's exit code when Windows PowerShell captures native stderr.
    $ErrorActionPreference = 'Continue'
    $PSNativeCommandUseErrorActionPreference = $false
    & $python @arguments
    $code = $LASTEXITCODE
} finally {
    $env:PYTHONPATH = $old
}
exit $code
