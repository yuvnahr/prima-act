# PRIMA-ACT fixture

## Windows verification

Run B00 and B01 against a committed revision and save the baseline, native test transcript, offline CLI reports and independent scores together.

```powershell
py -3.14 tools/verify_fixture.py --out runs/fixture-verification
```

Use `--wheelhouse` to install the locked dependencies offline. The verifier requires MinGW-w64 `g++` and Git on PATH and builds both revisions in fresh export directories. `commands.json` indexes the command logs and exit codes. `receipt.json` is written only after both fixture bundles are byte-identical to the pinned baseline and the independently joined per-demand scores agree.

From the checkout root, use CPython 3.14.x and a C++17 compiler on PATH. Verification used CPython 3.14.8, MinGW-w64 GCC 15.2.0, CMake 4.5.1 and Ninja 1.13.2. Pick fresh output directories for reruns.

```powershell
py -3.14 -m venv .venv
$py = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $py -VV
& $py -m pip install -r requirements-dev.txt
& $py -m pip install --no-build-isolation -e '.[test]'
& $py -m pip check
$env:Path = "$PWD\.venv\Scripts;$env:Path"
cmake -S native -B build/goal -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=g++ "-DPython3_EXECUTABLE=$py"
cmake --build build/goal
ctest --test-dir build/goal -V --output-on-failure
$env:PRIMA_NATIVE_LIBRARY = (Resolve-Path .\build\goal\libprima_act_native.dll).Path
& $py -m pytest -q tests
& $py -m prima_act run --config configs/smoke.json --out runs/goal-current/smoke
& $py -m prima_act run --config configs/probe68.json --out runs/goal-current/probe68
$env:PRIMA_NATIVE_LIBRARY = "$PWD\runs\missing-native.dll"
foreach ($name in 'smoke', 'probe68') {
    $bundle = "runs/goal-current/$name"
    $gold = if ($name -eq 'smoke') { 'configs/expected.json' } else { 'configs/expected-probe68.json' }
    & $py -m prima_act audit --run $bundle
    & $py -m prima_act diagnose --run $bundle --annotations $gold
    & $py -m prima_act summary --run $bundle --annotations $gold
}
& $py tools/check_sources.py
```

For a Release build at the default path, the editable installation searches `build/Release` and `build`. You can also pass `--library` to `run`. MSVC builds name the DLL `prima_act_native.dll`. To check the four source clones, set `PRIMA_SOURCE_ROOT` to their common parent and run `& $py tools/check_sources.py --upstream`. With no environment override, the tool uses the ignored local `.env` setting or the parent of this checkout.

The pre-repair schema-2 baseline is `396bb0c2f3d21ed4c0dc5507248133824fa07f9c`. The archived schema-1 smoke was generated at `99228244a3d788e8ef0d431f585a4997b9dc6056`. Build each baseline from a separate Git archive and run its own CLI with its original fixture files. Use this checkout's evaluation commands on the saved schema-1 smoke.

```powershell
$legacy = 'runs/followup-baseline'  # Path to an archived schema-1 smoke bundle
& $py -m prima_act audit --run $legacy
& $py -m prima_act diagnose --run $legacy --annotations configs/expected-legacy.json
& $py -m prima_act summary --run $legacy --annotations configs/expected-legacy.json
```

To reproduce the clean-export verification, export the intended staged tree with `git write-tree` or use the committed tree. Capture the wheelhouse and archived bundle paths before changing directories.

```powershell
$wheelhouse = (Resolve-Path runs/followup-wheelhouse).Path
$schema1 = (Resolve-Path runs/followup-baseline).Path
$tree = git write-tree
$fresh = Join-Path $env:TEMP "prima-act-$([guid]::NewGuid().ToString('N'))"
New-Item -ItemType Directory -Path $fresh | Out-Null
git archive --format=zip "--output=$fresh\source.zip" $tree
Expand-Archive -LiteralPath "$fresh\source.zip" -DestinationPath "$fresh\source"
Set-Location "$fresh\source"
Remove-Item Env:PYTHONPATH, Env:PRIMA_NATIVE_LIBRARY -ErrorAction SilentlyContinue
$env:PRIMA_SOURCE_ROOT = "$fresh\upstream-absent"
py -3.14 -m venv .venv
$py = (Resolve-Path .venv/Scripts/python.exe).Path
& $py -m pip install --no-index --find-links $wheelhouse -r requirements-dev.txt
& $py -m pip wheel --no-index --no-build-isolation --no-deps --wheel-dir wheels .
& $py -m pip install --no-index --no-deps (Get-ChildItem wheels/prima_act-*.whl).FullName
& $py -m pip check
```

Build, test and run both fixtures with the first command block, starting at the PATH assignment. Set `$legacy = $schema1` for the archived smoke commands. The clean export uses a regular wheel install. Populate a wheelhouse ahead of time with `& $py -m pip download -r requirements-dev.txt -d <wheelhouse>`.

## Run and audit contracts

- Input schema 1 uses fixture `versioned-join-v1` and declares records, demands, event hooks, caps, optional scorer logits and optional `tail_text`. Logits use canonical decimal string keys `"1"` to `"100"` and finite JSON numbers. `tail_text` overrides public text for IDs 65–100. Unknown config fields are errors. When supplied, `events` must be an array. An empty array schedules no edits. An edit without `encoding` is offered at tick 0. For an encoding-triggered edit, the `encoding` object has exactly `request` (a demand ID in the scenario) and integer `attempt` (1–8). A hook stays dormant if that attempt never reaches encoding. The online request uses versioned records. The offline annotation file supplies answer labels and required spans.
- The scheduler applies admitted events in sequence and captures the applied frontier. Admission costs one simulated tick, queries cost two, encoding costs two, and a failed query idles one extra tick after the check. Strict certification requires the post-encoding sample to precede the original deadline and match the captured frontier. Stale approvals retry up to eight total attempts using the original deadline and remaining resources. Audit reconstructs round-robin dispatch, ordered event offers and admission, and expiries even when a demand never queries.
- Each charged scorer pair is physical. `prefix` remains the default with the frozen stage policy. `full100` buys contiguous batches of up to 32; with a 68-pair cap it exits incomplete at 64. `probe68` buys the first 64 dense candidates and four distinct BM25 selections from positions 64–99. It uses corpus document frequencies, casefolded word counts, unique query terms and the upstream fixed document-length normalization (150). Lexical ties use dense position. The scored set ranks by decreasing logit, then increasing corpus ID. Any batch that cannot be funded is skipped in full and already paid pairs stay spent.
- The evidence packer counts each complete prompt, including JSON record serialization and the tokenizer EOS, against the prompt cap. Each completed retrieval records a measured base count, cap and one of `base_prompt_overflow`, `no_support_fits`, or `selected_unverified`. Overflow ends the attempt without candidate or confirmation records. An affordable empty pack is a candidate with its measured cost. Offline reports distinguish missing required spans in the captured pool from complete support that exceeds the packing budget.
- Confirmation charges include setup once per invocation, admitted proposal requests and replacements, and every diagnostic or strong-final suite request and response. Wire cost counts serialized UTF-8 bytes and work is `2 × applications + verifier calls + primitives`. Each verifier suite is one call and each test is one primitive. Reserved headroom controls admission. Only actual bytes are charged. Each record carries verifier observations and every paid proposal's parent, candidate and observation index. Audit recalculates the operation sequence and costs from canonical inputs and verifies the reported observations. The shipped v1 `prima_confirm` C entry point remains available. Python runs require the new DLL exporting `prima_confirm_trace`.
- Run schema 2 seals its input, scenario records, terminal records and exact approved answer files with a manifest written last. `audit` verifies those checksums plus reconstruction of scheduling, confirmation, candidate atoms, fixture graph, utility scores and paid-ID ranking. For the default PrefixRisk policy it computes family 0 (BOOST) risk at completed depths 32 and 64, using the fixture's dense inputs and only the logits paid at that depth. It verifies the stop at probability ≤ 0.30, the attempted target and exact physical batches when budget runs out. A paid depth of 100 terminates immediately. Full100 selects the upstream threshold −1, and Probe68 follows its lexical policy. Offline checks use the pinned tokenizer and two-stage BOOST export and run with the native library absent.
- Schema, hook and logit-key validation runs before creating the output directory. Checks on applied revisions and feature arithmetic happen during execution. An execution failure can leave partial files, which `audit` rejects as unsealed when the manifest is absent.
- Both bundle schemas require the sealed cost units and integer ledger counters, IDs, times and frontiers. Schema 1 uses the `legacy_fixture_replay` audit result. Its scheduler, ranked pairs, evidence inputs, observations, reconstructed ledger and publication checks still run. The original format lacks explicit packing dispositions and native proposal application events. Application charges are inferred from the original deterministic search. Old synthetic empty candidates on base overflow remain a legacy representation. The diagnostics output shows the schema and reports `packing: null` for legacy attempts.
- The direct Python adapter accepts nonnegative C `int` pair caps and corpus IDs, unsigned 64-bit confirmation caps and proposal targets within the diagnostic suite. The fixture clock accepts integer times from 0 to 1,000,000 inclusive. Out-of-range values raise an error before narrowing. A zero cap is valid. Verifiers return integer 0 (Pass), 1 (Fail) or 2 (Blocked). An exception or any other status aborts the adapter call.

## Offline annotations and reports

Annotation schema 2 indexes each label by scenario, request and frontier. The smoke file declares frozen gold for the offered workload.

```json
{
  "schema": 2,
  "scope": "offered_workload",
  "labels": [
    {
      "scenario": "stable", "request": "stable", "frontier": 0, "answer": "P1",
      "required": [
        {"source_id": "1", "version": "1", "start": 0, "end": 24},
        {"source_id": "3", "version": "1", "start": 0, "end": 23}
      ]
    }
  ]
}
```

Supply one label for every distinct captured triple, including incomplete retrievals. Attempts with the same triple share a label. Label order is immaterial. Duplicate labels and missing captured labels fail evaluation. Omit `scope` for exact-match mode, which also rejects every unmatched label.

With `scope: "offered_workload"`, one frozen file can cover states visited across deadlines, budgets and retries. Every declared triple must name an offered scenario and demand and use a frontier no larger than that scenario's edit count. Captured labels are validated against the actual captured records. For an unvisited frontier 0 the initial records are known. At an unvisited positive frontier, validation checks that each required revision is defined unambiguously among the seed records and advancing edits for that scenario. It checks atom boundaries and one version per source. The event count and declared revisions cannot establish which edits would jointly be visible at that frontier or whether that request could capture it. `summary` reports the number of unmatched frozen labels in `unvisited_labels`. `diagnose` continues to report observed attempts. A request that expires before any attempt has an explicit unsuccessful terminal row and no attempt, expected answer or publication.

The fully cited fixture requires at least one evidence span per label. A required span uses string source IDs and revisions and half-open Unicode codepoint offsets into the named revision. Each span must match one complete fixture atom. Partial spans, cross-atom ranges, overlaps and duplicates are invalid. Unknown revisions and bounds violations are annotation errors even if the record is absent from retrieval. A valid source atom absent from retrieval counts as candidate omission. Coordinate counts deduplicate by source, revision and codepoint.

Legacy annotation schema 1 uses `{"schema":1,"frontiers":{"0":{"answer":"P1","required":[...]}}}`. It works when every observed use of a frontier has the same question and ordered applied edits. A collision across questions or histories fails with both identities. Unused legacy frontier entries are allowed so the original truth file works for single-truth subsets. Annotation schema and bundle schema are independent.

`diagnose` still returns an array, with `report_schema: 2`, `annotation_schema` and `run_schema` on each row. Rows identify the scenario, request, frontier and attempt. `required_spans` (also `required_atoms` under the whole-atom contract) and `required_coordinates` describe the full gold. `pool_required_spans` and `pool_required_coordinates` describe what retrieval provided. Every completeness flag, optimal tie and witness uses the full counts. Candidate omission, an insufficient token budget, a graph restriction and the incumbent missing a feasible support set have distinct failure codes. Exact subset enumeration keeps its original prompt-cost and utility contract.

`summary` reports `summary_schema: 1` and one row per offered demand. A success requires an audited publication with a fresh frontier, a certification tick strictly before the original deadline, a matching gold answer and coverage of all required versioned coordinates by the published citations. The evaluator reads the exact sealed answer file. Packed context only contributes to the attempt diagnostics. A wrong publication remains in the bundle and appears with its actual answer and failure reason in the summary. Rows include terminal reasons, attempted frontier, simulated ticks and cost counters.

The summary includes publication coverage, unsafe publication rates over both offered and published demands, failure counts, deadlines missed at certification, citation precision against the registered required coordinates and resource totals. Per-success costs and the unsafe rate per publication are null when their denominators are zero. Fixture ticks have no conversion to wall-clock seconds.

## Fixture outcomes

The baseline and new smoke each have eight demands, three publications and five misses. Stable P1 publishes at tick 4 and the consecutive Full100 P1 at tick 8. In the race P1 is stale at tick 4 and P3 publishes at tick 9. Across both race attempts the run spends 64 pairs, 20 work units, 2 applications, 6 verifier calls, 10 primitives and 9,586 bytes. Publication at the exact deadline of tick 4 is denied. The three smoke answer files are byte-identical across schemas.

The smoke question's empty prompt costs 53 tokens. The packing regression covers these caps.

| Cap | Packing status | Pairs | Verifier work | Outcome |
| --- | --- | ---: | ---: | --- |
| 0 | `base_prompt_overflow` | 32 | 0 | Miss, zero published bytes |
| 52 | `base_prompt_overflow` | 32 | 0 | Miss, zero published bytes |
| 53 | `no_support_fits` | 32 | 2 | Empty incumbent, proposal exhaustion |
| 275 | `selected_unverified` | 32 | 10 | P1 after repair |

The comparator fixture has five demands, one publication and four misses. The exact-budget Probe68 selects tail IDs `[88, 90, 79, 73]`, scores them after IDs 1–64, and publishes P1. Its top ten are `[2, 1, 3, 88, 90, 79, 73, 4, 9, 14]`. The 67- and 31-pair caps buy 64 and 0 pairs respectively. Full100 at 68 pairs buys 64 contiguous pairs. At 100 it scores all candidates and ranks ID 65 first, which displaces a required support record from the fixture's top-three evidence pool.

| Fixture and truth | Successes | Offered | Fraction | Published | Successful requests |
| --- | ---: | ---: | ---: | ---: | --- |
| Smoke | 3 | 8 | 0.375 | 3 | `stable`, `comparator`, `retry` |
| Probe68 comparator | 1 | 5 | 0.2 | 1 | `probe-exact` |
| Archived schema-1 smoke | 3 | 8 | 0.375 | 3 | `stable`, `comparator`, `retry` |
| Smoke with only `stable` gold changed to P2 | 2 | 8 | 0.25 | 3 | `comparator`, `retry` |

The reviewed baseline treated the omission as one required span and 24 coordinates and marked greedy and both support witnesses complete. The corrected report shows two required spans and 47 coordinates, one pooled span and 24 coordinates, and no complete witness. Packing has both spans and all 47 coordinates in its pool. Its budget cannot fit complete support. Stable's repaired candidate covers both spans.

Both schema-2 manifests and all three smoke publications matched the fresh reviewed baseline byte for byte. CTest passed 2/2 and pytest passed 51/51. The fresh reviewed baseline passed 1/1 and 27/27, respectively. The baseline gave P4 the P3 label at frontier 1 and accepted both forced stage traces. The new tests exercise these cases, demand order and label order, strict deadline equality, zero-attempt expiry, and published citations covering less gold than the packed prompt.

The upstream 68-pair study reported a lower aggregate Recall@10 interval endpoint of −0.012891 against a −0.01 tolerance, missing its overall quality gate. This integration establishes fixture parity. Effectiveness in PRIMA-ACT would require a real scorer and verifier, calibrated budgets, a fixed corpus and holdout, measured production costs and independent statistics.

## Provenance and reference checks

`sources.json` records raw Git blob SHA-256 and Git object IDs independently of the destination bytes. Known historical PrefixRisk CRLF receipts are preserved and labeled separately. The offline verifier checks all 13 shipped files. The full mode verifies 35 pins reachable from fetched origin refs and two exact historical references present only in the local Release Fresh branch. It reports any unavailable historical pins for which it verified the pinned reachable variants. The tokenizer and template require exact bytes.

The added asset projects only `BOOST` from the pinned `PrefixRisk/improvement/fresh/reference_models.json`, preserving binary64 round trips. The upstream exporter orders the families BOOST, LOGISTIC, RETRIEVAL and the stages 32, 64. The CTest parity harness compares both biases and every split, leaf value and child index in the projection directly with family 0 of the compiled serving header. It also checks the 13 feature positions, probabilities, inclusive split and stopping comparisons, and the final 96-to-100 four-pair batch. It uses the standard library and requires neither estimator packages nor calibration data.

The stock dense vector bounds depth-32 risk above by 0.158134 even if each tree independently takes its best logit-dependent branch. Stock default runs therefore exercise the depth-32 stop. A flat dense development vector with 11 zero logits followed by −8 yields risks of about 0.312213 and 0.021363 and stops at 64 under 0.30. At the lower test threshold 0.02 it continues at 64. Nine policy vectors cover zero paid pairs, a budget denial after 32, denials after 64 and 96, and a full 100-pair result. The forced early-stop regression substitutes that development dense vector in both serving and auditing. The unnecessary-continuation regression uses the stock vector. Both forced traces match the corresponding publication bytes and have consistent checksums, rank and ledger.

```powershell
$env:PRIMA_SOURCE_ROOT = 'C:\'
& $py tools/check_sources.py --upstream
$upstream = 'C:\PRIMA_pre-print_algos_2\PrefixRisk'
g++ -std=c++17 -O2 -static "-I$upstream" native/prefix_parity.cpp -o build/goal/upstream-prefix-parity.exe
& $py tests/prefix_parity.py build/goal/upstream-prefix-parity.exe
```

| Component | Reachable revision and digest basis | Direct parity |
| --- | --- | --- |
| Release Fresh | `232917e88f2fcd6438cb03ce9a7c008e518336b8`, eight raw Git blobs | Stable, retry and equality checks matched sampled frontiers and ticks. Served bytes matched exactly. |
| PrefixRisk | `f12f526da1b66a9a024f4fdc0b9dd05be12ae47f`, raw Git blobs with four historical LF-to-CRLF receipts | Staged suffixes and top ten matched at 32, 100, budget-incomplete 64 and zero pairs. Probe68 paid IDs, tail order, ranks and counts matched at caps 68, 67 and 31. |
| Exact Diagnostics | `ac6a3b96db25fbfaab098d625f0f5f1e2c22256a`, nine raw Git blobs identical to the historical local pin | Exhaustive subset rows, greedy selection and omission/packing results matched. Plain and Unicode/escaped renderer vectors matched exact UTF-8 bytes and 53/97 token IDs including EOS. |
| TemporalConfirm | `ce80ef73a657c66ed4d9030b97b26656c6ab57a6`, six raw Git blobs | The v2 bridge matched candidate, verifier observations, exit flags and all five charge fields for ordinary, recheck, edited, work-denied and exhausted-search cases. |

The two Release Fresh reference-only files at `aa716032ad765ef0c912d77c25f2304ee1b1027e` match the original receipts. The reachable `live_bench.cpp` predates the explicit Atomic plain baseline, Windows process memory cap and measured work counters. The reachable `release_engine.cpp` predates the compile-time pair-support and adjacency-traversal ablation. Those changes matter to the historical benchmark-arm and measurement comparison. The original integration parity probe used only the pinned live scheduler header, so neither reference-only file entered that comparison or the integrated build.

The FLAN-T5-small tokenizer is Google's Apache-2.0 asset from revision `0fc9ddf78a1e988dac52e2dac162b0ede4fd74ab`. The package includes the exact tokenizer and template pin. [Pinned model repository](https://huggingface.co/google/flan-t5-small/tree/0fc9ddf78a1e988dac52e2dac162b0ede4fd74ab)
