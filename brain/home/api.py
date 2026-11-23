"""Rotas do app do Bip (qualquer aparelho da casa) e a porta de entrada.

`install_home(app, agent, sim, bus, ctx)` é chamado por `create_app`. Sem `ctx.registry` (simulador local, testes) tudo é
aberto como antes (só o notebook acessa). No modo casa (`./scripts/bip`):

- **sem cadastro**: qualquer aparelho da rede de casa abre o Bip direto; na primeira visita ganha um identificador em
  silêncio (cookie) só para o Bip lembrar dele e descobrir, conversando e olhando, de quem ele é (`devices.py`);
- **só a rede de casa**: pedidos de fora da rede local (internet) são recusados;
- **quem fala é quem a câmera vê**: o app manda quadros da câmera frontal e o notebook reconhece o rosto (`sight.py`);
- **o painel completo é do dono**: no próprio notebook, ou num aparelho do dono que a câmera dele já confirmou (ou que
  está vendo o dono agora). Dizer "esse celular é meu" ensina de quem é o aparelho, mas não abre o painel.
"""

from __future__ import annotations

import ipaddress
import json
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
from fastapi import Body, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response

from brain.core.visual_expression import acting_mode, visual_expression

from .cards import LINK_KINDS, ProfileCards
from .devices import COOKIE, DeviceRegistry
from .net import is_loopback
from .speech import ServerSpeech
from .voice import DeviceVoice

STATIC_HOME = Path(__file__).resolve().parents[1] / "web" / "static" / "home"
OPENAI_BASE = "https://api.openai.com/v1"

PUBLIC_EXACT = {"/", "/index.html", "/manifest.webmanifest", "/sw.js", "/ca.crt", "/ca.mobileconfig", "/favicon.ico",
                "/apple-touch-icon.png", "/api/home/hello"}
PUBLIC_PREFIX = ("/static/", "/icons/")
DEVICE_PREFIX = ("/api/events", "/api/home/", "/api/voice/", "/api/talk", "/api/hear", "/api/tts", "/api/vision/")
DEVICE_GET = {"/api/state", "/api/body", "/api/emotion", "/api/selfcode"}
OWNER_HOME = ("/api/home/devices", "/api/home/cards")  # "/api/home/card" (singular, próprio) é de aparelho; "cards" (todos) é do dono
MINT_PATHS = ("/", "/index.html", "/api/home/hello")  # onde um aparelho novo ganha o identificador (o app sempre passa por aqui)


@dataclass
class HomeContext:
    registry: DeviceRegistry | None = None  # None = modo aberto (só o notebook acessa)
    hub: Any = None  # SightHub: quem está na frente de cada aparelho
    cards: Any = None  # ProfileCards: o cartão "me conheça" de cada pessoa
    eyes: Any = None  # EyesHub
    certs: Any = None  # CertBundle
    http_url: str | None = None
    https_url: str | None = None
    lan_urls: list[str] = field(default_factory=list)
    trusted_ips: set[str] = field(default_factory=set)  # IPs do próprio notebook (contam como "local")
    speech: ServerSpeech | None = None
    mdns: str | None = None  # bip.local, se o anúncio funcionou
    talk_timeout_s: float = 150.0
    voice_states: dict = field(default_factory=dict)
    lan_only: bool = True

    @property
    def secure_enabled(self) -> bool:
        return self.https_url is not None


@dataclass
class Who:
    device: Any = None
    local: bool = False
    owner: bool = True  # pode o que só o dono da casa pode (painel, aparelhos)
    secure: bool = False

    @property
    def is_owner(self) -> bool:
        return self.owner

    @property
    def device_id(self) -> str:
        return self.device.id if self.device is not None else "notebook"

    @property
    def name(self) -> str:
        return self.device.label if self.device is not None else "notebook"


def access_level(path: str, method: str) -> str:
    """public | device | owner."""
    if path in PUBLIC_EXACT or path.startswith(PUBLIC_PREFIX):
        return "public"
    if path.startswith("/api/tools/files/"):  # cartões/imagens que o Bip mostra: qualquer aparelho da casa vê
        return "device"
    if path.startswith(OWNER_HOME) or path.startswith("/api/tools"):  # ligar/desligar ferramentas é do dono
        return "owner"
    if path.startswith(DEVICE_PREFIX):
        return "device"
    if method == "GET" and path in DEVICE_GET:
        return "device"
    return "owner"


def is_home_network(host: str | None) -> bool:
    """Endereço da rede de casa (privado, link-local, loopback). 'testclient' é o cliente dos testes."""
    if not host:
        return False
    if host in ("testclient", "localhost"):
        return True
    try:
        a = ipaddress.ip_address(host)
    except ValueError:
        return False
    if getattr(a, "ipv4_mapped", None):
        a = a.ipv4_mapped
    return a.is_private or a.is_loopback or a.is_link_local


def who(request: Request) -> Who:
    w = getattr(request.state, "who", None)
    return w if w is not None else Who(local=True, owner=True)


def install_home(app, agent, sim, bus, ctx: HomeContext | None = None) -> HomeContext:
    ctx = ctx or HomeContext()
    s = agent.s
    if ctx.speech is None:
        ctx.speech = ServerSpeech(s)
    if ctx.cards is None and ctx.registry is not None:
        ctx.cards = ProfileCards(Path(ctx.registry.path).parent / "cartoes.json", agent)
    perception = getattr(sim, "perception", None)
    linker = getattr(sim, "linker", None)
    voice = DeviceVoice(agent, s, perception, hub=ctx.hub, linker=linker, publish=lambda k, d: bus.publish(k, d))
    app.state.home = ctx
    app.state.home_voice = voice
    if getattr(sim, "out", None) is not None:  # a nota da voz de cada fala aparece no terminal, como na voz do simulador
        from rich.markup import escape

        voice.note = lambda text: sim.out.put(("msg", f"[dim]{escape(text)}[/]"))

    def _owner_id() -> int | None:
        try:
            return agent.owner.id
        except Exception:  # noqa: BLE001
            return None

    # ------------------------------------------------------------------ porta de entrada
    @app.middleware("http")
    async def _gate(request: Request, call_next):
        host = request.client.host if request.client else None
        secure = request.url.scheme == "https"
        path = request.url.path
        if ctx.registry is None:  # modo aberto: como sempre foi (painel local)
            request.state.who = Who(local=True, owner=True, secure=secure)
            return await call_next(request)
        local = is_loopback(host) or (host in ctx.trusted_ips)
        if not local and ctx.lan_only and not is_home_network(host):
            msg = f"o {s.robot_name} só atende aparelhos da rede de casa"
            return JSONResponse({"detail": msg}, status_code=403) if path.startswith("/api/") else Response(msg, status_code=403)
        dev, minted = None, None
        if not local:
            if path in MINT_PATHS:
                dev, minted = ctx.registry.ensure(request.cookies.get(COOKIE), user_agent=request.headers.get("user-agent", ""), ip=host or "")
            else:
                dev = ctx.registry.authenticate(request.cookies.get(COOKIE))
            if dev is not None:
                ctx.registry.touch(dev, host or "")
        oid = _owner_id()
        owner = local or ctx.registry.owner_trusted(dev, oid) or bool(ctx.hub is not None and dev is not None and ctx.hub.sees(dev, oid))
        request.state.who = Who(device=dev, local=local, owner=owner, secure=secure)
        level = access_level(path, request.method)
        if level != "public" and not local and dev is None:  # sem identificador (cookie apagado?): o app recarrega e ganha outro
            if path.startswith("/api/"):
                return JSONResponse({"detail": "aparelho sem identificação — recarregue o app", "reload": True}, status_code=401)
            return RedirectResponse("/", status_code=303)
        if level == "owner" and not owner:
            detail = (f"só o {s.owner_name} pode abrir isso — no notebook, ou num aparelho dele em que o {s.robot_name} já o viu pela câmera")
            if path.startswith("/api/"):
                return JSONResponse({"detail": detail}, status_code=403)
            return RedirectResponse("/?so-dono=1", status_code=303)
        response = await call_next(request)
        if minted:
            response.set_cookie(COOKIE, minted, max_age=5 * 365 * 86400, httponly=True, samesite="lax", secure=secure, path="/")
        return response

    # ------------------------------------------------------------------ app (PWA)
    @app.get("/", include_in_schema=False)
    def home_index() -> Response:
        """A casca do app. Cada script e folha de estilo sai com a data do arquivo no endereço (`?v=…`): quem tem uma cópia
        antiga guardada no navegador pega a nova na primeira vez que abrir, sem precisar limpar nada."""
        static_root = STATIC_HOME.parent

        def stamp(m: re.Match) -> str:
            try:
                version = int((static_root / m.group(2)[len("/static/"):]).stat().st_mtime)
            except OSError:
                return m.group(0)
            return f'{m.group(1)}="{m.group(2)}?v={version}"'

        html = re.sub(r'(src|href)="(/static/[^"?]+)"', stamp, (STATIC_HOME / "index.html").read_text(encoding="utf-8"))
        return Response(html, media_type="text/html", headers={"Cache-Control": "no-cache"})

    @app.get("/manifest.webmanifest", include_in_schema=False)
    def manifest() -> Response:
        data = {
            "name": s.robot_name, "short_name": s.robot_name, "description": f"Converse com o {s.robot_name} de qualquer aparelho da casa",
            "start_url": "/", "scope": "/", "display": "standalone", "orientation": "any", "background_color": "#0c0a09",
            "theme_color": "#0c0a09", "lang": "pt-BR",
            "icons": [{"src": "/icons/icon-192.png", "sizes": "192x192", "type": "image/png"},
                      {"src": "/icons/icon-512.png", "sizes": "512x512", "type": "image/png"},
                      {"src": "/icons/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}],
        }
        return Response(json.dumps(data, ensure_ascii=False), media_type="application/manifest+json")

    @app.get("/sw.js", include_in_schema=False)
    def service_worker() -> FileResponse:
        return FileResponse(STATIC_HOME / "sw.js", media_type="text/javascript",
                            headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})

    @app.get("/icons/{name}", include_in_schema=False)
    def icons(name: str) -> FileResponse:
        p = (STATIC_HOME / "icons" / name).resolve()
        if p.parent != (STATIC_HOME / "icons").resolve() or not p.is_file():
            raise HTTPException(404)
        return FileResponse(p, headers={"Cache-Control": "public, max-age=604800"})

    @app.get("/apple-touch-icon.png", include_in_schema=False)
    def apple_icon() -> FileResponse:
        return FileResponse(STATIC_HOME / "icons" / "apple-touch-icon.png")

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> FileResponse:
        return FileResponse(STATIC_HOME / "icons" / "icon-192.png", media_type="image/png")

    @app.get("/ca.crt", include_in_schema=False)
    def ca_crt() -> Response:
        if ctx.certs is None:
            raise HTTPException(404, "HTTPS desligado")
        return Response(Path(ctx.certs.ca_der).read_bytes(), media_type="application/x-x509-ca-cert",
                        headers={"Content-Disposition": f'attachment; filename="{s.robot_name.lower()}-casa.crt"'})

    @app.get("/ca.mobileconfig", include_in_schema=False)
    def ca_profile() -> Response:
        if ctx.certs is None:
            raise HTTPException(404, "HTTPS desligado")
        from .certs import mobileconfig

        return Response(mobileconfig(Path(ctx.certs.ca_der).read_bytes(), robot=s.robot_name), media_type="application/x-apple-aspen-config",
                        headers={"Content-Disposition": f'attachment; filename="{s.robot_name.lower()}-casa.mobileconfig"'})

    # ------------------------------------------------------------------ quem é este aparelho
    def _person(e) -> dict | None:
        return {"id": e.id, "name": e.name} if e is not None else None

    def _hello(request: Request) -> dict:
        w = who(request)
        dev = w.device
        sight = ctx.hub.view(dev) if (ctx.hub is not None and dev is not None) else None
        if dev is not None:
            person = sight["speaker"] if sight else _person(agent.store.get_entity(dev.owner_id) if dev.owner_id else None)
        else:
            with agent.lock:
                person = None if agent.speaker_is_unknown else _person(agent.speaker)
        rt_ok = bool(s.openai_api_key)
        return {
            "robot": s.robot_name, "owner": s.owner_name, "local": w.local, "secure": w.secure, "owner_access": w.owner,
            "home": ctx.registry is not None,
            "device": dev.public() if dev is not None else {"id": "notebook", "label": "este notebook", "kind": "mac", "kind_label": "notebook",
                                                             "prefs": {}, "owner": None},
            "person": person, "sight": sight,
            "camera": "aparelho" if (dev is not None and ctx.hub is not None) else "notebook",
            "recognizes": bool(ctx.hub is not None and ctx.hub.recognizes),
            "urls": {"http": ctx.http_url, "https": ctx.https_url, "lan": ctx.lan_urls, "mdns": ctx.mdns},
            "https_enabled": ctx.secure_enabled, "cert": {"fingerprint": getattr(ctx.certs, "fingerprint", None)} if ctx.certs else None,
            "voice": {"realtime": rt_ok, "model": s.realtime_model if rt_ok else None, "voice": agent.profile.voice,
                      "stt": bool(ctx.speech and ctx.speech.stt_available), "tts": bool(ctx.speech and ctx.speech.tts_available)},
            "visual_mode": acting_mode(agent.profile),
            "eyes": ctx.eyes.to_dict() if ctx.eyes is not None else None,
        }

    @app.get("/api/home/hello")
    def hello(request: Request) -> dict:
        return _hello(request)

    @app.post("/api/home/see")
    async def see(request: Request, ident: int = Query(1), olhos: int = Query(0)) -> dict:
        """Um quadro da câmera do aparelho: quem está na frente dele (e, com olhos=1, também os olhos do robô)."""
        from .eyes import decode_jpeg

        w = who(request)
        data = await request.body()
        try:
            frame = decode_jpeg(data, 960 if olhos else 640)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(400, str(exc)) from exc
        if olhos and ctx.eyes is not None:
            ctx.eyes.push(frame, device_id=w.device_id, device_name=w.name)
        if ctx.hub is None or w.device is None:
            return {"camera": True, "sees": None, "speaker": None, "eyes": bool(olhos and ctx.eyes is not None)}
        import anyio

        out = await anyio.to_thread.run_sync(lambda: ctx.hub.see(w.device, frame, ident=bool(ident)))
        out["eyes"] = bool(olhos and ctx.eyes is not None)
        return out

    @app.delete("/api/home/see")
    def see_stop(request: Request) -> dict:
        w = who(request)
        if ctx.hub is not None and w.device is not None:
            ctx.hub.stop_camera(w.device)
        if ctx.eyes is not None:
            ctx.eyes.stop_remote(w.device_id)
        return {"ok": True}

    @app.put("/api/home/me")
    def update_me(request: Request, body: dict = Body(...)) -> dict:
        w = who(request)
        if w.device is not None and ctx.registry is not None:
            fields: dict = {}
            if "name" in body:
                fields["name"] = str(body["name"] or "")
            if isinstance(body.get("prefs"), dict):
                fields["prefs"] = body["prefs"]
            ctx.registry.update(w.device.id, **fields)
        return _hello(request)

    # ---- cartão "me conheça" (cada pessoa controla o próprio)
    def _me(request: Request):
        """A pessoa que está usando este aparelho agora — só ela edita o próprio cartão (consentimento)."""
        w = who(request)
        if w.device is not None and ctx.hub is not None:
            ent = ctx.hub.who(w.device).entity
            if ent is not None:
                return ent
            if w.device.owner_id:
                return agent.store.get_entity(w.device.owner_id)
            return None
        return agent.owner if w.local else None  # notebook: o dono

    @app.get("/api/home/card")
    def card_get(request: Request) -> dict:
        if ctx.cards is None:
            raise HTTPException(409, "sem cartões neste modo")
        ent = _me(request)
        if ent is None:
            return {"known": False, "card": None}
        return {"known": True, "card": ctx.cards.public(ent.id, ent.name), "link_kinds": sorted(LINK_KINDS)}

    @app.put("/api/home/card")
    def card_set(request: Request, body: dict = Body(...)) -> dict:
        if ctx.cards is None:
            raise HTTPException(409, "sem cartões neste modo")
        ent = _me(request)
        if ent is None:
            raise HTTPException(409, "o Bip ainda não sabe quem é você neste aparelho — se apresente primeiro")
        card = ctx.cards.set_card(ent, bio=body.get("bio"), links=body.get("links"))
        bus.publish("home", {"kind": "cartao", "entity_id": ent.id})
        return {"known": True, "card": card}

    @app.post("/api/home/card/learn")
    async def card_learn(request: Request) -> dict:
        if ctx.cards is None:
            raise HTTPException(409, "sem cartões neste modo")
        ent = _me(request)
        if ent is None:
            raise HTTPException(409, "o Bip ainda não sabe quem é você neste aparelho")
        from brain.tools import web as webmod

        def read(url: str) -> dict | None:
            r = webmod.fetch(url, s=s, timeout=8.0, max_bytes=800_000)
            if r.status_code >= 400 or "html" not in r.headers.get("content-type", ""):
                return None
            return webmod.readable(r.text, url)

        import anyio

        out = await anyio.to_thread.run_sync(ctx.cards.learn, ent, read)
        bus.publish("home", {"kind": "cartao", "entity_id": ent.id})
        return {"known": True, **out}

    @app.delete("/api/home/card")
    def card_forget(request: Request) -> dict:
        if ctx.cards is None:
            raise HTTPException(409, "sem cartões neste modo")
        ent = _me(request)
        if ent is not None:
            ctx.cards.forget(ent.id)
        return {"ok": True}

    @app.get("/api/home/cards")
    def cards_all(request: Request) -> dict:
        return {"cards": ctx.cards.all() if ctx.cards is not None else []}

    # ---- aparelhos (dono): o que o Bip descobriu, com correção
    def _people() -> list[dict]:
        with agent.lock:
            ents = [e for e in agent.store.list_entities() if not e.placeholder]
            out = [{"id": e.id, "name": e.name, "relation": e.relation, "is_owner": e.is_owner} for e in ents]
        out.sort(key=lambda p: (not p["is_owner"], p["name"].lower()))
        return out

    def _open_url(request: Request) -> str:
        return ctx.https_url or ctx.http_url or str(request.base_url).rstrip("/")

    @app.get("/api/home/devices")
    def devices(request: Request) -> dict:
        items = []
        if ctx.registry is not None:
            for d in ctx.registry.list():
                item = d.public()
                if ctx.hub is not None:
                    v = ctx.hub.view(d)
                    item["now"] = {"camera": v["camera"], "sees": v["sees"]}
                items.append(item)
        url = _open_url(request)
        return {"devices": items, "people": _people(), "open_url": url, "qr": qr_svg(url)}

    @app.put("/api/home/devices/{did}")
    def device_update(did: str, body: dict = Body(...)) -> dict:
        if ctx.registry is None:
            raise HTTPException(409, "sem aparelhos neste modo")
        dev = ctx.registry.get(did)
        if dev is None:
            raise HTTPException(404, "aparelho não encontrado")
        if "name" in body:
            ctx.registry.update(did, name=str(body.get("name") or ""))
        if "owner_id" in body:
            pid = body.get("owner_id")
            ent = agent.store.get_entity(int(pid)) if pid not in (None, "", 0) else None
            if pid not in (None, "", 0) and ent is None:
                raise HTTPException(404, "pessoa não encontrada")
            ctx.registry.set_owner(did, ent.id if ent else None, ent.name if ent else None, how="dono definiu",
                                   gender=getattr(ent, "gender", None))
        dev = ctx.registry.get(did)
        bus.publish("home", {"kind": "dono", "device": dev.public()})
        return dev.public()

    @app.delete("/api/home/devices/{did}")
    def device_forget(did: str) -> dict:
        if ctx.registry is None or not ctx.registry.forget(did):
            raise HTTPException(404, "aparelho não encontrado")
        bus.publish("home", {"kind": "esquecido", "id": did})
        return {"ok": True}

    @app.get("/api/home/qr")
    def qr(data: str = Query(..., max_length=500)) -> Response:
        svg = qr_svg(data)
        if not svg:
            raise HTTPException(501, "gerador de QR indisponível (pip install segno)")
        return Response(svg, media_type="image/svg+xml")

    @app.get("/api/home/history")
    def history(request: Request, limit: int = Query(30, le=100)) -> dict:
        """A conversa da casa — para quem o Bip sabe quem é (visitas desconhecidas não leem a conversa da família)."""
        w = who(request)
        if not w.local and ctx.hub is not None and w.device is not None:
            sp = ctx.hub.who(w.device)
            if sp.entity is None:
                return {"items": [], "hidden": True}
        with agent.lock:
            eps = agent.store.recent_episodes(agent.session_id, limit)
            names = {e.id: e.name for e in agent.store.list_entities()}
        items = [{"role": e.role, "text": e.text, "ts": e.ts.isoformat() if hasattr(e.ts, "isoformat") else str(e.ts),
                  "speaker": names.get(getattr(e, "speaker_id", None))} for e in eps if e.role in ("user", "robot")]
        return {"items": items}

    def _busy() -> int:
        from .doing import busy

        return busy(agent)

    @app.get("/api/home/now")
    def now(request: Request) -> dict:
        """O que o app mostra no topo: quem o Bip vê (notebook), como ele está, e quem está na frente deste aparelho."""
        w = who(request)
        with agent.lock:
            presence = [{"id": p.entity.id if p.entity else None, "label": p.label, "name": p.entity.name if p.entity else None,
                         "via": p.via} for p in agent.presence]
            mood = agent.emotion.mood.to_dict()
            scene = agent.scene.to_dict() if getattr(agent, "scene", None) else None
        face = getattr(sim, "state", None)
        body = getattr(agent, "body", None)
        return {"presence": presence, "mood": mood, "scene": scene, "emotion": getattr(face, "emotion", "neutro") if face else "neutro",
                "expression": getattr(face, "expression", "neutro") if face else "neutro",
                "mode": getattr(face, "mode", "idle") if face else "idle", "eyes": ctx.eyes.to_dict() if ctx.eyes is not None else None,
                "body": body.telemetry() if body is not None else None, "busy": _busy(),
                "sight": ctx.hub.view(w.device) if (ctx.hub is not None and w.device is not None) else None}

    # ------------------------------------------------------------------ o que o Bip está fazendo (menu rápido da tela principal)
    def _sees_detail(w: Who) -> bool:
        """Este aparelho pode ver os nomes das tarefas (o que as pessoas pediram)? O notebook, o dono e quem o Bip reconheceu."""
        if w.local or w.owner or ctx.hub is None or w.device is None:
            return True
        return ctx.hub.who(w.device).entity is not None

    @app.get("/api/home/doing")
    def doing(request: Request) -> dict:
        """A fila do cérebro, as atividades, as vigias, os lembretes e quem usa o modelo — em palavras, para o app."""
        from .doing import snapshot

        w = who(request)
        return {**snapshot(agent, detail=_sees_detail(w), owner=w.owner), "owner": w.owner}

    @app.post("/api/home/doing/stop")
    def doing_stop(request: Request, body: dict = Body(...)) -> dict:
        from .doing import stop

        w = who(request)
        ok, text = stop(agent, str(body.get("ref") or ""), detail=_sees_detail(w), owner=w.owner)
        if not ok:
            raise HTTPException(409, text)
        bus.publish("home", {"kind": "fazendo"})
        return {"ok": True, "text": text}

    # ------------------------------------------------------------------ voz (Realtime pelo navegador)
    @app.post("/api/voice/session")
    async def voice_session(request: Request) -> dict:
        if not s.openai_api_key:
            raise HTTPException(503, "sem OPENAI_API_KEY no notebook: use a voz local")
        w = who(request)
        import anyio

        session = await anyio.to_thread.run_sync(voice.session, w.device)
        payload = {"expires_after": {"anchor": "created_at", "seconds": 600}, "session": session}
        base = (s.cloud_base_url or OPENAI_BASE).rstrip("/")
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                r = await client.post(f"{base}/realtime/client_secrets", json=payload,
                                      headers={"Authorization": f"Bearer {s.openai_api_key}", "Content-Type": "application/json"})
        except httpx.HTTPError as exc:
            raise HTTPException(502, f"não consegui falar com a OpenAI: {exc}") from exc
        if r.status_code >= 400:
            raise HTTPException(502, f"a OpenAI recusou a sessão ({r.status_code}): {r.text[:300]}")
        data = r.json()
        bus.publish("home", {"kind": "voz", "device": w.name, "state": "conectou"})
        return {"client_secret": data.get("value"), "expires_at": data.get("expires_at"), "model": s.realtime_model,
                "voice": session["audio"]["output"]["voice"], "calls_url": f"{base}/realtime/calls",
                "governed": voice.governed, "gate_budget_ms": int(s.voice_gate_budget_s * 1000)}

    @app.post("/api/voice/event")
    def voice_event(request: Request, body: dict = Body(...)) -> dict:
        w = who(request)
        role, text = body.get("role"), str(body.get("text", ""))
        if role == "user":
            out = voice.user_text(text, w.device, spoken=bool(body.get("spoken")), turn=None if body.get("turn") is None else str(body.get("turn")))
            if voice.governed:  # a cada fala: o resumo do cérebro para ESTA resposta (memórias relevantes, regras, correção)
                out["instructions"] = voice.instructions(w.device, brief_for=text)
            elif out.get("refresh"):
                out["instructions"] = voice.instructions(w.device)
            return out
        if role == "robot":
            out = voice.robot_text(text, w.device, interrupted=bool(body.get("interrupted")))
            out["expression"] = visual_expression(out.get("emotion", "neutro"), agent.profile)
            return out
        raise HTTPException(400, "role deve ser user ou robot")

    @app.post("/api/voice/audio")
    async def voice_audio(request: Request, turn: str | None = Query(None, max_length=40)) -> dict:
        """O áudio de uma fala da voz natural. O WebRTC leva a voz direto à OpenAI; esta cópia (WAV, alguns segundos) é o que
        deixa o notebook conferir de quem é a voz antes de a transcrição chegar. Não é guardada."""
        data = await request.body()
        if not data or len(data) > 8_000_000:
            raise HTTPException(400, "áudio vazio ou grande demais")
        w = who(request)
        try:
            audio = ctx.speech.decode(data)
        except (ValueError, EOFError) as exc:
            raise HTTPException(400, f"áudio inválido: {exc}") from exc
        import anyio

        def run() -> dict:
            match = voice.heard(audio, 16000, w.device, turn=turn)
            with agent.lock:
                changed = voice.speaker_changed(w.device)
                unknown = agent.speaker_is_unknown
                name = None if unknown else agent.speaker.name
            out = {"voice": match.to_dict() if match is not None else None, "speaker": name, "unknown": unknown}
            if match is not None and changed:  # outra pessoa (ou ninguém conhecido): a sessão fica sabendo antes de responder
                out["instructions"] = voice.instructions(w.device)
            return out

        return await anyio.to_thread.run_sync(run)

    @app.post("/api/voice/tool")
    def voice_tool(request: Request, body: dict = Body(...)) -> dict:
        w = who(request)
        args = body.get("arguments") or {}
        if isinstance(args, str):
            try:
                args = json.loads(args or "{}")
            except json.JSONDecodeError:
                args = {}
        try:
            return voice.tool(str(body.get("name", "")), args, w.device)
        except Exception as exc:  # noqa: BLE001 - a conversa segue: o modelo de voz recebe o erro como resultado
            return {"result": f"erro na ferramenta: {exc}", "refresh": False}

    @app.post("/api/voice/state")
    def voice_state(request: Request, body: dict = Body(...)) -> dict:
        """O aparelho conta o que o Bip está fazendo nele (ouvindo/pensando/falando): o corpo acompanha e os outros veem."""
        w = who(request)
        mode = str(body.get("mode", "idle"))
        if mode not in ("idle", "listening", "thinking", "speaking"):
            raise HTTPException(400, "modo inválido")
        measured = body.get("level") is not None
        level = max(0.0, min(1.0, float(body.get("level", 0.6) or 0.6)))
        ctx.voice_states[w.device_id] = (mode, time.time())
        if sim is not None and hasattr(sim, "note_remote_voice"):  # o laço do simulador leva o modo ao corpo e ao rosto
            sim.note_remote_voice(w.device_id, mode=mode)
        b = getattr(agent, "body", None)
        if b is not None:
            try:
                b.talk(mode == "speaking", level, measured=measured)
            except Exception:  # noqa: BLE001
                pass
        bus.publish("voice_state", {"device": w.name, "device_id": w.device_id, "mode": mode}, keep=False)
        return {"ok": True}

    @app.post("/api/voice/level")
    def voice_level(request: Request, body: dict = Body(...)) -> dict:
        """Volume da voz do Bip tocando no aparelho (~10×/s enquanto ele fala): a boca do rosto de verdade acompanha."""
        w = who(request)
        try:
            level = max(0.0, min(1.0, float(body.get("level", 0.0) or 0.0)))
        except (TypeError, ValueError):
            raise HTTPException(400, "level deve ser um número") from None
        ctx.voice_states[w.device_id] = ("speaking", time.time())
        if sim is not None and hasattr(sim, "note_remote_voice"):
            sim.note_remote_voice(w.device_id, level=level)
        return {"ok": True}

    # ------------------------------------------------------------------ texto e voz local
    @app.post("/api/talk")
    def talk(request: Request, body: dict = Body(...)) -> dict:
        w = who(request)
        text = str(body.get("text", "")).strip()[:2000]
        if not text:
            raise HTTPException(400, "texto vazio")
        dev = w.device
        t0 = time.time()
        if sim is not None and hasattr(sim, "_respond") and getattr(sim, "running", False):
            # mesma fila do simulador: corpo, rosto e painel acompanham; quem fala e a câmera são os do aparelho
            task = sim._respond(text, source="aparelho" if dev is not None else "texto", prepare=lambda: voice.speaker_for(dev),  # noqa: SLF001
                                linker=voice._linker(dev), perception=voice._perception(dev), meta={"device_id": w.device_id})  # noqa: SLF001
            if not task.done_event.wait(ctx.talk_timeout_s):
                raise HTTPException(504, "o cérebro demorou demais — tente de novo")
            reply = task.result
        else:
            lk = voice._linker(dev)  # noqa: SLF001
            with agent.lock:
                voice.speaker_for(dev)
                if lk is not None and lk.handle_text(text) is not None:
                    voice.speaker_for(dev)
            reply = agent.respond(text, source="aparelho" if dev is not None else "texto")
            b = getattr(agent, "body", None)
            if b is not None and reply is not None:
                try:
                    b.perform(reply.text, reply.expression, directions=reply.gestures, reactions=reply.felt)
                except Exception:  # noqa: BLE001
                    pass
            bus.publish("reply", {"user": text, "speaker": reply.speaker or agent.speaker.name, "text": reply.text, "emotion": reply.emotion,
                                  "expression": reply.expression, "route": reply.route, "latency_s": round(reply.latency_s, 2), "gestures": list(reply.gestures),
                                  "device_id": w.device_id})
        if reply is None:
            raise HTTPException(500, "sem resposta (a tarefa foi cancelada)")
        return {"text": reply.text, "emotion": reply.emotion, "expression": reply.expression, "route": reply.route, "gestures": list(reply.gestures),
                "latency_s": round(time.time() - t0, 2), "speaker": reply.speaker, "model": reply.model,
                "tts": bool(ctx.speech and ctx.speech.tts_available)}

    @app.post("/api/hear")
    async def hear(request: Request) -> dict:
        data = await request.body()
        if not data or len(data) > 8_000_000:
            raise HTTPException(400, "áudio vazio ou grande demais")
        if ctx.speech is None or not ctx.speech.stt_available:
            raise HTTPException(503, "transcrição local indisponível no notebook (instale faster-whisper)")
        w = who(request)
        import anyio

        try:
            audio = ctx.speech.decode(data)
        except (ValueError, EOFError) as exc:
            raise HTTPException(400, f"áudio inválido: {exc}") from exc

        def run() -> tuple[str, Any]:
            match = voice.heard(audio, 16000, w.device)  # quem fala, pela voz: no aparelho e no próprio notebook
            return ctx.speech.transcribe(audio), match

        text, match = await anyio.to_thread.run_sync(run)
        return {"text": text, "voice": match.to_dict() if match is not None and hasattr(match, "to_dict") else None}

    @app.get("/api/tts")
    def tts(text: str = Query(..., max_length=1200)) -> Response:
        if ctx.speech is None or not ctx.speech.tts_available:
            raise HTTPException(503, "voz local indisponível no notebook")
        wav = ctx.speech.tts_wav(text, voice=agent.profile.local_voice, rate=agent.profile.local_rate)
        if not wav:
            raise HTTPException(503, "não consegui sintetizar a fala")
        return Response(wav, media_type="audio/wav", headers={"Cache-Control": "private, max-age=3600"})

    # ------------------------------------------------------------------ olhos emprestados (compatibilidade)
    @app.post("/api/vision/frame")
    async def vision_frame(request: Request) -> dict:
        if ctx.eyes is None:
            raise HTTPException(409, "este Bip não aceita câmera de aparelho (rode pelo modo casa)")
        w = who(request)
        data = await request.body()
        try:
            wdt, hgt = ctx.eyes.push_jpeg(data, device_id=w.device_id, device_name=w.name)
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"ok": True, "size": [wdt, hgt], "source": ctx.eyes.source}

    @app.delete("/api/vision/frame")
    def vision_stop(request: Request) -> dict:
        if ctx.eyes is not None:
            ctx.eyes.stop_remote(who(request).device_id)
        return {"ok": True, "source": ctx.eyes.source if ctx.eyes is not None else None}

    # vigia: aparelho que sumiu falando não deixa o corpo "falando" para sempre; grava o que ficou pendente
    import weakref

    alive = weakref.ref(app)  # sem o app (um teste que acabou), a vigia sai em vez de ficar para sempre

    def _watch() -> None:
        while alive() is not None:
            time.sleep(3.0)
            stale = [k for k, (m, ts) in list(ctx.voice_states.items()) if m != "idle" and time.time() - ts > 15]
            for k in stale:
                ctx.voice_states[k] = ("idle", time.time())
                b = getattr(agent, "body", None)
                if b is not None and not any(m == "speaking" for m, _ in ctx.voice_states.values()):
                    try:
                        b.talk(False, 0.0)
                    except Exception:  # noqa: BLE001
                        pass
            if ctx.registry is not None:
                try:
                    ctx.registry.flush()
                except OSError:
                    pass

    threading.Thread(target=_watch, name="voz-aparelhos", daemon=True).start()
    return ctx


def qr_svg(data: str) -> str | None:
    try:
        import segno
    except ImportError:
        return None
    import io

    buf = io.BytesIO()
    segno.make(data, error="m").save(buf, kind="svg", scale=6, border=2, dark="#1a1405", light="#fff8e6", xmldecl=False, svgns=True)
    return buf.getvalue().decode("utf-8")
