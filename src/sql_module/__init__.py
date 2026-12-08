"""SQL-модуль: read-only доступ к базе образовательных программ и text-to-SQL."""
from .db import QueryResult, SQLDatabase, SQLDatabaseError
from .text2sql import SqlResult, TextToSQL, validate_sql

__all__ = [
    "QueryResult",
    "SQLDatabase",
    "SQLDatabaseError",
    "SqlResult",
    "TextToSQL",
    "validate_sql",
]