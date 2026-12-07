"""Поисковый модуль: объединяет эмбеддинг вопроса и поиск по pgvector."""
from __future__ import annotations

from ..vector_store.embedder import Embedder
from ..vector_store.store import SearchResult, VectorStore
from .source_urls import resolve_source_url
from .titles import display_title


class Retriever:
    def __init__(
        self,
        store: VectorStore,
        embedder: Embedder,
        top_k: int = 3,
        min_similarity: float | None = None,
    ) -> None:
        self.store = store
        self.embedder = embedder
        self.top_k = top_k
        # Порог близости: для косинусного расстояния 0.4-0.6 означает
        # уже достаточно схожий вектор. None = не фильтровать.
        self.min_similarity = min_similarity

    def retrieve(self, question: str) -> list[SearchResult]:
        results = self.store.search_text(question, top_k=self.top_k)
        return self._apply_threshold(results)

    def _apply_threshold(self, results: list[SearchResult]) -> list[SearchResult]:
        if self.min_similarity is None:
            return results
        # cosine_distance -> cosine_similarity = 1 - distance
        return [r for r in results if (1.0 - r.distance) >= self.min_similarity]

    def format_context(self, results: list[SearchResult]) -> str:
        """Контекст для промпта: нумерованные фрагменты с источником.

        Формат, который LLM обязан цитировать как [N].
        """
        parts = []
        for i, r in enumerate(results, start=1):
            title = display_title(r.title, r.url)
            source = resolve_source_url(r.url) or title
            parts.append(f"[{i}] Источник ({title}): {source}\n{r.chunk_text}")
        return "\n\n".join(parts)