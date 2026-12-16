[CmdletBinding(DefaultParameterSetName='Runner')]
param(
    [Parameter(Mandatory)][string]$Reference,
    [Parameter(Mandatory)][string]$Destination,
    [Parameter(Mandatory,ParameterSetName='Runner')][ValidatePattern('^[0-9a-f]{64}$')][string]$ConfigDigest,
    [Parameter(Mandatory,ParameterSetName='Runner')][ValidatePattern('^[0-9a-f]{64}$')][string]$PeerConfigDigest,
    [Parameter(Mandatory,ParameterSetName='Verifier')][ValidatePattern('^[0-9a-f]{64}$')][string]$SessionDigest,
    [Parameter(Mandatory,ParameterSetName='Verifier')][ValidateCount(2,2)][string[]]$ArchiveDigest,
    [Parameter(Mandatory,ParameterSetName='Verifier')][ValidateCount(2,2)][string[]]$HeadDigest,
    [Parameter(Mandatory,ParameterSetName='Verifier')][ValidateCount(2,2)][long[]]$ArchiveBytes
)
$ErrorActionPreference = 'Stop'
$value = Get-Content -LiteralPath $Reference -Raw -Encoding UTF8 | ConvertFrom-Json
$q = $value.qualification
if ($PSCmdlet.ParameterSetName -eq 'Runner') {
    if ($q.side -notin @('A','B') -or $ConfigDigest -eq $PeerConfigDigest) { throw 'Require distinct side plans.' }
    $q | Add-Member NoteProperty config_sha256 $ConfigDigest
    $q | Add-Member NoteProperty peer_config_sha256 $PeerConfigDigest
} else {
    if ($q.side -ne 'verifier') { throw 'Use the verifier reference.' }
    $q | Add-Member NoteProperty session_sha256 $SessionDigest
    $retained = @{}
    foreach ($i in 0,1) {
        if ($ArchiveDigest[$i] -cnotmatch '^[a-f0-9]{64}$' -or $HeadDigest[$i] -cnotmatch '^[a-f0-9]{64}$' -or
            $ArchiveBytes[$i] -lt 1) { throw 'Invalid archive or head pin.' }
        $retained[@('A','B')[$i]] = @{archive_sha256=$ArchiveDigest[$i];head_sha256=$HeadDigest[$i];bytes=$ArchiveBytes[$i]}
    }
    $q | Add-Member NoteProperty retained $retained
}
$path = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Destination)
$stream = [IO.File]::Open($path, 'CreateNew', 'Write')
try {
    $bytes = [Text.Encoding]::UTF8.GetBytes(($value | ConvertTo-Json -Depth 10))
    $stream.Write($bytes, 0, $bytes.Length)
} finally { $stream.Dispose() }
