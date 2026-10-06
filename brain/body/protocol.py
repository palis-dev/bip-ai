"""Protocolo do corpo: o contrato entre o cérebro e o módulo de servos (ESP8266/ESP32 + PCA9685).

Mensagens JSON, uma por linha (`\\n`), nos dois sentidos — por serial (115200) ou TCP (porta 8266).
O simulador emula o firmware (`controller.ServoController`) com exatamente este protocolo, então a
coreografia que você vê na janela é a que o hardware vai receber.

Cérebro → corpo
    {"cmd":"pose","joints":{"head_yaw":20,"l_shoulder":90},"ms":400,"ease":"inout"}   alvos (graus) e duração
    {"cmd":"seq","name":"acenar","keys":[{"t":0,"joints":{...}},{"t":350,"joints":{...}}],"loop":0}  gesto em keyframes (t em ms)
    {"cmd":"base","joints":{...},"ms":600}        postura de fundo (emoção) — gestos e fala são somados a ela
    {"cmd":"talk","on":true,"level":0.6}           fala: cabeça e braços marcam o ritmo (level 0..1 = volume do áudio)
    {"cmd":"idle","on":true}                       respiração/micro-movimentos quando parado
    {"cmd":"look","yaw":-15,"pitch":5,"ms":300}    olhar para alguém (sobre a postura de fundo)
    {"cmd":"stop"}                                 congela onde está (cancela gestos e fala)
    {"cmd":"home","ms":800}                        postura neutra
    {"cmd":"ping"}

Corpo → cérebro
    {"ok":true,"cmd":"pose"}                       confirmação
    {"ev":"pose","joints":{...},"t":123456}        telemetria periódica (ângulos reais)
    {"ev":"seq_done","name":"acenar"}
    {"ev":"hello","fw":"bip-body/0.1","servos":16}

16 canais (um PCA9685 inteiro). Ângulos em graus no referencial do robô, 0 = postura neutra.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

__all__ = ["JOINTS", "JOINT_ORDER", "Joint", "clamp_joints", "make", "parse_line", "encode"]


@dataclass(frozen=True)
class Joint:
    name: str
    channel: int
    lo: float
    hi: float
    vmax: float  # graus/s (limite realista de um micro servo com carga)
    label: str
    group: str  # cabeça | tronco | braço esq | braço dir | perna esq | perna dir | orelhas


JOINTS: dict[str, Joint] = {j.name: j for j in [
    Joint("head_yaw", 0, -60, 60, 240, "cabeça: girar", "cabeça"),
    Joint("head_pitch", 1, -30, 30, 200, "cabeça: inclinar", "cabeça"),
    Joint("head_roll", 2, -25, 25, 200, "cabeça: pender", "cabeça"),
    Joint("torso_yaw", 3, -30, 30, 120, "tronco: girar", "tronco"),
    Joint("torso_pitch", 4, -15, 25, 100, "tronco: inclinar", "tronco"),
    Joint("l_shoulder", 5, -20, 170, 300, "ombro esq: levantar", "braço esq"),
    Joint("l_shoulder_fwd", 6, -30, 120, 300, "ombro esq: à frente", "braço esq"),
    Joint("l_elbow", 7, 0, 135, 360, "cotovelo esq", "braço esq"),
    Joint("r_shoulder", 8, -20, 170, 300, "ombro dir: levantar", "braço dir"),
    Joint("r_shoulder_fwd", 9, -30, 120, 300, "ombro dir: à frente", "braço dir"),
    Joint("r_elbow", 10, 0, 135, 360, "cotovelo dir", "braço dir"),
    Joint("l_hip", 11, -20, 45, 160, "quadril esq", "perna esq"),
    Joint("l_knee", 12, 0, 70, 220, "joelho esq", "perna esq"),
    Joint("r_hip", 13, -20, 45, 160, "quadril dir", "perna dir"),
    Joint("r_knee", 14, 0, 70, 220, "joelho dir", "perna dir"),
    Joint("ears", 15, -30, 30, 400, "orelhas/antenas", "orelhas"),
]}
JOINT_ORDER: tuple[str, ...] = tuple(JOINTS)
EASES = ("linear", "in", "out", "inout", "bounce")


def clamp_joints(joints: dict) -> dict[str, float]:
    """Mantém só juntas conhecidas, dentro dos limites mecânicos."""
    out: dict[str, float] = {}
    for k, v in (joints or {}).items():
        j = JOINTS.get(k)
        if j is None:
            continue
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        out[k] = round(max(j.lo, min(j.hi, f)), 1)
    return out


def make(cmd: str, **kw) -> dict:
    """Monta um comando válido (valida juntas e campos)."""
    msg: dict = {"cmd": cmd}
    if cmd in ("pose", "base"):
        msg["joints"] = clamp_joints(kw.get("joints", {}))
        msg["ms"] = int(max(0, kw.get("ms", 400)))
        if kw.get("ease") in EASES:
            msg["ease"] = kw["ease"]
    elif cmd == "seq":
        msg["name"] = str(kw.get("name", "gesto"))
        keys = []
        for k in kw.get("keys", []):
            keys.append({"t": int(max(0, k.get("t", 0))), "joints": clamp_joints(k.get("joints", {})), **({"ease": k["ease"]} if k.get("ease") in EASES else {})})
        msg["keys"] = sorted(keys, key=lambda k: k["t"])
        msg["loop"] = int(kw.get("loop", 0))
        if "scale" in kw:
            msg["scale"] = float(max(0.0, min(1.5, kw["scale"])))
    elif cmd == "talk":
        msg["on"] = bool(kw.get("on", True))
        msg["level"] = float(max(0.0, min(1.0, kw.get("level", 0.5))))
    elif cmd == "idle":
        msg["on"] = bool(kw.get("on", True))
    elif cmd == "look":
        hy, hp = JOINTS["head_yaw"], JOINTS["head_pitch"]
        msg["yaw"] = float(max(hy.lo, min(hy.hi, kw.get("yaw", 0.0))))
        msg["pitch"] = float(max(hp.lo, min(hp.hi, kw.get("pitch", 0.0))))
        msg["ms"] = int(max(0, kw.get("ms", 300)))
    elif cmd in ("stop", "ping"):
        pass
    elif cmd == "home":
        msg["ms"] = int(max(0, kw.get("ms", 800)))
    else:
        raise ValueError(f"comando desconhecido: {cmd}")
    return msg


def encode(msg: dict) -> bytes:
    return (json.dumps(msg, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def parse_line(line: bytes | str) -> dict | None:
    try:
        text = line.decode("utf-8", "ignore") if isinstance(line, bytes) else line
        data = json.loads(text.strip() or "null")
        return data if isinstance(data, dict) else None
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
