"""Краулер сайта по карте сайта для RAG: HTML-страницы + PDF-документы."""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import logging
import re
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup, Comment, NavigableString
from pypdf import PdfReader

from .cleaner import clean_text, clean_title
from .parsers import ParsingError

logging.getLogger("pypdf").setLevel(logging.ERROR)

DETAIL_KEYWORDS = (
    "подробнее",
    "читать далее",
    "читать здесь",
    "узнать больше",
    "узнать подробнее",
    "скачать регламент",
    "скачать",
    "здесь",
    "развернуть",
    "открыть",
    "перейти",
    "детальнее",
)

_DELETE_TAGS = {
    "script", "style", "noscript", "link", "meta",
    "header", "footer", "nav", "form", "iframe", "button",
    "svg", "canvas", "select", "input", "textarea", "aside",
}
_INLINE_TAGS = {
    "a", "b", "strong", "i", "em", "span", "u", "s", "small",
    "sub", "sup", "mark", "abbr", "code", "q", "label", "time",
    "cite", "dfn", "kbd", "var", "samp",
}
_BLOCK_TAGS = {
    "p", "div", "section", "article", "main", "blockquote",
    "figure", "figcaption", "address", "details", "summary",
}
_HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
_LIST_TAGS = {"ul", "ol", "dl"}

NOISE_SELECTORS = (
    ".menu-header", ".politech-header", ".navbar", ".navbar-right",
    ".inst-menu", ".audience-menu", ".polytech-mega-menu", ".mega-list",
    ".mega-inner", ".color-for-menu", ".uniPanel", ".breadcrumbs",
    ".breadcrumb", ".page-nav", ".paging", ".pagination", ".sidebar",
    ".left-sidebar", ".right-sidebar", ".share-block", ".share",
    ".related-pages", ".related-links", ".useful-links", ".social-share",
    ".footer-wrapper", ".footer-menu", ".footer-copyright", ".copyright",
    ".polytech-footer", ".banner", ".popup",
)

CONTENT_SELECTORS = (
    "article", ".page-content", ".content", ".main-content",
    ".inner-page-content", ".article-content", ".detail-text",
    ".bx_content", ".workarea", "#workarea", "main",
)

_BASE64_HEADS = (b"%PDF-", b"\x25\x50\x44\x46")

_BINARY_EXTENSIONS = {
    ".doc", ".docx", ".docm", ".dot", ".dotx", ".xls", ".xlsx",
    ".xlsm", ".xlsb", ".ppt", ".pptx", ".pptm", ".zip", ".rar",
    ".7z", ".tar", ".gz", ".jpg", ".jpeg", ".png", ".gif",
    ".webp", ".mp3", ".mp4", ".avi",
}
_PDF_FILENAME_CLEAN = re.compile(r"[^\w\-.]+")


@dataclass(frozen=True)
class CrawlConfig:
    sitemap_url: str = "https://www.spbstu.ru/site-map/"
    base_url: str = "https://www.spbstu.ru"
    allowed_hosts: tuple[str, ...] = ("www.spbstu.ru", "spbstu.ru")
    include_prefixes: tuple[str, ...] = (
        "/applicants/admission-of-foreign-citizens/",
        "/students/foreign-student/",
    )
    exclude_prefixes: tuple[str, ...] = (
        "/media/news/",
        "/university/about-the-university/personalities/",
        "/studorg/",
        "/graduates/",
        "/international-cooperation/general-information/proekt-polyspace/",
    )
    extra_urls: tuple[str, ...] = ()
    max_depth: int = 2
    request_delay: float = 1.0
    timeout: float = 30.0
    user_agent: str = "UniversityRagCrawler/0.1 (+research)"
    output_jsonl: Path = Path("spbstu_rag.jsonl")
    pdf_dir: Path = Path("spbstu_pdf")


@dataclass
class _Link:
    url: str
    anchor: str
    is_detail: bool
    is_pdf: bool


def normalize_url(raw: str) -> str:
    """Нормализовать URL для дедупликации: без query/fragment, единый slash."""
    parts = urlparse(raw)
    path = parts.path
    last = path.rsplit("/", 1)[-1]
    if path and not path.endswith("/") and "." not in last:
        path += "/"
    return f"{parts.scheme}://{parts.netloc.lower()}{path}"


class _PdfResponseError(ParsingError):
    """Сигнал: по URL ожидался HTML, а сервер вернул PDF."""

    def __init__(self, data: bytes) -> None:
        self.data = data
        super().__init__("Expected HTML, got a PDF response")


def fetch_html(url: str, config: CrawlConfig) -> str:
    last_error: Exception | None = None
    for _ in range(2):
        try:
            with httpx.Client(
                follow_redirects=True, timeout=config.timeout,
                headers={"User-Agent": config.user_agent},
            ) as client:
                response = client.get(url)
                response.raise_for_status()
                data = response.content
                content_type = (response.headers.get("content-type") or "").lower()
                if "pdf" in content_type or data.lstrip().startswith(_BASE64_HEADS):
                    raise _PdfResponseError(data)
                return response.text
        except httpx.HTTPError as exc:
            last_error = exc
            time.sleep(config.request_delay)
    raise ParsingError(f"Failed to fetch HTML {url}: {last_error}") from last_error


def fetch_pdf_bytes(url: str, config: CrawlConfig) -> bytes:
    last_error: Exception | None = None
    for _ in range(2):
        try:
            with httpx.Client(
                follow_redirects=True, timeout=config.timeout,
                headers={"User-Agent": config.user_agent},
            ) as client:
                response = client.get(url)
                response.raise_for_status()
                return response.content
        except httpx.HTTPError as exc:
            last_error = exc
            time.sleep(config.request_delay)
    raise ParsingError(f"Failed to fetch PDF {url}: {last_error}") from last_error


def extract_pdf_text(data: bytes) -> str:
    reader = PdfReader(io.BytesIO(data))
    pages = []
    for page in reader.pages:
        try:
            pages.append(page.extract_text() or "")
        except Exception as exc:  # pypdf can raise a variety of exceptions
            raise ParsingError(f"Failed to extract PDF text: {exc}") from exc
    return clean_text("\n\n".join(pages))


def _table_to_text(table) -> str:
    rows = []
    for tr in table.find_all("tr"):
        cells = tr.find_all(["th", "td"]) or tr.find_all("td")
        rows.append(" | ".join(" ".join(c.get_text(" ").split()) for c in cells))
    return "\n".join(r for r in rows if r)


def render_text(node) -> str:
    """Превратить узел DOM в текст с сохранением структуры (абзацы, списки,
    заголовки, таблицы). Скрытый текст аккордеонов/табов тоже в DOM и попадает
    в результат без эмуляции клика."""
    lines: list[str] = []
    current: list[str] = []

    def flush() -> None:
        if current:
            lines.append(" ".join(current))
            current.clear()

    def blank() -> None:
        flush()
        if lines and lines[-1] != "":
            lines.append("")

    def walk(el) -> None:
        for child in el.children:
            if isinstance(child, Comment):
                continue
            if isinstance(child, NavigableString):
                text = " ".join(str(child).split())
                if text:
                    current.append(text)
                continue
            name = child.name or ""
            if name in _DELETE_TAGS:
                continue
            if name == "br":
                flush()
            elif name == "img":
                alt = " ".join((child.get("alt") or "").split())
                if alt:
                    current.append(alt)
            elif name in _INLINE_TAGS:
                walk(child)
            elif name in _HEADING_TAGS:
                blank()
                text = " ".join(child.get_text(" ").split())
                if text:
                    lines.append("#" * int(name[1]) + " " + text)
                blank()
            elif name == "li":
                flush()
                current.append("•")
                walk(child)
                flush()
            elif name in _LIST_TAGS:
                blank()
                walk(child)
                blank()
            elif name == "table":
                blank()
                rendered = _table_to_text(child)
                if rendered:
                    lines.append(rendered)
                blank()
            elif name == "pre":
                blank()
                rendered = child.get_text("\n").rstrip()
                if rendered.strip():
                    lines.append(rendered)
                blank()
            elif name in _BLOCK_TAGS:
                blank()
                walk(child)
                blank()
            else:
                walk(child)

    walk(node)
    flush()
    text = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


class SiteCrawler:
    def __init__(self, config: CrawlConfig) -> None:
        self.config = config
        self.visited: set[str] = set()
        self.pdf_cache: dict[str, dict] = {}
        self.stats = {"pages": 0, "pdfs": 0, "skipped": 0, "errors": 0}

    def _is_excluded(self, url: str) -> bool:
        return any(
            url.startswith(normalize_url(self.config.base_url + prefix))
            for prefix in self.config.exclude_prefixes
        )

    def _collect_links(self, node, page_url: str) -> list[_Link]:
        links: list[_Link] = []
        for a in node.find_all("a", href=True):
            href = a.get("href", "").strip()
            lowered = href.lstrip().lower()
            if not href or lowered.startswith(("#", "javascript:", "mailto:", "tel:")):
                continue
            absolute = urljoin(page_url, href)
            parts = urlparse(absolute)
            if parts.scheme not in ("http", "https"):
                continue
            host = (parts.hostname or "").lower()
            if host not in self.config.allowed_hosts:
                continue
            norm = normalize_url(absolute)
            if self._is_excluded(norm):
                continue
            anchor = " ".join(a.get_text(" ").split())
            lower_path = norm.lower()
            if any(lower_path.endswith(ext) for ext in _BINARY_EXTENSIONS):
                continue
            is_pdf = lower_path.endswith(".pdf")
            is_detail = any(keyword in anchor.lower() for keyword in DETAIL_KEYWORDS)
            links.append(_Link(url=norm, anchor=anchor, is_detail=is_detail, is_pdf=is_pdf))
        return links

    def _remove_noise(self, soup: BeautifulSoup) -> None:
        for el in list(soup.find_all(True)):
            if getattr(el, "attrs", None) is None:
                el.attrs = {}
        for tag in list(soup.find_all(_DELETE_TAGS)):
            tag.decompose()
        for selector in NOISE_SELECTORS:
            for el in list(soup.select(selector)):
                el.decompose()
        for el in list(soup.find_all(True)):
            raw_attrs = getattr(el, "attrs", None) or {}
            combined = " ".join([
                " ".join(raw_attrs.get("class") or []),
                raw_attrs.get("id") or "",
            ]).lower()
            if any(part in combined for part in ("cookie", "consent", "privacy")):
                el.decompose()

    def _content_node(self, soup: BeautifulSoup):
        for selector in CONTENT_SELECTORS:
            el = soup.select_one(selector)
            if el is not None and el.get_text(strip=True):
                return el
        return soup.body or soup

    def _page_title(self, soup: BeautifulSoup, node, url: str) -> str:
        h1 = node.find("h1")
        if h1 is not None:
            text = " ".join(h1.get_text(" ").split())
            if text:
                return text
        if soup.title is not None:
            text = " ".join(soup.title.get_text(" ").split())
            if text:
                return text
        return url

    def _seed_urls(self) -> list[tuple[str, str | None]]:
        seeds: list[tuple[str, str | None]] = []
        for u in self.config.extra_urls:
            norm = normalize_url(u)
            if not self._is_excluded(norm):
                seeds.append((norm, self.config.sitemap_url))
        if not self.config.sitemap_url:
            return seeds
        html = fetch_html(self.config.sitemap_url, self.config)
        soup = BeautifulSoup(html, "lxml")
        self._remove_noise(soup)
        node = self._content_node(soup)
        for link in self._collect_links(node, self.config.sitemap_url):
            if link.is_pdf:
                continue
            if self.config.include_prefixes and not any(
                link.url.startswith(normalize_url(self.config.base_url + prefix))
                for prefix in self.config.include_prefixes
            ):
                continue
            seeds.append((link.url, self.config.sitemap_url))
        return seeds

    def _process_html(self, url: str, parent: str | None) -> tuple[dict | None, list[_Link]]:
        html = fetch_html(url, self.config)
        soup = BeautifulSoup(html, "lxml")
        self._remove_noise(soup)
        node = self._content_node(soup)
        raw_text = clean_text(render_text(node))
        record = {
            "url": url,
            "parent_url": parent,
            "title": clean_title(self._page_title(soup, node, url)),
            "content_type": "text/html",
            "raw_text": raw_text,
        }
        if not raw_text:
            self.stats["skipped"] += 1
            return None, []
        links = self._collect_links(node, url)
        return record, links

    def _process_pdf(
        self, url: str, associated_page: str, parent: str | None, data: bytes | None = None,
    ) -> dict | None:
        if url in self.pdf_cache:
            return None
        try:
            if data is None:
                data = fetch_pdf_bytes(url, self.config)
            raw_text = extract_pdf_text(data)
            pdf_name = urlparse(url).path.rsplit("/", 1)[-1]
            record = {
                "url": url,
                "parent_url": parent,
                "title": pdf_name,
                "content_type": "application/pdf",
                "raw_text": raw_text,
                "source_type": "pdf",
                "pdf_name": pdf_name,
                "associated_page_url": associated_page,
            }
            self.pdf_cache[url] = record
            if not raw_text:
                self.stats["skipped"] += 1
                return None
            record["local_path"] = str(self._save_pdf(url, data, pdf_name))
            return record
        except (ParsingError, httpx.HTTPError) as exc:
            self.stats["errors"] += 1
            print(f"  [PDF ERROR] {url}: {exc}")
            return None

    def _save_pdf(self, url: str, data: bytes, pdf_name: str) -> Path:
        self.config.pdf_dir.mkdir(parents=True, exist_ok=True)
        decoded = unquote(pdf_name)
        stem, ext = Path(decoded).stem, Path(decoded).suffix.lower()
        if ext != ".pdf":
            stem, ext = decoded, ".pdf"
        clean = _PDF_FILENAME_CLEAN.sub("_", stem).strip("_.") or "document"
        short = hashlib.sha1(url.encode("utf-8")).hexdigest()[:8]
        path = self.config.pdf_dir / f"{clean}-{short}.pdf"
        path.write_bytes(data)
        return path

    def run(self) -> list[dict]:
        records: list[dict] = []
        queue: deque[tuple[str, str | None, int]] = deque()
        for seed_url, seed_parent in self._seed_urls():
            queue.append((seed_url, seed_parent, 1))

        with self.config.output_jsonl.open("w", encoding="utf-8") as fh:
            while queue:
                url, parent, depth = queue.popleft()
                if url in self.visited:
                    continue
                self.visited.add(url)
                print(f"\n[Crawl] depth={depth} {url}")

                try:
                    record, links = self._process_html(url, parent)
                except _PdfResponseError as exc:
                    pdf_record = self._process_pdf(url, parent, parent, data=exc.data)
                    if pdf_record is not None:
                        fh.write(json.dumps(pdf_record, ensure_ascii=False) + "\n")
                        records.append(pdf_record)
                        self.stats["pdfs"] += 1
                        print(f"  [PDF] {url}")
                except (ParsingError, httpx.HTTPError) as exc:
                    self.stats["errors"] += 1
                    print(f"  [ERROR] {exc}")
                else:
                    if record is not None:
                        fh.write(json.dumps(record, ensure_ascii=False) + "\n")
                        records.append(record)
                        self.stats["pages"] += 1
                        print(f"  [OK] text={len(record['raw_text'])} chars")
                    for link in links:
                        if link.is_pdf:
                            pdf_record = self._process_pdf(link.url, url, parent)
                            if pdf_record is not None:
                                fh.write(json.dumps(pdf_record, ensure_ascii=False) + "\n")
                                records.append(pdf_record)
                                self.stats["pdfs"] += 1
                                print(f"  [PDF] {link.url}")
                        elif depth < self.config.max_depth:
                            queue.append((link.url, url, depth + 1))

                time.sleep(self.config.request_delay)

        return records


def crawl_site(config: CrawlConfig) -> list[dict]:
    return SiteCrawler(config).run()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Краулер по карте сайта -> JSON Lines (HTML + PDF)"
    )
    parser.add_argument("--sitemap-url", default=CrawlConfig.sitemap_url)
    parser.add_argument("--base-url", default=CrawlConfig.base_url)
    parser.add_argument("--allowed-host", action="append", default=[])
    parser.add_argument("--include-prefix", action="append", default=[])
    parser.add_argument("--exclude-prefix", action="append", default=[])
    parser.add_argument("--url", action="append", dest="extra_urls", default=[])
    parser.add_argument("--max-depth", type=int, default=2)
    parser.add_argument("--delay", type=float, default=1.0)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--output", type=Path, default=Path("spbstu_rag.jsonl"))
    parser.add_argument("--pdf-dir", type=Path, default=Path("spbstu_pdf"))
    args = parser.parse_args()

    config = CrawlConfig(
        sitemap_url=args.sitemap_url,
        base_url=args.base_url,
        allowed_hosts=tuple(args.allowed_host) or CrawlConfig.allowed_hosts,
        include_prefixes=tuple(args.include_prefix) or CrawlConfig.include_prefixes,
        exclude_prefixes=tuple(args.exclude_prefix) or CrawlConfig.exclude_prefixes,
        extra_urls=tuple(args.extra_urls),
        max_depth=args.max_depth,
        request_delay=args.delay,
        timeout=args.timeout,
        output_jsonl=args.output,
        pdf_dir=args.pdf_dir,
    )

    start = time.monotonic()
    records = crawl_site(config)
    elapsed = time.monotonic() - start
    html_count = sum(1 for r in records if r.get("content_type") == "text/html")
    pdf_count = sum(1 for r in records if r.get("content_type") == "application/pdf")
    print("\n" + "=" * 70)
    print(f"DONE: {len(records)} records -> {config.output_jsonl}")
    print(f"  HTML pages:   {html_count}")
    print(f"  PDFs:         {pdf_count}")
    print(f"  time:         {elapsed:.1f}s")
    print("=" * 70)


if __name__ == "__main__":
    main()