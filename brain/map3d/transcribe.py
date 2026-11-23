"""A narração do vídeo, com os tempos: é ela que diz o nome de cada cômodo e o que o dono quer que apareça nele.

Dois motores, escolhidos por `ROBO_MAP3D_STT`:
- `openai`  a API de transcrição da OpenAI (`whisper-1`: devolve os trechos com início e fim). Precisa do `ffmpeg` para
            tirar o áudio do vídeo (um m4a pequeno, sem os metadados do vídeo — a localização do celular não vai junto) e da
            `OPENAI_API_KEY`;
- `local`   o faster-whisper do próprio Bip (extra `voice`): o áudio não sai de casa. Ele recebe o áudio já decodificado
            (float32, mono, 16 kHz — pelo ffmpeg ou, sem ele, pelo PyAV): o caminho do arquivo ele não abre com o PyAV 19;
- `auto`    OpenAI quando dá, senão local; `off` monta a casa só pelas imagens.
Com o perfil de privacidade em "só local", o motor da OpenAI sai da lista. A trava é conferida de novo antes de CADA trecho
de áudio sair (`cloud_ok` pode ser uma função): se o dono mudar o perfil no meio, o próximo trecho não sai e a transcrição
passa para o motor local.

Para a OpenAI vão só os TRECHOS COM VOZ, um por pedido (`speech_spans`, pelo silêncio entre eles): quem filma anda calado
boa parte do tempo, e com silêncios longos o whisper-1 marca falas inteiras como "sem voz" e inventa texto no silêncio. Em
pedaços, todas as falas voltam, com o tempo exato do corte — e só a fala é cobrada. Um trecho que falha tem uma segunda
chance; se falhar de novo, a narração segue sem ele (e o relatório diz quantos faltaram) — o motor só falha se TODOS falharem,
ou de uma vez num erro que se repetiria em todos (a chave recusada, o modelo que não existe, o crédito acabado).
O SDK não repete sozinho: quem repete é o código daqui, depois de conferir a trava.

Se nenhum funcionar, a análise segue sem narração (com um aviso): os cômodos ficam com nomes genéricos.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import threading
import unicodedata
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .errors import PRIVATE_AUDIO, Cancelled, PrivacyBlocked
from .video import extract_audio, ffmpeg_path, fmt_time

HOUSE_HINT = ("Narração de um passeio pela casa, cômodo por cômodo: garagem, sala de estar, sala de jantar, cozinha, corredor, quarto, "
              "suíte, banheiro, lavabo, lavanderia, área de serviço, varanda, quintal, churrasqueira, guarda-roupa, criado-mudo, rack, sofá.")
MAX_API_BYTES = 24 * 1024 * 1024
# os trechos com voz: o que fica abaixo do limiar por MIN_SILENCE_S é silêncio, medido na banda da voz (200 Hz a 3,5 kHz: o
# ronco do ventilador, o vento e os passos ficam de fora). A escada SOBE do limiar mais sensível: o primeiro que não acha "voz"
# em quase tudo (ruído de fundo) é o que separa as falas — assim a fala baixa entre falas altas não vira silêncio
NOISE_DB = (-50.0, -45.0, -40.0, -35.0, -30.0, -25.0, -20.0, -15.0)
VOICE_BAND = "highpass=f=200,lowpass=f=3500"
MIN_SILENCE_S = 0.7
JOIN_GAP_S = 1.2         # pausas mais curtas que isso não cortam a frase
PAD_S = 0.3              # folga em volta de cada trecho: o corte não come a primeira sílaba
MIN_SPEECH_S = 0.3       # mais curto que isso é estalo, não fala
MAX_SPAN_S = 90.0        # juntar pausas curtas não passa disso
MAX_PIECES = 150         # um vídeo longo e falado não vira centenas de pedidos
PIECE_WORKERS = 4
RETRY_WAIT_S = 2.0       # a segunda chance de um pedido que falhou vem depois disso (o Cancelar interrompe a espera)
SAMPLE_RATE = 16000
SILENCE_RE = re.compile(r"silence_(start|end): (-?[\d.]+)")
DURATION_RE = re.compile(r"Duration: (\d+):(\d+):([\d.]+)")


@dataclass
class Segment:
    t0: float
    t1: float
    text: str

    def to_dict(self) -> dict:
        return {"t0": round(self.t0, 2), "t1": round(self.t1, 2), "text": self.text}


def segments_from(data) -> list[Segment]:
    out = []
    for item in data or []:
        if isinstance(item, dict) and str(item.get("text") or "").strip():
            out.append(Segment(float(item.get("t0") or 0.0), float(item.get("t1") or 0.0), " ".join(str(item["text"]).split())))
    return out


def transcript_text(segments: list[Segment], ranges: list[list[float]] | None = None, margin_s: float = 3.0) -> str:
    """As falas, uma por linha, com o tempo na frente: `[1:05–1:12] agora a cozinha…`. Com `ranges`, só as desses trechos."""
    lines = []
    for seg in segments:
        if ranges is not None and not any(seg.t1 >= a - margin_s and seg.t0 <= b + margin_s for a, b in ranges):
            continue
        lines.append(f"[{fmt_time(seg.t0)}–{fmt_time(seg.t1)}] {seg.text}")
    return "\n".join(lines)


def local_available() -> bool:
    try:
        import faster_whisper  # noqa: F401

        return True
    except Exception:  # noqa: BLE001 - extra `voice` não instalado
        return False


def stt_plan(settings, *, cloud_ok: bool = True) -> tuple[list[str], str]:
    """(motores a tentar, na ordem; explicação para o painel). `cloud_ok=False` (perfil "só local"): o áudio não sai."""
    mode = str(getattr(settings, "map3d_stt", "auto") or "auto").lower()
    cloud = cloud_ok and bool(getattr(settings, "openai_api_key", None)) and bool(ffmpeg_path())
    local = local_available()
    if mode == "off":
        return [], "narração desligada (ROBO_MAP3D_STT=off): a casa é montada só pelas imagens"
    order = {"openai": ["openai"], "local": ["local"]}.get(mode, ["openai", "local"])
    engines = [e for e in order if (e == "openai" and cloud) or (e == "local" and local)]
    if engines:
        return engines, "narração por " + (f"{getattr(settings, 'map3d_stt_model', 'whisper-1')} (OpenAI)" if engines[0] == "openai" else "faster-whisper (neste notebook)")
    why = []
    if "openai" in order and not cloud_ok:
        why.append("o perfil de privacidade está em “só local”: o áudio não sai do notebook para a OpenAI")
    elif "openai" in order and not cloud:
        why.append("a transcrição da OpenAI precisa da OPENAI_API_KEY e do ffmpeg (brew install ffmpeg)")
    if "local" in order and not local:
        why.append("a transcrição local precisa do faster-whisper (pip install -e '.[voice]')")
    return [], "sem narração: " + "; ".join(why)


# ----------------------------------------------------------------------------- pequenos utilitários
def _pause(seconds: float, cancel: threading.Event | None) -> bool:
    """Espera `seconds`; True se a análise foi cancelada nesse meio-tempo (a espera acaba na hora)."""
    if cancel is None:
        threading.Event().wait(max(0.0, seconds))
        return False
    return cancel.wait(max(0.0, seconds))


def _cancellable(fn: Callable, cancel: threading.Event | None):
    """Roda `fn` numa thread e volta quando ela terminar ou quando o dono cancelar — o pedido no ar é abandonado (o prazo
    dele acaba com ele), o cancelamento não espera a resposta."""
    if cancel is None:
        return fn()
    box: dict = {}

    def target() -> None:
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 - devolvido para quem chamou
            box["error"] = exc

    th = threading.Thread(target=target, name="casa3d-narracao", daemon=True)
    th.start()
    while th.is_alive():
        if cancel.is_set():
            raise Cancelled("análise cancelada")
        th.join(0.2)
    if "error" in box:
        raise box["error"]
    return box["value"]


def _allowed_fn(cloud_ok: bool | Callable[[], bool]) -> Callable[[], bool]:
    """A trava do perfil como função (pode vir um valor fixo); na dúvida (a função quebrou), nada sai."""
    def allowed() -> bool:
        try:
            return bool(cloud_ok() if callable(cloud_ok) else cloud_ok)
        except Exception:  # noqa: BLE001
            return False

    return allowed


# ----------------------------------------------------------------------------- os trechos com voz
def _ffmpeg(args: list[str], cancel: threading.Event | None) -> tuple[int, str]:
    """Roda o ffmpeg e devolve (código de saída, stderr), parando se a análise for cancelada no meio."""
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, errors="replace")
    while True:
        try:
            _out, err = proc.communicate(timeout=0.5)  # repetir depois de um TimeoutExpired não perde nada do que já saiu
            return proc.returncode, err or ""
        except subprocess.TimeoutExpired:
            if cancel is not None and cancel.is_set():
                proc.kill()
                proc.communicate()
                raise Cancelled("análise cancelada") from None


def _detect(ffmpeg: str, audio: Path, noise_db: float, cancel: threading.Event | None) -> tuple[list[tuple[float, float]], float] | None:
    """(trechos com voz sem retoque, duração do áudio) num limiar de ruído, medido na banda da voz; None se o ffmpeg falhou."""
    code, err = _ffmpeg([ffmpeg, "-hide_banner", "-nostats", "-nostdin", "-i", str(audio), "-af",
                         f"{VOICE_BAND},silencedetect=noise={noise_db:g}dB:d={MIN_SILENCE_S:g}", "-f", "null", "-"], cancel)
    m = DURATION_RE.search(err)
    duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 0.0
    if code != 0 or duration <= 0:
        return None
    spans, cursor, silent = [], 0.0, False
    for kind, value in SILENCE_RE.findall(err):
        v = min(duration, max(0.0, float(value)))
        if kind == "start":
            if not silent and v - cursor >= MIN_SPEECH_S:
                spans.append((cursor, v))
            silent = True
        else:
            cursor, silent = v, False
    if not silent and duration - cursor >= MIN_SPEECH_S:  # terminou falando
        spans.append((cursor, duration))
    return spans, duration


def _noisy(spans: list[tuple[float, float]], duration: float) -> bool:
    return sum(b - a for a, b in spans) > 0.85 * duration


def _shape(spans: list[tuple[float, float]], duration: float) -> list[tuple[float, float]]:
    """Junta as frases cortadas por pausas curtas, limita a quantidade de pedidos e dá uma folga em volta de cada trecho."""
    merged: list[list[float]] = []
    for a, b in spans:
        if merged and a - merged[-1][1] < JOIN_GAP_S and b - merged[-1][0] <= MAX_SPAN_S:
            merged[-1][1] = b
        else:
            merged.append([a, b])
    while len(merged) > MAX_PIECES:  # um vídeo longo e falado: junta os vizinhos mais próximos
        k = min(range(len(merged) - 1), key=lambda i: merged[i + 1][0] - merged[i][1])
        merged[k][1] = merged.pop(k + 1)[1]
    out: list[tuple[float, float]] = []
    for a, b in merged:
        a = max(0.0, a - PAD_S, out[-1][1] if out else 0.0)  # a folga não invade o trecho anterior (palavra repetida)
        out.append((a, min(duration, b + PAD_S)))
    return out


def speech_spans(audio: Path, *, cancel: threading.Event | None = None) -> list[tuple[float, float]] | None:
    """Os trechos com voz da narração, [(início, fim)] em segundos, achados pelo silêncio entre eles (ffmpeg silencedetect na
    banda da voz). A escada de limiares sobe do mais sensível: no primeiro que não dá "voz" em quase tudo (o ruído de fundo
    passa do limiar), aqueles são os trechos. [] = não há voz nenhuma (nada passou nem do limiar mais sensível); None = não deu
    para separar — sem ffmpeg, ruído em todos os limiares, ou a voz que some dentro do ruído (o limiar que passa do ruído já
    passa da voz) — aí o áudio vai inteiro, como antes."""
    ffmpeg = ffmpeg_path()
    if not ffmpeg:
        return None
    for k, noise in enumerate(NOISE_DB):
        got = _detect(ffmpeg, audio, noise, cancel)
        if got is None:
            return None
        spans, duration = got
        if not spans:
            return [] if k == 0 else None
        if not _noisy(spans, duration):
            return _shape(spans, duration)
    return None


def _cut(audio: Path, a: float, b: float, out: Path, cancel: threading.Event | None) -> Path | None:
    ffmpeg = ffmpeg_path()
    code, _err = _ffmpeg([ffmpeg, "-v", "error", "-nostdin", "-y", "-ss", f"{a:.3f}", "-to", f"{b:.3f}", "-i", str(audio),
                          "-map_metadata", "-1", "-map_chapters", "-1",  # o pedaço leva só o som: nada da localização ou do aparelho
                          "-ac", "1", "-ar", "16000", "-c:a", "aac", "-b:a", "40k", str(out)], cancel)
    return out if code == 0 and out.exists() and out.stat().st_size > 0 else None


# ----------------------------------------------------------------------------- o que o whisper devolve
def _norm(text: str) -> str:
    t = unicodedata.normalize("NFD", str(text or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", t).split())


# o que o whisper "ouve" num pedaço só de ruído: as despedidas e os créditos das legendas com que ele foi treinado
_INVENTED = tuple(_norm(p) for p in ("obrigado", "obrigada", "tchau", "legendas pela comunidade amara.org", "se inscreva no canal", "inscreva-se",
                                     "até a próxima", "música", "aplausos", "risos"))
_HINT = f" {_norm(HOUSE_HINT)} "


def _invented(text: str) -> bool:
    """O texto é só uma das frases que o whisper inventa no silêncio (ou ela repetida: "tchau, tchau"), ou o eco da dica do
    pedido (seis palavras ou mais copiadas de HOUSE_HINT)?"""
    words = _norm(text).split()
    if not words:
        return True
    for phrase in _INVENTED:
        said = phrase.split()
        if len(words) % len(said) == 0 and words == said * (len(words) // len(said)):
            return True
    return len(words) >= 6 and f" {' '.join(words)} " in _HINT


def _keep(seg, text: str) -> bool:
    """Fica tudo o que tem palavra — menos o que o próprio whisper descartaria: "sem voz" com pouca confiança no texto
    (no_speech_prob > 0,6 E avg_logprob < −1) ou texto repetitivo demais (alucinação), e as frases que ele inventa no ruído.
    Olhar só o no_speech_prob joga fora falas perfeitas que vêm depois de um silêncio longo."""
    if not re.search(r"\w", text) or _invented(text):
        return False
    nsp = float(getattr(seg, "no_speech_prob", 0.0) or 0.0)
    logprob = float(getattr(seg, "avg_logprob", 0.0) or 0.0)
    ratio = float(getattr(seg, "compression_ratio", 0.0) or 0.0)
    return not (nsp > 0.6 and logprob < -1.0) and ratio <= 2.4


def _segments(res, offset: float, end: float | None) -> list[Segment]:
    """Os trechos de uma resposta da transcrição, com os tempos no relógio do vídeo (`offset` = onde o pedaço começa)."""
    out = []
    for seg in getattr(res, "segments", None) or []:
        text = " ".join(str(getattr(seg, "text", "") or "").split())
        if not _keep(seg, text):
            continue
        t0, t1 = offset + float(getattr(seg, "start", 0.0) or 0.0), offset + float(getattr(seg, "end", 0.0) or 0.0)
        if end is not None:
            t1 = min(t1, end)
        out.append(Segment(min(t0, t1), t1, text))
    whole = " ".join(str(getattr(res, "text", "") or "").split())
    if not getattr(res, "segments", None) and re.search(r"\w", whole) and not _invented(whole):  # modelo que não devolve trechos: o pedaço inteiro
        out.append(Segment(offset, end if end is not None else offset + float(getattr(res, "duration", 0.0) or 0.0), whole))
    return out


# ----------------------------------------------------------------------------- o motor da OpenAI
def _piece_timeout(seconds: float) -> float:
    """O prazo de um pedido: proporcional ao áudio (30 s + 2× a duração, até 2 min) — um pedido pendurado não segura a análise."""
    return min(120.0, 30.0 + 2.0 * max(0.0, seconds))


def _whole_timeout(seconds: float) -> float:
    return min(900.0, 120.0 + 2.0 * max(0.0, seconds))


def _ask(client, path: Path, settings, timeout: float):
    with path.open("rb") as fh:
        return client.audio.transcriptions.create(model=getattr(settings, "map3d_stt_model", "whisper-1"), file=fh, response_format="verbose_json",
                                                  timestamp_granularities=["segment"], language=getattr(settings, "stt_language", "pt") or "pt",
                                                  prompt=HOUSE_HINT, timeout=timeout)


def _fatal(exc: BaseException) -> bool:
    """Um erro que se repete em todo trecho — a chave recusada (401), sem permissão (403), o modelo ou o endereço que não existe
    (404), o crédito acabado: repetir o pedido, ou mandar os outros trechos, só gastaria pedidos e minutos. O motor para ali."""
    return getattr(exc, "status_code", None) in (401, 403, 404) or getattr(exc, "code", None) == "insufficient_quota"


def _twice(send: Callable, gate: Callable[[], None], cancel: threading.Event | None, run: Callable[[Callable], object]):
    """Um pedido com uma segunda chance depois de uma espera curta. A trava (e o cancelamento) é conferida antes de cada envio."""
    for attempt in (1, 2):
        gate()
        try:
            return run(send)
        except (Cancelled, PrivacyBlocked):
            raise
        except Exception as exc:  # noqa: BLE001 - rede, limite, servidor: uma segunda chance
            if attempt == 2 or _fatal(exc):
                raise
            if _pause(RETRY_WAIT_S, cancel):
                raise Cancelled("análise cancelada") from None
    raise AssertionError("inalcançável")


def _openai(video: Path, work_dir: Path, settings, cancel: threading.Event | None, progress: Callable[[float], None] | None,
            allowed: Callable[[], bool], report: dict, duration: float = 0.0) -> list[Segment]:
    from openai import OpenAI

    def gate() -> None:
        if cancel is not None and cancel.is_set():
            raise Cancelled("análise cancelada")
        if not allowed():
            raise PrivacyBlocked(PRIVATE_AUDIO)

    gate()
    audio = extract_audio(video, Path(work_dir) / "narracao.m4a", cancel=cancel)
    if audio is None:  # o serviço só chega aqui quando o ffprobe viu a trilha de áudio: é falha, não "sem áudio" (fica para tentar de novo)
        raise RuntimeError("o ffmpeg não conseguiu tirar o áudio do vídeo")
    # sem repetição automática do SDK: ela reenviaria o áudio sem passar pela trava — quem repete é `_twice`
    client = OpenAI(api_key=settings.openai_api_key, base_url=getattr(settings, "cloud_base_url", None), timeout=120.0, max_retries=0)
    spans = speech_spans(audio, cancel=cancel)
    if spans is not None and not spans:
        report.update(pieces=0, missing=0)
        return []  # só silêncio: nada a transcrever (nem a pagar)
    if spans is None:  # não deu para separar as falas: o áudio inteiro, num pedido só
        if audio.stat().st_size > MAX_API_BYTES:
            raise RuntimeError("o áudio passou do limite da API de transcrição (vídeo muito longo)")
        res = _twice(lambda: _ask(client, audio, settings, _whole_timeout(duration or 600.0)), gate, cancel, lambda f: _cancellable(f, cancel))
        report.update(pieces=1, missing=0)
        return _segments(res, 0.0, None)
    pieces = Path(tempfile.mkdtemp(prefix="falas-", dir=str(work_dir)))
    done, lock = [0], threading.Lock()
    gone = threading.Event()  # o motor já voltou (cancelado, travado ou com erro): quem ainda estava no ar não mexe no andamento

    def one(k: int, a: float, b: float) -> tuple[list[Segment], str | None]:
        """Um trecho: (falas, erro). Só o cancelamento, a trava e o erro que se repetiria em todo trecho sobem; uma falha vira um
        trecho que faltou."""
        try:
            gate()  # antes de cortar: com o perfil em "só local", o trecho nem é recortado
            piece = _cut(audio, a, b, pieces / f"{k:04d}.m4a", cancel)
            if piece is None:
                raise RuntimeError("o ffmpeg não conseguiu recortar o trecho")
            segs, error = _segments(_twice(lambda: _ask(client, piece, settings, _piece_timeout(b - a)), gate, cancel, lambda f: f()), a, b), None
        except (Cancelled, PrivacyBlocked):
            raise
        except Exception as exc:  # noqa: BLE001
            if _fatal(exc):
                raise
            segs, error = [], f"{type(exc).__name__}: {str(exc)[:160]}"
        if progress is not None:
            with lock:
                if not gone.is_set():  # (a resposta atrasada de um trabalho cancelado mexia no andamento do próximo)
                    done[0] += 1
                    progress(done[0] / len(spans))
        return segs, error

    pool = ThreadPoolExecutor(max_workers=PIECE_WORKERS, thread_name_prefix="casa3d-fala")
    futures = [pool.submit(one, k, a, b) for k, (a, b) in enumerate(spans)]
    try:
        pending = set(futures)
        while pending:  # um laço curto que olha o Cancelar: os pedidos no ar não seguram o cancelamento
            if cancel is not None and cancel.is_set():
                raise Cancelled("análise cancelada")
            finished, pending = wait(pending, timeout=0.2, return_when=FIRST_COMPLETED)
            for fut in finished:
                if fut.exception() is not None:
                    raise fut.exception()
    finally:
        with lock:
            gone.set()
        pool.shutdown(wait=False, cancel_futures=True)  # os que não começaram nem saem; os que estão no ar são abandonados
        shutil.rmtree(pieces, ignore_errors=True)
    parts = [fut.result() for fut in futures]
    failed = [error for _segs, error in parts if error]
    report.update(pieces=len(spans), missing=len(failed))
    if len(failed) == len(spans):
        raise RuntimeError(f"nenhum dos {len(spans)} trechos da narração voltou ({failed[-1]})")
    return [seg for segs, _error in parts for seg in segs]


# ----------------------------------------------------------------------------- o motor local
def _pcm_ffmpeg(ffmpeg: str, source: Path, cancel: threading.Event | None) -> np.ndarray:
    proc = subprocess.Popen([ffmpeg, "-v", "error", "-nostdin", "-i", str(source), "-vn", "-sn", "-dn", "-map_metadata", "-1",
                             "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "f32le", "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    chunks: list[bytes] = []
    try:
        assert proc.stdout is not None
        while True:
            if cancel is not None and cancel.is_set():
                raise Cancelled("análise cancelada")
            data = proc.stdout.read1(1 << 18)
            if not data:
                break
            chunks.append(data)
        code = proc.wait(timeout=30)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)
    raw = b"".join(chunks)
    if code != 0 and not raw:
        raise RuntimeError("o ffmpeg não conseguiu tirar o áudio do vídeo")
    return np.frombuffer(raw[: len(raw) // 4 * 4], dtype=np.float32).copy()


def _pcm_av(source: Path, cancel: threading.Event | None) -> np.ndarray:
    """O mesmo sem o ffmpeg: o PyAV direto (sem o `metadata_errors`, que o PyAV 19 não aceita mais)."""
    import av

    out: list[np.ndarray] = []
    with av.open(str(source)) as container:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            return np.zeros(0, dtype=np.float32)
        resampler = av.AudioResampler(format="flt", layout="mono", rate=SAMPLE_RATE)
        frames = container.decode(stream)
        while True:
            if cancel is not None and cancel.is_set():
                raise Cancelled("análise cancelada")
            try:
                frame = next(frames)
            except StopIteration:
                break
            except av.error.InvalidDataError:  # um pedaço estragado no meio: segue com o resto
                continue
            out.extend(piece.to_ndarray().reshape(-1) for piece in resampler.resample(frame))
        out.extend(piece.to_ndarray().reshape(-1) for piece in resampler.resample(None))  # o que ficou no resampler
    return np.concatenate(out).astype(np.float32, copy=False) if out else np.zeros(0, dtype=np.float32)


def decode_audio(source: Path, cancel: threading.Event | None = None) -> np.ndarray:
    """O áudio do vídeo em float32, mono, 16 kHz — o que o faster-whisper recebe (pelo ffmpeg; sem ele, pelo PyAV)."""
    ffmpeg = ffmpeg_path()
    return _pcm_ffmpeg(ffmpeg, Path(source), cancel) if ffmpeg else _pcm_av(Path(source), cancel)


def _local(video: Path, work_dir: Path, settings, duration: float, progress: Callable[[float], None] | None,
           cancel: threading.Event | None, report: dict | None = None) -> list[Segment]:
    from faster_whisper import WhisperModel

    report = report if report is not None else {}
    audio = decode_audio(video, cancel)
    if audio.size == 0:
        report["no_audio"] = True
        return []
    name = getattr(settings, "map3d_stt_local_model", None) or getattr(settings, "stt_model", "small") or "small"
    model = WhisperModel(name, device="auto", compute_type="int8")
    segments, _info = model.transcribe(audio, language=getattr(settings, "stt_language", "pt") or "pt", vad_filter=True, beam_size=5,
                                       initial_prompt=HOUSE_HINT)
    total = duration or audio.size / SAMPLE_RATE
    out = []
    for seg in segments:
        if cancel is not None and cancel.is_set():
            raise Cancelled("análise cancelada")
        text = " ".join((seg.text or "").split())
        if text and _keep(seg, text):
            out.append(Segment(float(seg.start), float(seg.end), text))
        if progress is not None and total > 0:
            progress(min(1.0, float(seg.end) / total))
    report.update(pieces=1, missing=0)
    return out


# ----------------------------------------------------------------------------- a transcrição
def transcribe(video: Path, work_dir: Path, settings, *, duration: float = 0.0, progress: Callable[[float], None] | None = None,
               cancel: threading.Event | None = None, log: Callable[[str], None] | None = None,
               cloud_ok: bool | Callable[[], bool] = True, report: dict | None = None) -> tuple[list[Segment], str]:
    """→ (trechos, motor usado). Motor "" = sem narração (o porquê vai para `log`).

    `cloud_ok`: a trava do perfil de privacidade — um valor ou uma FUNÇÃO, conferida de novo antes de cada trecho de áudio
    sair; se ela fechar no meio, o motor da OpenAI para (PrivacyBlocked) e a transcrição passa ao motor local, se houver.
    `report` (opcional) volta preenchido: `pieces` (pedidos), `missing` (trechos que não voltaram), `complete` (veio inteira
    de um motor que funcionou) e `no_audio` (o vídeo não tem áudio) — é o que o serviço grava para saber se reaproveita."""
    allowed = _allowed_fn(cloud_ok)
    out = report if report is not None else {}
    out.clear()
    engines, why = stt_plan(settings, cloud_ok=allowed())
    say = log or (lambda _t: None)
    if not engines:
        say(why)
        out.update(complete=False, pieces=0, missing=0)
        return [], ""
    for k, engine in enumerate(engines):
        got: dict = {}
        try:
            if engine == "openai":
                segs = _openai(Path(video), Path(work_dir), settings, cancel, progress, allowed, got, duration)
            else:
                segs = _local(Path(video), Path(work_dir), settings, duration, progress, cancel, got)
        except Cancelled:
            raise
        except PrivacyBlocked as exc:
            say(f"{exc}" + (" — a transcrição passa para o motor local" if "local" in engines[k + 1:] else " — a casa segue sem a narração"))
            continue
        except Exception as exc:  # noqa: BLE001 - a análise não para por causa da narração
            say(f"a transcrição ({engine}) falhou: {type(exc).__name__}: {str(exc)[:200]}")
            continue
        missing, pieces = int(got.get("missing") or 0), int(got.get("pieces") or 0)
        if missing:
            say(f"{missing} de {pieces} trechos da narração não voltaram — a planta segue com o resto da fala; “Tentar de novo” ouve de novo")
        out.update(got, complete=missing == 0, engine=engine)
        return segs, engine
    out.update(complete=False)
    return [], ""
