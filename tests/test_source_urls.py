"""Тесты резолвинга локальных путей источников в публичные URL."""
from __future__ import annotations

from src.retrieval.retriever import Retriever
from src.retrieval.source_urls import is_public_url, resolve_source_url
from src.retrieval.titles import display_title
from src.vector_store.store import SearchResult

LOCAL_VISA = (
    r"C:\Users\Admin\Documents\Default Project\md_export\downloads"
    r"\visa-application-form.docx"
)


def test_resolves_known_windows_path() -> None:
    assert resolve_source_url(LOCAL_VISA) == (
        "https://www.spbstu.ru/upload/inter/rules_stay/visa-application-form.docx"
    )


def test_resolution_is_case_insensitive_and_ignores_query() -> None:
    result = resolve_source_url(
        "/tmp/downloads/PERSONAL_DATA_POLICY.PDF?download=1"
    )
    assert result == "https://www.spbstu.ru/upload/personal_data_policy.pdf"


def test_resolves_url_encoded_russian_filename() -> None:
    encoded = (
        "C:\\Downloads\\%D0%98%D0%BD%D1%81%D1%82%D1%80%D1%83%D0%BA%D1%86%D0%B8"
        "%D1%8F%20%D0%BF%D0%BE%20%D0%B7%D0%B0%D0%BF%D0%BE%D0%BB%D0%BD%D0%B5"
        "%D0%BD%D0%B8%D1%8E%20%D0%9B%D0%B8%D1%87%D0%BD%D0%BE%D0%B3%D0%BE%20"
        "%D0%BA%D0%B0%D0%B1%D0%B8%D0%BD%D0%B5%D1%82%D0%B0%20%D0%B0%D0%B1%D0%B8"
        "%D1%82%D1%83%D1%80%D0%B8%D0%B5%D0%BD%D1%82%D0%B0%20%D0%B4%D0%BB%D1%8F"
        "%20%D0%B8%D0%BD%D0%BE%D1%81%D1%82%D1%80%D0%B0%D0%BD%D0%BD%D1%8B%D1%85"
        "%20%D0%B3%D1%80%D0%B0%D0%B6%D0%B4%D0%B0%D0%BD%20(%D0%BA%D0%BE%D0%BD"
        "%D1%82%D1%80%D0%B0%D0%BA%D1%82%D0%BD%D0%B0%D1%8F%20%D0%BE%D1%81%D0%BD"
        "%D0%BE%D0%B2%D0%B0).pdf"
    )
    resolved = resolve_source_url(encoded)
    assert resolved is not None
    assert resolved.startswith("https://enroll.spbstu.ru/documents/")
    assert resolved.endswith(".pdf")


def test_public_url_is_returned_unchanged() -> None:
    url = "https://univer.ru/admission/2026"
    assert resolve_source_url(url) == url
    assert is_public_url(url) is True


def test_unknown_local_path_is_not_invented() -> None:
    assert resolve_source_url(r"C:\tmp\unknown-document.pdf") is None
    assert resolve_source_url("") is None
    assert resolve_source_url(None) is None


def test_file_scheme_and_file_marker() -> None:
    assert resolve_source_url("file:///C:/docs/residence-rules.pdf") == (
        "https://www.spbstu.ru/upload/inter/residence-rules.pdf"
    )
    assert resolve_source_url(
        "Правила проживания (файл: residence-rules.pdf)"
    ) == "https://www.spbstu.ru/upload/inter/residence-rules.pdf"


def test_display_title_uses_url_basename_as_fallback() -> None:
    assert display_title(None, LOCAL_VISA) == "Форма заявления на визу"
    assert display_title("visa-application-form") == "Форма заявления на визу"
    assert display_title(None, None) == ""


def test_format_context_hides_local_paths() -> None:
    results = [
        SearchResult(
            id=1,
            url=LOCAL_VISA,
            title="visa-application-form",
            chunk_text="Заявление заполняется в личном кабинете.",
            distance=0.1,
        )
    ]
    context = Retriever.format_context(None, results)  # type: ignore[arg-type]
    assert "C:\\Users" not in context
    assert "md_export" not in context
    assert "rules_stay/visa-application-form.docx" in context
