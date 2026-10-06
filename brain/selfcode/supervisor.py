"""Supervisor do processo do Bip: reinicia quando pedido e desfaz uma mudança que impediu o Bip de subir.

    python -m brain.selfcode.supervisor -- python -m brain.sim.run [args…]

- código de saída 75 = "me reinicie" (uma mudança foi aplicada, ou o dono pediu): sobe de novo, na hora;
- saída 0 / Ctrl+C = o dono fechou: o supervisor também termina;
- morreu (outro código) logo depois de uma mudança aplicada e antes de confirmar que subiu → restaura o backup,
  marca `rolled_back` com o fim do erro e sobe de novo com o código anterior (o Bip conta o que aconteceu);
- morreu sem mudança pendente → tenta de novo com recuo, até 4 vezes em 2 minutos.

Usa só a biblioteca padrão e `brain.selfcode.backup` (também só biblioteca padrão; protegido contra edição do pipeline).
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

from brain.selfcode.backup import DEFAULT_MARKER, read_marker, restore_backup, write_marker

RESTART_CODE = 75
MAX_BOOT_ATTEMPTS = 3


def _tee(stream, sink, tail: deque) -> None:
    for raw in iter(stream.readline, b""):
        try:
            sink.buffer.write(raw)
            sink.flush()
        except Exception:  # noqa: BLE001
            pass
        tail.append(raw.decode("utf-8", "replace").rstrip())
    stream.close()


def _log(msg: str) -> None:
    print(f"[supervisor] {msg}", file=sys.stderr, flush=True)


def _stop_child(child: subprocess.Popen, sig: int) -> int:
    """Repassa o sinal ao Bip e espera ele fechar com calma (câmera, voz, banco); depois insiste."""
    for s, wait in ((sig, 10.0), (signal.SIGTERM, 5.0)):
        try:
            child.send_signal(s)
        except (OSError, ProcessLookupError):
            pass
        try:
            return child.wait(timeout=wait)
        except subprocess.TimeoutExpired:
            continue
    child.kill()
    return child.wait()


def run(cmd: list[str], *, marker: Path = DEFAULT_MARKER, max_crashes: int = 4, crash_window_s: float = 120.0, backoff_s: float = 1.0) -> int:
    env = dict(os.environ, ROBO_SUPERVISED="1", ROBO_SELFCODE_MARKER=str(marker))
    marker.parent.mkdir(parents=True, exist_ok=True)
    crashes: deque[float] = deque()
    stopping: dict = {}
    previous: dict = {}
    if threading.current_thread() is threading.main_thread():
        def on_term(_sig, _frame) -> None:
            stopping["sig"] = signal.SIGTERM
            raise KeyboardInterrupt

        # SIGTERM (kill, launchd): repassa ao Bip e termina; Ctrl+C sempre interrompe (mesmo se herdado como ignorado)
        previous = {signal.SIGTERM: signal.signal(signal.SIGTERM, on_term), signal.SIGINT: signal.signal(signal.SIGINT, signal.default_int_handler)}
    try:
        return _loop(cmd, env, marker, crashes, stopping, max_crashes, crash_window_s, backoff_s)
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def _loop(cmd, env, marker, crashes, stopping, max_crashes, crash_window_s, backoff_s) -> int:
    while True:
        m = read_marker(marker)
        if m and m.get("status") == "booting":
            m["attempts"] = int(m.get("attempts", 0)) + 1
            write_marker(marker, m)
            if m["attempts"] > MAX_BOOT_ATTEMPTS:  # reiniciou várias vezes sem nunca confirmar: desfaz
                _rollback(marker, m, f"não confirmou a inicialização em {MAX_BOOT_ATTEMPTS} tentativas")
        tail: deque[str] = deque(maxlen=80)
        started = time.time()
        try:
            child = subprocess.Popen(cmd, env=env, stderr=subprocess.PIPE)
        except OSError as exc:
            _log(f"não consegui iniciar {cmd!r}: {exc}")
            return 1
        tee = threading.Thread(target=_tee, args=(child.stderr, sys.stderr, tail), daemon=True)
        tee.start()
        try:
            code = child.wait()
        except KeyboardInterrupt:  # Ctrl+C (chega aos dois no terminal) ou SIGTERM: o Bip fecha com calma e o supervisor sai
            _stop_child(child, stopping.get("sig", signal.SIGINT))
            tee.join(1)
            m = read_marker(marker)
            if m and m.get("status") == "booting" and time.time() - started > 3:
                m["status"] = "ok"
                write_marker(marker, m)
            return 0
        tee.join(2)
        if code == RESTART_CODE:
            _log("reiniciando o Bip…")
            continue
        if code in (0, -signal.SIGINT, 130, -signal.SIGTERM):
            m = read_marker(marker)
            if m and m.get("status") == "booting" and time.time() - started > 3:
                m["status"] = "ok"  # o dono fechou normalmente depois de subir: a mudança está valendo
                write_marker(marker, m)
            return 0
        m = read_marker(marker)
        if m and m.get("status") == "booting":
            _rollback(marker, m, "\n".join(list(tail)[-25:]) or f"saiu com código {code}")
            time.sleep(backoff_s)
            continue
        now = time.time()
        crashes.append(now)
        while crashes and now - crashes[0] > crash_window_s:
            crashes.popleft()
        if len(crashes) >= max_crashes:
            _log(f"o Bip caiu {len(crashes)} vezes em {crash_window_s:.0f}s; desisto (veja o erro acima)")
            return code or 1
        wait = backoff_s * (2 ** (len(crashes) - 1))
        _log(f"o Bip caiu (código {code}); subindo de novo em {wait:.0f}s")
        time.sleep(wait)


def _rollback(marker: Path, m: dict, reason: str) -> None:
    backup = m.get("backup_dir")
    title = m.get("title", "?")
    try:
        restored = restore_backup(Path(backup)) if backup else []
        m.update(status="rolled_back", rolled_back_at=time.time(), reason=reason[-4000:], restored=restored)
        _log(f"a mudança '{title}' impediu o Bip de subir; desfiz ({len(restored)} arquivos) e vou subir com o código anterior")
    except Exception as exc:  # noqa: BLE001
        m.update(status="rollback_failed", reason=f"{reason[-3000:]}\n\nfalha ao desfazer: {exc}")
        _log(f"não consegui desfazer a mudança '{title}': {exc}")
    write_marker(marker, m)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--" in argv:
        argv = argv[argv.index("--") + 1:]
    if not argv:
        print("uso: python -m brain.selfcode.supervisor -- <comando do Bip>", file=sys.stderr)
        return 2
    marker = Path(os.environ.get("ROBO_SELFCODE_MARKER") or DEFAULT_MARKER)
    return run(argv, marker=marker)


if __name__ == "__main__":
    sys.exit(main())
