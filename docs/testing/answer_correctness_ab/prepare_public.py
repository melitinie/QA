"""Build the local public-only input for the paired benchmark."""
from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path
from urllib.parse import unquote, urlsplit

import numpy as np
from rank_bm25 import BM25Okapi
from sqlalchemy import select

from src.common.config import get_settings
from src.etl.cleaner import clean_text
from src.retrieval.hybrid_retriever import HybridRetriever
from src.retrieval.textnorm import tokenize
from src.vector_store.embedder import Embedder
from src.vector_store.models import Chunk
from src.vector_store.store import SearchResult, VectorStore

OUT = Path(__file__).resolve().parent
TESTING = OUT.parent
ROOT = TESTING.parent.parent


def compact(text):
    return " ".join(clean_text(text).split())


def official_key(url):
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    if parsed.scheme != "https" or not (host == "spbstu.ru" or host.endswith(".spbstu.ru")):
        return None
    if parsed.username or parsed.password or parsed.query:
        return None
    return (host.removeprefix("www."), unquote(parsed.path).rstrip("/").casefold())


def public_snapshot():
    records = defaultdict(list)
    for line in (ROOT / "spbstu_rag.jsonl").read_text(encoding="utf-8-sig").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        key = official_key(row["url"])
        if key and row.get("content_type") in {"text/html", "application/pdf"}:
            records[key].append((row["url"], row["title"], compact(row["raw_text"]).casefold()))
    return records


def verified_text(chunk_text, copies):
    # The optional first line is an index enrichment title. The transmitted title
    # will come from the public crawler record, independently of the local chunk.
    variants = [compact(chunk_text)]
    if "\n" in chunk_text:
        variants.append(compact(chunk_text.split("\n", 1)[1]))
    for url, title, raw in copies:
        for body in variants:
            if len(body) >= 40 and body.casefold() in raw:
                return url, title, body
    return None


def main():
    source_records = public_snapshot()
    settings = get_settings()
    assert settings.postgres_host in {"localhost", "127.0.0.1"}
    assert settings.postgres_db.endswith("_e5") and not settings.rerank_model
    embedder = Embedder(settings.embedding_model)
    store = VectorStore(settings, embedder)
    retriever = HybridRetriever(store, embedder, settings)
    base = []
    vectors = []
    with store.session() as session:
        rows = session.execute(select(
            Chunk.id, Chunk.url, Chunk.chunk_text, Chunk.chunk_index, Chunk.embedding
        ).order_by(Chunk.id))
        for row in rows:
            key = official_key(row.url)
            if not key or key not in source_records or row.embedding is None:
                continue
            verified = verified_text(row.chunk_text, source_records[key])
            if not verified:
                continue
            url, title, body = verified
            # Only original public content is kept. File paths and metadata
            # attached to the live vector or relational database stay local.
            base.append(SearchResult(row.id, url, title or "", body, 0.0))
            vectors.append(row.embedding)
            retriever._meta[row.id] = (url, row.chunk_index)
            retriever._text_by_pos[(url, row.chunk_index)] = body
    assert len(base) >= 100, f"Insufficient public corpus: {len(base)}"
    matrix = np.asarray(vectors, dtype=np.float32)
    matrix /= np.maximum(np.linalg.norm(matrix, axis=1, keepdims=True), 1e-12)
    bm25 = BM25Okapi([tokenize(item.chunk_text) for item in base])
    questions = json.loads((TESTING / "questions_100.json").read_text(encoding="utf-8-sig"))
    assert len(questions) == 100
    ids = {int(item["id"]) for item in questions}
    assert ids == set(range(1, 101))
    gold = {item["id"]: item["relevant_titles"] for item in json.loads(
        (TESTING / "retrieval_gold.json").read_text(encoding="utf-8-sig"))}
    print("Verified original public corpus:", len(base), "chunks",
          len({row.url for row in base}), "URLs", flush=True)
    records = []
    for item in questions:
        query = item["question"]
        vector = np.asarray(embedder.encode_query(query), dtype=np.float32)
        lexical_idx = np.argsort(-bm25.get_scores(tokenize(query)), kind="stable")[:retriever.candidates]
        dense_idx = np.argsort(-(matrix @ vector), kind="stable")[:retriever.candidates]
        lexical = [base[i] for i in lexical_idx]
        dense = [base[i] for i in dense_idx]
        fused = retriever._rrf(dense, lexical)
        baseline = retriever._expand_neighbors(retriever._diversify(lexical, 7))
        combined = retriever._expand_neighbors(retriever._diversify(fused, 7))

        def payload(row):
            return {"id": row.id, "title": row.title, "url": row.url, "text": row.chunk_text[:5000]}

        evidence = {}
        for pair in zip(baseline, combined):
            for row in pair:
                evidence.setdefault(row.id, payload(row))
        for row in lexical:
            if any(title.casefold() in row.title.casefold() for title in gold.get(item["id"], [])):
                evidence.setdefault(row.id, payload(row))
            if len(evidence) >= 14:
                break
        k = settings.top_k
        records.append({
            **item,
            "bm25": [payload(row) for row in baseline[:k]],
            "e5_bm25": [payload(row) for row in combined[:k]],
            "evidence": [{**row, "text": row["text"][:1500]} for row in list(evidence.values())[:14]],
        })
        if len(records) % 20 == 0:
            print("Prepared", len(records), "/", len(questions), flush=True)
    path = OUT / "public_payload.jsonl"
    content = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in records)
    path.write_text(content, encoding="utf-8")
    manifest = {
        "questions": len(records),
        "sources": "spbstu_rag.jsonl: official HTTPS only; exact normalized text match",
        "public_chunks": len(base),
        "public_urls": len({row.url for row in base}),
        "top_k": settings.top_k,
        "hybrid_alpha": settings.hybrid_alpha,
        "embedding_model": settings.embedding_model,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }
    (OUT / "public_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
