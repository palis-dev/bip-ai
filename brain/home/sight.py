"""Quem está falando por um aparelho: o Bip olha pela câmera dele.

Cada celular/tablet com o app aberto manda, de tempos em tempos, um quadro pequeno da câmera frontal (`POST /api/home/see`).
O notebook detecta e reconhece o rosto ali mesmo (YuNet + SFace, os mesmos rostos da memória; o quadro não é guardado) e
mantém, por aparelho, quem está na frente dele agora — com histerese, para um quadro ruim não trocar a pessoa.

Na hora de uma fala, a ordem de confiança é:
1. o rosto na câmera do aparelho (há menos de alguns segundos)        → `aparelho:câmera`
2. a voz da fala (o aparelho manda o áudio de cada fala ao notebook)  → `aparelho:voz` — reconhecida, é essa pessoa;
   claramente de ninguém conhecido, o Bip sabe que não sabe (não vale o dono do aparelho: outra pessoa pegou o celular)
3. quem acabou de dizer quem é por este aparelho ("sou a Lari")       → `aparelho:apresentação`
4. o dono do aparelho (descoberto pela conversa ou pela câmera)       → `aparelho`
5. ninguém: o Bip sabe que não sabe e pergunta com naturalidade

Apresentações feitas por um aparelho guardam o rosto que A CÂMERA DELE vê (não o da câmera do notebook) e frases como
"esse celular é meu" / "esse iPad é da Lari" ensinam de quem é o aparelho (`devices.py`).
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from brain.memory.store import fold_text
from brain.sim.identity import IdentityLinker, _clean_name
from brain.sim.perception import Perception

from .devices import DeviceRegistry, of_word

FRESH_S = 6.0  # um rosto visto há menos que isso decide quem fala
FRAME_FRESH_S = 5.0  # a câmera do aparelho está ligada (para perguntas visuais e `olhar`)
VOICE_FRESH_S = 25.0
CLAIM_PENDING_S = 600.0  # "esse celular é meu" de alguém que ainda não disse o nome: vale quando a pessoa se apresentar
MIN_FACE_FRAC = 0.09  # rosto menor que isso (em relação à largura do quadro) é gente ao fundo, não quem segura o aparelho

DEV = (r"(?:celular|telefone|tel|iphone|ipad|tablet|aparelho|smartphone|android|galaxy|notebook|computador|tv|televis[ãa]o|"
       r"pc|kindle|xiaomi|motorola)")
NAME = r"(?P<name>[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'\-]{1,30})"
_DEM = r"(?:ess[ea]|est[ea]|o|a)"
_CLAIMS = [  # (regex, quem: "mine" | "name")
    (re.compile(rf"\b{_DEM}\s+{DEV}(?:\s+aqui)?\s+(?P<neg>n[ãa]o\s+)?(?:[ée]|eh)\s+(?:o\s+|a\s+)?(?:meu|minha)\b", re.I), "mine"),
    (re.compile(rf"\b(?:ess[ea]|est[ea])\s+(?:aqui\s+)?(?P<neg>n[ãa]o\s+)?(?:[ée]|eh)\s+(?:o\s+|a\s+)?(?:meu|minha)\s+{DEV}\b", re.I), "mine"),
    (re.compile(rf"\b(?:t[ôo]|estou|to)\s+(?:falando|usando|aqui)\s+(?:pelo|no|do|com\s+o)\s+meu\s+{DEV}\b", re.I), "mine"),
    (re.compile(rf"\b(?:meu|minha)\s+{DEV}\s+(?:[ée]|eh)\s+(?:ess[ea]|est[ea])\b", re.I), "mine"),
    (re.compile(rf"\b{_DEM}\s+{DEV}(?:\s+aqui)?\s+(?P<neg>n[ãa]o\s+)?(?:[ée]|eh)\s+d[oa]\s+{NAME}", re.I), "name"),
    (re.compile(rf"\b(?:ess[ea]|est[ea])\s+(?:aqui\s+)?(?P<neg>n[ãa]o\s+)?(?:[ée]|eh)\s+o\s+{DEV}\s+d[oa]\s+{NAME}", re.I), "name"),
    (re.compile(rf"\b(?:t[ôo]|estou|to)\s+(?:usando|com|falando\s+pelo)\s+o\s+{DEV}\s+d[oa]\s+{NAME}", re.I), "name"),
    (re.compile(rf"\b(?:peguei|emprestei)\s+o\s+{DEV}\s+d[oa]\s+{NAME}", re.I), "name"),
]


@dataclass
class Claim:
    mine: bool  # "é meu" (de quem fala) × "é da Lari"
    name: str | None = None
    negated: bool = False


def parse_device_claim(text: str) -> Claim | None:
    """'esse celular é meu' → Claim(mine); 'esse iPad é da Lari' → Claim(name='Lari'); 'esse celular não é meu' → negated."""
    for pat, kind in _CLAIMS:
        m = pat.search(text or "")
        if not m:
            continue
        neg = bool(m.groupdict().get("neg"))
        if kind == "mine":
            return Claim(mine=True, negated=neg)
        name = _clean_name(m.group("name"))
        if name and fold_text(name) not in ("ele", "ela", "voce", "vc", "casa", "sala", "quarto", "cozinha"):
            return Claim(mine=False, name=name, negated=neg)
    return None


@dataclass
class Speaker:
    entity: Any = None
    unknown: bool = False
    via: str = "aparelho"
    score: float | None = None


class _LockedEngine:
    """O mesmo detector para todos os aparelhos (o do OpenCV não é seguro entre threads)."""

    def __init__(self, engine) -> None:
        self.engine = engine
        self.lock = threading.Lock()

    @property
    def recognizes(self) -> bool:
        return bool(getattr(self.engine, "recognizes", False))

    def detect(self, frame):
        with self.lock:
            return self.engine.detect(frame)


class DevicePerception(Perception):
    """A câmera de um aparelho: detecção própria, mas os rostos conhecidos são os mesmos da percepção do robô."""

    def __init__(self, main: Perception, engine) -> None:
        super().__init__(engine, match_threshold=main.match_threshold, debounce_frames=1, absence_frames=6, cooldown_s=60.0)
        self.main = main

    def reload_faces(self, store) -> int:
        return self.main.reload_faces(store)

    def identify(self, embedding: np.ndarray):
        return self.main.identify(embedding)


class DeviceLinker(IdentityLinker):
    """Apresentações feitas por um aparelho: o rosto é o que a câmera DELE vê, e a pessoa não está "na sala" do robô."""

    def __init__(self, hub: "SightHub", did: str, perception: DevicePerception) -> None:
        super().__init__(hub.agent, perception, hub.s)
        self.hub, self.did = hub, did
        self.physical = False
        self.via_intro, self.via_camera = "aparelho:apresentação", "aparelho:câmera"
        self.on_enroll = lambda _e: hub.faces_changed()

    def enroll(self, name, relation=None, *, about_self=True, age=None, relation_of=None, present=None, mention=False):
        entity, msg = super().enroll(name, relation, about_self=about_self, age=age, relation_of=relation_of, present=present, mention=mention)
        if entity is not None and about_self and not mention and present is not False and getattr(entity, "id", None) is not None:
            extra = self.hub.after_intro(self.did, entity)
            if extra:
                msg = f"{msg} {extra}"
        return entity, msg

    def handle_text(self, text, speaker=None):
        out = super().handle_text(text, speaker)
        claim = self.hub.claim_text(self.did, text)
        if claim is None:
            return out
        if out is None:
            return claim
        return out[0] or claim[0], f"{out[1]} {claim[1]}"


@dataclass
class _State:
    perception: DevicePerception
    linker: DeviceLinker
    cam_id: int | None = None
    cam_name: str | None = None
    cam_unknown: bool = False
    cam_sim: float = 0.0
    cam_at: float = 0.0  # último quadro com o rosto de quem segura o aparelho
    frame_at: float = 0.0  # último quadro recebido (com ou sem rosto)
    faces: int = 0
    ident: bool = True  # câmera frontal (identificar quem fala); False quando o aparelho só empresta a câmera traseira
    cand: tuple[str, int] = ("", 0)
    voice: Any = None
    voice_at: float = 0.0
    intro: Any = None
    intro_at: float = 0.0
    claim_at: float = 0.0
    face: tuple[float, float, float] | None = None  # centro (x, y) e largura do rosto principal, de 0 a 1
    sighting_at: dict = field(default_factory=dict)


class SightHub:
    def __init__(self, agent, settings, registry: DeviceRegistry, main: Perception, engine=None, *, publish=None) -> None:
        self.agent, self.s, self.registry, self.main = agent, settings, registry, main
        self.engine = _LockedEngine(engine if engine is not None else main.engine)
        self.publish = publish or (lambda _k, _d: None)
        self._states: dict[str, _State] = {}
        self._lock = threading.Lock()

    @property
    def recognizes(self) -> bool:
        return self.engine.recognizes

    # ------------------------------------------------------------------ estado por aparelho
    def state(self, did: str) -> _State:
        with self._lock:
            st = self._states.get(did)
            if st is None:
                per = DevicePerception(self.main, self.engine)
                st = self._states[did] = _State(perception=per, linker=DeviceLinker(self, did, per))
            return st

    def faces_changed(self) -> None:
        """Um rosto novo foi guardado (por qualquer aparelho): os rastros antigos dos aparelhos deixam de valer."""
        with self._lock:
            states = list(self._states.values())
        for st in states:
            st.perception.forget_tracks()

    # ------------------------------------------------------------------ olhar
    def see(self, device, frame: np.ndarray, *, ident: bool = True) -> dict:
        """Um quadro da câmera do aparelho: quem está na frente dele agora."""
        st = self.state(device.id)
        now = time.time()
        st.frame_at, st.ident = now, ident
        st.perception.step(frame, now)
        _, faces = st.perception.snapshot()
        st.faces = len(faces)
        if not ident:
            return self.view(device)
        w = frame.shape[1] if frame is not None and frame.ndim >= 2 else 1
        h = frame.shape[0] if frame is not None and frame.ndim >= 2 else 1
        main = next((f for f in faces if f.box[2] >= MIN_FACE_FRAC * w), None)  # o maior rosto (já vêm em ordem)
        if main is not None:
            x, y, bw, bh = main.box
            st.face = ((x + bw / 2) / w, (y + bh / 2) / h, bw / w)
        if main is None or (main.embedding is None and not self.recognizes):
            if main is not None:  # detecta, mas não reconhece (sem SFace): sabe que há alguém
                self._switch(st, None, None, True, 0.0, now)
            return self.view(device)
        key = f"e{main.entity_id}" if main.entity_id is not None else "?"
        cur = f"e{st.cam_id}" if st.cam_id is not None else ("?" if st.cam_unknown else "")
        stale = now - st.cam_at > 4.0
        if key == cur:
            st.cam_at, st.cam_sim, st.cand = now, main.similarity, ("", 0)
        else:
            n = st.cand[1] + 1 if st.cand[0] == key else 1
            st.cand = (key, n)
            need = 2 if main.entity_id is not None else 3
            if stale or n >= need:
                self._switch(st, main.entity_id, main.name, main.entity_id is None, main.similarity, now, device=device)
        if st.cam_id is not None and now - st.sighting_at.get(st.cam_id, 0.0) > 10.0:
            st.sighting_at[st.cam_id] = now
            ent = self.agent.store.get_entity(st.cam_id)
            if self.registry.note_sighting(device.id, st.cam_id, st.cam_name, getattr(ent, "gender", None)):
                self.publish("home", {"kind": "dono", "device": device.public()})
        return self.view(device)

    def _switch(self, st: _State, eid, name, unknown: bool, sim: float, now: float, *, device=None) -> None:
        changed = (st.cam_id, st.cam_unknown) != (eid, unknown)
        st.cam_id, st.cam_name, st.cam_unknown, st.cam_sim, st.cam_at, st.cand = eid, name, unknown, sim, now, ("", 0)
        if changed and device is not None:
            self.publish("home", {"kind": "visto", "device_id": device.id, "person": {"id": eid, "name": name} if eid else None,
                                  "unknown": unknown})

    def stop_camera(self, device) -> None:
        st = self.state(device.id)
        st.frame_at = st.cam_at = 0.0
        st.cam_id, st.cam_unknown = None, False

    def view(self, device) -> dict:
        """O que o app mostra: quem o Bip está vendo por este aparelho e quem ele acha que está falando."""
        st = self.state(device.id)
        now = time.time()
        live = now - st.frame_at < FRAME_FRESH_S
        sees = live and now - st.cam_at < FRESH_S and (st.cam_id is not None or st.cam_unknown)
        sp = self.who(device)
        face = st.face if (sees and st.face is not None) else None
        return {"camera": live, "faces": st.faces if live else 0, "recognizes": self.recognizes,
                "face": {"x": round(face[0], 3), "y": round(face[1], 3), "w": round(face[2], 3)} if face else None,
                "sees": ({"id": st.cam_id, "name": st.cam_name, "unknown": st.cam_unknown, "similarity": round(st.cam_sim, 3)} if sees else None),
                "speaker": ({"id": sp.entity.id, "name": sp.entity.name} if sp.entity is not None else None), "via": sp.via,
                "unknown": sp.unknown, "device": device.public()}

    # ------------------------------------------------------------------ ouvir
    def note_voice(self, device, audio: np.ndarray, sr: int) -> Any:
        """A voz de uma fala (o aparelho gravou e mandou): quem é pela voz, e a amostra fica pronta para uma apresentação."""
        st = self.state(device.id)
        st.linker.set_last_audio(audio, sr)
        voiceid = getattr(self.agent, "voiceid", None)
        if voiceid is None:
            return None
        try:
            match = voiceid.identify(audio, sr)
        except Exception:  # noqa: BLE001 - reconhecimento de voz nunca derruba a conversa
            return None
        st.voice, st.voice_at = match, time.time()
        return match

    # ------------------------------------------------------------------ quem fala
    def who(self, device) -> Speaker:
        st = self.state(device.id)
        now = time.time()
        store = self.agent.store
        if st.ident and now - st.cam_at < FRESH_S and now - st.frame_at < FRAME_FRESH_S:
            if st.cam_id is not None:
                ent = store.get_entity(st.cam_id)
                if ent is not None:
                    return Speaker(ent, False, "aparelho:câmera", st.cam_sim)
            elif st.cam_unknown:
                owner = self._device_owner(device)
                if owner is not None and not store.count_faces(owner.id):  # o rosto do dono do aparelho ainda não foi guardado
                    return Speaker(owner, False, "aparelho", None)
                return Speaker(None, True, "aparelho:câmera", None)
        m = st.voice
        if m is not None and now - st.voice_at < VOICE_FRESH_S:
            decision = getattr(m, "decision", "")
            if decision == "conhecido" and m.entity_id is not None:
                ent = store.get_entity(m.entity_id)
                if ent is not None:
                    return Speaker(ent, False, "aparelho:voz", m.score)
            elif decision == "desconhecido" and st.voice_at > st.intro_at:
                # voz de ninguém que o Bip conhece, e a câmera não reconheceu um rosto: não é o dono do aparelho quem fala.
                # Só vale se o Bip conhece a voz de quem ele presumiria (o dono do aparelho); sem amostras dela, a voz não desmente nada.
                # (Quem acabou de se apresentar por aqui continua valendo: a voz dela foi guardada na apresentação.)
                presumed = self._device_owner(device)
                voiceid = getattr(self.agent, "voiceid", None)
                if presumed is None or (voiceid is not None and voiceid.trusted_samples(presumed.id) >= 2):
                    return Speaker(None, True, "aparelho:voz", m.score)
        if st.intro is not None and now - st.intro_at < self.s.voice_id_ttl_s:
            return Speaker(st.intro, False, "aparelho:apresentação", None)
        owner = self._device_owner(device)
        if owner is not None:
            return Speaker(owner, False, "aparelho", None)
        return Speaker(None, True, "aparelho", None)

    def _device_owner(self, device):
        if device.owner_id is None:
            return None
        return self.agent.store.get_entity(device.owner_id)

    def sees(self, device, entity_id: int | None) -> bool:
        st = self.state(device.id)
        now = time.time()
        return bool(entity_id is not None and st.cam_id == entity_id and now - st.cam_at < 120.0)

    def apply(self, device) -> Speaker:
        """Com o cadeado do agente: diz ao cérebro quem está falando e por onde (bloco Agora)."""
        a = self.agent
        if device is None:  # o próprio notebook: vale a câmera e a voz do robô
            vs = a.voice_speaker
            if vs is not None and vs.via.startswith("aparelho"):
                a.voice_speaker = None
            a.channel_note = None
            a.turn_device = None
            return Speaker(None, False, "notebook", None)
        sp = self.who(device)
        a.set_voice_speaker(sp.entity, sp.score, via=sp.via, unknown=sp.unknown)
        a.channel_note = self.note(device, sp)
        a.turn_device = device
        return sp

    def note(self, device, sp: Speaker) -> str:
        st = self.state(device.id)
        now = time.time()
        parts = [f"Você está falando por um aparelho ({device.label}): a voz sai dele, e quem fala pode estar em outro cômodo."]
        live = now - st.frame_at < FRAME_FRESH_S and st.ident
        if sp.unknown and sp.via == "aparelho:voz":
            parts.append("A voz de quem fala não é de ninguém que você conhece.")
        if not live:
            parts.append("A câmera dele não está ligada agora.")
        elif now - st.cam_at < FRESH_S and st.cam_id is not None:
            parts.append(f"A câmera dele mostra {st.cam_name} segurando o aparelho.")
        elif now - st.cam_at < FRESH_S and st.cam_unknown:
            parts.append("A câmera dele mostra um rosto que você ainda não conhece.")
            if sp.entity is not None and sp.via == "aparelho":
                parts.append(f"O aparelho é de {sp.entity.name} e você ainda não guardou o rosto dela(e) — deve ser {sp.entity.name}; "
                             "se fizer sentido, confirme com leveza e, quando a pessoa disser quem é, chame `apresentar`.")
        else:
            parts.append("A câmera dele não está vendo ninguém agora.")
        if device.owner_id is None:
            parts.append("Você ainda não sabe de quem é este aparelho; se surgir naturalmente (sem insistir), pergunte — "
                         "quando alguém disser de quem é, chame `este_aparelho`.")
        elif sp.entity is not None and sp.entity.id != device.owner_id:
            parts.append(f"O aparelho é de {device.owner_name}, mas quem está falando agora é {sp.entity.name}.")
        return " ".join(parts)

    # ------------------------------------------------------------------ apresentações e "é meu"
    def perception_for(self, device) -> Perception:
        if device is None:
            return self.main
        st = self.state(device.id)
        return st.perception if time.time() - st.frame_at < FRAME_FRESH_S else self.main

    def linker_for(self, device):
        return self.state(device.id).linker if device is not None else None

    def after_intro(self, did: str, entity) -> str | None:
        """Alguém disse quem é por este aparelho: passa a ser quem fala; e o aparelho sem dono ganha um provável dono."""
        st = self.state(did)
        now = time.time()
        st.intro, st.intro_at = entity, now
        if now - st.cam_at < FRESH_S and st.cam_unknown:  # o rosto que a câmera mostrava agora tem nome
            st.cam_id, st.cam_name, st.cam_unknown, st.cam_at = entity.id, entity.name, False, now
        dev = self.registry.get(did)
        if dev is None:
            return None
        seen = st.cam_id == entity.id and now - st.cam_at < FRESH_S
        if now - st.claim_at < CLAIM_PENDING_S:  # "esse celular é meu" veio antes do nome
            st.claim_at = 0.0
            self.registry.set_owner(did, entity.id, entity.name, how="disse", gender=entity.gender, seen=seen)
            self.publish("home", {"kind": "dono", "device": dev.public()})
            return f"Anotado: este aparelho é {of_word(entity.gender)} {entity.name}."
        if dev.owner_id is None:
            self.registry.set_owner(did, entity.id, entity.name, how="apresentação", gender=entity.gender, seen=seen)
            self.publish("home", {"kind": "dono", "device": dev.public()})
        return None

    def claim_text(self, did: str, text: str) -> tuple[Any, str] | None:
        c = parse_device_claim(text)
        if c is None:
            return None
        return self.claim(did, mine=c.mine, name=c.name, negated=c.negated)

    def claim(self, did: str, *, mine: bool = False, name: str | None = None, negated: bool = False) -> tuple[Any, str]:
        """Com o cadeado do agente. 'é meu' (de quem fala) / 'é da Lari' / 'não é meu'."""
        dev = self.registry.get(did)
        if dev is None:
            return None, "não sei que aparelho é este"
        a = self.agent
        sp = self.who(dev)
        if mine:
            target = sp.entity if not sp.unknown else None
        else:
            target = a.kb.resolve_person(name or "", speaker=sp.entity or a.owner) if name else None
        if negated:
            if dev.owner_id is not None and (target is None or target.id == dev.owner_id):
                self.registry.set_owner(did, None)
                self.publish("home", {"kind": "dono", "device": dev.public()})
                return None, "Anotado: o aparelho não é dessa pessoa — vou descobrir de quem é."
            return None, "Anotado."
        if target is None:
            if mine:
                self.state(did).claim_at = time.time()
                return None, "A pessoa disse que o aparelho é dela, mas você ainda não sabe quem ela é: pergunte o nome."
            return None, "Não entendi de quem é o aparelho."
        st = self.state(did)
        seen = st.cam_id == target.id and time.time() - st.cam_at < FRESH_S
        self.registry.set_owner(did, target.id, target.name, how="disse", gender=target.gender, seen=seen)
        self.publish("home", {"kind": "dono", "device": dev.public()})
        return target, f"Anotado: este aparelho ({dev.kind_label}) é {of_word(target.gender)} {target.name}."
