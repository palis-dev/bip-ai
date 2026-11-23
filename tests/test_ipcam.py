"""Câmeras IP da casa (Intelbras Mibo/Dahua): configuração, busca na rede, ONVIF e a ferramenta `camera`.
Nenhum teste fala com uma câmera de verdade: a rede, o vídeo e o relógio são de mentira."""

import json
import struct
import time

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")  # a foto da câmera é um JPEG: sem OpenCV não há o que testar

from brain.home.ipcam import (  # noqa: E402
    AUTH_COOLDOWN_S, MAX_DENIALS, CamConfig, CameraAuthError, CameraError, CameraHub, CameraInputError, CameraStore, IPCamera, Onvif,
    build_cameras, parse_cameras, parse_discovery)

PROFILES = ('<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" xmlns:trt="http://www.onvif.org/ver10/media/wsdl">'
            '<s:Body><trt:GetProfilesResponse><trt:Profiles token="MediaProfile000" fixed="true"/><trt:Profiles token="MediaProfile001"/>'
            "</trt:GetProfilesResponse></s:Body></s:Envelope>")
OK = '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Body/></s:Envelope>'
DENIED = ('<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" xmlns:ter="http://www.onvif.org/ver10/error"><s:Body><s:Fault>'
          "<s:Code><s:Value>s:Sender</s:Value><s:Subcode><s:Value>ter:NotAuthorized</s:Value></s:Subcode></s:Code>"
          "<s:Reason><s:Text>Sender not Authorized</s:Text></s:Reason></s:Fault></s:Body></s:Envelope>")
TIME = ('<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" xmlns:tt="http://www.onvif.org/ver10/schema"><s:Body>'
        "<tt:UTCDateTime><tt:Time><tt:Hour>15</tt:Hour><tt:Minute>58</tt:Minute><tt:Second>58</tt:Second></tt:Time>"
        "<tt:Date><tt:Year>2026</tt:Year><tt:Month>11</tt:Month><tt:Day>19</tt:Day></tt:Date></tt:UTCDateTime></s:Body></s:Envelope>")


SNAPSHOT = ('<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" xmlns:tt="http://www.onvif.org/ver10/schema"><s:Body>'
            "<tt:Uri>http://10.0.0.9:80/onvifsnapshot/media_service/snapshot?channel=1&amp;subtype=1</tt:Uri></s:Body></s:Envelope>")


def jpeg() -> bytes:
    return cv2.imencode(".jpg", np.full((360, 640, 3), 90, dtype=np.uint8))[1].tobytes()


class FakeNet:
    """A porta 80 de uma câmera: guarda os pedidos e responde como ela (ONVIF por POST, a foto por GET)."""

    def __init__(self, *, deny: bool = False, photo: bytes | None = None, only_ip: str | None = None) -> None:
        self.deny = deny
        self.photo = jpeg() if photo is None else photo
        self.only_ip = only_ip  # só este IP responde (os outros: rede muda)
        self.calls: list[tuple[str, str]] = []
        self.gets: list[tuple[str, str, str]] = []

    def get(self, url: str, user: str, password: str, timeout_s: float) -> tuple[int, bytes]:
        self.gets.append((url, user, password))
        if self.only_ip and self.only_ip not in url:
            raise TimeoutError
        return (401, b"") if self.deny else (200, self.photo)

    def __call__(self, url: str, body: str, timeout_s: float) -> tuple[int, str]:
        self.calls.append((url, body))
        if self.only_ip and self.only_ip not in url:
            raise TimeoutError
        if "GetSystemDateAndTime" in body:
            return 200, TIME
        if self.deny:
            return 400, DENIED
        return 200, PROFILES if "GetProfiles" in body else SNAPSHOT if "GetSnapshotUri" in body else OK

    def sent(self, word: str) -> list[str]:
        return [b for _u, b in self.calls if word in b]


def _wait(cond, timeout=3.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return True
        time.sleep(0.01)
    return bool(cond())


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def make(host="192.168.68.63", *, net=None, found=None, clock=None, name="sala"):
    net = net or FakeNet()
    naps: list[float] = []
    cam = IPCamera(CamConfig(name, "admin", "ch@ve:1", host), discover_fn=lambda: list(found or []),
                   onvif=Onvif("admin", "ch@ve:1", post=net, get=net.get), clock=clock or Clock(), sleep=naps.append)
    return cam, net, naps


# =============================================================================== configuração
def test_parse_cameras():
    cams = parse_cameras("sala=admin:ABC123@192.168.68.63, quintal = admin:p@ss:word@JZVL00000000X ; lixo, x=semchave@1.2.3.4, Sala=admin:x@1.1.1.1")
    assert [(c.name, c.user, c.password, c.host, c.by_ip) for c in cams] == [
        ("sala", "admin", "ABC123", "192.168.68.63", True), ("quintal", "admin", "p@ss:word", "JZVL00000000X", False)]
    assert parse_cameras("") == [] and parse_cameras(None) == []


def test_hub_finds_camera_by_how_people_say_it():
    hub = CameraHub([make(name="sala")[0], make(name="Portão da frente")[0]])
    assert hub.get("sala").name == "sala"
    assert hub.get("câmera da sala").name == "sala"
    assert hub.get("a do portao").name == "Portão da frente"
    assert hub.get("") is None and hub.get("cozinha") is None  # duas câmeras: sem nome não adivinha
    assert CameraHub([make(name="sala")[0]]).get(None).name == "sala"  # uma só: é ela


# =============================================================================== busca na rede
def test_parse_discovery_packet():
    body = json.dumps({"mac": "30:e1:f1:00:00:01", "method": "client.notifyDevInfo", "params": {"deviceInfo": {
        "DeviceType": "iME-360-C", "MachineName": "iME-360-C-807E", "SerialNo": "JZVL00000000X",
        "IPv4Address": {"IPAddress": "192.168.68.70"}}}}).encode()
    data = struct.pack("<I4sIIIIII", 0x20, b"DHIP", 0, 0, len(body), 0, len(body), 0) + body + b"\n\x00"
    assert parse_discovery(data, "192.168.68.70") == {"ip": "192.168.68.70", "serial": "JZVL00000000X", "model": "iME-360-C",
                                                      "name": "iME-360-C-807E", "mac": "30:e1:f1:00:00:01"}
    assert parse_discovery(b"\x20\x00\x00\x00DHIP" + b"\x00" * 24 + b"nada", "1.2.3.4") is None
    assert parse_discovery(b'{"params": {"deviceInfo": {}}}', "1.2.3.4") is None


def test_photo_comes_from_the_address_the_camera_reports():
    cam, net, _ = make()
    assert cam.snapshot().shape == (360, 640, 3)
    assert "<ProfileToken>MediaProfile001</ProfileToken>" in net.sent("GetSnapshotUri")[0]  # o perfil leve
    # só o caminho vem da resposta: o endereço é o da câmera que achamos (ela não manda a chave para outro lugar)
    assert net.gets == [("http://192.168.68.63/onvifsnapshot/media_service/snapshot?channel=1&subtype=1", "admin", "ch@ve:1")]
    cam.snapshot()
    assert len(net.sent("GetSnapshotUri")) == 1 and len(net.gets) == 2  # o endereço da foto: uma vez só


def test_camera_found_by_serial_and_followed_when_ip_changes():
    found = [{"ip": "192.168.68.70", "serial": "JZVL00000000X", "model": "iME-360-C", "name": "iME-360-C-807E", "mac": ""}]
    cam, net, _ = make("jzvl00000000x", found=found)
    assert cam.snapshot() is not None and "192.168.68.70" in net.gets[-1][0]
    found[0]["ip"] = "192.168.68.99"  # o roteador deu outro IP: a foto falha, ele procura de novo e acha
    net.only_ip = "192.168.68.99"
    assert cam.snapshot() is not None
    assert "192.168.68.99" in net.gets[-1][0] and cam.status()["ip"] == "192.168.68.99" and cam.status()["model"] == "iME-360-C"
    net.only_ip = "192.168.68.1"  # sumiu de vez: procura, acha o mesmo IP, desiste com o motivo
    with pytest.raises(CameraError, match="a câmera sala não respondeu"):
        cam.snapshot()


def test_camera_not_on_the_network():
    cam, _net, _ = make("JZVL00000000X", found=[{"ip": "192.168.68.63", "serial": "JZVL00000001X", "model": "iME-360-C", "name": "x", "mac": ""}])
    with pytest.raises(CameraError, match="não achei a câmera JZVL00000000X"):
        cam.snapshot()
    assert "não achei" in cam.status()["last_error"]


# =============================================================================== ONVIF
def test_move_spins_then_stops_with_signed_requests():
    cam, net, naps = make()
    cam.move("Esquerda", "pouco")
    (mv,) = net.sent("ContinuousMove")
    assert 'x="-0.30" y="0.00"' in mv and "<ProfileToken>MediaProfile000</ProfileToken>" in mv
    assert "PasswordDigest" in mv and "ch@ve:1" not in mv  # a chave nunca vai em claro
    assert "<Created" in mv and ">2026-11-19T15:5" in mv  # assinado com o relógio DA CÂMERA
    assert len(net.sent("<Stop")) == 1 and naps == [0.05]
    assert net.calls[0][0] == "http://192.168.68.63/onvif/device_service" and net.calls[-1][0].endswith("/onvif/ptz_service")
    cam.move("cima")
    assert 'x="0.00" y="1.00"' in net.sent("ContinuousMove")[-1] and naps[-1] == 0.05
    cam.move("baixo", "muito")
    assert 'x="0.00" y="-1.00"' in net.sent("ContinuousMove")[-1] and naps[-1] == 0.7
    assert len(net.sent("GetProfiles")) == 1 and len(net.sent("GetSystemDateAndTime")) == 1  # perfil e relógio: uma vez só
    with pytest.raises(CameraError, match="direção desconhecida"):
        cam.move("para trás")


def test_stop_is_sent_even_when_the_wait_breaks():
    cam, net, _ = make()

    def boom(_s):
        raise KeyboardInterrupt

    cam.sleep = boom
    with pytest.raises(KeyboardInterrupt):
        cam.move("direita")
    assert len(net.sent("<Stop")) == 1  # nunca fica girando sozinha


def test_wrong_key_is_not_retried_until_cooldown():
    clock = Clock()
    net = FakeNet(deny=True)
    cam, _net, _ = make(net=net, clock=clock)
    with pytest.raises(CameraAuthError, match="recusou a chave de acesso"):
        cam.snapshot()
    n_net, n_get = len(net.calls), len(net.gets)
    for action in (cam.snapshot, lambda: cam.move("esquerda")):  # chave errada trava a conta da câmera: não insiste
        with pytest.raises(CameraAuthError, match="não tento de novo"):
            action()
    assert (len(net.calls), len(net.gets)) == (n_net, n_get)
    clock.t += AUTH_COOLDOWN_S + 1
    net.deny = False
    assert cam.snapshot() is not None and cam.status()["last_error"] == ""


def test_photo_that_is_not_an_image():
    cam, _net, _ = make(net=FakeNet(photo=b"<html>erro</html>"))
    with pytest.raises(CameraError, match="a câmera sala mandou uma imagem que não deu para ler") as err:
        cam.snapshot()
    assert not isinstance(err.value, CameraAuthError)


# =============================================================================== a ferramenta `camera`
from brain.cli import build_fake_agent  # noqa: E402
from brain.tools import ToolContext  # noqa: E402
from brain.tools.select import pick_tools  # noqa: E402


@pytest.fixture
def agent(settings):
    settings.tools_enabled = True
    a = build_fake_agent(settings, "cameras")
    yield a
    a.tools.reminders.stop()
    a.tools.close()
    a.store.close()


def owner_ctx(agent):
    with agent.lock:
        c = ToolContext.from_agent(agent)
    c.speaker, c.unknown = agent.owner, False
    return c


def test_tool_unavailable_without_cameras(agent):
    reg = agent.tools
    assert "camera" in reg.tools and "painel › Câmeras" in reg.describe("camera")["unavailable"]
    assert "camera" not in {s["name"] for s in reg.specs("voice")}
    assert "câmeras de segurança" not in reg.guidance()
    assert not reg.run("camera", {"acao": "ver"}, owner_ctx(agent)).ok


def test_tool_sees_shows_and_moves(agent):
    reg = agent.tools
    cam, net, _ = make()
    reg.cameras = CameraHub([cam])
    shown: list[dict] = []
    reg.announcers.append(shown.append)
    agent.local.responder = lambda messages, thinking, json_mode: "Um cachorro deitado no tapete; ninguém mais."
    assert "camera" in {s["name"] for s in reg.specs("voice")} and "sala" in reg.guidance()
    assert pick_tools("o que aparece na câmera da sala?") == {"camera"}

    res = reg.run("camera", {"acao": "ver", "pergunta": "tem alguém na sala?"}, owner_ctx(agent))
    assert res.ok and "Câmera sala" in res.text and "cachorro" in res.text and not shown
    sent = agent.local.calls[-1]["messages"]
    assert "câmera de segurança" in sent[0]["content"]  # o modelo de visão LOCAL recebe a foto e a pergunta
    assert sent[1]["content"][0]["text"] == "tem alguém na sala?" and sent[1]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")

    res = reg.run("camera", {"acao": "mostrar", "camera": "câmera da sala"}, owner_ctx(agent))
    assert res.ok and shown[-1]["card"]["image"] == f"/api/tools/files/{res.data['file']}"
    assert (reg.workspace / res.data["file"]).stat().st_size > 500 and shown[-1]["card"]["title"].startswith("Câmera sala")

    res = reg.run("camera", {"acao": "mover", "direcao": "direita", "quanto": "muito"}, owner_ctx(agent))
    assert res.ok and 'x="1.00"' in net.sent("ContinuousMove")[-1]
    assert reg.run("camera", {"acao": "listar"}, owner_ctx(agent)).text == "Câmeras da casa: sala."
    assert "qual câmera" in reg.run("camera", {"acao": "ver", "camera": "garagem"}, owner_ctx(agent)).text


def test_tool_is_for_people_bip_knows_and_reports_failures(agent):
    reg = agent.tools
    cam, _net, _ = make(net=FakeNet(photo=b"nada"))
    reg.cameras = CameraHub([cam])
    with agent.lock:
        guest = ToolContext.from_agent(agent)
    guest.speaker, guest.unknown = None, True
    assert "recusado" in reg.run("camera", {"acao": "ver"}, guest).text  # uma visita não olha as câmeras da casa
    res = reg.run("camera", {"acao": "ver"}, owner_ctx(agent))
    assert not res.ok and "não deu para ler" in res.text and "não invente" in res.text
    assert agent.local.calls == [] or "câmera de segurança" not in str(agent.local.calls[-1])  # sem imagem, o modelo nem é chamado


# =============================================================================== mostrar o que vê
class Eyes:
    """Os olhos do Bip de mentira: um quadro (ou nenhum)."""

    def __init__(self, frame=None) -> None:
        self.frame = frame

    def snapshot(self):
        return self.frame, []


def eyes_ctx(agent, frame=None, *, guest=False):
    c = owner_ctx(agent)
    c.perception = Eyes(frame)
    if guest:
        c.speaker, c.unknown = None, True
    return c


def test_mostrar_visao_shows_what_bip_sees(agent):
    reg = agent.tools
    shown: list[dict] = []
    reg.announcers.append(shown.append)
    agent.local.responder = lambda messages, thinking, json_mode: "Uma mesa de madeira com um copo em cima."
    frame = np.full((240, 320, 3), 120, dtype=np.uint8)
    assert "mostrar_visao" in {s["name"] for s in reg.specs("voice")} and "mostrar_visao" in reg.guidance()  # existe mesmo sem câmera da casa
    assert pick_tools("tem uma mesa na sua frente?") == {"mostrar_visao"} and pick_tools("me mostra o que você tá vendo") >= {"mostrar_visao"}

    res = reg.run("mostrar_visao", {"pergunta": "tem uma mesa na sua frente?"}, eyes_ctx(agent, frame, guest=True))  # os olhos dele: qualquer um
    assert res.ok and "pelos seus olhos" in res.text and "mesa de madeira" in res.text and "essa aqui" in res.text
    assert res.data["file"].startswith("visao/olhos-") and shown[-1]["card"]["image"] == f"/api/tools/files/{res.data['file']}"
    assert shown[-1]["card"]["title"].startswith("O que estou vendo") and (reg.workspace / res.data["file"]).stat().st_size > 300
    calls = len(agent.local.calls)
    assert reg.run("mostrar_visao", {}, eyes_ctx(agent, frame)).ok and len(agent.local.calls) == calls  # sem pergunta: só mostra

    res = reg.run("mostrar_visao", {}, eyes_ctx(agent))  # sem olhos e sem câmera da casa
    assert not res.ok and "nenhuma câmera ligada" in res.text and "não invente" in res.text


def test_mostrar_visao_falls_back_to_the_house_camera(agent):
    reg = agent.tools
    shown: list[dict] = []
    reg.announcers.append(shown.append)
    sala, _net, _ = make(name="sala")
    reg.cameras = CameraHub([sala])
    res = reg.run("mostrar_visao", {}, eyes_ctx(agent))  # sem olhos: a única câmera da casa são os olhos dele
    assert res.ok and "pela câmera sala" in res.text and res.data["file"].startswith("cameras/sala-") and shown[-1]["card"]["title"].startswith("Câmera sala")
    res = reg.run("mostrar_visao", {"camera": "sala"}, eyes_ctx(agent, np.zeros((8, 8, 3), dtype=np.uint8)))  # pediram a câmera: não os olhos
    assert res.ok and res.data["file"].startswith("cameras/sala-")
    res = reg.run("mostrar_visao", {}, eyes_ctx(agent, guest=True))  # câmera da casa obedece à permissão de `camera`
    assert not res.ok and "recusado" in res.text
    reg.cameras = CameraHub([sala, make(name="quintal")[0]])
    res = reg.run("mostrar_visao", {}, eyes_ctx(agent))  # duas câmeras e nenhum olho: pergunta qual
    assert not res.ok and "sala, quintal" in res.text


# =============================================================================== a voz dos aparelhos (o app da casa)
def test_device_voice_gets_the_world_tools(agent):
    from brain.home.voice import DeviceVoice

    reg = agent.tools
    reg.cameras = CameraHub([make(name="sala")[0]])
    frame = np.full((240, 320, 3), 60, dtype=np.uint8)
    voice = DeviceVoice(agent, agent.s, Eyes(frame))
    names = [t["name"] for t in voice.tools_for(None)]
    assert {"camera", "mostrar_visao", "lembrete", "olhar"} <= set(names) and len(names) == len(set(names))  # as do mundo entram, sem repetir nome
    assert "Você TEM acesso" in voice.instructions(None) and "sala" in voice.instructions(None)
    out = voice.tool("camera", {"acao": "listar"}, None)
    assert out["result"] == "Câmeras da casa: sala." and reg.counts["camera"] == 1 and reg.log[-1]["source"] == "voz"
    shown: list[dict] = []
    reg.announcers.append(shown.append)
    out = voice.tool("mostrar_visao", {}, None)  # os olhos são a câmera desta conversa
    assert "pelos seus olhos" in out["result"] and shown[-1]["card"]["image"].startswith("/api/tools/files/visao/olhos-")
    assert "indisponível" in voice.tool("nao_existe", {}, None)["result"]


# =============================================================================== procurar: a atividade em segundo plano
class WorldCam:
    """Uma câmera que gira de mentira: uma grade de posições (giro × altura); a imagem muda com a posição e para de mudar no
    fim do curso. `target` é onde o objeto procurado aparece."""

    def __init__(self, pans=5, tilts=3, at=(2, 0), target=None, name="sala") -> None:
        self.pans, self.tilts, self.pos, self.target = pans, tilts, list(at), target
        self.name, self.label, self.id = name, f"câmera {name}", "c0ffee00"
        self.moves: list[tuple[str, str]] = []
        self.looked: list[tuple[int, int]] = []
        self.last_ok = None

    def status(self):
        return {"id": self.id, "name": self.name, "room": self.name, "ip": None, "model": "", "serial": "", "blocked_s": 0, "last_error": ""}

    def snapshot(self):
        return np.full((120, 160, 3), 30 + (37 * self.pos[0] + 11 * self.pos[1]) % 180, dtype=np.uint8)  # vizinhas sempre diferem

    def move(self, direction, amount="normal"):
        self.moves.append((direction, amount))
        if amount != "normal":
            return  # o toque de centralizar não muda de posição na grade
        dx, dy = {"esquerda": (-1, 0), "direita": (1, 0), "cima": (0, -1), "baixo": (0, 1)}[direction]
        self.pos = [min(self.pans - 1, max(0, self.pos[0] + dx)), min(self.tilts - 1, max(0, self.pos[1] + dy))]

    def eyes(self, messages, thinking, json_mode):
        """O modelo de visão de mentira: "vê" o objeto quando a câmera aponta para `target`."""
        self.looked.append(tuple(self.pos))
        hit = tuple(self.pos) == self.target
        return json.dumps({"achou": hit, "lado": "esquerda" if hit else "centro", "altura": "baixo" if hit else "meio",
                           "vejo": "uma caixa de areia no chão" if hit else f"só parede em {tuple(self.pos)}"})


class Act:
    """Uma atividade mínima para chamar `search_camera` direto."""

    def __init__(self, stop_after=None) -> None:
        self.steps, self.progress, self.stop_after = 0, "", stop_after

    def check(self):
        from brain.tools.activities import ActivityStopped

        if self.stop_after is not None and self.steps >= self.stop_after:
            raise ActivityStopped("teste")

    def note(self, text):
        self.steps, self.progress = self.steps + 1, text


def run_search(agent, cam, **kw):
    from brain.tools.cameras import search_camera

    agent.local.responder = cam.eyes
    return search_camera(agent, cam, "caixa de areia do gato", kw.pop("act", None) or Act(), settle=lambda _s: None, **kw)


def test_search_sweeps_until_it_finds_and_centers(agent):
    cam = WorldCam(pans=5, tilts=3, at=(2, 0), target=(3, 1))
    out = run_search(agent, cam)
    assert out["achou"] and out["vejo"] == "uma caixa de areia no chão" and tuple(cam.pos) == (3, 1)
    # olha onde está, varre para a esquerda até o fim do curso, atravessa de volta o que já viu (sem olhar de novo), termina a faixa
    # pela direita, desce e volta — nunca olha duas vezes o mesmo lugar
    assert cam.looked == [(2, 0), (1, 0), (0, 0), (3, 0), (4, 0), (4, 1), (3, 1)] and out["steps"] == 7
    assert cam.moves[-2:] == [("esquerda", "pouco"), ("baixo", "pouco")]  # centraliza com um toque para onde o objeto está na imagem
    sent = agent.local.calls[-1]["messages"]
    assert "caixa de areia do gato" in sent[1]["content"][0]["text"] and agent.local.calls[-1]["json_mode"]


def test_search_starting_at_an_edge_and_with_a_hint(agent):
    cam = WorldCam(pans=4, tilts=2, at=(0, 0), target=(2, 0))
    assert run_search(agent, cam)["achou"] and cam.looked == [(0, 0), (1, 0), (2, 0)]  # encostada à esquerda: só inverte
    cam = WorldCam(pans=4, tilts=3, at=(1, 0), target=(0, 2))
    out = run_search(agent, cam, start="baixo")  # "está lá embaixo": desce primeiro, depois varre
    assert out["achou"] and cam.looked == [(1, 0), (1, 1), (1, 2), (0, 2)]


def test_search_gives_up_after_covering_the_room_and_can_be_stopped(agent):
    cam = WorldCam(pans=3, tilts=3, at=(1, 1), target=None)
    out = run_search(agent, cam)
    assert not out["achou"] and out["steps"] == len(cam.looked) == len(set(cam.looked)) == 9  # a sala toda, cada posição uma vez só
    assert not run_search(agent, WorldCam(pans=50, tilts=3, at=(25, 0)), max_steps=6)["achou"]  # sala "infinita": para no limite de passos
    from brain.tools.activities import ActivityStopped

    cam = WorldCam(pans=5, tilts=3, at=(2, 0), target=(4, 2))
    with pytest.raises(ActivityStopped):
        run_search(agent, cam, act=Act(stop_after=2))
    assert len(cam.looked) == 2  # parou entre um passo e outro


def camera_tool_world(agent, cam):
    """A ferramenta `camera` com a câmera de mentira no cadastro."""
    reg = agent.tools
    hub = CameraHub([])
    hub._cams[cam.id] = cam
    cam.cfg = CamConfig(cam.name, "admin", "k", "1.2.3.4", room=cam.name, id=cam.id)
    reg.cameras = hub
    agent.local.responder = cam.eyes
    said: list[dict] = []
    reg.announcers.append(said.append)
    return reg, said


def test_search_is_an_activity_that_talking_does_not_cut(agent, monkeypatch):
    import threading

    from brain.tools import cameras as camtools

    monkeypatch.setattr(camtools, "SETTLE_S", 0.0)
    cam = WorldCam(pans=5, tilts=3, at=(2, 0), target=(3, 1))
    reg, said = camera_tool_world(agent, cam)
    gate, looking = threading.Event(), threading.Event()
    eyes = cam.eyes

    def slow_eyes(messages, thinking, json_mode):  # o modelo de visão demora: a busca fica "em andamento"
        looking.set()
        assert gate.wait(10)
        return eyes(messages, thinking, json_mode)

    agent.local.responder = slow_eyes
    t0 = time.time()
    res = reg.run("camera", {"acao": "procurar", "objeto": "caixa de areia do gato"}, owner_ctx(agent))
    assert res.ok and "Comecei a procurar caixa de areia do gato" in res.text and time.time() - t0 < 2  # volta na hora
    assert looking.wait(5) and not said
    (act,) = reg.activities.active()
    # enquanto procura: a conversa segue (outras ferramentas respondem), girar à mão é recusado, e dá para saber como está indo
    assert reg.run("camera", {"acao": "listar"}, owner_ctx(agent)).ok
    assert "no meio de uma busca" in reg.run("camera", {"acao": "mover", "direcao": "cima"}, owner_ctx(agent)).text
    status = reg.run("atividades", {"acao": "ver"}, owner_ctx(agent))
    assert "1 em andamento" in status.text and "procurar caixa de areia do gato (câmera sala)" in status.text
    gate.set()
    assert _wait(lambda: not act.active, 10) and act.state == "concluida" and tuple(cam.pos) == (3, 1)
    assert _wait(lambda: len(said) == 2, 5)  # o resultado chega como aviso: o cartão com a imagem e a fala
    card, talk = said
    assert card["kind"] == "mostrar" and card["card"]["title"].startswith("Achei: caixa de areia do gato") and "/cameras/sala-" in card["card"]["image"]
    assert talk["kind"] == "atividade" and talk["speak"] and talk["text"].startswith("Achei caixa de areia do gato com a câmera sala: uma caixa de areia no chão")
    assert "terminou" in reg.run("atividades", {"acao": "ver"}, owner_ctx(agent)).text


def test_search_can_be_stopped_and_a_new_one_replaces_the_old(agent, monkeypatch):
    import threading

    from brain.tools import cameras as camtools

    monkeypatch.setattr(camtools, "SETTLE_S", 0.0)
    cam = WorldCam(pans=50, tilts=3, at=(25, 0), target=None)
    reg, said = camera_tool_world(agent, cam)
    release = threading.Event()
    eyes = cam.eyes
    agent.local.responder = lambda m, t, j: (release.wait(0.05), eyes(m, t, j))[1]
    assert reg.run("camera", {"acao": "procurar", "objeto": "o gato"}, owner_ctx(agent)).ok
    (first,) = reg.activities.active()
    assert reg.run("camera", {"acao": "procurar", "objeto": "a chave"}, owner_ctx(agent)).ok  # a mesma câmera: a busca nova substitui
    assert _wait(lambda: not first.active, 5) and first.state == "parada"
    (second,) = reg.activities.active()
    assert second.label == "procurar a chave (câmera sala)"
    stop = reg.run("atividades", {"acao": "parar"}, owner_ctx(agent))
    assert stop.ok and "Parei: procurar a chave" in stop.text and _wait(lambda: not second.active, 5) and second.state == "parada"
    moved = len(cam.moves)
    time.sleep(0.3)
    assert len(cam.moves) == moved and not said  # parou de girar, e busca parada não anuncia nada
    assert not reg.run("atividades", {"acao": "parar"}, owner_ctx(agent)).ok


def test_search_runs_on_the_brain_queue_and_waits_its_turn_to_speak(agent, monkeypatch):
    from brain.core.scheduler import BrainLoop
    from brain.tools import cameras as camtools

    monkeypatch.setattr(camtools, "SETTLE_S", 0.0)
    cam = WorldCam(pans=4, tilts=2, at=(1, 0), target=(0, 1))
    reg, said = camera_tool_world(agent, cam)
    loop = agent.attach_loop(BrainLoop(workers=3))
    loop.start()
    try:
        assert reg.run("camera", {"acao": "procurar", "objeto": "caixa de areia"}, owner_ctx(agent)).ok
        (act,) = reg.activities.active()
        assert act.task is not None and act.task.kind == "atividade" and act.task.meta["lane"] == "atividade" and loop.lane_capacity["atividade"] == 1
        assert _wait(lambda: act.state == "concluida", 10)
        assert loop.deliver_ready(False) == [] and not said  # o Bip está falando/ouvindo: a busca terminou, mas o aviso espera a vez
        assert _wait(lambda: bool(loop.deliver_ready(True)), 5) and said[-1]["kind"] == "atividade" and "Achei caixa de areia" in said[-1]["text"]
        assert any(t.kind == "atividade" and t.state == "delivered" for t in loop.history)  # aparece na fila como qualquer tarefa
    finally:
        loop.stop()


def test_activity_that_fails_or_runs_out_of_time_still_reports(agent):
    from brain.core.scheduler import BrainLoop

    reg = agent.tools
    said: list[dict] = []
    reg.announcers.append(said.append)
    reg.activities.inline = True

    def broken(act):
        act.note("posição 1: nada")
        raise CameraError("a câmera sala não respondeu")

    act = reg.activities.start("procurar", "procurar o gato (câmera sala)", broken)
    assert act.state == "falhou" and said[-1]["text"] == "Parei de procurar o gato (câmera sala): a câmera sala não respondeu."
    reg.activities.inline = False
    loop = agent.attach_loop(BrainLoop(workers=3))
    loop.start()
    try:
        def endless(act):
            while True:
                act.check()
                act.note("posição 9: só o sofá")
                time.sleep(0.02)

        act = reg.activities.start("procurar", "procurar a chave (câmera sala)", endless, timeout_s=0.3)
        assert _wait(lambda: not act.active, 5) and act.state == "falhou" and act.stopped()
        assert _wait(lambda: bool(loop.deliver_ready(True)), 5)
        assert said[-1]["text"].startswith("Parei de procurar a chave (câmera sala): o tempo acabou.") and "só o sofá" in said[-1]["text"]
    finally:
        loop.stop()


# =============================================================================== o modelo maior confere (roteador de modelos)
def bigger(text_fn):
    """Um modelo maior de mentira que responde o JSON de `text_fn(posição da câmera)`."""
    from brain.llm.client import FakeChatClient

    return FakeChatClient(responder=lambda m, t, j: text_fn(), name="grande")


def verdict_json(hit, vejo="", lado="centro", altura="meio"):
    return json.dumps({"vejo": vejo, "achou": hit, "lado": lado, "altura": altura})


def test_search_confirms_a_hit_with_the_bigger_model(agent):
    cam = WorldCam(pans=4, tilts=2, at=(1, 0), target=(3, 0))
    # o pequeno "acha" a caixa em toda posição (o falso positivo do teto); o maior só confirma onde ela está de verdade
    agent.big = bigger(lambda: verdict_json(tuple(cam.pos) == cam.target, "uma caixa de areia no chão", "direita", "baixo"))
    agent.local.responder = lambda m, t, j: (cam.looked.append(tuple(cam.pos)), verdict_json(True, "caixa de areia de gato"))[1]
    from brain.tools.cameras import search_camera

    act = Act()
    out = search_camera(agent, cam, "caixa de areia do gato", act, settle=lambda _s: None)
    assert out["achou"] and tuple(cam.pos) == (3, 0) and out["vejo"] == "uma caixa de areia no chão" and not out["nao_conferido"]
    assert len(agent.big.calls) == len(cam.looked) == out["steps"] and "(conferido por local_grande)" in act.progress
    assert cam.moves[-2:] == [("direita", "pouco"), ("baixo", "pouco")]  # centraliza por onde o MAIOR disse que está
    assert out["niveis"] == []  # tudo em casa: nenhuma imagem saiu do notebook


def test_search_climbs_when_the_small_model_describes_the_object_but_says_no(agent):
    cam = WorldCam(pans=3, tilts=1, at=(0, 0), target=(1, 0))
    # objeto cortado na borda: o pequeno diz que não achou, mas a descrição dele cita a caixa → vale conferir
    agent.local.responder = lambda m, t, j: verdict_json(False, "parte de uma caixa no canto de baixo" if tuple(cam.pos) == cam.target else "só o teto")
    agent.big = bigger(lambda: verdict_json(True, "uma caixa de areia cortada na borda", "esquerda", "baixo"))
    from brain.tools.cameras import search_camera

    out = search_camera(agent, cam, "caixa de areia", Act(), settle=lambda _s: None)
    assert out["achou"] and out["steps"] == 2 and len(agent.big.calls) == 1  # o teto não gastou conferência; a dúvida, sim


def test_search_stops_checking_after_the_limit_and_says_so(agent):
    from brain.tools import cameras as camtools

    cam = WorldCam(pans=30, tilts=1, at=(0, 0), target=None)
    agent.local.responder = lambda m, t, j: verdict_json(True, "caixa de areia")  # o pequeno jura que achou em toda posição
    agent.big = bigger(lambda: verdict_json(False, "só parede"))
    out = camtools.search_camera(agent, cam, "caixa de areia", Act(), settle=lambda _s: None)
    assert len(agent.big.calls) == camtools.SEARCH_MAX_CHECKS  # o teto de conferências (tempo e gasto)
    assert out["achou"] and out["nao_conferido"] and out["steps"] == camtools.SEARCH_MAX_CHECKS + 1  # o achado seguinte vale, mas com aviso
    agent.big = bigger(lambda: (_ for _ in ()).throw(RuntimeError("sem memória")))  # o maior quebrado também conta tentativa
    calls: list[int] = []
    agent.big.responder = lambda m, t, j: (calls.append(1), 1 / 0)[1]
    cam2 = WorldCam(pans=30, tilts=1, at=(0, 0), target=None)
    out = camtools.search_camera(agent, cam2, "caixa de areia", Act(), settle=lambda _s: None)
    assert len(calls) == 1 and out["achou"] and out["nao_conferido"]  # o maior caiu: vale a palavra do pequeno, mas com aviso


def cloud_world(agent, cam, *, egress="nuvem", cameras="sala"):
    """A câmera de mentira no cadastro, a nuvem ligada e a chave de saída de imagem do jeito pedido."""
    from brain.llm.client import FakeChatClient

    reg, said = camera_tool_world(agent, cam)
    agent.cloud = FakeChatClient(responder=lambda m, t, j: verdict_json(True, "uma caixa de areia") if j else "Um quintal vazio, de dia.", name="nuvem")
    agent.s.vision_egress, agent.s.vision_egress_cameras = egress, cameras
    agent.models.reload()
    return reg, said


def images_sent(client) -> int:
    return sum(1 for c in client.calls if any(isinstance(m.get("content"), list) for m in c["messages"]))


def test_camera_images_stay_home_by_default(agent):
    cam = WorldCam(pans=3, tilts=1, at=(0, 0), target=(1, 0))
    reg, _ = cloud_world(agent, cam, egress="", cameras="")
    reg.activities.inline = True
    assert reg.run("camera", {"acao": "ver", "pergunta": "tem alguém?"}, owner_ctx(agent)).ok
    assert reg.run("camera", {"acao": "procurar", "objeto": "caixa de areia"}, owner_ctx(agent)).ok
    assert agent.cloud.calls == [] and agent.models.snapshot()["images_out"] == {}
    for egress, cameras in (("nuvem", ""), ("", "*"), ("nuvem", "quintal")):  # falta a chave, ou a câmera não está na lista
        agent.s.vision_egress, agent.s.vision_egress_cameras = egress, cameras
        agent.models.reload()
        assert reg.run("camera", {"acao": "ver"}, owner_ctx(agent)).ok and agent.cloud.calls == []


def test_camera_ver_uses_the_cloud_only_with_the_keys_and_without_names(agent):
    cam = WorldCam(pans=3, tilts=1, at=(0, 0))
    reg, _ = cloud_world(agent, cam)
    agent.store.upsert_entity("Antônio", relation="pai")
    res = reg.run("camera", {"acao": "ver", "pergunta": "o Antônio está no quintal? ligue para 31 99999-1234"}, owner_ctx(agent))
    assert res.ok and "Um quintal vazio" in res.text and "foi para a OpenAI" in res.text  # a pessoa fica sabendo que a imagem saiu
    (call,) = agent.cloud.calls
    system, user = call["messages"]
    text = user["content"][0]["text"]
    assert "Antônio" not in text and "[PESSOA]" in text and "99999" not in text and len(call["messages"]) == 2
    assert "câmera de segurança" in system["content"] and user["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert agent.models.snapshot()["images_out"] == {"nuvem": 1} and agent.models.snapshot()["images_out_log"][0]["decision"] == "camera.ver"
    assert agent.local.calls == []  # começou no modelo maior (mais rápido e melhor): o pequeno nem foi chamado


def test_own_eyes_strangers_and_children_never_send_images_out(agent):
    cam = WorldCam(pans=3, tilts=1, at=(0, 0))
    reg, _ = cloud_world(agent, cam, cameras="*")
    frame = np.full((240, 320, 3), 120, dtype=np.uint8)
    assert reg.run("mostrar_visao", {"pergunta": "o que tem na sua frente?"}, eyes_ctx(agent, frame)).ok  # os olhos do Bip
    stranger = eyes_ctx(agent)
    stranger.speaker, stranger.unknown = None, True
    reg.tools["camera"].level = "livre"  # o dono liberou a câmera para visitas: elas veem, mas não provocam saída de imagem
    assert reg.run("camera", {"acao": "ver"}, stranger).ok
    kid = agent.store.upsert_entity("Bia", relation="filha")
    assert agent.parental.set_age(kid, 8) is not None and agent.parental.is_child(kid)
    child = owner_ctx(agent)
    child.speaker = kid
    assert reg.run("camera", {"acao": "ver"}, child).ok  # criança pedindo: vê, mas a imagem não sai
    from brain.core.agent import Presence

    from datetime import datetime

    agent.presence = [Presence(entity=kid, since=datetime.now())]
    assert reg.run("camera", {"acao": "ver"}, owner_ctx(agent)).ok  # criança presente na sala: também não sai
    assert agent.cloud.calls == [] and agent.models.snapshot()["images_out"] == {}
    agent.presence = []
    assert reg.run("camera", {"acao": "ver"}, owner_ctx(agent)).ok and images_sent(agent.cloud) == 1  # o dono, sozinho, sim


def test_doubt_rule_uses_the_object_noun_not_any_word(agent):
    from brain.tools import cameras as camtools

    cam = WorldCam(pans=4, tilts=1, at=(0, 0), target=None)
    agent.big = bigger(lambda: verdict_json(False, "nada"))
    for objeto, vejo, climbs in (("a caixa de areia do gato", "Um gato dormindo no sofá.", False),  # "gato" não é o objeto
                                 ("a caixa de areia do gato", "Duas caixas, no canto.", True),  # plural e pontuação
                                 ("os óculos", "Um par de óculos, na mesa.", True),
                                 ("chave", "só o teto e a parede de cima", False)):
        agent.big.calls.clear()
        agent.local.responder = lambda m, t, j, v=vejo: verdict_json(False, v)
        camtools._find(agent, cam.snapshot(), objeto)
        assert bool(agent.big.calls) is climbs, (objeto, vejo)
    assert camtools._out_note(["nuvem", "nuvem"]).startswith(" (Para isso, 2 imagens dessa câmera foram para a OpenAI")
    assert "1 imagem dessa câmera foi para o seu servidor remoto" in camtools._out_note(["remoto"]) and camtools._out_note([]) == ""


def test_search_waits_and_looks_again_when_the_model_fails_once(agent):
    from brain.tools import cameras as camtools

    cam = WorldCam(pans=3, tilts=1, at=(0, 0), target=(1, 0))
    eyes, state = cam.eyes, {"n": 0}

    def flaky(m, t, j):
        state["n"] += 1
        if state["n"] == 2:
            raise TimeoutError("a faixa do modelo demorou")
        return eyes(m, t, j)

    agent.local.responder = flaky
    waits: list[float] = []
    out = camtools.search_camera(agent, cam, "caixa de areia", Act(), settle=waits.append)
    assert out["achou"] and cam.looked == [(0, 0), (1, 0)] and camtools.SEARCH_RETRY_S in waits  # olhou de novo a MESMA posição
    agent.local.responder = lambda m, t, j: 1 / 0
    with pytest.raises(RuntimeError, match="o modelo de visão não respondeu"):  # três seguidas: desiste com uma frase limpa
        camtools.search_camera(agent, WorldCam(), "caixa", Act(), settle=lambda _s: None)


def test_search_stops_sending_images_when_a_child_arrives(agent):
    from datetime import datetime

    from brain.core.agent import Presence

    cam = WorldCam(pans=30, tilts=1, at=(0, 0), target=None)
    reg, _ = cloud_world(agent, cam)
    reg.activities.inline = True
    kid = agent.store.upsert_entity("Bia", relation="filha")
    assert agent.parental.set_age(kid, 8) is not None
    looks = {"n": 0}

    def small(m, t, j):  # o pequeno "acha" em toda posição (cada uma pediria conferência na nuvem)
        looks["n"] += 1
        if looks["n"] == 3:
            agent.presence = [Presence(entity=kid, since=datetime.now())]  # a criança entra na sala no meio da busca
        return verdict_json(True, "caixa de areia")

    agent.local.responder = small
    agent.cloud.responder = lambda m, t, j: verdict_json(False, "só parede")
    assert reg.run("camera", {"acao": "procurar", "objeto": "caixa de areia"}, owner_ctx(agent)).ok
    # saíram as duas de antes e a da olhada que já estava em curso quando ela entrou; daí em diante, nenhuma (o teto seria 6)
    assert images_sent(agent.cloud) == 3 and agent.models.snapshot()["images_out"] == {"nuvem": 3}


def test_child_on_the_device_camera_and_web_content_block_image_egress(agent):
    cam = WorldCam(pans=3, tilts=1, at=(0, 0))
    reg, _ = cloud_world(agent, cam)
    kid = agent.store.upsert_entity("Bia", relation="filha")
    assert agent.parental.set_age(kid, 8) is not None

    class DeviceEyes:  # a câmera do aparelho por onde falam: vê o dono e a criança
        def present(self):
            return [(agent.owner.id, agent.owner.name), (kid.id, "Bia"), (None, None)]

    ctx = owner_ctx(agent)
    ctx.perception = DeviceEyes()
    assert reg.run("camera", {"acao": "ver"}, ctx).ok and agent.cloud.calls == []
    tainted = owner_ctx(agent)
    reg.note_human(tainted.channel)
    reg.note_web(tainted.channel)  # o Bip leu a internet depois da última fala de uma pessoa: uma página não manda imagem para fora
    assert reg.run("camera", {"acao": "ver"}, tainted).ok and agent.cloud.calls == []
    reg.note_human(tainted.channel)
    assert reg.run("camera", {"acao": "ver"}, tainted).ok and images_sent(agent.cloud) == 1


def test_person_is_told_when_an_image_left_even_if_the_cloud_did_not_answer(agent):
    cam = WorldCam(pans=3, tilts=1, at=(0, 0))
    reg, _ = cloud_world(agent, cam)
    agent.local.responder = lambda m, t, j: "Um quintal vazio."
    agent.cloud.chat = lambda *a, **k: (_ for _ in ()).throw(TimeoutError("prazo"))  # type: ignore[method-assign]
    res = reg.run("camera", {"acao": "ver"}, owner_ctx(agent))
    assert res.ok and "Um quintal vazio." in res.text and "1 imagem dessa câmera foi para a OpenAI" in res.text


# =============================================================================== o cadastro (painel › Câmeras)
SEEN = {"ip": "192.168.68.70", "serial": "JZVL00000000X", "model": "iME-360-C", "name": "iME-360-C-807E", "mac": ""}
OTHER = {"ip": "192.168.68.63", "serial": "JZVL00000001X", "model": "iME-360-C", "name": "iME-360-C-001X", "mac": ""}


def make_hub(tmp_path, *, net=None, found=None, clock=None):
    """Um cadastro em disco com rede de mentira: toda câmera criada fala com o mesmo `FakeNet`."""
    net, clock = net or FakeNet(), clock or Clock()
    store = CameraStore(tmp_path / "casa" / "cameras.json")
    seen = [SEEN, OTHER] if found is None else found
    hub = CameraHub(store=store, discover_fn=lambda: list(seen), clock=clock,
                    make=lambda cfg: IPCamera(cfg, discover_fn=lambda: list(seen), onvif=Onvif(cfg.user, cfg.password, post=net, get=net.get),
                                              clock=clock, sleep=lambda _s: None))
    return hub, net, clock


def test_registry_add_edit_remove_and_persist(tmp_path):
    hub, net, _ = make_hub(tmp_path)
    cam = hub.add(name="Câmera da sala", room="sala", host="JZVL00000000X", password="chave1")
    assert len(net.gets) == 1 and cam.label == "câmera da sala"  # a foto de teste foi tirada antes de gravar
    path = tmp_path / "casa" / "cameras.json"
    assert path.stat().st_mode & 0o777 == 0o600 and json.loads(path.read_text())["cameras"][0]["password"] == "chave1"
    assert hub.get("sala") is cam and hub.get("câmera da sala") is cam and hub.get(None) is cam  # pelo nome, pelo cômodo, a única

    for kw, why in (({"name": "câmera da sala", "host": "1.2.3.4"}, "já existe uma câmera chamada"), ({"name": "x", "host": "jzvl00000000x"}, "já está no cadastro"),
                    ({"name": "", "host": "1.2.3.4"}, "dê um nome"), ({"name": "x", "host": "a b"}, "o endereço é o NS"), ({"name": "x", "host": "1.2.3.4", "brand": "acme"}, "só câmeras Intelbras")):
        with pytest.raises(CameraInputError, match=why):
            hub.add(password="k", **kw)
    with pytest.raises(CameraInputError, match="faltam o usuário e a chave"):
        hub.add(name="x", host="1.2.3.4", password="")

    hub.update(cam.id, name="Sala de estar", room="sala")  # só nome/cômodo: a câmera nem é tocada
    assert len(net.gets) == 1 and hub.by_id(cam.id) is cam and cam.name == "Sala de estar"
    hub.update(cam.id, password="chave2")  # chave nova: câmera refeita e testada
    assert len(net.gets) == 2 and net.gets[-1][2] == "chave2" and hub.by_id(cam.id) is not cam
    hub.update(cam.id, room="varanda", password="")  # chave vazia = fica a que está
    assert hub.by_id(cam.id).cfg.password == "chave2" and hub.by_id(cam.id).cfg.room == "varanda"

    again, _, _ = make_hub(tmp_path)  # o Bip reiniciou: o cadastro voltou do disco
    assert [(c.name, c.cfg.room, c.cfg.host, c.cfg.password) for c in again.cameras] == [("Sala de estar", "varanda", "JZVL00000000X", "chave2")]
    assert again.remove(cam.id) and not again.remove(cam.id) and len(again) == 0
    assert json.loads(path.read_text()) == {"cameras": [], "ignored": []}
    with pytest.raises(CameraInputError, match="não encontrada"):
        again.update(cam.id, name="x")


def test_wrong_key_is_not_saved_and_attempts_are_limited(tmp_path):
    net = FakeNet(deny=True)
    hub, _, clock = make_hub(tmp_path, net=net)
    for _ in range(MAX_DENIALS):
        with pytest.raises(CameraAuthError, match="recusou a chave de acesso"):
            hub.add(name="sala", host="JZVL00000000X", password="errada")
    tries = len(net.gets) + len(net.calls)
    with pytest.raises(CameraAuthError, match=f"recusou {MAX_DENIALS} chaves seguidas"):  # a câmera trava a conta: o painel para de tentar
        hub.add(name="sala", host="JZVL00000000X", password="outra")
    assert len(net.gets) + len(net.calls) == tries and len(hub) == 0 and not (tmp_path / "casa" / "cameras.json").exists()
    clock.t += AUTH_COOLDOWN_S + 1
    net.deny = False
    assert hub.add(name="sala", host="JZVL00000000X", password="certa").name == "sala"


def test_offline_camera_can_be_saved_without_the_test(tmp_path):
    hub, net, _ = make_hub(tmp_path, found=[])
    with pytest.raises(CameraError, match="não achei a câmera") as err:
        hub.add(name="quintal", host="JZVL00000000X", password="k")
    assert not isinstance(err.value, (CameraAuthError, CameraInputError)) and len(hub) == 0
    cam = hub.add(name="quintal", host="JZVL00000000X", password="k", test=False)
    assert hub.status()[0]["state"] == "offline" and not net.gets and hub.by_id(cam.id) is cam


def test_status_and_cameras_found_on_the_network(tmp_path):
    hub, _, clock = make_hub(tmp_path)
    hub.add(name="sala", room="sala", host="JZVL00000000X", password="k")
    view = hub.view()
    assert "password" not in json.dumps(view) and '"k"' not in json.dumps(view)  # a chave nunca sai
    (st,) = view["cameras"]
    assert (st["state"], st["online"], st["ip"], st["model"], st["room"], st["brand_label"]) == ("online", True, "192.168.68.70", "iME-360-C", "sala", "Intelbras (Mibo)")
    assert view["found"] == [{"ip": "192.168.68.63", "serial": "JZVL00000001X", "model": "iME-360-C", "name": "iME-360-C-001X"}]  # a outra, sem cadastro
    assert view["brands"] == [{"key": "intelbras", "label": "Intelbras (Mibo)"}]
    hub.discover_fn = lambda: []  # as duas saíram da tomada: depois de um tempo sem responder, offline
    clock.t += 60
    view = hub.view()
    assert view["cameras"][0]["state"] == "offline" and view["found"] == []


def test_env_cameras_seed_the_registry_once(settings):
    settings.ipcams = "sala=admin:CHAVE@JZVL00000000X"
    hub, msg = build_cameras(settings)
    assert msg == "câmeras da casa: sala" and (hub.cameras[0].cfg.room, hub.cameras[0].cfg.seed) == ("sala", "JZVL00000000X")
    cid = hub.cameras[0].id
    hub.update(cid, name="Câmera da sala", host="192.168.68.70", test=False)  # editada no painel (até o endereço)
    hub2, _ = build_cameras(settings)  # reiniciou: não entra de novo pelo .env
    assert [(c.id, c.name, c.cfg.host) for c in hub2.cameras] == [(cid, "Câmera da sala", "192.168.68.70")]
    assert hub2.remove(cid)
    hub3, msg = build_cameras(settings)  # apagada no painel: o .env não a traz de volta
    assert len(hub3) == 0 and "nenhuma" in msg


# =============================================================================== as rotas do painel
@pytest.fixture
def panel(tmp_path):
    """Só as rotas das câmeras num app vazio: o `create_app` inteiro deixa duas threads vivas por app, e a suíte conta threads."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from brain.home.ipcam_api import install_cameras

    hub, net, _clock = make_hub(tmp_path)
    app = FastAPI()
    install_cameras(app, lambda: hub)
    return TestClient(app), hub, net


def test_api_add_list_edit_photo_remove(panel):
    client, hub, net = panel
    from brain.home.ipcam_api import cameras_summary

    assert client.get("/api/cameras").json()["cameras"] == [] and cameras_summary(lambda: hub) == {"total": 0}
    r = client.post("/api/cameras", json={"name": "Câmera da sala", "room": "sala", "brand": "intelbras", "host": "JZVL00000000X", "password": "chave1"})
    assert r.status_code == 200 and "chave1" not in r.text
    cid = r.json()["id"]
    assert [(c["name"], c["room"], c["state"]) for c in r.json()["cameras"]] == [("Câmera da sala", "sala", "online")]
    assert [f["serial"] for f in client.post("/api/cameras/scan").json()["found"]] == ["JZVL00000001X"]
    r = client.put(f"/api/cameras/{cid}", json={"room": "sala de estar"})
    assert r.status_code == 200 and r.json()["cameras"][0]["room"] == "sala de estar" and hub.by_id(cid).cfg.password == "chave1"
    r = client.get(f"/api/cameras/{cid}/foto.jpg")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content == net.photo
    assert cameras_summary(lambda: hub) == {"total": 1} and cameras_summary(lambda: None) is None
    assert client.delete(f"/api/cameras/{cid}").json()["cameras"] == [] and client.delete(f"/api/cameras/{cid}").status_code == 404
    assert client.get(f"/api/cameras/{cid}/foto.jpg").status_code == 404 and client.put("/api/cameras/zzz", json={"name": "x"}).status_code == 404


def test_api_errors_never_echo_the_key(panel):
    client, hub, net = panel
    net.deny = True
    r = client.post("/api/cameras", json={"name": "sala", "host": "JZVL00000000X", "password": "SEGREDO1"})
    assert r.status_code == 400 and r.json()["code"] == "chave" and "etiqueta" in r.json()["fix"] and "SEGREDO1" not in r.text and len(hub) == 0
    net.deny = False
    r = client.post("/api/cameras", json={"name": "quintal", "host": "JZVL00000009X", "password": "SEGREDO2"})  # não está na rede
    assert r.status_code == 502 and r.json()["code"] == "sem_resposta" and "SEGREDO2" not in r.text and len(hub) == 0
    r = client.post("/api/cameras", json={"name": "quintal", "host": "JZVL00000009X", "password": "SEGREDO2", "test": False})  # "salvar sem testar"
    assert r.status_code == 200 and r.json()["cameras"][0]["state"] == "offline"
    for bad in ({"name": 5, "host": "x", "password": "SEGREDO3"}, ["SEGREDO3"]):  # nunca 422 (que devolveria o corpo, com a chave)
        r = client.post("/api/cameras", json=bad)
        assert r.status_code == 400 and r.json()["code"] == "pedido_invalido" and "SEGREDO3" not in r.text
    r = client.post("/api/cameras", content='{"name": "x", "host": "1.2.3.4", "password": "k"}', headers={"Content-Type": "text/plain"})
    assert r.status_code == 400 and len(hub) == 1  # página de outro site não cadastra câmera
    assert client.post("/api/cameras", json={"name": "", "host": "1.2.3.4", "password": "k"}).json()["code"] == "invalido"


def test_voice_panel_cannot_reach_the_camera_registry():
    from brain.web.panel_tools import check_request

    for method, path in (("GET", "/api/cameras"), ("POST", "/api/cameras"), ("PUT", "/api/cameras/0a1b2c3d"), ("DELETE", "/api/cameras/0a1b2c3d"),
                         ("GET", "/api/cameras/0a1b2c3d/foto.jpg"), ("POST", "/api/%63ameras")):
        assert "fica no painel" in check_request(method, path), (method, path)
