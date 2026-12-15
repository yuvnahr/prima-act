# Crossed estimation registration and execution

For the [two-VM campaign](two-vm-campaign.md), the independent registrar performs the build and retains truth. Use the split wrappers for execution, stop handling, anchors and closure. The standalone checkpoint procedure below applies only outside the split.

Run these commands from the clean, tested Windows checkout. Set `$controller`, `$workerPython`, `$models` and `$library` to the absolute paths from the collaborator setup receipt. Set `$profileOut`, `$draftPublic`, `$design`, `$privateTruth` and `$registrationOut` to new or independently prepared private paths. The worker profile command initializes the worker on the selected device and returns its actual runtime. A study plan starts independently of a model or a truth file.

```powershell
$env:PYTHONPATH = (Resolve-Path src).Path
& $controller -m prima_act.benchmarks.paired_registration profile --worker-python $workerPython --models $models --library $library --device cuda --out $profileOut
& $controller -m prima_act.benchmarks.paired_registration build --design $design --public-draft $draftPublic --truth $privateTruth --profile (Join-Path $profileOut 'profile.json') --out $registrationOut
& $controller -m prima_act.benchmarks paired-study --plan-only --public (Join-Path $registrationOut 'public.json') --registration (Join-Path $registrationOut 'registration.json')
```

The builder writes `public.json`, `registration.json`, `approval-request.json` and `summary.md`. After the independent custodian prepares the exposure frame for that public digest, attach its hashes to the exact request. The command verifies the frame and journal against the frozen schedule and leaves the request pending. Give the bound request to the independent approver, who supplies the separate attestation and trusted digest.

```powershell
& $controller -m prima_act.benchmarks.paired_registration bind-exposure `
    --public (Join-Path $registrationOut 'public.json') --registration (Join-Path $registrationOut 'registration.json') `
    --request (Join-Path $registrationOut 'approval-request.json') --exposure-registry $exposureRegistry `
    --development-use-journal $developmentJournal --out (Join-Path $registrationOut 'approval-request-bound.json')
```

## Design input

Use `configs/final-estimation-template-v2.json` for the scientific design defaults. The design JSON passed to `build` also requires these values, chosen before the measurement.

| Key | Required value |
| --- | --- |
| `id` | Study identifier matching the approval plan |
| `independent_groups` | Count of connected histories after review and linkage |
| `caps` | Nonnegative integer resource caps matching `serve.LIMITS`, with `certificate_pairs` |
| `reader_output_cap`, `min_alternate_reader_ns` | Positive output token cap and a nonnegative alternate-reader time floor |
| `reference_offers_per_second` | Positive target-host reference rate for this frozen design |
| `repeat_count` | Positive integer count of registered repeats |
| `block_factors` | Object mapping every public block ID to `deadline_multiple`, `load_multiple` and zero-based `repeat` |
| `mixture` | Positive weights keyed by every public stratum, summing to one |
| `execution` | Positive integer `wall_seconds` and `minimum_output_free_bytes` |

The public draft has schema 2, `purpose` equal to `paired-strict-estimation`, a `schedule` of `open-loop`, `natural` or `scaled-natural`, the common `initial` sources and ordered `blocks`. Each block supplies an opaque 64-character lowercase hexadecimal `id`, `source_families`, `window_ns`, `demands` and `events`. Offers supply `id`, `group`, `question`, `arrival`, `deadline` and `stratum`. Edits supply `id`, `arrival` and `record`. Times are integer nanoseconds. Offer and edit order follows ascending time, then opaque ID for ties. Generate opaque IDs in the private custody workflow and preserve the mapping for repeat uses. Author source bytes and timing from eligible inputs. Use the runbook's separate schema-1 truth format for adjudicated snapshots.

For open-loop block offer number `i` starting at zero, compute arrival by rounding `i × 1,000,000,000 / (load × reference rate)` to the nearest nanosecond with ties to even. Add the rounded product of the reference deadline and deadline multiple to each arrival. The validator uses exact rational arithmetic for both operations. Every repeat has an equal count of blocks for each load and deadline combination. Every registered stratum must occur at each combination. Natural schedules retain their observed arrival times and declare one reference load of `1`. They use the registered deadline rules and retain their explicitly identified observation windows. The builder shuffles the nine policies once with `seed`, then rotates the order one position for each successive block. The schedule and its arm order are committed by the public digest. The validator requires all 13 oriented contrasts, the separate interaction, matching mixture and counts, and an execution window that includes all registered arm observation windows plus positive overhead.

## Reviewed exposure frame

The independent custodian supplies `--exposure-registry` and `--development-use-journal`. The registry is schema 1 with `kind` equal to `paired-exposure-frame`. It contains `study`, the canonical `public_sha256`, `journal_sha256`, the reviewed `journal_bindings`, five sister-project `history` links, `source_lineages`, `members` and `offers`. A history link supplies a local relative `path` and `sha256`. Each history file lists its `source`, `schema`, `custodian_verified_complete`, `coverage_reference`, canonical `terms` and `member_ids`. The custodian verifies the coverage reference against the original records, including for histories with zero observed uses.

The member table uses opaque canonical member IDs and supplies `partition` and `terms`. Partitions are `development`, `calibration`, `paired-final` and `excluded`. Terms are lowercase SHA-256 identities prefixed with `family:`, `source:` or `question:`. A question term hashes the normalized public question. The reviewed source catalog maps every visible and edited source ID to its canonical lineage. The reviewer records initial supporting source lineage and aliases in the member terms and binds every scheduled offer to its member through `offers`. Repeated offers can refer to the same member. The reviewed `journal_bindings` maps each observed journal ID to its canonical frame members, with a reviewed empty mapping for a disjoint entry. The validator rejects exposed families, split families, partially included families and stale journals. Independent custody, historical completeness and governing-source adjudication require genuine reviewer evidence.

## Execution checkpoint custody

Place `--execution-anchor` in an independently retained location outside the mutable run. Initialize once after the exact study is authorized. Have the custodian retain the head digest after initialization, reservation, interruption, completion and scoring closure. Obtain the latest trusted head through that independent custody channel for each `--execution-anchor-sha256` use. A directory copy controlled by the measurement operator alone provides a local rehearsal. It cannot establish independent rollback protection.

Verify execution before finalization. A committed session binds its reservation, program result, process cleanup, measured wall, attempted block and offer roster and artifact inventory. Recovery after parent loss charges the complete abandoned reservation and retains uncommitted evidence before rerunning unfinished blocks. Verify a restored copy with the original independently retained anchor and current head. Keep the private run, the ordered anchor history, the authorized input bytes and trusted digests. During an active session, create `stop.request` at the run root to request stop. Remove that request after retaining the interrupted receipt and before an authorized resume. Scoring records a terminal closure in the anchor and the resulting report contains the new head digest. Use that head for subsequent verification and repeat scoring. Historical unanchored traces remain available through content-only scoring with a partial provenance verdict.
