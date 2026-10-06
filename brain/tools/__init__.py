"""Ferramentas do Bip (internet, casa, utilidades, computador, criar) — ver `registry.py`.

    reg = build_tools(agent)          # Agent faz isso sozinho em `agent.tools`
    reg.run("clima", {"cidade": "BH"}, ToolContext.from_agent(agent))
"""

from __future__ import annotations

from pathlib import Path

from .registry import LEVELS, Tool, ToolContext, ToolRegistry, ToolResult


def build_tools(agent) -> ToolRegistry:
    from . import basic, computer, home, web

    s = agent.s
    data_dir = Path(s.db_path).expanduser().parent / "ferramentas"
    reg = ToolRegistry(s, data_dir)
    reg.workspace = Path(s.tools_workspace).expanduser() if s.tools_workspace else Path(s.db_path).expanduser().parent / "bip"
    reg.reminders = home.Reminders(data_dir / "lembretes.json", reg)
    reg.lists = home.Lists(data_dir / "listas.json", reg)
    for mod in (web, basic, home, computer):
        mod.register(reg)
    return reg


__all__ = ["LEVELS", "Tool", "ToolContext", "ToolRegistry", "ToolResult", "build_tools"]
