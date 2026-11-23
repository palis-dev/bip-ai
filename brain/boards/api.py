"""As rotas das placas (`/api/boards…`): é o que a tela "Placas" do painel chama.

`install_boards(app, bus, get_manager)` é chamado por `create_app`. O gerente (`BoardManager`) é buscado **a cada pedido**:
no `robo-sim` o painel sobe antes dos links, e sem gerente (painel sozinho, `ROBO_BOARDS_ENABLED=false`) toda rota responde 409.

- todas são nível dono: ficam fora dos prefixos de aparelho de `brain/home/api.py`, sem registrar nada;
- nenhuma pega o cadeado do agente: gravar uma placa não pode travar o cérebro;
- erro sempre como {"detail", "code", "fix"} (o que aconteceu, o código do catálogo `ERRORS`, o que fazer). Nunca 422 e nunca o
  corpo do pedido de volta: ele pode trazer a senha do Wi‑Fi. Por isso o corpo é lido cru e conferido aqui, à mão;
- `PUT /api/boards/wifi` só por canal seguro: no próprio notebook ou pelo https do Bip;
- os avisos ao vivo (tipo `placas` no barramento) saem do próprio gerente, só com {kind, id?, status?, phase?, progress?}:
  o `/api/events` é lido por qualquer aparelho da casa. A tela busca o resto em `GET /api/boards`.
"""

from __future__ import annotations

import json
from typing import Any, Callable

from fastapi import Depends, Request
from fastapi.responses import JSONResponse

from brain.home.api import who

from .manager import ERRORS, BoardError, BoardManager
from .registry import ID_RE

OFF = "placas desligadas neste modo — rode ./scripts/bip (ROBO_BOARDS_ENABLED=true)"
INSECURE = "por segurança, a senha do Wi‑Fi só é aceita neste notebook (http://localhost:8765/painel) ou pelo endereço https do Bip"
MAX_BODY = 4096  # bytes: os pedidos das placas são objetos pequenos


def _bad(message: str, code: str = "pedido_invalido", fix: str = "atualize a página do painel e tente de novo", status: int = 400) -> BoardError:
    """Erro da rota (fora do catálogo do gerente), no mesmo formato dos outros. O texto é sempre fixo."""
    return BoardError(code, message, fix=fix, status=status)


def _obj(raw: bytes) -> dict:
    """O corpo do pedido como objeto JSON. O erro não repete o que veio (pode ser a senha do Wi‑Fi)."""
    try:
        data = json.loads(raw) if raw and len(raw) <= MAX_BODY else None
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        raise _bad("pedido inválido: o corpo tem de ser um objeto JSON pequeno")
    return data


def _text(body: dict, key: str) -> str:
    v = body.get(key)
    return v if isinstance(v, str) else ""


def _safe(fn: Callable[..., Any], *args: Any, **kw: Any) -> Any:
    """Chama o gerente. O inesperado vira erro de texto fixo (só o nome do tipo): a mensagem de uma exceção qualquer não vai para a tela."""
    try:
        return fn(*args, **kw)
    except BoardError:
        raise
    except Exception as exc:  # noqa: BLE001 - ver a docstring
        raise BoardError("erro", f"{ERRORS['erro']['message']} ({type(exc).__name__})") from None


def boards_summary(get_manager: Callable[[], BoardManager | None]) -> dict | None:
    """Para o `/api/state`: {"total", "online", "usb"}; None sem gerente (ou se ele falhar: o estado geral não cai por causa das placas)."""
    try:
        m = get_manager()
        return m.summary() if m is not None else None
    except Exception:  # noqa: BLE001 - ver a docstring
        return None


async def _raw(request: Request) -> bytes:
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        return b""  # text/plain e formulário: o que uma página de outro site consegue mandar sem preflight
    return await request.body()


def install_boards(app: Any, bus: Any, get_manager: Callable[[], BoardManager | None]) -> None:  # noqa: ARG001 - `bus`: quem publica é o gerente
    """Registra as rotas `/api/boards…`. As fixas (`/wifi`, `/usb/…`, `/job`) vêm antes das de `{bid}`."""

    async def _board_error(request: Request, exc: BoardError) -> JSONResponse:  # noqa: ARG001
        return JSONResponse(status_code=exc.status, content=exc.as_dict())

    app.add_exception_handler(BoardError, _board_error)

    def manager() -> BoardManager:
        m = get_manager()
        if m is None:
            raise _bad(OFF, "desligadas", "suba o Bip com ./scripts/bip e ROBO_BOARDS_ENABLED=true no .env", 409)
        return m

    @app.get("/api/boards")
    def boards_list() -> dict:
        """Placas (ESP e sensores): cadastro com o estado ao vivo, a USB, o Wi‑Fi guardado (sem a senha), as ferramentas e a tarefa."""
        return _safe(manager().snapshot)

    @app.get("/api/boards/radar")
    def boards_radar() -> dict:
        """Radar de pessoas pelo Wi‑Fi: o balanço do sinal de cada placa, em que cômodos há movimento e os últimos movimentos."""
        return _safe(manager().radar_view)

    # ------------------------------------------------------------ o Wi‑Fi das placas
    @app.get("/api/boards/wifi")
    def boards_wifi() -> dict:
        """A rede guardada para as placas: só o nome, se há senha e quando foi salva."""
        return _safe(manager().wifi)

    @app.put("/api/boards/wifi")
    def boards_wifi_set(request: Request, raw: bytes = Depends(_raw)) -> dict:
        """Guarda a rede e a senha que vão para as placas pelo cabo. Só neste notebook ou pelo https."""
        m = manager()
        w = who(request)
        if not (w.secure or w.local):
            raise _bad(INSECURE, "canal_inseguro", "abra o painel no próprio notebook, ou pelo endereço https do Bip, e digite de novo")
        body = _obj(raw)
        ssid, password = body.get("ssid"), body.get("password")
        if not isinstance(ssid, str) or not isinstance(password, str):
            raise BoardError("wifi_invalido", "mande o nome da rede (ssid) e a senha (password) como texto")
        return _safe(m.set_wifi, ssid, password)

    @app.delete("/api/boards/wifi")
    def boards_wifi_clear() -> dict:
        """Apaga a rede guardada (as placas já configuradas continuam com a delas)."""
        _safe(manager().clear_wifi)
        return {"ok": True}

    # ------------------------------------------------------------ a USB e a tarefa
    @app.post("/api/boards/usb/probe")
    def boards_usb_probe(raw: bytes = Depends(_raw)) -> dict:
        """Começa a identificar a placa de uma porta USB. Devolve a tarefa (acompanhe em GET /api/boards/job)."""
        m = manager()
        return _safe(m.start_probe, _text(_obj(raw), "port"))

    @app.post("/api/boards/usb/setup")
    def boards_usb_setup(raw: bytes = Depends(_raw)) -> dict:
        """Começa a gravar e configurar a placa de uma porta USB. Devolve a tarefa."""
        m = manager()
        body = _obj(raw)
        return _safe(m.start_setup, _text(body, "port"), name=_text(body, "name"), role=_text(body, "role"), place=_text(body, "place"),
                     flash=_text(body, "flash") or "auto", allow_erase=body.get("allow_erase") is True, env=_text(body, "env") or None,
                     skip_scan=body.get("skip_scan") is True)

    @app.get("/api/boards/job")
    def boards_job() -> dict | None:
        """A última tarefa de USB (rodando ou terminada), ou null."""
        return _safe(manager().job)

    @app.post("/api/boards/job/cancel")
    def boards_job_cancel() -> dict:
        """Pede para a tarefa em andamento parar."""
        return _safe(manager().cancel)

    # ------------------------------------------------------------ uma placa do cadastro
    @app.put("/api/boards/{bid}")
    def boards_update(bid: str, raw: bytes = Depends(_raw)) -> dict:
        """Troca o nome e/ou o cômodo da placa (só no Bip; a placa nem fica sabendo)."""
        m = manager()
        if not ID_RE.fullmatch(bid):
            raise BoardError("nao_encontrada")
        body = _obj(raw)
        name, place = body.get("name"), body.get("place")
        if not isinstance(name, (str, type(None))) or not isinstance(place, (str, type(None))):
            raise _bad("pedido inválido: o nome e o cômodo têm de ser texto")
        return _safe(m.update, bid, name=name, place=place)

    @app.post("/api/boards/{bid}/forget")
    def boards_forget(bid: str) -> dict:
        """Esquece a placa: o Bip deixa de ouvi-la (ela continua com o Wi‑Fi gravado até ser configurada de novo pela USB)."""
        m = manager()
        if not ID_RE.fullmatch(bid) or not _safe(m.forget, bid):
            raise BoardError("nao_encontrada")
        return {"ok": True}
