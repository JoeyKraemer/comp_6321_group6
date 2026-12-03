
import os
import clickhouse_connect
from sentence_transformers import SentenceTransformer

MODEL_NAME = "all-MiniLM-L6-v2"
BATCH_SIZE = 64

# One node from each shard
SHARD_PORTS = [8123, 8125]

model = SentenceTransformer(MODEL_NAME)

total_processed = 0

for port in SHARD_PORTS:
    client = clickhouse_connect.get_client(
        host="localhost",
        port=port,
        username="default",
        password=os.getenv("CLICKHOUSE_PASSWORD", "clickhouse")
    )

    print(f"\nProcessing shard on port {port}")

    while True:
        result = client.query(f"""
            SELECT id, title, abstract
            FROM arxiv.papers_local
            WHERE empty(embedding)
            ORDER BY id
            LIMIT {BATCH_SIZE}
        """)

        rows = result.result_rows

        if not rows:
            break

        texts = [
            title + "\n" + abstract
            for _, title, abstract in rows
        ]

        embeddings = model.encode(
            texts,
            batch_size=BATCH_SIZE,
            normalize_embeddings=True,
            show_progress_bar=False
        )

        ids = [row[0] for row in rows]

        map_entries = []

        for paper_id, vector in zip(ids, embeddings):
            values = ",".join(str(float(v)) for v in vector)
            map_entries.append(
                f"toUInt64({paper_id}), [{values}]"
            )

        map_sql = ",".join(map_entries)
        ids_sql = ",".join(str(i) for i in ids)

        client.command(
            f"""
            ALTER TABLE arxiv.papers_local
            UPDATE embedding = arrayMap(
                x -> toFloat32(x),
                map({map_sql})[id]
            )
            WHERE id IN ({ids_sql})
            AND empty(embedding)
            """,
            settings={
                "mutations_sync": 2,
                "max_query_size": 4194304
            }
        )

        total_processed += len(rows)

        print(f"Total embeddings generated: {total_processed}")

    client.close()

print("\nEmbedding generation completed.")
print(f"Total papers processed: {total_processed}")


