"""Гибридный retrieval: pgvector + BM25 + RRF + диверсификация + rerank."""
from __future__ import annotations

from dataclasses import dataclass

from rank_bm25 import BM25Okapi

from ..common.config import Settings
from ..vector_store.embedder import Embedder
from ..vector_store.store import SearchResult, VectorStore
from .source_urls import resolve_source_url
from .textnorm import tokenize
from .titles import canonical_title, display_title


@dataclass(frozen=True)
class _LexicalDoc:
    result: SearchResult
    tokens: list[str]


class HybridRetriever:
    """Комбинирует плотный и лексический поиск через Reciprocal Rank Fusion."""

    def __init__(
        self,
        store: VectorStore,
        embedder: Embedder,
        settings: Settings,
    ) -> None:
        self.store = store
        self.embedder = embedder
        self.settings = settings
        self.top_k = settings.top_k
        self.candidates = settings.retrieval_candidates
        self.alpha = settings.hybrid_alpha
        self.max_per_doc = settings.max_chunks_per_doc
        self._reranker = None
        self._lexical_docs: list[_LexicalDoc] | None = None
        self._bm25: BM25Okapi | None = None
        self._meta: dict[int, tuple[str, int]] = {}
        self._text_by_pos: dict[tuple[str, int], str] = {}

    def _ensure_lexical_index(self) -> None:
        if self._lexical_docs is not None:
            return
        with self.store.session() as session:
            rows = session.execute(
                __import__("sqlalchemy").text(
                    "SELECT id, url, title, chunk_index, chunk_text FROM chunks ORDER BY id"
                )
            ).all()
        docs: list[_LexicalDoc] = []
        for row in rows:
            search_result = SearchResult(
                id=int(row.id),
                url=str(row.url),
                title=canonical_title(row.title),
                chunk_text=str(row.chunk_text),
                distance=0.0,
            )
            chunk_index = int(row.chunk_index)
            self._meta[int(row.id)] = (str(row.url), chunk_index)
            self._text_by_pos[(str(row.url), chunk_index)] = str(row.chunk_text)
            # В БД уже хранится обогащённый заголовком текст (после reindex).
            docs.append(_LexicalDoc(search_result, tokenize(search_result.chunk_text)))
        self._lexical_docs = docs
        self._bm25 = BM25Okapi([d.tokens for d in docs])

    def _bm25_search(self, query: str, top_n: int) -> list[SearchResult]:
        self._ensure_lexical_index()
        assert self._lexical_docs is not None and self._bm25 is not None
        scores = self._bm25.get_scores(tokenize(query))
        order = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)[:top_n]
        results: list[SearchResult] = []
        for idx in order:
            base = self._lexical_docs[idx].result
            results.append(
                SearchResult(
                    id=base.id,
                    url=base.url,
                    title=base.title,
                    chunk_text=base.chunk_text,
                    distance=1.0 / (1.0 + max(0.0, float(scores[idx]))),
                )
            )
        return results

    def _rrf(self, dense: list[SearchResult], lexical: list[SearchResult]) -> list[SearchResult]:
        k = 60
        scores: dict[int, float] = {}
        by_id: dict[int, SearchResult] = {}
        for rank, result in enumerate(dense, start=1):
            scores[result.id] = scores.get(result.id, 0.0) + self.alpha / (k + rank)
            by_id.setdefault(result.id, result)
        for rank, result in enumerate(lexical, start=1):
            scores[result.id] = scores.get(result.id, 0.0) + (1.0 - self.alpha) / (k + rank)
            by_id.setdefault(result.id, result)
        order = sorted(scores, key=lambda idx: scores[idx], reverse=True)[: self.candidates]
        fused: list[SearchResult] = []
        for idx in order:
            base = by_id[idx]
            fused.append(
                SearchResult(
                    id=base.id,
                    url=base.url,
                    title=base.title,
                    chunk_text=base.chunk_text,
                    distance=1.0 - scores[idx],
                )
            )
        return fused

    def _diversify(self, results: list[SearchResult], limit: int) -> list[SearchResult]:
        """Не более max_per_doc чанков одного документа, затем добивка по рангу."""
        if self.max_per_doc <= 0:
            return results[:limit]
        selected: list[SearchResult] = []
        seen: dict[str, int] = {}
        chosen: set[int] = set()
        for result in results:
            key = result.url or result.title or str(result.id)
            if seen.get(key, 0) >= self.max_per_doc:
                continue
            seen[key] = seen.get(key, 0) + 1
            selected.append(result)
            chosen.add(result.id)
            if len(selected) >= limit:
                return selected
        for result in results:
            if result.id in chosen:
                continue
            selected.append(result)
            if len(selected) >= limit:
                break
        return selected

    def _rerank(self, query: str, results: list[SearchResult]) -> list[SearchResult]:
        model_name = (self.settings.rerank_model or "").strip()
        if not model_name or not results:
            return results
        try:
            if self._reranker is None:
                from sentence_transformers import CrossEncoder

                self._reranker = CrossEncoder(model_name)
            pairs = [(query, r.chunk_text) for r in results]
            scores = self._reranker.predict(pairs)
            scored = list(zip(scores, results))
            scored.sort(key=lambda pair: float(pair[0]), reverse=True)
            return [r for _, r in scored]
        except Exception:  # noqa: BLE001 - reranker не должен ломать базовый поиск
            return results

    def _expand_neighbors(self, results: list[SearchResult]) -> list[SearchResult]:
        """Добавляет соседние чанки документа, чтобы не терять ответ на границе."""
        radius = self.settings.neighbor_radius
        if radius <= 0:
            return results
        expanded: list[SearchResult] = []
        for result in results:
            meta = self._meta.get(result.id)
            if meta is None:
                expanded.append(result)
                continue
            url, chunk_index = meta
            parts = [self._text_by_pos.get((url, chunk_index), result.chunk_text)]
            for offset in range(-radius, radius + 1):
                if offset == 0:
                    continue
                neighbor = self._text_by_pos.get((url, chunk_index + offset))
                if neighbor and neighbor not in parts:
                    parts.append(neighbor)
            expanded.append(
                SearchResult(
                    id=result.id,
                    url=result.url,
                    title=result.title,
                    chunk_text="\n\n".join(parts),
                    distance=result.distance,
                )
            )
        return expanded

    def retrieve(self, question: str, limit: int | None = None) -> list[SearchResult]:
        limit = limit or self.top_k
        dense = [
            SearchResult(
                id=result.id,
                url=result.url,
                title=canonical_title(result.title),
                chunk_text=result.chunk_text,
                distance=result.distance,
            )
            for result in self.store.search_text(question, top_k=self.candidates)
        ]
        lexical = self._bm25_search(question, top_n=self.candidates)
        fused = self._rrf(dense, lexical)

        if (self.settings.rerank_model or "").strip():
            pool = self._diversify(
                fused, max(self.settings.rerank_candidates, limit * 3)
            )
            reranked = self._rerank(question, pool)
            return self._expand_neighbors(self._diversify(reranked, limit))
        return self._expand_neighbors(self._diversify(fused, limit))

    @staticmethod
    def format_context(results: list[SearchResult]) -> str:
        parts: list[str] = []
        for i, r in enumerate(results, start=1):
            title = display_title(r.title, r.url)
            source = resolve_source_url(r.url) or title
            parts.append(f"[{i}] Источник ({title}): {source}\n{r.chunk_text}")
        return "\n\n".join(parts)
