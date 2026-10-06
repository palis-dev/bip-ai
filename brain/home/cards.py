"""Cartão "me conheça": cada pessoa da casa escolhe o que o Bip sabe sobre ela.

Consentimento no centro: só a própria pessoa (reconhecida pela câmera do aparelho, ou dona dele) edita o seu cartão. Ela
escreve uma mini-bio, cola os próprios links (Instagram, LinkedIn, site…) e, se quiser, pede para o Bip ler esses perfis
PÚBLICOS para lembrar de algumas coisas. Nada é raspado de ninguém automaticamente, nada entra por nome de terceiros, e a
pessoa vê tudo que ficou guardado e apaga quando quiser.

O que a pessoa compartilha vira fato na memória do Bip (sobre ela), marcado como vindo do cartão — então apagar o cartão
apaga exatamente esses fatos, sem tocar no resto do que o Bip aprendeu conversando.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from pathlib import Path

LINK_KINDS = {"instagram", "tiktok", "linkedin", "site", "youtube", "twitter", "x", "github", "outro"}
MAX_LINKS = 10
MAX_BIO = 600
CARD_SOURCE = "cartao"  # marca os fatos vindos do cartão (para apagar em bloco)


def _host(url: str) -> str:
    from urllib.parse import urlsplit

    h = (urlsplit(url).hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def guess_kind(url: str) -> str:
    h = _host(url)
    for k in ("instagram", "tiktok", "linkedin", "youtube", "github"):
        if k in h:
            return k
    if "twitter" in h or h == "x.com":
        return "x"
    return "site" if h else "outro"


class ProfileCards:
    def __init__(self, path: Path, agent) -> None:
        self.path = Path(path)
        self.agent = agent
        self._lock = threading.Lock()
        self.cards: dict[str, dict] = {}
        try:
            self.cards = json.loads(self.path.read_text(encoding="utf-8")).get("cards", {})
        except (OSError, ValueError):
            self.cards = {}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"cards": self.cards}, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    # ------------------------------------------------------------------ leitura
    def raw(self, entity_id: int) -> dict:
        return self.cards.get(str(entity_id)) or {"bio": "", "links": [], "learned": [], "fact_ids": [], "updated": None}

    def public(self, entity_id: int, name: str | None = None) -> dict:
        c = self.raw(entity_id)
        return {"entity_id": entity_id, "name": name, "bio": c.get("bio", ""), "links": c.get("links", []),
                "learned": [{"text": x["text"], "url": x.get("url")} for x in c.get("learned", [])], "updated": c.get("updated")}

    def all(self) -> list[dict]:
        out = []
        for k in self.cards:
            ent = self.agent.store.get_entity(int(k))
            out.append(self.public(int(k), ent.name if ent else None))
        return sorted(out, key=lambda c: -(c["updated"] or 0))

    # ------------------------------------------------------------------ escrita
    @staticmethod
    def clean_links(links) -> list[dict]:
        out, seen = [], set()
        for item in (links or [])[:MAX_LINKS * 2]:
            url = (item.get("url") if isinstance(item, dict) else str(item or "")).strip()
            if not url:
                continue
            if not url.startswith(("http://", "https://")):
                url = "https://" + url.lstrip("/")
            if url in seen or len(url) > 400:
                continue
            seen.add(url)
            kind = (item.get("tipo") if isinstance(item, dict) else "") or guess_kind(url)
            out.append({"tipo": kind if kind in LINK_KINDS else "site", "url": url})
            if len(out) >= MAX_LINKS:
                break
        return out

    def set_card(self, entity, *, bio: str | None = None, links=None) -> dict:
        if entity is None or entity.id is None:
            raise ValueError("sem pessoa")
        with self._lock:
            c = dict(self.raw(entity.id))
            if bio is not None:
                c["bio"] = " ".join(str(bio).split())[:MAX_BIO]
            if links is not None:
                c["links"] = self.clean_links(links)
            c.setdefault("learned", [])
            c["updated"] = time.time()
            self.cards[str(entity.id)] = c
            self._sync_facts(entity, c)
            self._save()
        return self.public(entity.id, entity.name)

    def learn(self, entity, read: Callable[[str], dict | None]) -> dict:
        """Lê os perfis PÚBLICOS que a própria pessoa colou e guarda um resumo curto de cada um. `read(url)` devolve
        {'title','description'} ou None/erro para links que bloqueiam robôs (ex.: Instagram/LinkedIn) — esses são pulados."""
        if entity is None or entity.id is None:
            raise ValueError("sem pessoa")
        c = dict(self.raw(entity.id))
        learned: list[dict] = []
        skipped: list[str] = []
        for link in c.get("links", []):
            url = link["url"]
            try:
                page = read(url)
            except Exception:  # noqa: BLE001 - um link que falha não derruba os outros
                page = None
            desc = ((page or {}).get("description") or (page or {}).get("title") or "").strip() if page else ""
            if not desc:
                skipped.append(link["tipo"])
                continue
            learned.append({"text": f"{link['tipo']}: {' '.join(desc.split())[:280]}", "url": url})
        with self._lock:
            c["learned"] = learned
            c["updated"] = time.time()
            self.cards[str(entity.id)] = c
            self._sync_facts(entity, c)
            self._save()
        return {"card": self.public(entity.id, entity.name), "lidos": len(learned), "pulados": sorted(set(skipped))}

    def forget(self, entity_id: int) -> bool:
        with self._lock:
            c = self.cards.pop(str(entity_id), None)
            if c is None:
                return False
            for fid in c.get("fact_ids", []):
                try:
                    self.agent.store.delete_fact(int(fid))
                except Exception:  # noqa: BLE001
                    pass
            self._save()
        return True

    # ------------------------------------------------------------------ fatos na memória (apagáveis em bloco)
    def _sync_facts(self, entity, card: dict) -> None:
        """Reescreve os fatos vindos do cartão: apaga os antigos (ids guardados) e grava os atuais. Com o cadeado do agente."""
        for fid in card.get("fact_ids", []):
            try:
                self.agent.store.delete_fact(int(fid))
            except Exception:  # noqa: BLE001
                pass
        ids: list[int] = []
        items = []
        if card.get("bio"):
            items.append(card["bio"])
        items += [x["text"] for x in card.get("learned", [])]
        kb = self.agent.kb
        for text in items:
            try:
                with self.agent.lock:
                    res = kb.add_fact(entity, text, importance=4, kind="fato")
                fact = getattr(res, "fact", None)
                if fact is not None and getattr(fact, "id", None) is not None:
                    ids.append(int(fact.id))
            except Exception:  # noqa: BLE001 - o cartão nunca derruba a conversa
                continue
        card["fact_ids"] = ids
