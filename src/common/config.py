from functools import lru_cache
from urllib.parse import quote

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    # Postgres
    postgres_user: str = "raguser"
    postgres_password: str = "ragpassword"
    postgres_db: str = "university_rag_e5"
    postgres_host: str = "localhost"
    postgres_port: int = 5432

    # Embeddings
    embedding_model: str = "intfloat/multilingual-e5-large"
    embedding_dim: int = 1024

    # Chunking
    chunk_size: int = 500
    chunk_overlap: int = 80

    # SQL-база образовательных программ (read-only доступ)
    sql_db_name: str = "QA_SPBPU"
    sql_user: str = "postgres"
    sql_password: str = ""
    sql_host: str = ""
    sql_port: int = 0
    sql_max_rows: int = 50
    sql_timeout_ms: int = 10000

    # LLM
    llm_api_base: str = "https://api.openai.com/v1"
    llm_api_key: str = ""
    llm_model: str = "gpt-4o-mini"
    llm_temperature: float = 0.2
    llm_max_tokens: int = 700

    # GigaChat (используется, если gigachat_basic_auth не пуст)
    gigachat_basic_auth: str = ""
    gigachat_scope: str = "GIGACHAT_API_PERS"
    gigachat_oauth_url: str = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
    gigachat_api_base: str = "https://api.giga.chat/v1"
    gigachat_verify_tls: bool = True
    # Путь к PEM-бандлу с российскими корневыми сертификатами (НУЦ Минцифры).
    # Если пусто — используется системное хранилище certifi + стандартная проверка.
    gigachat_ca_bundle: str = ""

    # Retrieval
    top_k: int = 5
    retrieval_candidates: int = 60
    hybrid_alpha: float = 0.8
    max_chunks_per_doc: int = 1
    neighbor_radius: int = 1
    rerank_model: str = ""
    rerank_candidates: int = 10

    # App
    app_host: str = "0.0.0.0"
    app_port: int = 8002
    api_url: str = "http://127.0.0.1:8002"

    @property
    def database_url(self) -> str:
        return (
            f"postgresql+psycopg2://{_credential(self.postgres_user)}:"
            f"{_credential(self.postgres_password)}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def vector_database_url(self) -> str:
        return (
            f"postgresql://{_credential(self.postgres_user)}:"
            f"{_credential(self.postgres_password)}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def sql_database_url(self) -> str:
        host = self.sql_host or self.postgres_host
        port = self.sql_port or self.postgres_port
        return (
            f"postgresql+psycopg2://{_credential(self.sql_user)}:"
            f"{_credential(self.sql_password)}"
            f"@{host}:{port}/{self.sql_db_name}"
        )


def _credential(value: str) -> str:
    """Экранировать логин/пароль для URL (символы @, :, / и т.п.)."""
    return quote(value, safe="")


@lru_cache
def get_settings() -> Settings:
    return Settings()