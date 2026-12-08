"""Тесты SQL-модуля: извлечение/валидация SQL и text-to-SQL (БД замокана)."""
from __future__ import annotations

import pytest

from src.sql_module.db import QueryResult, SQLDatabaseError
from src.sql_module.text2sql import (
    SqlResult,
    SQLValidationError,
    TextToSQL,
    extract_sql,
    format_result_markdown,
    sql_result_to_prompt,
    validate_sql,
)


def test_extract_sql_from_markdown_fence():
    raw = "```sql\nSELECT profile_name FROM educational_programs\n```"
    assert extract_sql(raw).startswith("SELECT profile_name")


def test_extract_sql_skips_preamble():
    raw = "Вот запрос: SELECT 1;"
    assert extract_sql(raw) == "SELECT 1"


def test_extract_sql_keeps_semicolon_inside_string():
    raw = (
        "SELECT CONCAT('Без визы: ', tuition_visa_free, '; с визой: ', tuition_visa) "
        "AS cost FROM educational_programs"
    )
    assert extract_sql(raw) == raw


def test_extract_sql_stops_after_first_statement():
    raw = "SELECT 1; SELECT 2"
    assert extract_sql(raw) == "SELECT 1"


def test_validate_rejects_unterminated_string():
    with pytest.raises(SQLValidationError, match="строковый литерал"):
        validate_sql("SELECT CONCAT('Без визы: ", max_rows=50)


def test_validate_accepts_select_and_adds_limit():
    sql = validate_sql("SELECT profile_name FROM educational_programs", max_rows=50)
    assert sql.endswith("LIMIT 50")


def test_validate_caps_limit():
    sql = validate_sql("SELECT 1 LIMIT 500", max_rows=50)
    assert sql.endswith("LIMIT 50")
    assert "500" not in sql


def test_validate_keeps_small_limit():
    assert validate_sql("SELECT 1 LIMIT 5", max_rows=50).endswith("LIMIT 5")


def test_validate_preserves_offset():
    sql = validate_sql("SELECT 1 LIMIT 500 OFFSET 10", max_rows=50)
    assert sql.endswith("LIMIT 50 OFFSET 10")


def test_validate_allows_cte():
    sql = validate_sql("WITH x AS (SELECT 1 AS a) SELECT a FROM x", max_rows=10)
    assert sql.lower().startswith("with")
    assert sql.endswith("LIMIT 10")


@pytest.mark.parametrize(
    "bad",
    [
        "DELETE FROM educational_programs",
        "UPDATE educational_programs SET profile_name = 'x'",
        "DROP TABLE educational_programs",
        "SET statement_timeout = 1",
        "SELECT 1; DROP TABLE educational_programs",
        "CREATE TABLE x (a int)",
    ],
)
def test_validate_rejects_dangerous_sql(bad):
    with pytest.raises(SQLValidationError):
        validate_sql(bad, max_rows=50)


def test_validate_rejects_select_into():
    with pytest.raises(SQLValidationError):
        validate_sql("SELECT * INTO new_table FROM educational_programs", max_rows=50)


@pytest.mark.parametrize(
    "bad",
    [
        "SELECT pg_read_file('/etc/passwd')",
        "SELECT set_config('statement_timeout', '0', false)",
        "WITH x AS (SELECT pg_sleep(10)) SELECT * FROM x",
        "SELECT lo_import('/tmp/x')",
    ],
)
def test_validate_rejects_dangerous_functions(bad):
    with pytest.raises(SQLValidationError):
        validate_sql(bad, max_rows=50)


def test_format_result_markdown():
    result = QueryResult(
        columns=["profile_name", "tuition_visa"],
        rows=[{"profile_name": "ИИ", "tuition_visa": 300000}],
    )
    md = format_result_markdown(result)
    assert "profile_name" in md
    assert "ИИ" in md
    assert "300000" in md


def test_format_empty_result():
    assert "0 строк" in format_result_markdown(QueryResult(columns=["a"], rows=[]))


class FakeDB:
    def __init__(self, result: QueryResult | None = None, error: Exception | None = None) -> None:
        self._result = result
        self._error = error

    def schema_text(self) -> str:
        return "Таблица educational_programs — образовательные программы."

    def execute(self, sql: str) -> QueryResult:
        if self._error is not None:
            raise self._error
        assert self._result is not None
        return self._result


class FlakyDB(FakeDB):
    """Первый запрос с bad_marker падает, исправленный — проходит."""

    def __init__(self, result: QueryResult, bad_marker: str) -> None:
        super().__init__(result)
        self.bad_marker = bad_marker
        self.executed: list[str] = []

    def execute(self, sql: str) -> QueryResult:
        self.executed.append(sql)
        if self.bad_marker in sql:
            raise SQLDatabaseError('столбец "ep.program_id" не существует')
        return super().execute(sql)


class SequencedLLM:
    def __init__(self, replies: list[str]) -> None:
        self.replies = replies
        self.calls = 0
        self.last_messages: list[dict[str, str]] | None = None

    def complete(self, messages: list[dict[str, str]]) -> str:
        self.last_messages = messages
        reply = self.replies[min(self.calls, len(self.replies) - 1)]
        self.calls += 1
        return reply


class FakeLLM:
    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.last_messages: list[dict[str, str]] | None = None

    def complete(self, messages: list[dict[str, str]]) -> str:
        self.last_messages = messages
        return self.reply


def test_text2sql_returns_rows():
    db = FakeDB(QueryResult(columns=["profile_name"], rows=[{"profile_name": "ИИ"}]))
    module = TextToSQL(db, FakeLLM("SELECT profile_name FROM educational_programs"), max_rows=50)

    result = module.answer("Какие есть программы?")

    assert result.error is None
    assert result.sql is not None and result.sql.endswith("LIMIT 50")
    assert result.row_count == 1
    assert result.rows[0]["profile_name"] == "ИИ"


def test_text2sql_reports_validation_error():
    module = TextToSQL(FakeDB(QueryResult(columns=[], rows=[])), FakeLLM("DELETE FROM educational_programs"))
    result = module.answer("удали всё")
    assert result.sql is None
    assert result.error is not None and "SELECT" in result.error


def test_text2sql_reports_db_error():
    module = TextToSQL(FakeDB(error=SQLDatabaseError("нет доступа")), FakeLLM("SELECT 1"))
    result = module.answer("вопрос")
    assert result.error is not None and "нет доступа" in result.error


def test_sql_result_to_prompt_contains_sql_and_rows():
    result = SqlResult(
        question="q",
        sql="SELECT a FROM t LIMIT 1",
        result=QueryResult(columns=["a"], rows=[{"a": 1}]),
    )
    block = sql_result_to_prompt(result)
    assert "SELECT a" in block
    assert "1 строк" in block


def test_text2sql_retries_after_db_error():
    db = FlakyDB(
        QueryResult(columns=["profile_name"], rows=[{"profile_name": "Менеджмент"}]),
        bad_marker="ep.program_id",
    )
    llm = SequencedLLM(
        [
            "SELECT ep.profile_name FROM educational_programs ep ORDER BY ep.program_id",
            "SELECT ep.profile_name FROM educational_programs ep ORDER BY ep.id",
        ]
    )
    module = TextToSQL(db, llm, max_rows=50, max_attempts=2)

    result = module.answer("Сколько стоит поступить на менеджмент?")

    assert result.error is None
    assert result.sql is not None and result.sql.endswith("ORDER BY ep.id LIMIT 50")
    assert result.row_count == 1
    assert len(db.executed) == 2
    assert llm.calls == 2
    repair_message = llm.last_messages[-1]["content"]
    assert "Ошибка:" in repair_message
    assert "ep.program_id" in repair_message


def test_text2sql_does_not_retry_when_disabled():
    db = FlakyDB(
        QueryResult(columns=["profile_name"], rows=[]),
        bad_marker="ep.program_id",
    )
    llm = SequencedLLM(
        [
            "SELECT ep.profile_name FROM educational_programs ep ORDER BY ep.program_id",
            "SELECT ep.profile_name FROM educational_programs ep ORDER BY ep.id",
        ]
    )
    module = TextToSQL(db, llm, max_rows=50, max_attempts=1)

    result = module.answer("вопрос")

    assert result.error is not None and "program_id" in result.error
    assert result.sql is not None and "ORDER BY ep.program_id" in result.sql
    assert llm.calls == 1
    assert len(db.executed) == 1


def test_text2sql_repair_succeeds_after_validation_error():
    db = FakeDB(QueryResult(columns=["a"], rows=[{"a": 1}]))
    llm = SequencedLLM(
        [
            "DELETE FROM educational_programs",
            "SELECT 1 AS a",
        ]
    )
    module = TextToSQL(db, llm, max_rows=50, max_attempts=2)

    result = module.answer("вопрос")

    assert result.error is None
    assert result.sql == "SELECT 1 AS a LIMIT 50"
    assert llm.calls == 2
    assert "Исправь запрос" in llm.last_messages[-1]["content"]