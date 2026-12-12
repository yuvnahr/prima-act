# PRIMA-ACT

**12 December 2026** · [Local qualification, five-hour comparison and Google Cloud readiness review](benchmark-readiness/20261212-local-qualification/). All 44 configured families supplied some evidence. The full campaign remains blocked.

Start with the [research verification and benchmark handoff](docs/final-benchmark-runbook.md) for historical reproduction, bounded development, independent estimation and authorized confirmation. The [claims register](docs/research-question-and-claims.md) defines each endpoint and its evidence requirements.

For a fresh Windows development setup or a collaborator's overnight run,
use the [Windows collaborator guide](docs/windows-collaborator.md).

Use the [campaign operations guide](docs/campaign-operations.md) to inventory
the qualification routes, run the bounded Windows fixture rehearsal, plan
the smallest complete workloads and their follow-ups, and preview the final
campaign for a Windows GPU VM.
The [benchmark closure handoff](benchmark-readiness/20261208-benchmark-closure/) indexes the verified evidence and remaining route coverage.

| Workflow | Entry point |
| --- | --- |
| Historical reproduction | Use `research_bundle verify` for the acquisition package and `research_history` for authorized Run 2 raw evidence. `tools/verify_final_release.py` verifies the [final engineering package](benchmark-readiness/20261205-final-engineering/) and can replay both exposed diagnostics from the restricted archive. |
| Local fixtures | Run `.\Run-Benchmarks.ps1 -FixturesOnly` in PowerShell. Add `-Wheelhouse <path>` for offline installation. |
| Qualification preview | Run `.\Run-PrimaAct.ps1 -Mode Plan -Profile qualification-v3 -Config .\operator.local.json -BudgetSeconds 18000` to see the admitted workloads, blocked routes and follow-up budgets. |
| Local qualification and follow-ups | Prepare the five-hour run, separate follow-up configs and a private results directory with the [local qualification series](docs/campaign-operations.md#prepare-the-local-qualification-series). |
| Offline replay | Export and verify the [restricted replay kit](docs/final-benchmark-runbook.md#restricted-replay-kit) with `tools/final_replay_kit.py`. The kit contains the exact source and authorized files for both exposed diagnostics. |
| Exposed development | Preflight `tools/measure_development_v2.py final-development --plan-only` with the pinned inputs listed in the handoff. |
| Independent estimation | Use `prima_act.benchmarks paired-study --plan-only` with the [crossed design template](configs/final-estimation-template-v2.json). Live execution requires independently qualified histories, reviewed truth and a scope-specific attestation. |
| Confirmatory campaign | The original `prima_act.benchmarks primary` workflow requires verified disjoint exposure, protected calibration, a frozen design and independent authorization. Use the runbook's preflight while those inputs are pending. |

See [benchmark operation and evidence](docs/benchmarks.md) for individual
commands, label requirements and release receipts.

The final engineering package includes the controlled replay, packing comparison, source audit and synthetic decision evidence. With the controller configured as in the runbook, verify its manifest offline.

```text
python tools/verify_final_release.py --release benchmark-readiness/20261205-final-engineering --expected-sha256 c8db7fcf954efcf662b5fef696e15cb0b0244f4e679f55ec1d79be267b59984d
```

The separate Windows quick runner accepts `-IncludeCertificates` for the
development-only retrieval-invariance experiment. See the [release contract and reproduction commands](docs/certificates.md).
