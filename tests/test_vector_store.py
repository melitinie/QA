import pytest
from sqlalchemy import create_engine, text

from src.common.config import Settings
from src.vector_store.store import SearchResult, VectorizedChunk, VectorStore


@pytest.fixture()
def store(settings: Settings) -> VectorStore:
    store = VectorStore(settings, embedder=None)
    store.create_schema()
    store.clear()
    yield store
    store.clear()


def _chunks(embedding: list[float], other_embedding: list[float] | None = None) -> list[VectorizedChunk]:
    return [
        VectorizedChunk(
            url="https://univer.ru/docs/admission",
            title="Правила приема",
            chunk_text="Сроки подачи документов на бакалавриат.",
            chunk_index=0,
            embedding=embedding,
        ),
        VectorizedChunk(
            url="https://univer.ru/docs/scholarships",
            title="Стипендии",
            chunk_text="Порядок назначения академической стипендии.",
            chunk_index=0,
            embedding=other_embedding or ([0.0] * len(embedding)),
        ),
    ]


def _vec(*values: float) -> list[float]:
    vec = [0.0] * 1024
    vec[: len(values)] = values
    return vec


def test_schema_and_upsert(store: VectorStore):
    store.upsert(_chunks(_vec(0.1, 0.2, 0.3)))
    assert store.count() == 2


def test_vector_search_ranking(store: VectorStore):
    q = _vec(1.0)
    other = _vec(0.0)
    other[1] = 1.0
    store.upsert(_chunks(q, other))
    results = store.search(q, top_k=2)

    assert len(results) == 2
    assert all(isinstance(r, SearchResult) for r in results)
    assert results[0].distance <= results[1].distance
    assert "admission" in results[0].url


def test_create_schema_creates_extension(store: VectorStore, settings: Settings):
    with create_engine(settings.database_url).connect() as conn:
        available = conn.execute(text("SELECT count(*) FROM pg_available_extensions WHERE name='vector'")).scalar()
    assert available == 1