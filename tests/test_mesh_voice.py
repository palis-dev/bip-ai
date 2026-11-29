"""A voz do Bip no alto-falante da placa (brain/mesh/voice.py): os pacotes, a assinatura, o ritmo e a ponte."""

from __future__ import annotations

import hashlib
import hmac
from types import SimpleNamespace

import numpy as np

from brain.mesh import voice as V
from brain.mesh.bridge import MeshBridge
from brain.mesh.prefs import MeshPrefs

SECRET = "0123456789abcdef0123456789abcdef"


def tone(seconds: float = 0.5, rate: int = 16000) -> tuple[np.ndarray, int]:
    t = np.arange(int(seconds * rate)) / rate
    return (np.sin(2 * np.pi * 440 * t) * 8000).astype(np.int16), rate


def make(**kw):
    sent: list[tuple[bytes, tuple]] = []
    now = [0.0]

    def sleep(s: float) -> None:
        now[0] += s

    v = V.BoardVoice(SECRET, kw.pop("synth", lambda text: tone()), send=lambda d, a: sent.append((d, a)), clock=lambda: now[0],
                     sleep=sleep, start=False, **kw)
    return v, sent, now


def test_key_is_not_the_ear_key():
    from brain.mesh.ear import ear_key

    assert V.voice_key(SECRET, 0x1A2B3C4D) != ear_key(SECRET, 0x1A2B3C4D)
    assert V.voice_key(SECRET, 1) != V.voice_key(SECRET, 2)


def test_prepare_resamples_normalizes_and_pads():
    audio, _ = tone(1.0, 22050)
    pcm = V.prepare(audio, 22050, 0.5)
    assert pcm.dtype == np.dtype("<i2")
    assert abs(len(pcm) - int((1.0 + V.LEAD_S + V.TAIL_S) * V.RATE)) <= 2
    assert not pcm[: int(V.LEAD_S * V.RATE)].any() and not pcm[-int(V.TAIL_S * V.RATE):].any()
    assert abs(int(np.max(np.abs(pcm))) - int(32767 * V.PEAK * 0.5)) < 400
    assert len(V.prepare(np.ones(V.RATE * 90, np.int16), V.RATE)) <= int((V.MAX_SECONDS + 1) * V.RATE)
    assert not V.prepare(audio, 22050, 0.0).any()


def test_packets_are_signed_ordered_and_small():
    pcm = V.prepare(*tone(0.2), 1.0)
    key = V.voice_key(SECRET, 7)
    pkts, end = V.packets(pcm, 7, 99, key)
    got = b""
    for i, p in enumerate(pkts):
        assert len(p) <= 1100  # cabe num pacote UDP sem fragmentar
        body, mac = p[:-V.MAC_BYTES], p[-V.MAC_BYTES:]
        assert mac == hmac.new(key, body, hashlib.sha256).digest()[: V.MAC_BYTES]
        magic, token, stream, seq, flags, khz = V.HEAD.unpack_from(body)
        assert (magic, token, stream, seq, khz) == (b"BIPV", 7, 99, i, 16)
        assert flags == (V.F_START if i == 0 else 0)
        got += body[V.HEAD.size:]
    assert got == pcm.tobytes()
    magic, token, stream, seq, flags, khz = V.HEAD.unpack_from(end)
    assert flags == V.F_END and seq == len(pkts) and len(end) == V.HEAD.size + V.MAC_BYTES


def test_speak_now_paces_like_the_speech_and_ends_three_times():
    v, sent, now = make(synth=lambda text: tone(2.0))
    assert v.speak_now("oi", "192.168.0.50", 7)
    assert all(a == ("192.168.0.50", V.PORT) for _, a in sent)
    ends = [d for d, _ in sent if V.HEAD.unpack_from(d)[4] & V.F_END]
    assert len(ends) == 3 and sent[-1][0] == ends[0]
    n = len(sent) - 3
    # o que saiu leva quase o tempo da fala (menos a folga inicial): a placa só guarda ~190 ms
    assert abs(now[0] - (n - 1 - V.BURST) * V.BLOCK / V.RATE - 0.06) < 0.1
    assert v.said == 1 and v.status()["last_s"] > 2.0
    first = V.HEAD.unpack_from(sent[0][0])[2]
    v.speak_now("de novo", "192.168.0.50", 7)
    assert V.HEAD.unpack_from(sent[-1][0])[2] > first  # o número da fala só cresce


def test_new_speech_interrupts_the_current_one():
    v, sent, now = make(synth=lambda text: tone(3.0))
    real_sleep = v.sleep

    def sleep(s: float) -> None:
        real_sleep(s)
        if now[0] > 0.5:
            v._wake.set()  # chegou outra fala

    v.sleep = sleep
    assert v.speak_now("longa", "10.0.0.2", 7) is False
    assert len(sent) < 40 and V.HEAD.unpack_from(sent[-1][0])[4] & V.F_END  # parou cedo, e avisou o fim


def test_say_needs_secret_synth_ip_and_token():
    v, _, _ = make()
    assert v.say("oi", "10.0.0.2", 7) and v._job == ("oi", "10.0.0.2", 7, 0.8)
    assert not v.say("", "10.0.0.2", 7) and not v.say("oi", "", 7) and not v.say("oi", "10.0.0.2", 0)
    assert not V.BoardVoice("", lambda t: tone(), start=False).say("oi", "10.0.0.2", 7)
    off = V.BoardVoice(SECRET, None, name="sem voz", start=False)
    assert not off.ready and not off.say("oi", "10.0.0.2", 7) and off.status()["last_error"] == "sem voz"
    bad = make(synth=lambda text: None)[0]
    assert bad.speak_now("oi", "10.0.0.2", 7) is False and "síntese" in bad.last_error


class _Link:
    def __init__(self, wifi_ip: str = "192.168.0.50") -> None:
        self.connected, self.wifi_ip, self.sent, self.asked = True, wifi_ip, [], 0
        self.store = SimpleNamespace(folder="/nonexistent")

    def oled(self, verb: str, arg: str = "") -> None:
        self.sent.append((verb, arg))

    def ask_wifi_ip(self) -> None:
        self.asked += 1

    def events(self) -> list:
        return []


class _Voice:
    ready = True

    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def say(self, text, ip, token, volume=0.8) -> bool:
        self.calls.append((text, ip, token, volume))
        return True

    def status(self) -> dict:
        return {"last_error": ""}


def bridge(link=None, prefs=None):
    b = MeshBridge.__new__(MeshBridge)
    b.sim = SimpleNamespace(agent=None)
    b.link = link or _Link()
    b.ear = SimpleNamespace(token=7)
    b.voice = _Voice()
    b._ear_token_sent = 7
    b.prefs_store = SimpleNamespace(get=lambda: prefs or MeshPrefs())
    b.stats = {}
    b._last_subtitle = ""
    b._board_vs = None
    return b


def test_reply_to_the_board_button_is_spoken_on_the_board():
    b = bridge()
    b.on_reply(SimpleNamespace(text="Tudo **certo** em casa 🙂"), SimpleNamespace(meta={"origin": "placa"}))
    assert b.voice.calls == [("Tudo certo em casa", "192.168.0.50", 7, 0.8)]
    assert b.link.sent[0][0] == "diz"


def test_mirrored_reply_is_spoken_and_the_switch_turns_it_off():
    b = bridge()
    b.on_reply(SimpleNamespace(text="Oi!"), SimpleNamespace(meta={}))
    assert b.link.sent == [("fala", "Oi!")] and len(b.voice.calls) == 1
    off = bridge(prefs=MeshPrefs(board_voice=False))
    off.on_reply(SimpleNamespace(text="Oi!"), SimpleNamespace(meta={"origin": "placa"}))
    assert off.voice.calls == [] and off.link.sent
    assert off.board_say("teste", force=True) == "" and len(off.voice.calls) == 1  # o teste do painel fala assim mesmo


def test_board_say_tells_why_it_cannot_speak():
    b = bridge(_Link(wifi_ip=""))
    assert "Wi‑Fi" in b.board_say("oi") and b.voice.calls == []
    b = bridge()
    b._ear_token_sent = None
    assert "chave" in b.board_say("oi")
    b = bridge()
    b.link.connected = False
    assert "conectada" in b.board_say("oi")
    b = bridge()
    b.voice = None
    assert "desligada" in b.board_say("oi")
    b = bridge(prefs=MeshPrefs(board_volume=30))
    assert b.board_say("oi") == "" and b.voice.calls[0][3] == 0.3


def test_prefs_validate_the_volume():
    import pytest

    assert MeshPrefs.from_dict({}).board_voice is True and MeshPrefs.from_dict({}).board_volume == 80
    assert MeshPrefs.from_dict({"board_voice": False, "board_volume": 35}).to_dict()["board_volume"] == 35
    for bad in (-1, 101, "alto", True):
        with pytest.raises(ValueError):
            MeshPrefs.from_dict({"board_volume": bad})


def test_board_diagnosis_says_what_went_wrong():
    v, _, _ = make()
    assert "não respondeu" in v.verdict(None)
    stat = lambda **k: V.STAT.pack(b"BIPS", 5, k.get("played", 0), k.get("no_token", 0), k.get("bad_mac", 0), 0, 0, k.get("i2s", 0),
                                   k.get("listening", 0))
    v.feed(stat(played=40, i2s=1))
    assert v.verdict(None) == "" and v.board["played"] == 40 and v.board["i2s"] == "ok"
    before = dict(v.board, at=0)
    v.feed(stat(played=40, i2s=1, bad_mac=9))
    assert "chave" in v.verdict(before)
    v.feed(stat(i2s=2))
    assert "I2S" in v.verdict(None)
    v.feed(stat(listening=1))
    assert "ouvindo" in v.verdict(None)
    v.feed(b"lixo")
    assert v.board["listening"] is True  # o que não é diagnóstico não muda nada


def test_pin_test_sends_a_signed_flagged_packet():
    v, sent, _ = make()
    assert v.pin_test("10.0.0.2", 7) and len(sent) == 3
    body, mac = sent[0][0][:-V.MAC_BYTES], sent[0][0][-V.MAC_BYTES:]
    assert mac == hmac.new(V.voice_key(SECRET, 7), body, hashlib.sha256).digest()[: V.MAC_BYTES]
    assert V.HEAD.unpack_from(body)[4] == V.F_PINS and len(body) == V.HEAD.size
    assert not v.pin_test("", 7) and not V.BoardVoice("", None, start=False).pin_test("10.0.0.2", 7)
    b = bridge()
    asked = []
    b.voice.pin_test = lambda ip, token, only=0: asked.append(only) or (ip, token) == ("192.168.0.50", 7)
    assert b.board_pin_test() == "" and b.board_pin_test(2) == "" and asked == [0, 2]
    sent.clear()
    assert v.pin_test("10.0.0.2", 7, only=3)  # um pino só (DIN): vai no campo dos kHz
    assert V.HEAD.unpack(sent[0][0][: V.HEAD.size])[5] == 3
    assert "Wi‑Fi" in bridge(_Link(wifi_ip="")).board_pin_test()
