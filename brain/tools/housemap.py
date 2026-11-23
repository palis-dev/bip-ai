"""A planta da casa (`brain/map3d`): o Bip sabe onde ficam os cômodos, os móveis e as coisas.

Uma ferramenta só, `mapa_casa`, sobre a casa principal da tela Casa 3D (a que o dono montou a partir do vídeo):
- `onde`     onde fica um móvel ou objeto ("onde fica o aspirador?") — cômodo e posição, do jeito de quem entra nele;
- `comodo`   o que há num cômodo, o tamanho e com quem ele liga;
- `resumo`   a casa inteira: ambientes e áreas;
- `mostrar`  põe a planta baixa na tela de quem pediu (com o móvel procurado destacado, se houver `objeto`).

Por padrão é para quem o Bip conhece (`casa`): a planta de casa não é para uma visita. O dono muda no painel.
"""

from __future__ import annotations

import time
from pathlib import Path

from .registry import Tool, ToolContext, ToolResult

KEEP_IMAGES = 4


def _maps(ctx: ToolContext):
    return getattr(ctx.agent.tools, "maps", None)


def _find_room(plan: dict, name: str) -> dict | None:
    from brain.map3d.catalog import norm_key, resolve_room_type

    q = norm_key(name)
    if not q:
        return None
    rooms = plan.get("rooms") or []
    for r in rooms:
        if norm_key(r["name"]) == q or r["id"] == q.replace(" ", "_"):
            return r
    for r in rooms:
        n = norm_key(r["name"])
        if n and (q in n or n in q):  # um nome sem letra nenhuma ("?!") cabia em qualquer pergunta
            return r
    kind = resolve_room_type(q)
    return next((r for r in rooms if r["type"] == kind), None) if kind != "outro" else None


def _show(ctx: ToolContext, meta: dict, plan: dict, hits: list | None = None) -> str:
    """Desenha a planta, guarda na pasta do Bip e manda o cartão para a tela, com os móveis achados (`hits`) destacados.
    Devolve o caminho relativo. A imagem é de UM pavimento: o do móvel achado — no pavimento padrão (o primeiro, a garagem
    de um sobrado), a geladeira da cozinha de cima ficava fora da imagem e o destaque não aparecia."""
    level = hits[0][0].get("level") if hits else None
    data = _maps(ctx).plan_png(meta["id"], width=1200, highlight={it["id"] for _room, it in hits} if hits else None, level=level)
    folder = Path(ctx.agent.tools.workspace) / "casa3d"
    folder.mkdir(parents=True, exist_ok=True)
    # com os milésimos: duas plantas no mesmo segundo ("onde fica a geladeira? e o sofá?") tinham o mesmo nome, e o segundo cartão
    # apagava a imagem do primeiro
    now = time.time()
    stamp = f"{time.strftime('%Y%m%d-%H%M%S', time.localtime(now))}-{int(now * 1000) % 1000:03d}"
    name, n = f"planta-{stamp}.png", 1
    while (folder / name).exists():
        name, n = f"planta-{stamp}-{n}.png", n + 1
    (folder / name).write_bytes(data)
    for old in sorted(folder.glob("planta-*.png"))[:-KEEP_IMAGES]:
        old.unlink(missing_ok=True)
    rel = f"casa3d/{name}"
    title = meta.get("name") or "Planta da casa"
    levels = [lv for lv in plan.get("levels") or [] if isinstance(lv, dict)]
    if len(levels) > 1:  # a casa de mais de um pavimento: o título diz qual está na imagem
        shown = next((lv for lv in levels if lv.get("id") == level), levels[0])
        title = f"{title} — {shown.get('name') or shown.get('id')}"
    ctx.agent.tools.announce({"kind": "mostrar", "device_id": getattr(ctx.device, "id", None), "who": ctx.who,
                              "card": {"type": "imagem", "title": title, "image": f"/api/tools/files/{rel}"}})
    return rel


def mapa_casa(ctx: ToolContext, args: dict) -> ToolResult:
    from brain.map3d.catalog import resolve_type
    from brain.map3d.errors import MapError
    from brain.map3d.schema import describe_plan, describe_room, find_in_plan, where_in_room

    maps = _maps(ctx)
    found = maps.principal_plan() if maps is not None else None
    if found is None:
        return ToolResult("ainda não há planta da casa: o dono monta em Casa 3D, no painel, a partir de um vídeo. Diga isso com simplicidade.",
                          ok=False, summary="sem planta")
    meta, plan = found
    acao = str(args.get("acao") or "onde").lower()
    objeto = " ".join(str(args.get("objeto") or "").split())
    comodo = " ".join(str(args.get("comodo") or "").split())
    data: dict = {}
    try:
        if acao == "resumo":
            return ToolResult(describe_plan(plan), summary=f"{len(plan.get('rooms') or [])} ambientes")
        if acao == "comodo":
            room = _find_room(plan, comodo or objeto)
            if room is None:
                names = ", ".join(r["name"] for r in plan.get("rooms") or [])
                return ToolResult(f"não achei esse cômodo na planta. Os que existem: {names}.", ok=False, summary="cômodo não encontrado")
            return ToolResult(describe_room(plan, room), summary=room["name"])
        if acao == "mostrar":
            hits = find_in_plan(plan, objeto, limit=3) if objeto else []
            data["file"] = _show(ctx, meta, plan, hits)
            extra = (f" Destaquei {hits[0][1]['label']}, que fica em {hits[0][0]['name']}." if hits else "")
            return ToolResult(f"A planta da casa está na tela.{extra}", data=data, summary="planta na tela")
        # onde
        if not objeto:
            return ToolResult("diga o que procurar (objeto).", ok=False, summary="sem objeto")
        room = _find_room(plan, objeto)
        hits = find_in_plan(plan, objeto)
        # perguntaram por um cômodo ("onde fica a lavanderia?"): quem pergunta pela cozinha não quer ouvir da "pia da cozinha"
        if room is not None and (not hits or not resolve_type(objeto, "")):
            return ToolResult(describe_room(plan, room, max_items=4), summary=room["name"])
        if not hits:
            return ToolResult(f"não há “{objeto}” na planta da casa. Não invente: diga que não sabe onde está, ou pergunte em que cômodo costuma ficar.",
                              ok=False, summary=f"sem {objeto}")
        if args.get("mostrar"):
            data["file"] = _show(ctx, meta, plan, hits[:3])
        lines = [f"{it['label']}: {r['name']}, {where_in_room(r, it)}" for r, it in hits[:4]]
        return ToolResult("Na planta da casa — " + "; ".join(lines) + ". ('de quem entra' = parado na porta do cômodo, olhando para dentro.)",
                          data=data, summary=f"{hits[0][1]['label']} → {hits[0][0]['name']}")
    except MapError as exc:
        return ToolResult(f"{exc}. Diga isso com simplicidade.", ok=False, summary=str(exc)[:120])
    except ImportError:
        return ToolResult("não consegui desenhar a planta agora (falta o Pillow no notebook); descreva em palavras.", ok=False, summary="sem Pillow")


def register(reg) -> None:
    S = {"type": "string"}

    def available() -> str | None:
        maps = getattr(reg, "maps", None)
        try:
            return None if maps is not None and maps.principal_id() is not None else "nenhuma planta ainda (painel › Casa 3D)"
        except Exception:  # noqa: BLE001
            return "Casa 3D indisponível"

    reg.register(Tool("mapa_casa", "Planta da casa", "Consulta a planta 3D da casa: onde ficam os cômodos, os móveis e os objetos. "
                      "acao=onde diz em que cômodo e em que lugar dele está um móvel ou objeto (`objeto`: 'geladeira', 'guarda-roupa da Larissa'); "
                      "acao=comodo descreve um cômodo (`comodo`); acao=resumo lista os ambientes e as áreas; acao=mostrar põe a planta na tela.",
                      {"type": "object", "properties": {
                          "acao": {"type": "string", "enum": ["onde", "comodo", "resumo", "mostrar"]},
                          "objeto": {**S, "description": "o móvel ou objeto procurado"},
                          "comodo": {**S, "description": "nome do cômodo (ex.: cozinha, quarto do Theo)"},
                          "mostrar": {"type": "boolean", "description": "com acao=onde, também põe a planta na tela com o objeto destacado"}},
                       "required": ["acao"]}, mapa_casa, level="casa", category="casa", icon="🗺️", timeout_s=20.0, available=available))
