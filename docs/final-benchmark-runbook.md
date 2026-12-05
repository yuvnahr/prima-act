# Final engineering verification and benchmark handoff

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

Before live execution, preserve the preflight JSON bytes as a committed execution manifest. Commit only that manifest after the tested source revision, and push both commits to the intended GitHub branch. The runner checks that the manifest from the working tree equals the committed blob, its original source tree is present and its environment pins match the executing host. Then run on the approved machine:

```powershell
$execution = 'benchmark-readiness/20261205-final-engineering/execution-plan.json'
& $controller @arguments --execution-manifest $execution
& $controller @arguments --report-only
```

The parent owns the worker process tree on Windows. Exit 0 means all requested cells and offline reproduction completed. Exit 124 means the wall expired; keep `planned.json`, `execution.json`, any `grid.json`, the original intervention receipt, sealed cell directories, partial journals and logs. Exit 1 or another nonzero worker code needs investigation. If the original run failed with time remaining, resume using the same arguments plus `--resume --seconds <remaining-whole-seconds>`. The original and recovery executions stay separately identifiable. Use `--report-only` offline after the grid is durable to regenerate tables from audited cells. The planned ledger names every arm even if the worker stops before creating the realized grid. Analysis after interruption may retain unmatched offers and requires missingness bounds.

Keep raw directories and model files private. After an authorized quick-profile run, explicit compact publication can include the project trailers:

```powershell
.\Publish-QuickResults.ps1 -RunPath '<actual quick-profile run>' -Push -Attribution configs/project-coauthors.txt
```

That publisher accepts the existing quick run format. The final-development runner produces a separate audited grid and requires a sanitized export for publication. Do not publish raw prompts, traces or protected membership. Any reused exact input IDs in traces stay inside the private evidence.

Regenerate the permitted compact release and manuscript figure from sealed, authorized raw observations. The export verifies the immutable producing plan and regenerates the independent audit before collecting anything for publication.

```powershell
& $controller tools/final_evidence.py --run $output --development $development --execution-manifest $execution `
    --out 'runs/verified-public-export'
& $controller tools/final_evidence.py --verify --out 'benchmark-readiness/20261205-final-engineering/development'
```

Pass `--expected-sha256` with the compact manifest's SHA-256 from a separately trusted release or checked-out commit. Verification rebuilds the CSV, table, figure and report from the compact observations. Independent raw replay still requires the authorized raw directory and associated sources. Preserve the output of `research_history` separately for the historical run.

## Independent correction reviews

Prepare `--correction-v2` under `prima_act.benchmarks.research_review` with the original authorized raw root, pinned dataset root, reservation candidate file and a new private output directory. Give each reviewer the selected occurrence rows in `correction-form.csv` plus the corresponding evidence and proposals in `correction.json`. A case ID identifies the actual demand, snapshot and seal. The packet omits arm labels and observed outcomes. A reviewer copies their assigned pseudonym and UTC timestamp into the form and records `correct`, `incorrect` or a blank if unresolved.

For example, a synthetic response with a citation that supports proposal 1 and contradicts proposal 2 is `correct` for proposal 1 and `incorrect` for proposal 2. Two reviewers submit independently. A third assigned reviewer resolves a disagreement while both original submissions remain in the record. The custodian verifies the actual people and their independence, binds their assigned case IDs and exact response file digests in an approval receipt, and supplies the trusted receipt digest independently. No script grants that approval.

```powershell
& $controller -m prima_act.benchmarks.research_review --raw '<authorized raw run>' `
    --correction-packet '<private correction.json>' --review '<first private form.csv>' --review '<second private form.csv>' `
    --review-approval '<custodian receipt.json>' --review-approval-sha256 '<trusted SHA-256>' `
    --deadline-ns <approved-nanoseconds> --out '<new private adjudication directory>'
```

## Later studies

| Workflow | Status and operation |
| --- | --- |
| Historical quick planning | `.\Run-QuickBenchmarks.ps1 -PlanOnly -BudgetSeconds 18000` forecasts the original five-hour profile. Existing `development-v2` planning also takes `-IncludeCertificates`. |
| Bounded final development | Run preflight and the opt-in replay above using the audited exposed kit. |
| Independent estimation | Requires a scoped prospective manifest, independently reviewed truth, connected-history accounting and explicit authorized use. Use the paired strict delivery endpoint and its bounded missingness from the claim register. |
| Historical confirmation | Wait for custodian approval, disjoint exposure and protected calibration, verified independent host transfer, and a powered decision design. The historical launcher and thresholds remain documented separately. [Campaign protocol](benchmarks.md) |
