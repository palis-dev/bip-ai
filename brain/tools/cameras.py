"""O que o Bip vê e mostra: as câmeras da casa (`brain/home/ipcam.py`) e os próprios olhos dele.

`camera` — as câmeras de segurança:
- `ver`      tira uma foto de agora e o modelo de visão diz o que há nela (só a descrição volta para a conversa) — "tem alguém
             no quintal?", "o portão está aberto?";
- `mostrar`  a mesma foto vira um cartão na tela de quem pediu;
- `mover`    gira a câmera (esquerda, direita, cima, baixo; pouco, normal, muito);
- `listar`   quais câmeras existem;
- `procurar` "gira a câmera até achar a caixa de areia": começa uma ATIVIDADE em segundo plano (`activities.py`) que olha, gira e
             repete até achar o objeto ou varrer tudo; a ferramenta volta na hora e o Bip avisa quando terminar. A conversa segue
             e falar não corta a busca; `atividades` conta o andamento ou para.
Por padrão é para quem o Bip conhece (`casa`): uma visita não pede para ver a câmera do quarto. O dono muda no painel.

`mostrar_visao` — "tem uma mesa na sua frente?" → "tem, essa aqui": põe na tela a imagem que ele está vendo agora (os olhos
dele: a câmera do notebook ou a do aparelho por onde falam; sem olhos ligados, a câmera da casa, se houver uma só — ou a que
for pedida) e, com `pergunta`, responde olhando essa mesma imagem. Usar uma câmera da casa aqui obedece à permissão de `camera`.

As imagens mostradas ficam na pasta do Bip (`cameras/` e `visao/`), só as últimas de cada fonte.

Que modelo olha a imagem quem decide é o roteador de modelos (`brain/router/models.py`, decisões `camera.ver` e `camera.achou`).
De fábrica é o modelo LOCAL e nenhuma imagem sai do notebook. Se o dono ligar `ROBO_VISION_EGRESS` e listar a câmera em
`ROBO_VISION_EGRESS_CAMERAS`, a imagem dessa câmera DA CASA pode ir a um modelo maior (o remoto dele, a OpenAI): vão só o prompt
fixo, a pergunta sem nomes e o JPEG reduzido — nunca os olhos do próprio Bip (`mostrar_visao` sem câmera), nem com criança
pedindo ou presente, nem nomes, memória ou presença. Quando uma imagem sai, a resposta da ferramenta diz.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from pathlib import Path

from .registry import Tool, ToolContext, ToolResult

KEEP_PHOTOS = 6  # fotos guardadas por câmera na pasta do Bip (as mais velhas saem)
VISION_SYSTEM = ("Você é os olhos do robô numa câmera de segurança da casa. Responda primeiro, e direto, à pergunta (sim ou não, e onde na "
                 "imagem), em português, em até duas frases corridas, só com o que a imagem mostra. Se a pergunta for geral ('o que aparece?'), "
                 "diga em até três frases o que importa: pessoas (quantas, o que fazem), animais, veículos, portas e portões abertos ou fechados, "
                 "e se é dia ou noite. Sem listas nem itens que não existem na cena. Não invente nem identifique ninguém pelo rosto; se a imagem "
                 "estiver escura ou vazia, diga isso.")


def _hub(ctx: ToolContext):
    return getattr(ctx.agent.tools, "cameras", None)


def _pick(ctx: ToolContext, args: dict):
    from brain.home.ipcam import CameraError

    hub = _hub(ctx)
    if hub is None or not len(hub):
        raise CameraError("nenhuma câmera no cadastro (o dono adiciona em Câmeras, no painel)")
    cam = hub.get(args.get("camera"))
    if cam is None and not args.get("camera"):  # não disseram qual: a que já viu a coisa de que falam ("me mostra a caixa de areia")
        watch = getattr(ctx.agent.tools, "watch", None)
        cam = watch.camera_for(f"{args.get('objeto') or ''} {args.get('pergunta') or ''}") if watch is not None else None
    if cam is None:
        raise CameraError(f"qual câmera? Existem: {', '.join(hub.names())}")
    return cam


def _save(ctx: ToolContext, folder: str, name: str, frame) -> str:
    """Guarda a imagem na pasta do Bip (para o cartão na tela) e devolve o caminho relativo. Ficam só as últimas de cada fonte."""
    import cv2

    path = Path(ctx.agent.tools.workspace) / folder
    path.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "camera"
    file = f"{slug}-{time.strftime('%Y%m%d-%H%M%S')}.jpg"
    if not cv2.imwrite(str(path / file), frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85]):
        raise RuntimeError("não consegui guardar a imagem")
    for old in sorted(path.glob(f"{slug}-*.jpg"))[:-KEEP_PHOTOS]:
        old.unlink(missing_ok=True)
    return f"{folder}/{file}"


def _show(ctx: ToolContext, title: str, rel: str) -> None:
    ctx.agent.tools.announce({"kind": "mostrar", "device_id": getattr(ctx.device, "id", None), "who": ctx.who,
                              "card": {"type": "imagem", "title": f"{title[:1].upper()}{title[1:]} · {time.strftime('%H:%M')}",
                                       "image": f"/api/tools/files/{rel}"}})


def _leave_ok(ctx: ToolContext, cam) -> bool:
    """A imagem DESTA câmera da casa pode ir a um modelo fora do notebook, se a chave do dono deixar? Só câmera que o dono
    listou (`ROBO_VISION_EGRESS_CAMERAS`), só a pedido de alguém que o Bip reconheceu (voz desconhecida e visita não provocam
    saída, mesmo podendo usar a câmera), nunca com criança pedindo ou presente (na sala ou na câmera do aparelho da conversa),
    e nunca logo depois de o Bip ler a internet sem uma nova fala de uma pessoa (uma página não manda imagem para fora)."""
    from brain.home.ipcam import fold

    a = ctx.agent
    try:
        allowed = {fold(x) for x in str(getattr(a.s, "vision_egress_cameras", "") or "").split(",") if x.strip()}
        cfg = getattr(cam, "cfg", None)
        names = {fold(getattr(cam, "name", "")), fold(getattr(cfg, "room", "") or "")} - {""}
        if not ctx.known or a.tools.tainted(ctx.channel) or ("*" not in allowed and not (allowed & names)):
            return False
        if a.s.parental_enabled:
            seen = getattr(ctx.perception, "present", None)  # quem a câmera desta conversa (a do aparelho) está vendo
            ids = [eid for eid, _name in (seen() if callable(seen) else []) if eid is not None]
            with a.lock:  # o modo parental lê o banco
                people = [ctx.speaker, *(p.entity for p in a.presence), *(a.store.get_entity(i) for i in ids)]
                if any(e is not None and a.parental.is_child(e) for e in people):
                    return False
        return True
    except Exception:  # noqa: BLE001 - na dúvida, fica em casa
        return False


OUT_LABEL = {"remoto": "o seu servidor remoto", "nuvem": "a OpenAI"}


def _out_note(tiers: list[str]) -> str:
    """A frase que avisa a pessoa de que imagem(ns) saíram do notebook (vazia se nenhuma saiu)."""
    out = [t for t in tiers if t in OUT_LABEL]
    if not out:
        return ""
    where = " e ".join(dict.fromkeys(OUT_LABEL[t] for t in out))
    return f" (Para isso, {len(out)} {'imagens' if len(out) > 1 else 'imagem'} dessa câmera {'foram' if len(out) > 1 else 'foi'} para {where}; avise a pessoa se ela perguntar.)"


def _outside(agent, system: str, text: str, jpeg_b64: str) -> list[dict] | None:
    """As mensagens que podem sair do notebook — prompt fixo + texto SEM nomes + a imagem —, ou None se nada pode sair agora
    (a lista de nomes vem do banco: só é lida quando há para onde mandar)."""
    from brain.guard.privacy import anonymize
    from brain.llm.client import image_message

    if not agent.models.may_leave(image=True):
        return None
    with agent.lock:
        names = [n for e in agent.store.list_entities() for n in (e.name, *e.aliases)] + [agent.s.owner_name]
    return [{"role": "system", "content": system}, image_message(anonymize(text, names), jpeg_b64)]


def _describe(ctx: ToolContext, frame, question: str, *, leave: bool = False) -> tuple[str, list[str]]:
    """(o que a imagem mostra, os níveis de fora a que ela foi mandada) — decisão `camera.ver` do roteador de modelos.
    `leave`: esta imagem pode usar um nível de fora."""
    from brain.llm.client import image_message
    from brain.sim.camera import to_jpeg_b64

    a = ctx.agent
    jpeg = to_jpeg_b64(frame, a.s.vision_max_side)
    messages = [{"role": "system", "content": VISION_SYSTEM}, image_message(question, jpeg)]
    outside = _outside(a, VISION_SYSTEM, question, jpeg) if leave else None
    a.inflight += 1  # trabalhos de fundo esperam; a conversa não
    try:
        res = a.models.chat("camera.ver", messages, image=True, outside=outside, thinking=False, max_tokens=a.s.vision_max_tokens, timeout_s=45.0)
    finally:
        a.inflight -= 1
    return " ".join((res.text or "").split()), list((res.raw or {}).get("sent_out") or [])


# ----------------------------------------------------------------------------- procurar: olhar, girar, repetir
SEARCH_MAX_STEPS = 24  # posições olhadas, no máximo
SEARCH_TIMEOUT_S = 600.0
SEARCH_MAX_CHECKS = 6  # conferências num modelo maior por busca (teto de tempo e de gasto)
SEARCH_MAX_FAILS = 3  # falhas seguidas do modelo de visão antes de a busca desistir
SEARCH_RETRY_S = 8.0  # espera entre as tentativas (o disjuntor do modelo local reabre em 20 s)
SETTLE_S = 1.2  # a câmera para de balançar e o foco assenta
SAME_FRAME = 3.0  # diferença média (0–255) abaixo da qual a imagem não mudou: a câmera chegou no fim do curso
MAX_ROWS = 4  # faixas de altura varridas, no máximo
DIRECTION_STEP = {"esquerda": (-1, 0), "direita": (1, 0), "cima": (0, -1), "baixo": (0, 1)}
FIND_SYSTEM = "Você examina a imagem de uma câmera de segurança e responde apenas JSON válido."
# descrever ANTES de decidir: perguntando direto "tem X?", o modelo pequeno diz que sim até olhando para o teto (visto na iME 360 C
# com o Qwen 4B em 19/11/2026); com a descrição na frente ele só confirma o que de fato descreveu
FIND_PROMPT = ("Primeiro descreva o que realmente aparece na imagem; só depois diga se nela há: {objeto}. Responda só este JSON, nesta ordem: "
               '{{"vejo": "os objetos que aparecem e onde (teto, parede, chão, móveis), em até duas frases", "achou": true ou false, '
               '"lado": "esquerda" | "centro" | "direita", "altura": "cima" | "meio" | "baixo"}}. '
               "achou=true só se esse objeto estiver entre as coisas que você descreveu em `vejo`; se a imagem mostra outra coisa "
               "(só teto, só parede), achou=false. `lado` e `altura` dizem onde ele está na imagem (se não achou, tanto faz).")
_STOP = {"para", "com", "uma", "uns", "umas", "dos", "das", "que", "the", "este", "esta", "esse", "essa", "meu", "minha", "seu", "sua",
         "nos", "nas", "por", "aquele", "aquela"}
OPPOSITE = {"esquerda": "direita", "direita": "esquerda", "cima": "baixo", "baixo": "cima"}


def _parse_find(text: str) -> dict:
    """O JSON do modelo → {"valido", "achou", "duvida", "lado", "altura", "vejo"} (o que não vier ou vier torto vira o padrão)."""
    import json

    text = text or ""
    try:
        data = json.loads(text[text.index("{"): text.rindex("}") + 1])
    except ValueError:
        data = None
    valid = isinstance(data, dict) and isinstance(data.get("achou"), bool)
    data = data if isinstance(data, dict) else {}
    lado, altura = str(data.get("lado") or "centro").lower(), str(data.get("altura") or "meio").lower()
    return {"valido": valid, "achou": data.get("achou") is True, "duvida": data.get("duvida") is True,
            "lado": lado if lado in ("esquerda", "direita") else "centro", "altura": altura if altura in ("cima", "baixo") else "meio",
            "vejo": " ".join(str(data.get("vejo") or "").split())[:160]}


def _find(agent, frame, objeto: str, *, leave: bool = False, check: bool = True) -> dict:
    """`objeto` aparece no quadro, e onde? Decisão `camera.achou` do roteador de modelos: o modelo pequeno olha; se disse que
    achou ou ficou em dúvida (e `check`), um modelo maior confere a MESMA imagem e a palavra dele vale. Devolve o parse mais
    "nivel" (quem respondeu) e "conferido"."""
    from brain.home.ipcam import fold
    from brain.llm.client import image_message
    from brain.sim.camera import to_jpeg_b64

    jpeg = to_jpeg_b64(frame, agent.s.vision_max_side)
    prompt = FIND_PROMPT.format(objeto=objeto)
    messages = [{"role": "system", "content": FIND_SYSTEM}, image_message(prompt, jpeg)]
    outside = _outside(agent, FIND_SYSTEM, prompt, jpeg) if leave else None

    # o substantivo do pedido ("caixa" em "a caixa de areia do gato"): é ele que conta se aparecer na descrição
    head = next((w.rstrip("s") for w in re.findall(r"[a-z0-9]+", fold(objeto)) if len(w) >= 3 and w not in _STOP), "")

    def doubtful(res) -> bool:
        """Vale conferir num modelo maior? Todo "achei" do pequeno (ele encerra a busca), resposta torta, dúvida declarada,
        ou um "não achei" cuja descrição cita o objeto (ex.: cortado na borda)."""
        seen = _parse_find(res.text)
        return (seen["achou"] or seen["duvida"] or not seen["valido"]
                or (bool(head) and any(w.startswith(head) for w in re.findall(r"[a-z0-9]+", fold(seen["vejo"])))))

    agent.inflight += 1
    try:
        res = agent.models.chat("camera.achou", messages, image=True, outside=outside, verdict=doubtful if check else None,
                                thinking=False, json_mode=True, max_tokens=180, timeout_s=45.0)
    finally:
        agent.inflight -= 1
    raw = res.raw if isinstance(res.raw, dict) else {}
    out = _parse_find(res.text)
    checked = bool(raw.get("escalated"))
    tried = checked or bool(raw.get("climb_failed"))  # tentou conferir (deu certo ou o maior caiu): as duas contam para o teto
    if checked and not out["valido"] and raw.get("first") is not None:  # o maior respondeu torto: vale o que o pequeno disse
        out, checked = _parse_find(raw["first"].text), False
    return {**out, "nivel": str(raw.get("tier", "local")), "conferido": checked, "tentou": tried, "fora": list(raw.get("sent_out") or [])}


def _same_view(a, b) -> bool:
    """A imagem não mudou depois de girar (a câmera está no fim do curso)? Compara miniaturas borradas, sem o relógio da borda."""
    import cv2
    import numpy as np

    def small(f):
        g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
        h = g.shape[0]
        return cv2.GaussianBlur(cv2.resize(g[int(h * 0.1): int(h * 0.9)], (64, 48), interpolation=cv2.INTER_AREA), (5, 5), 0).astype(np.int16)

    return float(np.mean(np.abs(small(a) - small(b)))) < SAME_FRAME


def search_camera(agent, cam, objeto: str, act, *, start: str = "", settle: Callable[[float], None] = time.sleep,
                  max_steps: int = SEARCH_MAX_STEPS, leave: "bool | Callable[[], bool]" = False) -> dict:
    """A busca em si (roda em segundo plano): olha; se não achou, gira até um ponto de vista novo e olha de novo.

    A câmera não diz para onde aponta, então a varredura conta os passos que deram certo (um passo = uma casa numa grade
    imaginária) e sabe que chegou ao fim do curso quando a imagem para de mudar. Varre a faixa inteira (até os dois lados),
    muda de altura e varre a seguinte, até as alturas acabarem. Casa já olhada é só atravessada: girar custa 2 s, olhar custa
    o modelo de visão. Achou: centraliza com um toque e devolve o quadro. Devolve {"achou", "frame", "vejo", "steps"};
    `act.check()` antes de cada giro e de cada olhada deixa parar quando quiserem. `leave`: as imagens podem ir a um modelo
    maior fora do notebook (se o dono liberou) — um booleano ou uma função reavaliada A CADA olhada (uma criança pode entrar na
    sala no meio de uma busca de minutos); as conferências num modelo maior param em `SEARCH_MAX_CHECKS`. Se o modelo de visão
    não responde, a busca espera e olha de novo a MESMA posição, até `SEARCH_MAX_FAILS` vezes seguidas."""
    start = start if start in OPPOSITE else ""
    st = {"pan": start if start in ("esquerda", "direita") else "esquerda", "tilt": start if start in ("cima", "baixo") else "baixo",
          "lead": 2 if start in ("cima", "baixo") else 0,  # "está lá embaixo": começa indo para lá antes de varrer para os lados
          "x": 0, "y": 0, "frame": cam.snapshot(), "moves": max_steps * 4}
    seen: set[tuple[int, int]] = set()  # casas já olhadas
    ends: set[str] = set()  # lados desta faixa em que a câmera já bateu no fim do curso
    rows_done: set[int] = set()
    vlimits: set[str] = set()  # "cima"/"baixo" em que ela já bateu no fim do curso

    def step_to(direction: str) -> bool:
        """Gira um passo; False se a imagem não mudou (fim do curso nessa direção)."""
        act.check()
        st["moves"] -= 1
        cam.move(direction, "normal")
        settle(SETTLE_S)
        new = cam.snapshot()
        if _same_view(st["frame"], new):
            return False
        dx, dy = DIRECTION_STEP[direction]
        st["frame"], st["x"], st["y"] = new, st["x"] + dx, st["y"] + dy
        return True

    def here_is_new() -> bool:
        return (st["x"], st["y"]) not in seen

    def advance() -> bool:
        """Leva a câmera até o próximo ponto de vista ainda não olhado; False quando não há mais."""
        while st["moves"] > 0:
            if st["lead"] > 0:  # a dica de altura primeiro
                st["lead"] -= 1
                if not step_to(st["tilt"]):
                    vlimits.add(st["tilt"])
                    st["lead"] = 0
                elif here_is_new():
                    return True
                continue
            if len(ends) < 2:  # esta faixa ainda tem lado para varrer
                if not step_to(st["pan"]):
                    ends.add(st["pan"])
                    st["pan"] = OPPOSITE[st["pan"]]
                elif here_is_new():
                    return True
                continue
            rows_done.add(st["y"])  # faixa completa: outra altura (atravessando as já varridas, se preciso)
            if len(rows_done) >= MAX_ROWS:
                return False
            while st["moves"] > 0:
                if st["tilt"] in vlimits:
                    if OPPOSITE[st["tilt"]] in vlimits:
                        return False
                    st["tilt"] = OPPOSITE[st["tilt"]]
                if not step_to(st["tilt"]):
                    vlimits.add(st["tilt"])
                elif st["y"] not in rows_done:
                    break
            else:
                return False
            ends.clear()
            ends.add(OPPOSITE[st["pan"]])  # desceu/subiu encostada no lado em que a faixa anterior terminou
            if here_is_new():
                return True
        return False

    checks = fails = 0
    used: list[str] = []  # níveis de fora a que alguma imagem foi mandada (para dizer à pessoa o que saiu do notebook)
    for look in range(1, max_steps + 1):
        act.check()
        seen.add((st["x"], st["y"]))
        may_check = checks < SEARCH_MAX_CHECKS
        while True:
            try:
                found = _find(agent, st["frame"], objeto, leave=leave() if callable(leave) else leave, check=may_check)
                fails = 0
                break
            except Exception as exc:  # noqa: BLE001 - o modelo não respondeu agora: espera e olha de novo a mesma posição
                used.extend(getattr(exc, "sent_out", None) or [])
                fails += 1
                if fails >= SEARCH_MAX_FAILS:
                    raise RuntimeError("o modelo de visão não respondeu") from exc
                act.progress = f"posição {look}: esperando o modelo de visão"
                act.check()
                settle(SEARCH_RETRY_S)
        checks += int(found["tentou"])  # conta a tentativa: um nível maior quebrado não repete o prazo em toda posição
        used.extend(found["fora"])
        act.note(f"posição {look}: {found['vejo'] or ('achei' if found['achou'] else 'não está aqui')}"
                 + (f" (conferido por {found['nivel']})" if found["conferido"] else ""))
        if found["achou"]:
            act.check()
            nudges = [d for d in (found["lado"], found["altura"]) if d in OPPOSITE]
            for d in nudges:  # um toque para trazer o objeto para o meio da imagem
                cam.move(d, "pouco")
            if nudges:
                settle(SETTLE_S)
                st["frame"] = cam.snapshot()
            # "achei" do modelo pequeno que ninguém conferiu — o teto de conferências acabou, ou o maior caiu/respondeu torto:
            # vale, mas com aviso
            unchecked = not found["conferido"] and (found["tentou"] or not may_check)
            return {"achou": True, "frame": st["frame"], "vejo": found["vejo"], "steps": look, "niveis": used, "nao_conferido": unchecked}
        if look == max_steps or not advance():
            break
    return {"achou": False, "frame": st["frame"], "vejo": "", "steps": act.steps, "niveis": used, "nao_conferido": False}


def _start_search(ctx: ToolContext, cam, args: dict) -> ToolResult:
    objeto = " ".join(str(args.get("objeto") or args.get("pergunta") or "").split())[:80]
    if not objeto:
        return ToolResult("diga o que procurar (objeto)", ok=False)
    reg, agent = ctx.agent.tools, ctx.agent
    start = str(args.get("direcao") or "").lower()
    leave = lambda: _leave_ok(ctx, cam)  # noqa: E731 - reavaliada a cada olhada

    def run(act) -> dict:
        from brain.core.scheduler import Priority

        loop = getattr(agent, "loop", None)
        prio = loop.priority(Priority.REACTIVE, "busca com a câmera", 15.0) if loop is not None and act.task is None else None
        if prio is not None:  # numa thread solta (sem o laço rodando), o modelo ainda deixa a conversa passar na frente
            prio.__enter__()
        try:
            out = search_camera(agent, cam, objeto, act, start=start, leave=leave)
        finally:
            if prio is not None:
                prio.__exit__(None, None, None)
        if not out["achou"]:
            return {"text": f"Procurei {objeto} com a {cam.label} em {out['steps']} posições e não achei."
                            + (" A câmera ficou onde a busca terminou." if out["steps"] > 1 else "") + _out_note(out["niveis"])}
        rel = _save(ctx, "cameras", cam.name, out["frame"])
        watch = getattr(reg, "watch", None)
        if watch is not None:  # agora o Bip sabe que esta câmera mostra isso: da próxima vez não precisa dizer qual
            watch.learn(cam, [objeto], source="procurar", sure=True)
        return {"text": f"Achei {objeto} com a {cam.label}" + (f": {out['vejo']}" if out["vejo"] else "") + ". A imagem está na tela."
                        + (" Não deu para conferir este achado com o modelo maior: confira na imagem." if out["nao_conferido"] else "")
                        + _out_note(out["niveis"]),
                "card": {"type": "imagem", "title": f"Achei: {objeto} · {time.strftime('%H:%M')}", "image": f"/api/tools/files/{rel}"}}

    act = reg.activities.start("procurar", f"procurar {objeto} ({cam.label})", run, ctx=ctx, key=f"camera:{cam.id or cam.name}",
                               timeout_s=SEARCH_TIMEOUT_S, est_s=90.0)
    if not act.active and act.state == "falhou":
        return ToolResult(f"não consegui começar a busca: {act.result}", ok=False)
    if not act.active:  # (testes, modo `inline`) já terminou
        return ToolResult(act.result or "busca terminada", data={"activity": act.public()}, summary=f"procurou {objeto}")
    return ToolResult(f"Comecei a procurar {objeto} com a {cam.label}: ela vai girando e olhando sozinha, em segundo plano (pode levar alguns minutos), "
                      "e o resultado chega para você como um aviso quando terminar. Diga isso em uma frase e siga a conversa normalmente — não chame "
                      "`camera` de novo para girar ou olhar enquanto a busca roda. `atividades` mostra o andamento ou para.",
                      data={"activity": act.public()}, summary=f"procurando {objeto}")


def camera(ctx: ToolContext, args: dict) -> ToolResult:
    from brain.home.ipcam import CameraError

    acao = str(args.get("acao") or "ver").lower()
    hub = _hub(ctx)
    try:
        if acao == "listar":
            if hub is None or not len(hub):
                return ToolResult("nenhuma câmera configurada", ok=False)
            return ToolResult("Câmeras da casa: " + ", ".join(hub.names()) + ".", data={"cameras": hub.status()}, summary=f"{len(hub)} câmera(s)")
        cam = _pick(ctx, args)
        if acao == "procurar":
            return _start_search(ctx, cam, args)
        busy = [a for a in ctx.agent.tools.activities.active() if a.key == f"camera:{cam.id or cam.name}"]
        if busy and acao == "mover":  # girar no meio da busca estragaria a varredura (a câmera não diz onde está)
            return ToolResult(f"a {cam.label} está no meio de uma busca ({busy[0].label}); espere terminar ou pare com `atividades` (acao=parar) antes de girar",
                              ok=False, summary="câmera em busca")
        if acao == "mover":
            direcao = str(args.get("direcao") or "")
            cam.move(direcao, str(args.get("quanto") or "normal"))
            return ToolResult(f"Girei a {cam.label} para {direcao}. Se quiser saber o que aparece agora, chame `camera` com acao=ver.",
                              summary=f"{cam.name}: {direcao}")
        frame = cam.snapshot()
        if acao == "mostrar":
            rel = _save(ctx, "cameras", cam.name, frame)
            _show(ctx, cam.label, rel)
            return ToolResult(f"A imagem de agora da {cam.label} está na tela.", data={"file": rel}, summary=f"{cam.name} na tela")
        question = " ".join(str(args.get("pergunta") or "").split()) or "O que aparece na imagem?"
        seen, sent = _describe(ctx, frame, question, leave=_leave_ok(ctx, cam))
        if not seen:
            return ToolResult(f"peguei a imagem da {cam.label}, mas não consegui descrevê-la agora", ok=False)
        data = {}
        if args.get("mostrar"):
            data["file"] = _save(ctx, "cameras", cam.name, frame)
            _show(ctx, cam.label, data["file"])
        return ToolResult(f"{cam.label[:1].upper()}{cam.label[1:]}, agora ({time.strftime('%H:%M')}): {seen}" + _out_note(sent), data=data,
                          summary=f"{cam.name}: {seen[:80]}")
    except CameraError as exc:
        return ToolResult(f"{exc}. Diga isso à pessoa com simplicidade; não invente o que a câmera mostraria.", ok=False, summary=str(exc)[:120])


OWN_EYES = ("", "olhos", "meus olhos", "seus olhos", "frente", "na frente", "voce", "bip", "notebook", "aparelho", "aqui")


def _own_frame(ctx: ToolContext):
    """O quadro mais recente dos olhos do Bip (a câmera do aparelho por onde falam, ou a do notebook); None sem câmera."""
    perception = ctx.perception if ctx.perception is not None else getattr(ctx.agent, "perception", None)
    if perception is None:
        return None
    frame, _faces = perception.snapshot()
    return frame if frame is not None and getattr(frame, "size", 0) else None


def mostrar_visao(ctx: ToolContext, args: dict) -> ToolResult:
    from brain.home.ipcam import CameraError, fold

    reg, hub = ctx.agent.tools, _hub(ctx)
    wanted = " ".join(str(args.get("camera") or "").split())
    question = " ".join(str(args.get("pergunta") or "").split())
    try:
        frame, title, folder, name, cam = None, "o que estou vendo", "visao", "olhos", None
        if fold(wanted) in OWN_EYES:
            frame = _own_frame(ctx)
        if frame is None:  # sem olhos ligados (ou pediram uma câmera): as câmeras da casa, com a permissão delas
            has = hub is not None and len(hub) > 0
            if fold(wanted) in OWN_EYES and not (has and len(hub) == 1):
                return ToolResult("não estou com nenhuma câmera ligada agora" + (f"; pergunte de qual câmera da casa a pessoa quer ver: {', '.join(hub.names())}" if has else "")
                                  + ". Diga isso com simplicidade; não invente o que veria.", ok=False, summary="sem câmera")
            ok, why = reg.allowed("camera", ctx)
            if not ok:
                return ToolResult(why, ok=False, summary=why[:120])
            cam = _pick(ctx, {"camera": "" if fold(wanted) in OWN_EYES else wanted})
            frame, title, folder, name = cam.snapshot(), f"{cam.label}", "cameras", cam.name
        rel = _save(ctx, folder, name, frame)
        _show(ctx, title, rel)
        seen, sent = "", []
        if question:  # os olhos do Bip nunca saem do notebook; uma câmera da casa, só se o dono a liberou
            seen, sent = _describe(ctx, frame, question, leave=cam is not None and _leave_ok(ctx, cam))
        source = "pelos seus olhos" if folder == "visao" else f"pela {title}"
        return ToolResult(f"A imagem de agora ({source}) está na tela de quem perguntou." + (f" Nela: {seen}" if seen else "") + _out_note(sent)
                          + " Responda curto, apontando para a tela (“essa aqui”, “olha só”), sem descrever tudo de novo.",
                          data={"file": rel}, summary=f"mostrou {title}" + (f": {seen[:60]}" if seen else ""))
    except CameraError as exc:
        return ToolResult(f"{exc}. Diga isso à pessoa com simplicidade; não invente o que a câmera mostraria.", ok=False, summary=str(exc)[:120])


def register(reg) -> None:
    S = {"type": "string"}
    reg.register(Tool("mostrar_visao", "Mostrar o que vê", "Mostra na tela de quem está falando a imagem que você está vendo agora — seus olhos (a câmera "
                      "do aparelho ou do notebook) ou, com `camera`, uma câmera da casa — e, com `pergunta`, responde olhando essa mesma imagem. "
                      "Use quando perguntarem algo sobre o que está à vista e ajudar mostrar: 'tem uma mesa na sua frente?' → mostre e diga 'tem, essa aqui'; "
                      "'me mostra o que você tá vendo'.",
                      {"type": "object", "properties": {
                          "pergunta": {**S, "description": "o que a pessoa quer saber da imagem (vazio = só mostrar)"},
                          "camera": {**S, "description": "vazio = seus olhos; ou o nome/cômodo de uma câmera da casa (ex.: sala)"}}},
                      mostrar_visao, level="livre", category="casa", icon="👀", timeout_s=90.0))
    reg.register(Tool("camera", "Câmeras da casa", "Vê pelas câmeras de segurança da casa, mostra a imagem na tela e gira a câmera. "
                      "acao=ver responde o que a câmera mostra agora (mande a dúvida em `pergunta`: 'tem alguém no quintal?'); "
                      "acao=mostrar põe a imagem na tela; acao=mover gira um passo (direcao e quanto); acao=procurar gira e olha sozinha, em segundo plano, "
                      "até achar `objeto` ('procura a caixa de areia', 'ajusta a câmera até achar X' — com `direcao` se disserem para que lado está) e "
                      "avisa quando terminar; acao=listar diz quais existem.",
                      {"type": "object", "properties": {
                          "acao": {"type": "string", "enum": ["ver", "mostrar", "mover", "procurar", "listar"]},
                          "objeto": {**S, "description": "com acao=procurar: o que achar (ex.: caixa de areia do gato)"},
                          "camera": {**S, "description": "nome ou cômodo da câmera (ex.: sala); vazio quando só há uma"},
                          "pergunta": {**S, "description": "o que a pessoa quer saber da imagem"},
                          "direcao": {"type": "string", "enum": ["esquerda", "direita", "cima", "baixo"]},
                          "quanto": {"type": "string", "enum": ["pouco", "normal", "muito"]},
                          "mostrar": {"type": "boolean", "description": "com acao=ver, também põe a imagem na tela"}},
                       "required": ["acao"]}, camera, level="casa", category="casa", icon="📹", timeout_s=90.0,
                      available=lambda: None if (getattr(reg, "cameras", None) is not None and len(reg.cameras)) else "nenhuma câmera no cadastro (painel › Câmeras)"))
