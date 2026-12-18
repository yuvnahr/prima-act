# Machine A | Google Cloud | 120 hours maximum

One non-Spot Windows Server 2022 VM, g2-standard-8, one NVIDIA L4, internet, 300 GB free on persistent C:. Use a dedicated VM with one boot disk. Have its project ID, zone, name and Windows login ready.

**The benchmark includes reports and ZIP creation in its 120-hour limit.** Installation and transfer take extra time. The VM stays on until you stop or delete it.

## 0. VM · Open Windows PowerShell 5.1 x64 as Administrator · 30 seconds

Use one window. Run one command at a time. Stop on errors.

## 1. VM · Install and clone

~~~powershell
# 1 second
Set-ExecutionPolicy -Scope Process RemoteSigned -Force

# 5–30 seconds
curl.exe -fL --retry 3 https://raw.githubusercontent.com/yuvnahr/prima-act/main/tools/Install-VM-A.ps1 -o C:\Install-VM-A.ps1

# 30–120 minutes for Git, Python, GCC/G++, CUDA checks, models and data
C:\Install-VM-A.ps1
~~~

Only if the installer requests a restart, run this, reconnect and repeat step 1.

~~~powershell
# 2–5 minutes
Restart-Computer
~~~

Wait for **Machine A setup complete.** Setup reports go to `C:\prima-act\runs\bootstrap\<setup-id>\readiness.json` and `inputs.json` in the same folder.

## 2. VM · Start the entire run once

~~~powershell
# Up to 120 hours, including a reserve of 30 minutes for reports and 3 hours for the ZIP
.\Run-Benchmarks.ps1 -Device cuda -PublicOnly -WallSeconds 432000
~~~

- Allow about 15–120 minutes for **Strict delivery check passed**. On failure, check `ModelCheck\delivery.json` and `logs\ModelCheck.stderr.log`.
- Disconnect Remote Desktop. Leave PowerShell open. Do not sign out, restart or stop the VM. Keep disconnected sessions active for five days.
- Reconnect with the same Windows account. Wait for **Exploratory benchmark complete** or **Time-limited benchmark saved**. Never restart the command to check progress.
- If the run exits with `.incomplete.zip`, an error or no ZIP, keep the VM disk. Check `completion.json` and `logs\`. Do not delete the VM.

## 3. Windows laptop · Reconnect for transfer

~~~powershell
# 1 second. Copy the path it prints.
(New-Item -ItemType Directory -Force "$HOME\Downloads").FullName

# 1–2 minutes
mstsc.exe
~~~

Choose **Show Options → Local Resources → More → Drives**. Enable only the drive containing Downloads. [Connect to the VM](https://learn.microsoft.com/en-us/troubleshoot/windows-server/remote/copying-2-gb-file-by-clipboard-redirection-fails) with the same account. Keep this session connected during transfer.

## 4. VM · Copy the ZIP and checksum

Use the original PowerShell window. Paste the laptop Downloads path when prompted.

~~~powershell
# About 15 minutes per 10 GB at 100 Mbps, or 2¼ hours at 10 Mbps, plus checksum time
.\tools\Save-VM-A.ps1
~~~

If the original window closed after completion, open Administrator PowerShell, repeat the execution-policy command from step 1, then run `C:\prima-act\tools\Save-VM-A.ps1` and enter the exact run ID. Same transfer time.

## 5. Laptop · Verify before deleting anything

Copy the **one-line Get-FileHash command printed by step 4** into laptop PowerShell. Allow 1–5 minutes per 10 GB. It compares the laptop ZIP with the VM's SHA-256.

**Continue only on True.** On False or any error, keep the VM and retry step 4. Keep both files private.

| Location | Files |
| --- | --- |
| VM | `C:\prima-act\runs\benchmarks\<run-id>.zip` and `<run-id>.zip.sha256` |
| Laptop | `$HOME\Downloads\PRIMA-A\<run-id>\<run-id>.zip` and `<run-id>.zip.sha256` |
| Time-limited run | Both locations use `<run-id>.limited.zip` and `<run-id>.limited.zip.sha256` |

## 6. Google Cloud Shell · Delete only the verified benchmark VM

Open [Cloud Shell](https://shell.cloud.google.com/). Replace `PROJECT_ID`, `VM_NAME` and `ZONE` with the exact values. Confirm the project, VM and single disposable boot disk before answering `Y`. [Deletion is permanent](https://docs.cloud.google.com/sdk/gcloud/reference/compute/instances/delete). [Retained disks and reserved IPs can still cost money.](https://docs.cloud.google.com/compute/docs/instances/deleting-instance)

~~~bash
# 5–20 seconds
gcloud compute instances list --project=PROJECT_ID

# 5–20 seconds
gcloud compute instances describe VM_NAME --zone=ZONE --project=PROJECT_ID --format="yaml(name,zone,disks)"

# 1–5 minutes, only after True in step 5
gcloud compute instances delete VM_NAME --zone=ZONE --project=PROJECT_ID --delete-disks=boot

# 5–20 seconds. Confirm the VM is gone.
gcloud compute instances list --project=PROJECT_ID
~~~

## Results inside the ZIP

All paths start at `<run-id>\` inside the ZIP or `C:\prima-act\runs\benchmarks\<run-id>\` on the VM. Only completed stages produce their full reports.

| Output | Relative path |
| --- | --- |
| Actual paired groups, status and unfinished stages | `completion.json` |
| Summary | `report\summary.json` |
| Reuse wins, losses, ties, success difference and reader calls by seed | `report\exhibits\development_pairs.csv` |
| Method totals by seed | `report\exhibits\development_methods.csv` |
| Panel and cell results | `report\exhibits\development_panels.csv`, `report\exhibits\development_cells.csv` |
| Command history, status and times | `matrix.json`, `report\exhibits\stages.csv` |
| CUDA delivery check, pilot and forecast | `ModelCheck\delivery.json`, `B02\pilot.json`, `forecast.json` |
| Pilot tables | `report\exhibits\pilot_cells.csv`, `report\exhibits\pilot_progress.csv` |
| Controlled corrections | `B06\receipt.json`, `report\exhibits\confirmation.csv`, `report\exhibits\confirmation_risk.csv` and `report\exhibits\confirmation_timed.csv` when available |
| Main batch delivery counts | `Dev-B07<suffix>\delivery-counts.json`, `Dev-Reuse<suffix>\delivery-counts.json` (no suffix, then `-1` to `-15`) |
| Panel results and group IDs | `Dev-<stage>\quick-receipt.json`, `development\expanded\manifest.json` |
| LongMemEval exclusions | `Dev-B08b\receipt.json` |
| Dataset inventory | `inputs\DevelopmentSources\datasets.json` |
| Hardware, setup, input records and logs | `hardware.json`, `setup\`, `inputs\`, `development-use\`, `logs\` |

Exploratory public-data run. Up to 17 categories, nine reuse policies and 1,024 matched groups in batches of 64 with three seeds. Use `completion.json` for actual coverage. Independent review and protected final scoring are outside this run.
