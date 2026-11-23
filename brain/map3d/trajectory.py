"""As curvas do percurso medidas no próprio vídeo: para onde a câmera olhava em cada momento (odometria visual local).

O modelo de visão escreve o croqui de cada cômodo "de quem entra", mas para onde cada cômodo fica virado ele só consegue
chutar a partir de imagens soltas — de uma análise para outra o pavimento inteiro girava 90°. Aqui o vídeo inteiro é lido em
baixa resolução e a rotação da câmera entre quadros seguidos é MEDIDA: pontos acompanhados por fluxo óptico, ajustados a uma
rotação pura (a pessoa vira parada), a uma matriz essencial (a pessoa anda) ou a uma homografia (de frente para uma parede),
com RANSAC. Somando as rotações sai o rumo da câmera ao longo do passeio; com os trechos de tempo do roteiro, o rumo de quem
entra em cada cômodo e as viradas de um cômodo para o outro. Tudo neste computador: sem rede e sem custo (ffmpeg + OpenCV).

A focal vem dos metadados do iPhone (equivalente de 35 mm), mas o vídeo estabilizado corta a imagem: ela é recalibrada pelas
viradas paradas (com a focal errada, uma câmera que só gira não se explica por rotação nenhuma). No vídeo de teste do dono,
a focal de verdade era 1,28× a dos metadados — sem isso, toda virada saía uns 25% maior.

A soma de rotações deriva. Três coisas a seguram:
- a gravidade: os batentes, quinas e pés de móvel são verticais e apontam todos para o mesmo ponto de fuga (detector de
  segmentos LSD) — ele corrige a inclinação (sem isso, a câmera olhando para baixo na escada contaminaria o rumo);
- a grade da casa: as linhas horizontais de paredes, rodapés e móveis seguem duas direções a 90° uma da outra; o rumo delas
  módulo 90° é uma medida absoluta da orientação;
- as voltas a um lugar já visto (o corredor, a sala): a rotação entre as duas vistas, medida direto pelos pontos ORB em comum.
A deriva é ajustada com um modelo do que ela pode fazer (cresce pouco com o quanto se gira, salta onde o rastreio se perdeu),
com descarte do que destoa. O que pode escapar: um erro de 90° inteiros numa virada rápida e borrada longe de qualquer volta
— por isso a confiança de cada cômodo cai com as perdas de rastreio por perto.

A distância andada não tem escala no vídeo (uma câmera só); o caminho sai em "segundos de caminhada" (o tempo em que a câmera
andava, pela paralaxe e pela direção coerente do movimento) e `escala_m` é a velocidade típica de quem anda filmando — uma
estimativa grosseira, usada só como restrição suave na montagem.

Referencial da saída (o da planta): X leste, Z sul; rumo 0 = norte (−Z), 90 = leste (+X), sentido horário visto de cima.
O norte da planta é a direção da grade da casa mais perto de para onde a câmera olhava ao entrar no primeiro cômodo do
percurso (sem linhas para achar a grade, é exatamente essa direção).
"""

from __future__ import annotations

import math
import struct
import subprocess
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

import numpy as np

from .errors import Cancelled, MapError

VERSION = 1
FPS = 15.0  # quadros por segundo lidos: numa virada rápida (180°/s) são 12° por quadro, o fluxo óptico ainda acompanha
WIDTH = 640  # largura da leitura (o 4K não traz rotação melhor, só custo)
FOCAL_35 = 26.0  # distância focal equivalente de 35 mm quando o vídeo não diz (a câmera principal dos celulares: 24–28 mm)
DIAG_35 = math.hypot(36.0, 24.0)
WALK_MPS = 0.8  # velocidade típica de quem anda filmando a casa (m/s): a escala do caminho, sem medida melhor
MAX_POINTS = 2000  # amostras do caminho na saída
LINES_EVERY = 3  # as linhas retas (gravidade e grade) a cada tantos quadros
KEY_EVERY = 8  # um quadro-chave (pontos ORB + miniatura) a cada tantos: é por eles que se reconhece um lugar já visitado
LOOP_GAP_S = 12.0  # só se procura o "mesmo lugar" entre momentos com pelo menos isto de distância
LOOP_PAIRS = 2500  # pares de quadros-chave conferidos no máximo (os mais parecidos): ~1 ms cada
LOOP_NOISE = 3.0  # ruído da rotação entre duas vistas do mesmo lugar (graus)
FOCAL_KEY = b"com.apple.quicktime.camera.focal_length.35mm_equivalent"
LENS_KEY = b"com.apple.quicktime.camera.lens_model"


class TrajectoryError(MapError):
    pass


def _cv2():
    try:
        import cv2

        return cv2
    except Exception:  # noqa: BLE001 - opcional (extra `sim`)
        return None


def available() -> str | None:
    """None se dá para medir aqui; senão, o que falta."""
    from .video import ffmpeg_path

    if _cv2() is None:
        return "falta o OpenCV para medir as curvas do percurso (pip install -e '.[sim]')"
    if not ffmpeg_path():
        return "falta o ffmpeg para medir as curvas do percurso (brew install ffmpeg)"
    return None


# ----------------------------------------------------------------------------- a câmera (metadados do QuickTime)
def _boxes(fh, start: int, end: int) -> Iterator[tuple[bytes, int, int]]:
    """As caixas MP4/QuickTime entre `start` e `end`: (tipo, início do conteúdo, fim)."""
    off = start
    while off + 8 <= end:
        fh.seek(off)
        head = fh.read(16)
        if len(head) < 8:
            return
        size, kind = struct.unpack(">I4s", head[:8])
        body = off + 8
        if size == 1 and len(head) >= 16:
            size, body = struct.unpack(">Q", head[8:16])[0], off + 16
        elif size == 0:
            size = end - off
        if size < 8 or off + size > end:
            return
        yield kind, body, off + size
        off += size


def camera_tags(path: Path) -> dict:
    """A distância focal equivalente de 35 mm e a lente gravadas pelo iPhone nos metadados (moov/meta: keys + ilst). O ffprobe
    não mostra essas chaves. {} se o arquivo não as tem (outro celular, vídeo editado)."""
    out: dict = {}
    try:
        with open(path, "rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            moov = next(((b, e) for k, b, e in _boxes(fh, 0, size) if k == b"moov"), None)
            if moov is None or moov[1] - moov[0] > 64 * 1024 * 1024:
                return out
            # o iPhone grava a lente no meta da trilha de vídeo (moov/trak/meta); o do filme (moov/meta) tem local, aparelho…
            metas: list[tuple[int, int]] = []
            for k, b, e in _boxes(fh, *moov):
                if k == b"meta":
                    metas.append((b, e))
                elif k in (b"udta", b"trak"):
                    for k2, b2, e2 in _boxes(fh, b, e):
                        if k2 == b"meta":
                            metas.append((b2, e2))
                        elif k2 == b"udta":
                            metas += [(b3, e3) for k3, b3, e3 in _boxes(fh, b2, e2) if k3 == b"meta"]
            for b, e in metas:
                fh.seek(b)
                if fh.read(4) != b"\0\0\0\0":  # o meta do QuickTime não tem versão; o do MP4 tem (4 bytes)
                    b -= 4
                keys: list[bytes] = []
                items: dict[int, bytes] = {}
                for k, cb, ce in _boxes(fh, b + 4, e):
                    if k == b"keys":
                        fh.seek(cb)
                        raw = fh.read(min(ce - cb, 1 << 16))
                        count = struct.unpack(">I", raw[4:8])[0]
                        pos = 8
                        for _ in range(count):
                            if pos + 8 > len(raw):
                                break
                            n = struct.unpack(">I", raw[pos:pos + 4])[0]
                            keys.append(raw[pos + 8:pos + n])
                            pos += max(8, n)
                    elif k == b"ilst":
                        for ik, ib, ie in _boxes(fh, cb, ce):
                            for dk, db, de in _boxes(fh, ib, ie):
                                if dk == b"data" and de - db <= 4096:
                                    fh.seek(db)
                                    items[struct.unpack(">I", ik)[0]] = fh.read(de - db)
                for index, data in items.items():
                    if not 1 <= index <= len(keys) or len(data) < 8:
                        continue
                    kind, value = struct.unpack(">I", data[:4])[0] & 0xFFFFFF, data[8:]
                    if keys[index - 1] == FOCAL_KEY:
                        number = None
                        if kind == 1:
                            try:
                                number = float(value.decode("utf-8", "ignore").strip())
                            except ValueError:
                                number = None
                        elif kind == 23 and len(value) == 4:
                            number = struct.unpack(">f", value)[0]
                        elif kind == 24 and len(value) == 8:
                            number = struct.unpack(">d", value)[0]
                        elif kind in (21, 22) and 1 <= len(value) <= 8:
                            number = float(int.from_bytes(value, "big", signed=kind == 21))
                        if number is not None and 5.0 <= number <= 300.0:
                            out["focal35"] = number
                    elif keys[index - 1] == LENS_KEY and kind == 1:
                        out["lens"] = value.decode("utf-8", "ignore")[:80]
    except (OSError, struct.error, ValueError):
        return {}
    return out


def camera_matrix(width: int, height: int, focal35: float | None = None) -> np.ndarray:
    """A matriz da câmera pela focal equivalente de 35 mm (que é medida na diagonal) e o centro da imagem."""
    f = float(focal35 or FOCAL_35) / DIAG_35 * math.hypot(width, height)
    return np.array([[f, 0.0, width / 2.0], [0.0, f, height / 2.0], [0.0, 0.0, 1.0]])


# ----------------------------------------------------------------------------- leitura
def gray_frames(path: Path, size: tuple[int, int], fps: float, cancel: threading.Event | None = None) -> Iterator[tuple[float, np.ndarray]]:
    """(tempo em s, quadro cinza) pelo ffmpeg, já girado como o celular mostra. Decodificação por software: no M1, o
    `-hwaccel videotoolbox` com o 4K HEVC foi duas vezes mais lento (a cópia de cada quadro 4K de volta da GPU custa mais que
    os 8 núcleos decodificando)."""
    from .video import ffmpeg_path

    w, h = size
    cmd = [ffmpeg_path() or "ffmpeg", "-v", "error", "-nostdin", "-threads", "0", "-i", str(path), "-an", "-sn", "-dn",
           "-vf", f"fps={fps:g},scale={w}:{h}", "-pix_fmt", "gray", "-f", "rawvideo", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    n = w * h
    index = 0
    try:
        assert proc.stdout is not None
        while True:
            if cancel is not None and cancel.is_set():
                raise Cancelled("análise cancelada")
            buf = proc.stdout.read(n)
            if len(buf) < n:
                break
            yield index / fps, np.frombuffer(buf, dtype=np.uint8).reshape(h, w)
            index += 1
    finally:
        proc.kill()
        proc.wait(timeout=10)


# ----------------------------------------------------------------------------- geometria
def _wrap(a: float | np.ndarray, period: float = 360.0):
    """Ângulo em (−período/2, período/2]."""
    return -((-np.asarray(a) + period / 2.0) % period - period / 2.0) if isinstance(a, np.ndarray) else -((-a + period / 2.0) % period - period / 2.0)


def _rotvec(v: np.ndarray) -> np.ndarray:
    """Matriz de rotação de um vetor-rotação (Rodrigues)."""
    angle = float(np.linalg.norm(v))
    if angle < 1e-12:
        return np.eye(3)
    k = v / angle
    kx = np.array([[0.0, -k[2], k[1]], [k[2], 0.0, -k[0]], [-k[1], k[0], 0.0]])
    return np.eye(3) + math.sin(angle) * kx + (1.0 - math.cos(angle)) * kx @ kx


def _angle(r: np.ndarray) -> float:
    return math.degrees(math.acos(max(-1.0, min(1.0, (float(np.trace(r)) - 1.0) / 2.0))))


def _kabsch(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """R que leva os raios `a` aos `b` (b ≈ R a), por mínimos quadrados; também em pilha ((k, n, 3))."""
    h = np.einsum("...ni,...nj->...ij", a, b)
    u, _s, vt = np.linalg.svd(h)
    d = np.sign(np.linalg.det(np.swapaxes(vt, -1, -2) @ np.swapaxes(u, -1, -2)))
    fix = np.zeros(h.shape)
    fix[..., 0, 0] = 1.0
    fix[..., 1, 1] = 1.0
    fix[..., 2, 2] = np.where(d == 0, 1.0, d)
    return np.swapaxes(vt, -1, -2) @ fix @ np.swapaxes(u, -1, -2)


def _rotation_ransac(a: np.ndarray, b: np.ndarray, thr: float, rng: np.random.Generator, iters: int = 96) -> tuple[np.ndarray, np.ndarray]:
    """Rotação pura entre dois quadros (raios unitários), robusta: hipóteses de 2 pontos, a de mais pontos de acordo, refinada."""
    n = len(a)
    pick = rng.integers(0, n, size=(iters, 2))
    pick = pick[pick[:, 0] != pick[:, 1]]
    rs = _kabsch(a[pick], b[pick])
    cos_thr = math.cos(thr)
    score = np.einsum("kij,nj,ni->kn", rs, a, b) > cos_thr
    best = rs[int(np.argmax(score.sum(axis=1)))]
    inl = (a @ best.T * b).sum(axis=1) > cos_thr
    for _ in range(2):
        if inl.sum() < 3:
            break
        best = _kabsch(a[inl], b[inl])
        inl = (a @ best.T * b).sum(axis=1) > cos_thr
    return best, inl


def _heading(r_wc: np.ndarray) -> float:
    """Rumo da câmera (graus, horário visto de cima) no referencial do mundo da medida (x à direita, y para baixo, z para a
    frente da câmera no começo). Pelo vetor "direita" da câmera, que continua bem definido com a câmera olhando para o chão."""
    right = r_wc[:, 0]
    if abs(right[1]) < 0.7:
        return math.degrees(math.atan2(-right[2], right[0]))
    fwd = r_wc[:, 2]
    return math.degrees(math.atan2(fwd[0], fwd[2]))


def _seg_normals(seg: np.ndarray, k_inv: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Segmentos (x1, y1, x2, y2) → normais unitárias dos planos que passam pela câmera e por eles, e os comprimentos (px)."""
    if not len(seg):
        return np.zeros((0, 3)), np.zeros(0)
    seg = seg.astype(np.float64)
    length = np.hypot(seg[:, 2] - seg[:, 0], seg[:, 3] - seg[:, 1])
    p1 = np.c_[seg[:, :2], np.ones(len(seg))] @ k_inv.T
    p2 = np.c_[seg[:, 2:], np.ones(len(seg))] @ k_inv.T
    n = np.cross(p1, p2)
    n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-12
    return n, length


def _gravity(n: np.ndarray, w: np.ndarray, g_cam: np.ndarray, wide: bool = False) -> np.ndarray | None:
    """A direção da gravidade (câmera) pelas linhas verticais — batentes, quinas, pés de móvel: perto da atual, onde as normais
    dos planos delas se anulam (o ponto de fuga vertical). `wide`: a estimativa atual pode estar longe (começo do vídeo)."""
    g = g_cam
    for deg in ((22.0, 10.0, 4.0) if wide else (9.0, 4.0)):
        sel = np.abs(n @ g) < math.sin(math.radians(deg))
        if sel.sum() < 6:
            return None
        m = (n[sel] * w[sel, None]).T @ n[sel]
        vals, vecs = np.linalg.eigh(m)
        if vals[1] <= 1e-9 or vals[0] / vals[1] > 0.05:
            return None  # as verticais estão todas num plano só (ou não são verticais): a direção não fica definida
        g = vecs[:, 0] * (1.0 if vecs[:, 0] @ g_cam > 0 else -1.0)
    return g if g @ g_cam > math.cos(math.radians(25.0 if wide else 10.0)) else None


def _grid(n: np.ndarray, w: np.ndarray, g_cam: np.ndarray, r_wc: np.ndarray) -> tuple[float, float] | None:
    """A fase da grade da casa: o rumo (mundo) das linhas horizontais, módulo 90° → (fase em (−45, 45], força 0..1).

    Cada segmento que não é vertical dá a direção horizontal d = g × n. Os que passam perto da linha do horizonte informam
    pouco (o rumo deles depende de um ângulo pequeno): pesam menos. A fase é o pico do histograma (robusto à bagunça de
    móveis e sombras), refinado pela média dos que concordam."""
    dot = np.abs(n @ g_cam)
    sel = (dot > 0.26) & (dot < 0.985)  # verticais (e horizontais vistas de ponta) e a linha do horizonte ficam de fora
    if sel.sum() < 6:
        return None
    d = np.cross(g_cam, n[sel])
    d /= np.linalg.norm(d, axis=1, keepdims=True)
    dw = d @ r_wc.T
    theta = np.degrees(np.arctan2(dw[:, 0], dw[:, 2]) * 4.0) % 360.0  # período de 90°: as duas direções e os dois sentidos
    ww = (w[sel] * np.sqrt(1.0 - dot[sel] ** 2)) ** 2
    total = float(ww.sum())
    if total < (60.0 ** 2):
        return None
    hist = np.bincount((theta / 4.0).astype(int) % 90, weights=ww, minlength=90)
    kern = np.exp(-0.5 * (np.arange(-6, 7) / 2.0) ** 2)
    smooth = np.convolve(np.r_[hist[-6:], hist, hist[:6]], kern, "valid")
    peak = (int(np.argmax(smooth)) + 0.5) * 4.0
    near = np.abs(_wrap(theta - peak, 360.0)) < 16.0  # ±4° na fase
    if near.sum() < 4:
        return None
    share = float(ww[near].sum()) / total
    if share < 0.2:  # o pico não se destaca da bagunça (por acaso, ±4° levariam ~9%)
        return None
    z = (ww[near] * np.exp(1j * np.radians(theta[near]))).sum()
    return float(_wrap(math.degrees(float(np.angle(z))) / 4.0, 90.0)), share


def _rays(p: np.ndarray, k_inv: np.ndarray) -> np.ndarray:
    r = np.c_[p, np.ones(len(p))] @ k_inv.T
    return r / np.linalg.norm(r, axis=1, keepdims=True)


# ----------------------------------------------------------------------------- a medida
def _observe(frames: Iterable[tuple[float, np.ndarray]], k0: np.ndarray, *, duration: float, progress: Callable[[float], None] | None,
             cancel: threading.Event | None) -> dict:
    """1ª passada, a que lê o vídeo: os pontos acompanhados entre quadros seguidos (fluxo óptico de ida e volta) e os
    segmentos de reta de alguns quadros. Guarda só isso (poucos MB) — a geometria vem depois, com a focal já calibrada."""
    cv2 = _cv2()
    k0_inv = np.linalg.inv(k0)
    rng = np.random.default_rng(3)
    lsd = cv2.createLineSegmentDetector()
    orb = cv2.ORB_create(nfeatures=500, fastThreshold=12)
    keys: list[dict] = []
    lk = {"winSize": (21, 21), "maxLevel": 3, "criteria": (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.01)}
    ts: list[float] = []
    pairs: list[tuple[np.ndarray, np.ndarray] | None] = []
    segs: dict[int, np.ndarray] = {}
    prev = None
    pts = None
    r_pred = np.eye(3)
    size = (0, 0)
    for index, (t, gray) in enumerate(frames):
        if cancel is not None and cancel.is_set():
            raise Cancelled("análise cancelada")
        h, w = gray.shape
        size = (w, h)
        pair = None
        if prev is not None:
            if pts is None or len(pts) < 160:
                mask = np.full(prev.shape, 255, np.uint8)
                if pts is not None:
                    for x, y in pts.reshape(-1, 2).astype(int):
                        cv2.circle(mask, (int(x), int(y)), 9, 0, -1)
                new = cv2.goodFeaturesToTrack(prev, maxCorners=420, qualityLevel=0.008, minDistance=11, mask=mask, blockSize=7)
                if new is not None:
                    pts = new.astype(np.float32) if pts is None else np.vstack([pts, new.astype(np.float32)])
            if pts is not None and len(pts) >= 12:
                hom = k0 @ r_pred @ k0_inv  # o chute: gira como girou no passo anterior (viradas rápidas não escapam do fluxo)
                init = cv2.perspectiveTransform(pts.reshape(-1, 1, 2), hom).astype(np.float32)
                nxt, st, _err = cv2.calcOpticalFlowPyrLK(prev, gray, pts.reshape(-1, 1, 2), init, flags=cv2.OPTFLOW_USE_INITIAL_FLOW, **lk)
                back, st2, _err = cv2.calcOpticalFlowPyrLK(gray, prev, nxt, pts.reshape(-1, 1, 2).copy(), flags=cv2.OPTFLOW_USE_INITIAL_FLOW, **lk)
                p0, p1 = pts.reshape(-1, 2), nxt.reshape(-1, 2)
                keep = ((st.ravel() == 1) & (st2.ravel() == 1) & (np.linalg.norm(back.reshape(-1, 2) - p0, axis=1) < 0.8)
                        & (p1[:, 0] >= 0) & (p1[:, 0] < w) & (p1[:, 1] >= 0) & (p1[:, 1] < h))
                p0, p1 = p0[keep], p1[keep]
                if len(p0) >= 12:
                    pair = (p0.astype(np.float32), p1.astype(np.float32))
                    r_pred, inl = _rotation_ransac(_rays(p0, k0_inv), _rays(p1, k0_inv), 2.0 / k0[0, 0], rng, iters=48)
                    if inl.sum() < 8 or _angle(r_pred) > 40.0:
                        r_pred = np.eye(3)
                    pts = p1.reshape(-1, 1, 2).astype(np.float32)
                else:
                    pts, r_pred = None, np.eye(3)
            else:
                pts, r_pred = None, np.eye(3)
            pairs.append(pair)
        if index % LINES_EVERY == 0:
            found = lsd.detect(gray)[0]
            if found is not None:
                seg = found.reshape(-1, 4)
                length = np.hypot(seg[:, 2] - seg[:, 0], seg[:, 3] - seg[:, 1])
                keep_l = length >= 0.045 * w
                seg, length = seg[keep_l], length[keep_l]
                if len(seg) > 250:
                    seg = seg[np.argsort(-length)[:250]]
                segs[index] = seg.astype(np.float32)
        if index % KEY_EVERY == 0:
            kp, desc = orb.detectAndCompute(gray, None)
            thumb = cv2.resize(gray, (32, 18), interpolation=cv2.INTER_AREA).astype(np.float32).ravel()
            thumb -= thumb.mean()
            thumb /= float(np.linalg.norm(thumb)) + 1e-6
            if desc is not None and len(kp) >= 30:
                keys.append({"i": index, "pts": np.array([p.pt for p in kp], np.float32), "desc": desc, "thumb": thumb})
        ts.append(float(t))
        prev = gray.copy()
        if progress is not None and duration > 0 and index % 15 == 0:
            progress(min(1.0, t / duration))
    return {"t": ts, "pairs": pairs, "segs": segs, "size": size, "keys": keys}


def calibrate_focal(pairs: list, k0: np.ndarray, *, lo: float = 0.7, hi: float = 1.6) -> tuple[float, int]:
    """A focal de verdade pelas viradas paradas (rotação pura): com a focal errada, a imagem de uma câmera que só gira não se
    explica por rotação nenhuma (autocalibração de câmera que gira). → (fator sobre a focal de `k0`, pares usados); fator 1.0
    quando não há viradas paradas suficientes. No iPhone, a estabilização do vídeo corta a imagem: a focal de 35 mm dos
    metadados (a da foto) fica uns 25% curta e todas as viradas sairiam 25% maiores."""
    w = 2.0 * k0[0, 2]
    big = [p for p in pairs if p is not None and len(p[0]) >= 40 and float(np.median(np.linalg.norm(p[1] - p[0], axis=1))) > 0.035 * w]
    if len(big) < 12:
        return 1.0, 0
    if len(big) > 400:
        big = [big[i] for i in np.linspace(0, len(big) - 1, 400).astype(int)]
    rng = np.random.default_rng(11)
    scales = np.linspace(lo, hi, 19)

    def cost(s: float, sel: list) -> float:
        k = k0.copy()
        k[0, 0] = k[1, 1] = k0[0, 0] * s
        k_inv = np.linalg.inv(k)
        f = k[0, 0]
        errs = []
        for p0, p1 in sel:
            a, b = _rays(p0, k_inv), _rays(p1, k_inv)
            r, m = _rotation_ransac(a, b, 1.5 / f, rng, iters=48)
            if m.sum() >= 3:
                r = _kabsch(a[m], b[m])
            e = np.arccos(np.clip((a @ r.T * b).sum(axis=1), -1.0, 1.0)) * f
            errs.append(float(np.mean(np.minimum(e, 3.0) ** 2)))
        return float(np.mean(errs))

    # só os pares que uma rotação pura explica (a pessoa virando parada), julgados na melhor focal da varredura grossa
    coarse = [cost(s, big) for s in scales]
    s0 = float(scales[int(np.argmin(coarse))])
    k = k0.copy()
    k[0, 0] = k[1, 1] = k0[0, 0] * s0
    k_inv = np.linalg.inv(k)
    pure = []
    for p0, p1 in big:
        _r, m = _rotation_ransac(_rays(p0, k_inv), _rays(p1, k_inv), 1.5 / k[0, 0], rng, iters=48)
        if m.mean() > 0.85:
            pure.append((p0, p1))
    if len(pure) < 10:
        return 1.0, len(pure)
    fine = np.array([cost(s, pure) for s in scales])
    best = int(np.argmin(fine))
    if best in (0, len(scales) - 1) or fine[best] > 0.8 * min(fine[0], fine[-1]):
        return 1.0, len(pure)  # sem um mínimo claro dentro da faixa: fica a dos metadados
    y0, y1, y2 = fine[best - 1], fine[best], fine[best + 1]
    den = y0 - 2 * y1 + y2
    step = float(scales[1] - scales[0])
    shift = 0.5 * (y0 - y2) / den if den > 1e-12 else 0.0
    return float(scales[best] + max(-1.0, min(1.0, shift)) * step), len(pure)


STEP_ROT, STEP_ESS, STEP_PLANE = 0, 1, 2  # de onde veio a rotação de um passo (a confiança cai nesta ordem)


def _step(pair, k: np.ndarray, k_inv: np.ndarray, rng: np.random.Generator) -> tuple[np.ndarray | None, np.ndarray | None, float, int]:
    """Um passo: (rotação b ≈ R a, translação ou None, paralaxe em px, tipo STEP_*) — (None, None, 0, −1) sem medida."""
    cv2 = _cv2()
    if pair is None:
        return None, None, 0.0, -1
    f = float(k[0, 0])
    p0, p1 = pair
    a, b = _rays(p0, k_inv), _rays(p1, k_inv)
    r_rot, inl_rot = _rotation_ransac(a, b, 1.2 / f, rng)  # 1,2 px de desacordo, em ângulo
    r_rel, n_rot = r_rot, int(inl_rot.sum())
    n_ess, t_rel, kind = 0, None, STEP_ROT
    if len(p0) >= 15:
        ess, mask_e = cv2.findEssentialMat(p0, p1, k, method=cv2.RANSAC, prob=0.999, threshold=1.0)
        if ess is not None and ess.shape[0] >= 3 and mask_e is not None:
            _n, r_e, t_e, _m = cv2.recoverPose(ess[:3], p0, p1, k, mask=mask_e.copy())
            n_ess = int(mask_e.sum())
            # a matriz essencial só ganha quando explica bem mais pontos que a rotação pura (paralaxe de verdade)
            if n_ess >= 15 and n_rot < 0.9 * n_ess and _angle(r_e @ r_rot.T) < 8.0:
                r_rel, t_rel, kind = r_e, t_e.ravel(), STEP_ESS
    if n_ess >= 15 and n_rot < 0.9 * n_ess:
        # chegando perto de uma parede, de um portão: a cena é um plano só e a matriz essencial fica indeterminada (dava viradas
        # de 10–15° que não aconteceram). Uma homografia explica tudo: a rotação sai da decomposição dela — das soluções
        # fisicamente possíveis, a de menor giro (entre dois quadros seguidos a câmera gira pouco)
        # (a direção do andar continua a da matriz essencial: a translação da homografia é ambígua no sinal)
        hom, mask_h = cv2.findHomography(p0, p1, cv2.RANSAC, 1.0)
        if hom is not None and mask_h is not None and int(mask_h.sum()) >= 0.9 * n_ess:
            _n, rs, _tvecs, normals = cv2.decomposeHomographyMat(hom, k)
            keep = cv2.filterHomographyDecompByVisibleRefpoints(rs, normals, p0.reshape(-1, 1, 2), p1.reshape(-1, 1, 2), pointsMask=mask_h)
            options = [int(i) for i in np.asarray(keep).ravel()] if keep is not None else []
            if options:
                best = min(options, key=lambda i: _angle(np.asarray(rs[i])))
                if _angle(np.asarray(rs[best]) @ r_rot.T) < 8.0:
                    r_rel, kind = np.asarray(rs[best]), STEP_PLANE
    # recoverPose: x2 = R x1 + t (pontos do quadro 1 no quadro 2); nos raios, b ≈ R a
    if max(n_rot, n_ess) < 10 or _angle(r_rel) > 40.0:
        return None, None, 0.0, -1
    pred = a @ r_rel.T
    par = float(np.median(np.linalg.norm(pred[:, :2] / pred[:, 2:3] - b[:, :2] / b[:, 2:3], axis=1)) * f)
    return r_rel, t_rel, par, kind


def _fill_gaps(rels: list) -> list:
    """Os passos sem medida (quadro borrado numa virada rápida, parede lisa): a velocidade de giro de antes e a de depois do
    buraco, interpoladas — uma virada rápida costuma continuar no mesmo ritmo. Sem medida depois (fim do vídeo): para."""
    out = list(rels)
    n = len(out)
    i = 0
    while i < n:
        if out[i] is not None:
            i += 1
            continue
        j = i
        while j < n and out[j] is None:
            j += 1
        before = [_log(r) for r in out[max(0, i - 2):i] if r is not None]
        after = [_log(r) for r in rels[j:j + 2] if r is not None]
        w0 = np.mean(before, axis=0) if before else np.zeros(3)
        w1 = np.mean(after, axis=0) if after else np.zeros(3)
        span = j - i
        for m in range(span):
            frac = (m + 1) / (span + 1)
            out[i + m] = _rotvec(w0 + (w1 - w0) * frac)
        i = j
    return out


def _geometry(obs: dict, k: np.ndarray, *, fps: float, cancel: threading.Event | None, progress: Callable[[float], None] | None = None) -> dict:
    """2ª passada: rotação (e direção do movimento) de cada passo com a focal calibrada, os buracos preenchidos; a gravidade
    e a grade da casa pelos segmentos de reta guardados."""
    k_inv = np.linalg.inv(k)
    rng = np.random.default_rng(7)
    steps = []
    for i, pair in enumerate(obs["pairs"]):
        if i % 64 == 0:
            if cancel is not None and cancel.is_set():
                raise Cancelled("análise cancelada")
            if progress is not None:
                progress(i / max(1, len(obs["pairs"])))
        steps.append(_step(pair, k, k_inv, rng))
    measured = [st[0] for st in steps]
    filled = _fill_gaps(measured)
    r_wc = np.eye(3)
    yaw: list[float] = []
    pitch: list[float] = []
    moves: list[np.ndarray] = [np.zeros(3)]
    parallax: list[float] = [0.0]
    good: list[bool] = [True]
    grid_obs: list[tuple[int, float, float]] = []
    grav_fix = 0
    last_grav = -10 ** 9  # sem medida da gravidade há muito tempo: procura numa faixa mais larga
    last_head, unwrapped = 0.0, 0.0
    down = np.array([0.0, 1.0, 0.0])
    key_index = {kf["i"] for kf in obs.get("keys") or []}
    rots: dict[int, np.ndarray] = {}
    for index in range(len(obs["t"])):
        if index > 0:
            r_rel, (_r, t_rel, par, _kind) = filled[index - 1], steps[index - 1]
            moves.append(r_wc @ (-r_rel.T @ t_rel) if t_rel is not None else np.zeros(3))  # o centro da câmera nova, no mundo
            parallax.append(par)
            good.append(measured[index - 1] is not None)
            r_wc = r_wc @ r_rel.T
        seg = obs["segs"].get(index)
        if seg is not None and len(seg):
            n, ln = _seg_normals(seg, k_inv)
            g_cam = r_wc.T @ down
            g_new = _gravity(n, ln, g_cam, wide=index - last_grav > 10.0 * fps)
            if g_new is not None:
                last_grav = index
                v = r_wc @ g_new
                axis = np.cross(v, down)
                s = float(np.linalg.norm(axis))
                if s > 1e-6:
                    r_wc = _rotvec(axis / s * 0.5 * math.asin(min(1.0, s))) @ r_wc  # meia correção por medida: tira o ruído
                grav_fix += 1
                g_cam = r_wc.T @ down
            grid = _grid(n, ln, g_cam, r_wc)
            if grid is not None:
                grid_obs.append((index, grid[0], grid[1]))
        if index in key_index:
            rots[index] = r_wc.copy()
        head = _heading(r_wc)
        unwrapped += float(_wrap(head - last_head)) if index > 0 else 0.0
        last_head = head
        yaw.append(unwrapped)
        fwd = r_wc[:, 2]
        pitch.append(math.degrees(math.asin(max(-1.0, min(1.0, -fwd[1])))))
    return {"yaw": yaw, "pitch": pitch, "moves": moves, "parallax": parallax, "good": good, "grid_obs": grid_obs, "kinds": [-1] + [st[3] for st in steps], "rots": rots,
            "lost": int(sum(1 for r in measured if r is None)), "grav_fix": grav_fix}


def _loops(obs: dict, k: np.ndarray, rots: dict[int, np.ndarray], cancel: threading.Event | None = None) -> list[tuple[int, int, float, float]]:
    """Os lugares vistos de novo (o percurso volta ao corredor, à sala): pares de quadros-chave parecidos (miniaturas) com
    pontos ORB em comum → a rotação entre as duas vistas, medida direto — sem a soma de passos do meio. → [(quadro i, quadro j,
    rumo_j − rumo_i em graus, peso)]. É o que pega um erro de 90° inteiros, que a grade da casa não enxerga."""
    cv2 = _cv2()
    keys = [kf for kf in obs.get("keys") or [] if kf["i"] in rots]
    if len(keys) < 4:
        return []
    ts = obs["t"]
    k_inv = np.linalg.inv(k)
    f = float(k[0, 0])
    thumbs = np.stack([kf["thumb"] for kf in keys])
    sim = thumbs @ thumbs.T
    tk = np.array([ts[kf["i"]] for kf in keys])
    # candidatos: mais tarde, olhando para o mesmo lado pela soma das rotações (folga de 60°: ela pode ter errado um tanto) e
    # parecidos na miniatura (só para ordenar: de outro ponto de vista a miniatura muda muito)
    head = np.array([_heading(rots[kf["i"]]) for kf in keys])
    cand: list[tuple[float, int, int]] = []
    for a in range(len(keys)):
        later = np.where((tk - tk[a] >= LOOP_GAP_S) & (np.abs(_wrap(head - head[a])) < 60.0) & (sim[a] > 0.15))[0]
        for j in later[np.argsort(-sim[a, later])[:6]]:
            cand.append((float(sim[a, j]), a, int(j)))
    cand.sort(reverse=True)
    matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
    rng = np.random.default_rng(5)
    out: list[tuple[int, int, float, float]] = []
    for n_done, (_s, a, b) in enumerate(cand[:LOOP_PAIRS]):
        if cancel is not None and cancel.is_set() and n_done % 32 == 0:
            raise Cancelled("análise cancelada")
        ka, kb = keys[a], keys[b]
        pairs = matcher.knnMatch(ka["desc"], kb["desc"], k=2)
        good = [m[0] for m in pairs if len(m) == 2 and m[0].distance < 0.75 * m[1].distance]
        if len(good) < 30:
            continue
        p0 = ka["pts"][[g.queryIdx for g in good]]
        p1 = kb["pts"][[g.trainIdx for g in good]]
        ess, mask = cv2.findEssentialMat(p0, p1, k, method=cv2.RANSAC, prob=0.999, threshold=1.5)
        if ess is None or ess.shape[0] < 3 or mask is None or int(mask.sum()) < 25 or mask.mean() < 0.4:
            continue
        _n, r_e, _t, _m = cv2.recoverPose(ess[:3], p0, p1, k, mask=mask.copy())
        # a rotação pura (folgada: as vistas não são do mesmo ponto) tem de concordar — senão o par é ambíguo e fica de fora
        r_r, inl = _rotation_ransac(_rays(p0, k_inv), _rays(p1, k_inv), 4.0 / f, rng)
        if inl.sum() < 20 or _angle(r_e @ r_r.T) > 12.0:
            continue
        ra = rots[ka["i"]]
        delta = float(_wrap(_heading(ra @ r_e.T) - _heading(ra)))
        out.append((ka["i"], kb["i"], delta, min(1.0, int(mask.sum()) / 80.0)))
    return out


def measure_frames(frames: Iterable[tuple[float, np.ndarray]], k: np.ndarray, *, fps: float, duration: float = 0.0,
                   progress: Callable[[float], None] | None = None, cancel: threading.Event | None = None,
                   calibrate: bool = True) -> dict:
    """A medida de uma sequência de quadros cinza: o rumo corrigido, o caminho e a qualidade, quadro a quadro.

    Devolve {"t", "rumo", "arfagem", "x", "z", "andando", "ok", "grade", "perdas", ...} (listas do mesmo tamanho; rumo em
    graus, horário, relativo ao começo; x/z em segundos de caminhada, no referencial do começo: z para a frente, x à direita)."""
    if _cv2() is None:
        raise TrajectoryError("falta o OpenCV para medir as curvas do percurso")
    k0 = np.asarray(k, dtype=np.float64)
    started = time.monotonic()
    # a leitura do vídeo é a parte demorada (~85% do tempo); a geometria com a focal calibrada, o resto
    obs = _observe(frames, k0, duration=duration, progress=(lambda f: progress(0.85 * f)) if progress else None, cancel=cancel)
    if len(obs["t"]) < 2:
        raise TrajectoryError("o vídeo é curto demais (ou ilegível) para medir as curvas")
    scale, used = calibrate_focal(obs["pairs"], k0) if calibrate else (1.0, 0)
    k1 = k0.copy()
    k1[0, 0] = k1[1, 1] = k0[0, 0] * scale
    geo = _geometry(obs, k1, fps=fps, cancel=cancel, progress=(lambda f: progress(0.85 + 0.13 * f)) if progress else None)
    loops = _loops(obs, k1, geo["rots"], cancel)
    out = _finish(obs["t"], geo["yaw"], geo["pitch"], geo["moves"], geo["parallax"], geo["good"], geo["grid_obs"], kinds=geo["kinds"], loops=loops, fps=fps,
                  f=float(k1[0, 0]), lost=geo["lost"], grav_fix=geo["grav_fix"], seconds=time.monotonic() - started)
    out.update({"foco_fator": round(scale, 3), "foco_pares": used})
    return out


def _log(r: np.ndarray) -> np.ndarray:
    """Vetor-rotação de uma matriz de rotação."""
    angle = math.radians(_angle(r))
    if angle < 1e-9:
        return np.zeros(3)
    v = np.array([r[2, 1] - r[1, 2], r[0, 2] - r[2, 0], r[1, 0] - r[0, 1]])
    return v / (2.0 * math.sin(angle)) * angle if angle < math.pi - 1e-6 else v


def _smooth(t: np.ndarray, tq: np.ndarray, values: np.ndarray, weights: np.ndarray, sigma: float) -> tuple[np.ndarray, np.ndarray]:
    """Média ponderada com núcleo gaussiano (valores em `t`, consulta em `tq`) → (média, soma dos pesos)."""
    out = np.zeros(len(tq))
    mass = np.zeros(len(tq))
    for start in range(0, len(tq), 512):
        q = tq[start:start + 512, None]
        kern = np.exp(-0.5 * ((q - t[None, :]) / sigma) ** 2) * weights[None, :]
        s = kern.sum(axis=1)
        mass[start:start + 512] = s
        out[start:start + 512] = (kern * values[None, :]).sum(axis=1) / np.maximum(s, 1e-12)
    return out, mass


# erro de uma virada medida (fração), por tipo de passo (rotação pura, andando, plano): a deriva cresce com o quanto se gira…
DRIFT_SCALE = (0.03, 0.06, 0.12)
DRIFT_WALK = 0.3  # …e devagar com o tempo (graus/√s) …
DRIFT_GAP_MIN = 2.0  # …e salta nos passos sem medida (graus por passo, mais metade do giro chutado): a grade diz quanto
GRID_NOISE = 3.0  # ruído de uma medida da grade (graus)


def _drift(ts: np.ndarray, yaw: np.ndarray, good: np.ndarray, grid_obs: list[tuple[int, float, float]],
           kinds: np.ndarray | None = None, loops: list[tuple[int, int, float, float]] | None = None) -> tuple[np.ndarray, float | None, np.ndarray]:
    """A deriva do rumo ao longo do vídeo → (deriva por quadro, fase da grade, peso da grade por quadro).

    Duas medidas absolutas seguram a soma das rotações: a fase da grade da casa (o rumo das linhas da casa, módulo 90°, que no
    referencial da soma é a fase de verdade mais a deriva acumulada até ali) e as voltas a um lugar já visto (a rotação entre
    as duas vistas, sem módulo nenhum). A deriva é ajustada por mínimos quadrados robustos (pesos de Tukey) com um modelo do
    que ela pode fazer: cresce uns 3% do que se gira (6% andando, 12% de frente para um plano só — uma parede, um portão de
    perto), quase nada parada, e salta onde o rastreio se perdeu (metade do giro chutado). Assim uma fase que destoa — uma
    parede na diagonal, a rua lá fora — não arrasta o rumo. A deriva é guardada em nós a cada 0,5 s (sistema pequeno)."""
    n = len(ts)
    grid_obs = [o for o in grid_obs if o[2] >= 0.25]  # fase fraca (linhas em todas as direções): não serve
    loops = [lp for lp in loops or [] if 0 <= lp[0] < n and 0 <= lp[1] < n]
    if (len(grid_obs) < 4 and not loops) or n < 2:
        return np.zeros(n), None, np.zeros(n)
    # nós: a deriva de cada quadro é a interpolação linear entre dois nós vizinhos
    step_s = 0.5
    m = int(math.ceil((ts[-1] - ts[0]) / step_s)) + 1
    pos = (ts - ts[0]) / step_s
    lo = np.clip(np.floor(pos).astype(int), 0, m - 2) if m > 1 else np.zeros(n, dtype=int)
    fr = np.clip(pos - lo, 0.0, 1.0)
    m = max(m, 2)
    # o modelo da deriva entre nós: a soma das incertezas dos passos entre eles
    dt = np.maximum(np.diff(ts), 1e-3)
    dpsi = np.abs(np.diff(yaw))
    kinds = np.zeros(n, dtype=int) if kinds is None else np.asarray(kinds)
    scale = np.choose(np.clip(kinds[1:], 0, 2), DRIFT_SCALE)
    var_step = (scale * dpsi) ** 2 + DRIFT_WALK ** 2 * dt + np.where(good[1:], 0.0, (DRIFT_GAP_MIN + 0.5 * dpsi) ** 2)
    var_knot = np.full(m - 1, 1e-6)
    np.add.at(var_knot, np.clip(lo[1:], 0, m - 2), var_step)
    smooth = 1.0 / var_knot

    def row(frames: np.ndarray, sign: float = 1.0) -> list[tuple[np.ndarray, np.ndarray]]:
        return [(lo[frames], sign * (1.0 - fr[frames])), (lo[frames] + 1, sign * fr[frames])]

    if grid_obs:
        g_idx = np.array([o[0] for o in grid_obs])
        phase = np.array([o[1] for o in grid_obs])
        g_base = (np.minimum(1.0, np.array([o[2] for o in grid_obs]) / 0.6) / GRID_NOISE) ** 2
        # a fase de referência começa pela média de todas (no referencial da soma das rotações): perto do que a casa inteira diz,
        # longe da fronteira de ±45° onde uma medida pode cair para um lado ou para o outro
        ref = math.degrees(float(np.angle((g_base * np.exp(1j * np.radians(phase * 4.0))).sum()))) / 4.0
    else:
        g_idx, phase, g_base, ref = np.zeros(0, dtype=int), np.zeros(0), np.zeros(0), None
    l_i = np.array([lp[0] for lp in loops], dtype=int)
    l_j = np.array([lp[1] for lp in loops], dtype=int)
    l_d = np.array([lp[2] for lp in loops], dtype=float)
    l_base = np.array([lp[3] for lp in loops], dtype=float) / LOOP_NOISE ** 2
    knots = np.zeros(m)
    g_w, l_w = g_base, l_base
    # 1º as voltas a lugares já vistos, sozinhas (são absolutas: acertam um erro grande sem a ambiguidade de 90° da grade);
    # depois a grade junto, partindo daí
    for it in range(16):
        use_grid = it >= 4 or not len(l_i)
        drift = knots[lo] * (1.0 - fr) + knots[np.minimum(lo + 1, m - 1)] * fr
        a_mat = np.zeros((m, m))
        rhs = np.zeros(m)
        # suavidade (o modelo da deriva)
        ii = np.arange(m - 1)
        a_mat[ii, ii] += smooth
        a_mat[ii + 1, ii + 1] += smooth
        a_mat[ii, ii + 1] -= smooth
        a_mat[ii + 1, ii] -= smooth
        a_mat[0, 0] += 1e-4  # a deriva no começo é zero (o referencial nasce no primeiro quadro), de leve
        if len(g_idx) and use_grid:
            g_it = it - (4 if len(l_i) else 0)
            c = 10.0 if g_it < 5 else 6.0
            resid = _wrap(phase - ref - drift[g_idx], 90.0)
            g_w = g_base / np.maximum(1.0, np.abs(resid) / 6.0) if g_it < 2 else g_base * np.where(np.abs(resid) < c, (1.0 - (resid / c) ** 2) ** 2, 0.0)
            target = drift[g_idx] + resid
            cols = row(g_idx)
            for ca, va in cols:
                for cb, vb in cols:
                    np.add.at(a_mat, (ca, cb), g_w * va * vb)
                np.add.at(rhs, ca, g_w * va * target)
        if len(l_i):
            # (rumo_j − D_j) − (rumo_i − D_i) = medido + 360·k  →  D_j − D_i = (rumo_j − rumo_i) − medido − 360·k (o k mais perto)
            raw = (yaw[l_j] - yaw[l_i]) - l_d
            now = drift[l_j] - drift[l_i]
            target = now + _wrap(raw - now)
            resid = target - now
            # conferidas pela geometria, as voltas pesam mais que cada medida da grade e só caem se destoarem muito
            l_w = 4.0 * l_base * np.where(np.abs(resid) < 25.0, (1.0 - (resid / 25.0) ** 2) ** 2, 0.0) if it >= 2 else 4.0 * l_base
            cols = row(l_j) + row(l_i, -1.0)
            for ca, va in cols:
                for cb, vb in cols:
                    np.add.at(a_mat, (ca, cb), l_w * va * vb)
                np.add.at(rhs, ca, l_w * va * target)
        knots = np.linalg.solve(a_mat, rhs)
        if len(g_idx) and use_grid and g_w.sum() > 0:
            drift = knots[lo] * (1.0 - fr) + knots[np.minimum(lo + 1, m - 1)] * fr
            z = (g_w * np.exp(1j * np.radians((phase - drift[g_idx]) * 4.0))).sum()
            ref = math.degrees(float(np.angle(z))) / 4.0
    drift = knots[lo] * (1.0 - fr) + knots[np.minimum(lo + 1, m - 1)] * fr
    if ref is not None:
        ref = float(_wrap(ref + drift[0], 90.0))  # o referencial nasce no primeiro quadro: deriva zero ali
    drift = drift - drift[0]
    if not len(g_idx):
        return drift, ref, np.zeros(n)
    # o quanto a grade segurou cada quadro (medidas aceitas por perto)
    _val, mass = _smooth(ts[g_idx], ts, np.zeros(len(g_idx)), g_w * GRID_NOISE ** 2, sigma=2.0)
    return drift, ref, np.minimum(1.0, mass)


def _finish(ts, yaw, pitch, moves, parallax, good, grid_obs, *, kinds=None, loops=None, fps: float, f: float, lost: int, grav_fix: int,
            seconds: float) -> dict:
    ts_a = np.asarray(ts)
    yaw_a = np.asarray(yaw)
    good_a = np.asarray(good, dtype=bool)
    drift, ref, lock = _drift(ts_a, yaw_a, good_a, grid_obs, kinds, loops)
    fixed = yaw_a - drift
    # andando: em ~1 s, a maioria dos passos com paralaxe de verdade (a matriz essencial ganhou da rotação pura) e as direções
    # do movimento no mesmo eixo. O eixo é tirado com ângulo dobrado: o sentido que a matriz essencial devolve às vezes vira
    # ao contrário num quadro ruidoso; o sentido vem da maioria.
    mv = np.asarray(moves)
    par = np.asarray(parallax) * (420.0 / f)  # px como numa leitura de 640 de largura (foco ~420 px)
    win = max(1, int(round(fps)))
    kern = np.ones(win) / win
    horiz = np.hypot(mv[:, 0], mv[:, 2])
    evid = (horiz > 0.2) & (par > 0.7)
    wgt = evid * np.minimum(1.0, par / 2.0) * np.minimum(1.0, horiz / 0.6)
    phi = np.arctan2(mv[:, 0], mv[:, 2])
    frac = np.convolve(evid.astype(float), kern, "same")
    mass = np.convolve(wgt, kern, "same")
    c2 = np.convolve(wgt * np.exp(2j * phi), kern, "same")
    c1 = np.convolve(wgt * np.exp(1j * phi), kern, "same")
    axis = np.angle(c2) / 2.0
    heading = np.where((c1 * np.exp(-1j * axis)).real >= 0.0, axis, axis + math.pi)
    coherent = np.abs(c2) / np.maximum(mass, 1e-9)
    walking = np.clip((frac - 0.25) / 0.35, 0.0, 1.0) * np.clip((coherent - 0.35) / 0.35, 0.0, 1.0) * (mass > 1e-6)
    # passo: a direção alisada (no referencial corrigido da deriva) vezes 1/fps "segundos de caminhada"
    dirs = np.c_[np.sin(heading), np.cos(heading)]
    c, s = np.cos(np.radians(-drift)), np.sin(np.radians(-drift))
    # girar o passo pela correção da deriva: rumo corrigido = rumo − deriva (horário visto de cima, x à direita, z à frente)
    dx = dirs[:, 0] * c + dirs[:, 1] * s
    dz = -dirs[:, 0] * s + dirs[:, 1] * c
    step = walking / fps
    x = np.cumsum(dx * step)
    z = np.cumsum(dz * step)
    return {"versao": VERSION, "fonte": "video", "fps": fps, "foco_px": round(f, 1), "t": [round(v, 3) for v in ts_a.tolist()],
            "rumo": [round(v, 2) for v in fixed.tolist()], "deriva": [round(v, 2) for v in drift.tolist()],
            "arfagem": [round(v, 1) for v in pitch], "x": [round(v, 3) for v in x.tolist()], "z": [round(v, 3) for v in z.tolist()],
            "andando": [round(v, 2) for v in walking.tolist()], "ok": [bool(v) for v in good_a.tolist()],
            "trava": [round(v, 2) for v in lock.tolist()], "grade": None if ref is None else round(ref, 2), "perdas": int(lost),
            "medidas_grade": len(grid_obs), "medidas_gravidade": grav_fix, "voltas": len(loops or []), "segundos": round(seconds, 1)}


def measure(path: Path, *, fps: float = FPS, width: int = WIDTH, cancel: threading.Event | None = None,
            progress: Callable[[float], None] | None = None) -> dict:
    """Mede o vídeo guardado. Levanta TrajectoryError (ou VideoError) se não der; Cancelled se cancelarem."""
    from .video import probe

    missing = available()
    if missing:
        raise TrajectoryError(missing)
    path = Path(path)
    info = probe(path)
    tags = camera_tags(path)
    ratio = info.height / max(1, info.width)
    w = int(width) // 2 * 2
    h = max(2, int(round(w * ratio)) // 2 * 2)
    k = camera_matrix(w, h, tags.get("focal35"))
    started = time.monotonic()
    out = measure_frames(gray_frames(path, (w, h), fps, cancel), k, fps=fps, duration=info.duration, progress=progress, cancel=cancel)
    out.update({"foco_35mm": tags.get("focal35"), "lente": tags.get("lens") or "", "leitura": [w, h], "duracao": round(info.duration, 2),
                "segundos": round(time.monotonic() - started, 1)})
    return out


# ----------------------------------------------------------------------------- medida + roteiro → contrato
def _circmean(values: np.ndarray, weights: np.ndarray | None = None) -> tuple[float, float]:
    """Média circular em graus e o espalhamento (desvio circular, graus)."""
    if not len(values):
        return 0.0, 180.0
    w = np.ones(len(values)) if weights is None else weights
    z = (w * np.exp(1j * np.radians(values))).sum() / max(1e-9, w.sum())
    r = min(1.0, float(abs(z)))
    return math.degrees(float(np.angle(z))), math.degrees(math.sqrt(max(0.0, -2.0 * math.log(max(r, 1e-9)))))


def _timeline(outline: dict) -> list[tuple[float, float, str]]:
    spans = []
    for room in outline.get("comodos") or []:
        if not isinstance(room, dict) or not room.get("id"):
            continue
        for tr in room.get("trechos") or []:
            try:
                a, b = float(tr[0]), float(tr[1])
            except (TypeError, ValueError, IndexError):
                continue
            if b > a:
                spans.append((a, b, str(room["id"])))
    spans.sort()
    return spans


SLIP_DEG = 20.0   # a correção da deriva mudou mais que isso entre a entrada de um cômodo e a do seguinte: a grade pode ter travado 90° ao lado
LOST_CUT_S = 1.0  # rastreio perdido por tanto tempo seguido entre duas entradas: a virada no meio foi chutada


def _segments(comodos: dict[str, dict], ts: np.ndarray, ok: np.ndarray) -> None:
    """Parte o passeio em trechos em que o rumo é contínuo: `segmento` em cada cômodo (0, 1, …, na ordem de entrada). A grade da
    casa só mede o rumo módulo 90°: depois de um bom tempo sem ela (a escada de fora, entre paredes de pedra, borrada) a soma das
    rotações pode ter escapado mais de 45° e a correção trava a grade 90° ao lado — no vídeo de teste do dono, tudo depois da
    escada de fora saía girado 90°, com confiança alta. Aí a correção da deriva salta (25–45° em poucos segundos); e o rastreio
    perdido por mais de LOST_CUT_S deixa a virada do meio chutada. Dentro de um trecho as viradas de um cômodo para o outro valem;
    entre trechos, o rumo de um não diz nada do outro (a montagem ancora cada trecho pelo croqui)."""
    order = sorted(comodos, key=lambda r: comodos[r]["t"])
    lost_runs = []
    k = 0
    while k < len(ts):
        if ok[k]:
            k += 1
            continue
        j = k
        while j < len(ts) and not ok[j]:
            j += 1
        if ts[j - 1] - ts[k] >= LOST_CUT_S - 1e-6:
            lost_runs.append((float(ts[k]), float(ts[j - 1])))
        k = j
    seg = 0
    for prev, cur in zip([None, *order], order):
        if prev is not None:
            a, b = comodos[prev], comodos[cur]
            if abs(b["deriva"] - a["deriva"]) > SLIP_DEG or any(a["t"] < lo and hi < b["t"] for lo, hi in lost_runs):
                seg += 1
        comodos[cur]["segmento"] = seg


def for_outline(data: dict, outline: dict | None) -> dict:
    """O que a montagem recebe (o contrato `outline["trajetoria"]`): o rumo e a posição de entrada de cada cômodo pelos trechos
    do roteiro, as viradas de um cômodo para o outro e o caminho amostrado, no referencial da planta."""
    ts = np.asarray(data.get("t") or [], dtype=np.float64)
    if len(ts) < 2:
        raise TrajectoryError("a medida do percurso está vazia")
    yaw = np.asarray(data["rumo"], dtype=np.float64)
    xs = np.asarray(data["x"], dtype=np.float64)
    zs = np.asarray(data["z"], dtype=np.float64)
    ok = np.asarray(data.get("ok") or [True] * len(ts), dtype=bool)
    lock = np.asarray(data.get("trava") or [0.0] * len(ts), dtype=np.float64)
    walking = np.asarray(data.get("andando") or [0.0] * len(ts), dtype=np.float64)
    drift = np.asarray(data.get("deriva") or [0.0] * len(ts), dtype=np.float64)
    if len(drift) != len(ts):
        drift = np.zeros(len(ts))
    grid = data.get("grade")
    spans = _timeline(outline or {})
    rooms = {str(r["id"]): r for r in (outline or {}).get("comodos") or [] if isinstance(r, dict) and r.get("id")}

    # peso de cada quadro para "para onde a pessoa olhava": câmera firme (no meio de uma virada rápida o rumo não diz nada)
    rate = np.abs(np.gradient(yaw, ts)) if len(ts) > 2 else np.zeros(len(ts))
    rate = np.convolve(rate, np.ones(5) / 5.0, "same")
    fps = float(data.get("fps") or FPS)
    steady = np.exp(-((rate / 40.0) ** 2)) * np.where(ok, 1.0, 0.1) + 1e-3

    def heading(sel: np.ndarray, values: np.ndarray) -> tuple[float, float]:
        return _circmean(values[sel], steady[sel])

    def window(a: float, b: float) -> np.ndarray:
        sel = (ts >= a) & (ts <= b)
        if not sel.any():
            sel = np.zeros(len(ts), dtype=bool)
            sel[int(np.clip(np.searchsorted(ts, (a + b) / 2), 0, len(ts) - 1))] = True
        return sel

    # o norte da planta: a direção da grade mais perto do rumo ao entrar no primeiro cômodo do percurso
    first_t = spans[0][0] if spans else float(ts[0])
    first_head, _sp = heading(window(first_t, first_t + 2.5), yaw)
    if grid is not None:
        north = float(grid) + 90.0 * round((first_head - float(grid)) / 90.0)
    else:
        north = first_head
    rumo = yaw - north
    cn, sn = math.cos(math.radians(north)), math.sin(math.radians(north))
    # do referencial da medida (x à direita, z à frente do começo) para o da planta (X leste, Z sul, norte = rumo `north`)
    px = xs * cn - zs * sn
    pz = -(xs * sn + zs * cn)
    i0 = int(np.clip(np.searchsorted(ts, first_t), 0, len(ts) - 1))
    px, pz = px - px[i0], pz - pz[i0]
    scale = WALK_MPS

    def entry_of(room_id: str) -> tuple[float, float] | None:
        """O trecho de quem entra: o primeiro que vem do cômodo de onde o croqui diz que se entra; senão, o primeiro."""
        mine = [(k, s) for k, s in enumerate(spans) if s[2] == room_id]
        if not mine:
            return None
        came = str(((rooms.get(room_id) or {}).get("entrada") or {}).get("de") or "")
        for k, s in mine:
            if k > 0 and spans[k - 1][2] == came:
                return s[0], s[1]
        return mine[0][1][0], mine[0][1][1]

    floors = [str(lv.get("id")) for lv in (outline or {}).get("pavimentos") or [] if isinstance(lv, dict)]

    def climbed(room_id: str) -> bool:
        """Chega-se a este cômodo subindo uma escada (ele fica num pavimento acima do cômodo de onde se entra)?"""
        came = (rooms.get(room_id) or {}).get("entrada") or {}
        here, there = str((rooms.get(room_id) or {}).get("pavimento") or ""), str((rooms.get(str(came.get("de") or "")) or {}).get("pavimento") or "")
        return (str(came.get("como") or "") == "escada" and here in floors and there in floors and floors.index(here) > floors.index(there))

    comodos: dict[str, dict] = {}
    for room_id in rooms:
        span = entry_of(room_id)
        if span is None:
            continue
        a, b = span
        # o rumo de quem entra: para onde a câmera olhava logo depois da passagem, pesando os quadros de câmera firme — o meio de
        # uma virada rápida pesa pouco. Se depois da passagem quase nada ficou firme (o trecho do roteiro é aproximado, ±2 s, e
        # pode começar no meio de uma virada), entra também o 1,5 s de antes, com peso menor…
        sel = window(a, min(b, a + 2.5))
        before_w = 0.5
        if climbed(room_id):
            # chegando por uma escada, "quem entra" é quem termina de subir: o rumo do último lance, no fim do trecho da escada.
            # O roteiro marca o cômodo de cima quando ele aparece — às vezes segundos depois, já virando para uma das portas
            sel = window(a - 4.0, a + 0.5)
            before_w = 1.0
        elif float(steady[sel].sum()) / fps < 0.8:
            sel = window(a - 1.5, min(b, a + 2.5))
        head, spread = _circmean(rumo[sel], steady[sel] * np.where(ts[sel] < a, before_w, 1.0))
        # …e para onde a pessoa andava ao cruzar a passagem, quando andava de verdade (é o corpo de "quem entra")
        j0, j1 = (int(np.clip(np.searchsorted(ts, v), 0, len(ts) - 1)) for v in ((a - 3.0, a) if climbed(room_id) else (a - 1.0, a + 2.0)))
        dist = math.hypot(float(px[j1] - px[j0]), float(pz[j1] - pz[j0]))
        # voto secundário (no máximo metade do da câmera): a direção do andar sai da matriz essencial, mais ruidosa
        w_move = 0.5 * (min(1.0, max(0.0, (dist - 0.8) / 1.2)) * min(1.0, max(0.0, (float(walking[j0:j1 + 1].mean()) - 0.4) / 0.3))) if j1 > j0 else 0.0
        c_agree = 1.0
        if w_move > 0.0:
            moving = math.degrees(math.atan2(float(px[j1] - px[j0]), -float(pz[j1] - pz[j0])))
            head, _sp = _circmean(np.array([head, moving]), np.array([1.0, w_move]))
            if abs(_wrap(moving - head)) > 35.0:
                c_agree = 0.7  # a câmera olhava para um lado e a pessoa andava para outro
        # confiança: o rumo firme na entrada, o rastreio sem perdas por perto e a grade da casa medida perto dali
        near = window(max(float(ts[0]), a - 6.0), a + 2.0)
        c_track = float(ok[near].mean())
        c_steady = math.exp(-((spread / 25.0) ** 2))
        c_lock = 0.55 + 0.45 * float(lock[window(a - 3.0, a + 3.0)].max())
        conf = max(0.0, min(1.0, c_track ** 2 * c_steady * c_lock * c_agree))
        i = int(np.clip(np.searchsorted(ts, a), 0, len(ts) - 1))
        walked = float(walking[: i + 1].sum() / fps)
        comodos[room_id] = {"rumo": round(float(_wrap(head)), 1), "entrada": [round(float(px[i] * scale), 2), round(float(pz[i] * scale), 2)],
                            "confianca": round(conf, 2), "t": round(a, 2), "deriva": round(float(np.average(drift[sel], weights=steady[sel])), 1)}
        if walked <= 0.0 and i > i0:
            comodos[room_id]["entrada"] = None
    _segments(comodos, ts, ok)
    viradas = []
    for (_a0, _b0, r0), (a1, _b1, r1) in zip(spans, spans[1:]):
        if r0 == r1:
            continue
        t = a1
        before, sp0 = heading(window(t - 2.5, t - 0.3), rumo)
        after, sp1 = heading(window(t + 0.3, t + 2.5), rumo)
        turn = {"t": round(t, 2), "de": r0, "para": r1, "graus": round(float(_wrap(after - before)), 1),
                "antes": round(float(_wrap(before)), 1), "depois": round(float(_wrap(after)), 1),
                "firme": round(math.exp(-(((sp0 + sp1) / 2.0 / 25.0) ** 2)), 2)}
        if r0 in comodos and r1 in comodos:
            # "graus" é a virada ali na passagem (de para onde se olhava antes dela para onde se olhou depois); entre os rumos de
            # entrada dos dois cômodos pode haver mais (a pessoa virou dentro do primeiro antes de sair)
            turn["entre_entradas"] = round(float(_wrap(comodos[r1]["rumo"] - comodos[r0]["rumo"])), 1)
        viradas.append(turn)
    step = max(1, int(math.ceil(len(ts) / MAX_POINTS)))
    caminho = [[round(float(ts[i]), 2), round(float(px[i]), 2), round(float(pz[i]), 2), round(float(_wrap(rumo[i])), 1)] for i in range(0, len(ts), step)]
    losses = int(data.get("perdas") or 0)
    obs = (f"rumos medidos no vídeo ({len(ts)} quadros a {float(data.get('fps') or FPS):g}/s, {losses} sem rastreio); "
           + ("norte = direção da grade da casa mais perto do rumo de entrada do primeiro cômodo" if grid is not None
              else "sem linhas da casa para achar a grade: norte = rumo de entrada do primeiro cômodo")
           + f"; posições em segundos de caminhada × {scale:g} m/s (velocidade típica, sem medida) — escala grosseira")
    return {"versao": VERSION, "fonte": "video", "comodos": comodos, "viradas": viradas, "caminho": caminho, "escala_m": scale, "obs": obs,
            "grade": grid is not None}


def compute(path: Path, outline: dict | None = None, **kw) -> dict:
    """Mede o vídeo e devolve o que se grava em analise/trajetoria.json: a medida + o contrato para o roteiro (se houver)."""
    data = measure(path, **kw)
    if outline:
        data["contrato"] = for_outline(data, outline)
    return data


def _main(argv: list[str] | None = None) -> int:
    import argparse
    import json

    ap = argparse.ArgumentParser(description="Mede as curvas do percurso num vídeo (sem rede).")
    ap.add_argument("video")
    ap.add_argument("--roteiro")
    ap.add_argument("-o", "--saida")
    args = ap.parse_args(argv)
    outline = json.loads(Path(args.roteiro).read_text(encoding="utf-8")) if args.roteiro else None
    t0 = time.monotonic()
    data = compute(Path(args.video), outline, progress=lambda f: print(f"\r{f * 100:5.1f}%", end="", flush=True))
    print(f"\n{time.monotonic() - t0:.1f} s")
    if args.saida:
        Path(args.saida).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    if "contrato" in data:
        for room_id, r in data["contrato"]["comodos"].items():
            print(room_id, r)
        for v in data["contrato"]["viradas"]:
            print(v)
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())


__all__ = ["TrajectoryError", "available", "camera_matrix", "camera_tags", "compute", "for_outline", "measure", "measure_frames"]
