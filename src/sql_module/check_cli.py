"""CLI: диагностика SQL-модуля (подключение, схема, пробный text-to-SQL).

Примеры:
    python -m src.sql_module.check_cli
    python -m src.sql_module.check_cli --question "Сколько стоит обучение на ИИ?"
"""
from __future__ import annotations

import argparse

from ..common.config import get_settings
from ..llm.factory import build_llm_client
from .db import SQLDatabase, SQLDatabaseError
from .text2sql import TextToSQL, format_result_markdown


def main() -> None:
    parser = argparse.ArgumentParser(description="Диагностика SQL-модуля")
    parser.add_argument(
        "--question",
        "-q",
        help="Проверить text-to-SQL на реальном вопросе (использует LLM)",
    )
    args = parser.parse_args()

    settings = get_settings()
    db = SQLDatabase(settings)

    print(f"БД:      {settings.sql_db_name}")
    print(f"Пользователь: {settings.sql_user}")
    print()

    if not db.ping():
        print("Подключение НЕ удалось. Проверьте SQL_USER / SQL_PASSWORD в .env")
        print("и доступ пользователя к базе.")
        raise SystemExit(1)
    print("Подключение: OK")

    try:
        schema = db.schema_text()
    except SQLDatabaseError as exc:
        print(f"Схема недоступна: {exc}")
        raise SystemExit(1) from exc
    print()
    print(schema)

    if not args.question:
        return

    llm = build_llm_client(settings)
    result = TextToSQL(db, llm, max_rows=settings.sql_max_rows).answer(args.question)
    print("-" * 60)
    if result.error:
        print(f"Ошибка: {result.error}")
        raise SystemExit(1)
    print(f"SQL: {result.sql}")
    print(f"Строк: {result.row_count}")
    if result.result is not None:
        print(format_result_markdown(result.result))


if __name__ == "__main__":
    main()
