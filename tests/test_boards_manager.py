"""Placas: o gerente (cadastro + rede + USB), o assistente de placa nova de ponta a ponta com os dublês e o modo de mentira.

Nenhuma porta serial de verdade é aberta e o esptool de verdade não roda; só o teste do modo de mentira abre UDP (loopback, porta livre).
"""

import json
import logging
import socket
import threading
import time
from types import SimpleNamespace

import pytest

from brain.body import GasLink
from brain.boards import BoardError, BoardManager, build_boards
from brain.boards.fake import FAKE_FACE_PORT, FAKE_PORT, FakeNodeBoard, FakeRunner, fake_comports, fake_flasher, fake_opener, make_fake_pronto
from brain.boards.flash import Esptool, Flasher, Tools
from brain.boards.link import BoardsLink, sign
from brain.boards.manager import ERRORS, PHASES
from brain.boards.registry import KEY_RE, BoardRegistry, WifiVault
from brain.boards.usb import FACE_LOOKING, PortGuard

SENTINEL = "S3nh@-sentinela-ç"
SSID = "MinhaRede"
BID = "5ce522750714"
KEY = "ab" * 16
IP = "192.168.68.57"
CONTRACT_CODES = ("porta_sumiu porta_dono rosto_olhando porta_ocupada usb_nativa outro_bip ja_rodando sem_esptool sem_firmware chip_desconhecido "
                  "chip_sem_suporte flash_pequena nao_entrou_gravacao gravacao_falhou placa_muda autoteste placa_trocada sem_confirmacao sem_wifi "
                  "rede_invisivel senha rede tempo recusada cancelada").split()
JOB_KEYS = {"id", "kind", "port", "status", "phase", "progress", "log", "result", "error", "error_code", "fix", "warning"}


def _wait(cond, timeout=5.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return True
        time.sleep(0.01)
    return False


def beat(*, bid=BID, key=KEY, funcao="gas", b=7, seq=1, **reading) -> bytes:
    """Um batimento como o firmware monta: texto sem fechar, assinado, e a assinatura no fim."""
    if funcao == "gas" and not reading:
        reading = {"estado": "ok", "raw": 212, "base": 198, "limiar": 317}
    d = {"fw": "bip-node/1.0", "id": bid, "funcao": funcao, "up": 61, "b": b, "seq": seq, "rssi": -61, **reading}
    body = json.dumps(d, separators=(",", ":")).encode()[:-1]
    return body + b',"sig":"' + sign(body, key).encode() + b'"}'


class Rig:
    """Um gerente inteiro com os dublês: placa falsa na ponta do cabo, esptool falso, cadastro e cofre em `tmp_path`, escuta sem thread."""

    def __init__(self, tmp_path, board=None, *, wifi=True, sees=True, sim=None, flasher=None, lock=False, comports=fake_comports, **runner_kw):
        self.board = board or FakeNodeBoard(kind="muda")
        if sees:
            self.board.sees(SSID)
        self.registry = BoardRegistry(tmp_path / "casa" / "placas.json")
        self.vault = WifiVault(tmp_path / "casa" / "wifi.json")
        if wifi:
            self.vault.set(SSID, SENTINEL)
        self.link = BoardsLink(self.registry, 8268, start=False)
        self.runner = FakeRunner(self.board, **runner_kw)
        self.flasher = flasher(self) if flasher else fake_flasher(self.board, tmp_path / "pronto", runner=self.runner, comports=comports)
        self.m = BoardManager(SimpleNamespace(), self.registry, self.vault, self.link, PortGuard(sim, None), self.flasher,
                              opener=fake_opener({FAKE_PORT: self.board}), comports=comports, lock_path=tmp_path / "casa" / "placas.lock" if lock else None)
        self.m.IDENTIFY_S, self.m.BEAT_S, self.m.WATCH_S, self.m.USB_CACHE_S = 0.4, 0.3, 0.1, 0.0
        self.events, self.lines, self.jobs = [], [], []
        self.m.publish = lambda kind, data, keep=True: self.events.append({"kind": kind, "data": dict(data), "keep": keep})
        self.m.out = self.lines.append

    def done(self, timeout=20.0) -> dict:
        """Espera a tarefa acabar (guardando cada foto dela pelo caminho) e devolve como ficou."""
        def over():
            self.jobs.append(self.m.job())
            return self.jobs[-1]["status"] != "rodando"
        assert _wait(over, timeout), self.m.job()
        self.m._thread.join(timeout=5.0)  # noqa: SLF001 - o último aviso sai depois de a tarefa mudar de estado
        return self.m.job()

    def phases(self, since=0) -> list[str]:
        out: list[str] = []
        for e in self.events[since:]:
            if e["data"]["kind"] == "tarefa" and (not out or out[-1] != e["data"]["phase"]):
                out.append(e["data"]["phase"])
        return out


@pytest.fixture
def make(tmp_path):
    made: list[Rig] = []

    def _make(board=None, **kw) -> Rig:
        made.append(Rig(tmp_path, board, **kw))
        return made[-1]

    yield _make
    for r in made:
        r.m.close()
        r.board.unplug()


def _code(fn, *args, **kw) -> BoardError:
    with pytest.raises(BoardError) as err:
        fn(*args, **kw)
    return err.value


# ---------------------------------------------------------------- o catálogo de erros
def test_every_error_says_what_happened_and_what_to_do():
    assert all(c in ERRORS for c in CONTRACT_CODES)
    assert all(e["message"] and e["fix"] and 400 <= e["status"] < 600 for e in ERRORS.values())
    exc = BoardError("porta_sumiu")
    assert (exc.code, exc.status, str(exc)) == ("porta_sumiu", 404, "essa porta não está na USB") and exc.fix == ERRORS["porta_sumiu"]["fix"]
    assert exc.as_dict() == {"detail": "essa porta não está na USB", "code": "porta_sumiu", "fix": exc.fix} and exc.detail == exc.message
    custom = BoardError("porta_dono", "esta porta é do rosto do Bip — não mexo nela", result={"x": 1})
    assert custom.message.startswith("esta porta é do rosto") and custom.fix == ERRORS["porta_dono"]["fix"] and custom.status == 409 and custom.result == {"x": 1}
    assert BoardError("sem_wifi").status == 400 and BoardError("codigo-que-nao-existe").status == 500


# ---------------------------------------------------------------- ponta a ponta
def test_a_blank_board_goes_from_the_usb_to_online(make):
    r = make()
    m = r.m
    first = m.start_probe(FAKE_PORT)
    assert set(first) == JOB_KEYS and (first["id"], first["kind"], first["port"], first["status"], first["phase"]) == (1, "identificar", FAKE_PORT, "rodando", "porta")
    assert any(t.name == "placas-tarefa" for t in threading.enumerate())
    job = r.done()
    res = job["result"]
    assert (job["status"], job["phase"], job["progress"], job["error"], job["error_code"]) == ("ok", "pronto", 100, "", "")
    assert set(res) == {"kind", "label", "fw", "id", "chip", "env", "flash_mb", "mac", "known", "flash_needed", "needs_confirm", "needs_env", "refused",
                        "redes", "sees_wifi"}
    assert (res["kind"], res["chip"], res["env"], res["flash_mb"], res["mac"]) == ("muda", "esp32s3", "esp32s3", 8, "5c:e5:22:75:07:14")
    assert res["label"] == "ESP32‑S3 · 8 MB · sem firmware do Bip" and res["flash_needed"] and res["needs_confirm"] and not res["needs_env"]
    assert res["known"] is None and res["refused"] == "" and res["redes"] is None and res["sees_wifi"] is None and job["warning"] == ""
    assert r.phases() == ["porta", "identificar", "chip", "pronto"] and r.runner.commands() == ["flash-id"]
    assert FAKE_PORT in m.guard.claimed and r.board.closed  # a reserva fica até a placa sair da USB; a serial, não

    m.BEAT_S, mark = 15.0, len(r.events)
    job = m.start_setup(FAKE_PORT, name="  Gás da   cozinha ", role="gas", place="Cozinha", allow_erase=True)
    assert (job["id"], job["kind"], job["status"]) == (2, "instalar", "rodando")
    assert _wait(lambda: m.job()["phase"] == "rede", 20.0), m.job()
    b = r.registry.get(BID)  # já no cadastro (o Wi‑Fi entrou), com a chave nova que foi para a placa
    assert KEY_RE.match(b.key) and b.key == r.board.cfg["chave"] and (b.name, b.role, b.place, b.chip, b.fw) == ("Gás da cozinha", "gas", "cozinha", "esp32s3", "bip-node/1.0")
    assert m.snapshot()["boards"][0]["online"] is False and m.job()["status"] == "rodando"
    r.link.feed(r.board.packet(), IP)  # o primeiro batimento assinado pela rede
    job = r.done()
    assert (job["status"], job["phase"], job["progress"], job["warning"], job["error"]) == ("ok", "pronto", 100, "", "")
    assert job["result"]["ip"] == IP and job["result"]["board"]["id"] == BID and job["result"]["board"]["online"] is True and "key" not in job["result"]["board"]
    assert r.phases(mark) == list(PHASES)
    assert r.runner.commands() == ["flash-id", "flash-id", "write-flash"]  # o chip é lido de novo dentro da tarefa de instalar
    assert [c["cmd"] for c in r.board.rx if c["cmd"] != "hello"] == ["autoteste", "redes", "config"] and len(r.board.configs) == 1
    assert r.board.configs[0] == {"cmd": "config", "ssid": SSID, "senha": SENTINEL, "funcao": "gas", "chave": b.key, "porta": 8268}
    assert all(set(e) == {"t", "lvl", "text"} and e["lvl"] in ("info", "aviso", "erro", "ok") for e in job["log"]) and job["log"][-1]["lvl"] == "ok"
    assert any("Hash of data verified" in e["text"] for e in job["log"]) and not any("%" in e["text"] for e in job["log"])

    # o barramento só leva o tipo, o id e o andamento; o terminal recebe frases curtas
    assert all(e["kind"] == "placas" and set(e["data"]) <= {"kind", "id", "status", "phase", "progress"} for e in r.events)
    kinds = [(e["data"]["kind"], e["data"].get("id")) for e in r.events if e["data"]["kind"] != "tarefa"]
    assert ("mudou", BID) in kinds and ("online", BID) in kinds
    assert r.events[-1] == {"kind": "placas", "data": {"kind": "tarefa", "status": "ok", "phase": "pronto", "progress": 100}, "keep": True}
    assert any("«Gás da cozinha» configurada" in ln and IP in ln for ln in r.lines) and any("online" in ln for ln in r.lines)
    assert all(ln.startswith("[dim]") and ln.endswith("[/]") for ln in r.lines)

    board = m.snapshot()["boards"][0]
    assert board["online"] and board["fw_current"] and board["role_label"] == "sensor de gás" and board["ip"] == IP and board["rssi"] == -58
    assert board["data"]["estado"] == "ok" and m.summary() == {"total": 1, "online": 1, "usb": 1}


def test_a_board_with_the_current_firmware_is_only_configured(make):
    r = make(FakeNodeBoard(kind="node"))
    m = r.m
    m.start_probe(FAKE_PORT)
    res = r.done()["result"]
    assert (res["kind"], res["fw"], res["id"], res["chip"], res["env"], res["mac"]) == ("node", "bip-node/1.0", BID, "esp32s3", "esp32s3", "5c:e5:22:75:07:14")
    assert not res["flash_needed"] and not res["needs_confirm"] and res["known"] is None and res["label"] == "placa do Bip (bip-node/1.0)"
    assert res["sees_wifi"] is True and {"ssid": SSID, "rssi": -52, "canal": 6} in res["redes"] and r.phases() == ["porta", "identificar", "redes", "pronto"]
    mark = len(r.events)
    m.start_setup(FAKE_PORT, name="Varanda", role="vazia")
    job = r.done()
    assert job["status"] == "ok" and r.runner.calls == []  # nada de esptool
    assert r.phases(mark) == ["porta", "identificar", "autoteste", "redes", "configurar", "wifi", "rede", "pronto"]
    assert "ouvir a porta UDP 8268" in job["warning"] and IP in job["warning"]  # a escuta dos testes não abre a porta: fica o aviso, e a placa cadastrada
    first_key = r.registry.get(BID).key
    assert r.registry.get(BID).role == "vazia" and job["result"]["board"]["online"] is False
    m.start_probe(FAKE_PORT)
    res = r.done()["result"]
    assert res["known"]["name"] == "Varanda" and res["label"] == "placa do Bip (bip-node/1.0) — «Varanda»"
    # mandando gravar mesmo assim, grava; configurar de novo troca a chave
    r.link.listening = True  # ouvindo a rede, mas ninguém mandou o batimento: outro aviso
    m.start_setup(FAKE_PORT, name="Varanda", role="gas", place="varanda", flash="sim")
    job = r.done()
    assert job["status"] == "ok" and "ainda não ouviu o sinal" in job["warning"] and r.runner.commands() == ["flash-id", "write-flash"]
    again = r.registry.get(BID)
    assert again.key != first_key and KEY_RE.match(again.key) and (again.role, again.place, again.boot) == ("gas", "varanda", 0) and len(r.registry.list()) == 1


def test_an_old_gas_sensor_is_flashed_without_asking(make):
    r = make(FakeNodeBoard(kind="gas-antigo"))
    r.m.start_probe(FAKE_PORT)
    res = r.done()["result"]
    assert (res["kind"], res["fw"], res["flash_needed"], res["needs_confirm"], res["env"]) == ("gas-antigo", "bip-gas/0.1", True, False, "esp32s3")
    assert "sensor de gás antigo" in res["label"]
    r.m.start_setup(FAKE_PORT, name="Gás", role="gas", place="cozinha")  # sem allow_erase: já é placa do Bip
    job = r.done()
    assert job["status"] == "ok" and "write-flash" in r.runner.commands() and r.board.kind == "node" and r.registry.get(BID).role == "gas"


# ---------------------------------------------------------------- as travas
@pytest.mark.parametrize("kind", ["rosto", "toque", "servos"])
def test_the_bips_own_boards_are_refused_by_what_they_say(make, kind):
    r = make(FakeNodeBoard(kind=kind))
    m = r.m
    m.start_probe(FAKE_PORT)
    job = r.done()
    res = job["result"]
    assert job["status"] == "ok" and res["kind"] == kind and "não gravo por cima dela" in res["refused"] and not res["flash_needed"] and not res["needs_confirm"]
    assert FAKE_PORT not in m.guard.claimed  # a porta volta para o dono dela
    m.start_setup(FAKE_PORT, name="X", role="gas", flash="sim", allow_erase=True)
    job = r.done()
    assert (job["status"], job["error_code"], job["error"]) == ("erro", "recusada", res["refused"]) and job["fix"] and job["result"] is None
    assert r.runner.calls == [] and r.board.configs == [] and r.registry.list() == [] and FAKE_PORT not in m.guard.claimed


def test_the_native_usb_port_is_never_touched(make):
    r = make()
    for exc in (_code(r.m.start_probe, FAKE_FACE_PORT), _code(r.m.start_setup, FAKE_FACE_PORT, name="X", role="gas", allow_erase=True)):
        assert (exc.code, exc.status) == ("usb_nativa", 409) and "UART" in exc.fix
    usb = {u["port"]: u for u in r.m.snapshot()["usb"]}
    assert usb[FAKE_FACE_PORT]["native"] and usb[FAKE_FACE_PORT]["busy"] == ERRORS["usb_nativa"]["message"] and not usb[FAKE_PORT]["native"]
    assert r.m.job() is None and r.board.opens == 0 and r.runner.calls == []


def test_a_blank_board_needs_the_owners_go_ahead(make):
    r = make()
    r.m.start_setup(FAKE_PORT, name="Gás", role="gas")
    job = r.done()
    assert (job["status"], job["error_code"], job["phase"]) == ("erro", "sem_confirmacao", "identificar") and "pode gravar" in job["fix"]
    assert r.runner.calls == [] and r.registry.list() == [] and r.board.kind == "muda"
    other = make(FakeNodeBoard(kind="outra"))  # placa com outro programa: mesma pergunta
    other.m.start_setup(FAKE_PORT, name="Gás", role="gas")
    assert other.done()["error_code"] == "sem_confirmacao"
    other.m.start_setup(FAKE_PORT, name="Gás", role="gas", allow_erase=True, flash="nao")  # sem gravar não há o que configurar
    assert other.done()["error_code"] == "placa_muda" and other.runner.calls == []


def test_requests_are_checked_before_any_task_starts(make):
    r = make(wifi=False)
    exc = _code(r.m.start_setup, FAKE_PORT, name="Gás", role="gas", allow_erase=True)
    assert (exc.code, exc.status, exc.message) == ("sem_wifi", 400, "defina o Wi‑Fi das placas primeiro")
    assert r.m.set_wifi(SSID, SENTINEL) == {"ssid": SSID, "has_password": True, "saved_at": r.vault.info()["saved_at"]} == r.m.wifi()
    assert (_code(r.m.start_setup, FAKE_PORT, name="  ", role="gas").code, _code(r.m.start_setup, FAKE_PORT, name="Gás", role="laser").code) == ("sem_nome", "funcao")
    bad = _code(r.m.set_wifi, SSID, "curta")
    assert (bad.code, bad.status) == ("wifi_invalido", 400) and "8 a 63" in bad.message
    for port in ("/dev/cu.nao-existe", "--port", "", None):
        exc = _code(r.m.start_probe, port)
        assert (exc.code, exc.status) == ("porta_sumiu", 404)
    assert _code(r.m.cancel).code == "sem_tarefa" and r.m.job() is None and r.board.opens == 0
    r.m.clear_wifi()
    assert r.m.wifi()["ssid"] == "" and _code(r.m.start_setup, FAKE_PORT, name="Gás", role="gas").code == "sem_wifi"
    assert [e["data"] for e in r.events] == [{"kind": "mudou"}, {"kind": "mudou"}]


def test_a_port_that_left_the_usb_is_refused_and_gives_the_port_back(make):
    ports = list(fake_comports())
    r = make(comports=lambda: list(ports))
    r.m.start_probe(FAKE_PORT)
    assert r.done()["status"] == "ok" and FAKE_PORT in r.m.guard.claimed
    ports.clear()  # o dono tirou a placa da USB
    assert _wait(lambda: FAKE_PORT not in r.m.guard.claimed)  # sem ninguém pedir: o vigia das reservas percebe
    assert _code(r.m.start_setup, FAKE_PORT, name="Gás", role="gas", allow_erase=True).code == "porta_sumiu" and r.m.snapshot()["usb"] == []


def test_the_face_chooses_first_and_owned_ports_are_left_alone(make):
    rejected: set[str] = set()
    face = SimpleNamespace(port_cfg="auto", connected=False, port=None, exclude=set(), probing=None, fw="",
                           rejected_ports=lambda: set(rejected), _ports=lambda: [FAKE_PORT])
    r = make(sim=SimpleNamespace(body=SimpleNamespace(face=face, driver=None), touch=SimpleNamespace(link=None)))
    exc = _code(r.m.start_probe, FAKE_PORT)
    assert (exc.code, exc.message, exc.status) == ("rosto_olhando", FACE_LOOKING, 409)
    assert {u["port"]: u for u in r.m.snapshot()["usb"]}[FAKE_PORT]["busy"] == FACE_LOOKING and r.board.opens == 0
    rejected.add(FAKE_PORT)  # o rosto olhou e viu que não é ele
    r.m.start_probe(FAKE_PORT)
    assert r.done()["status"] == "ok" and FAKE_PORT in face.exclude
    usb = {u["port"]: u for u in r.m.snapshot()["usb"]}[FAKE_PORT]
    assert (usb["owner"], usb["busy"], usb["claimed"], usb["label"], usb["vid"], usb["pid"]) == ("", "", True, "CH343", 0x1A86, 0x55D3)

    touch = SimpleNamespace(port_cfg=FAKE_PORT, connected=False, port=None, exclude=set(), probing=None, fw="")
    owned = make(sim=SimpleNamespace(body=SimpleNamespace(face=None, driver=None), touch=SimpleNamespace(link=touch)))
    exc = _code(owned.m.start_setup, FAKE_PORT, name="Gás", role="gas", allow_erase=True)
    assert exc.code == "porta_dono" and "toque" in exc.message and owned.board.opens == 0
    snap = owned.m.snapshot()
    assert {u["port"]: u for u in snap["usb"]}[FAKE_PORT]["owner"] == "toque" and snap["wired"] == [{"kind": "toque", "port": FAKE_PORT, "connected": False, "fw": ""}]
    assert owned.m.summary()["usb"] == 0


def test_only_one_task_at_a_time_and_it_can_be_cancelled(make):
    r = make(step_s=0.2)
    m = r.m
    m.start_setup(FAKE_PORT, name="Gás", role="gas", allow_erase=True)
    assert (_code(m.start_probe, FAKE_PORT).code, _code(m.start_setup, FAKE_PORT, name="Outra", role="gas").code) == ("ja_rodando", "ja_rodando")
    assert m.job()["id"] == 1 and _wait(lambda: m.job()["phase"] == "gravar", 10.0)
    assert _wait(lambda: any(e["data"].get("phase") == "gravar" and e["data"]["progress"] > 0 and not e["keep"] for e in r.events), 10.0)  # a barra anda
    assert m.cancel()["status"] in ("rodando", "cancelada")
    job = r.done()
    assert (job["status"], job["error_code"], job["error"], job["phase"]) == ("cancelada", "cancelada", "cancelado", "gravar") and job["result"] is None
    assert r.registry.list() == [] and r.board.configs == [] and r.board.kind == "muda" and _code(m.cancel).code == "sem_tarefa"
    assert r.events[-1]["data"] == {"kind": "tarefa", "status": "cancelada", "phase": "gravar", "progress": job["progress"]} and r.events[-1]["keep"]
    r.runner.step_s = 0.0
    m.start_setup(FAKE_PORT, name="Gás", role="gas", allow_erase=True)  # dá para começar de novo
    assert r.done()["status"] == "ok" and m.job()["id"] == 2
    m.IDENTIFY_S = 5.0
    m.start_probe(FAKE_PORT)
    assert _wait(lambda: m.job()["phase"] == "identificar")
    r.m.close()  # fechar o Bip no meio para a tarefa
    assert m.job()["status"] == "cancelada" and not any(t.name == "placas-tarefa" for t in threading.enumerate())


# ---------------------------------------------------------------- o Wi‑Fi
def test_a_network_the_board_cannot_see_stops_before_the_password_is_sent(make):
    r = make(FakeNodeBoard(kind="node"), sees=False)
    r.m.start_probe(FAKE_PORT)
    assert r.done()["result"]["sees_wifi"] is False
    r.m.start_setup(FAKE_PORT, name="Gás", role="gas")
    job = r.done()
    assert (job["status"], job["error_code"], job["phase"]) == ("erro", "rede_invisivel", "redes") and SSID in job["error"] and "Tentar mesmo assim" in job["fix"]
    assert job["result"] == {"redes": [{"ssid": "Casa", "rssi": -48, "canal": 6}, {"ssid": "Vizinho 2G", "rssi": -71, "canal": 11}]}
    assert r.board.configs == [] and r.registry.list() == []
    r.m.start_setup(FAKE_PORT, name="Gás", role="gas", skip_scan=True)
    job = r.done()
    assert job["status"] == "ok" and len(r.board.configs) == 1 and r.registry.get(BID) is not None
    assert any("tentando mesmo assim" in e["text"] for e in job["log"])


@pytest.mark.parametrize("wifi,code", [("senha", "senha"), ("rede", "rede"), ("tempo", "tempo"), ("nunca", "tempo")])
def test_a_board_that_does_not_get_into_the_wifi_is_not_registered(make, wifi, code):
    r = make(FakeNodeBoard(kind="node", wifi=wifi))
    r.m.WIFI_S = 1.0
    r.m.start_setup(FAKE_PORT, name="Gás", role="gas")
    job = r.done()
    assert (job["status"], job["error_code"], job["phase"]) == ("erro", code, "wifi") and job["error"] and job["fix"] and job["result"] is None
    assert r.registry.list() == [] and r.m.snapshot()["boards"] == [] and len(r.board.configs) == 1  # a senha foi para a placa, e só
    assert not [e for e in r.events if e["data"]["kind"] != "tarefa"]


# ---------------------------------------------------------------- gravação
def test_without_esptool_or_ready_firmware_flashing_is_refused_but_the_rest_works(tmp_path, make):
    pronto = make_fake_pronto(tmp_path / "pronto")
    no_tool = lambda rig: Flasher(Tools(None, pronto, tmp_path / "sem-fontes", "bip-node/1.0"), runner=rig.runner, comports=fake_comports)  # noqa: E731
    r = make(flasher=no_tool)
    r.m.start_probe(FAKE_PORT)
    job = r.done()
    assert job["status"] == "ok" and job["result"]["needs_env"] and job["result"]["env"] is None and "esptool" in job["warning"]
    r.m.start_setup(FAKE_PORT, name="Gás", role="gas", allow_erase=True)
    job = r.done()
    assert (job["status"], job["error_code"]) == ("erro", "sem_esptool") and "esptool" in job["fix"] and r.runner.calls == []
    assert r.m.snapshot()["tools"] == {"esptool": False, "firmware": "bip-node/1.0", "firmware_ready": True, "firmware_stale": False, "usb_owner": True,
                                       "envs": [{"key": "esp32s3", "label": "ESP32‑S3"}, {"key": "esp8266", "label": "ESP8266 (NodeMCU / D1 mini)"}]}
    ready = make(FakeNodeBoard(kind="node"), flasher=no_tool)  # placa que já fala bip-node: configura sem esptool
    ready.m.start_setup(FAKE_PORT, name="Gás", role="gas")
    assert ready.done()["status"] == "ok"

    no_fw = lambda rig: Flasher(Tools(Esptool(["esptool"], (5, 4, 0)), tmp_path / "vazio", tmp_path / "sem-fontes"), runner=rig.runner, comports=fake_comports)  # noqa: E731
    r = make(flasher=no_fw)
    r.m.start_probe(FAKE_PORT)
    assert "firmware pronto" in r.done()["warning"]
    r.m.start_setup(FAKE_PORT, name="Gás", role="gas", allow_erase=True)
    job = r.done()
    assert (job["status"], job["error_code"]) == ("erro", "sem_firmware") and "placas-firmware" in job["fix"] and "write-flash" not in r.runner.commands()
    assert r.m.snapshot()["tools"]["firmware_ready"] is False and r.board.kind == "muda"


def test_the_esptool_search_runs_aside_and_a_task_that_flashes_waits_for_it(tmp_path, make):
    pronto = make_fake_pronto(tmp_path / "pronto")
    no_tool = lambda rig: Flasher(Tools(None, pronto, tmp_path / "sem-fontes"), runner=rig.runner, comports=fake_comports)  # noqa: E731
    r = make(flasher=no_tool)
    found = threading.Event()

    def finder():
        found.wait(10.0)
        return Tools(Esptool(["esptool"], (5, 4, 0)), pronto, tmp_path / "sem-fontes", "bip-node/1.0")

    r.m.find_tools_later(finder)
    assert r.m.snapshot()["tools"]["esptool"] is True  # ainda procurando: a tela não acusa a falta antes da hora
    r.m.start_setup(FAKE_PORT, name="Gás", role="gas", allow_erase=True)
    assert _wait(lambda: any("procurando o esptool" in e["text"] for e in r.m.job()["log"])) and r.m.job()["status"] == "rodando" and r.runner.calls == []
    found.set()
    job = r.done()
    assert job["status"] == "ok" and "write-flash" in r.runner.commands() and {"kind": "mudou"} in [e["data"] for e in r.events]
    assert not any(t.name == "placas-esptool" for t in threading.enumerate())
    missing = make(flasher=no_tool)  # a procura que não acha nada: aí sim a tela avisa
    missing.m.find_tools_later(lambda: Tools(None, pronto, tmp_path / "sem-fontes"))
    assert _wait(lambda: {"kind": "mudou"} in [e["data"] for e in missing.events]) and missing.m.snapshot()["tools"]["esptool"] is False
    broken = make(flasher=no_tool)  # e a que quebra não derruba nada
    broken.m.find_tools_later(lambda: 1 / 0)
    assert _wait(lambda: not any(t.name == "placas-esptool" for t in threading.enumerate())) and broken.m.snapshot()["tools"]["esptool"] is False


def test_flash_failures_carry_the_code_and_the_last_lines(make):
    r = make(connect_fail=True)
    r.m.start_setup(FAKE_PORT, name="Gás", role="gas", allow_erase=True)
    job = r.done()
    assert (job["status"], job["error_code"], job["phase"]) == ("erro", "nao_entrou_gravacao", "chip") and "BOOT" in job["fix"]
    assert any(e["lvl"] == "erro" and "Failed to connect" in e["text"] for e in job["log"])
    r = make(fail_writes=2)  # falha nas duas velocidades
    r.m.start_setup(FAKE_PORT, name="Gás", role="gas", allow_erase=True)
    job = r.done()
    assert (job["status"], job["error_code"], job["phase"]) == ("erro", "gravacao_falhou", "gravar") and r.registry.list() == []
    r = make(fmt="nada", chip="ESP32-C3")  # nem o flash-id nem o plano B dizem o chip: o dono escolhe
    r.m.start_probe(FAKE_PORT)
    assert r.done()["result"]["needs_env"] is True
    r.m.start_setup(FAKE_PORT, name="Gás", role="gas", allow_erase=True)
    assert r.done()["error_code"] == "chip_desconhecido"
    r.m.start_setup(FAKE_PORT, name="Gás", role="gas", allow_erase=True, env="esp32s3")  # escolha errada falha em segurança
    assert r.done()["error_code"] == "gravacao_falhou" and r.board.kind == "muda"


def test_the_board_that_wakes_up_must_be_the_one_that_was_flashed(make):
    r = make(mac="aa:bb:cc:dd:ee:ff")
    r.m.start_setup(FAKE_PORT, name="Gás", role="gas", allow_erase=True)
    job = r.done()
    assert (job["status"], job["error_code"], job["phase"]) == ("erro", "placa_trocada", "acordar") and r.board.configs == [] and r.registry.list() == []
    swapped = make(mac="14:07:75:22:e5:5c")  # os mesmos bytes ao contrário: segue, com aviso
    swapped.m.start_setup(FAKE_PORT, name="Gás", role="gas", allow_erase=True)
    job = swapped.done()
    assert job["status"] == "ok" and "ao contrário" in job["warning"] and swapped.registry.get(BID) is not None


@pytest.mark.parametrize("autoteste", ["errado", "sem"])
def test_a_board_that_fails_the_signature_selftest_is_not_configured(make, autoteste):
    r = make(FakeNodeBoard(kind="node", autoteste=autoteste))
    r.m.AUTOTEST_S = 0.5
    r.m.start_setup(FAKE_PORT, name="Gás", role="gas")
    job = r.done()
    assert (job["status"], job["error_code"], job["phase"]) == ("erro", "autoteste", "autoteste") and r.board.configs == [] and r.registry.list() == []


def test_a_cable_pulled_while_configuring_becomes_a_fixed_text_error(make):
    r = make(FakeNodeBoard(kind="node"))
    real = r.board.write

    def write(data):
        if b'"cmd":"config"' in data:
            raise OSError(f"falha ao escrever {data!r}")  # um driver que conta o que estava escrevendo
        return real(data)

    r.board.write = write
    r.m.start_setup(FAKE_PORT, name="Gás", role="gas")
    job = r.done()
    assert (job["status"], job["error_code"], job["phase"]) == ("erro", "porta_sumiu", "configurar") and r.registry.list() == []
    leaked = "S3nh@" in json.dumps([job, r.events, r.lines], ensure_ascii=False)
    assert not leaked


# ---------------------------------------------------------------- dois Bips no mesmo notebook
def test_only_the_bip_holding_the_lock_touches_the_usb(tmp_path, make):
    first, second = make(lock=True), make(lock=True)
    assert first.m.usb_owner and not second.m.usb_owner and (tmp_path / "casa" / "placas.lock").exists()
    for exc in (_code(second.m.start_probe, FAKE_PORT), _code(second.m.start_setup, FAKE_PORT, name="Gás", role="gas", allow_erase=True)):
        assert (exc.code, exc.status) == ("outro_bip", 409) and exc.fix
    assert second.m.snapshot()["tools"]["usb_owner"] is False and first.m.snapshot()["tools"]["usb_owner"] is True and second.board.opens == 0
    assert "outro Bip" in second.m.command("")
    second.registry.upsert(BID, key=KEY, role="vazia", chip="esp32s3", fw="bip-node/1.0", name="Sala")  # o resto funciona
    assert second.m.update(BID, place="sala")["place"] == "sala" and second.m.forget(BID)
    first.m.start_probe(FAKE_PORT)
    assert first.done()["status"] == "ok"
    first.m.close()  # quem tinha a trava saiu: o próximo Bip a pega
    assert make(lock=True).m.usb_owner


# ---------------------------------------------------------------- cadastro, gás e a tela
def test_update_forget_and_the_gas_link(make):
    r = make()
    m = r.m
    gas = GasLink(start=False)
    m.attach_gas(gas)
    assert r.link.gas is gas and m.gas is gas
    r.registry.upsert(BID, key=KEY, role="gas", chip="esp32s3", fw="bip-node/1.0", name="Gás", place="cozinha")
    r.link.feed(beat(seq=1), IP)
    assert gas.sensors[BID]["local"] == "cozinha" and [e["ev"] for e in gas.events()] == ["conectado", "estado"]
    got = m.update(BID, name="  Gás da   cozinha ", place="ÁREA")
    assert (got["name"], got["place"], got["online"], got["role_label"], got["data"]["raw"]) == ("Gás da cozinha", "área", True, "sensor de gás", 212)
    assert "key" not in got and m.board(BID) == got and m.board("0" * 12) is None
    assert m.update(BID, place="cozinha")["name"] == "Gás da cozinha"  # só o cômodo: o nome fica
    assert (_code(m.update, BID, name="   ").code, _code(m.update, BID, name="   ").status) == ("nome_vazio", 400)
    missing = _code(m.update, "0" * 12, name="X")
    assert (missing.code, missing.status) == ("nao_encontrada", 404) and _code(m.update, None, name="X").code == "nao_encontrada"
    r.link.feed(beat(seq=2, estado="gas", raw=520, base=198, limiar=317), IP)
    assert gas.sensors[BID]["estado"] == "gas" and gas.sensors[BID]["local"] == "cozinha"
    assert m.forget(BID) is True and BID not in gas.sensors and r.registry.get(BID) is None and r.link.live(BID) is None
    assert m.forget(BID) is False and m.forget("nao-e-id") is False and m.forget(None) is False
    assert [e["data"] for e in r.events] == [{"kind": "online", "id": BID}, {"kind": "mudou", "id": BID}, {"kind": "mudou", "id": BID}, {"kind": "mudou", "id": BID}]
    r.link.feed(beat(seq=3), IP)  # esquecida: volta a ser "sem cadastro" e não chega mais ao gás
    assert BID not in gas.sensors and [u["why"] for u in m.snapshot()["unknown"]] == ["sem cadastro"]
    m.attach_gas(None)
    assert r.link.gas is None and m.snapshot()["legacy"] == []


def test_snapshot_has_the_final_shape_with_legacy_sensors(make):
    r = make()
    m = r.m
    gas = GasLink(start=False)
    m.attach_gas(gas)
    gas.feed(b'{"fw":"bip-gas/0.1","id":"a1b2c3","local":"cozinha","estado":"ok","raw":120,"base":95,"limiar":173,"up":412}', "192.168.68.60")
    r.registry.upsert(BID, key=KEY, role="gas", chip="esp32s3", fw="bip-node/0.9", name="Gás", place="área")
    r.registry.upsert("aabbccddeeff", key=KEY, role="vazia", chip="esp8266", fw="bip-node/0.8", name="Varanda")
    r.link.feed(beat(seq=1), IP)
    r.link.feed(beat(bid="112233445566", seq=1), "192.168.68.70")
    snap = json.loads(json.dumps(m.snapshot()))  # tem de caber em JSON
    assert set(snap) == {"boards", "unknown", "legacy", "usb", "wired", "wifi", "roles", "tools", "listening", "port", "last_error", "job"}
    gas_board, idle = snap["boards"]
    assert set(gas_board) >= {"id", "name", "role", "role_label", "place", "chip", "fw", "fw_current", "created", "last_seen", "online", "age_s", "ip",
                              "rssi", "up", "data"} and "key" not in gas_board
    assert (gas_board["id"], gas_board["online"], gas_board["ip"], gas_board["rssi"], gas_board["up"], gas_board["fw"], gas_board["fw_current"]) == (BID, True, IP, -61, 61, "bip-node/1.0", True)
    assert gas_board["data"] == {"estado": "ok", "raw": 212, "base": 198, "limiar": 317} and gas_board["age_s"] is not None
    assert (idle["online"], idle["age_s"], idle["ip"], idle["rssi"], idle["up"], idle["data"], idle["role_label"]) == (False, None, "", None, None, {}, "só presença")
    assert (idle["fw"], idle["fw_current"]) == ("bip-node/0.8", False)  # firmware antigo: a tela avisa
    assert snap["unknown"] == [{"id": "112233445566", "fw": "bip-node/1.0", "ip": "192.168.68.70", "age_s": snap["unknown"][0]["age_s"], "why": "sem cadastro"}]
    assert snap["legacy"] == [{"id": "a1b2c3", "local": "cozinha", "estado": "ok", "ip": "192.168.68.60", "online": True, "age_s": snap["legacy"][0]["age_s"]}]
    assert [set(u) for u in snap["usb"]] == [{"port", "label", "vid", "pid", "serial", "owner", "busy", "native", "claimed"}] * 2
    assert [(u["port"], u["label"], u["owner"], u["busy"], u["native"], u["claimed"]) for u in snap["usb"]] == [
        (FAKE_PORT, "CH343", "", "", False, False), (FAKE_FACE_PORT, "USB nativa Espressif", "", ERRORS["usb_nativa"]["message"], True, False)]
    assert snap["wired"] == [] and snap["wifi"] == {"ssid": SSID, "has_password": True, "saved_at": snap["wifi"]["saved_at"]}
    assert [x["key"] for x in snap["roles"]] == ["vazia", "gas"] and all(set(x) == {"key", "label", "desc", "pins"} for x in snap["roles"])
    assert set(snap["tools"]) == {"esptool", "firmware", "firmware_ready", "firmware_stale", "usb_owner", "envs"} and snap["tools"]["firmware"] == "bip-node/1.0"
    assert (snap["listening"], snap["port"], snap["last_error"], snap["job"]) == (False, 8268, "", None)  # escuta sem thread nos testes
    assert m.summary() == {"total": 2, "online": 1, "usb": 1} and "BoardManager(placas=2" in repr(m)


def test_placas_command_tells_the_state(make):
    r = make()
    m = r.m
    text = m.command("")
    assert "placas: 0 no cadastro, 0 online" in text and FAKE_PORT in text and "CH343" in text and "USB nativa, não gravo" in text
    assert f"Wi‑Fi das placas: {SSID} (com senha guardada)" in text and "bip-node/1.0" in text and "tarefa" not in text
    r.registry.upsert(BID, key=KEY, role="gas", chip="esp32s3", fw="bip-node/1.0", name="Gás da cozinha", place="cozinha")
    r.registry.upsert("aabbccddeeff", key=KEY, role="vazia", chip="esp8266", fw="bip-node/1.0", name="Varanda")
    r.link.feed(beat(seq=1), IP)
    m.start_probe(FAKE_PORT)
    r.done()
    text = m.command("")
    assert "placas: 2 no cadastro, 1 online" in text and f"«Gás da cozinha» (sensor de gás, cozinha): online · {IP} · sinal -61 · ok" in text
    assert "«Varanda» (só presença): sem sinal (nunca apareceu)" in text and "reservada para as placas" in text
    assert f"tarefa: identificar em {FAKE_PORT} · ok" in text and m.name == "placas"


# ---------------------------------------------------------------- o segredo não vaza
def test_the_wifi_password_goes_to_the_board_and_nowhere_else(tmp_path, make, capsys, caplog):
    caplog.set_level(logging.DEBUG)
    r = make()
    m = r.m
    m.BEAT_S = 10.0
    seen: list = []
    raised: list[BoardError] = []

    def run(expect, **kw):
        m.start_setup(FAKE_PORT, **{"name": "Gás da cozinha", "role": "gas", "place": "cozinha", "allow_erase": True, **kw})
        if expect == "ok":
            assert _wait(lambda: m.job()["phase"] == "rede", 20.0), m.job()
            r.link.feed(r.board.packet(), IP)
        job = r.done()
        assert (job["error_code"] or job["status"]) == expect, job
        seen.extend([job, m.snapshot(), m.summary(), m.command("")])

    m.start_probe(FAKE_PORT)
    seen.append(r.done())
    run("ok")  # placa muda: grava e configura
    run("ok")  # de novo, já como bip-node (chave nova)
    for mode in ("senha", "rede", "nunca"):  # os erros do Wi‑Fi
        r.board.wifi_mode, m.WIFI_S = mode, 1.0
        run("tempo" if mode == "nunca" else mode)
    r.board.wifi_mode, r.board.autoteste = "ok", "errado"
    run("autoteste")
    r.board.autoteste, m.WIFI_S = "ok", 35.0
    r.board.redes = [n for n in r.board.redes if n["ssid"] != SSID]
    run("rede_invisivel")
    real = r.board.write
    r.board.write = lambda data: (_ for _ in ()).throw(OSError(f"escrevendo {data!r}")) if b'"cmd":"config"' in data else real(data)
    run("porta_sumiu", skip_scan=True)  # o driver da serial conta o que estava escrevendo
    r.board.write = real
    m.start_setup(FAKE_PORT, name="Gás da cozinha", role="gas", skip_scan=True)
    assert _wait(lambda: m.job()["phase"] in ("configurar", "wifi"), 20.0)
    for fn, args, kw in ((m.start_probe, (FAKE_PORT,), {}), (m.start_setup, ("/dev/cu.nao-existe",), {"name": "X", "role": "gas"}), (m.set_wifi, (SSID, SENTINEL + "\n"), {}),
                         (m.set_wifi, ("", SENTINEL), {}), (m.update, (BID,), {"name": " "})):
        raised.append(_code(fn, *args, **kw))
    try:
        m.cancel()
    except BoardError as exc:  # acabou antes de dar para cancelar
        raised.append(exc)
    seen.append(r.done())
    m.set_wifi(SSID, SENTINEL)  # trocar a rede também não espalha a senha
    seen.extend([m.snapshot(), m.wifi(), m.job()])

    assert len(r.board.configs) == 6 and all(c["senha"] == SENTINEL and c["ssid"] == SSID for c in r.board.configs)  # o único lugar
    out = capsys.readouterr()
    everything = "\n".join([
        json.dumps({"vistos": seen, "tarefas": r.jobs, "eventos": r.events, "terminal": r.lines, "esptool": r.runner.calls,
                    "erros": [[str(e), repr(e), e.as_dict(), e.result, repr(e.__cause__), repr(e.__context__)] for e in raised]}, ensure_ascii=False, default=repr),
        repr(m), repr(vars(m)), repr(r.vault), repr(vars(r.vault)), repr(r.registry.list()), repr(r.link.unknown()), repr(vars(r.flasher)),
        (tmp_path / "casa" / "placas.json").read_text(encoding="utf-8"), out.out, out.err, caplog.text])
    looked = len(everything) > 5000 and SSID in everything and "gravar" in everything and "write-flash" in everything
    assert looked  # olhei no lugar certo
    # só o trecho em volta vai para a mensagem de erro (comparar o texto inteiro no assert leva minutos para falhar)
    leaks = {piece: everything[max(0, everything.find(piece) - 160):everything.find(piece) + 40]
             for piece in (SENTINEL, "S3nh@", "sentinela", SENTINEL.encode("unicode_escape").decode()) if piece in everything}
    assert not leaks
    assert SENTINEL in (tmp_path / "casa" / "wifi.json").read_text(encoding="utf-8")  # fora da placa, só no cofre (arquivo 600)
    assert not any(SENTINEL in " ".join(c["argv"]) or SENTINEL in json.dumps(c["env"], ensure_ascii=False) for c in r.runner.calls) and r.runner.calls


# ---------------------------------------------------------------- build_boards e o modo de mentira
def test_build_boards_respects_the_switch(tmp_path):
    off = SimpleNamespace(db_path=tmp_path / "mem.db", boards_enabled=False, boards_port=8268, boards_esptool="off", boards_fake=False)
    assert build_boards(off) == (None, "placas: desligadas") and not (tmp_path / "casa").exists()
    assert build_boards(SimpleNamespace(db_path=tmp_path / "mem.db", boards_enabled=True, boards_port=0, boards_esptool="off", boards_fake=False))[0] is None


def test_fake_mode_runs_the_whole_wizard_and_the_board_shows_up_online(tmp_path):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    gas = GasLink(start=False)
    sim = SimpleNamespace(body=None, touch=None, gas=SimpleNamespace(link=gas))
    settings = SimpleNamespace(db_path=tmp_path / "mem.db", boards_enabled=True, boards_port=port, boards_esptool="auto", boards_fake=True, body_serial_port=None)
    m, msg = build_boards(settings, sim)
    events: list[dict] = []
    try:
        assert isinstance(m, BoardManager) and f"porta UDP {port}" in msg and "placa de mentira" in msg and m.usb_owner and m.gas is gas
        m.publish = lambda kind, data, keep=True: events.append(dict(data))
        m.IDENTIFY_S = 0.4
        assert _wait(lambda: m.snapshot()["listening"])
        usb = {u["port"]: u for u in m.snapshot()["usb"]}
        assert (usb[FAKE_PORT]["label"], usb[FAKE_PORT]["busy"], usb[FAKE_PORT]["native"]) == ("CH343", "", False) and usb[FAKE_FACE_PORT]["native"]
        assert _code(m.start_probe, FAKE_FACE_PORT).code == "usb_nativa" and _code(m.start_setup, FAKE_PORT, name="Gás", role="gas").code == "sem_wifi"
        m.set_wifi("Casa do Bip", SENTINEL)

        def done(timeout=30.0):
            assert _wait(lambda: m.job()["status"] != "rodando", timeout), m.job()
            return m.job()

        m.start_probe(FAKE_PORT)
        res = done()["result"]
        assert (res["kind"], res["env"], res["needs_confirm"]) == ("muda", "esp32s3", True) and "ESP32‑S3" in res["label"]
        m.start_setup(FAKE_PORT, name="Gás da cozinha", role="gas", place="cozinha", allow_erase=True)
        job = done()
        assert (job["status"], job["phase"], job["warning"], job["error"]) == ("ok", "pronto", "", "") and job["result"]["board"]["online"] is True
        board = m.snapshot()["boards"][0]  # online por batimento assinado de verdade, pelo loopback
        assert (board["id"], board["name"], board["role"], board["online"], board["ip"], board["fw"]) == (BID, "Gás da cozinha", "gas", True, "127.0.0.1", "bip-node/1.0")
        assert board["data"]["estado"] == "ok" and isinstance(board["data"]["raw"], int) and m.summary()["online"] == 1
        assert _wait(lambda: BID in gas.sensors) and gas.sensors[BID]["local"] == "cozinha"  # a função gás alimenta o sensor de gás
        assert {"kind": "online", "id": BID} in events and all(set(e) <= {"kind", "id", "status", "phase", "progress"} for e in events)
        assert any(e.get("phase") == "gravar" and e["progress"] > 0 for e in events)  # a barra andou
        m.start_probe(FAKE_PORT)  # plugada de novo: agora é uma placa conhecida que enxerga a rede guardada
        res = done()["result"]
        assert res["kind"] == "node" and res["known"]["name"] == "Gás da cozinha" and res["sees_wifi"] is True and not res["flash_needed"]
        home = tmp_path / "casa" / "mentira"  # a demonstração não toca no cadastro nem no Wi‑Fi de verdade
        assert (home / "placas.json").exists() and (home / "wifi.json").exists() and (home / "placas.lock").exists() and not (tmp_path / "casa" / "placas.json").exists()
        leaked = SENTINEL in json.dumps([events, m.snapshot(), m.job(), job, msg], ensure_ascii=False) + (home / "placas.json").read_text(encoding="utf-8")
        assert not leaked and SENTINEL in (home / "wifi.json").read_text(encoding="utf-8")
    finally:
        m.close()
    assert not m.link.listening
    assert _wait(lambda: not any(t.name in ("placas-tarefa", "placas-udp", "placas-usb", "placa-falsa") for t in threading.enumerate() if t.is_alive()))
