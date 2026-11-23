"""Página local para escrever um prompt, mandar para o FLUX.2 [dev] no Modal (deploy/modal_flux2.py) e ver a imagem.

    .venv/bin/python deploy/flux2_studio.py            # abre em http://localhost:8770

O servidor roda no seu Mac e chama o app publicado `bip-flux2` pelo login do Modal (~/.modal.toml): nenhum token vai para a
página. Cada imagem é salva em ~/Pictures/FLUX.2/ (nome = data + começo do prompt) e aparece no histórico da página.
A primeira imagem depois de um tempo parado acorda a H200 (2-4 min); as seguintes saem em ~20-40 s.
"""

from __future__ import annotations

import base64
import json
import os
import random
import re
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

import modal

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("PORT", 8770))
OUT = Path.home() / "Pictures" / "FLUX.2"
OUT.mkdir(parents=True, exist_ok=True)

_flux = None
_lock = threading.Lock()


def flux():
    global _flux
    with _lock:
        if _flux is None:
            _flux = modal.Cls.from_name("bip-flux2", "Flux2")()
        return _flux


def slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower().encode("ascii", "ignore").decode())[:40].strip("-")
    return s or "imagem"


def history() -> list[dict]:
    files = sorted(OUT.glob("*.png"), key=lambda p: p.stat().st_mtime, reverse=True)[:60]
    items = []
    for f in files:
        meta = f.with_suffix(".json")
        info = json.loads(meta.read_text()) if meta.exists() else {}
        items.append({"url": f"/img/{f.name}", "name": f.name, **info})
    return items


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # só os pedidos de imagem no terminal
        if args and "/api/generate" in str(args[0]):
            sys.stderr.write("%s\n" % (fmt % args))

    def do_HEAD(self):
        self.send_response(200 if self.path in ("/", "/index.html") else 404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        try:
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):  # a página recarregou no meio; a imagem já está salva no histórico
            pass

    def _json(self, code: int, obj) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            return self._send(200, PAGE.encode(), "text/html; charset=utf-8")
        if self.path == "/api/history":
            return self._json(200, history())
        if self.path.startswith("/img/"):
            f = OUT / Path(unquote(self.path[5:])).name  # .name: nada fora da pasta
            if f.suffix == ".png" and f.exists():
                return self._send(200, f.read_bytes(), "image/png")
        self._send(404, b"nao encontrado", "text/plain")

    def do_POST(self):
        if self.path != "/api/generate":
            return self._send(404, b"nao encontrado", "text/plain")
        try:
            req = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            prompt = str(req.get("prompt", "")).strip()
            if not prompt:
                return self._json(400, {"error": "escreva um prompt"})
            width = int(req.get("width", 1024)) // 16 * 16
            height = int(req.get("height", 1024)) // 16 * 16
            steps = max(1, min(100, int(req.get("steps", 50))))
            guidance = float(req.get("guidance", 4.0))
            seed = req.get("seed")
            seed = int(seed) if seed not in (None, "") else random.randint(0, 2**31 - 1)
            refs = [base64.b64decode(s.split(",", 1)[-1]) for s in req.get("images", [])] or None
        except (ValueError, TypeError) as e:
            return self._json(400, {"error": f"pedido inválido: {e}"})

        t0 = time.time()
        print(f"gerando {width}x{height}, {steps} passos, seed {seed}, {len(refs or [])} ref: {prompt[:80]!r}", flush=True)
        try:
            png = flux().generate.remote(prompt, width, height, steps, guidance, seed, refs)
        except Exception as e:  # erro do Modal / do pipeline: mostra na página
            print(f"  falhou: {type(e).__name__}: {e}"[:600], flush=True)
            return self._json(502, {"error": f"{type(e).__name__}: {e}"[:600]})
        secs = round(time.time() - t0, 1)
        print(f"  pronta em {secs} s", flush=True)

        name = f"{datetime.now():%Y%m%d-%H%M%S}-{slug(prompt)}.png"
        (OUT / name).write_bytes(png)
        info = {"prompt": prompt, "width": width, "height": height, "steps": steps, "guidance": guidance, "seed": seed,
                "refs": len(refs or []), "seconds": secs}
        (OUT / name).with_suffix(".json").write_text(json.dumps(info, ensure_ascii=False))
        self._json(200, {"url": f"/img/{name}", "name": name, **info})


PAGE = r"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>FLUX.2 Studio</title>
<style>
:root {
  --bg: #f6f5f2; --panel: #ffffff; --ink: #1b1b1a; --muted: #6b6a66; --line: #e3e1db;
  --accent: #4b3fd6; --accent-ink: #ffffff; --soft: #efedff; --err: #b42318; --err-bg: #fef3f2;
  --radius: 14px; color-scheme: light;
}
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    --bg: #121211; --panel: #1c1c1a; --ink: #ecebe7; --muted: #9c9a93; --line: #2e2d2a;
    --accent: #8b81ff; --accent-ink: #121211; --soft: #24223d; --err: #ff8a7a; --err-bg: #2d1714; color-scheme: dark;
  }
}
:root[data-theme="dark"] {
  --bg: #121211; --panel: #1c1c1a; --ink: #ecebe7; --muted: #9c9a93; --line: #2e2d2a;
  --accent: #8b81ff; --accent-ink: #121211; --soft: #24223d; --err: #ff8a7a; --err-bg: #2d1714; color-scheme: dark;
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--ink); font: 15px/1.5 ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif; }
main { max-width: 1240px; margin: 0 auto; padding: 24px 16px 48px; }
header { display: flex; align-items: baseline; gap: 12px; margin-bottom: 20px; }
h1 { font-size: 20px; margin: 0; letter-spacing: -0.01em; }
header span { color: var(--muted); font-size: 13px; }
.grid { display: grid; grid-template-columns: minmax(300px, 400px) 1fr; gap: 20px; align-items: start; }
@media (max-width: 820px) { .grid { grid-template-columns: 1fr; } }
.card { background: var(--panel); border: 1px solid var(--line); border-radius: var(--radius); padding: 16px; }
label { display: block; font-size: 12px; font-weight: 600; color: var(--muted); margin: 14px 0 6px; text-transform: uppercase; letter-spacing: .04em; }
label:first-child { margin-top: 0; }
textarea, input, select { width: 100%; font: inherit; color: var(--ink); background: var(--bg); border: 1px solid var(--line); border-radius: 10px; padding: 10px 12px; }
textarea { min-height: 150px; resize: vertical; }
textarea:focus, input:focus, select:focus { outline: 2px solid var(--accent); outline-offset: -1px; border-color: transparent; }
.row { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
.sizes { display: flex; flex-wrap: wrap; gap: 6px; }
.sizes button { flex: 1 1 auto; font: inherit; font-size: 13px; padding: 7px 8px; border-radius: 9px; border: 1px solid var(--line); background: var(--bg); color: var(--ink); cursor: pointer; }
.sizes button[aria-pressed="true"] { background: var(--soft); border-color: var(--accent); color: var(--accent); font-weight: 600; }
.drop { border: 1.5px dashed var(--line); border-radius: 12px; padding: 18px 12px; text-align: center; color: var(--muted); font-size: 13px; cursor: pointer; display: flex; flex-direction: column; align-items: center; gap: 8px; transition: background .15s, border-color .15s; }
.drop:hover { border-color: var(--accent); }
.drop svg { width: 26px; height: 26px; color: var(--accent); }
.upbtn { font: inherit; font-weight: 600; font-size: 14px; padding: 8px 16px; border-radius: 9px; border: 1px solid var(--accent); background: var(--soft); color: var(--accent); cursor: pointer; }
.drop small { font-size: 12px; }
.drop.over { border-color: var(--accent); background: var(--soft); }
.thumbs { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 8px; }
.thumbs div { position: relative; }
.thumbs img { width: 84px; height: 84px; object-fit: cover; border-radius: 8px; border: 1px solid var(--line); display: block; }
.thumbs button { position: absolute; top: -6px; right: -6px; width: 20px; height: 20px; border-radius: 50%; border: 0; background: var(--ink); color: var(--bg); font-size: 12px; line-height: 20px; cursor: pointer; padding: 0; }
details { margin-top: 14px; }
summary { cursor: pointer; color: var(--muted); font-size: 13px; }
.go { width: 100%; margin-top: 16px; padding: 12px; font: inherit; font-weight: 600; border: 0; border-radius: 11px; background: var(--accent); color: var(--accent-ink); cursor: pointer; }
.go:disabled { opacity: .55; cursor: progress; }
.hint { font-size: 12px; color: var(--muted); margin-top: 8px; text-align: center; }
.stage { min-height: 420px; display: flex; flex-direction: column; align-items: center; justify-content: center; text-align: center; gap: 10px; }
.stage img { max-width: 100%; max-height: 78vh; border-radius: 10px; display: block; }
.stage .empty { color: var(--muted); }
.meta { display: flex; flex-wrap: wrap; gap: 8px 16px; justify-content: center; font-size: 13px; color: var(--muted); }
.meta a, .meta button { color: var(--accent); background: none; border: 0; font: inherit; cursor: pointer; padding: 0; text-decoration: none; }
.err { background: var(--err-bg); color: var(--err); border-radius: 10px; padding: 10px 12px; font-size: 13px; max-width: 560px; word-break: break-word; }
.spinner { width: 34px; height: 34px; border: 3px solid var(--line); border-top-color: var(--accent); border-radius: 50%; animation: spin 0.9s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
h2 { font-size: 14px; color: var(--muted); font-weight: 600; margin: 28px 0 10px; }
.gallery { display: grid; grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: 10px; }
.gallery button { padding: 0; border: 1px solid var(--line); border-radius: 10px; overflow: hidden; background: var(--panel); cursor: pointer; aspect-ratio: 1; }
.gallery img { width: 100%; height: 100%; object-fit: cover; display: block; }
</style>
</head>
<body>
<main>
  <header><h1>FLUX.2 Studio</h1><span>FLUX.2 [dev] · H200 no Modal</span></header>
  <div class="grid">
    <form class="card" id="form">
      <label for="prompt">Prompt</label>
      <textarea id="prompt" placeholder="Descreva a imagem… ex.: um robô simpático de corpo redondo regando plantas numa varanda, luz de fim de tarde, foto" required></textarea>

      <label>Tamanho</label>
      <div class="sizes" id="sizes">
        <button type="button" data-w="1024" data-h="1024" aria-pressed="true">1:1</button>
        <button type="button" data-w="1344" data-h="768" aria-pressed="false">16:9</button>
        <button type="button" data-w="768" data-h="1344" aria-pressed="false">9:16</button>
        <button type="button" data-w="1152" data-h="896" aria-pressed="false">4:3</button>
        <button type="button" data-w="896" data-h="1152" aria-pressed="false">3:4</button>
      </div>

      <label>Imagem (opcional) — para editar ou usar como referência</label>
      <div class="drop" id="drop" role="button" tabindex="0" aria-label="Enviar imagem">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 16V4M7 9l5-5 5 5"/><path d="M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3"/></svg>
        <button type="button" class="upbtn" id="upbtn">Enviar imagem</button>
        <small>ou arraste aqui · ou cole com ⌘V · até 6 imagens</small>
      </div>
      <input type="file" id="file" accept="image/*" multiple hidden>
      <div class="thumbs" id="thumbs"></div>

      <details>
        <summary>Avançado</summary>
        <div class="row">
          <div><label for="w">Largura</label><input id="w" type="number" min="256" max="2048" step="16" value="1024"></div>
          <div><label for="h">Altura</label><input id="h" type="number" min="256" max="2048" step="16" value="1024"></div>
        </div>
        <div class="row">
          <div><label for="steps">Passos</label><input id="steps" type="number" min="1" max="100" value="50"></div>
          <div><label for="guidance">Guidance</label><input id="guidance" type="number" min="0" max="20" step="0.5" value="4"></div>
        </div>
        <label for="seed">Seed (vazio = aleatória)</label><input id="seed" type="number" min="0" placeholder="aleatória">
      </details>

      <button class="go" id="go" type="submit">Gerar imagem</button>
      <div class="hint">⌘/Ctrl + Enter · a 1ª imagem acorda a GPU (2–4 min)</div>
    </form>

    <section class="card stage" id="stage"><div class="empty">A imagem aparece aqui.</div></section>
  </div>

  <h2 id="histTitle" hidden>Histórico</h2>
  <div class="gallery" id="gallery"></div>
</main>
<script>
const $ = (id) => document.getElementById(id);
const refs = [];
let pending = 0;
let timer = null;

function esc(s) { return String(s).replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c])); }

$("sizes").addEventListener("click", (e) => {
  const b = e.target.closest("button"); if (!b) return;
  for (const x of $("sizes").children) x.setAttribute("aria-pressed", x === b);
  $("w").value = b.dataset.w; $("h").value = b.dataset.h;
});
for (const id of ["w", "h"]) $(id).addEventListener("input", () => {
  for (const x of $("sizes").children) x.setAttribute("aria-pressed", x.dataset.w === $("w").value && x.dataset.h === $("h").value);
});

function addFiles(files) {
  for (const f of files) {
    if (!f.type.startsWith("image/")) continue;
    if (refs.length + pending >= 6) { alert("No máximo 6 imagens de referência."); break; }
    pending++;
    const r = new FileReader();
    r.onload = () => { pending--; refs.push(r.result); drawThumbs(); };
    r.onerror = () => { pending--; };
    r.readAsDataURL(f);
  }
}
function drawThumbs() {
  $("thumbs").innerHTML = refs.map((src, i) => `<div><img src="${src}" alt="referência ${i + 1}"><button type="button" data-i="${i}" aria-label="remover">×</button></div>`).join("");
}
$("thumbs").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) { refs.splice(+b.dataset.i, 1); drawThumbs(); } });
$("drop").addEventListener("click", () => $("file").click());
$("drop").addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); $("file").click(); } });
document.addEventListener("paste", (e) => {
  const files = [...(e.clipboardData?.files || [])].filter(f => f.type.startsWith("image/"));
  if (files.length) { e.preventDefault(); addFiles(files); }
});
$("file").addEventListener("change", (e) => { addFiles(e.target.files); e.target.value = ""; });
$("drop").addEventListener("dragover", (e) => { e.preventDefault(); $("drop").classList.add("over"); });
$("drop").addEventListener("dragleave", () => $("drop").classList.remove("over"));
$("drop").addEventListener("drop", (e) => { e.preventDefault(); $("drop").classList.remove("over"); addFiles(e.dataTransfer.files); });

$("prompt").addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) $("form").requestSubmit(); });

function show(item) {
  $("stage").innerHTML = `<img src="${item.url}" alt="${esc(item.prompt || "")}">
    <div class="meta">
      <span>${item.width}×${item.height}</span><span>seed ${item.seed}</span><span>${item.steps} passos</span>
      ${item.seconds ? `<span>${item.seconds} s</span>` : ""}
      <a href="${item.url}" download="${esc(item.name)}">baixar</a>
      <button type="button" id="reuse">usar este prompt</button>
    </div>`;
  $("reuse").onclick = () => {
    $("prompt").value = item.prompt || ""; $("w").value = item.width; $("h").value = item.height;
    $("steps").value = item.steps; $("guidance").value = item.guidance; $("seed").value = item.seed;
    $("w").dispatchEvent(new Event("input")); $("prompt").focus();
  };
}

async function loadHistory() {
  try {
    const items = await (await fetch("/api/history")).json();
    $("histTitle").hidden = !items.length;
    $("gallery").innerHTML = items.map((it, i) => `<button type="button" data-i="${i}" title="${esc(it.prompt || it.name)}"><img loading="lazy" src="${it.url}" alt=""></button>`).join("");
    $("gallery").onclick = (e) => { const b = e.target.closest("button"); if (b) { show(items[+b.dataset.i]); window.scrollTo({ top: 0, behavior: "smooth" }); } };
  } catch {}
}

$("form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const prompt = $("prompt").value.trim(); if (!prompt) return;
  $("go").disabled = true;
  const t0 = Date.now();
  $("stage").innerHTML = `<div class="spinner"></div><div id="status">Gerando… 0 s</div>`;
  timer = setInterval(() => {
    const s = Math.round((Date.now() - t0) / 1000);
    const st = $("status"); if (st) st.textContent = s > 45 ? `Acordando a GPU… ${s} s (a primeira leva 2–4 min)` : `Gerando… ${s} s`;
  }, 1000);
  try {
    const r = await fetch("/api/generate", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({
      prompt, width: +$("w").value, height: +$("h").value, steps: +$("steps").value, guidance: +$("guidance").value,
      seed: $("seed").value === "" ? null : +$("seed").value, images: refs,
    }) });
    const data = await r.json();
    if (!r.ok) throw new Error(data.error || `erro ${r.status}`);
    show(data); loadHistory();
  } catch (err) {
    $("stage").innerHTML = `<div class="err">Não deu certo: ${esc(err.message)}</div>`;
  } finally {
    clearInterval(timer); $("go").disabled = false;
  }
});

loadHistory();
</script>
</body>
</html>
"""


if __name__ == "__main__":
    print(f"FLUX.2 Studio em http://localhost:{PORT}  (imagens em {OUT})")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
