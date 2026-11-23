"""Placas pela USB: a lista de portas, quem é dono de cada uma, a conversa serial com o bip-node e a gravação com o esptool.

Tudo com dublês (`brain/boards/fake.py`): nenhuma porta serial de verdade é aberta e o esptool de verdade não roda.
"""

import hashlib
import hmac
import json
import socket
import sys
import threading
import time
import traceback
from types import SimpleNamespace

import pytest

from brain.boards import flash as flash_mod
from brain.boards.fake import (FAKE_FACE_PORT, FAKE_PORT, TEST_BODY, TEST_KEY, FakeNodeBoard, FakePortInfo, FakeRunner, fake_comports, fake_flasher,
                               fake_opener, make_fake_pronto)
from brain.boards.flash import (RC_CANCEL, RC_TIMEOUT, ChipInfo, Esptool, FlashError, Flasher, Tools, compare_mac, esptool_candidates, find_esptool,
                                find_tools, load_manifest, minimal_env, parse_chip, parse_progress, parse_version, run_process, source_hash)
from brain.boards.usb import (FACE_LOOKING, NodeSerial, NodeSerialError, PortBusy, PortGuard, UsbPort, aliases_of, classify, list_usb, parse_json)
from brain.body import FaceLink, TouchLink

SIG = "3ffa70ccae8f5a95"  # o vetor de teste do protocolo (emenda E2)
SENTINEL = "S3nh@-sentinela-ç"
KEY = "ab" * 16
A, B = "/dev/cu.usbmodemA", "/dev/cu.usbmodemB"


def _wait(cond, timeout=3.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return True
        time.sleep(0.01)
    return False


def _sim(face=None, touch=None, driver=None):
    return SimpleNamespace(body=SimpleNamespace(face=face, driver=driver), touch=SimpleNamespace(link=touch))


# ---------------------------------------------------------------- a lista da USB
def test_list_usb_keeps_only_usb_ports_and_names_the_bridges():
    ports = [FakePortInfo("/dev/cu.Bluetooth-Incoming-Port"), FakePortInfo("/dev/cu.debug-console"),
             FakePortInfo("/dev/cu.usbmodem5CE51", 0x1A86, 0x55D3, "5CE5", "USB Single Serial", "1-1"),
             FakePortInfo("/dev/cu.usbserial-10", 0x1A86, 0x7523, None, "USB Serial", "1-2"),
             FakePortInfo("/dev/cu.usbserial-20", 0x1A86, 0x55D4, "X9", "USB Serial", "1-3"),
             FakePortInfo("/dev/cu.SLAB_USBtoUART", 0x10C4, 0xEA60, "0001", "CP2102 USB to UART", "1-4"),
             FakePortInfo("/dev/cu.usbserial-A1", 0x0403, 0x6001, "A1", "FT232R", "1-5"),
             FakePortInfo("/dev/cu.usbserial-B2", 0x0403, 0x6015, "B2", "FT231X", "1-6"),
             FakePortInfo("/dev/cu.usbmodem1101", 0x303A, 0x1001, "34:85", "USB JTAG/serial debug unit", "1-7"),
             FakePortInfo("/dev/cu.usbmodem2202", 0x303A, 0x4001, "S2", "ESP32-S2", "1-8"),
             FakePortInfo("/dev/cu.usbmodem9", 0x2341, 0x0043, "UNO", "Arduino Uno", "1-9")]
    got = {u.port: u for u in list_usb(lambda: ports)}
    assert "/dev/cu.Bluetooth-Incoming-Port" not in got and "/dev/cu.debug-console" not in got and len(got) == 9
    assert got["/dev/cu.usbmodem5CE51"].label == "CH343" and got["/dev/cu.usbserial-10"].label == "CH340"
    assert got["/dev/cu.usbserial-20"].label == "CH9102" and got["/dev/cu.SLAB_USBtoUART"].label == "CP210x"
    assert got["/dev/cu.usbserial-A1"].label == got["/dev/cu.usbserial-B2"].label == "FTDI"
    assert got["/dev/cu.usbmodem1101"].label == got["/dev/cu.usbmodem2202"].label == "USB nativa Espressif"
    assert got["/dev/cu.usbmodem1101"].native and got["/dev/cu.usbmodem2202"].native and not got["/dev/cu.usbmodem5CE51"].native
    assert got["/dev/cu.usbmodem9"].label == "Arduino Uno"  # ponte desconhecida: a descrição do sistema
    ch343 = got["/dev/cu.usbmodem5CE51"]
    assert (ch343.vid, ch343.pid, ch343.serial) == (0x1A86, 0x55D3, "5CE5")
    assert ch343.public() == {"port": "/dev/cu.usbmodem5CE51", "label": "CH343", "vid": 0x1A86, "pid": 0x55D3, "serial": "5CE5", "native": False}
    assert list_usb(lambda: []) == []


def test_list_usb_shows_the_same_device_once():
    twice = [FakePortInfo("/dev/cu.wchusbserial1410", 0x1A86, 0x7523, None, "USB Serial", "20-1"),
             FakePortInfo("/dev/cu.usbserial-1410", 0x1A86, 0x7523, None, "USB Serial", "20-1"),
             FakePortInfo("/dev/cu.usbserial-1420", 0x1A86, 0x7523, None, "USB Serial", "20-2")]  # outra CH340 igual, noutra entrada
    got = list_usb(lambda: twice)
    assert [u.port for u in got] == ["/dev/cu.usbserial-1410", "/dev/cu.usbserial-1420"]
    assert got[0].aliases == ("/dev/cu.wchusbserial1410",) and got[1].aliases == ()
    # os dois nomes do aparelho, e o gêmeo /dev/tty.* de cada um (o .env pode citar um e a USB listar o outro)
    assert aliases_of("/dev/cu.wchusbserial1410") == {"/dev/cu.usbserial-1410", "/dev/cu.wchusbserial1410", "/dev/tty.usbserial-1410", "/dev/tty.wchusbserial1410"}
    assert aliases_of("/dev/tty.usbserial-9") == {"/dev/tty.usbserial-9", "/dev/cu.usbserial-9"}
    # duas pontes sem número de série e sem posição conhecida: não dá para saber se é a mesma, ficam as duas
    blind = [FakePortInfo("/dev/cu.usbserial-1", 0x1A86, 0x7523), FakePortInfo("/dev/cu.usbserial-2", 0x1A86, 0x7523)]
    assert len(list_usb(lambda: blind)) == 2
    assert [u.port for u in list_usb(fake_comports)] == [FAKE_PORT, FAKE_FACE_PORT]
    assert [u.label for u in list_usb(fake_comports)] == ["CH343", "USB nativa Espressif"]


# ---------------------------------------------------------------- quem é dono de cada porta
def test_port_guard_without_a_face_everything_is_free():
    for guard in (PortGuard(), PortGuard(None, None), PortGuard(SimpleNamespace()), PortGuard(_sim()), PortGuard(SimpleNamespace(body=None, touch=None))):
        assert guard.owner_of(A) == "" and guard.busy(A) == "" and guard.wired() == []
        guard.claim(A)
        assert guard.claimed == {A}
        guard.prune(set())
        assert guard.claimed == set()


def test_port_guard_with_a_connected_face_frees_the_other_ports():
    boards = {A: FakeNodeBoard(kind="rosto")}
    face = FaceLink("auto", opener=fake_opener(boards), ports=lambda: sorted(boards), hello_timeout_s=0.4, scan_s=0.05)
    guard = PortGuard(_sim(face))
    try:
        assert _wait(lambda: face.connected)
        boards[B] = FakeNodeBoard(kind="muda")  # plugada depois: o rosto, conectado, nunca vai olhar para ela
        time.sleep(0.2)
        assert face.rejected_ports() == set() and boards[B].opens == 0
        assert guard.busy(B) == ""  # (a regra antiga esperava para sempre o rosto recusar a porta)
        assert guard.owner_of(A) == "rosto" and "rosto" in guard.busy(A)
        assert guard.wired() == [{"kind": "rosto", "port": A, "connected": True, "fw": "bip-face/1.0"}]
    finally:
        face.close()


def test_port_guard_waits_while_the_face_is_still_looking():
    boards = {A: FakeNodeBoard(kind="muda")}
    face = FaceLink("auto", opener=fake_opener(boards), ports=lambda: sorted(boards), hello_timeout_s=0.5, scan_s=0.05)
    guard = PortGuard(_sim(face))
    try:
        assert _wait(lambda: face.probing == A)
        assert guard.owner_of(A) == "" and guard.busy(A) == FACE_LOOKING
        assert _wait(lambda: A in face.rejected_ports())
        assert guard.busy(A) == ""  # o rosto desistiu dela: agora pode
        assert guard.busy(B) == ""  # porta que o rosto nem varre (não está na lista dele)
    finally:
        face.close()
    idle = FaceLink("auto", ports=lambda: [A], start=False)  # ainda não olhou para a porta
    assert PortGuard(_sim(idle)).busy(A) == FACE_LOOKING
    idle.exclude.add(A)  # porta que o rosto nunca abre (o toque a marcou assim)
    assert PortGuard(_sim(idle)).busy(A) == ""


def test_port_guard_refuses_ports_with_an_owner():
    fixed = FaceLink(A, start=False)  # porta fixa: é do rosto mesmo desconectado
    touch = TouchLink("auto", ports=lambda: [], start=False)
    touch.port, touch.connected = B, True
    settings = SimpleNamespace(body_serial_port="/dev/cu.usbserial-9")
    guard = PortGuard(_sim(fixed, touch), settings)
    assert guard.owner_of(A) == "rosto" and "rosto" in guard.busy(A)
    assert guard.owner_of(B) == "toque" and "toque" in guard.busy(B)
    assert guard.owner_of("/dev/cu.usbserial-9") == "servos" and "servos" in guard.busy("/dev/cu.usbserial-9")
    assert guard.owner_of("/dev/cu.usbmodemC") == "" and guard.busy("/dev/cu.usbmodemC") == ""  # rosto com porta fixa diferente
    assert guard.wired() == [{"kind": "rosto", "port": A, "connected": False, "fw": ""}, {"kind": "toque", "port": B, "connected": True, "fw": ""},
                             {"kind": "servos", "port": "/dev/cu.usbserial-9", "connected": False, "fw": ""}]
    touch.connected = False
    assert guard.owner_of(B) == ""
    serial_driver = SimpleNamespace(port="/dev/cu.usbserial-7", connected=True)
    tcp_driver = SimpleNamespace(port=8266, connected=True)  # o driver TCP tem `port` numérico: não é porta USB
    assert PortGuard(_sim(driver=serial_driver)).owner_of("/dev/cu.usbserial-7") == "servos"
    assert PortGuard(_sim(driver=tcp_driver)).wired() == []
    # o mesmo aparelho com dois nomes: o dono vale para os dois
    list_usb(lambda: [FakePortInfo("/dev/cu.usbserial-1410", 0x1A86, 0x7523, None, "x", "20-1"), FakePortInfo("/dev/cu.wchusbserial1410", 0x1A86, 0x7523, None, "x", "20-1")])
    try:
        assert PortGuard(_sim(FaceLink("/dev/cu.wchusbserial1410", start=False))).owner_of("/dev/cu.usbserial-1410") == "rosto"
    finally:
        list_usb(lambda: [])


def test_claim_excludes_the_port_on_both_links_and_waits_for_the_probe():
    boards = {A: FakeNodeBoard(kind="muda")}
    face = FaceLink("auto", opener=fake_opener(boards), ports=lambda: sorted(boards), hello_timeout_s=0.6, scan_s=0.05)
    touch = TouchLink("auto", ports=lambda: [], face=face, start=False)
    guard = PortGuard(_sim(face, touch))
    try:
        assert _wait(lambda: face.probing == A)
        t0 = time.time()
        guard.claim(A)  # o rosto está com a porta aberta: espera ele soltar
        assert time.time() - t0 > 0.2 and face.probing != A and boards[A].closed
        assert A in face.exclude and A in touch.exclude and guard.claimed == {A}
        assert guard.busy(A) == ""  # reservada: as placas podem abrir, mesmo o rosto não a tendo mais em `rejected`
        time.sleep(0.3)
        assert boards[A].opens == 1  # e o rosto não abre de novo
        guard.prune({A})
        assert guard.claimed == {A}  # continua na USB: a reserva fica
        guard.prune(set())
        assert guard.claimed == set() and A not in face.exclude and A not in touch.exclude
    finally:
        face.close()


def test_claim_while_the_face_probes_another_port_is_not_overrun():
    """O defeito do veredito: o rosto já tinha a lista [A, B] na mão; reservo B enquanto ele olha A; ele não pode abrir B."""
    boards = {A: FakeNodeBoard(kind="muda"), B: FakeNodeBoard(kind="muda")}
    face = FaceLink("auto", opener=fake_opener(boards), ports=lambda: sorted(boards), hello_timeout_s=0.4, scan_s=0.05)
    guard = PortGuard(_sim(face))
    try:
        assert _wait(lambda: face.probing == A)
        guard.claim(B)  # não espera: a sonda em andamento é na outra porta
        assert face.probing == A
        assert _wait(lambda: A in face.rejected_ports())
        time.sleep(0.3)
        assert boards[B].opens == 0 and B not in face.rejected_ports()
        guard.release(B)
        assert _wait(lambda: boards[B].opens == 1)  # devolvida: o rosto volta a olhar
    finally:
        face.close()


def test_claim_gives_up_when_a_link_never_lets_go_and_keeps_foreign_excludes():
    stuck = SimpleNamespace(port_cfg="auto", connected=False, port=None, probing=A, exclude={A}, rejected_ports=lambda: set())
    touch = SimpleNamespace(port_cfg="auto", connected=False, port=None, probing=None, exclude=set())
    guard = PortGuard(_sim(stuck, touch))
    with pytest.raises(PortBusy) as err:
        guard.claim(A, wait_s=0.15)
    assert str(err.value) == FACE_LOOKING and err.value.code == "rosto_olhando"
    assert guard.claimed == set() and touch.exclude == set()
    assert stuck.exclude == {A}  # já estava lá antes da reserva (foi o toque que pôs): não é a reserva que tira
    # os dois nomes do mesmo aparelho são reservados juntos
    list_usb(lambda: [FakePortInfo("/dev/cu.usbserial-1410", 0x1A86, 0x7523, None, "x", "20-1"), FakePortInfo("/dev/cu.wchusbserial1410", 0x1A86, 0x7523, None, "x", "20-1")])
    try:
        free = SimpleNamespace(port_cfg="auto", connected=False, port=None, probing=None, exclude=set(), rejected_ports=lambda: set())
        guard = PortGuard(_sim(free))
        guard.claim("/dev/cu.usbserial-1410")
        assert free.exclude == {"/dev/cu.usbserial-1410", "/dev/cu.wchusbserial1410", "/dev/tty.usbserial-1410", "/dev/tty.wchusbserial1410"}
        guard.prune({"/dev/cu.wchusbserial1410"})
        assert guard.claimed == {"/dev/cu.usbserial-1410"}
        guard.release("/dev/cu.usbserial-1410")
        assert free.exclude == set()
    finally:
        list_usb(lambda: [])


# ---------------------------------------------------------------- o que a placa fala
def test_parse_json_tolerates_garbage_around_the_object():
    assert parse_json('{"ev":"hello"}') == {"ev": "hello"}
    assert parse_json('\x00�rl{l\x9c|{"ev":"hello","fw":"bip-node/1.0"}\r') == {"ev": "hello", "fw": "bip-node/1.0"}
    assert parse_json('{"ev":"hello"} lixo') == {"ev": "hello"}
    for bad in ("", "V,1,porta,1,2,3,0", "{{{{", "[1,2]", '"texto"', "{quebrado"):
        assert parse_json(bad) is None


def test_classify_each_kind_of_board():
    node = '{"ev":"hello","fw":"bip-node/1.0","id":"5ce522750714","chip":"esp32s3","funcao":"gas","cfg":true,"wifi":"Casa","ip":null,"boot":3}'
    assert classify([node]) == ("node", json.loads(node))
    assert classify(['{"ev":"estado","wifi":"ok","ip":"192.168.68.57","up":3}', "\x00\x1c\xe0 lixo{" + node])[0] == "node"
    assert classify(['{"ev":"hello","fw":"bip-gas/0.1","local":"cozinha","wifi":"x"}'])[0] == "gas-antigo"
    assert classify(['{"ev":"hello","fw":"bip-face/1.0","w":240,"h":240,"exprs":20}'])[0] == "rosto"
    assert classify(['{"ev":"hello","fw":"bip-body/0.1","servos":16,"ip":"sem wifi"}'])[0] == "servos"
    assert classify(['{"ok":false,"cmd":"hello","error":"comando desconhecido"}'])[0] == "servos"  # o esp_body responde assim
    assert classify(['{"ok":false,"cmd":"x","erro":"comando desconhecido"}'])[0] == "outra"  # o bip-node diz "erro": não é servo
    assert classify(["V,100,porta,16200,16200,16200,0"]) == ("toque", None)
    assert classify(["I,toque-metal pronto"]) == ("toque", None)
    assert classify(['{"temperatura":21}']) == ("outra", None)
    assert classify(["ets Jul 29 2019 12:21:46", "rst:0x1 (POWERON_RESET)"]) == ("outra", None)
    assert classify([]) == ("muda", None) and classify(["", "  ", "\x00\x00?"]) == ("muda", None)
    # as que nunca são gravadas ganham de qualquer outra leitura
    assert classify([node, '{"ev":"hello","fw":"bip-face/1.0"}'])[0] == "rosto"
    assert classify([node, "V,100,porta,1,2,3,0"])[0] == "toque"


@pytest.mark.parametrize("kind", ["node", "muda", "outra", "rosto", "toque", "servos", "gas-antigo"])
def test_identify_each_fake_board(kind):
    board = FakeNodeBoard(kind=kind)
    with NodeSerial(A, opener=board.opener) as ns:
        got, hello = ns.identify(0.5 if kind in ("muda", "outra") else 3.0)
    assert got == kind and board.closed
    if kind == "node":
        assert hello == {"ev": "hello", "fw": "bip-node/1.0", "id": "5ce522750714", "chip": "esp32s3", "funcao": "vazia", "cfg": False, "wifi": "",
                         "ip": None, "boot": 1}
    if kind in ("rosto", "servos", "gas-antigo"):
        assert hello["fw"].startswith({"rosto": "bip-face", "servos": "bip-body", "gas-antigo": "bip-gas"}[kind])


def test_node_serial_reads_the_hello_after_boot_garbage_and_reopens():
    board = FakeNodeBoard(chip="esp8266", garbage=True)
    ns = NodeSerial(A, opener=board.opener)
    kind, hello = ns.identify(3.0)
    assert kind == "node" and hello["chip"] == "esp8266" and hello["boot"] == 1
    ns.close()
    ns.close()  # fechar duas vezes não faz mal
    assert board.closed and board.opens == 1
    hello = ns.wait_hello(3.0)  # depois de fechada, abre de novo (a placa reiniciou: outro boot)
    assert hello["fw"] == "bip-node/1.0" and hello["boot"] == 2 and board.opens == 2
    assert ns.wait_hello(0.3, fw="bip-node/9.9") is None  # só serve o hello da versão pedida
    ns.close()
    assert NodeSerial(A, opener=FakeNodeBoard(kind="muda").opener).wait_hello(0.3) is None


def test_node_serial_autotest_and_networks():
    board = FakeNodeBoard(redes=[{"ssid": "Fraca", "rssi": -80, "canal": 1}, {"ssid": "Casa", "rssi": -48, "canal": 6}, {"ssid": "", "rssi": -30, "canal": 3},
                                 {"ssid": "Casa", "rssi": -60, "canal": 11}], redes_busy=1)
    with NodeSerial(A, opener=board.opener) as ns:
        assert ns.autotest() == SIG == hmac.new(bytes.fromhex(TEST_KEY), TEST_BODY, hashlib.sha256).digest()[:8].hex()
        # a primeira resposta é "ocupada": pergunta de novo; sem SSID vazio, sem repetir, a mais forte primeiro
        assert ns.scan_networks(4.0) == [{"ssid": "Casa", "rssi": -48, "canal": 6}, {"ssid": "Fraca", "rssi": -80, "canal": 1}]
    assert [m["cmd"] for m in board.rx] == ["autoteste", "redes", "redes"]
    with NodeSerial(A, opener=FakeNodeBoard(autoteste="errado").opener) as ns:
        assert ns.autotest() not in (None, SIG)
    with NodeSerial(A, opener=FakeNodeBoard(autoteste="sem").opener) as ns:
        assert ns.autotest(1.0) is None  # firmware sem o comando
    with NodeSerial(A, opener=FakeNodeBoard(kind="muda").opener) as ns:
        assert ns.autotest(0.3) is None and ns.scan_networks(0.3) is None


def test_autoteste_matches_the_constant_of_the_link():
    link = pytest.importorskip("brain.boards.link")
    assert link.AUTOTESTE_SIG == SIG == link.sign(TEST_BODY, TEST_KEY)
    board = FakeNodeBoard(cfg={"ssid": "Casa", "senha": "", "funcao": "gas", "chave": KEY, "porta": 8268})
    body, sig = link.split_signed(board.packet())
    assert sig == link.sign(body, KEY)
    data = json.loads(body + b"}")
    assert list(data)[:7] == ["fw", "id", "funcao", "up", "b", "seq", "rssi"] and data["funcao"] == "gas" and data["limiar"] == 317


@pytest.mark.parametrize(("wifi", "expected"), [("ok", {"ok": True, "ip": "192.168.68.57", "reason": ""}), ("senha", {"ok": False, "ip": None, "reason": "senha"}),
                                                ("rede", {"ok": False, "ip": None, "reason": "rede"}), ("tempo", {"ok": False, "ip": None, "reason": "tempo"}),
                                                ("nunca", {"ok": False, "ip": None, "reason": "tempo"})])
def test_configure_reports_how_the_wifi_went(wifi, expected):
    board = FakeNodeBoard(wifi=wifi)
    events: list[dict] = []
    with NodeSerial(A, opener=board.opener) as ns:
        assert ns.identify(3.0)[0] == "node"
        got = ns.configure(ssid="Casa", password=SENTINEL, role="gas", key=KEY, port=8268, on_event=events.append, timeout_s=0.8 if wifi == "nunca" else 5.0)
    assert {k: got[k] for k in ("ok", "ip", "reason")} == expected
    assert board.configs == [{"cmd": "config", "ssid": "Casa", "senha": SENTINEL, "funcao": "gas", "chave": KEY, "porta": 8268}]
    assert [e.get("ev") or e.get("cmd") for e in events][:3] == ["config", "hello", "wifi"]
    assert SENTINEL not in json.dumps(events, ensure_ascii=False) and KEY not in json.dumps(events)
    assert SENTINEL not in json.dumps(board.rx, ensure_ascii=False)  # a senha só fica em `configs`
    assert board.boot == 2 and board.cfg["funcao"] == "gas"


def test_configure_can_be_cancelled_and_reports_a_refused_config():
    board = FakeNodeBoard(wifi="nunca")
    cancel = threading.Event()
    with NodeSerial(A, opener=board.opener) as ns:
        got = ns.configure(ssid="Casa", password=SENTINEL, role="vazia", key=KEY, port=8268, cancel=cancel, timeout_s=10.0,
                           on_event=lambda e: cancel.set() if e.get("estado") == "conectando" else None)
        assert got == {"ok": False, "ip": None, "reason": "cancelada"}
        # a placa valida e diz só qual campo está errado
        assert ns.configure(ssid="Casa", password="curta", role="vazia", key=KEY, port=8268) == {"ok": False, "ip": None, "reason": "config", "erro": "senha"}
        assert ns.configure(ssid="Casa", password="", role="radar", key=KEY, port=8268) == {"ok": False, "ip": None, "reason": "config", "erro": "funcao"}
        assert ns.configure(ssid="Casa", password="", role="gas", key="xyz", port=8268) == {"ok": False, "ip": None, "reason": "config", "erro": "chave"}
        assert ns.configure(ssid="x" * 33, password="", role="gas", key=KEY, port=8268)["erro"] == "ssid"
    assert len(board.configs) == 1


def test_configure_survives_a_broken_callback_and_ignores_stale_wifi_lines():
    class Stale(FakeNodeBoard):  # a placa já estava online com a rede antiga: essas linhas não valem como resposta
        def _on_line(self, line):
            if '"config"' in line:
                self._emit({"ev": "wifi", "estado": "ok", "ip": "10.0.0.9", "rssi": -40})
                self._emit({"ev": "estado", "wifi": "ok", "ip": "10.0.0.9", "up": 900})
            super()._on_line(line)

    board = Stale(wifi="senha")

    def broken(_event):
        raise RuntimeError("quem acompanha quebrou")

    with NodeSerial(A, opener=board.opener) as ns:
        assert ns.configure(ssid="Casa", password=SENTINEL, role="gas", key=KEY, port=8268, on_event=broken)["reason"] == "senha"


def _leaks(exc: BaseException) -> str:
    return " ".join([str(exc), repr(exc), repr(exc.args), repr(getattr(exc, "__dict__", {})), "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)),
                     repr(exc.__context__), repr(exc.__cause__)])


def test_the_password_never_shows_up_in_an_exception():
    class Loud(FakeNodeBoard):  # um driver que põe o que ia escrever na mensagem de erro
        def write(self, data):
            if b"config" in data:
                raise OSError(f"falha ao escrever {data!r} / {data.decode()}")
            return super().write(data)

    class Dying(FakeNodeBoard):  # cabo puxado logo depois de aceitar a configuração
        def _on_line(self, line):
            super()._on_line(line)
            if '"config"' in line:
                self.gone = True

    class Echo(FakeNodeBoard):  # uma placa esquisita que devolve a linha que recebeu
        def _on_line(self, line):
            self._emit(line)
            super()._on_line(line)

    for board in (Loud(), Dying()):
        ns = NodeSerial(A, opener=board.opener)
        with pytest.raises(NodeSerialError) as err:
            ns.configure(ssid="Casa", password=SENTINEL, role="gas", key=KEY, port=8268, timeout_s=3.0)
        assert err.value.code == "porta_sumiu" and "cabo" in str(err.value)
        assert err.value.__context__ is None and err.value.__cause__ is None
        assert SENTINEL not in _leaks(err.value) and SENTINEL.encode() not in _leaks(err.value).encode() and KEY not in _leaks(err.value)
        assert board.closed  # e a porta não fica aberta
    events: list[dict] = []
    with NodeSerial(A, opener=Echo().opener) as ns:
        got = ns.configure(ssid="Casa", password=SENTINEL, role="gas", key=KEY, port=8268, on_event=events.append)
    assert got["ok"] is True and SENTINEL not in json.dumps([got, events], ensure_ascii=False)

    def no_port(port, baud):
        raise OSError(f"[Errno 16] Resource busy: {port}")

    with pytest.raises(NodeSerialError) as err:
        NodeSerial(A, opener=no_port).configure(ssid="Casa", password=SENTINEL, role="gas", key=KEY, port=8268)
    assert err.value.code == "porta_ocupada" and SENTINEL not in _leaks(err.value)
    with pytest.raises(NodeSerialError) as err:
        NodeSerial(A, opener=no_port).identify(0.2)
    assert err.value.code == "porta_ocupada"
    gone = FakeNodeBoard()
    ns = NodeSerial(A, opener=gone.opener)
    assert ns.identify(2.0)[0] == "node"
    gone.unplug()
    with pytest.raises(NodeSerialError) as err:
        ns.autotest(1.0)
    assert err.value.code == "porta_sumiu"


def test_fake_board_sends_real_signed_heartbeats_after_wifi():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", 0))
    sock.settimeout(3.0)
    board = FakeNodeBoard(heartbeat=True, beat_s=0.05)
    try:
        with NodeSerial(A, opener=board.opener) as ns:
            assert ns.configure(ssid="Casa", password="12345678", role="gas", key=KEY, port=sock.getsockname()[1])["ok"] is True
        first, _ = sock.recvfrom(1024)  # a serial já fechou: a placa segue transmitindo pela "rede"
        second, _ = sock.recvfrom(1024)
        for data in (first, second):
            body, tail = data.rsplit(b',"sig":"', 1)
            assert tail == hmac.new(bytes.fromhex(KEY), body, hashlib.sha256).digest()[:8].hex().encode() + b'"}'
        one, two = json.loads(first), json.loads(second)
        assert one["fw"] == "bip-node/1.0" and one["id"] == "5ce522750714" and one["funcao"] == "gas" and one["b"] == 2 and one["estado"] == "ok"
        assert two["seq"] == one["seq"] + 1 and len(first) <= 360
    finally:
        board.unplug()
        sock.close()


# ---------------------------------------------------------------- firmware pronto e esptool
def test_manifest_good_missing_and_broken(tmp_path):
    root = make_fake_pronto(tmp_path / "pronto")
    m = load_manifest(root)
    assert m.fw == "bip-node/1.0" and list(m.envs) == ["esp32s3", "esp8266"] and m.root == root
    s3 = m.envs["esp32s3"]
    assert (s3.label, s3.chips, s3.flash_min_mb, s3.baud) == ("ESP32‑S3", ["ESP32-S3"], 4, 460800)
    assert s3.args == ["--flash-mode", "dio", "--flash-freq", "80m", "--flash-size", "4MB"]
    assert [(p.offset, p.file) for p in s3.parts] == [("0x0", "esp32s3/bootloader.bin"), ("0x8000", "esp32s3/partitions.bin"),
                                                      ("0xe000", "esp32s3/boot_app0.bin"), ("0x10000", "esp32s3/firmware.bin")]
    assert s3.parts[3].sha256 == hashlib.sha256((root / "esp32s3/firmware.bin").read_bytes()).hexdigest()
    assert m.env_for("ESP32-S3") == "esp32s3" and m.env_for("ESP8266") == "esp8266" and m.env_for("ESP32-C3") is None
    assert m.public_envs() == [{"key": "esp32s3", "label": "ESP32‑S3"}, {"key": "esp8266", "label": "ESP8266 (NodeMCU / D1 mini)"}]
    with pytest.raises(FlashError) as err:
        load_manifest(tmp_path / "nada")
    assert err.value.code == "sem_firmware" and "placas-firmware" in str(err.value)
    raw = json.loads((root / "manifest.json").read_text())
    for breakage in ("{", json.dumps({"fw": "bip-node/1.0"}), json.dumps({**raw, "envs": {}}),
                     json.dumps({**raw, "envs": {"esp8266": {**raw["envs"]["esp8266"], "partes": [{"offset": "0x0", "arquivo": "../../etc/passwd", "sha256": "0" * 64}]}}}),
                     json.dumps({**raw, "envs": {"esp8266": {**raw["envs"]["esp8266"], "partes": [{"offset": "--erase-all", "arquivo": "a.bin", "sha256": "0" * 64}]}}})):
        (root / "manifest.json").write_text(breakage)
        with pytest.raises(FlashError) as err:
            load_manifest(root)
        assert err.value.code == "sem_firmware"


def test_source_hash_follows_the_rule_of_the_manifest(tmp_path):
    proj = tmp_path / "bip_node"
    (proj / "src" / "sub").mkdir(parents=True)
    files = {"platformio.ini": b"[env]\n", "src/main.cpp": b"void setup(){}\n", "src/assina.h": b"// hmac\n", "src/sub/z.h": b"\x00\xff"}
    for name, data in files.items():
        (proj / name).write_bytes(data)
    (proj / "README.md").write_text("fora da conta")
    (proj / "pronto").mkdir()
    (proj / "pronto" / "manifest.json").write_text("{}")
    h = hashlib.sha256()
    for name in ["platformio.ini", "src/assina.h", "src/main.cpp", "src/sub/z.h"]:  # ordem alfabética do caminho relativo
        h.update(name.encode() + b"\0" + files[name] + b"\0")
    assert source_hash(proj) == h.hexdigest()
    (proj / "src" / "main.cpp").write_bytes(b"void setup(){ }\n")
    assert source_hash(proj) != h.hexdigest()
    assert source_hash(tmp_path / "nada") is None


def test_find_esptool_nothing_found_old_version_and_good_one(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("PLATFORMIO_CORE_DIR", raising=False)
    monkeypatch.setattr(flash_mod.shutil, "which", lambda name: None)
    monkeypatch.setattr(flash_mod.importlib.util, "find_spec", lambda name: None)
    auto = SimpleNamespace(boards_esptool="auto")
    runner = FakeRunner()
    assert esptool_candidates(auto) == [] and find_esptool(auto, runner=runner) is None and runner.calls == []
    tools = find_tools(auto, runner=runner, pronto=tmp_path / "nada", project=tmp_path / "nada")
    assert tools.esptool is None and tools.fw == "" and "esptool" in tools.note
    # a ordem: o configurado, o do PlatformIO, o módulo Python, o PATH
    pio_tool = tmp_path / ".platformio" / "packages" / "tool-esptool" / "esptool"
    pio_tool.parent.mkdir(parents=True)
    pio_tool.write_text("#!/bin/sh\n")
    monkeypatch.setattr(flash_mod.shutil, "which", lambda name: f"/usr/local/bin/{name}" if name == "esptool.py" else None)
    monkeypatch.setattr(flash_mod.importlib.util, "find_spec", lambda name: object())
    got = esptool_candidates(SimpleNamespace(boards_esptool="~/bin/esptool"))
    assert [c[0] for c in got] == [[str(tmp_path / "bin" / "esptool")], [str(pio_tool)], [sys.executable, "-m", "esptool"], ["/usr/local/bin/esptool.py"]]
    assert esptool_candidates(SimpleNamespace(boards_esptool="off")) == []
    off = FakeRunner()
    assert find_esptool(SimpleNamespace(boards_esptool="off"), runner=off, candidates=[(["x"], "x")]) is None and off.calls == []
    # versão velha recusada; o candidato seguinte, que serve, é o escolhido
    old = FakeRunner(version="3.3")
    assert find_esptool(auto, runner=old, candidates=[(["/opt/velho/esptool.py"], "PATH")]) is None
    assert old.argvs == [["/opt/velho/esptool.py", "version"]] and set(old.calls[0]["env"]) <= {"PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "PYTHONUNBUFFERED"}

    def by_path(argv, *, on_line, **kw):
        on_line("esptool.py v3.3" if "velho" in argv[0] else "esptool v5.4.0")
        return 0

    tool = find_esptool(auto, runner=by_path, candidates=[(["/opt/velho/esptool.py"], "PATH"), (["/opt/novo/esptool"], "PlatformIO")])
    assert tool == Esptool(["/opt/novo/esptool"], (5, 4, 0), "PlatformIO") and tool.hyphen
    v4 = find_esptool(auto, runner=FakeRunner(version="4.8.1"), candidates=[(["esptool.py"], "PATH")])
    assert v4.version == (4, 8, 1) and not v4.hyphen
    assert [v4.word(w) for w in ("write-flash", "--flash-mode", "default-reset", "-z", "4MB", "dio")] == ["write_flash", "--flash_mode", "default_reset", "-z", "4MB", "dio"]
    assert find_esptool(auto, runner=lambda argv, **kw: 1, candidates=[(["quebrado"], "PATH")]) is None
    assert parse_version("esptool v5.4.0\n5.4.0") == (5, 4, 0) and parse_version("esptool.py v3.3") == (3, 3, 0) and parse_version("nada") is None


V5_S3 = """esptool v5.4.0
Connected to ESP32-S3 on /dev/cu.usbmodem5CE52275071:
Chip type:          ESP32-S3 (QFN56) (revision v0.2)
Features:           Wi-Fi, BT 5 (LE), Dual Core + LP Core, 240MHz, Embedded PSRAM 8MB (AP_3v3)
Crystal frequency:  40MHz
MAC:                5c:e5:22:75:07:14

Stub flasher running.

Flash Memory Information:
=========================
Manufacturer: c8
Device: 4018
Detected flash size: 16MB
Hard resetting via RTS pin...
"""
V4_8266 = """esptool.py v4.8.1
Serial port /dev/cu.usbserial-1410
Connecting....
Detecting chip type... Unsupported detection protocol, switching and trying again...
Connecting....
Detecting chip type... ESP8266
Chip is ESP8266EX
Features: WiFi
Crystal is 26MHz
MAC: 5C:CF:7F:12:34:56
Uploading stub...
Stub running...
Manufacturer: 20
Device: 4016
Detected flash size: 4MB
Hard resetting via RTS pin...
"""
V3_C3 = "esptool.py v3.3\nSerial port /dev/ttyUSB0\nConnecting....\nChip is ESP32-C3 (revision 3)\nFeatures: Wi-Fi\nMAC: 84:f7:03:aa:bb:cc\nDetected flash size: 4MB\n"


def test_parse_chip_in_the_output_formats_of_esptool():
    assert parse_chip(V5_S3) == ChipInfo("ESP32-S3", "esp32s3", "5c:e5:22:75:07:14", 16)  # os 8MB de PSRAM não são a flash
    assert parse_chip(V4_8266) == ChipInfo("ESP8266", "esp8266", "5c:cf:7f:12:34:56", 4)
    assert parse_chip(V3_C3) == ChipInfo("ESP32-C3", None, "84:f7:03:aa:bb:cc", 4)  # o mais específico, não "ESP32"
    assert parse_chip("Chip is ESP32-D0WD-V3 (revision v3.1)\nMAC: 24:6f:28:00:00:01\n") == ChipInfo("ESP32", None, "24:6f:28:00:00:01", 0)
    assert parse_chip("Chip type: ESP8266EX\nDetected flash size: 512KB\n").flash_mb == 1
    assert parse_chip("Chip is ESP32-S3\nFeatures: WiFi, BLE, Embedded Flash 8MB (GD)\n").flash_mb == 8
    assert parse_chip(V5_S3).id == "5ce522750714"
    for nothing in ("", "esptool v5.4.0\nHard resetting via RTS pin...", "A fatal error occurred: Failed to connect to ESP32-S3: No serial data received.",
                    "A fatal error occurred: This chip is ESP8266, not ESP32-S3. Wrong --chip argument?"):
        assert parse_chip(nothing) is None
    assert parse_progress("Writing at 0x0001b2a2 [==>                           ]  10.5% 16384/295408 bytes...") == 10
    assert parse_progress("Writing at 0x00010000... (2 %)") == 2 and parse_progress("Writing at 0x0004d000... (100 %)") == 100
    assert parse_progress("Hash of data verified.") is None and parse_progress("") is None and parse_progress("900%") is None
    assert compare_mac("5c:e5:22:75:07:14", "5ce522750714") == "igual" and compare_mac("14:07:75:22:E5:5C", "5ce522750714") == "invertido"
    assert compare_mac("5c:e5:22:75:07:15", "5ce522750714") == "diferente" and compare_mac("", "5ce522750714") == "diferente"


def _flasher(tmp_path, runner, *, version=(5, 4, 0), comports=fake_comports):
    tools = Tools(Esptool(["/opt/esptool"], version, "teste"), make_fake_pronto(tmp_path / "pronto"), tmp_path / "sem-fontes", "bip-node/1.0")
    return Flasher(tools, runner=runner, comports=comports)


def test_detect_reads_the_chip_and_refuses_what_cannot_be_flashed(tmp_path):
    for fmt in ("v5", "v4"):
        runner = FakeRunner(FakeNodeBoard(kind="muda"), fmt=fmt)
        assert _flasher(tmp_path, runner).detect(FAKE_PORT) == ChipInfo("ESP32-S3", "esp32s3", "5c:e5:22:75:07:14", 8)
        assert runner.argvs == [["/opt/esptool", "--chip", "auto", "--port", FAKE_PORT, "--baud", "115200", "flash-id"]]
        assert runner.calls[0]["cwd"] is None
    old = FakeRunner(FakeNodeBoard(chip="esp8266", id="5ccf7f123456"), version="4.8.1", fmt="v4", flash_mb=4)
    assert _flasher(tmp_path, old, version=(4, 8, 1)).detect(FAKE_PORT) == ChipInfo("ESP8266", "esp8266", "5c:cf:7f:12:34:56", 4)
    assert old.argvs[0][-1] == "flash_id"  # antes do 5, com sublinhado
    with pytest.raises(FlashError) as err:
        _flasher(tmp_path, FakeRunner(flash_mb=2)).detect(FAKE_PORT)
    assert err.value.code == "flash_pequena" and "2 MB" in str(err.value)
    with pytest.raises(FlashError) as err:
        _flasher(tmp_path, FakeRunner(chip="ESP32-C3")).detect(FAKE_PORT)
    assert err.value.code == "chip_sem_suporte" and "ESP32-C3" in str(err.value)
    silent = FakeRunner(connect_fail=True)
    with pytest.raises(FlashError) as err:
        _flasher(tmp_path, silent).detect(FAKE_PORT)
    assert err.value.code == "nao_entrou_gravacao" and "BOOT" in str(err.value) and len(silent.calls) == 1 and err.value.lines
    with pytest.raises(FlashError) as err:
        _flasher(tmp_path, lambda argv, **kw: RC_TIMEOUT).detect(FAKE_PORT)
    assert err.value.code == "nao_entrou_gravacao"


def test_detect_falls_back_to_read_mac_when_the_chip_does_not_show(tmp_path):
    runner = FakeRunner(FakeNodeBoard(chip="esp8266", id="5ccf7f123456"), fmt="nada")
    assert _flasher(tmp_path, runner).detect(FAKE_PORT) == ChipInfo("ESP8266", "esp8266", "5c:cf:7f:12:34:56", 0)
    assert runner.commands() == ["flash-id", "read-mac", "read-mac"]  # o esptool só aceita o --chip certo: decide o código de saída
    assert runner.argvs[1] == ["/opt/esptool", "--chip", "esp32s3", "--port", FAKE_PORT, "--baud", "115200", "read-mac"]
    assert runner.argvs[2][2] == "esp8266"
    unknown = FakeRunner(chip="ESP32-C6", fmt="nada")
    info = _flasher(tmp_path, unknown).detect(FAKE_PORT)
    assert info == ChipInfo("", None, "", 0) and len(unknown.calls) == 3  # nem assim: o dono escolhe o tipo na tela


def test_flash_runs_esptool_with_the_exact_arguments(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-nao-pode-ir-junto")
    monkeypatch.setenv("ROBO_HOME_PASSWORD", "segredo-da-casa")
    board = FakeNodeBoard(kind="muda")
    runner = FakeRunner(board)
    fl = _flasher(tmp_path, runner)
    lines: list[str] = []
    progress: list[int] = []
    fl.flash(FAKE_PORT, "esp32s3", on_line=lines.append, on_progress=progress.append)
    assert runner.argvs == [["/opt/esptool", "--chip", "esp32s3", "--port", FAKE_PORT, "--baud", "460800", "--before", "default-reset", "--after", "hard-reset",
                             "write-flash", "-z", "--flash-mode", "dio", "--flash-freq", "80m", "--flash-size", "4MB",
                             "0x0", "esp32s3/bootloader.bin", "0x8000", "esp32s3/partitions.bin", "0xe000", "esp32s3/boot_app0.bin", "0x10000", "esp32s3/firmware.bin"]]
    call = runner.calls[0]
    assert call["cwd"] == str(tmp_path / "pronto")
    assert set(call["env"]) <= {"PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "PYTHONUNBUFFERED"} and "PATH" in call["env"]
    assert "sk-nao-pode-ir-junto" not in json.dumps(runner.calls) and "segredo-da-casa" not in json.dumps(runner.calls)
    assert any("Writing at" in ln for ln in lines) and progress == sorted(progress) and progress[-1] == 100 and len(progress) > 3
    assert board.kind == "node" and board.fw == "bip-node/1.0"  # "gravou": a placa muda agora fala bip-node
    with NodeSerial(FAKE_PORT, opener=board.opener) as ns:
        assert ns.wait_hello(3.0, fw="bip-node/1.0")["cfg"] is False
    esp = FakeRunner(FakeNodeBoard(chip="esp8266"))
    _flasher(tmp_path, esp).flash(FAKE_PORT, "esp8266")
    assert esp.argvs == [["/opt/esptool", "--chip", "esp8266", "--port", FAKE_PORT, "--baud", "460800", "--before", "default-reset", "--after", "hard-reset",
                          "write-flash", "0x0", "esp8266/firmware.bin"]]
    v4 = FakeRunner(FakeNodeBoard(kind="muda"), version="4.8.1")
    _flasher(tmp_path, v4, version=(4, 8, 1)).flash(FAKE_PORT, "esp32s3")
    assert v4.argvs[0][7:19] == ["--before", "default_reset", "--after", "hard_reset", "write_flash", "-z", "--flash_mode", "dio", "--flash_freq", "80m",
                                 "--flash_size", "4MB"]


def test_flash_checks_port_firmware_and_tool_before_running_anything(tmp_path):
    runner = FakeRunner(FakeNodeBoard(kind="muda"))
    fl = _flasher(tmp_path, runner)
    for port, code in (("/dev/cu.outra", "porta_sumiu"), ("--erase-all", "porta_sumiu"), (FAKE_FACE_PORT, "usb_nativa")):
        for action in (lambda p=port: fl.flash(p, "esp32s3"), lambda p=port: fl.detect(p)):
            with pytest.raises(FlashError) as err:
                action()
            assert err.value.code == code
    for env, code in (("", "chip_desconhecido"), (None, "chip_desconhecido"), ("esp32c3", "chip_sem_suporte")):
        with pytest.raises(FlashError) as err:
            fl.flash(FAKE_PORT, env)
        assert err.value.code == code
    # um binário que não bate com o SHA-256 do manifesto não é gravado
    target = tmp_path / "pronto" / "esp32s3" / "firmware.bin"
    good = target.read_bytes()
    target.write_bytes(good + b"x")
    with pytest.raises(FlashError) as err:
        fl.flash(FAKE_PORT, "esp32s3")
    assert err.value.code == "sem_firmware" and "esp32s3/firmware.bin" in str(err.value)
    target.unlink()
    with pytest.raises(FlashError) as err:
        fl.flash(FAKE_PORT, "esp32s3")
    assert err.value.code == "sem_firmware"
    target.write_bytes(good)
    (tmp_path / "pronto" / "manifest.json").rename(tmp_path / "pronto" / "manifest.bak")
    with pytest.raises(FlashError) as err:
        fl.flash(FAKE_PORT, "esp32s3")
    assert err.value.code == "sem_firmware"
    (tmp_path / "pronto" / "manifest.bak").rename(tmp_path / "pronto" / "manifest.json")
    no_tool = Flasher(Tools(None, tmp_path / "pronto", tmp_path / "x"), runner=runner, comports=fake_comports)
    for action in (lambda: no_tool.flash(FAKE_PORT, "esp32s3"), lambda: no_tool.detect(FAKE_PORT)):
        with pytest.raises(FlashError) as err:
            action()
        assert err.value.code == "sem_esptool"
    assert runner.calls == []  # nada disso chegou a rodar o esptool


def test_flash_retries_slower_and_tells_why_it_failed(tmp_path):
    board = FakeNodeBoard(kind="muda")
    runner = FakeRunner(board, fail_writes=1)
    lines: list[str] = []
    _flasher(tmp_path, runner).flash(FAKE_PORT, "esp32s3", on_line=lines.append)
    assert [a[a.index("--baud") + 1] for a in runner.argvs] == ["460800", "115200"] and board.kind == "node"
    assert any("tentando de novo" in ln for ln in lines)
    twice = FakeRunner(FakeNodeBoard(kind="muda"), fail_writes=2)
    with pytest.raises(FlashError) as err:
        _flasher(tmp_path, twice).flash(FAKE_PORT, "esp32s3")
    assert err.value.code == "gravacao_falhou" and len(twice.calls) == 2 and any("fatal error" in ln for ln in err.value.lines)
    silent = FakeRunner(FakeNodeBoard(kind="muda"), connect_fail=True)
    with pytest.raises(FlashError) as err:
        _flasher(tmp_path, silent).flash(FAKE_PORT, "esp32s3")
    assert err.value.code == "nao_entrou_gravacao" and len(silent.calls) == 1  # mais devagar não ia ajudar
    with pytest.raises(FlashError) as err:
        _flasher(tmp_path, lambda argv, **kw: RC_TIMEOUT).flash(FAKE_PORT, "esp32s3")
    assert err.value.code == "gravacao_falhou" and "demorou" in str(err.value)
    cancel = threading.Event()
    slow = FakeRunner(FakeNodeBoard(kind="muda"), step_s=0.02)
    with pytest.raises(FlashError) as err:
        _flasher(tmp_path, slow).flash(FAKE_PORT, "esp32s3", cancel=cancel, on_line=lambda ln: cancel.set() if "50.0%" in ln else None)
    assert err.value.code == "cancelada" and len(slow.calls) == 1 and slow.board.kind == "muda"


def test_flasher_status_for_the_screen(tmp_path):
    fl = _flasher(tmp_path, FakeRunner())
    assert fl.status() == {"esptool": True, "firmware": "bip-node/1.0", "firmware_ready": True, "firmware_stale": False,
                           "envs": [{"key": "esp32s3", "label": "ESP32‑S3"}, {"key": "esp8266", "label": "ESP8266 (NodeMCU / D1 mini)"}]}
    proj = tmp_path / "fontes"
    (proj / "src").mkdir(parents=True)
    (proj / "platformio.ini").write_text("[env]\n")
    (proj / "src" / "main.cpp").write_text("// v1\n")
    raw = json.loads((tmp_path / "pronto" / "manifest.json").read_text())
    (tmp_path / "pronto" / "manifest.json").write_text(json.dumps({**raw, "fonte_sha256": source_hash(proj)}))
    fresh = Flasher(Tools(None, tmp_path / "pronto", proj), runner=FakeRunner(), comports=fake_comports)
    assert fresh.status()["firmware_stale"] is False and fresh.status()["esptool"] is False
    (proj / "src" / "main.cpp").write_text("// v2\n")
    assert fresh.status()["firmware_stale"] is False  # com cache: não refaz o hash a cada pedido da tela
    assert fresh.status(max_age_s=0)["firmware_stale"] is True
    (tmp_path / "pronto" / "esp8266" / "firmware.bin").unlink()
    assert fresh.status(max_age_s=0)["firmware_ready"] is False
    empty = Flasher(Tools(None, tmp_path / "nada", tmp_path / "nada"))
    assert empty.status() == {"esptool": False, "firmware": "", "firmware_ready": False, "firmware_stale": False,
                              "envs": [{"key": "esp32s3", "label": "ESP32‑S3"}, {"key": "esp8266", "label": "ESP8266 (NodeMCU / D1 mini)"}]}


def test_run_process_splits_the_output_and_passes_only_the_given_env(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-nao-pode-ir-junto")
    code = "import os, sys; sys.stdout.write('10%\\r20%\\r\\nfim ' + str(os.environ.get('OPENAI_API_KEY')) + '\\n'); sys.stderr.write('erro\\n'); sys.exit(3)"
    lines: list[str] = []
    assert run_process([sys.executable, "-c", code], env=minimal_env(), cwd=None, on_line=lines.append, cancel=None, timeout_s=30.0) == 3
    assert sorted(lines) == sorted(["10%", "20%", "fim None", "erro"]) and lines.index("10%") < lines.index("20%") < lines.index("fim None")
    assert "OPENAI_API_KEY" not in minimal_env()
    assert run_process(["/nao/existe/esptool", "version"], env={}, cwd=None, on_line=None, cancel=None, timeout_s=5.0) == flash_mod.RC_MISSING


def test_run_process_kills_the_whole_group_on_cancel_and_timeout(tmp_path):
    # o processo abre um filho que escreveria um arquivo: matar o grupo leva os dois
    mark = tmp_path / "filho-vivo"
    child = "import sys, time; time.sleep(1.5); open(sys.argv[1], 'w').close()"
    code = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2]]); print('comecei', flush=True); time.sleep(60)"
    cancel = threading.Event()
    t0 = time.time()
    rc = run_process([sys.executable, "-c", code, child, str(mark)], env=minimal_env(), cwd=None, on_line=lambda ln: cancel.set(), cancel=cancel, timeout_s=30.0)
    assert rc == RC_CANCEL and time.time() - t0 < 10.0
    t0 = time.time()
    assert run_process([sys.executable, "-c", "import time; time.sleep(60)"], env=minimal_env(), cwd=None, on_line=None, cancel=None, timeout_s=0.3) == RC_TIMEOUT
    assert time.time() - t0 < 10.0
    time.sleep(1.8)
    assert not mark.exists()


def test_the_whole_fake_flow_from_usb_to_the_first_heartbeat(tmp_path):
    """O modo de mentira de ponta a ponta, como a tarefa de instalar faz: detectar, gravar, hello, autoteste, redes, config, batimento."""
    board = FakeNodeBoard(kind="muda")
    board.sees("MinhaRede")
    opener = fake_opener({FAKE_PORT: board})
    fl = fake_flasher(board, tmp_path / "pronto", runner=FakeRunner(board))
    guard = PortGuard()
    try:
        usb = {u.port: u for u in list_usb(fake_comports)}
        assert usb[FAKE_PORT].label == "CH343" and not usb[FAKE_PORT].native and usb[FAKE_FACE_PORT].native
        assert guard.busy(FAKE_PORT) == ""
        guard.claim(FAKE_PORT)
        ns = NodeSerial(FAKE_PORT, opener=opener)
        assert ns.identify(0.4) == ("muda", None)
        ns.close()
        info = fl.detect(FAKE_PORT)
        assert (info.chip, info.env, info.id) == ("ESP32-S3", "esp32s3", board.id)
        fl.flash(FAKE_PORT, info.env)
        hello = ns.wait_hello(5.0, fw=fl.manifest().fw)
        assert hello["id"] == board.id and compare_mac(info.mac, hello["id"]) == "igual"
        assert ns.autotest() == SIG
        assert "MinhaRede" in [n["ssid"] for n in ns.scan_networks()]
        got = ns.configure(ssid="MinhaRede", password=SENTINEL, role="gas", key=KEY, port=8268)
        ns.close()
        assert got["ok"] is True and got["ip"] == "192.168.68.57" and board.wifi == "ok" and board.beats == 0  # sem `heartbeat`, nada de UDP
        data = board.packet()  # o batimento que ela mandaria pela rede
        assert json.loads(data)["funcao"] == "gas" and SENTINEL.encode() not in data
        assert data.endswith(b',"sig":"' + hmac.new(bytes.fromhex(KEY), data.rsplit(b',"sig":"', 1)[0], hashlib.sha256).digest()[:8].hex().encode() + b'"}')
        assert SENTINEL not in json.dumps(fl._runner.calls, ensure_ascii=False)  # noqa: SLF001 - nem em argumento nem em ambiente do esptool
        with pytest.raises(OSError):
            opener("/dev/cu.nao-existe", 115200)
    finally:
        board.unplug()


def test_usb_port_is_a_plain_record():
    u = UsbPort("/dev/cu.usbmodem1", 0x1A86, 0x55D3, "S", "CH343")
    assert u.aliases == () and not u.native and UsbPort("/dev/x", 0x303A, 0x1001, "", "USB nativa Espressif").native


def test_a_neighbour_network_with_a_control_byte_does_not_break_the_list():
    from brain.boards.usb import _networks

    msg = parse_json('{"ok":true,"cmd":"redes","redes":[{"ssid":"a\x01b","rssi":-40,"canal":1},{"ssid":"Casa","rssi":-50,"canal":6}]}')
    assert msg is not None and msg.get("cmd") == "redes"
    assert [r["ssid"] for r in _networks(msg["redes"])] == ["Casa"]
