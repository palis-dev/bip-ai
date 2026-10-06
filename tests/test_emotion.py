import json

import numpy as np

from brain.core.agent import Agent
from brain.core.emotion import EmotionEngine, Relationship
from brain.core.persona import EMOTIONS, guess_emotion, parse_emotion
from brain.core.senses import Senses
from brain.llm.client import FakeChatClient
from brain.router.classifier import Router
from brain.sim.identity import IdentityLinker
from brain.sim.perception import Face, Perception, _Track
from brain.sim.voiceid import SpectralSpeakerEngine, VoiceIdentifier, VoiceMatch

from test_voiceid import ANA, LARI, LEO, SR, StubEngine  # noqa: E402  (vozes sintéticas compartilhadas)


def _agent(settings, store, embedder, local=None):
    router = Router(settings)
    router.load()
    return Agent(settings, store, embedder, local or FakeChatClient(), None, router, session_id="emo")


def test_emotions_are_per_person_and_decay(settings, store, embedder):
    agent = _agent(settings, store, embedder)
    lari = agent.kb.person("Larissa", relation_to_owner="noiva", gender="F")
    # o dono ofende o robô
    agent.respond("Bip, você é burro demais, cala a boca!")
    kinds = [e.kind for e in agent.emotion.last_turn_events]
    assert "insulto" in kinds
    leo = agent.emotion.relationship(agent.owner)
    assert leo.annoyance >= 0.3 and leo.hurt >= 0.2 and leo.insults == 1 and leo.affection >= 0.7  # o dono continua querido
    sys = agent.local.calls[-1]["messages"][0]["content"]
    assert "## Como você está se sentindo" in sys and "irritado com Leo" in sys and "ironia leve" in sys
    # o tom bravo é do Leo: o estado afetivo filtrado por falante não "vaza" para a Larissa
    assert agent.affect.state(speaker="Leo").label == "bravo" and not agent.affect.state(speaker="Larissa").notable
    # com a Larissa (reconhecida pela voz, Leo ainda na sala), nada muda: sem irritação, pode brincar
    agent.set_presence([agent.owner, lari])
    agent.set_voice_speaker(lari, 0.9)
    agent.respond("oi Bip, tudo bem? kkk")
    block = agent.feelings_block()
    assert "Com Larissa" in block and "irritado" not in block and "divertindo" in block
    assert agent.emotion.relationship(lari).annoyance == 0.0 and agent.emotion.relationship(lari).jokes == 1
    assert "Leo também" in block  # ele continua na sala, mas a irritação é com ele, não com ela
    # pedido de desculpa do dono zera quase tudo
    agent.set_voice_speaker(agent.owner, 0.9)
    agent.set_presence([agent.owner])
    agent.respond("desculpa Bip, foi mal")
    leo = agent.emotion.relationship(agent.owner)
    assert leo.annoyance < 0.2 and leo.hurt < 0.15 and "desculpa" in [e.kind for e in agent.emotion.last_turn_events]
    # irritação decai sozinha com o tempo (meia-vida de 10 min)
    leo.annoyance = 0.8
    leo.last_ts -= 1200
    agent.emotion.save(leo)
    assert agent.emotion.relationship(agent.owner).annoyance < 0.25
    # persistido: um novo motor lê o mesmo estado
    eng2 = EmotionEngine(store, settings)
    assert eng2.relationship(agent.owner).insults == 1 and eng2.relationship(lari).jokes == 1
    assert len(eng2.events(agent.owner.id)) >= 2
    # perdão pelo painel e reset
    leo.annoyance = 0.9
    agent.emotion.save(leo)
    assert agent.emotion.forgive(agent.owner.id).annoyance == 0.0
    agent.emotion.reset(lari.id)
    assert agent.emotion.relationship(lari).jokes == 0


def test_style_adapts_from_requests_and_speech(settings, store, embedder):
    agent = _agent(settings, store, embedder)
    rel0 = agent.emotion.relationship(agent.owner)
    f0, v0, h0 = rel0.formality, rel0.verbosity, rel0.humor
    agent.respond("fala mais curto comigo, mano, de boa, tipo direto kkk")
    rel = agent.emotion.relationship(agent.owner)
    assert rel.verbosity < v0 and "pediu respostas mais curtas" in rel.style_notes and "pediu respostas mais completas" not in rel.style_notes
    assert rel.formality < f0 and rel.humor > h0  # gíria e risada aprendidas
    agent.respond("Por gentileza, você poderia explicar com mais detalhes? Gostaria de entender melhor.")
    rel = agent.emotion.relationship(agent.owner)
    assert rel.formality > 0.4 and "pediu respostas mais completas" in rel.style_notes
    agent.respond("e sem ironia, por favor. fala sério comigo")
    rel = agent.emotion.relationship(agent.owner)
    assert rel.allow_sarcasm is False and "pediu menos brincadeira" in rel.style_notes
    block = agent.feelings_block()
    assert "sem ironia nem sarcasmo" in block and "sarcasmo" not in block.split("Emoções que você pode demonstrar agora:")[1].split("\n")[0]
    # criança: nunca irritação/ironia
    pedro = agent.kb.person("Pedro", relation_to_owner="filho", gender="M")
    agent.parental.set_age(pedro, 8)
    agent.set_presence([pedro])
    agent.respond("Bip você é burro!")
    block = agent.feelings_block(child=True)
    assert "paciência infinita" in block and "irritação" not in block.split("demonstrar agora:")[1].split("\n")[0]
    assert agent.emotion.relationship(pedro).annoyance < 0.25  # criança irrita bem menos


def test_reflection_applies_bounded_style_changes(settings, store, embedder):
    answer = {"ajustes": [{"pessoa": "Leo", "formality": -0.9, "humor": 0.2, "nota": "ele brinca muito e pediu respostas diretas"}]}
    local = FakeChatClient(responder=lambda m, t, j: json.dumps(answer) if "repensa" in m[0]["content"] else ('{"fatos": []}' if j else "[feliz] ok"))
    agent = _agent(settings, store, embedder, local)
    rel = agent.emotion.relationship(agent.owner)
    f0, h0 = rel.formality, rel.humor
    for i in range(6):
        agent.respond(f"fala {i} do Leo, bem informal mano")
    rep = agent.sleep()
    rel = agent.emotion.relationship(agent.owner)
    assert any(m.startswith("estilo com Leo") for m in rep.merges)
    assert abs((rel.formality - f0)) <= 0.3 + 0.2 and rel.humor > h0 and any(n.startswith("reflexão") for n in rel.style_notes)


def test_senses_detect_voice_imitation_and_false_identity(settings, store, embedder):
    agent = _agent(settings, store, embedder)
    agent.voiceid = VoiceIdentifier(agent, SpectralSpeakerEngine(), settings)
    lari = agent.kb.person("Larissa", relation_to_owner="noiva", gender="F")
    # o robô já conhece bem a voz do Leo (3 amostras; variações pequenas, como falas reais) e a da Larissa
    base = agent.voiceid.engine.embed(LEO(1), SR)
    rng = np.random.RandomState(0)
    for _ in range(3):
        v = base + 0.05 * rng.randn(base.size).astype(np.float32)
        agent.voiceid.enroll(agent.owner, embedding=v / np.linalg.norm(v))
    agent.voiceid.enroll(lari, LARI(3), SR)
    assert store.count_voices(agent.owner.id) == 3
    # Leo sozinho na câmera, boca se mexendo, mas sai a voz da Larissa: imitação
    agent.set_presence([agent.owner])
    agent.senses.set_mouth_motion(12.0)
    m = agent.voiceid.observe_turn(LARI(9), SR, [agent.owner], 0)
    assert m.suspicion == "imitacao" and agent.speaker.id == agent.owner.id and "disfarçada" in agent.speaker_info["via"]
    assert store.count_voices(agent.owner.id) == 3  # a voz falsa NÃO virou amostra do Leo
    block = agent.senses.block()
    assert "fazendo uma voz diferente" in block and "boca de Leo está se mexendo" in block and "ria" in block
    agent.respond("oi Bip, sou a Larissa!")
    sys = agent.local.calls[-1]["messages"][0]["content"]
    assert "## Seus sentidos" in sys and "imitando" in sys
    assert any(e.kind == "imitacao" for e in agent.emotion.last_turn_events) and agent.emotion.relationship(agent.owner).amusement > 0.2
    # boca parada: então é outra pessoa fora do quadro — a voz vale
    agent.senses.set_mouth_motion(1.0)
    m = agent.voiceid.observe_turn(LARI(13), SR, [agent.owner], 0)
    assert m.suspicion is None and m.decision == "conhecido" and agent.speaker.id == lari.id
    # identidade falsa: rosto do Leo reconhecido na câmera, voz do Leo, e ele diz "sou a Ana"
    perception = Perception(StubEngine())
    perception.engine.recognizes = True
    emb = np.random.RandomState(3).randn(128).astype(np.float32)
    emb /= np.linalg.norm(emb)
    store.add_face(agent.owner.id, emb)
    perception.reload_faces(store)
    perception._last_faces = [Face(box=(0, 0, 100, 100), score=0.9, embedding=emb)]
    linker = IdentityLinker(agent, perception, settings)
    agent.voiceid.observe_turn(LEO(7), SR, [agent.owner], 0)
    assert agent.speaker.id == agent.owner.id
    before = len(store.list_entities())
    ent, msg = linker.handle_text("oi, sou a Ana")
    assert ent.id == agent.owner.id and msg.startswith("Não cadastrei") and len(store.list_entities()) == before
    assert store.find_entity("Ana") is None and agent.senses.picture.incongruences[-1].kind == "identidade_falsa"
    # contradição entre fala e visão
    agent.set_presence([agent.owner, lari])
    inc = agent.senses.on_text("estou sozinho em casa hoje", agent.owner, None, 0.0)
    assert inc is not None and inc.kind == "contradicao" and "2 pessoas" in inc.text


def test_new_emotion_tags_and_cues():
    assert {"irritado", "ironico", "confuso", "envergonhado"} <= set(EMOTIONS)
    assert parse_emotion("[irônico] Ah, claro, Leo.") == ("ironico", "Ah, claro, Leo.")
    assert parse_emotion("[bravo] Não gostei.") == ("irritado", "Não gostei.")
    assert guess_emotion("Ah, claro, que convincente essa voz") == "ironico"
    assert guess_emotion("Poxa, Leo, não gostei disso.") == "irritado"
    assert guess_emotion("Hã? Não entendi nada.") == "confuso"
    assert guess_emotion("Me conta mais, como assim?") == "curioso"
    r = Relationship(entity_id=1, formality=0.8, humor=0.2, verbosity=0.2, allow_sarcasm=False)
    assert r.style_words() == ["formal e polido", "sem brincadeiras", "respostas curtas", "sem ironia nem sarcasmo (pedido da pessoa)"]
    assert VoiceMatch("desconhecido", suspicion="imitacao").describe().startswith("voz disfarçada")
