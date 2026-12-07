"""Очистка текста от артефактов вёрстки и мусора."""
from __future__ import annotations

import re
import unicodedata

# Лишние непечатные/управляющие символы (кроме табуляции и перевода строки)
_ILLEGAL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
# Артефакты переноса страниц / разрывов строк в PDF
_PAGE_BREAKS = re.compile(
    r"(\r?\n[ \t]*){2,}"
)
# Пробелы между словом и знаком переноса строки в PDF: "сло-\nво" -> "слово"
_HYPHEN_BREAK = re.compile(r"(?<=[а-яёa-z])-[ \t]*\r?\n[ \t]*(?=[а-яёa-z])", re.IGNORECASE)
# Год номера страниц в PDF
_PAGE_NUMBERS = re.compile(r"^\s*\d+\s*$", re.MULTILINE)
# Несколько пробелов подряд
_MULTI_SPACES = re.compile(r"[ \t]{2,}")
# Параграфы, состоящие только из пунктуации/цифр/букв "lorem" — не трогаем, только мусорные
_JUNK_PARAGRAPHS = re.compile(r"^\s*[-–—_.·•*#|]+\s*$", re.MULTILINE)


def normalize_unicode(text: str) -> str:
    """Нормализовать юникод (лигатуры, составные символы)."""
    text = unicodedata.normalize("NFKC", text)
    return text.replace("\u00ad", "")  # soft hyphen


def clean_text(text: str) -> str:
    """Всесторонняя очистка текста, извлечённого из PDF/HTML."""
    text = normalize_unicode(text)
    text = _ILLEGAL_CHARS.sub("", text)
    # Склейка переноса слова через дефис на разрыве строки
    text = _HYPHEN_BREAK.sub("", text)
    text = normalize_caps(text)
    # Разрывы строк -> пробелы, но сохраняем границы параграфов как \n\n
    text = _PAGE_BREAKS.sub("\n\n", text)
    text = text.replace("\r", " ")
    text = _PAGE_NUMBERS.sub("", text)
    text = _MULTI_SPACES.sub(" ", text)
    # Убрать строки-разделители (лишние ---, ==== и т.д.)
    text = _JUNK_PARAGRAPHS.sub("", text)
    return text.strip()


_ACRONYMS = {
    "СПБПУ", "РФ", "ЕАЭС", "ИТ", "ИИ", "ПВО", "ОРИС", "ЕГЭ", "ВИ", "МФЦ",
    "ВНЖ", "РВП", "СНГ", "ЕС", "США", "ВО", "СПО", "УГСН", "ФГОС", "ООП",
}


def _sentence_case_line(line: str) -> str:
    letters = [ch for ch in line if ch.isalpha()]
    if not letters:
        return line
    upper_ratio = sum(1 for ch in letters if ch.isupper()) / len(letters)
    if upper_ratio < 0.8 or len(letters) < 12:
        return line
    words = []
    for word in line.split():
        stripped = word.strip("«»\"'()[]:;,.")
        if stripped.upper() in _ACRONYMS:
            words.append(word.upper())
        else:
            words.append(word.lower())
    result = " ".join(words)
    return result[:1].upper() + result[1:]


def normalize_caps(text: str) -> str:
    """Приводит строки в CAPS LOCK к нормальному регистру, сохраняя аббревиатуры."""
    lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if len(stripped) >= 3:
            lines.append(_sentence_case_line(line))
        else:
            lines.append(line)
    return "\n".join(lines)


def clean_title(title: str) -> str:
    cleaned = normalize_caps(_MULTI_SPACES.sub(" ", title.replace("\n", " ")).strip())
    return cleaned.strip()