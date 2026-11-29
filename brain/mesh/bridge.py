"""O Bip e a malha LoRa: o que ele faz com o que a placa ouve, e o que ele faz a placa mostrar.

Roda na thread principal do simulador (`tick()` a cada quadro, como o gás e o toque). O `MeshLink` só conecta e ouve;
aqui ficam as decisões:

- **Memória, por padrão em silêncio.** Nó novo e mensagem no canal viram observação do dia (juntas: no máximo uma a
  cada `NOTE_GAP_S`), para ele saber o que anda pela malha. Falar em voz alta é opção do dono (`prefs.speak`). O texto de
  quem não é dono vem de desconhecidos pelo rádio: não entra na memória nem no modelo — fica só no registro da malha.
- **Conversa com os donos.** Mensagem direta de um rádio da lista de donos (e cifrada com a chave dele, `require_pki`)
  é uma fala da pessoa: comandos curtos (`status`, `gás`, `quem`, `ajuda`) respondem na hora, sem modelo — funcionam sem
  internet —; o resto vai ao cérebro pela fila de sempre, com a nota de que a pessoa está longe e a resposta vai por
  rádio (curta), e volta como mensagem direta, em até `MAX_PARTS` pedaços. Sem cérebro, a resposta diz o que dá para fazer.
- **Avisos pelo rádio.** Os alarmes da casa que o dono escolheu (`prefs.radio_alerts`: gás, toque no metal) vão como
  mensagem direta para cada dono — é o jeito de saber da casa quando a internet cai.
- **O rosto do OLED.** Com `prefs.mirror_face`, a placa vira um segundo rosto: a expressão, ouvindo/pensando/falando,
  a frase que ele está dizendo e o alarme. O botão da placa pergunta "Como está a casa?" e chama o Bip.
"""

from __future__ import annotations

import re
import threading
import time
import unicodedata
from typing import TYPE_CHECKING, Any, Callable

from rich.markup import escape

from brain.core.scheduler import Priority, Task

from .link import board_text
from .prefs import PrefsStore
from .radar import Announcer, clean, summarize

if TYPE_CHECKING:
    from .link import MeshLink

MAX_PARTS = 3  # uma resposta pelo rádio sai em no máximo 3 mensagens
PART_BYTES = 190
NOTE_GAP_S = 600.0  # a memória ganha no máximo uma nota da malha a cada 10 min (o resto se junta nela)
HEARTBEAT_S = 30.0
VOICE_IP_S = 120.0  # pelo cabo, de quanto em quanto o Bip pergunta à placa o IP do Wi‑Fi dela (se ainda não sabe)
VOICE_IP_SOON_S = 15.0  # logo depois de ligar, mais vezes: a placa responde à primeira prova antes de entrar no Wi‑Fi
VOICE_IP_SOON = 8  # quantas perguntas nesse ritmo
EAR_TARGET_S = 300.0  # a cada tanto o Bip repete à placa para onde vai a voz (o IP do notebook pode mudar)
OWNER_WINDOW_S = 600.0
OWNER_MAX = 12  # perguntas ao cérebro por dono em 10 min
COMMANDS_MAX = 30  # comandos curtos (status, gás…) por dono em 10 min: cada resposta é uma mensagem no ar
STRANGER_GAP_S = 86400.0
ALERT_GAP_S = 60.0

# expressão do Bip → uma das oito do OLED
OLED_EXPR = {"neutro": "neutro", "feliz": "feliz", "carinhoso": "feliz", "animado": "feliz", "riso": "feliz", "love": "feliz",
             "curioso": "curioso", "pensativo": "curioso", "confuso": "curioso", "ironico": "curioso", "surpreso": "surpreso",
             "triste": "triste", "envergonhado": "triste", "sono": "sono", "dormindo": "dormindo", "alerta": "alerta", "ouvindo": "neutro"}
OLED_MODE = {"idle": "parado", "listening": "ouvindo", "thinking": "pensando", "speaking": "falando"}

MESH_NOTE = ("A pessoa está falando com você pela malha LoRa (rádio de longo alcance, sem internet do lado dela): está longe de "
             "casa e lê a resposta numa tela pequena. Responda em português, em no máximo duas frases curtas (até 180 letras), "
             "sem emoji, sem listas e sem markdown. Você não pode mostrar imagens nem falar em voz alta para ela.")
HELP = "Comandos: status, gás, quem, ajuda. Ou me pergunte qualquer coisa (preciso de internet para pensar)."
STRANGER_REPLY = "Oi! Aqui é o Bip, um robô de casa. Por aqui eu só converso com a minha família."
NO_BRAIN = "Não consegui pensar agora (sem internet em casa?). Funciona sem ela: status, gás, quem."
BOARD_NOTE = ("A pessoa falou com você pelo microfone da placa de rádio da casa (segurou o botão dela) e vai ler a resposta "
              "na telinha da placa. Responda em português, em no máximo duas frases curtas (até 170 letras), sem emoji, sem "
              "listas e sem markdown.")
BOARD_UNHEARD ="Não entendi. Segure o botão e fale de novo, pertinho da placa."
BOARD_STT_FAILED = "Não consegui transcrever agora (sem internet?). Tente de novo daqui a pouco."
BOARD_REPLY_BYTES = 190  # um pedaço da resposta num comando "diz" (o pacote inteiro tem 200)
BOARD_REPLY_PARTS = 3  # "diz", "diz2", "diz3": a placa junta e rola na tela (até ~550 letras)


class _NoLinker:
    """O ligador de identidade de um turno pelo rádio: nada do que chega por ali ("sou o X", "esse não sou eu") mexe nos
    rostos e vozes de quem está em casa."""

    def handle_text(self, text: str, speaker: Any = None) -> None:  # noqa: ARG002
        return None


class _NoEyes:
    """Sem os olhos do notebook num turno pelo rádio: a pessoa não está na frente dele."""

    def snapshot(self) -> tuple[None, list]:
        return None, []


_EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF☀-➿️‍]+")


def fold(text: str) -> str:
    t = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c)).strip(" ?!.")


def radio_text(text: str) -> str:
    """O texto de uma resposta como vai pelo rádio: uma linha, sem emoji nem markdown."""
    t = _EMOJI_RE.sub("", text or "")
    t = re.sub(r"[*_`#>]+", "", t)
    return " ".join(t.split())


LONG_WORD_BYTES = 60


def break_long_words(text: str, limit: int = LONG_WORD_BYTES) -> str:
    """Uma "palavra" enorme (um link) em pedaços com hífen: na tela da placa os pacotes se juntam com espaço, e assim
    ninguém lê um espaço no meio de uma palavra sem aviso."""
    out = []
    for w in text.split(" "):
        while len(w.encode("utf-8")) > limit:
            head = w.encode("utf-8")[: limit - 1].decode("utf-8", errors="ignore")
            out.append(head + "-")
            w = w[len(head):]
        out.append(w)
    return " ".join(out)


def split_parts(text: str, limit: int = PART_BYTES, max_parts: int = MAX_PARTS, *, numbered: bool = False) -> list[str]:
    """Pedaços de até `limit` bytes, cortados entre palavras; o que passar de `max_parts` some com "…"."""
    words, parts, cur = radio_text(text).split(" "), [], ""
    for w in words:
        cand = f"{cur} {w}".strip()
        if len(cand.encode("utf-8")) <= limit:
            cur = cand
            continue
        if cur:
            parts.append(cur)
        while len(w.encode("utf-8")) > limit:  # uma "palavra" maior que o pacote (um link)
            cut = w.encode("utf-8")[:limit].decode("utf-8", errors="ignore")
            parts.append(cut)
            w = w[len(cut):]
        cur = w
    if cur:
        parts.append(cur)
    if len(parts) > max_parts:
        last = parts[max_parts - 1]
        cut = last.encode("utf-8")[: limit - 3].decode("utf-8", errors="ignore")
        if cut != last and " " in cut:  # o "…" entra no lugar da última palavra inteira, não no meio dela
            cut = cut.rsplit(" ", 1)[0]
        parts = parts[: max_parts - 1] + [cut.rstrip(" ,;:") + "…"]
    if len(parts) > 1 and not numbered:  # numerados ("(1/2)"): cabem no mesmo pacote, então o texto encolhe um pouco
        parts = split_parts(text, limit - 6, max_parts, numbered=True)
        return [f"{p} ({i}/{len(parts)})" for i, p in enumerate(parts, 1)]
    return parts


class MeshBridge:
    def __init__(self, sim: Any, link: "MeshLink | None", prefs: PrefsStore, *, clock: Callable[[], float] = time.time,
                 ear: Any = None) -> None:
        self.sim = sim
        self.link = link
        self.ear = ear  # o ouvido da placa (brain/mesh/ear.py): a voz pelo Wi‑Fi quando seguram o botão 2 s
        self._ear_sent = 0.0
        self.voice: Any = None  # a voz do Bip no alto-falante da placa (brain/mesh/voice.py)
        self._voice_ip_asked = -1e9
        self._voice_ip_asks = 0
        self._cloud_stt: Any = None
        self.prefs_store = prefs
        self.clock = clock
        self.announcer = Announcer(self._speak, gap_s=20.0, clock=clock)
        self._oled_state: dict[str, str] = {}
        self._last_beat = 0.0
        self._last_subtitle = ""
        self._alarm_text = ""
        self._pending_notes: list[str] = []
        self._next_note = 0.0
        self._owner_asks: dict[str, list[float]] = {}
        self._stranger_replied: dict[str, float] = {}
        self._last_alert: dict[str, tuple[str, float]] = {}  # tipo → (último texto mandado, quando)
        self._radio_turn = threading.Lock()  # um turno pelo rádio por vez: quem fala é estado global do agente
        self._sub_pending = ("", 0.0)
        self._sim_seq = 0
        self.simulated: list[dict] = []  # respostas de /malha simular (não vão pelo rádio)
        self.stats = {"owner_msgs": 0, "replies": 0, "alerts": 0, "strangers": 0, "commands": 0}

    @property
    def prefs(self):
        return self.prefs_store.get()

    # ------------------------------------------------------------ laço
    def tick(self) -> None:
        link = self.link
        if link is None:
            return
        for ev in link.events():
            try:
                self.handle(ev)
            except Exception as exc:  # noqa: BLE001 - uma mensagem esquisita não derruba o laço do Bip
                self._out(f"[yellow]📡 malha: {escape(type(exc).__name__)}: {escape(str(exc)[:120])}[/]")
        self.announcer.tick()
        self._flush_notes()
        if self.ear is not None and hasattr(self.ear, "allowed_ip"):
            self.ear.allowed_ip = getattr(link, "board_ip", "") if link.connected else ""
        token = getattr(self.ear, "token", None) if self.ear is not None else None
        if token is not None and token != getattr(self, "_ear_token_sent", None):
            self._ear_sent = -1e9  # o ouvido trocou de token (fim de uma fala, ou o de 60 s): o novo vai já
        if link.connected and self.ear is not None and self.clock() - self._ear_sent >= EAR_TARGET_S:
            self._ear_sent = self.clock()
            self._ear_token_sent = token
            link.oled("ouvido", self.ear.target())
            note = getattr(self.ear, "delivered", None)
            if callable(note) and token is not None:
                note(token)
        if (self.voice is not None and link.connected and not getattr(link, "wifi_ip", "")
                and self.clock() - self._voice_ip_asked >= (VOICE_IP_SOON_S if self._voice_ip_asks < VOICE_IP_SOON else VOICE_IP_S)
                and callable(getattr(link, "ask_wifi_ip", None))):
            self._voice_ip_asked = self.clock()  # a voz vai pelo Wi‑Fi: pelo cabo, a placa precisa contar o IP dela
            self._voice_ip_asks += 1
            link.ask_wifi_ip()
        if self.ear is not None and not link.connected and hasattr(self.ear, "undelivered"):
            self.ear.undelivered()  # sem ligação a placa fica com o token que tem: o ouvido não o troca até ela voltar
        mirror = self.prefs.mirror_face
        if link.connected and getattr(self, "_mirror_was", mirror) and not mirror:
            # o espelho foi desligado: o rosto da placa não fica preso no último estado (nem num alarme)
            link.oled("rosto", "neutro")
            link.oled("modo", "parado")
            link.oled("alarme", "")
            self._oled_state.clear()
        self._mirror_was = mirror
        if link.connected and self.clock() - self._last_beat >= HEARTBEAT_S:
            # o sinal de vida vai sempre, com o espelho do rosto ou sem: é por ele que a placa sabe que o Bip está ligado
            # (o ouvido e o botão dependem disso) e que a serial do cabo não ficou para trás. "oi -": ligado, mas a placa
            # fica com o rosto dela
            self._last_beat = self.clock()
            link.oled("oi", self.sim.s.robot_name if mirror else "-")
        if link.connected and mirror:
            self._mirror()

    def handle(self, ev: dict) -> None:
        kind = ev.get("ev")
        if kind == "conectado":
            radio = ev.get("radio") or {}
            extra = f" · {radio.get('region', '?')} {radio.get('preset', '')}".rstrip() if radio else ""
            self._out(f"[dim]📡 placa da malha conectada em {escape(str(ev.get('port')))}: {escape(str(ev.get('name')))} "
                      f"({escape(str(ev.get('id')))}){escape(extra)}[/]")
            if radio.get("region") == "UNSET":
                self._out("[yellow]📡 a placa está sem região: o rádio fica desligado. Escolha BR_902 no app do Meshtastic.[/]")
            self._oled_state.clear()  # manda tudo de novo
            self._last_beat = 0.0
            self._ear_sent = 0.0  # e para onde vai a voz
            self._voice_ip_asks = 0  # e o IP do Wi‑Fi dela, para a voz do Bip
            self._voice_ip_asked = self.clock()  # (a primeira pergunta espera a placa entrar no Wi‑Fi)
            if ev.get("novos"):
                self._note(f"a placa da malha LoRa ouviu {ev['novos']} nó(s) novo(s) enquanto estava longe de mim")
            self._publish({"kind": "conectado"})
        elif kind == "desconectado":
            self._out(f"[yellow]📡 placa da malha desligou ({escape(str(ev.get('why') or 'cabo'))})[/]")
            self._publish({"kind": "desconectado"})
        elif kind == "novo":
            self._note(f"a malha LoRa ouviu um nó novo ({ev.get('id')}), {ev.get('how')}")  # o nome é o rádio que escolhe: não vai para a memória
            if "nos_novos" in self.prefs.speak:
                from .radar import Event, Node

                self.announcer.handle(Event("novo", Node(id=str(ev.get("id")), name=str(ev.get("name") or ""))))
            self._publish({"kind": "novo", "id": ev.get("id"), "name": ev.get("name")})
        elif kind == "mensagem":
            self._message(ev)
        elif kind == "pedido":
            self._board_request(str(ev.get("what") or ""))
        elif kind == "entrega":
            self._publish({"kind": "entrega", "item": ev.get("item")})

    # ------------------------------------------------------------ mensagens
    def owner_of(self, ev: dict) -> dict | None:
        """O dono que mandou esta mensagem direta, ou None. Com `require_pki`, só vale a que veio cifrada com a chave dele."""
        if not ev.get("dm"):
            return None
        if ev.get("via") == "wifi":
            # com a placa pelo Wi‑Fi (na bateria), o que ela entrega chega por uma API sem senha nem assinatura: quem
            # estiver no meio da rede de casa poderia forjar a mensagem cifrada de um dono. Fala de dono só pelo cabo.
            return None
        owner = self.prefs.owner(str(ev.get("from") or ""))
        if owner is None:
            return None
        if self.prefs.require_pki:
            if not ev.get("pki"):
                return None
            key = str(ev.get("pubkey") or "")
            if owner.get("key"):
                if key and key != owner["key"]:  # o rádio trocou de chave (ou alguém se passa por ele): não vale
                    return None
            elif key:  # primeira mensagem cifrada deste dono: guarda a chave dele, e daqui em diante só ela vale
                try:
                    owners = [dict(o, key=key) if o["id"] == owner["id"] else o for o in self.prefs.owners]
                    self.prefs_store.update({"owners": owners})
                    owner = self.prefs.owner(owner["id"]) or owner
                except (ValueError, OSError):
                    pass
        return owner

    def _message(self, ev: dict) -> None:
        who = str(ev.get("from_name") or ev.get("from"))
        owner = self.owner_of(ev)
        self._publish({"kind": "mensagem", "from": ev.get("from"), "from_name": who, "dm": bool(ev.get("dm")), "owner": bool(owner)})
        if owner is not None:
            self.stats["owner_msgs"] += 1
            self._out(f"[bold cyan]📡 {escape(owner['name'])} (pela malha)>[/] {escape(str(ev.get('text')))}")
            self.converse(str(ev.get("text") or ""), owner, reply_to=str(ev["from"]))
            return
        if ev.get("dm"):
            self.stats["strangers"] += 1
            was_owner = self.prefs.owner(str(ev.get("from") or ""))
            why = " (diz ser de um dono, mas veio sem a chave certa: não respondi)" if was_owner else ""
            self._out(f"[dim]📡 mensagem direta de {escape(who)}{escape(why)}[/]")
            self._note(f"chegou uma mensagem direta pela malha LoRa de {ev.get('from')}, que não é da família"
                       + (" (diz ser de um rádio da família, mas veio sem a chave certa)" if was_owner else ""))
            if self.prefs.reply_strangers and not was_owner:
                last = self._stranger_replied.get(str(ev.get("from")), float("-inf"))
                if self.clock() - last > STRANGER_GAP_S:
                    self._stranger_replied[str(ev.get("from"))] = self.clock()
                    self._send(STRANGER_REPLY, str(ev.get("from")), why="resposta a desconhecido")
            return
        self._out(f"[dim]📡 {escape(who)} no canal: {escape(str(ev.get('text'))[:120])}[/]")
        self._note(f"chegou uma mensagem no canal da malha LoRa, de {ev.get('from')}")
        if "mensagens" in self.prefs.speak:
            from .radar import Event, Node

            self.announcer.read_messages = "texto" in self.prefs.speak
            self.announcer.handle(Event("mensagem", Node(id=str(ev.get("from")), name=who), clean(ev.get("text"), 200)))

    def converse(self, text: str, owner: dict, *, reply_to: str | None, simulate: bool = False) -> Task | str | None:
        """Uma fala de um dono pela malha. Comando curto: responde na hora (devolve o texto). O resto: vai ao cérebro (devolve
        a tarefa). `simulate`: a resposta fica em `simulated` e não vai pelo rádio (teste sem um segundo rádio)."""
        text = clean(text, 200)
        if not text:
            return None
        now = self.clock()
        quick = self.command_reply(text)
        if quick is not None:
            cmds = [t for t in self._owner_asks.get("cmd:" + owner["id"], []) if now - t < OWNER_WINDOW_S]
            if len(cmds) >= COMMANDS_MAX:
                return None  # alguém mandando "status" sem parar: não ocupa o ar respondendo
            self._owner_asks["cmd:" + owner["id"]] = cmds + [now]
            self.stats["commands"] += 1
            self._reply(quick, owner, reply_to, simulate, source="comando")
            return quick
        asks = [t for t in self._owner_asks.get(owner["id"], []) if now - t < OWNER_WINDOW_S]
        if len(asks) >= OWNER_MAX:
            limit = "Muitas perguntas seguidas pelo rádio; espere uns minutos. " + HELP
            self._reply(limit, owner, reply_to, simulate, source="limite")
            return limit
        self._owner_asks[owner["id"]] = asks + [now]
        sim = self.sim

        def think(ctx) -> Any:
            mine: dict = {}
            with self._radio_turn:  # quem fala é estado global do agente: um turno pelo rádio por vez
                try:
                    return sim._think(text, "malha", ctx, prepare=lambda: self._as_owner(owner, mine),  # noqa: SLF001
                                      linker=_NoLinker(), perception=_NoEyes())
                finally:
                    self._clear_owner(mine)

        def deliver(reply: Any, task: Task) -> None:  # noqa: ARG001
            self._reply(getattr(reply, "text", "") or "…", owner, reply_to, simulate, source=getattr(reply, "model", "") or "cérebro")

        def failed(exc: BaseException, task: Task) -> None:  # noqa: ARG001
            self._reply(NO_BRAIN, owner, reply_to, simulate, source="sem cérebro")
            return None

        return sim.loop.submit(Task(kind="malha", label=f"malha: {text[:40]}", priority=Priority.INTERACTIVE, est_s=4.0, fn=think,
                                    deliver=deliver, on_error=failed, timeout_s=120.0, retries=0, gate=False,  # a resposta vai pelo rádio: não espera ele parar de falar em casa
                                    deliver_ttl_s=600.0, meta={"text": text, "source": "malha", "speaker": owner["name"]}))

    def _as_owner(self, owner: dict, mine: dict | None = None) -> None:
        """Com o cadeado do agente (o `prepare` do turno): quem fala é o dono deste rádio, por um canal de longe."""
        a = self.sim.agent
        entity = None
        try:
            entity = a.store.find_entity(owner["name"])
        except Exception:  # noqa: BLE001
            entity = None
        if entity is None and fold(owner["name"]) == fold(getattr(a.s, "owner_name", "") or ""):
            entity = getattr(a, "owner", None)
        a.set_voice_speaker(entity, 1.0, via="aparelho:malha", unknown=entity is None)
        a.channel_note = MESH_NOTE + ("" if entity is not None else f" Quem escreve diz se chamar {owner['name']}.")
        a.turn_device = None
        if mine is not None:
            mine["vs"] = a.voice_speaker

    def _clear_owner(self, mine: dict | None = None) -> None:
        """Depois do turno: tira o dono do rádio de "quem fala" — só se ainda for o que este turno pôs (outra fala, do
        notebook ou de um aparelho, pode ter tomado o lugar no meio)."""
        a = self.sim.agent
        with a.lock:
            vs = getattr(a, "voice_speaker", None)
            if vs is not None and (vs is (mine or {}).get("vs") or (mine is None and getattr(vs, "via", "") == "aparelho:malha")):
                a.voice_speaker = None
                a.channel_note = None

    def _reply(self, text: str, owner: dict, reply_to: str | None, simulate: bool, *, source: str) -> None:
        parts = split_parts(text)
        self.stats["replies"] += 1
        self._out(f"[bold magenta]{escape(self.sim.s.robot_name)} → {escape(owner['name'])} (malha)>[/] {escape(' '.join(parts))} [dim]({escape(source)})[/]")
        if simulate or reply_to is None:
            self._sim_seq += 1
            self.simulated.append({"ts": self.clock(), "to": owner["name"], "parts": parts, "source": source, "seq": self._sim_seq})
            del self.simulated[:-20]
            self._publish({"kind": "simulado", "parts": parts})
            return
        for p in parts:
            self._send(p, reply_to, why=f"resposta a {owner['name']}")

    def command_reply(self, text: str) -> str | None:
        """Os comandos que respondem sem modelo (e sem internet)."""
        w = fold(text)
        if w in ("status", "casa", "como esta a casa", "tudo bem", "?"):
            return self.status_text()
        if w in ("gas", "o gas", "gas ok"):
            return self.gas_text()
        if w in ("quem", "quem esta ai", "quem esta em casa", "presenca"):
            return self.people_text()
        if w in ("ajuda", "help", "comandos", "menu"):
            return HELP
        if w in ("ping", "oi bip", "bip"):
            return f"Estou aqui! ({time.strftime('%H:%M', time.localtime(self.clock()))})"
        return None

    # ------------------------------------------------------------ o que ele conta da casa
    def gas_text(self) -> str:
        gas = getattr(self.sim, "gas", None)
        if gas is None:
            return "Não tenho sensor de gás."
        if gas.leaking:
            from brain.sim.gas_alarm import place

            return "ALARME: gás " + ", ".join(place(v) for v in gas.leaking.values()) + "!"
        st = gas.link.status() if gas.link is not None else None
        if not st or not st.get("sensors"):
            return "Gás: nenhum sensor ligado."
        from brain.sim.gas_alarm import place

        bits = [f"{place(x['local'])} {'normal' if x.get('estado') == 'ok' else x.get('estado')}" if x.get("online") else f"{place(x['local'])} sem sinal"
                for x in st["sensors"]]
        return "Gás: " + ", ".join(bits) + "."

    def people_text(self) -> str:
        a = self.sim.agent
        names = sorted({getattr(p, "label", None) or getattr(getattr(p, "entity", None), "name", None) or "alguém" for p in getattr(a, "presence", [])})
        return ("Vejo agora: " + ", ".join(names) + ".") if names else "Não vejo ninguém pela câmera agora."

    def status_text(self) -> str:
        sim = self.sim
        bits: list[str] = []
        touch, gas = getattr(sim, "touch", None), getattr(sim, "gas", None)
        if gas is not None and gas.leaking:
            bits.append(self.gas_text())
        if touch is not None and getattr(touch, "active", False):
            bits.append("ALARME de toque no metal!")
        if not bits:
            bits.append("Casa tranquila.")
            g = self.gas_text()
            if "nenhum sensor" not in g and "Não tenho" not in g:
                bits.append(g)
        bits.append(self.people_text())
        if self.link is not None:
            st = self.link.status()
            bits.append(f"Malha: {st['heard_1h']} nó(s) na última hora.")
        bits.append(time.strftime("%H:%M", time.localtime(self.clock())))
        return " ".join(bits)

    # ------------------------------------------------------------ avisos pelo rádio
    def alert(self, kind: str, text: str) -> int:
        """Um alarme da casa (gás, toque): vai por mensagem direta a cada dono, se o dono escolheu este tipo. Devolve
        quantos rádios receberam. Repetições do mesmo alarme em menos de `ALERT_GAP_S` não saem (o gás repete a cada 30 s)."""
        p = self.prefs
        if self.link is None or kind not in p.radio_alerts or not p.owners:
            return 0
        now = self.clock()
        last_text, last_at = self._last_alert.get(kind, ("", float("-inf")))
        if fold(text) == last_text and now - last_at < ALERT_GAP_S:
            return 0  # o mesmo aviso de novo (o gás repete a cada 30 s); um aviso diferente (voltou / vazou de novo) sempre sai
        msg = f"Bip {time.strftime('%H:%M', time.localtime(now))}: {radio_text(text)}"
        n = 0
        for o in p.owners:
            if self._send(msg, o["id"], why=f"alarme ({kind})", urgent=True):
                n += 1
        if n:
            self._last_alert[kind] = (fold(text), now)
        self.stats["alerts"] += n
        if n:
            self._out(f"[bold red]📡 alarme mandado pela malha para {n} rádio(s)[/]")
        return n

    def _send(self, text: str, to: str | None, *, why: str, urgent: bool = False) -> bool:
        if self.link is None:
            return False
        owner = self.prefs.owner(to) if to else None
        try:
            self.link.send_text(text, to, why=why, name=owner["name"] if owner else "", urgent=urgent)
            return True
        except (ValueError, RuntimeError) as exc:
            self._out(f"[yellow]📡 não mandei pela malha: {escape(str(exc))}[/]")
            return False

    # ------------------------------------------------------------ o botão da placa
    def _board_request(self, what: str) -> None:
        if what == "casa":
            text = self.status_text()
            self.link.oled("diz", text)
            self.board_say(text)
            self._out(f"[dim]📡 o botão da placa perguntou como está a casa: {escape(text)}[/]")
        elif what == "chamar":
            self.link.oled("diz", "Estou aqui! Pode falar comigo.")
            self.board_say("Estou aqui! Pode falar comigo.")
            self.link.oled("rosto", "feliz")
            from brain.sim.touch_alarm import speak_alert

            speak_alert(self.sim, "Oi! Me chamaram pela placa da malha? Estou aqui.", "feliz")

    # ------------------------------------------------------------ a voz na placa
    def board_say(self, text: str, *, force: bool = False) -> str:
        """Fala `text` pelo alto-falante da placa (o que o Bip escreve na tela dela também sai em voz). Devolve "" se a
        fala foi para a fila, ou por que não foi. `force`: o teste do painel fala mesmo com a opção desligada."""
        voice, link = self.voice, self.link
        if voice is None:
            return "a voz na placa está desligada (ROBO_MESH_VOICE_ENABLED)"
        if not force and not self.prefs.board_voice:
            return "a voz na placa está desligada no painel"
        if link is None or not link.connected:
            return "a placa não está conectada"
        if not getattr(voice, "ready", True):
            return voice.status().get("last_error") or "falta o segredo da placa (data/malha/segredo) ou a voz do notebook"
        token = getattr(self, "_ear_token_sent", None)
        if self.ear is None or not token:
            return "a placa ainda não recebeu a chave da voz (o ouvido da placa está desligado?)"
        ip = getattr(link, "wifi_ip", "")
        if not ip:
            return "a placa não contou o IP do Wi‑Fi dela (ligue o Wi‑Fi da placa: ./scripts/malha-wifi)"
        spoken = text if text.startswith("♪") else " ".join(radio_text(text).split())  # (o tom de teste vai como veio)
        if not spoken:
            return "nada para falar"
        if not voice.say(spoken, ip, token, self.prefs.board_volume / 100.0):
            return "não consegui pôr a fala na fila"
        self.stats["board_spoken"] = self.stats.get("board_spoken", 0) + 1
        return ""

    def board_pin_test(self, only: int = 0) -> str:
        """O teste dos fios do alto-falante (os três pinos em 3,3 V por 30 s). "" se foi pedido, ou por que não."""
        voice, link = self.voice, self.link
        if voice is None:
            return "a voz na placa está desligada (ROBO_MESH_VOICE_ENABLED)"
        if link is None or not link.connected:
            return "a placa não está conectada"
        token, ip = getattr(self, "_ear_token_sent", None), getattr(link, "wifi_ip", "")
        if self.ear is None or not token:
            return "a placa ainda não recebeu a chave da voz"
        if not ip:
            return "a placa não contou o IP do Wi‑Fi dela"
        return "" if voice.pin_test(ip, token, only) else "não consegui mandar o teste (falta o segredo da placa?)"

    # ------------------------------------------------------------ o ouvido da placa
    def stt(self) -> tuple[Any, str]:
        """Quem transcreve a voz da placa: o Whisper do notebook, se houver; senão a OpenAI, se o perfil deixar a nuvem.
        Devolve (transcritor ou None, por quê)."""
        from brain.sim.voice import NullSTT

        local = getattr(self.sim, "stt", None)
        server = getattr(self.sim, "speech_server", None)  # modo casa: o Whisper do servidor dos aparelhos (ServerSpeech)
        if (local is None or isinstance(local, NullSTT)) and server is not None:
            try:
                local = server.stt()
            except Exception:  # noqa: BLE001
                local = None
        if local is not None and not isinstance(local, NullSTT):
            return local, "notebook"
        agent = self.sim.agent
        if not getattr(agent.profile, "allows_cloud", False):
            return None, "o perfil está em \"só local\" e não há transcrição no notebook"
        if not getattr(agent.s, "openai_api_key", None):
            return None, "falta a chave da OpenAI para transcrever"
        if self._cloud_stt is None:
            from .ear import OpenAISTT

            self._cloud_stt = OpenAISTT(agent.s)
        return self._cloud_stt, "openai"

    def hear(self, audio: Any, sample_rate: int, spoke: bool) -> None:
        """Uma fala inteira que a placa mandou (thread do ouvido): vai para a mesma fila da voz do notebook — quem fala
        (pela voz), o tom, a transcrição e a resposta, que sai em voz alta e no OLED."""
        secs = len(audio) / max(1, sample_rate)
        self._ear_sent = -1e9  # o ouvido trocou de token no fim desta fala: o novo vai para a placa já no próximo tick
        if not spoke:
            self._out(f"[dim]📡🎤 a placa não ouviu ninguém falar ({secs:.1f}s)[/]")
            return
        stt, why = self.stt()
        if stt is None:
            self._out(f"[yellow]📡🎤 a placa mandou {secs:.1f}s de voz, mas {escape(why)}[/]")
            if self.link is not None:
                self.link.oled("diz", "Não consigo ouvir pela placa: " + why + ".")
                self.board_say("Não consigo ouvir pela placa: " + why + ".")
            return
        self._out(f"[dim]📡🎤 voz pela placa: {secs:.1f}s (transcrição: {why})[/]")
        self.stats["heard"] = self.stats.get("heard", 0) + 1
        if getattr(self.sim, "realtime", None) is not None:
            # a voz em tempo real não tem a fila de áudio: transcreve aqui (já estamos fora da thread principal) e entra
            # como uma fala escrita
            try:
                text = stt.transcribe(audio, sample_rate)
            except Exception as exc:  # noqa: BLE001
                self._out(f"[yellow]📡🎤 não consegui transcrever: {escape(str(exc)[:120])}[/]")
                self.on_unheard("placa", f"{type(exc).__name__}: {exc}")
                return
            if text:
                self._out(f"[bold cyan]🎤 (placa)>[/] {escape(text)}")
                self.sim.jobs.put(("heard", (text, "placa")))
            else:
                self.on_unheard("placa", "")
            return
        self.sim.jobs.put(("audio", (audio, sample_rate, stt, "placa")))

    def on_reply(self, reply: Any, task: Any = None) -> None:
        """Uma resposta do Bip saiu (`Simulator._deliver_reply`, thread principal). Pergunta feita pelo botão da placa:
        a resposta toma a tela dela (`diz`), porque quem perguntou está olhando para a placa — e no modo casa quem fala
        é o celular ou a TV, talvez em outro cômodo. Outra resposta, com o espelho ligado: a legenda e a boca (`fala`),
        já que no modo casa o `sim.state` nem passa por "falando"."""
        link = self.link
        if link is None or not link.connected:
            return
        text = " ".join(board_text(radio_text(getattr(reply, "text", "") or "")).split())  # o que a fonte da placa desenha
        if not text:
            return
        meta = getattr(task, "meta", None) or {}
        if meta.get("origin") == "placa":
            self._end_board_turn()
            # em pedaços entre palavras, sem "(1/3)": a placa junta tudo numa resposta só e rola; passando de 3, "…"
            # a placa quebra sozinha a palavra mais larga que a tela; aqui só a que não caberia num pedaço (um link)
            parts = split_parts(break_long_words(text, BOARD_REPLY_BYTES), BOARD_REPLY_BYTES, BOARD_REPLY_PARTS, numbered=True)
            say = getattr(link, "say_parts", None)
            if say is not None:
                say(parts)
            else:
                for verb, part in zip(("diz", "diz2", "diz3"), parts):
                    link.oled(verb, part)
            self.stats["board_replies"] = self.stats.get("board_replies", 0) + 1
        elif self.prefs.mirror_face:
            link.oled("fala", text)
        else:
            return
        why = self.board_say(getattr(reply, "text", "") or "")  # e a voz, no alto-falante da placa
        if why and meta.get("origin") == "placa" and self.voice is not None and self.prefs.board_voice:
            self._out(f"[dim]📡🔈 a resposta não saiu no alto-falante da placa: {escape(why)}[/]")
        self._last_subtitle = (getattr(reply, "text", "") or "").strip()  # o espelho não manda a mesma frase de novo

    def board_turn(self, origin: str = "placa") -> dict:
        """Como pensar uma fala que veio do botão da placa (`Simulator._respond(..., **isto)`). Quem segura a placa pode
        estar em outro cômodo: quem fala é quem a voz reconheceu, como num aparelho (fora da presença da câmera), nada
        do que a pessoa diz liga rostos aos nomes que o notebook vê, e o modelo sabe que a resposta vai para a telinha."""
        if origin != "placa":
            return {}
        a = self.sim.agent
        mine: dict = {}

        def prepare() -> None:  # com o cadeado do agente, no começo do turno
            vs = getattr(a, "voice_speaker", None)
            a.set_voice_speaker(getattr(vs, "entity", None), getattr(vs, "score", None), via="aparelho:placa",
                                unknown=bool(getattr(vs, "unknown", vs is None)), guess=getattr(vs, "guess", None))
            a.channel_note = BOARD_NOTE
            mine["vs"] = a.voice_speaker
            self._board_vs = a.voice_speaker

        return {"prepare": prepare, "linker": _NoLinker()}

    def _end_board_turn(self) -> None:
        """Depois da resposta: tira a nota da telinha — só se quem fala ainda é o que o turno da placa pôs."""
        a = getattr(self.sim, "agent", None)
        mine = getattr(self, "_board_vs", None)
        if a is None or mine is None:
            return
        with a.lock:
            if getattr(a, "voice_speaker", None) is mine:
                a.voice_speaker = None
                a.channel_note = None
        self._board_vs = None

    def on_unheard(self, origin: str, error: str = "") -> None:
        """A fala que veio do botão da placa não virou texto (ninguém entendeu, ou a transcrição falhou): a placa diz."""
        if origin != "placa" or self.link is None or not self.link.connected:
            return
        if error:
            self._out(f"[yellow]📡🎤 a transcrição falhou: {escape(error[:120])}[/]")
        self.link.oled("diz", BOARD_STT_FAILED if error else BOARD_UNHEARD)
        self.board_say(BOARD_STT_FAILED if error else BOARD_UNHEARD)

    # ------------------------------------------------------------ o rosto do OLED
    def _voice_mode(self) -> str:
        """O que o Bip está fazendo agora em qualquer lugar: no modo casa quem ouve e fala é o aparelho (o `sim.state`
        fica "idle"), e `Simulator._voice_now` junta a voz do notebook com a dos aparelhos."""
        voice_now = getattr(self.sim, "_voice_now", None)
        if callable(voice_now):
            try:
                return str(voice_now()[0])
            except Exception:  # noqa: BLE001 - na dúvida, o estado do notebook
                pass
        return self.sim.state.mode

    def _want(self) -> dict[str, str]:
        st = self.sim.state
        expr = OLED_EXPR.get(st.expression or st.emotion or "neutro", "neutro")
        mode = OLED_MODE.get(self._voice_mode(), "parado")
        alarm = ""
        gas, touch = getattr(self.sim, "gas", None), getattr(self.sim, "touch", None)
        if gas is not None and gas.active:
            from brain.sim.gas_alarm import place

            alarm = "GÁS " + (place(next(iter(gas.leaking.values()))) if gas.leaking else "") + "!"
        elif touch is not None and getattr(touch, "active", False):
            alarm = "ALARME: toque no metal!"
        return {"rosto": expr, "modo": mode, "alarme": alarm.strip()}

    def _mirror(self) -> None:
        now = self.clock()
        for verb, value in self._want().items():
            if self._oled_state.get(verb) != value:
                self._oled_state[verb] = value
                self.link.oled(verb, value)
        st = self.sim.state
        sub = (st.subtitle or "").strip()
        # a legenda só acompanha a voz do próprio notebook (ou a voz em tempo real dele): no modo casa o `subtitle` não
        # muda quando um aparelho fala, e seria uma frase velha — as respostas de lá chegam pelo `on_reply`
        speaking = self.sim.state.mode == "speaking"
        if speaking and sub and sub != self._last_subtitle:
            # a voz em tempo real escreve a legenda aos pedaços: só manda a frase quando ela fechou (pontuação) ou parou de
            # crescer por um instante — senão a legenda do OLED recomeça a cada palavra
            pending, since = self._sub_pending
            if sub != pending:
                self._sub_pending = (sub, now)
            if sub.endswith((".", "!", "?", "…")) or (sub == pending and now - since >= 0.6):
                self._last_subtitle = sub
                self.link.oled("fala", sub)
        elif not speaking and not sub:
            self._last_subtitle = ""

    def demo(self) -> str:
        """Um passeio pelo rosto do OLED (~25 s): para conferir a placa nova sem esperar o Bip fazer cada coisa."""
        if self.link is None or not self.link.connected:
            return "malha: a placa não está conectada"
        link = self.link

        def run() -> None:
            steps = [("vibra", "duplo", 0.4), ("rosto", "feliz", 2.5), ("rosto", "surpreso", 2.0), ("rosto", "triste", 2.0), ("rosto", "sono", 2.0),
                     ("rosto", "neutro", 0.3), ("modo", "ouvindo", 2.5), ("modo", "pensando", 3.0), ("modo", "parado", 0.2),
                     ("fala", "Oi! Eu sou o Bip, e agora também moro nesta plaquinha de rádio.", 5.5),
                     ("diz", "Assim eu respondo quando alguém aperta o botão e pergunta como está a casa.", 5.0),
                     ("alarme", "ALARME de teste", 3.0), ("alarme", "", 0.2)]
            for verb, arg, wait in steps:
                link.oled(verb, arg)
                time.sleep(wait)
            self._oled_state.clear()  # volta ao estado de verdade

        threading.Thread(target=run, name="malha-demo", daemon=True).start()
        return "malha: mostrando as expressões no OLED (~25 s; com o motor ligado, a placa vibra no começo, na resposta e no alarme)"

    # ------------------------------------------------------------ memória, voz e painel
    def _note(self, text: str) -> None:
        self._pending_notes.append(text)
        self._flush_notes()

    def _flush_notes(self) -> None:
        if not self._pending_notes or self.clock() < self._next_note:
            return
        notes, self._pending_notes = self._pending_notes[:8], []
        self._next_note = self.clock() + NOTE_GAP_S
        text = notes[0] if len(notes) == 1 else "pela malha LoRa: " + "; ".join(notes)
        a = self.sim.agent
        try:
            with a.lock:
                a.observe(text)
        except Exception:  # noqa: BLE001
            pass

    def _speak(self, text: str) -> None:
        from brain.sim.touch_alarm import speak_alert

        sim = self.sim
        sim.loop.submit(Task(kind="malha", label="aviso da malha", priority=Priority.REACTIVE, est_s=0.05, fn=lambda ctx: text,
                             deliver=lambda t, task: speak_alert(sim, t, "curioso"), timeout_s=10.0, deliver_ttl_s=120.0,
                             coalesce_key="malha:aviso", meta={"text": text}))

    def _out(self, line: str) -> None:
        try:
            self.sim.out.put(("msg", line))
        except Exception:  # noqa: BLE001
            pass

    def _publish(self, data: dict) -> None:
        pub = getattr(self.sim, "_publish", None)
        if pub is not None:
            pub("malha", data)

    # ------------------------------------------------------------ para o painel e a ferramenta
    def overview(self, hours: float = 24.0) -> dict:
        link = self.link
        st = link.status() if link is not None else {"connected": False}
        out = {"status": st, "prefs": self.prefs.to_dict(), "stats": dict(self.stats), "simulated": list(self.simulated[-5:]),
               "ear": self.ear.status() if self.ear is not None else None,
               "voice": ({**self.voice.status(), "wifi_ip": getattr(link, "wifi_ip", "") if link is not None else ""}
                         if self.voice is not None else None)}
        if link is None:
            return out
        s = summarize(link.store, hours=hours, now=self.clock(), my_pos=link.radar.my_pos)

        def node(n) -> dict:
            km = link.radar.distance(n)
            return {"id": n.id, "name": n.label, "short": n.short, "hw": n.hw, "last": n.last, "snr": n.snr, "rssi": n.rssi,
                    "hops": n.hops, "mqtt": n.mqtt, "km": km, "packets": n.packets, "owner": self.prefs.owner(n.id) is not None}

        out.update({"nodes": [node(n) for n in s["nodes"][:80]], "by_hour": s["by_hour"], "radio": s["radio"], "direct": s["direct"],
                    "relayed": s["relayed"], "mqtt": s["mqtt"], "known": s["known"],
                    "best": node(s["best"]) if s["best"] is not None else None,
                    "far": {**node(s["far"][0]), "km": s["far"][1]} if s["far"] is not None else None,
                    "messages": [dict(m) for m in list(link.messages)[-40:]]})
        return out

    def command(self, arg: str) -> str:
        """`/malha` estado · `/malha enviar texto` · `/malha dm nó texto` · `/malha simular texto` · `/malha demo`."""
        verb, _, rest = arg.strip().partition(" ")
        verb, rest = verb.lower(), rest.strip()
        link = self.link
        if link is None:
            return "malha: desligada (ROBO_MESH_ENABLED=true e a biblioteca: pip install -e '.[malha]')"
        if verb == "demo":
            return self.demo()
        if verb in ("enviar", "canal") and rest:
            return "malha: na fila do canal" if self._send(rest, None, why="/malha") else "malha: não mandei"
        if verb == "dm" and rest:
            who, _, text = rest.partition(" ")
            n = link.node(who)
            target = n.id if n is not None else who
            return f"malha: na fila para {target}" if text and self._send(text, target, why="/malha") else "malha: /malha dm <nó> <texto>"
        if verb == "simular" and rest:
            owners = self.prefs.owners
            owner = owners[0] if owners else {"id": "!00000000", "name": getattr(self.sim.s, "owner_name", "") or "dono"}
            r = self.converse(rest, owner, reply_to=None, simulate=True)
            return f"malha: {r}" if isinstance(r, str) else "malha: pensando… (a resposta aparece aqui e não vai pelo rádio)"
        st = link.status()
        if not st["connected"]:
            where = "pausada" if st["paused_s"] else (st["last_error"] or "procurando a placa na USB")
            return f"malha: sem placa ({where})\n/malha demo · /malha enviar <texto> · /malha dm <nó> <texto> · /malha simular <texto>"
        radio = st.get("radio") or {}
        p = self.prefs
        return (f"malha: {st['name']} ({st['id']}) em {st['port']} · {radio.get('region', '?')} {radio.get('preset', '')} · "
                f"bateria {st['battery'] if st['battery'] is not None else '?'}% · {st['heard_1h']} nó(s) na última hora, {st['known']} conhecidos · "
                f"{st['sent']} mensagens mandadas\n"
                f"donos: {', '.join(o['name'] + ' ' + o['id'] for o in p.owners) or 'nenhum (painel › Malha)'} · "
                f"avisos pelo rádio: {', '.join(p.radio_alerts) or 'nenhum'} · fala em casa: {', '.join(p.speak) or 'nada (só memória)'}\n"
                "/malha demo · /malha enviar <texto> · /malha dm <nó> <texto> · /malha simular <texto>")
