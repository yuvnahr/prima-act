# Machine A | One Google Cloud VM

**Exploratory paper results only.** Includes paired comparisons, retrieval, QA, calibration, corrections, load, ablation, robustness and certificate tests. Independent sign-off, protected final measurements, LongMemEval and reviewed natural edits remain deferred.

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

## 2. Start the expanded benchmark | Allow about 3-4 days after setup

~~~powershell
.\Run-Benchmarks.ps1 -Device cuda -PublicOnly
~~~

Disconnect RDP without signing out. Leave the VM running. This estimate uses the script's stage budgets. Actual L4 runtime is unmeasured.

## 3. Wait for `Exploratory benchmark complete`

| Output | Path |
| --- | --- |
| Stage status and times | `C:\prima-act\runs\benchmarks\<run-id>\matrix.json` |
| VM hardware | `C:\prima-act\runs\benchmarks\<run-id>\hardware.json` |
| Stage logs | `C:\prima-act\runs\benchmarks\<run-id>\logs\` |
| Pilot forecast after the model probe | `C:\prima-act\runs\benchmarks\<run-id>\forecast.json` |
| Dataset inventory | `C:\prima-act\datasets\datasets.json` |
| Pilot results | `C:\prima-act\runs\benchmarks\<run-id>\B02\pilot.json` |
| Controlled corrections | `C:\prima-act\runs\benchmarks\<run-id>\B06\receipt.json` |
| Development results | `C:\prima-act\runs\benchmarks\<run-id>\Dev-<stage>\quick-receipt.json` |
| Stage results table | `C:\prima-act\runs\benchmarks\<run-id>\report\exhibits\development_panels.csv` |
| Per-arm results table | `C:\prima-act\runs\benchmarks\<run-id>\report\exhibits\development_cells.csv` |
| Report summary | `C:\prima-act\runs\benchmarks\<run-id>\report\summary.json` |
