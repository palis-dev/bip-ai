import json
import time

import numpy as np
import pytest

from brain.body import GESTURES, JOINT_ORDER, JOINTS, NEUTRAL, Body, ServoController, SimBodyDriver, TcpBodyDriver, build_body_driver, make, plan_reply
from brain.body.choreographer import emotion_pose, gestures_from_text, split_stage_directions
from brain.body.poses import gesture_duration_ms
from brain.body.protocol import encode, parse_line
from brain.core.agent import Agent
from brain.llm.client import FakeChatClient
from brain.router.classifier import Router


def _agent(settings, store, embedder, local=None):
    router = Router(settings)
    router.load()
    return Agent(settings, store, embedder, local or FakeChatClient(), None, router, session_id="body")


def test_protocol_validates_and_roundtrips():
    cmd = make("pose", joints={"head_yaw": 999, "nada": 1, "l_elbow": "abc", "r_elbow": 42.26}, ms=-5, ease="inout")
    assert cmd == {"cmd": "pose", "joints": {"head_yaw": 60.0, "r_elbow": 42.3}, "ms": 0, "ease": "inout"}
    seq = make("seq", name="x", keys=[{"t": 300, "joints": {"ears": 10}}, {"t": 0, "joints": {"ears": -50}}], loop=1)
    assert [k["t"] for k in seq["keys"]] == [0, 300] and seq["keys"][0]["joints"]["ears"] == -30.0
    look = make("look", yaw=-200, pitch=12)
    assert look["yaw"] == -60.0 and look["pitch"] == 12.0
    assert parse_line(encode(cmd)) == cmd and parse_line(b"lixo") is None and parse_line("[1,2]") is None
    with pytest.raises(ValueError):
        make("voar")
    assert len(JOINT_ORDER) == 16 and [JOINTS[j].channel for j in JOINT_ORDER] == list(range(16))  # um PCA9685 inteiro


def test_controller_moves_like_servos_and_layers():
    t0 = 1000.0
    c = ServoController(now=t0, seed=1)
    c.handle({"cmd": "idle", "on": False}, now=t0)
    c.step(t0)
    assert c.pose()["head_yaw"] == 0.0 and c.drain_events()[0]["ev"] == "hello"
    # alvo longe: não teleporta — respeita a velocidade máxima do servo
    c.handle({"cmd": "pose", "joints": {"head_yaw": 60}, "ms": 0}, now=t0)
    c.step(t0 + 0.05)
    p = c.pose()["head_yaw"]
    assert 0 < p <= JOINTS["head_yaw"].vmax * 0.05 + 0.1
    for i in range(1, 40):
        c.step(t0 + 0.05 + i * 0.033)
    assert abs(c.pose()["head_yaw"] - 60) < 1.0
    # tween com easing: no meio do caminho está no meio
    c.handle({"cmd": "base", "joints": {"head_yaw": 0}, "ms": 1000}, now=t0 + 2)
    for i in range(16):
        c.step(t0 + 2 + i * 0.033)
    mid = c.pose()["head_yaw"]
    assert 20 < mid < 50
    for i in range(16, 60):
        c.step(t0 + 2 + i * 0.033)
    assert abs(c.pose()["head_yaw"]) < 1.0
    # gesto em keyframes sobre a base, com soltura, e evento de fim
    c.handle(make("seq", name="acenar", keys=GESTURES["acenar"]["keys"]) | {"release_ms": 450}, now=t0 + 5)
    elbow = []
    t = t0 + 5
    while t < t0 + 5 + gesture_duration_ms("acenar") / 1000 + 0.3:
        c.step(t)
        elbow.append(c.pose()["r_elbow"])
        t += 0.033
    assert max(elbow) > 95 and min(elbow[10:]) < 70  # balançou
    assert abs(elbow[-1] - NEUTRAL["r_elbow"]) < 2.0  # voltou para a base
    assert {"ev": "seq_done", "name": "acenar"} in c.drain_events() and c.seq is None
    # fala: a cabeça marca o ritmo; parada: para
    c.handle({"cmd": "talk", "on": True, "level": 0.8}, now=t)
    heads = []
    for i in range(45):
        c.step(t + i * 0.033)
        heads.append(c.pose()["head_pitch"])
    assert max(heads) - min(heads) > 3.0
    c.handle({"cmd": "talk", "on": False}, now=t + 2)
    for i in range(60):
        c.step(t + 2 + i * 0.033)
    assert c.status()["level"] < 0.05
    # olhar soma sobre a base; stop congela; home volta ao neutro; ping responde
    c.handle({"cmd": "look", "yaw": -20, "pitch": 5, "ms": 100}, now=t + 4)
    for i in range(20):
        c.step(t + 4 + i * 0.033)
    assert c.pose()["head_yaw"] < -15
    assert c.handle({"cmd": "stop"}, now=t + 5)["ok"] and c.look == {} and not c.talk_on
    assert c.handle({"cmd": "ping"}, now=t + 5)["fw"].startswith("bip-body")
    c.handle({"cmd": "home", "ms": 200}, now=t + 5)
    for i in range(40):
        c.step(t + 5 + i * 0.033)
    assert all(abs(c.pose()[j] - NEUTRAL[j]) < 1.5 for j in JOINT_ORDER)
    assert c.handle({"cmd": "xyz"}, now=t)["ok"] is False


def test_emotion_poses_are_distinct_and_scaled():
    feliz, triste = emotion_pose("feliz", 1.0), emotion_pose("triste", 1.0)
    assert feliz["head_pitch"] < 0 < triste["head_pitch"] and feliz["ears"] > 0 > triste["ears"]
    half = emotion_pose("triste", 0.5)
    assert NEUTRAL["head_pitch"] < half["head_pitch"] < triste["head_pitch"]
    for name in ("irritado", "ironico", "confuso", "envergonhado", "pensativo", "surpreso", "animado", "carinhoso", "sono"):
        pose = emotion_pose(name, 1.0)
        assert pose != emotion_pose("neutro", 1.0)
        for j, v in pose.items():
            assert JOINTS[j].lo <= v <= JOINTS[j].hi, (name, j, v)
    for name, g in GESTURES.items():  # todos os keyframes dentro dos limites mecânicos e com duração
        assert gesture_duration_ms(name) > 500
        for k in g["keys"]:
            for j, v in k["joints"].items():
                assert JOINTS[j].lo <= v <= JOINTS[j].hi, (name, j, v)


def test_choreography_from_text_directions_and_reactions():
    assert split_stage_directions("*acena* Oi Leo! (coçando a cabeça) hmm (isso é um parêntese normal)") == ("Oi Leo! hmm (isso é um parêntese normal)", ["acenar", "cocar_cabeca"])
    assert gestures_from_text("Parabéns, Leo! Que demais!")[0][0] == "comemorar"
    assert gestures_from_text("Não sei não, sei lá.")[0][0] == "dar_de_ombros"
    assert gestures_from_text("hahaha que engraçado")[0][0] == "rir"
    assert gestures_from_text("Olha ali aquele passarinho")[0][0] == "apontar"
    assert gestures_from_text("Tudo bem com você?")[0][0] == "inclinar"
    assert gestures_from_text("Que ridículo, Léo!") == []  # 'ri' em 'ridículo' não é risada
    plan = plan_reply("*acena* Oi Leo, tudo bem? Parabéns pela vaga!", "feliz", intensity=0.9, reactions=["elogio"])
    names = [n for _, n, _ in plan.gestures]
    assert names[0] == "orgulho" and "acenar" in names and len(names) <= 2 and plan.text.startswith("Oi Leo")
    assert plan.speech_s > 1.5 and 0 < plan.energy <= 1.0 and plan.base["ears"] > 0
    sad = plan_reply("Tchau, Leo…", "triste", intensity=0.8)
    assert sad.gestures and sad.gestures[0][2] < 0.7  # acena mais devagar quando triste


def test_body_hub_schedules_gestures_talks_and_looks():
    b = Body()
    t0 = time.time()
    plan = b.perform("Oi Leo! haha que engraçado", "feliz", intensity=0.9)
    assert [n for _, n, _ in plan.gestures] == ["acenar", "rir"] and b.emotion == "feliz"
    lines = [e["line"] for e in b.log]
    assert any('"cmd":"base"' in ln for ln in lines) and not any('"cmd":"seq"' in ln for ln in lines)  # gestos só quando chegar a hora
    poses = []
    for i in range(130):
        poses.append(b.tick(t0 + i * 0.033, mode="speaking", level=0.7, face=(0.5, -0.2)))
    lines = [e["line"] for e in b.log]
    assert sum('"name":"acenar"' in ln for ln in lines) == 1 and sum('"name":"rir"' in ln for ln in lines) == 1
    assert max(p["r_elbow"] for p in poses) > 80 and max(p["head_pitch"] for p in poses) - min(p["head_pitch"] for p in poses) > 4
    assert b._look[0] < -10  # olhou para a direita da imagem (gira a cabeça)
    assert b.mirror.controller.talk_on and b.telemetry()["talk"]
    b.tick(t0 + 5, mode="idle", level=0.0)
    assert not b.mirror.controller.talk_on
    # reação a um evento emocional e comandos diretos
    assert b.react("insulto") > 0 and b.current_gesture == "encolher"
    assert b.gesture("nao-existe") == 0
    b.home()
    assert b.log[-1]["cmd"]["cmd"] == "home"
    d = b.to_dict()
    assert len(d["joints"]) == 16 and len(d["gestures"]) == len(GESTURES) and d["driver"]["driver"] == "sim" and d["plan"]["emotion"] == "feliz"


def test_drivers_build_and_tcp_reconnects_quietly(settings):
    d, msg = build_body_driver(settings)
    assert isinstance(d, SimBodyDriver) and "emulador" in msg
    settings.body_driver = "off"
    assert build_body_driver(settings) == (None, "corpo desligado")
    settings.body_driver = "tcp"
    settings.body_tcp_host, settings.body_tcp_port = "127.0.0.1", 1  # porta fechada: não conecta, não levanta
    d, msg = build_body_driver(settings)
    assert isinstance(d, TcpBodyDriver) and not d.connected and "reconecta" in msg
    assert d.send(make("ping")) is None and d.pose() is None
    d._on_line(json.dumps({"ev": "pose", "joints": {"head_yaw": 12}}).encode())
    d._on_line(b'{"ev":"seq_done","name":"acenar"}')
    assert d.pose()["head_yaw"] == 12 and d.events()[0]["name"] == "acenar"
    d.close()
    # com hardware, o Body espelha para o emulador e usa a telemetria do hardware na pose
    body = Body(d)
    body.express("feliz", 0.8)
    d._on_line(json.dumps({"ev": "pose", "joints": {"head_yaw": 33}}).encode())
    assert body.pose()["head_yaw"] == 33 and body.mirror.sent >= 1
    settings.body_driver = "serial"
    settings.body_serial_port = None
    d, msg = build_body_driver(settings)
    assert isinstance(d, SimBodyDriver) and "ROBO_BODY_SERIAL_PORT" in msg


def test_agent_strips_stage_directions_and_hints_the_body(settings, store, embedder):
    local = FakeChatClient(responder=lambda m, t, j: "[feliz] *acena* Oi, Leo! (dá de ombros) Não sei se vai chover." if not j else '{"fatos": []}')
    agent = _agent(settings, store, embedder, local)
    reply = agent.respond("oi Bip")
    assert reply.text == "Oi, Leo! Não sei se vai chover." and reply.gestures == ["acenar", "dar_de_ombros"] and reply.emotion == "feliz"
    sys = agent.local.calls[-1]["messages"][0]["content"]
    assert "*acena*" in sys and "Você tem um corpo" in sys
    assert agent.store.recent_episodes(agent.session_id, 2)[-1].text == "Oi, Leo! Não sei se vai chover."  # a memória guarda só a fala
    settings.body_enabled = False
    agent.respond("e aí")
    assert "Você tem um corpo" not in agent.local.calls[-1]["messages"][0]["content"]


def test_window_draws_the_body(settings):
    pytest.importorskip("cv2")
    from brain.sim.face_window import FaceRenderer, FaceState

    fr = FaceRenderer("Bip", scale=0.5)
    b = Body()
    b.perform("*comemora* Oba!", "animado", intensity=1.0)
    st = FaceState(debug=True, show_camera=True, emotion="animado", mode="speaking", level=0.6, status=["x"], present=["Leo"])
    frame = np.full((240, 320, 3), 80, dtype=np.uint8)
    t0 = time.time()
    imgs = []
    for i in range(30):
        st.body_pose = b.tick(t0 + i * 0.05, mode="speaking", level=0.6)
        st.body_info = {"gesture": b.current_gesture, "last_cmd": b.log[-1]["line"]}
        imgs.append(fr.render(st, frame, [], now=t0 + i * 0.05))
    assert imgs[-1].shape == (270, 480, 3)
    assert np.abs(imgs[-1].astype(int) - imgs[0].astype(int)).mean() > 0.5  # o corpo se mexeu entre os quadros
    st.show_body = False  # tecla b: só o rosto, como antes
    face_only = fr.render(st, frame, [], now=t0 + 2)
    assert face_only.shape == imgs[-1].shape and np.abs(face_only.astype(int) - imgs[-1].astype(int)).mean() > 1.0
