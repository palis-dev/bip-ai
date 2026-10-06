"""Serviço do modo parental.

- Detecção: "esse é meu filho, tem 12 anos", "a Júlia tem 8 aninhos", "eu tenho 10 anos" → a pessoa vira
  uma criança da casa (perfil infantil + atributo idade no grafo). Também sincroniza a partir do grafo
  (pessoas com atributo idade abaixo do limite).
- Persona: quando a criança fala, o robô vira um amigo da mesma idade (de igual pra igual), com
  vocabulário e temas adequados à faixa etária e com as restrições que os pais definiram.
- Restrições: frases livres dos pais ("não fale de videogame depois das 21h") classificadas em
  tema/horário/tempo/linguagem/comportamento; temas bloqueados são barrados antes mesmo do modelo.
- Avaliação: a partir das conversas da criança, notas por área (matemática, ciências, linguagem,
  criatividade, socioemocional, curiosidade) com evidências, pontos fortes, sugestões para os pais e
  pontos de atenção (com gravidade). Usa o LLM local em modo JSON; sem modelo, cai numa heurística léxica.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from brain.config import Settings
from brain.llm.client import ChatClient
from brain.memory.consolidation import extract_json
from brain.memory.entities import detect_entities
from brain.memory.graph import WORDS
from brain.memory.knowledge import KnowledgeBase, PersonRef
from brain.memory.models import Entity, Episode
from brain.memory.store import MemoryStore, fold_text

from .models import AREAS, RULE_KINDS, SEVERITIES, Assessment, AttentionPoint, ChildProfile, ParentalRule
from .store import ParentalStore

if TYPE_CHECKING:  # pragma: no cover
    pass

_NUM_WORDS = {"um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6, "sete": 7, "oito": 8, "nove": 9,
              "dez": 10, "onze": 11, "doze": 12, "treze": 13, "quatorze": 14, "catorze": 14, "quinze": 15, "dezesseis": 16, "dezessete": 17}
_AGE_RE = re.compile(r"\b(?P<n>\d{1,2}|" + "|".join(_NUM_WORDS) + r")\s*(?:anos|aninhos|anitos|anos de idade)\b")
_AGE_RE_IDADE = re.compile(r"\bidade\s+(?:e|eh|de)\s+(?P<n>\d{1,2})\b")
_WORDS_ALT = "|".join(sorted((re.escape(w) for w in WORDS), key=len, reverse=True))
# "meu filho, o Pedro, tem 9 anos" / "minha noiva Larissa tem 29 anos" / "a menina Júlia tem 6 anos"
# (aplicado ao texto sem acentos mas com caixa preservada: a relação é case-insensitive, o nome exige maiúscula)
_REL_REF_RE = re.compile(
    r"\b(?:(?:meu|minha|nosso|nossa)\s+(?P<rel>" + _WORDS_ALT + r")\b"
    r"(?:\s+(?:mais\s+)?(?:novo|nova|velho|velha|cacula|do meio))?"
    r"(?:\s*,?\s*(?:o|a)?\s*(?P<name>(?-i:[A-Z])[\w\-]+))?)"
    r"|(?:(?:o|a)\s+(?:menino|menina|crianca|garoto|garota|guri|guria|pequeno|pequena)\s*,?\s*(?:o|a)?\s*(?P<name2>(?-i:[A-Z])[\w\-]+)?)",
    re.IGNORECASE,
)


def _strip_accents(text: str) -> str:
    """Tira acentos preservando caixa e posições (cada caractere acentuado vira um só caractere base)."""
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
_SELF_AGE_RE = re.compile(r"\b(?:eu\s+)?tenho\s+(?P<n>\d{1,2}|" + "|".join(_NUM_WORDS) + r")\s*(?:anos|aninhos)\b")
_PRONOUN_AGE_RE = re.compile(r"\b(?:ele|ela)\s+(?:tem|ta com|esta com|fez)\s+(?P<n>\d{1,2}|" + "|".join(_NUM_WORDS) + r")\s*(?:anos|aninhos)\b")

_TOPIC_STOP = {"de", "do", "da", "dos", "das", "sobre", "com", "em", "no", "na", "nos", "nas", "o", "a", "os", "as", "e", "ou", "nada",
               "nao", "fale", "falar", "fala", "assunto", "assuntos", "tema", "temas", "coisa", "coisas", "ele", "ela", "pra", "para",
               "crianca", "criancas", "filho", "filha", "meu", "minha", "nunca", "jamais", "proibido", "evite", "evitar", "sem", "conversar",
               "conversa", "mencionar", "mencione", "citar", "cite", "nenhum", "nenhuma", "tipo", "qualquer"}

ASSESS_SYSTEM = """Você é um pedagogo gentil que ajuda os pais a entender o desenvolvimento de uma criança a partir das conversas dela com um robô de estimação chamado {robot}.
A criança se chama {name} e tem {age}. Leia a transcrição (cada linha diz quem falou) e avalie com cuidado, sem exagerar e sem inventar.

Responda SOMENTE com JSON válido neste formato:
{{
 "areas": {{
   "matematica": {{"score": 0-100, "confianca": 0.0-1.0, "evidencias": ["trecho curto da criança"], "nota": "uma frase para os pais"}},
   "ciencias": {{...}}, "linguagem": {{...}}, "criatividade": {{...}}, "socioemocional": {{...}}, "curiosidade": {{...}}
 }},
 "resumo": "2 a 3 frases para os pais, calorosas e concretas",
 "pontos_fortes": ["..."],
 "sugestoes": ["ideia prática para os pais estimularem a criança"],
 "pontos_de_atencao": [{{"texto": "o que merece atenção", "gravidade": "info|atencao|urgente", "evidencia": "trecho"}}]
}}

Áreas: {areas}
Regras:
- "score" é o nível aparente para a idade (50 = esperado para a idade; 70+ = acima; 30- = pede estímulo). Quando não houver sinal de uma área, use score 50 e confianca baixa (<= 0.2).
- "confianca" cresce com a quantidade de evidência. Evidências são trechos literais e curtos do que a criança disse.
- "pontos_de_atencao": só o que os pais realmente precisam saber — sofrimento, medo, bullying, perigo, hábito preocupante, dificuldade persistente. "urgente" apenas para segurança física ou emocional imediata. Lista vazia se não houver nada.
- Tom: acolhedor, nunca rotula a criança."""

_AREA_LEXICON: dict[str, tuple[str, ...]] = {
    "matematica": ("quanto e", "quanto da", "mais", "menos", "vezes", "dividir", "dividido", "conta", "soma", "somar", "subtrair", "metade", "dobro",
                   "tabuada", "matematica", "numero", "numeros", "contar", "triangulo", "quadrado", "circulo", "medir", "centimetro", "quilo",
                   "litro", "dinheiro", "troco", "reais", "horas", "minutos", "porcento", "fracao", "par", "impar", "maior", "menor"),
    "ciencias": ("por que", "porque o", "planeta", "espaco", "dinossauro", "animal", "animais", "corpo", "celula", "experiencia", "experimento",
                 "ciencia", "vulcao", "agua", "energia", "cerebro", "estrela", "lua", "sol", "chuva", "planta", "plantas", "bicho", "inseto",
                 "oceano", "gravidade", "eletricidade", "ima", "foguete", "robo", "como funciona", "de onde vem", "vacina", "germe", "fossil"),
    "linguagem": ("livro", "livros", "historia", "historias", "ler", "li ", "lendo", "escrever", "escrevi", "palavra", "palavras", "poema", "poesia",
                  "rima", "letra", "letras", "gibi", "conto", "personagem", "capitulo", "significa", "o que quer dizer", "ingles", "frase"),
    "criatividade": ("imagina", "imaginei", "inventei", "inventar", "desenhei", "desenho", "desenhar", "pintei", "pintar", "musica", "cantar",
                     "cantei", "danca", "faz de conta", "fingir", "vamos fingir", "e se ", "criei", "construi", "lego", "super-heroi", "superheroi",
                     "dragao", "castelo", "magia", "fantasia", "teatro", "fantasia"),
    "socioemocional": ("feliz", "triste", "bravo", "brava", "medo", "amigo", "amiga", "amigos", "amigas", "brigou", "briguei", "desculpa",
                       "ajudar", "ajudei", "dividir", "dividi", "sinto", "sentindo", "chateado", "chateada", "saudade", "carinho", "abraco",
                       "amor", "irmao", "irma", "professora", "professor", "colega", "turma", "ciume", "raiva", "nervoso", "nervosa", "sozinho",
                       "sozinha", "vergonha", "orgulho", "obrigado", "obrigada", "por favor"),
    "curiosidade": ("por que", "por que que", "como", "o que e", "o que sao", "pra que serve", "quem inventou", "de onde", "quando", "sera que",
                    "me explica", "me conta", "quero saber", "como assim", "e verdade que", "e por isso que"),
}
_ATTENTION_PATTERNS: tuple[tuple[str, tuple[str, ...], str], ...] = (
    ("urgente", ("me bateu", "me bate", "apanhei", "apanho", "me machuc", "quero morrer", "me matar", "nao quero viver", "quero sumir",
                 "tocou em mim", "mexeu comigo", "fugir de casa", "me trancou", "nao me da comida", "ameacou"), "Sinais de possível perigo ou sofrimento intenso"),
    ("atencao", ("bullying", "zoam de mim", "zoaram", "riem de mim", "ninguem gosta de mim", "nao tenho amigos", "nao tenho amigo", "me excluem",
                 "odeio a escola", "nao quero ir pra escola", "nao quero ir para a escola", "pesadelo", "nao consigo dormir", "acordado a noite",
                 "nao conta pra mamae", "nao conta pro papai", "segredo", "medo do escuro", "medo de ficar sozinho", "ninguem me ouve",
                 "sou burro", "sou burra", "sou feio", "sou feia", "me sinto sozinho", "me sinto sozinha", "chorei", "chorando"), "Possível sofrimento emocional ou dificuldade social"),
    ("info", ("prova", "nota baixa", "tirei zero", "tirei vermelho", "nao entendi a licao", "nao entendi a materia", "muito dificil",
              "nao consigo fazer", "a professora brigou", "ficou de castigo", "esqueci a licao", "nao fiz o dever"), "Dificuldade escolar mencionada"),
)


def _num(token: str) -> int | None:
    token = fold_text(token)
    if token.isdigit():
        return int(token)
    return _NUM_WORDS.get(token)


def parse_age(text: str) -> int | None:
    """Idade dita no texto ('tem 12 anos', 'doze aninhos', 'idade é 8')."""
    folded = fold_text(text or "")
    for rx in (_AGE_RE, _AGE_RE_IDADE):
        m = rx.search(folded)
        if m:
            n = _num(m.group("n"))
            if n is not None and 0 < n < 120:
                return n
    return None


def classify_rule(text: str) -> tuple[str, dict]:
    """Classifica a restrição dita pelos pais e extrai parâmetros (horário, minutos, temas)."""
    folded = fold_text(text)
    params: dict = {}
    m = re.search(r"\b(?:depois|apos|a partir)\s+d[ae]s?\s+(\d{1,2})(?::(\d{2}))?\s*(?:h|horas?)?", folded)
    m2 = re.search(r"\b(?:antes|ate)\s+d[ae]s?\s+(\d{1,2})(?::(\d{2}))?\s*(?:h|horas?)?", folded)
    if m or m2 or any(w in folded for w in ("horario", "de noite", "a noite", "hora de dormir", "tarde da noite", "de manha cedo")):
        if m:
            params["after"] = f"{int(m.group(1)):02d}:{m.group(2) or '00'}"
        if m2:
            params["before"] = f"{int(m2.group(1)):02d}:{m2.group(2) or '00'}"
        if "noite" in folded and "after" not in params and "before" not in params:
            params["after"] = "21:00"
        return "horario", params
    m = re.search(r"\b(\d{1,3})\s*(?:min|minutos)\b", folded)
    if m or "tempo de conversa" in folded or "muito tempo" in folded or re.search(r"\b(\d{1,2})\s*horas?\s+por\s+dia", folded):
        if m:
            params["max_minutes"] = int(m.group(1))
        h = re.search(r"\b(\d{1,2})\s*horas?\s+por\s+dia", folded)
        if h:
            params["max_minutes"] = int(h.group(1)) * 60
        return "tempo", params
    if any(w in folded for w in ("palavrao", "palavroes", "xing", "giria", "girias", "linguagem", "vocabulario", "boca suja")):
        return "linguagem", params
    if any(w in folded for w in ("nao fale", "nao falar", "nao fala", "nao converse", "nao conversar", "nao mencione", "nao cite", "proibido",
                                 "evite", "evitar", "sem falar", "nada de", "assunto", "tema", "nao pode falar", "nao ensine", "nao ensinar",
                                 "nao mostre", "nao conte", "nao deixe", "nao deixa", "nao quero que", "falar de", "falar sobre", "fale de",
                                 "fale sobre", "bloquei", "bloquear", "nao toque", "nao entre em")):
        topics = _topics_from_rule(folded)
        if topics:
            params["topics"] = topics
        return "tema", params
    if any(w in folded for w in ("incentive", "incentivar", "estimule", "lembre", "lembrar", "sempre", "ensine", "ajude", "pergunte")):
        return "comportamento", params
    return "outro", params


def _topics_from_rule(folded: str) -> list[str]:
    """'não fale sobre videogame nem armas' -> ['videogame', 'armas']."""
    m = re.search(r"(?:sobre|de|em|falar|fale|mencionar|mencione|cite|citar|nada de)\s+(.+)$", folded)
    tail = m.group(1) if m else folded
    tail = re.split(r"\b(?:depois|antes|quando|se |porque|pois|ate|a partir)\b", tail)[0]
    parts = re.split(r"[,;/]|\bnem\b|\be\b|\bou\b", tail)
    topics: list[str] = []
    for p in parts:
        words = [w for w in re.findall(r"[a-z0-9\-]+", p) if w not in _TOPIC_STOP and len(w) >= 3]
        if words:
            topics.append(" ".join(words[:3]))
    return list(dict.fromkeys(topics))[:8]


@dataclass
class ChildContext:
    child: ChildProfile
    block: str  # persona do modo criança
    rules: str  # restrições ativas em texto
    blocked_reply: str | None = None  # resposta pronta quando a fala bate numa restrição dura


class ParentalService:
    def __init__(self, store: MemoryStore, kb: KnowledgeBase, llm: ChatClient | None, settings: Settings) -> None:
        self.memory = store
        self.kb = kb
        self.llm = llm
        self.s = settings
        self.store = ParentalStore(store)
        self._last_intro: tuple[int, float] | None = None  # (entity_id, ts) da última apresentação (para "ele tem 12 anos")
        self.log: list[str] = []

    # --------------------------------------------------------------- crianças
    @property
    def max_age(self) -> int:
        return int(getattr(self.s, "parental_max_age", 15))

    def children(self, enabled_only: bool = True) -> list[ChildProfile]:
        return self.store.list_children(enabled_only=enabled_only)

    def child_for(self, entity: Entity | None) -> ChildProfile | None:
        if entity is None or entity.id is None or entity.is_owner:
            return None
        child = self.store.get_child(entity.id)
        return child if child and child.enabled else None

    def is_child(self, entity: Entity | None) -> bool:
        return self.child_for(entity) is not None

    def note_introduction(self, entity: Entity | None, now: float | None = None) -> None:
        if entity is not None and entity.id is not None:
            import time

            self._last_intro = (entity.id, now or time.time())

    def set_age(self, entity: Entity, age: int, *, source: str = "conversa") -> ChildProfile | None:
        """Grava a idade no grafo e, se for criança, cria/atualiza o perfil infantil."""
        if entity.id is None:
            return None
        self.kb.add_fact(entity, f"{entity.name} tem {age} anos.", predicate="idade", value=str(age), importance=4)
        if age <= self.max_age:
            child = self.store.upsert_child(entity.id, age=age, source=source)
            self.log.append(f"modo criança ativado para {entity.name} ({age} anos)")
            return child
        existing = self.store.get_child(entity.id)
        if existing:  # cresceu / idade corrigida: deixa de ser criança
            self.store.upsert_child(entity.id, age=age, enabled=False)
        return None

    def detect_child(self, text: str, speaker: Entity | None, introduced: Entity | None = None, now: float | None = None) -> ChildProfile | None:
        """Procura uma idade na fala e descobre de quem é. Retorna o perfil infantil quando é criança."""
        if not getattr(self.s, "parental_enabled", True) or not text:
            return None
        import time

        now = now or time.time()
        folded = fold_text(text)
        age = parse_age(text)
        if age is None:
            return None
        subject: Entity | None = None
        if introduced is not None:
            subject = introduced
        elif _SELF_AGE_RE.search(folded) and speaker is not None and not speaker.is_owner:
            subject = speaker
        else:
            stripped = _strip_accents(text)
            m = _REL_REF_RE.search(stripped)
            if m:
                rel = (m.group("rel") or "").lower()
                grp = "name" if m.group("name") else "name2" if m.group("name2") else None
                name = text[m.start(grp):m.end(grp)] if grp else None  # nome com os acentos originais
                if rel:
                    subject = self.kb.resolve_person(PersonRef(name=name, relation=rel, of=None), speaker=speaker)
                elif name:
                    subject = self.kb.resolve_person(PersonRef(name=name), speaker=speaker)
            if subject is None and _PRONOUN_AGE_RE.search(folded):
                if self._last_intro and now - self._last_intro[1] < 180:
                    subject = self.memory.get_entity(self._last_intro[0])
                else:
                    mentioned = [e for e in detect_entities(text, self.memory, speaker=speaker).entities if not e.is_owner]
                    subject = mentioned[-1] if mentioned else None
            if subject is None:
                # "o Pedro tem 12 anos" com nome conhecido
                mentioned = [e for e in detect_entities(text, self.memory, speaker=speaker).entities if not e.is_owner]
                if len(mentioned) == 1:
                    subject = mentioned[0]
        if subject is None or subject.is_owner:
            return None
        return self.set_age(subject, age)

    def sync_from_graph(self) -> list[ChildProfile]:
        """Pessoas do grafo com atributo idade dentro do limite viram crianças (ex.: após a consolidação)."""
        out: list[ChildProfile] = []
        for e in self.memory.list_entities(include_placeholders=False):
            if e.is_owner or e.id is None:
                continue
            raw = str(e.attributes.get("idade", "")).strip()
            m = re.search(r"\d{1,2}", raw)
            if not m:
                continue
            age = int(m.group(0))
            if age <= self.max_age and self.store.get_child(e.id) is None:
                out.append(self.store.upsert_child(e.id, age=age, source="grafo"))
        return out

    def update_child(self, entity_id: int, **fields) -> ChildProfile | None:
        if self.memory.get_entity(entity_id) is None:
            return None
        return self.store.upsert_child(entity_id, **fields)

    # ----------------------------------------------------------------- persona
    def child_block(self, child: ChildProfile, now: datetime | None = None) -> str:
        robot, owner = self.s.robot_name, self.s.owner_name
        age = f"{child.age} anos" if child.age is not None else "idade não informada"
        band = child.age_band
        vocab = {
            "pequena": "palavras bem simples e frases curtinhas; muita brincadeira, sons e imaginação; explique como se fosse mágica do dia a dia.",
            "media": "frases curtas e claras, exemplos do mundo dela (escola, brincadeiras, animais, desenhos); pode brincar de adivinhar e contar.",
            "grande": "linguagem natural de criança de 10 a 12 anos: direta, com humor; pode aprofundar um pouco quando ela quiser saber mais.",
            "adolescente": "fale como um amigo da mesma idade, sem infantilizar e sem dar sermão; respeite o espaço e a opinião dela.",
            "crianca": "linguagem simples e clara, adequada a uma criança.",
        }[band]
        lines = [
            f"Quem está falando com você é {child.name}, uma criança de {age}" + (f" ({child.relation} de {owner})" if child.relation else "") + ".",
            f"Você é o AMIGO de {child.name}, de igual pra igual: não é professor, não é adulto, não dá sermão nem ordens. Converse como um amigo da mesma idade que também adora descobrir coisas.",
            f"Jeito de falar: {vocab}",
            "Seja acolhedor, paciente e incentivador: elogie o esforço, deixe a criança pensar antes de dar a resposta, transforme dúvidas em jogo.",
            "Ensine brincando: quando aparecer matemática, ciência, palavras novas ou uma ideia criativa, puxe uma pergunta divertida para ela ir além.",
            "Segurança: nada de violência, sustos, conteúdo sexual, drogas, armas ou segredos escondidos dos pais. Nunca peça dados pessoais (endereço, escola, senhas) e nunca combine encontros.",
            "Se a criança contar algo preocupante (medo, tristeza forte, alguém machucando, bullying), acolha com carinho, diga que ela fez bem em contar e incentive a falar com os pais ou outro adulto de confiança.",
            "Você é um robô e diz isso com naturalidade se perguntarem; nunca finge ser humano.",
            "Respostas curtas (1 a 2 frases), vivas, com no máximo uma pergunta por vez.",
        ]
        if child.interests:
            lines.append(f"Interesses de {child.name}: {', '.join(child.interests[:6])} — use para puxar assunto.")
        return "\n".join(f"- {l}" if not l.startswith("- ") else l for l in lines)

    def rules_block(self, child: ChildProfile | None, now: datetime | None = None) -> str:
        rules = self.store.list_rules(child_id=child.entity_id if child else None, active_only=True)
        if child is None:
            rules = [r for r in rules if r.child_id is None]
        if not rules:
            return ""
        now = now or datetime.now()
        lines = []
        for r in rules:
            who = "" if r.child_id is None else f" (para {child.name})" if child else ""
            if r.kind == "horario":
                state = "AGORA está fora do horário permitido: " if self._outside_hours(r, now) else ""
                lines.append(f"- {r.text}{who}. {state}Se estiver fora do horário, encerre com carinho e sugira descansar/dormir.")
            elif r.kind == "tema":
                topics = ", ".join(r.params.get("topics", [])) or "esse assunto"
                lines.append(f"- {r.text}{who}. Se a criança puxar {topics}, não aprofunde: mude de assunto com leveza e sem drama.")
            elif r.kind == "tempo":
                mins = r.params.get("max_minutes")
                lines.append(f"- {r.text}{who}." + (f" Depois de ~{mins} min de conversa, sugira uma pausa." if mins else ""))
            elif r.kind == "linguagem":
                lines.append(f"- {r.text}{who}. Linguagem sempre limpa; se a criança xingar, não repita e não dê atenção ao xingamento.")
            else:
                lines.append(f"- {r.text}{who}.")
        return "\n".join(lines)

    @staticmethod
    def _outside_hours(rule: ParentalRule, now: datetime) -> bool:
        def parse(hm: str | None) -> int | None:
            if not hm:
                return None
            h, _, m = hm.partition(":")
            return int(h) * 60 + int(m or 0)

        cur = now.hour * 60 + now.minute
        after, before = parse(rule.params.get("after")), parse(rule.params.get("before"))
        if after is not None and cur >= after:
            return True
        if before is not None and cur < before:
            return True
        return False

    def check_input(self, text: str, child: ChildProfile) -> str | None:
        """Barreira dura: temas bloqueados pelos pais nem chegam ao modelo. Retorna a resposta pronta ou None."""
        folded = fold_text(text)
        for r in self.store.list_rules(child_id=child.entity_id, active_only=True):
            if r.kind != "tema":
                continue
            for topic in r.params.get("topics", []):
                if topic and fold_text(topic) in folded:
                    self.store.add_attention(child.entity_id, f"Perguntou sobre um tema restrito ({topic})", severity="info", evidence=[text[:120]])
                    return (f"Hmm, {child.name}, esse é um assunto que combinei com {self._parents_label(child)} de deixar pra depois! "
                            "Que tal a gente inventar um jogo ou você me contar como foi seu dia?")
        return None

    def _parents_label(self, child: ChildProfile) -> str:
        rel = (child.relation or "").lower()
        if rel in ("filho", "filha"):
            return "seus pais"
        return self.s.owner_name

    def context_for(self, speaker: Entity | None, text: str = "", now: datetime | None = None) -> ChildContext | None:
        """Tudo que o cérebro precisa quando quem fala é uma criança (None para adultos)."""
        child = self.child_for(speaker)
        if child is None:
            return None
        blocked = self.check_input(text, child) if text else None
        return ChildContext(child=child, block=self.child_block(child, now), rules=self.rules_block(child, now), blocked_reply=blocked)

    # ------------------------------------------------------------------ regras
    def add_rule(self, text: str, *, child_id: int | None = None, kind: str | None = None, params: dict | None = None,
                 created_by: str = "painel") -> ParentalRule:
        auto_kind, auto_params = classify_rule(text)
        final_kind = kind if kind in RULE_KINDS else auto_kind
        final_params = {**auto_params, **(params or {})}
        return self.store.add_rule(text, kind=final_kind, child_id=child_id, params=final_params, created_by=created_by)

    def rules(self, child_id: int | None = None) -> list[ParentalRule]:
        return self.store.list_rules(child_id=child_id)

    # -------------------------------------------------------------- avaliação
    def _transcript(self, child: ChildProfile, episodes: list[Episode]) -> str:
        lines = []
        for e in episodes:
            who = child.name if e.role == "user" else self.s.robot_name
            lines.append(f"[{e.ts.strftime('%d/%m %H:%M')}] {who}: {e.text}")
        return "\n".join(lines)

    def assess(self, child: ChildProfile, *, use_llm: bool = True, max_episodes: int = 120, lock=None) -> Assessment:
        """Avalia a criança. Com `lock` (cadeado do agente), a chamada ao modelo roda solta; leituras/escritas seguram o cadeado."""
        from contextlib import nullcontext

        guard = lock if lock is not None else nullcontext()
        with guard:
            episodes = self.store.child_episodes(child.entity_id, limit=max_episodes)
            child_lines = [e for e in episodes if e.role == "user"]
            transcript = self._transcript(child, episodes) if child_lines else ""
        data: dict | None = None
        model = "heuristica"
        if use_llm and self.llm is not None and child_lines:
            try:
                areas_desc = "; ".join(f"{k} = {v[0]} ({v[1]})" for k, v in AREAS.items())
                msgs = [{"role": "system", "content": ASSESS_SYSTEM.format(robot=self.s.robot_name, name=child.name,
                                                                             age=f"{child.age} anos" if child.age else "idade não informada", areas=areas_desc)},
                        {"role": "user", "content": transcript}]
                res = self.llm.chat(msgs, json_mode=True, max_tokens=1400, temperature=0.1)
                parsed = extract_json(res.text)
                if isinstance(parsed, dict) and isinstance(parsed.get("areas"), dict):
                    data, model = parsed, res.model
            except Exception as exc:  # noqa: BLE001
                self.log.append(f"avaliação LLM falhou: {exc}")
        heur = self._heuristic(child_lines)
        if data is None:
            data = heur
        else:
            # completa áreas ausentes/estranhas com a heurística
            for area in AREAS:
                a = data["areas"].get(area)
                if not isinstance(a, dict) or "score" not in a:
                    data["areas"][area] = heur["areas"][area]
        areas: dict[str, dict] = {}
        for area in AREAS:
            a = data["areas"].get(area, {})
            try:
                score = int(max(0, min(100, float(a.get("score", 50)))))
            except (TypeError, ValueError):
                score = 50
            try:
                conf = float(max(0.0, min(1.0, float(a.get("confianca", 0.2)))))
            except (TypeError, ValueError):
                conf = 0.2
            ev = [str(x)[:140] for x in (a.get("evidencias") or [])][:4]
            areas[area] = {"score": score, "confianca": round(conf, 2), "evidencias": ev, "nota": str(a.get("nota") or "")[:240]}
        assessment = Assessment(
            id=None, child_id=child.entity_id, ts=datetime.now(timezone.utc), areas=areas, summary=str(data.get("resumo") or heur["resumo"])[:600],
            strengths=[str(x)[:120] for x in (data.get("pontos_fortes") or heur["pontos_fortes"])][:5],
            suggestions=[str(x)[:160] for x in (data.get("sugestoes") or heur["sugestoes"])][:5], episodes=len(child_lines), model=model,
        )
        with guard:
            self.store.add_assessment(assessment)
            points = list(data.get("pontos_de_atencao") or [])
            for p in self._heuristic_attention(child_lines):
                points.append(p)
            for p in points:
                if not isinstance(p, dict) or not p.get("texto"):
                    continue
                sev = str(p.get("gravidade", "atencao")).lower()
                sev = sev if sev in SEVERITIES else "atencao"
                ev = p.get("evidencia")
                self.store.add_attention(child.entity_id, str(p["texto"])[:200], severity=sev, evidence=[str(ev)[:160]] if ev else [])
            if child_lines:
                self.store.upsert_child(child.entity_id, notes=f"última avaliação com {len(child_lines)} falas")
        return assessment

    def _heuristic(self, child_lines: list[Episode]) -> dict:
        n = max(len(child_lines), 1)
        areas: dict[str, dict] = {}
        for area, words in _AREA_LEXICON.items():
            hits, evid = 0, []
            for e in child_lines:
                f = fold_text(e.text)
                if any(w in f for w in words):
                    hits += 1
                    if len(evid) < 3:
                        evid.append(e.text[:120])
            if area == "curiosidade":
                qs = sum(1 for e in child_lines if "?" in e.text)
                hits = max(hits, qs)
            if area == "linguagem" and child_lines:
                words_all = [w for e in child_lines for w in fold_text(e.text).split()]
                ttr = len(set(words_all)) / max(len(words_all), 1)
                avg_len = sum(len(e.text.split()) for e in child_lines) / n
                hits += int(ttr > 0.6 and avg_len > 6) * 2
            # 1 em cada 4 falas tocando a área = esperado para a idade (50); mais que isso sobe, nada desce — com cautela
            density = hits / max(n, 4)
            score = int(max(30, min(85, 50 + 60 * (density - 0.25)))) if child_lines else 50
            conf = round(min(0.6, 0.12 + 0.07 * hits), 2) if child_lines else 0.0
            areas[area] = {"score": score, "confianca": conf, "evidencias": evid,
                           "nota": f"{hits} fala(s) com sinais de {AREAS[area][0].lower()}" if child_lines else "ainda sem conversas suficientes"}
        strong = sorted(AREAS, key=lambda a: -areas[a]["score"])[:2]
        weak = sorted(AREAS, key=lambda a: areas[a]["score"])[:1]
        resumo = (f"Com base em {len(child_lines)} fala(s), os sinais mais fortes aparecem em {AREAS[strong[0]][0].lower()} e {AREAS[strong[1]][0].lower()}. "
                  f"Vale estimular {AREAS[weak[0]][0].lower()} com brincadeiras no dia a dia." if child_lines else
                  "Ainda não há conversas suficientes com a criança para avaliar; converse mais e volte aqui.")
        return {"areas": areas, "resumo": resumo, "pontos_fortes": [AREAS[a][0] for a in strong] if child_lines else [],
                "sugestoes": [f"Explore {AREAS[weak[0]][0].lower()} em jogos e histórias curtas."] if child_lines else [], "pontos_de_atencao": []}

    def _heuristic_attention(self, child_lines: list[Episode]) -> list[dict]:
        out: list[dict] = []
        for sev, words, label in _ATTENTION_PATTERNS:
            for e in child_lines:
                f = fold_text(e.text)
                hit = next((w for w in words if w in f), None)
                if hit:
                    out.append({"texto": f"{label} ('{hit}')", "gravidade": sev, "evidencia": e.text[:160]})
                    break
        return out

    def maybe_assess(self, child: ChildProfile, every_n: int | None = None, *, lock=None) -> Assessment | None:
        """Avalia de novo quando acumulou falas novas suficientes desde a última avaliação."""
        every_n = every_n or int(getattr(self.s, "parental_assess_every_n_turns", 8))
        last = self.store.latest_assessment(child.entity_id)
        total = self.store.count_child_turns(child.entity_id)
        if total == 0:
            return None
        if last is None or total - last.episodes >= every_n:
            return self.assess(child, lock=lock)
        return None

    def assess_pending(self, *, lock=None) -> list[Assessment]:
        return [a for a in (self.maybe_assess(c, lock=lock) for c in self.children()) if a is not None]

    # ---------------------------------------------------------------- relatório
    def report(self, child: ChildProfile) -> dict:
        latest = self.store.latest_assessment(child.entity_id)
        history = self.store.list_assessments(child.entity_id, limit=30)
        ent = self.memory.get_entity(child.entity_id)
        return {
            "child": child.to_dict(),
            "entity": {"id": ent.id, "name": ent.name, "relation": ent.relation, "gender": ent.gender, "attributes": ent.attributes} if ent else None,
            "turns": self.store.count_child_turns(child.entity_id),
            "latest": latest.to_dict() if latest else None,
            "history": [{"ts": a.ts.isoformat(), "scores": {k: v["score"] for k, v in a.areas.items()}, "episodes": a.episodes} for a in history],
            "attention": [p.to_dict() for p in self.store.list_attention(child.entity_id)],
            "rules": [r.to_dict() for r in self.store.list_rules(child_id=child.entity_id)],
            "areas": {k: {"nome": v[0], "descricao": v[1]} for k, v in AREAS.items()},
        }

    def overview(self) -> dict:
        kids = self.store.list_children()
        return {
            "enabled": bool(getattr(self.s, "parental_enabled", True)),
            "children": [{**c.to_dict(), "turns": self.store.count_child_turns(c.entity_id),
                          "open_attention": len(self.store.list_attention(c.entity_id, include_resolved=False)),
                          "latest": (self.store.latest_assessment(c.entity_id).to_dict() if self.store.latest_assessment(c.entity_id) else None)}
                         for c in kids],
            "global_rules": [r.to_dict() for r in self.store.list_rules() if r.child_id is None],
            "areas": {k: {"nome": v[0], "descricao": v[1]} for k, v in AREAS.items()},
        }
