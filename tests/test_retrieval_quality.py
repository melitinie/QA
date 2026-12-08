"""Тесты канонизации заголовков и диверсификации выдачи."""
from __future__ import annotations

from src.common.config import Settings
from src.retrieval.hybrid_retriever import HybridRetriever
from src.retrieval.titles import canonical_title
from src.vector_store.store import SearchResult


def _result(idx: int, url: str) -> SearchResult:
    return SearchResult(
        id=idx,
        url=url,
        title=f"doc-{idx}",
        chunk_text="текст",
        distance=0.0,
    )


def test_canonical_title_known_and_fallback() -> None:
    assert canonical_title("Pravila_priema.pdf") == "Правила приема в СПбПУ"
    assert canonical_title("fos_2024.pdf") == "Фонд оценочных средств (2024)"
    assert canonical_title("order-1993-07-07-2025") == "Приказ № 1993"
    assert canonical_title("") == ""


def test_diversify_limits_chunks_per_document() -> None:
    retriever = HybridRetriever(None, None, Settings(max_chunks_per_doc=1))  # type: ignore[arg-type]
    results = [
        _result(1, "https://a"),
        _result(2, "https://a"),
        _result(3, "https://a"),
        _result(4, "https://b"),
        _result(5, "https://c"),
        _result(6, "https://d"),
    ]
    picked = retriever._diversify(results, limit=3)
    assert [r.url for r in picked] == ["https://a", "https://b", "https://c"]


def test_diversify_fills_when_not_enough_documents() -> None:
    retriever = HybridRetriever(None, None, Settings(max_chunks_per_doc=1))  # type: ignore[arg-type]
    results = [_result(1, "https://a"), _result(2, "https://a")]
    picked = retriever._diversify(results, limit=2)
    assert [r.id for r in picked] == [1, 2]


def test_expand_neighbors_adds_adjacent_chunks() -> None:
    retriever = HybridRetriever(None, None, Settings(neighbor_radius=1))  # type: ignore[arg-type]
    url = "https://a"
    retriever._meta[2] = (url, 1)
    retriever._text_by_pos[(url, 0)] = "начало"
    retriever._text_by_pos[(url, 1)] = "середина"
    retriever._text_by_pos[(url, 2)] = "конец"
    expanded = retriever._expand_neighbors([_result(2, url)])[0]
    assert "начало" in expanded.chunk_text
    assert "середина" in expanded.chunk_text
    assert "конец" in expanded.chunk_text
