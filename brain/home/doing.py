"""O que o Bip está fazendo agora — o menu rápido da tela principal do app (`GET /api/home/doing`).

Junta, numa lista só e em palavras de gente, o que hoje está espalhado: a fila do cérebro (`agent.loop`: o que roda, o que
espera, o que está pronto esperando a vez de falar), as atividades em segundo plano (`tools.activities`: a busca com a câmera,
com o passo em que está), as vigias das câmeras (`tools.watch`: as que valem agora, as câmeras ouvidas, a olhada em curso), os
próximos lembretes, quem está usando o modelo local e o estado do cérebro grande (Modal).

Não chama modelo nem pega o cadeado do agente: é leitura de memória, barata o bastante para o app perguntar a cada 2 s com o
menu aberto. `detail=False` (um aparelho em que o Bip não reconheceu ninguém) devolve só os TIPOS de trabalho — nada de
nomes de tarefa, que carregam o que as pessoas pediram.
"""

from __future__ import annotations

import time
from typing import Any

# tipo de tarefa da fila → (ícone, o que ele está fazendo)
KINDS: dict[str, tuple[str, str]] = {
    "responder": ("💬", "Respondendo"), "texto": ("💬", "Respondendo"), "aparelho": ("💬", "Respondendo"), "voz": ("💬", "Respondendo"),
    "ouvir": ("👂", "Entendendo o que ouviu"), "olhar": ("👁", "Olhando"), "cumprimentar": ("👋", "Cumprimentando"),
    "aviso": ("📣", "Aviso para falar"), "sono": ("🌙", "Organizando a memória"), "atividade": ("⏳", "Atividade"),
    "gas": ("🔥", "Sensor de gás"), "toque": ("✋", "Toque no metal"), "evolucao": ("🌱", "Pensando em como melhorar"),
}
# quem segura o modelo local → o que isso é
HOLDERS = {"visão": "descrevendo o que a câmera do notebook vê", "evolução": "pensando em como melhorar",
           "vigia da câmera": "olhando por uma câmera da casa", "busca com a câmera": "procurando algo com uma câmera",
           "interactive": "respondendo", "reactive": "reagindo a algo", "background": "trabalho de fundo"}
RECENT_S = 3600  # "terminou há pouco": o que acabou há mais que isso sai da lista
# os estados finais de uma Task (brain/core/scheduler.py)
DONE = {"delivered": "feito", "done": "feito", "delivering": "falando agora", "failed": "não deu certo", "timed_out": "o tempo acabou",
        "cancelled": "cancelado", "dropped": "descartado", "superseded": "trocado por um pedido mais novo"}
READY_STALE_S = 30  # pronto há mais que isso sem ninguém entregar (modo só painel, sem o simulador): aparece, mas sai do selo


def _kind(kind: str) -> tuple[str, str]:
    return KINDS.get(kind, ("⚙️", kind.replace("_", " ").capitalize() if kind else "Tarefa"))


def _task_title(t: dict, detail: bool) -> str:
    icon_title = _kind(t.get("kind", ""))[1]
    label = str(t.get("label") or "")
    if not detail or not label or label == t.get("kind") or label.lower() == icon_title.lower():
        return icon_title
    if label.lower().startswith(icon_title.lower()):  # "sensor de gás sumiu" já diz o tipo: não repete
        return label[:1].upper() + label[1:]
    return f"{icon_title}: {label}"


def snapshot(agent, *, detail: bool = True, owner: bool = False, now: float | None = None) -> dict:
    """{"running", "queue", "watching", "soon", "recent", "brain", "busy", "detail"} — cada item com `icon`, `title`, `sub` e,
    quando dá para parar, `ref` + `stop`."""
    now = now or time.time()
    reg = getattr(agent, "tools", None)
    running: list[dict] = []
    queue: list[dict] = []
    watching: list[dict] = []
    soon: list[dict] = []
    recent: list[dict] = []

    # ---- atividades em segundo plano (a busca com a câmera…): têm passo e dá para parar
    acts = getattr(reg, "activities", None) if reg is not None else None
    act_tasks: set[int] = set()
    if acts is not None:
        for a in acts.active():
            if a.task is not None:
                act_tasks.add(a.task.id)
            stopping = a.stopped()  # parar é cooperativo: ela sai no próximo passo
            item = {"ref": f"activity:{a.id}", "icon": "⏳", "title": a.label if detail else "Uma atividade em segundo plano",
                    "sub": "parando…" if stopping else ((a.progress if detail else "") or ("começando…" if a.state == "rodando" and not a.steps else "")),
                    "since_s": round(now - a.started), "steps": a.steps, "stop": detail and not stopping}
            (running if a.state == "rodando" else queue).append(item)
        for a in acts.recent(4):
            if not a.active:
                recent.append({"icon": "⏳", "title": a.label if detail else "Uma atividade", "state": a.public()["state_label"],
                               "sub": a.result if detail else "", "ago_s": round(now - (a.finished or now)), "ok": a.state == "concluida"})

    # ---- a fila do cérebro
    loop = getattr(agent, "loop", None)
    brain: dict[str, Any] = {"holders": [], "waiting": 0, "remote": None, "inflight": int(getattr(agent, "inflight", 0) or 0)}
    if loop is not None:
        snap = loop.snapshot()
        for t in snap["active"]:
            if t["id"] in act_tasks or t["kind"] == "atividade":
                continue
            leaving = bool(t.get("cancelling"))  # cancelar é cooperativo: ela sai quando chegar ao próximo passo
            running.append({"ref": f"task:{t['id']}", "icon": _kind(t["kind"])[0], "title": _task_title(t, detail),
                            "sub": "parando…" if leaving else "", "since_s": round(t["ran_s"]), "stop": owner and not leaving})
        for t in snap["queued"]:
            if t["id"] in act_tasks or t["kind"] == "atividade":
                continue
            queue.append({"ref": f"task:{t['id']}", "icon": _kind(t["kind"])[0], "title": _task_title(t, detail),
                          "sub": f"esperando há {_dur(t['waited_s'])}", "since_s": round(t["waited_s"]), "stop": owner})
        for t in snap["ready"]:  # pronto, esperando a vez de falar (ele não atropela a própria fala)
            queue.append({"ref": f"task:{t['id']}", "icon": _kind(t["kind"])[0], "title": _task_title(t, detail),
                          "sub": "pronto: esperando a vez de falar", "since_s": 0, "stop": False,
                          "idle": bool(t.get("finished")) and now - t["finished"] > READY_STALE_S})
        waiting_turn = {t["id"] for t in snap["ready"]}
        for t in reversed(snap["history"][-8:]):
            if t["kind"] == "atividade" or t["id"] in waiting_turn:
                continue
            recent.append({"icon": _kind(t["kind"])[0], "title": _task_title(t, detail), "state": DONE.get(t["state"], t["state"]),
                           "sub": (t.get("error") or "") if detail else "", "ago_s": round(now - (t.get("finished") or now)),
                           "ok": t["state"] in ("delivered", "done", "delivering")})
        gate = snap["model_gate"]
        # o "who" de quem segura o modelo é o RÓTULO da tarefa (o que a pessoa pediu): cru, só para quem pode ver os detalhes
        brain["holders"] = [{"who": HOLDERS.get(h["who"]) or (h["who"] if detail else "uma tarefa"), "for_s": round(h["for_s"])}
                            for h in gate.get("holders", [])]
        brain["waiting"] = int(gate.get("waiting", 0))
    remote = getattr(agent, "remote", None)
    if remote is not None:
        try:
            brain["remote"] = remote.status()["state"]
        except Exception:  # noqa: BLE001
            brain["remote"] = None
        if brain["remote"] == "acordando":
            running.append({"ref": "", "icon": "☁️", "title": "Acordando o cérebro grande", "sub": "até lá, respondo com o modelo local",
                            "since_s": None, "stop": False, "idle": True})  # não é tarefa (pode levar 15 min): fica fora do selo

    # ---- mudando o próprio código
    selfcode = getattr(agent, "selfcode", None)
    try:
        cur = selfcode.current() if selfcode is not None else None
    except Exception:  # noqa: BLE001
        cur = None
    if cur:
        running.append({"ref": "", "icon": "🔧", "title": "Mexendo no meu próprio código", "sub": str(cur.get("phase") or cur.get("stage") or "") if detail else "",
                        "since_s": round(float(cur.get("elapsed_s") or 0)), "stop": False})

    # ---- vigias das câmeras
    watch = getattr(reg, "watch", None) if reg is not None else None
    if watch is not None:
        try:
            looking, since = watch.current, watch.current_at
            if looking:
                running.append({"ref": "", "icon": "📹", "title": looking if detail else "Olhando por uma câmera da casa", "sub": "",
                                "since_s": max(0, round(now - since)) if since else None, "stop": False})
            pending = watch.pending()
            if pending:
                queue.append({"ref": "", "icon": "📹", "title": f"{pending} olhada(s) de câmera esperando", "sub": "", "since_s": 0, "stop": False})
            live = {r.id for r in watch.active()}
            for r in watch.find(""):
                if not r.enabled:
                    continue
                watching.append({"icon": "🛡️", "title": (r.name if detail else "Uma vigia"), "active": r.id in live,
                                 "sub": (f"{r.when()} · {len(r.hits)} registro(s)" if detail else ("valendo agora" if r.id in live else "agendada"))})
            for cam in watch.cameras():
                st = watch.feed_state.get(cam.id) or {}
                scene = watch.memory.scene(cam.id) if detail else None
                sub = "movimento agora" if st.get("motion") else ("ouvindo o movimento" if st.get("ok") else
                                                                 ((st.get("error") if detail else "sem resposta") or "ainda não respondeu"))
                if scene and scene.get("text"):
                    sub += f" · há {_dur(now - scene['ts'])}: {scene['text']}"
                watching.append({"icon": "📹", "title": f"Câmera {cam.name}", "active": bool(st.get("motion")), "sub": sub, "ok": bool(st.get("ok"))})
        except Exception:  # noqa: BLE001 - o menu nunca cai por causa das vigias
            pass

    # ---- próximos lembretes e timers
    reminders = getattr(reg, "reminders", None) if reg is not None else None
    if reminders is not None:
        for r in reminders.active()[:4]:
            who = f" (para {r.for_name})" if r.for_name and detail else ""
            soon.append({"icon": "⏲️" if r.kind == "timer" else "⏰", "title": (r.text + who) if detail else ("Um timer" if r.kind == "timer" else "Um lembrete"),
                         "left_s": max(0, round(r.due - now)), "sub": ""})

    recent = sorted((r for r in recent if r["ago_s"] <= RECENT_S), key=lambda r: r["ago_s"])[:7]
    return {"detail": detail, "running": running, "queue": queue, "watching": watching, "soon": soon, "recent": recent, "brain": brain,
            "busy": sum(1 for i in [*running, *queue] if not i.get("idle")), "ts": now}


def busy(agent) -> int:
    """Quantas coisas em andamento ou na fila (o selo do botão na tela principal)."""
    try:
        return int(snapshot(agent, detail=False)["busy"])
    except Exception:  # noqa: BLE001
        return 0


def stop(agent, ref: str, *, detail: bool, owner: bool) -> tuple[bool, str]:
    """Para uma atividade (quem vê os detalhes pode) ou cancela uma tarefa da fila (só o dono)."""
    kind, _, key = str(ref or "").partition(":")
    reg = getattr(agent, "tools", None)
    if kind == "activity":
        if not detail:
            return False, "só quem o Bip conhece pode parar uma atividade"
        acts = getattr(reg, "activities", None)
        act = next((a for a in (acts.active() if acts is not None else []) if a.id == key), None)
        if act is None:
            return False, "essa atividade já terminou"
        if act.stopped():
            return True, f"Já estou parando: {act.label}."
        acts.stop(act)
        return True, f"Parei: {act.label}."
    if kind == "task":
        if not owner:
            return False, "só o dono pode cancelar uma tarefa da fila"
        loop = getattr(agent, "loop", None)
        try:
            ok = loop is not None and loop.cancel(int(key))
        except ValueError:
            ok = False
        return (True, "Pedi para parar: ela sai no próximo passo.") if ok else (False, "essa tarefa já terminou")
    return False, "não sei o que parar"


def _dur(seconds: float) -> str:
    s = max(0, int(seconds))
    if s < 60:
        return f"{s} s"
    if s < 3600:
        return f"{s // 60} min"
    return f"{s // 3600} h {s % 3600 // 60:02d}"
