[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('A','B')][string]$Side,
    [string]$Reference = $env:PRIMA_CAMPAIGN,
    [string]$Python314,
    [switch]$CheckOnly,
    [switch]$Offline,
    [switch]$Start
)
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'tools/prepare_inputs.ps1')
Invoke-PrimaInputs $Side 'qualification'
exit $LASTEXITCODE
