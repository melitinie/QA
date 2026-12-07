"""Репозиторий: операции с pgvector-хранилищем (запись, поиск, очистка)."""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import create_engine, func, select, text
from sqlalchemy.orm import Session, sessionmaker

from ..common.config import Settings
from .embedder import Embedder
from .models import Base, Chunk


@dataclass(frozen=True)
class VectorizedChunk:
    url: str
    title: str | None
    chunk_text: str
    chunk_index: int
    embedding: list[float]


@dataclass(frozen=True)
class SearchResult:
    id: int
    url: str
    title: str | None
    chunk_text: str
    distance: float


class VectorStore:
    def __init__(self, settings: Settings, embedder: Embedder | None = None) -> None:
        self.settings = settings
        self.embedder = embedder
        self._engine = create_engine(settings.database_url, pool_pre_ping=True)
        self._session_factory = sessionmaker(
            bind=self._engine, autoflush=True, expire_on_commit=False
        )

    # ---- lifecycle --------------------------------------------------------

    def create_schema(self) -> None:
        with self._engine.begin() as conn:
            conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        Base.metadata.create_all(self._engine)

    def clear(self) -> None:
        with self._session_factory() as session:
            session.execute(text("TRUNCATE TABLE chunks RESTART IDENTITY"))
            session.commit()

    def count(self) -> int:
        with self._session_factory() as session:
            return session.scalar(select(func.count(Chunk.id))) or 0

    # ---- write ------------------------------------------------------------

    def upsert(self, chunks: list[VectorizedChunk], batch: int = 100) -> int:
        inserted = 0
        with self._session_factory() as session:
            for i in range(0, len(chunks), batch):
                batch_chunks = chunks[i : i + batch]
                session.add_all(
                    [
                        Chunk(
                            url=c.url,
                            title=c.title,
                            chunk_text=c.chunk_text,
                            chunk_index=c.chunk_index,
                            embedding=c.embedding,
                        )
                        for c in batch_chunks
                    ]
                )
                session.flush()
                inserted += len(batch_chunks)
            session.commit()
        return inserted

    def index_plain_chunks(self, chunks: list[dict], batch_size: int = 32) -> int:
        """Эмбеддить и записать чанки из словарей ETL (chunk_text/url/title/chunk_index)."""
        if self.embedder is None:
            raise RuntimeError("Embedder is required to index plain chunks")
        texts = [c["chunk_text"] for c in chunks]
        vectors = self.embedder.encode_batch(texts, batch_size=batch_size)
        vectorized = [
            VectorizedChunk(
                url=c["url"],
                title=c.get("title"),
                chunk_text=c["chunk_text"],
                chunk_index=c["chunk_index"],
                embedding=v,
            )
            for c, v in zip(chunks, vectors)
        ]
        return self.upsert(vectorized)

    # ---- retrieve ---------------------------------------------------------

    def search(self, query_vector: list[float], top_k: int = 3) -> list[SearchResult]:
        distance = Chunk.embedding.cosine_distance(query_vector)
        stmt = (
            select(
                Chunk.id,
                Chunk.url,
                Chunk.title,
                Chunk.chunk_text,
                distance.label("distance"),
            )
            .order_by(distance)
            .limit(top_k)
        )
        with self._session_factory() as session:
            # HNSW по умолчанию ищет только 40 кандидатов и может пропустить
            # истинно ближайший чанк. Держим ef_search не меньше top_k.
            session.execute(
                text("SELECT set_config('hnsw.ef_search', :ef, true)"),
                {"ef": str(max(top_k * 2, 100))},
            )
            rows = session.execute(stmt).all()
        return [
            SearchResult(
                id=int(r.id),
                url=str(r.url),
                title=r.title,
                chunk_text=str(r.chunk_text),
                distance=float(r.distance),
            )
            for r in rows
        ]

    def search_text(self, query: str, top_k: int = 3) -> list[SearchResult]:
        if self.embedder is None:
            raise RuntimeError("Embedder is required for text search")
        query_vector = self.embedder.encode_query(query)
        return self.search(query_vector, top_k=top_k)

    def session(self) -> Session:
        return self._session_factory()