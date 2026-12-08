"""Сборка FastAPI-приложения."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from ..common.config import Settings, get_settings
from ..etl.chunker import chunk_documents
from ..etl.parsers import load_pdf_file
from ..llm.client import LLMClientError
from ..llm.factory import build_llm_client
from ..llm.generator import RAGGenerator
from ..llm.gigachat import GigaChatClientError
from ..llm.hybrid import HybridGenerator
from ..retrieval.hybrid_retriever import HybridRetriever
from ..retrieval.source_urls import resolve_source_url
from ..retrieval.titles import display_title
from ..routing.router import QueryRouter
from ..sql_module.db import SQLDatabase
from ..sql_module.text2sql import TextToSQL
from ..vector_store.embedder import Embedder
from ..vector_store.store import SearchResult, VectorStore
from .schemas import (
    ChatRequest,
    ChatResponse,
    HealthResponse,
    IngestResponse,
    SourceInfo,
)

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def _source_info(source: SearchResult) -> SourceInfo:
    """Публичное представление источника: без локальных путей и с читаемым именем."""
    return SourceInfo(
        url=resolve_source_url(source.url) or "",
        title=display_title(source.title, source.url) or None,
        distance=round(source.distance, 4),
    )


@dataclass
class Runtime:
    generator: RAGGenerator
    store: VectorStore
    embedder: Embedder
    settings: Settings
    hybrid: HybridGenerator | None = None


def build_runtime(settings: Settings | None = None) -> Runtime:
    settings = settings or get_settings()
    embedder = Embedder(settings.embedding_model)
    store = VectorStore(settings, embedder=embedder)
    store.create_schema()
    retriever = HybridRetriever(store, embedder, settings)
    llm = build_llm_client(settings)
    generator = RAGGenerator(retriever, llm)

    sql_db = SQLDatabase(settings)
    sql_module = TextToSQL(sql_db, llm, max_rows=settings.sql_max_rows)
    router = QueryRouter(llm)
    hybrid = HybridGenerator(generator, sql_module, router, llm)

    return Runtime(
        generator=generator,
        store=store,
        embedder=embedder,
        settings=settings,
        hybrid=hybrid,
    )


_DefaultFactory = Callable[[], Runtime]


def create_app(runtime_factory: _DefaultFactory | None = None) -> FastAPI:
    app = FastAPI(title="University RAG API", version="0.1.0")

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    _state: dict[str, Runtime | None] = {"runtime": None}

    def runtime() -> Runtime:
        if _state["runtime"] is None:
            _state["runtime"] = (runtime_factory or build_runtime)()
        return _state["runtime"]

    @app.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        r = runtime()
        return HealthResponse(
            status="ok",
            chunks_in_db=r.store.count(),
            embedding_model=r.settings.embedding_model,
            llm_model=r.settings.llm_model,
        )

    @app.post("/chat", response_model=ChatResponse)
    def chat(request: ChatRequest) -> ChatResponse:
        r = runtime()
        hybrid = getattr(r, "hybrid", None)
        if hybrid is not None:
            if request.top_k and request.top_k != hybrid.rag.retriever.top_k:
                hybrid.rag.retriever.top_k = request.top_k
            try:
                result = hybrid.answer(request.question)
            except (LLMClientError, GigaChatClientError) as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc
            return ChatResponse(
                question=result.question,
                answer=result.answer,
                sources=[_source_info(s) for s in result.sources],
                no_context=result.no_context,
                route=result.route.value,
                reason=result.reason,
                sql=result.sql,
                sql_rows=result.sql_rows,
                sql_error=result.sql_error,
            )

        if request.top_k and request.top_k != r.generator.retriever.top_k:
            r.generator.retriever.top_k = request.top_k
        try:
            result = r.generator.answer(request.question)
        except (LLMClientError, GigaChatClientError) as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return ChatResponse(
            question=result.question,
            answer=result.answer,
            sources=[_source_info(s) for s in result.sources],
            no_context=result.no_context,
            route="rag",
        )

    @app.post("/ingest", response_model=IngestResponse)
    async def ingest(
        file: UploadFile = File(...), chunk_size: int = 500, overlap: int = 80  # noqa: B008
    ) -> IngestResponse:
        r = runtime()
        suffix = Path(file.filename or "doc.pdf").suffix.lower()
        if suffix != ".pdf":
            raise HTTPException(status_code=415, detail="Поддерживаются только PDF-файлы")
        content = await file.read()
        tmp_path = Path("docs/raw") / f"_upload_{file.filename or 'doc.pdf'}"
        tmp_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            tmp_path.write_bytes(content)
            doc = load_pdf_file(tmp_path)
        except Exception as exc:
            raise HTTPException(status_code=422, detail=f"Не удалось распарсить PDF: {exc}") from exc
        finally:
            tmp_path.unlink(missing_ok=True)

        chunk_dicts = [
            c.to_dict()
            for c in chunk_documents([doc], chunk_size=chunk_size, overlap=overlap)
        ]
        inserted = r.store.index_plain_chunks(chunk_dicts) if chunk_dicts else 0
        return IngestResponse(
            inserted=inserted,
            parsed=1 if doc.text.strip() else 0,
            total_in_db=r.store.count(),
        )

    return app