"""Simulador do robô no Mac — a mesma experiência do hardware final.

    display  -> janela do rosto (tela cheia no --demo)     câmera  -> câmera do Mac
    microfone-> microfone do Mac (espaço = falar)          alto-falante -> `say` do macOS
    cérebro  -> Qwen3.5 + EmbeddingGemma no Ollama local   (no Pi: tudo igual, com Piper no lugar do `say`)

    robo-sim                 # janela + câmera + voz, modelos reais (Ollama)
    robo-sim --demo          # tela cheia, sem painel de depuração, cumprimenta quem conhece
    robo-sim --fake          # cérebro falso (sem Ollama), para testar fluxo/câmera/voz
    robo-sim --cameras       # lista as câmeras que o OpenCV enxerga e sai

Teclas na janela: espaço = falar (para sozinho quando você para) · o = olhar a câmera ·
d = painel de depuração · c = miniatura da câmera · f = tela cheia · q/Esc = sair.
O terminal continua aceitando texto e os comandos "/" (reserva).

Threads: a principal cuida de câmera + percepção + janela + teclas (o OpenCV exige a thread
principal no macOS); uma lê o terminal; uma "trabalha" (modelo, memória, SQLite, STT, TTS).
Só a thread de trabalho toca no Agent.
"""

from __future__ import annotations

import argparse
import queue
import sys
import threading
import time
from types import SimpleNamespace

import numpy as np
from rich.console import Console
from rich.markup import escape

from brain.affect.prosody import analyze_prosody
from brain.affect.vision import cues_from_frames
from brain.cli import build_fake_agent, evolution_command, handle_command
from brain.config import Settings, load_settings
from brain.core.agent import Agent, Reply, build_agent
from brain.core.scheduler import BrainLoop, Priority, Task
from brain.core.persona import EMOJI
from brain.profile import Profile
from brain.body import GESTURES, Body, build_body_driver, build_face, build_gas, build_touch
from brain.mesh.link import build_mesh, mesh_ports, reserve_for
from brain.body.poses import EMOTION_POSES
from brain.sim.camera import FrameSource, list_cameras, open_camera, to_jpeg_b64
from brain.sim.face_window import FaceRenderer, FaceState, FaceWindow
from brain.sim.identity import IdentityLinker
from brain.sim.perception import Perception, PerceptionEvent, build_engine
from brain.sim.gas_alarm import GasReactor
from brain.sim.touch_alarm import TouchReactor
from brain.sim.realtime import RealtimeVoice
from brain.sim.voice import STT, TTS, MacSayTTS, NullSTT, NullTTS, Recorder, Speech, build_stt, build_tts, microphone_available
from brain.sim.vision_stream import VISUAL_QUESTION_RE, VisionStream
from brain.sim.voiceid import VoiceIdentifier, build_speaker_engine

console = Console()

SIM_HELP = """\
teclas na janela: espaço = falar · m = mudo · o = olhar · d = depuração · c = câmera · f = tela cheia · q/Esc = sair
/olhar [pergunta]        o robô examina a câmera em detalhe e responde (modelo multimodal, sempre local) — ele já vê o tempo todo: /cena mostra o que está vendo
/rosto Nome [relação]    cadastra o rosto que está na câmera para essa pessoa (repita 2-3x em ângulos diferentes)
/rostos                  rostos cadastrados por pessoa
/esquecer-rosto Nome     apaga os rostos cadastrados dessa pessoa
/quem                    quem está na frente agora (e quem está falando, pela voz)
/voz Nome                guarda a última voz ouvida como amostra dessa pessoa · /vozes lista · /esquecer-voz Nome apaga
/falar texto             o robô fala o texto (testa a voz)
/gesto nome [0.3-1]      o corpo faz um gesto (acenar, abraco, comemorar, cocar_cabeca, dar_de_ombros, apontar, negar, concordar, encolher, rir, dancar…) · /gestos lista
/postura emoção          postura de fundo do corpo (feliz, triste, irritado…) · /corpo estado dos 16 servos e do transporte (emulador/serial/tcp)
/tela [expressão]        o rosto de verdade (ESP32 com a tela redonda): estado, ou uma reação rápida · /tela dormir · /tela acordar
/toque [rapido|continuo|solto] [canal]  toque no metal (porta, cerca): estado, ou simula um toque · /toque parar encerra o alarme
/gas [alarme|limpo] [local]  sensor de gás (ESP8266 pelo Wi‑Fi): estado, ou simula · /gas parar encerra o alarme
/placas                  as placas da casa (ESP e sensores): quem está online, o que há na USB · placa nova: painel → Placas
/radar                   radar de pessoas pelo Wi‑Fi: em que cômodos há movimento agora (o sinal das placas balança quando alguém passa)
/sentimento              estado emocional percebido agora (voz + palavras + câmera) e o que o robô sente
/evoluir                 roda um ciclo da auto-evolução agora · /evolucao mostra o que ele aprendeu sobre o próprio jeito
/travar chave            trava algo para a evolução não mexer (humanity, verbosity, intelligence, traits, principles, rules, people) · /destravar chave
/desfazer id             desfaz uma mudança da evolução (id na lista do /evolucao ou no painel)
/fila                    o event loop do cérebro: tarefas na fila/rodando/prontas, faixa do modelo, disjuntor
/codigo texto            pede uma mudança no próprio código (o modelo de código propõe; você aprova no painel → o Bip reinicia)
/propostas · /proposta id · /aprovar id · /rejeitar id · /reverter id   propostas de código pelo terminal
/painel                  endereço do painel web (personalidade, cérebro, família, sentimento, evolução)
/ajuda                   comandos do chat (memórias, pessoas, dormir, rota, feedback, stats, sair)"""

HINT = "espaço: falar · o: olhar · b: corpo/rosto · d: debug · f: tela cheia · q: sair"
HINT_REALTIME = "espaço: falar · m: mudo · o: olhar · b: corpo/rosto · d: debug · f: tela cheia · q: sair"
KEY_SPACE, KEY_ESC = 32, 27


class Simulator:
    def __init__(
        self,
        agent: Agent,
        perception: Perception,
        camera: FrameSource,
        settings: Settings,
        *,
        window: FaceWindow | None,
        renderer: FaceRenderer | None = None,
        recorder: Recorder | None = None,
        stt: STT | None = None,
        tts: TTS | None = None,
        proactive: bool = False,
        describe_unknown: bool = True,
        debug: bool = True,
    ) -> None:
        self.agent = agent
        self.perception = perception
        agent.perception = perception  # os olhos do robô, para as ferramentas que mostram o que ele vê (brain/tools/cameras.py)
        self.camera = camera
        self.s = settings
        self.window = window
        self.renderer = renderer or (FaceRenderer(settings.robot_name, scale=settings.window_scale) if window else None)
        self.recorder = recorder
        self.stt: STT = stt or NullSTT()
        self.tts: TTS = tts or NullTTS()
        self.proactive = proactive
        self.describe_unknown = describe_unknown
        self.state = FaceState(debug=debug, hint=HINT if window else "", reduced_motion=agent.profile.reduce_motion)
        self.jobs: queue.Queue = queue.Queue()
        self.out: queue.Queue = queue.Queue()
        self.running = True
        self.quit_on_eof = True
        self.speech: Speech | None = None
        self._speech_lock = threading.Lock()
        self.realtime: RealtimeVoice | None = None
        self.linker = IdentityLinker(agent, perception, settings)
        self.panel_url: str | None = None  # painel web, quando ligado
        self.events = None  # EventBus do painel (SSE), quando ligado
        self.body: Body | None = None  # corpo (emulador de servos na janela e/ou ESP de verdade)
        # a voz que acontece num aparelho (navegador): o modo e o volume que ele conta, para o corpo e o rosto acompanharem
        self.remote_voice: dict[str, dict] = {}
        # toque no metal (porta, cerca): rápido = aviso; contínuo = alarme com o rosto vermelho. Sem placa, /toque simula.
        self.touch = TouchReactor(self, None, hold_s=settings.touch_alarm_hold_s)
        # sensor de gás (MQ num ESP8266, pelo Wi‑Fi): gás = alarme com o rosto vermelho. Sem sensor, /gas simula.
        self.gas = GasReactor(self, None, hold_s=settings.gas_alarm_hold_s, repeat_s=settings.gas_repeat_s)
        self.speech_server = None  # modo casa: o Whisper do servidor dos aparelhos (o ouvido da placa da malha também usa)
        self.mesh = None  # a malha LoRa (`MeshBridge`): a placa Heltec com Meshtastic; sem placa, /malha simular testa a conversa
        self.boards = None  # gerente das placas (`BoardManager`): cadastro, USB e quem está online; o painel o busca aqui a cada pedido
        self.state.show_body = settings.body_view
        # event loop do cérebro: fila com prioridade (responder > reagir > fundo), faixa exclusiva do modelo e entrega
        # dos resultados pela thread principal só quando o robô não está falando/ouvindo
        self.loop = agent.attach_loop(BrainLoop(workers=3, on_event=self._on_loop_event))
        self._last_loop_publish = 0.0
        # visão contínua: descreve a câmera (modelo local) sempre que a cena muda; nunca enquanto o cérebro responde
        self.vision = VisionStream(agent, perception, settings, jpeg=lambda f: to_jpeg_b64(f, min(settings.vision_max_side, 512)),
                                   is_busy=self._brain_busy)
        self.vision.on_scene.append(self._on_scene)
        self._last_scene_refresh = 0.0
        # sentimento pela câmera: diferença de quadros + proximidade do rosto
        self._prev_gray: np.ndarray | None = None
        self._prev_closeness: float | None = None
        agent.on_profile_change.append(self._on_profile_change)
        agent.on_sleep.append(lambda rep: self.out.put(("msg", f"[dim]zzz {escape(rep.summary())}[/]")))
        # software auto-evolutivo: o Bip avisa (falando) quando uma proposta fica pronta e reinicia quando o dono aprova
        self.restart_reason: str | None = None
        if agent.selfcode is not None:
            agent.selfcode.announce = self.announce
            agent.selfcode.restart_handler = self.request_restart
            agent.selfcode.listeners.append(self._on_selfcode_event)

    # ------------------------------------------------------------ código
    def announce(self, text: str) -> None:
        """Uma frase do próprio Bip fora de uma conversa (proposta pronta, voltei do reinício…). Entra no event loop e só
        sai quando ele não está falando nem ouvindo; na voz em tempo real, a voz da OpenAI fala com o jeito dela."""
        self.out.put(("msg", f"[bold magenta]🔧 {escape(text)}[/]"))

        def deliver(t: str, task: Task) -> None:  # noqa: ARG001
            if self.realtime is not None:
                self.jobs.put(("line", "/falar " + t))
            else:
                self.state.subtitle = t
                self.say(t)

        self.loop.submit(Task(kind="aviso", label=text[:48], priority=Priority.REACTIVE, est_s=0.05, fn=lambda ctx: text,
                              deliver=deliver, timeout_s=10.0, deliver_ttl_s=900.0, meta={"text": text}))

    def request_restart(self, reason: str) -> None:
        """O dono aprovou uma mudança de código: fecha tudo com calma (câmera, voz, event loop) e o main() volta com o código novo."""
        self.restart_reason = reason
        self.out.put(("msg", f"[bold yellow]🔧 reiniciando para aplicar: {escape(reason)}[/]"))
        self.state.subtitle = "reiniciando com o código novo…"
        self.state.mode = "thinking"
        self.running = False

    def _on_selfcode_event(self, ev: dict) -> None:
        kind = ev.get("kind")
        if kind == "stage" and ev.get("level") in ("aviso", "erro"):
            self.out.put(("msg", f"[dim]🔧 #{ev.get('intent_id')} {escape(str(ev.get('stage')))}: {escape(str(ev.get('message'))[:140])}[/]"))
        elif kind == "intent":
            i = ev.get("intent") or {}
            self.out.put(("msg", f"[dim]🔧 intenção #{i.get('id')} [{i.get('status')}] ({i.get('source')}): {escape(str(i.get('title'))[:100])}[/]"))
        elif kind == "proposal":
            p = ev.get("proposal") or {}
            if p.get("status") not in ("gerando", "validando"):
                self.out.put(("msg", f"[dim]🔧 proposta #{p.get('id')} {p.get('status')}: {escape(str(p.get('summary') or p.get('error') or '')[:120])}[/]"))

    def _on_profile_change(self, old: Profile, new: Profile) -> None:
        """Perfil salvo no painel: a voz local (plano B) segue a voz escolhida; o resto o Agent já aplica."""
        self.state.reduced_motion = new.reduce_motion
        if isinstance(self.tts, MacSayTTS):
            if new.voice != old.voice and MacSayTTS.has_voice(new.local_voice):
                self.tts.voice = new.local_voice
                self.tts.name = f"say:{new.local_voice}"
            self.tts.rate = new.local_rate
        self.out.put(("msg", f"[dim]🎛 perfil aplicado: {escape(new.summary())}[/]"))

    def _brain_busy(self) -> bool:
        """O cérebro está falando com o modelo (resposta, sono, evolução) ou ouvindo/pensando/falando: a visão espera.
        O modelo local atende um pedido por vez — a conversa tem prioridade sobre a descrição da câmera."""
        if self.state.mode in ("thinking", "speaking", "listening"):
            return True
        if self.realtime is not None and getattr(self.realtime, "_response_active", False):
            return True
        return self.agent.inflight > 0

    def _on_scene(self, scene) -> None:
        """Nova descrição da câmera: terminal, painel e (com debounce) as instruções da voz em tempo real."""
        self.out.put(("msg", f"[dim]👁 {escape(scene.text)}" + (f" · mudou: {escape(scene.change)}" if scene.change else "") + f" ({scene.latency_s:.1f}s)[/]"))
        self._publish("scene", scene.to_dict())
        now = time.time()
        if self.realtime is not None and (scene.change or now - self._last_scene_refresh > 20.0):
            self._last_scene_refresh = now
            self.jobs.put(("scene", scene.text))

    def enable_touch(self, link) -> None:
        """Liga a placa de toque no metal (`TouchLink`): os eventos dela chegam à thread principal a cada quadro."""
        self.touch.link = link

    def enable_gas(self, link) -> None:
        """Liga a escuta dos sensores de gás (`GasLink`): os eventos chegam à thread principal a cada quadro."""
        self.gas.link = link
        if self.boards is not None:  # as placas com função gás alimentam o mesmo `GasLink` (tanto faz quem foi ligado primeiro)
            self.boards.attach_gas(link)

    def enable_mesh(self, link) -> None:
        """Liga a placa da malha LoRa (`MeshLink`): os eventos dela chegam à thread principal a cada quadro."""
        if link is None:
            self.mesh = None
            return
        from brain.mesh.bridge import MeshBridge
        from brain.mesh.prefs import PrefsStore

        self.mesh = MeshBridge(self, link, PrefsStore(link.store.folder))
        if getattr(self.s, "mesh_ear_enabled", True):  # a voz do microfone da placa, pelo Wi‑Fi (segurar o botão 2 s)
            from brain.mesh.ear import MeshEar, load_secret

            # o segredo que o malha-firmware gravou na placa (data/malha/segredo do projeto): assina o endereço da voz
            secret = load_secret(link.store.folder)
            self.mesh.ear = MeshEar(self.mesh.hear, port=getattr(self.s, "mesh_ear_port", 8768), secret=secret)
            if getattr(self.s, "mesh_voice_enabled", True):  # a voz do Bip no alto-falante da placa, pelo mesmo Wi‑Fi
                from brain.mesh.voice import BoardVoice, build_synth

                synth, name = build_synth(self.s)
                self.mesh.voice = BoardVoice(secret, synth, name=name, port=getattr(self.s, "mesh_voice_port", 8769))
        tools = getattr(self.agent, "tools", None)
        if tools is not None:
            tools.mesh = self.mesh  # a ferramenta `malha`

    def enable_boards(self, manager) -> None:
        """Liga o gerente das placas (`BoardManager`): os avisos dele vão para o barramento (tipo "placas") e o terminal.
        Ele tem as próprias threads: o laço principal não ganha tick."""
        self.boards = manager
        if manager is None:
            return
        manager.publish = self._publish
        manager.out = lambda text: self.out.put(("msg", text))  # a linha já vem em marcação do rich
        tools = getattr(self.agent, "tools", None)
        if tools is not None:
            tools.radar = manager.radar  # a ferramenta `radar` (None com ROBO_RADAR_ENABLED=false)
        if self.gas.link is not None:
            manager.attach_gas(self.gas.link)

    def enable_body(self, driver=None, face=None) -> Body:
        """Liga o corpo: comandos do cérebro vão para o emulador (janela) e, se houver, para o ESP.
        `face`: o rosto de verdade (`FaceLink`, ESP32 com a tela redonda) — recebe as mesmas intenções do corpo."""
        self.body = Body(driver)
        self.body.face = face
        self.agent.body = self.body
        self.body.on_command.append(lambda e: self._publish("body", {"kind": "cmd", "line": e["line"], "ts": e["ts"]}))
        self.body.on_telemetry.append(lambda t: self._publish("body", {"kind": "pose", **t}, keep=False))
        self.body.on_face.append(self._on_face_event)
        return self.body

    _TOUCH_GESTURE = {"clique": ("rir", 0.5), "duplo": ("abraco", 0.6), "segurar": ("abraco", 0.8)}

    def _on_face_event(self, ev: dict) -> None:
        """Thread principal: a tela conectou/caiu ou alguém apertou o botão dela (um carinho no Bip)."""
        kind = ev.get("ev")
        if kind == "conectado":
            self.out.put(("msg", f"[dim]🙂 rosto conectado em {escape(str(ev.get('port')))} ({escape(str(ev.get('fw')))})[/]"))
            self._publish("body", {"kind": "rosto", "connected": True, "port": ev.get("port")})
        elif kind == "desconectado":
            self.out.put(("msg", "[dim]🙂 rosto desconectado (procurando de novo na USB)[/]"))
            self._publish("body", {"kind": "rosto", "connected": False})
        elif kind == "toque":
            touch = str(ev.get("kind", "clique"))
            self.out.put(("msg", f"[dim]🤗 carinho no rosto ({escape(touch)})[/]"))
            name, scale = self._TOUCH_GESTURE.get(touch, ("rir", 0.5))
            if self.body is not None:
                self.body.gesture(name, scale, face=False)  # o rosto já reagiu sozinho
            self._publish("body", {"kind": "toque", "gesto": touch})

    def note_remote_voice(self, device_id: str, *, mode: str | None = None, level: float | None = None) -> None:
        """Um aparelho conta o que o Bip está fazendo nele (ouvindo/pensando/falando) e o volume da fala."""
        now = time.time()
        rv = self.remote_voice.setdefault(device_id or "?", {"mode": "idle", "ts": now, "level": 0.0, "level_ts": 0.0})
        if mode is not None:
            rv["mode"], rv["ts"] = mode, now
        if level is not None:
            rv["level"], rv["level_ts"] = max(0.0, min(1.0, level)), now
            if rv["mode"] != "speaking":
                rv["mode"] = "speaking"
            rv["ts"] = now

    _MODE_RANK = {"speaking": 3, "listening": 2, "thinking": 1}

    def _voice_now(self) -> tuple[str, float]:
        """O que o Bip está fazendo agora, em qualquer lugar: a voz do notebook ou a de um aparelho. Volume 0 = sem medida."""
        if self.state.mode != "idle":
            return self.state.mode, self.state.level
        now, best = time.time(), None
        for rv in self.remote_voice.values():
            m = rv["mode"]
            # falando: o aparelho repete a cada 5 s; ouvindo/pensando não repetem (dura o turno)
            if m == "idle" or now - rv["ts"] > (8.0 if m == "speaking" else 30.0):
                continue
            if best is None or self._MODE_RANK.get(m, 0) > self._MODE_RANK.get(best["mode"], 0):
                best = rv
        if best is None:
            return "idle", 0.0
        level = best["level"] if best["mode"] == "speaking" and now - best["level_ts"] < 0.5 else 0.0
        return best["mode"], level

    def _body_intensity(self) -> float:
        """Quão forte o robô está sentindo com quem fala → amplitude da postura (0.4 discreto … 1.0 bem marcado)."""
        try:
            rel = self.agent.emotion.relationship(self.agent.speaker)
            strength = max(rel.annoyance, rel.amusement, rel.hurt, rel.pride, rel.confusion) if rel else 0.0
            energy = self.agent.profile.traits.get("energia", 50) / 100.0
            return max(0.4, min(1.0, 0.45 + 0.4 * strength + 0.3 * (energy - 0.5)))
        except Exception:  # noqa: BLE001
            return 0.7

    def enable_realtime(self) -> RealtimeVoice:
        """Troca a voz local (espaço + Whisper + say) pela OpenAI Realtime API (fala <-> fala)."""
        self.realtime = RealtimeVoice(
            self.agent, self.perception, self.s, self.state, self.jobs, self.out,
            command_handler=self.handle_command, on_quit=lambda: setattr(self, "running", False), proactive=self.proactive,
        )
        # a resposta à fala da placa (o job "heard") volta para a tela dela, como no `_deliver_reply`
        self.realtime.on_board_reply = lambda text, origin: self._tell_mesh(
            "on_reply", SimpleNamespace(text=text), SimpleNamespace(meta={"origin": origin}))
        self.state.hint = HINT_REALTIME if self.window else ""
        return self.realtime

    # ------------------------------------------------------------ threads
    def _stdin_reader(self) -> None:
        try:
            for line in sys.stdin:
                self.jobs.put(("line", line.strip()))
                if not self.running:
                    break
        except (OSError, ValueError):  # sem terminal (servidor em segundo plano)
            return
        if self.quit_on_eof:  # Ctrl+D no terminal encerra; como servidor (stdin fechado), segue rodando
            self.jobs.put(("line", "/sair"))

    def _worker(self) -> None:
        while self.running:
            try:
                kind, payload = self.jobs.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                # esta thread só despacha: o que é lento (modelo, transcrição, fala) vira tarefa do event loop, que decide a
                # ordem (prioridade + custo) e entrega o resultado pela thread principal na hora certa
                if kind == "line":
                    self._handle_line(payload)
                elif kind == "audio":  # do microfone do notebook, ou (áudio, taxa, transcritor, origem) do ouvido da placa
                    self._handle_audio(*payload) if isinstance(payload, tuple) else self._handle_audio(payload)
                elif kind == "heard":  # (texto, origem): uma fala já transcrita por outro microfone (a placa)
                    text, origin = payload
                    self._respond(text, source="voz", meta={"origin": origin}, **self._board_turn(origin))
                elif kind == "event":
                    self._handle_event(payload)
                elif kind == "presence":
                    with self.agent.lock:
                        self._handle_presence(payload)
            except Exception as exc:  # noqa: BLE001
                self.out.put(("msg", f"[red]erro: {escape(str(exc))}"))

    # ------------------------------------------------------------- fala
    def say(self, text: str, *, wait: bool = False, prepared=None) -> None:
        """Fala (TTS). Não bloqueia: a thread principal acompanha `speech.alive()` a cada quadro e volta a 'idle' no fim
        (com `wait=True`, espera — uso em testes/CLI). `prepared`: áudio já sintetizado no worker (Piper)."""
        self.stop_speaking()
        speech = self.tts.speak(text, prepared=prepared) if prepared is not None else self.tts.speak(text)
        with self._speech_lock:
            self.speech = speech
        if speech.proc is None:
            self.state.mode = "idle"
            return
        self.state.mode = "speaking"
        if wait:
            while speech.alive() and self.running:
                time.sleep(0.05)
            if self.state.mode == "speaking":
                self.state.mode = "idle"

    def _speech_tick(self) -> None:
        """Thread principal: a fala acabou? então o robô volta a ficar livre (e as entregas pendentes podem sair)."""
        with self._speech_lock:
            speech = self.speech
        if self.state.mode == "speaking" and (speech is None or not speech.alive()):
            self.state.mode = "idle"

    def _can_deliver(self) -> bool:
        """A main pode receber um resultado agora? Não enquanto fala, ouve ou a voz em tempo real está respondendo."""
        if self.state.mode in ("speaking", "listening"):
            return False
        if self.realtime is not None and (getattr(self.realtime, "_response_active", False) or getattr(self.realtime, "armed", False)):
            return False
        return True

    def drain(self, timeout: float = 10.0, *, include_background: bool = False) -> bool:
        """Faz o papel da thread principal até o event loop esvaziar: entrega o que ficar pronto (na hora certa) e espera as falas.
        Para testes e uso sem janela. Devolve False se estourar o tempo."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            self._speech_tick()
            self.loop.deliver_ready(self._can_deliver(), max_items=4)
            busy = self.loop.pending_interactive if not include_background else self.loop.pending
            if busy == 0 and not self.loop.has_ready and self.state.mode != "speaking":
                if self.state.mode == "thinking":
                    self.state.mode = "idle"
                return True
            time.sleep(0.01)
        return False

    def _on_loop_event(self, kind: str, data: dict) -> None:
        """Eventos do event loop → painel (SSE) e indicador de 'pensando' na janela."""
        if kind in ("tarefa_enfileirada", "tarefa_iniciada", "tarefa_terminada", "tarefa_entregue", "entrega_descartada", "tarefa_substituida", "disjuntor_aberto", "modelo_recuperado", "tarefa_retentada"):
            self._publish("loop", {"event": kind, **data}, keep=kind in ("disjuntor_aberto", "modelo_recuperado", "entrega_descartada"))
        if kind == "disjuntor_aberto":
            self.out.put(("msg", f"[yellow]⚡ modelo local sem responder ({data.get('error', '')[:80]}): respostas de reserva por {data.get('reset_s', 0):.0f}s[/]"))
        elif kind == "modelo_recuperado":
            self.out.put(("msg", "[dim]⚡ modelo local de volta[/]"))

    def stop_speaking(self) -> None:
        with self._speech_lock:
            if self.speech is not None:
                self.speech.stop()
                self.speech = None
        if self.state.mode == "speaking":
            self.state.mode = "idle"

    # ----------------------------------------------------------- handlers
    def _respond(self, text: str, *, caption: bool = True, source: str = "texto", prepare=None, linker=None, perception=None,
                 meta: dict | None = None) -> Task:
        """Uma fala da pessoa vira uma tarefa interativa no event loop; a resposta é entregue pela thread principal.

        Modo casa (fala vinda de um celular/tablet): `prepare()` roda no início do turno, com o cadeado (diz quem fala pela câmera
        do aparelho), e `linker`/`perception` são os do aparelho — apresentações ligam o rosto que ELE vê e perguntas visuais
        olham pela câmera dele."""
        if caption:
            self.state.caption = f"{'alguém' if self.agent.speaker_is_unknown else self.agent.speaker.name}: {text}"
        self.state.mode = "thinking"
        visual = VISUAL_QUESTION_RE.search(text) is not None
        # custo estimado: perguntas curtas e diretas saem rápido; com imagem ou longas, mais devagar (B curta passa na frente de A longa)
        est = (6.0 if visual else 2.5) + min(4.0, len(text.split()) / 12.0)
        return self.loop.submit(Task(
            kind="responder", label=text[:48], priority=Priority.INTERACTIVE, est_s=est,
            fn=lambda ctx: self._think(text, source, ctx, prepare=prepare, linker=linker, perception=perception),
            deliver=self._deliver_reply, on_error=self._fallback_reply,
            timeout_s=150.0, retries=0, deliver_ttl_s=120.0,  # retries=0: o turno grava memória; quem tenta de novo é a faixa do modelo
            meta={"text": text, "source": source, "speaker": "alguém" if self.agent.speaker_is_unknown else self.agent.speaker.name, **(meta or {})},
        ))

    def _think(self, text: str, source: str, ctx=None, *, prepare=None, linker=None, perception=None) -> Reply:
        """Roda num worker do event loop: identidade → cérebro (texto ou visão). Nada aqui toca na janela."""
        linker = linker or self.linker
        perception = perception or self.perception
        with self.agent.lock:
            if prepare is not None:
                prepare()
            intro = linker.handle_text(text)  # "sou o Leo" / "essa é a Larissa, minha noiva" -> rosto <-> nome
            if intro is not None and prepare is not None:
                prepare()  # quem fala pode ter acabado de dizer quem é
        if intro is not None:
            self.out.put(("msg", f"[dim]👤 {intro[1]}[/]"))
            self.state.present = [p.label for p in self.agent.presence]
        if ctx is not None:
            ctx.checkpoint()
        frame, _ = perception.snapshot()
        if frame is not None and VISUAL_QUESTION_RE.search(text):
            # pergunta sobre o que ele vê: a imagem atual vai junto para o modelo local (ele responde olhando, não "consultando")
            reply = self.agent.look(to_jpeg_b64(frame, self.s.vision_max_side), text, as_turn=True, source=source)
            self.vision.request()  # e a cena contínua se atualiza logo em seguida
        else:
            reply = self.agent.respond(text, source=source)
        if reply.felt:
            self.out.put(("msg", "[dim]💭 " + escape(", ".join(reply.felt[:3])) + "[/]"))
            for kind in reply.felt:
                self._publish("emotion", {"kind": kind, "note": text[:80], "speaker": reply.speaker})
        prepare = getattr(self.tts, "prepare", None)
        if prepare is not None:  # Piper: sintetiza aqui (worker), a thread principal só toca
            try:
                reply._prepared_speech = prepare(reply.text)  # type: ignore[attr-defined]
            except Exception:  # noqa: BLE001
                pass
        return reply

    def _fallback_reply(self, exc: BaseException, task: Task) -> Reply:
        """O modelo falhou/demorou demais: o robô não fica mudo — responde curto e honesto (e o erro vai ao terminal)."""
        from brain.router.classifier import RouteDecision

        self.out.put(("msg", f"[red]cérebro: {escape(str(exc)[:160])}[/]"))
        text = "Hmm, me perdi aqui — pode repetir?" if "timed_out" in task.state or isinstance(exc, TimeoutError) else "Eita, deu um nó na minha cabeça. Pode falar de novo?"
        decision = RouteDecision(route="local", probs={}, source="forcado", reasons=[f"fallback: {type(exc).__name__}"])
        return Reply(text=text, emotion="confuso", route="local", decision=decision, model="fallback", latency_s=task.ran_s, gestures=["cocar_cabeca"],
                     speaker=task.meta.get("speaker"))

    def _deliver_reply(self, reply: Reply, task: Task | None = None) -> None:
        """Thread principal, no momento certo: mostra, publica, move o corpo e fala."""
        text = str(task.meta.get("text", "")) if task is not None else ""
        speaker = reply.speaker or (task.meta.get("speaker") if task is not None else None) or self.agent.speaker.name
        if task is not None and task.meta.get("text") and task.finished and task.waited_s + task.ran_s > 1.0:
            self.state.caption = f"{speaker}: {text}"  # com respostas fora de ordem, a legenda mostra a pergunta que está sendo respondida
        self.state.expression = reply.expression
        self.out.put(("reply", reply))
        self._publish("reply", {"user": text, "speaker": speaker, "text": reply.text, "emotion": reply.emotion,
                                "expression": reply.expression, "route": reply.route, "latency_s": round(reply.latency_s, 2), "gestures": list(reply.gestures),
                                "task": task.id if task is not None else None, "device_id": task.meta.get("device_id") if task is not None else None})
        if self.body is not None:  # o corpo acompanha a resposta: postura da emoção + gestos ao longo da fala
            try:
                plan = self.body.perform(reply.text, reply.expression, intensity=self._body_intensity(), directions=reply.gestures, reactions=reply.felt)
                if plan.gestures:
                    self.out.put(("msg", "[dim]🤖 " + escape(", ".join(f"{GESTURES.get(n, {}).get('label', n)} @{a:.1f}s" for a, n, _ in plan.gestures)) + "[/]"))
            except Exception as exc:  # noqa: BLE001
                self.out.put(("msg", f"[dim]corpo: {escape(str(exc))}[/]"))
        self._tell_mesh("on_reply", reply, task)
        self.say(reply.text, prepared=getattr(reply, "_prepared_speech", None))

    def _board_turn(self, origin: str) -> dict:
        """Como pensar uma fala que veio da placa (`MeshBridge.board_turn`: quem fala pela voz, sem ligar rostos, e a nota
        de que a resposta vai para uma tela pequena). Sem a ponte, o turno de sempre."""
        mesh = getattr(self, "mesh", None)
        fn = getattr(mesh, "board_turn", None) if mesh is not None else None
        if fn is None:
            return {}
        try:
            return dict(fn(origin) or {})
        except Exception as exc:  # noqa: BLE001
            self.out.put(("msg", f"[dim]📡 malha: {escape(type(exc).__name__)}: {escape(str(exc)[:120])}[/]"))
            return {}

    def _tell_mesh(self, hook: str, *args) -> None:
        """A placa da malha acompanha a resposta (no modo casa quem fala é o aparelho: o `sim.state` nem passa por
        "falando"). Uma placa com problema não atrapalha a resposta."""
        mesh = getattr(self, "mesh", None)
        fn = getattr(mesh, hook, None) if mesh is not None else None
        if fn is None:
            return
        try:
            fn(*args)
        except Exception as exc:  # noqa: BLE001
            self.out.put(("msg", f"[dim]📡 malha: {escape(type(exc).__name__)}: {escape(str(exc)[:120])}[/]"))

    def _publish(self, kind: str, data: dict, *, keep: bool = True) -> None:
        if self.events is not None:
            try:
                self.events.publish(kind, data, keep=keep)
            except Exception:  # noqa: BLE001
                pass

    def handle_command(self, line: str) -> bool | None:
        """Comandos "/" do simulador e do chat. True = tratado, False = sair, None = não é comando."""
        if not line.startswith("/"):
            return None
        cmd, _, arg = line.partition(" ")
        arg = arg.strip()
        if cmd == "/olhar":
            self._look(arg or "O que você está vendo?")
        elif cmd == "/rosto":
            self._enroll(arg)
        elif cmd == "/rostos":
            self._list_faces()
        elif cmd == "/esquecer-rosto":
            self._forget_face(arg)
        elif cmd == "/quem":
            who = ", ".join(p.label for p in self.agent.presence) or "ninguém"
            info = self.agent.speaker_info
            spk = "voz desconhecida" if info["unknown"] else f"{info['name']} (via {info['via']}" + (f", {info['score']:.2f}" if info.get("score") is not None else "") + ")"
            self.out.put(("msg", f"na frente: {escape(who)} · falando: {escape(spk)}"))
        elif cmd == "/voz":
            self._enroll_voice(arg)
        elif cmd == "/vozes":
            self._list_voices()
        elif cmd == "/esquecer-voz":
            self._forget_voice(arg)
        elif cmd == "/falar":
            self.state.subtitle = arg
            self.say(arg)
        elif cmd == "/sentimento":
            sp = self.agent.speaker
            st = self.agent.affect.state(speaker=sp.name)
            desc = self.agent.affect.describe(st, sp.name, sp.gender) or "nada digno de nota agora"
            self.out.put(("help", f"sentimento: {st.label} (confiança {st.confidence:.0%}, valência {st.valence:+.2f}, ativação {st.arousal:.2f})\n{desc}\n"
                                  f"como o {self.s.robot_name} se sente:\n{self.agent.feelings_block()}"))
        elif cmd in ("/evoluir", "/evolucao", "/evolução", "/travar", "/destravar", "/desfazer"):
            self.out.put(("help", evolution_command(self.agent, cmd, arg)))
        elif cmd in ("/gesto", "/gestos", "/postura", "/corpo", "/tela"):
            self.out.put(("help", self._body_command(cmd, arg)))
        elif cmd == "/toque":
            self.out.put(("help", self.touch.command(arg)))
        elif cmd in ("/gas", "/gás"):
            self.out.put(("help", self.gas.command(arg)))
        elif cmd == "/malha":
            self.out.put(("help", self.mesh.command(arg) if self.mesh is not None else "malha: desligada (ROBO_MESH_ENABLED=true e pip install -e '.[malha]')"))
        elif cmd == "/placas":
            self.out.put(("help", self.boards.command(arg) if self.boards is not None else "placas: desligadas (ROBO_BOARDS_ENABLED=true liga)"))
        elif cmd == "/radar":
            radar = self.boards.radar if self.boards is not None else None
            self.out.put(("help", radar.describe() if radar is not None else "radar: desligado (ROBO_BOARDS_ENABLED e ROBO_RADAR_ENABLED ligam)"))
        elif cmd == "/fila":
            d = self.loop.snapshot()
            g = d["model_gate"]
            lines = [f"event loop: {len(d['queued'])} na fila · {len(d['active'])} rodando · {len(d['ready'])} prontas para entregar · "
                     f"{d['stats']['delivered']} entregues · {d['stats']['failed']} falhas · {d['stats']['timed_out']} timeouts · {d['stats']['dropped']} descartadas",
                     f"faixa do modelo: {g['active']}/{g['capacity']} ocupada, {g['waiting']} esperando {g['waiting_priorities']} · espera máx {g['max_wait_s']}s"]
            gated = getattr(self.agent.local, "snapshot", None)
            if gated:
                gs = gated()
                lines.append(f"modelo: {gs['calls']} chamadas · disjuntor {'ABERTO' if gs['breaker_open'] else 'fechado'} · {gs['errors']} erros")
            for t in d["active"]:
                lines.append(f"  ▶ [{t['id']}] {t['kind']} ({t['priority']}) há {t['ran_s']}s — {t['label']}")
            for t in d["queued"]:
                lines.append(f"  · [{t['id']}] {t['kind']} ({t['priority']}, ~{t['est_s']}s) esperando {t['waited_s']}s — {t['label']}")
            for t in d["history"][-5:]:
                lines.append(f"  ✓ [{t['id']}] {t['kind']} {t['state']} em {t['ran_s']}s" + (f" — {t['error'][:60]}" if t.get("error") else ""))
            self.out.put(("help", "\n".join(lines)))
        elif cmd == "/cena":
            sc = self.agent.scene
            d = self.vision.to_dict()
            head = (f"vendo ({sc.age():.0f}s atrás, {sc.latency_s:.1f}s para descrever): {sc.text}" + (f"\nmudou: {sc.change}" if sc.change else "")
                    + (f"\nanimais: {', '.join(sc.animals)}" if sc.animals else "") + (f"\nobjetos: {', '.join(sc.objects)}" if sc.objects else "")
                    + (f"\nexpressões: {', '.join(sc.expressions)}" if sc.expressions else "")) if sc else "ainda não descrevi a câmera"
            self.out.put(("help", f"{head}\nvisão contínua: {'ligada' if d['running'] else 'desligada'} · {d['stats']['descricoes']} descrições · "
                                  f"{d['stats']['puladas_ocupado']} adiadas (cérebro ocupado) · {d['stats']['erros']} erros"))
            if arg == "agora":
                self.vision.request()
        elif cmd == "/painel":
            self.out.put(("msg", f"app do Bip: {self.panel_url} · painel: {self.panel_url}/painel" if self.panel_url
                          else "painel web desligado (ROBO_WEB_ENABLED=true ou sem --sem-painel)"))
        elif cmd == "/ajuda":
            self.out.put(("help", SIM_HELP))
            handle_command(self.agent, "/ajuda")
        else:
            return handle_command(self.agent, line)
        return True

    def _body_command(self, cmd: str, arg: str) -> str:
        if self.body is None:
            return "corpo desligado (ROBO_BODY_ENABLED=true)"
        if cmd == "/gestos":
            return "gestos: " + ", ".join(f"{n} ({g.get('label', n)})" for n, g in GESTURES.items())
        if cmd == "/gesto":
            parts = arg.split()
            if not parts:
                return "uso: /gesto nome [intensidade 0.3-1]"
            scale = float(parts[1]) if len(parts) > 1 else 1.0
            ms = self.body.gesture(parts[0], max(0.3, min(1.0, scale)))
            return f"gesto {parts[0]}: {ms} ms" if ms else f"gesto desconhecido: {parts[0]} (veja /gestos)"
        if cmd == "/tela":
            return self._screen_command(arg)
        if cmd == "/postura":
            if arg not in EMOTION_POSES:
                return "posturas: " + ", ".join(EMOTION_POSES)
            self.body.express(arg, self._body_intensity())
            return f"postura {arg} (intensidade {self.body.intensity:.2f})"
        d = self.body.to_dict()
        pose = ", ".join(f"{k} {v:+.0f}°" for k, v in d["pose"].items())
        return (f"corpo: {d['driver']['driver']} ({'conectado' if d['driver'].get('connected') else 'desconectado'}) · emulador {d['mirror']['fw']} · "
                f"{d['commands']} comandos · emoção {d['emotion']} ({d['intensity']}) · gesto {d['gesture'] or '—'}\n{pose}")

    def _screen_command(self, arg: str) -> str:
        face = self.body.face if self.body is not None else None
        if face is None:
            return "rosto desligado (ROBO_FACE_PORT=auto procura o ESP32 com a tela na USB)"
        if arg in ("dormir", "acordar"):
            self.body.sleep(arg == "dormir")
            return f"rosto: {arg}"
        if arg:
            face.react(arg, 2500)
            return f"rosto: {arg} por 2,5 s (riso, love, surpreso, piscadinha, tonto, confuso, animado…)"
        st = face.status()
        if not st["connected"]:
            return f"rosto: procurando na USB ({st['last_error'] or 'nenhuma placa respondeu ainda'})"
        p = st.get("state") or {}
        return (f"rosto: {st['fw']} em {st['port']} · mostrando {p.get('expr', '?')} (emoção {p.get('base', '?')}) · modo {p.get('mode', '?')}"
                f" · {'dormindo' if p.get('sleep') == 2 else 'com sono' if p.get('sleep') == 1 else 'acordado'} · {st['sent']} mensagens\n"
                "/tela expressão  reação rápida na tela · /tela dormir · /tela acordar")

    _SLOW_COMMANDS = ("/dormir", "/evoluir", "/olhar", "/falar", "/cena", "/fila")  # cuidam do próprio cadeado (chamam o modelo / falam)

    def _handle_line(self, line: str) -> None:
        if not line:
            return
        if line.startswith("/") and not line.startswith(self._SLOW_COMMANDS):
            with self.agent.lock:  # comandos rápidos de memória/pessoas: com cadeado, como o painel
                handled = self.handle_command(line)
        else:
            handled = self.handle_command(line)
        if handled is False:
            self.running = False
            return
        if handled is True:
            return
        self._respond(line)

    def _handle_audio(self, audio: np.ndarray, sample_rate: int | None = None, stt=None, origin: str | None = None) -> None:
        """Uma fala inteira em áudio. `sample_rate`/`stt`: a fala veio de outro microfone (o ouvido da placa da malha), com
        o transcritor que ele escolheu. `origin="placa"`: a resposta também vai para a tela da placa (quem perguntou está
        olhando para ela), e um "não entendi" também. A placa pode estar em outro cômodo: o áudio dela não mede o ruído
        da sala do notebook, não fica guardado para um "/voz Nome" e é reconhecido só pela voz, sem juntar com quem a
        câmera vê (senão a voz de quem fala na placa viraria amostra de quem está na frente do notebook)."""
        self.state.mode = "thinking"
        self.state.caption = "(transcrevendo…)"
        sr = sample_rate or (self.recorder.sample_rate if self.recorder else 16000)
        stt = stt or self.stt
        noise = None if origin else getattr(self.recorder, "noise_floor", None)
        with self.agent.lock:  # quem fala (voz) e como fala (prosódia): rápido, com cadeado
            if noise:  # piso de ruído do microfone = quão barulhenta a casa está (ambiente)
                self.agent.environment.update_noise(noise)
            self.agent.environment.note_speech()
            if self.agent.voiceid is not None:  # quem fala, pela voz, antes de transcrever e lembrar
                if origin:
                    known, unknown = [], 0
                else:
                    self.linker.set_last_audio(audio, sr)
                    known = [p.entity for p in self.agent.presence if p.entity is not None and p.via == "câmera"]
                    unknown = sum(1 for p in self.agent.presence if p.entity is None)
                match = self.agent.voiceid.observe_turn(audio, sr, known, unknown)
                if match.decision != "curto":
                    tag = f" · amostra guardada para {match.enrolled_for}" if match.enrolled_for else ""
                    self.out.put(("msg", f"[dim]🎙 {escape(match.describe())}{tag}[/]"))
                    self._publish("speaker", {**match.to_dict(), "speaker": self.agent.speaker_info})
                if match.changed_speaker:
                    self.state.present = [p.label for p in self.agent.presence]
            if self.s.affect_enabled:  # tom de voz antes do texto: o cérebro responde já sabendo como a pessoa falou
                features = analyze_prosody(audio, sr)
                if features is not None:
                    sp = self.agent.speaker
                    st = self.agent.affect.update_prosody(features, speaker=sp.name)
                    if st.notable:
                        self.out.put(("msg", f"[dim]💓 {escape(self.agent.affect.describe(st, sp.name, sp.gender))}[/]"))
        def transcribe(ctx) -> str | None:
            t0 = time.perf_counter()
            text = stt.transcribe(audio, sr)  # Whisper: lento, numa faixa própria (não disputa o modelo)
            dt = time.perf_counter() - t0
            if not text:
                self.out.put(("msg", f"[dim]🎤 não entendi (áudio de {audio.size / sr:.1f}s, {dt:.1f}s)[/]"))
                return None
            who = "alguém" if self.agent.speaker_is_unknown else self.agent.speaker.name
            self.out.put(("msg", f"[bold cyan]{who} 🎤>[/] {escape(text)} [dim]({dt:.1f}s)[/]"))
            return text

        def deliver(text: str | None, task: Task) -> None:  # entrega imediata (gate=False): encadeia a resposta
            if text:
                if origin:
                    self._respond(text, source="voz", meta={"origin": origin}, **self._board_turn(origin))
                else:
                    self._respond(text, source="voz")
                return
            if self.state.mode == "thinking":
                self.state.caption = ""
                self.state.mode = "idle"
            if origin:
                self._tell_mesh("on_unheard", origin, task.error or "")

        self.loop.submit(Task(kind="ouvir", label="transcrever", priority=Priority.INTERACTIVE, est_s=1.5, fn=transcribe, deliver=deliver,
                              on_error=(lambda exc, task: "") if origin else (lambda exc, task: None), timeout_s=40.0, gate=False,
                              meta={"lane": "stt"}))

    def _handle_event(self, ev: PerceptionEvent) -> None:
        if ev.kind == "chegou":
            with self.agent.lock:
                self.agent.observe(f"{ev.who} apareceu na frente da câmera")
            self.out.put(("msg", f"[dim]👀 {ev.who} apareceu[/]"))
            if self.body is not None and ev.entity_id is not None and self.state.mode == "idle":
                self.body.gesture("acenar", 0.8)  # cumprimenta quem conhece com a mão, mesmo sem falar
            if ev.entity_id is None and self.describe_unknown and self.vision.running:
                self.vision.request()  # a visão contínua descreve a cena em background, sem travar a conversa
            elif ev.entity_id is None and self.describe_unknown:
                frame, _ = self.perception.snapshot()
                if frame is not None:
                    jpeg = to_jpeg_b64(frame, self.s.vision_max_side)
                    self.loop.submit(Task(kind="olhar", label="descrever desconhecido", priority=Priority.BACKGROUND, est_s=4.0,
                                          fn=lambda ctx: self.agent.look(jpeg, "Alguém que você não reconhece apareceu na sua frente. Quem parece ser e o que está fazendo?"),
                                          deliver=lambda reply, task: self.out.put(("look", reply)), on_error=lambda exc, task: None,
                                          timeout_s=60.0, deliver_ttl_s=60.0, gate=False, coalesce_key="olhar-desconhecido"))
            elif ev.entity_id is not None and self.proactive:
                who = ev.who
                self.loop.submit(Task(kind="cumprimentar", label=f"cumprimentar {who}", priority=Priority.REACTIVE, est_s=3.0,
                                      fn=lambda ctx: self.agent.greet(who), deliver=self._deliver_reply, on_error=lambda exc, task: None,
                                      timeout_s=60.0, deliver_ttl_s=25.0, coalesce_key=f"cumprimentar:{who}"))
        elif ev.kind == "saiu":
            with self.agent.lock:
                self.agent.observe(f"{ev.who} saiu de vista")
            self.out.put(("msg", f"[dim]👀 {ev.who} saiu[/]"))

    def _handle_presence(self, present: list[tuple[int | None, str | None]]) -> None:
        ents = [self.agent.store.get_entity(eid) if eid is not None else None for eid, _ in present]
        self.agent.set_presence(ents)
        self.state.present = [p.label for p in self.agent.presence]
        self._publish("presence", {"present": list(self.state.present)})

    def _look(self, question: str) -> None:
        frame, _ = self.perception.snapshot()
        for _ in range(10):  # a câmera pode ainda estar acordando
            if frame is not None:
                break
            time.sleep(0.1)
            frame, _ = self.perception.snapshot()
        if frame is None:
            self.out.put(("msg", "sem imagem da câmera ainda"))
            return
        self.state.mode = "thinking"
        self.state.caption = f"{self.s.owner_name}: {question}"
        jpeg = to_jpeg_b64(frame, self.s.vision_max_side)
        self.loop.submit(Task(kind="olhar", label=question[:40], priority=Priority.INTERACTIVE, est_s=5.0,
                              fn=lambda ctx: self.agent.look(jpeg, question), deliver=self._deliver_reply, on_error=self._fallback_reply,
                              timeout_s=120.0, deliver_ttl_s=120.0, meta={"text": question}))

    def _enroll(self, arg: str) -> None:
        parts = arg.split()
        if not parts:
            self.out.put(("msg", "uso: /rosto Nome [relação]  (ex.: /rosto Antônio pai)"))
            return
        if not self.perception.engine.recognizes:
            self.out.put(("msg", "reconhecimento desligado: falta o modelo SFace (rode scripts/setup_sim.sh)"))
            return
        emb = self.perception.largest_face_embedding()
        if emb is None:
            self.out.put(("msg", "não vejo nenhum rosto agora — olhe para a câmera e tente de novo"))
            return
        name, relation = parts[0], (" ".join(parts[1:]) or None)
        entity = self.agent.store.upsert_entity(name, relation=relation)
        self.agent.store.add_face(entity.id, emb)  # type: ignore[arg-type]
        n = self.agent.store.count_faces(entity.id)
        self.perception.reload_faces(self.agent.store)
        self.perception.forget_tracks()
        self.out.put(("msg", f"rosto cadastrado para {escape(entity.label)} ({n} amostra{'s' if n > 1 else ''}). "
                             f"Dica: repita em outro ângulo/iluminação."))

    def _enroll_voice(self, arg: str) -> None:
        if self.agent.voiceid is None:
            self.out.put(("msg", "reconhecimento de voz desligado (ROBO_VOICE_ID_BACKEND / modelo em data/models)"))
            return
        if not arg.strip():
            self.out.put(("msg", "uso: /voz Nome  (guarda a última fala ouvida como voz dessa pessoa)"))
            return
        if self.linker.last_audio is None:
            self.out.put(("msg", "ainda não ouvi ninguém: aperte espaço, fale uma frase e repita o comando"))
            return
        entity = self.agent.kb.resolve_person(arg.strip(), speaker=self.agent.owner)
        if entity is None:
            self.out.put(("msg", f"não entendi quem é '{escape(arg)}'"))
            return
        audio, sr, _ = self.linker.last_audio
        n = self.agent.voiceid.enroll(entity, audio, sr, source="painel")
        if n is None:
            self.out.put(("msg", "fala curta demais para virar amostra de voz (fale ~2 s)"))
            return
        self.agent.set_voice_speaker(entity, None, via="apresentação")
        self.state.present = [p.label for p in self.agent.presence]
        self.out.put(("msg", f"voz guardada para {escape(entity.label)} ({n} amostra{'s' if n > 1 else ''})"))

    def _list_voices(self) -> None:
        lines = []
        for e in self.agent.store.list_entities():
            n = self.agent.store.count_voices(e.id)  # type: ignore[arg-type]
            if n:
                src = ", ".join(f"{k} {v}" for k, v in self.agent.store.voice_sources(e.id).items())  # type: ignore[arg-type]
                lines.append(f"  {e.label}: {n} amostra{'s' if n > 1 else ''} ({src})")
        engine = self.agent.voiceid.engine.name if self.agent.voiceid is not None else "desligado"
        self.out.put(("help", f"vozes cadastradas (motor {engine}):\n" + ("\n".join(lines) if lines else "  nenhuma (apresente-se ou use /voz Nome)")))

    def _forget_voice(self, name: str) -> None:
        e = self.agent.store.find_entity(name) if name else None
        if e is None:
            self.out.put(("msg", f"não conheço '{escape(name)}'"))
            return
        n = self.agent.store.delete_voices(e.id)  # type: ignore[arg-type]
        self.out.put(("msg", f"{n} amostra(s) de voz apagadas para {escape(e.label)}"))

    def _list_faces(self) -> None:
        lines = []
        for e in self.agent.store.list_entities():
            n = self.agent.store.count_faces(e.id)  # type: ignore[arg-type]
            if n:
                lines.append(f"  {e.label}: {n} amostra{'s' if n > 1 else ''}")
        self.out.put(("help", "rostos cadastrados:\n" + ("\n".join(lines) if lines else "  nenhum (use /rosto Nome)")))

    def _forget_face(self, name: str) -> None:
        e = self.agent.store.find_entity(name) if name else None
        if e is None:
            self.out.put(("msg", f"não conheço '{escape(name)}'"))
            return
        n = self.agent.store.delete_faces(e.id)  # type: ignore[arg-type]
        self.perception.reload_faces(self.agent.store)
        self.perception.forget_tracks()
        self.out.put(("msg", f"{n} amostra(s) de rosto apagadas para {escape(e.label)}"))

    # ------------------------------------------------------------- teclas
    def handle_key(self, key: int) -> None:
        """Teclas da janela (thread principal)."""
        if key in (ord("q"), KEY_ESC):
            self.running = False
        elif key == KEY_SPACE:
            if self.realtime is not None:
                self.realtime.ptt_pressed()
            else:
                self.toggle_listening()
        elif key == ord("m") and self.realtime is not None:
            muted = self.realtime.toggle_mute()
            self.out.put(("msg", "[dim]🔇 microfone mudo[/]" if muted else "[dim]🎤 microfone ligado[/]"))
        elif key == ord("o"):
            self.jobs.put(("line", "/olhar"))
        elif key == ord("d"):
            self.state.debug = not self.state.debug
        elif key == ord("c"):
            self.state.show_camera = not self.state.show_camera
        elif key == ord("b"):
            self.state.show_body = not self.state.show_body
        elif key == ord("f") and self.window:
            self.window.toggle_fullscreen()

    def toggle_listening(self) -> None:
        if self.recorder is None:
            self.out.put(("msg", "[yellow]voz desligada: instale com pip install -e '.[voice]' (ou digite no terminal)"))
            return
        if self.state.mode == "listening":
            self.finish_listening()
            return
        if self.state.mode == "speaking":
            self.stop_speaking()  # interrompe o robô e passa a ouvir
        try:
            self.recorder.start()
        except RuntimeError as exc:
            self.out.put(("msg", f"[yellow]{escape(str(exc))}"))
            return
        self.state.mode = "listening"
        self.state.caption = ""

    def finish_listening(self) -> None:
        if self.recorder is None or self.state.mode != "listening":
            return
        audio = self.recorder.stop()
        spoke = self.recorder.spoke
        self.state.level = 0.0
        if audio.size == 0 or not spoke:
            self.state.mode = "idle"
            self.out.put(("msg", "[dim]🎤 não ouvi nada[/]"))
            return
        self.state.mode = "thinking"
        self.jobs.put(("audio", audio))

    # --------------------------------------------------------- sentidos: boca
    def _mouth_sense(self, frame: np.ndarray) -> None:
        """Enquanto alguém fala: a boca do maior rosto visível está se mexendo? (diferença entre quadros na metade de baixo do rosto)"""
        try:
            _, faces = self.perception.snapshot()
            if not faces:
                self._prev_mouth = None
                return
            x, y, w, h = (int(v) for v in faces[0].box)
            y0, y1 = y + int(h * 0.55), y + h
            x0, x1 = x + int(w * 0.2), x + int(w * 0.8)
            crop = frame[max(0, y0):max(0, y1), max(0, x0):max(0, x1)]
            if crop.size == 0:
                return
            gray = crop.mean(axis=2) if crop.ndim == 3 else crop.astype(np.float32)
            # miniatura fixa para comparar quadros com caixas ligeiramente diferentes
            ys = np.linspace(0, gray.shape[0] - 1, 24).astype(int)
            xs = np.linspace(0, gray.shape[1] - 1, 48).astype(int)
            small = gray[ys][:, xs].astype(np.float32)
            prev = getattr(self, "_prev_mouth", None)
            self._prev_mouth = small
            if prev is None or prev.shape != small.shape:
                return
            diff = float(np.mean(np.abs(small - prev)))
            ema = getattr(self, "_mouth_ema", diff)
            self._mouth_ema = 0.6 * ema + 0.4 * diff
            self.agent.senses.set_mouth_motion(self._mouth_ema)
        except Exception:  # noqa: BLE001
            pass

    # --------------------------------------------------------- sentimento/visão
    def _vision_affect(self, frame: np.ndarray) -> None:
        """Agitação e proximidade pela câmera (barato: diferença de quadros em miniatura)."""
        try:
            small = frame[::8, ::8]
            gray = small.mean(axis=2).astype(np.uint8) if small.ndim == 3 else small.astype(np.uint8)
            _, faces = self.perception.snapshot()
            boxes = [tuple(int(v) // 8 for v in f.box) for f in faces] if faces else []
            cues = cues_from_frames(self._prev_gray, gray, boxes, self._prev_closeness)
            self._prev_gray, self._prev_closeness = gray, cues.closeness
            if self.state.mode == "speaking":  # a boca do robô não conta como agitação da pessoa
                cues.motion = 0.0
                cues.cues = [c for c in cues.cues if "movimento" not in c and "mexendo" not in c]
            if boxes:
                self.agent.affect.update_vision(cues, speaker=self.agent.speaker.name)
        except Exception:  # noqa: BLE001 - visão do sentimento nunca derruba o loop
            pass

    # ------------------------------------------------------------- saída
    def _drain_output(self) -> None:
        while True:
            try:
                kind, payload = self.out.get_nowait()
            except queue.Empty:
                return
            if kind == "reply":
                r: Reply = payload
                self.state.emotion = r.emotion
                self.state.subtitle = r.text
                self.state.status = [f"rota: {r.route}{' (escalou)' if r.escalated else ''} · {r.latency_s:.1f}s · {len(r.recalled)} memórias"]
                console.print(f"[bold magenta]{self.s.robot_name}>[/] {EMOJI.get(r.emotion, '🙂')} {escape(r.text)}")
                console.print(f"[dim]   {self.state.status[0]}[/]")
                if r.consolidation:
                    console.print(f"[dim]   zzz {r.consolidation.summary()}[/]")
            elif kind == "look":
                r = payload
                self.state.emotion = r.emotion
                self.state.status = [f"(viu) {r.text[:60]}", f"visão · {r.latency_s:.1f}s"]
                console.print(f"[dim]👀 {self.s.robot_name} viu: {escape(r.text)}[/]")
            elif kind == "help":
                console.print(payload, markup=False)
            else:
                console.print(payload)
            console.print(f"[bold cyan]{self.s.owner_name}>[/] ", end="")

    # --------------------------------------------------------------- loop
    def run(self) -> None:
        self.loop.start()
        threading.Thread(target=self._stdin_reader, daemon=True).start()
        if self.realtime is not None:
            self.realtime.start()
        else:
            threading.Thread(target=self._worker, daemon=True).start()
        console.print(f"[bold cyan]{self.s.owner_name}>[/] ", end="")
        frame_i = 0
        try:
            while self.running:
                frame = self.camera.read()
                if frame is not None:
                    frame_i += 1
                    self.perception.update_frame(frame)
                    if frame_i % max(1, self.s.sim_detect_every_n_frames) == 0:
                        events = self.perception.step(frame)
                        if events:
                            for ev in events:
                                self.jobs.put(("event", ev))
                            self.jobs.put(("presence", self.perception.present()))
                    if self.s.affect_enabled and frame_i % max(1, self.s.affect_vision_every_n_frames) == 0:
                        self._vision_affect(frame)
                    if self.s.evolution_enabled and frame_i % 30 == 0:  # luz e agitação da sala (~1×/s)
                        self.agent.environment.update_frame(frame)
                    if frame_i % max(1, self.s.sim_detect_every_n_frames) == 0 and (self.state.mode == "listening" or (self.realtime is not None and self.realtime.armed)):
                        self._mouth_sense(frame)
                if self.recorder is not None and self.state.mode == "listening":
                    self.state.level = self.recorder.level
                    if self.recorder.should_stop:
                        self.finish_listening()
                self._speech_tick()
                self.touch.tick()
                self.gas.tick()
                if self.mesh is not None:
                    self.mesh.tick()
                # entregas do event loop (respostas, cumprimentos…): uma por quadro, só quando o robô pode receber
                self.loop.deliver_ready(self._can_deliver(), max_items=1)
                if self.realtime is None:  # na voz em tempo real, quem cuida do "pensando" é o cliente Realtime
                    if self.state.mode == "thinking" and self.loop.pending_interactive == 0 and not self.loop.has_ready:
                        self.state.mode = "idle"
                    elif self.state.mode == "idle" and self.loop.pending_interactive > 0:
                        self.state.mode = "thinking"
                now_pub = time.time()
                if self.events is not None and now_pub - self._last_loop_publish > 1.0 and (self.loop.pending or self.loop.has_ready):
                    self._last_loop_publish = now_pub
                    self._publish("loop", {"event": "estado", **self.loop.summary()}, keep=False)
                if self.realtime is not None and not self.realtime.running:
                    self.running = False
                self._drain_output()
                if self.body is not None:
                    snap_frame, faces = self.perception.snapshot()
                    face_at = None
                    if faces and snap_frame is not None:  # olha para o maior rosto (centro normalizado −1..1)
                        f0 = max(faces, key=lambda f: f.box[2] * f.box[3])
                        x, y, w, h = f0.box
                        face_at = (((x + w / 2) / snap_frame.shape[1]) * 2 - 1, ((y + h / 2) / snap_frame.shape[0]) * 2 - 1)
                    body_mode, body_level = self._voice_now()
                    self.state.body_pose = self.body.tick(mode=body_mode, level=body_level, face=face_at)
                if self.agent.scene is not None and frame_i % 15 == 0:
                    self.state.scene = self.agent.scene.text[:90]
                    self.state.body_info = {"gesture": self.body.current_gesture, "last_cmd": self.body.log[-1]["line"] if self.body.log else "",
                                            "driver": self.body.driver.name if self.body.driver else "sim"}
                if self.window and self.renderer:
                    snap_frame, faces = self.perception.snapshot()
                    img = self.renderer.render(self.state, snap_frame if snap_frame is not None else frame, faces)
                    key = self.window.show(img)
                    if key != 255:
                        self.handle_key(key)
                    if self.window.closed():
                        self.running = False
                else:
                    time.sleep(0.03)
        except KeyboardInterrupt:
            pass
        finally:
            self.running = False
            self.vision.stop()
            self.loop.stop(drain=False, timeout=2.0)
            self.agent.stop_background()
            if self.body is not None:
                self.body.close()
            if self.touch.link is not None:
                self.touch.link.close()
            if self.boards is not None:
                self.boards.close()
            if self.gas.link is not None:
                self.gas.link.close()
            if self.mesh is not None and self.mesh.link is not None:
                self.mesh.link.close()  # o OLED ouve "tchau" e volta a ser só da placa
                if self.mesh.ear is not None:
                    self.mesh.ear.close()
            if self.realtime is not None:
                self.realtime.stop()
            self.stop_speaking()
            if self.recorder is not None and self.recorder.active:
                self.recorder.stop()
            self._drain_output()
            self.camera.close()
            if self.window:
                self.window.close()
            if not self.restart_reason:
                console.print(f"\n{self.s.robot_name}: até mais! 😴")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="robo-sim", description="simula o robô no Mac: câmera + rosto + voz + cérebro local")
    ap.add_argument("--demo", action="store_true", help="tela cheia, sem painel de depuração, cumprimenta quem conhece")
    ap.add_argument("--fake", action="store_true", help="cérebro falso (sem Ollama); câmera, rostos e voz continuam reais")
    ap.add_argument("--camera", type=int, default=None, help="índice da câmera (padrão: ROBO_CAMERA_INDEX)")
    ap.add_argument("--cameras", action="store_true", help="lista as câmeras que o OpenCV enxerga e sai")
    ap.add_argument("--imagem", default=None, help="usa uma imagem fixa no lugar da câmera (teste)")
    ap.add_argument("--sem-camera", action="store_true", help="câmera falsa (quadro sintético)")
    ap.add_argument("--sem-janela", action="store_true", help="não abre a janela do rosto")
    ap.add_argument("--sem-voz", action="store_true", help="desliga microfone e fala")
    ap.add_argument("--voz", choices=["auto", "realtime", "local", "off"], default=None,
                    help="realtime = OpenAI Realtime API (fala natural, interrompível); local = espaço + Whisper + say")
    ap.add_argument("--proativo", action="store_true", help="fala quando alguém conhecido aparece")
    ap.add_argument("--tela-cheia", action="store_true")
    ap.add_argument("--sem-painel", action="store_true", help="não sobe o painel web (personalidade, cérebro, família, sentimento)")
    ap.add_argument("--sem-corpo", action="store_true", help="não liga o corpo (só o rosto na janela)")
    ap.add_argument("--corpo", choices=["sim", "serial", "tcp", "off"], default=None, help="transporte do corpo: emulador na janela (padrão), ESP por USB ou por Wi‑Fi")
    ap.add_argument("--corpo-porta", default=None, help="porta serial do ESP (ex.: /dev/tty.usbserial-0001) ou host:porta para TCP")
    ap.add_argument("--painel-porta", type=int, default=None, help="porta do painel web (padrão: ROBO_WEB_PORT=8765)")
    ap.add_argument("--abrir-painel", action="store_true", help="abre o painel no navegador ao iniciar")
    ap.add_argument("--session", default=None)
    ap.add_argument("--db", default=None)
    args = ap.parse_args(argv)

    if args.cameras:
        for line in list_cameras():
            console.print(line)
        return

    overrides: dict = {}
    if args.db:
        overrides["db_path"] = args.db
    if args.camera is not None:
        overrides["camera_index"] = args.camera
    if args.corpo:
        overrides["body_driver"] = args.corpo
    if args.corpo_porta:
        if ":" in args.corpo_porta and not args.corpo_porta.startswith("/"):
            host, _, port = args.corpo_porta.partition(":")
            overrides["body_tcp_host"] = host
            overrides["body_tcp_port"] = int(port or 8266)
            overrides.setdefault("body_driver", "tcp")
        else:
            overrides["body_serial_port"] = args.corpo_porta
            overrides.setdefault("body_driver", "serial")
    s = load_settings(**overrides)
    agent = build_fake_agent(s, args.session) if args.fake else build_agent(s, session_id=args.session)

    engine, engine_msg = build_engine(s.face_det_model, s.face_rec_model, s.face_score_threshold)
    perception = Perception(
        engine, match_threshold=s.face_match_threshold, debounce_frames=s.face_debounce_frames,
        absence_frames=s.face_absence_frames, cooldown_s=s.presence_cooldown_s,
    )
    n_faces = perception.reload_faces(agent.store)
    camera, camera_msg = open_camera(s.camera_index, s.camera_width, s.camera_height, fake=args.sem_camera, image=args.imagem)

    window = None
    fullscreen = args.demo or args.tela_cheia or s.window_fullscreen
    if not args.sem_janela:
        try:
            window = FaceWindow("robo", fullscreen=fullscreen)
        except RuntimeError as exc:
            console.print(f"[yellow]{exc} — seguindo sem janela")

    recorder, stt, tts = None, None, None
    voice_msgs: list[str] = []
    voice_mode = args.voz or s.voice_mode
    if args.sem_voz or not s.voice_enabled:
        voice_mode = "off"
    if voice_mode == "auto":
        voice_mode = "realtime" if s.openai_api_key else "local"
    if voice_mode == "realtime":
        ok, mic_msg = microphone_available()
        voice_msgs.append(mic_msg)
        try:
            import websockets  # noqa: F401
        except ImportError:
            ok = False
            voice_msgs.append("falta o pacote websockets (pip install -e '.[voice]')")
        if not s.openai_api_key:
            ok = False
            voice_msgs.append("sem OPENAI_API_KEY no .env")
        if not ok:
            voice_msgs.append("voz realtime indisponível — caindo para a voz local")
            voice_mode = "local"
        else:
            voice_msgs.append(f"voz: OpenAI Realtime ({s.realtime_model}, voz {s.realtime_voice}, VAD {s.realtime_vad}) — "
                              + ("aperte espaço e fale (m = mudo)" if s.ptt else "viva-voz: fale normalmente (m = mudo)"))
    if voice_mode == "local":
        ok, mic_msg = microphone_available()
        voice_msgs.append(mic_msg)
        if ok:
            recorder = Recorder(silence_s=s.mic_silence_s, max_s=s.mic_max_s, device=s.mic_device)
        stt, stt_msg = build_stt(s.stt_backend, s.stt_model, s.stt_language)
        voice_msgs.append(stt_msg)
        tts, tts_msg = build_tts(s.tts_backend, s.tts_voice, s.tts_rate, s.piper_model)
        voice_msgs.append(tts_msg)
        if not ok or isinstance(stt, NullSTT):
            recorder = None  # sem mic ou sem STT, o espaço não faz sentido

    # quem fala, pela voz (local): só faz sentido com microfone
    if voice_mode != "off":
        voice_engine, voice_id_msg = build_speaker_engine(s)
        if voice_engine is not None:
            agent.voiceid = VoiceIdentifier(agent, voice_engine, s)
            voice_id_msg += f" · {agent.store.count_voices()} amostra(s) de voz"
        voice_msgs.append(voice_id_msg)

    brain = "fake" if args.fake else f"{s.local_model} + {s.embed_model}"
    console.print(f"[bold]{s.robot_name} acordou no simulador[/] · cérebro: {brain}")
    console.print(f"  {camera_msg} · {engine_msg} · {n_faces} rosto(s) cadastrado(s)")
    for m in voice_msgs:
        console.print(f"  {m}")
    if agent.router.warning:
        console.print(f"[yellow]{agent.router.warning}")
    console.print(SIM_HELP, markup=False)

    sim = Simulator(
        agent, perception, camera, s, window=window, recorder=recorder, stt=stt, tts=tts,
        proactive=args.proativo or args.demo or s.sim_proactive,
        # na demo, não gasta o modelo descrevendo desconhecidos sozinho (atrasaria a resposta de voz); `o` olha sob demanda
        describe_unknown=s.vision_describe_unknown and not args.demo,
        debug=not args.demo,
    )
    if voice_mode == "realtime":
        sim.enable_realtime()
    elif recorder is not None and stt is not None and hasattr(stt, "load"):
        console.print("  carregando o modelo de voz…", end="")
        try:
            stt.load()  # type: ignore[union-attr]
            console.print(" ok")
        except Exception as exc:  # noqa: BLE001
            console.print(f" [yellow]falhou: {escape(str(exc))}")
    if isinstance(tts, MacSayTTS):  # voz local segue a voz escolhida no perfil (plano B)
        if agent.profile.voice != "marin" and MacSayTTS.has_voice(agent.profile.local_voice):
            tts.voice, tts.name = agent.profile.local_voice, f"say:{agent.profile.local_voice}"
        tts.rate = agent.profile.local_rate
    if s.web_enabled and not args.sem_painel:
        try:
            from brain.web.server import start_panel

            port = args.painel_porta or s.web_port
            url, bus = start_panel(agent, sim=sim, host=s.web_host, port=port, open_browser=args.abrir_painel or s.web_open_browser)
            sim.panel_url, sim.events = url, bus
            console.print(f"  [bold]app do Bip:[/] {url}  ·  [bold]painel:[/] {url}/painel  (para abrir em outros aparelhos da casa: ./scripts/bip)")
        except Exception as exc:  # noqa: BLE001
            console.print(f"  [yellow]painel web não subiu: {escape(str(exc))} (pip install -e . para instalar fastapi/uvicorn)")
    console.print(f"  perfil: {escape(agent.profile.summary())}")
    if s.body_enabled and not args.sem_corpo:
        driver, body_msg = build_body_driver(s)
        face, face_msg = build_face(s, exclude=mesh_ports(s))
        sim.enable_body(driver, face)
        console.print(f"  {escape(body_msg)} · 16 servos · tecla b alterna corpo/rosto · /gesto · /postura · /corpo")
        console.print(f"  {escape(face_msg)} · /tela")
    touch_link, touch_msg = build_touch(s, sim.body.face if sim.body is not None else None, exclude=mesh_ports(s))
    sim.enable_touch(touch_link)
    console.print(f"  {escape(touch_msg)} · /toque")
    gas_link, gas_msg = build_gas(s)
    sim.enable_gas(gas_link)
    console.print(f"  {escape(gas_msg)} · /gas")
    try:  # a placa LoRa (Heltec com Meshtastic): o rádio do Bip que funciona sem internet
        mesh_link, mesh_msg = build_mesh(s, reserve=reserve_for(sim))
    except Exception as exc:  # noqa: BLE001 - opcional: o robô sobe sem ela
        mesh_link, mesh_msg = None, f"malha LoRa: desligada ({type(exc).__name__})"
    sim.enable_mesh(mesh_link)
    console.print(f"  {escape(mesh_msg)} · /malha")
    try:
        from brain.boards import build_boards

        boards, boards_msg = build_boards(s, sim)
    except Exception as exc:  # noqa: BLE001 - as placas são opcionais: o robô sobe sem elas
        boards, boards_msg = None, f"placas: desligadas ({type(exc).__name__})"
    sim.enable_boards(boards)
    console.print(f"  {escape(boards_msg)} · /placas")
    if s.vision_stream_enabled and not args.sem_camera and not args.fake:
        sim.vision.start()
        console.print(f"  visão contínua: ligada (descreve a câmera com {s.local_model} quando a cena muda; mín. {s.vision_min_interval_s:.0f}s) · /cena")
    elif s.vision_stream_enabled:
        console.print("  visão contínua: desligada (sem câmera real ou cérebro falso)")
    agent.start_background()  # auto-evolução + confirma (ou relata o rollback de) uma mudança de código recém-aplicada
    if s.evolution_enabled:
        m = agent.evolver.model
        console.print(f"  auto-evolução: ligada (ciclo a cada {s.evolution_every_s / 60:.0f} min e após o sono; {len(m.principles)} princípios, "
                      f"{len(m.rules)} regras de ambiente, {m.cycles} ciclos até aqui) · /evoluir · /evolucao")
    if agent.selfcode is not None:
        sc = agent.selfcode
        import os

        sup = "com supervisor (rollback automático)" if os.environ.get("ROBO_SUPERVISED") == "1" else "sem supervisor — use ./scripts/robo-sim para rollback automático"
        console.print(f"  código auto-evolutivo: {sc.model.name} ({'pronto' if sc.model.available else 'sem OPENAI_API_KEY'}) · {sup} · "
                      "/codigo · /propostas · painel → Código")
    elif agent.selfcode_error:
        console.print(f"  [yellow]código auto-evolutivo indisponível: {escape(agent.selfcode_error)}[/]")
    sim.run()
    if sim.restart_reason:
        from brain.selfcode.service import exit_for_restart

        console.print(f"[bold]{s.robot_name}: já volto com o código novo… 🔧[/]")
        exit_for_restart("brain.sim.run", [a for a in sys.argv[1:] if a != "--abrir-painel"])


if __name__ == "__main__":
    main(sys.argv[1:])
