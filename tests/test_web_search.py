from __future__ import annotations

import asyncio

import httpx
import pytest

from brain.guard.privacy import public_search_query
from brain.sim.web_search import search_web


def test_consulta_publica_recusa_dados_pessoais():
    names = ["Leo", "Larissa", "Lari"]
    assert public_search_query("notícias astronomia 2026", names) == "notícias astronomia 2026"
    for query in ("notícias Lari", "minha mãe", "leo@exemplo.com", "CPF 123.456.789-09",
                  "senha do wifi", "http://localhost/segredo", "notícias\nsegredo"):
        assert public_search_query(query, names) is None


def test_busca_limita_resultados_e_nao_abre_fontes():
    calls = []
    xml = b'''<rss><channel>
    <item><title>Noticia A</title><link>https://exemplo.org/a</link><description>&lt;b&gt;Trecho A&lt;/b&gt;</description></item>
    <item><title>Link local</title><link>https://localhost/privado</link><description>Nao mostrar</description></item>
    <item><title>Noticia B</title><link>https://exemplo.org/b</link><description>Trecho B</description></item>
    </channel></rss>'''

    def respond(request):
        calls.append(request)
        assert request.url.host == "www.bing.com"
        assert request.url.params["q"] == "notícias astronomia"
        return httpx.Response(200, content=xml)

    result = asyncio.run(search_web("notícias astronomia", timeout_s=1, max_results=1,
                                    transport=httpx.MockTransport(respond)))
    assert "Trecho A" in result and "https://exemplo.org/a" in result
    assert "Trecho B" not in result and "Nao mostrar" not in result
    assert len(calls) == 1


def test_busca_recusa_redirect_e_xml_perigoso():
    for response in (httpx.Response(302, headers={"Location": "https://localhost/"}),
                     httpx.Response(200, text='<!DOCTYPE rss [<!ENTITY x "teste">]><rss/>')):
        with pytest.raises(ValueError):
            asyncio.run(search_web("consulta", timeout_s=1, max_results=2,
                                   transport=httpx.MockTransport(lambda request: response)))


def test_busca_tem_prazo_total():
    async def slow(request):
        await asyncio.sleep(1)
        return httpx.Response(200, text="<rss/>")

    with pytest.raises(TimeoutError):
        asyncio.run(search_web("consulta", timeout_s=0.01, max_results=1,
                               transport=httpx.MockTransport(slow)))
