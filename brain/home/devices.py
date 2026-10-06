"""Aparelhos da casa — sem cadastro.

Qualquer celular, tablet, TV ou computador na rede de casa abre o Bip direto. Na primeira visita o aparelho ganha, em
silêncio, um identificador (cookie `<id>.<segredo>`; no disco fica só o hash do segredo) — é só para o Bip lembrar dele.

De quem é o aparelho o Bip descobre sozinho, como uma pessoa descobriria:
- alguém diz: "esse celular é meu", "esse iPad é da Lari", "tô usando o celular do Leo"      → dono (`disse`)
- alguém se apresenta por ele ("sou a Lari") e ele ainda não tem dono                       → provável dono (`apresentação`)
- a câmera dele vê sempre a mesma pessoa, em vários momentos diferentes                     → dono inferido (`câmera`)
- o dono da casa corrige em Ajustes › Aparelhos                                              → (`dono definiu`)

Mesmo assim, QUEM ESTÁ FALANDO em cada momento é decidido pela câmera do aparelho (o rosto na frente dele — ver
`sight.py`); o dono do aparelho só vale quando a câmera não vê ninguém.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

COOKIE = "bip_aparelho"
SESSION_GAP_S = 20 * 60  # vistas separadas por mais que isso contam como momentos diferentes
INFER_SESSIONS = 3  # momentos diferentes vendo a mesma pessoa para inferir o dono pela câmera
INFER_SHARE = 0.75  # ...e ela precisa ser a maioria clara
STRONG_HOW = ("disse", "dono definiu")  # o que a câmera sozinha não sobrescreve


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def device_kind(user_agent: str) -> str:
    ua = (user_agent or "").lower()
    if "iphone" in ua:
        return "iphone"
    if "ipad" in ua or ("macintosh" in ua and "mobile" in ua):
        return "ipad"
    if "android" in ua:
        return "tablet" if "mobile" not in ua else "android"
    if any(k in ua for k in ("smart-tv", "smarttv", "tizen", "webos", "appletv", "crkey", "bravia")):
        return "tv"
    if "macintosh" in ua or "mac os" in ua:
        return "mac"
    if "windows" in ua:
        return "pc"
    if "linux" in ua:
        return "pc"
    return "outro"


KIND_LABEL = {"iphone": "iPhone", "ipad": "iPad", "android": "celular", "tablet": "tablet", "tv": "TV", "mac": "Mac",
              "pc": "computador", "outro": "aparelho"}
HOW_LABEL = {"disse": "disse que é dele(a)", "apresentação": "se apresentou por ele", "câmera": "a câmera sempre mostra",
             "dono definiu": "definido pelo dono"}


def of_word(gender: str | None) -> str:
    g = (gender or "").upper()[:1]
    return "da" if g == "F" else "do" if g == "M" else "de"


def _theirs(gender: str | None) -> str:
    g = (gender or "").upper()[:1]
    return "dela" if g == "F" else "dele" if g == "M" else "dele(a)"


STALE_S = 30 * 86400  # aparelho que só abriu o app uma vez (aba anônima, visita) some depois de um mês


@dataclass
class Device:
    id: str
    token_hash: str
    kind: str = "outro"
    name: str = ""  # apelido opcional ("iPad da sala"); sem ele, o Bip chama pelo tipo e pelo dono
    created: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    last_ip: str = ""
    prefs: dict = field(default_factory=dict)
    owner_id: int | None = None
    owner_name: str | None = None
    owner_gender: str | None = None
    owner_how: str | None = None  # disse | apresentação | câmera | dono definiu
    owner_at: float | None = None
    owner_seen: bool = False  # a câmera deste aparelho já viu o rosto do dono dele (vale para o acesso de dono da casa)
    sightings: dict = field(default_factory=dict)  # "<entity_id>": {"name", "sessions", "frames", "last"}

    @property
    def kind_label(self) -> str:
        return KIND_LABEL.get(self.kind, "aparelho")

    @property
    def label(self) -> str:
        """Como o Bip chama o aparelho: 'iPad da sala', 'iPhone da Lari', 'um celular'."""
        if self.name:
            return self.name
        if self.owner_name:
            return f"{self.kind_label} {of_word(self.owner_gender)} {self.owner_name}"
        return self.kind_label

    @property
    def owner_summary(self) -> str:
        if not self.owner_id:
            return ""
        n = self.owner_name or "?"
        return {"disse": f"{n} disse que é {_theirs(self.owner_gender)}", "apresentação": f"{n} se apresentou por ele",
                "câmera": f"a câmera sempre mostra {n}", "dono definiu": f"{n} — definido pelo dono da casa"}.get(self.owner_how or "", n)

    def public(self) -> dict:
        seen = sorted(({"id": int(k), "name": v.get("name"), "sessions": v.get("sessions", 0), "last": v.get("last")}
                       for k, v in self.sightings.items()), key=lambda x: -x["sessions"])
        return {"id": self.id, "kind": self.kind, "kind_label": self.kind_label, "name": self.name, "label": self.label,
                "created": self.created, "last_seen": self.last_seen, "last_ip": self.last_ip, "prefs": self.prefs,
                "owner": ({"id": self.owner_id, "name": self.owner_name, "how": self.owner_how, "how_label": HOW_LABEL.get(self.owner_how or "", ""),
                           "summary": self.owner_summary,
                           "seen": self.owner_seen, "at": self.owner_at} if self.owner_id else None),
                "seen": seen[:5]}


class DeviceRegistry:
    """Aparelhos que já abriram o Bip, num JSON no diretório de dados (permissão 600)."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._devices: dict[str, Device] = {}
        self._saved_at = 0.0
        self._dirty = False
        self._load()

    # ------------------------------------------------------------------ disco
    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for d in raw.get("devices", []):
            try:
                dev = Device(**{k: v for k, v in d.items() if k in Device.__dataclass_fields__})
            except TypeError:
                continue
            if not isinstance(dev.sightings, dict):
                dev.sightings = {}
            if not (dev.owner_id or dev.sightings or dev.name) and time.time() - dev.last_seen > STALE_S:
                continue  # abriu uma vez e nunca mais (aba anônima, visita): esquece
            self._devices[dev.id] = dev

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        data = {"devices": [asdict(d) for d in self._devices.values()]}
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, self.path)
        self._saved_at, self._dirty = time.time(), False

    def _save_soon(self) -> None:
        """Mudanças miúdas (vistas da câmera, último acesso) gravam no máximo a cada 30 s."""
        self._dirty = True
        if time.time() - self._saved_at > 30:
            self._save()

    def flush(self) -> None:
        with self._lock:
            if self._dirty:
                self._save()

    # ------------------------------------------------------------------ identificar
    def ensure(self, cookie: str | None, *, user_agent: str = "", ip: str = "") -> tuple[Device, str | None]:
        """O aparelho desta requisição; se é a primeira visita, cria um (sem perguntar nada) e devolve o cookie novo."""
        dev = self.authenticate(cookie)
        if dev is not None:
            return dev, None
        token = secrets.token_urlsafe(32)
        dev = Device(id=secrets.token_hex(6), token_hash=_hash(token), kind=device_kind(user_agent), last_ip=ip)
        with self._lock:
            self._devices[dev.id] = dev
            self._save()
        return dev, f"{dev.id}.{token}"

    def authenticate(self, cookie: str | None) -> Device | None:
        if not cookie or "." not in cookie:
            return None
        did, _, token = cookie.partition(".")
        with self._lock:
            dev = self._devices.get(did)
        if dev is None or not hmac.compare_digest(dev.token_hash, _hash(token)):
            return None
        return dev

    def touch(self, dev: Device, ip: str) -> None:
        now = time.time()
        if now - dev.last_seen < 30 and dev.last_ip == ip:
            return
        with self._lock:
            dev.last_seen, dev.last_ip = now, ip
            self._save_soon()

    def get(self, did: str) -> Device | None:
        with self._lock:
            return self._devices.get(did)

    def list(self) -> list[Device]:
        with self._lock:
            return sorted(self._devices.values(), key=lambda d: -d.last_seen)

    # ------------------------------------------------------------------ de quem é
    def set_owner(self, did: str, entity_id: int | None, name: str | None = None, *, how: str = "disse", gender: str | None = None,
                  seen: bool = False) -> Device | None:
        with self._lock:
            dev = self._devices.get(did)
            if dev is None:
                return None
            if entity_id is None:
                dev.owner_id = dev.owner_name = dev.owner_gender = dev.owner_how = None
                dev.owner_at, dev.owner_seen = None, False
            else:
                same = dev.owner_id == entity_id
                dev.owner_id, dev.owner_name, dev.owner_gender, dev.owner_how = entity_id, name, gender, how
                dev.owner_at = time.time()
                rec = dev.sightings.get(str(entity_id)) or {}
                dev.owner_seen = seen or (same and dev.owner_seen) or bool(rec.get("frames"))
            self._save()
            return dev

    def note_sighting(self, did: str, entity_id: int, name: str | None, gender: str | None = None) -> bool:
        """A câmera do aparelho reconheceu alguém. Devolve True se isso mudou o dono inferido do aparelho."""
        now = time.time()
        with self._lock:
            dev = self._devices.get(did)
            if dev is None:
                return False
            rec = dev.sightings.setdefault(str(entity_id), {"name": name, "sessions": 0, "frames": 0, "last": 0.0})
            if now - float(rec.get("last") or 0.0) > SESSION_GAP_S:
                rec["sessions"] = int(rec.get("sessions", 0)) + 1
            rec["frames"] = int(rec.get("frames", 0)) + 1
            rec["last"], rec["name"] = now, name or rec.get("name")
            changed = False
            if dev.owner_id == entity_id and not dev.owner_seen:
                dev.owner_seen = True
                changed = True
            if dev.owner_how not in STRONG_HOW:  # sem dono dito: a câmera decide quando a evidência é clara
                total = sum(int(v.get("sessions", 0)) for v in dev.sightings.values()) or 1
                top_id, top = max(dev.sightings.items(), key=lambda kv: int(kv[1].get("sessions", 0)))
                if (int(top.get("sessions", 0)) >= INFER_SESSIONS and int(top.get("sessions", 0)) / total >= INFER_SHARE
                        and dev.owner_id != int(top_id)):
                    dev.owner_id, dev.owner_name, dev.owner_how = int(top_id), top.get("name"), "câmera"
                    dev.owner_gender = gender if int(top_id) == entity_id else None
                    dev.owner_at, dev.owner_seen = now, True
                    changed = True
            if changed:
                self._save()
            else:
                self._save_soon()
            return changed

    def owner_trusted(self, dev: Device | None, owner_entity_id: int | None) -> bool:
        """Aparelho do dono da casa, confirmado pela câmera (dizer "é meu" não basta para abrir o painel)."""
        return bool(dev is not None and owner_entity_id is not None and dev.owner_id == owner_entity_id and dev.owner_seen)

    # ------------------------------------------------------------------ ajustes
    def update(self, did: str, **fields) -> Device | None:
        with self._lock:
            dev = self._devices.get(did)
            if dev is None:
                return None
            if "name" in fields:
                dev.name = re.sub(r"\s+", " ", str(fields["name"] or "").strip())[:40]
            if isinstance(fields.get("prefs"), dict):
                dev.prefs = {**(dev.prefs or {}), **{k: v for k, v in fields["prefs"].items() if isinstance(k, str)}}
            self._save()
            return dev

    def forget(self, did: str) -> bool:
        """Esquece o aparelho (na próxima visita ele começa do zero)."""
        with self._lock:
            if self._devices.pop(did, None) is None:
                return False
            self._save()
            return True
