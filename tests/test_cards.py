"""O cartão "me conheça": opt-in, só a própria pessoa edita, vira memória apagável, nada é raspado de terceiros."""

import numpy as np
import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from brain.cli import build_fake_agent  # noqa: E402
from brain.home.api import HomeContext, access_level  # noqa: E402
from brain.home.cards import ProfileCards, guess_kind  # noqa: E402
from brain.home.devices import DeviceRegistry  # noqa: E402
from brain.web.app import create_app  # noqa: E402
from brain.web.events import EventBus  # noqa: E402


def test_guess_kind_and_clean_links():
    assert guess_kind("https://instagram.com/lari") == "instagram"
    assert guess_kind("https://www.linkedin.com/in/leo") == "linkedin"
    assert guess_kind("https://tiktok.com/@x") == "tiktok"
    assert guess_kind("https://palis.dev") == "site"
    links = ProfileCards.clean_links(["palis.dev", {"tipo": "instagram", "url": "https://instagram.com/lari"}, {"url": "https://palis.dev"}])
    assert links[0] == {"tipo": "site", "url": "https://palis.dev"}  # http:// completado
    assert {"tipo": "instagram", "url": "https://instagram.com/lari"} in links
    assert len(links) == 2  # duplicata (palis.dev) removida


def test_card_writes_and_forgets_facts(settings, tmp_path):
    agent = build_fake_agent(settings, "cartao")
    lari = agent.store.upsert_entity("Lari", relation="noiva")
    cards = ProfileCards(tmp_path / "cartoes.json", agent)
    cards.set_card(lari, bio="Amo escalar e sou designer na Acme", links=["https://instagram.com/lari"])
    facts = [f.text for f in agent.store.list_facts(entity_id=lari.id)]
    assert any("escalar" in t for t in facts)  # o que ela contou virou memória sobre ela
    card = cards.public(lari.id, "Lari")
    assert card["bio"].startswith("Amo escalar") and card["links"][0]["tipo"] == "instagram"
    # recarrega do disco
    again = ProfileCards(tmp_path / "cartoes.json", agent)
    assert again.raw(lari.id)["bio"].startswith("Amo escalar") and again.raw(lari.id)["fact_ids"]
    # apagar o cartão apaga exatamente os fatos do cartão
    fids = again.raw(lari.id)["fact_ids"]
    assert again.forget(lari.id)
    remaining = {f.id for f in agent.store.list_facts(entity_id=lari.id)}
    assert not (set(fids) & remaining) and not again.forget(lari.id)
    agent.store.close()


def test_card_learn_reads_only_given_links(settings, tmp_path):
    agent = build_fake_agent(settings, "cartao2")
    leo = agent.owner
    cards = ProfileCards(tmp_path / "c.json", agent)
    cards.set_card(leo, bio="", links=["https://palis.dev", "https://instagram.com/palis.dev"])
    pages = {"https://palis.dev": {"title": "palis.dev", "description": "Conteúdo de IA e ML em português"}}
    out = cards.learn(leo, lambda url: pages.get(url))  # instagram devolve None (bloqueia robôs) → pulado
    assert out["lidos"] == 1 and "instagram" in out["pulados"]
    facts = [f.text for f in agent.store.list_facts(entity_id=leo.id)]
    assert any("IA e ML" in t for t in facts)
    agent.store.close()


def test_access_levels_card_vs_cards():
    assert access_level("/api/home/card", "GET") == "device"  # próprio: de aparelho
    assert access_level("/api/home/card", "PUT") == "device"
    assert access_level("/api/home/card/learn", "POST") == "device"
    assert access_level("/api/home/cards", "GET") == "owner"  # todos: só o dono


@pytest.fixture
def home(settings, tmp_path):
    agent = build_fake_agent(settings, "casa")
    bus = EventBus()
    reg = DeviceRegistry(tmp_path / "casa" / "aparelhos.json")
    ctx = HomeContext(registry=reg, trusted_ips={"testclient"})  # o cliente de teste conta como o notebook (dono)
    app = create_app(agent, bus=bus, home=ctx)
    yield agent, ctx, app
    agent.store.close()


def test_card_api_owner_flow_and_transparency(home, monkeypatch):
    agent, ctx, app = home
    assert ctx.cards is not None  # install_home montou sozinho em modo casa
    c = TestClient(app)
    r = c.get("/api/home/card").json()
    assert r["known"] and r["card"]["name"] == "Leo" and "instagram" in r["link_kinds"]
    r = c.put("/api/home/card", json={"bio": "sou engenheiro e adoro fotografia", "links": ["palis.dev"]}).json()
    assert r["card"]["bio"].startswith("sou engenheiro") and r["card"]["links"][0]["url"] == "https://palis.dev"
    assert any("fotografia" in f.text for f in agent.store.list_facts(entity_id=agent.owner.id))

    from brain.tools import web as webmod

    class Resp:
        status_code = 200
        headers = {"content-type": "text/html"}
        text = "<html><head><title>palis.dev</title><meta name='description' content='IA e ML em português'></head><body>x</body></html>"
    monkeypatch.setattr(webmod, "fetch", lambda url, **k: Resp())
    learn = c.post("/api/home/card/learn", json={}).json()
    assert learn["lidos"] == 1
    assert c.get("/api/home/card").json()["card"]["learned"]
    # transparência do dono: ver todos os cartões
    allc = c.get("/api/home/cards").json()["cards"]
    assert any(x["name"] == "Leo" for x in allc)
    # apagar
    assert c.delete("/api/home/card").json()["ok"]
    assert not c.get("/api/home/card").json()["card"]["bio"]


def test_card_needs_a_known_person(home):
    agent, ctx, app = home
    ctx.trusted_ips.clear()  # agora o cliente não é o notebook
    reg = ctx.registry
    dev, cookie = reg.ensure(None, user_agent="Mozilla/5.0 (iPhone)")
    from brain.home.devices import COOKIE

    c = TestClient(app)
    c.cookies.set(COOKIE, cookie)
    # aparelho sem dono e sem câmera: o Bip não sabe quem é → não deixa editar cartão de ninguém
    assert c.get("/api/home/card").json()["known"] is False
    assert c.put("/api/home/card", json={"bio": "x"}).status_code == 409
