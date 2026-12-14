# Two-VM campaign

Start new hosts with [short VM qualification](vm-qualification.md) before preparing the production allocation.

`Run-PrimaAct-A.ps1` and `Run-PrimaAct-B.ps1` use the existing Windows controller and watchdog. One VM owns each scientific unit. The shared plan lists repeated host checks as prerequisites. Keep one private output root and independently held custody chain per VM.

Use the [repair handoff](two-vm-repair-verification.md) for the current command sequence, synthetic verification and target-host gates. Live execution uses contract 10. Rebuild and independently approve earlier split plans before attempting to run them.

Use `split_sources.certificate_frame(grid)` for each public certificate grid and `calibration_frame(path)` for the protected custodian's public-only schedule. The latter requires 512 disjoint groups in seed 29 order. For wire parity use the three corpus names hashed in cap order, each with seed 17, order `["wire-batches-top100"]` and the three ordered query ID hashes from the wire protocol. For rehearsal use the single public block ID, seed 17, the registered shuffled order and one offer ID. The independent audit compares those projections to the restored grids.

Review the compiler's `outside_command` omissions with the custodian. Put the exact reported axis-to-values map in the corresponding source entry only for approved exclusions. These remain visible in `uncovered`. A scoped estimate includes only the selected commands. It cannot establish full variant parity. B01 shares B00's fixture receipt. Its historical evaluation variants remain separate.

For named operations compute the source pin with `split_sources.named_input_pin(name, binding)` from the public input commitments and parameters of `protected_operation_binding`. Omit pending pilot, calibration and race outputs for historical freeze and the resulting registration for historical primary. The separate confirmation decision for each step still requires the exact complete preflight hash once those bytes exist.

Each host verifies Phase B after its own Phase A and all its assigned development work. Eligibility waits for both Phase B reports. Calibration and dependent captures therefore move later when either host runs slowly. Forecasts assume independent decisions arrive at the modeled times. Additional operator waits can increase billed wall time.

## Choosing a scoped budget

Read `budget.minimum_seconds` from the scoped qualification Plan. It prices the observed wrapper and planning time, the unchanged work, 15 seconds for dispatch, the recalculated finalization reserve and up to 1.25 seconds for watchdog sealing and job cleanup. For B03 with 750 ms of outer setup, the minimum rises from 49 to 52 seconds. Allow for slower host checks and asset hashing on Run. The controller recalculates after those checks and before reservation. A queue shares one deadline.

If `additional_seconds` is null, check the provider, inherited stop, recovery allowance and five-hour limit before requesting a new allocation. Resume keeps the original reserve. A named operation reports the remaining child dispatch allowance after preflight. The inner controller still checks the entire unit before launching it. A pre-reservation deferral creates no attempt and needs no retry grant.

## Operator checklist

1. Freeze the same clean Git revision and tree on both authorized Windows GPU VMs. Match image, GPU, driver, controller and worker packages, native binary, model bytes, runtime settings and storage class. Keep each project's billing cap, account, quota and credentials separate. Record each installation identity.
2. Retain the independently reviewed release, complete workload roster and original schedules. Record measured cold and warm storage and startup, exact scheduled cells and offers, trace bytes and retries, caps, charge rates, network and storage quotas, and an applicable UTC stop for each authorized project window.
3. Build the shared plan on A and B from the same redacted inputs. Compare canonical file hashes and retain the embedded plan digest independently. Inspect capacity, every omitted or pending variant, ownership, duplicate input bytes and the five metric deltas.
4. Exchange the plan, fingerprints, scoped requests and verified receipts with the custodian. Obtain separately approved operations and a global allocation before protected access. Approve any explicit per-metric tolerance against the new digest. Hold Phase D sharding until its two exact side requests are independently approved. A host-pinned legacy registration stays on its authorized host.
5. Verify assigned assets. Verify Phase A and then Phase B locally on both VMs. Verify the independently bound eligibility decision and retained calibration receipt before downstream protected work. Obtain separate confirmation approval for G.
6. Run one ready operation at a time under its bounded watchdog. Retain each reservation and terminal head independently. When waiting for a peer or a new approval window, persist the waiting report and stop the VM. Keep the original owner for every exposed unit.
7. Seal each restricted return and retain an independent backup. Check process cleanup, checkpoint restore and archive checksums before destroying any guest storage. Confirm VM stop and record retained disk charges separately.
8. Have the custodian verify both side archives on an installation distinct from both VM installations. Close global capture before joining truth. Recompute the registered analysis on the original grid and release only independently approved redacted exhibits.

## Owner and custodian

Use the pinned Windows controller and separately staged local inputs. The provisional example uses public roster facts and leaves comparable VM data empty. The synthetic tests generate deliberately invented plans, profiles, executions and closures in isolated roots.

```powershell
$controller = (Resolve-Path .venv/Scripts/python.exe).Path
$env:PYTHONPATH = (Resolve-Path src).Path
$private = 'D:\Prima Campaign Private'
$preview = Join-Path $private 'provisional.json'
.\Run-PrimaAct-A.ps1 -ControllerPython $controller -Mode BuildSplit `
    -SplitInputs .\configs\two-vm-provisional.example.json -Destination $preview
$candidate = Get-Content -Raw -LiteralPath $preview | ConvertFrom-Json
$candidate.feasibility.status
$candidate.feasibility.missing
```

For each VM collect the controller and native build receipts as described in the original operations guide. Run the short worker profile in the separately approved window. Use observed footprint, trace and network measurements from comparable operations. Keep all path-bearing outputs private. [Campaign operations](campaign-operations.md) · [Goal 1 profiling examples](final-local-touchups.md)

```powershell
& $controller tools/configure_campaign.py --schema
& $controller tools/configure_campaign.py --setup-receipt $setupReceipt --out $operatorConfig
& $controller -m prima_act.benchmarks.paired_registration profile --worker-python $workerPython `
    --models $models --library $library --device cuda --out $profileDirectory
& $controller tools/cloud_storage.py --config $privateStorageMeasurement --out $measuredStorage
& $controller tools/final_asset_bill.py --data $datasetRoot `
    --release benchmark-readiness/20261205-final-engineering --out $assetBill
```

### Compile the roster

Start with the provisional JSON above and remove the `work` field. Supply the measured profiles and asset declarations in that template. Keep the redacted source manifest separately under independent custody. The following command writes a new private input file and prints any missing evidence. A successful compile can still have missing evidence.

```powershell
$frozenRedactedInputs = Join-Path $private 'compiled-inputs.json'
$sources = Join-Path $private 'reviewed-sources.json'
$compile = @{
    ControllerPython = $controller
    Mode = 'CompileSplit'
    SplitInputs = Join-Path $private 'template.json'
    Bundle = $sources
    ObservationDigest = $retainedSourceDigest
    PublicSchedule = $pairedPublic
    Registration = $pairedRegistration
    Destination = $frozenRedactedInputs
}
.\Run-PrimaAct-A.ps1 @compile
```

Use canonical JSON digests from `split_inventory.hash_json`. The source manifest's `assets` map binds each content hash to `declaration_sha256` over the entire asset row, `license_sha256` and `measurement_sha256`. For each BEIR zip, hash the catalog license string and use the source digest over the ordered list of catalog name, method, upstream checksum and provenance. The priced index depends on the corresponding release and model.

Other source keys are inventory labels. Each value records `exposure` equal to the reviewed scope, `assets` as content hashes, optional `eligible` owners and `observations` keyed by eligible side. Every observation carries its measured `profile_sha256`, `receipt_sha256` and integer `costs` from `split_balance.COST_FIELDS`. Keep the original measurement receipts for independent comparison. Include the reviewed `operation_sha256` for nonreplicated routes and named operations.

For scheduled comparisons supply `frame` as ordered blocks with a group digest, integer seed, arm names in `order` and the ordered list of demand digests in `demands`. Preserve repetitions. Each arm receives the intact block. The compiler derives the registered paired grid and both BEIR timing protocols directly. For B02 put the result of `split_sources.pilot_source` on the baseline `development.public.json` path in the template's `pilot_source` field. Include that public file's digest among B02 assets. The last two blocks retain the pilot's measured fixed-policy selection rule.

Review the generated inputs independently and retain their canonical digest. Use the frozen Phase D public schedule and registration. Build with identical bytes on both sides before any scientific exposures. Keep schedules containing identities or prompts in restricted storage.

```powershell
$planA = Join-Path $private 'split-a.json'
$planB = Join-Path $private 'split-b.json'
$frozen = @{
    ControllerPython = $controller
    Mode = 'BuildSplit'
    SplitInputs = $frozenRedactedInputs
    Bundle = $sources
    ObservationDigest = $retainedSourceDigest
    PublicSchedule = $pairedPublic
    Registration = $pairedRegistration
    TrustedDigest = $independentlyRetainedCanonicalInputDigest
}
.\Run-PrimaAct-A.ps1 @frozen -Destination $planA
.\Run-PrimaAct-B.ps1 @frozen -Destination $planB
if ((Get-FileHash -LiteralPath $planA).Hash -ne (Get-FileHash -LiteralPath $planB).Hash) { throw 'Split plan bytes differ' }
$plan = Get-Content -Raw -LiteralPath $planA | ConvertFrom-Json
$plan.feasibility.status
$plan.feasibility.deltas
$plan.feasibility.forecast.hosts
$plan.gates
$plan.paired_approval_request
```

Produce the assignment table from the frozen plan. An empty owner is an unassigned pending unit. Historical evidence grades and unscheduled variants remain in `inventory.variant_inventory`.

```powershell
$plan.units.PSObject.Properties | ForEach-Object {
    $id = $_.Name
    $row = $_.Value
    [pscustomobject]@{
        ID = $id
        Work = $row.label
        Scope = $row.scope
        Owner = ($plan.feasibility.assignments.$id -join ',')
        State = $row.state
        Reason = $row.reason
        Dependencies = ($row.depends -join ',')
        Cells = $row.cell_count
        AssetHashes = ($row.assets -join ',')
        AWorkMs = $row.costs.A.work_ms
        BWorkMs = $row.costs.B.work_ms
        Measurement = $row.manifest.measurement_sha256
        HostPrerequisite = $row.replicated
        Uncovered = ($row.uncovered | ConvertTo-Json -Compress -Depth 8)
    }
} | Export-Csv -LiteralPath (Join-Path $private 'assignment.csv') -Encoding UTF8 -NoTypeInformation
```

### Inputs and independent approvals

| Input | Required contents |
| --- | --- |
| Redacted profiles `profiles.A` and `profiles.B` | Installation, runtime, measured profile, campaign host and authorization SHA-256 values. The exact field names are `identity_sha256`, `runtime_sha256`, `profile_sha256`, `campaign_host_sha256`, and `authorization_sha256`. Include the two UTC stops and common UTC start, setup and shutdown ms, storage and reserve bytes, cumulative reservation and wall ms, download and transfer quotas and rates, price in micros per hour, budget in micros, common asset hashes and individually verified cache hits. `feasibility.missing` lists the machine-readable numerical fields. |
| `assets` | Keys are SHA-256 of staged bytes. Each value has the source/license commitment, kind, other content hashes it needs, cold and warm preparation ms, and download, expanded, index, runtime and temporary bytes. Cache entries require actual SHA-256 verification. Use private copies for restricted inputs and evaluation data. |
| `work` | Keys are the plan's labels. Supply dataset, protocol, schedule and measurement digests, the assets, complete opaque cell and offer occurrences, admitted variants, any independently justified host pin and comparable per-side costs. Include startup, useful work, inference, audit, cleanup, export, reservation, retry, trace, log, checkpoint, archive and backup costs. Keep B01 as the B00 receipt alias. Supply the full study files for actual D components. |
| Private side config | Supply `schema`, `binding`, `run_root`, `custody`, `head_sha256`, `allocation`, `allocation_sha256`, `profile_path`, `assets`, available `phase_receipts`, and any independently retained peer pin. Paths resolve relative to this config. The example contains no approval or credentials. |
| Custodian allocation | Pin a single schema 2 `custodian-split-allocation` containing `plan`, `owners`, `hosts`, `approver`, `tolerance_ppm` and `per_side`. For A and B each entry binds `output_path_sha256`, `custody_path_sha256` and `operations` keyed by qualification work ID. Each grant has `config_sha256`, `operation_sha256` and `max_seconds`. Exclude aliases and future approvals. The operator config digest excludes the moving paired execution head. |

The solver minimizes the maximum and sum of the five imbalances as exact fractions, followed by makespan, duplicate download bytes and global ownership IDs. Capacity uses integer bytes and ms, upward rounding of transfer and billed micros and the 50% storage margin once for generated and extra traces. The baseline uses A as the reference and identifies B-only cost inputs using the approved corresponding measurement. Forecasts assume serial preparation per VM and one active queue on each side. An external approval with unknown wait time needs its own new bounded execution window.

| Status | Operator action |
| --- | --- |
| `MISSING_INPUTS` | Use the listed measured fields and collect the missing manifests. Retain pending units and variants. |
| `NO_CAPACITY` | Consult the limiting storage, time, spend, quota or stratum constraints. Obtain independently authorized capacity and rebuild the plan. |
| `SEARCH_LIMIT` | Inspect the best feasible alternative if one exists. A larger deterministic node limit changes the plan digest. |
| `PROVEN_INFEASIBLE` | Review the largest indivisible units and per-metric deltas. Have the owner independently approve a new plan with explicit bounds per metric if suitable. |
| `EXACT_ESTIMATE` | Recheck provenance, disk, cache, custody, source and authorization. Exact predicted equality is an estimate. |
| Waiting for a phase or peer | Exchange the independently retained checkpoint. Stop and book a bounded window if a dependency will outlast this one. |
| Interrupted, orphaned or lost terminal | Keep the external reservation open or retain the terminal checkpoint. Verify child cleanup and original recovery evidence. Use the current independent head. Named operations require fresh authorization. |

## VM A and VM B

`-ProgressMode Auto` draws two bars in an interactive console. `Plain` writes text snapshots and `Off` leaves JSON on stdout for scripts. `-FullTimetable` expands the console table. Inventory, Plan and Status JSON include `timetable.rows` with stable global and side numbers, Phase D component numbers and the full work IDs. Use `-Mode Status -Watch` in a second terminal on either VM. Ending the watcher leaves the watchdog running. Check whether the side head reported in Status has been independently retained.

For a queue submission omit `-WorkId` and supply your authorized filters with `-Route`, `-Profile`, `-Phase` or `-Operation` as applicable. The invocation has one wall budget. The next dispatch pauses when it needs a fresh independently retained head, exact operation approval or receipt. A direct `-WorkId` remains scoped to one timed job. Treat a targeted exit 3 together with its verified terminal state.

Use the corresponding launcher with the same shared digest. The examples below use A. Run the same commands with `Run-PrimaAct-B.ps1` and B's own config, root, profile, allocations and pins.

```powershell
$launcher = '.\Run-PrimaAct-A.ps1'
$common = @{
    ControllerPython = $controller
    SplitPlan = $planA
    SplitDigest = $trustedSplitDigest
    SideConfig = $sideConfig
}
& $launcher @common -Mode Inventory
& $launcher @common -Mode Prepare -Destination $newPreparationReceipt
& $launcher @common -Mode InitializeAnchor
& $launcher @common -Mode Plan -WorkId $workId -Config $operatorConfig -RunPath $allocatedRunPath -BudgetSeconds $approvedSeconds
& $launcher @common -Mode Run -WorkId $workId -Config $operatorConfig -RunPath $allocatedRunPath -BudgetSeconds $approvedSeconds
& $launcher @common -Mode Status -WorkId $workId -RunPath $allocatedRunPath
& $launcher @common -Mode Verify -WorkId $workId -RunPath $allocatedRunPath -TrustedDigest $statusDigest
```

### Independent decisions on the retained allocation

Keep the same allocation bytes and digest on both VMs. Initialize each side with its independently retained genesis digest. After local A and B verification, put each report's `path` and `sha256` under the phase key in `phase_receipts`. Supply the other side's corresponding references in `availability.peer_phases`. Exchange both independently retained reservation heads before issuing each decision.

The independent custodian supplies a canonical schema 1 decision with the exact `plan`, `allocation_sha256`, `hosts`, `approver`, `registration_sha256`, `kind`, `heads`, `prior`, `reports` and `operations`. The last three maps other than `prior` use VM keys A and B. Each report map uses phase keys A and B with digest values. Each operations map uses the allocation grant format and may be empty. Use null for the first `prior`, then the preceding decision digest. Keep the original pre-decision pair of heads for both applications, even when one VM finishes first.

| Decision kind | Permitted change |
| --- | --- |
| `eligibility` | Bind all four reports and optionally authorize the calibration operation. |
| `calibration-scope` | Add the exact calibration grant if the attestation arrived after eligibility. |
| `calibration` | Add `calibration_sha256` for the independently accepted result. The peer needs the owner's sealed manifest and independently retained `peer_sha256`. May add D, E and F grants. |
| `downstream` | Add D, E and F grants as their operation attestations become available. |
| `confirmation` | Add separately approved G work on a plan that includes confirmation. |
| `renewal` | Add `limits` for A and B with cumulative `stop_utc`, `wall_ms`, `reservation_ms` and `budget_micros`. The original start, consumed time, charges and ownership remain. Use null `reports` before eligibility. Updated grants must preserve operation identity. |

On each VM, use the exact scoped Plan hashes after installing the applicable attestation. Apply each independently supplied decision once. Add `-PeerReceipt $ownerManifest` when accepting calibration on the other VM.

```powershell
& $launcher @common -Mode ApplyDecision -Bundle $decisionFile -TrustedDigest $decisionDigest `
    -SideHeadDigest @($priorHeadA, $priorHeadB) -Destination $newDecisionReceipt
if ($LASTEXITCODE -ne 0) { throw 'Decision was not retained. Check custody before proceeding.' }
```

Independently retain each returned `head_sha256` and refresh the side config. Reconciliation requires the same allocation and ordered decisions in both archives. Never replace an earlier reservation or approval to align the sides.

### Retrying a verified pre-dispatch deferral

Check the terminal state as well as the exit code. A targeted exit 3 can already be complete. Only a verified `deferred` qualification attempt with a clean watchdog, intact status and no evidence of dispatch can receive a fresh retry. Keep all earlier directories, clocks and charges. For interrupted work use the existing checkpoint and Resume. Resolve a missing terminal independently before proceeding.

Use the retained deferred attempt ID to plan a fresh directory. Have the custodian independently pin a canonical schema 1 `split-retry` decision containing the reservation `identity`, current `head_sha256`, `work`, predecessor `attempt`, its `evidence_sha256`, independent `approver`, `remaining_ms` and `grant`. Compute remaining milliseconds from the cumulative reservation limit less all charges. Use the new Plan command and config digests and the approved `max_seconds` for the grant. The scientific workload must stay fixed.

```powershell
$fresh = Join-Path $runRoot "$workId.retry-$deferredAttempt"
& $launcher @common -Mode Plan -WorkId $workId -RunPath $fresh -Config $operatorConfig -BudgetSeconds $approvedSeconds
# After receiving the independent decision and digest
& $launcher @common -Mode AuthorizeRetry -WorkId $workId -Bundle $retryDecision -TrustedDigest $retryDigest
if ($LASTEXITCODE -ne 0) { throw 'Check the prior receipt, current head and remaining allowance.' }
# Independently retain the new head and refresh SideConfig before this invocation
& $launcher @common -Mode Run -WorkId $workId -RunPath $fresh -Config $operatorConfig -BudgetSeconds $approvedSeconds
```

`Prepare` hashes assigned local files and lists missing assets. `-DownloadAssets -Config $operatorConfig` requires the independent side authorization and the approved UTC window. It can fetch pinned ordinary public source documents and releases in the setup allowlist. Stage trained model and index bytes, restricted materials and datasets containing evaluation queries or truth through the repository acquisition and review procedures. Read the data terms for each project. [Acquisition runbook](acquisition-runbook.md)

```powershell
& $launcher @common -Mode Verify -Profile final-campaign-v1 -Phase A -WorkId $verifyAId `
    -Config $operatorConfig -SessionPath $phaseASessions -SessionDigest $phaseADigests -Destination $phaseAReceipt
& $launcher @common -Mode Verify -Profile final-campaign-v1 -Phase B -WorkId $verifyBId `
    -Config $operatorConfig -SessionPath $phaseBSessions -SessionDigest $phaseBDigests `
    -Bundle $phaseAReceipt -TrustedDigest $phaseAPin -Destination $phaseBReceipt
& $launcher @common -Mode Request -Profile final-campaign-v1 -Phase D -WorkId $pairedCaptureId `
    -Config $operatorConfig -RunPath $pairedRun -BudgetSeconds $approvedSeconds -Destination $newApprovalRequest
& $launcher @common -Mode InitializeAnchor -Profile final-campaign-v1 -Phase D -WorkId $pairedCaptureId `
    -Config $operatorConfig -RunPath $pairedRun
& $launcher @common -Mode Run -Profile final-campaign-v1 -Phase D -WorkId $pairedCaptureId `
    -Config $operatorConfig -RunPath $pairedRun -BudgetSeconds $approvedSeconds -PeerReceipt $peerCheckpoint -EnableFinalMeasurement
```

Add `-EnableFiveHour` only for an explicitly authorized qualification allowance above 900 seconds. A targeted qualification can return exit 3 even when the selected work verifies. For Phase D use the required side attestation, the latest inner paired anchor head in the private operator config and the separately retained split reservation head in the side config. The private config may use a placeholder truth filename for the capture. Keep the actual registered truth with the independent custodian. For named C, E, F and G select the exact `-Phase` and `-Operation`, use the original operation's request and retain its separate custody files. [Crossed registration](paired-registration.md) · [Final campaign runbook](final-benchmark-runbook.md)

```powershell
# Request stop from a separate terminal on the same VM.
& $launcher @common -Mode Stop -WorkId $workId -RunPath $allocatedRunPath
# After cleanup verification, retain the watchdog receipt and refresh the independently pinned heads.
& $launcher @common -Mode Resume -WorkId $pairedCaptureId -RunPath $pairedRun -Config $operatorConfig `
    -TrustedDigest $watchdogPin -BudgetSeconds $remainingApprovedSeconds -PeerReceipt $peerCheckpoint -EnableFinalMeasurement
& $launcher @common -Mode Export -Profile final-campaign-v1 -Phase D -WorkId $pairedCaptureId `
    -Config $operatorConfig -RunPath $pairedRun -Destination $restrictedSideArchive -StorageBytes $authorizedArchiveCap
```

Resume Phase D only after an interrupted terminal. Use its `watchdog_sha256` for `$watchdogPin` and its `inner_head` for `paired.execution_anchor_sha256`. Retain every prior watchdog file, session and anchor event. Verification matches each pair by reservation digest and checks the checkpoint order, cleanup and timing. A missing inner terminal or unverified cleanup leaves the attempt unresolved. Keep the reservation and investigate before any further execution. Combined host totals include earlier attempts. Check `unknown_timings` before interpreting active time.

Measure each `paired-study/<block>` on the executing installation. Bind its full host profile, exact ordered block, registration digest and mounted output, temporary and custody volumes. Include cold startup separately. A worker that reaches a verified block boundary without enough time or storage records the shortfall in `executions/<session>.deferred`. Preserve the completed blocks when resuming.

The archive cap covers uncompressed member bytes. When the default 2 GiB is insufficient, use the reported `-StorageBytes` value only within approved capacity. The capture return gives the compressed file size in `archive_bytes` and the extracted payload in `restore_bytes`. Budget both if they coexist, plus separate backup and filesystem headroom.

## Independent custodian

Use `SealSide` to derive a side manifest and its verification archive from the independently retained reservation head and original artifacts. Pass `-Destination $sideManifest -Bundle $sideVerificationArchive` and, on each participating Phase D host, `-CaptureArchive $restrictedSideArchive`. Retain the manifest, archive and head digests independently. The closure also pins the parent grid and each participating capture archive, approval and inner checkpoint. Use terminal partial closure only with independent authorization. Keep all artifacts and protected truth in restricted storage.

```powershell
$receipts = @($sideManifestA, $sideManifestB)
$receiptPins = @($sideManifestPinA, $sideManifestPinB)
$verificationArchives = @($sideVerificationArchiveA, $sideVerificationArchiveB)
$sideHeads = @($sideHeadA, $sideHeadB)
.\Run-PrimaAct-B.ps1 -ControllerPython $controller -Mode Reconcile -SplitPlan $planA `
    -SplitDigest $trustedSplitDigest -SessionPath $receipts -SessionDigest $receiptPins `
    -VerificationArchive $verificationArchives -SideHeadDigest $sideHeads -Destination $newCombinedIndex
.\Run-PrimaAct-A.ps1 -ControllerPython $controller -Mode Reconcile -SplitPlan $planA `
    -SplitDigest $trustedSplitDigest -SessionPath $receipts -SessionDigest $receiptPins -CaptureClosure $closure `
    -VerificationArchive $verificationArchives -SideHeadDigest $sideHeads `
    -CaptureClosureDigest $closurePin -CaptureArchive @($archiveA, $archiveB) -PublicSchedule $pairedPublic `
    -Registration $pairedRegistration -Truth $restrictedTruth -RestrictedDestination $newRestrictedScore `
    -Destination $newIndependentIndex -StorageBytes $authorizedReplayCap
```

Run protected scoring on an installation distinct from A and B. Use a single capture archive for a whole study. Return Phase H's portable index, signed release decision and approved exhibits through the original custody procedures. Reconciliation retains work and offer states, per-side elapsed intervals and the original offer denominator. A combined live makespan requires independently comparable clocks. Methods requiring underlying observations remain unavailable where no verified evidence supports them.

## Local baseline

Starting commit `0ae7240b2e088806a0627515438824a51f795f29`, tree `89282e36dd51df500765e31d5859e54f8f0d5989`. Launcher SHA-256 values measured before edits are below.

| Launcher | SHA-256 |
| --- | --- |
| `Run-PrimaAct.ps1` | `f2386bfcd7c9406ae87fad6781e49b66d9da00553415474ead5859bfb9bc6746` |
| `Run-Benchmarks.ps1` | `82fa8db8970b4ef678581a4e8484ee8b6216c05c1a3284b05611f70f9b3dd36c` |
| `Run-QuickBenchmarks.ps1` | `a4e7d88248b66d59d76669754aa7dd802fbd57157377741395621d7be3b6bc26` |
