"""Formato da proposta do modelo, aplicação das edições em memória, diff e análise de risco (protegido).

Formato (JSON) que o modelo devolve:

    {"resumo": "...", "motivo": "...", "risco": "baixo|medio|alto",
     "arquivos": [
        {"caminho": "brain/x.py", "acao": "editar", "trechos": [{"procurar": "<texto exato>", "substituir": "<novo>"}]},
        {"caminho": "brain/novo.py", "acao": "criar", "conteudo": "..."},
        {"caminho": "brain/y.py", "acao": "reescrever", "conteudo": "..."},
        {"caminho": "brain/velho.py", "acao": "apagar"}],
     "testes": "como a mudança foi/será verificada", "notas_para_o_dono": "..."}

Cada `procurar` precisa aparecer exatamente uma vez no arquivo (depois das edições anteriores do mesmo arquivo).
Se o texto exato não existir, tenta de novo ignorando espaços no fim das linhas e depois a indentação
(reindentando o `substituir`) — sempre exigindo um único lugar.
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from .repo import check_path, is_sensitive

ACTIONS = {"editar": "edit", "edit": "edit", "criar": "create", "create": "create", "reescrever": "rewrite",
           "rewrite": "rewrite", "substituir": "rewrite", "apagar": "delete", "delete": "delete", "remover": "delete"}
RISK_ORDER = {"baixo": 0, "medio": 1, "médio": 1, "alto": 2}
MAX_FILES_DEFAULT = 12
MAX_FILE_BYTES = 200_000


class EditError(ValueError):
    def __init__(self, errors: list[str]) -> None:
        super().__init__("; ".join(errors))
        self.errors = errors


@dataclass
class Snippet:
    search: str
    replace: str


@dataclass
class FileEdit:
    path: str
    action: str  # edit | create | rewrite | delete
    snippets: list[Snippet] = field(default_factory=list)
    content: str | None = None

    def to_dict(self) -> dict:
        d: dict = {"caminho": self.path, "acao": {"edit": "editar", "create": "criar", "rewrite": "reescrever", "delete": "apagar"}[self.action]}
        if self.snippets:
            d["trechos"] = [{"procurar": s.search, "substituir": s.replace} for s in self.snippets]
        if self.content is not None:
            d["conteudo"] = self.content
        return d


@dataclass
class Proposal:
    summary: str
    rationale: str
    risk: str
    files: list[FileEdit]
    test_plan: str = ""
    notes: str = ""
    decline: bool = False  # o modelo concluiu que não deve/precisa mudar nada

    def to_dict(self) -> dict:
        return {"resumo": self.summary, "motivo": self.rationale, "risco": self.risk, "arquivos": [f.to_dict() for f in self.files],
                "testes": self.test_plan, "notas_para_o_dono": self.notes}


def _s(v) -> str:
    return v if isinstance(v, str) else ("" if v is None else str(v))


def parse_proposal(data: dict | None, *, max_files: int = MAX_FILES_DEFAULT) -> Proposal:
    if not isinstance(data, dict):
        raise EditError(["a resposta não é um objeto JSON no formato pedido"])
    errors: list[str] = []
    risk = _s(data.get("risco") or data.get("risk") or "medio").lower().replace("é", "e")
    if risk not in ("baixo", "medio", "alto"):
        risk = "medio"
    raw_files = data.get("arquivos", data.get("files", []))
    if not isinstance(raw_files, list):
        raise EditError(["'arquivos' precisa ser uma lista"])
    files: list[FileEdit] = []
    seen: set[str] = set()
    for i, f in enumerate(raw_files):
        if not isinstance(f, dict):
            errors.append(f"arquivos[{i}] não é um objeto")
            continue
        path = _s(f.get("caminho") or f.get("path")).strip()
        action = ACTIONS.get(_s(f.get("acao") or f.get("action") or "editar").lower().strip())
        if action is None:
            errors.append(f"{path or f'arquivos[{i}]'}: ação desconhecida {f.get('acao')!r} (use editar, criar, reescrever ou apagar)")
            continue
        bad = check_path(path)
        if bad:
            errors.append(bad)
            continue
        if path in seen:
            errors.append(f"{path}: aparece duas vezes na lista — junte todos os trechos do arquivo num item só")
            continue
        seen.add(path)
        fe = FileEdit(path=path, action=action)
        if action == "edit":
            trechos = f.get("trechos", f.get("edits", []))
            if not isinstance(trechos, list) or not trechos:
                errors.append(f"{path}: 'editar' precisa de 'trechos' com 'procurar' e 'substituir'")
                continue
            for j, t in enumerate(trechos):
                if not isinstance(t, dict) or not _s(t.get("procurar", t.get("search"))):
                    errors.append(f"{path}: trechos[{j}] sem 'procurar'")
                    continue
                fe.snippets.append(Snippet(_s(t.get("procurar", t.get("search"))), _s(t.get("substituir", t.get("replace")))))
        elif action in ("create", "rewrite"):
            content = f.get("conteudo", f.get("content"))
            if not isinstance(content, str):
                errors.append(f"{path}: '{f.get('acao')}' precisa de 'conteudo' com o arquivo inteiro")
                continue
            if len(content.encode("utf-8")) > MAX_FILE_BYTES:
                errors.append(f"{path}: conteúdo grande demais (máx. {MAX_FILE_BYTES // 1000} KB)")
                continue
            fe.content = content
        files.append(fe)
    if len(files) > max_files:
        errors.append(f"mudança grande demais: {len(files)} arquivos (máx. {max_files}); foque no essencial")
    if errors:
        raise EditError(errors)
    return Proposal(summary=_s(data.get("resumo") or data.get("summary")).strip()[:600] or "(sem resumo)",
                    rationale=_s(data.get("motivo") or data.get("rationale")).strip()[:4000], risk=risk, files=files,
                    test_plan=_s(data.get("testes") or data.get("tests")).strip()[:3000],
                    notes=_s(data.get("notas_para_o_dono") or data.get("notes")).strip()[:3000], decline=not files)


# ---------------------------------------------------------------------------- aplicação em memória
FUZZY_APPLY = 0.96  # trecho com pelo menos isso de semelhança, e único, é aplicado (com aviso no painel)
FUZZY_RIVAL = 0.85  # …desde que nenhum outro lugar do arquivo chegue perto disso
_MASK_RE = re.compile(r"sk-\*\*\*|\*\*\*")


def _reindent(block: list[str], file_lines: list[str], search_lines: list[str]) -> list[str]:
    """Reindenta o substituto pela diferença de indentação entre a 1ª linha não vazia do arquivo e a do trecho."""
    first_file = next((ln for ln in file_lines if ln.strip()), "")
    first_search = next((ln for ln in search_lines if ln.strip()), "")
    delta = len(first_file) - len(first_file.lstrip()) - (len(first_search) - len(first_search.lstrip()))
    if delta > 0:
        return [(" " * delta + ln) if ln.strip() else ln for ln in block]
    if delta < 0:
        return [ln[min(-delta, len(ln) - len(ln.lstrip())):] for ln in block]
    return block


def _closest(lines: list[str], s_lines: list[str], *, floor: float = 0.5) -> list[tuple[float, int, int]]:
    """Janelas do arquivo mais parecidas com o trecho (ignorando indentação): [(semelhança, início, tamanho)], melhor primeiro."""
    target = "\n".join(x.strip() for x in s_lines)
    if not target.strip():
        return []
    n = len(s_lines)
    found: list[tuple[float, int, int]] = []
    for size in sorted({max(1, n - 1), n, n + 1}):
        for i in range(0, max(0, len(lines) - size + 1)):
            cand = "\n".join(x.strip() for x in lines[i:i + size])
            sm = difflib.SequenceMatcher(None, target, cand, autojunk=False)
            if sm.real_quick_ratio() < floor or sm.quick_ratio() < floor:
                continue
            r = sm.ratio()
            if r >= floor:
                found.append((r, i, size))
    found.sort(key=lambda x: (-x[0], x[1]))
    return found


def _unmasked_match(text: str, search: str, replace: str) -> str | None:
    """O modelo viu chaves mascaradas (`sk-***`): casa o trecho com a chave original e a preserva no substituto."""
    parts: list[str] = []
    pos = 0
    for m in _MASK_RE.finditer(search):
        parts.append(re.escape(search[pos:m.start()]))
        parts.append(r"(sk-[A-Za-z0-9_\-]{16,})" if m.group() == "sk-***" else r"([A-Za-z0-9_\-\.=]{12,})")
        pos = m.end()
    parts.append(re.escape(search[pos:]))
    hits = list(re.finditer("".join(parts), text))
    if len(hits) != 1:
        return None
    originals = list(hits[0].groups())
    out = _MASK_RE.sub(lambda _m: originals.pop(0) if originals else _m.group(), replace)
    return text[:hits[0].start()] + out + text[hits[0].end():]


def _replace_once(text: str, search: str, replace: str) -> tuple[str | None, str | None, str | None]:
    """(novo_texto, None, nota) ou (None, motivo, None). Exato → espaços no fim → indentação → chave mascarada →
    semelhança alta e única. Quando não acha, o motivo traz o trecho mais parecido do arquivo (para o modelo corrigir)."""
    n = text.count(search)
    if n == 1:
        return text.replace(search, replace, 1), None, None
    if n > 1:
        return None, f"aparece {n} vezes; inclua mais linhas de contexto para ficar único", None
    lines = text.split("\n")
    s_lines = search.strip("\n").split("\n")
    r_lines = replace.strip("\n").split("\n") if replace.strip("\n") else []
    for mode in ("rstrip", "strip"):
        norm = (lambda x: x.rstrip()) if mode == "rstrip" else (lambda x: x.strip())
        target = [norm(x) for x in s_lines]
        if not any(target):
            break
        hits = [i for i in range(len(lines) - len(target) + 1) if [norm(x) for x in lines[i:i + len(target)]] == target]
        if len(hits) == 1:
            i = hits[0]
            new_block = _reindent(r_lines, lines[i:i + len(target)], s_lines) if mode == "strip" else r_lines
            return "\n".join(lines[:i] + new_block + lines[i + len(target):]), None, None
        if len(hits) > 1:
            return None, f"aparece {len(hits)} vezes (ignorando espaços); inclua mais contexto", None
    if "***" in search:
        unmasked = _unmasked_match(text, search, replace)
        if unmasked is not None:
            return unmasked, None, None
    near = _closest(lines, s_lines)
    if near:
        best, i, size = near[0]
        rival = next((r for r, j, _sz in near[1:] if abs(j - i) > size), 0.0)
        if best >= FUZZY_APPLY and rival < FUZZY_RIVAL and len([x for x in s_lines if x.strip()]) >= 2:
            new_block = _reindent(r_lines, lines[i:i + size], s_lines)
            note = f"trecho aplicado por semelhança ({best:.0%}) nas linhas {i + 1}–{i + size}"
            return "\n".join(lines[:i] + new_block + lines[i + size:]), None, note
        shown = lines[i:i + min(size, 30)]
        hint = (f"não encontrado exatamente. O mais parecido ({best:.0%} igual) está nas linhas {i + 1}–{i + size} e é, "
                "caractere por caractere:\n```\n" + "\n".join(shown) + "\n```")
        return None, hint, None
    return None, "não encontrado no arquivo (nada parecido; confira o caminho do arquivo e copie o trecho exatamente como está)", None


def apply_changes(proposal: Proposal, read: Callable[[str], str | None], notes: list[dict] | None = None) -> dict[str, tuple[str | None, str | None]]:
    """Calcula {caminho: (texto_antigo|None, texto_novo|None)}; None novo = apagar. Levanta EditError com TODOS os problemas
    (de todos os trechos de todos os arquivos, para o modelo corrigir de uma vez). `notes` recebe os trechos aplicados por semelhança."""
    errors: list[str] = []
    changes: dict[str, tuple[str | None, str | None]] = {}
    for fe in proposal.files:
        old = read(fe.path)
        if fe.action == "create":
            if old is not None:
                errors.append(f"{fe.path}: já existe — use 'editar' com trechos (ou 'reescrever' com o arquivo inteiro)")
                continue
            changes[fe.path] = (None, fe.content or "")
        elif fe.action == "rewrite":
            if old is None:
                errors.append(f"{fe.path}: não existe — use 'criar'")
                continue
            changes[fe.path] = (old, fe.content or "")
        elif fe.action == "delete":
            if old is None:
                errors.append(f"{fe.path}: não existe para apagar")
                continue
            changes[fe.path] = (old, None)
        else:
            if old is None:
                errors.append(f"{fe.path}: não existe — use 'criar' com o conteúdo inteiro")
                continue
            text = old
            ok = True
            for j, sn in enumerate(fe.snippets):
                new, why, note = _replace_once(text, sn.search, sn.replace)
                if new is None:
                    preview = sn.search.strip().splitlines()[0][:90] if sn.search.strip() else ""
                    errors.append(f"{fe.path}: trechos[{j}] ({preview!r}…) {why}")
                    ok = False
                    continue  # avalia os outros trechos também: o modelo recebe todos os problemas de uma vez
                if note and notes is not None:
                    notes.append({"level": "baixo", "file": fe.path, "line": None, "label": note, "text": sn.search.strip().splitlines()[0][:120]})
                text = new
            if ok:
                if text == old:
                    errors.append(f"{fe.path}: as edições não mudam nada")
                    continue
                if len(text.encode("utf-8")) > MAX_FILE_BYTES * 2:
                    errors.append(f"{fe.path}: arquivo final grande demais")
                    continue
                changes[fe.path] = (old, text)
    if errors:
        raise EditError(errors)
    return changes


def unified_diff(changes: dict[str, tuple[str | None, str | None]]) -> str:
    out: list[str] = []
    for path in sorted(changes):
        old, new = changes[path]
        a = (old or "").splitlines(keepends=True)
        b = (new or "").splitlines(keepends=True)
        if a and not a[-1].endswith("\n"):
            a[-1] += "\n"
        if b and not b[-1].endswith("\n"):
            b[-1] += "\n"
        out.extend(difflib.unified_diff(a, b, fromfile="/dev/null" if old is None else f"a/{path}",
                                        tofile="/dev/null" if new is None else f"b/{path}", n=3))
    return "".join(out)


def file_stats(changes: dict[str, tuple[str | None, str | None]]) -> list[dict]:
    stats = []
    for path in sorted(changes):
        old, new = changes[path]
        add = rem = 0
        for ln in difflib.unified_diff((old or "").splitlines(), (new or "").splitlines(), lineterm="", n=0):
            if ln.startswith("+") and not ln.startswith("+++"):
                add += 1
            elif ln.startswith("-") and not ln.startswith("---"):
                rem += 1
        stats.append({"path": path, "action": "criar" if old is None else ("apagar" if new is None else "editar"), "added": add,
                      "removed": rem, "sensitive": is_sensitive(path)})
    return stats


# ---------------------------------------------------------------------------- riscos
# (rótulo, nível, regex) aplicados só às linhas ADICIONADAS
_RISKY: tuple[tuple[str, str, re.Pattern], ...] = tuple((label, level, re.compile(rx)) for label, level, rx in (
    ("executa comandos do sistema", "alto", r"\bos\.(system|popen|exec[lv]p?e?|spawn\w*)\s*\(|\bsubprocess\b|\bpty\.spawn"),
    ("apaga arquivos/pastas", "alto", r"\bshutil\.rmtree\b|\bos\.(remove|unlink|rmdir|removedirs)\s*\(|\.unlink\s*\(|\.rmdir\s*\(|\brm\s+-[rf]"),
    ("executa código dinâmico", "alto", r"(?<![\w.])(eval|exec)\s*\(|__import__\s*\(|\bcompile\s*\([^)]*['\"]exec['\"]|\bimportlib\.import_module\b"),
    ("acesso à rede", "alto", r"\b(requests|httpx|urllib|aiohttp|socket|websockets?|http\.client|ftplib|smtplib|paramiko)\b"),
    ("lê segredos/variáveis de ambiente", "alto", r"\.env\b(?!\.example)|OPENAI_API_KEY|api[_-]?key|\bos\.environ\b|\bgetenv\s*\("),
    ("desserialização insegura", "alto", r"\bpickle\.loads?\b|\bmarshal\.loads?\b|\byaml\.load\s*\((?![^)]*SafeLoader)"),
    ("código nativo", "alto", r"\bctypes\b|\bcffi\b"),
    ("encerra o processo", "medio", r"\bsys\.exit\s*\(|\bos\._exit\s*\(|\bos\.kill\s*\(|\bsignal\.(SIGKILL|SIGTERM)\b"),
    ("permissões de arquivo", "medio", r"\bos\.chmod\b|\bchmod\s+[0-7+]"),
    ("escreve fora do projeto", "medio", r"(?<![\w.])open\s*\([^)]*['\"]\s*/(?:etc|usr|bin|System|Library)/|expanduser\s*\(\s*['\"]~"),
    ("muda o banco de memória diretamente", "medio", r"\bDROP\s+TABLE\b|\bDELETE\s+FROM\b(?![^\n]*WHERE)"),
))


def scan_risks(changes: dict[str, tuple[str | None, str | None]]) -> list[dict]:
    warnings: list[dict] = []
    for path in sorted(changes):
        old, new = changes[path]
        if new is None:
            warnings.append({"level": "medio", "file": path, "line": None, "label": "apaga um arquivo do projeto", "text": ""})
            continue
        if is_sensitive(path):
            warnings.append({"level": "alto", "file": path, "line": None,
                             "label": "mexe numa parte sensível (pipeline de código, guardas, painel, dependências ou scripts)", "text": ""})
        if path.startswith("tests/"):
            continue  # testes podem usar subprocess/tmp à vontade; rodam só no sandbox
        old_lines = set((old or "").splitlines())
        for no, line in enumerate(new.splitlines(), 1):
            if line in old_lines:
                continue
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            for label, level, rx in _RISKY:
                if rx.search(line):
                    warnings.append({"level": level, "file": path, "line": no, "label": label, "text": stripped[:160]})
    return warnings


def effective_risk(declared: str, warnings: list[dict]) -> str:
    level = RISK_ORDER.get(declared, 1)
    for w in warnings:
        level = max(level, RISK_ORDER.get(w.get("level", "baixo"), 0))
    return {0: "baixo", 1: "medio", 2: "alto"}[level]


def blocks_sandbox(warnings: list[dict]) -> list[dict]:
    """Avisos que impedem rodar os testes sozinho (código novo que executa comandos, apaga, usa rede ou lê segredos):
    o dono precisa autorizar a validação no painel."""
    gate = {"executa comandos do sistema", "apaga arquivos/pastas", "executa código dinâmico", "acesso à rede",
            "lê segredos/variáveis de ambiente", "desserialização insegura", "código nativo"}
    return [w for w in warnings if w["label"] in gate and w.get("line") is not None]
