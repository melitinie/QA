"""Запуск пайплайна ETL: загрузка -> очистка -> чанкинг."""

from pathlib import Path

from .chunker import Tokenizer, chunk_documents
from .parsers import load_documents


def run_etl(
    pdf_dir: Path,
    html_urls: list[str] | None = None,
    chunk_size: int = 500,
    overlap: int = 80,
    tokenizer: Tokenizer | None = None,
) -> list[dict]:
    documents = load_documents(pdf_dir, html_urls)
    chunks = chunk_documents(
        documents, chunk_size=chunk_size, overlap=overlap, tokenizer=tokenizer
    )
    return [c.to_dict() for c in chunks]


if __name__ == "__main__":
    import argparse
    import json

    parser = argparse.ArgumentParser(description="ETL: PDF/HTML -> chunks (JSON)")
    parser.add_argument("pdf_dir", type=Path, help="Папка с PDF-документами")
    parser.add_argument("--urls", nargs="*", default=None, help="URL веб-страниц")
    parser.add_argument("--chunk-size", type=int, default=500)
    parser.add_argument("--overlap", type=int, default=80)
    parser.add_argument("--output", type=Path, default=Path("chunks.json"))
    args = parser.parse_args()

    result = run_etl(
        pdf_dir=args.pdf_dir,
        html_urls=args.urls,
        chunk_size=args.chunk_size,
        overlap=args.overlap,
    )
    with args.output.open("w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(f"Created {len(result)} chunks -> {args.output}")