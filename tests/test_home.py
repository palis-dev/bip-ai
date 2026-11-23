"""O Bip em casa: aparelhos sem cadastro, quem fala pela câmera do aparelho, de quem é cada aparelho, certificados,
a porta de entrada da API e as rotas do app."""

import io
import json
import plistlib
import stat
import time
import wave

import numpy as np
import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from brain.cli import build_fake_agent  # noqa: E402
from brain.home.api import HomeContext, access_level, is_home_network  # noqa: E402
from brain.home.devices import (  # noqa: E402
    COOKIE,
    INFER_SESSIONS,
    DeviceRegistry,
    device_kind,
)
from brain.home.eyes import EyesHub  # noqa: E402
from brain.home.net import host_names, is_loopback  # noqa: E402
from brain.home.sight import SightHub, parse_device_claim  # noqa: E402
from brain.home.speech import ServerSpeech, decode_wav, resample  # noqa: E402
from brain.home.voice import DeviceVoice  # noqa: E402
from brain.sim.perception import Face, Perception  # noqa: E402
from brain.web.app import create_app  # noqa: E402
from brain.web.events import EventBus  # noqa: E402

UA_IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
UA_ANDROID = "Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Mobile Safari/537.36"
FRAME = np.zeros((480, 640, 3), np.uint8)


def _vec(seed: int) -> np.ndarray:
    v = np.random.default_rng(seed).normal(size=128).astype(np.float32)
    return v / np.linalg.norm(v)


def _wav(seconds=1.0, rate=16000, freq=220.0) -> bytes:
    t = np.arange(int(seconds * rate)) / rate
    pcm = (np.sin(2 * np.pi * freq * t) * 0.3 * 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


def _jpeg() -> bytes:
    cv2 = pytest.importorskip("cv2")
    ok, jpg = cv2.imencode(".jpg", np.full((480, 640, 3), 90, np.uint8))
    assert ok
    return jpg.tobytes()


class FakeSTT:
    name = "fake-stt"

    def __init__(self, text="oi bip"):
        self.text = text
        self.calls = []

    def transcribe(self, audio, sample_rate=16000):
        self.calls.append((audio.size, sample_rate))
        return self.text


class StubFaces:
    """Detector falso: devolve os rostos que o teste mandar (um vetor de 128 números por rosto)."""

    recognizes = True

    def __init__(self):
        self.faces: list[tuple[np.ndarray, tuple[int, int, int, int]]] = []

    def show(self, *vecs, w=200):
        self.faces = [(v, (220 - i * 10, 120, w - i * 60, w - i * 60)) for i, v in enumerate(vecs)]

    def detect(self, frame):
        return [Face(box=b, score=0.99, embedding=v.copy()) for v, b in self.faces]


# =============================================================================== aparelhos sem cadastro
def test_registry_mints_silently_persists_and_forgets(tmp_path):
    path = tmp_path / "casa" / "aparelhos.json"
    reg = DeviceRegistry(path)
    dev, cookie = reg.ensure(None, user_agent=UA_IPHONE, ip="192.168.0.20")
    assert cookie.startswith(dev.id + ".") and dev.kind == "iphone" and dev.label == "iPhone" and dev.owner_id is None
    same, again = reg.ensure(cookie, user_agent=UA_IPHONE)
    assert same is dev and again is None  # já conhecido: nada de cookie novo
    assert reg.authenticate(dev.id + ".errado") is None and reg.authenticate("lixo") is None and reg.authenticate(None) is None
    assert cookie.split(".", 1)[1] not in path.read_text()  # no disco só o hash do segredo
    assert stat.S_IMODE(path.stat().st_mode) == 0o600

    reg.set_owner(dev.id, 7, "Lari", how="disse", gender="F")
    assert dev.label == "iPhone da Lari" and dev.public()["owner"]["how_label"] == "disse que é dele(a)" and not dev.owner_seen
    reg.update(dev.id, name="  iPad   da sala ", prefs={"view": "body"})
    assert dev.label == "iPad da sala" and dev.prefs == {"view": "body"}
    reloaded = DeviceRegistry(path)
    d2 = reloaded.authenticate(cookie)
    assert d2.owner_name == "Lari" and d2.name == "iPad da sala" and "token_hash" not in d2.public()
    reloaded.set_owner(dev.id, None)
    assert d2.owner_id is None and d2.label == "iPad da sala"
    assert reloaded.forget(dev.id) and not reloaded.forget(dev.id) and reloaded.authenticate(cookie) is None


def test_registry_infers_owner_from_camera_sightings(tmp_path):
    reg = DeviceRegistry(tmp_path / "a.json")
    dev, _ = reg.ensure(None, user_agent=UA_ANDROID)

    def session(eid, name):  # uma vista "em outro momento" (mais de 20 min depois)
        for rec in dev.sightings.values():
            rec["last"] = rec["last"] - 3600
        return reg.note_sighting(dev.id, eid, name)

    assert not session(5, "Lari") and dev.owner_id is None
    for _ in range(INFER_SESSIONS - 2):
        session(5, "Lari")
    assert dev.owner_id is None
    assert session(5, "Lari")  # 3 momentos diferentes, sempre ela → dona inferida
    assert dev.owner_id == 5 and dev.owner_how == "câmera" and dev.owner_seen
    assert reg.owner_trusted(dev, 5) and not reg.owner_trusted(dev, 1) and not reg.owner_trusted(None, 5)
    # quem disse vence a câmera: o dono definido não muda porque outra pessoa usou o aparelho muitas vezes
    reg.set_owner(dev.id, 1, "Leo", how="disse")
    assert not dev.owner_seen
    for _ in range(INFER_SESSIONS + 3):
        session(9, "Pedro")
    assert dev.owner_id == 1
    reg.note_sighting(dev.id, 1, "Leo")
    assert dev.owner_seen and reg.owner_trusted(dev, 1)  # o rosto do dono apareceu na câmera do aparelho dele


def test_device_kind_from_user_agent():
    assert device_kind(UA_IPHONE) == "iphone"
    assert device_kind(UA_ANDROID) == "android"
    assert device_kind("Mozilla/5.0 (Linux; Android 14; SM-X200) AppleWebKit/537.36 Safari/537.36") == "tablet"
    assert device_kind("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Mobile/15E148") == "ipad"
    assert device_kind("Mozilla/5.0 (SMART-TV; Linux; Tizen 7.0)") == "tv"
    assert device_kind("Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0)") == "mac"
    assert device_kind("") == "outro"


def test_device_claims_in_speech():
    c = parse_device_claim("Bip, esse celular é meu tá?")
    assert c.mine and not c.negated
    assert parse_device_claim("este é o meu iPad").mine
    assert parse_device_claim("tô falando pelo meu celular").mine
    assert parse_device_claim("esse celular não é meu").negated
    c = parse_device_claim("esse iPad é da Lari")
    assert not c.mine and c.name == "Lari"
    assert parse_device_claim("esse é o celular do Leo").name == "Leo"
    assert parse_device_claim("tô usando o celular da Lari").name == "Lari"
    assert parse_device_claim("meu celular quebrou ontem") is None
    assert parse_device_claim("o celular é da sala") is None
    assert parse_device_claim("oi Bip, tudo bem?") is None


def test_access_levels_and_home_network():
    assert access_level("/", "GET") == "public"
    assert access_level("/static/home/app.js", "GET") == "public"
    assert access_level("/api/home/hello", "GET") == "public"
    assert access_level("/ca.mobileconfig", "GET") == "public"
    assert access_level("/api/talk", "POST") == "device"
    assert access_level("/api/home/see", "POST") == "device"
    assert access_level("/api/state", "GET") == "device"
    assert access_level("/api/events", "GET") == "device"
    assert access_level("/api/home/devices", "GET") == "owner"
    assert access_level("/api/profile", "PUT") == "owner"
    assert access_level("/api/state", "POST") == "owner"
    assert access_level("/painel", "GET") == "owner"
    assert access_level("/api/selfcode/proposals/1/approve", "POST") == "owner"
    assert all(access_level(p, m) == "owner" for m, p in (("GET", "/api/boards"), ("PUT", "/api/boards/wifi"), ("POST", "/api/boards/usb/setup"),
                                                          ("GET", "/api/boards/job"), ("POST", "/api/boards/5ce522750714/forget")))  # placas: só do dono
    for ip in ("192.168.0.20", "10.0.0.7", "172.20.1.2", "127.0.0.1", "fe80::1", "fd00::5", "::ffff:192.168.1.4", "testclient"):
        assert is_home_network(ip), ip
    for ip in ("8.8.8.8", "200.147.67.142", "2001:4860:4860::8888", None, "evil.example"):
        assert not is_home_network(ip), ip


def test_net_helpers():
    assert is_loopback("127.0.0.1") and is_loopback("::1") and is_loopback("localhost")
    assert not is_loopback("192.168.0.10") and not is_loopback(None) and not is_loopback("testclient")
    names = host_names("bip")
    assert names[0] == "bip.local" and "localhost" in names


# =============================================================================== quem fala: a câmera do aparelho
@pytest.fixture
def sight(settings, tmp_path):
    agent = build_fake_agent(settings, "casa")
    lari = agent.store.upsert_entity("Lari", relation="noiva")
    agent.store.add_face(lari.id, _vec(1))
    agent.store.add_face(agent.owner.id, _vec(2))
    main = Perception(StubFaces())
    main.reload_faces(agent.store)
    eng = StubFaces()
    reg = DeviceRegistry(tmp_path / "aparelhos.json")
    events = []
    hub = SightHub(agent, settings, reg, main, eng, publish=lambda k, d: events.append((k, d)))
    dev, _ = reg.ensure(None, user_agent=UA_IPHONE)
    yield agent, hub, eng, reg, dev, lari, events
    agent.store.close()


def test_sight_recognizes_who_holds_the_device(sight):
    agent, hub, eng, reg, dev, lari, events = sight
    sp = hub.who(dev)
    assert sp.entity is None and sp.unknown and sp.via == "aparelho"  # sem câmera e sem dono: não sabe (e não chuta o Leo)
    eng.show(_vec(1))
    v = hub.see(dev, FRAME)
    assert v["sees"]["name"] == "Lari" and v["speaker"]["name"] == "Lari" and v["via"] == "aparelho:câmera" and v["face"]["w"] > 0.2
    with agent.lock:
        hub.apply(dev)
        assert agent.speaker.name == "Lari" and not agent.speaker_is_unknown and agent.speaker_info["via"] == "aparelho:câmera"
        block = agent._now_block()  # noqa: SLF001
    assert "Lari" in block and "câmera dele mostra Lari" in block and "de quem é este aparelho" in block
    assert all(p.via != "voz" for p in agent.presence)  # quem fala pelo celular não entra "na sala" do robô
    assert any(k == "home" and d.get("kind") == "visto" for k, d in events)

    # outro rosto: um quadro só não troca a pessoa (histerese); três quadros de um desconhecido, sim
    eng.show(_vec(77))
    assert hub.see(dev, FRAME)["sees"]["name"] == "Lari"
    hub.see(dev, FRAME)
    v = hub.see(dev, FRAME)
    assert v["sees"]["unknown"] and v["speaker"] is None and v["unknown"]
    with agent.lock:
        hub.apply(dev)
        assert agent.speaker_is_unknown and "ainda NÃO foi reconhecido" in agent._now_block()  # noqa: SLF001
    # rosto pequeno ao fundo não é quem segura o aparelho
    eng.show(_vec(2), w=30)
    for _ in range(3):
        v = hub.see(dev, FRAME)
    assert v["sees"]["unknown"]
    # câmera desligada: vale o dono do aparelho
    hub.stop_camera(dev)
    reg.set_owner(dev.id, lari.id, "Lari", how="disse")
    sp = hub.who(dev)
    assert sp.entity.name == "Lari" and sp.via == "aparelho"
    with agent.lock:
        hub.apply(None)  # o próprio notebook: volta a valer a câmera/voz do robô
        assert agent.voice_speaker is None and agent.channel_note is None


def test_device_ownership_from_conversation(sight):
    agent, hub, eng, reg, dev, lari, events = sight
    eng.show(_vec(1))
    hub.see(dev, FRAME)
    linker = hub.linker_for(dev)
    with agent.lock:
        hub.apply(dev)
        entity, msg = linker.handle_text("esse celular é meu")
    assert entity.name == "Lari" and "Lari" in msg
    assert dev.owner_id == lari.id and dev.owner_how == "disse" and dev.owner_seen  # a câmera viu a Lari dizendo
    assert any(k == "home" and d.get("kind") == "dono" for k, d in events)
    with agent.lock:
        linker.handle_text("esse celular não é meu")
    assert dev.owner_id is None
    with agent.lock:
        linker.handle_text("esse celular é do Leo")
    assert dev.owner_id == agent.owner.id and not reg.owner_trusted(dev, agent.owner.id)  # dizer não basta: precisa ver o Leo

    # alguém novo: "é meu" antes de dizer o nome → quando se apresenta, vira dono e o rosto que A CÂMERA DO APARELHO vê é guardado
    dev2, _ = reg.ensure(None, user_agent=UA_ANDROID)
    eng.show(_vec(55))
    for _ in range(3):
        hub.see(dev2, FRAME)
    l2 = hub.linker_for(dev2)
    with agent.lock:
        hub.apply(dev2)
        _, msg = l2.handle_text("esse tablet é meu")
        assert "pergunte o nome" in msg and dev2.owner_id is None
        ana, msg = l2.handle_text("eu sou a Ana")
    assert ana.name == "Ana" and dev2.owner_id == ana.id and dev2.owner_how == "disse"
    assert agent.store.count_faces(ana.id) == 1 and all(p.entity is None or p.entity.id != ana.id for p in agent.presence)
    v = hub.see(dev2, FRAME)
    assert v["sees"]["name"] == "Ana"  # o rosto guardado agora é reconhecido (inclusive pela câmera do robô)
    assert hub.main.identify(_vec(55))[1] == "Ana"
    # apresentação num aparelho sem dono: provável dono
    dev3, _ = reg.ensure(None, user_agent=UA_IPHONE)
    eng.show(_vec(66))
    for _ in range(3):
        hub.see(dev3, FRAME)
    with agent.lock:
        hub.apply(dev3)
        hub.linker_for(dev3).handle_text("oi, eu sou o Pedro")
    assert dev3.owner_name == "Pedro" and dev3.owner_how == "apresentação"
    # "esse iPad é da Lari" (dito por quem for) vale para o dono
    with agent.lock:
        hub.linker_for(dev3).handle_text("na verdade esse iphone é da Lari")
    assert dev3.owner_id == lari.id and dev3.label == "iPhone da Lari"  # noiva → ela


def test_device_owner_without_saved_face_is_assumed(sight):
    agent, hub, eng, reg, dev, lari, events = sight
    bia = agent.store.upsert_entity("Bia")
    reg.set_owner(dev.id, bia.id, "Bia", how="disse")
    eng.show(_vec(31))  # rosto desconhecido no celular da Bia, que ainda não tem rosto guardado
    for _ in range(3):
        hub.see(dev, FRAME)
    sp = hub.who(dev)
    assert sp.entity.name == "Bia" and sp.via == "aparelho"
    with agent.lock:
        hub.apply(dev)
        assert "deve ser Bia" in agent._now_block()  # noqa: SLF001


# =============================================================================== certificados
def test_certs_ca_leaf_san_reissue_and_mobileconfig(tmp_path):
    pytest.importorskip("cryptography")
    from cryptography import x509
    from cryptography.hazmat.primitives.asymmetric import ec

    from brain.home.certs import ensure_certs, mobileconfig

    d = tmp_path / "certs"
    b1 = ensure_certs(d, ["bip.local", "mac-do-leo.local", "localhost"], ["192.168.0.10"])
    assert b1.renewed and b1.cert.exists() and b1.key.exists() and b1.ca_der.exists()
    assert stat.S_IMODE(b1.key.stat().st_mode) == 0o600 and stat.S_IMODE((d / "ca.key").stat().st_mode) == 0o600
    chain = b1.cert.read_bytes()
    leaf = x509.load_pem_x509_certificate(chain)
    ca = x509.load_der_x509_certificate(b1.ca_der.read_bytes())
    san = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert {"bip.local", "mac-do-leo.local", "localhost"} <= set(san.get_values_for_type(x509.DNSName))
    assert {"192.168.0.10", "127.0.0.1"} <= {str(i) for i in san.get_values_for_type(x509.IPAddress)}
    assert leaf.issuer == ca.subject and ca.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
    ca.public_key().verify(leaf.signature, leaf.tbs_certificate_bytes, ec.ECDSA(leaf.signature_hash_algorithm))  # assinado pela casa
    days = (leaf.not_valid_after_utc - leaf.not_valid_before_utc).days if hasattr(leaf, "not_valid_after_utc") else 398
    assert days <= 398  # limite da Apple para certificados de servidor
    assert chain.count(b"BEGIN CERTIFICATE") == 2  # servidor + autoridade

    b2 = ensure_certs(d, ["bip.local", "localhost"], ["192.168.0.10"])
    assert not b2.renewed and b2.fingerprint == b1.fingerprint
    b3 = ensure_certs(d, ["bip.local", "localhost"], ["192.168.0.77"])  # IP novo: reemite o servidor, a autoridade fica
    assert b3.renewed and b3.fingerprint == b1.fingerprint
    leaf3 = x509.load_pem_x509_certificate(b3.cert.read_bytes())
    assert "192.168.0.77" in {str(i) for i in leaf3.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.IPAddress)}

    prof = plistlib.loads(mobileconfig(b1.ca_der.read_bytes(), robot="Bip"))
    payload = prof["PayloadContent"][0]
    assert prof["PayloadType"] == "Configuration" and payload["PayloadType"] == "com.apple.security.root"
    assert payload["PayloadContent"] == b1.ca_der.read_bytes()


# =============================================================================== olhos emprestados e voz local
class FakeLocalCam:
    def __init__(self):
        self.reads = 0
        self.closed = False

    def read(self):
        self.reads += 1
        return np.zeros((4, 4, 3), np.uint8)

    def close(self):
        self.closed = True


def test_eyes_hub_prefers_fresh_device_frames(monkeypatch):
    cam = FakeLocalCam()
    hub = EyesHub(local=cam)
    assert hub.source == "notebook" and hub.read() is not None and cam.reads == 1
    frame = np.full((8, 8, 3), 200, np.uint8)
    hub.push(frame, device_id="d1", device_name="iPad da sala")
    assert hub.source == "aparelho:iPad da sala" and hub.remote_active
    assert hub.read() is frame
    assert hub.read() is None and cam.reads == 1  # nada novo do aparelho: não volta para o notebook no meio
    hub.stop_remote("outro")
    assert hub.remote_active
    hub.stop_remote("d1")
    assert hub.source == "notebook" and hub.read() is not None and cam.reads == 2
    hub.push(frame, device_id="d1")
    later = time.time() + 60
    monkeypatch.setattr("brain.home.eyes.time.time", lambda: later)  # o aparelho parou de mandar
    assert not hub.remote_active and hub.read() is not None and cam.reads == 3
    hub.close()
    assert cam.closed
    assert EyesHub().read() is None and EyesHub().source == "nenhuma"


def test_eyes_hub_decodes_jpeg():
    cv2 = pytest.importorskip("cv2")
    hub = EyesHub()
    img = np.zeros((1080, 1440, 3), np.uint8)
    cv2.circle(img, (700, 500), 200, (255, 255, 255), -1)
    ok, jpg = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 60])
    assert ok
    w, h = hub.push_jpeg(jpg.tobytes(), device_id="d1", device_name="iPhone")
    assert max(w, h) == 960 and hub.read().shape[:2] == (h, w)  # reduzido: a percepção não precisa de mais
    with pytest.raises(ValueError):
        hub.push_jpeg(b"", device_id="d1")
    with pytest.raises(ValueError):
        hub.push_jpeg(b"nao e jpeg", device_id="d1")


def test_wav_decode_resample_and_server_stt(settings):
    data = _wav(1.0, rate=48000)
    x, rate = decode_wav(data)
    assert rate == 48000 and x.dtype == np.float32 and abs(x.size - 48000) <= 1 and 0.25 < np.abs(x).max() < 0.35
    y = resample(x, 48000, 16000)
    assert abs(y.size - 16000) <= 1
    stt = FakeSTT("qual é o meu nome?")
    settings.tts_backend = "none"
    sp = ServerSpeech(settings, stt=stt)
    assert sp.stt_available and not sp.tts_available and sp.tts_wav("oi") is None
    assert sp.transcribe_wav(data) == "qual é o meu nome?" and stt.calls[-1][1] == 16000
    assert sp.transcribe_wav(_wav(0.1)) == ""  # curto demais: nem chama o modelo
    with pytest.raises(ValueError):
        sp.decode(b"RIFFxxxxWAVE")


# =============================================================================== a API em modo casa
@pytest.fixture
def home(settings, tmp_path):
    settings.tts_backend = "none"
    agent = build_fake_agent(settings, "casa")
    lari = agent.store.upsert_entity("Lari", relation="noiva")
    agent.store.add_face(lari.id, _vec(1))
    agent.store.add_face(agent.owner.id, _vec(2))
    main = Perception(StubFaces())
    main.reload_faces(agent.store)
    eng = StubFaces()
    bus = EventBus()
    reg = DeviceRegistry(tmp_path / "casa" / "aparelhos.json")
    hub = SightHub(agent, settings, reg, main, eng, publish=lambda k, d: bus.publish(k, d))
    ctx = HomeContext(registry=reg, hub=hub, eyes=EyesHub(), speech=ServerSpeech(settings, stt=FakeSTT("oi bip, tudo bem?")),
                      http_url="http://192.168.0.10:8765", lan_urls=["http://192.168.0.10:8765"])
    app = create_app(agent, bus=bus, home=ctx)
    yield agent, bus, ctx, app, eng, lari
    agent.store.close()


def _client(app, ua=UA_IPHONE, *, open_app=True) -> TestClient:
    c = TestClient(app, headers={"User-Agent": ua})  # chega "de fora" ("testclient" é um aparelho da rede, não o notebook)
    if open_app:
        assert c.get("/").status_code == 200  # abrir o app já basta: sem código, sem cadastro
        assert COOKIE in c.cookies
    return c


def _show(c: TestClient, eng: StubFaces, *vecs, frames=3):
    eng.show(*vecs)
    out = None
    for _ in range(frames):
        r = c.post("/api/home/see", content=_jpeg(), headers={"Content-Type": "image/jpeg"})
        assert r.status_code == 200, r.text
        out = r.json()
    return out


def test_any_home_device_opens_the_app_without_registration(home):
    agent, _bus, ctx, app, eng, lari = home
    c = _client(app)
    hello = c.get("/api/home/hello").json()
    assert hello["home"] and not hello["owner_access"] and hello["device"]["kind"] == "iphone" and hello["camera"] == "aparelho"
    assert hello["person"] is None and hello["recognizes"]
    assert c.get("/api/state").status_code == 200
    man = c.get("/manifest.webmanifest")
    assert man.status_code == 200 and man.json()["display"] == "standalone" and len(man.json()["icons"]) == 3
    assert c.get("/sw.js").headers["service-worker-allowed"] == "/"
    icon = c.get("/icons/icon-192.png")
    assert icon.status_code == 200 and icon.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert c.get("/apple-touch-icon.png").status_code == 200 and c.get("/icons/..%2Fapp.js").status_code == 404
    assert c.get("/static/home/app.js").status_code == 200 and c.get("/static/home/app.css").status_code == 200
    assert c.get("/ca.crt").status_code == 404  # HTTPS desligado neste teste
    # só o dono: painel e aparelhos
    r = c.get("/painel", follow_redirects=False)
    assert r.status_code == 303 and "so-dono" in r.headers["location"]
    assert c.get("/api/home/devices").status_code == 403
    assert c.put("/api/profile", json={"voice": "cedar"}).status_code == 403
    # sem o identificador (cookie apagado): a API pede para recarregar, e recarregar resolve
    bare = TestClient(app)
    r = bare.post("/api/talk", json={"text": "oi"})
    assert r.status_code == 401 and r.json()["reload"] is True
    assert bare.get("/").status_code == 200 and bare.post("/api/talk", json={"text": "oi"}).status_code == 200
    assert len(ctx.registry.list()) == 2


def test_requests_from_outside_the_home_network_are_refused(home):
    agent, _bus, ctx, app, eng, lari = home
    try:
        c = TestClient(app, client=("200.147.67.142", 50000))
    except TypeError:
        pytest.skip("Starlette antigo: TestClient sem client=")
    assert c.get("/").status_code == 403
    assert c.get("/api/home/hello").status_code == 403
    assert ctx.registry.list() == []


def test_the_device_camera_says_who_is_talking(home):
    agent, bus, ctx, app, eng, lari = home
    c = _client(app, UA_ANDROID)
    v = _show(c, eng, _vec(1))
    assert v["sees"]["name"] == "Lari" and v["speaker"]["name"] == "Lari" and v["via"] == "aparelho:câmera"
    assert c.get("/api/home/hello").json()["person"]["name"] == "Lari"
    r = c.post("/api/talk", json={"text": "oi Bip, tudo bem?"})
    assert r.status_code == 200, r.text
    eps = agent.store.recent_episodes(agent.session_id, 4)
    user_ep = next(e for e in eps if e.role == "user" and e.text == "oi Bip, tudo bem?")
    assert user_ep.speaker_id == lari.id  # a fala é da Lari (rosto), não do dono
    assert c.get("/api/home/history").json()["items"]  # quem o Bip conhece lê a conversa da casa
    # a Lari diz que o celular é dela: o Bip associa (e a câmera confirma)
    c.post("/api/talk", json={"text": "esse celular é meu, viu?"})
    dev = ctx.registry.list()[0]
    assert dev.owner_id == lari.id and dev.owner_how == "disse" and dev.owner_seen and dev.label.startswith("celular d") and dev.label.endswith("Lari")
    # outra pessoa pega o celular da Lari: quem fala é quem a câmera vê
    v = _show(c, eng, _vec(2))
    assert v["speaker"]["name"] == "Leo"
    c.post("/api/talk", json={"text": "agora sou eu aqui"})
    eps = agent.store.recent_episodes(agent.session_id, 6)
    assert next(e for e in eps if e.text == "agora sou eu aqui").speaker_id == agent.owner.id
    # alguém que o Bip não conhece: não lê a conversa da casa
    _show(c, eng, _vec(99))
    assert c.get("/api/home/history").json() == {"items": [], "hidden": True}
    assert c.delete("/api/home/see").json()["ok"]
    assert c.get("/api/home/hello").json()["person"]["name"] == "Lari"  # câmera desligada: vale a dona do aparelho


def test_owner_access_needs_the_owner_seen_on_his_device(home):
    agent, bus, ctx, app, eng, lari = home
    c = _client(app)
    c.post("/api/talk", json={"text": "esse celular é do Leo"})
    assert ctx.registry.list()[0].owner_id == agent.owner.id
    assert c.get("/api/home/devices").status_code == 403  # dizer não basta
    _show(c, eng, _vec(2))  # a câmera vê o Leo
    assert c.get("/api/home/hello").json()["owner_access"]
    assert c.get("/painel").status_code == 200
    data = c.get("/api/home/devices").json()
    assert data["open_url"] == "http://192.168.0.10:8765" and data["devices"][0]["owner"]["seen"] and data["devices"][0]["now"]["sees"]["name"] == "Leo"
    did = data["devices"][0]["id"]
    # o dono corrige / esquece aparelhos
    other = _client(app, UA_ANDROID)
    oid = next(d["id"] for d in c.get("/api/home/devices").json()["devices"] if d["id"] != did)
    out = c.put(f"/api/home/devices/{oid}", json={"owner_id": lari.id, "name": "Galaxy"}).json()
    assert out["owner"]["name"] == "Lari" and out["owner"]["how"] == "dono definiu" and out["label"] == "Galaxy"
    assert c.put(f"/api/home/devices/{oid}", json={"owner_id": 9999}).status_code == 404
    assert c.delete(f"/api/home/devices/{oid}").json()["ok"]
    assert other.post("/api/talk", json={"text": "oi"}).status_code == 401  # esquecido: recomeça do zero ao abrir o app
    assert c.delete(f"/api/home/devices/{oid}").status_code == 404
    # sem o Leo na câmera e com o rosto confirmado antes, o aparelho dele continua sendo do dono
    c.delete("/api/home/see")
    assert c.get("/api/home/devices").status_code == 200


def test_notebook_itself_is_owner(home):
    agent, _bus, ctx, app, eng, lari = home
    ctx.trusted_ips.add("testclient")  # como se o pedido viesse do IP do próprio notebook
    c = _client(app, open_app=False)
    hello = c.get("/api/home/hello").json()
    assert hello["local"] and hello["owner_access"] and hello["camera"] == "notebook" and hello["device"]["id"] == "notebook"
    assert c.get("/api/home/devices").status_code == 200 and c.get("/painel").status_code == 200
    assert ctx.registry.list() == []  # o notebook não vira "aparelho"


def test_open_mode_without_registry(settings):
    agent = build_fake_agent(settings, "aberto")
    app = create_app(agent, bus=EventBus())
    c = TestClient(app)
    hello = c.get("/api/home/hello").json()
    assert hello["owner_access"] and hello["home"] is False and hello["camera"] == "notebook"
    assert c.get("/api/state").status_code == 200 and c.get("/painel").status_code == 200
    agent.store.close()


def test_talk_hear_tts_and_history(home):
    agent, bus, ctx, app, eng, lari = home
    c = _client(app)
    _show(c, eng, _vec(2))
    r = c.post("/api/talk", json={"text": "oi Bip, tudo bem?"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["text"] and out["emotion"] and out["tts"] is False
    assert any(e["kind"] == "reply" and e["data"]["user"] == "oi Bip, tudo bem?" and e["data"]["device_id"] for e in bus.history)
    assert c.post("/api/talk", json={"text": "   "}).status_code == 400
    items = c.get("/api/home/history").json()["items"]
    assert [i["role"] for i in items[-2:]] == ["user", "robot"] and items[-2]["text"] == "oi Bip, tudo bem?"  # do mais antigo ao mais novo

    heard = c.post("/api/hear", content=_wav(1.0, rate=44100), headers={"Content-Type": "audio/wav"})
    assert heard.status_code == 200 and heard.json()["text"] == "oi bip, tudo bem?"
    assert c.post("/api/hear", content=b"", headers={"Content-Type": "audio/wav"}).status_code == 400
    assert c.post("/api/hear", content=b"RIFFxxxxWAVE", headers={"Content-Type": "audio/wav"}).status_code == 400
    assert c.get("/api/tts", params={"text": "oi"}).status_code == 503  # sem voz no notebook: o app usa a do navegador
    from brain.sim.voice import NullSTT

    ctx.speech = ServerSpeech(agent.s, stt=NullSTT())
    assert c.post("/api/hear", content=_wav(), headers={"Content-Type": "audio/wav"}).status_code == 503


def test_voice_events_tools_and_state_from_a_device(home):
    agent, bus, ctx, app, eng, lari = home
    c = _client(app, UA_ANDROID)
    assert c.post("/api/voice/session").status_code == 503  # sem OPENAI_API_KEY: o app cai para a voz local
    _show(c, eng, _vec(1))
    r = c.post("/api/voice/event", json={"role": "user", "text": "eu adoro pizza de calabresa"})
    assert r.status_code == 200 and r.json()["speaker"] == "Lari" and r.json()["refresh"] and "Lari" in r.json()["instructions"]
    assert agent.voice_speaker.via == "aparelho:câmera" and all(p.via != "voz" for p in agent.presence)
    r = c.post("/api/voice/event", json={"role": "robot", "text": "Que delícia! Pizza é demais!"})
    assert r.status_code == 200 and r.json()["emotion"]
    eps = agent.store.recent_episodes(agent.session_id, 4)
    assert [e.text for e in eps][-2:] == ["eu adoro pizza de calabresa", "Que delícia! Pizza é demais!"]
    tr = [e["data"] for e in bus.history if e["kind"] == "transcript"]
    assert tr[-2]["role"] == "user" and tr[-2]["speaker"] == "Lari" and tr[-1]["role"] == "robot" and tr[-1]["device_id"] != "notebook"
    assert c.post("/api/voice/event", json={"role": "sistema", "text": "x"}).status_code == 400
    # mesma pessoa de novo: as instruções da sessão não precisam ser refeitas
    assert c.post("/api/voice/event", json={"role": "user", "text": "e você?"}).json()["refresh"] is False

    out = c.post("/api/voice/tool", json={"name": "quem_esta_aqui", "arguments": "{}"}).json()
    assert "Lari" in out["result"] and out["refresh"] is False
    out = c.post("/api/voice/tool", json={"name": "lembrar", "arguments": json.dumps({"fato": "gosta de pizza de calabresa", "sobre": "eu"})}).json()
    assert "calabresa" in out["result"] and out["refresh"] and "instructions" in out
    assert any("calabresa" in f.text for f in agent.store.list_facts(entity_id=lari.id))
    out = c.post("/api/voice/tool", json={"name": "este_aparelho", "arguments": {"meu": True}}).json()
    assert "Lari" in out["result"] and ctx.registry.list()[0].owner_id == lari.id
    out = c.post("/api/voice/tool", json={"name": "mudar_meu_codigo", "arguments": {"titulo": "x"}}).json()
    assert "intenção" not in out["result"]  # só o dono mexe no código do Bip — e quem fala é a Lari
    assert "indisponível" in c.post("/api/voice/tool", json={"name": "rm_rf", "arguments": {}}).json()["result"]

    assert c.post("/api/voice/state", json={"mode": "speaking"}).json()["ok"]
    assert next(iter(ctx.voice_states.values()))[0] == "speaking"
    assert c.post("/api/voice/state", json={"mode": "dançando"}).status_code == 400


def test_device_voice_tools_and_session(home):
    agent, _bus, ctx, _app, eng, lari = home
    voice = DeviceVoice(agent, agent.s, None, hub=ctx.hub)
    dev, _ = ctx.registry.ensure(None, user_agent=UA_IPHONE)
    names = {t["name"] for t in voice.tools_for(dev)}
    assert {"este_aparelho", "apresentar", "olhar", "mudar_meu_codigo"} <= names  # quem pode o quê é checado por quem fala
    assert "este_aparelho" not in {t["name"] for t in voice.tools_for(None)}
    sess = voice.session(dev)
    assert sess["type"] == "realtime" and sess["audio"]["input"]["noise_reduction"]["type"] == "near_field"
    assert "iPhone" in sess["instructions"] and sess["audio"]["output"]["voice"] == agent.profile.voice


def test_voice_do_aparelho_e_governada_pelo_cerebro(home):
    agent, _bus, ctx, app, eng, lari = home
    voice = DeviceVoice(agent, agent.s, None, hub=ctx.hub)
    dev, _ = ctx.registry.ensure(None, user_agent=UA_IPHONE)
    assert voice.governed and voice.session(dev)["audio"]["input"]["turn_detection"]["create_response"] is False  # o app libera a resposta
    fast = DeviceVoice(agent, agent.s.model_copy(update={"voice_governance": "fast"}), None, hub=ctx.hub)
    assert not fast.governed and fast.session(dev)["audio"]["input"]["turn_detection"]["create_response"] is True
    assert voice.session(dev)["instructions"].startswith("## Quem manda em você")
    # a cada fala o app recebe as instruções com o resumo do cérebro para ESTA resposta (mesmo sem mudança de quem fala)
    c = _client(app, UA_ANDROID)
    _show(c, eng, _vec(1))
    out = c.post("/api/voice/event", json={"role": "user", "text": "oi Bip, tudo bem?"}).json()
    assert out["instructions"].startswith("## Quem manda em você")
    # a fala do robô fora do perfil é auditada e vira correção no próximo turno
    r = c.post("/api/voice/event", json={"role": "robot", "text": "Claro! Como posso ajudar você hoje?"}).json()
    assert r["drift"] == ["tom_de_assistente"]
    nxt = c.post("/api/voice/event", json={"role": "user", "text": "me conta uma coisa"}).json()["instructions"]
    assert "## Para esta fala" in nxt and "você falou como assistente" in nxt


def test_borrowed_camera_frames(home):
    pytest.importorskip("cv2")
    agent, _bus, ctx, app, eng, lari = home
    c = _client(app)
    r = c.post("/api/home/see?olhos=1&ident=0", content=_jpeg(), headers={"Content-Type": "image/jpeg"})
    assert r.status_code == 200 and r.json()["eyes"] and r.json()["sees"] is None
    assert ctx.eyes.remote_active and ctx.eyes.read().shape == (480, 640, 3)
    assert c.post("/api/home/see", content=b"oops", headers={"Content-Type": "image/jpeg"}).status_code == 400
    assert c.get("/api/home/now").json()["eyes"]["remote_active"]
    r = c.post("/api/vision/frame", content=_jpeg(), headers={"Content-Type": "image/jpeg"})
    assert r.status_code == 200 and r.json()["size"] == [640, 480] and r.json()["source"].startswith("aparelho:")
    assert c.delete("/api/home/see").json()["ok"] and ctx.eyes.source == "nenhuma"


def test_talk_through_the_headless_simulator_uses_the_device_camera(settings, tmp_path):
    """No modo casa a fala de um aparelho entra na mesma fila do simulador; "sou a Ana" guarda o rosto que A CÂMERA DO
    APARELHO vê — não o da câmera do notebook."""
    pytest.importorskip("cv2")
    from brain.sim.camera import FakeCamera
    from brain.sim.run import Simulator

    settings.tts_backend = "none"
    agent = build_fake_agent(settings, "casa")
    agent.store.add_face(agent.owner.id, _vec(2))
    robot_eyes = StubFaces()
    robot_eyes.show(_vec(2))  # o Leo está na frente do notebook
    sim = Simulator(agent, Perception(robot_eyes), FakeCamera(), settings, window=None, recorder=None, stt=None, tts=None,
                    proactive=False, describe_unknown=False, debug=False)
    sim.perception.reload_faces(agent.store)
    sim.perception.step(FRAME)
    bus = EventBus()
    sim.events = bus
    eng = StubFaces()
    reg = DeviceRegistry(tmp_path / "aparelhos.json")
    hub = SightHub(agent, settings, reg, sim.perception, eng, publish=lambda k, d: bus.publish(k, d))
    ctx = HomeContext(registry=reg, hub=hub, speech=ServerSpeech(settings, stt=FakeSTT()))
    app = create_app(agent, sim=sim, bus=bus, home=ctx)
    try:
        c = _client(app)
        _show(c, eng, _vec(42))  # alguém novo no celular
        r = c.post("/api/talk", json={"text": "oi, eu sou a Ana"})
        assert r.status_code == 200, r.text
        ana = agent.store.find_entity("Ana")
        assert ana is not None and agent.store.count_faces(ana.id) == 1
        assert sim.perception.identify(_vec(42))[1] == "Ana" and sim.perception.identify(_vec(2))[1] == agent.owner.name
        assert reg.list()[0].owner_id == ana.id  # se apresentou por um aparelho sem dono: provável dona
        sim.drain(2.0)
        sim._drain_output()  # noqa: SLF001
        assert sim.state.subtitle == r.json()["text"]
        assert any(e["kind"] == "reply" and e["data"]["device_id"] == reg.list()[0].id for e in bus.history)
    finally:
        sim.loop.stop(timeout=1.0)
        agent.store.close()


def test_device_voice_web_search_is_public_only(home, monkeypatch):
    agent, _bus, ctx, _app, eng, lari = home
    voice = DeviceVoice(agent, agent.s, None, hub=ctx.hub)
    dev, _ = ctx.registry.ensure(None, user_agent=UA_IPHONE)
    assert "buscar_internet" not in {t["name"] for t in voice.tools_for(dev)}
    assert "indisponível" in voice.tool("buscar_internet", {"consulta": "previsão do tempo"}, dev)["result"]  # desligada: nem é oferecida
    agent.s.search_enabled = True
    seen = []

    async def fake_search(query, *, timeout_s, max_results, transport=None):
        seen.append(query)
        return 'Resultados públicos: [{"titulo": "Tempo", "fonte": "https://exemplo.com"}]'

    monkeypatch.setattr("brain.home.voice.search_web", fake_search)
    assert "buscar_internet" in {t["name"] for t in voice.tools_for(dev)}
    assert "exemplo.com" in voice.tool("buscar_internet", {"consulta": "previsão do tempo em BH"}, dev)["result"]
    assert "recusada" in voice.tool("buscar_internet", {"consulta": "o que a Lari gosta"}, dev)["result"]  # nome da família não sai
    assert seen == ["previsão do tempo em BH"]


# =============================================================================== a voz de cada fala (quem fala, sem presumir o dono)
class TagVoice:
    """Motor de voz falso: a 'voz' de cada fala é o vetor que o teste escolher."""

    name, dim, threshold = "fake:voz", 128, 0.55

    def __init__(self):
        self.voice: np.ndarray | None = None

    def embed(self, audio, sr):
        return None if self.voice is None else self.voice.copy()


def _near(base: np.ndarray, cos: float, seed: int) -> np.ndarray:
    r = _vec(500 + seed)
    r = r - float(r @ base) * base
    r /= np.linalg.norm(r)
    return (cos * base + np.sqrt(1 - cos * cos) * r).astype(np.float32)


def _speech_wav(seconds=2.0, rate=16000) -> bytes:
    """`seconds` de fala (ruído) entre dois silêncios, como o app manda no fim de cada fala."""
    quiet = np.zeros(rate // 2, dtype=np.float32)
    x = np.concatenate([quiet, 0.2 * np.random.default_rng(3).normal(size=int(rate * seconds)).astype(np.float32), quiet])
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
    return buf.getvalue()


def _voices(agent, *people):
    """Liga o reconhecimento de voz e guarda a voz apresentada por cada pessoa: devolve (motor, [voz de cada uma])."""
    from brain.sim.voiceid import VoiceIdentifier

    eng = TagVoice()
    agent.voiceid = VoiceIdentifier(agent, eng, agent.s)
    voices = []
    for n, person in enumerate(people):
        v = _vec(40 + n)
        voices.append(v)
        for i in range(3):
            agent.store.add_voice(person.id, _near(v, 0.99, 10 * n + i), engine=eng.name, source="apresentacao")
    return eng, voices


WAV = {"Content-Type": "audio/wav"}


def test_the_notebook_hears_each_spoken_turn_and_does_not_assume_the_owner(home):
    agent, bus, ctx, app, _faces, lari = home
    eng, (leo_voice,) = _voices(agent, agent.owner)
    stranger = _near(leo_voice, 0.1, 1)
    ctx.trusted_ips.add("testclient")  # o app aberto no próprio notebook
    c = _client(app, open_app=False)
    owner = agent.owner.name

    # outra voz, fora da câmera, pergunta "quem sou eu?": antes o áudio nem chegava ao notebook e o Bip respondia como se fosse o dono
    eng.voice = stranger
    r = c.post("/api/voice/audio?turn=t1", content=_speech_wav(2.0), headers=WAV)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["unknown"] and out["speaker"] is None and out["voice"]["decision"] == "desconhecido"
    assert "NÃO é de ninguém que você conhece" in out["instructions"]  # a sessão fica sabendo antes de responder
    ev = c.post("/api/voice/event", json={"role": "user", "text": "quem sou eu?", "spoken": True, "turn": "t1"}).json()
    assert ev["speaker"] == "alguém" and "NÃO é de ninguém que você conhece" in ev["instructions"]
    assert agent.store.recent_episodes(agent.session_id, 1)[0].speaker_id is None  # a fala não é atribuída ao dono
    assert any(e["kind"] == "speaker" and e["data"]["speaker"]["unknown"] for e in bus.history)

    # a voz do dono: reconhecida, e a sessão é avisada da troca
    eng.voice = _near(leo_voice, 0.95, 2)
    out = c.post("/api/voice/audio?turn=t2", content=_speech_wav(2.0), headers=WAV).json()
    assert out["speaker"] == owner and not out["unknown"] and out["voice"]["decision"] == "conhecido" and owner in out["instructions"]
    ev = c.post("/api/voice/event", json={"role": "user", "text": "e agora, quem sou eu?", "spoken": True, "turn": "t2"}).json()
    assert ev["speaker"] == owner and agent.store.recent_episodes(agent.session_id, 1)[0].speaker_id == agent.owner.id
    # mesma pessoa: nada a avisar
    assert "instructions" not in c.post("/api/voice/audio?turn=t3", content=_speech_wav(2.0), headers=WAV).json()

    # fala curta ("quem sou eu?") com outra voz logo depois: não herda o dono
    eng.voice = stranger
    out = c.post("/api/voice/audio?turn=t4", content=_speech_wav(0.7), headers=WAV).json()
    assert out["unknown"] and out["voice"]["decision"] == "curto" and out["voice"]["outcome"] == "nao_conferida"
    assert "NÃO conseguiu conferir quem está falando" in out["instructions"]

    # falou, mas o áudio desta fala não chegou (e ninguém vinha falando há pouco): também não presume o dono
    eng.voice = _near(leo_voice, 0.95, 2)
    c.post("/api/voice/audio?turn=t5", content=_speech_wav(2.0), headers=WAV)
    assert c.post("/api/voice/event", json={"role": "user", "text": "oi", "spoken": True, "turn": "t5"}).json()["speaker"] == owner
    agent.voice_speaker.ts -= agent.s.voice_id_carry_s + 1
    ev = c.post("/api/voice/event", json={"role": "user", "text": "quem sou eu?", "spoken": True, "turn": "t6"}).json()
    assert ev["speaker"] == "alguém" and "NÃO conseguiu conferir" in ev["instructions"]

    # a voz local (o notebook transcreve) confere a voz do mesmo jeito
    heard = c.post("/api/hear", content=_speech_wav(2.0), headers=WAV).json()
    assert heard["voice"]["decision"] == "conhecido" and agent.speaker.id == agent.owner.id and not agent.speaker_is_unknown

    assert c.post("/api/voice/audio", content=b"RIFFxxxxWAVE", headers=WAV).status_code == 400
    assert c.post("/api/voice/audio", content=b"", headers=WAV).status_code == 400


def test_typed_text_and_no_voice_engine_keep_the_notebook_default(home):
    agent, _bus, ctx, app, _faces, _lari = home
    ctx.trusted_ips.add("testclient")
    c = _client(app, open_app=False)
    owner = agent.owner.name
    # sem reconhecimento de voz instalado, falar pelo notebook continua valendo o padrão (não há como conferir)
    assert c.post("/api/voice/event", json={"role": "user", "text": "oi", "spoken": True}).json()["speaker"] == owner
    assert c.post("/api/voice/audio", content=_speech_wav(2.0), headers=WAV).json() == {"voice": None, "speaker": owner, "unknown": False}
    # com ele, o que é DIGITADO no notebook continua sendo do dono; só a fala precisa da voz
    _voices(agent, agent.owner)
    assert c.post("/api/voice/event", json={"role": "user", "text": "oi de novo"}).json()["speaker"] == owner
    assert c.post("/api/voice/event", json={"role": "user", "text": "e falando?", "spoken": True}).json()["speaker"] == "alguém"


def test_an_unknown_voice_on_a_device_is_not_its_owner(home):
    agent, _bus, ctx, app, faces, lari = home
    eng, (leo_voice,) = _voices(agent, agent.owner)
    stranger = _near(leo_voice, 0.1, 1)
    c = _client(app)  # o celular da Lari, com a câmera desligada
    dev = ctx.registry.list()[0]
    ctx.registry.set_owner(dev.id, lari.id, "Lari", how="disse", gender="F")

    # o Bip ainda não conhece a voz da Lari: uma voz que não bate com ninguém não desmente a dona do aparelho
    eng.voice = stranger
    out = c.post("/api/voice/audio?turn=a1", content=_speech_wav(2.0), headers=WAV).json()
    assert out["speaker"] == "Lari" and not out["unknown"] and out["voice"]["decision"] == "desconhecido"

    # conhecendo a voz dela: outra pessoa pegou o celular
    lari_voice = _vec(77)
    for i in range(2):
        agent.store.add_voice(lari.id, _near(lari_voice, 0.99, 70 + i), engine=eng.name, source="apresentacao")
    out = c.post("/api/voice/audio?turn=a2", content=_speech_wav(2.0), headers=WAV).json()
    assert out["unknown"] and out["speaker"] is None and "a voz não é de ninguém que você conhece" in out["instructions"]
    ev = c.post("/api/voice/event", json={"role": "user", "text": "quem sou eu?", "spoken": True, "turn": "a2"}).json()
    assert ev["speaker"] == "alguém" and agent.voice_speaker.via == "aparelho:voz" and agent.voice_speaker.unknown
    # painel por voz e afins: só o dono reconhecido — uma voz desconhecida não passa
    assert agent.speaker_is_unknown

    # a voz da Lari
    eng.voice = _near(lari_voice, 0.95, 5)
    out = c.post("/api/voice/audio?turn=a3", content=_speech_wav(2.0), headers=WAV).json()
    assert out["speaker"] == "Lari" and c.post("/api/voice/event", json={"role": "user", "text": "oi", "spoken": True, "turn": "a3"}).json()["speaker"] == "Lari"
    assert agent.voice_speaker.via == "aparelho:voz" and not agent.voice_speaker.unknown

    # o rosto na câmera do aparelho continua mandando: a voz estranha com a Lari na frente da câmera é a Lari
    eng.voice = stranger
    c.post("/api/voice/audio?turn=a4", content=_speech_wav(2.0), headers=WAV)
    _show(c, faces, _vec(1))
    assert c.post("/api/voice/event", json={"role": "user", "text": "sou eu", "spoken": True, "turn": "a4"}).json()["speaker"] == "Lari"
    assert agent.voice_speaker.via == "aparelho:câmera"
