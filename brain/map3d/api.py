"""As rotas da Casa 3D (`/api/casa3d…`): é o que a tela "Casa 3D" do painel chama.

`install_map3d(app, get_service)` é chamado por `create_app`; o serviço (`MapService`) mora em `agent.tools.maps` e é o
mesmo que a ferramenta `mapa_casa` consulta. Todas as rotas são nível dono (ficam fora dos prefixos de aparelho de
`brain/home/api.py`): a planta da casa e o vídeo dela não são para qualquer aparelho da rede.

Erros sempre como {"detail", "code"}: `nao_encontrada` (404), `ocupado` (409), `invalido` (400), `off` (409).
"""

from __future__ import annotations

import re
from typing import Any, Callable

from fastapi import Body, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from .catalog import catalog_json
from .errors import MapError
from .service import REDO, Busy, MapService, NotFound

UID_RE = re.compile(r"[0-9a-f]{16}")
OFF = ("off", "a Casa 3D está desligada (ROBO_MAP3D_ENABLED=true)", 409)


def _fail(code: str, detail: str, status: int = 400) -> JSONResponse:
    return JSONResponse(status_code=status, content={"detail": detail, "code": code})


def _error(exc: MapError) -> JSONResponse:
    if isinstance(exc, NotFound):
        return _fail("nao_encontrada", str(exc), 404)
    if isinstance(exc, Busy):
        return _fail("ocupado", str(exc), 409)
    return _fail("invalido", str(exc), 400)


def maps_summary(get_service: Callable[[], MapService | None]) -> dict | None:
    """Para o `/api/state`: {"total", "running"}; None com a Casa 3D desligada."""
    try:
        svc = get_service()
        if svc is None:
            return None
        job = svc.job()
        return {"total": len(svc.list()), "running": bool(job and job["status"] == "rodando")}
    except Exception:  # noqa: BLE001 - o estado geral não cai por causa da Casa 3D
        return None


def install_map3d(app: Any, get_service: Callable[[], MapService | None]) -> None:
    def guarded(fn):
        """Chama `fn(svc)`; devolve o erro no formato do painel."""
        svc = get_service()
        if svc is None:
            return _fail(*OFF)
        try:
            return fn(svc)
        except MapError as exc:
            return _error(exc)

    @app.get("/api/casa3d")
    def casa3d_overview() -> Any:
        """As casas salvas, o trabalho em andamento e o que está disponível para analisar um vídeo."""
        return guarded(lambda s: s.overview())

    @app.get("/api/casa3d/catalog")
    def casa3d_catalog() -> Any:
        """Os móveis que o Bip sabe modelar, os tipos de cômodo e os pisos (menus do editor)."""
        return catalog_json()

    @app.post("/api/casa3d/demo")
    def casa3d_demo() -> Any:
        """Cria (ou devolve) a casa de exemplo."""
        return guarded(lambda s: s.create_demo())

    @app.post("/api/casa3d/blank")
    def casa3d_blank(body: dict = Body(default={})) -> Any:
        """Uma casa vazia, para desenhar à mão no editor."""
        return guarded(lambda s: s.create_blank(str(body.get("name") or "")))

    # ------------------------------------------------------------- envio do vídeo (em pedaços)
    @app.post("/api/casa3d/uploads")
    def casa3d_upload_start(body: dict = Body(...)) -> Any:
        """Começa um envio: {name, size} → {id, chunk}. Depois: PUT dos pedaços em ordem e POST …/finish."""
        try:
            size = int(body.get("size") or 0)
        except (TypeError, ValueError, OverflowError):  # OverflowError: "Infinity" (o JSON do Python aceita) derrubava a rota
            size = 0
        return guarded(lambda s: s.start_upload(str(body.get("name") or ""), size))

    @app.get("/api/casa3d/uploads/{uid}")
    def casa3d_upload_state(uid: str) -> Any:
        """Quanto já chegou (para retomar um envio interrompido)."""
        if not UID_RE.fullmatch(uid):
            return _fail("nao_encontrada", "envio não encontrado", 404)
        return guarded(lambda s: s.upload_state(uid))

    @app.put("/api/casa3d/uploads/{uid}")
    async def casa3d_upload_chunk(uid: str, request: Request, offset: int = Query(0, ge=0)) -> Any:
        """Um pedaço do arquivo (corpo cru). `offset` = onde ele começa; se não bater com o que já chegou, a resposta traz
        `resync` e `received` para o painel retomar do ponto certo."""
        svc = get_service()
        if svc is None:
            return _fail(*OFF)
        if not UID_RE.fullmatch(uid):
            return _fail("nao_encontrada", "envio não encontrado", 404)
        try:
            return await svc.append_stream(uid, offset, request.stream())
        except MapError as exc:
            return _error(exc)

    @app.post("/api/casa3d/uploads/{uid}/finish")
    def casa3d_upload_finish(uid: str, body: dict = Body(default={})) -> Any:
        """Fecha o envio, cria a casa e começa a análise: {name, notes, analyze}."""
        if not UID_RE.fullmatch(uid):
            return _fail("nao_encontrada", "envio não encontrado", 404)
        return guarded(lambda s: s.finish_upload(uid, name=str(body.get("name") or ""), notes=str(body.get("notes") or ""),
                                                 analyze=body.get("analyze") is not False))

    @app.delete("/api/casa3d/uploads/{uid}")
    def casa3d_upload_abort(uid: str) -> Any:
        if UID_RE.fullmatch(uid):
            guarded(lambda s: s.abort_upload(uid))
        return {"ok": True}

    # ------------------------------------------------------------- trabalho
    @app.get("/api/casa3d/job")
    def casa3d_job() -> Any:
        return guarded(lambda s: {"job": s.job()})

    @app.post("/api/casa3d/job/cancel")
    def casa3d_cancel() -> Any:
        return guarded(lambda s: {"cancelled": s.cancel()})

    # ------------------------------------------------------------- uma casa
    @app.get("/api/casa3d/maps/{mid}")
    def casa3d_get(mid: str) -> Any:
        """A casa: {meta, plan, history}."""
        return guarded(lambda s: s.get(mid))

    @app.put("/api/casa3d/maps/{mid}")
    def casa3d_update(mid: str, body: dict = Body(...)) -> Any:
        """Muda nome, observações ou marca como a casa principal: {name, notes, principal}."""
        principal = body.get("principal") if isinstance(body.get("principal"), bool) else None
        return guarded(lambda s: s.update(mid, name=body.get("name") if isinstance(body.get("name"), str) else None,
                                          notes=body.get("notes") if isinstance(body.get("notes"), str) else None, principal=principal))

    @app.delete("/api/casa3d/maps/{mid}")
    def casa3d_delete(mid: str) -> Any:
        """Apaga a casa inteira (planta, vídeo e quadros)."""
        def run(s: MapService):
            s.delete(mid)
            return {"ok": True}

        return guarded(run)

    @app.put("/api/casa3d/maps/{mid}/plan")
    def casa3d_save_plan(mid: str, body: dict = Body(...)) -> Any:
        """Grava a planta editada no painel. Devolve a planta como ficou (normalizada)."""
        return guarded(lambda s: {"plan": s.save_plan(mid, body.get("plan"))})

    @app.post("/api/casa3d/maps/{mid}/undo")
    def casa3d_undo(mid: str) -> Any:
        """Volta para a versão anterior da planta."""
        return guarded(lambda s: {"plan": s.undo(mid)})

    @app.post("/api/casa3d/maps/{mid}/analyze")
    def casa3d_analyze(mid: str, body: dict = Body(default={})) -> Any:
        """(Re)começa a análise: {redo: faltantes | modelo | tudo | montagem}. `montagem` só monta a planta de novo com os croquis
        guardados (sem vídeo nem modelo: custo zero); sem croquis, a resposta é 400 dizendo por quê."""
        redo = body.get("redo") if body.get("redo") in REDO else "faltantes"
        return guarded(lambda s: {"job": s.analyze(mid, redo=redo)})

    @app.post("/api/casa3d/maps/{mid}/adjust")
    def casa3d_adjust(mid: str, body: dict = Body(...)) -> Any:
        """Corrige um cômodo com um pedido em palavras: {room, text}."""
        return guarded(lambda s: {"job": s.adjust(mid, str(body.get("room") or ""), str(body.get("text") or ""))})

    @app.post("/api/casa3d/maps/{mid}/rooms/{room_id}/reanalyze")
    def casa3d_reanalyze(mid: str, room_id: str, body: dict = Body(default={})) -> Any:
        """Olha de novo os quadros de um cômodo e refaz a descrição dele: {hint}."""
        return guarded(lambda s: {"job": s.reanalyze_room(mid, room_id, str(body.get("hint") or ""))})

    @app.delete("/api/casa3d/maps/{mid}/video")
    def casa3d_delete_video(mid: str) -> Any:
        """Apaga só o arquivo do vídeo (os quadros e a planta ficam)."""
        return guarded(lambda s: s.delete_video(mid))

    @app.get("/api/casa3d/maps/{mid}/frames")
    def casa3d_frames(mid: str) -> Any:
        return guarded(lambda s: {"frames": s.frames(mid)})

    @app.get("/api/casa3d/maps/{mid}/frames/{index}.jpg")
    def casa3d_frame(mid: str, index: int) -> Any:
        """Um quadro do vídeo (a referência de cada cômodo no painel)."""
        return guarded(lambda s: FileResponse(s.frame_path(mid, index), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"}))

    @app.get("/api/casa3d/maps/{mid}/planta.png")
    def casa3d_png(mid: str, w: int = Query(1100, ge=200, le=2400)) -> Any:
        """A planta baixa em PNG (miniatura)."""
        def run(s: MapService):
            try:
                return Response(content=s.plan_png(mid, width=w), media_type="image/png", headers={"Cache-Control": "no-store"})
            except ImportError:
                return _fail("sem_pillow", "falta o Pillow para desenhar a planta (pip install pillow)", 501)

        return guarded(run)
