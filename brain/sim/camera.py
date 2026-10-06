"""Fontes de quadros: a câmera real (OpenCV) ou uma câmera falsa para testes/demo.

No macOS o OpenCV usa AVFoundation; a primeira abertura dispara o pedido de permissão de câmera
para o app do terminal. Se nada abrir: `robo-sim --cameras` lista o que o OpenCV enxerga.
"""

from __future__ import annotations

import base64
import sys
import time
from pathlib import Path
from typing import Protocol

import numpy as np

try:
    import cv2
except ImportError:  # pragma: no cover - sem opencv instalado
    cv2 = None  # type: ignore[assignment]


class FrameSource(Protocol):
    name: str

    def read(self) -> np.ndarray | None: ...
    def close(self) -> None: ...


def _backend() -> int | None:
    if cv2 is None:
        return None
    if sys.platform == "darwin":
        return getattr(cv2, "CAP_AVFOUNDATION", None)
    if sys.platform.startswith("linux"):
        return getattr(cv2, "CAP_V4L2", None)
    return None


def _open(index: int, width: int, height: int, warmup_s: float = 3.0):
    """Abre e confirma que chegam quadros. Retorna (cap, frame) ou (None, motivo)."""
    backend = _backend()
    cap = cv2.VideoCapture(index, backend) if backend is not None else cv2.VideoCapture(index)
    if not cap.isOpened() and backend is not None:
        cap.release()
        cap = cv2.VideoCapture(index)  # tenta o backend padrão
    if not cap.isOpened():
        return None, "não abriu"
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
    t0 = time.time()
    good = 0
    while time.time() - t0 < warmup_s:
        ok, frame = cap.read()
        if ok and frame is not None and frame.size:
            good += 1
            # os primeiros quadros do AVFoundation às vezes vêm pretos; aceita quando estabiliza
            if good >= 3 or frame.mean() > 1.0:
                return cap, frame
        time.sleep(0.05)
    cap.release()
    return None, "abriu mas não entregou quadros (permissão de câmera negada? outro app usando a câmera?)"


class Camera:
    """Câmera via OpenCV. Tenta o índice pedido e, se falhar, os próximos."""

    def __init__(self, index: int = 0, width: int = 640, height: int = 480, try_others: bool = True) -> None:
        if cv2 is None:
            raise RuntimeError("opencv não instalado: pip install -e '.[sim]'")
        candidates = [index] + ([i for i in range(0, 4) if i != index] if try_others else [])
        errors: list[str] = []
        self.cap = None
        for i in candidates:
            cap, info = _open(i, width, height)
            if cap is not None:
                self.cap, self.index = cap, i
                h, w = info.shape[:2]
                self.name = f"câmera {i} ({w}x{h})"
                break
            errors.append(f"{i}: {info}")
        if self.cap is None:
            raise RuntimeError("nenhuma câmera: " + "; ".join(errors))

    def read(self) -> np.ndarray | None:
        ok, frame = self.cap.read()
        return frame if ok else None

    def close(self) -> None:
        self.cap.release()


class FakeCamera:
    """Devolve sempre a mesma imagem (arquivo) ou um quadro sintético. Para testes e --sem-camera."""

    def __init__(self, image: str | Path | None = None, size: tuple[int, int] = (640, 480), reason: str = "") -> None:
        self.size = size
        self.frame: np.ndarray | None = None
        if image is not None and cv2 is not None:
            self.frame = cv2.imread(str(image))
        self.t0 = time.time()
        self.name = f"imagem {Path(image).name}" if image else "câmera falsa" + (f" ({reason})" if reason else "")

    def read(self) -> np.ndarray | None:
        if self.frame is not None:
            return self.frame.copy()
        w, h = self.size
        frame = np.full((h, w, 3), 40, dtype=np.uint8)
        x = int((time.time() - self.t0) * 40) % w
        if cv2 is not None:
            cv2.circle(frame, (x, h // 2), 30, (90, 160, 230), -1)
        return frame

    def close(self) -> None:
        return None


def to_jpeg_b64(frame: np.ndarray, max_side: int = 640, quality: int = 80) -> str:
    """Reduz e codifica em JPEG base64 (sem o prefixo data:), para mandar ao modelo multimodal."""
    if cv2 is None:
        raise RuntimeError("opencv não instalado")
    h, w = frame.shape[:2]
    scale = max_side / max(h, w)
    if scale < 1.0:
        frame = cv2.resize(frame, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
    if not ok:
        raise RuntimeError("falha ao codificar JPEG")
    return base64.b64encode(buf.tobytes()).decode("ascii")


def open_camera(index: int, width: int, height: int, fake: bool = False, image: str | None = None) -> tuple[FrameSource, str]:
    """Retorna (fonte, mensagem). Nunca lança: sem câmera, cai na falsa e explica o porquê."""
    if image:
        return FakeCamera(image=image, size=(width, height)), f"usando imagem fixa {image}"
    if fake or cv2 is None:
        return FakeCamera(size=(width, height)), "câmera falsa (--sem-camera)" if fake else "opencv ausente — câmera falsa"
    try:
        cam = Camera(index, width, height)
        return cam, cam.name
    except RuntimeError as exc:
        reason = str(exc)
        hint = " · tente `robo-sim --cameras` e confira Ajustes > Privacidade e Segurança > Câmera" if sys.platform == "darwin" else ""
        return FakeCamera(size=(width, height), reason="sem câmera"), f"{reason}{hint}"


def list_cameras(max_index: int = 6) -> list[str]:
    """Sonda índices e descreve o que cada um entrega (para diagnóstico)."""
    if cv2 is None:
        return ["opencv não instalado"]
    out = []
    for i in range(max_index):
        cap, info = _open(i, 640, 480, warmup_s=1.5)
        if cap is None:
            out.append(f"câmera {i}: {info}")
        else:
            h, w = info.shape[:2]
            out.append(f"câmera {i}: OK {w}x{h}")
            cap.release()
    return out
