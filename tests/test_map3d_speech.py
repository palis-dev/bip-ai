"""Casa 3D — a narração em pedaços: só os trechos com voz vão para a transcrição da OpenAI, um por pedido.

Quem filma a casa anda calado boa parte do tempo, e com silêncios longos o whisper-1 marca falas inteiras como "sem voz"
(no_speech_prob alto, com o texto perfeito) e inventa texto no silêncio. Aqui o áudio é feito de tons separados por
silêncio (o ffmpeg gera), às vezes com ruído de fundo, e a OpenAI é falsa: nada de rede.
"""

import json
import shutil
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from brain.map3d import transcribe as T
from brain.map3d.errors import Cancelled

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(not FFMPEG, reason="precisa do ffmpeg")


@pytest.fixture(autouse=True)
def quick_retry(monkeypatch):
    """A segunda chance de um trecho espera 2 s de verdade; aqui, quase nada."""
    monkeypatch.setattr(T, "RETRY_WAIT_S", 0.01)


def _tones(path: Path, spans: list[tuple[float, float]], total: float, *, quiet: tuple = (), amp: float = 1.0, noise: float = 0.0) -> Path:
    """Um áudio de `total` segundos com um tom de 440 Hz (−18 dBFS) em cada trecho de `spans` (e um tom 26 dB mais baixo, a
    −44 dBFS — fala baixinha —, em cada trecho de `quiet`) e silêncio digital no resto; com `noise`, um chiado branco desse
    volume por baixo de tudo."""
    loud = "+".join(f"between(t,{a},{b})" for a, b in spans) or "0"
    soft = "+".join(f"between(t,{a},{b})" for a, b in quiet) or "0"
    graph = f"[0]volume='{amp}*({loud})+{amp / 20}*({soft})':eval=frame[t]"
    inputs = ["-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=16000:duration={total}"]
    if noise:
        inputs += ["-f", "lavfi", "-i", f"anoisesrc=d={total}:c=white:r=16000:a={noise}:seed=7"]
        graph += ";[t][1]amix=inputs=2:normalize=0[o]"
    else:
        graph += ";[t]anull[o]"
    subprocess.run([FFMPEG, "-v", "error", "-y", *inputs, "-filter_complex", graph, "-map", "[o]", "-c:a", "aac", "-b:a", "48k", str(path)], check=True)
    return path


def _noise(path: Path, total: float) -> Path:
    """Chiado alto e contínuo (branco, com semente fixa: o mesmo em toda rodada) — passa de todos os limiares da escada."""
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"anoisesrc=d={total}:c=white:r=16000:a=0.5:seed=7", "-c:a", "aac", str(path)],
                   check=True)
    return path


def _seconds(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)], capture_output=True, text=True).stdout
    return float(json.loads(out)["format"]["duration"])


def _near(got: list[tuple[float, float]], want: list[tuple[float, float]], tol: float = 0.35) -> bool:
    return len(got) == len(want) and all(abs(a - c) <= tol and abs(b - d) <= tol for (a, b), (c, d) in zip(got, want))


def test_speech_spans_finds_each_phrase_with_its_time(tmp_path):
    audio = _tones(tmp_path / "a.m4a", [(1, 2.5), (5.5, 7.5), (11, 12.5)], 14)
    got = T.speech_spans(audio)
    # cada fala com a folga de 0,3 s dos dois lados (o corte não come a primeira sílaba)
    assert _near(got, [(0.7, 2.8), (5.2, 7.8), (10.7, 12.8)]), got


def test_short_pauses_do_not_cut_the_sentence(tmp_path):
    audio = _tones(tmp_path / "a.m4a", [(1, 2), (3, 4), (8, 9)], 10)  # 1 s de pausa no meio da frase, 4 s até a próxima
    got = T.speech_spans(audio)
    assert _near(got, [(0.7, 4.3), (7.7, 9.3)]), got


def test_silence_has_no_speech_and_noise_cannot_be_split(tmp_path):
    assert T.speech_spans(_tones(tmp_path / "s.m4a", [], 6)) == []
    assert T.speech_spans(_noise(tmp_path / "n.m4a", 8)) is None  # chiado alto em todos os limiares: o áudio vai inteiro, como antes
    # a fala baixinha debaixo de um chiado mais alto que ela: o limiar que passa do chiado já passa da voz — o áudio vai inteiro
    assert T.speech_spans(_tones(tmp_path / "q.m4a", [], 12, quiet=[(2, 5), (7, 10)], noise=0.1)) is None


def test_quiet_speech_between_loud_speech_is_not_silence(tmp_path):
    """A fala baixa (−44 dBFS) entre duas altas: a escada de limiares começa do mais sensível, então ela não vira silêncio. A
    escada antiga começava em −35 dB e perdia essas falas (21 das 484 nas misturas de casa de verdade)."""
    audio = _tones(tmp_path / "a.m4a", [(1, 2.5), (11, 12.5)], 14, quiet=[(5.5, 7.5)])
    assert _near(T.speech_spans(audio), [(0.7, 2.8), (5.2, 7.8), (10.7, 12.8)])
    assert len(T._detect(FFMPEG, audio, -35.0, None)[0]) == 2  # no limiar antigo ela sumia


def test_background_noise_with_pauses_climbs_the_ladder(tmp_path):
    """Chiado de fundo (TV, ventilador) acima dos primeiros limiares: neles a "voz" cobre tudo; a escada sobe até o limiar que
    passa do chiado, e ali as pausas aparecem."""
    audio = _tones(tmp_path / "a.m4a", [(1, 2.5), (5.5, 7.5), (11, 12.5)], 14, noise=0.03)
    assert T._noisy(*T._detect(FFMPEG, audio, T.NOISE_DB[0], None))  # no mais sensível, o chiado parece fala o tempo todo
    assert _near(T.speech_spans(audio), [(0.7, 2.8), (5.2, 7.8), (10.7, 12.8)])


class FakeOpenAI:
    """O cliente da OpenAI de mentira: cada pedido devolve "fala <n>" (n = o número do pedaço, pelo nome do arquivo) com o
    no_speech_prob alto e o texto confiante — o caso que o filtro antigo jogava fora. Guarda cada pedido (com a duração e o
    tamanho do áudio enviado) e como o cliente foi criado. `fail` = {arquivo: quantas vezes cai}; `reply(nome)` troca a
    resposta; `hang` segura cada pedido (conexão pendurada); `on_call(nome)` roda quando o pedido chega."""

    calls: list = []
    made: list = []
    fail: dict = {}
    reply = None
    hang: threading.Event | None = None
    on_call = None
    lock = threading.Lock()

    def __init__(self, **kw) -> None:
        FakeOpenAI.made.append(kw)
        self.audio = NS(transcriptions=NS(create=self._create))

    def _create(self, **kw):
        path = Path(kw["file"].name)
        with FakeOpenAI.lock:
            FakeOpenAI.calls.append({"name": path.name, "bytes": path.stat().st_size, "seconds": _seconds(path), **{k: v for k, v in kw.items() if k != "file"}})
            if FakeOpenAI.on_call is not None:
                FakeOpenAI.on_call(path.name)
            falls = FakeOpenAI.fail.get(path.name, 0)
            if falls:
                FakeOpenAI.fail[path.name] = falls - 1
        if FakeOpenAI.hang is not None:
            FakeOpenAI.hang.wait(10)
        if falls:
            raise RuntimeError("caiu a conexão")
        if FakeOpenAI.reply is not None:
            return FakeOpenAI.reply(path.name)
        label = path.name.split(".")[0].lstrip("0") or "0"
        return NS(segments=[NS(start=0.3, end=1.2, text=f" fala {label} ", no_speech_prob=0.95, avg_logprob=-0.2, compression_ratio=1.1)],
                  text=f"fala {label}", duration=1.5)


@pytest.fixture
def fake_openai(monkeypatch):
    import openai

    FakeOpenAI.calls, FakeOpenAI.made, FakeOpenAI.fail = [], [], {}
    FakeOpenAI.reply = FakeOpenAI.hang = FakeOpenAI.on_call = None
    monkeypatch.setattr(openai, "OpenAI", FakeOpenAI)
    monkeypatch.setattr(T, "local_available", lambda: False)  # sem o faster-whisper: o teste não depende do que está instalado
    yield FakeOpenAI
    if FakeOpenAI.hang is not None:
        FakeOpenAI.hang.set()  # nenhuma thread fica presa (a suíte conta threads)


def _settings(**kw):
    return NS(**{"openai_api_key": "sk-teste", "map3d_stt": "openai", "map3d_stt_model": "whisper-1", "stt_language": "pt", "cloud_base_url": None, **kw})


PHRASES = [(1, 2.5), (5.5, 7.5), (11, 12.5)]
PIECES = [(0.7, 2.8), (5.2, 7.8), (10.7, 12.8)]  # cada fala com a folga de 0,3 s


def test_openai_gets_only_the_speech_pieces(tmp_path, fake_openai):
    video = _tones(tmp_path / "video.m4a", PHRASES, 14)
    work = tmp_path / "casa"
    work.mkdir()
    done = []
    report = {"lixo": 1}
    segs, engine = T.transcribe(video, work, _settings(), progress=done.append, report=report)
    assert engine == "openai" and report == {"pieces": 3, "missing": 0, "complete": True, "engine": "openai"}
    assert len(fake_openai.calls) == 3  # um pedido por fala, nenhum só de silêncio
    assert all(c["response_format"] == "verbose_json" and c["language"] == "pt" and c["prompt"] == T.HOUSE_HINT for c in fake_openai.calls)
    # cada pedido leva SÓ o trecho dele (uns 2 s de 14), não o áudio inteiro — e com o prazo do tamanho dele
    whole = (work / "narracao.m4a").stat().st_size
    for call, (a, b) in zip(sorted(fake_openai.calls, key=lambda c: c["name"]), PIECES):
        assert abs(call["seconds"] - (b - a)) < 0.25 and call["bytes"] < 0.6 * whole, call  # (o silêncio quase não pesa no m4a)
        assert call["timeout"] == pytest.approx(T._piece_timeout(b - a), abs=1.0)
    assert [kw["max_retries"] for kw in fake_openai.made] == [0]  # o SDK não repete sozinho: quem repete é o código, depois da trava
    # as falas voltam todas (o no_speech_prob alto com texto confiante fica), na ordem, no relógio do vídeo
    assert [s.text for s in segs] == ["fala 0", "fala 1", "fala 2"]
    assert [round(s.t0, 1) for s in segs] == [1.0, 5.5, 11.0]
    assert all(s.t1 <= b + 1e-6 for s, (_a, b) in zip(segs, PIECES))
    assert done and done[-1] == pytest.approx(1.0)
    assert not list(work.glob("falas-*"))  # os pedaços não ficam no disco


def test_a_fake_end_past_the_piece_and_a_text_only_answer(tmp_path, fake_openai):
    """O fim de uma fala que passa do pedaço (o whisper às vezes devolve isso) é cortado no fim do pedaço; um servidor que
    devolve só o texto, sem os trechos, vira uma fala do pedaço inteiro."""
    video = _tones(tmp_path / "video.m4a", PHRASES, 14)
    fake_openai.reply = lambda _name: NS(segments=[NS(start=0.2, end=99.0, text="fala longa", no_speech_prob=0.1, avg_logprob=-0.2, compression_ratio=1.1)],
                                         text="fala longa", duration=2.0)
    segs, _engine = T.transcribe(video, tmp_path, _settings())
    spans = T.speech_spans(tmp_path / "narracao.m4a")
    assert [s.t1 for s in segs] == pytest.approx([b for _a, b in spans]) and all(s.t0 < s.t1 for s in segs)
    fake_openai.reply = lambda _name: NS(segments=None, text="  só o texto  ", duration=2.0)
    segs, _engine = T.transcribe(video, tmp_path, _settings())
    assert [(s.text, s.t0, s.t1) for s in segs] == [("só o texto", pytest.approx(a), pytest.approx(b)) for a, b in spans]


def test_max_pieces_joins_the_closest_phrases(tmp_path, fake_openai, monkeypatch):
    monkeypatch.setattr(T, "MAX_PIECES", 2)
    video = _tones(tmp_path / "video.m4a", [(1, 2), (4, 5), (7, 8), (12, 13)], 14)  # quatro falas; no máximo dois pedidos
    segs, engine = T.transcribe(video, tmp_path, _settings())
    assert engine == "openai" and len(fake_openai.calls) == 2 and len(segs) == 2
    # as três primeiras (pausas de 2 s) viram um pedido; a última (4 s depois) fica sozinha
    assert sorted(round(c["seconds"]) for c in fake_openai.calls) == [2, 8]


def test_whole_audio_when_the_pauses_cannot_be_found(tmp_path, fake_openai, monkeypatch):
    video = _tones(tmp_path / "video.m4a", [(1, 3)], 5)
    monkeypatch.setattr(T, "speech_spans", lambda *_a, **_k: None)
    report = {}
    segs, engine = T.transcribe(video, tmp_path, _settings(), duration=5.0, report=report)
    assert engine == "openai" and len(fake_openai.calls) == 1 and fake_openai.calls[0]["name"] == "narracao.m4a"
    assert fake_openai.calls[0]["timeout"] == T._whole_timeout(5.0) and fake_openai.calls[0]["prompt"] == T.HOUSE_HINT
    assert [s.text for s in segs] == ["fala narracao"] and segs[0].t0 == pytest.approx(0.3) and report["complete"] is True


def test_the_whole_audio_respects_the_api_limit(tmp_path, fake_openai, monkeypatch):
    monkeypatch.setattr(T, "speech_spans", lambda *_a, **_k: None)
    monkeypatch.setattr(T, "MAX_API_BYTES", 1000)  # o m4a de 5 s passa disso
    said = []
    assert T.transcribe(_tones(tmp_path / "video.m4a", [(1, 3)], 5), tmp_path, _settings(), log=said.append) == ([], "")
    assert fake_openai.calls == [] and any("limite da API" in s for s in said)


def test_silent_video_costs_nothing(tmp_path, fake_openai):
    report = {}
    segs, engine = T.transcribe(_tones(tmp_path / "video.m4a", [], 20), tmp_path, _settings(), report=report)
    assert segs == [] and fake_openai.calls == [] and engine == "openai" and report["complete"] is True


def test_a_failed_piece_gets_a_second_chance_and_the_rest_goes_on(tmp_path, fake_openai):
    video = _tones(tmp_path / "video.m4a", [(1, 2), (5, 6), (9, 10)], 11)
    fake_openai.fail = {"0001.m4a": 1}  # caiu uma vez: a segunda chance volta
    report = {}
    segs, engine = T.transcribe(video, tmp_path, _settings(map3d_stt="auto"), report=report)
    assert engine == "openai" and [s.text for s in segs] == ["fala 0", "fala 1", "fala 2"] and report["complete"] is True
    assert [c["name"] for c in fake_openai.calls].count("0001.m4a") == 2
    # cai sempre: a narração segue sem aquele trecho, e o relatório diz quantos faltaram
    fake_openai.calls.clear()
    fake_openai.fail = {"0001.m4a": 99}
    said = []
    segs, engine = T.transcribe(video, tmp_path, _settings(map3d_stt="auto"), log=said.append, report=report)
    assert engine == "openai" and [s.text for s in segs] == ["fala 0", "fala 2"]
    assert (report["pieces"], report["missing"], report["complete"]) == (3, 1, False)
    assert any(s.startswith("1 de 3 trechos da narração não voltaram") for s in said)
    # todos caem: aí sim o motor falhou — sem outro, a análise segue sem narração e diz por quê
    fake_openai.fail = {f"{k:04d}.m4a": 99 for k in range(3)}
    said.clear()
    assert T.transcribe(video, tmp_path, _settings(map3d_stt="auto"), log=said.append, report=report) == ([], "")
    assert report["complete"] is False and any("openai" in s and "nenhum dos 3 trechos" in s for s in said)
    assert not list(tmp_path.glob("falas-*"))


def test_the_privacy_lock_is_checked_before_every_piece(tmp_path, fake_openai, monkeypatch):
    """O dono passa o Bip para "só local" enquanto o primeiro trecho está no ar: nenhum trecho seguinte é recortado nem sai, e
    a transcrição passa para o motor local (aqui, de mentira), dizendo por quê."""
    monkeypatch.setattr(T, "PIECE_WORKERS", 1)
    video = _tones(tmp_path / "video.m4a", [(1, 2), (4, 5), (7, 8), (10, 11)], 12)
    allowed = {"v": True}
    fake_openai.on_call = lambda _name: allowed.update(v=False)
    monkeypatch.setattr(T, "local_available", lambda: True)
    monkeypatch.setattr(T, "_local", lambda *_a: [T.Segment(0.0, 1.0, "fala ouvida no notebook")])
    said = []
    segs, engine = T.transcribe(video, tmp_path, _settings(map3d_stt="auto"), log=said.append, cloud_ok=lambda: allowed["v"])
    assert engine == "local" and [s.text for s in segs] == ["fala ouvida no notebook"]
    assert len(fake_openai.calls) == 1  # só o que já estava no ar quando o perfil mudou
    assert any("só local" in s and "motor local" in s for s in said) and not list(tmp_path.glob("falas-*"))
    # sem motor local: a casa segue sem a narração
    monkeypatch.setattr(T, "local_available", lambda: False)
    fake_openai.calls.clear()
    allowed["v"] = True
    said.clear()
    assert T.transcribe(video, tmp_path, _settings(map3d_stt="auto"), log=said.append, cloud_ok=lambda: allowed["v"]) == ([], "")
    assert len(fake_openai.calls) == 1 and any("segue sem a narração" in s for s in said)
    # uma trava que quebra conta como fechada: nada sai
    fake_openai.calls.clear()
    assert T.transcribe(video, tmp_path, _settings(map3d_stt="auto"), cloud_ok=lambda: 1 / 0) == ([], "") and fake_openai.calls == []


def test_local_only_profile_never_sends_audio(tmp_path, fake_openai):
    said = []
    segs, engine = T.transcribe(_tones(tmp_path / "video.m4a", [(1, 2)], 3), tmp_path, _settings(map3d_stt="auto"), log=said.append, cloud_ok=False)
    assert (segs, engine) == ([], "") and fake_openai.calls == []
    assert any("só local" in s for s in said)
    engines, why = T.stt_plan(_settings(map3d_stt="auto"), cloud_ok=False)
    assert engines == [] and "só local" in why


def test_cancel_stops_before_any_piece_is_sent(tmp_path, fake_openai):
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(Cancelled):
        T.transcribe(_tones(tmp_path / "video.m4a", [(1, 2), (4, 5)], 6), tmp_path, _settings(), cancel=cancel)
    assert fake_openai.calls == []
    assert not list(tmp_path.glob("falas-*"))


def test_cancel_does_not_wait_for_a_request_on_the_air(tmp_path, fake_openai, monkeypatch):
    """Um pedido pendurado (a conexão não responde): o Cancelar volta na hora, sem esperar o prazo dele — os pedaços e o áudio
    inteiro. Os pedidos no ar são abandonados; os que nem começaram, não saem."""
    video = _tones(tmp_path / "video.m4a", PHRASES, 14)
    fake_openai.hang = threading.Event()
    for whole in (False, True):
        if whole:
            monkeypatch.setattr(T, "speech_spans", lambda *_a, **_k: None)
        cancel = threading.Event()
        threading.Timer(0.6, cancel.set).start()
        t0 = time.monotonic()
        with pytest.raises(Cancelled):
            T.transcribe(video, tmp_path, _settings(), cancel=cancel)
        assert time.monotonic() - t0 < 4.0, whole  # o pedido pendurado ficaria até 10 s
        assert not list(tmp_path.glob("falas-*"))
    fake_openai.hang.set()


def test_a_late_answer_after_cancel_does_not_move_the_progress(tmp_path, fake_openai):
    """Os pedidos que estavam no ar quando o dono cancelou voltam depois: o andamento não é mais deles (a resposta atrasada mexia
    no andamento do trabalho seguinte e trocava a mensagem do cancelado por "ouvindo a narração…")."""
    video = _tones(tmp_path / "video.m4a", PHRASES, 14)
    fake_openai.hang = threading.Event()
    ticks: list[float] = []
    cancel = threading.Event()
    threading.Timer(0.6, cancel.set).start()
    with pytest.raises(Cancelled):
        T.transcribe(video, tmp_path, _settings(), cancel=cancel, progress=ticks.append)
    assert fake_openai.calls and ticks == []
    fake_openai.hang.set()  # as respostas atrasadas chegam agora
    for th in threading.enumerate():
        if th.name.startswith("casa3d-fala"):
            th.join(5)
    assert ticks == []


@pytest.mark.parametrize("status, code", [(401, "invalid_api_key"), (404, "model_not_found"), (429, "insufficient_quota")])
def test_an_error_that_would_repeat_on_every_piece_stops_the_engine_at_once(tmp_path, fake_openai, status, code):
    """A chave recusada, o modelo que não existe, o crédito acabado: o erro se repetiria em todo trecho — o motor para no
    primeiro, sem segunda chance e sem mandar os outros (cada trecho ia duas vezes, com a espera, até todos falharem). Um
    erro de servidor (500) continua tendo a segunda chance."""
    class Refused(RuntimeError):
        def __init__(self) -> None:
            super().__init__(f"Error code: {status} - {code}")
            self.status_code, self.code = status, code

    def refuse(_name):
        raise Refused()

    fake_openai.reply = refuse
    video = _tones(tmp_path / "video.m4a", [(1 + 3 * k, 2 + 3 * k) for k in range(8)], 26)
    said: list[str] = []
    report: dict = {}
    assert T.transcribe(video, tmp_path, _settings(map3d_stt="auto"), log=said.append, report=report) == ([], "")
    assert 1 <= len(fake_openai.calls) <= T.PIECE_WORKERS and len({c["name"] for c in fake_openai.calls}) == len(fake_openai.calls)
    assert report["complete"] is False and any(str(status) in s and "openai" in s for s in said)
    assert not list(tmp_path.glob("falas-*"))
    assert not T._fatal(type("ServerError", (RuntimeError,), {"status_code": 500})("500"))


def test_whisper_inventions_in_noise_are_dropped():
    """O que o whisper "ouve" num pedaço só de ruído (as despedidas e os créditos de legenda com que foi treinado) e o eco da
    dica do pedido saem; fala de verdade com as mesmas palavras dentro fica."""
    seg = NS(no_speech_prob=0.1, avg_logprob=-0.2, compression_ratio=1.2)
    for text in ("Obrigado.", "Obrigada!", "Tchau, tchau.", "Legendas pela comunidade Amara.org", "Se inscreva no canal!", "Inscreva-se",
                 "Até a próxima.", "[Música]", "(risos)", "Aplausos", "garagem, sala de estar, sala de jantar, cozinha, corredor"):
        assert not T._keep(seg, text), text
    for text in ("Obrigado por ver a casa, agora a cozinha", "aqui é a sala de estar", "música alta na sala, desculpa"):
        assert T._keep(seg, text), text
    assert T._segments(NS(segments=None, text=" Obrigado. ", duration=1.0), 0.0, 1.0) == []  # também na resposta só com texto


def test_keep_drops_only_what_whisper_itself_would_drop():
    seg = lambda **k: NS(**{"no_speech_prob": 0.0, "avg_logprob": -0.2, "compression_ratio": 1.2, **k})  # noqa: E731
    assert T._keep(seg(no_speech_prob=0.94, avg_logprob=-0.27), "Entrando, a sala")  # fala depois de silêncio longo
    assert not T._keep(seg(no_speech_prob=0.9, avg_logprob=-1.3), "Obrigado.")  # silêncio de verdade (alucinação)
    assert not T._keep(seg(), ".")
    assert not T._keep(seg(compression_ratio=3.0), "a a a a a a a a")


def _video_with_sound(path: Path, seconds: float = 4.0, **metadata) -> Path:
    """Um vídeo cinza com um tom de 440 Hz (e os metadados pedidos, como o celular grava)."""
    tags = [arg for k, v in metadata.items() for arg in ("-metadata", f"{k}={v}")]
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=gray:size=64x48:rate=10:duration={seconds}", "-f", "lavfi", "-i",
                    f"sine=frequency=440:sample_rate=44100:duration={seconds}", *tags, "-c:v", "mpeg4", "-c:a", "aac", "-shortest", str(path)], check=True)
    return path


def _tags(path: Path) -> str:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags:stream_tags", "-of", "json", str(path)], capture_output=True, text=True)
    return out.stdout


def test_the_audio_sent_carries_none_of_the_video_metadata(tmp_path):
    """O celular grava a localização (GPS) nos metadados do vídeo: o áudio tirado dele e cada pedaço que vai à OpenAI saem
    sem nada disso."""
    from brain.map3d.video import extract_audio

    video = _video_with_sound(tmp_path / "celular.mov", location="-23.5505-046.6333/", title="Casa da Rua das Flores")
    if "-23.5505" not in _tags(video):
        pytest.skip("este ffmpeg não grava a localização no vídeo")
    audio = extract_audio(video, tmp_path / "narracao.m4a")
    piece = T._cut(audio, 0.5, 2.5, tmp_path / "0000.m4a", None)
    for f in (audio, piece):
        raw = f.read_bytes()
        assert "location" not in _tags(f) and "Rua das Flores" not in _tags(f), f.name
        assert b"-23.5505" not in raw and b"Rua das Flores" not in raw, f.name


def test_local_engine_gets_the_audio_already_decoded(tmp_path, monkeypatch):
    """O faster-whisper recebe o áudio decodificado (float32, mono, 16 kHz): pelo caminho do arquivo ele abria o vídeo com o
    PyAV 19 e quebrava sempre (`metadata_errors`). Nenhum modelo é baixado: o WhisperModel é de mentira e confere o que recebe."""
    import numpy as np

    faster_whisper = pytest.importorskip("faster_whisper")
    got: dict = {}

    class FakeWhisper:
        def __init__(self, name, **kw) -> None:
            got["model"] = name

        def transcribe(self, audio, **kw):
            got["audio"], got["kw"] = audio, kw
            said = [NS(start=0.5, end=2.0, text=" aqui é a sala ", no_speech_prob=0.1, avg_logprob=-0.2, compression_ratio=1.1),
                    NS(start=3.0, end=3.6, text="Obrigado.", no_speech_prob=0.1, avg_logprob=-0.3, compression_ratio=1.0)]
            return iter(said), NS(language="pt")

    monkeypatch.setattr(faster_whisper, "WhisperModel", FakeWhisper)
    video = _video_with_sound(tmp_path / "passeio.mp4", 4.0)
    report: dict = {}
    segs, engine = T.transcribe(video, tmp_path, _settings(map3d_stt="local", stt_model="small", map3d_stt_local_model=None), duration=4.0, report=report)
    audio = got["audio"]
    assert engine == "local" and isinstance(audio, np.ndarray) and audio.dtype == np.float32 and audio.ndim == 1
    assert abs(audio.size / T.SAMPLE_RATE - 4.0) < 0.15 and 0.05 < float(np.abs(audio).max()) <= 1.0
    assert got["model"] == "small" and got["kw"]["initial_prompt"] == T.HOUSE_HINT and got["kw"]["language"] == "pt"
    assert [s.text for s in segs] == ["aqui é a sala"] and report["complete"] is True  # o "Obrigado." inventado saiu
    assert not (tmp_path / "narracao.m4a").exists()  # o motor local não precisa do m4a
    # sem o ffmpeg, o PyAV direto (sem o `metadata_errors` que o PyAV 19 recusa) dá o mesmo áudio
    pytest.importorskip("av")
    monkeypatch.setattr(T, "ffmpeg_path", lambda: None)
    via_av = T.decode_audio(video)
    assert via_av.dtype == np.float32 and abs(via_av.size - audio.size) < 0.1 * T.SAMPLE_RATE
    assert abs(float(np.abs(via_av).max()) - float(np.abs(audio).max())) < 0.05
