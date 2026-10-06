"""Backup, restauração e o marcador de inicialização — só biblioteca padrão (protegido: o pipeline nunca edita este arquivo).

Fluxo de uma mudança aprovada:
    1. `make_backup(root, paths, dest)` guarda o conteúdo atual de cada arquivo tocado (e anota os que serão criados);
    2. os arquivos novos são escritos de forma atômica (`atomic_write`);
    3. `write_marker(..., status="booting")` — o Bip reinicia;
    4. o processo novo confirma que subiu (`status="ok"`); se ele morrer antes disso, o supervisor chama `restore_backup`
       e marca `status="rolled_back"` com o motivo, e o Bip volta com o código anterior.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
from pathlib import Path

MANIFEST = "manifest.json"
DEFAULT_MARKER = Path.home() / ".robo" / "selfcode" / "boot.json"


def marker_path(data_dir: Path | None = None) -> Path:
    """O supervisor escolhe o caminho (ROBO_SELFCODE_MARKER) e o passa ao processo do Bip; sem supervisor, fica no diretório de dados."""
    env = os.environ.get("ROBO_SELFCODE_MARKER")
    if env:
        return Path(env)
    return (data_dir / "boot.json") if data_dir is not None else DEFAULT_MARKER


def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        try:
            os.chmod(tmp, os.stat(path).st_mode if path.exists() else 0o644)
        except OSError:
            pass
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def make_backup(root: Path, rel_paths: list[str], dest: Path, *, meta: dict | None = None) -> Path:
    """Copia os arquivos que existem e anota os que não existem (serão criados → apagar ao restaurar)."""
    dest.mkdir(parents=True, exist_ok=True)
    entries = []
    for rel in rel_paths:
        src = root / rel
        if src.exists():
            target = dest / "files" / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
            entries.append({"path": rel, "existed": True})
        else:
            entries.append({"path": rel, "existed": False})
    manifest = {"root": str(root), "created_at": time.time(), "entries": entries, **(meta or {})}
    atomic_write(dest / MANIFEST, json.dumps(manifest, ensure_ascii=False, indent=2))
    return dest


def restore_backup(backup_dir: Path, root: Path | None = None) -> list[str]:
    """Volta cada arquivo ao que era antes (e apaga os que a mudança criou). Idempotente."""
    manifest = json.loads((backup_dir / MANIFEST).read_text(encoding="utf-8"))
    root = Path(root or manifest["root"])
    restored: list[str] = []
    for e in manifest["entries"]:
        rel = e["path"]
        target = root / rel
        if e["existed"]:
            src = backup_dir / "files" / rel
            atomic_write(target, src.read_text(encoding="utf-8"))
            restored.append(rel)
        elif target.exists():
            target.unlink()
            restored.append(rel)
    return restored


def read_marker(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write_marker(path: Path, data: dict) -> None:
    atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2))


def clear_marker(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass
