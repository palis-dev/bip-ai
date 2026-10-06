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
