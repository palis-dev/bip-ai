"""A ferramenta `radar`: em que cômodos da casa há movimento agora, pelo balanço do sinal de Wi‑Fi das placas.

O radar (`brain/boards/radar.py`) é ligado pelo simulador em `reg.radar`, junto com as placas. Ele só responde quando
perguntam: não avisa ninguém sozinho. O que sai daqui é um resumo (lugares e há quanto tempo), sem nada de fora da casa.
"""

from __future__ import annotations

from typing import Any

from brain.boards.radar import ago

from .registry import Tool, ToolContext


def radar(ctx: ToolContext, args: dict) -> Any:
    reg = ctx.agent.tools if ctx.agent is not None else None
    r = getattr(reg, "radar", None)
    if r is None:
        return "O radar de Wi‑Fi não está ligado no Bip."
    text = r.describe()
    if str(args.get("acao") or "ver") == "historico":
        events = [e for e in r.snapshot()["events"] if e["kind"] == "movimento"][:8]
        if not events:
            return text + " Não anotei nenhum movimento desde que liguei."
        text += " Últimos movimentos: " + "; ".join(f"{e['zone']} ({ago(e['age_s'])})" for e in events) + "."
    return text


def register(reg) -> None:
    reg.register(Tool("radar", "Radar de pessoas", "Radar de presença pelo Wi‑Fi da casa: o sinal entre cada placa e o roteador balança quando "
                      "alguém passa, e cruzando as placas dá para saber o cômodo. Use para 'tem alguém na cozinha?', 'tem gente se mexendo em "
                      "casa?', 'onde teve movimento?'. acao=ver diz onde há movimento agora e há pouco; acao=historico acrescenta os últimos "
                      "movimentos. Sente movimento, não gente parada, e não sabe quem é: diga isso se a resposta depender disso.",
                      {"type": "object", "properties": {"acao": {"type": "string", "enum": ["ver", "historico"]}}},
                      radar, level="casa", category="casa", icon="🛜", timeout_s=10.0,
                      available=lambda: None if getattr(reg, "radar", None) is not None else "o radar de Wi‑Fi não está ligado (precisa das placas bip-node)"))
