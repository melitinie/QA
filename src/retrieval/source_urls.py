"""Резолвинг локальных путей источников в публичные URL.

Чанки, собранные из скачанных PDF/DOCX, нередко хранят локальный путь
(``C:\\Users\\...\\md_export\\downloads\\visa-application-form.docx``).
В интерфейсе такой источник превращается в некликабельный текст, а в ответе
API — в утечку внутреннего пути. Здесь собраны ссылки на те же документы,
опубликованные на официальных сайтах СПбПУ.

Соответствие проверено по страницам spbstu.ru / english.spbstu.ru /
college.spbstu.ru / enroll.spbstu.ru: для каждого файла найдена страница,
которая на него ссылается. Машиночитаемая копия — ``docs/testing/source_url_map.json``.
Ничего не додумывается: если публичный адрес не подтверждён,
``resolve_source_url`` возвращает ``None``.
"""
from __future__ import annotations

import re
from urllib.parse import unquote, urlparse

_FILE_REF = re.compile(r"\(файл:\s*(?P<name>.+)\)\s*$", re.IGNORECASE)

# Проверенные публичные адреса документов корпуса. Ключ — имя локального файла.
_VERIFIED_DOCUMENT_URLS: dict[str, str] = {
    "01-cvil-engineering_20.pdf": (
        "https://english.spbstu.ru/upload/inter/2020/01-cvil-engineering_20.pdf"
    ),
    "1_inviv_trip_mobility.docx": (
        "https://www.spbstu.ru/upload/inter/1_inviv_trip_mobility.docx"
    ),
    "2_indiv_trip_practice.docx": (
        "https://www.spbstu.ru/upload/inter/2_indiv_trip_practice.docx"
    ),
    "30-adv-and-pr-in-int-communications_2022.pdf": (
        "https://english.spbstu.ru/upload/en/program/"
        "30-adv-and-pr-in-int-communications_2022.pdf"
    ),
    "3_group_trip_practice.docx": (
        "https://www.spbstu.ru/upload/inter/3_group_trip_practice.docx"
    ),
    "4_group-trip.docx": "https://www.spbstu.ru/upload/inter/4_group-trip.docx",
    "Shema_Engelsa_23.pdf": (
        "https://college.spbstu.ru/userfiles/files/prod_edu/Shema_Engelsa_23.pdf"
    ),
    "Shema_Primorskiy-63.pdf": (
        "https://college.spbstu.ru/userfiles/files/prod_edu/Shema_Primorskiy-63.pdf"
    ),
    "app-departure-reception-groups-trainees.docx": (
        "https://www.spbstu.ru/upload/inter/"
        "app-departure-reception-groups-trainees.docx"
    ),
    "app-study-abroad5.doc": "https://www.spbstu.ru/upload/inter/app-study-abroad5.doc",
    "app-study-abroad6.doc": "https://www.spbstu.ru/upload/inter/app-study-abroad6.doc",
    "application-departure-reception-groups-trainees-2024.docx": (
        "https://www.spbstu.ru/upload/inter/"
        "application-departure-reception-groups-trainees-2024.docx"
    ),
    "arrival-notification_01-01-2023.xls": (
        "https://www.spbstu.ru/upload/inter/rules_stay/"
        "arrival-notification_01-01-2023.xls"
    ),
    "bypass_list_only_for_foreign_citizens_2021.pdf": (
        "https://www.spbstu.ru/upload/inter/"
        "bypass_list_only_for_foreign_citizens_2021.pdf"
    ),
    "documents_for_visa_extension_rus.docx": (
        "https://www.spbstu.ru/upload/sveden/documents_for_visa_extension_rus.docx"
    ),
    "expert-opinion.doc": "https://www.spbstu.ru/upload/inter/expert-opinion.doc",
    "intelligent-systems-20.pdf": (
        "https://english.spbstu.ru/upload/inter/master-degree/intelligent-systems-20.pdf"
    ),
    "order-1646-14-06-2024.DOC": (
        "https://www.spbstu.ru/upload/sveden/order-1646-14-06-2024.DOC"
    ),
    "order-528-04-03-2025.DOC": (
        "https://www.spbstu.ru/upload/sveden/order-528-04-03-2025.DOC"
    ),
    "pamyatka_abiturient_oformlennaya_v1.pdf": (
        "https://college.spbstu.ru/userfiles/files/pamyatka_abiturient_oformlennaya_v1.pdf"
    ),
    "personal_cookie.pdf": "https://www.spbstu.ru/upload/personal_cookie.pdf",
    "personal_cookie_en.pdf": "https://english.spbstu.ru/upload/personal_cookie_en.pdf",
    "personal_data_policy.pdf": "https://www.spbstu.ru/upload/personal_data_policy.pdf",
    "personal_data_policy_eng.pdf": (
        "https://english.spbstu.ru/upload/personal_data_policy_eng.pdf"
    ),
    "registraziya.pdf": "https://www.spbstu.ru/upload/inter/registraziya.pdf",
    "residence-rules.pdf": "https://www.spbstu.ru/upload/inter/residence-rules.pdf",
    "sample-fill-notification_with_visa_01-01-2023.doc": (
        "https://www.spbstu.ru/upload/inter/rules_stay/"
        "sample-fill-notification_with_visa_01-01-2023.doc"
    ),
    "sample-fill-notification_without_visa_01-01-2023.docm": (
        "https://www.spbstu.ru/upload/inter/rules_stay/"
        "sample-fill-notification_without_visa_01-01-2023.docm"
    ),
    "sample-visa-application-form.docx": (
        "https://www.spbstu.ru/upload/inter/rules_stay/sample-visa-application-form.docx"
    ),
    "tор.pdf": "https://www.spbstu.ru/upload/inter/tор.pdf",
    "visa-application-form.docx": (
        "https://www.spbstu.ru/upload/inter/rules_stay/visa-application-form.docx"
    ),
    "инструкция по заполнению личного кабинета абитуриента для иностранных "
    "граждан (контрактная основа).pdf": (
        "https://enroll.spbstu.ru/documents/%D0%98%D0%BD%D1%81%D1%82%D1%80%D1%83"
        "%D0%BA%D1%86%D0%B8%D1%8F%20%D0%BF%D0%BE%20%D0%B7%D0%B0%D0%BF%D0%BE"
        "%D0%BB%D0%BD%D0%B5%D0%BD%D0%B8%D1%8E%20%D0%9B%D0%B8%D1%87%D0%BD%D0%BE"
        "%D0%B3%D0%BE%20%D0%BA%D0%B0%D0%B1%D0%B8%D0%BD%D0%B5%D1%82%D0%B0%20"
        "%D0%B0%D0%B1%D0%B8%D1%82%D1%83%D1%80%D0%B8%D0%B5%D0%BD%D1%82%D0%B0%20"
        "%D0%B4%D0%BB%D1%8F%20%D0%B8%D0%BD%D0%BE%D1%81%D1%82%D1%80%D0%B0%D0%BD"
        "%D0%BD%D1%8B%D1%85%20%D0%B3%D1%80%D0%B0%D0%B6%D0%B4%D0%B0%D0%BD%20"
        "(%D0%BA%D0%BE%D0%BD%D1%82%D1%80%D0%B0%D0%BA%D1%82%D0%BD%D0%B0%D1%8F%20"
        "%D0%BE%D1%81%D0%BD%D0%BE%D0%B2%D0%B0).pdf"
    ),
}

_VERIFIED_LOWER: dict[str, str] = {
    key.casefold(): value for key, value in _VERIFIED_DOCUMENT_URLS.items()
}


def _basename(value: str | None) -> str:
    """Имя файла из локального пути или URL, без учёта регистра."""
    if not value:
        return ""
    text = unquote(str(value)).replace("\\", "/")
    text = text.split("?", 1)[0].split("#", 1)[0]
    return text.rsplit("/", 1)[-1].strip().casefold()


def is_public_url(value: str | None) -> bool:
    """True для абсолютного http(s)-адреса."""
    if not value:
        return False
    parsed = urlparse(str(value).strip())
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def resolve_source_url(value: str | None) -> str | None:
    """Возвращает публичный URL источника или ``None``, если он неизвестен.

    Уже публичные адреса возвращаются без изменений. Локальные пути
    сопоставляются по имени файла с проверенным списком; выдумывать адрес
    для неизвестного документа нельзя, поэтому вместо него будет ``None``.
    """
    if not value:
        return None
    text = str(value).strip()
    match = _FILE_REF.search(text)
    if match:
        text = match.group("name").strip()
    if text.lower().startswith("file://"):
        text = unquote(urlparse(text).path)
    if is_public_url(text):
        return text
    name = _basename(text)
    if not name:
        return None
    return _VERIFIED_LOWER.get(name)
