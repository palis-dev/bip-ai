"""Os olhos do Bip em casa: a câmera do notebook e/ou a câmera de um aparelho que "empresta os olhos".

O laço de percepção do simulador lê daqui como de qualquer câmera (`FrameSource`). Um aparelho que está mandando
quadros (ex.: o iPad no suporte da sala) tem prioridade enquanto manda; se ele parar por alguns segundos, volta a
câmera do notebook (se houver).
"""

from __future__ import annotations

import threading
import time

import numpy as np

try:
    import cv2
except ImportError:  # pragma: no cover
    cv2 = None  # type: ignore[assignment]

REMOTE_FRESH_S = 3.0
MAX_JPEG_BYTES = 600_000


def decode_jpeg(data: bytes, max_side: int = 960) -> np.ndarray:
    """JPEG de um aparelho → quadro BGR (reduzido: o reconhecimento de rosto e o modelo de visão não precisam de mais)."""
    if cv2 is None:
        raise RuntimeError("opencv não instalado")
    if not data or len(data) > MAX_JPEG_BYTES:
        raise ValueError("imagem vazia ou grande demais")
    frame = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    if frame is None or frame.size == 0:
        raise ValueError("não consegui ler a imagem")
    h, w = frame.shape[:2]
    if max(h, w) > max_side:
        k = max_side / max(h, w)
        frame = cv2.resize(frame, (int(w * k), int(h * k)), interpolation=cv2.INTER_AREA)
    return frame


class EyesHub:
    name = "olhos"

    def __init__(self, local=None) -> None:
        self.local = local  # FrameSource da câmera do notebook (ou None)
        self._lock = threading.Lock()
        self._remote: np.ndarray | None = None
        self._remote_at = 0.0
        self._remote_seq = 0
        self._read_seq = 0
        self.remote_device: str | None = None
        self.remote_name: str | None = None
        self.frames_in = 0

    @property
    def source(self) -> str:
        if self.remote_active:
            return f"aparelho:{self.remote_name or self.remote_device}"
        return "notebook" if self.local is not None else "nenhuma"

    @property
    def remote_active(self) -> bool:
        return self._remote is not None and time.time() - self._remote_at < REMOTE_FRESH_S

    def push_jpeg(self, data: bytes, *, device_id: str, device_name: str | None = None) -> tuple[int, int]:
        frame = decode_jpeg(data)
        self.push(frame, device_id=device_id, device_name=device_name)
        return frame.shape[1], frame.shape[0]

    def push(self, frame: np.ndarray, *, device_id: str, device_name: str | None = None) -> None:
        with self._lock:
            self._remote = frame
            self._remote_at = time.time()
            self._remote_seq += 1
            self.remote_device, self.remote_name = device_id, device_name
            self.frames_in += 1

    def stop_remote(self, device_id: str) -> None:
        with self._lock:
            if self.remote_device == device_id:
                self._remote = None
                self.remote_device = self.remote_name = None

    def read(self) -> np.ndarray | None:
        with self._lock:
            fresh = self._remote is not None and time.time() - self._remote_at < REMOTE_FRESH_S
            if fresh:
                if self._remote_seq == self._read_seq:
                    frame = None  # nada novo do aparelho: o laço segue com o último quadro já processado
                else:
                    self._read_seq = self._remote_seq
                    frame = self._remote
                local = None
            else:
                frame, local = None, self.local
        if fresh:
            if frame is None:
                time.sleep(0.02)
            return frame
        if local is not None:
            return local.read()
        time.sleep(0.03)
        return None

    def close(self) -> None:
        if self.local is not None:
            try:
                self.local.close()
            except Exception:  # noqa: BLE001
                pass

    def to_dict(self) -> dict:
        return {"source": self.source, "remote_active": self.remote_active, "remote_device": self.remote_device,
                "remote_name": self.remote_name, "local": self.local is not None, "frames_in": self.frames_in}
