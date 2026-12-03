# Development v2 baseline and M1 recovery

The baseline was local `main` at `93a91beaf0a7254c9dd39c04b2ea0fea6d0f90ba`,
tree `3d2fd994d91564a8e53cb6faeadb6d3cfee4bc74`. The worktree already had
changes to `src/prima_act/benchmarks/components.py` and
`src/prima_act/benchmarks/musique.py`. A fresh Git archive excluded both.
The comparison design file had SHA-256
`a188c816d932a99baf9dbc7145bc4f7e9ec69f550d8199fae739b015af860332`
over its UTF-8 bytes with LF line endings.

On Windows x64 the controller was CPython 3.14.8. The installed model
worker was CPython 3.10.11. The local GTX 1650 has 4,096 MiB VRAM and
driver 592.82. The clean native build used MinGW-w64 GNU 15.2.0, CMake
4.5.1 and Ninja 1.13.2. Dependency pins are in
`requirements-dev.txt`, `pyproject.toml` and the device model manifest.
Git is a full clone and contains historical fixture object
`b5ec46dc6809afebf80146a57592350099a1f377`.

`python -m pip check` passed. The first archive test attempt failed because
the archive had no native DLL (83 passed, 1 skipped, 66 failed, 40 errors).
After `cmake -S native -B build -G Ninja -DCMAKE_BUILD_TYPE=Release
-DCMAKE_CXX_COMPILER=g++ -DPython3_EXECUTABLE=<controller>` and
`cmake --build build --parallel 2`, `ctest --test-dir build --output-on-failure`
passed 2/2 and `python -m pytest -q` passed 190 tests with zero skips.
Logs are under `runs/single-goal-baseline-67764d74`.

## Historical evidence

The local parent is `runs/certificate-final-20261203-170640`. The final
validation report is `validation.md`. The originally named run was found
at `enabled/20261203-114006-ed416dbe` under that parent. Its controller
summary, plan, preflight, stage matrix, terminal receipt, report data,
both paired files, pilot, development manifest, callback and stage
receipts, compact scores, sealed traces and supplemental checks survived.
The outer exit receipt records exit 0 and 14,561.243 seconds. The stage
matrix records 29 complete or audited, five blocked, and three partial.
HotpotQA, both VersionQA tracks and LongMemEval lacked reservations. B12
lacked the natural public and truth inputs. All three BEIR stages reached
their deadlines. The B03 receipt records 270 conditions, nine controls,
and 2,048 stress offers. There are 94 cell seals in the original run.

The earlier invocation in `runs/certificate-candidate-20261203-132304/enabled`
remains interrupted. It has no outer terminal receipt. Its recoverable
report and ledgers are preserved separately. Neither historical launcher
was restarted.

Offline report regeneration ran on a fresh copy under
`runs/single-goal-m1-replay`, using the reviewed archive as PYTHONPATH
and a deliberately unavailable native DLL. `python -m
prima_act.benchmarks.quick_report --run <copy>` exited 0. The Markdown
report, both paired files, certificate report and all three SVGs matched
the original byte for byte. The previously retained independent
`report-data.json` includes the terminal Report-stage status, which was
still open when the live report wrote its own record.

| Evidence | SHA-256 |
| --- | --- |
| Historical report | `55433162d7a713ab857d3fc5a4b977a505ff7ab4ca0dbb8ba09f1ebbd2b7c82` |
| Regenerated certificate report | `9589a38c4de54d989472c60c3c4df03fcf2f4adef6fe149b79f1c82b65329a83` |
| Regenerated certificate pairs | `6cc588d34233a78e2bf4b92e157fb79cba2b4afcde5920491ea3865e252726f4` |
| Historical development manifest | `73beb595d0cb51c2887781d15cdb28233756d0c161f12af7d67b72c8033206b4` |

Count distinct releases in the regenerated stage cells, without adding
the original and offline copies. The gate contributes two, the depth
comparison two, and refresh one. The `authority-C-cert100` cell accounts for
the fifth release. It passed retrieval-invariance replay, the capture
answer was supported, and the accepted-history evaluator found the old
answer wrong with incomplete citations after the separate authoritative
amendment. The case has one harmful release, zero originally wrong
releases, zero ambiguous releases and zero contradicted proofs. The four
other certified releases retained accepted-history support.

The uncontrolled core had zero gains on two paired offers per contrast.
The controlled fixed-depth cells avoided a retry and halved reranker pairs
and reader calls versus cert100 in each case. The supplemental same-entity
case required the same retry in both arms. The earlier offline PrefixRisk
diagnostic found four retained paid paths among 14 changed top-100 vectors
and ten cases needing missing reranker logits. These remain historical
development observations.
