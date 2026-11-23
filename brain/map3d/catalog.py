"""O catálogo da Casa 3D: os móveis e objetos que o Bip sabe modelar, os tipos de cômodo e os materiais de piso.

É a fonte única das duas pontas: o modelo de visão recebe esta lista no prompt (para escolher o `tipo` de cada móvel) e o
visualizador (`web/static/casa3d/furniture/`) tem um construtor 3D para cada chave daqui — o teste `test_casa3d_js.py` confere
que nenhuma ficou sem construtor. O que o modelo chamar de outro jeito ("sofá retrátil", "rack com painel") cai no tipo
mais próximo por `resolve_type`; o que não parecer com nada vira `objeto` (uma caixa com o nome escrito).

Medidas em metros: `w` largura (ao longo da parede), `d` profundidade (para dentro do cômodo), `h` altura.
`mount`: piso | parede (preso na parede, `y` = altura do pé) | teto | sobre (fica em cima de outro móvel).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class Kind:
    key: str
    label: str
    cat: str
    w: float
    d: float
    h: float
    mount: str = "piso"
    y: float = 0.0
    solid: bool = True  # ocupa lugar no chão (entra no desencaixe de móveis e na colisão do modo caminhar)
    aliases: tuple[str, ...] = ()


CATEGORIES = {
    "estar": "Sala e estar",
    "jantar": "Jantar e cozinha",
    "quarto": "Quarto e escritório",
    "banho": "Banheiro",
    "servico": "Lavanderia e serviço",
    "externo": "Área externa e garagem",
    "decor": "Decoração e luz",
    "geral": "Geral",
}


def _k(key: str, label: str, cat: str, w: float, d: float, h: float, *aliases: str, mount: str = "piso", y: float = 0.0,
       solid: bool = True) -> Kind:
    return Kind(key, label, cat, w, d, h, mount, y, solid, tuple(aliases))


_KINDS = [
    # --- sala e estar
    _k("sofa", "Sofá", "estar", 2.0, 0.92, 0.85, "sofa retratil", "sofa cama", "estofado", "sofa de dois lugares", "sofa de tres lugares", "namoradeira"),
    _k("sofa_canto", "Sofá de canto", "estar", 2.6, 1.7, 0.85, "sofa em l", "sofa de canto", "sofa com chaise", "chaise"),
    _k("poltrona", "Poltrona", "estar", 0.85, 0.85, 0.9, "cadeira de balanco", "poltrona reclinavel", "cadeira do papai"),
    _k("puff", "Pufe", "estar", 0.5, 0.5, 0.42, "pufe", "pouf", "banquinho estofado"),
    _k("mesa_centro", "Mesa de centro", "estar", 1.0, 0.6, 0.4, "mesinha de centro", "mesa de centro"),
    _k("mesa_lateral", "Mesa lateral", "estar", 0.5, 0.5, 0.55, "mesa de canto", "mesinha lateral", "mesa de apoio"),
    _k("rack", "Rack da TV", "estar", 1.8, 0.42, 0.5, "rack", "movel da tv", "bancada da tv", "rack com painel", "painel da tv", "home"),
    _k("tv", "TV", "estar", 1.2, 0.08, 0.7, "televisao", "televisor", "smart tv", "tela", mount="sobre", y=1.05, solid=False),
    _k("estante", "Estante", "estar", 1.0, 0.35, 1.9, "estante de livros", "livreiro", "prateleiras", "cristaleira", "nicho"),
    _k("aparador", "Aparador", "estar", 1.4, 0.42, 0.8, "buffet", "bufe", "balcao aparador", "console"),
    _k("lareira", "Lareira", "estar", 1.2, 0.4, 1.1),
    _k("piano", "Piano", "estar", 1.5, 0.6, 1.1, "teclado", "piano digital"),
    _k("aquario", "Aquário", "estar", 0.8, 0.35, 1.2),
    _k("caixa_som", "Caixa de som", "estar", 0.28, 0.28, 0.9, "som", "home theater", "soundbar", "aparelho de som"),
    # --- jantar e cozinha
    _k("mesa_jantar", "Mesa de jantar", "jantar", 1.6, 0.9, 0.76, "mesa de jantar", "mesa da cozinha", "mesa com cadeiras", "mesa"),
    _k("mesa_redonda", "Mesa redonda", "jantar", 1.1, 1.1, 0.76, "mesa redonda"),
    _k("cadeira", "Cadeira", "jantar", 0.45, 0.48, 0.9, "cadeira de jantar", "cadeira de plastico"),
    _k("banqueta", "Banqueta", "jantar", 0.38, 0.38, 0.75, "banco alto", "banqueta alta", "banquinho"),
    _k("bancada", "Bancada", "jantar", 1.8, 0.6, 0.9, "balcao", "bancada de granito", "bancada americana", "balcao americano", "armario de cozinha"),
    _k("ilha", "Ilha", "jantar", 1.6, 0.9, 0.9, "ilha de cozinha", "ilha gourmet"),
    _k("pia_cozinha", "Pia da cozinha", "jantar", 1.4, 0.6, 0.9, "pia", "pia de cozinha", "cuba", "pia com gabinete"),
    _k("fogao", "Fogão", "jantar", 0.6, 0.62, 0.9, "fogao", "fogao de piso", "fogao 4 bocas", "fogao 5 bocas", "fogao 6 bocas"),
    _k("cooktop", "Cooktop", "jantar", 0.7, 0.6, 0.9, "cooktop", "fogao de embutir", "fogao cooktop"),
    _k("forno", "Torre de forno", "jantar", 0.6, 0.6, 2.1, "forno", "forno eletrico", "forno de embutir", "torre quente"),
    _k("microondas", "Micro-ondas", "jantar", 0.5, 0.38, 0.3, "microondas", "micro ondas", "forninho", "air fryer", "airfryer", mount="sobre", y=0.9, solid=False),
    _k("geladeira", "Geladeira", "jantar", 0.7, 0.72, 1.8, "refrigerador", "geladeira duplex", "geladeira inox", "frigobar", "adega"),
    _k("freezer", "Freezer", "jantar", 1.0, 0.65, 0.9, "freezer horizontal", "congelador"),
    _k("coifa", "Coifa", "jantar", 0.6, 0.5, 0.6, "depurador", "exaustor", mount="parede", y=1.6, solid=False),
    _k("armario_alto", "Armário aéreo", "jantar", 1.2, 0.35, 0.7, "armario aereo", "armario suspenso", "armario de parede", "armarios de cima", mount="parede", y=1.5, solid=False),
    _k("armario_baixo", "Armário baixo", "jantar", 1.2, 0.55, 0.9, "armario baixo", "gabinete", "balcao de cozinha", "armarios de baixo"),
    _k("armario", "Armário", "jantar", 0.8, 0.5, 2.1, "paneleiro", "armario alto", "despensa", "armario multiuso", "sapateira"),
    _k("lava_loucas", "Lava-louças", "jantar", 0.6, 0.6, 0.85, "lava loucas", "lavadora de loucas"),
    _k("bebedouro", "Bebedouro", "jantar", 0.32, 0.32, 1.0, "filtro", "purificador", "gelagua", "galao de agua"),
    _k("lixeira", "Lixeira", "jantar", 0.3, 0.3, 0.5, "lixo", "cesto de lixo"),
    _k("eletro", "Eletrodoméstico", "jantar", 0.28, 0.25, 0.3, "cafeteira", "liquidificador", "torradeira", "batedeira", "sanduicheira", "panela eletrica",
       mount="sobre", y=0.9, solid=False),
    # --- quarto e escritório
    _k("cama_casal", "Cama de casal", "quarto", 1.6, 2.0, 0.55, "cama de casal", "cama box", "cama queen", "cama king", "cama"),
    _k("cama_solteiro", "Cama de solteiro", "quarto", 0.95, 1.95, 0.5, "cama de solteiro", "bicama", "cama infantil"),
    _k("beliche", "Beliche", "quarto", 0.95, 1.95, 1.65, "treliche"),
    _k("berco", "Berço", "quarto", 0.7, 1.3, 0.95, "berco", "mini berco", "cercadinho"),
    _k("criado_mudo", "Criado-mudo", "quarto", 0.45, 0.4, 0.55, "criado mudo", "mesa de cabeceira", "mesinha de cabeceira"),
    _k("guarda_roupa", "Guarda-roupa", "quarto", 1.8, 0.58, 2.2, "guarda roupa", "roupeiro", "armario embutido", "closet"),
    _k("comoda", "Cômoda", "quarto", 1.0, 0.45, 0.85, "comoda", "gaveteiro"),
    _k("penteadeira", "Penteadeira", "quarto", 1.0, 0.45, 0.75, "penteadeira", "camarim"),
    _k("escrivaninha", "Escrivaninha", "quarto", 1.2, 0.6, 0.75, "mesa de escritorio", "mesa de trabalho", "mesa de estudo", "mesa do computador", "bancada de trabalho"),
    _k("cadeira_escritorio", "Cadeira de escritório", "quarto", 0.6, 0.6, 1.05, "cadeira gamer", "cadeira giratoria", "cadeira de rodinha"),
    _k("computador", "Computador", "quarto", 0.6, 0.22, 0.45, "monitor", "pc", "desktop", "imac", mount="sobre", y=0.75, solid=False),
    _k("notebook", "Notebook", "quarto", 0.34, 0.24, 0.22, "laptop", "macbook", mount="sobre", y=0.75, solid=False),
    _k("impressora", "Impressora", "quarto", 0.42, 0.35, 0.2, mount="sobre", y=0.75, solid=False),
    _k("ar_condicionado", "Ar-condicionado", "quarto", 0.85, 0.2, 0.28, "ar condicionado", "split", "climatizador", mount="parede", y=2.1, solid=False),
    _k("cabideiro", "Arara", "quarto", 1.0, 0.45, 1.6, "arara", "cabideiro", "mancebo"),
    _k("bau", "Baú", "quarto", 0.9, 0.45, 0.45, "bau", "recamier", "banco bau"),
    _k("brinquedos", "Brinquedos", "quarto", 0.7, 0.45, 0.45, "caixa de brinquedos", "brinquedo", "cesto de brinquedos"),
    _k("prateleira", "Prateleira", "quarto", 0.9, 0.22, 0.04, "prateleira de parede", "nicho de parede", mount="parede", y=1.5, solid=False),
    # --- banheiro
    _k("vaso_sanitario", "Vaso sanitário", "banho", 0.38, 0.65, 0.75, "vaso sanitario", "privada", "bacia sanitaria", "sanitario"),
    _k("pia_banheiro", "Pia do banheiro", "banho", 0.8, 0.48, 0.85, "pia do banheiro", "lavatorio", "gabinete do banheiro", "cuba do banheiro", "bancada do banheiro"),
    _k("box", "Box do chuveiro", "banho", 0.9, 0.9, 1.9, "box", "box de vidro", "chuveiro", "ducha", "area do chuveiro"),
    _k("banheira", "Banheira", "banho", 1.6, 0.75, 0.55, "banheira", "hidromassagem", "ofuro"),
    _k("toalheiro", "Toalheiro", "banho", 0.6, 0.1, 0.12, "porta toalha", "toalha", mount="parede", y=1.3, solid=False),
    _k("cesto", "Cesto de roupa", "banho", 0.4, 0.4, 0.55, "cesto de roupas", "cesto"),
    # --- lavanderia e serviço
    _k("maquina_lavar", "Máquina de lavar", "servico", 0.6, 0.65, 0.95, "maquina de lavar", "lavadora", "lava e seca", "tanquinho"),
    _k("secadora", "Secadora", "servico", 0.6, 0.6, 0.85, "secadora de roupas"),
    _k("tanque", "Tanque", "servico", 0.6, 0.5, 0.85, "tanque de lavar roupa", "tanque de roupa"),
    _k("varal", "Varal", "servico", 1.4, 0.55, 0.95, "varal de chao", "varal de teto", "secador de roupa"),
    _k("tabua_passar", "Tábua de passar", "servico", 1.2, 0.38, 0.9, "tabua de passar", "mesa de passar"),
    _k("aquecedor", "Aquecedor", "servico", 0.4, 0.25, 0.65, "aquecedor a gas", "boiler", "quadro de luz", mount="parede", y=1.4, solid=False),
    _k("botijao", "Botijão de gás", "servico", 0.36, 0.36, 0.6, "botijao", "gas"),
    _k("prateleiras_aco", "Estante de aço", "servico", 0.9, 0.4, 1.8, "estante de aco", "estante de metal", "prateleira de ferramentas", "bancada de ferramentas"),
    _k("caixas", "Caixas", "servico", 0.9, 0.6, 0.8, "caixas", "caixa", "deposito", "bagunca", "tralha", "organizador"),
    _k("aspirador", "Aspirador", "servico", 0.3, 0.35, 1.0, "aspirador de po", "robo aspirador", "vassoura", "rodo", "balde"),
    # --- área externa e garagem
    _k("carro", "Carro", "externo", 1.8, 4.3, 1.5, "automovel", "veiculo", "suv", "caminhonete"),
    _k("moto", "Moto", "externo", 0.8, 2.0, 1.1, "motocicleta", "scooter"),
    _k("bicicleta", "Bicicleta", "externo", 0.6, 1.7, 1.0, "bike"),
    _k("churrasqueira", "Churrasqueira", "externo", 1.0, 0.7, 2.0, "churrasqueira de alvenaria", "forno de pizza", "fogao a lenha"),
    _k("mesa_externa", "Mesa externa", "externo", 1.2, 1.2, 0.75, "mesa de jardim", "mesa de plastico", "mesa com guarda sol", "ombrelone"),
    _k("espreguicadeira", "Espreguiçadeira", "externo", 0.65, 1.9, 0.4, "espreguicadeira", "cadeira de praia"),
    _k("piscina", "Piscina", "externo", 3.0, 6.0, 0.1, "piscina", "spa", solid=False),
    _k("arvore", "Árvore", "externo", 2.0, 2.0, 4.0, "arvore", "palmeira", "coqueiro", "pe de fruta"),
    _k("canteiro", "Canteiro", "externo", 1.5, 0.5, 0.6, "canteiro", "arbusto", "jardineira", "horta", "cerca viva"),
    _k("rede", "Rede", "externo", 0.9, 3.0, 1.0, "rede de descanso", "rede de balanco"),
    _k("casinha", "Casinha do cachorro", "externo", 0.7, 0.9, 0.8, "casinha de cachorro", "canil"),
    _k("banco", "Banco", "externo", 1.4, 0.45, 0.85, "banco de jardim", "banco de madeira"),
    # --- decoração e luz
    _k("tapete", "Tapete", "decor", 2.0, 1.4, 0.015, "tapete", "passadeira", "capacho", solid=False),
    _k("cortina", "Cortina", "decor", 1.8, 0.1, 2.4, "cortina", "persiana", "blackout", mount="parede", y=0.1, solid=False),
    _k("quadro", "Quadro", "decor", 0.8, 0.03, 0.6, "quadro", "pintura", "poster", "foto na parede", "porta retrato", mount="parede", y=1.3, solid=False),
    _k("espelho", "Espelho", "decor", 0.6, 0.03, 1.0, "espelho", mount="parede", y=1.0, solid=False),
    _k("relogio", "Relógio de parede", "decor", 0.3, 0.04, 0.3, "relogio", mount="parede", y=1.8, solid=False),
    _k("luminaria_piso", "Luminária de piso", "decor", 0.35, 0.35, 1.6, "luminaria de chao", "luminaria de piso", "abajur de chao", "luminaria"),
    _k("abajur", "Abajur", "decor", 0.25, 0.25, 0.45, "abajur", "luminaria de mesa", mount="sobre", y=0.55, solid=False),
    _k("lustre", "Lustre", "decor", 0.6, 0.6, 0.5, "lustre", "pendente", "luminaria de teto", mount="teto", solid=False),
    _k("ventilador_teto", "Ventilador de teto", "decor", 1.2, 1.2, 0.35, "ventilador de teto", mount="teto", solid=False),
    _k("ventilador", "Ventilador", "decor", 0.45, 0.4, 1.3, "ventilador de coluna", "ventilador de mesa", "circulador"),
    _k("planta", "Planta", "decor", 0.5, 0.5, 1.2, "planta", "vaso de planta", "samambaia", "costela de adao", "suculenta", "flor"),
    _k("vaso", "Vaso", "decor", 0.25, 0.25, 0.4, "vaso decorativo", "enfeite", "escultura", "estatua", mount="sobre", y=0.8, solid=False),
    # --- geral
    _k("escada", "Escada", "geral", 1.0, 2.8, 2.7, "escada", "escadaria", "degraus"),
    _k("pilar", "Pilar", "geral", 0.3, 0.3, 2.7, "pilar", "coluna", "viga"),
    _k("mureta", "Mureta", "geral", 1.5, 0.12, 1.1, "mureta", "meia parede", "divisoria", "guarda corpo", "grade"),
    _k("pet", "Cantinho do pet", "geral", 0.7, 0.5, 0.18, "caminha do cachorro", "cama do gato", "pote de racao", "arranhador", solid=False),
    _k("bip", "Bip", "geral", 0.3, 0.3, 0.36, "robo", "bip", mount="sobre", y=0.75, solid=False),
    _k("objeto", "Objeto", "geral", 0.5, 0.5, 0.5, "objeto", "coisa", "outro"),
]

CATALOG: dict[str, Kind] = {k.key: k for k in _KINDS}

# tipo de cômodo → (rótulo, material de piso, cor do piso, é área externa)
ROOM_TYPES: dict[str, tuple[str, str, str, bool]] = {
    "sala": ("Sala", "porcelanato", "#d8d2c4", False),
    "sala_jantar": ("Sala de jantar", "porcelanato", "#d8d2c4", False),
    "cozinha": ("Cozinha", "ceramica", "#cfcac0", False),
    "quarto": ("Quarto", "madeira", "#b58a5c", False),
    "suite": ("Suíte", "madeira", "#b58a5c", False),
    "banheiro": ("Banheiro", "ceramica", "#d9dde0", False),
    "lavabo": ("Lavabo", "ceramica", "#d9dde0", False),
    "corredor": ("Corredor", "porcelanato", "#d8d2c4", False),
    "hall": ("Hall", "porcelanato", "#d8d2c4", False),
    "escritorio": ("Escritório", "madeira", "#a98056", False),
    "lavanderia": ("Lavanderia", "ceramica", "#c9c9c4", False),
    "despensa": ("Despensa", "ceramica", "#cfcac0", False),
    "closet": ("Closet", "madeira", "#b58a5c", False),
    "deposito": ("Depósito", "cimento", "#a9a8a3", False),
    "escada": ("Escada", "porcelanato", "#d8d2c4", False),
    "area_gourmet": ("Área gourmet", "ceramica", "#c8b9a3", False),
    "varanda": ("Varanda", "ceramica", "#c9bfae", True),
    "garagem": ("Garagem", "cimento", "#a4a39e", True),
    "quintal": ("Quintal", "cimento", "#b1aea6", True),
    "jardim": ("Jardim", "grama", "#6f9a55", True),
    "piscina": ("Área da piscina", "pedra", "#cdc5b4", True),
    "outro": ("Cômodo", "ceramica", "#cfcac0", False),
}

FLOOR_MATERIALS = ("madeira", "porcelanato", "ceramica", "cimento", "pedra", "grama", "carpete", "marmore", "deck", "terra")
_FLOOR_ALIASES = {
    "laminado": "madeira", "taco": "madeira", "vinilico": "madeira", "assoalho": "madeira", "parquet": "madeira", "piso laminado": "madeira",
    "piso": "ceramica", "azulejo": "ceramica", "lajota": "ceramica", "ladrilho": "ceramica", "ceramico": "ceramica", "terracota": "ceramica",
    "granito": "marmore", "granilite": "marmore", "concreto": "cimento", "cimento queimado": "cimento", "contrapiso": "cimento",
    "pedra": "pedra", "ardosia": "pedra", "brita": "pedra", "cascalho": "pedra", "paralelepipedo": "pedra", "intertravado": "pedra",
    "gramado": "grama", "grama sintetica": "grama", "tapete": "carpete", "carpete": "carpete", "terra batida": "terra", "areia": "terra",
}

COLOR_NAMES = {
    "branco": "#f4f2ec", "branca": "#f4f2ec", "off white": "#ece7dc", "gelo": "#e9ebe8", "creme": "#ece0c8", "bege": "#d9c7a8", "areia": "#d6c6a5",
    "nude": "#d8bfa6", "palha": "#e3d3a8", "cinza": "#9a9da1", "cinza claro": "#c4c6c8", "cinza escuro": "#55585c", "grafite": "#3c3f44",
    "chumbo": "#4a4d52", "preto": "#1f2022", "preta": "#1f2022", "marrom": "#6f4e37", "cafe": "#5a3d2b", "caramelo": "#b07a45",
    "madeira": "#a97c50", "madeira clara": "#c9a473", "madeira escura": "#6b4a32", "mogno": "#6d3b2a", "imbuia": "#5e4332", "carvalho": "#b99363",
    "freijo": "#a77b4f", "nogueira": "#7a5638", "pinus": "#d8b98a", "amadeirado": "#a97c50", "vermelho": "#b5392f", "vinho": "#6e2231",
    "bordo": "#6e2231", "rosa": "#e3a6b2", "salmao": "#eaa58c", "laranja": "#e0863a", "terracota": "#b9603f", "amarelo": "#e5c04b",
    "mostarda": "#c9982f", "dourado": "#c6a15b", "verde": "#5f8f5b", "verde claro": "#a9c9a0", "verde escuro": "#345c41", "verde musgo": "#5c6b45",
    "verde agua": "#9fd1c2", "oliva": "#7b7d4c", "azul": "#4a7ab5", "azul claro": "#a9c8e3", "azul escuro": "#27415f", "azul marinho": "#1f2f4a",
    "azul petroleo": "#255a66", "turquesa": "#3fb5b0", "roxo": "#7556a3", "lilas": "#b9a3d6", "prata": "#c2c5c9", "inox": "#b9bcc0",
    "aluminio": "#c5c8cb", "cromado": "#d0d3d6", "cobre": "#b3704a", "transparente": "#dfeef2", "vidro": "#cfe3ea", "colorido": "#d98a4e",
}


def norm_key(text: str) -> str:
    """minúsculas, sem acento, só letras/números/espaço — a forma em que nomes e apelidos são comparados."""
    t = unicodedata.normalize("NFKD", str(text or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", t).split())


def _build_alias_index() -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for k in _KINDS:
        for name in {k.key.replace("_", " "), norm_key(k.label), *(norm_key(a) for a in k.aliases)}:
            if name:
                pairs.append((name, k.key))
    pairs.sort(key=lambda p: -len(p[0]))  # o apelido mais comprido ganha ("mesa de centro" antes de "mesa")
    return pairs


_ALIASES = _build_alias_index()
_EXACT = {name: key for name, key in reversed(_ALIASES)}


def resolve_type(text: str | None, fallback: str = "objeto") -> str:
    """A chave do catálogo para o que o modelo (ou a pessoa) chamou de `text`."""
    t = norm_key(text or "")
    if not t:
        return fallback
    under = t.replace(" ", "_")
    if under in CATALOG:
        return under
    if t in _EXACT:
        return _EXACT[t]
    padded = f" {t} "
    for name, key in _ALIASES:
        if f" {name} " in padded:
            return key
    return fallback


def resolve_room_type(text: str | None) -> str:
    t = norm_key(text or "")
    if not t:
        return "outro"
    under = t.replace(" ", "_")
    if under in ROOM_TYPES:
        return under
    table = (("suite", "suite"), ("lavabo", "lavabo"), ("banheir", "banheiro"), ("wc", "banheiro"), ("cozinha", "cozinha"), ("copa", "cozinha"),
             ("jantar", "sala_jantar"), ("sala", "sala"), ("estar", "sala"), ("tv", "sala"), ("quarto", "quarto"), ("dormitorio", "quarto"),
             ("corredor", "corredor"), ("circulacao", "corredor"), ("hall", "hall"), ("entrada", "hall"), ("escritorio", "escritorio"),
             ("office", "escritorio"), ("lavanderia", "lavanderia"), ("servico", "lavanderia"), ("despensa", "despensa"), ("closet", "closet"),
             ("deposito", "deposito"), ("quartinho", "deposito"), ("escada", "escada"), ("gourmet", "area_gourmet"), ("churrasqueira", "area_gourmet"),
             ("varanda", "varanda"), ("sacada", "varanda"), ("terraco", "varanda"), ("alpendre", "varanda"), ("garagem", "garagem"),
             ("quintal", "quintal"), ("fundos", "quintal"), ("corredor externo", "quintal"), ("jardim", "jardim"), ("gramado", "jardim"),
             ("piscina", "piscina"))
    # ganha o nome dito primeiro ("banheiro da suíte" é banheiro, "corredor dos quartos" é corredor) e, no mesmo ponto, o mais comprido
    hits = [(t.find(needle), -len(needle), key) for needle, key in table if needle in t]
    if not hits:
        return "outro"
    key = min(hits)[2]
    if key == "quarto" and "suite" in t:  # ...mas suíte é um quarto e a de jantar é uma sala: aí vale o nome mais específico
        return "suite"
    if key == "sala" and "jantar" in t:
        return "sala_jantar"
    return key


def resolve_floor(text: str | None, fallback: str = "ceramica") -> str:
    t = norm_key(text or "")
    if not t:
        return fallback
    if t in FLOOR_MATERIALS:
        return t
    # ganha o material dito primeiro ("piso de madeira" é madeira, "deck de madeira" é deck); "piso" sozinho só vale se nada mais servir
    names = {**{key: key for key in FLOOR_MATERIALS}, **_FLOOR_ALIASES}
    hits = [(t.find(name), -len(name), key) for name, key in names.items() if name != "piso" and name in t]
    if hits:
        return min(hits)[2]
    return _FLOOR_ALIASES["piso"] if "piso" in t else fallback


_HEX = re.compile(r"#?([0-9a-fA-F]{6}|[0-9a-fA-F]{3})$")


def resolve_color(value, fallback: str | None = None) -> str | None:
    """`#rrggbb` a partir de um hex (com ou sem #, 3 ou 6 dígitos) ou de um nome de cor em português."""
    if not isinstance(value, str):  # uma lista ou um objeto no lugar da cor não é cor ("{'cor': 'azul'}" não vira azul)
        return fallback
    t = str(value).strip()
    m = _HEX.match(t)
    if m:
        h = m.group(1).lower()
        return "#" + ("".join(c * 2 for c in h) if len(h) == 3 else h)
    name = norm_key(t)
    if name in COLOR_NAMES:
        return COLOR_NAMES[name]
    for key in sorted(COLOR_NAMES, key=len, reverse=True):
        if f" {key} " in f" {name} ":
            return COLOR_NAMES[key]
    return fallback


def catalog_json() -> dict:
    """O catálogo para o painel (menu "adicionar móvel", rótulos, medidas padrão)."""
    return {
        "categories": [{"key": k, "label": v} for k, v in CATEGORIES.items()],
        "kinds": [{"key": k.key, "label": k.label, "cat": k.cat, "w": k.w, "d": k.d, "h": k.h, "mount": k.mount, "y": k.y, "solid": k.solid}
                  for k in _KINDS],
        "rooms": [{"key": k, "label": v[0], "floor": v[1], "color": v[2], "outdoor": v[3]} for k, v in ROOM_TYPES.items()],
        "floors": list(FLOOR_MATERIALS),
    }


def catalog_prompt() -> str:
    """A lista de tipos para o prompt do modelo de visão, por categoria: a chave e, quando ela sozinha não diz o que é
    (`armario_alto` é o armário aéreo, `forno` é a torre de forno), o rótulo entre parênteses."""
    def entry(k: Kind) -> str:
        said = [w for w in norm_key(k.label).split() if w not in ("de", "da", "do")]
        return k.key if said == k.key.split("_") else f"{k.key} ({k.label})"

    lines = []
    for cat, label in CATEGORIES.items():
        kinds = ", ".join(entry(k) for k in _KINDS if k.cat == cat)
        lines.append(f"- {label}: {kinds}")
    return "\n".join(lines)
