param([ValidateSet('A','B','setup','research')][string]$Target)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$root = Split-Path $PSScriptRoot
$scriptPath = switch ($Target) {
    'setup' { Join-Path $root 'setup.ps1' }
    'research' { Join-Path $root 'Prepare-Research.ps1' }
    default { Join-Path $root "Run-PrimaAct-$Target.ps1" }
}
$data = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($env:PRIMA_INPUT_ARGUMENTS)) | ConvertFrom-Json
Remove-Item Env:PRIMA_INPUT_ARGUMENTS
$bound = @{}
foreach ($item in $data.PSObject.Properties) { $bound[$item.Name] = $item.Value }
& $scriptPath @bound
exit $LASTEXITCODE
