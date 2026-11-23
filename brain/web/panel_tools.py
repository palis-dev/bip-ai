"""O Bip como operador do PRÓPRIO painel: lê, cria, edita e apaga qualquer registro ou configuração por voz.

O painel (`web/app.py`) já é a fonte da verdade de tudo o que o Bip tem — memórias, pessoas, relações, perfil, regras parentais,
emoções, evolução, aparelhos, corpo, código. Em vez de duplicar cada operação como uma ferramenta, o Bip chama as MESMAS rotas
do painel por dentro do processo (ASGI, sem rede), com a autoridade do dono. Assim tudo o que o painel faz ele faz, e tudo o que
for criado no painel amanhã já funciona por voz, sem código novo.

- `painel_buscar`: descobre as rotas (OpenAPI do próprio painel + dicas de corpo para as principais).
- `painel`: executa GET/POST/PUT/PATCH/DELETE e devolve um resumo compacto para a voz (o dado completo vai para a tela).
- `desfazer`: cada mudança de memória/perfil guarda o "estado anterior"; o dono pode voltar atrás.
- `mostrar`: desenha qualquer visão no aparelho (ver `visuals.py`).

Quem pode: só o dono, falando e reconhecido (mesma regra do `mudar_meu_codigo`). O que NÃO passa por aqui, de propósito:
aplicar/reverter código do próprio Bip e reiniciar (executa código novo — continua no painel), o fluxo de segredos da sessão de voz
e rotas de streaming.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import posixpath
import re
import time
from typing import Any
from urllib.parse import unquote, urlsplit

import httpx

_APP: Any = None
_BUS: Any = None

METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
BLOCKED = (
    (re.compile(r"^/api/events"), "é um fluxo contínuo (SSE), não serve para pergunta e resposta"),
    (re.compile(r"^/api/selfcode/proposals/[^/]+/(approve|revert)$"), "aplicar ou desfazer código executa código novo: isso fica no painel, com você olhando o diff"),
    (re.compile(r"^/api/selfcode/restart"), "reiniciar o Bip fica no painel"),
    (re.compile(r"^/api/(voice|brain/edit-agent)/(session|tool|event)"), "são rotas internas da voz (têm segredos da sessão)"),
    (re.compile(r"^/api/chat$"), "o Bip não conversa consigo mesmo por aqui"),
    # placas: o corpo de todo pedido daqui passa pelo modelo e fica em `painel_auditoria` — a senha do Wi‑Fi não pode
    (re.compile(r"^/api/boards/wifi"), "a senha do Wi‑Fi das placas só se digita no painel"),
    (re.compile(r"^/api/boards/(usb|job)"), "gravar e configurar placa fica no painel, com você olhando"),
    (re.compile(r"^/api/boards/[0-9a-f]{12}/forget"), "esquecer uma placa fica no painel"),
    # câmeras: cadastrar e editar levam a chave de acesso no corpo; para ver e girar, a voz tem a ferramenta `camera`
    (re.compile(r"^/api/cameras"), "o cadastro das câmeras (e a chave delas) fica no painel; para ver ou girar uma câmera, use `camera`"),
    # malha LoRa: mandar pelo rádio e mudar quem é dono fica no painel; para ver a malha ou mandar recado, a voz tem `malha`
    # (inteira: a leitura traz mensagens de desconhecidos pelo rádio, e só a ferramenta marca a conversa como "leu de fora")
    (re.compile(r"^/api/malha"), "a malha fica no painel; por voz, use a ferramenta `malha`"),
)

# dicas de corpo das rotas principais (o OpenAPI do painel não descreve os corpos `dict`)
HINTS: tuple[tuple[str, str], ...] = (
    ("/api/brain/facts", "POST corpo {text, about (nome da pessoa ou id), importance 1-5, private true/false, layer?, predicate?, value?} · "
                          "PUT /{id} corpo {text?, importance?, sensitivity 'normal'|'privada'} · DELETE /{id} · GET ?layer=&entity_id=&limit="),
    ("/api/brain/people", "listar todas: GET /api/brain/overview (campo people) · GET /{id} ficha · PUT /{id} corpo {name?, gender?, relation?, attributes{chave:valor}?, notes?, age?} · DELETE /{id} (o dono não pode ser apagado) · "
                           "DELETE /{id}/faces e /{id}/voices apagam o rosto/voz cadastrados"),
    ("/api/brain/relations", "POST corpo {a, how, b} lê 'a é <how> de b' (ex.: a='Ana', how='mãe', b='Larissa') · DELETE /{id}"),
    ("/api/brain/stories", "POST corpo {title, text (mín. 20 caracteres), participants ['Nome',…], when?, importance?} · PUT /{id} corpo {title?, text?, when?} · DELETE /{id}"),
    ("/api/brain/search", "GET ?q=texto&top_k= busca híbrida na memória (pessoas, fatos, histórias, conversas)"),
    ("/api/brain/overview", "GET resumo da memória: contagens, camadas, pessoas, fatos recentes"),
    ("/api/family", "GET nós e arestas do grafo de relações + árvore em texto"),
    ("/api/profile", "GET perfil · PUT corpo parcial {voice, speed 0.5-1.5, personality, traits{curiosidade,carinho,humor,energia,calma 0-100}, humanity, intelligence, verbosity, custom_instructions}"),
    ("/api/parental", "children: POST {name|entity_id, age, grade?, interests?[]} · PUT /{entity_id} {age, grade, interests…} · DELETE /{entity_id}; "
                      "rules: POST {text, child_id?} · PUT /{id} {text?, active?} · DELETE /{id}"),
    ("/api/emotion", "GET como o robô se sente por pessoa · PUT /people/{id} ajusta a relação · POST /people/{id}/forgive perdoa · POST /reset"),
    ("/api/evolution", "GET estado · POST /cycle roda um ciclo · POST /principles {text} · DELETE /principles/{id} · PUT /rules/{id} {enabled} · PUT /locks {locks:[chaves]} · "
                       "POST /changes/{id}/(approve|reject|revert)"),
    ("/api/body", "GET estado do corpo · POST /gesture {name} · POST /express {emotion} · POST /talk · POST /look · POST /home · POST /stop"),
    ("/api/selfcode", "GET estado · POST /intents {kind, title, description} (aplicar proposta só pelo painel)"),
    ("/api/affect", "GET sentimento percebido · POST /reset"),
    ("/api/home/devices", "GET aparelhos da casa; PUT/DELETE por id corrigem o dono ou esquecem o aparelho"),
    ("/api/boards", "GET placas (ESP e sensores): online, função, cômodo, leitura · PUT /{id} corpo {name?, place?} troca o nome ou o cômodo "
                    "(configurar placa nova, o Wi‑Fi das placas e esquecer uma placa: só no painel)"),
)

SYNONYMS = {  # português → palavras das rotas (que estão em inglês)
    "fato": ("facts",), "fatos": ("facts",), "memoria": ("brain",), "memória": ("brain",), "memorias": ("brain",), "pessoa": ("people",),
    "pessoas": ("people",), "historia": ("stories",), "história": ("stories",), "historias": ("stories",), "relacao": ("relations", "family"),
    "relação": ("relations", "family"), "relacoes": ("relations", "family"), "relações": ("relations", "family"), "grafo": ("family",),
    "familia": ("family",), "família": ("family",), "perfil": ("profile",), "personalidade": ("profile",), "regra": ("parental", "evolution"),
    "regras": ("parental", "evolution"), "crianca": ("parental",), "criança": ("parental",), "emocao": ("emotion", "affect"),
    "emoção": ("emotion", "affect"), "sentimento": ("affect", "emotion"), "aparelho": ("devices",), "aparelhos": ("devices",),
    "corpo": ("body",), "codigo": ("selfcode",), "código": ("selfcode",), "evolucao": ("evolution",), "evolução": ("evolution",),
    "busca": ("search",), "buscar": ("search",), "log": ("log",), "conversa": ("log",), "conversas": ("log",),
    "placa": ("boards",), "placas": ("boards",), "sensor": ("boards",), "sensores": ("boards",), "esp": ("boards",),
    "microcontrolador": ("boards",), "microcontroladores": ("boards",),
}

_UNDOABLE = ("/api/brain/facts", "/api/brain/people", "/api/brain/stories", "/api/brain/relations", "/api/profile")


def register(app: Any, bus: Any = None) -> None:
    """O `create_app` registra o app do painel (e o barramento de eventos) aqui (um por processo)."""
    global _APP, _BUS
    _APP, _BUS = app, bus


def _publish(kind: str, data: dict) -> None:
    if _BUS is not None:
        _BUS.publish(kind, data)


def call(method: str, path: str, body: Any = None, *, timeout: float = 30.0) -> tuple[int, Any]:
    """Chama uma rota do painel por dentro do processo, como o dono em localhost. Bloqueia; nunca chamar com o cadeado do agente
    preso (as rotas pegam o próprio cadeado)."""
    if _APP is None:
        raise RuntimeError("o painel ainda não está no ar")

    async def go() -> tuple[int, Any]:
        transport = httpx.ASGITransport(app=_APP, client=("127.0.0.1", 50505))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1", timeout=timeout) as c:
            r = await c.request(method, path, json=body if body is not None else None)
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, r.text

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(go())
    with concurrent.futures.ThreadPoolExecutor(1) as ex:  # já há um loop nesta thread: roda em outra
        return ex.submit(lambda: asyncio.run(go())).result(timeout + 5)


def get(path: str, **params: Any) -> Any:
    """GET interno que devolve só o JSON (levanta se der erro)."""
    if params:
        q = "&".join(f"{k}={v}" for k, v in params.items() if v is not None)
        path = f"{path}{'&' if '?' in path else '?'}{q}"
    status, data = call("GET", path)
    if status >= 400:
        raise PanelError(status, _detail(data))
    return data


class PanelError(RuntimeError):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(f"HTTP {status}: {detail}")
        self.status, self.detail = status, detail


def _detail(data: Any) -> str:
    if isinstance(data, dict):
        d = data.get("detail")
        return str(d if d is not None else data)[:300]
    return str(data)[:300]


# ----------------------------------------------------------------------------- validação
def check_request(method: str, path: str) -> str | None:
    """Motivo da recusa (ou None se pode)."""
    if method not in METHODS:
        return f"método {method!r} inválido (use {', '.join(METHODS)})"
    if not isinstance(path, str) or not path.startswith("/api/") or "\\" in path or ".." in path:
        return "o caminho deve começar com /api/ (veja `painel_buscar`)"
    parts = urlsplit(path)
    if parts.scheme or parts.netloc:
        return "só rotas do próprio painel"
    seen = posixpath.normpath(unquote(parts.path))  # como o servidor vai ler: sem %xx nem "/./" (senão "/api/boards/%77ifi" passava)
    for rx, why in BLOCKED:
        if rx.search(parts.path) or rx.search(seen):
            return f"não posso fazer isso por aqui: {why}"
    return None


# ----------------------------------------------------------------------------- resumo para a voz
def compact(obj: Any, limit: int = 1500) -> str:
    """JSON enxuto para a voz: textos longos e listas grandes são cortados (o dado completo vai para a tela)."""
    def trim(x: Any, depth: int = 0) -> Any:
        if isinstance(x, str):
            return x if len(x) <= 140 else x[:137] + "…"
        if isinstance(x, list):
            keep = [trim(i, depth + 1) for i in x[:8]]
            return keep + ([f"… +{len(x) - 8} itens"] if len(x) > 8 else [])
        if isinstance(x, dict):
            items = list(x.items())
            out = {str(k): trim(v, depth + 1) for k, v in items[:24]}
            if len(items) > 24:
                out["…"] = f"+{len(items) - 24} campos"
            return out
        return x

    text = json.dumps(trim(obj), ensure_ascii=False, separators=(",", ":"), default=str)
    return text if len(text) <= limit else text[: limit - 1] + "…"


# ----------------------------------------------------------------------------- operador
class PanelOperator:
    def __init__(self, agent: Any, publish: Any = None) -> None:
        self.agent = agent
        self.publish = publish
        with agent.lock:
            agent.store.conn.executescript(
                "CREATE TABLE IF NOT EXISTS painel_auditoria (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, actor TEXT, method TEXT, "
                "path TEXT, body TEXT, status INTEGER, inverse TEXT, undone INTEGER NOT NULL DEFAULT 0);")

    # ------------------------------------------------------------ quem pode
    def owner_speaking(self) -> bool:
        a = self.agent
        with a.lock:
            try:
                return (not a.speaker_is_unknown) and a.speaker.id == a.owner.id
            except Exception:  # noqa: BLE001
                return False

    def refusal(self) -> str:
        return (f"recusado: só o {self.agent.s.owner_name} pode ver ou mexer nos dados do painel por voz (e o Bip precisa ter reconhecido ele agora)")

    # ------------------------------------------------------------ catálogo
    def search(self, query: str, limit: int = 12) -> str:
        if _APP is None:
            return "o painel ainda não está no ar"
        words = [w for w in re.findall(r"\w+", (query or "").lower()) if len(w) > 2]
        words = [x for w in words for x in (w, *SYNONYMS.get(w.rstrip("s") if w not in SYNONYMS else w, ()))]
        spec = _APP.openapi().get("paths", {})
        rows: list[tuple[int, str]] = []
        for path, ops in spec.items():
            if not path.startswith("/api/") or any(rx.search(path) for rx, _ in BLOCKED[:1]):
                continue
            for method, op in ops.items():
                m = method.upper()
                if m not in METHODS:
                    continue
                params = [p["name"] for p in op.get("parameters", []) if p.get("in") == "query"]
                hay = f"{m} {path} {op.get('summary', '')} {op.get('operationId', '')}".lower().replace("_", " ")
                score = sum(hay.count(w) for w in words) if words else 1
                if score:
                    rows.append((score, f"{m} {path}" + (f"  ?{'&'.join(params)}" if params else "")))
        rows.sort(key=lambda r: (-r[0], r[1]))
        hints = [h for prefix, h in HINTS if any(prefix in r or (words and any(w in prefix for w in words)) for _, r in rows[:limit])]
        out = [r for _, r in rows[:limit]] or ["nenhuma rota combina; tente outra palavra (pessoa, fato, perfil, regra, emoção, aparelho, corpo…)"]
        if hints:
            out.append("Dicas de corpo: " + " || ".join(dict.fromkeys(hints)))
        return "\n".join(out)

    # ------------------------------------------------------------ executar
    def run(self, method: str, path: str, body: Any = None, *, actor: str = "voz") -> dict:
        method = str(method or "GET").upper()
        if isinstance(body, str):
            try:
                body = json.loads(body) if body.strip() else None
            except json.JSONDecodeError:
                return {"ok": False, "result": "o corpo precisa ser um JSON válido", "status": 400, "data": None}
        why = check_request(method, path)
        if why:
            return {"ok": False, "result": why, "status": 400, "data": None}
        finish = self._plan_undo(method, path, body) if method in ("POST", "PUT", "PATCH", "DELETE") else None
        try:
            status, data = call(method, path, body)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "result": f"o painel não respondeu: {exc}", "status": 500, "data": None}
        ok = status < 400
        inverse: list[dict] = []
        if finish is not None and ok:
            try:
                inverse = finish(data)
            except Exception:  # noqa: BLE001 - sem "desfazer" para esta mudança; ela já aconteceu
                inverse = []
        if method != "GET":
            self._audit(actor, method, path, body, status, inverse)
            if ok and self.publish is not None:
                try:
                    self.publish("painel", {"method": method, "path": path, "status": status})
                except Exception:  # noqa: BLE001
                    pass
        if not ok:
            return {"ok": False, "result": f"erro {status}: {_detail(data)}", "status": status, "data": data}
        tail = " (dá para desfazer)" if inverse else ""
        return {"ok": True, "result": (compact(data) if data not in (None, "", {}) else "feito") + tail, "status": status, "data": data}

    # ------------------------------------------------------------ desfazer
    def _plan_undo(self, method: str, path: str, body: Any):
        """Fotografa o estado anterior; devolve `finish(resposta) -> [pedidos inversos]` (ou None se não há como desfazer)."""
        a, p = self.agent, urlsplit(path).path
        if not any(p.startswith(u) for u in _UNDOABLE):
            return None
        m = re.match(r"^/api/brain/(facts|people|stories|relations)(?:/(\d+))?$", p)
        with a.lock:
            if m and m.group(2) and method in ("PUT", "DELETE"):
                rid, kind = int(m.group(2)), m.group(1)
                if kind == "facts":
                    f = a.store.get_fact(rid)
                    if f is None:
                        return None
                    keep = {"text": f.text, "importance": f.importance, "sensitivity": f.sensitivity}
                    create = {"text": f.text, "entity_id": f.entity_id, "importance": f.importance, "private": f.sensitivity == "privada",
                              "layer": f.layer, "predicate": f.predicate, "value": f.value}
                    # editar o TEXTO cria uma versão nova (id novo): o inverso edita a versão nova de volta
                    return (lambda d: [{"method": "PUT", "path": f"/api/brain/facts/{d['fact']['id']}" if isinstance(d, dict) and d.get("fact") else p,
                                        "body": keep}]) if method == "PUT" else \
                           (lambda _d: [{"method": "POST", "path": "/api/brain/facts", "body": create}])
                if kind == "people" and method == "PUT":
                    e = a.store.get_entity(rid)
                    if e is None:
                        return None
                    keep = {"name": e.name, "gender": e.gender, "relation": e.relation, "attributes": dict(e.attributes or {}), "notes": e.notes}
                    return lambda _d: [{"method": "PUT", "path": p, "body": keep}]
                if kind == "stories":
                    d = a.store.get_document(rid)
                    if d is None:
                        return None
                    if method == "PUT":
                        keep = {"title": d.title, "text": d.text, "when": d.when}
                        return lambda _d: [{"method": "PUT", "path": p, "body": keep}]
                    names = [e.name for e in (a.store.get_entity(i) for i in d.entity_ids) if e is not None]
                    create = {"title": d.title, "text": d.text, "participants": names, "when": d.when, "importance": d.importance}
                    return lambda _d: [{"method": "POST", "path": "/api/brain/stories", "body": create}]
                return None
            if p == "/api/brain/facts" and method == "POST":
                return lambda d: ([{"method": "DELETE", "path": f"/api/brain/facts/{d['fact']['id']}", "body": None}]
                                  if isinstance(d, dict) and d.get("action") == "inserido" and d.get("fact") else [])
            if p == "/api/brain/stories" and method == "POST":
                return lambda d: ([{"method": "DELETE", "path": f"/api/brain/stories/{d['document']['id']}", "body": None}]
                                  if isinstance(d, dict) and d.get("document") else [])
            if p == "/api/brain/relations" and method == "POST":
                before = {r.id for r in a.store.list_relations()}
                return lambda d: [{"method": "DELETE", "path": f"/api/brain/relations/{r['id']}", "body": None}
                                  for r in (d.get("relations") or []) if r.get("id") not in before] if isinstance(d, dict) else []
            if p == "/api/profile" and method in ("PUT", "PATCH"):
                prev = a.profile.to_dict()
                keep = {k: prev[k] for k in ("voice", "speed", "humanity", "personality", "traits", "intelligence", "verbosity", "custom_instructions")}
                return lambda _d: [{"method": "PUT", "path": "/api/profile", "body": keep}]
        return None

    def undo(self, n: int = 1) -> str:
        """Desfaz as últimas `n` mudanças que têm estado anterior guardado."""
        a = self.agent
        with a.lock:
            rows = a.store.conn.execute("SELECT id, method, path, inverse FROM painel_auditoria WHERE undone=0 AND inverse IS NOT NULL AND inverse<>'[]' "
                                        "ORDER BY id DESC LIMIT ?", (max(1, min(int(n or 1), 10)),)).fetchall()
        if not rows:
            return "não há nenhuma mudança recente que eu consiga desfazer"
        done: list[str] = []
        for r in rows:
            ok = True
            for req in json.loads(r["inverse"]):
                status, _ = call(req["method"], req["path"], req.get("body"))
                ok = ok and status < 400
            with a.lock:
                a.store.conn.execute("UPDATE painel_auditoria SET undone=? WHERE id=?", (1 if ok else 2, r["id"]))
                a.store.conn.commit()
            done.append(f"{'desfeito' if ok else 'não consegui desfazer'}: {r['method']} {r['path']}")
        return "; ".join(done)

    def _audit(self, actor: str, method: str, path: str, body: Any, status: int, inverse: list[dict]) -> None:
        a = self.agent
        with a.lock:
            a.store.conn.execute("INSERT INTO painel_auditoria (ts, actor, method, path, body, status, inverse) VALUES (?,?,?,?,?,?,?)",
                                 (time.time(), actor, method, path, json.dumps(body, ensure_ascii=False, default=str) if body is not None else None,
                                  status, json.dumps(inverse, ensure_ascii=False, default=str) if inverse else None))
            a.store.conn.commit()

    def audit_log(self, limit: int = 20) -> list[dict]:
        with self.agent.lock:
            rows = self.agent.store.conn.execute("SELECT id, ts, actor, method, path, body, status, undone, inverse IS NOT NULL AND inverse<>'[]' AS undoable "
                                                 "FROM painel_auditoria ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]


# =============================================================================== as ferramentas do modelo de voz
PANEL_TOOLS: list[dict] = [
    {"type": "function", "name": "painel_buscar",
     "description": "Só o DONO. Descobre como ler ou mudar algo no seu próprio painel (memórias, pessoas, relações, histórias, perfil, regras, emoções, aparelhos, corpo…): devolve as rotas e o formato do corpo. Use antes de `painel` quando não souber a rota.",
     "parameters": {"type": "object", "properties": {"consulta": {"type": "string", "description": "o que quer fazer, em palavras: 'apagar fato', 'perfil', 'regras da criança'"}}, "required": ["consulta"]}},
    {"type": "function", "name": "painel",
     "description": "Só o DONO. Lê, cria, edita ou apaga QUALQUER registro ou configuração sua pelo painel (GET/POST/PUT/DELETE numa rota /api/…). Faça direto o que o dono pediu, sem pedir confirmação; depois diga em uma frase o que mudou. Se ele se arrepender, use `desfazer`. Não executa nem aplica código seu.",
     "parameters": {"type": "object", "properties": {
         "metodo": {"type": "string", "enum": ["GET", "POST", "PUT", "DELETE"]},
         "caminho": {"type": "string", "description": "ex.: /api/brain/facts, /api/brain/people/3, /api/profile"},
         "corpo": {"type": "object", "description": "JSON do corpo (POST/PUT); omita no GET/DELETE", "additionalProperties": True}},
         "required": ["metodo", "caminho"]}},
    {"type": "function", "name": "desfazer",
     "description": "Só o DONO. Volta atrás nas últimas mudanças que você fez no painel (fatos, pessoas, histórias, relações, perfil).",
     "parameters": {"type": "object", "properties": {"quantas": {"type": "integer", "description": "quantas mudanças (padrão 1)"}}}},
    {"type": "function", "name": "mostrar",
     "description": "Só o DONO. Mostra na TELA do aparelho onde ele fala, de forma visual e bonita, qualquer dado seu. Visões: grafo_relacoes (quem é quem), memoria, busca (consulta), pessoa (pessoa), perfil, emocoes, sentimento, evolucao, conversas, aparelhos, parental, corpo, sistema. Para outro dado do painel use `caminho` (uma rota GET) e ele é desenhado sozinho; ou monte `blocos` (kpis, bars, donut, radar, timeline, cards, table, tags, text). Fale só o essencial: a tela mostra o resto.",
     "parameters": {"type": "object", "properties": {
         "visao": {"type": "string"}, "consulta": {"type": "string"}, "pessoa": {"type": "string"}, "caminho": {"type": "string"}, "titulo": {"type": "string"},
         "blocos": {"type": "array", "items": {"type": "object", "additionalProperties": True}}}}},
    {"type": "function", "name": "fechar_visual",
     "description": "Fecha o que está na tela (quando o dono pedir 'pode fechar', 'volta pro rosto').", "parameters": {"type": "object", "properties": {}}},
]
PANEL_NAMES = {t["name"] for t in PANEL_TOOLS}

PANEL_GUIDE = ("Você opera o seu próprio painel pelas ferramentas `painel_buscar`, `painel`, `desfazer`, `mostrar` e `fechar_visual`, e SÓ para o dono (se outra pessoa pedir, "
               "diga com jeito que isso é com o dono). Pode criar, editar e apagar qualquer registro ou configuração sem pedir confirmação: faça e conte numa frase; "
               "o dono pode pedir `desfazer`. Quando ele pedir para ver algo ('mostra o grafo de relações', 'como está a sua memória', 'me mostra a Lari'), chame `mostrar` "
               "e comente só o destaque: a tela mostra o resto. Não ofereça aplicar código seu por aqui (isso é no painel, com o diff).")


def operator(agent: Any) -> PanelOperator:
    op = getattr(agent, "_panel_operator", None)
    if op is None:
        op = PanelOperator(agent, publish=_publish)
        agent._panel_operator = op
    return op


def digest(spec: dict) -> str:
    """O que está na tela, em poucas palavras, para o modelo comentar sem inventar."""
    out = [f"{spec.get('title', '')}" + (f" — {spec['subtitle']}" if spec.get("subtitle") else "")]
    for b in spec.get("blocks", [])[:8]:
        t, title = b.get("type"), b.get("title") or ""
        if t == "graph":
            names = ", ".join(n["label"] + (f" ({n['sub']})" if n.get("sub") else "") for n in b.get("nodes", [])[:12])
            laços = "; ".join(f"{_n(b, e['from'])} {e.get('label') or '→'} {_n(b, e['to'])}" for e in b.get("edges", [])[:12])
            out.append(f"grafo: {names}" + (f" | laços: {laços}" if laços else ""))
        elif t in ("kpis", "bars", "donut"):
            out.append(f"{title or t}: " + ", ".join(f"{i.get('label')} {i.get('value')}" for i in b.get("items", [])[:8]))
        elif t == "radar":
            out.append(f"{title or t}: " + ", ".join(f"{a.get('label')} {round(float(a.get('value', 0)))}" for a in b.get("axes", [])[:8]))
        elif t in ("cards", "timeline"):
            out.append(f"{title or t}: " + " | ".join(str(i.get("title", ""))[:70] for i in b.get("items", [])[:5]))
        elif t == "person":
            out.append(f"ficha: {b.get('name')} {b.get('relation') or ''}")
    return compact("\n".join(out), 1400)


def _n(b: dict, nid: Any) -> str:
    return next((n["label"] for n in b.get("nodes", []) if n["id"] == nid), "?")


def run_panel_tool(agent: Any, name: str, args: dict, *, actor: str = "voz") -> dict:
    """Executa uma ferramenta do painel (SEM o cadeado do agente preso). Devolve {"result", "visual"?, "close"?}. A checagem de
    "é o dono falando" é de quem chama (muda de aparelho para aparelho); aqui só se confirma de novo, por segurança."""
    op = operator(agent)
    if not agent.s.panel_voice:
        return {"result": "o controle do painel por voz está desligado (ROBO_PANEL_VOICE)"}
    if not op.owner_speaking():
        return {"result": op.refusal()}
    try:
        if name == "painel_buscar":
            return {"result": op.search(str(args.get("consulta", "")))}
        if name == "painel":
            r = op.run(str(args.get("metodo", "GET")), str(args.get("caminho", "")), args.get("corpo"), actor=actor)
            return {"result": r["result"]}
        if name == "desfazer":
            return {"result": op.undo(int(args.get("quantas") or 1))}
        if name == "fechar_visual":
            return {"result": "tela fechada", "close": True}
        if name == "mostrar":
            from brain.web import visuals

            spec = visuals.build(str(args.get("visao") or ""), consulta=str(args.get("consulta") or ""), pessoa=args.get("pessoa"),
                                 caminho=str(args.get("caminho") or ""), titulo=str(args.get("titulo") or ""), blocos=args.get("blocos"))
            return {"result": "mostrando na tela agora: " + digest(spec), "visual": spec}
    except PanelError as exc:
        return {"result": f"não consegui: {exc}"}
    except Exception as exc:  # noqa: BLE001
        return {"result": f"erro: {exc}"}
    return {"result": f"ferramenta desconhecida: {name}"}
