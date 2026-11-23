import asyncio
import queue
from types import SimpleNamespace

import numpy as np
import pytest

from brain.core.agent import Agent
from brain.llm.client import FakeChatClient
from brain.router.classifier import Router
from brain.sim.identity import IdentityLinker, parse_introduction
from brain.sim.perception import Perception
from brain.sim.voiceid import SpectralSpeakerEngine, VoiceIdentifier, VoiceMatch, build_speaker_engine, speech_seconds

SR = 16000


def synth_voice(f0: float, formants, dur: float = 2.5, seed: int = 0) -> np.ndarray:
    """Voz sintética: harmônicos de f0 moldados por formantes + envelope de sílabas."""
    rng = np.random.RandomState(seed)
    t = np.arange(int(SR * dur)) / SR
    env = 0.5 * (1 + np.sin(2 * np.pi * 3.5 * t + rng.rand() * 6)) ** 1.5
    sig = np.zeros_like(t)
    for k in range(1, 40):
        fk = f0 * k
        if fk > 7000:
            break
        f = fk * (1 + 0.002 * np.sin(2 * np.pi * 0.7 * t))
        w = sum(np.exp(-((fk - F) / B) ** 2) for F, B in formants)
        sig += w * np.sin(2 * np.pi * np.cumsum(f) / SR + rng.rand() * 6)
    sig = env * sig / np.max(np.abs(sig)) * 0.3 + 0.003 * rng.randn(t.size)
    return sig.astype(np.float32)


LEO = lambda seed: synth_voice(120, [(500, 120), (1500, 150), (2500, 200)], seed=seed)  # noqa: E731
LARI = lambda seed: synth_voice(220, [(700, 130), (2100, 170), (3000, 220)], seed=seed)  # noqa: E731
ANA = lambda seed: synth_voice(160, [(600, 120), (1800, 160), (2700, 210)], seed=seed)  # noqa: E731


class StubEngine:
    recognizes = False

    def detect(self, frame):
        return []


def _agent(settings, store, embedder):
    router = Router(settings)
    router.load()
    agent = Agent(settings, store, embedder, FakeChatClient(), None, router, session_id="voz")
    agent.voiceid = VoiceIdentifier(agent, SpectralSpeakerEngine(), settings)
    return agent


def test_engine_and_store_matching(settings, store, embedder):
    agent = _agent(settings, store, embedder)
    eng = agent.voiceid.engine
    assert speech_seconds(LEO(1), SR) > 1.5 and speech_seconds(np.zeros(SR, dtype=np.float32), SR) == 0.0
    assert eng.embed(np.zeros(SR // 4, dtype=np.float32), SR) is None  # curto demais
    e1, e2, e3 = eng.embed(LEO(1), SR), eng.embed(LEO(7), SR), eng.embed(LARI(3), SR)
    assert e1.shape == (eng.dim,) and abs(np.linalg.norm(e1) - 1.0) < 1e-4
    assert float(e1 @ e2) > 0.95 > float(e1 @ e3)
    # reamostragem 48 kHz dá quase o mesmo vetor
    x48 = np.interp(np.arange(0, 2.5, 1 / 48000), np.arange(0, 2.5, 1 / SR), LEO(1)).astype(np.float32)
    assert float(eng.embed(x48, 48000) @ e1) > 0.9
    lari = agent.kb.person("Larissa", relation_to_owner="noiva", gender="F")
    store.add_voice(agent.owner.id, e1, engine=eng.name)
    store.add_voice(lari.id, e3, engine=eng.name, source="camera")
    ranked = store.match_voice(e2, engine=eng.name)
    assert ranked[0][0] == agent.owner.id and ranked[0][1] > 0.95 and ranked[1][0] == lari.id
    assert store.count_voices() == 2 and store.voice_sources(lari.id) == {"camera": 1}
    # fusão de pessoas leva as vozes junto
    ph = agent.kb.resolve_person({"relacao": "sogra", "de": "Leo"})
    store.add_voice(ph.id, eng.embed(ANA(5), SR), engine=eng.name)
    ana = agent.kb.resolve_person({"nome": "Ana", "relacao": "mãe", "de": "Larissa"})
    assert store.count_voices(ana.id) == 1 and store.find_entity("Sogra de Leo") is None
    assert store.delete_voices(ana.id) == 1


def test_identify_enroll_unknown_and_association(settings, store, embedder):
    agent = _agent(settings, store, embedder)
    vid: VoiceIdentifier = agent.voiceid
    lari = agent.kb.person("Larissa", relation_to_owner="noiva", gender="F")
    # ninguém cadastrado: nada muda
    m = vid.observe_turn(LEO(1), SR, [], 0)
    assert m.decision == "sem_amostras" and agent.speaker.id == agent.owner.id and not m.changed_speaker
    # Leo sozinho na câmera fala: a voz é associada a ele sem apresentação
    agent.set_presence([agent.owner])
    m = vid.observe_turn(LEO(1), SR, [agent.owner], 0)
    assert m.enrolled_for == "Leo" and store.voice_sources(agent.owner.id) == {"camera": 1} and agent.speaker_info["via"] == "câmera"
    # com dois conhecidos na câmera não associa (não dá para saber quem falou)
    agent.set_presence([agent.owner, lari])
    m = vid.observe_turn(LARI(3), SR, [agent.owner, lari], 0)
    assert m.enrolled_for is None and store.count_voices(lari.id) == 0
    # apresentação por voz: cadastra a Larissa
    assert vid.enroll(lari, LARI(3), SR) == 1
    assert vid.enroll(lari, LARI(3), SR) == 1  # mesma amostra não duplica
    # fora da câmera, a voz decide quem fala (mesmo com o Leo na frente)
    agent.set_presence([agent.owner])
    m = vid.observe_turn(LARI(9), SR, [agent.owner], 0)
    assert m.decision == "conhecido" and m.name == "Larissa" and m.changed_speaker
    assert agent.speaker.id == lari.id and agent.speaker_info["via"] == "voz" and agent.speaker_info["score"] > 0.9
    assert [(p.label, p.via) for p in agent.presence] == [("Leo (dono)", "câmera"), ("Larissa (noiva)", "voz")]
    assert "reconhecido pela voz" in agent._now_block() and "Larissa" in agent._now_block()
    # a câmera atualiza e a Larissa (pela voz) continua presente
    agent.set_presence([agent.owner])
    assert [p.via for p in agent.presence] == ["câmera", "voz"]
    # voz desconhecida, ninguém reconhecido na câmera: o robô sabe que não conhece quem fala
    agent.set_presence([None])
    m = vid.observe_turn(ANA(5), SR, [], 1)
    assert m.decision == "desconhecido" and agent.speaker_is_unknown and agent.speaker_info["unknown"]
    assert [p.via for p in agent.presence] == ["câmera"]  # a Larissa (voz) saiu; só o rosto desconhecido
    agent.respond("oi, tudo bem?")
    sys = agent.local.calls[-1]["messages"][0]["content"]
    assert "NÃO é de ninguém que você conhece" in sys and "pergunte o nome" in sys
    assert store.recent_episodes("voz", 2)[0].speaker_id is None  # a fala não é atribuída ao dono
    # reforço: reconhecimento muito confiante vira amostra nova (amostras quase idênticas não duplicam), até o limite
    settings.voice_id_max_samples = 2
    base = vid.engine.embed(LARI(3), SR)
    rng = np.random.RandomState(0)
    for i in range(3):
        noisy = base + 0.08 * rng.randn(base.size).astype(np.float32)
        vid.enroll(lari, embedding=noisy / np.linalg.norm(noisy), source="reforco")
    assert store.count_voices(lari.id) == 2
    m = vid.observe_turn(LARI(13), SR, [], 0)
    assert m.decision == "conhecido" and store.count_voices(lari.id) == 2
    assert vid.identify(np.zeros(SR // 2, dtype=np.float32), SR).decision == "curto"
    assert m.to_dict()["decision"] == "conhecido" and m.describe().startswith("voz de Larissa")
    assert "voz desconhecida" in VoiceMatch("desconhecido", name="Leo", score=0.4).describe()


def test_introduction_enrolls_voice_and_resolves_relation_of(settings, store, embedder):
    agent = _agent(settings, store, embedder)
    linker = IdentityLinker(agent, Perception(StubEngine()), settings)
    lari = agent.kb.person("Larissa", relation_to_owner="noiva", gender="F")
    agent.voiceid.enroll(lari, LARI(3), SR)
    # voz desconhecida fala e se apresenta como mãe da Larissa
    agent.voiceid.observe_turn(ANA(5), SR, [], 0)
    assert agent.speaker_is_unknown
    linker.set_last_audio(ANA(5), SR)
    intro = parse_introduction("oi, sou a Ana, mãe da Larissa", settings)
    assert intro.relation_of == "Larissa" and intro.about_self
    ent, msg = linker.handle_text("oi, sou a Ana, mãe da Larissa")
    assert ent.name == "Ana" and "Voz guardada" in msg and store.count_voices(ent.id) == 1
    assert agent.kb.label_for(agent.owner, ent) == "sogra" and agent.kb.label_for(lari, ent) == "mãe"
    assert not agent.speaker_is_unknown and agent.speaker.id == ent.id
    # da próxima vez a Ana é reconhecida só pela voz
    m = agent.voiceid.observe_turn(ANA(15), SR, [], 0)
    assert m.decision == "conhecido" and m.name == "Ana"
    # apresentar outra pessoa não grava a voz de quem fala nela
    linker.set_last_audio(LEO(1), SR)
    ent2, _ = linker.handle_text("essa é a Júlia, minha filha")
    assert store.count_voices(ent2.id) == 0


def test_build_engine_fallbacks(settings, tmp_path):
    settings.voice_id_backend = "off"
    assert build_speaker_engine(settings) == (None, "reconhecimento de voz desligado")
    settings.voice_id_backend = "spectral"
    eng, msg = build_speaker_engine(settings)
    assert isinstance(eng, SpectralSpeakerEngine) and "espectral" in msg
    settings.voice_id_backend = "auto"
    settings.voice_id_model = tmp_path / "nao-existe.onnx"
    eng, msg = build_speaker_engine(settings)
    assert isinstance(eng, SpectralSpeakerEngine) and ("ausente" in msg or "instalado" in msg)
    settings.voice_id_threshold = 0.8
    assert build_speaker_engine(settings)[0].threshold == 0.8


def test_realtime_turn_identifies_speaker(settings, store, embedder):
    cv2 = pytest.importorskip("cv2")  # noqa: F841
    from brain.sim.face_window import FaceState
    from brain.sim.realtime import SR as RT_SR
    from brain.sim.realtime import RealtimeVoice

    agent = _agent(settings, store, embedder)
    perception = Perception(StubEngine())
    perception.update_frame(np.zeros((480, 640, 3), dtype=np.uint8))
    v = RealtimeVoice(agent, perception, settings, FaceState(), queue.Queue(), queue.Queue(), command_handler=lambda line: True)
    lari = agent.kb.person("Larissa", relation_to_owner="noiva", gender="F")
    agent.voiceid.enroll(lari, LARI(3), SR)
    sent: list[tuple[str, dict]] = []

    async def rec(name, **kw):
        sent.append((name, kw))

    conn = SimpleNamespace(session=SimpleNamespace(update=lambda **kw: rec("session.update", **kw)))
    x = np.interp(np.arange(0, 2.5, 1 / RT_SR), np.arange(0, 2.5, 1 / SR), LARI(9)).astype(np.float32)

    async def flow():
        v._arm()
        v._prosody.feed(x)
        await v.handle_event(conn, SimpleNamespace(type="input_audio_buffer.speech_stopped"))
        await v.handle_event(conn, SimpleNamespace(type="conversation.item.input_audio_transcription.completed", transcript="minha mãe adora jardinagem"))

    asyncio.run(flow())
    assert agent.speaker.id == lari.id and v.state.caption.startswith("Larissa:")
    assert v.linker.last_audio is not None
    upd = [kw for n, kw in sent if n == "session.update"]
    assert upd and "reconhecido pela voz" in upd[-1]["session"]["instructions"]
    assert store.recent_episodes("voz", 1)[0].speaker_id == lari.id  # a fala foi atribuída à Larissa, não ao dono


# ----------------------------------------------------------------------------- quem fala sem presumir o dono
class TaggedEngine:
    """Motor falso: a 'voz' de cada fala é o vetor que o teste escolher (limiar do motor de verdade, o sherpa)."""

    name, dim, threshold = "fake:voz", 256, 0.55

    def __init__(self):
        self.voice: np.ndarray | None = None

    def embed(self, audio, sr):
        return None if self.voice is None else self.voice.copy()


def _unit(seed: int) -> np.ndarray:
    v = np.random.RandomState(seed).randn(256).astype(np.float32)
    return v / np.linalg.norm(v)


def _like(base: np.ndarray, cos: float, seed: int) -> np.ndarray:
    """Uma voz com exatamente `cos` de semelhança com `base`."""
    r = _unit(1000 + seed)
    r = r - float(r @ base) * base
    r /= np.linalg.norm(r)
    return (cos * base + np.sqrt(1 - cos * cos) * r).astype(np.float32)


def _speech(seconds: float) -> np.ndarray:
    """`seconds` de fala (ruído) entre dois silêncios."""
    rng = np.random.RandomState(7)
    quiet = np.zeros(SR // 2, dtype=np.float32)
    return np.concatenate([quiet, 0.2 * rng.randn(int(SR * seconds)).astype(np.float32), quiet])


def _tagged(settings, store, embedder, anchors: int = 3):
    router = Router(settings)
    router.load()
    agent = Agent(settings, store, embedder, FakeChatClient(), None, router, session_id="voz")
    eng = TaggedEngine()
    agent.voiceid = VoiceIdentifier(agent, eng, settings)
    leo_voice = _unit(1)
    for i in range(anchors):  # a voz que o Leo apresentou
        store.add_voice(agent.owner.id, _like(leo_voice, 0.99, 10 + i), engine=eng.name, source="apresentacao")
    return agent, eng, leo_voice


def test_camera_samples_that_do_not_match_the_presented_voice_do_not_count(settings, store, embedder):
    agent, eng, leo_voice = _tagged(settings, store, embedder)
    vid: VoiceIdentifier = agent.voiceid
    leo = agent.owner
    other = _like(leo_voice, 0.1, 2)
    # a associação pela câmera guardou a voz de OUTRA pessoa como se fosse do Leo (ela falava fora do quadro)
    bad = [store.add_voice(leo.id, _like(other, 0.97, 20 + i), engine=eng.name, source="camera") for i in range(2)]
    store.add_voice(leo.id, _like(leo_voice, 0.97, 30), engine=eng.name, source="camera")  # esta é mesmo dele
    eng.voice = _like(other, 0.98, 40)
    assert store.match_voice(eng.voice, engine=eng.name)[0][1] >= vid.threshold  # com as amostras ruins, a outra voz passava pelo Leo
    assert set(vid.suspects()) == set(bad) and vid.trusted_samples(leo.id) == 4
    m = vid.observe_turn(_speech(2.0), SR, [], 0)
    assert m.decision == "desconhecido" and agent.speaker_is_unknown and agent.speaker_info["name"] is None
    eng.voice = _like(leo_voice, 0.98, 41)
    m = vid.observe_turn(_speech(2.0), SR, [], 0)
    assert m.decision == "conhecido" and agent.speaker.id == leo.id and not agent.speaker_is_unknown
    # no limite de amostras, quem sai primeiro são as suspeitas (o reconhecimento acima já guardou um reforço: 7 amostras)
    assert store.count_voices(leo.id) == 7
    settings.voice_id_max_samples = 6
    vid.enroll(leo, embedding=_like(leo_voice, 0.9, 50), source="reforco")
    assert store.count_voices(leo.id) == 6 and not vid.suspects()
    assert not {vid_ for vid_, _, _ in store.list_voices(eng.name)} & set(bad)
    # e a câmera não guarda mais uma voz que não parece a que a pessoa apresentou
    assert vid.enroll(leo, embedding=_like(other, 0.95, 60), source="camera") is None and store.count_voices(leo.id) == 6


def test_voice_that_is_not_of_who_the_camera_shows(settings, store, embedder):
    agent, eng, leo_voice = _tagged(settings, store, embedder)
    vid: VoiceIdentifier = agent.voiceid
    leo = agent.owner
    agent.set_presence([leo])
    # o Leo está na câmera de boca parada e uma voz que não é a dele fala: é outra pessoa, fora do quadro
    agent.senses.set_mouth_motion(0.0)
    eng.voice = _like(leo_voice, 0.1, 2)
    m = vid.observe_turn(_speech(2.0), SR, [leo], 0)
    assert m.outcome == "fora_da_camera" and m.enrolled_for is None and store.count_voices(leo.id) == 3  # nada vira amostra do Leo
    assert agent.speaker_is_unknown and agent.speaker_info["via"] == "voz (fora da câmera)" and "fora do" in agent._now_block()
    assert "outra pessoa" in m.describe()
    # com a boca dele se mexendo, é o próprio Leo fazendo outra voz
    agent.senses.set_mouth_motion(12.0)
    m = vid.observe_turn(_speech(2.0), SR, [leo], 0)
    assert m.suspicion == "imitacao" and agent.speaker.id == leo.id and not agent.speaker_is_unknown
    # uma voz duvidosa, mas compatível com a dele: a câmera confirma e a amostra é guardada
    eng.voice = _like(leo_voice, 0.5, 3)
    m = vid.observe_turn(_speech(2.0), SR, [leo], 0)
    assert m.decision == "incerto" and m.enrolled_for == "Leo" and agent.speaker_info["via"] == "câmera" and not vid.suspects()


def test_short_or_uncertain_speech_never_defaults_to_the_owner(settings, store, embedder):
    agent, eng, leo_voice = _tagged(settings, store, embedder)
    vid: VoiceIdentifier = agent.voiceid
    leo = agent.owner
    stranger, leo_now = _like(leo_voice, 0.1, 2), _like(leo_voice, 0.9, 3)
    # "quem sou eu?" com outra voz, fora da câmera: a fala é curta demais para reconhecer — e não vale presumir o dono
    eng.voice = stranger
    m = vid.observe_turn(_speech(0.7), SR, [], 0)
    assert m.decision == "curto" and m.outcome == "nao_conferida" and agent.speaker_is_unknown and m.changed_speaker
    assert agent.speaker_info == {"id": None, "name": None, "via": "voz (não conferida)", "score": m.score, "unknown": True, "guess": None}
    agent.respond("quem sou eu?")
    sys = agent.local.calls[-1]["messages"][0]["content"]
    assert "NÃO conseguiu conferir quem está falando" in sys and "Não presuma que é Leo" in sys
    assert store.recent_episodes("voz", 2)[0].speaker_id is None
    # a mesma fala curta com a voz do Leo: parece ele, sem certeza (um palpite, não um fato)
    eng.voice = leo_now
    m = vid.observe_turn(_speech(0.7), SR, [], 0)
    assert m.decision == "curto" and m.outcome == "palpite" and agent.speaker_is_unknown and agent.speaker_info["guess"] == "Leo"
    assert "PARECE a de Leo" in agent._now_block() and "sem certeza" in m.describe()
    # uma fala de verdade: reconhece
    m = vid.observe_turn(_speech(2.0), SR, [], 0)
    assert m.decision == "conhecido" and agent.speaker.id == leo.id and not agent.speaker_is_unknown
    # daí em diante, falas curtas com a voz dele (ou curtas demais até para comparar) continuam sendo ele
    assert vid.observe_turn(_speech(0.7), SR, [], 0).outcome == "continua" and not agent.speaker_is_unknown
    assert vid.observe_turn(_speech(0.2), SR, [], 0).outcome == "continua" and agent.speaker.id == leo.id
    # ...mas uma fala curta com OUTRA voz, logo em seguida, não herda o Leo
    eng.voice = stranger
    m = vid.observe_turn(_speech(0.7), SR, [], 0)
    assert m.outcome == "nao_conferida" and agent.speaker_is_unknown
    # voz parecida, sem certeza e sem câmera: palpite; no meio da conversa com ele, não troca quem fala
    eng.voice = _like(leo_voice, 0.5, 4)
    m = vid.observe_turn(_speech(2.0), SR, [], 0)
    assert m.decision == "incerto" and m.outcome == "palpite" and agent.speaker_is_unknown
    eng.voice = leo_now
    vid.observe_turn(_speech(2.0), SR, [], 0)
    eng.voice = _like(leo_voice, 0.5, 4)
    m = vid.observe_turn(_speech(2.0), SR, [], 0)
    assert m.decision == "incerto" and m.outcome == "continua" and agent.speaker.id == leo.id and not agent.speaker_is_unknown
    # passou o tempo: quem falou há um minuto não garante quem diz "oi" agora
    agent.voice_speaker.ts -= settings.voice_id_carry_s + 1
    assert vid.observe_turn(_speech(0.2), SR, [], 0).outcome == "nao_conferida" and agent.speaker_is_unknown
    # a câmera resolve: o Leo sozinho na frente é quem fala
    agent.set_presence([leo])
    assert not agent.speaker_is_unknown and agent.speaker.id == leo.id and agent.speaker_info["via"] == "câmera"
    # sem nenhuma voz cadastrada não há com o que conferir: vale o padrão de sempre
    agent.set_presence([])
    store.delete_voices(leo.id)
    agent.voice_speaker = None
    assert vid.observe_turn(_speech(0.7), SR, [], 0).outcome is None and not agent.speaker_is_unknown and agent.speaker.id == leo.id
