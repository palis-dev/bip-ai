"""Validação de uma proposta numa cópia isolada do projeto (protegido: o pipeline nunca edita este arquivo).

1. copia `brain/ tests/ scripts/ firmware/` + arquivos da raiz para uma pasta temporária (sem `data/`, `.env`, venv);
2. escreve as mudanças lá (o projeto de verdade não é tocado);
3. compila cada .py alterado (e `node --check` nos .js, se houver node);
4. roda a suíte de testes com pytest num processo separado, sem chaves de API no ambiente e com tempo limite;
5. se algo falhar, roda os mesmos testes na cópia SEM a mudança para separar falhas novas das que já existiam.
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .repo import ALLOWED_DIRS, ALLOWED_ROOT_FILES

_SECRET_ENV = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL)", re.I)
_SUMMARY = re.compile(r"(\d+) (passed|failed|errors?|skipped|xfailed|xpassed|deselected)")
_FAILED_ID = re.compile(r"^(FAILED|ERROR) (\S+)", re.M)


@dataclass
class Validation:
    ok: bool = False
    stage: str = "pendente"  # compilacao | testes | importacao | pulada | cancelada | erro
    summary: str = ""
    compile_errors: list[dict] = field(default_factory=list)
    checked: list[str] = field(default_factory=list)
    passed: int = 0
    failed: int = 0
    errors: int = 0
    skipped: int = 0
    failed_ids: list[str] = field(default_factory=list)
    new_failures: list[str] = field(default_factory=list)
    preexisting: list[str] = field(default_factory=list)
    duration_s: float = 0.0
    output_tail: str = ""
    command: str = ""
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    def feedback(self) -> str:
        """Texto para a rodada de correção do modelo."""
        parts = [f"Validação: {self.summary}"]
        for e in self.compile_errors[:10]:
            parts.append(f"- {e['file']}: {e['error']}")
        if self.new_failures:
            parts.append("Testes que passaram a falhar com a mudança: " + ", ".join(self.new_failures[:20]))
        if self.output_tail:
            parts.append("Saída do pytest (final):\n" + self.output_tail[-6000:])
        return "\n".join(parts)


def scrubbed_env(sandbox: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("ROBO_") and not _SECRET_ENV.search(k)}
    env.update(PYTHONPATH=str(sandbox), PYTHONDONTWRITEBYTECODE="1", ROBO_SELFCODE_SANDBOX="1", PYTHONUNBUFFERED="1",
               OMP_NUM_THREADS="2", OPENBLAS_NUM_THREADS="2", MKL_NUM_THREADS="2", VECLIB_MAXIMUM_THREADS="2")
    env.pop("PYTHONPYCACHEPREFIX", None)
    return env


def make_copy(root: Path, dest: Path) -> None:
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.egg-info", ".pytest_cache", "node_modules", "*.onnx", ".DS_Store")
    for d in ALLOWED_DIRS:
        src = root / d.rstrip("/")
        if src.is_dir():
            shutil.copytree(src, dest / d.rstrip("/"), ignore=ignore, symlinks=False)
    for name in ALLOWED_ROOT_FILES:
        if (root / name).is_file():
            shutil.copy2(root / name, dest / name)


def write_changes(dest: Path, changes: dict[str, tuple[str | None, str | None]]) -> None:
    for rel, (_old, new) in changes.items():
        p = dest / rel
        if new is None:
            if p.exists():
                p.unlink()
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(new, encoding="utf-8")


def compile_check(changes: dict[str, tuple[str | None, str | None]], dest: Path) -> tuple[list[dict], list[str], list[str]]:
    errors: list[dict] = []
    checked: list[str] = []
    notes: list[str] = []
    node = shutil.which("node")
    for rel, (_old, new) in sorted(changes.items()):
        if new is None:
            continue
        if rel.endswith(".py"):
            checked.append(rel)
            try:
                compile(new, rel, "exec", dont_inherit=True)
            except SyntaxError as exc:
                errors.append({"file": rel, "line": exc.lineno, "error": f"SyntaxError na linha {exc.lineno}: {exc.msg}"})
            except ValueError as exc:
                errors.append({"file": rel, "line": None, "error": str(exc)})
        elif rel.endswith((".js", ".mjs")):
            if node is None:
                notes.append(f"{rel}: sem node no sistema para checar a sintaxe do JavaScript")
                continue
            checked.append(rel)
            try:
                r = subprocess.run([node, "--check", str(dest / rel)], capture_output=True, text=True, timeout=30)
                if r.returncode != 0:
                    errors.append({"file": rel, "line": None, "error": (r.stderr or r.stdout).strip()[-800:]})
            except (OSError, subprocess.TimeoutExpired) as exc:
                notes.append(f"{rel}: não consegui checar o JavaScript ({exc})")
    return errors, checked, notes


def _run(cmd: list[str], cwd: Path, env: dict, timeout_s: float, cancel_event: threading.Event | None) -> tuple[int | None, str, bool]:
    """(código, saída, cancelado). Mata o grupo de processos inteiro no timeout/cancelamento."""
    kw: dict = {"start_new_session": True} if os.name == "posix" else {}
    nice = shutil.which("nice") if os.name == "posix" else None
    if nice:  # os testes rodam com o Bip ligado: prioridade baixa de CPU para não roubar a vez da voz, da câmera e do modelo
        cmd = [nice, "-n", "10", *cmd]
    out_path = cwd / ".sandbox-output.txt"
    with open(out_path, "w+", encoding="utf-8", errors="replace") as fh:
        proc = subprocess.Popen(cmd, cwd=str(cwd), env=env, stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **kw)
        deadline = time.monotonic() + timeout_s
        cancelled = timed_out = False
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
            elif time.monotonic() > deadline:
                timed_out = True
            if cancelled or timed_out:
                _kill(proc)
                break
            time.sleep(0.1)
        code = proc.wait()
        fh.seek(0)
        output = fh.read()
    if timed_out:
        output += f"\n[sandbox] tempo esgotado ({timeout_s:.0f}s): os testes foram interrompidos"
        code = None
    return code, output, cancelled


def _kill(proc: subprocess.Popen) -> None:
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    except (OSError, ProcessLookupError):
        pass


def parse_pytest(output: str) -> dict:
    counts = {"passed": 0, "failed": 0, "errors": 0, "skipped": 0}
    lines = [ln for ln in output.splitlines() if _SUMMARY.search(ln) and not ln.startswith(("FAILED", "ERROR"))]
    if lines:
        for n, kind in _SUMMARY.findall(lines[-1]):
            key = {"error": "errors", "errors": "errors"}.get(kind, kind)
            if key in counts:
                counts[key] = int(n)
    failed_ids = []
    for _kind, tid in _FAILED_ID.findall(output):
        tid = tid.rstrip(" -")
        if tid not in failed_ids:
            failed_ids.append(tid)
    counts["failed_ids"] = failed_ids
    return counts


def pytest_available(python: str = sys.executable) -> bool:
    try:
        return subprocess.run([python, "-c", "import pytest"], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def default_test_cmd(python: str = sys.executable) -> list[str]:
    # `-o addopts=` zera o "-q" do pyproject: com -qq o pytest não imprime a linha final "N passed"
    return [python, "-m", "pytest", "-o", "addopts=", "-q", "-p", "no:cacheprovider", "-p", "no:warnings", "-rfE",
            "--maxfail=25", "-o", "faulthandler_timeout=120", "tests"]


def validate(root: Path, changes: dict[str, tuple[str | None, str | None]], *, timeout_s: float = 420.0, run_tests: bool = True,
             test_cmd: list[str] | None = None, cancel_event: threading.Event | None = None,
             progress: Callable[[str], None] | None = None) -> Validation:
    v = Validation()
    say = progress or (lambda _m: None)
    t0 = time.monotonic()
    tmp = Path(tempfile.mkdtemp(prefix="bip-sandbox-"))
    base_tmp: Path | None = None
    try:
        say("copiando o projeto para o sandbox")
        work = tmp / "proj"
        work.mkdir()
        make_copy(Path(root), work)
        write_changes(work, changes)
        say("compilando os arquivos alterados")
        v.compile_errors, v.checked, v.notes = compile_check(changes, work)
        if v.compile_errors:
            v.stage, v.ok = "compilacao", False
            v.summary = f"{len(v.compile_errors)} arquivo(s) não compilam"
            return v
        if not run_tests:
            v.stage, v.ok = "pulada", True
            v.summary = "compila; testes desligados (ROBO_SELFCODE_RUN_TESTS=false)"
            return v
        env = scrubbed_env(work)
        if test_cmd is None and not pytest_available():
            say("pytest não instalado: teste de importação dos módulos alterados")
            return _import_smoke(v, work, env, changes, cancel_event)
        cmd = list(test_cmd or default_test_cmd())
        v.command = " ".join(cmd)
        say("rodando os testes no sandbox")
        code, output, cancelled = _run(cmd, work, env, timeout_s, cancel_event)
        if cancelled:
            v.stage, v.summary = "cancelada", "validação cancelada"
            return v
        res = parse_pytest(output)
        v.stage = "testes"
        v.passed, v.failed, v.errors, v.skipped = res["passed"], res["failed"], res["errors"], res["skipped"]
        v.failed_ids = res["failed_ids"]
        v.output_tail = output[-12000:]
        if code == 0:
            v.ok = True
            v.summary = f"{v.passed} testes passaram" + (f", {v.skipped} pulados" if v.skipped else "")
            return v
        if code is None:
            v.summary = f"testes não terminaram em {timeout_s:.0f}s"
            v.new_failures = v.failed_ids or ["(tempo esgotado)"]
            return v
        if not v.failed_ids:
            v.summary = f"pytest saiu com código {code} sem listar falhas (erro de coleta/importação?)"
            v.new_failures = ["(coleta)"]
            return v
        # separa o que já falhava antes da mudança
        say("conferindo se as falhas já existiam sem a mudança")
        base_tmp = Path(tempfile.mkdtemp(prefix="bip-sandbox-base-"))
        base = base_tmp / "proj"
        base.mkdir()
        make_copy(Path(root), base)
        ids = [i for i in v.failed_ids if "::" in i or i.endswith(".py")][:40]
        base_cmd = (list(test_cmd) if test_cmd else default_test_cmd()[:-1]) + ([] if test_cmd else ids)
        _bcode, bout, bcancel = _run(base_cmd, base, scrubbed_env(base), timeout_s, cancel_event)
        if bcancel:
            v.stage, v.summary = "cancelada", "validação cancelada"
            return v
        before = set(parse_pytest(bout)["failed_ids"])
        v.preexisting = [i for i in v.failed_ids if i in before]
        v.new_failures = [i for i in v.failed_ids if i not in before]
        v.ok = not v.new_failures
        if v.ok:
            v.summary = f"{v.passed} passaram; {len(v.preexisting)} falha(s) já existiam antes da mudança"
        else:
            v.summary = f"{len(v.new_failures)} teste(s) passaram a falhar ({v.passed} passaram)"
        return v
    except Exception as exc:  # noqa: BLE001
        v.stage, v.ok = "erro", False
        v.summary = f"erro no sandbox: {type(exc).__name__}: {exc}"
        return v
    finally:
        v.duration_s = round(time.monotonic() - t0, 1)
        shutil.rmtree(tmp, ignore_errors=True)
        if base_tmp is not None:
            shutil.rmtree(base_tmp, ignore_errors=True)


def _import_smoke(v: Validation, work: Path, env: dict, changes: dict, cancel_event: threading.Event | None) -> Validation:
    mods = [rel[:-3].replace("/", ".").removesuffix(".__init__") for rel, (_o, n) in changes.items()
            if n is not None and rel.endswith(".py") and rel.startswith("brain/")]
    v.stage = "importacao"
    if not mods:
        v.ok, v.summary = True, "compila (sem módulos Python para importar; pytest não instalado)"
        return v
    code = "import importlib,sys\nfor m in sys.argv[1:]:\n    importlib.import_module(m)\nprint('ok')"
    rc, out, cancelled = _run([sys.executable, "-c", code, *mods], work, env, 120, cancel_event)
    v.output_tail = out[-6000:]
    if cancelled:
        v.stage, v.summary = "cancelada", "validação cancelada"
        return v
    v.ok = rc == 0
    v.summary = ("importação ok (instale o pytest para rodar a suíte: pip install pytest)" if v.ok
                 else "falhou ao importar os módulos alterados")
    if not v.ok:
        v.new_failures = ["(importação)"]
    v.notes.append("pytest não está instalado no Python do Bip: só a importação foi verificada")
    return v
