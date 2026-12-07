"""Генерация эмбеддингов через sentence-transformers."""
from __future__ import annotations

from functools import lru_cache
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sentence_transformers import SentenceTransformer


@lru_cache(maxsize=1)
def _get_model(model_name: str) -> SentenceTransformer:
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(model_name)


class Embedder:
    """Ленивая обёртка над sentence-transformers."""

    def __init__(self, model_name: str) -> None:
        self.model_name = model_name
        self._model: SentenceTransformer | None = None

    @property
    def model(self) -> SentenceTransformer:
        if self._model is None:
            self._model = _get_model(self.model_name)
        return self._model

    @property
    def dimension(self) -> int:
        getter = getattr(self.model, "get_embedding_dimension", None)
        if getter is None:
            getter = self.model.get_sentence_embedding_dimension
        return getter()

    def encode_batch(self, texts: list[str], batch_size: int = 32) -> list[list[float]]:
        if not texts:
            return []
        texts = [f"passage: {text}" for text in texts] if self._uses_e5_prefixes else texts
        return self._encode(texts, batch_size)

    @property
    def _uses_e5_prefixes(self) -> bool:
        return self.model_name.rsplit("/", 1)[-1].startswith("multilingual-e5-")

    def encode_query(self, query: str) -> list[float]:
        text = f"query: {query}" if self._uses_e5_prefixes else query
        return self._encode([text], batch_size=1)[0]

    def _encode(self, texts: list[str], batch_size: int) -> list[list[float]]:
        vectors = self.model.encode(
            texts,
            batch_size=batch_size,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        return [v.tolist() for v in vectors]

    def encode(self, text: str) -> list[float]:
        return self.encode_batch([text])[0]