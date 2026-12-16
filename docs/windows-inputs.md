# Windows input preparation

Use a full main clone at the approved SHA. All evidence, role references, cache roots and stores belong on private, access-controlled volumes outside Git. The steward and operators can work from different devices. A clone contains the software and public commitments. Live use depends on original records and independent decisions.

## Before renting

Follow the [pre-rental procedure](pre-rental.md) for the teammate's project, private Drive probes,
sample review, A/B release and custodian coverage records.

| Input | Supplier and recovery | Check and destination |
|---|---|---|
| Available software | Git history including b5ec46d, native source, tokenizer, locked packages, synthetic B00/B01/B03 | Clean revision, tools/check_sources.py, offline fixtures |
| Retrievable public releases | Steward selects licensed WikiFactDiff, BEIR, HotpotQA, MuSiQue and scorer, VersionQA, LongMemEval entries by exact [catalog name](../src/prima_act/benchmarks/datasets.py) | [Bill](../benchmark-readiness/20261205-final-engineering/asset-bill-v1.json) gives size, license, revision, checksum and recovery. Verify both upstream and SHA-256 under work/data |
| Retrievable runtime | [Model revisions](../src/prima_act/benchmarks/provision.py), CUDA worker and controller locks, approved wheelhouses | setup verifies files, migrates matching legacy caches with backups and loads the DLL. CPU FP32 encoder, CUDA FP32 reranker and verifier, NF4 Qwen3-4B with FP16 compute. Registered alternate only when selected |
| Required rehearsal records | Steward supplies exposed passage pool, question, use permission and independent review hash. Owner supplies agreed UTC, clock uncertainty, both actual provider stops, budget and shutdown | Private role package, identical exposed.json, generated config and separate Plan pins. No Wiki partition required |
| Generated when scoped | Steward builds Wiki groups from original exposure.json, reservation candidates, VersionQA originals and coordinate maps, BEIR indexes and parity, models and asset bill | Keep census, split manifest, derived file hashes, license inventory, ambiguous coordinates and receipts. Rebuild on changed pins |
| Required for relevant assignments | Research owner supplies exposure history, development-use journal, reserved families, pilot and certificate panels, original schedules, correction reviews and authority evidence. Registrar supplies public registration, calibration schedule, approved operations and retained heads | Private reviewed inputs to [registration](paired-registration.md) and [split compilation](two-vm-campaign.md). Unknown exposure remains unknown. Keep scoring truth, judgments, unreleased material and private raw archives at the custodian |
| Required before dispatch | Hosts supply actual profiles, cost, startup, network, disk and retry measurements. Owner supplies qualification verdict, project limits and approvals. Custodian supplies allocation, evidence and current scope decisions | Verify grids, cost fields, capacity, assignments, independent digests and gates. Historical Run 2 and diagnostics archives are conditional on the assigned replay. No automatic promotion |

Sizes of new private objects come from the approved manifest. For missing originals obtain the exact bytes and SHA-256 from the listed supplier or re-admit the scope. A public release cannot reconstruct prior exposure, signed grants, observations or decisions.

## Machines and trust

Follow [installation and custody](launch-checklist.md). Install Git, Windows PowerShell 5.1 x64, x64 CPython 3.14 with py launcher on all devices. On matching Windows Server 2022 runners add Python 3.10 x64, GCC 15.2+ with UCRT64 runtime DLLs under C:\msys64\ucrt64\bin, one L4 (22000 MiB minimum), CUDA 12.6 capable driver, 8 logical processors, 30 GiB usable RAM. Allow 18 GiB initial setup space plus measured staging, output, temporary, return and backup space. Use NTFS and separate custody mounts. Administrators can use tools/Install-ApprovedPrerequisite.ps1 with a local signed EXE, independently supplied -Sha256 and exact -Publisher, vendor silent -InstallerArguments and explicit -AllowMachineChanges. Reboot if required. Check provider stops, quotas, licensing, charges and actual skew before approval.

```powershell
git clone --branch main https://github.com/yuvnahr/prima-act.git
Set-Location prima-act
git rev-parse HEAD
w32tm /query /status
w32tm /stripchart /computer:time.windows.com /samples:5 /dataonly
.\Prepare-Qualification.ps1 -Side A -CheckOnly
```

CheckOnly reads metadata, local sizes and host prerequisites without installing, starting or writing reports. Without a reference it lists prerequisites and exits blocked. Supply -Reference or set PRIMA_CAMPAIGN to the absolute local path of the separately authenticated reference. -Python314 selects the interpreter. -Offline disables GCS and setup network acquisition. Provide reviewed local stores, caches and wheels for disconnected use.

Use separate GCS buckets or IAM-isolated prefixes per role and release, or equivalent separate absolute folder paths with ACLs. On GCE the scripts use the attached VM service account through the metadata server. Use gs://bucket/prefix without credentials. Steward creates objects and reads back conflicts. Each runner reads only its current inputs, creates its own readiness and restricted return objects, and reads its peer's readiness. Allow readback of its own objects for retries. Only the verifier reads both returns. Keep the verifier store separate. Deny overwrite and delete. The code never configures IAM. Test with disposable objects first. The reference pins the immutable manifest by SHA-256. Deliver it through an independent trusted channel, never from the untrusted payload store.

## Restricted Drive releases

See [instructions.md](instructions.md) for the VM directory layout. Drive is a read-only source
for released objects. Keep signed-off references and recovery keys in independent custody.
Keep the backup, raw evidence and unreleased work inaccessible to both runners.

1. On the steward create a new empty restricted Drive folder for each role and release.
   Give each attached VM service account **Viewer** on its own release only, with downloads
   allowed. Give the independent verifier its own identity. Check inherited permissions.
   Enable Drive API in the client project. On GCE include
   `https://www.googleapis.com/auth/drive.readonly` in the attached identity's access scopes
   alongside the required Storage scopes. Test the actual grant and denial of the other roles
   on a disposable CPU host before renting. Keep the identity free of unrelated grants.
2. Set each recipe role's `store` to `drive://FOLDER_ID`, using only the ID after
   `/folders/` in the **release** URL. Never use a parent, shortcut or sharing URL.
   Keep `publish`, `peer` and `returns` on the separate GCS or protected shared filesystem
   stores described above. The release mechanism does not provision accounts or grant access.
3. Run the normal steward inventory and approved `--publish` below. For Drive this creates
   a local export under `work/drive-export/<role>/<manifest SHA-256>/`. Upload **only its
   contents** directly into the corresponding empty folder. Do not upload the enclosing
   directory, recipe, role references or another release. Each file name is exactly its
   lowercase SHA-256 with no extension. Common inputs are included in the permitted releases.
   Never merge folders on reissue. Verify the upload before releasing the independent reference.
4. Install the authenticated reference at the agreed path outside Git and set
   `PRIMA_CAMPAIGN`. The existing preparation commands resolve the manifest and download
   required objects automatically. `-CheckOnly` inventories metadata without fetching payloads.
   Preparation verifies each object's digest and size before committing it to disk.
   Interrupted transfers retry from the start of the affected object. Verified files are reused.
   Duplicate names, shortcuts, incomplete listings, expired releases and failed grants block.
   For offline work stage a local store or use a complete verified cache with `-Offline`.

On a device without GCE identity, set `$env:PRIMA_DRIVE_TOKEN_FILE` to an absolute, private,
access-controlled file outside Git containing only a short-lived read-only Drive OAuth access
token for that role. Obtain it through your approved credential provider. Never use a service
account key, refresh token or owner credential on a runner. Replace expired tokens before retrying.
This option affects Drive only. GCS still requires attached GCE identity. On other platforms
use protected shared filesystem paths for exchange. Unset the variable to use GCE metadata.
See Google's [Drive API scopes](https://developers.google.com/workspace/drive/api/guides/api-specific-auth)
and [blob downloads](https://developers.google.com/workspace/drive/api/guides/manage-downloads).

## Steward

On the steward install the controller and export the source path. Start from a private owner-approved recipe. Use a fresh work directory per review. Relative payload names resolve under home/inputs, control records under home/packages/<manifest digest>. No directory is recursively published.

```powershell
py -3.14 -m venv .venv
$python = '.\.venv\Scripts\python.exe'
& $python -m pip install -r tools/requirements-windows-controller.txt
$env:PYTHONPATH = "$PWD\src"
$recipe = 'D:\Private\approved.json'
& $python -m prima_act.benchmarks.input_steward $recipe
# Only after approval, acquire selected sources and build requested derivatives
& $python -m prima_act.benchmarks.input_steward $recipe --apply
# After reviewing the inventory and role releases
& $python -m prima_act.benchmarks.input_steward $recipe --publish
```

The recipe uses UTF-8 JSON, unique keys and absolute paths. An initial inventory can contain only work, revision and acquire (array of catalog names). Use recover for private originals, an array of records with supplier, store, destination, bytes and sha256. Objects are keyed by SHA-256. Use derive in dependency order. Supported entries are wiki (requires exposure_sha256 over data/exposure.json), versionqa-software, versionqa-legal, reservations, models, alternate, profile, scifact, nfcorpus, fiqa, bill and compile. Profile requires worker_python and library on the measured installation. Indexing requires worker_python and index_bytes. Only request measurement or indexing inside an approved window. The compile object takes SplitInputs, TrustedDigest, Bundle, ObservationDigest (one-element array), and applicable PublicSchedule and Registration from the [measured compiler procedure](two-vm-campaign.md). Inspect compiled.json, missing evidence and split.json. Review the resulting digest independently.

For rehearsal add scope qualification, expires (UTC), and sample with path, sha256, version and license. The approved pool contains exactly passages (array of previously exposed strings) and question. Inventory prints the deterministic sample hash for separate review. Add roles keyed by A, B and verifier. Each role has home, store and settings. A runner settings example follows. Use actual private values, a unique study and matching session on all three. Omit limit_seconds for 3600 or explicitly approve 7200. The verifier settings need session, minimum_free_bytes and returns as a map of A and B locations. Optional setup keys include Python310, CompilerBin, Library, Wheelhouse and WorkerWheelhouse. Use storage_bytes for the reviewed expanded archive cap.

```json
{
  "session":{"schema":1,"study":"vm-qualification-EXAMPLE","start_utc":"2030-01-01T11:00:00Z","skew_ms":2000},
  "provider_stop_utc":"2030-01-01T12:00:00Z",
  "minimum_free_bytes":2147483648,
  "sample_sha256":"REVIEWED_DIGEST",
  "custody":"E:/Custody",
  "publish":"D:/TestStore/ready-A",
  "peer":"D:/TestStore/ready-B",
  "returns":"D:/TestStore/return-A"
}
```

For benchmark use scope benchmark, split_digest and allocation_sha256, and only the current authorized roles. Each role adds head_sha256 and files keyed by destination. Each file row carries path, sha256, license, version, source and release (runner-A or runner-B). Include split.json, allocation.json, profile.json, operator.json and applicable peer.json, decision.json, phase-A.json, phase-B.json or local.json. Map only current expanded common and work assets under assets/ or development/ with source equal to the plan asset source_sha256. Include the three development files for fresh production setup or supply settings.production_receipt and receipt_sha256 from separately verified production setup. Operator paths must match the allocated machine and measured config. Provide custody_snapshot for replaying later grants at the steward.

Benchmark settings include minimum_free_bytes, split_digest, run_root, custody, optional phase_receipts and action. Use exact launcher Mode, WorkId, BudgetSeconds, applicable TrustedDigest and enablement from the independent decision. For example a bounded B03 Run needs its actual owned WorkId and approved seconds. The controller derives its profile. Longer qualification requires explicit EnableFiveHour and final work requires EnableFinalMeasurement. Each release authorizes one transition. Use fresh references for subsequent heads, ApplyDecision, AuthorizeRetry, ResolveOrphan, Resume, phase Verify, paired InitializeAnchor, Export and SealSide. Preserve all charges and never replay a completed attempt. Use the [existing Status and Stop commands](two-vm-campaign.md) during execution.

## Operators and independent verifier

For one-command fresh installs, set plan_fresh_installations to true in the steward recipe. On the Windows steward supply each runner's compiler_sha256 from the approved image (or the exact setup.Library path). Use canonical absolute Windows paths with the same casing on each machine. Independently review both predicted Plan hashes before publishing. Install the matching A-bound- or B-bound- reference through independent custody, set PRIMA_CAMPAIGN and go straight to the matching -Start command. The actual Plan must match. Setup, downloads and the probe must finish before the agreed start.

For other installations use the role-specific unbound reference produced under work as D:\Private\role.json. On each runner prepare first and send the printed Plan hashes through independent custody. Bind the independently retained pins in local, peer order. No JSON editing is needed.

```powershell
$env:PRIMA_CAMPAIGN = 'D:\Private\role.json'
.\Prepare-Qualification.ps1 -Side A
# On B use -Side B instead
.\tools\Bind-Qualification.ps1 -Reference $env:PRIMA_CAMPAIGN -Destination D:\Private\bound.json -ConfigDigest $localPin -PeerConfigDigest $peerPin
$env:PRIMA_CAMPAIGN = 'D:\Private\bound.json'
# Run only the matching line. Finish preflight within 29 minutes before shared start.
.\Prepare-Qualification.ps1 -Side A -Start
.\Prepare-Qualification.ps1 -Side B -Start
```

Retain each printed sealed head, ZIP digest and byte count independently. On a distinct CPU verifier installation supply arrays in A,B order before the earlier cutoff.

```powershell
.\tools\Bind-Qualification.ps1 -Reference D:\Private\role.json -Destination D:\Private\check.json -SessionDigest $sessionPin -ArchiveDigest $zipA,$zipB -HeadDigest $headA,$headB -ArchiveBytes $bytesA,$bytesB
.\Verify-Qualification.ps1 -Reference D:\Private\check.json
```

Only a live combined PASS in comparison.json and comparison.md qualifies the pair. Keep package folders and home/reports JSON and Markdown private. Missing peers, unknown heads or expired windows block. Restore missing verified bytes and rerun. Preserve differing files separately. For interrupted qualification use [manual verified Resume](vm-qualification.md). After separate production approval install the current benchmark reference at the agreed path and run only the matching line.

```powershell
$env:PRIMA_CAMPAIGN = 'D:\Private\benchmark.json'
.\Prepare-Benchmark-A.ps1 -Start
.\Prepare-Benchmark-B.ps1 -Start
```

Omit -Start to stage and verify. Read controller output and custody before advancing. Any nonzero exit requires review. Missing evidence must be supplied by the responsible role above. Keep independent backups and verify provider shutdown.
