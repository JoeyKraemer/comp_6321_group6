"""Check embedded Parquet files from the Kaggle notebook before loading them.

- every file readable, 384-dim, L2-normalized vectors, no duplicate arxiv_id
- query papers are not in the corpus
- a sample re-embedded on this machine matches the stored vectors, so query
  embeddings computed locally (agent, benchmarks) line up with the corpus

Usage:
    python embeddings/verify_embeddings.py D:/arxiv/arxiv_embedded
    python embeddings/verify_embeddings.py D:/arxiv/arxiv_embedded --sample 200
"""

import argparse
import glob
import json
import os

import numpy as np
import pyarrow.parquet as pq


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("folder")
    parser.add_argument("--sample", type=int, default=100,
                        help="papers to re-embed locally for the consistency check")
    args = parser.parse_args()

    manifest_path = os.path.join(args.folder, "manifest.json")
    manifest = json.load(open(manifest_path)) if os.path.exists(manifest_path) else {}
    if manifest:
        print("manifest:", {k: manifest[k] for k in ("model", "sentence_transformers", "device",
                                                     "max_seq_length", "corpus_papers", "query_papers")
                            if k in manifest})

    files = sorted(glob.glob(os.path.join(args.folder, "papers-*.parquet")))
    if not files:
        raise SystemExit(f"No papers-*.parquet files in {args.folder}")

    ids, rows, bad_dims, worst_norm = set(), 0, 0, 0.0
    for path in files:
        table = pq.read_table(path, columns=["arxiv_id", "embedding"])
        file_ids = table.column("arxiv_id").to_pylist()
        dup = len(file_ids) - len(set(file_ids)) + len(ids & set(file_ids))
        if dup:
            raise SystemExit(f"{dup} duplicate arxiv_id values in {os.path.basename(path)}")
        ids.update(file_ids)
        vectors = table.column("embedding").to_pylist()
        bad_dims += sum(len(v) != 384 for v in vectors)
        norms = np.linalg.norm(np.array([v for v in vectors if len(v) == 384], dtype="float32"), axis=1)
        worst_norm = max(worst_norm, float(np.abs(norms - 1).max()))
        rows += len(file_ids)
    print(f"corpus: {len(files)} files, {rows:,} papers, {bad_dims} wrong-size vectors, "
          f"max |norm - 1| = {worst_norm:.1e}")

    query_path = os.path.join(args.folder, "queries.parquet")
    if os.path.exists(query_path):
        q_ids = set(pq.read_table(query_path, columns=["arxiv_id"]).column("arxiv_id").to_pylist())
        overlap = len(q_ids & ids)
        print(f"queries: {len(q_ids):,} papers, {overlap} also in the corpus")
        if overlap:
            raise SystemExit("Query papers must be held out of the corpus")

    from sentence_transformers import SentenceTransformer

    model = SentenceTransformer(manifest.get("model", "all-MiniLM-L6-v2"))
    model.max_seq_length = manifest.get("max_seq_length", 256)
    sample = pq.read_table(files[0]).slice(0, args.sample).to_pylist()
    local = model.encode([p["title"] + "\n" + p["abstract"] for p in sample],
                         normalize_embeddings=True, convert_to_numpy=True)
    stored = np.array([p["embedding"] for p in sample], dtype="float32")
    similarity = (local * stored).sum(axis=1)
    print(f"re-embedded {len(sample)} papers locally: cosine similarity to stored "
          f"min {similarity.min():.5f}, mean {similarity.mean():.5f}")
    if similarity.min() < 0.999:
        raise SystemExit("Local embeddings do not match the stored ones; check model and settings")

    if bad_dims or worst_norm > 1e-3:
        raise SystemExit("Some vectors have the wrong size or are not normalized")
    print("OK: files are consistent and match local query embeddings")


if __name__ == "__main__":
    main()
