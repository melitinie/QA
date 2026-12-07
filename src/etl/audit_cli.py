"""Аудит полноты: все ли документы/страницы, на которые ссылаются
страницы датасета, присутствуют в индексе (spbstu_rag.jsonl) и локально.

Пример:
  python -m src.etl.audit_cli --md-dir md_export --jsonl spbstu_rag.jsonl \
      --downloads-dir md_export/downloads
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from urllib.parse import unquote, urlparse

from .crawler import normalize_url
from .download_cli import _FILE_EXTS
from .link_names import iter_links

_IMG_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".ico", ".bmp", ".avif"}
_MAIN_HOSTS = ("spbstu.ru",)
_ENGLISH_HOST = "english.spbstu.ru"
_SERVICE_HOSTS = (
    "college.spbstu.ru", "edudoc.spbstu.ru", "enroll.spbstu.ru",
    "summerschool.spbstu.ru", "studcamp.spbstu.ru", "do.spbstu.ru",
    "library.spbstu.ru", "hum.spbstu.ru", "iep.spbstu.ru", "opendoors.spbstu.ru",
    "ie.spbstu.ru", "ice.spbstu.ru", "gifu.spbstu.ru",
)


def _collect_links(md_dir: Path) -> dict[str, list[tuple[str, str]]]:
    result: dict[str, list[tuple[str, str]]] = {}
    for path in sorted(md_dir.glob("*.md")):
        seen: set[str] = set()
        items: list[tuple[str, str]] = []
        for anchor, href in iter_links(path.read_text(encoding="utf-8")):
            if href not in seen:
                seen.add(href)
                items.append((anchor, href))
        result[path.name] = items
    return result


def _indexed_sets(jsonl_path: Path) -> tuple[set[str], set[str]]:
    pages, files = set(), set()
    if not jsonl_path.is_file():
        return pages, files
    with jsonl_path.open(encoding="utf-8") as fh:
        for line in fh:
            record = json.loads(line)
            norm = normalize_url(record["url"])
            if record.get("source_type") == "pdf":
                files.add(norm)
            else:
                pages.add(norm)
    return pages, files


def _downloaded_names(downloads_dir: Path) -> set[str]:
    if not downloads_dir.is_dir():
        return set()
    return {p.name.lower() for p in downloads_dir.iterdir() if p.is_file()}


def _ext(url: str) -> str:
    return Path(unquote(urlparse(url).path)).suffix.lower()


def _basename(url: str) -> str:
    return unquote(urlparse(url).path).rsplit("/", 1)[-1].lower()


def main() -> None:
    parser = argparse.ArgumentParser(description="Аудит полноты ссылок датасета")
    parser.add_argument("--md-dir", type=Path, default=Path("md_export"))
    parser.add_argument("--jsonl", type=Path, default=Path("spbstu_rag.jsonl"))
    parser.add_argument("--downloads-dir", type=Path, default=Path("md_export/downloads"))
    args = parser.parse_args()

    links_by_file = _collect_links(args.md_dir)
    indexed_pages, indexed_files = _indexed_sets(args.jsonl)
    downloaded = _downloaded_names(args.downloads_dir)

    total = imgs = ext_links = 0
    file_ok = file_no_index = file_no_local = file_missing = 0
    main_ok = main_missing = english = services = 0
    problems: list[str] = []

    for filename, items in sorted(links_by_file.items()):
        for anchor, href in items:
            total += 1
            extent = _ext(href)
            if extent in _IMG_EXTS:
                imgs += 1
                continue
            if extent in _FILE_EXTS:
                indexed = normalize_url(href) in indexed_files
                local = _basename(href) in downloaded
                if indexed and local:
                    file_ok += 1
                elif indexed and not local:
                    file_no_local += 1
                    problems.append(f"[F-NO-LOCAL] {filename}: {anchor!r} -> {href}")
                elif local and not indexed:
                    file_no_index += 1
                    problems.append(f"[F-NO-INDEX] {filename}: {_basename(href)} скачан, но НЕ в индексе")
                else:
                    file_missing += 1
                    problems.append(f"[F-MISSING] {filename}: {anchor!r} -> {href}")
                continue
            host = urlparse(href).netloc.lower()
            if host.endswith(_ENGLISH_HOST):
                english += 1
            elif host.endswith(_SERVICE_HOSTS):
                services += 1
            elif host.endswith(_MAIN_HOSTS):
                if normalize_url(href) in indexed_pages or normalize_url(href) in indexed_files:
                    main_ok += 1
                else:
                    main_missing += 1
                    problems.append(f"[P-MISSING] {filename}: {anchor!r} -> {href}")
            else:
                ext_links += 1

    print(f"\nВсего ссылок: {total}")
    print(f"  изображения (пропущены):        {imgs}")
    print(f"  внешние (вне spbstu.ru):        {ext_links}")
    print(f"  english.spbstu.ru (МОП/поступление): {english}")
    print(f"  сервисные поддомены (college/edudoc/enroll/summerschool/...): {services}")
    print(f"  файлы  ок (индекс+локально):    {file_ok}")
    print(f"  файлы  нет локального файла:    {file_no_local}")
    print(f"  файлы  скачаны, НЕ в индексе:   {file_no_index}")
    print(f"  файлы  нет нигде:               {file_missing}")
    print(f"  страницы http://www.spbstu.ru:  проиндексировано {main_ok}, НЕ проиндексировано {main_missing}")

    print("\nПроблемы (пробелы покрытия):")
    if problems:
        for p in problems:
            print(" ", p)
    else:
        print("  нет")


if __name__ == "__main__":
    main()