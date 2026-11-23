"""O ouvido da placa: a voz que o microfone I2S da Heltec manda pelo Wi‑Fi, quando alguém segura o botão por 2 s.

A placa não manda nada sozinha: só depois do gesto, e só para o endereço e o `token` que o Bip passou a ela pelo cabo
(`B>ouvido <ip> <porta> <token>`). Um pacote com outro token — outra coisa na rede tentando falar como a placa — é
jogado fora. Cada fala chega em pacotes UDP de 32 ms (`BIPA` + token + sequência + flags + kHz + amostras int16) e
termina com um pacote de fim (repetido três vezes); `MeshEar` junta, e entrega ao Bip a fala inteira, já em float32.

Quem transcreve é o que o Bip tiver: o Whisper do notebook, se estiver ligado; senão a OpenAI (`OpenAISTT`), e só se o
perfil deixar sair para a nuvem — o áudio é da casa.
"""

from __future__ import annotations

import hashlib
import hmac
import io
import secrets
import socket
import struct
import threading
import time
import wave
from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np

HEAD = struct.Struct("<4sIHBB")  # magic, token, sequência, flags, kHz
MAC_BYTES = 8  # no fim de cada pacote: HMAC-SHA256 do pacote com a chave do token (ver `ear_key`)
MAGIC = b"BIPA"
F_START, F_END, F_NO_SPEECH = 1, 2, 4
MAX_SECONDS = 15.0
GAP_S = 2.0
TOKEN_S = 60.0  # sem fala, o token (e a chave) troca a cada tanto: uma fala gravada da rede não vale depois
PREV_S = 10.0  # o token de antes ainda vale esse tempo para UMA fala nova (a placa pode não ter recebido o novo)  # sem pacote por esse tempo no meio de uma fala: a placa caiu do Wi‑Fi; entrega o que chegou


def load_secret(folder: Any = None) -> str:
    """O segredo que entrou no firmware. O `aplicar.py` o cria e o lê em `BIP_MESH_SECRET_FILE` ou, sem ela, em
    `data/malha/segredo` do projeto — não na pasta da malha do Bip, que fica ao lado da memória (`~/.robo/malha`, pelo
    `db_path`). Procura nos mesmos lugares, nessa ordem, e só por último em `<folder>/segredo`."""
    import os
    from pathlib import Path

    env = os.environ.get("BIP_MESH_SECRET_FILE")
    places = [Path(env)] if env else [Path(__file__).resolve().parents[2] / "data" / "malha" / "segredo"]
    if folder is not None:
        places.append(Path(folder) / "segredo")
    for p in places:
        try:
            text = p.read_text().strip()
        except OSError:
            continue
        if text:
            return text
    return ""


def ear_key(secret: str, token: int) -> bytes:
    """A chave da voz de um token: HMAC-SHA256 de "ouvido <token>" com o segredo do firmware. O token vai em claro pela
    rede (no `B>ouvido`); a chave, só a placa e o Bip calculam — então ninguém da rede manda voz como se fosse a placa."""
    return hmac.new(secret.encode(), f"ouvido {token:08x}".encode(), hashlib.sha256).digest()


def seal(key: bytes, packet: bytes) -> bytes:
    """O pacote com a assinatura no fim, como a placa manda (os testes montam pacotes assim)."""
    return packet + hmac.new(key, packet, hashlib.sha256).digest()[:MAC_BYTES]


def local_ip() -> str:
    """O IP deste computador na rede de casa (o que a placa alcança). Não manda nada: só pergunta a rota."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


@dataclass
class _Utterance:
    addr: tuple
    rate: int
    started: float
    last: float
    token: int = 0
    chunks: dict[int, bytes] = field(default_factory=dict)


class MeshEar:
    """Escuta a voz da placa numa porta UDP. `on_utterance(audio_float32, sample_rate, spoke)` roda na thread do ouvido."""

    def __init__(self, on_utterance: Callable[[np.ndarray, int, bool], Any], *, port: int = 8768, host: str = "0.0.0.0",
                 secret: str = "", clock: Callable[[], float] = time.time, start: bool = True) -> None:
        self.on_utterance = on_utterance
        self.secret = (secret or "").strip()  # o mesmo gravado no firmware (data/malha/segredo): assina o endereço
        self.port = port
        self.host = host
        self.clock = clock
        self.token = secrets.randbits(32) or 1
        self._prev_token = 0  # o de antes da última troca: as cópias do fim da fala que acabou ainda chegam com ele
        self._prev_at = 0.0
        self._prev_used = True
        self._token_at = clock()
        self._delivered = 0  # o último token que a placa recebeu (a ponte avisa): só troca depois de ela ter o atual
        self.allowed_ip = ""  # ligada pelo Wi‑Fi, a voz só vale vindo do IP da placa (a ponte acerta a cada volta)
        self.sock: socket.socket | None = None
        self.last_error = ""
        self.packets = 0
        self.rejected = 0
        self.utterances = 0
        self.last_at = 0.0
        self.last_s = 0.0
        self._cur: _Utterance | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        if start:
            self.open()
            self._thread = threading.Thread(target=self._run, name="malha-ouvido", daemon=True)
            self._thread.start()

    def open(self) -> None:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((self.host, self.port))
            s.settimeout(0.5)
            self.sock = s
        except OSError as exc:
            self.sock = None
            self.last_error = f"não consegui ouvir a porta UDP {self.port}: {exc}"

    def _key(self, token: int | None = None) -> bytes:
        token = self.token if token is None else token
        cache = self.__dict__.setdefault("_keys", {})
        if token not in cache:
            if len(cache) > 4:
                cache.clear()
            cache[token] = ear_key(self.secret, token)
        return cache[token]

    def rotate(self) -> None:
        """Um token novo (e com ele uma chave nova): uma fala gravada da rede não pode ser repetida depois. A ponte manda
        o novo para a placa assim que ele muda; o de antes ainda serve a uma fala que comece nos próximos `PREV_S`."""
        self._prev_token, self.token = self.token, secrets.randbits(32) or 1
        self._prev_at = self._token_at = self.clock()
        self._prev_used = False

    def delivered(self, token: int) -> None:
        """A ponte mandou este token à placa. A janela do token de antes conta daqui (é quando a placa passa a ter o
        novo), e só depois disso uma nova troca acontece."""
        if token == self.token and self._delivered != token:
            self._delivered = token
            self._prev_at = self.clock()

    def undelivered(self) -> None:
        """A ligação com a placa caiu: o que ela tem não é mais o que o Bip acha que mandou."""
        self._delivered = 0

    def refresh(self) -> bool:
        """Troca o token velho quando ninguém está falando — e só se a placa já tem o atual (com a ligação caída, ela
        continua com um token que vale, em vez de um que o Bip já jogou fora). True se trocou."""
        if (self.secret and self._cur is None and self._delivered == self.token
                and self.clock() - self._token_at >= TOKEN_S):
            self.rotate()
            return True
        return False

    def target(self) -> str:
        """O que vai para a placa: `<ip> <porta> <token> <assinatura>`. A placa só aceita com a assinatura certa — com o
        Wi‑Fi dela ligado, qualquer aparelho da rede consegue mandar comandos a ela, e sem isso poderia levar a voz para si."""
        msg = f"{local_ip()} {self.port} {self.token:08x}"
        sig = hmac.new(self.secret.encode(), msg.encode(), hashlib.sha256).hexdigest()[:16] if self.secret else "0" * 16
        return f"{msg} {sig}"

    def status(self) -> dict:
        return {"port": self.port, "listening": self.sock is not None, "signed": bool(self.secret), "utterances": self.utterances,
                "last_at": self.last_at or None,
                "last_s": round(self.last_s, 1), "rejected": self.rejected, "last_error": self.last_error}

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass

    # ------------------------------------------------------------ pacotes
    def feed(self, data: bytes, addr: tuple) -> None:
        """Um pacote que chegou (a thread chama; os testes também)."""
        if len(data) < HEAD.size:
            return
        magic, token, seq, flags, khz = HEAD.unpack_from(data)
        if magic != MAGIC or not token:
            self.rejected += 1
            return
        now = self.clock()
        cur = self._cur
        if token != self.token:
            if token != self._prev_token:
                self.rejected += 1
                return
            ongoing = cur is not None and cur.token == token
            # o começo de uma fala nova com o de antes (o primeiro pacote, com START, pode ter se perdido no UDP)
            fresh_start = not (flags & F_END) and not self._prev_used and now - self._prev_at < PREV_S
            if not (ongoing or fresh_start):
                if not flags & F_END:  # (as cópias do fim de uma fala já entregue: em silêncio)
                    self.rejected += 1
                    self.last_error = "chegou voz com um token que já passou (a placa não recebeu o novo a tempo)"
                return
        if self.allowed_ip and addr and addr[0] != self.allowed_ip:
            self.rejected += 1
            return
        if self.secret:  # com o segredo, só vale o pacote assinado com a chave deste token
            if len(data) < HEAD.size + MAC_BYTES:
                self.rejected += 1
                return
            data, mac = data[:-MAC_BYTES], data[-MAC_BYTES:]
            if not hmac.compare_digest(mac, hmac.new(self._key(token), data, hashlib.sha256).digest()[:MAC_BYTES]):
                self.rejected += 1
                return
        self.packets += 1
        with self._lock:
            cur = self._cur
            if flags & F_END and not flags & F_START and (cur is None or cur.addr != addr):
                return  # a cópia do fim (ele vai três vezes) de uma fala que já foi entregue
            if flags & F_START or cur is None or cur.addr != addr:  # uma fala nova (o fim da anterior se perdeu: fica a nova)
                cur = self._cur = _Utterance(addr=addr, rate=max(8, min(48, khz or 16)) * 1000, started=now, last=now, token=token)
                if token == self._prev_token:
                    self._prev_used = True  # o token de antes serviu a uma fala: não serve a outra
            cur.last = now
            body = data[HEAD.size:]
            if body and len(cur.chunks) * 512 / cur.rate < MAX_SECONDS:
                cur.chunks[seq] = body
            if flags & F_END:
                self._cur = None
                self._finish(cur, spoke=not flags & F_NO_SPEECH)

    def tick(self) -> None:
        """A placa sumiu no meio da fala (Wi‑Fi caiu): entrega o que chegou. E troca o token velho."""
        with self._lock:
            self.refresh()
        with self._lock:
            cur = self._cur
            if cur is not None and self.clock() - cur.last > GAP_S:
                self._cur = None
            else:
                cur = None
        if cur is not None:
            self._finish(cur, spoke=True)

    def _finish(self, u: _Utterance, *, spoke: bool) -> None:
        if self.secret and u.token == self.token:
            self.rotate()  # este token já serviu (uma fala com o de antes deixa o atual, que ninguém usou)
            self._prev_used = True  # e por isso não ganha a janela de "uma fala a mais"
        raw = b"".join(u.chunks[k] for k in sorted(u.chunks))
        audio = np.frombuffer(raw[: len(raw) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0
        self.utterances += 1
        self.last_at = self.clock()
        self.last_s = audio.size / u.rate
        try:
            self.on_utterance(audio, u.rate, spoke and audio.size > u.rate * 0.3)
        except Exception as exc:  # noqa: BLE001 - uma fala que deu errado não derruba o ouvido
            self.last_error = f"{type(exc).__name__}: {exc}"[:160]

    def _run(self) -> None:
        while not self._stop.is_set():
            if self.sock is None:
                self._stop.wait(5.0)
                self.open()
                continue
            try:
                data, addr = self.sock.recvfrom(4096)
            except socket.timeout:
                self.tick()
                continue
            except OSError as exc:
                self.last_error = str(exc)
                self._stop.wait(1.0)
                continue
            self.feed(data, addr)


class OpenAISTT:
    """Transcrição pela OpenAI (o mesmo `realtime_transcribe_model` da voz natural, `gpt-4o-mini-transcribe`): um pedido
    por fala, só quando alguém segurou o botão da placa."""

    name = "openai"

    def __init__(self, settings: Any, *, client: Any = None) -> None:
        self.model = getattr(settings, "realtime_transcribe_model", "gpt-4o-mini-transcribe") or "gpt-4o-mini-transcribe"
        self.language = (getattr(settings, "stt_language", "") or "pt")[:2]
        if client is None:
            from openai import OpenAI

            client = OpenAI(api_key=settings.openai_api_key, base_url=getattr(settings, "cloud_base_url", None) or None,
                            timeout=25.0, max_retries=1)
        self.client = client

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sample_rate)
            w.writeframes((np.clip(audio, -1.0, 1.0) * 32767).astype("<i2").tobytes())
        buf.name = "fala.wav"
        buf.seek(0)
        r = self.client.audio.transcriptions.create(model=self.model, file=buf, language=self.language)
        return (getattr(r, "text", "") or "").strip()
