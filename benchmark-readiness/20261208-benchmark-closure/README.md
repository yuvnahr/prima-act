# Benchmark closure handoff

This is the pre-run snapshot. See the [12 December follow-up](../20261212-local-qualification/) for the measured qualification, recoveries, regression tests and remaining launch conditions.

| Item | Where to look |
| --- | --- |
| Reviewed revision, authorization and baseline failures | [Baseline](baseline.json) |
| All 45 route families, covered variants and inherited review findings | [Closure ledger](closure-ledger.json) |
| Verified fixtures, genuine CUDA samples, receipt digests and remaining limits | [Verification evidence](verification.json) |
| Clean Windows setup and offline installation | [Windows collaborator guide](../../docs/windows-collaborator.md) |
| Short rehearsal, five-hour qualification, overflow and VM recovery | [Campaign operations](../../docs/campaign-operations.md) |
| Exact source pins, independent replay and release handoff | [Final benchmark runbook](../../docs/final-benchmark-runbook.md) |
| Independent custody, reservations and source acquisition | [Acquisition runbook](../../docs/acquisition-runbook.md) |
| Endpoints and required evidence for manuscript claims | [Research question and claims](../../docs/research-question-and-claims.md) |

The ledger distinguishes genuine audited samples, fixtures and complete workloads. The full-roster planner budgets each eligible family's smallest supported unit before adding stress levels or BEIR corpora. It reports omitted units as disjoint follow-ups. The crossed rehearsal requires a valid profile from the current source and target host.

| Local five-hour preview | Scheduled entries | Follow-up for the configured workloads |
| --- | ---: | --- |
| Minimum whole units with two historical replays | 43 of 45 | No budget overflow |
| Minimum whole units with fresh diagnostics | 42 of 45 | SciFact timing sweep, 4,561 seconds |
| Expanded with two historical replays | 43 of 45 | Stress levels 0–3, 6,821 seconds, and NFCorpus and FiQA, 12,705 seconds |
| Expanded fresh diagnostics | 42 of 45 | Stress levels 0–3, 6,821 seconds, and all three BEIR corpora, 16,705 seconds |

The minimum previews request one complete stress level and one balanced BEIR corpus. The expanded previews request all six stress levels and all three corpora and admit stress levels 4 and 5. The historical-replay plan also admits SciFact. Every preview leaves the fresh crossed GPU study blocked on its runtime profile and records the unavailable live VersionRAG route. Protected entries exercise admission only. The estimates apply to the local GTX 1650 configuration used for planning.

The five-hour qualification, generic Windows GPU VM qualification, independent replay on a distinct host and protected final measurements have open acceptance criteria. Keep the exact source, scope, target profile and independently retained digests with each subsequent report.

| Acceptance item | Decision | Evidence still needed |
| --- | --- | --- |
| Clean Windows installation and controller fixtures | PASS | Phase A reproduces the local build. Phase B verifies the local development fixtures. |
| Same-host replay of the two retained private projections | PASS | Publication requires its separate distinct-host replay receipt. |
| Route and variant coverage | PARTIAL | The ledger contains 26 real audited samples, 15 fixture-only families, one partial family and three outside approval. Complete the required variants under the approved scope. |
| Current local CUDA readiness | BLOCKED | Capture a profile that matches the selected source and target hardware. |
| Actual five-hour qualification and Windows GPU VM run | NOT RUN | Retain the complete target-host timing, cancellation and recovery receipts. |
| Protected final measurements | BLOCKED | Obtain exact operation authorization and the independent custody and reviewed inputs. |

The local Windows cloud and publication fixtures also passed through a temporary drive letter with spaces and Unicode in the output path. Trusted verification passed again through the original path after the mapping was removed. This exercised the launcher and archive checks on the local disk. The GPU VM and a distinct physical data volume remain unverified.

The fresh Windows acceptance at `62a6a96` passed 386 offline-installed Python tests, both native tests, all 15 fixture routes and both protected admission routes. Phase A and Phase B independently verified the local receipts. All five hosted jobs passed on the same revision. [Tested revision](https://github.com/yuvnahr/prima-act/commit/62a6a96bab4dea76207df3aeb7f2c01f4f908786) · [Hosted verification](https://github.com/yuvnahr/prima-act/actions/runs/48472101970)

The follow-up at `13862e2` passed all 397 local tests, all 14 cases in the 90-second recovery route and all five hosted jobs. The recovery watchdog verified process cleanup. The same GTX 1650 returned the expected synthetic CUDA result with PyTorch 2.9.1 and CUDA 12.6. A separate CPU check matched the full pinned model asset inventory. A current-source model profile remains an acceptance requirement. [Follow-up revision](https://github.com/yuvnahr/prima-act/commit/13862e228151e5bb848fd75f2d194f92c896e666) · [Hosted verification](https://github.com/yuvnahr/prima-act/actions/runs/48474513487)

Engineering freeze and final measurement authorization remain open at this checkpoint.
