"""Сквозной e2e тест: ETL -> эмбеддинги -> pgvector -> векторный поиск."""

from src.common.config import Settings
from src.etl.chunker import chunk_documents
from src.etl.parsers import RawDocument
from src.vector_store.embedder import Embedder
from src.vector_store.store import VectorStore

DOCS = [
    RawDocument(
        url="https://univer.ru/admission/2026",
        title="Правила приема в 2026 году",
        text=(
            "Прием документов на бакалавриат осуществляется с 20 июня по 25 июля. "
            "Абитуриент может подать документы через портал вуза. "
            "Вступительные испытания проводятся в форме ЕГЭ или вступительных экзаменов. "
            "Документы об образовании предоставляются до 10 августа. "
            "Сроки зачисления завершаются приказом ректора не позднее 30 августа. "
            "Оригинал аттестата необходимо представить в приемную комиссию. "
            "Результаты конкурса публикуются на официальном сайте университета."
        ),
    ),
    RawDocument(
        url="https://univer.ru/scholarships",
        title="Положение о стипендиях",
        text=(
            "Академическая стипендия назначается студентам, обучающимся на бюджете. "
            "Стипендия выплачивается ежемесячно не позднее 25 числа. "
            "Условием получения является отсутствие академической задолженности. "
            "Повышенная стипендия положена за особые достижения в учебе и науке. "
            "Социальная стипендия назначается по категории граждан согласно закону."
        ),
    ),
]


def test_end_to_end_pipeline(settings: Settings):
    embedder = Embedder(settings.embedding_model)
    store = VectorStore(settings, embedder=embedder)
    store.create_schema()
    store.clear()

    chunks_dicts = [c.to_dict() for c in chunk_documents(DOCS, chunk_size=150, overlap=30)]
    assert chunks_dicts, "ETL должен произвести хотя бы один чанк"

    inserted = store.index_plain_chunks(chunks_dicts, batch_size=16)
    assert inserted == len(chunks_dicts)
    assert store.count() == len(chunks_dicts)

    results = store.search_text("Когда подаются документы на бакалавриат?", top_k=2)
    assert len(results) == 2
    assert results[0].distance <= results[1].distance
    assert any("admission" in r.url for r in results[:2])

    results = store.search_text("Как назначается академическая стипендия?", top_k=2)
    assert any("scholarships" in r.url for r in results[:2])

    store.clear()