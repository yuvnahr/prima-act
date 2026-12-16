[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Installer,
    [Parameter(Mandatory)][ValidatePattern('^[a-fA-F0-9]{64}$')][string]$Sha256,
    [Parameter(Mandatory)][string]$Publisher,
    [string[]]$InstallerArguments,
    [switch]$AllowMachineChanges
)
$ErrorActionPreference = 'Stop'
$path = (Resolve-Path -LiteralPath $Installer).Path
$signature = Get-AuthenticodeSignature -LiteralPath $path
if ([IO.Path]::GetExtension($path) -ne '.exe' -or (Get-FileHash -LiteralPath $path).Hash -ne $Sha256 -or
    $signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -cne $Publisher) {
    throw 'Installer digest or Authenticode publisher differs from independent approval.'
}
if (-not $AllowMachineChanges) { Write-Host 'Verified only. Installation requires -AllowMachineChanges.'; return }
$process = Start-Process -FilePath $path -ArgumentList $InstallerArguments -WindowStyle Hidden -Wait -PassThru
if ($process.ExitCode -in 1641,3010) { throw 'Reboot required before preparation.' }
if ($process.ExitCode) { throw "Installer exited $($process.ExitCode)" }
