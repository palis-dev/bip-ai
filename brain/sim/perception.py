"""Percepção por eventos: quem está na frente do robô.

- Detecção: YuNet (OpenCV, ~230 KB ONNX), rápido o bastante para rodar o tempo todo até no Pi.
- Reconhecimento: SFace (OpenCV, ~37 MB ONNX) gera um vetor de 128 dims por rosto; comparamos
  por cosseno com os rostos cadastrados (tabela `faces`, um ou mais vetores por pessoa).
- Eventos: "chegou" (após N quadros seguidos, com cooldown por pessoa) e "saiu" (após M quadros
  sem ver). Rostos desconhecidos viram um único "alguém desconhecido".

O modelo de linguagem só é acionado pelos eventos (ou pelo /olhar) — nunca por quadro.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import numpy as np

try:
    import cv2
except ImportError:  # pragma: no cover
    cv2 = None  # type: ignore[assignment]

from brain.memory.store import MemoryStore

UNKNOWN = "desconhecido"


@dataclass
class Face:
    box: tuple[int, int, int, int]  # x, y, w, h
    score: float
    embedding: np.ndarray | None = None
    entity_id: int | None = None
    name: str | None = None
    similarity: float = 0.0

    @property
    def key(self) -> str:
        return f"e{self.entity_id}" if self.entity_id is not None else UNKNOWN

    @property
    def label(self) -> str:
        return self.name or "?"


@dataclass
class PerceptionEvent:
    kind: str  # "chegou" | "saiu"
    key: str
    entity_id: int | None
    name: str | None
    ts: float
    face: Face | None = None

    @property
    def who(self) -> str:
        return self.name or "alguém que eu não conheço"


class FaceEngineProtocol(Protocol):
    recognizes: bool

    def detect(self, frame: np.ndarray) -> list[Face]: ...


class FaceEngine:
    """YuNet + SFace do OpenCV. Sem o modelo do YuNet não há detecção; sem o SFace, só detecção."""

    def __init__(self, det_model: str | Path, rec_model: str | Path | None, score_threshold: float = 0.8) -> None:
        if cv2 is None:
            raise RuntimeError("opencv não instalado: pip install -e '.[sim]'")
        det_model, rec_model = Path(det_model), (Path(rec_model) if rec_model else None)
        try:  # silencia avisos do grafo do OpenCV 5 ("Targets are not supported...")
            cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
        except AttributeError:
            pass
        if not det_model.exists():
            raise FileNotFoundError(f"modelo YuNet não encontrado em {det_model} (rode scripts/setup_sim.sh)")
        self.detector = cv2.FaceDetectorYN.create(str(det_model), "", (320, 320), score_threshold, 0.3, 50)
        self.recognizer = None
        if rec_model and rec_model.exists():
            self.recognizer = cv2.FaceRecognizerSF.create(str(rec_model), "")
        self._size: tuple[int, int] | None = None

    @property
    def recognizes(self) -> bool:
        return self.recognizer is not None

    def detect(self, frame: np.ndarray) -> list[Face]:
        h, w = frame.shape[:2]
        if self._size != (w, h):
            self.detector.setInputSize((w, h))
            self._size = (w, h)
        _, rows = self.detector.detect(frame)
        faces: list[Face] = []
        if rows is None:
            return faces
        for row in rows:
            x, y, bw, bh = (int(v) for v in row[:4])
            face = Face(box=(max(0, x), max(0, y), bw, bh), score=float(row[-1]))
            if self.recognizer is not None:
                aligned = self.recognizer.alignCrop(frame, row)
                feat = self.recognizer.feature(aligned).reshape(-1).astype(np.float32)
                face.embedding = feat / (float(np.linalg.norm(feat)) or 1.0)
            faces.append(face)
        faces.sort(key=lambda f: -(f.box[2] * f.box[3]))
        return faces


@dataclass
class _Track:
    key: str
    entity_id: int | None
    name: str | None
    seen: int = 0
    missing: int = 0
    present: bool = False
    last_event: float | None = None
    first_seen: float = 0.0


@dataclass
class KnownFace:
    entity_id: int
    name: str
    vec: np.ndarray


class Perception:
    def __init__(
        self,
        engine: FaceEngineProtocol,
        *,
        match_threshold: float = 0.363,
        debounce_frames: int = 4,
        absence_frames: int = 25,
        cooldown_s: float = 300.0,
    ) -> None:
        self.engine = engine
        self.match_threshold = match_threshold
        self.debounce = debounce_frames
        self.absence = absence_frames
        self.cooldown = cooldown_s
        self.known: list[KnownFace] = []
        self.tracks: dict[str, _Track] = {}
        self._lock = threading.Lock()
        self._last_faces: list[Face] = []
        self._last_frame: np.ndarray | None = None

    # ---------------------------------------------------------- cadastro
    def reload_faces(self, store: MemoryStore) -> int:
        names = {e.id: e.name for e in store.list_entities()}
        known = [KnownFace(eid, names.get(eid, f"#{eid}"), vec) for _, eid, vec in store.list_faces() if eid in names]
        with self._lock:
            self.known = known
        return len(known)

    def identify(self, embedding: np.ndarray) -> tuple[int | None, str | None, float]:
        with self._lock:
            known = list(self.known)
        if not known:
            return None, None, 0.0
        mat = np.stack([k.vec for k in known])
        sims = mat @ embedding
        i = int(np.argmax(sims))
        if sims[i] >= self.match_threshold:
            return known[i].entity_id, known[i].name, float(sims[i])
        return None, None, float(sims[i])

    # ----------------------------------------------------------- quadro
    def update_frame(self, frame: np.ndarray) -> None:
        """Guarda o quadro mais recente (para /olhar) sem rodar a detecção."""
        with self._lock:
            self._last_frame = frame

    def step(self, frame: np.ndarray, now: float | None = None) -> list[PerceptionEvent]:
        now = time.time() if now is None else now
        faces = sorted(self.engine.detect(frame), key=lambda f: -(f.box[2] * f.box[3]))  # maior primeiro
        for f in faces:
            if f.embedding is not None:
                f.entity_id, f.name, f.similarity = self.identify(f.embedding)
        with self._lock:
            self._last_faces = faces
            self._last_frame = frame

        events: list[PerceptionEvent] = []
        seen_keys = {f.key for f in faces}
        with self._lock:
            for f in faces:
                tr = self.tracks.get(f.key)
                if tr is None:
                    tr = self.tracks[f.key] = _Track(key=f.key, entity_id=f.entity_id, name=f.name, first_seen=now)
                tr.seen += 1
                tr.missing = 0
                if not tr.present and tr.seen >= self.debounce:
                    tr.present = True
                    tr.first_seen = now
                    if tr.last_event is None or now - tr.last_event >= self.cooldown:
                        tr.last_event = now
                        events.append(PerceptionEvent("chegou", tr.key, tr.entity_id, tr.name, now, face=f))
            for key, tr in list(self.tracks.items()):
                if key in seen_keys:
                    continue
                tr.missing += 1
                if tr.missing > 2:  # tolera falhas de detecção de 1-2 quadros sem zerar a contagem
                    tr.seen = 0
                if tr.present and tr.missing >= self.absence:
                    tr.present = False
                    events.append(PerceptionEvent("saiu", key, tr.entity_id, tr.name, now))
        return events

    # ----------------------------------------------------------- estado
    def present(self) -> list[tuple[int | None, str | None]]:
        """Quem está na frente agora: [(entity_id ou None, nome ou None)]."""
        with self._lock:
            return [(t.entity_id, t.name) for t in self.tracks.values() if t.present]

    def snapshot(self) -> tuple[np.ndarray | None, list[Face]]:
        with self._lock:
            frame = None if self._last_frame is None else self._last_frame.copy()
            return frame, list(self._last_faces)

    def largest_face_embedding(self, prefer_unknown: bool = False) -> np.ndarray | None:
        """Embedding do maior rosto visível; com prefer_unknown, o maior rosto ainda não identificado."""
        _, faces = self.snapshot()
        with_emb = [f for f in faces if f.embedding is not None]  # já vêm do maior para o menor
        if prefer_unknown:
            unknown = [f for f in with_emb if f.entity_id is None]
            if unknown:
                return unknown[0].embedding
        return with_emb[0].embedding if with_emb else None

    def adopt_identity(self, entity_id: int, name: str) -> bool:
        """Quem estava como 'desconhecido' acabou de dizer quem é: renomeia o rastro no lugar, sem
        gerar um novo evento 'chegou' (ele já está presente). Retorna True se havia um desconhecido."""
        with self._lock:
            tr = self.tracks.pop(UNKNOWN, None)
            key = f"e{entity_id}"
            if tr is None:
                return False
            tr.key, tr.entity_id, tr.name = key, entity_id, name
            tr.last_event = time.time()
            self.tracks[key] = tr
            for f in self._last_faces:
                if f.entity_id is None:
                    f.entity_id, f.name = entity_id, name
                    break
            return True

    def forget_tracks(self) -> None:
        with self._lock:
            self.tracks.clear()


class NullEngine:
    """Sem modelos: não detecta nada. O simulador continua com câmera + /olhar."""

    recognizes = False

    def detect(self, frame: np.ndarray) -> list[Face]:
        return []


def build_engine(det_model: Path, rec_model: Path, score_threshold: float) -> tuple[FaceEngineProtocol, str]:
    if cv2 is None:
        return NullEngine(), "opencv não instalado — percepção desligada"
    if not Path(det_model).exists():
        return NullEngine(), f"modelo YuNet ausente em {det_model} — rode scripts/setup_sim.sh (percepção desligada)"
    engine = FaceEngine(det_model, rec_model, score_threshold)
    if not engine.recognizes:
        return engine, f"SFace ausente em {rec_model} — detecta rostos, mas não reconhece quem é"
    return engine, "percepção: YuNet + SFace"
