"""Парсинг PDF и HTML в сырой текст."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import httpx
from bs4 import BeautifulSoup
from pypdf import PdfReader


class ParsingError(RuntimeError):
    pass


@dataclass(frozen=True)
class RawDocument:
    url: str
    title: str
    text: str


def parse_pdf(path: Path) -> str:
    try:
        reader = PdfReader(str(path))
    except Exception as exc:  # pypdf raises various exceptions
        raise ParsingError(f"Failed to open PDF {path}: {exc}") from exc
    pages = []
    for page in reader.pages:
        try:
            pages.append(page.extract_text() or "")
        except Exception as exc:
            raise ParsingError(f"Failed to extract text from {path}: {exc}") from exc
    return "\n\n".join(pages)


def parse_html(html: str) -> str:
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript", "header", "footer", "nav"]):
        tag.decompose()
    return soup.get_text("\n")


def fetch_html(url: str, timeout: float = 15.0) -> str:
    with httpx.Client(follow_redirects=True, timeout=timeout) as client:
        response = client.get(url)
        response.raise_for_status()
        return response.text


def parse_html_url(url: str) -> RawDocument:
    html = fetch_html(url)
    soup = BeautifulSoup(html, "lxml")
    title = soup.title.get_text(strip=True) if soup.title else url
    return RawDocument(url=url, title=title, text=parse_html(html))


def load_pdf_file(path: Path, url: str | None = None) -> RawDocument:
    return RawDocument(url=url or str(path), title=path.stem, text=parse_pdf(path))


def load_documents(
    pdf_dir: Path,
    html_urls: Iterable[str] | None = None,
) -> list[RawDocument]:
    """Загрузить все PDF из папки и веб-страницы по URL."""
    docs: list[RawDocument] = []
    errors: list[str] = []

    if pdf_dir.is_dir():
        for pdf in sorted(pdf_dir.glob("*.pdf")):
            try:
                docs.append(load_pdf_file(pdf))
            except ParsingError as exc:
                errors.append(str(exc))

    for url in html_urls or []:
        try:
            docs.append(parse_html_url(url))
        except (httpx.HTTPError, ParsingError) as exc:
            errors.append(f"{url}: {exc}")

    if errors:
        raise ParsingError("; ".join(errors))
    return docs