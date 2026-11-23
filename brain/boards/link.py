"""As placas pela rede: cada bip-node manda um batimento UDP assinado por segundo (porta 8268), em broadcast.

    {"fw":"bip-node/1.0","id":"5ce522750714","funcao":"gas","up":61,"b":7,"seq":57,"rssi":-61,"estado":"ok","raw":212,"base":198,"limiar":317,"sig":"3ffa70ccae8f5a95"}

`sig` são os 8 primeiros bytes (16 hex) do HMAC‑SHA256, com a chave da placa, do texto do `{` até logo antes de
`,"sig":"` — assina-se o texto como foi enviado. `b` é o contador de boot da placa (só cresce) e `seq` conta os
pacotes desde o boot: pacote de boot antigo ou de `seq` já visto é repetição e não muda nada. Só pacote de placa
cadastrada, com assinatura certa e mais novo que o último altera o estado; o resto, no máximo, aparece em `unknown()`.

Avisos (`on_event`, chamado na thread `placas-udp`), só com o necessário — quem publica no barramento é o gerente:
    {"ev":"online","id"}  {"ev":"offline","id"}  {"ev":"desconhecida","id"}  {"ev":"mudou","id"}
Placa com função gás alimenta o `GasLink` (`self.gas`), que já sabe avisar, calar e perceber o silêncio.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import math
import socket
import threading
import time
from typing import TYPE_CHECKING, Callable

from brain.body.gas import STATES as GAS_STATES
from brain.body.gas import _home_address, _open_socket
from brain.boards.registry import ID_RE, KEY_RE, ROLES, BoardRegistry

if TYPE_CHECKING:
    from brain.body.gas import GasLink

    from .radar import WifiRadar

AUTOTESTE_SIG = "3ffa70ccae8f5a95"  # o que o `autoteste` do firmware tem de responder (vetor de teste do protocolo)
SIG_MARK = b',"sig":"'
MAX_PACKET = 600  # bytes; o batimento tem no máximo ~360
FRAME = ("fw", "id", "funcao", "up", "b", "seq", "rssi")  # o que não é leitura da função
_HEX = frozenset(b"0123456789abcdef")


def sign(body: bytes, key_hex: str) -> str:
    """A assinatura de um batimento: 16 hex = 8 primeiros bytes do HMAC‑SHA256(chave, corpo sem fechar a chave)."""
    return hmac.new(bytes.fromhex(key_hex), body, hashlib.sha256).digest()[:8].hex()


def split_signed(data: bytes) -> tuple[bytes, str] | None:
    """Separa `corpo,"sig":"<16 hex>"}` em (corpo, sig), cortando no último `,"sig":"`; None se não tem essa forma."""
    i = data.rfind(SIG_MARK)
    tail = data[i + len(SIG_MARK):].rstrip(b"\r\n \t\x00")
    if i <= 0 or not data.startswith(b"{") or len(tail) != 18 or not tail.endswith(b'"}') or not set(tail[:16]) <= _HEX:
        return None
    return data[:i], tail[:16].decode("ascii")


def _int(value: object, default: int = 0) -> int:
    try:
        return int(value)  # type: ignore[call-overload]
    except (TypeError, ValueError, OverflowError):
        return default


def _counter(value: object) -> int | None:
    """`b` e `seq` são inteiros de 32 bits sem sinal; qualquer outra coisa não vale."""
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 0xFFFFFFFF else None


FW_RE = re.compile(r"bip-node[\x21-\x7e]{0,24}")  # o que vem da rede vai para a tela: só ASCII visível


def _txt(s: str) -> str:
    """Texto vindo da rede sem o que não vira UTF‑8 (surrogate solto derrubaria a resposta JSON da tela)."""
    return s.encode("utf-8", "ignore").decode("utf-8")


def _reading(d: dict) -> dict:
    """Os campos da função (o que sobra do pacote), só valores simples: é o que a tela mostra em `data`."""
    out: dict = {}
    for k, v in d.items():
        if k in FRAME or len(out) >= 12:
            continue
        if isinstance(v, str):
            out[_txt(str(k))[:24]] = _txt(v)[:64]
        elif v is None or isinstance(v, (bool, int)) or (isinstance(v, float) and math.isfinite(v)):
            out[_txt(str(k))[:24]] = v
    return out


class BoardsLink:
    """Escuta os batimentos das placas, confere cada um e guarda quem está online. `gas` recebe as leituras de gás."""

    name = "placas"
    SILENT_S = 15.0  # a placa manda 1×/s; calada por esse tempo, caiu
    RETRY_S = 10.0  # porta ocupada: tenta de novo depois disso
    MAX_UNKNOWN = 20  # placas sem cadastro (ou com assinatura errada) lembradas ao mesmo tempo
    UNKNOWN_S = 60.0  # a desconhecida que parou de transmitir sai da lista
    MISSING_S = 90.0  # placa de gás cadastrada que não apareceu até aqui depois da partida: avisa
    FLUSH_S = 30.0  # o cadastro (visto agora, boot) vai para o disco no máximo a cada tanto

    def __init__(self, registry: BoardRegistry, port: int = 8268, *, clock: Callable[[], float] = time.time, start: bool = True) -> None:
        self.registry = registry
        self.port = port
        self.clock = clock
        self.gas: GasLink | None = None  # o gerente preenche (attach_gas)
        self.radar: WifiRadar | None = None  # radar de pessoas (`brain/boards/radar.py`): recebe o rssi de cada batimento aceito
        self.on_event: Callable[[dict], None] | None = None
        self.listening = False
        self.last_error = ""
        self._lock = threading.Lock()  # protege _live, _unknown e _expected (thread da rede × rotas)
        self._live: dict[str, dict] = {}  # id → {"online","last","ip","fw","up","rssi","role","data","boot","seq"}
        self._unknown: dict[str, dict] = {}  # id → {"fw","ip","last","why"}
        self._started = clock()
        self._expected: set[str] | None = {b.id for b in registry.list() if b.role == "gas"}  # None = já conferidas
        self._sock: socket.socket | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        if start:
            self._thread = threading.Thread(target=self._run, name="placas-udp", daemon=True)
            self._thread.start()

    # ------------------------------------------------------------ pacotes
    def feed(self, data: bytes, ip: str) -> None:
        """Um pacote chegou de `ip`. Só o de placa cadastrada, bem assinado e mais novo que o último muda alguma coisa."""
        if len(data) > MAX_PACKET or not _home_address(ip):
            return
        parts = split_signed(data)
        if parts is None:
            return
        body, sig = parts
        try:
            d = json.loads((body + b"}").decode("utf-8"))
        except (ValueError, RecursionError):
            return
        if not isinstance(d, dict):
            return
        fw, bid = d.get("fw"), d.get("id")
        if not isinstance(fw, str) or not FW_RE.fullmatch(fw) or not isinstance(bid, str) or not ID_RE.fullmatch(bid):
            return
        board = self.registry.get(bid)
        if board is None:
            self._note_unknown(bid, fw, ip, "sem cadastro")
            return
        try:
            good = bool(KEY_RE.fullmatch(board.key)) and hmac.compare_digest(sign(body, board.key), sig)  # chave vazia não assina nada
        except ValueError:  # chave do cadastro estragada
            good = False
        if not good:
            self._note_unknown(bid, fw, ip, "assinatura")
            return
        b, seq = _counter(d.get("b")), _counter(d.get("seq"))
        if b is None or seq is None:
            return
        role = _txt(d["funcao"]) if isinstance(d.get("funcao"), str) else board.role
        events: list[dict] = []
        with self._lock:
            st = self._live.get(bid)
            # repetição: boot menor que o último aceito, ou o mesmo boot com seq que já passou (depois de o Bip
            # reiniciar a memória de seq está vazia: o boot guardado no cadastro continua valendo)
            last_seq = st["seq"] if st is not None and st["boot"] == board.boot else 0
            new_boot = b > board.boot
            if not new_boot and not (b == board.boot and seq > last_seq):
                return
            if st is None or not st["online"]:
                events.append({"ev": "online", "id": bid})
            rssi = d.get("rssi")
            self._live[bid] = {"online": True, "last": self.clock(), "ip": ip, "fw": fw, "up": _int(d.get("up")),
                               "rssi": rssi if isinstance(rssi, int) and not isinstance(rssi, bool) else None,
                               "role": role[:16], "data": _reading(d), "boot": b, "seq": seq}
            self._unknown.pop(bid, None)
            if self._expected is not None:
                self._expected.discard(bid)
        try:
            self.registry.seen(bid, ip, fw, boot=b if new_boot else None)
            if role != board.role and role in ROLES:  # a verdade sobre a função é o pacote assinado
                was = board.role
                self.registry.update(bid, role=role)
                events.append({"ev": "mudou", "id": bid})
                if was == "gas" and self.gas is not None:
                    self.gas.forget(bid)
        except Exception:  # noqa: BLE001 - cadastro que não grava não pode segurar a leitura de gás
            pass
        if self.registry.get(bid) is board:  # esquecida no meio do caminho: não chega ao gás
            self._deliver(bid, role, board.place, d, ip)
            radar = self.radar
            if radar is not None:
                try:
                    radar.feed(bid, d.get("rssi"))
                except Exception:  # noqa: BLE001 - o radar é um extra: não pode calar as placas
                    pass
        self._emit(events)

    def _deliver(self, bid: str, role: str, place: str, d: dict, ip: str) -> None:
        """Entrega a leitura a quem reage a ela. Hoje: função gás → `GasLink.feed_packet` (o reator do gás não muda)."""
        gas = self.gas
        if role == "gas" and gas is not None and d.get("estado") in GAS_STATES:
            gas.feed_packet({"id": bid, "local": place or "casa", "estado": d["estado"], "raw": _int(d.get("raw")),
                             "base": _int(d.get("base")), "limiar": _int(d.get("limiar")), "up": _int(d.get("up"))}, ip)

    def _note_unknown(self, bid: str, fw: str, ip: str, why: str) -> None:
        now = self.clock()
        with self._lock:
            old = self._unknown.get(bid)
            if old is None:
                self._prune_unknown(now)
                if len(self._unknown) >= self.MAX_UNKNOWN:
                    return  # enxurrada de ids: os que já estão na lista ficam
            self._unknown[bid] = {"fw": fw, "ip": ip, "last": now, "why": why}
            fresh = old is None or old["why"] != why
        if fresh:
            self._emit([{"ev": "desconhecida", "id": bid}])

    def _prune_unknown(self, now: float) -> None:
        for bid in [k for k, u in self._unknown.items() if now - u["last"] > self.UNKNOWN_S]:
            del self._unknown[bid]

    def check_silence(self) -> None:
        """Quem calou por `SILENT_S` caiu; e, uma vez só, a placa de gás cadastrada que nunca apareceu vira `sumiu` no gás."""
        now = self.clock()
        events: list[dict] = []
        gone: list[str] = []
        missing: list[str] = []
        gas = self.gas
        with self._lock:
            for bid, st in list(self._live.items()):
                if self.registry.get(bid) is None:  # esquecida: some sem aviso
                    del self._live[bid]
                    gone.append(bid)
                elif st["online"] and now - st["last"] > self.SILENT_S:
                    st["online"] = False
                    events.append({"ev": "offline", "id": bid})
            self._prune_unknown(now)
            if self._expected is not None and gas is not None and now - self._started >= self.MISSING_S:
                missing, self._expected = sorted(self._expected), None
        for bid in gone:
            if gas is not None:
                gas.forget(bid)
        for bid in missing:
            board = self.registry.get(bid)
            if board is not None and board.role == "gas" and gas is not None:
                gas.report_missing(bid, board.place or "casa")
        self._emit(events)

    def _emit(self, events: list[dict]) -> None:
        for ev in events:
            cb = self.on_event
            if cb is None:
                return
            try:
                cb(ev)
            except Exception:  # noqa: BLE001 — quem ouve o aviso não pode derrubar a escuta das placas
                self.last_error = "falha ao avisar de uma placa"

    def _run(self) -> None:
        flush_at = time.monotonic() + self.FLUSH_S
        while not self._stop.is_set():
            if self._sock is None:
                try:
                    self._sock = _open_socket(self.port)
                    self.listening, self.last_error = True, ""
                except OSError as exc:
                    self.last_error = f"porta UDP {self.port}: {exc}"
                    try:
                        self.check_silence()  # sem porta ninguém chega: quem estava online (ou era esperado) vira "sumiu"
                    except Exception:  # noqa: BLE001
                        pass
                    self._stop.wait(self.RETRY_S)
                    continue
            try:
                data, addr = self._sock.recvfrom(1024)
            except socket.timeout:
                data, addr = b"", None
            except OSError as exc:  # rede caiu, socket fechado
                if not self._stop.is_set():
                    self.last_error = str(exc)
                self._close_socket()
                self._stop.wait(1.0)
                continue
            try:
                if addr is not None:
                    self.feed(data, addr[0])
                self.check_silence()
                if time.monotonic() >= flush_at:
                    flush_at = time.monotonic() + self.FLUSH_S
                    self.registry.flush()
            except Exception as exc:  # noqa: BLE001 — um pacote torto ou o disco cheio não podem calar as placas
                self.last_error = f"erro ao tratar um pacote ({type(exc).__name__})"

    # ------------------------------------------------------------ para o gerente e as rotas
    def live(self, bid: str) -> dict | None:
        """O estado ao vivo de uma placa ouvida desde a partida: {"online","age_s","ip","fw","up","rssi","role","data"}."""
        now = self.clock()
        with self._lock:
            st = self._live.get(bid)
            if st is None:
                return None
            return {"online": st["online"], "age_s": round(now - st["last"], 1), "ip": st["ip"], "fw": st["fw"], "up": st["up"],
                    "rssi": st["rssi"], "role": st["role"], "data": dict(st["data"])}

    def unknown(self) -> list[dict]:
        """Quem transmite sem valer: [{"id","fw","ip","age_s","why"}], why "sem cadastro" ou "assinatura"; a mais recente primeiro."""
        now = self.clock()
        with self._lock:
            return [{"id": bid, "fw": u["fw"], "ip": u["ip"], "age_s": round(now - u["last"], 1), "why": u["why"]}
                    for bid, u in sorted(self._unknown.items(), key=lambda kv: (-kv[1]["last"], kv[0]))]

    def drop(self, bid: str) -> None:
        """A placa foi esquecida (ou vai ser configurada de novo): some do estado ao vivo, das desconhecidas e do gás."""
        with self._lock:
            self._live.pop(bid, None)
            self._unknown.pop(bid, None)
            if self._expected is not None:
                self._expected.discard(bid)
        gas = self.gas
        if gas is not None:
            gas.forget(bid)
        if self.radar is not None:
            self.radar.drop(bid)

    def status(self) -> dict:
        return {"port": self.port, "listening": self.listening, "last_error": self.last_error}

    def _close_socket(self) -> None:
        self.listening = False
        sock, self._sock = self._sock, None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    def close(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        self._close_socket()
        self.registry.flush()
