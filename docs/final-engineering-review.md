# Final engineering review

This review tracks verification as it happens. The [claim register](research-question-and-claims.md) defines how to interpret comparisons. The engineering checkout was clean at `50d673ea2b10d64fa3c5b334b6e5a485760cb55c`, tree `67d5a42f4e3e244753c350b9c9ed1350544033ee`, at the fetched `origin/main`. It has no submodules. The original checkout reported seven inaccessible Run 2 paths and was left in place. Baseline builds were created from the clean revision. No model jobs, protected calibration, held-out inference or benchmark campaigns were launched for these results.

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

Use the baseline build commands on the repaired source to verify Windows. The analogous direct GNU builds add `-fvisibility=hidden -fvisibility-inlines-hidden` to the shared-library compile and `-pthread` to the test compile. The sanitizer build used `-O0 -g -fsanitize=address,undefined -fno-omit-frame-pointer -fno-sanitize-recover=all`. The LTO build used `-O2 -flto -Werror=odr -Werror=lto-type-mismatch` in both compilations. The workflow defines the full Linux CPython/CTest matrix, which remains unverified here pending its actual execution.

Windows Release `python -m prima_act run --config configs/smoke.json --out <new-directory> --library <build>` followed by `python -m prima_act audit --run <new-directory>` compared all 12 bytesets by member SHA-256, with 3/8 publications on both builds. The same commands using `configs/probe68.json` matched all four members, with 1/5 publications on each build. `python -m prima_act.benchmarks race --out <new-directory> --stress-offers 2048` with `PRIMA_NATIVE_LIBRARY` pointed at each build produced 270 conditions, nine controls, 30 loose stale witnesses, 15 strict recoveries and 20 strict unrelated invalidations on each. This schedule happened to give 256 stress publications on both binaries. The command can vary with live scheduling.

The acquisition release preserves the earlier 26-task ledger and panel evidence. Its historical readiness verdict stands. [Historical acquisition ledger](../benchmark-readiness/20261204-acquisition/task-ledger.json)
