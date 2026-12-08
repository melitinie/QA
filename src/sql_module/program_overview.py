"""Обзоры программ и стоимости по уровню образования."""
from __future__ import annotations

import re
from dataclasses import dataclass

from .db import QueryResult


_DEGREE = r"(?P<degree>бакалавриат[ае]?|магистратур[аеуы]|специалитет[ае]?|аспирантур[аеуы])"
_UNIVERSITY = r"(?: (?:в )?спбпу)?"
_CATALOG = re.compile(
    r"(?:какие (?:есть )?(?:программы|профили)|"
    r"(?:(?:покажи|покажите) )?(?:список|перечень) (?:программ|профилей)) "
    rf"(?:есть (?:на|в) )?{_DEGREE}(?: есть| доступны| предлагаются)?{_UNIVERSITY}"
)
_TUITION = re.compile(
    r"(?:сколько (?:стоит|стоят) (?:(?:обучение (?:в|на)|программы) )?|"
    r"(?:какая )?стоимость (?:(?:обучения(?: (?:в|на))?|программ) )?|"
    r"цены на (?:программы )?)"
    rf"{_DEGREE}{_UNIVERSITY}"
)

_DEGREE_NAMES = {
    "бакалавриат": "Бакалавриат",
    "магистратур": "Магистратура",
    "специалитет": "Специалитет",
    "аспирантур": "Аспирантура",
}
_TARIFFS = {
    "tuition_russian": "Для граждан РФ",
    "tuition_visa_free": "Для иностранных граждан без визы",
    "tuition_visa": "Для иностранных граждан с визой",
}


@dataclass(frozen=True)
class ProgramOverview:
    degree: str
    tuition: bool

    @classmethod
    def from_question(cls, question: str) -> ProgramOverview | None:
        normalized = " ".join(question.casefold().split()).rstrip("?.! ")
        tuition_match = _TUITION.fullmatch(normalized)
        match = tuition_match or _CATALOG.fullmatch(normalized)
        if match is None:
            return None
        degree = next(name for stem, name in _DEGREE_NAMES.items() if match["degree"].startswith(stem))
        return cls(degree=degree, tuition=tuition_match is not None)

    def query(self) -> str:
        # Название уровня берётся из закрытого списка, параметры из вопроса в SQL не передаются.
        if self.tuition:
            ranges = ",\n       ".join(
                f"MIN({column}) AS {column}_min, MAX({column}) AS {column}_max"
                for column in _TARIFFS
            )
            return f"""
SELECT academic_year, study_form, COUNT(*) OVER () AS total_count,
       {ranges}
FROM educational_programs
WHERE degree_level = '{self.degree}'
GROUP BY academic_year, study_form
ORDER BY academic_year DESC NULLS LAST, study_form NULLS LAST
"""
        return f"""
WITH profiles AS (
    SELECT DISTINCT profile_name, study_form, academic_year
    FROM educational_programs
    WHERE degree_level = '{self.degree}' AND NULLIF(BTRIM(profile_name), '') IS NOT NULL
)
SELECT profile_name, study_form, academic_year, COUNT(*) OVER () AS total_count
FROM profiles
ORDER BY academic_year DESC NULLS LAST, study_form NULLS LAST, profile_name
LIMIT 15
"""

    def format_answer(self, result: QueryResult) -> str:
        if result.is_empty():
            return ""
        lines = [f"**{self.degree}**"]
        total = result.rows[0]["total_count"]
        if self.tuition:
            lines = [f"**{self.degree} — стоимость обучения**"]
            for row in result.rows:
                lines.extend(["", f"**{_group_label(row)}**", ""])
                for column, label in _TARIFFS.items():
                    minimum, maximum = row[f"{column}_min"], row[f"{column}_max"]
                    if minimum is None:
                        amount = "нет данных"
                    elif minimum == maximum:
                        amount = f"{_rubles(minimum)} ₽"
                    else:
                        amount = f"{_rubles(minimum)}–{_rubles(maximum)} ₽"
                    lines.append(f"- {label} — {amount}")
            if len(result.rows) < total:
                lines.extend(["", f"Показано групп тарифов: {len(result.rows)} из {total}."])
        else:
            lines.extend(["", f"Профилей с учётом формы и учебного года: **{total}**."])
            if len(result.rows) < total:
                lines.append(f"Ниже первые {len(result.rows)} из {total}.")
            lines.append("")
            lines.extend(
                f"- {row['profile_name']} ({_group_label(row)})"
                for row in result.rows
            )
        return "\n".join(lines)


def _group_label(row: dict) -> str:
    form = row["study_form"] or "форма обучения не указана"
    year = row["academic_year"]
    return f"{form}, {year}" if year else form


def _rubles(amount: int | float) -> str:
    # SQLDatabase возвращает Decimal как float, включая целые цены.
    number = f"{amount:,.2f}".rstrip("0").rstrip(".")
    return number.replace(",", "\u202f").replace(".", ",")
