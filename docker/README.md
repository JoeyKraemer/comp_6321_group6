# VM and host Docker Compose projects

This directory defines the deployment: four ClickHouse worker VMs, a Keeper VM, and the Fedora host for LangGraph/Ollama.

- `vms/ch-worker/`: one reusable ClickHouse Compose project; configure it per worker VM through `.env`.
- `vms/ch-keeper/`: ClickHouse Keeper on its own VM.
- `config/`: shared ClickHouse cluster/interserver configuration mounted into worker containers.
- `compose/`: LangGraph and Ollama containers on Fedora, connecting to the data-less ClickHouse coordinator on the keeper VM.

The complete Fedora Server VM installation, Compose-file transfer, cluster setup, model-specific loading, and LangGraph configuration walkthrough is [`../VM_DOCKER_TEMPLATE.md`](../VM_DOCKER_TEMPLATE.md). The root `docker-compose.yml` remains the previous single-host development setup; use this directory for the VM deployment.

## Topology

| Guest/host | Service | Role |
|---|---|---|
| `ch-worker-1` | ClickHouse 25.8 | shard 01, replica 1 |
| `ch-worker-2` | ClickHouse 25.8 | shard 01, replica 2 |
| `ch-worker-3` | ClickHouse 25.8 | shard 02, replica 1 |
| `ch-worker-4` | ClickHouse 25.8 | shard 02, replica 2 |
| `ch-keeper` | ClickHouse Keeper 25.8 + data-less ClickHouse coordinator | coordination service (single point of failure) and client entry point |
| Fedora host | Ollama + LangGraph containers | local model inference and RAG client |

All VMs share Fedora's physical host. This can demonstrate worker-VM outage while its replica serves queries, but not physical-host failure tolerance. Keeper is a single service in this configuration; do not claim Keeper HA.

## Start services

On Keeper, copy its example env and start:

```bash
cd <repo>/docker/vms/ch-keeper
cp .env.example .env
# Edit .env with the actual Keeper VM address.
sudo docker compose config
sudo docker compose up -d
```

Copy the reusable `docker/vms/ch-worker/` directory (Compose file and env example) to each worker VM at the same repository-relative path. On each worker:

```bash
cd <repo>/docker/vms/ch-worker
cp .env.example .env
# Set this VM's unique CONTAINER_NAME, CLICKHOUSE_SHARD,
# CLICKHOUSE_REPLICA, interserver IP and addresses. Keep the
# cluster host list and password consistent across workers.
sudo docker compose config
sudo docker compose up -d
```

Run that on workers 1–4, using shard `01` for workers 1/2 and shard `02` for workers 3/4. The Compose config mounts `../../config/cluster.xml` and `../../config/keeper-client.xml`, so preserve the repository layout on each VM. Use separate named volumes per VM; never share a ClickHouse data volume.

Start Keeper before the workers. Initialize schema only after all four nodes and Keeper are reachable. Load data with `scripts/load_embedded.py` using the remote settings in `VM_DOCKER_TEMPLATE.md` Section 9.

## Fedora host: LangGraph + Ollama

```bash
cd <repo>/docker/compose
cp .env.example .env
# Set the keeper VM address as CH_COORDINATOR_HOST and the same cluster password.
docker compose config
docker compose up -d --build
docker exec -it comp6321-ollama ollama pull qwen3.5:9b
```

LangGraph runs with `network_mode: host` (a bridge-network container cannot reach the libvirt VM network, because libvirt's firewall drops forwarded traffic), so it reaches ClickHouse directly and Ollama at `http://127.0.0.1:11434`, and its API listens on loopback only. Open `http://127.0.0.1:2024`.

If an Ollama container named `comp6321-ollama` is already running (for example one started by hand with `/dev/kfd` and `/dev/dri` for GPU use), start only LangGraph with `docker compose up -d --no-deps --build langgraph`; starting the compose `ollama` service would clash with its name. The published LangGraph/Ollama ports are loopback-only; do not expose them to untrusted networks.

## Scaling experiment

The same reusable worker Compose file can be used for the 3/4/5/6-node scaling series. Use one replica per shard in that series to isolate added worker/shards; the four-node 2×2 failover claims do not apply to those single-replica configurations. Keep per-VM CPU/RAM resources constant and record that all VMs still share Fedora's physical resources.
