# PRIMA-ACT development run 20261204-031138-d31a4b79

Status **development_report**. Source 5dc802c246403676a6e7e63a585039ecdbe1ab87 and tree f7ab9cc4d575f05a556e7c10aded66223ca6f6e3. Dirty state True.

The tables use compact offer projections. Independent replay needs the local raw run.

| Stage | Status | Planned | Seconds | Reason |
| --- | --- | ---: | ---: | --- |
| Preflight | complete/audited | None | 1.422 | complete/audited |
| Controller | complete/audited | None | 0.3746315 | complete/audited |
| B00 | complete/audited | 1 | 145.39 | complete/audited |
| B03 | complete/audited | 2048 | 1.141 | complete/audited |
| B01 | complete/audited | 1 | 0 | shared independent fixture scoring |
| Development | complete/audited | None | 0.5458923 | complete/audited |
| Model | complete/audited | 1 | 88.203 | complete/audited |
| B05 | blocked | 1 | 0 | needs a prospectively reserved development panel (development reservation file unavailable) |
| B08a-Software | blocked | 1 | 0 | needs a prospectively reserved development panel (development reservation file unavailable) |
| B08a-Legal | blocked | 1 | 0 | needs a prospectively reserved development panel (development reservation file unavailable) |
| B08b | blocked | 3 | 0 | needs a prospectively reserved development panel (development reservation file unavailable) |
| B12 | blocked | 1 | 0 | missing natural/development-public.json, natural/development-truth.json |
| B02 | complete/audited | 3 | 4310.516 | complete/audited |
| B07 | complete/audited | 4 | 705.719 | complete/audited |
| certificate-dev-v1-core | complete/audited | 3 | 1036.079 | complete/audited |
| certificate-dev-v1-gate | complete/audited | 5 | 367.765 | complete/audited |
| certificate-dev-v1-depth | complete/audited | 1 | 240.188 | complete/audited |
| certificate-dev-v1-admission | complete/audited | 1 | 138.4194752 | complete/audited |
| certificate-dev-v1-refresh | complete/audited | 1 | 210.078 | complete/audited |
| certificate-dev-v1-drift | complete/audited | 1 | 266.7346241 | complete/audited |
| certificate-dev-v1-stress | partial | 2 | 1125.6539384 | stage deadline reached |
| Calibration | complete/audited | 4 | 18.219 | complete/audited |
| B04-scifact | partial | 4 | 160.562 | stage deadline reached |
| B04-nfcorpus | partial | 4 | 196.5652132 | stage deadline reached |
| B04-fiqa | partial | 4 | 688.562 | stage deadline reached |
| B05-MuSiQue | complete/audited | 3 | 368.313 | complete/audited |
| B06 | complete/audited | 1 | 19.578 | complete/audited |
| B09 | complete/audited | 2 | 1715.7648654 | complete/audited |
| B10 | complete/audited | 1 | 736.0140186 | complete/audited |
| B11 | complete/audited | 1 | 1633.2498667 | complete/audited |
| certificate-dev-v1-policies | complete/audited | 1 | 266.0 | complete/audited |
| certificate-dev-v1-corpus | complete/audited | 2 | 254.4350171 | complete/audited |
| B07-001 | complete/audited | 4 | 684.859 | complete/audited |
| Report | complete/audited | None | 13.157 | complete/audited |

| Stage | Arm | Offers | Strict | Paid pairs | Reader calls | CUDA stream ns |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| B07 | B | 4 | 0 | 500 | 10 | 293770117186 |
| B07 | C | 4 | 0 | 160 | 10 | 293220392577 |
| B07-001 | B | 4 | 1 | 400 | 8 | 195571723633 |
| B07-001 | C | 4 | 0 | 160 | 10 | 251588241211 |
| B09 | B | 6 | 0 | 600 | 12 | 358523419922 |
| B09 | C | 6 | 0 | 192 | 12 | 356009955078 |
| B10 | 000 | 1 | 0 | 100 | 2 | 59057001953 |
| B10 | 001 | 1 | 0 | 100 | 2 | 58794255859 |
| B10 | 010 | 1 | 0 | 100 | 2 | 58977326172 |
| B10 | 011 | 1 | 0 | 100 | 2 | 59132542969 |
| B10 | 100 | 1 | 0 | 32 | 2 | 58847248047 |
| B10 | 101 | 1 | 0 | 32 | 2 | 59054583984 |
| B10 | 110 | 1 | 0 | 32 | 2 | 59019736328 |
| B10 | 111 | 1 | 0 | 32 | 2 | 59296447266 |
| B10 | matched_recheck | 1 | 0 | 100 | 2 | 58886162109 |
| B10 | matched_sham | 1 | 0 | 100 | 2 | 59044220703 |
| B10 | no_graph | 1 | 0 | 32 | 2 | 59021347656 |
| B11 | decisive_tail | 1 | 0 | 32 | 2 | 34975578125 |
| B11 | duplicate_passages | 1 | 0 | 32 | 2 | 64253355468 |
| B11 | long_support | 1 | 0 | 32 | 2 | 52232955079 |
| B11 | paraphrase | 1 | 0 | 32 | 2 | 59335929688 |
| B11 | reduced_context | 1 | 1 | 32 | 2 | 35382994140 |
| B11 | reference | 1 | 0 | 32 | 2 | 59230970703 |
| B11 | second_model | 1 | 0 | 32 | 1 | 6235725586 |
| B11 | sparse_changes | 1 | 0 | 32 | 2 | 58841060547 |
| B11 | unicode_support | 1 | 0 | 32 | 2 | 64876345703 |
| B11 | update_burst | 1 | 0 | 32 | 2 | 59130113281 |
| B11 | version_twins | 1 | 0 | 32 | 2 | 64765023438 |
| certificate-dev-v1-admission | C-admission | 1 | 0 | 32 | 1 | 29300390625 |
| certificate-dev-v1-admission | C-cert100 | 1 | 0 | 32 | 1 | 29164029297 |
| certificate-dev-v1-core | B-legacy | 3 | 0 | 400 | 8 | 232491101562 |
| certificate-dev-v1-core | B-optimized | 3 | 1 | 400 | 4 | 115072009765 |
| certificate-dev-v1-core | B-strictReuse | 3 | 2 | 300 | 3 | 84837458984 |
| certificate-dev-v1-core | C-legacy | 3 | 1 | 128 | 8 | 234007769531 |
| certificate-dev-v1-core | C-optimized | 3 | 1 | 128 | 4 | 118170945313 |
| certificate-dev-v1-corpus | B-optimized | 2 | 2 | 200 | 2 | 36154358399 |
| certificate-dev-v1-corpus | C-optimized | 2 | 2 | 64 | 2 | 27650868164 |
| certificate-dev-v1-depth | B-cert100 | 1 | 1 | 200 | 2 | 59388339843 |
| certificate-dev-v1-depth | B-certFixed | 1 | 1 | 200 | 2 | 59209191407 |
| certificate-dev-v1-depth | fixed32-cert100 | 1 | 1 | 64 | 2 | 59069031250 |
| certificate-dev-v1-depth | fixed32-certFixed | 1 | 0 | 32 | 1 | 29523636719 |
| certificate-dev-v1-drift | B-canonical | 1 | 0 | 100 | 2 | 58577509765 |
| certificate-dev-v1-drift | B-legacy | 1 | 0 | 100 | 2 | 58937671875 |
| certificate-dev-v1-drift | C-canonical | 1 | 0 | 32 | 2 | 58643896484 |
| certificate-dev-v1-drift | C-legacy | 1 | 0 | 32 | 2 | 58372074219 |
| certificate-dev-v1-gate | C-authority | 1 | 0 | 64 | 2 | 60765279297 |
| certificate-dev-v1-gate | C-cert100 | 5 | 3 | 224 | 7 | 207238814453 |
| certificate-dev-v1-gate | C-metadata | 1 | 0 | 64 | 2 | 59124414063 |
| certificate-dev-v1-policies | eager | 1 | 0 | 100 | 2 | 60404023437 |
| certificate-dev-v1-policies | lazy | 1 | 1 | 100 | 1 | 29288730469 |
| certificate-dev-v1-policies | one | 1 | 1 | 100 | 1 | 29839736328 |
| certificate-dev-v1-policies | targeted | 1 | 1 | 100 | 1 | 29407849609 |
| certificate-dev-v1-refresh | B-cert100 | 1 | 0 | 100 | 1 | 29399373047 |
| certificate-dev-v1-refresh | B-certFixed | 1 | 0 | 100 | 1 | 29401857422 |
| certificate-dev-v1-refresh | B-optimized | 1 | 1 | 200 | 2 | 58953810547 |
| certificate-dev-v1-refresh | B-refresh | 1 | 0 | 100 | 1 | 29337023438 |
| certificate-dev-v1-refresh | B-strictReuse | 1 | 1 | 100 | 1 | 29223142578 |
| certificate-dev-v1-stress | B-optimized | 3 | 2 | 300 | 3 | 85229007813 |
| certificate-dev-v1-stress | B-strictReuse | 3 | 2 | 300 | 3 | 85813242187 |
