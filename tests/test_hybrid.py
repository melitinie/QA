"""Тесты гибридного генератора (RAG, SQL и объединённый режим)."""
from __future__ import annotations

import pytest

from src.llm.generator import RAGAnswer
from src.llm.hybrid import HybridGenerator
from src.routing.router import Route, RouteDecision
from src.sql_module.db import QueryResult
from src.sql_module.text2sql import SqlResult, TextToSQL
from src.vector_store.store import SearchResult


class FakeRouter:
    def __init__(self, route: Route) -> None:
        self._route = route

    def route(self, question: str) -> RouteDecision:
        return RouteDecision(self._route, "тест")


class FakeSQL:
    def __init__(self, result: SqlResult) -> None:
        self._result = result

    def answer(self, question: str) -> SqlResult:
        return self._result


class FakeRAG:
    def __init__(self, sources: list[SearchResult], answer: str = "rag-ответ") -> None:
        self._sources = sources
        self._answer = answer

    def answer(self, question: str) -> RAGAnswer:
        return RAGAnswer(
            question=question,
            answer=self._answer,
            sources=self._sources,
            no_context=not self._sources,
        )

    def retrieve(self, question: str) -> list[SearchResult]:
        return self._sources

    def format_context(self, sources: list[SearchResult]) -> str:
        return "[1] Источник: https://x.test/page\nПриём документов до 25 июля."


class FakeLLM:
    def __init__(self) -> None:
        self.last_messages: list[dict[str, str]] | None = None

    def complete(self, messages: list[dict[str, str]]) -> str:
        self.last_messages = messages
        return "итоговый ответ"


def _source() -> SearchResult:
    return SearchResult(
        id=1,
        url="https://x.test/page",
        title="Правила приёма",
        chunk_text="Приём документов до 25 июля.",
        distance=0.2,
    )


def _sql_result(rows: list[dict] | None = None, error: str | None = None) -> SqlResult:
    if error is not None:
        return SqlResult(question="q", error=error)
    return SqlResult(
        question="q",
        sql="SELECT profile_name FROM educational_programs LIMIT 50",
        result=QueryResult(
            columns=["profile_name"],
            rows=rows if rows is not None else [{"profile_name": "ИИ"}],
        ),
    )


def test_rag_route_uses_rag_generator():
    llm = FakeLLM()
    generator = HybridGenerator(
        FakeRAG([_source()], "rag-ответ"),
        FakeSQL(_sql_result()),
        FakeRouter(Route.RAG),
        llm,
    )
    result = generator.answer("Как получить визу?")
    assert result.route is Route.RAG
    assert result.answer == "rag-ответ"
    assert result.sql is None
    assert llm.last_messages is None


def test_sql_route_uses_sql_branch():
    llm = FakeLLM()
    generator = HybridGenerator(
        FakeRAG([]), FakeSQL(_sql_result()), FakeRouter(Route.SQL), llm
    )
    result = generator.answer("Сколько стоит обучение?")
    assert result.route is Route.SQL
    assert result.answer == "итоговый ответ"
    assert result.sql == "SELECT profile_name FROM educational_programs LIMIT 50"
    assert result.sql_rows == [{"profile_name": "ИИ"}]
    assert result.sources == []
    assert llm.last_messages is not None
    assert "[SQL]" in llm.last_messages[-1]["content"]


def test_sql_route_reports_empty_result_as_no_context():
    generator = HybridGenerator(
        FakeRAG([]), FakeSQL(_sql_result(rows=[])), FakeRouter(Route.SQL), FakeLLM()
    )
    result = generator.answer("Есть ли программа «Космос»?")
    assert result.no_context is True


def test_sql_route_reports_error():
    generator = HybridGenerator(
        FakeRAG([]), FakeSQL(_sql_result(error="нет доступа")), FakeRouter(Route.SQL), FakeLLM()
    )
    result = generator.answer("Сколько стоит обучение?")
    assert result.sql_error == "нет доступа"
    assert result.no_context is True


def test_sql_empty_falls_back_to_rag_when_documents_exist():
    llm = FakeLLM()
    source = _source()
    generator = HybridGenerator(
        FakeRAG([source]), FakeSQL(_sql_result(rows=[])), FakeRouter(Route.SQL), llm
    )
    result = generator.answer("Как узнать, на каком языке ведётся программа?")
    assert result.route is Route.HYBRID
    assert result.sources == [source]
    assert result.no_context is False
    assert llm.last_messages is not None
    assert "[RAG]" in llm.last_messages[-1]["content"]


def test_hybrid_route_combines_sql_and_rag():
    llm = FakeLLM()
    source = _source()
    generator = HybridGenerator(
        FakeRAG([source]), FakeSQL(_sql_result()), FakeRouter(Route.HYBRID), llm
    )
    result = generator.answer("Стоимость программы и какие документы нужны?")
    assert result.route is Route.HYBRID
    assert result.sources == [source]
    assert result.sql is not None
    assert llm.last_messages is not None
    user_message = llm.last_messages[-1]["content"]
    assert "[SQL]" in user_message
    assert "[RAG]" in user_message


def test_empty_question_rejected():
    generator = HybridGenerator(
        FakeRAG([]), FakeSQL(_sql_result()), FakeRouter(Route.RAG), FakeLLM()
    )
    with pytest.raises(ValueError):
        generator.answer("   ")


@pytest.mark.parametrize(
    ("question", "rows", "sql_fragment", "expected", "unexpected"),
    [
        (
            "Какие программы бакалавриата есть?",
            [{
                "profile_name": "Системное программирование",
                "study_form": "Очная",
                "academic_year": "2026-2027",
                "total_count": 110,
            }],
            "COUNT(*) OVER () AS total_count",
            ["Системное программирование", "Очная", "первые 1 из 110"],
            ["₽", "стоимость"],
        ),
        (
            "Сколько стоит обучение на бакалавриате?",
            [{
                "study_form": "Очная",
                "academic_year": "2026-2027",
                "total_count": 1,
                "tuition_russian_min": None,
                "tuition_russian_max": None,
                "tuition_visa_free_min": 322000,
                "tuition_visa_free_max": 604000,
                "tuition_visa_min": 354000,
                "tuition_visa_max": 664000,
            }],
            "MAX(tuition_visa)",
            ["322\u202f000–604\u202f000 ₽", "354\u202f000–664\u202f000 ₽", "Для граждан РФ — нет данных"],
            ["бесплатно"],
        ),
    ],
)
def test_program_overview_uses_database_totals_without_model_summary(
    question, rows, sql_fragment, expected, unexpected
):
    class OverviewDB:
        def execute(self, sql: str) -> QueryResult:
            assert sql_fragment in sql
            return QueryResult(columns=list(rows[0]), rows=rows)

    llm = FakeLLM()
    generator = HybridGenerator(
        FakeRAG([]), TextToSQL(OverviewDB(), llm), FakeRouter(Route.SQL), llm
    )

    result = generator.answer(question)

    assert result.route is Route.SQL
    assert result.sql_rows == rows
    assert not result.no_context
    assert llm.last_messages is None
    assert all(text in result.answer for text in expected)
    assert all(text not in result.answer for text in unexpected)
