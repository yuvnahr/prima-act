# Machine A | One Google Cloud VM

**Exploratory paper results only.** Runs the fixture checks, development pilot, release race tests and controlled corrections. Protected final measurements and reviewed cases are deferred.

## 0. Open Windows PowerShell 5.1 x64 as Administrator | 30 sec

Windows Server 2022, NVIDIA L4, 8 vCPUs, 32 GiB RAM, persistent C: drive. Stay in the same window. Stop on errors.

## 1. Install tools, clone once and set up CUDA | 30-120 min

~~~powershell
# 1 sec
Set-ExecutionPolicy -Scope Process RemoteSigned -Force
# 5-15 sec
curl.exe -fL https://raw.githubusercontent.com/yuvnahr/prima-act/main/tools/Install-VM-A.ps1 -o C:\Install-VM-A.ps1
# 30-120 min
C:\Install-VM-A.ps1
~~~

Only if the installer requests a restart, run this, reconnect and repeat step 1.

~~~powershell
# 2-5 min
Restart-Computer
~~~

Setup reports go to `C:\prima-act\runs\bootstrap\<run-id>\readiness.json` and `inputs.json`.

## 2. Start the public benchmark | Roughly 6-8 hours after setup

~~~powershell
.\Run-Benchmarks.ps1 -Device cuda -PublicOnly
~~~

Disconnect RDP without signing out. Leave the VM running. The estimate uses the script's stage times and may increase after the GPU probe.

## 3. Wait for `Exploratory benchmark complete`

| Output | Path |
| --- | --- |
| Stage status and times | `C:\prima-act\runs\benchmarks\<run-id>\matrix.json` |
| VM hardware | `C:\prima-act\runs\benchmarks\<run-id>\hardware.json` |
| Stage logs | `C:\prima-act\runs\benchmarks\<run-id>\logs\` |
| Pilot and primary forecast after the model probe | `C:\prima-act\runs\benchmarks\<run-id>\forecast.json` |
| Pilot results | `C:\prima-act\runs\benchmarks\<run-id>\B02\pilot.json` |
| Controlled corrections | `C:\prima-act\runs\benchmarks\<run-id>\B06\receipt.json` |
| Tables | `C:\prima-act\runs\benchmarks\<run-id>\report\exhibits\` |
| Report summary | `C:\prima-act\runs\benchmarks\<run-id>\report\summary.json` |
