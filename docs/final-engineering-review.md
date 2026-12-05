# Final engineering review

The engineering checkout was clean at `50d673ea2b10d64fa3c5b334b6e5a485760cb55c`, tree `67d5a42f4e3e244753c350b9c9ed1350544033ee`, at the fetched `origin/main`. It has no submodules. The original checkout reported seven inaccessible Run 2 paths and was left in place. Baseline builds came from the clean revision. The two live development diagnostics used exposed data. Protected calibration, held-out inference and benchmark campaigns remain unrun. [Claim register](research-question-and-claims.md)

## Baseline reproduced locally

| Platform and build | Native | Python | Native artifact SHA-256 |
| --- | --- | --- | --- |
| Windows UCRT64 GCC 15.2.0 Debug | 1/2, `prima_native_tests` terminated with `0xc0000374`; prefix parity passed | — | `8c51be9c11a8053a719fb3deca7e7410f9556e67014c2c6e497d1b59fe22cb8c` |
| Windows UCRT64 GCC 15.2.0 Release | 2/2 | CPython 3.14.8, pytest 9.2.0, 232 passed in 60.78 seconds | `81418f6a9919bd5a63eff3eb5af842cc6c8a7185707e6e751c95f92c0f604345` |
| Ubuntu under WSL2, GCC 13.3.0 Debug | Mixed native test terminated with `munmap_chunk(): invalid pointer` | — | `0304b61ab7abbc845a92c39cf2151860d72b3939c3ad370e5ccbebfc26ce0644` |

The initial Python run in the clean checkout had 86 failures, 40 setup errors and one skip because the checkout lacked its native library and some test prerequisites. The Release rerun above used the explicitly selected baseline library with the installed prerequisites. `nm -D -C` on the original Ubuntu binary displayed one weak `Result::~Result()` address shared by the destructor variants. Prefix and TemporalConfirm declared different global `Result` layouts. The observed failures apply to these builds. The historical Windows runs retain their original evidence and qualifications.

Baseline Windows commands use the documented UCRT64 compiler and Ninja. Set `$controller` to the CPython 3.14 executable and make `cmake`, `ninja` and `ctest` available from the locked controller environment. From an isolated checkout of the anchor, for each of `Debug` and `Release` run:

```powershell
$mode = 'Release'
$dest = "build/anchor-$mode"
cmake -S native -B $dest -G Ninja "-DCMAKE_BUILD_TYPE=$mode" -DCMAKE_CXX_COMPILER=C:/msys64/ucrt64/bin/g++.exe "-DPython3_EXECUTABLE=$controller"
cmake --build $dest --parallel 2
ctest --test-dir $dest --output-on-failure
$env:PYTHONPATH = "$PWD/src"
$env:PRIMA_NATIVE_LIBRARY = "$PWD/$dest/libprima_act_native.dll"
& $controller -m pytest -q --tb=line
```

On Linux the baseline reproducer runs from the `native` directory of the archived anchor with `g++ -std=c++17 -O0 -g -fPIC -shared -DPRIMA_BUILD live.cpp prefix.cpp confirmation.cpp vendor/temporal/controller.cpp -o libprima_act_native.so`, then `g++ -std=c++17 -O0 -g tests.cpp -L. -lprima_act_native -Wl,-rpath,. -o prima_native_tests` and `./prima_native_tests`.

## Native repair

The PrefixRisk bridge and its parity executable both include the untouched vendor code through `native/prefix_model.hpp`. Internal linkage gives the vendor's types and functions private identities in each translation unit. The adapter preloads the vendor's standard headers in global scope. Fresh and TemporalConfirm use distinct implementation names in their remaining translation units. Hidden visibility prevents exporting those implementation symbols on ELF builds. The declarations in `native/bridge.h` still export all ten C bridge entry points. `tools/check_sources.py` verified all 13 pinned shipped files.

| Platform and build | Native and Python result | Native artifact SHA-256 |
| --- | --- | --- |
| Windows UCRT64 GCC 15.2.0 Debug | CTest 2/2, CPython 3.14.8 232 passed | `f994787e09e892df14030eb89f3f4409eb2c98eac2aeac525f7ad9d4db2a4d0d` |
| Windows UCRT64 GCC 15.2.0 Release | CTest 2/2, CPython 3.14.8 232 passed | `b51d6c6a5ddb47c68428c78c7d08122b1728cd560cc87ce01f177b1469a8afdc` |
| Ubuntu WSL2 GCC 13.3.0 Debug | Mixed C ABI test passed, exported symbol inspection passed | `925b8bda40240911308242b9bd4895c2bc9d4538286550ef4765919ac944fa84` |
| Ubuntu WSL2 GCC 13.3.0 Release | Mixed C ABI test passed | `378e818119b1cd7384dabc432baca0fdb3ea211f5b2e672f3fc02db34d33e794` |
| Ubuntu WSL2 GCC 13.3.0 AddressSanitizer and UndefinedBehaviorSanitizer | Mixed C ABI test passed | `184ad75e059e99acc3b5ef55311ff62878c64fcbb69105fad33585dab4c42d90` |
| Ubuntu WSL2 GCC 13.3.0 LTO | Mixed C ABI test passed with `-Werror=odr -Werror=lto-type-mismatch` | `4cce63fe6f6de601f87008b62dd8631b1c513c1281989138bb8a3dd3072bb53b` |

The expanded C++ test exercises both call orders, invalid pointers, callback rejection and recovery, repeated session creation and destruction, and simultaneous calls with separate state. The first repaired Debug test exposed an invalid regression fixture that reused the diagnostic as a strong final. Distinct diagnostic and final bytes fixed the fixture and let the callback-error path execute.

Use the baseline build commands on the repaired source to verify Windows. The analogous direct GNU builds add `-fvisibility=hidden -fvisibility-inlines-hidden` to the shared-library compile and `-pthread` to the test compile. The sanitizer build used `-O0 -g -fsanitize=address,undefined -fno-omit-frame-pointer -fno-sanitize-recover=all`. The LTO build used `-O2 -flto -Werror=odr -Werror=lto-type-mismatch` in both compilations.

GitHub Actions on the frozen execution commit passed both Linux variants and the native sanitizer/LTO job. Both hosted Windows variants stopped before compiling project source because the PowerShell build step could not run the installed UCRT64 compiler with its adjacent runtime libraries off `PATH`. The workflow now adds the matching UCRT64 directory before checking the compiler and configuring CMake. [Initial GitHub matrix](https://github.com/yuvnahr/prima-act/actions/runs/47533863928)

The follow-up matrix passed hosted Windows Debug and Release, hosted Ubuntu Debug and Release, and the sanitizer and link-time ODR job. The hosted controller and fixture tests ran on different machines from the local build. No other host has repeated the private CUDA workload. [Corrected GitHub matrix](https://github.com/yuvnahr/prima-act/actions/runs/47534170928) · [Packing-source GitHub matrix](https://github.com/yuvnahr/prima-act/actions/runs/47536005440)

Windows Release `python -m prima_act run --config configs/smoke.json --out <new-directory> --library <build>` followed by `python -m prima_act audit --run <new-directory>` compared all 12 bytesets by member SHA-256, with 3/8 publications on both builds. The same commands using `configs/probe68.json` matched all four members, with 1/5 publications on each build. `python -m prima_act.benchmarks race --out <new-directory> --stress-offers 2048` with `PRIMA_NATIVE_LIBRARY` pointed at each build produced 270 conditions, nine controls, 30 loose stale witnesses, 15 strict recoveries and 20 strict unrelated invalidations on each. This schedule happened to give 256 stress publications on both binaries. The command can vary with live scheduling.

The acquisition release preserves the earlier 26-task ledger and panel evidence. Its historical readiness verdict stands. [Historical acquisition ledger](../benchmark-readiness/20261204-acquisition/task-ledger.json)

## Portable verification and development reservation checks

The anchor accepted two independently resealed copies of the compact acquisition release. One asserted confirmatory eligibility and one declared strict success with zero publications. The current verifier rejects those records and still verifies the unmodified five-member bundle, 34 inventory rows, 12 matched offers and 26 historical tasks. It recomputes paired totals, validates matched attempt and terminal consistency, and accepts an independent `--expected-sha256` for the outer manifest. Compact verification reports raw replay, fresh inference and independent semantic truth as unverifiable from the bundle.

The reserved quick-panel and VersionRAG import routes now rebuild connected families from the pinned release. A synthetic pre-lock case exercised the complete family, rejected the partial family even with a matching receipt digest, and wrote a private use receipt only for the authorized selection. LongMemEval links normalized session content as well as native session IDs. Transfer reservations require a separately supplied owner/custodian approval file and trusted digest. The handoff can carry the digest through PowerShell using `-DevelopmentApproval` and `-DevelopmentApprovalSha256`. The census generated by `prima_act.benchmarks.research_reservations` includes current frame commitments. An authorized independent custodian supplies the approval with `schema`, `purpose`, `status`, `study`, `custodian`, `approved_utc`, `allow_oversized`, `reservations_sha256`, and `frames`, plus `protected_locks_sha256` for a frozen campaign. Authorized exposed replication uses `authorized_exposed_replication`. Neither the fixture nor a locally computed digest confers approval. Direct campaign registration and a comprehensive sister-project exposure journal still require engineering and owner evidence.

## Newly audited development observations

The comparison executed published revision `5a5139a5588b35eaa0f53b4c19204b5ce17f85e8` on the same workstation. The audited raw grid contains 15 of 15 planned offers across three previously exposed controlled histories. The worker job used 875.744398 seconds, and the controller finished after 877.7690292 seconds. All arms delivered 3/3 globally strict, independently replayed against the existing dataset truth for this exposed diagnostic, with no observed semantic failures. Human review and independent host execution remain unavailable for this diagnostic.

Independent stage reuse paid 160 reranker pairs and made four physical reader calls, compared with 192 pairs and six calls for restart. Coupled reuse paid 160 pairs and made five calls. Reader-only reuse paid 192 pairs and made four calls. Retrieval-only reuse paid 160 pairs and made six calls. The separating intervention forced 32 new reranker pairs on the retry in every arm. The independent and exact-reader controls each avoided one reader call there and earned current approval. On the unrelated edit the independent policy saved 32 reranker pairs relative to reader-only. On the answer-changing edit every arm paid for the new result. The independent policy's reader compute was 116.620 CUDA seconds, compared with 177.998 for restart, 147.485 for coupled reuse and 118.360 for reader-only. No observed delivery changed. Three forced histories give no estimate of natural opportunity prevalence or population efficiency. [Compact release and paired tables](../benchmark-readiness/20261205-final-engineering/development/report.md)

`python -m prima_act.benchmarks.research_history --raw <authorized original Run 2>` independently verified the local original's 100 seals, including 21 pilot seals and 300 sealed members, against the immutable compact census. This retraced envelope integrity on the same host. Run 1 remains aggregate-only. The offline MuSiQue loss command localized complete support identities across both cohorts. All six answerable cases retained every support paragraph in dense retrieval, three retained them in the top ten, and one retained them after candidate truncation and packing. The six answerable cases all abstained. The dataset supplies paragraph identities and leaves exact minimal supporting spans unknown. [Historical manifest](../benchmark-results/20261204-031138-d31a4b79/manifest.json) · [Historical corpus results](mechanism-evidence.md)

The equal-cap MuSiQue diagnostic executed published revision `8181731fab828fb8d497ef90a3b3b631c30ec9b6` and used 342.6278407 seconds on the same CUDA host. Rank-only, legacy and source-balanced packing each published 0/2 on the already-exposed answerable and insufficient pair. The answerable case retained both required support paragraph identities with legacy and rank-only packing. With source-balanced enumeration it lost one required source at packing, although both were candidates. The reader abstained even in a separate 409-token offline sufficient-context diagnostic. Keep the original packing default. The opt-in alternative has a synthetic retention witness and a real adverse case. [Packing evidence](../benchmark-readiness/20261205-final-engineering/packing-observations.json)

The cumulative model-job wall charge is 1,218.3722387 seconds. Outputs occupy 5,834,647 bytes for strict reuse and 198,255 bytes for packing. The 135-file restricted ZIP imported twice with identical verified entries on the local host. It contains private evidence and stays outside Git. [Inventory and archive commitment](../benchmark-readiness/20261205-final-engineering/inventory.json)

The guarded analysis reproduces the historical two-block false decision cases and reports them as unsupported. The illustrative 20,000-draw independent design at a true three-point effect detected a positive effect in 80.365% of draws and passed both the estimate and detection gates in 49.430%. They are synthetic scenario rates. Exact zero-event calibration reproduced 52.713% for four independent units and 0.583% for 512, with 299 independent zero-event units required for the one-percent upper bound. [Simulation record](../benchmark-readiness/20261205-final-engineering/power-simulation.json)

## Protected-study preparation and transfer

The protected CLI checks an independently supplied attestation digest, exact operation inputs and clean source before starting a model. The new paired driver retains full public schedules, groups repeated opportunities, bounds missingness and separates the offline truth join. A recovery test preserves an interrupted block and repeats all its arms in a new execution. These checks exercised the planner, resume, scope transitions and denial with synthetic inputs. No independent scope receipt or eligible live paired cohort was supplied. The historical combined runner and other internal entry paths still need complete exposure and truth isolation review. [Paired fixture](../tests/test_paired_study.py) · [Scope fixtures](../tests/test_research_assurance.py)

Windows verified the closeout source with the repaired pinned Release binary, CPython 3.14.8 and pytest 9.2.0. The full suite passed 257 tests before the last locked-cohort guard, and the six scoped assurance and paired tests passed after that guard. The local commands were `python -m pytest -q --tb=line` and `python -m pytest -q --tb=line tests/test_research_assurance.py tests/test_paired_study.py` with `PYTHONPATH` and `PRIMA_NATIVE_LIBRARY` set as above. [Tested closeout source](https://github.com/yuvnahr/prima-act/commit/9108d87518b64ec1a5ccb99abf42791033e30f0d)

Both VersionQA original-coordinate maps independently regenerated with `python -m prima_act.benchmarks.versionqa_sources --verify-only --domain <software-or-legal> --data <cache>`. Software resolved 18,773 of 18,935 chunks exactly and retained 162 ambiguous chunks. Legal resolved 21,023 of 21,052 and retained 29 ambiguous chunks. The domain counts in the engineering brief were reversed relative to these pinned maps. Exact cited subspans round-trip across UTF-8 byte and codepoint offsets on a Unicode fixture. Actual eligible transfer citations remain unavailable. The pinned VersionRAG source and isolated application import passed offline preflight. Docker Compose was installed, the Docker engine was unavailable, and the three service credential environment slots were unset. The upstream service and any provider calls remain unrun. [Transfer instructions](acquisition-runbook.md)

The fresh GitHub clone of `9acc0edc6c94e506a8d2af79253f569b4ae7de10` reproduced the 15-file compact package, all 13 source pins, CTest 2/2 and the deterministic 3/8 smoke audit. Its Windows Python suite passed 258 tests in 64.96 seconds. All five hosted Windows, Linux, sanitizer and link-time checks passed. The historical and versioned quick runners both completed their 18,000-second plan-only paths without loading a model. [GitHub verification](https://github.com/yuvnahr/prima-act/actions/runs/47539357188)

The private v2 review export prepared forms for 4 HotpotQA cases, 32 VersionQA software cases, 105 VersionQA legal cases and 13 B06 occurrences. The original B06 packet contained 12 unique proposals. One proposal occurred twice, and the occurrence-bound packet preserves both tasks. LongMemEval supplied zero disjoint candidates. No forms were sent and no independent decisions have been received. The retained Wikimedia capture independently verified two blocks with 220 baseline pages and 5,728 changes. It still needs an independently approved truth and demand schedule for eligible natural inference. [Review and acquisition instructions](acquisition-runbook.md)
