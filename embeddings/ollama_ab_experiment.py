#!/usr/bin/env python3
"""Prepare a reproducible full-corpus Ollama embedding A/B/C experiment.

The source JSONL is parsed once into bounded staging chunks. Every model embeds
the same usable arXiv papers and same held-out query papers in two arms:
- controlled: 256 tokens, a shared input size compatible with MiniLM;
- practical: up to 8,192 tokens, capped at each model's verified tokenizer limit.

Outputs are isolated by model and arm, Parquet files are atomically written, and
completed chunks are resumable. This is generation only; retrieval benchmarks
and human relevance judgments remain separate experiment stages.
"""
from __future__ import annotations

import argparse
import hashlib
import heapq
import json
import os
import shutil
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import requests

MODELS = {
    "all-minilm": {
        "ollama": "locusai/all-minilm-l6-v2",
        "tokenizer": "sentence-transformers/all-MiniLM-L6-v2",
        "native_tokens": 512,
    },
    "qwen3": {
        "ollama": "qwen3-embedding:0.6b",
        "tokenizer": "Qwen/Qwen3-Embedding-0.6B",
        "native_tokens": 32768,
    },
    "embeddinggemma2": {
        "ollama": "embeddinggemma-2:270m",
        "tokenizer": "RedHatAI/embeddinggemma-2",
        "native_tokens": 8192,
    },
}
ARMS = {"controlled": 256, "practical": 8192}
_TOKENIZERS = {}
_GEMMA_TOKENIZER = None


def clean(s: Any) -> str:
    return " ".join((s or "").split()) if isinstance(s, str) else ""


def model_input_text(row: dict[str, Any], model_key: str, is_query: bool) -> str:
    title, abstract = row["title"], row["abstract"]
    raw = title + "\n" + abstract
    if model_key == "all-minilm":
        return raw
    if model_key == "qwen3":
        if is_query:
            task = "Given a research paper title and abstract, retrieve semantically relevant research papers."
            return f"Instruct: {task}\nQuery: {raw}"
        return raw
    if model_key == "embeddinggemma2":
        if is_query:
            return f"task: search_query | query: {raw}"
        return f"task: search_document | title: {title} | text: {abstract}"
    return raw


def source_chunks(path: Path, rows_per_chunk: int, max_rows: int = 0):
    chunk: list[dict[str, Any]] = []
    malformed = skipped = usable = 0
    last_line = 0
    with path.open("r", encoding="utf-8") as src:
        for last_line, line in enumerate(src, 1):
            try:
                row = json.loads(line)
            except Exception:
                malformed += 1
                continue
            versions = row.get("versions") or []
            created = versions[0].get("created") if versions and isinstance(versions[0], dict) else None
            try:
                published = parsedate_to_datetime(created).date().isoformat()
            except Exception:
                skipped += 1
                continue
            paper_id = clean(row.get("id"))
            title, abstract = clean(row.get("title")), clean(row.get("abstract"))
            if not (paper_id and title and abstract):
                skipped += 1
                continue
            chunk.append({
                "arxiv_id": paper_id,
                "title": title,
                "abstract": abstract,
                "categories": [c for c in clean(row.get("categories")).split() if c],
                "published": published,
                "update_date": clean(row.get("update_date")) or published,
            })
            usable += 1
            if len(chunk) >= rows_per_chunk:
                yield chunk, last_line, malformed, skipped
                chunk, malformed, skipped = [], 0, 0
            if max_rows and usable >= max_rows:
                break
    if chunk:
        yield chunk, last_line, malformed, skipped


def tokenizer_for(model_key: str):
    global _GEMMA_TOKENIZER
    if model_key == "embeddinggemma2":
        if _GEMMA_TOKENIZER is None:
            from tokenizers import Tokenizer
            _GEMMA_TOKENIZER = Tokenizer.from_pretrained(MODELS[model_key]["tokenizer"])
        return _GEMMA_TOKENIZER
    if model_key not in _TOKENIZERS:
        from transformers import AutoTokenizer
        _TOKENIZERS[model_key] = AutoTokenizer.from_pretrained(
            MODELS[model_key]["tokenizer"], trust_remote_code=True
        )
    return _TOKENIZERS[model_key]


def prepare_text(model_key: str, text: str, arm: str) -> tuple[str, int, bool, int]:
    tok = tokenizer_for(model_key)
    gemma = model_key == "embeddinggemma2"
    if gemma:
        ids = tok.encode(text).ids
    else:
        ids = tok.encode(text, add_special_tokens=True, truncation=False)
    before = len(ids)
    cap = min(ARMS[arm], MODELS[model_key]["native_tokens"])
    truncated = before > cap
    if truncated:
        ids = ids[:cap]
        text = tok.decode(ids, skip_special_tokens=True) if gemma else tok.decode(
            ids, skip_special_tokens=True, clean_up_tokenization_spaces=True
        )
        ids = tok.encode(text).ids if gemma else tok.encode(text, add_special_tokens=True, truncation=False)
        if len(ids) > cap:
            ids = ids[:cap]
            text = tok.decode(ids, skip_special_tokens=True) if gemma else tok.decode(
                ids, skip_special_tokens=True, clean_up_tokenization_spaces=True
            )
        final_ids = tok.encode(text).ids if gemma else tok.encode(text, add_special_tokens=True, truncation=False)
        after = min(cap, len(final_ids))
    else:
        after = before
    return text, before, truncated, after


def embed_batch(session: requests.Session, base_url: str, model: str, texts: list[str]) -> np.ndarray:
    response = session.post(
        f"{base_url}/api/embed",
        json={"model": model, "input": texts, "options": {"num_ctx": 8192}},
        timeout=600,
    )
    response.raise_for_status()
    vectors = np.asarray(response.json()["embeddings"], dtype=np.float32)
    if vectors.ndim != 2 or vectors.shape[0] != len(texts):
        raise RuntimeError(f"Unexpected embedding response shape: {vectors.shape}")
    if not np.isfinite(vectors).all():
        raise RuntimeError("Embedding response contains non-finite values")
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    if np.any(norms == 0):
        raise RuntimeError("Embedding response contains a zero vector")
    return vectors / norms


def write_parquet(rows, texts, model_key, arm, session, base_url, model, batch_size, out_path):
    vectors: list[list[float]] = []
    input_tokens: list[int] = []
    original_tokens: list[int] = []
    truncated_flags: list[bool] = []
    for start in range(0, len(rows), batch_size):
        batch_rows = rows[start:start + batch_size]
        batch_texts = texts[start:start + batch_size]
        prepared = [prepare_text(model_key, text, arm) for text in batch_texts]
        clipped_texts = [item[0] for item in prepared]
        vec = embed_batch(session, base_url, model, clipped_texts)
        vectors.extend(vec.tolist())
        original_tokens.extend(item[1] for item in prepared)
        truncated_flags.extend(item[2] for item in prepared)
        input_tokens.extend(item[3] for item in prepared)
    table = pa.table({
        "arxiv_id": [r["arxiv_id"] for r in rows],
        "title": [r["title"] for r in rows],
        "abstract": [r["abstract"] for r in rows],
        "categories": [r["categories"] for r in rows],
        "published": [r["published"] for r in rows],
        "update_date": [r["update_date"] for r in rows],
        "embedding": vectors,
        "original_input_tokens": original_tokens,
        "embedded_input_tokens": input_tokens,
        "truncated": truncated_flags,
    })
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_suffix(out_path.suffix + ".tmp")
    pq.write_table(table, tmp_path, compression="zstd")
    os.replace(tmp_path, out_path)
    return len(rows), len(vectors[0]) if vectors else 0, sum(truncated_flags), sum(input_tokens)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--models", default=",".join(MODELS))
    parser.add_argument("--arms", default=",".join(ARMS))
    parser.add_argument("--chunk-rows", type=int, default=2000)
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--query-papers", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=6231)
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--smoke-test", type=int, default=0, help="process only first N usable papers for a small test run")
    parser.add_argument("--max-papers", type=int, default=0, help="cap experiment corpus to first N usable source records (0 = all)")
    args = parser.parse_args()
    if not args.source.is_file():
        parser.error(f"Source file does not exist: {args.source}")
    model_keys = [x.strip() for x in args.models.split(",") if x.strip()]
    arms = [x.strip() for x in args.arms.split(",") if x.strip()]
    if set(model_keys) - set(MODELS):
        parser.error(f"Unknown model keys: {sorted(set(model_keys)-set(MODELS))}")
    if set(arms) - set(ARMS):
        parser.error(f"Unknown arms: {sorted(set(arms)-set(ARMS))}")

    args.output.mkdir(parents=True, exist_ok=True)
    session = requests.Session()
    version_response = session.get(f"{args.ollama_url}/api/version", timeout=20)
    version_response.raise_for_status()
    ollama_version = version_response.json().get("version")
    source_digest = hashlib.sha256()
    with args.source.open("rb") as source_file:
        for block in iter(lambda: source_file.read(8 * 1024 * 1024), b""):
            source_digest.update(block)
    source_hash = source_digest.hexdigest()
    print(f"Ollama {ollama_version}; {args.source} ({args.source.stat().st_size:,} bytes); sha256={source_hash}", flush=True)

    # Parse once to disk in bounded chunks; no corpus-wide list is retained.
    stage_dir = args.output / "source_chunks"
    stage_dir.mkdir(exist_ok=True)
    stage_manifest = stage_dir / "source_manifest.json"
    if args.resume and stage_manifest.exists():
        source_meta = json.loads(stage_manifest.read_text())
        if source_meta.get("source_sha256") != source_hash:
            raise RuntimeError("Source checksum changed; refusing resume")
        expected = source_meta.get("source_chunks")
        actual = len(list(stage_dir.glob("chunk-*.jsonl")))
        if (source_meta.get("chunk_rows") != args.chunk_rows
                or source_meta.get("smoke_test_rows", 0) != args.smoke_test
                or source_meta.get("max_papers", 0) != args.max_papers):
            raise RuntimeError("Staged source chunk settings differ; use a separate output directory or restart staging")
        if expected != actual:
            raise RuntimeError("Staged source chunks are incomplete; remove source_chunks and restart staging")
    else:
        for path in stage_dir.glob("chunk-*.jsonl"):
            path.unlink()
        usable = malformed = skipped = 0
        started = time.time()
        max_rows = args.smoke_test or args.max_papers
        for number, (rows, line_no, bad, skip) in enumerate(source_chunks(args.source, args.chunk_rows, max_rows)): 
            final = stage_dir / f"chunk-{number:06d}.jsonl"
            tmp = final.with_suffix(".jsonl.tmp")
            with tmp.open("w", encoding="utf-8") as out:
                for row in rows:
                    out.write(json.dumps(row, ensure_ascii=False) + "\n")
            os.replace(tmp, final)
            usable += len(rows)
            malformed += bad
            skipped += skip
            if number % 50 == 0:
                print(f"Source stage: {usable:,} rows at line {line_no:,}; {time.time()-started:.0f}s", flush=True)
        source_meta = {
            "source_path": str(args.source), "source_sha256": source_hash,
            "source_bytes": args.source.stat().st_size, "usable_rows": usable,
            "malformed_lines": malformed, "skipped_lines": skipped,
            "source_chunks": len(list(stage_dir.glob("chunk-*.jsonl"))),
            "chunk_rows": args.chunk_rows,
            "smoke_test_rows": args.smoke_test,
        }
        tmp_meta = stage_manifest.with_suffix(".json.tmp")
        tmp_meta.write_text(json.dumps(source_meta, indent=2))
        os.replace(tmp_meta, stage_manifest)
        print(f"Staged source: usable={source_meta['usable_rows']:,}, malformed={malformed:,}, skipped={skipped:,}", flush=True)

    # Deterministic sample of held-out IDs. Keep only N query candidates plus a
    # small streaming buffer in memory rather than all IDs from the corpus.
    query_ids_path = args.output / "query_ids.txt"
    if args.resume and query_ids_path.exists():
        query_ids = set(query_ids_path.read_text().splitlines())
    else:
        heap: list[tuple[int, str]] = []
        for chunk_path in sorted(stage_dir.glob("chunk-*.jsonl")):
            with chunk_path.open(encoding="utf-8") as f:
                for line in f:
                    paper_id = json.loads(line)["arxiv_id"]
                    score = int(hashlib.sha256(f"{args.seed}:{paper_id}".encode()).hexdigest(), 16)
                    item = (-score, paper_id)
                    if len(heap) < args.query_papers:
                        heapq.heappush(heap, item)
                    elif item > heap[0]:
                        heapq.heapreplace(heap, item)
        query_ids = {paper_id for _, paper_id in heap}
        query_ids_path.write_text("\n".join(sorted(query_ids)) + "\n")
    print(f"Held-out paper-query IDs: {len(query_ids):,}", flush=True)

    for model_key in model_keys:
        model = MODELS[model_key]["ollama"]
        for arm in arms:
            run_name = f"{model_key}_{arm}"
            run_dir = args.output / run_name
            papers_dir, queries_dir = run_dir / "papers", run_dir / "queries"
            papers_dir.mkdir(parents=True, exist_ok=True)
            queries_dir.mkdir(parents=True, exist_ok=True)
            manifest_path = run_dir / "manifest.json"
            show_response = session.post(f"{args.ollama_url}/api/show", json={"model": model}, timeout=120)
            show_response.raise_for_status()
            show = show_response.json()
            manifest = {
                "run": run_name,
                "model_key": model_key,
                "ollama_model": model,
                "ollama_digest": show.get("digest"),
                "ollama_details": show.get("details", {}),
                "ollama_version": ollama_version,
                "source_sha256": source_hash,
                "source_bytes": args.source.stat().st_size,
                "source_usable_rows": source_meta["usable_rows"],
                "expected_corpus_rows": source_meta["usable_rows"] - len(query_ids),
                "source_malformed_lines": source_meta["malformed_lines"],
                "source_skipped_lines": source_meta["skipped_lines"],
                "query_rows": len(query_ids),
                "seed": args.seed,
                "smoke_test_rows": args.smoke_test,
                "arm": arm,
                "arm_budget_tokens": ARMS[arm],
                "model_native_token_cap": MODELS[model_key]["native_tokens"],
                "effective_input_cap": min(ARMS[arm], MODELS[model_key]["native_tokens"]),
                "tokenizer": MODELS[model_key]["tokenizer"],
                "token_counts_are_approximate": False,
                "text": "model-specific paper/query input template; see model_key and experiment protocol",
                "text_tokenization": "exact tokenizer for MiniLM/Qwen; Gemma tokenizer via RedHatAI public tokenizer weights",
                "qwen_query_instruction": "Given a research paper title and abstract, retrieve semantically relevant research papers.",
                "embeddinggemma_task_prefixes": {"query": "task: search_query", "document": "task: search_document"},
                "ollama_show_parameters": show.get("parameters", ""),
                "normalization": "L2 unit norm verified/applied client-side",
                "dtype": "float32",
                "chunk_rows": args.chunk_rows,
                "batch_size": args.batch_size,
                "ollama_embed_options": {"num_ctx": 8192},
                "created_utc": datetime.now(timezone.utc).isoformat(),
                "paper_rows": 0,
                "query_rows_written": 0,
                "vector_dimension": None,
                "truncated_rows": 0,
                "elapsed_seconds": 0,
                "completed": False,
            }
            if args.resume and manifest_path.exists():
                existing = json.loads(manifest_path.read_text())
                for key in ("ollama_model", "source_sha256", "arm", "arm_budget_tokens", "seed", "tokenizer", "text", "smoke_test_rows"):
                    if existing.get(key) != manifest.get(key):
                        raise RuntimeError(f"Cannot resume {run_name}; manifest mismatch {key}")
                manifest = existing
            if args.resume and manifest.get("completed"):
                print(f"{run_name}: already complete, skipping", flush=True)
                continue
            # If two arms collapse to the same native token cap (MiniLM: 512),
            # reuse identical vectors rather than repeating a full corpus encode.
            same_cap_source = next((prior for prior in arms if prior != arm and
                                    min(ARMS[prior], MODELS[model_key]["native_tokens"]) ==
                                    min(ARMS[arm], MODELS[model_key]["native_tokens"]) and
                                    (args.output / f"{model_key}_{prior}" / "manifest.json").exists()), None)
            if same_cap_source and not manifest_path.exists():
                source_run = args.output / f"{model_key}_{same_cap_source}"
                source_manifest = json.loads((source_run / "manifest.json").read_text())
                if source_manifest.get("completed"):
                    for folder_name, destination in (("papers", papers_dir), ("queries", queries_dir)):
                        source_folder = source_run / folder_name
                        for source_file in source_folder.glob("*.parquet"):
                            target = destination / source_file.name
                            try:
                                os.link(source_file, target)
                            except OSError:
                                shutil.copy2(source_file, target)
                    manifest.update(source_manifest)
                    manifest.update({"run": run_name, "arm": arm, "arm_budget_tokens": ARMS[arm],
                                     "equivalent_vectors_to": source_manifest["run"],
                                     "completed": True, "created_utc": datetime.now(timezone.utc).isoformat()})
                    manifest_path.write_text(json.dumps(manifest, indent=2))
                    print(f"{run_name}: same effective token cap as {source_manifest['run']}; reused identical vectors", flush=True)
                    continue
            started = time.time()
            total_rows = total_queries = 0
            truncated = int(manifest.get("truncated_rows", 0)) if args.resume else 0
            dim = manifest.get("vector_dimension")
            for chunk_no, chunk_path in enumerate(sorted(stage_dir.glob("chunk-*.jsonl"))):
                paper_out = papers_dir / f"papers-{chunk_no:06d}.parquet"
                query_out = queries_dir / f"queries-{chunk_no:06d}.parquet"
                chunk_rows = [json.loads(x) for x in chunk_path.read_text(encoding="utf-8").splitlines() if x]
                expected_papers = sum(r["arxiv_id"] not in query_ids for r in chunk_rows)
                expected_queries = len(chunk_rows) - expected_papers
                if args.resume and paper_out.exists() and query_out.exists():
                    paper_count = pq.ParquetFile(paper_out).metadata.num_rows
                    query_count = pq.ParquetFile(query_out).metadata.num_rows
                    if paper_count == expected_papers and query_count == expected_queries:
                        total_rows += paper_count
                        total_queries += query_count
                        continue
                    paper_out.unlink()
                    query_out.unlink()
                paper_rows = [r for r in chunk_rows if r["arxiv_id"] not in query_ids]
                query_rows = [r for r in chunk_rows if r["arxiv_id"] in query_ids]
                for rows, prefix, out_path in ((paper_rows, "papers", paper_out), (query_rows, "queries", query_out)):
                    texts = [model_input_text(r, model_key, prefix == "queries") for r in rows]
                    if rows:
                        nrows, got_dim, ntrunc, _ = write_parquet(
                            rows, texts, model_key, arm, session, args.ollama_url,
                            model, args.batch_size, out_path
                        )
                        if dim is None:
                            dim = got_dim
                        if got_dim != dim:
                            raise RuntimeError(f"Dimension changed during {run_name}: {got_dim} vs {dim}")
                        if prefix == "papers":
                            total_rows += nrows
                            truncated += ntrunc
                        else:
                            total_queries += nrows
                    else:
                        empty = pa.table({"arxiv_id": pa.array([], pa.string())})
                        pq.write_table(empty, out_path)
                manifest.update({
                    "paper_rows": total_rows,
                    "query_rows_written": total_queries,
                    "vector_dimension": dim,
                    "truncated_rows": truncated,
                    "last_completed_chunk": chunk_no,
                    "elapsed_seconds": time.time() - started,
                })
                tmpm = manifest_path.with_suffix(".json.tmp")
                tmpm.write_text(json.dumps(manifest, indent=2))
                os.replace(tmpm, manifest_path)
                if chunk_no % 20 == 0:
                    print(f"{run_name}: chunk {chunk_no+1}/{source_meta['source_chunks']} rows={total_rows:,} queries={total_queries:,} truncated={manifest['truncated_rows']:,} elapsed={time.time()-started:.0f}s", flush=True)
            manifest["completed"] = True
            manifest["elapsed_seconds"] = time.time() - started
            manifest["paper_files"] = len(list(papers_dir.glob("*.parquet")))
            manifest["query_files"] = len(list(queries_dir.glob("*.parquet")))
            manifest["paper_output_bytes"] = sum(p.stat().st_size for p in papers_dir.glob("*.parquet"))
            manifest["query_output_bytes"] = sum(p.stat().st_size for p in queries_dir.glob("*.parquet"))
            manifest_path.write_text(json.dumps(manifest, indent=2))
            print(f"{run_name} DONE papers={total_rows:,} queries={total_queries:,} dim={dim} truncated={manifest['truncated_rows']:,} size={manifest['paper_output_bytes']/1e9:.2f}GB elapsed={manifest['elapsed_seconds']/3600:.2f}h", flush=True)
    print("All embedding runs complete.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
