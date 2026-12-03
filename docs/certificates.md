# Retrieval-invariance release in the development benchmark

At the locked release sample, `S` is the attempt snapshot, `P` is the applied
frontier, `A` is the accepted frontier, and `t` is the sampled monotonic time.
`D` is the original absolute deadline. The global strict contract releases an
approved encoded payload when `t < D` and `S = P = A`. A retrieval-invariance
certificate adds a release case when `S = P < A`, the original approval and
owned bytes agree, and the accepted prefix `(S, A]` satisfies the selected
retrieval policy. The terminal receipt identifies the sampled accepted
sequence and links the original payload digest to the replayable proof. The
payload retains `S` and the original generation and verification charges.

The sample covers local accepted revisions. Provider lag, changes after the
sample, semantic truth, new generation and fresh frontier serialization have
their own evidence. Applications that require global frontier equality use
the ordinary strict contract.

## Retrieval dependencies

| Policy | Positions protected by cert100 | Positions protected by certFixed |
| --- | ---: | ---: |
| Fixed32, Fixed64, Fixed68 | 100 | 32, 64, 68 respectively |
| Full100 | 100 | 100 |
| PrefixRisk | 100 | 100 |

All eligible paths use at least 100 real latest revisions and audited dense
retrieval, a complete paid policy, and an approved packed answer. The explicit
experimental configuration rejects lexical Probe68, hybrid, native dense,
random tail, historical and unknown policies. Accepted insertions and
advancing replacements are supported. Additional event fields, mutable
records, eligibility changes and changing encoder or index settings invalidate
the contract. The existing service keeps unsupported paths under its ordinary
configuration.

For the induction, fix the exact total order by descending score and ascending
immutable `(source_id, revision)`. At capture, let `F` be the last score of the
protected prefix. An edit outside the protected source IDs removes at most an
unprotected row. Its replacement or insertion remains outside if it scores
strictly below `F`. Retained scores and identity order are unchanged, so the
prefix after that edit equals the captured prefix. Apply the same argument to
every intervening event, including repeated revisions of one source. A score
tie refuses validation even when a secondary identity would place the entrant
after the prefix. A transient entrant refuses validation even if a subsequent
edit removes it.

For a fixed policy the only purchased reranker positions are the first `m`.
Their identities, versions, text, order and scores supply the same reranker
inputs under pinned model semantics. The accepted rebuild also compares the
paid path and packed evidence while retaining the original logits, prompt,
token counts, generation and verifier outputs. A rank-85 replacement can
therefore pass at depth 32 while changing the top 100. PrefixRisk's entropy and
gap to position 100 read the dense tail even when it stops at 32. A seeded
synthetic witness changed its 32-pair stop probability from 0.3421 to 0.1462
with the same 32 paid inputs. Its threshold is 0.30. Offline replay reports
potentially unchanged paid paths when the full dense vector changes, with
separate counts for missing vectors and missing logits.

For a harmless unrelated replacement, suppose `S = P = 0`, `A = 1`, the
floor is 0.5 and the new out-of-pool score is 0.1. Before `D`, global strict
queues a retry if capacity remains. Certificate release returns the original
bytes and cites the sampled coverage through sequence 1. If the new low-score
record instead contains a separate authoritative amendment, the same proof can
hold and the old answer can be wrong at sequence 1. The controlled amendment
uses the public revised passage and its existing development judgment, with
offsets reanchored to the separate source. An already wrong capture answer is
another proof-valid application failure.

## Scoring and evidence

The experimental canonical encoder uses pinned CPU float32, eager attention,
one CPU thread and deterministic kernels. Each tokenizer call contains one
text and derives its shape from that text with the pinned truncation and query
prefix. The first-token vectors are normalized and retained as little-endian
384-element binary32. Scoring uses `math.fsum` of exactly representable
binary64 products in dimension order. The reduction is independent of corpus
size, other texts in the request and visibility order. The pinned model
manifest, worker hash and runtime are bound to the cell. The separate paid
regression re-encodes in cold, mixed and reversed orders. Retained-vector
replay independently computes the dot products and exhaustive ranking. It
trusts the provenance of pinned inference outputs, including the tokenizer,
reader, reranker and semantic verifier. A change to runtimes, kernels, weights
or devices calls for repeating the reproducibility check.

Trace and proof version 1 bind the demand, attempt, deadline, snapshot,
approved-byte digest, query vector, protected dependency depth, selected
policy, resource limits, rounds and final sample. Vector entries are
deduplicated by query or public text digest in the sealed trace. The audit
rebuilds visibility from accepted event order, checks approval and bytes,
replays coverage and charges, and rebuilds all cross-edit publications at
the accepted sequence. It compares citations and offline authority at that
sequence even when acceptance preceded application. Sealed cells from the
ordinary experiment retain their original schema and scoring.

There are at most eight probe rounds per attempt, four edit records per
round, a 64 KiB proof limit and an 8 MiB deduplicated vector limit per cell.
The default research grid allows 1,024 dense comparisons per demand across
attempts. A paid refresh scans the visible corpus in each purchased round.
`pairs` remains the separate cross-encoder allowance. A round reserves its
logical comparisons before dispatch and keeps charges after errors and
deadline misses. Returned vectors never promote into the serving cache.
The additional locked resample after round eight can publish complete
coverage. A needed ninth round refuses. Deadline admission uses the maximum
of seven outcome-blind samples per cache-state and batch-size bin, plus the
maximum measured finalization sample and a 1 ms allowance. An absent bin or
unaffordable estimate skips the probe. The sampled deadline is authoritative
in both admission and always-probe arms.

Across all offers, global strict yield requires frontier equality. Validated
yield also credits an independently replayed certificate. The common
application yield uses timeliness, approval, answer and support at accepted
history. Missing labels contribute to bounds and a distinct ambiguity count.
`false_certifications` counts contradicted retrieval guarantees among actual
cross-edit publications in this version. The prototype used this name for a
broader semantic failure count. The current report also retains unsuccessful
certified answers, wrong capture answers, harmful changes and unverifiable
cells. A zero count is descriptive and depends on the released denominator
and number of blocks.

## Run and regenerate on Windows

Use the approved development caches and pinned controller and worker from
the [quick setup](quick-benchmarks.md). Install `.[report]` in the controller
for local SVG generation. The switch is optional and only applies to the
development runner.

```powershell
.\Run-QuickBenchmarks.ps1 -IncludeCertificates -PlanOnly -BudgetSeconds 60
.\Run-QuickBenchmarks.ps1 -IncludeCertificates -BudgetSeconds 18000
$env:PYTHONPATH = (Resolve-Path src).Path
$py = (Resolve-Path .venv/Scripts/python.exe).Path
& $py -m prima_act.benchmarks.quick_report --run <run-directory>
```

For a standalone unit, use a verified quick development archive and a paid
model callback receipt from the same worker build. Pass the B02 draft only
when it comes from that model. Units are `core`, `gate`, `depth`, `admission`,
`refresh`, `drift` and `stress`. The `gate`, `depth` and `refresh` timing
barriers are documented engineering cases. Natural overlap comes from the
open-loop workloads. The initial core unit admits one complete four-arm block
with two offers per arm. Standalone core indices vary the public schedule and
reverse arm order on odd indices. Stress indices 0 through 4 give 0, 1, 4 and 8 scheduled edits per
nominal window and a tight-deadline 8-edit condition. A separate drift unit
compares scoring profiles. Causal gate contrasts use the same profile.

```powershell
& $py -m prima_act.benchmarks.quick_work certificate-dev-v1 --certificate-unit refresh `
  --out <new-cell-directory> --development <run-directory>/development `
  --model-check <run-directory>/Model/receipt.json --pilot <run-directory>/B02/pilot.json `
  --models datasets/models/models-cuda.json --worker-python .model-venv/Scripts/python.exe `
  --library <verified-native-dll> --device cuda
& $py -m prima_act.benchmarks.certificate_panel --run <cell-directory> --development <run-directory>/development
```

The run grid binds the ordered offers, public edits, limits, policy, model and
development manifest. Each cell retains its trace, seal, audit and score.
`certificate-report.json`, `certificate-pairs.json` and the SVGs can be
regenerated. Paired inference uses whole blocks, with descriptive interpretation
for small samples. The development outputs stay outside registered results.
The original quick defaults, full launcher, freeze and native fixture remain
available without the switch. Claude's supplied prototype informed the proof
structure and verdict names.
