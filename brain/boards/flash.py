"""Gravar o firmware bip-node numa placa: binários prontos (`firmware/bip_node/pronto/`) + esptool direto.

Não compila nada e não usa o PlatformIO: quem gera os binários e o `manifest.json` é o `scripts/placas-firmware`.
Aqui: achar um esptool que sirva (versão 4 ou mais nova), descobrir o chip (`flash-id`, com plano B por `read-mac`),
conferir o SHA‑256 de cada parte contra o manifesto e gravar. O esptool roda como lista de argumentos (sem shell), com
ambiente mínimo (nenhuma chave do Bip vai junto), em grupo de processo próprio, e morre no cancelamento ou no tempo.
A porta só é aceita se estiver na lista da USB, e USB nativa da Espressif (o rosto) nunca é gravada.
"""

from __future__ import annotations

import codecs
import hashlib
import importlib.util
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from .usb import UsbPort, list_usb

if TYPE_CHECKING:
    from brain.config import Settings

PROJECT = Path(__file__).resolve().parents[2] / "firmware" / "bip_node"
PRONTO = PROJECT / "pronto"
MIN_VERSION = (4, 0, 0)
ENV_KEYS = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR")  # o que o esptool recebe do ambiente do Bip, e só
DETECT_BAUD = 115200
RETRY_BAUD = 115200
RC_TIMEOUT, RC_CANCEL, RC_MISSING = 124, 130, 127  # códigos de saída que o `run_process` inventa
DEFAULT_ENVS = {"esp32s3": {"label": "ESP32‑S3", "chips": ["ESP32-S3"], "flash_min_mb": 4},
                "esp8266": {"label": "ESP8266 (NodeMCU / D1 mini)", "chips": ["ESP8266"], "flash_min_mb": 4}}
OFF = ("off", "nao", "não", "0", "false")

MESSAGES = {
    "sem_esptool": "falta o esptool para gravar placas — instale o PlatformIO ou rode: pip install esptool",
    "sem_firmware": "o firmware pronto das placas não está completo — rode ./scripts/placas-firmware",
    "chip_desconhecido": "não consegui descobrir o chip desta placa — escolha o tipo dela na tela",
    "chip_sem_suporte": "ainda não há firmware do Bip para este chip — servem ESP32‑S3 e ESP8266",
    "flash_pequena": "a memória desta placa é pequena demais para o firmware do Bip",
    "nao_entrou_gravacao": "a placa não entrou em modo de gravação — segure o botão BOOT (no NodeMCU é o FLASH), aperte RESET, solte o BOOT e tente de novo; no D1 mini, que só tem RESET, confira o cabo e a porta",
    "gravacao_falhou": "a gravação falhou — ligue a placa direto no notebook (sem hub), com cabo de dados, e tente de novo",
    "porta_sumiu": "essa porta não está na USB — confira o cabo e tente de novo",
    "porta_ocupada": "a porta está ocupada por outro programa — feche o monitor serial e tente de novo",
    "usb_nativa": "esta é a USB nativa da placa (como a do rosto) e eu não gravo por ela — use a porta marcada UART/COM",
    "cancelada": "cancelado",
}

Runner = Callable[..., int]  # runner(argv, *, env, cwd, on_line, cancel, timeout_s) -> código de saída


class FlashError(Exception):
    """Erro de gravação com código do catálogo das placas. `lines` são as últimas linhas do esptool (nunca têm segredo)."""

    def __init__(self, code: str, message: str | None = None, *, lines: list[str] | None = None) -> None:
        self.code = code
        self.message = message or MESSAGES.get(code, code)
        self.lines = list(lines or [])[-15:]
        super().__init__(self.message)


# ---------------------------------------------------------------- manifesto
@dataclass(frozen=True)
class Part:
    offset: str  # "0x10000"
    file: str  # relativo a `pronto/`
    sha256: str


@dataclass
class EnvSpec:
    key: str  # "esp32s3" | "esp8266": também é o `--chip` do esptool
    label: str
    chips: list[str]
    flash_min_mb: int
    baud: int
    args: list[str]
    parts: list[Part]


@dataclass
class Manifest:
    fw: str
    source_sha256: str
    made_at: str
    envs: dict[str, EnvSpec]
    root: Path

    def env_for(self, chip: str) -> str | None:
        return next((k for k, e in self.envs.items() if chip in e.chips), None)

    def public_envs(self) -> list[dict]:
        return [{"key": k, "label": e.label} for k, e in self.envs.items()]


_OFFSET_RE = re.compile(r"^0x[0-9a-fA-F]{1,8}$")
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")


def load_manifest(root: Path | None = None) -> Manifest:
    """Lê `pronto/manifest.json`. Faltando ou torto → `FlashError("sem_firmware")`."""
    root = Path(root) if root is not None else PRONTO
    try:
        raw = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        envs: dict[str, EnvSpec] = {}
        for key, e in raw["envs"].items():
            parts = [Part(str(p["offset"]), str(p["arquivo"]), str(p["sha256"]).lower()) for p in e["partes"]]
            for p in parts:
                rel = Path(p.file)
                if not _OFFSET_RE.match(p.offset) or not _SHA_RE.match(p.sha256) or rel.is_absolute() or ".." in rel.parts or p.file.startswith("-"):
                    raise ValueError("parte inválida")
            if not parts or not re.fullmatch(r"[a-z0-9]+", str(key)):
                raise ValueError("env inválido")
            envs[str(key)] = EnvSpec(str(key), str(e.get("label") or key), [str(c) for c in e.get("chips", [])], int(e.get("flash_min_mb", 4)),
                                     int(e.get("baud", 460800)), [str(a) for a in e.get("args", [])], parts)
        fw = str(raw["fw"])
        if not fw or not envs:
            raise ValueError("manifesto vazio")
        return Manifest(fw, str(raw.get("fonte_sha256", "")), str(raw.get("feito_em", "")), envs, root)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise FlashError("sem_firmware") from None


def source_hash(project: Path | None = None) -> str | None:
    """O `fonte_sha256` do manifesto, recalculado: para `platformio.ini` e cada arquivo de `src/**`, em ordem alfabética do
    caminho relativo (com `/`): caminho em UTF‑8, um byte zero, o conteúdo, um byte zero. None se o projeto não está aqui."""
    project = Path(project) if project is not None else PROJECT
    try:
        files = [project / "platformio.ini"] + [p for p in (project / "src").rglob("*")
                                                if p.is_file() and not any(n.startswith(".") for n in p.relative_to(project).parts)]  # sem .DS_Store e afins
        h = hashlib.sha256()
        for rel, path in sorted((p.relative_to(project).as_posix(), p) for p in files):
            h.update(rel.encode("utf-8") + b"\0" + path.read_bytes() + b"\0")
        return h.hexdigest()
    except OSError:
        return None


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 16), b""):
            h.update(block)
    return h.hexdigest()


# ---------------------------------------------------------------- o esptool
@dataclass
class Esptool:
    argv: list[str]  # como chamar: ["/caminho/esptool"] ou [python, "-m", "esptool"]
    version: tuple[int, ...]
    where: str = ""

    @property
    def hyphen(self) -> bool:
        """Do 5 em diante os comandos e as opções são com hífen (`write-flash`); antes, com sublinhado (`write_flash`)."""
        return self.version >= (5,)

    def word(self, text: str) -> str:
        if self.hyphen or not text or text[0].isdigit():
            return text
        return ("--" + text[2:].replace("-", "_")) if text.startswith("--") else (text if text.startswith("-") else text.replace("-", "_"))

    def cmd(self, *words: str) -> list[str]:
        return [*self.argv, *words]


@dataclass
class Tools:
    esptool: Esptool | None
    pronto: Path = PRONTO
    project: Path = PROJECT
    fw: str = ""  # a versão do firmware pronto ("bip-node/1.0"), "" se não há
    note: str = ""  # por que não há esptool, quando não há


_VERSION_RE = re.compile(r"v?(\d+)\.(\d+)(?:\.(\d+))?")
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def parse_version(output: str) -> tuple[int, ...] | None:
    m = _VERSION_RE.search(output or "")
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)) if m else None


def minimal_env() -> dict[str, str]:
    env = {k: os.environ[k] for k in ENV_KEYS if os.environ.get(k)}
    env["PYTHONUNBUFFERED"] = "1"  # o progresso sai linha a linha quando o esptool é o módulo Python
    return env


def esptool_candidates(settings: "Settings | None" = None) -> list[tuple[list[str], str]]:
    """Onde procurar o esptool, na ordem: o configurado, o que o PlatformIO traz, o módulo Python, o PATH."""
    cfg = str(getattr(settings, "boards_esptool", "auto") or "auto").strip()
    if cfg.lower() in OFF:
        return []
    out: list[tuple[list[str], str]] = []
    if cfg.lower() != "auto":
        out.append(([os.path.expanduser(cfg)], "ROBO_BOARDS_ESPTOOL"))
    core = Path(os.environ.get("PLATFORMIO_CORE_DIR") or Path.home() / ".platformio")
    pio_tool = core / "packages" / "tool-esptool" / "esptool"
    if pio_tool.is_file():
        out.append(([str(pio_tool)], "PlatformIO"))
    try:
        if importlib.util.find_spec("esptool") is not None:
            out.append(([sys.executable, "-m", "esptool"], "módulo Python"))
    except (ImportError, ValueError):
        pass
    for name in ("esptool", "esptool.py"):
        path = shutil.which(name)
        if path:
            out.append(([path], "PATH"))
    return out


def find_esptool(settings: "Settings | None" = None, *, runner: Runner | None = None,
                 candidates: list[tuple[list[str], str]] | None = None) -> Esptool | None:
    """O primeiro esptool que responde ao `version` com 4 ou mais. None se não há (ou `ROBO_BOARDS_ESPTOOL=off`)."""
    return _find_esptool(settings, runner, candidates)[0]


def _find_esptool(settings: "Settings | None", runner: Runner | None, candidates: list[tuple[list[str], str]] | None) -> tuple[Esptool | None, str]:
    run = runner or run_process
    if str(getattr(settings, "boards_esptool", "auto") or "auto").strip().lower() in OFF:
        return None, "desligado (ROBO_BOARDS_ESPTOOL=off)"
    note = "não achei o esptool"
    for argv, where in (candidates if candidates is not None else esptool_candidates(settings)):
        lines: list[str] = []
        try:
            rc = run([*argv, "version"], env=minimal_env(), cwd=None, on_line=lines.append, cancel=None, timeout_s=15.0)
        except Exception:  # noqa: BLE001 - candidato que nem roda: tenta o próximo
            continue
        version = parse_version("\n".join(lines)) if rc == 0 else None
        if version is None:
            continue
        if version < MIN_VERSION:
            note = f"o esptool {'.'.join(map(str, version))} é antigo demais (preciso do 4 ou mais novo)"
            continue
        return Esptool(list(argv), version, where), ""
    return None, note


def find_tools(settings: "Settings | None" = None, *, runner: Runner | None = None, pronto: Path | None = None, project: Path | None = None) -> Tools:
    """O que há para gravar: o esptool (ou o motivo de não haver) e a versão do firmware pronto."""
    tool, note = _find_esptool(settings, runner, None)
    tools = Tools(tool, Path(pronto) if pronto is not None else PRONTO, Path(project) if project is not None else PROJECT, "", note)
    try:
        tools.fw = load_manifest(tools.pronto).fw
    except FlashError:
        pass
    return tools


# ---------------------------------------------------------------- ler a saída do esptool
@dataclass
class ChipInfo:
    chip: str  # "ESP32-S3", "ESP8266"…; "" quando não deu para saber
    env: str | None  # "esp32s3" | "esp8266"; None = o dono escolhe (ou não há firmware para o chip)
    mac: str  # "5c:e5:22:75:07:14", "" se não saiu
    flash_mb: int  # 0 = não saiu

    @property
    def id(self) -> str:
        """O MAC como o `id` da placa: 12 hex minúsculos."""
        return self.mac.replace(":", "").lower()


# o mais específico primeiro: "ESP32" sozinho casaria com todos
_CHIPS = ("ESP32-S3", "ESP32-S2", "ESP32-C61", "ESP32-C6", "ESP32-C5", "ESP32-C3", "ESP32-C2", "ESP32-H21", "ESP32-H2", "ESP32-H4", "ESP32-P4",
          "ESP8266", "ESP8285", "ESP32")
_CHIP_RE = re.compile("|".join(re.escape(c) for c in _CHIPS), re.IGNORECASE)
_CHIP_LINE_RE = re.compile(r"chip type|chip is|detecting chip|connected to", re.IGNORECASE)
_NOT_CHIP_RE = re.compile(r"fatal|failed|error|wrong|--chip|\bnot\b", re.IGNORECASE)
_MAC_RE = re.compile(r"\b([0-9a-f]{2}(?::[0-9a-f]{2}){5})\b", re.IGNORECASE)
_FLASH_RE = re.compile(r"detected flash size:?\s*(\d+)\s*([KM])B", re.IGNORECASE)
_FLASH_ALT_RE = re.compile(r"flash(?: size)?:?\s+(\d+)\s*([KM])B", re.IGNORECASE)
_PERCENT_RE = re.compile(r"(\d{1,3})(?:\.\d+)?\s*%")


def _parse_mac(output: str) -> str:
    for line in output.splitlines():
        if "mac" in line.lower():
            m = _MAC_RE.search(line)
            if m:
                return m.group(1).lower()
    return ""


def _parse_flash_mb(output: str) -> int:
    m = _FLASH_RE.search(output) or _FLASH_ALT_RE.search(output)
    if not m:
        return 0
    n = int(m.group(1))
    return n if m.group(2).upper() == "M" else max(1, n // 1024)


def _parse_chip_name(output: str) -> str:
    lines = [ln for ln in output.splitlines() if not _NOT_CHIP_RE.search(ln)]
    for pool in ([ln for ln in lines if _CHIP_LINE_RE.search(ln)], lines):
        for line in pool:
            m = _CHIP_RE.search(line)
            if m:
                return m.group(0).upper()
    return ""


def parse_chip(output: str) -> ChipInfo | None:
    """Chip, MAC e tamanho da flash na saída do `flash-id` (formatos do esptool 5, 4 e 3). None se o chip não saiu."""
    chip = _parse_chip_name(output or "")
    if not chip:
        return None
    env = next((k for k, e in DEFAULT_ENVS.items() if chip in e["chips"]), None)
    return ChipInfo(chip, env, _parse_mac(output), _parse_flash_mb(output))


def parse_progress(line: str) -> int | None:
    """O último "NN %" da linha (0–100), ou None."""
    found = _PERCENT_RE.findall(line or "")
    if not found:
        return None
    n = int(found[-1])
    return n if 0 <= n <= 100 else None


def compare_mac(mac: str, board_id: str) -> str:
    """O MAC que o esptool leu contra o `id` do hello: "igual" | "invertido" (mesmos bytes ao contrário) | "diferente"."""
    a, b = re.sub(r"[^0-9a-f]", "", (mac or "").lower()), re.sub(r"[^0-9a-f]", "", (board_id or "").lower())
    if len(a) != 12 or len(b) != 12:
        return "diferente"
    if a == b:
        return "igual"
    return "invertido" if "".join(reversed([a[i:i + 2] for i in range(0, 12, 2)])) == b else "diferente"


def _fault(output: str) -> str:
    """O código de erro que a saída do esptool conta, ou ""."""
    low = output.lower()
    if "failed to connect" in low or "wrong boot mode" in low:  # silêncio depois de trocar de velocidade não é isto: aí vale tentar a 115200
        return "nao_entrou_gravacao"
    if "could not open" in low or "port is busy" in low or "resource busy" in low or "doesn't exist" in low:
        return "porta_ocupada"
    return ""


# ---------------------------------------------------------------- rodar o esptool
def _kill(proc: subprocess.Popen) -> None:
    """Mata o grupo de processo inteiro (o esptool e o que ele tiver aberto): primeiro pede, depois manda."""
    for sig, wait_s in ((signal.SIGTERM, 2.0), (signal.SIGKILL, 2.0)):
        try:
            if hasattr(os, "killpg"):
                os.killpg(proc.pid, sig)
            else:  # sem grupos de processo (Windows)
                proc.kill()
        except (ProcessLookupError, PermissionError, OSError):
            pass
        try:
            proc.wait(timeout=wait_s)
            return
        except subprocess.TimeoutExpired:
            continue


def run_process(argv: list[str], *, env: dict[str, str], cwd: str | None = None, on_line: Callable[[str], None] | None = None,
                cancel: threading.Event | None = None, timeout_s: float = 60.0) -> int:
    """Roda um comando (lista, sem shell) em grupo de processo próprio, entregando a saída linha a linha (o esptool
    atualiza o progresso com `\\r`: conta como fim de linha). Devolve o código de saída; `RC_CANCEL` se foi cancelado,
    `RC_TIMEOUT` se passou do tempo (nos dois casos o grupo inteiro é morto), `RC_MISSING` se nem deu para rodar."""
    try:
        proc = subprocess.Popen(list(argv), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,  # noqa: S603
                                env=dict(env), cwd=cwd, start_new_session=True)
    except OSError:
        return RC_MISSING

    def emit(text: str) -> None:
        text = _ANSI_RE.sub("", text).strip()
        if text and on_line is not None:
            try:
                on_line(text)
            except Exception:  # noqa: BLE001 - quem acompanha falhou: o comando segue
                pass

    def pump() -> None:
        decoder, buf = codecs.getincrementaldecoder("utf-8")("replace"), ""
        fd = proc.stdout.fileno()  # type: ignore[union-attr]
        while True:
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                break
            if not chunk:
                break
            buf += decoder.decode(chunk)
            *done, buf = re.split(r"[\r\n]", buf)
            for part in done:
                emit(part)
        emit(buf)

    reader = threading.Thread(target=pump, name="placas-esptool", daemon=True)
    reader.start()
    deadline = time.monotonic() + max(0.1, timeout_s)
    while True:
        try:
            rc = proc.wait(timeout=0.1)
            break
        except subprocess.TimeoutExpired:
            pass
        if cancel is not None and cancel.is_set():
            _kill(proc)
            rc = RC_CANCEL
            break
        if time.monotonic() >= deadline:
            _kill(proc)
            rc = RC_TIMEOUT
            break
    reader.join(timeout=2.0)
    try:
        proc.stdout.close()  # type: ignore[union-attr]
    except OSError:
        pass
    return rc


class _Progress:
    """Progresso da gravação inteira (0–100) a partir do progresso de cada parte, pesado pelo tamanho dos arquivos."""

    def __init__(self, sizes: list[int]) -> None:
        self.sizes = sizes or [1]
        self.total = max(1, sum(self.sizes))
        self.i, self.last, self.best = 0, 0, 0

    def feed(self, line: str) -> int | None:
        pct = parse_progress(line) if "writing" in line.lower() or "%" in line else None
        if line.lower().startswith("wrote ") or (pct is not None and pct < self.last - 50):
            self.i, self.last = min(self.i + 1, len(self.sizes)), 0  # essa parte acabou: a próxima começa do zero
        if pct is not None:
            self.last = pct
        done = sum(self.sizes[:self.i]) + (self.sizes[self.i] * self.last / 100 if self.i < len(self.sizes) else 0)
        overall = min(100, int(done * 100 / self.total))
        if overall > self.best:
            self.best = overall
            return overall
        return None


class Flasher:
    """Descobre o chip e grava o bip-node. `runner` e `comports` são injetáveis (testes e modo de mentira)."""

    def __init__(self, tools: Tools, *, runner: Runner | None = None, comports: Callable[[], list] | None = None) -> None:
        self.tools = tools
        self._runner = runner or run_process
        self._comports = comports
        self._status: tuple[float, dict] | None = None

    # ------------------------------------------------------------ o que há
    def manifest(self) -> Manifest:
        """O manifesto do firmware pronto, relido do disco (`FlashError("sem_firmware")` se não há)."""
        return load_manifest(self.tools.pronto)

    def status(self, *, max_age_s: float = 15.0) -> dict:
        """Para a tela: {"esptool", "firmware", "firmware_ready", "firmware_stale", "envs"} (com cache: refaz o hash das fontes)."""
        now = time.monotonic()
        if self._status is not None and now - self._status[0] < max_age_s:
            return dict(self._status[1])
        out: dict[str, Any] = {"esptool": self.tools.esptool is not None, "firmware": "", "firmware_ready": False, "firmware_stale": False,
                               "envs": [{"key": k, "label": e["label"]} for k, e in DEFAULT_ENVS.items()]}
        try:
            m = self.manifest()
            src = source_hash(self.tools.project)
            out.update(firmware=m.fw, envs=m.public_envs(), firmware_stale=bool(src and m.source_sha256 and src != m.source_sha256),
                       firmware_ready=all((m.root / p.file).is_file() for e in m.envs.values() for p in e.parts))
        except FlashError:
            pass
        self._status = (now, out)
        return dict(out)

    # ------------------------------------------------------------ travas
    def _usb(self, port: str) -> UsbPort:
        """A porta tem de estar na USB agora (é ela que vira argumento do esptool) e não pode ser USB nativa."""
        found = next((u for u in list_usb(self._comports) if u.port == port), None)
        if found is None:
            raise FlashError("porta_sumiu")
        if found.native:
            raise FlashError("usb_nativa")
        return found

    def _tool(self) -> Esptool:
        if self.tools.esptool is None:
            raise FlashError("sem_esptool")
        return self.tools.esptool

    def _run(self, argv: list[str], *, cwd: str | None, on_line: Callable[[str], None] | None, cancel: threading.Event | None,
             timeout_s: float) -> tuple[int, list[str]]:
        lines: list[str] = []

        def keep(line: str) -> None:
            lines.append(line)
            del lines[:-400]
            if on_line is not None:
                on_line(line)

        try:
            rc = self._runner(argv, env=minimal_env(), cwd=cwd, on_line=keep, cancel=cancel, timeout_s=timeout_s)
        except FlashError:
            raise
        except Exception:  # noqa: BLE001 - o esptool nem rodou
            raise FlashError("gravacao_falhou", lines=lines) from None
        if (cancel is not None and cancel.is_set()) or rc == RC_CANCEL:
            raise FlashError("cancelada")
        if rc == RC_MISSING:
            raise FlashError("sem_esptool")
        return rc, lines

    def _envs(self) -> dict[str, dict]:
        try:
            return {k: {"label": e.label, "chips": e.chips, "flash_min_mb": e.flash_min_mb} for k, e in self.manifest().envs.items()}
        except FlashError:
            return DEFAULT_ENVS

    # ------------------------------------------------------------ descobrir o chip
    def detect(self, port: str, *, on_line: Callable[[str], None] | None = None, cancel: threading.Event | None = None,
               timeout_s: float = 30.0) -> ChipInfo:
        """Lê chip, MAC e tamanho da flash (a placa reinicia). Chip que não saiu no `flash-id`: plano B com `read-mac`
        em cada chip suportado; se nem assim, devolve `env=None` (o dono escolhe). Levanta `FlashError`:
        `nao_entrou_gravacao`, `chip_sem_suporte`, `flash_pequena`, `porta_sumiu`, `usb_nativa`, `sem_esptool`, `cancelada`."""
        self._usb(port)
        tool = self._tool()
        envs = self._envs()
        rc, lines = self._run(tool.cmd("--chip", "auto", "--port", port, "--baud", str(DETECT_BAUD), tool.word("flash-id")),
                              cwd=None, on_line=on_line, cancel=cancel, timeout_s=timeout_s)
        out = "\n".join(lines)
        info = parse_chip(out)
        if info is None:
            fault = _fault(out) if rc != 0 else ""
            if fault or rc == RC_TIMEOUT:
                raise FlashError(fault or "nao_entrou_gravacao", lines=lines)
            info = ChipInfo("", None, _parse_mac(out), _parse_flash_mb(out))
            for key, spec in envs.items():  # plano B: o esptool só aceita o `--chip` certo
                rc, lines = self._run(tool.cmd("--chip", key, "--port", port, "--baud", str(DETECT_BAUD), tool.word("read-mac")),
                                      cwd=None, on_line=on_line, cancel=cancel, timeout_s=timeout_s)
                out = "\n".join(lines)
                if rc == 0:
                    info = ChipInfo((spec["chips"] or [key])[0], key, _parse_mac(out) or info.mac, info.flash_mb)
                    break
                if _fault(out) == "nao_entrou_gravacao":
                    raise FlashError("nao_entrou_gravacao", lines=lines)
            if info.env is None:
                return info
        else:
            info.env = next((k for k, e in envs.items() if info.chip in e["chips"]), None)
            if info.env is None:
                raise FlashError("chip_sem_suporte", f"ainda não há firmware do Bip para {info.chip} — servem "
                                 + " e ".join(e["label"] for e in envs.values()))
        need = int(envs[info.env]["flash_min_mb"])
        if info.flash_mb and info.flash_mb < need:
            raise FlashError("flash_pequena", f"a memória desta placa tem {info.flash_mb} MB e o firmware do Bip precisa de {need} MB")
        return info

    # ------------------------------------------------------------ gravar
    def flash(self, port: str, env: str, *, on_line: Callable[[str], None] | None = None, cancel: threading.Event | None = None,
              timeout_s: float = 240.0, on_progress: Callable[[int], None] | None = None) -> None:
        """Grava o firmware pronto do `env` na porta. Confere antes: porta na USB (e não nativa), firmware pronto com os
        SHA‑256 do manifesto, esptool. Falhou na velocidade do manifesto → uma tentativa a 115200. Levanta `FlashError`:
        `porta_sumiu`, `usb_nativa`, `sem_firmware`, `chip_desconhecido`, `chip_sem_suporte`, `sem_esptool`,
        `nao_entrou_gravacao`, `gravacao_falhou`, `cancelada`."""
        self._usb(port)
        manifest = self.manifest()
        if not env:
            raise FlashError("chip_desconhecido")
        spec = manifest.envs.get(env)
        if spec is None:
            raise FlashError("chip_sem_suporte")
        sizes: list[int] = []
        for part in spec.parts:
            path = manifest.root / part.file
            try:
                ok = path.resolve().is_relative_to(manifest.root.resolve()) and path.is_file() and _sha256(path) == part.sha256
                sizes.append(path.stat().st_size if ok else 0)
            except OSError:
                ok = False
            if not ok:
                raise FlashError("sem_firmware", f"o firmware pronto está corrompido ou incompleto ({part.file}) — rode ./scripts/placas-firmware")
        tool = self._tool()
        compress = ["-z"] if env != "esp8266" and "-z" not in spec.args else []
        tail = [*compress, *[tool.word(a) for a in spec.args], *[x for p in spec.parts for x in (p.offset, p.file)]]
        bauds = [spec.baud] + ([RETRY_BAUD] if spec.baud != RETRY_BAUD else [])
        lines: list[str] = []
        for n, baud in enumerate(bauds):
            progress = _Progress(sizes)

            def each(line: str, progress: _Progress = progress) -> None:
                if on_line is not None:
                    on_line(line)
                pct = progress.feed(line) if on_progress is not None else None
                if pct is not None:
                    on_progress(pct)

            argv = tool.cmd("--chip", env, "--port", port, "--baud", str(baud), "--before", tool.word("default-reset"),
                            "--after", tool.word("hard-reset"), tool.word("write-flash"), *tail)
            rc, lines = self._run(argv, cwd=str(manifest.root), on_line=each, cancel=cancel, timeout_s=timeout_s)
            if rc == 0:
                return
            self._usb(port)  # o cabo saiu no meio: "confira o cabo", não "porta ocupada" nem outra tentativa
            fault = _fault("\n".join(lines))
            if fault:  # não entrou em modo de gravação (ou a porta está presa): outra velocidade não muda nada
                raise FlashError(fault, lines=lines)
            if rc == RC_TIMEOUT:
                raise FlashError("gravacao_falhou", "a gravação demorou demais e foi interrompida — confira o cabo USB e tente de novo", lines=lines)
            if n + 1 < len(bauds) and on_line is not None:
                on_line(f"não gravou a {baud} — tentando de novo, mais devagar ({bauds[n + 1]})")
        raise FlashError("gravacao_falhou", lines=lines)

