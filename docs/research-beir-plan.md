# Prepared-index BEIR diagnostic

Time all eligible queries in eight normalized training-query groups per corpus, selected by the existing seeded `beir_development` rule with normalized test overlap excluded. SciFact has nine query IDs because one group contains a duplicate. NFCorpus and FiQA each have eight. The sorted ID commitments are in `tools/run_beir_research.py`.

Use the real B04 worker, the preverified model callback, the retained Run 2 Full100 reference, and the immutable full index for each corpus. Keep the existing B04 arm order and report it as a source of timing confounding. Audit all emitted TREC rankings and live replay parity. Record Recall@10, nDCG@10, reranker pairs, and preparation and serving times separately. Each corpus has a 480-second process limit inclusive of restore and finalization. A failed or expired corpus remains missing in coverage. These short, purpose-selected training samples support diagnostics and no confirmatory quality claims.

Recovery uses the terminal three-corpus execution receipt as `--retry-expired` and a new output directory. Only an expired corpus with zero remaining processes is admitted. Its 1,440-second recovery limit preserves the committed query membership, arm order, and model pins. Keep the original timeout and separately charge both elapsed times. Exclude incomplete outputs from the matched metrics.
