
import json
import zipfile
from pathlib import Path
from urllib.parse import unquote

from src.etl.chunker import Chunker
from src.etl.cleaner import clean_text
from src.etl.files_cli import basename_url_map
from src.etl.jsonl_cli import jsonl_to_chunks
from src.etl.link_names import (
    LinkNameResolver,
    clean_anchor,
    is_generic_anchor,
    iter_links,
    rewrite_links,
)
from src.etl.office import extract_docx_text
from src.etl.parsers import RawDocument


def _sample_text() -> str:
    return (
        "Правила приема абитуриентов утверждаются приказом ректора. "
        "Абитуриент подает заявление до 25 июля. "
        "Прием документов осуществляется через личный кабинет. "
        "Результаты конкурса публикуются на официальном сайте. "
        "Абитуриент вправе отозвать заявление в любой момент. "
        "Список зачисленных формируется в течение пяти рабочих дней."
    )


def test_clean_text_removes_artifacts():
    dirty = "Правила   приема   абитуриентов.\n\n\n\nАртефакт страницы 12."
    cleaned = clean_text(dirty)
    assert "Правила приема абитуриентов." in cleaned
    assert "Артефакт" in cleaned
    assert "  " not in cleaned
    assert "\n\n\n" not in cleaned


def test_clean_text_joins_hyphen_breaks():
    assert clean_text("сло-\nво") == "слово"


def test_chunker_splits_and_keeps_overlap():
    chunker = Chunker(chunk_size=50, overlap=15)
    doc = RawDocument(url="https://univer.ru/docs", title="Правила", text=_sample_text())
    chunks = chunker.chunk_document(doc)

    assert len(chunks) >= 2
    assert chunks[0].url == doc.url
    assert chunks[0].title == "Правила"
    assert chunks[0].chunk_index == 0
    assert chunks[1].chunk_index == 1
    # Перекрытие должно быть непустым
    assert any(word.lower() for word in chunks[1].text.split()[:3] if word.lower() in chunks[0].text.lower())


def test_chunker_respects_chunk_size():
    chunker = Chunker(chunk_size=200, overlap=40)
    doc = RawDocument(url="u", title="t", text=_sample_text() * 10)
    chunks = chunker.chunk_document(doc)
    for c in chunks:
        assert chunker.tokenizer(c.text) <= 200 + 40


def test_empty_text_returns_no_chunks():
    chunker = Chunker()
    doc = RawDocument(url="u", title="t", text="   \n\n  ")
    assert chunker.chunk_document(doc) == []


def test_chunker_no_infinite_loop_on_large_piece():
    # Раньше здесь был бесконечный цикл: небольшой хвост перекрытия (<= overlap)
    # плюс piece больше chunk_size - overlap давали `continue` без продвижения index.
    chunker = Chunker(chunk_size=50, overlap=15)
    small = "Ааа ааа ааа ааа. " * 12
    large = "ло " * 120
    text = small + large
    chunks = chunker.chunk_document(RawDocument(url="u", title="t", text=text))
    assert chunks


def test_jsonl_to_chunks_builds_chunks(tmp_path):
    records = [
        {
            "url": "https://x.test/foreign/",
            "parent_url": "https://x.test/site-map/",
            "title": "Поступление",
            "content_type": "text/html",
            "raw_text": "Правила приема абитуриентов утверждаются приказом ректора. "
            "Абитуриент подает заявление до 25 июля.",
        },
        {
            "url": "https://x.test/files/order.pdf",
            "title": "order.pdf",
            "content_type": "application/pdf",
            "raw_text": "Приложение к приказу. Список зачисленных формируется в течение пяти дней.",
            "source_type": "pdf",
        },
    ]
    path = tmp_path / "data.jsonl"
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n",
        encoding="utf-8",
    )

    chunks = jsonl_to_chunks(path)
    assert chunks
    urls = {c["url"] for c in chunks}
    assert urls == {"https://x.test/foreign/", "https://x.test/files/order.pdf"}
    for c in chunks:
        assert {"url", "title", "chunk_index", "chunk_text"} <= set(c)


def test_chunker_does_not_merge_numbered_sections():
    # Нумерованные пункты ("61. …", "62. …") не должны попадать в один чанк
    # с чужим контекстом — иначе векторный поиск «размывается».
    chunker = Chunker(chunk_size=500, overlap=50)
    text = (
        "60. В случае подачи заявления устанавливается общий порядок работы "
        "приемной комиссии. "
        "61. Сроки приема документов по программам бакалавриата: прием заявлений "
        "начинается 20 июня и завершается 7 августа, результаты публикуются на сайте. "
        "62. Сроки приема по программам магистратуры устанавливаются отдельным "
        "приказом. "
        "63. Прочие положения регламентируются уставом университета."
    )
    chunks = chunker.chunk_document(RawDocument(url="u", title="t", text=text))
    text61 = next(c.text for c in chunks if c.text.startswith("61."))
    text62 = next(c.text for c in chunks if c.text.startswith("62."))
    assert "магистратуры" not in text61
    assert "бакалавриата" not in text62


def test_is_generic_anchor():
    assert is_generic_anchor("ЗДЕСЬ")
    assert is_generic_anchor("**ЗДЕСЬ**.")
    assert is_generic_anchor("далее")
    assert is_generic_anchor("")
    assert is_generic_anchor("https://x.test/page")
    assert not is_generic_anchor("Правила приема иностранцев")
    assert clean_anchor("**ЗДЕСЬ**.") == "здесь"


def test_iter_links_supports_parenthesized_url():
    # Ссылка с '(' и ')' внутри URL не должна обрезаться на первой скобке.
    md = (
        "Инструкция [ЗДЕСЬ](https://enroll.test/documents/"
        "%D0%98%D0%BD%D1%81%D1%82%D1%80%D1%83%D0%BA%D1%86%D0%B8%D1%8F%20"
        "(%D0%BA%D0%BE%D0%BD%D1%82%D1%80%D0%B0%D0%BA%D1%82%D0%BD%D0%B0%D1%8F"
        "%20%D0%BE%D1%81%D0%BD%D0%BE%D0%B2%D0%B0).pdf) — скачать."
    )
    links = list(iter_links(md))
    assert len(links) == 1
    assert unquote(links[0][1]).lower().endswith("(контрактная основа).pdf")


def test_rewrite_resolver_replaces_generic(tmp_path):
    md_dir = tmp_path / "md"
    md_dir.mkdir()
    (md_dir / "rules.md").write_text(
        "---\ntitle: \"Правила приема\"\nurl: https://x.test/rules/\n---\n\n# Правила\n",
        encoding="utf-8",
    )
    # Скачанный файл с осмысленным именем
    dl = tmp_path / "downloads"
    dl.mkdir()
    (dl / "Pravila_priema.pdf").write_bytes(b"pdf")
    # jsonl не нужен для страницы (берётся из frontmatter)
    resolver = LinkNameResolver.build_from_corpus(tmp_path / "missing.jsonl", md_dir, dl)

    text = "Подробнее [ЗДЕСЬ](https://x.test/rules/) и [скачать](https://x.test/files/Pravila_priema.pdf)."
    new, unresolved = rewrite_links(text, resolver)

    assert "Правила приема" in new
    assert "Pravila_priema.pdf" in new  # локальное имя добавлено в текст ссылки
    assert unresolved == []


def test_rewrite_keeps_meaningful_anchor():
    resolver = LinkNameResolver()
    text = "Смотрите [Правила приема](https://x.test/rules/)."
    new, unresolved = rewrite_links(text, resolver)
    assert new == text
    assert unresolved == []


def _make_minimal_ooxml(tmp_path: Path, name: str) -> Path:
    """Минимальный OOXML (как docx/docm) с абзацем и таблицей."""
    ns_w = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    document_xml = (
        "<?xml version='1.0' encoding='UTF-8' standalone='yes'?>"
        + f"<w:document xmlns:w='{ns_w}'>"
        + "<w:body>"
        + "<w:p><w:r><w:t>Абзац первый</w:t></w:r></w:p>"
        + "<w:tbl>"
        + "<w:tr><w:tc><w:p><w:r><w:t>Ячейка 1</w:t></w:r></w:p></w:tc>"
        + "<w:tc><w:p><w:r><w:t>Ячейка 2</w:t></w:r></w:p></w:tc></w:tr>"
        + "</w:tbl>"
        + "</w:body></w:document>"
    )
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("[Content_Types].xml", "")
        zf.writestr("word/document.xml", document_xml)
    return path


def test_extract_docx_text_reads_body_and_tables(tmp_path):
    path = _make_minimal_ooxml(tmp_path, "sample.docm")
    text = extract_docx_text(path)
    assert "Абзац первый" in text
    assert "Ячейка 1" in text
    assert "Ячейка 2" in text


def test_basename_url_map_resolves_from_md_and_corpus(tmp_path):
    md_dir = tmp_path / "md"
    md_dir.mkdir()
    (md_dir / "page.md").write_text(
        "Подробнее [рядом](https://x.test/upload/order-2024.DOC).\n", encoding="utf-8"
    )
    corpus = tmp_path / "corpus.jsonl"
    corpus.write_text(
        json.dumps({"url": "https://x.test/files/Rules.pdf", "pdf_name": "Rules.pdf"}, ensure_ascii=False)
        + "\n",
        encoding="utf-8",
    )

    mapping = basename_url_map(md_dir, corpus)
    assert mapping["order-2024.doc"] == "https://x.test/upload/order-2024.DOC"
    assert mapping["rules.pdf"] == "https://x.test/files/Rules.pdf"
    # Ссылки с encoded-именами тоже совпадают
    assert mapping["order-2024.doc"] == "https://x.test/upload/order-2024.DOC"