# Local qualification and Google Cloud launch review

**12 December 2026 · Hold the full campaign.** The engineering work improved coverage and recovery. The local evidence supports a bounded, separately approved target-VM qualification next. It does not establish a reliable end-to-end quality gain or authorize protected measurements. No cloud resources were created for this review.

| Decision | Evidence | Consequence |
| --- | --- | --- |
| Local regression | **Pass** after a clean native rebuild. 401 Python tests, both native tests and 13 shipped files passed. | Keep the build and test sequence. Pin the actual binary on the next host. |
| Local route coverage | **44/44 configured families** have some evidence. The official four-session merge accepted 42. Two separately verified diagnostics close the local inventory. Live VersionRAG was outside scope. | The original interruption and failure remain on record. Only 2/45 families have verified coverage of the full variant set. |
| Scientific improvement | **Inconclusive.** One extra strict success in the 51 overlapping certificate offers. The old eight-pair B07 comparison has no fresh equivalent. One harmful authority case persists. | No general yield, safety, latency or cost claim. Retain the controls. |
| Full Google Cloud run | **No-go.** The [final plan](campaign-plan.json) returns `BLOCKED`. The local evidence merger returns `PARTIAL`. | Qualify the pinned release on the intended VM, resolve eligibility and custody, and obtain independent approvals before measured work. |

## What actually ran

The December 4 baseline was a five-hour **development-v2** allowance. The December 10–12 series was **qualification-v3**, which mixes fresh development work, historical replay, software fixtures and deliberate refusal checks. A route is a family of checks. A cell is one configuration on one block. An offer is one request to one arm. Repeated histories and replayed offers do not supply independent observations.

The qualification used Windows, a GTX 1650 with about 4 GiB, Python 3.10.11 for the model worker, PyTorch 2.9.1+cu126 and CUDA 12.6. The controller was Python 3.14.8. The main qualification source is [54cf3df](https://github.com/yuvnahr/prima-act/commit/54cf3df42b8ce02bbbf1c28411ebafbafe186093). Dedicated and packing measurements used their own frozen checkouts. The scheduler and drift correction landed in [7991409](https://github.com/yuvnahr/prima-act/commit/7991409521953805a5ece961fe9db5733217a41d). The merged code tested locally is `3e9de1b`. The historical measurements retain their own source bindings.

| Receipt | Allowed seconds | Observed seconds | Outcome |
| --- | ---: | ---: | --- |
| Dec 4 development | 18,000 | 15,394.13 | Exit 0. Eight mandatory stages complete. The 34-row matrix still had 25 audited, four partial and five blocked. Setup added 182.83 s. |
| Dec 10 main qualification | 18,000 | 7,036.72 | Exit 124, interrupted. 22 real samples, one full workload, 15 fixtures, two refusal checks, one partial, one failure, two budget omissions and one outside scope. |
| BEIR follow-up | 16,705 | 1,235.91 | Exit 3. All three selected corpora completed on the longer wall protocol. |
| VersionQA follow-up | 283 | 28.29 | Exit 3. Original-source mapping verified. |
| Stress follow-up | 8,038 | 5,541.51 | Exit 3. Levels 0, 1, 2, 3 and 5 joined level 4 from the main session. |
| B02 recovery | 5,400 | 3,274.49 | Exit 0. Six previously sealed blocks retained, 21/21 audited at finish. |
| Drift recovery | 750 | 317.95 | Exit 0. All four uncached cells audited. |

Observed times use session status for the series and outer watchdogs for the two diagnostics. The four sessions sum to 13,842.44 s. Including both diagnostics gives 17,434.88 s, about 4 h 51 min of accumulated work across separate allowances. This excludes setup, intervening time, short pilots and preflights. It cannot demonstrate that an uninterrupted five-hour command finishes. Exit 3 on these targeted runs preserves the incomplete overall roster even when the selected work succeeds. All six outer watchdogs recorded zero remaining job processes.

**Failure diagnosis.** The first B02 allocation was 1,314.72 s. It ended after six sealed blocks. The resume preflight imported six, added two and stopped at exit 124 with 24 offers. The completed recovery reused six original traces, so dividing its 3,274 s by the old full-pilot time would exaggerate a speed gain. Drift originally exited 1 with `shared embedding shard receipt differs`. Its legacy and canonical arms lacked serving-v2 but received a shared cache. The scoped recovery removed that input. The merged implementation disables the cache for drift and reserves 750 s, and reserves 5,400 s for B02. Both changes have regression tests. The separate recovery commands are evidence for these remedies. A complete new run of the integrated scheduler remains untested.

**What the merger proves.** The pinned replay regenerated the four-session merge byte for byte and verified both recovery receipts. Of the 42 formal entries, 23 are audited samples, two are full selected workloads, 15 are fixture-only and two test that unauthorized work is refused. Only dedicated development and the combined stress levels meet the verifier's variant rule. BEIR completed one selected protocol. Its other timing variants remain open. The [route ledger](qualification.json) preserves all 43 families without full variant parity, the original statuses, budgets, resource counts, receipt hashes and the separate diagnostics. There are no missing configured partitions. Neither recovery was silently promoted into the formal merge.

## Comparison with the earlier five-hour run

[December 4 analysis](../../docs/development-v2-overnight-results.md) · [Original public bundle](../../benchmark-results/20261204-031138-d31a4b79/) · [31 matched panel and arm totals](comparison.json) · [Current cells and source differences](cells.json)

Strict credit requires a timely, approved, correct and supported answer at the required fresh frontier. Application credit judges the answer at the accepted history and can survive some snapshot changes. An abstention can avoid harm while earning no strict success. Reranker pairs measure one part of the work. Reader CUDA time measures generation work and excludes queueing and other wall time.

| Like-for-like scope where available | Dec 4 | Dec 10–12 | Interpretation |
| --- | ---: | ---: | --- |
| B02 pilot | 63/63, full100 | 63/63, fixed32 | Three distinct histories repeated. Unchanged success, different choice under measured timing. |
| Selected deadline and offered rate per second | 59.042 s, 0.011877 | 58.720 s, 0.012098 | The new pilot finished later. The certificate grid retained the old 59.042 s schedule. |
| Overlapping certificate strict / application | 24/51, 29/51 | 25/51, 30/51 | One extra success, +1.96 percentage points descriptively. The 51 offers mix different tests and correlated histories. |
| Same overlap, harmful releases | 1 | 1 | The authority amendment failure remains. |
| Same overlap, pairs / reader calls | 4,396 / 76 | 4,364 / 74 | Both reductions come from legacy C in the core panel. |
| Same overlap, reader CUDA | 2,172.00 s | 2,089.29 s | Down 3.8% in this mix. No independent estimate of production savings. |
| Stress coverage | 2 of 4 cells at level 0 | 24/24 cells across six levels | Eight of 12 level-0 offers succeeded. Only two of the other 60 succeeded. |
| BEIR B04 | Three timeouts before a usable first query | Three spots and a complete 54-query sweep | New evidence of feasibility. No earlier usable timing denominator for a speedup. |
| Main B07 | B 1/8, C 0/8 | First four pairs replayed, both 0/4 | B07-001 contained the old B win. The replay omits that second block. No fresh B07 comparison. |

The overlap includes eight non-stress panels and only the two previously sealed level-0 stress arms. The grids retain demands, events, settings and caps. The model asset digest matches, but the worker digest changed and the core minimum reader estimate moved from 34.712 to 74.280 s. Run order, load and timing also matter. The lone net gain is optimized C on block 01 at 58.889 s, just **0.152 s inside** the old deadline. Optimized B took 59.584 s. A small timing shift can reverse this comparison. The earlier main B07 result still stands. C used 64.4% fewer reranker pairs yet took 633.46 s to terminal versus B's 536.32 s across eight offers.

### Fresh development outcomes

| Panel | Result | Meaning |
| --- | --- | --- |
| Core, three histories per arm | Legacy B 0/3, legacy C 1/3, optimized B 1/3, optimized C 2/3, B strict reuse 2/3 | Optimized C paid 128 versus B's 400 pairs, but used four calls and 117.05 versus 113.08 reader CUDA s. Strict reuse paid 300 pairs, three calls and 84.22 s. |
| Deferred generation | Eager 0/1 at 76.83 s, one-only 1/1 at 29.23 s, lazy 1/1 at 29.48 s, targeted 1/1 at 29.46 s | One generation saved on a stable case. No separation among the successful alternatives. |
| Refresh and depth | Safe strict restart and reuse both 1/1 at 77.23 and 29.66 s. Three cross-edit refresh arms each got application credit only. The fixed32 tail proof also lost strict credit. | Rechecking freshness matters even when content remains correct. Both full100 tail arms succeeded. |
| Gate and admission | C-cert100 had 3/5 strict, 4/5 application and one harmful release. Authority and metadata controls each abstained on the amendment. Both admission arms failed 0/1. | No incremental benefit demonstrated for authority over metadata, or early admission over always probing. |
| Corpus and drift | B and C each 2/2 on 100 and 131 records from one lineage. Drift 0/4 with two deadline misses and two verification rejections. | The drift repair restores auditability. It does not improve yield. |
| Dedicated retry | All 15 cells succeeded. Independent reuse used four reader calls and 160 pairs versus restart's six calls and 192 pairs. | Separating edit fell from 59.18 to 29.88 s. Changing edit still needed two calls. Three controlled histories limit inference. |
| Crossed rehearsal | Pilot and main both sealed 9/9 arms. Reader-only lost to restart in the pilot. All 13 main contrasts tied on strict success. | One changing history, one load and one deadline. No bootstrap interval or reliable interaction estimate. |
| Calibration | Zero harms in four groups. One-sided 95% upper bound 52.71%, target 1%. Gate failed, fallback full100. | The tiny sample cannot demonstrate the required risk bound. Keep this separate from B02's depth choice. |

Across all nine certificate panels, 69 cells supplied 117 offers, 31 strict and 37 application successes, seven certified publications and one harmful release. The dedicated 15 cells are separate. No certificate panel reported a replay discrepancy. Cache telemetry showed 57 verified hits and two new shards. The earlier run recorded 35 hits and two new shards. The workloads differ, so hit counts alone cannot establish faster service.

| Six stress levels combined | Strict / 18 | Deadline misses | Paid pairs | Reader calls |
| --- | ---: | ---: | ---: | ---: |
| B optimized | 2 | 7 | 2,700 | 25 |
| B strict reuse | 3 | 7 | 2,500 | 25 |
| B cert100 | 2 | 7 | 2,500 | 25 |
| C optimized | 3 | 10 | 864 | 27 |

Strict successes by level were **8, 1, 1, 0, 0, 0**, each out of 12. The 62 unsuccessful offers comprised 31 deadlines, 23 verifier rejections, six stale frontiers, one stale publication and one pair-budget stop. Level 5 had only two deadline misses, so raising deadlines alone would leave most failures there unresolved.

### Retrieval, transfer and correction

The train-only [retrieval tables](retrieval.json) cover nine timed arms per query, plus untimed controls. Each corpus supplied 18 quality projections and nine timed queries. All 243 timed arm executions completed with zero replay mismatches. Quality uses the full 18, latency the timed nine. Higher nDCG rewards relevant documents near the top. Recall measures relevant material recovered.

| Corpus | Independent groups | nDCG dense / fixed32 / full100 | Recall fixed32 / full100 | Median seconds fixed32 / full100 |
| --- | ---: | ---: | ---: | ---: |
| SciFact | 18 | .799 / .645 / .645 | .778 / .778 | 1.75 / 5.47 |
| NFCorpus | 16 | .369 / .367 / .327 | .317 / .223 | 1.74 / 5.41 |
| FiQA | 18 | .293 / .273 / .254 | .376 / .320 | 1.83 / 5.46 |

Fixed32 used roughly one-third the median live time of full100. NFCorpus had five nDCG wins, one loss and 12 ties, with a recorded paired 95% interval of +.004 to +.093. FiQA had three wins and 15 ties with an interval touching zero. SciFact had 18 ties. These are exploratory training comparisons across several arms. Dense alone had the highest nDCG of these three choices on every corpus. No timed dense comparison is implied.

The separate two-query spots gave fixed32/full100 nDCG of .624/.624, .000/.000 and .054/.050 respectively. Keep the spots separate from the sweep. Restored-index ranking checks were exact on the sampled checks for 5,183 SciFact, 3,633 NFCorpus and 57,638 FiQA documents. Cold checks covered 191, 137 and 191 documents respectively.

| Other work | Result and limit |
| --- | --- |
| B05 MuSiQue | Dec 4 replay, six offers in three groups. Three false abstentions, zero false confident answers, zero answer and support F1. |
| Equal-cap packing | All three arms missed the answerable case in one two-offer group. Source balancing lost support at packing. Rank-only and legacy had no recorded earlier support loss. Even the offline gold diagnostic produced no substantive answer. |
| B06 | Incumbent 0/5 correct publications. Ordinary, recheck and sham each 5/5 with zero harm. No separation from sham. **0/200** independent blinded natural groups. |
| B09, B10, B11 | Historical replays at 0/12, 0/11 and 1/11 successes. B11's prior win was reduced context. No new model comparison. |
| VersionQA | Software 21,023 exact and 29 ambiguous, legal 18,773 exact and 162 ambiguous. Mapping passed. Ambiguous matches still need explicit treatment. Human truth remains unverified. |
| HotpotQA, VersionQA Software and Legal, LongMemEval, natural B12 | Two fixture cases apiece. The previously blocked real workloads still lack approved or independently reviewed evidence here. Live VersionRAG was excluded. |
| Private replay | Both scoped projections passed on the same host, 135 private members and 27 compact files checked. No independent host or confirmatory inference. |

[Detailed development, paired and transfer results](development.json) · [B02 blocks, timing, calibration](pilot.json) · [Checks against the older run](cross-checks.json)

## Engineering and cloud audit

**Verification trail.** The previous public bundle passed its own verifier. Rehashing the baseline checked 300 members in 100 seals. Current checks covered 318 members in 106 main-session seals, 60 in 20 follow-up stress seals, 63 in 21 recovered B02 seals and 12 in four recovered drift seals. These inventories overlap, including the six reused pilot traces. Receipt hashes for B07, B09, B10, B11 and MuSiQue match December 4 exactly.

The [local inventory](local-checks.json) includes 83 ancillary status snapshots outside the four official sessions, including retries and negative tests. Seventy-one say incomplete, eight interrupted, three failed and one retained a running state. A partial-roster status is common for a successful targeted check. The old `bc-local-short-parity` record has no terminal result and earns no credit. Earlier failures involved SciFact startup, private replay and guarded simulations. Short depth, admission, simulation, VersionQA and paired attempts were interrupted. Later scoped passes supersede those attempts only for the workloads they actually exercised. The 240 s readiness callback left no receipt. A subsequent baseline callback verified, and the pinned local profile completed in 47.45 s. The separate fixture rehearsal took 282.75 s, and the paired pilot took 596.75 s.

| Layer | Checked evidence | Remaining release condition |
| --- | --- | --- |
| Build and source | [Local regression record](engineering.json). The initial default DLL lacked `prima_confirm_trace`. Rebuilding fixed the mismatch. The sandbox denied hard links and the temporary Git publication test failed there. All 401 passed on the host in 236.60 s. | Rebuild in a clean output directory, check the actual loaded DLL and record its digest. The new local DLL differs from the measurement binary. Do not transplant the old profile. |
| Hosted tests | [Closure](https://github.com/yuvnahr/prima-act/actions/runs/48521632580) and [recovery](https://github.com/yuvnahr/prima-act/actions/runs/48939032843) each passed all five jobs, including Windows and Linux Debug and Release. Both frozen sources passed their push workflows. | Check the published main revision separately. Tests cannot establish perfect code or VM behavior. |
| Fixtures and controls | Smoke 3/8 and Probe68 1/5 reproduced the expected historical scores. B03 covered 270 conditions, nine controls and 2,048 stress offers with 256 publications. Eleven fixture suites passed 47 cases, including 14 recovery and four cloud checks. All 12 unauthorized operations were denied. | Keep refusal tests separate from real protected execution. [Case names, race witnesses and synthetic planning simulations](software.json) include the 32-campaign crossed smoke test. Simulation results are planning evidence only. |
| A and B, build and feasibility | Earlier source-bound local build and development reports passed. The four-session merge independently replayed. | Rerun both phases on the exact deployment commit, controller, library, assets and VM. Preserve external status pins, clean build and private replay receipts. |
| C and D, eligibility and estimation | The default [campaign inventory](campaign-plan.json) lists all phases as unrun, 15 unconfigured operations and 13 missing paired inputs. The planner sets the default block conservatively. Earlier named requests are pending independent approval. | Obtain disjoint histories, independent truth, exposure reconciliation, valid scope attestations and a frozen registration. Pin the external execution checkpoint, model, device and custody paths. Qualify calibration before protected inference. |
| E through G, secondary, transfer and historical work | Fixtures, exposed samples and historical replay only for much of this scope. | Bind each exact operation to its reviewed inputs, permission and wall allocation. Keep live upstream access and historical confirmation separately authorized. |
| VM, storage and spending | Local tests cover launcher exit, hung process cleanup, callback timeout and the offline cost and stop plan. The example assumes 500 cells, two attempts each, 581,270 bytes per trace after margin, 581,270,000 projected trace bytes and 32,869,433,871 required persistent bytes. | Replace the example's six-hour window and 2099 stop date. Recount actual cells, retries, indexes, temporary peaks, backup and retention. Verify funding, current quote, project, quota, capacity, image, driver, private access and absolute stop on the target. No live cost or quota check was performed. |
| Recovery and H, independent release | Local termination, archive and tamper tests passed. | On the guest verify cancellation, zero survivors, reboot, checkpoint restore, throughput and disk persistence. Return the restricted archive, verify an independent backup and distinct-host replay, then approve compact exhibits. Confirm VM stop, retained disks and actual charges. |

A **plan-only** check at the integrated revision using the historical private inputs admitted 38 families, deferred five, blocked the paired profile or assets, and excluded Live VersionRAG. The planner estimates 44,110.28 executable seconds and at least 26,896 additional seconds beyond the first session under its budgeting rules. Follow-up allowances were 10,651 s for depth, stress and packing, 872 s for wire parity and 16,705 s for BEIR timing. These are local reservations, not a VM runtime forecast. Reprofile and regenerate the plan after freezing the target revision. See [campaign operations](../../docs/campaign-operations.md), [acquisition and custody](../../docs/acquisition-runbook.md) and the [final runbook](../../docs/final-benchmark-runbook.md).

**Recheck the public data** from the repository root with `python benchmark-readiness/20261212-local-qualification/verify.py`. The [digest inventory](sha256.json) covers 11 JSON projections. The verifier checks their hashes, source receipt relationships, prior arm totals, current cells and retrieval denominators. Full replay still requires the separately held inputs and traces. The public package omits raw inference, model files, operator configurations, real prompts, labels, local paths and private archives.

## Last check before spending on the full run

1. **Address the harmful amendment first.** Keep the authority and metadata abstention controls. Require the existing stale-answer challenge to fail closed in the intended serving policy. Never weaken calibration or grant strict credit for older snapshots to improve the score.
2. **Measure deadline margin and queueing.** Log queue, reader and retry time together on the VM. Inspect the 74.28 s reader estimate against the 59.04 s development window. Verify its effect on admission with a short controlled check before changing a threshold. The observed C win had only 152 ms of margin.
3. **Keep fixed32 and dense as controls.** The retrieval savings are credible locally. Generation remains expensive, and C missed more stress deadlines. Keep the registered depth comparison intact and avoid picking a winner on exposed training queries.
4. **Inspect abstentions before tuning packing.** Check the existing gold-context reader response and rejection reason, then the source-balanced packing loss. More context alone has little support from this sample. Keep caps and scoring fixed.
5. **Spend the next approved window on the VM checks.** Rebuild and pin the release, regenerate the profile, exercise one bounded workload with cancel and restore, and verify storage and independent replay. Resolve the protected-data and approval gaps before scaling. No scoring, eligibility, benchmark thresholds or model behavior were changed during this review.
