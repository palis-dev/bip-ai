"""O ouvido da placa (`brain/mesh/ear.py` e `MeshBridge.hear`): sem rede, pacotes montados aqui."""

from __future__ import annotations

import queue
import struct
import threading
from types import SimpleNamespace

import numpy as np

from brain.mesh.ear import F_END, F_NO_SPEECH, F_START, HEAD, MeshEar, OpenAISTT


class Clock:
    def __init__(self, t: float = 1000.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def pkt(token: int, seq: int, flags: int = 0, samples: list[int] | None = None) -> bytes:
    body = struct.pack(f"<{len(samples or [])}h", *(samples or []))
    return HEAD.pack(b"BIPA", token, seq, flags, 16) + body


def ear(clock=None):
    got = []
    e = MeshEar(lambda a, sr, spoke: got.append((a, sr, spoke)), clock=clock or Clock(), start=False)
    return e, got


ADDR = ("192.168.0.50", 12345)


def test_assembles_in_order_and_delivers_float_audio():
    e, got = ear()
    e.feed(pkt(e.token, 0, F_START, [1000] * 512), ADDR)
    for i in range(2, 12):
        e.feed(pkt(e.token, i, 0, [-1000] * 512), ADDR)
    e.feed(pkt(e.token, 1, 0, [0] * 512), ADDR)  # chegou fora de ordem
    assert got == []
    for _ in range(3):  # o fim vai três vezes (é UDP)
        e.feed(pkt(e.token, 12, F_END), ADDR)
    assert len(got) == 1
    audio, sr, spoke = got[0]
    assert sr == 16000 and spoke and audio.dtype == np.float32 and audio.size == 12 * 512
    assert audio[0] > 0 and audio[600] == 0 and audio[-1] < 0


def test_wrong_token_is_ignored():
    e, got = ear()
    e.feed(pkt(e.token ^ 1, 0, F_START, [5] * 512), ADDR)
    e.feed(pkt(e.token ^ 1, 1, F_END), ADDR)
    e.feed(b"lixo", ADDR)
    assert got == [] and e.rejected == 2


def test_no_speech_and_wifi_drop():
    clock = Clock()
    e, got = ear(clock)
    e.feed(pkt(e.token, 0, F_START, [3] * 512), ADDR)
    e.feed(pkt(e.token, 1, F_END | F_NO_SPEECH), ADDR)
    assert got[-1][2] is False
    e.feed(pkt(e.token, 0, F_START, [900] * 512 * 1), ADDR)
    for i in range(1, 20):
        e.feed(pkt(e.token, i, 0, [900] * 512), ADDR)
    clock.t += 5  # a placa sumiu do Wi‑Fi no meio da fala
    e.tick()
    assert len(got) == 2 and got[-1][2] is True and got[-1][0].size == 20 * 512


def test_target_is_signed_like_the_firmware_checks():
    import hashlib
    import hmac

    e = MeshEar(lambda *a: None, secret="00112233445566778899aabbccddeeff", start=False)
    ip, port, token, sig = e.target().split()
    assert port == "8768" and int(token, 16) == e.token and ip.count(".") == 3
    # o firmware: HMAC-SHA256 de "<ip> <porta> <token>" com o segredo (texto hex) como chave, 16 primeiros hex
    want = hmac.new(b"00112233445566778899aabbccddeeff", f"{ip} {port} {token}".encode(), hashlib.sha256).hexdigest()[:16]
    assert sig == want
    unsigned = MeshEar(lambda *a: None, start=False).target().split()[-1]
    assert unsigned == "0" * 16  # sem segredo: a placa recusa


def test_secret_is_read_where_the_firmware_build_wrote_it(tmp_path, monkeypatch):
    from brain.mesh.ear import load_secret

    built = tmp_path / "projeto" / "segredo"
    built.parent.mkdir()
    built.write_text("aabbccdd\n")
    folder = tmp_path / "robo" / "malha"  # a pasta da malha do Bip (ao lado da memória) não tem o segredo
    folder.mkdir(parents=True)
    monkeypatch.setenv("BIP_MESH_SECRET_FILE", str(built))
    assert load_secret(folder) == "aabbccdd"
    built.unlink()
    (folder / "segredo").write_text("1234\n")
    assert load_secret(folder) == "1234"  # só por último a pasta da malha
    monkeypatch.setenv("BIP_MESH_SECRET_FILE", str(tmp_path / "nenhum"))
    (folder / "segredo").unlink()
    assert load_secret(folder) == ""


def test_default_secret_is_the_one_aplicar_writes(monkeypatch):
    import importlib.util
    from pathlib import Path

    from brain.mesh import ear as ear_mod

    monkeypatch.delenv("BIP_MESH_SECRET_FILE", raising=False)
    spec = importlib.util.spec_from_file_location("aplicar", Path(ear_mod.__file__).resolve().parents[2] / "firmware" / "bip_mesh" / "aplicar.py")
    aplicar = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(aplicar)
    want = aplicar.SECRET_FILE.read_text().strip() if aplicar.SECRET_FILE.exists() else ""
    assert ear_mod.load_secret("/nao/existe") == want


def test_openai_stt_sends_a_wav():
    sent = {}

    class Tr:
        def create(self, *, model, file, language):
            sent.update(model=model, language=language, head=file.read(4))
            return SimpleNamespace(text=" oi Bip ")

    client = SimpleNamespace(audio=SimpleNamespace(transcriptions=Tr()))
    stt = OpenAISTT(SimpleNamespace(realtime_transcribe_model="gpt-4o-mini-transcribe", stt_language="pt-BR"), client=client)
    assert stt.transcribe(np.zeros(1600, dtype=np.float32), 16000) == "oi Bip"
    assert sent == {"model": "gpt-4o-mini-transcribe", "language": "pt", "head": b"RIFF"}


# ------------------------------------------------------------------ a ponte decide quem transcreve
def bridge(tmp_path, *, cloud=True, key="sk-x", local=None):
    from brain.mesh.bridge import MeshBridge
    from brain.mesh.prefs import PrefsStore
    from brain.sim.voice import NullSTT

    sent = []
    link = SimpleNamespace(oled=lambda verb, arg="": sent.append((verb, arg)), connected=True)
    sim = SimpleNamespace(agent=SimpleNamespace(profile=SimpleNamespace(allows_cloud=cloud), s=SimpleNamespace(openai_api_key=key),
                                                lock=threading.RLock()),
                          stt=local or NullSTT(), jobs=queue.Queue(), out=queue.Queue(), _publish=lambda *a, **k: None)
    br = MeshBridge(sim, link, PrefsStore(tmp_path))
    return br, sim, sent


def test_hear_uses_the_notebook_whisper_first(tmp_path):
    local = SimpleNamespace(transcribe=lambda a, sr: "x")
    br, sim, sent = bridge(tmp_path, local=local)
    br.hear(np.zeros(16000, dtype=np.float32), 16000, True)
    kind, (audio, sr, stt, origin) = sim.jobs.get_nowait()
    assert kind == "audio" and sr == 16000 and stt is local and origin == "placa"


def test_hear_goes_to_the_cloud_only_if_the_profile_allows(tmp_path):
    br, sim, sent = bridge(tmp_path, cloud=False)
    br.hear(np.zeros(16000, dtype=np.float32), 16000, True)
    assert sim.jobs.empty() and sent and sent[0][0] == "diz" and "só local" in sent[0][1]
    br2, sim2, _ = bridge(tmp_path / "b", cloud=True)
    br2.hear(np.zeros(16000, dtype=np.float32), 16000, True)
    assert isinstance(sim2.jobs.get_nowait()[1][2], OpenAISTT)


def test_hear_ignores_silence(tmp_path):
    br, sim, sent = bridge(tmp_path)
    br.hear(np.zeros(800, dtype=np.float32), 16000, False)
    assert sim.jobs.empty() and sent == []


def test_ear_target_goes_to_the_board(tmp_path):
    br, sim, sent = bridge(tmp_path)
    br.ear = SimpleNamespace(target=lambda: "192.168.0.10 8768 0000abcd", status=lambda: {})
    br.link.events = lambda: []
    sim.state = SimpleNamespace(expression="neutro", emotion="neutro", mode="idle", subtitle="")
    sim.gas = SimpleNamespace(leaking={}, active=False)
    sim.touch = SimpleNamespace(active=False)
    sim.s = SimpleNamespace(robot_name="Bip")
    br.prefs_store.update({"mirror_face": False})
    br.tick()
    assert ("ouvido", "192.168.0.10 8768 0000abcd") in sent


def test_home_server_whisper_is_used(tmp_path):
    local = SimpleNamespace(transcribe=lambda a, sr: "x")
    br, sim, sent = bridge(tmp_path, cloud=False)
    sim.speech_server = SimpleNamespace(stt=lambda: local)
    br.hear(np.zeros(16000, dtype=np.float32), 16000, True)
    assert sim.jobs.get_nowait()[1][2] is local


def test_realtime_voice_gets_the_board_speech_as_text(tmp_path):
    local = SimpleNamespace(transcribe=lambda a, sr: "que horas são?")
    br, sim, sent = bridge(tmp_path, local=local)
    sim.realtime = object()
    br.hear(np.zeros(16000, dtype=np.float32), 16000, True)
    assert sim.jobs.get_nowait() == ("heard", ("que horas são?", "placa"))


def test_realtime_board_speech_that_says_nothing_tells_the_board(tmp_path):
    local = SimpleNamespace(transcribe=lambda a, sr: "")
    br, sim, sent = bridge(tmp_path, local=local)
    sim.realtime = object()
    br.hear(np.zeros(16000, dtype=np.float32), 16000, True)
    assert sim.jobs.empty() and sent[-1][0] == "diz" and "Não entendi" in sent[-1][1]

    def boom(a, sr):
        raise ConnectionError("sem rede")

    br2, sim2, sent2 = bridge(tmp_path / "b", local=SimpleNamespace(transcribe=boom))
    sim2.realtime = object()
    br2.hear(np.zeros(16000, dtype=np.float32), 16000, True)
    assert sim2.jobs.empty() and "transcrever" in sent2[-1][1]


# ------------------------------------------------------------------ a resposta volta para a placa
def test_reply_to_a_board_question_takes_the_board_screen(tmp_path):
    br, sim, sent = bridge(tmp_path)
    reply = SimpleNamespace(text="Ah, oi Leo, **tô bem** 😄 — e você?")
    br.on_reply(reply, SimpleNamespace(meta={"origin": "placa"}))
    assert sent == [("diz", "Ah, oi Leo, tô bem - e você?")] and br.stats["board_replies"] == 1
    # mesmo com o espelho desligado: foi a pessoa que perguntou pela placa
    br.prefs_store.update({"mirror_face": False})
    br.on_reply(reply, SimpleNamespace(meta={"origin": "placa"}))
    assert sent[-1][0] == "diz"


def test_long_board_reply_goes_in_up_to_three_parts(tmp_path):
    from brain.mesh.bridge import BOARD_REPLY_BYTES

    br, sim, sent = bridge(tmp_path)
    words = [f"palavra{i}" for i in range(45)]  # ~450 bytes: três pedaços, sem nada cortado
    br.on_reply(SimpleNamespace(text=" ".join(words)), SimpleNamespace(meta={"origin": "placa"}))
    assert [v for v, _ in sent] == ["diz", "diz2", "diz3"]
    assert all(len(t.encode()) <= BOARD_REPLY_BYTES for _, t in sent)
    assert " ".join(t for _, t in sent).split() == words and "(1/" not in sent[0][1]
    sent.clear()
    br.on_reply(SimpleNamespace(text="muito " * 200), SimpleNamespace(meta={"origin": "placa"}))  # passou de 3: "…"
    assert [v for v, _ in sent] == ["diz", "diz2", "diz3"] and sent[-1][1].endswith("…") and "muit…" not in sent[-1][1]

def test_other_replies_go_to_the_caption_only_when_mirroring(tmp_path):
    br, sim, sent = bridge(tmp_path)
    br.on_reply(SimpleNamespace(text="Oi!"), SimpleNamespace(meta={}))
    assert sent == [("fala", "Oi!")]
    br.prefs_store.update({"mirror_face": False})
    br.on_reply(SimpleNamespace(text="De novo"), None)
    assert sent == [("fala", "Oi!")]


def test_mirror_does_not_resend_the_reply_caption(tmp_path):
    br, sim, sent = bridge(tmp_path)
    sim.s = SimpleNamespace(robot_name="Bip")
    sim.state = SimpleNamespace(expression="feliz", emotion="feliz", mode="idle", subtitle="")
    sim._voice_now = lambda: ("speaking", 0.0)  # no modo casa: o aparelho fala, o sim.state fica "idle"
    br.on_reply(SimpleNamespace(text="Tudo certo por aqui."), SimpleNamespace(meta={}))
    sim.state.subtitle = "Tudo certo por aqui."
    br._mirror()
    assert [v for v, _ in sent].count("fala") == 1
    assert ("modo", "falando") in sent  # o modo vem de quem está falando de verdade


def test_mirror_never_sends_an_old_caption_while_a_device_speaks(tmp_path):
    br, sim, sent = bridge(tmp_path)
    sim.s = SimpleNamespace(robot_name="Bip")
    # um aviso antigo ficou na legenda (dito com NullTTS, sem nenhum aparelho aberto); agora um celular fala outra coisa
    sim.state = SimpleNamespace(expression="neutro", emotion="neutro", mode="idle", subtitle="Alguém encostou na porta!")
    sim._voice_now = lambda: ("speaking", 0.0)
    br._mirror()
    assert not [t for v, t in sent if v == "fala"] and ("modo", "falando") in sent


def test_board_turn_speaks_as_a_device_with_the_small_screen_note(tmp_path):
    from brain.mesh.bridge import BOARD_NOTE, _NoLinker

    br, sim, sent = bridge(tmp_path)
    agent = sim.agent
    calls = []
    leo = SimpleNamespace(id=2, name="Leo")

    def set_voice_speaker(entity, score=None, *, via="voz", unknown=False, guess=None):
        calls.append((entity, score, via, unknown))
        agent.voice_speaker = SimpleNamespace(entity=entity, score=score, via=via, unknown=unknown, guess=guess)

    agent.set_voice_speaker = set_voice_speaker
    agent.voice_speaker = SimpleNamespace(entity=leo, score=0.72, via="voz", unknown=False, guess=None)  # a voz reconheceu
    kw = br.board_turn("placa")
    assert isinstance(kw["linker"], _NoLinker) and br.board_turn("notebook") == {}
    kw["prepare"]()
    assert calls == [(leo, 0.72, "aparelho:placa", False)] and agent.channel_note == BOARD_NOTE
    br.on_reply(SimpleNamespace(text="Oi Leo!"), SimpleNamespace(meta={"origin": "placa"}))
    assert agent.channel_note is None and agent.voice_speaker is None  # o turno acabou: a nota da telinha sai


def test_board_turn_does_not_clear_a_newer_speaker(tmp_path):
    br, sim, sent = bridge(tmp_path)
    agent = sim.agent
    agent.set_voice_speaker = lambda entity, score=None, **k: setattr(agent, "voice_speaker", SimpleNamespace(entity=entity, **k))
    agent.voice_speaker = None
    br.board_turn("placa")["prepare"]()
    other = SimpleNamespace(entity=None, via="aparelho:sala")
    agent.voice_speaker, agent.channel_note = other, "nota do celular"
    br.on_reply(SimpleNamespace(text="Oi!"), SimpleNamespace(meta={"origin": "placa"}))
    assert agent.voice_speaker is other and agent.channel_note == "nota do celular"


def test_board_text_keeps_portuguese_and_drops_what_the_font_lacks():
    from brain.mesh.link import board_text

    assert board_text("Ação, coração… “oi” — é ‘já’ 😄") == 'Ação, coração... "oi" - é \'já\' '
    assert all(ord(c) <= 0xFF for c in board_text("→ ✓ 漢字 ok"))
    assert board_text("alto\u2011falante") == "alto-falante"


def test_unheard_board_speech_says_so(tmp_path):
    br, sim, sent = bridge(tmp_path)
    br.on_unheard("placa", "")
    br.on_unheard("placa", "TimeoutError: ")
    br.on_unheard("notebook", "")
    assert [t for _, t in sent] == [sent[0][1], sent[1][1]] and "Não entendi" in sent[0][1] and "transcrever" in sent[1][1]



def test_ellipsis_never_cuts_the_last_word():
    from brain.mesh.bridge import split_parts

    text = ("A porta da frente está fechada desde as oito da manhã e o portão também " * 12).strip()
    for shift in range(40):
        parts = split_parts("x" * shift + " " + text, 190, 3, numbered=True)
        last = parts[-1]
        assert last.endswith("…") and len(last.encode()) <= 190
        word = last[:-1].split(" ")[-1]
        assert word in text.split(" ") or word.startswith("x"), (shift, word)


def test_long_words_are_hyphenated_for_the_board(tmp_path):
    from brain.mesh.bridge import break_long_words

    url = "https://exemplo.com.br/" + "caminho-ação/" * 20
    out = break_long_words(f"Veja em {url} até logo.")
    assert all(len(w.encode()) <= 60 for w in out.split(" "))
    assert out.replace("- ", "").replace("-", "") == f"Veja em {url} até logo.".replace("-", "")
    br, sim, sent = bridge(tmp_path)
    br.on_reply(SimpleNamespace(text=f"Veja em {url} até logo."), SimpleNamespace(meta={"origin": "placa"}))
    joined = " ".join(t for _, t in sent)
    assert "até logo." in joined and all(len(w.encode()) <= 190 for w in joined.split(" "))
    assert "caminho-ação/caminho-ação/" in joined  # só o que não cabe num pedaço é partido



def test_on_wifi_the_ear_only_takes_voice_from_the_board_ip():
    e, got = ear()
    e.allowed_ip = "192.168.68.72"
    e.feed(pkt(e.token, 0, F_START, [900] * 512), ("192.168.68.50", 1))  # outro aparelho com o token certo
    e.feed(pkt(e.token, 1, F_END), ("192.168.68.50", 1))
    assert got == [] and e.rejected == 2
    e.feed(pkt(e.token, 0, F_START, [900] * 512 * 1), ("192.168.68.72", 5))
    for i in range(1, 12):
        e.feed(pkt(e.token, i, 0, [900] * 512), ("192.168.68.72", 5))
    e.feed(pkt(e.token, 12, F_END), ("192.168.68.72", 5))
    assert len(got) == 1


def test_bridge_pins_the_ear_to_the_board_ip_only_on_wifi(tmp_path):
    br, sim, sent = bridge(tmp_path)
    br.ear = SimpleNamespace(target=lambda: "x", status=lambda: {}, allowed_ip="")
    br.link.events = lambda: []
    br.link.board_ip = "192.168.68.72"
    sim.state = SimpleNamespace(expression="neutro", emotion="neutro", mode="idle", subtitle="")
    sim.gas = SimpleNamespace(leaking={}, active=False)
    sim.touch = SimpleNamespace(active=False)
    sim.s = SimpleNamespace(robot_name="Bip")
    br.tick()
    assert br.ear.allowed_ip == "192.168.68.72"
    br.link.board_ip = ""  # de volta ao cabo
    br.tick()
    assert br.ear.allowed_ip == ""



# ------------------------------------------------------------------ a voz assinada (com o segredo do firmware)
SECRET = "00112233445566778899aabbccddeeff"


def signed_ear(clock=None):
    got = []
    e = MeshEar(lambda a, sr, spoke: got.append((a, sr, spoke)), secret=SECRET, clock=clock or Clock(), start=False)
    return e, got


def spkt(e, seq, flags=0, samples=None, token=None):
    from brain.mesh.ear import ear_key, seal

    tok = e.token if token is None else token
    return seal(ear_key(SECRET, tok), pkt(tok, seq, flags, samples))


def test_signed_voice_is_accepted_and_the_token_changes_after_it():
    e, got = signed_ear()
    first = e.token
    e.feed(spkt(e, 0, F_START, [800] * 512), ADDR)
    for i in range(1, 12):
        e.feed(spkt(e, i, 0, [800] * 512), ADDR)
    end = spkt(e, 12, F_END)
    e.feed(end, ADDR)
    assert len(got) == 1 and got[0][2] is True
    assert e.token != first and first.to_bytes(4, "little").hex() not in e.target()  # um token novo para a próxima fala
    e.feed(end, ADDR)  # as cópias do fim chegam com o token velho: em silêncio
    e.feed(end, ADDR)
    assert e.rejected == 0 and len(got) == 1


def test_unsigned_or_forged_voice_is_refused():
    from brain.mesh.ear import ear_key, seal

    e, got = signed_ear()
    e.feed(pkt(e.token, 0, F_START, [800] * 512), ADDR)  # sem assinatura
    e.feed(seal(ear_key("outro", e.token), pkt(e.token, 1, F_END)), ADDR)  # assinada com outra chave
    good = spkt(e, 2, F_START, [800] * 512)
    e.feed(good[:-1] + bytes([good[-1] ^ 1]), ADDR)  # um bit trocado
    assert got == [] and e.rejected == 3


def test_a_recorded_utterance_cannot_be_replayed():
    e, got = signed_ear()
    packets = [spkt(e, 0, F_START, [800] * 512)] + [spkt(e, i, 0, [800] * 512) for i in range(1, 12)] + [spkt(e, 12, F_END)]
    for p_ in packets:
        e.feed(p_, ADDR)
    assert len(got) == 1
    for p_ in packets:  # alguém da rede gravou e manda de novo
        e.feed(p_, ADDR)
    assert len(got) == 1


def test_the_bridge_sends_the_new_token_right_after_an_utterance(tmp_path):
    br, sim, sent = bridge(tmp_path)
    br._ear_sent = 1e12
    br.hear(np.zeros(800, dtype=np.float32), 16000, False)
    assert br._ear_sent < 0


def test_owner_messages_over_wifi_do_not_count(tmp_path):
    br, sim, sent = bridge(tmp_path)
    br.prefs_store.update({"owners": [{"id": "!a1b2c3d4", "name": "Leo"}], "require_pki": True})
    ev = {"dm": True, "from": "!a1b2c3d4", "pki": True, "pubkey": "chave"}
    assert br.owner_of({**ev, "via": "usb"}) is not None
    assert br.owner_of({**ev, "via": "wifi"}) is None



def test_the_token_expires_without_speech_and_the_old_one_serves_one_new_utterance():
    clock = Clock()
    e, got = signed_ear(clock)
    old = e.token
    clock.t += 61
    e.tick()
    assert e.token == old  # a placa ainda não recebeu este: não troca (ela ficaria com um que não vale)
    e.delivered(old)
    e.tick()
    assert e.token != old  # trocou sozinho, sem ninguém falar
    e.delivered(e.token)  # a ponte mandou o novo: a janela do de antes conta daqui
    # a placa ainda não recebeu o novo e alguém segura o botão: o de antes vale para UMA fala, nos primeiros segundos
    e.feed(spkt(e, 0, F_START, [800] * 512, token=old), ADDR)
    for i in range(1, 12):
        e.feed(spkt(e, i, 0, [800] * 512, token=old), ADDR)
    e.feed(spkt(e, 12, F_END, token=old), ADDR)
    assert len(got) == 1
    e.feed(spkt(e, 0, F_START, [800] * 512, token=old), ADDR)  # uma segunda com ele: não
    e.feed(spkt(e, 1, F_END, token=old), ADDR)
    assert len(got) == 1


def test_an_old_token_held_back_by_someone_does_not_work_later():
    clock = Clock()
    e, got = signed_ear(clock)
    old = e.token
    e.delivered(old)
    recorded = [spkt(e, 0, F_START, [800] * 512)] + [spkt(e, i, 0, [800] * 512) for i in range(1, 12)] + [spkt(e, 12, F_END)]
    clock.t += 61
    e.tick()  # o token troca
    e.delivered(e.token)
    clock.t += 15  # e a janela de antes passou
    for p_ in recorded:  # a gravação que alguém segurou, injetada depois
        e.feed(p_, ADDR)
    assert got == [] and old != e.token


def test_the_bridge_sends_the_ear_token_whenever_it_changes(tmp_path):
    br, sim, sent = bridge(tmp_path)
    tok = {"v": 1}
    br.ear = SimpleNamespace(target=lambda: f"192.168.0.10 8768 {tok['v']:08x} sig", status=lambda: {}, token=1, allowed_ip="")
    br.link.events = lambda: []
    sim.state = SimpleNamespace(expression="neutro", emotion="neutro", mode="idle", subtitle="")
    sim.gas = SimpleNamespace(leaking={}, active=False)
    sim.touch = SimpleNamespace(active=False)
    sim.s = SimpleNamespace(robot_name="Bip")
    br.prefs_store.update({"mirror_face": False})
    br.tick()
    br.tick()
    assert [v for v, _ in sent].count("ouvido") == 1
    br.ear.token = tok["v"] = 2
    br.tick()
    assert [v for v, _ in sent].count("ouvido") == 2



def test_with_the_old_token_a_lost_first_packet_does_not_lose_the_utterance():
    clock = Clock()
    e, got = signed_ear(clock)
    old = e.token
    e.delivered(old)
    clock.t += 61
    e.tick()
    e.delivered(e.token)
    for i in range(1, 12):  # o pacote 0 (com START) se perdeu no Wi‑Fi
        e.feed(spkt(e, i, 0, [800] * 512, token=old), ADDR)
    e.feed(spkt(e, 12, F_END, token=old), ADDR)
    assert len(got) == 1


def test_voice_with_a_token_that_passed_is_counted():
    clock = Clock()
    e, got = signed_ear(clock)
    old = e.token
    e.delivered(old)
    clock.t += 61
    e.tick()
    e.delivered(e.token)
    clock.t += 20
    e.feed(spkt(e, 0, F_START, [800] * 512, token=old), ADDR)
    assert got == [] and e.rejected == 1 and "token" in e.last_error


def test_without_the_link_the_token_the_board_has_stays_valid():
    clock = Clock()
    e, got = signed_ear(clock)
    e.delivered(e.token)
    clock.t += 61
    e.tick()  # troca (a placa tinha o atual)
    held = e.token  # este a ponte não conseguiu mandar (ligação caída)
    clock.t += 300
    e.tick()
    assert e.token == held  # não troca de novo enquanto a placa não receber este



def test_the_bridge_holds_the_token_while_the_link_is_down(tmp_path):
    br, sim, sent = bridge(tmp_path)
    calls = []
    br.ear = SimpleNamespace(target=lambda: "x", status=lambda: {}, token=1, allowed_ip="", undelivered=lambda: calls.append(1))
    br.link.events = lambda: []
    br.link.connected = False
    sim.state = SimpleNamespace(expression="neutro", emotion="neutro", mode="idle", subtitle="")
    sim.gas = SimpleNamespace(leaking={}, active=False)
    sim.touch = SimpleNamespace(active=False)
    sim.s = SimpleNamespace(robot_name="Bip")
    br.tick()
    assert calls == [1]


def test_after_the_link_drops_the_token_does_not_change():
    clock = Clock()
    e, got = signed_ear(clock)
    e.delivered(e.token)
    held = e.token
    e.undelivered()  # a ligação caiu
    clock.t += 300
    e.tick()
    assert e.token == held
