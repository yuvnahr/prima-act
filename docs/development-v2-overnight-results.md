# PRIMA-ACT development v2 overnight results

Run `20261204-031138-d31a4b79` finished as `development_report` with exit 0.
All eight mandatory stages completed. The timed run took 15,394.13 of
18,000 seconds (4 h 16 min 34 s). Setup took another 182.83 seconds.
Lazy confirmation cut paid reader time and rescued one stable offer.
Strict retry reuse saved a second generation and delivered a fresh answer
on an unrelated-edit case. The main B07 comparison went the other way.
Adaptive C bought 64.4% fewer reranker pairs than fixed B and delivered
zero strict successes to B's one, with 18.1% more total time to terminal.
The effect sizes below describe these development cases.

[Run metadata and stage matrix][metadata] · [Generated report][report] ·
[Arm and pair tables][tables] · [Per-offer evidence][offers] ·
[Paired evidence][pairs] · [Bundle manifest][manifest] · [Supplemental evidence][supplement]

## What improved under matched controls

Strict success requires a timely, approved, correct, fully supported release
with the same snapshot, applied and accepted frontier. Application success
evaluates timely, correct and fully supported output at the accepted history.
Validated success also retains the checked retrieval-invariance credit.
The raw report's published, strict, validated and application counts use
these distinct denominators and rules.

| Matched comparison | Strict / application success | Wins / losses / ties for strict | Paid work and measured outcome |
| --- | --- | --- | --- |
| Eager to lazy, stable policy cell | 0/1 to 1/1 for both | 1 / 0 / 0 | 2 to 1 reader calls, 60.40 to 29.29 reader CUDA s, 71.15 to 29.92 terminal s. Both paid 100 pairs and two verifications. |
| Eager to one-only or targeted, same cell | 0/1 to 1/1 for both | 1 / 0 / 0 for each contrast | Both alternatives made one call. One-only used 29.84 reader CUDA s and 30.42 terminal s. Targeted used 29.41 and 29.97 s. |
| Optimized B to optimized C, three core groups | 1/3 to 1/3 for both | 0 / 0 / 3 | 400 to 128 pairs, four reader calls each, and 117.33 to 119.41 total terminal s. The same stable group succeeded. The other two groups ended in a deadline miss and a verifier rejection for both arms. |
| Legacy B to optimized B, same three groups | 0/3 to 1/3 for both | 1 / 0 / 2 | Eight to four calls and 232.49 to 115.07 reader CUDA s. This contrast combines engineering changes. |
| Legacy B to legacy C, same three groups | 0/3 to 1/3 for both | 1 / 0 / 2 | 400 to 128 pairs and eight calls per arm. The rescued offer also succeeded with optimized B. |
| Optimized B to strict reuse, same three groups | 1/3 to 2/3 for both | 1 / 0 / 2 | 400 to 300 pairs and four to three calls. Reuse won the unrelated-edit cell and reduced that cell's terminal time from 60.52 to 30.25 s. |
| Ordinary strict to strict reuse, forced safe edit | 1/1 to 1/1 for both | 0 / 0 / 1 | 200 to 100 pairs, two to one reader calls, 69.86 to 29.76 terminal s. Both made four verifications. |
| cert100 to authority guard, forced amendment | 0/1 to 0/1 for both | 0 / 0 / 1 | Harmful releases fell from 1/1 to 0/1. The guard doubled paid pairs from 32 to 64 and terminal time rose from 30.41 to 61.73 s. |
| cert100 to same-information metadata control, same amendment | 0/1 to 0/1 for both | 0 / 0 / 1 | The control also abstained with zero harm, 64 pairs and 60.29 terminal s. |
| Full-100 to fixed-prefix proof on fixed32, forced tail edit | Strict 1/1 to 0/1. Application 1/1 to 1/1. | 0 / 1 / 0 | 64 to 32 pairs, two to one calls and 59.5 to 29.8 terminal s. The cheaper release was correct at the accepted history and used an older snapshot. |
| Full-100 to fixed-prefix proof on full100, same tail edit | 1/1 to 1/1 for both | 0 / 0 / 1 | Both stopped on a change inside the pool and spent 200 pairs and two calls. |
| Always probe to early admission | 0/1 to 0/1 for both | 0 / 0 / 1 | Both had one verification rejection, one reader call and 32 paid pairs. No retry avoidance was observed in this case. |
| Optimized B to optimized C, 100- and 131-record corpora | 2/2 to 2/2 for both | 0 / 0 / 2 | 200 to 64 pairs and two calls each across the two corpus sizes. Both sizes used the same subject group, so this is one independent lineage. |

The policy cell `certificate-dev-v1-policies/00-eager` missed its 59.04 s
deadline. `00-lazy` completed on the first reply with the same reranking
and verification counts. The one-only and targeted arms reached the
same result without needing repair. The earlier two-block CUDA diagnostic
also found that lazy cut reader CUDA time by half, with both arms at 2/2.
The overnight policy cell adds a deadline rescue on one bounded case.

`certificate-dev-v1-core/01-B-strictReuse` approved the reused reader and
reranker work at a fresh frontier before the original deadline. The matched
restart bought 100 more pairs and a second generation, then missed its
deadline. `certificate-dev-v1-refresh/safe-B-strictReuse` repeated the paid
work reduction with both arms succeeding. The controlled replacement from
the earlier validation still required fresh inference. The three cross-edit
proof arms in the refresh panel all retained application success and all
lost global strict credit. [Earlier paired diagnostics][prior]

The certificate panels retained six audited cross-edit publications across
47 audited cells and 51 offered demands. Five retained accepted-history
support. `certificate-dev-v1-gate/authority-C-cert100` is the harmful one.
Its pre-edit answer was supported and its retrieval proof replayed, but the
amendment made the published answer wrong and its citations incomplete.
The two authority controls abstained on this same case. The current run
shows no incremental yield or harm benefit for the scope guard over the
simple metadata control. There were zero replay discrepancies among the
audited certificate cells. Two original stress cells lacked complete seals.

The canonical cache recorded two cold shards and 35 verified hits in
37 audited cells with cache telemetry. Cold setup took 2.380 s for 131
documents and 1.921 s for 100. The median warm lookup was 0.013 s with
zero new document encodes on hits. The legacy-versus-canonical drift arms
all failed their one offer. The measured cache gain is index preparation
time. The primary serving-time result and the drift panel support no yield
claim for the cache. The earlier numerical parity check remains the reason
to leave NLI deduplication disabled. The PrefixRisk gate trace still saw an
updated pool with unobserved logits, so an unmeasured change of its paid
path remains unresolved. [Earlier parity and adaptive checks][prior]

## Where end-to-end delivery regressed

B07 and B07-001 together supplied eight independent, audited pairs of the
legacy serving B and C controls under the v2 runner. The optimized arms
are the named certificate comparisons above. C had zero wins, one loss
and seven both-failure ties. Both arms received
two offers in each of the stable, prearrival, irrelevant-edit and in-flight
slices. The single success was B on a stable offer. The planned-minus-audited
gap is zero, so the eight-offer effect is exactly −12.5 percentage points.
A population interval is unavailable from this development comparison.

| Cost or endpoint over eight offers | Fixed B | Adaptive C |
| --- | ---: | ---: |
| Strict successes / publications | 1 / 1 | 0 / 0 |
| Deadline misses | 6 | 7 |
| Verification-rejected terminal outcomes | 1 | 1 |
| Paid reranker pairs | 900 | 320 |
| Reader calls / output tokens | 18 / 771 | 20 / 847 |
| Verification calls / attempts | 19 / 9 | 21 / 10 |
| Reranker wall s | 2.950 | 1.004 |
| Reader wall s | 498.451 | 560.928 |
| Actual reader CUDA stream s | 489.342 | 544.809 |
| Total attempt / queue / terminal wall s | 503.495 / 32.719 / 536.319 | 564.454 / 68.951 / 633.459 |
| Mean terminal wall s per offer | 67.040 | 79.182 |
| Median terminal wall s per offer | 59.562 | 82.817 |
| Paid pairs per strict success | 900 | Undefined |

The lost offer is the stable pair in `B07-001/001-B` and `B07-001/001-C`.
Both arms made two reader calls. C's reader wall was 1.41 s shorter and
reranking was 0.18 s shorter, but C waited 31.63 s in the queue while B
started in under 1 ms. B finished 0.37 s before the deadline. C arrived
29.68 s late. Across the eight offers, C saved 1.95 s in reranking and
spent 62.48 s more in reader wall and 36.23 s more in the queue. These
receipts point to end-to-end reader and queue cost as the limiting factors.

The first run, [recovered M1][m1], had eight B07 pairs with zero strict
successes for either arm. Its pilot selected fixed64. This run's pilot
selected full100 and recalibrated the deadline from 58.94 to 59.04 s and
the offer rate from 0.01160 to 0.01188 per second. The B07 totals therefore
give within-run comparisons, with the earlier run as context. Both runs
observed the same harmful authority-control failure. The registered
three-point yield target and the reader-CUDA efficiency interval have
no confirming evidence from this run.

## Coverage and integrity

| Stage or panel | Original status and evidence |
| --- | --- |
| Preflight, Controller, Development, Model, Report | Complete. Pinned CUDA callbacks ran and the report/export finished. |
| B00, B01, B03 | Complete. B00/B01 archived the recorded Git HEAD and reproduced the historical fixture scores at 3/8 (smoke) and 1/5 (Probe68). B03 reproduced 270 conditions, nine controls and 2,048 stress offers with 256 publications. |
| B02, Calibration | Complete. The pilot audited 21 cells and 63/63 offers on three distinct lineages. Four calibration groups recorded zero harms. |
| B07 and B07-001 | Complete, eight paired offers with the main negative result above. |
| Certificate core, gate, depth, admission, refresh, drift, policies, corpus | Complete. Each received its planned panel. |
| Certificate stress | Stage deadline. Two of four cells audited. `B-optimized` and `B-strictReuse` each had 2/3 strict and application successes and three ties. `B-cert100` saved one partial terminal receipt and C was omitted. |
| B04 SciFact, NFCorpus, FiQA | Stage deadlines after 160.56, 196.57 and 688.56 s. No first query log or usable retrieval receipt was retained. |
| B05-MuSiQue | Complete for three development training groups. Of six offers, three answerable cases abstained and none of the three insufficient cases produced a false confident answer. All official metrics were zero. |
| B06 | Complete for five controlled correction cases. Incumbent had 0/5 correct publications. Ordinary, recheck and sham had 5/5 each. No wrong publications or blinded natural cases. |
| B09 | Complete for six pairs across two groups and three loads. Both arms missed every deadline. C spent 192 pairs to B's 600, with 12 reader calls each. |
| B10 | Complete for 11 offers. The adaptive retrieval toggle saved 68 pairs per offer across its four ties. The other toggles showed no observed yield gain. |
| B11 | Complete for 11 offers. Reduced context had the sole success. The alternate reader was exercised and had zero strict successes on its one offer. |
| B05 HotpotQA, B08a Software and Legal, B08b LongMemEval | Blocked. The approved prospective development reservations were absent. |
| B12 | Blocked. The dedicated natural development public and truth inputs were absent. |

The original matrix has 34 rows, including 25 complete/audited, four partial
and five blocked. All 23 recorded stage receipt references matched local
SHA-256 checks. The raw directory retains 100 sealed cells. All 300 seal
members rehashed successfully. The original portable bundle has seven files
and is byte-identical to the saved ZIP members. It contains 101 offer
projections from 79 traces and 57 paired rows, including missing-arm rows.
B02's 21 separate pilot traces bring the raw seal count to 100. Raw inputs,
logs, model files and transcripts remain under their original local paths.

The original stress forecast used the legacy two-offer calculation. In
the first v2 stress unit, each of four arms drained through the third
offer's deadline at 451.96 s. The old stage cap of 1,125.90 s could not
admit the full 1,807.84 s schedule. The planner now prices all three
offers through the final deadline for each arm, and uses the actual load
and deadline multiplier when pricing subsequent stress units. The
same pilot now gives the first unit a 2,319.41 s cap. The original
five-hour limit and finalization reserve still apply.

The bounded stress follow-up reused the original frozen grid. Windows
Kernel-Power recorded a 307-second standby interval during its fourth
arm. The follow-up hit its cap after three complete seals. The two terminal
receipts from the interrupted fourth arm remain local partial evidence. A
620-second continuation reran that arm alone. It sealed all three offers
in 487.63 s. The assembled four-arm panel matches the original grid byte
for byte and all 12 offers replayed. C ran in a separate job, so these
timings describe the case and do not establish a same-session speed effect.

| Recovered stress arm | Strict / application | Paid pairs | Calls | Reader CUDA s | Deadline misses |
| --- | ---: | ---: | ---: | ---: | ---: |
| B-optimized | 2/3 / 2/3 | 300 | 3 | 105.58 | 0 |
| B-strictReuse | 2/3 / 2/3 | 300 | 3 | 103.91 | 0 |
| B-cert100 | 2/3 / 2/3 | 300 | 3 | 99.05 | 0 |
| C-optimized | 1/3 / 1/3 | 96 | 3 | 106.70 | 1 |

Both B controls tied optimized B on all three offers. C saved 68% of
reranker work and had zero wins, one loss and two ties. On the lost offer,
B published with 0.065 s of slack and C missed by 4.796 s. Both started
within 1 ms of arrival. Reader wall time was 56.63 s for B and 60.02 s
for C. The recovered stress unit scheduled no edits and recorded no
harmful releases or opportunities for strict reuse.

The BEIR stages index their entire pinned source corpus on the CPU before
the first timed query. A prior local paid SciFact check spent 2,041.53 s
building its 5,183-document dense index. FiQA has 57,638 documents and
about 7.3 times the corpus word count. Applying the measured SciFact
indexing cost per word gives a planning estimate of roughly four hours
for FiQA on the pinned CPU encoder. Full FiQA indexing was deferred
under the multi-hour exception. There is no measured FiQA retrieval result.

The SciFact follow-up completed in 1,414.22 s, including 1,284.84 s of
dense indexing. It covered five training queries across four independent
groups. Full100, PrefixRisk, Probe68 and fixed32 all reached 1.000 mean
recall@10 and 0.7774 nDCG@10. PrefixRisk and fixed32 used 32 pairs per
query, and Probe68 used 68. Replay regenerated all saved rerank paths
and TREC scores. The one live query matched the offline execution for
all seven replayed policies.

NFCorpus completed four training queries across four independent groups
in 1,359.64 s, including 1,180.54 s of dense indexing. PrefixRisk and
fixed32 both used 32 pairs per query and moved mean recall@10 from
0.1541 to 0.1697 and mean nDCG@10 from 0.3899 to 0.4357 against full100.
Probe68 tied full100 on both metrics at 68 pairs. All seven replayed
policies agreed on the one live query. Neither collection had enough
live groups to establish the prespecified quality-and-work criterion.
The two recovered panels' per-query metrics and timings are in the
[supplemental evidence][supplement]. No owned worker remained after
either panel or the final stress continuation.

| Evidence | SHA-256 |
| --- | --- |
| Local `portable-results.zip` | `668bd2c1cfb2948f426a73b4c3ca77ab34b565e1bb31f6d3c7f54b76e4fa043e` |
| Local full raw archive inventory | `7a3478f7e189c1459de092d4e8f07f4abce640b3607973310588581c8e9d917b` |
| Regenerated certificate report | `92c3fc192d1fbd5023a9f1e9f5b0b11a3f3a542d2fdfed817c6f961cf866494` |
| Regenerated certificate pairs | `2b423f3ba33a4ff1a53375091c7b19f12595e4e34d3f929c277d6fcda970111c` |

The original run recorded base commit `5dc802c246403676a6e7e63a585039ecdbe1ab87`,
tree `f7ab9cc4d575f05a556e7c10aded66223ca6f6e3`, and a dirty source flag.
Before staging, the exact working-source fingerprint matched its recorded
`261462d3084a2126c445d2dc590b765392ded2a67dba16bbd3396a6e630c9f21`.
The two benchmark component edits are captured with these results. The
run's quick BEIR loader is a separate implementation that excludes groups by
normalized query text. The local optional BEIR train accessor excludes test
IDs only and has no quick-run caller. The MuSiQue quick path supplied the
training rows explicitly. The fixture stage separately archived the base
commit and the run metadata preserves the original dirty flag.

The device was a Windows x64 i5-12450H with a GTX 1650 (4 GiB), driver
592.82 and 16 GiB of host RAM. The CPython 3.10.11 worker used Torch
2.9.1+cu126 and Transformers 4.57.6. The pinned model manifest binds BGE
small, Qwen3-4B-Instruct-2507, MiniLM-L6-v2 and DeBERTa-v3-small NLI.
B11 also used Qwen2.5-0.5B-Instruct. The manifest and input fingerprints
are in the [run metadata][metadata]. This is the original Windows host
class used for the earlier checks. Independent device timing remains open.

## Reproduce the checks

Verify the tracked bundle with CPython 3.14 and the repository source.
Full replay requires the original local run, including the sealed cells
and their bound development inputs. Use a copy for replay.

```powershell
$id = '20261204-031138-d31a4b79'
.\Publish-QuickResults.ps1 -VerifyBundle "benchmark-results/$id"
$env:PYTHONPATH = (Resolve-Path src).Path
$raw = "runs/quick-benchmarks/$id"
$copy = "runs/replay-$id"
Copy-Item -LiteralPath $raw -Destination $copy -Recurse
$env:PRIMA_NATIVE_LIBRARY = Join-Path $PWD 'missing-native-for-replay.dll'
& .\.venv\Scripts\python.exe -B -m prima_act.benchmarks.quick_report --run $copy
& .\.venv\Scripts\python.exe -B -m prima_act.benchmarks.quick_results --run $raw --archive-inventory "runs/$id-raw-files.sha256.json"
```

Offline report replay from the base archive matched the Markdown, both pair
files, certificate JSON and all three SVGs byte for byte. B02 pins seven
implementation files by their original bytes. The archive had CRLF line
endings in those files. Converting the isolated copies to LF matched all
seven saved pins and reproduced the independent audit of 63 pilot offers.
The regenerated `report-data.json` then differed only in recording that the
Report stage had finished. MuSiQue trace reconstruction and the pinned
official scorer independently reproduced its saved metrics. The Windows
suite passed 216 tests against the matching working source, including the
hard-link and local Git publication tests with normal Windows permissions.
The forecast regression brought the passing suite to 217. Native CTest
passed both tests and `pip check` passed.

## Original goal cross-check

| Deliverable | Evidence and remaining limitation |
| --- | --- |
| Baseline recovery and frozen comparison | M1 recovery, independent replay and its unsupported release are in [the baseline report][m1]. The [frozen design][design] and [paired validation][prior] retain data, policy and test provenance. |
| V2 implementation and regression gates | The earlier code gates verified the v1 contracts and v2 changes. This run exercised paid lazy confirmation, verified retry reuse, authority, cache and certificate comparisons. Repair wins, general yield, deduplication parity and new online PrefixRisk certificates remain experimental or deferred under the original evidence rules. |
| Setup, input kit and clean-clone acceptance | The dedicated setup commit is `9336c7f`. The [Windows guide][windows] and prior validation record the clean same-host clone, positive CUDA and CPU readiness, short launcher smoke and simulated failure paths. This full run verifies the overnight path on the tested host. |
| Result handoff | The original local export and disposable Git push were verified. The new seven-member bundle preserves the same schema and full stage statuses. The raw archive inventory stays local. This report and the portable evidence are recorded together on `main`. |
| Optional inputs and held-out claims | The approved reservation and natural input files are required for the five blocked panels. Their results remain unavailable. The original goal's held-out and publication evaluation stays outside this development evidence. |

[metadata]: ../benchmark-results/20261204-031138-d31a4b79/run.json
[report]: ../benchmark-results/20261204-031138-d31a4b79/report.md
[tables]: ../benchmark-results/20261204-031138-d31a4b79/tables.json
[offers]: ../benchmark-results/20261204-031138-d31a4b79/offers.json
[pairs]: ../benchmark-results/20261204-031138-d31a4b79/pairs.json
[manifest]: ../benchmark-results/20261204-031138-d31a4b79/manifest.json
[supplement]: ../benchmark-results/20261204-031138-d31a4b79-supplemental.json
[m1]: development-v2-baseline.md
[prior]: development-v2-validation.md
[design]: development-v2-design.md
[windows]: windows-collaborator.md
