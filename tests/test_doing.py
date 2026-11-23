"""O menu rápido da tela principal: o que o Bip está fazendo (fila do cérebro, atividades, vigias, lembretes)."""

import threading
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from brain.cli import build_fake_agent  # noqa: E402
from brain.core.scheduler import Priority, Task  # noqa: E402
from brain.home.api import HomeContext  # noqa: E402
from brain.home.devices import DeviceRegistry  # noqa: E402
from brain.home.doing import busy, snapshot, stop  # noqa: E402
from brain.home.eyes import EyesHub  # noqa: E402
from brain.home.sight import SightHub  # noqa: E402
from brain.sim.perception import Perception  # noqa: E402
from brain.tools.home import Reminder  # noqa: E402
from brain.web.app import create_app  # noqa: E402
from brain.web.events import EventBus  # noqa: E402

UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"


class NoFaces:
    recognizes = True

    def detect(self, frame):
        return []


@pytest.fixture
def house(settings, tmp_path):
    settings.tts_backend = "none"
    agent = build_fake_agent(settings, "fazendo")
    gate = threading.Event()
    yield agent, gate, tmp_path
    gate.set()
    for a in agent.tools.activities.active():
        agent.tools.activities.stop(a)
    agent.store.close()


def _search(agent, gate):
    """Uma atividade que fica rodando (uma busca com a câmera) até o teste soltar."""
    def run(act):
        act.note("posição 3: só o sofá")
        while not gate.wait(0.02):
            act.check()
        return None

    act = agent.tools.activities.start("procurar", "procurar o gato (câmera sala)", run, key="camera:c1")
    for _ in range(100):
        if act.steps:
            break
        time.sleep(0.01)
    return act


def test_snapshot_puts_everything_in_plain_words(house):
    agent, gate, _tmp = house
    quiet = snapshot(agent)
    assert quiet["busy"] == 0 and quiet["running"] == [] and quiet["queue"] == [] and busy(agent) == 0
    act = _search(agent, gate)
    agent.tools.reminders.add(Reminder(id="r1", text="tirar o bolo do forno", due=time.time() + 600, kind="timer", for_name="Lari"))
    out = snapshot(agent, owner=True)
    assert out["busy"] == 1 and busy(agent) == 1
    run = out["running"][0]
    assert (run["title"], run["sub"], run["ref"], run["stop"], run["steps"]) == ("procurar o gato (câmera sala)", "posição 3: só o sofá", f"activity:{act.id}", True, 1)
    assert out["soon"][0]["title"] == "tirar o bolo do forno (para Lari)" and 590 <= out["soon"][0]["left_s"] <= 600
    # um aparelho em que o Bip não reconheceu ninguém vê só os tipos: nada do que as pessoas pediram
    anon = snapshot(agent, detail=False)
    assert anon["busy"] == 1 and anon["running"][0]["title"] == "Uma atividade em segundo plano" and anon["running"][0]["sub"] == ""  # já deu um passo: nada de "começando…"
    assert anon["running"][0]["stop"] is False and anon["soon"][0]["title"] == "Um timer"
    assert "gato" not in str(anon) and "bolo" not in str(anon) and "Lari" not in str(anon)
    # parar: quem vê os detalhes pode; depois de parada, sai da lista e aparece no que terminou
    assert stop(agent, f"activity:{act.id}", detail=False, owner=False)[0] is False
    ok, text = stop(agent, f"activity:{act.id}", detail=True, owner=False)
    assert ok and "procurar o gato" in text
    mid = [i for i in snapshot(agent)["running"] if i["ref"] == f"activity:{act.id}"]
    assert not mid or (mid[0]["sub"] == "parando…" and mid[0]["stop"] is False)  # enquanto não sai, mostra que está parando
    for _ in range(100):
        if not agent.tools.activities.active():
            break
        time.sleep(0.01)
    after = snapshot(agent)
    assert after["busy"] == 0 and after["recent"][0]["title"] == "procurar o gato (câmera sala)" and after["recent"][0]["state"] == "parada"
    assert stop(agent, f"activity:{act.id}", detail=True, owner=True) == (False, "essa atividade já terminou")
    assert stop(agent, "nada", detail=True, owner=True)[0] is False


def test_snapshot_reads_the_brain_queue_and_the_watches(house):
    agent, gate, tmp = house
    hold, started = threading.Event(), threading.Event()
    from brain.core.scheduler import BrainLoop

    loop = agent.attach_loop(BrainLoop(workers=2))
    loop.start()
    try:
        def slow(_ctx):
            started.set()
            hold.wait(5)
            return None

        first = loop.submit(Task(kind="olhar", label="o que tem na mesa?", priority=Priority.INTERACTIVE, est_s=1.0, fn=slow, timeout_s=10.0))
        assert started.wait(3)
        out = snapshot(agent, owner=True)
        mine = next(i for i in out["running"] if i["ref"] == f"task:{first.id}")
        assert mine["title"] == "Olhando: o que tem na mesa?" and mine["icon"] == "👁" and mine["stop"] is True
        assert next(i for i in snapshot(agent)["running"] if i["ref"] == f"task:{first.id}")["stop"] is False  # cancelar tarefa da fila: só o dono
        assert next(i for i in snapshot(agent, detail=False)["running"] if i["ref"] == f"task:{first.id}")["title"] == "Olhando"
        assert stop(agent, f"task:{first.id}", detail=True, owner=False) == (False, "só o dono pode cancelar uma tarefa da fila")
        assert stop(agent, f"task:{first.id}", detail=True, owner=True)[0] is True
        # cancelar é cooperativo: enquanto a tarefa não sai, o painel mostra "parando…" e tira o botão (pela fila de verdade)
        leaving = next(i for i in snapshot(agent, owner=True)["running"] if i["ref"] == f"task:{first.id}")
        assert (leaving["sub"], leaving["stop"]) == ("parando…", False)
    finally:
        hold.set()
        loop.stop()
    # vigias e câmeras: o que vale agora, o movimento, a olhada em curso e as que esperam
    from brain.home.camwatch import CamWatch

    cam = SimpleNamespace(id="c1", name="sala", label="câmera sala", cfg=SimpleNamespace(room="sala"), moved_at=0.0)
    agent.tools.cameras = SimpleNamespace(cameras=[cam], by_id=lambda cid: cam, get=lambda name: cam, names=lambda: ["sala"], __len__=lambda: 1)
    watch = agent.tools.watch = CamWatch(agent, agent.tools, tmp / "ferramentas", look=lambda *a: {}, inline=True)
    rule = watch.add(name="gatos na caixa", check="gato na caixa?")
    watch.add(name="pausada", check="x", enabled=False)
    watch.feed_state["c1"] = {"ok": True, "motion": True}
    watch.memory.note_scene(cam, "um gato dorme no sofá", ["gato"], time.time() - 120)
    watch.current, watch.current_at = "Vigia “gatos na caixa”: conferindo a câmera sala", time.time() - 4
    watch._jobs.put(("update", cam, []))
    out = snapshot(agent)
    titles = [i["title"] for i in out["watching"]]
    assert titles == ["gatos na caixa", "Câmera sala"] and out["watching"][0]["active"] is True and "0 registro(s)" in out["watching"][0]["sub"]
    assert "movimento agora" in out["watching"][1]["sub"] and "um gato dorme no sofá" in out["watching"][1]["sub"]
    assert any(i["title"].startswith("Vigia “gatos na caixa”") and i["icon"] == "📹" for i in out["running"])
    assert any(i["title"] == "1 olhada(s) de câmera esperando" for i in out["queue"]) and out["busy"] == 2
    anon = snapshot(agent, detail=False)
    assert [i["title"] for i in anon["watching"]] == ["Uma vigia", "Câmera sala"] and "gato" not in str(anon)
    assert rule.id not in str(anon)


def test_the_app_routes_respect_who_is_holding_the_device(house):
    agent, gate, tmp = house
    bus = EventBus()
    reg = DeviceRegistry(tmp / "casa" / "aparelhos.json")
    main = Perception(NoFaces())
    hub = SightHub(agent, agent.s, reg, main, NoFaces(), publish=lambda k, d: bus.publish(k, d))
    ctx = HomeContext(registry=reg, hub=hub, eyes=EyesHub())
    app = create_app(agent, bus=bus, home=ctx)
    act = _search(agent, gate)
    phone = TestClient(app, headers={"User-Agent": UA})
    assert phone.get("/").status_code == 200
    # celular em que o Bip não reconheceu ninguém: vê que há algo rodando, não o quê, e não para nada
    seen = phone.get("/api/home/doing").json()
    assert seen["detail"] is False and seen["busy"] == 1 and seen["owner"] is False and "gato" not in str(seen)
    assert phone.get("/api/home/now").json()["busy"] == 1
    assert phone.post("/api/home/doing/stop", json={"ref": f"activity:{act.id}"}).status_code == 409
    # no notebook: tudo, e dá para parar
    ctx.trusted_ips.add("testclient")
    note = TestClient(app)
    seen = note.get("/api/home/doing").json()
    assert seen["detail"] is True and seen["owner"] is True and seen["running"][0]["title"] == "procurar o gato (câmera sala)"
    out = note.post("/api/home/doing/stop", json={"ref": f"activity:{act.id}"})
    assert out.status_code == 200 and "procurar o gato" in out.json()["text"]
    assert any(e["kind"] == "home" and e["data"].get("kind") == "fazendo" for e in bus.history)
    for _ in range(200):  # ela sai no próximo passo; até lá aparece "parando…" e um segundo toque não faz mal
        if not agent.tools.activities.active():
            break
        time.sleep(0.01)
    assert note.post("/api/home/doing/stop", json={"ref": f"activity:{act.id}"}).status_code == 409
    assert note.get("/api/home/doing").json()["busy"] == 0


def test_a_change_in_the_app_reaches_browsers_that_already_cached_it(house):
    agent, _gate, tmp = house
    reg = DeviceRegistry(tmp / "casa" / "aparelhos.json")
    hub = SightHub(agent, agent.s, reg, Perception(NoFaces()), NoFaces())
    c = TestClient(create_app(agent, bus=EventBus(), home=HomeContext(registry=reg, hub=hub, eyes=EyesHub())), headers={"User-Agent": UA})
    page = c.get("/")
    assert page.status_code == 200 and page.headers["cache-control"] == "no-cache" and page.headers["content-type"].startswith("text/html")
    import re

    urls = re.findall(r'(?:src|href)="(/static/[^"]+)"', page.text)
    assert urls and all(re.search(r"\?v=\d+$", u) for u in urls) and any(u.startswith("/static/home/app.js?v=") for u in urls)
    js = c.get(next(u for u in urls if "/app.js" in u))  # o endereço muda quando o arquivo muda; e o arquivo é sempre revalidado
    assert js.status_code == 200 and js.headers["cache-control"] == "no-cache" and "openDoing" in js.text
    again = c.get("/static/home/app.js", headers={"If-None-Match": js.headers["etag"]})
    assert again.status_code == 304 and again.headers["cache-control"] == "no-cache"


def test_snapshot_edge_cases_found_in_review(house):
    agent, _gate, _tmp = house
    now = time.time()  # `busy()` usa o relógio de verdade

    def task(i, kind, label, state, **kw):
        return {"id": i, "kind": kind, "label": label, "priority": "interactive", "state": state, "est_s": 1.0, "waited_s": 2.0, "ran_s": 3.0,
                "error": None, "created": now - 10, "finished": None, "cancelling": False, **kw}

    snap = {"active": [task(1, "responder", "qual a senha do wifi da Lari?", "running", cancelling=True)],
            "queued": [], "ready": [task(2, "aviso", "o bolo ficou pronto", "done", finished=now - 5)],
            "history": [task(2, "aviso", "o bolo ficou pronto", "done", finished=now - 5),
                        task(3, "olhar", "tem alguém no portão?", "delivered", finished=now - 30),
                        task(4, "sono", "sono (consolidar memória)", "failed", finished=now - 7200, error="modelo fora do ar")],
            "model_gate": {"holders": [{"who": "qual a senha do wifi da Lari?", "for_s": 3.2}, {"who": "visão", "for_s": 1.0}], "waiting": 1}}
    agent.loop = SimpleNamespace(snapshot=lambda: snap)
    agent.remote = SimpleNamespace(status=lambda: {"state": "acordando"})
    out = snapshot(agent, owner=True, now=now)
    # cancelar é cooperativo: a tarefa em andamento já cancelada aparece "parando…" e sem botão
    assert (out["running"][0]["sub"], out["running"][0]["stop"]) == ("parando…", False)
    # acordar o cérebro grande aparece, mas não entra na conta do selo
    assert any(i["title"] == "Acordando o cérebro grande" for i in out["running"]) and out["busy"] == 2 and busy(agent) == 2
    # pronta esperando a vez de falar está na fila — não em "terminou" como feita
    assert [i["sub"] for i in out["queue"]] == ["pronto: esperando a vez de falar"]
    assert [r["title"] for r in out["recent"]] == ["Olhando: tem alguém no portão?"]  # e o que acabou há 2 h já saiu
    assert out["brain"]["holders"][0]["who"] == "qual a senha do wifi da Lari?" and out["brain"]["waiting"] == 1
    # sem reconhecer ninguém: nem em "quem usa o modelo" aparece o que foi pedido
    anon = snapshot(agent, detail=False, now=now)
    assert [h["who"] for h in anon["brain"]["holders"]] == ["uma tarefa", "descrevendo o que a câmera do notebook vê"]
    assert "senha" not in str(anon) and "Lari" not in str(anon) and "bolo" not in str(anon) and "portão" not in str(anon)
    # pronto há muito tempo sem ninguém para entregar (modo só painel): continua na lista, mas não prende o selo
    snap["ready"][0]["finished"] = now - 300
    assert snapshot(agent, now=now)["busy"] == 1
    # o tipo já dito no rótulo não se repete
    snap["active"] = [task(5, "gas", "sensor de gás sumiu", "running")]
    assert snapshot(agent, now=now)["running"][0]["title"] == "Sensor de gás sumiu"
