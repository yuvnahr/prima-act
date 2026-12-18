[CmdletBinding()]
param(
    [string]$DatasetRoot = 'datasets',
    [string]$OutputRoot = 'runs/benchmarks',
    [string]$Wheelhouse,
    [string]$Registration,
    [string]$StudyAttestation,
    [string]$StudyAttestationSha256,
    [string]$TransferExposureRegistry,
    [string]$DevelopmentUseJournal,
    [string]$CorrectionImport,
    [ValidatePattern('^[0-9a-f]{64}$')][string]$CorrectionImportSha256,
    [ValidatePattern('^[0-9a-f]{64}$')][string]$NaturalReviewManifestSha256,
    [string]$PilotCheckpoint,
    [string]$Study,
    [string]$ApprovedBy,
    [switch]$EstimationOnly,
    [ValidateSet('auto', 'cpu', 'cuda')][string]$Device = 'auto',
    [string]$ControllerPython,
    [string]$WorkerPython,
    [string]$AlternateModels,
    [ValidateRange(0, 2147483647)][int]$WallSeconds = 0,
    [ValidateRange(1, 1048576)][int]$MinimumFreeMiB = 256,
    [switch]$FixturesOnly,
    [switch]$PublicOnly
)

$ErrorActionPreference = 'Stop'
if ($PublicOnly -and ($FixturesOnly -or $CorrectionImport -or $CorrectionImportSha256 -or $Registration -or $StudyAttestation)) {
    throw 'PublicOnly runs development and controlled cases only. Omit fixture and study options.'
}
$ProgressPreference = 'Continue'
$root = $PSScriptRoot
Push-Location $root
$previousPythonPath = $env:PYTHONPATH
$previousPath = $env:Path
$wholeRun = [Diagnostics.Stopwatch]::StartNew()
if ($PublicOnly -and (!$WallSeconds -or $WallSeconds -gt 432000)) { $WallSeconds = 432000 }
$archiveReserve = if ($PublicOnly) { [math]::Min(10800, $WallSeconds * 0.10) } else { 0 }
$reportReserve = if ($PublicOnly) { [math]::Min(1800, $WallSeconds * 0.05) } else { 0 }
$script:ownedStageUnverified = $false
try {
    if (-not [IO.Path]::IsPathRooted($DatasetRoot)) { $DatasetRoot = Join-Path $root $DatasetRoot }
    if (-not [IO.Path]::IsPathRooted($OutputRoot)) { $OutputRoot = Join-Path $root $OutputRoot }
    $DatasetRoot = [IO.Path]::GetFullPath($DatasetRoot)
    $OutputRoot = [IO.Path]::GetFullPath($OutputRoot)
    $runName = [DateTime]::UtcNow.ToString('yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0, 8)
    $run = Join-Path $OutputRoot $runName
    if ($PublicOnly) { $env:PRIMA_VM_A_RUN = $runName }
    $logs = Join-Path $run 'logs'
    New-Item -ItemType Directory -Path $logs -Force | Out-Null
    $matrix = [Collections.Generic.List[object]]::new()

    $cpu = @(Get-CimInstance Win32_Processor)
    $os = Get-CimInstance Win32_OperatingSystem
    $video = @(Get-CimInstance Win32_VideoController)
    $freeRam = [math]::Round($os.FreePhysicalMemory / 1MB, 2)
    $totalRam = [math]::Round($os.TotalVisibleMemorySize / 1MB, 2)
    $cuda = @(if (Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue) {
        & nvidia-smi.exe --query-gpu=name,memory.total,memory.free,compute_cap,driver_version --format=csv,noheader,nounits
    })
    $freeVram = 0
    if ($cuda.Count) {
        $first = $cuda[0].Split(',')
        if ($first.Count -eq 5) { [void][int]::TryParse($first[2].Trim(), [ref]$freeVram) }
    }
    if ($PilotCheckpoint -and -not $FixturesOnly) {
        $PilotCheckpoint = [IO.Path]::GetFullPath($PilotCheckpoint)
        $checkpointPlan = Join-Path $PilotCheckpoint 'pilot-plan.json'
        if ($Device -eq 'auto' -and (Test-Path -LiteralPath $checkpointPlan -PathType Leaf)) {
            $checkpointDevice = (Get-Content -LiteralPath $checkpointPlan -Raw | ConvertFrom-Json).model.device
            if ($checkpointDevice -in @('cpu', 'cuda')) { $Device = $checkpointDevice }
        }
    }
    if ($Device -eq 'auto') { $Device = if ($freeVram -ge 3072) { 'cuda' } else { 'cpu' } }
    Write-Host ('CPU ' + (($cpu | ForEach-Object { "$($_.Name), $($_.NumberOfCores) cores, $($_.NumberOfLogicalProcessors) threads" }) -join ' | '))
    Write-Host "RAM $freeRam GiB available / $totalRam GiB total"
    if ($cuda.Count) {
        Write-Host ('GPU ' + ($cuda -join ' | ') + ' (name, total MiB, free MiB, compute capability, driver)')
    } else {
        $names = ($video | ForEach-Object { $_.Name }) -join ' | '
        Write-Host "GPU $names"
    }
    $fixtureHardware = $freeRam -ge 2 -and (Get-Command g++.exe -ErrorAction SilentlyContinue) -and
        (Get-Command git.exe -ErrorAction SilentlyContinue)
    $modelHardware = $freeRam -ge 4 -and ($Device -eq 'cpu' -or $freeVram -ge 3072)
    $hardwareStatus = if ($fixtureHardware -and ($FixturesOnly -or $modelHardware)) { 'OK' } else { 'Needs attention' }
    Write-Host "Hardware $hardwareStatus"
    Write-Host "Proceeding with the combined sequential benchmark run. Results $run"
    $gitRevision = if (Get-Command git.exe -ErrorAction SilentlyContinue) { & git rev-parse HEAD }
    [ordered]@{
        cpu = @($cpu | Select-Object Name, NumberOfCores, NumberOfLogicalProcessors)
        ram_available_gib = $freeRam
        ram_total_gib = $totalRam
        gpu = @($video | Select-Object Name, DriverVersion)
        cuda = $cuda
        device = $Device
        revision = $gitRevision
        hardware = $hardwareStatus
    } | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $run 'hardware.json') -Encoding UTF8

    function Write-Matrix {
        $json = ConvertTo-Json -InputObject @($matrix.ToArray()) -Depth 10
        $target = Join-Path $run 'matrix.json'
        $pending = Join-Path $run 'matrix.partial'
        [IO.File]::WriteAllText($pending, $json)
        if ([IO.File]::Exists($target)) {
            [IO.File]::Replace($pending, $target, (Join-Path $run 'matrix.previous.json'))
        }
        else { [IO.File]::Move($pending, $target) }
    }

    function Quote-WindowsArgument([string]$Argument) {
        if ($Argument -and $Argument -notmatch '[\s"]') { return $Argument }
        '"' + (($Argument -replace '(\\*)"', '$1$1\"') -replace '(\\+)$', '$1$1') + '"'
    }

    function Export-PublicRun {
        $remaining = [math]::Floor($WallSeconds - $wholeRun.Elapsed.TotalSeconds)
        if ($remaining -lt 2) {
            Write-Host "Wall limit reached. Raw outputs remain in $run"
            return 124
        }
        $start = [Diagnostics.ProcessStartInfo]::new($py, "-B -m prima_act.benchmarks.public_results $(Quote-WindowsArgument $run)")
        $start.WorkingDirectory = $root
        $start.UseShellExecute = $false
        $start.WindowStyle = [Diagnostics.ProcessWindowStyle]::Hidden
        $exporter = [Diagnostics.Process]::Start($start)
        try {
            if (-not $exporter.WaitForExit([int](1000 * ($remaining - 1)))) {
                $exporter.Kill()
                Write-Host "ZIP time limit reached. Raw outputs remain in $run"
                return 124
            }
            return $exporter.ExitCode
        } finally { $exporter.Dispose() }
    }

    function Test-Python([string]$Executable, [string]$Code) {
        $ErrorActionPreference = 'SilentlyContinue'
        & $Executable -c $Code *> $null
        return $LASTEXITCODE -eq 0
    }

    function Receipt([string]$Id, [string]$Name, [string]$Status, [string]$Reason, $Command, [double]$Seconds,
                     [string]$Artifact, $StageProcessCpuSeconds, $OwnedJob = $null) {
        $stored = $null
        $sha = $null
        $controllerCpuSeconds = $null
        $workerCpuSeconds = $null
        $readerCudaSeconds = $null
        $resources = Join-Path $logs "$Id.resources.jsonl"
        $resourceSha = $null
        $unparsed = 0
        if (Test-Path -LiteralPath $resources -PathType Leaf) {
            foreach ($line in Get-Content -LiteralPath $resources -Encoding UTF8) {
                try { $worker = $line | ConvertFrom-Json }
                catch {
                    if ($Status -eq 'complete/audited') { throw }
                    $unparsed++
                    continue
                }
                if ($null -ne $worker.controller_cpu_ns) { $controllerCpuSeconds = $worker.controller_cpu_ns / 1e9 }
                foreach ($metric in $worker.compute_ns.PSObject.Properties) {
                    if ($metric.Name -like '*_cpu_ns') { $workerCpuSeconds += [long]$metric.Value / 1e9 }
                    if ($worker.device -eq 'cuda' -and $metric.Name -eq 'reader_cuda_stream_ns') {
                        $readerCudaSeconds += [long]$metric.Value / 1e9
                    }
                }
            }
            $resourceSha = (Get-FileHash -LiteralPath $resources -Algorithm SHA256).Hash.ToLowerInvariant()
        }
        if ($Artifact -and (Test-Path -LiteralPath $Artifact -PathType Leaf)) {
            $stored = [IO.Path]::GetFullPath($Artifact)
            if (-not $stored.StartsWith($run + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
                $inputDirectory = Join-Path $run "inputs/$Id"
                [void][IO.Directory]::CreateDirectory($inputDirectory)
                $stored = Join-Path $inputDirectory (Split-Path -Leaf $Artifact)
                Copy-Item -LiteralPath $Artifact -Destination $stored
            }
            $sha = (Get-FileHash -LiteralPath $stored -Algorithm SHA256).Hash.ToLowerInvariant()
            $stored = $stored.Substring($run.Length + 1).Replace('\', '/')
        }
        $row = [ordered]@{
            id = $Id
            name = $Name
            status = $Status
            reason = $Reason
            argv = @($Command)
            elapsed_seconds = $Seconds
            stage_process_cpu_seconds = $StageProcessCpuSeconds
            controller_cpu_seconds = $controllerCpuSeconds
            worker_operation_cpu_seconds = $workerCpuSeconds
            reader_cuda_stream_seconds = $readerCudaSeconds
            worker_resources_sha256 = $resourceSha
            worker_resource_rows_unparsed = $unparsed
            owned_job = $OwnedJob
            artifact_scope = 'run'
            artifact = $stored
            sha256 = $sha
        }
        $position = 0
        while ($position -lt $matrix.Count -and $matrix[$position].id -ne $Id) { $position++ }
        if ($position -eq $matrix.Count) { $matrix.Add($row) } else { $matrix[$position] = $row }
        Write-Matrix
        Write-Host "$Id $Status$(if ($Reason) { ' | ' + $Reason })"
    }

    function Get-PilotOfferProgress([string]$Directory) {
        $planPath = Join-Path $Directory 'pilot-plan.json'
        $cellRoot = Join-Path $Directory 'cells'
        if (-not (Test-Path -LiteralPath $planPath) -or -not (Test-Path -LiteralPath $cellRoot)) { return }
        try {
            $plan = Get-Content -LiteralPath $planPath -Raw | ConvertFrom-Json
            $count = [int]$plan.count
            $arms = @($plan.arms.PSObject.Properties).Count
            $repeats = @($plan.seeds).Count
            if ($count -lt 1 -or $arms -lt 1 -or $repeats -lt 1) { return }
            $planned = 2 * [math]::Min(32, $count) + ($arms * $repeats + 1) * $count
            $completed = 0
            foreach ($cell in [IO.Directory]::EnumerateDirectories($cellRoot)) {
                if ([IO.File]::Exists((Join-Path $cell 'sealed.json'))) {
                    $spec = Get-Content -LiteralPath (Join-Path $cell 'inputs.json') -Raw | ConvertFrom-Json
                    $completed += @($spec.demands).Count
                    continue
                }
                $terminal = Join-Path $cell 'partial-terminals'
                if ([IO.Directory]::Exists($terminal)) {
                    foreach ($file in [IO.Directory]::EnumerateFiles($terminal, '*.json')) { $completed++ }
                }
            }
            if ($completed -le $planned) { [pscustomobject]@{ completed = $completed; planned = $planned } }
        } catch {
            # The producer may still be writing the plan or preparing a cell.
        }
    }

    function Invoke-Stage {
        param(
            [string]$Id, [string]$Name, [string]$Exe, [string[]]$Arguments,
            [string]$Datasets = 'OK', [bool]$Hardware = $true, [bool]$Gpu = $false,
            [int]$Estimate = 60, [string]$Missing, [string]$Artifact, [string]$Partial
        )
        $gpuLabel = if ($Gpu) { 'yes' } else { 'no' }
        $hwLabel = if ($Hardware) { 'OK' } else { 'unavailable' }
        Write-Host "$Id $Name | datasets $Datasets | hardware $hwLabel | GPU $gpuLabel"
        $command = @($Exe) + $Arguments
        if ($script:ownedStageUnverified) { $Missing = 'previous process-tree cleanup could not be verified' }
        $cap = [long][math]::Min(2147483647, [math]::Max(60, 2 * [long]$Estimate))
        # The supervisor accepts up to 48 hours per stage, including a cold-pilot forecast.
        if ($PublicOnly) { $cap = [long][math]::Min(172800, $cap) }
        if ($WallSeconds) {
            $reserve = if ($Id -eq 'Report') { 1 } else { [math]::Min(15, $WallSeconds / 10) }
            if ($PublicOnly) {
                $reserve = $archiveReserve + 30
                if ($Id -ne 'Report') { $reserve += $reportReserve }
            }
            $cap = [long][math]::Min($cap, [math]::Floor($WallSeconds - $wholeRun.Elapsed.TotalSeconds - $reserve))
            if ($cap -le 0 -and -not $Missing) { $Missing = 'campaign wall budget exhausted' }
        }
        if (-not $Missing) {
            $drive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($run))
            if ($drive.AvailableFreeSpace -lt ([long]$MinimumFreeMiB * 1MB)) {
                $Missing = "output drive has less than $MinimumFreeMiB MiB free"
            }
        }
        if ($Missing -or -not $Hardware) {
            if (-not $Missing) { $Missing = 'hardware preflight did not pass' }
            Receipt $Id $Name 'blocked' $Missing $command 0 $Artifact
            return $false
        }
        $stdout = Join-Path $logs "$Id.stdout.log"
        $stderr = Join-Path $logs "$Id.stderr.log"
        $requestPath = Join-Path $logs "$Id.json"
        $executionPath = Join-Path $logs "$Id.execution.json"
        $stopPath = Join-Path $logs "$Id.stop-requested"
        $clock = [Diagnostics.Stopwatch]::StartNew()
        $pilotBaseline = 0
        if ($Id -eq 'B02') { $pilotBaseline = [int](Get-PilotOfferProgress (Split-Path -Parent $Artifact)).completed }
        $process = $null
        $owned = $null
        $verifiedJob = $false
        try {
            $request = [ordered]@{ schema = 1; argv = $command; entered = [Diagnostics.Stopwatch]::GetTimestamp()
                frequency = [Diagnostics.Stopwatch]::Frequency; boot_tick = [Environment]::TickCount; seconds = $cap }
            [IO.File]::WriteAllText($requestPath, ($request | ConvertTo-Json -Depth 5))
            $supervisor = if (Test-Path -LiteralPath $py -PathType Leaf) { $py } else { $launcher }
            $argv = @('-B', '-m', 'prima_act.benchmarks.stage_process', '--request', $requestPath)
            if ($supervisor -eq $launcher) { $argv = @('-3.14') + $argv }
            $quoted = ($argv | ForEach-Object { Quote-WindowsArgument $_ }) -join ' '
            $start = [Diagnostics.ProcessStartInfo]::new($supervisor, $quoted)
            $start.WorkingDirectory = $root
            $start.UseShellExecute = $false
            $start.CreateNoWindow = $true
            $start.WindowStyle = [Diagnostics.ProcessWindowStyle]::Hidden
            $start.EnvironmentVariables['PYTHONPATH'] = Join-Path $root 'src'
            $start.EnvironmentVariables['PRIMA_STAGE_RESOURCES'] = Join-Path $logs "$Id.resources.jsonl"
            $process = [Diagnostics.Process]::Start($start)
            Receipt $Id $Name 'running' '' $command 0 $null $null
            $pilotProgress = $null
            $nextPilotPoll = 0
            do {
                $elapsed = $clock.Elapsed.TotalSeconds
                if ($elapsed -ge $cap + 5) { throw 'stage supervisor did not return before its watchdog grace period' }
                $percent = [int][math]::Min(95, 100 * $elapsed / [math]::Max(1, $Estimate))
                $seconds = [int][math]::Max(0, $Estimate - $elapsed)
                $last = Get-Content -LiteralPath $stdout -Tail 1 -ErrorAction SilentlyContinue
                $display = if ($last -and $last.Length -lt 130) { $last } else { 'Running' }
                if ($display -match '^Progress ([0-9]+)/([0-9]+) ' -and [int]$Matches[1] -gt 1) {
                    $completed = [int]$Matches[1] - 1
                    $planned = [int]$Matches[2]
                    $percent = [int](100 * $completed / $planned)
                    $seconds = [int]($elapsed * ($planned - $completed) / $completed)
                }
                if ($Id -eq 'B02') {
                    if ($elapsed -ge $nextPilotPoll) {
                        $pilotProgress = Get-PilotOfferProgress (Split-Path -Parent $Artifact)
                        $nextPilotPoll = $elapsed + 5
                    }
                    if ($pilotProgress.completed -gt 0) {
                        $completed = $pilotProgress.completed
                        $planned = $pilotProgress.planned
                        $percent = [int][math]::Min(99, 100 * $completed / $planned)
                        if ($completed -gt $pilotBaseline) {
                            $seconds = [int]($elapsed * ($planned - $completed) / ($completed - $pilotBaseline))
                        }
                        $display = "$completed of $planned offers recorded"
                    }
                }
                $eta = if ($seconds -gt 0) { "ETA about ${seconds}s" } else { 'ETA pending' }
                $activity = if ($Id -eq 'B00' -and $display -match '^(baseline-omission|audit-|diagnose-|summary-)') {
                    'B01 Offline evaluator acceptance'
                } else { "$Id $Name" }
                Write-Progress -Activity $activity -Status "$display | $eta" -PercentComplete $percent
                if (-not $process.HasExited) { Start-Sleep -Milliseconds 500 }
            } while (-not $process.HasExited)
            Write-Progress -Activity "$Id $Name" -Completed
            $owned = Get-Content -LiteralPath $executionPath -Raw | ConvertFrom-Json
            if ($owned.request_sha256 -ne (Get-FileHash -LiteralPath $requestPath).Hash.ToLowerInvariant() -or
                $null -eq $owned.remaining_job_processes -or $owned.remaining_job_processes -ne 0) {
                throw 'stage has no matching verified process-tree cleanup receipt'
            }
            $verifiedJob = $true
            if ($owned.status -in @('deadline', 'operator_stop')) {
                Receipt $Id $Name 'partial' $owned.status $command $clock.Elapsed.TotalSeconds $executionPath $null $owned
                return $false
            }
            if ($process.ExitCode -ne 0 -or $owned.status -ne 'exited' -or $owned.exit_code -ne 0) {
                Get-Content -LiteralPath $stderr -Tail 8 -ErrorAction SilentlyContinue | ForEach-Object { Write-Host $_ }
                Receipt $Id $Name 'failed' "exit $($process.ExitCode), see logs/$Id.stderr.log" $command $clock.Elapsed.TotalSeconds $executionPath $null $owned
                return $false
            }
            if ($Artifact -and -not (Test-Path -LiteralPath $Artifact -PathType Leaf)) {
                Receipt $Id $Name 'failed' "expected result file is missing at $Artifact" $command $clock.Elapsed.TotalSeconds $executionPath $null $owned
                return $false
            }
            if (($Id -like 'B08*' -or $Id -in @('B05', 'B05-MuSiQue', 'B06', 'B11', 'B12')) -and -not $Partial) {
                $coverageReceipt = Get-Content -Raw -LiteralPath $Artifact | ConvertFrom-Json
                $Partial = $coverageReceipt.coverage_reason
            }
            $status = if ($Partial) { 'partial' } else { 'complete/audited' }
            if (-not $Artifact) { $Artifact = $stdout }
            Receipt $Id $Name $status $Partial $command $clock.Elapsed.TotalSeconds $Artifact $null $owned
            return $true
        } catch {
            Write-Progress -Activity "$Id $Name" -Completed
            if ($process -and -not $verifiedJob) { $script:ownedStageUnverified = $true }
            Receipt $Id $Name 'failed' $_.Exception.Message $command $clock.Elapsed.TotalSeconds $executionPath $null $owned
            return $false
        } finally {
            if ($process) {
                if (-not $process.HasExited) {
                    [IO.File]::WriteAllText($stopPath, '')
                    if (-not $process.WaitForExit(3000)) { $process.Kill(); [void]$process.WaitForExit(1000) }
                }
                $process.Dispose()
            }
        }
    }

    $py = if ($ControllerPython) { [IO.Path]::GetFullPath($ControllerPython) } else { Join-Path $root '.venv/Scripts/python.exe' }
    if ($PublicOnly) {
        $inputs = New-Item -ItemType Directory -Path (Join-Path $run 'inputs') -Force
        Copy-Item -LiteralPath (Join-Path $root 'configs/public-development-review.json'), (Join-Path $root 'configs/public-development-panels.json') -Destination $inputs.FullName
        if ($env:PRIMA_VM_A_SETUP -match '^\d{8}-\d{6}-[a-f0-9]{8}$') {
            $setupPath = Join-Path $root "runs/bootstrap/$env:PRIMA_VM_A_SETUP"
            Copy-Item -LiteralPath $setupPath -Destination (Join-Path $run 'setup') -Recurse
        }
    }
    $planned = if ($FixturesOnly) { @('B00', 'B01', 'B03') } else {
        @('B00', 'B01', 'B02', 'B03', 'B04-scifact', 'B04-nfcorpus', 'B04-fiqa', 'B05', 'B05-MuSiQue', 'B06',
          'B07', 'B08a-Software', 'B08a-Legal', 'B08b', 'B09', 'B10', 'B11', 'B12')
    }
    if ($PublicOnly) {
        Write-Host 'Exploratory public-data run. No protected final measurements.'
        foreach ($id in @('Calibration') + $planned[4..($planned.Count - 1)]) {
            $matrix.Add([ordered]@{ id = $id; status = 'deferred'; reason = 'Outside the public development run' })
        }
        $planned = @('B00', 'B01', 'B02', 'B03', 'B06-Controlled')
    }
    foreach ($id in $planned) { $matrix.Add([ordered]@{ id = $id; status = 'planned' }) }
    Write-Matrix
    $launcher = (Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
    $setupOk = Test-Path -LiteralPath $py
    if (-not $setupOk -and -not $ControllerPython) {
        $setupOk = Invoke-Stage -Id 'Setup-Python' -Name 'Create CPython 3.14 controller environment' -Exe $launcher `
            -Arguments @('-3.14', '-m', 'venv', (Join-Path $root '.venv')) `
            -Missing $(if (-not $launcher) { 'CPython 3.14 launcher unavailable' }) -Estimate 30
    }
    $env:PYTHONPATH = Join-Path $root 'src'
    $env:Path = (Join-Path $root '.venv/Scripts') + [IO.Path]::PathSeparator + $env:Path
    $bench = @('-m', 'prima_act.benchmarks')
    $studyArgs = @()
    if ($StudyAttestation) { $studyArgs += @('--study-attestation', [IO.Path]::GetFullPath($StudyAttestation)) }
    if ($StudyAttestationSha256) { $studyArgs += @('--study-attestation-sha256', $StudyAttestationSha256) }
    $transferIdentityArgs = @()
    if ($TransferExposureRegistry) { $transferIdentityArgs += @('--exposure-registry', [IO.Path]::GetFullPath($TransferExposureRegistry)) }
    if ($DevelopmentUseJournal) { $transferIdentityArgs += @('--development-use-journal', [IO.Path]::GetFullPath($DevelopmentUseJournal)) }
    $missingTransferIdentity = if (!$TransferExposureRegistry -or !$DevelopmentUseJournal) { 'needs a protected exposure registry and private use journal' }
    $wikiIdentityArgs = @('--reservation-data', $DatasetRoot) + $transferIdentityArgs
    $fixtureMissing = if (-not $setupOk) { "CPython 3.14 controller unavailable at $py" }
    $pipArgs = @('-m', 'pip', 'install', '--constraint', (Join-Path $root 'requirements-dev.txt'))
    if ($Wheelhouse) {
        $Wheelhouse = (Resolve-Path -LiteralPath $Wheelhouse).Path
        $pipArgs += @('--no-index', '--find-links', $Wheelhouse)
    }
    if ($setupOk) {
        $versionCheck = "import sys; assert sys.implementation.name == 'cpython' and sys.version_info[:2] == (3, 14)"
        $coreCheck = "import tokenizers; assert tokenizers.__version__ == '0.22.2'"
        if (-not (Test-Python $py $versionCheck)) { $fixtureMissing = 'controller must be CPython 3.14' }
        elseif (-not (Test-Python $py $coreCheck)) {
            $installed = Invoke-Stage -Id 'ControllerInstall' -Name 'Install pinned benchmark controller dependencies' `
                -Exe $py -Arguments ($pipArgs + 'tokenizers==0.22.2') -Estimate 30
            if (-not $installed -or -not (Test-Python $py $coreCheck)) {
                $fixtureMissing = 'pinned benchmark controller dependencies unavailable'
            }
        }
    }
    [void](Invoke-Stage -Id 'Benchmark-CLI' -Name 'Archive the benchmark command interface' -Exe $py `
        -Arguments ($bench + '--help') -Missing $fixtureMissing -Estimate 10 `
        -Artifact (Join-Path $logs 'Benchmark-CLI.stdout.log'))
    $fixture = Join-Path $run 'fixtures'
    Write-Host 'B01 Evaluator acceptance follows the B00 fixture runs in the same clean export.'
    $fixtureArgs = @((Join-Path $root 'tools/verify_fixture.py'), '--out', $fixture)
    if ($Wheelhouse) { $fixtureArgs += @('--wheelhouse', $Wheelhouse) }
    $fixtureEstimate = if ($PublicOnly) { 2700 } elseif ($FixturesOnly -and $WallSeconds -ge 840) { 330 } else { 300 }
    $fixturesOk = Invoke-Stage -Id 'B00' -Name 'Shipped tests and baseline fixture parity' -Exe $py -Arguments $fixtureArgs `
        -Hardware $fixtureHardware -Missing $fixtureMissing -Estimate $fixtureEstimate -Artifact (Join-Path $fixture 'receipt.json')
    Write-Host "B01 Evaluator acceptance | datasets $(if ($fixturesOk) { 'OK' } else { 'needed' }) | hardware $hardwareStatus | GPU no"
    if ($fixturesOk) {
        Receipt 'B01' 'Evaluator acceptance' 'complete/audited' '' (@($py) + $fixtureArgs) 0 (Join-Path $fixture 'receipt.json')
    } else {
        Receipt 'B01' 'Evaluator acceptance' 'blocked' 'clean fixture and evaluator verification did not complete' @() 0 ''
        if ($PublicOnly) { throw 'Fixture check failed. See logs/B00.stderr.log before starting GPU work.' }
    }

    $racePath = Join-Path $run 'B03'
    $cacheOk = $false
    $preparedOk = $false
    $inferenceOk = $false
    $pilotOk = $false
    $calOk = $false
    $preparedRoot = Join-Path $DatasetRoot 'prepared/wikifactdiff'
    $prepared = $preparedRoot
    $pilot = Join-Path $run 'B02'
    $calibration = Join-Path $run 'Calibration'
    $pilotEstimate = 10800
    $pilotCount = 128
    $vmArgs = @()
    if ($PublicOnly) {
        $vmArgs = @('--public-vm')
        Write-Host "Total limit $WallSeconds seconds, including report and ZIP. Checking deliveries before long work."
    }
    $primaryEstimate = 118800
    if (-not $FixturesOnly) {
        $naturalPublic = Join-Path $DatasetRoot 'natural/development-public.json'
        $naturalTruth = Join-Path $DatasetRoot 'natural/development-truth.json'
        $hasNatural = $NaturalReviewManifestSha256 -and (Test-Path -LiteralPath $naturalPublic -PathType Leaf) -and
            (Test-Path -LiteralPath $naturalTruth -PathType Leaf) -and
            (Test-Path -LiteralPath (Join-Path $DatasetRoot 'natural/development-review.json') -PathType Leaf) -and
            (Test-Path -LiteralPath (Join-Path $DatasetRoot 'natural/development-attribution.json') -PathType Leaf)
        if (-not $Registration) { $Registration = Join-Path $DatasetRoot 'registration.json' }
        $Registration = [IO.Path]::GetFullPath($Registration)
        $dataOk = $false
        if (-not $fixtureMissing) {
            $dataCheck = "import packaging, pyarrow; assert (packaging.__version__, pyarrow.__version__) == ('26.4', '23.0.1')"
            $dataOk = Test-Python $py $dataCheck
            if (-not $dataOk) {
                $dataOk = Invoke-Stage -Id 'DataInstall' -Name 'Install pinned data environment' -Exe $py `
                    -Arguments ($pipArgs + @('pyarrow==23.0.1', 'packaging==26.4')) -Estimate 60
                $dataOk = $dataOk -and (Test-Python $py $dataCheck)
            }
        }
        if ($PublicOnly) {
            $wikiCheck = 'import sys; from pathlib import Path; from prima_act.benchmarks import bootstrap_data as b; print(b.pinned_dataset(Path(sys.argv[1]), b.RAW, False))'
            $cacheOk = Invoke-Stage -Id 'Datasets' -Name 'Acquire or verify pinned WikiFactDiff' -Exe $py `
                -Arguments @('-c', $wikiCheck, $DatasetRoot) -Missing $fixtureMissing -Estimate 180 `
                -Artifact (Join-Path $logs 'Datasets.stdout.log')
        } else {
            $cacheOk = Invoke-Stage -Id 'Datasets' -Name 'Acquire or verify shared public data' -Exe $py `
                -Arguments ($bench + @('datasets', '--root', $DatasetRoot)) -Datasets 'cache or one-time download' `
                -Missing $fixtureMissing -Estimate 180 -Artifact (Join-Path $DatasetRoot 'datasets.json')
        }
        if ($cacheOk) {
            $exposure = Join-Path $DatasetRoot 'exposure.json'
            if (-not (Test-Path -LiteralPath $exposure)) {
                [IO.File]::WriteAllText($exposure, '{"release_fresh":null,"prefix_risk":null,"exact_diagnostics":null,"temporal_confirm":null,"prima_act":null}')
            }
            $prepare = $bench + @('prepare-wiki', '--raw', (Join-Path $DatasetRoot 'wikifactdiff/legacy.parquet'),
                '--release', 'bb17ffbff7b2d28e4cd12e251af3db50d7fa18ea', '--exposure', $exposure, '--out', $preparedRoot, '--cache')
            $prepareLog = Join-Path $logs 'Prepare.stdout.log'
            if ($PublicOnly) { $prepare += '--expanded-public' }
            $prepareMissing = if (-not $dataOk) { 'the pinned data environment is unavailable' }
            $preparedOk = Invoke-Stage -Id 'Prepare' -Name 'Build or verify the WikiFactDiff split' -Exe $py `
                -Arguments $prepare -Missing $prepareMissing -Estimate $(if ($PublicOnly) { 900 } else { 60 }) -Artifact $prepareLog
            if ($preparedOk) {
                try {
                    $result = Get-Content -LiteralPath $prepareLog -Raw | ConvertFrom-Json
                    $census = Join-Path $result.prepared 'census.json'
                    if ((Get-FileHash -LiteralPath $census -Algorithm SHA256).Hash -ne $result.census_sha256) {
                        throw 'Prepared WikiFactDiff census changed before archive'
                    }
                    Receipt 'Prepared-Census' 'WikiFactDiff split manifest' 'complete/audited' '' @() 0 $census
                    $prepared = $result.prepared
                } catch {
                    $preparedOk = $false
                    Receipt 'Prepared-Census' 'WikiFactDiff split manifest' 'failed' $_.Exception.Message @() 0 ''
                }
            }
        }
        if (-not $WorkerPython) { $WorkerPython = Join-Path $root '.model-venv/Scripts/python.exe' }
        $WorkerPython = [IO.Path]::GetFullPath($WorkerPython)
        $workerReady = Test-Path -LiteralPath $WorkerPython
        if ($modelHardware -and $fixturesOk -and -not $workerReady) {
            $workerReady = Invoke-Stage -Id 'WorkerPython' -Name 'Create isolated model environment' -Exe $launcher `
                -Arguments @('-3.10', '-m', 'venv', (Split-Path (Split-Path $WorkerPython))) `
                -Missing $(if (-not $launcher) { 'CPython 3.10 launcher unavailable' }) -Estimate 45
        }
        $modelCache = Join-Path $DatasetRoot 'models'
        $models = Join-Path $modelCache "models-$Device.json"
        if ($modelHardware -and $fixturesOk -and $workerReady) {
            $versionCheck = "from importlib.metadata import version; assert version('torch').startswith('2.9.1'); assert version('transformers') == '4.57.6'; assert version('bitsandbytes') == '0.49.2'"
            if (-not (Test-Python $WorkerPython $versionCheck)) {
                $workerReady = Invoke-Stage -Id 'WorkerPip' -Name 'Update the worker package installer' -Exe $WorkerPython `
                    -Arguments @('-m', 'pip', 'install', 'pip==26.2.1') -Estimate 30
                if ($workerReady) {
                    $torch = if ($Device -eq 'cuda') {
                        @('torch==2.9.1+cu126', '--index-url', 'https://download.pytorch.org/whl/cu126')
                    } else {
                        @('torch==2.9.1+cpu', '--index-url', 'https://download.pytorch.org/whl/cpu')
                    }
                    $workerReady = Invoke-Stage -Id 'WorkerTorch' -Name 'Install pinned PyTorch' -Exe $WorkerPython `
                        -Arguments (@('-m', 'pip', 'install') + $torch + @('--extra-index-url', 'https://pypi.org/simple')) `
                        -Gpu ($Device -eq 'cuda') -Estimate 900
                }
                if ($workerReady) {
                    $workerReady = Invoke-Stage -Id 'WorkerRuntime' -Name 'Install pinned model runtime' -Exe $WorkerPython `
                        -Arguments @('-m', 'pip', 'install', 'transformers==4.57.6', 'accelerate==1.12.0',
                            'bitsandbytes==0.49.2', 'sentencepiece==0.2.1') -Estimate 180
                }
            }
            if ($workerReady) {
                $inferenceOk = Invoke-Stage -Id 'Models' -Name 'Acquire or reuse pinned model files' -Exe $py `
                    -Arguments ($bench + @('models', '--root', $modelCache, '--device', $Device)) -Estimate 1800 -Artifact $models
                if ($inferenceOk) {
                    if (-not $AlternateModels) {
                        $defaultAlternate = Join-Path $modelCache "models-$Device-alternate.json"
                        if (-not (Test-Path -LiteralPath $Registration -PathType Leaf)) {
                            $alternateOk = Invoke-Stage -Id 'Models-Alternate' -Name 'Acquire or reuse the pinned B11 reader' -Exe $py `
                                -Arguments ($bench + @('models', '--root', $modelCache, '--device', $Device, '--alternate')) `
                                -Estimate 300 -Artifact $defaultAlternate
                            if ($alternateOk) { $AlternateModels = $defaultAlternate }
                        } elseif (Test-Path -LiteralPath $defaultAlternate -PathType Leaf) {
                            $frozen = Get-Content -LiteralPath $Registration -Raw | ConvertFrom-Json
                            if ($frozen.secondary.alternate_manifest_sha256 -eq (Get-FileHash -LiteralPath $defaultAlternate).Hash) {
                                $AlternateModels = $defaultAlternate
                            }
                        }
                    }
                    $native = Join-Path $run 'libprima_act_native.dll'
                    Copy-Item -LiteralPath (Join-Path $fixture 'build-candidate/libprima_act_native.disabled') -Destination $native
                    $workerArgs = @('--worker-python', $WorkerPython, '--models', $models, '--device', $Device, '--library', $native) + $studyArgs
                    & $WorkerPython -m pip freeze | Set-Content -LiteralPath (Join-Path $run 'worker-lock.txt') -Encoding UTF8
                    if ($preparedOk) {
                        $checkPath = Join-Path $run 'ModelCheck'
                        $inferenceOk = Invoke-Stage -Id 'ModelCheck' -Name 'Measure actual worker and device fit' -Exe $py `
                            -Arguments ($bench + @('check-models', '--prepared', $prepared, '--out', $checkPath) + $workerArgs + $vmArgs) `
                            -Gpu ($Device -eq 'cuda') -Estimate $(if ($PublicOnly) { 1800 } else { 180 }) `
                            -Artifact (Join-Path $checkPath 'receipt.json')
                        if ($inferenceOk) {
                            if ($PublicOnly) {
                                $delivery = Get-Content -LiteralPath (Join-Path $checkPath 'delivery.json') -Raw | ConvertFrom-Json
                                if (-not $delivery.passed) { throw 'No strict delivery in a preflight arm.' }
                                Receipt 'Delivery-Check' 'Scored development delivery preflight' 'complete/audited' '' @() 0 (Join-Path $checkPath 'delivery.json')
                                $serviceSeconds = [double]$delivery.p90_ns / 1e9
                                if ($serviceSeconds -gt 30) { $pilotCount = 16 }
                                elseif ($serviceSeconds -gt 8) { $pilotCount = 32 }
                                Write-Host "Strict delivery check passed. Fixed32 $($delivery.successes.fixed32)/4, independent reuse $($delivery.successes.independent)/4. Pilot groups $pilotCount."
                            }
                            $probe = Get-Content -LiteralPath (Join-Path $checkPath 'receipt.json') -Raw | ConvertFrom-Json
                            $stages = $probe.attempts[0].stages_ns.PSObject.Properties.Value
                            $secondsPerOffer = ($stages | Measure-Object -Sum).Sum / 1e9
                            $pilotEstimate = [int][math]::Max($pilotEstimate, $secondsPerOffer * 6 * (32 + 3 * 128))
                            $primaryEstimate = [int][math]::Max($primaryEstimate, $secondsPerOffer * 12288 * 1.25 * 1.30)
                            if ($PublicOnly) {
                                $pilotEstimate = [int][math]::Ceiling($serviceSeconds * 21 * $pilotCount)
                                $primaryEstimate = [int][math]::Ceiling($serviceSeconds * 15360)
                            }
                            [ordered]@{
                                sample_seconds_per_offer = $secondsPerOffer
                                sample_size = 1
                                pilot_groups = $pilotCount
                                wall_limit_seconds = $WallSeconds
                                pilot_estimated_seconds = $pilotEstimate
                                primary_estimated_seconds = $primaryEstimate
                            } | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $run 'forecast.json') -Encoding UTF8
                            Write-Host "Initial pilot estimate about $([math]::Round($pilotEstimate / 3600, 1)) h"
                        }
                    }
                }
            }
        }
        $needsPilot = if (-not ($preparedOk -and $inferenceOk)) { 'needs a verified corpus, fixture gate and model runtime' }
        if ($PilotCheckpoint -and -not $needsPilot) {
            $imported = Invoke-Stage -Id 'B02-Import' -Name 'Audit and import a saved development pilot' -Exe $py `
                -Arguments ($bench + @('import-pilot', '--prepared', $prepared, '--checkpoint', $PilotCheckpoint,
                    '--out', $pilot, '--models', $models, '--device', $Device)) `
                -Estimate 300 -Artifact (Join-Path $logs 'B02-Import.stdout.log')
            if ($imported) {
                $workerArgs[$workerArgs.Count - 1] = Join-Path $pilot 'native.dll'
            } else {
                $needsPilot = 'the requested pilot checkpoint did not pass import'
            }
        }
        $auditOptions = @('--require-full')
        if ($PublicOnly) {
            if (-not $inferenceOk) { throw 'Preflight failed. Check logs/ModelCheck.stderr.log and ModelCheck/delivery.json if present.' }
            if ($pilotCount -lt 128) { $auditOptions = @() }
            $pilotEstimate = [int][math]::Min(21600, [math]::Max(7200, $pilotEstimate))
        }
        $pilotOk = Invoke-Stage -Id 'B02' -Name 'Development inference and cost pilot' -Exe $py `
            -Arguments ($bench + @('pilot', '--prepared', $prepared, '--out', $pilot, '--count', "$pilotCount") + $workerArgs + $vmArgs) `
            -Hardware $modelHardware -Gpu ($Device -eq 'cuda') -Datasets $(if ($preparedOk) { 'OK' } else { 'needed' }) `
            -Missing $needsPilot -Estimate $pilotEstimate -Artifact (Join-Path $pilot 'pilot.json')
        if ($pilotOk) {
            $pilotOk = Invoke-Stage -Id 'B02-Audit' -Name 'Recompute development pilot settings' -Exe $py `
                -Arguments ($bench + @('audit-pilot', '--run', $pilot) + $auditOptions) `
                -Estimate $(if ($PublicOnly) { 1800 } else { 300 }) -Artifact (Join-Path $logs 'B02-Audit.stdout.log')
        }
        if ($PublicOnly) {
            if (-not $pilotOk) { throw 'Pilot or replay failed. Stopping before the comparison runs.' }
            $draft = Get-Content -LiteralPath (Join-Path $pilot 'pilot.json') -Raw | ConvertFrom-Json
            $fixed = $draft.selected_fixed
            if ($draft.distinct_units -ne $pilotCount -or $draft.results.$fixed.successful -lt 1) {
                throw 'Pilot incomplete or no strict deliveries on the full corpus. See B02/pilot.json.'
            }
            Write-Host "Full-corpus pilot $fixed delivered $($draft.results.$fixed.successful)/$($draft.results.$fixed.offered)."
        }
        if ($pilotOk -and -not $PublicOnly) {
            $calOk = Invoke-Stage -Id 'Calibration' -Name 'Disjoint PrefixRisk harm calibration' -Exe $py `
                -Arguments ($bench + @('calibrate', '--prepared', $prepared, '--out', $calibration) + $wikiIdentityArgs + $workerArgs) `
                -Missing $missingTransferIdentity -Estimate 5400 -Artifact (Join-Path $calibration 'receipt.json')
        }
    }

    $raceOk = Invoke-Stage -Id 'B03' -Name 'Release race matrix and open-loop stress' -Exe $py `
        -Arguments ($bench + @('race', '--out', $racePath)) -Missing $fixtureMissing -Estimate 10 `
        -Artifact (Join-Path $racePath 'receipt.json')

    if (-not $FixturesOnly) {
        $needsData = if (-not ($cacheOk -and $inferenceOk -and $raceOk)) { 'needs verified datasets, model runtime and B03 gate' }
        $gpu = $Device -eq 'cuda'
        $dataLabel = if ($cacheOk) { 'OK' } else { 'needed' }
    }
    if (-not $FixturesOnly -and -not $PublicOnly) {
        if (-not (Test-Path -LiteralPath $Registration) -and $ApprovedBy -and $Study -and $pilotOk -and $calOk -and $raceOk) {
            $freeze = $bench + @('freeze', '--prepared', $prepared, '--pilot', $pilot, '--calibration',
                (Join-Path $calibration 'receipt.json'), '--race-gate', (Join-Path $racePath 'receipt.json'),
                '--study', $Study, '--approved-by', $ApprovedBy, '--out', $Registration)
            if ($EstimationOnly) { $freeze += '--estimation-only' }
            if ($AlternateModels) { $freeze += @('--alternate-models', [IO.Path]::GetFullPath($AlternateModels)) }
            if ($hasNatural) {
                $freeze += @('--natural-public', $naturalPublic, '--natural-truth', $naturalTruth,
                    '--natural-review-manifest-sha256', $NaturalReviewManifestSha256)
            }
            $freeze += $wikiIdentityArgs + $studyArgs
            [void](Invoke-Stage -Id 'Freeze' -Name 'Verify the power calculation and write signed-off registration' -Exe $py `
                -Arguments $freeze -Estimate 10 -Artifact $Registration)
        }
        $registered = Test-Path -LiteralPath $Registration -PathType Leaf
        if ($registered) {
            $signed = Get-Content -LiteralPath $Registration -Raw | ConvertFrom-Json
            $registered = $signed.status -eq 'frozen' -and $signed.code_revision -eq $gitRevision
            if ($registered) {
                Write-Host 'Registration Archive the frozen run inputs | datasets OK | hardware OK | GPU no'
                Receipt 'Registration' 'Frozen registration for this run' 'complete/audited' '' @() 0 $Registration
                $Registration = Join-Path $run ($matrix | Where-Object { $_.id -eq 'Registration' }).artifact
                $signed = Get-Content -LiteralPath $Registration -Raw | ConvertFrom-Json
                $registered = $signed.status -eq 'frozen' -and $signed.code_revision -eq $gitRevision
            }
        }
        $needsFreeze = if ($needsData) { $needsData } elseif (-not $registered) { 'needs operator-approved frozen registration for this Git revision' }
        $needsProtectedData = if ($needsData) { $needsData } else { $missingTransferIdentity }
        $needsProtectedFreeze = if ($needsFreeze) { $needsFreeze } else { $missingTransferIdentity }
        foreach ($name in @('scifact', 'nfcorpus', 'fiqa')) {
            $destination = Join-Path $run "B04/$name"
            $match = if ($registered) { $signed.primary.fixed } else { 'fixed64' }
            [void](Invoke-Stage -Id "B04-$name" -Name "BEIR retrieval $name" -Exe $py -Hardware $modelHardware `
                -Datasets $dataLabel -Missing $needsProtectedData -Estimate 7200 -Artifact (Join-Path $destination 'receipt.json') `
                -Arguments ($bench + @('beir', '--name', $name, '--dataset', (Join-Path $DatasetRoot "beir/$name.zip"),
                    '--matched', $match, '--out', $destination) + $transferIdentityArgs + $workerArgs))
        }
        $hotpotPath = Join-Path $run 'B05'
        $hotpotCount = if ($registered -and $signed.transfer_development.panels.HotpotQA) {
            @($signed.transfer_development.panels.HotpotQA.locked_ids).Count
        }
        $hotpotArgs = $bench + @('hotpot', '--dataset', (Join-Path $DatasetRoot 'hotpotqa/dev-distractor.json'),
            '--out', $hotpotPath, '--registration', $Registration, '--count', "$hotpotCount") + $transferIdentityArgs
        $hotpotExposure = Join-Path $DatasetRoot 'labels/hotpot-exposure.json'
        if (Test-Path -LiteralPath $hotpotExposure) { $hotpotArgs += @('--exposure', $hotpotExposure) }
        $hotpotMissing = if ($needsFreeze) { $needsFreeze } elseif ($missingTransferIdentity) { $missingTransferIdentity } `
            elseif (!$hotpotCount) { 'needs an authenticated frozen HotpotQA cohort' }
        [void](Invoke-Stage -Id 'B05' -Name 'HotpotQA evidence selection and cited answers' -Exe $py -Gpu $gpu `
            -Hardware $modelHardware -Datasets $dataLabel -Missing $hotpotMissing -Estimate 14400 `
            -Arguments ($hotpotArgs + $workerArgs) -Artifact (Join-Path $hotpotPath 'receipt.json'))
        $musiquePath = Join-Path $run 'B05-MuSiQue'
        $musiqueCount = if ($registered -and $signed.transfer_development.panels.'MuSiQue-Full') {
            @($signed.transfer_development.panels.'MuSiQue-Full'.locked_ids).Count
        } else { 100 }
        [void](Invoke-Stage -Id 'B05-MuSiQue' -Name 'MuSiQue-Full paired paragraph sufficiency' -Exe $py -Gpu $gpu `
            -Hardware $modelHardware -Datasets $dataLabel -Missing $needsProtectedData -Estimate 10800 `
            -Arguments ($bench + @('musique', '--dataset-root', $DatasetRoot, '--count', "$musiqueCount", '--out', $musiquePath) +
                $transferIdentityArgs + $workerArgs) `
            -Artifact (Join-Path $musiquePath 'receipt.json'))
    }
    if (-not $FixturesOnly) {
        $correctionPath = Join-Path $run 'B06'
        $correctionArgs = $bench + @('correction', '--prepared', $prepared, '--out', $correctionPath)
        $coverage = 'controlled proposals only; blinded natural proposals unavailable'
        if ($CorrectionImport -and $CorrectionImportSha256) {
            $correctionArgs += @('--natural', [IO.Path]::GetFullPath($CorrectionImport), '--natural-import-sha256', $CorrectionImportSha256)
            $coverage = ''
        }
        $missingCorrection = if ($needsData) { $needsData } elseif ([bool]$CorrectionImport -ne [bool]$CorrectionImportSha256) {
            'needs both the reviewed correction import and its trusted SHA-256'
        }
        $correctionId = 'B06'
        if ($PublicOnly) {
            $correctionId = 'B06-Controlled'
            $correctionArgs += @('--count', '128')
            $coverage = ''
        }
        $correctionOk = Invoke-Stage -Id $correctionId -Name 'Paired verifier harm and repair' -Exe $py -Gpu $gpu -Hardware $modelHardware `
            -Datasets $dataLabel -Missing $missingCorrection -Estimate 10800 -Partial $coverage `
            -Arguments ($correctionArgs + $workerArgs) -Artifact (Join-Path $correctionPath 'receipt.json')
        if ($PublicOnly -and $correctionOk) {
            $audit = 'import sys; from pathlib import Path; from prima_act.benchmarks.components import audit_controlled_correction; print(audit_controlled_correction(Path(sys.argv[1]), Path(sys.argv[2]), 128)["cases"])'
            [void](Invoke-Stage -Id 'Controlled-Audit' -Name 'Replay all controlled decisions' -Exe $py `
                -Arguments @('-c', $audit, $prepared, $correctionPath) -Estimate 90 `
                -Artifact (Join-Path $logs 'Controlled-Audit.stdout.log'))
        }
    }
    if (-not $FixturesOnly -and -not $PublicOnly) {
        $primaryPath = Join-Path $run 'B07'
        [void](Invoke-Stage -Id 'B07' -Name 'Primary WikiFactDiff paired replay' -Exe $py -Gpu $gpu -Hardware $modelHardware `
            -Datasets $dataLabel -Missing $needsProtectedFreeze -Estimate $primaryEstimate -Artifact (Join-Path $primaryPath 'receipt.json') `
            -Arguments ($bench + @('primary', '--registration', $Registration, '--prepared', $prepared, '--out', $primaryPath) +
                $wikiIdentityArgs + $workerArgs))
        foreach ($domain in @('Software', 'Legal')) {
            $destination = Join-Path $run "B08a-$domain"
            $folder = 'versionqa-' + $domain.ToLowerInvariant()
            $labels = Join-Path $DatasetRoot "labels/$folder.json"
            $schedule = Join-Path $DatasetRoot "schedules/$folder.json"
            $transfer = $bench + @('versionqa', '--dataset', (Join-Path $DatasetRoot $folder), '--count', '100',
                '--registration', $Registration, '--out', $destination, '--transfer-schedule', $schedule)
            if ($domain -eq 'Legal') { $transfer += '--legal' }
            if (Test-Path -LiteralPath $labels) { $transfer += @('--annotations', $labels) }
            $publishedVersionRag = Join-Path $DatasetRoot "labels/versionrag-$($domain.ToLowerInvariant()).json"
            if (Test-Path -LiteralPath $publishedVersionRag -PathType Leaf) {
                $transfer += @('--versionrag-results', $publishedVersionRag)
            }
            $missingTransfer = if ($needsFreeze) { $needsFreeze } elseif ($missingTransferIdentity) { $missingTransferIdentity } `
                elseif (!(Test-Path -LiteralPath $schedule -PathType Leaf)) { $schedule }
            [void](Invoke-Stage -Id "B08a-$domain" -Name "VersionQA $domain transfer" -Exe $py -Gpu $gpu -Hardware $modelHardware `
                -Datasets $dataLabel -Missing $missingTransfer -Estimate 14400 `
                -Arguments ($transfer + $transferIdentityArgs + $workerArgs) -Artifact (Join-Path $destination 'receipt.json'))
        }
        $history = Join-Path $run 'B08b'
        $historySchedule = Join-Path $DatasetRoot 'schedules/longmemeval.json'
        $historyArgs = $bench + @('history', '--dataset', (Join-Path $DatasetRoot 'longmemeval/s.json'),
            '--oracle', (Join-Path $DatasetRoot 'longmemeval/oracle.json'),
            '--registration', $Registration, '--out', $history, '--transfer-schedule', $historySchedule)
        $historyLabels = Join-Path $DatasetRoot 'labels/longmemeval.json'
        $historyExposure = Join-Path $DatasetRoot 'labels/longmemeval-exposure.json'
        $coverage = 'native history track only; independent turn and as-of labels unavailable'
        if (Test-Path -LiteralPath $historyLabels) { $historyArgs += @('--annotations', $historyLabels); $coverage = '' }
        if (Test-Path -LiteralPath $historyExposure) { $historyArgs += @('--exposure', $historyExposure) }
        $missingHistory = if ($needsFreeze) { $needsFreeze } elseif ($missingTransferIdentity) { $missingTransferIdentity } `
            elseif (!(Test-Path -LiteralPath $historySchedule -PathType Leaf)) { $historySchedule }
        [void](Invoke-Stage -Id 'B08b' -Name 'LongMemEval history transfer' -Exe $py -Gpu $gpu -Hardware $modelHardware `
            -Datasets $dataLabel -Missing $missingHistory -Estimate 10800 -Partial $coverage `
            -Arguments ($historyArgs + $transferIdentityArgs + $workerArgs) -Artifact (Join-Path $history 'receipt.json'))
        $secondary = [ordered]@{ B09 = 'Load and tail latency'; B10 = 'Factorial ablations'; B11 = 'Robustness and model portability' }
        foreach ($card in $secondary.Keys) {
            $destination = Join-Path $run $card
            $secondaryArgs = $bench + @('secondary', '--card', $card, '--prepared', $prepared,
                '--registration', $Registration, '--out', $destination)
            $coverage = ''
            if ($card -eq 'B11') {
                if ($AlternateModels) { $secondaryArgs += @('--alternate-models', [IO.Path]::GetFullPath($AlternateModels)) }
                else { $coverage = 'same-model controls only; a second frozen model manifest is needed for portability' }
            }
            [void](Invoke-Stage -Id $card -Name $secondary[$card] -Exe $py -Gpu $gpu -Hardware $modelHardware `
                -Datasets $dataLabel -Missing $needsProtectedFreeze -Estimate 36000 -Partial $coverage `
                -Arguments ($secondaryArgs + $wikiIdentityArgs + $workerArgs) -Artifact (Join-Path $destination 'receipt.json'))
        }
        $naturalPath = Join-Path $run 'B12'
        if ($hasNatural) {
            [void](Invoke-Stage -Id 'B12' -Name 'Natural edit trace replication' -Exe $py -Gpu $gpu -Hardware $modelHardware `
                -Datasets $dataLabel -Missing $needsFreeze -Estimate 14400 -Artifact (Join-Path $naturalPath 'receipt.json') `
                -Arguments ($bench + @('natural', '--public', $naturalPublic, '--truth', $naturalTruth,
                    '--natural-review-manifest-sha256', $NaturalReviewManifestSha256,
                    '--registration', $Registration, '--out', $naturalPath) + $workerArgs))
        } else {
            $b12Hardware = if ($modelHardware) { 'OK' } else { 'unavailable' }
            $b12Gpu = if ($gpu) { 'yes' } else { 'no' }
            Write-Host "B12 Natural edit trace replication | datasets needed | hardware $b12Hardware | GPU $b12Gpu | optional"
            Receipt 'B12' 'Natural edit trace replication' 'planned' 'needs an independent B12 review import and its trusted digest' @() 0 ''
        }
    }
    if ($PublicOnly -and $pilotOk -and $raceOk) {
        # Use the existing development panels. Keep them outside the protected study directories.
        $dev = Join-Path $run 'development'
        $preflight = Join-Path $run 'development-inputs.json'
        $review = Join-Path $run 'inputs/public-development-review.json'
        $reviewPin = '879028ed64b7b5c1779eb5f6497e3add1aba52da0001be79186836d2cd330556'
        $registrationPath = Join-Path $DatasetRoot 'registration.json'
        $state = [ordered]@{
            data = $DatasetRoot
            expanded_public = $true
            panels = Join-Path $run 'inputs/public-development-panels.json'
            development_approval = $review
            development_approval_sha256 = $reviewPin
            development_use_journal = Join-Path $run 'development-use'
            locked_public_campaign = Test-Path -LiteralPath $registrationPath
        }
        [IO.File]::WriteAllText($preflight, ($state | ConvertTo-Json))
        $devReady = Invoke-Stage -Id 'Development' -Name 'Partition exposed development examples' -Exe $py `
            -Arguments @('-m', 'prima_act.benchmarks.quick_panels', 'prepare', $prepared, $dev, '--development-v2', '--expanded-public') `
            -Estimate 300 -Artifact (Join-Path $dev 'expanded/manifest.json')

        function Invoke-DevelopmentPanel {
            param([string]$Card, [int]$Count, [int]$Seconds, [int]$Index = 0, [string]$Unit)
            $id = "Dev-$Card"
            if ($Unit) { $id += "-$Unit" }
            if ($Index) { $id += "-$Index" }
            $folder = Join-Path $run $id
            $population = if ($Card -in @('Calibration','B07','B09','B10','B11','Reuse')) { Join-Path $dev 'expanded' } else { $dev }
            $panelArgs = @('-m', 'prima_act.benchmarks.quick_work', $Card, '--out', $folder,
                '--worker-python', $WorkerPython, '--models', $models, '--device', $Device, '--library', $native,
                '--development', $population, '--preflight', $preflight, '--profile', 'development-v2', '--public-vm',
                '--model-check', (Join-Path $checkPath 'receipt.json'), '--pilot', (Join-Path $pilot 'pilot.json'),
                '--index', "$Index", '--count', "$Count", '--stage-seconds', "$Seconds")
            if ($Unit) { $panelArgs += @('--certificate-unit', $Unit) }
            if ($Card -eq 'B11' -and $AlternateModels) { $panelArgs += @('--alternate-models', $AlternateModels) }
            if ($Card -like 'B04-*') { $panelArgs += '--beir-live-all' }
            if ($Card -in @('B05','B08a-Software','B08a-Legal','B08b')) { $panelArgs += @('--development-approval-sha256', $reviewPin) }
            $ok = Invoke-Stage -Id $id -Name "Exploratory $Card $Unit" -Exe $py -Gpu $gpu -Hardware $modelHardware `
                -Arguments $panelArgs -Estimate $Seconds -Artifact (Join-Path $folder 'quick-receipt.json')
            if (-not $ok -and $Card -in @('B07','Reuse')) {
                $script:comparisonStopped = $true
                if ($Card -eq 'B07') {
                    Receipt ($id.Replace('Dev-B07','Dev-Reuse')) 'Matched reuse' 'deferred' 'insufficient time for another pair' @() 0 $null
                }
            }
            if ($ok -and $Card -in @('B07','Reuse')) {
                $measured = Get-Content -LiteralPath (Join-Path $folder 'delivery-counts.json') -Raw -Encoding UTF8 | ConvertFrom-Json
                Write-Host "$id deliveries $($measured.deliveries)/$($measured.offered)"
                if ($Index -eq 0) { $script:firstPairDeliveries += [int]$measured.deliveries }
            }
        }

        if ($devReady) {
            # Keep both main comparisons on the same groups. Estimate further
            # pairs using observed elapsed time instead of the GPU model name.
            $script:comparisonStopped = $false
            $script:firstPairDeliveries = 0
            $nextPair = 0
            $pairSeconds = 0
            $workStop = $WallSeconds - $archiveReserve - $reportReserve - 60
            $comparisonStop = $wholeRun.Elapsed.TotalSeconds + 0.60 * ($workStop - $wholeRun.Elapsed.TotalSeconds)
            while ($nextPair -lt 16 -and ($nextPair -eq 0 -or
                   $wholeRun.Elapsed.TotalSeconds + 1.25 * $pairSeconds -lt $comparisonStop)) {
                $begin = $wholeRun.Elapsed.TotalSeconds
                Invoke-DevelopmentPanel B07 64 43200 $nextPair
                if ($script:comparisonStopped) { break }
                Invoke-DevelopmentPanel Reuse 64 86400 $nextPair
                if ($script:comparisonStopped) { break }
                if ($nextPair -eq 0 -and $script:firstPairDeliveries -eq 0) {
                    Write-Host 'Zero deliveries in both comparisons. Retaining these results and stopping.'
                    $script:comparisonStopped = $true
                    break
                }
                $pairSeconds = [math]::Max($pairSeconds, ($wholeRun.Elapsed.TotalSeconds - $begin))
                $nextPair++
                Write-Host "Scored $($nextPair * 64) groups per comparison. Longest paired batch $([math]::Round($pairSeconds / 3600, 2)) h."
            }
            if ($script:comparisonStopped -and $nextPair -eq 0) {
                Write-Host 'Initial comparisons did not finish. Saving available evidence now.'
            } else {
                # Measure ablations, load and portability before transfer and repeat runs.
                foreach ($card in 'B10','B09','B11') { Invoke-DevelopmentPanel $card 128 86400 0 }
                Invoke-DevelopmentPanel Calibration 512 21600
                Invoke-DevelopmentPanel certificate-dev-v1 1 3000 -Unit core
                [void](Invoke-Stage -Id 'DevelopmentSources' -Name 'Acquire and verify public transfer datasets' -Exe $py `
                    -Arguments ($bench + @('datasets', '--root', $DatasetRoot)) -Estimate 1800 `
                    -Artifact (Join-Path $DatasetRoot 'datasets.json'))
                Invoke-DevelopmentPanel B04-scifact 300 43200
                Invoke-DevelopmentPanel B05-MuSiQue 100 43200
                Invoke-DevelopmentPanel B05 86 43200
                Invoke-DevelopmentPanel B08a-Software 14 86400 0
                Invoke-DevelopmentPanel B08a-Legal 5 86400 0
                Invoke-DevelopmentPanel B08b 1 86400
                Invoke-DevelopmentPanel B04-nfcorpus 323 43200
                Invoke-DevelopmentPanel B04-fiqa 648 86400
                foreach ($unit in 'gate','depth','admission','refresh','drift','policies','corpus') {
                    Invoke-DevelopmentPanel certificate-dev-v1 1 3000 -Unit $unit
                }
                foreach ($i in 1..2) {
                    foreach ($card in 'B09','B10','B11') { Invoke-DevelopmentPanel $card 128 86400 $i }
                    Invoke-DevelopmentPanel B08a-Software 14 86400 $i
                    Invoke-DevelopmentPanel B08a-Legal 5 86400 $i
                }
                Invoke-DevelopmentPanel B08a-Software 14 86400 3
                foreach ($i in 0..5) { Invoke-DevelopmentPanel certificate-dev-v1 3 2400 $i stress }
                while (-not $script:comparisonStopped -and $nextPair -lt 16 -and
                       $wholeRun.Elapsed.TotalSeconds + 1.25 * $pairSeconds -lt $workStop) {
                    $begin = $wholeRun.Elapsed.TotalSeconds
                    Invoke-DevelopmentPanel B07 64 43200 $nextPair
                    if ($script:comparisonStopped) { break }
                    Invoke-DevelopmentPanel Reuse 64 86400 $nextPair
                    if ($script:comparisonStopped) { break }
                    $pairSeconds = [math]::Max($pairSeconds, ($wholeRun.Elapsed.TotalSeconds - $begin))
                    $nextPair++
                }
                if ($script:comparisonStopped) { $nextPair++ }
                if ($nextPair -lt 16) {
                    foreach ($skipped in $nextPair..15) {
                        foreach ($card in 'B07','Reuse') {
                            Receipt "Dev-$card-$skipped" 'Additional matched groups' 'deferred' 'insufficient time for another pair' @() 0 $null
                        }
                    }
                }
            }
        }
    }
    $reportPath = Join-Path $run 'report'
    $reportArgs = $bench + @('report', '--run', $run, '--out', $reportPath)
    $reportEstimate = if ($PublicOnly) { 600 } else { 15 }
    if (Test-Path -LiteralPath (Join-Path $run 'B07/receipt.json') -PathType Leaf) {
        $reportArgs += @('--primary-inputs', $prepared)
        $reportEstimate = [math]::Max($reportEstimate, [math]::Ceiling($signed.expected.primary_demands / 10))
    }
    $reportMissing = $fixtureMissing
    $figureArtifacts = @($matrix.ToArray() | Where-Object {
        ($_.id -like 'B04-*' -or $_.id -in @('B05', 'B09')) -and $_.sha256
    })
    if (-not $reportMissing -and $figureArtifacts.Count) {
        $figureCheck = "import matplotlib; assert matplotlib.__version__ == '3.10.8'; from matplotlib import pyplot"
        if (-not (Test-Python $py $figureCheck)) {
            $installed = Invoke-Stage -Id 'ReportInstall' -Name 'Install pinned campaign figure environment' -Exe $py `
                -Arguments ($pipArgs + 'matplotlib==3.10.8') -Estimate 60
            if (-not $installed -or -not (Test-Python $py $figureCheck)) {
                $reportMissing = 'pinned campaign figure environment unavailable'
            }
        }
    }
    [void](Invoke-Stage -Id 'Report' -Name 'Regenerate campaign receipts and paper exhibits' -Exe $py `
        -Arguments $reportArgs -Missing $reportMissing -Estimate $reportEstimate -Artifact (Join-Path $reportPath 'summary.json'))
    Write-Host "Benchmark run recorded in $run"
    if ($PublicOnly) {
        $exportCode = Export-PublicRun
        if ($exportCode -ne 0) { exit $exportCode }
        if (Test-Path -LiteralPath "$run.limited.zip") {
            Write-Host "Time-limited benchmark saved. Check $run\completion.json for coverage."
        } else {
            Write-Host "Exploratory benchmark complete. Report: $reportPath\summary.json"
        }
        Write-Host "Save this run from the same terminal with .\tools\Save-VM-A.ps1 -RunId $runName"
        exit 0
    }
    if (@($matrix.ToArray() | Where-Object { $_.status -in @('blocked', 'failed', 'partial') }).Count -gt 0) { exit 1 }
} catch {
    if ($PublicOnly -and $py -and (Test-Path -LiteralPath $py) -and
        (Test-Path -LiteralPath (Join-Path $run 'matrix.json')) -and
        -not (Test-Path -LiteralPath (Join-Path $run 'completion.json'))) {
        $_.Exception.Message | Set-Content -LiteralPath (Join-Path $logs 'launcher-error.log') -Encoding UTF8
        [void](Export-PublicRun)
    }
    throw
} finally {
    $env:PYTHONPATH = $previousPythonPath
    $env:Path = $previousPath
    Pop-Location
}
