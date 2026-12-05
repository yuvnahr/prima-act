# Research question and claims

Draft of 5 December 2026. Manuscript author order is Yuv Nahar, K Rajeev, Abhiram K, Prateek K Meher. The [claim register](../configs/final-engineering-claims-v1.json) fixes the comparison rules for new observations. The revised question follows inspection of the earlier development results. Those observations retain their development designation permanently.

## Problem and working question

A question can take longer to answer than it takes the underlying documents to change. A service that releases an old answer risks citing outdated evidence. A service that restarts every time can spend its entire deadline repeating the same computation. We study which pieces of that computation remain usable after an update, how to check them against the current evidence and when the work saved changes what the user actually receives.

When source documents change while an answer is being prepared, which previously computed results can a system safely reuse after refreshing the evidence, and under what conditions does this save work or deliver more correct, fully cited answers before the original deadline?

Working title is **PRIMA-ACT — Verified Reuse and Timely Delivery of Cited Answers under Concurrent Document Updates**. Verification means checking dependencies, current public approval, immutable output bytes, the accepted frontier at the synchronized post-encoding sample and the original deadline. A measurement-led manuscript may use **When Does Reusing Computation Help Cited Question Answering under Concurrent Updates?**

## Historical decision

B07 originally asked whether C improved strict supported delivery relative to B, the historical Full100 baseline. Useful gain required a paired point difference of at least three percentage points and a two-sided 95% lower endpoint above zero, alongside eligibility and safety gates. Its hierarchical efficiency alternative required a one-sided yield lower endpoint above −0.01 and a reader CUDA ratio upper endpoint below 0.85. The earlier plans and all earlier failures retain their original identities and interpretation. Run 2's original B07 cohort had B at 1/8 and C at 0/8 for strict delivery. Run 1 is aggregate-only. The small matched diagnostic reported 3/3 strict deliveries in every arm and one observed reuse opportunity. The edit-active stress block had zero strict publications and zero reuse. [Original protocol](benchmarks.md) · [Run 1](development-v2-baseline.md) · [Run 2](development-v2-overnight-results.md) · [Mechanism evidence](mechanism-evidence.md)

## Analysis specification

For each prescheduled offer and arm, assign a one only if the exact owned answer was approved, globally current and timely at the final sample, and independently judged correct and fully supported. Assign zero to known misses, refusals and wrong or incompletely supported answers. Bound unknown truth and incomplete observations explicitly while keeping every scheduled offer in the denominator. On fully observed, equally weighted data, report the mean reuse minus restart difference. Report physical reader-time differences per offer and the ratio of total reader time when defined, plus separate harm and rejection rates. Report wins, losses, ties and downstream offers in each stream. Report any frozen mixture as a separate estimand. Group paired streams by connected history before estimating uncertainty and keep all repeats in the same unit.

The anchor is fixed32 with lazy generation and the shared public verifier. Its low pair cost makes a useful strict control, with a known quality loss on the bounded SciFact sample relative to Full100. Use Full100 as a robustness comparison. Compare independent stage reuse against optimized restart, coupled reuse, exact reader-only memoization and retrieval-only reuse under matched information, schedules and budgets. Retain any failed candidate under its registered identity. [BEIR development evidence](mechanism-evidence.md#prepared-and-timed-work)

| Claim | Evidence required | Decision wording |
| --- | --- | --- |
| `STRICT-RELEASE-v1` | Scoped assumptions, independent checks, adversarial witnesses and zero observed violations with denominators | State the supported invariant and the exercised bounds. One authenticated violation in scope falsifies the invariant as implemented. |
| `STRICT-REUSE-DELIVERY-v1` | Paired supported deliveries, time, work, harm, misses and uncertainty across all offers | Report estimates including unfavorable results. A forced overlap establishes an opportunity under the controlled conditions. |
| `STRICT-REUSE-INCREMENT-v1` | Equal-information controls and isolated ablations | Report the signed incremental difference and uncertainty. An imprecise tie is inconclusive. |
| `STRICT-REUSE-TRANSFER-v1` | Independently reviewed natural histories, matched offers and actual timing | Generalize only to the evidenced population. Reserve superiority for a later approved prospective decision with a justified margin. |

Report mixed outcomes by endpoint. Describe inconclusive results using their bounds and unresolved gates. Preserve negative effects and refusals in the paired exhibit. A gain of at least three points requires evidence at that lower bound. The new estimand has no superiority or equivalence margin. Conditional opportunity and natural prevalence are separate quantities.

## Terminology

| Term | Meaning |
| --- | --- |
| Global freshness | Applied snapshot equals the accepted frontier at the locked post-encoding sample before the original deadline. Upstream lag and later edits are outside that sample. |
| Global strict publication | The current approved owned bytes pass the global sample and are published on time. |
| Retrieval invariance | Optional cross-edit proof within the declared retrieval dependencies. Report cross-edit validated results separately. |
| Correct, fully supported delivery | A global strict publication independently judged correct, with sufficient citations for the governing time and authority. |
| Application success | The separately versioned end-to-end outcome for the application. |
| Native QA quality | The dataset's own evaluator and native denominator. |

Use separate tables for global strict publication, cross-edit validation, application success and native QA quality. Report governing authority and semantic correctness independently of operational freshness.
