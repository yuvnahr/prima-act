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
    [string]$WorkerPython,
    [string]$Wheelhouse,
    [string]$Library,
    [string]$DevelopmentPanels,
    [string]$AlternateModels,
    [switch]$PlanOnly,
    [switch]$IncludeCertificates
)

$entered = [Diagnostics.Stopwatch]::GetTimestamp()
$bootEntered = [Environment]::TickCount
$ErrorActionPreference = 'Stop'
$frequency = [Diagnostics.Stopwatch]::Frequency
$end = $entered + $BudgetSeconds * $frequency
$root = $PSScriptRoot
$config = Join-Path $root '.venv/pyvenv.cfg'
$controller = Join-Path $root '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $controller -PathType Leaf)) {
    throw 'Prepare the CPython 3.14 controller environment in .venv first. See docs/quick-benchmarks.md.'
}
$base = Get-Content -LiteralPath $config | Where-Object { $_ -match '^home\s*=' } | Select-Object -First 1
# Start the base executable directly so the handle being watched owns the job.
$base = Join-Path (($base -split '=', 2)[1].Trim()) 'python.exe'
$runName = [DateTime]::UtcNow.ToString('yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0, 8)

function Resolve-QuickPath([string]$RelativePath) {
    if ([IO.Path]::IsPathRooted($RelativePath)) { return [IO.Path]::GetFullPath($RelativePath) }
    [IO.Path]::GetFullPath((Join-Path $root $RelativePath))
}

function Quote-QuickArgument([string]$Argument) {
    '"' + (($Argument -replace '(\\*)"', '$1$1\"') -replace '(\\+)$', '$1$1') + '"'
}

$run = Join-Path (Resolve-QuickPath $OutputRoot) $runName
$arguments = @('-B', '-m', 'prima_act.benchmarks.quick_process', '--entered', "$entered",
    '--boot-tick', "$bootEntered", '--frequency', "$frequency", '--budget', "$BudgetSeconds",
    '--controller', $controller, '--run', $run,
    '--root', $root, '--data', (Resolve-QuickPath $DatasetRoot), '--device', $Device)
foreach ($item in @(@('prepared', $Prepared), @('worker-python', $WorkerPython), @('wheelhouse', $Wheelhouse),
                    @('library', $Library), @('panels', $DevelopmentPanels), @('alternate-models', $AlternateModels))) {
    if ($item[1]) { $arguments += @(('--' + $item[0]), (Resolve-QuickPath $item[1])) }
}
if ($PlanOnly) { $arguments += '--plan-only' }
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
