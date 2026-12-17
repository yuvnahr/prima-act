#Requires -Version 5.1
#Requires -RunAsAdministrator
# Run in Windows PowerShell on a fresh Windows Server VM.
$ErrorActionPreference = 'Stop'
if (-not [Environment]::Is64BitProcess -or $PSVersionTable.PSEdition -ne 'Desktop') {
    throw 'Open Windows PowerShell 5.1 x64 as Administrator.'
}
$env:Path = "C:\msys64\ucrt64\bin;C:\Program Files\Git\cmd;$env:Path"
if (-not (Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue)) {
    curl.exe -fL --retry 3 https://raw.githubusercontent.com/GoogleCloudPlatform/compute-gpu-installation/main/windows/install_gpu_driver.ps1 -o C:\install_gpu_driver.ps1
    if ($LASTEXITCODE) { throw 'GPU driver download failed' }
    powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File C:\install_gpu_driver.ps1
    if ($LASTEXITCODE) { throw 'GPU driver setup failed' }
    Write-Host 'Run Restart-Computer, reconnect and repeat setup.'
    return
}
nvidia-smi.exe
if ($LASTEXITCODE) { throw 'NVIDIA driver check failed' }

function Install-PrimaTool($Url, $Options, $Hash) {
    $file = Join-Path $env:TEMP ($Url.Split('/')[-1])
    curl.exe -fL --retry 3 $Url -o $file
    if ($LASTEXITCODE) { throw "Download failed for $file" }
    if ($Hash) {
        if ((Get-FileHash -LiteralPath $file).Hash -ne $Hash) { throw "SHA-256 mismatch for $file" }
    } else {
        $sig = Get-AuthenticodeSignature -LiteralPath $file
        if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch 'CN=Python Software Foundation') { throw 'Python signature failed' }
    }
    $p = Start-Process -FilePath $file -ArgumentList $Options -WindowStyle Hidden -PassThru -Wait
    if ($p.ExitCode) { throw "$file exited $($p.ExitCode)" }
}

if (-not (Get-Command git.exe -ErrorAction SilentlyContinue)) {
    Install-PrimaTool 'https://github.com/git-for-windows/git/releases/download/v2.56.1.windows.2/Git-2.56.1.2-64-bit.exe' '/VERYSILENT /NORESTART /SP-' '4666c08263a3d9e2b2631cc27a4b4b4fac67ce9815470b8fe10219dc09bd8b1f'
}
if (-not (Test-Path 'C:\prima-act')) {
    git.exe clone https://github.com/yuvnahr/prima-act.git C:\prima-act
    if ($LASTEXITCODE) { throw 'Clone failed' }
} else {
    if ((git.exe -C C:\prima-act remote get-url origin) -ne 'https://github.com/yuvnahr/prima-act.git' -or
        (git.exe -C C:\prima-act branch --show-current) -ne 'main' -or
        (git.exe -C C:\prima-act status --porcelain)) { throw 'Expected a clean prima-act main checkout.' }
    git.exe -C C:\prima-act pull --ff-only origin main
    if ($LASTEXITCODE) { throw 'Could not update the VM checkout.' }
}
Set-Location C:\prima-act
[Environment]::CurrentDirectory = $PWD.Path
if ((git.exe remote get-url origin) -ne 'https://github.com/yuvnahr/prima-act.git') {
    throw 'C:\prima-act must be a clone of yuvnahr/prima-act.'
}

if (-not (Test-Path 'C:\Program Files\Python310\python.exe')) {
    Install-PrimaTool 'https://www.python.org/ftp/python/3.10.11/python-3.10.11-amd64.exe' '/quiet InstallAllUsers=1 Include_launcher=0 Include_test=0'
}
if (-not (Test-Path 'C:\Program Files\Python314\python.exe')) {
    Install-PrimaTool 'https://www.python.org/ftp/python/3.14.8/python-3.14.8-amd64.exe' '/quiet InstallAllUsers=1 Include_launcher=1 InstallLauncherAllUsers=1 Include_test=0'
}
if (-not (Test-Path 'C:\msys64\usr\bin\bash.exe')) {
    $msys = 'https://github.com/msys2/msys2-installer/releases/download/2026-11-20/msys2-x86_64-20261120.exe'
    Install-PrimaTool $msys 'in --confirm-command --accept-messages --root C:/msys64' '8b715fa9e2a667f5c21b34a02d75185eead325370b9a7e5851cf56ae09160370'
}
if (-not (Test-Path 'C:\msys64\ucrt64\bin\g++.exe')) {
    # A core update can close the first shell.
    C:\msys64\usr\bin\bash.exe -lc 'pacman -Syu --noconfirm'
    C:\msys64\usr\bin\bash.exe -lc 'pacman -Syu --noconfirm'
    if ($LASTEXITCODE) { throw 'MSYS2 update failed' }
    C:\msys64\usr\bin\bash.exe -lc 'pacman -S --needed --noconfirm mingw-w64-ucrt-x86_64-gcc'
    if ($LASTEXITCODE) { throw 'GCC installation failed' }
}
$started = [DateTime]::UtcNow
.\setup.ps1 -Device cuda -Python314 'C:\Program Files\Python314\python.exe' -Python310 'C:\Program Files\Python310\python.exe'
if ($LASTEXITCODE) { throw 'Setup failed. Check the readiness report.' }
$receipt = Get-ChildItem .\runs\bootstrap\*\readiness.json -File |
    Where-Object { $_.LastWriteTimeUtc -ge $started } |
    Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1
if (-not $receipt -or (Get-Content $receipt.FullName -Raw | ConvertFrom-Json).status -ne 'ready') {
    throw 'Missing successful setup report.'
}
$env:PRIMA_VM_A_SETUP = $receipt.Directory.Name
$savedPythonPath = $env:PYTHONPATH
try {
    $env:PYTHONPATH = "$PWD\src"
    .\.venv\Scripts\python.exe -B -m prima_act.benchmarks datasets --root "$PWD\datasets"
    if ($LASTEXITCODE) { throw 'Dataset verification failed. Repeat step 1 to retry.' }
    .\.venv\Scripts\python.exe -B -m prima_act.benchmarks models --root "$PWD\datasets\models" --device cuda --alternate
    if ($LASTEXITCODE) { throw 'Alternate model verification failed. Repeat step 1 to retry.' }
} finally {
    $env:PYTHONPATH = $savedPythonPath
}
Write-Host 'Machine A setup complete.'
