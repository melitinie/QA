"""Клиент GigaChat: OAuth-получение токена с автообновлением + chat.completions.

Учётные данные: base64(client_id:client_secret) — «ключи» из личного кабинета
developers.sber.ru (у физлиц файл ключей, у юрлиц client_id/secret).
"""
from __future__ import annotations

import random
import threading
import time
import uuid
from typing import Any

import httpx

from ..common.config import Settings


class GigaChatClientError(RuntimeError):
    pass


_RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}


def _sleep_with_jitter(attempt: int) -> None:
    delay = min(12.0, 1.5 * (2**attempt)) + random.uniform(0.0, 0.75)
    time.sleep(delay)


class GigaChatClient:
    def __init__(self, settings: Settings) -> None:
        self.basic_auth = settings.gigachat_basic_auth
        self.scope = settings.gigachat_scope
        self.oauth_url = settings.gigachat_oauth_url
        self.api_base = settings.gigachat_api_base
        self.model = settings.llm_model
        self.temperature = settings.llm_temperature
        self.max_tokens = settings.llm_max_tokens
        self._verify: bool | str = settings.gigachat_verify_tls
        if settings.gigachat_ca_bundle:
            self._verify = settings.gigachat_ca_bundle
        self._lock = threading.Lock()
        self._token: str | None = None
        self._expires_at: float = 0.0

    # ---- токен -----------------------------------------------------------

    def _fetch_token(self) -> tuple[str, float]:
        if not self.basic_auth:
            raise GigaChatClientError(
                "GIGACHAT_BASIC_AUTH не задан. Укажите base64(client_id:client_secret)"
                " в .env (см. раздел GigaChat)."
            )
        headers = {
            "Authorization": f"Basic {self.basic_auth}",
            "RqUID": str(uuid.uuid4()),
            "Content-Type": "application/x-www-form-urlencoded",
        }
        try:
            response = httpx.post(
                self.oauth_url,
                headers=headers,
                data={"scope": self.scope},
                verify=self._verify,
                timeout=30.0,
            )
        except httpx.HTTPError as exc:
            raise GigaChatClientError(
                f"Ошибка сети при получении токена GigaChat: {exc}. "
                "Если ошибка про TLS/сертификаты — установите сертификаты НУЦ Минцифры "
                "(https://developers.sber.ru/docs/ru/gigachat/certificates)."
            ) from exc

        if response.status_code != 200:
            raise GigaChatClientError(
                f"OAuth GigaChat вернул {response.status_code}: {response.text[:300]}"
            )
        data = response.json()
        token = data.get("access_token")
        if not token:
            raise GigaChatClientError(f"В ответе OAuth нет access_token: {data}")
        expires_at = float(data.get("expires_at", 0) or time.time() + 1800)
        # 5 минут запаса
        return token, expires_at - 300

    def _get_token(self) -> str:
        with self._lock:
            if not self._token or time.time() >= self._expires_at:
                self._token, self._expires_at = self._fetch_token()
            return self._token

    # ---- чат --------------------------------------------------------------

    def complete(self, messages: list[dict[str, str]]) -> str:
        max_attempts = 4
        for attempt in range(max_attempts):
            token = self._get_token()
            headers = {
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            }
            payload: dict[str, Any] = {
                "model": self.model,
                "messages": messages,
                "temperature": self.temperature,
                "max_tokens": self.max_tokens,
            }
            try:
                response = httpx.post(
                    f"{self.api_base}/chat/completions",
                    headers=headers,
                    json=payload,
                    verify=self._verify,
                    timeout=120.0,
                )
            except httpx.HTTPError as exc:
                if attempt < max_attempts - 1:
                    _sleep_with_jitter(attempt)
                    continue
                raise GigaChatClientError(f"Сетевая ошибка GigaChat: {exc}") from exc

            if response.status_code == 401:
                # токен протух до истечения — сброс и повторная попытка
                with self._lock:
                    self._token = None
                if attempt < max_attempts - 1:
                    continue
                raise GigaChatClientError(
                    f"GigaChat вернул {response.status_code}: {response.text[:300]}"
                )

            if response.status_code in _RETRYABLE_STATUS and attempt < max_attempts - 1:
                _sleep_with_jitter(attempt)
                continue

            if response.status_code != 200:
                raise GigaChatClientError(
                    f"GigaChat вернул {response.status_code}: {response.text[:300]}"
                )
            data = response.json()
            try:
                return data["choices"][0]["message"]["content"]
            except (KeyError, IndexError) as exc:
                raise GigaChatClientError(f"Неожиданный ответ GigaChat: {data}") from exc
        raise GigaChatClientError("GigaChat: исчерпаны попытки запроса")