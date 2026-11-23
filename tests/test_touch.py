"""Toque no metal (porta, cerca): a placa de toque pela USB e o que o Bip faz com toque rápido e contínuo."""

import threading
import time

import pytest

from brain.body import TouchLink
from brain.body.touch import parse_line
from brain.core.visual_expression import visual_expression
from brain.profile import Profile

cv2 = pytest.importorskip("cv2")

from brain.core.agent import Agent  # noqa: E402
from brain.llm.client import FakeChatClient  # noqa: E402
from brain.router.classifier import Router  # noqa: E402
from brain.sim.camera import FakeCamera  # noqa: E402
from brain.sim.face_window import STYLE  # noqa: E402
from brain.sim.perception import Perception  # noqa: E402
from brain.sim.run import Simulator  # noqa: E402
from brain.sim.touch_alarm import ALARM_LINES, QUICK_LINES  # noqa: E402
from brain.sim.voice import Speech  # noqa: E402


class FakeTouchBoard:
    """Imita a serial do firmware toque-metal: valores 10×/s e eventos CSV."""

    def __init__(self, lines=("V,100,porta,16200,16200,16200,0", "V,100,cerca,16000,16000,16000,0")):
        self.out = bytearray(("\n".join(lines) + "\n").encode())
        self.closed = False
        self.lock = threading.Lock()

    def emit(self, *lines):
        with self.lock:
            self.out += ("\n".join(lines) + "\n").encode()

    def read(self, n):
        if self.closed:
            raise OSError("cabo puxado")
        time.sleep(0.005)
        with self.lock:
            chunk, self.out[:] = bytes(self.out[:n]), self.out[n:]
        return chunk

    def write(self, data):
        return len(data)

    def close(self):
        self.closed = True


class FakeFace:
    port_cfg = "auto"
    port = None

    def __init__(self):
        self.exclude: set[str] = set()
        self.rejected: set[str] = set()

    def rejected_ports(self):
        return set(self.rejected)


def _wait(cond, timeout=2.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return True
        time.sleep(0.01)
    return False


def _kinds(link, n, timeout=2.0):
    got: list[dict] = []
    _wait(lambda: got.extend(link.events()) or len(got) >= n, timeout)
    return got


def test_parse_line():
    assert parse_line("E,1200,porta,toque,245.5") == {"ev": "toque", "canal": "porta", "pico": 245.5}
    assert parse_line("E,1500,cerca,rapido,420") == {"ev": "rapido", "canal": "cerca", "ms": 420}
    assert parse_line("E,3200,porta,continuo,2000") == {"ev": "continuo", "canal": "porta", "ms": 2000}
    assert parse_line("E,9000,porta,solto,7800,512.3") == {"ev": "solto", "canal": "porta", "ms": 7800, "pico": 512.3}
    for other in ("V,100,porta,1,2,3,0", "I,toque-metal pronto", "E,1,porta,toque,abc", '{"ev":"hello"}', ""):
        assert parse_line(other) is None


def test_finds_the_touch_board_and_reads_events():
    boards = {"/dev/cu.usbmodem1": None, "/dev/cu.usbmodem2": FakeTouchBoard()}

    class JsonBoard(FakeTouchBoard):  # o rosto (ou os servos): fala JSON, nunca é a placa de toque
        def __init__(self):
            super().__init__(lines=('{"ev":"hello","fw":"bip-face/1.0"}',))

    boards["/dev/cu.usbmodem1"] = JsonBoard()
    opened = []

    def opener(port, baud):
        opened.append(port)
        return boards[port]

    link = TouchLink("auto", opener=opener, ports=lambda: sorted(boards), probe_s=0.3, scan_s=0.05)
    try:
        assert _wait(lambda: link.connected)
        assert link.port == "/dev/cu.usbmodem2"
        assert boards["/dev/cu.usbmodem1"].closed and "/dev/cu.usbmodem1" in link._rejected  # noqa: SLF001
        board = boards["/dev/cu.usbmodem2"]
        board.emit("E,1000,porta,toque,300.0", "E,3000,porta,continuo,2000")
        evs = _kinds(link, 3)
        assert [e["ev"] for e in evs] == ["conectado", "toque", "continuo"]
        assert link.status()["touching"] == ["porta"]
        board.emit("E,5000,porta,solto,4000,410.0", "E,6000,cerca,toque,90.0", "E,6400,cerca,rapido,400", "E,6400,cerca,solto,400,95.0")
        assert [e["ev"] for e in _kinds(link, 4)] == ["solto", "toque", "rapido", "solto"]
        assert link.status()["touching"] == []
        assert opened.count("/dev/cu.usbmodem1") == 1  # quem fala JSON não é aberto de novo
    finally:
        link.close()


def test_waits_for_the_face_to_give_up_on_a_port_and_then_claims_it():
    board = FakeTouchBoard()
    face = FakeFace()
    opened = []

    def opener(port, baud):
        opened.append(port)
        return board

    link = TouchLink("auto", opener=opener, ports=lambda: ["/dev/cu.usbmodem9"], face=face, probe_s=0.3, scan_s=0.05)
    try:
        time.sleep(0.2)
        assert opened == []  # o rosto ainda não decidiu: abrir agora poderia reiniciar a tela
        face.rejected.add("/dev/cu.usbmodem9")
        assert _wait(lambda: link.connected)
        assert "/dev/cu.usbmodem9" in face.exclude  # o rosto não abre mais esta porta
    finally:
        link.close()


def test_cable_pulled_while_touching_ends_the_touch():
    board = FakeTouchBoard()
    link = TouchLink("/dev/cu.usbmodem3", opener=lambda p, b: board, probe_s=0.3, scan_s=0.05)
    try:
        assert _wait(lambda: link.connected)
        board.emit("E,1000,porta,toque,300.0", "E,3000,porta,continuo,2000")
        _kinds(link, 3)
        board.closed = True
        evs = _kinds(link, 2)
        assert {"ev": "solto", "canal": "porta", "ms": 0, "queda": True} in evs
        assert any(e["ev"] == "desconectado" for e in evs)
    finally:
        link.close()


def test_alerta_is_the_red_face_everywhere():
    assert visual_expression("alerta", Profile()) == "alerta"
    assert visual_expression("alerta", Profile().merge({"humanity": 5})) == "alerta"
    assert STYLE["alerta"]["color"] != STYLE["neutro"].get("color")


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


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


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
    sim.touch.clock = clock
    sim.touch.hold_s = 10.0
    yield sim, tts, clock
    sim.loop.stop(timeout=1.0)


def test_quick_touch_warns_once(bip):
    sim, tts, clock = bip
    sim.touch.handle({"ev": "rapido", "canal": "porta", "ms": 400})
    assert sim.drain(3.0, include_background=True)
    assert len(tts.spoken) == 1 and tts.spoken[0] in [q.format(onde="na porta") for q in QUICK_LINES]
    assert sim.state.expression == "surpreso" and not sim.touch.active
    clock.t += 2  # outro toque logo depois: o mesmo aviso não se repete
    sim.touch.handle({"ev": "rapido", "canal": "porta", "ms": 300})
    assert sim.drain(1.0, include_background=True) and len(tts.spoken) == 1
    assert any("encostou rapidinho na porta" in text for _, text in sim.agent.observations)
    assert ("anuncio", {"kind": "aviso", "text": tts.spoken[0], "speak": False, "broadcast": True, "expression": "surpreso"}) in sim.events.events


def test_continuous_touch_turns_red_and_says_it_will_ring_the_alarms(bip):
    sim, tts, clock = bip
    sim.touch.handle({"ev": "toque", "canal": "porta"})
    sim.touch.handle({"ev": "continuo", "canal": "porta", "ms": 2000})
    assert sim.state.expression == "alerta" and sim.body.emotion == "alerta"  # na hora, sem esperar o event loop
    assert len(tts.spoken) == 1 and tts.spoken[0] in [a.format(onde="na porta") for a in ALARM_LINES]
    assert "alarmes" in tts.spoken[0]
    assert any(k == "anuncio" and d["kind"] == "alarme" and d["expression"] == "alerta" for k, d in sim.events.events)
    sim.touch.handle({"ev": "rapido", "canal": "porta", "ms": 300})  # em alarme, toque rápido não fala nada
    assert sim.drain(1.0, include_background=True) and len(tts.spoken) == 1
    sim.state.expression = "feliz"  # uma resposta da conversa no meio do alarme
    sim.touch.tick()
    assert sim.state.expression == "alerta"
    sim.touch.handle({"ev": "solto", "canal": "porta", "ms": 5000})
    clock.t += 5
    sim.touch.tick()
    assert sim.state.expression == "alerta"  # ainda vermelho por um tempo depois que soltam
    clock.t += 6
    sim.touch.tick()
    assert sim.state.expression == "neutro" and sim.body.emotion == "neutro" and not sim.touch.active


def test_toque_command_simulates_and_reports(bip):
    sim, tts, clock = bip
    assert "placa desligada" in sim.touch.command("")
    sim.handle_command("/toque continuo cerca")
    assert sim.state.expression == "alerta" and "na cerca" in tts.spoken[-1]
    assert "ALARME (cerca segurando)" in sim.touch.command("")
    sim.touch.command("parar")
    assert sim.state.expression == "neutro"


# ---------------------------------------------------------------- portas: a sonda marcada e a vez do rosto


def test_probe_marks_the_port_and_skips_an_excluded_one():
    board = FakeTouchBoard(lines=('{"ev":"hello","fw":"bip-face/1.0"}',))
    seen, opened = [], []

    def opener(port, baud):
        opened.append(port)
        seen.append(link.probing)
        return board

    link = TouchLink("auto", opener=opener, ports=lambda: ["/dev/cu.usbmodem1"], probe_s=0.2, start=False)
    assert link.probing is None
    assert link._probe("/dev/cu.usbmodem1") is None  # noqa: SLF001
    assert seen == ["/dev/cu.usbmodem1"] and link.probing is None and "/dev/cu.usbmodem1" in link._rejected  # noqa: SLF001
    link.exclude.add("/dev/cu.usbmodem2")  # reservada no meio da varredura: não abre, não rejeita, não põe na espera
    assert link._probe("/dev/cu.usbmodem2") is None and link.probing is None  # noqa: SLF001
    assert opened == ["/dev/cu.usbmodem1"] and "/dev/cu.usbmodem2" not in link._rejected and "/dev/cu.usbmodem2" not in link._retry_at  # noqa: SLF001
    good = TouchLink("auto", opener=lambda p, b: FakeTouchBoard(), probe_s=0.3, start=False)
    assert good._probe("/dev/cu.usbmodem3") is not None and good.probing is None  # noqa: SLF001


def test_touch_opens_another_port_while_the_real_face_is_connected():
    """Com o rosto conectado ele não procura mais: a placa de toque plugada depois nunca seria "recusada" por ele."""
    from brain.body import FaceLink
    from brain.boards.fake import FakeNodeBoard, fake_opener

    boards = {"/dev/cu.usbmodem1": FakeNodeBoard(kind="rosto")}
    face = FaceLink("auto", opener=fake_opener(boards), ports=lambda: sorted(boards), hello_timeout_s=0.4, scan_s=0.05)
    link = None
    try:
        assert _wait(lambda: face.connected)
        boards["/dev/cu.usbmodem2"] = FakeNodeBoard(kind="toque")
        link = TouchLink("auto", opener=fake_opener(boards), ports=lambda: sorted(boards), face=face, probe_s=0.5, scan_s=0.05)
        assert _wait(lambda: link.connected) and link.port == "/dev/cu.usbmodem2"
        assert face.rejected_ports() == set()  # o rosto nem olhou para ela: a regra antiga esperava isso para sempre
        assert face.connected and boards["/dev/cu.usbmodem1"].opens == 1  # e a porta do rosto não foi tocada
        assert "/dev/cu.usbmodem2" in face.exclude
    finally:
        if link is not None:
            link.close()
        face.close()
    fixed = FaceLink("/dev/cu.usbmodem1", start=False)  # rosto com porta fixa: todas menos a dele
    other = TouchLink("auto", face=fixed, start=False)
    assert other._face_allows("/dev/cu.usbmodem2") and not other._face_allows("/dev/cu.usbmodem1")  # noqa: SLF001


def test_touch_reconnects_to_a_port_the_face_was_told_to_skip():
    """O toque põe a porta no `exclude` do rosto, e isso a apaga das recusadas dele: sem a regra nova, ao cair o cabo o
    toque nunca mais voltava para a própria porta."""
    from brain.body import FaceLink
    from brain.boards.fake import FakeNodeBoard, fake_opener

    port = "/dev/cu.usbmodem9"
    boards = {port: FakeNodeBoard(kind="toque")}
    face = FaceLink("auto", opener=fake_opener(boards), ports=lambda: sorted(boards), hello_timeout_s=0.2, scan_s=0.05)
    link = TouchLink("auto", opener=fake_opener(boards), ports=lambda: sorted(boards), face=face, probe_s=0.5, scan_s=0.05)
    try:
        assert _wait(lambda: link.connected)  # só depois de o rosto recusar a porta
        assert boards[port].opens == 2 and port in face.exclude
        assert _wait(lambda: face.rejected_ports() == set())  # o `exclude` tirou a porta das recusadas do rosto
        boards[port].close()  # o cabo falha: o toque cai…
        assert _wait(lambda: boards[port].opens == 3 and link.connected)  # …e volta sozinho
        assert [e["ev"] for e in link.events() if e["ev"] in ("conectado", "desconectado")] == ["conectado", "desconectado", "conectado"]
        time.sleep(0.2)
        assert boards[port].opens == 3  # o rosto continua sem abri-la
    finally:
        link.close()
        face.close()
