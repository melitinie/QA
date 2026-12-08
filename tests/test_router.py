"""Тесты маршрутизатора: JSON от LLM и эвристический фолбэк."""
from __future__ import annotations

from src.routing.router import QueryRouter, Route


class FakeLLM:
    def __init__(self, reply: str) -> None:
        self.reply = reply

    def complete(self, messages: list[dict[str, str]]) -> str:
        return self.reply


class BoomLLM:
    def complete(self, messages: list[dict[str, str]]) -> str:
        raise RuntimeError("LLM недоступна")


def test_route_parses_json():
    decision = QueryRouter(FakeLLM('{"route": "sql", "reason": "стоимость"}')).route(
        "Сколько стоит обучение?"
    )
    assert decision.route is Route.SQL
    assert decision.reason == "стоимость"


def test_route_parses_fenced_json():
    router = QueryRouter(FakeLLM('```json\n{"route":"hybrid","reason":"оба"}\n```'))
    assert router.route("вопрос").route is Route.HYBRID


def test_route_fallback_on_unparsable_output_sql():
    router = QueryRouter(FakeLLM("не знаю"))
    assert router.route("Сколько стоит обучение на программе?").route is Route.SQL


def test_route_fallback_rag():
    router = QueryRouter(FakeLLM("мусор"))
    assert router.route("Как получить визу?").route is Route.RAG


def test_route_fallback_hybrid():
    router = QueryRouter(FakeLLM(""))
    decision = router.route("Стоимость программы и какие документы нужны?")
    assert decision.route is Route.HYBRID


def test_route_fallback_on_llm_error():
    assert QueryRouter(BoomLLM()).route("Как получить визу?").route is Route.RAG