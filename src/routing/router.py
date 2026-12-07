"""Маршрутизатор запросов: RAG, SQL или гибридный режим."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import Enum
from typing import Protocol


class Route(str, Enum):
    RAG = "rag"
    SQL = "sql"
    HYBRID = "hybrid"


@dataclass(frozen=True)
class RouteDecision:
    route: Route
    reason: str = ""


class Completion(Protocol):
    def complete(self, messages: list[dict[str, str]]) -> str: ...


ROUTER_SYSTEM_PROMPT = """Ты — маршрутизатор вопросов справочной системы университета.
Определи, какой источник нужен для ответа, и верни СТРОГО JSON:
{"route": "rag" | "sql" | "hybrid", "reason": "кратко"}

- sql — вопросы о структурированных данных БД: образовательные программы и их параметры (перечень, направления, профили, стоимость для граждан РФ/иностранцев без визы/с визой, уровень, форма, язык, срок обучения, учебный год, контакты программ); сроки восстановления и перевода иностранных студентов (таблица transfer_reinstatement_deadlines); программы Международной политехнической летней школы (таблица summer_school_programs: категория, название, ECTS, даты, год, ссылка); сравнение и фильтрация по этим данным.
- rag — правила, процедуры, регламенты и документы: поступление; общие сроки подачи документов (кроме восстановления/перевода, которые есть в SQL); визы; миграционный учёт и регистрация; общежития и проживание; стипендии; необходимые документы; приказы; экзамены.
- hybrid — в вопросе одновременно нужны структурированные данные БД и процедурные требования/пояснения из документов (документы, виза, общежитие, экзамены, правила).

Примеры:
"Сколько стоит обучение на «Искусственный интеллект»?" -> sql
"Сколько стоит обучение для граждан РФ и для иностранцев с визой?" -> sql
"Какие программы бакалавриата есть?" -> sql
"Сколько стоит обучение на бакалавриате?" -> sql
"Какие есть магистерские программы на английском языке?" -> sql
"Дай контакты приёмной комиссии программы «Международный бизнес»" -> sql
"Какие сроки перевода иностранных студентов в СПбПУ на контракт?" -> sql
"Когда можно восстановиться иностранному студенту?" -> sql
"Какие программы летней школы есть в 2026 году?" -> sql
"Как получить визу?" -> rag
"Какие документы нужны для поступления?" -> rag
"Стоимость программы «Международный бизнес» и какие документы нужны для поступления?" -> hybrid

Если сомневаешься — выбирай rag. Не добавляй текст вне JSON.
"""

ROUTER_USER_TEMPLATE = "Вопрос пользователя:\n{question}"

_SQL_HINTS = (
    "программ",
    "направлен",
    "профил",
    "стоимост",
    "сколько стоит",
    "цена",
    "бакалавриат",
    "магистратур",
    "специалитет",
    "аспирантур",
    "форма обучения",
    "язык обучения",
    "контакт",
    "кафедр",
    "бюджет",
    "контракт",
    "учебный год",
    "перевод",
    "восстановлен",
    "дедлайн",
    "квот",
    "летняя школ",
    "летней школ",
    "зимняя школ",
    "summer school",
    "ects",
)

_RAG_HINTS = (
    "виз",
    "миграц",
    "регистрац",
    "общежит",
    "проживан",
    "документ",
    "поступ",
    "подач",
    "срок",
    "стипенд",
    "страхов",
    "дактилоскоп",
    "приказ",
    "правил",
    "экзамен",
    "легализац",
)

_JSON_RE = re.compile(r"\{.*?\}", re.DOTALL)


class QueryRouter:
    def __init__(self, llm: Completion) -> None:
        self.llm = llm

    def route(self, question: str) -> RouteDecision:
        question = question.strip()
        if not question:
            return RouteDecision(Route.RAG, "пустой вопрос")
        try:
            raw = self.llm.complete(
                [
                    {"role": "system", "content": ROUTER_SYSTEM_PROMPT},
                    {"role": "user", "content": ROUTER_USER_TEMPLATE.format(question=question)},
                ]
            )
            payload = _parse_json(raw)
            route = Route(str(payload.get("route", "")).strip().lower())
            reason = str(payload.get("reason", "")).strip()
            decision = RouteDecision(route, reason)
            return self._apply_deadline_override(question, decision)
        except Exception:  # noqa: BLE001 - сбой/невалидный ответ LLM -> эвристика
            return self._fallback(question)

    @staticmethod
    def _apply_deadline_override(question: str, decision: RouteDecision) -> RouteDecision:
        if decision.route == Route.SQL:
            return decision
        text = question.lower()
        has_transfer = "восстановлен" in text or "перевод" in text
        has_context = any(
            hint in text
            for hint in (
                "студент",
                "спбпу",
                "университ",
                "контракт",
                "квот",
                "очн",
                "заочн",
                "иностран",
                "срок",
                "документ",
            )
        )
        if has_transfer and has_context:
            if decision.route == Route.HYBRID:
                return decision
            return RouteDecision(Route.SQL, f"{decision.reason}; override: сроки восстановления/перевода".strip("; "))
        return decision

    @staticmethod
    def _fallback(question: str) -> RouteDecision:
        text = question.lower()
        sql_hit = any(hint in text for hint in _SQL_HINTS)
        rag_hit = any(hint in text for hint in _RAG_HINTS)
        if sql_hit and rag_hit:
            return RouteDecision(Route.HYBRID, "совпадение признаков SQL и RAG (эвристика)")
        if sql_hit:
            return RouteDecision(Route.SQL, "признаки запроса о программах (эвристика)")
        return RouteDecision(Route.RAG, "эвристика по умолчанию")


def _parse_json(raw: str) -> dict:
    match = _JSON_RE.search(raw or "")
    if not match:
        raise ValueError("В ответе маршрутизатора нет JSON")
    payload = json.loads(match.group(0))
    if not isinstance(payload, dict):
        raise TypeError("Некорректный JSON маршрутизатора")
    return payload