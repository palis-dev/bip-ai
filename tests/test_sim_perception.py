import numpy as np
import pytest

from brain.sim.perception import Face, Perception

cv2 = pytest.importorskip("cv2")


def _vec(seed: int, dim: int = 128) -> np.ndarray:
    v = np.random.RandomState(seed).randn(dim).astype(np.float32)
    return v / np.linalg.norm(v)


class StubEngine:
    """Devolve as detecções programadas, quadro a quadro."""

    recognizes = True

    def __init__(self, script: list[list[Face]]) -> None:
        self.script = script
        self.i = 0

    def detect(self, frame):
        faces = self.script[min(self.i, len(self.script) - 1)]
        self.i += 1
        return [Face(box=f.box, score=f.score, embedding=f.embedding) for f in faces]


def _face(seed: int, size: int = 100) -> Face:
    return Face(box=(10, 10, size, size), score=0.95, embedding=_vec(seed))


def test_faces_table_match_and_delete(store):
    e = store.upsert_entity("Antônio", relation="pai")
    store.add_face(e.id, _vec(1))
    store.add_face(e.id, _vec(1) * 0.9 + _vec(7) * 0.1)
    assert store.count_faces(e.id) == 2
    hit = store.match_face(_vec(1))
    assert hit and hit[0] == e.id and hit[1] > 0.99
    assert store.match_face(_vec(99)) is None
    assert store.delete_faces(e.id) == 2 and store.count_faces() == 0


def test_identify_known_and_unknown(store):
    e = store.upsert_entity("Antônio", relation="pai")
    store.add_face(e.id, _vec(1))
    p = Perception(StubEngine([]), match_threshold=0.363)
    assert p.reload_faces(store) == 1
    assert p.identify(_vec(1))[:2] == (e.id, "Antônio")
    eid, name, sim = p.identify(_vec(2))
    assert eid is None and name is None and sim < 0.363


def test_events_debounce_cooldown_and_leave(store):
    e = store.upsert_entity("Antônio", relation="pai")
    store.add_face(e.id, _vec(1))
    known, unknown = _face(1), _face(5, size=60)
    script = [[known]] * 3 + [[]] + [[known, unknown]] * 5 + [[]] * 30 + [[known]] * 5
    p = Perception(StubEngine(script), match_threshold=0.363, debounce_frames=4, absence_frames=10, cooldown_s=1000)
    p.reload_faces(store)
    frame = np.zeros((480, 640, 3), dtype=np.uint8)
    log = []
    t = 0.0
    for _ in range(len(script)):
        for ev in p.step(frame, now=t):
            log.append((ev.kind, ev.name, round(t)))
        t += 0.1
    kinds = [(k, n) for k, n, _ in log]
    # chegou após 4 quadros (tolerando 1 quadro perdido), desconhecido também; depois saíram;
    # Antônio voltou dentro do cooldown -> fica presente mas sem novo evento "chegou"
    assert kinds == [("chegou", "Antônio"), ("chegou", None), ("saiu", "Antônio"), ("saiu", None)]
    assert p.present() == [(e.id, "Antônio")]


def test_cooldown_expires_and_largest_face(store):
    e = store.upsert_entity("Ana", relation="mãe")
    store.add_face(e.id, _vec(3))
    big, small = _face(3, size=120), _face(8, size=40)
    script = [[big]] * 4 + [[]] * 6 + [[small, big]] * 4
    p = Perception(StubEngine(script), debounce_frames=4, absence_frames=5, cooldown_s=1.0)
    p.reload_faces(store)
    frame = np.zeros((480, 640, 3), dtype=np.uint8)
    events = []
    for i in range(len(script)):
        events += [ev.kind + ":" + str(ev.name) for ev in p.step(frame, now=i * 0.5)]
    assert events == ["chegou:Ana", "saiu:Ana", "chegou:Ana", "chegou:None"]
    emb = p.largest_face_embedding()
    assert emb is not None and float(emb @ _vec(3)) > 0.99
    p.forget_tracks()
    assert p.present() == []
