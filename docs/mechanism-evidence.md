# Mechanism evidence

Run 1 values below come from the retained historical report. Its original and replay output trees were removed locally at the project owner’s request. Run 2 was verified from the original raw directory and its committed portable projection. [Run 1 baseline](development-v2-baseline.md) · [Run 2 report](development-v2-overnight-results.md)

| Proof or mechanism | Decision target | Run 1 | Run 2 and change |
| --- | --- | --- | --- |
| B07 paired delivery | C − B at least +3 percentage points, two-sided 95% lower bound above zero, zero invalid strict releases | Eight pairs, fixed64 reference. Comparable offer-by-offer costs NR. | Eight pairs, Full100 reference, 0 wins, 1 loss and 7 ties. All ten C attempts bought 32 pairs. Queue behavior changed across the two stream blocks. |
| B07 efficiency alternative | One-sided yield lower bound above −1 point and reader CUDA ratio upper bound below 0.85 | NR | The observed paired sample cannot establish either bound. |
| Retrieval proof across an authority amendment | Strict release, retrieval proof validity, accepted-history support and semantic harm each checked | One harmful accepted-history release while the retrieval proof survived. | The proof counterexample remained. The matched public-metadata guard suppressed the same bad release on the observed case. |
| Calibration | At least 512 disjoint groups and at most 1% one-sided upper risk | 0/4 harms, upper bound 52.71%. | Four diagnostic groups. The risk gate remains open. |
| BEIR quality and work | Recall@10 and nDCG@10 lower bounds above −0.01 with work savings | All three timed collections missed. | All three timed collections missed. Separate follow-ups covered five SciFact and four NFCorpus train queries. FiQA had no usable historical result. |
| Matched ordinary, recheck and sham | Incremental repairs and harm in genuine errors, holding cost and opportunity constant | Five controlled repairs tied. | Controlled evidence remains separate from natural repair. |
| Concurrent stress | Completed matched arms with verified live edits and queue effects | Six incomplete pairs retained as missing in the published cross-run analysis. | Two of four original arms sealed. Later assembled evidence used separate sessions with zero scheduled edits. |

## Historical B07 order

In Run 2 block `B07`, both arms missed their four offers. In block `B07-001`, the stable offer arrived at 189.442656 seconds. Full100 began it at 189.447810 seconds and published. C first retried the preceding in-flight offer. That retry ran from 163.230286 to 221.074726 seconds and missed. C began the stable offer at 221.076595 seconds, 31.633939 seconds after arrival, and missed its original 59.041512225-second service deadline. These are observed within-session timestamps under the historical arms. Their order identifies a potential spillover mechanism for a separately controlled queue study.

## New matched diagnostic

The three-block CUDA experiment tested shared optimized Fixed32, optimized Full100, optimized C, and optimized Full100 with strict verified reuse. All 12 planned offers were admitted, sealed, and independently rescored. Each arm was 3/3 for global strict, validated and application delivery. There were no observed harms or deadline misses. The retained result and its offline reproduction have identical SHA-256 `c98c8410ab38a7e7e0654c54c521e60a30b61cdbe7834acabf41d966eb6338e5`. [Plan](research-diagnostic-plan.md) · [Portable offers](../benchmark-readiness/20261204-acquisition/matched-offers.json) · [Portable pairs](../benchmark-readiness/20261204-acquisition/matched-pairs.json)

| Candidate relative to optimized Full100 | Strict wins/losses/ties | Reranker pairs | Reader calls | Reader CUDA seconds | Decision evidence |
| --- | --- | ---: | ---: | ---: | --- |
| Fixed32 | 0/0/3 | 160 vs 500 | 5 vs 5 | 146.0 vs 145.3 | Pair work fell. The three cases required no observed deeper rescue. |
| Optimized C | 0/0/3 | 160 vs 500 | 5 vs 5 | 145.6 vs 145.3 | C executed five depth-32 attempts. Adaptive benefit beyond Fixed32 remains unresolved. |
| Strict verified reuse | 0/0/3 | 400 vs 500 | 4 vs 5 | 116.6 vs 145.3 | The eligible unrelated-edit retry reused 100 pairs and a reader result, then earned fresh approval. |

Two controlled overlaps occurred per arm. Reuse saved prior work on one of its two overlaps. The answer-changing edit required full paid processing and delivered with current approval. Strict reuse’s descriptive CUDA ratio was about 0.803. Three independent controlled blocks provide too little information for the historical efficiency gate or estimates of opportunity prevalence, queue spillovers and future delivery harm. Keep the strict replay controls, test independently scheduled overlaps and stronger fixed baselines, and defer confirmatory claims.

## Historical MuSiQue error funnel

The official scorer reproduced zero answer, support and group sufficiency scores on all six original train offers, paired over three groups with two, three and four hops. The three answerable offers all retained every supporting paragraph in dense retrieval. Only one retained every supporting paragraph source after packing. The reader returned 12 proposals without a non-UNKNOWN answer. Verification rejected all six offers, yielding three false abstentions and zero false confident answers. The packed-context counts use source identity and stop short of certifying that each selected span fully contained the supporting evidence. [Machine checks](../benchmark-readiness/20261204-acquisition/checks.json)

The precommitted extension independently reconstructed and rescored six offers in three additional disjoint train groups. Each hop count from two to four had one matched pair. Dense retrieval retained all supporting paragraphs in 3/3 answerable offers. Packing retained all supporting paragraph sources in 0/3. Across 11 reader calls, no proposal supplied an answer. The official evaluator reproduced zero answer, support and group sufficiency scores and counted three false abstentions and zero false confident answers. [Machine checks](../benchmark-readiness/20261204-acquisition/checks.json)

## Prepared and timed work

The three full BEIR indexes cover 5,183 SciFact, 3,633 NFCorpus and 57,638 FiQA documents in 21, 15 and 225 shards. Cold preparation took 610.085, 430.976 and 6,672.456 seconds respectively, about 2.14 hours of indexing. All three cold/restored rank comparisons were exact on the predeclared 256-document subsets. The serving clock begins after index preparation. [Machine checks](../benchmark-readiness/20261204-acquisition/checks.json)

The bounded CUDA run independently rescored all 25 train queries in 23 groups across six live reranker policies. Every live result replayed exactly. Fixed32 and PrefixRisk agreed throughout the sample. They bought 800 pairs against Full100's 2,500 and lost recall and nDCG on one SciFact query. Probe68 matched Full100's sample metrics across all three corpora with 1,700 pairs. On SciFact, the PrefixRisk paired lower bounds were −0.33333 for Recall@10 and −0.11111 for nDCG@10. None of these small, train-only comparisons establishes quality on a future population. [Per-query commitments, work and paired bounds](../benchmark-readiness/20261204-acquisition/checks.json)

| Corpus | Queries / groups | Full100 Recall@10 / nDCG@10 | PrefixRisk Recall@10 / nDCG@10 | Full100 / PrefixRisk / Probe68 pairs |
| --- | ---: | ---: | ---: | ---: |
| SciFact | 9 / 8 | 0.8889 / 0.6911 | 0.7778 / 0.6541 | 900 / 288 / 612 |
| NFCorpus | 8 / 7 | 0.1466 / 0.3240 | 0.1544 / 0.3469 | 800 / 256 / 544 |
| FiQA | 8 / 8 | 0.4688 / 0.4200 | 0.5313 / 0.4455 | 800 / 256 / 544 |

SciFact completed in 411.199 seconds. NFCorpus and FiQA expired after about 480 seconds each in the first attempt. Their separately logged retries kept the same inputs and completed in 644.524 and 782.684 seconds. Total measured job wall time including both expirations was 46.63 minutes. Pair counts measure reranker work. They cannot substitute for end-to-end latency or reader CUDA measurements. [Execution receipts](../benchmark-readiness/20261204-acquisition/checks.json)

The committed edit-active stress design crosses six load/deadline/edit schedules with four arms and three offers per arm. The six fixed windows sum to about 1.64 hours at the Run 2 rate before warm-up, drain and export. Treat it as a separate workload. The original 2/4 sealed stress arms and the zero-edit supplement cannot measure concurrent reuse. [Prospective schedule and power](research-prospective-design.md)

## B10 factorial and controls

The bounded B10 run sealed all 11 offers across the eight retrieval, recheck and retry combinations, no-graph packing and the two verification controls. Each arm attempted the same development lineage. An accepted edit overlapped all 11 attempts. The verifier approved a candidate on every attempt, and every offer reached its deadline before publication. No arm retried. Prefix variants used 32 reranker pairs per offer and fixed variants used 100. The one-lineage result establishes that the edit could overlap real work under the schedule. The zero-delivery outcome leaves the incremental recheck and retry effects unresolved.

## B09 load and B11 perturbations

B09 independently replayed 6/6 cells and 12/12 offers at 0.3×, 0.7× and 1.2× reference capacity under the 59.041512225-second deadline. All six pairs tied with zero strict deliveries. C used 192 reranker pairs across six offers against B's 600. Queue p95 was at most 0.85 seconds at the two lower loads and 11.27–11.44 seconds at 1.2×. The 0.5× and 2× deadlines remain in the prospective grid. The low-load pair was measured in the original session and the other two pairs in the resumed session.

B11 independently replayed 11/11 cells on the same workstation. Reduced context delivered the only strict result. It used 891 reader input tokens and 55.20 seconds of reader CUDA time against the reference's 1,995 tokens and 76.53 seconds. The alternate reader used 1,012 input tokens and 21.90 seconds of reader CUDA time and made no strict delivery. That arm ran in the recovery session. Each B11 cell covered one offer on the same lineage, so its pair differences describe the observed perturbation only. [Secondary results and receipts](../benchmark-readiness/20261204-acquisition/checks.json)

## Edit-active stress

The same-session 0.7× load block completed all four arms and 12/12 offers. Each arm accepted 12 edits, with 11 attempt overlaps across the four arms. The scheduled answer-lineage change reached the queue before that lineage began processing. No observed attempt spanned a change to its own lineage. The three comparisons against optimized B each tied 0–0 across three matched offers. All arms had zero publications, including zero harmful releases, and strict reuse reused zero pairs or reader calls. Optimized C used 128 pairs against optimized B's 300 for this block. The result measures work under observed edit activity and leaves certification and reuse efficacy unresolved on this stress schedule. [Offer ledgers and paired endpoints](../benchmark-readiness/20261204-acquisition/checks.json)
