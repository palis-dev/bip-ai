"""Sobe o painel numa thread ao lado do simulador (uvicorn em modo embutido)."""

from __future__ import annotations

import socket
import threading
import time
from typing import Any

from brain.core.agent import Agent

from .app import create_app
from .events import EventBus


def _port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.2)
        return sock.connect_ex((host, port)) != 0


def start_panel(agent: Agent, *, sim: Any | None = None, host: str = "127.0.0.1", port: int = 8765, open_browser: bool = False,
                wait_s: float = 5.0) -> tuple[str, EventBus]:
    """Inicia o servidor em background e devolve (url, barramento de eventos). Se a porta estiver ocupada, tenta as seguintes."""
    import uvicorn

    bus = EventBus()
    for candidate in range(port, port + 10):
        if _port_free(host, candidate):
            port = candidate
            break
    app = create_app(agent, sim=sim, bus=bus)
    config = uvicorn.Config(app, host=host, port=port, log_level="warning", access_log=False)
    server = uvicorn.Server(config)

    def run() -> None:
        try:
            server.run()
        except Exception as exc:  # noqa: BLE001
            bus.publish("error", {"text": f"painel caiu: {exc}"})

    thread = threading.Thread(target=run, name="painel-web", daemon=True)
    thread.start()
    deadline = time.time() + wait_s
    while time.time() < deadline and not server.started:
        time.sleep(0.05)
    if not server.started:
        raise RuntimeError(f"o painel não subiu em {host}:{port}")
    url = f"http://{host}:{port}"
    if sim is not None:
        sim.panel_url = url
        sim.events = bus
        rt = getattr(sim, "realtime", None)
        if rt is not None:
            rt.events = bus
    if open_browser:
        import webbrowser

        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    return url, bus
