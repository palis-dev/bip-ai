"""As rotas da malha LoRa (`/api/malha…`): é o que a tela "Malha" do painel chama.

A ponte (`MeshBridge`, em `bridge.py`) mora no simulador (`sim.mesh`) e é buscada a cada pedido: a placa pode ligar
depois do painel. Todas são nível dono (ficam fora dos prefixos de aparelho de `brain/home/api.py`); as que mudam alguma
coisa só aceitam `application/json` (um formulário de outro site não consegue mandar), e o painel por voz não as alcança
(`brain/web/panel_tools.py`).

    GET  /api/malha              estado da placa, nós ouvidos (24 h), movimento por hora, mensagens, escolhas do dono
    PUT  /api/malha/config       donos, avisos pelo rádio, o que falar em casa, rosto no OLED
    POST /api/malha/enviar       {"texto", "para"?}: no canal (sem "para") ou direto para um nó
    POST /api/malha/simular      {"texto"}: uma mensagem de dono de mentira (a resposta volta aqui, não vai pelo rádio)
    POST /api/malha/demo         passeio pelas expressões do OLED
    POST /api/malha/pausar       {"segundos"?}: solta a porta USB (para gravar o firmware); /retomar volta
"""

from __future__ import annotations

import json
import time
from typing import Any, Callable

from fastapi import Request
from fastapi.responses import JSONResponse


def _fail(code: str, detail: str, fix: str = "", status: int = 400) -> JSONResponse:
    return JSONResponse(status_code=status, content={"detail": detail, "code": code, "fix": fix})


OFF = ("sem_malha", "a malha LoRa está desligada neste Bip", "ligue com ROBO_MESH_ENABLED=true e instale a biblioteca: pip install -e '.[malha]'", 409)


async def _json(request: Request) -> dict | None:
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        return None
    raw = await request.body()
    try:
        data = json.loads(raw) if raw and len(raw) <= 8192 else {}
    except (ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def mesh_summary(get: Callable[[], Any]) -> dict | None:
    """O resumo para o /api/state (o cartão do início e o número no menu)."""
    try:
        b = get()
        if b is None or b.link is None:
            return None
        st = b.link.status()
        return {"connected": st["connected"], "name": st["name"], "heard_1h": st["heard_1h"], "owners": len(b.prefs.owners)}
    except Exception:  # noqa: BLE001 - um soluço da malha não derruba o /api/state
        return None


def install_mesh(app: Any, get: Callable[[], Any]) -> None:
    def bridge():
        b = get()
        return b if b is not None and b.link is not None else None

    @app.get("/api/malha")
    def mesh_get(horas: float = 24.0) -> Any:
        b = bridge()
        if b is None:
            return {"off": True, "detail": OFF[1], "fix": OFF[2]}
        return b.overview(hours=max(1.0, min(168.0, horas)))

    @app.put("/api/malha/config")
    async def mesh_config(request: Request) -> Any:
        b = bridge()
        if b is None:
            return _fail(*OFF)
        data = await _json(request)
        if data is None:
            return _fail("pedido_invalido", "mande a configuração como JSON", "atualize a página do painel")
        try:
            b.prefs_store.update({k: v for k, v in data.items() if k in ("owners", "require_pki", "radio_alerts", "speak", "reply_strangers", "mirror_face", "board_voice", "board_volume")})
        except ValueError as exc:
            return _fail("invalido", str(exc))
        b._oled_state.clear()  # noqa: SLF001 - o rosto liga/desliga na hora
        return b.overview()

    @app.post("/api/malha/enviar")
    async def mesh_send(request: Request) -> Any:
        b = bridge()
        if b is None:
            return _fail(*OFF)
        data = await _json(request)
        if data is None or not isinstance(data.get("texto"), str):
            return _fail("pedido_invalido", "mande {\"texto\": …, \"para\": nó (opcional)}")
        to = data.get("para") or None
        if to:
            n = b.link.node(str(to))
            to = n.id if n is not None else str(to)
        try:
            item = b.link.send_text(data["texto"], to, why="painel")
        except (ValueError, RuntimeError) as exc:
            return _fail("nao_enviada", str(exc), status=409 if isinstance(exc, RuntimeError) else 400)
        if not b.link.connected:
            item["state"] = "na fila (a placa não está conectada)"
        return {"ok": True, "item": item}

    @app.post("/api/malha/simular")
    async def mesh_simulate(request: Request) -> Any:
        b = bridge()
        if b is None:
            return _fail(*OFF)
        data = await _json(request)
        text = str((data or {}).get("texto") or "").strip()
        if not text:
            return _fail("pedido_invalido", "escreva a mensagem que o dono mandaria")
        owners = b.prefs.owners
        owner = owners[0] if owners else {"id": "!00000000", "name": getattr(b.sim.s, "owner_name", "") or "dono"}
        seq = b._sim_seq  # noqa: SLF001 - a resposta desta simulação é a primeira com número maior
        r = b.converse(text, owner, reply_to=None, simulate=True)
        if r is None:
            return _fail("vazio", "sem resposta (mensagem vazia, ou comandos demais seguidos)")
        import anyio

        def mine() -> dict | None:
            return next((x for x in list(b.simulated) if x.get("seq", 0) > seq), None)

        def wait() -> None:  # numa thread: o servidor continua atendendo enquanto o cérebro pensa
            if not isinstance(r, str):
                r.done_event.wait(90.0)
            t0 = time.time()
            while mine() is None and time.time() - t0 < 5.0:  # a entrega roda na thread principal
                time.sleep(0.05)

        await anyio.to_thread.run_sync(wait)
        got = mine()
        if got is None:
            return _fail("demorou", "o cérebro demorou demais para responder", "tente de novo", 504)
        return {"parts": got["parts"], "source": got["source"]}

    @app.post("/api/malha/voz")
    async def mesh_voice(request: Request) -> Any:
        """Fala uma frase pelo alto-falante da placa (o teste do painel): `{"texto": "..."}`; sem texto, uma frase pronta."""
        data = await _json(request)
        if data is None:
            return _fail("pedido_invalido", "mande {} ou {\"texto\": \"...\"} como JSON")
        b = bridge()
        if b is None:
            return _fail(*OFF)
        if data.get("pinos"):  # o teste dos fios: BCLK, LRC e DIN em 3,3 V por 30 s, para medir com o multímetro
            only = {"bclk": 1, "lrc": 2, "din": 3}.get(str(data.get("pinos")).lower(), 0)  # um só: acha fio trocado
            why = b.board_pin_test(only)
            return _fail("sem_voz", why, status=409) if why else {"ok": True, "segundos": 30}
        if data.get("tom"):  # um tom contínuo (Hz), por "segundos": dá para medir a saída do amplificador em tensão alternada
            try:
                text = f"♪{float(data['tom']):g} {float(data.get('segundos') or 10):g}"
            except (TypeError, ValueError):
                return _fail("sem_voz", "tom e segundos são números", status=400)
        else:
            text = str(data.get("texto") or "")[:300] or "Oi! Esta é a minha voz saindo pela placa."
        why = b.board_say(text, force=True)
        if why:
            return _fail("sem_voz", why, status=409)
        return {"ok": True}

    @app.post("/api/malha/demo")
    async def mesh_demo(request: Request) -> Any:
        if await _json(request) is None:
            return _fail("pedido_invalido", "mande {} como JSON")
        b = bridge()
        if b is None:
            return _fail(*OFF)
        if not b.link.connected:
            return _fail("sem_placa", "a placa não está conectada", "ligue a Heltec na USB do notebook", 409)
        return {"ok": True, "detail": b.demo()}

    @app.post("/api/malha/pausar")
    async def mesh_pause(request: Request) -> Any:
        body = await _json(request)  # só JSON: um formulário de outra página não consegue derrubar o rádio
        if body is None:
            return _fail("pedido_invalido", "mande {\"segundos\": …} como JSON")
        b = bridge()
        if b is None:
            return {"ok": True, "paused_s": 0}
        try:
            secs = float(body.get("segundos", 180))
        except (TypeError, ValueError):
            secs = 180.0
        b.link.pause(max(5.0, min(900.0, secs)))
        return {"ok": True, "paused_s": round(b.link.paused_until - b.link.clock())}

    @app.post("/api/malha/retomar")
    async def mesh_resume(request: Request) -> Any:
        if await _json(request) is None:
            return _fail("pedido_invalido", "mande {} como JSON")
        b = bridge()
        if b is not None:
            b.link.resume()
        return {"ok": True}
