# PRIMA-ACT benchmark campaign

`python -m prima_act.benchmarks --help` lists the research commands. Run
from an editable repository installation. The fixture command remains
`python -m prima_act` and uses its own pinned tokenizer and simulated clock.

## Data and development timing

`prepare-wiki` expects JSONL exported from the pinned
`20210104-20230227_legacy` WikiFactDiff configuration. It maps exactly one
`obsolete` and one `new` object to immutable revisions at the two dataset
dates. The producer schedules visibility independently of those dates.
Its output includes a raw and converted census, attrition by reason, group
size distribution and SHA-256 receipts. Functional replacements are the
primary population. The census preserves other classes.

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
68 and 100 as well as PrefixRisk and Probe68 in development. It records a
32-unit cold pass and three warm blocks. The draft records a development
timing reference and the proposed observation point.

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
  TREC rankings for each arm.
- `hotpot` preserves the original Unicode sentence coordinates and emits
  answer/support predictions with the matching gold subset. Native
  distractor and blind 100-candidate expansion are separate. Exact search
  records feasible support alongside the reader and cited spans.
- `correction` runs frozen controlled proposals against native confirmation
  and the same strong final. `--natural` joins a separately sourced
  adjudicated proposal file with case records and reference labels.
- `primary` runs a frozen paired grid of WikiFactDiff trace blocks. Each
  cell writes an event journal and atomic terminal records, then audits
  paid work, chronology and exact published bytes. A subsequent invocation
  reuses cells with verified seals and preserves an interrupted cell's
  partial output before replaying it. `audit-cell` can replay the archive
  without the inference environment.

## Transfer, load and freeze

`datasets --root datasets` downloads the pinned releases into one
shared directory. It verifies BEIR's published archive checksums and
records SHA-256 for the archive, corpus, questions and gold as defined
by each upstream release. HotpotQA uses a [pinned mirror](https://huggingface.co/datasets/namlh2004/hotpotqa/tree/7e54db4656209750ff487f6fdf8e39a66dba136b)
because the original CMU host is no longer reachable from this device.
`--verify-only` checks the cache offline. Install `.[data]` for Parquet
conversion.

`calibrate` checks the historical PrefixRisk harm event on 512 held-out
calibration groups. `freeze` checks measured development results, disjoint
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
semantics. Normalized reference equality is the local native answer
measure. `history` preserves original conversation turn order and source
session IDs. It scores native session recall independently of strict
turn-level scoring and reports excluded or unannotated cases. Native
reference fields such as `has_answer` remain offline.

`secondary` runs B09's predeclared load–deadline grid, B10's strict
factorial and graph ablation, and B11's context and second-model controls.
Provide a frozen alternate model manifest for B11 model portability.
Each cell retains the same audit and score files as B07. The paired
bootstrap resamples independent trace blocks and preserves their arms
and repeats.
