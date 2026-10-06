"""A casa: lembretes e timers que tocam na hora certa, listas da família (compras, tarefas…), recados entre as pessoas e
cartões na tela dos aparelhos ("mostra uma foto de um panda", a receita, a lista de compras).

Os avisos saem por `ToolRegistry.announce`: o simulador fala no notebook e o modo casa manda para os aparelhos certos
(os de quem é o lembrete, o aparelho onde ele foi pedido e as telas da sala em modo vitrine).
"""

from __future__ import annotations

import json
import re
import secrets
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from .basic import local_now, parse_date
from .registry import Tool, ToolContext, ToolResult


def _save(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _load(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def falar_quando(due: float, now: float, s) -> str:
    dt = datetime.fromtimestamp(due, tz=local_now(s).tzinfo)
    delta = due - now
    if delta < 60:
        return f"em {max(1, int(delta))} segundos"
    if delta < 3600:
        m = round(delta / 60)
        return f"em {m} minuto{'s' if m != 1 else ''} ({dt:%H:%M})"
    today = local_now(s).date()
    day = "hoje" if dt.date() == today else "amanhã" if dt.date() == today + timedelta(days=1) else f"{dt:%d/%m}"
    return f"{day} às {dt:%H:%M}"


# =============================================================================== lembretes e timers
@dataclass
class Reminder:
    id: str
    text: str
    due: float
    created: float = field(default_factory=time.time)
    kind: str = "lembrete"  # lembrete | timer
    by: str | None = None
    for_id: int | None = None
    for_name: str | None = None
    device_id: str | None = None
    repeat: str | None = None  # diario | semanal | None
    fired: float | None = None

    def public(self, now: float | None = None) -> dict:
        d = asdict(self)
        d["left_s"] = max(0, int(self.due - (now or time.time())))
        return d


class Reminders:
    def __init__(self, path: Path, registry) -> None:
        self.path = Path(path)
        self.reg = registry
        self._lock = threading.Lock()
        self.items: list[Reminder] = []
        for d in _load(self.path, {"items": []}).get("items", []):
            try:
                self.items.append(Reminder(**{k: v for k, v in d.items() if k in Reminder.__dataclass_fields__}))
            except TypeError:
                continue
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _persist(self) -> None:
        _save(self.path, {"items": [asdict(r) for r in self.items]})

    def active(self) -> list[Reminder]:
        with self._lock:
            return sorted((r for r in self.items if r.fired is None), key=lambda r: r.due)

    def add(self, r: Reminder) -> Reminder:
        with self._lock:
            self.items.append(r)
            self.items = [x for x in self.items if x.fired is None or time.time() - x.fired < 86400][-300:]
            self._persist()
        self.reg.publish("lembretes", {"kind": "novo", "item": r.public()})
        return r

    def cancel(self, key: str) -> list[Reminder]:
        key = (key or "").strip().lower()
        with self._lock:
            hit = [r for r in self.items if r.fired is None and (r.id == key or (key and key in r.text.lower()))]
            if not hit and key in ("todos", "tudo"):
                hit = [r for r in self.items if r.fired is None]
            for r in hit:
                r.fired = -1.0  # cancelado
            if hit:
                self._persist()
        for r in hit:
            self.reg.publish("lembretes", {"kind": "cancelado", "id": r.id})
        return hit

    def tick(self, now: float | None = None) -> list[Reminder]:
        """Dispara o que venceu (chamado a cada segundo pela thread; nos testes, direto)."""
        now = now or time.time()
        due: list[Reminder] = []
        with self._lock:
            for r in self.items:
                if r.fired is None and r.due <= now:
                    due.append(r)
                    if r.repeat in ("diario", "semanal"):
                        step = 86400 if r.repeat == "diario" else 7 * 86400
                        nxt = r.due
                        while nxt <= now:
                            nxt += step
                        self.items.append(Reminder(id=secrets.token_hex(3), text=r.text, due=nxt, kind=r.kind, by=r.by, for_id=r.for_id,
                                                   for_name=r.for_name, device_id=r.device_id, repeat=r.repeat))
                    r.fired = now
            if due:
                self._persist()
        for r in due:
            who = f"{r.for_name}, " if r.for_name else ""
            text = f"{who}acabou o tempo: {r.text}!" if r.kind == "timer" else f"{who}lembrete: {r.text}"
            self.reg.announce({"kind": "lembrete", "id": r.id, "text": text, "speak": True, "person_id": r.for_id, "person": r.for_name,
                               "device_id": r.device_id, "reminder": r.public(now)})
        return due

    def start(self) -> None:
        if self._thread is not None:
            return

        def loop() -> None:
            while not self._stop.wait(1.0):
                try:
                    self.tick()
                except Exception:  # noqa: BLE001 - o relógio nunca para
                    pass

        self._thread = threading.Thread(target=loop, name="lembretes", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()


def _resolve_person(ctx: ToolContext, ref) -> tuple[int | None, str | None]:
    ref = " ".join(str(ref or "").split())
    if not ref or ref.lower() in ("eu", "mim", "me", "para mim", "pra mim"):
        sp = ctx.speaker
        return (sp.id, sp.name) if sp is not None and not ctx.unknown else (None, None)
    if ref.lower() in ("todos", "casa", "todo mundo", "família", "familia"):
        return None, None
    a = ctx.agent
    with a.lock:
        e = a.kb.resolve_person(ref, speaker=ctx.speaker or a.owner, create=False)
    return (e.id, e.name) if e is not None else (None, ref)


def _due_from(args: dict, s) -> tuple[float | None, str]:
    now = local_now(s)
    secs = 0.0
    for k, mult in (("em_segundos", 1), ("em_minutos", 60), ("em_horas", 3600)):
        v = args.get(k)
        if v not in (None, ""):
            try:
                secs += float(v) * mult
            except (TypeError, ValueError):
                return None, f"não entendi '{k}'"
    if secs > 0:
        return now.timestamp() + secs, ""
    hora = str(args.get("horario") or "").strip().lower().replace("h", ":").rstrip(":")
    dia = str(args.get("data") or "").strip()
    if not hora and not dia:
        return None, "diga quando: em_minutos, em_horas ou horario (HH:MM) e data"
    hh, mm = 9, 0
    if hora:
        m = re.match(r"^(\d{1,2})(?::(\d{2}))?$", hora)
        if not m:
            return None, f"não entendi o horário “{hora}” (use HH:MM)"
        hh, mm = int(m.group(1)), int(m.group(2) or 0)
        if not (0 <= hh < 24 and 0 <= mm < 60):
            return None, "horário inválido"
    d = parse_date(dia, now.date()) if dia else now.date()
    if d is None:
        return None, f"não entendi a data “{dia}”"
    when = now.replace(year=d.year, month=d.month, day=d.day, hour=hh, minute=mm, second=0, microsecond=0)
    if when <= now and not dia:
        when += timedelta(days=1)  # "às 7h" já passou hoje → amanhã
    if when <= now:
        return None, "esse horário já passou"
    return when.timestamp(), ""


def lembrete(ctx: ToolContext, args: dict) -> ToolResult:
    reg = ctx.agent.tools
    text = " ".join(str(args.get("texto") or "").split())
    if not text:
        return ToolResult("diga do que lembrar", ok=False)
    due, why = _due_from(args, ctx.agent.s)
    if due is None:
        return ToolResult(why, ok=False)
    kind = "timer" if str(args.get("tipo") or "").lower() == "timer" else "lembrete"
    rep = str(args.get("repetir") or "").lower().replace("á", "a")
    rep = "diario" if rep.startswith("diari") or rep in ("todo dia", "todos os dias") else "semanal" if rep.startswith("semana") else None
    for_id, for_name = _resolve_person(ctx, args.get("para"))
    r = reg.reminders.add(Reminder(id=secrets.token_hex(3), text=text[:200], due=due, kind=kind, by=ctx.who, for_id=for_id, for_name=for_name,
                                   device_id=getattr(ctx.device, "id", None), repeat=rep))
    when = falar_quando(due, time.time(), ctx.agent.s)
    msg = f"{'Timer' if kind == 'timer' else 'Lembrete'} marcado {when}: {text}" + (f" (para {for_name})" if for_name else "") + (
        f", repete {'todo dia' if rep == 'diario' else 'toda semana'}" if rep else "") + f". [id {r.id}]"
    return ToolResult(msg, data={"reminder": r.public()}, summary=f"{text[:50]} — {when}")


def lembretes(ctx: ToolContext, args: dict) -> ToolResult:
    reg = ctx.agent.tools
    if args.get("cancelar"):
        gone = reg.reminders.cancel(str(args["cancelar"]))
        if not gone:
            return ToolResult(f"não achei lembrete com “{args['cancelar']}”", ok=False)
        return ToolResult("Cancelado: " + "; ".join(r.text for r in gone), summary=f"cancelou {len(gone)}")
    now = time.time()
    items = reg.reminders.active()
    if not items:
        return ToolResult("nenhum lembrete nem timer ativo", summary="nenhum")
    lines = [f"- {r.text} — {falar_quando(r.due, now, ctx.agent.s)}" + (f" (para {r.for_name})" if r.for_name else "") + f" [id {r.id}]"
             for r in items[:15]]
    return ToolResult("Lembretes ativos:\n" + "\n".join(lines), data={"items": [r.public(now) for r in items]}, summary=f"{len(items)} ativos")


# =============================================================================== listas da família
class Lists:
    def __init__(self, path: Path, registry) -> None:
        self.path = Path(path)
        self.reg = registry
        self._lock = threading.Lock()
        self.data: dict = _load(self.path, {})

    @staticmethod
    def key(name: str) -> str:
        n = " ".join(str(name or "compras").lower().split())
        n = re.sub(r"^(a |de |da |do |lista (de |da |do )?)", "", n).strip() or "compras"
        return n[:40]

    def get(self, name: str) -> dict:
        return self.data.get(self.key(name)) or {"name": self.key(name), "items": [], "updated": None}

    def all(self) -> list[dict]:
        return [self.data[k] for k in sorted(self.data, key=lambda k: -(self.data[k].get("updated") or 0))]

    def change(self, name: str, fn) -> dict:
        k = self.key(name)
        with self._lock:
            lst = self.data.setdefault(k, {"name": k, "items": [], "updated": None})
            fn(lst)
            lst["updated"] = time.time()
            _save(self.path, self.data)
        self.reg.publish("listas", {"kind": "mudou", "list": lst})
        return lst

    def remove_list(self, name: str) -> bool:
        k = self.key(name)
        with self._lock:
            if self.data.pop(k, None) is None:
                return False
            _save(self.path, self.data)
        self.reg.publish("listas", {"kind": "apagada", "name": k})
        return True


def _items(arg) -> list[str]:
    if isinstance(arg, list):
        raw = [str(x) for x in arg]
    else:
        raw = re.split(r",|;|\n| e (?=\w)", str(arg or ""))
    return [" ".join(x.split())[:80] for x in raw if x and x.strip()]


def _match(items: list[dict], text: str) -> dict | None:
    t = text.lower()
    return next((i for i in items if i["text"].lower() == t), None) or next((i for i in items if t in i["text"].lower()), None)


def lista(ctx: ToolContext, args: dict) -> ToolResult:
    reg = ctx.agent.tools
    acao = str(args.get("acao") or "ver").lower()
    nome = args.get("nome") or "compras"
    itens = _items(args.get("itens"))
    L = reg.lists
    if acao in ("listas", "todas"):
        alls = L.all()
        if not alls:
            return ToolResult("nenhuma lista ainda", summary="nenhuma")
        return ToolResult("Listas: " + "; ".join(f"{x['name']} ({sum(1 for i in x['items'] if not i['done'])} pendentes)" for x in alls),
                          summary=f"{len(alls)} listas")
    if acao in ("adicionar", "add", "incluir", "colocar"):
        if not itens:
            return ToolResult("diga o que adicionar", ok=False)
        added = []

        def add(lst):
            for it in itens:
                old = _match(lst["items"], it)
                if old is not None and old["text"].lower() == it.lower():
                    old["done"] = False
                    continue
                lst["items"].append({"id": secrets.token_hex(3), "text": it, "done": False, "by": ctx.who, "ts": time.time()})
                added.append(it)
        lst = L.change(nome, add)
        if args.get("mostrar"):
            reg.announce({"kind": "mostrar", "device_id": getattr(ctx.device, "id", None), "card": {"type": "lista", "title": lst["name"].capitalize(), "list": lst}})
        return ToolResult(f"Na lista “{lst['name']}”: " + (", ".join(added) if added else "já estava tudo lá") + f" ({sum(1 for i in lst['items'] if not i['done'])} pendentes).",
                          data={"list": lst}, summary=f"+{len(added)} em {lst['name']}")
    if acao in ("remover", "tirar", "apagar", "marcar", "comprado", "feito", "desmarcar"):
        if not itens:
            return ToolResult("diga quais itens", ok=False)
        hits, miss = [], []

        def rm(lst):
            for it in itens:
                m = _match(lst["items"], it)
                if m is None:
                    miss.append(it)
                elif acao in ("marcar", "comprado", "feito"):
                    m["done"] = True
                    hits.append(m["text"])
                elif acao == "desmarcar":
                    m["done"] = False
                    hits.append(m["text"])
                else:
                    lst["items"].remove(m)
                    hits.append(m["text"])
        lst = L.change(nome, rm)
        verb = {"marcar": "marquei", "comprado": "marquei", "feito": "marquei", "desmarcar": "desmarquei"}.get(acao, "tirei")
        return ToolResult(f"{verb.capitalize()}: {', '.join(hits) or 'nada'}" + (f"; não achei: {', '.join(miss)}" if miss else "") + f" (lista {lst['name']}).",
                          data={"list": lst}, summary=f"{verb} {len(hits)} em {lst['name']}")
    if acao in ("limpar", "esvaziar"):
        so_feitos = bool(args.get("so_feitos"))
        lst = L.change(nome, lambda lst: lst.__setitem__("items", [i for i in lst["items"] if not i["done"]] if so_feitos else []))
        return ToolResult(f"Lista “{lst['name']}” {'sem os itens feitos' if so_feitos else 'vazia'}.", data={"list": lst}, summary=f"limpou {lst['name']}")
    if acao in ("apagar_lista", "excluir"):
        ok = L.remove_list(nome)
        return ToolResult("lista apagada" if ok else "essa lista não existe", ok=ok)
    lst = L.get(nome)
    pend = [i["text"] for i in lst["items"] if not i["done"]]
    done = [i["text"] for i in lst["items"] if i["done"]]
    if args.get("mostrar", True) is not False and lst["items"]:
        reg.announce({"kind": "mostrar", "device_id": getattr(ctx.device, "id", None), "card": {"type": "lista", "title": lst["name"].capitalize(), "list": lst}})
    if not lst["items"]:
        return ToolResult(f"a lista “{lst['name']}” está vazia", summary=f"{lst['name']} vazia")
    return ToolResult(f"Lista “{lst['name']}”: " + (", ".join(pend) if pend else "nada pendente") + (f". Já feitos: {', '.join(done)}" if done else "") + ".",
                      data={"list": lst}, summary=f"{lst['name']}: {len(pend)} pendentes")


# =============================================================================== recados e telas
def avisar(ctx: ToolContext, args: dict) -> ToolResult:
    msg = " ".join(str(args.get("mensagem") or "").split())
    if not msg:
        return ToolResult("diga o recado", ok=False)
    pid, pname = _resolve_person(ctx, args.get("para") or "todos")
    by = ctx.who if ctx.known else None
    if pname and by and by != pname:
        text = f"{pname}, recado de {by}: {msg}"
    elif pname:
        text = f"{pname}, {msg}"
    else:
        text = f"Recado de {by}: {msg}" if by else msg
    ctx.agent.tools.announce({"kind": "aviso", "text": text, "speak": True, "person_id": pid, "person": pname, "from": by, "broadcast": not pname})
    where = f"para {pname}" if pname else "para a casa toda"
    return ToolResult(f"Recado enviado {where} (sai nos aparelhos e no notebook): {msg}", summary=f"{where}: {msg[:60]}")


def mostrar(ctx: ToolContext, args: dict) -> ToolResult:
    titulo = " ".join(str(args.get("titulo") or "").split())[:120]
    texto = str(args.get("texto") or "")[:4000]
    imagem = str(args.get("imagem") or "").strip()
    link = str(args.get("link") or "").strip()
    itens = _items(args.get("itens")) if args.get("itens") else []
    if not any((titulo, texto, imagem, link, itens)):
        return ToolResult("nada para mostrar", ok=False)
    if imagem.startswith("arquivo:"):
        imagem = "/api/tools/files/" + imagem.split(":", 1)[1].lstrip("/")
    card = {"type": "imagem" if imagem and not texto else "texto", "title": titulo, "text": texto, "image": imagem or None, "link": link or None,
            "items": itens}
    onde = str(args.get("onde") or "aqui").lower()
    dev = getattr(ctx.device, "id", None)
    payload = {"kind": "mostrar", "card": card, "who": ctx.who}
    if onde in ("todas", "todos", "casa", "tudo"):
        payload["broadcast"] = True
    elif onde in ("sala", "vitrine", "tv"):
        payload["kiosk"] = True
    else:
        payload["device_id"] = dev
    ctx.agent.tools.announce(payload)
    where = "em todas as telas" if payload.get("broadcast") else "nas telas da sala" if payload.get("kiosk") else (
        "na tela do aparelho" if dev else "na tela do notebook")
    return ToolResult(f"Mostrando {where}: {titulo or texto[:60] or imagem}", summary=f"{where}: {titulo or 'cartão'}")


def register(reg) -> None:
    S = {"type": "string"}
    N = {"type": "number"}
    reg.register(Tool("lembrete", "Lembretes e timers", "Marca um lembrete ou timer que toca na hora certa (o Bip fala e aparece na tela). "
                      "Ex.: 'me lembra em 10 minutos de tirar o bolo' → em_minutos=10; 'amanhã às 7h remédio' → data='amanhã', horario='07:00'.",
                      {"type": "object", "properties": {
                          "texto": {**S, "description": "do que lembrar"}, "em_minutos": N, "em_segundos": N, "em_horas": N,
                          "horario": {**S, "description": "HH:MM"}, "data": {**S, "description": "'hoje', 'amanhã', 'dd/mm'"},
                          "tipo": {"type": "string", "enum": ["lembrete", "timer"]},
                          "repetir": {"type": "string", "enum": ["", "diario", "semanal"]},
                          "para": {**S, "description": "para quem (nome); vazio = quem pediu"}},
                       "required": ["texto"]}, lembrete, category="casa", icon="⏰", timeout_s=8.0))
    reg.register(Tool("lembretes", "Ver lembretes", "Lista os lembretes/timers ativos ou cancela um (por id ou parte do texto; 'todos' cancela tudo).",
                      {"type": "object", "properties": {"cancelar": {**S, "description": "id ou texto do lembrete a cancelar"}}},
                      lembretes, category="casa", icon="🗓️", timeout_s=5.0))
    reg.register(Tool("lista", "Listas da casa", "Listas compartilhadas da família (compras, mercado, tarefas, filmes…): adicionar, remover, "
                      "marcar como feito, ver, limpar. Todo mundo vê no app.",
                      {"type": "object", "properties": {
                          "acao": {"type": "string", "enum": ["adicionar", "remover", "marcar", "desmarcar", "ver", "limpar", "listas", "apagar_lista"]},
                          "nome": {**S, "description": "nome da lista (padrão: compras)"},
                          "itens": {"type": "array", "items": S}, "so_feitos": {"type": "boolean"},
                          "mostrar": {"type": "boolean", "description": "mostrar a lista na tela"}},
                       "required": ["acao"]}, lista, category="casa", icon="🛒", timeout_s=6.0))
    reg.register(Tool("avisar", "Recados", "Leva um recado para alguém da casa (sai falado no aparelho dela e no notebook) ou para a casa toda.",
                      {"type": "object", "properties": {"mensagem": S, "para": {**S, "description": "nome da pessoa; vazio/'todos' = casa toda"}},
                       "required": ["mensagem"]}, avisar, category="casa", icon="📣", timeout_s=6.0))
    reg.register(Tool("mostrar", "Mostrar na tela", "Mostra um cartão bonito na tela de quem está falando (ou em todas): texto, receita, passo a "
                      "passo, imagem (URL ou 'arquivo:nome.png' da pasta do Bip), link, itens.",
                      {"type": "object", "properties": {"titulo": S, "texto": S, "imagem": S, "link": S, "itens": {"type": "array", "items": S},
                                                        "onde": {"type": "string", "enum": ["aqui", "todas", "sala"]}}},
                      mostrar, category="casa", icon="🖥️", timeout_s=5.0))
