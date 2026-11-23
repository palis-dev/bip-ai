"""Ler o vídeo da casa: os quadros mais nítidos de cada trecho, o áudio da narração e as folhas de contato.

Um vídeo de celular andando pela casa tem muito quadro borrado e muito quadro repetido. Aqui o vídeo é lido a poucos
quadros por segundo e, de cada janela de tempo, fica só o mais nítido (variância do laplaciano); quadros quase iguais ao
anterior (câmera parada) são pulados. O resultado — até `max_frames` JPEGs numerados com o tempo de cada um — é o que o
modelo de visão vê e o que o painel mostra como referência de cada cômodo.

Decodificação: `ffmpeg` (se estiver no PATH: rápido, gira o vídeo de celular sozinho e aguenta HEVC) ou OpenCV.
"""

from __future__ import annotations

import base64
import io
import json
import shutil
import subprocess
import threading
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from .errors import Cancelled, VideoError

VIDEO_EXT = (".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".3gp", ".mts", ".hevc")


@dataclass
class VideoInfo:
    duration: float
    width: int
    height: int
    fps: float
    has_audio: bool
    codec: str = ""
    size: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


def ffmpeg_path() -> str | None:
    return shutil.which("ffmpeg")


def ffprobe_path() -> str | None:
    return shutil.which("ffprobe")


def _cv2():
    try:
        import cv2

        return cv2
    except Exception:  # noqa: BLE001 - opcional (extra `sim`)
        return None


def _pil():
    try:
        from PIL import Image

        return Image
    except Exception:  # noqa: BLE001
        return None


def can_read_video() -> str | None:
    """None se dá para ler vídeo aqui; senão, o que falta (para o painel explicar)."""
    if _cv2() is None and not (ffmpeg_path() and _pil() is not None):
        return "falta o leitor de vídeo: instale o ffmpeg (brew install ffmpeg) ou o OpenCV (pip install -e '.[sim]')"
    return None


def fmt_time(t: float) -> str:
    t = max(0, int(round(t)))
    return f"{t // 60}:{t % 60:02d}"


# ----------------------------------------------------------------------------- informações do arquivo
def probe(path: Path) -> VideoInfo:
    path = Path(path)
    size = path.stat().st_size if path.exists() else 0
    if size <= 0:
        raise VideoError("o arquivo do vídeo está vazio")
    probe_bin = ffprobe_path()
    if probe_bin:
        try:
            out = subprocess.run([probe_bin, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
                                 capture_output=True, timeout=60, check=False)
            data = json.loads(out.stdout or b"{}")
        except (OSError, ValueError, subprocess.TimeoutExpired):
            data = {}
        video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
        if video is not None:
            w, h = int(video.get("width") or 0), int(video.get("height") or 0)
            rotation = 0
            for sd in video.get("side_data_list") or []:
                if "rotation" in sd:
                    rotation = int(float(sd["rotation"]))
            rotation = rotation or int(float((video.get("tags") or {}).get("rotate") or 0))
            if abs(rotation) % 180 == 90:
                w, h = h, w
            num_, _, den = str(video.get("avg_frame_rate") or "0/1").partition("/")
            fps = float(num_) / float(den or 1) if float(den or 1) else 0.0
            duration = float(video.get("duration") or (data.get("format") or {}).get("duration") or 0.0)
            if w and h and duration > 0:
                return VideoInfo(duration=duration, width=w, height=h, fps=fps or 30.0, codec=str(video.get("codec_name") or ""), size=size,
                                 has_audio=any(s.get("codec_type") == "audio" for s in data.get("streams", [])))
    cv2 = _cv2()
    if cv2 is None:
        raise VideoError("não consegui ler o vídeo: instale o ffmpeg (brew install ffmpeg)")
    cap = cv2.VideoCapture(str(path))
    try:
        if not cap.isOpened():
            raise VideoError("não consegui abrir o vídeo — o arquivo é mesmo um vídeo (mp4, mov…)?")
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0) or 30.0
        frames = float(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0)
        w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    finally:
        cap.release()
    if not w or not h or frames <= 0:
        raise VideoError("não consegui ler o vídeo — tente converter para mp4 (H.264)")
    return VideoInfo(duration=frames / fps, width=w, height=h, fps=fps, has_audio=True, size=size)  # sem ffprobe não dá para saber do áudio: tenta


# ----------------------------------------------------------------------------- quadros
def _fit(w: int, h: int, max_side: int) -> tuple[int, int]:
    scale = min(1.0, max_side / max(w, h))
    return max(2, int(w * scale) // 2 * 2), max(2, int(h * scale) // 2 * 2)


def _frames_ffmpeg(path: Path, info: VideoInfo, fps: float, max_side: int, cancel: threading.Event | None, hwaccel: bool) -> Iterator[tuple[float, np.ndarray]]:
    w, h = _fit(info.width, info.height, max_side)
    cmd = [ffmpeg_path() or "ffmpeg", "-v", "error", "-nostdin"]
    if hwaccel:
        cmd += ["-hwaccel", "auto"]
    cmd += ["-i", str(path), "-an", "-sn", "-vf", f"fps={fps:g},scale={w}:{h}", "-pix_fmt", "bgr24", "-f", "rawvideo", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    size = w * h * 3
    index = 0
    try:
        assert proc.stdout is not None
        while True:
            if cancel is not None and cancel.is_set():
                raise Cancelled("análise cancelada")
            buf = proc.stdout.read(size)
            if len(buf) < size:
                break
            yield index / fps, np.frombuffer(buf, dtype=np.uint8).reshape(h, w, 3)
            index += 1
    finally:
        proc.kill()
        proc.wait(timeout=10)


def _frames_cv2(path: Path, info: VideoInfo, fps: float, max_side: int, cancel: threading.Event | None) -> Iterator[tuple[float, np.ndarray]]:
    cv2 = _cv2()
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise VideoError("não consegui abrir o vídeo — tente converter para mp4 (H.264)")
    native = float(cap.get(cv2.CAP_PROP_FPS) or info.fps or 30.0) or 30.0
    step = max(1, int(round(native / fps)))
    index = 0
    try:
        while True:
            if cancel is not None and cancel.is_set():
                raise Cancelled("análise cancelada")
            if not cap.grab():
                break
            if index % step == 0:
                ok, frame = cap.retrieve()
                if ok and frame is not None:
                    h, w = frame.shape[:2]
                    nw, nh = _fit(w, h, max_side)
                    if (nw, nh) != (w, h):
                        frame = cv2.resize(frame, (nw, nh), interpolation=cv2.INTER_AREA)
                    yield index / native, frame
            index += 1
    finally:
        cap.release()


def iter_frames(path: Path, info: VideoInfo, *, fps: float = 2.0, max_side: int = 1280, cancel: threading.Event | None = None) -> Iterator[tuple[float, np.ndarray]]:
    """(tempo em s, imagem BGR) a `fps` quadros por segundo, já no tamanho pedido."""
    if ffmpeg_path():
        got = False
        for hw in (True, False):
            for item in _frames_ffmpeg(path, info, fps, max_side, cancel, hw):
                got = True
                yield item
            if got:
                return
    if _cv2() is not None:
        yield from _frames_cv2(path, info, fps, max_side, cancel)
        return
    raise VideoError("não consegui decodificar o vídeo — tente converter para mp4 (H.264)")


def _gray(bgr: np.ndarray) -> np.ndarray:
    small = bgr[::2, ::2].astype(np.float32)
    return small[..., 0] * 0.114 + small[..., 1] * 0.587 + small[..., 2] * 0.299


def sharpness(gray: np.ndarray) -> float:
    """Variância do laplaciano: alto = nítido, baixo = borrado (câmera andando) ou parede lisa."""
    lap = -4.0 * gray[1:-1, 1:-1] + gray[:-2, 1:-1] + gray[2:, 1:-1] + gray[1:-1, :-2] + gray[1:-1, 2:]
    return float(lap.var())


def _thumb(gray: np.ndarray) -> np.ndarray:
    h, w = gray.shape
    bh, bw = max(1, h // 12), max(1, w // 16)
    return gray[: bh * 12, : bw * 16].reshape(12, bh, 16, bw).mean(axis=(1, 3))


def write_jpeg(bgr: np.ndarray, path: Path, quality: int = 88) -> None:
    cv2 = _cv2()
    if cv2 is not None:
        if not cv2.imwrite(str(path), bgr, [int(cv2.IMWRITE_JPEG_QUALITY), quality]):
            raise VideoError("não consegui gravar um quadro do vídeo (disco cheio?)")
        return
    image = _pil()
    if image is None:
        raise VideoError("falta o OpenCV ou o Pillow para gravar os quadros (pip install -e '.[sim]')")
    image.fromarray(bgr[..., ::-1]).save(str(path), "JPEG", quality=quality)


def select_keyframes(path: Path, out_dir: Path, info: VideoInfo, *, max_frames: int = 240, min_gap_s: float = 1.0, sample_fps: float = 2.0,
                     max_side: int = 1280, progress: Callable[[float, int], None] | None = None,
                     cancel: threading.Event | None = None) -> list[dict]:
    """Grava em `out_dir` o quadro mais nítido de cada janela de tempo. Devolve [{"i", "t", "file", "sharp", "w", "h"}]."""
    out_dir = Path(out_dir)
    if out_dir.exists():
        shutil.rmtree(out_dir, ignore_errors=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    window = max(min_gap_s, info.duration / max(1, max_frames))
    frames: list[dict] = []
    best: tuple[float, float, np.ndarray, np.ndarray] | None = None  # (nitidez, t, imagem, miniatura)
    current = -1
    last_thumb: np.ndarray | None = None
    last_t = -1e9

    def flush() -> None:
        nonlocal best, last_thumb, last_t
        if best is None:
            return
        sharp, t, image, thumb = best
        best = None
        if last_thumb is not None and t - last_t < 6.0 and float(np.abs(thumb - last_thumb).mean()) < 2.2:
            return  # câmera parada: igual ao último guardado
        name = f"{len(frames) + 1:05d}.jpg"
        write_jpeg(image, out_dir / name)
        frames.append({"i": len(frames), "t": round(t, 2), "file": name, "sharp": round(sharp, 1), "w": int(image.shape[1]), "h": int(image.shape[0])})
        last_thumb, last_t = thumb, t

    for t, image in iter_frames(path, info, fps=sample_fps, max_side=max_side, cancel=cancel):
        gray = _gray(image)
        score = sharpness(gray)
        idx = min(int(t / window), max(0, max_frames - 1))  # vídeo mais longo do que o ffprobe disse: o fim cai na última janela
        if idx != current:
            flush()
            current = idx
            if progress is not None:
                progress(min(1.0, t / max(0.1, info.duration)), len(frames))
        if best is None or score > best[0]:
            best = (score, t, image.copy(), _thumb(gray))
    flush()
    if not frames:
        raise VideoError("não consegui tirar nenhum quadro do vídeo — o arquivo está inteiro?")
    (out_dir / "frames.json").write_text(json.dumps(frames), encoding="utf-8")
    return frames


def load_frames(frames_dir: Path) -> list[dict]:
    try:
        data = json.loads((Path(frames_dir) / "frames.json").read_text(encoding="utf-8"))
        return [f for f in data if isinstance(f, dict) and "file" in f and "t" in f]
    except (OSError, ValueError):
        return []


def pick_frames(frames: list[dict], ranges: list[list[float]], limit: int, *, margin_s: float = 0.0) -> list[dict]:
    """Até `limit` quadros dentro dos trechos, espalhados no tempo — de cada fatia, o mais nítido."""
    inside = [f for f in frames if any(a - margin_s <= f["t"] <= b + margin_s for a, b in ranges)]
    if len(inside) <= limit:
        return inside
    out = []
    for k in range(limit):
        chunk = inside[int(k * len(inside) / limit): int((k + 1) * len(inside) / limit)]
        if chunk:
            out.append(max(chunk, key=lambda f: f.get("sharp", 0.0)))
    return out


# ----------------------------------------------------------------------------- imagens para o modelo
def jpeg_b64(path: Path, max_side: int = 1024, quality: int = 82) -> str:
    """O quadro reduzido e em base64 (sem o prefixo data:), para o modelo de visão."""
    path = Path(path)
    cv2 = _cv2()
    if cv2 is not None:
        image = cv2.imread(str(path))
        if image is None:
            raise VideoError(f"quadro ilegível: {path.name}")
        h, w = image.shape[:2]
        scale = max_side / max(h, w)
        if scale < 1.0:
            image = cv2.resize(image, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".jpg", image, [int(cv2.IMWRITE_JPEG_QUALITY), quality])
        if not ok:
            raise VideoError("falha ao codificar um quadro")
        return base64.b64encode(buf.tobytes()).decode("ascii")
    image_mod = _pil()
    if image_mod is None:
        return base64.b64encode(path.read_bytes()).decode("ascii")
    with image_mod.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((max_side, max_side))
        out = io.BytesIO()
        im.save(out, "JPEG", quality=quality)
    return base64.b64encode(out.getvalue()).decode("ascii")


def contact_sheets(frames_dir: Path, frames: list[dict], *, cols: int = 4, rows: int = 3, cell_w: int = 384, max_sheets: int = 24) -> list[tuple[str, list[dict]]]:
    """Folhas de contato: grades de miniaturas, cada uma com o número do quadro e o tempo escritos no canto. É como o modelo
    enxerga o vídeo inteiro de uma vez para montar o roteiro. → [(jpeg em base64, quadros da folha)]. Precisa do Pillow."""
    image_mod = _pil()
    if image_mod is None or not frames:
        return []
    from PIL import ImageDraw, ImageFont

    per = cols * rows
    if len(frames) > per * max_sheets:  # vídeo longo: mantém a cobertura, espaçando os quadros
        frames = [frames[int(i * len(frames) / (per * max_sheets))] for i in range(per * max_sheets)]
    try:
        font = ImageFont.load_default(size=20)
    except TypeError:  # Pillow antigo
        font = ImageFont.load_default()
    ratio = (frames[0].get("h") or 9) / max(1, frames[0].get("w") or 16)
    cell_h = max(60, int(cell_w * ratio))
    if ratio > 1.2:  # vídeo em pé: células mais estreitas para a folha não ficar enorme
        cell_w, cell_h = int(cell_w * 0.62), int(cell_w * 0.62 * ratio)
    sheets: list[tuple[str, list[dict]]] = []
    for start in range(0, len(frames), per):
        chunk = frames[start:start + per]
        n_rows = (len(chunk) + cols - 1) // cols
        sheet = image_mod.new("RGB", (cols * cell_w + (cols + 1) * 6, n_rows * cell_h + (n_rows + 1) * 6), (18, 19, 22))
        draw = ImageDraw.Draw(sheet)
        for k, f in enumerate(chunk):
            x = 6 + (k % cols) * (cell_w + 6)
            y = 6 + (k // cols) * (cell_h + 6)
            try:
                with image_mod.open(Path(frames_dir) / f["file"]) as im:
                    sheet.paste(im.convert("RGB").resize((cell_w, cell_h)), (x, y))
            except OSError:
                continue
            label = f"#{f['i']}  {fmt_time(f['t'])}"
            box = draw.textbbox((0, 0), label, font=font)
            draw.rectangle((x, y, x + box[2] + 14, y + box[3] + 10), fill=(12, 12, 14))
            draw.text((x + 7, y + 3), label, fill=(255, 208, 92), font=font)
        out = io.BytesIO()
        sheet.save(out, "JPEG", quality=80)
        sheets.append((base64.b64encode(out.getvalue()).decode("ascii"), chunk))
    return sheets


# ----------------------------------------------------------------------------- áudio
def extract_audio(path: Path, out_path: Path, *, cancel: threading.Event | None = None) -> Path | None:
    """A narração em m4a mono de 16 kHz (pequeno: cabe no limite da API de transcrição). None sem ffmpeg ou sem áudio.
    Sem os metadados do vídeo: o celular grava neles a localização (GPS) e o aparelho — nada disso vai junto com o áudio."""
    ffmpeg = ffmpeg_path()
    if not ffmpeg:
        return None
    out_path = Path(out_path)
    out_path.unlink(missing_ok=True)
    proc = subprocess.Popen([ffmpeg, "-v", "error", "-nostdin", "-y", "-i", str(path), "-vn", "-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1",
                             "-ac", "1", "-ar", "16000", "-c:a", "aac", "-b:a", "40k", str(out_path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    while True:
        try:
            proc.wait(timeout=0.5)
            break
        except subprocess.TimeoutExpired:
            if cancel is not None and cancel.is_set():
                proc.kill()
                proc.wait(timeout=10)
                raise Cancelled("análise cancelada") from None
    if proc.returncode != 0 or not out_path.exists() or out_path.stat().st_size < 2000:
        out_path.unlink(missing_ok=True)
        return None
    return out_path
