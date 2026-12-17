# Machine A | One Google Cloud VM

**Five-day maximum from launch.** Exploratory public data. Up to 17 categories and nine reuse policies. No independent natural-case review or protected final scoring.

## 0. Open Windows PowerShell 5.1 x64 as Administrator | 30 seconds

Windows Server 2022, [g2-standard-8](https://docs.cloud.google.com/compute/docs/gpus/) with one L4. Use a non-Spot VM with internet access and a persistent C: drive. Plan for 300 GB free for downloads, traces and ZIP space. Use one PowerShell window. Stop on errors.

## 1. Install tools and clone once | About 30–120 minutes

Repeat this step if the VM already has an older checkout.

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

## 2. Start the benchmark | Up to 120 hours including reports and ZIP

~~~powershell
.\Run-Benchmarks.ps1 -Device cuda -PublicOnly
~~~

Wait for `Strict delivery check passed` (allow 15–120 minutes including tests). If it fails, stop. Check `ModelCheck\delivery.json` and `logs\ModelCheck.stderr.log` in the run folder.

Disconnect RDP without signing out. Leave PowerShell running. The pilot sets the pace and deadlines. The two main comparisons run in matched batches of 64 groups, up to 1,024 groups with three repeats. The script reserves the last 3½ hours for reports, ZIP creation and verification.

## 3. Save the results

Wait for `Exploratory benchmark complete` or `Time-limited benchmark saved`. Copy the ZIP and matching checksum off the VM. Keep them private. **Stop the VM yourself after copying.** The time limit stops the benchmark only.

- `C:\prima-act\runs\benchmarks\<run-id>.zip`
- `C:\prima-act\runs\benchmarks\<run-id>.zip.sha256`

For a time-limited run, copy `<run-id>.limited.zip` and `<run-id>.limited.zip.sha256`. Read `completion.json` for paired groups and unfinished stages. A file ending in `.incomplete.zip` signals failed checks. If packaging times out, save the whole run folder.

All paths below are relative to `C:\prima-act\runs\benchmarks\<run-id>\` or the same folder inside the ZIP.

| Output | Path |
| --- | --- |
| Completion and scope | `completion.json` |
| Preflight scores | `ModelCheck\delivery.json` |
| Summary | `report\summary.json` |
| B07 and reuse totals by method and repeat | `report\exhibits\development_methods.csv` |
| Stage results | `report\exhibits\development_panels.csv` |
| Per-arm results | `report\exhibits\development_cells.csv` |
| Commands, status and times | `matrix.json`, `report\exhibits\stages.csv` |
| Pilot results and estimate | `B02\pilot.json`, `forecast.json` |
| Controlled corrections | `B06\receipt.json` |
| Development results | `Dev-<stage>\quick-receipt.json` |
| Expanded splits and group IDs | `development\expanded\manifest.json` |
| LongMemEval results and exclusions | `Dev-B08b\receipt.json`, `Dev-B08b\quick-receipt.json` |
| Dataset inventory | `inputs\DevelopmentSources\datasets.json` |
| Hardware and logs | `hardware.json`, `logs\` |
| Setup, input records and usage | `setup\`, `inputs\`, `development-use\` |
