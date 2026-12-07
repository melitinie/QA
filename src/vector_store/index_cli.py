"""CLI: загрузка чанков (JSON) в pgvector."""

import argparse
import json
from pathlib import Path

from src.common.config import get_settings
from src.vector_store.embedder import Embedder
from src.vector_store.store import VectorStore


def main() -> None:
    parser = argparse.ArgumentParser(description="Индексация чанков в pgvector")
    parser.add_argument("chunks", type=Path, help="JSON-файл с чанками (output etl_cli)")
    parser.add_argument("--reset", action="store_true", help="Очистить таблицу перед загрузкой")
    parser.add_argument("--batch", type=int, default=32, help="Batch для embedder")
    args = parser.parse_args()

    settings = get_settings()
    embedder = Embedder(settings.embedding_model)
    store = VectorStore(settings, embedder=embedder)

    store.create_schema()
    if args.reset:
        store.clear()
        print("Table cleared")

    chunks = json.loads(args.chunks.read_text(encoding="utf-8"))
    inserted = store.index_plain_chunks(chunks, batch_size=args.batch)
    print(f"Vectorized dimension: {embedder.dimension}")
    print(f"Inserted: {inserted}, total in DB: {store.count()}")


if __name__ == "__main__":
    main()