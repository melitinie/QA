"""Нормализация текста для лексического поиска."""
from __future__ import annotations

import re
from functools import lru_cache

from pymorphy3 import MorphAnalyzer

_WORD_RE = re.compile(r"[A-Za-zА-Яа-яЁё0-9]+(?:[-_./][A-Za-zА-Яа-яЁё0-9]+)*")
_RUSSIAN_RE = re.compile(r"[А-Яа-яЁё]+")

# Короткие служебные слова не несут смысла для BM25.
_STOPWORDS = {
    "а", "в", "во", "и", "из", "или", "к", "ко", "на", "не", "но", "о", "об", "от",
    "по", "с", "со", "то", "у", "же", "бы", "что", "как", "для", "до", "за", "при",
    "엡", "этот", "эта", "эти", "того", "такой", "так", "там", "здесь", "можно",
    "нужно", "есть", "ли", "я", "вы", "мы", "они", "он", "она", "оно", "вопрос",
}

_morph = MorphAnalyzer()


@lru_cache(maxsize=50_000)
def _lemma(token: str) -> str:
    if not _RUSSIAN_RE.fullmatch(token):
        return token.lower()
    return _morph.parse(token)[0].normal_form.lower()


def tokenize(text: str) -> list[str]:
    """Токенизация с лемматизацией русских слов; числа/даты/коды сохраняются."""
    tokens: list[str] = []
    for match in _WORD_RE.finditer(text or ""):
        token = match.group(0)
        low = token.lower()
        if low in _STOPWORDS or len(low) < 2:
            continue
        tokens.append(_lemma(token))
    return tokens


def enrich_chunk_text(title: str | None, chunk_text: str) -> str:
    """Добавляет заголовок документа в начало текста чанка."""
    title = (title or "").strip()
    if not title:
        return chunk_text
    return f"{title}\n{chunk_text}"
