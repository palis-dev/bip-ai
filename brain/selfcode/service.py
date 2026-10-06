"""SelfCodeService: a fila de intenções de código do Bip, o vigia de erros e o ciclo aprovar → aplicar → reiniciar.

    intenção  ("preciso corrigir X" / "preciso de uma feature Y")  ← dono (painel, voz, /codigo), o próprio cérebro, ou
              o vigia de erros (mesmo erro não transitório 2× em 1 h)
    análise   uma thread própria roda o pipeline (modelo de código + sandbox), uma intenção por vez, fora do cadeado do agente
    proposta  aparece no painel com o diff, os testes, os riscos e o custo — nada é aplicado sem o dono aprovar
    aprovar   backup → escrita atômica → marcador `booting` → o host reinicia o Bip (código 75 para o supervisor)
    boot      o processo novo confirma depois de alguns segundos de pé e o Bip conta o que mudou; se não subir,
              o supervisor desfaz e o Bip conta que voltou ao código anterior (e pode pedir outra versão ao modelo)
"""

from __future__ import annotations

import hashlib
import os
import queue
import re
import threading
import time
import traceback
import uuid
from collections import deque
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from .apply import ApplyError, apply_proposal, revert_proposal, stale_files
from .backup import clear_marker, marker_path, read_marker, write_marker
from .llm import CodeModel
from .pipeline import Pipeline, PipelineConfig, validate_proposal
from .repo import RepoView
from .store import OPEN_PROPOSAL, SelfCodeStore

BOOT_ID = uuid.uuid4().hex[:12]
INTERRUPTED = "interrompida (o Bip desligou durante a análise)"  # muda a cada processo: o painel percebe que o Bip reiniciou
KINDS = ("corrigir", "feature", "melhoria")
OWNER_SOURCES = ("dono", "painel", "voz", "cli")
TRANSIENT = {"ModelUnavailable", "Preempted", "TaskCancelled", "Cancelled", "TimeoutError", "ConnectionError", "ConnectionResetError",
             "ConnectionRefusedError", "BrokenPipeError", "APIConnectionError", "APITimeoutError", "RateLimitError", "InternalServerError",
             "ReadTimeout", "ConnectTimeout", "ReadError", "RemoteProtocolError", "KeyboardInterrupt", "SystemExit", "PortAudioError",
             "CancelledError", "GeneratorExit"}
_FRAME = re.compile(r'File "([^"]+)", line (\d+), in (\S+)')


def exit_for_restart(module: str, argv: list[str] | None = None) -> None:
    """Termina o processo para voltar com o código novo: com o supervisor, sai com o código 75 (ele sobe de novo e
    desfaz se não subir); sem supervisor, troca o processo por uma cópia nova (`os.execv`). O host já deve ter
    desligado câmera, janela, voz e o event loop."""
    import sys

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:  # noqa: BLE001
            pass
    if os.environ.get("ROBO_SUPERVISED") == "1":
        os._exit(75)  # noqa: SLF001 - sem esperar threads de fundo (o estado importante já foi gravado)
    args = list(sys.argv[1:] if argv is None else argv)
    os.execv(sys.executable, [sys.executable, "-m", module, *args])


class SelfCodeError(RuntimeError):
    def __init__(self, message: str, status: int = 409) -> None:
        super().__init__(message)
        self.status = status


def default_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _rel(path: str) -> str:
    p = path.replace("\\", "/")
    i = p.rfind("/brain/")
    return p[i + 1:] if i >= 0 else p.rsplit("/", 1)[-1]


def error_signature(trace: str) -> tuple[str, str, list[tuple[str, str, str]]] | None:
    """(assinatura, nome do erro, frames do projeto) — None se o erro é transitório ou não passa pelo código do Bip.
    Linhas não entram na assinatura (mudam com qualquer edição); o arquivo e a função sim."""
    last = [ln for ln in trace.strip().splitlines() if ln.strip()]
    if not last:
        return None
    head = last[-1].split(":", 1)[0].strip()
    name = head.rsplit(".", 1)[-1]
    if name in TRANSIENT:
        return None
    frames = [(_rel(f), ln, fn) for f, ln, fn in _FRAME.findall(trace) if "/brain/" in f.replace("\\", "/") and "/selfcode/" not in f]
    if not frames:
        return None
    key = name + "|" + "|".join(f"{f}:{fn}" for f, _ln, fn in frames[-3:])
    return hashlib.sha1(key.encode()).hexdigest()[:16], name, frames


# frases do dono que pedem uma mudança no código do próprio Bip (sempre explícitas: "no seu código", "no seu software"…)
_REQ = re.compile(
    r"(?i)\b(?P<verb>corrij\w*|corrig\w*|consert\w*|arrum\w*|resolv\w*|cri[ea]\w*|implement\w*|adicion\w*|coloc\w*|inclu\w*|"
    r"melhor\w*|otimiz\w*|mud\w*|alter\w*|program\w*)\b(?P<what>.{0,300}?)\b(?:n[oa]|d[oa]|ao|o|a)?\s*(?:seu|teu)\s+"
    r"(?:pr[oó]prio\s+)?(?:c[oó]digo|software|programa|sistema)\b(?P<rest>.*)$")
_REQ2 = re.compile(r"(?i)^\s*(?:no|do|ao)\s+(?:seu|teu)\s+c[oó]digo\s*[,:]\s*(?P<what>.{4,})$")
_GENERIC = re.compile(r"(?i)^(?:uma?\s+)?(?:feature|funcionalidade|recurso|coisa|mudan[cç]a|corre[cç][aã]o|melhoria|isso|algo)\b\s*")
_LEAD = re.compile(r"(?i)^(?:o|a|os|as|um|uma|no|na|que|pra|para|de|do|da|e)\s+")


def detect_request(text: str) -> dict | None:
    """'Bip, corrige no seu código o travamento da câmera' → {kind, title, description}. Só frases explícitas."""
    t = (text or "").strip()
    if len(t) < 12:
        return None
    m = _REQ.search(t)
    if m:
        verb = m.group("verb").lower()
        what = re.sub(r"\s+", " ", f"{m.group('what')} {m.group('rest')}").strip(" ,.:;!?-")
    else:
        m2 = _REQ2.match(t)
        if not m2:
            return None
        verb, what = "", m2.group("what").strip(" .!?")
    for _ in range(3):
        what = _LEAD.sub("", _GENERIC.sub("", what)).strip(" ,.:;!?-")
    if len(what) < 4:
        return None
    if verb.startswith(("corrij", "corrig", "consert", "arrum", "resolv")):
        kind = "corrigir"
    elif verb.startswith(("melhor", "otimiz", "mud", "alter")):
        kind = "melhoria"
    else:
        kind = "feature" if verb else ("corrigir" if re.search(r"(?i)\b(bug|erro|trav|quebr|falh)", what) else "feature")
    title = what[0].upper() + what[1:]
    return {"kind": kind, "title": title[:160], "description": t[:2000]}


class SelfCodeService:
    def __init__(self, settings, *, root: Path | None = None, data_dir: Path | None = None, model=None,
                 test_cmd: list[str] | None = None) -> None:
        self.s = settings
        self.enabled = bool(getattr(settings, "selfcode_enabled", True))
        self.root = Path(root or getattr(settings, "selfcode_repo_root", None) or default_root()).resolve()
        self.repo = RepoView(self.root)
        self.data_dir = Path(data_dir or Path(settings.db_path).parent / "selfcode")
        self.store = SelfCodeStore(self.data_dir / "selfcode.db")
        self.backups_dir = self.data_dir / "backups"
        self.marker = marker_path(self.data_dir)
        self.model = model or CodeModel(api_key=settings.openai_api_key, model=settings.selfcode_model, effort=settings.selfcode_effort,
                                        base_url=settings.selfcode_base_url, timeout_s=settings.selfcode_timeout_s,
                                        max_output_tokens=settings.selfcode_max_output_tokens)
        self.cfg = PipelineConfig(robot_name=settings.robot_name, effort=settings.selfcode_effort, plan_effort=settings.selfcode_plan_effort,
                                  repair_rounds=settings.selfcode_repair_rounds, max_files=settings.selfcode_max_files,
                                  context_chars=settings.selfcode_context_chars, run_tests=settings.selfcode_run_tests,
                                  test_timeout_s=settings.selfcode_test_timeout_s, price_in=settings.selfcode_price_in,
                                  price_out=settings.selfcode_price_out, max_output_tokens=settings.selfcode_max_output_tokens)
        self.test_cmd = test_cmd
        self.listeners: list[Callable[[dict], None]] = []
        self.restart_handler: Callable[[str], None] | None = None  # o host (simulador/painel/CLI) registra como reiniciar
        self.announce: Callable[[str], None] | None = None  # o host registra como o Bip fala uma frase
        self.boot_id = BOOT_ID
        self.boot: dict = {"result": None}
        self.restart_pending: str | None = None
        self._q: queue.Queue = queue.Queue()
        self._pending = 0  # trabalhos na fila + o que está rodando
        self._worker: threading.Thread | None = None
        self._lock = threading.RLock()
        self._current: dict | None = None
        self._errors: dict[str, deque] = {}
        self._stopping = threading.Event()
        self._timers: list[threading.Timer] = []

    # ------------------------------------------------------------------ eventos
    def _emit(self, event: dict) -> None:
        event.setdefault("ts", time.time())
        for cb in list(self.listeners):
            try:
                cb(event)
            except Exception:  # noqa: BLE001 - um ouvinte com problema não para o pipeline
                pass

    def _say(self, text: str) -> None:
        if self.announce is not None:
            try:
                self.announce(text)
            except Exception:  # noqa: BLE001
                pass

    def _progress(self, intent_id: int, pid: int, stage: str, message: str, level: str) -> None:
        self.store.log(message, intent_id=intent_id, proposal_id=pid, stage=stage, level=level)
        status = "validando" if stage == "sandbox" else None
        fields = {"stage": stage}
        if status:
            fields["status"] = status
        self.store.update_proposal(pid, **fields)
        with self._lock:
            if self._current and self._current.get("proposal_id") == pid:
                self._current.update(stage=stage, message=message)
        self._emit({"kind": "stage", "intent_id": intent_id, "proposal_id": pid, "stage": stage, "message": message, "level": level})

    # ------------------------------------------------------------------ fila / worker
    def start(self) -> None:
        with self._lock:
            if self._worker is not None and self._worker.is_alive():
                return
            self._stopping.clear()
            self._worker = threading.Thread(target=self._work, name="selfcode", daemon=True)
            self._worker.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stopping.set()
        with self._lock:
            cur = self._current
            if cur:
                cur["cancel"].set()
            for t in self._timers:
                t.cancel()
        worker = self._worker
        if worker is not None and worker.is_alive():
            self._q.put(None)
            worker.join(timeout)

    def close(self) -> None:
        self.stop(timeout=2.0)
        self.store.close()

    def _enqueue(self, job: tuple) -> None:
        with self._lock:
            self._pending += 1
        self._q.put(job)
        self.start()

    def _work(self) -> None:
        while not self._stopping.is_set():
            job = self._q.get()
            if job is None:
                break
            try:
                if job[0] == "analyze":
                    self._run_analyze(job[1], **job[2])
                elif job[0] == "validate":
                    self._run_validate(job[1])
            except Exception as exc:  # noqa: BLE001 - o worker nunca morre
                pid = job[1] if job[0] == "validate" else (self.current() or {}).get("proposal_id")
                iid = job[1] if job[0] == "analyze" else (self.store.get_proposal(pid) or {}).get("intent_id")
                message = f"falha interna: {type(exc).__name__}: {exc}"
                self.store.log(f"{message}\n{traceback.format_exc()[-3000:]}", intent_id=iid, proposal_id=pid, stage="erro", level="erro")
                if job[0] == "analyze":
                    if pid is not None:
                        self.store.update_proposal(pid, status="erro", stage="fim", error=message)
                    if (self.store.get_intent(iid) or {}).get("status") in ("na_fila", "analisando"):
                        self.store.update_intent(iid, status="falhou", error=message)
                elif pid is not None:
                    self.store.update_proposal(pid, status="com_falhas", stage="fim", error=message)
                self._emit({"kind": "erro", "intent_id": iid, "proposal_id": pid, "message": message})
            finally:
                with self._lock:
                    self._current = None
                    self._pending = max(0, self._pending - 1)

    def wait_idle(self, timeout: float = 30.0) -> bool:
        """Para testes e para o desligamento: espera a fila esvaziar."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self._lock:
                busy = self._pending > 0 or self._current is not None
            if not busy:
                return True
            time.sleep(0.02)
        return False

    # ------------------------------------------------------------------ intenções
    def runs_today(self) -> int:
        midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        return self.store.runs_since(midnight)

    def raise_intent(self, kind: str, title: str, description: str = "", *, source: str = "dono", evidence: dict | None = None,
                     signature: str | None = None, auto: bool | None = None, force: bool = False) -> dict:
        if not self.enabled:
            raise SelfCodeError("o pipeline de código está desligado (ROBO_SELFCODE_ENABLED=false)")
        kind = kind if kind in KINDS else ("corrigir" if kind in ("bug", "erro", "fix") else "melhoria")
        title = re.sub(r"\s+", " ", (title or "").strip())[:200]
        if len(title) < 4:
            raise SelfCodeError("descreva a intenção (título curto demais)", 400)
        description = (description or "").strip()[:6000]
        sig = signature or hashlib.sha1(f"{kind}|{title.lower()}".encode()).hexdigest()[:16]
        existing = self.store.find_recent_intent(sig, time.time() - 6 * 3600)
        if existing is not None and not force:
            return {**existing, "duplicate": True}
        intent = self.store.add_intent(kind=kind, title=title, description=description, source=source, evidence=evidence, signature=sig)
        self.store.log(f"intenção ({source}): {title}", intent_id=intent["id"], stage="intencao")
        self._emit({"kind": "intent", "intent": intent})
        if auto is None:
            auto = source in OWNER_SOURCES or bool(self.s.selfcode_auto_propose)
        if auto:
            self.analyze(intent["id"], force=source in OWNER_SOURCES)
        return self.store.get_intent(intent["id"]) or intent

    def analyze(self, intent_id: int, *, feedback: str | None = None, parent_id: int | None = None, force: bool = False) -> dict:
        intent = self.store.get_intent(intent_id)
        if intent is None:
            raise SelfCodeError("intenção não encontrada", 404)
        if intent["status"] in ("na_fila", "analisando"):
            return intent
        if not self.model.available:
            return self.store.update_intent(intent_id, status="nova", error="sem OPENAI_API_KEY: configure a chave para o Bip analisar o próprio código")  # type: ignore[return-value]
        limit = int(self.s.selfcode_max_runs_per_day)
        if not force and self.runs_today() >= limit:
            self.store.log(f"limite diário de análises atingido ({limit})", intent_id=intent_id, level="aviso")
            return self.store.update_intent(intent_id, status="nova", error=f"limite diário de {limit} análises atingido — use 'Analisar' para forçar")  # type: ignore[return-value]
        out = self.store.update_intent(intent_id, status="na_fila", error=None)
        self.store.log("aguardando geração da proposta", intent_id=intent_id, stage="fila")
        self._emit({"kind": "intent", "intent": out})
        self._enqueue(("analyze", intent_id, {"feedback": feedback, "parent_id": parent_id}))
        return out  # type: ignore[return-value]

    def _run_analyze(self, intent_id: int, *, feedback: str | None = None, parent_id: int | None = None) -> None:
        intent = self.store.get_intent(intent_id)
        if intent is None or self._stopping.is_set():
            return
        prop = self.store.add_proposal(intent_id, model=getattr(self.model, "name", "?"), parent_id=parent_id, feedback=feedback)
        pid = prop["id"]
        cancel = threading.Event()
        with self._lock:
            self._current = {"intent_id": intent_id, "proposal_id": pid, "stage": "contexto", "message": "começando", "started": time.time(),
                             "title": intent["title"], "cancel": cancel}
        self.store.update_intent(intent_id, status="analisando", proposal_id=pid, error=None)
        self.store.log("análise iniciada", intent_id=intent_id, proposal_id=pid, stage="contexto")
        self._emit({"kind": "proposal", "proposal": self._summary(self.store.get_proposal(pid))})
        previous = self.store.get_proposal(parent_id) if parent_id else None
        pipe = Pipeline(self.repo, self.model, self.cfg, emit=lambda st, msg, lv: self._progress(intent_id, pid, st, msg, lv), test_cmd=self.test_cmd)
        res = pipe.run(intent, feedback=feedback, previous=previous, cancel_event=cancel)
        fields = res.fields()
        fields["stage"] = "fim"
        p = self.store.update_proposal(pid, **fields)
        istatus = {"pronta": "proposta", "com_falhas": "proposta", "bloqueada": "proposta", "sem_mudanca": "sem_mudanca",
                   "cancelada": "nova"}.get(res.status, "falhou")
        error = res.error if istatus in ("falhou", "nova") else None
        if res.status == "cancelada" and self._stopping.is_set():  # o Bip desligou no meio: retoma sozinho no próximo boot
            error = INTERRUPTED
            self.store.update_proposal(pid, error=INTERRUPTED)
        self.store.update_intent(intent_id, status=istatus, error=error)
        cost = (res.usage or {}).get("cost_usd", 0)
        self.store.log(f"proposta #{pid}: {res.status} — {res.summary or res.error or ''} (US$ {cost:.3f})", intent_id=intent_id,
                       proposal_id=pid, stage="fim", level="ok" if res.status == "pronta" else "aviso")
        self._emit({"kind": "proposal", "proposal": self._summary(p)})
        if res.status in ("pronta", "com_falhas", "bloqueada") and intent.get("source") != "painel":
            extra = {"pronta": "", "com_falhas": " Os testes acusaram problemas, então olhe com cuidado.",
                     "bloqueada": " Ela mexe em coisas sensíveis, então você precisa autorizar os testes."}[res.status]
            self._say(f"Preparei uma proposta de mudança no meu código: {res.summary.rstrip('.')}. Está no painel, na página Código.{extra}")

    def _run_validate(self, pid: int) -> None:
        p = self.store.get_proposal(pid)
        if p is None:
            return
        cancel = threading.Event()
        with self._lock:
            self._current = {"intent_id": p["intent_id"], "proposal_id": pid, "stage": "sandbox", "message": "validando (autorizado pelo dono)",
                             "started": time.time(), "title": p.get("summary"), "cancel": cancel}
        try:
            val = validate_proposal(self.repo, p, self.cfg, test_cmd=self.test_cmd, cancel_event=cancel,
                                    progress=lambda m: self._progress(p["intent_id"], pid, "sandbox", m, "info"))
        except Exception as exc:  # noqa: BLE001
            p = self.store.update_proposal(pid, status="com_falhas", stage="fim", error=f"não consegui validar: {exc}")
            self._emit({"kind": "proposal", "proposal": self._summary(p)})
            return
        status = "pronta" if val.ok else ("bloqueada" if val.stage == "cancelada" else "com_falhas")
        p = self.store.update_proposal(pid, status=status, stage="fim", validation=val.to_dict(), error=None if val.ok else val.summary)
        self.store.log(f"validação autorizada: {val.summary}", intent_id=p["intent_id"], proposal_id=pid, stage="sandbox",
                       level="ok" if val.ok else "aviso")
        self._emit({"kind": "proposal", "proposal": self._summary(p)})

    def cancel(self, *, intent_id: int | None = None, proposal_id: int | None = None) -> bool:
        with self._lock:
            cur = self._current
            if cur and (intent_id in (None, cur["intent_id"]) and proposal_id in (None, cur["proposal_id"])):
                cur["cancel"].set()
                return True
        return False

    def dismiss_intent(self, intent_id: int) -> dict:
        intent = self.store.get_intent(intent_id)
        if intent is None:
            raise SelfCodeError("intenção não encontrada", 404)
        self.cancel(intent_id=intent_id)
        for p in self.store.list_proposals(20, intent_id=intent_id):
            if p["status"] in OPEN_PROPOSAL:
                self.store.update_proposal(p["id"], status="rejeitada", feedback="intenção descartada pelo dono")
        out = self.store.update_intent(intent_id, status="descartada")
        self._emit({"kind": "intent", "intent": out})
        return out  # type: ignore[return-value]

    # ------------------------------------------------------------------ decisões do dono
    def _get(self, pid: int) -> dict:
        p = self.store.get_proposal(pid)
        if p is None:
            raise SelfCodeError("proposta não encontrada", 404)
        return p

    def approve(self, pid: int, *, force: bool = False, restart: bool = True) -> dict:
        with self._lock:
            p = self._get(pid)
            if p["status"] != "pronta" and not (force and p["status"] in ("com_falhas", "bloqueada")):
                why = {"com_falhas": "os testes falharam — confirme 'aplicar mesmo assim'", "bloqueada": "os testes não rodaram — autorize a validação ou confirme 'aplicar mesmo assim'"}
                raise SelfCodeError(f"a proposta #{pid} está '{p['status']}': " + why.get(p["status"], "não pode ser aplicada"))
            if self.restart_pending:
                raise SelfCodeError("o Bip já está reiniciando para aplicar outra mudança")
            intent = self.store.get_intent(p["intent_id"])
            self.store.log("aprovada pelo dono", intent_id=p["intent_id"], proposal_id=pid, stage="aprovado", level="ok")
            try:
                out = apply_proposal(self.repo, p, backups_dir=self.backups_dir, marker=self.marker, max_files=self.cfg.max_files, intent=intent)
            except ApplyError as exc:
                self.store.log(f"falha ao aplicar: {exc}", intent_id=p["intent_id"], proposal_id=pid, stage="aplicar", level="erro")
                if exc.stale:
                    p = self.store.update_proposal(pid, status="desatualizada", error=str(exc))
                    self._emit({"kind": "proposal", "proposal": self._summary(p)})
                raise SelfCodeError(str(exc)) from exc
            p = self.store.update_proposal(pid, status="aplicada", applied_at=out["applied_at"], backup_dir=out["backup_dir"],
                                           applied_hashes=out["applied_hashes"], error=None)
            self.store.update_intent(p["intent_id"], status="aplicada")
            # outras propostas abertas que tocam os mesmos arquivos ficaram velhas
            for other in self.store.list_proposals(60):
                if other["id"] != pid and other["status"] in ("pronta", "com_falhas", "bloqueada") and stale_files(self.repo, other):
                    self.store.update_proposal(other["id"], status="desatualizada", error=f"a proposta #{pid} mudou os mesmos arquivos")
            self.store.log(f"aplicada pelo dono ({len(out['files'])} arquivos); backup em {out['backup_dir']}", intent_id=p["intent_id"],
                           proposal_id=pid, stage="aplicar", level="ok")
        self._emit({"kind": "applied", "proposal": self._summary(p), "files": out["files"]})
        if restart:
            self.request_restart(f"aplicar a proposta #{pid}: {p.get('summary') or ''}")
        return self._summary(p)

    def reject(self, pid: int, reason: str = "") -> dict:
        p = self._get(pid)
        if p["status"] not in OPEN_PROPOSAL and p["status"] not in ("desatualizada", "erro", "sem_mudanca"):
            raise SelfCodeError(f"a proposta #{pid} está '{p['status']}' e não pode ser recusada")
        self.cancel(proposal_id=pid)
        p = self.store.update_proposal(pid, status="rejeitada", feedback=(reason or "").strip()[:2000] or None)
        if not any(o["status"] in OPEN_PROPOSAL for o in self.store.list_proposals(20, intent_id=p["intent_id"])):
            self.store.update_intent(p["intent_id"], status="descartada")
        self.store.log("recusada pelo dono" + (f": {reason}" if reason else ""), intent_id=p["intent_id"], proposal_id=pid, stage="decisao")
        self._emit({"kind": "proposal", "proposal": self._summary(p)})
        return self._summary(p)

    def regenerate(self, pid: int, feedback: str = "") -> dict:
        p = self._get(pid)
        if p["status"] in ("gerando", "validando"):
            raise SelfCodeError("essa proposta ainda está sendo gerada")
        if p["status"] in OPEN_PROPOSAL or p["status"] in ("desatualizada", "erro", "sem_mudanca"):
            self.store.update_proposal(pid, status="rejeitada", feedback=(feedback or "pedido de nova versão")[:2000])
        intent = self.store.update_intent(p["intent_id"], status="nova")
        self.store.log("nova versão pedida pelo dono" + (f": {feedback}" if feedback else ""), intent_id=p["intent_id"], proposal_id=pid, stage="decisao")
        return self.analyze(intent["id"], feedback=(feedback or "").strip() or None, parent_id=pid, force=True)  # type: ignore[index]

    def validate_anyway(self, pid: int) -> dict:
        p = self._get(pid)
        if p["status"] not in ("bloqueada", "com_falhas"):
            raise SelfCodeError(f"a proposta #{pid} está '{p['status']}'")
        p = self.store.update_proposal(pid, status="validando", stage="sandbox")
        self.store.log("o dono autorizou rodar os testes", intent_id=p["intent_id"], proposal_id=pid, stage="decisao")
        self.store.log("aguardando validação", intent_id=p["intent_id"], proposal_id=pid, stage="fila")
        self._enqueue(("validate", pid))
        self._emit({"kind": "proposal", "proposal": self._summary(p)})
        return self._summary(p)

    def revert(self, pid: int, *, force: bool = False, restart: bool = True) -> dict:
        with self._lock:
            p = self._get(pid)
            if p["status"] not in ("aplicada", "confirmada"):
                raise SelfCodeError(f"só dá para desfazer uma proposta aplicada (esta está '{p['status']}')")
            if self.restart_pending:
                raise SelfCodeError("o Bip já está reiniciando")
            try:
                out = revert_proposal(self.repo, p, backups_dir=self.backups_dir, marker=self.marker, force=force)
            except ApplyError as exc:
                raise SelfCodeError(str(exc)) from exc
            p = self.store.update_proposal(pid, status="revertida", error="desfeita pelo dono")
            self.store.update_intent(p["intent_id"], status="descartada")
            self.store.log(f"desfeita pelo dono ({len(out['restored'])} arquivos)", intent_id=p["intent_id"], proposal_id=pid, stage="desfazer", level="ok")
        self._emit({"kind": "reverted", "proposal": self._summary(p)})
        if restart:
            self.request_restart(f"desfazer a proposta #{pid}")
        return self._summary(p)

    # ------------------------------------------------------------------ reinício e boot
    def request_restart(self, reason: str, *, delay_s: float = 1.2) -> bool:
        """Pede ao host para reiniciar (depois de um respiro, para a resposta HTTP chegar ao painel)."""
        handler = self.restart_handler
        if handler is None:
            self._emit({"kind": "restart", "ok": False, "reason": reason,
                        "message": "reinicie o Bip para a mudança valer (ele confirma que subiu e, se não subir com o supervisor, desfaz)"})
            return False
        self.restart_pending = reason
        self._emit({"kind": "restart", "ok": True, "reason": reason, "boot_id": self.boot_id})

        def fire() -> None:
            self.cancel()
            try:
                handler(reason)
            except Exception as exc:  # noqa: BLE001
                self.restart_pending = None
                self._emit({"kind": "restart", "ok": False, "reason": reason, "message": f"não consegui reiniciar: {exc}"})

        t = threading.Timer(delay_s, fire)
        t.daemon = True
        self._timers.append(t)
        t.start()
        return True

    def resume_interrupted(self, *, max_items: int = 2, within_s: float = 24 * 3600) -> list[int]:
        """Pedidos do dono que ficaram no meio porque o Bip desligou/reiniciou voltam para a fila sozinhos (sem pedir de novo)."""
        if not self.enabled or not self.model.available:
            return []
        resumed: list[int] = []
        cutoff = time.time() - within_s
        for i in sorted(self.store.list_intents(30), key=lambda x: x["id"]):
            if len(resumed) >= max_items:
                break
            if (i["status"] == "nova" and str(i.get("error") or "").startswith("interrompida") and i["source"] in OWNER_SOURCES
                    and i["ts"] >= cutoff):
                self.store.log("retomando a análise interrompida", intent_id=i["id"], stage="intencao")
                self.analyze(i["id"], force=True)
                resumed.append(i["id"])
        return resumed

    def on_boot(self, *, confirm_after_s: float | None = None) -> dict | None:
        """Chamado pelo host quando terminou de subir: retoma análises interrompidas, confirma a mudança pendente
        (ou relata o rollback do supervisor)."""
        try:
            self.resume_interrupted()
        except Exception as exc:  # noqa: BLE001
            self.store.log(f"não consegui retomar análises: {exc}", level="aviso")
        m = read_marker(self.marker)
        if not m:
            return None
        status = m.get("status")
        if status == "booting":
            delay = self.s.selfcode_boot_confirm_s if confirm_after_s is None else confirm_after_s
            self.boot = {"result": "confirmando", "title": m.get("title"), "proposal_id": m.get("proposal_id"), "action": m.get("action")}
            if delay <= 0:
                self._confirm_boot(m)
            else:
                t = threading.Timer(delay, self._confirm_boot, args=(m,))
                t.daemon = True
                self._timers.append(t)
                t.start()
        elif status == "ok":
            self._confirm_boot(m, already_ok=True)
        elif status in ("rolled_back", "rollback_failed"):
            self._report_rollback(m)
        else:
            clear_marker(self.marker)
        return m

    def _confirm_boot(self, m: dict, *, already_ok: bool = False) -> None:
        current = read_marker(self.marker)
        if not already_ok and (not current or current.get("status") != "booting" or current.get("proposal_id") != m.get("proposal_id")):
            return
        write_marker(self.marker, {**(current or m), "status": "ok", "confirmed_at": time.time()})
        pid = m.get("proposal_id")
        action = m.get("action", "aplicar")
        p = self.store.get_proposal(pid) if pid else None
        title = m.get("title") or (p or {}).get("summary") or "a mudança"
        if p is not None and action == "aplicar":
            self.store.update_proposal(pid, status="confirmada")
            self.store.log(f"o Bip subiu com a mudança (boot {self.boot_id})", intent_id=p["intent_id"], proposal_id=pid, stage="boot", level="ok")
        self.boot = {"result": "ok", "title": title, "proposal_id": pid, "action": action, "at": time.time()}
        clear_marker(self.marker)
        self._emit({"kind": "boot", **self.boot})
        if action == "aplicar":
            self._say(f"Voltei! Já estou rodando com a mudança no meu código: {str(title).rstrip('.')}.")
        else:
            self._say("Voltei! Desfiz aquela mudança no meu código, como você pediu.")

    def _report_rollback(self, m: dict) -> None:
        pid = m.get("proposal_id")
        reason = str(m.get("reason") or "")
        title = m.get("title") or "a mudança"
        p = self.store.get_proposal(pid) if pid else None
        ok = m.get("status") == "rolled_back"
        if p is not None and m.get("action", "aplicar") == "aplicar":
            self.store.update_proposal(pid, status="revertida" if ok else "erro",
                                       error=("o Bip não subiu com a mudança; o supervisor voltou o código anterior.\n\n" if ok
                                              else "o Bip não subiu e o rollback falhou — veja o backup.\n\n") + reason[-3500:])
            self.store.update_intent(p["intent_id"], status="falhou", error="a mudança impediu o Bip de iniciar")
            self.store.log("rollback automático: " + reason[-1500:], intent_id=p["intent_id"], proposal_id=pid, stage="boot", level="erro")
        self.boot = {"result": "rolled_back" if ok else "rollback_failed", "title": title, "proposal_id": pid, "reason": reason[-3000:],
                     "at": time.time()}
        clear_marker(self.marker)
        self._emit({"kind": "boot", **self.boot})
        if ok:
            self._say(f"Tentei ligar com a mudança '{str(title).rstrip('.')}', mas não consegui. Voltei para o código anterior; o erro está no painel.")
            if p is not None and self.s.selfcode_auto_from_errors and self.model.available and self.runs_today() < self.s.selfcode_max_runs_per_day:
                try:
                    self.regenerate(pid, "Ao aplicar esta proposta o Bip NÃO conseguiu iniciar (o supervisor desfez). Erro na inicialização:\n"
                                    + reason[-4000:])
                except SelfCodeError:
                    pass
        else:
            self._say("Tentei ligar com uma mudança no meu código, não consegui e o rollback falhou. Dá uma olhada no painel, por favor.")

    # ------------------------------------------------------------------ vigia de erros
    def observe_failure(self, where: str, *, exc: BaseException | None = None, trace: str | None = None, context: dict | None = None) -> dict | None:
        """Um erro aconteceu em algum lugar do Bip. Erros transitórios são ignorados; o mesmo erro do código do Bip
        2× numa hora vira uma intenção de correção (com o traceback como evidência)."""
        if not self.enabled or not self.s.selfcode_auto_from_errors:
            return None
        if trace is None and exc is not None:
            trace = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        if not trace:
            return None
        sig = error_signature(trace)
        if sig is None:
            return None
        signature, name, frames = sig
        now = time.time()
        with self._lock:
            hits = self._errors.setdefault(signature, deque(maxlen=20))
            hits.append(now)
            while hits and now - hits[0] > 3600:
                hits.popleft()
            count = len(hits)
        if count < 2:
            return None
        rel, _line, fn = frames[-1]
        message = trace.strip().splitlines()[-1][:300]
        try:
            return self.raise_intent("corrigir", f"{name} em {fn}() — {rel}",
                                     f"O Bip encontrou o mesmo erro {count} vezes na última hora em '{where}': {message}",
                                     source="erro", signature=signature,
                                     evidence={"traceback": trace[-12000:], "where": where, "count": count, "context": context or {}})
        except SelfCodeError:
            return None

    # ------------------------------------------------------------------ leitura
    @staticmethod
    def _summary(p: dict | None) -> dict | None:
        if p is None:
            return None
        val = p.get("validation") or {}
        usage = p.get("usage") or {}
        return {"id": p["id"], "intent_id": p["intent_id"], "ts": p["ts"], "status": p["status"], "stage": p.get("stage"), "model": p.get("model"),
                "summary": p.get("summary"), "risk": p.get("risk"), "files": p.get("files") or [], "warnings": len(p.get("warnings") or []),
                "validation": {"ok": val.get("ok"), "summary": val.get("summary"), "stage": val.get("stage")} if val else None,
                "cost_usd": usage.get("cost_usd"), "rounds": p.get("rounds"), "error": p.get("error"), "applied_at": p.get("applied_at"),
                "parent_id": p.get("parent_id"), "updated_at": p.get("updated_at")}

    def current(self) -> dict | None:
        with self._lock:
            cur = self._current
            if not cur:
                return None
            return {k: v for k, v in cur.items() if k != "cancel"} | {"elapsed_s": round(time.time() - cur["started"], 1)}

    def report(self, intent_id: int, *, now: float | None = None) -> dict:
        """Estado da intenção, calculado a partir da persistência e do worker atual."""
        from .report import build_report

        intent = self.store.get_intent(intent_id)
        if intent is None:
            raise SelfCodeError("intenção não encontrada", 404)
        proposals = self.store.list_proposals(1, intent_id=intent_id)
        with self._lock:
            worker_alive = self._worker is not None and self._worker.is_alive()
        return build_report(intent, proposals[0] if proposals else None, self.store.logs(intent_id=intent_id, limit=40),
                            now=time.time() if now is None else now, current=self.current(), worker_alive=worker_alive,
                            available=bool(self.model.available), model_timeout_s=float(self.s.selfcode_timeout_s),
                            test_timeout_s=float(self.s.selfcode_test_timeout_s))

    def to_dict(self, *, limit: int = 40) -> dict:
        intents = self.store.list_intents(limit)
        return {
            "enabled": self.enabled, "available": bool(self.model.available), "model": getattr(self.model, "name", "?"), "effort": self.cfg.effort,
            "auto_propose": bool(self.s.selfcode_auto_propose), "auto_from_errors": bool(self.s.selfcode_auto_from_errors),
            "run_tests": self.cfg.run_tests, "supervised": os.environ.get("ROBO_SUPERVISED") == "1", "can_restart": self.restart_handler is not None,
            "restart_pending": self.restart_pending, "boot_id": self.boot_id, "boot": self.boot, "runs_today": self.runs_today(),
            "max_runs_per_day": int(self.s.selfcode_max_runs_per_day), "total_cost_usd": self.store.total_cost(),
            "prices": {"input": self.cfg.price_in, "output": self.cfg.price_out}, "current": self.current(), "queued": max(0, self._pending - (1 if self._current else 0)),
            "intents": [{k: v for k, v in i.items() if k != "evidence"} | {"has_trace": bool((i.get("evidence") or {}).get("traceback"))} for i in intents],
            "proposals": [self._with_intent(self._summary(p), intents) for p in self.store.list_proposals(limit)],
            "reports": [self.report(i["id"]) for i in intents],
        }

    def _with_intent(self, summary: dict | None, intents: list[dict]) -> dict | None:
        if summary is None:
            return None
        it = next((i for i in intents if i["id"] == summary["intent_id"]), None) or self.store.get_intent(summary["intent_id"]) or {}
        return {**summary, "intent_title": it.get("title"), "intent_kind": it.get("kind"), "intent_source": it.get("source")}

    def proposal_detail(self, pid: int) -> dict:
        p = self._get(pid)
        intent = self.store.get_intent(p["intent_id"])
        out = dict(p)
        out.pop("base_hashes", None)
        out.pop("applied_hashes", None)
        out["intent"] = intent
        out["logs"] = self.store.logs(proposal_id=pid, limit=200)
        out["report"] = self.report(p["intent_id"])
        out["stale"] = stale_files(self.repo, p) if p["status"] in ("pronta", "com_falhas", "bloqueada") else []
        out["can_approve"] = p["status"] == "pronta" and not out["stale"]
        out["can_force"] = p["status"] in ("com_falhas", "bloqueada") and not out["stale"]
        out["can_revert"] = p["status"] in ("aplicada", "confirmada") and bool(p.get("backup_dir"))
        return out
