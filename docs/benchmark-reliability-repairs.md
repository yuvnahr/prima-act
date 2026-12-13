# Benchmark reliability repairs

The original single-host controller and shared launchers were reviewed from `0778732321eefab8094f224e20797829c879e4d1`. The three original PowerShell wrappers retain their baseline bytes. This handoff covers local engineering qualification. The December 12 receipts retain their original evidence grades. [Campaign operations](campaign-operations.md) · [Benchmark runbook](final-benchmark-runbook.md) · [Paired registration](paired-registration.md) · [December 12 evidence](../benchmark-readiness/20261212-local-qualification/README.md)

## Wall and admission

The original 10 s targeted B03 preview suggested 30 additional seconds. A 40 s allocation still missed. The complete work takes a 30 s reservation and preview allows 15 s of initial dispatch. The reserve is the integer budget divided by ten, bounded to 2–600 s. The fixed-work calculation recomputes it at each candidate total up to 18,000 s. With no earlier stop, the additional authorized session seconds at budgets 10, 40, 47, 48, 49 and 50 are **39, 9, 2, 1, 0 and 0**. At 49 s the 4 s reserve leaves exactly 45 s.

Use `required_ns <= available_ns` for whole-work admission. Round a requirement up to nanoseconds and retained availability down. A dispatch shortfall is additional usable work time inside that attempt. It does not change a parent or provider stop. A new-session recommendation includes its own dispatch and reserve. An omitted row in a multi-route preview reports the minimum total for its fixed selected prefix and unit. Route selection can change with budget. Use its scoped plan command to re-evaluate the new session. Install any partition override in a copy beside the original config so its relative bindings still resolve. Stress levels, BEIR sweep corpora and BEIR wire corpora have separate partition IDs and follow-up selectors. Follow-ups exclude independently verified complete units.

The watchdog and controllers take the earliest applicable stop. UTC is converted conservatively on entry and reconsidered on resume. Admission is checked after durable checkpoints and again before dispatch. The Phase D block allowance still reserves registration windows, startup, cleanup and finalization. Configuration and protected approval are independent gates. [Campaign planner and dispatch](../src/prima_act/benchmarks/campaign.py) · [Watchdog and wall arithmetic](../src/prima_act/benchmarks/quick_process.py) · [Named admission](../src/prima_act/benchmarks/approved_campaign.py) · [Paired admission](../src/prima_act/benchmarks/paired_study.py)

## Timing and storage evidence

Previously unrelated fingerprints containing only `x` or `y` matched on missing fields, and a history row missing `id` raised `KeyError`. The local loader now checks a canonical stage-relative path, the artifact digest and the receipt's workload. Bad rows increment redacted reason counts while valid neighbors remain usable. B00/B01/B03 retain their narrower legacy comparison on complete host, revision and working-source fields. B01's shared receipt still adds zero measured work. Other reusable observations require the current source, tree, installation, interpreter and engine pins, runtime, protocol, complete workload, and cold start. Legacy measured receipts remain readable for evidence projection. They need complete current bindings to contribute timings. Optional `timing_history` specifies a directory of prior quick runs. A verified local 50 s B03 observation in the regression raises the reservation from 30 to 60 s and the exact preview total from 49 to 83 s. It preserves the full race workload. [History loader](../src/prima_act/benchmarks/quick.py) · [Fingerprint and forecast rules](../src/prima_act/benchmarks/quick_plan.py)

Measured qualification work requires an independently retained resource-profile digest. The profile binds the exact current subject emitted by a private preview. The subject incorporates the target host and source, workload and unit IDs, applicable engine, data and protocol inputs, and each destination volume. Reprofile if any binding changes. A profile records the complete observed duration, adds the existing 20% planning headroom, and preserves the existing reservation as a safety floor. Hard caps and scientific deadlines carry their original authority and interpretation. A higher comparable upper estimate requires new authority. A missing or stale profile leaves a nominal wall preview and blocks measured dispatch. Named and paired work use the same pricing interface with their own approved terms and pre-dispatch rechecks. [Resource profiles](../src/prima_act/benchmarks/resource_profile.py) · [Storage preflight](../src/prima_act/benchmarks/local_preflight.py)

For a private operator config, set `resource_profile` to an object with `path` and the independently retained `sha256`. For the original quick controller, provide the same binding in `PRIMA_BENCHMARK_RESOURCE_PROFILE` and `PRIMA_BENCHMARK_RESOURCE_PROFILE_SHA256`. The file uses integer `schema: 1` and a `work` mapping keyed by the preview's `work_id`. Each entry includes `subject_sha256`, `evidence_sha256`, `status: "complete/audited"`, `coverage: "complete_unit"`, `imported_units: 0`, `start_basis: "cold-uncached"`, integer `duration_ns` and `storage`. Here cold-uncached describes a fresh worker and no optional cache credit. A restored index required by the protocol remains a bound input. Paired resource records also split out `startup_ns`.

Measure additional simultaneous bytes for each actual destination in `storage`. Include logs, the next durable checkpoint, transient work, output and cache creation. Include custody, archive, backup, recovery and reserves as applicable. State zero explicitly for an applicable location with measured zero incremental bytes. The controller adds a 50% margin to the raw trace component once and sums jobs sharing a volume. Existing material earns credit only with verified evidence. The generic estimator conservatively takes no deductions. It checks free space, writes and flushes a probe, atomically renames it, tests cache hard links where used, then checks free space and time again before launch. Optional cache failures keep the audited uncached path under a cold allowance. Invalid shard bytes earn no credit. Drift continues with the uncached path. B00 checks the two source exports and the wheel installation and temporary footprint using actual Git and wheel sizes plus the installed controller as a floor. [Fixture gate](../tools/verify_fixture.py)

## Interface for a future outer controller

Use `named_admission(operation, approved_seconds, requested_seconds, entered_ns=…, now_ns=…, stop_ns=…, before_preflight=True)` or `paired_admission(first_pending_block_specs, now_ns=…, authorized_stop_ns=…, stop_ns=…, reserve_ns=…, startup_ns=…)` as a side-effect-free wall check. Pair it with `observed_resources(…)` for the exact same work ID, workload, host and destinations. A caller needs these fields before placing its own reservation.

| Field | Interpretation |
| --- | --- |
| `work_id`, `remaining_work_ids` | Exact first unit and remaining paired blocks. Qualification partition entries carry their own IDs. |
| `required_ns`, `components_ns` | Required complete wall and its bundled components in integer nanoseconds. Keep scientific deadlines in the registered workload. |
| `predicted_ns`, `hard_cap_ns`, `evidence_sha256`, `start_basis` | Comparable estimate with headroom, authorized cap, profile provenance and start basis. |
| `required_incremental_bytes` | List of destination roles, private paths and incremental bytes. Use `storage_volumes` before adding the outer reservation. |
| `reason_code`, `additional_work_seconds` | Timing or resource reason and shortfall. A fixed parent cutoff needs separate action. |
| `worker_dispatched: false`, `reservation_created: false` | The inner controller can emit this pair on a verified pre-reservation deferral. Match it to the expected unit and invocation. For paired work also verify the returned custody head. An absent result or unknown process/receipt state cannot establish zero exposure. |

For example, call `paired_admission` for one block containing all nine scheduled arms, then require its `admitted` result, a `priced` result from `observed_resources`, and zero additional bytes on each volume. The outer controller can skip reservation on a preflight deferral. The inner controller repeats admission with the actual clock and checkpoint state. If it defers after sealing a reservation, preserve and reconcile that reservation. Exit 3 means incomplete or deferred, 124 indicates timeout or cancellation, 2 indicates invalid input, and 1 indicates failure.

This synthetic block prices nine 75 s windows, 60 s startup, the 2 s block allowance, a 2 s finalization reserve and 250 ms cleanup. The minimum effective stop is 908 s from entry. The test byte counts below illustrate the per-volume check.

```python
from prima_act.benchmarks.local_preflight import storage_volumes
from prima_act.benchmarks.paired_study import paired_admission
from prima_act.benchmarks.quick_process import NS

grid = [dict(block="rehearsal-block", source_window_ns=75 * NS,
             demands=[dict(deadline=NS)]) for _ in range(9)]
wall = paired_admission(grid, now_ns=0, authorized_stop_ns=920 * NS,
                        stop_ns=907 * NS, reserve_ns=2 * NS, startup_ns=60 * NS)
# required_ns=908*NS, reason_code="parent_or_provider_cutoff"
# remaining_work_ids=["rehearsal-block"], additional_work_seconds=1
volumes = storage_volumes([("output", out, 125), ("temporary", scratch, 40),
                           ("custody", anchor, 85)])  # Synthetic test bytes.
can_reserve = wall["admitted"] and all(v["additional_free_bytes"] == 0 for v in volumes)
```

## Historical evidence and local reproduction

- B02 retains 5,400 s, 21 blocks and 63 offers. The 1,314.72 s interruption sealed six blocks. The 3,274.49 s recovery imported those six, so use its duration as recovery evidence. The 750 s uncached drift, depth and SciFact protections, and 59.041512225 s reference still apply. [Pilot receipt](../benchmark-readiness/20261212-local-qualification/pilot.json)
- The public verifier and diagnostics reproduce 45 route families, 51 overlapping offers, 10/72 strict stress outcomes including zero at levels 3–5, and 243 timed retrieval executions. These are saved observations. No threshold or claim was retuned. Guarded amendment, stale-credit, disjoint recovery and cleanup tests remain in the offline suite. [Cells](../benchmark-readiness/20261212-local-qualification/cells.json) · [Retrieval](../benchmark-readiness/20261212-local-qualification/retrieval.json)
- The saved December preview admitted 38 families and deferred five. Using the same available local operator inputs on the old and repaired revisions produced 40 nominally admitted families on each, one BEIR sweep budget deferral, three blocked routes and live VersionRAG outside scope. Dedicated development and packing were blocked on frozen-checkout preflight, and crossed paired work needed the exact profile. The stress follow-up stayed at 8,038 s for levels 0, 1, 2, 3 and 5, and the BEIR sweep stayed at 16,705 s. The repaired preview marked 24 of the 40 nominal families available for dispatch on resource evidence. The public compact artifacts supply outcome and historic timing evidence. They do not supply current target-host peak bytes or all the private bindings needed for a live launch.

Run from the checkout root with the pinned CPython 3.14 venv and the UCRT64 compiler. On the isolated local branch the controller lives in the original checkout's venv. Each command must exit zero.

```powershell
$controller = (Resolve-Path C:\prima-act\.venv\Scripts\python.exe).Path
$compiler = (Resolve-Path C:\msys64\ucrt64\bin\g++.exe).Path
$env:PATH = "$(Split-Path $controller);$(Split-Path $compiler);$env:PATH"
$env:PYTHONPATH = (Resolve-Path src).Path
cmake -S native -B build -G Ninja -DCMAKE_BUILD_TYPE=Release "-DCMAKE_CXX_COMPILER=$compiler" "-DPython3_EXECUTABLE=$controller"
cmake --build build --parallel 2
& $controller -B -m prima_act.benchmarks.local_preflight
ctest --test-dir build --output-on-failure
& $controller -B tools/check_sources.py
& $controller -B -m pytest -q
& $controller -B benchmark-readiness/20261212-local-qualification/verify.py
& $controller -B -m prima_act.benchmarks.quick_results --verify benchmark-results/20261204-031138-d31a4b79
& $controller -B tools/final_local_diagnostics.py --public benchmark-readiness/20261212-local-qualification
.\Run-PrimaAct.ps1 -Mode Inventory -ControllerPython $controller
.\Run-PrimaAct.ps1 -Mode Plan -Config $operatorConfig -RunPath $nextRun -BudgetSeconds 18000 -ControllerPython $controller
```

The local Ubuntu install has Python 3.12 and g++. CPython 3.14, CMake and Ninja were unavailable there. The Linux Debug and Release checks in the workflow remain pending. On a provisioned Linux host, run `cmake -S native -B build -G Ninja -DCMAKE_BUILD_TYPE=Release`, `cmake --build build --parallel 2`, `ctest --test-dir build --output-on-failure`, `python tools/check_sources.py` and `PYTHONPATH=src python -m pytest -q` with the 3.14 environment, then repeat for Debug and the workflow's sanitizer and LTO builds. [CI workflow](../.github/workflows/verify.yml)

## No-go for measurement

- The exact source, environment, runtime or restored inputs cannot be verified.
- A complete unit cannot fit before the earliest effective stop, or staging, logs, output, checkpoint, cache or custody space is unpriced or insufficient.
- A cache shard is altered, or an uncached path lacks an audited whole-unit allowance.
- A stop, worker cleanup, seal or prior exposure is uncertain. Reconcile the original evidence before any disjoint follow-up. Preserve failures and scientific misses.
- Independent approval, custody, truth provenance or recovered-checkpoint trust is missing where the protocol requires it.

The local checks establish bounded fixture behavior and saved-evidence integrity. Actual target-host profile values, volume behavior, operation durations and independent custody still require their own separately authorized verification. The two-VM launchers and live display are outside this handoff.
