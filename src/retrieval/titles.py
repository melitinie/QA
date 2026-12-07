"""Канонизация заголовков документов: pdf-имена -> человекочитаемые названия."""
from __future__ import annotations

import re
from urllib.parse import unquote

# Частые документы корпуса. Ключ — исходный заголовок (как в chunks_all.json).
_CANONICAL: dict[str, str] = {
    "Pravila_priema.pdf": "Правила приема в СПбПУ",
    "pravila_vnutrennego_rasporyadka_obuchayushchihsya_(2024)": (
        "Правила внутреннего распорядка обучающихся (2024)"
    ),
    "model-regulations-institute.pdf": "Типовое положение об институте",
    "Accred_2003.pdf": "Свидетельство о государственной аккредитации (2003)",
    "vypiska_akkred_2026_2.pdf": "Выписка из реестра аккредитации (2026)",
    "vypiska_license_2026_4.pdf": "Выписка из реестра лицензий (2026)",
    "residence-rules": "Правила проживания в общежитии",
    "personal_data_policy": "Политика обработки персональных данных",
    "personal_data_policy_eng": "Политика обработки персональных данных (EN)",
    "visa-application-form": "Форма заявления на визу",
    "sample-visa-application-form": "Образец заявления на визу",
    "health-insurance-2022.pdf": "Медицинское страхование (2022)",
    "number_places_phd.pdf": "Количество мест (аспирантура)",
    "number_places_master.pdf": "Количество мест (магистратура)",
    "number_places_bachelor_specialist.pdf": "Количество мест (бакалавриат и специалитет)",
    "passing_scores-2026.pdf": "Проходные баллы (2026)",
    "postgrad_1year_prices.pdf": "Стоимость обучения в аспирантуре (1 год)",
    "how-get-us.pdf": "Как добраться до СПбПУ",
    "entry_rules.pdf": "Правила въезда в РФ",
    "dactilascopia_rus.pdf": "Дактилоскопия иностранных граждан",
    "registraziya": "Регистрация по месту пребывания",
    "documents_for_visa_extension_rus": "Документы для продления визы",
    "medical_insurance_rus": "Медицинское страхование иностранных граждан",
    "arrival-notification_01-01-2023": "Уведомление о прибытии иностранного гражданина",
    "math-exam1.pdf": "Экзаменационные материалы по математике",
    "informatics_exam.pdf": "Экзаменационные материалы по информатике",
    "RuID_instructions.pdf": "Инструкция RuID",
    "contacts_institutes.pdf": "Контакты институтов",
    "institute_contacts_ru.pdf": "Контакты институтов",
    "contacts.pdf": "Контакты",
    "pamyatka_abiturient_oformlennaya_v1": "Памятка абитуриента",
    "application-for_restoration2023-5.pdf": "Заявление на восстановление",
    "application_for_transfer.pdf": "Заявление на перевод",
    "instruction_training_test.pdf": "Инструкция по прохождению тестирования",
    "order-76-19-01-2026.pdf": "Правила приема в аспирантуру на 2026/27 (архивная копия)",
}

_CANONICAL_LOWER: dict[str, str] = {key.lower(): value for key, value in _CANONICAL.items()}

_FOS = re.compile(r"^fos_(\d{4})\.pdf$", re.IGNORECASE)
_ORDER = re.compile(r"^order[-_](\d+)", re.IGNORECASE)
_METHOD = re.compile(r"^method_(\d{4})\.pdf$", re.IGNORECASE)


def canonical_title(title: str | None) -> str:
    """Возвращает читаемый заголовок; неизвестные имена чистит от расширений."""
    if not title:
        return ""
    title = title.strip()
    if title in _CANONICAL:
        return _CANONICAL[title]
    if title.lower() in _CANONICAL_LOWER:
        return _CANONICAL_LOWER[title.lower()]

    # Имена файлов с расширением: пробуем канонический вариант без него.
    stem = re.sub(r"\.(pdf|docx?|xlsx?|docm)$", "", title, flags=re.IGNORECASE)
    if stem != title:
        if stem in _CANONICAL:
            return _CANONICAL[stem]
        if stem.lower() in _CANONICAL_LOWER:
            return _CANONICAL_LOWER[stem.lower()]

    if match := _FOS.match(title):
        return f"Фонд оценочных средств ({match.group(1)})"
    if match := _METHOD.match(title):
        return f"Методические указания ({match.group(1)})"
    if match := _ORDER.match(title):
        return f"Приказ № {match.group(1)}"

    # Убираем расширение и подчёркивания у оставшихся технических имён.
    cleaned = re.sub(r"\.(pdf|docx?|xlsx?|docm)$", "", title, flags=re.IGNORECASE)
    cleaned = cleaned.replace("_", " ").strip()
    return cleaned


def display_title(title: str | None, url: str | None = None) -> str:
    """Читаемый заголовок источника; при пустом title берёт имя из URL."""
    readable = canonical_title(title)
    if readable:
        return readable
    if not url:
        return ""
    name = unquote(str(url).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1])
    return canonical_title(name)
