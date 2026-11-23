"""Quem está falando — pela voz, localmente.

Antes de lembrar (RAG) e responder, o robô precisa saber de quem é a voz: "minha mãe" dito pela Larissa
não é a mesma pessoa que "minha mãe" dito pelo Leo. A câmera resolve quando a pessoa está na frente;
a voz resolve quando ela está fora do quadro, de costas, no escuro — ou quando há duas pessoas
conhecidas na sala e só uma fala.

Como funciona:
  1. Um modelo local de *speaker embedding* transforma o áudio do turno (1–20 s) num vetor que
     caracteriza a voz. Padrão: WeSpeaker CAM++ (VoxCeleb, 512-d) via sherpa-onnx — ~30 ms por frase na
     CPU, sem PyTorch, roda no Mac e no Raspberry Pi. Sem o modelo, uma impressão espectral em numpy
     (log-mel + tom) mantém o fluxo funcionando, com menos precisão.
  2. Cada pessoa tem amostras de voz na memória (tabela `voices`, como `faces`). A pontuação por pessoa é
     a média entre a melhor amostra e o centróide; decide-se entre conhecido / incerto / desconhecido com
     margem para o segundo colocado.
  3. A voz é **apresentada** ("sou a Larissa" → a voz daquele turno vira amostra da Larissa) ou
     **associada** (a câmera mostra uma única pessoa conhecida falando → a voz dela é guardada sem ninguém
     pedir). Com o tempo, cada pessoa acumula até N amostras; reconhecimentos muito confiantes reforçam.
  4. O resultado define `Agent.speaker` (com validade de alguns minutos), entra no bloco "Agora" do
     prompt e nas instruções da voz em tempo real, e uma voz desconhecida faz o robô perguntar o nome.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

import numpy as np

from brain.affect.prosody import _f0_batch, _frames, _resample
from brain.config import Settings
from brain.memory.models import Entity

if TYPE_CHECKING:  # pragma: no cover
    from brain.core.agent import Agent

WORK_SR = 16000
DECISIONS = ("conhecido", "incerto", "desconhecido", "sem_amostras", "curto")


# ----------------------------------------------------------------------------- motores
class SpeakerEngine(Protocol):
    name: str
    dim: int
    threshold: float

    def embed(self, audio: np.ndarray, sr: int) -> np.ndarray | None: ...


def speech_seconds(audio: np.ndarray, sr: int) -> float:
    """Segundos com fala (energia acima do piso), para não identificar ninguém a partir de silêncio."""
    x = np.asarray(audio, dtype=np.float32).reshape(-1)
    if x.size < sr * 0.2:
        return 0.0
    hop = int(sr * 0.02)
    n = x.size // hop
    if n == 0:
        return 0.0
    frames = x[: n * hop].reshape(n, hop)
    rms = np.sqrt(np.mean(frames * frames, axis=1))
    db = 20 * np.log10(np.maximum(rms, 1e-6))
    floor = float(np.percentile(db, 10))
    return float(np.sum(db > max(floor + 10.0, -55.0)) * 0.02)


class SherpaSpeakerEngine:
    """WeSpeaker/3D-Speaker via sherpa-onnx (ONNX Runtime, CPU). Modelos em
    https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-recongition-models"""

    def __init__(self, model_path: str | Path, threshold: float = 0.55, num_threads: int = 2) -> None:
        import sherpa_onnx

        self.model_path = str(model_path)
        if not Path(self.model_path).exists():
            raise FileNotFoundError(f"modelo de voz não encontrado em {self.model_path}")
        cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=self.model_path, num_threads=num_threads, debug=False, provider="cpu")
        self._ex = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
        self.dim = int(self._ex.dim)
        self.threshold = threshold
        self.name = f"sherpa:{Path(self.model_path).stem}"

    def embed(self, audio: np.ndarray, sr: int) -> np.ndarray | None:
        x = np.asarray(audio, dtype=np.float32).reshape(-1)
        if sr != WORK_SR:
            x = _resample(x, sr, WORK_SR)
        if x.size < WORK_SR * 0.5:
            return None
        peak = float(np.max(np.abs(x))) or 1.0
        if peak > 1.0:
            x = x / peak
        stream = self._ex.create_stream()
        stream.accept_waveform(sample_rate=WORK_SR, waveform=x)
        stream.input_finished()
        if not self._ex.is_ready(stream):
            return None
        emb = np.asarray(self._ex.compute(stream), dtype=np.float32)
        norm = float(np.linalg.norm(emb))
        return emb / norm if norm > 0 else None


def _mel_filterbank(sr: int, n_fft: int, n_mels: int, fmin: float = 60.0, fmax: float | None = None) -> np.ndarray:
    fmax = fmax or sr / 2
    mel = lambda f: 2595.0 * np.log10(1.0 + f / 700.0)  # noqa: E731
    inv = lambda m: 700.0 * (10 ** (m / 2595.0) - 1.0)  # noqa: E731
    pts = inv(np.linspace(mel(fmin), mel(fmax), n_mels + 2))
    bins = np.floor((n_fft + 1) * pts / sr).astype(int)
    fb = np.zeros((n_mels, n_fft // 2 + 1), dtype=np.float32)
    for i in range(n_mels):
        lo, mid, hi = bins[i], bins[i + 1], bins[i + 2]
        if mid <= lo:
            mid = lo + 1
        if hi <= mid:
            hi = mid + 1
        fb[i, lo:mid] = np.linspace(0, 1, mid - lo, endpoint=False)
        fb[i, mid:hi] = np.linspace(1, 0, hi - mid, endpoint=False)
    return fb


class SpectralSpeakerEngine:
    """Plano B sem modelo: forma média do espectro (log-mel, centrada), sua variação, e estatísticas do
    tom. Funciona para separar poucas vozes bem diferentes; o sherpa-onnx é muito melhor."""

    N_MELS = 40

    def __init__(self, threshold: float = 0.90) -> None:
        self.name = "espectral"
        self.dim = 2 * self.N_MELS + 4
        self.threshold = threshold
        self._fb: np.ndarray | None = None

    def embed(self, audio: np.ndarray, sr: int) -> np.ndarray | None:
        x = np.asarray(audio, dtype=np.float32).reshape(-1)
        if sr != WORK_SR:
            x = _resample(x, sr, WORK_SR)
        if x.size < WORK_SR * 0.5:
            return None
        x = x - float(np.mean(x))
        frames = _frames(x, WORK_SR)
        if frames.shape[0] < 10:
            return None
        n_fft = frames.shape[1]
        if self._fb is None or self._fb.shape[1] != n_fft // 2 + 1:
            self._fb = _mel_filterbank(WORK_SR, n_fft, self.N_MELS)
        spec = np.abs(np.fft.rfft(frames * np.hanning(n_fft), axis=1)) ** 2
        energy = spec.sum(axis=1) + 1e-9
        db = 10 * np.log10(energy)
        floor = float(np.percentile(db, 10))
        speech = db > max(floor + 10.0, -110.0)
        if speech.sum() < 8:
            return None
        mels = np.log(spec[speech] @ self._fb.T + 1e-8)
        mean = mels.mean(axis=0)
        mean = mean - mean.mean()  # forma espectral, não o volume
        std = mels.std(axis=0)
        std = std - std.mean()
        f0, conf = _f0_batch(frames[speech], WORK_SR)
        voiced = (conf > 0.55) & (f0 > 60) & (f0 < 450)
        if voiced.sum() >= 3:
            st = 12.0 * np.log2(f0[voiced] / 100.0)
            pitch = np.array([st.mean() / 12.0, st.std() / 6.0], dtype=np.float32)
        else:
            pitch = np.zeros(2, dtype=np.float32)
        freqs = np.fft.rfftfreq(n_fft, 1.0 / WORK_SR)
        centroid = (spec[speech] * freqs).sum(axis=1) / energy[speech]
        cent = np.array([np.log(centroid.mean() / 1000.0 + 1e-6), np.log(centroid.std() / 1000.0 + 1e-6) / 4.0], dtype=np.float32)
        vec = np.concatenate([mean / (np.linalg.norm(mean) or 1.0) * 1.0, std / (np.linalg.norm(std) or 1.0) * 0.6, pitch * 0.8, cent * 0.4]).astype(np.float32)
        norm = float(np.linalg.norm(vec))
        return vec / norm if norm > 0 else None


def build_speaker_engine(settings: Settings) -> tuple[SpeakerEngine | None, str]:
    """Escolhe o motor conforme ROBO_VOICE_ID_BACKEND e o que está instalado."""
    if not settings.voice_id_enabled or settings.voice_id_backend == "off":
        return None, "reconhecimento de voz desligado"
    backend = settings.voice_id_backend
    thr = settings.voice_id_threshold
    if backend in ("auto", "sherpa"):
        try:
            import sherpa_onnx  # noqa: F401

            if Path(settings.voice_id_model).exists():
                eng = SherpaSpeakerEngine(settings.voice_id_model, threshold=thr if thr is not None else 0.55)
                return eng, f"voz de quem fala: {eng.name} ({eng.dim}-d, limiar {eng.threshold:.2f})"
            if backend == "sherpa":
                return None, f"modelo de voz ausente em {settings.voice_id_model} (./scripts/setup_sim.sh baixa) — reconhecimento de voz desligado"
            note = f"modelo {Path(settings.voice_id_model).name} ausente (./scripts/setup_sim.sh baixa); "
        except ImportError:
            if backend == "sherpa":
                return None, "sherpa-onnx não instalado (pip install sherpa-onnx) — reconhecimento de voz desligado"
            note = "sherpa-onnx não instalado (pip install -e '.[voice]'); "
    else:
        note = ""
    eng = SpectralSpeakerEngine(threshold=thr if thr is not None else 0.90)
    return eng, f"{note}voz de quem fala: impressão espectral (plano B, limiar {eng.threshold:.2f})"


# ----------------------------------------------------------------------------- identificação
@dataclass
class VoiceMatch:
    decision: str  # conhecido | incerto | desconhecido | sem_amostras | curto
    entity_id: int | None = None
    name: str | None = None
    score: float = 0.0
    second: float = 0.0
    speech_s: float = 0.0
    candidates: list[tuple[int, float]] = field(default_factory=list)
    enrolled_for: str | None = None  # nome de quem recebeu a amostra deste turno (associação/reforço)
    changed_speaker: bool = False
    suspicion: str | None = None  # "imitacao" quando os sentidos concluíram que é a pessoa da câmera com voz disfarçada
    outcome: str | None = None  # o que o turno concluiu além da decisão: "continua" | "palpite" | "nao_conferida" | "fora_da_camera"

    def to_dict(self) -> dict:
        return {"decision": self.decision, "entity_id": self.entity_id, "name": self.name, "score": round(self.score, 3), "second": round(self.second, 3),
                "speech_s": round(self.speech_s, 2), "enrolled_for": self.enrolled_for, "changed_speaker": self.changed_speaker, "suspicion": self.suspicion,
                "outcome": self.outcome}

    def describe(self) -> str:
        if self.suspicion == "imitacao":
            return "voz disfarçada: é quem está na câmera fazendo outra voz"
        if self.outcome == "fora_da_camera":
            return "a voz não é de quem a câmera mostra: outra pessoa, fora do quadro"
        if self.decision == "conhecido":
            return f"voz de {self.name} ({self.score:.2f})"
        if self.decision == "incerto":
            keeps = ": continua valendo quem já vinha falando" if self.outcome == "continua" else ", sem certeza"
            return f"voz parecida com {self.name} ({self.score:.2f}){keeps}"
        if self.decision == "desconhecido":
            return f"voz desconhecida (melhor: {self.name} {self.score:.2f})" if self.name else "voz desconhecida"
        if self.decision == "sem_amostras":
            return "nenhuma voz cadastrada ainda"
        if self.outcome == "continua":
            return f"fala curta: continua {self.name}" if self.name else "fala curta: continua quem já vinha falando"
        if self.outcome == "palpite":
            return f"fala curta, parecida com a voz de {self.name} ({self.score:.2f}), sem certeza"
        return "fala curta demais para reconhecer" + (": não deu para conferir quem fala" if self.outcome == "nao_conferida" else "")


class VoiceIdentifier:
    """Reconhece, apresenta e associa vozes. Chamado no fim de cada turno de fala (thread do agente)."""

    MARGIN = 0.05  # vantagem mínima sobre o segundo colocado para dar "conhecido"
    UNKNOWN_GAP = 0.12  # abaixo de (limiar - gap) a voz é claramente de outra pessoa
    COHERENT_GAP = 0.10  # amostra "pela câmera" abaixo de (limiar - gap) da voz que a pessoa apresentou não conta
    NOT_SET = "voz (não conferida)"  # a fala não deu para conferir (curta ou sem áudio) e ninguém vinha falando
    GUESS = "voz (incerto)"  # parece a voz de alguém, sem certeza
    OFF_CAMERA = "voz (fora da câmera)"  # a voz não é de quem a câmera mostra

    def __init__(self, agent: "Agent", engine: SpeakerEngine, settings: Settings) -> None:
        self.agent, self.engine, self.s = agent, engine, settings
        self.last: VoiceMatch | None = None
        self.log: list[str] = []

    @property
    def threshold(self) -> float:
        return float(self.engine.threshold)

    def embed(self, audio: np.ndarray, sr: int) -> tuple[np.ndarray | None, float]:
        secs = speech_seconds(audio, sr)
        if secs < self.s.voice_id_min_speech_s:
            return None, secs
        try:
            return self.engine.embed(audio, sr), secs
        except Exception as exc:  # noqa: BLE001 - o motor nunca derruba a conversa
            self.log.append(f"embedding de voz falhou: {exc}")
            return None, secs

    def suspects(self) -> dict[int, int]:
        """Amostras associadas pela câmera que não se parecem com a voz que a própria pessoa apresentou: {id da amostra: pessoa}.

        A associação automática guarda a voz do turno para quem a câmera mostra sozinho — e erra quando quem fala está fora
        do quadro (outra pessoa, a TV). Essas amostras ficam fora da comparação; senão a voz de outra pessoa passa pela do dono.
        """
        by: dict[int, tuple[list[np.ndarray], list[tuple[int, np.ndarray]]]] = {}
        for vid, eid, source, emb in self.agent.store.voice_samples(self.engine.name):
            anchors, camera = by.setdefault(eid, ([], []))
            if source == "camera":
                camera.append((vid, emb))
            else:
                anchors.append(emb)
        out: dict[int, int] = {}
        for eid, (anchors, camera) in by.items():
            if len(anchors) < 2 or not camera:
                continue
            centroid = np.mean(np.stack(anchors), axis=0)
            centroid /= float(np.linalg.norm(centroid)) or 1.0
            for vid, emb in camera:
                if emb.shape == centroid.shape and float(emb @ centroid) < self.threshold - self.COHERENT_GAP:
                    out[vid] = eid
        return out

    def trusted_samples(self, entity_id: int | None) -> int:
        """Amostras da pessoa que contam na comparação (as suspeitas ficam de fora)."""
        if entity_id is None:
            return 0
        return self.agent.store.count_voices(entity_id) - sum(1 for eid in self.suspects().values() if eid == entity_id)

    def match(self, emb: np.ndarray, speech_s: float = 0.0) -> VoiceMatch:
        store = self.agent.store
        cands = store.match_voice(emb, engine=self.engine.name, top=10, skip=set(self.suspects()))
        if not cands:
            return VoiceMatch("sem_amostras", speech_s=speech_s)
        best_id, best = cands[0]
        second = cands[1][1] if len(cands) > 1 else -1.0
        ent = store.get_entity(best_id)
        name = ent.name if ent else None
        thr = self.threshold
        if best >= thr and (best - second) >= self.MARGIN:
            decision = "conhecido"
        elif best < thr - self.UNKNOWN_GAP:
            decision = "desconhecido"
        else:
            decision = "incerto"
        return VoiceMatch(decision, entity_id=best_id, name=name, score=best, second=max(second, 0.0), speech_s=speech_s, candidates=cands)

    def assess(self, audio: np.ndarray, sr: int) -> tuple[VoiceMatch, np.ndarray | None]:
        """A voz do turno comparada com as conhecidas. O embedding só volta quando a fala dá para reconhecer e aprender.

        Fala curta (entre voice_id_short_speech_s e voice_id_min_speech_s): a impressão é ruidosa demais para decidir quem é
        — a mesma pessoa pontua de 0,3 a 0,55. Volta "curto" com o melhor palpite, que só serve para confirmar quem já vinha falando.
        """
        secs = speech_seconds(audio, sr)
        if secs < min(self.s.voice_id_short_speech_s, self.s.voice_id_min_speech_s):
            return VoiceMatch("curto", speech_s=secs), None
        try:
            emb = self.engine.embed(audio, sr)
        except Exception as exc:  # noqa: BLE001 - o motor nunca derruba a conversa
            self.log.append(f"embedding de voz falhou: {exc}")
            emb = None
        if emb is None:
            return VoiceMatch("curto", speech_s=secs), None
        m = self.match(emb, secs)
        if secs < self.s.voice_id_min_speech_s:
            m.decision = "curto"
            return m, None
        return m, emb

    def identify(self, audio: np.ndarray, sr: int) -> VoiceMatch:
        return self.assess(audio, sr)[0]

    # ------------------------------------------------------------- cadastro
    def enroll(self, entity: Entity, audio: np.ndarray | None = None, sr: int = WORK_SR, *, embedding: np.ndarray | None = None,
               source: str = "apresentacao") -> int | None:
        """Guarda a voz como amostra da pessoa (apresentação, câmera ou painel). Retorna o total de amostras."""
        if entity.id is None:
            return None
        if embedding is None:
            if audio is None:
                return None
            embedding, _ = self.embed(audio, sr)
            if embedding is None:
                return None
        store = self.agent.store
        if source == "camera":  # a câmera diz quem está na frente, não quem fala: a amostra precisa parecer a voz que a pessoa apresentou
            anchors = [emb for _, eid, src, emb in store.voice_samples(self.engine.name) if eid == entity.id and src != "camera"]
            if len(anchors) >= 2:
                centroid = np.mean(np.stack(anchors), axis=0)
                centroid /= float(np.linalg.norm(centroid)) or 1.0
                if embedding.shape == centroid.shape and float(embedding @ centroid) < self.threshold - self.COHERENT_GAP:
                    self.log.append(f"voz não guardada para {entity.name}: não parece a voz que {entity.name} apresentou")
                    return None
        # evita amostras repetidas do mesmo turno e limita o total (as suspeitas e as da câmera/reforço saem primeiro)
        for _, eid, old in store.list_voices(self.engine.name):
            if eid == entity.id and float(old @ embedding) > 0.995:
                return store.count_voices(entity.id)
        while store.count_voices(entity.id) >= self.s.voice_id_max_samples:
            suspect = next((vid for vid, eid in self.suspects().items() if eid == entity.id), None)
            if suspect is not None and store.delete_voice(suspect):
                continue
            if not (store.delete_oldest_voice(entity.id, "camera") or store.delete_oldest_voice(entity.id, "reforco") or store.delete_oldest_voice(entity.id)):
                break
        store.add_voice(entity.id, embedding, engine=self.engine.name, source=source, duration_s=None)
        n = store.count_voices(entity.id)
        self.log.append(f"voz de {entity.name}: {n} amostra(s) ({source})")
        return n

    def forget(self, entity: Entity) -> int:
        return self.agent.store.delete_voices(entity.id) if entity.id is not None else 0

    # ------------------------------------------------------------- por turno
    def _recent(self, entity_id: int | None = None) -> Entity | None:
        """Quem a voz (ou a câmera, ou uma apresentação) confirmou há pouco neste canal — a conversa continua com essa pessoa."""
        vs = self.agent.voice_speaker
        if vs is None or vs.entity is None or vs.via.startswith("aparelho") or not vs.fresh(self.s.voice_id_carry_s):
            return None
        return vs.entity if entity_id is None or vs.entity.id == entity_id else None

    def unverified_turn(self, m: VoiceMatch | None = None) -> VoiceMatch:
        """Uma fala que não deu para conferir (curta demais, ou o áudio não chegou): não vale presumir que é o dono.

        Continua valendo quem vinha falando há pouco — se a fala curta não destoa da voz dessa pessoa. Sem isso, o robô fica
        sabendo que não sabe (a câmera ainda resolve, se mostrar uma pessoa conhecida sozinha).
        """
        m = m or VoiceMatch("curto")
        agent = self.agent
        if agent.store.count_voices() == 0:  # ninguém apresentou a voz ainda: não há com o que conferir
            return m
        heard = bool(m.candidates)  # deu para tirar uma impressão (ruidosa) da fala
        recent = self._recent()
        if recent is not None and (not heard or (m.entity_id == recent.id and m.score >= self.threshold - self.UNKNOWN_GAP)):
            m.outcome, m.name = "continua", recent.name
            return m
        if heard and m.entity_id is not None and m.score >= self.threshold and (m.score - m.second) >= self.MARGIN:
            guess = agent.store.get_entity(m.entity_id)
            if guess is not None:
                m.outcome = "palpite"
                agent.set_voice_speaker(None, m.score, unknown=True, via=self.GUESS, guess=guess)
                return m
        m.outcome = "nao_conferida"
        agent.set_voice_speaker(None, m.score if heard else None, unknown=True, via=self.NOT_SET)
        return m

    def observe_turn(self, audio: np.ndarray, sr: int, camera_known: list[Entity] | None = None, camera_unknown: int = 0) -> VoiceMatch:
        """Fim de um turno de fala: reconhece a voz, define quem está falando e aprende quando dá.

        camera_known: pessoas reconhecidas pela câmera agora; camera_unknown: rostos desconhecidos agora.
        """
        camera_known = [e for e in (camera_known or []) if e is not None and e.id is not None]
        agent = self.agent
        m, emb = self.assess(audio, sr)
        before = agent.speaker.id if not agent.speaker_is_unknown else None

        def done() -> VoiceMatch:
            after = agent.speaker.id if not agent.speaker_is_unknown else None
            m.changed_speaker = before != after
            self.last = m
            return m

        if emb is None:  # curta demais para reconhecer
            self.unverified_turn(m)
            return done()
        # sentidos: a voz bate com quem a câmera mostra sozinho? (imitação / voz disfarçada)
        alone = len(camera_known) == 1 and camera_unknown == 0
        who = camera_known[0] if alone else None
        score_seen = dict(m.candidates).get(who.id) if who is not None else None
        samples_seen = self.trusted_samples(who.id) if who is not None else 0
        if who is not None and score_seen is None and samples_seen:
            score_seen = 0.0
        senses = getattr(agent, "senses", None)
        if senses is not None:
            inc = senses.on_voice_turn(m, camera_known, camera_unknown, score_for_seen=score_seen, samples_for_seen=samples_seen, threshold=self.threshold)
            if inc is not None and inc.kind == "imitacao":
                m.suspicion = "imitacao"
                agent.set_voice_speaker(who, score_seen, via="câmera (voz disfarçada)")
                return done()
        if m.decision == "conhecido" and m.entity_id is not None:
            ent = agent.store.get_entity(m.entity_id)
            if ent is not None:
                agent.set_voice_speaker(ent, m.score)
                # reforço: reconhecimento muito confiante vira amostra nova (até o limite)
                if m.score >= self.threshold + 0.1 and agent.store.count_voices(ent.id) < self.s.voice_id_max_samples:  # type: ignore[arg-type]
                    self.enroll(ent, embedding=emb, source="reforco")
                    m.enrolled_for = ent.name
            return done()
        conflict = m.decision == "incerto" and m.entity_id is not None and alone and m.entity_id != camera_known[0].id and m.score >= self.threshold - 0.05
        # a pessoa da câmera tem voz conhecida e esta claramente não é a dela (nem imitação: a boca está parada): fala outra pessoa, fora do quadro
        not_theirs = who is not None and samples_seen >= 3 and score_seen is not None and score_seen < self.threshold - 0.1
        if not_theirs:
            m.outcome = "fora_da_camera"
            agent.set_voice_speaker(None, m.score, unknown=True, via=self.OFF_CAMERA)
        elif self.s.voice_id_auto_enroll and alone and not conflict:
            # a câmera diz quem é: a voz deste turno passa a ser dessa pessoa (associação sem apresentação).
            # Só enquanto a voz dela ainda é pouco conhecida ou quando esta bate com a que ela apresentou (ver `enroll`).
            if self.enroll(who, embedding=emb, source="camera") is not None:
                m.enrolled_for = who.name
            agent.set_voice_speaker(who, None, via="câmera")
        elif m.decision == "desconhecido" or (m.decision == "sem_amostras" and not camera_known):
            agent.set_voice_speaker(None, m.score, unknown=m.decision == "desconhecido")
        elif m.decision == "incerto" and m.entity_id is not None and not camera_known:
            if self._recent(m.entity_id) is not None:  # no meio da conversa com essa pessoa: uma fala duvidosa não troca quem fala
                m.outcome = "continua"
            else:  # parece a voz de alguém, sem certeza e sem câmera para confirmar: é um palpite, não um fato
                ent = agent.store.get_entity(m.entity_id)
                if ent is not None:
                    m.outcome = "palpite"
                    agent.set_voice_speaker(None, m.score, unknown=True, via=self.GUESS, guess=ent)
        return done()
