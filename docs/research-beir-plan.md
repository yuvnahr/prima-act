# Prepared-index BEIR diagnostic

Time all eligible queries in eight normalized training-query groups per corpus, selected by the existing seeded `beir_development` rule with normalized test overlap excluded. SciFact has nine query IDs because one group contains a duplicate. NFCorpus and FiQA each have eight. The sorted ID commitments are in `tools/run_beir_research.py`.

Use the real B04 worker, the preverified model callback, the retained Run 2 Full100 reference, and the immutable full index for each corpus. Keep the existing B04 arm order and report it as a source of timing confounding. Audit all emitted TREC rankings and live replay parity. Record Recall@10, nDCG@10, reranker pairs, and preparation and serving times separately. Each corpus has a 480-second process limit inclusive of restore and finalization. A failed or expired corpus remains missing in coverage. These short, purpose-selected training samples support diagnostics and no confirmatory quality claims.

Recovery uses the terminal three-corpus execution receipt as `--retry-expired` and a new output directory. Only an expired corpus with zero remaining processes is admitted. Its 1,440-second recovery limit preserves the committed query membership, arm order, and model pins. Keep the original timeout and separately charge both elapsed times. Exclude incomplete outputs from the matched metrics.

## Counterbalanced training diagnostic

The `counterbalanced-v2` profile uses the next 18 normalized training groups per corpus from the same deterministic selection order. It excludes the first eight groups used in the retained diagnostic and every normalized family crossing into test. The three resulting 18-query roster hashes are in `tools/run_beir_research.py`. This establishes disjointness from that diagnostic. Other historical development exposure remains unverified.

Time alternate offers from each sorted roster. The nine timed offers per corpus each run nine arms. The paid arms include fixed depths 32, 64, 68 and 100, PrefixRisk, Probe68 and four random tail positions using each of seeds 17, 29 and 43. Seed 17 shuffles the initial arm order and a cyclic rotation puts each arm in each timing position once. The shared dense request is charged once and included in every end-to-end comparison. Probe68 timing includes its lexical tail lookup. Full100 diagnostic logits are captured after the timed arms, and the public offer, paid work, ranks and raw-logit hashes are sealed before opening relevance grades. The 18-offer cached-logit comparison is an offline projection. The nine-offer physical work, timings and delivery outcomes are reported separately. Per-corpus ranges describe this cohort. Bootstrap quality bounds are descriptive and are omitted for ties or degenerate resamples. The profile makes no noninferiority or efficiency decision.

Each corpus has a 1,000-second cap including index restore, worker startup and finalization, with no retry allocation. The audit emits missing corpus coverage and exits 2 for a partial run. Use a clean published source revision and write raw evidence outside the checkout. The saved indexes and callback receipt bind the historical worker byte-for-byte. For the original Windows caches, use the CRLF worker from `bf8d711f7ff693035659645f3d95297c6b0611c1` with SHA-256 `aaa31ac7bf4aee59c795cab109a4260d9c403a152312154dc477803990646027`. The launcher verifies that digest and the model manifest against the callback receipt before startup. The first diverse parity attempt with the current worker failed at index restore in all three collections. Keep those receipts and charge their actual time.

```powershell
& $python tools/run_beir_research.py --timing-profile counterbalanced-v2 --data $data --out $newRun `
    --model-check $modelCheck --models $models --worker-python $worker --pilot $pilot --historical-worker $historicalWorker
& $python -m prima_act.benchmarks.beir_audit --data $data --run $newRun --out $newAudit
```

The separate `--index-parity` run uses the same launcher with a new output directory, omitting `--timing-profile`. Each corpus receives a 300-second cap with no retry. The worker cold-encodes the first, middle and last persisted shards. These positions and up to three existing training queries are deterministic. It compares exact vectors and all 100 scored ranks on the cold sample, then checks the full-index top 100 after replacing the sampled vectors. Each receipt records whether all full-index vectors were re-encoded. The worker leaves the saved index untouched and retains any mismatches.
