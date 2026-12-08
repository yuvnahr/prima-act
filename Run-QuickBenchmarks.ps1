<#
.SYNOPSIS
Run the bounded Windows development benchmarks.
.PARAMETER IncludeCertificates
Include the opt-in retrieval-invariance development comparisons.
.EXAMPLE
.\Run-QuickBenchmarks.ps1 -IncludeCertificates -BudgetSeconds 18000
#>
[CmdletBinding()]
param(
    [ValidateRange(1, 18000)][int]$BudgetSeconds = 18000,
    [string]$DatasetRoot = 'datasets',
    [string]$OutputRoot = 'runs/quick-benchmarks',
    [ValidateSet('auto', 'cpu', 'cuda')][string]$Device = 'auto',
    [string]$Prepared,
    [string]$ControllerPython,
    [string]$WorkerPython,
    [string]$Wheelhouse,
    [string]$Library,
    [string]$DevelopmentPanels,
    [string]$DevelopmentApproval,
    [ValidatePattern('^[0-9a-f]{64}$')][string]$DevelopmentApprovalSha256,
    [string]$ProtectedRegistration,
    [string]$DevelopmentUseJournal,
    [ValidatePattern('^[0-9a-f]{64}$')][string]$NaturalReviewManifestSha256,
    [string]$CorrectionImport,
    [ValidatePattern('^[0-9a-f]{64}$')][string]$CorrectionImportSha256,
    [string]$AlternateModels,
    [ValidateSet('legacy-v1', 'development-v2')][string]$Profile = 'legacy-v1',
    [ValidatePattern('^[0-9]{8}-[0-9]{6}-[0-9a-f]{8}$')][string]$RunId,
    [switch]$PlanOnly,
    [switch]$FixturesOnly,
    [switch]$IncludeCertificates
)

$entered = [Diagnostics.Stopwatch]::GetTimestamp()
$bootEntered = [Environment]::TickCount
$ErrorActionPreference = 'Stop'
$frequency = [Diagnostics.Stopwatch]::Frequency
$end = $entered + $BudgetSeconds * $frequency
$root = $PSScriptRoot
function Resolve-QuickPath([string]$RelativePath) {
    if ([IO.Path]::IsPathRooted($RelativePath)) { return [IO.Path]::GetFullPath($RelativePath) }
    [IO.Path]::GetFullPath((Join-Path $root $RelativePath))
}

$controller = Resolve-QuickPath $(if ($ControllerPython) { $ControllerPython } else { '.venv/Scripts/python.exe' })
$config = Join-Path (Split-Path (Split-Path $controller)) 'pyvenv.cfg'
if (-not (Test-Path -LiteralPath $controller -PathType Leaf) -or -not (Test-Path -LiteralPath $config -PathType Leaf)) {
    throw 'Prepare a CPython 3.14 controller venv first. See docs/quick-benchmarks.md.'
}
$base = Get-Content -LiteralPath $config | Where-Object { $_ -match '^home\s*=' } | Select-Object -First 1
# Start the base executable directly so the handle being watched owns the job.
$base = Join-Path (($base -split '=', 2)[1].Trim()) 'python.exe'
$runName = $RunId
if (-not $runName) {
    $runName = [DateTime]::UtcNow.ToString('yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0, 8)
}
if ($Profile -eq 'development-v2' -and -not $IncludeCertificates) { throw 'development-v2 requires -IncludeCertificates.' }

function Quote-QuickArgument([string]$Argument) {
    '"' + (($Argument -replace '(\\*)"', '$1$1\"') -replace '(\\+)$', '$1$1') + '"'
}

$run = Join-Path (Resolve-QuickPath $OutputRoot) $runName
$arguments = @('-B', '-m', 'prima_act.benchmarks.quick_process', '--entered', "$entered",
    '--boot-tick', "$bootEntered", '--frequency', "$frequency", '--budget', "$BudgetSeconds",
    '--controller', $controller, '--run', $run,
    '--root', $root, '--data', (Resolve-QuickPath $DatasetRoot), '--device', $Device, '--profile', $Profile)
foreach ($item in @(@('prepared', $Prepared), @('worker-python', $WorkerPython), @('wheelhouse', $Wheelhouse),
                    @('library', $Library), @('panels', $DevelopmentPanels), @('alternate-models', $AlternateModels),
                    @('development-approval', $DevelopmentApproval), @('protected-registration', $ProtectedRegistration),
                    @('development-use-journal', $DevelopmentUseJournal), @('correction-import', $CorrectionImport))) {
    if ($item[1]) { $arguments += @(('--' + $item[0]), (Resolve-QuickPath $item[1])) }
}
if ($DevelopmentApprovalSha256) { $arguments += @('--development-approval-sha256', $DevelopmentApprovalSha256) }
if ($NaturalReviewManifestSha256) { $arguments += @('--natural-review-manifest-sha256', $NaturalReviewManifestSha256) }
if ($CorrectionImportSha256) { $arguments += @('--correction-import-sha256', $CorrectionImportSha256) }
if ($PlanOnly) { $arguments += '--plan-only' }
if ($FixturesOnly) { $arguments += '--fixtures-only' }
if ($IncludeCertificates) { $arguments += '--include-certificates' }

$start = [Diagnostics.ProcessStartInfo]::new($base, ($arguments.ForEach({ Quote-QuickArgument $_ }) -join ' '))
$start.WorkingDirectory = $root
$start.UseShellExecute = $false
$start.CreateNoWindow = $true
$start.EnvironmentVariables['PYTHONPATH'] = Join-Path $root 'src'
function Get-QuickRemainingMilliseconds {
    $bootElapsed = [Environment]::TickCount - [long]$bootEntered
    if ($bootElapsed -lt 0) { $bootElapsed += 4294967296 }
    [math]::Min(($end - [Diagnostics.Stopwatch]::GetTimestamp()) * 1000.0 / $frequency,
        $BudgetSeconds * 1000.0 - $bootElapsed)
}
if ((Get-QuickRemainingMilliseconds) -le 0) { throw 'The quick benchmark budget expired during launcher startup.' }
$process = [Diagnostics.Process]::Start($start)
$exitCode = 124
try {
    do {
        $remaining = Get-QuickRemainingMilliseconds
        if ($remaining -le 0) { break }
        if ($process.WaitForExit([int][math]::Min(100, $remaining))) {
            $exitCode = $process.ExitCode
            break
        }
    } while ($true)
} finally {
    if (-not $process.HasExited) { $process.Kill() }
    $process.Dispose()
    Write-Host "Quick benchmark evidence $run"
}
exit $exitCode
