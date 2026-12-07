"""Генеративный модуль RAG: retrieval + промптинг + генерация ответа."""
from __future__ import annotations

from dataclasses import dataclass, field

from ..retrieval.retriever import Retriever
from ..vector_store.store import SearchResult
from .client import LLMClient
from .prompts import (
    SYSTEM_PROMPT,
    build_user_message,
    no_context_message,
)

_REFUSAL_MARKERS = (
    "информация отсутствует",
    "информации нет",
    "нет информации",
    "не найдена",
    "не найдено",
    "не содержится",
    "не указана",
    "не указано",
)

_REFUSAL_RETRY_SUFFIX = (
    "\n\nПроверь контекст ещё раз. Если хотя бы один фрагмент содержит ответ "
    "или его часть, приведи эти сведения с номером источника [N]. Не утверждай, "
    "что информации нет, если в контексте есть прямое указание сроков, документов, "
    "сумм или порядка действий. Если ответа действительно нет, снова скажи, что "
    "информации нет."
)


def looks_like_refusal(answer: str) -> bool:
    """Отличает ответ-отказ от содержательного ответа с оговоркой."""
    text = answer.strip().lower()
    if not text:
        return True
    if text.startswith(("да,", "да ", "нет,", "нет.")):
        return False
    head = text[:160]
    return any(marker in head for marker in _REFUSAL_MARKERS)



@dataclass
class RAGAnswer:
    question: str
    answer: str
    sources: list[SearchResult] = field(default_factory=list)
    no_context: bool = False

    @property
    def source_urls(self) -> list[str]:
        return [s.url for s in self.sources]


class RAGGenerator:
    def __init__(self, retriever: Retriever, llm: LLMClient) -> None:
        self.retriever = retriever
        self.llm = llm

    def retrieve(self, question: str) -> list[SearchResult]:
        question = question.strip()
        if not question:
            raise ValueError("Question must not be empty")
        return self.retriever.retrieve(question)

    def answer(self, question: str) -> RAGAnswer:
        question = question.strip()
        results = self.retrieve(question)
        return self.answer_from_results(question, results)

    def answer_from_results(
        self, question: str, results: list[SearchResult]
    ) -> RAGAnswer:
        question = question.strip()
        if not question:
            raise ValueError("Question must not be empty")

        if not results:
            return RAGAnswer(
                question=question,
                answer=self.llm.complete(_messages(no_context_message(question))),
                sources=[],
                no_context=True,
            )

        context = self.retriever.format_context(results)
        user_message = build_user_message(question, context)
        answer = self.llm.complete(_messages(user_message))
        if looks_like_refusal(answer):
            answer = self.llm.complete(
                _messages(user_message + _REFUSAL_RETRY_SUFFIX)
            )
        return RAGAnswer(question=question, answer=answer, sources=results, no_context=False)

    def format_context(self, results: list[SearchResult]) -> str:
        return self.retriever.format_context(results)


def _messages(user_message: str) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_message},
    ]