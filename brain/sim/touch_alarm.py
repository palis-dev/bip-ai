"""O Bip reage ao toque no metal da casa (porta, cerca). `brain/body/touch.py` lê a placa; aqui fica o que ele faz.

- **toque rápido** (soltou antes de 2 s): fica surpreso e avisa ("Opa! Alguém encostou na porta."); vários toques
  seguidos no mesmo lugar viram um aviso só.
- **toque contínuo** (alguém segurando): alarme. O rosto fica vermelho ("alerta") na hora, na janela, na tela redonda e
  nos aparelhos da casa, e ele fala que vai ligar os alarmes. O vermelho fica enquanto seguram e mais
  `touch_alarm_hold_s` depois que soltam.

Os avisos saem pela voz do notebook (quando ele fala) ou pelos aparelhos (evento "anuncio", que o app lê em voz alta),
e entram na memória do dia como observação. As frases são fixas: um alarme não espera o modelo pensar.
Tudo roda na thread principal do simulador: `tick()` a cada quadro.
"""

from __future__ import annotations

import random
import time
from typing import TYPE_CHECKING, Callable

from rich.markup import escape

from brain.core.scheduler import Priority, Task

from .voice import NullTTS

if TYPE_CHECKING:
    from brain.body.touch import TouchLink

    from .run import Simulator

PLACES = {"porta": "na porta", "cerca": "na cerca", "portao": "no portão", "janela": "na janela"}
QUICK_LINES = ("Opa! Alguém encostou {onde}.", "Ei, encostaram {onde} agorinha.", "Senti um toque rápido {onde}!")
ALARM_LINES = ("Alguém está mexendo {onde}! Vou ligar os alarmes!", "Tem alguém segurando {onde}! Vou ligar os alarmes!")
QUICK_COOLDOWN_S = 8.0


def place(canal: str) -> str:
    return PLACES.get(canal, f"em {canal}")


def mesh_alert(sim: "Simulator", kind: str, text: str) -> None:
    """O alarme também vai pelo rádio da malha para os donos, se eles escolheram este tipo (`brain/mesh/bridge.py`)."""
    bridge = getattr(sim, "mesh", None)
    if bridge is not None:
        try:
            bridge.alert(kind, text)
        except Exception:  # noqa: BLE001 - o rádio nunca derruba o alarme
            pass


def speak_alert(sim: "Simulator", text: str, expression: str, *, urgent: bool = False) -> None:
    """O Bip fala um aviso da casa (toque no metal, gás): no notebook quando ele fala, senão pelos aparelhos."""
    sim.state.expression = expression
    sim.state.subtitle = text
    sim.out.put(("msg", f"[bold magenta]{escape(sim.s.robot_name)}>[/] {'🚨' if urgent else '😮'} {escape(text)}"))
    if sim.body is not None:
        try:
            sim.body.perform(text, expression, intensity=1.0 if urgent else 0.8)
        except Exception as exc:  # noqa: BLE001
            sim.out.put(("msg", f"[dim]corpo: {escape(str(exc))}[/]"))
    # os aparelhos da casa leem em voz alta só quando o notebook não fala (senão o Mac falaria duas vezes)
    devices_speak = sim.realtime is None and isinstance(sim.tts, NullTTS)
    sim._publish("anuncio", {"kind": "alarme" if urgent else "aviso", "text": text, "speak": devices_speak, "broadcast": True,
                             "expression": expression})
    if sim.realtime is not None:
        sim.jobs.put(("line", "/falar " + text))
    else:
        sim.say(text)


class TouchReactor:
    def __init__(self, sim: "Simulator", link: "TouchLink | None", *, hold_s: float = 10.0,
                 clock: Callable[[], float] = time.time, rng: random.Random | None = None) -> None:
        self.sim = sim
        self.link = link
        self.hold_s = hold_s
        self.clock = clock
        self.rng = rng or random.Random()
        self.held: set[str] = set()  # canais em alarme que ainda estão sendo segurados
        self.red_until = 0.0  # todos soltaram: o vermelho vai até aqui
        self.alarms = 0
        self.quick_touches = 0
        self._last_quick: dict[str, float] = {}

    @property
    def active(self) -> bool:
        return bool(self.held) or self.red_until > 0

    # ------------------------------------------------------------ laço
    def tick(self) -> None:
        if self.link is not None:
            for ev in self.link.events():
                self.handle(ev)
        if not self.active:
            return
        if not self.held and self.clock() >= self.red_until:
            self._end()
            return
        # uma resposta da conversa no meio do alarme troca a expressão: o vermelho volta
        if self.sim.state.expression != "alerta":
            self.sim.state.expression = "alerta"
        body = self.sim.body
        if body is not None and body.emotion != "alerta":
            body.express("alerta", 1.0)

    def handle(self, ev: dict) -> None:
        kind = ev.get("ev")
        canal = str(ev.get("canal") or "porta")
        if kind == "conectado":
            self.sim.out.put(("msg", f"[dim]🚪 toque no metal conectado em {escape(str(ev.get('port')))}[/]"))
        elif kind == "desconectado":
            self.sim.out.put(("msg", "[dim]🚪 toque no metal desconectado (procurando de novo na USB)[/]"))
        elif kind == "rapido":
            self.quick(canal)
        elif kind == "continuo":
            self.alarm(canal)
        elif kind == "solto" and canal in self.held:
            self.held.discard(canal)
            if not self.held:
                self.red_until = self.clock() + self.hold_s
                self.sim.out.put(("msg", f"[dim]🚨 soltaram {escape(place(canal))}; o alarme fica mais {self.hold_s:.0f}s[/]"))
        if kind in ("rapido", "continuo", "solto"):
            self.sim._publish("toque_metal", {"kind": kind, "canal": canal, "ms": ev.get("ms"), "alarme": self.active})

    # ------------------------------------------------------------ reações
    def quick(self, canal: str) -> None:
        """Toque rápido: um aviso, sem pressa (sai quando ele não está falando nem ouvindo)."""
        if self.active:
            return  # já está em alarme: um toque rápido não muda nada
        now = self.clock()
        if now - self._last_quick.get(canal, float("-inf")) < QUICK_COOLDOWN_S:
            return
        self._last_quick[canal] = now
        self.quick_touches += 1
        onde = place(canal)
        text = self.rng.choice(QUICK_LINES).format(onde=onde)
        with self.sim.agent.lock:
            self.sim.agent.observe(f"alguém encostou rapidinho {onde} (sensor de toque)")
        self.sim.out.put(("msg", f"[dim]🚪 toque rápido {escape(onde)}[/]"))

        def deliver(t: str, task: Task) -> None:  # noqa: ARG001
            if not self.active:  # virou alarme enquanto esperava: o alarme já falou
                self._speak(t, "surpreso")

        self.sim.loop.submit(Task(kind="toque", label=f"toque rápido {canal}", priority=Priority.REACTIVE, est_s=0.05, fn=lambda ctx: text,
                                  deliver=deliver, timeout_s=10.0, deliver_ttl_s=20.0, coalesce_key=f"toque:{canal}", meta={"text": text}))

    def alarm(self, canal: str) -> None:
        """Toque contínuo: vermelho na hora e fala por cima do que estiver falando."""
        new_place = canal not in self.held
        self.held.add(canal)
        self.red_until = 0.0
        self.sim.state.expression = "alerta"
        if self.sim.body is not None:
            self.sim.body.express("alerta", 1.0)
        if not new_place:
            return
        self.alarms += 1
        onde = place(canal)
        mesh_alert(self.sim, "toque", f"alguém está segurando {onde}! Alarme ligado.")
        with self.sim.agent.lock:
            self.sim.agent.observe(f"alguém ficou segurando {onde}; o alarme foi acionado (sensor de toque)")
        self.sim.out.put(("msg", f"[bold red]🚨 toque contínuo {escape(onde)}: alarme[/]"))
        self._speak(self.rng.choice(ALARM_LINES).format(onde=onde), "alerta", urgent=True)

    def _speak(self, text: str, expression: str, *, urgent: bool = False) -> None:
        speak_alert(self.sim, text, expression, urgent=urgent)

    def _end(self) -> None:
        self.red_until = 0.0
        self.held.clear()
        self.sim.state.expression = "neutro"
        if self.sim.body is not None:
            self.sim.body.express("neutro")
        self.sim.out.put(("msg", "[dim]🚨 alarme encerrado: ninguém mexendo há um tempo[/]"))
        self.sim._publish("toque_metal", {"kind": "fim", "alarme": False})

    # ------------------------------------------------------------ /toque
    def command(self, arg: str) -> str:
        """`/toque` estado · `/toque rapido [canal]` · `/toque continuo [canal]` · `/toque solto [canal]` · `/toque parar`."""
        parts = arg.split()
        verb = parts[0].lower() if parts else ""
        canal = parts[1].lower() if len(parts) > 1 else "porta"
        if verb in ("rapido", "rápido", "continuo", "contínuo", "solto"):
            self.handle({"ev": verb.replace("á", "a").replace("í", "i"), "canal": canal, "ms": 0})
            return f"toque no metal: simulei '{verb}' {place(canal)}"
        if verb in ("parar", "fim"):
            if self.active:
                self._end()
            return "toque no metal: alarme encerrado"
        st = self.link.status() if self.link is not None else None
        if st is None:
            board = "placa desligada (ROBO_TOUCH_PORT=auto procura na USB)"
        elif st["connected"]:
            board = f"placa em {st['port']}" + (f" · encostando: {', '.join(st['touching'])}" if st["touching"] else "")
        else:
            board = f"procurando a placa na USB ({st['last_error'] or 'nenhuma respondeu ainda'})"
        alarm = (f"ALARME ({', '.join(sorted(self.held))} segurando)" if self.held else
                 f"alarme acabando em {max(0.0, self.red_until - self.clock()):.0f}s" if self.red_until else "sem alarme")
        return (f"toque no metal: {board} · {alarm} · {self.quick_touches} toques rápidos · {self.alarms} alarmes\n"
                "/toque rapido [porta|cerca] · /toque continuo [canal] · /toque solto [canal] · /toque parar")
