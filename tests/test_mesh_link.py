"""A placa da malha ligada no Bip (`brain/mesh/link.py`): sem placa e sem a biblioteca — uma placa de mentira no lugar."""

from __future__ import annotations

import json

from types import SimpleNamespace

import pytest

from brain.mesh import link as L
from brain.mesh.link import MeshLink, heltec_ports, mesh_ports, port_names, reserve_for, utf8_cut
from brain.mesh.prefs import MeshPrefs, PrefsStore, norm_node

ME = 0x09D3ECF0
SECRET = "00112233445566778899aabbccddeeff"
OTHER = 0xA1B2C3D4
NOW = 1_800_000_000.0


class Clock:
    def __init__(self, t: float = NOW) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


class FakeBoard:
    def __init__(self, nodes: dict | None = None) -> None:
        self.my_num = ME
        self.answer_ip: str | None = None  # responde ao desafio "B>prova" com este IP (None = firmware antigo, não responde)
        self.answer_secret = SECRET
        self.on_receive = None
        self.proofs: list[bytes] = []
        self.last_nonce = ""
        self.nodes = nodes or {}
        self.sent: list[dict] = []
        self.closed = False
        self.next_id = 100

    def me(self) -> dict:
        return {"user": {"longName": "Bip casa", "shortName": "BIP"}, "deviceMetrics": {"batteryLevel": 87, "voltage": 4.01}}

    def radio(self) -> dict:
        return {"region": "BR_902", "preset": "LONG_FAST", "tx": True}

    def send(self, data, dest, *, port, want_ack, on_ack):
        if data.startswith(b"B>prova "):  # o desafio fica à parte: os testes contam os comandos
            self.proofs.append(data)
        if data.startswith(b"B>prova ") and self.answer_ip is not None and self.on_receive is not None:
            from brain.mesh.link import proof_mac
            from brain.mesh.radar import node_id

            import hashlib
            import hmac

            _, nonce, asked = data.decode().split()
            want = hmac.new(self.answer_secret.encode(), f"pedir prova {nonce}".encode(), hashlib.sha256).hexdigest()[:16]
            if asked != want or nonce <= self.last_nonce:  # como o firmware: pedido assinado e nonce que só cresce
                return None
            self.last_nonce = nonce
            mac = proof_mac(self.answer_secret, nonce, node_id(self.my_num), self.answer_ip)
            self.on_receive({"from": self.my_num, "decoded": {"portnum": "PRIVATE_APP", "payload": f"P>prova {self.answer_ip} {mac}".encode()}})
        if data.startswith(b"B>prova "):
            return None
        self.next_id += 1
        self.sent.append({"data": data, "dest": dest, "port": port, "ack": want_ack, "on_ack": on_ack, "id": self.next_id})
        return self.next_id

    def close(self) -> None:
        self.closed = True


class Opener:
    def __init__(self, board: FakeBoard | None = None) -> None:
        self.board = board or FakeBoard()
        self.calls: list[str] = []
        self.cb: dict = {}

    def __call__(self, target, *, tcp, on_receive, on_lost, on_node):
        self.calls.append(target)
        self.cb = {"receive": on_receive, "lost": on_lost, "node": on_node}
        self.board.on_receive = on_receive
        return self.board


def make(tmp_path, *, ports=("/dev/cu.usbserial-0001",), board=None, clock=None, reserve=None, discover=None, probe=None,
         wifi=True, secret=None) -> tuple[MeshLink, Opener]:
    op = Opener(board)
    link = MeshLink(folder=tmp_path / "malha", opener=op, ports=lambda: list(ports), reserve=reserve, clock=clock or Clock(), start=False,
                    wifi=wifi, discover=discover or (lambda: []), probe=probe or (lambda ip: False),
                    secret=SECRET if secret is None else secret, proof_wait_s=0.05)
    return link, op


def text_packet(frm: int, text: str, *, to: int = ME, pki: bool = True) -> dict:
    p = {"from": frm, "to": to, "decoded": {"portnum": "TEXT_MESSAGE_APP", "text": text}, "rxSnr": 5.0, "rxRssi": -90, "hopStart": 3, "hopLimit": 3}
    if pki:
        p["pkiEncrypted"] = True
    return p


# ------------------------------------------------------------------ ligar
def test_connects_imports_the_board_list_and_reports(tmp_path):
    board = FakeBoard({"!a1b2c3d4": {"num": OTHER, "lastHeard": NOW - 60, "user": {"longName": "Repetidora Morro"}, "hopsAway": 0}})
    link, op = make(tmp_path, board=board)
    assert link._connect()
    assert link.connected and link.port == "/dev/cu.usbserial-0001" and link.my_id == "!09d3ecf0"
    ev = link.events()
    assert ev[0]["ev"] == "conectado" and ev[0]["novos"] == 1 and ev[0]["radio"]["region"] == "BR_902"
    st = link.status()
    assert st["name"] == "Bip casa" and st["battery"] == 87 and st["known"] == 1 and st["heard_1h"] == 1


def test_auto_refuses_two_cp210x_and_waits_for_reserve(tmp_path):
    link, op = make(tmp_path, ports=("/dev/cu.usbserial-1", "/dev/cu.usbserial-2"))
    assert not link._connect() and "mais de uma placa" in link.last_error and op.calls == []
    link2, op2 = make(tmp_path, reserve=lambda port: False)
    assert not link2._connect() and op2.calls == []  # o rosto está olhando a porta: tenta na próxima volta


def test_heltec_ports_keeps_cu_names_and_excludes():
    P = lambda dev, vid=0x10C4, pid=0xEA60: SimpleNamespace(device=dev, vid=vid, pid=pid)  # noqa: E731
    ports = [P("/dev/cu.usbserial-0001"), P("/dev/tty.usbserial-0001"), P("/dev/cu.usbmodem1101", 0x303A, 0x1001)]
    assert heltec_ports(ports) == ["/dev/cu.usbserial-0001"]
    assert heltec_ports(ports, exclude=["/dev/cu.usbserial-0001"]) == ["/dev/tty.usbserial-0001"]
    assert port_names("/dev/cu.usbserial-0001") == {"/dev/cu.usbserial-0001", "/dev/tty.usbserial-0001"}


def test_mesh_ports_only_lists_when_enabled(monkeypatch):
    monkeypatch.setattr(L, "heltec_ports", lambda exclude=(): ["/dev/cu.usbserial-0001"])
    on = SimpleNamespace(mesh_enabled=True, mesh_port="auto", mesh_host="", body_serial_port=None)
    assert mesh_ports(on) == ["/dev/cu.usbserial-0001", "/dev/tty.usbserial-0001"]
    assert mesh_ports(SimpleNamespace(mesh_enabled=False, mesh_port="auto", mesh_host="")) == []
    assert mesh_ports(SimpleNamespace(mesh_enabled=True, mesh_port="auto", mesh_host="10.0.0.9")) == []


def test_reserve_excludes_the_port_from_face_and_touch():
    face = SimpleNamespace(exclude=set(), probing=None)
    touch = SimpleNamespace(exclude=set(), probing="/dev/tty.usbserial-0001")
    sim = SimpleNamespace(body=SimpleNamespace(face=face), touch=SimpleNamespace(link=touch))
    r = reserve_for(sim)
    assert r("/dev/cu.usbserial-0001") is False  # o toque está olhando a mesma placa agora
    assert "/dev/cu.usbserial-0001" in face.exclude and "/dev/tty.usbserial-0001" in touch.exclude
    touch.probing = None
    assert r("/dev/cu.usbserial-0001") is True


# ------------------------------------------------------------------ o que chega
def test_text_dm_becomes_an_event_with_the_key_flag(tmp_path):
    link, op = make(tmp_path)
    link._connect()
    link.events()
    op.cb["receive"](text_packet(OTHER, "oi\nBip", pki=True))
    op.cb["receive"](text_packet(OTHER, "no canal", to=0xFFFFFFFF, pki=False))
    ev = [e for e in link.events() if e["ev"] == "mensagem"]
    assert ev[0]["dm"] and ev[0]["pki"] and ev[0]["text"] == "oi Bip" and ev[0]["from"] == "!a1b2c3d4"
    assert not ev[1]["dm"] and not ev[1]["pki"]
    assert [m["text"] for m in link.messages] == ["oi Bip", "no canal"]


def test_board_button_requests_only_from_the_board_itself(tmp_path):
    link, op = make(tmp_path)
    link._connect()
    link.events()
    priv = lambda frm, payload: {"from": frm, "to": ME, "decoded": {"portnum": "PRIVATE_APP", "payload": payload}}  # noqa: E731
    op.cb["receive"](priv(ME, b"P>casa"))
    op.cb["receive"](priv(ME, b"B>rosto feliz"))  # eco do que o Bip mandou
    op.cb["receive"](priv(OTHER, b"P>chamar"))  # outro nó tentando apertar o botão pelo rádio
    assert link.events() == [{"ev": "pedido", "what": "casa"}]


# ------------------------------------------------------------------ o rosto do OLED
def test_oled_commands_keep_the_latest_and_go_to_the_board_itself(tmp_path):
    link, op = make(tmp_path)
    link._connect()
    link.oled("rosto", "triste")
    link.oled("rosto", "feliz")
    link.oled("fala", "Oi, tudo bem?")
    link.oled("oi", "Bip")
    link._flush_oled()
    sent = op.board.sent
    assert [s["data"] for s in sent] == [b"B>oi Bip", b"B>rosto feliz", "B>fala Oi, tudo bem?".encode()]
    assert all(s["dest"] == ME and s["port"] == L.PRIVATE_APP and not s["ack"] for s in sent)
    with pytest.raises(ValueError):
        link.oled("apagar_tudo")


def test_oled_text_is_cut_on_a_letter_boundary(tmp_path):
    link, op = make(tmp_path)
    link._connect()
    link.oled("fala", "ã" * 300)
    link._flush_oled()
    data = op.board.sent[-1]["data"]
    assert len(data) <= L.MAX_TEXT_BYTES and data.decode("utf-8").startswith("B>fala ã")
    assert utf8_cut("ação", 2) == "a"


# ------------------------------------------------------------------ mandar texto
def test_texts_are_paced_and_track_the_ack(tmp_path):
    clock = Clock()
    link, op = make(tmp_path, clock=clock)
    link._connect()
    a = link.send_text("primeira", "!a1b2c3d4")
    b = link.send_text("segunda")
    link._flush_text()
    link._flush_text()
    assert [s["data"] for s in op.board.sent] == [b"primeira"]  # a segunda espera a vez
    assert a["state"] == "enviada" and b["state"] == "na fila"
    clock.t += L.TEXT_GAP_S
    link._flush_text()
    assert op.board.sent[-1]["dest"] == "^all" and b["state"] == "enviada"
    op.board.sent[0]["on_ack"]({"from": OTHER, "decoded": {"routing": {"errorReason": "NONE"}}})
    assert a["state"] == "entregue"
    op.board.sent[0]["on_ack"]({"from": OTHER, "decoded": {"routing": {"errorReason": "MAX_RETRANSMIT"}}})
    assert a["state"] == "sem resposta"


def test_send_validates_and_caps_the_hour(tmp_path, monkeypatch):
    link, op = make(tmp_path)
    with pytest.raises(ValueError):
        link.send_text("   ")
    with pytest.raises(ValueError):
        link.send_text("oi", "fulano")
    monkeypatch.setattr(L, "TEXT_PER_HOUR", 2)
    link.send_text("1")
    link.send_text("2")
    with pytest.raises(RuntimeError):
        link.send_text("3")


def test_pause_closes_and_resume_reconnects(tmp_path):
    clock = Clock()
    link, op = make(tmp_path, clock=clock)
    link._connect()
    link.events()
    link.pause(60)
    assert not link.connected and op.board.closed and link.paused and link.status()["paused_s"] == 60
    assert link.events()[0]["ev"] == "desconectado"
    link.resume()
    assert not link.paused and link._connect()


def test_node_lookup_by_name_short_or_id(tmp_path):
    board = FakeBoard({"!a1b2c3d4": {"num": OTHER, "lastHeard": NOW - 60, "user": {"longName": "João do Sítio", "shortName": "JS"}}})
    link, _ = make(tmp_path, board=board)
    link._connect()
    assert link.node("joao do sitio").id == "!a1b2c3d4" and link.node("JS").id == "!a1b2c3d4" and link.node("a1b2c3d4").id == "!a1b2c3d4"
    assert link.node("ninguém") is None


# ------------------------------------------------------------------ preferências do dono
def test_prefs_validate_and_persist(tmp_path):
    assert norm_node("A1B2C3D4") == "!a1b2c3d4" and norm_node(OTHER) == "!a1b2c3d4" and norm_node("xyz") is None
    store = PrefsStore(tmp_path)
    assert store.get().owners == [] and store.get().mirror_face and store.get().require_pki and store.get().speak == []
    store.update({"owners": [{"id": "a1b2c3d4", "name": "  Leo  "}], "radio_alerts": ["gas", "foguete"], "speak": ["mensagens"]})
    again = PrefsStore(tmp_path).get()
    assert again.owners == [{"id": "!a1b2c3d4", "name": "Leo"}] and again.radio_alerts == ["gas"] and again.speak == ["mensagens"]
    assert again.owner("!A1B2C3D4")["name"] == "Leo"
    for bad in ({"owners": [{"id": "zz", "name": "x"}]}, {"owners": [{"id": "!1", "name": ""}]},
                {"owners": [{"id": "!1", "name": "a"}, {"id": "1", "name": "b"}]}):
        with pytest.raises(ValueError):
            MeshPrefs.from_dict(bad)


# ------------------------------------------------------------------ o que a revisão pegou
def test_spoofed_board_request_from_the_radio_is_ignored(tmp_path):
    link, op = make(tmp_path)
    link._connect()
    link.events()
    op.cb["receive"]({"from": ME, "to": ME, "transportMechanism": "TRANSPORT_LORA", "decoded": {"portnum": "PRIVATE_APP", "payload": b"P>chamar"}})
    assert link.events() == []


def test_implicit_ack_rearms_and_silence_expires(tmp_path):
    clock = Clock()
    rearmed = []
    board = FakeBoard()
    board.rearm = lambda pid, cb: rearmed.append(pid)
    link, op = make(tmp_path, board=board, clock=clock)
    link._connect()
    a = link.send_text("oi", "!a1b2c3d4")
    link._flush_text()
    op.board.sent[0]["on_ack"]({"from": ME, "decoded": {"routing": {"errorReason": "NONE"}}})  # um vizinho repetiu
    assert a["state"] == "a caminho" and rearmed == [a["id"]]
    clock.t += L.ACK_WAIT_S
    link._expire_acks()
    assert a["state"] == "sem confirmação"


def test_local_nak_before_send_returns_is_kept(tmp_path):
    board = FakeBoard()
    orig = board.send

    def send(data, dest, *, port, want_ack, on_ack):
        on_ack({"from": ME, "decoded": {"routing": {"errorReason": "PKI_SEND_FAIL_PUBLIC_KEY"}}})  # a placa recusou na hora
        return orig(data, dest, port=port, want_ack=want_ack, on_ack=on_ack)

    board.send = send
    link, op = make(tmp_path, board=board)
    link._connect()
    a = link.send_text("oi", "!a1b2c3d4")
    link._flush_text()
    assert a["state"].startswith("falhou")


def test_pause_while_opening_gives_the_port_back(tmp_path):
    link, op = make(tmp_path)
    real = op.__call__

    def slow_open(*a, **k):
        link.paused_until = link.clock() + 60  # pediram a porta enquanto ela abria
        return real(*a, **k)

    link._opener = slow_open
    assert not link._connect() and op.board.closed and not link.connected


def test_connect_error_does_not_kill_the_thread(tmp_path, monkeypatch):
    link, op = make(tmp_path)
    monkeypatch.setattr(link.radar, "import_nodes", lambda nodes: (_ for _ in ()).throw(RuntimeError("dictionary changed size")))
    link.scan_s = 0.01
    t = __import__("threading").Thread(target=link._run, daemon=True)
    t.start()
    __import__("time").sleep(0.1)
    link._stop.set()
    link._wake.set()
    t.join(1)
    assert "dictionary changed size" in link.last_error and not t.is_alive()


def test_vibra_goes_to_the_board(tmp_path):
    link, op = make(tmp_path)
    link._connect()
    link.oled("vibra", "duplo")
    link._flush_oled()
    assert op.board.sent[-1]["data"] == b"B>vibra duplo" and op.board.sent[-1]["port"] == L.PRIVATE_APP



def test_a_new_diz_drops_the_old_reply_parts_still_queued(tmp_path):
    link, op = make(tmp_path)
    link.oled("diz", "resposta velha, parte 1")
    link.oled("diz2", "parte 2 da velha")
    link.oled("diz3", "parte 3 da velha")
    link.oled("diz", "Não entendi.")
    assert link._oled == {"diz": "Não entendi."}
    link.oled("diz2", "e o resto")
    assert link._oled == {"diz": "Não entendi.", "diz2": "e o resto"}


def test_reply_parts_enter_the_queue_together_and_in_order(tmp_path):
    link, op = make(tmp_path)
    link._connect()
    link.oled("diz", "outra coisa")
    link.oled("diz3", "pedaço velho")
    link.say_parts(["A1 — certo…", "A2"])
    assert link._oled == {"diz": 'A1 - certo...', "diz2": "A2"}  # o pedaço velho saiu; o texto já é o que a fonte desenha
    link._flush_oled()
    assert [s["data"] for s in op.board.sent] == ["B>diz A1 - certo...".encode(), b"B>diz2 A2"]


def test_commands_that_did_not_go_out_come_back_to_the_queue(tmp_path):
    link, op = make(tmp_path)
    link.oled("diz", "sem placa ainda")  # sem placa aberta: espera
    link._flush_oled()
    assert link._oled == {"diz": "sem placa ainda"}
    link._connect()
    real_send, calls = op.board.send, []

    def flaky(data, dest, **kw):
        calls.append(data)
        if data.startswith(b"B>diz2"):
            raise OSError("cabo mexeu")
        return real_send(data, dest, **kw)

    op.board.send = flaky
    link._oled.clear()
    link.say_parts(["P1", "P2", "P3"])
    link.oled("rosto", "feliz")
    with pytest.raises(OSError):
        link._flush_oled()
    assert link._oled == {"diz2": "P2", "diz3": "P3"}  # o que não saiu volta (o rosto e o diz já foram)
    link.say_parts(["novo"])  # uma resposta nova antes de a porta voltar: o resto da velha não volta junto
    link._requeue_oled({"diz2": "P2", "diz3": "P3"}, ["diz2", "diz3"])
    assert link._oled == {"diz": "novo"}



# ------------------------------------------------------------------ sem o cabo: a mesma placa pelo Wi‑Fi
def test_board_on_battery_is_found_on_wifi_after_it_was_on_usb(tmp_path):
    from brain.mesh.radar import node_id

    me = node_id(ME)
    usb = ["/dev/cu.usbserial-0001"]
    link, op = make(tmp_path, ports=(), discover=lambda: [{"id": me, "ip": "192.168.68.72", "port": 4403}])
    op.board.answer_ip = "192.168.68.72"  # no cabo, ela prova quem é e conta o IP do Wi‑Fi dela
    link._ports = lambda: list(usb)
    assert link._connect() and link.via == "usb" and link.board_ip == "" and op.calls == usb
    assert json.loads((tmp_path / "malha" / "placa.json").read_text()) == {"id": me, "ip": "192.168.68.72"}
    link._drop("cabo solto")
    usb.clear()  # agora na bateria
    link._probe = lambda ip: ip == "192.168.68.72"
    assert link._connect() and op.calls[-1] == "192.168.68.72" and link.via == "wifi" and link.board_ip == "192.168.68.72"
    assert link.status()["via"] == "wifi"
    # e depois de reiniciar o Bip, sem nunca ter voltado ao cabo
    link2, op2 = make(tmp_path, ports=(), probe=lambda ip: ip == "192.168.68.72")
    op2.board.answer_ip = "192.168.68.72"
    assert link2._connect() and op2.calls == ["192.168.68.72"]


def test_usb_board_with_old_firmware_still_works_but_learns_no_ip(tmp_path):
    link, op = make(tmp_path)  # a placa não responde à prova (firmware antigo)
    assert link._connect() and link.via == "usb" and "ip" not in link.known


def test_wifi_needs_the_board_to_prove_it_knows_the_secret(tmp_path):
    from brain.mesh.radar import node_id

    # anuncia o id da nossa e responde com o mesmo número do nó — mas não sabe o segredo
    link, op = make(tmp_path, ports=(), discover=lambda: [{"id": node_id(ME), "ip": "192.168.68.66", "port": 4403}])
    link.known = {"id": node_id(ME)}
    op.board.answer_ip, op.board.answer_secret = "192.168.68.66", "outro-segredo"
    assert not link._connect() and op.board.closed and "não provou" in link.last_error and not link.connected
    assert "ip" not in link.known  # e nada foi aprendido dele
    # não responder também não vale
    link2, op2 = make(tmp_path / "b", ports=(), discover=lambda: [{"id": node_id(ME), "ip": "192.168.68.66", "port": 4403}])
    link2.known = {"id": node_id(ME)}
    assert not link2._connect() and not link2.connected


def test_wifi_proof_relayed_from_the_real_board_does_not_count(tmp_path):
    from brain.mesh.radar import node_id

    # um impostor em .66 repassa o desafio à placa de verdade (.72) e devolve a resposta dela: o IP assinado não é o dele
    link, op = make(tmp_path, ports=(), discover=lambda: [{"id": node_id(ME), "ip": "192.168.68.66", "port": 4403}])
    link.known = {"id": node_id(ME)}
    op.board.answer_ip = "192.168.68.72"
    assert not link._connect() and "outro endereço" in link.last_error


def test_without_a_secret_there_is_no_wifi_fallback(tmp_path):
    link, op = make(tmp_path, ports=(), secret="")
    assert not link.wifi


def test_nothing_from_a_board_counts_before_it_is_accepted(tmp_path):
    link, op = make(tmp_path)
    link._on_receive({"from": ME, "decoded": {"portnum": "PRIVATE_APP", "payload": b"P>casa"}})
    link._on_receive(text_packet(0x1234, "oi"))
    assert link.events() == [] and not list(link.messages)


def test_wifi_board_that_answers_as_another_node_is_dropped(tmp_path):
    link, op = make(tmp_path, ports=(), discover=lambda: [{"id": "!8fc42bb4", "ip": "192.168.68.66", "port": 4403}])
    link.known = {"id": "!8fc42bb4", "ip": "192.168.68.66"}  # o mDNS diz que é a nossa, mas o nó que responde é outro (ME)
    link._probe = lambda ip: True
    op.board.answer_ip = "192.168.68.66"
    assert not link._connect() and op.board.closed and "não é a placa da malha" in link.last_error and not link.connected
    assert "ip" not in link.known and link._last_discover < 0  # o IP velho foi esquecido: o mDNS roda já


def test_wifi_discovery_is_faster_right_after_losing_the_board(tmp_path):
    from brain.mesh.radar import node_id

    clock = Clock()
    calls = []
    link, op = make(tmp_path, ports=(), clock=clock, discover=lambda: calls.append(clock()) or [])
    link.known = {"id": node_id(ME), "ip": "192.168.68.72"}
    link._lost_at = clock()  # acabou de tirar o cabo
    assert link._wifi_targets() == [] and len(calls) == 1
    clock.t += 5
    link._wifi_targets()
    assert len(calls) == 2  # perto da perda: de novo em poucos segundos
    clock.t += 200
    link._wifi_targets()
    clock.t += 5
    link._wifi_targets()
    assert len(calls) == 3  # longe dela: a cada 30 s
    link._probe = lambda ip: True
    assert link._wifi_targets() == ["192.168.68.72"]


def test_a_board_silent_on_wifi_counts_as_lost(tmp_path):
    from brain.mesh import link as L

    link, op = make(tmp_path)
    assert link._connect()
    link.via = "wifi"
    op.board.idle_s = lambda: L.WIFI_SILENT_S + 1
    link._stop.set()  # uma volta só do laço
    link._stop.clear()
    calls = []
    link._drop = lambda why="", **k: (calls.append(why), link._stop.set())
    link._run()
    assert calls and "Wi‑Fi" in calls[0]


def test_wifi_fallback_can_be_turned_off_and_is_off_with_a_fixed_port(tmp_path):
    from brain.mesh.link import MeshLink as ML

    link, op = make(tmp_path, ports=(), wifi=False)
    link.known = {"id": "!8fc42bb4", "ip": "192.168.68.72"}
    link._probe = lambda ip: True
    assert link._targets() == []
    assert not ML("/dev/cu.usbserial-0009", folder=tmp_path / "b", start=False, secret=SECRET).wifi
    assert not ML("auto", "192.168.68.72", folder=tmp_path / "c", start=False, secret=SECRET).wifi


def test_proof_mac_matches_the_firmware_format():
    import hashlib
    import hmac

    from brain.mesh.link import proof_mac

    want = hmac.new(SECRET.encode(), b"prova 0011aabb !8fc42bb4 192.168.68.72", hashlib.sha256).hexdigest()[:16]
    assert proof_mac(SECRET, "0011aabb", "!8fc42bb4", "192.168.68.72") == want



# ------------------------------------------------------------------ depois da prova: os pedidos do botão assinados
def signed_request(link, what, seq):
    import hashlib
    import hmac

    body = f"{what} {seq}"
    mac = hmac.new(link._session, body.encode(), hashlib.sha256).hexdigest()[:16]
    return {"from": ME, "decoded": {"portnum": "PRIVATE_APP", "payload": f"P>{body} {mac}".encode()}}


def test_button_requests_are_signed_with_the_session_after_the_proof(tmp_path):
    link, op = make(tmp_path)
    op.board.answer_ip = "-"
    assert link._connect() and link._session is not None
    link.via = "wifi"
    link._on_receive({"from": ME, "decoded": {"portnum": "PRIVATE_APP", "payload": b"P>casa"}})  # sem assinatura
    link._on_receive(signed_request(link, "casa", 1))
    link._on_receive(signed_request(link, "casa", 1))  # repetido (replay)
    link._on_receive(signed_request(link, "chamar", 2))
    assert [e["what"] for e in link.events() if e["ev"] == "pedido"] == ["casa", "chamar"]


def test_on_usb_an_old_firmware_without_session_still_asks(tmp_path):
    link, op = make(tmp_path)  # não responde à prova: sem sessão
    assert link._connect() and link._session is None and link.via == "usb"
    link._on_receive({"from": ME, "decoded": {"portnum": "PRIVATE_APP", "payload": b"P>casa"}})
    assert [e["what"] for e in link.events() if e["ev"] == "pedido"] == ["casa"]
    assert link._no_proof_usb  # e não espera a prova de novo a cada cabo
    link._drop("cabo solto")
    assert link._connect() and op.board.proofs.count(op.board.proofs[0]) == 1 and len(op.board.proofs) == 1


def test_a_board_being_proved_does_not_rename_saved_nodes(tmp_path):
    link, op = make(tmp_path)
    link._proving = {"num": ME}
    link._on_node({"num": 0xA1B2C3D4, "user": {"id": "!a1b2c3d4", "longName": "Mae", "shortName": "MAE"}})
    link._proving = None
    assert "!a1b2c3d4" not in link.store.nodes


def test_messages_say_how_they_arrived(tmp_path):
    link, op = make(tmp_path)
    assert link._connect()
    link.via = "wifi"
    link._on_receive(text_packet(0x1234ABCD, "oi"))
    msgs = [e for e in link.events() if e["ev"] == "mensagem"]
    assert msgs and msgs[0]["via"] == "wifi"


def test_tcp_send_waits_for_queue_space_then_gives_up(monkeypatch):
    import threading as th

    from brain.mesh import link as L

    class Iface:
        hostname = "192.168.68.72"
        isConnected = th.Event()
        queueStatus = SimpleNamespace(free=0)

        def sendData(self, *a, **k):
            return SimpleNamespace(id=7)

    iface = Iface()
    iface.isConnected.set()
    board = L.LibBoard.__new__(L.LibBoard)
    board.iface, board.tcp = iface, True
    monkeypatch.setattr(L, "QUEUE_WAIT_S", 0.3)
    th.Timer(0.1, lambda: setattr(iface, "queueStatus", SimpleNamespace(free=5))).start()
    assert board.send(b"B>oi", 1, port=256, want_ack=False, on_ack=None) == 7  # a placa repôs o espaço a tempo
    iface.queueStatus = SimpleNamespace(free=0)
    with pytest.raises(L.RadarError):
        board.send(b"B>oi", 1, port=256, want_ack=False, on_ack=None)


def test_queue_status_counts_as_a_sign_of_life():
    import time as t

    from brain.mesh import link as L

    board = L.LibBoard.__new__(L.LibBoard)
    board.last_rx = t.time() - 500
    board.iface = SimpleNamespace(last_qs=t.time() - 10)
    assert board.idle_s() < 20


def test_close_survives_a_board_that_vanished(tmp_path):
    link, op = make(tmp_path)
    assert link._connect()

    def boom(*a, **k):
        raise L.RadarError("a placa no Wi‑Fi parou de responder")

    op.board.send = boom
    link.close()  # não levanta: o desligamento do Bip segue



def test_proof_requests_are_signed_and_always_grow(tmp_path):
    link, op = make(tmp_path)
    op.board.answer_ip = "-"
    nonces = []
    for _ in range(3):
        assert link._connect() and link._session is not None
        nonces.append(op.board.proofs[-1].split()[1])
        link._drop("cabo solto")
    assert nonces == sorted(nonces) and len(set(nonces)) == 3 and all(len(n) == 16 for n in nonces)


def test_signed_request_without_session_on_usb_still_works_and_asks_for_a_new_proof(tmp_path):
    link, op = make(tmp_path)  # sem resposta à prova: sem sessão aqui, mas a placa assina (a prova se perdeu)
    assert link._connect() and link._session is None
    link._on_receive({"from": ME, "decoded": {"portnum": "PRIVATE_APP", "payload": b"P>casa 3 0123456789abcdef"}})
    assert [e["what"] for e in link.events() if e["ev"] == "pedido"] == ["casa"] and link._reprove
    # pelo Wi‑Fi o mesmo pedido não vale
    link.via = "wifi"
    link._on_receive({"from": ME, "decoded": {"portnum": "PRIVATE_APP", "payload": b"P>casa 4 0123456789abcdef"}})
    assert not [e for e in link.events() if e["ev"] == "pedido"]


def test_a_wrong_session_signature_triggers_a_new_proof_in_the_link_thread(tmp_path):
    link, op = make(tmp_path)
    op.board.answer_ip = "-"
    assert link._connect()
    old = link._session
    link._on_receive({"from": ME, "decoded": {"portnum": "PRIVATE_APP", "payload": b"P>casa 1 0123456789abcdef"}})
    assert link._reprove
    link._drop = lambda *a, **k: link._stop.set()
    calls = []
    link._flush_text = lambda: (calls.append(1), link._stop.set())
    link._run()
    assert not link._reprove and link._session is not None and link._session != old and link.connected



def test_a_pause_in_the_middle_of_a_new_proof_does_not_leave_a_ghost_link(tmp_path):
    link, op = make(tmp_path)
    op.board.answer_ip = "-"
    assert link._connect()
    link._reprove = True
    real = link._prove

    def prove_and_pause(board, num, node):
        got = real(board, num, node)
        link.pause(60)  # o painel (ou o malha-firmware) pediu a porta enquanto a prova rodava
        link._stop.set()
        return got

    link._prove = prove_and_pause
    link._run()
    assert not link.connected and link.board is None and link._session is None


def test_radio_messages_keep_arriving_during_a_new_proof(tmp_path):
    link, op = make(tmp_path)
    assert link._connect()
    link._proving = {"num": ME, "nonce": "0", "node": "!x", "event": None, "got": None}
    link._on_receive(text_packet(0x1234ABCD, "socorro, caí no quintal"))
    link._on_receive({"from": ME, "decoded": {"portnum": "PRIVATE_APP", "payload": b"P>casa"}})  # o botão espera
    link._proving = None
    evs = link.events()
    assert [e["ev"] for e in evs if e["ev"] in ("mensagem", "pedido")] == ["mensagem"]



def test_a_button_press_during_a_new_proof_is_checked_after_it(tmp_path):
    import hashlib
    import hmac

    link, op = make(tmp_path)
    op.board.answer_ip = "-"
    assert link._connect()
    link._reprove = True
    real = link._prove

    def prove_with_a_press(board, num, node):
        got = real(board, num, node)
        # o firmware já assina com a sessão nova; o aperto chegou enquanto a prova corria
        body = "casa 1"
        mac = hmac.new(link._session, body.encode(), hashlib.sha256).hexdigest()[:16]
        link._held.append(f"{body} {mac}")
        link._stop.set()
        return got

    link._prove = prove_with_a_press
    link._run()
    assert [e["what"] for e in link.events() if e["ev"] == "pedido"] == ["casa"]


def test_a_new_proof_over_wifi_must_sign_the_same_address(tmp_path):
    link, op = make(tmp_path)
    op.board.answer_ip = "-"
    assert link._connect()
    link.via, link.board_ip = "wifi", "192.168.68.72"
    op.board.answer_ip = "192.168.68.99"  # a prova nova assina outro IP
    link._reprove = True
    dropped = []
    link._drop = lambda why="", **k: (dropped.append(why), link._stop.set())
    link._run()
    assert dropped and "outro endereço" in link.last_error


def test_a_pause_during_the_first_proof_gives_the_port_back(tmp_path):
    link, op = make(tmp_path)
    real = link._prove

    def prove_then_pause(board, num, node):
        got = real(board, num, node)
        link.pause(60)
        return got

    link._prove = prove_then_pause
    assert not link._connect() and op.board.closed and not link.connected
