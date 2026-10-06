"""Ajuste do Ollama (contexto fixo, modelo preso na memória) contra um servidor de mentira."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from brain.config import Settings
from brain.llm import ollama_tune as ot


class FakeOllama:
    """Servidor mínimo com /api/tags, /api/create, /api/generate e /api/embed; guarda o que recebeu."""

    def __init__(self, models: dict[str, int]):
        self.models = dict(models)
        self.calls: list[tuple[str, dict]] = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # silencioso
                pass

            def _send(self, obj):
                body = json.dumps(obj).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/api/tags":
                    self._send({"models": [{"name": n, "size": s} for n, s in outer.models.items()]})
                else:
                    self._send({"models": []})

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                outer.calls.append((self.path, body))
                if self.path == "/api/create":
                    outer.models[body["model"] + ":latest"] = 1
                self._send({"status": "success"})

        self.server = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def paths(self):
        return [p for p, _ in self.calls]


@pytest.fixture(autouse=True)
def _limpa_cache():
    ot._resolved.clear()
    ot._pinned.clear()
    yield
    ot._resolved.clear()
    ot._pinned.clear()


@pytest.fixture
def ollama():
    srv = FakeOllama({"qwen3.5:9b": 6_600_000_000, "embeddinggemma:latest": 300_000_000})
    yield srv
    srv.close()


def _settings(url: str, **kw) -> Settings:
    base = dict(local_base_url=url + "/v1", local_model="qwen3.5:9b", local_num_ctx=8192, local_keep_loaded=False, _env_file=None)
    base.update(kw)
    return Settings(**base)


def test_native_base_tira_o_v1():
    assert ot.native_base("http://localhost:11434/v1") == "http://localhost:11434"
    assert ot.native_base("http://localhost:11434/v1/") == "http://localhost:11434"
    assert ot.native_base("http://localhost:11434") == "http://localhost:11434"


def test_tuned_name_e_estavel_e_valido():
    assert ot.tuned_name("qwen3.5:9b", 8192) == "bip-qwen3.5-9b-c8192"
    assert ot.tuned_name("Qwen3.5:9B-nvfp4", 4096) == "bip-qwen3.5-9b-nvfp4-c4096"


def test_cria_o_modelo_derivado_com_o_contexto(ollama):
    nome = ot.prepare(_settings(ollama.url))
    assert nome == "bip-qwen3.5-9b-c8192"
    criar = [b for p, b in ollama.calls if p == "/api/create"]
    assert len(criar) == 1
    assert criar[0]["from"] == "qwen3.5:9b" and criar[0]["parameters"] == {"num_ctx": 8192}


def test_nao_recria_quando_ja_existe(ollama):
    ollama.models["bip-qwen3.5-9b-c8192:latest"] = 1
    assert ot.prepare(_settings(ollama.url)) == "bip-qwen3.5-9b-c8192"
    assert "/api/create" not in ollama.paths()


def test_segunda_chamada_usa_o_cache(ollama):
    s = _settings(ollama.url)
    ot.prepare(s)
    n = len(ollama.calls)
    assert ot.prepare(s) == "bip-qwen3.5-9b-c8192"
    assert len(ollama.calls) == n  # nem tags, nem create


def test_modelo_ausente_mantem_o_nome_original(ollama):
    assert ot.prepare(_settings(ollama.url, local_model="qwen3.5:27b")) == "qwen3.5:27b"
    assert "/api/create" not in ollama.paths()


def test_servidor_fora_do_ar_nao_levanta_e_nao_guarda_cache():
    s = _settings("http://127.0.0.1:9")  # porta fechada
    assert ot.prepare(s) == "qwen3.5:9b"
    assert not ot._resolved  # quando o servidor voltar, tenta de novo


def test_desligado_ou_outro_backend_nao_toca_na_rede(ollama):
    assert ot.prepare(_settings(ollama.url, local_tune=False)) == "qwen3.5:9b"
    assert ot.prepare(_settings(ollama.url, local_backend="llama_server")) == "qwen3.5:9b"
    assert ot.prepare(_settings(ollama.url, local_num_ctx=None)) == "qwen3.5:9b"
    assert "/api/create" not in ollama.paths()


def test_keep_loaded_prende_cerebro_e_embedder(ollama):
    ot.keep_loaded(ollama.url, "bip-qwen3.5-9b-c8192", "embeddinggemma")
    gen = [b for p, b in ollama.calls if p == "/api/generate"][0]
    emb = [b for p, b in ollama.calls if p == "/api/embed"][0]
    assert gen["keep_alive"] == -1 and gen["prompt"] == "" and gen["model"] == "bip-qwen3.5-9b-c8192"
    assert emb["keep_alive"] == -1 and emb["model"] == "embeddinggemma"
    ot.keep_loaded(ollama.url, "bip-qwen3.5-9b-c8192", "embeddinggemma")  # já preso: não repete
    assert ollama.paths().count("/api/generate") == 1


def test_build_local_client_usa_o_modelo_derivado(ollama):
    from brain.llm.client import build_local_client

    assert build_local_client(_settings(ollama.url)).model == "bip-qwen3.5-9b-c8192"
    assert build_local_client(_settings(ollama.url, local_tune=False)).model == "qwen3.5:9b"
