# Project VM and Docker setup

This guide builds the project deployment requested for the course demo:

- **Four Fedora Server 45 worker VMs**, each running one ClickHouse server container.
- **One Fedora Server 45 Keeper VM**, running ClickHouse Keeper.
- **Fedora host**, running the LangGraph and Ollama containers locally.

The four ClickHouse nodes form **2 shards × 2 replicas**. Shard 1 is workers 1 and 2; shard 2 is workers 3 and 4. For the failover demo, shut down one worker VM and show its partner replica continues to serve queries. Keep the Keeper VM running. This proves a ClickHouse guest-VM failure, not Keeper failure or physical-host high availability: all five guests still share one physical Fedora host.

The Docker Compose files are in [`docker/vms/`](docker/vms/) and the local host Compose file is [`docker/compose/docker-compose.yml`](docker/compose/docker-compose.yml). The original root `docker-compose.yml` is retained for the existing single-host setup; it is not used for the VM deployment described here.

## 1. Download and verify Fedora Server 45

Use the Fedora Server 45 DVD ISO for Intel/AMD x86_64 systems:

- [Fedora Server download page](https://fedoraproject.org/server/download/)

Download the **DVD ISO** (not the Network Install ISO or QEMU qcow2 image). Verify its checksum using Fedora's published verification instructions before installation. Install Fedora Server without a graphical desktop, create a regular administrator user, and enable **OpenSSH server** in the installer if that option is presented. Fedora Server normally includes `sshd`; verify and enable it after first boot as shown below.

## 2. Create the base VM in Virtual Machine Manager

Use **Virtual Machine Manager (virt-manager) with KVM/QEMU**. Boxes is acceptable for a quick single guest, but virt-manager is recommended here because it gives more direct control over guest CPU, memory, storage, and networking.

1. Choose **Create a new virtual machine → Local install media (ISO)** and select the verified Fedora Server 45 x86_64 DVD ISO.
2. For the temporary base-install VM, use **2 vCPUs and 4,096 MiB RAM**. In the displayed VM wizard, enter `4096` in Memory and `2` in CPUs.
3. Give the base a modest virtual disk (20–30 GiB is enough for Fedora and Docker packages). Worker clones will need their own larger data disks.
4. Choose a network that lets the Fedora host and all five guests communicate. A libvirt isolated/default NAT network is adequate if guest-to-guest and host-to-guest traffic works. If it does not, configure a bridged network. Record the VM IP addresses and keep them stable using DHCP reservations or static addresses.
5. Install Fedora Server without a graphical desktop, enable SSH, reboot, then log in. If needed, enable SSH from the VM console:
   ```bash
   sudo systemctl enable --now sshd
   sudo firewall-cmd --permanent --add-service=ssh
   sudo firewall-cmd --reload
   ```

## 3. Install Docker Engine and Compose plugin in the base VM

Run the following in the Fedora base VM. These commands configure Docker's official Fedora repository and install Docker Engine and the Compose plugin. Make sure the base VM can reach the internet before starting; it needs the Docker repository to download these packages.

```bash
sudo dnf -y install dnf-plugins-core
sudo dnf-3 config-manager --add-repo https://download.docker.com/linux/fedora/docker-ce.repo
sudo dnf install -y docker-ce docker-ce-cli containerd.io \
  docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker
sudo docker run --rm hello-world
sudo docker compose version
```

Use `sudo docker` in the steps below. Adding a user to the `docker` group grants effectively root-level control; only do that for a trusted account.

## 4. Clean and clone the base VM into five guests

1. Update and shut down the base:
   ```bash
   sudo dnf upgrade -y
   sudo poweroff
   ```
2. In virt-manager, clone the powered-off VM into these guests:
   - `ch-worker-1`
   - `ch-worker-2`
   - `ch-worker-3`
   - `ch-worker-4`
   - `ch-keeper`
3. Keep the base VM powered off as a template. Do not run it as a sixth cluster guest.
4. Set a unique OS hostname and unique network identity in every clone before starting them. Do not boot multiple clones with the same hostname or static IP.
5. Attach a separate persistent virtual data disk to each worker VM and one to Keeper if desired. Do not share a ClickHouse data disk between VMs.
6. Use **2 vCPUs, 8,192 MiB RAM and a dynamically growing disk of up to 50 GiB per worker** (the current setup), then verify measured ingestion, full corpus, index size, and memory fit. The keeper VM also runs the data-less ClickHouse coordinator, so start it at **2 vCPUs, 4,096 MiB RAM, and 20 GiB disk**. To hold the MiniLM and Qwen3 indexes together, set `WORKER_MEMORY=8G` per worker (the index cache cap in `docker/config/cluster.xml` is 4 GiB). These are conservative initial allocations for a shared host, not guaranteed full-corpus capacity; tune based on measured resource use. Record the final configuration.

**Host capacity warning:** the host has 24 logical CPUs and about 80,195 MiB total RAM. Five guests at the initial allocation use approximately 9 vCPUs and 17 GiB RAM, plus Fedora, Ollama, LangGraph, and Docker overhead. Check `free -h` before starting all guests and leave sufficient memory for the host and local Ollama model. Five 100 GiB virtual disks may be thin-provisioned, but actual ClickHouse data plus index and Docker images consume host disk; check host free space and VM disk format before creating them.

## 5. Configure VM addresses and deployment files

Record stable addresses for the guests, for example:

| Guest | address | Role |
|---|---|---|
| `ch-worker-1` | `192.168.122.19` | shard 01, replica 1 |
| `ch-worker-2` | `192.168.122.130` | shard 01, replica 2 |
| `ch-worker-3` | `192.168.122.220` | shard 02, replica 1 |
| `ch-worker-4` | `192.168.122.184` | shard 02, replica 2 |
| `ch-keeper` | `192.168.122.150` | Keeper + data-less ClickHouse coordinator (client entry point) |

These are the current addresses of the project VMs (also in `scripts/vm-docker.sh`). Pin them with DHCP reservations and update every file if they change. Permit traffic between these guests and the Fedora host on TCP 8123, 9000, 9009, and 9181 as required; do not expose ClickHouse ports to untrusted networks. TCP 9234 is not used for a single Keeper member, but is needed for a future Keeper Raft ensemble. Use a consistent private deployment path on each guest; Compose interpolates `.env` values from the current project directory.

### Copy the Compose deployment files from the Fedora host

The Compose projects and their mounted config files must exist on the guests. From the **host**, run this from the repository root. Replace the example username and addresses with the SSH user and actual VM IPs. This copies the whole `docker/` deployment tree (Compose files, XML configuration, and `.env.example` files) while excluding any host `.env` secrets:

```bash
VM_USER=root
for ip in 192.168.122.150 192.168.122.19 192.168.122.130 192.168.122.220 192.168.122.184; do
  ssh "$VM_USER@$ip" 'mkdir -p ~/comp6321/docker'
  rsync -av --exclude='.env' docker/ "$VM_USER@$ip:~/comp6321/docker/"
done
```

Install `rsync` on the Fedora host and on each guest if needed (`sudo dnf install -y rsync`). SSH may prompt you to accept each VM's host key and for the account password. The copied paths preserve the Compose relative mounts: `~/comp6321/docker/vms/` and `~/comp6321/docker/config/`.

### Configure each guest

The repository includes five per-VM env files (demo values, tracked in git) under `docker/environmentals/`: `ch-keeper.env` and `ch-worker-1.env` through `ch-worker-4.env`. The four worker files share a generated strong ClickHouse password and have distinct shard/replica/container/interserver settings. Review the VM IPs in those files and change the shared password if needed. They are git-ignored and must not be committed.

After copying the Compose/config files to the guests, use the helper to securely copy each corresponding file to that VM's Compose `.env` path (mode 600):

```bash
scripts/vm-docker.sh sync-env all
```

You can target an individual VM with `sync-env keeper` or `sync-env worker-1`. The helper refuses to sync if a worker file still has a placeholder password. Then inspect the resolved Compose config and start the services using Section 6.

### Host networking and firewall

The worker, Keeper and coordinator containers use `network_mode: host`. Behind Docker's default bridge network, `ON CLUSTER` DDL hangs: every node shows as "Inactive" in `system.distributed_ddl_queue` because no node recognizes the cluster's `192.168.122.x` address as its own. With host networking the VM's firewalld applies to the ClickHouse ports, so open them on every VM (permanent plus reload):

```bash
# workers
sudo firewall-cmd --permanent --add-port={8123,9000,9009}/tcp && sudo firewall-cmd --reload
# keeper VM (also runs the coordinator)
sudo firewall-cmd --permanent --add-port={8123,9000,9009,9181,9234}/tcp && sudo firewall-cmd --reload
```

Without them, clients fail with "No route to host". These ports are reachable by any machine on the libvirt network and protected only by the ClickHouse password, so keep that network isolated.

## 6. Manage VM containers from the Fedora host

After the deployment files and per-VM `.env` files are in place, use the helper from the repository root instead of SSHing into each guest manually. It runs `docker compose` over SSH using the IPs above; it does not start or stop the VMs themselves. Set up SSH key authentication first if you want to avoid password prompts.

```bash
scripts/vm-docker.sh status all
scripts/vm-docker.sh start all
scripts/vm-docker.sh stop all
```

Start order is Keeper, then workers; stop order is workers, then Keeper. Target individual services with `keeper`, `workers`, or `worker-1` through `worker-4`; for example, `scripts/vm-docker.sh status worker-2`. `logs` shows the latest lines; `logs-follow worker-2` follows one guest's output interactively. Override the SSH account or guest deployment directory if needed:

```bash
VM_USER=fedora REMOTE_BASE=/home/fedora/comp6321 scripts/vm-docker.sh start all
```

The guest compose directories must contain the copied Compose/config files and an edited `.env` before running the helper.

## 7. Start Keeper, then ClickHouse workers

Start Keeper first on `ch-keeper` (the same Compose project also starts `clickhouse-coordinator`, which stays unhealthy until the workers are up and that is fine): 

```bash
cd ~/comp6321/docker/vms/ch-keeper
sudo docker compose up -d
sudo docker compose ps
```

Then start ClickHouse on each worker VM. Example for worker 1:

```bash
cd ~/comp6321/docker/vms/ch-worker
sudo docker compose config
sudo docker compose up -d
sudo docker compose ps
```

Repeat those commands on workers 2–4 from the same `ch-worker` directory after setting each guest's own `.env`. Check logs if a service is unhealthy:

```bash
sudo docker compose logs --tail=100
```

Verify network reachability and ClickHouse health from the Fedora host. Example for worker 1:

```bash
curl "http://192.168.122.19:8123/?query=SELECT%201" \
  --user "default:<CLICKHOUSE_PASSWORD>"
```

Wait until all four ClickHouse services are healthy and each can reach every listed cluster node and Keeper. The Compose definitions mount the shared multi-host `cluster.xml`; initialize the schema only after all nodes can reach each other. From the repository root on Fedora, run the client container with host networking to apply the schema through worker 1:

```bash
docker run --rm -i --network host clickhouse/clickhouse-server:25.8 \
  clickhouse-client --host 192.168.122.19 --port 9000 \
  --user default --password '<CLICKHOUSE_PASSWORD>' --multiquery \
  < sql/init.sql
```

Replace the example address and password. The existing root loader targets local ClickHouse ports and is not used for this remote topology; use the remote, model-aware loader described in Section 10. The loader creates the model-specific tables, including the Distributed table on the keeper VM's coordinator (`CLICKHOUSE_QUERY_NODE`), so only the cluster topology needs to be in place at this point.

Expected topology check from any worker after initialization:

```sql
SELECT shard_num, replica_num, host_name, port
FROM system.clusters
WHERE cluster = 'comp6321_cluster'
ORDER BY shard_num, replica_num;
```

It should list four replicas across two shards. Confirm shard row balance after ingestion using the project’s cluster layout query.

## 8. Run Ollama and LangGraph locally on Fedora

Ollama itself runs as a **container** on Fedora, not on the Keeper/worker VMs. LangGraph runs as another local container and connects to Ollama over the Compose network and ClickHouse over the libvirt guest network.

1. On Fedora, copy `docker/compose/.env.example` to `docker/compose/.env`.
2. Set `CH_COORDINATOR_HOST` to the keeper VM's address (the data-less coordinator, `192.168.122.150`), and `CLICKHOUSE_PASSWORD` to the worker cluster password. `OLLAMA_MODEL` selects the local model.
3. Start the host Compose project:
   ```bash
   cd <repo>/docker/compose
   docker compose up -d --build
   ```
4. Pull the selected model into the Ollama container and check it:
   ```bash
   docker exec -it comp6321-ollama ollama pull qwen3.5:9b
   docker exec -it comp6321-ollama ollama list
   ```
   Set `OLLAMA_MODEL` to the chosen model ID in `.env`, then recreate LangGraph if it changed:
   ```bash
   docker compose up -d --build --force-recreate langgraph
   ```
5. Open the local LangGraph UI/API at `http://127.0.0.1:2024`. LangGraph is bound to loopback; Ollama's published port is also loopback-only, while LangGraph talks to Ollama over the internal Compose network. Set `EMBEDDING_MODEL` and `EMBEDDING_DIM` in `docker/compose/.env` to match the loaded paper vectors; the sample defaults are MiniLM/384.

For the MiniLM and Qwen3 embedding arms (pull `locusai/all-minilm-l6-v2` and `qwen3-embedding:0.6b` into the Ollama container first), use the settings in Section 10.

The host image/model must fit Fedora's available RAM and GPU configuration. The sample Compose file does not enable GPU passthrough; validate Fedora's Ollama container GPU support separately before adding it. Keep ClickHouse guest memory and Ollama model memory in the same host budget.

## 9. VM-level failover demonstration

1. Initialize the schema using Section 7, load the selected embedding corpus using Section 10, and build the HNSW index on all replicas.
2. Warm the HNSW index and verify a known query works through the coordinator's Distributed table.
3. Record the query, result IDs/count, latency, `system.clusters` topology, and VM states.
4. Shut down **one** worker VM from virt-manager, for example `ch-worker-1`. Do not stop Keeper, and do not stop both replicas of a shard.
5. Re-run the same query from the Fedora-host LangGraph client or ClickHouse HTTP interface. It should succeed using worker 2 as shard 01's replica (assuming replica selection and settings are correct).
6. Restore worker 1, wait for the container to become healthy and replica synchronization to complete, then rerun the query and verify recovery.
7. Repeat with worker 3 or 4 if time permits. Record any query failure, timeout, or recovery delay; do not hide it.

This five-VM layout has **one Keeper VM**, so stopping Keeper is expected to affect coordination and is not a protected failure case. Demonstrate worker failure only. All VMs also share the Fedora physical host, so host failure remains a single point of failure.

## 10. Load model-specific embeddings into the VM cluster

The host Python scripts run on Fedora and can reach the VM addresses directly. Initialize the ClickHouse cluster schema/topology as in Section 6, then load each model's Parquet output into its own database and HNSW index. The loader infers vector dimensions from the embedding manifest/Parquet and supports remote VM endpoints. From the repository root on Fedora, set the real addresses and password, then run one command per model:

```bash
export CLICKHOUSE_HOST=192.168.122.19
export CLICKHOUSE_PASSWORD='<same worker password>'
export CLICKHOUSE_QUERY_NODE=192.168.122.150:8123   # creates the Distributed table on the coordinator
export CLICKHOUSE_SHARD_PORTS=192.168.122.19:8123,192.168.122.220:8123
export CLICKHOUSE_ALL_NODES=192.168.122.19:8123,192.168.122.130:8123,192.168.122.220:8123,192.168.122.184:8123

python scripts/load_embedded.py .embeddings/embedding_ab_1_5m/all-minilm_practical/papers \
  --database arxiv_minilm --recreate
python scripts/load_embedded.py .embeddings/embedding_ab_1_5m/qwen3_practical/papers \
  --database arxiv_qwen3 --dimension 1024 --recreate
```

`--recreate` only drops the selected database/table pair. Do not use the same database for different embedding models; query vectors must match the indexed model, dimensions, and query formatting. The corpus directory from the experiment is named `papers/` and contains `papers-*.parquet`; if it contains an incomplete run manifest, the loader refuses to proceed. Start with a small test output/table before loading the full 1.5M rows. Ensure each VM's firewall permits ClickHouse HTTP (8123), native (9000), interserver (9009), and Keeper (9181) only on the trusted private VM network.

To run LangGraph against MiniLM's Ollama-generated corpus vectors, set these in `docker/compose/.env`:

```dotenv
PAPERS_TABLE=arxiv_minilm.papers
EMBEDDING_PROVIDER=ollama
EMBEDDING_MODEL=locusai/all-minilm-l6-v2
EMBEDDING_DIM=384
EMBEDDING_QUERY_FORMAT=raw
```

For Qwen3, switch to `PAPERS_TABLE=arxiv_qwen3.papers`, `EMBEDDING_MODEL=qwen3-embedding:0.6b`, `EMBEDDING_DIM=1024`, and `EMBEDDING_QUERY_FORMAT=qwen3-paper`. Pull the selected embedding model into the host Ollama container first, then recreate LangGraph with `docker compose up -d --build --force-recreate langgraph`. The selected corpus and query embedding models must be the same. Preserve existing tables and data.

Do not run root `cluster.sh up` at the same time; it is the separate local Compose environment and uses overlapping ports/names.

## 11. References

- [Fedora Server download](https://fedoraproject.org/server/download/)
- [Fedora installation guide](https://docs.fedoraproject.org/en-US/fedora-server/)
- [Docker Engine install for Fedora](https://docs.docker.com/engine/install/fedora/)
- [ClickHouse Docker deployment](https://clickhouse.com/docs/get-started/setup/self-managed/docker)
