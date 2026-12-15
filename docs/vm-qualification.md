# Short Windows VM qualification

Complete [installation and custody checks](launch-checklist.md) first. Use this rehearsal before the production split. It exercises the release and the capture path. It never authorizes protected operations. The initial target is two matching Windows Server 2022 G2 hosts, each with one NVIDIA L4 (24 GB), 8 vCPU, 32 GB RAM, 100 GiB boot and 256 GiB persistent data. These are sizing estimates. Inspect the actual staged footprint, paging, CPU and GPU measurements before considering a matched 16 vCPU and 64 GB pair.

## Offline demonstration

From the repository root on Windows, use the installed controller and Release native build. The demo discovers build/libprima_act_native.dll by default. If setup built under runs/bootstrap instead, set `$env:PRIMA_NATIVE_LIBRARY` to the absolute native_library from readiness.json in this shell. Ensure C:\msys64\ucrt64\bin is on PATH.

```powershell
powershell -NoProfile -File .\tools\Invoke-VmQualificationDemo.ps1
```

The script creates a unique private temporary directory, runs both sides sequentially, verifies their restricted archives and prints the location of `comparison.json` and its companion Markdown report. It checks for software PASS, VM INCOMPLETE and 18 intact synthetic offers. Hardware and inference are omitted. The two local installation identities are simulated. The demonstration driver exits 0 only for this expected combination. Keep the directory private.

## Launch checklist

Run [cached setup](launch-checklist.md#existing-cuda-cache) first if the host has an older manifest. A live Plan checks a staged manifest when present. Plan alone cannot verify files or hardware. The worker checks actual parameters and buffers on load. Require CPU float32 encoding, CUDA float32 reranking and verification, and the CUDA Qwen3-4B reader with NF4 weights and float16 compute. A failed load or CPU fallback invalidates the run.

- Confirm account permissions, funding, Windows licensing, regional and global GPU quotas, available capacity, outbound transfer limits and access to private storage. Confirm shutdown automation, the provider cutoff, who stops each guest and who retains or deletes each persistent disk.
- Before the clock starts, provision both OS images, synchronize UTC, install the matching NVIDIA driver, build the clean pinned revision, run native preflight and stage the controller (3.14), worker (3.10), offline wheels and model files. Follow [campaign operations](campaign-operations.md). Use separate task, custody and return locations outside the checkout. Record provisioning time and charges separately.
- Use only two short previously exposed, authorized development passages and one question. Prepare a private UTF-8 JSON file with exactly `purpose` set to `exposed-development`, `question` as a string and `texts` as an array of two distinct strings. Limit each to 512 characters and the file to 16 KiB. No answers, protected items or labels. Have the custodian review the sample and retain its SHA-256. Supply identical bytes on both hosts. Stage all four worker roles with the encoder on CPU float32 and the other roles on CUDA. No paid API or download is required.
- Record actual free space per mount, including duplicated model bytes, unique samples and cache, index, logs, peak scratch, failed attempts, uncompressed restore space, both exports and independent backups. Set `minimum_free_bytes` to a reviewed positive floor for the run volume, at least 4 MiB. The example's 2 GiB is provisional. `-StorageBytes` bounds uncompressed archive members, summed on the verifier. Increase only after validating disk capacity.
- Copy [the template](../configs/vm-qualification.example.json) into separate private A and B files. Set `offline_demo` to false, `side` to A or B, replace all paths with local absolute paths and fill in the approved sample digest. Set a fresh common study name starting with `vm-qualification-`. End both root paths in that exact name. Both directories must be new. Use an independently retained custody location and a private transfer channel. Place the identical `session` object in a verifier config under the key `session`. Keep the original config bytes throughout the rehearsal.

The steward supplies exposed.json. This format example uses invented text for offline validation only. Replace both texts and question with authorized exposed material for live use.

```json
{"purpose":"exposed-development","texts":["Returns desk opens at nine.","Shipping closes at five."],"question":"When does the returns desk open?"}
```

Use the setup receipt's worker.executable, inputs.model and native_library for worker_python, models and library. Keep sample_sha256 lowercase. The session requires integer schema 1, study suffix of 1–80 ASCII letters, digits, underscore or hyphen, start_utc and integer skew_ms. Set limit_seconds explicitly. The verifier receives only the following structure with the actual agreed session values.

```json
{"session":{"schema":1,"study":"vm-qualification-example","start_utc":"2030-01-01T12:00:00Z","limit_seconds":3600,"skew_ms":2000}}
```

Use UTF-8, unique keys and exact field spelling. Plan accepts a session alone and checks its schema, even when the full bootstrap is incomplete. Inspect all side fields independently before Run. Verify both run_root and custody are disjoint and outside Git. Store each config in D:\Qualification as A.json, B.json or verifier.json. The operator and custodian compare file hashes and record the normalized Plan pins separately. Reject changed sample, software, identity, clock assumptions or runtime. Start a fresh study after any such change.

## One shared window

Set one future UTC start, a measured worst-case clock uncertainty in `skew_ms` (0–5000), and a fixed `limit_seconds`. The default is 3600. For a shorter run choose a smaller positive integer. For a preauthorized extension set 3601–7200 before beginning and supply the same `-BudgetSeconds` on every invocation. A changed window requires a new study. Start both launchers concurrently as soon as the shared start plus skew allowance has passed. Each side also has its own `provider_stop_utc`. Use the earliest shutdown constraint and leave time for transfer and independent verification.

Aim for 30–45 minutes elapsed. The caps below are engineering ceilings, not measurements on an L4. Setup, waits, stops, verification and cleanup consume the same clock. An individual stage needs its entire ceiling and a further minute for handoff. If every stage consumed its ceiling there would be insufficient time to finish in one hour. No operation waits to fill unused time.

| Check | Ceiling | Evidence |
|---|---:|---|
| Environment | 300 s | Source, package and installation fingerprints, actual DLL, CPU, memory and driver |
| Storage | 300 s | Sample hash, hard links, flush, rename and 1 MiB copy with rehash |
| Worker | 900 s | Local worker startup, encoder index reopen, two cycles of reranking, generation and verification |
| Science | 600 s | One distinct nine-arm synthetic block per host, harmful control, guarded denial, deadline equality and eight irrelevant edits |
| Recovery | 600 s | Stalled child, zero survivors, checkpoint restart and a separate synthetic no-exposure retry |
| Exchange | 600 s | Private archive round trip and independent score checks |
| Cleanup | 300 s | Available space and watchdog cleanup evidence |

## Commands for A and B

In each new shell, including after reboot, rebuild variables with the appropriate side block, common Plan block and retained SplitDigest assignment only. Do not repeat Run. Use PowerShell from the clean release root. Replace the example private directory before use. Run the first block on A or the second on B, then the common commands on each.

```powershell
$side = 'A'
$launcher = '.\Run-PrimaAct-A.ps1'
$private = 'D:\Qualification'
```

```powershell
$side = 'B'
$launcher = '.\Run-PrimaAct-B.ps1'
$private = 'D:\Qualification'
```

```powershell
$windowSeconds = [int](Read-Host 'Agreed limit_seconds, normally 3600')
$vm = @{
    ControllerPython = (Resolve-Path .\.venv\Scripts\python.exe).Path
    Profile = 'vm-qualification-v1'
    Config = Join-Path $private "$side.json"
    BudgetSeconds = $windowSeconds
    ProgressMode = 'Plain'
}
$plan = & $launcher @vm -Mode Plan | ConvertFrom-Json
if ($LASTEXITCODE -ne 0) { throw 'Review the bootstrap config' }
$plan | Select-Object side,session_sha256,config_sha256,cutoff_utc_ns
```

Compare `session_sha256` over the independent channel. Both sides must match. Retain each different side config digest separately. Plan runs offline and does not initialize custody. Use the reviewed config digest for `-SplitDigest` on that side.

```powershell
$vm.SplitDigest = Read-Host 'Retained side config digest'
```

At the agreed time both operators execute once on their own host. Record stdout and exit separately. Stop on unexpected state and preserve the full run and custody trees, including numbered JSON, stage status, logs, watchdogs, stop markers and paired evidence.

```powershell
$result = & $launcher @vm -Mode Run -EnableVmQualification -FullTimetable | ConvertFrom-Json
$runExit = $LASTEXITCODE
$result | Select-Object state,head_sha256,sealed,next_stage,reason,next_command
```

From a second shell with the same side and `$vm` variables, use these commands individually. Status is read-only. Ctrl+C exits the observer. Stop requests cancellation of the active job tree. Keep the current terminal head independently before any restart.

```powershell
& $launcher @vm -Mode Status -Watch
& $launcher @vm -Mode Stop
```

Only resume a verified interruption with time left. A process restart is exercised automatically. For a real reboot rehearsal, stop, verify the terminal head and zero survivors, reboot manually if authorized, check UTC synchronization, remount the same roots, reconstruct the same variables and resume. A lost terminal requires investigation. Never manufacture a terminal or replace custody.

```powershell
$head = Read-Host 'Independently retained interrupted head'
$result = & $launcher @vm -Mode Resume -EnableVmQualification -TrustedDigest $head | ConvertFrom-Json
$runExit = $LASTEXITCODE
$result
```

Status and Stop should exit 0. Run or Resume should return SEALED with seven stages and exit 0. On interruption use the table below. A controller timeout differs from a stage failure. No remaining budget means no retry.

After a SEALED result, independently retain the final head, then verify and export. Only move the restricted ZIP via the approved private channel. Keep the digest and head separate from the archive.

```powershell
$head = Read-Host 'Independently retained sealed head'
& $launcher @vm -Mode Verify -TrustedDigest $head
if ($LASTEXITCODE -ne 0) { throw 'Side verification failed' }
$archive = Join-Path $private "$side.zip"
& $launcher @vm -Mode Export -TrustedDigest $head -RestrictedDestination $archive -StorageBytes 2147483648
if ($LASTEXITCODE -ne 0) { throw 'Restricted export failed' }
Get-FileHash -Algorithm SHA256 -LiteralPath $archive
```

## Independent verifier

Use the same source and CPU controller on a distinct installation. No third GPU is needed. Compare the archive hashes with the independently retained pins. Supply arrays in A,B order. The verifier uses the shared session digest for `-SplitDigest`.

```powershell
$private = 'D:\Qualification'
$windowSeconds = [int](Read-Host 'Agreed limit_seconds, normally 3600')
$check = @{
    Profile = 'vm-qualification-v1'
    Config = Join-Path $private 'verifier.json'
    ControllerPython = (Resolve-Path .\.venv\Scripts\python.exe).Path
    BudgetSeconds = $windowSeconds
    SplitDigest = Read-Host 'Retained shared session digest'
    SessionPath = @((Join-Path $private 'A.zip'), (Join-Path $private 'B.zip'))
    SessionDigest = @((Read-Host 'A ZIP digest'), (Read-Host 'B ZIP digest'))
    SideHeadDigest = @((Read-Host 'A sealed head'), (Read-Host 'B sealed head'))
    Destination = Join-Path $private 'comparison.json'
}
.\Run-PrimaAct-A.ps1 @check -Mode Reconcile
$LASTEXITCODE
```

Read `comparison.json` and `comparison.md` in the private directory. Host results include status, stage timings, resource counters and hashes. CPU is process-tree time. Committed memory is not resident memory. GPU utilization is sampled, and unavailable counters remain missing. The worker saves vectors, clears and restores the tiny index and compares both rankings. The synthetic control suite runs separately. The two callback cycles do not establish a tail latency distribution. Treat summed VM-hours through sealing separately from shared elapsed time and actual invoices. Time after sealing, retained disks and private transfer charges still need accounting. Require fresh route-specific measurements for production ETA, cost, storage and scheduling.

| Exit | Meaning and action |
|---|---|
| 0 | Command succeeded. Only combined PASS qualifies both VMs. SEALED and VERIFIED are side-local. |
| 1 | FAILED. Preserve the failed check, compare archive pins and investigate before another attempt. |
| 2 | BLOCKED. Correct missing inputs, switches, paths or unsupported settings. |
| 3 | INCOMPLETE. Check the clock, missing peer, independent verifier and simulation flag. Never extend an active window. |
| 124 | A watchdog stopped work. Check cleanup and retained custody before Resume. |
| 130 | Interrupted observer or controller. Inspect Status before acting. |

Use `Auto` for interactive display, `Plain` for logs and `Off` for automation. Progress goes to stderr. A stage start is not a seal. Missing, stale and overdue updates require the verified ledger. Full-run eligibility still requires the [production plan](two-vm-campaign.md), eligible data, measured resource profiles, blinded review, separate operation approvals and custody. No automatic promotion is available.
