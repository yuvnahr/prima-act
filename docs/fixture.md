# PRIMA-ACT fixture

## Windows verification

Install CPython 3.14.x and put a Windows C++17 compiler on PATH. The commands below use MinGW-w64 GCC and the pinned CMake and Ninja wheels. In a fresh checkout, run from the repository root.

```powershell
py -3.14 -m venv .venv
$py = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $py -c "import sys; assert sys.implementation.name == 'cpython' and sys.version_info[:2] == (3, 14); print(sys.version)"
& $py -m pip install -r requirements-dev.txt -e '.[test]'
$env:Path = "$PWD\.venv\Scripts;$env:Path"
cmake -S native -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_COMPILER=g++ "-DPython3_EXECUTABLE=$py"
cmake --build build --config Release
ctest --test-dir build -C Release --output-on-failure
& $py -m pytest -q
& $py -m prima_act run --config configs/smoke.json --out runs/smoke
& $py -m prima_act audit --run runs/smoke
& $py -m prima_act diagnose --run runs/smoke --annotations configs/expected.json
& $py tools/check_sources.py
```

For a different native build directory or a wheel installation, pass the built DLL to the run command with `--library` or set `PRIMA_NATIVE_LIBRARY`. The editable installation looks in `build/Release` and `build` relative to the checkout. The audit and diagnostics need the pinned tokenizer from the package and work with the native library absent. The run command requires a fresh output directory.

## Contract

- The sequencer owns accepted events. A single scheduler applies the next delivered sequence, captures the applied frontier, and invokes the Python scorer and evidence operations outside the sequencer lock. The fixture logs event offer, native acceptance, application, encoding, and check as separate observations in simulated ticks. An approved query costs two ticks, encoding takes two more, and admission costs one.
- The scorer reveals only paid suffixes in batches of at most 32 and logs every physical pair. Incomplete PrefixRisk results are terminal. Full100 uses the same scorer and ranking logic through the 100-pair comparator policy. The 68-pair targeted probe remains a future arm. A 68-pair limit alone buys two complete batches.
- The evidence packer counts the complete rendered prompt with the pinned FLAN-T5-small tokenizer, including EOS. The prompt cap applies to each packed context. Online proposals and public obligations use versioned corpus records. The expected answers and required coordinate spans enter only through the offline diagnostics command.
- TemporalConfirm approves one exact artifact through a distinct strong final suite. The native bridge writes only bounded, length-delimited data. The caller owns its buffers and callbacks, while each session owns its event queue. The scheduler owns the complete answer after the handoff.
- The sample taken after the handoff must precede the original deadline and match the applied and snapshot frontier. Stale approved attempts retry up to eight total attempts using the original deadline and remaining pair and verification caps. Verifier work, actions, calls, primitives, and charged wire bytes stay spent. The certified bytes are written unchanged.
- A sealed bundle consists of the online input, per-scenario event and attempt records, one terminal per demand, exact answer files for publications, and a manifest written last. Audit replays freshness, spans, authoritative answers, checksums, and ledger invariants without invoking either native decision controller. Exhaustive diagnostics report available and selected support separately and distinguish candidate omission from a packing failure.

## Smoke results

The fixture has eight offered demands, three audited publications, and five misses. The stable demand publishes P1 at tick 4 and the consecutive Full100 comparator publishes P1 at tick 8. On the race, the approved P1 attempt is stale at tick 4 and P3 publishes at tick 9. That demand spends 64 pairs and 20 verifier work units across its two attempts. The separate race at deadline 4 produces a miss. The resource cases exercise an incomplete 64-pair ranking, verifier work denial, and ordinary proposal exhaustion.

Small matches against the pinned references were checked in place.

| Component | Matched observables |
| --- | --- |
| Release-fresh | Stable `(applied, accepted, checked) = (0, 0, 4)`. Retry rejected at `(0, 1, 4)` and certified at `(1, 1, 9)`. Equality misses. Returned bytes matched each input approval byte for byte. |
| PrefixRisk | Native suffix batches, top-ten order, target, and flags matched at 32, 100, budget-incomplete 64, and zero paid pairs. |
| Evidence | Complete eight-mask subset tables and greedy selections matched. P2 incumbent used 269 tokens, P1 repair 268, and P3 repair 266. The full pool supported both required spans. Omitting authority and lowering the cap produced distinct diagnoses. |
| TemporalConfirm | Direct v2 bridge matched selected candidate, public diagnostics, strong finals, exhaustion reason, and all five charge fields for ordinary, recheck, edited, denied, and exhausted-search cases. |

## Source attribution

`sources.json` identifies the reviewed upstream Git revisions, exact bytes, and adaptations. `tools/check_sources.py --upstream` additionally verifies local reference checkouts. It reads the optional `PRIMA_SOURCE_ROOT` environment variable or local `.env` and otherwise uses the parent of this repository.

The FLAN-T5-small tokenizer is Google's Apache-2.0 asset from revision `0fc9ddf78a1e988dac52e2dac162b0ede4fd74ab`. The package includes only the tokenizer JSON and its historical template pin. [Pinned model repository](https://huggingface.co/google/flan-t5-small/tree/0fc9ddf78a1e988dac52e2dac162b0ede4fd74ab)

The frozen PrefixRisk header retains its generated policy hash. The live scheduler adaptation exposes the locked acceptance timestamp and lets an engine terminate a resource-denied attempt. The evidence port retains the exhaustive subset selector and drops the scalable solvers. The TemporalConfirm integration calls the original v2 controller directly through ctypes. The historical release graph index and graph wire are review references. The fixture supplies its own immutable records and answer encoding.

These are deterministic smoke results. A publication benchmark still needs calibrated scorer and verifier inputs, real clock and workload measurements, a frozen corpus and holdout, publication-matrix scheduling, and independent statistics.
