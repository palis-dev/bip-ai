"""O que o dono escolheu para a malha LoRa, em `<pasta da malha>/config.json` (o painel › Malha edita).

Por padrão a malha só alimenta a memória do Bip: ele sabe quem anda pela malha e o que chegou, sem falar nada. Falar em
voz alta, avisar pelo rádio e responder a quem não é dono são opções que o dono liga — uma a uma.

- `owners`: os rádios dos donos (`!a1b2c3d4` = nome de alguém da família). Só eles conversam com o Bip pela malha e
  recebem os avisos pelo rádio.
- `require_pki`: só vale como dono a mensagem direta que chegou cifrada com a chave do próprio rádio (PKI, Meshtastic
  2.5+). Um id de nó qualquer um escreve no pacote; a chave, não. A chave pública de cada dono é gravada na primeira
  mensagem cifrada dele (`owners[].key`) e daí em diante só ela vale — tirar e pôr o dono de novo esquece a chave.
- `radio_alerts`: quais alarmes da casa vão pelo rádio para os donos ("gas", "toque").
- `speak`: o que o Bip fala em casa ("nos_novos", "mensagens", "texto": também lê o texto das mensagens do canal).
- `reply_strangers`: responde a mensagem direta de quem não é dono com uma frase fixa (sem pensar, sem contar nada da casa).
- `mirror_face`: o OLED da placa vira um segundo rosto do Bip.
- `board_voice`: o que o Bip escreve na tela da placa também sai em voz pelo alto-falante dela (se houver um ligado);
  `board_volume`: o volume dessa voz, de 0 a 100.
"""

from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path

NODE_RE = re.compile(r"^!?([0-9a-fA-F]{1,8})$")
RADIO_ALERTS = ("gas", "toque")
SPEAK = ("nos_novos", "mensagens", "texto")


def norm_node(value: object) -> str | None:
    """`!a1b2c3d4`, `a1b2c3d4` ou o número → `!a1b2c3d4`; o que não for id de nó → None."""
    if isinstance(value, int) and not isinstance(value, bool):
        return f"!{value & 0xFFFFFFFF:08x}"
    m = NODE_RE.match(str(value or "").strip())
    return f"!{int(m.group(1), 16):08x}" if m else None


@dataclass
class MeshPrefs:
    owners: list[dict] = field(default_factory=list)  # [{"id": "!a1b2c3d4", "name": "Leo"}]
    require_pki: bool = True
    radio_alerts: list[str] = field(default_factory=list)
    speak: list[str] = field(default_factory=list)
    reply_strangers: bool = False
    mirror_face: bool = True
    board_voice: bool = True
    board_volume: int = 80

    def owner(self, node: str) -> dict | None:
        nid = norm_node(node)
        return next((o for o in self.owners if o.get("id") == nid), None)

    @classmethod
    def from_dict(cls, d: dict) -> "MeshPrefs":
        """Valida o que veio do painel (ou do arquivo): o que não fizer sentido levanta ValueError com a frase pronta."""
        if not isinstance(d, dict):
            raise ValueError("configuração da malha inválida")
        owners: list[dict] = []
        for o in d.get("owners") or []:
            if not isinstance(o, dict):
                raise ValueError("cada dono precisa de id e nome")
            nid = norm_node(o.get("id"))
            if nid is None:
                raise ValueError(f"id de nó inválido: {o.get('id')!r} (é o !xxxxxxxx que o app do Meshtastic mostra)")
            name = " ".join(str(o.get("name") or "").split())[:40]
            if not name:
                raise ValueError(f"falta o nome de quem usa o rádio {nid}")
            if any(x["id"] == nid for x in owners):
                raise ValueError(f"o rádio {nid} aparece duas vezes")
            entry = {"id": nid, "name": name}
            key = str(o.get("key") or "").strip()
            if key:  # a chave pública do rádio (base64), gravada na primeira mensagem cifrada dele
                entry["key"] = key[:64]
            owners.append(entry)
        alerts = [a for a in (d.get("radio_alerts") or []) if a in RADIO_ALERTS]
        speak = [a for a in (d.get("speak") or []) if a in SPEAK]
        volume = d.get("board_volume", 80)
        if isinstance(volume, bool) or not isinstance(volume, (int, float)) or not 0 <= volume <= 100:
            raise ValueError("o volume da voz na placa vai de 0 a 100")
        return cls(owners=owners[:8], require_pki=bool(d.get("require_pki", True)), radio_alerts=list(dict.fromkeys(alerts)),
                   speak=list(dict.fromkeys(speak)), reply_strangers=bool(d.get("reply_strangers", False)),
                   mirror_face=bool(d.get("mirror_face", True)), board_voice=bool(d.get("board_voice", True)),
                   board_volume=int(volume))

    def to_dict(self) -> dict:
        return asdict(self)


class PrefsStore:
    def __init__(self, folder: Path | str) -> None:
        self.path = Path(folder) / "config.json"
        self._lock = threading.Lock()
        self.prefs = self._load()

    def _load(self) -> MeshPrefs:
        try:
            return MeshPrefs.from_dict(json.loads(self.path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            return MeshPrefs()

    def get(self) -> MeshPrefs:
        return self.prefs

    def update(self, changes: dict) -> MeshPrefs:
        with self._lock:
            new = MeshPrefs.from_dict({**self.prefs.to_dict(), **(changes or {})})
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(new.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
            self.prefs = new
            return new
