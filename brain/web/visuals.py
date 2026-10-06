"""Do dado do painel para a tela: monta uma "especificação visual" que o app do aparelho desenha (`static/home/visuals.js`).

O Bip fala; a tela mostra. Quando o dono pede "mostra o grafo de relações", o Bip lê o painel (`panel_tools`) e este módulo
transforma o JSON em blocos declarativos — grafo, números grandes, barras, radar, rosca, linha do tempo, cartões, tabela — que o
motor de desenho do app anima. A especificação é só dado (nada de HTML/JS vindo do modelo), então não há como injetar código.

Especificação:  {"visao", "title", "subtitle", "accent", "blocks": [ {"type": ..., ...} ]}
Blocos: graph{nodes,edges} · kpis{items} · bars{items} · donut{items} · radar{axes} · line{series} · heat{rows,cols,cells}
        timeline{items} · cards{items} · table{columns,rows} · person{...} · text{text} · tags{items}
"""

from __future__ import annotations

import time
from typing import Any

from brain.web import panel_tools as pt

VISOES = {
    "grafo_relacoes": "grafo animado de quem é quem na família/casa e como se relacionam",
    "memoria": "visão geral da memória: contagens, camadas, pessoas, fatos recentes",
    "busca": "resultado de uma busca na memória (precisa de `consulta`)",
    "pessoa": "ficha visual de uma pessoa (precisa de `pessoa`: nome ou id)",
    "perfil": "personalidade e voz do Bip: traços em radar, ajustes",
    "emocoes": "como o Bip se sente: humor, vínculo com cada pessoa, eventos",
    "sentimento": "o que ele percebe do sentimento de quem fala agora",
    "evolucao": "auto-evolução: princípios, regras, metas, mudanças",
    "conversas": "últimas conversas em linha do tempo",
    "aparelhos": "aparelhos da casa e de quem são",
    "parental": "crianças cadastradas e regras parentais",
    "corpo": "estado do corpo/pose do robô",
    "sistema": "estado geral: voz, sessão, quem está presente",
    "painel": "qualquer rota GET do painel (`caminho`), desenhada automaticamente",
}

PALETTE = ["#ffb347", "#ff7a90", "#7dd3c0", "#8ab4ff", "#c79bff", "#ffd86b", "#9be28a", "#ff9f6b"]


def _pct(x: Any) -> float:
    try:
        return max(0.0, min(100.0, float(x) * 100.0))
    except (TypeError, ValueError):
        return 0.0


def _g(d: Any, *keys: str, default: Any = None) -> Any:
    for k in keys:
        if isinstance(d, dict) and d.get(k) not in (None, ""):
            return d[k]
    return default


# ------------------------------------------------------------------------------------------------ construtores
def grafo_relacoes(**_: Any) -> dict:
    d = pt.get("/api/family")
    nodes = []
    for n in d.get("nodes", []):
        group = "dono" if n.get("is_owner") else ("crianca" if n.get("is_child") else (n.get("category") or "pessoa"))
        nodes.append({"id": n["id"], "label": n.get("name", "?"), "sub": n.get("relation") or "", "group": group,
                      "size": 1.6 if n.get("is_owner") else 1.0, "ghost": bool(n.get("placeholder")),
                      "info": {k: v for k, v in {"relação": n.get("relation"), "gênero": n.get("gender"), "notas": n.get("notes")}.items() if v}})
    edges = [{"from": e.get("from") or e.get("source") or e.get("a"), "to": e.get("to") or e.get("target") or e.get("b"),
              "label": e.get("label") or e.get("how") or e.get("kind") or ""} for e in d.get("edges", [])]
    owner = next((n["label"] for n in nodes if n["group"] == "dono"), "")
    return {"visao": "grafo_relacoes", "title": "Grafo de relações", "subtitle": f"{len(nodes)} pessoas · {len(edges)} laços" + (f" · a partir de {owner}" if owner else ""),
            "accent": PALETTE[0],
            "blocks": [{"type": "graph", "nodes": nodes, "edges": edges, "legend": {"dono": PALETTE[0], "crianca": PALETTE[2], "pessoa": PALETTE[3]}},
                       *([{"type": "text", "text": d["tree"]}] if d.get("tree") and len(nodes) < 14 else [])]}


def memoria(**_: Any) -> dict:
    d = pt.get("/api/brain/overview")
    c = d.get("counts", {})
    blocks: list[dict] = [{"type": "kpis", "items": [
        {"label": "fatos", "value": c.get("facts", 0)}, {"label": "pessoas", "value": c.get("people", 0)}, {"label": "histórias", "value": c.get("documents", 0)},
        {"label": "relações", "value": c.get("relations", 0)}, {"label": "conversas", "value": c.get("episodes", 0)}, {"label": "rostos", "value": c.get("faces", 0)}]}]
    if d.get("layers"):
        blocks.append({"type": "donut", "title": "camadas da memória", "items": [{"label": k, "value": v} for k, v in d["layers"].items()]})
    if d.get("kinds"):
        blocks.append({"type": "bars", "title": "tipos de lembrança", "items": [{"label": k, "value": v} for k, v in d["kinds"].items()]})
    ppl = [{"label": p["name"], "value": p.get("facts", 0)} for p in d.get("people", [])]
    if ppl:
        blocks.append({"type": "bars", "title": "o que sei de cada pessoa (fatos)", "items": sorted(ppl, key=lambda x: -x["value"])[:10]})
    recent = d.get("recent_facts") or d.get("recent") or []
    if recent:
        blocks.append({"type": "cards", "title": "lembranças recentes", "items": [{"title": f.get("text", ""), "tag": _g(f, "layer", default="")} for f in recent[:8]]})
    return {"visao": "memoria", "title": "Minha memória", "subtitle": d.get("vector_info", ""), "accent": PALETTE[3], "blocks": blocks}


def busca(consulta: str = "", **_: Any) -> dict:
    if not consulta:
        raise pt.PanelError(400, "faltou o que buscar")
    d = pt.get("/api/brain/search", q=consulta)
    blocks: list[dict] = []
    if d.get("people"):
        blocks.append({"type": "cards", "title": "pessoas", "items": [{"title": p["name"], "text": p.get("relation") or "", "tag": f"{p.get('facts', 0)} fatos"} for p in d["people"]]})
    if d.get("facts"):
        blocks.append({"type": "cards", "title": "fatos", "items": [{"title": f["text"], "tag": _g(f.get("entity"), "name", default=f.get("layer", ""))} for f in d["facts"][:12]]})
    docs = d.get("documents") or d.get("stories") or []
    if docs:
        blocks.append({"type": "cards", "title": "histórias", "items": [{"title": x.get("title", ""), "text": (x.get("text") or "")[:160]} for x in docs[:6]]})
    if not blocks:
        blocks.append({"type": "text", "text": "Não encontrei nada na memória sobre isso."})
    return {"visao": "busca", "title": f"“{consulta}”", "subtitle": "o que a memória lembra", "accent": PALETTE[5], "blocks": blocks}


def _resolve_person(who: Any) -> int:
    if who in (None, ""):
        raise pt.PanelError(400, "faltou dizer de quem")
    if str(who).isdigit():
        return int(who)
    people = pt.get("/api/brain/overview").get("people", [])
    w = str(who).strip().lower()
    for p in people or []:
        if w in (p.get("name", "").lower(), *(a.lower() for a in p.get("aliases", []))):
            return p["id"]
    for p in people or []:
        if w in p.get("name", "").lower():
            return p["id"]
    raise pt.PanelError(404, f"não conheço ninguém chamado {who}")


def pessoa(pessoa: Any = None, **_: Any) -> dict:
    pid = _resolve_person(pessoa)
    d = pt.get(f"/api/brain/people/{pid}")
    e = d["entity"]
    blocks: list[dict] = [{"type": "person", "name": e["name"], "relation": e.get("relation") or "", "gender": e.get("gender") or "",
                           "notes": e.get("notes") or "", "attributes": e.get("attributes") or {}, "is_owner": bool(e.get("is_owner")),
                           "stats": [{"label": "fatos", "value": len(d.get("facts", []))}, {"label": "histórias", "value": len(d.get("documents", []))},
                                     {"label": "citações", "value": len(d.get("mentioned_in", []))}, {"label": "laços", "value": len(d.get("relatives", []))}]}]
    if d.get("relatives"):
        blocks.append({"type": "tags", "title": "família e laços", "items": [f"{r['name']} · {r['how']}" for r in d["relatives"]]})
    if d.get("facts"):
        blocks.append({"type": "cards", "title": "o que sei", "items": [{"title": f["text"], "tag": "privado" if f.get("sensitivity") == "privada" else f.get("layer", "")} for f in d["facts"][:12]]})
    if d.get("documents"):
        blocks.append({"type": "timeline", "title": "histórias", "items": [{"title": x.get("title", ""), "text": (x.get("text") or "")[:180], "when": x.get("when") or ""} for x in d["documents"][:6]]})
    if d.get("history"):
        blocks.append({"type": "timeline", "title": "o que mudou (versões antigas)", "items": [{"title": f["text"], "when": "antes"} for f in d["history"][:6]]})
    return {"visao": "pessoa", "title": e["name"], "subtitle": e.get("relation") or "", "accent": PALETTE[1], "blocks": blocks}


def perfil(**_: Any) -> dict:
    d = pt.get("/api/profile")
    p = d["profile"]
    traits = p.get("traits", {})
    return {"visao": "perfil", "title": "Minha personalidade", "subtitle": d.get("summary", ""), "accent": PALETTE[4], "blocks": [
        {"type": "radar", "title": "traços", "axes": [{"label": k, "value": v} for k, v in traits.items()]},
        {"type": "bars", "title": "ajustes", "items": [{"label": "humanidade", "value": p.get("humanity", 0)}, {"label": "inteligência", "value": p.get("intelligence", 0)},
                                                       {"label": "tamanho das respostas", "value": p.get("verbosity", 0)}], "max": 100},
        {"type": "tags", "title": "voz e jeito", "items": [f"voz {p.get('voice')}", f"velocidade {p.get('speed')}", f"personalidade {p.get('personality')}"]},
        *([{"type": "text", "text": p["custom_instructions"]}] if p.get("custom_instructions") else [])]}


def emocoes(**_: Any) -> dict:
    d = pt.get("/api/emotion")
    m = d.get("mood", {})
    blocks: list[dict] = [{"type": "kpis", "items": [
        {"label": "humor", "value": m.get("label", "—")}, {"label": "valência", "value": round(float(m.get("valence", 0)) * 100), "suffix": "%"},
        {"label": "energia", "value": round(float(m.get("energy", 0)) * 100), "suffix": "%"}]}]
    for r in d.get("relationships", [])[:6]:
        name = _g(r, "name", default=_g(r.get("entity", {}), "name", default="?"))
        blocks.append({"type": "radar", "title": f"vínculo com {name}", "axes": [
            {"label": "afeição", "value": _pct(r.get("affection"))}, {"label": "confiança", "value": _pct(r.get("trust"))},
            {"label": "intimidade", "value": _pct(r.get("familiarity"))}, {"label": "diversão", "value": _pct(r.get("amusement"))},
            {"label": "orgulho", "value": _pct(r.get("pride"))}, {"label": "mágoa", "value": _pct(r.get("hurt"))}]})
    ev = d.get("events", [])
    if ev:
        blocks.append({"type": "timeline", "title": "o que marcou", "items": [{"title": e.get("kind", ""), "text": e.get("note", ""), "when": _ago(e.get("ts"))} for e in ev[:8]]})
    return {"visao": "emocoes", "title": "Como eu me sinto", "subtitle": m.get("label", ""), "accent": PALETTE[1], "blocks": blocks}


def sentimento(**_: Any) -> dict:
    d = pt.get("/api/affect")
    s = d.get("state", {})
    return {"visao": "sentimento", "title": "Sentimento percebido", "subtitle": (d.get("speaker") or {}).get("name", ""), "accent": PALETTE[7], "blocks": [
        {"type": "kpis", "items": [{"label": "agora", "value": s.get("label", "neutro")}, {"label": "valência", "value": round(float(s.get("valence", 0)) * 100), "suffix": "%"},
                                    {"label": "ativação", "value": round(float(s.get("arousal", 0)) * 100), "suffix": "%"},
                                    {"label": "confiança", "value": round(float(s.get("confidence", 0)) * 100), "suffix": "%"}]},
        *([{"type": "bars", "title": "pontuação por emoção", "items": [{"label": k, "value": round(float(v) * 100)} for k, v in (s.get("scores") or {}).items()], "max": 100}] if s.get("scores") else []),
        *([{"type": "tags", "title": "pistas", "items": [str(c) for c in s.get("cues", [])]}] if s.get("cues") else [])]}


def evolucao(**_: Any) -> dict:
    d = pt.get("/api/evolution")
    sm = d.get("self_model", {})
    blocks: list[dict] = [{"type": "kpis", "items": [{"label": "ciclos", "value": sm.get("cycles", 0)}, {"label": "princípios", "value": len(sm.get("principles", []))},
                                                      {"label": "regras", "value": len(sm.get("rules", []))}, {"label": "travas", "value": len(sm.get("locks", []))}]}]
    if sm.get("anchors"):
        blocks.append({"type": "radar", "title": "âncoras de personalidade", "axes": [{"label": k.replace("traits.", ""), "value": v} for k, v in sm["anchors"].items()]})
    if sm.get("principles"):
        blocks.append({"type": "cards", "title": "princípios aprendidos", "items": [{"title": _g(x, "text", default=str(x)), "tag": f"#{x.get('id', '')}" if isinstance(x, dict) else ""} for x in sm["principles"][:10]]})
    if sm.get("rules"):
        blocks.append({"type": "cards", "title": "regras de ambiente", "items": [{"title": _g(x, "text", "name", default=str(x)), "tag": "ligada" if x.get("enabled", True) else "desligada"} for x in sm["rules"][:10] if isinstance(x, dict)]})
    return {"visao": "evolucao", "title": "Auto-evolução", "subtitle": "ligada" if d.get("enabled") else "desligada", "accent": PALETTE[6], "blocks": blocks}


def conversas(limite: int = 30, **_: Any) -> dict:
    d = pt.get("/api/log", limit=max(1, min(int(limite or 30), 100)))
    eps = d.get("episodes", [])
    return {"visao": "conversas", "title": "Conversas recentes", "subtitle": f"{len(eps)} falas", "accent": PALETTE[3], "blocks": [
        {"type": "timeline", "items": [{"title": e.get("speaker") or e.get("role", ""), "text": e.get("text", ""), "when": _ago(e.get("ts")), "side": e.get("role")} for e in reversed(eps)]}
        if eps else {"type": "text", "text": "Ainda não conversamos."}]}


def aparelhos(**_: Any) -> dict:
    d = pt.get("/api/home/devices")
    devs = d.get("devices", [])
    return {"visao": "aparelhos", "title": "Aparelhos da casa", "subtitle": f"{len(devs)} pareados", "accent": PALETTE[2], "blocks": [
        {"type": "cards", "items": [{"title": x.get("name") or x.get("label") or x.get("id", ""), "text": _g(x, "kind", "ua", default=""), "tag": _g(x, "owner_name", "owner", default="")} for x in devs]}
        if devs else {"type": "text", "text": "Nenhum aparelho pareado ainda."}]}


def parental(**_: Any) -> dict:
    d = pt.get("/api/parental")
    kids = d.get("children", [])
    blocks: list[dict] = [{"type": "kpis", "items": [{"label": "crianças", "value": len(kids)}, {"label": "regras", "value": len(d.get("global_rules", []))}]}]
    if kids:
        blocks.append({"type": "cards", "title": "crianças", "items": [{"title": _g(k, "name", default="?"), "text": ", ".join(k.get("interests", [])), "tag": f"{k.get('age', '')} anos"} for k in kids]})
    if d.get("global_rules"):
        blocks.append({"type": "cards", "title": "regras", "items": [{"title": r.get("text", ""), "tag": "ativa" if r.get("active", True) else "pausada"} for r in d["global_rules"]]})
    return {"visao": "parental", "title": "Modo criança", "subtitle": "ligado" if d.get("enabled") else "desligado", "accent": PALETTE[2], "blocks": blocks}


def corpo(**_: Any) -> dict:
    d = pt.get("/api/body")
    pose = d.get("pose", {})
    return {"visao": "corpo", "title": "Meu corpo", "subtitle": f"emoção {d.get('emotion', '')} · {d.get('driver', {}).get('driver', '')}", "accent": PALETTE[7], "blocks": [
        {"type": "kpis", "items": [{"label": "energia", "value": round(float(d.get("energy", 0)) * 100), "suffix": "%"}, {"label": "comandos", "value": d.get("commands", 0)},
                                    {"label": "gesto", "value": d.get("gesture") or "—"}]},
        {"type": "bars", "title": "articulações (graus)", "items": [{"label": k.replace("_", " "), "value": round(abs(float(v)), 1)} for k, v in pose.items() if isinstance(v, (int, float))]}]}


def sistema(**_: Any) -> dict:
    d = pt.get("/api/state")
    v = d.get("voice", {})
    return {"visao": "sistema", "title": "Estado do Bip", "subtitle": d.get("robot", ""), "accent": PALETTE[0], "blocks": [
        {"type": "kpis", "items": [{"label": "modo", "value": d.get("mode", "")}, {"label": "emoção", "value": d.get("emotion", "")},
                                    {"label": "voz", "value": v.get("mode", "")}, {"label": "presentes", "value": len(d.get("presence", []))}]},
        *([{"type": "tags", "title": "quem está aqui", "items": [p.get("label", "") for p in d["presence"]]}] if d.get("presence") else [])]}


# ------------------------------------------------------------------------------------------------ automático
def auto_visual(data: Any, title: str = "") -> dict:
    """Desenha QUALQUER JSON do painel: números viram KPIs, listas de objetos viram tabela/cartões, mapas de números viram barras."""
    blocks: list[dict] = []

    def scalar(v: Any) -> bool:
        return isinstance(v, (str, int, float, bool)) or v is None

    def walk(name: str, v: Any, depth: int) -> None:
        if len(blocks) >= 14:
            return
        if isinstance(v, dict):
            nums = {k: x for k, x in v.items() if isinstance(x, (int, float)) and not isinstance(x, bool)}
            if len(nums) >= 2 and len(nums) >= len(v) / 2:
                blocks.append({"type": "bars" if max(abs(x) for x in nums.values()) > 5 or len(nums) > 6 else "kpis", "title": name, **(
                    {"items": [{"label": k, "value": x} for k, x in nums.items()]})})
            tags = [f"{k}: {x}" for k, x in v.items() if isinstance(x, (str, bool)) and len(str(x)) < 60 and k not in nums]
            if tags:
                blocks.append({"type": "tags", "title": name if not nums else "", "items": tags[:16]})
            if depth < 3:
                for k, x in v.items():
                    if isinstance(x, (dict, list)) and x:
                        walk(k, x, depth + 1)
        elif isinstance(v, list) and v:
            if all(isinstance(x, dict) for x in v):
                cols = [k for k in v[0] if scalar(v[0].get(k))][:6]
                if cols:
                    blocks.append({"type": "table", "title": name, "columns": cols, "rows": [[_short(x.get(c)) for c in cols] for x in v[:30]]})
            elif all(scalar(x) for x in v):
                blocks.append({"type": "tags", "title": name, "items": [str(x) for x in v[:30]]})

    walk(title or "dados", data, 0)
    if not blocks:
        blocks.append({"type": "text", "text": _short(data, 600) or "Sem dados."})
    return {"visao": "painel", "title": title or "Painel", "subtitle": "", "accent": PALETTE[3], "blocks": blocks}


def _short(v: Any, n: int = 80) -> str:
    s = "" if v is None else str(v)
    return s if len(s) <= n else s[: n - 1] + "…"


def _ago(ts: Any) -> str:
    try:
        sec = max(0.0, time.time() - float(ts))
    except (TypeError, ValueError):
        return str(ts or "")
    if sec < 90:
        return "agora"
    if sec < 3600:
        return f"há {int(sec // 60)} min"
    if sec < 86400:
        return f"há {int(sec // 3600)} h"
    return f"há {int(sec // 86400)} d"


BUILDERS = {"grafo_relacoes": grafo_relacoes, "memoria": memoria, "busca": busca, "pessoa": pessoa, "perfil": perfil, "emocoes": emocoes,
            "sentimento": sentimento, "evolucao": evolucao, "conversas": conversas, "aparelhos": aparelhos, "parental": parental,
            "corpo": corpo, "sistema": sistema}

_BLOCK_TYPES = {"graph", "kpis", "bars", "donut", "radar", "line", "heat", "timeline", "cards", "table", "person", "text", "tags"}


def sanitize_blocks(blocks: Any) -> list[dict]:
    """Blocos montados pelo próprio modelo: só tipos conhecidos, só dados (JSON), tamanhos limitados."""
    out: list[dict] = []
    for b in (blocks if isinstance(blocks, list) else [])[:12]:
        if isinstance(b, dict) and b.get("type") in _BLOCK_TYPES:
            out.append(b)
    return out


def build(visao: str = "", *, consulta: str = "", pessoa: Any = None, caminho: str = "", titulo: str = "", blocos: Any = None, limite: int = 30) -> dict:
    """Ponto de entrada. `visao` conhecida → construtor sob medida; `caminho` (GET do painel) → desenho automático; `blocos` → o que o
    modelo montou. Levanta `PanelError` se não der."""
    v = (visao or "").strip().lower()
    spec: dict
    if blocos:
        bl = sanitize_blocks(blocos)
        if not bl:
            raise pt.PanelError(400, "blocos inválidos; tipos: " + ", ".join(sorted(_BLOCK_TYPES)))
        spec = {"visao": "livre", "title": titulo or "Bip", "subtitle": "", "accent": PALETTE[0], "blocks": bl}
    elif v in BUILDERS:
        spec = BUILDERS[v](consulta=consulta, pessoa=pessoa, limite=limite)
    elif caminho or v == "painel":
        cam = caminho or ""
        why = pt.check_request("GET", cam)
        if why:
            raise pt.PanelError(400, why)
        spec = auto_visual(pt.get(cam), titulo or cam.rsplit("/", 1)[-1].replace("_", " ") or "painel")
    else:
        raise pt.PanelError(400, "visão desconhecida; use uma de: " + ", ".join(VISOES) + " (ou `caminho`/`blocos`)")
    if titulo and spec.get("visao") != "livre":
        spec["title"] = titulo
    spec["ts"] = time.time()
    return spec
