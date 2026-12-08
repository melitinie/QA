"""Доступ к реляционной БД образовательных программ (только чтение)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from ..common.config import Settings


class SQLDatabaseError(RuntimeError):
    pass


@dataclass(frozen=True)
class QueryResult:
    columns: list[str]
    rows: list[dict[str, Any]]

    def is_empty(self) -> bool:
        return not self.rows


@dataclass(frozen=True)
class TableSchema:
    name: str
    label: str
    columns: list[tuple[str, str]]
    primary_key: list[str]
    foreign_keys: list[tuple[str, str, str]] = field(default_factory=list)
    samples: dict[str, list[str]] = field(default_factory=dict)


_TABLE_LABELS = {
    "direction_groups": "укрупнённые группы направлений",
    "directions": "направления подготовки",
    "educational_programs": "образовательные программы",
    "program_contacts": "контакты приёмных комиссий программ",
    "transfer_reinstatement_deadlines": "сроки восстановления и перевода иностранных студентов",
    "summer_school_programs": "программы Международной политехнической летней школы",
}

# Порядок описания в промпте: от справочников к программам и контактам.
_TABLE_ORDER = {name: index for index, name in enumerate(_TABLE_LABELS)}

_COLUMN_NOTES = {
    ("direction_groups", "code"): "код группы направлений",
    ("direction_groups", "name"): "название группы",
    ("directions", "code"): "код направления",
    ("directions", "group_code"): "ссылка на group",
    ("directions", "name"): "название направления",
    ("directions", "degree_level"): "уровень образования",
    ("educational_programs", "direction_code"): "ссылка на directions.code",
    ("educational_programs", "profile_code"): "код профиля/программы",
    ("educational_programs", "profile_name"): "название профиля",
    ("educational_programs", "profile_name_en"): "название профиля (англ.)",
    ("educational_programs", "degree_level"): "уровень образования",
    ("educational_programs", "study_form"): "форма обучения",
    ("educational_programs", "language"): "язык обучения",
    ("educational_programs", "is_international"): "международная программа",
    (
        "educational_programs",
        "tuition_russian",
    ): "стоимость обучения (руб.) для граждан РФ",
    (
        "educational_programs",
        "tuition_visa_free",
    ): "стоимость обучения (руб.) для иностранцев, не требующих визы",
    (
        "educational_programs",
        "tuition_visa",
    ): "стоимость обучения (руб.) для иностранцев, требующих визу",
    ("educational_programs", "academic_year"): "учебный год",
    ("educational_programs", "notes"): "примечания (например, единая стоимость для иностранцев)",
    ("educational_programs", "search_text"): "полный текст карточки программы для поиска",
    ("program_contacts", "program_id"): "ссылка на educational_programs.id",
    ("program_contacts", "full_name"): "ФИО контактного лица",
    ("program_contacts", "phone"): "телефон",
    ("program_contacts", "email"): "электронная почта",
    ("transfer_reinstatement_deadlines", "academic_year"): "учебный год",
    ("transfer_reinstatement_deadlines", "semester"): "семестр (Осенний/Весенний)",
    ("transfer_reinstatement_deadlines", "process_type"): "тип процедуры (восстановление/перевод)",
    ("transfer_reinstatement_deadlines", "funding_type"): "основание (Контракт/Квота Правительства РФ)",
    ("transfer_reinstatement_deadlines", "study_form"): "форма обучения",
    ("transfer_reinstatement_deadlines", "applicant_category"): "категория заявителя (визовый/безвизовый и т.п.)",
    ("transfer_reinstatement_deadlines", "date_start"): "дата начала приёма документов",
    ("transfer_reinstatement_deadlines", "date_end"): "дата окончания приёма документов",
    ("transfer_reinstatement_deadlines", "source_file"): "файл-источник в корпусе",
    ("transfer_reinstatement_deadlines", "notes"): "примечания",
    ("summer_school_programs", "category"): "направление/блок программы",
    ("summer_school_programs", "program_name"): "название программы",
    ("summer_school_programs", "ects"): "ECTS-кредиты",
    ("summer_school_programs", "dates_text"): "даты проведения (как в источнике)",
    ("summer_school_programs", "year"): "год проведения",
    ("summer_school_programs", "url"): "ссылка на страницу программы",
    ("summer_school_programs", "source_file"): "файл-источник в корпусе",
    ("summer_school_programs", "notes"): "примечания",
}

# Колонки, для которых полезно показать примеры значений в описании схемы.
_SAMPLE_COLUMNS = {
    "degree_level",
    "study_form",
    "language",
    "academic_year",
    "is_international",
    "name",
    "semester",
    "funding_type",
    "process_type",
    "applicant_category",
    "category",
    "year",
}


class SQLDatabase:
    """Read-only доступ к реляционной базе (транзакция READ ONLY + таймаут)."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._engine: Engine = create_engine(
            settings.sql_database_url,
            pool_pre_ping=True,
            connect_args={
                "connect_timeout": 5,
                "options": f"-c statement_timeout={int(settings.sql_timeout_ms)}",
            },
        )
        self._schema_text: str | None = None

    # ---- introspection ----------------------------------------------------

    def introspect(self) -> list[TableSchema]:
        inspector = inspect(self._engine)
        tables: list[TableSchema] = []
        try:
            names = [t for t in inspector.get_table_names() if t in _TABLE_LABELS]
            names.sort(key=lambda name: _TABLE_ORDER.get(name, len(_TABLE_ORDER)))
        except SQLAlchemyError as exc:
            raise SQLDatabaseError(f"Не удалось прочитать схему БД: {exc}") from exc

        for name in names:
            columns = inspector.get_columns(name)
            primary_key = list(inspector.get_pk_constraint(name).get("constrained_columns") or [])
            foreign_keys = [
                (fk["constrained_columns"][0], fk["referred_table"], fk["referred_columns"][0])
                for fk in inspector.get_foreign_keys(name)
            ]
            samples = self._sample_values(name, columns)
            tables.append(
                TableSchema(
                    name=name,
                    label=_TABLE_LABELS.get(name, name),
                    columns=[(c["name"], str(c["type"])) for c in columns],
                    primary_key=primary_key,
                    foreign_keys=foreign_keys,
                    samples=samples,
                )
            )
        return tables

    def _sample_values(self, table: str, columns: list[dict[str, Any]]) -> dict[str, list[str]]:
        samples: dict[str, list[str]] = {}
        names = {c["name"] for c in columns}
        for column in sorted(names & _SAMPLE_COLUMNS):
            query = (
                f'SELECT DISTINCT "{column}"::text AS value FROM "{table}" '
                f'WHERE "{column}" IS NOT NULL LIMIT 6'
            )
            try:
                result = self.execute(query)
            except SQLDatabaseError:
                continue
            values = [str(row["value"]) for row in result.rows if row.get("value")]
            if values:
                samples[column] = values
        return samples

    def schema_text(self) -> str:
        if self._schema_text is None:
            self._schema_text = self._build_schema_text()
        return self._schema_text

    def _build_schema_text(self) -> str:
        tables = self.introspect()
        if not tables:
            raise SQLDatabaseError("В базе не найдены ожидаемые таблицы образовательных программ")

        lines = [
            "Схема реляционной базы данных образовательных программ (PostgreSQL):",
            "",
        ]
        for table in tables:
            lines.append(f"Таблица {table.name} — {table.label}.")
            fk_map = {column: (ref_table, ref_column) for column, ref_table, ref_column in table.foreign_keys}
            for column, column_type in table.columns:
                extras: list[str] = []
                if column in table.primary_key:
                    extras.append("PRIMARY KEY")
                if column in fk_map:
                    ref_table, ref_column = fk_map[column]
                    extras.append(f"FOREIGN KEY -> {ref_table}.{ref_column}")
                note = _COLUMN_NOTES.get((table.name, column))
                if note:
                    extras.append(note)
                suffix = f" — {'; '.join(extras)}" if extras else ""
                lines.append(f"  - {column} {column_type}{suffix}")
            if table.samples:
                lines.append("  Примеры значений:")
                for column, values in table.samples.items():
                    lines.append(f"    {column}: {', '.join(values)}")
            lines.append("")
        return "\n".join(lines)

    # ---- execution --------------------------------------------------------

    def execute(self, sql: str) -> QueryResult:
        try:
            with self._engine.connect() as connection:
                transaction = connection.begin()
                try:
                    connection.execute(text("SET TRANSACTION READ ONLY"))
                    connection.execute(
                        text(f"SET LOCAL statement_timeout = {int(self.settings.sql_timeout_ms)}")
                    )
                    result = connection.execute(text(sql))
                    columns = list(result.keys())
                    rows = [_normalize_row(dict(row._mapping)) for row in result]
                finally:
                    transaction.rollback()
        except SQLAlchemyError as exc:
            raise SQLDatabaseError(f"Ошибка выполнения SQL: {exc}") from exc
        return QueryResult(columns=columns, rows=rows)

    def ping(self) -> bool:
        try:
            self.execute("SELECT 1 AS ok")
        except SQLDatabaseError:
            return False
        return True


def _normalize_row(row: dict[str, Any]) -> dict[str, Any]:
    normalized: dict[str, Any] = {}
    for key, value in row.items():
        if isinstance(value, Decimal):
            normalized[key] = float(value)
        elif isinstance(value, (date, datetime)):
            normalized[key] = value.isoformat()
        else:
            normalized[key] = value
    return normalized