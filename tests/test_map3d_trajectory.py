"""As curvas do percurso medidas no vídeo (brain/map3d/trajectory.py) — com casas e vídeos SINTÉTICOS.

Uma câmera virtual anda e vira dentro de um cômodo-caixa de paredes texturizadas (com rodapé, azulejos e quadros: linhas
horizontais e verticais como numa casa de verdade); cada quadro é desenhado por traçado de raios. O percurso é conhecido,
então dá para conferir as viradas medidas, a deriva e o contrato que a montagem recebe; e, com o ffmpeg, o gancho do serviço
(analise/trajetoria.json na análise e na remontagem sem custo).
"""

from __future__ import annotations

import json
import math
import shutil
import subprocess
import threading
from pathlib import Path

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")

from brain.map3d import trajectory as traj  # noqa: E402

FFMPEG = shutil.which("ffmpeg")


# =============================================================================== a casa sintética
def _texture(seed: int, ppm: int = 64, size: int = 512) -> np.ndarray:
    """Textura que se repete a cada `size` px (`ppm` px por metro): manchas em várias escalas (o fluxo óptico se agarra nelas)
    e linhas de azulejo a cada 1 m (as retas horizontais e verticais da casa)."""
    rng = np.random.default_rng(seed)
    tex = np.zeros((size, size), np.float32)
    for sigma, amp in ((1.2, 40.0), (4.0, 50.0), (12.0, 60.0)):
        noise = rng.standard_normal((size, size)).astype(np.float32)
        pad = int(4 * sigma) + 1  # borrado periódico: a textura continua sem emenda
        noise = cv2.GaussianBlur(np.pad(noise, pad, mode="wrap"), (0, 0), sigma)[pad:-pad, pad:-pad]
        tex += amp * noise / (noise.std() + 1e-6)
    tex = 128.0 + tex
    for k in range(0, size, ppm):
        tex[k:k + 3, :] = 25.0
        tex[:, k:k + 3] = 25.0
    for _ in range(6):  # "quadros" na parede: retângulos alinhados
        x0, y0 = rng.integers(0, size - 80, 2)
        w, h = rng.integers(30, 80, 2)
        cv2.rectangle(tex, (int(x0), int(y0)), (int(x0 + w), int(y0 + h)), float(rng.integers(200, 250)), 2)
    return np.clip(tex, 0, 255).astype(np.uint8)


class Box:
    """Um cômodo-caixa: x em [−hx, hx], z em [−hz, hz], y para BAIXO (piso em y = +eye, teto em y = −(alto − eye))."""

    def __init__(self, hx: float = 5.0, hz: float = 5.0, eye: float = 1.5, height: float = 2.7, ppm: int = 64) -> None:
        self.hx, self.hz, self.eye, self.top = hx, hz, eye, height - eye
        self.ppm = ppm
        self.tex = _texture(1, ppm)

    def render(self, k: np.ndarray, size: tuple[int, int], r_wc: np.ndarray, c: np.ndarray) -> np.ndarray:
        w, h = size
        u, v = np.meshgrid(np.arange(w, dtype=np.float64) + 0.5, np.arange(h, dtype=np.float64) + 0.5)
        rays = np.stack([u, v, np.ones_like(u)], axis=-1) @ np.linalg.inv(k).T @ r_wc.T
        best = np.full(u.shape, np.inf)
        mapx = np.zeros(u.shape, np.float32)
        mapy = np.zeros(u.shape, np.float32)
        planes = ((0, self.hx, (2, 1), 0.0), (0, -self.hx, (2, 1), 97.0), (2, self.hz, (0, 1), 211.0), (2, -self.hz, (0, 1), 331.0),
                  (1, self.eye, (0, 2), 53.0), (1, -self.top, (0, 2), 157.0))
        for axis, value, (ia, ib), off in planes:
            d = rays[..., axis]
            with np.errstate(divide="ignore", invalid="ignore"):
                t = (value - c[axis]) / d
            hit = (t > 1e-6) & (t < best)
            best = np.where(hit, t, best)
            pa = c[ia] + t * rays[..., ia]
            pb = c[ib] + t * rays[..., ib]
            mapx = np.where(hit, (pa * self.ppm + off).astype(np.float32), mapx)
            mapy = np.where(hit, (pb * self.ppm + off * 0.5).astype(np.float32), mapy)
        return cv2.remap(self.tex, mapx, mapy, cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP)


def _rot(yaw: float, pitch: float = 0.0, roll: float = 0.0) -> np.ndarray:
    """Câmera → mundo (y para baixo): rumo horário visto de cima (0 = +z, 90 = +x); arfagem negativa = olhando para baixo."""
    a, p, r = math.radians(yaw), math.radians(-pitch), math.radians(roll)
    ry = np.array([[math.cos(a), 0, math.sin(a)], [0, 1, 0], [-math.sin(a), 0, math.cos(a)]])
    rx = np.array([[1, 0, 0], [0, math.cos(p), math.sin(p)], [0, -math.sin(p), math.cos(p)]])
    rz = np.array([[math.cos(r), -math.sin(r), 0], [math.sin(r), math.cos(r), 0], [0, 0, 1]])
    return ry @ rx @ rz


def _ease(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return x * x * (3.0 - 2.0 * x)


def route(legs: list[tuple[str, float, float]], fps: float, *, pitch: float = -12.0, shake: float = 0.6, seed: int = 5,
          start: tuple[float, float] = (0.0, 0.0)) -> list[tuple[float, float, np.ndarray, float]]:
    """O percurso: pernas ("anda", metros, segundos) ou ("vira", graus, segundos). → [(t, rumo, posição, arfagem)] por quadro.
    `shake`: tremor de mão (graus) na arfagem e na rolagem."""
    rng = np.random.default_rng(seed)
    out = []
    t, yaw, pos = 0.0, 0.0, np.array([start[0], 0.0, start[1]])
    for kind, amount, secs in legs:
        n = max(1, int(round(secs * fps)))
        y0, p0 = yaw, pos.copy()
        for i in range(n):
            s = _ease((i + 1) / n)
            if kind == "vira":
                yaw = y0 + amount * s
            elif kind == "anda":
                fwd = np.array([math.sin(math.radians(yaw)), 0.0, math.cos(math.radians(yaw))])
                pos = p0 + fwd * amount * ((i + 1) / n)
            out.append((t, yaw, pos.copy(), pitch + shake * float(rng.standard_normal())))
            t += 1.0 / fps
    return out


def frames_of(box: Box, poses, k: np.ndarray, size: tuple[int, int], *, shake_roll: float = 0.6, seed: int = 9):
    rng = np.random.default_rng(seed)
    for t, yaw, pos, pitch in poses:
        yield t, box.render(k, size, _rot(yaw, pitch, shake_roll * float(rng.standard_normal())), pos)


SIZE = (320, 180)
FPS = 15.0
K_TRUE = traj.camera_matrix(*SIZE, 30.0)  # a câmera "de verdade" do vídeo sintético


def _at(data: dict, t: float) -> float:
    ts = np.asarray(data["t"])
    return float(np.asarray(data["rumo"])[int(np.argmin(np.abs(ts - t)))])


def _wrap(a: float) -> float:
    return (a + 180.0) % 360.0 - 180.0


# =============================================================================== a medida
def test_pure_rotation_turns_are_measured():
    """Parado, virando: +90, −90, +180 — cada virada medida com erro pequeno, sem a deriva se acumular."""
    box = Box()
    poses = route([("vira", 0, 1.0), ("vira", 90, 1.5), ("vira", 0, 1.0), ("vira", -90, 1.5), ("vira", 0, 1.0), ("vira", 180, 2.0), ("vira", 0, 1.0)], FPS)
    data = traj.measure_frames(frames_of(box, poses, K_TRUE, SIZE), K_TRUE, fps=FPS, calibrate=False)
    marks = [0.5, 3.2, 5.5, 8.6]
    got = [_at(data, t) for t in marks]
    want = [0, 90, 0, 180]
    for g, w_ in zip(got, want):
        assert abs(_wrap(g - w_)) < 4.0, (got, want)
    assert data["perdas"] <= 2 and data["grade"] is not None


def test_walk_and_turn_with_wrong_focal_is_calibrated():
    """Andando e virando (olhando um pouco para baixo, com tremor): a focal dos "metadados" está 20% errada e é recalibrada
    pelas viradas; as viradas de ±90° saem com erro pequeno e o caminho tem o formato certo."""
    box = Box(hx=4.0, hz=4.5)
    poses = route([("anda", 0, 0.6), ("anda", 2.5, 3.0), ("vira", 90, 1.6), ("anda", 2.0, 2.5), ("vira", -90, 1.6), ("anda", 2.0, 2.5),
                   ("vira", -90, 1.6), ("vira", 0, 0.8)], FPS, start=(-1.0, -3.0))
    k_meta = K_TRUE.copy()
    k_meta[0, 0] = k_meta[1, 1] = K_TRUE[0, 0] / 1.2  # como no iPhone: a focal da foto, não a do vídeo estabilizado
    data = traj.measure_frames(frames_of(box, poses, K_TRUE, SIZE), k_meta, fps=FPS)
    assert abs(data["foco_fator"] - 1.2) < 0.06, data["foco_fator"]
    ts = [p[0] for p in poses]
    truth = [p[1] for p in poses]
    err = [abs(_wrap(_at(data, t) - y)) for t, y in zip(ts, truth)]
    assert max(err) < 6.0, max(err)
    # andou: a pessoa avançou 2,5 "para a frente", 2 à direita, 2 para a frente
    x, z = np.asarray(data["x"]), np.asarray(data["z"])
    walked = np.asarray(data["andando"])
    assert walked[: int(0.5 * FPS)].max() < 0.5 and walked[int(1.5 * FPS): int(3 * FPS)].mean() > 0.6
    leg1 = np.array([x[int(3.4 * FPS)] - x[0], z[int(3.4 * FPS)] - z[0]])
    leg2 = np.array([x[int(7.6 * FPS)] - x[int(5.0 * FPS)], z[int(7.6 * FPS)] - z[int(5.0 * FPS)]])
    assert math.degrees(math.atan2(leg1[0], leg1[1])) == pytest.approx(0.0, abs=15.0)
    assert math.degrees(math.atan2(leg2[0], leg2[1])) == pytest.approx(90.0, abs=15.0)


def test_drift_is_held_by_the_house_grid():
    """Um vídeo longo de idas e voltas (16 viradas de 90°, sempre para o mesmo lado, girando 4 voltas inteiras): a soma das
    rotações deriva, a grade da casa a segura — o rumo no fim continua certo."""
    box = Box()
    legs = [("vira", 0, 0.5)]
    for _ in range(16):
        legs += [("vira", 90, 1.0), ("vira", 0, 0.6)]
    poses = route(legs, FPS, shake=1.0)
    data = traj.measure_frames(frames_of(box, poses, K_TRUE, SIZE), K_TRUE, fps=FPS, calibrate=False)
    end = _at(data, poses[-1][0])
    assert abs(_wrap(end - 1440.0)) < 5.0, end
    assert data["rumo"][-1] == pytest.approx(1440.0, abs=5.0)  # desenrolado: as quatro voltas inteiras


# =============================================================================== o contrato
def _fake_measure(turns: list[tuple[float, float]], *, seconds: float = 20.0, fps: float = 10.0, grid: float | None = 3.0) -> dict:
    """Uma medida pronta: rumo que vira `graus` no instante `t`, andando o tempo todo para onde olha."""
    ts = np.arange(0.0, seconds, 1.0 / fps)
    yaw = np.zeros(len(ts)) + (grid or 0.0)
    for t, deg in turns:
        yaw += deg * np.clip((ts - t) / 0.8, 0.0, 1.0)
    x = np.cumsum(np.sin(np.radians(yaw)) / fps)
    z = np.cumsum(np.cos(np.radians(yaw)) / fps)
    n = len(ts)
    return {"versao": 1, "fonte": "video", "fps": fps, "t": ts.tolist(), "rumo": yaw.tolist(), "deriva": [0.0] * n, "arfagem": [0.0] * n,
            "x": x.tolist(), "z": z.tolist(), "andando": [1.0] * n, "ok": [True] * n, "trava": [1.0] * n, "grade": grid, "perdas": 0}


OUTLINE = {"comodos": [
    {"id": "sala", "trechos": [[0.0, 5.0], [15.0, 20.0]], "entrada": {"de": "rua"}},
    {"id": "corredor", "trechos": [[5.0, 10.0]], "entrada": {"de": "sala"}},
    {"id": "quarto", "trechos": [[10.0, 15.0]], "entrada": {"de": "corredor"}},
    {"id": "varanda", "trechos": [], "entrada": {"de": "sala"}},
], "percurso": ["sala", "corredor", "quarto", "sala"]}


def test_contract_from_measure_and_outline():
    data = _fake_measure([(4.0, 90.0), (9.0, -90.0), (14.0, 180.0)], grid=0.0)  # vira logo antes de passar para o outro cômodo
    out = traj.for_outline(data, OUTLINE)
    assert out["versao"] == 1 and out["fonte"] == "video" and out["escala_m"] == traj.WALK_MPS
    assert set(out["comodos"]) == {"sala", "corredor", "quarto"}  # a varanda não foi percorrida: sem rumo
    sala, corredor, quarto = (out["comodos"][k] for k in ("sala", "corredor", "quarto"))
    assert sala["rumo"] == pytest.approx(0.0, abs=0.5) and sala["entrada"] == [0.0, 0.0]  # o primeiro: norte e origem
    # virou à direita: leste (o rumo de antes da passagem também conta, com peso menor — o trecho do roteiro é aproximado)
    assert corredor["rumo"] == pytest.approx(90.0, abs=12.0)
    assert quarto["rumo"] == pytest.approx(0.0, abs=12.0)
    # posição: a câmera andou para o norte (−Z) e virou para leste antes da porta do corredor (5 s); × 0,8 m/s
    i = int(np.argmin(np.abs(np.asarray(data["t"]) - 5.0)))
    want = [(data["x"][i] - data["x"][0]) * traj.WALK_MPS, -(data["z"][i] - data["z"][0]) * traj.WALK_MPS]
    assert corredor["entrada"] == pytest.approx(want, abs=0.02)
    assert corredor["entrada"][1] == pytest.approx(-4.5 * traj.WALK_MPS, abs=0.3)
    assert all(0.0 <= r["confianca"] <= 1.0 for r in out["comodos"].values())
    turns = [(v["de"], v["para"], v["graus"]) for v in out["viradas"]]
    assert [(a, b) for a, b, _g in turns] == [("sala", "corredor"), ("corredor", "quarto"), ("quarto", "sala")]
    assert [g for *_x, g in turns][:2] == [pytest.approx(90.0, abs=6.0), pytest.approx(-90.0, abs=6.0)]
    assert abs(turns[2][2]) == pytest.approx(180.0, abs=6.0)
    assert len(out["caminho"]) <= traj.MAX_POINTS and all(len(p) == 4 for p in out["caminho"])
    json.dumps(out)


def test_contract_turns_signed_and_grid_north():
    """As viradas com sinal (+ = à direita) na passagem; o norte da planta é a direção da grade mais perto do rumo inicial —
    a grade está a 3° do começo, então o primeiro cômodo sai com rumo −3 (e não 0) e os outros caem em múltiplos de 90."""
    data = _fake_measure([(4.0, 90.0), (9.0, -90.0), (14.0, 180.0)], grid=3.0)
    data["rumo"] = (np.asarray(data["rumo"]) - 3.0).tolist()  # a câmera começou 3° à esquerda da grade
    out = traj.for_outline(data, OUTLINE)
    assert out["comodos"]["sala"]["rumo"] == pytest.approx(-3.0, abs=1.5)  # (o andar, que não girou junto no teste, vota de leve)
    assert out["comodos"]["corredor"]["rumo"] == pytest.approx(87.0, abs=12.0)
    by = {(v["de"], v["para"]): v["graus"] for v in out["viradas"]}
    assert by[("sala", "corredor")] == pytest.approx(90.0, abs=8.0)
    assert by[("corredor", "quarto")] == pytest.approx(-90.0, abs=8.0)
    assert abs(by[("quarto", "sala")]) == pytest.approx(180.0, abs=8.0)
    nogrid = traj.for_outline({**data, "grade": None}, OUTLINE)
    assert nogrid["comodos"]["sala"]["rumo"] == pytest.approx(0.0, abs=1.5)  # sem grade: o rumo de entrada do primeiro é o norte


def test_contract_entry_from_where_the_sketch_says():
    """Cômodo com vários trechos: o rumo é o do trecho em que se entra vindo de onde o croqui diz (entrada.de)."""
    data = _fake_measure([(4.0, 90.0), (9.0, 90.0), (14.0, 90.0)])
    outline = {"comodos": [{"id": "a", "trechos": [[0, 5], [10, 15]], "entrada": {"de": "rua"}},
                           {"id": "b", "trechos": [[5, 10], [15, 20]], "entrada": {"de": "a"}}]}
    out = traj.for_outline(data, outline)
    assert out["comodos"]["b"]["t"] == 5.0
    outline["comodos"][1]["entrada"]["de"] = "nada"
    assert traj.for_outline(data, outline)["comodos"]["b"]["t"] == 5.0  # sem bater: o primeiro trecho


def test_arriving_upstairs_heads_where_the_last_flight_went():
    """Quem chega a um pavimento de cima pela escada "entra" olhando para onde o último lance subia — o roteiro marca o cômodo de
    cima quando ele aparece, às vezes já no meio da virada para uma porta: o rumo vem do fim da subida, não do começo do trecho."""
    data = _fake_measure([(5.5, -90.0), (10.5, 90.0)], grid=0.0)  # na escada vira à esquerda (o L); lá em cima, logo vira à direita
    outline = {"pavimentos": [{"id": "terreo"}, {"id": "cima"}], "comodos": [
        {"id": "sala", "pavimento": "terreo", "trechos": [[0.0, 4.0]], "entrada": {"de": "rua"}},
        {"id": "escada", "pavimento": "terreo", "trechos": [[4.0, 10.6]], "entrada": {"de": "sala", "como": "escada"}},
        {"id": "corredor", "pavimento": "cima", "trechos": [[10.6, 20.0]], "entrada": {"de": "escada", "como": "escada"}}]}
    out = traj.for_outline(data, outline)
    assert out["comodos"]["corredor"]["rumo"] == pytest.approx(-90.0, abs=10.0)  # o último lance, não a virada lá em cima (0°)
    assert out["comodos"]["corredor"]["confianca"] >= 0.5
    assert out["comodos"]["escada"]["rumo"] == pytest.approx(0.0, abs=10.0)  # a escada do mesmo pavimento: entra como sempre
    turn = next(v for v in out["viradas"] if v["para"] == "corredor")
    assert turn["entre_entradas"] == pytest.approx(-90.0, abs=12.0)


def test_camera_tags_from_quicktime_meta(tmp_path):
    """A focal equivalente de 35 mm e a lente nos metadados do QuickTime (moov/meta: keys + ilst), que o ffprobe não mostra."""
    def box(kind: bytes, body: bytes) -> bytes:
        return (8 + len(body)).to_bytes(4, "big") + kind + body

    keys = [b"com.apple.quicktime.camera.lens_model", b"com.apple.quicktime.camera.focal_length.35mm_equivalent"]
    keys_body = b"\0\0\0\0" + len(keys).to_bytes(4, "big") + b"".join((8 + len(k)).to_bytes(4, "big") + b"mdta" + k for k in keys)
    items = [(1, 1, b"Lente de teste 6mm"), (2, 1, b"28")]
    ilst = b"".join(box(i.to_bytes(4, "big"), box(b"data", t.to_bytes(4, "big") + b"\0\0\0\0" + v)) for i, t, v in items)
    meta = box(b"meta", box(b"hdlr", b"\0" * 25) + box(b"keys", keys_body) + box(b"ilst", ilst))
    path = tmp_path / "v.mov"
    path.write_bytes(box(b"ftyp", b"qt  \0\0\0\0") + box(b"mdat", b"\0" * 64) + box(b"moov", box(b"mvhd", b"\0" * 100) + meta))
    assert traj.camera_tags(path) == {"lens": "Lente de teste 6mm", "focal35": 28.0}
    (tmp_path / "x.mov").write_bytes(b"lixo" * 10)
    assert traj.camera_tags(tmp_path / "x.mov") == {}
    k = traj.camera_matrix(640, 360, 26.0)
    assert k[0, 0] == pytest.approx(26.0 / math.hypot(36, 24) * math.hypot(640, 360)) and k[0, 2] == 320 and k[1, 2] == 180


# =============================================================================== o vídeo de verdade (ffmpeg) e o serviço
def _write_video(path: Path, frames, size: tuple[int, int], fps: float) -> Path:
    enc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18"] if b"libx264" in subprocess.run(
        [FFMPEG, "-hide_banner", "-encoders"], capture_output=True).stdout else ["-c:v", "mpeg4", "-q:v", "2"]
    proc = subprocess.Popen([FFMPEG, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{size[0]}x{size[1]}", "-r", f"{fps:g}",
                             "-i", "-", *enc, "-pix_fmt", "yuv420p", str(path)], stdin=subprocess.PIPE)
    for _t, img in frames:
        proc.stdin.write(np.ascontiguousarray(img).tobytes())
    proc.stdin.close()
    assert proc.wait(60) == 0
    return path


VIDEO_SIZE = (480, 270)
K_VIDEO = traj.camera_matrix(*VIDEO_SIZE, traj.FOCAL_35)  # sem metadados, a medida usa a focal padrão: o vídeo é feito com ela


@pytest.fixture(scope="module")
def walk_video(tmp_path_factory) -> Path:
    if not FFMPEG:
        pytest.skip("precisa do ffmpeg (brew install ffmpeg)")
    box = Box(hx=6.0, hz=6.0)
    poses = route([("anda", 0, 0.5), ("anda", 2.0, 2.5), ("vira", 90, 1.5), ("anda", 2.0, 2.5), ("vira", -90, 1.5), ("anda", 1.5, 2.0)], 30.0)
    return _write_video(tmp_path_factory.mktemp("traj") / "passeio.mp4", frames_of(box, poses, K_VIDEO, VIDEO_SIZE), VIDEO_SIZE, 30.0)


def test_measure_reads_the_video(walk_video):
    data = traj.measure(walk_video, width=320)
    assert data["leitura"] == [320, 180] and data["foco_35mm"] is None and data["duracao"] == pytest.approx(10.5, abs=0.2)
    assert _at(data, 1.0) == pytest.approx(0.0, abs=4.0)
    assert _at(data, 5.0) == pytest.approx(90.0, abs=5.0)
    assert _at(data, 10.0) == pytest.approx(0.0, abs=5.0)
    outline = {"comodos": [{"id": "sala", "trechos": [[0, 4.6]]}, {"id": "corredor", "trechos": [[4.6, 8.6]], "entrada": {"de": "sala"}},
                           {"id": "quarto", "trechos": [[8.6, 10.5]], "entrada": {"de": "corredor"}}]}
    out = traj.for_outline(data, outline)
    assert out["comodos"]["corredor"]["rumo"] == pytest.approx(90.0, abs=8.0)
    assert out["comodos"]["quarto"]["rumo"] == pytest.approx(0.0, abs=8.0)
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(traj.Cancelled):
        traj.measure(walk_video, width=320, cancel=cancel)


def test_measure_fails_cleanly_on_a_broken_file(tmp_path):
    if not FFMPEG:
        pytest.skip("precisa do ffmpeg (brew install ffmpeg)")
    bad = tmp_path / "quebrado.mp4"
    bad.write_bytes(b"isto nao e um video " * 100)
    with pytest.raises(traj.MapError):
        traj.measure(bad)


# =============================================================================== o gancho do serviço
ROTEIRO = {"nome": "Casa sintética", "resumo": "Três cômodos em fila.", "pavimentos": [{"id": "terreo", "nome": "Térreo"}],
           "percurso": ["sala", "corredor", "quarto"],
           "comodos": [{"id": "sala", "nome": "Sala", "tipo": "sala", "pavimento": "terreo", "trechos": [[0.0, 4.6]], "entrada": {"de": "rua", "como": "porta"}},
                       {"id": "corredor", "nome": "Corredor", "tipo": "corredor", "pavimento": "terreo", "trechos": [[4.6, 8.6]],
                        "entrada": {"de": "sala", "como": "vao"}},
                       {"id": "quarto", "nome": "Quarto", "tipo": "quarto", "pavimento": "terreo", "trechos": [[8.6, 10.5]],
                        "entrada": {"de": "corredor", "como": "porta"}}]}


def _croqui(room: dict, to: str | None) -> dict:
    doors = [{"tipo": "porta", "parede": "entrada", "posicao": 0.5, "largura": 0.8, "leva_a": room["entrada"]["de"], "e_entrada": True}]
    if to:
        doors.append({"tipo": "porta", "parede": "fundo", "posicao": 0.5, "largura": 0.8, "leva_a": to})
    return {**room, "largura": 3.0, "profundidade": 3.0, "pe_direito": 2.6, "aberturas": doors, "moveis": [], "confianca": 0.8}


def _remount_house(settings, tmp_path, video: Path | None):
    from brain.map3d.service import MapService

    def no_model(_settings):
        raise AssertionError("a remontagem chamou o modelo")

    settings.map3d_stt = "off"
    svc = MapService(settings, tmp_path / "casa3d", vision_factory=no_model)
    mid = svc.create_blank("Casa sintética")["id"]
    folder = svc.root / mid
    (folder / "analise").mkdir()
    (folder / "analise" / "roteiro.json").write_text(json.dumps(ROTEIRO, ensure_ascii=False), encoding="utf-8")
    nxt = {"sala": "corredor", "corredor": "quarto", "quarto": None}
    for room in ROTEIRO["comodos"]:
        (folder / "analise" / f"comodo-{room['id']}.json").write_text(json.dumps(_croqui(room, nxt[room["id"]]), ensure_ascii=False), encoding="utf-8")
    if video is not None:
        shutil.copyfile(video, folder / "video.mp4")
        meta = json.loads((folder / "meta.json").read_text())
        meta["video"] = {"file": "video.mp4", "name": "passeio.mp4", "size": (folder / "video.mp4").stat().st_size}
        (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return svc, mid, folder


@pytest.fixture
def assembled(monkeypatch):
    """O que a montagem recebeu (o roteiro com ou sem "trajetoria")."""
    from brain.map3d import layout

    got: list[dict] = []
    real = layout.assemble

    def spy(sketch):
        got.append(sketch)
        return real(sketch)

    monkeypatch.setattr(layout, "assemble", spy)
    return got


def test_remount_measures_once_and_passes_the_trajectory(settings, tmp_path, walk_video, assembled, monkeypatch):
    svc, mid, folder = _remount_house(settings, tmp_path, walk_video)
    svc.analyze(mid, redo="montagem")
    job = svc.wait(180)
    assert job["status"] == "pronto", job
    saved = json.loads((folder / "analise" / "trajetoria.json").read_text())
    assert saved["fonte"] == "video" and len(saved["t"]) > 100
    texts = [e["text"] for e in job["log"]]
    assert any(t.startswith("curvas do percurso medidas") for t in texts)
    traj_in = assembled[-1]["trajetoria"]
    assert traj_in["comodos"]["corredor"]["rumo"] == pytest.approx(90.0, abs=10.0)
    assert traj_in["comodos"]["quarto"]["rumo"] == pytest.approx(0.0, abs=10.0)
    # de novo: a medida guardada vale, o vídeo não é lido outra vez
    monkeypatch.setattr(traj, "compute", lambda *a, **k: (_ for _ in ()).throw(AssertionError("mediu de novo")))
    svc.analyze(mid, redo="montagem")
    assert svc.wait(60)["status"] == "pronto" and assembled[-1]["trajetoria"]["comodos"]["corredor"]["rumo"] == traj_in["comodos"]["corredor"]["rumo"]
    # uma medida estragada não derruba a montagem: segue sem ela
    (folder / "analise" / "trajetoria.json").write_text(json.dumps({"versao": 1, "t": []}), encoding="utf-8")
    svc.analyze(mid, redo="montagem")
    assert svc.wait(60)["status"] == "pronto" and "trajetoria" not in assembled[-1]


def test_remount_without_video_or_with_a_broken_one_goes_on(settings, tmp_path, assembled):
    svc, mid, folder = _remount_house(settings, tmp_path, None)
    svc.analyze(mid, redo="montagem")
    assert svc.wait(60)["status"] == "pronto" and "trajetoria" not in assembled[-1]
    assert not (folder / "analise" / "trajetoria.json").exists()
    bad = tmp_path / "quebrado.mp4"
    bad.write_bytes(b"isto nao e um video " * 100)
    svc2, mid2, folder2 = _remount_house(settings, tmp_path / "b", bad)
    svc2.analyze(mid2, redo="montagem")
    job = svc2.wait(60)
    assert job["status"] == "pronto", job
    assert any("não consegui medir as curvas do percurso" in e["text"] for e in job["log"])
    assert not (folder2 / "analise" / "trajetoria.json").exists() and "trajetoria" not in assembled[-1]


def test_cancel_stops_the_measuring(settings, tmp_path, monkeypatch):
    svc, mid, folder = _remount_house(settings, tmp_path, None)
    (folder / "video.mp4").write_bytes(b"\0" * 2048)
    meta = json.loads((folder / "meta.json").read_text())
    meta["video"] = {"file": "video.mp4", "name": "passeio.mp4", "size": 2048}
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    started = threading.Event()

    def slow(path, outline=None, *, cancel=None, progress=None, **kw):
        started.set()
        assert cancel is not None and cancel.wait(10), "o serviço não passou o Cancelar"
        raise traj.Cancelled("análise cancelada")

    monkeypatch.setattr(traj, "compute", slow)
    svc.analyze(mid, redo="montagem")
    assert started.wait(10)
    assert svc.cancel()
    job = svc.wait(30)
    assert job["status"] == "cancelado" and not (folder / "analise" / "trajetoria.json").exists()
    assert svc.get(mid)["meta"]["status"] == "pronto"  # a planta de antes continua


def test_analysis_stage_measures_and_survives_redo(settings, tmp_path, walk_video, assembled):
    """A análise inteira (modelo de mentira, narração desligada): o estágio "trajetoria" depois dos quadros grava a medida;
    refazer a parte do modelo apaga analise/ mas guarda as curvas."""
    from brain.map3d.analyst import OUTLINE_SYSTEM
    from brain.map3d.service import STAGES, MapService
    from brain.map3d.vision import FakeVision

    def answer(system, parts):
        if system == OUTLINE_SYSTEM:
            return json.loads(json.dumps(ROTEIRO))
        head = parts[0]["text"]
        room = next(r for r in ROTEIRO["comodos"] if f"`{r['id']}`" in head)
        nxt = {"sala": "corredor", "corredor": "quarto", "quarto": None}[room["id"]]
        return {k: v for k, v in _croqui(room, nxt).items() if k not in ("id", "trechos", "entrada", "pavimento")}

    settings.map3d_stt = "off"
    svc = MapService(settings, tmp_path / "casa3d", vision_factory=lambda _s: FakeVision(script=[answer] * 50))
    meta = svc.import_video(walk_video, name="Casa sintética")
    job = svc.wait(240)
    assert job["status"] == "pronto", job
    assert [s["key"] for s in job["stages"]] == [k for k, _l, _w in STAGES] and "trajetoria" in [k for k, _l, _w in STAGES]
    folder = svc.root / meta["id"]
    saved = (folder / "analise" / "trajetoria.json").read_bytes()
    assert "trajetoria" in assembled[-1] and set(assembled[-1]["trajetoria"]["comodos"]) == {"sala", "corredor", "quarto"}
    svc.analyze(meta["id"], redo="modelo")
    job = svc.wait(240)
    assert job["status"] == "pronto", job
    assert (folder / "analise" / "trajetoria.json").read_bytes() == saved  # não mediu de novo, e o "refazer" não apagou
    assert any(e["text"] == "curvas do percurso já medidas no vídeo" for e in job["log"])


def test_a_jump_of_the_drift_correction_starts_a_new_stretch():
    """Depois de um bom tempo sem a grade da casa, a correção da deriva salta (25–45° em poucos segundos) quando ela volta — e pode
    ter travado 90° ao lado: os cômodos de depois ficam num trecho novo (`segmento`), em que o rumo não se compara com os de antes.
    O rastreio perdido por mais de 1 s entre duas entradas também corta. Sem salto, um trecho só."""
    data = _fake_measure([(5.0, 90.0), (10.0, -90.0)])
    calm = traj.for_outline(data, OUTLINE)["comodos"]
    assert {k: v["segmento"] for k, v in calm.items()} == {"sala": 0, "corredor": 0, "quarto": 0}
    ts = np.asarray(data["t"])
    data["deriva"] = np.where(ts > 8.0, -(traj.SLIP_DEG + 15.0), 0.0).tolist()  # a grade voltou entre a entrada no corredor e a no quarto
    got = traj.for_outline(data, OUTLINE)["comodos"]
    assert {k: v["segmento"] for k, v in got.items()} == {"sala": 0, "corredor": 0, "quarto": 1}
    data = _fake_measure([(5.0, 90.0), (10.0, -90.0)])
    data["ok"] = [not (6.5 <= t <= 8.0) for t in ts]  # 1,5 s sem rastreio dentro do corredor
    assert {k: v["segmento"] for k, v in traj.for_outline(data, OUTLINE)["comodos"].items()} == {"sala": 0, "corredor": 0, "quarto": 1}
