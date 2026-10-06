import numpy as np

from brain.affect import AffectEngine, analyze_prosody, analyze_text, cues_from_description, cues_from_frames
from brain.affect.prosody import Baseline, ProsodyAccumulator
from brain.core.agent import Agent
from brain.llm.client import FakeChatClient
from brain.router.classifier import Router

SR = 16000


def _speech(f0=160.0, amp=0.08, syl=4.0, noise=0.004, dur=2.0, seed=0):
    rng = np.random.RandomState(seed)
    t = np.arange(int(SR * dur)) / SR
    env = 0.5 * (1 + np.sin(2 * np.pi * syl * t)) ** 2
    sig = sum(np.sin(2 * np.pi * f0 * k * t) / k for k in range(1, 6))
    return (amp * env * sig + noise * rng.randn(t.size)).astype(np.float32)


def test_prosody_features_track_loudness_pitch_and_rate():
    calm = analyze_prosody(_speech(), SR)
    loud = analyze_prosody(_speech(f0=240, amp=0.6, syl=6.5, noise=0.05), SR)
    assert calm is not None and loud is not None
    assert loud.loudness_db > calm.loudness_db + 10
    assert 150 < calm.pitch_hz < 175 and 225 < loud.pitch_hz < 260
    assert loud.speech_rate > calm.speech_rate
    assert analyze_prosody(np.zeros(SR, dtype=np.float32), SR) is None  # silêncio
    assert analyze_prosody(np.zeros(100, dtype=np.float32), SR) is None  # curto demais
    # reamostragem: 48 kHz dá o mesmo tom
    x48 = np.interp(np.arange(0, 2.0, 1 / 48000), np.arange(0, 2.0, 1 / SR), _speech())
    f48 = analyze_prosody(x48.astype(np.float32), 48000)
    assert abs(f48.pitch_hz - calm.pitch_hz) < 10


def test_panting_is_detected_as_breathiness():
    rng = np.random.RandomState(1)
    t = np.arange(int(SR * 3)) / SR
    env = (np.sin(2 * np.pi * 1.2 * t) > 0.3).astype(np.float32)
    pant = (0.15 * env * rng.randn(t.size)).astype(np.float32)
    f = analyze_prosody(pant, SR)
    assert f is not None and f.breathiness >= 0.8 and f.pitch_hz is None
    eng = AffectEngine()
    st = eng.update_prosody(f)
    assert st.label == "ofegante" and "respiração ofegante" in st.cues


def test_baseline_and_fusion_shouting():
    eng = AffectEngine()
    # sem referência do falante, o nível absoluto não vira grito (microfone/ganho variam): só pistas fracas
    loud = analyze_prosody(_speech(f0=240, amp=0.6, syl=6.5, noise=0.05), SR)
    st = eng.update_prosody(loud, speaker="Leo")
    assert st.label != "gritando" and not st.notable and eng.baselines["Leo"].samples == 1
    eng.reset()
    eng.baselines.clear()
    for _ in range(3):  # três falas normais ensinam o "normal" do Leo
        st = eng.update_prosody(analyze_prosody(_speech(), SR), speaker="Leo")
    assert st.label in ("calmo", "neutro") and eng.baselines["Leo"].samples == 3
    st = eng.update_prosody(loud, speaker="Leo")
    assert st.label == "gritando" and st.arousal > 0.55 and any("dB" in c for c in st.cues)
    assert eng.baselines["Leo"].samples == 3  # gritos não contaminam o "normal"
    st = eng.update_text("QUE SACO, CALA A BOCA!!!", speaker="Leo")
    assert st.label == "gritando" and st.valence < -0.2 and st.confidence > 0.5
    desc = eng.describe(st, "Leo", "M")
    assert desc.startswith("Leo está gritando") and "pelo tom de voz" in desc and "pelas palavras" in desc
    assert "Não levante a voz" in eng.guidance(st)
    block = eng.context_block("Leo", "M")
    assert block.startswith("- Estado emocional percebido") and "- Como responder" in block
    assert "voz baixa" in eng.voice_hint(st)
    d = eng.to_dict()
    assert d["state"]["label"] == "gritando" and d["prosody"]["pitch_hz"] and len(d["history"]) >= 3


def test_text_lexicon_and_decay():
    t = analyze_text("nossa, que legal! amei demais haha")
    assert t.dominant == "alegria" and t.valence > 0.4 and "palavras alegres: 'amei'" in t.cues
    t = analyze_text("estou triste, perdi meu cachorro")
    assert t.dominant == "tristeza" and t.valence < -0.5 and t.arousal < 0.4
    t = analyze_text("Oi, tudo bem?")
    assert t.dominant is None and t.valence == 0.0
    eng = AffectEngine()
    now = 1000.0
    st = eng.update_text("estou muito triste hoje", now=now)
    assert st.label == "triste" and st.notable
    later = eng.state(now=now + 600)  # 10 min depois: decaiu
    assert not later.notable
    assert eng.context_block(now=now + 600) == ""
    eng.reset()
    assert eng.state().label == "neutro"


def test_vision_cues():
    v = cues_from_description("Vejo o Leo sorrindo com uma caneca de café")
    assert v.expression == "feliz" and v.valence > 0.5 and "pela câmera: parece feliz" in v.cues
    assert cues_from_description("Uma pessoa cansada, bocejando no sofá").expression == "cansado"
    assert cues_from_description("Uma mesa com livros").expression is None
    prev = np.zeros((60, 80), dtype=np.uint8)
    cur = prev.copy()
    cur[:, :40] = 200  # metade da imagem mudou
    c = cues_from_frames(prev, cur, [(10, 10, 30, 30)], prev_closeness=0.05)
    assert c.motion > 0.4 and c.closeness > 0.15 and c.approaching and "muito movimento" in c.cues[0]
    eng = AffectEngine()
    st = eng.update_vision(v)
    assert st.label == "feliz" and st.sources.get("visao")


def test_accumulator():
    acc = ProsodyAccumulator(SR, max_s=1.0)
    acc.feed(np.zeros(SR // 2, dtype=np.float32))
    acc.feed(np.zeros(SR // 2, dtype=np.float32))
    acc.feed(np.zeros(SR, dtype=np.float32))  # além do máximo: ignorado
    assert acc.seconds == 1.0
    out = acc.finish()
    assert out.size == SR and acc.seconds == 0.0
    b = Baseline()
    assert b.deltas(analyze_prosody(_speech(), SR)) == {"loud_db": 0.0, "pitch_st": 0.0, "rate_ratio": 1.0}


def test_agent_puts_affect_in_the_prompt(settings, store, embedder):
    router = Router(settings)
    router.load()
    agent = Agent(settings, store, embedder, FakeChatClient(), None, router, session_id="aff")
    agent.respond("ODEIO ISSO, QUE RAIVA!!!")
    sys = agent.local.calls[-1]["messages"][0]["content"]
    assert "Estado emocional percebido" in sys and "Como responder" in sys
    # a descrição do que a câmera vê vira pista visual
    agent.local.queue = ["[feliz] Vejo o Leo sorrindo e acenando."]
    agent.look("x" * 10, "como ele está?")
    assert agent.affect.last_vision is not None and agent.affect.last_vision.expression == "feliz"
    settings.affect_enabled = False
    agent.respond("ODEIO ISSO!!!")
    assert "Estado emocional" not in agent.local.calls[-1]["messages"][0]["content"]
