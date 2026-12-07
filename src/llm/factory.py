"""Фабрика LLM-клиентов: GigaChat (OAuth) или универсальный OpenAI-совместимый."""
from __future__ import annotations

from typing import Protocol

from ..common.config import Settings
from .client import LLMClient, LLMConfig
from .gigachat import GigaChatClient


class CompletionClient(Protocol):
    def complete(self, messages: list[dict[str, str]]) -> str: ...


def build_llm_client(settings: Settings) -> CompletionClient:
    if settings.gigachat_basic_auth:
        return GigaChatClient(settings)
    return LLMClient(LLMConfig.from_settings(settings))