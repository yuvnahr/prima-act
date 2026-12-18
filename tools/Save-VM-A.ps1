#Requires -Version 5.1
param([string]$RunId = $env:PRIMA_VM_A_RUN)
$ErrorActionPreference = 'Stop'
if (!$RunId) { $RunId = Read-Host 'Run ID from the benchmark output' }
if ($RunId -notmatch '^\d{8}-\d{6}-[a-f0-9]{8}$') { throw 'Invalid run ID.' }
$source = Join-Path $PSScriptRoot '..\runs\benchmarks'
$done = Get-Content -LiteralPath "$source\$RunId\completion.json" -Raw -Encoding UTF8 | ConvertFrom-Json
if ($done.status -notin 'complete','limited' -or $done.paired_groups -lt 64) {
    throw "Run failed verification. Keep the VM and inspect $source\$RunId\completion.json"
}
$name = if ($done.status -eq 'limited') { "$RunId.limited.zip" } else { "$RunId.zip" }
$zip = Get-Item -LiteralPath "$source\$name"
$pin = (Get-Content -LiteralPath "$source\$name.sha256" -Raw).Trim()
if ($pin -notmatch ('^([a-f0-9]{64})  ' + [regex]::Escape($name) + '$')) { throw 'Invalid ZIP checksum file.' }
$hash = $Matches[1]
if ((Get-FileHash -LiteralPath $zip.FullName -Algorithm SHA256).Hash -ne $hash) { throw 'VM ZIP checksum failed.' }
Write-Host "Run $RunId | $($done.status) | $($done.paired_groups) paired groups | $([math]::Round($zip.Length/1GB, 2)) GiB"
$downloads = (Read-Host 'Paste the Downloads path printed on your laptop').Trim().TrimEnd('\')
if ($downloads -notmatch '^([a-z]):(\\.+\\Downloads)$' -or $downloads -match '\\\.\.?(\\|$)') {
    throw 'Use the full laptop path, for example C:\Users\Name\Downloads'
}
$share = "\\tsclient\$($Matches[1])$($Matches[2])"
if (!(Test-Path -LiteralPath $share -PathType Container)) { throw 'Reconnect with the laptop drive enabled in Remote Desktop.' }
$target = "$share\PRIMA-A\$RunId"
robocopy.exe $zip.DirectoryName $target $name "$name.sha256" /Z /IS /IT /R:3 /W:5
if ($LASTEXITCODE -ge 8 -or (Get-Item -LiteralPath "$target\$name").Length -ne $zip.Length -or
    (Get-Content -LiteralPath "$target\$name.sha256" -Raw).Trim() -ne $pin) {
    throw 'Transfer failed. Keep the VM and retry the save command.'
}
Write-Host "Laptop folder $downloads\PRIMA-A\$RunId"
Write-Host 'Run this in laptop PowerShell. Keep the VM unless it prints True.'
Write-Host ('(Get-FileHash -LiteralPath "$HOME\Downloads\PRIMA-A\' + $RunId + '\' + $name + '" -Algorithm SHA256).Hash -eq "' + $hash + '"')
