"""Постобработка ответов: защита от утечки внутренних технических деталей."""
from __future__ import annotations

import re

_SQL_LEAK_PATTERNS = [
    re.compile(r"(?i)\bSQL[- ]?запрос[а-яё]*\b"),
    re.compile(r"(?i)\bрезультат[а-яё]* (?:вашего |ваш |)SQL\b"),
    re.compile(r"(?i)\bколонк[а-яё]*\b"),
    re.compile(r"(?i)\bтаблиц[а-яё]* (?:результатов|базы данных)\b"),
    re.compile(r"(?i)\bSELECT\b.*\bFROM\b"),
]


def sanitize_answer(answer: str) -> str:
    """Убирает прямые упоминания SQL/таблиц из пользовательского ответа."""
    if not answer:
        return answer
    cleaned = answer
    cleaned = re.sub(
        r"(?i)\bЯзык каждой образовательной программы указан в колонке \"language\" таблицы результатов вашего SQL-запроса\.?",
        "Информация о языке обучения приведена ниже.",
        cleaned,
    )
    cleaned = re.sub(
        r"(?i)\b(?:в|из) (?:колонке|поле) [\"']?[a-zA-Z_][a-zA-Z0-9_]*[\"']? (?:таблицы|результатов)[^.]*\.",
        "",
        cleaned,
    )
    cleaned = re.sub(r"\bNoNo\b", "№", cleaned)
    cleaned = re.sub(r"\bNo\.?\s*(\d)", r"№ \1", cleaned)
    for pattern in _SQL_LEAK_PATTERNS:
        cleaned = pattern.sub("", cleaned)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()
