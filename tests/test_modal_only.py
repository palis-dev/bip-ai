"""Nenhum modelo no computador: o cérebro "local" num servidor vLLM do dono, a conversa que cai para a nuvem quando ele não
responde, os embeddings pela OpenAI e a reindexação da memória. Tudo com clientes falsos (nada fala com Modal nem OpenAI)."""

import numpy as np
import pytest

from brain.cli import build_fake_agent
from brain.config import Settings
from brain.core.scheduler import BrainLoop
from brain.llm.client import FakeChatClient, build_local_client
from brain.llm.embedder import HashEmbedder, build_embedder
from brain.memory.models import Fact
from brain.memory.reindex import backup, embed_mismatch, reindex, stored_embedder
from brain.memory.store import MemoryStore


class Down(Exception):
    status_code = 503


@pytest.fixture
def agent(settings):
    a = build_fake_agent(settings, "modal")
    yield a
    a.tools.reminders.stop()
    a.tools.close()
    a.store.close()


# =============================================================================== o cérebro local num servidor do dono
def test_local_brain_can_live_on_a_vllm_server(settings):
    settings.local_backend = "vllm"
    settings.local_base_url, settings.local_api_key, settings.local_model = "https://casa--bip-mini-server.modal.direct/v1", "wk-x.ws-y", "qwen3.5-4b"
    client = build_local_client(settings)  # não toca o Ollama (nem tenta "preparar" o modelo)
    assert client.flavor == "vllm" and client.model == "qwen3.5-4b" and client.client.max_retries == 0
    assert client.client.timeout.connect == 5.0  # servidor fora do ar: a reserva entra em segundos
    kwargs, extra = client._thinking_params(False)  # noqa: SLF001
    assert extra["chat_template_kwargs"] == {"enable_thinking": False}  # o Qwen pensa por padrão: o Bip desliga por pedido
    assert Settings(local_backend="vllm", _env_file=None).local_backend == "vllm" and settings.local_concurrency == 1


def test_model_lane_capacity_follows_the_setting(agent):
    agent.s.local_concurrency = 4
    loop = agent.attach_loop(BrainLoop(autostart=False))
    assert loop.model_gate.capacity == 4  # o vLLM atende em paralelo: a visão contínua não segura a conversa


def test_conversation_falls_back_to_the_cloud_when_the_local_brain_is_down(agent):
    agent.local.responder = lambda m, t, j: (_ for _ in ()).throw(Down("servidor do Modal fora do ar"))
    agent.cloud = FakeChatClient(responder=lambda m, t, j: "[feliz] respondi pela nuvem", name="nuvem")
    agent.store.add_fact(Fact(id=None, text="A senha do cofre é 4321", layer="owner", sensitivity="privada"), HashEmbedder(256).embed(["x"])[0])
    reply = agent.respond("me conta uma curiosidade sobre polvos")
    assert reply.text == "respondi pela nuvem" and reply.route == "cloud" and reply.escalated
    assert "cérebro local não respondeu → nuvem" in reply.decision.reasons
    sent = str(agent.cloud.calls[-1]["messages"])
    assert "4321" not in sent  # foi o contexto reduzido de sempre, nunca o prompt local com a memória inteira
    agent.cloud = None
    with pytest.raises(Down):  # sem nuvem para onde cair, o erro sobe como antes
        agent.respond("e sobre lulas?")


def test_only_local_profile_never_falls_back_to_the_cloud(agent):
    agent.local.responder = lambda m, t, j: (_ for _ in ()).throw(Down("fora"))
    agent.cloud = FakeChatClient(name="nuvem")
    agent.set_profile({"intelligence": 5}) if hasattr(agent, "set_profile") else setattr(agent.profile, "intelligence", 5)
    with pytest.raises(Down):
        agent.respond("oi")
    assert agent.cloud.calls == []  # perfil "só local": nada sai, nem na queda


# =============================================================================== embeddings fora do computador
def test_embedder_can_come_from_openai(settings):
    settings.embed_backend = "openai"
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        build_embedder(settings)
    settings.openai_api_key, settings.embed_model = "sk-teste", "text-embedding-3-small"
    emb = build_embedder(settings)
    assert emb.name == "text-embedding-3-small" and emb.dimensions == 256 and (emb.query_prefix, emb.doc_prefix) == ("", "")
    assert "api.openai.com" in str(emb.client.base_url)  # não é o servidor do cérebro local


def test_conversation_survives_an_embeddings_outage(agent):
    agent.store.add_fact(Fact(id=None, text="O gato da casa se chama Mingau", layer="life"), agent.embedder.embed(["O gato da casa se chama Mingau"])[0])
    agent.embedder.embed = lambda *a, **k: (_ for _ in ()).throw(Down("openai fora do ar"))  # type: ignore[method-assign]
    result = agent.recall.recall("como se chama o gato da casa?")
    assert result.query_vec is None and any("Mingau" in f.fact.text for f in result.facts)  # a busca por palavras continua
    reply = agent.respond("como se chama o gato?")
    assert reply.text and reply.decision.source in ("heuristica", "forcado")  # sem vetor, o roteador decide pela heurística


# =============================================================================== reindexar a memória
class OtherEmbedder:
    """Um embedder "novo": mesma dimensão, vetores completamente diferentes dos do HashEmbedder."""

    name, dim = "text-embedding-3-small", 256

    def __init__(self) -> None:
        self.calls: list[tuple[int, str]] = []

    def embed(self, texts, *, kind="document"):
        self.calls.append((len(texts), kind))
        out = np.zeros((len(texts), 256), dtype=np.float32)
        for i, t in enumerate(texts):
            out[i, sum(map(ord, t)) % 256] = 1.0
        return out


def filled_store(tmp_path):
    store, old = MemoryStore(tmp_path / "mem.db"), HashEmbedder(256)
    store.add_fact(Fact(id=None, text="O gato da casa se chama Mingau", layer="life"), old.embed(["O gato da casa se chama Mingau"])[0])
    store.add_fact(Fact(id=None, text="Leo gosta de café sem açúcar", layer="owner"), old.embed(["Leo gosta de café sem açúcar"])[0])
    store.add_episode("s1", "user", "qual o nome do gato?", embedding=old.embed(["qual o nome do gato?"], kind="query")[0])
    store.add_episode("s1", "robot", "É o Mingau.")
    return store, old


def test_reindex_recomputes_every_vector_and_remembers_the_embedder(tmp_path):
    store, old = filled_store(tmp_path)
    try:
        new = OtherEmbedder()
        assert stored_embedder(store) == "embeddinggemma"  # banco de antes de o nome ser guardado
        assert "reindex" in embed_mismatch(store, new) and stored_embedder(store) == "embeddinggemma"
        before = store.conn.execute("SELECT embedding FROM facts ORDER BY id").fetchall()
        assert reindex(store, new, dry_run=True, log=lambda _m: None) == {"facts": 2, "documents": 0, "episodes": 1, "chars": 78} and new.calls == []
        counts = reindex(store, new, log=lambda _m: None)
        assert (counts["facts"], counts["episodes"], counts["dim"]) == (2, 1, 256) and counts["index"]["facts"] == 2
        assert new.calls == [(2, "document"), (1, "query")]  # fatos como documento, falas como consulta — como foram gravados
        after = store.conn.execute("SELECT embedding FROM facts ORDER BY id").fetchall()
        assert all(a["embedding"] != b["embedding"] for a, b in zip(after, before))
        hits = store.search_facts_vector(new.embed(["O gato da casa se chama Mingau"])[0], top_n=1)
        assert hits and hits[0][1] > 0.99  # a busca por sentido acha no espaço NOVO
        assert stored_embedder(store) == new.name and embed_mismatch(store, new) is None and "reindex" in embed_mismatch(store, old)
    finally:
        store.close()


def test_reindex_writes_nothing_if_the_embedder_fails_midway(tmp_path):
    store, _old = filled_store(tmp_path)
    try:
        class Flaky(OtherEmbedder):
            def embed(self, texts, *, kind="document"):
                if kind == "query":
                    raise Down("rede caiu no meio")
                return super().embed(texts, kind=kind)

        before = [bytes(r["embedding"]) for r in store.conn.execute("SELECT embedding FROM facts ORDER BY id")]
        with pytest.raises(Down):
            reindex(store, Flaky(), log=lambda _m: None)
        after = [bytes(r["embedding"]) for r in store.conn.execute("SELECT embedding FROM facts ORDER BY id")]
        assert after == before and stored_embedder(store) == "embeddinggemma"  # tudo ou nada
    finally:
        store.close()


def test_backup_and_fresh_database(tmp_path):
    store, _old = filled_store(tmp_path)
    try:
        copy = backup(tmp_path / "mem.db")
        assert copy.parent.name == "backup" and copy.stat().st_size > 0
        other = MemoryStore(copy)
        assert other.conn.execute("SELECT COUNT(*) FROM facts").fetchone()[0] == 2
        other.close()
    finally:
        store.close()
    fresh = MemoryStore(tmp_path / "novo.db")
    try:
        new = OtherEmbedder()
        assert stored_embedder(fresh) is None and embed_mismatch(fresh, new) is None and fresh.get_meta("embed_model") == new.name
    finally:
        fresh.close()


def test_mismatched_memory_turns_semantic_search_off(agent):
    agent.recall.vector_ok = False  # o que o build_agent faz quando os vetores são de outro embedder
    calls: list[int] = []
    embed = agent.embedder.embed
    agent.embedder.embed = lambda *a, **k: (calls.append(1), embed(*a, **k))[1]  # type: ignore[method-assign]
    result = agent.recall.recall("qual o nome do gato?")
    assert result.query_vec is None and calls == []  # nem calcula o vetor: não mistura os dois espaços


# =============================================================================== o que a revisão pediu
def test_sleep_keeps_the_episodes_when_embeddings_are_down(agent):
    import json as _json

    agent.local.responder = lambda m, t, j: _json.dumps({"fatos": [{"texto": "O gato se chama Mingau", "sobre": "casa"}]}) if j else "ok"
    agent.store.add_episode(agent.session_id, "user", "o gato se chama Mingau", embedding=None)
    agent.embedder.embed = lambda *a, **k: (_ for _ in ()).throw(Down("openai fora do ar"))  # type: ignore[method-assign]
    report = agent.consolidator.run()
    assert any("próximo sono" in e for e in report.errors)
    assert agent.store.unconsolidated_episodes(limit=10)  # nada foi marcado como consolidado: o próximo sono tenta de novo


def test_fallback_does_not_repeat_a_tool_that_already_ran(agent):
    agent.s.tools_text_cloud = False  # o pedido de ferramenta fica no cérebro local
    calls = {"n": 0}

    def local(m, t, j):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"tool_calls": [{"name": "lembrete", "arguments": {"texto": "tirar o bolo", "em_minutos": 10}}], "text": ""}
        raise Down("servidor caiu depois de agir")

    agent.local.responder = local
    agent.cloud = FakeChatClient(responder=lambda m, t, j: "[feliz] Pronto, marquei!", name="nuvem")
    reply = agent.respond("me lembra em 10 minutos de tirar o bolo")
    assert len(agent.tools.reminders.active()) == 1  # um lembrete só
    cloud = agent.cloud.calls[-1]
    assert cloud["tools"] is None and "já executou neste turno: lembrete" in str(cloud["messages"])
    assert reply.text == "Pronto, marquei!" and [t["name"] for t in reply.tools_used] == ["lembrete"]


def test_vllm_brain_keeps_the_short_connect_timeout_through_the_lane(agent, settings):
    settings.local_backend, settings.local_base_url, settings.local_timeout_s = "vllm", "https://x.modal.direct/v1", 30.0
    inner = build_local_client(settings)
    seen = {}
    inner.client = inner.client.with_options()
    orig = inner.client.with_options
    inner.client.with_options = lambda **kw: (seen.update(kw), orig(**kw))[1]  # type: ignore[method-assign]
    inner.client.chat.completions.create = lambda **kw: (_ for _ in ()).throw(Down("fora"))  # type: ignore[method-assign]
    agent.local = inner
    agent.attach_loop(BrainLoop(autostart=False))
    with pytest.raises(Exception):
        agent.local.chat([{"role": "user", "content": "oi"}])
    t = seen["timeout"]
    assert t.connect == 5.0 and t.read == 30.0 and set(agent.local.RETRIES.values()) == {0}  # sem repetir, prazo curto


def test_voice_paths_survive_an_embeddings_outage(agent):
    agent.embedder.embed = lambda *a, **k: (_ for _ in ()).throw(Down("fora"))  # type: ignore[method-assign]
    assert agent.embed_query("oi") is None
    agent.recall.vector_ok = False
    agent.embedder.embed = lambda *a, **k: pytest.fail("com os vetores desligados nem calcula")  # type: ignore[method-assign]
    assert agent.embed_query("oi") is None


def test_embedder_settings_are_checked(settings):
    settings.local_backend = "vllm"
    with pytest.raises(RuntimeError, match="ROBO_EMBED_BACKEND=openai"):
        build_embedder(settings)  # o vLLM do Modal não serve embeddings
    settings.embed_backend, settings.openai_api_key = "openai", "sk-teste"
    with pytest.raises(RuntimeError, match="text-embedding"):
        build_embedder(settings)  # o nome antigo (embeddinggemma) não existe na OpenAI
    settings.embed_model = "text-embedding-3-small"
    emb = build_embedder(settings)
    assert emb.client.max_retries == 0 and emb.client.timeout == 6.0
