"""Radar de malha (`brain/mesh/radar.py`): sem placa e sem a biblioteca meshtastic — só os dicionários que ela entrega."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from brain.mesh.radar import (Announcer, Event, Node, Radar, RadarError, Store, bip_speaker, build_parser, clean, distance_km,
                              find_heltec, how_far, node_id, report, summarize)

ME = 0x09D3ECF0
NOW = 1_800_000_000.0


class Clock:
    def __init__(self, t: float = NOW) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def make(tmp_path, clock: Clock | None = None) -> Radar:
    return Radar(Store(tmp_path / "malha"), my_num=ME, clock=clock or Clock())


def packet(num: int, port: str = "TELEMETRY_APP", **extra) -> dict:
    decoded = {"portnum": port}
    for k in ("text", "user", "position"):
        if k in extra:
            decoded[k] = extra.pop(k)
    return {"from": num, "to": 0xFFFFFFFF, "decoded": decoded, "rxSnr": 6.5, "rxRssi": -98, "hopStart": 3, "hopLimit": 3, **extra}


# ------------------------------------------------------------------ texto que vem do rádio
def test_clean_keeps_one_short_line_and_no_command():
    assert clean("  /falar\x00 oi\n\n/dormir agora  ") == "falar oi /dormir agora"
    assert clean("x" * 500, 40) == "x" * 40
    assert clean(None) == ""


def test_node_id_and_distance():
    assert node_id(ME) == "!09d3ecf0"
    assert distance_km(None, (0.0, 0.0)) is None
    km = distance_km((-23.5505, -46.6333), (-23.5874, -46.6576))  # Sé → Ibirapuera
    assert 4.0 < km < 5.5


# ------------------------------------------------------------------ pacotes
def test_first_packet_is_a_new_node_and_the_second_is_not(tmp_path):
    r = make(tmp_path)
    ev = r.on_packet(packet(0xAABBCCDD))
    assert [e.kind for e in ev] == ["novo"]
    n = ev[0].node
    assert (n.id, n.hops, n.direct, n.snr, n.rssi, n.packets) == ("!aabbccdd", 0, True, 6.5, -98, 1)
    assert r.on_packet(packet(0xAABBCCDD)) == []
    assert r.store.nodes["!aabbccdd"].packets == 2


def test_own_packets_and_garbage_are_ignored(tmp_path):
    r = make(tmp_path)
    assert r.on_packet(packet(ME)) == []
    assert r.on_packet({"from": None}) == []
    assert r.on_packet({"from": 0xFFFFFFFF}) == []
    assert r.store.nodes == {}


def test_hops_keep_the_smallest_and_unknown_stays_unknown(tmp_path):
    r = make(tmp_path)
    r.on_packet(packet(1, hopStart=3, hopLimit=1))
    assert r.store.nodes[node_id(1)].hops == 2 and not r.store.nodes[node_id(1)].direct
    r.on_packet(packet(1, hopStart=3, hopLimit=3))
    assert r.store.nodes[node_id(1)].hops == 0 and r.store.nodes[node_id(1)].direct
    p = packet(2)
    del p["hopStart"]
    r.on_packet(p)
    assert r.store.nodes[node_id(2)].hops is None


def test_nodeinfo_names_the_node_and_position_places_it(tmp_path):
    r = make(tmp_path)
    r.my_pos = (-23.5505, -46.6333)
    r.on_packet(packet(7, "NODEINFO_APP", user={"longName": "Ana\nBase [x]", "shortName": "ANA", "hwModel": "HELTEC_V3"}))
    r.on_packet(packet(7, "POSITION_APP", position={"latitudeI": -235874000, "longitudeI": -466576000}))
    n = r.store.nodes[node_id(7)]
    assert (n.name, n.short, n.hw) == ("Ana Base [x]", "ANA", "HELTEC_V3")
    assert 4.0 < r.distance(n) < 5.5


def test_text_message_is_an_event_with_clean_text(tmp_path):
    r = make(tmp_path)
    ev = r.on_packet(packet(9, "TEXT_MESSAGE_APP", text="oi\n/dormir"))
    assert [e.kind for e in ev] == ["novo", "mensagem"]
    assert ev[1].text == "oi /dormir" and ev[1].direct_message is False
    ev = r.on_packet({**packet(9, "TEXT_MESSAGE_APP", text="só você"), "to": ME})
    assert ev[0].kind == "mensagem" and ev[0].direct_message is True


def test_mqtt_only_node_does_not_count_as_radio(tmp_path):
    r = make(tmp_path)
    r.on_packet(packet(5, viaMqtt=True))
    n = r.store.nodes[node_id(5)]
    assert n.mqtt and not n.direct and n.snr is None
    r.on_packet(packet(5))
    assert not n.mqtt and n.direct


# ------------------------------------------------------------------ a lista da placa
def test_import_takes_what_the_board_heard_alone(tmp_path):
    r = make(tmp_path)
    nodes = {
        "!09d3ecf0": {"num": ME, "user": {"longName": "eu"}, "lastHeard": NOW},
        "!00000001": {"num": 1, "user": {"longName": "Vizinho", "shortName": "VIZ"}, "snr": 4.0, "lastHeard": NOW - 3600, "hopsAway": 0},
        "!00000002": {"num": 2, "user": {"longName": "Longe"}, "snr": -11.5, "lastHeard": NOW - 7200, "hopsAway": 2,
                      "position": {"latitude": -23.6, "longitude": -46.7}},
        "!00000003": {"num": 3, "user": {"longName": "Nunca ouvido"}},
    }
    ev = r.import_nodes(nodes)
    assert sorted(e.node.name for e in ev) == ["Longe", "Vizinho"]
    assert r.store.nodes[node_id(1)].direct and r.store.nodes[node_id(2)].hops == 2
    assert (r.store.nodes[node_id(2)].lat, r.store.nodes[node_id(2)].lon) == (-23.6, -46.7)
    assert r.import_nodes(nodes) == []  # de novo: nada é novidade
    assert len(r.store.heard()) == 2  # e nada foi anotado duas vezes
    nodes["!00000001"]["lastHeard"] = NOW - 60
    r.import_nodes(nodes)
    assert len(r.store.heard()) == 3 and r.store.nodes[node_id(1)].last == NOW - 60


def test_store_survives_restart_and_a_broken_file(tmp_path):
    r = make(tmp_path)
    r.on_packet(packet(1, "NODEINFO_APP", user={"longName": "Vizinho"}))
    again = Store(tmp_path / "malha")
    assert again.nodes[node_id(1)].name == "Vizinho" and again.nodes[node_id(1)].radio
    again.nodes_path.write_text("{quebrado", encoding="utf-8")
    assert Store(tmp_path / "malha").nodes == {}
    again.nodes_path.write_text(json.dumps({"nodes": [{"id": "!00000001", "campo_velho": 1}]}), encoding="utf-8")
    assert Store(tmp_path / "malha").nodes["!00000001"].id == "!00000001"


# ------------------------------------------------------------------ o que o Bip fala
def test_how_far_words():
    assert how_far(Node("!1", radio=True, hops=0)) == "direto pelo rádio"
    assert how_far(Node("!1", radio=True, hops=1)) == "passando por 1 repetidora"
    assert how_far(Node("!1", radio=True, hops=3), 4.26) == "passando por 3 repetidoras, a uns 4,3 quilômetros"
    assert how_far(Node("!1", radio=True, hops=0), 0.34) == "direto pelo rádio, a uns 340 metros"
    assert how_far(Node("!1")) == "pela internet"


def test_announcer_speaks_once_and_groups_the_rest():
    clock, said = Clock(), []
    a = Announcer(said.append, gap_s=20, clock=clock)
    a.handle(Event("novo", Node("!1", name="Ana", radio=True, hops=0)))
    assert said == ["Ouvi um nó novo na malha: Ana, direto pelo rádio."]
    for i in range(3):
        a.handle(Event("novo", Node(f"!{i}", radio=True, hops=1)))
    assert len(said) == 1  # dentro do intervalo: espera
    clock.t += 21
    a.tick()
    assert said[-1] == "Ouvi mais 3 nós novos na malha."
    clock.t += 21
    a.tick()
    assert len(said) == 2  # nada pendente


def test_announcer_messages_hide_the_text_unless_asked():
    clock, said = Clock(), []
    a = Announcer(said.append, gap_s=0, clock=clock)
    a.handle(Event("mensagem", Node("!1", name="Ana"), "abra a porta", direct_message=True))
    assert said == ["Chegou uma mensagem de Ana só para mim."]
    b = Announcer(said.append, gap_s=0, read_messages=True, clock=clock)
    b.handle(Event("mensagem", Node("!2"), "bom dia"))
    assert said[-1] == "Chegou uma mensagem de um nó ainda sem nome na malha: bom dia"


def test_announcer_summary_and_a_bip_that_is_off():
    said = []
    a = Announcer(said.append, gap_s=0, clock=Clock())
    a.summary(0)
    assert said == []
    a.summary(4)
    assert said == ["A placa da malha ouviu 4 nós novos enquanto eu não estava olhando."]

    def broken(_text):
        raise OSError("bip desligado")

    Announcer(broken, gap_s=0, clock=Clock()).handle(Event("novo", Node("!1", radio=True)))  # não levanta


def test_bip_speaker_posts_one_falar_line():
    calls = []
    speak = bip_speaker("http://127.0.0.1:8765/", post=lambda url, **kw: calls.append((url, kw)))
    speak("Ouvi um nó novo:\n/dormir")
    url, kw = calls[0]
    assert url == "http://127.0.0.1:8765/api/chat"
    assert kw["json"] == {"text": "/falar Ouvi um nó novo: /dormir"}


# ------------------------------------------------------------------ relatório
def test_report_counts_direct_relayed_and_hours(tmp_path):
    clock = Clock()
    r = make(tmp_path, clock)
    r.my_pos = (-23.5505, -46.6333)
    r.on_packet(packet(1, "NODEINFO_APP", user={"longName": "Perto [bold]"}))
    r.on_packet(packet(2, hopStart=3, hopLimit=1, rxSnr=-9.0))
    r.on_packet(packet(2, "POSITION_APP", position={"latitude": -23.5874, "longitude": -46.6576}, hopStart=3, hopLimit=1, rxSnr=-9.0))
    r.on_packet(packet(3, viaMqtt=True))
    clock.t -= 30 * 3600
    r.on_packet(packet(4))  # ouvido há 30 h: fora da janela
    s = summarize(r.store, hours=24, now=NOW, my_pos=r.my_pos)
    assert (s["radio"], s["direct"], s["relayed"], s["mqtt"], s["known"]) == (2, 1, 1, 1, 4)
    assert s["best"].id == node_id(1) and s["far"][0].id == node_id(2)
    assert sum(s["by_hour"]) == 3  # os três pacotes de rádio da janela (o do MQTT não conta)
    text = report(r.store, hours=24, now=NOW, my_pos=r.my_pos)
    assert "nós ouvidos pelo rádio: [bold]2[/]" in text and "diretos: 1" in text and "por repetidora: 1" in text
    assert "Perto \\[bold]" in text  # nome vindo do rádio não vira marcação


def test_report_with_nobody(tmp_path):
    text = report(Store(tmp_path / "vazio"), now=NOW)
    assert "nenhum nó ouvido" in text and "janela" in text


# ------------------------------------------------------------------ a porta USB
def _port(device: str, vid: int | None, pid: int | None) -> SimpleNamespace:
    return SimpleNamespace(device=device, vid=vid, pid=pid)


def test_find_heltec_only_takes_a_single_cp210x():
    face = _port("/dev/cu.usbmodem1101", 0x303A, 0x1001)
    node = _port("/dev/cu.wchusbserial10", 0x1A86, 0x55D3)
    heltec = [_port("/dev/cu.usbserial-0001", 0x10C4, 0xEA60), _port("/dev/tty.usbserial-0001", 0x10C4, 0xEA60)]
    assert find_heltec([face, node, *heltec]) == "/dev/cu.usbserial-0001"
    with pytest.raises(RadarError, match="não achei"):
        find_heltec([face, node])
    with pytest.raises(RadarError, match="mais de uma"):
        find_heltec([*heltec, _port("/dev/cu.usbserial-0002", 0x10C4, 0xEA60)])


def test_parser_defaults_and_one_place_only():
    a = build_parser().parse_args([])
    assert (a.porta, a.rede, a.bluetooth, a.uma_vez, a.relatorio, a.mudo, a.ler_mensagens, a.horas) == ("", "", "", False, False, False, False, 24.0)
    with pytest.raises(SystemExit):
        build_parser().parse_args(["--rede", "1.2.3.4", "--bluetooth", "x"])
