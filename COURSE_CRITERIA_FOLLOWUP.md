# Course criteria follow-up findings

**Purpose:** Keep the course-rubric review findings visible for later work. These are deferred until the approved `EXPERIMENT_PLAN.md` work is complete; this document is a record, not an implementation checklist for the current phase.

## Rubric assessment from the provided screenshots

The project concept is a strong fit: distributed vector search over a real arXiv corpus, ClickHouse sharding/replication, a LangGraph RAG application, and performance/fault-tolerance evaluation align with the course objectives. Based on repository evidence available on 2026-12-05, however, full rubric compliance is not yet demonstrated.

| Criterion | Current evidence/status | Follow-up action |
|---|---|---|
| Dataset larger than 500 MB (1 point) | The repository documents a roughly 5.7 GB arXiv JSONL source and a roughly 1.9 GB embedded 1M-paper Parquet dataset. | Have the actual dataset available; show its file size, usable row count, and that the demo uses it. |
| More than 3 files (0.5 point) | The embedded dataset is split into multiple Parquet files plus queries and manifest. | Show output directory listing or notebook evidence. |
| Data preparation / preprocessing / formatting / ingestion (0.5 point) | Code cleans/normalizes arXiv metadata, prepares categories and IDs, embeds text, writes Parquet, and ingests into ClickHouse. | Explain the pipeline and demonstrate successful row counts and ingestion. Record skipped/malformed rows for the full corpus. |
| Interesting story (2 points) | Semantic discovery over research papers using distributed vector search and a conversational RAG application is a suitable application. | Keep narrative centered on a concrete research-search question and show the system answering it with cited papers. |
| Demo of at least 3 distributed features (7 points) | Implementation includes sharding/Distributed tables, replication/failover, HNSW retrieval, and benchmark experiments. Existing failover evidence is documented on isolated temporary tables, not the full corpus. | Demonstrate three features live with observable evidence: shard fan-out, replica failover/recovery, and distributed ANN vector retrieval (optionally compare with exact search). Clearly state scope of failover evidence; do not imply full-corpus failover unless tested. |
| Containerization, virtualization, cloud, VM (3 points) | Docker Compose establishes containerization. The documented ClickHouse containers share one host. | Add a distinct second category. Suggested approach: deploy the Dockerized stack on a VM. If feasible, place ClickHouse nodes on separate VMs for stronger failure-domain evidence. Document the mapping and show it running. Do not count local containers as a separate VM/cloud deployment. |
| At least 3 distributed features, one per member (4 points) | The proposal lists five members and features, but actual membership/assignments should be verified with the team. | Assign a unique, demonstrable feature to each person. Proposal examples: sharding/distributed ingest; replication; ANN fan-out/scaling; hybrid querying; fault tolerance. If team size differs, adjust assignment accordingly. |
| Five-minute presentation + five-minute demo (2 points) | There is a demo checklist, but no evidence of timed rehearsal. | Prepare separate five-minute run sheets. Rehearse with cluster started, data loaded, and index warmed; keep a fallback recording/screenshots ready. |
| Application or examples (2 points) | LangGraph agent, SQL examples, ClickHouse Play UI, and command-line use are documented. | Show user-facing question → retrieved papers/citations → supporting distributed SQL/query evidence in the demo. |
| At least 3 pages in VLDB LaTeX format (1 point) | Repository search found no `.tex` or `.pdf` report. | Create and render the report using the required VLDB LaTeX style and verify the page count. |
| Required report structure (1 point) | No final report currently demonstrates the required layout. | Include at least **Abstract, Introduction, System, Demo Scenario** sections. |
| Clarity and writing quality (1 point) | Final report is absent, so this cannot yet be assessed. | Edit for clear claims, reproducible methods, measured results, figures, limitations, and consistent terminology. |

## Current estimate

The dataset, story, and application have the strongest existing evidence. Several distributed features exist in the code, but their live demonstration and per-member assignment are not yet established. The second deployment category and report criteria are the clearest outstanding items. Do not claim full rubric compliance until the evidence and deliverables above are completed.

## Critical terminology/configuration issue to resolve

Repository descriptions do not currently match the reported “3 workers”:

- Main `docker-compose.yml` documents four ClickHouse nodes: **2 shards × 2 replicas**, plus one Keeper and LangGraph.
- The separate benchmark cluster is described as three ClickHouse nodes for 1-, 2-, and 3-shard configurations.
- The user reports a current 3-worker setup.

Before writing slides, report, or experiment results, identify the active environment and define whether “worker” means ClickHouse node, shard, replica, or a separate compute service. Nodes, shards, and replicas are not interchangeable. The approved experiment plan records this as a Stage 0 inventory requirement.

## Suggested five-minute demo sequence

Prepare and rehearse; this is a suggested order, not a promise that the full sequence is already validated:

1. **0:00–1:00:** Ask a research question in the LangGraph application and show cited retrieved papers.
2. **1:00–2:15:** Show shard layout and evidence the query fans out across shards.
3. **2:15–3:30:** Run HNSW search and exact search; show measured latency and result/recall context.
4. **3:30–4:40:** Stop one replica and show continued query service, then show recovery. Use the full corpus only after the failure test is safe and validated; otherwise disclose the current toy-table test scope.
5. **4:40–5:00:** State the key measured result and limitation, especially whether nodes share one host.

A separate five-minute presentation should cover the problem/dataset, architecture, assigned distributed features, most defensible result, and limitations.

## VM recommendation previously discussed

> **Superseded (2026-12-08):** the VMs run Fedora Server 45, not Debian. See `EXPERIMENT_PLAN.md` Section 0.

The development host is Fedora 44 x86_64 with AMD-V, 24 logical CPUs, 78 GiB RAM, and about 332 GiB free disk at inventory time. Either Boxes or Virtual Machine Manager can run a Linux VM; for this project, **Virtual Machine Manager (virt-manager) with KVM/QEMU** is preferable when configuring explicit CPU, RAM, bridged networking, and multiple VMs. Boxes is an easier alternative for a quick single VM.

Following the user's preference for a lighter guest OS, use **Debian 13.8 netinst amd64, installed without a desktop environment** as the leading candidate: [official ISO](https://cdimage.debian.org/debian-cd/current/amd64/iso-cd/debian-13.8.0-amd64-netinst.iso). Debian describes netinst as a small image for installing a basic system, and Docker Engine's official Debian install guide lists Debian Trixie 13 as supported. Verify the ISO checksum and signature from the [official Debian image directory](https://cdimage.debian.org/debian-cd/current/amd64/iso-cd/) before use. This is a recommendation for approval, not yet a finalized deployment choice.

The user wants to demonstrate VM-level failover by shutting down a VM. Deployment intent: **four ClickHouse worker VMs**, one ClickHouse node per VM, arranged as **2 shards × 2 replicas**, plus a **fifth VM with one ClickHouse Keeper service**. Ollama and LangGraph run locally on Fedora in their own Docker Compose project and connect to the remote ClickHouse cluster. Keep Keeper running while stopping one ClickHouse worker; its partner replica should serve queries. This proves worker-VM failure tolerance but not Keeper HA. A three-member Keeper quorum across guests is optional stronger work and must be separately configured/tested. Keep the LangGraph client outside the guest being stopped. A VM on the same physical host still shares the host failure domain, so claim guest-level failover, not physical-host high availability. The 3–6-node performance scaling setup is separate: one VM per ClickHouse node, one replica per shard, resources held constant. The VM should not consume so much RAM/CPU that the host or ClickHouse/Ollama becomes unstable. Final sizing must be validated; do not assume all guests, ClickHouse data, and a large local LLM will run comfortably without measuring.

## Deferred action items

1. Resolve active 3-worker versus repository 4-node/benchmark-cluster description and document exact topology.
2. Build four ClickHouse worker VMs plus a fifth VM for one Keeper service for the 2×2 failover demo; demonstrate one-worker-VM shutdown/recovery. Test Keeper quorum/HA separately if pursued; verify OS ISO/checksum.
3. Assign one distinct distributed feature per team member.
4. Validate live failover behavior on the intended demo dataset and state failure-domain limits.
5. Produce and rehearse the timed presentation and live demo, with fallback.
6. Create the required VLDB LaTeX report (minimum three pages) with the exact required sections.
7. Review final report claims against measured evidence and limitations.
