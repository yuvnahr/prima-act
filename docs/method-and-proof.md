# Strict release and same-demand reuse

## System model

A stream orders accepted revisions and applies a contiguous prefix. `Stream.admit` installs that prefix and `Stream.turn` captures a snapshot for one demand. The demand keeps its original absolute deadline, FIFO retry position and shared `Counter` ledger. The opt-in policies use the canonical dense scorer, latest-only documents and the existing public diagnostic and strong finals. An independently judged correct answer also requires correct governing authority and sufficient citations. The operational checks cover the accepted frontier at the final sample.

| Time | Optimized restart | Legacy coupled reuse | Independent stage reuse | Separate retrieval-invariance mode |
| --- | --- | --- | --- | --- |
| Snapshot 0 | Rank, pack, generate, approve | Same | Same | Same |
| Edit accepted before sample | Reject stale bytes | Reject stale bytes | Reject stale bytes | Check whether the edit preserves the protected retrieval dependencies |
| Capture snapshot 1 | Pay for ranking and generation | Recover the reader only when retained ranking also qualifies | Check ranking dependencies, rerank on a miss, pack again and independently compare reader inputs | A covered edit can permit release under the separate proved cross-edit contract |
| Final sample | Freshly approve and require snapshot 1 before original deadline | Same | Same | Report cross-edit outcomes separately |

```mermaid
flowchart LR
    A[Rank, pack, read and verify at snapshot 0] --> B[Accept an edit before the final sample]
    B --> C[Strict restart reranks and reads at snapshot 1]
    B --> D[Coupled retry reranks when retrieval dependencies changed]
    B --> E[Independent retry can keep exact reader output after paid reranking]
    B --> F[Separate certificate checks retrieval invariance across the edit]
    D --> G[Fresh approval and strict sample at snapshot 1]
    E --> G
    C --> G
    F --> H[Separate validated outcome]
```

The forced separating fixture changes a record within fixed32's purchased prefix. Both attempts rerank 32 pairs. The edit leaves ranked evidence, packed identities, text and exact reader input unchanged. The default coupled policy makes a second physical reader call. `independent-v2` and `reader-only-v2` each avoid that call, repeat public verification and approve new bytes at the newer frontier. The policies tie in this fixture. A remote-source relevance shift, a new evidence version with the same text, a reduced output allowance and an incompletely stopped reply have independent refusal paths. [Fixture and controls](../tests/test_certificate.py)

A same-demand cache keyed by the global accepted version misses on every retry in this experiment. The retry requires a stale prior attempt and a new frontier. A key that includes that frontier therefore pays the same operations as optimized restart, represented by its existing arm. Exact dependency fingerprinting reuses the corresponding stage when its full admissibility inputs match. `reader-only-v2` checks that rule after fresh retrieval and packing, which isolates what the simple reader cache can recover. [Retry implementation](../src/prima_act/benchmarks/serve.py)

The `fixed32-ranked-context` control passes whole passages to the same reader in reranked order. It skips a passage when the exact serialized prompt would exceed the token cap and checks every retained citation against its original revision and offsets. The common approval and final-sample checks apply to its answers. The control gives a matched comparison with graph-based evidence selection and carries its own observed packing and reader charges. [Crossed design](../configs/final-estimation-template-v2.json)

## Transition

```text
Stream.admit()
capture current records, frontier and remaining budget
Serving.attempt():
    reconstruct canonical dense candidates
    if eligible predecessor and exact retrieval binding matches:
        replay ranking from its retained purchased logits
    else:
        charge and run current reranking
    rebuild current pack
    for each reader call allowed by the live generation policy:
        compare the current exact reader binding with its predecessor's call
        sample early admission and remaining resources
        use its completed proposal on a hit, or charge and call the worker
    parse against current evidence and run fresh diagnostics and strong finals
Stream.turn():
    encode and own the current approved bytes
    under the acceptance lock sample time and current accepted frontier
    publish if approved, sampled before deadline and snapshot equals accepted
    on a stale valid attempt, queue a bounded eligible retry with the same ledger
```

| Stage | Equality dependencies | Checked on every current attempt |
| --- | --- | --- |
| Reranking | Exact question, bound worker, arm, ranked record identities and bytes, scores and policy depth. PrefixRisk includes the entire dense pool. A tied support boundary refuses reuse. | Canonical ranking, paid positions, effective evidence and current packing. |
| Reader | Same demand and question, complete user prompt plus instructions, actual input token IDs, exact packed span records in order, position and repair context, output cap, pinned worker/runtime and model manifest, greedy generation and implicit all-ones attention mask. | Current candidate role and repair selection, prompt cap, original deadline and current early sample. The generation worker asserts the token IDs on paid calls. |
| Approval and release | Current bytes compared to fresh approval, current snapshot and original deadline. | Public diagnostics, strong finals, current citations, owned serialized bytes and the locked post-encoding sample. |

Each stage looks back only to the immediately preceding stale attempt of the same demand. A chain of reader hits refers to that attempt's retained proposal and digest, ultimately backed by a paid call. `reader-only-v2` pays for fresh retrieval. `retrieval-only-v2` pays for fresh generation. The legacy arm retains its coupled decision. A versioned arm requires early admission sampling and paid-dispatch journaling. Archive and as-of paths remain outside its admitted scope. Canonical validation excludes lexical retrieval and the relaxed certificate modes.

## Operational argument and limits

Assume deterministic canonical scoring of pinned vectors, verified worker and tokenizer files, authentic retained outputs, collision-resistant commitments, an immutable source revision map, a monotonic clock and serialized acceptance. By induction, `admit` consumes an ordered prefix and every snapshot names one prefix. Retained work from a stale attempt contributes a proposal or observed logits under the checked equality dependencies. It never supplies approval or owned wire bytes for the next attempt. The current public Verifier runs on current evidence and current IDs. The approval and snapshot captured before encoding are bound to the bytes checked at the synchronized sample. If an edit arrived before that sample, its sequence participates in the comparison. An edit after the sample belongs to the next frontier. Deadline equality rejects publication. The sample establishes the strict operational implication, while the score and governing-time judgments require independent truth.

At most eight attempts run per offer. Physical pair, reader, output and verifier charges are nonnegative and accumulate on the original ledger. A hit incurs current dense, binding, pack, validation and serialization costs. It adds no cached GPU time to physical totals. Reader equality compares a linear amount of metadata and token IDs after current packing. Retrieval equality visits at most 100 records. Cache reach is one prior eligible attempt per demand. The trace retains bounded per-attempt lineage for replay. An exhausted reader-call budget can admit an exact hit under the same output allowance. If the allowance shrinks, the binding changes and the usual paid admission or refusal applies.

The offline cell auditor reconstructs selected records, rendering, binding and charges from retained evidence, and checks generation and verification decisions and the strict frontier trace. Its offline proof uses retained actual input IDs as observations. Authenticating or regenerating those IDs requires the pinned tokenizer and worker. Model nondeterminism precludes universal equality to fresh generations. Churn can exhaust attempts or deadline. An amendment can change which source governs an answer while leaving retrieval invariant. A public, valid retrieval proof can therefore accompany semantic harm. [Authority regression and bounded transition tests](../tests/test_certificate.py) · [Historical certificate contract](certificates.md)
