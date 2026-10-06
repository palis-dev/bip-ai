"""Fusão dos sentidos: o que o robô vê, ouve e percebe — e quando as coisas não batem.

Uma pessoa não acredita em tudo que ouve: se vê o Leo sozinho na frente, com a boca mexendo, e ouve
uma "voz de outra pessoa", conclui que o Leo está fazendo uma voz — e ri. Este módulo monta esse
quadro a cada turno (`SensePicture`) e detecta incongruências:

  imitacao          câmera mostra UMA pessoa conhecida (sem desconhecidos), a voz não bate com a voz
                    normal dela (que o robô já conhece bem) e, quando há câmera, a boca dela se mexe
  identidade_falsa  alguém diz "sou a Larissa" mas o rosto na câmera é do Leo (e a voz também)
  contradicao       o que foi dito contradiz o que se vê ("estou sozinho" com duas pessoas no quadro;
                    "estou ótimo" com voz de choro)

O quadro vira a seção "## Seus sentidos" do prompt (com a conclusão e como reagir, sem levar a sério a
identidade falsa) e alimenta as emoções do robô (diversão na primeira vez, irritação quando insiste).
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from brain.memory.models import Entity
from brain.memory.store import fold_text

if TYPE_CHECKING:  # pragma: no cover
    from brain.core.agent import Agent

TTL_S = 120.0
MOUTH_MOVING = 6.0  # média da diferença de pixels na região da boca (0-255) acima da qual a boca está se mexendo


@dataclass
class Incongruence:
    kind: str  # imitacao | identidade_falsa | contradicao
    text: str
    confidence: float
    entity_id: int | None = None
    ts: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return {"kind": self.kind, "text": self.text, "confidence": round(self.confidence, 2), "entity_id": self.entity_id, "ts": self.ts}


@dataclass
class SensePicture:
    seen: list[str] = field(default_factory=list)
    unknown_faces: int = 0
    heard: str = ""
    mouth: str = ""  # "a boca do Leo está se mexendo" / "" quando não dá para saber
    incongruences: list[Incongruence] = field(default_factory=list)
    ts: float = 0.0

    def fresh(self, now: float | None = None) -> bool:
        return self.ts > 0 and ((now or time.time()) - self.ts) <= TTL_S

    def to_dict(self) -> dict:
        return {"seen": self.seen, "unknown_faces": self.unknown_faces, "heard": self.heard, "mouth": self.mouth,
                "incongruences": [i.to_dict() for i in self.incongruences], "ts": self.ts}

    def block(self) -> str:
        """Seção 'Seus sentidos' do prompt (vazia quando não há nada além do óbvio)."""
        if not self.incongruences:
            return ""
        lines = []
        if self.seen or self.unknown_faces:
            seen = ", ".join(self.seen) + (f" e {self.unknown_faces} rosto(s) desconhecido(s)" if self.unknown_faces else "")
            lines.append(f"- Você vê: {seen or 'ninguém'}.")
        if self.heard:
            lines.append(f"- Você ouve: {self.heard}.")
        if self.mouth:
            lines.append(f"- {self.mouth}.")
        for inc in self.incongruences:
            if inc.kind == "imitacao":
                lines.append(f"- Conclusão: {inc.text} Reaja como uma pessoa reagiria — ria, chame pelo nome de verdade, mande parar de brincadeira "
                             "— e NÃO trate a 'nova voz' como outra pessoa.")
            elif inc.kind == "identidade_falsa":
                lines.append(f"- Conclusão: {inc.text} Não cadastre nem aceite a identidade falsa; responda com humor ou estranhamento, do seu jeito.")
            else:
                lines.append(f"- Estranho: {inc.text} Pode comentar que não bateu, com naturalidade.")
        return "\n".join(lines)


class Senses:
    def __init__(self, agent: "Agent") -> None:
        self.agent = agent
        self.picture = SensePicture()
        self.mouth_motion: tuple[float, float] | None = None  # (média da diferença na boca do maior rosto, quando)
        self.history: list[Incongruence] = []

    # ---------------------------------------------------------------- entradas
    def set_mouth_motion(self, value: float, now: float | None = None) -> None:
        self.mouth_motion = (float(value), now or time.time())

    def mouth_moving(self, now: float | None = None) -> bool | None:
        """True/False quando há leitura recente da boca do rosto visível; None quando não dá para saber."""
        if self.mouth_motion is None or (now or time.time()) - self.mouth_motion[1] > 6.0:
            return None
        return self.mouth_motion[0] >= MOUTH_MOVING

    def on_voice_turn(self, match, camera_known: list[Entity], camera_unknown: int, *, score_for_seen: float | None, samples_for_seen: int,
                      threshold: float, now: float | None = None) -> Incongruence | None:
        """Chamado pelo reconhecimento de voz no fim de cada turno. Decide se é uma imitação."""
        now = now or time.time()
        pic = SensePicture(seen=[e.label for e in camera_known], unknown_faces=camera_unknown, heard=match.describe(), ts=now)
        inc: Incongruence | None = None
        alone = len(camera_known) == 1 and camera_unknown == 0
        if alone and score_for_seen is not None:
            who = camera_known[0]
            mouth = self.mouth_moving(now)
            if mouth is True:
                pic.mouth = f"a boca de {who.name} está se mexendo enquanto a voz sai"
            elif mouth is False:
                pic.mouth = f"a boca de {who.name} está parada"
            voice_is_not_theirs = score_for_seen < threshold - 0.1 and (match.decision != "conhecido" or match.entity_id != who.id)
            knows_voice = samples_for_seen >= 3
            if voice_is_not_theirs and knows_voice and mouth is not False:
                conf = min(1.0, 0.45 + (threshold - 0.1 - score_for_seen) * 2.0 + (0.25 if mouth is True else 0.0) + (0.1 if samples_for_seen >= 6 else 0.0))
                other = f" (parecida com a de {match.name})" if match.decision in ("conhecido", "incerto") and match.name and match.entity_id != who.id else ""
                poss = "dela" if getattr(who, "gender", None) == "F" else "dele"
                inc = Incongruence("imitacao", f"só {who.name} está na frente{', com a boca se mexendo' if mouth else ''}, mas a voz não é a {poss}{other}: "
                                   f"{who.name} está fazendo uma voz diferente (imitando/brincando).", conf, entity_id=who.id, ts=now)
        if inc is not None:
            pic.incongruences.append(inc)
            self.history.append(inc)
            self.history = self.history[-30:]
        self.picture = pic
        return inc

    def on_claim(self, claimed_name: str, camera_entity: Entity | None, camera_faces: int, voice_entity: Entity | None, voice_score: float | None,
                 threshold: float | None, now: float | None = None) -> Incongruence | None:
        """Alguém disse 'sou X'. Se a câmera (um único rosto) reconhece outra pessoa Y — e a voz também é de Y — é brincadeira/teste."""
        now = now or time.time()
        if camera_entity is None or camera_entity.id is None or camera_entity.placeholder or camera_faces != 1:
            return None
        if fold_text(claimed_name) in {fold_text(camera_entity.name), *[fold_text(a) for a in camera_entity.aliases]}:
            return None
        voice_agrees = voice_entity is None or (voice_entity.id == camera_entity.id and (voice_score is None or threshold is None or voice_score >= threshold - 0.1))
        if not voice_agrees:
            return None
        conf = 0.6 + (0.25 if voice_entity is not None else 0.0)
        inc = Incongruence("identidade_falsa", f"o rosto na câmera é de {camera_entity.name}{' e a voz também' if voice_entity is not None else ''}, "
                           f"mas a pessoa disse ser '{claimed_name}'.", conf, entity_id=camera_entity.id, ts=now)
        self.picture = SensePicture(seen=[camera_entity.label], heard=f"'{claimed_name}' se apresentando", incongruences=[inc], ts=now)
        self.history.append(inc)
        self.history = self.history[-30:]
        return inc

    _ALONE_RE = re.compile(r"\b(?:estou|to|tô)\s+sozinh[oa]\b|\bn[aã]o\s+tem\s+ningu[eé]m\s+(?:aqui|comigo)\b", re.IGNORECASE)
    _FINE_RE = re.compile(r"\b(?:estou|to|tô)\s+(?:bem|[oó]tim[oa]|tranquil[oa]|de\s+boa|feliz)\b|\btudo\s+(?:bem|[oó]timo|certo)\s+comigo\b", re.IGNORECASE)

    def on_text(self, text: str, speaker: Entity | None, affect_label: str | None, affect_conf: float, now: float | None = None) -> Incongruence | None:
        """Contradições entre o que a pessoa diz e o que o robô percebe."""
        now = now or time.time()
        inc: Incongruence | None = None
        people = [p for p in self.agent.presence if p.via == "câmera"]
        if self._ALONE_RE.search(text) and len(people) >= 2:
            inc = Incongruence("contradicao", f"{speaker.name if speaker else 'a pessoa'} disse que está sozinho(a), mas você vê {len(people)} pessoas.", 0.7,
                               entity_id=speaker.id if speaker else None, ts=now)
        elif self._FINE_RE.search(text) and affect_label in ("triste", "bravo", "gritando", "ansioso") and affect_conf >= 0.5:
            inc = Incongruence("contradicao", f"{speaker.name if speaker else 'a pessoa'} disse que está bem, mas a voz e as palavras parecem de quem está {affect_label}.",
                               0.6, entity_id=speaker.id if speaker else None, ts=now)
        if inc is not None:
            if not self.picture.fresh(now):
                self.picture = SensePicture(ts=now)
            self.picture.incongruences = [i for i in self.picture.incongruences if i.kind != "contradicao"] + [inc]
            self.picture.ts = now
            self.history.append(inc)
            self.history = self.history[-30:]
        return inc

    # ----------------------------------------------------------------- saídas
    def block(self, now: float | None = None) -> str:
        return self.picture.block() if self.picture.fresh(now) else ""

    def appraisal_notes(self, now: float | None = None, max_age_s: float = 20.0) -> list[str]:
        """Incongruências recentes como notas para a avaliação emocional ('imitacao: ...')."""
        now = now or time.time()
        return [f"{i.kind}: {i.text}" for i in self.picture.incongruences if now - i.ts <= max_age_s] if self.picture.fresh(now) else []

    def to_dict(self) -> dict:
        return {"picture": self.picture.to_dict() if self.picture.fresh() else None, "mouth_motion": self.mouth_motion,
                "history": [i.to_dict() for i in self.history[-10:]]}
