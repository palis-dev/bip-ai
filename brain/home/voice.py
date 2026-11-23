"""Conversa por voz a partir de um aparelho: o navegador fala direto com a OpenAI Realtime (WebRTC — áudio sem passar
pelo notebook) e o cérebro local continua dono de tudo que importa: memória, quem fala, emoções, corpo, câmera.

O app manda para cá:
- o áudio de cada fala da pessoa        → quem fala, pela voz (o WebRTC leva o áudio direto à OpenAI: sem esta cópia o
                                          notebook nunca ouviria a voz e trataria qualquer um como o dono)
- a transcrição do que a pessoa disse  → quem fala (câmera do aparelho), episódio, sentimento, apresentações, "é meu"
- o que o Bip disse                    → episódio, emoção do rosto, gestos e postura do corpo (todos os aparelhos veem)
- cada chamada de ferramenta do modelo → `run_tool` (lembrar, recordar, olhar pela câmera DO APARELHO, apresentar…)

Quem fala: o rosto na câmera do aparelho, depois a voz, depois o dono do aparelho (ver `sight.py`). Ferramentas que só o
dono da casa pode usar (mudar o código) e as que criança não usa (regras parentais) são checadas na hora, por quem está
falando — não pelo aparelho.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

from brain.core.persona import guess_emotion
from brain.guard.privacy import public_search_query
from brain.guard.safety import Qwen3GuardSafety
from brain.core.voice_governor import note_robot_reply
from brain.sim.realtime import TOOLS, WEB_TOOL, run_tool, voice_instructions
from brain.web.panel_tools import PANEL_NAMES, PANEL_TOOLS, run_panel_tool
from brain.sim.web_search import search_web

REFRESH_AFTER = {"apresentar", "lembrar", "relacionar", "historia", "regra_parental", "este_aparelho"}
_BUILTIN = {t["name"] for t in TOOLS}  # as ferramentas de sempre da voz (memória, olhar…): o registro não as substitui

DEVICE_TOOL = {
    "type": "function", "name": "este_aparelho",
    "description": "Registra de quem é o aparelho (celular, tablet, TV) por onde a pessoa está falando com você agora. Chame quando alguém disser "
                   "'esse celular é meu', 'esse iPad é da Lari', 'tô usando o celular do Leo'. Quem está falando em cada momento você continua "
                   "sabendo pela câmera do aparelho; isto vale para quando a câmera não vê ninguém.",
    "parameters": {"type": "object", "properties": {
        "meu": {"type": "boolean", "description": "true se a pessoa disse que o aparelho é DELA (de quem está falando)"},
        "de_quem": {"type": "string", "description": "nome (ou referência como 'minha mãe') de quem é o aparelho, se não for de quem fala"},
        "nao_e": {"type": "boolean", "description": "true se a pessoa disse que o aparelho NÃO é dela/dessa pessoa"}},
        "required": []},
}


class DeviceVoice:
    def __init__(self, agent, settings, sim_perception, *, hub=None, linker=None, publish: Callable[[str, dict], None] | None = None) -> None:
        self.agent = agent
        self.s = settings
        self.perception = sim_perception  # a câmera do robô (notebook)
        self.hub = hub  # SightHub: a câmera de cada aparelho (None = só o notebook)
        self.linker = linker  # o linker do simulador (apresentações pela câmera do notebook)
        self.publish = publish or (lambda _k, _d: None)
        self.turns = 0
        self._last_user: dict[str, tuple[str, int | None]] = {}  # por aparelho: última fala da pessoa (para o log do turno)
        self._told: dict[str, object] = {}  # por aparelho: quem as instruções da sessão dizem que está falando
        self._heard: dict[str, tuple[object, float]] = {}  # por aparelho: (número do turno, quando) da última fala cuja voz foi conferida
        self.note: Callable[[str], None] | None = None  # uma linha no terminal do Bip (o que a voz de cada fala concluiu)

    # ------------------------------------------------------------------ quem fala
    def speaker_for(self, device) -> None:
        """Com o cadeado: diz ao cérebro quem está falando por este aparelho (câmera > voz > dono do aparelho)."""
        if self.hub is not None:
            self.hub.apply(device)

    HEARD_FRESH_S = 20.0  # a voz conferida vale para a transcrição que chega logo depois

    def heard(self, audio, sr: int, device, *, turn=None):
        """O áudio de uma fala (voz natural ou local): confere a voz e diz ao cérebro quem está falando.

        Pelo notebook vale o mesmo que na voz do simulador: voz + câmera do robô (`observe_turn`). Por um aparelho, a voz entra
        na ordem câmera > voz > dono do aparelho (`sight.py`). Devolve o VoiceMatch, ou None sem reconhecimento de voz.
        """
        a = self.agent
        did = getattr(device, "id", "notebook")
        voiceid = getattr(a, "voiceid", None)
        if device is not None and self.hub is not None:
            match = self.hub.note_voice(device, audio, sr)
        elif voiceid is None:
            match = None
        else:
            with a.lock:
                if self.linker is not None:
                    self.linker.set_last_audio(audio, sr)  # se a pessoa se apresentar, esta é a voz dela
                known = [p.entity for p in a.presence if p.entity is not None and p.via == "câmera"]
                unknown = sum(1 for p in a.presence if p.entity is None)
                try:
                    match = voiceid.observe_turn(audio, sr, known, unknown)
                except Exception:  # noqa: BLE001 - reconhecimento de voz nunca derruba a conversa
                    match = None
                info = a.speaker_info
            if match is not None:
                self.publish("speaker", {**match.to_dict(), "speaker": info})
        if match is not None:
            self._heard[did] = (turn, time.time())
            if self.note is not None and (match.decision != "curto" or match.outcome in ("nao_conferida", "palpite")):
                where = f" · {device.label}" if device is not None else ""
                tag = f" · amostra guardada para {match.enrolled_for}" if match.enrolled_for else ""
                try:
                    self.note(f"🎙 {match.describe()}{tag}{where}")
                except Exception:  # noqa: BLE001
                    pass
        return match

    def _voice_checked(self, did: str, turn) -> bool:
        """A voz desta fala já foi conferida (o áudio chegou antes da transcrição)?"""
        got = self._heard.pop(did, None)  # cada conferência vale para uma fala só
        if got is None or time.time() - got[1] > self.HEARD_FRESH_S:
            return False
        return turn is None or got[0] is None or got[0] == turn

    def speaker_changed(self, device) -> bool:
        """Com o cadeado: quem fala agora é outra pessoa (ou ninguém conhecido) em relação ao que as instruções da sessão dizem?"""
        self.speaker_for(device)
        a = self.agent
        did = getattr(device, "id", "notebook")
        return did not in self._told or self._told[did] != (None if a.speaker_is_unknown else a.speaker.id)

    def _perception(self, device):
        return self.hub.perception_for(device) if self.hub is not None and device is not None else self.perception

    def _linker(self, device):
        if self.hub is not None and device is not None:
            return self.hub.linker_for(device)
        return self.linker

    def tools_for(self, device) -> list[dict]:
        tools = list(TOOLS)
        if self.s.search_enabled:
            tools.append(WEB_TOOL)
        if self.s.panel_voice:
            tools.extend(PANEL_TOOLS)
        if device is not None and self.hub is not None:
            tools.append(DEVICE_TOOL)
        reg = getattr(self.agent, "tools", None)
        if reg is not None:  # as ferramentas do mundo (internet, casa, câmeras…): as mesmas da voz do notebook
            names = {t["name"] for t in tools}
            tools += [t for t in reg.specs("voice") if t["name"] not in names]
        return tools

    @staticmethod
    def _channel(device) -> str:
        return f"aparelho:{device.id}" if device is not None else "notebook"

    def _web_search(self, args: dict) -> str:
        """A mesma busca pública da voz do simulador: termos públicos, guardrail na ida e na volta, nada da família."""
        if not self.s.search_enabled:
            return "busca na internet desativada pelo dono"
        raw = args.get("consulta")
        if not isinstance(raw, str):
            return "consulta pública vazia ou inválida"
        a = self.agent
        with a.lock:
            names = [n for e in a.store.list_entities() for n in (e.name, *e.aliases)] + [self.s.owner_name, self.s.robot_name]
            child = a.parental.context_for(a.speaker, raw) if self.s.parental_enabled else None
        query = public_search_query(raw, names)
        if (child is not None and child.blocked_reply) or query is None:
            return "consulta recusada: reformule apenas com termos públicos, sem dados pessoais ou temas restritos"
        if isinstance(a.safety, Qwen3GuardSafety) and a.loop is None:
            return "busca indisponível sem o guardrail local no event loop"
        if not a.safety.check_input(query).safe:
            return "consulta recusada pelo guardrail de segurança"
        try:
            result = asyncio.run(search_web(query, timeout_s=self.s.search_timeout_s, max_results=self.s.search_max_results))
        except Exception:  # noqa: BLE001 - não inclui a consulta nem detalhes da rede na resposta
            return "busca indisponível no momento; responda sem inventar fontes"
        return result if a.safety.check_output(query, result).safe else "resultados recusados pelo guardrail de segurança"

    @property
    def governed(self) -> bool:
        """True = o servidor da OpenAI não responde sozinho: o cérebro libera cada resposta (brain/core/voice_governor.py)."""
        return self.s.voice_governance == "brain"

    def instructions(self, device, brief_for: str | None = None) -> str:
        with self.agent.lock:
            self.speaker_for(device)
            text = voice_instructions(self.agent, self.s, brief_for=brief_for)
            self._told[getattr(device, "id", "notebook")] = None if self.agent.speaker_is_unknown else self.agent.speaker.id
        if device is not None:
            text += (f"\n\n## Por onde você está falando\nPor um aparelho ({device.label}): a voz sai dele e seu rosto e seu corpo aparecem "
                     "na tela dele. Você vê quem está falando pela câmera dele (o bloco Agora diz quem é).")
        return text

    def session(self, device) -> dict:
        """Configuração da sessão Realtime para o navegador (WebRTC: formatos de áudio ficam com o WebRTC)."""
        profile = self.agent.profile
        auto_reply = not self.governed  # governado: quem libera a resposta é o cérebro (o app manda response.create depois de /api/voice/event)
        turn = ({"type": "server_vad", "threshold": 0.6, "prefix_padding_ms": 300, "silence_duration_ms": 550,
                 "create_response": auto_reply, "interrupt_response": True} if self.s.realtime_vad == "server"
                else {"type": "semantic_vad", "eagerness": self.s.realtime_eagerness, "create_response": auto_reply, "interrupt_response": True})
        kind = getattr(device, "kind", "mac")
        return {
            "type": "realtime", "model": self.s.realtime_model, "instructions": self.instructions(device), "output_modalities": ["audio"],
            "audio": {"input": {"noise_reduction": {"type": "near_field" if kind in ("iphone", "android") else "far_field"},
                                "transcription": {"model": self.s.realtime_transcribe_model, "language": "pt"}, "turn_detection": turn},
                      "output": {"voice": profile.voice, "speed": profile.speed}},
            "tools": self.tools_for(device), "tool_choice": "auto", "max_output_tokens": self.s.realtime_max_tokens,
        }

    # ------------------------------------------------------------------ eventos do app
    def user_text(self, text: str, device, *, spoken: bool = False, turn=None) -> dict:
        """`spoken`: a pessoa falou (não digitou). Se a voz dessa fala não foi conferida, ninguém é presumido o dono."""
        text = (text or "").strip()
        if not text:
            return {"felt": [], "refresh": False}
        a = self.agent
        vec = a.embed_query(text)  # fora do cadeado (pode chamar o modelo de embeddings); None se ele não responder
        did = getattr(device, "id", "notebook")
        if getattr(a, "tools", None) is not None:
            a.tools.note_human(self._channel(device))  # uma pessoa falou: ferramentas fortes voltam a valer neste aparelho
        with a.lock:
            voiceid = getattr(a, "voiceid", None)
            if spoken and device is None and voiceid is not None and not self._voice_checked(did, turn):
                voiceid.unverified_turn()  # falou pelo notebook e o áudio não chegou: não vale presumir que é o dono
            self.speaker_for(device)
            linker = self._linker(device)
            intro = linker.handle_text(text) if linker is not None else None  # "sou a Lari", "esse celular é meu"
            if intro is not None:
                self.speaker_for(device)  # quem fala pode ter acabado de dizer quem é
            speaker = a.speaker
            speaker_id = None if a.speaker_is_unknown else speaker.id
            self._last_user[did] = (text, speaker_id)
            a.counters["turnos_voz"] = a.counters.get("turnos_voz", 0) + 1
            if self.s.evolution_enabled:
                a.evolver.model.mark_hits(a.environment.snapshot())
                a.environment.note_speech()
            a.store.add_episode(a.session_id, "user", text, embedding=vec, speaker_id=speaker_id)
            if self.s.affect_enabled:
                a.affect.update_text(text, speaker=speaker.name)
            if self.s.parental_enabled:
                a.parental.detect_child(text, speaker)
            events = a.appraise_turn(text)
            who = "alguém" if a.speaker_is_unknown else speaker.name
            changed = self._told.get(did) != speaker_id
        felt = [{"kind": e.kind, "note": e.note} for e in events]
        for e in events:
            self.publish("emotion", {**e.to_dict(), "speaker": who})
        self.publish("transcript", {"role": "user", "speaker": who, "text": text, "device": getattr(device, "label", None), "device_id": did})
        return {"felt": felt, "intro": intro[1] if intro else None, "refresh": bool(intro or events or changed), "speaker": who}

    def robot_text(self, text: str, device, *, interrupted: bool = False) -> dict:
        text = (text or "").strip()
        if not text:
            return {"emotion": "neutro"}
        a = self.agent
        did = getattr(device, "id", "notebook")
        with a.lock:
            self.speaker_for(device)
            speaker = a.speaker
            try:
                st = a.affect.state(speaker=speaker.name)
                user_affect = st.label if st.notable else None
            except Exception:  # noqa: BLE001
                user_affect = None
            rel = a.emotion.relationship(speaker) if not a.speaker_is_unknown else None
            feeling = None
            if rel is not None:
                feeling = ("irritado" if rel.annoyance >= 0.45 else "triste" if rel.hurt >= 0.5 else "confuso" if rel.confusion >= 0.4
                           else "feliz" if rel.amusement >= 0.5 else None)
            emotion = guess_emotion(text, user_affect=user_affect, robot_feeling=feeling)
            felt = [e.kind for e in a.emotion.last_turn_events]
            a.store.add_episode(a.session_id, "robot", text)
            drift = note_robot_reply(a, text)  # a voz fugiu do perfil? vira correção nas instruções do próximo turno
            user_text, speaker_id = self._last_user.pop(did, (None, None))
            if self.s.router_log_enabled:
                a.store.log_turn(a.session_id, user_text or "[voz]", "realtime", {}, self.s.realtime_model, 0.0, False, emotion=emotion,
                                 reply_text=text, speaker_id=speaker_id, source="aparelho")
            a.emotion.note_robot_emotion(emotion, speaker)
        self.turns += 1
        gestures: list = []
        body = getattr(a, "body", None)
        if body is not None and not interrupted:
            try:
                plan = body.perform(text, emotion, directions=[], reactions=felt)
                gestures = [n for _t, n, _s in getattr(plan, "gestures", [])]
            except Exception:  # noqa: BLE001
                pass
        if self.s.consolidate_every_n_turns and self.turns % self.s.consolidate_every_n_turns == 0:
            a.sleep_async()  # em fundo, sem cadeado preso: a conversa nunca espera
        self.publish("transcript", {"role": "robot", "speaker": self.s.robot_name, "text": text, "emotion": emotion,
                                    "device": getattr(device, "label", None), "device_id": did})
        return {"emotion": emotion, "gestures": gestures, "drift": drift}

    def tool(self, name: str, args: dict, device) -> dict:
        if name not in {t["name"] for t in self.tools_for(device)}:
            return {"result": f"ferramenta indisponível: {name}", "refresh": False}
        t0 = time.time()
        perception, linker = self._perception(device), self._linker(device)
        if name == "este_aparelho":
            with self.agent.lock:
                self.speaker_for(device)
                _, result = self.hub.claim(device.id, mine=bool(args.get("meu")) or not args.get("de_quem"),
                                           name=str(args.get("de_quem") or "") or None, negated=bool(args.get("nao_e")))
                self.speaker_for(device)
        elif name in PANEL_NAMES:  # painel por voz: as rotas pegam o cadeado sozinhas; só o dono, reconhecido NESTE aparelho
            with self.agent.lock:
                self.speaker_for(device)
            panel = run_panel_tool(self.agent, name, args, actor=f"voz:{getattr(device, 'label', None) or 'aparelho'}")
            result = panel["result"]
        elif name == "buscar_internet":  # rede: sem o cadeado
            result = self._web_search(args)
        elif (reg := getattr(self.agent, "tools", None)) is not None and name in reg.tools and name not in _BUILTIN:
            from brain.tools import ToolContext  # rede, modelo de visão, câmeras: sem o cadeado (cada ferramenta pega o que precisa)

            with self.agent.lock:
                self.speaker_for(device)
                ctx = ToolContext.from_agent(self.agent, device=device, channel=self._channel(device), source="voz", perception=perception, linker=linker)
            result = reg.run(name, args, ctx).text
        elif name == "olhar":  # o modelo de visão demora: sem o cadeado (o look() segura só o que precisa)
            with self.agent.lock:
                self.speaker_for(device)
            result = run_tool(self.agent, perception, name, args, linker)
        else:
            with self.agent.lock:
                self.speaker_for(device)
                result = run_tool(self.agent, perception, name, args, linker)
                if name == "apresentar":
                    self.speaker_for(device)
        refresh = name in REFRESH_AFTER
        out = {"result": str(result), "refresh": refresh, "ms": int((time.time() - t0) * 1000)}
        if name in PANEL_NAMES:
            if panel.get("visual"):
                out["visual"] = panel["visual"]
            elif panel.get("close"):
                out["close_visual"] = True
        if refresh:
            out["instructions"] = self.instructions(device)
        self.publish("voice_tool", {"name": name, "device": getattr(device, "label", None), "result": str(result)[:160]})
        return out
