"""Cadastro das placas (`placas.json`) e cofre do Wi‑Fi (`wifi.json`), na pasta de dados da casa.

Os dois arquivos guardam segredo (a chave de cada placa; a senha do Wi‑Fi): nascem já com permissão 600, num
temporário criado com O_EXCL, e só então tomam o lugar do arquivo de verdade. Ficam separados para que o cadastro
nunca toque na senha. Nada daqui escreve chave ou senha em `repr`, exceção ou resposta (`Board.public()`, `info()`).
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

ROLES: dict[str, dict] = {
    "vazia": {"label": "só presença", "desc": "sem sensor: só mostra se está ligada", "pins": ""},
    "gas": {"label": "sensor de gás", "desc": "MQ na cozinha: o Bip avisa na hora",
            "pins": "AO do sensor no GPIO4 (ESP32‑S3, com divisor 10k/20k) ou A0 (ESP8266)"},
}
ID_RE = re.compile(r"^[0-9a-f]{12}$")  # o MAC da placa, 12 hex minúsculos
KEY_RE = re.compile(r"^[0-9a-f]{32}$")  # a chave do HMAC de cada placa
SAVE_EVERY_S = 30.0  # mudanças miúdas (visto agora, boot) gravam no máximo a cada tanto


def _write_private(path: Path, data: dict) -> None:
    """Grava `data` em `path` sem que o conteúdo exista, nem por um instante, com permissão mais aberta que 600."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")  # um por processo: dois Bips no mesmo notebook não pisam um no outro
    try:
        os.unlink(tmp)  # sobra de uma gravação interrompida
    except FileNotFoundError:
        pass
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _sig(path: Path) -> tuple | None:
    """A "cara" do arquivo no disco (muda a cada gravação, de quem for); None se ele não existe."""
    try:
        st = path.stat()
    except OSError:
        return None
    return (st.st_ino, st.st_mtime_ns, st.st_size)


def _read_dict(path: Path) -> dict:
    """O JSON do arquivo, ou {} se ele não existe, não abre ou está corrompido (o Bip começa vazio em vez de cair)."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _clean(text: object, size: int) -> str:
    return " ".join(str(text or "").encode("utf-8", "ignore").decode("utf-8").split())[:size].strip()


@dataclass
class Board:
    """Uma placa adotada. Nome e cômodo só existem aqui; a placa guarda a rede, a função e a chave."""

    id: str
    name: str = ""
    role: str = "vazia"
    place: str = ""
    key: str = field(default="", repr=False)  # segredo: fora do repr e do public()
    chip: str = ""
    fw: str = ""
    created: float = 0.0
    last_seen: float = 0.0
    last_ip: str = ""
    boot: int = 0  # último contador de boot aceito (um pacote de boot menor é repetição)

    def public(self) -> dict:
        d = asdict(self)
        d.pop("key", None)
        return d


def _board_from(d: object) -> Board | None:
    if not isinstance(d, dict) or not isinstance(d.get("id"), str) or not ID_RE.match(d["id"]):
        return None
    key = d.get("key")
    role = d.get("role")
    try:
        return Board(id=d["id"], name=_clean(d.get("name"), 40), role=role if isinstance(role, str) and role in ROLES else "vazia",
                     place=_clean(d.get("place"), 32).lower(), key=key if isinstance(key, str) and KEY_RE.match(key) else "",
                     chip=_clean(d.get("chip"), 16), fw=_clean(d.get("fw"), 32), created=float(d.get("created") or 0.0),
                     last_seen=float(d.get("last_seen") or 0.0), last_ip=_clean(d.get("last_ip"), 45), boot=max(0, int(d.get("boot") or 0)))
    except (TypeError, ValueError, OverflowError):
        return None


class BoardRegistry:
    """As placas adotadas, num JSON na pasta de dados (permissão 600). Usado pela thread da rede e pelas rotas."""

    def __init__(self, path: Path, *, clock: Callable[[], float] = time.time) -> None:
        self.path = Path(path)
        self.clock = clock
        self._lock = threading.RLock()
        self._boards: dict[str, Board] = {}
        self._saved_at = 0.0
        self._dirty = False
        self._disk: tuple | None = None  # a cara do arquivo na última vez que o li ou gravei
        self._load()

    # ------------------------------------------------------------------ disco
    def _load(self) -> None:
        self._disk = _sig(self.path)
        boards = _read_dict(self.path).get("boards")
        for d in boards if isinstance(boards, list) else []:
            b = _board_from(d)
            if b is not None:
                self._boards[b.id] = b

    def _sync(self) -> None:
        """Outro Bip neste notebook (simulador e casa abertos juntos) pode ter gravado o arquivo. O disco manda em quem
        existe e em nome, cômodo, função e chave (isso sempre é gravado na hora); "visto por último" e o contador de boot
        ficam com o mais novo dos dois. Arquivo sumido ou ilegível: fica o que está na memória."""
        sig = _sig(self.path)
        if sig == self._disk:
            return
        self._disk = sig
        boards = _read_dict(self.path).get("boards")
        if not isinstance(boards, list):
            return
        disk = {b.id: b for b in map(_board_from, boards) if b is not None}
        for bid in [k for k in self._boards if k not in disk]:
            del self._boards[bid]  # o outro Bip esqueceu a placa
        for bid, new in disk.items():
            old = self._boards.get(bid)
            if old is None:
                self._boards[bid] = new  # o outro Bip adotou uma placa
                continue
            # o mesmo objeto continua valendo (a escuta compara por identidade)
            old.name, old.place, old.role, old.chip, old.created = new.name, new.place, new.role, new.chip, new.created
            if old.key != new.key:
                old.key, old.boot, old.last_seen, old.last_ip, old.fw = new.key, new.boot, new.last_seen, new.last_ip, new.fw
                continue
            old.boot = max(old.boot, new.boot)
            if new.last_seen > old.last_seen:
                old.last_seen, old.last_ip, old.fw = new.last_seen, new.last_ip, new.fw

    def _save(self) -> None:
        _write_private(self.path, {"boards": [asdict(b) for b in self._boards.values()]})
        self._saved_at, self._dirty, self._disk = self.clock(), False, _sig(self.path)

    def _save_soon(self) -> None:
        """Visto agora e contador de boot mudam toda hora: gravam no máximo a cada 30 s. Disco ruim não derruba a escuta."""
        self._dirty = True
        if self.clock() - self._saved_at > SAVE_EVERY_S:
            self._save_quietly()

    def _save_quietly(self) -> None:
        try:
            self._save()
        except Exception:  # noqa: BLE001 - disco ruim ou dado estranho: a escuta segue
            self._saved_at = self.clock()  # tenta de novo daqui a 30 s; continua sujo

    def flush(self) -> None:
        with self._lock:
            self._sync()
            if self._dirty:
                self._save_quietly()

    # ------------------------------------------------------------------ consulta
    def list(self) -> list[Board]:
        with self._lock:
            self._sync()
            return sorted(self._boards.values(), key=lambda b: (b.created, b.id))

    def get(self, bid: str) -> Board | None:
        with self._lock:
            self._sync()
            return self._boards.get(bid)

    # ------------------------------------------------------------------ mudança
    def upsert(self, bid: str, *, key: str, role: str, chip: str, fw: str, name: str | None = None, place: str | None = None) -> Board:
        """Adota a placa (ou a readota, depois de configurada de novo). Chave nova zera o contador de boot aceito."""
        key = str(key).strip().lower()
        if not isinstance(bid, str) or not ID_RE.match(bid):
            raise ValueError("id de placa inválido")
        if not KEY_RE.match(key):
            raise ValueError("chave de placa inválida")  # sem o valor: é segredo
        if role not in ROLES:
            raise ValueError("função desconhecida")
        with self._lock:
            self._sync()
            b = self._boards.get(bid)
            if b is None:
                b = self._boards[bid] = Board(id=bid, created=self.clock())
            if key != b.key:
                b.key, b.boot = key, 0
            b.role, b.chip, b.fw = role, _clean(chip, 16), _clean(fw, 32)
            if name is not None and _clean(name, 40):
                b.name = _clean(name, 40)
            if place is not None:
                b.place = _clean(place, 32).lower()
            self._save()
            return b

    def update(self, bid: str, **fields: object) -> Board | None:
        """Troca nome (40), cômodo (32, minúsculo) ou função (só a escuta chama). None, nome vazio e função fora da tabela: fica como está."""
        extra = set(fields) - {"name", "place", "role"}
        if extra:
            raise TypeError(f"campo desconhecido: {', '.join(sorted(extra))}")
        with self._lock:
            self._sync()
            b = self._boards.get(bid)
            if b is None:
                return None
            before = (b.name, b.place, b.role)
            if fields.get("name") is not None and _clean(fields["name"], 40):
                b.name = _clean(fields["name"], 40)
            if fields.get("place") is not None:
                b.place = _clean(fields["place"], 32).lower()
            if isinstance(fields.get("role"), str) and fields["role"] in ROLES:
                b.role = fields["role"]
            if (b.name, b.place, b.role) != before:
                self._save()
            return b

    def seen(self, bid: str, ip: str, fw: str, boot: int | None = None) -> None:
        """Um pacote válido chegou: visto agora, de onde, com que firmware (e, se veio, o contador de boot aceito)."""
        with self._lock:
            self._sync()
            b = self._boards.get(bid)
            if b is None:
                return
            b.last_seen, b.last_ip, b.fw = self.clock(), _clean(ip, 45), _clean(fw, 32) or b.fw
            if boot is not None:
                b.boot = int(boot)
            self._save_soon()

    def forget(self, bid: str) -> bool:
        with self._lock:
            self._sync()
            if self._boards.pop(bid, None) is None:
                return False
            self._save()
            return True


def _has_control(text: str) -> bool:
    return any(ord(c) < 32 or ord(c) == 127 for c in text)


class WifiVault:
    """A rede Wi‑Fi das placas. A senha fica só no arquivo (600): não é atributo, não sai em `info()` nem em `repr`."""

    def __init__(self, path: Path, *, clock: Callable[[], float] = time.time) -> None:
        self.path = Path(path)
        self.clock = clock
        self._lock = threading.RLock()
        self._ssid = ""
        self._has_password = False
        self._saved_at = 0.0
        self._disk: tuple | None = None
        self._load()

    def _read(self) -> tuple[str, str, float] | None:
        raw = _read_dict(self.path)
        ssid, password, saved_at = raw.get("ssid"), raw.get("password", ""), raw.get("saved_at") or 0.0
        if not isinstance(ssid, str) or not ssid or not isinstance(password, str):
            return None
        if isinstance(saved_at, bool) or not isinstance(saved_at, (int, float)):
            saved_at = 0.0
        return ssid, password, float(saved_at)

    def _load(self) -> None:
        self._disk = _sig(self.path)
        got = self._read()
        self._ssid, self._has_password, self._saved_at = (got[0], bool(got[1]), got[2]) if got is not None else ("", False, 0.0)

    def set(self, ssid: str, password: str) -> None:
        """Guarda a rede. ValueError em português, sempre com texto fixo (sem o nome nem a senha digitados)."""
        if not isinstance(ssid, str) or not 1 <= len(ssid.encode("utf-8")) <= 32 or _has_control(ssid):
            raise ValueError("o nome da rede tem de 1 a 32 caracteres")
        if not isinstance(password, str) or _has_control(password):
            raise ValueError("a senha do Wi‑Fi não pode ter quebra de linha nem caracteres de controle")
        if password and not (len(password) >= 8 and len(password.encode("utf-8")) <= 63):
            raise ValueError("a senha do Wi‑Fi tem de 8 a 63 caracteres (ou vazia, para rede aberta)")
        with self._lock:
            now = self.clock()
            _write_private(self.path, {"ssid": ssid, "password": password, "saved_at": now})
            self._ssid, self._has_password, self._saved_at, self._disk = ssid, bool(password), now, _sig(self.path)

    def info(self) -> dict:
        with self._lock:
            if _sig(self.path) != self._disk:  # outro Bip neste notebook trocou ou apagou a rede
                self._load()
            return {"ssid": self._ssid, "has_password": self._has_password, "saved_at": self._saved_at}

    def secret(self) -> tuple[str, str] | None:
        """(rede, senha), lidas do arquivo na hora; None se não há rede guardada. Só o gerente chama, para configurar a placa."""
        with self._lock:
            got = self._read()
            return (got[0], got[1]) if got is not None else None

    def clear(self) -> None:
        with self._lock:
            for path in (self.path, self.path.with_name(f"{self.path.name}.{os.getpid()}.tmp")):
                try:
                    os.unlink(path)
                except FileNotFoundError:
                    pass
            self._ssid, self._has_password, self._saved_at, self._disk = "", False, 0.0, None

    def __repr__(self) -> str:
        return f"WifiVault(ssid={self._ssid!r})"
