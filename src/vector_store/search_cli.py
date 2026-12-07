from src.common.config import get_settings
from src.vector_store.embedder import Embedder
from src.vector_store.store import VectorStore


def main() -> None:
    settings = get_settings()
    embedder = Embedder(settings.embedding_model)
    store = VectorStore(settings, embedder=embedder)
    store.create_schema()

    print(f"Model: {embedder.model_name}, dim: {embedder.dimension}")
    print(f"Chunks in DB: {store.count()}")

    query = input("Вопрос: ").strip()
    if query:
        results = store.search_text(query, top_k=settings.top_k)
        for r in results:
            print(f"\n[{r.distance:.4f}] {r.title} ({r.url})")
            print(r.chunk_text)


if __name__ == "__main__":
    main()