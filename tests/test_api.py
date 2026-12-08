"""Тесты FastAPI: чат, health, загрузка PDF (генератор замокан)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from src.api.app import Runtime, create_app
from src.common.config import Settings
from src.llm.generator import RAGGenerator
from src.vector_store.store import SearchResult


class FakeGenerator(RAGGenerator):
    def answer(self, question: str):
        from src.llm.generator import RAGAnswer

        return RAGAnswer(
            question=question,
            answer="Сроки приема: с 20 июня по 25 июля. [1]",
            sources=[
                SearchResult(
                    id=1,
                    url="https://univer.ru/admission/2026",
                    title="Правила приема",
                    chunk_text="Прием документов до 25 июля.",
                    distance=0.2,
                )
            ],
            no_context=False,
        )

    def __init__(self, *args, **kwargs):  # type: ignore[no-untyped-def]
        pass


class FakeRuntime(Runtime):
    def __init__(self) -> None:
        self.generator = FakeGenerator()
        self.embedder = None
        self.settings = Settings()
        self.store = SimpleNamespace(count=lambda: 7)


class LocalPathGenerator(FakeGenerator):
    def answer(self, question: str):
        from src.llm.generator import RAGAnswer

        return RAGAnswer(
            question=question,
            answer="Заявление на визу заполняется в личном кабинете. [1]",
            sources=[
                SearchResult(
                    id=1,
                    url=(
                        r"C:\Users\Admin\Documents\Default Project\md_export"
                        r"\downloads\visa-application-form.docx"
                    ),
                    title="visa-application-form",
                    chunk_text="Заявление на визу.",
                    distance=0.1,
                ),
                SearchResult(
                    id=2,
                    url=r"C:\Users\Admin\Documents\Default Project\md_export"
                    r"\downloads\unknown-document.pdf",
                    title=None,
                    chunk_text="Неизвестный документ.",
                    distance=0.2,
                ),
            ],
            no_context=False,
        )


@pytest.fixture
def client() -> TestClient:
    with TestClient(create_app(runtime_factory=lambda: FakeRuntime())) as c:
        yield c


def test_index_and_static_served(client: TestClient):
    resp = client.get("/")
    assert resp.status_code == 200
    assert "Ассистент СПбПУ" in resp.text
    assert "/static/app.js" in resp.text

    resp = client.get("/static/app.js")
    assert resp.status_code == 200
    assert "fetch('/chat'" in resp.text


def test_health(client: TestClient):
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["chunks_in_db"] == 7


def test_chat_returns_answer_and_sources(client: TestClient):
    resp = client.post("/chat", json={"question": "Когда подавать документы?"})
    assert resp.status_code == 200
    data = resp.json()
    assert "25 июля" in data["answer"]
    assert len(data["sources"]) == 1
    assert data["sources"][0]["url"] == "https://univer.ru/admission/2026"
    assert data["no_context"] is False
    assert data["route"] == "rag"


def test_chat_resolves_local_source_urls_and_hides_paths() -> None:
    runtime = FakeRuntime()
    runtime.generator = LocalPathGenerator()
    with TestClient(create_app(runtime_factory=lambda: runtime)) as c:
        resp = c.post("/chat", json={"question": "Как заполнить заявление на визу?"})

    assert resp.status_code == 200
    data = resp.json()
    first, second = data["sources"]
    assert first["url"] == (
        "https://www.spbstu.ru/upload/inter/rules_stay/visa-application-form.docx"
    )
    assert first["title"] == "Форма заявления на визу"
    assert second["url"] == ""
    assert second["title"] == "unknown-document"
    assert "md_export" not in resp.text
    assert "C:" not in resp.text


def test_chat_empty_question_rejected(client: TestClient):
    resp = client.post("/chat", json={"question": ""})
    assert resp.status_code == 422


def test_ingest_rejects_non_pdf(client: TestClient):
    resp = client.post("/ingest", files={"file": ("foo.txt", b"hello", "text/plain")})
    assert resp.status_code == 415