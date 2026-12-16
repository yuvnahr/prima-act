# Before renting the L4 pair

The private Drive snapshot contains recovery material, access probes and **pending** forms. The teammate controls the Google project. No step below creates a VM. A successful access test covers the tested identities and objects only. The owner must also check paid GPU eligibility, quota, zone, price, licenses, actual capacity, funding and cutoff enforcement. Reserve a separate Windows CPU verifier with independent custody.

## 1. Project administrator and Drive owner

In a full GitHub clone on the administrator's Google Cloud Shell, set PROJECT, TAG and REGION to the approved project ID, a fresh 8 to 12 character lowercase alphanumeric tag and the approved region. Preview first.

~~~bash
python3 tools/cloud_handoff.py "$PROJECT" "$TAG" "$REGION"
~~~

Only after approval, append --create to that command. This enables IAM, IAM Credentials, Drive and Storage APIs, creates three dedicated service accounts and four uniform-access, public-access-prevented buckets, and assigns bucket-scoped roles. Storage and requests can incur charges. It creates no keys, changes no billing and grants no impersonation. On partial failure inspect existing resources before continuing. Do not reuse unrelated accounts or buckets.

The administrator sends the three exact service account emails to the Drive owner. The owner grants Viewer with download permission only on matching 07-Preflight subfolders. Do not grant the parent. Give the administrator the private folders.json lookup separately. It contains IDs only. Keep it outside Git. An authorized administrator with existing permission to generate short-lived access tokens for these three identities can run

~~~bash
python3 tools/cloud_handoff.py "$PROJECT" "$TAG" "$REGION" --probe "$HOME/folders.json"
~~~

This writes four small unique test objects, downloads each identity's own harmless Drive marker, checks that other probe folders and the steward folder are invisible, reads allowed exchange objects, verifies forbidden reads and checks write permissions. Require all three Drive and all four bucket checks. Review inherited privileges and remove the temporary probe grants after testing. Only the writer may create an object. Both runners may read readiness, while each return is readable by its writer and the verifier. No runner may read the other return. Verify real release permissions separately with -CheckOnly. On GCE attach only the matching account and include both drive.readonly and devstorage.read_write OAuth scopes using the full https://www.googleapis.com/auth/ prefix. Keep service account keys out of Git, Drive and VM images. See [Google's short-lived credentials procedure](https://cloud.google.com/iam/docs/reference/credentials/rest/v1/projects.serviceAccounts/generateAccessToken).

## 2. Steward and independent reviewer

Verify the independently retained checksums and recover 01 on the steward using its pinned historical checkout. For the following commands use a separate clean current main checkout with the [controller installed](windows-inputs.md#steward). Put the recovered pending-review directory at D:\Private\pending-review. Use a fresh output path for each review.

~~~powershell
$env:PYTHONPATH = "$PWD\src"
$py = '.\.venv\Scripts\python.exe'
$sample = 'D:\Private\pending-review'
$work = 'D:\Private\launch'
& $py -B -m prima_act.benchmarks.qualification_release $sample $work
~~~

The reviewer inspects the candidate, the source pool, the permission to use the material on both hosts and the linked prior diagnostic. They complete a copy of review-request.json with their name, UTC decision time, permission reference and both true findings only if verified. The owner completes deployment-request.json with the actual budget and shutdown approval references, session, measured skew, both provider cutoffs, archive and free-space limits in bytes, and agreed absolute home and custody paths. Use a unique vm-qualification- study name, start_utc and expires with explicit UTC offsets. Allow 3600 seconds or an explicitly preapproved 7200. Set exchange_prefix to PROJECT-pa-TAG, substituting the actual values. Create three fresh restricted release subfolders within 04, 05 and 06, put their IDs in folders and grant Viewer only to the corresponding account. Never use the probe folder IDs for a live release.

Obtain the lowercase SHA-256 of each completed UTF-8 JSON file independently from its signer. The hashes bind bytes. Authenticate signer identities and authority separately. Save the completed copies as review.json and deployment.json in the work directory.

~~~powershell
$reviewPin = Read-Host 'Independent reviewer SHA-256'
$ownerPin = Read-Host 'Owner deployment SHA-256'
& $py -B -m prima_act.benchmarks.qualification_release $sample $work --review "$work\review.json" $reviewPin --deployment "$work\deployment.json" $ownerPin
if ($LASTEXITCODE) { throw 'Release blocked' }
& $py -B -m prima_act.benchmarks.input_steward "$work\approved.json"
if ($LASTEXITCODE) { throw 'Inventory failed' }
~~~

After reviewing the inventory, run the last steward command with --publish. Upload the contents of each printed role export to its approved empty release folder. Give only the matching reference to each operator through the independent channel. Follow [VM instructions](instructions.md) and [Plan binding, Start and verification](windows-inputs.md#operators-and-independent-verifier). A rehearsal cannot authorize protected work.

## 3. Research custodian before production

The five sources are release_fresh, prefix_risk, exact_diagnostics, temporal_confirm and prima_act. A short rehearsal using an independently approved exposed sample can precede complete history. Production requires the applicable reviewed history, journal, locked roster, authorization and registration.

In a private scan.json set data to the root containing wikifactdiff/legacy.parquet, evidence to the restored evidence root, out to a fresh absolute report file and projects to a map from each source above to repo (absolute clone root) and revision (full Git SHA). Use the pinned supplementary commits from 02 where required. Acquire the pinned parquet through the steward recipe in the Windows runbook. Set the following paths for your device.

~~~powershell
$scan = 'D:\Private\scan.json'
& $py -B -m prima_act.benchmarks.history_audit $scan
if ($LASTEXITCODE) { throw 'Audit failed' }
& $py -B -m prima_act.benchmarks.history_audit $scan --request
~~~

The scanner searches each selected Git tree and gzip contents for literal Wiki IDs, and selected development and historical archive records for the same identifiers. It flags subject-only candidates conservatively, including incidental tokens. It does not certify complete histories or interpret every archive, prompt alias, release or prior use. Check skipped or truncated counts, original source records, archived runs, manually accessed material, all aliases, and use outside Git. The custodian must map every additional exposure to the pinned native IDs. If anything remains unresolved, stop. Keep the original unknown registry unchanged.

Review the report alongside review/coverage-request.json next to the report. Complete a copy with coverage references, custodian, verified UTC time, complete status and additional native IDs for each source. Even an empty list needs actual verification. With the independent decision digest run

~~~powershell
$coveragePin = Read-Host 'Custodian coverage SHA-256'
& $py -B -m prima_act.benchmarks.history_audit $scan --bind 'D:\Private\coverage.json' $coveragePin
~~~

This preserves all flagged families and expands additional exclusions. Use review/exposure.json only in a new approved steward data directory with the printed hash. Keep the reviewed history fragment, its five evidence files and the decision with the custodian. These are inputs to the full [protected transfer](final-benchmark-runbook.md) and [paired registration](paired-registration.md) procedures. They do not supply locked families, journal mappings, attestation, split approval, qualification or final dispatch.
