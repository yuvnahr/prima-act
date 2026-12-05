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

The acquisition release preserves the earlier 26-task ledger and panel evidence. Its historical readiness verdict stands. [Historical acquisition ledger](../benchmark-readiness/20261204-acquisition/task-ledger.json)
