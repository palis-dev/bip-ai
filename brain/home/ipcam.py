"""Câmeras IP da casa (Intelbras Mibo — iM3/iM4/iM5/iM7/iME 360 —, que por dentro são Dahua): o Bip vê por elas e as move.

O cadastro fica em `<pasta do banco>/casa/cameras.json` (permissão 600, porque guarda a chave de cada câmera) e é editado
na tela **Câmeras** do painel (`ipcam_api.py`): nome, cômodo, endereço e chave. Cada câmera tem:

- `nome` e `cômodo`: como a família fala dela ("câmera da sala", "a do quintal");
- `usuario` (`admin`) e `chave`: a CHAVE DE ACESSO da etiqueta embaixo da câmera;
- `endereço`: o IP ou — melhor — o número de série (o "NS" da etiqueta): o Bip acha a câmera sozinho na rede de casa
  (a busca das câmeras Dahua, UDP 37810), então o IP pode mudar à vontade.

`ROBO_IPCAMS` no .env (`nome=usuario:chave@endereço`, separadas por vírgula) é só a semente: o que estiver lá entra no
cadastro quando o Bip liga; daí em diante vale o cadastro (câmera apagada no painel não volta).

O que usa de cada câmera, tudo dentro da rede de casa (nada passa pela nuvem da Intelbras):
- foto: o endereço que a própria câmera informa pelo ONVIF (`GetSnapshotUri`, um JPEG por HTTP com autenticação digest);
- movimento: ONVIF (`/onvif/ptz_service`), com `ContinuousMove` + `Stop` (o que as câmeras de girar aceitam).
Tudo na porta 80. O RTSP (porta 554) ficou de fora: a iME 360 C recusa nele a mesma chave que aceita no ONVIF.

Chave errada trava a conta `admin` da câmera depois de poucas tentativas. Por isso uma recusa vale por `AUTH_COOLDOWN_S`:
nesse tempo o Bip não tenta de novo, só repete o motivo.

    python -m brain.home.ipcam            # lista as câmeras da rede e testa as configuradas
    python -m brain.home.ipcam --foto     # ...e guarda uma foto de cada uma na pasta da memória
"""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import os
import re
import secrets
import socket
import struct
import threading
import time
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

DISCOVER_PORT = 37810
DISCOVER_GROUP = "239.255.255.251"
AUTH_COOLDOWN_S = 300.0
RESOLVE_TTL_S = 600.0
ONLINE_S = 45.0  # respondeu à busca (ou entregou uma foto) há menos que isso: está online
SCAN_EVERY_S = 10.0  # a tela pergunta a cada poucos segundos; a busca na rede roda no máximo a cada tanto
MAX_DENIALS = 3  # chaves recusadas seguidas para o mesmo endereço antes de parar de testar por AUTH_COOLDOWN_S
BRANDS = {"intelbras": "Intelbras (Mibo)"}
DIRECTIONS = {"esquerda": (-1.0, 0.0), "direita": (1.0, 0.0), "cima": (0.0, 1.0), "baixo": (0.0, -1.0)}
# quanto girar = (velocidade, segundos até o Stop). A câmera só aceita "gire até eu mandar parar", e cada pedido leva ~0,4 s
# para chegar; medido na iME 360 C: pouco ≈ 1/10 da imagem, normal ≈ 1/3, muito ≈ mais que a imagem inteira. Abaixo de 0,3
# de velocidade ela nem sai do lugar.
AMOUNTS = {"pouco": (0.3, 0.05), "normal": (1.0, 0.05), "muito": (1.0, 0.7)}

NS = {"s": "http://www.w3.org/2003/05/soap-envelope", "tt": "http://www.onvif.org/ver10/schema",
      "tds": "http://www.onvif.org/ver10/device/wsdl", "trt": "http://www.onvif.org/ver10/media/wsdl",
      "tptz": "http://www.onvif.org/ver20/ptz/wsdl"}


class CameraError(RuntimeError):
    """A câmera não respondeu como devia; a mensagem é para o Bip falar."""


class CameraAuthError(CameraError):
    """A câmera recusou o usuário/chave."""


class CameraInputError(CameraError):
    """O que veio do painel não serve (nome vazio, câmera repetida…)."""


def fold(text: str) -> str:
    t = unicodedata.normalize("NFKD", str(text or "").lower())
    return " ".join("".join(c for c in t if not unicodedata.combining(c)).split())


# ----------------------------------------------------------------------------- configuração
@dataclass
class CamConfig:
    name: str
    user: str
    password: str
    host: str  # IP, número de série ou o nome que a câmera anuncia (iME-360-C-001X)
    room: str = ""
    brand: str = "intelbras"
    id: str = ""
    seed: str = ""  # o endereço com que veio do ROBO_IPCAMS (para não entrar de novo depois de editada)
    created: float = 0.0

    @property
    def by_ip(self) -> bool:
        try:
            ipaddress.ip_address(self.host)
            return True
        except ValueError:
            return False


def parse_cameras(spec: str | None) -> list[CamConfig]:
    """'sala=admin:CHAVE@192.168.68.63, quintal=admin:OUTRA@JZVL00000000X' → configurações (o que não entende, ignora)."""
    out: list[CamConfig] = []
    for item in re.split(r"[,;\n]", spec or ""):
        name, eq, rest = item.strip().partition("=")
        cred, at, host = rest.rpartition("@")
        user, colon, password = cred.partition(":")
        name, host, user = " ".join(name.split()), host.strip(), user.strip()
        if not (eq and at and colon and name and host and user and password):
            continue
        if any(fold(c.name) == fold(name) for c in out):
            continue
        out.append(CamConfig(name=name, user=user, password=password, host=host))
    return out


def _clean(text: object, size: int) -> str:
    return " ".join(str(text or "").split())[:size].strip()


class CameraStore:
    """O cadastro no disco: `{"cameras": [...], "ignored": [...]}`. Guarda as chaves, então o arquivo nasce 600."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.cameras: list[CamConfig] = []
        self.ignored: set[str] = set()  # endereços do ROBO_IPCAMS que o dono apagou no painel
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        for d in (raw.get("cameras") if isinstance(raw, dict) else None) or []:
            try:
                cfg = CamConfig(**{k: v for k, v in d.items() if k in CamConfig.__dataclass_fields__})
            except TypeError:
                continue
            if cfg.id and cfg.name and cfg.host:
                self.cameras.append(cfg)
        self.ignored = {fold(h) for h in (raw.get("ignored") if isinstance(raw, dict) else None) or [] if isinstance(h, str)}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f"{self.path.name}.{os.getpid()}.tmp")
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)  # nunca existe, nem por um instante, mais aberto que 600
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"cameras": [asdict(c) for c in self.cameras], "ignored": sorted(self.ignored)}, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)

    def seed(self, configs: list[CamConfig], now: float) -> int:
        """Câmeras do ROBO_IPCAMS que ainda não estão no cadastro (nem foram apagadas no painel) entram. Devolve quantas."""
        known = {fold(c.host) for c in self.cameras} | {fold(c.seed) for c in self.cameras if c.seed} | self.ignored
        new = [c for c in configs if fold(c.host) not in known]
        for c in new:
            c.id, c.seed, c.created, c.room = secrets.token_hex(4), c.host, now, c.room or c.name
            self.cameras.append(c)
        if new:
            self.save()
        return len(new)


# ----------------------------------------------------------------------------- achar as câmeras na rede
def parse_discovery(data: bytes, ip: str) -> dict | None:
    """Resposta da busca Dahua (cabeçalho de 32 bytes + JSON) → {"ip","serial","model","name","mac"}."""
    start = data.find(b"{")
    if start < 0:
        return None
    try:
        d = json.loads(data[start:].decode("utf-8", errors="replace").strip("\x00\r\n "))
    except ValueError:
        return None
    info = (d.get("params") or {}).get("deviceInfo") if isinstance(d, dict) else None
    if not isinstance(info, dict) or not info.get("SerialNo"):
        return None
    addr = (info.get("IPv4Address") or {}).get("IPAddress") or ip
    return {"ip": str(addr), "serial": str(info["SerialNo"]), "model": str(info.get("DeviceType") or ""),
            "name": str(info.get("MachineName") or ""), "mac": str(d.get("mac") or "")}


def discover(timeout_s: float = 1.5, *, rounds: int = 2) -> list[dict]:
    """Pergunta "quem é câmera?" na rede de casa (broadcast e multicast, UDP 37810) e junta as respostas."""
    msg = json.dumps({"method": "DHDiscover.search", "params": {"mac": "", "uni": 1}}).encode()
    packet = struct.pack("<I4sIIIIII", 0x20, b"DHIP", 0, 0, len(msg), 0, len(msg), 0) + msg
    found: dict[str, dict] = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.settimeout(0.25)
        for _ in range(max(1, rounds)):
            sent = False
            for dst in (DISCOVER_GROUP, "255.255.255.255"):
                try:
                    sock.sendto(packet, (dst, DISCOVER_PORT))
                    sent = True
                except OSError:
                    continue
            if not sent:
                break
            deadline = time.time() + timeout_s
            while time.time() < deadline:
                try:
                    data, addr = sock.recvfrom(65535)
                except socket.timeout:
                    continue
                except OSError:
                    break
                cam = parse_discovery(data, addr[0])
                if cam is not None:
                    found[cam["serial"]] = cam
    finally:
        sock.close()
    return sorted(found.values(), key=lambda c: c["ip"])


# ----------------------------------------------------------------------------- ONVIF (o mínimo: perfis e movimento)
def wsse_header(user: str, password: str, now: datetime) -> str:
    """Cabeçalho WS-Security (UsernameToken com resumo): a chave nunca vai em claro pela rede."""
    nonce = os.urandom(16)
    created = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    digest = base64.b64encode(hashlib.sha1(nonce + created.encode() + password.encode()).digest()).decode()
    esc = lambda v: v.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")  # noqa: E731
    return ('<s:Header><Security s:mustUnderstand="1" xmlns="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd">'
            f"<UsernameToken><Username>{esc(user)}</Username>"
            '<Password Type="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordDigest">'
            f"{digest}</Password>"
            '<Nonce EncodingType="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#Base64Binary">'
            f"{base64.b64encode(nonce).decode()}</Nonce>"
            f'<Created xmlns="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd">{created}</Created>'
            "</UsernameToken></Security></s:Header>")


def _http_post(url: str, body: str, timeout_s: float) -> tuple[int, str]:
    import httpx

    r = httpx.post(url, content=body.encode("utf-8"), headers={"Content-Type": "application/soap+xml; charset=utf-8"}, timeout=timeout_s)
    return r.status_code, r.text


def _http_get(url: str, user: str, password: str, timeout_s: float) -> tuple[int, bytes]:
    import httpx

    r = httpx.get(url, auth=httpx.DigestAuth(user, password), timeout=timeout_s)
    return r.status_code, r.content


class Onvif:
    """Cliente ONVIF de uma câmera: só o que o Bip usa. `post(url, corpo, prazo)` e `get(url, usuario, chave, prazo)` são
    trocáveis nos testes."""

    def __init__(self, user: str, password: str, *, post: Callable[[str, str, float], tuple[int, str]] = _http_post,
                 get: Callable[[str, str, str, float], tuple[int, bytes]] = _http_get, timeout_s: float = 6.0) -> None:
        self.user, self.password, self.post, self.get, self.timeout_s = user, password, post, get, timeout_s
        self._skew: timedelta | None = None  # relógio da câmera − relógio daqui (ela recusa pedidos "do futuro" ou velhos)
        self._profiles: list[str] | None = None  # o primeiro é o fluxo principal; o segundo, o leve
        self._snapshot_paths: dict[str, str] = {}

    def call(self, ip: str, service: str, body: str, *, auth: bool = True) -> ET.Element:
        header = ""
        if auth:
            if self._skew is None:
                self._skew = self._clock_skew(ip)
            header = wsse_header(self.user, self.password, datetime.now(timezone.utc) + self._skew)
        envelope = f'<?xml version="1.0" encoding="utf-8"?><s:Envelope xmlns:s="{NS["s"]}">{header}<s:Body>{body}</s:Body></s:Envelope>'
        try:
            status, text = self.post(f"http://{ip}/onvif/{service}", envelope, self.timeout_s)
        except Exception as exc:  # noqa: BLE001 - rede: vira uma frase
            raise CameraError(f"não respondeu ({type(exc).__name__})") from exc
        try:
            root = ET.fromstring(text)
        except ET.ParseError:
            root = None
        fault = root.find(".//s:Fault", NS) if root is not None else None
        if status in (401, 403) or (fault is not None and re.search(r"NotAuthorized|Unauthorized|FailedAuthentication", text)):
            raise CameraAuthError("recusou a chave de acesso")
        if fault is not None or status >= 400 or root is None:
            reason = fault.findtext(".//s:Text", default="", namespaces=NS) if fault is not None else ""
            raise CameraError(f"recusou o pedido ({reason.strip() or f'HTTP {status}'})")
        return root

    def _clock_skew(self, ip: str) -> timedelta:
        try:
            root = self.call(ip, "device_service", f'<GetSystemDateAndTime xmlns="{NS["tds"]}"/>', auth=False)
            utc = root.find(".//tt:UTCDateTime", NS)
            get = lambda path: int(utc.findtext(path, namespaces=NS))  # type: ignore[union-attr]  # noqa: E731
            cam = datetime(get("tt:Date/tt:Year"), get("tt:Date/tt:Month"), get("tt:Date/tt:Day"), get("tt:Time/tt:Hour"),
                           get("tt:Time/tt:Minute"), get("tt:Time/tt:Second"), tzinfo=timezone.utc)
            return cam - datetime.now(timezone.utc)
        except CameraAuthError:
            raise
        except Exception:  # noqa: BLE001 - sem a hora dela, vale a daqui
            return timedelta(0)

    def profiles(self, ip: str) -> list[str]:
        if self._profiles is None:
            root = self.call(ip, "media_service", f'<GetProfiles xmlns="{NS["trt"]}"/>')
            tokens = [t for t in (node.get("token") for node in root.findall(".//trt:Profiles", NS)) if t]
            if not tokens:
                raise CameraError("não informou o perfil de vídeo")
            self._profiles = tokens
        return self._profiles

    def profile(self, ip: str) -> str:
        return self.profiles(ip)[0]

    def snapshot(self, ip: str) -> bytes:
        """O JPEG de agora (640×480 na iME 360 C, qualquer que seja o perfil; pede pelo leve)."""
        tokens = self.profiles(ip)
        token = tokens[min(1, len(tokens) - 1)]
        if token not in self._snapshot_paths:
            root = self.call(ip, "media_service", f'<GetSnapshotUri xmlns="{NS["trt"]}"><ProfileToken>{token}</ProfileToken></GetSnapshotUri>')
            uri = urlsplit(root.findtext(".//tt:Uri", default="", namespaces=NS).strip())
            if not uri.path:
                raise CameraError("não informou de onde tirar a foto")
            self._snapshot_paths[token] = uri.path + (f"?{uri.query}" if uri.query else "")  # só o caminho: o endereço é o que achamos
        try:
            status, data = self.get(f"http://{ip}{self._snapshot_paths[token]}", self.user, self.password, self.timeout_s)
        except Exception as exc:  # noqa: BLE001 - rede: vira uma frase
            raise CameraError(f"não respondeu ({type(exc).__name__})") from exc
        if status in (401, 403):
            raise CameraAuthError("recusou a chave de acesso")
        if status != 200 or not data:
            raise CameraError(f"não entregou a foto (HTTP {status})")
        return data

    def move(self, ip: str, x: float, y: float) -> None:
        self.call(ip, "ptz_service", f'<ContinuousMove xmlns="{NS["tptz"]}"><ProfileToken>{self.profile(ip)}</ProfileToken>'
                                     f'<Velocity><PanTilt xmlns="{NS["tt"]}" x="{x:.2f}" y="{y:.2f}"/></Velocity></ContinuousMove>')

    def stop(self, ip: str) -> None:
        self.call(ip, "ptz_service", f'<Stop xmlns="{NS["tptz"]}"><ProfileToken>{self.profile(ip)}</ProfileToken>'
                                     "<PanTilt>true</PanTilt><Zoom>true</Zoom></Stop>")


# ----------------------------------------------------------------------------- a foto vira quadro
def decode_photo(data: bytes):
    """JPEG da câmera → quadro BGR (ou None se não for imagem)."""
    try:
        import cv2
        import numpy as np
    except ImportError as exc:  # pragma: no cover
        raise CameraError("falta o OpenCV para ler a imagem (pip install -e '.[sim]')") from exc
    frame = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    return frame if frame is not None and frame.size else None


class IPCamera:
    def __init__(self, cfg: CamConfig, *, discover_fn: Callable[[], list[dict]] = discover, onvif: Onvif | None = None,
                 clock: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep, timeout_s: float = 8.0) -> None:
        self.cfg = cfg
        self.discover_fn, self.clock, self.sleep = discover_fn, clock, sleep
        self.onvif = onvif or Onvif(cfg.user, cfg.password, timeout_s=timeout_s)
        self.info: dict = {}  # o que a busca disse dela (modelo, série, nome)
        self._ip: str | None = cfg.host if cfg.by_ip else None
        self._ip_at = 0.0
        self._auth_failed_at: float | None = None
        self.last_error = ""
        self.last_ok: float | None = None
        self.moved_at = 0.0  # último giro pedido pelo Bip (o giro gera movimento: as vigias ignoram esses segundos)
        self._lock = threading.Lock()  # uma conversa por vez com a câmera

    @property
    def name(self) -> str:
        return self.cfg.name

    @property
    def id(self) -> str:
        return self.cfg.id

    @property
    def label(self) -> str:
        """Como falar dela no meio de uma frase: 'câmera sala'; se o nome já começa com "câmera", é o próprio nome."""
        n = self.cfg.name.strip()
        return (n[:1].lower() + n[1:]) if fold(n).startswith("camera") else f"câmera {n}"

    @property
    def blocked_s(self) -> float:
        """Segundos que faltam para voltar a tentar depois de uma chave recusada (0 = pode tentar)."""
        if self._auth_failed_at is None:
            return 0.0
        return max(0.0, AUTH_COOLDOWN_S - (self.clock() - self._auth_failed_at))

    # ------------------------------------------------------------ onde ela está
    def ip(self, *, refresh: bool = False) -> str:
        if self.cfg.by_ip:
            return self.cfg.host
        now = self.clock()
        if self._ip is not None and not refresh and now - self._ip_at < RESOLVE_TTL_S:
            return self._ip
        want = fold(self.cfg.host)
        for cam in self.discover_fn():
            if want in (fold(cam["serial"]), fold(cam["name"])):
                self._ip, self._ip_at, self.info = cam["ip"], now, cam
                return cam["ip"]
        self._ip = None
        raise CameraError(f"não achei a câmera {self.cfg.host} na rede de casa (está ligada na tomada e no Wi‑Fi?)")

    # ------------------------------------------------------------ chave recusada: não insiste
    def _guard(self) -> None:
        if self._auth_failed_at is not None:
            left = AUTH_COOLDOWN_S - (self.clock() - self._auth_failed_at)
            if left > 0:
                raise CameraAuthError(f"a {self.label} recusou a chave de acesso; confira a chave em Câmeras, no painel "
                                      f"(não tento de novo por {int(left // 60) + 1} min, para não travar a conta dela)")
            self._auth_failed_at = None

    def _fail(self, exc: CameraError) -> CameraError:
        if isinstance(exc, CameraAuthError):
            self._auth_failed_at = self.clock()
            exc = CameraAuthError(f"a {self.label} recusou a chave de acesso (a da etiqueta embaixo dela); confira a chave em Câmeras, no painel")
        self.last_error = str(exc)
        return exc

    def _run(self, fn: Callable[[str], object]):
        """Faz `fn(ip)` com a câmera, uma conversa por vez. Se ela não responde e o endereço é o número de série, procura de
        novo na rede (o IP pode ter mudado) e tenta uma vez no IP novo. Os erros saem com o nome dela."""
        with self._lock:
            self._guard()
            try:
                ip = self.ip()
                try:
                    out = fn(ip)
                except CameraAuthError:
                    raise
                except CameraError:
                    if self.cfg.by_ip:
                        raise
                    new_ip = self.ip(refresh=True)
                    if new_ip == ip:
                        raise
                    out = fn(new_ip)
            except CameraError as exc:
                if "câmera" not in str(exc):
                    exc = type(exc)(f"a {self.label} {exc}")
                raise self._fail(exc) from None
            self.last_ok, self.last_error = self.clock(), ""
            return out

    # ------------------------------------------------------------ ver
    def photo(self) -> bytes:
        """O JPEG de agora, como a câmera mandou. Levanta `CameraError` com o motivo, em palavras que o Bip pode repetir."""
        def fetch(ip: str) -> bytes:
            data = self.onvif.snapshot(ip)
            if not data.startswith(b"\xff\xd8"):
                raise CameraError("mandou uma imagem que não deu para ler")
            return data

        return self._run(fetch)

    def snapshot(self):
        """Um quadro BGR de agora (a foto decodificada)."""
        frame = decode_photo(self.photo())
        if frame is None:
            self.last_error = f"a {self.label} mandou uma imagem que não deu para ler"
            raise CameraError(self.last_error)
        return frame

    # ------------------------------------------------------------ mover
    def move(self, direction: str, amount: str = "normal") -> None:
        vec = DIRECTIONS.get(fold(direction))
        if vec is None:
            raise CameraError(f"direção desconhecida: {direction} (use esquerda, direita, cima ou baixo)")
        speed, seconds = AMOUNTS.get(fold(amount), AMOUNTS["normal"])

        def spin(ip: str) -> None:
            self.onvif.move(ip, vec[0] * speed, vec[1] * speed)
            try:
                self.sleep(seconds)
            finally:
                self.onvif.stop(ip)

        self.moved_at = self.clock()
        try:
            self._run(spin)
        finally:
            self.moved_at = self.clock()

    def status(self) -> dict:
        c = self.cfg
        return {"id": c.id, "name": c.name, "room": c.room, "brand": c.brand, "brand_label": BRANDS.get(c.brand, c.brand), "host": c.host,
                "user": c.user, "ip": self._ip, "model": self.info.get("model", ""), "serial": self.info.get("serial", ""),
                "last_ok": self.last_ok, "last_error": self.last_error, "blocked_s": int(self.blocked_s)}


class CameraHub:
    """As câmeras da casa, pelo nome que a família usa — e o cadastro delas (o painel acrescenta, edita e apaga ao vivo)."""

    def __init__(self, cameras: list[IPCamera] | None = None, *, store: CameraStore | None = None,
                 discover_fn: Callable[[], list[dict]] = discover, clock: Callable[[], float] = time.time, timeout_s: float = 8.0,
                 make: Callable[[CamConfig], IPCamera] | None = None) -> None:
        self.store, self.discover_fn, self.clock, self.timeout_s = store, discover_fn, clock, timeout_s
        self.make = make or (lambda cfg: IPCamera(cfg, discover_fn=self._lookup, clock=self.clock, timeout_s=self.timeout_s))
        self._lock = threading.RLock()
        self._scan_lock = threading.Lock()
        self._scan_at: float | None = None
        self._seen: dict[str, dict] = {}  # série → o que a busca disse + "at"
        self._denials: dict[str, list[float]] = {}  # endereço → quando uma chave foi recusada num teste do painel
        self._cams: dict[str, IPCamera] = {}
        for cam in cameras or []:
            cam.cfg.id = cam.cfg.id or secrets.token_hex(4)
            self._cams[cam.cfg.id] = cam
        for cfg in (store.cameras if store is not None else []):
            self._cams[cfg.id] = self.make(cfg)

    # ------------------------------------------------------------ quem são
    def __len__(self) -> int:
        return len(self._cams)

    @property
    def cameras(self) -> list[IPCamera]:
        with self._lock:
            return list(self._cams.values())

    def names(self) -> list[str]:
        return [c.name for c in self.cameras]

    def by_id(self, cid: str) -> IPCamera | None:
        with self._lock:
            return self._cams.get(cid)

    def get(self, name: str | None) -> IPCamera | None:
        """'sala', 'câmera da sala', 'a do quintal' → a câmera (pelo nome ou pelo cômodo); sem nome e com uma só, é ela."""
        strip = lambda v: re.sub(r"^(?:a |o )?(?:camera )?(?:d[aeo] |n[ao] )?", "", fold(v)).strip()  # noqa: E731
        cams = self.cameras
        key = strip(name or "")
        if not key or key in ("camera", "casa"):
            return cams[0] if len(cams) == 1 else None
        for attr in ("name", "room"):
            exact = [c for c in cams if strip(getattr(c.cfg, attr)) == key]
            if len(exact) == 1:
                return exact[0]
        hits = [c for c in cams if any(k and (key in k or k in key) for k in (strip(c.cfg.name), strip(c.cfg.room)))]
        return hits[0] if len(hits) == 1 else None

    # ------------------------------------------------------------ quem está na rede
    def scan(self, *, force: bool = False, thorough: bool = False) -> None:
        """Pergunta à rede quem é câmera (no máximo a cada `SCAN_EVERY_S`, salvo `force`) e guarda quem respondeu."""
        with self._scan_lock:
            now = self.clock()
            if not force and self._scan_at is not None and now - self._scan_at < SCAN_EVERY_S:
                return
            self._scan_at = now
            try:
                found = self.discover_fn() if thorough or self.discover_fn is not discover else discover(1.0, rounds=1)
            except Exception:  # noqa: BLE001 - sem rede: ninguém respondeu
                found = []
            for cam in found:
                self._seen[cam["serial"]] = {**cam, "at": now}

    def _lookup(self) -> list[dict]:
        """A busca que cada câmera usa para achar o próprio IP: completa, e o resultado serve a todas."""
        self.scan(force=True, thorough=True)
        return [c for c in self._seen.values() if self.clock() - c["at"] < ONLINE_S]

    def _seen_for(self, cfg: CamConfig) -> dict | None:
        want = fold(cfg.host)
        for c in self._seen.values():
            if self.clock() - c["at"] < ONLINE_S and (c["ip"] == cfg.host if cfg.by_ip else want in (fold(c["serial"]), fold(c["name"]))):
                return c
        return None

    def status(self) -> list[dict]:
        out = []
        for cam in self.cameras:
            st, seen = cam.status(), self._seen_for(cam.cfg)
            if seen is not None:
                st.update(ip=seen["ip"], model=seen["model"] or st["model"], serial=seen["serial"])
            fresh = cam.last_ok is not None and self.clock() - cam.last_ok < ONLINE_S
            st["online"] = bool(seen is not None or fresh)
            st["state"] = "chave" if st["blocked_s"] else "online" if st["online"] else "offline"
            out.append(st)
        return out

    def found(self) -> list[dict]:
        """Câmeras que respondem na rede e não estão no cadastro."""
        cfgs = [c.cfg for c in self.cameras]
        mine = lambda s: any((s["ip"] == c.host) if c.by_ip else fold(c.host) in (fold(s["serial"]), fold(s["name"])) for c in cfgs)  # noqa: E731
        fresh = [s for s in self._seen.values() if self.clock() - s["at"] < ONLINE_S and not mine(s)]
        return [{k: s[k] for k in ("ip", "serial", "model", "name")} for s in sorted(fresh, key=lambda s: s["ip"])]

    def view(self) -> dict:
        """O que a tela Câmeras mostra (nunca a chave)."""
        self.scan()
        return {"cameras": self.status(), "found": self.found(), "brands": [{"key": k, "label": v} for k, v in BRANDS.items()],
                "scanned_at": self._scan_at}

    # ------------------------------------------------------------ cadastro (painel)
    def _persist(self) -> None:
        if self.store is not None:
            self.store.cameras = [c.cfg for c in self._cams.values()]
            self.store.save()

    def _check(self, cfg: CamConfig, *, skip: str = "") -> None:
        if not cfg.name:
            raise CameraInputError("dê um nome para a câmera")
        if not cfg.host or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.\-]{2,62}", cfg.host):
            raise CameraInputError("o endereço é o NS da etiqueta (ex.: JZVL00000000X) ou o IP da câmera")
        if not cfg.user or not cfg.password:
            raise CameraInputError("faltam o usuário e a chave de acesso (a da etiqueta embaixo da câmera)")
        if cfg.brand not in BRANDS:
            raise CameraInputError("por enquanto só câmeras Intelbras")
        for other in self._cams.values():
            if other.cfg.id == skip:
                continue
            if fold(other.cfg.name) == fold(cfg.name):
                raise CameraInputError(f"já existe uma câmera chamada {other.cfg.name}")
            if fold(other.cfg.host) == fold(cfg.host):
                raise CameraInputError(f"essa câmera já está no cadastro ({other.cfg.name})")

    def _try(self, cam: IPCamera) -> None:
        """Uma foto para conferir endereço e chave. Chave recusada conta: a câmera trava a conta depois de poucas erradas."""
        key, now = fold(cam.cfg.host), self.clock()
        recent = [t for t in self._denials.get(key, []) if now - t < AUTH_COOLDOWN_S]
        if len(recent) >= MAX_DENIALS:
            left = int((AUTH_COOLDOWN_S - (now - recent[0])) // 60) + 1
            raise CameraAuthError(f"a câmera recusou {MAX_DENIALS} chaves seguidas; espere {left} min antes de tentar de novo, para não travar a conta dela")
        try:
            cam.photo()
        except CameraAuthError:
            self._denials[key] = [*recent, now]
            raise
        self._denials.pop(key, None)

    def add(self, *, name: str, host: str, password: str, user: str = "admin", room: str = "", brand: str = "intelbras",
            test: bool = True) -> IPCamera:
        cfg = CamConfig(name=_clean(name, 40), user=_clean(user, 32) or "admin", password=str(password or ""), host=_clean(host, 63),
                        room=_clean(room, 32), brand=brand or "intelbras", id=secrets.token_hex(4), created=self.clock())
        with self._lock:
            self._check(cfg)
        cam = self.make(cfg)
        if test:
            self._try(cam)
        with self._lock:
            self._check(cfg)
            self._cams[cfg.id] = cam
            self._persist()
        return cam

    def update(self, cid: str, *, name: str | None = None, room: str | None = None, host: str | None = None, user: str | None = None,
               password: str | None = None, test: bool = True) -> IPCamera:
        """Troca o que veio (None = fica como está; chave vazia também). Mudou endereço, usuário ou chave: testa antes de gravar."""
        with self._lock:
            cam = self._cams.get(cid)
            if cam is None:
                raise CameraInputError("câmera não encontrada")
            old = cam.cfg
            cfg = CamConfig(**{**asdict(old), "name": _clean(name, 40) if name is not None else old.name,
                               "room": _clean(room, 32) if room is not None else old.room,
                               "host": _clean(host, 63) if host is not None else old.host,
                               "user": (_clean(user, 32) or "admin") if user is not None else old.user,
                               "password": str(password) if password else old.password})
            self._check(cfg, skip=cid)
            rewire = (cfg.host, cfg.user, cfg.password) != (old.host, old.user, old.password)
        if rewire:
            fresh = self.make(cfg)
            if test:
                self._try(fresh)
        with self._lock:
            if cid not in self._cams:
                raise CameraInputError("câmera não encontrada")
            if rewire:
                self._cams[cid] = cam = fresh
            else:
                cam.cfg.name, cam.cfg.room = cfg.name, cfg.room
            self._persist()
        return cam

    def remove(self, cid: str) -> bool:
        with self._lock:
            cam = self._cams.pop(cid, None)
            if cam is None:
                return False
            if self.store is not None and cam.cfg.seed:
                self.store.ignored.add(fold(cam.cfg.seed))  # veio do .env: sem isso voltaria na próxima partida
            self._persist()
        return True


def build_cameras(settings) -> tuple[CameraHub, str]:
    """O cadastro de câmeras (`casa/cameras.json`), semeado pelo `ROBO_IPCAMS` do .env. Pode ser nenhuma."""
    store = CameraStore(Path(settings.db_path).expanduser().parent / "casa" / "cameras.json")
    store.seed(parse_cameras(getattr(settings, "ipcams", "")), time.time())
    hub = CameraHub(store=store, timeout_s=float(getattr(settings, "ipcam_timeout_s", 8.0) or 8.0))
    if not len(hub):
        return hub, "câmeras da casa: nenhuma (adicione em Câmeras, no painel)"
    return hub, "câmeras da casa: " + ", ".join(hub.names())


# ----------------------------------------------------------------------------- conferir pelo terminal
def main(argv: list[str] | None = None) -> None:
    import argparse

    from brain.config import load_settings

    ap = argparse.ArgumentParser(prog="python -m brain.home.ipcam", description="acha as câmeras da rede e testa as do cadastro")
    ap.add_argument("--foto", action="store_true", help="guarda uma foto de cada câmera do cadastro na pasta da memória (ao lado do banco)")
    ap.add_argument("--mover", choices=sorted(DIRECTIONS), help="gira um pouco cada câmera do cadastro")
    args = ap.parse_args(argv)
    s = load_settings()
    found = discover()
    print(f"câmeras na rede: {len(found)}")
    for cam in found:
        print(f"  {cam['ip']:<16} {cam['model']:<12} NS {cam['serial']}  ({cam['name']})")
    hub, msg = build_cameras(s)
    print(msg)
    for cam in hub.cameras:
        try:
            data = cam.photo()
            print(f"  {cam.name}: ok em {cam.ip()} — foto de {len(data) // 1024} KB")
            if args.foto:
                out = Path(s.db_path).expanduser().parent / f"camera-{fold(cam.name).replace(' ', '-')}.jpg"
                out.write_bytes(data)
                print(f"    foto em {out}")
            if args.mover:
                cam.move(args.mover, "pouco")
                print(f"    girou para {args.mover}")
        except CameraError as exc:
            print(f"  {cam.name}: {exc}")


if __name__ == "__main__":
    main()
