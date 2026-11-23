import json
import threading
import time

from brain.body import Body, FaceLink
from brain.body.face import GESTURE_FACE


class FakeBoard:
    """Imita a serial do firmware bip_face: responde hello/pong e guarda o que recebeu."""

    def __init__(self, fw="bip-face/1.0", boot_hello=True):
        self.fw = fw
        self.rx: list[dict] = []
        self.out = bytearray()
        self.closed = False
        self.lock = threading.Lock()
        if boot_hello:
            self._emit({"ev": "hello", "fw": fw})

    def _emit(self, msg):
        with self.lock:
            self.out += (json.dumps(msg) + "\n").encode()

    def press(self, kind):
        self._emit({"ev": "toque", "kind": kind})

    def write(self, data: bytes):
        if self.closed:
            raise OSError("cabo puxado")
        for line in data.decode().splitlines():
            msg = json.loads(line)
            self.rx.append(msg)
            if msg["cmd"] == "hello":
                self._emit({"ev": "hello", "fw": self.fw})
            elif msg["cmd"] == "ping":
                self._emit({"ev": "pong", "expr": "feliz", "mode": "idle", "sleep": 0})
        return len(data)

    def read(self, n):
        if self.closed:
            raise OSError("cabo puxado")
        time.sleep(0.005)
        with self.lock:
            chunk, self.out[:] = bytes(self.out[:n]), self.out[n:]
        return chunk

    def close(self):
        self.closed = True

    def cmds(self, name):
        return [m for m in self.rx if m["cmd"] == name]


def _wait(cond, timeout=2.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return True
        time.sleep(0.01)
    return False


def test_finds_the_face_among_usb_ports_and_skips_others():
    boards = {"/dev/cu.usbmodem1": FakeBoard(fw="bip-body/0.1"), "/dev/cu.usbmodem2": FakeBoard()}
    opened = []

    def opener(port, baud):
        opened.append(port)
        return boards[port]

    face = FaceLink("auto", opener=opener, ports=lambda: sorted(boards), hello_timeout_s=0.4, scan_s=0.05)
    try:
        assert _wait(lambda: face.connected)
        assert face.port == "/dev/cu.usbmodem2" and face.fw == "bip-face/1.0"
        assert boards["/dev/cu.usbmodem1"].closed  # o ESP dos servos não fica preso
        assert [e["ev"] for e in face.events()] == ["conectado"]
        b = boards["/dev/cu.usbmodem2"]
        assert b.cmds("face") and b.cmds("mode")  # o estado vai inteiro ao conectar
        assert _wait(lambda: face.last_pong.get("expr") == "feliz")
        assert opened.count("/dev/cu.usbmodem1") == 1  # quem não é rosto não é reaberto
    finally:
        face.close()


def test_sends_only_changes_and_reconnects_with_state():
    boards = [FakeBoard()]
    face = FaceLink("/dev/x", opener=lambda p, b: boards[-1], hello_timeout_s=0.4, scan_s=0.05)
    try:
        assert _wait(lambda: face.connected)
        b = boards[0]
        n = len(b.cmds("face"))
        face.expression("curioso", 0.8)
        face.expression("curioso", 0.8)
        assert len(b.cmds("face")) == n + 1 and b.cmds("face")[-1] == {"cmd": "face", "expr": "curioso", "intensity": 0.8}
        face.talk(True, 0.42)
        face.talk(True)
        assert b.cmds("talk")[-2] == {"cmd": "talk", "on": True, "level": 0.42} and "level" not in b.cmds("talk")[-1]
        face.talk(False)
        face.talk(False)
        assert len(b.cmds("talk")) == 3
        face.gesture("rir")
        face.gesture("concordar")  # ritmo da fala: o rosto não pisca a cada aceno
        assert b.cmds("react") == [{"cmd": "react", "expr": GESTURE_FACE["rir"][0], "ms": GESTURE_FACE["rir"][1]}]
        # cabo puxado e de volta: reconecta e reenvia a emoção atual
        boards.append(FakeBoard())
        b.close()
        face.mode("thinking")
        assert _wait(lambda: face.connected and boards[-1].cmds("face"))
        assert boards[-1].cmds("face")[-1]["expr"] == "curioso" and boards[-1].cmds("mode")[-1]["mode"] == "thinking"
        # as nuvens do alarme de gás: só quando muda, e voltam sozinhas depois de reconectar
        face.fx("gas", True)
        face.fx("gas", True)
        assert boards[-1].cmds("fx") == [{"cmd": "fx", "name": "gas", "on": True}]
        boards.append(FakeBoard())
        boards[-2].close()
        assert _wait(lambda: face.connected and boards[-1].cmds("fx"))
        assert boards[-1].cmds("fx")[-1] == {"cmd": "fx", "name": "gas", "on": True}
        face.fx("gas", False)
        assert boards[-1].cmds("fx")[-1]["on"] is False
        assert [e["ev"] for e in face.events()][-2:] == ["desconectado", "conectado"]
    finally:
        face.close()


def test_body_drives_the_face_and_forwards_touches():
    board = FakeBoard()
    face = FaceLink("/dev/x", opener=lambda p, b: board, hello_timeout_s=0.4, scan_s=0.05)
    body = Body()
    body.face = face
    got = []
    body.on_face.append(got.append)
    try:
        assert _wait(lambda: face.connected)
        body.express("feliz", 0.9)
        assert board.cmds("face")[-1] == {"cmd": "face", "expr": "feliz", "intensity": 0.9}
        t = time.time()
        body.tick(t, mode="listening", face=(0.5, 0.0))
        assert board.cmds("mode")[-1]["mode"] == "listening" and board.cmds("ping")[-1]["seen"] is True
        body.tick(t + 0.5, mode="speaking", level=0.0)  # sem volume medido: a boca do rosto fala sozinha
        assert board.cmds("talk")[-1] == {"cmd": "talk", "on": True}
        time.sleep(0.12)  # a fala sai no máximo 10×/s
        body.tick(t + 1.0, mode="speaking", level=0.7)
        assert board.cmds("talk")[-1] == {"cmd": "talk", "on": True, "level": 0.7}
        time.sleep(0.12)
        body.tick(t + 1.5, mode="idle")
        assert board.cmds("talk")[-1] == {"cmd": "talk", "on": False}
        for _ in range(30):  # olhar para quem está na câmera vira "look" na tela também
            body.look_at(0.8, 0.0)
            time.sleep(0.011)
        assert any(c["yaw"] < 0 for c in board.cmds("look"))
        board.press("duplo")
        assert _wait(lambda: (body.tick(time.time()), any(e.get("ev") == "toque" for e in got))[1])
        assert body.to_dict()["face"]["connected"] is True
    finally:
        body.close()


def test_sim_follows_the_voice_of_a_device(settings, store, embedder):
    from brain.core.agent import Agent
    from brain.llm.client import FakeChatClient
    from brain.router.classifier import Router
    from brain.sim.perception import Perception
    from brain.sim.run import Simulator

    router = Router(settings)
    router.load()
    agent = Agent(settings, store, embedder, FakeChatClient(), None, router, session_id="rosto")
    sim = Simulator(agent, Perception(None), None, settings, window=None)
    assert sim._voice_now() == ("idle", 0.0)
    sim.note_remote_voice("cel", mode="thinking")
    sim.note_remote_voice("tv", mode="speaking")
    assert sim._voice_now() == ("speaking", 0.0)  # falando ganha; sem volume medido ainda
    sim.note_remote_voice("tv", level=0.6)
    assert sim._voice_now() == ("speaking", 0.6)
    sim.note_remote_voice("tv", mode="idle")
    assert sim._voice_now()[0] == "thinking"
    sim.state.mode = "listening"  # a voz do notebook vem primeiro
    assert sim._voice_now()[0] == "listening"
    board = FakeBoard()
    face = FaceLink("/dev/x", opener=lambda p, b: board, hello_timeout_s=0.4, scan_s=0.05)
    body = sim.enable_body(None, face)
    try:
        assert _wait(lambda: face.connected)
        board.press("clique")
        assert _wait(lambda: (body.tick(time.time()), body.current_gesture == "rir")[1])
        assert not board.cmds("react")  # o rosto já reagiu sozinho ao botão
        assert "rosto" in sim._screen_command("")
    finally:
        body.close()


def test_the_mouth_gets_the_words_it_will_say():
    from brain.body.face import speech_text

    assert speech_text("Oi, Leonardo! 😊 Chuva amanhã?") == "oi, leonardo! xuva amana?"
    board = FakeBoard()
    face = FaceLink("/dev/x", opener=lambda p, b: board, hello_timeout_s=0.4, scan_s=0.05)
    body = Body()
    body.face = face
    try:
        assert _wait(lambda: face.connected)
        body.perform("*acena* Oi, tudo bem com você?", "feliz")
        assert board.cmds("say")[-1] == {"cmd": "say", "text": "oi, tudo bem com voce?"}  # sem a indicação de cena
    finally:
        body.close()


def test_probe_marks_the_port_it_is_looking_at():
    board = FakeBoard(fw="bip-body/0.1")  # não é o rosto: a sonda dura o tempo todo do hello
    seen = []

    def opener(port, baud):
        seen.append(face.probing)
        return board

    face = FaceLink("auto", opener=opener, ports=lambda: ["/dev/cu.usbmodem1"], hello_timeout_s=0.4, start=False)
    assert face.probing is None
    probe = threading.Thread(target=face._probe, args=("/dev/cu.usbmodem1",))  # noqa: SLF001
    probe.start()
    assert _wait(lambda: face.probing == "/dev/cu.usbmodem1")  # quem quer a porta sabe que ela está aberta agora
    probe.join(3.0)
    assert face.probing is None and "/dev/cu.usbmodem1" in face.rejected_ports()
    assert seen == ["/dev/cu.usbmodem1"] and board.closed  # já estava marcada quando a porta foi aberta
    ok = FaceLink("/dev/x", opener=lambda p, b: FakeBoard(), hello_timeout_s=0.4, start=False)
    ser, hello = ok._probe("/dev/x")  # noqa: SLF001
    assert ser is not None and hello["fw"] == "bip-face/1.0" and ok.probing is None  # solta também quando acha o rosto

    def broken(port, baud):
        raise OSError("porta ocupada")

    bad = FaceLink("auto", opener=broken, start=False)
    assert bad._probe("/dev/y") == (None, None) and bad.probing is None  # noqa: SLF001


def test_a_port_in_exclude_is_neither_opened_nor_rejected():
    boards = {"/dev/cu.usbmodem1": FakeBoard(fw="bip-body/0.1"), "/dev/cu.usbmodem2": FakeBoard()}
    opened = []

    def opener(port, baud):
        opened.append(port)
        if port == "/dev/cu.usbmodem1":
            face.exclude.add("/dev/cu.usbmodem2")  # alguém reserva a porta seguinte enquanto o rosto olha esta
        return boards[port]

    face = FaceLink("auto", opener=opener, ports=lambda: sorted(boards), hello_timeout_s=0.3, start=False)
    assert face._candidates() == ["/dev/cu.usbmodem1", "/dev/cu.usbmodem2"]  # noqa: SLF001 - a lista já estava na mão
    assert face._connect() is False  # noqa: SLF001
    assert opened == ["/dev/cu.usbmodem1"] and not boards["/dev/cu.usbmodem2"].closed  # a reservada nem foi aberta
    assert face.rejected_ports() == {"/dev/cu.usbmodem1"} and face.probing is None  # nem rejeitada: devolvida, é olhada de novo
    face.exclude.discard("/dev/cu.usbmodem2")
    assert face._connect() is True and face.port == "/dev/cu.usbmodem2"  # noqa: SLF001
    face.close()
