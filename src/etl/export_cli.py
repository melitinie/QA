"""Экспорт страниц вуза в Markdown по списку URL.

Пример:
  python -m src.etl.export_cli urls.txt --out-dir md_export
  python -m src.etl.export_cli --url https://... --url https://... --out-dir md_export
"""
from __future__ import annotations

import argparse
import re
import time
from pathlib import Path

from bs4 import BeautifulSoup

from .cleaner import clean_title
from .crawler import CrawlConfig, SiteCrawler, fetch_html, normalize_url
from .markdown import html_to_markdown

_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def _slugify(text: str, used: set[str]) -> str:
    parts = []
    for ch in (text or "").strip().lower():
        if ch in _TRANSLIT:
            parts.append(_TRANSLIT[ch])
        elif ch.isalnum():
            parts.append(ch)
        else:
            parts.append("-")
    name = re.sub(r"-{2,}", "-", "".join(parts)).strip("-") or "page"
    base = name[:80].rstrip("-")
    variant = base
    n = 1
    while variant in used:
        n += 1
        variant = f"{base}-{n}"
    used.add(variant)
    return variant


def _read_urls(path: Path) -> list[str]:
    urls = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            urls.append(line)
    return urls


def main() -> None:
    parser = argparse.ArgumentParser(description="Экспорт страниц в Markdown")
    parser.add_argument("urls_file", nargs="?", type=Path, help="файл со ссылками (по одной в строке)")
    parser.add_argument("--url", action="append", default=[], dest="extra_urls")
    parser.add_argument("--out-dir", type=Path, default=Path("md_export"))
    parser.add_argument("--delay", type=float, default=1.0)
    args = parser.parse_args()

    urls: list[str] = list(args.extra_urls)
    if args.urls_file:
        urls.extend(_read_urls(args.urls_file))
    if not urls:
        parser.error("укажите urls_file или --url")

    # дедупликация по нормализованному URL (с сохранением порядка)
    seen_urls: set[str] = set()
    unique: list[str] = []
    for raw in urls:
        norm = normalize_url(raw)
        if norm not in seen_urls:
            seen_urls.add(norm)
            unique.append(norm)

    config = CrawlConfig(request_delay=args.delay, output_jsonl=Path("unused.jsonl"))
    crawler = SiteCrawler(config)
    out_dir = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    used: set[str] = set()
    for idx, url in enumerate(unique, start=1):
        print(f"\n[{idx}/{len(unique)}] {url}")
        try:
            html = fetch_html(url, config)
            soup = BeautifulSoup(html, "lxml")
            crawler._remove_noise(soup)
            node = crawler._content_node(soup)
            if node is None:
                print("  [SKIP] нет контентного блока")
                continue
            title = clean_title(crawler._page_title(soup, node, url))
            body = html_to_markdown(node)
            if not body.strip():
                print("  [SKIP] пустая страница")
                continue
            slug = _slugify(title, used)
            path = out_dir / f"{slug}.md"
            yaml_title = title.replace('"', "'")
            path.write_text(
                f'---\ntitle: "{yaml_title}"\nurl: {url}\n---\n\n{body}\n',
                encoding="utf-8",
            )
            print(f"  [OK] {len(body)} chars -> {path.name}")
        except Exception as exc:  # noqa: BLE001 - одна битая страница не должна рвать обход
            print(f"  [ERROR] {type(exc).__name__}: {exc}")
        time.sleep(config.request_delay)


if __name__ == "__main__":
    main()