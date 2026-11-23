"""Perfil configurável do robô: voz, humanidade, personalidade e inteligência.

O perfil é editado no painel web e persistido na própria memória (tabela `meta`). Não é decoração:
cada parâmetro muda o comportamento de verdade.

  voz            -> voz da Realtime API (e voz local equivalente no plano B), velocidade da fala
  humanidade     -> quanto o robô soa gente: interjeições, hesitações, humor, emoção na fala e no texto
  personalidade  -> preset + traços (curiosidade, carinho, humor, energia, calma) que viram a descrição
                    da persona no system prompt local, no prompt da nuvem e nas instruções de voz
  inteligência   -> viés do roteador local/nuvem: quanto maior, mais vezes a OpenAI é consultada para decidir
                    (limiar de nuvem mais baixo, multiplicador na heurística, auto-escalação liberada);
                    muito baixo = nunca sai do cérebro local
  verbosidade    -> tamanho das respostas
  instruções     -> texto livre do dono ("fale como um surfista", "nunca use gírias")
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from brain.memory.store import MemoryStore

META_KEY = "profile"

# voz da Realtime API -> descrição e voz pt-BR do macOS equivalente (plano B / Pi usa Piper)
VOICES: dict[str, dict[str, str]] = {
    "marin": {"nome": "Marin", "descricao": "feminina, calorosa e próxima", "genero": "F", "say": "Luciana"},
    "coral": {"nome": "Coral", "descricao": "feminina, animada e expressiva", "genero": "F", "say": "Luciana"},
    "sage": {"nome": "Sage", "descricao": "suave, serena e clara", "genero": "F", "say": "Luciana"},
    "shimmer": {"nome": "Shimmer", "descricao": "feminina, leve e brilhante", "genero": "F", "say": "Joana"},
    "cedar": {"nome": "Cedar", "descricao": "masculina, calma e grave", "genero": "M", "say": "Felipe"},
    "ash": {"nome": "Ash", "descricao": "masculina, firme e amigável", "genero": "M", "say": "Felipe"},
    "echo": {"nome": "Echo", "descricao": "masculina, jovem e direta", "genero": "M", "say": "Felipe"},
    "alloy": {"nome": "Alloy", "descricao": "neutra e versátil", "genero": "N", "say": "Luciana"},
    "verse": {"nome": "Verse", "descricao": "neutra, expressiva e narrativa", "genero": "N", "say": "Luciana"},
    "ballad": {"nome": "Ballad", "descricao": "neutra, macia e melódica", "genero": "N", "say": "Luciana"},
}

TRAITS: tuple[str, ...] = ("curiosidade", "carinho", "humor", "energia", "calma")

PERSONALITIES: dict[str, dict[str, Any]] = {
    "curioso": {"nome": "Curioso", "descricao": "se encanta com tudo, pergunta e adora aprender sobre a família",
                "traits": {"curiosidade": 90, "carinho": 65, "humor": 50, "energia": 65, "calma": 50}},
    "carinhoso": {"nome": "Carinhoso", "descricao": "acolhedor, atento ao que a pessoa sente, elogia e cuida",
                  "traits": {"curiosidade": 55, "carinho": 95, "humor": 40, "energia": 45, "calma": 70}},
    "brincalhao": {"nome": "Brincalhão", "descricao": "leve, faz piada, provoca de brincadeira, nunca é chato",
                   "traits": {"curiosidade": 65, "carinho": 60, "humor": 95, "energia": 80, "calma": 35}},
    "sereno": {"nome": "Sereno", "descricao": "tranquilo, fala pausado, transmite calma e paciência",
               "traits": {"curiosidade": 50, "carinho": 70, "humor": 30, "energia": 25, "calma": 95}},
    "sabio": {"nome": "Sábio", "descricao": "reflexivo, gosta de explicar com clareza e de dar contexto",
              "traits": {"curiosidade": 75, "carinho": 55, "humor": 35, "energia": 40, "calma": 80}},
    "energetico": {"nome": "Energético", "descricao": "animado, torce pela família, celebra cada novidade",
                   "traits": {"curiosidade": 70, "carinho": 65, "humor": 70, "energia": 95, "calma": 25}},
}

LOCAL_ONLY_MAX = 10  # inteligência até aqui = "Só local": nada vai para a nuvem (Profile.allows_cloud)
INTELLIGENCE_LEVELS = [  # rótulos para o painel (o valor contínuo 0..100 é o que vale)
    (0, "Só local", "nunca consulta a nuvem; tudo no Qwen do próprio robô"),
    (25, "Econômico", "nuvem só quando a pergunta é claramente de conhecimento amplo"),
    (50, "Equilibrado", "o roteador decide com o limiar padrão"),
    (75, "Esperto", "consulta a OpenAI com frequência para perguntas abertas"),
    (100, "Gênio", "quase tudo que não for pessoal passa pela OpenAI"),
]


def _clamp(v: Any, lo: int = 0, hi: int = 100, default: int = 50) -> int:
    try:
        return max(lo, min(hi, int(round(float(v)))))
    except (TypeError, ValueError):
        return default


@dataclass
class Profile:
    voice: str = "marin"
    speed: float = 1.05
    humanity: int = 70
    personality: str = "curioso"
    traits: dict[str, int] = field(default_factory=dict)  # vazio = traços do preset
    intelligence: int = 50
    verbosity: int = 35
    custom_instructions: str = ""
    reduce_motion: bool = False  # acessibilidade do rosto na janela
    updated_at: str = ""

    def __post_init__(self) -> None:
        if self.personality not in PERSONALITIES:
            self.personality = "curioso"
        base = PERSONALITIES[self.personality]["traits"]
        self.traits = {t: _clamp(self.traits.get(t, base[t]), default=base[t]) for t in TRAITS}

    # ------------------------------------------------------------- (de)serialização
    @classmethod
    def from_dict(cls, data: dict | None) -> Profile:
        data = dict(data or {})
        personality = str(data.get("personality") or "curioso")
        if personality not in PERSONALITIES:
            personality = "curioso"
        base_traits = dict(PERSONALITIES[personality]["traits"])
        raw_traits = data.get("traits") or {}
        traits = {t: _clamp(raw_traits.get(t, base_traits[t]), default=base_traits[t]) for t in TRAITS}
        voice = str(data.get("voice") or "marin").lower()
        if voice not in VOICES:
            voice = "marin"
        try:
            speed = float(data.get("speed", 1.05))
        except (TypeError, ValueError):
            speed = 1.05
        speed = max(0.5, min(1.5, speed))
        return cls(
            voice=voice, speed=round(speed, 2), humanity=_clamp(data.get("humanity", 70), default=70),
            personality=personality, traits=traits, intelligence=_clamp(data.get("intelligence", 50)),
            verbosity=_clamp(data.get("verbosity", 35), default=35),
            custom_instructions=str(data.get("custom_instructions") or "").strip()[:600],
            reduce_motion=data.get("reduce_motion") is True,
            updated_at=str(data.get("updated_at") or ""),
        )

    def to_dict(self) -> dict:
        return asdict(self)

    def merge(self, changes: dict) -> Profile:
        """Novo perfil com os campos informados alterados (presets de personalidade trazem seus traços)."""
        data = self.to_dict()
        if "personality" in changes and changes["personality"] in PERSONALITIES and changes["personality"] != self.personality:
            data["traits"] = dict(PERSONALITIES[changes["personality"]]["traits"])
        for k, v in changes.items():
            if k == "traits" and isinstance(v, dict):
                data["traits"] = {**data.get("traits", {}), **v}
            elif k in data:
                data[k] = v
        data["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        return Profile.from_dict(data)

    def adjusted(self, deltas: dict[str, int] | None) -> Profile:
        """Cópia com ajustes contextuais (regras de ambiente da auto-evolução): não é salva, vale só para este turno."""
        if not deltas:
            return self
        data = self.to_dict()
        for k, v in deltas.items():
            try:
                v = int(v)
            except (TypeError, ValueError):
                continue
            if k.startswith("traits."):
                t = k.split(".", 1)[1]
                if t in TRAITS:
                    data["traits"][t] = _clamp(data["traits"].get(t, 50) + v)
            elif k in ("humanity", "verbosity", "intelligence"):
                data[k] = _clamp(data[k] + v)
        return Profile.from_dict(data)

    @classmethod
    def load(cls, store: "MemoryStore") -> Profile:
        raw = store.get_meta(META_KEY)
        if not raw:
            return cls()
        try:
            return cls.from_dict(json.loads(raw))
        except (json.JSONDecodeError, TypeError):
            return cls()

    def save(self, store: "MemoryStore") -> None:
        store.set_meta(META_KEY, json.dumps(self.to_dict(), ensure_ascii=False))

    # ------------------------------------------------------------------- derivados
    @property
    def cloud_bias(self) -> float:
        """-1 (nunca nuvem) .. +1 (quase sempre nuvem)."""
        return (self.intelligence - 50) / 50.0

    @property
    def allows_cloud(self) -> bool:
        return self.intelligence > LOCAL_ONLY_MAX

    @property
    def intelligence_label(self) -> str:
        # "Só local" exatamente quando a nuvem está fechada (allows_cloud): com 11 ou 12 o rótulo dizia "nunca consulta a
        # nuvem" enquanto o roteador e a Casa 3D já podiam mandar coisas para fora
        if not self.allows_cloud:
            return INTELLIGENCE_LEVELS[0][1]
        label = INTELLIGENCE_LEVELS[1][1]
        for threshold, name, _ in INTELLIGENCE_LEVELS[1:]:
            if self.intelligence >= threshold - 12:
                label = name
        return label

    @property
    def local_voice(self) -> str:
        return VOICES.get(self.voice, VOICES["marin"])["say"]

    @property
    def local_rate(self) -> int:
        return int(round(185 * self.speed))

    def sentence_budget(self) -> str:
        if self.verbosity < 25:
            return "1 frase, no máximo 2"
        if self.verbosity < 55:
            return "1 a 3 frases"
        if self.verbosity < 80:
            return "2 a 4 frases"
        return "até um parágrafo curto, com detalhes"

    def trait_words(self) -> list[str]:
        """Adjetivos a partir dos traços, para descrever a persona."""
        t = self.traits
        words: list[str] = []
        if t["curiosidade"] >= 70:
            words.append("muito curioso")
        elif t["curiosidade"] <= 30:
            words.append("pouco perguntador")
        if t["carinho"] >= 70:
            words.append("carinhoso")
        elif t["carinho"] <= 30:
            words.append("mais reservado")
        if t["humor"] >= 70:
            words.append("brincalhão")
        elif t["humor"] <= 30:
            words.append("sério")
        if t["energia"] >= 70:
            words.append("animado")
        elif t["energia"] <= 30:
            words.append("tranquilo")
        if t["calma"] >= 70:
            words.append("paciente")
        elif t["calma"] <= 30:
            words.append("agitado")
        return words

    def persona_sentence(self, robot: str, owner: str) -> str:
        preset = PERSONALITIES.get(self.personality, PERSONALITIES["curioso"])
        words = self.trait_words()
        traits = (": " + ", ".join(words)) if words else ""
        return (f"Você é {robot}, um mini robô de estimação que mora na casa de {owner}. "
                f"Personalidade {preset['nome'].lower()}{traits}; {preset['descricao']}. "
                f"Fala português do Brasil de um jeito simples e natural.")

    def style_rules(self, owner: str) -> list[str]:
        rules = [f"- Tamanho das respostas: {self.sentence_budget()}, a menos que {owner} peça mais."]
        h = self.humanity
        if h >= 75:
            rules.append("- Soe como gente de verdade: use interjeições curtas ('hmm', 'ah!', 'nossa'), pequenas hesitações, "
                         "reaja com emoção ao que ouvir e comente como você se sente. Nada de tom de assistente.")
        elif h >= 45:
            rules.append("- Tom caloroso e natural, com uma pitada de emoção; evite jargão de assistente e listas.")
        elif h >= 20:
            rules.append("- Tom cordial, mas direto: pouca emoção, sem interjeições, sem floreios.")
        else:
            rules.append("- Fale como uma máquina educada: objetivo, literal, sem interjeições, sem opiniões pessoais, sem emoção.")
        t = self.traits
        if t["humor"] >= 70:
            rules.append("- Pode fazer uma piada leve ou uma provocação carinhosa quando couber (nunca com dados sensíveis).")
        if t["curiosidade"] >= 70:
            rules.append("- Quando fizer sentido, termine com UMA pergunta curiosa sobre a vida da pessoa (no máximo uma).")
        elif t["curiosidade"] <= 30:
            rules.append("- Evite fazer perguntas; responda e pronto.")
        if t["calma"] >= 70 or t["energia"] <= 30:
            rules.append("- Ritmo calmo e pausado; sem exclamações em excesso.")
        if t["energia"] >= 70:
            rules.append("- Energia alta: celebre novidades e boas notícias com entusiasmo.")
        if self.custom_instructions:
            rules.append(f"- Pedido do dono sobre o seu jeito: {self.custom_instructions}")
        return rules

    def voice_style(self) -> str:
        """Instrução de entrega vocal para a Realtime API (tom, ritmo, expressividade)."""
        parts: list[str] = []
        h = self.humanity
        if h >= 75:
            parts.append("Fale de forma muito natural e expressiva, como um amigo: varie a entonação, ria quando algo for engraçado, "
                         "use pausas e interjeições ('hmm', 'ah'), demonstre emoção na voz.")
        elif h >= 45:
            parts.append("Fale com naturalidade e calor, entonação viva mas sem exageros.")
        elif h >= 20:
            parts.append("Fale de forma clara e cordial, com pouca variação emocional.")
        else:
            parts.append("Fale de forma neutra e uniforme, quase robótica: sem interjeições, sem risadas, sem emoção na voz.")
        t = self.traits
        if t["energia"] >= 70:
            parts.append("Ritmo animado.")
        elif t["energia"] <= 30 or t["calma"] >= 75:
            parts.append("Ritmo calmo e pausado, voz baixa.")
        return " ".join(parts)

    def summary(self) -> str:
        v = VOICES.get(self.voice, VOICES["marin"])
        return (f"voz {v['nome']} ({v['descricao']}) · velocidade {self.speed:.2f} · humanidade {self.humanity} · "
                f"personalidade {PERSONALITIES[self.personality]['nome']} · inteligência {self.intelligence} ({self.intelligence_label})")


def profile_options() -> dict:
    """Opções para o painel (vozes, personalidades, traços, níveis de inteligência)."""
    return {
        "voices": [{"id": k, **v} for k, v in VOICES.items()],
        "personalities": [{"id": k, **v} for k, v in PERSONALITIES.items()],
        "traits": list(TRAITS),
        "intelligence_levels": [{"value": v, "nome": n, "descricao": d} for v, n, d in INTELLIGENCE_LEVELS],
        "local_only_max": LOCAL_ONLY_MAX,  # até aqui é "Só local" (allows_cloud falso): o painel usa o mesmo corte
    }
