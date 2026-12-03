function Invoke-PrimaQuickDispatch {
    param(
        [Parameter(Mandatory)][scriptblock]$Launcher,
        [Parameter(Mandatory)][hashtable]$Paths,
        [ValidateRange(1, 18000)][int]$BudgetSeconds = 18000,
        [switch]$PlanOnly
    )
    $arguments = $Paths.Clone()
    $arguments.BudgetSeconds = $BudgetSeconds
    $arguments.Profile = 'development-v2'
    $arguments.IncludeCertificates = $true
    if ($PlanOnly) { $arguments.PlanOnly = $true }
    & $Launcher $arguments
}
