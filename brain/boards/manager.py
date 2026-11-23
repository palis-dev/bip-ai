"""O gerente das placas: junta o cadastro (`registry`), a escuta da rede (`link`) e a USB (`usb`, `flash`).

É o que a tela "Placas" e o `/placas` enxergam:
- `snapshot()`: tudo de uma vez (placas com o estado ao vivo, quem transmite sem cadastro, sensores antigos, a USB, o
  Wi‑Fi guardado, as ferramentas de gravação e a tarefa em andamento);
- `start_probe(porta)` e `start_setup(porta, …)`: o assistente de "placa nova". Rodam numa thread própria
  (`placas-tarefa`, uma por vez) e nunca como tarefa do cérebro. A tela acompanha por `job()`. As fases de instalar:

      porta → identificar → chip → gravar → acordar → autoteste → redes → configurar → wifi → rede → pronto

  A porta é reservada antes de abrir (rosto e toque param de olhá-la) e a identificação é refeita já com a reserva: só
  se grava o que não é rosto, toque nem servos, nunca pela USB nativa, e placa muda ou com outro programa só com o
  "pode gravar" do dono. A placa só entra no cadastro depois que o Wi‑Fi entrou.
- erros: `BoardError(code)`, com `message` e `fix` do catálogo `ERRORS` (o que deu errado e o que fazer).

A senha do Wi‑Fi sai do cofre só na fase `configurar`, direto para a serial (`_send_config`): não fica em atributo, em
`job`, em log, em evento nem em exceção. No barramento (`publish`) vai só {kind, id?, status?, phase?, progress?}: os
eventos chegam a qualquer aparelho da casa; quem quer o resto busca o `snapshot()`, que é só do dono.
"""

from __future__ import annotations

import copy
import os
import secrets
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from .flash import MESSAGES as FLASH_MESSAGES
from .flash import FlashError, Flasher, compare_mac
from .link import AUTOTESTE_SIG, BoardsLink
from .registry import ID_RE, ROLES, Board, BoardRegistry, WifiVault
from .usb import FACE_LOOKING, OWNER_TEXT, NodeSerial, NodeSerialError, PortBusy, PortGuard, UsbPort, list_usb

try:
    import fcntl
except ImportError:  # Windows: sem trava entre dois Bips
    fcntl = None  # type: ignore[assignment]

if TYPE_CHECKING:
    from brain.body.gas import GasLink
    from brain.config import Settings


def _e(message: str, fix: str, status: int = 409) -> dict:
    return {"message": message, "fix": fix, "status": status}


# código → o que aconteceu (`message`), o que fazer (`fix`) e o status HTTP que a rota devolve (`status`)
ERRORS: dict[str, dict] = {
    "porta_sumiu": _e("essa porta não está na USB", "confira o cabo (cabo só de carga não aparece), ligue a placa direto no notebook e tente de novo", 404),
    "porta_dono": _e("esta porta é de outra parte do Bip — não mexo nela", "ligue a placa nova em outra porta USB"),
    "rosto_olhando": _e(FACE_LOOKING, "espere uns segundos e tente de novo"),
    "porta_ocupada": _e("não consegui abrir a porta da placa", "feche o monitor serial (ou a IDE) que estiver usando essa porta e tente de novo"),
    "usb_nativa": _e("esta é a USB nativa da placa (como a do rosto) e eu não gravo por ela", "use a porta da placa marcada UART ou COM"),
    "outro_bip": _e("outro Bip neste notebook já está cuidando da USB", "configure a placa pelo painel do outro Bip, ou feche-o e reinicie este"),
    "ja_rodando": _e("já tem uma placa sendo configurada", "espere terminar, ou cancele a tarefa em andamento"),
    "sem_esptool": _e("falta o esptool para gravar placas",
                      "instale o PlatformIO ou rode pip install esptool (ou aponte ROBO_BOARDS_ESPTOOL para ele) e reinicie o Bip"),
    "sem_firmware": _e("o firmware pronto das placas não está completo", "rode ./scripts/placas-firmware e tente de novo"),
    "chip_desconhecido": _e("não consegui descobrir o chip desta placa", "escolha o tipo dela na tela e tente de novo"),
    "chip_sem_suporte": _e("ainda não há firmware do Bip para este chip", "use uma placa ESP32‑S3 ou ESP8266"),
    "flash_pequena": _e("a memória desta placa é pequena demais para o firmware do Bip", "use uma placa com 4 MB de flash ou mais"),
    "nao_entrou_gravacao": _e("a placa não entrou em modo de gravação", "segure o botão BOOT (no NodeMCU é o FLASH), aperte RESET, solte o BOOT e tente de novo; no D1 mini, que só tem RESET, confira o cabo e a porta"),
    "gravacao_falhou": _e("a gravação falhou", "ligue a placa direto no notebook (sem hub), com cabo de dados, e tente de novo"),
    "placa_muda": _e("a placa não respondeu como placa do Bip depois de gravada",
                     "tire e ponha o cabo USB e tente de novo; no ESP32‑S3 use a porta marcada UART ou COM"),
    "autoteste": _e("a placa errou o autoteste da assinatura",
                    "tente de novo; se repetir, o firmware pronto está com defeito: rode ./scripts/placas-firmware"),
    "placa_trocada": _e("a placa que respondeu não é a que foi gravada", "deixe só a placa nova na USB e comece de novo"),
    "sem_confirmacao": _e("esta placa não se identificou como placa do Bip: gravar apaga o programa que estiver nela",
                          "marque «pode gravar» na tela e tente de novo"),
    "sem_wifi": _e("defina o Wi‑Fi das placas primeiro", "em Placas → Wi‑Fi das placas, digite o nome da rede e a senha", 400),
    "rede_invisivel": _e("a placa não enxerga a rede guardada",
                         "as placas só usam Wi‑Fi de 2,4 GHz: confira o nome da rede (maiúsculas contam) e aproxime do roteador, ou use «Tentar mesmo assim»"),
    "senha": _e("a senha do Wi‑Fi não foi aceita", "confira a senha em «Wi‑Fi das placas» e tente de novo"),
    "rede": _e("a placa não achou a rede", "as placas só enxergam 2,4 GHz: confira o nome da rede (maiúsculas contam) em «Wi‑Fi das placas»"),
    "tempo": _e("a placa não conseguiu entrar no Wi‑Fi a tempo", "aproxime a placa do roteador e tente de novo"),
    "recusada": _e("esta placa é parte do Bip — não gravo por cima dela", "ligue na USB a placa nova que você quer configurar"),
    "cancelada": _e("cancelado", "é só começar de novo quando quiser"),
    # fora da lista do contrato: validação dos pedidos e o que sobrou
    "config_recusada": _e("a placa não aceitou a configuração", "tente de novo; se repetir, grave a placa de novo (gravar: sim)"),
    "sem_nome": _e("dê um nome para a placa", "escreva um nome, por exemplo «Gás da cozinha»", 400),
    "nome_vazio": _e("nome vazio", "escreva um nome para a placa", 400),
    "funcao": _e("função desconhecida", "escolha uma das funções da lista", 400),
    "wifi_invalido": _e("rede Wi‑Fi inválida", "confira o nome da rede e a senha", 400),
    "nao_encontrada": _e("placa não encontrada", "atualize a tela: ela pode ter sido esquecida", 404),
    "sem_tarefa": _e("nenhuma tarefa rodando", "não há o que cancelar"),
    "erro": _e("erro inesperado ao mexer na placa", "tente de novo; se repetir, reinicie o Bip", 500),
}

# o que nunca é gravado, pelo que a placa fala
REFUSED = {"rosto": "esta é a placa do rosto do Bip — não gravo por cima dela",
           "toque": "esta é a placa de toque do Bip — não gravo por cima dela",
           "servos": "esta é a placa dos servos do Bip — não gravo por cima dela"}
PHASES = ("porta", "identificar", "chip", "gravar", "acordar", "autoteste", "redes", "configurar", "wifi", "rede", "pronto")
_CONFIG_FIX = {"ssid": "o nome da rede guardado não serve para a placa: redefina em «Wi‑Fi das placas»",
               "senha": "a senha guardada tem um tamanho que a placa não aceita: redefina em «Wi‑Fi das placas»",
               "sem-resposta": "a placa não confirmou a configuração: tire e ponha o cabo USB e tente de novo"}


class BoardError(Exception):
    """Erro das placas com código do catálogo. `message` (o que aconteceu), `fix` (o que fazer) e `status` (HTTP)."""

    def __init__(self, code: str, message: str | None = None, *, fix: str | None = None, status: int | None = None, result: dict | None = None) -> None:
        base = ERRORS.get(code, ERRORS["erro"])
        self.code = code
        self.message = message or base["message"]
        self.fix = base["fix"] if fix is None else fix
        self.status = int(status or base["status"])
        self.result = result  # o que a tela precisa para oferecer a saída (as redes, no `rede_invisivel`)
        super().__init__(self.message)

    @property
    def detail(self) -> str:
        return self.message

    def as_dict(self) -> dict:
        """O corpo da resposta de erro da API: {"detail", "code", "fix"}."""
        return {"detail": self.message, "code": self.code, "fix": self.fix}


def _markup(text: str) -> str:
    """Para o terminal do simulador (marcação do rich): apagado, com os colchetes do texto sem efeito."""
    return "[dim]" + text.replace("[", "\\[") + "[/]"


def _clean(text: object, size: int) -> str:
    return " ".join(str(text or "").split())[:size].strip()


def _mac(bid: str) -> str:
    return ":".join(bid[i:i + 2] for i in range(0, 12, 2)) if ID_RE.match(bid or "") else ""


class BoardManager:
    """Cadastro + rede + USB num lugar só. As rotas e o `/placas` falam com ele; ele nunca fala com o cérebro."""

    name = "placas"
    CLAIM_S = 6.0  # espera a sonda do rosto/toque soltar a porta
    IDENTIFY_S = 4.0  # ouvindo o que a placa fala (placa muda gasta o tempo todo)
    HELLO_S = 25.0  # a placa recém-gravada liga (o ESP8266 formata o LittleFS no primeiro boot)
    AUTOTEST_S = 5.0
    SCAN_S = 10.0  # a placa varre as redes
    WIFI_S = 35.0  # manda a configuração e espera o Wi‑Fi entrar (a placa avisa o motivo em 20 s)
    BEAT_S = 20.0  # o primeiro batimento assinado pela rede
    USB_CACHE_S = 1.0  # a lista da USB é refeita no máximo a cada tanto
    WATCH_S = 3.0  # com porta reservada, confere se a placa já saiu da USB
    MAX_LOG = 120

    def __init__(self, settings: "Settings | Any", registry: BoardRegistry, vault: WifiVault, link: BoardsLink, guard: PortGuard, flasher: Flasher, *,
                 opener: Callable[[str, int], object] | None = None, comports: Callable[[], list] | None = None,
                 clock: Callable[[], float] = time.time, lock_path: Path | None = None) -> None:
        self.settings = settings
        self.registry = registry
        self.vault = vault
        self.link = link
        self.guard = guard
        self.flasher = flasher
        self.clock = clock
        self.gas: GasLink | None = link.gas
        self.publish: Callable[..., None] = lambda kind, data, keep=True: None  # (kind, data, *, keep); o Simulator troca pelo dele
        self.out: Callable[[str], None] = lambda text: None  # linha para o terminal; o Simulator troca
        self.on_close: list[Callable[[], None]] = []  # o que mais fechar junto (a placa de mentira)
        self._opener = opener
        self._comports = comports
        self._lock = threading.RLock()  # protege a tarefa (`_job`) entre a thread dela e as rotas
        self._job: dict | None = None
        self._job_id = 0
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_pub = 0.0
        self._usb_lock = threading.Lock()
        self._usb_cache: tuple[float, list[UsbPort]] | None = None
        self._stop = threading.Event()
        self._watcher: threading.Thread | None = None
        self._finder: threading.Thread | None = None
        self._lock_fd: int | None = None
        self.lock_path = Path(lock_path) if lock_path is not None else None
        self.usb_owner = self._take_lock()  # False: outro Bip neste notebook já cuida da USB
        link.on_event = self._on_link

    def __repr__(self) -> str:
        return f"BoardManager(placas={len(self.registry.list())}, porta_udp={self.link.port}, usb_owner={self.usb_owner})"

    # ------------------------------------------------------------ a trava entre dois Bips
    def _take_lock(self) -> bool:
        """`placas.lock` com flock exclusivo, sem esperar: só um Bip por notebook mexe na USB."""
        if self.lock_path is None or fcntl is None:
            return True
        try:
            self.lock_path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        except OSError:
            return True  # sem onde pôr a trava: segue (um Bip só é o caso comum)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return False
        self._lock_fd = fd
        return True

    def _drop_lock(self) -> None:
        fd, self._lock_fd = self._lock_fd, None
        if fd is not None:
            try:
                if fcntl is not None:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                os.close(fd)
            except OSError:
                pass

    # ------------------------------------------------------------ avisos
    def _emit(self, kind: str, bid: str | None = None, *, keep: bool = True, **extra: object) -> None:
        """Um evento `placas` no barramento: só o tipo, o id da placa e o andamento da tarefa (nada de porta, rede ou IP)."""
        data: dict = {"kind": kind}
        if bid:
            data["id"] = bid
        data.update(extra)
        try:
            self.publish("placas", data, keep=keep)
        except Exception:  # noqa: BLE001 - o painel fora do ar não pode parar as placas
            pass

    def _say(self, text: str) -> None:
        try:
            self.out(_markup(text))
        except Exception:  # noqa: BLE001 - o terminal fora do ar não pode parar as placas
            pass

    def _on_link(self, ev: dict) -> None:
        """Aviso da escuta (thread `placas-udp`): vai para o barramento e, se a placa entrou ou caiu, para o terminal."""
        kind, bid = ev.get("ev"), ev.get("id")
        if kind not in ("online", "offline", "desconhecida", "mudou") or not isinstance(bid, str):
            return
        self._emit(kind, bid)
        if kind in ("online", "offline"):
            board = self.registry.get(bid)
            self._say(f"📟 placa «{(board.name if board else '') or bid}» {'online' if kind == 'online' else 'sem sinal'}")

    # ------------------------------------------------------------ a USB
    def _usb(self, fresh: bool = False) -> list[UsbPort]:
        """O que está na USB (sem abrir nada). Ao refazer a lista, solta as reservas das portas que saíram."""
        with self._usb_lock:
            now = time.monotonic()
            if fresh or self._usb_cache is None or now - self._usb_cache[0] > self.USB_CACHE_S:
                try:
                    ports = list_usb(self._comports)
                except Exception:  # noqa: BLE001 - sem pyserial, ou a lista do sistema falhou
                    ports = []
                self._usb_cache = (now, ports)
                present = {u.port for u in ports}
                job = self._job
                if job is not None and job["status"] == "rodando":
                    present.add(job["port"])  # a placa some por um instante ao reiniciar: a reserva da tarefa fica
                self.guard.prune(present)
            return list(self._usb_cache[1])

    def _usb_view(self, u: UsbPort) -> dict:
        owner = self.guard.owner_of(u.port)
        busy = ERRORS["usb_nativa"]["message"] if u.native and not owner else self.guard.busy(u.port)
        return {**u.public(), "owner": owner, "busy": busy, "claimed": u.port in self.guard.claimed}

    def _watch_claims(self) -> None:
        """Enquanto houver porta reservada, olha a USB de tempos em tempos: placa tirada devolve a porta ao rosto e ao toque."""
        with self._lock:
            if self._stop.is_set() or not self.guard.claimed or (self._watcher is not None and self._watcher.is_alive()):
                return
            self._watcher = threading.Thread(target=self._watch, name="placas-usb", daemon=True)
            self._watcher.start()

    def _watch(self) -> None:
        while not self._stop.wait(self.WATCH_S):
            self._usb(fresh=True)
            if not self.guard.claimed:
                return

    # ------------------------------------------------------------ as ferramentas de gravação
    def find_tools_later(self, finder: Callable[[], Any]) -> None:
        """Procura o esptool numa thread (`placas-esptool`), para não segurar a partida do Bip: o binário que o PlatformIO
        traz leva segundos só para dizer a versão. `finder()` devolve o `Tools`; a tarefa que precisar gravar espera por ele."""
        def work() -> None:
            try:
                tools = finder()
            except Exception:  # noqa: BLE001 - sem esptool: a tela avisa e o resto das placas funciona
                return
            self.flasher.tools = tools
            try:
                self.flasher.status(max_age_s=0.0)  # refaz o que a tela mostra
            except Exception:  # noqa: BLE001
                pass
            self._emit("mudou")

        self._finder = threading.Thread(target=work, name="placas-esptool", daemon=True)
        self._finder.start()

    def _searching(self) -> bool:
        return self._finder is not None and self._finder.is_alive()

    def _wait_tools(self, cancel: threading.Event) -> None:
        if self._searching():
            self._log("info", "procurando o esptool…")
        while self._searching() and not cancel.is_set():
            time.sleep(0.05)
        self._check(cancel)

    def _tools(self) -> dict:
        try:
            tools = self.flasher.status()
        except Exception:  # noqa: BLE001 - o disco do firmware pronto falhou: a tela mostra "sem firmware"
            tools = {"esptool": False, "firmware": "", "firmware_ready": False, "firmware_stale": False, "envs": []}
        if self._searching():
            tools["esptool"] = True  # ainda procurando: a tela não acusa a falta antes da hora (a tarefa espera a resposta)
        return {**tools, "usb_owner": self.usb_owner}

    # ------------------------------------------------------------ para a tela

    def _view(self, board: Board, fw_now: str | None = None) -> dict:
        """A placa para a tela: o cadastro (sem a chave) mais o estado ao vivo."""
        live = self.link.live(board.id)
        fw_now = self._tools()["firmware"] if fw_now is None else fw_now
        d = board.public()
        fw = (live["fw"] if live else "") or board.fw
        age = live["age_s"] if live else (round(max(0.0, self.clock() - board.last_seen), 1) if board.last_seen else None)
        d.update(fw=fw, role_label=ROLES.get(board.role, {}).get("label", board.role), fw_current=not fw_now or not fw or fw == fw_now,
                 online=bool(live and live["online"]), age_s=age, ip=(live["ip"] if live else "") or board.last_ip,
                 rssi=live["rssi"] if live else None, up=live["up"] if live else None, data=live["data"] if live else {})
        return d

    def _legacy(self) -> list[dict]:
        """Sensores que o `GasLink` ouve e que não são placas cadastradas (o firmware antigo bip-gas, sem assinatura)."""
        gas = self.gas
        if gas is None:
            return []
        return [{k: s[k] for k in ("id", "local", "estado", "ip", "online", "age_s")} for s in gas.status()["sensors"]
                if self.registry.get(s["id"]) is None]

    def board(self, bid: str) -> dict | None:
        """Uma placa (pública + ao vivo), ou None se não está no cadastro."""
        b = self.registry.get(bid) if isinstance(bid, str) else None
        return self._view(b) if b is not None else None

    def snapshot(self) -> dict:
        tools = self._tools()
        st = self.link.status()
        return {"boards": [self._view(b, tools["firmware"]) for b in self.registry.list()], "unknown": self.link.unknown(), "legacy": self._legacy(),
                "usb": [self._usb_view(u) for u in self._usb()], "wired": self.guard.wired(), "wifi": self.vault.info(),
                "roles": [{"key": k, **v} for k, v in ROLES.items()], "tools": tools,
                "listening": st["listening"], "port": st["port"], "last_error": st["last_error"], "job": self.job()}

    @property
    def radar(self):
        """O radar de pessoas pelo Wi‑Fi (`WifiRadar`), ou None se está desligado."""
        return self.link.radar

    def radar_view(self) -> dict:
        """Para a tela: o radar inteiro, ou só {"enabled": False} quando está desligado (`ROBO_RADAR_ENABLED=false`)."""
        radar = self.link.radar
        return radar.snapshot() if radar is not None else {"enabled": False}

    def summary(self) -> dict:
        """Para o `/api/state`: quantas placas, quantas online e quantas portas na USB esperando o dono."""
        boards = self.registry.list()
        online = sum(1 for b in boards if (self.link.live(b.id) or {}).get("online"))
        usb = sum(1 for u in self._usb() if not u.native and not self.guard.owner_of(u.port))
        return {"total": len(boards), "online": online, "usb": usb}

    # ------------------------------------------------------------ cadastro e Wi‑Fi
    def update(self, bid: str, *, name: str | None = None, place: str | None = None) -> dict:
        """Troca o nome e/ou o cômodo (só no Bip: a placa nem fica sabendo). Devolve a placa."""
        if not isinstance(bid, str) or self.registry.get(bid) is None:
            raise BoardError("nao_encontrada")
        if name is not None and not _clean(name, 40):
            raise BoardError("nome_vazio")
        board = self.registry.update(bid, name=name, place=place)
        if board is None:
            raise BoardError("nao_encontrada")
        self._emit("mudou", bid)
        return self._view(board)

    def forget(self, bid: str) -> bool:
        """Esquece a placa: sai do cadastro, do estado ao vivo e dos sensores de gás. False se ela não existia."""
        if not isinstance(bid, str) or not self.registry.forget(bid):
            return False
        self.link.drop(bid)
        if self.gas is not None:
            self.gas.forget(bid)
        self._emit("mudou", bid)
        return True

    def attach_gas(self, gas_link: "GasLink | None") -> None:
        """Liga o `GasLink`: as placas com função gás passam a alimentá-lo (a ordem em que os dois nascem não importa)."""
        self.gas = gas_link
        self.link.gas = gas_link

    def wifi(self) -> dict:
        return self.vault.info()

    def set_wifi(self, ssid: str, password: str) -> dict:
        """Guarda a rede das placas. O erro de validação tem texto fixo (nem o nome nem a senha digitados aparecem)."""
        try:
            self.vault.set(ssid, password)
        except ValueError as exc:
            raise BoardError("wifi_invalido", str(exc)) from None
        self._emit("mudou")
        return self.vault.info()

    def clear_wifi(self) -> None:
        self.vault.clear()
        self._emit("mudou")

    # ------------------------------------------------------------ a tarefa: estado
    def _running(self) -> bool:
        return self._job is not None and self._job["status"] == "rodando"

    def job(self) -> dict | None:
        """A última tarefa (rodando ou terminada), ou None se não houve nenhuma desde a partida."""
        with self._lock:
            return copy.deepcopy(self._job)

    def _publish_job(self, *, keep: bool = False, force: bool = True) -> None:
        with self._lock:
            job = self._job
            if job is None:
                return
            now = time.monotonic()
            if not force and now - self._last_pub < 0.3:
                return
            self._last_pub = now
            extra = {"status": job["status"], "phase": job["phase"], "progress": job["progress"]}
        self._emit("tarefa", keep=keep, **extra)

    def _log(self, lvl: str, text: str) -> None:
        with self._lock:
            if self._job is not None:
                self._job["log"].append({"t": self.clock(), "lvl": lvl, "text": str(text)[:300]})
                del self._job["log"][:-self.MAX_LOG]

    def _phase(self, phase: str, text: str = "") -> None:
        with self._lock:
            if self._job is not None:
                self._job["phase"], self._job["progress"] = phase, 0
        if text:
            self._log("info", text)
        self._publish_job()

    def _progress(self, pct: int) -> None:
        with self._lock:
            if self._job is not None:
                self._job["progress"] = max(0, min(100, int(pct)))
        self._publish_job(force=False)

    def _tool_line(self, line: str) -> None:
        """Linha do esptool: vai para o log da tarefa (o progresso em % não: ele já anda a barra; nem linha vazia ou de enfeite)."""
        text = line.strip()
        if text and "%" not in text and set(text) - set("=-"):
            self._log("info", text)

    @staticmethod
    def _check(cancel: threading.Event) -> None:
        if cancel.is_set():
            raise BoardError("cancelada")

    # ------------------------------------------------------------ a tarefa: começar e cancelar
    def _precheck(self, port: str) -> UsbPort:
        """As travas que valem antes de qualquer tarefa: um Bip só, uma tarefa só, porta na USB, não nativa, sem dono e livre."""
        if not self.usb_owner:
            raise BoardError("outro_bip")
        if self._running():
            raise BoardError("ja_rodando")
        u = next((u for u in self._usb(fresh=True) if isinstance(port, str) and (u.port == port or port in u.aliases)), None)
        if u is None:
            raise BoardError("porta_sumiu")
        if u.native:
            raise BoardError("usb_nativa")
        owner = self.guard.owner_of(u.port)
        if owner:
            raise BoardError("porta_dono", OWNER_TEXT[owner])
        if self.guard.busy(u.port):
            raise BoardError("rosto_olhando")
        return u

    def _begin(self, kind: str, port: str, opts: dict) -> dict:
        with self._lock:
            if self._running():
                raise BoardError("ja_rodando")
            self._job_id += 1
            self._cancel = threading.Event()
            self._job = {"id": self._job_id, "kind": kind, "port": port, "status": "rodando", "phase": "porta", "progress": 0, "log": [],
                         "result": None, "error": "", "error_code": "", "fix": "", "warning": ""}
            self._thread = threading.Thread(target=self._run, args=(kind, port, opts, self._cancel), name="placas-tarefa", daemon=True)
            thread = self._thread
            first = copy.deepcopy(self._job)
        self._publish_job()
        thread.start()
        return first

    def start_probe(self, port: str) -> dict:
        """Começa a identificar a placa da porta (o que ela fala e, se preciso, o chip). Devolve a tarefa; erro na hora → `BoardError`."""
        u = self._precheck(port)
        return self._begin("identificar", u.port, {})

    def start_setup(self, port: str, *, name: str, role: str, place: str = "", flash: str = "auto", allow_erase: bool = False,
                    env: str | None = None, skip_scan: bool = False) -> dict:
        """Começa a instalar: grava o bip-node (se preciso), manda rede, função e chave pelo cabo e cadastra a placa.
        `flash`: "auto" (grava se o firmware não é o atual) | "sim" | "nao". Devolve a tarefa; erro na hora → `BoardError`."""
        name = _clean(name, 40)
        if not name:
            raise BoardError("sem_nome")
        if role not in ROLES:
            raise BoardError("funcao")
        if not self.vault.info()["ssid"]:
            raise BoardError("sem_wifi")
        u = self._precheck(port)
        opts = {"name": name, "role": role, "place": _clean(place, 32).lower(), "flash": flash if flash in ("auto", "sim", "nao") else "auto",
                "allow_erase": allow_erase is True, "env": env if isinstance(env, str) and env else None, "skip_scan": skip_scan is True}
        return self._begin("instalar", u.port, opts)

    def cancel(self) -> dict:
        """Pede para a tarefa parar (o esptool é morto, a espera pela placa acaba). Devolve a tarefa."""
        with self._lock:
            if not self._running():
                raise BoardError("sem_tarefa")
            self._cancel.set()
        self._log("aviso", "cancelando…")
        return self.job()  # type: ignore[return-value]

    # ------------------------------------------------------------ a tarefa: a thread
    def _run(self, kind: str, port: str, opts: dict, cancel: threading.Event) -> None:
        ns = NodeSerial(port, opener=self._opener)
        ctx: dict = {"kind": ""}  # o que a placa é (para soltar a porta do que não é meu)
        status, result, warning, code, message, fix = "ok", None, "", "", "", ""

        def fail(code: str, message: str | None = None, fix: str | None = None) -> tuple[str, str, str, str]:
            base = ERRORS.get(code, ERRORS["erro"])
            return "erro", code, message or base["message"], base["fix"] if fix is None else fix

        self._say(f"📟 {'identificando a placa' if kind == 'identificar' else 'configurando «' + opts['name'] + '»'} em {port}…")
        try:
            result, warning = (self._probe if kind == "identificar" else self._setup)(port, ns, opts, cancel, ctx)
        except BoardError as exc:
            (status, code, message, fix), result = fail(exc.code, exc.message, exc.fix), exc.result
        except FlashError as exc:
            for line in exc.lines[-8:]:
                self._log("erro", line)
            custom = exc.message != FLASH_MESSAGES.get(exc.code)  # o texto diz mais que o do catálogo (qual chip, quanto de memória)
            status, code, message, fix = fail(exc.code if exc.code in ERRORS else "gravacao_falhou", exc.message if custom else None)
        except NodeSerialError as exc:
            status, code, message, fix = fail(exc.code if exc.code in ERRORS else "porta_sumiu", exc.message if exc.code == "porta_sumiu" else None)
        except PortBusy:
            status, code, message, fix = fail("rosto_olhando")
        except Exception as exc:  # noqa: BLE001 - só o tipo: o texto de uma exceção qualquer não vai para a tela
            status, code, message, fix = fail("erro", f"{ERRORS['erro']['message']} ({type(exc).__name__})")
        # cancelada no meio: a serial e o esptool param com o erro que tiverem à mão, mas o motivo é o cancelamento
        if code == "cancelada" or (status == "erro" and cancel.is_set() and code in ("porta_sumiu", "porta_ocupada", "placa_muda", "gravacao_falhou")):
            status, code, message, fix = "cancelada", *fail("cancelada")[1:]
        ns.close()
        if ctx["kind"] in REFUSED:
            self.guard.release(port)  # rosto, toque ou servos: a porta volta para o dono dela
        if status == "ok":
            self._log("ok", "pronto" + (f" — {warning}" if warning else ""))
        else:
            self._log("erro" if status == "erro" else "aviso", message)
        with self._lock:
            job = self._job
            if job is not None:
                job.update(status=status, result=result, warning=warning, error=message, error_code=code, fix=fix)
                if status == "ok":
                    job["phase"], job["progress"] = "pronto", 100
        if status != "ok":
            self._say(f"📟 placa em {port}: {message}")
        elif kind == "instalar":
            self._say(f"📟 «{opts['name']}» configurada" + (f" ({result['ip']})" if result and result.get("ip") else ""))
        else:
            self._say("📟 " + str((result or {}).get("label") or "placa identificada"))
        self._publish_job(keep=True)
        self._watch_claims()

    def _identify(self, port: str, ns: NodeSerial, cancel: threading.Event) -> tuple[str, dict | None]:
        """Reserva a porta e ouve o que a placa fala. É refeito em toda tarefa: não se confia no passo anterior."""
        self._phase("porta", "reservando a porta (o rosto e o toque param de olhar para ela)")
        try:
            self.guard.claim(port, wait_s=self.CLAIM_S)
        except PortBusy:
            raise BoardError("rosto_olhando") from None
        owner = self.guard.owner_of(port)
        if owner:  # um link conectou nela enquanto eu reservava
            self.guard.release(port)
            raise BoardError("porta_dono", OWNER_TEXT[owner])
        self._check(cancel)
        self._phase("identificar", "ouvindo o que a placa fala…")
        kind, hello = ns.identify(self.IDENTIFY_S, cancel=cancel)
        self._check(cancel)
        return kind, hello

    def _envs(self) -> dict[str, str]:
        return {e["key"]: e["label"] for e in self._tools()["envs"]}

    def _describe(self, kind: str, hello: dict | None) -> dict:
        """O resultado de `identificar`, com o que já se sabe só de ouvir a placa."""
        hello = hello or {}
        fw = _clean(hello.get("fw"), 32)
        res: dict = {"kind": kind, "label": "", "fw": fw, "id": "", "chip": "", "env": None, "flash_mb": 0, "mac": "", "known": None,
                     "flash_needed": kind not in REFUSED, "needs_confirm": kind in ("muda", "outra"), "needs_env": False, "refused": REFUSED.get(kind, ""),
                     "redes": None, "sees_wifi": None}
        if kind == "node":
            bid = str(hello.get("id") or "")
            chip = _clean(hello.get("chip"), 16)
            fw_now = self._tools()["firmware"]
            res.update(id=bid if ID_RE.match(bid) else "", mac=_mac(bid), chip=chip, env=chip if chip in self._envs() else None,
                       known=self.board(bid), flash_needed=bool(fw_now) and fw != fw_now)
        return res

    def _label(self, res: dict) -> str:
        kind = res["kind"]
        if kind in REFUSED:
            return {"rosto": "rosto do Bip", "toque": "placa de toque do Bip", "servos": "placa dos servos do Bip"}[kind]
        if kind == "node":
            known = res["known"]
            return f"placa do Bip ({res['fw']})" + (f" — «{known['name']}»" if known and known.get("name") else "")
        if kind == "gas-antigo":
            return f"sensor de gás antigo ({res['fw'] or 'bip-gas'}): vou atualizar"
        chip = self._envs().get(res["env"] or "", "") or res["chip"].upper()
        parts = [chip or "placa", f"{res['flash_mb']} MB" if res["flash_mb"] else "", "sem firmware do Bip" if kind == "muda" else "com outro programa"]
        return " · ".join(p for p in parts if p)

    def _probe(self, port: str, ns: NodeSerial, opts: dict, cancel: threading.Event, ctx: dict) -> tuple[dict, str]:
        kind, hello = self._identify(port, ns, cancel)
        ctx["kind"] = kind
        res = self._describe(kind, hello)
        warning = ""
        if kind in REFUSED:
            self._log("aviso", REFUSED[kind])
        elif kind == "node":
            self._phase("redes", "perguntando à placa que redes Wi‑Fi ela enxerga…")
            redes = ns.scan_networks(self.SCAN_S, cancel=cancel)
            self._check(cancel)
            ssid = self.vault.info()["ssid"]
            res.update(redes=redes, sees_wifi=(ssid in {n["ssid"] for n in redes}) if redes is not None and ssid else None)
        else:
            ns.close()  # o esptool precisa da porta
            self._phase("chip", "lendo o chip da placa…")
            self._wait_tools(cancel)
            try:
                info = self.flasher.detect(port, on_line=self._tool_line, cancel=cancel)
            except FlashError as exc:
                if exc.code != "sem_esptool":
                    raise
                res["needs_env"] = True
            else:
                res.update(chip=info.env or info.chip.lower(), env=info.env, flash_mb=info.flash_mb, mac=info.mac, needs_env=info.env is None)
            self._check(cancel)
        if res["flash_needed"]:
            tools = self._tools()
            miss = "sem_esptool" if not tools["esptool"] else "sem_firmware" if not tools["firmware_ready"] else ""
            if miss:
                warning = f"{ERRORS[miss]['message']} — {ERRORS[miss]['fix']}"
        res["label"] = self._label(res)
        self._log("info", res["label"])
        return res, warning

    def _send_config(self, ns: NodeSerial, role: str, key: str, cancel: threading.Event) -> dict:
        """A única leitura da senha: sai do cofre direto para a serial e não fica em lugar nenhum daqui."""
        secret = self.vault.secret()
        if secret is None:
            raise BoardError("sem_wifi")
        try:
            return ns.configure(ssid=secret[0], password=secret[1], role=role, key=key, port=self.link.port, on_event=self._wifi_event,
                                cancel=cancel, timeout_s=self.WIFI_S)
        finally:
            del secret

    def _wifi_event(self, ev: dict) -> None:
        """O que a placa conta enquanto configura (só os campos de estado, já filtrados pela serial)."""
        if ev.get("cmd") == "config" and ev.get("ok") is True:
            self._phase("wifi", "a placa guardou a configuração e reiniciou; entrando no Wi‑Fi…")

    def _wait_beat(self, bid: str, cancel: threading.Event) -> bool:
        t0 = time.time()
        while time.time() - t0 < self.BEAT_S and not cancel.is_set() and not self._stop.is_set():
            live = self.link.live(bid)
            if live is not None and live["online"]:
                return True
            time.sleep(0.05)
        return False

    def _setup(self, port: str, ns: NodeSerial, o: dict, cancel: threading.Event, ctx: dict) -> tuple[dict, str]:
        kind, hello = self._identify(port, ns, cancel)
        ctx["kind"] = kind
        if kind in REFUSED:
            raise BoardError("recusada", REFUSED[kind])
        warning = ""
        fw_now = self._tools()["firmware"]
        if kind == "node":
            fw = _clean((hello or {}).get("fw"), 32)
            want = o["flash"] == "sim" or (o["flash"] == "auto" and bool(fw_now) and fw != fw_now)
            if not want:
                self._log("info", f"a placa já tem o firmware do Bip ({fw}): não preciso gravar")
            else:
                self._wait_tools(cancel)
                tools = self._tools()
                if o["flash"] == "auto" and not (tools["esptool"] and tools["firmware_ready"]):
                    want = False  # dá para configurar a placa que já fala bip-node mesmo sem ter como regravar
                    self._log("aviso", f"o firmware da placa ({fw}) não é o atual ({fw_now}), mas não tenho como gravar agora: sigo com o que ela tem")
        else:
            if o["flash"] == "nao":
                raise BoardError("placa_muda", "esta placa ainda não tem o firmware do Bip: é preciso gravar", fix="tente de novo deixando o Bip gravar a placa")
            if kind in ("muda", "outra") and not o["allow_erase"]:
                raise BoardError("sem_confirmacao")
            want = True
            self._wait_tools(cancel)
        env = None
        if want:
            if self.flasher.tools.esptool is None:
                raise BoardError("sem_esptool")
            manifest = self.flasher.manifest()  # FlashError("sem_firmware") se não há
            ns.close()  # o esptool precisa da porta
            self._phase("chip", "lendo o chip da placa…")
            info = self.flasher.detect(port, on_line=self._tool_line, cancel=cancel)
            self._check(cancel)
            env = info.env or (o["env"] if o["env"] in manifest.envs else None)
            if not env:
                raise BoardError("chip_desconhecido")
            self._phase("gravar", f"gravando o {manifest.fw} ({manifest.envs[env].label})…")
            self.flasher.flash(port, env, on_line=self._tool_line, cancel=cancel, on_progress=self._progress)
            self._check(cancel)
            self._phase("acordar", "esperando a placa ligar…")
            hello = ns.wait_hello(self.HELLO_S, fw=manifest.fw, cancel=cancel)
            self._check(cancel)
            if hello is None:
                raise BoardError("placa_muda")
            same = compare_mac(info.mac, str(hello.get("id") or "")) if info.mac else "igual"
            if same == "diferente":
                raise BoardError("placa_trocada")
            if same == "invertido":
                warning = "o id da placa veio com os bytes do MAC ao contrário do que o esptool leu (segui assim mesmo)"
                self._log("aviso", warning)
        hello = hello or {}
        bid = str(hello.get("id") or "")
        if not ID_RE.match(bid):
            raise BoardError("placa_muda", "a placa respondeu sem um id válido", fix="tente de novo mandando gravar a placa (gravar: sim)")
        self._phase("autoteste", "conferindo a assinatura da placa…")
        sig = ns.autotest(self.AUTOTEST_S, cancel=cancel)
        self._check(cancel)
        if sig != AUTOTESTE_SIG:
            raise BoardError("autoteste")
        self._phase("redes", "perguntando à placa que redes Wi‑Fi ela enxerga…")
        ssid = self.vault.info()["ssid"]
        if not ssid:
            raise BoardError("sem_wifi")
        redes = ns.scan_networks(self.SCAN_S, cancel=cancel)
        self._check(cancel)
        if redes is None:
            self._log("aviso", "a placa não soube listar as redes: sigo sem conferir")
        elif ssid not in {n["ssid"] for n in redes}:
            if not o["skip_scan"]:
                raise BoardError("rede_invisivel", f"a placa não enxerga a rede «{ssid}»", result={"redes": redes})
            self._log("aviso", f"a placa não enxerga a rede «{ssid}»: tentando mesmo assim")
        self._phase("configurar", "mandando a rede, a função e uma chave nova pelo cabo…")
        key = secrets.token_hex(16)
        got = self._send_config(ns, o["role"], key, cancel)
        ns.close()
        if not got.get("ok"):
            reason = got.get("reason")
            if reason == "cancelada":
                raise BoardError("cancelada")
            if reason == "config":
                raise BoardError("config_recusada", fix=_CONFIG_FIX.get(str(got.get("erro") or ""), ERRORS["config_recusada"]["fix"]))
            if reason == "rede":
                raise BoardError("rede", f"a placa não achou a rede «{ssid}»")
            raise BoardError("senha" if reason == "senha" else "tempo")
        ip = str(got.get("ip") or "")
        self._log("ok", f"a placa entrou no Wi‑Fi ({ip})" if ip else "a placa entrou no Wi‑Fi")
        # só agora ela entra no cadastro, com a chave nova; o estado antigo (chave velha, sem cadastro) sai da frente
        self.link.drop(bid)
        try:
            board = self.registry.upsert(bid, key=key, role=o["role"], chip=_clean(hello.get("chip"), 16) or env or "", fw=_clean(hello.get("fw"), 32),
                                         name=o["name"], place=o["place"])
        except OSError:
            raise BoardError("erro", "não consegui gravar o cadastro das placas no disco", fix="confira o espaço e a permissão da pasta de dados do Bip") from None
        self._emit("mudou", bid)
        self._phase("rede", "esperando o primeiro sinal da placa pela rede…")
        if not self._wait_beat(bid, cancel):
            st = self.link.status()
            late = (f"o Bip não está conseguindo ouvir a porta UDP {st['port']}" if not st["listening"] else
                    "o Bip ainda não ouviu o sinal dela — confira se o notebook está na mesma rede (não na de convidados)")
            warning = "; ".join(w for w in (warning, f"a placa entrou no Wi‑Fi{' (' + ip + ')' if ip else ''}, mas {late}") if w)
        return {"board": self._view(board), "ip": ip}, warning

    # ------------------------------------------------------------ /placas
    def command(self, arg: str = "") -> str:
        """`/placas`: quantas placas, quem está online, o que há na USB e a tarefa em andamento."""
        d = self.snapshot()
        boards = d["boards"]
        net = f"ouvindo a porta UDP {d['port']}" if d["listening"] else f"sem conseguir ouvir a rede ({d['last_error'] or 'abrindo a porta'})"
        lines = [f"placas: {len(boards)} no cadastro, {sum(1 for b in boards if b['online'])} online · {net}"]
        for b in boards:
            where = f", {b['place']}" if b["place"] else ""
            if b["online"]:
                state = f"online · {b['ip']}" + (f" · sinal {b['rssi']}" if b["rssi"] is not None else "")
                reading = b["data"].get("estado")
                state += f" · {reading}" if reading else ""
            else:
                state = "sem sinal" + (f" há {b['age_s']:.0f}s" if b["age_s"] is not None else " (nunca apareceu)")
            lines.append(f"  «{b['name'] or b['id']}» ({b['role_label']}{where}): {state}" + ("" if b["fw_current"] else " · firmware antigo"))
        if d["unknown"]:
            lines.append("  na rede, sem cadastro: " + ", ".join(f"{u['id']} em {u['ip']} ({u['why']})" for u in d["unknown"]))
        if d["legacy"]:
            lines.append("  sensores antigos (bip-gas): " + ", ".join(f"{s['local']} em {s['ip']}" for s in d["legacy"]))
        usb = []
        for u in d["usb"]:
            what = "USB nativa, não gravo" if u["native"] else u["owner"] or ("reservada para as placas" if u["claimed"] else u["busy"] or "livre")
            usb.append(f"{u['port']} ({u['label']}): {what}")
        lines.append("USB: " + ("; ".join(usb) if usb else "nenhuma placa plugada") + ("" if self.usb_owner else " · outro Bip cuida da USB"))
        wifi = d["wifi"]
        saved = f"{wifi['ssid']} ({'com senha guardada' if wifi['has_password'] else 'rede aberta'})" if wifi["ssid"] else "não definido"
        lines.append(f"Wi‑Fi das placas: {saved}")
        tools = d["tools"]
        if not tools["esptool"]:
            flash = "sem esptool"
        elif not tools["firmware_ready"]:
            flash = "sem firmware pronto (./scripts/placas-firmware)"
        else:
            flash = tools["firmware"] + (" (mais antigo que o código: ./scripts/placas-firmware)" if tools["firmware_stale"] else "")
        lines.append(f"gravação: {flash}")
        job = d["job"]
        if job is not None:
            how = f"{job['phase']} {job['progress']}%" if job["status"] == "rodando" else job["status"] + (f" — {job['error']}" if job["error"] else "")
            lines.append(f"tarefa: {job['kind']} em {job['port']} · {how}")
        return "\n".join(lines) + "\nconfigurar placa nova: painel → Placas (ligue a placa na USB do notebook)"

    # ------------------------------------------------------------ fim
    def close(self) -> None:
        """Para a tarefa e a escuta, solta as portas e a trava, e grava o cadastro."""
        self._stop.set()
        self._cancel.set()
        for t in (self._thread, self._watcher):  # a procura do esptool (`_finder`) é daemon e acaba sozinha
            if t is not None and t.is_alive() and t is not threading.current_thread():
                t.join(timeout=5.0)
        for fn in self.on_close:
            try:
                fn()
            except Exception:  # noqa: BLE001 - fechar o resto mesmo assim
                pass
        self.link.close()
        self.registry.flush()
        for port in list(self.guard.claimed):
            self.guard.release(port)
        self._drop_lock()
