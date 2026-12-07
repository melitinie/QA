"""CLI: гибридный ассистент (роутер RAG/SQL/HYBRID)."""
from __future__ import annotations

import sys

from src.common.config import get_settings
from src.llm.client import LLMClientError
from src.llm.factory import build_llm_client
from src.llm.generator import RAGGenerator
from src.llm.gigachat import GigaChatClientError
from src.llm.hybrid import HybridGenerator
from src.retrieval.hybrid_retriever import HybridRetriever
from src.retrieval.source_urls import resolve_source_url
from src.retrieval.titles import display_title
from src.routing.router import QueryRouter
from src.sql_module.db import SQLDatabase
from src.sql_module.text2sql import TextToSQL
from src.vector_store.embedder import Embedder
from src.vector_store.store import VectorStore


def main() -> None:
    settings = get_settings()
    embedder = Embedder(settings.embedding_model)
    store = VectorStore(settings, embedder=embedder)
    store.create_schema()

    retriever = HybridRetriever(store, embedder, settings)
    llm = build_llm_client(settings)
    generator = RAGGenerator(retriever, llm)

    sql_db = SQLDatabase(settings)
    if not sql_db.ping():
        print(
            "Предупреждение: SQL-база недоступна. Проверьте SQL_USER/SQL_PASSWORD "
            f"и наличие БД {settings.sql_db_name}."
        )
    sql_module = TextToSQL(sql_db, llm, max_rows=settings.sql_max_rows)
    hybrid = HybridGenerator(generator, sql_module, QueryRouter(llm), llm)

    if store.count() == 0:
        print("База знаний пуста. Сначала загрузите чанки: python -m src.vector_store.index_cli chunks.json")
        sys.exit(1)

    try:
        while True:
            question = input("\nВаш вопрос (или 'exit'): ").strip()
            if not question:
                continue
            if question.lower() in {"exit", "quit", "выход"}:
                break
            result = hybrid.answer(question)
            print("\n" + "-" * 60)
            print(f"Маршрут: {result.route.value}  ({result.reason or 'без пояснения'})")
            print(result.answer)
            if result.sql:
                print(f"\nSQL: {result.sql}")
            if result.sql_error:
                print(f"\nSQL ошибка: {result.sql_error}")
            if result.sources:
                print("\nИсточники:")
                for s in result.sources:
                    url = resolve_source_url(s.url) or "публичная ссылка не найдена"
                    print(f"  - {display_title(s.title, s.url)}: {url}")
    except KeyboardInterrupt:
        print("\nПока!")
    except (LLMClientError, GigaChatClientError) as exc:
        print(f"Ошибка LLM: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()