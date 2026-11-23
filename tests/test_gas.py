"""Sensor de gás (MQ num ESP8266, pelo Wi‑Fi): os pacotes UDP do firmware e o que o Bip faz com eles."""

import json
import socket
import time

import pytest

from brain.body import GasLink
from brain.body.gas import parse_packet

cv2 = pytest.importorskip("cv2")

from brain.core.agent import Agent  # noqa: E402
from brain.llm.client import FakeChatClient  # noqa: E402
from brain.router.classifier import Router  # noqa: E402
from brain.sim.camera import FakeCamera  # noqa: E402
from brain.sim.gas_alarm import ALARM_LINES, CLEAR_LINES, LOST_LINE, REPEAT_LINES  # noqa: E402
from brain.sim.perception import Perception  # noqa: E402
from brain.sim.run import Simulator  # noqa: E402
from brain.sim.voice import Speech  # noqa: E402


def packet(estado="ok", *, sid="a1b2c3", local="cozinha", raw=120, base=95, limiar=173, fw="bip-gas/0.1") -> bytes:
    return json.dumps({"fw": fw, "id": sid, "local": local, "estado": estado, "raw": raw, "base": base, "limiar": limiar, "up": 400}).encode()


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _wait(cond, timeout=3.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return True
        time.sleep(0.01)
    return False


# ---------------------------------------------------------------- os pacotes


def test_parse_packet():
    assert parse_packet(packet("gas", raw=400)) == {"id": "a1b2c3", "local": "cozinha", "estado": "gas", "raw": 400, "base": 95, "limiar": 173, "up": 400}
    for other in (b"", b"oi", b"[1,2]", packet(fw="bip-face/1.0"), packet("pegando fogo"), b'{"fw":"bip-gas/0.1"}', b"\xff\xfe"):
        assert parse_packet(other) is None


def test_state_changes_become_events_and_repeats_do_not():
    link = GasLink(start=False)
    link.feed(packet("aquecendo", limiar=0), "192.168.0.57")
    link.feed(packet("aquecendo", limiar=0), "192.168.0.57")
    link.feed(packet("ok"), "192.168.0.57")
    link.feed(packet("ok", raw=130), "192.168.0.57")
    link.feed(packet("gas", raw=420), "192.168.0.57")
    evs = link.events()
    assert [(e["ev"], e.get("estado"), e.get("antes")) for e in evs] == [
        ("conectado", None, None), ("estado", "aquecendo", None), ("estado", "ok", "aquecendo"), ("estado", "gas", "ok")]
    assert evs[0]["ip"] == "192.168.0.57" and evs[-1]["raw"] == 420
    assert link.events() == []
    st = link.status()["sensors"]
    assert len(st) == 1 and st[0]["estado"] == "gas" and st[0]["local"] == "cozinha" and st[0]["online"]


def test_only_the_home_network_is_heard():
    link = GasLink(start=False)
    link.feed(packet("gas"), "8.8.8.8")
    assert link.events() == [] and link.sensors == {}


def test_a_silent_sensor_is_reported_and_comes_back():
    clock = Clock()
    link = GasLink(start=False, clock=clock)
    link.feed(packet("gas"), "192.168.0.57")
    link.events()
    clock.t += GasLink.SILENT_S - 1
    link.check_silence()
    assert link.events() == []
    clock.t += 2
    link.check_silence()
    link.check_silence()
    assert [e["ev"] for e in link.events()] == ["sumiu"]
    assert not link.status()["sensors"][0]["online"]
    link.feed(packet("gas"), "192.168.0.57")  # voltou ainda com gás: o estado vale de novo
    assert [(e["ev"], e.get("estado")) for e in link.events()] == [("conectado", None), ("estado", "gas")]


def test_two_sensors_are_told_apart():
    link = GasLink(start=False)
    link.feed(packet("ok", sid="aaa", local="cozinha"), "192.168.0.57")
    link.feed(packet("gas", sid="bbb", local="garagem"), "192.168.0.58")
    assert [(e["id"], e.get("estado")) for e in link.events() if e["ev"] == "estado"] == [("aaa", "ok"), ("bbb", "gas")]


def test_hears_a_real_udp_packet():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    link = GasLink(port)
    try:
        assert _wait(lambda: link.listening)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as tx:
            tx.sendto(packet("gas", raw=500), ("127.0.0.1", port))
        got: list[dict] = []
        assert _wait(lambda: got.extend(link.events()) or len(got) >= 2)
        assert [e["ev"] for e in got] == ["conectado", "estado"] and got[1]["estado"] == "gas"
    finally:
        link.close()
    assert not link.listening


def test_checked_readings_from_the_boards_enter_by_feed_packet():
    link = GasLink(start=False)
    p = {"id": "5ce522750714", "local": "cozinha", "estado": "ok", "raw": 212, "base": 198, "limiar": 317, "up": 61}
    link.feed_packet(p, "192.168.68.57")
    link.feed_packet({**p, "estado": "gas", "raw": 420}, "192.168.68.57")
    assert p["id"] == "5ce522750714"  # o dicionário de quem chamou fica como estava
    evs = link.events()
    assert [(e["ev"], e.get("estado"), e.get("antes")) for e in evs] == [("conectado", None, None), ("estado", "ok", None), ("estado", "gas", "ok")]
    assert all(e["id"] == "5ce522750714" and e["local"] == "cozinha" for e in evs)
    link.feed(packet("ok"), "192.168.0.57")  # o firmware antigo continua entrando pelo mesmo caminho
    assert [s["id"] for s in link.status()["sensors"]] == ["5ce522750714", "a1b2c3"]


def test_a_forgotten_sensor_leaves_without_an_event():
    clock = Clock()
    link = GasLink(start=False, clock=clock)
    link.feed(packet("ok"), "192.168.0.57")
    link.events()
    link.forget("a1b2c3")
    link.forget("a1b2c3")
    link.forget("nunca-existiu")
    clock.t += GasLink.SILENT_S + 5
    link.check_silence()
    assert link.sensors == {} and link.status()["sensors"] == [] and link.events() == []


def test_a_board_that_never_showed_up_is_reported_as_gone():
    link = GasLink(start=False)
    link.report_missing("5ce522750714", "cozinha")
    assert link.events() == [{"ev": "sumiu", "id": "5ce522750714", "local": "cozinha"}] and link.sensors == {}


def test_two_threads_can_feed_the_same_link():
    import threading

    link = GasLink(start=False)
    p = {"id": "5ce522750714", "local": "cozinha", "estado": "ok", "raw": 212, "base": 198, "limiar": 317, "up": 61}
    link._lock.acquire()  # alguém está mexendo nos sensores: quem chega espera
    try:
        t = threading.Thread(target=link.feed_packet, args=(p, "192.168.68.57"), daemon=True)
        t.start()
        time.sleep(0.1)
        assert t.is_alive() and link.sensors == {}
    finally:
        link._lock.release()
    t.join(timeout=2.0)
    assert not t.is_alive() and "5ce522750714" in link.sensors

    errors: list[BaseException] = []

    def hammer(prefix: str) -> None:
        try:
            for i in range(300):
                link.feed_packet({**p, "id": f"{prefix}{i % 40}"}, "192.168.68.57")
                link.forget(f"{prefix}{(i + 20) % 40}")
                link.status()
                link.check_silence()
        except BaseException as exc:  # noqa: BLE001 — o teste quer ver qualquer erro da outra thread
            errors.append(exc)

    threads = [threading.Thread(target=hammer, args=(prefix,), daemon=True) for prefix in ("a", "b")]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=10.0)
    assert errors == [] and not any(th.is_alive() for th in threads)


# ---------------------------------------------------------------- o Bip reagindo


class FakeTTS:
    name = "fake-tts"

    def __init__(self):
        self.spoken = []

    def speak(self, text):
        self.spoken.append(text)
        return Speech(None, text)


class FakeBus:
    def __init__(self):
        self.events = []

    def publish(self, kind, data=None, *, keep=True):
        self.events.append((kind, data))


class StubEngine:
    recognizes = True

    def detect(self, frame):
        return []


@pytest.fixture
def bip(settings, store, embedder):
    router = Router(settings)
    router.load()
    agent = Agent(settings, store, embedder, FakeChatClient(queue=["[feliz] oi"]), None, router, session_id="sim")
    tts = FakeTTS()
    sim = Simulator(agent, Perception(StubEngine()), FakeCamera(), settings, window=None, tts=tts, describe_unknown=False)
    sim.events = FakeBus()
    sim.enable_body(None)
    clock = Clock()
    sim.gas.clock = clock
    sim.gas.hold_s, sim.gas.repeat_s = 10.0, 30.0
    link = GasLink(start=False, clock=clock)
    sim.enable_gas(link)
    yield sim, tts, clock, link
    sim.loop.stop(timeout=1.0)


def _fmt(lines, onde):
    return [line.format(onde=onde) for line in lines]


def test_gas_turns_red_speaks_and_repeats_until_the_air_clears(bip):
    sim, tts, clock, link = bip
    link.feed(packet("ok"), "192.168.0.57")
    sim.gas.tick()
    assert not sim.gas.active and tts.spoken == []

    link.feed(packet("gas", raw=420), "192.168.0.57")
    sim.gas.tick()
    assert sim.gas.active and sim.state.expression == "alerta" and sim.body.emotion == "alerta"
    assert tts.spoken[-1] in _fmt(ALARM_LINES, "na cozinha") and len(tts.spoken) == 1
    alarm = [d for k, d in sim.events.events if k == "anuncio"][-1]
    assert alarm["kind"] == "alarme" and alarm["broadcast"] and alarm["expression"] == "alerta"
    assert ("gas", {"kind": "estado", "id": "a1b2c3", "local": "cozinha", "estado": "gas", "raw": 420, "limiar": 173, "alarme": True}) in sim.events.events
    assert any("gás na cozinha" in text for _, text in sim.agent.observations)

    sim.state.expression = "feliz"  # uma resposta da conversa no meio do alarme
    clock.t += 5
    sim.gas.tick()
    assert sim.state.expression == "alerta" and len(tts.spoken) == 1  # o vermelho volta; ainda não é hora de repetir
    clock.t += 26
    sim.gas.tick()
    assert tts.spoken[-1] in _fmt(REPEAT_LINES, "na cozinha") and len(tts.spoken) == 2

    link.feed(packet("ok"), "192.168.0.57")
    sim.gas.tick()
    assert not sim.gas.active and sim.state.expression == "feliz"
    assert tts.spoken[-1] in _fmt(CLEAR_LINES, "na cozinha") and len(tts.spoken) == 3
    assert ("gas", {"kind": "fim", "alarme": False}) in sim.events.events
    clock.t += 120
    sim.gas.tick()
    assert len(tts.spoken) == 3 and sim.gas.alarms == 1


def test_sensor_lost_in_the_middle_of_the_alarm(bip):
    sim, tts, clock, link = bip
    link.feed(packet("gas"), "192.168.0.57")
    sim.gas.tick()
    clock.t += GasLink.SILENT_S + 1
    link.check_silence()
    sim.gas.tick()
    assert sim.gas.active and not sim.gas.leaking  # o vermelho ainda fica um pouco
    clock.t += 11
    sim.gas.tick()
    assert not sim.gas.active and sim.state.expression == "neutro"
    assert _wait(lambda: sim.loop.has_ready)
    sim.loop.deliver_ready(True, max_items=1)
    assert tts.spoken[-1] == LOST_LINE.format(onde="na cozinha")
    # caindo e voltando toda hora (Wi‑Fi ruim), ele não repete o aviso
    link.feed(packet("ok"), "192.168.0.57")
    clock.t += GasLink.SILENT_S + 1
    link.check_silence()
    sim.gas.tick()
    time.sleep(0.2)
    sim.loop.deliver_ready(True, max_items=1)
    assert tts.spoken.count(LOST_LINE.format(onde="na cozinha")) == 1


def test_registered_gas_board_that_never_appeared_is_announced(bip):
    sim, tts, clock, link = bip
    link.report_missing("5ce522750714", "cozinha")
    sim.gas.tick()
    assert not sim.gas.active
    assert ("gas", {"kind": "sumiu", "id": "5ce522750714", "local": "cozinha", "estado": None, "raw": None, "limiar": None, "alarme": False}) in sim.events.events
    assert _wait(lambda: sim.loop.has_ready)
    sim.loop.deliver_ready(True, max_items=1)
    assert tts.spoken[-1] == LOST_LINE.format(onde="na cozinha")
    link.forget("5ce522750714")  # esquecida depois: nada quebra, nada mais é dito
    sim.gas.tick()
    assert len(tts.spoken) == 1


def test_gas_command_simulates_and_reports(bip):
    sim, tts, clock, link = bip
    assert "nenhum sensor apareceu ainda" not in sim.gas.command("")  # sem thread, ele não está ouvindo a rede
    link.listening = True
    assert "nenhum sensor apareceu ainda" in sim.gas.command("")
    link.feed(packet("ok", local="area"), "192.168.0.57")
    sim.gas.tick()
    assert "na área de serviço: ok (leitura 120, base 95, alarme acima de 173; 192.168.0.57)" in sim.gas.command("")
    assert sim.handle_command("/gas alarme garagem") is True
    assert sim.gas.active and tts.spoken[-1] in _fmt(ALARM_LINES, "na garagem")
    assert "ALARME (na garagem)" in sim.gas.command("")
    sim.handle_command("/gas limpo garagem")
    assert not sim.gas.active and tts.spoken[-1] in _fmt(CLEAR_LINES, "na garagem")
    sim.handle_command("/gas alarme")
    sim.handle_command("/gas parar")
    assert not sim.gas.active and sim.state.expression == "neutro"


def test_forgetting_a_sensor_in_alarm_ends_the_alarm(bip):
    sim, tts, clock, link = bip
    link.feed(packet("gas", raw=420), "192.168.0.57")
    sim.gas.tick()
    assert sim.gas.active and len(tts.spoken) == 1
    link.forget("a1b2c3")  # a placa saiu do cadastro com o alarme ligado
    sim.gas.tick()
    assert sim.gas.leaking == {} and link.sensors == {}
    clock.t += 3600
    sim.gas.tick()
    assert not sim.gas.active and len(tts.spoken) == 1  # não repete "o gás continua" para sempre, nem fala de sensor perdido


def test_text_from_the_network_is_made_safe_for_the_screen():
    import json

    link = GasLink(start=False)
    link.feed(b'{"fw":"bip-gas/0.1","id":"\\ud800x","local":"co\\udfffzinha","estado":"ok"}', "192.168.0.57")
    json.dumps(link.status(), ensure_ascii=False).encode("utf-8")  # um surrogate solto derrubava a resposta da tela
    assert link.status()["sensors"][0]["id"] == "x" and link.status()["sensors"][0]["local"] == "cozinha"
