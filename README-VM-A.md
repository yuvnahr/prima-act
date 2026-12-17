# Machine A | One Google Cloud VM

**Full final run blocked. Do not rent a VM for it yet.** The clone can set up the public data and launch the sequential suite. Calibration will block without the exposure registry and use journal. Final scoring also needs the study attestation, registration, schedules and reviewed labels. The correction and optional natural-edit runs need reviewed imports and their hashes.

**Estimated compute time** is 94.5 hours for the core suite or 98.5 hours (4 days 2.5 hours) with natural edits, plus setup and downloads. These are the script's estimates. No full L4 time has been measured.

## 0. Open Windows PowerShell 5.1 x64 as Administrator | 30 sec

Windows Server 2022, one NVIDIA L4, 8 vCPUs, 32 GiB RAM. Use a persistent C: drive. Run each box in order in the same session. Stop on any error.

## 1. Check the GPU | 5 sec

~~~powershell
nvidia-smi.exe
~~~

If the L4 and CUDA 12.6 or newer appear, skip to step 2. Otherwise run the following, reconnect and repeat step 1.

~~~powershell
# 5-20 sec
curl.exe -fL --retry 3 https://raw.githubusercontent.com/GoogleCloudPlatform/compute-gpu-installation/main/windows/install_gpu_driver.ps1 -o C:\install_gpu_driver.ps1
# 5-15 min
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File C:\install_gpu_driver.ps1
# 2-5 min
Restart-Computer
~~~

## 2. Install Git, Python 3.10 and Python 3.14

~~~powershell
# 1 sec each
Set-Location C:\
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
~~~

~~~powershell
# 1-3 min
Install-PrimaTool 'https://github.com/git-for-windows/git/releases/download/v2.56.1.windows.2/Git-2.56.1.2-64-bit.exe' '/VERYSILENT /NORESTART /SP-' '4666c08263a3d9e2b2631cc27a4b4b4fac67ce9815470b8fe10219dc09bd8b1f'
# 1-3 min
Install-PrimaTool 'https://www.python.org/ftp/python/3.10.11/python-3.10.11-amd64.exe' '/quiet InstallAllUsers=1 Include_launcher=0 Include_test=0'
# 1-3 min
Install-PrimaTool 'https://www.python.org/ftp/python/3.14.8/python-3.14.8-amd64.exe' '/quiet InstallAllUsers=1 Include_launcher=1 InstallLauncherAllUsers=1 Include_test=0'
~~~

## 3. Install MSYS2, GCC and G++

~~~powershell
# 1 sec
$msys = 'https://github.com/msys2/msys2-installer/releases/download/2026-11-20/msys2-x86_64-20261120.exe'
# 2-5 min
Install-PrimaTool $msys 'in --confirm-command --accept-messages --root C:/msys64' '8b715fa9e2a667f5c21b34a02d75185eead325370b9a7e5851cf56ae09160370'
~~~

~~~powershell
# 1-5 min each
C:\msys64\usr\bin\bash.exe -lc 'pacman -Syu --noconfirm'
C:\msys64\usr\bin\bash.exe -lc 'pacman -Syu --noconfirm'
# 2-6 min
C:\msys64\usr\bin\bash.exe -lc 'pacman -S --needed --noconfirm mingw-w64-ucrt-x86_64-gcc'
~~~

## 4. Check tools

~~~powershell
# 1 sec each
Set-ExecutionPolicy -Scope Process RemoteSigned -Force
$env:Path = "C:\msys64\ucrt64\bin;C:\Program Files\Git\cmd;$env:Path"
# About 1 sec each
git.exe --version
py.exe -3.14 -V
py.exe -3.10 -V
gcc.exe -dumpfullversion
g++.exe -dumpfullversion
~~~

## 5. Clone once

~~~powershell
# 1-5 min
git clone https://github.com/yuvnahr/prima-act.git C:\prima-act
# 1 sec
Set-Location C:\prima-act
~~~

## 6. Install dependencies, build native code and download models | 20-90 min

~~~powershell
.\setup.ps1 -Device cuda
~~~

- `C:\prima-act\runs\bootstrap\<run-id>\readiness.json`
- `C:\prima-act\runs\bootstrap\<run-id>\inputs.json`

## 7. Start the sequential suite | About 4 days if all inputs are available

**This command alone will produce an incomplete run with the current inputs.**

~~~powershell
.\Run-Benchmarks.ps1 -Device cuda
~~~

Disconnect RDP. Keep the VM running and the Windows session signed in. The runner writes the report automatically.

## 8. Check completion in the same window | 1 sec each

~~~powershell
$LASTEXITCODE
$run = Get-ChildItem C:\prima-act\runs\benchmarks -Directory | Sort-Object Name -Descending | Select-Object -First 1
Get-Content "$run\matrix.json" -Raw | ConvertFrom-Json | Format-Table id,status,reason -Wrap
~~~

Require exit code 0 and every requested stage complete. A report can exist after a failed run.

| Output | Path |
| --- | --- |
| Stage status and times | `C:\prima-act\runs\benchmarks\<run-id>\matrix.json` |
| VM hardware | `C:\prima-act\runs\benchmarks\<run-id>\hardware.json` |
| Stage logs | `C:\prima-act\runs\benchmarks\<run-id>\logs\` |
| Pilot and primary forecast after the model probe | `C:\prima-act\runs\benchmarks\<run-id>\forecast.json` |
| Dataset inventory | `C:\prima-act\datasets\datasets.json` |
| Report summary | `C:\prima-act\runs\benchmarks\<run-id>\report\summary.json` |
