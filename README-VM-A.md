# Machine A | One Google Cloud VM

**Full final run blocked.** The study registration, attestation, exposure history, use journal, schedules and reviewed labels are missing. The current run will be incomplete. Do not rent a VM for final results yet.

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

## 2. Launch the sequential suite | About 4 days with all inputs

~~~powershell
.\Run-Benchmarks.ps1 -Device cuda
~~~

Estimates are 94.5 hours for the core suite or 98.5 hours with natural edits, plus downloads. No measured L4 time yet. Disconnect RDP without signing out. Leave the VM running.

## 3. Check the saved results | 1 sec per command

~~~powershell
$LASTEXITCODE
$run = Get-ChildItem .\runs\benchmarks -Directory | Sort-Object Name -Descending | Select-Object -First 1
Get-Content "$run\matrix.json" -Raw | ConvertFrom-Json | Format-Table id,status,reason -Wrap
~~~

Require exit code 0 and every requested stage complete. A report alone does not prove success.

| Output | Path |
| --- | --- |
| Stage status and times | `C:\prima-act\runs\benchmarks\<run-id>\matrix.json` |
| VM hardware | `C:\prima-act\runs\benchmarks\<run-id>\hardware.json` |
| Stage logs | `C:\prima-act\runs\benchmarks\<run-id>\logs\` |
| Pilot and primary forecast after the model probe | `C:\prima-act\runs\benchmarks\<run-id>\forecast.json` |
| Dataset inventory | `C:\prima-act\datasets\datasets.json` |
| Report summary | `C:\prima-act\runs\benchmarks\<run-id>\report\summary.json` |
