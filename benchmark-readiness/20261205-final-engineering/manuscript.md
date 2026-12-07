# Manuscript evidence

NR indicates unavailable evidence. Keep each endpoint and cohort separate.

| Study | Endpoint | Observation | Interpretation |
| --- | --- | --- | --- |
| Original B07 | C - B decision targets | +0.03 point and two-sided lower above 0 | Historical protocol [Source](../../docs/benchmarks.md) |
| Run 1 | B07 paired sample | 8; offer costs NR | Aggregate-only; fixed64 reference [Source](../../docs/mechanism-evidence.md) |
| Run 2 | Primary strict B / C | 1/8 / 0/8 | Full100 reference; historical development [Source](../../docs/development-v2-overnight-results.md) |
| Run 2 | All compact global strict | 26/101 | Mixed experiments; descriptive census [Source](../../benchmark-results/20261204-031138-d31a4b79/tables.json) |
| Run 2 | Incomplete retained pairs | 6/57 | No retrospective imputation [Source](../../benchmark-results/20261204-031138-d31a4b79/pairs.json) |
| Acquisition development | Timed train BEIR queries | 25 | Three distinct collections; native quality [Source](../20261204-acquisition/checks.json) |
| Run 1 authority amendment | Harm under retrieval invariance | 1 observed counterexample | Current authority differed while proof held [Source](../../docs/development-v2-baseline.md) |
| New strict retry development | coupled | 3/3 strict; 160 pairs; 147.485 reader CUDA s | Controlled, exposed, descriptive [Source](development/observations.json) |
| New strict retry development | independent | 3/3 strict; 160 pairs; 116.620 reader CUDA s | Controlled, exposed, descriptive [Source](development/observations.json) |
| New strict retry development | reader | 3/3 strict; 192 pairs; 118.360 reader CUDA s | Controlled, exposed, descriptive [Source](development/observations.json) |
| New strict retry development | restart | 3/3 strict; 192 pairs; 177.998 reader CUDA s | Controlled, exposed, descriptive [Source](development/observations.json) |
| New strict retry development | retrieval | 3/3 strict; 160 pairs; 178.369 reader CUDA s | Controlled, exposed, descriptive [Source](development/observations.json) |
| New fixed-cap MuSiQue | rank-only-v1 | 0/2 publications | Same exposed answerable and insufficient group [Source](packing-observations.json) |
| New fixed-cap MuSiQue | legacy | 0/2 publications | Same exposed answerable and insufficient group [Source](packing-observations.json) |
| New fixed-cap MuSiQue | source-balanced-v1 | 0/2 publications | Same exposed answerable and insufficient group [Source](packing-observations.json) |
| Prospective planning fixture | Any family decision under the joint null | 0/64 simulated campaigns | Synthetic fixed-block planning scenario [Source](full-decision-simulation-v2.json) |
| Counterbalanced BEIR training | Audited projection and timed coverage | 0/54 projected and 0/27 timed | Disjoint from the retained diagnostic, descriptive training evidence [Source](beir-development-observations.json) |
| NFCorpus disjoint spot check | Durable projection and timed coverage | 2/2 projected and 1/1 timed | Descriptive coverage from the separately committed training sample [Source](beir-development-observations.json) |
| SciFact disjoint spot check | Durable projection and timed coverage | 2/2 projected and 1/1 timed | Descriptive coverage from the separately committed training sample [Source](beir-development-observations.json) |
| FiQA disjoint spot check | Durable projection and timed coverage | 2/2 projected and 1/1 timed | Descriptive coverage from the separately committed training sample [Source](beir-development-observations.json) |
| Shared-restart planning simulation | shared-joint-null | 1/80 decisions; 76/80 joint coverage | Synthetic campaigns with shared restart outcomes [Source](shared-family-simulation-v3.json) |
| Shared-restart planning simulation | at-gain-margin | 75/80 decisions; 78/80 joint coverage | Synthetic campaigns with shared restart outcomes [Source](shared-family-simulation-v3.json) |
| Shared-restart planning simulation | above-margin-clustered | 79/80 decisions; 78/80 joint coverage | Synthetic campaigns with shared restart outcomes [Source](shared-family-simulation-v3.json) |
| Shared-restart planning simulation | cost-and-yield-boundaries | 6/80 decisions; 76/80 joint coverage | Synthetic campaigns with shared restart outcomes [Source](shared-family-simulation-v3.json) |
| Shared-restart planning simulation | queue-loss-and-safety | 0/80 decisions; 76/80 joint coverage | Synthetic campaigns with shared restart outcomes [Source](shared-family-simulation-v3.json) |
| Shared-restart planning simulation | only-1024-offers-per-arm | 0/80 decisions; 69/80 joint coverage | Synthetic campaigns with shared restart outcomes [Source](shared-family-simulation-v3.json) |
| Guarded-v3 implementation check | joint-null | 0/2304 unresolved pairs; 0/12 decisions | Synthetic smoke protocol [Source](full-decision-guarded-v3-smoke.json) |
| Guarded-v3 implementation check | unknown-truth | 1316/2304 unresolved pairs; 0/12 decisions | Synthetic smoke protocol [Source](full-decision-guarded-v3-smoke.json) |
| Guarded-v3 implementation check | entirely-missing | 2304/2304 unresolved pairs; 0/12 decisions | Synthetic smoke protocol [Source](full-decision-guarded-v3-smoke.json) |
| Guarded-v3 shared-restart planning | clustered-joint-null | 0/64 decisions with 218 to 218 connected blocks per campaign | Synthetic campaigns with controlled history repetition and missingness [Source](shared-family-simulation-guarded-v3.json) |
| Guarded-v3 shared-restart planning | at-gain-margin | 53/64 decisions with 218 to 218 connected blocks per campaign | Synthetic campaigns with controlled history repetition and missingness [Source](shared-family-simulation-guarded-v3.json) |
| Guarded-v3 shared-restart planning | above-margin-clustered | 63/64 decisions with 218 to 218 connected blocks per campaign | Synthetic campaigns with controlled history repetition and missingness [Source](shared-family-simulation-guarded-v3.json) |
| Guarded-v3 shared-restart planning | degraded-support | 0/64 decisions with 213 to 218 connected blocks per campaign | Synthetic campaigns with controlled history repetition and missingness [Source](shared-family-simulation-guarded-v3.json) |
| Guarded-v3 shared-restart planning | repeated-histories | 0/64 decisions with 109 to 109 connected blocks per campaign | Synthetic campaigns with controlled history repetition and missingness [Source](shared-family-simulation-guarded-v3.json) |
| Guarded-v3 shared-restart planning | only-1024-offers-per-arm | 0/64 decisions with 128 to 128 connected blocks per campaign | Synthetic campaigns with controlled history repetition and missingness [Source](shared-family-simulation-guarded-v3.json) |
| Independent estimation | Strict causal contrast | NR | Later authorized measurements [Source](task-ledger.json) |
| Original confirmation | Strict causal contrast | NR | Later authorized measurements [Source](task-ledger.json) |

[Paired transitions and missingness bounds](development/pairs.csv) · [Reader work](development/reader-work.svg)

[Operating figures](operating-exhibits.svg) · [Source data](operating-observations.csv)
