# Windows development benchmarks

Run this command from the repository root in Windows PowerShell 5.1.

```powershell
.\Run-QuickBenchmarks.ps1
```

The launcher has an 18,000-second elapsed-time budget. It charges probing,
cache verification, build or install work performed during the run, paid
model calls, trace windows, drain, scoring and reporting. It reserves up to
600 seconds for finalization. It rechecks elapsed time before starting work
after a suspend. The clock assumes the host can schedule the launcher and
its watchdog. On cancellation a Windows Job Object owns the controller and
all descendants, including the model worker.

Each invocation starts a new run in `runs/quick-benchmarks`. A timed-out
invocation retains its own plan, stage records, logs and completed or partial
cell files. Run IDs are immutable. A new run reuses comparable timing
evidence and repeats eligible short workloads. Choose a local output
directory with enough space for a clean fixture export, builds and traces.

## Prepare and inspect

One-time preparation is separate from the quick clock. Reuse the existing
controller, model and data installations when available. Put a C++ compiler
(`g++.exe`) and `git.exe` on PATH. Run setup from the repository root.

```powershell
if (-not (Test-Path .venv/Scripts/python.exe)) { py -3.14 -m venv .venv }
$py = (Resolve-Path .venv/Scripts/python.exe).Path
& $py -m pip install -r requirements-dev.txt
& $py -m pip install 'pyarrow==23.0.1'
$env:Path = "$(Split-Path $py);$env:Path"
$env:PYTHONPATH = (Resolve-Path src).Path
cmake -S native -B build -G Ninja -DCMAKE_BUILD_TYPE=Release "-DPython3_EXECUTABLE=$py"
cmake --build build --parallel 2
```

Use `--no-index --find-links <wheelhouse>` on both pip commands when the
wheels are available offline. Pass the same absolute or repo-relative
path as `-Wheelhouse` for the isolated B00 export. `-Library` selects an
existing DLL from another build directory. After B00 passes, the default
quick model path uses the native library from that clean export.

The model stages use the campaign's separate CPython 3.10 worker and pinned
model manifests. For a new CUDA worker and model cache, run this one-time setup.

```powershell
py -3.10 -m venv .model-venv
$worker = (Resolve-Path .model-venv/Scripts/python.exe).Path
& $worker -m pip install 'pip==26.2.1'
& $worker -m pip install 'torch==2.9.1+cu126' --index-url https://download.pytorch.org/whl/cu126 --extra-index-url https://pypi.org/simple
& $worker -m pip install 'transformers==4.57.6' 'accelerate==1.12.0' 'bitsandbytes==0.49.2' 'sentencepiece==0.2.1'
& $py -m prima_act.benchmarks models --root datasets/models --device cuda
```

For CPU, use `torch==2.9.1+cpu`, the `/whl/cpu` PyTorch index, and
`--device cpu`. These installations and downloads can take many minutes.
Local assets default to `datasets` and inference stays offline. Use the
existing prepared WikiFactDiff census and development
files under `datasets/prepared/wikifactdiff`, or pass `-Prepared` with an
exact cache directory. If that census is missing and you have the pinned
raw file and the project's exposure registry, prepare it with this command.

```powershell
& $py -m prima_act.benchmarks prepare-wiki --raw datasets/wikifactdiff/legacy.parquet --release bb17ffbff7b2d28e4cd12e251af3db50d7fa18ea --exposure datasets/exposure.json --out datasets/prepared/wikifactdiff --cache
```

A separate `& $py -m prima_act.benchmarks datasets --root datasets`
invocation can prime the whole dataset cache and may download large files.
Quick preflight checks assets individually and uses eligible local caches.

```powershell
.\Run-QuickBenchmarks.ps1 -PlanOnly -BudgetSeconds 60
.\Run-QuickBenchmarks.ps1 -BudgetSeconds 1800
.\Run-QuickBenchmarks.ps1 -IncludeCertificates -PlanOnly -BudgetSeconds 60
.\Run-QuickBenchmarks.ps1 -IncludeCertificates -BudgetSeconds 18000
.\Run-QuickBenchmarks.ps1 -Library runs/benchmark-repair-native/libprima_act_native.dll -BudgetSeconds 1800
```

`auto` selects CUDA for the existing 4-bit reader profile when the first
GPU has at least 3,072 MiB available. It uses the CPU manifest otherwise.
A failed callback check blocks stages that need the model. The matrix and
worker logs preserve that reason. Use `-Device cpu` for an explicit CPU run
if the offline CPU model cache is installed.

## Coverage and development data

| Card | Quick profile |
| --- | --- |
| B00/B01 | One clean export with independent fixture and citation scoring and comparison with the reviewed publication bytes. |
| B03 | The 270-condition race matrix, nine controls, and full 2,048-offer stress at the normal short duration. |
| B02 | Stock cold/warm pilot on a baseline-only subset. All six policies and three warm repeats contribute to the fixed-depth selection. The stock rule prefers successes, then lower measured p75, then the policy name. Full100 is the fallback when a complete pilot is unavailable. The fallback deadline is 1.5 times measured callback latency with a two-second floor. |
| Calibration | Paid PrefixRisk and Full100 replay on separate development groups. The 512 reserved calibration groups are outside this diagnostic. |
| B04 | SciFact, NFCorpus and FiQA using native corpora, training/development query groups disjoint from test query identities, and one live timing sample. Full indexing is charged. |
| B05 | Hotpot native/expanded evidence and three packing methods with a shared diagnostic time limit. MuSiQue uses paired training examples across hop strata and the pinned upstream scorer. |
| B06 | Controlled good/faulty proposals at matched caps and optional independently labeled development proposals. |
| B07 | Distinct development blocks with B and C offered the same records, edits and deadlines. Arms alternate order. Additional A, D and Full100 cells run in affordable expansion blocks. |
| B08a | Software and Legal VersionQA using native metrics and eligible annotations. The local version graph and imported VersionRAG have separate arms. Imported index and model work were paid externally. Citation offsets are chunk-relative. Original-document mapping is unavailable. |
| B08b | LongMemEval static and streaming selected histories. The released oracle is an offline reference. Strict intermediate as-of scores require independent supplied labels. |
| B09 | B/C at light, nominal and overload points with a shared deadline per point. Later admitted units vary the deadline. |
| B10 | One complete factorial unit with retrieval, recheck and retry toggles plus graph and matched verification controls. |
| B11 | Matched reference and stress slices. An eligible alternate starts after the primary worker closes. Observed reference wins that become losses have witness rows. |
| B12 | Matched accelerated dev source blocks and separately admitted natural-speed blocks. The source window, measured work and drain count against the stage budget. |

WikiFactDiff uses a fixed seed and three disjoint development partitions for
baseline choice, diagnostics and comparison. Every visible WikiFactDiff
record comes from the development cohort. Campaign calibration/final truth
are outside this path. The retained `development/manifest.json` identifies
the groups and source hashes. The quick output is rejected by the campaign
report command.

HotpotQA, VersionQA and LongMemEval ship released evaluation cohorts. Before
tuning on them, reserve whole source groups prospectively and file this
reservation alongside the later evaluation's exposure record. Exclude
reserved groups from future fresh claims. The argument
`-DevelopmentPanels datasets/quick-development-reservations.json` expects
the following shape, with actual SHA-256 values and released IDs. Supply
one entry per eligible cohort from the names in the table. Use native source
groups (subject/title, project/Act or history) as the group keys.

```json
{
  "kind": "prima-act-development-reservations",
  "seed": 17,
  "panels": {
    "HotpotQA": {
      "source_sha256": "<SHA-256 of dev-distractor.json>",
      "excluded_from_future_fresh_claims": true,
      "groups": {"<source-group>": ["<question-id>"]}
    }
  }
}
```

Use `VersionQA Software`, `VersionQA Legal` or `LongMemEval` as the key
and hash the corresponding `evaluation.csv` or `longmemeval/s.json`.
For VersionQA the IDs are the released evaluation row keys written by the
VersionQA census (`sha256` of canonical JSON `[1-based row, category, question]`).
When a protected campaign registration exists, the independent development
approval must bind its exclusion record. Pass a relocated registration with
`-ProtectedRegistration`. For schema 3 registration, also pass the shared
private directory with `-DevelopmentUseJournal`. Preserve the same approved
reservation when comparing runs. Optional correction labels go in
`labels/development-correction-natural.json`. For B12, place the four verified
review import files under `natural/` and pass the trusted
`-NaturalReviewManifestSha256`. The matrix marks unavailable inputs without
launching their panels. [Review and reservation instructions](acquisition-runbook.md)

## Regenerate and read the report

```powershell
$run = 'runs/quick-benchmarks/<run-id>'
$env:PYTHONPATH = (Resolve-Path src).Path
& .\.venv\Scripts\python.exe -m prima_act.benchmarks.quick_report --run $run
```

The report replays retained sealed comparison cells and recomputes strict
scores from archived development labels. It leaves interrupted cells
visible, displays bounds over planned offers, and preserves both offered and
publication denominators. Compare hardware, model, data, caps, clocks and
group IDs in `plan.json` before comparing two sets of `paired-cases.json`.
`summary.json` and `matrix.json` record forecast and observed wall time,
available memory and process-tree commit peaks where measured.

A favorable small panel merits more compute when the effect repeats across
distinct matched blocks, the claimed rescues reconcile to the traces, and
the paid-work gains persist after retries and verification. Stable evidence
from untouched groups is a separate publication requirement.

`-IncludeCertificates` adds a separate development grid and plots. The
runner prices complete matched units within the original clock after
protecting short work. Install the repository's `.[report]` extra before
launching the enabled run. See [certificate methods and evidence](certificates.md).
