# Windows research acquisition and verification

Use a full clone, 64-bit PowerShell, CPython 3.14 for the controller, CPython 3.10 for the model worker, and MinGW-w64 GCC 15.2 or later. See the [Windows provisioning guide](windows-collaborator.md) for the pinned wheels, native build, device profiles and private kit transfer.

## Public release acquisition

The entry point runs the public file acquisition and byte-verification task on the installed controller. `Verify` reads bytes without fetching. `Resume` checks the previous receipt and rechecks the inputs. `Report` regenerates the file table from the current checked receipt. Specify `-ControllerPython` to use another isolated CPython 3.14 installation. Use `-Card B04` for the three BEIR archives, and `-DatasetRoot`, `-OutputRoot`, `-WallSeconds` and `-StorageBytes` to control the acquisition working set.

```powershell
.\Prepare-Research.ps1 -Mode All
.\Prepare-Research.ps1 -Mode Verify -Offline
.\Prepare-Research.ps1 -Mode Resume
.\Prepare-Research.ps1 -Mode Report
```

Exit 0 records a pass for the selected published-file checks. Exit 2 means one or more selected files failed or were unavailable. Campaign gate results are tracked independently in the [readiness ledger](../benchmark-readiness/20261204-acquisition/task-ledger.json).

The controller can acquire the public files before running model setup. With the repository environment installed, the legacy cache manifest commands continue to work.

```powershell
$env:PYTHONPATH = (Resolve-Path src).Path
$python = '.\.venv\Scripts\python.exe'
& $python -m prima_act.benchmarks datasets --root datasets
& $python -m prima_act.benchmarks datasets --root datasets --verify-only
```

## Original documents and local preparation

VersionQA original coordinates bind the exact bytes from the pinned release trees. The availability report identifies ambiguous text that appears more than once. Keep `originals` and the derived coordinate map in the local dataset root and retain the upstream license inventory.

```powershell
& $python -m prima_act.benchmarks.versionqa_sources --domain software --git-cache runs/research-upstream/VersionQA-Software
& $python -m prima_act.benchmarks.versionqa_sources --domain legal --git-cache runs/research-upstream/VersionQA-Legal
& $python -m prima_act.benchmarks.versionqa_sources --domain software --verify-only
& $python -m prima_act.benchmarks.versionqa_sources --domain legal --verify-only
& $python -m prima_act.benchmarks.research_reservations --out runs/research-reservations
```

Import only approved exposure and reservation records. The candidates use public identity linkage and deliberately leave the exclusion flag false. If a complete authorized lock identity registry becomes available, pass `--locked-identities` to record exact intersections. Unknown provenance remains explicit. On an authorized machine with the prepared development split, create and verify a private kit with the shipped commands.

```powershell
& $python -m prima_act.benchmarks.bootstrap_data make-kit `
    --prepared datasets/prepared/wikifactdiff --exposure datasets/exposure.json --out runs/research-development-kit
& $python -m prima_act.benchmarks.bootstrap_data verify-kit runs/research-development-kit
```

BEIR cache shards keep full document vectors outside timed service. Start with the pinned model manifest for the selected device. Run the same preparation again with a new log path to resume existing shards. Add `--verify-only` to require the complete existing manifest and check cold versus restored ranking on the predeclared first shard.

```powershell
& $python -m prima_act.benchmarks.beir_index scifact --models datasets/models/models-cuda.json `
    --worker-python .model-venv/Scripts/python.exe --device cuda --log runs/research-beir/scifact.worker.log
```

## Human review and replay

The pilot frame is in [research-natural-pilot.json](../configs/research-natural-pilot.json). Its four pages per block support annotation practice. The [prospective frame](../configs/research-natural-prospective.json) holds disjoint 110-page lists for a future full capture. Verify baseline coverage, label completeness and the prospective schedule before admitting a natural or accelerated comparison.

```powershell
& $python -m prima_act.benchmarks natural-collect --frame configs/research-natural-pilot.json `
    --out runs/research-natural/capture --user-agent 'PRIMA-ACT-Research/1.0 (https://github.com/yuvnahr/prima-act)'
& $python -m prima_act.benchmarks.natural_review --capture runs/research-natural/capture --out runs/research-natural/review
```

Give each reviewer a separate copy of `packet.json` and `review-form.json`. Keep `proposals.local.json` with the coordinator. Use `--view <candidate> <revision>` for the pinned excerpt and absolute Unicode code-point offset. Have reviewers enter an independent acceptance or rejection, aliases and exact cited text in each accepted revision, plus their attributable ID and timestamp. Use repeated `--review <completed-form.json>` arguments to validate receipts and produce the disagreement queue. Retain signed reviews locally. The verifier checks the evidence bytes and reported reviewer identities. Repository publication carries aggregate coverage and commitments.

From the clean acquisition revision, follow the [precommitted matched run](research-diagnostic-plan.md). Use `--report-only` with the same arguments to independently replay retained cells. The Run 2 raw seal command needs the authorized local output tree. The portable command needs only a clone.

```powershell
& $python -m prima_act.benchmarks.research_history
& $python -m prima_act.benchmarks.research_history --raw runs/quick-benchmarks/20261204-031138-d31a4b79
& $python -m prima_act.benchmarks.research_bundle verify --bundle benchmark-readiness/20261204-acquisition
```

The portable verifier recomputes the tracked package checksums, the pinned public input listing, Run 2’s compact census and the matched paired table. Independent trace replay additionally needs local retained cells, approved development inputs and the recorded source revision. Raw corpus bytes, private truth, reviewer identities, model weights and benchmark histories transfer only through the authorized asset store.
