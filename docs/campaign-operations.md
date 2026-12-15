# Qualification and campaign operations

These are single-controller procedures. The [split guide](two-vm-campaign.md) governs ownership, reservations and independent scoring on two hosts. Calling the original launcher directly cannot advance the split ledger.

For the one-hour A/B target-host rehearsal, use [short VM qualification](vm-qualification.md) first. The bootstrap profile has separate roots and evidence. Its synthetic controls and callback timings cannot grant protected access or replace the measured production profiles.

Use the pinned Windows controller from the [collaborator setup](windows-collaborator.md). Generate the ignored `operator.local.json` from the ready setup receipt at the same checkout. The generator verifies the locked controller wheelhouse and loads the target native DLL before writing. Paths may point to a separate volume and resolve relative to the operator config when they are not absolute.

```powershell
$env:PYTHONPATH = (Resolve-Path src).Path
& $controller tools/configure_campaign.py --setup-receipt $setupReceipt --out .\operator.local.json
& $controller tools/configure_campaign.py --schema
.\Run-PrimaAct.ps1 -Mode Inventory -Config .\operator.local.json
.\Run-PrimaAct.ps1 -Mode Plan -Profile qualification-v3 -Config .\operator.local.json -BudgetSeconds 18000
.\Run-PrimaAct.ps1 -Mode Plan -Profile final-campaign-v1 -Config .\operator.local.json
```

For an existing Windows workstation, supply `--wheelhouse` and `--library` in place of `--setup-receipt`. The generated file configures the offline fixture gate. Add the approved private input groups for the routes needed, using `configs/operator-qualification.example.json` as an example. Set `--minimum-output-free-bytes` to the workload's verified storage requirement when generating a target campaign config.

The [closure ledger](../benchmark-readiness/20261208-benchmark-closure/closure-ledger.json) lists the Appendix A route families, variants, review findings and inherited tasks. The qualification runner executes offline B00/B01/B03 and the synthetic registration and interrupted paired-study checks. Add a `paired_rehearsal` object with `development`, `profile`, `worker_python`, `models` and `library` to bind the real local CUDA sample. It uses the same paired grid, Windows process supervisor, completion inventory and offline scoring as the primary campaign on one pinned previously exposed changing history. It covers one timing regime. The plan retains remaining production adapters, protected routes and independent measurements and reports overflow. Full-route time remains unavailable until comparable routes have been priced on the target host.

Run the fixture rehearsal from Windows PowerShell 5.1 with UCRT64 on `PATH`.

```powershell
$fixtureRun = Join-Path $PWD 'runs\qualification-fixtures-01'
.\Run-PrimaAct.ps1 -Mode Run -Profile qualification-v3 -Config .\operator.local.json -BudgetSeconds 840 -RunPath $fixtureRun
.\Run-PrimaAct.ps1 -Mode Status -RunPath $fixtureRun
.\Run-PrimaAct.ps1 -Mode Verify -RunPath $fixtureRun
```

`plan.json` lists the roster and exact admitted commands, with short whole workloads ahead of representative samples and longer stages. Check `short_conflict` before launching. Each `overflow_followups` entry gives disjoint `-Route` values and the `-BudgetSeconds` needed for the stages, a 15-second dispatch allowance and the finalization reserve. B01 follows B00 whenever it shares the B00 fixture receipt. Unavailable routes stay visible separately from budget overflow. `status.json` keeps outcomes and receipts. Exit 3 indicates an incomplete qualification, 2 invalid inputs, 1 a failed stage and 124 timeout or cancellation. Request stop using `-Mode Stop -RunPath $fixtureRun` from another terminal during a live qualification. Budget above 900 seconds requires the `-EnableFiveHour` switch and explicit owner authorization. The current qualification profile still reports incomplete real-route coverage.

Set `provider_stop_utc` in the private config when an independently authorized provider stop applies. Use an explicit UTC timestamp such as `2030-01-01T12:00:00Z`. The watchdog uses the earlier provider or operator stop and rechecks UTC when a new attempt starts. Keep that binding on qualification resume. The private preview reports the resolved native binary, its ABI probe, output space and cache hard-link availability for the selected routes. A deferral includes the required extra seconds rounded up and a plan-only command. Forecasts use existing caps and do not authorize execution.

In a full-roster plan, the scheduler reserves the cheapest complete configured stress level and BEIR corpus before spending time on more levels or corpora. The stage command and `tested_variant` list the admitted units. A missing BEIR release or index appears in `blocked_variants`. Other complete corpora remain eligible. For each `variant_followups` entry, copy the private operator config into the same directory and apply its `operator_overrides` to the indicated values, keeping the other inputs and pins. Run `Plan` with that config, the entry's `-Route`, its `-BudgetSeconds` and a fresh `-RunPath`. A targeted plan keeps the exact requested units together. Follow-ups require their own execution approval and receipts.

`-Mode Verify` checks the entire roster against the launch plan, reconciles the counts and verifies each completed route's evidence. Pass `-TrustedDigest` with the independently retained SHA-256 of `status.json` when verifying a copied qualification run.

The `scope_coverage` fields report how many requested families supplied verified software checks, real samples or full workloads. A targeted fixture session can verify every requested software check while overall qualification remains partial. Verification recomputes these counts from the retained route receipts.

## Prepare the local qualification series

Use the clean Windows checkout, pinned controller and private operator config. Capture a current profile for the exact source as described in [crossed registration](paired-registration.md), then set `paired_rehearsal.profile` to that receipt. Use the same controller, host and source across the series. Run the fixture rehearsal above before spending model time. With a populated config, pass `-Route 'B01','B03','Registration negative controls','Recovery and audit tampering'` and `-BudgetSeconds 900` to keep that preliminary session on those fixtures. B01 selects B00 automatically.

```powershell
$seriesRoot = Join-Path (Join-Path $PWD 'runs') ('local-qualification-' + (Get-Date -Format yyyyMMdd-HHmmss))
$env:PYTHONPATH = (Resolve-Path src).Path
& $controller tools/configure_campaign.py --qualification-series $operatorConfig --out $seriesRoot
if ($LASTEXITCODE) { throw 'Local qualification planning failed.' }
$series = Get-Content -LiteralPath (Join-Path $seriesRoot 'series.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$series.unavailable | Format-Table route,status,reason -AutoSize
$series.sessions | Select-Object run_path,budget_seconds,routes
```

The series writes the five-hour preview, all planned budget follow-ups and their private configs. Each follow-up preview is checked again with its own budget. `unavailable` lists routes and variants still missing their prerequisites or approval. Read the previews before launch and resolve any open item that belongs in your approved local scope. Preserve the series directory privately. It contains absolute paths to operator assets.

When you have authorized the listed sessions, run this block. It checks the exact source, config bytes and execution order, keeps the terminal receipts and stops on a failed or unverified admitted stage. Runtime results and watchdog receipts are under `$seriesRoot\runs`.

```powershell
if ((git rev-parse HEAD) -ne $series.source_and_platform.revision -or (git status --porcelain)) {
    throw 'Use the original clean source for the whole series.'
}
$sessionPaths = @()
$sessionPins = @()
foreach ($entry in $series.sessions) {
    if ((Get-FileHash -LiteralPath $entry.config).Hash.ToLowerInvariant() -ne $entry.config_sha256) {
        throw 'Series config changed. Prepare a new series.'
    }
    $params = @{ Profile = 'qualification-v3'; Config = $entry.config; RunPath = $entry.run_path
                 ControllerPython = $controller; BudgetSeconds = [int]$entry.budget_seconds }
    if ($entry.routes.Count) { $params.Route = @($entry.routes) }
    $preview = .\Run-PrimaAct.ps1 -Mode Plan @params | Out-String | ConvertFrom-Json
    if ($LASTEXITCODE -or $preview.launch_readiness -eq 'BLOCKED' -or
        ($preview.execution_order -join "`n") -ne ($entry.expected_routes -join "`n")) {
        throw "The current plan changed for $($entry.run_path)."
    }
    if ($entry.budget_seconds -gt 900) { $params.EnableFiveHour = $true }
    .\Run-PrimaAct.ps1 -Mode Run @params
    if ($LASTEXITCODE -notin @(0, 3)) { throw "Run requires inspection at $($entry.run_path)." }
    $statusPath = Join-Path $entry.run_path 'status.json'
    $pin = (Get-FileHash -LiteralPath $statusPath).Hash.ToLowerInvariant()
    .\Run-PrimaAct.ps1 -Mode Verify -ControllerPython $controller -RunPath $entry.run_path -TrustedDigest $pin
    if ($LASTEXITCODE) { throw "Evidence verification failed at $($entry.run_path)." }
    $status = Get-Content -LiteralPath $statusPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $accepted = @('FIXTURE_ONLY','NEGATIVE_GATE_ONLY','REAL_AUDITED_SAMPLE','REAL_AUDITED_FULL')
    $finished = @($status.rows | Where-Object { $_.route -in $entry.expected_routes -and $_.status -in $accepted })
    if ($finished.Count -ne $entry.expected_routes.Count) { throw "An admitted route needs follow-up at $($entry.run_path)." }
    $sessionPaths += $entry.run_path
    $sessionPins += $pin
}
if ($sessionPaths.Count -ge 2) {
    .\Run-PrimaAct.ps1 -Mode Merge -ControllerPython $controller -SessionPath $sessionPaths `
        -SessionDigest $sessionPins -Destination (Join-Path $seriesRoot 'merged-evidence.json')
    if ($LASTEXITCODE) { throw 'Series evidence merge failed.' }
}
```

Keep completed sessions if a later one stops. The [qualification resume procedure](#resume-an-interrupted-qualification) retains the original wall charge. A failed unit needs a separate scoped follow-up. Retain the original evidence and keep every excluded route visible in the local handoff.

When the owner authorizes the timed qualification, use a new private run directory with the same configuration and target assets as the preview.

```powershell
$qualification = Join-Path $PWD 'runs\qualification-five-hour'
.\Run-PrimaAct.ps1 -Mode Plan -Profile qualification-v3 -Config .\operator.local.json -BudgetSeconds 18000 -RunPath $qualification
.\Run-PrimaAct.ps1 -Mode Run -Profile qualification-v3 -Config .\operator.local.json -BudgetSeconds 18000 -RunPath $qualification -EnableFiveHour
.\Run-PrimaAct.ps1 -Mode Verify -Profile qualification-v3 -RunPath $qualification -TrustedDigest $trustedQualificationStatus
```

The timed entry point also owns the entire Windows controller process tree. It records the controller log, elapsed wall, exit and observed cleanup in a sibling `<run>.watchdog` directory. Use that receipt when `status.json` has an unfinished stage or is absent after a hard stop. For paired recovery, supply the independently retained checkpoint before allocating more time.

### Resume an interrupted qualification

To resume qualification after an interruption, retain the SHA-256 of the terminal watchdog receipt independently and keep the full watchdog directory. Reuse the original configuration and clean checkout. This applies to runs created with the attempt history. The controller charges all prior attempt time against the original cap and verifies cleanup before continuing. A stage that had already started stays in the evidence as partial or failed. Use a separate named follow-up to retry that stage.

```powershell
.\Run-PrimaAct.ps1 -Mode Resume -Profile qualification-v3 -Config .\operator.local.json `
    -RunPath $fixtureRun -TrustedDigest $previousWatchdogSha256
```

Repeating the previously authorized `-EnableFiveHour` switch is required when resuming an original budget above 900 seconds. Resuming can finish untouched routes within the original wall budget. An earlier stage failure remains visible in the terminal status and exit code. If the terminal watchdog receipt could not verify cleanup, retain the run and its partial evidence.

For an interrupted BEIR sweep or certificate stress stage with verified cleanup, check `verified_units` after `Verify`. When present, it lists the completed corpora or stress indices whose evidence replayed. Use a fresh scoped follow-up config for the remaining `tested_variant.corpora` or `tested_variant.stress_indices`. The merge credits the verified units separately and retains the original interrupted or failed verdict.

To verify the local CUDA route configuration without starting inference, first capture the worker profile as described in [crossed registration](paired-registration.md). Use the complete previously exposed input from the `final-development-v1` profile and confirm the planned nine-cell sample.

```powershell
& $controller tools/rehearse_local_paired.py --development $exposedDevelopment --profile $localProfile `
    --worker-python $workerPython --models $models --library $library --out $newPrivateSample --seconds 900 --plan-only
```

With the `paired_rehearsal` inputs configured, preview the entire nine-policy block. It retains 675 seconds of offer windows and can require the 1,200-second cap even when planning a 900-second session. The plan displays the complete-window estimate and the cold observation when the profile verifies. A changed source revision or host profile needs a new capture. Inspect the row and use the displayed targeted follow-up allowance when a 900-second session cannot fit.

The five-hour plan reserves up to 1,200 seconds for the paired sample plus 15 seconds for the adapter. A GTX 1650 probe with the shorter allowance sealed six of nine arms before the watchdog stopped it. Consecutive arm seals took roughly 110–120 seconds. The longer reservation covers measured setup and callback time while keeping the workload and offer windows fixed. Use the plan's allowance for a targeted follow-up.

The protected admission checks call the real CLI for calibration, historical confirmation and the nine transfer panels with no approval or input assets. `NEGATIVE_GATE_ONLY` records the authorization denial. The same row records whether inference is outside the approved scope.

The operational fixture routes `Exposure reconciliation`, `Natural and B06 reviewer pipeline` and `Publication archive and exhibits` run fixed test rosters. They check identity substitution, masked review and adjudication, and archive and publication boundaries. The archive fixture includes complete, interrupted and failed named-operation returns. Human labels, actual campaign publication and independent host replay retain their own gates.

The `Guarded simulations` route reproduces the frozen decision smoke and crossed precision projection. It also runs all six shared-history scenarios through the same simulator with smaller trial and block counts and verifies a known-answer receipt. For the full historical CPU reproduction, call `tools/verify_frozen_simulations.py --out $newSimulationPath` without the qualification flag and allow a separate, longer wall window.

The `Recovery and audit tampering` fixture replays edits at ten retry boundaries, including alternate-reader admission and dispatch. Its open-loop case gives both policies the same arrivals, edit and reader delay. The audit checks paid calls, current-frontier publication and the later offer's deadline in simulated ticks.

Set `versionqa_data` to the directory containing both pinned VersionQA source trees. Set the optional `private_replay` object to the trusted original ZIP at `archive` and the exposed development directory at `development`. Qualification runs the pinned release verifier. Receipts cover source reconstruction for both domains and same-host verification of the two restricted projections. Independent host replay and the remaining semantic reviews require their own evidence.

Use a new output folder for a short follow-up on named routes from `Inventory`. The status still preserves all 45 rows and the follow-up verdict stays separate.

```powershell
.\Run-PrimaAct.ps1 -Mode Run -Config .\operator.local.json -BudgetSeconds 600 `
    -RunPath .\runs\offline-followup -Route 'VersionQA mapping', 'Private evidence replay'
```

Run separate sessions from the same clean checkout and Windows host when you intend to combine the coverage. Retain each terminal `status.json` digest independently and keep its sibling watchdog directory. The merge checks those digests, verifies cleanup for each session and rejects overlapping completed routes. It keeps the original session verdicts and the distinction between samples and complete workloads. Completing all three BEIR corpora establishes the full workload for the selected timing protocol. Coverage of the other registered timing protocol remains open and requires its own report.

```powershell
.\Run-PrimaAct.ps1 -Mode Merge -SessionPath $runOne,$runTwo -SessionDigest $trustedOne,$trustedTwo `
    -Destination .\runs\qualification-coverage.json
```

The dedicated CUDA diagnostic uses a separate `dedicated_development` object with `development`, `worker_python`, `models`, `library` and the committed `execution_manifest` given by the [diagnostic runbook](final-benchmark-runbook.md). Set `source_checkout` to the clean manifest-only child checkout when it is separate from the controller's checkout. The planner verifies the manifest against its direct parent and the actual runtime assets before reserving the production cap of 3,450 seconds plus 15 seconds of adapter headroom. With `dedicated_development` absent, use `dedicated_replay` with the historical `source` run and `development` snapshot to independently replay all 15 prior offers in a short session. The resulting evidence describes the original controlled run.

Configure `development_samples` with the same pinned `development`, `worker_python`, `models` and `library`, plus `model_check` pointing to the verified CUDA callback receipt. Use `-Route Calibration` for the four-history calibration diagnostic. It uses the production calibration capture and replay and admits only the exposed development partition. Its receipt cannot satisfy protected calibration. The B02 adapter reserves 5,400 seconds for the complete three-history pilot with six policies across three warm repeats and the cold, saturated and instrumentation controls. The previous 1,314.72-second allowance expired after six sealed blocks on the local GTX 1650. Consecutive warm blocks took about 206 seconds. The higher allowance is provisional until a full pilot completes.

With the same inputs, `-Route B06` runs one complete controlled lineage across five perturbations and all four production confirmation controls. The verifier rebuilds the proposals from the retained inputs and independently recomputes the per-case decisions and aggregate. An authenticated natural-correction panel requires its separately reviewed input.

The same `development_samples` paths also stage all nine `certificate-dev-v1-*` routes with the pinned historical reference (59.041512225-second deadline). The planner keeps each complete control matrix together. Set `certificate_stress_indices` to an ordered list of the original levels, such as `[0, 1, 2, 3, 4, 5]` for the full stress grid. The default selects level 2. The plan records all six factor combinations, per-level allowances and individual follow-up budgets. Each selected level runs all four arms and keeps its own raw evidence, elapsed time and cleanup receipt. Merge accepts disjoint level sets with the same source, host, callback receipt and engine assets. Targeted sessions above 900 seconds still require explicit owner authorization.

For `-Route 'BEIR wire parity'`, configure `beir_wire` with `data`, `models`, `worker_python`, `historical_worker` and its pinned `model_check` receipt. Use a clean checkout and a 900-second follow-up. The existing research launcher restores all three original indexes, regenerates the canonical boundary batches and compares three top-100 rankings per corpus. This evidence covers a cold sample and full-index refresh. The release-order negative and a new full-index rebuild are separate workloads.

The SciFact spot qualification allows 480 seconds plus 45 seconds for the adapter and audit. A GTX 1650 run hit the historical 240-second cap after processing one of two projected training queries. The longer qualification allowance retains the same queries, comparator order and timed offer. The auditor still verifies historical captures under their original cap.

For `-Route B05-MuSiQue`, configure `musique_replay` with the frozen historical training panel `source` and the pinned upstream `scorer` directory. The bounded route verifies the original six traces across two-, three- and four-hop answerable/insufficient pairs, then reruns the official scorer on a retained copy. The protected development split and fresh model execution require separate routes.

Set `packing_replay` to the retained `final-packing-v1` output. Use `-Route 'Equal-cap packing'` with a 120-second qualification budget. It verifies the original execution cap, all six traces and the shared caps across legacy, rank-only and source-balanced packing. `Verify` reproduces the pinned compact exhibit from the copied restricted capture. Its scope is one exposed MuSiQue pair and paragraph-level support loss. For a fresh explicitly authorized run, configure `packing_development` with `data`, `retained`, `worker_python`, `models`, `library` and `execution_manifest`, and use `source_checkout` for its separate manifest-only child. The whole six-offer run needs 900 seconds plus 15 seconds of adapter headroom.

Set `matched_replay` to the historical development run containing `development`, `B07`, `B09`, `B10` and `B11`. Use a 300-second follow-up with `-Route B07,B09,B10,B11` to recheck each retained grid, score, workload total, factorial contrast and robustness loss witness. These are exposed development results. The B07 replay supplies no confirmation approval. The B09 replay covers all three loads at one deadline multiple.

For B05, B08a-Software, B08a-Legal and B08b, set `reviewed_samples` to a map from route name to its private JSON manifest. Each manifest supplies `schema: 1`, `route`, `groups`, `wall_seconds`, `fixed`, `deadline_ns`, `service_rate`, `approval_sha256` and paths for `data`, `worker_python`, `models`, `library`, `model_check`, `panels`, `development_approval` and `development_use_journal`. Paths are relative to the manifest. Supply `protected_registration` if the frozen campaign registration is stored outside the dataset root. Obtain the reservation and its digest from the custodian using the [acquisition runbook](acquisition-runbook.md).

Plan the named route first. The planner validates full linked families, the official release and the callback profile without journaling an exposure or starting a worker. Execution journals the selected IDs before inference and retains all arms of each selected case. Verification independently rebuilds the scoring from the sealed captures. A completed route reports a development sample and leaves the full workload and any pending strict labels visible.

B12 also accepts a `reviewed_samples` manifest. Supply the `natural_review_manifest_sha256` of the independent development import under `data/natural` in place of the reservation, approval and approval digest fields. Use a separate private `development_use_journal` for natural windows. The plan keeps both original and accelerated timing for each selected block and rejects an allowance that would cut either pair. Use `source_block` to select a specific independently reviewed window.

With those manifests omitted, the five routes run named fixtures through the Windows launcher when a compatible native library is configured. An explicitly supplied manifest with unavailable or mismatched approval stays blocked. The verified status records the scope for each case.

With `matched_replay` and without `development_samples`, `-Route B02` independently checks the historical six-policy pilot across three histories, 21 blocks and 63 offers using the original implementation and capture digests. The resulting schedule remains historical development evidence. A fresh B02 run still requires the original comparison controls and enough wall for all of them.

The same `matched_replay` directory supports offline certificate matrices for core, gate, depth, admission, refresh, drift, policies and corpus size when `development_samples` is absent. For the observed edit-active stress level, also set `stress_replay` to the frozen extension run containing `stress` and its `execution.json`. The stress replay checks four arms and twelve offers at level 2. Keep the new GPU timings separate from historical scores. The local depth retry used the cache but hit its old cap again. The planner gives a future four-cell depth retry 924 seconds based on observed cell wall and cold setup, with a separate outer reserve.

The four-arm drift comparison reserves 750 seconds and uses uncached canonical setup. Its audit expects the original legacy and canonical scoring arms, which do not use the serving-v2 cache.

For `B04-scifact`, `B04-nfcorpus` or `B04-fiqa`, configure `beir_spots` with those same five paths and the separately pinned `pilot` receipt. The launcher runs the named, prespecified train-only spot check from the [BEIR runbook](research-beir-plan.md). The verifier reopens the official qrels and recomputes the metrics from the rankings and paid captures. A spot represents two projected queries and one timed query. The 54-projection and 27-timing sweep has a separate scope.

On the local GTX 1650, the expanded five-hour preview with retained `dedicated_replay` and `packing_replay` inputs scheduled 43 of 45 entries. It admitted stress levels 4 and 5 and the SciFact timing sweep under `longer-wall-v3`. The budget was 17,075 seconds for stages, 15 seconds for dispatch and 600 seconds for finalization. The fresh nine-arm study needed a current worker profile. Live VersionRAG remained outside the approved scope. Protected gate entries exercise admission only.

The expanded replay-backed plan assigns stress levels `[0, 1, 2, 3]` a separate 6,821-second session and NFCorpus and FiQA a 12,705-second session. The expanded plan with fresh dedicated and packing diagnostics schedules 42 entries and defers the entire BEIR timing sweep to a 16,705-second session. Replan on the target host and keep all session receipts for merge.

Use `beir_replay` with `data` and the historical run `source` containing `measured` and `recovery` when replaying the earlier timing profile. With `beir_spots` absent, the three `B04-*` routes copy the exact captured rankings and independently rescore against pinned training qrels. That replay covers 9 SciFact, 8 NFCorpus and 8 FiQA timed queries. Keep the original dataset archives available for `Verify`.

For `-Route 'BEIR timing sweep'`, configure `beir_sweep` with the same six assets as `beir_spots`. Planning and execution match the historical worker and model manifest to the pinned callback receipt. The default `longer-wall-v3` keeps the counterbalanced-v2 offers, arm order and training scope. It budgets 4,000 seconds for SciFact, 5,500 for NFCorpus and 6,500 for FiQA. These are conservative planning allowances based on the original cutoffs and historical timing. Completion remains unmeasured. Set `protocol` to `original-wall-v2` for the original 800-second caps or set `corpora` to a subset for independently bounded follow-ups. The complete successor needs 16,090 seconds before the outer finalization reserve. `Verify` recomputes completed samples and checks any retained unsealed prefix. Merge requires compatible runtime, timing protocol and disjoint corpora.

## Phase D paired measurement and private return

Follow [crossed registration](paired-registration.md) and obtain the exact independently authorized inputs. Add a `paired` object to the local config carrying `public`, `truth`, `registration`, `worker_python`, `models`, `library`, `device`, `study_attestation`, `study_attestation_sha256`, `exposure_registry`, `development_use_journal` and `execution_anchor`. Select `$run`, `$allocationSeconds`, `$privateZip` and `$restoredPath` from the approved plan.

```powershell
.\Run-PrimaAct.ps1 -Mode InitializeAnchor -Profile final-campaign-v1 -Phase D -Config .\operator.local.json -RunPath $run
# Set execution_anchor_sha256 in the local config from the independent checkpoint.
.\Run-PrimaAct.ps1 -Mode Run -Profile final-campaign-v1 -Phase D -Config .\operator.local.json -RunPath $run -BudgetSeconds $allocationSeconds -EnableFinalMeasurement
# In a separate terminal, stop the active attempt when needed.
.\Run-PrimaAct.ps1 -Mode Stop -Profile final-campaign-v1 -Phase D -RunPath $run
.\Run-PrimaAct.ps1 -Mode Verify -Profile final-campaign-v1 -Phase D -Config .\operator.local.json -RunPath $run
# For an interrupted run, obtain the latest checkpoint and a remaining approved allocation.
.\Run-PrimaAct.ps1 -Mode Resume -Profile final-campaign-v1 -Phase D -Config .\operator.local.json -RunPath $run -BudgetSeconds $allocationSeconds -EnableFinalMeasurement
.\Run-PrimaAct.ps1 -Mode CloseAndScore -Profile final-campaign-v1 -Phase D -Config .\operator.local.json -RunPath $run
# Retain the new scoring closure checkpoint before export and restore.
.\Run-PrimaAct.ps1 -Mode Export -Profile final-campaign-v1 -Phase D -Config .\operator.local.json -RunPath $run -Destination $privateZip
.\Run-PrimaAct.ps1 -Mode Reproduce -Profile final-campaign-v1 -Config .\operator.local.json -Bundle $privateZip -TrustedDigest $trustedArchiveDigest -Destination $restoredPath
```

The private return preserves the sealed run, execution ledger, schedule, truth, approval receipts and exposure evidence. It identifies external model and native assets by digest. Reproduction verifies the trusted archive, approval and checkpoint and recomputes closed results from the exact source revision. Keep the archive outside published results.

The stop request applies to the active attempt. A resumed attempt uses a fresh session identifier and its own stop request. Retain the prior checkpoint and spent wall before changing the run directory or restoring it to another path.

The Phase D launcher counts preflight, execution and cleanup against the same monotonic allocation. It reserves 10% of the allocation for finalization, with a floor of two seconds and a cap of ten minutes. Use the remaining approved allocation when resuming.

On the separately authorized replay host, run the same `Reproduce` command with `-Phase H`. The launcher writes `independent-replay.json` after reproducing the closed report and confirming a distinct captured installation identity. The original host can still verify the archive with standalone `Reproduce`. A legacy archive without an originating installation pin can produce a private verification result. Keep the independent receipt and its digest for the publication approval.

## Phase A build reproduction

Use a fresh Windows clone at the qualified commit, with the verified wheelhouse, target native library and authorized private replay inputs configured. Run both sessions from that checkout. B01 selects B00 automatically, which installs offline in an exported checkout and runs the native and Python suites. The second session verifies the compact release and replays both restricted development projections.

```powershell
.\Run-PrimaAct.ps1 -Mode Run -Config .\operator.local.json -RunPath $buildRun -BudgetSeconds 900 -Route B01,B03
.\Run-PrimaAct.ps1 -Mode Run -Config .\operator.local.json -RunPath $replayRun -BudgetSeconds 900 -Route 'Private evidence replay'
.\Run-PrimaAct.ps1 -Mode Verify -Profile final-campaign-v1 -Phase A -Config .\operator.local.json `
    -SessionPath $buildRun,$replayRun -SessionDigest $trustedBuildStatus,$trustedReplayStatus -Destination $buildReport
```

The expected qualification exit is 3 with successful receipts for these selected routes. Retain both `status.json` SHA-256 digests independently. The Phase A report binds the clean commit and tree, controller, target native library, exported dependency lock, compact release, receipts and watchdog records. When verifying from a separate checkout, set `build_source` to the original clean checkout under verification. A second host's independent replay requires separate evidence.

## Phase B development evidence

Run the selected development sessions with the same clean checkout, controller, host and native library as Phase A. Keep their terminal status digests and watchdog history. The Phase B verifier rechecks the source sessions and the Phase A handoff, then records which variants remain open.

```powershell
.\Run-PrimaAct.ps1 -Mode Verify -Profile final-campaign-v1 -Phase B -Config .\operator.local.json `
    -Bundle $buildReport -TrustedDigest $trustedBuildReport `
    -SessionPath $devOne,$devTwo -SessionDigest $trustedDevOne,$trustedDevTwo -Destination $feasibilityReport
```

The feasibility report retains the individual session verdicts and every outstanding route. Later protected operations require their own approval.

## Named protected operations

The final campaign plan lists the supported operations in phases C, E, F and G. Each configured operation uses a distinct entry in `final_operations` in the private operator config. Use the protected CLI option names with underscores, including its `study_attestation` and `study_attestation_sha256`. For example, the B09 entry supplies `prepared`, `registration`, `reservation_data`, `exposure_registry`, `development_use_journal`, `worker_python`, `models`, `library` and `device`. The launcher selects the card or corpus itself. It refuses development-only switches.

Set `execution_anchor` in the named operation's config to an existing custodian-controlled directory outside the run and watchdog trees. The approval binds its path and the target host. The launcher reserves one attempt before starting the worker and commits the terminal status there when possible. Preserve both custody receipts independently. If the terminal receipt is lost, the existing reservation stays charged and a subsequent measurement requires new authorization. Keep the custody directory on storage that survives loss of the guest and its mutable run directory.

Generate a pending request on the intended clean Windows target. It provides the exact `plan.operations` entry, including input pins, parameters, phase, operation, host, controller and wall cap. Give the request to the independent approver for review and add the resulting attestation and trusted digest to the config before planning. Historical freeze and primary require an attestation in confirmation mode. Run only the explicitly approved operation. The Windows watchdog and the operation's own reservation both enforce the selected budget. `Verify` checks terminal inventory and wall records. The measured result still needs independent scoring and review.

```powershell
.\Run-PrimaAct.ps1 -Mode Request -Profile final-campaign-v1 -Phase E -Operation B09 `
    -Config .\operator.local.json -RunPath $newB09Run -BudgetSeconds $requestedSeconds -Destination $pendingRequest
.\Run-PrimaAct.ps1 -Mode Plan -Profile final-campaign-v1 -Phase E -Operation B09 `
    -Config .\operator.local.json -RunPath $newB09Run
# Use this only after the owner and independent approver authorize that operation.
.\Run-PrimaAct.ps1 -Mode Run -Profile final-campaign-v1 -Phase E -Operation B09 `
    -Config .\operator.local.json -RunPath $newB09Run -BudgetSeconds $approvedSeconds -EnableFinalMeasurement
.\Run-PrimaAct.ps1 -Mode Verify -Profile final-campaign-v1 -Phase E -RunPath $newB09Run
```

Phase C calibration and Phase F BEIR, HotpotQA, MuSiQue, VersionQA Software, VersionQA Legal and LongMemEval support offline score replay. Use the exact approved inputs and source revision, the retained run and its independently trusted status digest. Calibration replays retained logits and bounds any missing observations. BEIR rebuilds lexical controls, rankings, judgments and the timing ledger from the approved cohort and sealed capture. HotpotQA rebuilds both production corpora and the three packing comparisons from the pinned cohort and retained packing diagnostics. MuSiQue validates the pinned cohort and reruns the upstream scorer. The VersionQA and LongMemEval audit reuses the original schedule and scorer with sealed traces, compares each rebuilt artifact and reports the matched-family denominators and bounds. Put the output beside the archive on an approved private volume with room to rebuild the artifacts.

For an interrupted BEIR operation, offline replay retains the approved query and timing denominators, verifies the complete prefix and reports observed paid pairs and timings. The remaining work is unobserved and the report contains no judgment scores.

For interrupted HotpotQA and MuSiQue operations, offline replay verifies the sealed trace prefix against the approved public inputs. It reports each HotpotQA track and packer's planned offers, or the MuSiQue pair denominator, alongside retained terminal outcomes. Judgment scores still require completed operations.

For interrupted VersionQA and LongMemEval operations, offline replay reconstructs the approved query and revision order and checks each retained trace against its original request. The report keeps planned cases, families and per-arm offers, with publication and terminal observations restricted to the retained prefix.

The same Phase F replay accepts `-Operation B12`. A complete capture rebuilds the original and accelerated timing grids and paired contrasts from the exact independent review and trace. For an interrupted capture it verifies the original schedule and scores the sealed cells, leaving the remaining offers visible in each timing denominator.

Phase E replay accepts `B09`, `B10` and `B11`. It rebuilds the approved grid, validates the sealed traces and recomputes the offline scores. Interrupted runs preserve each arm's planned denominator and any verified terminal prefix. B10 also reports the factorial contrast bounds with missing outcomes. B11 binds any retained alternate-tokenizer counts to the exact captured prompts and authorized alternate model.

Phase G replay accepts `historical-freeze` and `historical-primary` under the original confirmation approval. The freeze replay compares the rebuilt registration bytes. The primary replay verifies the original B07 grid and independently recomputes scores and contrasts, including missing-offer bounds when interrupted. Claim and publication approval remain separate.

```powershell
.\Run-PrimaAct.ps1 -Mode Reproduce -Profile final-campaign-v1 -Phase F -Operation B05-MuSiQue `
    -Config .\operator.local.json -RunPath $musiqueRun -TrustedDigest $trustedStatusDigest -Destination $offlineReplay
```

For a named operation on a VM, export its terminal capture before releasing the VM. Keep the archive and its independently retained digest on an authorized private volume. The archive includes captures, the watchdog and observed resource records. On the replay host, use the exact source revision and configure the independently approved input files. The archive records their digests so they can be verified at their new paths.

```powershell
.\Run-PrimaAct.ps1 -Mode Export -Profile final-campaign-v1 -Phase F -Operation B05-MuSiQue `
    -Config .\operator.local.json -RunPath $musiqueRun -TrustedDigest $trustedStatusDigest -Destination $privateZip
.\Run-PrimaAct.ps1 -Mode Reproduce -Profile final-campaign-v1 -Phase F -Operation B05-MuSiQue `
    -Config .\operator.local.json -Bundle $privateZip -TrustedDigest $trustedArchiveDigest -Destination $restoredPath
```

Successful offline scoring writes `offline-replay.json` alongside the restored payload. A terminal failure, an interrupted freeze, or an interruption before any evidence was written can produce a verified diagnostic return with no scores. Increase `-StorageBytes` only for the space available for the private capture and unpacked evidence.

If the outer watchdog reached a hard deadline before the controller sealed its terminal status, pass the independently retained watchdog receipt digest to `Export` in place of the status digest. The watchdog must bind the retained status and report zero remaining processes. The restored package carries the raw bytes and reservation as diagnostic evidence. The reservation remains charged.

Build a private evidence index from separately authorized named operations after offline replay. Supply each report's independently retained digest. The merger checks the study, purpose, exact source and any shared frozen registration. It preserves interrupted status and lists the operations that still need evidence. Keep the individual replay reports for their scores and denominators.

```powershell
.\Run-PrimaAct.ps1 -Mode Merge -Profile final-campaign-v1 `
    -SessionPath $mechanismReplay,$transferReplay -SessionDigest $trustedMechanismReplay,$trustedTransferReplay `
    -Destination $privateEvidenceIndex
```

Retain the machine-readable independent replay result and obtain a separate publication approval for the exact projection and replay digest. Use the closed report path printed by the audit, choosing `partial-report.json` for a legitimately partial study.

```powershell
$env:PYTHONPATH = (Resolve-Path src).Path
& .\.venv\Scripts\python.exe -m prima_act.benchmarks.paired_exhibits `
    --report $closedReport --offers (Join-Path $run 'offers.json') `
    --independent-receipt $replayReceipt --independent-receipt-sha256 $trustedReplayDigest `
    --publication-approval $publicationApproval --publication-approval-sha256 $trustedPublicationDigest `
    --out $newCompactFolder
```

The paired compact output uses schema 2. It includes arm totals, oriented paired bounds, the depth interaction, the claim matrix and a vector figure. `arms.csv` reports queue, service and terminal p50, p95 and p99 in nanoseconds across audited offers. It reports retries, deadline misses and refusals separately. Resource ratios use charges from audited offers and either the audited offer count or verified strict deliveries as the denominator. Missing observations and undefined ratios remain empty. Separate natural, transfer and provider billing results require their own evidence.

## Windows VM qualification

On an authorized Windows x64 guest, use the exact checkout, pinned controller and worker environments, native DLL and model assets. Keep the output and independent checkpoints on storage that remains available after the VM stops. Stage assets before starting the measured wall clock. [Windows setup](windows-collaborator.md)

From the guest, record the local device profile and rerun the CPU fixture gate and `Cloud platform qualification` route before planning any CUDA workload. Use a separate terminal to stop a bounded workload, then verify the saved checkpoint and that the job has zero remaining processes. Confirm restore with the independently retained digest from the new checkout. The local fixture tests cover deadline enforcement and launcher exit. Guest-specific CUDA startup, recovery after a reboot, storage and throughput need evidence on the selected VM.

## Google Compute Engine preview

Copy `configs/cloud-preview.example.json` to a private path. Replace illustrative placement, date, pricing, storage and budgets with approved values. Generate a local plan without calling Google Cloud.

```powershell
$env:PYTHONPATH = (Resolve-Path src).Path
& .\.venv\Scripts\python.exe tools/cloud_preview.py --config .\runs\cloud.local.json --out .\runs\cloud-preview.json
```

To size persistent storage from local evidence, make a private copy of `configs/cloud-storage.example.json`. Provide disjoint materialized roots, audited cell directories and the proposed cell and retry counts. The inventory records file counts and byte lengths, sizes traces at 150% of the largest observed cell and keeps archive and backup allocations visible. Temporary-space requirements and the planned counts come from the operator configuration.

```powershell
& $controller tools/cloud_storage.py --config $storageConfig --out $storageInventory
$storageDigest = (Get-FileHash -Algorithm SHA256 -LiteralPath $storageInventory).Hash.ToLowerInvariant()
& $controller tools/cloud_preview.py --config $cloudConfig --storage-inventory $storageInventory `
    --storage-inventory-sha256 $storageDigest --out $previewPath
```

The preview gives argv vectors for quota, image and machine inspection, candidate creation and scoped stop. Check capacity and quota in the chosen project. Windows Server 2022 and 2025 currently support G2 L4. Google documents driver R580 or later for G2. Check the exact image and driver against the pinned worker when qualifying that host. [Windows image compatibility](https://docs.cloud.google.com/compute/docs/images/os-details) · [GPU driver guide](https://docs.cloud.google.com/compute/docs/gpus/install-drivers-gpu)

Apply after explicit project, funding and execution approval. The plan uses a standard VM, private networking, retained disks and an absolute UTC `STOP` deadline that remains fixed across a restart. Inspect existing resources before applying. The forecast prices compute and Windows for the authorized timebox and persistent disk for the configured retention. It carries separate transfer, service and uncertainty assumptions. Actual provider costs require reconciliation. [Create command reference](https://docs.cloud.google.com/sdk/gcloud/reference/compute/instances/create) · [VM run-time limits](https://docs.cloud.google.com/compute/docs/instances/limit-vm-runtime)

Use `setup.ps1 -Device cuda` on the authorized guest or the offline wheelhouse invocation. Verify the Windows CPU fixture gate and record the target-host runtime profile. Keep source, model and archive storage, private data and independently retained checkpoints in their approved locations. After returning the restricted archive and confirming an independent backup and digest, use the scoped stop command and verify the stopped VM and retained disks. VM-specific detachment, recovery, throughput and billing still require authorized host qualification.

Run `-Route 'Cloud platform qualification' -BudgetSeconds 90` for the local Windows operational fixture. It checks the offline cloud preview, detached launcher exit with a space and Unicode in the path, explicit stop with a preserved checkpoint, callback timeout and process-tree cleanup. The model transport suite also exercises a silent worker startup. Each model connection caps a silent response at 300 seconds, or 900 seconds for an index request above 512 documents. The parent watchdog still enforces the shorter stage or campaign deadline. The worker log records when model files passed validation and startup began. A timed-out connection is closed and the failure remains in the retained logs.
