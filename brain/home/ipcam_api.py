"""As rotas das câmeras (`/api/cameras…`): é o que a tela "Câmeras" do painel chama.

`install_cameras(app, get_hub)` é chamado por `create_app`; o cadastro (`CameraHub`, em `ipcam.py`) mora em `agent.tools.cameras`
e é o mesmo que a ferramenta `camera` usa — o que o painel muda vale na hora, sem reiniciar o Bip.

- todas são nível dono: ficam fora dos prefixos de aparelho de `brain/home/api.py`;
- a chave de acesso nunca volta numa resposta, e só é aceita por canal seguro (neste notebook ou pelo https do Bip);
- erro sempre como {"detail", "code", "fix"}; nunca 422 nem o corpo do pedido de volta (ele pode trazer a chave) — por isso
  o corpo é lido cru e conferido aqui;
- salvar uma câmera nova, ou trocar endereço/chave de uma, tira uma foto de teste antes de gravar. Chave recusada não grava;
  câmera que não respondeu pode ser gravada assim mesmo (`"test": false`), para quem está cadastrando com ela desligada.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable

from fastapi import Depends, Request
from fastapi.responses import JSONResponse, Response

from .api import who
from .ipcam import CameraAuthError, CameraError, CameraHub, CameraInputError

ID_RE = re.compile(r"[0-9a-f]{8}")
MAX_BODY = 2048
FIELDS = ("name", "room", "brand", "host", "user", "password")
OFF = ("off", "as câmeras não estão disponíveis neste modo", "suba o Bip com ./scripts/bip (ROBO_TOOLS_ENABLED=true)", 409)
INSECURE = ("canal_inseguro", "por segurança, a chave da câmera só é aceita neste notebook (http://localhost:8765/painel) ou pelo endereço https do Bip",
            "abra o painel no próprio notebook, ou pelo endereço https do Bip, e digite de novo", 400)
BAD = ("pedido_invalido", "pedido inválido: mande os campos da câmera como texto", "atualize a página do painel e tente de novo", 400)
MISSING = ("nao_encontrada", "câmera não encontrada", "atualize a página do painel", 404)


def _fail(code: str, detail: str, fix: str = "", status: int = 400) -> JSONResponse:
    return JSONResponse(status_code=status, content={"detail": detail, "code": code, "fix": fix})


def _camera_error(exc: CameraError) -> JSONResponse:
    if isinstance(exc, CameraInputError):
        return _fail("invalido", str(exc), "", 404 if "não encontrada" in str(exc) else 400)
    if isinstance(exc, CameraAuthError):
        return _fail("chave", str(exc), "confira a CHAVE DE ACESSO na etiqueta embaixo da câmera (maiúsculas; I e 1, O e 0 se confundem)", 400)
    return _fail("sem_resposta", str(exc), "confira se ela está na tomada e no Wi‑Fi de casa; dá para salvar assim mesmo e testar depois", 502)


async def _raw(request: Request) -> bytes:
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        return b""  # text/plain e formulário: o que uma página de outro site consegue mandar sem preflight
    return await request.body()


def _fields(raw: bytes) -> dict | None:
    """O corpo como {campo: texto} (só os campos conhecidos) + "test"; None se não for um objeto pequeno de textos."""
    try:
        data = json.loads(raw) if raw and len(raw) <= MAX_BODY else None
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict) or any(not isinstance(data[k], str) for k in FIELDS if k in data):
        return None
    out: dict[str, Any] = {k: data[k] for k in FIELDS if k in data}
    out["test"] = data.get("test") is not False
    return out


def cameras_summary(get_hub: Callable[[], CameraHub | None]) -> dict | None:
    """Para o `/api/state`: {"total"}; None sem cadastro. Não toca a rede."""
    try:
        hub = get_hub()
        return {"total": len(hub)} if hub is not None else None
    except Exception:  # noqa: BLE001 - o estado geral não cai por causa das câmeras
        return None


def install_cameras(app: Any, get_hub: Callable[[], CameraHub | None]) -> None:
    """Registra as rotas `/api/cameras…`. A fixa (`/scan`) vem antes das de `{cid}`."""

    @app.get("/api/cameras")
    def cameras_list() -> Any:
        """Câmeras do cadastro com o estado de agora (online, IP, modelo, último erro), as que respondem na rede sem cadastro e as marcas aceitas."""
        hub = get_hub()
        return hub.view() if hub is not None else _fail(*OFF)

    @app.post("/api/cameras/scan")
    def cameras_scan() -> Any:
        """Procura câmeras na rede de casa agora (leva uns 3 s) e devolve a lista atualizada."""
        hub = get_hub()
        if hub is None:
            return _fail(*OFF)
        hub.scan(force=True, thorough=True)
        return hub.view()

    @app.post("/api/cameras")
    def cameras_add(request: Request, raw: bytes = Depends(_raw)) -> Any:
        """Põe uma câmera no cadastro: {name, room, brand, host (NS ou IP), user, password (chave de acesso), test}."""
        hub = get_hub()
        if hub is None:
            return _fail(*OFF)
        w = who(request)
        if not (w.secure or w.local):
            return _fail(*INSECURE)
        body = _fields(raw)
        if body is None:
            return _fail(*BAD)
        try:
            cam = hub.add(name=body.get("name", ""), room=body.get("room", ""), brand=body.get("brand") or "intelbras", host=body.get("host", ""),
                          user=body.get("user") or "admin", password=body.get("password", ""), test=body["test"])
        except CameraError as exc:
            return _camera_error(exc)
        return {"ok": True, "id": cam.id, **hub.view()}

    @app.put("/api/cameras/{cid}")
    def cameras_update(cid: str, request: Request, raw: bytes = Depends(_raw)) -> Any:
        """Edita a câmera: qualquer um de {name, room, host, user, password}. Chave vazia = fica a que está."""
        hub = get_hub()
        if hub is None:
            return _fail(*OFF)
        body = _fields(raw)
        if body is None:
            return _fail(*BAD)
        if not ID_RE.fullmatch(cid):
            return _fail(*MISSING)
        w = who(request)
        if body.get("password") and not (w.secure or w.local):
            return _fail(*INSECURE)
        try:
            hub.update(cid, name=body.get("name"), room=body.get("room"), host=body.get("host"), user=body.get("user"),
                       password=body.get("password") or None, test=body["test"])
        except CameraError as exc:
            return _camera_error(exc)
        return {"ok": True, **hub.view()}

    @app.delete("/api/cameras/{cid}")
    def cameras_remove(cid: str) -> Any:
        """Tira a câmera do cadastro (o Bip deixa de olhar por ela; nada muda na câmera)."""
        hub = get_hub()
        if hub is None:
            return _fail(*OFF)
        if not ID_RE.fullmatch(cid) or not hub.remove(cid):
            return _fail(*MISSING)
        return {"ok": True, **hub.view()}

    @app.get("/api/cameras/{cid}/foto.jpg")
    def cameras_photo(cid: str) -> Any:
        """A imagem de agora da câmera (JPEG). É também o teste: se a chave ou o endereço estão errados, o erro diz qual."""
        hub = get_hub()
        if hub is None:
            return _fail(*OFF)
        cam = hub.by_id(cid) if ID_RE.fullmatch(cid) else None
        if cam is None:
            return _fail(*MISSING)
        try:
            data = cam.photo()
        except CameraError as exc:
            return _camera_error(exc)
        return Response(content=data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
