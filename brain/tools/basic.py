"""Utilidades: calcular sem errar conta e saber que dia e hora são (modelos pequenos erram as duas coisas)."""

from __future__ import annotations

import ast
import math
import operator
import re
import statistics
from datetime import date, datetime, timedelta

from .registry import Tool, ToolContext, ToolResult

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore[assignment]

_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv,
        ast.Mod: operator.mod, ast.Pow: operator.pow, ast.USub: operator.neg, ast.UAdd: operator.pos}
_FUNCS = {n: getattr(math, n) for n in ("sqrt", "sin", "cos", "tan", "asin", "acos", "atan", "log", "log10", "log2", "exp", "floor", "ceil",
                                         "factorial", "radians", "degrees", "hypot", "gcd")}
_FUNCS.update({"abs": abs, "round": round, "min": min, "max": max, "sum": sum, "media": statistics.mean, "mediana": statistics.median,
               "raiz": math.sqrt, "int": int, "float": float})
_CONST = {"pi": math.pi, "e": math.e, "tau": math.tau}


def safe_eval(expr: str) -> float | int:
    """Avalia uma expressão matemática sem `eval`: só números, operadores, listas e as funções de `_FUNCS`."""
    text = expr.strip().replace("×", "*").replace("÷", "/").replace("^", "**").replace("−", "-")
    if "[" not in text and not re.search(r"[A-Za-z_]\s*\(", text):  # vírgula decimal (em listas e funções, a vírgula separa)
        text = re.sub(r"(\d),(\d)", r"\1.\2", text)
    text = re.sub(r"(\d+(?:\.\d+)?)\s*%\s*de\s*", r"(\1/100)*", text, flags=re.I)  # "15% de 240"
    text = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"(\1/100)", text)
    text = re.sub(r"(?<=\d)\s*x\s*(?=\d)", "*", text)
    if len(text) > 300:
        raise ValueError("expressão longa demais")
    tree = ast.parse(text, mode="eval")

    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            a, b = ev(node.left), ev(node.right)
            if isinstance(node.op, ast.Pow) and (abs(b) > 1000 or abs(a) > 1e6 and abs(b) > 10):
                raise ValueError("potência grande demais")
            return _OPS[type(node.op)](a, b)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
            return _OPS[type(node.op)](ev(node.operand))
        if isinstance(node, ast.Name) and node.id in _CONST:
            return _CONST[node.id]
        if isinstance(node, (ast.List, ast.Tuple)):
            return [ev(x) for x in node.elts]
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS and not node.keywords:
            args = [ev(a) for a in node.args]
            if node.func.id == "factorial" and args and args[0] > 500:
                raise ValueError("fatorial grande demais")
            return _FUNCS[node.func.id](*args)
        raise ValueError("só contas: números, + - * / ^ %, parênteses e funções como raiz(), log(), media()")

    return ev(tree)


def _fmt(v) -> str:
    if isinstance(v, float):
        if v.is_integer() and abs(v) < 1e15:
            return f"{int(v):,}".replace(",", ".")
        s = f"{v:,.6f}".rstrip("0").rstrip(".")
        return s.replace(",", "X").replace(".", ",").replace("X", ".")
    if isinstance(v, int):
        return f"{v:,}".replace(",", ".")
    return str(v)


def calcular(ctx: ToolContext, args: dict) -> ToolResult:
    expr = str(args.get("expressao") or "").strip()
    if not expr:
        return ToolResult("diga a conta", ok=False)
    try:
        v = safe_eval(expr)
    except ZeroDivisionError:
        return ToolResult("divisão por zero", ok=False, summary=f"{expr} → divisão por zero")
    except (ValueError, SyntaxError, TypeError, OverflowError) as exc:
        return ToolResult(f"não consegui calcular “{expr}”: {exc}", ok=False, summary="conta inválida")
    return ToolResult(f"{expr} = {_fmt(v)}", data={"value": v}, summary=f"{expr} = {_fmt(v)}")


DIAS = ["segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo"]
MESES = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"]


def local_now(s) -> datetime:
    tz = getattr(s, "timezone", "America/Sao_Paulo")
    try:
        return datetime.now(ZoneInfo(tz)) if ZoneInfo else datetime.now()
    except Exception:  # noqa: BLE001
        return datetime.now()


def falar_data(d: date) -> str:
    return f"{DIAS[d.weekday()]}, {d.day} de {MESES[d.month - 1]} de {d.year}"


def agora(ctx: ToolContext, args: dict) -> ToolResult:
    now = local_now(ctx.agent.s)
    out = f"Agora: {falar_data(now.date())}, {now:%H:%M} ({getattr(ctx.agent.s, 'timezone', '')})."
    alvo = str(args.get("ate") or "").strip()
    if alvo:
        d = parse_date(alvo, now.date())
        if d is None:
            out += f" Não entendi a data “{alvo}” (use dia/mês ou dia/mês/ano)."
        else:
            n = (d - now.date()).days
            out += (f" Até {falar_data(d)}: {'faltam' if n >= 0 else 'passaram'} {abs(n)} dia{'s' if abs(n) != 1 else ''}"
                    + (f" (~{abs(n) // 7} semanas)" if abs(n) >= 14 else "") + ".")
    return ToolResult(out, summary=out[:100])


def parse_date(text: str, today: date) -> date | None:
    t = text.strip().lower()
    if t in ("hoje",):
        return today
    if t in ("amanhã", "amanha"):
        return today + timedelta(days=1)
    m = re.match(r"(\d{1,2})[/\-.](\d{1,2})(?:[/\-.](\d{2,4}))?$", t)
    if m:
        d, mo = int(m.group(1)), int(m.group(2))
        y = int(m.group(3)) if m.group(3) else today.year
        y = y + 2000 if y < 100 else y
        try:
            res = date(y, mo, d)
        except ValueError:
            return None
        if not m.group(3) and res < today:
            res = date(y + 1, mo, d)
        return res
    m = re.match(r"(\d{1,2}) de ([a-zç]+)(?: de (\d{4}))?$", t)
    if m and m.group(2) in MESES:
        y = int(m.group(3)) if m.group(3) else today.year
        try:
            res = date(y, MESES.index(m.group(2)) + 1, int(m.group(1)))
        except ValueError:
            return None
        if not m.group(3) and res < today:
            res = res.replace(year=y + 1)
        return res
    try:
        return date.fromisoformat(t)
    except ValueError:
        return None


def register(reg) -> None:
    reg.register(Tool("calcular", "Calculadora", "Faz contas exatas (porcentagem, juros, médias, raízes, conversões com números). Use sempre "
                      "que houver conta — não calcule de cabeça.",
                      {"type": "object", "properties": {"expressao": {"type": "string", "description": "ex.: '15% de 240', '(3,5+2)*4^2', 'media([7,8,10])'"}},
                       "required": ["expressao"]}, calcular, category="utilidades", icon="🧮", timeout_s=5.0))
    reg.register(Tool("agora", "Data e hora", "Data e hora de agora na casa; com `ate`, quantos dias faltam para uma data.",
                      {"type": "object", "properties": {"ate": {"type": "string", "description": "data alvo, ex.: '25/12' ou '3 de março'"}}},
                      agora, category="utilidades", icon="🕰️", timeout_s=3.0))
