"""Placas: as rotas `/api/boards…`, quem pode chamá-las (dono, canal seguro, voz) e a ligação do gerente no simulador.

O gerente é o de verdade, montado com os dublês (placa falsa na ponta do cabo, esptool falso, cadastro e cofre em `tmp_path`,
escuta sem thread): nenhuma porta serial nem UDP é aberta.
"""

import json
import threading
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from brain.body import GasLink  # noqa: E402
from brain.boards import BoardManager  # noqa: E402
from brain.boards.api import INSECURE, OFF  # noqa: E402
from brain.boards.fake import FAKE_FACE_PORT, FAKE_PORT, FakeNodeBoard, FakeRunner, fake_comports, fake_flasher, fake_opener  # noqa: E402
from brain.boards.link import BoardsLink  # noqa: E402
from brain.boards.registry import BoardRegistry, WifiVault  # noqa: E402
from brain.boards.usb import PortGuard  # noqa: E402
from brain.cli import build_fake_agent  # noqa: E402
from brain.home.api import HomeContext, access_level  # noqa: E402
from brain.home.devices import COOKIE, DeviceRegistry  # noqa: E402
from brain.web import panel_tools  # noqa: E402
from brain.web.app import create_app  # noqa: E402
from brain.web.events import EventBus  # noqa: E402
from brain.web.panel_tools import PanelOperator, check_request  # noqa: E402

SENTINEL = "S3nh@-sentinela-ç"
SSID = "RedeDeTeste"
BID = "5ce522750714"
IP = "192.168.68.57"
NAME = "Gás da cozinha"
UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
SNAPSHOT_KEYS = {"boards", "unknown", "legacy", "usb", "wired", "wifi", "roles", "tools", "listening", "port", "last_error", "job"}
JOB_KEYS = {"id", "kind", "port", "status", "phase", "progress", "log", "result", "error", "error_code", "fix", "warning"}
EVENT_KEYS = {"kind", "id", "status", "phase", "progress"}
# (método, caminho, corpo): todas as rotas das placas
ROUTES = [("GET", "/api/boards", None), ("GET", "/api/boards/wifi", None), ("PUT", "/api/boards/wifi", {"ssid": SSID, "password": SENTINEL}),
          ("DELETE", "/api/boards/wifi", None), ("POST", "/api/boards/usb/probe", {"port": FAKE_PORT}),
          ("POST", "/api/boards/usb/setup", {"port": FAKE_PORT, "name": NAME, "role": "gas"}), ("GET", "/api/boards/job", None),
          ("POST", "/api/boards/job/cancel", None), ("PUT", f"/api/boards/{BID}", {"name": "X"}), ("POST", f"/api/boards/{BID}/forget", None)]


class RecBus(EventBus):
    """O barramento de verdade, guardando também o que sai com keep=False (que não entra em `history`)."""

    def __init__(self) -> None:
        super().__init__()
        self.all: list[dict] = []

    def publish(self, kind, data=None, *, keep=True):
        self.all.append({"kind": kind, "data": dict(data or {}), "keep": keep})
        return super().publish(kind, data, keep=keep)


def _manager(tmp_path, board=None, name="casa") -> BoardManager:
    board = board or FakeNodeBoard(kind="muda")
    board.sees(SSID)
    registry = BoardRegistry(tmp_path / name / "placas.json")
    link = BoardsLink(registry, 8268, start=False)
    flasher = fake_flasher(board, tmp_path / name / "pronto", runner=FakeRunner(board), comports=fake_comports)
    m = BoardManager(SimpleNamespace(), registry, WifiVault(tmp_path / name / "wifi.json"), link, PortGuard(None, None), flasher,
                     opener=fake_opener({FAKE_PORT: board}), comports=fake_comports)
    m.IDENTIFY_S, m.BEAT_S, m.WATCH_S, m.USB_CACHE_S = 0.4, 15.0, 0.1, 0.0
    m.fake_board = board
    return m


def _app(agent, **kw):
    """`create_app` sem as duas threads eternas que cada chamada deixa para trás (o vigia da voz dos aparelhos e a animação do
    corpo): nada aqui depende delas, e `tests/test_selfcode.py` confere quantas threads o processo inteiro tem."""
    start = threading.Thread.start

    def quiet(self) -> None:
        if self.name not in ("voz-aparelhos", "corpo-painel"):
            start(self)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(threading.Thread, "start", quiet)
        return create_app(agent, **kw)


def _call(c, method, path, body=None):
    return c.request(method, path, json=body) if body is not None else c.request(method, path)


def _done(c, timeout=20.0) -> dict:
    """Acompanha GET /api/boards/job (como a tela) até a tarefa terminar."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        job = c.get("/api/boards/job").json()
        if job["status"] != "rodando":
            c.manager._thread.join(timeout=5.0)  # noqa: SLF001 - o último aviso sai depois de a tarefa mudar de estado
            return job
        time.sleep(0.02)
    raise AssertionError(c.get("/api/boards/job").json())


def _error(r, status, code) -> dict:
    """A resposta de erro das placas: {"detail", "code", "fix"}, todos preenchidos."""
    d = r.json()
    assert r.status_code == status and set(d) == {"detail", "code", "fix"} and d["code"] == code and d["detail"] and d["fix"], (r.status_code, d)
    return d


@pytest.fixture
def rig(settings, tmp_path):
    """Modo aberto (painel local): `create_app(agent, bus=bus, boards=manager)`."""
    agent = build_fake_agent(settings, "placas")
    bus = RecBus()
    m = _manager(tmp_path)
    c = TestClient(_app(agent, bus=bus, boards=m))
    c.agent, c.bus, c.manager, c.board = agent, bus, m, m.fake_board
    yield c
    m.close()
    m.fake_board.unplug()
    agent.store.close()


# ---------------------------------------------------------------- modo aberto: o que a tela lê
def test_snapshot_has_the_contract_format(rig):
    d = rig.get("/api/boards").json()
    assert set(d) == SNAPSHOT_KEYS and d["boards"] == [] and d["unknown"] == [] and d["legacy"] == [] and d["wired"] == [] and d["job"] is None
    assert d["wifi"] == {"ssid": "", "has_password": False, "saved_at": 0.0} and d["port"] == 8268 and d["listening"] is False
    assert [r["key"] for r in d["roles"]] == ["vazia", "gas"] and all(set(r) == {"key", "label", "desc", "pins"} for r in d["roles"])
    assert set(d["tools"]) == {"esptool", "firmware", "firmware_ready", "firmware_stale", "usb_owner", "envs"} and d["tools"]["usb_owner"] is True
    assert d["tools"]["firmware"] == "bip-node/1.0" and {e["key"] for e in d["tools"]["envs"]} == {"esp32s3", "esp8266"}
    usb = {u["port"]: u for u in d["usb"]}
    assert set(usb) == {FAKE_PORT, FAKE_FACE_PORT}
    assert all(set(u) == {"port", "label", "vid", "pid", "serial", "owner", "busy", "native", "claimed"} for u in d["usb"])
    assert (usb[FAKE_PORT]["label"], usb[FAKE_PORT]["native"], usb[FAKE_PORT]["owner"], usb[FAKE_PORT]["busy"]) == ("CH343", False, "", "")
    assert usb[FAKE_FACE_PORT]["native"] is True and "USB nativa" in usb[FAKE_FACE_PORT]["busy"]
    assert rig.get("/api/boards/job").json() is None
    assert rig.get("/api/state").json()["boards"] == {"total": 0, "online": 0, "usb": 1}


def test_wifi_is_kept_and_the_password_never_comes_back(rig):
    saved = lambda: rig.manager.vault.secret()  # noqa: E731
    # validação: 400 com texto fixo — nunca 422, nunca o que foi digitado
    bad = [{"ssid": "", "password": SENTINEL}, {"ssid": SSID, "password": "c0rt@"}, {"ssid": "x" * 33, "password": SENTINEL},
           {"ssid": SSID}, {"ssid": SSID, "password": 12345678}, {"ssid": ["x"], "password": SENTINEL}]
    for body in bad:
        r = rig.put("/api/boards/wifi", json=body)
        _error(r, 400, "wifi_invalido")
        assert SENTINEL not in r.text and "c0rt@" not in r.text and "xxxx" not in r.text, r.text
    raws = [b"", b"[\"rede\", \"" + SENTINEL.encode() + b"\"]", b"{\"ssid\": \"rede\", \"password\": \"" + SENTINEL.encode(),
            b"\"" + SENTINEL.encode() + b"\"", b"{\"ssid\": \"" + b"x" * 5000 + b"\", \"password\": \"" + SENTINEL.encode() + b"\"}"]
    for raw in raws:
        r = rig.put("/api/boards/wifi", content=raw, headers={"Content-Type": "application/json"})
        _error(r, 400, "pedido_invalido")
        assert SENTINEL not in r.text
    assert saved() is None

    r = rig.put("/api/boards/wifi", json={"ssid": SSID, "password": SENTINEL})
    out = r.json()
    assert r.status_code == 200 and set(out) == {"ssid", "has_password", "saved_at"} and (out["ssid"], out["has_password"]) == (SSID, True)
    assert out["saved_at"] > 0 and SENTINEL not in r.text and saved() == (SSID, SENTINEL)
    for path in ("/api/boards/wifi", "/api/boards", "/api/state"):
        r = rig.get(path)
        assert r.status_code == 200 and SENTINEL not in r.text
    assert rig.get("/api/boards/wifi").json() == out and rig.get("/api/boards").json()["wifi"] == out
    # rede aberta (senha vazia) vale; trocar substitui
    assert rig.put("/api/boards/wifi", json={"ssid": "Aberta", "password": ""}).json()["has_password"] is False
    assert rig.delete("/api/boards/wifi").json() == {"ok": True}
    assert rig.get("/api/boards/wifi").json() == {"ssid": "", "has_password": False, "saved_at": 0.0} and saved() is None
    assert [e["data"] for e in rig.bus.history if e["kind"] == "placas"] == [{"kind": "mudou"}] * 3
    assert SENTINEL not in json.dumps(rig.bus.all, ensure_ascii=False) and SSID not in json.dumps(rig.bus.all, ensure_ascii=False)


# ---------------------------------------------------------------- modo aberto: o assistente, de ponta a ponta
def test_a_board_goes_from_the_usb_to_online_through_the_api(rig):
    m = rig.manager
    assert rig.put("/api/boards/wifi", json={"ssid": SSID, "password": SENTINEL}).status_code == 200
    # identificar
    r = rig.post("/api/boards/usb/probe", json={"port": FAKE_PORT})
    first = r.json()
    assert r.status_code == 200 and set(first) == JOB_KEYS and (first["kind"], first["port"], first["status"]) == ("identificar", FAKE_PORT, "rodando")
    d = _error(rig.post("/api/boards/usb/probe", json={"port": FAKE_PORT}), 409, "ja_rodando")  # uma tarefa por vez
    assert "já tem uma placa" in d["detail"]
    job = _done(rig)
    res = job["result"]
    assert (job["id"], job["status"], job["phase"], job["progress"], job["error"], job["error_code"], job["fix"]) == (first["id"], "ok", "pronto", 100, "", "", "")
    assert (res["kind"], res["chip"], res["env"], res["flash_mb"], res["needs_confirm"], res["flash_needed"]) == ("muda", "esp32s3", "esp32s3", 8, True, True)
    assert rig.get("/api/boards").json()["job"] == job  # o snapshot leva a mesma tarefa
    # instalar sem o "pode gravar": a tarefa termina em erro, com código e conserto
    assert rig.post("/api/boards/usb/setup", json={"port": FAKE_PORT, "name": NAME, "role": "gas", "place": "Cozinha"}).status_code == 200
    job = _done(rig)
    assert (job["status"], job["error_code"], job["result"]) == ("erro", "sem_confirmacao", None) and job["error"] and "pode gravar" in job["fix"]
    assert rig.get("/api/boards").json()["boards"] == []
    # instalar de verdade (o pedido como a tela manda)
    r = rig.post("/api/boards/usb/setup", json={"port": FAKE_PORT, "name": NAME, "role": "gas", "place": "Cozinha", "flash": "auto", "allow_erase": True})
    assert r.status_code == 200 and (r.json()["kind"], r.json()["status"], r.json()["id"]) == ("instalar", "rodando", first["id"] + 2)
    t0 = time.time()
    while time.time() - t0 < 20.0:
        job = rig.get("/api/boards/job").json()
        if job["phase"] == "rede" or job["status"] != "rodando":
            break
        time.sleep(0.01)
    assert job["status"] == "rodando" and job["phase"] == "rede", job
    assert rig.get("/api/boards").json()["boards"][0]["online"] is False  # já no cadastro (o Wi‑Fi entrou), ainda sem sinal
    m.link.feed(rig.board.packet(), IP)  # o primeiro batimento assinado pela rede
    job = _done(rig)
    assert (job["status"], job["phase"], job["progress"], job["error"], job["warning"]) == ("ok", "pronto", 100, "", "")
    assert job["result"]["ip"] == IP and job["result"]["board"]["id"] == BID and "key" not in job["result"]["board"]
    assert len(rig.board.configs) == 1 and rig.board.configs[0]["senha"] == SENTINEL and rig.board.configs[0]["ssid"] == SSID

    d = rig.get("/api/boards").json()
    b = d["boards"][0]
    assert {"id", "name", "role", "role_label", "place", "chip", "fw", "fw_current", "created", "last_seen", "online", "age_s", "ip", "rssi", "up", "data"} <= set(b)
    assert (b["id"], b["name"], b["role"], b["role_label"], b["place"], b["chip"], b["fw"]) == (BID, NAME, "gas", "sensor de gás", "cozinha", "esp32s3", "bip-node/1.0")
    assert b["online"] is True and b["fw_current"] is True and b["ip"] == IP and b["data"]["estado"] == "ok" and "key" not in b
    assert d["job"]["status"] == "ok" and next(u for u in d["usb"] if u["port"] == FAKE_PORT)["claimed"] is True
    assert rig.get("/api/state").json()["boards"] == {"total": 1, "online": 1, "usb": 1}

    # o barramento (que qualquer aparelho da casa lê) só leva o tipo, o id e o andamento
    events = [e for e in rig.bus.all if e["kind"] == "placas"]
    assert events and all(set(e["data"]) <= EVENT_KEYS for e in events)
    kinds = {(e["data"]["kind"], e["data"].get("id")) for e in events}
    assert {("mudou", None), ("mudou", BID), ("online", BID), ("tarefa", None)} <= kinds
    assert any(e["data"]["kind"] == "tarefa" and e["data"]["phase"] == "gravar" and not e["keep"] for e in events)
    assert [e["data"] for e in rig.bus.history if e["kind"] == "placas"][-1] == {"kind": "tarefa", "status": "ok", "phase": "pronto", "progress": 100}
    dump = json.dumps(rig.bus.all, ensure_ascii=False) + json.dumps(list(rig.bus.history), ensure_ascii=False)
    for secret in (SENTINEL, SSID, FAKE_PORT, "placa-falsa", IP, NAME, "cozinha"):
        assert secret not in dump, secret
    # e nenhuma resposta leva a senha
    for path in ("/api/boards", "/api/boards/job", "/api/boards/wifi", "/api/state"):
        assert SENTINEL not in rig.get(path).text

    # editar, e esquecer (não existe DELETE de placa)
    r = rig.put(f"/api/boards/{BID}", json={"name": "  Gás   novo ", "place": "Área"})
    assert r.status_code == 200 and (r.json()["name"], r.json()["place"], r.json()["online"]) == ("Gás novo", "área", True) and "key" not in r.json()
    assert rig.put(f"/api/boards/{BID}", json={"place": ""}).json()["place"] == "" and m.registry.get(BID).name == "Gás novo"
    _error(rig.put(f"/api/boards/{BID}", json={"name": "   ", "place": "x"}), 400, "nome_vazio")
    _error(rig.put(f"/api/boards/{BID}", json={"name": 5}), 400, "pedido_invalido")
    _error(rig.put(f"/api/boards/{BID}", content=b"nada", headers={"Content-Type": "application/json"}), 400, "pedido_invalido")
    _error(rig.put("/api/boards/aaaaaaaaaaaa", json={"name": "X"}), 404, "nao_encontrada")
    _error(rig.put("/api/boards/nao-e-id", json={"name": "X"}), 404, "nao_encontrada")
    assert rig.delete(f"/api/boards/{BID}").status_code == 405 and m.registry.get(BID) is not None
    _error(rig.post("/api/boards/aaaaaaaaaaaa/forget"), 404, "nao_encontrada")
    _error(rig.post("/api/boards/5CE522750714/forget"), 404, "nao_encontrada")
    assert rig.post(f"/api/boards/{BID}/forget").json() == {"ok": True} and m.registry.get(BID) is None
    _error(rig.post(f"/api/boards/{BID}/forget"), 404, "nao_encontrada")
    assert rig.get("/api/boards").json()["boards"] == [] and rig.get("/api/state").json()["boards"]["total"] == 0


def test_errors_come_with_code_and_fix(rig):
    _error(rig.post("/api/boards/usb/setup", json={"port": FAKE_PORT, "name": NAME, "role": "gas"}), 400, "sem_wifi")
    rig.manager.vault.set(SSID, SENTINEL)
    d = _error(rig.post("/api/boards/usb/probe", json={"port": FAKE_FACE_PORT}), 409, "usb_nativa")
    assert "UART" in d["fix"]
    d = _error(rig.post("/api/boards/usb/probe", json={"port": "/dev/cu.nao-existe"}), 404, "porta_sumiu")
    assert d["detail"] == "essa porta não está na USB" and "/dev/cu.nao-existe" not in json.dumps(d)
    for body in ({}, {"port": 7}, {"port": ["--erase-all"]}):  # porta que não é texto não chega a lugar nenhum
        _error(rig.post("/api/boards/usb/probe", json=body), 404, "porta_sumiu")
    _error(rig.post("/api/boards/usb/probe"), 400, "pedido_invalido")
    _error(rig.post("/api/boards/usb/setup", json={"port": FAKE_PORT, "name": "  ", "role": "gas"}), 400, "sem_nome")
    _error(rig.post("/api/boards/usb/setup", json={"port": FAKE_PORT, "name": NAME, "role": "radar"}), 400, "funcao")
    _error(rig.post("/api/boards/usb/setup", json={"port": FAKE_PORT, "name": NAME, "role": ["gas"]}), 400, "funcao")
    _error(rig.post("/api/boards/usb/setup", json={"port": FAKE_FACE_PORT, "name": NAME, "role": "gas", "allow_erase": True}), 409, "usb_nativa")
    _error(rig.post("/api/boards/job/cancel"), 409, "sem_tarefa")
    assert rig.get("/api/boards/job").json() is None and rig.board.opens == 0  # nada disso abriu a porta


def test_a_running_job_can_be_cancelled(rig):
    rig.manager.IDENTIFY_S = 8.0  # placa muda: fica ouvindo esse tempo todo
    assert rig.post("/api/boards/usb/probe", json={"port": FAKE_PORT}).status_code == 200
    r = rig.post("/api/boards/job/cancel")
    assert r.status_code == 200 and set(r.json()) == JOB_KEYS and r.json()["kind"] == "identificar"
    t0 = time.time()
    job = _done(rig)
    assert time.time() - t0 < 5.0 and (job["status"], job["error_code"], job["error"]) == ("cancelada", "cancelada", "cancelado") and job["fix"]
    _error(rig.post("/api/boards/job/cancel"), 409, "sem_tarefa")
    assert [e["data"] for e in rig.bus.history if e["kind"] == "placas"][-1]["status"] == "cancelada"


def test_an_unexpected_failure_becomes_a_fixed_text_error(rig, monkeypatch):
    def boom(*a, **kw):
        raise RuntimeError(f"vazou {SENTINEL}")

    monkeypatch.setattr(rig.manager.vault, "set", boom)
    r = rig.put("/api/boards/wifi", json={"ssid": SSID, "password": SENTINEL})
    d = _error(r, 500, "erro")
    assert "RuntimeError" in d["detail"] and SENTINEL not in r.text and "vazou" not in r.text
    monkeypatch.setattr(rig.manager, "snapshot", boom)
    r = rig.get("/api/boards")
    _error(r, 500, "erro")
    assert SENTINEL not in r.text
    monkeypatch.setattr(rig.manager, "summary", boom)
    assert rig.get("/api/state").json()["boards"] is None  # o estado geral não cai por causa das placas


# ---------------------------------------------------------------- sem gerente, e o gerente que chega depois
def test_without_a_manager_every_route_answers_409(settings):
    agent = build_fake_agent(settings, "sem-placas")
    c = TestClient(_app(agent, bus=EventBus()))
    for method, path, body in ROUTES:
        r = _call(c, method, path, body)
        d = _error(r, 409, "desligadas")
        assert d["detail"] == OFF and "ROBO_BOARDS_ENABLED" in d["detail"] and SENTINEL not in r.text, (method, path)
    r = c.put("/api/boards/wifi", content=b"lixo " + SENTINEL.encode())  # nem o corpo ruim muda a resposta
    _error(r, 409, "desligadas")
    assert c.get("/api/state").json()["boards"] is None
    agent.store.close()


def test_the_manager_is_looked_up_on_every_request(settings, tmp_path):
    """No robo-sim o painel sobe antes dos links: `sim.boards` aparece depois do `create_app`."""
    agent = build_fake_agent(settings, "tardio")
    bus = EventBus()
    sim = SimpleNamespace()
    c = TestClient(_app(agent, sim=sim, bus=bus))
    _error(c.get("/api/boards"), 409, "desligadas")
    assert c.get("/api/state").json()["boards"] is None
    m = _manager(tmp_path)
    sim.boards = m
    try:
        assert c.get("/api/boards").status_code == 200 and set(c.get("/api/boards").json()) == SNAPSHOT_KEYS
        assert c.put("/api/boards/wifi", json={"ssid": SSID, "password": SENTINEL}).json()["ssid"] == SSID
        assert c.get("/api/state").json()["boards"] == {"total": 0, "online": 0, "usb": 1}
        sim.boards = None  # e some de novo (ROBO_BOARDS_ENABLED=false)
        _error(c.get("/api/boards/wifi"), 409, "desligadas")
    finally:
        m.close()
        agent.store.close()


# ---------------------------------------------------------------- modo casa: só o dono, e a senha só por canal seguro
@pytest.fixture
def home(settings, tmp_path):
    agent = build_fake_agent(settings, "casa")
    reg = DeviceRegistry(tmp_path / "casa" / "aparelhos.json")
    ctx = HomeContext(registry=reg)
    m = _manager(tmp_path, name="placas")
    app = _app(agent, bus=RecBus(), home=ctx, boards=m)
    yield agent, ctx, app, m
    m.close()
    agent.store.close()


def _device(app, **kw) -> TestClient:
    c = TestClient(app, headers={"User-Agent": UA}, **kw)  # "testclient": um aparelho da rede de casa, não o notebook
    assert c.get("/").status_code == 200 and COOKIE in c.cookies
    return c


def test_access_level_of_the_board_routes_is_owner():
    for method, path, _ in ROUTES:
        assert access_level(path, method) == "owner", (method, path)
    assert access_level("/api/events", "GET") == "device"  # por isso os eventos das placas não levam porta, rede, IP nem nome


def test_only_the_owner_reaches_the_board_routes(home):
    agent, ctx, app, m = home
    m.vault.set(SSID, SENTINEL)
    c = _device(app)
    for method, path, body in ROUTES:
        r = _call(c, method, path, body)
        assert r.status_code == 403 and "detail" in r.json() and SENTINEL not in r.text, (method, path)
    assert m.vault.secret() == (SSID, SENTINEL) and m.job() is None and m.fake_board.opens == 0  # nada mudou nem abriu a porta
    st = c.get("/api/state")  # o estado geral é de aparelho: leva só a contagem
    assert st.status_code == 200 and st.json()["boards"] == {"total": 0, "online": 0, "usb": 1} and SSID not in st.text
    assert _call(TestClient(app), "GET", "/api/boards").status_code == 401  # sem identificação
    # o notebook (dono) passa
    ctx.trusted_ips.add("testclient")
    assert c.get("/api/boards").status_code == 200 and c.get("/api/boards/wifi").json()["ssid"] == SSID
    assert c.put("/api/boards/wifi", json={"ssid": "Outra", "password": SENTINEL}).json()["ssid"] == "Outra"  # local: http serve
    _error(c.put(f"/api/boards/{BID}", json={"name": "X"}), 404, "nao_encontrada")


def test_the_wifi_password_needs_a_secure_channel(home):
    agent, ctx, app, m = home
    c = _device(app)
    dev = ctx.registry.list()[0]
    ctx.registry.set_owner(dev.id, agent.owner.id, "Leo", how="disse", seen=True)  # aparelho do dono, confirmado pela câmera
    assert c.get("/api/boards").status_code == 200 and c.get("/api/boards/wifi").status_code == 200
    r = c.put("/api/boards/wifi", json={"ssid": SSID, "password": SENTINEL})  # dono, mas por http e fora do notebook
    d = _error(r, 400, "canal_inseguro")
    assert d["detail"] == INSECURE and "https" in d["detail"] and SENTINEL not in r.text and SSID not in r.text and m.vault.secret() is None
    assert c.delete("/api/boards/wifi").json() == {"ok": True}  # apagar não leva segredo: passa
    s = TestClient(app, headers={"User-Agent": UA}, base_url="https://testserver")  # o mesmo aparelho, pelo endereço https
    s.cookies.set(COOKIE, c.cookies[COOKIE])
    r = s.put("/api/boards/wifi", json={"ssid": SSID, "password": SENTINEL})
    assert r.status_code == 200 and r.json()["ssid"] == SSID and SENTINEL not in r.text and m.vault.secret() == (SSID, SENTINEL)


# ---------------------------------------------------------------- voz: o que o modelo não alcança
def test_the_voice_cannot_reach_wifi_usb_job_or_forget(rig):
    blocked = [("PUT", "/api/boards/wifi"), ("GET", "/api/boards/wifi"), ("DELETE", "/api/boards/wifi"), ("POST", "/api/boards/usb/probe"),
               ("POST", "/api/boards/usb/setup"), ("GET", "/api/boards/job"), ("POST", "/api/boards/job/cancel"), ("POST", f"/api/boards/{BID}/forget"),
               # o mesmo caminho escrito de outro jeito chega à mesma rota: também não passa
               ("PUT", "/api/boards/%77ifi"), ("PUT", "/api/boards/./wifi"), ("PUT", "/api/boards/wifi/"), ("PUT", "/api/x/%2e%2e/boards/wifi"),
               ("POST", "/api/boards/%75sb/setup"), ("POST", f"/api/boards/{BID}/%66orget"), ("POST", "/api/selfcode/./restart")]
    for method, path in blocked:
        assert check_request(method, path), (method, path)
    assert check_request("GET", "/api/boards") is None and check_request("PUT", f"/api/boards/{BID}") is None
    assert check_request("GET", "/api/brain/search?q=caf%C3%A9") is None and check_request("GET", "/api/tools/files/desenhos/gato%20azul.png") is None
    op = PanelOperator(rig.agent, publish=rig.bus.publish)
    for path in ("/api/boards/wifi", "/api/boards/%77ifi", "/api/boards/./wifi"):
        out = op.run("PUT", path, {"ssid": SSID, "password": SENTINEL})
        assert out["ok"] is False and "não posso" in out["result"], path
    assert not op.run("POST", "/api/boards/usb/setup", {"port": FAKE_PORT, "name": NAME, "role": "gas", "allow_erase": True})["ok"]
    assert rig.manager.vault.secret() is None and rig.manager.job() is None and rig.board.opens == 0
    rows = rig.agent.store.conn.execute("SELECT * FROM painel_auditoria").fetchall()
    assert SENTINEL not in json.dumps([list(r) for r in rows], ensure_ascii=False, default=str)  # a senha não entra na auditoria
    assert op.run("GET", "/api/boards")["ok"]  # ler as placas pode
    found = op.search("placas")
    assert "GET /api/boards" in found and "Dicas de corpo" in found and "PUT /{id} corpo {name?, place?}" in found
    assert "/api/boards" in op.search("sensores da casa") and "/api/boards" in op.search("esp")
    assert panel_tools.SYNONYMS["placa"] == ("boards",) and not any("DELETE" in h for p, h in panel_tools.HINTS if p == "/api/boards")


# ---------------------------------------------------------------- o simulador: liga, /placas, gás nas duas ordens, fecha
def _simulator(settings):
    pytest.importorskip("cv2")
    from brain.sim.camera import FakeCamera
    from brain.sim.perception import Perception
    from brain.sim.run import Simulator

    class NoFaces:
        recognizes = True

        def detect(self, frame):
            return []

    agent = build_fake_agent(settings, "sim-placas")
    return Simulator(agent, Perception(NoFaces()), FakeCamera(), settings, window=None, recorder=None, stt=None, tts=None, proactive=False,
                     describe_unknown=False, debug=False)


def _drain(sim) -> list[tuple]:
    out = []
    while not sim.out.empty():
        out.append(sim.out.get_nowait())
    return out


def test_the_simulator_wires_the_manager(settings, tmp_path):
    sim = _simulator(settings)
    m = _manager(tmp_path)
    try:
        assert sim.boards is None and sim.handle_command("/placas") is True
        assert _drain(sim) == [("help", "placas: desligadas (ROBO_BOARDS_ENABLED=true liga)")]
        sim.enable_boards(None)
        assert sim.boards is None
        sim.enable_boards(m)
        assert sim.boards is m and m.publish == sim._publish  # noqa: SLF001
        assert sim.handle_command("/placas") is True
        (kind, text), = _drain(sim)
        assert kind == "help" and text.startswith("placas: 0 no cadastro, 0 online") and FAKE_PORT in text and "Wi‑Fi das placas: não definido" in text
        # os avisos do gerente: barramento (tipo "placas", só quando o painel está ligado) e terminal
        m.set_wifi(SSID, SENTINEL)  # sem barramento ainda: não quebra
        sim.events = bus = RecBus()
        m.set_wifi(SSID, SENTINEL)
        assert bus.all == [{"kind": "placas", "data": {"kind": "mudou"}, "keep": True}] and [e["kind"] for e in bus.history] == ["placas"]
        m._say("placa «X» online")  # noqa: SLF001
        assert _drain(sim) == [("msg", "[dim]placa «X» online[/]")]
        # o painel do simulador acha o gerente pelo `sim.boards`
        c = TestClient(_app(sim.agent, sim=sim, bus=bus))
        assert c.get("/api/boards").json()["wifi"]["ssid"] == SSID and c.get("/api/state").json()["boards"]["usb"] == 1
        assert "/placas" in __import__("brain.sim.run", fromlist=["SIM_HELP"]).SIM_HELP
        # no fim do laço principal o gerente é fechado (solta a trava e as portas, para a escuta)
        closed = []
        m.on_close.append(lambda: closed.append(True))
        sim.running = False
        sim._stdin_reader = lambda: None  # noqa: SLF001 - o laço de verdade leria o terminal de quem roda os testes
        sim.run()
        assert closed == [True]
    finally:
        sim.loop.stop(timeout=1.0)
        m.close()
        sim.agent.store.close()


@pytest.mark.parametrize("gas_first", [True, False])
def test_gas_and_boards_meet_in_either_order(settings, tmp_path, gas_first):
    sim = _simulator(settings)
    m = _manager(tmp_path)
    gas = GasLink(8267, start=False)
    try:
        assert m.gas is None and m.link.gas is None
        if gas_first:
            sim.enable_gas(gas)
            sim.enable_boards(m)
        else:
            sim.enable_boards(m)
            assert m.gas is None
            sim.enable_gas(gas)
        assert sim.gas.link is gas and m.gas is gas and m.link.gas is gas
        # placa com função gás, cadastrada: o batimento assinado dela chega ao `GasLink` que o simulador consome
        board = FakeNodeBoard(kind="node")
        board.cfg = {"ssid": SSID, "funcao": "gas", "chave": "ab" * 16, "porta": 8268}
        m.registry.upsert(BID, key="ab" * 16, role="gas", chip="esp32s3", fw="bip-node/1.0", name=NAME, place="cozinha")
        m.link.feed(board.packet(), IP)
        assert [s["id"] for s in gas.status()["sensors"]] == [BID] and gas.status()["sensors"][0]["local"] == "cozinha"
        assert m.snapshot()["legacy"] == []  # é placa cadastrada: não aparece como sensor antigo
        sim.enable_gas(None)  # gás desligado depois: as placas param de alimentá-lo
        assert m.gas is None and m.link.gas is None
    finally:
        sim.loop.stop(timeout=1.0)
        m.close()
        gas.close()
        sim.agent.store.close()


def test_a_body_that_is_not_json_typed_is_refused(rig):
    """Página de outro site só consegue mandar text/plain ou formulário sem preflight: o corpo nem é lido."""
    r = rig.post("/api/boards/usb/probe", content=b'{"port":"/dev/cu.placa-falsa"}', headers={"Content-Type": "text/plain"})
    assert r.status_code == 400 and r.json()["code"] and rig.get("/api/boards/job").json() is None
    r = rig.post("/api/boards/usb/probe", json={"port": "/dev/cu.placa-falsa"})
    assert r.status_code == 200
    _done(rig)
