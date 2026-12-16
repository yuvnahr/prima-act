[CmdletBinding()]
param(
    [switch]$RunQuick,
    [switch]$PlanOnly,
    [ValidateRange(1, 18000)][int]$BudgetSeconds = 18000,
    [ValidateSet('auto', 'cuda', 'cpu')][string]$Device = 'auto',
    [switch]$Offline,
    [string]$QualificationSample,
    [string]$SampleSha256,
    [string]$RuntimeRoot,
    [string]$ReceiptPath,
    [switch]$ScopedDevelopment,
    [string]$DatasetRoot = 'datasets',
    [string]$OutputRoot = 'runs/quick-benchmarks',
    [string]$Prepared,
    [string]$InputKit,
    [string]$DevelopmentPanels,
    [string]$Wheelhouse,
    [string]$WorkerWheelhouse,
    [string]$CompilerBin,
    [string]$Python314,
    [string]$Python310,
    [string]$Library
)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
if ($ScopedDevelopment -and (-not $Prepared -or $RunQuick)) { throw 'Scoped development requires Prepared only.' }
if ($QualificationSample -or $SampleSha256) {
    if (-not $QualificationSample -or $SampleSha256 -cnotmatch '^[a-f0-9]{64}$' -or
        $Device -ne 'cuda' -or $RunQuick -or $Prepared -or $InputKit -or $DevelopmentPanels) {
        throw 'Qualification requires CUDA and a reviewed sample and digest only.'
    }
}
if (-not [Environment]::Is64BitProcess -or $PSVersionTable.PSVersion -lt [Version]'5.1') {
    throw 'Use 64-bit Windows PowerShell 5.1 or later.'
}
if ((-not $RunQuick -and ($PlanOnly -or $PSBoundParameters.ContainsKey('BudgetSeconds'))) -or
    ($PlanOnly -and -not $PSBoundParameters.ContainsKey('BudgetSeconds')) -or ($InputKit -and $Prepared)) {
    throw 'BudgetSeconds and PlanOnly require RunQuick. PlanOnly needs an explicit budget. Choose either InputKit or Prepared.'
}
. (Join-Path $root 'tools/quick_dispatch.ps1')

function Resolve-PrimaPath([string]$Value) {
    if ([IO.Path]::IsPathRooted($Value)) { return [IO.Path]::GetFullPath($Value) }
    [IO.Path]::GetFullPath((Join-Path $root $Value))
}

function Invoke-Required([string]$Executable, [string[]]$Arguments) {
    & $Executable @Arguments | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "$([IO.Path]::GetFileName($Executable)) exited $LASTEXITCODE. See the preceding output." }
}

function Test-PrimaPython([string]$Python, [string]$Minor, [string]$Lock, [string]$Torch) {
    if (-not $Python -or -not (Test-Path -LiteralPath $Python -PathType Leaf)) { return }
    $arguments = @((Join-Path $root 'tools/inspect_setup_python.py'), $Minor)
    if ($Lock) { $arguments += $Lock }
    if ($Torch) { $arguments += $Torch }
    $savedPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $result = & $Python -I @arguments 2>$null
        if ($LASTEXITCODE -eq 0) { $result | ConvertFrom-Json }
    } finally {
        $ErrorActionPreference = $savedPreference
    }
}

function Get-PrimaBasePython([string]$Minor, [string]$Explicit) {
    if ($Explicit) {
        $candidate = Resolve-PrimaPath $Explicit
        if (Test-PrimaPython $candidate $Minor) { return $candidate }
        throw "The supplied interpreter must be Windows x64 CPython 3.$Minor."
    }
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($launcher) {
        $savedPreference = $ErrorActionPreference
        try {
            $ErrorActionPreference = 'Continue'
            $candidate = & $launcher.Source "-3.$Minor" -I -c 'import sys; print(sys.executable)' 2>$null
            if ($LASTEXITCODE -eq 0 -and (Test-PrimaPython $candidate $Minor)) { return $candidate }
        } finally {
            $ErrorActionPreference = $savedPreference
        }
    }
    $installed = Join-Path $env:LOCALAPPDATA "Programs/Python/Python3$Minor/python.exe"
    if (Test-PrimaPython $installed $Minor) { return $installed }
    throw "Install Windows x64 CPython 3.$Minor, then rerun setup or supply -Python3$Minor. Use the Python.org installer with the launcher enabled."
}

function Get-PrimaEnvironment([string]$HomeName, [string]$Minor, [string]$Base, [string]$Lock,
                              [string]$Torch, [string]$Wheels) {
    $homePath = Join-Path $environmentRoot $HomeName
    $slot = 'controller'
    if ($Torch) { $slot = $Torch.Split('+')[1] }
    $candidates = @($homePath)
    $managed = @(Get-ChildItem -LiteralPath $cache -Directory -Filter "venv-$slot-*" | Sort-Object Name -Descending)
    $candidates += @($managed | ForEach-Object FullName)
    foreach ($directory in $candidates) {
        $python = Join-Path $directory 'Scripts/python.exe'
        if ($inventory = Test-PrimaPython $python $Minor $Lock $Torch) {
            Invoke-Required $python @('-m', 'pip', 'check')
            return $inventory
        }
    }
    if ($Offline -and (-not $Wheels -or -not (Test-Path -LiteralPath $Wheels -PathType Container))) {
        throw "Offline environment repair needs a wheelhouse for $HomeName. Supply -Wheelhouse and -WorkerWheelhouse as appropriate."
    }
    $basePython = Get-PrimaBasePython $Minor $Base
    if (Test-Path -LiteralPath $homePath) { $homePath = Join-Path $cache "venv-$slot-$stamp" }
    Invoke-Required $basePython @('-m', 'venv', $homePath)
    $python = Join-Path $homePath 'Scripts/python.exe'
    $pip = @('-m', 'pip', 'install', '--only-binary=:all:', '--retries', '2', '--timeout', '60')
    if ($Wheels) { $pip += @('--find-links', $Wheels) }
    if ($Offline) { $pip += '--no-index' }
    Invoke-Required $python ($pip + @('--no-deps', '-r', $Lock))
    if ($Torch) {
        $torchArgs = $pip + @('--no-deps', "torch==$Torch")
        if (-not $Offline) { $torchArgs += @('--index-url', "https://download.pytorch.org/whl/$slot") }
        Invoke-Required $python $torchArgs
    } else {
        Invoke-Required $python @('-m', 'pip', 'install', '--no-build-isolation', '--no-deps', '-e', $root)
    }
    Invoke-Required $python @('-m', 'pip', 'check')
    $inventory = Test-PrimaPython $python $Minor $Lock $Torch
    if (-not $inventory) { throw "The selected $HomeName environment did not pass the pinned import and device check." }
    return $inventory
}

$stamp = [DateTime]::UtcNow.ToString('yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0, 8)
$environmentRoot = if ($RuntimeRoot) { Resolve-PrimaPath $RuntimeRoot } else { $root }
$cache = Join-Path $environmentRoot 'runs/bootstrap'
$setupDir = Join-Path $cache $stamp
New-Item -ItemType Directory -Path $setupDir -Force | Out-Null
$watch = [Diagnostics.Stopwatch]::StartNew()
$saved = @{ Path = $env:Path; PYTHONPATH = $env:PYTHONPATH; PYTHONNOUSERSITE = $env:PYTHONNOUSERSITE
            PIP_DISABLE_PIP_VERSION_CHECK = $env:PIP_DISABLE_PIP_VERSION_CHECK }
$receipt = [ordered]@{ schema = 1; status = 'in_progress'; requested_device = $Device; offline = [bool]$Offline }
$exitCode = 1
$runPath = $null
try {
    $env:PYTHONPATH = $null
    $env:PYTHONNOUSERSITE = '1'
    $env:PIP_DISABLE_PIP_VERSION_CHECK = '1'
    $git = (Get-Command git.exe -ErrorAction Stop).Source
    $check = & $git -C $root rev-parse --is-shallow-repository
    if ($LASTEXITCODE) { throw 'Use a full Git clone. A source ZIP is insufficient for B00 verification.' }
    if ($check -eq 'true') {
        if ($Offline) { throw 'Offline setup requires a full clone. Online, run git fetch --unshallow from the authorized origin.' }
        Invoke-Required $git @('-C', $root, 'fetch', '--unshallow')
    }
    & $git -C $root cat-file -e 'b5ec46dc6809afebf80146a57592350099a1f377^{commit}'
    if ($LASTEXITCODE) { throw 'The historical fixture object is missing. Fetch the full main history from the authorized remote, or obtain a full Git bundle from the owner.' }
    $receipt.revision = & $git -C $root rev-parse HEAD
    if ($LASTEXITCODE) { throw 'Cannot resolve source revision.' }
    $receipt.tree = & $git -C $root rev-parse 'HEAD^{tree}'
    if ($LASTEXITCODE) { throw 'Cannot resolve source tree.' }
    $receipt.dirty = [bool](& $git -C $root status --porcelain=v1)
    if ($LASTEXITCODE) { throw 'Cannot check source status.' }
    $data = Resolve-PrimaPath $DatasetRoot
    $disk = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($data))
    $minimum = if (Test-Path -LiteralPath (Join-Path $data 'models/reader/config.json')) { 4GB } else { 18GB }
    $receipt.free_bytes = $disk.AvailableFreeSpace
    $receipt.estimated_required_bytes = $minimum
    if ($disk.AvailableFreeSpace -lt $minimum) { throw "Need $($minimum / 1GB) GiB free on the asset volume." }

    if ($CompilerBin) {
        $compiler = Join-Path (Resolve-PrimaPath $CompilerBin) 'g++.exe'
    } elseif (Test-Path -LiteralPath 'C:\msys64\ucrt64\bin\g++.exe') {
        $compiler = 'C:\msys64\ucrt64\bin\g++.exe'
    } else {
        $compiler = (Get-Command g++.exe -ErrorAction SilentlyContinue).Source
    }
    if (-not $compiler -or -not (Test-Path -LiteralPath $compiler -PathType Leaf)) {
        throw 'Install MSYS2 UCRT64 and run pacman -S --needed mingw-w64-ucrt-x86_64-gcc, or pass -CompilerBin.'
    }
    $compilerPath = Split-Path $compiler
    $env:Path = "$compilerPath;$(Split-Path $git);$($saved.Path)"
    $receipt.compiler = & $compiler -dumpfullversion
    if ($LASTEXITCODE -or [Version]$receipt.compiler -lt [Version]'15.2') { throw 'Use MinGW-w64 GCC 15.2 or later.' }
    foreach ($runtime in @('libgcc_s_seh-1.dll', 'libstdc++-6.dll', 'libwinpthread-1.dll')) {
        if (-not (Test-Path -LiteralPath (Join-Path $compilerPath $runtime))) { throw "MinGW runtime $runtime is missing. Reinstall the UCRT64 GCC package." }
    }
    if ($Wheelhouse) { $Wheelhouse = Resolve-PrimaPath $Wheelhouse }
    if ($WorkerWheelhouse) { $WorkerWheelhouse = Resolve-PrimaPath $WorkerWheelhouse }
    if (-not $Wheelhouse) {
        $Wheelhouse = Join-Path $cache 'wheelhouse'
        $oldWheels = Join-Path $root 'runs/followup-wheelhouse'
        if ($Offline -and (Test-Path -LiteralPath $oldWheels -PathType Container) -and
            -not (Test-Path -LiteralPath $Wheelhouse -PathType Container)) { $Wheelhouse = $oldWheels }
    }
    $controllerLock = Join-Path $root 'tools/requirements-windows-controller.txt'
    $workerLock = Join-Path $root 'tools/requirements-windows-worker.txt'
    $receipt.controller = Get-PrimaEnvironment '.venv' '14' $Python314 $controllerLock '' $Wheelhouse
    $controller = $receipt.controller.executable
    $scripts = Split-Path $controller
    $env:Path = "$scripts;$env:Path"
    $env:PYTHONPATH = Join-Path $root 'src'
    $effective = & $controller -B -m prima_act.benchmarks.bootstrap_data device $Device
    if ($LASTEXITCODE -or $effective -notin @('cuda', 'cpu')) { throw 'Requested benchmark device is unavailable.' }
    $receipt.effective_device = $effective
    $torch = if ($effective -eq 'cuda') { '2.9.1+cu126' } else { '2.9.1+cpu' }
    $receipt.worker = Get-PrimaEnvironment '.model-venv' '10' $Python310 $workerLock $torch $WorkerWheelhouse
    $worker = $receipt.worker.executable
    if ($effective -eq 'cuda') {
        & $worker -I -c 'import torch; raise SystemExit(not torch.cuda.is_available())'
        if ($LASTEXITCODE) { throw 'The pinned Torch worker cannot access CUDA. Check the NVIDIA driver and CUDA_VISIBLE_DEVICES.' }
    }

    if (-not $Offline) {
        Invoke-Required $controller @('-m', 'pip', 'download', '--only-binary=:all:', '--retries', '2',
            '--dest', $Wheelhouse, '-r', $controllerLock)
    }
    Invoke-Required $controller @((Join-Path $root 'tools/verify_wheelhouse.py'), $Wheelhouse, $controllerLock)
    $receipt.wheelhouse = $Wheelhouse

    if ($Library) {
        $Library = Resolve-PrimaPath $Library
    } else {
        $build = Join-Path $cache ('native-' + (Get-FileHash -LiteralPath $compiler).Hash.Substring(0, 12))
        $cmake = Join-Path $scripts 'cmake.exe'
        Invoke-Required $cmake @('-S', (Join-Path $root 'native'), '-B', $build, '-G', 'Ninja',
            '-DCMAKE_BUILD_TYPE=Release', "-DCMAKE_CXX_COMPILER=$compiler", "-DPython3_EXECUTABLE=$controller")
        Invoke-Required $cmake @('--build', $build, '--parallel', '2')
        $Library = Join-Path $build 'libprima_act_native.dll'
    }
    Invoke-Required $controller @('-B', '-c',
        'import sys; from prima_act.native import Native; assert Native(sys.argv[1]).lib.prima_confirm_lazy_v2', $Library)
    $receipt.native_library = $Library
    if (-not $QualificationSample -and -not $InputKit -and -not $Prepared -and (Test-Path -LiteralPath (Join-Path $root 'bootstrap-inputs/manifest.json'))) {
        $InputKit = 'bootstrap-inputs'
    }
    $ready = @('-B', '-m', 'prima_act.benchmarks.bootstrap_data', 'ready', '--data', $data, '--device', $effective,
        '--out', $setupDir, '--controller', $controller, '--worker', $worker, '--library', $Library,
        '--readiness-cache', (Join-Path $cache 'verified-callback.json'))
    if ($Prepared) { $ready += @('--prepared', (Resolve-PrimaPath $Prepared)) }
    if ($ScopedDevelopment) { $ready += '--scoped-development' }
    if ($InputKit) { $ready += @('--kit', (Resolve-PrimaPath $InputKit)) }
    if ($DevelopmentPanels) { $ready += @('--panels', (Resolve-PrimaPath $DevelopmentPanels)) }
    if ($Offline) { $ready += '--offline' }
    if ($QualificationSample) {
        $ready += @('--qualification-sample', (Resolve-PrimaPath $QualificationSample), '--sample-sha256', $SampleSha256)
    }
    Invoke-Required $controller $ready
    $inputs = Get-Content -LiteralPath (Join-Path $setupDir 'inputs.json') -Raw | ConvertFrom-Json
    $receipt.inputs = $inputs
    $receipt.status = 'ready'
    if ($QualificationSample) { $receipt.status = 'qualification-only' }
    $receipt.setup_seconds = $watch.Elapsed.TotalSeconds
    Write-Host ("Prepared {0} on {1} in {2:F1} seconds. Readiness evidence {3}" -f $inputs.prepared, $effective, $watch.Elapsed.TotalSeconds, $setupDir)
    $exitCode = 0
    if ($RunQuick) {
        $output = Resolve-PrimaPath $OutputRoot
        $runPath = Join-Path $output $stamp
        $paths = @{ RunId = $stamp; DatasetRoot = $data; OutputRoot = $output; Device = $effective; Prepared = $inputs.prepared
                    ControllerPython = $controller; WorkerPython = $worker; Wheelhouse = $Wheelhouse; Library = $Library }
        if ($inputs.panels) { $paths.DevelopmentPanels = $inputs.panels }
        $quickLauncherPath = Join-Path $root 'Run-QuickBenchmarks.ps1'
        $exporter = Join-Path $root 'Publish-QuickResults.ps1'
        Write-Host "Resolved development-v2 with certificates, device $effective, budget $BudgetSeconds seconds."
        $exitCode = 1
        try {
            $exitCode = Invoke-PrimaQuickDispatch -Paths $paths -BudgetSeconds $BudgetSeconds -PlanOnly:$PlanOnly -Launcher {
                param($forward)
                & $quickLauncherPath @forward | Out-Host
                $LASTEXITCODE
            }
        } finally {
            $resultArgs = if ($output -eq (Resolve-PrimaPath 'runs/quick-benchmarks')) {
                "-RunId $stamp"
            } else { "-RunPath '$($runPath.Replace("'","''"))'" }
            Write-Host "Quick benchmark evidence $runPath"
            if (Test-Path -LiteralPath (Join-Path $runPath 'summary.json')) {
                & $exporter -RunPath $runPath -ControllerPython $controller -SetupSeconds $receipt.setup_seconds
                if ($LASTEXITCODE -ne 0) {
                    Write-Host 'Local export pending.'
                    if ($exitCode -eq 0) { $exitCode = 1 }
                }
            } else { Write-Host 'Local export pending. A durable run summary has not been written.' }
            Write-Host ".\Publish-QuickResults.ps1 $resultArgs"
            Write-Host ".\Publish-QuickResults.ps1 $resultArgs -Push"
        }
    }
} catch {
    $receipt.failure = $_.Exception.Message
    if ($receipt.status -ne 'ready') { $receipt.status = 'blocked' }
    Write-Host $_.Exception.Message
    $exitCode = 1
} finally {
    foreach ($key in $saved.Keys) { [Environment]::SetEnvironmentVariable($key, $saved[$key], 'Process') }
    if (-not $receipt.Contains('setup_seconds')) { $receipt.setup_seconds = $watch.Elapsed.TotalSeconds }
    $receipt.quick_path = $runPath
    $receipt.exit_code = $exitCode
    [IO.File]::WriteAllText((Join-Path $setupDir 'readiness.json'), ($receipt | ConvertTo-Json -Depth 14),
        [Text.UTF8Encoding]::new($false))
    Write-Host "Readiness report $setupDir\readiness.json"
    if ($ReceiptPath) { [IO.File]::Copy((Join-Path $setupDir 'readiness.json'), $ReceiptPath, $false) }
}
exit $exitCode
