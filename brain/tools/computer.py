"""Criar e guardar no notebook: o "caderno do Bip" (uma pasta só dele, para notas, textos e rascunhos) e desenhar imagens.

A pasta do Bip (`ROBO_TOOLS_WORKSPACE`, padrão `<dados>/bip`) é o canto dele: lá ele cria, lê e organiza à vontade. Fora
dela, arquivos são coisa do dono. Estas ferramentas NÃO rodam comandos nem código do sistema — o Bip não controla o
computador. (Essa capacidade foi deixada de fora de propósito; se um dia você quiser, ela entra pelo mesmo registro de
ferramentas, no seu próprio notebook de confiança.)
"""

from __future__ import annotations

import base64
import re
import shutil
import time
from pathlib import Path

from .registry import Tool, ToolContext, ToolResult

MAX_READ = 2_000_000


def _cap(text: str, n: int) -> str:
    text = text or ""
    return text if len(text) <= n else text[: n // 2] + f"\n[… {len(text) - n} caracteres cortados …]\n" + text[-n // 2:]


def _ws(ctx: ToolContext) -> Path:
    ws = Path(ctx.agent.tools.workspace)
    ws.mkdir(parents=True, exist_ok=True)
    return ws


def _resolve_path(ctx: ToolContext, raw: str) -> tuple[Path, bool]:
    """(caminho, dentro_da_pasta_do_bip)."""
    import os

    ws = _ws(ctx).resolve()
    raw = (raw or "").strip()
    p = Path(os.path.expanduser(raw)) if raw.startswith(("/", "~")) else ws / raw
    p = p.resolve()
    inside = p == ws or ws in p.parents
    return p, inside


def arquivos(ctx: ToolContext, args: dict) -> ToolResult:
    acao = str(args.get("acao") or "listar").lower()
    path, inside = _resolve_path(ctx, str(args.get("caminho") or ""))
    if not inside and not ctx.is_owner:
        return ToolResult(f"fora da pasta do Bip só o {ctx.agent.s.owner_name} pode mexer", ok=False, summary="fora da pasta: recusado")
    ws = _ws(ctx).resolve()
    rel = str(path.relative_to(ws)) if inside and path != ws else (str(path) if not inside else ".")
    if acao in ("escrever", "anexar", "apagar", "excluir", "mover") and ctx.agent.tools.tainted(ctx.channel):
        return ToolResult("ainda não: você leu conteúdo da internet depois da última fala de uma pessoa — confirme com ela e, se ela pedir de "
                          "novo, eu faço.", ok=False, summary="aguardando nova fala")
    if acao == "listar":
        if not path.exists():
            return ToolResult(f"{rel} não existe", ok=False)
        if path.is_file():
            st = path.stat()
            return ToolResult(f"{rel}: arquivo de {st.st_size} bytes, alterado em {time.strftime('%d/%m %H:%M', time.localtime(st.st_mtime))}")
        entries = sorted(path.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
        entries = [e for e in entries if e.name not in (".tmp",) and not e.name.startswith(".DS_")][:80]
        lines = [f"{'📁' if e.is_dir() else '📄'} {e.name}" + ("" if e.is_dir() else f" ({e.stat().st_size} B)") for e in entries]
        return ToolResult(f"{rel}/ ({len(entries)} itens)\n" + ("\n".join(lines) or "(vazia)"), summary=f"listou {rel}")
    if acao == "ler":
        if not path.is_file():
            return ToolResult(f"{rel} não é um arquivo", ok=False)
        if path.stat().st_size > MAX_READ:
            return ToolResult(f"{rel} é grande demais para ler inteiro ({path.stat().st_size // 1024} KB)", ok=False)
        data = path.read_bytes()
        if b"\x00" in data[:4096]:
            return ToolResult(f"{rel} é binário ({len(data)} bytes)", data={"binary": True})
        limit = max(500, min(30000, int(args.get("limite") or 12000)))
        return ToolResult(f"{rel}:\n{_cap(data.decode('utf-8', errors='replace'), limit)}", summary=f"leu {rel}")
    if acao in ("escrever", "anexar"):
        content = str(args.get("conteudo") or "")
        if path.is_dir():
            return ToolResult(f"{rel} é uma pasta", ok=False)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a" if acao == "anexar" else "w", encoding="utf-8") as f:
            f.write(content)
        return ToolResult(f"{'Acrescentei em' if acao == 'anexar' else 'Salvei'} {rel} ({len(content)} caracteres)", summary=f"{acao} {rel}")
    if acao in ("apagar", "excluir"):
        if not path.exists():
            return ToolResult(f"{rel} não existe", ok=False)
        if path == ws:
            return ToolResult("não apago a pasta do Bip inteira", ok=False)
        if not inside and not args.get("confirmado"):
            return ToolResult(f"apagar {path} (fora da pasta do Bip) pede confirmação: pergunte e chame de novo com confirmado=true", ok=False)
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
        return ToolResult(f"Apaguei {rel}", summary=f"apagou {rel}")
    if acao == "mover":
        dest, dest_inside = _resolve_path(ctx, str(args.get("destino") or ""))
        if not dest_inside and not ctx.is_owner:
            return ToolResult("o destino fica fora da pasta do Bip", ok=False)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(path), str(dest))
        return ToolResult(f"Movi {rel} para {dest}", summary=f"moveu {rel}")
    return ToolResult(f"ação desconhecida: {acao}", ok=False)


def gerar_imagem(ctx: ToolContext, args: dict) -> ToolResult:
    from openai import OpenAI

    s = ctx.agent.s
    prompt = str(args.get("descricao") or "").strip()
    if not prompt:
        return ToolResult("descreva a imagem", ok=False)
    size = {"quadrada": "1024x1024", "retrato": "1024x1536", "paisagem": "1536x1024"}.get(str(args.get("formato") or "quadrada"), "1024x1024")
    client = OpenAI(api_key=s.openai_api_key, base_url=s.cloud_base_url or None, timeout=120.0, max_retries=1)
    resp = client.images.generate(model=s.tools_image_model, prompt=prompt, size=size, n=1)
    item = resp.data[0]
    raw = base64.b64decode(item.b64_json) if getattr(item, "b64_json", None) else None
    if raw is None and getattr(item, "url", None):
        import httpx

        raw = httpx.get(item.url, timeout=60).content
    if not raw:
        return ToolResult("a geração não devolveu imagem", ok=False)
    folder = _ws(ctx) / "imagens"
    folder.mkdir(exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "-", prompt.lower())[:40].strip("-") or "imagem"
    name = f"{time.strftime('%Y%m%d-%H%M%S')}-{slug}.png"
    (folder / name).write_bytes(raw)
    rel = f"imagens/{name}"
    if args.get("mostrar", True) is not False:
        ctx.agent.tools.announce({"kind": "mostrar", "device_id": getattr(ctx.device, "id", None),
                                  "card": {"type": "imagem", "title": prompt[:80], "image": f"/api/tools/files/{rel}"}})
    return ToolResult(f"Desenhei e já está na tela: “{prompt[:80]}” (salvo em {rel}).", data={"file": rel}, summary=f"desenhou: {prompt[:50]}")


def register(reg) -> None:
    S = {"type": "string"}
    need_key = (lambda: None if reg.s.openai_api_key else "precisa da OPENAI_API_KEY no notebook")
    reg.register(Tool("gerar_imagem", "Desenhar", "Cria uma imagem nova a partir de uma descrição (desenho, ilustração, foto imaginária) e "
                      "mostra na tela. Ótimo para histórias e brincadeiras.",
                      {"type": "object", "properties": {"descricao": S, "formato": {"type": "string", "enum": ["quadrada", "retrato", "paisagem"]},
                                                        "mostrar": {"type": "boolean"}}, "required": ["descricao"]},
                      gerar_imagem, level="casa", category="criar", icon="🎨", timeout_s=150.0, available=need_key))
    reg.register(Tool("arquivos", "Caderno do Bip", "Lista, lê, escreve, acrescenta e organiza arquivos na pasta do Bip (o caderno dele: notas, "
                      "textos, rascunhos). Só o dono alcança o resto do notebook, e nunca roda comandos ou código.",
                      {"type": "object", "properties": {"acao": {"type": "string", "enum": ["listar", "ler", "escrever", "anexar", "apagar", "mover"]},
                                                        "caminho": S, "conteudo": S, "destino": S, "limite": {"type": "integer"},
                                                        "confirmado": {"type": "boolean"}},
                       "required": ["acao"]}, arquivos, level="casa", category="computador", icon="🗂️", timeout_s=20.0))
