"""Vigias das câmeras pela conversa (`brain/home/camwatch.py`): a pessoa pede, o Bip agenda, confere e conta depois.

`vigia`:
- `criar`     "fique a noite vendo quais gatos usam a caixa de areia da sala" / "toda noite a partir das 22h, qualquer movimento
              na câmera da sala: veja se é um gato e se está na caixa" — onde (`camera`), quando (`dias`, `das`, `ate`, `so_hoje`,
              `valido_ate`), o gatilho (`gatilho` movimento ou intervalo, `a_cada_min`, `intervalo_s`), o que conferir
              (`conferir`), o que fazer quando acontecer (`aviso`: anotar, mostrar, avisar ou decidir), `guardar_foto`,
              `relatorio` (fim da janela ou uma hora) e `apontar` (girar a câmera até um objeto no começo de cada janela);
- `listar`    as vigias que existem e quais valem agora;
- `relatorio` o que uma vigia registrou ("quais gatos usaram a caixa?") — com `mostrar`, a foto do último registro vai para a tela;
- `editar`, `pausar`, `retomar`, `apagar`;
- `memoria`   o que o Bip já viu por cada câmera (a cena de agora há pouco e os objetos que ele sabe que estão lá);
- `memorizar` olha agora e guarda os objetos da cena — ou, com `objeto`, guarda o que a pessoa contou ("a caixa de areia
              fica na câmera da sala"); `esquecer` apaga um objeto que ele aprendeu errado.

O nível de aviso vem da pessoa: sem ela pedir para ser avisada, uma vigia só ANOTA. Por padrão é para quem o Bip conhece (`casa`).
"""

from __future__ import annotations

import time
from datetime import datetime

from .registry import Tool, ToolContext, ToolResult

LEVEL_SAY = {"anotar": "só anoto (sem avisar ninguém)", "mostrar": "ponho a foto na tela, sem som", "avisar": "aviso em voz alta",
             "decidir": "eu decido na hora se anoto, mostro ou aviso"}


def _watch(ctx: ToolContext):
    return getattr(ctx.agent.tools, "watch", None)


def _text(args: dict, key: str, size: int = 200) -> str:
    return " ".join(str(args.get(key) or "").split())[:size]


def _cameras(watch, args: dict, *hints: str) -> tuple[list[str], str]:
    """As câmeras do pedido: a que foi dita; sem dizer, a única que existe, ou a que já viu o objeto de que falam, ou todas."""
    from brain.home.ipcam import CameraError, fold

    hub = watch.hub
    if hub is None or not len(hub):
        raise CameraError("nenhuma câmera no cadastro (o dono adiciona em Câmeras, no painel)")
    name = _text(args, "camera", 60)
    if name and fold(name) not in ("todas", "todos", "qualquer", "qualquer uma"):
        cam = hub.get(name)
        if cam is None:
            raise CameraError(f"não conheço a câmera “{name}”. Existem: {', '.join(hub.names())}")
        return [cam.id], cam.label
    if len(hub) == 1 and not name:
        return [hub.cameras[0].id], hub.cameras[0].label
    if not name:
        cam = watch.camera_for(" ".join(hints))
        if cam is not None:
            return [cam.id], cam.label
    return [], "todas as câmeras"


def _fields(args: dict, *, creating: bool) -> dict:
    """Os campos de uma vigia a partir dos argumentos (só os que vieram, na edição)."""
    from brain.home.camwatch import LEVELS, TRIGGERS, parse_days, parse_hhmm
    from brain.home.ipcam import fold

    out: dict = {}
    if creating or "dias" in args:
        out["days"] = parse_days(args.get("dias"))
    if creating or "das" in args or "ate" in args:
        start, end = parse_hhmm(args.get("das")), parse_hhmm(args.get("ate"))
        if start and not end:
            end = "06:00" if start >= "18:00" else "23:59"  # "a partir das 22h": a noite inteira
        if end and not start:
            start = "00:00"
        out["start"], out["end"] = start, end
    if creating or "so_hoje" in args:
        out["once"] = bool(args.get("so_hoje"))
    if args.get("valido_ate"):
        try:
            out["until"] = datetime.fromisoformat(str(args["valido_ate"]).strip()).timestamp()
        except ValueError:
            raise ValueError("valido_ate precisa ser uma data como 2026-12-31 ou 2026-12-31T08:00") from None
    trigger = fold(_text(args, "gatilho", 20))
    if trigger:
        out["trigger"] = trigger if trigger in TRIGGERS else "movimento"
    if args.get("a_cada_min") is not None:
        out["every_min"] = max(1, min(720, int(float(args["a_cada_min"]))))
        out.setdefault("trigger", "intervalo")
    level = fold(_text(args, "aviso", 20))
    if level:
        out["level"] = level if level in LEVELS else "anotar"
    if args.get("intervalo_s") is not None:
        out["cooldown_s"] = max(15, min(3600, int(float(args["intervalo_s"]))))
    if "guardar_foto" in args:
        out["photo"] = bool(args.get("guardar_foto"))
    if "relatorio" in args:
        rep = fold(_text(args, "relatorio", 20))
        out["report"] = "fim" if rep.startswith("fim") or rep in ("final", "ao fim", "no fim") else parse_hhmm(rep)
    if "relatorio_falado" in args:
        out["report_speak"] = bool(args.get("relatorio_falado"))
    if "apontar" in args:
        out["aim"] = _text(args, "apontar", 80)
    return out


def _describe(watch, rule, *, now_active: bool | None = None) -> str:
    hub = watch.hub
    cams = ", ".join(c.label for c in (hub.cameras if hub is not None else []) if rule.covers(c.id)) or "nenhuma câmera"
    trig = f"a cada {rule.every_min} min" if rule.trigger == "intervalo" else f"a cada movimento (no máximo uma conferência a cada {rule.cooldown_s} s)"
    extra = (f"; relatório {'falado' if rule.report_speak else 'na tela'} " + ("no fim" if rule.report == "fim" else f"às {rule.report}")) if rule.report else ""
    extra += f"; aponta para {rule.aim} no começo" if rule.aim else ""
    state = "" if rule.enabled else " [pausada]"
    if now_active:
        state += " [valendo agora]"
    return (f"“{rule.name}”{state} — {cams}, {rule.when()}, {trig}; confiro: {rule.check}; quando acontece: {LEVEL_SAY.get(rule.level, rule.level)}"
            f"{extra}; {len(rule.hits)} registro(s) [id {rule.id}]")


def _one(watch, args: dict):
    """A vigia de que falam (`qual`): a única que casa; None se nenhuma ou várias."""
    hits = watch.find(_text(args, "qual", 80))
    return (hits[0] if len(hits) == 1 else None), hits


def vigia(ctx: ToolContext, args: dict) -> ToolResult:
    from brain.home.ipcam import CameraError

    watch = _watch(ctx)
    if watch is None:
        return ToolResult("as vigias das câmeras estão desligadas", ok=False)
    acao = str(args.get("acao") or "listar").lower()
    try:
        if acao == "criar":
            check = _text(args, "conferir", 240)
            if not check:
                return ToolResult("diga o que a vigia deve conferir (conferir), ex.: 'é um gato? está dentro da caixa de areia? de que cor é?'", ok=False)
            cams, label = _cameras(watch, args, _text(args, "apontar"), check)
            fields = _fields(args, creating=True)
            name = _text(args, "nome", 60) or check[:48]
            rule = watch.add(name=name, check=check, cameras=cams, by=ctx.who if ctx.known else "", by_id=getattr(ctx.speaker, "id", None) if ctx.known else None,
                             device_id=getattr(ctx.device, "id", None), **fields)
            live = rule.window(watch.now_local()) is not None
            listen = [watch.feed_state.get(c, {}) for c in (cams or [c.id for c in watch.cameras()])]
            deaf = "" if any(s.get("ok") for s in listen) or not watch.s.camwatch_enabled or rule.trigger == "intervalo" else \
                " Atenção: ainda não estou recebendo os avisos de movimento dessa câmera; se continuar assim, diga à pessoa."
            return ToolResult(f"Vigia criada: {_describe(watch, rule, now_active=live)}." + (" Já está valendo." if live else " Começa na próxima janela.") + deaf
                              + " Conte em uma frase o que ficou combinado. Se a pessoa não pediu para ser avisada, não prometa aviso: diga que "
                              "você vai anotando e conta quando ela perguntar.", data={"rule": rule.public()}, summary=f"vigia: {rule.name}")
        if acao == "listar":
            rules = watch.find("")
            if not rules:
                return ToolResult("nenhuma vigia criada. (Sem vigia, o movimento das câmeras só atualiza a sua memória.)", summary="nenhuma")
            active = {r.id for r in watch.active()}
            return ToolResult("Vigias:\n" + "\n".join("- " + _describe(watch, r, now_active=r.id in active) for r in rules),
                              data={"rules": [r.public() for r in rules]}, summary=f"{len(rules)} vigia(s)")
        if acao in ("memoria", "memorizar", "esquecer"):
            return _memory(ctx, watch, acao, args)
        rule, hits = _one(watch, args)
        if rule is None:
            if not hits:
                return ToolResult("não achei essa vigia" + (f" (“{_text(args, 'qual')}”)" if args.get("qual") else "") + "; chame acao=listar para ver as que existem", ok=False)
            if acao != "relatorio":
                return ToolResult("há mais de uma vigia com esse nome: " + "; ".join(f"“{r.name}” [id {r.id}]" for r in hits) + ". Diga qual (use o id).", ok=False)
        if acao == "relatorio":
            hours = float(args.get("horas") or 24)
            since = time.time() - max(0.25, min(24 * 30, hours)) * 3600
            texts, data = [], {}
            for r in hits:
                texts.append(watch.report(r, since))
                last = next((h for h in reversed(r.hits) if h["ts"] > since and h.get("file")), None)
                if args.get("mostrar") and last is not None:
                    ctx.agent.tools.announce({"kind": "mostrar", "device_id": getattr(ctx.device, "id", None), "who": ctx.who,
                                              "card": {"type": "imagem", "title": f"{r.name} · {datetime.fromtimestamp(last['ts']):%d/%m %H:%M}",
                                                       "image": f"/api/tools/files/{last['file']}"}})
                    data["file"] = last["file"]
            return ToolResult(" ".join(texts) + " Conte isso à pessoa com naturalidade (quem, quantas vezes, a que horas), sem ler a lista inteira.",
                              data=data, summary=texts[0][:120])
        assert rule is not None
        if acao == "pausar":
            watch.change(rule, enabled=False)
            return ToolResult(f"Pausei a vigia “{rule.name}”.", summary=f"pausou {rule.name}")
        if acao == "retomar":
            watch.change(rule, enabled=True)
            return ToolResult(f"Retomei a vigia “{rule.name}” ({rule.when()}).", summary=f"retomou {rule.name}")
        if acao == "apagar":
            watch.remove(rule)
            return ToolResult(f"Apaguei a vigia “{rule.name}” (os {len(rule.hits)} registros dela se foram junto).", summary=f"apagou {rule.name}")
        if acao == "editar":
            fields = _fields(args, creating=False)
            if _text(args, "conferir"):
                fields["check"] = _text(args, "conferir", 240)
            if _text(args, "nome"):
                fields["name"] = _text(args, "nome", 60)
            if args.get("camera"):
                fields["cameras"] = _cameras(watch, args)[0]
            if not fields:
                return ToolResult("diga o que mudar na vigia (dias, das, ate, aviso, conferir, relatorio…)", ok=False)
            watch.change(rule, **fields)
            return ToolResult(f"Vigia atualizada: {_describe(watch, rule)}.", data={"rule": rule.public()}, summary=f"editou {rule.name}")
        return ToolResult(f"ação desconhecida: {acao}", ok=False)
    except (CameraError, ValueError) as exc:
        return ToolResult(f"{exc}. Diga isso à pessoa com simplicidade.", ok=False, summary=str(exc)[:120])


def _memory(ctx: ToolContext, watch, acao: str, args: dict) -> ToolResult:
    hub = watch.hub
    if hub is None or not len(hub):
        return ToolResult("nenhuma câmera no cadastro", ok=False)
    name, objeto = _text(args, "camera", 60), _text(args, "objeto", 80)
    cam = hub.get(name) if name or len(hub) == 1 else (watch.camera_for(objeto) if objeto else None)
    if acao == "memoria":
        cams = [cam] if cam is not None else list(hub.cameras)
        lines = []
        for c in cams:
            scene = watch.memory.scene(c.id)
            items = [i["name"] for i in watch.memory.items(c.id)]
            maybe = [i["name"] for i in watch.memory.items(c.id, known=False) if not i.get("known")][:6]
            line = f"- {c.label}: " + (f"sei que mostra {', '.join(items)}" if items else "ainda não sei o que ela mostra")
            if maybe:
                line += f" (vi uma vez, sem certeza: {', '.join(maybe)})"
            if scene:
                line += f"; última cena ({datetime.fromtimestamp(scene['ts']):%d/%m %H:%M}): {scene['text']}"
            lines.append(line)
        return ToolResult("O que já vi pelas câmeras:\n" + "\n".join(lines), summary=f"memória de {len(cams)} câmera(s)")
    if cam is None:
        return ToolResult(f"de qual câmera? Existem: {', '.join(hub.names())}", ok=False)
    if acao == "esquecer":
        n = watch.memory.forget(cam.id, objeto)
        return ToolResult(f"Esqueci {n} objeto(s) da {cam.label}." if n else f"não tinha isso guardado na {cam.label}", ok=bool(n), summary=f"esqueceu {n}")
    if objeto:  # a pessoa contou o que a câmera mostra
        watch.learn(cam, [objeto], source="pessoa disse", sure=True)
        return ToolResult(f"Guardei: a {cam.label} mostra {objeto}. Quando pedirem para ver {objeto}, uso essa câmera.", summary=f"{cam.name}: {objeto}")
    out = watch.update(cam, sure=True)
    if not out["scene"]:
        return ToolResult(f"olhei pela {cam.label}, mas não consegui descrever a imagem agora", ok=False)
    return ToolResult(f"Olhei pela {cam.label}: {out['scene']} Guardei que ela mostra: {', '.join(out['items']) or 'nada que valha guardar'}.",
                      data=out, summary=f"{cam.name}: {len(out['items'])} objeto(s)")


def register(reg) -> None:
    S = {"type": "string"}
    B = {"type": "boolean"}
    reg.register(Tool(
        "vigia", "Vigias das câmeras",
        "Agenda e consulta VIGIAS: você fica de olho numa câmera da casa e confere algo a cada movimento (ou a cada tantos minutos), nos "
        "dias e horas combinados, e guarda o que viu. Use quando pedirem para ficar de olho, vigiar, acompanhar ou registrar algo por um "
        "tempo: 'fique a noite vendo quais gatos usam a caixa de areia' (acao=criar, conferir='é um gato? está dentro da caixa de areia? "
        "qual gato (cor)?', das='22h', ate='6h', so_hoje=true), 'toda noite depois das 22h…' (sem so_hoje). `aviso` só sobe de 'anotar' se a "
        "pessoa pedir para ver na tela ('mostrar') ou ser avisada em voz alta ('avisar'); 'decidir' deixa você escolher caso a caso. Para "
        "contar o que registrou ('quais gatos usaram a caixa?'), acao=relatorio. acao=memoria diz o que você já viu por cada câmera; "
        "acao=memorizar olha agora e guarda os objetos da cena (ou, com `objeto`, guarda o que a pessoa contou).",
        {"type": "object", "properties": {
            "acao": {"type": "string", "enum": ["criar", "listar", "relatorio", "editar", "pausar", "retomar", "apagar", "memoria", "memorizar", "esquecer"]},
            "nome": {**S, "description": "nome curto da vigia (ex.: gatos na caixa de areia)"},
            "conferir": {**S, "description": "o que conferir em cada imagem, em perguntas diretas (o que é, onde está, o que o identifica)"},
            "camera": {**S, "description": "nome ou cômodo da câmera; vazio = a única, ou a que já viu o objeto"},
            "dias": {**S, "description": "todos (padrão), úteis, fim de semana, ou os dias: seg, ter, qua, qui, sex, sab, dom"},
            "das": {**S, "description": "hora em que começa, ex.: 22h ou 22:30 (vazio = o dia todo)"},
            "ate": {**S, "description": "hora em que termina, ex.: 6h (pode ser no dia seguinte)"},
            "so_hoje": {**B, "description": "true = só a próxima janela (ex.: 'hoje à noite'); false = repete"},
            "valido_ate": {**S, "description": "data final, ex.: 2026-12-31"},
            "gatilho": {"type": "string", "enum": ["movimento", "intervalo"], "description": "movimento (padrão) ou intervalo (a cada a_cada_min)"},
            "a_cada_min": {"type": "number", "description": "com gatilho=intervalo: de quantos em quantos minutos olhar"},
            "intervalo_s": {"type": "number", "description": "com movimento: mínimo de segundos entre duas conferências (padrão 45)"},
            "aviso": {"type": "string", "enum": ["anotar", "mostrar", "avisar", "decidir"], "description": "o que fazer quando acontecer (padrão anotar)"},
            "guardar_foto": {**B, "description": "guardar a foto de cada registro (padrão true)"},
            "relatorio": {**S, "description": "resumo automático: 'fim' (quando a janela acaba) ou uma hora (ex.: 7h); vazio = só quando pedirem"},
            "relatorio_falado": {**B, "description": "o resumo automático é falado em voz alta (padrão: só aparece na tela)"},
            "apontar": {**S, "description": "objeto para onde girar a câmera no começo de cada janela (ex.: caixa de areia)"},
            "qual": {**S, "description": "id ou nome da vigia (relatorio, editar, pausar, retomar, apagar); vazio no relatorio = todas"},
            "horas": {"type": "number", "description": "relatorio: últimas quantas horas (padrão 24)"},
            "mostrar": {**B, "description": "relatorio: também põe na tela a foto do último registro"},
            "objeto": {**S, "description": "memorizar/esquecer: o objeto (ex.: caixa de areia)"}},
         "required": ["acao"]}, vigia, level="casa", category="casa", icon="🛡️", timeout_s=75.0,
        available=lambda: None if (getattr(reg, "cameras", None) is not None and len(reg.cameras)) else "nenhuma câmera no cadastro (painel › Câmeras)"))
