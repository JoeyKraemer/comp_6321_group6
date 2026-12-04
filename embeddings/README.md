# Embedding the arXiv dataset

Embedding a million abstracts on a laptop CPU takes about 17 hours
(~16 papers/s). On a free Kaggle GPU it takes minutes, and the arXiv dataset
is already on Kaggle, so nothing has to be uploaded.

The finished output (1M papers + 1,000 queries) is published as a public
Kaggle dataset, so you only need the notebook to make a different or larger set:
<https://www.kaggle.com/datasets/bluedragonz/arxiv-1m-minilm-embeddings>

## Files

| File | Purpose |
|---|---|
| `kaggle_embed_arxiv.ipynb` | Kaggle notebook: embeds the most recent papers on a GPU, writes Parquet |
| `verify_embeddings.py` | Local check of the downloaded files before loading them |

## Embedding settings

These must be identical for the stored papers and for every query embedding
(agent, benchmarks), otherwise distances are meaningless:

- model `all-MiniLM-L6-v2` (384 dimensions), `sentence-transformers` 6.3.0
- text: `title + "\n" + abstract`, whitespace collapsed
- max 256 tokens (the model default), L2-normalized, float32

## 1. Run the notebook on Kaggle

1. Kaggle → *Create* → *Import Notebook* → upload `kaggle_embed_arxiv.ipynb`.
2. *Add Input* → search **Cornell-University/arxiv** → add it.
3. *Settings*: *Accelerator* **GPU T4 x2** (or P100), *Internet* **on**.
   GPU and internet need a phone-verified Kaggle account.
4. *Save Version* → *Save & Run All (Commit)*. This runs in the background,
   so the browser can be closed.

The notebook selects the 1,001,000 most recent papers by first-version date,
holds 1,000 of them out at random as benchmark queries, and writes:

| Output | Contents |
|---|---|
| `papers-000.parquet` ... `papers-019.parquet` | corpus, 50,000 papers per file |
| `queries.parquet` | 1,000 held-out papers (not in the corpus) |
| `manifest.json` | model, library versions, settings |

Parquet columns: `arxiv_id`, `title`, `abstract`, `categories` (list),
`published` (first-version date), `update_date`, `embedding` (384 floats).

## 2. Download the output

From the notebook's *Output* tab, or with the Kaggle CLI:

    kaggle kernels output <your-username>/<notebook-slug> -p D:/arxiv/arxiv_embedded

## 3. Verify

    python embeddings/verify_embeddings.py D:/arxiv/arxiv_embedded

It checks sizes, normalization and duplicates, that queries are held out, and
re-embeds 100 papers on the local CPU to confirm the vectors match.

## 4. Load

Load the Parquet files into ClickHouse with the embeddings in the same insert.
The HNSW index rejects rows with empty embeddings, so do not insert first and
embed later.

Main cluster (2 shards x 2 replicas): `python scripts/load_embedded.py
D:/arxiv/arxiv_embedded --recreate`.
Benchmark cluster (1/2/3 shards): `python bench/load_bench.py` (see `bench/README.md`).
