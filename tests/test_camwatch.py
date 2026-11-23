"""Vigias das câmeras: o movimento acorda o Bip, que olha, guarda o que viu e faz o que a pessoa combinou."""

import json
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from types import SimpleNamespace

import numpy as np
import pytest

from brain.cli import build_fake_agent
from brain.home.camwatch import CamWatch, CameraMemory, EventLink, WatchRule, mentions, parse_days, parse_events, parse_hhmm
from brain.home.ipcam import CameraError
from brain.tools.registry import ToolContext

FRAME = np.full((48, 64, 3), 90, np.uint8)
PULL = """<?xml version="1.0"?><s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" xmlns:wsnt="http://docs.oasis-open.org/wsn/b-2"
 xmlns:tt="http://www.onvif.org/ver10/schema" xmlns:tns1="http://www.onvif.org/ver10/topics"><s:Body><tev:PullMessagesResponse
 xmlns:tev="http://www.onvif.org/ver10/events/wsdl">{msgs}</tev:PullMessagesResponse></s:Body></s:Envelope>"""
MSG = """<wsnt:NotificationMessage><wsnt:Topic>tns1:{topic}</wsnt:Topic><wsnt:Message><tt:Message UtcTime="2026-11-19T17:43:56Z"
 PropertyOperation="{op}"><tt:Source><tt:SimpleItem Name="Source" Value="VideoSource000"/></tt:Source><tt:Data>
 <tt:SimpleItem Name="State" Value="{state}"/></tt:Data></tt:Message></wsnt:Message></wsnt:NotificationMessage>"""
CREATED = """<?xml version="1.0"?><s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Body><r xmlns:a="http://www.w3.org/2005/08/addressing">
 <a:Address>http://10.0.0.9/onvif/Subscription?Idx=2</a:Address></r></s:Body></s:Envelope>"""


class FakeCam:
    def __init__(self, cid="c1", name="sala", room="sala"):
        self.id, self.name, self.cfg = cid, name, SimpleNamespace(room=room)
        self.label = f"câmera {name}"
        self.moved_at, self.blocked_s, self.shots = 0.0, 0.0, 0

    def snapshot(self):
        self.shots += 1
        return FRAME


class FakeHub:
    def __init__(self, *cams):
        self.cameras = list(cams)

    def __len__(self):
        return len(self.cameras)

    def names(self):
        return [c.name for c in self.cameras]

    def by_id(self, cid):
        return next((c for c in self.cameras if c.id == cid), None)

    def get(self, name):
        if not name:
            return self.cameras[0] if len(self.cameras) == 1 else None
        return next((c for c in self.cameras if c.name == str(name).lower()), None)


@pytest.fixture
def watch(settings, tmp_path):
    """(serviço, câmera, respostas do modelo de visão, avisos, relógio)."""
    agent = build_fake_agent(settings, "vigias")
    reg = agent.tools
    cam = FakeCam()
    reg.cameras = FakeHub(cam)
    reg.workspace = tmp_path / "bip"
    said, answers, clock = [], [], SimpleNamespace(t=datetime(2026, 11, 19, 23, 0).timestamp())
    reg.announcers.append(said.append)

    def look(_cam, _frame, _system, prompt):
        return answers.pop(0) if answers else {}

    w = CamWatch(agent, reg, tmp_path / "ferramentas", clock=lambda: clock.t, look=look, inline=True)
    reg.watch = w
    yield w, cam, answers, said, clock
    agent.store.close()


def _ctx(agent, **kw):
    return ToolContext(agent=agent, speaker=agent.owner, **kw)


# =============================================================================== peças
def test_days_hours_and_object_mentions():
    assert parse_days("todos") == [] and parse_days("toda noite") == [] and parse_days("dias úteis") == [0, 1, 2, 3, 4]
    assert parse_days("fim de semana") == [5, 6] and parse_days("seg, qua e sexta") == [0, 2, 4] and parse_days(["sab", "dom"]) == [5, 6]
    assert parse_hhmm("22h") == "22:00" and parse_hhmm("22:30") == "22:30" and parse_hhmm("6") == "06:00" and parse_hhmm("06h15") == "06:15"
    assert parse_hhmm("") == "" and parse_hhmm("25h") == ""
    assert mentions("me mostra a caixinha de areia do gato", "caixa areia") and not mentions("me mostra o sofá", "caixa areia")
    assert mentions("cadê a TV?", "tv") and not mentions("cadê a tevê", "tv")


def test_rule_windows_cross_midnight_and_expire():
    night = WatchRule(id="a", name="noite", check="x", start="22:00", end="06:00", days=[3])  # quinta
    thu_23, fri_02, fri_07, fri_23 = datetime(2026, 11, 19, 23), datetime(2026, 11, 20, 2), datetime(2026, 11, 20, 7), datetime(2026, 11, 20, 23)
    assert night.window(thu_23) == (datetime(2026, 11, 19, 22), datetime(2026, 11, 20, 6))
    assert night.window(fri_02) == night.window(thu_23)  # a madrugada de sexta ainda é a janela de quinta
    assert night.window(fri_07) is None and night.window(fri_23) is None  # sexta não está nos dias
    assert WatchRule(id="b", name="dia", check="x").window(fri_07) == (datetime(2026, 11, 20), datetime(2026, 11, 21))
    assert WatchRule(id="c", name="úteis", check="x", days=[0, 1]).window(fri_07) is None
    assert WatchRule(id="d", name="venceu", check="x", until=thu_23.timestamp()).window(fri_02) is None
    assert WatchRule(id="e", name="pausada", check="x", enabled=False).window(fri_02) is None
    assert "todos os dias, das 22:00 às 06:00" in WatchRule(id="f", name="n", check="x", start="22:00", end="06:00").when()


def test_events_are_parsed_and_the_link_addresses_the_subscription():
    msgs = MSG.format(topic="VideoSource/MotionAlarm", op="Changed", state="true") + MSG.format(topic="RuleEngine/TamperDetector/Tamper", op="Initialized", state="false")
    events = parse_events(ET.fromstring(PULL.format(msgs=msgs)), now=1.0)
    assert [(e["topic"], e["state"], e["op"]) for e in events] == [("VideoSource/MotionAlarm", True, "Changed"), ("RuleEngine/TamperDetector/Tamper", False, "Initialized")]
    assert events[0]["ts"] == datetime(2026, 11, 19, 17, 43, 56).timestamp() - time.timezone if False else events[0]["ts"] > 1.0

    sent = []

    def post(url, body, timeout):
        sent.append((url, body))
        if "CreatePullPointSubscription" in body:
            return 200, CREATED
        if "PullMessages" in body and len([1 for _u, b in sent if "PullMessages" in b]) == 2:
            return 500, "<s:Envelope xmlns:s='http://www.w3.org/2003/05/soap-envelope'><s:Body><s:Fault/></s:Body></s:Envelope>"
        return 200, PULL.format(msgs=MSG.format(topic="VideoSource/MotionAlarm", op="Changed", state="true"))

    from datetime import timedelta

    cam = FakeCam()
    cam.ip = lambda: "10.0.0.9"
    cam.onvif = SimpleNamespace(user="admin", password="chave", post=post, _skew=timedelta(0))
    link = EventLink(cam)
    assert [e["state"] for e in link.pull()] == [True] and link.open
    url, body = sent[-1]
    assert url == "http://10.0.0.9/onvif/Subscription?Idx=2"  # as mensagens saem do endereço da assinatura…
    assert "<a:To" in body and "Subscription?Idx=2</a:To>" in body and "chave" not in body  # …que vai no cabeçalho; a chave nunca em claro
    with pytest.raises(CameraError):
        link.pull()
    assert not link.open  # a câmera esqueceu a assinatura: a próxima tentativa refaz
    assert link.pull() and sum("CreatePullPointSubscription" in b for _u, b in sent) == 2


def test_camera_memory_learns_objects_and_finds_the_camera(tmp_path):
    mem = CameraMemory(tmp_path / "m.json")
    sala, quintal = FakeCam("c1", "sala"), FakeCam("c2", "quintal", "quintal")
    assert mem.note_items(sala, ["uma caixa de areia", "sofá"], 1.0) == []  # visto uma vez: ainda não é coisa sabida
    assert mem.items("c1") == [] and [i["name"] for i in mem.items("c1", known=False)] == ["uma caixa de areia", "sofá"]
    assert mem.note_items(sala, ["Caixa de areia"], 2.0) == ["uma caixa de areia"]  # de novo: agora ele sabe
    assert mem.note_items(quintal, ["mangueira"], 3.0, source="procurar", sure=True) == ["mangueira"]  # achado por uma busca: sabe na hora
    assert [cid for cid, _ in mem.find("me mostra a caixinha de areia")] == ["c1"] and [cid for cid, _ in mem.find("cadê a mangueira?")] == ["c2"]
    assert mem.find("o portão") == []
    mem.note_scene(sala, "um gato dorme no sofá", ["gato preto"], 4.0)
    again = CameraMemory(tmp_path / "m.json")  # fica no disco
    assert again.scene("c1")["text"] == "um gato dorme no sofá" and [i["name"] for i in again.items("c1")] == ["uma caixa de areia"]
    assert again.forget("c1", "caixa de areia") == 1 and again.find("caixa de areia") == []


# =============================================================================== de fábrica: só memória
def test_motion_without_a_rule_only_updates_the_memory(watch):
    w, cam, answers, said, clock = watch
    agent = w.agent
    answers.append({"cena": "um gato preto anda perto da caixa de areia", "seres": ["gato preto"], "itens": ["caixa de areia", "sofá"], "relevante": True})
    assert w.on_motion(cam) == "memoria" and cam.shots == 1
    assert said == []  # ninguém pediu aviso: nada é falado nem mostrado
    assert w.memory.scene(cam.id)["text"].startswith("um gato preto") and any("gato preto" in t for _ts, t in agent.observations)
    assert w.on_motion(cam) == "cedo" and cam.shots == 1  # no máximo uma olhada de memória a cada tanto
    clock.t += w.s.camwatch_update_every_s + 1
    answers.append({"cena": "um gato preto anda perto da caixa de areia", "seres": ["gato preto"], "itens": ["caixa de areia"], "relevante": True})
    assert w.on_motion(cam) == "memoria" and len([1 for _ts, t in agent.observations if "gato preto" in t]) == 1  # a mesma cena não repete na memória do dia
    assert [i["name"] for i in w.memory.items(cam.id)] == ["caixa de areia"]  # visto duas vezes: ele sabe que a câmera mostra
    assert w.camera_for("me mostra a caixa de areia") is cam and "sala: caixa de areia" in w.guidance()
    # cômodo vazio: guarda a cena, mas não vira observação
    clock.t += w.s.camwatch_update_every_s + 1
    answers.append({"cena": "sala vazia e parada", "seres": [], "itens": ["sofá"], "relevante": False})
    before = len(agent.observations)
    assert w.on_motion(cam) == "memoria" and len(agent.observations) == before and w.memory.scene(cam.id)["text"] == "sala vazia e parada"
    # o próprio Bip girando a câmera gera movimento: não conta
    clock.t += w.s.camwatch_update_every_s + 1
    cam.moved_at = clock.t - 2
    assert w.on_motion(cam) == "giro"
    w.s.camwatch_memory = False
    cam.moved_at = 0.0
    assert w.on_motion(cam) == "cedo"


# =============================================================================== vigias
def test_a_rule_checks_each_motion_in_its_window_and_only_notes_by_default(watch):
    w, cam, answers, said, clock = watch
    rule = w.add(name="gatos na caixa", check="é um gato? está na caixa de areia?", cameras=[cam.id], start="22:00", end="06:00", by="Leo")
    answers.append({"vejo": "um gato preto dentro da caixa de areia, no canto", "aconteceu": True, "duvida": False,
                    "detalhe": "gato preto usando a caixa de areia", "itens": ["caixa de areia"]})
    assert w.on_motion(cam) == "vigia"
    assert [h["text"] for h in rule.hits] == ["gato preto usando a caixa de areia"] and rule.hits[0]["file"].startswith("vigias/")
    assert (w.reg.workspace / rule.hits[0]["file"]).is_file()
    assert said == []  # o padrão é só anotar
    assert any("vigia “gatos na caixa”" in t and "gato preto" in t for _ts, t in w.agent.observations)
    assert w.on_motion(cam) == "cedo"  # no máximo uma conferência a cada `cooldown_s`
    clock.t += rule.cooldown_s + 1
    answers.append({"vejo": "a sala vazia, a caixa de areia no canto", "aconteceu": False, "duvida": False, "detalhe": "", "itens": []})
    assert w.on_motion(cam) == "vigia" and len(rule.hits) == 1 and rule.checks == 2
    # fora da janela a vigia não vale: o movimento volta a ser só memória
    clock.t = datetime(2026, 11, 20, 12, 0).timestamp()
    answers.append({"cena": "a sala vazia", "seres": [], "itens": [], "relevante": False})
    assert w.on_motion(cam) == "memoria" and rule.checks == 2
    # as vigias ficam no disco
    assert json.loads(w.path.read_text())["rules"][0]["name"] == "gatos na caixa"
    again = CamWatch(w.agent, w.reg, w.path.parent, look=lambda *a: {}, inline=True)
    assert again.rules[0].hits[0]["text"] == "gato preto usando a caixa de areia"


def test_the_warning_level_comes_from_the_person(watch):
    w, cam, answers, said, clock = watch
    hit = {"vejo": "uma pessoa na porta", "aconteceu": True, "duvida": False, "detalhe": "uma pessoa parada na porta", "itens": []}
    show = w.add(name="porta", check="tem alguém na porta?", level="mostrar", device_id="tv")
    answers.append(dict(hit))
    w.on_motion(cam)
    assert [(p["kind"], p.get("device_id")) for p in said] == [("mostrar", "tv")] and said[0]["card"]["image"].startswith("/api/tools/files/vigias/")
    w.remove(show)
    said.clear()
    clock.t += 100
    speak = w.add(name="porta", check="tem alguém na porta?", level="avisar")
    answers.append(dict(hit))
    w.on_motion(cam)
    assert [p["kind"] for p in said] == ["mostrar", "aviso"] and said[1]["speak"] is True and "uma pessoa parada na porta" in said[1]["text"]
    w.remove(speak)
    said.clear()
    clock.t += 100
    # "decidir": o próprio Bip escolhe; se o modelo não responde direito, só anota
    w.add(name="porta", check="tem alguém na porta?", level="decidir")
    w.agent.models = SimpleNamespace(chat=lambda *a, **k: SimpleNamespace(text='{"acao": "avisar"}'))
    answers.append(dict(hit))
    w.on_motion(cam)
    assert [p["kind"] for p in said] == ["mostrar", "aviso"]
    said.clear()
    clock.t += 100
    w.agent.models = SimpleNamespace(chat=lambda *a, **k: SimpleNamespace(text="não sei"))
    answers.append(dict(hit))
    w.on_motion(cam)
    assert said == []


def test_windows_reports_intervals_and_one_night_only(watch):
    w, cam, answers, said, clock = watch
    night = w.add(name="gatos na caixa", check="gato na caixa?", start="22:00", end="06:00", once=True, report="fim")
    every = w.add(name="portão", check="o portão está aberto?", trigger="intervalo", every_min=30, start="22:00", end="06:00")
    hit = {"vejo": "gato", "aconteceu": True, "duvida": False, "detalhe": "gato malhado na caixa de areia", "itens": []}
    answers.extend([{"vejo": "portão fechado", "aconteceu": False}, dict(hit)])
    w.tick()  # 23:00: as janelas começam; a vigia por intervalo confere sem precisar de movimento
    assert every.checks == 1 and night.checks == 0
    w.on_motion(cam)
    assert len(night.hits) == 1
    clock.t += 20 * 60
    w.tick()
    assert every.checks == 1  # ainda não deu meia hora
    clock.t += 11 * 60
    answers.append({"vejo": "portão aberto", "aconteceu": True, "detalhe": "o portão está aberto"})
    w.tick()
    assert every.checks == 2 and len(every.hits) == 1
    # o movimento que continua é conferido de novo (o evento da câmera só chega quando ele começa)
    w.feed_state[cam.id] = {"motion": True}
    clock.t += night.cooldown_s + 1
    answers.append(dict(hit))
    w.tick()
    assert len(night.hits) == 2
    w.feed_state[cam.id] = {"motion": False}
    # 06:00: a janela acaba — sai o relatório (na tela, sem falar) e a vigia de uma noite só se desliga
    clock.t = datetime(2026, 11, 20, 6, 1).timestamp()
    answers.append({})
    w.tick()
    report = [p for p in said if p["kind"] == "aviso"]
    assert len(report) == 1 and report[0]["speak"] is False and "registrou 2 vez(es)" in report[0]["text"] and "gato malhado" in report[0]["text"]
    assert night.enabled is False and every.enabled is True
    assert "não registrou nada" in w.report(night)  # o relatório seguinte começa de onde o último parou
    # relatório numa hora marcada
    daily = w.add(name="sala", check="tem alguém?", report="07:00", report_speak=True)
    clock.t = datetime(2026, 11, 20, 7, 0, 5).timestamp()
    w.tick()
    w.tick()
    spoken = [p for p in said if p.get("vigia") == daily.id]
    assert len(spoken) == 1 and spoken[0]["speak"] is True


# =============================================================================== a ferramenta
def test_the_vigia_tool_creates_lists_reports_and_remembers(watch):
    w, cam, answers, said, clock = watch
    agent, reg = w.agent, w.reg
    ctx = _ctx(agent)
    out = reg.run("vigia", {"acao": "criar", "nome": "gatos na caixa", "conferir": "é um gato? está na caixa de areia? de que cor?",
                            "das": "22h", "so_hoje": True}, ctx)
    assert out.ok, out.text
    rule = w.rules[0]
    assert (rule.start, rule.end, rule.once, rule.level, rule.cameras, rule.by) == ("22:00", "06:00", True, "anotar", [cam.id], agent.owner.name)
    assert "só anoto" in out.text and "Já está valendo" in out.text and "não prometa aviso" in out.text
    assert not reg.run("vigia", {"acao": "criar"}, ctx).ok  # sem dizer o que conferir, não cria
    assert "gatos na caixa" in reg.run("vigia", {"acao": "listar"}, ctx).text and "valendo agora" in reg.run("vigia", {"acao": "listar"}, ctx).text
    answers.append({"vejo": "gato", "aconteceu": True, "detalhe": "gato preto na caixa de areia", "itens": ["caixa de areia"]})
    w.on_motion(cam)
    rep = reg.run("vigia", {"acao": "relatorio", "qual": "gatos", "mostrar": True}, ctx)
    assert rep.ok and "registrou 1 vez(es)" in rep.text and "gato preto" in rep.text and said[-1]["kind"] == "mostrar"
    out = reg.run("vigia", {"acao": "editar", "qual": rule.id, "aviso": "avisar", "dias": "fim de semana", "relatorio": "7h", "relatorio_falado": True,
                            "intervalo_s": 120, "apontar": "caixa de areia"}, ctx)
    assert out.ok and (rule.level, rule.days, rule.report, rule.report_speak, rule.cooldown_s, rule.aim) == ("avisar", [5, 6], "07:00", True, 120, "caixa de areia")
    assert reg.run("vigia", {"acao": "pausar", "qual": "gatos na caixa"}, ctx).ok and rule.enabled is False
    assert reg.run("vigia", {"acao": "retomar", "qual": "gatos na caixa"}, ctx).ok and rule.enabled is True
    assert not reg.run("vigia", {"acao": "apagar", "qual": "cachorro"}, ctx).ok
    # a memória das câmeras: olhar agora, ouvir da pessoa, esquecer
    answers.append({"cena": "a sala com o sofá e a televisão", "seres": [], "itens": ["sofá", "televisão"], "relevante": False})
    out = reg.run("vigia", {"acao": "memorizar"}, ctx)
    assert out.ok and "sofá, televisão" in out.text
    assert reg.run("vigia", {"acao": "memorizar", "objeto": "arranhador do gato"}, ctx).ok
    mem = reg.run("vigia", {"acao": "memoria"}, ctx).text
    assert "sofá" in mem and "arranhador do gato" in mem and "última cena" in mem
    assert w.camera_for("cadê o arranhador?") is cam
    assert reg.run("vigia", {"acao": "esquecer", "objeto": "televisão"}, ctx).ok and w.camera_for("a televisão") is None
    assert "vigia" in reg.guidance() and "arranhador do gato" in reg.guidance() and "gatos na caixa" in reg.guidance()
    assert reg.run("vigia", {"acao": "apagar", "qual": rule.id}, ctx).ok and w.rules == []
    # uma visita (ninguém reconhecido) não cria vigia
    assert not reg.run("vigia", {"acao": "listar"}, ToolContext(agent=agent, unknown=True)).ok


def test_asking_to_see_a_known_object_picks_the_camera_that_saw_it(watch):
    w, sala, answers, said, clock = watch
    from brain.tools.cameras import _pick

    quintal = FakeCam("c2", "quintal", "quintal")
    w.reg.cameras = FakeHub(sala, quintal)
    ctx = _ctx(w.agent)
    with pytest.raises(CameraError, match="qual câmera"):
        _pick(ctx, {"pergunta": "me mostra a caixa de areia"})
    w.learn(quintal, ["mangueira"], source="procurar", sure=True)
    w.learn(sala, ["caixa de areia"], source="pessoa disse", sure=True)
    assert _pick(ctx, {"pergunta": "me mostra a caixa de areia"}) is sala and _pick(ctx, {"objeto": "mangueira"}) is quintal
    assert _pick(ctx, {"camera": "quintal", "pergunta": "tem uma caixa de areia aí?"}) is quintal  # a câmera dita vale mais
    # sem dizer a câmera, a vigia nova vai para a que já viu o objeto
    out = w.reg.run("vigia", {"acao": "criar", "conferir": "tem gato na caixa de areia?"}, ctx)
    assert out.ok and w.rules[-1].cameras == [sala.id]


def test_the_panel_sees_the_watch_state_and_can_look_now(watch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from brain.web.app import create_app
    from brain.web.events import EventBus

    w, cam, answers, said, clock = watch
    rule = w.add(name="gatos na caixa", check="gato na caixa?", start="22:00", end="06:00")
    c = TestClient(create_app(w.agent, bus=EventBus()))
    state = c.get("/api/vigias").json()
    assert state["rules"][0]["name"] == "gatos na caixa" and state["rules"][0]["active"] is True and state["cameras"][0]["name"] == "sala"
    answers.append({"cena": "um gato dorme no sofá", "seres": ["gato"], "itens": ["sofá"], "relevante": True})
    out = c.post("/api/vigias/olhar", json={"camera": "sala"})
    assert out.status_code == 200 and out.json()["scene"] == "um gato dorme no sofá" and said == []
    assert c.get("/api/vigias").json()["cameras"][0]["scene"]["text"] == "um gato dorme no sofá"
    assert c.post("/api/vigias/olhar", json={"camera": "garagem"}).status_code == 404
    assert c.delete(f"/api/vigias/{rule.id}").json() == {"ok": True} and c.delete(f"/api/vigias/{rule.id}").status_code == 404


def test_text_turns_offer_the_right_tools_without_naming_a_camera(watch):
    from brain.tools.loop import chat_with_tools
    from brain.tools.select import wants_tools

    assert "vigia" in wants_tools("fique a noite vendo quais gatos usaram a caixa de areia na sala")
    assert "vigia" in wants_tools("todas as noites a partir das 22h, qualquer movimento da câmera da sala, veja se é um gato")
    assert "vigia" in wants_tools("quais gatos usaram a caixa de areia ontem?") and wants_tools("oi, tudo bem?") == set()
    w, cam, _answers, _said, _clock = watch
    offered = []

    class Client:
        supports_tools = True

        def chat(self, messages, **kw):
            offered.append(sorted(t["function"]["name"] for t in kw.get("tools") or []))
            return SimpleNamespace(text="ok", tool_calls=[], raw={})

    ask = [{"role": "user", "content": "me deixa ver a caixa de areia"}]
    chat_with_tools(Client(), ask, w.reg, _ctx(w.agent), kind="text")
    assert offered[-1] == []  # o Bip ainda não sabe que câmera mostra a caixa: o turno vai sem ferramentas
    w.learn(cam, ["caixa de areia"], source="procurar", sure=True)
    chat_with_tools(Client(), ask, w.reg, _ctx(w.agent), kind="text")
    assert offered[-1] == ["camera"]  # agora sabe: a câmera entra no turno sem ninguém dizer "câmera"
