"""Тесты retrieval и RAG-генерации (LLM замокан, сеть не используется)."""
from __future__ import annotations

from src.llm.generator import RAGGenerator, looks_like_refusal
from src.llm.prompts import SYSTEM_PROMPT, build_user_message, no_context_message
from src.retrieval.retriever import Retriever
from src.vector_store.store import SearchResult


class FakeLLM:
    def __init__(self) -> None:
        self.last_messages: list[dict[str, str]] = []

    def complete(self, messages: list[dict[str, str]]) -> str:
        self.last_messages = messages
        user = messages[-1]["content"]
        if "Контекст из базы знаний пуст" in user:
            return "В предоставленных документах информации нет."
        return "Прием документов ведется с 20 июня по 25 июля. [1]"


def _fake_retriever(results: list[SearchResult]) -> Retriever:
    retriever = Retriever(store=None, embedder=None)  # type: ignore[arg-type]
    retriever.retrieve = lambda q: results  # type: ignore[method-assign]
    return retriever


def _results() -> list[SearchResult]:
    return [
        SearchResult(
            id=1,
            url="https://univer.ru/admission/2026",
            title="Правила приема",
            chunk_text="Прием документов на бакалавриат ведется до 25 июля.",
            distance=0.15,
        ),
        SearchResult(
            id=2,
            url="https://univer.ru/scholarships",
            title="Стипендии",
            chunk_text="Академическая стипендия выплачивается ежемесячно.",
            distance=0.3,
        ),
    ]


def test_format_context_numbers_sources():
    context = Retriever.format_context(None, _results())
    assert "[1]" in context and "univer.ru/admission" in context
    assert "[2]" in context and "univer.ru/scholarships" in context


def test_build_user_message():
    message = build_user_message("Когда подавать документы?", "контекст")
    assert "Когда подавать документы?" in message
    assert "контекст" in message


def test_no_context_message():
    message = no_context_message("Вопрос")
    assert "пуст" in message


def test_system_prompt_enforces_no_hallucination():
    assert "придумывай" in SYSTEM_PROMPT
    assert "информация отсутствует" in SYSTEM_PROMPT
    assert "[1]" in SYSTEM_PROMPT


def test_rag_answer_with_sources():
    retriever = _fake_retriever(_results())
    llm = FakeLLM()
    generator = RAGGenerator(retriever, llm)

    answer = generator.answer("Когда подавать документы?")

    assert answer.sources == _results()
    assert answer.no_context is False
    assert answer.source_urls == [
        "https://univer.ru/admission/2026",
        "https://univer.ru/scholarships",
    ]
    assert "25 июля" in answer.answer
    assert llm.last_messages[0]["role"] == "system"


def test_rag_answer_empty_context():
    retriever = _fake_retriever([])
    generator = RAGGenerator(retriever, FakeLLM())

    answer = generator.answer("Любой вопрос")

    assert answer.no_context is True
    assert answer.sources == []
    assert "информации нет" in answer.answer


def test_refusal_after_context_triggers_one_retry():
    class RetryLLM:
        def __init__(self) -> None:
            self.calls: list[list[dict[str, str]]] = []

        def complete(self, messages: list[dict[str, str]]) -> str:
            self.calls.append(messages)
            if len(self.calls) == 1:
                return "В предоставленных документах информация отсутствует."
            return "Прием документов ведется до 25 июля. [1]"

    llm = RetryLLM()
    generator = RAGGenerator(_fake_retriever(_results()), llm)

    answer = generator.answer("Когда подавать документы?")

    assert len(llm.calls) == 2
    assert "Проверь контекст" in llm.calls[1][-1]["content"]
    assert "25 июля" in answer.answer


def test_refusal_detection_ignores_late_caveat():
    answer = (
        "Да, иностранные граждане обязаны уведомлять вуз о смене адреса и оформить "
        "новую регистрацию за 3 дня. В предоставленных документах нет информации "
        "о требованиях для граждан РФ."
    )
    assert looks_like_refusal(answer) is False


def test_empty_question_rejected():
    retriever = _fake_retriever([])
    generator = RAGGenerator(retriever, FakeLLM())
    try:
        generator.answer("   ")
        assert False, "Ожидалось ValueError"
    except ValueError:
        pass