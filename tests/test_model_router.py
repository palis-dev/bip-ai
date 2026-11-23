"""Roteador de modelos (brain/router/models.py): qualquer decisão escolhe o nível, cai em erro, sobe quando o veredito pede —
rápido e sem deixar nada sair do notebook por engano. Tudo com clientes falsos: nenhum teste fala com modelo de verdade."""

import threading
import time

import pytest

from brain.cli import build_fake_agent
from brain.core.scheduler import BrainLoop, GatedChat, Priority
from brain.llm.client import FakeChatClient, OneShotChat, image_message
from brain.llm.remote import RemoteFirstChat
from brain.router.models import BREAKER_S, DEFAULT, POLICY, REMOTE_FRESH_S, TIERS, ModelRouter, Pick, Policy, has_image, parse_routes

IMG = [{"role": "system", "content": "sistema"}, image_message("tem uma caixa?", "QUJD")]
OUT = [{"role": "system", "content": "sistema"}, image_message("tem uma caixa? (sem nomes)", "QUJD")]


class Boom(Exception):
    status_code = 503


def fake(name, text="ok"):
    return FakeChatClient(responder=lambda m, t, j: text, name=name)


@pytest.fixture
def agent(settings):
    a = build_fake_agent(settings, "modelos")
    yield a
    if a.remote is not None:
        a.remote.stop()
    a.tools.reminders.stop()
    a.tools.close()
    a.store.close()


def full(agent, *, egress="remoto,nuvem", awake=True, routes=""):
    """Um agente com os quatro níveis: local, local maior, remoto (acordado ou não) e nuvem."""
    agent.local = fake("local", "do local")
    agent.big = fake("grande", "do grande")
    agent.cloud = fake("nuvem", "da nuvem")
    remote = fake("remoto", "do remoto")
    agent.remote = RemoteFirstChat(remote, agent.local, ping=lambda: None)
    agent.remote.state = "acordado" if awake else "frio"
    agent.remote.last_ok = time.time() if awake else 0.0  # "acordado" só vale se respondeu há pouco
    agent.s.vision_egress, agent.s.model_routes = egress, routes
    agent.models.reload()
    return remote


# =============================================================================== escolher
def test_factory_default_is_the_small_local_model_only(agent):
    m = agent.models
    assert isinstance(m, ModelRouter) and agent.big is None
    for decision in ("camera.achou", "camera.ver", "sono", "qualquer.coisa"):
        p = m.pick(decision, image=True, outside=True)
        assert p.tiers == ("local",) and p.up == (), decision  # sem modelo maior nem chave de saída: igual a sempre
    res = m.chat("camera.achou", IMG, image=True, outside=OUT, verdict=lambda r: True)
    assert res.raw["tier"] == "local" and res.raw["escalated"] is False and agent.cloud.calls == []
    assert not m.may_leave(image=True) and m.snapshot()["image_egress"] == []


def test_pick_is_fast_and_touches_nothing(agent):
    full(agent)
    m = agent.models

    def forbidden(*a, **k):
        raise AssertionError("pick não pode chamar modelo, embedder nem banco")

    agent.local.chat = agent.big.chat = agent.cloud.chat = agent.remote.remote.chat = forbidden  # type: ignore[method-assign]
    agent.embedder.embed = forbidden  # type: ignore[method-assign]
    agent.store.list_entities = forbidden  # type: ignore[method-assign]
    first = m.pick("camera.achou", image=True, outside=True)
    n = 20_000
    t0 = time.perf_counter()
    for _ in range(n):
        p = m.pick("camera.achou", image=True, outside=True)
    per_pick_us = (time.perf_counter() - t0) / n * 1e6
    assert p is first  # a mesma situação devolve o MESMO objeto (dicionário, sem recalcular)
    assert per_pick_us < 10, f"{per_pick_us:.2f} µs por escolha"
    assert m.may_leave(image=True)


def test_ladders_with_every_tier_available(agent):
    full(agent)
    m = agent.models
    assert m.pick("camera.achou", image=True, outside=True) == Pick("camera.achou", ("local",), ("remoto", "nuvem", "local_grande"), "")
    assert m.pick("camera.ver", image=True, outside=True).tiers == ("remoto", "nuvem", "local")
    assert m.pick("camera.achou", image=True, outside=True, bigger=True).tiers == ("remoto", "nuvem", "local_grande", "local")
    assert m.pick("sono").tiers == ("local",) and m.pick("sono").up == ()  # decisões com a memória da família ficam em casa
    # texto: decisão sem linha própria só sai do notebook com mensagens próprias para sair (`outside`)
    assert m.pick("outra").up == ("local_grande",) and m.pick("outra", outside=True).up == ("remoto", "nuvem", "local_grande")
    assert set(POLICY) >= {"camera.achou", "camera.ver", "cena", "olhar", "sono", "reflexao", "evolucao", "parental"} and DEFAULT.first == ("local",)
    assert POLICY["parental"].home and POLICY["cena"].home and not POLICY["sono"].home


def test_image_never_leaves_without_the_key_and_outside_messages(agent):
    remote = full(agent, egress="")
    m = agent.models
    p = m.pick("camera.achou", image=True, outside=True)
    assert p.up == ("local_grande",) and "ROBO_VISION_EGRESS" in p.why  # sem a chave: só o maior DE CASA
    assert m.pick("camera.ver", image=True, outside=True).tiers == ("local",)
    full(agent, egress="nuvem")
    assert m.pick("camera.achou", image=True, outside=False).up == ("local_grande",)  # com a chave mas sem `outside`: também não sai
    assert m.pick("camera.achou", image=True, outside=True).up == ("nuvem", "local_grande")  # só o destino liberado
    res = m.chat("camera.ver", IMG, image=True, outside=OUT)
    assert res.text == "da nuvem" and agent.cloud.calls[-1]["messages"] == OUT  # a nuvem recebe `outside`, nunca `messages`
    assert m.snapshot()["images_out"] == {"nuvem": 1} and remote.calls == []
    full(agent, egress="remoto, marte")
    assert m.pick("camera.ver", image=True, outside=True).tiers == ("remoto", "local") and "marte" in m.warnings[0]
    assert m.chat("camera.ver", IMG, image=True, outside=OUT).text == "do remoto" and agent.remote.remote.calls[-1]["messages"] == OUT


def test_text_reaches_the_cloud_only_with_outside_messages(agent):
    remote = full(agent)
    m = agent.models
    msgs = [{"role": "user", "content": "o Antônio toma remédio às 8"}]
    clean = [{"role": "user", "content": "[P1] toma remédio às 8"}]
    assert m.chat("resumo", msgs, verdict=lambda r: True).text == "do grande"  # sem `outside`, o texto cru fica no notebook
    assert remote.calls == [] and agent.cloud.calls == []
    assert m.chat("resumo", msgs, outside=clean, verdict=lambda r: True).text == "do remoto" and remote.calls[-1]["messages"] == clean
    agent.remote.state, agent.big = "frio", None
    assert m.chat("resumo", msgs, outside=clean, verdict=lambda r: True).text == "da nuvem" and agent.cloud.calls[-1]["messages"] == clean
    assert msgs not in [c["messages"] for c in [*remote.calls, *agent.cloud.calls]]  # o texto com o nome nunca saiu


def test_only_local_profile_blocks_everything_outside(agent):
    remote = full(agent)
    agent.set_profile({"intelligence": 5}) if hasattr(agent, "set_profile") else setattr(agent.profile, "intelligence", 5)
    assert not agent.profile.allows_cloud
    m = agent.models
    p = m.pick("camera.achou", image=True, outside=True)
    assert p.tiers == ("local",) and p.up == ("local_grande",) and "só local" in p.why
    assert m.pick("camera.ver", image=True, outside=True).tiers == ("local",) and not m.may_leave(image=True) and not m.may_leave()
    m.chat("camera.ver", IMG, image=True, outside=OUT)
    m.chat("camera.achou", IMG, image=True, outside=OUT, verdict=lambda r: True)
    assert remote.calls == [] and agent.cloud.calls == [] and m.snapshot()["images_out"] == {}


def test_sleeping_remote_is_skipped_and_never_woken(agent):
    remote = full(agent, awake=False)
    m = agent.models
    before = threading.active_count()
    assert "remoto" not in m.pick("camera.ver", image=True, outside=True).tiers and m.chat("camera.ver", IMG, image=True, outside=OUT).text == "da nuvem"
    assert remote.calls == [] and agent.remote.stats["wakes"] == 0 and agent.remote.state == "frio" and threading.active_count() == before
    snap = {t["tier"]: t for t in m.snapshot()["tiers"]}
    assert snap["remoto"]["available"] is False and "frio" in snap["remoto"]["why"] and snap["nuvem"]["available"] and snap["local_grande"]["model"] == "grande"


def test_background_work_stays_on_the_small_local_model(agent):
    remote = full(agent)
    m = agent.models
    loop = BrainLoop(autostart=False)
    with loop.priority(Priority.BACKGROUND, "visão contínua"):
        p = m.pick("camera.achou", image=True, outside=True)
        assert p.tiers == ("local",) and p.up == () and "fundo" in p.why and not m.may_leave(image=True)
        assert m.chat("camera.ver", IMG, image=True, outside=OUT, verdict=lambda r: True).text == "do local"
    assert remote.calls == [] and agent.cloud.calls == [] and agent.big.calls == []
    assert m.pick("camera.achou", image=True, outside=True).up  # fora do fundo, volta a poder subir


# =============================================================================== chamar, cair, subir
def test_a_failing_tier_hands_over_to_the_next(agent):
    full(agent)
    m = agent.models

    def down(*a, **k):
        raise Boom("503")

    agent.remote.remote.chat = down  # type: ignore[method-assign]
    agent.cloud.chat = down  # type: ignore[method-assign]
    res = m.chat("camera.ver", IMG, image=True, outside=OUT)
    assert res.text == "do local" and res.raw["tier"] == "local"
    d = m.snapshot()["decisions"]["camera.ver"]
    assert d["n"] == 1 and d["erros"] == 2 and d["quedas"] == 2 and d["niveis"]["nuvem"]["erros"] == 1 and d["niveis"]["local"]["n"] == 1
    assert agent.remote.stats["errors"] == 1 and agent.remote.stats["wakes"] == 0  # o 503 ficou anotado como GPU dormindo; daqui ninguém a acorda
    agent.local.chat = down  # type: ignore[method-assign]
    with pytest.raises(Boom):  # todos falharam: sobe o último erro, como sempre foi quando o local falha
        m.chat("camera.ver", IMG, image=True, outside=OUT)


def test_verdict_climbs_once_and_the_bigger_answer_wins(agent):
    full(agent, egress="")
    m = agent.models
    res = m.chat("camera.achou", IMG, image=True, verdict=lambda r: r.text == "do local")
    assert res.text == "do grande" and res.raw["escalated"] is True and res.raw["tier"] == "local_grande" and res.raw["first"].text == "do local"
    assert len(agent.local.calls) == 1 and len(agent.big.calls) == 1
    assert m.chat("camera.achou", IMG, image=True, verdict=lambda r: False).raw["tier"] == "local"  # veredito satisfeito: não sobe
    assert m.chat("camera.achou", IMG, image=True, verdict=lambda r: 1 / 0).text == "do local"  # veredito que quebra não derruba a resposta
    agent.big.chat = lambda *a, **k: (_ for _ in ()).throw(Boom("x"))  # type: ignore[method-assign]
    assert m.chat("camera.achou", IMG, image=True, verdict=lambda r: True).text == "do local"  # o maior caiu: fica a primeira resposta
    d = m.snapshot()["decisions"]["camera.achou"]
    assert d["subidas"] == 1 and d["niveis"]["local_grande"] == {"n": 1, "erros": 1, "media_s": d["niveis"]["local_grande"]["media_s"], "ultima_s": d["niveis"]["local_grande"]["ultima_s"]}


def test_per_tier_adjustments(agent):
    remote = full(agent)
    m = agent.models
    seen: dict[str, dict] = {}
    for name, client in (("nuvem", agent.cloud), ("grande", agent.big), ("remoto", remote), ("local", agent.local)):
        client.chat = (lambda n: lambda messages, **kw: (seen.__setitem__(n, kw), FakeChatClient(name=n).chat(messages))[1])(name)  # type: ignore[method-assign]
    direct = agent.remote.direct
    agent.remote.direct = lambda messages, **kw: (seen.setdefault("direct", kw), direct(messages, **kw))[1]  # type: ignore[method-assign]
    m.chat("camera.ver", IMG, image=True, outside=OUT, max_tokens=180, timeout_s=45.0, json_mode=True)
    rt = seen["remoto"]["timeout_s"]  # nível de fora com imagem: prazo curto (ainda dá para cair), e sem internet cai em 5 s
    assert (rt.read, rt.connect) == (15.0, 5.0) and seen["remoto"]["max_tokens"] == 180 and seen["direct"]["wake"] is False
    agent.remote.state = "frio"
    m.chat("camera.ver", IMG, image=True, outside=OUT, max_tokens=180, timeout_s=45.0)
    assert seen["nuvem"]["max_tokens"] == agent.s.cloud_max_tokens and seen["nuvem"]["timeout_s"] == 15.0  # o raciocínio do gpt-5 conta no limite
    agent.s.model_routes = "camera.ver=local_grande"
    m.reload()
    m.chat("camera.ver", IMG, image=True, timeout_s=45.0)
    assert seen["grande"]["timeout_s"] == 60.0  # o local maior paga o carregamento do modelo (mas não segura a faixa além do que uma fala espera)
    m.chat("sono", IMG, timeout_s=30.0, json_mode=True)
    assert seen["local"] == {"timeout_s": 30.0, "json_mode": True}  # o local recebe exatamente o que quem chamou mandou


def test_owner_routes_override_the_table(agent):
    full(agent, routes="camera.achou=nuvem, camera.ver=local_grande>nuvem; sono=remoto, x=marte, torto")
    m = agent.models
    assert m.pick("camera.achou", image=True, outside=True).tiers == ("nuvem", "local")  # toda posição da busca no modelo grande
    assert m.pick("camera.ver", image=True, outside=True) == Pick("camera.ver", ("local_grande", "local"), ("nuvem",), "rota definida em ROBO_MODEL_ROUTES")
    assert m.pick("sono").tiers == ("remoto", "local")  # o dono mandou o sono para o servidor dele
    assert len(m.warnings) == 2 and "marte" in m.warnings[0] and "torto" in m.warnings[1]
    agent.s.vision_egress = ""
    m.reload()
    assert m.pick("camera.achou", image=True, outside=True).tiers == ("local",)  # a rota muda a preferência, nunca a regra do que pode sair
    assert parse_routes("a=local>nuvem>nuvem>remoto") == ({"a": Policy(("local",), ("nuvem", "remoto"), raw_remote=True)}, []) and parse_routes(None) == ({}, [])
    assert TIERS == ("local", "local_grande", "remoto", "nuvem")


def test_chat_never_needs_the_agent_lock(agent):
    full(agent)
    done: list[str] = []
    with agent.lock:  # outra thread segura o cadeado do agente (um turno em preparo): a decisão roda assim mesmo
        t = threading.Thread(target=lambda: done.append(agent.models.chat("sono", IMG).text))
        t.start()
        t.join(3)
    assert done == ["do local"]


# =============================================================================== ligações com o resto do cérebro
def test_big_local_model_shares_the_lane_and_is_unloaded_after_use(agent):
    agent.big = FakeChatClient(name="grande")
    loop = agent.attach_loop(BrainLoop(autostart=False))
    assert isinstance(agent.big, GatedChat) and agent.big.gate is agent.local.gate is loop.model_gate  # um por vez no M1
    big = agent.big
    agent.attach_loop(loop)
    assert agent.big is big  # ligar duas vezes não embrulha duas vezes
    freed: list[int] = []
    one = OneShotChat(FakeChatClient(name="9b"), after=lambda: freed.append(1))
    assert one.chat([{"role": "user", "content": "oi"}], json_mode=True).model == "9b" and freed == [1] and one.model == "9b" and not one.supports_cancel
    broken = OneShotChat(FakeChatClient(responder=lambda m, t, j: 1 / 0), after=lambda: freed.append(2))
    with pytest.raises(ZeroDivisionError):
        broken.chat([{"role": "user", "content": "oi"}])
    assert freed == [1, 2]  # devolve a memória mesmo quando a chamada quebra


def test_background_components_run_through_named_decisions(agent):
    full(agent)
    m = agent.models
    client = m.client("sono")
    assert client is m.client("sono") is agent.consolidator.llm and agent.parental.llm is m.client("parental")
    assert client.model == "local" and client.supports_tools
    assert client.chat([{"role": "user", "content": "resuma"}], json_mode=True, max_tokens=40).text == "do local"
    assert agent.local.calls[-1]["json_mode"] and client.calls is agent.local.calls  # o resto da interface vem do local
    agent.local = fake("outro-local", "do outro")  # trocaram o local (a faixa faz isso): o cliente da decisão acompanha
    assert client.chat([{"role": "user", "content": "x"}]).text == "do outro"
    assert m.snapshot()["decisions"]["sono"]["niveis"]["local"]["n"] == 2


def test_conversation_is_counted_and_snapshot_is_complete(agent):
    reply = agent.respond("oi, tudo bem?")
    snap = agent.models.snapshot()
    conv = snap["decisions"]["conversa"]
    assert reply.text and conv["n"] == 1 and list(conv["niveis"]) == ["local"] and conv["niveis"]["local"]["media_s"] is not None
    assert [t["tier"] for t in snap["tiers"]] == list(TIERS) and snap["tiers"][0]["available"] and not snap["tiers"][1]["available"]
    assert snap["policy"]["camera.achou"] == {"first": ["local"], "up": ["remoto", "nuvem", "local_grande"], "home": False, "override": False}
    assert snap["default"]["first"] == ["local"] and snap["warnings"] == [] and snap["images_out"] == {} and snap["images_out_log"] == []
    assert agent.models.brief() == {"decisions": 1, "calls": 1, "climbs": 0, "images_out": 0}


def test_remote_direct_does_not_fall_back(agent):
    remote = fake("remoto", "do remoto")
    rf = RemoteFirstChat(remote, agent.local, ping=lambda: None)
    try:
        assert rf.direct([{"role": "user", "content": "oi"}], max_tokens=10).text == "do remoto" and rf.state == "acordado" and rf.stats["remote"] == 1
        remote.chat = lambda *a, **k: (_ for _ in ()).throw(Boom("gpu dormindo"))  # type: ignore[method-assign]
        local_calls = len(agent.local.calls)
        with pytest.raises(Boom):
            rf.direct([{"role": "user", "content": "oi"}])
        assert len(agent.local.calls) == local_calls and rf.stats["errors"] == 1 and rf.state in ("frio", "acordando", "acordado")
        assert rf.chat([{"role": "user", "content": "oi"}]).model == agent.local.model  # o chat() de sempre continua caindo no local
    finally:
        rf.stop()


# =============================================================================== o que os revisores pediram
def test_router_finds_the_image_by_itself_and_keeps_it_home(agent):
    remote = full(agent, routes="cena=remoto, parental=nuvem>remoto, resumo=remoto")
    m = agent.models
    assert has_image(IMG) and not has_image([{"role": "user", "content": "só texto"}]) and not has_image(None)
    assert any("cena" in w and "nunca sai" in w for w in m.warnings)  # decisão trancada: a rota do dono não a leva para fora
    assert m.pick("cena", image=True, outside=True).tiers == ("local",) and m.pick("parental").tiers == ("local",)
    # quem chama ESQUECEU image=True numa decisão que o dono mandou para o remoto: o roteador vê a imagem e não a manda
    res = m.chat("resumo", IMG)
    assert res.raw["tier"] == "local" and remote.calls == [] and agent.cloud.calls == []
    assert m.chat("resumo", [{"role": "user", "content": "só texto"}]).text == "do remoto"  # o texto, esse sim, vai para onde o dono mandou
    # imagem com `outside` fora do formato fechado (o prompt inteiro de uma conversa) fica em casa e é contada
    big_out = [{"role": "system", "content": "x" * 3000}, image_message("?", "QUJD")]
    long_out = [{"role": "system", "content": "s"}, {"role": "user", "content": "histórico"}, image_message("?", "QUJD")]
    for bad in (big_out, long_out):
        assert m.chat("camera.ver", IMG, outside=bad).raw["tier"] == "local"
    assert m.snapshot()["images_blocked"] == 2 and m.snapshot()["images_out"] == {}


def test_router_never_wakes_the_gpu_and_ignores_a_stale_awake(agent):
    remote = full(agent)
    m = agent.models
    agent.remote.last_ok = time.time() - REMOTE_FRESH_S - 1  # "acordado" velho: a GPU pode ter dormido
    assert "remoto" not in m.pick("camera.ver", image=True, outside=True).tiers and remote.calls == []
    agent.remote.last_ok = time.time()
    remote.chat = lambda *a, **k: (_ for _ in ()).throw(Boom("gpu dormindo"))  # type: ignore[method-assign]
    before = threading.active_count()
    assert m.chat("camera.ver", IMG, image=True, outside=OUT).text == "da nuvem"
    assert agent.remote.stats["wakes"] == 0 and agent.remote.state == "frio" and threading.active_count() == before  # caiu sem acordar ninguém
    assert not any(t.name == "acordar-remoto" for t in threading.enumerate())


def test_outside_tier_rests_after_two_failures(agent, monkeypatch):
    full(agent, egress="nuvem")
    m = agent.models
    calls: list[int] = []

    def down(*a, **k):
        calls.append(1)
        raise Boom("openai fora do ar")

    agent.cloud.chat = down  # type: ignore[method-assign]
    for _ in range(4):
        assert m.chat("camera.ver", IMG, image=True, outside=OUT).text == "do local"
    assert len(calls) == 2  # duas falhas seguidas: o nível descansa e as chamadas seguintes nem tentam
    snap = {t["tier"]: t for t in m.snapshot()["tiers"]}
    assert snap["nuvem"]["available"] is False and "descansando" in snap["nuvem"]["why"]
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + BREAKER_S + 1)
    assert m.pick("camera.ver", image=True, outside=True).tiers == ("nuvem", "local")  # passou o descanso: volta a tentar


def test_failed_climb_is_reported_to_the_caller(agent):
    full(agent, egress="")
    agent.big.chat = lambda *a, **k: (_ for _ in ()).throw(Boom("sem memória"))  # type: ignore[method-assign]
    res = agent.models.chat("camera.achou", IMG, image=True, verdict=lambda r: True)
    assert res.text == "do local" and res.raw["climb_failed"] is True and res.raw["escalated"] is False


def test_image_sent_to_a_tier_that_fails_is_still_counted(agent):
    full(agent, egress="nuvem")
    m = agent.models
    events: list[dict] = []
    m.on_image_out = events.append

    def times_out(messages, **kw):  # a nuvem RECEBEU a imagem e não respondeu a tempo
        raise TimeoutError("prazo de leitura")

    agent.cloud.chat = times_out  # type: ignore[method-assign]
    res = m.chat("camera.ver", IMG, image=True, outside=OUT)
    assert res.text == "do local" and res.raw["sent_out"] == ["nuvem"]  # quem chamou fica sabendo que a imagem saiu
    snap = m.snapshot()
    assert snap["images_out"] == {"nuvem": 1} and snap["images_out_log"][0]["answered"] is False and events[0]["tier"] == "nuvem"

    def no_network(messages, **kw):  # nem conectou: aí dá para afirmar que nada saiu
        raise ConnectionError("sem internet")

    agent.cloud.chat = no_network  # type: ignore[method-assign]
    assert m.chat("camera.ver", IMG, image=True, outside=OUT).raw["sent_out"] == [] and m.snapshot()["images_out"] == {"nuvem": 1}
    agent.local.chat = no_network  # type: ignore[method-assign]
    agent.cloud.chat = times_out  # type: ignore[method-assign]
    m._down_until.clear()
    m._fails.clear()
    with pytest.raises(ConnectionError) as err:  # todos falharam: o erro ainda diz o que saiu
        m.chat("camera.ver", IMG, image=True, outside=OUT)
    assert err.value.sent_out == ["nuvem"] and m.snapshot()["images_out"] == {"nuvem": 2}


def test_routes_accept_fallbacks_for_the_first_call(agent):
    full(agent, routes="camera.ver=nuvem|local_grande, camera.achou=local>nuvem")
    m = agent.models
    assert parse_routes("a=nuvem|local_grande>remoto") == ({"a": Policy(("nuvem", "local_grande"), ("remoto",), raw_remote=True)}, [])
    assert m.pick("camera.ver", image=True, outside=True).tiers == ("nuvem", "local_grande", "local")  # reservas valem sem veredito
    agent.cloud.chat = lambda *a, **k: (_ for _ in ()).throw(Boom("fora do ar"))  # type: ignore[method-assign]
    assert m.chat("camera.ver", IMG, image=True, outside=OUT).text == "do grande"
    assert m.pick("camera.achou", image=True, outside=True) == Pick("camera.achou", ("local",), ("nuvem",), "rota definida em ROBO_MODEL_ROUTES")


def test_big_local_explains_why_it_is_missing_and_does_not_retry(agent):
    agent.s.local_big_model = agent.s.local_model  # o exemplo do .env igual ao modelo de sempre
    agent.models.reload()
    snap = agent.models.snapshot()
    assert "igual ao ROBO_LOCAL_MODEL" in snap["tiers"][1]["why"] and any("igual" in w for w in snap["warnings"])
    agent.s.local_big_model = None
    agent.models.reload()
    assert agent.models.snapshot()["tiers"][1]["why"] == "defina ROBO_LOCAL_BIG_MODEL" and agent.models.warnings == []
    agent.big = FakeChatClient(name="grande")
    agent.attach_loop(BrainLoop(autostart=False))
    assert set(agent.big.RETRIES.values()) == {0} and set(agent.local.RETRIES.values()) != {0}  # só o maior fica sem repetição


def test_short_router_timeout_does_not_mark_the_gpu_asleep(agent):
    from openai import APITimeoutError

    remote = full(agent)

    def slow(messages, **kw):
        raise APITimeoutError(request=None)  # type: ignore[arg-type]

    remote.chat = slow  # type: ignore[method-assign]
    with pytest.raises(APITimeoutError):
        agent.remote.direct([{"role": "user", "content": "oi"}], wake=False)
    assert agent.remote.state == "acordado" and agent.remote.stats["wakes"] == 0  # lento, não dormindo
    with pytest.raises(APITimeoutError):
        agent.remote.direct([{"role": "user", "content": "oi"}])  # a conversa (wake=True) continua tratando como GPU fria
    assert agent.remote.state in ("frio", "acordando", "acordado") and agent.remote.stats["wakes"] == 1
