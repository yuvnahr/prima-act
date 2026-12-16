# PRIMA-ACT

Before renting GPUs, use the [access tests, independent review and exposure audit](docs/pre-rental.md).

For a fresh Windows VM, start with [one-command preparation and private staging](docs/windows-inputs.md).
After installing the independently approved role reference, use `Prepare-Qualification.ps1 -Side A` or
`-Side B`. The separate `Prepare-Benchmark-A.ps1` and `Prepare-Benchmark-B.ps1` commands require a reviewed
split and allocation. Preparation is the default. Add `-Start` only for an authorized transition.
For restricted Google Drive releases see the [VM path guide](docs/instructions.md) and
[Drive staging procedure](docs/windows-inputs.md#restricted-drive-releases).

“Can I return a laptop after 20 days?” Imagine a support agent drafting a cited answer under a 30-day policy. Before it sends the reply, the store publishes a 14-day limit that applies to this purchase. The draft now gives the wrong advice. If the store had only fixed a typo in its shipping guide, the answer could have stayed the same.

In this illustrative example, restarting on every edit might leave the customer waiting indefinitely. Sending the draft unchanged might leave them with an expired citation. **Which parts of the work can we reuse after checking the latest evidence, and does that get more people a correct, fully cited answer before their original deadline?**

PRIMA-ACT is a research implementation and benchmark for that question. It records edits, model calls, verification decisions and the exact bytes offered for publication. Skipping a second model call can save time. Checking whether it is safe to skip can consume those savings, and a verifier can still reject the answer.

## What happens to one question

The service accepts revisions in order and applies a contiguous sequence of them. A request starts from a snapshot of that sequence. It retrieves passages, pays to rerank some or all of them and packs evidence within a token budget. An isolated [model worker](tools/model_worker.py) generates a candidate. The [serving code](src/prima_act/benchmarks/serve.py) checks the proposed answer and citations against the evidence and serializes the approved result.

Just before publication, the strict controller checks the encoded bytes and samples the clock while updates are synchronized. The snapshot, applied revisions and latest locally accepted revision must agree. Arriving exactly at the deadline is too late. A stale attempt can retry with the remaining time and resources. Otherwise the service withholds the answer.

For the shipping edit, refreshed retrieval might still produce exactly the same reader input. The [independent reuse policy](docs/method-and-proof.md) checks reranking and generation dependencies separately. It can reuse an eligible generation even when it must redo the ranking. It checks the citations again and obtains fresh approval. The new return policy might instead require a different passage, a new answer and a new citation.

A separate [development certificate](docs/certificates.md) can justify keeping an older payload across accepted edits when the protected ranked prefix is unchanged under the specified scorer and policy. It records the old snapshot and the proof. A binding amendment could rank below that prefix. The authority control tests this failure and the guarded response. Retrieval invariance alone establishes neither governing authority nor correctness. Cross-edit releases are counted separately from global strict publication. Neither check covers an update the service has yet to receive or an edit after the sample.

## Where the checks live

[The source manifest](sources.json) traces four research components to their repositories, revisions, adaptations and file hashes.

| Component | Role in the experiment |
| --- | --- |
| [Release Fresh](native/vendor/fresh/live_controller.hpp) | Native C++ orders acceptance and release so an edit during encoding can invalidate the attempt. Python coordinates the workloads and [replays the records](src/prima_act/benchmarks/replay.py). |
| [Prefix Risk](src/prima_act/benchmarks/retrieval.py) | The adaptive arm uses [frozen decision rules](src/prima_act/prefix_replay.py) at 32 and 64 paid pairs to decide whether to rerank more. Fixed-depth controls expose the quality and cost tradeoff. |
| [Evidence diagnostics](src/prima_act/evidence.py) | Candidate selection and diagnostic checks help locate missing support. [Offline diagnosis](src/prima_act/diagnose.py) can inspect a failure without giving the live reader access to evaluation labels. |
| [Temporal Confirm](native/vendor/temporal/controller.cpp) | A native controller schedules checks and rechecks under a shared budget. Python supplies model-backed checks in serving. Simulated callbacks only test the control logic. |

Worker isolation lets the [watchdog](src/prima_act/benchmarks/campaign_watchdog.py) stop a stalled process tree. Immutable receipts and independently retained checkpoints let an auditor reconstruct completed work, interruptions and charges after a restart. Deterministic [paired schedules](src/prima_act/benchmarks/paired_design.py) give competing methods the same requests and edits. VMs A and B divide the workload. Each comparison stays together on its assigned host.

## What would count as a benefit?

| Question | Comparison and evidence |
| --- | --- |
| Can an obsolete answer escape? | Fixtures force edits and deadline races. One authenticated violation falsifies the strict rule in the tested scope. |
| Where does work go? | Exposed development histories, BEIR retrieval tests and edit bursts compare fixed and adaptive depth, restart, reuse and ablations. Measure lost support, reader calls, GPU time, stale or harmful releases and missed deadlines separately. |
| Can both hosts run and return auditable evidence? | Short VM qualification combines a tiny hardware and model probe with synthetic controls. A missing return prevents qualification. |
| Does reuse improve delivery? | On independently reviewed histories, compare independent reuse with optimized restart at fixed32 with lazy generation. Include coupled reuse, reader-only memoization, retrieval-only reuse and Full100 robustness checks. Independent scoring compares every scheduled offer, including later requests affected by queueing. |

Strict delivery requires a current, on-time publication independently judged correct and fully supported. Refusals and known misses score zero. Missing observations stay in the denominator with explicit bounds. Application credit has its own definition. We estimate paired differences and uncertainty by connected history, keeping repeats together. A cheaper reader with fewer successful deliveries is a tradeoff. An interval spanning loss and gain leaves the direction unresolved.

In the [December 2026 development results](docs/research-question-and-claims.md#historical-decision), historical B delivered 1 of 8 strict answers and C delivered 0 of 8. That small comparison failed its target. The [current estimation design](configs/final-engineering-claims-v1.json) has no superiority margin. Matched VM qualification and the full independent evaluation remain pending. Using this approach for support policies, operational runbooks or versioned manuals would require representative edit histories, reliable authority and ingestion data, and measured safety and latency under the intended load.

## Try the offline source check

From the checkout root with CPython 3.14 on PATH, run this without models or a GPU.

```text
python tools/check_sources.py
```

Expect `Verified 13 shipped files.` and exit 0. This checks the local source hashes. For execution, start with [Windows setup](docs/windows-collaborator.md) or the [launch checklist](docs/launch-checklist.md). Continue to [short VM qualification](docs/vm-qualification.md), [two-VM execution](docs/two-vm-campaign.md), [claims](docs/research-question-and-claims.md) and [reproduction](docs/final-benchmark-runbook.md).

The [research notes](docs/research-question-and-claims.md) credit Yuv Nahar, K Rajeev, Abhiram K and Prateek K Meher. See the [Apache 2.0 license](LICENSE) and [acquisition terms](docs/acquisition-runbook.md) for separately sourced materials.
