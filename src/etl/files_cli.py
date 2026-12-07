"""Конвертация скачанных файлов (pdf/doc/docx/docm/xls) в JSONL-корпус.

Записи совместимы с jsonl_cli (поля url/title/raw_text) и дополнительно несут
local_path/source_type. Файлы, уже представленные в spbstu_rag.jsonl
(по имени или содержимому), помечаются как дубликаты и в *_new.jsonl не попадают.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from urllib.parse import unquote, urlparse

from .office import WordComBatch, extract_docx_text, extract_xls_text, ocr_pdf_text
from .parsers import ParsingError, parse_pdf

FILE_EXTS = {".pdf", ".doc", ".docx", ".docm", ".xls"}
_LINK_RE = re.compile(r"\]\((https?://[^)\s]+)\)")
_KNOWN_DOWNLOAD_URLS = {
    "регламент медицинской помощи иностранным обучающимся — приказ № 528.doc":
        "https://www.spbstu.ru/upload/sveden/order-528-04-03-2025.DOC",
    "правила приёма на бакалавриат специалитет и магистратуру на 2026-2027 год.pdf":
        "https://www.spbstu.ru/upload/sveden/Pravila_priema.pdf",
}


def _basename(value: str) -> str:
    return unquote(Path(value or "").name).lower()


def basename_url_map(md_dir: Path, corpus: Path | None) -> dict[str, str]:
    """Имя файла (lowercase, декодированное) -> реальный URL из md/jsonl."""
    mapping: dict[str, str] = {}
    if corpus and corpus.is_file():
        for line in corpus.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            url = rec.get("url", "")
            mapping.setdefault(_basename(rec.get("pdf_name") or url), url)
    if md_dir.is_dir():
        for md in md_dir.glob("*.md"):
            for href in _LINK_RE.findall(md.read_text(encoding="utf-8")):
                base = _basename(urlparse(href).path)
                if Path(base).suffix.lower() in FILE_EXTS:
                    mapping.setdefault(base, href)
    return {**_KNOWN_DOWNLOAD_URLS, **mapping}


def _content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def convert_file(path: Path, word: WordComBatch) -> str:
    ext = path.suffix.lower()
    if ext == ".pdf":
        return parse_pdf(path)
    if ext in {".docx", ".docm"}:
        return extract_docx_text(path)
    if ext == ".doc":
        return word.extract(path)
    if ext == ".xls":
        return extract_xls_text(path)
    raise ParsingError(f"Unsupported extension: {ext}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Скачанные файлы -> JSONL-корпус для индексации"
    )
    parser.add_argument("--downloads-dir", type=Path, default=Path("md_export/downloads"))
    parser.add_argument("--md-dir", type=Path, default=Path("md_export"))
    parser.add_argument("--corpus", type=Path, default=Path("spbstu_rag.jsonl"))
    parser.add_argument("--out", type=Path, default=Path("downloads_corpus.jsonl"))
    parser.add_argument(
        "--txt-out",
        type=Path,
        default=None,
        help="Папка с читаемыми .txt-копиями каждого документа",
    )
    parser.add_argument(
        "--ocr",
        action="store_true",
        help="OCR для PDF без текстового слоя (сканов)",
    )
    args = parser.parse_args()

    mapping = basename_url_map(args.md_dir, args.corpus)
    known: set[str] = set()
    if args.corpus.is_file():
        for line in args.corpus.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            known.add(_basename(rec.get("pdf_name") or ""))
            known.add(_content_hash(rec.get("raw_text", "")))

    word = WordComBatch()
    records: list[dict] = []
    new_records: list[dict] = []
    lines: list[str] = []
    stats = {"ok": 0, "empty": 0, "error": 0, "new": 0, "dup": 0}
    try:
        files = sorted(p for p in args.downloads_dir.iterdir() if p.is_file())
        for path in files:
            if path.suffix.lower() not in FILE_EXTS:
                continue
            ext = path.suffix.lower()[1:]
            try:
                text = convert_file(path, word)
                if args.ocr and not text.strip() and ext == "pdf":
                    text = ocr_pdf_text(path)
            except ParsingError as exc:
                stats["error"] += 1
                lines.append(f"[!] {path.name}: {exc}")
                continue

            if not text.strip():
                stats["empty"] += 1
                lines.append(f"[ ] {path.name}: пусто (возможно, скан)")
                continue

            stats["ok"] += 1
            name = _basename(path.name)
            rec = {
                "url": mapping.get(name) or str(path.resolve()),
                "title": path.stem,
                "raw_text": text,
                "source_type": ext,
                "local_path": str(path.resolve()),
                "pdf_name": path.name,
            }
            records.append(rec)

            if name in known or _content_hash(text) in known:
                stats["dup"] += 1
                lines.append(f"[=] {path.name}: уже есть в корпусе ({len(text)} симв.)")
                continue

            stats["new"] += 1
            new_records.append(rec)
            lines.append(f"[+] {path.name}: {len(text)} симв.")
    finally:
        word.close()

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
        encoding="utf-8",
    )
    new_path = args.out.with_name(args.out.stem + "_new.jsonl")
    new_path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in new_records) + "\n",
        encoding="utf-8",
    )

    report = args.out.with_name(args.out.stem + "_report.txt")
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")

    txt_count = 0
    if args.txt_out:
        args.txt_out.mkdir(parents=True, exist_ok=True)
        for rec in records:
            target = args.txt_out / (Path(rec["pdf_name"]).stem + ".txt")
            target.write_text(rec["raw_text"], encoding="utf-8")
            txt_count += 1

    print(f"Всего обработано: {stats}")
    print(f"Корпус: {args.out} ({len(records)})")
    print(f"Новые (для индекса): {new_path} ({len(new_records)})")
    if args.txt_out:
        print(f".txt-копии: {args.txt_out} ({txt_count})")
    print(f"Отчёт: {report}")


if __name__ == "__main__":
    main()
