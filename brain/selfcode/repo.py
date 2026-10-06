"""O que o pipeline pode ver e mexer no repositório (protegido: o pipeline nunca edita este arquivo).

- só lê/escreve arquivos de texto dentro de `brain/`, `tests/`, `scripts/`, `firmware/` e alguns arquivos da raiz;
- nunca toca `.env`, `data/`, venvs, `.git/`, caminhos absolutos ou com `..`;
- os arquivos de segurança (backup/restauração, supervisor, aplicação, sandbox, edição e esta lista) são protegidos;
- antes de qualquer texto ir para o modelo, chaves no formato `sk-…`/Bearer são mascaradas.
"""

from __future__ import annotations

import ast
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

ALLOWED_DIRS = ("brain/", "tests/", "scripts/", "firmware/")
ALLOWED_ROOT_FILES = frozenset({"README.md", "ARCHITECTURE.md", ".env.example", "pyproject.toml"})
TEXT_EXT = frozenset({".py", ".js", ".mjs", ".html", ".css", ".md", ".txt", ".toml", ".json", ".sh", ".ino", ".h", ".hpp",
                      ".c", ".cpp", ".yaml", ".yml", ".cfg", ".ini", ".svg", ""})
SKIP_PARTS = frozenset({"__pycache__", ".pytest_cache", "node_modules", ".mypy_cache", ".ruff_cache"})
FORBIDDEN_PREFIXES = ("data/", ".venv", ".git/", ".git", "robo_brain.egg-info", "_delivery/")
# nunca editáveis pelo pipeline: é o que garante que uma mudança ruim possa ser desfeita e que o dono sempre aprove
PROTECTED = frozenset({
    "brain/__init__.py",
    "brain/selfcode/__init__.py",
    "brain/selfcode/backup.py",
    "brain/selfcode/supervisor.py",
    "brain/selfcode/repo.py",
    "brain/selfcode/edits.py",
    "brain/selfcode/apply.py",
    "brain/selfcode/sandbox.py",
    "scripts/_env.sh",
    "scripts/robo-sim",
    "scripts/robo-painel",
    "scripts/robo",
    "scripts/bip",
})
# editáveis, mas a proposta sobe para risco alto e o painel avisa
SENSITIVE_PREFIXES = ("brain/selfcode/", "brain/guard/", "brain/web/app.py", "pyproject.toml", "scripts/")
MAX_FILE_BYTES = 400_000

_SECRET_RES = (
    re.compile(r"sk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9_\-\.=]{16,}"),
    re.compile(r"(?i)((?:api[_-]?key|secret|token|password)\s*[=:]\s*['\"])[^'\"\s]{12,}(['\"])"),
)
_STOPWORDS = frozenset("""
a o as os um uma uns umas de do da dos das em no na nos nas por para pra pro com sem que se ao aos e ou mas
mais menos muito pouco quando onde como porque porquê qual quais isso isto esse essa este esta ele ela eles
elas eu voce você seu sua seus suas meu minha nosso nossa ser estar ter fazer precisa preciso deve deveria
the and for with from this that when into bip robo robô código codigo feature corrigir criar nova novo
""".split())


def sha256(text: str | None) -> str | None:
    return None if text is None else hashlib.sha256(text.encode("utf-8")).hexdigest()


def redact(text: str) -> str:
    out = _SECRET_RES[0].sub("sk-***", text)
    out = _SECRET_RES[1].sub(r"\1***", out)
    return _SECRET_RES[2].sub(r"\1***\2", out)


def check_path(rel: str) -> str | None:
    """None se o pipeline pode escrever em `rel`; senão, o motivo (em português, vai para o modelo e para o painel)."""
    if not isinstance(rel, str) or not rel.strip():
        return "caminho vazio"
    if "\\" in rel or "\x00" in rel:
        return f"{rel}: caminho inválido"
    if rel.startswith("/") or re.match(r"^[A-Za-z]:", rel) or rel.startswith("~"):
        return f"{rel}: caminho absoluto não é permitido (use caminhos relativos à raiz do projeto)"
    parts = rel.split("/")
    if any(p in ("..", ".", "") for p in parts):
        return f"{rel}: caminho com '..', '.' ou barra dupla não é permitido"
    if rel == ".env" or rel.endswith("/.env") or (rel.startswith(".env") and rel != ".env.example"):
        return f"{rel}: arquivos de segredos (.env) nunca são tocados"
    if any(rel == p.rstrip("/") or rel.startswith(p) for p in FORBIDDEN_PREFIXES):
        return f"{rel}: fora da área editável (dados, venv, git)"
    if rel in PROTECTED:
        return f"{rel}: arquivo protegido (é o que garante backup, rollback e aprovação do dono) — não pode ser editado pelo pipeline"
    if not (rel in ALLOWED_ROOT_FILES or rel.startswith(ALLOWED_DIRS)):
        return f"{rel}: fora da área editável (permitido: {', '.join(ALLOWED_DIRS)} e {', '.join(sorted(ALLOWED_ROOT_FILES))})"
    if any(p in SKIP_PARTS for p in parts):
        return f"{rel}: diretório gerado automaticamente"
    if rel not in ALLOWED_ROOT_FILES and Path(rel).suffix.lower() not in TEXT_EXT:
        return f"{rel}: só arquivos de texto/código podem ser editados"
    return None


def is_sensitive(rel: str) -> bool:
    return rel.startswith(SENSITIVE_PREFIXES)


@dataclass
class FileInfo:
    path: str
    size: int
    lines: int


class RepoView:
    def __init__(self, root: Path) -> None:
        self.root = Path(root).resolve()

    # ------------------------------------------------------------------ leitura
    def files(self) -> list[str]:
        out: list[str] = []
        for name in sorted(ALLOWED_ROOT_FILES):
            if (self.root / name).is_file():
                out.append(name)
        for d in ALLOWED_DIRS:
            base = self.root / d
            if not base.is_dir():
                continue
            for p in sorted(base.rglob("*")):
                if not p.is_file() or p.is_symlink():
                    continue
                rel = p.relative_to(self.root).as_posix()
                if any(part in SKIP_PARTS or part.endswith(".egg-info") for part in rel.split("/")):
                    continue
                if p.suffix.lower() not in TEXT_EXT or p.name.startswith(".") or p.name.endswith((".pyc", ".onnx")):
                    continue
                try:
                    if p.stat().st_size > MAX_FILE_BYTES:
                        continue
                except OSError:
                    continue
                out.append(rel)
        return out

    def exists(self, rel: str) -> bool:
        return (self.root / rel).is_file()

    def read(self, rel: str) -> str | None:
        """Conteúdo cru (para aplicar edições). None se não existir ou não for texto."""
        p = self.root / rel
        try:
            if not p.is_file() or p.stat().st_size > MAX_FILE_BYTES * 2:
                return None
            return p.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None

    def read_for_model(self, rel: str) -> str | None:
        text = self.read(rel)
        return None if text is None else redact(text)

    def hashes(self, rels: list[str]) -> dict[str, str | None]:
        return {r: sha256(self.read(r)) for r in rels}

    # ------------------------------------------------------------------ mapa
    def repo_map(self, max_chars: int = 60_000) -> str:
        """Visão compacta do projeto: cada arquivo com suas classes/funções (Python via ast, JS via regex)."""
        chunks: list[str] = []
        total = 0
        for rel in self.files():
            text = self.read(rel) or ""
            n_lines = text.count("\n") + 1 if text else 0
            head = f"{rel} ({n_lines} linhas)"
            detail = ""
            if rel.endswith(".py"):
                detail = _py_outline(text)
            elif rel.endswith((".js", ".mjs")):
                names = re.findall(r"^\s*(?:async\s+)?function\s+([A-Za-z0-9_$]+)\s*\(|^\s*(?:const|let)\s+([A-Za-z0-9_$]+)\s*=\s*(?:async\s*)?\(", text, re.M)
                fn = [a or b for a, b in names][:60]
                detail = ("  funções: " + ", ".join(fn)) if fn else ""
            block = head + ("\n" + detail if detail else "")
            if total + len(block) > max_chars:
                chunks.append(f"… (+{len(self.files()) - len(chunks)} arquivos omitidos)")
                break
            chunks.append(block)
            total += len(block) + 1
        return "\n".join(chunks)

    # ------------------------------------------------------------------ busca
    def search(self, query: str, *, limit: int = 8) -> list[tuple[str, int]]:
        """Arquivos que mais mencionam as palavras da intenção (palavras ≥ 4 letras, sem as comuns)."""
        words = {w.lower() for w in re.findall(r"[A-Za-zÀ-ÿ_][A-Za-zÀ-ÿ0-9_]{3,}", query)} - _STOPWORDS
        if not words:
            return []
        scores: list[tuple[str, int]] = []
        pats = [re.compile(re.escape(w), re.I) for w in sorted(words)][:24]
        for rel in self.files():
            if rel.endswith(".md") and rel not in ("README.md", "ARCHITECTURE.md"):
                continue
            text = self.read(rel) or ""
            score = 0
            for p in pats:
                hits = len(p.findall(text))
                if hits:
                    score += 3 + min(hits, 12)
                if p.search(rel):
                    score += 10
            if score:
                scores.append((rel, score))
        scores.sort(key=lambda x: (-x[1], x[0]))
        return scores[:limit]

    def files_from_traceback(self, text: str) -> list[str]:
        out: list[str] = []
        for m in re.finditer(r'File "([^"]+)", line \d+', text or ""):
            raw = m.group(1)
            p = Path(raw)
            rel: str | None = None
            try:
                rel = p.resolve().relative_to(self.root).as_posix() if p.is_absolute() else Path(raw).as_posix()
            except ValueError:
                idx = raw.replace("\\", "/").rfind("/brain/")
                rel = raw.replace("\\", "/")[idx + 1:] if idx >= 0 else None
            if rel and rel not in out and self.exists(rel) and check_path(rel) is None:
                out.append(rel)
        return out


def _py_outline(text: str) -> str:
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:
        return f"  (erro de sintaxe na linha {exc.lineno})"
    doc = ast.get_docstring(tree)
    lines: list[str] = []
    if doc:
        lines.append("  » " + doc.strip().splitlines()[0][:140])
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            methods = [n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
            shown = ", ".join(methods[:28]) + (" …" if len(methods) > 28 else "")
            lines.append(f"  class {node.name}: {shown}")
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = [a.arg for a in node.args.args][:6]
            lines.append(f"  def {node.name}({', '.join(args)})")
    return "\n".join(lines)
