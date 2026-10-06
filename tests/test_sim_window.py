import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")

from brain.sim.camera import FakeCamera, to_jpeg_b64  # noqa: E402
from brain.sim.face_window import STYLE, FaceRenderer, FaceState  # noqa: E402
from brain.sim.perception import Face  # noqa: E402
from brain.core.persona import EMOTIONS  # noqa: E402


def test_every_emotion_renders():
    r = FaceRenderer("Bip", seed=1)
    frame = FakeCamera().read()
    faces = [Face(box=(100, 80, 120, 140), score=0.9, entity_id=1, name="Antônio"), Face(box=(300, 90, 90, 100), score=0.8)]
    assert set(EMOTIONS) <= set(STYLE)
    for emo in EMOTIONS:
        img = r.render(FaceState(emotion=emo, subtitle="Olá, é ótimo te ver! Ação, coração, pão.", present=["Antônio (pai)"]), frame, faces, now=100.0)
        assert img.shape == (540, 960, 3) and img.dtype == np.uint8
        assert img.std() > 10  # desenhou alguma coisa


def test_modes_blink_and_scale():
    r = FaceRenderer("Bip", seed=2)
    idle = r.render(FaceState(emotion="feliz"), None, None, now=10.0)
    r.blink_until = 10.5
    blink = r.render(FaceState(emotion="feliz"), None, None, now=10.1)
    r.blink_until = 0.0
    thinking = r.render(FaceState(emotion="feliz", mode="thinking"), None, None, now=10.2)
    listening = r.render(FaceState(emotion="feliz", mode="listening", level=0.8), None, None, now=10.2)
    speaking = r.render(FaceState(emotion="feliz", mode="speaking", subtitle="Oi!", caption="Leo: oi"), None, None, now=10.2)
    for other in (blink, thinking, listening, speaking):
        assert not np.array_equal(idle, other)
    demo = FaceRenderer("Bip", seed=2, scale=1.5).render(FaceState(emotion="feliz", debug=False, show_camera=False, hint="q: sair"), None, None, now=10.0)
    assert demo.shape == (810, 1440, 3)


def test_jpeg_encoding_downscales():
    frame = np.zeros((960, 1280, 3), dtype=np.uint8)
    b64 = to_jpeg_b64(frame, max_side=320)
    import base64

    data = base64.b64decode(b64)
    img = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    assert img.shape[:2] == (240, 320)
