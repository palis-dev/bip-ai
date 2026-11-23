"""Radar de pessoas pelo Wi‑Fi: o balanço do rssi de cada placa vira movimento, e o cruzamento das placas vira cômodo."""

import json
import random

import pytest

from brain.boards.link import BoardsLink, sign
from brain.boards.radar import CALIB, MIN_WINDOW, RECENT_S, SILENT_S, WifiRadar, swing
from brain.boards.registry import BoardRegistry

KEY = "000102030405060708090a0b0c0d0e0f"
A, B, C = "5ce522750714", "5ce522750715", "5ce522750716"
WARM = CALIB + MIN_WINDOW + 5  # leituras paradas até o enlace ficar pronto


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def rig(tmp_path):
    clock = Clock()
    reg = BoardRegistry(tmp_path / "placas.json", clock=clock)
    reg.upsert(A, key=KEY, role="vazia", chip="esp32s3", fw="bip-node/1.0", name="Placa da cozinha", place="cozinha")
    reg.upsert(B, key=KEY, role="vazia", chip="esp32s3", fw="bip-node/1.0", name="Placa do quarto", place="quarto")
    return reg, WifiRadar(reg, router_place="sala", clock=clock), clock


def run(radar, clock, seconds, **levels):
    """`seconds` leituras de 1 s. Cada placa: um número (parado, ±1 dB de vez em quando) ou "anda" (gente passando)."""
    rnd = random.Random(7)
    for i in range(seconds):
        clock.t += 1.0
        for bid, level in levels.items():
            if level == "anda":
                rssi = -60 + rnd.choice((-7, -4, 0, 3, 6))
            else:
                rssi = level - (1 if i % 5 == 0 else 0)
            radar.feed(bid, rssi)


def zone(snap, key):
    return next(z for z in snap["zones"] if z["key"] == key)


def test_swing_ignores_a_lone_spike_but_not_a_real_wobble():
    assert swing([-61] * 7 + [-48]) == 0.0
    assert swing([-61, -61]) == 0.0
    assert swing([-61, -55, -66, -58, -64, -52, -61, -67]) > 3.0


def test_a_quiet_house_calibrates_and_stays_free(rig):
    reg, radar, clock = rig
    run(radar, clock, 10, **{A: -60, B: -70})
    snap = radar.snapshot()
    assert [ln["state"] for ln in snap["links"]] == ["calibrando", "calibrando"] and snap["ready"] == 0
    assert "aprendendo" in radar.describe()
    run(radar, clock, WARM, **{A: -60, B: -70})
    snap = radar.snapshot()
    assert [ln["state"] for ln in snap["links"]] == ["livre", "livre"]
    assert snap["ready"] == 2 and snap["crossed"] is True and snap["moving"] == 0 and snap["events"] == []
    assert "não tem ninguém se mexendo" in radar.describe()


def test_one_link_moving_points_to_that_boards_room(rig):
    reg, radar, clock = rig
    run(radar, clock, WARM, **{A: -60, B: -70})
    run(radar, clock, 12, **{A: "anda", B: -70})
    snap = radar.snapshot()
    assert zone(snap, "cozinha")["state"] == "movimento" and zone(snap, "quarto")["state"] == "livre" and zone(snap, "sala")["state"] == "livre"
    assert snap["moving"] == 1 and snap["zones"][0]["key"] == "cozinha"
    link = next(ln for ln in snap["links"] if ln["id"] == A)
    assert link["state"] == "movimento" and link["where"] == "placa" and link["activity"] > 0.3
    assert [(e["zone"], e["kind"]) for e in snap["events"]] == [("cozinha", "movimento")]
    assert "cozinha" in radar.describe()


def test_every_link_moving_together_points_to_the_router(rig):
    reg, radar, clock = rig
    run(radar, clock, WARM, **{A: -60, B: -70})
    run(radar, clock, 12, **{A: "anda", B: "anda"})
    snap = radar.snapshot()
    assert zone(snap, "sala")["state"] == "movimento" and zone(snap, "sala")["router"] is True
    assert zone(snap, "cozinha")["state"] != "movimento" and zone(snap, "quarto")["state"] != "movimento"
    assert snap["moving"] == 1 and {ln["where"] for ln in snap["links"]} == {"roteador"}
    assert [(e["zone"], e["kind"]) for e in snap["events"]] == [("sala", "movimento")]


def test_links_that_start_and_stop_seconds_apart_still_point_only_to_the_router(rig):
    reg, radar, clock = rig
    run(radar, clock, WARM, **{A: -60, B: -70})
    run(radar, clock, 2, **{A: "anda", B: -70})  # a cozinha passa do limiar primeiro…
    run(radar, clock, 12, **{A: "anda", B: "anda"})  # …e o quarto logo depois: é o roteador
    run(radar, clock, 3, **{A: "anda", B: -70})  # o quarto para antes
    run(radar, clock, 25, **{A: -60, B: -70})
    snap = radar.snapshot()
    assert {e["zone"] for e in snap["events"]} == {"sala"} and zone(snap, "cozinha")["state"] == "livre" and zone(snap, "sala")["state"] == "recente"
    run(radar, clock, 12, **{A: "anda", B: -70})  # depois de parar, a cozinha sozinha volta a ser a cozinha
    assert zone(radar.snapshot(), "cozinha")["state"] == "movimento"


def test_two_boards_in_the_same_room_do_not_blame_the_router(rig):
    reg, radar, clock = rig
    reg.update(B, place="cozinha")
    run(radar, clock, WARM, **{A: -60, B: -70})
    run(radar, clock, 12, **{A: "anda", B: "anda"})
    snap = radar.snapshot()
    assert snap["crossed"] is False and zone(snap, "cozinha")["state"] == "movimento" and zone(snap, "sala")["state"] == "livre"


def test_two_rooms_at_once_out_of_three_are_two_places(rig):
    reg, radar, clock = rig
    reg.upsert(C, key=KEY, role="vazia", chip="esp32s3", fw="bip-node/1.0", name="Placa do escritório", place="escritório")
    reg.upsert("5ce522750717", key=KEY, role="vazia", chip="esp32s3", fw="bip-node/1.0", name="Placa da varanda", place="varanda")
    quiet = {A: -60, B: -70, C: -55, "5ce522750717": -65}
    run(radar, clock, WARM, **quiet)
    run(radar, clock, 12, **{**quiet, A: "anda", B: "anda"})
    snap = radar.snapshot()
    assert snap["moving"] == 2 and zone(snap, "cozinha")["state"] == "movimento" and zone(snap, "quarto")["state"] == "movimento"
    assert zone(snap, "sala")["state"] == "livre" and "pelo menos 2 pessoas" in radar.describe()


def test_motion_stops_then_becomes_recent_then_free(rig):
    reg, radar, clock = rig
    run(radar, clock, WARM, **{A: -60, B: -70})
    run(radar, clock, 12, **{A: "anda", B: -70})
    run(radar, clock, 20, **{A: -60, B: -70})
    snap = radar.snapshot()
    assert zone(snap, "cozinha")["state"] == "recente" and snap["moving"] == 0
    assert [e["kind"] for e in snap["events"]] == ["parou", "movimento"] and snap["events"][0]["dur_s"] > 5
    assert "Há pouco: cozinha" in radar.describe()
    run(radar, clock, int(RECENT_S) + 5, **{A: -60, B: -70})
    assert zone(radar.snapshot(), "cozinha")["state"] == "livre"


def test_a_board_that_goes_silent_stops_holding_its_room(rig):
    reg, radar, clock = rig
    run(radar, clock, WARM, **{A: -60, B: -70})
    run(radar, clock, 12, **{A: "anda", B: -70})
    clock.t += SILENT_S + 1
    snap = radar.snapshot()
    assert next(ln for ln in snap["links"] if ln["id"] == A)["state"] == "sem sinal" and snap["moving"] == 0 and snap["online"] == 0
    assert "sem sinal" in radar.describe()


def test_one_board_alone_says_it_cannot_cross(rig):
    reg, radar, clock = rig
    reg.forget(B)
    radar.drop(B)
    run(radar, clock, WARM, **{A: -60})
    run(radar, clock, 12, **{A: "anda"})
    snap = radar.snapshot()
    assert snap["crossed"] is False and zone(snap, "cozinha")["state"] == "movimento" and "uma placa só" in radar.describe()


def test_nonsense_readings_and_unknown_boards_are_ignored(rig):
    reg, radar, clock = rig
    for bad in (None, True, 0, 5, -500, "-60", -60.5):
        radar.feed(A, bad)
    radar.feed("ffffffffffff", -60)  # fora do cadastro: não aparece
    snap = radar.snapshot()
    assert all(ln["rssi"] is None and ln["state"] == "sem sinal" for ln in snap["links"]) and len(snap["links"]) == 2
    assert WifiRadar(BoardRegistry(reg.path.parent / "vazio.json")).describe().startswith("O radar de Wi‑Fi precisa")


def test_signed_heartbeats_feed_the_radar_and_forgetting_drops_the_link(rig):
    reg, radar, clock = rig
    link = BoardsLink(reg, clock=clock, start=False)
    link.radar = radar

    def beat(seq, rssi, key=KEY):
        body = json.dumps({"fw": "bip-node/1.0", "id": A, "funcao": "vazia", "up": seq, "b": 1, "seq": seq, "rssi": rssi}, separators=(",", ":")).encode()[:-1]
        return body + b',"sig":"' + sign(body, key).encode() + b'"}'

    link.feed(beat(1, -61), "192.168.68.57")
    link.feed(beat(1, -40), "192.168.68.57")  # repetição: não conta
    link.feed(beat(2, -40, key="ff" * 16), "192.168.68.57")  # assinatura errada: não conta
    link.feed(beat(2, -62), "192.168.68.57")
    assert next(ln for ln in radar.snapshot()["links"] if ln["id"] == A)["spark"] == [-61, -62]
    link.drop(A)
    assert next(ln for ln in radar.snapshot()["links"] if ln["id"] == A)["spark"] == []
