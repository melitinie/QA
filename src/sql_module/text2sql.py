"""Text-to-SQL: генерация SELECT по вопросу, валидация и выполнение."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Protocol

import sqlparse
from sqlparse import tokens as T

from .db import QueryResult, SQLDatabase, SQLDatabaseError
from .program_overview import ProgramOverview

MAX_ROWS_HARD_CAP = 200

FORBIDDEN_KEYWORDS = {
    "insert",
    "update",
    "delete",
    "merge",
    "drop",
    "alter",
    "create",
    "truncate",
    "grant",
    "revoke",
    "copy",
    "call",
    "do",
    "vacuum",
    "analyze",
    "reindex",
    "set",
    "reset",
    "begin",
    "commit",
    "rollback",
    "savepoint",
    "into",
}

# Функции, опасные при выполнении от суперпользователя (чтение файлов, управление
# сервером, смена настроек сессии). Даже SELECT не должен их вызывать.
FORBIDDEN_FUNCTIONS = {
    "pg_read_file",
    "pg_read_binary_file",
    "pg_ls_dir",
    "pg_stat_file",
    "lo_import",
    "lo_export",
    "dblink",
    "pg_sleep",
    "set_config",
    "pg_terminate_backend",
    "pg_cancel_backend",
    "pg_reload_conf",
    "pg_rotate_logfile",
    "pg_switch_wal",
    "pg_create_restore_point",
    "pg_start_backup",
    "pg_stop_backup",
    "pg_promote",
    "pg_wal_replay_pause",
    "pg_wal_replay_resume",
    "pg_drop_replication_slot",
    "pg_create_physical_replication_slot",
    "pg_create_logical_replication_slot",
}

_FORBIDDEN_FUNCTION_RE = re.compile(
    r"\b(" + "|".join(sorted(FORBIDDEN_FUNCTIONS)) + r")\s*\(", re.IGNORECASE
)

_FENCE_RE = re.compile(r"```(?:sql)?\s*(.+?)```", re.DOTALL | re.IGNORECASE)
_START_RE = re.compile(r"\b(select|with)\b", re.IGNORECASE)
_LIMIT_RE = re.compile(r"\blimit\s+(\d+)(\s+offset\s+\d+)?\s*$", re.IGNORECASE)


class SQLValidationError(ValueError):
    pass


class Completion(Protocol):
    def complete(self, messages: list[dict[str, str]]) -> str: ...


TEXT2SQL_SYSTEM_PROMPT = """Ты — эксперт по PostgreSQL. По вопросу пользователя составь ОДИН корректный SELECT-запрос к базе образовательных программ.

ПРАВИЛА:
1. Только SELECT (допускается WITH ... SELECT). Никаких INSERT, UPDATE, DELETE, DDL и нескольких запросов.
2. Используй только таблицы и колонки из схемы ниже; имена — точно как в схеме. Не придумывай колонки.
3. Для всех текстовых фильтров и поиска по названиям используй ILIKE '%...%' (регистронезависимо). Никогда не используй LIKE или точное равенство (=) для пользовательских текстовых значений (названия, типы процедур, категории, основания), так как регистр и формулировки могут отличаться. Для программ/направлений ищи по ep.profile_name ILIKE '%...%' OR ep.search_text ILIKE '%...%' (можно добавить d.name ILIKE '%...%', если присоединена directions).
4. Учитывай уровень (degree_level), форму (study_form), язык (language), учебный год (academic_year).
5. Стоимость: tuition_russian — для граждан РФ, tuition_visa_free — для иностранцев без визы, tuition_visa — для иностранцев с визой. NULL — это отсутствие данных, а не 0. Если в notes указана «единая стоимость для всех иностранных граждан», разделять визовых и безвизовых не нужно.
6. Выбирай только поля, нужные для ответа. Для перечня программ используй profile_name, study_form, academic_year и упорядочи вывод. Колонки tuition_* выбирай только для вопросов о стоимости или для фильтра по цене.
7. Не форматируй цены через CONCAT, CASE или to_char — возвращай числовые колонки tuition_* как есть. Форматированием ответа занимается отдельный слой.
8. Первичный ключ educational_programs — id. Колонки program_id в educational_programs НЕТ: она есть только в program_contacts. Для контактов используй JOIN program_contacts pc ON pc.program_id = ep.id.
9. Присоединяй directions/program_contacts только если их поля нужны в ответе или фильтре. Лишний JOIN может отбросить программы, поэтому не заменяй им поиск по profile_name/search_text.
10. Если нужна одна строка на программу, используй DISTINCT ON (ep.id) и начинай ORDER BY с ep.id; не ссылайся на колонки, которых нет в схеме.
11. Общий объём и ценовой диапазон определяй по всем строкам, соответствующим фильтрам, до LIMIT. Для количества используй COUNT, для диапазона используй MIN и MAX с отдельными полями по запрошенным категориям.
12. Верни ТОЛЬКО SQL-запрос, без пояснений и без markdown-разметки.

СХЕМА:
{schema}
"""

TEXT2SQL_USER_TEMPLATE = """Вопрос пользователя:
{question}

SQL:"""

TEXT2SQL_REPAIR_TEMPLATE = """Предыдущий SQL-запрос не выполнился.

Вопрос пользователя:
{question}

Запрос:
{sql}

Ошибка:
{error}

Исправь запрос: проверь имена таблиц и колонок по схеме из системного сообщения.
Верни ТОЛЬКО исправленный SQL, без пояснений."""


@dataclass(frozen=True)
class SqlResult:
    question: str
    sql: str | None = None
    result: QueryResult | None = None
    error: str | None = None
    formatted_answer: str | None = None

    @property
    def columns(self) -> list[str]:
        return self.result.columns if self.result else []

    @property
    def rows(self) -> list[dict[str, Any]]:
        return self.result.rows if self.result else []

    @property
    def row_count(self) -> int:
        return len(self.rows)

    @property
    def is_empty(self) -> bool:
        return self.result is None or self.result.is_empty()


def _first_statement_end(sql: str) -> int | None:
    """Позиция первого `;` вне строкового литерала ('' внутри строки — экранирование)."""
    in_quote = False
    index = 0
    while index < len(sql):
        char = sql[index]
        if char == "'":
            if in_quote and index + 1 < len(sql) and sql[index + 1] == "'":
                index += 2
                continue
            in_quote = not in_quote
        elif char == ";" and not in_quote:
            return index
        index += 1
    return None


def _has_unbalanced_quotes(sql: str) -> bool:
    in_quote = False
    index = 0
    while index < len(sql):
        char = sql[index]
        if char == "'":
            if in_quote and index + 1 < len(sql) and sql[index + 1] == "'":
                index += 2
                continue
            in_quote = not in_quote
        index += 1
    return in_quote


def extract_sql(text: str) -> str:
    """Достать SQL из ответа модели (снимает ```-обёртку и преамбулу)."""
    fenced = _FENCE_RE.search(text)
    candidate = fenced.group(1) if fenced else text
    match = _START_RE.search(candidate)
    if not match:
        raise SQLValidationError("Модель не вернула SELECT-запрос")
    sql = candidate[match.start() :]
    # обрезаем возможные пояснения после запроса, не ломая строковые литералы
    end = _first_statement_end(sql)
    if end is not None:
        sql = sql[:end]
    return sql.strip()


def validate_sql(sql: str, max_rows: int = 50) -> str:
    """Проверить, что это один read-only SELECT, и ограничить число строк."""
    stripped = sql.strip().rstrip(";").strip()
    if not stripped:
        raise SQLValidationError("Пустой SQL-запрос")
    if _has_unbalanced_quotes(stripped):
        raise SQLValidationError("Незавершённый строковый литерал в SQL-запросе")

    statements = [s for s in sqlparse.parse(stripped) if str(s).strip()]
    if len(statements) != 1:
        raise SQLValidationError("Разрешён только один SQL-запрос")

    statement = statements[0]
    first_keyword = _first_keyword(statement)
    if first_keyword not in {"select", "with"}:
        raise SQLValidationError(
            f"Разрешены только SELECT-запросы (получено: {first_keyword or 'неизвестно'})"
        )

    for token in statement.flatten():
        if token.ttype in T.Keyword and token.value.lower() in FORBIDDEN_KEYWORDS:
            raise SQLValidationError(f"Запрещённая операция в запросе: {token.value}")

    forbidden_fn = _FORBIDDEN_FUNCTION_RE.search(stripped)
    if forbidden_fn:
        raise SQLValidationError(
            f"Запрещённая функция в запросе: {forbidden_fn.group(1)}"
        )

    limit = max(1, min(int(max_rows), MAX_ROWS_HARD_CAP))
    return _enforce_limit(stripped, limit)


def _first_keyword(statement) -> str:
    for token in statement.tokens:
        if token.is_whitespace or token.ttype in T.Comment:
            continue
        return token.value.lower()
    return ""


def _enforce_limit(sql: str, max_rows: int) -> str:
    match = _LIMIT_RE.search(sql)
    if match:
        value = int(match.group(1))
        if value <= max_rows:
            return sql
        offset = match.group(2) or ""
        return sql[: match.start()].rstrip() + f" LIMIT {max_rows}{offset}"
    return sql.rstrip() + f" LIMIT {max_rows}"


def format_result_markdown(result: QueryResult) -> str:
    """Компактное представление результата для промпта."""
    if result.is_empty():
        return "(запрос вернул 0 строк)"
    header = "| " + " | ".join(result.columns) + " |"
    separator = "| " + " | ".join("---" for _ in result.columns) + " |"
    lines = [header, separator]
    for row in result.rows:
        cells = [str(row.get(column, "")) for column in result.columns]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def sql_result_to_prompt(result: SqlResult) -> str:
    """Блок [SQL] для итогового промпта."""
    if result.error:
        return f"Запрос к базе не выполнен: {result.error}"
    if not result.sql:
        return "SQL-запрос не сформирован."
    body = format_result_markdown(result.result) if result.result else "(нет данных)"
    return f"SQL-запрос:\n{result.sql}\n\nРезультат ({result.row_count} строк):\n{body}"


class TextToSQL:
    def __init__(
        self,
        db: SQLDatabase,
        llm: Completion,
        max_rows: int = 50,
        max_attempts: int = 2,
    ) -> None:
        self.db = db
        self.llm = llm
        self.max_rows = max_rows
        # Первая попытка + один ремонт по тексту ошибки БД.
        self.max_attempts = max(1, max_attempts)

    def answer(self, question: str) -> SqlResult:
        question = question.strip()
        if not question:
            raise ValueError("Question must not be empty")

        overview = ProgramOverview.from_question(question)
        if overview is not None:
            sql = validate_sql(overview.query(), self.max_rows)
            try:
                result = self.db.execute(sql)
            except SQLDatabaseError as exc:
                return SqlResult(question=question, sql=sql, error=str(exc))
            return SqlResult(
                question=question,
                sql=sql,
                result=result,
                formatted_answer=overview.format_answer(result) if not result.is_empty() else None,
            )

        try:
            schema = self.db.schema_text()
        except SQLDatabaseError as exc:
            return SqlResult(question=question, error=str(exc))

        messages = [
            {"role": "system", "content": TEXT2SQL_SYSTEM_PROMPT.format(schema=schema)},
            {"role": "user", "content": TEXT2SQL_USER_TEMPLATE.format(question=question)},
        ]
        sql: str | None = None
        last_error = ""
        for attempt in range(self.max_attempts):
            try:
                raw = self.llm.complete(messages)
                sql = validate_sql(extract_sql(raw), self.max_rows)
                result = self.db.execute(sql)
                return SqlResult(question=question, sql=sql, result=result)
            except (SQLValidationError, SQLDatabaseError) as exc:
                last_error = str(exc)
                if attempt + 1 >= self.max_attempts:
                    break
                messages = [
                    *messages,
                    {"role": "assistant", "content": sql or raw},
                    {
                        "role": "user",
                        "content": TEXT2SQL_REPAIR_TEMPLATE.format(
                            question=question, sql=sql or raw, error=last_error
                        ),
                    },
                ]
            except Exception as exc:  # noqa: BLE001 - сбой LLM не должен ронять систему
                return SqlResult(question=question, error=f"Ошибка генерации SQL: {exc}")
        return SqlResult(question=question, sql=sql, error=last_error)