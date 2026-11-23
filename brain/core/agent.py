"""O loop de um turno do robô.

    ouvir -> lembrar (recall) -> rotear -> responder (local | local_think | nuvem)
          -> sentir (emoção) -> registrar (episódio + log) -> de vez em quando, dormir (consolidar)
"""

from __future__ import annotations

import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

import numpy as np

from brain.affect import AffectEngine, cues_from_description
from brain.config import Settings, load_settings
from brain.guard.privacy import CloudContext, minimize_for_cloud, restore_names
from brain.guard.safety import NoopSafety, Qwen3GuardSafety, SafetyGuard
from brain.llm.client import (ChatClient, OpenAICompatChat, build_cloud_client, build_local_big_client, build_local_client, build_remote_client,
                              image_message)
from brain.llm.remote import RemoteFirstChat
from brain.llm.embedder import Embedder, build_embedder
from brain.memory.consolidation import ConsolidationReport, Consolidator
from brain.memory.knowledge import KnowledgeBase
from brain.memory.models import Entity, RetrievedFact
from brain.memory.retrieval import Recall, RecallResult
from brain.memory.store import MemoryStore
from brain.parental import ParentalService
from brain.parental.service import ChildContext
from brain.profile import Profile
from brain.router.classifier import RouteDecision, Router
from brain.router.models import ModelRouter

from brain.body.choreographer import split_stage_directions

from .emotion import EmotionEngine
from .environment import EnvironmentModel, EnvironmentState
from .scheduler import BrainLoop, Priority, Task
from .evolution import Evolver
from .persona import HELP_MARKER, SELF_FACTS, VISION_HINT, parse_emotion, system_prompt
from .senses import Senses
from .visual_expression import visual_expression


@dataclass
class Presence:
    """Alguém na frente do robô agora (entity=None = pessoa desconhecida)."""

    entity: Entity | None
    since: datetime
    via: str = "câmera"  # câmera | voz (reconhecido pela voz, pode estar fora do quadro)

    @property
    def label(self) -> str:
        if self.entity is None:
            return "alguém que você não conhece"
        return self.entity.label


@dataclass
class VoiceSpeaker:
    """Quem a voz diz que está falando (reconhecimento local de locutor). entity=None = o robô não sabe quem fala."""

    entity: Entity | None
    score: float | None
    # "voz" | "câmera" (associação) | "aparelho:câmera" | "aparelho:voz" | "aparelho" (dono do aparelho) e, sem saber quem é:
    # "voz (incerto)" (parece `guess`) | "voz (não conferida)" (fala curta ou sem áudio) | "voz (fora da câmera)" (não é quem a câmera mostra)
    via: str
    ts: float
    unknown: bool = False
    guess: Entity | None = None  # com quem a voz parece, sem certeza

    def fresh(self, ttl_s: float, now: float | None = None) -> bool:
        return ((now or time.time()) - self.ts) <= ttl_s


@dataclass
class Reply:
    text: str
    emotion: str
    route: str
    decision: RouteDecision
    model: str
    latency_s: float
    expression: str = "neutro"  # atuação visível; a emoção original continua no registro
    recalled: list[RetrievedFact] = field(default_factory=list)
    escalated: bool = False
    blocked: bool = False
    turn_id: int | None = None
    cloud_context: CloudContext | None = None
    consolidation: ConsolidationReport | None = None
    gestures: list[str] = field(default_factory=list)  # indicações de cena do modelo ("*acena*") já separadas do texto
    felt: list[str] = field(default_factory=list)  # o que esta fala fez o robô sentir (insulto, elogio…) — para o corpo reagir
    speaker: str | None = None  # quem falou (capturado no turno: com tarefas em paralelo, `agent.speaker` pode já ser outro)
    tools_used: list[dict] = field(default_factory=list)  # ferramentas que o cérebro usou neste turno (internet, lembrete…)


class Agent:
    def __init__(
        self,
        settings: Settings,
        store: MemoryStore,
        embedder: Embedder,
        local_llm: ChatClient,
        cloud_llm: ChatClient | None,
        router: Router,
        safety: SafetyGuard | None = None,
        session_id: str | None = None,
        remote_llm: RemoteFirstChat | None = None,
        big_llm: ChatClient | None = None,
    ) -> None:
        self.s = settings
        self.store = store
        self.embedder = embedder
        self.local = local_llm
        self.cloud = cloud_llm
        self.remote = remote_llm  # o Qwen grande no Modal (com o local de reserva): só a conversa passa por ele
        self.big = big_llm  # o segundo modelo local, maior (ROBO_LOCAL_BIG_MODEL): só o roteador de modelos o chama
        self.router = router
        # roteador de modelos: qualquer decisão escolhe o nível (local, local maior, remoto, nuvem) e sobe quando precisa
        self.models = ModelRouter(self)
        self.safety = safety or NoopSafety()
        self.session_id = session_id or uuid.uuid4().hex[:12]
        self.kb = KnowledgeBase(store, embedder, settings)
        self.owner = self.kb.ensure_owner()  # nó do dono no grafo (migra bancos antigos)
        self.recall = Recall(store, embedder, settings, kb=self.kb)
        self.consolidator = Consolidator(store, embedder, self.models.client("sono"), settings, kb=self.kb)
        self.turns = 0
        self.last_reply: Reply | None = None
        self.presence: list[Presence] = []
        self.observations: deque[tuple[datetime, str]] = deque(maxlen=5)
        self.voice_speaker: VoiceSpeaker | None = None  # quem a voz diz que fala (sim/voiceid.py)
        self.channel_note: str | None = None  # por onde a pessoa fala quando é por um aparelho (brain/home): entra no bloco Agora
        self.turn_device = None  # o aparelho por onde a pessoa está falando agora (brain/home) — ferramentas mostram/avisam nele
        self.voiceid = None  # VoiceIdentifier, ligado pelo simulador quando há microfone
        # um só "dono" do agente por vez: simulador/voz/painel web entram por aqui
        self.lock = threading.RLock()
        # perfil (painel Personalidade): persona, estilo, voz e viés do roteador
        self.profile = Profile.load(store)
        self.on_profile_change: list[Callable[[Profile, Profile], None]] = []
        # sentimento (voz + texto + imagem) e modo parental
        self.affect = AffectEngine()
        self.parental = ParentalService(store, self.kb, self.models.client("parental"), settings)
        # as emoções do próprio robô (por pessoa) e a fusão dos sentidos (visão x audição)
        self.emotion = EmotionEngine(store, settings)
        self.senses = Senses(self)
        # ambiente (luz, ruído, hora, quem está na sala) e auto-evolução (muda o próprio jeito, em background)
        self.counters: dict[str, int] = {"interrupcoes": 0, "turnos_voz": 0}
        self.environment = EnvironmentModel(self)
        self.evolver = Evolver(self, settings)
        self.body = None  # brain.body.Body, ligado pelo simulador (o cérebro só emite texto + emoção + gestos)
        self.inflight = 0  # chamadas ao modelo em andamento (a visão contínua e a evolução esperam quando > 0)
        self.loop: BrainLoop | None = None  # event loop do cérebro (fila com prioridade + faixa do modelo), ligado por attach_loop
        self._sleep_thread: threading.Thread | None = None
        self._sleep_task: Task | None = None
        self.last_sleep: ConsolidationReport | None = None
        self.on_sleep: list[Callable[[ConsolidationReport], None]] = []
        self.scene = None  # brain.sim.vision_stream.Scene: o que a câmera mostra agora (visão contínua, local)
        self.scene_reason = ""
        # software auto-evolutivo: intenções de mudança no próprio código → proposta (modelo de código) → dono aprova no painel
        self.selfcode = None
        self.selfcode_error: str | None = None
        self._selfcode_booted = False
        if settings.selfcode_enabled:
            try:
                from brain.selfcode.service import SelfCodeService

                self.selfcode = SelfCodeService(settings)
            except Exception as exc:  # noqa: BLE001 - o pipeline de código nunca impede o Bip de subir
                self.selfcode_error = f"{type(exc).__name__}: {exc}"
        # ferramentas: o Bip age no mundo (internet, lembretes, listas, telas da casa, computador) — na voz e no texto
        self.tools = None
        self.tools_error: str | None = None
        try:
            from brain.tools import build_tools

            self.tools = build_tools(self)
        except Exception as exc:  # noqa: BLE001 - ferramentas nunca impedem o Bip de subir
            self.tools_error = f"{type(exc).__name__}: {exc}"
        self.last_tools: list[dict] = []
        if settings.parental_enabled:
            self.parental.sync_from_graph()
        self._seed_self_facts()

    def attach_loop(self, loop: BrainLoop) -> BrainLoop:
        """Liga o event loop: toda chamada ao modelo local passa a entrar na faixa com prioridade (interativa por padrão;
        visão/sono/evolução marcam-se como fundo), com timeout por prioridade e disjuntor."""
        from .scheduler import GatedChat

        self.loop = loop
        if not isinstance(self.local, GatedChat):  # idempotente: ligar duas vezes não embrulha duas vezes
            self.local = loop.gated(self.local)
        gate = getattr(loop, "model_gate", None)
        if gate is not None:  # um pedido por vez no Ollama do Mac; vários quando o cérebro local é um vLLM do dono (ROBO_LOCAL_CONCURRENCY)
            gate.capacity = max(1, int(getattr(self.s, "local_concurrency", 1) or 1))
        if getattr(self.s, "local_backend", "") == "vllm" and isinstance(self.local, GatedChat):
            self.local.RETRIES = dict.fromkeys(GatedChat.RETRIES, 0)
            self.local.TIMEOUTS = {p: min(t, float(self.s.local_timeout_s)) for p, t in GatedChat.TIMEOUTS.items()}
        if self.big is not None and not isinstance(self.big, GatedChat):  # o local maior disputa a MESMA faixa do pequeno
            self.big = loop.gated(self.big)
            self.big.RETRIES = dict.fromkeys(GatedChat.RETRIES, 0)  # sem repetir: ele segura a faixa por até um minuto
        # o sono e o modo parental chamam pelo roteador de modelos (`self.models.client(...)`), que lê `self.local` na hora
        if self.remote is not None:  # o remoto dormindo cai no local pela faixa, como qualquer fala
            self.remote.fallback = self.local
        if isinstance(self.safety, Qwen3GuardSafety) and not isinstance(self.safety.llm, GatedChat):
            self.safety.llm = loop.gated(self.safety.llm)
        # tarefas que falham com erro do código (não transitório) vão para o vigia do pipeline de código
        prev = loop.on_event
        if not getattr(prev, "_reports_errors", False):
            def on_event(kind: str, data: dict) -> None:
                if prev is not None:
                    prev(kind, data)
                if kind == "tarefa_terminada" and data.get("traceback"):
                    self.report_error(f"tarefa {data.get('kind')}", trace=data["traceback"])

            on_event._reports_errors = True  # type: ignore[attr-defined]
            loop.on_event = on_event
        return loop

    def start_background(self) -> None:
        """Liga o que roda sozinho (a thread da auto-evolução) e confirma uma mudança de código recém-aplicada.
        Chamado por quem sobe o robô de verdade (CLI, simulador, painel), depois de registrar como falar/reiniciar."""
        if self.s.evolution_enabled:
            self.evolver.start()
        if self.tools is not None and self.s.tools_enabled:
            self.tools.reminders.start()  # lembretes e timers tocam na hora
            if getattr(self.tools, "watch", None) is not None:
                self.tools.watch.start()  # vigias: o movimento das câmeras da casa acorda o Bip
        if self.remote is not None and self.s.remote_wake_on_start and self.profile.allows_cloud:
            self.remote.wake()  # a GPU leva 1-3 min para subir: começa já, enquanto as primeiras falas vão para o local
        if self.selfcode is not None and not self._selfcode_booted:
            self._selfcode_booted = True
            try:
                self.selfcode.on_boot()
            except Exception as exc:  # noqa: BLE001
                self.selfcode_error = f"boot: {exc}"

    def stop_background(self) -> None:
        self.evolver.stop()
        if self.remote is not None:
            self.remote.stop()
        if self.tools is not None:
            self.tools.reminders.stop()
            if getattr(self.tools, "watch", None) is not None:
                self.tools.watch.stop()
        if self.selfcode is not None:
            self.selfcode.stop(timeout=2.0)

    # ----------------------------------------------------------- código
    def report_error(self, where: str, *, exc: BaseException | None = None, trace: str | None = None, context: dict | None = None) -> None:
        """Um erro aconteceu em algum lugar do Bip: o vigia do pipeline de código decide se vira intenção de correção."""
        if self.selfcode is None:
            return
        try:
            self.selfcode.observe_failure(where, exc=exc, trace=trace, context=context)
        except Exception:  # noqa: BLE001 - o vigia nunca derruba quem reportou
            pass

    def raise_code_intent(self, kind: str, title: str, description: str = "", *, source: str = "cérebro", evidence: dict | None = None) -> dict | None:
        """O cérebro joga uma intenção ("preciso corrigir X", "preciso de uma feature Y") no pipeline de código."""
        if self.selfcode is None:
            return None
        return self.selfcode.raise_intent(kind, title, description, source=source, evidence=evidence)

    def code_request_reply(self, user_text: str, *, source: str = "texto") -> "Reply | None":
        """O dono pediu, com todas as letras, uma mudança no código do Bip ("corrige no seu código…", "/codigo …"):
        abre a intenção e responde na hora (sem passar pelo modelo de conversa). Outras pessoas recebem um não gentil."""
        if self.selfcode is None:
            return None
        from brain.selfcode.service import SelfCodeError, detect_request

        req = detect_request(user_text)
        if req is None:
            return None
        t0 = time.perf_counter()
        with self.lock:
            speaker = self.speaker
            is_owner = speaker.id == self.owner.id and not self.speaker_is_unknown
            speaker_id = None if self.speaker_is_unknown else speaker.id
        gestures = ["concordar"]
        emotion = "animado"
        if not is_owner:
            text, emotion, gestures = f"Mudanças no meu código só com o {self.s.owner_name}. Pede pra ele?", "envergonhado", ["dar_de_ombros"]
        else:
            try:
                intent = self.selfcode.raise_intent(req["kind"], req["title"], req["description"], source="voz" if source == "voz" else "dono")
            except SelfCodeError as exc:
                intent, text, emotion = None, f"Não consegui abrir essa mudança: {exc}", "confuso"
            if intent is not None:
                what = {"corrigir": "corrigir", "feature": "criar", "melhoria": "melhorar"}[intent["kind"]]
                if intent.get("duplicate"):
                    text = f"Já estou cuidando disso — é a intenção #{intent['id']}. A proposta aparece no painel, na página Código."
                elif intent.get("error") and "OPENAI_API_KEY" in intent["error"]:
                    text, emotion = "Anotei! Mas pra analisar meu código eu preciso da chave da OpenAI configurada.", "pensativo"
                else:
                    text = (f"Combinado! Vou analisar meu código pra {what}: {intent['title'][0].lower() + intent['title'][1:]}. "
                            "Quando a proposta ficar pronta eu te aviso, e ela aparece no painel pra você aprovar.")
        decision = RouteDecision(route="local", probs={}, source="forcado", reasons=["pedido de mudança no código"])
        with self.lock:
            self.store.add_episode(self.session_id, "user", user_text, speaker_id=speaker_id)
            self.store.add_episode(self.session_id, "robot", text)
        reply = Reply(text=text, emotion=emotion, route="local", decision=decision, model="selfcode", latency_s=time.perf_counter() - t0,
                      expression=visual_expression(emotion, self.profile), gestures=gestures, speaker=speaker.name)
        self.last_reply = reply
        return reply

    # ----------------------------------------------------------------- setup
    def set_profile(self, changes: Profile | dict, *, source: str = "dono") -> Profile:
        """Aplica e persiste um novo perfil; avisa quem precisa reagir (voz em tempo real, TTS local).
        `source="dono"` (painel/CLI) move a âncora da auto-evolução; `"evolucao"` são os ajustes do próprio robô."""
        old = self.profile
        new = changes if isinstance(changes, Profile) else old.merge(changes)
        new.save(self.store)
        self.profile = new
        evolver = getattr(self, "evolver", None)
        if evolver is not None:
            evolver.note_profile_change(new, source)
        for cb in list(self.on_profile_change):
            try:
                cb(old, new)
            except Exception:  # noqa: BLE001 - um ouvinte com problema não derruba o perfil
                pass
        return new
    def _seed_self_facts(self) -> None:
        if self.store.get_meta("self_seeded"):
            return
        from brain.memory.models import Fact

        for t in SELF_FACTS:
            text = t.format(robot=self.s.robot_name, owner=self.s.owner_name)
            vec = self.embedder.embed([text], kind="document")[0]
            self.store.add_fact(Fact(id=None, layer="self", text=text, kind="fato", importance=2), vec)
        self.store.set_meta("self_seeded", "1")

    def embed_query(self, text: str):
        """O vetor de uma fala para gravar/buscar, ou None: vetores desligados (memória de outro embedder) ou embedder fora do ar."""
        if not getattr(self.recall, "vector_ok", True):
            return None
        try:
            return self.embedder.embed([text], kind="query")[0]
        except Exception:  # noqa: BLE001 - a fala é gravada sem vetor (a reindexação preenche depois)
            return None

    @property
    def cloud_available(self) -> bool:
        return self.cloud is not None

    def _talker(self) -> ChatClient:
        """Quem responde a conversa: o Qwen grande no Modal (que cai no local quando está dormindo) ou o local.
        No nível mínimo de inteligência ("só local") nada sai de casa."""
        if self.remote is not None and self.profile.allows_cloud:
            return self.remote
        return self.local

    @property
    def remote_awake(self) -> bool:
        return self.remote is not None and self.remote.awake and self.profile.allows_cloud

    @property
    def speaker(self) -> Entity:
        """Quem está falando com o robô.

        Ordem: a voz reconhecida há pouco (vale mesmo com várias pessoas na sala) > a única pessoa
        identificada pela câmera > o dono. O dono é só o padrão de quem digita no notebook: numa fala que a voz
        não confirmou, `speaker_is_unknown` diz que o robô não sabe quem é (e ninguém é tratado como o dono).
        """
        vs = self.voice_speaker
        if vs is not None and vs.entity is not None and vs.fresh(self.s.voice_id_ttl_s):
            return vs.entity
        known = [p.entity for p in self.presence if p.entity is not None]
        if len(known) == 1:
            return known[0]
        return self.owner

    @property
    def speaker_is_unknown(self) -> bool:
        """O robô não sabe quem está falando: a voz é desconhecida, duvidosa ou não deu para conferir (e a câmera não resolve)."""
        vs = self.voice_speaker
        if vs is None or not vs.unknown or not vs.fresh(self.s.voice_id_ttl_s):
            return False
        if vs.via.startswith("aparelho"):  # pelo celular: quem a câmera do notebook vê não é quem está falando
            return True
        if vs.via == "voz (fora da câmera)":  # a voz não é de quem a câmera mostra: a câmera não resolve
            return True
        known = [p.entity for p in self.presence if p.entity is not None and p.via == "câmera"]
        return len(known) != 1

    @property
    def speaker_info(self) -> dict:
        """Quem fala e como o robô sabe (para o painel e para o terminal)."""
        sp = self.speaker
        vs = self.voice_speaker
        if vs is not None and vs.fresh(self.s.voice_id_ttl_s):
            if vs.entity is not None and vs.entity.id == sp.id:
                return {"id": sp.id, "name": sp.name, "via": vs.via, "score": vs.score, "unknown": False}
            if vs.unknown and self.speaker_is_unknown:
                return {"id": None, "name": None, "via": vs.via, "score": vs.score, "unknown": True,
                        "guess": vs.guess.name if vs.guess is not None else None}
        known = [p.entity for p in self.presence if p.entity is not None and p.via == "câmera"]
        via = "câmera" if len(known) == 1 and known[0].id == sp.id else "padrão"
        return {"id": sp.id, "name": sp.name, "via": via, "score": None, "unknown": False}

    def set_voice_speaker(self, entity: Entity | None, score: float | None = None, *, via: str = "voz", unknown: bool = False,
                          guess: Entity | None = None) -> None:
        """Resultado do reconhecimento de voz. Quem é reconhecido pela voz entra na presença (pode estar fora do quadro)."""
        self.voice_speaker = VoiceSpeaker(entity=entity, score=score, via=via, ts=time.time(), unknown=unknown, guess=guess)
        if via.startswith("aparelho"):  # falando por um celular/tablet: sabe quem é, mas a pessoa pode nem estar na sala
            return
        self.channel_note = None
        # quem a voz anterior tinha colocado na sala sai; quem a câmera vê continua
        self.presence = [p for p in self.presence if p.via != "voz" or (entity is not None and p.entity is not None and p.entity.id == entity.id)]
        if entity is not None and entity.id is not None and all((p.entity.id if p.entity else None) != entity.id for p in self.presence):
            self.presence.append(Presence(entity=entity, since=datetime.now(), via="voz"))

    # --------------------------------------------------------------- helpers
    def _history(self) -> list[dict]:
        eps = self.store.recent_episodes(self.session_id, self.s.working_memory_turns * 2)
        return [
            {"role": "user" if e.role == "user" else "assistant", "content": e.text}
            for e in eps if e.role in ("user", "robot")
        ]

    def _now_block(self) -> str:
        lines: list[str] = []
        sp = self.speaker
        info = self.speaker_info
        if self.presence:
            lines.append("- Na sua frente agora: " + ", ".join(p.label for p in self.presence) + ".")
        if info["unknown"] and info["via"] == "aparelho:voz":
            lines.append("- Quem está falando com você (por um celular/tablet) NÃO foi reconhecido: a voz não é de ninguém que você conhece "
                         "e a câmera do aparelho não mostra um rosto conhecido. Se a pessoa ainda não disse quem é, pergunte o nome com "
                         "naturalidade; não a trate como " + self.owner.name + " nem como o dono do aparelho.")
        elif info["unknown"] and info["via"].startswith("aparelho"):
            lines.append("- Quem está falando com você (por um celular/tablet) ainda NÃO foi reconhecido: a câmera do aparelho mostra alguém "
                         "que você não conhece, ou não mostra ninguém e o aparelho não é de ninguém que você saiba. Se a pessoa ainda não disse "
                         "quem é, pergunte o nome com naturalidade; não a trate como " + self.owner.name + ".")
        elif info["unknown"] and info["via"] == "voz (incerto)" and info.get("guess"):
            lines.append(f"- A voz de quem está falando PARECE a de {info['guess']}, mas você NÃO tem certeza, e a câmera não mostra uma pessoa "
                         f"conhecida sozinha para confirmar. Não afirme que é {info['guess']}: se perguntarem 'quem sou eu' ou pedirem algo pessoal, "
                         f"diga que a voz parece a de {info['guess']} mas que não deu para ter certeza, e peça para a pessoa confirmar quem é ou "
                         "aparecer na câmera. Até lá, converse normalmente, sem tratar a pessoa pelo nome.")
        elif info["unknown"] and info["via"] == "voz (não conferida)":
            lines.append("- Você NÃO conseguiu conferir quem está falando agora: a fala foi curta demais para reconhecer a voz (ou o áudio não "
                         "chegou) e a câmera não mostra uma pessoa conhecida sozinha. Não presuma que é " + self.owner.name + ". Converse "
                         "normalmente, sem tratar a pessoa pelo nome; se perguntarem 'quem sou eu' ou pedirem algo pessoal, diga com naturalidade "
                         "que não deu para reconhecer a voz nessa fala curta e peça para falar um pouco mais ou aparecer na câmera.")
        elif info["unknown"] and info["via"] == "voz (fora da câmera)":
            lines.append("- A voz de quem está falando NÃO é a de quem a câmera mostra (essa pessoa está de boca parada): é outra pessoa, fora do "
                         "quadro, e você não reconheceu a voz dela. Se ela ainda não se apresentou, pergunte o nome com naturalidade; "
                         "não a trate como " + self.owner.name + ".")
        elif info["unknown"]:
            lines.append("- A voz de quem está falando NÃO é de ninguém que você conhece (ou é a primeira vez que a ouve). "
                         "Se a pessoa ainda não se apresentou, pergunte o nome com naturalidade; não a trate como " + self.owner.name + ".")
        elif not sp.is_owner or info["via"] == "voz" or info["via"].startswith("aparelho"):
            lab = self.kb.label_for(self.owner, sp) if not sp.is_owner else None
            how = ""
            if info["via"] == "aparelho:câmera":
                how = " — reconhecido pelo rosto, na câmera do aparelho por onde fala"
            elif info["via"] == "aparelho:voz":
                how = " — reconhecido pela voz, no aparelho por onde fala"
            elif info["via"].startswith("aparelho"):
                how = " — pelo aparelho dessa pessoa (a câmera dele não está vendo ninguém agora)"
            elif info["via"].startswith("voz") and info["score"] is not None:
                how = f" — reconhecido pela voz (confiança {info['score']:.2f})"
            elif info["via"] == "voz":
                how = " — reconhecido pela voz"
            if not sp.is_owner:
                lines.append(f"- Quem está falando com você é {sp.name}" + (f" ({lab} de {self.owner.name})" if lab else "") + how
                             + ": 'minha mãe', 'meu pai' são da perspectiva dessa pessoa.")
            else:
                lines.append(f"- Quem está falando com você é {sp.name} (o dono){how}.")
        vs = self.voice_speaker
        if self.channel_note and vs is not None and vs.via.startswith("aparelho") and vs.fresh(self.s.voice_id_ttl_s):
            lines.append("- " + self.channel_note)
        lines += self.scene_lines()
        if self.observations:
            lines.append("- Observações recentes suas (pela câmera): " + "; ".join(
                f"{ts.strftime('%H:%M')} {text}" for ts, text in self.observations
            ))
        if self.s.affect_enabled:
            block = self.affect.context_block(sp.name, sp.gender)
            if block:
                lines.append(block)
        return "\n".join(lines)

    def feelings_block(self, child: bool = False, *, for_cloud: bool = False) -> str:
        """Como o robô se sente com quem fala agora (emoções por pessoa + estilo aprendido).
        Para a nuvem, sem nomes: só o papel ([DONO], [NOIVA]…) e sem quem mais está na sala."""
        if not self.s.robot_emotions_enabled:
            return ""
        sp = self.speaker
        who = None if self.speaker_is_unknown else sp
        if for_cloud:
            if who is None:
                return ""
            label = "[DONO]" if who.is_owner else f"[{(self.kb.label_for(self.owner, who) or 'PESSOA').upper()}]"
            return self.emotion.feelings_block(who, profile=self.profile, child=child, others_present=None, display_name=label)
        others = [p.entity for p in self.presence if p.entity is not None]
        return self.emotion.feelings_block(who, profile=self.profile, child=child, others_present=others)

    # ------------------------------------------------------------------ visão
    def set_scene(self, scene, *, reason: str = "") -> None:
        """A visão contínua descreveu a câmera: vira contexto de todos os turnos (local, nuvem e voz) e pista de sentimento."""
        self.scene, self.scene_reason = scene, reason
        if scene is not None and self.s.affect_enabled and scene.expressions:
            try:
                self.affect.update_vision(cues_from_description(", ".join(scene.expressions)), speaker=self.speaker.name)
            except Exception:  # noqa: BLE001
                pass

    def scene_lines(self, *, for_cloud: bool = False) -> list[str]:
        scene = self.scene
        if scene is None or scene.age() > self.s.vision_scene_ttl_s:
            return []
        text = scene.line()
        if for_cloud:  # nomes de quem está na frente não saem de casa
            for p in self.presence:
                if p.entity is not None:
                    text = text.replace(p.entity.name, "[PESSOA]")
        lines = [f"- O que você está vendo pela câmera: {text}"]
        if scene.change and scene.age() < 60:
            lines.append(f"- Mudou agora há pouco: {scene.change.rstrip('.')}.")
        return lines

    def effective_profile(self, env: "EnvironmentState | None" = None) -> Profile:
        """Perfil deste turno: o do dono + ajustes das regras de ambiente aprendidas (noite → mais calmo e curto…)."""
        if not self.s.evolution_enabled or not self.evolver.model.rules:
            return self.profile
        st = env if env is not None else self.environment.snapshot()
        deltas, _ = self.evolver.model.adjustments(st)
        return self.profile.adjusted(deltas)

    def evolution_block(self, *, for_cloud: bool = False, env: "EnvironmentState | None" = None) -> str:
        """Princípios que o robô aprendeu sobre o próprio jeito + ambiente de agora (sem nomes para a nuvem)."""
        if not self.s.evolution_enabled:
            return ""
        st = env if env is not None else self.environment.snapshot()
        return self.evolver.model.block(st, names=not for_cloud)

    def appraise_turn(self, text: str, speaker: Entity | None = None, *, child: bool | None = None) -> list:
        """Uma fala chegou (texto ou voz): contradições dos sentidos + o que ela faz o robô sentir com essa pessoa."""
        if not self.s.robot_emotions_enabled:
            return []
        speaker = speaker or self.speaker
        who = None if self.speaker_is_unknown else speaker
        state = self.affect.state(speaker=who.name if who is not None else None) if self.s.affect_enabled else None
        self.senses.on_text(text, who, state.label if state is not None else None, state.confidence if state is not None else 0.0)
        if child is None:
            child = self.parental.is_child(who) if self.s.parental_enabled else False
        return self.emotion.appraise(text, who, affect=state, senses=self.senses.appraisal_notes(), profile=self.profile, child=child)

    def _local_messages(self, user_text: str, recall: RecallResult, history: list[dict], image_b64: str | None = None,
                        child: ChildContext | None = None) -> list[dict]:
        memory_block = self.recall.format_context(recall, self.s.owner_name)
        env = self.environment.snapshot() if self.s.evolution_enabled else None
        sys = system_prompt(self.s.robot_name, self.s.owner_name, memory_block, allow_help=self.cloud_available and image_b64 is None,
                            now_block=self._now_block(), profile=self.effective_profile(env), child_block=child.block if child else "",
                            rules_block=child.rules if child else "", feelings_block=self.feelings_block(child is not None),
                            senses_block=self.senses.block(), evolution_block=self.evolution_block(env=env),
                            body_hint=self.s.body_enabled and self.s.body_stage_directions and image_b64 is None,
                            vision_hint=self.scene is not None or image_b64 is not None)
        if image_b64:
            sys += "\n\n" + VISION_HINT
            return [{"role": "system", "content": sys}, *history, image_message(user_text, image_b64)]
        return [{"role": "system", "content": sys}, *history, {"role": "user", "content": user_text}]

    def _cloud_messages(self, user_text: str, recall: RecallResult, history: list[dict], child: ChildContext | None = None) -> tuple[list[dict], CloudContext]:
        ctx = minimize_for_cloud(
            user_text, recall.facts, recall.mentions.entities, self.s.owner_name,
            pseudonymize=self.s.privacy_pseudonymize,
        )
        child_block = ""
        if child is not None:  # a nuvem sabe que fala com uma criança (sem nome), para ajustar o tom
            child_block = child.block.replace(child.child.name, "[CRIANÇA]") if self.s.privacy_pseudonymize else child.block
        feelings = self.feelings_block(child is not None, for_cloud=self.s.privacy_pseudonymize)  # emoções sem nomes para a nuvem
        env = self.environment.snapshot() if self.s.evolution_enabled else None
        now_cloud = "\n".join(self.scene_lines(for_cloud=True))  # só a cena (sem nomes): o resto do "Agora" não sai de casa
        sys = system_prompt(self.s.robot_name, "[DONO]" if self.s.privacy_pseudonymize else self.s.owner_name,
                            ctx.memory_block(), cloud_mode=True, allow_help=False, profile=self.effective_profile(env),
                            child_block=child_block, rules_block=child.rules if child else "", now_block=now_cloud,
                            feelings_block=feelings,  # sem presença nem sentidos: isso não sai de casa
                            evolution_block=self.evolution_block(for_cloud=self.s.privacy_pseudonymize, env=env),
                            body_hint=self.s.body_enabled and self.s.body_stage_directions, vision_hint=bool(self.scene_lines(for_cloud=True)))
        # histórico curto também pseudonimizado
        hist = []
        for m in history[-4:]:
            text = m["content"]
            for token, real in ctx.name_map.items():
                text = text.replace(real, token)
            hist.append({"role": m["role"], "content": text})
        return [{"role": "system", "content": sys}, *hist, {"role": "user", "content": ctx.user_text}], ctx

    # ------------------------------------------------------------------ main
    def respond(self, user_text: str, *, source: str = "texto") -> Reply:
        """Um turno. O cadeado do agente é segurado só nas fases rápidas (contexto e registro); a chamada ao modelo —
        a parte lenta — roda solta, para o painel, a voz e a visão não travarem enquanto o robô pensa."""
        user_text = user_text.strip()
        t0 = time.perf_counter()
        code = self.code_request_reply(user_text, source=source)  # "corrige no seu código…" → pipeline de código
        if code is not None:
            return code
        # ---------------------------------------------------------- fase 1: contexto (com cadeado, milissegundos)
        with self.lock:
            if self.s.evolution_enabled:  # regras de ambiente que valem neste turno (contagem para o painel)
                self.evolver.model.mark_hits(self.environment.snapshot())
                self.environment.note_speech()
            verdict = self.safety.check_input(user_text)
            if not verdict.safe:
                text = "Hmm, sobre isso eu prefiro não falar. Quer conversar sobre outra coisa?"
                decision = RouteDecision(route="local", probs={}, source="forcado", reasons=["bloqueado pelo guardrail"])
                reply = Reply(text=text, emotion="neutro", route="local", decision=decision, model="guard", latency_s=0.0, blocked=True)
                self.last_reply = reply
                return reply
            speaker = self.speaker
            speaker_id = None if self.speaker_is_unknown else speaker.id  # voz desconhecida: a fala não é atribuída ao dono
            if self.s.affect_enabled:  # o que as palavras dizem sobre o humor entra no contexto deste turno
                self.affect.update_text(user_text, speaker=speaker.name)
            if self.s.parental_enabled:  # "meu filho tem 12 anos" liga o modo criança para ele
                self.parental.detect_child(user_text, speaker)
            child = self.parental.context_for(speaker, user_text) if self.s.parental_enabled else None
            felt = [e.kind for e in self.appraise_turn(user_text, speaker, child=child is not None)]  # o que essa fala faz o robô sentir
            recall = self.recall.recall(user_text, session_id=self.session_id, speaker=speaker)
            if child is not None and child.blocked_reply:
                # tema restrito pelos pais: nem passa pelo modelo
                self.store.add_episode(self.session_id, "user", user_text, embedding=recall.query_vec, speaker_id=speaker_id)
                self.store.add_episode(self.session_id, "robot", child.blocked_reply)
                decision = RouteDecision(route="local", probs={}, source="forcado", reasons=["restrição parental"])
                reply = Reply(text=child.blocked_reply, emotion="carinhoso", route="local", decision=decision, model="parental",
                              latency_s=time.perf_counter() - t0, blocked=True, felt=felt, speaker=speaker.name)
                self.last_reply = reply
                return reply
            cloud_ok = self.cloud_available and self.profile.allows_cloud
            tool_ctx = self._tool_context(source)
            decision = self.router.decide(
                user_text, recall.query_vec if recall.query_vec is not None else np.zeros(1, dtype=np.float32),  # sem embedding: heurística
                mem_top=recall.top_similarity, mem_hits=len(recall.facts),
                entities=len(recall.mentions.entities), cloud_available=cloud_ok,
                intelligence=self.profile.intelligence,
            )
            history = self._history()  # antes de gravar a fala atual, para não duplicá-la
            if (decision.route != "cloud" and tool_ctx is not None and cloud_ok and self.cloud is not None and self.s.tools_text_cloud
                    and not (self.remote_awake and self.s.remote_tools)):
                # pedido de ferramenta (lembrete, tempo, busca…) vai para a nuvem: o modelo local pequeno promete e não chama
                # (o Qwen grande do Modal, acordado, usa ferramentas direito — aí o pedido fica com ele)
                from brain.tools.select import wants_tools

                prev = next((m["content"] for m in reversed(history) if m["role"] == "user"), None)
                wanted = wants_tools(user_text, prev)
                if wanted:
                    decision = RouteDecision(route="cloud", probs=decision.probs, source=decision.source,
                                             reasons=[*decision.reasons, "pede ferramenta: " + ", ".join(sorted(wanted))])
            self.store.add_episode(self.session_id, "user", user_text, embedding=recall.query_vec, speaker_id=speaker_id)
            use_cloud = decision.route == "cloud" and self.cloud is not None and cloud_ok
            if use_cloud:
                cloud_messages, cloud_ctx = self._cloud_messages(user_text, recall, history, child)
                local_messages = None
            else:
                cloud_messages, cloud_ctx = None, None
                local_messages = self._local_messages(user_text, recall, history, child=child)

        # ---------------------------------------------------------- fase 2: modelo (sem cadeado, segundos)
        escalated = False
        used_tools: list[dict] = []
        self.inflight += 1
        try:
            if use_cloud:
                raw, model = self._chat_cloud(cloud_messages, cloud_ctx, tool_ctx, used_tools)  # type: ignore[arg-type]
            else:
                thinking = decision.route == "local_think"
                max_tok = self.s.local_think_max_tokens if thinking else self.s.local_max_tokens
                ran: list[dict] = []  # ferramentas que já agiram neste turno (para a queda não as repetir)
                try:
                    if tool_ctx is not None:
                        from brain.tools.loop import chat_with_tools

                        res, used = chat_with_tools(self._talker(), local_messages, self.tools, tool_ctx, kind="text",  # type: ignore[arg-type]
                                                    max_rounds=self.s.tools_max_rounds, thinking=thinking, max_tokens=max_tok,
                                                    on_call=lambda n, _a, out: ran.append({"name": n, "ok": bool(out and out.ok),
                                                                                           "summary": getattr(out, "summary", "") or ""}))
                        used_tools.extend(used)
                    else:
                        res = self._talker().chat(local_messages, thinking=thinking, max_tokens=max_tok)  # type: ignore[arg-type]
                    raw, model = res.text, res.model
                except Exception:  # noqa: BLE001 - o cérebro local não respondeu (servidor fora do ar, GPU subindo, rede)
                    if self.cloud is None or not cloud_ok:
                        raise
                    # a pergunta vai para a nuvem pelo caminho de sempre (contexto reduzido, sem fatos privados, nomes trocados):
                    # o prompt local, com a memória inteira, nunca é o que sai
                    raw = HELP_MARKER
                    decision = RouteDecision(route=decision.route, probs=decision.probs, source=decision.source,
                                             reasons=[*decision.reasons, "cérebro local não respondeu → nuvem"])
                if HELP_MARKER in raw and self.cloud is not None and cloud_ok:
                    escalated = True
                    with self.lock:
                        cloud_messages, cloud_ctx = self._cloud_messages(user_text, recall, history, child)
                    cloud_tools = tool_ctx
                    if ran and not used_tools:  # o local caiu DEPOIS de agir: a nuvem só redige a resposta, sem repetir nada
                        used_tools.extend(ran)
                        cloud_tools = None
                        done = ", ".join(dict.fromkeys(r["name"] for r in ran))
                        cloud_messages = [*cloud_messages[:-1], {"role": "system", "content": f"(Você já executou neste turno: {done}. "
                                                                 "Não repita; só confirme à pessoa o que foi feito, em poucas palavras.)"},
                                          cloud_messages[-1]]
                    raw, model = self._chat_cloud(cloud_messages, cloud_ctx, cloud_tools, used_tools)
                elif HELP_MARKER in raw:
                    raw = raw.replace(HELP_MARKER, "").strip()
        finally:
            self.inflight -= 1

        # ---------------------------------------------------------- fase 3: registrar (com cadeado, milissegundos)
        with self.lock:
            emotion, text = parse_emotion(raw)
            text, gestures = split_stage_directions(text)  # "*acena*" vira gesto do corpo, não fala
            if not text:
                text = "Hmm, me perdi um pouquinho. Pode repetir?"
                emotion = "pensativo"
            self.emotion.note_robot_emotion(emotion, speaker)
            out_verdict = self.safety.check_output(user_text, text)
            if not out_verdict.safe:
                text, emotion = "Acho melhor eu não responder isso. Vamos falar de outra coisa?", "neutro"
            latency = time.perf_counter() - t0
            self.store.add_episode(self.session_id, "robot", text)
            route = "cloud" if use_cloud or escalated else decision.route
            self.models.note("conversa", "nuvem" if route == "cloud" else "remoto" if (self.remote is not None and model == self.remote.model) else "local",
                             latency, escalated=escalated)  # a conversa tem o caminho próprio; aqui ela só entra na conta
            turn_id = None
            if self.s.router_log_enabled:
                turn_id = self.store.log_turn(self.session_id, user_text, route, decision.probs, model, latency, escalated,
                                              emotion=emotion, reply_text=text, speaker_id=speaker_id, source=source)
            reply = Reply(
                text=text, emotion=emotion, route=route, decision=decision, model=model, latency_s=latency,
                expression=visual_expression(emotion, self.effective_profile()),
                recalled=recall.facts, escalated=escalated, turn_id=turn_id, cloud_context=cloud_ctx, gestures=gestures,
                felt=felt, speaker=speaker.name, tools_used=used_tools,
            )
            self.last_tools = used_tools
            self.turns += 1
            due = bool(self.s.consolidate_every_n_turns) and self.turns % self.s.consolidate_every_n_turns == 0
            self.last_reply = reply
        if due:
            if self.s.consolidate_async:
                self.sleep_async()  # o "sono" roda numa thread: a resposta volta já
            else:
                reply.consolidation = self.sleep()
        return reply

    def _chat_cloud(self, messages: list[dict], ctx: CloudContext, tool_ctx=None, used: list | None = None) -> tuple[str, str]:
        assert self.cloud is not None
        if tool_ctx is not None:
            from brain.tools.loop import chat_with_tools

            res, calls = chat_with_tools(self.cloud, messages, self.tools, tool_ctx, kind="cloud", max_rounds=self.s.tools_max_rounds,
                                         name_map=ctx.name_map, max_tokens=self.s.cloud_max_tokens)
            if used is not None:
                used.extend(calls)
        else:
            res = self.cloud.chat(messages, max_tokens=self.s.cloud_max_tokens)
        return restore_names(res.text, ctx.name_map), res.model

    def _tool_context(self, source: str):
        """Com o cadeado: quem pediu e por onde, para as ferramentas do cérebro de texto (None = sem ferramentas)."""
        if self.tools is None or not (self.s.tools_enabled and self.s.tools_text):
            return None
        from brain.tools import ToolContext

        vs = self.voice_speaker
        device = self.turn_device if (vs is not None and vs.via.startswith("aparelho") and vs.fresh(self.s.voice_id_ttl_s)) else None
        channel = f"aparelho:{device.id}" if device is not None else "notebook"
        self.tools.note_human(channel)  # uma pessoa acabou de falar
        return ToolContext.from_agent(self, device=device, channel=channel, source=source)

    def _answer_cloud(self, user_text: str, recall: RecallResult, history: list[dict], child: ChildContext | None = None) -> tuple[str, str, CloudContext]:
        assert self.cloud is not None
        messages, ctx = self._cloud_messages(user_text, recall, history, child)
        text, model = self._chat_cloud(messages, ctx)
        return text, model, ctx

    # ----------------------------------------------------------------- visão
    def set_presence(self, present: list[Entity | None]) -> None:
        """Quem está na frente do robô agora (vem da percepção). Vai para o bloco 'Agora' do prompt.
        Quem foi reconhecido pela voz há pouco continua presente mesmo fora do quadro da câmera."""
        now = datetime.now()
        old = {(p.entity.id if p.entity else None): p for p in self.presence}
        fresh: list[Presence] = []
        for e in present:
            prev = old.get(e.id if e else None)
            if prev is not None:
                prev.via = "câmera"
            fresh.append(prev or Presence(entity=e, since=now))
        self.presence = fresh
        vs = self.voice_speaker
        if vs is not None and vs.entity is not None and vs.entity.id is not None and vs.fresh(self.s.voice_id_ttl_s):
            if all((p.entity.id if p.entity else None) != vs.entity.id for p in self.presence):
                self.presence.append(Presence(entity=vs.entity, since=(old.get(vs.entity.id).since if old.get(vs.entity.id) else now), via="voz"))

    def observe(self, text: str) -> None:
        """Registra algo que o robô percebeu (ex.: 'Antônio chegou'). Entra no prompt e na consolidação."""
        self.observations.append((datetime.now(), text))
        self.store.add_episode(self.session_id, "obs", text)

    def look(self, image_b64: str, question: str = "O que você está vendo?", *, remember: bool = True, as_turn: bool = False,
             source: str = "texto") -> Reply:
        """Pergunta algo ao modelo multimodal local sobre a imagem da câmera.

        Imagens nunca vão para a nuvem: a visão é sempre local, com thinking desligado. Com `as_turn`, a pergunta
        é uma fala da pessoa ("o que você está vendo?") e a troca entra na conversa como qualquer turno.
        """
        t0 = time.perf_counter()
        with self.lock:
            speaker = self.speaker
            speaker_id = None if self.speaker_is_unknown else speaker.id
            felt: list[str] = []
            if as_turn:
                if self.s.affect_enabled:
                    self.affect.update_text(question, speaker=speaker.name)
                felt = [e.kind for e in self.appraise_turn(question, speaker)]
            recall = self.recall.recall(question, session_id=self.session_id, speaker=speaker)
            history = self._history()[-4:]
            if as_turn:
                self.store.add_episode(self.session_id, "user", question, embedding=recall.query_vec, speaker_id=speaker_id)
            messages = self._local_messages(question, recall, history, image_b64=image_b64)
        self.inflight += 1
        try:
            res = self.local.chat(messages, thinking=False, max_tokens=self.s.local_max_tokens)
        finally:
            self.inflight -= 1
        with self.lock:
            raw = res.text.replace(HELP_MARKER, "").strip()
            emotion, text = parse_emotion(raw)
            text, gestures = split_stage_directions(text)
            if not text:
                text, emotion = "Não consegui enxergar direito.", "pensativo"
            latency = time.perf_counter() - t0
            if as_turn:
                self.emotion.note_robot_emotion(emotion, speaker)
                self.store.add_episode(self.session_id, "robot", text)
                self.turns += 1
            elif remember:
                self.observe(f"vi pela câmera: {text}")
            if self.s.affect_enabled:  # "ela está sorrindo" / "parece cansado" vira pista visual do sentimento
                self.affect.update_vision(cues_from_description(text), speaker=self.speaker.name)
            decision = RouteDecision(route="local", probs={}, source="forcado", reasons=["imagem: sempre local"])
            turn_id = None
            if self.s.router_log_enabled:
                turn_id = self.store.log_turn(self.session_id, question if as_turn else f"[imagem] {question}", "vision", {}, res.model, latency, False,
                                              emotion=emotion, reply_text=text, speaker_id=speaker_id, source=source)
            reply = Reply(text=text, emotion=emotion, route="vision", decision=decision, model=res.model,
                          latency_s=latency, expression=visual_expression(emotion, self.effective_profile()),
                          recalled=recall.facts, turn_id=turn_id, gestures=gestures, felt=felt, speaker=speaker.name)
            self.last_reply = reply
        return reply

    def greet(self, who: str) -> Reply:
        """Fala proativa quando alguém conhecido aparece (modo --proativo do simulador).

        A instrução não vira episódio de usuário; só a fala do robô é registrada.
        """
        t0 = time.perf_counter()
        instruction = (f"({who} acabou de aparecer na sua frente. Diga algo curto e carinhoso para essa pessoa, "
                       f"usando o que você lembra dela; no máximo uma pergunta.)")
        with self.lock:
            recall = self.recall.recall(f"{who} chegou", session_id=self.session_id, speaker=self.speaker)
            messages = self._local_messages(instruction, recall, self._history()[-4:])
        self.inflight += 1
        try:
            res = self._talker().chat(messages, thinking=False, max_tokens=self.s.local_max_tokens)
        finally:
            self.inflight -= 1
        with self.lock:
            emotion, text = parse_emotion(res.text.replace(HELP_MARKER, "").strip())
            text, gestures = split_stage_directions(text)
            if not text:
                text, emotion, gestures = f"Oi, {who}!", "feliz", ["acenar"]
            latency = time.perf_counter() - t0
            self.store.add_episode(self.session_id, "robot", text)
            decision = RouteDecision(route="local", probs={}, source="forcado", reasons=["fala proativa"])
            turn_id = self.store.log_turn(self.session_id, f"[proativo] {who} chegou", "proactive", {}, res.model, latency, False) if self.s.router_log_enabled else None
            reply = Reply(text=text, emotion=emotion, route="proactive", decision=decision, model=res.model,
                          latency_s=latency, expression=visual_expression(emotion, self.effective_profile()),
                          recalled=recall.facts, turn_id=turn_id, gestures=gestures)
            self.last_reply = reply
        return reply

    # ---------------------------------------------------------------- extras
    def sleep_async(self) -> bool:
        """Dispara o "sono" fora do turno (uma vez por vez). Com event loop, vira uma tarefa de fundo (entra na fila e na faixa
        do modelo atrás de qualquer pedido interativo); sem ele, uma thread. O relatório chega em `last_sleep` e em `on_sleep`."""
        if self._sleep_thread is not None and self._sleep_thread.is_alive():
            return False
        if self._sleep_task is not None and not self._sleep_task.done_event.is_set():
            return False

        def finish(rep: ConsolidationReport) -> None:
            self.last_sleep = rep
            for cb in list(self.on_sleep):
                try:
                    cb(rep)
                except Exception:  # noqa: BLE001
                    pass

        if self.loop is not None and self.loop.running:
            def fallback(exc: BaseException, task: Task) -> ConsolidationReport:
                rep = ConsolidationReport()
                rep.errors.append(f"sono: {exc}")
                return rep

            self._sleep_task = self.loop.submit(Task(kind="sono", label="sono (consolidar memória)", priority=Priority.BACKGROUND, est_s=8.0,
                                                     fn=lambda ctx: self.sleep(), deliver=lambda rep, task: finish(rep), on_error=fallback,
                                                     timeout_s=240.0, gate=False, coalesce_key="sono"))
            return True

        def run() -> None:
            try:
                rep = self.sleep()
            except Exception as exc:  # noqa: BLE001
                rep = ConsolidationReport()
                rep.errors.append(f"sono: {exc}")
            finish(rep)

        self._sleep_thread = threading.Thread(target=run, name="sono", daemon=True)
        self._sleep_thread.start()
        return True

    def sleep(self) -> ConsolidationReport:
        """Consolida os episódios pendentes em fatos (o "sono" do robô); de quebra, atualiza o modo parental:
        pessoas com idade de criança no grafo viram crianças e as que conversaram bastante são reavaliadas.
        Pode rodar numa thread própria: só segura o cadeado nas leituras/escritas, nunca durante as chamadas ao modelo."""
        with self.lock:
            pending = self.store.unconsolidated_episodes(limit=60)  # antes de consolidar: a reflexão usa a mesma conversa
            transcript = self.consolidator._transcript(pending) if pending else ""  # noqa: SLF001
        self.inflight += 1
        try:
            report = self.consolidator.run(session_id=None, lock=self.lock)
            if self.s.robot_emotions_enabled and sum(1 for e in pending if e.role == "user") >= 6:
                try:  # o robô repensa o jeito de lidar com cada pessoa (estilo por pessoa), com limites
                    notes = self.emotion.reflect(self.models.client("reflexao"), transcript, self.s.robot_name,
                                                 lambda name: self.kb.resolve_person(name, speaker=self.owner, create=False) if name else None,
                                                 lock=self.lock)
                    report.merges += [m for m in notes if m.startswith("estilo")]
                except Exception as exc:  # noqa: BLE001
                    report.errors.append(f"reflexão: {exc}")
            if self.s.parental_enabled:
                try:
                    with self.lock:
                        for child in self.parental.sync_from_graph():
                            report.merges.append(f"modo criança: {child.name}")
                    for a in self.parental.assess_pending(lock=self.lock):
                        with self.lock:
                            child = self.parental.store.get_child(a.child_id)
                        report.merges.append(f"avaliação de {child.name if child else a.child_id} atualizada")
                except Exception as exc:  # noqa: BLE001
                    report.errors.append(f"parental: {exc}")
        finally:
            self.inflight -= 1
        if self.s.evolution_enabled:
            if self.evolver.running:  # a auto-evolução roda na thread dela: o sono não espera por ela
                self.evolver.trigger(force=True)
            else:  # sem thread (testes, CLI sem background): só as regras baratas, aqui mesmo
                try:
                    rep = self.evolver.cycle(use_llm=False)
                    if rep.applied or rep.reverted:
                        report.merges.append(rep.summary())
                except Exception as exc:  # noqa: BLE001
                    report.errors.append(f"evolução: {exc}")
        return report

    def feedback(self, good: bool, label: str | None = None) -> None:
        if self.last_reply and self.last_reply.turn_id is not None:
            self.store.set_feedback(self.last_reply.turn_id, "bom" if good else "ruim")
            if label:
                self.store.set_label(self.last_reply.turn_id, label)


def build_agent(settings: Settings | None = None, *, session_id: str | None = None) -> Agent:
    s = settings or load_settings()
    store = MemoryStore(s.db_path, vector_backend=s.vector_backend)
    embedder = build_embedder(s)
    local = build_local_client(s)
    cloud = build_cloud_client(s)
    remote_client = build_remote_client(s)
    remote = (RemoteFirstChat(remote_client, local, think_max_tokens=s.remote_think_max_tokens, wake_timeout_s=s.remote_wake_timeout_s)
              if remote_client is not None else None)
    big = build_local_big_client(s)
    router = Router(s, embed_name=embedder.name)
    router.load()
    safety: SafetyGuard = NoopSafety()
    if s.safety_enabled:
        guard_llm = OpenAICompatChat(
            base_url=s.local_base_url, api_key=s.local_api_key, model=s.safety_model,
            flavor="openai_compat", timeout_s=s.local_timeout_s, default_max_tokens=40, default_temperature=0.0,
        )
        safety = Qwen3GuardSafety(guard_llm)
    from brain.memory.reindex import embed_mismatch

    warning = embed_mismatch(store, embedder)  # antes do Agent: num banco novo, os fatos semeados já nascem com o nome certo
    agent = Agent(s, store, embedder, local, cloud, router, safety=safety, session_id=session_id, remote_llm=remote, big_llm=big)
    agent.embed_warning = warning  # vetores de outro embedder: busca por sentido desligada até reindexar
    agent.recall.vector_ok = warning is None
    return agent
