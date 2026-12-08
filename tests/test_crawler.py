import json
from pathlib import Path

import pytest

from src.etl import crawler as crawler_mod
from src.etl.crawler import (
    CrawlConfig,
    _PdfResponseError,
    extract_pdf_text,
    fetch_html,
    normalize_url,
    render_text,
)
from src.etl.parsers import ParsingError

SITEMAP = "https://x.test/sitemap"
BASE = "https://x.test"
HOME = "https://x.test/foreign/"
DETAIL = "https://x.test/foreign/detail/"
OTHER = "https://x.test/other/"
PDF_URL = "https://x.test/files/regulations.pdf"
DLOAD = "https://x.test/files/download/"

SITEMAP_HTML = """<html><body>
<p><a href="/foreign/">Иностранным абитуриентам</a></p>
<p><a href="/other/">Другое</a></p>
</body></html>"""

HOME_HTML = """<html><head><title>Home title</title></head>
<body><header><nav>МЕНЮ</nav></header>
<div class="cookie-banner">Мы используем cookie</div>
<article><h1>Прием иностранных граждан</h1>
<p>Описание поступления.</p>
<ul><li>Первый пункт</li><li>Второй пункт</li></ul>
<table><tr><th>Срок</th><th>Документ</th></tr>
<tr><td>Июль</td><td>Заявление</td></tr></table>
<details><summary>Правила пребывания</summary><p>Скрытый текст аккордеона.</p></details>
<a href="/foreign/detail/">Подробнее</a>
<a href="/files/regulations.pdf">Скачать регламент</a>
</article>
<footer>ПОДВАЛ</footer>
</body></html>"""

DETAIL_HTML = """<html><head><title>Detail</title></head><body>
<article><h1>Детали</h1><p>Правила приема.</p></article>
</body></html>"""

EMPTY_HTML = """<html><head><title>Пусто</title></head><body>
<nav>Только меню</nav>
</body></html>"""


def _make_pdf(text: str) -> bytes:
    """Минимальный валидный PDF с одной строкой текста (для тестов)."""
    content = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    header = b"%PDF-1.4\n"
    obj1 = b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
    obj2 = b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
    obj3 = (
        b"3 0 obj\n"
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>\n"
        b"endobj\n"
    )
    obj4 = (
        b"4 0 obj\n<< /Length " + str(len(content)).encode()
        + b" >>\nstream\n" + content + b"\nendstream\nendobj\n"
    )
    obj5 = b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n"
    objects = [obj1, obj2, obj3, obj4, obj5]

    offsets = [0] * (len(objects) + 1)
    pos = len(header)
    for i, obj in enumerate(objects, start=1):
        offsets[i] = pos
        pos += len(obj)
    xref_start = pos
    entries = b"0000000000 65535 f \n"
    for off in offsets[1:]:
        entries += f"{off:010d} 00000 n \n".encode()
    xref = b"xref\n0 " + str(len(objects) + 1).encode() + b"\n" + entries
    trailer = (
        b"trailer\n<< /Size " + str(len(objects) + 1).encode()
        + b" /Root 1 0 R >>\nstartxref\n" + str(xref_start).encode() + b"\n%%EOF\n"
    )
    return header + b"".join(objects) + xref + trailer


class _FakeResponse:
    def __init__(self, content: bytes, content_type: str) -> None:
        self.content = content
        self.headers = {"content-type": content_type}
        self.text = content.decode("latin-1")

    def raise_for_status(self) -> None:
        return None


class _FakeClient:
    def __init__(self, sentinel=0, *args, **kwargs) -> None:
        self._sentinel = sentinel

    def __enter__(self):
        return self

    def __exit__(self, *args) -> bool:
        return False

    def get(self, url):
        return _FakeResponse(self._sentinel, "text/html")


def _make_pages_by_url() -> dict[str, str]:
    return {SITEMAP: SITEMAP_HTML, HOME: HOME_HTML, DETAIL: DETAIL_HTML}


def _crawler(monkeypatch, config, pages, pdf_bytes=None, raise_on=()):
    def fake_fetch_html(url, config):
        if url in raise_on:
            raise ParsingError(f"boom {url}")
        return pages.get(url, "<html><body></body></html>")

    monkeypatch.setattr(crawler_mod, "fetch_html", fake_fetch_html)
    if pdf_bytes is not None:
        monkeypatch.setattr(crawler_mod, "fetch_pdf_bytes", lambda url, config: pdf_bytes)
    return crawler_mod.SiteCrawler(config)


def _default_config(tmp_path, max_depth=2) -> CrawlConfig:
    return CrawlConfig(
        sitemap_url=SITEMAP,
        base_url=BASE,
        allowed_hosts=("x.test",),
        include_prefixes=("/foreign/",),
        max_depth=max_depth,
        request_delay=0.0,
        output_jsonl=tmp_path / "out.jsonl",
        pdf_dir=tmp_path / "pdf",
    )


def test_normalize_url_normalizes_and_deduplicates():
    assert normalize_url("https://x.test/foreign/page?q=1#frag") == "https://x.test/foreign/page/"
    assert normalize_url("https://x.test/foreign/") == "https://x.test/foreign/"
    assert normalize_url("https://x.test/files/a.pdf?download=1") == "https://x.test/files/a.pdf"
    assert normalize_url("HTTP://X.TEST/Foreign") == "http://x.test/Foreign/"
    assert normalize_url("http://x.test/foreign/page.") == "http://x.test/foreign/page."


def test_fetch_html_detects_pdf_content_type(monkeypatch):
    data = _make_pdf("Hello PDF")
    monkeypatch.setattr(crawler_mod.httpx, "Client", lambda *a, **k: _FakeClient(data))
    with pytest.raises(_PdfResponseError) as exc_info:
        fetch_html("https://x.test/any", CrawlConfig(allowed_hosts=("x.test",)))
    assert exc_info.value.data == data


def test_fetch_html_returns_text_for_html(monkeypatch):
    body = b"<html><body>ok</body></html>"
    monkeypatch.setattr(crawler_mod.httpx, "Client", lambda *a, **k: _FakeClient(body))
    assert "ok" in fetch_html("https://x.test/any", CrawlConfig(allowed_hosts=("x.test",)))


def test_extract_pdf_text_parses_minimal_pdf():
    assert "Hello PDF world" in extract_pdf_text(_make_pdf("Hello PDF world"))


def test_render_text_preserves_structure_and_hidden_text():
    soup = crawler_mod.BeautifulSoup(HOME_HTML, "lxml")
    crawler_mod.SiteCrawler(_default_config_custom())._remove_noise(soup)
    node = crawler_mod.SiteCrawler(_default_config_custom())._content_node(soup)
    text = render_text(node)

    assert "# Прием иностранных граждан" in text
    assert "Описание поступления." in text
    assert "Срок | Документ" in text
    assert "Июль | Заявление" in text
    assert "Скрытый текст аккордеона." in text
    assert "• Первый пункт" in text
    assert "• Второй пункт" in text


def _default_config_custom() -> CrawlConfig:
    return CrawlConfig(
        sitemap_url=SITEMAP, base_url=BASE, allowed_hosts=("x.test",),
        include_prefixes=("/foreign/",), request_delay=0.0,
    )


def test_process_html_cleans_noise_and_builds_metadata(monkeypatch):
    config = _default_config_custom()
    monkeypatch.setattr(crawler_mod, "fetch_html", lambda url, config: HOME_HTML)
    crawler = crawler_mod.SiteCrawler(config)
    record, links = crawler._process_html(HOME, SITEMAP)

    assert record is not None
    assert record["url"] == HOME
    assert record["parent_url"] == SITEMAP
    assert record["title"] == "Прием иностранных граждан"
    assert record["content_type"] == "text/html"
    assert "Описание поступления." in record["raw_text"]
    assert "МЕНЮ" not in record["raw_text"]
    assert "ПОДВАЛ" not in record["raw_text"]
    assert "cookie" not in record["raw_text"].lower()
    assert any(l.url == PDF_URL and l.is_pdf for l in links)
    assert any(l.url == DETAIL and not l.is_pdf for l in links)


def test_process_html_skips_empty_content(monkeypatch):
    config = _default_config_custom()
    monkeypatch.setattr(crawler_mod, "fetch_html", lambda url, config: EMPTY_HTML)
    crawler = crawler_mod.SiteCrawler(config)
    record, links = crawler._process_html(HOME, SITEMAP)
    assert record is None
    assert links == []
    assert crawler.stats["skipped"] == 1


def test_remove_noise_handles_tag_with_null_attrs():
    from bs4.element import Tag

    soup = crawler_mod.BeautifulSoup("<body><article><p>X</p></article></body>", "lxml")
    weird = Tag(name="div", parser=soup)
    weird.attrs = None
    soup.body.insert(0, weird)
    cookie = Tag(name="div", attrs={"class": ["cookie-banner"]})
    cookie.string = "Мы используем cookie"
    soup.body.insert(0, cookie)

    crawler = crawler_mod.SiteCrawler(_default_config_custom())
    crawler._remove_noise(soup)
    assert crawler._content_node(soup).get_text(strip=True) == "X"


def test_crawl_writes_html_and_pdf_records(monkeypatch, tmp_path):
    config = _default_config(tmp_path)
    crawler = _crawler(monkeypatch, config, _make_pages_by_url(), pdf_bytes=_make_pdf("Hello PDF world"))
    records = crawler.run()

    assert len(records) == 3
    assert crawler.stats["pages"] == 2
    assert crawler.stats["pdfs"] == 1
    assert crawler.stats["errors"] == 0

    html = [r for r in records if r["content_type"] == "text/html"]
    pdfs = [r for r in records if r["content_type"] == "application/pdf"]
    assert {r["url"] for r in html} == {HOME, DETAIL}
    assert len(pdfs) == 1

    doc = pdfs[0]
    assert doc["url"] == PDF_URL
    assert doc["parent_url"] == SITEMAP
    assert doc["associated_page_url"] == HOME
    assert doc["pdf_name"] == "regulations.pdf"
    assert doc["source_type"] == "pdf"
    assert "Hello PDF world" in doc["raw_text"]

    lines = config.output_jsonl.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 3
    for line in lines:
        obj = json.loads(line)
        assert set(obj) >= {"url", "parent_url", "title", "content_type", "raw_text"}


def test_crawl_respects_max_depth(monkeypatch, tmp_path):
    config = _default_config(tmp_path, max_depth=1)
    calls = []

    def fake_fetch_html(url, config):
        calls.append(url)
        return _make_pages_by_url().get(url, "<html><body></body></html>")

    monkeypatch.setattr(crawler_mod, "fetch_html", fake_fetch_html)
    monkeypatch.setattr(crawler_mod, "fetch_pdf_bytes", lambda url, config: _make_pdf("x"))
    crawler = crawler_mod.SiteCrawler(config)
    records = crawler.run()

    assert DETAIL not in calls
    assert {r["url"] for r in records if r["content_type"] == "text/html"} == {HOME}


def test_crawl_skips_external_prefixes(monkeypatch, tmp_path):
    config = _default_config(tmp_path)
    calls = []

    def fake_fetch_html(url, config):
        calls.append(url)
        return _make_pages_by_url().get(url, "<html><body></body></html>")

    monkeypatch.setattr(crawler_mod, "fetch_html", fake_fetch_html)
    monkeypatch.setattr(crawler_mod, "fetch_pdf_bytes", lambda url, config: _make_pdf("x"))
    crawler = crawler_mod.SiteCrawler(config)
    crawler.run()

    assert OTHER not in calls


def test_crawl_handles_fetch_errors_and_continues(monkeypatch, tmp_path):
    config = _default_config(tmp_path)
    crawler = _crawler(
        monkeypatch, config, _make_pages_by_url(),
        pdf_bytes=_make_pdf("Hello"), raise_on=(DETAIL,),
    )
    records = crawler.run()

    assert crawler.stats["errors"] == 1
    assert not any(r["url"] == DETAIL for r in records)
    assert any(r["url"] == HOME for r in records)


def test_crawl_handles_duplicate_urls_once(monkeypatch, tmp_path):
    config = _default_config(tmp_path)
    calls = []
    sitemap_with_dup = SITEMAP_HTML + """<p><a href="/foreign/">Дубликат</a></p>"""
    expected_pages = dict(_make_pages_by_url())
    expected_pages[SITEMAP] = sitemap_with_dup

    def fake_fetch_html(url, config):
        calls.append(url)
        return expected_pages.get(url, "<html><body></body></html>")

    monkeypatch.setattr(crawler_mod, "fetch_html", fake_fetch_html)
    monkeypatch.setattr(crawler_mod, "fetch_pdf_bytes", lambda url, config: _make_pdf("x"))
    records = crawler_mod.SiteCrawler(config).run()

    assert calls.count(HOME) == 1
    assert len([r for r in records if r["content_type"] == "text/html"]) == 2


def test_crawl_excludes_other_hosts_and_binary_files(monkeypatch, tmp_path):
    config = _default_config(tmp_path)
    calls = []
    links_page = """<html><body><article>
    <p>Контент</p>
    <a href="https://enroll.x.test/sign-in">Подать заявку</a>
    <a href="/files/order-2024.doc">Приказ DOC</a>
    </article></body></html>"""

    def fake_fetch_html(url, config):
        calls.append(url)
        if url == SITEMAP:
            return SITEMAP_HTML
        if url == HOME:
            return links_page
        return "<html><body></body></html>"

    monkeypatch.setattr(crawler_mod, "fetch_html", fake_fetch_html)
    records = crawler_mod.SiteCrawler(config).run()

    assert calls.count(HOME) == 1
    assert not any("enroll.x.test" in r["url"] for r in records)
    assert not any(r["url"].endswith(".doc") for r in records)
    assert {r["url"] for r in records} == {HOME}


def test_crawl_excludes_configured_prefixes(monkeypatch, tmp_path):
    config = CrawlConfig(
        sitemap_url=SITEMAP,
        base_url=BASE,
        allowed_hosts=("x.test",),
        include_prefixes=("/foreign/",),
        exclude_prefixes=("/foreign/excluded/", "/media/news/"),
        request_delay=0.0,
        output_jsonl=tmp_path / "out.jsonl",
        pdf_dir=tmp_path / "pdf",
    )
    calls = []
    excluded = "https://x.test/foreign/excluded/page/"
    htm = """<html><body><article><p>Контент</p>
    <a href="/foreign/excluded/page/">Скрытый раздел</a>
    <a href="/media/news/novost/">Новость</a>
    <a href="/foreign/detail/">Подробнее</a>
    </article></body></html>"""
    pages = {SITEMAP: SITEMAP_HTML, HOME: htm, DETAIL: DETAIL_HTML}

    def fake_fetch_html(url, config):
        calls.append(url)
        return pages.get(url, "<html><body></body></html>")

    monkeypatch.setattr(crawler_mod, "fetch_html", fake_fetch_html)
    monkeypatch.setattr(crawler_mod, "fetch_pdf_bytes", lambda url, config: _make_pdf("x"))
    records = crawler_mod.SiteCrawler(config).run()

    assert excluded not in calls
    assert not any(excluded in r["url"] for r in records)
    assert DETAIL in [r["url"] for r in records]


def test_crawl_saves_pdf_files(monkeypatch, tmp_path):
    config = _default_config(tmp_path)
    payload = _make_pdf("Saved PDF")
    monkeypatch.setattr(crawler_mod, "fetch_html", lambda url, config: _make_pages_by_url().get(url, "<html><body></body></html>"))
    monkeypatch.setattr(crawler_mod, "fetch_pdf_bytes", lambda url, config: payload)
    records = crawler_mod.SiteCrawler(config).run()

    pdfs = [r for r in records if r["content_type"] == "application/pdf"]
    assert len(pdfs) == 1
    doc = pdfs[0]
    local = Path(doc["local_path"])
    assert local.is_file()
    assert local.read_bytes() == payload
    assert "Saved PDF" in doc["raw_text"]

    files = list(config.pdf_dir.iterdir())
    assert len(files) == 1
    assert any(f.name.startswith("regulations-") and f.name.endswith(".pdf") for f in files)


def test_crawl_treats_pdf_served_as_html(monkeypatch, tmp_path):
    config = _default_config(tmp_path)
    pdf_data = _make_pdf("Redirected PDF")
    expected_pages = dict(_make_pages_by_url())
    expected_pages[HOME] = HOME_HTML.replace("regulations.pdf", "download")

    def fake_fetch_html(url, config):
        if url == DLOAD:
            raise _PdfResponseError(pdf_data)
        return expected_pages.get(url, "<html><body></body></html>")

    monkeypatch.setattr(crawler_mod, "fetch_html", fake_fetch_html)
    monkeypatch.setattr(crawler_mod, "fetch_pdf_bytes", lambda url, config: b"")
    records = crawler_mod.SiteCrawler(config).run()

    pdfs = [r for r in records if r["content_type"] == "application/pdf"]
    assert len(pdfs) == 1
    assert pdfs[0]["url"] == DLOAD
    assert pdfs[0]["associated_page_url"] == HOME
    assert "Redirected PDF" in pdfs[0]["raw_text"]