"""Placas: o cadastro, o cofre do Wi‑Fi, a assinatura dos batimentos e a escuta UDP que alimenta o sensor de gás."""

import json
import socket
import stat
import time

import pytest

from brain.body import GasLink
from brain.boards.link import AUTOTESTE_SIG, BoardsLink, sign, split_signed
from brain.boards.registry import ID_RE, ROLES, BoardRegistry, WifiVault

KEY = "000102030405060708090a0b0c0d0e0f"
BID = "5ce522750714"
IP = "192.168.68.57"
VECTOR = b'{"fw":"bip-node/1.0","id":"5ce522750714","funcao":"gas","up":61,"b":7,"seq":57,"rssi":-61,"estado":"ok","raw":212,"base":198,"limiar":317'
SENHA = "S3nh@-sentinela-ç"


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def beat(*, bid=BID, key=KEY, funcao="gas", b=7, seq=1, up=61, rssi=-61, fw="bip-node/1.0", **reading) -> bytes:
    """Um batimento como o firmware monta: texto sem fechar, assinado, e a assinatura no fim."""
    if funcao == "gas" and not reading:
        reading = {"estado": "ok", "raw": 212, "base": 198, "limiar": 317}
    d = {"fw": fw, "id": bid, "funcao": funcao, "up": up, "b": b, "seq": seq, "rssi": rssi, **reading}
    body = json.dumps(d, separators=(",", ":")).encode()[:-1]
    return body + b',"sig":"' + sign(body, key).encode() + b'"}'


def _wait(cond, timeout=3.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def rig(tmp_path):
    clock = Clock()
    reg = BoardRegistry(tmp_path / "casa" / "placas.json", clock=clock)
    reg.upsert(BID, key=KEY, role="gas", chip="esp32s3", fw="bip-node/1.0", name="Gás da cozinha", place="Cozinha")
    link = BoardsLink(reg, clock=clock, start=False)
    events: list[dict] = []
    link.on_event = events.append
    return reg, link, clock, events


# ---------------------------------------------------------------- cadastro


def test_registry_persists_reloads_and_forgets(tmp_path):
    path = tmp_path / "casa" / "placas.json"
    reg = BoardRegistry(path)
    b = reg.upsert(BID, key=KEY, role="gas", chip="esp32s3", fw="bip-node/1.0", name="  Gás   da cozinha ", place=" Cozinha ")
    assert (b.name, b.place, b.role, b.boot) == ("Gás da cozinha", "cozinha", "gas", 0) and b.created > 0
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and not list(path.parent.glob("placas.json.*tmp"))
    assert "key" not in b.public() and KEY not in json.dumps(b.public()) and KEY not in repr(b)
    assert set(b.public()) == {"id", "name", "role", "place", "chip", "fw", "created", "last_seen", "last_ip", "boot"}

    reg.update(BID, name="x" * 60, place="Área de Serviço")
    assert len(b.name) == 40 and b.place == "área de serviço"
    assert reg.update(BID, name="   ", place=None, role="inventada") is b and len(b.name) == 40 and b.role == "gas"  # vazio e desconhecido: fica
    assert reg.update("0" * 12, name="x") is None
    with pytest.raises(TypeError):
        reg.update(BID, key="f" * 32)

    again = BoardRegistry(path)
    b2 = again.get(BID)
    assert b2 is not None and b2.key == KEY and b2.place == "área de serviço" and b2.chip == "esp32s3" and [x.id for x in again.list()] == [BID]
    assert again.forget(BID) and not again.forget(BID) and again.get(BID) is None
    assert BoardRegistry(path).list() == [] and stat.S_IMODE(path.stat().st_mode) == 0o600


def test_registry_refuses_bad_ids_keys_and_roles_without_echoing_the_key(tmp_path):
    reg = BoardRegistry(tmp_path / "placas.json")
    for kwargs in ({"bid": "5CE522750714", "key": KEY, "role": "gas"}, {"bid": BID, "key": "segredo-torto", "role": "gas"}, {"bid": BID, "key": KEY, "role": "toque"}):
        with pytest.raises(ValueError) as err:
            reg.upsert(kwargs["bid"], key=kwargs["key"], role=kwargs["role"], chip="esp8266", fw="bip-node/1.0")
        assert "segredo-torto" not in str(err.value)
    assert reg.list() == [] and ID_RE.match(BID) and set(ROLES) == {"vazia", "gas"}


def test_a_new_key_resets_the_accepted_boot(tmp_path):
    reg = BoardRegistry(tmp_path / "placas.json")
    reg.upsert(BID, key=KEY, role="gas", chip="esp32s3", fw="bip-node/1.0", name="Gás")
    reg.seen(BID, IP, "bip-node/1.0", boot=9)
    assert reg.upsert(BID, key=KEY, role="vazia", chip="esp32s3", fw="bip-node/1.1").boot == 9  # mesma chave: o boot fica
    b = reg.upsert(BID, key="ff" * 16, role="vazia", chip="esp32s3", fw="bip-node/1.1")
    assert b.boot == 0 and b.name == "Gás" and b.fw == "bip-node/1.1"


def test_a_corrupted_registry_starts_empty_and_recovers(tmp_path):
    path = tmp_path / "placas.json"
    for junk in ("{não é json", "[1, 2]", '{"boards": "x"}', '{"boards": [7, {"id": "ZZ"}, {"id": "5ce522750714", "boot": "x"}]}'):
        path.write_text(junk, encoding="utf-8")
        assert BoardRegistry(path).list() == []
    path.write_text(json.dumps({"boards": [{"id": BID, "key": "curta", "role": "foguete", "boot": 3, "campo_novo": 1}, {"id": "nada"}]}), encoding="utf-8")
    reg = BoardRegistry(path)
    assert [(b.id, b.key, b.role, b.boot) for b in reg.list()] == [(BID, "", "vazia", 3)]
    reg.upsert("aabbccddeeff", key=KEY, role="vazia", chip="esp8266", fw="bip-node/1.0")
    assert {b.id for b in BoardRegistry(path).list()} == {BID, "aabbccddeeff"}


def test_seen_and_boot_reach_the_disk_at_most_every_30s(tmp_path):
    clock = Clock()
    path = tmp_path / "placas.json"
    reg = BoardRegistry(path, clock=clock)
    reg.upsert(BID, key=KEY, role="gas", chip="esp32s3", fw="bip-node/1.0")
    clock.t += 5
    reg.seen(BID, IP, "bip-node/1.1", boot=7)
    assert reg.get(BID).boot == 7 and BoardRegistry(path).get(BID).boot == 0  # ainda só na memória
    clock.t += 31
    reg.seen(BID, IP, "bip-node/1.1")
    on_disk = BoardRegistry(path).get(BID)
    assert (on_disk.boot, on_disk.fw, on_disk.last_ip, on_disk.last_seen) == (7, "bip-node/1.1", IP, clock.t)
    reg.seen(BID, IP, "bip-node/1.1", boot=8)
    reg.flush()
    assert BoardRegistry(path).get(BID).boot == 8 and stat.S_IMODE(path.stat().st_mode) == 0o600
    reg.seen("0" * 12, IP, "x")  # placa que não existe: nada acontece


# ---------------------------------------------------------------- cofre do Wi‑Fi


def test_vault_keeps_the_password_only_in_the_file(tmp_path):
    path = tmp_path / "casa" / "wifi.json"
    vault = WifiVault(path)
    assert vault.info() == {"ssid": "", "has_password": False, "saved_at": 0.0} and vault.secret() is None
    vault.set("MinhaRede", SENHA)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and not list(path.parent.glob("wifi.json.*tmp"))
    info = vault.info()
    assert info["ssid"] == "MinhaRede" and info["has_password"] is True and info["saved_at"] > 0 and set(info) == {"ssid", "has_password", "saved_at"}
    for text in (json.dumps(info, ensure_ascii=False), repr(vault), str(vault), repr(vars(vault))):
        assert SENHA not in text
    assert repr(vault) == "WifiVault(ssid='MinhaRede')"
    assert vault.secret() == ("MinhaRede", SENHA)

    again = WifiVault(path)
    assert again.info() == info and again.secret() == ("MinhaRede", SENHA) and SENHA not in repr(vars(again))
    again.set("Aberta", "")
    assert again.info()["has_password"] is False and again.secret() == ("Aberta", "")
    again.clear()
    again.clear()
    assert not path.exists() and again.secret() is None and again.info()["ssid"] == "" and WifiVault(path).secret() is None


def test_vault_limits_and_errors_never_quote_what_was_typed(tmp_path):
    path = tmp_path / "wifi.json"
    vault = WifiVault(path)
    bad = [("", "senha-boa-1"), ("r" * 33, "senha-boa-1"), ("ç" * 17, "senha-boa-1"), ("Rede\n", "senha-boa-1"), ("MinhaRede", "curta-7"),
           ("MinhaRede", "s" * 64), ("MinhaRede", "ç" * 32), ("MinhaRede", "senha-boa-1\n"), ("MinhaRede", None), (None, "senha-boa-1")]
    for ssid, password in bad:
        with pytest.raises(ValueError) as err:
            vault.set(ssid, password)
        msg = str(err.value)
        assert msg.startswith(("o nome da rede", "a senha do Wi‑Fi"))
        for typed in (ssid, password):
            assert not typed or typed.strip() not in msg
    assert not path.exists() and vault.secret() is None
    for ssid, password in (("r" * 32, "s" * 8), ("ç" * 16, "s" * 63), ("Rede da Casa 2,4", "")):
        vault.set(ssid, password)
        assert vault.secret() == (ssid, password)


def test_a_corrupted_vault_starts_empty(tmp_path):
    path = tmp_path / "wifi.json"
    for junk in ("{", "[]", '{"ssid": 7, "password": "x"}', '{"ssid": "Casa", "password": 9}', '{"password": "sem-nome-12"}'):
        path.write_text(junk, encoding="utf-8")
        vault = WifiVault(path)
        assert vault.info()["ssid"] == "" and vault.secret() is None
    vault.set("Casa", "senha-boa-1")
    assert WifiVault(path).secret() == ("Casa", "senha-boa-1")


# ---------------------------------------------------------------- assinatura


def test_signature_vector():
    assert sign(VECTOR, KEY) == "3ffa70ccae8f5a95" == AUTOTESTE_SIG
    packet = VECTOR + b',"sig":"3ffa70ccae8f5a95"}'
    assert split_signed(packet) == (VECTOR, "3ffa70ccae8f5a95") and split_signed(packet + b"\n") == (VECTOR, "3ffa70ccae8f5a95")
    assert beat(b=7, seq=57) == packet  # o dublê dos testes monta o mesmo texto que o firmware
    tricky = b'{"x":"a,\\"sig\\":\\"0000000000000000\\"}"' + b',"sig":"3ffa70ccae8f5a95"}'  # corta no último
    assert split_signed(tricky) == (tricky[:-len(b',"sig":"3ffa70ccae8f5a95"}')], "3ffa70ccae8f5a95")
    for other in (b"", b"oi", VECTOR + b"}", VECTOR + b',"sig":"3ffa70ccae8f5a9"}', VECTOR + b',"sig":"3FFA70CCAE8F5A95"}', VECTOR + b',"sig":"3ffa70ccae8f5a95"',
                  b',"sig":"3ffa70ccae8f5a95"}', VECTOR[1:] + b',"sig":"3ffa70ccae8f5a95"}'):
        assert split_signed(other) is None


# ---------------------------------------------------------------- a escuta


def test_a_signed_beat_puts_the_board_online_once(rig):
    reg, link, clock, events = rig
    assert link.live(BID) is None and link.status() == {"port": 8268, "listening": False, "last_error": ""}
    link.feed(beat(seq=1), IP)
    clock.t += 1
    link.feed(beat(seq=2, raw=230, estado="ok", base=198, limiar=317), IP)
    assert events == [{"ev": "online", "id": BID}]
    heard_at = clock.t
    clock.t += 0.4
    assert link.live(BID) == {"online": True, "age_s": 0.4, "ip": IP, "fw": "bip-node/1.0", "up": 61, "rssi": -61, "role": "gas",
                              "data": {"estado": "ok", "raw": 230, "base": 198, "limiar": 317}}
    b = reg.get(BID)
    assert (b.boot, b.last_ip, b.last_seen) == (7, IP, heard_at) and link.unknown() == []


def test_wrong_signature_changes_nothing_and_is_listed(rig):
    reg, link, clock, events = rig
    link.feed(beat(key="ff" * 16, estado="gas", raw=900, base=198, limiar=317), IP)
    forged = beat(seq=5)
    link.feed(forged.replace(b'"estado":"ok"', b'"estado":"gas"'), "192.168.68.99")  # mexeram no texto assinado
    assert link.live(BID) is None and reg.get(BID).boot == 0 and reg.get(BID).last_seen == 0.0
    assert link.unknown() == [{"id": BID, "fw": "bip-node/1.0", "ip": "192.168.68.99", "age_s": 0.0, "why": "assinatura"}]
    assert events == [{"ev": "desconhecida", "id": BID}]  # uma vez por placa
    link.feed(forged, IP)  # o verdadeiro vale, e tira a placa da lista das estranhas
    assert link.live(BID)["online"] and link.unknown() == [] and events[-1] == {"ev": "online", "id": BID}


def test_replays_old_boots_and_old_seqs_are_refused(rig):
    reg, link, clock, events = rig
    link.feed(beat(b=7, seq=10), IP)
    link.feed(beat(b=7, seq=10, raw=999, estado="gas", base=1, limiar=2), IP)  # repetição
    link.feed(beat(b=7, seq=9, raw=999, estado="gas", base=1, limiar=2), IP)  # seq menor
    assert link.live(BID)["data"]["raw"] == 212
    link.feed(beat(b=8, seq=1, raw=300, estado="ok", base=198, limiar=317), IP)  # reiniciou: boot maior, seq recomeça
    assert link.live(BID)["data"]["raw"] == 300 and reg.get(BID).boot == 8
    link.feed(beat(b=7, seq=5000, raw=999, estado="gas", base=1, limiar=2), IP)  # boot menor
    link.feed(beat(b=8, seq=1, raw=999, estado="gas", base=1, limiar=2), IP)
    assert link.live(BID)["data"]["raw"] == 300 and reg.get(BID).boot == 8
    for torto in ({"b": "8", "seq": 2}, {"b": 8, "seq": 2.0}, {"b": True, "seq": 2}, {"b": -1, "seq": 2}, {"b": 2**32, "seq": 1}):
        link.feed(beat(raw=999, estado="gas", base=1, limiar=2, **torto), IP)
    assert link.live(BID)["data"]["raw"] == 300 and reg.get(BID).boot == 8
    link.feed(beat(b=8, seq=2, raw=301, estado="ok", base=198, limiar=317), IP)
    assert link.live(BID)["data"]["raw"] == 301 and events == [{"ev": "online", "id": BID}] and link.unknown() == []


def test_after_the_bip_restarts_the_current_boot_still_counts(rig, tmp_path):
    reg, link, clock, events = rig
    link.feed(beat(b=7, seq=4000), IP)
    link.close()  # grava o que faltava
    reg2 = BoardRegistry(tmp_path / "casa" / "placas.json", clock=clock)
    assert reg2.get(BID).boot == 7
    for registry in (reg, reg2):  # o mesmo cadastro na memória, ou relido do disco
        link2 = BoardsLink(registry, clock=clock, start=False)
        link2.feed(beat(b=6, seq=9000, raw=999, estado="gas", base=1, limiar=2), IP)  # boot antigo: recusado mesmo sem memória de seq
        assert link2.live(BID) is None
        link2.feed(beat(b=7, seq=4001), IP)
        assert link2.live(BID)["online"] and registry.get(BID).boot == 7
        link2.feed(beat(b=7, seq=4001, raw=999, estado="gas", base=1, limiar=2), IP)
        assert link2.live(BID)["data"]["raw"] == 212


def test_outside_addresses_and_big_or_torn_packets_are_ignored(rig):
    reg, link, clock, events = rig
    good = beat()
    link.feed(good, "8.8.8.8")
    link.feed(good, "não é ip")
    link.feed(beat(lixo="x" * 600), IP)
    for torn in (b"", b"oi", good[:-1], good[1:], b"[1,2]" + b',"sig":"' + b"0" * 16 + b'"}', beat(fw="bip-gas/0.1"), beat(fw="bip-face/1.0"), beat(bid="5CE522750714"),
                 beat(bid="curto")):
        link.feed(torn, IP)
    assert link.live(BID) is None and link.unknown() == [] and events == [] and reg.get(BID).last_seen == 0.0
    assert len(beat(lixo="x" * 420)) <= 600
    link.feed(beat(lixo="x" * 420), IP)
    assert link.live(BID)["online"]


def test_unregistered_ids_are_listed_up_to_the_limit(rig):
    reg, link, clock, events = rig
    stranger = "aabbccddeeff"
    link.feed(beat(bid=stranger, key="11" * 16, funcao="vazia"), "192.168.68.60")
    link.feed(beat(bid=stranger, key="11" * 16, funcao="vazia", seq=2), "192.168.68.60")
    clock.t += 3
    assert link.unknown() == [{"id": stranger, "fw": "bip-node/1.0", "ip": "192.168.68.60", "age_s": 3.0, "why": "sem cadastro"}]
    assert events == [{"ev": "desconhecida", "id": stranger}] and link.live(stranger) is None
    for i in range(40):
        link.feed(beat(bid=f"{i:012x}", key="11" * 16, funcao="vazia"), "192.168.68.61")
    assert len(link.unknown()) == BoardsLink.MAX_UNKNOWN == 20 and len(events) == 20
    assert stranger in {u["id"] for u in link.unknown()}  # a enxurrada não expulsa quem já estava
    clock.t += BoardsLink.UNKNOWN_S + 1
    link.check_silence()
    assert link.unknown() == []  # parou de transmitir: sai da lista
    link.feed(beat(bid=stranger, key="11" * 16, funcao="vazia", seq=3), "192.168.68.60")
    reg.upsert(stranger, key="11" * 16, role="vazia", chip="esp8266", fw="bip-node/1.0", name="Nova")  # adotada
    link.feed(beat(bid=stranger, key="11" * 16, funcao="vazia", seq=4), "192.168.68.60")
    assert link.unknown() == [] and link.live(stranger)["online"] and link.live(stranger)["data"] == {}


def test_a_silent_board_goes_offline_and_comes_back(rig):
    reg, link, clock, events = rig
    link.feed(beat(seq=1), IP)
    clock.t += BoardsLink.SILENT_S - 1
    link.check_silence()
    assert link.live(BID)["online"] and events == [{"ev": "online", "id": BID}]
    clock.t += 2
    link.check_silence()
    link.check_silence()
    assert events == [{"ev": "online", "id": BID}, {"ev": "offline", "id": BID}]
    assert link.live(BID)["online"] is False and link.live(BID)["age_s"] == BoardsLink.SILENT_S + 1
    link.feed(beat(seq=2), IP)
    assert events[-1] == {"ev": "online", "id": BID} and len(events) == 3 and link.live(BID)["online"]


def test_a_listener_that_breaks_does_not_break_the_link(rig):
    reg, link, clock, events = rig

    def boom(ev):
        raise RuntimeError("ouvinte quebrado")

    link.on_event = boom
    link.feed(beat(seq=1), IP)
    assert link.live(BID)["online"] and link.status()["last_error"]
    link.on_event = None
    clock.t += 20
    link.check_silence()
    assert link.live(BID)["online"] is False


def test_gas_boards_feed_the_gas_link_with_the_place_from_the_registry(rig):
    reg, link, clock, events = rig
    gas = GasLink(start=False, clock=clock)
    link.gas = gas
    link.feed(beat(seq=1, estado="aquecendo", raw=80, base=0, limiar=0), IP)
    link.feed(beat(seq=2, estado="ok", raw=212, base=198, limiar=317), IP)
    link.feed(beat(seq=3, estado="ok", raw=215, base=198, limiar=317), IP)
    link.feed(beat(seq=4, estado="gas", raw=420, base=198, limiar=317, up=99), IP)
    link.feed(beat(seq=4, estado="ok", raw=1, base=1, limiar=1), IP)  # repetição: não chega ao gás
    link.feed(beat(seq=5, key="ff" * 16, estado="ok", raw=1, base=1, limiar=1), IP)  # forjado: também não
    evs = gas.events()
    assert [(e["ev"], e.get("estado"), e.get("antes")) for e in evs] == [
        ("conectado", None, None), ("estado", "aquecendo", None), ("estado", "ok", "aquecendo"), ("estado", "gas", "ok")]
    assert all(e["id"] == BID and e["local"] == "cozinha" for e in evs) and evs[0]["ip"] == IP and evs[-1]["raw"] == 420
    assert gas.status()["sensors"] == [{"id": BID, "local": "cozinha", "estado": "gas", "raw": 420, "base": 198, "limiar": 317, "up": 99, "ip": IP,
                                        "online": True, "age_s": 0.0}]
    link.feed(beat(seq=6, estado="pegando fogo", raw=1, base=1, limiar=1), IP)  # estado que o gás não conhece: a placa vale, a leitura não
    assert gas.events() == [] and link.live(BID)["data"]["estado"] == "pegando fogo"
    clock.t += GasLink.SILENT_S + 1  # calou: quem percebe é o próprio GasLink
    gas.check_silence()
    assert gas.events() == [{"ev": "sumiu", "id": BID, "local": "cozinha"}]

    reg.update(BID, place="")  # sem cômodo: "casa"
    link.feed(beat(seq=7, estado="ok"), IP)
    assert gas.events()[0] == {"ev": "conectado", "id": BID, "local": "casa", "ip": IP}


def test_the_signed_packet_decides_the_role(rig):
    reg, link, clock, events = rig
    gas = GasLink(start=False, clock=clock)
    link.gas = gas
    link.feed(beat(seq=1, estado="gas", raw=420, base=198, limiar=317), IP)
    assert BID in gas.sensors
    link.feed(beat(seq=2, funcao="vazia"), IP)  # reconfigurada como "só presença"
    assert reg.get(BID).role == "vazia" and events == [{"ev": "online", "id": BID}, {"ev": "mudou", "id": BID}]
    assert BID not in gas.sensors and link.live(BID)["role"] == "vazia" and link.live(BID)["data"] == {}
    assert BoardRegistry(reg.path).get(BID).role == "vazia"  # foi para o disco na hora
    link.feed(beat(seq=3, funcao="vazia"), IP)
    link.feed(beat(seq=4, funcao="foguete", altitude=3), IP)  # função que este Bip não conhece: o cadastro fica
    assert reg.get(BID).role == "vazia" and len(events) == 2 and link.live(BID)["role"] == "foguete"
    gas.events()
    link.feed(beat(seq=5, funcao="gas", estado="ok"), IP)
    assert reg.get(BID).role == "gas" and events[-1] == {"ev": "mudou", "id": BID}
    assert [e["ev"] for e in gas.events()] == ["conectado", "estado"]


def test_a_gas_board_that_never_shows_up_is_reported_once(rig):
    reg, link, clock, events = rig
    reg.upsert("aabbccddeeff", key="11" * 16, role="gas", chip="esp8266", fw="bip-node/1.0", name="Gás da garagem", place="garagem")
    reg.upsert("001122334455", key="22" * 16, role="vazia", chip="esp8266", fw="bip-node/1.0", name="Presença")
    link = BoardsLink(reg, clock=clock, start=False)  # o Bip partiu com as três no cadastro
    gas = GasLink(start=False, clock=clock)
    link.gas = gas
    link.feed(beat(bid="aabbccddeeff", key="11" * 16, estado="ok"), "192.168.68.58")  # a da garagem apareceu
    gas.events()
    clock.t += BoardsLink.MISSING_S - 1
    link.check_silence()
    assert gas.events() == []
    clock.t += 2
    reg.upsert("ffeeddccbbaa", key="33" * 16, role="gas", chip="esp8266", fw="bip-node/1.0", place="sala")  # adotada depois da partida: não conta
    link.check_silence()
    link.check_silence()
    clock.t += 500
    link.check_silence()
    assert gas.events() == [{"ev": "sumiu", "id": BID, "local": "cozinha"}]  # só a que nunca apareceu, uma vez; a "vazia" não é crítica


def test_missing_gas_boards_wait_for_the_gas_link_and_skip_the_forgotten(rig):
    reg, link, clock, events = rig
    reg.upsert("aabbccddeeff", key="11" * 16, role="gas", chip="esp8266", fw="bip-node/1.0", place="garagem")
    link = BoardsLink(reg, clock=clock, start=False)
    clock.t += BoardsLink.MISSING_S + 30
    link.check_silence()  # o gás ainda não foi ligado ao link: espera
    link.drop(BID)  # esquecida antes do aviso
    reg.forget(BID)
    gas = GasLink(start=False, clock=clock)
    link.gas = gas
    link.check_silence()
    link.check_silence()
    assert gas.events() == [{"ev": "sumiu", "id": "aabbccddeeff", "local": "garagem"}]


def test_forgetting_a_board_takes_it_out_of_the_gas_too(rig):
    reg, link, clock, events = rig
    gas = GasLink(start=False, clock=clock)
    link.gas = gas
    link.feed(beat(seq=1, estado="gas", raw=420, base=198, limiar=317), IP)
    gas.events()
    assert BID in gas.sensors and reg.forget(BID)
    link.drop(BID)
    assert link.live(BID) is None and gas.sensors == {} and gas.status()["sensors"] == []
    clock.t += 60
    link.check_silence()
    gas.check_silence()
    # nem "offline" nem "sumiu" de quem foi esquecida; como estava em alarme, só o aviso que solta o alarme
    assert gas.events() == [{"ev": "esquecido", "id": BID, "local": "cozinha"}] and events == [{"ev": "online", "id": BID}]
    link.feed(beat(seq=2), IP)  # continua transmitindo: agora é uma placa sem cadastro
    assert link.unknown()[0]["why"] == "sem cadastro" and gas.sensors == {}

    reg.upsert(BID, key=KEY, role="gas", chip="esp32s3", fw="bip-node/1.0", place="cozinha")
    link.feed(beat(b=8, seq=1), IP)
    reg.forget(BID)  # esquecida sem o drop (corrida): a escuta limpa sozinha, sem avisar ninguém
    clock.t += 1
    link.check_silence()
    assert link.live(BID) is None and gas.sensors == {} and [e["ev"] for e in events] == ["online", "desconhecida", "online"]


def test_hears_a_real_udp_packet(tmp_path):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    reg = BoardRegistry(tmp_path / "placas.json")
    reg.upsert(BID, key=KEY, role="gas", chip="esp32s3", fw="bip-node/1.0", place="cozinha")
    events: list[dict] = []
    gas = GasLink(start=False)
    link = BoardsLink(reg, port)
    link.gas, link.on_event = gas, events.append
    try:
        assert _wait(lambda: link.listening) and link.status() == {"port": port, "listening": True, "last_error": ""}
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as tx:
            tx.sendto(beat(estado="gas", raw=500, base=198, limiar=317), ("127.0.0.1", port))
        assert _wait(lambda: events == [{"ev": "online", "id": BID}])
        assert _wait(lambda: (link.live(BID) or {}).get("online"))
        got: list[dict] = []
        assert _wait(lambda: got.extend(gas.events()) or len(got) >= 2)
        assert [e["ev"] for e in got] == ["conectado", "estado"] and got[1]["estado"] == "gas" and got[1]["local"] == "cozinha"
        assert link.live(BID)["ip"] == "127.0.0.1"
    finally:
        link.close()
    assert not link.listening and BoardRegistry(tmp_path / "placas.json").get(BID).boot == 7


def test_a_board_with_a_broken_key_is_never_accepted(rig):
    import hashlib
    import hmac as _hmac

    reg, link, clock, events = rig
    reg.get(BID).key = ""  # placas.json editado à mão ou estragado
    forged = VECTOR + b',"sig":"' + _hmac.new(b"", VECTOR, hashlib.sha256).hexdigest()[:16].encode() + b'"}'
    link.feed(forged, IP)
    assert link.live(BID) is None and events == [{"ev": "desconhecida", "id": BID}]  # HMAC de chave vazia qualquer um faz
    assert link.unknown()[0]["why"] == "assinatura"


def test_hostile_text_never_reaches_the_screen(rig):
    reg, link, clock, events = rig
    link.feed(b'{"fw":"bip-node\\ud800","id":"aaaaaaaaaaaa","sig":"0000000000000000"}', IP)
    link.feed(b'{"fw":"bip-node/1.0","id":"aaaaaaaaaaaa\\n","sig":"0000000000000000"}', IP)
    assert link.unknown() == []
    reg.update(BID, name="sala \ud83d")  # metade de um emoji vinda do painel: não pode envenenar o cadastro
    reg.flush()
    assert BoardRegistry(reg.path).get(BID).name == "sala"
    link.feed(beat(seq=1, estado="ok"), IP)
    json.dumps(link.status(), ensure_ascii=False).encode("utf-8")


def test_two_bips_on_the_same_notebook_share_the_registry(tmp_path):
    """Simulador e casa abertos juntos: cada um tem o cadastro na memória e os dois gravam o mesmo arquivo."""
    clock = Clock()
    path = tmp_path / "casa" / "placas.json"
    a, b = BoardRegistry(path, clock=clock), BoardRegistry(path, clock=clock)
    a.upsert(BID, key=KEY, role="gas", chip="esp32s3", fw="bip-node/1.0", name="Gás", place="cozinha")
    held = b.get(BID)
    assert held is not None and held.key == KEY  # B enxerga a placa que A acabou de adotar
    other = "222222222222"
    a.upsert(other, key="ff" * 16, role="vazia", chip="esp8266", fw="bip-node/1.0", name="Presença")
    clock.t += 40
    b.seen(BID, IP, "bip-node/1.0", boot=9)  # B grava o "visto por último" dele: não pode apagar a placa nova de A
    assert {x.id for x in BoardRegistry(path).list()} == {BID, other}
    assert a.get(BID).boot == 9 and a.get(BID).last_seen == clock.t
    b.update(BID, name="Gás da cozinha")
    assert a.get(BID).name == "Gás da cozinha" and b.get(BID) is held  # o mesmo objeto, atualizado no lugar
    a.upsert(BID, key="ab" * 16, role="gas", chip="esp32s3", fw="bip-node/1.0")  # configurada de novo: chave nova
    assert b.get(BID).key == "ab" * 16 and b.get(BID).boot == 0
    assert a.forget(other) and b.get(other) is None
    path.write_text("lixo")  # arquivo estragado por fora: ninguém perde o que tem na memória
    assert b.get(BID) is held and len(a.list()) == 1
    vault_a, vault_b = WifiVault(tmp_path / "casa" / "wifi.json"), WifiVault(tmp_path / "casa" / "wifi.json")
    vault_a.set("rede-de-teste", SENHA)
    assert vault_b.info()["ssid"] == "rede-de-teste" and vault_b.info()["has_password"]
    vault_a.clear()
    assert vault_b.info() == {"ssid": "", "has_password": False, "saved_at": 0.0}
