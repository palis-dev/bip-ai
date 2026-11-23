"""Ferramentas do Bip (internet, casa, utilidades, computador, criar) — ver `registry.py`.

    reg = build_tools(agent)          # Agent faz isso sozinho em `agent.tools`
    reg.run("clima", {"cidade": "BH"}, ToolContext.from_agent(agent))
"""

from __future__ import annotations

from pathlib import Path

from .registry import LEVELS, Tool, ToolContext, ToolRegistry, ToolResult


def build_tools(agent) -> ToolRegistry:
    from . import activities, basic, cameras, computer, home, web

    s = agent.s
    data_dir = Path(s.db_path).expanduser().parent / "ferramentas"
    reg = ToolRegistry(s, data_dir)
    reg.workspace = Path(s.tools_workspace).expanduser() if s.tools_workspace else Path(s.db_path).expanduser().parent / "bip"
    reg.reminders = home.Reminders(data_dir / "lembretes.json", reg)
    reg.lists = home.Lists(data_dir / "listas.json", reg)
    try:  # câmeras IP da casa (ROBO_IPCAMS); sem nenhuma, a ferramenta `camera` fica indisponível
        from brain.home.ipcam import build_cameras

        reg.cameras, reg.cameras_msg = build_cameras(s)
    except Exception as exc:  # noqa: BLE001 - câmera é opcional: o Bip sobe sem ela
        reg.cameras, reg.cameras_msg = None, f"câmeras da casa: desligadas ({type(exc).__name__})"
    reg.activities = activities.Activities(reg, agent)  # o que o Bip faz em segundo plano (buscas com a câmera…)
    try:  # vigias: o movimento que uma câmera percebe acorda o Bip (brain/home/camwatch.py); `agent.start_background` liga
        from brain.home.camwatch import CamWatch

        reg.watch = CamWatch(agent, reg, data_dir)
    except Exception:  # noqa: BLE001 - opcional: o Bip sobe sem elas
        reg.watch = None
    try:  # Casa 3D: a planta da casa montada a partir de um vídeo (brain/map3d); a ferramenta `mapa_casa` consulta daqui
        from brain.map3d.service import build_maps

        reg.maps = build_maps(s) if getattr(s, "map3d_enabled", True) else None
        if reg.maps is not None:  # perfil "só local": nenhum quadro nem áudio do vídeo sai para a análise
            reg.maps.cloud_allowed = lambda: agent.profile.allows_cloud
    except Exception:  # noqa: BLE001 - opcional: o Bip sobe sem ela
        reg.maps = None
    from . import housemap, mesh, radar, watch

    reg.mesh = None  # a malha LoRa (brain/mesh/bridge.py): o simulador liga quando a placa existe
    reg.radar = None  # o radar de pessoas pelo Wi‑Fi (brain/boards/radar.py): o simulador liga junto com as placas
    for mod in (web, basic, home, cameras, activities, watch, housemap, mesh, radar, computer):
        mod.register(reg)
    return reg


__all__ = ["LEVELS", "Tool", "ToolContext", "ToolRegistry", "ToolResult", "build_tools"]
