"""A atuação visual não altera a emoção da conversa e funciona sem modelos ou rede."""

from __future__ import annotations

from pathlib import Path

import pytest

from brain.cli import build_fake_agent
from brain.core.visual_expression import acting_mode, visual_expression
from brain.profile import Profile


def test_modos_e_limites():
    natural = Profile()
    serio = natural.merge({"humanity": 5})
    alegre = natural.merge({"personality": "brincalhao"})
    calmo = natural.merge({"personality": "sereno"})
    assert [acting_mode(p) for p in (natural, serio, alegre, calmo)] == ["natural", "serio", "alegre", "calmo"]
    assert visual_expression("feliz", serio) == "neutro"
    assert visual_expression("neutro", alegre) == "feliz"
    assert visual_expression("animado", calmo) == "feliz"
    assert visual_expression("irritado", natural) == "pensativo"
    assert visual_expression("ironico", natural) == "neutro"
    assert visual_expression("não suportada", natural) == "neutro"
    assert visual_expression("triste", alegre) == "triste"


def test_perfil_de_acessibilidade_e_resposta(settings):
    agent = build_fake_agent(settings, "visual")
    try:
        agent.set_profile({"humanity": 5, "reduce_motion": True})
        assert Profile.load(agent.store).reduce_motion
        reply = agent.respond("oi Bip")
        assert reply.expression == visual_expression(reply.emotion, agent.profile)
        assert reply.emotion  # a emoção continua separada da atuação visual
        agent.set_profile({"reduce_motion": False})
        assert not Profile.load(agent.store).reduce_motion
    finally:
        agent.store.close()


def test_transicao_fallback_e_acessibilidade_na_janela():
    pytest.importorskip("cv2")
    import numpy as np

    from brain.body.body import Body
    from brain.sim.face_window import FaceRenderer, FaceState

    renderer = FaceRenderer(seed=1)
    base = FaceState(expression="neutro", debug=False, show_camera=False)
    renderer.render(base, now=1.0)
    renderer.render(FaceState(expression="feliz", debug=False, show_camera=False), now=1.05)
    assert 0.15 < renderer._style["mouth"] < 0.7  # transição, não salto ao sorriso final
    reduced = FaceState(expression="feliz", reduced_motion=True, debug=False, show_camera=False)
    renderer.blink_until = 5.0
    first = renderer.render(reduced, now=2.0)
    second = renderer.render(reduced, now=2.1)
    assert np.array_equal(first, second)
    unknown = FaceState(expression="não suportada", reduced_motion=True, debug=False, show_camera=False)
    renderer.render(unknown, now=2.2)
    assert renderer._style["mouth"] == 0.15
    body = Body()
    image = renderer.render(FaceState(expression="feliz", body_pose=body.pose(), reduced_motion=True), now=2.3)
    assert image.shape == first.shape  # o rosto também é desenhado na tela do corpo


def test_contrato_do_renderizador_domestico():
    js = (Path(__file__).resolve().parents[1] / "brain/web/static/home/app.js").read_text(encoding="utf-8")
    assert "const visualExpression = (emotion, mode" in js
    assert 'if (!STYLE[emotion]) return "neutro"' in js
    assert "visualExpression(e, this.hello && this.hello.visual_mode)" in js
    assert "this.rig.update(dt);" in js and "drawFace(ctx, this.rig" in js and "drawBody(ctx, this.rig" in js
    assert 'window.matchMedia("(prefers-reduced-motion: reduce)").matches' in js
    assert 'prefs.set("reduceMotion", v)' in js


def test_api_entrega_expressao_ao_app(settings):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from brain.llm.client import FakeChatClient
    from brain.web.app import create_app

    agent = build_fake_agent(settings, "visual-home")
    try:
        agent.set_profile({"humanity": 5})
        agent.local = FakeChatClient(queue=["[irritado] Vamos conversar com calma."])
        client = TestClient(create_app(agent))
        assert client.get("/api/home/hello").json()["visual_mode"] == "serio"
        reply = client.post("/api/talk", json={"text": "oi"}).json()
        assert reply["emotion"] == "irritado" and reply["expression"] == "pensativo"
        voice = client.post("/api/voice/event", json={"role": "robot", "text": "Que bom!"}).json()
        assert voice["expression"] == visual_expression(voice["emotion"], agent.profile)
    finally:
        agent.store.close()
