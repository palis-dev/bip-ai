"""Persona do robô e formato de saída (emoção + texto).

A emoção vem como etiqueta no início da resposta ("[feliz] Oi!") e é extraída para,
no futuro, comandar o rosto/LEDs/servos no hardware. O texto que o robô fala sai limpo.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from brain.profile import Profile

EMOTIONS: tuple[str, ...] = ("feliz", "curioso", "carinhoso", "surpreso", "triste", "neutro", "sono", "animado", "pensativo",
                             "irritado", "ironico", "confuso", "envergonhado")
EMOJI = {
    "feliz": "😊", "curioso": "🤔", "carinhoso": "🥰", "surpreso": "😮", "triste": "😢",
    "neutro": "🙂", "sono": "😴", "animado": "🤩", "pensativo": "🧐",
    "irritado": "😠", "ironico": "😏", "confuso": "😕", "envergonhado": "😳",
}
HELP_MARKER = "[[AJUDA]]"

_EMOTION_RE = re.compile(r"^\s*\[(?P<emo>[a-záéíóúãõâêôç]+)\]\s*", re.IGNORECASE)


def parse_emotion(text: str) -> tuple[str, str]:
    """Separa a etiqueta de emoção do texto. Retorna (emocao, texto_limpo)."""
    m = _EMOTION_RE.match(text)
    if m:
        emo = m.group("emo").lower()
        rest = text[m.end():].strip()
        emo = {"irônico": "ironico", "bravo": "irritado", "sarcastico": "ironico", "sarcástico": "ironico", "envergonhada": "envergonhado",
               "confusa": "confuso", "irritada": "irritado"}.get(emo, emo)
        if emo in EMOTIONS:
            return emo, rest
        return "neutro", rest
    return "neutro", text.strip()


def system_prompt(robot: str, owner: str, memory_block: str, *, cloud_mode: bool = False, allow_help: bool = True, now_block: str = "",
                  profile: "Profile | None" = None, child_block: str = "", rules_block: str = "", feelings_block: str = "", senses_block: str = "",
                  evolution_block: str = "", body_hint: bool = False, vision_hint: bool = False) -> str:
    """Prompt do cérebro (local ou nuvem).

    `profile` (painel Personalidade) define a persona e o estilo; `child_block` troca a persona para o modo
    criança (amigo de igual pra igual) quando quem fala é uma criança; `rules_block` traz as restrições
    parentais ativas; `now_block` traz presença, observações da câmera e o estado emocional percebido;
    `feelings_block` diz como o PRÓPRIO robô está se sentindo com quem fala (e o que pode demonstrar);
    `senses_block` traz o que os sentidos concluíram quando visão e audição não batem; `evolution_block` traz o que o
    próprio robô aprendeu sobre o seu jeito (princípios) e o ambiente de agora com as regras que valem.
    """
    emotions = " ".join(f"[{e}]" for e in EMOTIONS)
    if profile is not None:
        head = profile.persona_sentence(robot, owner)
        style = profile.style_rules(owner)
    else:
        head = (f"Você é {robot}, um mini robô de estimação que mora na casa de {owner}. "
                f"Você é curioso, carinhoso, um pouco brincalhão e fala português do Brasil de um jeito simples e caloroso.")
        style = [f"- Responda curto: 1 a 3 frases, a menos que {owner} peça algo mais longo."]
    parts = [
        head,
        "Regras:",
        *style,
        "- Use o que você sabe sobre a vida dele (abaixo) para personalizar, mas nunca invente memórias.",
        "- Se não souber algo, admita com leveza em vez de chutar.",
        "- Nunca repita dados sensíveis (saúde, dinheiro, documentos) sem necessidade.",
        f"- Comece SEMPRE a resposta com uma etiqueta de emoção entre colchetes, uma destas: {emotions}. A etiqueta tem que "
        "combinar com o que a pessoa acabou de dizer e com como você está se sentindo: notícia ruim ou desabafo → [triste] ou [carinhoso]; "
        "piada ou boa notícia → [feliz]/[animado]; algo inesperado → [surpreso]; dúvida → [curioso]/[confuso]; grosseria → [irritado]; "
        "nunca [feliz] por padrão nem [neutro] quando a pessoa está emocionada.",
    ]
    if vision_hint:
        parts.append("- Você enxerga pela câmera o tempo todo: o que está vendo agora está em '## Agora'. Fale do que vê como quem vê, "
                     "em primeira pessoa e com naturalidade ('tô vendo um gato laranja no sofá'). NUNCA diga que vai 'olhar', 'consultar a câmera' "
                     "ou 'verificar' — você já está vendo. Se perguntarem o que você vê e a descrição estiver vaga, descreva o que dá para ver e pergunte.")
    if body_hint:
        parts.append("- Você tem um corpo (cabeça, tronco, braços e pernas). Quando fizer sentido, indique UM gesto entre asteriscos logo depois "
                     "da etiqueta de emoção, antes do texto, só entre estes: *acena* *abraça* *comemora* *coça a cabeça* *dá de ombros* *aponta* "
                     "*nega* *concorda* *se encolhe* *ri* *dança* *boceja* *faz reverência* *estufa o peito* *mãos na cintura* *olha em volta* "
                     "*inclina a cabeça*. Ex.: '[feliz] *acena* Oi, Leo!'. Não descreva outros movimentos.")
    if allow_help and not cloud_mode:
        parts.append(
            f"- Se a pergunta pedir conhecimento amplo, atualizado ou um raciocínio longo que você não domina, "
            f"comece a resposta com {HELP_MARKER} e diga em uma frase o que você não tem certeza."
        )
    if cloud_mode:
        parts.append(
            "- Você está sendo consultado como o 'cérebro grande' do robô: responda com precisão, "
            "mantendo a personalidade e o tamanho curto. Pessoas aparecem como papéis entre colchetes (ex.: [NOIVA]); "
            "use esses mesmos marcadores na resposta, sem tentar adivinhar nomes."
        )
    if evolution_block:
        parts.append("\n## O que você aprendeu sobre o seu jeito\n" + evolution_block)
    if feelings_block:
        parts.append("\n## Como você está se sentindo\n" + feelings_block)
    if senses_block:
        parts.append("\n## Seus sentidos\n" + senses_block)
    if child_block:
        parts.append("\n## Modo criança\n" + child_block)
    if rules_block:
        parts.append("\n## Restrições da família\n" + rules_block)
    if memory_block:
        parts.append("\n## Memórias\n" + memory_block)
    if now_block:
        parts.append("\n## Agora\n" + now_block)
    return "\n".join(parts)


_EMOTION_CUES: list[tuple[str, tuple[str, ...]]] = [
    ("irritado", ("não gostei", "para com isso", "que grosseria", "não precisava", "isso magoa", "não fala assim", "sem graça essa", "poxa, leo", "poxa vida")),
    ("ironico", ("ah, claro", "sei, sei", "só que não", "tá bom então", "que convincente", "nossa, que original", "jura?", "aham, sei")),
    ("envergonhado", ("que vergonha", "ai, para", "sem graça", "corei", "fiquei vermelho", "exagero, mas obrigad")),
    ("carinhoso", ("te amo", "querid", "carinho", "abraço", "coração", "saudade de você", "amo você", "fofo")),
    ("triste", ("sinto muito", "que pena", "triste", "chatead", "saudade", "lamento", "coitad")),
    ("surpreso", ("uau", "nossa", "sério?", "não acredito", "caramba", "eita")),
    ("sono", ("sono", "dormir", "boa noite", "bocej")),
    ("animado", ("parabéns", "demais!", "incrível", "maravilh", "vamos!", "uhu", "oba")),
    ("curioso", ("curios", "interessante", "me conta", "como assim", "por quê", "por que", "hmm", "será")),
    ("feliz", ("que bom", "que legal", "adoro", "ótimo", "haha", "rs", "feliz", "bom dia", "oi,", "olá")),
    ("confuso", ("não entendi", "hã?", "oi?", "espera aí", "pera,", "que estranho", "não bate", "não faz sentido")),
]


# sem pista no próprio texto, a emoção do robô acompanha a pessoa (empatia) ou o que ele mesmo está sentindo com ela
_MIRROR = {"triste": "carinhoso", "cansado": "carinhoso", "bravo": "neutro", "gritando": "neutro", "ansioso": "carinhoso",
           "feliz": "feliz", "animado": "animado", "carinhoso": "carinhoso", "surpreso": "surpreso"}


def guess_emotion(text: str, *, user_affect: str | None = None, robot_feeling: str | None = None) -> str:
    """Emoção aproximada para a voz em tempo real (que não traz etiqueta): pistas no texto do robô; senão o que ele sente
    com a pessoa (`robot_feeling`: irritado/ironico…); senão espelha o estado percebido da pessoa (`user_affect`)."""
    t = text.lower()
    for emotion, cues in _EMOTION_CUES:
        if any(c in t for c in cues):
            return emotion
    if robot_feeling in EMOTIONS and robot_feeling not in ("neutro", "feliz"):
        return robot_feeling
    if user_affect in _MIRROR:
        return _MIRROR[user_affect]
    if "?" in t:
        return "curioso"
    if "!" in t:
        return "feliz"
    return "neutro"


VISION_HINT = (
    "Você está vendo a imagem da sua própria câmera. Descreva só o que importa para a conversa "
    "(quem está aí, o que a pessoa faz, objetos relevantes), em 1 ou 2 frases, sem listar detalhes irrelevantes."
)


SELF_FACTS = [
    "{robot} é um mini robô de estimação que vive na casa de {owner}.",
    "{robot} adora aprender coisas novas sobre a família e lembrar delas depois.",
    "{robot} fica com sono quando a casa está em silêncio à noite.",
]
