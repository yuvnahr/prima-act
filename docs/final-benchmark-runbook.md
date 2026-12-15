# Final engineering verification and benchmark handoff

Use this reference for historical reproduction and registration details. Start a new two-host study with the [launch checklist](launch-checklist.md). The standalone commands below do not carry split custody.

The final development profile uses the already exposed WikiFactDiff comparison partition and existing pinned CUDA model bundle. It exercises the strict-release mechanisms with controlled interventions. The separate estimation and confirmatory studies require their own authorized plans and inputs. [Claim register](research-question-and-claims.md) · [Engineering verification](final-engineering-review.md)

## Setup and offline verification

Follow the Windows setup instructions for MSYS2 UCRT64 and the separate CPython 3.14 controller and model-worker environments. An offline collaborator needs the authorized model files, wheelhouse when reinstalling, and development partition. Verify hashes before accepting any transferred material. Set the following paths from the project root. The examples use absolute paths and allow spaces.

```powershell
$controller = (Resolve-Path '.venv/Scripts/python.exe').Path
$worker = (Resolve-Path '.model-venv/Scripts/python.exe').Path
$library = (Resolve-Path 'build/libprima_act_native.dll').Path
$models = (Resolve-Path 'datasets/models/models-cuda.json').Path
$development = (Resolve-Path '<authorized exposed development directory>').Path
$output = Join-Path $PWD 'runs/final-development-v1'
$env:PYTHONPATH = "$PWD/src"
$env:PRIMA_NATIVE_LIBRARY = $library
& $controller tools/check_sources.py
& $controller -m pytest -q
& $controller -m prima_act.benchmarks.research_bundle verify --bundle benchmark-readiness/20261204-acquisition
```

The native Release library path depends on the selected build layout. For command-line discovery without `PRIMA_NATIVE_LIBRARY`, the loader searches `build/Release` and `build` for the platform library filename. The [platform matrix](final-engineering-review.md) lists the executed tests. [Windows collaborator setup](windows-collaborator.md)

## Preflight and bounded live development

Use the matching authorized development manifest and models listed in the profile. Preflight reads the public development partition, reports its planned offers, exact source and binary pins, estimated seconds and wall cap, and checks output volume capacity. It requires 512 MiB output headroom and a CUDA model environment matching the pinned manifest. The local GPU must fit the cached model bundle. The job runs with a 3,450-second outer ceiling including 150 seconds reserved for finalization. Cold indexing, process startup, warm-up and retries count toward the job wall. Model download or rebuilding the environments happens separately before preflight. [Frozen profile](../configs/final-development-v1.json)

```powershell
$arguments = @('tools/measure_development_v2.py', 'final-development', '--development', $development,
    '--out', $output, '--library', $library, '--models', $models, '--worker-python', $worker, '--device', 'cuda')
& $controller @arguments --plan-only
```

For a fresh authorized run, save preflight to a new execution manifest. The execution manifest in the published evidence records an earlier run. Preserve it with that run. Save the fresh manifest while the source checkout is clean.

```powershell
$runId = [DateTime]::UtcNow.ToString('yyyyMMdd-HHmmss') + '-' + [Guid]::NewGuid().ToString('N').Substring(0, 8)
$execution = "benchmark-readiness/final-development-execution-$runId.json"
if (Test-Path -LiteralPath $execution) { throw 'Choose a new execution manifest path' }
$plan = (& $controller @arguments --plan-only) -join "`n"
if ($LASTEXITCODE -ne 0) { throw 'Development preflight failed' }
$null = $plan | ConvertFrom-Json
[IO.File]::WriteAllText((Join-Path $PWD $execution), "$plan`n", [Text.UTF8Encoding]::new($false))
git add -- $execution
if ($LASTEXITCODE -ne 0) { throw 'Could not stage the execution manifest' }
& $controller -m prima_act.benchmarks.git_attribution --manifest configs/project-coauthors.txt --commit 'Freeze the exposed development run'
```

Commit only this manifest after the tested source revision and publish both commits to the intended GitHub branch. The runner checks the committed manifest bytes, original source tree and executing host's environment. Run the measured command only under the approved development budget.

```powershell
& $controller @arguments --execution-manifest $execution
& $controller @arguments --report-only
```

The parent owns the worker process tree on Windows. Exit 0 means all requested cells and offline reproduction completed. Exit 124 means the wall expired. Keep `planned.json`, `execution.json`, any `grid.json`, the original intervention receipt, sealed cell directories, partial journals and logs. Exit 1 or another nonzero worker code needs investigation. If the original run failed with time remaining, resume using the same arguments plus `--resume --seconds <remaining-whole-seconds>`. The original and recovery executions stay separately identifiable. Use `--report-only` offline after the grid is durable. An incomplete grid writes `report-partial.json` with public capture coverage and bounds before any truth join. A complete audited grid writes `report-offline.json` with paired scoring. The planned ledger names every arm even if the worker stops before creating the realized grid.

Keep raw directories and model files private. After an authorized quick-profile run, explicit compact publication can include the project trailers:

```powershell
.\Publish-QuickResults.ps1 -RunPath '<actual quick-profile run>' -Push -Attribution configs/project-coauthors.txt
```

That publisher accepts the existing quick run format. The final-development runner produces a separate audited grid and requires a sanitized export for publication. Do not publish raw prompts, traces or protected membership. Any reused exact input IDs in traces stay inside the private evidence.

Regenerate the permitted compact release and manuscript figure from sealed, authorized raw observations. The export verifies the immutable producing plan and regenerates the independent audit before collecting anything for publication.

The operating figure uses the checked public evidence. Rebuild its SVG and exact CSV and JSON source tables with
`tools/operating_exhibits.py --release benchmark-readiness/20261205-final-engineering --out <new-directory>`.
The figure labels the observed open-loop sessions, the unsigned template conditions and the opportunity scenario
separately. The closed stress workload had zero publications. It supplies a coverage observation and gives no
estimate of harm among future publications.

```powershell
& $controller tools/final_evidence.py --run $output --development $development --execution-manifest $execution `
    --out 'runs/verified-public-export'
& $controller tools/final_evidence.py --verify --out 'benchmark-readiness/20261205-final-engineering/development'
```

Pass `--expected-sha256` with the compact manifest's SHA-256 from a separately trusted release or checked-out commit. Verification rebuilds the CSV, table, figure and report from the compact observations. Independent raw replay still requires the authorized raw directory and associated sources. Preserve the output of `research_history` separately for the historical run.

The top-level package also verifies its source commitments, restricted archive ledger and manuscript tables. An authorized collaborator can regenerate the packing evidence offline and verify both raw directories after importing the restricted archive.

```powershell
& $controller tools/verify_final_release.py --release 'benchmark-readiness/20261205-final-engineering' `
    --expected-sha256 '<trusted release manifest SHA-256>'
& $controller tools/archive_final_experiments.py --id 20261205-150254-5a5139a5 `
    --reuse '<raw strict-reuse run>' --packing '<raw packing run>' --out '<new restricted archive.zip>'
& $controller -m prima_act.benchmarks.research_archive --archive '<restricted archive.zip>' `
    --sha256 '<separately communicated SHA-256>' --out '<restricted import directory>'
& $controller tools/final_packing_evidence.py --run '<imported archive directory>/packing' `
    --execution-plan 'benchmark-readiness/20261205-final-engineering/packing-execution-plan.json' --out '<new sanitized projection.json>'
```

Add `--versionqa-data '<authorized public dataset root>'` to the release verifier to regenerate the VersionQA coordinates and source lineages for both domains from their pinned originals. The compact check compares the domain-specific counts and archived hashes against the earlier acquisition inventory.

The original `development` kit and model files use their own authorized transfer path. The ZIP keeps exact raw artifacts and execution receipts. The exporter verifies each archived member before publishing the ZIP to a new path. A local rebuild matched the bytes of all 135 entries and the saved inventory. The original archive's manifest entry carried its creation timestamp. New exports use fixed ZIP entry metadata. A different compression implementation may produce a different outer digest with the same verified member bytes. CPU and CUDA execution times need separate reports.

From a full clone, verify the compact release and replay both restricted development diagnostics in one command. The verifier authenticates the ZIP, extracts into temporary storage and compares the reproduced strict-retry and packing observations with the published package. It starts no model. Use `--restricted-archive-sha256` with the separately trusted digest of a rebuilt ZIP.

```powershell
& $controller tools/verify_final_release.py --release 'benchmark-readiness/20261205-final-engineering' `
    --expected-sha256 '<trusted release manifest SHA-256>' `
    --restricted-archive '<restricted archive.zip>' --development $development
```

### Restricted replay kit

For an authorized offline handoff, send one restricted kit containing the raw ZIP, the five files needed for the exposed comparison replay and a Git bundle of the exact published `main` history. The kit excludes model weights, calibration inputs, the other development partitions and protected data. Record the published revision and compact manifest digest through a trusted channel. Export requires the authenticated original raw ZIP listed in the release and verifies the two replays before packaging.

```powershell
git fetch origin main
$revision = '<trusted full GitHub commit>'
$releaseSha = '<trusted release manifest SHA-256>'
& $controller tools/final_replay_kit.py export --revision $revision --release-sha256 $releaseSha `
    --archive '<original restricted archive.zip>' --development $development --out 'runs/final-replay-kit.zip'
```

Share the printed kit SHA-256 separately. An offline device with the trusted source already on disk can go straight to replay. If it starts with only the kit, authenticate the ZIP and extract its single source bundle first. The Windows example assumes Git and the prepared offline controller environment are available.

```powershell
$kit = (Resolve-Path '<restricted final-replay-kit.zip>').Path
$kitSha = '<trusted ZIP SHA-256>'
if ((Get-FileHash -Algorithm SHA256 -LiteralPath $kit).Hash -ine $kitSha) { throw 'Invalid kit digest' }
$bundle = Join-Path $PWD 'verified-replay-source.bundle'
$toolSource = Join-Path $PWD 'verified-replay-tool-source'
if (Test-Path -LiteralPath $toolSource) { throw 'Choose a new tool source directory' }
Add-Type -AssemblyName System.IO.Compression.FileSystem
$zip = [IO.Compression.ZipFile]::OpenRead($kit)
try {
    $source = @($zip.Entries | Where-Object { $_.FullName -cmatch '^\d{8}-\d{6}-[0-9a-f]{8}/source\.bundle$' })
    if ($source.Count -ne 1 -or $source[0].Length -gt 512MB) { throw 'Invalid source bundle entry' }
    [IO.Compression.ZipFileExtensions]::ExtractToFile($source[0], $bundle, $false)
} finally {
    $zip.Dispose()
}
git init --quiet $toolSource
if ($LASTEXITCODE -ne 0) { throw 'Git initialization failed' }
git -C $toolSource bundle verify $bundle
if ($LASTEXITCODE -ne 0) { throw 'Git bundle verification failed' }
git -C $toolSource fetch --no-tags $bundle refs/remotes/origin/main
if ($LASTEXITCODE -ne 0 -or (git -C $toolSource rev-parse FETCH_HEAD) -cne $revision) { throw 'Unexpected source revision' }
git -C $toolSource -c core.autocrlf=false checkout --quiet --detach $revision
if ($LASTEXITCODE -ne 0) { throw 'Source checkout failed' }
Set-Location -LiteralPath $toolSource
$env:PYTHONPATH = "$PWD/src"
```

The replay command verifies and imports the kit, restores the pinned source into a fresh checkout, replays both diagnostics and writes a private `receipt.json`. The operator supplies a host label for the receipt. Record whether it is a different physical device in the independent handoff record. The replay starts no model and reproduces captured observations without measuring runtime on the receiving device.

```powershell
& $controller tools/final_replay_kit.py replay --kit '<restricted final-replay-kit.zip>' `
    --kit-sha256 '<separately supplied kit SHA-256>' --revision $revision --release-sha256 $releaseSha `
    --operator-host '<authorized host label>' --out '<new private replay directory>'
```

Keep the kit and replay receipts in the authorized store. After a failed import, retain the failed output for diagnosis and rerun into a new directory. The existing [Windows setup instructions](windows-collaborator.md) cover the controller and wheelhouse for machines without a prepared environment.

## Independent correction reviews

The saved B06 census contains **0 of 200** independent natural groups. Keep all review files in private custody. Use only separately authorized development captures. The default packet is capped at 12 distinct proposals. For the expanded packet add `--correction-v2 --all-correction-cases` to the preparation command. This enumerates available sealed B07 and B07-001 occurrences. Collect further independent development histories if the pool is insufficient. Repeated offers cannot fill the gap.

For expanded import add `--family-frame $frame --family-frame-sha256 $framePin` to the command below. The custodian supplies a separately pinned UTF-8 JSON object with integer `schema` 1, `kind` equal to `B06-development-frame`, the exact `packet_sha256`, a `families` object mapping every group ID to its connected family SHA-256, and arrays `exposed` and `held_out` of excluded family hashes. Derive these from the reviewed source registry, prior-use journal and locked holdout. A hash alone cannot establish independence. Reject unreviewed histories, duplicates and conflicting mappings. Retain the frame with the import.

Read `independence.missing_groups` and `pending` in `correction-review-census.json`. Obtain two independent responses per case and separate adjudication for disputes. Preserve the approved import digest outside the run. The controller reads judgments only after sealing all candidate captures. Timed novel outputs remain unresolved pending review. A complete development census grants no protected approval. Keep held-out labels and protected calibration separate. See the [repair report](final-repair-report.md).

Prepare `--correction-v2` under `prima_act.benchmarks.research_review` with the original authorized raw root, pinned dataset root, reservation candidate file and a new private output directory. Generate individual handouts with the coordinator's assignments and `--reviewer-id`. A case ID identifies the actual demand, snapshot and seal. The handout omits arm labels, observed outcomes and other assignments. Use the supplied pseudonym, enter the UTC timestamp and record `correct`, `incorrect` or blank if unresolved. [B06 handout commands](acquisition-runbook.md)

For example, a synthetic response with a citation that supports proposal 1 and contradicts proposal 2 is `correct` for proposal 1 and `incorrect` for proposal 2. Two reviewers submit independently. A third assigned reviewer resolves a disagreement while both original submissions remain in the record. The custodian verifies the actual people and their independence, binds their assigned case IDs and exact response file digests in an approval receipt, and supplies the trusted receipt digest independently. No script grants that approval.

```powershell
$correctionApproval = '<custodian receipt.json>'
$correctionDeadlineNs = (Get-Content -LiteralPath $correctionApproval -Raw | ConvertFrom-Json).deadline_ns
& $controller -m prima_act.benchmarks.research_review --raw '<authorized raw run>' `
    --correction-packet '<private correction.json>' --review '<first private form.csv>' --review '<second private form.csv>' `
    --review-approval $correctionApproval --review-approval-sha256 '<trusted SHA-256>' `
    --deadline-ns $correctionDeadlineNs --out '<new private adjudication directory>'
```

## Later studies

| Workflow | Status and operation |
| --- | --- |
| Historical quick planning | `.\Run-QuickBenchmarks.ps1 -PlanOnly -BudgetSeconds 18000` forecasts the original five-hour profile. Existing `development-v2` planning also takes `-IncludeCertificates`. |
| Bounded final development | Run preflight and the opt-in replay above using the audited exposed kit. |
| Independent estimation | Requires a scoped prospective manifest, independently reviewed truth, connected-history accounting and explicit authorized use. Use the paired strict delivery endpoint and its bounded missingness from the claim register. |
| Historical confirmation | Wait for custodian approval, disjoint exposure and protected calibration, verified independent host transfer, and a powered decision design. The historical launcher and thresholds remain documented separately. [Campaign protocol](benchmarks.md) |

The new scoped status distinguishes input integrity, development asset availability, eligibility to freeze, independent authorization to run, audited run completeness and support for a registered claim. `Prepare-Research.ps1 -Mode Verify -Offline` checks the current inputs. `-Mode Report` renders the saved receipt as a historical snapshot. For future protected operations provide the attestation and its trusted digest through `-StudyAttestation` and `-StudyAttestationSha256`. The direct Python protected commands accept `--study-attestation` and `--study-attestation-sha256` and check them before starting a model. The attested plan embeds its scope, design mode and exact operation parameters and file hashes. The separate protected calibration authorization excludes the later outcome decision. The new estimation and confirmation templates lack operational authorization. [Estimation template](../configs/final-estimation-template-v1.json) · [Calibration template](../configs/final-calibration-template-v1.json) · [Confirmation template](../configs/final-confirmation-template-v1.json)

The B02 development pilot derives its warm schedule from the sealed cold trace and seals all 18 comparable warm cells before scoring them. The capacity and instrumentation controls use the reference selected from those audited development scores. A same-source checkpoint can retain a sealed capture before its score exists and finish the scoring on resume.

For the legacy WikiFactDiff calibration, freeze, primary and secondary commands, pass `--reservation-data`, `--exposure-registry` and `--development-use-journal` together with the study attestation. The PowerShell launcher passes these from `-DatasetRoot`, `-TransferExposureRegistry` and `-DevelopmentUseJournal`. The registry's `WikiFactDiff` entry covers `release_fresh`, `prefix_risk`, `exact_diagnostics`, `temporal_confirm` and `prima_act`. Each source needs independently authenticated history, including evidence for an empty history. The public frame groups candidate lineages by subject and normalized prompt without reading answer objects. It treats duplicate or unresolved identities conservatively. The admission check verifies that every scheduled identity belongs to an approved family and that calibration and final schedules use disjoint families. The earlier unknown histories and historical artifacts are preserved.

```powershell
& $controller -m prima_act.benchmarks.research_reservations --data $data --frame WikiFactDiff
& $controller -m prima_act.benchmarks.research_reservations --use-journal $privateJournal
```

For the independent paired study, the custodian supplies a frozen public schedule and a separate truth file. The public plan contains only opaque offer and family IDs, questions, source bytes, arrivals, deadlines, edits, retrieval depth, and randomized arm order. The registration pins both files and sets `execution.wall_seconds` and `execution.minimum_output_free_bytes`. The private truth file has schema 1 and an exact offer `cases` map. Each case binds `demand_sha256` to the canonical `[family, question]`, lists sorted governing `sources`, and maps signed-off snapshots to answer aliases, citation support sets and independent provenance. The snapshot key hashes canonical `[source, revision, source_sha256]` triples with `null` for missing revision and hash. Preserve absent or unresolved labels in the analysis bounds.

Build a current `design_schema` 1 registration with the target Windows host's actual worker profile. The registration pins the complete worker provenance, including the nested runtime, model manifest, worker script, native library, interpreter environments, tokenizer and source tree. The independently approved attestation binds the exact files, parameters and exposure frame. The separate [crossed registration and execution guide](paired-registration.md) defines the build inputs, timing formulas, custody evidence and trusted execution checkpoints.

Use public schedule schema 2 for the crossed study. Each block's frozen `order` contains the registered arm IDs and supplies the same offers and edits to every arm. Depth comes from each arm ID. The five fixed32 controls isolate retry stages. Full100 repeats restart and independent reuse, and `prefix-c` applies C's adaptive retrieval under the shared strict serving policy. Set `ranked_context_control` in the registration and include `fixed32-ranked-context` in every block to compare with a conventional retrieve–generate–cite policy. The scorer estimates the reuse-by-depth interaction on each common offer and retains bounded outcomes for incomplete blocks. The narrow schema 1 design takes a single `retrieval` per block and five policy IDs. [Crossed estimation template](../configs/final-estimation-template-v2.json)

Run the unsigned template preflight from a fresh clone to list the planned arms and missing inputs. For a frozen roster, preflight adds the grid commitment, connected-group count, per-arm offers, scheduled windows and registered wall and output requirements. It verifies the raw digest of a supplied truth file. Truth decoding occurs during explicit offline scoring. Model startup and independently approved eligibility checks have separate commands.

```powershell
& $controller -m prima_act.benchmarks paired-study --plan-only --registration configs/final-estimation-template-v2.json
```

```powershell
$paired = @('-m', 'prima_act.benchmarks', 'paired-study', '--public', $publicSchedule,
    '--truth', $privateTruth, '--registration', $estimationRegistration, '--out', $newPrivateRun,
    '--library', $library, '--models', $models, '--worker-python', $worker, '--device', 'cuda')
& $controller @paired --plan-only
```

Wait for independent authorization before the next commands. Use the independently verified exposure inputs and trusted execution anchor described in the crossed registration guide. The Windows Job Object supervises the model process tree. Choose an allocation within the approved cumulative wall. Exit 124 indicates deadline or operator stop. Recovery repeats all arms in an interrupted block and carries forward only previously committed complete blocks. Use `--verify-execution` for read-only checks. `--audit-only` commits irreversible scoring closure before decoding truth and counts all scheduled offers, including incomplete blocks.

Finish any measurement recovery before `--audit-only`. The audit seals the available completed blocks and the expected truth digest in `scoring-input.json` before reading private truth. The seal closes the run to further inference, including if scoring is interrupted. Rerun `--audit-only` to finish scoring from the same closure.

The `cluster-estimation-v2` report keeps the prescheduled denominator for yield and reader cost. It reports equal-block yield bounds separately. If the registration fixes a stratum mixture, apply it to both yield and reader CUDA means and ratios within each resample. Actual reader CUDA totals remain physical totals. Incomplete physical cost measurements and zero reference time leave the ratio unavailable. Use `analysis_draws` and `analysis_seed` in the frozen registration to reproduce the interval, leave-one-group-out range and uncertainty suppression. Concurrent audit and model execution on the same Windows output directory fail the study lock.

The `cluster-estimation-v3` report adds cross-depth and adaptive-C contrasts to those paired estimates. It separately reports the Full100 reuse effect minus the fixed32 reuse effect, using the four paired outcomes for each offer. Its interval resamples connected groups when all four outcomes are available throughout the study. The missing-outcome bounds use every scheduled offer.

New B10 results use `factorial-connected-v2`. The analysis keeps repeats together, merges blocks that share a history and counts timely publications with unresolved truth as unknown strict outcomes. It reports paired bounds over all planned arms and keeps timing and physical cost coverage separate. Current campaign reports verify the recorded B10 statistics before rendering the connected analysis. Use `report --historical-analysis` for vintage tables. Use `secondary_audit --factorial-analysis factorial-connected-v2` to regenerate a connected analysis from an archived quick-panel run, including partial arms.

```powershell
$authorization = @('--study-attestation', $approvedScope, '--study-attestation-sha256', $trustedScopeSha256)
$custody = @('--exposure-registry', $reviewedFrame, '--development-use-journal', $useJournal,
    '--execution-anchor', $independentAnchor)
& $controller @paired @authorization @custody --init-execution-anchor
# Obtain $trustedHead from the custodian after initialization and after each state-changing call.
& $controller @paired @authorization @custody --execution-anchor-sha256 $trustedHead --wall-seconds $allocatedSeconds
& $controller @paired @authorization @custody --execution-anchor-sha256 $trustedHead --verify-execution
& $controller @paired @authorization @custody --execution-anchor-sha256 $trustedHead --audit-only
```

Later authorized historical confirmation continues to use the original endpoint and registration. Run this command only after the independent historical confirmation gates have cleared. Set a separate private target for the repeat.

The confirmation freeze records the attested decision rule, simulation commitment and independently justified range of independent block counts. It checks the planned block count before writing a registration. The live primary launcher verifies the same values against the trusted power receipt. Current estimation and natural reports use `guarded-v3`, which merges blocks sharing a family and keeps unknown strict outcomes in the paired bounds. A registered `guarded-v2` study uses its recorded decision rule. Use `--historical-analysis` for the vintage interpretation.

New B09–B11 executions seal the complete inference grid before decoding the held-out scoring judgments. A
changed truth file aborts scoring and leaves the inference seals available for audit. Retained earlier secondary
reports keep their original execution identities.

On Windows, `Run-Benchmarks.ps1` preserves the stage request, separate stdout and stderr streams, and the terminal Job Object receipt under `logs/` for every started stage. Default stage deadlines use twice the existing stage forecast with a 60-second floor. Supply `-WallSeconds` to tighten the total command budget and reserve time for the report. `-MinimumFreeMiB` controls the output-drive headroom check. The launcher records a deadline or an operator stop as partial and accepts a successful stage only after matching the exact request and verifying that its process tree exited. Creating `logs/<stage>.stop-requested` stops the named stage without deleting its partial artifacts. The terminal receipt contains process-tree CPU time in nanoseconds, separate from worker operation and reader CUDA time.

For an offline check with the installed controller and wheel cache, use the fixture path below. It loads no model and preserves the historical quick profile's separate 18,000-second planning path.

```powershell
.\Run-Benchmarks.ps1 -FixturesOnly -ControllerPython $controller -Wheelhouse $wheelhouse -OutputRoot $newRun -WallSeconds 360
```

```powershell
& $controller -m prima_act.benchmarks primary --prepared $protectedPrepared --registration $confirmationRegistration `
    --library $library --models $models --worker-python $worker --device cuda --out $newPrivateConfirmation @authorization
```

The VersionQA and LongMemEval protected commands require `--transfer-schedule` with schema 1 and a `cases` map. Each case may have a `group` and a public `stream_after` pair `[source_id, revision]`. LongMemEval can also supply the retimed public `question`. The sequential runner looks under `datasets/schedules/` for `versionqa-software.json`, `versionqa-legal.json` and `longmemeval.json`. The approval pins the schedule and the independent review bytes separately. The scoped transfer routes seal their public grid and all traces before opening scoring annotations and oracle judgments. LongMemEval uses opaque serving IDs and retains native IDs for the private offline join. The direct and sequential protected routes still need independent rehearsal with eligible panels.

After a later B07 run, generate a draft decision with `prima_act.benchmarks report --run <authorized run> --out <new private report>`. The `claim_decision` member binds the registered source, registration digest, audited grid and recomputed decision. Its `subject` is the exact object an independent reviewer can approve after reproducing the analysis. Pass the resulting receipt and its separately trusted digest via `--claim-approval` and `--claim-approval-sha256` when regenerating into a new output directory. A receipt binds the subject, its independent reviewer, `schema: 1`, `namespace: production` and `disposition: approved`. The statistical and run eligibility gates still apply. Use `--historical-analysis` separately for prior rule reproduction.

Reproduce the CPU-only planning simulation with `python -m prima_act.benchmarks.final_power --protocol configs/full-decision-simulation-v2.json --out <new-json-file>`. It calls the guarded primary gain-then-efficiency decision, applies Bonferroni bounds across the declared synthetic family and retains nominal 95% intervals separately. The frozen example has eight scenarios with 64 campaigns each. It models a fixed block budget, includes missing pairs in the planned denominator, and reports Wilson Monte Carlo intervals even for zero decisions. The expected run hours are a planning assumption based on time per arm-offer. For a prospective high-draw study, freeze a separate protocol with its actual available groups, contrast family, error process and justified runtime before adopting any decision thresholds. The legacy simulation remains available without `--protocol`.

Use `configs/full-decision-guarded-v3-smoke.json` with the same command to check the `guarded-v3` rule on a tiny synthetic protocol. It keeps deliberately withheld strict outcomes and missing cells in the prescheduled denominator. Its sample size supports an implementation check.

The shared-restart protocols use 218 scheduled blocks of eight offers and the four registered edit strata. Each uses the same restart outcomes and costs across four contrasts. The original protocol reproduces `guarded-v2`. The newer protocol runs `guarded-v3`, retains all planned pairs when whole blocks are absent, and joins repeated histories before interval construction. Its independent arithmetic enumerates the strict outcomes compatible with unresolved arms. The report includes simultaneous coverage, false decisions and Monte Carlo uncertainty. The model-hours estimate counts the shared restart arm once. The simulations use synthetic histories.

```powershell
& $controller -m prima_act.benchmarks.final_power --protocol configs/shared-family-simulation-v3.json --out $newSimulationJson
& $controller -m prima_act.benchmarks.final_power --protocol configs/shared-family-simulation-guarded-v3.json --out $newGuardedSimulationJson
```

The original protocol uses 80 campaigns per scenario. The guarded-v3 protocol uses 64 and its repeated-history scenario joins 218 scheduled blocks into 109 connected histories. Both use 399 bootstrap draws per contrast. The 1,024-offer scenario leaves 90 independent blocks unavailable and keeps them in the denominator. A prospective power receipt still needs independently justified parameter ranges and counts for the actual study.
