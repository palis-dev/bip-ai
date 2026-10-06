"""O pipeline: intenção → contexto → proposta → aplicação em memória → riscos → sandbox → (correções) → pronta.

    contexto   o modelo vê o mapa do projeto (classes/funções de cada arquivo) e escolhe o que precisa ler inteiro;
               arquivos do traceback (erros) e da busca por palavras entram junto
    proposta   o modelo recebe os arquivos inteiros + a arquitetura + as regras e devolve as edições em JSON
    aplicação  as edições são aplicadas em memória (cada trecho precisa casar exatamente um lugar)
    riscos     linhas novas que executam comandos, usam rede, apagam arquivos, leem segredos… sobem o risco;
               algumas bloqueiam a validação automática até o dono autorizar
    sandbox    compila e roda a suíte de testes numa cópia isolada do projeto
    correção   se a aplicação ou os testes falharem, o modelo recebe o erro e corrige (até N rodadas)
"""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field

from .edits import (EditError, Proposal, apply_changes, blocks_sandbox, effective_risk, file_stats, parse_proposal, scan_risks,
                    unified_diff)
from .llm import Cancelled, CodeModelError, CodeReply
from .repo import PROTECTED, RepoView, redact, sha256
from .sandbox import Validation, validate

FORMAT = """{
  "resumo": "uma frase: o que muda",
  "motivo": "por que essa mudança resolve a intenção (e o que você verificou no código)",
  "risco": "baixo | medio | alto",
  "arquivos": [
    {"caminho": "brain/exemplo.py", "acao": "editar",
     "trechos": [{"procurar": "texto EXATO que existe hoje no arquivo (2-3 linhas de contexto)", "substituir": "texto novo"}]},
    {"caminho": "tests/test_exemplo.py", "acao": "criar", "conteudo": "arquivo inteiro"},
    {"caminho": "brain/pequeno.py", "acao": "reescrever", "conteudo": "arquivo inteiro (só para arquivos pequenos)"},
    {"caminho": "brain/obsoleto.py", "acao": "apagar"}
  ],
  "testes": "quais testes cobrem a mudança e o que eles verificam",
  "notas_para_o_dono": "o que o dono deve saber/testar à mão depois de aplicar (curto)"
}"""


def system_prompt(robot: str, max_files: int) -> str:
    protected = ", ".join(sorted(PROTECTED))
    return f"""Você é o engenheiro de software do próprio {robot}, um robozinho de estimação. O cérebro do {robot} é Python 3.10+
(roda num Mac e depois num Raspberry Pi): modelo local Qwen via Ollama, memória em grafo + sqlite-vec, roteador
(local / local pensando / nuvem), simulador com câmera (visão contínua), voz (OpenAI Realtime ou local), janela com
rosto e corpo (servos de um módulo ESP8266, emulado), um event loop com prioridades e um painel web FastAPI.

O próprio {robot} levantou uma intenção de mudança no código dele. Você analisa o repositório e propõe a mudança.
O dono revisa o diff no painel e decide; se aprovar, o {robot} aplica e reinicia (com rollback automático se não subir).

Regras:
- Responda SEMPRE com um único objeto JSON válido, sem nenhum texto fora dele.
- Mudança mínima, focada e completa: resolva a intenção sem refatorações paralelas nem mudanças cosméticas.
- Siga o estilo do projeto: `from __future__ import annotations`, nomes, comentários e mensagens em português,
  type hints, funções pequenas. Não adicione dependências novas (se for inevitável, explique em notas_para_o_dono).
- Nunca edite estes arquivos protegidos: {protected}. Nunca leia nem escreva .env, data/, chaves ou segredos.
- Não adicione chamadas de rede, subprocess, eval/exec, pickle ou exclusão de arquivos a menos que a intenção exija
  (isso sobe o risco e bloqueia a validação automática até o dono autorizar).
- Concorrência: `agent.lock` (RLock) NUNCA pode ficar preso durante chamadas ao modelo ou durante a fala; chamadas ao
  modelo local passam pelo event loop (brain/core/scheduler.py). Não bloqueie a thread principal da janela.
- Inclua ou ajuste testes em tests/ (pytest, sem rede e sem modelos reais — use os fakes de tests/conftest.py e brain/cli.py).
- Edições em arquivos existentes: use "editar" com "trechos". Cada "procurar" deve ser copiado CARACTERE POR CARACTERE
  do conteúdo mostrado (mesma indentação, mesmas aspas, mesmos comentários; nunca resuma, reformate ou "melhore" o
  procurar) e aparecer uma única vez no arquivo. Use trechos CURTOS (3–10 linhas, só o necessário para ser único);
  prefira vários trechos curtos a um longo. Junte todos os trechos de um arquivo num só item. "reescrever" só para
  arquivos pequenos; arquivos novos: "criar" com o conteúdo inteiro.
- No máximo {max_files} arquivos por proposta.
- Se a intenção não fizer sentido, for perigosa, ou o código já fizer isso, devolva "arquivos": [] e explique em "motivo".

Formato da resposta (JSON):
{FORMAT}"""


PLAN_SYSTEM = """Você é o engenheiro de software do próprio {robot}. Antes de propor uma mudança, escolha quais arquivos do
projeto você precisa ler por inteiro. Responda SOMENTE com JSON:
{{"entendimento": "o que precisa mudar, em 2-4 frases, citando módulos/funções do mapa",
  "arquivos": ["caminho/relativo.py", "..."]}}
Escolha no máximo {n} arquivos: os que provavelmente serão editados, os que eles usam diretamente e os testes relacionados."""


@dataclass
class PipelineConfig:
    robot_name: str = "Bip"
    effort: str = "high"
    plan_effort: str = "medium"
    repair_rounds: int = 2
    max_files: int = 12
    context_files: int = 14
    context_chars: int = 600_000
    run_tests: bool = True
    test_timeout_s: float = 420.0
    price_in: float = 2.0
    price_out: float = 10.0
    max_output_tokens: int = 64_000


@dataclass
class PipelineResult:
    status: str  # pronta | com_falhas | bloqueada | sem_mudanca | erro | cancelada
    summary: str = ""
    rationale: str = ""
    risk: str = "medio"
    notes: str = ""
    test_plan: str = ""
    edits: dict | None = None
    base_hashes: dict = field(default_factory=dict)
    diff: str = ""
    files: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    validation: dict | None = None
    rounds: int = 0
    usage: dict = field(default_factory=dict)
    error: str | None = None
    understanding: str = ""
    context_files: list = field(default_factory=list)

    def fields(self) -> dict:
        return {"status": self.status, "summary": self.summary, "rationale": self.rationale, "risk": self.risk, "notes": self.notes,
                "test_plan": self.test_plan, "edits": self.edits, "base_hashes": self.base_hashes, "diff": self.diff, "files": self.files,
                "warnings": self.warnings, "validation": self.validation, "rounds": self.rounds, "usage": self.usage, "error": self.error}


Emit = Callable[[str, str, str], None]  # (etapa, mensagem, nível)


class Pipeline:
    def __init__(self, repo: RepoView, model, config: PipelineConfig | None = None, *, emit: Emit | None = None,
                 test_cmd: list[str] | None = None) -> None:
        self.repo = repo
        self.model = model
        self.cfg = config or PipelineConfig()
        self.emit: Emit = emit or (lambda _s, _m, _l: None)
        self.test_cmd = test_cmd
        self._usage = {"input_tokens": 0, "output_tokens": 0, "reasoning_tokens": 0, "cached_tokens": 0, "calls": 0, "latency_s": 0.0}

    # ------------------------------------------------------------------ util
    def _check(self, cancel_event: threading.Event | None) -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise Cancelled("análise cancelada")

    def _call(self, messages: list[dict], *, effort: str, cancel_event: threading.Event | None) -> CodeReply:
        reply = self.model.complete(messages, effort=effort, max_output_tokens=self.cfg.max_output_tokens, cancel_event=cancel_event)
        u = self._usage
        u["input_tokens"] += reply.input_tokens
        u["output_tokens"] += reply.output_tokens
        u["reasoning_tokens"] += reply.reasoning_tokens
        u["cached_tokens"] += reply.cached_tokens
        u["calls"] += 1
        u["latency_s"] = round(u["latency_s"] + reply.latency_s, 1)
        return reply

    def usage(self) -> dict:
        u = dict(self._usage)
        u["model"] = getattr(self.model, "name", "?")
        u["cost_usd"] = round(u["input_tokens"] * self.cfg.price_in / 1e6 + u["output_tokens"] * self.cfg.price_out / 1e6, 4)
        return u

    @staticmethod
    def intent_block(intent: dict) -> str:
        kind = {"corrigir": "corrigir um problema", "feature": "criar uma feature nova", "melhoria": "melhorar algo que já existe"}.get(
            intent.get("kind", ""), intent.get("kind", ""))
        lines = [f"## Intenção #{intent.get('id')} — {kind} (origem: {intent.get('source', '?')})",
                 f"Título: {intent.get('title', '').strip()}"]
        if intent.get("description"):
            lines.append(f"Descrição: {intent['description'].strip()}")
        ev = intent.get("evidence") or {}
        if ev:
            if ev.get("traceback"):
                lines.append("Erro observado pelo Bip (traceback):\n```\n" + redact(str(ev["traceback"]))[-8000:] + "\n```")
            extra = {k: v for k, v in ev.items() if k != "traceback"}
            if extra:
                lines.append("Evidências: " + redact(json.dumps(extra, ensure_ascii=False, default=str))[:3000])
        return "\n".join(lines)

    # ------------------------------------------------------------------ etapas
    def gather(self, intent: dict, *, cancel_event: threading.Event | None = None) -> tuple[list[str], str]:
        """Escolhe os arquivos de contexto (traceback + modelo + busca) → (arquivos, entendimento)."""
        all_files = set(self.repo.files())
        query = f"{intent.get('title', '')} {intent.get('description', '')}"
        tb = str((intent.get("evidence") or {}).get("traceback") or "")
        from_tb = self.repo.files_from_traceback(tb)
        hits = self.repo.search(query + " " + tb[-2000:], limit=10)
        self.emit("contexto", f"lendo o mapa do projeto ({len(all_files)} arquivos)", "info")
        repo_map = self.repo.repo_map()
        user = "\n\n".join([
            self.intent_block(intent),
            "## Mapa do repositório\n" + repo_map,
            "## Arquivos que parecem relacionados (busca por palavras e traceback)\n"
            + "\n".join(f"- {p}" for p in from_tb + [h for h, _ in hits if h not in from_tb]) if (from_tb or hits) else "",
            f"Escolha até {self.cfg.context_files} arquivos para ler por inteiro. Responda em JSON.",
        ])
        chosen: list[str] = []
        understanding = ""
        try:
            reply = self._call([{"role": "system", "content": PLAN_SYSTEM.format(robot=self.cfg.robot_name, n=self.cfg.context_files)},
                                {"role": "user", "content": user}], effort=self.cfg.plan_effort, cancel_event=cancel_event)
            data = reply.data or {}
            understanding = str(data.get("entendimento") or "")[:2000]
            for p in data.get("arquivos") or []:
                p = str(p).strip().lstrip("./")
                if p in all_files and p not in chosen:
                    chosen.append(p)
        except CodeModelError as exc:  # o planejamento é um atalho: sem ele, a busca local decide
            self.emit("contexto", f"planejamento falhou ({exc}); usando a busca local", "aviso")
        ordered: list[str] = []
        for p in from_tb + chosen + [h for h, _ in hits]:
            if p not in ordered:
                ordered.append(p)
        # testes relacionados (tests/test_<módulo>.py)
        for p in list(ordered):
            if p.startswith("brain/") and p.endswith(".py"):
                t = f"tests/test_{p.rsplit('/', 1)[-1]}"
                if t in all_files and t not in ordered:
                    ordered.append(t)
        files = ordered[: self.cfg.context_files + 4]
        self.emit("contexto", "arquivos: " + ", ".join(files[:20]), "info")
        return files, understanding

    def context_block(self, files: list[str], *, exclude: set[str] | None = None) -> tuple[str, list[str]]:
        parts: list[str] = []
        used: list[str] = []
        budget = self.cfg.context_chars
        for rel in files:
            if exclude and rel in exclude:
                continue
            text = self.repo.read_for_model(rel)
            if text is None:
                continue
            lang = {"py": "python", "js": "javascript", "html": "html", "css": "css", "md": "markdown", "sh": "bash"}.get(rel.rsplit(".", 1)[-1], "")
            block = f"### {rel}\n```{lang}\n{text}\n```"
            if len(block) > budget:
                continue
            budget -= len(block)
            parts.append(block)
            used.append(rel)
        return "\n\n".join(parts), used

    def run(self, intent: dict, *, feedback: str | None = None, previous: dict | None = None,
            cancel_event: threading.Event | None = None) -> PipelineResult:
        try:
            return self._run(intent, feedback=feedback, previous=previous, cancel_event=cancel_event)
        except Cancelled:
            return PipelineResult(status="cancelada", error="análise cancelada", usage=self.usage())
        except CodeModelError as exc:
            self.emit("erro", str(exc), "erro")
            return PipelineResult(status="erro", error=str(exc), usage=self.usage())

    def _run(self, intent: dict, *, feedback: str | None, previous: dict | None, cancel_event: threading.Event | None) -> PipelineResult:
        self._check(cancel_event)
        files, understanding = self.gather(intent, cancel_event=cancel_event)
        if previous:  # regenerar: os arquivos que a proposta anterior tocava entram no contexto
            for f in (previous.get("files") or []):
                p = f.get("path") if isinstance(f, dict) else f
                if p and p not in files and self.repo.exists(p):
                    files.append(p)
        self._check(cancel_event)
        arch = self.repo.read_for_model("ARCHITECTURE.md") or ""
        ctx, used = self.context_block(files)
        sections = [self.intent_block(intent)]
        if understanding:
            sections.append("## Seu entendimento no planejamento\n" + understanding)
        if arch:
            sections.append("## Arquitetura (ARCHITECTURE.md)\n" + arch[:40_000])
        sections.append("## Mapa do repositório\n" + self.repo.repo_map(max_chars=40_000))
        sections.append("## Arquivos (conteúdo completo, como estão agora)\n" + ctx)
        if previous:
            sections.append("## Proposta anterior (o dono pediu outra versão)\n```json\n"
                            + json.dumps(previous.get("edits") or {}, ensure_ascii=False)[:60_000] + "\n```")
        if feedback:
            sections.append("## Pedido do dono para esta versão\n" + feedback.strip()[:4000])
        sections.append("Agora devolva a proposta no formato JSON pedido.")
        messages = [{"role": "system", "content": system_prompt(self.cfg.robot_name, self.cfg.max_files)},
                    {"role": "user", "content": "\n\n".join(sections)}]
        self.emit("proposta", f"o {getattr(self.model, 'name', 'modelo')} está analisando {len(used)} arquivos", "info")

        rounds = 0
        best: PipelineResult | None = None  # a melhor versão que chegou ao sandbox (para o dono decidir mesmo com falhas)
        last = PipelineResult(status="erro")
        last_problem = ""
        while True:
            self._check(cancel_event)
            reply = self._call(messages, effort=self.cfg.effort, cancel_event=cancel_event)
            rounds += 1
            messages.append({"role": "assistant", "content": reply.text[:200_000]})
            last = PipelineResult(status="erro", understanding=understanding, context_files=used)
            problem, extra_files = self._evaluate(reply, last, cancel_event)
            if problem is None:
                last.rounds, last.usage = rounds, self.usage()
                return last
            if last.status == "com_falhas":
                best = last
            last_problem = problem
            if rounds > self.cfg.repair_rounds:
                break
            head = [ln for ln in problem.splitlines() if ln.strip()][:2]
            self.emit("correção", f"rodada {rounds}: " + " ".join(head)[:260], "aviso")
            extra = ""
            if extra_files:
                block, _ = self.context_block(extra_files, exclude=set(used))
                if block:
                    extra = "\n\nArquivos que aparecem no erro e você ainda não tinha visto:\n" + block
            messages.append({"role": "user", "content": "A proposta acima não passou:\n" + problem[-14_000:] + extra
                             + "\n\nCorrija e devolva a proposta COMPLETA de novo (mesmo formato JSON, todos os arquivos; os trechos que "
                             "já se aplicavam, repita idênticos).\nLembre: o 'procurar' é aplicado no arquivo ORIGINAL mostrado antes, não "
                             "na sua versão anterior — quando houver 'o mais parecido é', copie exatamente aquele texto."})
        final = best or last
        if final.status != "com_falhas":
            final.status = "erro"
            final.error = final.error or last_problem[:4000]
        final.rounds, final.usage = rounds, self.usage()
        return final

    def _evaluate(self, reply: CodeReply, result: PipelineResult, cancel_event) -> tuple[str | None, list[str]]:
        """Avalia uma resposta do modelo; preenche `result`. Devolve (problema para a próxima rodada | None, arquivos extras)."""
        if reply.data is None:
            result.error = "o modelo não devolveu JSON válido"
            return "Sua resposta não era um JSON válido. Devolva só o objeto JSON.", []
        try:
            prop: Proposal = parse_proposal(reply.data, max_files=self.cfg.max_files)
        except EditError as exc:
            result.error = str(exc)
            return "Problemas no formato:\n- " + "\n- ".join(exc.errors), []
        result.summary, result.rationale, result.notes, result.test_plan = prop.summary, prop.rationale, prop.notes, prop.test_plan
        result.edits = prop.to_dict()
        if prop.decline:
            result.status = "sem_mudanca"
            result.risk = "baixo"
            result.error = None
            self.emit("proposta", "o modelo concluiu que não há o que mudar: " + (prop.rationale or prop.summary)[:300], "info")
            return None, []
        self.emit("aplicação", f"aplicando {len(prop.files)} arquivo(s) em memória", "info")
        fuzzy: list[dict] = []
        try:
            changes = apply_changes(prop, self.repo.read, notes=fuzzy)
        except EditError as exc:
            result.error = str(exc)
            # o registro guarda cada problema por inteiro (o painel mostra; o terminal só o primeiro)
            self.emit("aplicação", f"{len(exc.errors)} trecho(s) não se aplicam:\n- " + "\n- ".join(exc.errors)[:3800], "detalhe")
            missing = [e.split(":", 1)[0] for e in exc.errors]
            return "Algumas edições não se aplicam ao código atual:\n- " + "\n- ".join(exc.errors), [m for m in missing if self.repo.exists(m)]
        result.base_hashes = {rel: sha256(old) for rel, (old, _new) in changes.items()}
        result.diff = unified_diff(changes)
        result.files = file_stats(changes)
        result.warnings = scan_risks(changes) + fuzzy
        result.risk = effective_risk(prop.risk, result.warnings)
        gate = blocks_sandbox(result.warnings)
        if gate:
            result.status = "bloqueada"
            result.error = None
            result.validation = {"ok": False, "stage": "bloqueada", "summary": "código novo com operações sensíveis: o dono precisa autorizar os testes",
                                 "blocked_by": gate[:10]}
            self.emit("riscos", f"{len(gate)} operação(ões) sensível(is) — aguardando o dono autorizar a validação", "aviso")
            return None, []
        self.emit("sandbox", "validando numa cópia isolada do projeto", "info")
        val = validate(self.repo.root, changes, timeout_s=self.cfg.test_timeout_s, run_tests=self.cfg.run_tests, test_cmd=self.test_cmd,
                       cancel_event=cancel_event, progress=lambda m: self.emit("sandbox", m, "info"))
        if val.stage == "cancelada":
            raise Cancelled("análise cancelada")
        result.validation = val.to_dict()
        if val.ok:
            result.status, result.error = "pronta", None
            self.emit("pronta", f"validada: {val.summary}", "ok")
            return None, []
        result.status = "com_falhas"
        result.error = val.summary
        self.emit("sandbox", f"falhou: {val.summary}", "aviso")
        extra = []
        for m in re.finditer(r"((?:brain|tests)/[\w/]+\.py)", val.output_tail or ""):
            if m.group(1) not in extra and self.repo.exists(m.group(1)):
                extra.append(m.group(1))
        return val.feedback(), extra[:4]


def validate_proposal(repo: RepoView, proposal: dict, cfg: PipelineConfig, *, test_cmd: list[str] | None = None,
                      cancel_event: threading.Event | None = None, progress: Callable[[str], None] | None = None) -> Validation:
    """Valida uma proposta já gerada (ex.: o dono autorizou os testes de uma proposta bloqueada)."""
    prop = parse_proposal(proposal.get("edits") or {}, max_files=cfg.max_files)
    changes = apply_changes(prop, repo.read)
    return validate(repo.root, changes, timeout_s=cfg.test_timeout_s, run_tests=cfg.run_tests, test_cmd=test_cmd,
                    cancel_event=cancel_event, progress=progress)
