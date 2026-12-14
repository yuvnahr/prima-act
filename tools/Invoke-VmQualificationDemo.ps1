[CmdletBinding()]
param(
    [string]$ControllerPython,
    [string]$Destination = (Join-Path ([IO.Path]::GetTempPath()) ("prima-demo-" + [guid]::NewGuid().ToString('N')))
)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
if (-not $ControllerPython) { $ControllerPython = Join-Path $root '.venv/Scripts/python.exe' }
$controller = (Resolve-Path -LiteralPath $ControllerPython).Path
if (Test-Path -LiteralPath $Destination) { throw 'Provide a new private demo directory.' }
$directory = (New-Item -ItemType Directory -Path $Destination).FullName
$start = [DateTimeOffset]::UtcNow.AddSeconds(-1)
$study = "vm-qualification-" + [guid]::NewGuid().ToString('N')
$session = @{schema=1; study=$study; start_utc=$start.ToString('o'); limit_seconds=3600; skew_ms=0}
$archives = @()
$pins = @()
$heads = @()
foreach ($side in 'A','B') {
    $launcher = Join-Path $root "Run-PrimaAct-$side.ps1"
    $config = Join-Path $directory "$side.json"
    $archive = Join-Path $directory "$side.zip"
    $bootstrap = @{
        side=$side; offline_demo=$true; session=$session
        provider_stop_utc=$start.AddHours(1).ToString('o')
        minimum_free_bytes=67108864
        run_root=(Join-Path $directory "$side/runs/$study")
        custody=(Join-Path $directory "$side/custody/$study")
    }
    [IO.File]::WriteAllText($config, ($bootstrap | ConvertTo-Json -Depth 5), [Text.UTF8Encoding]::new($false))
    $vm = @{ControllerPython=$controller; Config=$config; Profile='vm-qualification-v1'; ProgressMode='Plain'}
    $plan = & $launcher @vm -Mode Plan | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0 -or -not $plan.config_sha256) { throw "Plan failed on $side" }
    $vm.SplitDigest = $plan.config_sha256
    $result = & $launcher @vm -Mode Run -EnableVmQualification | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0 -or $result.state -ne 'SEALED') { throw "Rehearsal failed on $side. Inspect $directory" }
    $proof = & $launcher @vm -Mode Export -TrustedDigest $result.head_sha256 -RestrictedDestination $archive | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0 -or -not $proof.archive_sha256) { throw "Restricted export failed on $side" }
    $archives += $archive
    $pins += $proof.archive_sha256
    $heads += $result.head_sha256
}
$vm.SplitDigest = $plan.session_sha256
$verdict = Join-Path $directory 'comparison.json'
$comparison = & $launcher @vm -Mode Reconcile -SessionPath $archives -SessionDigest $pins -SideHeadDigest $heads -Destination $verdict | ConvertFrom-Json
if ($LASTEXITCODE -ne 3 -or $comparison.state -ne 'INCOMPLETE' -or $comparison.software_validation -ne 'PASS' -or
    $comparison.vm_qualified -or $comparison.analysis.strict -ne 18) { throw 'Unexpected offline verdict' }
[pscustomobject]@{software='PASS'; vm='INCOMPLETE'; synthetic_offers=18; report=$verdict} | ConvertTo-Json
