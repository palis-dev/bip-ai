"""API + SPA do painel. `create_app(agent, sim=None, bus=None)` monta a aplicação FastAPI.

Todas as rotas que tocam no agente entram pelo `agent.lock` (o simulador e a voz usam o mesmo cadeado),
então o painel pode editar a memória enquanto o robô conversa.

    robo-painel            # painel sozinho (sem câmera/voz), modelos reais
    robo-painel --fake     # sem Ollama
"""

from __future__ import annotations

import argparse
import asyncio
import json
import threading
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from brain.config import Settings, load_settings
from brain.core.agent import Agent, build_agent
from brain.body import GESTURES
from brain.body import Body as RobotBody
from brain.body import make as body_make
from brain.body.poses import EMOTION_POSES
from brain.memory.models import Document, Entity, Fact, Relation
from brain.parental.models import AREAS, RULE_KINDS, SEVERITIES
from brain.profile import Profile, profile_options

from .edit_agent import EDIT_TOOLS, Focus, edit_instructions, run_edit_tool, run_text_turn, update_fact, update_story
from .events import EventBus

STATIC = Path(__file__).parent / "static"
OPENAI_BASE = "https://api.openai.com/v1"


# ----------------------------------------------------------------------------- serialização
def _dt(d: datetime | None) -> str | None:
    return d.isoformat() if d else None



def _evolution_summary(agent) -> dict:
    """Resumo da auto-evolução para o estado geral (chips do topo e card do início)."""
    ev = getattr(agent, "evolver", None)
    if ev is None:
        return {"enabled": False}
    try:
        goals = ev.goals()
        env = agent.environment.snapshot()
        return {"enabled": agent.s.evolution_enabled, "running": ev.running, "cycles": ev.model.cycles, "pending": len(ev.changes(20, status="pendente")),
                "principles": len(ev.model.principles), "rules": len(ev.model.rules), "goals": {k: v["score"] for k, v in goals.items()},
                "environment": env.describe(), "env_tags": env.tags(), "last_cycle_ts": ev.model.last_cycle_ts,
                "last_summary": ev.last_report.summary() if ev.last_report else None}
    except Exception:  # noqa: BLE001
        return {"enabled": agent.s.evolution_enabled}

def _boot_id(agent) -> str:
    sc = getattr(agent, "selfcode", None)
    if sc is not None:
        return sc.boot_id
    from brain.selfcode.service import BOOT_ID

    return BOOT_ID


def _selfcode_brief(agent) -> dict | None:
    sc = getattr(agent, "selfcode", None)
    if sc is None:
        return None
    try:
        props = sc.store.list_proposals(30)
    except Exception:  # noqa: BLE001
        props = []
    return {"available": bool(sc.model.available), "model": sc.model.name, "restart_pending": sc.restart_pending, "current": sc.current(),
            "boot": sc.boot, "review": sum(1 for p in props if p["status"] in ("pronta", "com_falhas", "bloqueada"))}


def entity_json(agent: Agent, e: Entity, *, counts: bool = True) -> dict:
    store = agent.store
    out: dict[str, Any] = {
        "id": e.id, "name": e.name, "label": e.label, "relation": e.relation, "aliases": e.aliases, "gender": e.gender, "type": e.type,
        "attributes": e.attributes, "is_owner": e.is_owner, "placeholder": e.placeholder, "notes": e.notes, "created_at": _dt(e.created_at),
        "is_child": agent.parental.is_child(e),
    }
    if counts and e.id is not None:
        out["facts"] = store.count_facts_for(e.id)
        out["stories"] = len(store.list_documents(entity_id=e.id, kind="historia", limit=50))
        out["faces"] = store.count_faces(e.id)
        out["voices"] = store.count_voices(e.id)
        owner = agent.owner
        out["label_for_owner"] = agent.kb.label_for(owner, e) if not e.is_owner else "dono"
    return out


def fact_json(agent: Agent, f: Fact, entities: dict[int, Entity], score: float | None = None, components: dict | None = None) -> dict:
    ent = entities.get(f.entity_id) if f.entity_id else None
    return {
        "id": f.id, "text": f.text, "layer": f.layer, "kind": f.kind, "importance": f.importance, "confidence": round(f.confidence, 2),
        "sensitivity": f.sensitivity, "status": f.status, "predicate": f.predicate, "value": f.value,
        "entity": {"id": ent.id, "name": ent.name, "label": ent.label} if ent else None,
        "mentions": [{"id": m, "name": entities[m].name} for m in f.mentions if m in entities],
        "created_at": _dt(f.created_at), "updated_at": _dt(f.updated_at), "access_count": f.access_count,
        "score": score, "components": components or {},
    }


def document_json(d: Document, entities: dict[int, Entity], score: float | None = None) -> dict:
    return {
        "id": d.id, "kind": d.kind, "title": d.title, "text": d.text, "when": d.when, "importance": d.importance, "status": d.status,
        "entities": [{"id": i, "name": entities[i].name} for i in d.entity_ids if i in entities],
        "created_at": _dt(d.created_at), "updated_at": _dt(d.updated_at), "score": score,
    }


def relation_json(agent: Agent, r: Relation, entities: dict[int, Entity]) -> dict:
    a, b = entities.get(r.src_id), entities.get(r.dst_id)
    label = agent.kb.kin.label(r.dst_id, r.src_id) if a and b else None  # como b chama a ("mãe", "noivo"…)
    return {"id": r.id, "type": r.type, "label": r.label, "attributes": r.attributes, "confidence": r.confidence,
            "src": {"id": r.src_id, "name": a.name if a else "?"}, "dst": {"id": r.dst_id, "name": b.name if b else "?"},
            "how": label or r.label or r.type}


# ----------------------------------------------------------------------------- app
class FreshStatic(StaticFiles):
    """Os arquivos do app e do painel, sempre revalidados (`Cache-Control: no-cache` → o navegador pergunta e leva um 304).

    Sem regra de cache o navegador decide sozinho por quanto tempo guarda um arquivo — 10% da idade dele: um `app.js` de uma
    semana ficava 19 horas valendo, e uma mudança no Bip (aplicada, reiniciado) não chegava à tela de quem já tinha aberto o app."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


def create_app(agent: Agent, sim: Any | None = None, bus: EventBus | None = None, home: Any | None = None, boards: Any | None = None) -> FastAPI:
    """`/` é o app do Bip (qualquer aparelho); `/painel` é o painel completo do dono. `home` (HomeContext) liga o modo casa:
    aparelhos pareados pela rede, HTTPS, câmera emprestada (ver `brain/home`). `boards` (BoardManager): o gerente das placas;
    sem ele, as rotas usam o `sim.boards` do momento do pedido."""
    from brain.boards.api import boards_summary, install_boards
    from brain.home.api import install_home

    app = FastAPI(title="robo painel", version="1.0", docs_url="/api/docs", redoc_url=None)
    bus = bus or EventBus()
    app.state.agent, app.state.sim, app.state.bus = agent, sim, bus
    s: Settings = agent.s
    install_home(app, agent, sim, bus, home)
    from brain.web import panel_tools

    panel_tools.register(app, bus)
    # placas (ESP e sensores): o gerente é buscado a cada pedido — no robo-sim o painel sobe antes dos links
    get_boards = (lambda: boards) if boards is not None else (lambda: getattr(sim, "boards", None))
    if boards is not None:  # gerente passado direto (sem o simulador para ligar): os avisos dele saem neste barramento
        boards.publish = bus.publish
    install_boards(app, bus, get_boards)
    # câmeras da casa: o cadastro é o da ferramenta `camera` (agent.tools.cameras), buscado a cada pedido
    from brain.home.ipcam_api import cameras_summary, install_cameras

    get_cameras = lambda: getattr(getattr(agent, "tools", None), "cameras", None)  # noqa: E731
    install_cameras(app, get_cameras)
    # malha LoRa: a ponte mora no simulador (sim.mesh), buscada a cada pedido — a placa pode ligar depois do painel
    from brain.mesh.api import install_mesh, mesh_summary

    get_mesh = lambda: getattr(sim, "mesh", None)  # noqa: E731
    install_mesh(app, get_mesh)
    # Casa 3D: a planta da casa a partir de um vídeo (brain/map3d); o serviço é o da ferramenta `mapa_casa` (agent.tools.maps)
    from brain.map3d.api import install_map3d, maps_summary

    get_maps = lambda: getattr(getattr(agent, "tools", None), "maps", None)  # noqa: E731
    if get_maps() is not None:
        get_maps().publish = bus.publish
    install_map3d(app, get_maps)

    if not any(cb.__name__ == "_affect_to_bus" for cb in agent.affect.listeners):
        def _affect_to_bus(state) -> None:
            bus.publish("affect", {"state": state.to_dict(), "description": agent.affect.describe(state, agent.speaker.name, agent.speaker.gender),
                                   "guidance": agent.affect.guidance(state)})

        agent.affect.listeners.append(_affect_to_bus)

    def _profile_to_bus(old: Profile, new: Profile) -> None:
        bus.publish("profile", new.to_dict())

    agent.on_profile_change.append(_profile_to_bus)

    # ferramentas (internet, casa, desenhar, caderno): usos, permissões, cartões e avisos → painel e app
    if getattr(agent, "tools", None) is not None:
        agent.tools.publish = bus.publish

    # ciclos da auto-evolução (thread própria) → painel ao vivo
    def _evolution_to_bus(rep) -> None:
        bus.publish("evolution", {"kind": "ciclo", "summary": rep.summary(), "applied": [c.get("label") or c["key"] for c in rep.applied],
                                  "pending": len(rep.pending), "reverted": [c.get("label") or c["key"] for c in rep.reverted]})

    if not any(getattr(cb, "__name__", "") == "_evolution_to_bus" for cb in agent.evolver.on_cycle):
        agent.evolver.on_cycle.append(_evolution_to_bus)

    # pipeline de código (thread própria) → painel ao vivo
    sc = getattr(agent, "selfcode", None)
    # uma imagem de câmera saiu do notebook (só acontece com a chave do dono): o painel fica sabendo na hora
    agent.models.on_image_out = lambda entry: bus.publish("modelos", {"kind": "imagem_saiu", **entry})

    if sc is not None and not any(getattr(cb, "__name__", "") == "_selfcode_to_bus" for cb in sc.listeners):
        def _selfcode_to_bus(ev: dict) -> None:
            bus.publish("selfcode", ev, keep=ev.get("kind") != "stage")

        sc.listeners.append(_selfcode_to_bus)

    # corpo: com simulador, ele já tem o Body (e publica no barramento); sozinho, o painel cria o emulador e o anima
    if getattr(agent, "body", None) is None and s.body_enabled:
        agent.body = RobotBody()
        agent.body.on_command.append(lambda e: bus.publish("body", {"kind": "cmd", "line": e["line"], "ts": e["ts"]}))
        agent.body.on_telemetry.append(lambda t: bus.publish("body", {"kind": "pose", **t}, keep=False))
        if sim is None:
            import weakref

            alive = weakref.ref(app)  # sem o app (um teste que acabou), o laço sai em vez de ficar para sempre

            def _tick_body() -> None:
                while alive() is not None:
                    try:
                        agent.body.tick()
                    except Exception:  # noqa: BLE001
                        pass
                    time.sleep(1 / 30)

            threading.Thread(target=_tick_body, name="corpo-painel", daemon=True).start()

    def entities_map() -> dict[int, Entity]:
        return {e.id: e for e in agent.store.list_entities() if e.id is not None}

    # ------------------------------------------------------------- páginas
    @app.get("/painel", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

    # -------------------------------------------------------------- estado
    @app.get("/api/state")
    def state() -> dict:
        boards_now = boards_summary(get_boards)  # fora do cadeado do agente (lista a USB)
        with agent.lock:
            st = agent.affect.state(speaker=agent.speaker.name)
            face = getattr(sim, "state", None)
            rt = getattr(sim, "realtime", None)
            return {
                "robot": s.robot_name, "owner": s.owner_name, "session": agent.session_id, "now": time.time(),
                "mode": getattr(face, "mode", "idle") if face else "idle", "emotion": getattr(face, "emotion", "neutro") if face else "neutro",
                "subtitle": getattr(face, "subtitle", "") if face else "", "caption": getattr(face, "caption", "") if face else "",
                "presence": [{"id": p.entity.id if p.entity else None, "label": p.label, "since": p.since.isoformat()} for p in agent.presence],
                "speaker": {**agent.speaker_info, "is_child": agent.parental.is_child(agent.speaker)},
                "voice_id": {"enabled": agent.voiceid is not None, "engine": agent.voiceid.engine.name if agent.voiceid is not None else None,
                             "threshold": agent.voiceid.threshold if agent.voiceid is not None else None, "samples": agent.store.count_voices(),
                             "last": agent.voiceid.last.to_dict() if agent.voiceid is not None and agent.voiceid.last else None},
                "voice": {"mode": "realtime" if rt is not None else ("local" if getattr(sim, "recorder", None) else "texto"),
                          "connected": bool(getattr(rt, "connected", False)), "ptt": s.ptt, "model": s.realtime_model,
                          "health": ({"reconnects": rt.stats.reconnects, "stalls": rt.stats.stalls, "timeouts": rt.stats.timeouts,
                                      "slow_jobs": rt.stats.slow_jobs, "last_error": (rt.stats.errors[-1] if rt.stats.errors else None)}
                                     if rt is not None else None)},
                "cloud": {"available": agent.cloud_available, "model": s.cloud_model, "allowed": agent.profile.allows_cloud},
                "remote": agent.remote.status() if agent.remote is not None else None,
                "boards": boards_now,
                "cameras": cameras_summary(get_cameras),
                "mesh": mesh_summary(get_mesh),
                "models": agent.models.brief(),  # roteador de modelos: chamadas, subidas e imagens que saíram (contadores em memória)
                "casa3d": maps_summary(get_maps),
                "local_model": s.local_model, "embed_model": s.embed_model, "router": "modelo" if agent.router.loaded else "heurística",
                "counts": {"facts": agent.store.count_facts(), "documents": agent.store.count_documents(),
                           "people": len([e for e in agent.store.list_entities() if not e.placeholder]), "episodes": agent.store.count_episodes(),
                           "faces": agent.store.count_faces(), "voices": agent.store.count_voices(), "children": len(agent.parental.children())},
                "profile": agent.profile.to_dict(), "profile_summary": agent.profile.summary(),
                "affect": st.to_dict(), "affect_description": agent.affect.describe(st, agent.speaker.name, agent.speaker.gender),
                "mood": agent.emotion.mood.to_dict(),
                "feeling_with_speaker": ("; ".join(agent.emotion.describe(agent.emotion.relationship(agent.speaker), agent.speaker.name)) or "tranquilo")
                if not agent.speaker_is_unknown and agent.emotion.relationship(agent.speaker) else None,
                "senses": agent.senses.to_dict(),
                "evolution": _evolution_summary(agent),
                "loop": ({**agent.loop.summary(), "breaker_open": bool(getattr(agent.local, "breaker_open", False))}
                         if getattr(agent, "loop", None) is not None else None),
                "scene": agent.scene.to_dict() if getattr(agent, "scene", None) else None,
                "boot_id": _boot_id(agent),
                "selfcode": _selfcode_brief(agent),
                "vision": getattr(sim, "vision", None).to_dict() if getattr(sim, "vision", None) is not None else None,
                "realtime_available": bool(s.openai_api_key), "sim": sim is not None, "panel_url": getattr(sim, "panel_url", None),
                "last_reply": ({"text": agent.last_reply.text, "emotion": agent.last_reply.emotion, "route": agent.last_reply.route,
                                "latency_s": round(agent.last_reply.latency_s, 2)} if agent.last_reply else None),
            }

    @app.get("/api/log")
    def log(limit: int = Query(40, le=200)) -> dict:
        with agent.lock:
            rows = agent.store.conn.execute("SELECT * FROM episodes ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            ents = entities_map()
            out = []
            for r in reversed(rows):
                sp = ents.get(r["speaker_id"]) if r["speaker_id"] else None
                out.append({"id": r["id"], "ts": r["ts"], "role": r["role"], "text": r["text"], "session": r["session_id"],
                            "speaker": sp.name if sp else (s.owner_name if r["role"] == "user" else s.robot_name if r["role"] == "robot" else None)})
            return {"episodes": out}

    @app.post("/api/chat")
    def chat(body: dict = Body(...)) -> dict:
        text = str(body.get("text", "")).strip()
        if not text:
            raise HTTPException(400, "texto vazio")
        if sim is not None and getattr(sim, "running", False):
            sim.jobs.put(("line", text))  # passa pela mesma fila do simulador: o robô fala e a janela reage
            return {"queued": True}
        reply = agent.respond(text, source="painel")  # o respond() segura o cadeado só nas fases rápidas
        data = {"text": reply.text, "emotion": reply.emotion, "route": reply.route, "latency_s": round(reply.latency_s, 2),
                "model": reply.model, "decision": reply.decision.describe(), "recalled": len(reply.recalled)}
        bus.publish("reply", {"user": text, "speaker": agent.speaker.name, **data})
        return {"queued": False, "reply": data}

    @app.post("/api/sleep")
    def sleep() -> dict:
        rep = agent.sleep()  # lock-aware: segura o cadeado só nas leituras/escritas
        bus.publish("memory", {"what": "consolidacao", "summary": rep.summary()})
        return {"summary": rep.summary(), "errors": rep.errors, "new_entities": rep.new_entities, "merges": rep.merges}

    # -------------------------------------------------------------- perfil
    @app.get("/api/profile")
    def get_profile() -> dict:
        with agent.lock:
            return {"profile": agent.profile.to_dict(), "summary": agent.profile.summary(), "options": profile_options(),
                    "effects": profile_effects(agent)}

    @app.put("/api/profile")
    def put_profile(body: dict = Body(...)) -> dict:
        with agent.lock:
            prof = agent.set_profile(body, source="dono")  # o dono mexeu: vira a nova âncora da auto-evolução
            return {"profile": prof.to_dict(), "summary": prof.summary(), "effects": profile_effects(agent)}

    @app.post("/api/profile/preview")
    def preview_profile(body: dict = Body(...)) -> dict:
        """Como o perfil (ainda não salvo) mudaria o prompt e o roteador — para o painel mostrar o efeito real."""
        with agent.lock:
            prof = agent.profile.merge(body)
            return {"summary": prof.summary(), "effects": profile_effects(agent, prof)}

    # ------------------------------------------------------------- cérebro
    @app.get("/api/brain/overview")
    def brain_overview() -> dict:
        with agent.lock:
            store = agent.store
            ents = [e for e in store.list_entities() if e.id is not None]
            layers = {r["layer"]: r["n"] for r in store.conn.execute("SELECT layer, COUNT(*) n FROM facts WHERE status='ativa' GROUP BY layer")}
            kinds = {r["kind"]: r["n"] for r in store.conn.execute("SELECT kind, COUNT(*) n FROM facts WHERE status='ativa' GROUP BY kind")}
            emap = {e.id: e for e in ents}
            recent = store.conn.execute("SELECT id FROM facts WHERE status='ativa' ORDER BY updated_at DESC LIMIT 8").fetchall()
            return {
                "counts": {"facts": store.count_facts(), "superseded": store.count_facts("superada"), "documents": store.count_documents(),
                           "people": len([e for e in ents if not e.placeholder]), "placeholders": len([e for e in ents if e.placeholder]),
                           "episodes": store.count_episodes(), "faces": store.count_faces(), "relations": len(store.list_relations())},
                "layers": layers, "kinds": kinds, "vector_info": store.vector_info,
                "people": [entity_json(agent, e) for e in ents],
                "recent_facts": [fact_json(agent, f, emap) for f in store.get_facts([r["id"] for r in recent])],
            }

    @app.get("/api/brain/search")
    def brain_search(q: str = Query("", max_length=300), top_k: int = Query(10, le=40)) -> dict:
        q = q.strip()
        with agent.lock:
            emap = entities_map()
            if not q:
                facts = agent.store.list_facts(limit=top_k * 2)
                docs = agent.store.list_documents(limit=10)
                return {"query": q, "people": [], "facts": [fact_json(agent, f, emap) for f in facts], "documents": [document_json(d, emap) for d in docs],
                        "episodes": [], "references": []}
            res = agent.recall.recall(q, session_id=agent.session_id, speaker=agent.owner, top_k=top_k)
            # fatos das pessoas citadas que a fusão não trouxe (a pessoa quer ver TUDO relacionado)
            seen = {rf.fact.id for rf in res.facts}
            extra: list[Fact] = []
            for e in res.mentions.entities[:3]:
                for f in agent.store.list_facts(entity_id=e.id, limit=12):
                    if f.id not in seen:
                        seen.add(f.id)
                        extra.append(f)
            stories = list(res.documents)
            seen_docs = {rd.document.id for rd in stories}
            extra_docs = []
            for e in res.mentions.entities[:3]:
                for d in agent.store.list_documents(entity_id=e.id, kind="historia", limit=5):
                    if d.id not in seen_docs:
                        seen_docs.add(d.id)
                        extra_docs.append(d)
            eps = [{"id": re_.episode.id, "text": re_.episode.text, "ts": _dt(re_.episode.ts), "score": round(re_.score, 3)} for re_ in res.episodes]
            return {
                "query": q,
                "people": [entity_json(agent, e) for e in res.mentions.entities],
                "references": [{"relation": r, "of": of} for r, of in res.mentions.references],
                "unknown_relations": res.mentions.unknown_relations,
                "facts": [fact_json(agent, rf.fact, emap, rf.score, rf.components) for rf in res.facts] + [fact_json(agent, f, emap) for f in extra],
                "documents": [document_json(rd.document, emap, rd.score) for rd in stories] + [document_json(d, emap) for d in extra_docs],
                "episodes": eps,
            }

    @app.get("/api/brain/people/{entity_id}")
    def person(entity_id: int) -> dict:
        with agent.lock:
            e = agent.store.get_entity(entity_id)
            if e is None:
                raise HTTPException(404, "pessoa não encontrada")
            emap = entities_map()
            facts = agent.store.list_facts(entity_id=entity_id, limit=100)
            mentioned = agent.store.facts_mentioning(entity_id, limit=30)
            docs = agent.store.list_documents(entity_id=entity_id, limit=30)
            rels = agent.store.relations_of(entity_id)
            superseded = agent.store.list_facts(entity_id=entity_id, status="superada", limit=30)
            return {
                "entity": entity_json(agent, e), "profile": agent.kb.profile(e, viewer=agent.owner),
                "facts": [fact_json(agent, f, emap) for f in facts], "mentioned_in": [fact_json(agent, f, emap) for f in mentioned],
                "documents": [document_json(d, emap) for d in docs], "relations": [relation_json(agent, r, emap) for r in rels],
                "relatives": [{"id": o.id, "name": o.name, "how": lab} for o, lab in agent.kb.kin.relatives(entity_id)],
                "history": [fact_json(agent, f, emap) for f in superseded],
                "child": agent.parental.store.get_child(entity_id).to_dict() if agent.parental.store.get_child(entity_id) else None,
                "voice_sources": agent.store.voice_sources(entity_id),
            }

    @app.delete("/api/brain/people/{entity_id}/voices")
    def delete_voices(entity_id: int) -> dict:
        with agent.lock:
            if agent.store.get_entity(entity_id) is None:
                raise HTTPException(404, "pessoa não encontrada")
            n = agent.store.delete_voices(entity_id)
            bus.publish("memory", {"what": "vozes apagadas", "id": entity_id})
            return {"deleted": n}

    @app.delete("/api/brain/people/{entity_id}/faces")
    def delete_faces(entity_id: int) -> dict:
        with agent.lock:
            if agent.store.get_entity(entity_id) is None:
                raise HTTPException(404, "pessoa não encontrada")
            n = agent.store.delete_faces(entity_id)
            bus.publish("memory", {"what": "rostos apagados", "id": entity_id})
            return {"deleted": n}

    @app.put("/api/brain/people/{entity_id}")
    def update_person(entity_id: int, body: dict = Body(...)) -> dict:
        with agent.lock:
            e = agent.store.get_entity(entity_id)
            if e is None:
                raise HTTPException(404, "pessoa não encontrada")
            attrs = body.get("attributes") if isinstance(body.get("attributes"), dict) else None
            e2 = agent.store.update_entity(entity_id, name=body.get("name") or None, gender=body.get("gender") or None, relation=body.get("relation") or None,
                                           attributes=attrs, notes=body.get("notes"), placeholder=False if body.get("name") else None)
            if attrs:
                for k, v in attrs.items():
                    if v not in (None, ""):
                        agent.kb.add_fact(e2, f"{e2.name}: {k} = {v}", predicate=str(k), value=str(v), importance=4)
            if body.get("age") not in (None, ""):
                try:
                    agent.parental.set_age(e2, int(body["age"]))
                except (TypeError, ValueError):
                    pass
            bus.publish("memory", {"what": "pessoa", "id": entity_id})
            return entity_json(agent, agent.store.get_entity(entity_id) or e2)

    @app.delete("/api/brain/people/{entity_id}")
    def delete_person(entity_id: int) -> dict:
        with agent.lock:
            e = agent.store.get_entity(entity_id)
            if e is None:
                raise HTTPException(404, "pessoa não encontrada")
            if e.is_owner:
                raise HTTPException(400, "o dono não pode ser apagado")
            agent.store.delete_entity(entity_id)
            agent.store.rebuild_vectors() if agent.store.vectors is not None else None
            bus.publish("memory", {"what": "pessoa apagada", "id": entity_id})
            return {"deleted": True}

    @app.post("/api/brain/relations")
    def add_relation(body: dict = Body(...)) -> dict:
        with agent.lock:
            x = _resolve(agent, body.get("a"))
            y = _resolve(agent, body.get("b"))
            how = str(body.get("how", "")).strip()
            if x is None or y is None or not how:
                raise HTTPException(400, "informe a, relação e b")
            rels = agent.kb.relate(x, how, y)
            agent.kb.normalize()
            bus.publish("memory", {"what": "relacao"})
            emap = entities_map()
            return {"relations": [relation_json(agent, r, emap) for r in rels], "label_for_owner": agent.kb.label_for(agent.owner, x)}

    @app.delete("/api/brain/relations/{relation_id}")
    def delete_relation(relation_id: int) -> dict:
        with agent.lock:
            agent.store.delete_relation(relation_id)
            agent.kb.normalize()
            bus.publish("memory", {"what": "relacao apagada"})
            return {"deleted": True}

    @app.get("/api/brain/facts")
    def list_facts(layer: str | None = None, entity_id: int | None = None, status: str = "ativa", limit: int = Query(100, le=500)) -> dict:
        with agent.lock:
            emap = entities_map()
            facts = agent.store.list_facts(layer=layer, entity_id=entity_id, status=status, limit=limit)
            return {"facts": [fact_json(agent, f, emap) for f in facts]}

    @app.post("/api/brain/facts")
    def create_fact(body: dict = Body(...)) -> dict:
        with agent.lock:
            text = " ".join(str(body.get("text", "")).split())
            if len(text) < 4:
                raise HTTPException(400, "texto curto demais")
            subject = _resolve(agent, body.get("entity_id") or body.get("about"))
            res = agent.kb.add_fact(subject, text, predicate=body.get("predicate") or None, value=str(body["value"]) if body.get("value") else None,
                                    importance=int(body.get("importance", 4) or 4), sensitivity="privada" if body.get("private") else "normal",
                                    layer=body.get("layer") or None)
            bus.publish("memory", {"what": "fato", "action": res.action})
            emap = entities_map()
            return {"action": res.action, "fact": fact_json(agent, res.fact, emap) if res.fact else None}

    @app.put("/api/brain/facts/{fact_id}")
    def edit_fact(fact_id: int, body: dict = Body(...)) -> dict:
        with agent.lock:
            old = agent.store.get_fact(fact_id)
            if old is None:
                raise HTTPException(404, "fato não encontrado")
            text = " ".join(str(body.get("text") or old.text).split())
            imp = int(body.get("importance") or old.importance)
            sens = body.get("sensitivity") or old.sensitivity
            if text != old.text:
                new = update_fact(agent, old, text, importance=imp, sensitivity=sens)
            else:
                with agent.store.conn:
                    agent.store.conn.execute("UPDATE facts SET importance=?, sensitivity=?, updated_at=? WHERE id=?",
                                             (imp, sens, datetime.now(timezone.utc).isoformat(), fact_id))
                new = agent.store.get_fact(fact_id) or old
            bus.publish("memory", {"what": "fato editado", "id": fact_id})
            return {"fact": fact_json(agent, new, entities_map())}

    @app.delete("/api/brain/facts/{fact_id}")
    def delete_fact(fact_id: int) -> dict:
        with agent.lock:
            ok = agent.store.delete_fact(fact_id)
            if not ok:
                raise HTTPException(404, "fato não encontrado")
            bus.publish("memory", {"what": "fato apagado", "id": fact_id})
            return {"deleted": True}

    @app.get("/api/brain/stories")
    def list_stories(entity_id: int | None = None, limit: int = Query(50, le=200)) -> dict:
        with agent.lock:
            emap = entities_map()
            return {"documents": [document_json(d, emap) for d in agent.store.list_documents(entity_id=entity_id, limit=limit)]}

    @app.post("/api/brain/stories")
    def create_story(body: dict = Body(...)) -> dict:
        with agent.lock:
            parts = [_resolve(agent, p) for p in (body.get("participants") or [])]
            doc = agent.kb.add_story(str(body.get("title", "")), str(body.get("text", "")), [p for p in parts if p is not None],
                                     when=body.get("when") or None, importance=int(body.get("importance", 3) or 3))
            if doc is None:
                raise HTTPException(400, "história curta demais (mínimo 20 caracteres)")
            bus.publish("memory", {"what": "historia", "id": doc.id})
            return {"document": document_json(doc, entities_map())}

    @app.put("/api/brain/stories/{doc_id}")
    def edit_story(doc_id: int, body: dict = Body(...)) -> dict:
        with agent.lock:
            doc = agent.store.get_document(doc_id)
            if doc is None:
                raise HTTPException(404, "história não encontrada")
            new = update_story(agent, doc, title=body.get("title"), text=body.get("text"), when=body.get("when"))
            bus.publish("memory", {"what": "historia editada", "id": doc_id})
            return {"document": document_json(new, entities_map())}

    @app.delete("/api/brain/stories/{doc_id}")
    def delete_story(doc_id: int) -> dict:
        with agent.lock:
            if not agent.store.delete_document(doc_id):
                raise HTTPException(404, "história não encontrada")
            bus.publish("memory", {"what": "historia apagada", "id": doc_id})
            return {"deleted": True}

    @app.get("/api/family")
    def family() -> dict:
        with agent.lock:
            emap = entities_map()
            owner = agent.owner
            nodes = []
            for e in emap.values():
                cat, _ = agent.kb.kin.category(owner.id, e.id) if (owner.id is not None and e.id != owner.id) else (None, None)
                nodes.append({**entity_json(agent, e, counts=False), "category": "owner" if e.is_owner else cat,
                              "how": "você" if e.is_owner else agent.kb.label_for(owner, e)})
            edges = [relation_json(agent, r, emap) for r in agent.store.list_relations()]
            return {"tree": agent.kb.family_tree(), "nodes": nodes, "edges": edges}

    # --------------------------------------------------- agente de edição por voz
    @app.get("/api/brain/edit-agent/config")
    def edit_agent_config() -> dict:
        return {"realtime": bool(s.openai_api_key), "model": s.realtime_model, "voice": agent.profile.voice,
                "transcribe_model": s.realtime_transcribe_model, "tools": [t["name"] for t in EDIT_TOOLS]}

    @app.post("/api/brain/edit-agent/session")
    async def edit_agent_session(body: dict = Body(default={})) -> dict:
        """Client secret efêmero para o navegador abrir a sessão Realtime (WebRTC) com as ferramentas de edição."""
        if not s.openai_api_key:
            raise HTTPException(503, "sem OPENAI_API_KEY: use o modo texto/voz do navegador")
        focus = Focus.parse(body.get("focus"))
        with agent.lock:
            instructions = edit_instructions(agent, focus)
            voice = agent.profile.voice
        session = {
            "type": "realtime", "model": s.realtime_model, "instructions": instructions, "output_modalities": ["audio"],
            "audio": {"input": {"transcription": {"model": s.realtime_transcribe_model, "language": "pt"},
                                "turn_detection": {"type": "semantic_vad", "eagerness": "medium", "create_response": True, "interrupt_response": True}},
                      "output": {"voice": voice, "speed": 1.05}},
            "tools": EDIT_TOOLS, "tool_choice": "auto", "max_output_tokens": 400,
        }
        payload = {"expires_after": {"anchor": "created_at", "seconds": 600}, "session": session}
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                r = await client.post(f"{(s.cloud_base_url or OPENAI_BASE).rstrip('/')}/realtime/client_secrets", json=payload,
                                      headers={"Authorization": f"Bearer {s.openai_api_key}", "Content-Type": "application/json"})
        except httpx.HTTPError as exc:
            raise HTTPException(502, f"não consegui falar com a OpenAI: {exc}") from exc
        if r.status_code >= 400:
            raise HTTPException(502, f"OpenAI recusou a sessão ({r.status_code}): {r.text[:300]}")
        data = r.json()
        return {"client_secret": data.get("value"), "expires_at": data.get("expires_at"), "model": s.realtime_model, "voice": voice,
                "instructions": instructions, "calls_url": f"{(s.cloud_base_url or OPENAI_BASE).rstrip('/')}/realtime/calls"}

    @app.post("/api/brain/edit-agent/tool")
    def edit_agent_tool(body: dict = Body(...)) -> dict:
        name = str(body.get("name", ""))
        args = body.get("arguments") or body.get("args") or {}
        if isinstance(args, str):
            try:
                args = json.loads(args or "{}")
            except json.JSONDecodeError:
                args = {}
        with agent.lock:
            out = run_edit_tool(agent, name, args if isinstance(args, dict) else {})
        if out["changed"]:
            bus.publish("memory", {"what": f"agente: {name}", "refresh": out["refresh"]})
        return out

    @app.post("/api/brain/edit-agent/text")
    def edit_agent_text(body: dict = Body(...)) -> dict:
        text = str(body.get("text", "")).strip()
        if not text:
            raise HTTPException(400, "texto vazio")
        focus = Focus.parse(body.get("focus"))
        turn = run_text_turn(agent, text, focus, history=body.get("history") or [], lock=agent.lock)  # o modelo roda sem o cadeado
        if turn.to_dict()["changed"]:
            bus.publish("memory", {"what": "agente (texto)", "refresh": sorted({r for res in turn.results for r in res.get("refresh", [])})})
        return turn.to_dict()

    # ------------------------------------------------------------ parental
    @app.get("/api/parental")
    def parental_overview() -> dict:
        with agent.lock:
            ov = agent.parental.overview()
            ov["candidates"] = [entity_json(agent, e, counts=False) for e in agent.store.list_entities(include_placeholders=False)
                                if not e.is_owner and not agent.parental.store.get_child(e.id)]
            ov["rule_kinds"] = list(RULE_KINDS)
            ov["severities"] = list(SEVERITIES)
            ov["max_age"] = agent.parental.max_age
            return ov

    @app.get("/api/parental/children/{entity_id}")
    def parental_child(entity_id: int) -> dict:
        with agent.lock:
            child = agent.parental.store.get_child(entity_id)
            if child is None:
                raise HTTPException(404, "criança não encontrada")
            rep = agent.parental.report(child)
            rep["recent"] = [{"id": e.id, "role": e.role, "text": e.text, "ts": _dt(e.ts)} for e in agent.parental.store.child_episodes(entity_id, limit=20)]
            return rep

    @app.post("/api/parental/children")
    def parental_add_child(body: dict = Body(...)) -> dict:
        with agent.lock:
            e = _resolve(agent, body.get("entity_id") or body.get("name"))
            if e is None:
                name = str(body.get("name", "")).strip()
                if not name:
                    raise HTTPException(400, "informe a pessoa")
                e = agent.kb.person(name, relation_to_owner=body.get("relation") or None)
            elif body.get("relation"):
                agent.kb.relate(e, str(body["relation"]), agent.owner)
            age = body.get("age")
            try:
                age_i = int(age) if age not in (None, "") else None
            except (TypeError, ValueError):
                age_i = None
            if age_i is not None:
                agent.parental.set_age(e, age_i)
            child = agent.parental.store.upsert_child(e.id, age=age_i, enabled=True, source="painel", grade=body.get("grade"),
                                                      interests=body.get("interests") or None)
            bus.publish("parental", {"what": "crianca", "id": e.id})
            return child.to_dict()

    @app.put("/api/parental/children/{entity_id}")
    def parental_update_child(entity_id: int, body: dict = Body(...)) -> dict:
        with agent.lock:
            if agent.parental.store.get_child(entity_id) is None:
                raise HTTPException(404, "criança não encontrada")
            fields: dict = {}
            if body.get("age") not in (None, ""):
                fields["age"] = int(body["age"])
                e = agent.store.get_entity(entity_id)
                if e is not None:
                    agent.parental.set_age(e, fields["age"])
            for k in ("enabled", "grade", "notes"):
                if k in body:
                    fields[k] = body[k]
            if isinstance(body.get("interests"), list):
                fields["interests"] = [str(x) for x in body["interests"]]
            child = agent.parental.store.upsert_child(entity_id, **fields)
            bus.publish("parental", {"what": "crianca", "id": entity_id})
            return child.to_dict()

    @app.delete("/api/parental/children/{entity_id}")
    def parental_delete_child(entity_id: int) -> dict:
        with agent.lock:
            ok = agent.parental.store.delete_child(entity_id)
            bus.publish("parental", {"what": "crianca removida", "id": entity_id})
            return {"deleted": ok}

    @app.get("/api/parental/rules")
    def parental_rules(child_id: int | None = None) -> dict:
        with agent.lock:
            return {"rules": [r.to_dict() for r in agent.parental.rules(child_id)]}

    @app.post("/api/parental/rules")
    def parental_add_rule(body: dict = Body(...)) -> dict:
        with agent.lock:
            text = str(body.get("text", "")).strip()
            if len(text) < 4:
                raise HTTPException(400, "regra curta demais")
            child_id = body.get("child_id")
            rule = agent.parental.add_rule(text, child_id=int(child_id) if child_id not in (None, "") else None, kind=body.get("kind"),
                                           params=body.get("params") if isinstance(body.get("params"), dict) else None,
                                           created_by=str(body.get("created_by") or "painel"))
            bus.publish("parental", {"what": "regra", "id": rule.id})
            return rule.to_dict()

    @app.put("/api/parental/rules/{rule_id}")
    def parental_update_rule(rule_id: int, body: dict = Body(...)) -> dict:
        with agent.lock:
            rule = agent.parental.store.update_rule(rule_id, text=body.get("text"), active=body.get("active"),
                                                    params=body.get("params") if isinstance(body.get("params"), dict) else None, kind=body.get("kind"))
            if rule is None:
                raise HTTPException(404, "regra não encontrada")
            bus.publish("parental", {"what": "regra", "id": rule_id})
            return rule.to_dict()

    @app.delete("/api/parental/rules/{rule_id}")
    def parental_delete_rule(rule_id: int) -> dict:
        with agent.lock:
            ok = agent.parental.store.delete_rule(rule_id)
            if not ok:
                raise HTTPException(404, "regra não encontrada")
            bus.publish("parental", {"what": "regra removida", "id": rule_id})
            return {"deleted": True}

    @app.post("/api/parental/children/{entity_id}/assess")
    def parental_assess(entity_id: int, use_llm: bool = True) -> dict:
        with agent.lock:
            child = agent.parental.store.get_child(entity_id)
            if child is None:
                raise HTTPException(404, "criança não encontrada")
            a = agent.parental.assess(child, use_llm=use_llm)
            bus.publish("parental", {"what": "avaliacao", "id": entity_id})
            return {"assessment": a.to_dict(), "report": agent.parental.report(child)}

    @app.put("/api/parental/attention/{point_id}")
    def parental_attention(point_id: int, body: dict = Body(...)) -> dict:
        with agent.lock:
            ok = agent.parental.store.resolve_attention(point_id, bool(body.get("resolved", True)))
            bus.publish("parental", {"what": "atencao", "id": point_id})
            return {"updated": ok}

    # ------------------------------------------------------ emoções do robô
    @app.get("/api/emotion")
    def emotion() -> dict:
        with agent.lock:
            data = agent.emotion.to_dict(entities_map())
            data["senses"] = agent.senses.to_dict()
            data["feelings_block"] = agent.feelings_block(agent.parental.is_child(agent.speaker) if s.parental_enabled else False)
            data["speaker"] = agent.speaker_info
            return data

    @app.get("/api/emotion/people/{entity_id}")
    def emotion_person(entity_id: int) -> dict:
        with agent.lock:
            e = agent.store.get_entity(entity_id)
            if e is None:
                raise HTTPException(404, "pessoa não encontrada")
            rel = agent.emotion.relationship(e)
            return {"entity": entity_json(agent, e, counts=False), "relationship": rel.to_dict() if rel else None,
                    "feeling": "; ".join(agent.emotion.describe(rel, e.name)) if rel else "", "events": agent.emotion.events(entity_id, limit=40)}

    @app.post("/api/emotion/people/{entity_id}/forgive")
    def emotion_forgive(entity_id: int) -> dict:
        with agent.lock:
            rel = agent.emotion.forgive(entity_id)
            if rel is None:
                raise HTTPException(404, "pessoa não encontrada")
            bus.publish("emotion", {"kind": "perdao", "entity_id": entity_id, "note": "irritação e mágoa zeradas pelo painel"})
            return rel.to_dict()

    @app.put("/api/emotion/people/{entity_id}")
    def emotion_adjust(entity_id: int, body: dict = Body(...)) -> dict:
        """Ajuste manual do estilo/afeto com uma pessoa (o cérebro continua adaptando a partir daí)."""
        with agent.lock:
            rel = agent.emotion.relationship(entity_id)
            if rel is None:
                raise HTTPException(404, "pessoa não encontrada")
            for k in ("formality", "humor", "verbosity", "energy", "affection", "trust", "annoyance", "amusement", "hurt"):
                if k in body:
                    try:
                        setattr(rel, k, max(0.0, min(1.0, float(body[k]))))
                    except (TypeError, ValueError):
                        pass
            if "allow_sarcasm" in body:
                rel.allow_sarcasm = bool(body["allow_sarcasm"])
            if body.get("note"):
                rel.style_notes = [*rel.style_notes[-5:], f"painel: {str(body['note'])[:100]}"]
            agent.emotion.save(rel)
            bus.publish("emotion", {"kind": "ajuste", "entity_id": entity_id, "note": "ajuste manual pelo painel"})
            return rel.to_dict()

    @app.post("/api/emotion/reset")
    def emotion_reset(body: dict = Body(default={})) -> dict:
        with agent.lock:
            eid = body.get("entity_id")
            agent.emotion.reset(int(eid) if eid not in (None, "") else None)
            bus.publish("emotion", {"kind": "reset", "entity_id": eid})
            return {"ok": True}

    @app.post("/api/emotion/appraise")
    def emotion_appraise(body: dict = Body(...)) -> dict:
        """Testa a avaliação emocional de uma frase (como se o dono tivesse dito) sem conversar com o robô."""
        with agent.lock:
            text = str(body.get("text", ""))
            who = _resolve(agent, body.get("about")) or agent.owner
            events = agent.emotion.appraise(text, who, profile=agent.profile)
            rel = agent.emotion.relationship(who)
            bus.publish("emotion", {"kind": "teste", "entity_id": who.id, "note": text[:80]})
            return {"events": [e.to_dict() for e in events], "relationship": rel.to_dict() if rel else None,
                    "feeling": "; ".join(agent.emotion.describe(rel, who.name)) if rel else ""}

    # -------------------------------------------------------------- event loop
    @app.get("/api/loop")
    def loop_state() -> dict:
        lp = getattr(agent, "loop", None)
        if lp is None:
            return {"enabled": False}
        model = agent.local.snapshot() if hasattr(agent.local, "snapshot") else None
        return {"enabled": True, **lp.snapshot(), "model": model}

    @app.get("/api/models")
    def models_state(bench: int = 0) -> dict:
        """Roteador de modelos: os níveis (e por que cada um está ou não disponível), a política por decisão, os contadores
        por decisão × nível e as últimas imagens que saíram do notebook. Não pega o cadeado do agente. `?bench=1` mede uma escolha."""
        out = agent.models.snapshot()
        if bench:
            import time as _time

            pick, n = agent.models.pick, 20_000
            t0 = _time.perf_counter()
            for _ in range(n):
                pick("camera.achou", image=True, outside=True)
            out["pick_us"] = round((_time.perf_counter() - t0) / n * 1e6, 2)
        return out

    @app.post("/api/loop/cancel/{task_id}")
    def loop_cancel(task_id: int) -> dict:
        lp = getattr(agent, "loop", None)
        if lp is None or not lp.cancel(task_id):
            raise HTTPException(404, "tarefa não encontrada (ou já terminou)")
        return {"ok": True}

    # -------------------------------------------------------------- corpo
    def _body() -> RobotBody:
        body = getattr(agent, "body", None)
        if body is None:
            raise HTTPException(409, "corpo desligado (ROBO_BODY_ENABLED=true)")
        return body

    @app.get("/api/body")
    def body_state() -> dict:
        return _body().to_dict()

    @app.post("/api/body/gesture")
    def body_gesture(body: dict = Body(...)) -> dict:
        name = str(body.get("name", ""))
        try:
            scale = float(body.get("scale", 1.0))
        except (TypeError, ValueError):
            scale = 1.0
        ms = _body().gesture(name, max(0.3, min(1.5, scale)))
        if not ms:
            raise HTTPException(404, f"gesto desconhecido: {name}")
        return {"name": name, "ms": ms, "label": GESTURES[name].get("label", name)}

    @app.post("/api/body/express")
    def body_express(body: dict = Body(...)) -> dict:
        emotion = str(body.get("emotion", "neutro"))
        if emotion not in EMOTION_POSES:
            raise HTTPException(404, f"postura desconhecida: {emotion}")
        intensity = body.get("intensity")
        pose = _body().express(emotion, float(intensity) if intensity is not None else None)
        return {"emotion": emotion, "intensity": _body().intensity, "pose": pose}

    @app.post("/api/body/talk")
    def body_talk(body: dict = Body(default={})) -> dict:
        b = _body()
        b.talk(bool(body.get("on", True)), float(body.get("level", 0.6)))
        return b.telemetry()

    @app.post("/api/body/look")
    def body_look(body: dict = Body(default={})) -> dict:
        b = _body()
        b._last_look_sent = 0.0  # noqa: SLF001 - pedido explícito do painel, sem o limitador de taxa
        b.look_at(float(body.get("x", 0.0)), float(body.get("y", 0.0)))
        return b.telemetry()

    @app.post("/api/body/home")
    def body_home() -> dict:
        _body().home()
        return _body().telemetry()

    @app.post("/api/body/stop")
    def body_stop() -> dict:
        _body().stop()
        return _body().telemetry()

    @app.post("/api/body/cmd")
    def body_cmd(body: dict = Body(...)) -> dict:
        """Console do ESP: manda uma linha do protocolo exatamente como o firmware a receberá."""
        raw = body.get("cmd")
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise HTTPException(400, f"JSON inválido: {exc}") from exc
        if not isinstance(raw, dict) or "cmd" not in raw:
            raise HTTPException(400, "esperado um objeto com 'cmd'")
        try:
            kw = {k: v for k, v in raw.items() if k != "cmd"}
            cmd = body_make(str(raw["cmd"]), **kw)
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from exc
        resp = _body().send(cmd)
        return {"sent": cmd, "resp": resp}

    # -------------------------------------------------------------- auto-evolução
    @app.get("/api/evolution")
    def evolution() -> dict:
        with agent.lock:
            return agent.evolver.to_dict()

    @app.post("/api/evolution/cycle")
    def evolution_cycle(body: dict = Body(default={})) -> dict:
        """Roda um ciclo agora (olhar para si → propor → decidir → aplicar → avaliar). O LLM, se usado, roda fora do cadeado."""
        use_llm = body.get("use_llm")
        rep = agent.evolver.cycle(force=True, use_llm=None if use_llm is None else bool(use_llm))  # o on_cycle publica no barramento
        with agent.lock:
            return {"report": rep.to_dict(), "state": agent.evolver.to_dict()}

    @app.post("/api/evolution/changes/{cid}/revert")
    def evolution_revert(cid: str) -> dict:
        with agent.lock:
            out = agent.evolver.revert(cid)
        if out is None:
            raise HTTPException(404, "mudança não encontrada")
        bus.publish("evolution", {"kind": "desfazer", "id": cid, "label": out.get("label"), "status": out.get("status")})
        return out

    @app.post("/api/evolution/changes/{cid}/approve")
    def evolution_approve(cid: str) -> dict:
        with agent.lock:
            out = agent.evolver.approve(cid)
        if out is None:
            raise HTTPException(404, "mudança não encontrada")
        bus.publish("evolution", {"kind": "aprovar", "id": cid, "label": out.get("label"), "status": out.get("status")})
        return out

    @app.post("/api/evolution/changes/{cid}/reject")
    def evolution_reject(cid: str) -> dict:
        with agent.lock:
            out = agent.evolver.reject(cid)
        if out is None:
            raise HTTPException(404, "mudança não encontrada")
        bus.publish("evolution", {"kind": "recusar", "id": cid, "label": out.get("label")})
        return out

    @app.put("/api/evolution/locks")
    def evolution_locks(body: dict = Body(...)) -> dict:
        with agent.lock:
            locks = agent.evolver.set_locks([str(k) for k in body.get("locks", [])])
            bus.publish("evolution", {"kind": "travas", "locks": locks})
            return {"locks": locks}

    @app.post("/api/evolution/principles")
    def evolution_add_principle(body: dict = Body(...)) -> dict:
        text = str(body.get("text", "")).strip()
        if len(text) < 6:
            raise HTTPException(400, "princípio curto demais")
        with agent.lock:
            item = agent.evolver.add_principle(text, source="dono")
            bus.publish("evolution", {"kind": "principio", "text": text})
            return {"principle": item, "principles": agent.evolver.model.principles}

    @app.delete("/api/evolution/principles/{pid}")
    def evolution_del_principle(pid: str) -> dict:
        with agent.lock:
            ok = agent.evolver.remove_principle(pid)
            if not ok:
                raise HTTPException(404, "princípio não encontrado")
            bus.publish("evolution", {"kind": "principio-removido", "id": pid})
            return {"principles": agent.evolver.model.principles}

    @app.put("/api/evolution/rules/{rid}")
    def evolution_toggle_rule(rid: str, body: dict = Body(...)) -> dict:
        with agent.lock:
            if not agent.evolver.toggle_rule(rid, bool(body.get("enabled", True))):
                raise HTTPException(404, "regra não encontrada")
            return {"rules": [r.to_dict() for r in agent.evolver.model.rules]}

    @app.delete("/api/evolution/rules/{rid}")
    def evolution_del_rule(rid: str) -> dict:
        with agent.lock:
            if not agent.evolver.remove_rule(rid):
                raise HTTPException(404, "regra não encontrada")
            bus.publish("evolution", {"kind": "regra-removida", "id": rid})
            return {"rules": [r.to_dict() for r in agent.evolver.model.rules]}

    @app.post("/api/evolution/reset")
    def evolution_reset() -> dict:
        agent.evolver.reset()
        bus.publish("evolution", {"kind": "reset"})
        bus.publish("profile", {"profile": agent.profile.to_dict(), "summary": agent.profile.summary()})
        with agent.lock:
            return agent.evolver.to_dict()

    # -------------------------------------------------------------- código auto-evolutivo
    def _sc():
        svc = getattr(agent, "selfcode", None)
        if svc is None:
            raise HTTPException(409, "pipeline de código desligado" + (f": {agent.selfcode_error}" if getattr(agent, "selfcode_error", None) else
                                                                     " (ROBO_SELFCODE_ENABLED=true)"))
        return svc

    def _sc_call(fn, *a, **kw):
        from brain.selfcode.service import SelfCodeError

        try:
            return fn(*a, **kw)
        except SelfCodeError as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    # ------------------------------------------------------------- ferramentas (o Bip age no mundo)
    def _tools():
        reg = getattr(agent, "tools", None)
        if reg is None:
            raise HTTPException(409, "ferramentas indisponíveis: " + (agent.tools_error or "desligadas"))
        return reg

    @app.get("/api/tools")
    def tools_state() -> dict:
        return _tools().to_dict()

    @app.put("/api/tools/{name}")
    def tools_set(name: str, body: dict = Body(...)) -> dict:
        reg = _tools()
        try:
            return reg.set_permission(name, enabled=body.get("enabled"), level=body.get("level"))
        except KeyError as exc:
            raise HTTPException(404, "ferramenta desconhecida") from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    def _watch():
        watch = getattr(_tools(), "watch", None)
        if watch is None:
            raise HTTPException(409, "as vigias das câmeras estão desligadas")
        return watch

    @app.get("/api/vigias")
    def watch_state() -> dict:
        """Vigias das câmeras (só o dono): câmeras ouvidas, o que cada uma já viu, as vigias e os registros delas."""
        return _watch().status()

    @app.post("/api/vigias/olhar")
    def watch_look(body: dict = Body(default={})) -> dict:
        """Olha agora por uma câmera e guarda a cena e os objetos — o mesmo que um movimento faria, sem avisar ninguém."""
        from brain.home.ipcam import CameraError

        watch = _watch()
        cam = watch.hub.get(body.get("camera")) if watch.hub is not None else None
        if cam is None:
            raise HTTPException(404, "câmera não encontrada")
        try:
            return watch.update(cam)
        except CameraError as exc:
            raise HTTPException(502, str(exc)) from exc

    @app.delete("/api/vigias/{rule_id}")
    def watch_delete(rule_id: str) -> dict:
        watch = _watch()
        rule = next((r for r in watch.rules if r.id == rule_id), None)
        if rule is None:
            raise HTTPException(404, "vigia não encontrada")
        watch.remove(rule)
        return {"ok": True}

    @app.get("/api/tools/files/{path:path}", include_in_schema=False)
    def tools_file(path: str) -> FileResponse:
        reg = _tools()
        root = Path(reg.workspace).resolve()
        p = (root / path).resolve()
        if root not in p.parents or not p.is_file():
            raise HTTPException(404)
        return FileResponse(p, headers={"Cache-Control": "private, max-age=3600"})

    @app.get("/api/selfcode")
    def selfcode_state() -> dict:
        return _sc().to_dict()

    @app.post("/api/selfcode/intents")
    def selfcode_intent(body: dict = Body(...)) -> dict:
        svc = _sc()
        title = str(body.get("title", "")).strip()
        kind = str(body.get("kind", "feature"))
        intent = _sc_call(svc.raise_intent, kind, title, str(body.get("description", "")), source="painel")
        return {"intent": intent, "state": svc.to_dict()}

    @app.get("/api/selfcode/intents/{intent_id}")
    def selfcode_intent_detail(intent_id: int) -> dict:
        svc = _sc()
        intent = svc.store.get_intent(intent_id)
        if intent is None:
            raise HTTPException(404, "intenção não encontrada")
        return {"intent": intent, "proposals": [svc._summary(p) for p in svc.store.list_proposals(20, intent_id=intent_id)],  # noqa: SLF001
                "logs": svc.store.logs(intent_id=intent_id, limit=200), "report": svc.report(intent_id)}

    @app.post("/api/selfcode/intents/{intent_id}/analyze")
    def selfcode_analyze(intent_id: int) -> dict:
        svc = _sc()
        return {"intent": _sc_call(svc.analyze, intent_id, force=True)}

    @app.post("/api/selfcode/intents/{intent_id}/dismiss")
    def selfcode_dismiss(intent_id: int) -> dict:
        svc = _sc()
        return {"intent": _sc_call(svc.dismiss_intent, intent_id)}

    @app.get("/api/selfcode/proposals/{pid}")
    def selfcode_proposal(pid: int) -> dict:
        svc = _sc()
        return _sc_call(svc.proposal_detail, pid)

    @app.post("/api/selfcode/proposals/{pid}/approve")
    def selfcode_approve(pid: int, body: dict = Body(default={})) -> dict:
        svc = _sc()
        out = _sc_call(svc.approve, pid, force=bool(body.get("force")))
        return {"proposal": out, "restarting": bool(svc.restart_pending), "boot_id": svc.boot_id}

    @app.post("/api/selfcode/proposals/{pid}/reject")
    def selfcode_reject(pid: int, body: dict = Body(default={})) -> dict:
        svc = _sc()
        return {"proposal": _sc_call(svc.reject, pid, str(body.get("reason", "")))}

    @app.post("/api/selfcode/proposals/{pid}/regenerate")
    def selfcode_regenerate(pid: int, body: dict = Body(default={})) -> dict:
        svc = _sc()
        return {"intent": _sc_call(svc.regenerate, pid, str(body.get("feedback", "")))}

    @app.post("/api/selfcode/proposals/{pid}/validate")
    def selfcode_validate(pid: int) -> dict:
        svc = _sc()
        return {"proposal": _sc_call(svc.validate_anyway, pid)}

    @app.post("/api/selfcode/proposals/{pid}/revert")
    def selfcode_revert(pid: int, body: dict = Body(default={})) -> dict:
        svc = _sc()
        out = _sc_call(svc.revert, pid, force=bool(body.get("force")))
        return {"proposal": out, "restarting": bool(svc.restart_pending), "boot_id": svc.boot_id}

    @app.post("/api/selfcode/cancel")
    def selfcode_cancel() -> dict:
        return {"cancelled": _sc().cancel()}

    @app.post("/api/selfcode/restart")
    def selfcode_restart() -> dict:
        svc = _sc()
        if svc.restart_pending:
            raise HTTPException(409, "já está reiniciando")
        ok = svc.request_restart("reinício pedido pelo dono no painel", delay_s=0.8)
        if not ok:
            raise HTTPException(409, "este processo não sabe se reiniciar sozinho (rode pelo ./scripts/robo-sim ou ./scripts/robo-painel)")
        return {"restarting": True, "boot_id": svc.boot_id}

    # -------------------------------------------------------------- sentimento
    @app.get("/api/affect")
    def affect() -> dict:
        with agent.lock:
            data = agent.affect.to_dict(speaker=agent.speaker.name)  # só os sinais de quem está falando
            data["speaker"] = {"name": agent.speaker.name, "gender": agent.speaker.gender}
            data["description"] = agent.affect.describe(agent.affect.state(speaker=agent.speaker.name), agent.speaker.name, agent.speaker.gender)
            data["context_block"] = agent.affect.context_block(agent.speaker.name, agent.speaker.gender)
            return data

    @app.post("/api/affect/reset")
    def affect_reset() -> dict:
        agent.affect.reset()
        bus.publish("affect", {"state": agent.affect.state().to_dict(), "description": "", "guidance": ""})
        return {"ok": True}

    @app.post("/api/affect/text")
    def affect_text(body: dict = Body(...)) -> dict:
        """Testa o modelo de texto com uma frase (sem conversar com o robô)."""
        from brain.affect import analyze_text

        return analyze_text(str(body.get("text", ""))).to_dict()

    # ---------------------------------------------------------------- eventos
    @app.get("/api/events")
    async def events(request: Request, since: int = 0) -> StreamingResponse:
        async def gen():
            async for chunk in bus.stream(since=since):
                if await request.is_disconnected():
                    break
                yield chunk

        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"})

    @app.exception_handler(Exception)
    async def _errors(request: Request, exc: Exception) -> JSONResponse:  # noqa: ARG001
        return JSONResponse(status_code=500, content={"detail": f"{type(exc).__name__}: {exc}"})

    app.mount("/static", FreshStatic(directory=str(STATIC)), name="static")
    return app


def _resolve(agent: Agent, ref) -> Entity | None:
    if ref in (None, ""):
        return None
    if isinstance(ref, int) or (isinstance(ref, str) and ref.isdigit()):
        return agent.store.get_entity(int(ref))
    return agent.kb.resolve_person(str(ref), speaker=agent.owner)


def profile_effects(agent: Agent, profile: Profile | None = None) -> dict:
    """Mostra o efeito concreto do perfil: trecho do prompt, regras de estilo, limiar do roteador, voz."""
    import numpy as np

    from brain.core.persona import system_prompt

    prof = profile or agent.profile
    prompt = system_prompt(agent.s.robot_name, agent.s.owner_name, "", profile=prof)
    samples = {}
    for label, text in (("mundo", "Quais são as notícias de hoje sobre a cotação do dólar?"),
                        ("pessoal", "Lembra o que meu pai gosta de fazer no domingo?"),
                        ("complexo", "Me explique em detalhes como funciona a fotossíntese e faça uma analogia")):
        # com roteador treinado usa o embedding real; sem ele, um vetor vazio cai na heurística
        emb = agent.embedder.embed([text], kind="query")[0] if agent.router.loaded else np.zeros(1, dtype=np.float32)
        d = agent.router.decide(text, emb, mem_top=0.8 if label == "pessoal" else 0.1, mem_hits=3 if label == "pessoal" else 0,
                                entities=1 if label == "pessoal" else 0, cloud_available=True, intelligence=prof.intelligence)
        samples[label] = {"route": d.route, "probs": {k: round(v, 2) for k, v in d.probs.items()}, "text": text}
    return {
        "persona": prof.persona_sentence(agent.s.robot_name, agent.s.owner_name), "style_rules": prof.style_rules(agent.s.owner_name),
        "voice_style": prof.voice_style(), "prompt_excerpt": prompt[:900], "sentence_budget": prof.sentence_budget(),
        "cloud_bias": round(prof.cloud_bias, 2), "allows_cloud": prof.allows_cloud, "intelligence_label": prof.intelligence_label,
        "router_samples": samples, "local_voice": prof.local_voice, "local_rate": prof.local_rate,
    }


# ----------------------------------------------------------------------------- standalone
def main(argv: list[str] | None = None) -> None:
    import uvicorn

    from brain.cli import build_fake_agent

    ap = argparse.ArgumentParser(prog="robo-painel", description="painel web do robô (sem câmera/voz)")
    ap.add_argument("--fake", action="store_true", help="cérebro falso (sem Ollama)")
    ap.add_argument("--host", default=None)
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--db", default=None)
    ap.add_argument("--session", default=None)
    ap.add_argument("--abrir", action="store_true", help="abre no navegador")
    args = ap.parse_args(argv)
    overrides = {"db_path": args.db} if args.db else {}
    s = load_settings(**overrides)
    agent = build_fake_agent(s, args.session) if args.fake else build_agent(s, session_id=args.session)
    host, port = args.host or s.web_host, args.port or s.web_port
    from brain.core.scheduler import BrainLoop

    agent.attach_loop(BrainLoop(workers=2)).start()
    app = create_app(agent)
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=port, log_level="warning"))
    restart: dict = {}
    if agent.selfcode is not None:  # sem voz aqui: os avisos do pipeline de código vão para o painel (e o terminal)
        bus: EventBus = app.state.bus

        def _announce(text: str) -> None:
            print(f"{s.robot_name}: {text}")
            bus.publish("selfcode", {"kind": "fala", "text": text})

        def _restart(reason: str) -> None:
            restart["reason"] = reason
            print(f"reiniciando para aplicar: {reason}")
            server.should_exit = True

        agent.selfcode.announce = _announce
        agent.selfcode.restart_handler = _restart
    agent.start_background()  # auto-evolução em background + confirma uma mudança de código recém-aplicada
    url = f"http://{host}:{port}"
    print(f"{s.robot_name} · painel em {url}  (Ctrl+C para sair)")
    if args.abrir:
        import webbrowser

        webbrowser.open(url)
    try:
        server.run()
    finally:
        agent.stop_background()
        if agent.loop is not None:
            agent.loop.stop(drain=False, timeout=2.0)
    if restart:
        from brain.selfcode.service import exit_for_restart

        exit_for_restart("brain.web.app", [a for a in sys.argv[1:] if a != "--abrir"])


if __name__ == "__main__":
    main(sys.argv[1:])
