"""O Bip reage ao sensor de gás da casa. `brain/body/gas.py` ouve o ESP8266; aqui fica o que ele faz.

- **gás** (o sensor passou do limiar): alarme. O rosto fica vermelho ("alerta") na hora, na janela, na tela redonda e
  nos aparelhos da casa, e ele fala por cima do que estiver falando. Enquanto o gás continuar, repete a cada
  `gas_repeat_s`. Quando o ar volta ao normal ele avisa e o vermelho acaba; se o sensor cair no meio do alarme, o
  vermelho ainda fica `gas_alarm_hold_s`.
- **sensor calado ou com o fio solto**: um aviso calmo (no máximo um a cada 10 min por sensor) — sensor de gás
  desligado sem ninguém saber é pior que nenhum.

As frases são fixas (um alarme não espera o modelo pensar) e tudo entra na memória do dia como observação.
Roda na thread principal do simulador: `tick()` a cada quadro. Sem sensor, `/gas alarme` e `/gas limpo` simulam.
"""

from __future__ import annotations

import random
import time
from typing import TYPE_CHECKING, Callable

from rich.markup import escape

from brain.core.scheduler import Priority, Task

from .touch_alarm import mesh_alert, speak_alert

if TYPE_CHECKING:
    from brain.body.gas import GasLink

    from .run import Simulator

PLACES = {"cozinha": "na cozinha", "sala": "na sala", "garagem": "na garagem", "area": "na área de serviço", "lavanderia": "na lavanderia",
          "quarto": "no quarto", "banheiro": "no banheiro", "corredor": "no corredor", "casa": "em casa"}
ALARM_LINES = ("Atenção! Senti cheiro de gás {onde}! Abram as janelas e não acendam nada!",
               "Cuidado! Tem gás no ar {onde}! Abram tudo e não liguem nenhuma luz!")
REPEAT_LINES = ("Ainda estou sentindo gás {onde}. Saiam de perto e deixem o ar entrar!",
                "O gás continua {onde}. Janelas abertas, e nada de fogo!")
CLEAR_LINES = ("Ufa! O ar {onde} voltou ao normal.", "Pronto, não sinto mais gás {onde}.")
LOST_LINE = "Perdi o contato com o sensor de gás {onde}. Alguém pode ver se ele está ligado?"
FAULT_LINE = "O sensor de gás {onde} parou de medir. Alguém pode olhar o fio dele?"
NOTICE_COOLDOWN_S = 600.0


def place(local: str) -> str:
    return PLACES.get(local, f"em {local}")


class GasReactor:
    def __init__(self, sim: "Simulator", link: "GasLink | None", *, hold_s: float = 10.0, repeat_s: float = 30.0,
                 clock: Callable[[], float] = time.time, rng: random.Random | None = None) -> None:
        self.sim = sim
        self.link = link
        self.hold_s = hold_s
        self.repeat_s = repeat_s
        self.clock = clock
        self.rng = rng or random.Random()
        self.leaking: dict[str, str] = {}  # sensores em alarme agora: id → local
        self.red_until = 0.0  # o sensor caiu no meio do alarme: o vermelho vai até aqui
        self.alarms = 0
        self._repeat_at = 0.0
        self._last_notice: dict[tuple[str, str], float] = {}

    @property
    def active(self) -> bool:
        return bool(self.leaking) or self.red_until > 0

    # ------------------------------------------------------------ laço
    def tick(self) -> None:
        if self.link is not None:
            for ev in self.link.events():
                self.handle(ev)
        if not self.active:
            return
        now = self.clock()
        if not self.leaking and now >= self.red_until:
            self._end()
            return
        if self.leaking and self.repeat_s > 0 and now >= self._repeat_at:
            self._repeat_at = now + self.repeat_s
            onde = place(next(iter(self.leaking.values())))
            speak_alert(self.sim, self.rng.choice(REPEAT_LINES).format(onde=onde), "alerta", urgent=True)
        # uma resposta da conversa no meio do alarme troca a expressão: o vermelho volta
        if self.sim.state.expression != "alerta":
            self.sim.state.expression = "alerta"
        body = self.sim.body
        if body is not None and body.emotion != "alerta":
            body.express("alerta", 1.0)

    def handle(self, ev: dict) -> None:
        kind = ev.get("ev")
        sid = str(ev.get("id") or "?")
        local = str(ev.get("local") or "casa")
        onde = place(local)
        if kind == "conectado":
            self.sim.out.put(("msg", f"[dim]🔥 sensor de gás {escape(onde)} conectado ({escape(str(ev.get('ip')))})[/]"))
        elif kind == "esquecido":  # a placa saiu do cadastro com o alarme ligado: ninguém mais vai dizer "ok"
            self._clear(sid, local, announce=False)
        elif kind == "sumiu":
            self.sim.out.put(("msg", f"[yellow]🔥 o sensor de gás {escape(onde)} parou de mandar leituras[/]"))
            self._clear(sid, local, announce=False)
            self._notice(sid, "sumiu", LOST_LINE.format(onde=onde), f"o sensor de gás {onde} parou de responder")
        elif kind == "estado":
            estado = ev.get("estado")
            if estado == "gas":
                self.alarm(sid, local, ev)
            else:
                self._clear(sid, local, announce=estado == "ok")
                if estado == "falha":
                    self.sim.out.put(("msg", f"[yellow]🔥 o sensor de gás {escape(onde)} está com a leitura zerada (fio do AO solto?)[/]"))
                    self._notice(sid, "falha", FAULT_LINE.format(onde=onde), f"o sensor de gás {onde} parou de medir (fio solto?)")
                elif estado == "aquecendo":
                    self.sim.out.put(("msg", f"[dim]🔥 sensor de gás {escape(onde)} aquecendo (uns 2 min até começar a valer)[/]"))
                elif ev.get("antes") in ("aquecendo", "falha"):
                    self.sim.out.put(("msg", f"[dim]🔥 sensor de gás {escape(onde)} pronto (leitura {ev.get('raw')}, alarme acima de {ev.get('limiar')})[/]"))
        if kind in ("estado", "sumiu"):
            self.sim._publish("gas", {"kind": kind, "id": sid, "local": local, "estado": ev.get("estado"), "raw": ev.get("raw"),
                                      "limiar": ev.get("limiar"), "alarme": self.active})

    # ------------------------------------------------------------ reações
    def alarm(self, sid: str, local: str, ev: dict | None = None) -> None:
        """Gás: vermelho na hora e fala por cima do que estiver falando."""
        new = sid not in self.leaking
        self.leaking[sid] = local
        self.red_until = 0.0
        self.sim.state.expression = "alerta"
        if self.sim.body is not None:
            self.sim.body.express("alerta", 1.0)
        self._clouds(True)
        if not new:
            return
        self.alarms += 1
        self._repeat_at = self.clock() + self.repeat_s
        onde = place(local)
        reading = f" (leitura {ev.get('raw')}, limiar {ev.get('limiar')})" if ev and ev.get("limiar") else ""
        mesh_alert(self.sim, "gas", f"GÁS {onde}! Abram as janelas e não acendam nada.")
        with self.sim.agent.lock:
            self.sim.agent.observe(f"o sensor de gás detectou gás {onde}; o alarme foi acionado")
        self.sim.out.put(("msg", f"[bold red]🚨 GÁS {escape(onde)}{escape(reading)}: alarme[/]"))
        speak_alert(self.sim, self.rng.choice(ALARM_LINES).format(onde=onde), "alerta", urgent=True)

    def _clear(self, sid: str, local: str, *, announce: bool) -> None:
        """Este sensor não está mais em alarme. Se era o último: o ar voltou ao normal (`announce`: ele avisa e o vermelho
        acaba) ou o sensor caiu no meio do alarme (o vermelho ainda fica `hold_s`)."""
        if self.leaking.pop(sid, None) is None or self.leaking:
            return
        if not announce:
            self.red_until = self.clock() + self.hold_s
            return
        onde = place(local)
        mesh_alert(self.sim, "gas", f"o ar {onde} voltou ao normal.")
        with self.sim.agent.lock:
            self.sim.agent.observe(f"o ar {onde} voltou ao normal (sensor de gás)")
        self._end()
        speak_alert(self.sim, self.rng.choice(CLEAR_LINES).format(onde=onde), "feliz")

    def _notice(self, sid: str, kind: str, text: str, note: str) -> None:
        """Aviso calmo (sensor calado, fio solto): sai quando ele não está falando nem ouvindo, sem repetir toda hora."""
        now = self.clock()
        if now - self._last_notice.get((sid, kind), float("-inf")) < NOTICE_COOLDOWN_S:
            return
        self._last_notice[(sid, kind)] = now
        with self.sim.agent.lock:
            self.sim.agent.observe(note)
        self.sim.loop.submit(Task(kind="gas", label=f"sensor de gás {kind}", priority=Priority.REACTIVE, est_s=0.05, fn=lambda ctx: text,
                                  deliver=lambda t, task: speak_alert(self.sim, t, "confuso"), timeout_s=10.0, deliver_ttl_s=60.0,
                                  coalesce_key=f"gas:{sid}:{kind}", meta={"text": text}))

    def _clouds(self, on: bool) -> None:
        """Nuvens de gás na tela do rosto enquanto o alarme durar (o vermelho sozinho é também o alarme do toque no metal)."""
        face = getattr(self.sim.body, "face", None)
        if face is not None and hasattr(face, "fx"):
            try:
                face.fx("gas", on)
            except Exception:  # noqa: BLE001 - a tela nunca derruba o alarme
                pass

    def _end(self) -> None:
        self.red_until = 0.0
        self.leaking.clear()
        self._clouds(False)
        self.sim.state.expression = "neutro"
        if self.sim.body is not None:
            self.sim.body.express("neutro")
        self.sim.out.put(("msg", "[dim]🚨 alarme de gás encerrado[/]"))
        self.sim._publish("gas", {"kind": "fim", "alarme": False})

    # ------------------------------------------------------------ /gas
    def command(self, arg: str) -> str:
        """`/gas` estado · `/gas alarme [local]` · `/gas limpo [local]` · `/gas parar`."""
        parts = arg.split()
        verb = parts[0].lower() if parts else ""
        local = parts[1].lower() if len(parts) > 1 else "cozinha"
        if verb in ("alarme", "gas", "gás"):
            self.handle({"ev": "estado", "id": f"sim-{local}", "local": local, "estado": "gas", "antes": "ok"})
            return f"sensor de gás: simulei gás {place(local)}"
        if verb in ("limpo", "ok"):
            self.handle({"ev": "estado", "id": f"sim-{local}", "local": local, "estado": "ok", "antes": "gas"})
            return f"sensor de gás: simulei o ar normal {place(local)}"
        if verb in ("parar", "fim"):
            if self.active:
                self._end()
            return "sensor de gás: alarme encerrado"
        st = self.link.status() if self.link is not None else None
        if st is None:
            sensors = "desligado (ROBO_GAS_ENABLED=true liga)"
        elif not st["listening"]:
            sensors = f"sem conseguir ouvir a rede ({st['last_error'] or 'abrindo a porta'})"
        elif not st["sensors"]:
            sensors = f"ouvindo a porta UDP {st['port']}; nenhum sensor apareceu ainda"
        else:
            sensors = " · ".join(
                f"{place(x['local'])}: {x['estado'] if x['online'] else 'SEM SINAL há ' + format(x['age_s'], '.0f') + 's'}"
                f" (leitura {x['raw']}, base {x['base']}, alarme acima de {x['limiar']}; {x['ip']})" for x in st["sensors"])
        alarm = (f"ALARME ({', '.join(place(v) for v in self.leaking.values())})" if self.leaking else
                 f"alarme acabando em {max(0.0, self.red_until - self.clock()):.0f}s" if self.red_until else "sem alarme")
        return (f"sensor de gás: {sensors} · {alarm} · {self.alarms} alarmes\n"
                "/gas alarme [cozinha] · /gas limpo [cozinha] · /gas parar")
