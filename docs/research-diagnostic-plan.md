# Matched development diagnostic

The first paid research diagnostic uses the comparison partition retained with Run 2 and the exact CUDA model manifest pinned in [the design](../configs/research-matched-v2.json). The seeded selection uses public lineage groups. Three committed groups support stable, unrelated-edit, and answer-changing strata. The selected fixed reference is the historical Run 2 Full100 choice. Timing and results are local development evidence.

Each block offers the same question, initial corpus, caps, deadline and external edit schedule to optimized Fixed32, optimized Full100, optimized C, and optimized Full100 with strict verified reuse. The optimized arms share canonical retrieval, lazy generation, deferred confirmation, worker, reader and verifier. In the two edit strata, the edit is admitted at the encoding barrier. That intervention measures retry behavior conditional on a controlled overlap. The design has one offer per arm and block. It supplies no estimate of burst queue spillovers or natural overlap prevalence.

The first block gives Fixed32 the first slot and strict reuse the last. The second reverses that order. The final block starts with the fixed reference and ends with C. The worker starts once and warms the encoder, reranker, reader and verifier on a separate baseline group. Each cell prepares its own canonical index. There is no persistent embedding cache for this diagnostic. Score from sealed attempts with the ordinary auditor and frozen development truth.

The 4,500-second limit includes worker start, warm-up, service, retries and report generation. The admission forecast allocates 300 seconds to warm-up, 90 seconds of setup per arm-cell, twelve unchanged service windows of 120 or 240 seconds, and 180 seconds for finalization. The forecast is 3,960 seconds for twelve arm-cells and leaves 540 seconds of headroom. The job stops at the outer limit. Record any cells that remain unsealed, preserving the offered denominator and paired worst-case bounds. Charge actual elapsed time against the 7,200-second initial allocation.

Report global strict delivery, validated delivery and application success separately. Include deadline, first failure, queue, pairs, reader calls, reader CUDA, accepted overlap and reuse per retained offer. Count only verified pairs for paired wins, losses and ties. Keep all planned offers in missingness bounds. With three blocks, report descriptive effects and leave-one-block sensitivity. The historical +3 percentage point yield and efficiency gates require a future adequately powered campaign.

Run from the clean implementation commit on the authorized Windows host.

```powershell
$env:PYTHONPATH = (Resolve-Path src).Path
$raw = 'runs/quick-benchmarks/20261204-031138-d31a4b79'
$library = 'runs/acquisition-native/libprima_act_native.dll'
& .\.venv\Scripts\python.exe -B tools\measure_development_v2.py matched `
    --development "$raw/development" --out runs/research-matched-v2 `
    --library $library --worker-python .model-venv/Scripts/python.exe `
    --models datasets/models/models-cuda.json --device cuda --seconds 4500
```
