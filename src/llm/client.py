"""Клиент LLM через OpenAI-совместимый API (OpenAI, GigaChat, YandexGPT и др.)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..common.config import Settings


@dataclass(frozen=True)
class LLMConfig:
    api_base: str
    api_key: str
    model: str
    temperature: float = 0.2
    max_tokens: int = 700

    @classmethod
    def from_settings(cls, settings: Settings) -> LLMConfig:
        return cls(
            api_base=settings.llm_api_base,
            api_key=settings.llm_api_key,
            model=settings.llm_model,
            temperature=settings.llm_temperature,
            max_tokens=settings.llm_max_tokens,
        )


class LLMClientError(RuntimeError):
    pass


class LLMClient:
    """Тонкий клиент: список messages -> текст ответа.

    Работает с любым сервером, реализующим OpenAI /v1/chat/completions.
    """

    def __init__(self, config: LLMConfig) -> None:
        self.config = config

    def _openai(self) -> Any:
        if not self.config.api_key:
            raise LLMClientError(
                "LLM_API_KEY не задан. Укажите его в .env (см. LLM_API_KEY=...)."
            )
        try:
            from openai import OpenAI
        except ImportError as exc:  # pragma: no cover
            raise LLMClientError("Установите пакет openai: pip install openai") from exc
        return OpenAI(base_url=self.config.api_base, api_key=self.config.api_key)

    def complete(self, messages: list[dict[str, str]]) -> str:
        client = self._openai()
        try:
            response = client.chat.completions.create(
                model=self.config.model,
                messages=messages,
                temperature=self.config.temperature,
                max_tokens=self.config.max_tokens,
            )
        except Exception as exc:
            raise LLMClientError(f"LLM request failed: {exc}") from exc
        return response.choices[0].message.content or ""