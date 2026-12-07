"""Интеллектуальная нарезка текста на логические чанки с перекрытием."""
from __future__ import annotations

import re
from dataclasses import dataclass

from .cleaner import clean_text, clean_title
from .parsers import RawDocument


class Tokenizer:
    """Счётчик токенов: по умолчанию эвристика (~танё-байтовый счётчик).

    Можно подменить настоящим токенизатором модели эмбеддингов,
    зарегистрировав экземпляр в ChunkingConfig.tokenizer.
    """

    def count(self, text: str) -> int:
        # Для русского/латиницы примерно 4 символа = 1 токен
        return max(1, len(text) // 4)

    def __call__(self, text: str) -> int:
        return self.count(text)


@dataclass(frozen=True)
class Chunk:
    url: str
    title: str
    chunk_index: int
    text: str

    def to_dict(self) -> dict:
        return {
            "url": self.url,
            "title": self.title,
            "chunk_index": self.chunk_index,
            "chunk_text": self.text,
        }


_SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?])\s+(?=[А-ЯA-Z0-9«\"'])")
_HEADING_BOUNDARY = re.compile(r"\n\n")
# Нумерованные пункты вида "61. ", "60.2. ", "26.1. " — жёсткие границы чанков.
# Lookahead, чтобы номер оставался в следующем блоке.
_NUMBERED_ITEM = re.compile(
    r"\s(?=\d{1,3}(?:\.\d{1,3})?\.\s+[А-ЯA-Z«\"'])"
)
_NUMBERED_START = re.compile(r"^\d{1,3}(?:\.\d{1,3})?\.")


class Chunker:
    def __init__(
        self,
        chunk_size: int = 500,
        overlap: int = 80,
        tokenizer: Tokenizer | None = None,
    ) -> None:
        if overlap >= chunk_size:
            raise ValueError("overlap must be smaller than chunk_size")
        self.chunk_size = chunk_size
        self.overlap = overlap
        self.tokenizer = tokenizer or Tokenizer()

    def _split_sentences(self, text: str) -> list[str]:
        # Сначала делим по пустым строкам (параграфам), затем по нумерованным
        # пунктам ("61. …"), затем внутри — по предложениям.
        sentences: list[str] = []
        for paragraph in _HEADING_BOUNDARY.split(text):
            for block in _NUMBERED_ITEM.split(paragraph):
                chunk = [s.strip() for s in _SENTENCE_BOUNDARY.split(block)]
                sentences.extend(s for s in chunk if s)
        return sentences

    def chunk_document(self, doc: RawDocument) -> list[Chunk]:
        text = clean_text(doc.text)
        if not text:
            return []
        title = clean_title(doc.title)
        return self._build_chunks(doc.url, title, text)

    def chunk_text(self, url: str, title: str, text: str) -> list[Chunk]:
        text = clean_text(text)
        if not text:
            return []
        return self._build_chunks(url, clean_title(title), text)

    def _build_chunks(self, url: str, title: str, text: str) -> list[Chunk]:
        sentences = self._split_sentences(text)
        if not sentences:
            return []

        # Длинное предложение разбиваем принудительно по фиксированной длине
        pieces: list[str] = []
        for sentence in sentences:
            if self.tokenizer(sentence) <= self.chunk_size:
                pieces.append(sentence)
                continue
            words = sentence.split()
            current = []
            for word in words:
                current.append(word)
                if self.tokenizer(" ".join(current)) >= self.chunk_size:
                    pieces.append(" ".join(current))
                    current = []
            if current:
                pieces.append(" ".join(current))

        # Жадное склеивание предложений в чанки с перекрытием
        chunks: list[Chunk] = []
        window: list[str] = []
        window_tokens = 0
        index = 0

        while index < len(pieces):
            piece = pieces[index]
            piece_tokens = self.tokenizer(piece)

            # Начало нового нумерованного пункта — закрываем текущий чанк,
            # хвост перекрытия между пунктами не переносим (контекст самодостаточен).
            if window and _NUMBERED_START.search(piece):
                chunks.append(self._make_chunk(url, title, len(chunks), window))
                window = []
                window_tokens = 0
                continue

            if window and window_tokens + piece_tokens > self.chunk_size:
                chunks.append(self._make_chunk(url, title, len(chunks), window))
                window = self._overlap_tail(window)
                window_tokens = sum(self.tokenizer(p) for p in window)

            # Если piece не влезает даже с хвостом перекрытия (piece больше
            # chunk_size - overlap) — добавляем его как есть: окно слегка
            # превысит chunk_size, но каждая итерация продвигает index.
            window.append(piece)
            window_tokens += piece_tokens
            index += 1

        if window:
            chunks.append(self._make_chunk(url, title, len(chunks), window))

        return chunks if chunks else []

    def _overlap_tail(self, sentences: list[str]) -> list[str]:
        """Хвост предложений, попадающий в overlap следующего чанка."""
        tail: list[str] = []
        tokens = 0
        for sentence in reversed(sentences):
            n = self.tokenizer(sentence)
            if tokens + n > self.overlap:
                break
            tail.append(sentence)
            tokens += n
        return list(reversed(tail))

    @staticmethod
    def _make_chunk(url: str, title: str, index: int, sentences: list[str]) -> Chunk:
        return Chunk(url=url, title=title, chunk_index=index, text=" ".join(sentences))


def chunk_documents(
    documents: list[RawDocument],
    chunk_size: int = 500,
    overlap: int = 80,
    tokenizer: Tokenizer | None = None,
) -> list[Chunk]:
    chunker = Chunker(chunk_size=chunk_size, overlap=overlap, tokenizer=tokenizer)
    chunks: list[Chunk] = []
    for doc in documents:
        chunks.extend(chunker.chunk_document(doc))
    return chunks