# PRIMA-ACT | Windows VM instructions

**Do not start a paid run from PENDING.txt.** The initial Drive snapshot is a steward backup. It contains no live VM grant. A reviewed release, an independently supplied reference and an authorized identity are required. Keep the parent folder restricted. Never copy the recovery key, encrypted archives, historical truth, or the other side's files onto a runner.

## Where files go

These are suggested absolute paths for fresh Windows machines. The approved reference's home and the operator's custody and run paths are authoritative. Agree on the same casing and drive letters before generating Plan hashes. If D: or E: is missing, have the steward regenerate the references and Plans for the actual volumes before starting.

| Drive source under PRIMA-ACT-v1 | Who downloads | Destination |
|---|---|---|
| 01-Steward-Recovery | Owner only | D:\Private\Recovery on a separate steward device |
| 02-History-Supplements | Owner only | D:\Private\History on the steward |
| 03-Common | Reserved | No manual download. Include approved common objects inside each role release |
| 04-VM-A / approved release | VM A only | Automatic from its drive:// folder into D:\Prima\A |
| 05-VM-B / approved release | VM B only | Automatic from its drive:// folder into D:\Prima\B |
| 06-Verifier / approved release | Independent CPU verifier only | Automatic into D:\Prima\Verifier |

Use a private NTFS volume and separate custody volume (for example E:\Custody). Use C:\prima-act for Git on each machine. Keep D:\Private outside Git. The steward supplies only your scope's authenticated reference via an independent channel. Save it as D:\Private\role.json for rehearsal or D:\Private\benchmark.json for a benchmark transition. Do not accept an unverified reference from the payload folder.

## Before renting

Start with the [pre-rental procedure](https://github.com/yuvnahr/prima-act/blob/main/docs/pre-rental.md).
07-Preflight holds harmless access tests. 08-Owner-Review is steward-only. Neither is a VM release.

The owner should download 01 and 02 and verify them against the independently retained checksums. Keep the recovery key in a separate secure location away from this laptop. Follow the recovery README using a separate historical checkout. The proposed sample still requires independent approval. Unknown histories remain unknown. See docs/windows-inputs.md in the current GitHub clone for the full prerequisites, release recipe, role grants, time limits, provider stops, peer exchange, returns and verification.

Enable Drive API for the VM project. Give each VM a different attached Google service account with https://www.googleapis.com/auth/drive.readonly in its access scopes and Viewer access only to its own released subfolder. Preserve the scopes and grants required for GCS readiness and returns. Do not grant root access. For non-GCE hosts see the short-lived token option in the runbook. Never put credentials in Git.

## VM A and VM B

Use x64 Windows PowerShell, Git, x64 Python 3.14 and 3.10, GCC 15.2+ UCRT64, and the approved L4 image. In a fresh PowerShell session use only your assigned side.

~~~powershell
git clone --branch main https://github.com/yuvnahr/prima-act.git C:\prima-act
Set-Location C:\prima-act
git rev-parse HEAD
$env:PRIMA_CAMPAIGN = 'D:\Private\role.json'
$side = 'A'  # change to B on VM B
.\Prepare-Qualification.ps1 -Side $side -CheckOnly
~~~

Stop on any nonzero exit. Match HEAD to the reviewed revision. CheckOnly inventories the manifest and prerequisites. Prepare downloads, verifies and stages the authorized bytes.

~~~powershell
.\Prepare-Qualification.ps1 -Side $side
~~~

Under your approved home the script places manifest.json, exposed.json and control files in packages\<manifest SHA-256>\, assigned payloads in inputs\, model files in data\models\ and reports in reports\. Do not rename hash-named Drive objects. For manual offline staging copy only your entire approved release contents unchanged into D:\Private\objects and have the steward issue an authenticated reference with that local store. Offline also requires preloaded dependencies, models and local exchange paths.

Only after the two Plan pins are independently bound, the provider stops are set and both hosts are ready for the agreed UTC window, use the approved bound reference.

~~~powershell
$env:PRIMA_CAMPAIGN = 'D:\Private\bound.json'
.\Prepare-Qualification.ps1 -Side $side -Start
~~~

The separate verifier runs .\Verify-Qualification.ps1 -Reference D:\Private\check.json with both independently retained heads and archive digests in A,B order. Only a real combined PASS qualifies the pair.

## After separate benchmark approval

~~~powershell
$env:PRIMA_CAMPAIGN = 'D:\Private\benchmark.json'
# VM A only
.\Prepare-Benchmark-A.ps1
# VM B only
.\Prepare-Benchmark-B.ps1
~~~

Run only the matching line. Add -Start only for the current approved transition after successful preparation. Preserve all receipts and custody on retry. Never rerun a completed job. If access fails, check the role grant, identity, scope, expiry, exact revision and folder ID. Do not make the folder public.
