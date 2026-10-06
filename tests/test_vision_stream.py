import json
import time

import numpy as np

from brain.core.agent import Agent
from brain.llm.client import FakeChatClient
from brain.router.classifier import Router
from brain.sim.identity import IdentityLinker, parse_denial, parse_introductions
from brain.sim.perception import Face, Perception
from brain.sim.vision_stream import VISUAL_QUESTION_RE, Scene, VisionStream, parse_scene

from test_voiceid import StubEngine  # noqa: E402


def _agent(settings, store, embedder, local=None):
    router = Router(settings)
    router.load()
    return Agent(settings, store, embedder, local or FakeChatClient(), None, router, session_id="vis")


def _frame(level: int, w: int = 320, h: int = 240) -> np.ndarray:
    return np.full((h, w, 3), level, dtype=np.uint8)


class _Vision(FakeChatClient):
    """Cérebro falso que responde JSON de cena quando vem imagem e fala normal quando não vem."""

    def __init__(self, scenes):
        super().__init__(responder=self._reply)
        self.scenes = list(scenes)
        self.vision_calls = 0

    def _reply(self, messages, thinking, json_mode):
        if not isinstance(messages[-1].get("content"), str):  # imagem junto
            self.vision_calls += 1
            if json_mode:
                return json.dumps(self.scenes.pop(0) if self.scenes else {"cena": "nada de novo", "pessoas": 0})
            return "[curioso] Tô vendo um gato laranja deitado no sofá, bem relaxado."
        if json_mode:
            return '{"fatos": []}'
        return "[feliz] ok"


def test_parse_scene_is_tolerant():
    s = parse_scene('```json\n{"cena": "Leo sorrindo, segurando uma caneca", "pessoas": 1, "animais": [], "objetos": ["caneca"], "expressoes": ["sorrindo"], "luz": "clara", "mudanca": ""}\n```', ts=1.0, latency_s=0.8)
    assert s.text.startswith("Leo sorrindo") and s.people == 1 and s.objects == ["caneca"] and s.expressions == ["sorrindo"] and s.light == "clara"
    assert parse_scene("Um gato laranja no sofá.", ts=1.0).text == "Um gato laranja no sofá." and parse_scene("", ts=1.0) is None
    assert parse_scene('{"pessoas": 2}', ts=1.0) is None
    assert "há" in Scene(ts=time.time() - 30, text="x").line() and "agora" in Scene(ts=time.time(), text="x").line()


def test_vision_stream_describes_on_change_and_feeds_the_brain(settings, store, embedder):
    settings.vision_min_interval_s = 1.0
    settings.vision_max_interval_s = 10.0
    settings.vision_idle_interval_s = 30.0
    local = _Vision([
        {"cena": "Leo sentado em frente ao computador, concentrado", "pessoas": 1, "objetos": ["computador"], "expressoes": ["concentrado"], "luz": "normal", "mudanca": ""},
        {"cena": "Um gato laranja deitado no sofá; ninguém na frente", "pessoas": 0, "animais": ["gato laranja"], "objetos": ["sofá"], "luz": "normal", "mudanca": "Leo saiu e o gato apareceu"},
    ])
    agent = _agent(settings, store, embedder, local)
    perception = Perception(StubEngine())
    perception.update_frame(_frame(60))
    busy = {"on": False}
    vs = VisionStream(agent, perception, settings, jpeg=lambda f: "AAAA", is_busy=lambda: busy["on"])
    seen = []
    vs.on_scene.append(seen.append)
    t0 = time.time()
    sc = vs.step(t0)
    assert sc is not None and agent.scene is sc and local.vision_calls == 1 and sc.people == 1
    # mesma imagem, pouco tempo depois: não gasta modelo
    assert vs.step(t0 + 2) is None and local.vision_calls == 1
    # imagem mudou de verdade (mas o cérebro está ocupado): adia
    perception.update_frame(_frame(200))
    busy["on"] = True
    assert vs.step(t0 + 4) is None and vs.stats["puladas_ocupado"] == 1
    busy["on"] = False
    sc2 = vs.step(t0 + 5)
    assert sc2 is not None and "gato" in sc2.text and local.vision_calls == 2 and len(seen) == 2
    # a cena entra no bloco Agora do prompt local (e a mudança também) e a regra "você enxerga" aparece
    agent.respond("e aí Bip")
    sys = local.calls[-1]["messages"][0]["content"]
    assert "O que você está vendo pela câmera: Um gato laranja" in sys and "Mudou agora há pouco: Leo saiu e o gato apareceu" in sys
    assert "Você enxerga pela câmera o tempo todo" in sys and "NUNCA diga que vai 'olhar'" in sys
    # a observação notável virou episódio para a memória consolidar depois
    obs = [e for e in store.recent_episodes("vis", 20) if e.role == "obs"]
    assert obs and "gato laranja" in obs[-1].text
    # sem mudança e sem ninguém: só a revisão ocasional
    assert vs.step(t0 + 20) is None and vs.step(t0 + 40) is not None
    # cena velha some do prompt
    agent.scene.ts -= settings.vision_scene_ttl_s + 120
    assert agent.scene_lines() == []
    d = vs.to_dict()
    assert d["stats"]["descricoes"] == 3 and len(d["history"]) == 3


def test_visual_questions_go_to_the_eyes(settings, store, embedder):
    for q in ["o que você está vendo?", "O que tá vendo aí?", "que é isso aqui?", "olha pra cá", "que bicho é esse", "o que eu tô segurando", "me descreve a sala", "consegue ver o gato?"]:
        assert VISUAL_QUESTION_RE.search(q), q
    for q in ["o que você acha de futebol?", "me conta uma história", "você viu o jogo ontem?"]:
        assert not VISUAL_QUESTION_RE.search(q), q
    local = _Vision([])
    agent = _agent(settings, store, embedder, local)
    reply = agent.look("AAAA", "o que você está vendo?", as_turn=True, source="voz")
    assert "gato laranja" in reply.text and reply.route == "vision" and reply.emotion == "curioso"
    eps = store.recent_episodes("vis", 2)
    assert [e.role for e in eps] == ["user", "robot"] and eps[0].text == "o que você está vendo?" and eps[0].speaker_id == agent.owner.id
    row = store.turns_after(0)[-1]
    assert row["route"] == "vision" and row["source"] == "voz" and row["user_text"] == "o que você está vendo?" and row["emotion"] == "curioso"


def test_introductions_never_bind_the_speakers_face_to_someone_else(settings, store, embedder):
    agent = _agent(settings, store, embedder)
    perception = Perception(StubEngine())
    perception.engine.recognizes = True
    emb = np.random.RandomState(1).randn(128).astype(np.float32)
    emb /= np.linalg.norm(emb)
    perception._last_faces = [Face(box=(0, 0, 100, 100), score=0.9, embedding=emb)]
    linker = IdentityLinker(agent, perception, settings)
    # "eu sou o Leo e minha noiva Lari está lá no quarto": Leo ganha o rosto; Lari vira noiva SEM rosto
    ent, msg = linker.handle_text("eu sou o Leo e minha noiva Lari está lá no quarto")
    assert ent.is_owner and store.count_faces(agent.owner.id) == 1
    lari = store.find_entity("Lari")
    assert lari is not None and store.count_faces(lari.id) == 0 and agent.kb.label_for(agent.owner, lari) == "noiva"
    assert "Anotado: Lari" in msg and all(p.entity.id != lari.id for p in agent.presence if p.entity)
    # agora o rosto do Leo é reconhecido; "essa é a Lari" com só o Leo na câmera também não liga
    perception.reload_faces(store)
    perception._last_faces = [Face(box=(0, 0, 100, 100), score=0.9, embedding=emb, entity_id=agent.owner.id, name="Leo")]
    ent, msg = linker.handle_text("essa é a Lari, minha noiva")
    assert store.count_faces(lari.id) == 0 and "único rosto na câmera é de Leo" in msg
    # com uma segunda pessoa desconhecida na câmera, a apresentação liga o rosto certo (o desconhecido)
    emb2 = np.random.RandomState(2).randn(128).astype(np.float32)
    emb2 /= np.linalg.norm(emb2)
    perception._last_faces = [Face(box=(0, 0, 100, 100), score=0.9, embedding=emb, entity_id=agent.owner.id, name="Leo"), Face(box=(120, 0, 90, 90), score=0.9, embedding=emb2)]
    ent, msg = linker.handle_text("essa é a Lari, minha noiva")
    assert store.count_faces(lari.id) == 1 and "quem está na câmera é Lari" in msg
    faces = store.list_faces()
    assert any(eid == lari.id and np.allclose(v, emb2) for _, eid, v in faces)
    # pessoa citada como ausente nunca ganha rosto, mesmo com desconhecido na câmera
    ent, msg = linker.handle_text("essa é a Ana, minha mãe, mas ela não está aqui")
    ana = store.find_entity("Ana")
    assert ana is not None and store.count_faces(ana.id) == 0
    # correção: "eu não sou a Lari" apaga a última associação errada
    assert parse_denial("eu não sou a Lari, sou o Leo") == "Lari"
    ent, msg = linker.handle_text("eu não sou a Lari, sou o Leo")
    assert store.count_faces(lari.id) == 0 and "Apaguei" in msg and ent.is_owner
    intros = parse_introductions("meu filho Pedro tem 9 anos", settings)
    assert intros[0].mention and intros[0].relation == "filho"
