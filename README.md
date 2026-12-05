# PRIMA-ACT

Start with the [research verification and benchmark handoff](docs/final-benchmark-runbook.md) for historical reproduction, bounded development, independent estimation and authorized confirmation. The [claims register](docs/research-question-and-claims.md) defines each endpoint and its evidence requirements.

For a fresh Windows development setup or a collaborator's overnight run,
use the [Windows collaborator guide](docs/windows-collaborator.md).

From PowerShell at the repository root, start the sequential benchmark runner.

```powershell
.\Run-Benchmarks.ps1
```

The runner prints hardware and per-benchmark progress, downloads the pinned
public releases into `datasets/` on the first run, and writes a new results
directory under `runs/benchmarks/`. Save or copy that directory as one run.
The run matrix records completed, failed, partial and blocked benchmarks.

To verify the shipped C++ and Python suites, offline evaluator and release
races without downloading models, run `.\Run-Benchmarks.ps1 -FixturesOnly`.
Add `-Wheelhouse <path>` to install the locked fixture environment offline.

The first full invocation measures development, calibration and component
benchmarks. Held-out replay requires an operator-approved registration with
the chosen timing, model, data hashes and sample size. Use `-Registration`
to supply a frozen receipt or `-Study` and `-ApprovedBy` to sign off after
the runner has produced the gate evidence. The current exposure census
marks absent upstream registries as unknown. An estimation-only registration
requires the explicit `-EstimationOnly` option.

See [benchmark operation and evidence](docs/benchmarks.md) for individual
commands, label requirements and release receipts.

The separate Windows quick runner accepts `-IncludeCertificates` for the
development-only retrieval-invariance experiment. See the [release contract and reproduction commands](docs/certificates.md).
