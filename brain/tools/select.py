"""Quais ferramentas mandar ao modelo local num turno de texto.

A descrição das 16 ferramentas tem ~2.400 tokens, e o Qwen no M1 lê o prompt a ~80 tokens/s: mandar tudo em todo
turno custava ~30 s até num "oi". Aqui a fala (e a anterior, para o "e amanhã?" depois de "vai chover?") escolhe só as
ferramentas que ela pede; sem nenhuma pista, o turno vai sem ferramentas. A nuvem lê rápido e continua recebendo todas,
e o `[[AJUDA]]` do modelo local escala para ela quando ele não dá conta.

`wants_tools` decide se o turno de texto vai para a nuvem: o Qwen pequeno do M1 conversa bem, mas se perde em
ferramentas com muitos campos (diz "vou te lembrar" e não marca o lembrete).
"""

from __future__ import annotations

import re
import unicodedata


def _norm(text: str) -> str:
    t = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def _rx(*words: str) -> re.Pattern:
    return re.compile(r"\b(?:" + "|".join(words) + r")", re.I)


# pistas por ferramenta (texto sem acento, minúsculo); o prefixo casa com o começo da palavra
CUES: dict[str, re.Pattern] = {
    "pesquisar": _rx("pesquis", "procur", "busca", "google", "internet", "na web", "quem (?:e|foi|era|ganhou|venceu|inventou|descobriu)",
                     "o que (?:e|foi|significa|aconteceu)", "quanto (?:custa|vale|tempo)", "preco", "quando (?:e|foi|sai|vai)",
                     "onde (?:fica|e|foi)", "ultim", "recente", "lancament", "resultado", "placar", "jogo d", "campeonato",
                     "eleica", "presidente", "verdade que", "voce sabe"),
    "abrir_pagina": _rx("https?://", "www\\.", "link", "site", "pagina", "artigo", "abre (?:o|a|esse|essa)"),
    "noticias": _rx("noticia", "manchete", "jornal", "aconteceu hoje", "novidade"),
    "clima": _rx("tempo (?:hoje|amanha|agora|la fora|em|no|na)", "clima", "chuv", "chove", "sol ", "frio", "calor", "temperatura",
                 "previsao", "graus", "guarda.?chuva", "nublad", "garoa"),
    "cotacao": _rx("dolar", "euro", "bitcoin", "cripto", "cotaca", "cambio", "moeda", "libra", "ethereum"),
    "wikipedia": _rx("wikip", "verbete", "quem (?:e|foi|era)", "o que (?:e|foi|significa)", "historia d", "me (?:fala|conta) sobre"),
    "buscar_imagens": _rx("foto", "imagem", "imagens", "figura", "como (?:e|era) (?:um|uma|o|a)"),
    "calcular": _rx(r"\d+\s*[-+*/x×÷^%]\s*\d", "quanto (?:e|da|fica) \\d", "porcent", "\\d+ ?%", "vezes", "dividido", "raiz",
                    "media d", "juros", "metade d", "dobro d"),
    "agora": _rx("hora", "que dia", "dia e hoje", "data", "faltam", "quantos dias", "semana que vem", "mes que vem", "ano que vem"),
    "lembrete": _rx("lembr", "timer", "temporizador", "alarme", "despert", "daqui a", "em \\d+ ?(?:min|seg|hora)", "as \\d+ ?h"),
    "lembretes": _rx("lembrete", "timer", "alarme", "cancela"),
    "lista": _rx("lista", "compras", "mercado", "anota", "adiciona", "tarefa", "coloca n", "tira d", "risca"),
    "avisar": _rx("avisa", "recado", "diz pr", "fala pr", "conta pr", "manda (?:um )?recado", "chama (?:o|a)"),
    "mostrar": _rx("mostra", "na tela", "receita", "passo a passo", "cartao", "exibe", "me ve "),
    "gerar_imagem": _rx("desenh", "cria(?:r)? (?:uma |um )?(?:imagem|ilustra|figura)", "gera(?:r)? (?:uma |um )?(?:imagem|ilustra)",
                        "ilustra", "pinta"),
    "mostrar_visao": _rx("na (?:sua|tua) frente", "o que (?:voce|vc|tu|ce) (?:ta|esta|tas) (?:vendo|enxergando)", "mostra o que (?:voce|vc|tu|ce)",
                         "(?:voce|vc|ce) (?:ta|esta) (?:me )?vendo"),
    "atividades": _rx("atividade", "(?:ainda|ja) (?:esta |ta )?(?:procurando|achou)", "para de procurar", "pode parar", "o que (?:voce|vc|ce) (?:ta|esta) fazendo"),
    "malha": _rx("malha", "meshtastic", "lora", "pelo radio", "no radio", "radioamador", "\\bnos?\\b (?:da|na) (?:malha|rede)", "repetidora"),
    "radar": _rx("radar", "tem (?:alguem|gente) (?:n[ao]s?|em|la|aqui|ai)\\b", "alguem (?:em casa|se mexendo|andando)", "sinal do wi-?fi"),
    "camera": _rx("camera"),  # só a palavra: "quintal"/"portão" levariam à nuvem conversas que nada têm com as câmeras
    # vigias das câmeras: "fique de olho", "vigia a sala", "quais gatos usaram a caixa?", "o que você já viu pelas câmeras?"
    "vigia": _rx("vigi", "(?:fi(?:que|ca|car)|de) olho", "monitor", "relatorio", "memoriz", "usaram", "usou a caixa",
                 "(?:ja )?viu pelas? camera", "quem (?:passou|entrou|apareceu)", "tod[ao]s? (?:as |os )?(?:noite|manha|tarde|madrugada|dia)",
                 "a noite (?:toda|inteira)", "qualquer movimento", "quando (?:tiver|houver) movimento"),
    "arquivos": _rx("arquivo", "caderno", "anotaca", "escrev", "salva", "pasta", "documento", "\\.txt", "\\.md"),
    "mapa_casa": _rx("planta", "mapa da casa", "comodo", "onde (?:fica|esta|estao|ficam|guard|deix)", "em que (?:comodo|quarto|lugar)",
                     "quantos (?:comodos|quartos|banheiros)", "metros quadrados", "tamanho d[ao] (?:sala|quarto|cozinha|casa|banheiro)"),
}
# ferramentas que andam juntas (ler o resultado da busca; mostrar a receita que achou)
COMPANIONS: dict[str, tuple[str, ...]] = {
    "pesquisar": ("abrir_pagina",), "buscar_imagens": ("mostrar",), "lembrete": ("lembretes",), "noticias": ("abrir_pagina",),
}


def pick_tools(*texts: str) -> set[str]:
    """Nomes das ferramentas que as falas pedem (vazio = turno sem ferramentas)."""
    text = _norm(" \n ".join(t for t in texts if t))
    out = {name for name, rx in CUES.items() if rx.search(text)}
    for name in list(out):
        out.update(COMPANIONS.get(name, ()))
    return out


_CONTINUATION = re.compile(r"^(?:e|mas|e se|e pra|e para|e no|e na|e em)\b", re.I)


def wants_tools(text: str, previous: str | None = None) -> set[str]:
    """Ferramentas que esta fala pede. A fala anterior só conta numa continuação curta ("e amanhã?", "e no Rio?")."""
    t = (text or "").strip()
    cont = previous and (_CONTINUATION.match(_norm(t)) or (len(t.split()) <= 4 and t.endswith("?")))
    return pick_tools(previous, t) if cont else pick_tools(t)
