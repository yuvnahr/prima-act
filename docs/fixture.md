# PRIMA-ACT fixture

## Windows verification

From the checkout root, use CPython 3.14.x and a C++17 compiler on PATH. The commands use MinGW-w64 GCC and the pinned CMake and Ninja wheels. Pick fresh output directories for reruns.

```powershell
py -3.14 -m venv .venv
$py = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $py -VV
& $py -m pip install -r requirements-dev.txt -e '.[test]'
& $py -m pip check
$env:Path = "$PWD\.venv\Scripts;$env:Path"
cmake -S native -B build/followup -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=g++ "-DPython3_EXECUTABLE=$py"
cmake --build build/followup --config Release
ctest --test-dir build/followup -C Release --output-on-failure
$env:PRIMA_NATIVE_LIBRARY = (Resolve-Path .\build\followup\libprima_act_native.dll).Path
& $py -m pytest -q
& $py -m prima_act run --config configs/smoke.json --out runs/followup-smoke
& $py -m prima_act run --config configs/probe68.json --out runs/followup-comparator
$env:PRIMA_NATIVE_LIBRARY = "$PWD\runs\missing-native.dll"
foreach ($name in 'smoke', 'comparator') {
    & $py -m prima_act audit --run "runs/followup-$name"
    & $py -m prima_act diagnose --run "runs/followup-$name" --annotations configs/expected.json
}
& $py tools/check_sources.py
```

For a Release build at the default path, the editable installation searches `build/Release` and `build`. You can also pass `--library` to `run`. MSVC builds name the DLL `prima_act_native.dll`. To check the four source clones, set `PRIMA_SOURCE_ROOT` to their common parent and run `& $py tools/check_sources.py --upstream`. With no environment override, the tool uses the ignored local `.env` setting or the parent of this checkout.

The legacy baseline is generated from commit `99228244a3d788e8ef0d431f585a4997b9dc6056` using the same build and smoke commands in a separate directory. To inspect a saved baseline with this version, run the same offline commands with its bundle path. A clean export uses the same Windows commands plus the offline provenance check. An offline install can use a wheelhouse downloaded with `& $py -m pip download -r requirements-dev.txt -d <wheelhouse>` and the install flags `--no-index --find-links <wheelhouse>`.

## Run and audit contracts

- Input schema 1 uses fixture `versioned-join-v1` and declares records, demands, event hooks, caps, optional scorer logits and optional `tail_text`. The latter overrides public text for IDs 65–100. The online request uses versioned records, with no answer labels or required spans. The diagnostics command supplies those separately.
- The scheduler applies admitted events in sequence and captures the applied frontier. Admission costs one simulated tick, queries cost two, encoding costs two, and a failed query idles one extra tick after the check. Strict certification requires the post-encoding sample to precede the original deadline and match the captured frontier. Stale approvals retry up to eight total attempts using the original deadline and remaining resources. Audit reconstructs round-robin dispatch, ordered event offers and admission, and expiries even when a demand never queries.
- Each charged scorer pair is physical. `prefix` remains the default with the frozen stage policy. `full100` buys contiguous batches of up to 32; with a 68-pair cap it exits incomplete at 64. `probe68` buys the first 64 dense candidates and four distinct BM25 selections from positions 64–99. It uses corpus document frequencies, casefolded word counts, unique query terms and the upstream fixed document-length normalization (150). Lexical ties use dense position. The scored set ranks by decreasing logit, then increasing corpus ID. Any batch that cannot be funded is skipped in full and already paid pairs stay spent.
- The evidence packer counts each complete prompt, including JSON record serialization and the tokenizer EOS, against the prompt cap. Each completed retrieval records a measured base count, cap and one of `base_prompt_overflow`, `no_support_fits`, or `selected_unverified`. Overflow ends the attempt without candidate or confirmation records. An affordable empty pack is a candidate with its measured cost. Offline reports distinguish missing required spans in the captured pool from complete support that exceeds the packing budget.
- Confirmation charges include setup once per invocation, admitted proposal requests and replacements, and every diagnostic or strong-final suite request and response. Wire cost counts serialized UTF-8 bytes and work is `2 × applications + verifier calls + primitives`. Each verifier suite is one call and each test is one primitive. Reserved headroom controls admission. Only actual bytes are charged. Each record carries verifier observations and every paid proposal's parent, candidate and observation index. Audit recalculates the operation sequence and costs from canonical inputs and verifies the reported observations. The shipped v1 `prima_confirm` C entry point remains available. Python runs require the new DLL exporting `prima_confirm_trace`.
- Run schema 2 seals its input, scenario records, terminal records and exact approved answer files with a manifest written last. `audit` verifies those checksums plus reconstruction of scheduling, confirmation, candidate atoms, fixture graph, utility scores and paid-ID ranking. The default frozen classifier runs only in the live scorer path; audit checks its trace and declared stage boundaries. Offline checks need the pinned tokenizer and can run with the native library absent.
- Schema 1 uses the `legacy_fixture_replay` audit result. Its scheduler, ranked pairs, evidence inputs, observations, reconstructed ledger and publication checks still run. The original format lacks explicit packing dispositions and native proposal application events. Application charges are inferred from the original deterministic search; old synthetic empty candidates on base overflow remain a legacy representation. The diagnostics output shows the schema and reports `packing: null` for legacy attempts.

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

The upstream 68-pair study reported a lower aggregate Recall@10 interval endpoint of −0.012891 against a −0.01 tolerance, missing its overall quality gate. This integration establishes fixture parity. Effectiveness in PRIMA-ACT would require a real scorer and verifier, calibrated budgets, a fixed corpus and holdout, measured production costs and independent statistics.

## Provenance and reference checks

`sources.json` records raw Git blob SHA-256 and Git object IDs independently of the destination bytes. Known historical PrefixRisk CRLF receipts are preserved and labeled separately. The offline verifier checks all 12 shipped files. The full mode verifies 34 pins reachable from fetched origin refs and two exact historical references present only in the local Release Fresh branch. It reports any unavailable historical pins for which it verified the pinned reachable variants. The tokenizer and template require exact bytes.

| Component | Reachable revision and digest basis | Direct parity |
| --- | --- | --- |
| Release Fresh | `232917e88f2fcd6438cb03ce9a7c008e518336b8`, eight raw Git blobs | Stable, retry and equality checks matched sampled frontiers and ticks. Served bytes matched exactly. |
| PrefixRisk | `f12f526da1b66a9a024f4fdc0b9dd05be12ae47f`, raw Git blobs with four historical LF-to-CRLF receipts | Staged suffixes and top ten matched at 32, 100, budget-incomplete 64 and zero pairs. Probe68 paid IDs, tail order, ranks and counts matched at caps 68, 67 and 31. |
| Exact Diagnostics | `ac6a3b96db25fbfaab098d625f0f5f1e2c22256a`, nine raw Git blobs identical to the historical local pin | Exhaustive subset rows, greedy selection and omission/packing results matched. Plain and Unicode/escaped renderer vectors matched exact UTF-8 bytes and 53/97 token IDs including EOS. |
| TemporalConfirm | `ce80ef73a657c66ed4d9030b97b26656c6ab57a6`, six raw Git blobs | The v2 bridge matched candidate, verifier observations, exit flags and all five charge fields for ordinary, recheck, edited, work-denied and exhausted-search cases. |

The two Release Fresh reference-only files at `aa716032ad765ef0c912d77c25f2304ee1b1027e` match the original receipts. The reachable `live_bench.cpp` predates the explicit Atomic plain baseline, Windows process memory cap and measured work counters. The reachable `release_engine.cpp` predates the compile-time pair-support and adjacency-traversal ablation. Those changes matter to the historical benchmark-arm and measurement comparison. The original integration parity probe used only the pinned live scheduler header, so neither reference-only file entered that comparison or the integrated build.

The FLAN-T5-small tokenizer is Google's Apache-2.0 asset from revision `0fc9ddf78a1e988dac52e2dac162b0ede4fd74ab`. The package includes the exact tokenizer and template pin. [Pinned model repository](https://huggingface.co/google/flan-t5-small/tree/0fc9ddf78a1e988dac52e2dac162b0ede4fd74ab)
