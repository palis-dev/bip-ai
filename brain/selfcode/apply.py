"""Aplica (e desfaz) uma proposta aprovada no projeto de verdade (protegido: o pipeline nunca edita este arquivo).

Aplicar:
    1. confere que nenhum arquivo mudou desde a análise (hash) — senão a proposta está desatualizada;
    2. recalcula as mudanças a partir das edições guardadas (determinístico) e confere os caminhos de novo;
    3. faz backup de cada arquivo tocado;
    4. escreve tudo de forma atômica — se qualquer escrita falhar, restaura o backup na hora;
    5. grava o marcador de inicialização (`status=booting`): o próximo processo confirma que subiu, ou o supervisor desfaz.

Desfazer: só se os arquivos ainda estão como a proposta deixou (senão desfazer apagaria mudanças posteriores).
"""

from __future__ import annotations

import time
from pathlib import Path

from .backup import atomic_write, make_backup, restore_backup, write_marker
from .edits import EditError, apply_changes, parse_proposal
from .repo import RepoView, check_path, sha256


class ApplyError(RuntimeError):
    def __init__(self, message: str, *, stale: list[str] | None = None) -> None:
        super().__init__(message)
        self.stale = stale or []


def compute(repo: RepoView, proposal: dict, *, max_files: int = 12) -> dict[str, tuple[str | None, str | None]]:
    try:
        parsed = parse_proposal(proposal.get("edits") or {}, max_files=max_files)
        return apply_changes(parsed, repo.read)
    except EditError as exc:
        raise ApplyError(f"as edições não se aplicam mais: {exc}") from exc


def stale_files(repo: RepoView, proposal: dict) -> list[str]:
    base = proposal.get("base_hashes") or {}
    return sorted(rel for rel, h in base.items() if sha256(repo.read(rel)) != h)


def _write_all(repo: RepoView, changes: dict[str, tuple[str | None, str | None]], backup_dir: Path) -> dict[str, str | None]:
    written: dict[str, str | None] = {}
    try:
        for rel, (_old, new) in changes.items():
            bad = check_path(rel)
            if bad:
                raise ApplyError(bad)
            target = repo.root / rel
            if new is None:
                if target.exists():
                    target.unlink()
                written[rel] = None
            else:
                atomic_write(target, new)
                written[rel] = sha256(new)
    except BaseException:
        restore_backup(backup_dir, repo.root)  # nada pela metade: volta tudo
        raise
    return written


def apply_proposal(repo: RepoView, proposal: dict, *, backups_dir: Path, marker: Path, max_files: int = 12,
                   intent: dict | None = None) -> dict:
    stale = stale_files(repo, proposal)
    if stale:
        raise ApplyError("o código mudou desde a análise: " + ", ".join(stale) + " — gere a proposta de novo", stale=stale)
    changes = compute(repo, proposal, max_files=max_files)
    for rel in changes:
        bad = check_path(rel)
        if bad:
            raise ApplyError(bad)
    pid = proposal["id"]
    title = (intent or {}).get("title") or proposal.get("summary") or f"proposta #{pid}"
    backup_dir = Path(backups_dir) / f"{pid:05d}-{time.strftime('%Y%m%d-%H%M%S')}"
    make_backup(repo.root, sorted(changes), backup_dir, meta={"proposal_id": pid, "title": title, "kind": "aplicar"})
    applied = _write_all(repo, changes, backup_dir)
    now = time.time()
    write_marker(marker, {"proposal_id": pid, "intent_id": proposal.get("intent_id"), "title": title, "action": "aplicar",
                          "backup_dir": str(backup_dir), "status": "booting", "attempts": 0, "applied_at": now, "files": sorted(changes)})
    return {"backup_dir": str(backup_dir), "applied_hashes": applied, "files": sorted(changes), "applied_at": now}


def revert_proposal(repo: RepoView, proposal: dict, *, backups_dir: Path, marker: Path, force: bool = False) -> dict:
    """Volta os arquivos ao que eram antes da proposta (com backup do estado atual, para o desfazer também ser reversível)."""
    old_backup = proposal.get("backup_dir")
    if not old_backup or not Path(old_backup).is_dir():
        raise ApplyError("não há backup desta proposta para desfazer")
    applied = proposal.get("applied_hashes") or {}
    changed_since = sorted(rel for rel, h in applied.items() if sha256(repo.read(rel)) != h)
    if changed_since and not force:
        raise ApplyError("esses arquivos mudaram depois desta proposta (outra mudança veio depois): " + ", ".join(changed_since)
                         + " — desfaça a mais recente primeiro", stale=changed_since)
    pid = proposal["id"]
    files = sorted(applied) or sorted(proposal.get("files_list") or [])
    backup_dir = Path(backups_dir) / f"{pid:05d}-desfazer-{time.strftime('%Y%m%d-%H%M%S')}"
    make_backup(repo.root, files, backup_dir, meta={"proposal_id": pid, "kind": "desfazer"})
    try:
        restored = restore_backup(Path(old_backup), repo.root)
    except BaseException:
        restore_backup(backup_dir, repo.root)
        raise
    now = time.time()
    write_marker(marker, {"proposal_id": pid, "intent_id": proposal.get("intent_id"), "title": f"desfazer: {proposal.get('summary') or pid}",
                          "action": "desfazer", "backup_dir": str(backup_dir), "status": "booting", "attempts": 0, "applied_at": now,
                          "files": restored})
    return {"restored": restored, "backup_dir": str(backup_dir), "reverted_at": now}
