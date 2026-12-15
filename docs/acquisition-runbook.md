# Windows research acquisition and verification

For the two-VM launch, use the [input and exposure table](launch-checklist.md#inputs-and-pins) first. The broader acquisition modes below require separate approval. Short qualification only uses an authorized exposed sample.

Use a full clone, 64-bit PowerShell, CPython 3.14 for the controller, CPython 3.10 for the model worker, and MinGW-w64 GCC 15.2 or later. See the [Windows provisioning guide](windows-collaborator.md) for the pinned wheels, native build, device profiles and private kit transfer.

## Public release acquisition

The entry point acquires public files and checks the available local preparation, private archive and live evidence. `Verify` reads bytes without fetching. `Resume` checks the previous receipt and rechecks the inputs. `Report` regenerates the saved tables. Specify `-ControllerPython` and `-WorkerPython` for isolated Python installations. Use `-Card B04` for BEIR, `-PublicOnly` for the pinned release assets, and `-DatasetRoot`, `-RunRoot`, `-OutputRoot`, `-WallSeconds`, `-PreparationSeconds`, `-ModelSeconds` and `-StorageBytes` to control paths and budgets. `-Device` selects the model manifest to verify. If the full indexes and verified CUDA callback are available, `All` can dispatch the committed bounded BEIR plan.

```powershell
.\Prepare-Research.ps1 -Mode All
.\Prepare-Research.ps1 -Mode Verify -Offline
.\Prepare-Research.ps1 -Mode Resume
.\Prepare-Research.ps1 -Mode Report
```

Use the offline bill of materials command to rehash the local release files, original-document trees,
model and tokenizer files, and any separately authorized archives. It records each revision, size,
commitment, storage class and recovery command. Cache bytes are counted by path so shared model files
appear once. The reported download and temporary download figures describe this offline verification.

```powershell
& $python tools/final_asset_bill.py --data $data --release 'benchmark-readiness/20261205-final-engineering' `
    --run2 '<authorized Run 2 raw ZIP>' --final '<authorized final diagnostics ZIP>' --out $newInventory
```

Omit either archive argument when its bytes are unavailable. Its recovery hash and restricted status remain in the output.

Exit 0 with `-PublicOnly` records a pass for the selected published-file checks. Exit 2 records an unavailable or failed prerequisite or an incomplete readiness gate. The full workflow writes the stage statuses even when the readiness gates remain open. Campaign gate results are in the [readiness ledger](../benchmark-readiness/20261204-acquisition/task-ledger.json).

The readiness report records the checked cards and any independently attested study scope. With no attestation,
`-Card` selects which public input pins and shared prerequisites are checked; the broad readiness gate still
requires the full campaign. With an attestation, an omitted card blocks the attested scope from receiving approval.

On Windows the acquisition command puts the controller and its descendants in an owned Job Object.
`-WallSeconds` covers acquisition, offline replay, and report generation together. Exit 124 records expiration.
The printed attempt directory preserves the controller logs, planned and completed checks, and the terminal
process-tree receipt. Create `stop-requested` inside that directory to interrupt the attempt.
`Resume` rechecks the cache and retains prior receipts. `Report` reads the last completed snapshot.
On Linux the offline CLI checks the deadline between files and stages.

The controller can acquire the public files before running model setup. With the repository environment installed, the legacy cache manifest commands continue to work.

```powershell
$env:PYTHONPATH = (Resolve-Path src).Path
$python = '.\.venv\Scripts\python.exe'
& $python -m prima_act.benchmarks datasets --root datasets
& $python -m prima_act.benchmarks datasets --root datasets --verify-only
```

## Original documents and local preparation

VersionQA original coordinates bind the exact bytes from the pinned release trees. The availability report identifies ambiguous text that appears more than once. Keep `originals` and the derived coordinate map in the local dataset root and retain the upstream license inventory.

Scoped VersionQA runs with a verified map retain published citations in `original-citations.json`.
The report keeps native answer estimates, chunk-relative support, original coordinates and corpus lineage distinct.
Software lineage uses the pinned source catalog and original path. Legal lineage also checks the official Act chapter and dated source URL. The Legal date identifies the source snapshot. The adapter records actual provision commencement and Software release dates as unknown until independently evidenced. A repeated chunk can have known lineage and still return `UNKNOWN` for original offsets. Existing coordinate maps retain their original file hashes. Newly prepared maps and authority reports use canonical JSON. Reproduce a stage with `--project-run <private-stage-directory> --verify-only`. [UK legislation editorial guidance](https://www.legislation.gov.uk/understanding-legislation)

Reserved HotpotQA, VersionQA and LongMemEval offers retain their approved family IDs. A family can span multiple
offers without increasing the independent-group count. VersionQA and LongMemEval seal the entire public trace grid
before opening scoring judgments. The report checks the recorded families and publications against that seal.
Paired transfer summaries preserve every scheduled offer in the denominator. They report missing references and
worst- and best-case yield differences, including a known result on just one side of a pair. Interrupted runs with
a public grid retain the planned bounds while scoring remains incomplete.

```powershell
& $python -m prima_act.benchmarks.versionqa_sources --domain software --git-cache runs/research-upstream/VersionQA-Software
& $python -m prima_act.benchmarks.versionqa_sources --domain legal --git-cache runs/research-upstream/VersionQA-Legal
& $python -m prima_act.benchmarks.versionqa_sources --domain software --verify-only
& $python -m prima_act.benchmarks.versionqa_sources --domain legal --verify-only
& $python -m prima_act.benchmarks.versionqa_sources --domain software --authority-out runs/versionqa-software-authority.json
& $python -m prima_act.benchmarks.versionqa_sources --domain legal --authority-out runs/versionqa-legal-authority.json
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

With verified full indexes and a matching local CUDA Model receipt, run the committed B04 plan from a clean checkout. Use sibling output directories for the initial execution and a retry. Omit the retry flag for the initial execution. Only expired stages in the supplied execution ledger qualify for the retry.

```powershell
& $python tools/run_beir_research.py --data datasets --out runs/research-beir-live/recovery `
    --model-check runs/research-beir-live/Model/receipt.json --models datasets/models/models-cuda.json `
    --worker-python .model-venv/Scripts/python.exe --pilot runs/authorized-run2/B02/pilot.json `
    --retry-expired runs/research-beir-live/measured/execution.json
& $python -m prima_act.benchmarks.beir_audit --data datasets --run runs/research-beir-live/measured `
    --recovered runs/research-beir-live/recovery --out runs/research-beir-live/audited.json
```

The separate NFCorpus spot check takes the next two outcome-blind normalized training groups after the eight
historical groups and the 18 registered timing groups. It uses a previously verified worker and frozen pilot.
The first query in wire order runs all nine paid arms, including three random-tail seeds. The second query gets
offline projections. The hard model-job cap is 480 seconds. Coverage, work and rankings are descriptive because
there is one timed query. Keep this result separate from the 54-offer timing study and retain any partial receipt.

Select `--spot-check scifact` or `--spot-check fiqa` for the corresponding prespecified disjoint training sample.
Each contains two training offers selected by the same rule, with nine paid arms on one query and one offline-only
projection. The hard model-job caps are 240 seconds for SciFact and 300 seconds for FiQA. Use a separate output
directory for each corpus and retain the terminal receipt, even if one expires.

```powershell
& $python tools/run_beir_research.py --spot-check --timing-profile counterbalanced-v2 --data $data `
    --out $spot --models $modelManifest --model-check $modelReceipt --historical-worker $pinnedWorker `
    --worker-python $workerPython --pilot $pinnedPilot
& $python -m prima_act.benchmarks.beir_audit --data $data --run $spot --out $spotAudit
```

## Human review and replay

The pilot frame is in [research-natural-pilot.json](../configs/research-natural-pilot.json). Its four pages per block support annotation practice. The [prospective frame](../configs/research-natural-prospective.json) contains disjoint 110-page lists. Verify baseline coverage, label completeness and the prospective schedule before admitting a natural or accelerated comparison.

```powershell
& $python -m prima_act.benchmarks natural-collect --frame configs/research-natural-pilot.json `
    --out runs/research-natural/capture --user-agent 'PRIMA-ACT-Research/1.0 (https://github.com/yuvnahr/prima-act)'
& $python -m prima_act.benchmarks.natural_review --capture runs/research-natural/capture --out runs/research-natural/review
```

Give each reviewer a separate copy of `packet.json` and `review-form.json`. Keep `proposals.local.json` with the coordinator. Use `--view <candidate> <revision>` for the pinned excerpt and absolute Unicode code-point offset. Have reviewers enter an independent acceptance or rejection, aliases and exact cited text in each accepted revision, plus their attributable ID and timestamp. Use repeated `--review <completed-form.json>` arguments to validate receipts and produce the disagreement queue. Retain signed reviews locally. The verifier checks the evidence bytes and reported reviewer identities. Repository publication carries aggregate coverage and commitments.

Generate a packet with `--complete-lineages` for replay admission. An approved schedule file contains schema 1, `packet_sha256`, `approved_by`, `approved_utc` and a `demands` array. Each demand contains its `candidate` ID and `arrival_ns` relative to its block's provider window. These are operator-scheduled arrivals. The custodian supplies a separately trusted approval digest. The approval has a `schema`, task `natural-development-v1`, `custodian`, UTC `approved_utc`, and `task_owner_sha256`. Its `inputs` binds the raw SHA-256 of the `capture` receipt, `packet`, `schedule` and `registration`. Its `reviewers` map binds each reviewer’s distinct `person_sha256` and exact `response_sha256`. For schema 1, two common reviewers must agree across every captured revision of each scheduled candidate. The importer validates the natural and accelerated grids before writing the pinned inputs and import manifest to a new restricted directory.

For assigned reviews and third-party adjudication, use approval schema 2 with an `assignments` object keyed by candidate. Each entry has `reviewers` containing two distinct participant IDs and an `adjudicator` containing a third ID or `null`. The same map can be used privately before approval to prepare one participant's evidence excerpts and blank form. For a synthetic excerpt reading “Café profile is P1.”, a reviewer can accept with alias `P1` and copy the source span from the excerpt into a support set. Leave uncertain rows blank. Run the review census with `--assignments` to see exact agreement, status agreement and unresolved revisions. The designated adjudicator can submit a later independent decision on a revision where the two initial submissions disagree. The custodian binds all response digests and participant identities in the trusted approval. Keep the original submissions alongside the resolved decisions.

```powershell
& $python -m prima_act.benchmarks.natural_review --capture runs/research-natural/prospective-capture `
    --out runs/research-natural/prospective-review --complete-lineages
& $python -m prima_act.benchmarks.natural_review --capture runs/research-natural/prospective-capture `
    --out runs/research-natural/prospective-review --assignments private/b12-assignments.json `
    --reviewer-id reviewer-a --handout-out private/b12-reviewer-a
& $python -m prima_act.benchmarks.natural_review --capture runs/research-natural/prospective-capture `
    --out runs/research-natural/prospective-review --review private/review-a.json --review private/review-b.json `
    --schedule private/b12-approved-schedule.json --registration private/b12-replay-settings.json `
    --review-approval $privateReviewApproval --review-approval-sha256 $trustedReviewApprovalSha256 `
    --import-out private/approved/natural
```

For a later authorized quick B12 run, install the verified import under the dataset root’s `natural/` directory. Use the independently verified digest of `development-review.json` as `-NaturalReviewManifestSha256`. The quick path checks the approved deadline, caps, primary depth and repeats, schedules the public workload and seals every admitted inference trace before loading scoring truth. Unresolved or unapproved candidates stay outside the live workload.

For a protected B12 study, the same importer accepts a custodian approval with task `natural-estimation-v1` or `natural-confirmation-v1`, according to the intended study. Use the prospective replay settings in `--registration` at import. The protected freeze checks those settings against the eventual frozen design. Include B12 and its independent review in the study attestation and bind the trusted import digest as the operation parameter `natural_review_manifest_sha256`. The protected freeze and `natural` commands both take `--natural-review-manifest-sha256`. The run archives the original import manifest and attribution as `source-review.json` and `source-manifest.json`. The offline report checks both digests against the frozen inputs. Quick development imports stay scoped to development.

From the clean acquisition revision, follow the [precommitted matched run](research-diagnostic-plan.md). Use `--report-only` with the same arguments to independently replay retained cells. The Run 2 raw seal command needs the authorized local output tree. The portable command needs only a clone.

```powershell
& $python -m prima_act.benchmarks.research_history
& $python -m prima_act.benchmarks.research_history --raw runs/quick-benchmarks/20261204-031138-d31a4b79
& $python -m prima_act.benchmarks.research_bundle verify --bundle benchmark-readiness/20261204-acquisition
```

Run representative B09–B11 cells from the clean precommitted secondary checkout and retain the local trace root. Use that checkout's exact plan bytes for the independent replay. The replay includes all planned cells in its denominators, including any work that expires before sealing.

```powershell
& $python tools/run_secondary_research.py --out runs/research-secondary-live `
    --development runs/authorized-run2/development --library build/libprima_act_native.dll `
    --model-check runs/research-beir-live/Model/receipt.json --models datasets/models/models-cuda.json `
    --worker-python .model-venv/Scripts/python.exe --alternate-models datasets/models/models-cuda-alternate.json
& $python -m prima_act.benchmarks.secondary_audit --run runs/research-secondary-live `
    --development runs/authorized-run2/development --plan configs/research-secondary-live.json `
    --out runs/research-secondary-live/audited.json
```

For an expired secondary stage, run the same launcher from the recovery revision with `--retry-expired runs/research-secondary-live` and a new `--out` directory. It checks the original plan and grid, replays completed seals and times only unfinished cells in their original order. Pass the retry output directory to `secondary_audit --recovered`. The audit binds both execution receipts and records the measurement session of each cell. Budget B09 from time zero through the last deadline including the initial interarrival wait, and reserve startup, drain and finalization separately.

For the two remaining representative B09 deadline slices, run the commands below with `$index = 1` for 0.5× or `$index = 2` for 2×. With two offers per cell, the six scheduled cell windows total about 25 and 34 minutes respectively before startup, drain and finalization. These are forecasts from the pinned schedule.

```powershell
$index = 1
& $python -m prima_act.benchmarks.quick_work B09 --index $index --count 2 `
    --out "runs/research-b09-deadline-$index" --development runs/authorized-run2/development `
    --historical-schedule configs/research-secondary-live.json --library build/libprima_act_native.dll `
    --model-check runs/research-beir-live/Model/receipt.json --models datasets/models/models-cuda.json `
    --worker-python .model-venv/Scripts/python.exe --device cuda
```

The separate extension plan adds three disjoint MuSiQue train groups and one edit-active stress block. Its local time budgets are 720 and 1,250 seconds. It verifies the original train cohort and retains the exact historical service deadline for stress. For the other five stress blocks, run the current `quick_work certificate-dev-v1` entry point with `--certificate-unit stress --profile development-v2 --historical-schedule configs/research-extensions-live.json` and the desired predeclared `--index`. Isolate each output directory and reserve work, drain and export time before starting.

For a prospective MuSiQue expansion, repeat `--musique-exclude` for both audited training cohorts on the `quick_work B05-MuSiQue` entry point. Pin the release and excluded cohort receipts, group count, chosen hop mix and model before execution. Whole native ID groups are selected by hop count and seeded order. Questions and paragraph coordinates and text are materialized in `public-inputs.jsonl`. Predictions and trace hashes are sealed in `inference.json` before the matched gold rows are materialized and sent to the pinned official scorer. Both capture files and gold stay in the private run directory. Excluding the retained cohorts establishes disjointness from those runs, with broader exposure still subject to separate review.

The official `prima_act.benchmarks musique` command binds the `MuSiQue-Full` panel of its attested exposure registry and the private development-use journal. It reconstructs native paired groups and normalized question families across the pinned splits from public fields, and admits only complete locked development-split families. The inference seal carries the study and source commitments. The explicitly exposed `--retained-train` path still uses its audited training receipt.

```powershell
& $python tools/run_research_extensions.py --data datasets --out runs/research-extensions-live `
    --development runs/authorized-run2/development --historical-musique runs/authorized-run2/B05-MuSiQue `
    --library build/libprima_act_native.dll --model-check runs/research-beir-live/Model/receipt.json `
    --models datasets/models/models-cuda.json --worker-python .model-venv/Scripts/python.exe
& $python tools/audit_research_extensions.py --run runs/research-extensions-live --data datasets `
    --development runs/authorized-run2/development --historical-musique runs/authorized-run2/B05-MuSiQue `
    --plan configs/research-extensions-live.json --out runs/research-extensions-live/audited.json
```

The independently verified private Run 2 archive has SHA-256 `f345c228d249ed91bb25fb1fac3e325eb23aa07b8100bb35a0fc3e082f31b5dd`. Import it from the authorized local store into a separate directory, then verify the raw seals of that copy.

```powershell
& $python -m prima_act.benchmarks.research_archive --archive runs/research-private-archive/run2-raw.zip `
    --sha256 f345c228d249ed91bb25fb1fac3e325eb23aa07b8100bb35a0fc3e082f31b5dd --out runs/private-check
& $python -m prima_act.benchmarks.research_history --raw runs/private-check/20261204-031138-d31a4b79
```

Replay the archived Run 2 development pilot against its independently retained plan digest. This checks the original cell seals, outcomes and timing draft with the current compatibility reader. The receipt reports whether the original implementation fingerprints match the current source. Use historical replay for audit and use the same-source checkpoint importer for continuing measurement.

```powershell
& $python -m prima_act.benchmarks audit-pilot --run runs/private-check/20261204-031138-d31a4b79/B02 `
    --historical-plan-sha256 18801b55df683daaf431196ee25eed48adde78a844ac6f9e36b114efdbc3687d
```

To rebuild the local screening packets for HotpotQA, both VersionQA domains, LongMemEval scope and B06, run `python -m prima_act.benchmarks.research_review --correction-v2 --data datasets --candidates runs/research-reservations/candidate-reservations.json --raw runs/quick-benchmarks/20261204-031138-d31a4b79 --out runs/research-review-occurrence-packets`. The local packet index tracks source commitments and counts. Use a new output directory on each build. Schedule reviewed offers only after the relevant approvals and source geometry have been verified.

New screening packets verify entire public families and append an exposure entry before reading the selected rows. Supply `--development-use-journal` to use the custodian's private shared journal. By default the private packet directory receives its own `development-use` journal, which the custodian needs to include when reconciling future exclusions. The quick BEIR and MuSiQue training stages record selected identities before inference. The legacy MuSiQue retained-training entry point uses the supplied shared journal or its private stage journal.

To record manual inspection, run the following before opening the selected example. Repeat `--group` for each family you intend to inspect. These entries establish exposure for exclusions and grant no development or study approval. The protected gate rejects a receipt for a different version of the same release or family frame and requires the custodian to reconcile it before reuse.

```powershell
& $python -m prima_act.benchmarks.research_reservations --data $data --record-inspection HotpotQA `
    --reservations $candidateReservations --use-journal $privateJournal --group $candidateFamily
```

For B06, the independent coordinator records two reviewer pseudonyms per occurrence in the `assignments` map and any distinct adjudicator in the optional `adjudicators` map. Generate a separate handout for each participant. `review-cases.json` contains their assigned proposals and excerpts. The CSV carries the same original packet digest and stable proposal positions used by the importer. Share adjudication handouts when an independent disagreement needs resolution. Keep the complete packet, assignment file and response digests with the coordinator.

```powershell
& $python -m prima_act.benchmarks.research_review --raw '<authorized retained run>' `
    --correction-packet runs/research-review-occurrence-packets/correction.json --assignments '<private assignments.json>' `
    --reviewer-id '<assigned pseudonym>' --out '<new private reviewer handout directory>'
```

In the CSV, enter one explicit UTC timestamp such as `2026-01-02T10:00:00Z` on every row and fill each decision with `correct`, `incorrect` or blank if unresolved. For example, a proposal naming “First” with the visible evidence “Object | Role | First” can receive `correct` when the citation covers the fact. A proposal naming “Second” from that same snapshot receives `incorrect`. Submit the form independently. The coordinator authenticates the completed response digests. The importer checks exact proposal occurrences and cited snapshots against the original seals.

```powershell
& $python -m prima_act.benchmarks.research_review --raw runs/quick-benchmarks/20261204-031138-d31a4b79 `
    --correction-packet runs/research-review-occurrence-packets/correction.json --review private/b06-a.csv `
    --review private/b06-b.csv --deadline-ns 59041512225 --review-approval $reviewApproval `
    --review-approval-sha256 $trustedReviewApprovalSha256 --out private/approved-correction
```

The importer writes separate public proposals, offline judgments, a pending census and a final import receipt. The coordinator supplies the trusted SHA-256 of that receipt separately from the input directory. Pass the directory and digest to `Run-QuickBenchmarks.ps1` or `Run-Benchmarks.ps1` as `-CorrectionImport` and `-CorrectionImportSha256`. The direct `correction` command uses `--natural` and `--natural-import-sha256`. The natural arm captures are sealed before opening the judgments. It reports ordinary, incumbent-only, recheck and sham transitions for reviewed fixed proposals. The separate timed fresh attempts keep unknown outcomes pending. The older joined JSON remains historical evidence.

Use an authorized, dedicated instance of VersionRAG for each domain. Prepare a private request plan from the authorized reservation. It commits the pinned originals and question order without starting a service. Use `software` or `legal` consistently across all commands.

```powershell
$domain = 'software'
$versionArgs = @('-m', 'prima_act.benchmarks.versionrag_export', $domain, '--data', 'datasets',
    '--reservations', 'datasets/quick-development-reservations.json',
    '--development-approval', 'private/approved-reservations.json',
    '--development-approval-sha256', '<trusted reservation approval SHA-256>',
    '--development-use-journal', 'private/versionrag-use')
$plan = "private/versionrag-$domain-plan.json"
& $python @versionArgs --prepare --out $plan
```

The spending authority provides a private JSON approval and communicates its file SHA-256 independently. The approval includes `schema` (1), `status` (`approved`), `purpose` (`exposed VersionRAG development`), `plan_sha256` (printed by preparation), `authority`, `expires_utc`, `wall_seconds`, `approved_spend_usd_cents`, `provider_authorization_reference` and `models`. Map `generation`, `embeddings`, `parser`, `extract`, `chat` and `changes` to the exact approved OpenAI model IDs. Set the corresponding VersionRAG environment variables `LLM_MODEL_STANDARD`, `EMBEDDING_MODEL`, `LLM_MODEL_FAST`, `LLM_MODEL_EXTRACT`, `LLM_MODEL_CHAT` and `LLM_MODEL_CHANGE` if they differ from the upstream defaults. The launcher enforces the approved wall time. The account operator is responsible for the provider budget, including the startup embedding probe, retries and aborted runs. Upstream's CSV covers the logged calls and omits the dimension probe. Retain billing records separately if they are needed.

Provision the upstream checkout at `d19f2cc37d96dd936a2c18fad63618a55c8f43b2` with `uv sync --frozen` and Python 3.12. Set `OPENAI_API_KEY`, `NEO4J_USER` and `NEO4J_PASSWORD` through the approved environment. `OPENAI_EMBEDDING_API_KEY` is optional when the main key has embedding access. The offline preflight checks source identity, the isolated import and route schema, Docker and credential presence. It makes no provider calls.

```powershell
$upstream = (Resolve-Path '<pinned VersionRAG checkout>').Path
$servicePython = (Resolve-Path '<isolated VersionRAG python.exe>').Path
& $python tools/versionrag_preflight.py --upstream $upstream --python $servicePython
```

After the spending authority approves the exact plan, start the upstream Neo4j and Qdrant containers on a dedicated host. Use a fresh Compose project name for each attempt and run one project at a time because the pinned Compose file uses fixed host ports. The capture starts the pinned app in its isolated Python process and uses its actual ASGI routes with no listening HTTP port. It checks both backing stores, indexes the exact originals without resetting any service, selects multi-part handling for Legal, and attributes the unedited upstream usage CSV to sequential requests.

```powershell
$compose = @('compose', '--project-directory', $upstream, '-p', "prima-versionrag-$domain-01")
$capture = "private/versionrag-$domain-capture-01"
try {
    docker @compose up -d --wait neo4j qdrant
    if ($LASTEXITCODE -ne 0) { throw 'VersionRAG containers did not become healthy' }
    & $python tools/versionrag_capture.py $domain --plan $plan --data datasets --upstream $upstream `
        --python $servicePython --spend-approval '<private spend approval.json>' `
        --spend-approval-sha256 '<trusted spend approval SHA-256>' --out $capture
    $captureExit = $LASTEXITCODE
} finally {
    docker @compose down
}
if ($captureExit -ne 0) { throw "VersionRAG capture exited $captureExit" }
```

The launcher writes `receipt.json` after the offline transport verifier accepts the complete capture. Preserve `capture-progress.json`, `provider-usage.csv`, the exact plan and the private logs on any failure. Exit 124 indicates the app was stopped when the allocation expired. An interrupted remote request can still incur charges. A recovery attempt needs a fresh empty Compose project, new output directory and separate spending clearance for the retry. Keep both attempts. The spent indexing workload has no safely resumable upstream receipt. Capture wall time includes ASGI dispatch but excludes app startup. The pinned `/query` route accepts `top_k` in its request model and uses its internal retrieval settings. [Pinned upstream service](https://github.com/jofulab/versionrag/tree/d19f2cc37d96dd936a2c18fad63618a55c8f43b2)

An independent operator communicates the full receipt digest through a trusted channel. Offline import checks the approved reservations again, every original path reported by the upstream index, the exact query order and the nonoverlapping raw usage ranges. The earlier manually aggregated format remains available to replay historical evidence.

```powershell
& $python @versionArgs --receipt "$capture/receipt.json" --receipt-sha256 '<trusted operator receipt SHA-256>' `
    --usage-log "$capture/provider-usage.csv" --out "datasets/labels/versionrag-$domain.json"
```

The portable verifier recomputes the tracked package checksums, the pinned public input listing, Run 2’s compact census and the matched paired table. Independent trace replay additionally needs local retained cells, approved development inputs and the recorded source revision. Raw corpus bytes, private truth, reviewer identities, model weights and benchmark histories transfer only through the authorized asset store.

## Protected transfer identity

The custodian names every required exposure source for each approved transfer panel in the authenticated plan’s `transfer_exposure_sources` object. Those private records can include earlier pilots, discarded cases, interactive inspections and sister-project use. Keep an explicit independently evidenced empty list for a source with no overlap. A missing source or an unknown current family blocks admission. Build the pinned frame hashes using `python -m prima_act.benchmarks.research_reservations --data <dataset-root> --out <private-census>`.

Each protected transfer uses a schema 1 `prima-act-protected-exposure` registry with `study`, `purpose` (`estimation` or `confirmation`), `custodian`, `verified_utc`, `journal_sha256`, and `panels`. Each named panel has `source_sha256`, `frame_sha256`, the exact `locked_ids`, and a `history` object. Each named history source gives `native_ids`, `family_keys`, and the SHA-256 of its independent evidence. The approval plan commits to the exact registry bytes and the `protected replay and exclusions` receipt uses that same digest as its `identity_frame_sha256`. Holds and exposures apply to full connected families, including sibling questions linked by titles, versions or session content. The protected runner derives groups from the pinned registry.

Use a private append-only directory for the development-use receipts. Verify its canonical commitment and total before the custodian attests to the registry. Names and contents of committed entries stay stable when relocating the directory. A change in the journal requires rechecking the registry before protected inference.

```powershell
& $python -m prima_act.benchmarks.research_reservations --use-journal $privateUseJournal
.\Prepare-Research.ps1 -Mode Verify -Offline -DatasetRoot $datasetRoot `
    -StudyAttestation $authorizedScope -StudyAttestationSha256 $trustedScopeSha256 `
    -TransferExposureRegistry $privateRegistry -DevelopmentUseJournal $privateUseJournal
```

Forward the same two exposure paths to `Run-Benchmarks.ps1` as `-TransferExposureRegistry` and `-DevelopmentUseJournal`. A narrow B07 scope can omit transfer. Direct `freeze` also takes `--reservation-data $datasetRoot`, and direct `hotpot`, `versionqa`, and `history` take `--exposure-registry` with `--development-use-journal`. The latter two verify that the exact schedule and any explicitly supplied group match the frozen roster. New freezes write schema 3 transfer bindings. Historical schema 1 and 2 bindings remain readable for replay and archived development checks.

When developing alongside a schema 3 freeze, pass its exact frozen registration via `-ProtectedRegistration` and its shared journal through `-DevelopmentUseJournal` in `Run-QuickBenchmarks.ps1`. The separate development approval binds `protected_registry_sha256` and `protected_registration_sha256`, and only complete reserved families excluded by the freeze can run. Equivalent VersionRAG import options are `--protected-registration` and `--development-use-journal`. Keep registry, journal, membership and approval files private. Authority to use data comes from the independently supplied approval and its trusted digest.
