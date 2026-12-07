# PRIMA-ACT benchmark campaign

For the separate five-hour Windows development run, see the
[quick benchmark guide](quick-benchmarks.md).

`python -m prima_act.benchmarks --help` lists the research commands. Run
from an editable repository installation. The fixture command remains
`python -m prima_act` and uses its own pinned tokenizer and simulated clock.

## Data and development timing

`prepare-wiki` accepts the pinned Parquet file or exported JSONL for the
`20210104-20230227_legacy` WikiFactDiff configuration. It maps exactly one
`obsolete` and one `new` object to immutable revisions at the two dataset
dates. The producer schedules visibility independently of those dates.
Its output includes a raw and converted census, attrition by reason, group
size distribution and SHA-256 receipts. Functional replacements are the
primary population. The census preserves other classes.

With `--cache`, `prepare-wiki` stores the split under a key derived from
the pinned release, raw data hash, effective exposure registry, split
design and adapter code. It verifies every derived file before reuse.
The Windows runner uses this mode and archives the census for the split
it selected. Editing the exposure registry creates a separate split cache
for the revised inputs.

The exposure registry has five keys, `release_fresh`, `prefix_risk`,
`exact_diagnostics`, `temporal_confirm` and `prima_act`. Each value is a list
of known IDs, hashes, titles or normalized paraphrases. Use JSON null for an
unavailable cohort registry. A matched subject or paraphrase group goes to
replication. Missing registry coverage is recorded as unknown. Split
assignment is stratified by relation with deterministic hash ordering and
whole subject and paraphrase groups. `*.public.json` is serving input.
`*.truth.json` goes only to the scorer. Corpus records preserve Unicode and
cite half-open codepoint offsets into the exact UTF-8-attested text.

`pilot` takes a CPython from a separate model environment and a local,
hashed model manifest. The worker connects through private stdin and stdout
pipes. Model evaluation runs offline. The pipeline charges only paid
reranker batches, packs against the reader's chat tokenizer and invokes
native TemporalConfirm. The draft compares complete fixed depths 32, 64,
68 and 100 as well as PrefixRisk and Probe68 with their registered verifier
settings. It records a 32-unit Full100 cold pass, three warm blocks with
matched spaced arrivals for every arm, a saturated capacity measurement
on the selected fixed depth, and a matched run without the event journal.
The low-load arrival-to-certificate p75 and the warm capacity measurement
determine the proposed deadline and rate.

Use `pilot --cold-only` to run and audit the 32-offer memory block first.
Use `audit-pilot --run <pilot-dir>` to replay the saved cells without
inference. New runs archive the required inputs. For an older run, supply
`--prepared <prepared-dir>`. The audit checks every retained offer ID and
reports progress and strict success bounds for unfinished blocks. Before
freeze, it reconstructs the
matched warm schedules, the fixed reference, the deadline, the service
rate, and the paired discordance used in the power calculation. The
Windows runner archives this audit after the full development pilot.
To continue, repeat the command with the same output directory and omit
`--cold-only`. The plan pins the host, model, native library, code and
data. Completed blocks are audited and reused. An interrupted block is
preserved separately and replayed as a whole.
`Run-Benchmarks.ps1 -PilotCheckpoint <pilot-dir>` imports completed,
audited blocks into a fresh run and continues B02 there. It uses the
checkpoint's archived native library and verifies the host, device,
model and data before reuse. A running or interrupted block is omitted
from the import and runs from its first offer in the new campaign.

`race` drives the five barriers using simulated ticks and audits the
270-cell race matrix separately from the wall-clock stress. On the live
stress, a producer thread offers edits and demands independently of the
serving loop. The deterministic reader holds the model path constant.
Both clocks use the same capture, byte ownership and certification path
as the campaign replay. The B00 fixture also exercises the native
Release Fresh scheduler.

## Component and primary runs

- `beir` reads the official ZIP and test qrels for SciFact, NFCorpus or FiQA.
  It stores full logits for offline quality replay and labels sampled
  paid scorer calls separately as timing. It exports per-query metrics and
  TREC rankings for each arm. The report records truncation, tied scores,
  and slices by dense rank, lexical overlap, question length and positive
  count. Quality preservation requires both paired quality bounds and
  measured pair savings on the live sample.
- `hotpot` preserves the original Unicode sentence coordinates and emits
  answer/support predictions with the matching gold subset. Native
  distractor and blind 100-candidate expansion are separate. It audits
  static releases for each packing method and reports support survival,
  reader correctness and release failure categories. Exact diagnostics
  compare unrestricted and graph-closed subsets at the live reader cap
  and FLAN 384, 640 and 1,024. The 15-second bound applies per layout and
  track. Unresolved searches remain explicit in the results. A missing
  upstream exposure file leaves cohort freshness unresolved. Paired
  packing tables include the subset with equal measured prompt tokens.
- `musique` keeps both members of 100 MuSiQue-Full v1 development groups
  and samples across two, three and four hops. It exports paragraph IDs
  in release-derived predictions and runs the pinned upstream grouped
  sufficiency evaluator. The report replays the trace-to-prediction join
  and reports false confident answers and false abstentions separately.
- `correction` runs frozen controlled proposals against native confirmation
  and the same strong final. `--natural` joins a separately sourced
  adjudicated proposal file with case records and reference labels. The
  release tables report controlled and independently labeled proposals
  separately, including publication transitions, cost per repaired case
  and risk across recorded NLI score thresholds. The timed confirmation
  arms regenerate proposals under the file's common `deadline_ns` and
  retain the audited reader and verifier work. Timed outputs whose exact
  bytes lack a blinded reference remain unadjudicated.
- `primary` runs a frozen paired grid of WikiFactDiff trace blocks. Each
  cell writes an event journal and atomic terminal records, then audits
  paid work, chronology and exact published bytes. A subsequent invocation
  reuses cells with verified seals and preserves an interrupted cell's
  partial output before replaying it. `audit-cell` can replay the archive
  without the inference environment. It verifies all three sealed files and
  compares the archived audit with independent replay. Inspect interrupted
  work through `audit-pilot` or the run report, which mark incomplete cells
  and preserve their observed terminal counts. `score-cell` replays an audited
  WikiFactDiff cell from its exact public corpus and separate truth file.

## Transfer, load and freeze

`datasets --root datasets` downloads the pinned releases into one
shared directory. It verifies BEIR's published archive checksums and
records SHA-256 for the archive, corpus, questions and gold as defined
by each upstream release. HotpotQA uses a [pinned mirror](https://huggingface.co/datasets/namlh2004/hotpotqa/tree/7e54db4656209750ff487f6fdf8e39a66dba136b)
because the original CMU host is no longer reachable from this device.
`--verify-only` checks the cache offline. Install `.[data]` for Parquet
conversion.

`calibrate` checks the historical PrefixRisk harm event on 512 held-out
calibration groups. It retains the input snapshot, the ordered offer list
and one atomic observation per lineage. `audit-calibration --run <calibration-dir>`
reconstructs purchased prefixes, full rankings, harm counts and the upper
bound from those saved scores. An unfinished run reports harm-count bounds
for the planned group count. `freeze` replays the full calibration receipt
against the prepared inputs before it checks measured development results, disjoint
calibration, B03, dataset hashes, sample feasibility and operator signoff,
then writes a read-only registration. An explicit estimation-only study
permits incomplete exposure evidence or insufficient projected power.
The historical threshold and the deployment fallback are recorded
separately from the primary research arm.

`versionqa` reads the released evaluation CSV and versioned chunks.
The hashed row identity includes the released row position, so repeated
wording with different version contexts remains in the evaluation.
Source offsets refer to the released chunk. Strict citation scoring
requires a separate reference file keyed by these IDs, with aliases,
exact versioned support sets, provenance, project or Act and time
semantics. The report shows normalized reference equality on all rows
and on the authors' reviewed-correct subset. `history` preserves original conversation turn order and source
session IDs. It scores native session recall independently of strict
turn-level scoring and reports excluded or unannotated cases. Native
reference fields such as `has_answer` remain offline. The cached oracle
histories provide a source-availability bound for the same question IDs.
The report lists both support counts and whether their session IDs agree.
The oracle histories never enter model input or add experimental offers.

Transfer plans retain the exact cohort, raw file hashes and annotation
hash before inference. Each offer retains a separately hashed trace.
The version hint filters retrieval only, so both arms are scored against
the same visible reference history. The `local_version_graph` arm routes
the public question by document name, explicit version and adjacent
visible changes, then uses the same local hybrid retrieval and models.
The report gives route counts, selected chunks and routing time. An explicit, timely JSON
`UNKNOWN` contributes to abstention precision and recall. A retrieval
miss or deadline remains a delivery failure.

For the published VersionRAG comparison, supply `--versionrag-results`
or place `versionrag-software.json` and `versionrag-legal.json` under
`datasets/labels` for the sequential runner. The artifact records the
pinned [upstream source revision](https://github.com/jofulab/versionrag/tree/d19f2cc37d96dd936a2c18fad63618a55c8f43b2)
in `revision`, the SHA-256 of `evaluation.csv` and `chunks.parquet` in
`data`, model names in `models.generation` and `models.embeddings`, and
the measured `index_ns`. Each `rows` entry contains the matching public
question `id`, an `answer` or `null`, `wall_ns`, `input_tokens` and
`output_tokens`. Use the IDs retained in `public-questions.json`.
The report scores the matched upstream results and lists their resource
costs in `published_versionrag.csv`. B08a records partial coverage when
the artifact or independent strict labels are missing.

For an intermediate LongMemEval query, provide `stream_after` as
`[source_id, revision]` on its independent stream label, with aliases,
exact support sets and provenance for that prefix. An optional
`question` supplies the independently authored as-of wording. The
intermediate track has its own strict outcome and skips native metrics
that depend on the end-of-history reference.

`secondary` runs B09's predeclared load–deadline grid, B10's strict
factorial and graph ablation, and B11's context and second-model controls.
The runner caches Qwen2.5-0.5B-Instruct as the default B11 alternate for a
new freeze. `models --alternate` prepares that profile directly. Pass
`-AlternateModels` at freeze and replay to select another reader or
reranker. B11 closes the reference worker before loading the alternate
to free GPU memory.
Each cell retains the same audit and score files as B07. The paired
bootstrap resamples independent trace blocks and preserves their arms
and repeats.

B09 reports queue depth, misses, initial queue expiry, edit visibility,
and queue, service and terminal latency by arm, load, deadline and
repeat. It plots goodput and per-block latency quantiles. The measured
expiry bracket compares the highest load with no initial queue expiry
in any repeat and the lowest load with an expiry. A reversed bracket
shows that the measurements did not establish a monotonic boundary.

B10 reports matched delivery gains and losses and paid resource deltas
for each toggle alongside the retrieval-by-retry interaction. Its two
verification controls run both policies on the same proposals under one
shared work cap. They use the same fixed-depth retriever and reader, and
select which recorded decision goes to strict certification. B11
reports paired delivery changes by workload slice and identifies a
retained loss witness per control and slice when one was observed. B11
adds controlled copies of old versions, exact duplicate passages,
Unicode and escaped text, long authority passages, and query-matched
distractors. The sparse-change arm keeps the edit arrival schedule and
replaces three of every four answer-changing edits with irrelevant edits.
The retrieval table reports observed authority ranks, including ranks
65–100 and misses from the candidate pool. `audit-cell` and `score-cell`
rebuild the stressed views from the original shared corpus and cell plan.
With an alternate reader, B11 also counts the exact same reference
prompts under its tokenizer and reports how often the token cap would
change eligibility. These counts run outside live timing.

## Windows run and release packet

The repo-root `Run-Benchmarks.ps1` runs one stage at a time. It prints the
CPU, memory, adapters and NVIDIA driver details before starting. Each
invocation has its own run directory. `matrix.json` records exact command
arguments, elapsed time, controller CPU time, artifact SHA-256 and status.
Paths to receipt artifacts are relative to the run. The runner copies
external receipts and the frozen registration into `inputs/`. Resource
records under `logs/` supply the benchmark controller's own CPU time,
worker operation CPU time, and reader CUDA stream time when available.
The CPU time of the process directly launched by PowerShell has its own
field because it may be a virtual environment launcher.
Standard output and error are also archived under `logs/`. The runner exits nonzero when a
requested benchmark fails, is partial or is blocked. A successful process
must produce its expected result file. The exact benchmark CLI help is
archived in `logs/Benchmark-CLI.stdout.log`. B02 updates its progress and
ETA from the retained terminal records while a live block is running.
Its low-load calibration uses offers scheduled after the preceding
request terminated. The latency from scheduled arrival to certification
includes producer and dispatch delay.

The default model profile keeps the encoder, reranker and NLI verifier on
CPU and uses 4-bit Qwen on CUDA when the detected free VRAM allows it. The
runner first probes actual worker callbacks. The CUDA stream interval in
the reader receipt includes time between kernel submissions. Use it
with the host interval and measured peak device allocation when
planning reservations. The full research campaign can take days.
Temporal span adjudication, project/Act group assignment, natural
candidate review and campaign signoff require independent inputs.

Supply study inputs under `datasets/labels/` for the combined run.

| File | Contents |
| --- | --- |
| `hotpot-exposure.json` | Prior question IDs and context titles |
| `correction-natural.json` | Frozen real reader candidate pairs, public records, a shared deadline in nanoseconds, oracle booleans and blinded provenance |
| `versionqa-software.json`, `versionqa-legal.json` | Question IDs to aliases, support sets, project or Act, time semantics and provenance |
| `longmemeval.json` | Question IDs to independent `static` and `stream` exact support labels |
| `longmemeval-exposure.json` | Upstream replication question IDs |

`report` takes a run directory and writes the release tables, SVG plots
and their digests. It rechecks the stage receipts and worker timing records
before generating `exhibits/stages.csv`. Install `.[report]` to render the
plots from Python. To regenerate on another machine, copy the run tree.
The report uses the archived registration, or accepts `--registration`
for an older run. `audit-cell` independently replays an
individual cell against its public corpus. Nondeterministic inference
outputs are audited from retained logits, generated text and verifier
probabilities. The report checks each sealed input and offered ID against
the planned grid before reading metrics. An interrupted cell remains in
the planned denominator. A recorded terminal without a publication
lowers its possible success bound. Strict successes still require an audit.
For an interrupted registered B07 grid, `primary_partial.csv` retains all scheduled pairs and reports conservative yield-difference bounds from the public terminal receipts. Each recorded nonpublication settles that offer as a strict miss. Published or missing outcomes remain unresolved in this partial table.
For a complete B07 grid, pass `--primary-inputs` to `report` using the authorized frozen data directory. The report verifies the corpus and truth digests, independently replays every cell and compares the original score bytes. A current claim decision requires this replay and an independent claim approval. The combined Windows runner supplies the frozen data directory automatically when B07 completes.

The B07 report uses the frozen stratum weights, bootstrap seed and draw
count. It reports success and unsafe release counts by arm and yields by
stratum. The efficiency comparison pairs strict yield with elapsed reader
CUDA stream time per offer, summed across attempts. A CPU run or a missing
CUDA interval does not establish that efficiency margin.

The optional `natural` B12 command uses a purpose-specific review import under the dataset root's `natural/` directory. The combined launcher takes `-NaturalReviewManifestSha256`. Direct CLI users pass the original imported public and truth files to `freeze --natural-public ... --natural-truth ...` and supply `--natural-review-manifest-sha256` both at freeze and execution. The freeze pins the two original byte hashes and the import manifest. The independent custodian authorizes the exact replay settings and review purpose before the freeze. [B12 import commands](acquisition-runbook.md)

To collect the public revisions once, save a frame with a Wikimedia
`project` hostname, integer `acceleration` above one, and `blocks`.
Each block supplies a unique `id`, disjoint `page_ids`, and UTC
`origin_timestamp` and `end_timestamp` for a past half-open window.

```powershell
python -m prima_act.benchmarks natural-collect --frame datasets/natural/frame.json --out datasets/natural/capture --user-agent 'PRIMA-ACT-BenchmarkBot/1.0 (operator contact)'
```

The collector retains exact main-slot Wikitext, page and parent revision
IDs, UTC provider and capture timestamps, revision links for attribution,
and a census of missing or omitted material. It keeps the final renderable
revision per page in each provider second. The shared cache is reused when
the frame and both files verify. Replace `operator contact` with a valid
contact. [MediaWiki revision API](https://www.mediawiki.org/wiki/API:Revisions)
and [Wikimedia User-Agent policy](https://foundation.wikimedia.org/wiki/Policy:Wikimedia_Foundation_User-Agent_Policy).

Copy `capture/public-template.json` to `public.json` after independent
annotation and add the scheduled demands. Keep `capture/source-manifest.json`
beside the public trace in its `capture` directory. The runner archives
and rechecks its hash. Direct CLI users can also pass `--source-manifest`.

- Public input includes `provenance`, `frame`, `capture_policy`,
  `renderer_sha256`, `acceleration`, `excluded_revisions` and `trace_blocks`.
  A block has an `id`, UTC `origin_timestamp` and `end_timestamp`,
  at least 100 initial page `records`, ordered `events`, and `demands`
  with `id`, `group`, `question` and `arrival` in nanoseconds from origin.
  Each event includes `id`, `record`, `source_timestamp`, `revision_id`
  and `parent_id`. Any supplied event arrival must match its provider
  timestamp. Document omitted ancestors in `excluded_revisions`, keyed by
  revision ID with `source_id`, `parent_id` and `reason`.
- Truth maps each demand ID to `reference_source`, `provenance` with two
  distinct `annotators`, and `by_revision` labels with `aliases` and
  exact `support_sets`. Every captured reference-page revision needs a
  label. Support can cite that revision and stable pages in the block.

B12 repeats B and C on the same trace at natural and accelerated speeds.
The release report re-audits these cells from the archived inputs and
reports paired strict yield, goodput, edit admission and visibility
delays, and in-flight conflicts for each speed. Replay preserves the
declared source window and applies edits even after the last demand
terminates. Panels below 100 demands are recorded as partial.

Keep the historical upstream verification receipts alongside the new
campaign in a separate directory. Run `tools/check_sources.py --upstream`
against pinned source checkouts. For retained Release Fresh evidence,
use `node live-reproduce.cjs --verify evidence/live` and
`node live-table.cjs evidence/live`. The PrefixRisk archive verifier is
`python audit_probe_fresh.py results --archive PATH`. Exact Diagnostics
uses `python publication.py verify`. TemporalConfirm uses
`python replay.py --data DATA --bridge BRIDGE --profile pilot` in its v2
workspace. The original commands depend on the upstream environments
and retained evidence. These receipts document component provenance.
