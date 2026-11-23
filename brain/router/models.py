"""Roteador de modelos: qualquer decisão do Bip escolhe, numa linha, em que modelo roda — e sobe para um maior quando precisa.

O roteador local/nuvem (`classifier.py`) decide o turno de CONVERSA. Este aqui serve a todo o resto (a busca com a câmera,
as descrições de câmera, o sono, a reflexão, a evolução…) e fica em `agent.models`:

    res = agent.models.chat("camera.achou", msgs, image=True, outside=limpas, verdict=lambda r: duvidoso(r))

`chat` escolhe o nível, chama, CAI para o seguinte quando um falha e SOBE uma vez para um nível maior quando `verdict(res)`
diz que a resposta não basta (é o `[[AJUDA]]` da conversa, generalizado). Quem só quer um cliente com a interface de sempre
usa `agent.models.client("sono")`: a decisão passa a ser contada e pode ser redirecionada sem mexer no código de quem chama.

Níveis (`TIERS`), do menor para o maior:
- `local`         o modelo local de sempre (Ollama, na faixa do modelo). É o piso de toda decisão.
- `local_grande`  um segundo modelo do Ollama (`ROBO_LOCAL_BIG_MODEL`, ex.: qwen3.5:9b): na mesma faixa, sai da memória depois de usar.
- `remoto`        o Qwen grande no Modal, do dono (`ROBO_REMOTE_*`) — só se já estiver acordado; daqui ninguém acorda a GPU.
- `nuvem`         a OpenAI registrada (`ROBO_CLOUD_MODEL`).

Rápido: `pick` não chama modelo, rede, disco nem calcula embedding. Lê meia dúzia de atributos em memória (perfil, remoto
acordado, clientes que existem, prioridade da thread) e consulta um dicionário; a mesma situação devolve o mesmo `Pick`.

O que pode sair do notebook é decidido AQUI, e quem chama não consegue pular:
- perfil no nível "só local" (`profile.allows_cloud` falso): nada sai, nem para o remoto nem para a nuvem;
- trabalho de fundo (thread em prioridade BACKGROUND: visão contínua, sono, evolução): só o `local`;
- a nuvem só recebe `outside` — mensagens que quem chama montou SEM nomes, memória ou presença. Sem `outside`, a nuvem nem entra;
- o remoto também só recebe `outside`, salvo nas decisões que o dono mandou para lá em `ROBO_MODEL_ROUTES` (aí vai o texto como
  a conversa já manda: o servidor é dele). Decisões trancadas (`Policy.home`: modo parental, os olhos do Bip) nem assim saem;
- imagem fora do notebook só com `ROBO_VISION_EGRESS` (`remoto`, `nuvem` ou os dois; vazio de fábrica) E com `outside`, e nunca
  maior que duas mensagens curtas (prompt fixo + pergunta + imagem). O roteador procura a imagem nas mensagens por conta própria:
  esquecer `image=True` não faz uma imagem sair;
- o roteador nunca acorda a GPU do Modal: só usa o remoto se ele respondeu há pouco, e uma falha aqui não dispara o boot;
- um nível de fora que falha duas vezes seguidas fica 30 s de fora (não se perde o prazo de cada chamada com um serviço caído).

A política por decisão está em `POLICY`; o dono troca no `.env`: `ROBO_MODEL_ROUTES="camera.achou=local>nuvem, camera.ver=nuvem|local_grande"`
(`decisão=primeiro|reserva>sobe1>sobe2`: os níveis ligados por `|` são tentados em ordem na 1ª chamada; os depois de `>` só
entram quando quem chama dá um veredito, como a busca com a câmera). A troca muda a preferência, nunca as regras acima.

    python -m brain.router.models        # mede o tempo de uma escolha neste computador
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

from brain.llm.client import ChatResult

log = logging.getLogger(__name__)

TIERS: tuple[str, ...] = ("local", "local_grande", "remoto", "nuvem")
OUTSIDE: frozenset[str] = frozenset({"remoto", "nuvem"})  # níveis fora do notebook
OUT_IMAGE_TIMEOUT_S = 15.0  # remoto/nuvem com imagem: a ferramenta de câmera tem 90 s no total, e ainda pode cair para o local (45 s)
BIG_TIMEOUT_S = 60.0  # o local maior paga o carregamento, mas segura a faixa (60 s + 25 s para devolver a memória < os 90 s que uma fala espera)
REMOTE_FRESH_S = 540.0  # o remoto só conta como acordado se respondeu há menos que isso (a GPU do Modal dorme sozinha)
BREAKER_FAILS = 2  # falhas seguidas de um nível de fora…
BREAKER_S = 30.0  # …e ele fica este tempo sem ser tentado
OUT_IMAGE_MAX_MESSAGES = 2  # uma imagem só sai em formato fechado: prompt fixo + (pergunta + imagem)
OUT_IMAGE_MAX_CHARS = 2000
MAX_CACHE = 512  # nomes de decisão são fixos no código; isto é só proteção contra um nome dinâmico

_scheduler = None  # brain.core.scheduler, importado no primeiro uso (o pacote brain.core importa o Agent, que importa este módulo)


def in_background() -> bool:
    """A thread atual está marcada como trabalho de fundo (visão contínua, sono, evolução)?"""
    global _scheduler
    if _scheduler is None:
        from brain.core import scheduler

        _scheduler = scheduler
    return _scheduler.current_priority() >= _scheduler.Priority.BACKGROUND


@dataclass(frozen=True, slots=True)
class Policy:
    """Política de uma decisão: níveis da 1ª chamada (em ordem; `local` é sempre o piso) e níveis para onde subir."""

    first: tuple[str, ...]
    up: tuple[str, ...] = ()
    home: bool = False  # trancada no notebook: nem `ROBO_MODEL_ROUTES` a manda para fora
    raw_remote: bool = False  # o remoto pode receber `messages` como vieram (só quando o dono põe a decisão lá)


HOME = Policy(("local",))  # decisões que levam a memória da família no prompt: ficam no notebook, salvo o dono mudar
LOCKED = Policy(("local",), home=True)  # transcrição de criança e os olhos do próprio Bip: nunca saem
POLICY: dict[str, Policy] = {
    # a busca com a câmera: o pequeno olha cada posição; se disse que achou (ou ficou em dúvida), um maior confere a mesma imagem
    "camera.achou": Policy(("local",), ("remoto", "nuvem", "local_grande")),
    # "tem alguém no quintal?": a pessoa está esperando — começa no maior que estiver liberado (que também é mais rápido)
    "camera.ver": Policy(("remoto", "nuvem", "local")),
    "sono": HOME, "reflexao": HOME, "evolucao": HOME, "painel.editar": HOME,
    "cena": LOCKED, "olhar": LOCKED, "parental": LOCKED,
}
DEFAULT = Policy(("local",), ("remoto", "nuvem", "local_grande"))  # qualquer decisão sem linha própria (para fora, só com `outside`)


@dataclass(frozen=True, slots=True)
class Pick:
    """O que `pick` decidiu: níveis a tentar agora (em ordem), níveis para onde subir, e o porquê numa frase."""

    decision: str
    tiers: tuple[str, ...]
    up: tuple[str, ...]
    why: str


def parse_routes(text: str | None) -> tuple[dict[str, Policy], list[str]]:
    """'camera.ver=nuvem|local_grande, camera.achou=local>nuvem' → ({decisão: Policy}, avisos do que não entendeu).
    `a|b` = tenta `a` e, se falhar, `b` (1ª chamada); `>c` = sobe para `c` quando quem chama reprova a resposta."""
    out: dict[str, Policy] = {}
    warnings: list[str] = []
    for item in (text or "").replace(";", ",").replace("\n", ",").split(","):
        name, eq, spec = item.strip().partition("=")
        name = name.strip()
        if not item.strip():
            continue
        head, *rest = spec.split(">")
        first = [t.strip().lower() for t in head.split("|") if t.strip()]
        up = [t.strip().lower() for t in rest if t.strip()]
        bad = [t for t in (*first, *up) if t not in TIERS]
        if not eq or not name or not first or bad:
            warnings.append(f"ROBO_MODEL_ROUTES: não entendi “{item.strip()}”" + (f" (nível desconhecido: {', '.join(bad)}; use {', '.join(TIERS)})" if bad else ""))
            continue
        first = list(dict.fromkeys(first))
        out[name] = Policy(tuple(first), tuple(t for t in dict.fromkeys(up) if t not in first), raw_remote=True)  # o dono pôs a decisão ali
    return out, warnings


def has_image(messages: Sequence[dict] | None) -> bool:
    """Alguma mensagem carrega imagem? (o roteador confere por conta própria, sem depender de quem chama avisar)"""
    for m in messages or ():
        content = m.get("content") if isinstance(m, dict) else None
        if isinstance(content, list) and any(isinstance(p, dict) and p.get("type") in ("image_url", "input_image", "image") for p in content):
            return True
    return False


def _never_connected(exc: BaseException) -> bool:
    """A falha foi antes de qualquer dado sair (não conectou)? Só então dá para afirmar que a imagem não foi enviada."""
    for e in (exc, exc.__cause__, exc.__context__):
        if e is not None and (isinstance(e, ConnectionError) or type(e).__name__ in ("ConnectError", "ConnectTimeout")):
            return True
    return False


def _fits_outside(outside: Sequence[dict]) -> bool:
    """Uma imagem só sai em formato fechado (prompt fixo + pergunta curta + imagem): o prompt inteiro da conversa não passa."""
    if len(outside) > OUT_IMAGE_MAX_MESSAGES:
        return False
    chars = 0
    for m in outside:
        content = m.get("content")
        parts = content if isinstance(content, list) else [{"type": "text", "text": str(content or "")}]
        chars += sum(len(str(p.get("text", ""))) for p in parts if isinstance(p, dict) and p.get("type") == "text")
    return chars <= OUT_IMAGE_MAX_CHARS


class RoutedChat:
    """Um `ChatClient` que roda por uma decisão do roteador de modelos (`agent.models.client("sono")`): mesma interface de
    sempre para quem recebe um `llm`, com contagem e a política da decisão. O resto (`calls`, `responder`…) vem do local."""

    def __init__(self, router: "ModelRouter", decision: str) -> None:
        self._router, self.decision = router, decision

    @property
    def name(self) -> str:
        return getattr(self._router.agent.local, "name", "local")

    @property
    def model(self) -> str:
        return getattr(self._router.agent.local, "model", self.name)

    @property
    def supports_tools(self) -> bool:
        return bool(getattr(self._router.agent.local, "supports_tools", False))

    def __getattr__(self, item):
        if item.startswith("_"):
            raise AttributeError(item)
        return getattr(self._router.agent.local, item)

    def chat(self, messages: Sequence[dict], **kw) -> ChatResult:
        return self._router.chat(self.decision, messages, **kw)


class ModelRouter:
    def __init__(self, agent) -> None:
        self.agent = agent  # os clientes são lidos na hora (attach_loop troca `agent.local` e `agent.big` pelos da faixa)
        self._lock = threading.Lock()
        self._cache: dict[tuple, Pick] = {}
        self._stats: dict[str, dict] = {}
        self._images_out: dict[str, int] = {}
        self._out_log: deque[dict] = deque(maxlen=50)  # as últimas imagens que saíram: {ts, decision, tier}
        self._blocked = 0  # imagens que iam sair fora do formato fechado e ficaram em casa
        self._fails: dict[str, int] = {}  # falhas seguidas por nível de fora
        self._down_until: dict[str, float] = {}  # disjuntor: nível de fora descansando até este instante
        self._clients: dict[str, RoutedChat] = {}
        self._cloud_twin: tuple | None = None
        self.on_image_out: Callable[[dict], None] | None = None  # o painel liga aqui para avisar ao vivo
        self.warnings: list[str] = []
        self.reload()

    # ------------------------------------------------------------------ configuração
    def reload(self) -> None:
        """Relê `model_routes` e `vision_egress` das Settings e esquece as escolhas guardadas."""
        s = self.agent.s
        routes, warnings = parse_routes(getattr(s, "model_routes", ""))
        egress = {t.strip().lower() for t in str(getattr(s, "vision_egress", "") or "").replace(";", ",").split(",") if t.strip()}
        bad = sorted(egress - OUTSIDE)
        if bad:
            warnings.append(f"ROBO_VISION_EGRESS: ignorei “{', '.join(bad)}” (use remoto, nuvem ou os dois)")
        for name in [n for n in routes if POLICY.get(n, DEFAULT).home]:  # decisão trancada: a rota do dono só vale dentro de casa
            inside = [t for t in (*routes[name].first, *routes[name].up) if t not in OUTSIDE]
            if len(inside) < len(routes[name].first) + len(routes[name].up):
                warnings.append(f"ROBO_MODEL_ROUTES: “{name}” nunca sai do notebook; ignorei os níveis de fora")
            if inside:
                routes[name] = Policy((inside[0],), tuple(inside[1:]), home=True)
            else:
                del routes[name]
        self._policy = {**POLICY, **routes}
        self._overrides = routes
        self._egress = frozenset(egress & OUTSIDE)
        if (getattr(s, "local_big_model", None) or "").strip() and self.agent.big is None:
            warnings.append(self._big_why())
        self.warnings = warnings
        self._cache = {}

    # ------------------------------------------------------------------ escolher (só memória)
    def pick(self, decision: str, *, image: bool = False, outside: bool = False, bigger: bool = False) -> Pick:
        """Em que níveis esta decisão roda agora. `outside`: quem chama tem mensagens que podem sair do notebook;
        `bigger`: já se sabe que precisa do modelo maior (começa pelos níveis de cima)."""
        a = self.agent
        key = (decision, image, outside, bigger, a.profile.allows_cloud, self._remote_up(), self._cloud_up(), a.big is not None, in_background())
        hit = self._cache.get(key)
        if hit is None:
            hit = self._resolve(*key)
            if len(self._cache) >= MAX_CACHE:
                self._cache = {}
            self._cache[key] = hit
        return hit

    def _remote_up(self) -> bool:
        """O remoto existe, respondeu há pouco e não está descansando por falhas (só memória e relógio)."""
        remote = self.agent.remote
        if remote is None or remote.state != "acordado":
            return False
        now = time.time()
        return now - (remote.last_ok or 0.0) < REMOTE_FRESH_S and now >= self._down_until.get("remoto", 0.0)

    def _cloud_up(self) -> bool:
        return self.agent.cloud is not None and time.time() >= self._down_until.get("nuvem", 0.0)

    def _resolve(self, decision: str, image: bool, outside: bool, bigger: bool, allows: bool, awake: bool, cloud: bool, big: bool,
                 background: bool) -> Pick:
        policy = self._policy.get(decision, DEFAULT)
        egress = self._egress
        why: list[str] = []

        def ok(tier: str) -> bool:
            if tier == "local":
                return True
            if background:
                return False
            if tier == "local_grande":
                return big
            if not allows or policy.home:
                return False
            if image:  # imagem fora do notebook: a chave do dono E uma versão que possa sair
                return outside and tier in egress and (awake if tier == "remoto" else cloud)
            if tier == "remoto":
                return awake and (outside or policy.raw_remote)
            return cloud and outside  # nuvem: só o que quem chama preparou para sair

        first = [t for t in policy.first if ok(t)]
        if "local" not in first:
            first.append("local")  # o piso: sempre há quem responda
        up = [t for t in policy.up if ok(t) and t not in first]
        if bigger and up:
            first, up = [*up, *first], []
        wanted = {*policy.first, *policy.up} - {"local"}
        if background and wanted:
            why.append("trabalho de fundo: só o local")
        elif policy.home and wanted & OUTSIDE:
            why.append("decisão trancada no notebook")
        elif wanted & OUTSIDE and not allows:
            why.append("perfil no nível só local: nada sai do notebook")
        elif image and wanted & OUTSIDE and not (egress and outside):
            why.append("imagem fica no notebook (ROBO_VISION_EGRESS vazio)" if not egress else "imagem sem versão que possa sair")
        if decision in self._overrides:
            why.append("rota definida em ROBO_MODEL_ROUTES")
        return Pick(decision, tuple(first), tuple(up), "; ".join(why))

    def _big_why(self) -> str:
        """Por que o nível `local_grande` não existe (vazio se existe)."""
        if self.agent.big is not None:
            return ""
        s = self.agent.s
        big = (getattr(s, "local_big_model", None) or "").strip()
        if not big:
            return "defina ROBO_LOCAL_BIG_MODEL"
        if getattr(s, "local_backend", "ollama") != "ollama":
            return "ROBO_LOCAL_BIG_MODEL só funciona com o Ollama"
        if big == getattr(s, "local_model", None):
            return "ROBO_LOCAL_BIG_MODEL é igual ao ROBO_LOCAL_MODEL: escolha um modelo maior"
        return "ROBO_LOCAL_BIG_MODEL definido, mas o cliente não foi criado"

    def may_leave(self, *, image: bool = False) -> bool:
        """Algum nível fora do notebook está liberado agora? Quem chama só monta `outside` (que pode ler o banco) se for verdade."""
        a = self.agent
        if not a.profile.allows_cloud or in_background():
            return False
        remote, cloud = self._remote_up(), self._cloud_up()
        if image:
            return (remote and "remoto" in self._egress) or (cloud and "nuvem" in self._egress)
        return remote or cloud

    def client(self, decision: str) -> RoutedChat:
        """Um cliente com a interface de sempre (`chat(messages, ...)`) que roda por esta decisão."""
        hit = self._clients.get(decision)
        if hit is None:
            hit = self._clients[decision] = RoutedChat(self, decision)
        return hit

    # ------------------------------------------------------------------ chamar, cair, subir
    def chat(self, decision: str, messages: Sequence[dict], *, outside: Sequence[dict] | None = None, image: bool = False,
             bigger: bool = False, verdict: Callable[[ChatResult], bool] | None = None, **kw) -> ChatResult:
        """Escolhe o nível, chama e devolve o `ChatResult` (com `raw["tier"]`, `raw["decision"]` e `raw["escalated"]`).
        Um nível que falha passa a vez ao seguinte; se todos falharem, sobe o último erro. Com `verdict`, uma resposta que
        ele reprova (devolve True) é refeita UMA vez num nível maior, e vale a resposta do maior. `kw` são os de
        `ChatClient.chat` (thinking, max_tokens, temperature, json_mode, timeout_s, tools). Nunca pega `agent.lock`."""
        image = image or has_image(messages) or has_image(outside)  # não depende de quem chama avisar
        if image and outside is not None and not _fits_outside(outside):
            outside = None  # fora do formato fechado: esta imagem fica em casa
            with self._lock:
                self._blocked += 1
        p = self.pick(decision, image=image, outside=outside is not None, bigger=bigger)
        sent: list[str] = []  # níveis de fora a que uma imagem foi mandada nesta chamada (respondendo ou não)
        try:
            res = self._run(p.tiers, decision, messages, outside, image, kw, sent=sent)
        except Exception as exc:  # noqa: BLE001 - todos falharam: quem chama ainda precisa saber o que saiu
            exc.sent_out = sent  # type: ignore[attr-defined]
            raise
        res.raw["sent_out"] = sent
        if verdict is not None and p.up and self._wants_more(verdict, res):
            try:
                better = self._run(p.up, decision, messages, outside, image, kw, escalated=True, sent=sent)
            except Exception:  # noqa: BLE001 - o maior não respondeu: fica a primeira resposta
                res.raw["climb_failed"] = True  # quem limita conferências (a busca com a câmera) conta a tentativa
                return res
            better.raw.update(escalated=True, first=res, sent_out=sent)
            return better
        return res

    @staticmethod
    def _wants_more(verdict: Callable[[ChatResult], bool], res: ChatResult) -> bool:
        try:
            return bool(verdict(res))
        except Exception:  # noqa: BLE001 - um veredito que quebra não derruba a resposta que já existe
            return False

    def _run(self, tiers: tuple[str, ...], decision: str, messages, outside, image: bool, kw: dict, *, escalated: bool = False,
             sent: list[str] | None = None) -> ChatResult:
        last: Exception | None = None
        for i, tier in enumerate(tiers):
            t0 = time.perf_counter()
            try:
                res = self._call(tier, messages, outside, image, kw)
            except Exception as exc:  # noqa: BLE001 - qualquer falha de um nível é só a vez do seguinte
                last = exc
                self.note(decision, tier, time.perf_counter() - t0, ok=False, fell=i + 1 < len(tiers))
                if image and tier in OUTSIDE and not _never_connected(exc):  # a imagem pode ter chegado antes de o prazo estourar: conta
                    self._image_left(decision, tier, "", answered=False, sent=sent)
                if tier in OUTSIDE:  # disjuntor leve: duas seguidas e o nível descansa (a próxima escolha já o pula)
                    with self._lock:
                        self._fails[tier] = self._fails.get(tier, 0) + 1
                        if self._fails[tier] >= BREAKER_FAILS:
                            self._down_until[tier] = time.time() + BREAKER_S
                continue
            if tier in OUTSIDE and self._fails.get(tier):
                with self._lock:
                    self._fails[tier] = 0
            if not isinstance(res.raw, dict):
                res.raw = {}
            res.raw.update(tier=tier, decision=decision, escalated=False)
            self.note(decision, tier, time.perf_counter() - t0, escalated=escalated)
            if image and tier in OUTSIDE:
                self._image_left(decision, tier, res.model, answered=True, sent=sent)
            return res
        assert last is not None
        raise last

    def _image_left(self, decision: str, tier: str, model: str, *, answered: bool, sent: list[str] | None) -> None:
        """Uma imagem foi mandada a um nível de fora (tenha ele respondido ou não): conta, guarda no registro e avisa o painel."""
        entry = {"ts": time.time(), "decision": decision, "tier": tier, "model": model, "answered": answered}
        if sent is not None:
            sent.append(tier)
        with self._lock:
            self._images_out[tier] = self._images_out.get(tier, 0) + 1
            self._out_log.append(entry)
        log.info("imagem enviada para fora do notebook: decisão %s, nível %s%s", decision, tier, "" if answered else " (sem resposta)")
        if self.on_image_out is not None:
            try:
                self.on_image_out(entry)
            except Exception:  # noqa: BLE001 - o aviso ao painel nunca derruba a resposta
                pass

    def _call(self, tier: str, messages, outside, image: bool, kw: dict) -> ChatResult:
        a = self.agent
        if tier == "local":
            return a.local.chat(messages, **kw)
        if tier == "local_grande":
            return a.big.chat(messages, **{**kw, "timeout_s": max(kw.get("timeout_s") or 0.0, BIG_TIMEOUT_S)})
        out = dict(kw)
        if image:
            out["timeout_s"] = min(kw.get("timeout_s") or OUT_IMAGE_TIMEOUT_S, OUT_IMAGE_TIMEOUT_S)
        if tier == "remoto":
            if out.get("timeout_s"):  # sem internet o remoto tem de cair em 5 s, não no prazo inteiro
                import httpx

                out["timeout_s"] = httpx.Timeout(out["timeout_s"], connect=5.0)
            return a.remote.direct(outside if outside is not None else messages, wake=False, **out)  # daqui ninguém acorda a GPU
        out["max_tokens"] = max(kw.get("max_tokens") or 0, int(a.s.cloud_max_tokens))  # o raciocínio do gpt-5 conta no limite
        return self._cloud_once().chat(outside, **out)

    def _cloud_once(self):
        """O cliente da nuvem sem retentativa: aqui um nível que falha passa a vez na hora (o prazo de uma chamada não dobra)."""
        cloud = self.agent.cloud
        if self._cloud_twin is None or self._cloud_twin[0] is not cloud:
            twin = cloud
            sdk = getattr(cloud, "client", None)
            if sdk is not None and hasattr(sdk, "with_options"):
                import copy

                twin = copy.copy(cloud)
                twin.client = sdk.with_options(max_retries=0)
            self._cloud_twin = (cloud, twin)
        return self._cloud_twin[1]

    # ------------------------------------------------------------------ contadores (O(1), cadeado próprio)
    def note(self, decision: str, tier: str, latency_s: float, *, ok: bool = True, escalated: bool = False, fell: bool = False) -> None:
        """Conta uma chamada de `decision` no nível `tier`. A conversa (que tem o caminho próprio) também se registra aqui."""
        with self._lock:
            d = self._stats.get(decision)
            if d is None:
                d = self._stats[decision] = {"n": 0, "erros": 0, "subidas": 0, "quedas": 0, "niveis": {}}
            t = d["niveis"].get(tier)
            if t is None:
                t = d["niveis"][tier] = {"n": 0, "erros": 0, "total_s": 0.0, "ultima_s": 0.0}
            if not ok:
                d["erros"] += 1
                t["erros"] += 1
                d["quedas"] += int(fell)
                return
            d["n"] += 1
            d["subidas"] += int(escalated)
            t["n"] += 1
            t["total_s"] += latency_s
            t["ultima_s"] = latency_s

    def snapshot(self) -> dict:
        """Para o painel: os níveis e por que cada um está (ou não) disponível, a política, e os contadores por decisão."""
        a = self.agent
        allows = a.profile.allows_cloud
        remote = a.remote
        state = remote.state if remote is not None else None
        now = time.time()
        resting = {t: round(u - now) for t, u in self._down_until.items() if u > now}
        fresh = self._remote_up()
        tiers = [
            {"tier": "local", "model": getattr(a.local, "model", ""), "available": True, "why": ""},
            {"tier": "local_grande", "model": getattr(a.big, "model", "") if a.big is not None else "", "available": a.big is not None,
             "why": self._big_why()},
            {"tier": "remoto", "model": getattr(remote, "model", "") if remote is not None else "",
             "available": bool(allows and fresh),
             "why": "" if (allows and fresh) else "não configurado" if remote is None else "perfil só local" if not allows else
                    f"descansando {resting['remoto']} s depois de falhar" if "remoto" in resting else
                    f"GPU {state}" if state != "acordado" else "sem resposta recente (não acordo a GPU por conta própria)"},
            {"tier": "nuvem", "model": getattr(a.cloud, "model", "") if a.cloud is not None else "", "available": bool(allows and self._cloud_up()),
             "why": "" if (allows and self._cloud_up()) else "sem OPENAI_API_KEY" if a.cloud is None else "perfil só local" if not allows else
                    f"descansando {resting.get('nuvem', 0)} s depois de falhar"},
        ]
        with self._lock:
            decisions = {}
            for name, d in self._stats.items():
                decisions[name] = {"n": d["n"], "erros": d["erros"], "subidas": d["subidas"], "quedas": d["quedas"],
                                   "niveis": {k: {"n": v["n"], "erros": v["erros"], "media_s": round(v["total_s"] / v["n"], 2) if v["n"] else None,
                                                  "ultima_s": round(v["ultima_s"], 2)} for k, v in d["niveis"].items()}}
            images = dict(self._images_out)
            out_log = list(self._out_log)[-10:][::-1]
            blocked = self._blocked
        return {"tiers": tiers, "decisions": decisions, "images_out": images, "images_out_log": out_log, "images_blocked": blocked,
                "image_egress": sorted(self._egress),
                "policy": {k: {"first": list(v.first), "up": list(v.up), "home": v.home, "override": k in self._overrides} for k, v in self._policy.items()},
                "default": {"first": list(DEFAULT.first), "up": list(DEFAULT.up)}, "warnings": list(self.warnings)}


    def brief(self) -> dict:
        """O resumo de uma linha para o `/api/state` (O(1), sem cadeado do agente)."""
        with self._lock:
            return {"decisions": len(self._stats), "calls": sum(d["n"] for d in self._stats.values()),
                    "climbs": sum(d["subidas"] for d in self._stats.values()), "images_out": sum(self._images_out.values())}


def bench(n: int = 200_000) -> float:
    """Microssegundos por escolha neste computador, com um agente de mentira (não toca modelo, rede nem o banco de verdade)."""
    import tempfile
    from pathlib import Path

    from brain.cli import build_fake_agent
    from brain.config import Settings

    with tempfile.TemporaryDirectory() as tmp:
        agent = build_fake_agent(Settings(db_path=Path(tmp) / "m.db", router_model_path=Path(tmp) / "r.joblib", openai_api_key=None,
                                          local_tune=False, _env_file=None), "bench")
        try:
            pick = agent.models.pick
            pick("camera.achou", image=True, outside=True)
            t0 = time.perf_counter()
            for _ in range(n):
                pick("camera.achou", image=True, outside=True)
            return (time.perf_counter() - t0) / n * 1e6
        finally:
            agent.tools.reminders.stop()
            agent.tools.close()
            agent.store.close()


if __name__ == "__main__":
    print(f"uma escolha do roteador de modelos: {bench():.2f} µs")
