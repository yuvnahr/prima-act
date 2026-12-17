# Machine A | One Google Cloud VM

**16 of 17 core categories across the suite (94%).** Exploratory development data. LongMemEval, independently reviewed natural cases and protected final scoring are excluded.

## 0. Open Windows PowerShell 5.1 x64 as Administrator | 30 seconds

Windows Server 2022, [g2-standard-8](https://docs.cloud.google.com/compute/docs/gpus/) with one L4. Use a non-Spot VM with internet access and a persistent C: drive. Allow 200 GB free for downloads, traces and ZIP space as a planning margin. Use one PowerShell window. Stop on errors.

## 1. Install tools and clone once | About 30–120 minutes

~~~powershell
# 1 second
Set-ExecutionPolicy -Scope Process RemoteSigned -Force
# 5–30 seconds
curl.exe -fL --retry 3 https://raw.githubusercontent.com/yuvnahr/prima-act/main/tools/Install-VM-A.ps1 -o C:\Install-VM-A.ps1
# 30–120 minutes including Git, Python, GCC/G++, models and CUDA checks
C:\Install-VM-A.ps1
~~~

Only if the [GPU driver installer](https://docs.cloud.google.com/compute/docs/gpus/install-drivers-gpu) requests a restart, run this, reconnect and repeat step 1.

~~~powershell
# 2–5 minutes
Restart-Computer
~~~

Wait for `Machine A setup complete.` Setup reports are in `C:\prima-act\runs\bootstrap\<setup-id>\readiness.json` and `inputs.json`.

## 2. Run all 16 categories and create the ZIP | Plan for 3–4 days plus archiving

~~~powershell
.\Run-Benchmarks.ps1 -Device cuda -PublicOnly
~~~

Disconnect RDP without signing out. Leave the VM and PowerShell running. Runtime is an estimate from the stage budgets. Allow 5–60 minutes for automatic packaging and verification, depending on output size.

## 3. Save the results

Wait for **`Exploratory benchmark complete`**. Copy the ZIP and checksum off the VM before deleting it. Keep them private. A file ending in `.incomplete.zip` is diagnostic only.

- `C:\prima-act\runs\benchmarks\<run-id>.zip`
- `C:\prima-act\runs\benchmarks\<run-id>.zip.sha256`

All paths below are relative to `C:\prima-act\runs\benchmarks\<run-id>\` or the same folder inside the ZIP.

| Output | Path |
| --- | --- |
| Completion and scope | `completion.json` |
| Summary | `report\summary.json` |
| Stage results | `report\exhibits\development_panels.csv` |
| Per-arm results | `report\exhibits\development_cells.csv` |
| Commands, status and times | `matrix.json`, `report\exhibits\stages.csv` |
| Pilot results and estimate | `B02\pilot.json`, `forecast.json` |
| Controlled corrections | `B06\receipt.json` |
| Development results | `Dev-<stage>\quick-receipt.json` |
| Dataset inventory | `inputs\DevelopmentSources\datasets.json` |
| Hardware and logs | `hardware.json`, `logs\` |
| Setup, input records and usage | `setup\`, `inputs\`, `development-use\` |
