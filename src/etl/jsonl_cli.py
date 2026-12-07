"""Преобразование JSONL-датасета краулера в чанки (chunks.json) для pgvector."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .chunker import Chunker, Tokenizer
from .parsers import RawDocument


def jsonl_to_chunks(
    input_jsonl: Path,
    chunk_size: int = 500,
    overlap: int = 80,
    tokenizer: Tokenizer | None = None,
) -> list[dict]:
    """Читать записи краулера и нарезать из них чанки."""
    documents: list[RawDocument] = []
    with input_jsonl.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            record = json.loads(line)
            documents.append(
                RawDocument(
                    url=record["url"],
                    title=record.get("title") or record.get("pdf_name") or record["url"],
                    text=record.get("raw_text") or "",
                )
            )

    chunker = Chunker(chunk_size=chunk_size, overlap=overlap, tokenizer=tokenizer)
    chunks: list[dict] = []
    for doc in documents:
        chunks.extend(c.to_dict() for c in chunker.chunk_document(doc))
    return chunks


def main() -> None:
    parser = argparse.ArgumentParser(
        description="JSONL краулера -> chunks.json для src.vector_store.index_cli"
    )
    parser.add_argument("input_jsonl", type=Path, help="spbstu_rag.jsonl")
    parser.add_argument("--chunk-size", type=int, default=500)
    parser.add_argument("--overlap", type=int, default=80)
    parser.add_argument("--output", type=Path, default=Path("chunks.json"))
    args = parser.parse_args()

    chunks = jsonl_to_chunks(
        args.input_jsonl, chunk_size=args.chunk_size, overlap=args.overlap
    )
    with args.output.open("w", encoding="utf-8") as fh:
        json.dump(chunks, fh, ensure_ascii=False, indent=2)
    print(f"Created {len(chunks)} chunks -> {args.output}")


if __name__ == "__main__":
    main()