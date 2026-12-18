# Run PRIMA-ACT benchmarks on Google Cloud

Run the research campaign on one standard Compute Engine G2 VM with an NVIDIA L4. Start with the model check and B02 cold pilot, then use the measured runtime to decide how much of the campaign fits. The complete campaign can take days. This guide follows the research campaign’s stages. [Research campaign](benchmarks.md) · [Five-hour Windows development run](quick-benchmarks.md)

## 1. Check your credit and set the ₹27,000 budget

1. In Google Cloud Console, create a dedicated project named **PRIMA-ACT Benchmarks**. Copy its unique **Project ID**. In **Billing → My projects**, verify the project is linked to the paid billing account that shows your welcome credit. [Link a project to Cloud Billing](https://docs.cloud.google.com/billing/docs/how-to/modify-project)
2. On the linked account, open **Billing → Credits** and use the displayed **Remaining value**, **End date**, and **Scope** for planning. The billing reply for this plan confirmed coverage for the on-demand Mumbai G2 VM and L4, zonal balanced disk, ephemeral IPv4, and IAP downloads to India. It also confirmed ₹0 GST when credits fully offset usage. After the first session, stop the VM and check **Billing → Reports**, filtered to the benchmark project and grouped by **SKU**, with **Promotions** included. Allow usage to post and verify the credits applied before extending the run. [Credit details](https://docs.cloud.google.com/billing/docs/how-to/resolve-issues#view-promotional-credits-applied-to-your-account) · [Billing reports](https://docs.cloud.google.com/billing/docs/how-to/reports) · [SKU and storage details](google-cloud-benchmark-credits-and-storage.md)
3. Open **Billing → Budgets & alerts → Create budget**. Name it **PRIMA-ACT ₹27,000**. Under **Scope**, select only the benchmark project and leave all services selected so disk, IP, and transfer costs count. Use **Custom date range** starting before the first resource is created, with **No end date**, to track the entire experiment across months. Under **Savings**, clear **Promotions** so welcome credits cannot hide usage from the alert. Clear the other savings options too if you want to track list-price usage before all discounts. [Budget scope and savings filters](https://docs.cloud.google.com/billing/docs/how-to/budgets)
4. Choose **Specified amount** and enter **27000** on an INR billing account. The budget uses your billing account’s currency, so verify the currency before entering the number. Add **Actual** thresholds at **50%, 75%, 90%, and 100%**. Keep billing admin/user email alerts enabled and save with **Finish**. If your payment profile is billed in a different currency, enter the intended rupee equivalent in that currency. [Budget amount and notifications](https://docs.cloud.google.com/billing/docs/how-to/budgets) · [Supported billing currencies](https://docs.cloud.google.com/billing/docs/resources/currency)
5. **The ₹27,000 budget sends alerts. Compute Engine has no native rupee-denominated spend cap.** Alerts and billing data can lag. Use a VM time limit and leave credit for disk retention, export, and charges yet to post. Finish cleanup before the credit expires. If an automated cutoff is useful, a budget Pub/Sub notification can trigger a VM stop at an earlier threshold. Disk charges continue after a stop. [Spend-cap eligibility](https://docs.cloud.google.com/billing/docs/how-to/budgets-spend-caps) · [Stop resources on budget notifications](https://docs.cloud.google.com/billing/docs/how-to/control-usage) · [Stopped VM billing](https://docs.cloud.google.com/compute/docs/instances/suspend-stop-reset-instances-overview)

Estimate credit use for the **whole G2 VM** with its bundled L4, one 100 GiB balanced boot disk, an ephemeral external IPv4 address, and the results download. Use the live remaining credit and stay within the planned ₹27,000 budget. When setting a batch’s duration, leave room for usage yet to post, disk retention, and export. Count setup and idle time as well as benchmark time. [Pricing Calculator](https://cloud.google.com/products/calculator/) · [Billing account Pricing table](https://docs.cloud.google.com/billing/docs/how-to/pricing-table)

## 2. Request quota and create the VM

Use one standard on-demand `g2-standard-8` in Mumbai for your assigned half of the campaign. It has 8 vCPUs, 32 GiB RAM, and one NVIDIA L4 with 24 GiB VRAM. Start in zone `asia-south1-a` with a 100 GiB zonal balanced boot disk and a two-hour automatic stop. The pinned model profile uses the L4 for the reader and the CPU for the encoder, reranker, and verifier. Keep the VM type fixed across timed runs. [G2 machine specs](https://docs.cloud.google.com/compute/docs/accelerator-optimized-machines#g2-machine-series) · [GPU locations](https://docs.cloud.google.com/compute/docs/regions-zones/gpu-regions-zones)

### 2.1 Select the project and enable the APIs

1. **Google Cloud Console.** Select the benchmark project from the top project picker. Use the **Project ID** from step 1 when a command asks for `PROJECT_ID`.
2. **Cloud Shell.** Click **Activate Cloud Shell** in the console toolbar. If it asks to authorize Google Cloud CLI access, click **Authorize**. Paste the block below after replacing the project ID. The active account shown by the first command should be the Google account you use for this project. [Start Cloud Shell](https://docs.cloud.google.com/shell/docs/using-cloud-shell)

   ```bash
   PROJECT_ID='replace-with-your-project-id'
   REGION=asia-south1
   ZONE=asia-south1-a
   VM=prima-bench

   gcloud auth list --filter='status:ACTIVE' --format='value(account)'
   gcloud projects describe "$PROJECT_ID" --format='value(projectId)'
   gcloud services enable compute.googleapis.com iap.googleapis.com --project="$PROJECT_ID"
   ```

3. Keep this Cloud Shell tab open. These variables are local to the shell. If you open a new Cloud Shell later, set them again and use the zone where you actually created the VM. Cloud Shell runs the Google Cloud commands. After SSH connects, the prompt is on the Ubuntu VM.

### 2.2 Check and request quota

1. **Google Cloud Console.** Open **IAM & Admin → Quotas & System Limits**, select the benchmark project, and filter **Service** to **Compute Engine API**. Clear any region filter and search for **GPUs (all regions)**. If several rows match, use the **Metric** column to find `compute.googleapis.com/gpus_all_regions` and the **Limit name** `GPUS-ALL-REGIONS-per-project`. Check the **Value** or **Current value** for each quota below. **Current usage percentage** shows how much quota you use. A global limit of `0` blocks GPU creation everywhere, even with unused regional quota. [Compute Engine allocation quotas](https://docs.cloud.google.com/compute/resource-usage#gpu_quota) · [Find quota metrics and limits](https://docs.cloud.google.com/docs/quotas/view-manage)

   | Quota to look for | Available capacity needed |
   | --- | --- |
   | **GPUs (all regions)** | 1 GPU globally |
   | **Standard NVIDIA L4** for G2, listed as `GPU_FAMILY:NVIDIA_L4` in Google’s quota documentation | 1 L4 in region `asia-south1`. The **Committed NVIDIA L4 GPUs** row is for committed use. |
   | vCPU quota that applies to G2, and **CPUs (All Regions)** if present | 8 vCPUs in Mumbai and 8 under the global limit if it applies |

2. For any insufficient quota, select the relevant row and click **Edit**. For an unused global GPU quota with a limit of `0`, enter **1** as the new value. Check the standard L4 row separately and request **1** in Mumbai if its limit is also `0`. If the dialog offers **Apply for higher quota**, select it and fill in the description and contact details. For the description, use *One standard on-demand g2-standard-8 with one L4 in Mumbai for a short PRIMA-ACT benchmark campaign*. Click **Done**, then **Submit request**. Check **Increase Requests** for approval and retry VM creation once the required limits are available. [Request a quota adjustment](https://docs.cloud.google.com/docs/quotas/view-manage)

### 2.3 Set up SSH access through IAP

1. **Google Cloud Console.** In the benchmark project, open **IAM & Admin → IAM**. If the account from step 2.1 lacks tunnel access, click **Grant access**, enter its Google email, select **IAP-secured Tunnel User** (`roles/iap.tunnelResourceAccessor`), and save. The account also needs Compute Engine SSH permissions. For projects using OS Login, use **Compute OS Admin Login** (`roles/compute.osAdminLogin`) so the operator can run `sudo`. For metadata-based SSH, the account needs permission to add its SSH key to project or instance metadata. [IAP permissions](https://docs.cloud.google.com/iap/docs/using-tcp-forwarding) · [OS Login roles](https://docs.cloud.google.com/compute/docs/oslogin/set-up-oslogin)
2. **Cloud Shell.** Run these commands once in order. They create a dedicated VPC, a Mumbai subnet, and a firewall rule that allows TCP 22 only from IAP’s IP range for VMs tagged `prima-bench`. The VM will use an ephemeral external IPv4 address for outbound package, model, and dataset downloads. [IAP firewall setup](https://docs.cloud.google.com/iap/docs/using-tcp-forwarding)

   ```bash
   gcloud compute networks create prima-bench-net \
     --project="$PROJECT_ID" --subnet-mode=custom

   gcloud compute networks subnets create prima-bench-subnet \
     --project="$PROJECT_ID" --network=prima-bench-net --region="$REGION" \
     --range=10.42.0.0/24

   gcloud compute firewall-rules create prima-bench-iap-ssh \
     --project="$PROJECT_ID" --network=prima-bench-net --direction=INGRESS \
     --allow=tcp:22 --source-ranges=35.235.240.0/20 --target-tags=prima-bench
   ```

### 2.4 Create the VM and verify its settings

1. **Cloud Shell.** Resolve the current stock Ubuntu 24.04 LTS image to a specific name. Save that name and the zone with your run notes. Continue when the command prints an image name. [Ubuntu images](https://docs.cloud.google.com/compute/docs/images/os-details)

   ```bash
   IMAGE_PROJECT=ubuntu-os-cloud
   IMAGE="$(gcloud compute images describe-from-family ubuntu-2404-lts-amd64 \
     --project="$IMAGE_PROJECT" --format='value(name)')"
   printf '%s\n' "$IMAGE"
   ```

2. Run the creation command when you are ready to begin setup. The VM starts immediately, and setup time counts toward the two-hour limit. G2 includes its L4. The command creates the boot disk, assigns an ephemeral Premium Tier IPv4 address, and schedules a stop that preserves the disk. [Create a G2 VM](https://docs.cloud.google.com/compute/docs/gpus/create-gpu-vm-g-series) · [VM runtime limits](https://docs.cloud.google.com/compute/docs/instances/limit-vm-runtime)

   ```bash
   SESSION_LIMIT=2h
   gcloud compute instances create "$VM" \
     --project="$PROJECT_ID" --zone="$ZONE" --machine-type=g2-standard-8 \
     --provisioning-model=STANDARD --maintenance-policy=TERMINATE \
     --no-restart-on-failure --reservation-affinity=none \
     --image="$IMAGE" --image-project="$IMAGE_PROJECT" \
     --boot-disk-type=pd-balanced --boot-disk-size=100GB \
     --subnet=prima-bench-subnet --network-tier=PREMIUM \
     --tags=prima-bench --no-service-account --no-scopes \
     --max-run-duration="$SESSION_LIMIT" --instance-termination-action=STOP
   ```

3. Verify that the VM is `RUNNING` and the output shows `g2-standard-8`, the intended zone, an ephemeral external IP, and the runtime limit with action `STOP`. Check that the boot disk shows `autoDelete: true` and that the disk details show `pd-balanced` and a size of 100 GiB. Auto-delete removes the boot disk when you delete the VM after exporting the results.

   ```bash
   gcloud compute instances describe "$VM" --project="$PROJECT_ID" --zone="$ZONE" \
     --format='yaml(status,zone,machineType,disks,networkInterfaces,scheduling)'
   gcloud compute disks describe "$VM" --project="$PROJECT_ID" --zone="$ZONE" \
     --format='yaml(name,type,sizeGb)'
   ```

4. If creation fails with a **quota** error, check the quota named in the error in step 2.2. If it fails with a **zone capacity** error, check **Compute Engine → VM instances** for `prima-bench` before retrying. If it was never created, set `ZONE=asia-south1-b` or `ZONE=asia-south1-c` and retry with the same Mumbai subnet and machine type. Keep using the successful zone in every later command. [Troubleshoot VM capacity](https://docs.cloud.google.com/compute/docs/troubleshooting/troubleshooting-resource-availability) · [GPU locations](https://docs.cloud.google.com/compute/docs/regions-zones/gpu-regions-zones)

### 2.5 Connect to Ubuntu

1. **Cloud Shell.** Connect through the IAP tunnel. On first use, the CLI may prompt to create a local SSH key. Follow the prompt. [SSH through IAP](https://docs.cloud.google.com/iap/docs/using-tcp-forwarding)

   ```bash
   gcloud compute ssh "$VM" --project="$PROJECT_ID" --zone="$ZONE" --tunnel-through-iap
   ```

2. **Ubuntu VM.** Once connected, run `hostname` and `whoami`. The hostname should identify `prima-bench`. Save the username for file transfers from Windows. Continue with section 3 from this SSH prompt.
3. If SSH fails, run the same command **in Cloud Shell** with `--troubleshoot` added. Check VM status first, then the IAP role, the TCP 22 firewall rule and matching target tag, and SSH permissions. [SSH troubleshooting](https://docs.cloud.google.com/sdk/gcloud/reference/compute/ssh#--troubleshoot)

### 2.6 Resume a stopped VM if setup needs another session

1. **Cloud Shell.** Run the following when you are ready to use another two-hour session, then reconnect using step 2.5. The duration resets on start. Ubuntu’s disk files survive a stop. The disk continues to accrue usage while the VM is stopped. [VM runtime limits](https://docs.cloud.google.com/compute/docs/instances/limit-vm-runtime) · [Stopped VM billing](https://docs.cloud.google.com/compute/docs/instances/suspend-stop-reset-instances-overview)

   ```bash
   gcloud compute instances start "$VM" --project="$PROJECT_ID" --zone="$ZONE"
   ```

2. To change the duration for a later planned batch, set it **while the VM is stopped**, then start the VM. The example below sets a four-hour duration. [Update a VM time limit](https://docs.cloud.google.com/compute/docs/instances/limit-vm-runtime#update_the_time_limit_for_a_vm)

   ```bash
   gcloud compute instances set-scheduling "$VM" --project="$PROJECT_ID" --zone="$ZONE" \
     --max-run-duration=4h --instance-termination-action=STOP
   ```

## 3. Install the benchmark environment on Ubuntu

### 3.1 Prepare the revision on Windows

1. **Windows PowerShell.** From your local `prima-act` checkout, copy the commit SHA printed below. Use the same SHA for the GPU campaign and any B00/B01 fixtures. Ensure any local changes you intend to run are included in that commit. [Campaign and fixture commands](benchmarks.md) · [Windows fixture verification](fixture.md#windows-verification)

   ```powershell
   git status --short
   git rev-parse HEAD
   ```

2. Install the **Google Cloud CLI for Windows** and run `gcloud init` in PowerShell if you will upload a Git bundle or download the results from this machine. Sign in with the account that has IAP access and select the benchmark project. This can be done before starting the VM. [Install the Google Cloud CLI](https://docs.cloud.google.com/sdk/docs/install-sdk)

### 3.2 Install the Linux tools and NVIDIA driver

1. **Ubuntu VM over SSH.** Install the compiler, Git, curl, system Python, and tmux. The Google driver installer uses the system `python3`. The benchmark installs its own two Python versions in step 3.5.

   ```bash
   sudo apt-get update
   sudo apt-get install -y build-essential ca-certificates curl git python3 tmux
   ```

2. Download and run Google’s driver installer on the VM. The model worker installs a PyTorch wheel with the CUDA user-space libraries it needs. [Google GPU driver installation](https://docs.cloud.google.com/compute/docs/gpus/install-drivers-gpu) · [PyTorch CUDA wheels](https://pytorch.org/get-started/previous-versions/)

   ```bash
   curl -fL https://storage.googleapis.com/compute-gpu-installation-us/installer/latest/cuda_installer.pyz \
     -o "$HOME/cuda_installer.pyz"
   sudo python3 "$HOME/cuda_installer.pyz" install_driver \
     --installation-mode=repo --installation-branch=prod
   ```

3. If the installer itself reboots the VM partway through, reconnect from **Cloud Shell** using step 2.5 and rerun the `sudo python3 ... install_driver` command with the same flags. If the installer reports a DKMS build error, read the `make.log` path printed in the error to find the compiler failure before retrying. Wait for the install command to finish successfully before running `sudo reboot` on the **VM**. The reboot closes SSH. Wait for Ubuntu to boot, then reconnect using step 2.5. [Troubleshoot GPU drivers](https://docs.cloud.google.com/compute/docs/troubleshooting/troubleshooting-gpus)

#### Recover from `dma_buf_move_notify` on `7.0.0-1021-gcp`

Use this recovery if `uname -r` reports `7.0.0-1021-gcp` and `make.log` reports an implicit declaration of `dma_buf_move_notify` while installing NVIDIA `620.70.10`. The driver source and the kernel's DMA-BUF interface are incompatible. Ubuntu publishes a prebuilt open NVIDIA module for this kernel, built with driver `580.196.07`. [NVIDIA issue #1465](https://github.com/NVIDIA/open-gpu-kernel-modules/issues/1465) · [Ubuntu package metadata](https://www.ubuntuupdates.org/listfile_data/3718463)

1. On the **VM**, refresh the package lists and preview replacing the failed NVIDIA packages with the prebuilt module and its matching user-space tools. The exact versions keep APT from selecting newer dependencies from the NVIDIA CUDA repository. `-s` simulates the transaction.

   ```bash
   sudo apt-get update
   driver_version=580.196.07-0ubuntu0.24.04.1
   sudo apt-get -s install --no-install-recommends \
     linux-modules-nvidia-580-open-7.0.0-1021-gcp \
     "nvidia-headless-no-dkms-580-open=$driver_version" "nvidia-utils-580=$driver_version" \
     "nvidia-kernel-common-580=$driver_version" "nvidia-kernel-source-580-open=$driver_version" \
     "libnvidia-compute-580=$driver_version" "nvidia-compute-utils-580=$driver_version" \
     "libnvidia-cfg1-580=$driver_version" "nvidia-firmware-580-580.196.07=$driver_version" \
     nvidia-driver-open- nvidia-dkms-open- libnvidia-compute- libnvidia-cfg1- \
     nvidia-kernel-common- nvidia-persistenced- nvidia-firmware-
   ```

2. If the preview succeeds, shows the prebuilt module and the Ubuntu `580.196.07` packages, and only removes old NVIDIA driver packages, repeat the install command without `-s`. Review the transaction at the APT prompt before accepting. If APT reports a missing version or an unresolved dependency, stop at the preview and save its output.
3. Once APT finishes successfully, run `sudo reboot`, reconnect using step 2.5, and verify the L4 in step 3.3.

### 3.3 Verify the driver and open a persistent shell

1. **Ubuntu VM.** Run `nvidia-smi` and check that it shows one **NVIDIA L4**, roughly **24 GiB** of GPU memory, and a driver version. Resolve driver errors before installing the model worker. [Verify GPU drivers](https://docs.cloud.google.com/compute/docs/gpus/install-drivers-gpu)

   ```bash
   nvidia-smi
   tmux new-session -A -s prima
   ```

2. Run the remaining Ubuntu commands in that tmux session. If SSH disconnects, reconnect and use `tmux new-session -A -s prima` again to attach. A VM stop or reboot ends tmux and running jobs. Step 3.7 shows how to restore your shell afterward.

### 3.4 Put the exact repository revision on the VM

1. **Ubuntu VM.** If the VM can access the repository and the SHA is pushed, use this block. Replace the placeholder with the SHA from step 3.1.

   ```bash
   REV='replace-with-the-commit-sha'
   cd "$HOME"
   git clone https://github.com/yuvnahr/prima-act.git prima-act
   cd "$HOME/prima-act"
   git checkout --detach "$REV"
   git rev-parse HEAD
   ```

2. If the repository requires credentials or the chosen commit exists only locally, transfer a Git bundle instead. **Windows PowerShell**, from the same checkout, substitute the project ID, actual VM zone, and Linux username from step 2.5. [Transfer files to Linux VMs](https://docs.cloud.google.com/compute/docs/instances/transfer-files)

   ```powershell
   $projectId = 'replace-with-your-project-id'
   $zone = 'asia-south1-a'
   $vmUser = 'replace-with-the-ubuntu-username'
   git bundle create prima-act.bundle HEAD
   gcloud compute scp .\prima-act.bundle "${vmUser}@prima-bench:~/prima-act.bundle" --project=$projectId --zone=$zone --tunnel-through-iap
   ```

   **Ubuntu VM**, in a fresh checkout directory, import the bundle.

   ```bash
   cd "$HOME"
   git init prima-act
   cd "$HOME/prima-act"
   git fetch "$HOME/prima-act.bundle" HEAD
   git checkout --detach FETCH_HEAD
   git rev-parse HEAD
   ```

3. Confirm the printed SHA matches the Windows SHA before continuing. A commit that was never pushed must come from the bundle. Keep the Ubuntu checkout at `~/prima-act` for the paths below.

### 3.5 Create the two Python environments

1. **Ubuntu VM**, inside `~/prima-act`. Create the two environments once. The controller uses **CPython 3.14** for the benchmark CLI, dataset preparation, and tests. The model worker uses **CPython 3.10** for PyTorch and model inference. [Benchmark Python requirements](../pyproject.toml) · [Install Python with uv](https://docs.astral.sh/uv/concepts/python-versions/)

   ```bash
   cd "$HOME/prima-act"
   curl -LsSf https://astral.sh/uv/install.sh | sh
   "$HOME/.local/bin/uv" python install 3.14 3.10
   "$HOME/.local/bin/uv" venv --python 3.14 --seed .venv
   "$HOME/.local/bin/uv" venv --python 3.10 --seed .model-venv

   PY="$PWD/.venv/bin/python"
   WORKER="$PWD/.model-venv/bin/python"
   export PATH="$PWD/.venv/bin:$PATH"
   "$PY" --version
   "$WORKER" --version
   ```

2. Confirm the versions are **3.14.x** and **3.10.x**, respectively. Install the controller’s pinned dependencies. The lock file installs CMake and Ninja, and the editable install exposes the benchmark CLI from this checkout.

   ```bash
   "$PY" -m pip install -r requirements-dev.txt
   "$PY" -m pip install --no-build-isolation -e '.[test,data,report]'
   "$PY" -m pip check
   ```

3. Install the pinned CUDA worker dependencies. The final command should print PyTorch’s version, its CUDA runtime version, and the L4 device name. It fails if the worker cannot allocate a CUDA tensor.

   ```bash
   "$WORKER" -m pip install 'pip==26.2.1'
   "$WORKER" -m pip install 'torch==2.9.1+cu126' \
     --index-url https://download.pytorch.org/whl/cu126 --extra-index-url https://pypi.org/simple
   "$WORKER" -m pip install 'transformers==4.57.6' 'accelerate==1.12.0' \
     'bitsandbytes==0.49.2' 'sentencepiece==0.2.1'
   "$WORKER" -m pip check
   "$WORKER" -c 'import torch; assert torch.cuda.is_available(); torch.zeros(1, device="cuda"); print(torch.__version__, torch.version.cuda, torch.cuda.get_device_name(0))'
   ```

### 3.6 Build and test the Linux native library

1. **Ubuntu VM**, from the checkout root, build the shared library with CMake and Ninja. The benchmarks load the resulting `.so` through `PRIMA_NATIVE_LIBRARY`. [Native build configuration](../native/CMakeLists.txt)

   ```bash
   cmake -S native -B build -G Ninja -DCMAKE_BUILD_TYPE=Release \
     -DCMAKE_CXX_COMPILER=g++ -DPython3_EXECUTABLE="$PY"
   cmake --build build --parallel 4
   export PRIMA_NATIVE_LIBRARY="$PWD/build/libprima_act_native.so"
   test -s "$PRIMA_NATIVE_LIBRARY"
   ```

2. Run the native and Python tests, check source provenance, and confirm the benchmark CLI lists its commands. Complete these checks before starting the model and dataset downloads in section 4.

   ```bash
   ctest --test-dir build --output-on-failure
   "$PY" -m pytest -q
   "$PY" tools/check_sources.py
   "$PY" -m prima_act.benchmarks --help
   ```

3. If your campaign needs the official B00/B01 clean-export and independent evaluation receipts, generate them on **Windows** for the same commit and keep the receipts with the campaign evidence. That verifier uses Windows venv and DLL paths. The commands above verify the Linux build used on the VM. [B00/B01 console commands](fixture.md#windows-verification) · [Fixture verifier](../tools/verify_fixture.py)

### 3.7 Restore the environment after a VM stop or reboot

1. **Cloud Shell.** Start the VM if it is stopped, then reconnect using steps 2.6 and 2.5. **Ubuntu VM.** Reopen tmux if needed, then restore these variables from the repo root. The installed environments and native build are on the boot disk.

   ```bash
   cd "$HOME/prima-act"
   PY="$PWD/.venv/bin/python"
   WORKER="$PWD/.model-venv/bin/python"
   export PATH="$PWD/.venv/bin:$PATH"
   export PRIMA_NATIVE_LIBRARY="$PWD/build/libprima_act_native.so"
   ```

2. Resume from the last setup step that finished successfully. Once the checks in step 3.6 pass, continue to section 4 in the same Ubuntu shell. If you already started a benchmark run, restore its existing `RUN` path when you set the section 4 variables.

## 4. Prepare inputs and measure the first batch

The commands below run from the VM checkout in Bash. Keep the same `RUN` for a continuation. When reconnecting after a VM restart, restore `PY`, `WORKER`, `PATH`, `PRIMA_NATIVE_LIBRARY`, and the following variables, using the existing run path in place of the timestamp. The repository fetches public datasets and models from pinned sources and runs inference locally. Upload your study’s exposure registry and independent labels into `datasets/` before preparing the split. If the exposure registry is unavailable, this example marks all five entries unknown, which blocks a standard freeze. [Campaign data and gates](benchmarks.md)

```bash
set -o pipefail
RUN="$PWD/runs/cloud/$(date -u +%Y%m%dT%H%M%SZ)"
DATA="$PWD/datasets"
BENCH=("$PY" -m prima_act.benchmarks)
MODEL=(--worker-python "$WORKER" --models "$DATA/models/models-cuda.json" \
  --device cuda --library "$PRIMA_NATIVE_LIBRARY")
mkdir -p "$RUN/logs" "$RUN/inputs" "$DATA"
git rev-parse HEAD > "$RUN/git-revision.txt"
nvidia-smi > "$RUN/logs/nvidia-smi.txt"
"$PY" -m pip freeze > "$RUN/logs/controller-packages.txt"
"$WORKER" -m pip freeze > "$RUN/logs/worker-packages.txt"
df -h .

"${BENCH[@]}" datasets --root "$DATA"
"${BENCH[@]}" datasets --root "$DATA" --verify-only
if [[ ! -f "$DATA/exposure.json" ]]; then
  cat > "$DATA/exposure.json" <<'JSON'
{"release_fresh":null,"prefix_risk":null,"exact_diagnostics":null,"temporal_confirm":null,"prima_act":null}
JSON
fi
"${BENCH[@]}" prepare-wiki --raw "$DATA/wikifactdiff/legacy.parquet" \
  --release bb17ffbff7b2d28e4cd12e251af3db50d7fa18ea \
  --exposure "$DATA/exposure.json" --out "$DATA/prepared/wikifactdiff" --cache \
  | tee "$RUN/logs/Prepare.stdout.log"
PREPARED="$("$PY" -c 'import json,sys; print(json.load(open(sys.argv[1]))["prepared"])' \
  "$RUN/logs/Prepare.stdout.log")"

"${BENCH[@]}" models --root "$DATA/models" --device cuda
"${BENCH[@]}" check-models --prepared "$PREPARED" --out "$RUN/ModelCheck" "${MODEL[@]}" \
  | tee "$RUN/logs/ModelCheck.stdout.log"
"${BENCH[@]}" pilot --prepared "$PREPARED" --out "$RUN/B02" --cold-only "${MODEL[@]}"
"${BENCH[@]}" audit-pilot --run "$RUN/B02" | tee "$RUN/logs/B02-Cold-Audit.stdout.log"
```

Check `ModelCheck.stdout.log` for `model_callbacks_verified` and positive `peak_gpu_bytes`, and keep `ModelCheck/receipt.json` with the trace and CUDA timing. The cold pilot covers 32 offers and gives an initial cost and memory measurement. Keep the Git revision, native library, model manifest, prepared data, and host comparable before resuming. Once you have a full pilot, use the warm capacity and the registered grid size to improve the cost estimate. Use VM wall-clock hours for billing and the benchmark’s CUDA stream intervals for the research metric. If the first session runs out during downloads or setup, use the retained caches and repeat the interrupted step in the next budgeted session. [Pilot and checkpoint rules](benchmarks.md#data-and-development-timing)

## 5. Run the campaign in budgeted batches

Run each stage separately and retain its exit status and logs. Audit B02, the 512-group calibration, and the B03 race gate before freeze. Keep completed B02 blocks and sealed primary cells when resuming. Interrupted cells are preserved and replayed as whole cells. Run B03 on the cloud benchmark host so its live stress evidence describes that environment.

```bash
"${BENCH[@]}" pilot --prepared "$PREPARED" --out "$RUN/B02" "${MODEL[@]}"
"${BENCH[@]}" audit-pilot --run "$RUN/B02" --require-full | tee "$RUN/logs/B02-Audit.stdout.log"
"${BENCH[@]}" calibrate --prepared "$PREPARED" --out "$RUN/Calibration" "${MODEL[@]}"
"${BENCH[@]}" audit-calibration --run "$RUN/Calibration" | tee "$RUN/logs/Calibration-Audit.stdout.log"
"${BENCH[@]}" race --out "$RUN/B03"
```

For B04–B06, `MATCHED` is the frozen `primary.fixed` policy if already registered, or `fixed64` for the pre-registration component pass, as in the Windows runner. Add `--exposure "$DATA/labels/hotpot-exposure.json"` to HotpotQA and `--natural "$DATA/labels/correction-natural.json"` to correction when you have the corresponding inputs.

```bash
MATCHED=fixed64
for dataset in scifact nfcorpus fiqa; do
  "${BENCH[@]}" beir --name "$dataset" --dataset "$DATA/beir/$dataset.zip" \
    --matched "$MATCHED" --out "$RUN/B04/$dataset" "${MODEL[@]}" || break
done
"${BENCH[@]}" hotpot --dataset "$DATA/hotpotqa/dev-distractor.json" \
  --out "$RUN/B05" "${MODEL[@]}"
"${BENCH[@]}" musique --dataset-root "$DATA" --out "$RUN/B05-MuSiQue" "${MODEL[@]}"
"${BENCH[@]}" correction --prepared "$PREPARED" --out "$RUN/B06" "${MODEL[@]}"
```

Before any held-out run, review the timing, projected power, calibration, exposure coverage, and estimated cost. Then freeze with the real study ID and operator name. The default sample size is 1,024. Use `--estimation-only` only if you have explicitly chosen an estimation-only study. The gate still requires the appropriate audited inputs. For B11 portability, prepare an alternate manifest and pass it to both freeze and B11 as shown. To include B12, supply the independent natural trace inputs to freeze with `--natural-public "$DATA/natural/public.json" --natural-truth "$DATA/natural/truth.json"`. [Registration and data requirements](benchmarks.md#transfer-load-and-freeze) · [Natural trace requirements](benchmarks.md#windows-run-and-release-packet)

```bash
STUDY='replace-with-your-study-id'
APPROVED_BY='replace-with-the-operator-name'
REGISTRATION="$RUN/inputs/registration.json"
"${BENCH[@]}" models --root "$DATA/models" --device cuda --alternate
ALTERNATE="$DATA/models/models-cuda-alternate.json"
"${BENCH[@]}" freeze --prepared "$PREPARED" --pilot "$RUN/B02" \
  --calibration "$RUN/Calibration/receipt.json" --race-gate "$RUN/B03/receipt.json" \
  --study "$STUDY" --approved-by "$APPROVED_BY" --out "$REGISTRATION" \
  --alternate-models "$ALTERNATE"
```

Run the following only once the registration is frozen. The VersionQA examples match the sequential runner’s 100-row count per domain. Add `--annotations` for each available independent label file, `--versionrag-results` for each available pinned upstream artifact, and `--exposure` to LongMemEval if its registry is available. B12 is optional and needs both frozen trace files. Add `--source-manifest "$DATA/natural/capture/source-manifest.json"` if using the repository’s Wikimedia collector and attribution manifest. Keep independent truth files out of serving inputs. [Transfer, annotation, and report contracts](benchmarks.md)

```bash
"${BENCH[@]}" primary --prepared "$PREPARED" --registration "$REGISTRATION" \
  --out "$RUN/B07" "${MODEL[@]}"
"${BENCH[@]}" versionqa --dataset "$DATA/versionqa-software" --count 100 \
  --registration "$REGISTRATION" --out "$RUN/B08a-Software" "${MODEL[@]}"
"${BENCH[@]}" versionqa --dataset "$DATA/versionqa-legal" --legal --count 100 \
  --registration "$REGISTRATION" --out "$RUN/B08a-Legal" "${MODEL[@]}"
"${BENCH[@]}" history --dataset "$DATA/longmemeval/s.json" \
  --oracle "$DATA/longmemeval/oracle.json" --registration "$REGISTRATION" \
  --out "$RUN/B08b" "${MODEL[@]}"
for card in B09 B10; do
  "${BENCH[@]}" secondary --card "$card" --prepared "$PREPARED" \
    --registration "$REGISTRATION" --out "$RUN/$card" "${MODEL[@]}" || break
done
"${BENCH[@]}" secondary --card B11 --prepared "$PREPARED" \
  --registration "$REGISTRATION" --alternate-models "$ALTERNATE" \
  --out "$RUN/B11" "${MODEL[@]}"
# Run B12 only if it was pinned at freeze.
"${BENCH[@]}" natural --public "$DATA/natural/public.json" --truth "$DATA/natural/truth.json" \
  --registration "$REGISTRATION" --out "$RUN/B12" "${MODEL[@]}"
```

## 6. Audit, copy, and shut down

- **Campaign report.** Individual Linux CLI commands produce stage receipts and cell files. The combined `report` command also needs a run-level `matrix.json`. Populate it yourself or have Codex record it during the run using the example below and the Windows runner’s receipt format. Archive external receipts (including B00/B01), the prepared census, and registration under the run. When the matrix exists, run `"${BENCH[@]}" report --run "$RUN" --out "$RUN/report" --registration "$REGISTRATION"` with a fresh report directory. Offline audit and report work can run later on a workstation with the controller environment. [Windows runner’s receipt format](../Run-Benchmarks.ps1) · [Report validation](../src/prima_act/benchmarks/report.py)
- **Copy the evidence before deletion.** Keep the whole run directory, including partial cells, logs, inputs, and receipts. Also preserve the operator-supplied labels and prepared input receipts you used, subject to their access requirements. On the VM, from the repo root, create an archive with `tar -czf "$HOME/prima-benchmark-results.tgz" -C "$(dirname "$RUN")" "$(basename "$RUN")"` and run `sha256sum "$HOME/prima-benchmark-results.tgz"`. From your workstation with the Google Cloud CLI initialized, run `gcloud compute scp --tunnel-through-iap --project=PROJECT_ID --zone=ZONE SSH_USER@prima-bench:prima-benchmark-results.tgz .`. Substitute the project, zone, and the VM username printed by `whoami` in the session that wrote the archive. Compare the downloaded SHA-256 with `Get-FileHash .\prima-benchmark-results.tgz -Algorithm SHA256` in PowerShell and check that the archive opens. [Install the Google Cloud CLI](https://docs.cloud.google.com/sdk/docs/install-sdk) · [Transfer files](https://docs.cloud.google.com/compute/docs/instances/transfer-files)
- **Stop between batches and delete when finished.** From Cloud Shell, run `gcloud compute instances stop "$VM" --project="$PROJECT_ID" --zone="$ZONE"` and verify the instance is `TERMINATED`. Disk charges continue while the VM is stopped. After the archive is verified and you no longer need the VM, delete it with `gcloud compute instances delete "$VM" --project="$PROJECT_ID" --zone="$ZONE"`. The boot disk created above defaults to auto-delete. Check **Compute Engine → Disks**, **Snapshots**, and **VPC network → IP addresses** for any retained or reserved resources. Check Billing Reports again after usage posts. [Stop a VM](https://docs.cloud.google.com/compute/docs/instances/suspend-stop-reset-instances-overview) · [Delete a VM and billing implications](https://docs.cloud.google.com/compute/docs/instances/deleting-instance)

### Record the release matrix

Write `matrix.json` as a JSON array with one row per stage ID. Record the actual command, elapsed seconds, status, and the run-relative path and SHA-256 of the stage’s evidence. Use your real values for `argv`, `elapsed_seconds`, and `sha256` in the example below. If a stage failed or was blocked, record that status. A partial stage needs an artifact recording its observed state.

```json
[
  {
    "id": "B03",
    "status": "complete/audited",
    "argv": [".venv/bin/python", "-m", "prima_act.benchmarks", "race", "--out", "runs/cloud/example/B03"],
    "elapsed_seconds": 12.5,
    "artifact_scope": "run",
    "artifact": "B03/receipt.json",
    "sha256": "replace-with-sha256sum-of-the-receipt"
  }
]
```

Use the stage IDs and output layout from the commands above, including `B04-scifact`, `B04-nfcorpus`, `B04-fiqa`, `B05-MuSiQue`, `B08a-Software`, and `B08a-Legal`. `B02-Audit` should point to the saved full audit output. If you include a `Prepared-Census` row, include `Prepare` with the saved JSON output as well. If you collect per-stage controller and worker timings, set `PRIMA_STAGE_RESOURCES` to `logs/<stage-id>.resources.jsonl` under the run, and record the log’s hash and the measured totals under the same keys as the Windows runner. Preserve each failed attempt’s logs separately from the next attempt. [Stage recording](../Run-Benchmarks.ps1) · [Matrix audit](../src/prima_act/benchmarks/report.py)

## What Codex can automate

| Work | Who handles it |
| --- | --- |
| Google sign-in, MFA, payment details, and confirming the credit shown on your billing account | You handle authentication and account decisions. Cloud Billing Support can confirm ambiguous credit terms. |
| Project setup, budget alerts, quota requests, and VM lifecycle | With an authenticated CLI or browser session, the necessary IAM permissions, and your authorization, Codex can configure and verify these. Google controls quota approval and zone capacity. |
| Ubuntu and CUDA setup, repo checkout, native build, dataset and model caching, model check, timed batches, and retries | Codex can do these end to end over SSH, including stopping at the authorized runtime and resuming from audited checkpoints. Start with one bounded session for setup and the cold pilot. |
| Study inputs and registration | You supply the exposure evidence, independent annotations and adjudication, and sign off on the study and budget. Codex can validate schemas, verify hashes, and run the freeze command with your approved inputs. |
| Reports, transfer, and cleanup | Codex can record the Linux matrix, regenerate the report, verify artifact copies, and stop the VM. It can delete the VM and any explicitly authorized leftover resources after verifying the archive. |

Most of the repeatable terminal work is automatable after sign-in and project access. An initial Codex run can stop after the audited cold pilot and return the elapsed time, cost estimate, and artifact paths for your decision on the larger campaign.
