"""As casas salvas, o envio do vídeo e o trabalho de análise — o que as rotas `/api/casa3d…` e a ferramenta `mapa_casa` usam.

Cada casa é uma pasta em `<pasta da memória>/casa3d/<id>/`:

    meta.json          nome, datas, de que vídeo veio, estado da análise, uso do modelo
    plan.json          a planta (schema.py) — é o que o visualizador desenha e o editor grava
    video.mp4          o vídeo enviado (pode ser apagado depois; os quadros ficam)
    frames/            os quadros mais nítidos (00001.jpg…) + frames.json
    transcricao.json   a narração com os tempos (e se ela veio inteira: só a completa é reaproveitada)
    analise/           o que o modelo respondeu: roteiro.json e comodo-<id>.json (uma análise interrompida continua daqui)
    historico/         as últimas versões da planta (desfazer um ajuste ruim)

O vídeo chega em pedaços (`start_upload` → `append_chunk`… → `finish_upload`): um arquivo de gigabytes pelo Wi‑Fi de casa
não recomeça do zero se a rede piscar. Só um trabalho roda por vez (analisar, reanalisar um cômodo, ajustar por texto), numa
thread própria; o andamento sai pelo barramento de eventos (`casa3d`).

"Remontar" (`analyze(redo="montagem")`) monta a planta de novo a partir do roteiro e dos croquis guardados em analise/ — sem
vídeo, quadros nem narração e sem pergunta nenhuma ao modelo (custo zero): é como uma correção da montagem chega a uma casa
já analisada.
"""

from __future__ import annotations

import json
import re
import secrets
import shutil
import threading
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

# PrivacyBlocked, PRIVATE_ONLY e o teste de "servidor de visão em casa" moram em errors.py e vision.py; daqui continuam valendo
from .errors import PRIVATE_ONLY, Cancelled, MapError, PrivacyBlocked  # noqa: F401
from .schema import normalize_plan, plan_stats, text
from .vision import cloud_model, local_endpoint as _local_endpoint, vision_base_url

CHUNK = 8 * 1024 * 1024
ID_RE = re.compile(r"[0-9a-f]{8}")
ROOM_ID_RE = re.compile(r"[a-z0-9_]{1,64}")  # os ids de cômodo do roteiro (schema.slug): nada de "../" no nome do croqui
HISTORY = 20
REDO = ("faltantes", "modelo", "tudo", "montagem")
NO_SKETCHES = ("esta casa não tem os croquis do modelo guardados (analise/) — para montar a planta de novo sem custo é preciso que o vídeo "
               "tenha sido analisado antes")
STAGES = (("video", "Lendo o vídeo", 0.03), ("quadros", "Separando os quadros mais nítidos", 0.14),
          ("trajetoria", "Medindo as curvas do percurso no vídeo", 0.06), ("narracao", "Ouvindo a narração", 0.12),
          ("roteiro", "Entendendo o percurso pela casa", 0.16), ("comodos", "Descrevendo cada cômodo", 0.41), ("montagem", "Montando a planta 3D", 0.08))
TRAJECTORY = "trajetoria.json"  # em analise/: as curvas medidas no vídeo (trajectory.py) — locais, sem custo; sobrevivem a "refazer o modelo"
PRICES = {"claude-fable-5-2": (8.0, 40.0), "claude-fable-5-1": (10.0, 50.0), "claude-opus-5-5": (4.0, 20.0), "claude-sonnet-5-5": (2.0, 10.0)}  # US$ por 1 M tokens


class NotFound(MapError):
    pass


class Busy(MapError):
    pass


def _read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _narration_done(data: Any) -> bool:
    """A transcrição guardada pode ser reaproveitada? Só a que veio inteira de um motor que funcionou, ou a de um vídeo sem
    áudio. As gravadas antes do campo `completa`: um motor anotado quer dizer que todas as falas voltaram (até então um trecho
    que falhava derrubava o motor inteiro, e o motor ficava vazio)."""
    if not isinstance(data, dict) or not isinstance(data.get("segments"), list):
        return False
    if data.get("sem_audio") is True:
        return True
    if "completa" in data:
        return data["completa"] is True
    return bool(data.get("engine"))


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # um temporário por gravação: com um nome fixo, duas threads gravando o mesmo meta.json trocavam o arquivo uma da outra
    # (a segunda achava o temporário já movido: FileNotFoundError)
    tmp = path.with_name(f"{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


class _CloudGate:
    """O modelo de visão com a trava do perfil de privacidade, conferida antes de CADA pergunta: o dono pode passar o Bip
    para "só local" no meio de uma análise, e daí em diante nenhum quadro sai. A trava também vai para dentro do modelo
    (`allowed`), que a confere antes de cada envio que faz por conta própria — a troca de Responses para Chat da OpenAI."""

    def __init__(self, vision, allowed: Callable[[], bool]) -> None:
        self._vision, self._allowed = vision, allowed
        if hasattr(vision, "allowed"):
            vision.allowed = allowed

    def __getattr__(self, name: str):
        return getattr(self._vision, name)

    def ask(self, *args, **kwargs):
        if not self._allowed():
            raise PrivacyBlocked(PRIVATE_ONLY)
        return self._vision.ask(*args, **kwargs)


class MapService:
    def __init__(self, settings, root: Path, *, publish: Callable[..., Any] | None = None, vision_factory: Callable[[Any], Any] | None = None) -> None:
        self.s = settings
        self.root = Path(root)
        self.publish = publish or (lambda _kind, _data, keep=True: None)
        self.vision_factory = vision_factory
        # o perfil de privacidade do Bip (brain/tools liga em agent.profile.allows_cloud): no "só local", nenhum quadro do vídeo
        # vai ao modelo de visão e o áudio só é transcrito no notebook
        self.cloud_allowed: Callable[[], bool] = lambda: True
        self._lock = threading.RLock()
        self._uploads: dict[str, dict] = {}
        self._job: dict | None = None
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_tick = 0.0

    # ------------------------------------------------------------------ pastas
    def _dir(self, mid: str) -> Path:
        if not ID_RE.fullmatch(mid or ""):
            raise NotFound("casa não encontrada")
        path = self.root / mid
        if not (path / "meta.json").exists():
            raise NotFound("casa não encontrada")
        return path

    def _meta(self, mid: str) -> dict:
        meta = _read_json(self._dir(mid) / "meta.json", None)
        if not isinstance(meta, dict):
            raise NotFound("casa não encontrada")
        return meta

    def _save_meta(self, meta: dict) -> None:
        meta["updated"] = time.time()
        _write_json(self.root / meta["id"] / "meta.json", meta)

    def _config(self) -> dict:
        data = _read_json(self.root / "config.json", {})
        return data if isinstance(data, dict) else {}

    # ------------------------------------------------------------------ o que o painel vê
    def status(self) -> dict:
        """O que está disponível nesta máquina para analisar um vídeo (modelo de visão, leitor de vídeo, narração)."""
        from .transcribe import stt_plan
        from .video import can_read_video, ffmpeg_path
        from .vision import vision_status

        vision = vision_status(self.s) if self.vision_factory is None else {"available": True, "provider": "teste", "model": "teste", "reason": ""}
        # "local": a análise não sai do notebook (o servidor de visão configurado é da rede de casa) — a tela não chama isso de nuvem
        vision = {**vision, "local": self._endpoint_local()}
        cloud_ok = self._cloud_ok()
        if vision["available"] and not cloud_ok and self._vision_leaves():
            vision = {**vision, "available": False, "reason": PRIVATE_ONLY}
        video_missing = can_read_video()
        _engines, stt = stt_plan(self.s, cloud_ok=cloud_ok)
        return {"enabled": bool(getattr(self.s, "map3d_enabled", True)), "vision": vision, "video": {"ok": video_missing is None, "reason": video_missing or ""},
                "stt": stt, "cloud": cloud_ok, "ffmpeg": bool(ffmpeg_path()), "max_upload_gb": float(getattr(self.s, "map3d_max_upload_gb", 8.0)),
                "ready": bool(vision["available"] and video_missing is None), "chunk": CHUNK}

    def list(self) -> list[dict]:
        out = []
        if self.root.is_dir():
            for path in self.root.iterdir():
                if path.is_dir() and ID_RE.fullmatch(path.name):
                    meta = _read_json(path / "meta.json", None)
                    if isinstance(meta, dict):
                        out.append(self._public_meta(meta))
        out.sort(key=lambda m: -(m.get("updated") or 0))
        return out

    def _public_meta(self, meta: dict) -> dict:
        path = self.root / meta["id"]
        video = meta.get("video") or {}
        file = path / video["file"] if video.get("file") else None
        return {**{k: meta.get(k) for k in ("id", "name", "created", "updated", "demo", "status", "error", "notes", "stats", "analysis")},
                "video": {**{k: video.get(k) for k in ("name", "size", "duration", "width", "height")}, "stored": bool(file and file.exists())} if video else None,
                "frames": len(_read_json(path / "frames" / "frames.json", []) or []), "has_plan": (path / "plan.json").exists(),
                "principal": self.principal_id() == meta["id"]}

    def overview(self) -> dict:
        return {"maps": self.list(), "job": self.job(), "principal": self.principal_id(), "status": self.status()}

    def principal_id(self) -> str | None:
        """A casa que o Bip considera "a casa": a marcada pelo dono, senão a analisada mais recente (o exemplo só se for o que há)."""
        chosen = self._config().get("principal")
        if isinstance(chosen, str) and ID_RE.fullmatch(chosen) and (self.root / chosen / "plan.json").exists():
            return chosen
        best: tuple[int, float, str] | None = None
        if self.root.is_dir():
            for path in self.root.iterdir():
                if path.is_dir() and ID_RE.fullmatch(path.name) and (path / "plan.json").exists():
                    meta = _read_json(path / "meta.json", {}) or {}
                    key = (0 if meta.get("demo") else 1, float(meta.get("updated") or 0.0), path.name)
                    if best is None or key > best:
                        best = key
        return best[2] if best else None

    def principal_plan(self) -> tuple[dict, dict] | None:
        mid = self.principal_id()
        if mid is None:
            return None
        plan = _read_json(self.root / mid / "plan.json", None)
        return (self._meta(mid), plan) if isinstance(plan, dict) else None

    def get(self, mid: str) -> dict:
        meta = self._meta(mid)
        plan = _read_json(self._dir(mid) / "plan.json", None)
        return {"meta": self._public_meta(meta), "plan": plan, "history": len(list((self._dir(mid) / "historico").glob("plan-*.json")))}

    # ------------------------------------------------------------------ gravar / apagar
    def _store_plan(self, mid: str, plan: dict) -> dict:
        path = self._dir(mid)
        plan = normalize_plan(plan)
        current = path / "plan.json"
        if current.exists():
            hist = path / "historico"
            hist.mkdir(exist_ok=True)
            stamp = int(time.time() * 1000)
            while (hist / f"plan-{stamp}.json").exists():  # duas gravações no mesmo milissegundo não apagam uma versão
                stamp += 1
            shutil.copyfile(current, hist / f"plan-{stamp}.json")
            for old in sorted(hist.glob("plan-*.json"))[:-HISTORY]:
                old.unlink(missing_ok=True)
        _write_json(current, plan)
        meta = self._meta(mid)
        meta["stats"] = plan_stats(plan)
        meta["name"] = plan.get("name") or meta.get("name")
        self._save_meta(meta)
        return plan

    def save_plan(self, mid: str, plan: Any) -> dict:
        """Grava a planta editada no painel (normalizada). A versão anterior vai para o histórico."""
        with self._lock:
            if not isinstance(plan, dict) or not isinstance(plan.get("rooms"), list):
                raise MapError("planta inválida")
            if self._job_running(mid):
                raise Busy("esta casa está sendo analisada agora — espere terminar para editar")
            old = _read_json(self._dir(mid) / "plan.json", {}) or {}
            sent = plan.get("meta") if isinstance(plan.get("meta"), dict) else {}  # uma lista no lugar do meta derrubava a rota (500)
            keep_meta = {**(old.get("meta") or {}), **{k: v for k, v in sent.items() if k in ("warnings", "summary")}}
            # sem nome na planta enviada, a casa fica com o dela (a normalização poria "Minha casa" no lugar)
            name = plan.get("name") if text(plan.get("name"), 80) else (self._meta(mid).get("name") or old.get("name"))
            plan = self._store_plan(mid, {**plan, "name": name, "meta": keep_meta})
        self.publish("casa3d", {"kind": "mapa", "id": mid, "what": "plano"})
        return plan

    def undo(self, mid: str) -> dict:
        """Volta a planta para a versão anterior do histórico."""
        with self._lock:
            path = self._dir(mid)
            if self._job_running(mid):  # como gravar: o trabalho em andamento parte desta planta (e o cômodo dele pode sumir)
                raise Busy("esta casa está sendo analisada agora — espere terminar para voltar a versão")
            versions = sorted((path / "historico").glob("plan-*.json"))
            if not versions:
                raise MapError("não há versão anterior desta planta")
            plan = _read_json(versions[-1], None)
            if not isinstance(plan, dict):
                raise MapError("a versão anterior está ilegível")
            versions[-1].unlink(missing_ok=True)
            meta = self._meta(mid)
            # o nome não volta junto: trocar o nome não entra no histórico, então desfazer uma edição não desfaz o nome dado depois
            plan = normalize_plan({**plan, "name": meta.get("name") or plan.get("name")})
            _write_json(path / "plan.json", plan)
            meta["stats"] = plan_stats(plan)
            self._save_meta(meta)
        self.publish("casa3d", {"kind": "mapa", "id": mid, "what": "plano"})
        return plan

    def update(self, mid: str, *, name: str | None = None, notes: str | None = None, principal: bool | None = None) -> dict:
        with self._lock:
            meta = self._meta(mid)
            if name is not None and text(name, 80):
                meta["name"] = text(name, 80)
                meta.pop("auto_name", None)  # o dono deu nome: a próxima análise não troca pelo do roteiro
                plan = _read_json(self._dir(mid) / "plan.json", None)
                if isinstance(plan, dict):
                    plan["name"] = meta["name"]
                    _write_json(self._dir(mid) / "plan.json", plan)
            if notes is not None:
                meta["notes"] = text(notes, 1500)
            self._save_meta(meta)
            if principal is not None:
                cfg = self._config()
                if principal:
                    cfg["principal"] = mid
                elif cfg.get("principal") == mid:  # desmarcar outra casa não tira a marca da principal
                    cfg["principal"] = None
                _write_json(self.root / "config.json", cfg)
        self.publish("casa3d", {"kind": "mapa", "id": mid, "what": "meta"})
        return self._public_meta(self._meta(mid))

    def delete(self, mid: str) -> None:
        with self._lock:
            path = self._dir(mid)
            if self._job_running(mid):
                raise Busy("esta casa está sendo analisada agora — cancele a análise antes de apagar")
            shutil.rmtree(path, ignore_errors=True)
        self.publish("casa3d", {"kind": "mapa", "id": mid, "what": "apagada"})

    def delete_video(self, mid: str) -> dict:
        """Apaga só o arquivo do vídeo (libera espaço); os quadros e a planta ficam."""
        with self._lock:
            if self._job_running(mid):
                raise Busy("esta casa está sendo analisada agora")
            meta = self._meta(mid)
            file = (meta.get("video") or {}).get("file")
            if file:
                (self._dir(mid) / file).unlink(missing_ok=True)
            self._save_meta(meta)
        return self._public_meta(self._meta(mid))

    def _new_map(self, name: str, **extra) -> dict:
        self.root.mkdir(parents=True, exist_ok=True)
        mid = secrets.token_hex(4)
        while (self.root / mid).exists():
            mid = secrets.token_hex(4)
        (self.root / mid).mkdir()
        meta = {"id": mid, "name": text(name, 80) or "Minha casa", "created": time.time(), "status": "novo", "error": None, "notes": "", **extra}
        self._save_meta(meta)
        return meta

    def create_demo(self) -> dict:
        from .demo import demo_plan

        with self._lock:
            for existing in self.list():
                if existing.get("demo"):
                    return existing
            meta = self._new_map("Casa de exemplo", demo=True, status="pronto")
            self._store_plan(meta["id"], demo_plan())
        self.publish("casa3d", {"kind": "mapa", "id": meta["id"], "what": "nova"})
        return self._public_meta(self._meta(meta["id"]))

    def create_blank(self, name: str = "") -> dict:
        """Uma casa vazia, para quem quer desenhar à mão no editor."""
        with self._lock:
            meta = self._new_map(name or "Minha casa", status="pronto")
            self._store_plan(meta["id"], {"name": meta["name"], "rooms": [{"id": "sala", "name": "Sala", "type": "sala", "x": 0, "z": 0, "w": 4.0, "d": 4.0}],
                                          "openings": [{"kind": "porta", "room": "sala", "wall": "s", "offset": 2.0, "main": True}]})
        self.publish("casa3d", {"kind": "mapa", "id": meta["id"], "what": "nova"})
        return self._public_meta(self._meta(meta["id"]))

    # ------------------------------------------------------------------ envio do vídeo, em pedaços
    def start_upload(self, name: str, size: int) -> dict:
        from .video import VIDEO_EXT

        name = Path(str(name or "video.mp4")).name[:120] or "video.mp4"
        ext = Path(name).suffix.lower()
        if ext not in VIDEO_EXT:
            raise MapError(f"“{ext or name}” não parece um vídeo — envie um arquivo {', '.join(e[1:] for e in VIDEO_EXT[:5])}…")
        limit = int(float(getattr(self.s, "map3d_max_upload_gb", 8.0)) * 1024 ** 3)
        if size <= 0:
            raise MapError("arquivo vazio")
        if size > limit:
            raise MapError(f"o vídeo tem {size / 1024 ** 3:.1f} GB e o limite é {limit / 1024 ** 3:.0f} GB (ROBO_MAP3D_MAX_UPLOAD_GB) — filme em 1080p ou corte o vídeo")
        self.root.mkdir(parents=True, exist_ok=True)
        with self._lock:  # os restos de um envio interrompido (o Bip reiniciou no meio) saem ANTES da conta do espaço: eram eles
            self._sweep_uploads()  # que faltavam, e a limpeza, que vinha depois da recusa, nunca chegava a rodar
        free = shutil.disk_usage(self.root).free
        if free < size + 512 * 1024 ** 2:
            raise MapError(f"pouco espaço em disco: o vídeo tem {size / 1024 ** 3:.1f} GB e há {free / 1024 ** 3:.1f} GB livres")
        with self._lock:
            uid = secrets.token_hex(8)
            folder = self.root / "_envios" / uid
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "video.part").touch()
            self._uploads[uid] = {"id": uid, "name": name, "ext": ext, "size": int(size), "received": 0, "started": time.time(), "path": folder / "video.part"}
        return {"id": uid, "chunk": CHUNK, "received": 0}

    def _upload(self, uid: str) -> dict:
        up = self._uploads.get(uid)
        if up is None:
            raise NotFound("envio não encontrado (ou expirado) — comece de novo")
        return up

    def upload_state(self, uid: str) -> dict:
        up = self._upload(uid)
        return {"id": uid, "received": up["received"], "size": up["size"]}

    def append_chunk(self, uid: str, offset: int, chunks: Iterable[bytes]) -> dict:
        """Acrescenta um pedaço. `offset` tem de ser onde o arquivo parou — senão devolve onde parou, e o painel retoma dali."""
        up = self._upload(uid)
        lock = up.setdefault("lock", threading.Lock())
        with lock:
            if offset != up["received"]:
                return {"id": uid, "received": up["received"], "size": up["size"], "resync": True}
            with open(up["path"], "r+b") as fh:
                fh.seek(offset)
                written = 0
                for chunk in chunks:
                    if up["received"] + written + len(chunk) > up["size"]:
                        raise MapError("o envio passou do tamanho declarado do arquivo")
                    fh.write(chunk)
                    written += len(chunk)
                fh.truncate()
            up["received"] += written
        return {"id": uid, "received": up["received"], "size": up["size"]}

    async def append_stream(self, uid: str, offset: int, stream) -> dict:
        """O mesmo, lendo o corpo do pedido HTTP conforme chega (sem carregar o pedaço inteiro na memória)."""
        up = self._upload(uid)
        if offset != up["received"]:
            return {"id": uid, "received": up["received"], "size": up["size"], "resync": True}
        written = 0
        with open(up["path"], "r+b") as fh:
            fh.seek(offset)
            async for chunk in stream:
                if up["received"] + written + len(chunk) > up["size"]:
                    raise MapError("o envio passou do tamanho declarado do arquivo")
                fh.write(chunk)
                written += len(chunk)
            fh.truncate()
        up["received"] += written
        return {"id": uid, "received": up["received"], "size": up["size"]}

    def abort_upload(self, uid: str) -> None:
        with self._lock:
            up = self._uploads.pop(uid, None)
        if up is not None:
            shutil.rmtree(Path(up["path"]).parent, ignore_errors=True)

    def finish_upload(self, uid: str, *, name: str = "", notes: str = "", analyze: bool = True) -> dict:
        with self._lock:
            up = self._upload(uid)
            if up["received"] != up["size"]:
                raise MapError(f"o envio não terminou: chegaram {up['received']} de {up['size']} bytes")
            # sem nome dado, vale o do arquivo até o roteiro do modelo sugerir um melhor ("Casa do Leo"); um nome do dono fica
            given = text(name, 80)
            meta = self._new_map(given or Path(up["name"]).stem.replace("_", " "), notes=text(notes, 1500), **({} if given else {"auto_name": True}))
            target = self.root / meta["id"] / f"video{up['ext']}"
            shutil.move(str(up["path"]), target)
            shutil.rmtree(Path(up["path"]).parent, ignore_errors=True)
            self._uploads.pop(uid, None)
            meta["video"] = {"file": target.name, "name": up["name"], "size": up["size"]}
            self._save_meta(meta)
        self.publish("casa3d", {"kind": "mapa", "id": meta["id"], "what": "nova"})
        if analyze:
            try:
                self.analyze(meta["id"])
            except MapError as exc:  # o vídeo fica guardado: dá para analisar depois, quando o que falta estiver resolvido
                meta = self._meta(meta["id"])
                meta["status"], meta["error"] = "erro", str(exc)
                self._save_meta(meta)
        return self._public_meta(self._meta(meta["id"]))

    def import_video(self, path: Path, *, name: str = "", notes: str = "", analyze: bool = True) -> dict:
        """Copia um vídeo que já está neste computador (CLI, testes) como se tivesse sido enviado."""
        path = Path(path)
        up = self.start_upload(path.name, path.stat().st_size)
        with path.open("rb") as fh:
            self.append_chunk(up["id"], 0, iter(lambda: fh.read(1024 * 1024), b""))
        return self.finish_upload(up["id"], name=name, notes=notes, analyze=analyze)

    def _sweep_uploads(self) -> None:
        now = time.time()
        for uid, up in list(self._uploads.items()):
            if now - up["started"] > 24 * 3600:
                self._uploads.pop(uid, None)
        folder = self.root / "_envios"
        if folder.is_dir():
            for path in folder.iterdir():
                if path.name not in self._uploads:
                    shutil.rmtree(path, ignore_errors=True)

    # ------------------------------------------------------------------ trabalho (um por vez)
    def job(self) -> dict | None:
        with self._lock:
            if self._job is None:
                return None
            j = self._job
            elapsed = (j.get("finished") or time.time()) - j["started"]
            cost = self._cost(j["usage"])
            return {**{k: j[k] for k in ("id", "kind", "map_id", "status", "stage", "progress", "message", "error", "started", "rooms_done", "rooms_total", "room")},
                    "redo": j.get("redo"), "elapsed": round(elapsed, 1), "log": j["log"][-40:], "usage": {**j["usage"], "cost": cost},
                    "stages": [{"key": k, "label": lab, "state": "feito" if j["done"].get(k) else ("agora" if k == j["stage"] and j["status"] == "rodando" else "espera")}
                               for k, lab, _w in STAGES] if j["kind"] == "analise" else []}

    def _cost(self, usage: dict) -> float | None:
        price_in, price_out = getattr(self.s, "map3d_price_in", None), getattr(self.s, "map3d_price_out", None)
        if price_in is None or price_out is None:
            model = str(usage.get("model") or "")
            if model not in PRICES:
                return None
            price_in, price_out = PRICES[model]
        return round((usage.get("input_tokens", 0) * price_in + usage.get("output_tokens", 0) * price_out) / 1e6, 3)

    def _job_running(self, mid: str | None = None) -> bool:
        j = self._job
        return bool(j is not None and j["status"] == "rodando" and (mid is None or j["map_id"] == mid))

    def _emit(self, *, keep: bool = True) -> None:
        self.publish("casa3d", {"kind": "job", "job": self.job()}, keep=keep)

    def _say(self, message: str) -> None:
        with self._lock:
            if self._job is not None:
                self._job["message"] = message
                self._job["log"].append({"ts": time.time(), "text": message})
        self._emit(keep=False)

    def _stage(self, key: str, message: str = "") -> None:
        with self._lock:
            j = self._job
            if j is None:
                return
            for k, _lab, _w in STAGES:
                if k == key:
                    break
                j["done"][k] = True
            j["stage"] = key
            j["progress"] = sum(w for k, _l, w in STAGES if j["done"].get(k))
            label = next((lab for k, lab, _w in STAGES if k == key), key)
            j["message"] = message or label
            j["log"].append({"ts": time.time(), "text": j["message"]})
        self._emit()

    def _tick(self, fraction: float, message: str | None = None) -> None:
        """Avanço dentro da etapa atual (0..1). No máximo dois eventos por segundo."""
        with self._lock:
            j = self._job
            if j is None:
                return
            base = sum(w for k, _l, w in STAGES if j["done"].get(k))
            weight = next((w for k, _l, w in STAGES if k == j["stage"]), 0.0)
            j["progress"] = min(0.999, base + weight * min(1.0, max(0.0, fraction)))
            if message:
                j["message"] = message
        now = time.monotonic()
        if now - self._last_tick >= 0.5:
            self._last_tick = now
            self._emit(keep=False)

    def _usage(self, tokens_in: int, tokens_out: int) -> None:
        with self._lock:
            if self._job is not None:
                self._job["usage"]["input_tokens"] += int(tokens_in)
                self._job["usage"]["output_tokens"] += int(tokens_out)

    def _check(self) -> None:
        if self._cancel.is_set():
            raise Cancelled("análise cancelada")

    def _start(self, kind: str, mid: str, target: Callable[[], None], **extra) -> dict:
        with self._lock:
            if self._job_running():
                raise Busy("já existe uma análise em andamento — espere terminar ou cancele")
            if kind == "analise":
                # antes de o trabalho e a thread nascerem: se a casa sumiu, nada fica "rodando" para sempre (e o estado final da
                # thread não pode ser atropelado por este)
                meta = self._meta(mid)
                meta["status"], meta["error"] = "analisando", None
                self._save_meta(meta)
            self._cancel = threading.Event()
            self._job = {"id": secrets.token_hex(4), "kind": kind, "map_id": mid, "status": "rodando", "stage": "", "progress": 0.0, "message": "começando…",
                         "error": None, "started": time.time(), "finished": None, "log": [], "done": {}, "rooms_done": 0, "rooms_total": 0, "room": None,
                         "usage": {"input_tokens": 0, "output_tokens": 0, "model": ""}, **extra}
            job_id = self._job["id"]

            def run() -> None:
                status, error = "pronto", None
                try:
                    target()
                except Cancelled:
                    status, error = "cancelado", "análise cancelada"
                except MapError as exc:
                    status, error = "erro", str(exc)
                except Exception as exc:  # noqa: BLE001 - a thread nunca morre sem avisar o painel
                    status, error = "erro", f"{type(exc).__name__}: {exc}"
                with self._lock:
                    if self._job is not None and self._job["id"] == job_id:
                        self._job.update({"status": status, "error": error, "finished": time.time()})
                        if status == "pronto":
                            self._job["progress"] = 1.0
                            self._job["message"] = "pronto"
                            self._job["done"].update({k: True for k, _l, _w in STAGES})  # a última etapa também acabou
                    try:
                        meta = self._meta(mid)
                        if kind == "analise":
                            has_plan = (self.root / mid / "plan.json").exists()
                            if extra.get("redo") == "montagem" and has_plan:  # remontar que falhou não estraga a casa: a planta de antes fica
                                meta["status"], meta["error"] = "pronto", None
                            else:
                                meta["status"] = "pronto" if status == "pronto" else ("erro" if status == "erro" else ("pronto" if has_plan else "novo"))
                                meta["error"] = error if status == "erro" else None
                        self._save_meta(meta)
                    except MapError:
                        pass
                self._emit()
                self.publish("casa3d", {"kind": "mapa", "id": mid, "what": "plano" if status == "pronto" else "meta"})

            self._thread = threading.Thread(target=run, name=f"casa3d-{kind}", daemon=True)
            self._thread.start()
        self._emit()
        return self.job() or {}

    def cancel(self) -> bool:
        with self._lock:
            if not self._job_running():
                return False
            self._cancel.set()
        return True

    def wait(self, timeout: float = 60.0) -> dict | None:
        """Espera o trabalho atual terminar (testes e CLI)."""
        th = self._thread
        if th is not None:
            th.join(timeout)
        return self.job()

    def stop(self) -> None:
        self._cancel.set()

    # ------------------------------------------------------------------ o que cada trabalho faz
    def _cloud_ok(self) -> bool:
        try:
            return bool(self.cloud_allowed())
        except Exception:  # noqa: BLE001 - na dúvida sobre o perfil, nada sai
            return False

    def _endpoint_local(self) -> bool:
        """O modelo de visão configurado roda nesta casa? Só um servidor compatível com a OpenAI num endereço da rede local — e
        não um modelo `:cloud` do Ollama, que o daemon local repassa para a nuvem. O Claude (Anthropic) é sempre nuvem."""
        from .vision import vision_status

        st = vision_status(self.s)
        return st["provider"] == "openai" and _local_endpoint(vision_base_url(self.s)) and not cloud_model(st["model"])

    def _vision_leaves(self) -> bool:
        """A análise manda imagens para fora deste notebook? Não com o modelo de teste nem com um servidor de visão da rede local."""
        if self.vision_factory is not None:
            return False
        return not self._endpoint_local()

    def _vision(self):
        from .vision import build_vision

        vision = (self.vision_factory or build_vision)(self.s)
        if self._vision_leaves():
            vision = _CloudGate(vision, self._cloud_ok)
        with self._lock:
            if self._job is not None:
                self._job["usage"]["model"] = vision.name
        return vision

    def _analyst(self, mid: str, *, need_frames: bool = True):
        from .analyst import HouseAnalyst
        from .transcribe import segments_from
        from .video import load_frames

        path = self._dir(mid)
        meta = self._meta(mid)
        frames = load_frames(path / "frames")
        if need_frames and not frames:
            raise MapError("esta casa não tem os quadros do vídeo guardados — envie o vídeo de novo")
        segments = segments_from((_read_json(path / "transcricao.json", {}) or {}).get("segments"))
        duration = float((meta.get("video") or {}).get("duration") or 0.0)
        return HouseAnalyst(self._vision(), self.s, path / "frames", frames, segments, duration=duration, notes=meta.get("notes") or "",
                            log=self._say, on_usage=self._usage)

    def analyze(self, mid: str, *, redo: str = "faltantes") -> dict:
        """Começa a análise do vídeo. `redo`: faltantes (continua de onde parou) | modelo (pergunta tudo ao modelo de novo,
        reaproveitando quadros e a narração que veio inteira) | tudo | montagem (só monta a planta de novo, com o roteiro e os
        croquis guardados: sem vídeo, quadros, narração nem modelo — custo zero; vale até no perfil "só local")."""
        redo = redo if redo in REDO else "faltantes"
        meta = self._meta(mid)
        video = meta.get("video") or {}
        path = self._dir(mid)
        if redo == "montagem":
            if not self._has_sketches(path):
                raise MapError(NO_SKETCHES)
            return self._start("analise", mid, lambda: self._run_assembly(mid), redo=redo)
        has_video = bool(video.get("file") and (path / video["file"]).exists())
        has_frames = (path / "frames" / "frames.json").exists()
        if not has_video and not has_frames:
            raise MapError("esta casa não tem vídeo: envie um para analisar")
        if redo == "tudo" and not has_video:
            raise MapError("o vídeo desta casa foi apagado: só dá para refazer a parte do modelo")
        st = self.status()
        if not st["vision"]["available"]:
            raise MapError(st["vision"]["reason"] or "nenhum modelo de visão configurado")
        if has_video and not has_frames and not st["video"]["ok"]:
            raise MapError(st["video"]["reason"])
        return self._start("analise", mid, lambda: self._run_analysis(mid, redo), redo=redo)

    @staticmethod
    def _has_sketches(path: Path) -> bool:
        """Há o que remontar: o roteiro e o croqui de pelo menos um cômodo dele."""
        outline = _read_json(path / "analise" / "roteiro.json", None)
        if not (isinstance(outline, dict) and isinstance(outline.get("comodos"), list) and outline["comodos"]):
            return False
        return any(isinstance(r, dict) and ROOM_ID_RE.fullmatch(str(r.get("id") or "")) and isinstance(_read_json(path / "analise" / f"comodo-{r['id']}.json", None), dict)
                   for r in outline["comodos"])

    @staticmethod
    def _saved_sketches(path: Path, outline: dict) -> tuple[list[dict], list[str]]:
        """Os croquis guardados, na ordem do roteiro; o cômodo que falhou (ou que a análise não chegou a descrever) entra vazio,
        com o mesmo aviso da análise."""
        from .analyst import HouseAnalyst, failed_room_warning

        sketches, warnings = [], []
        for room in outline["comodos"]:
            if not (isinstance(room, dict) and ROOM_ID_RE.fullmatch(str(room.get("id") or ""))):
                continue  # (o roteiro gravado já vem conferido — ids de `slug`; um editado à mão pode não vir)
            room = {**room, "nome": text(room.get("nome"), 60) or room["id"]}
            saved = _read_json(path / "analise" / f"comodo-{room['id']}.json", None)
            if isinstance(saved, dict) and saved.get("largura") and not saved.get("_falhou"):
                sketches.append(saved)
                continue
            sketches.append(HouseAnalyst.empty_room(room))
            warnings.append(failed_room_warning(room) if isinstance(saved, dict) else
                            f"{room['nome']}: este ambiente ainda não foi descrito pelo modelo — entrou vazio; analise de novo (continua de onde parou) ou monte no editor.")
        return sketches, warnings

    def _run_assembly(self, mid: str) -> None:
        """A montagem pura: a planta de novo a partir do roteiro e dos croquis guardados, sem tocar no vídeo, nos quadros nem na
        narração e sem pergunta nenhuma ao modelo. A versão anterior vai para o histórico; os avisos da montagem são refeitos."""
        path = self._dir(mid)
        self._stage("montagem", "Montando a planta de novo com os croquis guardados — sem perguntar nada ao modelo")
        outline = _read_json(path / "analise" / "roteiro.json", None)
        if not (isinstance(outline, dict) and isinstance(outline.get("comodos"), list) and outline["comodos"]):
            raise MapError(NO_SKETCHES)
        sketches, room_warnings = self._saved_sketches(path, outline)
        meta = self._meta(mid)
        video = meta.get("video") or {}
        video_path = path / video["file"] if video.get("file") else None
        if not isinstance(_read_json(path / "analise" / TRAJECTORY, None), dict) and video_path is not None and video_path.exists():
            self._measure_trajectory(path, video_path)  # casa analisada antes das curvas medidas: mede agora (local, sem custo)
        self._check()
        before = (_read_json(path / "plan.json", {}) or {}).get("meta") or {}
        before = before if isinstance(before, dict) else {}
        analysis = meta.get("analysis") if isinstance(meta.get("analysis"), dict) else {}
        self._check()
        plan = self._assemble_and_store(mid, outline, sketches, room_warnings, model=before.get("model") or analysis.get("model") or "",
                                        source=before.get("source") or (meta.get("video") or {}).get("name") or "vídeo",
                                        analysis=lambda plan: {**analysis, "warnings": len(plan["meta"]["warnings"]), "reassembled": time.time()})
        st = plan_stats(plan)
        self._say(f"planta remontada sem custo: {st['rooms']} ambientes, {st['items']} móveis e objetos, {st['area']:.0f} m²")

    def _assemble_and_store(self, mid: str, outline: dict, sketches: list[dict], room_warnings: list[str], *, model: str, source: str,
                            analysis: Callable[[dict], dict]) -> dict:
        """Croquis → planta gravada (a anterior vai para o histórico) e o registro da análise no meta (`analysis(planta)`)."""
        from .layout import assemble

        current = self._meta(mid)  # relido: o dono pode ter dado nome à casa enquanto o modelo trabalhava
        name = outline["nome"] if current.get("auto_name") and outline.get("nome") else current.get("name")
        sketch = {"nome": name, "resumo": outline.get("resumo"), "pavimentos": outline.get("pavimentos"), "percurso": outline.get("percurso"),
                  "comodos": sketches}
        trajectory = self._trajectory_for(self._dir(mid), outline)
        if trajectory is not None:
            sketch["trajetoria"] = trajectory
        plan = assemble(sketch)
        plan["meta"]["warnings"] = [*room_warnings, *plan["meta"]["warnings"]][:40]
        plan["meta"].update({"source": source, "model": model, "created": time.time()})
        with self._lock:
            # o nome é decidido de novo na hora de gravar, sob a trava: um nome dado durante a montagem não é trocado pelo de antes
            current = self._meta(mid)
            if not (current.get("auto_name") and outline.get("nome")):
                plan["name"] = current.get("name") or plan["name"]
            plan = self._store_plan(mid, plan)
            meta = self._meta(mid)
            meta["analysis"] = analysis(plan)
            self._save_meta(meta)
        return plan

    def _measure_trajectory(self, path: Path, video_path: Path) -> dict | None:
        """Mede as curvas do percurso no vídeo e grava analise/trajetoria.json. Uma falha nunca derruba a análise: avisa e a
        montagem segue sem elas. O Cancelar interrompe (Cancelled sobe)."""
        from .trajectory import compute

        self._say("medindo as curvas do percurso no vídeo (neste computador, sem custo)…")
        try:
            data = compute(video_path, cancel=self._cancel, progress=lambda f: self._tick(f, "medindo as curvas do percurso no vídeo…"))
        except Cancelled:
            raise
        except Exception as exc:  # noqa: BLE001 - sem OpenCV, vídeo estranho, disco cheio…: segue sem as curvas
            self._say(f"não consegui medir as curvas do percurso ({text(str(exc), 200) or type(exc).__name__}) — a montagem segue só pelos croquis")
            return None
        _write_json(path / "analise" / TRAJECTORY, data)
        self._say(f"curvas do percurso medidas: {len(data['t'])} quadros em {data.get('segundos', 0):.0f} s"
                  + (f" ({data['perdas']} sem rastreio)" if data.get("perdas") else ""))
        return data

    @staticmethod
    def _trajectory_for(path: Path, outline: dict) -> dict | None:
        """O contrato `outline["trajetoria"]` para a montagem: a medida guardada + os trechos de tempo do roteiro. None sem medida
        (ou com uma ilegível): a montagem de sempre."""
        from .trajectory import for_outline

        data = _read_json(path / "analise" / TRAJECTORY, None)
        if not isinstance(data, dict):
            return None
        try:
            contract = for_outline(data, outline)
        except Exception:  # noqa: BLE001 - uma medida estragada não derruba a montagem
            return None
        if data.get("contrato") != contract:  # o que a montagem recebeu fica junto da medida (para conferir depois)
            _write_json(path / "analise" / TRAJECTORY, {**data, "contrato": contract})
        return contract

    def _run_analysis(self, mid: str, redo: str) -> None:
        from .transcribe import transcribe
        from .video import fmt_time, load_frames, probe, select_keyframes

        path = self._dir(mid)
        meta = self._meta(mid)
        video = meta.get("video") or {}
        video_path = path / video["file"] if video.get("file") else None
        t_start = time.time()

        # 1. vídeo
        self._stage("video")
        if video_path is not None and video_path.exists():
            info = probe(video_path)
            with self._lock:  # relido sob a trava: um nome ou uma observação dada nesse meio-tempo não se perde
                meta = self._meta(mid)
                video = {**(meta.get("video") or video), "duration": round(info.duration, 2), "width": info.width, "height": info.height,
                         "has_audio": info.has_audio}
                meta["video"] = video
                self._save_meta(meta)
            self._say(f"vídeo de {fmt_time(info.duration)}, {info.width}×{info.height}")
        else:
            info = None
        duration = float(video.get("duration") or 0.0)
        self._check()

        # 2. quadros
        self._stage("quadros")
        frames = [] if redo == "tudo" else load_frames(path / "frames")
        if not frames:
            if info is None or video_path is None:
                raise MapError("o vídeo desta casa foi apagado e os quadros não estão guardados — envie o vídeo de novo")
            frames = select_keyframes(video_path, path / "frames", info, max_frames=int(getattr(self.s, "map3d_max_frames", 240)),
                                      max_side=int(getattr(self.s, "map3d_frame_side", 1280)), cancel=self._cancel,
                                      progress=lambda f, n: self._tick(f, f"separando os quadros mais nítidos… {n}"))
        self._say(f"{len(frames)} quadros guardados")
        self._check()

        # 2b. as curvas do percurso, medidas no próprio vídeo (neste computador, sem custo — vale também no "só local")
        self._stage("trajetoria")
        saved = _read_json(path / "analise" / TRAJECTORY, None)
        if isinstance(saved, dict) and redo != "tudo":
            self._say("curvas do percurso já medidas no vídeo")
        elif video_path is not None and video_path.exists():
            self._measure_trajectory(path, video_path)
        else:
            self._say("o vídeo foi apagado: sem as curvas medidas — a montagem segue só pelos croquis")
        self._check()

        # 3. narração — só a que veio inteira é reaproveitada: uma que falhou (ou voltou pela metade) é ouvida de novo
        self._stage("narracao")
        cached = _read_json(path / "transcricao.json", None) if redo != "tudo" else None
        can_listen = video_path is not None and video_path.exists()
        if _narration_done(cached):
            self._say(f"narração já transcrita ({len(cached['segments'])} falas)" if cached["segments"] else "narração já ouvida: o vídeo não tem fala")
        elif can_listen and (info is None or info.has_audio):
            report: dict = {}
            try:
                # a trava do perfil vai como função: ela é conferida de novo antes de cada trecho de áudio sair
                segments, engine = transcribe(video_path, path, self.s, duration=duration, cancel=self._cancel, log=self._say,
                                              progress=lambda f: self._tick(f, "ouvindo a narração…"), cloud_ok=self._cloud_ok, report=report)
            finally:  # o áudio tirado do vídeo só serve à transcrição: cancelada no meio, ele não fica esquecido na pasta
                (path / "narracao.m4a").unlink(missing_ok=True)
            record: dict = {"engine": engine, "segments": [s.to_dict() for s in segments], "completa": bool(engine) and bool(report.get("complete", True))}
            if report.get("missing"):
                record.update({"faltaram": int(report["missing"]), "trechos": int(report.get("pieces") or 0)})
            if report.get("no_audio"):
                record["sem_audio"] = True
            _write_json(path / "transcricao.json", record)
            self._say(f"{len(segments)} falas transcritas" if segments else "sem narração: a casa será montada só pelas imagens")
        elif can_listen:
            _write_json(path / "transcricao.json", {"engine": "", "segments": [], "completa": True, "sem_audio": True})
            self._say("o vídeo não tem áudio: a casa será montada só pelas imagens")
        elif isinstance(cached, dict) and isinstance(cached.get("segments"), list):
            self._say("o vídeo foi apagado: segue a narração que já tinha sido ouvida")  # (pela metade, mas é a que há)
        else:
            _write_json(path / "transcricao.json", {"engine": "", "segments": []})
            self._say("o vídeo foi apagado e a narração não tinha sido ouvida: a casa será montada só pelas imagens")
        self._check()

        # 4. roteiro
        self._stage("roteiro")
        analyst = self._analyst(mid)
        analysis = path / "analise"
        if redo in ("modelo", "tudo") and analysis.exists():
            keep = _read_json(analysis / TRAJECTORY, None)  # as curvas são do vídeo, não do modelo: ficam (e no "tudo" acabaram de ser medidas)
            shutil.rmtree(analysis, ignore_errors=True)
            if isinstance(keep, dict):
                _write_json(analysis / TRAJECTORY, keep)
        analysis.mkdir(exist_ok=True)
        outline = _read_json(analysis / "roteiro.json", None)
        if not (isinstance(outline, dict) and outline.get("comodos")):
            self._say(f"pedindo o roteiro ao {analyst.vision.name}…")
            outline = analyst.outline(self._cancel)
            _write_json(analysis / "roteiro.json", outline)
        names = ", ".join(r["nome"] for r in outline["comodos"])
        self._say(f"{len(outline['comodos'])} ambientes: {names}")
        self._check()

        # 5. cômodos
        self._stage("comodos")
        done: dict[str, dict] = {}
        for room in outline["comodos"]:
            saved = _read_json(analysis / f"comodo-{room['id']}.json", None)
            if isinstance(saved, dict) and saved.get("largura") and not saved.get("_falhou"):
                done[room["id"]] = saved
        total = len(outline["comodos"])
        with self._lock:
            if self._job is not None:
                self._job["rooms_total"], self._job["rooms_done"] = total, len(done)

        def on_room(room: dict, sketch: dict, ok: bool) -> None:
            _write_json(analysis / f"comodo-{room['id']}.json", sketch if ok else {**sketch, "_falhou": True})
            n = total
            with self._lock:
                if self._job is not None:
                    self._job["rooms_done"] += 1
                    n = self._job["rooms_done"]
            items = len(sketch.get("moveis") or [])
            self._say(f"{room['nome']}: {items} móveis e objetos" if ok else f"{room['nome']}: não consegui descrever")
            self._tick(n / max(1, total), f"descrevendo os cômodos… {n} de {total}")

        sketches, room_warnings = analyst.rooms(outline, cancel=self._cancel, done=done, on_room=on_room)
        self._check()

        # 6. montagem
        self._stage("montagem")

        def record(plan: dict) -> dict:  # roda sob a trava, na hora de gravar
            usage = dict(self._job["usage"]) if self._job is not None else {}
            if video_path is not None and video_path.exists() and not getattr(self.s, "map3d_keep_video", True):
                video_path.unlink(missing_ok=True)
            return {"provider": getattr(analyst.vision, "provider", ""), "model": analyst.vision.name, "frames": len(frames),
                    "seconds": round(time.time() - t_start, 1), "input_tokens": usage.get("input_tokens", 0),
                    "output_tokens": usage.get("output_tokens", 0), "cost": self._cost(usage), "at": time.time(),
                    "warnings": len(plan["meta"]["warnings"])}

        plan = self._assemble_and_store(mid, outline, sketches, room_warnings, model=analyst.vision.name, source=video.get("name") or "vídeo",
                                        analysis=record)
        st = plan_stats(plan)
        self._say(f"planta pronta: {st['rooms']} ambientes, {st['items']} móveis e objetos, {st['area']:.0f} m²")

    def adjust(self, mid: str, room_id: str, instruction: str) -> dict:
        """Corrige um cômodo a partir de um pedido em palavras ("a geladeira fica do outro lado")."""
        instruction = text(instruction, 1200)
        if len(instruction) < 4:
            raise MapError("diga o que deve mudar no cômodo")
        plan = _read_json(self._dir(mid) / "plan.json", None)
        if not isinstance(plan, dict) or not any(r["id"] == room_id for r in plan.get("rooms") or []):
            raise NotFound("cômodo não encontrado")
        st = self.status()
        if not st["vision"]["available"]:
            raise MapError(st["vision"]["reason"] or "nenhum modelo de visão configurado")
        return self._start("ajuste", mid, lambda: self._run_adjust(mid, room_id, instruction), room=room_id)

    def _run_adjust(self, mid: str, room_id: str, instruction: str) -> None:
        from .layout import apply_room_sketch, room_to_sketch

        plan = _read_json(self._dir(mid) / "plan.json", None)
        room = next(r for r in plan["rooms"] if r["id"] == room_id)
        self._say(f"ajustando {room['name']}…")
        analyst = self._analyst(mid, need_frames=False)
        sketch = analyst.adjust(room_to_sketch(plan, room_id), instruction, room.get("frames") or [], self._cancel)
        self._check()
        with self._lock:
            latest = _read_json(self._dir(mid) / "plan.json", plan)  # o dono pode ter gravado uma edição enquanto o modelo pensava
            self._store_plan(mid, apply_room_sketch(latest, room_id, sketch))
        self._say(f"{room['name']} ajustado" + (f" — {text(sketch.get('obs'), 200)}" if sketch.get("obs") else ""))

    def reanalyze_room(self, mid: str, room_id: str, hint: str = "") -> dict:
        """Pede ao modelo para olhar de novo os quadros de UM cômodo e refazer a descrição dele (o resto da casa fica)."""
        path = self._dir(mid)
        plan = _read_json(path / "plan.json", None)
        outline = _read_json(path / "analise" / "roteiro.json", None)
        if not isinstance(plan, dict) or not any(r["id"] == room_id for r in plan.get("rooms") or []):
            raise NotFound("cômodo não encontrado")
        if not isinstance(outline, dict) or not any(r["id"] == room_id for r in outline.get("comodos") or []):
            raise MapError("este cômodo não veio de um vídeo analisado — use “Ajustar com palavras” ou o editor")
        st = self.status()
        if not st["vision"]["available"]:
            raise MapError(st["vision"]["reason"] or "nenhum modelo de visão configurado")
        return self._start("comodo", mid, lambda: self._run_room(mid, room_id, text(hint, 600)), room=room_id)

    def _run_room(self, mid: str, room_id: str, hint: str) -> None:
        from .layout import apply_room_sketch

        path = self._dir(mid)
        outline = _read_json(path / "analise" / "roteiro.json", None)
        room = next(r for r in outline["comodos"] if r["id"] == room_id)
        self._say(f"olhando de novo: {room['nome']}…")
        analyst = self._analyst(mid)
        sketch = analyst.room(outline, room, self._cancel, hint)
        _write_json(path / "analise" / f"comodo-{room_id}.json", sketch)
        self._check()
        with self._lock:
            latest = _read_json(path / "plan.json", None)
            new_plan = apply_room_sketch(latest, room_id, sketch)
            for r in new_plan["rooms"]:
                if r["id"] == room_id:
                    r["frames"] = sketch.get("quadros") or r.get("frames") or []
            self._store_plan(mid, new_plan)
        self._say(f"{room['nome']} refeito: {len(sketch.get('moveis') or [])} móveis e objetos")

    # ------------------------------------------------------------------ arquivos para o painel
    def frame_path(self, mid: str, index: int) -> Path:
        from .video import load_frames

        path = self._dir(mid) / "frames"
        frame = next((f for f in load_frames(path) if f["i"] == index), None)
        if frame is None or not re.fullmatch(r"\d{5}\.jpg", str(frame["file"])) or not (path / frame["file"]).exists():
            raise NotFound("quadro não encontrado")
        return path / frame["file"]

    def frames(self, mid: str) -> list[dict]:
        from .video import load_frames

        return [{"i": f["i"], "t": f["t"]} for f in load_frames(self._dir(mid) / "frames")]

    def plan_png(self, mid: str, *, width: int = 1100, highlight: set[str] | None = None, level: str | None = None) -> bytes:
        """A planta baixa de UM pavimento (`level`; o primeiro, se não vier ou não existir nesta casa)."""
        from .render import render_plan_png

        plan = _read_json(self._dir(mid) / "plan.json", None)
        if not isinstance(plan, dict):
            raise NotFound("esta casa ainda não tem planta")
        known = {lv.get("id") for lv in plan.get("levels") or [] if isinstance(lv, dict)}
        return render_plan_png(plan, width=width, highlight=highlight, level=level if level in known else None)


def build_maps(settings, *, publish: Callable[..., Any] | None = None) -> MapService:
    root = Path(settings.map3d_dir).expanduser() if getattr(settings, "map3d_dir", None) else Path(settings.db_path).expanduser().parent / "casa3d"
    return MapService(settings, root, publish=publish)
