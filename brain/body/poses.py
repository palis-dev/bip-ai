"""Biblioteca de posturas e gestos (ângulos em graus, referencial do robô; 0 = neutro).

Posturas de emoção são *deltas* sobre o neutro, escaladas pela intensidade (0..1). Gestos são
keyframes (t em ms) com alvos absolutos para as juntas listadas; o controlador interpola, soma a
postura de fundo das juntas não listadas e devolve tudo à postura de fundo em `release_ms`.
Os nomes são os que o cérebro usa (`*acena*`, ferramenta `gesto`, botões do painel).
"""

from __future__ import annotations

NEUTRAL: dict[str, float] = {
    "head_yaw": 0, "head_pitch": 0, "head_roll": 0, "torso_yaw": 0, "torso_pitch": 2,
    "l_shoulder": 8, "l_shoulder_fwd": 0, "l_elbow": 12, "r_shoulder": 8, "r_shoulder_fwd": 0, "r_elbow": 12,
    "l_hip": 0, "l_knee": 0, "r_hip": 0, "r_knee": 0, "ears": 0,
}

# deltas sobre o neutro (intensidade 1.0)
EMOTION_POSES: dict[str, dict[str, float]] = {
    "neutro": {},
    "feliz": {"head_pitch": -6, "ears": 12, "l_shoulder": 10, "r_shoulder": 10, "l_elbow": 14, "r_elbow": 14, "torso_pitch": -2},
    "animado": {"head_pitch": -10, "ears": 25, "l_shoulder": 52, "r_shoulder": 52, "l_elbow": 50, "r_elbow": 50, "l_knee": 8, "r_knee": 8, "torso_pitch": -4},
    "carinhoso": {"head_roll": 10, "head_pitch": 4, "l_shoulder": 32, "r_shoulder": 32, "l_shoulder_fwd": 50, "r_shoulder_fwd": 50, "l_elbow": 45, "r_elbow": 45, "ears": 10},
    "curioso": {"head_roll": 15, "head_pitch": -4, "torso_pitch": 8, "ears": 20, "r_shoulder": 12},
    "surpreso": {"head_pitch": -14, "torso_pitch": -10, "l_shoulder": 52, "r_shoulder": 52, "l_elbow": 60, "r_elbow": 60, "ears": 30},
    "triste": {"head_pitch": 22, "torso_pitch": 10, "l_shoulder": -14, "r_shoulder": -14, "l_elbow": -6, "r_elbow": -6, "ears": -25, "l_knee": 8, "r_knee": 8},
    "sono": {"head_pitch": 26, "head_roll": 12, "torso_pitch": 12, "ears": -30, "l_shoulder": -8, "r_shoulder": -8, "l_knee": 6, "r_knee": 6},
    "pensativo": {"head_roll": -10, "head_pitch": -6, "r_shoulder": 38, "r_shoulder_fwd": 95, "r_elbow": 115, "torso_yaw": -5, "ears": 5},
    "irritado": {"head_pitch": 8, "torso_pitch": 10, "l_shoulder": 14, "r_shoulder": 14, "l_shoulder_fwd": 95, "r_shoulder_fwd": 95, "l_elbow": 95, "r_elbow": 95, "ears": -15},
    "ironico": {"head_roll": -14, "head_yaw": 10, "r_shoulder": 24, "r_shoulder_fwd": 20, "r_elbow": 85, "ears": -10, "torso_pitch": -3},
    "confuso": {"head_roll": 18, "head_pitch": -2, "l_shoulder": 142, "l_shoulder_fwd": 30, "l_elbow": 110, "r_shoulder": 28, "r_elbow": 30, "ears": 20},
    "envergonhado": {"head_pitch": 14, "head_yaw": -18, "torso_yaw": -8, "l_shoulder": 28, "r_shoulder": 28, "l_shoulder_fwd": 70, "r_shoulder_fwd": 70, "l_elbow": 110, "r_elbow": 110, "ears": -10},
    "ouvindo": {"head_roll": 6, "head_pitch": -3, "torso_pitch": 5, "ears": 15},
    # alarme (alguém segurando a porta/cerca): cabeça erguida, orelhas em pé, braços prontos — vigia, não bravo
    "alerta": {"head_pitch": -12, "torso_pitch": -6, "ears": 38, "l_shoulder": 34, "r_shoulder": 34, "l_shoulder_fwd": 25, "r_shoulder_fwd": 25,
               "l_elbow": 48, "r_elbow": 48},
}

# gestos: lista de keyframes {"t": ms, "joints": {...}} (alvos absolutos) + release_ms
GESTURES: dict[str, dict] = {
    "acenar": {"label": "acenar", "release_ms": 450, "keys": [
        {"t": 0, "joints": {"r_shoulder": 150, "r_shoulder_fwd": 15, "r_elbow": 90, "head_roll": 6}},
        {"t": 280, "joints": {"r_elbow": 55}}, {"t": 520, "joints": {"r_elbow": 115}}, {"t": 760, "joints": {"r_elbow": 55}}, {"t": 1000, "joints": {"r_elbow": 110}},
        {"t": 1300, "joints": {"r_shoulder": 150, "r_elbow": 85, "head_roll": 0}}]},
    "abraco": {"label": "abraçar", "release_ms": 600, "keys": [
        {"t": 0, "joints": {"l_shoulder": 70, "r_shoulder": 70, "l_shoulder_fwd": 75, "r_shoulder_fwd": 75, "l_elbow": 60, "r_elbow": 60, "head_roll": 8, "torso_pitch": 6}},
        {"t": 600, "joints": {"l_shoulder": 55, "r_shoulder": 55, "l_shoulder_fwd": 100, "r_shoulder_fwd": 100, "l_elbow": 95, "r_elbow": 95}},
        {"t": 1500, "joints": {"l_shoulder": 55, "r_shoulder": 55, "l_elbow": 95, "r_elbow": 95}}]},
    "comemorar": {"label": "comemorar", "release_ms": 500, "keys": [
        {"t": 0, "joints": {"l_shoulder": 165, "r_shoulder": 165, "l_elbow": 20, "r_elbow": 20, "head_pitch": -12, "ears": 30, "l_knee": 24, "r_knee": 24}},
        {"t": 260, "joints": {"l_knee": 0, "r_knee": 0, "l_elbow": 45, "r_elbow": 45}},
        {"t": 520, "joints": {"l_knee": 24, "r_knee": 24, "l_elbow": 15, "r_elbow": 15}},
        {"t": 780, "joints": {"l_knee": 0, "r_knee": 0, "l_elbow": 40, "r_elbow": 40}},
        {"t": 1100, "joints": {"l_shoulder": 160, "r_shoulder": 160, "l_knee": 6, "r_knee": 6}}]},
    "cocar_cabeca": {"label": "coçar a cabeça", "release_ms": 500, "keys": [
        {"t": 0, "joints": {"l_shoulder": 155, "l_shoulder_fwd": 30, "l_elbow": 125, "head_roll": 12, "head_yaw": 8, "ears": 15}},
        {"t": 350, "joints": {"l_elbow": 110}}, {"t": 600, "joints": {"l_elbow": 132}}, {"t": 850, "joints": {"l_elbow": 110}}, {"t": 1100, "joints": {"l_elbow": 128}},
        {"t": 1400, "joints": {"l_elbow": 120, "head_roll": 8}}]},
    "dar_de_ombros": {"label": "dar de ombros", "release_ms": 500, "keys": [
        {"t": 0, "joints": {"l_shoulder": 42, "r_shoulder": 42, "l_shoulder_fwd": 25, "r_shoulder_fwd": 25, "l_elbow": 85, "r_elbow": 85, "head_roll": 12, "ears": 22, "torso_pitch": -2}},
        {"t": 900, "joints": {"l_shoulder": 42, "r_shoulder": 42, "head_roll": 10}}]},
    "apontar": {"label": "apontar", "release_ms": 450, "keys": [
        {"t": 0, "joints": {"r_shoulder": 85, "r_shoulder_fwd": 70, "r_elbow": 40, "torso_yaw": -6, "head_yaw": -8}},
        {"t": 300, "joints": {"r_elbow": 4, "r_shoulder": 90}},
        {"t": 1000, "joints": {"r_elbow": 6, "r_shoulder": 88}}]},
    "negar": {"label": "negar com a cabeça", "release_ms": 300, "keys": [
        {"t": 0, "joints": {"head_yaw": -22}}, {"t": 260, "joints": {"head_yaw": 22}}, {"t": 520, "joints": {"head_yaw": -16}},
        {"t": 760, "joints": {"head_yaw": 12}}, {"t": 980, "joints": {"head_yaw": 0}}]},
    "concordar": {"label": "concordar", "release_ms": 300, "keys": [
        {"t": 0, "joints": {"head_pitch": 14}}, {"t": 260, "joints": {"head_pitch": -4}}, {"t": 520, "joints": {"head_pitch": 12}}, {"t": 800, "joints": {"head_pitch": 0}}]},
    "encolher": {"label": "se encolher", "release_ms": 700, "keys": [
        {"t": 0, "joints": {"torso_pitch": -12, "head_pitch": 10, "l_shoulder": 50, "r_shoulder": 50, "l_shoulder_fwd": 60, "r_shoulder_fwd": 60, "l_elbow": 120, "r_elbow": 120, "l_knee": 20, "r_knee": 20, "ears": -25}},
        {"t": 1100, "joints": {"torso_pitch": -10, "l_knee": 16, "r_knee": 16}}]},
    "rir": {"label": "rir", "release_ms": 450, "keys": [
        {"t": 0, "joints": {"head_pitch": -12, "torso_pitch": -6, "ears": 25, "l_knee": 10, "r_knee": 4, "l_shoulder": 30, "r_shoulder": 30, "l_elbow": 50, "r_elbow": 50}},
        {"t": 220, "joints": {"head_pitch": 6, "torso_pitch": 6, "l_knee": 4, "r_knee": 10}},
        {"t": 440, "joints": {"head_pitch": -10, "torso_pitch": -4, "l_knee": 10, "r_knee": 4}},
        {"t": 660, "joints": {"head_pitch": 5, "torso_pitch": 5, "l_knee": 4, "r_knee": 10}},
        {"t": 880, "joints": {"head_pitch": -8, "torso_pitch": -3, "l_knee": 8, "r_knee": 5}},
        {"t": 1200, "joints": {"head_pitch": 0, "torso_pitch": 2, "l_knee": 2, "r_knee": 2}}]},
    "dancar": {"label": "dançar", "release_ms": 500, "loop": 1, "keys": [
        {"t": 0, "joints": {"torso_yaw": -15, "head_roll": -10, "l_shoulder": 95, "r_shoulder": 30, "l_elbow": 95, "r_elbow": 40, "l_knee": 22, "r_knee": 4, "ears": 20}},
        {"t": 400, "joints": {"torso_yaw": 15, "head_roll": 10, "l_shoulder": 30, "r_shoulder": 95, "l_elbow": 40, "r_elbow": 95, "l_knee": 4, "r_knee": 22, "ears": -20}},
        {"t": 800, "joints": {"torso_yaw": -15, "head_roll": -10, "l_shoulder": 95, "r_shoulder": 30, "l_elbow": 95, "r_elbow": 40, "l_knee": 22, "r_knee": 4, "ears": 20}},
        {"t": 1200, "joints": {"torso_yaw": 15, "head_roll": 10, "l_shoulder": 30, "r_shoulder": 95, "l_elbow": 40, "r_elbow": 95, "l_knee": 4, "r_knee": 22, "ears": -20}}]},
    "bocejar": {"label": "bocejar", "release_ms": 700, "keys": [
        {"t": 0, "joints": {"head_pitch": -8, "r_shoulder": 110, "r_shoulder_fwd": 90, "r_elbow": 130, "ears": -20, "torso_pitch": -4}},
        {"t": 900, "joints": {"head_pitch": 12, "torso_pitch": 6}},
        {"t": 1600, "joints": {"head_pitch": 10, "r_elbow": 125}}]},
    "cumprimentar": {"label": "fazer uma reverência", "release_ms": 600, "keys": [
        {"t": 0, "joints": {"torso_pitch": 20, "head_pitch": 12, "l_shoulder": 4, "r_shoulder": 4}},
        {"t": 800, "joints": {"torso_pitch": 20, "head_pitch": 12}}]},
    "orgulho": {"label": "estufar o peito", "release_ms": 600, "keys": [
        {"t": 0, "joints": {"torso_pitch": -8, "head_pitch": -10, "l_shoulder": 20, "r_shoulder": 20, "l_elbow": 10, "r_elbow": 10, "ears": 22}},
        {"t": 1000, "joints": {"torso_pitch": -7, "head_pitch": -8}}]},
    "maos_na_cintura": {"label": "mãos na cintura", "release_ms": 500, "keys": [
        {"t": 0, "joints": {"l_shoulder": 35, "r_shoulder": 35, "l_shoulder_fwd": 90, "r_shoulder_fwd": 90, "l_elbow": 100, "r_elbow": 100, "torso_pitch": -4}},
        {"t": 1000, "joints": {"l_elbow": 100, "r_elbow": 100}}]},
    "olhar_em_volta": {"label": "olhar em volta", "release_ms": 400, "keys": [
        {"t": 0, "joints": {"head_yaw": -35, "head_pitch": -4, "torso_yaw": -8}}, {"t": 700, "joints": {"head_yaw": 35, "torso_yaw": 8}}, {"t": 1300, "joints": {"head_yaw": 0, "torso_yaw": 0}}]},
    "inclinar": {"label": "inclinar a cabeça", "release_ms": 500, "keys": [
        {"t": 0, "joints": {"head_roll": 16, "ears": 15, "head_pitch": -3}}, {"t": 700, "joints": {"head_roll": 14}}]},
}

# reações a eventos emocionais (o que a pessoa fez com o robô) → gesto e escala
REACTIONS: dict[str, tuple[str, float]] = {
    "insulto": ("encolher", 0.9), "grito": ("encolher", 0.8), "elogio": ("orgulho", 0.9), "piada": ("rir", 0.9), "desculpa": ("concordar", 0.7),
    "imitacao": ("rir", 1.0), "carinho": ("abraco", 0.6), "confusao": ("cocar_cabeca", 0.8), "ignorado": ("dar_de_ombros", 0.7),
}


def gesture_duration_ms(name: str) -> int:
    g = GESTURES.get(name)
    if not g or not g["keys"]:
        return 0
    loops = int(g.get("loop", 0)) + 1
    return g["keys"][-1]["t"] * loops + int(g.get("release_ms", 400))
