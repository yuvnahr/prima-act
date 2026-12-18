# Access the shared PRIMA-ACT Google Cloud VM

Follow these steps to connect to the existing benchmark VM from your own Google account and SSH key. Steps marked **To be done by the owner** cover the initial invitation and access setup. After accepting the project Owner role, the teammate can administer the benchmark project and VM independently. Both users coordinate the shared credit budget and GPU runtime.

## 1. VM details

| Setting | Value |
| --- | --- |
| Google Cloud project ID | `prima-act-benchmarks` |
| VM name | `prima-bench` |
| Region | `asia-south1` (Mumbai) |
| Zone | `asia-south1-c` |
| Machine | `g2-standard-8` (8 vCPUs, 32 GiB RAM, one NVIDIA L4) |
| Operating system | Ubuntu 24.04 LTS |
| Boot disk | 100 GiB zonal balanced Persistent Disk |
| SSH access | Identity-Aware Proxy (IAP), with instance-level SSH keys |
| Owner's Linux username | `prateek_k1762` |
| Example teammate's Linux username | `prima_teammate` |

The VM already exists and has a working NVIDIA driver. Use the same zone in all commands. Either project owner can start and stop the VM according to the available credits and agreed runtime. Both users share the same GPU and the same disk.

## 2. Prepare your local machine (teammate)

1. Have your own Google account ready and send its email address to the owner. Tell the owner the Linux username you intend to use. This guide uses `prima_teammate` throughout. Pick a unique username if another teammate already uses it.
2. On Windows, install the [Google Cloud CLI](https://docs.cloud.google.com/sdk/docs/install-sdk) using the Windows installer. Open a new PowerShell window afterward and check the CLI and OpenSSH client.

   ```powershell
   gcloud --version
   ssh -V
   Get-Command ssh-keygen, scp
   ```

   - If `gcloud` is missing, reopen PowerShell after installation and check that the installer added the Google Cloud CLI to your PATH.
   - If `ssh` or `ssh-keygen` is missing, open Windows **Settings → Optional features**, install **OpenSSH Client**, and open a new PowerShell window. [Windows OpenSSH installation](https://learn.microsoft.com/en-us/windows-server/administration/openssh/openssh_install_firstuse)
   - Linux and macOS users can install the Google Cloud CLI using the same guide and use their terminal's OpenSSH client instead.

## 3. Generate your SSH key pair (teammate)

1. In **local Windows PowerShell**, create a directory for your key and generate an RSA key pair with your chosen Linux username as the comment.

   ```powershell
   New-Item -ItemType Directory -Force "$HOME\.ssh" | Out-Null
   ssh-keygen -t rsa -b 3072 -C prima_teammate -f "$HOME\.ssh\prima-bench-teammate"
   ```

   On Linux or macOS, use these commands in a terminal instead.

   ```bash
   mkdir -p ~/.ssh
   ssh-keygen -t rsa -b 3072 -C prima_teammate -f ~/.ssh/prima-bench-teammate
   ```

   - Choose a passphrase when prompted and remember it. You will enter it when your private key is used.
   - If the key file already exists, keep the existing pair or choose a new filename and update the later commands accordingly.
2. The command generates two files in your `.ssh` directory.

   | File | Purpose |
   | --- | --- |
   | `prima-bench-teammate` | Private key used by your SSH client. Keep it on your own machine. |
   | `prima-bench-teammate.pub` | Public key that the owner adds to the VM. |

3. Display the entire public key and copy the single line, including the username at the end.

   ```powershell
   Get-Content "$HOME\.ssh\prima-bench-teammate.pub"
   ```

   On Linux or macOS, use `cat ~/.ssh/prima-bench-teammate.pub`. The line begins with `ssh-rsa`, contains a long encoded key, and ends with `prima_teammate`.
4. Send the owner your public key line (or the `.pub` file), your Google email, and your Linux username. Keep the private key, passphrase and Google credentials to yourself. [Create SSH keys](https://docs.cloud.google.com/compute/docs/connect/create-ssh-keys)

## 4. Grant Google Cloud access (to be done by the owner)

For equal access to the benchmark project, grant **Owner** at project level. If both collaborators should also have equal control of the linked Cloud Billing account, grant **Billing Account Administrator** at billing-account level as well.

| Role | Where to grant it | What it permits |
| --- | --- | --- |
| Owner (`roles/owner`) | `prima-act-benchmarks` project | Full project ownership, including VM lifecycle, disks, networking, quota requests, APIs, IAP access and project IAM changes. |
| Billing Account Administrator (`roles/billing.admin`) | The linked Cloud Billing account | Full billing-account administration, including credits and costs, budgets, linked projects, billing permissions and payment details. Grant this if sharing financial administration as well. |

Project Owner is the appropriate role for the teammate to have the same project privileges as the original owner. It includes IAP tunnel access, so the separate Compute Viewer and IAP-secured Tunnel User roles are unnecessary. Cloud Billing access has its own permissions. [IAM basic roles](https://docs.cloud.google.com/iam/docs/roles-overview) · [IAP permissions](https://docs.cloud.google.com/iam/docs/roles-permissions/iap) · [Billing roles](https://docs.cloud.google.com/billing/docs/how-to/billing-access)

### 4.1 Invite the teammate as project Owner (to be done by the owner)

1. Sign in to [Google Cloud Console](https://console.cloud.google.com/) with the owner account and select `prima-act-benchmarks`.
2. Open **IAM & Admin → IAM**, then click **Grant access**.
   - Enter the teammate's Google email under **New principals**.
   - Select **Owner** (under Basic roles, `roles/owner`) and save. Keep the original owner's role assignment in place.
   - Google requires use of the console to grant ownership for a personal project outside a Google Cloud organization.
3. **Teammate.** Open the project ownership invitation sent to your email, sign in with the invited Google account and accept it. Check that `prima-act-benchmarks` appears in your project picker. [Project ownership invitations](https://docs.cloud.google.com/resource-manager/reference/rest/v1/projects/setIamPolicy)
4. **Original owner.** Return to the project IAM page and verify that both Google emails have the Owner role. If the narrower roles from an earlier setup were granted, they are redundant once Owner access is active.

### 4.2 Share billing-account administration (to be done by the owner, if desired)

Complete this step if the teammate should also be able to administer the credits, budget alerts and linked Cloud Billing account just as the original owner can.

1. Open **Billing → Manage billing accounts** in Google Cloud Console and select the account linked to `prima-act-benchmarks`.
2. Open its **Account management** page and show the info panel if needed. Click **Add principal** in the permissions panel.
3. Enter the teammate's Google email, select **Billing Account Administrator** (`roles/billing.admin`), and save. Google may ask the owner to reauthenticate for this action.
4. **Teammate.** Open Billing in your own Cloud Console session and confirm that you can see the linked billing account, its credits and budget alerts. [Manage billing account access](https://docs.cloud.google.com/billing/docs/how-to/grant-access-to-billing)

Granting Owner allows the teammate to create or delete resources, modify the runtime limit, grant access to others and incur usage billed to the linked account. Billing Account Administrator additionally allows changing billing settings, managing payment details from Cloud Billing, and altering the budget or linking other projects. The ₹27,000 budget sends alerts, and it does not impose a hard spending cap. Apply the billing role only if both collaborators intend to share those financial permissions. Both continue to use their separate Google identities.

## 5. Register the public SSH key (either project owner)

Either project owner can register the key in the console after the teammate accepts the invitation. The original owner can complete these steps before the teammate connects. Alternatively, the direct `gcloud compute ssh` command in step 8 can register the key automatically, so this manual step is optional for a co-owner.

1. Go to **Compute Engine → VM instances**, click `prima-bench` in `asia-south1-c`, and choose **Edit**.
2. Find **SSH keys** (under the security or access settings if collapsed) and click **Add item**.
   - The existing VM uses metadata-based SSH access. If OS Login is enabled, stop and check the access configuration with the owner before continuing, because OS Login ignores metadata keys.
   - Paste the complete line from the teammate's `.pub` file. Verify the final word is the agreed Linux username, for example `prima_teammate`.
   - Keep the owner's existing SSH keys in place and click **Save**. [Add keys to an existing VM](https://docs.cloud.google.com/compute/docs/connect/add-ssh-keys#add-ssh-keys-to-instance-metadata-after-vm-creation)
3. The project already has an IAP firewall rule that permits SSH to VMs tagged `prima-bench` from Google's IAP range. Leave that rule in place.
4. Metadata-managed SSH accounts can have root privileges through `sudo`. Give this access only to a trusted teammate. If regular Linux-user privileges are required, use [OS Login](https://docs.cloud.google.com/compute/docs/oslogin/set-up-oslogin) and plan the migration of existing logins separately.

## 6. Start the VM (either project owner)

1. In **Cloud Shell**, inspect the existing VM and its configured runtime before starting a session.

   ```bash
   gcloud compute instances describe prima-bench --project=prima-act-benchmarks --zone=asia-south1-c --format='yaml(status,machineType,scheduling.maxRunDuration,scheduling.instanceTerminationAction)'
   ```

2. Agree on the session duration and the benchmark batch with the other collaborator. The existing setup used a 30-minute automatic stop. If the VM is stopped (status `TERMINATED`), either project owner can start it when ready.

   ```bash
   gcloud compute instances start prima-bench --project=prima-act-benchmarks --zone=asia-south1-c
   ```

   If the VM is already `RUNNING`, skip the start command. If it reports a zone resource shortage, leave the existing VM and disk in place and retry later. Moving the VM to another zone requires a separate disk migration. See [runtime and resume instructions](google-cloud-benchmarks.md#26-resume-a-stopped-vm-if-setup-needs-another-session).
3. Tell the other collaborator when the VM is running and when the automatic stop is due. **To be done by the original owner for the first connection.** Send the SSH host key fingerprints printed by the following command **on the Ubuntu VM**, from the owner's existing SSH session.

   ```bash
   for key in /etc/ssh/ssh_host_*_key.pub; do
     ssh-keygen -lf "$key"
   done
   ```

## 7. Authenticate to Google Cloud (teammate)

1. After the owner has granted the IAM roles, open **local PowerShell** or your terminal and sign in using your own Google account.

   ```powershell
   gcloud auth login
   gcloud auth list
   gcloud config set project prima-act-benchmarks
   ```

   Check that the active email in `gcloud auth list` is the same email you provided to the owner. The account does not need its own cloud billing account for use of this existing project.
2. Verify that you can see the VM and that it is running.

   ```powershell
   gcloud compute instances describe prima-bench --project=prima-act-benchmarks --zone=asia-south1-c --format="value(status)"
   ```

   The expected status is `RUNNING`. If it says `TERMINATED`, you can start the VM using step 6. An authorization error means you should check that the ownership invitation was accepted and the role in step 4 is active.

## 8. Connect through IAP using your SSH key (teammate)

With project Owner access, the simplest connection is a single command from local PowerShell. Use the key generated in step 3. The Google Cloud CLI automatically manages SSH metadata and opens an IAP tunnel.

```powershell
gcloud compute ssh prima_teammate@prima-bench --project=prima-act-benchmarks --zone=asia-south1-c --tunnel-through-iap --ssh-key-file="$HOME\.ssh\prima-bench-teammate" --strict-host-key-checking=ask
```

On Linux or macOS, replace the key path with `"$HOME/.ssh/prima-bench-teammate"`. Compare the host key fingerprint with the one the original owner provided and enter your private key's passphrase when prompted. Once connected, continue to the verification commands in point 4 below. [Google Cloud SSH command](https://docs.cloud.google.com/sdk/gcloud/reference/compute/ssh)

For a manually registered key from step 5, the two-terminal method below is also available. It uses OpenSSH directly and keeps the IAP tunnel open for file transfers.

1. In the first **local PowerShell** window, open a tunnel from local port 2222 to the VM's SSH port 22.

   ```powershell
   gcloud compute start-iap-tunnel prima-bench 22 --project=prima-act-benchmarks --zone=asia-south1-c --local-host-port=127.0.0.1:2222
   ```

   Wait until the CLI reports that it is listening on port 2222. Keep this window open throughout the SSH session. [IAP tunnel command reference](https://docs.cloud.google.com/sdk/gcloud/reference/compute/start-iap-tunnel)
2. Open a **second local PowerShell** window. Connect using your private key, the Linux username in your public key, and the local tunnel port.

   ```powershell
   ssh -i "$HOME\.ssh\prima-bench-teammate" -o IdentitiesOnly=yes -p 2222 prima_teammate@127.0.0.1
   ```

   On Linux or macOS, run the same tunnel command in one terminal and the following SSH command in a second terminal.

   ```bash
   ssh -i ~/.ssh/prima-bench-teammate -o IdentitiesOnly=yes -p 2222 prima_teammate@127.0.0.1
   ```

3. On the first connection, SSH may ask you to trust the server's host key fingerprint. Compare it with one of the fingerprints sent by the owner in step 6 before accepting. Enter the passphrase of your private key when prompted.
4. Once connected, the prompt is inside Ubuntu on the VM. Verify the hostname, your username, the GPU and disk space.

   ```bash
   hostname
   whoami
   nvidia-smi
   df -h /
   ```

   Expect hostname `prima-bench.asia-south1-c.c.prima-act-benchmarks.internal`, user `prima_teammate`, and one NVIDIA L4. The two-terminal connection uses the public key the owner registered, so the teammate needs no permission to edit SSH metadata. [IAP and SSH permissions](https://docs.cloud.google.com/iap/docs/using-tcp-forwarding)

## 9. Use the existing benchmark setup (owner and teammate)

1. Agree on the repository revision, assigned benchmark batch, results directory, and which Linux account will execute the benchmarks. The original owner's existing setup is in `/home/prateek_k1762/prima-act`. The teammate's own home directory is separate, so `cd ~/prima-act` from the teammate account will work only if a checkout exists there.
2. If the owner authorizes reuse of the owner's Linux workspace, the trusted teammate may switch to that Linux account using `sudo`. This gives access to that account's files as well as the benchmark workspace. For an independent workspace, stay in the teammate account and follow steps 3.4–3.6 of the [benchmark guide](google-cloud-benchmarks.md).

   ```bash
   sudo -iu prateek_k1762
   cd ~/prima-act
   git rev-parse HEAD
   tmux new-session -A -s prima
   ```

   Coordinate with the owner before attaching to `prima`, since that tmux session may already contain a running job. Work sequentially to keep the single-GPU measurements comparable.
3. Restore the environment variables after a reboot using [step 3.7 of the benchmark guide](google-cloud-benchmarks.md#37-restore-the-environment-after-a-vm-stop-or-reboot). Continue from the last successful setup or benchmark step with the agreed revision. Use the existing run path for a continuation. Linux commands in the guide run in Bash, and the `.ps1` runner is for Windows.
4. A temporary SSH disconnect leaves tmux running. After a VM stop or reboot, reopen tmux and restore the shell variables before resuming. Files and completed results on the persistent disk are retained. A benchmark interrupted in memory must resume according to its checkpoint rules.

## 10. Transfer files through IAP (teammate)

Project owners can directly use `gcloud compute scp` from local PowerShell with the same SSH key. For example, upload inputs and download the results archive from the agreed path in your Linux home directory.

```powershell
gcloud compute scp .\inputs.json prima_teammate@prima-bench:~/inputs.json --project=prima-act-benchmarks --zone=asia-south1-c --tunnel-through-iap --ssh-key-file="$HOME\.ssh\prima-bench-teammate"
gcloud compute scp prima_teammate@prima-bench:~/prima-benchmark-results.tgz . --project=prima-act-benchmarks --zone=asia-south1-c --tunnel-through-iap --ssh-key-file="$HOME\.ssh\prima-bench-teammate"
Get-FileHash .\prima-benchmark-results.tgz -Algorithm SHA256
```

If you used the two-terminal connection from step 8, you can use ordinary SCP through that existing tunnel as follows instead.

1. Keep the first terminal's IAP tunnel running. From a separate **local PowerShell** window, upload a file from your current directory into your own Linux home directory.

   ```powershell
   scp -P 2222 -i "$HOME\.ssh\prima-bench-teammate" -o IdentitiesOnly=yes .\inputs.json prima_teammate@127.0.0.1:~/inputs.json
   ```

   Substitute the real filename. If working in the owner's workspace, coordinate with the owner over where to place the uploaded inputs.
2. To download a results archive that is readable by your Linux account, run the following from your local destination directory.

   ```powershell
   scp -P 2222 -i "$HOME\.ssh\prima-bench-teammate" -o IdentitiesOnly=yes prima_teammate@127.0.0.1:~/prima-benchmark-results.tgz .
   Get-FileHash .\prima-benchmark-results.tgz -Algorithm SHA256
   ```

   The owner or teammate must first create the archive in the agreed location and verify its SHA-256 hash on the VM using `sha256sum`. See [section 6 of the benchmark guide](google-cloud-benchmarks.md#6-audit-copy-and-shut-down).

## 11. Finish the session and revoke access when needed

1. **Teammate.** Save results and logs before the automatic stop. When done, run `exit` to close the SSH connection (also exit any Linux account you switched into). To detach from tmux without stopping its programs, press `Ctrl+B`, then `D`. If using the two-terminal method, close the separate tunnel with `Ctrl+C`.
2. **Either project owner.** After confirming that results and logs are saved and any intended jobs have finished, stop the VM from **Cloud Shell** if it has not stopped automatically.

   ```bash
   gcloud compute instances stop prima-bench --project=prima-act-benchmarks --zone=asia-south1-c
   ```

   The disk continues to incur storage charges while the VM is stopped. Resume it in the same zone for a future session. [Stop and restart a VM](https://docs.cloud.google.com/compute/docs/instances/stop-start-instance)
3. **To be done by the original owner.** When the teammate no longer needs access, remove their Owner role and any old Compute Viewer or IAP-secured Tunnel User grants. If billing-account administration was granted, remove the teammate's Billing Account Administrator role from the billing account separately. Remove the teammate's public keys from both VM and project SSH metadata, preserving the other users' keys. End active SSH sessions if access must be withdrawn immediately. Project ownership and Linux root privileges allow changes to IAM policies and local access, so also review any additional principals, keys and service accounts created while the teammate had access. [Google SSH access management](https://docs.cloud.google.com/compute/docs/connect/ssh-best-practices/login-access)

## 12. Common connection errors

| Error | What to check |
| --- | --- |
| `PERMISSION_DENIED` while describing the VM | Check the project Owner role, accepted ownership invitation and active Google account. |
| `403` or `not authorized` opening the IAP tunnel | Check that the project Owner role is active and includes IAP tunnel access, and that the teammate is using the invited Google account. |
| `400 ... resource ... is not ready` | Check whether the runtime limit stopped the VM or it is still booting. |
| `Permission denied (publickey)` | Verify the key filename, the username and the public key entry in VM metadata. |
| Local port 2222 already in use | Choose a different unused port, for example 2223, in both the tunnel and SSH/SCP commands. |
| Host key changed | Ask the owner to verify the current VM's host-key fingerprint before trusting the changed key. |
| `ZONE_RESOURCE_POOL_EXHAUSTED` when the owner starts the VM | The zone lacks capacity temporarily. Retry the existing instance later. |

See [Google Cloud benchmark guide](google-cloud-benchmarks.md) for installation and benchmark execution, and [credits and storage](google-cloud-benchmark-credits-and-storage.md) for billing context.
