# Start here for the two-VM launch

1. The owner approves cost, data use, capacity, custody and shutdown before renting. Stop if either side lacks a matching installation or an independent verifier.
2. Provision and fingerprint all three installations below. Rehearse [short qualification](vm-qualification.md) offline. Require a new live combined PASS before production.
3. The custodian freezes inputs and authorizations. Both operators [compile and compare the split](two-vm-campaign.md). Resolve every gate before dispatch.
4. Run only assigned work. Exchange heads after every transition. Reconcile both returns independently, then close capture before releasing truth. Back up and restore before decommissioning.

| When | Allowed activity | Authority and accounting |
|---|---|---|
| Before renting | Source check, offline demo on a prepared Windows workstation, provisional BuildSplit, schema review | Public or synthetic only. No cloud window or protected authorization |
| Before shared start | Installation, permitted downloads, sample review, Plan, clock and disk checks | Owner funds provisioning separately. Pay for running hosts even while idle |
| Shared rehearsal | Concurrent Run, Status, Stop, Resume, Verify, Export, transfer, Reconcile and cleanup | One elapsed window including waits and reboot. Extension requires advance approval |
| Production planning | Profile, asset inventory, registration, CompileSplit, BuildSplit and local Prepare | Separately budget all measurements. Only authorized custodians handle restricted inputs |
| Production execution | Network Prepare, anchors, Run, Resume, decisions, recovery and seals | Reviewed allocation and applicable scope grants. Provider stops still apply |
| Independent finish | Verify returns, approve closure, score, reproduce and review release | Separate custody and truth authorization. Publish only cleared exhibits |

## Before renting

The owner records account/project permissions, Windows licensing, funding ceiling per project, hourly rates including GPU and OS, egress, persistent disk and backup costs, regional and global GPU quotas and actual zonal availability. Nominate a shutdown operator per host and schedule a provider cutoff. Test authenticated private transfer and an independent digest channel on harmless bytes. Restrict inbound access to administrators and operators through the private network. Confirm data residency, license, retention and deletion terms for each release and model. Keep secrets in the authorized credential store.

Start with two matching Windows Server 2022 G2 hosts, one NVIDIA L4 each, 8 vCPU, 32 GiB RAM, about 100 GiB boot and 256 GiB data per host. These are estimates. Runtime checks require exactly one NVIDIA L4 with at least 22000 MiB and a driver, eight logical processors and 30 GiB usable RAM. TPU and CPU-only hosts cannot qualify. Use separately installed Windows systems with distinct machine identities. The custodian needs a third distinct installation with matching clean source, controller, CPU, private scratch for both expanded archives and independent storage. Reconciliation requires no third GPU.

## Fresh Windows installation

The administrator installs x64 Git for Windows and CPython 3.14 with the Python launcher from approved installers. On both compute hosts add x64 CPython 3.10, the provider-supported NVIDIA L4 driver compatible with the pinned CUDA 12.6 Torch wheel and MSYS2. In the UCRT64 terminal run `pacman -S --needed mingw-w64-ucrt-x86_64-gcc`. Use matching GCC 15.2 or later and matching runtime DLLs. Reboot as required. On all hosts use Windows PowerShell 5.1. Stop on a failed command, unexpected report or missing pin. Keep transcripts private. Unless specified, commands must exit zero. Use fresh destinations.

Each operator and verifier starts in C:\ on a machine without a prima-act folder. Obtain the full published SHA through the independent channel. If main has advanced, stop for release review.

```powershell
Set-Location C:\
$release = Read-Host 'Approved 40-character release SHA'
git clone --branch main --no-tags https://github.com/yuvnahr/prima-act.git
if ($LASTEXITCODE) { throw 'Clone failed' }
Set-Location C:\prima-act
if ($release -cne (git rev-parse HEAD) -or (git rev-parse --is-shallow-repository) -ne 'false' -or (git status --porcelain)) { throw 'Review checkout' }
git cat-file -e 'b5ec46dc6809afebf80146a57592350099a1f377^{commit}'
if ($LASTEXITCODE) { throw 'Missing history' }
py -3.14 tools/check_sources.py
if ($LASTEXITCODE) { throw 'Expected 13 files' }
w32tm /query /status
Get-Volume | Select-Object DriveLetter,FileSystem,SizeRemaining,Size
```

Record the time source and actual uncertainty against a common trusted clock (for example `w32tm /stripchart /computer:time.windows.com /samples:5 /dataonly` where permitted). Stop on unsynchronized clocks or uncertainty over 5000 ms. Check every mount including TEMP, cache, custody and verifier scratch. Reserve measured expanded inputs, indexes, runtime, scratch, failed attempts, logs, uncompressed restores, simultaneous ZIPs, retained copies and headroom. Recheck before each stage.

Use encrypted, access-controlled volumes. Have the administrator create D:\Qualification and D:\Campaign for the local operator only, plus separate custodian-managed mounts for append-only history and backups. Inspect with `Get-Acl D:\Qualification,D:\Campaign`. No shared writable task trees or links. Each machine has its own paths. Keep the verifier's truth store inaccessible to both runners. Transfer only scoped files and keep independent read-only copies.

Verifier only, from C:\prima-act, install the CPU controller. Use the approved controller wheelhouse with `--no-index --find-links D:\Wheels` on disconnected hosts.

```powershell
py -3.14 -m venv .venv
if ($LASTEXITCODE) { throw 'Controller creation failed' }
.\.venv\Scripts\python.exe -m pip install -r tools/requirements-windows-controller.txt
if ($LASTEXITCODE) { throw 'Controller install failed' }
```

A and B only, after download approval for the exposed development kit and models, run the following on each clean host. The setup receipt and local build cache are generated under ignored runs\bootstrap. Protect that directory and back up the receipt outside Git. Never add -RunQuick.

```powershell
$env:Path = "C:\msys64\ucrt64\bin;$env:Path"
nvidia-smi
if ($LASTEXITCODE) { throw 'Driver unavailable' }
.\setup.ps1 -Device cuda -DatasetRoot D:\Cache
if ($LASTEXITCODE) { throw 'Inspect readiness.json' }
$receiptPath = Read-Host 'Full readiness.json path printed by setup'
$r = Get-Content -Raw -LiteralPath $receiptPath | ConvertFrom-Json
if ($r.status -ne 'ready' -or $r.effective_device -ne 'cuda') { throw 'Incomplete setup' }
& $r.controller.executable tools/verify_wheelhouse.py $r.wheelhouse tools/requirements-windows-controller.txt
if ($LASTEXITCODE) { throw 'Wheel mismatch' }
& $r.worker.executable -I -c "import torch; print(torch.__version__, torch.version.cuda, torch.cuda.get_device_name(0))"
if ($LASTEXITCODE) { throw 'CUDA unavailable' }
Get-FileHash -Algorithm SHA256 -LiteralPath $r.native_library,$r.inputs.model,$receiptPath
Get-ChildItem D:\Cache\models -File -Recurse | Get-FileHash -Algorithm SHA256
```

Setup creates .venv and .model-venv from the [controller](../tools/requirements-windows-controller.txt) and [worker](../tools/requirements-windows-worker.txt) locks, checks Torch 2.9.1+cu126, installs CMake and Ninja, builds and loads Release libprima_act_native.dll and checks the development inputs and callback. It does not provision the OS, toolchain, drivers, protected data or permissions. Offline add `-Offline -Wheelhouse D:\Wheels -WorkerWheelhouse D:\WorkerWheels` with the reviewed controller and CUDA worker wheels, models and kit already staged as in [development setup](windows-collaborator.md). Compare relative filenames and hashes, Python patch versions, packages, driver, settings, tokenizer and DLL on both installations. If linking produced different DLLs, distribute one reviewed Release build with its matching runtimes and rerun setup with `-Library D:\Runtime\libprima_act_native.dll`. Require both independent loads and fresh receipts. Keep the image and installation identities distinct.

### Existing CUDA cache

Stop all users of the cache. Preserve an independent copy of the old manifests, worker, receipts and profiles for historical replay. Use a writable working copy on each VM. With the released source, approved bootstrap kit, pinned wheelhouses and all four role directories staged, run from the checkout in Windows PowerShell.

```powershell
$env:Path = "C:\msys64\ucrt64\bin;$env:Path"
.\setup.ps1 -Device cuda -Offline -DatasetRoot D:\Cache -InputKit .\bootstrap-inputs -Wheelhouse D:\Wheels -WorkerWheelhouse D:\WorkerWheels
if ($LASTEXITCODE) { throw 'Inspect the setup receipt before proceeding' }
Get-FileHash D:\Cache\models\models-cuda.json -Algorithm SHA256
```

Setup verifies revisions, file inventory and SHA-256 pins before migrating the legacy CPU reranker and verifier together. It retains the original bytes as `models-cuda.json.<old-sha256>.bak` and handles an existing generated alternate similarly. A current cache needs no rewrite. A partial placement change, unknown settings, missing files or mismatched weights require review. Restore an approved cache or provision a fresh directory. Never edit hashes to pass validation.

Use the new readiness receipt as above. The changed manifest and worker invalidate prior callback fingerprints. Recreate the runtime profiles, dependent indexes and measurements, rerun VM qualification, rebuild the split and obtain new registration and approval pins before dispatch. Keep previous evidence with its original source. Never resume an old capture under the new runtime. CPU development remains available with `-Device cpu` and a matching worker environment.

## Inputs and pins

The data steward inventories each release before copying. [Dataset catalog](../src/prima_act/benchmarks/datasets.py) entries bind retrieval method, upstream version/checksum and provenance. Use [acquisition](acquisition-runbook.md) only within license and exposure scope. Avoid broad All on a rehearsal host. [Model pins](../src/prima_act/benchmarks/provision.py) specify exact Hugging Face revisions and file selection. Use models-cuda.json with split placement and four CPU threads, BGE small English v1.5 CPU float32 encoding, CUDA MiniLM reranking, Qwen3 4B Instruct 2507 reading and NLI DeBERTa v3 small verification. Retain tokenizer files, role directories and manifest together. Preserve the [shipped tokenizer](../src/prima_act/assets/tokenizer.json) separately.

| Route | Supplier, inputs and preparation | Scope and missing evidence |
|---|---|---|
| Short check | Steward supplies two exposed texts and a question, identical bytes. Tiny in-run index | No labels. Missing sample or worker blocks live Run |
| B00/B01/B03, registration controls | Release history, verified wheels, DLL and synthetic fixtures | Software only. B01 shares B00. Stop on replay or race mismatch |
| B02, certificate panels and rehearsal | Approved Wiki development partition from setup, baseline public histories, comparison corpus, pilot design and worker profile. Preserve census and split manifest | Exposed only. Missing groups, gate witnesses, index or profile prevent coverage |
| BEIR B04 | Authorized catalog ZIPs, corpus, queries, qrels held apart, matching encoder indexes, wire checks and both timing protocols | Stage permitted public corpus first. Keep evaluation queries and judgments restricted. Missing corpus/index leaves variants blocked |
| B05, MuSiQue and B06 | Approved HotpotQA and MuSiQue releases and candidate order, separate reviewed correction cases and authority evidence | Keep controlled edits separate from natural observations. No extrapolation from missing reviews |
| VersionQA, LongMemEval and B12 | Licensed Software and Legal originals, coordinate map, history IDs, transfer schedules and reviewed natural sources | Preserve ambiguous positions and intact pairs. Missing authority remains unresolved. Live VersionRAG excluded |
| C, D, E, G | Steward prepares disjoint Wiki groups, family journal, public streams, protected calibration and alternate model where registered. Independent reviewer supplies truth and exposure records per [registration](paired-registration.md) | Separate protected scopes. Missing approval prevents access. Historical replay and conditional confirmation retain separate identities |

Use local file hashes for raw transfers, receipts, archives and independent approvals checked by `pinned`. Use canonical digests for source objects, compiled inputs and normalized VM config/session. The plan pin is its embedded digest over the object excluding digest. The side ledger head changes with each event. The paired inner head is separate. Record every pin with role, study, revision, time and artifact in independent storage. Compare against the custodian's trusted value before use. Never trust a digest merely because it traveled with a file.

```powershell
$env:PYTHONPATH = "$PWD\src"
$file = Read-Host 'Approved private JSON path'
(Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant()
.\.venv\Scripts\python.exe -c "import pathlib,sys; from prima_act.wire import read_json; from prima_act.benchmarks.split_inventory import hash_json; print(hash_json(read_json(pathlib.Path(sys.argv[1]).read_bytes())))" $file
if ($LASTEXITCODE) { throw 'Invalid JSON' }
Get-ChildItem D:\Cache -File -Recurse | Measure-Object Length -Sum
```

The final line applies to compute hosts. Count backups, expansion and duplicate copies separately. Keep restricted manifests off the public channel. Proceed to [short qualification](vm-qualification.md).
