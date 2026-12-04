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
