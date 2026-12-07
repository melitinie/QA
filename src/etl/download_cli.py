"""Скачивание всех PDF/DOCX-файлов, на которые ссылаются страницы из urls.txt.

Пример:
  python -m src.etl.download_cli md_export/urls.txt --out-dir downloads
"""
from __future__ import annotations

import argparse
import hashlib
import time
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from .crawler import (
    CrawlConfig,
    ParsingError,
    fetch_html,
    fetch_pdf_bytes,
    normalize_url,
)

_FILE_EXTS = {
    ".pdf", ".docx", ".doc", ".docm",
    ".xlsx", ".xls", ".xlsm", ".xlsb",
    ".ppt", ".pptx", ".pptm",
    ".zip", ".rar", ".7z",
}


def _read_urls(path: Path) -> list[str]:
    urls = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            urls.append(line)
    return urls


def _collect_file_links(page_url: str, html: str) -> list[str]:
    soup = BeautifulSoup(html, "lxml")
    found: list[str] = []
    for a in soup.find_all("a", href=True):
        href = (a.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        absolute = urljoin(page_url, href)
        if not absolute.lower().startswith(("http://", "https://")):
            continue
        if Path(urlparse(absolute).path).suffix.lower() in _FILE_EXTS:
            found.append(normalize_url(absolute))
    return found


def _safe_filename(url: str, used: set[str]) -> str:
    path = unquote(urlparse(url).path)
    name = path.rsplit("/", 1)[-1] or "file"
    # сохранить исходный суффикс/расширение
    if "." not in name:
        name += ".bin"
    if name in used:
        stem, dot, ext = name.rpartition(".")
        short = hashlib.md5(url.encode("utf-8")).hexdigest()[:6]
        name = f"{stem}-{short}{dot}{ext}"
    used.add(name)
    return name


def main() -> None:
    parser = argparse.ArgumentParser(description="Скачивание файлов со страниц")
    parser.add_argument("urls_file", type=Path)
    parser.add_argument("--out-dir", type=Path, default=Path("downloads"))
    parser.add_argument("--delay", type=float, default=1.0)
    args = parser.parse_args()

    config = CrawlConfig(request_delay=args.delay, output_jsonl=Path("unused.jsonl"))
    out_dir = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    pages = [normalize_url(u) for u in _read_urls(args.urls_file)]
    all_files: list[str] = []
    for i, page_url in enumerate(pages, start=1):
        try:
            html = fetch_html(page_url, config)
        except (ParsingError, httpx.HTTPError) as exc:
            print(f"[PAGE ERROR {i}/{len(pages)}] {exc}")
            continue
        links = _collect_file_links(page_url, html)
        print(f"[PAGE {i}/{len(pages)}] {page_url}: {len(links)} файл(ов)")
        for link in links:
            if link not in all_files:
                all_files.append(link)
        time.sleep(config.request_delay)

    print(f"\nУникальных файлов: {len(all_files)}")

    used: set[str] = set()
    stats: dict[str, int] = {}
    ok = 0
    errors = 0
    for i, url in enumerate(all_files, start=1):
        name = _safe_filename(url, used)
        target = out_dir / name
        ext = target.suffix.lower()
        if target.exists():
            print(f"  [{i}/{len(all_files)}] SKIP (уже есть) {name}")
            ok += 1
            stats[ext] = stats.get(ext, 0) + 1
            continue
        try:
            data = fetch_pdf_bytes(url, config)
            target.write_bytes(data)
            print(f"  [{i}/{len(all_files)}] OK {name} ({len(data)} B)")
            ok += 1
            stats[ext] = stats.get(ext, 0) + 1
        except (ParsingError, httpx.HTTPError) as exc:
            print(f"  [{i}/{len(all_files)}] ERROR {name}: {exc}")
            errors += 1
        time.sleep(config.request_delay)

    print("\n" + "=" * 60)
    print(f"DOWNLOADED/ALREADY: {ok}, FAILED: {errors}")
    print("STATS:", stats or "-")


if __name__ == "__main__":
    main()