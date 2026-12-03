# PRIMA-ACT development v2 diagnostic design

This design was recorded before running candidate inference. The comparator is
`93a91beaf0a7254c9dd39c04b2ea0fea6d0f90ba`, tree
`3d2fd994d91564a8e53cb6faeadb6d3cfee4bc74`. The two local edits in
`components.py` and `musique.py` are outside the comparison.

Use the pinned WikiFactDiff release `bb17ffbff7b2d28e4cd12e251af3db50d7fa18ea`
and archived development manifest SHA-256
`73beb595d0cb51c2887781d15cdb28233756d0c161f12af7d67b72c8033206b4`.
Only development inputs are eligible. The comparison archive was used by
the earlier certificate study, so its examples count as exposed. Keep the
diagnostic partition out of these comparisons. Use its first two independent
lineages for a separate confirmation only if the ceiling permits.

Use CPython 3.14.8 with a CPython 3.10.11 GTX 1650 CUDA worker. Pin the
device model manifest to SHA-256
`25832c9c7b4840ce21616c48e00d212e4669a5168c086ce67f3f0736ed1b8c67`.
Retain the worker implementation and runtime fingerprints. Use canonical
float32 singleton embeddings, the fixed64 path, the existing prompt and
output cap of 48 tokens per call, and the existing per-demand LIMITS.
Use the same software and hardware for each comparison.

## Bounded runs

- Pilot the first three distinct baseline lineages in manifest order
  (`Q3820791/P1082`, `Q4009458/P1082`, `Q46784/P1082`). Run a warm
  callback separately from comparison outcomes. Retain all pilot failures.
  The fixed-deadline comparison uses a preregistered 120 seconds regardless
  of pilot outcome. Report pilot-derived capacity separately when available.
- Stable ordinary blocks use `Q81143/P1082` and `Q661198/P1082` in
  manifest order with seeds 17 and 18, one open-loop offer per arm and block
  with no scheduled edit. Use the regenerated comparison corpus of 128
  visible records. Prime the same model callbacks and reset cell caches for
  every arm. Run eager, one-only, lazy generic and lazy targeted in that order
  in block 17 and in reverse order in block 18. Keep all eight planned offers
  in the denominator.
- Controlled stale/retry blocks use those two questions, starting with the
  same 128 records and limits. On the first approved encoding, accept an
  unrelated housekeeping insertion in block 17 and the question's public
  replacement in block 18. Admit those edits through the normal sequencer.
  Compare paid strict restart and strict verified reuse in opposite orders
  across blocks. Use 240 seconds per offer to permit the two attempts.
  Record any absent approvals as failures or unavailable interventions.
  Tail/tie, authority and repeated-edit comparisons use labeled fixtures
  when paid coverage does not fit the ceiling.
- Compare the real cold and warm setup of canonical embeddings on the same
  corpus. Re-encode a fixed reversed subset of up to eight records in the
  diagnostic partition to validate shape/order independence. This is setup
  work. Attribute it separately from demand-service costs.
- Direct model experiments have a combined wall ceiling of 2,400 seconds
  including worker startup and offline checks performed within their jobs.
  Reserve up to 300 seconds for pilot and cache checks, 900 for stable
  blocks, 960 for controlled retry, and 240 for one distinct confirmation or
  bounded adaptive diagnostic. Preserve all planned denominators when a
  group expires or lacks evidence. The separate launcher integration smoke
  has an explicit ceiling of 600 seconds. No publication groups are used.

## Endpoints

Report strict yield, validated yield and accepted-history application yield
over all offers. A deadline tie is a miss. Preserve outcomes under the
legacy evaluator as a separate comparison. Report paired wins, losses and
ties, bounds over missing offers, and intervals only where block replication
supports them. Separate cold setup, warm service, scheduled vs accepted vs
overlapping edits, and forced vs ordinary timing.

Count actual reader CUDA stream nanoseconds over all calls and attempts,
reader calls, output tokens, reranker pairs, verifier work, reuse and
validation costs, queue and terminal latency, deadline misses and harmful
releases. Retain failures and avoid extrapolating a small qualitative result
to the original registered three-point yield or efficiency endpoints.
