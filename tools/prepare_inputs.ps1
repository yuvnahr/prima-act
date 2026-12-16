function Invoke-PrimaInputs([string]$Role, [string]$Scope) {
    if (-not [Environment]::Is64BitProcess -or $PSVersionTable.PSVersion -lt [Version]'5.1') {
        throw 'Use Windows PowerShell 5.1 x64.'
    }
    $root = Split-Path $PSScriptRoot
    $arguments = @('-B','-m','prima_act.benchmarks.prepare_inputs',$Scope,$Role)
    if ($Reference) { $arguments += @('--reference', $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Reference)) }
    if ($Offline) { $arguments += '--offline' }
    if ($CheckOnly) { $arguments += '--check-only' }
    if ($Start -and $Role -ne 'verifier') { $arguments += '--start' }
    $old = $env:PYTHONPATH
    try {
        $env:PYTHONPATH = Join-Path $root 'src'
        if ($Python314) { & $Python314 @arguments }
        elseif (Get-Command py.exe -ErrorAction SilentlyContinue) { & py.exe -3.14 @arguments }
        else { & python.exe @arguments }
    } finally { $env:PYTHONPATH = $old }
}
