"""Quem está falando? Liga uma apresentação ("sou o Leo", "essa é a Larissa, minha noiva") ao rosto
que está na câmera.

Funciona nos dois caminhos de voz: o modelo em tempo real chama a ferramenta `apresentar`, e um
detector por expressões regulares cobre o caso de ele não chamar (ou do chat de texto).
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass

import numpy as np

from brain.config import Settings
from brain.core.agent import Agent
from brain.memory.entities import RELATION_WORDS
from brain.memory.models import Entity
from brain.memory.store import fold_text

from .perception import Perception

NAME = r"(?P<name>[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'\-]{1,30})"
ART = r"(?:(?:o|a|el[ea])\s+)?"  # artigo opcional (grupo inteiro opcional)

REL = r"(?P<relword>" + "|".join(sorted(RELATION_WORDS, key=len, reverse=True)) + r"|m[ãa]e|irm[ãa]o?|av[ôóo]|dono|dona)"
TAIL = r"(?:\s+(?:d[oa]\s+\w+|dele|dela))?\s*[,:]?\s+(?:o\s+|a\s+)?"

# frases em que a pessoa diz quem ELA é (as mais específicas primeiro)
_SELF_PATTERNS = [
    re.compile(rf"\b(?:eu\s+)?sou\s+{ART}{REL}{TAIL}{NAME}", re.IGNORECASE),  # sou a noiva dele, Larissa
    re.compile(rf"\b(?:eu\s+)?sou\s+{ART}{NAME}", re.IGNORECASE),
    re.compile(rf"\bmeu\s+nome\s+[ée]\s+{NAME}", re.IGNORECASE),
    re.compile(rf"\bme\s+chamo\s+{NAME}", re.IGNORECASE),
    re.compile(rf"\baqui\s+[ée]\s+{ART}{NAME}", re.IGNORECASE),
    re.compile(rf"\bpode\s+me\s+chamar\s+de\s+{NAME}", re.IGNORECASE),
]
# frases em que a pessoa apresenta OUTRA pessoa
_OTHER_PATTERNS = [
    re.compile(rf"\b(?:ess[ae]|est[ae])\s+(?:aqui\s+)?[ée]\s+{ART}(?:minha\s+|meu\s+){REL}{TAIL}{NAME}", re.IGNORECASE),  # esse é o meu pai, Antônio
    re.compile(rf"\b(?:ess[ae]|est[ae])\s+(?:aqui\s+)?[ée]\s+{ART}{NAME}", re.IGNORECASE),
    re.compile(rf"\bte\s+apresento\s+{ART}{NAME}", re.IGNORECASE),
    re.compile(rf"\bconhe[cç]a\s+{ART}{NAME}", re.IGNORECASE),
]
# a pessoa só CITA um parente (não está apresentando alguém que esteja na frente): "minha noiva Lari está no quarto"
CAP_NAME = r"(?P<name>[A-ZÀ-Ý][A-Za-zÀ-ÿ'\-]{1,30})"
_MENTION_PATTERNS = [  # só a parte do parentesco ignora maiúsculas: o nome precisa vir com inicial maiúscula ("minha mãe adora…" não é nome)
    re.compile(rf"(?i:\b(?:minha|meu)\s+{REL}(?:\s*,)?\s+(?:se\s+chama\s+|chamad[oa]\s+|[ée]\s+{ART})?){CAP_NAME}"),
]
# a pessoa apresentada/citada NÃO está aqui: nunca ligar o rosto visível a ela
_ABSENT_RE = re.compile(
    r"\b(?:(?:est[aá]|t[aá]|ficou|fica|foi|anda)\s+(?:l[aá]\b|no\s|na\s|em\s|fora|viajando|trabalhando|dormindo|no\s+quarto|na\s+cozinha|no\s+trabalho)"
    r"|n[ãa]o\s+(?:est[aá]|t[aá])\s+(?:aqui|em\s+casa)|chega\s+(?:mais\s+tarde|depois|amanh[ãa]|[àa]\s+noite)|mora\s+(?:em|no|na)\b|ainda\s+n[ãa]o\s+chegou)",
    re.IGNORECASE,
)
# correção: "eu não sou a Lari", "ele não é o Pedro"
_DENY_PATTERNS = [
    re.compile(rf"\b(?:eu\s+)?n[ãa]o\s+sou\s+{ART}{NAME}", re.IGNORECASE),
    re.compile(rf"\b(?:ele|ela|ess[ae]|est[ae])\s+n[ãa]o\s+[ée]\s+{ART}{NAME}", re.IGNORECASE),
]

_RELATION_RE = re.compile(
    r"\b(?P<rel>" + "|".join(sorted(RELATION_WORDS, key=len, reverse=True)) + r"|dono|dona)\b", re.IGNORECASE
)
# palavras que aparecem depois de "sou o/a" sem serem nome
_NOT_NAMES = {
    "melhor", "pior", "unico", "unica", "primeiro", "primeira", "novo", "nova", "cara", "pessoa", "dono", "dona",
    "mesmo", "mesma", "aqui", "ali", "la", "quem", "que", "um", "uma", "seu", "sua", "robo", "bip", "pai", "mae",
    "noiva", "noivo", "irmao", "irma", "amigo", "amiga", "chefe", "filho", "filha", "brasileiro", "brasileira",
    "fa", "feliz", "triste", "contra", "favor", "muito", "meio", "bem", "mal", "de", "do", "da", "eu", "legal",
}


_RELATION_OF_RE = re.compile(
    r"\b(?:" + "|".join(sorted(RELATION_WORDS, key=len, reverse=True)) + r"|m[ãa]e|irm[ãa]o?|av[ôóo])\s+d[oa]\s+(?P<of>[A-ZÀ-Ý][\wÀ-ÿ'\-]+)",
    re.IGNORECASE,
)


@dataclass
class Introduction:
    name: str
    relation: str | None  # relação com o dono (pai, mãe, noiva, dono…)
    about_self: bool  # True: quem fala é a pessoa; False: está apresentando outra pessoa
    relation_of: str | None = None  # "mãe da Larissa" -> "Larissa" (a relação é com essa pessoa, não com o dono)
    mention: bool = False  # só citou alguém ("minha noiva Lari está no quarto"): cria/relaciona a pessoa, sem rosto
    present: bool | None = None  # False quando o texto diz que a pessoa não está aqui

    def label(self) -> str:
        return f"{self.name} ({self.relation})" if self.relation else self.name


def _clean_name(raw: str) -> str | None:
    name = raw.strip(" ,.!?;:'\"").split()[0] if raw.strip() else ""
    if len(name) < 2 or fold_text(name) in _NOT_NAMES:
        return None
    return name[0].upper() + name[1:]


def _relation(text: str, settings: Settings | None) -> str | None:
    folded = fold_text(text)
    m = _RELATION_RE.search(folded)
    if not m:
        return None
    rel = m.group("rel")
    if rel in ("dono", "dona"):
        return "dono"
    return RELATION_WORDS.get(rel, rel)


def _relation_of(text: str, name: str) -> str | None:
    """'sou a Ana, mãe da Larissa' -> 'Larissa'; None quando a relação é com o dono ou não foi dita."""
    m = _RELATION_OF_RE.search(text)
    if not m:
        return None
    of = m.group("of")
    if fold_text(of) == fold_text(name) or fold_text(of) in _NOT_NAMES:
        return None
    return of


def is_owner_name(name: str, settings: Settings) -> bool:
    cands = [settings.owner_name, *[a.strip() for a in settings.owner_aliases.split(",") if a.strip()]]
    n = fold_text(name)
    for c in cands:
        c = fold_text(c)
        if c and (n == c or n.startswith(c) or c.startswith(n)):
            return True
    return False


def parse_introduction(text: str, settings: Settings | None = None) -> Introduction | None:
    """Acha UMA apresentação no texto (a mais relevante). Ex.: 'oi, sou a Larissa, noiva do Leo' → Larissa (noiva)."""
    intros = parse_introductions(text, settings)
    if not intros:
        return None
    others = [i for i in intros if not i.about_self and not i.mention]
    selfs = [i for i in intros if i.about_self]
    return (others or selfs or intros)[0]


def _relation_near(text: str, m: re.Match) -> str | None:
    """Relação dita junto do nome (na mesma oração), para não pegar a relação de outra pessoa citada na mesma fala."""
    window = text[max(0, m.start() - 40): m.end() + 45]
    # corta na próxima citação de parente de OUTRA pessoa ("... e minha noiva Lari")
    after = text[m.end(): m.end() + 45]
    cut = re.search(r"\s+e\s+(?:minha|meu|a|o)\s", after)
    if cut:
        window = text[max(0, m.start() - 40): m.end() + cut.start()]
    return _relation(window, None)


def _negated(text: str, m: re.Match) -> bool:
    """'não sou a Lari': a frase casada vem logo depois de um 'não'."""
    before = fold_text(text[max(0, m.start() - 8): m.start()])
    return bool(re.search(r"\bnao\s*$", before))


def parse_introductions(text: str, settings: Settings | None = None) -> list[Introduction]:
    """Todas as apresentações/citações de uma fala: 'eu sou o Leo e minha noiva Lari está lá no quarto' →
    [Leo (dono, ele mesmo), Lari (noiva, só citada, ausente)]."""
    out: list[Introduction] = []
    if not text:
        return out
    seen: set[str] = set()
    absent = bool(_ABSENT_RE.search(text))
    for pat in _SELF_PATTERNS:
        found = False
        for m in pat.finditer(text):
            if _negated(text, m):
                continue
            name = _clean_name(m.group("name"))
            if name and fold_text(name) not in seen:
                rel = _relation_near(text, m)
                if settings is not None and is_owner_name(name, settings):
                    rel = "dono"
                out.append(Introduction(name=name, relation=rel, about_self=True, relation_of=_relation_of(text, name)))
                seen.add(fold_text(name))
                found = True
                break
        if found:
            break
    for pat in _OTHER_PATTERNS:
        m = pat.search(text)
        if m:
            name = _clean_name(m.group("name"))
            if name and fold_text(name) not in seen:
                out.append(Introduction(name=name, relation=_relation_near(text, m), about_self=False, relation_of=_relation_of(text, name),
                                        present=False if absent else None))
                seen.add(fold_text(name))
            break
    for pat in _MENTION_PATTERNS:
        for m in pat.finditer(text):
            name = _clean_name(m.group("name"))
            if not name or fold_text(name) in seen:
                continue
            rel = RELATION_WORDS.get(fold_text(m.group("relword")), fold_text(m.group("relword")))
            out.append(Introduction(name=name, relation=rel, about_self=False, relation_of=_relation_of(text, name), mention=True, present=False))
            seen.add(fold_text(name))
    return out


def parse_denial(text: str) -> str | None:
    """'eu não sou a Lari' → 'Lari' (a pessoa está corrigindo uma associação errada)."""
    for pat in _DENY_PATTERNS:
        m = pat.search(text or "")
        if m:
            return _clean_name(m.group("name"))
    return None


class IdentityLinker:
    """Liga apresentações aos rostos da câmera e à memória de pessoas."""

    def __init__(self, agent: Agent, perception: Perception, settings: Settings) -> None:
        self.agent, self.perception, self.s = agent, perception, settings
        # câmera do próprio robô (padrão) ou de um aparelho (brain/home): quem se apresenta por um celular não está "na sala"
        self.physical = True
        self.via_intro, self.via_camera = "apresentação", "câmera"
        self.on_enroll = None  # callback(entity) depois de guardar um rosto (o modo casa recarrega os rostos de todos)
        self._recent: dict[str, float] = {}  # nome -> quando cadastrou (evita duplicar tool + regex)
        self.last_audio: tuple[np.ndarray, int, float] | None = None  # (áudio do último turno, taxa, quando)

    def set_last_audio(self, audio: np.ndarray, sr: int) -> None:
        """Áudio do turno que acabou de terminar: se a pessoa se apresentar, essa é a voz dela."""
        self.last_audio = (np.asarray(audio, dtype=np.float32), sr, time.time())

    def enroll(self, name: str, relation: str | None = None, *, about_self: bool = True, age: int | None = None,
               relation_of: str | None = None, present: bool | None = None, mention: bool = False) -> tuple[Entity | None, str]:
        """Cadastra (ou reforça) o rosto visível para `name`. Retorna (entidade, mensagem para o modelo).
        `age` (quando dita) vai para o grafo e, se for criança, liga o modo parental para ela.
        `relation_of`: a relação é com essa pessoa ('mãe da Larissa'), não com o dono.
        `present=False`/`mention`: a pessoa foi só citada ou não está aqui — cria/relaciona, mas NUNCA liga o rosto de quem fala a ela."""
        name = name.strip()
        if not name:
            return None, "não entendi o nome"
        store = self.agent.store
        # sentidos: "sou a Larissa" com a cara (e a voz) do Leo na câmera é brincadeira, não cadastro
        if about_self:
            claim = self._check_false_identity(name)
            if claim is not None:
                return claim
        if is_owner_name(name, self.s) or relation == "dono":
            entity = self.agent.kb.ensure_owner()
        else:
            # relação dita por quem fala: "sou a Larissa, noiva do Leo" -> noiva do dono; "sou a Ana, mãe da Larissa" -> da Larissa;
            # "essa é a Ana, minha mãe" dito por quem não é o dono -> mãe de quem fala
            anchor = self.agent.speaker if (about_self is False and relation) else self.agent.owner
            if relation and relation_of:
                if is_owner_name(relation_of, self.s):
                    anchor = self.agent.owner
                else:
                    other = self.agent.kb.resolve_person(relation_of, speaker=self.agent.speaker)
                    anchor = other or anchor
            entity = self.agent.kb.resolve_person({"nome": name, "relacao": relation, "de": anchor.name} if relation else {"nome": name},
                                                   speaker=anchor) or store.find_entity(name) or store.add_entity(name)

        recent = time.time() - self._recent.get(fold_text(name), 0.0) < 15.0
        emb, why_not = self._face_for(entity, about_self=about_self, present=present, mention=mention)
        msg: str
        if mention or present is False:
            msg = f"Anotado: {entity.label}." + (" Quando essa pessoa aparecer na câmera e se apresentar, eu associo o rosto." if not mention else "")
        elif emb is None:
            msg = f"Anotado que é {entity.label}, mas {why_not or 'não estou vendo um rosto na câmera para guardar'}."
        elif recent:
            msg = f"Já tinha acabado de guardar o rosto de {entity.label}."
        else:
            store.add_face(entity.id, emb)  # type: ignore[arg-type]
            n = store.count_faces(entity.id)  # type: ignore[arg-type]
            self.perception.reload_faces(store)
            adopted = self.perception.adopt_identity(entity.id, entity.name)  # type: ignore[arg-type]
            if not adopted:
                self.perception.forget_tracks()
            self._recent[fold_text(name)] = time.time()
            if self.on_enroll is not None:
                self.on_enroll(entity)
            msg = f"Agora eu sei que quem está na câmera é {entity.label} ({n} amostra{'s' if n > 1 else ''} de rosto)."
        # voz: quem se apresenta acabou de falar — a voz do turno vira amostra dessa pessoa
        voiceid = getattr(self.agent, "voiceid", None)
        if about_self and voiceid is not None and self.last_audio is not None and time.time() - self.last_audio[2] < 30.0:
            audio, sr, _ = self.last_audio
            n_voice = voiceid.enroll(entity, audio, sr, source="apresentacao")
            if n_voice:
                msg += f" Voz guardada ({n_voice} amostra{'s' if n_voice > 1 else ''}): vou reconhecer {entity.name} pela voz."
                self.agent.set_voice_speaker(entity, None, via=self.via_intro)
            self.last_audio = None
        if mention or present is False:  # só citada / não está aqui: memória sim, presença não
            self.agent.observe(f"{self.agent.speaker.name} falou de {entity.label}" + (" (não está aqui)" if present is False else ""))
            if age is not None:
                child = self.agent.parental.set_age(entity, age)
                if child is not None:
                    msg += f" {entity.name} tem {age} anos: modo criança ligado (amigo da mesma idade)."
            return entity, msg
        # presença: troca o 'desconhecido' pela pessoa (sem esperar o próximo evento da câmera)
        others = [p.entity for p in self.agent.presence if p.entity is not None and p.entity.id != entity.id]
        if about_self:  # quem fala é esta pessoa: uma voz "desconhecida" anterior deixa de valer
            vs = self.agent.voice_speaker
            if vs is not None and (vs.unknown or not self.physical):
                self.agent.set_voice_speaker(entity, None, via=self.via_intro)
        if (about_self or emb is not None) and self.physical:
            self.agent.set_presence([*others, entity])
        self.agent.observe(f"{entity.label} se apresentou" if about_self else f"{self.agent.speaker.name} apresentou {entity.label}")
        self.agent.parental.note_introduction(entity)  # "ele tem 12 anos" logo depois se refere a essa pessoa
        if age is not None:
            child = self.agent.parental.set_age(entity, age)
            if child is not None:
                msg += f" {entity.name} tem {age} anos: modo criança ligado (amigo da mesma idade)."
        return entity, msg

    def _face_for(self, entity: Entity, *, about_self: bool, present: bool | None, mention: bool) -> tuple[np.ndarray | None, str]:
        """Qual rosto da câmera pertence a quem está sendo apresentado — ou nenhum, com o motivo.

        Quem fala apresenta outra pessoa: só serve um rosto que NÃO seja o de quem fala (o rosto de quem fala é o reconhecido
        como ela, ou o único rosto quando ela acabou de se apresentar). Pessoa citada/ausente: nunca."""
        if mention or present is False:
            return None, "a pessoa não está aqui"
        _, faces = self.perception.snapshot()
        with_emb = [f for f in faces if f.embedding is not None]  # do maior para o menor
        if not with_emb:
            return None, "não estou vendo um rosto na câmera para guardar"
        if about_self:
            unknown = [f for f in with_emb if f.entity_id is None]
            mine = [f for f in with_emb if f.entity_id == entity.id]
            pick = (mine or unknown or with_emb)[0]
            return pick.embedding, ""
        speaker = self.agent.speaker
        just_introduced = time.time() - self._recent.get(fold_text(speaker.name), 0.0) < 120.0
        candidates = [f for f in with_emb if f.entity_id is None]
        if len(with_emb) == 1:
            only = with_emb[0]
            if only.entity_id is not None and only.entity_id != entity.id:
                who = self.agent.store.get_entity(only.entity_id)
                return None, f"o único rosto na câmera é de {who.name if who else 'outra pessoa'}, não da pessoa apresentada"
            if only.entity_id is None and (just_introduced or (self.agent.voice_speaker is not None and self.agent.voice_speaker.entity is not None
                                                                and self.agent.voice_speaker.entity.id == speaker.id)):
                return None, f"o único rosto na câmera parece ser o de {speaker.name}, que está falando"
        if not candidates:
            return None, "não vejo outra pessoa além de quem já conheço"
        return candidates[0].embedding, ""

    def deny(self, name: str) -> tuple[Entity | None, str] | None:
        """'Eu não sou a Lari': desfaz a última associação de rosto feita para essa pessoa e refaz a presença."""
        entity = self.agent.store.find_entity(name)
        if entity is None or entity.id is None:
            return None, f"Entendi, você não é {name} — e eu nem tinha {name} cadastrado(a) com rosto."
        removed = self.agent.store.delete_latest_faces(entity.id, n=1, within_s=1800.0)
        if removed:
            self.perception.reload_faces(self.agent.store)
            self.perception.forget_tracks()
        self._recent.pop(fold_text(name), None)
        self.agent.presence = [p for p in self.agent.presence if p.entity is None or p.entity.id != entity.id]
        self.agent.observe(f"{self.agent.speaker.name} corrigiu: não é {entity.name}")
        return entity, (f"Desculpa! Apaguei a associação do rosto com {entity.name}." if removed else f"Entendi: quem está aqui não é {entity.name}.")

    def _check_false_identity(self, claimed: str) -> tuple[Entity | None, str] | None:
        """Um único rosto na câmera, reconhecido como outra pessoa conhecida (e a voz concordando) -> identidade falsa."""
        senses = getattr(self.agent, "senses", None)
        if senses is None or not self.perception.engine.recognizes:
            return None
        _, faces = self.perception.snapshot()
        with_emb = [f for f in faces if f.embedding is not None]
        if len(with_emb) != 1:
            return None
        eid, _, _ = self.perception.identify(with_emb[0].embedding)
        camera_entity = self.agent.store.get_entity(eid) if eid is not None else None
        if camera_entity is None:
            return None
        vs = self.agent.voice_speaker
        voice_entity, voice_score, threshold = None, None, None
        voiceid = getattr(self.agent, "voiceid", None)
        if vs is not None and vs.fresh(self.s.voice_id_ttl_s) and vs.via.startswith("voz") and vs.entity is not None:
            voice_entity, voice_score = vs.entity, vs.score
            threshold = voiceid.threshold if voiceid is not None else None
        elif vs is not None and vs.fresh(self.s.voice_id_ttl_s) and vs.unknown:
            return None  # voz desconhecida com rosto conhecido: pode ser outra pessoa fora do quadro falando
        inc = senses.on_claim(claimed, camera_entity, len(with_emb), voice_entity, voice_score, threshold)
        if inc is None:
            return None
        self.agent.observe(f"{camera_entity.name} disse ser '{claimed}' (brincadeira: rosto{' e voz' if voice_entity else ''} são de {camera_entity.name})")
        self.agent.set_voice_speaker(camera_entity, voice_score, via=self.via_camera)
        return camera_entity, (f"Não cadastrei: quem está na câmera é {camera_entity.label} (rosto reconhecido"
                               f"{' e a voz também' if voice_entity else ''}), mas disse ser '{claimed}'. Trate como brincadeira de {camera_entity.name}.")

    def handle_text(self, text: str, speaker: Entity | None = None) -> tuple[Entity | None, str] | None:
        """Se o texto for uma apresentação (ou correção), cadastra e devolve (entidade, mensagem); senão None.
        'eu sou o Leo e minha noiva Lari está lá no quarto' → Leo ganha rosto+voz; Lari vira pessoa (noiva), sem rosto.
        Uma idade dita junto ("esse é meu filho Pedro, tem 12 anos") liga o modo criança."""
        from brain.parental import parse_age

        results: list[tuple[Entity | None, str]] = []
        denied = parse_denial(text)
        if denied:
            out = self.deny(denied)
            if out is not None:
                results.append(out)
        intros = parse_introductions(text, self.s)
        if not intros and not results:
            return None
        age = parse_age(text) if self.s.parental_enabled else None
        for intro in intros:
            # a idade dita vale para a pessoa apresentada/citada, não para quem fala
            intro_age = age if (not intro.about_self or len(intros) == 1) else None
            results.append(self.enroll(intro.name, intro.relation, about_self=intro.about_self, age=intro_age, relation_of=intro.relation_of,
                                       present=intro.present, mention=intro.mention))
        if not results:
            return None
        # a entidade "principal" é quem se apresentou (ou foi apresentado); a correção vem antes só na mensagem
        ordered = results[1:] + results[:1] if denied and len(results) > 1 else results
        entity = next((e for e, _ in ordered if e is not None), None)
        return entity, " ".join(m for _, m in results if m)
