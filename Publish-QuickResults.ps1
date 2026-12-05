[CmdletBinding(DefaultParameterSetName = 'Id')]
param(
    [Parameter(Mandatory, ParameterSetName = 'Id')]
    [ValidatePattern('^[0-9]{8}-[0-9]{6}-[0-9a-f]{8}$')][string]$RunId,
    [Parameter(Mandatory, ParameterSetName = 'Path')][string]$RunPath,
    [Parameter(Mandatory, ParameterSetName = 'Verify')][string]$VerifyBundle,
    [Parameter(Mandatory, ParameterSetName = 'Import')][string]$ImportZip,
    [Parameter(ParameterSetName = 'Id')][Parameter(ParameterSetName = 'Path')][switch]$Push,
    [Parameter(ParameterSetName = 'Id')][Parameter(ParameterSetName = 'Path')][string]$Attribution,
    [string]$Remote = 'origin',
    [string]$ControllerPython,
    [double]$SetupSeconds = -1
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
if (-not $ControllerPython) {
    $ControllerPython = Join-Path $root '.venv/Scripts/python.exe'
    if (-not (Test-Path -LiteralPath $ControllerPython -PathType Leaf)) {
        $ControllerPython = (Get-Command python.exe -ErrorAction Stop).Source
    }
}
$command = @('-B', '-m', 'prima_act.benchmarks.quick_results', '--root', $root)
if ($ImportZip) {
    $command += @('--import-zip', (Resolve-Path -LiteralPath $ImportZip).Path)
} elseif ($VerifyBundle) {
    $command += @('--verify', (Resolve-Path -LiteralPath $VerifyBundle).Path)
} else {
    if ($RunId) { $RunPath = Join-Path (Join-Path $root 'runs/quick-benchmarks') $RunId }
    if ($Push) { $command += @('--push', '--remote', $Remote) }
    if ($Attribution) { $command += @('--attribution', (Resolve-Path -LiteralPath $Attribution).Path) }
    $command += @('--run', (Resolve-Path -LiteralPath $RunPath).Path)
    if ($SetupSeconds -ge 0) {
        $command += @('--setup-seconds', $SetupSeconds.ToString([Globalization.CultureInfo]::InvariantCulture))
    }
}
$saved = $env:PYTHONPATH
try {
    $env:PYTHONPATH = Join-Path $root 'src'
    & $ControllerPython @command
    $status = $LASTEXITCODE
} finally {
    $env:PYTHONPATH = $saved
}
exit $status
