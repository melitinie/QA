"""Гибридный генератор: маршрутизация RAG/SQL/HYBRID и сборка итогового ответа."""
from __future__ import annotations

from dataclasses import dataclass, field

from ..routing.router import QueryRouter, Route
from ..sql_module.text2sql import TextToSQL, sql_result_to_prompt
from ..vector_store.store import SearchResult
from .answer_guard import sanitize_answer
from .generator import RAGGenerator
from .prompts import (
    HYBRID_SYSTEM_PROMPT,
    SQL_ANSWER_SYSTEM_PROMPT,
    build_hybrid_message,
    build_sql_answer_message,
)


@dataclass
class HybridAnswer:
    question: str
    answer: str
    route: Route
    reason: str = ""
    sources: list[SearchResult] = field(default_factory=list)
    sql: str | None = None
    sql_columns: list[str] = field(default_factory=list)
    sql_rows: list[dict] = field(default_factory=list)
    sql_error: str | None = None
    no_context: bool = False


class HybridGenerator:
    def __init__(
        self,
        rag: RAGGenerator,
        sql: TextToSQL,
        router: QueryRouter,
        llm,
    ) -> None:
        self.rag = rag
        self.sql = sql
        self.router = router
        self.llm = llm

    def answer(self, question: str) -> HybridAnswer:
        question = question.strip()
        if not question:
            raise ValueError("Question must not be empty")

        decision = self.router.route(question)
        if decision.route is Route.SQL:
            return self._answer_sql(question, decision.reason)
        if decision.route is Route.HYBRID:
            return self._answer_hybrid(question, decision.reason)
        return self._answer_rag(question, decision.reason)

    # ---- ветки ------------------------------------------------------------

    def _answer_rag(self, question: str, reason: str) -> HybridAnswer:
        result = self.rag.answer(question)
        return HybridAnswer(
            question=result.question,
            answer=sanitize_answer(result.answer),
            route=Route.RAG,
            reason=reason,
            sources=result.sources,
            no_context=result.no_context,
        )

    def _answer_sql(self, question: str, reason: str) -> HybridAnswer:
        result = self.sql.answer(question)
        if result.error is not None or result.is_empty:
            # SQL не дал данных: пробуем ответить по документам, если они есть.
            sources = self.rag.retrieve(question)
            if sources:
                rag_block = self.rag.format_context(sources)
                answer = sanitize_answer(
                    self.llm.complete(
                        [
                            {"role": "system", "content": HYBRID_SYSTEM_PROMPT},
                            {
                                "role": "user",
                                "content": build_hybrid_message(
                                    question, sql_result_to_prompt(result), rag_block
                                ),
                            },
                        ]
                    )
                )
                return HybridAnswer(
                    question=question,
                    answer=answer,
                    route=Route.HYBRID,
                    reason=f"{reason}; fallback: SQL без данных, ответ по документам".strip("; "),
                    sources=sources,
                    sql=result.sql,
                    sql_columns=result.columns,
                    sql_rows=result.rows,
                    sql_error=result.error,
                    no_context=False,
                )
        answer = result.formatted_answer
        if answer is None:
            answer = sanitize_answer(
                self.llm.complete(
                    [
                        {"role": "system", "content": SQL_ANSWER_SYSTEM_PROMPT},
                        {
                            "role": "user",
                            "content": build_sql_answer_message(question, sql_result_to_prompt(result)),
                        },
                    ]
                )
            )
        return HybridAnswer(
            question=question,
            answer=answer,
            route=Route.SQL,
            reason=reason,
            sql=result.sql,
            sql_columns=result.columns,
            sql_rows=result.rows,
            sql_error=result.error,
            no_context=result.error is not None or result.is_empty,
        )

    def _answer_hybrid(self, question: str, reason: str) -> HybridAnswer:
        sources = self.rag.retrieve(question)
        rag_block = (
            self.rag.format_context(sources) if sources else "(в документах ничего не найдено)"
        )
        result = self.sql.answer(question)
        answer = sanitize_answer(
            self.llm.complete(
                [
                    {"role": "system", "content": HYBRID_SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": build_hybrid_message(
                            question, sql_result_to_prompt(result), rag_block
                        ),
                    },
                ]
            )
        )
        no_context = not sources and (result.error is not None or result.is_empty)
        return HybridAnswer(
            question=question,
            answer=answer,
            route=Route.HYBRID,
            reason=reason,
            sources=sources,
            sql=result.sql,
            sql_columns=result.columns,
            sql_rows=result.rows,
            sql_error=result.error,
            no_context=no_context,
        )