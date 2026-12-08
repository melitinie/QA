import pytest

from src.common.config import Settings


@pytest.fixture()
def settings() -> Settings:
    return Settings(postgres_db="university_rag_e5_test")