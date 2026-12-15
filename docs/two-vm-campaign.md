# Two-VM campaign

Start new hosts with [short VM qualification](vm-qualification.md) before preparing the production allocation.

`Run-PrimaAct-A.ps1` and `Run-PrimaAct-B.ps1` use the existing Windows controller and watchdog. One VM owns each scientific unit. The shared plan lists repeated host checks as prerequisites. Keep one private output root and independently held custody chain per VM.

The [earlier repair handoff](two-vm-repair-verification.md) records historical tests. Use the commands here on the published main SHA. Live execution uses contract 11. Rebuild and independently approve earlier split plans before attempting to run them.

Use `split_sources.certificate_frame(grid)` for each public certificate grid and `calibration_frame(path)` for the protected custodian's public-only schedule. The latter requires 512 disjoint groups in seed 29 order. For wire parity use the three corpus names hashed in cap order, each with seed 17, order `["wire-batches-top100"]` and the three ordered query ID hashes from the wire protocol. For rehearsal use the single public block ID, seed 17, the registered shuffled order and one offer ID. The independent audit compares those projections to the restored grids.

Review the compiler's `outside_command` omissions with the custodian. Put the exact reported axis-to-values map in the corresponding source entry only for approved exclusions. These remain visible in `uncovered`. A scoped estimate includes only the selected commands. It cannot establish full variant parity. B01 shares B00's fixture receipt. Its historical evaluation variants remain separate.

For named operations compute the source pin with `split_sources.named_input_pin(name, binding)` from the public input commitments and parameters of `protected_operation_binding`. Omit pending pilot, calibration and race outputs for historical freeze and the resulting registration for historical primary. The separate confirmation decision for each step still requires the exact complete preflight hash once those bytes exist.

Each host verifies Phase B after its own Phase A and all its assigned development work. Eligibility waits for both Phase B reports. Calibration and dependent captures therefore move later when either host runs slowly. Forecasts assume independent decisions arrive at the modeled times. Additional operator waits can increase billed wall time.

## Choosing a scoped budget

Supply measured costs at their original values. BuildSplit adds 20% to each task's startup, work, audit, cleanup, export and reservation times on both hosts. Inventory shows `task_seconds` by side, rounded up to whole seconds for dispatch. Phase D sums the assigned reservations into one capture per owner. Count that total once. Keep B01 shared with B00. Recheck both hosts' capacity including whole-second rounding and peer waits before seeking approval.

For a fresh Run use at least the larger of `task_seconds` for your side and the scoped qualification Plan's `budget.minimum_seconds`. The split controller increases the qualification stage allowance by 20% once (B02 goes from 5,400 to 6,480 seconds). The quote also includes observed setup, 15 seconds for dispatch, the recalculated finalization reserve and up to 1.25 seconds for watchdog sealing and job cleanup. B03 goes from 30 to 36 seconds of work. With 750 ms of setup its total minimum rises from 52 to 58 seconds. Allow for slower host checks and asset hashing on Run. The controller recalculates before reservation.

For named operations and D, obtain approved wall times covering the displayed minimum before execution. A short grant, registered cap or provider window requires independent review. The margin cannot extend any of them. A queue shares one deadline and Resume retains prior charges. Scientific deadlines, inner protocol limits and the separate short VM demonstration stay unchanged.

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

Use Windows PowerShell 5.1 in C:\prima-act on each installation. The [launch checklist](launch-checklist.md) covers provisioning and input custody. Unless stated otherwise expect exit 0 and the named JSON file or stdout record. Check $LASTEXITCODE immediately after each native or wrapper command. Stop on any unexpected status, missing field or hash difference. Keep all input versions, stdout, stderr and artifacts in private storage. Treat every destination as new. Use individual commands at the indicated checkpoints.

In each new shell select exactly one role block and then load the common variables. Each role has a private D:\Campaign. The custodian can run planning tools through A without becoming an execution host.

VM A

```powershell
$side = 'A'
$launcher = '.\Run-PrimaAct-A.ps1'
```

VM B

```powershell
$side = 'B'
$launcher = '.\Run-PrimaAct-B.ps1'
```

Independent custodian

```powershell
$side = 'Verifier'
$launcher = '.\Run-PrimaAct-A.ps1'
```

All roles

```powershell
Set-Location C:\prima-act
$private = 'D:\Campaign'
$controller = (Resolve-Path .venv\Scripts\python.exe).Path
$env:PYTHONPATH = "$PWD\src"
$env:Path = "C:\msys64\ucrt64\bin;$env:Path"
$operatorConfig = Join-Path $private 'operator.json'
$sideConfig = Join-Path $private "$side-side.json"
$planPath = Join-Path $private 'split.json'
$pairedPublic = Join-Path $private 'public.json'
$pairedRegistration = Join-Path $private 'registration.json'
$phaseAReceipt = Join-Path $private 'phase-A.json'
$phaseBReceipt = Join-Path $private 'phase-B.json'
```

### Safe preview

Expect MISSING_INPUTS and no authorization. Keep the missing list for both owners. Never initialize from the preview.

Use the pinned Windows controller and separately staged local inputs. The provisional example uses public roster facts and leaves comparable VM data empty. The synthetic tests generate deliberately invented plans, profiles, executions and closures in isolated roots.

```powershell
$controller = (Resolve-Path .venv/Scripts/python.exe).Path
$env:PYTHONPATH = (Resolve-Path src).Path

$preview = Join-Path $private 'provisional.json'
& $launcher -ControllerPython $controller -Mode BuildSplit `
    -SplitInputs .\configs\two-vm-provisional.example.json -Destination $preview
$candidate = Get-Content -Raw -LiteralPath $preview | ConvertFrom-Json
$candidate.feasibility.status
$candidate.feasibility.missing
```

For each VM collect the controller and native build receipts as described in the original operations guide. Run the short worker profile in the separately approved window. Use observed footprint, trace and network measurements from comparable operations. Keep all path-bearing outputs private. [Campaign operations](campaign-operations.md) · [Goal 1 profiling examples](final-local-touchups.md)

```powershell
$setupReceipt = Read-Host 'Absolute path to local readiness.json'
$ready = Get-Content -Raw -LiteralPath $setupReceipt | ConvertFrom-Json
$workerPython = $ready.worker.executable
$models = $ready.inputs.model
$library = $ready.native_library
$datasetRoot = 'D:\Cache'
$profileDirectory = Join-Path $private 'profile'
$privateStorageMeasurement = Join-Path $private 'storage-input.json'
$measuredStorage = Join-Path $private 'storage.json'
$assetBill = Join-Path $private 'bill.json'
& $controller tools/configure_campaign.py --schema
& $controller tools/configure_campaign.py --setup-receipt $setupReceipt --out $operatorConfig
& $controller -m prima_act.benchmarks.paired_registration profile --worker-python $workerPython `
    --models $models --library $library --device cuda --out $profileDirectory
& $controller tools/cloud_storage.py --config $privateStorageMeasurement --out $measuredStorage
& $controller tools/final_asset_bill.py --data $datasetRoot `
    --release benchmark-readiness/20261205-final-engineering --out $assetBill
```

The operator prepares storage-input.json before cloud_storage.py. Use schema 1, integer boot_gib, data_gib, temporary_peak_bytes, planned_cells, attempts_per_cell, backup_copies and headroom_bytes. Under roots supply unique_asset_bytes, expanded_asset_bytes, build_environment_bytes, index_bytes and archive_and_export_bytes, each mapping unique labels to nonoverlapping materialized paths. Put representative per-cell trace paths under trace_samples by label. Inspect storage.json and bill.json for missing assets and undercapacity.

The generated operator.json covers fixtures. Use the printed schema and [example](../configs/operator-qualification.example.json) for actual route groups, provider_stop_utc, resource measurements and final_operations. Include paired.worker_python, models, library and device even for host verification of qualification jobs. For D include the exact public, registration, execution_anchor and attestation settings in [campaign operations](campaign-operations.md). Keep truth with the verifier. Every profile/profile.json must come from its target installation. The independent registrar builds public.json and registration.json per [paired registration](paired-registration.md) from reviewed histories, design, profile and private truth. Return the public files with their independent hashes, never the truth.

The owner obtains comparable operation measurements in separately approved profiling windows, retaining process-tree clocks, workload and input pins, worker calls, volume high-water marks, transfer rates, cold and warm costs, attempts and receipts per eligible host. No command here creates missing historical licenses, eligible histories, approved profiles, measured costs, oracle judgments, storage quotas, resource profiles or attestations. Stop while these are unavailable. A short sample cannot price a campaign.

### Compile the roster

Start with the provisional JSON above and remove the `work` field. Supply the measured profiles and asset declarations in that template. Keep the redacted source manifest separately under independent custody. The following command writes a new private input file and prints any missing evidence. A successful compile can still have missing evidence.

```powershell
$retainedSourceDigest = Read-Host 'Independent canonical reviewed-sources.json SHA-256'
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
& $launcher @compile
```

Use canonical JSON digests from `split_inventory.hash_json`. The source manifest's `assets` map binds each content hash to `declaration_sha256` over the entire asset row, `license_sha256` and `measurement_sha256`. For each BEIR zip, hash the catalog license string and use the source digest over the ordered list of catalog name, method, upstream checksum and provenance. The priced index depends on the corresponding release and model.

Other source keys are inventory labels. Each value records `exposure` equal to the reviewed scope, `assets` as content hashes, optional `eligible` owners and `observations` keyed by eligible side. Every observation carries its measured `profile_sha256`, `receipt_sha256` and integer `costs` from `split_balance.COST_FIELDS`. Keep the original measurement receipts for independent comparison. Include the reviewed `operation_sha256` for nonreplicated routes and named operations.

For scheduled comparisons supply `frame` as ordered blocks with a group digest, integer seed, arm names in `order` and the ordered list of demand digests in `demands`. Preserve repetitions. Each arm receives the intact block. The compiler derives the registered paired grid and both BEIR timing protocols directly. For B02 put the result of `split_sources.pilot_source` on the baseline `development.public.json` path in the template's `pilot_source` field. Include that public file's digest among B02 assets. The last two blocks retain the pilot's measured fixed-policy selection rule.

Review the generated inputs independently and retain their canonical digest. Use the frozen Phase D public schedule and registration. Build with identical bytes on both sides before any scientific exposures. Keep schedules containing identities or prompts in restricted storage.

```powershell
$independentlyRetainedCanonicalInputDigest = Read-Host 'Approved canonical compiled-inputs.json SHA-256'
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
& $launcher @frozen -Destination $planPath | Out-Null
if ($LASTEXITCODE) { throw 'Build failed' }
Get-FileHash -LiteralPath $planPath
$plan = Get-Content -Raw -LiteralPath $planPath | ConvertFrom-Json
$plan.feasibility.status
$plan.feasibility.deltas
$plan.feasibility.forecast.hosts
$plan.gates
$plan.paired_approval_request
```

Exchange both file hashes and embedded plan.digest values independently. Require identical bytes and pins. Check source revision and tree, execution_contract 11, verified input pin, empty gates, feasible assignments, deltas and coverage. Regenerate from scratch on changed source, schedules, grants affecting inputs or costs. Never rewrite old grids or receipts.

For the 14 V2 panels retain seed 17 plus stress level (otherwise zero) plus zero-based block index. Core uses 17–19, gate 17–21 and corpus 17–18. Stress has one block per level at 17–22. Use the original public grids, including rotated core, reversed orders and metadata/authority controls. Reject changed offer identities. B02 has 21 blocks of three offers. Six timing sweeps each have 18 projected and nine timed queries per required arm. Keep all nine rehearsal arms, linked transfer histories and connected D components intact. Reconcile the 45 qualification families and 15 named operations against the roster and variant_inventory. Count replicas per host and shared B01 once. Explain exclusions, conditional G, pending and uncovered variants explicitly. Never claim full coverage from a scoped plan.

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

Obtain the exact numeric field lists and the profile commitments on each operator host. Use nonnegative integers in the named units. Bind authorization_sha256 to the independent project authorization, profile_sha256 to raw profile.json, identity_sha256 to its host installation and campaign_host_sha256 to the printed campaign hash.

```powershell
& $controller -c "from prima_act.benchmarks.split_balance import HOST_FIELDS,ASSET_FIELDS,COST_FIELDS,METRICS; print(HOST_FIELDS,ASSET_FIELDS,COST_FIELDS,METRICS)"
& $controller -c "import sys,pathlib; from prima_act.wire import read_json; from prima_act.benchmarks.split_inventory import hash_json; from prima_act.benchmarks.campaign import merge_identity; h=read_json(pathlib.Path(sys.argv[1]).read_bytes())['host']; print(h['installation_sha256'],merge_identity(pathlib.Path.cwd())['host_sha256'],hash_json({k:h[k] for k in ('assets','controller','worker','device','runtime_environment','tokenizer_sha256')}))" (Join-Path $private 'profile\profile.json')
```

Use whole for one pinned host or two-host-candidate for a new unapproved registration with two nonempty views. Do not reinterpret an old approval. Use node_limit 1–1000000 and only independently justified tolerance_ppm for all five metrics. Rebuild after changes. A search limit proves no optimality. No placement or an over-budget transfer requires different approved capacity.

## VM A and VM B

`-ProgressMode Auto` draws two bars in an interactive console. `Plain` writes text snapshots and `Off` leaves JSON on stdout for scripts. `-FullTimetable` expands the console table. Inventory, Plan and Status JSON include `timetable.rows` with stable global and side numbers, Phase D component numbers and the full work IDs. Use `-Mode Status -Watch` in a second terminal on either VM. Ending the watcher leaves the watchdog running. Check whether the side head reported in Status has been independently retained.

For a queue submission omit `-WorkId` and supply your authorized filters with `-Route`, `-Profile`, `-Phase` or `-Operation` as applicable. The invocation has one wall budget. The next dispatch pauses when it needs a fresh independently retained head, exact operation approval or receipt. A direct `-WorkId` remains scoped to one timed job. Treat a targeted exit 3 together with its verified terminal state.

### Start a side or reopen a shell

After the role and common blocks above, load the independently retained plan and current side file. In a fresh study start with schema 1, binding from Inventory, run_root (new absolute directory), custody (empty external directory created by the custodian), profile_path pointing to profile/profile.json and assets mapping assigned SHA-256 keys to local files. See the [shape example](../configs/two-vm-synthetic-side.example.json). Use D:\Campaign\A-side.json on A and D:\Campaign\B-side.json on B. Store new versions separately whenever the current file changes.

```powershell
$trustedSplitDigest = Read-Host 'Independent plan digest'
$common = @{ControllerPython=$controller; SplitPlan=$planPath; SplitDigest=$trustedSplitDigest; SideConfig=$sideConfig}
$inventory = & $launcher @common -Mode Inventory -FullTimetable | ConvertFrom-Json
if ($LASTEXITCODE -or $inventory.gates) { throw 'No executable assignment' }
$inventory.binding
$inventory.timetable.rows
```

Create or load the side file. Each operator supplies path pins to the custodian. Prepare must return ready true. The owner checks each mapped file and cache entry. For a reboot inspect Status before any further execution. Never initialize again.

```powershell
$local = Get-Content -Raw -LiteralPath $sideConfig | ConvertFrom-Json
$runRoot = $local.run_root
& $controller -c "import pathlib,sys; from prima_act.benchmarks.named_custody import path_pin; print([path_pin(pathlib.Path(p)) for p in sys.argv[1:]])" $runRoot $local.custody
$newPreparationReceipt = Read-Host 'New private preparation JSON path'
& $launcher @common -Mode Prepare -Destination $newPreparationReceipt
```

For each assigned executable qualification row, quote the scoped Plan below before allocation. Use its full ID from timetable.rows, ignoring aliases. The custodian compares both operators' proposals to the measured input commitments and sets max_seconds within the authorized window. After a reboot use the approved attempt path instead of computing a new one if a retry was authorized.

```powershell
$workId = Read-Host 'Assigned qualification WorkId'
$approvedSeconds = [int](Read-Host 'Reviewed wall seconds')
$allocatedRunPath = Join-Path $runRoot $workId
$job = @{Profile='qualification-v3'; WorkId=$workId; Config=$operatorConfig; RunPath=$allocatedRunPath}
& $launcher @common @job -Mode Plan -BudgetSeconds $approvedSeconds
```

The independent custodian supplies allocation.json as specified above. Store its path and raw pin in the side file. The custodian computes the expected genesis from each binding and the verified allocation pin. Both sides must agree with this calculation before writing head_sha256.

```powershell
& $controller -c "import sys,pathlib; from prima_act.wire import read_json; from prima_act.benchmarks.split_receipts import Reservations; from prima_act.benchmarks.split_inventory import hash_json; s=read_json(pathlib.Path(sys.argv[1]).read_bytes()); print(hash_json(Reservations.genesis(dict(s['binding'],allocation_sha256=s['allocation_sha256']))))" $sideConfig
```

Only after the independently retained genesis is in the side file, initialize once. Expect sequence 0, kind genesis. Compare custody\000000000.json to the reviewed pin.

```powershell
& $launcher @common -Mode InitializeAnchor
```

### A and B qualification jobs

Both hosts run their local prerequisites concurrently with one job per host. VM letters identify installations. Phases A through H identify dependencies. Run one authorized qualification job from the scoped block at a time. For an allowance above 900 seconds use the explicit owner approval and enable switch. Recheck Plan at dispatch. Use a second shell for Status after loading role, common and inventory variables.

```powershell
$enable = @{}
if ($approvedSeconds -gt 900) { $enable.EnableFiveHour = $true }
& $launcher @common @job @enable -Mode Run -BudgetSeconds $approvedSeconds -ProgressMode Plain -FullTimetable
$runExit = $LASTEXITCODE
```

```powershell
& $launcher @common -Mode Status -Watch -FullTimetable
```

After every reservation, terminal, retry, resolution or decision, the custodian verifies the next numbered event, prior reference, identity and raw file digest and retains the history independently. The operator updates head_sha256 in the next side config from that channel. Never copy an unverified display head. Archive stdout as separate JSON lines. Expect reserved then complete for success. Check the terminal even on exit 3. Run verification only after receiving the corresponding status pin.

```powershell
$statusDigest = Read-Host 'Independent status.json SHA-256'
& $launcher @common -Mode Verify -WorkId $workId -RunPath $allocatedRunPath -TrustedDigest $statusDigest
```

A worked synthetic example uses [the offline wrapper test](../tests/test_split_display.py). From a prepared Windows checkout run the command below. It assigns a synthetic B02 job, reads 8/21 sealed blocks with queue 0/1, finishes with child exit 3, verifies the hash-bound result and seals both returns. The only row is complete, so no further job is ready. In the full roster, completing B00 also accounts for B01. Select the assigned B03 ID next if ready, then the remaining local checks. After verify:A, an assigned B02 may start. A counter never grants readiness. Unknown totals, stalled rates and restarted clocks can leave ETA unavailable.

```powershell
& $controller -m pytest -q tests/test_split_display.py -k wrappers_run_watch
```

### Phase handoffs

| Phase | Responsible party and next checkpoint |
|---|---|
| A | Each host completes B00/B01, B03, cloud target and private replay. Verify its own sessions and pin phase-A.json |
| B | Each executes assigned development routes after local A. Verify locally against A and exchange both reports. Eligibility waits for the slower host |
| C | Independent eligibility decision on all four reports. The assigned owner (A by default) obtains the named protected-calibration grant and returns a verified manifest. Require 512 distinct disjoint groups and the registered one-sided 95% harm upper bound at most 1%. Keep Full100 on failure. No promotion from diagnostics |
| D | After accepted calibration and exact requests, execute whole study on its pinned host or both approved views. Keep the original global grid. Independent closure and scoring follow returns |
| E | Assigned owners run approved B09, B10, B11 secondary work after C |
| F | Assigned owners run approved B04 corpora, B05, B05-MuSiQue, B08a domains, B08b and B12 after C. Keep matched groups together |
| G | Only with separate confirmation scope and decision. Same owner freezes historical registration then runs historical-primary once eligible |
| H | A coordinates release inventory. Independent installation reproduces, reviews and decides release. Inventory and decision rows are bookkeeping, not timed Run jobs |

To verify A then B use the applicable block below as soon as that phase finishes. Each operator creates a private sessions-A.json or sessions-B.json array of objects with path (local run directory) and sha256 (independent status.json digest), one per applicable verified session, including timing runs separately in B. Keep both ordered lists. Expect local-build-reproduced then development-evidence-audited. Store path and raw sha256 under phase_receipts.A then B. Do not proceed past a missing assigned route.

```powershell
function Get-AssignmentId([string]$Label) {
    $ids = @($inventory.units.PSObject.Properties | Where-Object { $_.Value.label -eq $Label })
    if ($ids.Count -ne 1) { throw 'Expected exactly one assigned row' }
    $ids[0].Name
}
$verifyAId = Get-AssignmentId 'verify:A'
$verifyBId = Get-AssignmentId 'verify:B'
$rowsA = Get-Content -Raw (Join-Path $private 'sessions-A.json') | ConvertFrom-Json
$phaseASessions = @($rowsA.path)
$phaseADigests = @($rowsA.sha256)
& $launcher @common -Mode Verify -Profile final-campaign-v1 -Phase A -WorkId $verifyAId -Config $operatorConfig -SessionPath $phaseASessions -SessionDigest $phaseADigests -Destination $phaseAReceipt
```

```powershell
$rowsB = Get-Content -Raw (Join-Path $private 'sessions-B.json') | ConvertFrom-Json
$phaseBSessions = @($rowsB.path)
$phaseBDigests = @($rowsB.sha256)
$phaseAPin = Read-Host 'Independent local phase-A.json SHA-256'
& $launcher @common -Mode Verify -Profile final-campaign-v1 -Phase B -WorkId $verifyBId -Config $operatorConfig -SessionPath $phaseBSessions -SessionDigest $phaseBDigests -Bundle $phaseAReceipt -TrustedDigest $phaseAPin -Destination $phaseBReceipt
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
$decisionFile = Read-Host 'Approved canonical decision path'
$decisionDigest = Read-Host 'Trusted decision digest'
$priorHeadA = Read-Host 'Pre-decision A head'
$priorHeadB = Read-Host 'Pre-decision B head'
$newDecisionReceipt = Read-Host 'New private receipt path'
$peerArgs = @{}
$calibrationOwner = Read-Host 'Calibration owner A or B from the approved plan'
if ($side -ne $calibrationOwner -and (Get-Content -Raw $decisionFile | ConvertFrom-Json).kind -eq 'calibration') {
    $peerArgs.PeerReceipt = Read-Host 'Pinned calibration owner manifest path'
}
& $launcher @common @peerArgs -Mode ApplyDecision -Bundle $decisionFile -TrustedDigest $decisionDigest `
    -SideHeadDigest @($priorHeadA, $priorHeadB) -Destination $newDecisionReceipt
if ($LASTEXITCODE -ne 0) { throw 'Decision was not retained. Check custody before proceeding.' }
```

Independently retain each returned `head_sha256` and refresh the side config. Reconciliation requires the same allocation and ordered decisions in both archives. Never replace an earlier reservation or approval to align the sides.

### Retrying a verified pre-dispatch deferral

Check the terminal state as well as the exit code. A targeted exit 3 can already be complete. Only a verified `deferred` qualification attempt with a clean watchdog, intact status and no evidence of dispatch can receive a fresh retry. Keep all earlier directories, clocks and charges. For interrupted work use the existing checkpoint and Resume. Resolve a missing terminal independently before proceeding.

Use the retained deferred attempt ID to plan a fresh directory. Have the custodian independently pin a canonical schema 1 `split-retry` decision containing the reservation `identity`, current `head_sha256`, `work`, predecessor `attempt`, its `evidence_sha256`, independent `approver`, `remaining_ms` and `grant`. Compute remaining milliseconds from the cumulative reservation limit less all charges. Use the new Plan command and config digests and the approved `max_seconds` for the grant. The scientific workload must stay fixed.

```powershell
$deferredAttempt = Read-Host 'Verified deferred attempt ID'
$fresh = Join-Path $runRoot "$workId.retry-$deferredAttempt"
& $launcher @common -Mode Plan -WorkId $workId -RunPath $fresh -Config $operatorConfig -BudgetSeconds $approvedSeconds
$retryDecision = Read-Host 'Approved retry file'
$retryDigest = Read-Host 'Independent retry digest'
& $launcher @common -Mode AuthorizeRetry -WorkId $workId -Bundle $retryDecision -TrustedDigest $retryDigest
if ($LASTEXITCODE -ne 0) { throw 'Check the prior receipt, current head and remaining allowance.' }
# Independently retain the new head and refresh SideConfig before this invocation
& $launcher @common @enable -Mode Run -WorkId $workId -RunPath $fresh -Config $operatorConfig -BudgetSeconds $approvedSeconds
```

`Prepare` hashes assigned local files and lists missing assets. `-DownloadAssets -Config $operatorConfig` requires the independent side authorization and the approved UTC window. It can fetch pinned ordinary public source documents and releases in the setup allowlist. Stage trained model and index bytes, restricted materials and datasets containing evaluation queries or truth through the repository acquisition and review procedures. Read the data terms for each project. [Acquisition runbook](acquisition-runbook.md)

### Protected work

On each assigned host, create a pending request before asking for a grant. Send it to the independent approver. Install the exact attestation and pin, quote Plan again and apply the relevant decision above. No grants can be inferred from a pending request. For named C, E, F and G use the operation entry and required fields in [approved_campaign.py](../src/prima_act/benchmarks/approved_campaign.py). Include private custody and measured resource records per [named operations](campaign-operations.md#named-protected-operations). For a cross-host dependency set peer_sha256 in the side file to the independently verified manifest pin and supply its path. For purely local prerequisites leave the peer argument absent.

```powershell
$namedId = Read-Host 'Assigned named operation WorkId'
$unit = $inventory.units.$namedId
$named = @{WorkId=$namedId; Profile='final-campaign-v1'; Phase=$unit.phase; Operation=$unit.operation; Config=$operatorConfig}
$namedRun = Join-Path $runRoot $namedId
$seconds = [int](Read-Host 'Authorized named wall cap')
$request = Read-Host 'New request JSON path'
& $launcher @common @named -Mode Request -RunPath $namedRun -BudgetSeconds $seconds -Destination $request
```

```powershell
& $launcher @common @named -Mode Plan -RunPath $namedRun -BudgetSeconds $seconds
```

After approval and decision retention only, expect reserved then complete. Verify the original status before export. For calibration return a SealSide checkpoint to the peer before applying calibration.

```powershell
$dependency = @{}
if ((Read-Host 'Does this operation depend on work on the peer? y/n') -eq 'y') {
    $dependency.PeerReceipt = Read-Host 'Pinned peer manifest path'
}
& $launcher @common @named @dependency -Mode Run -RunPath $namedRun -BudgetSeconds $seconds -EnableFinalMeasurement
```

```powershell
& $launcher @common @named -Mode Verify -RunPath $namedRun
$namedPin = Read-Host 'Verified named status digest'
$namedZip = Read-Host 'New restricted ZIP path'
& $launcher @common @named -Mode Export -RunPath $namedRun -TrustedDigest $namedPin -Destination $namedZip
```

For Phase D, use the assigned capture ID and the complete registered view. Request both exact scopes before sharding. Use the whole registration wall for a whole study.

```powershell
$pairedCaptureId = Read-Host 'Assigned capture WorkId'
$pairedRun = Join-Path $runRoot $pairedCaptureId
$approvedSeconds = [int](Read-Host 'Approved capture wall seconds')
$newApprovalRequest = Read-Host 'New D request JSON path'
$peerCheckpoint = Read-Host 'Independently pinned peer manifest path'
& $launcher @common -Mode Request -Profile final-campaign-v1 -Phase D -WorkId $pairedCaptureId `
    -Config $operatorConfig -RunPath $pairedRun -BudgetSeconds $approvedSeconds -Destination $newApprovalRequest
```

Install both independently approved attestations where applicable. Rerun the request command with Plan and a new destination. Use the resulting commitments for the downstream grant. Apply it on both hosts before execution. Initialize the D anchor once.

```powershell
& $launcher @common -Mode InitializeAnchor -Profile final-campaign-v1 -Phase D -WorkId $pairedCaptureId `
    -Config $operatorConfig -RunPath $pairedRun
```

Retain the new inner head independently in paired.execution_anchor_sha256 before Run.

```powershell
& $launcher @common -Mode Run -Profile final-campaign-v1 -Phase D -WorkId $pairedCaptureId `
    -Config $operatorConfig -RunPath $pairedRun -BudgetSeconds $approvedSeconds -PeerReceipt $peerCheckpoint -EnableFinalMeasurement
```

Add `-EnableFiveHour` only for an explicitly authorized qualification allowance above 900 seconds. A targeted qualification can return exit 3 even when the selected work verifies. For Phase D use the required side attestation, the latest inner paired anchor head in the private operator config and the separately retained split reservation head in the side config. The private config may use a placeholder truth filename for the capture. Keep the actual registered truth with the independent custodian. For named C, E, F and G select the exact `-Phase` and `-Operation`, use the original operation's request and retain its separate custody files. [Crossed registration](paired-registration.md) · [Final campaign runbook](final-benchmark-runbook.md)

### Recovery and return

| Observation | Action |
|---|---|
| Complete including targeted exit 3 | Verify and advance once |
| Deferred before reservation | Requote within authorized time. No attempt to retry |
| Verified deferred terminal | Obtain fresh retry grant as above. Retain all charges and directories |
| Interrupted or 124 | Check zero survivors, watchdog and external heads. Resume only supported checkpoints with remaining budget |
| Missing terminal | Leave charged and unresolved until independently resolved. Never infer no exposure from exit code |
| Failed worker, missing artifacts or exit 1 | Preserve logs. Investigate and obtain new authority where permitted. Named operations have no Resume |
| Stale pin, wrong owner or exit 2 | Stop and compare originals with custodian. Never edit receipts |
| Disk pressure, expired window or peer wait | Stop at a safe boundary, verify cleanup, back up and shut down. Restore capacity or secure a new window before restart |

After reboot rebuild role, common, inventory, paths and selected job variables only. Remount original paths, check UTC and Status and confirm retained heads. Use one applicable command at a time. To stop D substitute its ID and path. For orphan resolution obtain schema 1 kind split-orphan-resolution with binding, work, attempt, head_sha256 and original watchdog_sha256. Verify returned state before advancing.

```powershell
# Request stop from a separate terminal on the same VM.
& $launcher @common -Mode Stop -WorkId $workId -RunPath $allocatedRunPath
```

```powershell
$orphan = Read-Host 'Independent orphan resolution file'
$orphanPin = Read-Host 'Trusted resolution digest'
& $launcher @common @job -Mode ResolveOrphan -Bundle $orphan -TrustedDigest $orphanPin
```

For interrupted qualification restore the enable switch for the original allowance if needed.

```powershell
$watchdogPin = Read-Host 'Independent interrupted watchdog SHA-256'
$remainingApprovedSeconds = [int](Read-Host 'Approved remaining seconds')
& $launcher @common @job @enable -Mode Resume -TrustedDigest $watchdogPin -BudgetSeconds $remainingApprovedSeconds
```

For interrupted D only

```powershell
$watchdogPin = Read-Host 'Independent D watchdog SHA-256'
$remainingApprovedSeconds = [int](Read-Host 'Approved remaining D seconds')
& $launcher @common -Mode Resume -Profile final-campaign-v1 -Phase D -WorkId $pairedCaptureId -RunPath $pairedRun -Config $operatorConfig `
    -TrustedDigest $watchdogPin -BudgetSeconds $remainingApprovedSeconds -PeerReceipt $peerCheckpoint -EnableFinalMeasurement
```

After terminal capture verify the D session and export privately on each participating side.

```powershell
$restrictedSideArchive = Join-Path $private "$side-capture.zip"
$authorizedArchiveCap = [long](Read-Host 'Approved uncompressed capacity in bytes')
& $launcher @common -Mode Verify -Profile final-campaign-v1 -Phase D -WorkId $pairedCaptureId -Config $operatorConfig -RunPath $pairedRun
if ($LASTEXITCODE) { throw 'Capture verification failed' }
& $launcher @common -Mode Export -Profile final-campaign-v1 -Phase D -WorkId $pairedCaptureId `
    -Config $operatorConfig -RunPath $pairedRun -Destination $restrictedSideArchive -StorageBytes $authorizedArchiveCap
```

Resume Phase D only after an interrupted terminal. Use its `watchdog_sha256` for `$watchdogPin` and its `inner_head` for `paired.execution_anchor_sha256`. Retain every prior watchdog file, session and anchor event. Verification matches each pair by reservation digest and checks the checkpoint order, cleanup and timing. A missing inner terminal or unverified cleanup leaves the attempt unresolved. Keep the reservation and investigate before any further execution. Combined host totals include earlier attempts. Check `unknown_timings` before interpreting active time.

Measure each `paired-study/<block>` on the executing installation. Bind its full host profile, exact ordered block, registration digest and mounted output, temporary and custody volumes. Include cold startup separately. A worker that reaches a verified block boundary without enough time or storage records the shortfall in `executions/<session>.deferred`. Preserve the completed blocks when resuming.

The archive cap covers uncompressed member bytes. When the default 2 GiB is insufficient, use the reported `-StorageBytes` value only within approved capacity. The capture return gives the compressed file size in `archive_bytes` and the extracted payload in `restore_bytes`. Budget both if they coexist, plus separate backup and filesystem headroom.

### Seal on each owner

Use fresh filenames for interim peer checkpoints, including calibration. Only include a capture after verified export. For final seals every participating side must supply its capture. Transfer each manifest and applicable ZIPs privately. Compare raw SHA-256 separately and retain the side head.

```powershell
$sideManifest = Join-Path $private "$side-manifest.json"
$sideVerificationArchive = Join-Path $private "$side-verify.zip"
$cap = [long](Read-Host 'Approved restore bytes')
$capture = @{}
if ((Read-Host 'Sealing a verified D return? yes/no') -eq 'yes') {
    $capture.CaptureArchive = @(Join-Path $private "$side-capture.zip")
}
& $launcher @common @capture -Mode SealSide -Destination $sideManifest -Bundle $sideVerificationArchive -StorageBytes $cap
if ($LASTEXITCODE) { throw 'Retain evidence and investigate' }
Get-FileHash -LiteralPath $sideManifest,$sideVerificationArchive
```

## Independent custodian

Load verifier role and common variables. Install split.json and separately verified returns under their original names. Before granting truth access verify both manifests, heads and verification archives in A,B order. Check combined.json for every expected item and offer, missing or overlapping evidence, original owners and matching decisions. Exit 0 can still mean partial evidence.

```powershell
$trustedSplitDigest = Read-Host 'Retained plan digest'
$authorizedReplayCap = [long](Read-Host 'Approved expanded archive bytes')
$replay = @{
    ControllerPython = $controller
    SplitPlan = $planPath
    SplitDigest = $trustedSplitDigest
    SessionPath = @((Join-Path $private 'A-manifest.json'),(Join-Path $private 'B-manifest.json'))
    SessionDigest = @((Read-Host 'A manifest pin'),(Read-Host 'B manifest pin'))
    VerificationArchive = @((Join-Path $private 'A-verify.zip'),(Join-Path $private 'B-verify.zip'))
    SideHeadDigest = @((Read-Host 'A head'),(Read-Host 'B head'))
    StorageBytes = $authorizedReplayCap
}
& $launcher @replay -Mode Reconcile -Destination (Join-Path $private 'combined.json')
```

The independent approver supplies schema 1 kind prima-act-global-capture-closure, plan digest, side_receipts (manifest hashes by A and B), grid_sha256 from the paired contract, approver identity pin, state complete or explicitly authorized-terminal-partial and captures by participating side with archive_sha256, approval_sha256 and head_sha256 (inner checkpoint). Review every occurrence. First validate closure without mounting truth.

```powershell
$replay.CaptureClosure = Join-Path $private 'closure.json'
$replay.CaptureClosureDigest = Read-Host 'Independent closure SHA-256'
& $launcher @replay -Mode Reconcile -Destination (Join-Path $private 'closed.json')
if ($LASTEXITCODE) { throw 'Keep truth sealed' }
```

After authorization only, mount the registered truth on this distinct installation. Use A,B for two views or the single assigned letter for whole. Reconstruction verifies the captures before scoring. Stop on any missing, altered, duplicate or substituted return.

```powershell
$participants = (Read-Host 'Approved participants A,B or A or B') -split ','
$archives = @($participants | ForEach-Object { Join-Path $private "$_-capture.zip" })
$restrictedTruth = Read-Host 'Custodian-only registered truth path'
$newRestrictedScore = Join-Path $private 'restricted-score'
$newIndependentIndex = Join-Path $private 'independent.json'
& $launcher @replay -Mode Reconcile -CaptureArchive $archives -PublicSchedule $pairedPublic `
    -Registration $pairedRegistration -Truth $restrictedTruth -RestrictedDestination $newRestrictedScore `
    -Destination $newIndependentIndex
```

For each named export reproduce on the independent installation with approved inputs at local paths. Supply the original owner's side file and wrapper. Retain the new replay directory. Reproduce the paired score by running the same reconciliation with fresh output paths and comparing report hashes, counts and estimates.

```powershell
$owner = Read-Host 'Original owner A or B'
$id = Read-Host 'Original named WorkId'
$plan = Get-Content -Raw $planPath | ConvertFrom-Json
$row = $plan.units.$id
$zip = Read-Host 'Named restricted archive'
$pin = Read-Host 'Independent archive pin'
$restore = Read-Host 'New private restoration path'
& ".\Run-PrimaAct-$owner.ps1" -Mode Reproduce -Profile final-campaign-v1 -Phase $row.phase -Operation $row.operation `
    -SplitPlan $planPath -SplitDigest $trustedSplitDigest -SideConfig (Join-Path $private "$owner-side.json") `
    -WorkId $id -Config $operatorConfig -Bundle $zip -TrustedDigest $pin -Destination $restore -StorageBytes $authorizedReplayCap
```

## Release and shutdown

Keep independent.json, combined.json, closed.json, closure.json and the restricted-score directory including scoring-input.json and report.json or partial-report.json as applicable. Preserve the original grid, all traces, execution directories, status.json, plan.json, receipts, watchdog siblings, numbered custody records, decisions, private inputs and approvals, profiles, assignment.csv, phase-A.json, phase-B.json, both manifests, verification ZIPs, captures, named returns, replay outputs and independent pin journal. Keep truth separately restricted. Retain comparison.json and comparison.md for qualification. Restore a backup to fresh storage, compare hashes and rerun verification before any deletion. Both operators confirm zero remaining children, stop guests through their provider and confirm stopped state, retained disk charges and final invoices with the owner.

Complete requires every required scheduled offer accounted for, valid ownership, approvals, independent reconstruction and reviewed support. A partial return retains missing and failed offers in the original denominator with bounds. Substituted inputs or broken custody invalidate interpretation. Report strict correct supported on-time delivery separately from application credit, harmful releases, refusals, reader CUDA and resource cost. Cluster repeats by connected history. Wide uncertainty can make a result inconclusive. Report negative differences even if work was saved. Apply the [claims register](research-question-and-claims.md). Release only independently cleared redacted exhibits after removing identities, private paths, credentials, prompts and truth.
