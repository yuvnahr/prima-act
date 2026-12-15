# Windows development benchmark handoff

This guide covers the earlier workstation development run. For the two-VM release use the [launch checklist](launch-checklist.md), including its higher hardware thresholds and separate approvals. Do not launch the quick benchmark as part of installation.

The original quick launcher defaults to its development v1 behavior.
`setup.ps1 -RunQuick` selects development v2 and the certificate panel.
The five-hour allowance starts when the quick launcher enters. Setup,
initial model and dataset acquisition, and local packaging have separate
timings.

## Before the first run

- Use Windows x64, Windows PowerShell 5.1, Git, CPython 3.14.x and
  CPython 3.10.x, and MinGW-w64 GCC 15.2 or later. The tested Windows
  toolchain is MSYS2 UCRT64. In its UCRT64 terminal, install the compiler
  and runtime with `pacman -S --needed mingw-w64-ucrt-x86_64-gcc`.
  Put Git on PATH. Setup discovers the standard Python installers and
  the standard UCRT64 directory. Use `-Python314`, `-Python310`, or
  `-CompilerBin` for other installations. CMake and Ninja come from the
  controller lock.
- Reserve at least 18 GiB free for a fresh asset cache, or 4 GiB when
  reusing the primary model files. The working CUDA system used a GTX 1650
  with 4 GiB VRAM and driver 592.82. CUDA selection requires at least
  3,072 MiB free at preflight and a working NVIDIA driver for the pinned
  CUDA 12.6 Torch wheel. Allow at least 16 GiB of system RAM for the
  combined processes. Use mains power and keep the computer awake through
  setup and the benchmark. Setup leaves system power settings alone.
- First-time downloads require internet access to PyPI, the pinned
  PyTorch index and pinned model or dataset sources. An offline installation
  requires the CPython 3.14 controller wheelhouse, device-specific
  CPython 3.10 worker wheelhouse, model manifest and four role directories,
  plus approved development inputs. Development-only optional panels
  can be unavailable.

Use the published main revision and verify the full SHA independently.
A source ZIP or shallow clone cannot prove the historical fixture comparison.

```powershell
git clone --branch main --no-tags https://github.com/yuvnahr/prima-act.git
Set-Location prima-act
```

The owner can instead share the full-history Git bundle with
`git bundle create prima-act-v2.bundle main prima-act-v2-verified-source`.
That tag retains the revision used by the recorded local verification.
In that case the collaborator
can produce the ZIP for the owner to publish from a checkout connected to
GitHub.

## Transfer development inputs once

The owner runs this in the source checkout with the approved prepared
WikiFactDiff development data and its exposure registry. A supplied
`--panels` file must be an approved development reservation.

```powershell
$env:PYTHONPATH = (Resolve-Path src).Path
& .\.venv\Scripts\python.exe -m prima_act.benchmarks.bootstrap_data make-kit --prepared datasets/prepared/wikifactdiff --exposure datasets/exposure.json --out bootstrap-inputs
& .\.venv\Scripts\python.exe -m prima_act.benchmarks.bootstrap_data verify-kit bootstrap-inputs
Compress-Archive -LiteralPath .\bootstrap-inputs -DestinationPath .\runs\prima-act-development-inputs.zip
```

Transfer the ZIP only to the authorized collaborator. Extract it under
the repository root so `bootstrap-inputs\manifest.json` is present. It
contains the prepared development questions, offline development judgments,
exposure metadata and their checksum receipts. It omits the source census
identifiers for reserved cohorts, protected truth, raw corpora and models.
The exposure registry may record upstream coverage as unknown. Optional
external panels need reservations supplied by the owner. If local data
must stay on the owner's machine, the alternative is an authorized exposure
registry and preparation from the pinned public WikiFactDiff release.

## Provision, run and recover

To qualify the Windows controller without starting a model, download the
locked controller wheels and then run either launcher against that wheelhouse.
Use Windows PowerShell 5.1 with UCRT64 `g++.exe` and its runtime on `PATH`.

```powershell
$controller = (Resolve-Path .\.venv\Scripts\python.exe).Path
$wheels = Join-Path $PWD 'runs\controller-wheels'
& $controller -m pip download --only-binary=:all: --dest $wheels -r tools/requirements-windows-controller.txt
& $controller tools/verify_wheelhouse.py $wheels tools/requirements-windows-controller.txt
.\Run-QuickBenchmarks.ps1 -FixturesOnly -BudgetSeconds 840 -ControllerPython $controller -Wheelhouse $wheels
.\Run-Benchmarks.ps1 -FixturesOnly -WallSeconds 840 -ControllerPython $controller -Wheelhouse $wheels
```

Check each exit code. The launchers retain B00 and B01 fixture receipts and
the B03 race receipt with all 2,048 stress offers. B00 installs a noneditable
wheel from a clean Git export and verifies the imported code and assets in
its isolated environment. For an installed wheel used outside the checkout,
set `PRIMA_PROJECT_ROOT` to the matching full checkout or Git export before
using worker-backed operations. Protected operations also require the full
clean Git checkout, an attested worker digest and an explicitly pinned native
library. Set `PRIMA_NATIVE_LIBRARY` to an absolute DLL path for fixture runs
that don't use a checkout build.

Use the setup-only command now to check dependencies, the native Release
DLL, the actual paid model callback and development data without entering
the timed benchmark.

```powershell
.\setup.ps1
```

Use `-Offline -Wheelhouse <controller-wheelhouse> -WorkerWheelhouse
<worker-wheelhouse>` when downloads are unavailable. The same wheelhouse
also supplies B00. Asset overrides include `-DatasetRoot`, `-InputKit`,
`-Prepared`, and `-DevelopmentPanels`. `-Device auto` selects from
available VRAM. An explicit `-Device cuda` failure is reported. CPU
results need their own timing and feasibility checks. Existing healthy
environments are reused. Repair uses a separate local environment.

Short verification commands use their budgets explicitly. They can return
a partial development status if they cannot admit all mandatory cells.

```powershell
.\setup.ps1 -RunQuick -PlanOnly -BudgetSeconds 60
.\setup.ps1 -RunQuick -BudgetSeconds 600
```

For the collaborator's later overnight session, run this one command from
the tested full clone.

```powershell
.\setup.ps1 -RunQuick
```

If local execution policy requires it and permits a process-level override,
use `powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\setup.ps1 -RunQuick`
for that later invocation.

Readiness output goes under `runs\bootstrap` and each timed run has its
own directory under `runs\quick-benchmarks`. Read `summary.json`,
`matrix.json` and `logs` if a job stops. The final summary explicitly
labels incomplete mandatory stages. Preserve the raw directory. Retry an
export by its printed run ID or exact path. An export retry leaves the
timed run alone.

## Review and transfer results

```powershell
.\Publish-QuickResults.ps1 -RunId <actual-run-id>
.\Publish-QuickResults.ps1 -RunId <actual-run-id> -Push
```

The first command prepares or verifies the local bundle and prints its
member list. For a custom output directory use `-RunPath <full-run-path>`.
The second command is a separate operator action after review. It uses
the configured remote and an isolated checkout, checks that the tested
clean source revision is published, and sends one results commit on
`results/<actual-run-id>`. Git write access is only needed for this step.

Transfer `portable-results.zip` from the raw run directory if the
collaborator lacks push access. The owner imports or verifies it with
`-ImportZip <archive>` or `-VerifyBundle <bundle-directory>`. Verify
compact tables from a full clone with only CPython 3.14 and the repository's
`src` on PYTHONPATH. The bundle regenerates its compact tables without a
GPU or the private inputs. Complete independent replay requires the saved
raw run and the development artifacts bound by its seals.

```powershell
$env:PYTHONPATH = (Resolve-Path src).Path
& .\.venv\Scripts\python.exe -m prima_act.benchmarks.quick_report --run <raw-run-path>
& .\.venv\Scripts\python.exe -m prima_act.benchmarks.quick_results --run <raw-run-path> --archive-inventory <local-manifest-path>
```
