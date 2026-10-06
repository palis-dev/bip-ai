import pytest

from brain.config import Settings
from brain.llm.embedder import HashEmbedder
from brain.memory.store import MemoryStore


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        db_path=tmp_path / "mem.db",
        router_model_path=tmp_path / "router.joblib",
        embed_dimensions=256,
        openai_api_key=None,
        consolidate_every_n_turns=0,
        consolidate_async=False,  # nos testes o "sono" é síncrono (determinístico)
        selfcode_auto_from_errors=False,  # o vigia de erros só nos testes do selfcode
        local_tune=False,  # os testes nunca falam com o Ollama de verdade
        _env_file=None,
    )


@pytest.fixture
def embedder() -> HashEmbedder:
    return HashEmbedder(256)


@pytest.fixture
def store(settings) -> MemoryStore:
    s = MemoryStore(settings.db_path)
    yield s
    s.close()
