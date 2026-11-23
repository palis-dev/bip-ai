"""Do vídeo ao croqui: o que o modelo de visão é pedido para fazer, em três conversas.

1. **Roteiro** — ele vê o vídeo inteiro de uma vez (folhas de contato: miniaturas numeradas com o tempo) junto da narração
   e responde quais são os ambientes, em que trechos cada um aparece e por onde se passa de um para outro.
2. **Cômodo** — para cada ambiente, ele recebe os quadros mais nítidos daquele trecho em tamanho grande, a fala do dono e o
   roteiro, e descreve o cômodo "de quem entra": medidas, piso, cores, portas e janelas em cada parede, e cada móvel.
   Os cômodos são descritos em paralelo; o que falhar duas vezes entra vazio (com aviso) em vez de derrubar a casa.
3. **Ajuste** — depois, o dono pode pedir uma correção em palavras ("a geladeira fica do outro lado"): o modelo recebe o
   croqui atual do cômodo, os quadros dele e o pedido, e devolve o croqui corrigido.

Quem transforma o croqui em planta é `layout.assemble` — o modelo nunca escreve coordenadas.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import CancelledError, ThreadPoolExecutor, as_completed
from pathlib import Path

from .catalog import ROOM_TYPES, catalog_prompt
from .errors import Cancelled, PrivacyBlocked, VisionError
from .schema import seq, slug, text
from .transcribe import Segment, transcript_text
from .video import contact_sheets, fmt_time, jpeg_b64, pick_frames
from .vision import VisionModel, image_part, text_part

# teto de saída de cada pergunta: inclui o raciocínio do modelo (nos dois provedores), então vai com folga — paga-se pelo usado, não pelo teto
OUT_OUTLINE = 32000
OUT_ROOM = 48000
# a segunda chance de uma pergunta que falhou (429, 5xx, rede) vem depois de uma espera curta: os SDKs não repetem sozinhos
# (a repetição deles reenviaria os quadros sem passar pela trava do perfil de privacidade)
RETRY_WAIT_S = 4.0

# a convenção "de quem entra" e a régua: valem para descrever e para corrigir um cômodo
FRAME_CONVENTION = """COMO DESCREVER UM CÔMODO — sempre do ponto de vista de quem acabou de ENTRAR nele pela primeira vez no vídeo, parado na porta e olhando para dentro:
- parede `entrada`: a da porta por onde a câmera entrou (fica nas suas costas); parede `fundo`: a que fica à sua frente; `esquerda` e `direita`: as dos seus lados.
- `largura` = da parede esquerda à direita; `profundidade` = da parede da entrada à do fundo. Em metros.
- `posicao` de qualquer coisa numa parede é um número de 0 a 1 nesse mesmo ponto de vista (você NÃO gira):
  · nas paredes `entrada` e `fundo`: 0 = canto do seu lado esquerdo, 0.5 = meio, 1 = canto do seu lado direito;
  · nas paredes `esquerda` e `direita`: 0 = junto da parede da entrada (perto de você), 1 = junto da parede do fundo.
- o que não encosta em parede usa `"parede": "centro"` com `posicao_x` (0 = esquerda … 1 = direita) e `posicao_y` (0 = entrada … 1 = fundo).

COMO MEDIR sem trena — use o que tem tamanho conhecido como régua: porta interna ≈ 0,80 m × 2,10 m; piso cerâmico comum 45–60 cm (porcelanato 60–90 cm) — conte as peças; cama de casal ≈ 1,40–1,60 × 1,90–2,00 m, de solteiro ≈ 0,90 × 1,90 m; geladeira ≈ 0,65 m de largura e 1,75 m de altura; fogão 0,50–0,60 m; máquina de lavar 0,60 m; bancada de pia 0,55–0,60 m de fundo e 0,90 m de altura; sofá ≈ 0,65 m por lugar; pé-direito comum 2,60–2,80 m; carro ≈ 1,80 × 4,30 m. Prefira um número redondo e plausível a um palpite solto."""

# a conferência das medidas: só para DESCREVER (no ajuste, as medidas ficam como estão — ela contradiria o pedido de mantê-las)
MEASURE_CHECK = """CONFIRA AS MEDIDAS antes de responder — o erro mais comum nesta tarefa é medir a casa MENOR do que ela é:
- cada parede é uma SOMA: o que encosta nela de ponta a ponta (móveis, portas, vãos) mais os espaços livres que se veem entre eles — ex.: a parede da esquerda do exemplo abaixo tem 0,4 m livre + sofá 2,2 + 0,6 livre + vão da cozinha 1,6 + 0,2 até o canto = 5,0 m, a profundidade da sala. A parede oposta tem de dar o mesmo comprimento; se não der, revise.
- o tempo do vídeo serve só para CONFERIR uma medida, e só quando quadros seguidos mostram a câmera andando reto, sem parar nem girar: quem filma anda uns 0,7 a 1 m por segundo (6 s andando reto ≈ 5 m). Nunca some o tempo do trecho inteiro do cômodo — a câmera para, gira e volta.
- corredor (o hall fica fora desta regra): o lado curto tem 0,9 a 1,5 m. Se você entrou pela PONTA (ele se estende à sua frente), o lado curto é a `largura` e o comprimento é a `profundidade`; se entrou pela LATERAL (ele se estende para os seus lados), o lado curto é a `profundidade` e a `largura` é o comprimento. O comprimento é pelo menos a soma das frentes dos cômodos de UM lado dele (o mais cheio), sem contar o cômodo de onde você veio nem o da ponta (um quarto tem uns 2,8 a 4 m de frente; um banheiro, 1,5 a 2,5 m). A porta de um cômodo que fica AO LADO do corredor está numa parede comprida dele; a parede da ponta só tem porta se o corredor termina naquele cômodo.
- quarto, sala e cozinha raramente têm menos de 2,5 m de lado; uma garagem tem pelo menos 3 × 5,5 m por carro — com moto, bicicleta ou depósito, mais."""

FRAME_RULES = FRAME_CONVENTION + "\n\n" + MEASURE_CHECK

OUTLINE_SYSTEM = """Você é um arquiteto que vai reconstruir a planta de uma casa a partir de um vídeo feito pelo dono andando por ela e narrando.

Nesta etapa você NÃO descreve móveis: só monta o ROTEIRO do vídeo. Você recebe a narração com os tempos e folhas de contato — grades de miniaturas do vídeo em ordem; cada miniatura traz no canto o número do quadro (#12) e o tempo (1:23).

Responda com UM objeto JSON, sem texto fora dele:
{
  "nome": "nome curto para a casa (ex.: \\"Casa do Leo\\"; use o que a narração disser)",
  "resumo": "duas frases sobre a casa",
  "pavimentos": [{"id": "terreo", "nome": "Térreo"}],
  "comodos": [
    {"id": "sala", "nome": "Sala de estar", "tipo": "sala", "pavimento": "terreo", "externo": false,
     "trechos": [[12.0, 48.5], [140.0, 151.0]],
     "entrada": {"de": "garagem", "como": "porta"},
     "vizinhos": ["cozinha", "corredor"],
     "obs": "o que o dono fala deste ambiente, resumido"}
  ],
  "percurso": ["garagem", "sala", "cozinha", "sala", "corredor"]
}

Regras:
- Um ambiente é um espaço que o dono trataria como um lugar da casa: cada cômodo, corredor, hall, varanda, garagem, quintal, jardim, área de serviço. Espaços integrados (sala com jantar, cozinha americana) viram dois ambientes só se o dono falar deles como dois ou se houver uma divisão clara (mudança de piso, bancada, meia parede); senão, um só.
- `id`: curto, minúsculo, sem acento nem espaço, único (quarto_casal, banheiro_social, quarto_2). `nome`: como o dono chama ("Quarto do Theo").
- `tipo`: um destes — %(room_types)s.
- `externo`: true para o que fica a céu aberto ou é só coberto (garagem aberta, quintal, jardim, varanda).
- `trechos`: os intervalos de tempo, em segundos, em que a câmera está DENTRO do ambiente; cubra o vídeo inteiro sem buracos grandes. Um ambiente visitado mais de uma vez tem mais de um trecho. Um ambiente só espiado da porta também conta (o trecho é o da espiada).
- `entrada.de`: o `id` do ambiente de onde a câmera veio na PRIMEIRA vez em que entrou; para o primeiro ambiente do vídeo, "rua". `como`: porta, vao (passagem sem porta), portao ou escada.
- `vizinhos`: os ambientes para os quais dá para passar direto deste (por porta, vão ou escada), inclusive os que só aparecem pela porta.
- `percurso`: a sequência de ambientes na ordem em que a câmera passa (repetindo quando volta).
- Mais de um andar: um item em `pavimentos` para cada um, na ordem de baixo para cima, e `pavimento` em cada cômodo.
- Sem narração, dê nomes pelo que aparece (cama → quarto, fogão → cozinha).""" % {"room_types": ", ".join(ROOM_TYPES)}

ROOM_SYSTEM = """Você é um arquiteto de interiores reconstruindo, cômodo a cômodo, a planta 3D de uma casa a partir de um vídeo narrado pelo dono. Agora você descreve UM ambiente, com precisão de quem vai mobiliar uma maquete: o que está em cada parede, de que tamanho e de que cor.

Você recebe: o roteiro da casa (todos os ambientes e o percurso), qual ambiente descrever, por onde a câmera entrou nele, a fala do dono naquele trecho, e os quadros do vídeo em ordem, cada um com número e tempo. Os primeiros quadros podem ser marcados "(antes de entrar)": mostram a aproximação e a porta de entrada.

%(frame_rules)s

Responda com UM objeto JSON, sem texto fora dele:
{
  "nome": "Sala de estar", "tipo": "sala",
  "largura": 4.2, "profundidade": 5.0, "pe_direito": 2.7,
  "piso": {"material": "porcelanato", "cor": "#d9d4c7"},
  "paredes": {"cor": "#f1ede4", "destaque": {"parede": "fundo", "cor": "#6b7d6a"}},
  "teto": {"cor": "#ffffff"},
  "aberturas": [
    {"tipo": "porta", "parede": "entrada", "posicao": 0.5, "largura": 0.8, "leva_a": "corredor", "e_entrada": true, "estilo": "madeira"},
    {"tipo": "vao", "parede": "esquerda", "posicao": 0.8, "largura": 1.6, "leva_a": "cozinha"},
    {"tipo": "janela", "parede": "fundo", "posicao": 0.5, "largura": 1.8, "altura": 1.2, "peitoril": 1.0, "estilo": "correr"}
  ],
  "moveis": [
    {"id": "rack", "tipo": "rack", "descricao": "rack de madeira escura", "parede": "direita", "posicao": 0.4, "afastamento": 0, "largura": 1.8, "profundidade": 0.45, "altura": 0.5, "cor": "#5e4332"},
    {"tipo": "tv", "descricao": "TV grande", "sobre": "rack", "largura": 1.2, "altura": 0.7},
    {"tipo": "sofa", "descricao": "sofá cinza de três lugares", "parede": "esquerda", "posicao": 0.3, "largura": 2.2, "profundidade": 0.95, "altura": 0.85, "cor": "#8b8f96", "cor2": "#d9a441", "lugares": 3},
    {"tipo": "mesa_centro", "descricao": "mesa de centro de vidro", "parede": "centro", "posicao_x": 0.5, "posicao_y": 0.4, "voltado_para": "direita", "largura": 1.0, "profundidade": 0.6, "altura": 0.4},
    {"tipo": "quadro", "descricao": "quadro com foto da família", "parede": "fundo", "posicao": 0.25, "altura_do_chao": 1.4, "largura": 0.8, "altura": 0.6, "cor": "#2f4858"}
  ],
  "confianca": 0.7,
  "obs": "dúvidas, o que não deu para ver"
}

Regras do JSON:
- `aberturas`: TODAS as portas, vãos, portões e janelas do ambiente. `tipo`: porta, vao (passagem sem porta ou arco), portao, janela. Para porta/vão/portão, `leva_a` é o `id` do ambiente do outro lado (use os ids do roteiro) ou "rua" quando sai da casa. A abertura por onde a câmera entrou vai na parede `entrada` com `"e_entrada": true`. `estilo` (opcional): madeira, vidro, correr, grade, basculante.
- `moveis`: todos os móveis, eletrodomésticos e objetos de mais ou menos 25 cm para cima, um por item — inclusive o que fica na parede (quadros, espelhos, TV, ar-condicionado, armários aéreos, prateleiras, cortinas), no teto (lustre, ventilador) e no chão (tapetes, plantas). O que o dono citar na narração TEM de aparecer, com as palavras dele em `descricao` ("guarda-roupa da Larissa").
- `tipo` do móvel: escolha a chave mais próxima desta lista (se nada servir, use `objeto` e explique em `descricao`):
%(catalog)s
- Posição do móvel: `parede` + `posicao` (onde fica o CENTRO dele ao longo da parede) + `afastamento` (metros entre a parede e as costas do móvel; 0 = encostado). Solto no meio do cômodo: `"parede": "centro"` com `posicao_x`/`posicao_y` e `voltado_para` (a parede para onde a frente dele aponta — sofá virado para a TV, cadeira virada para a mesa).
- Em cima de outro móvel (TV no rack, abajur no criado-mudo, micro-ondas na bancada): dê um `id` ao móvel de baixo e use `"sobre": "<id>"` no de cima, sem `parede`.
- Medidas do móvel em metros: `largura` (ao longo da parede), `profundidade` (para dentro do cômodo), `altura`. Na parede ou no teto, `altura_do_chao` = altura da base dele.
- Mesas com cadeiras: UM item (`mesa_jantar`, `mesa_redonda` ou `mesa_externa`) com `"lugares": 6` — não liste as cadeiras uma a uma. Camas já incluem travesseiros e colcha; bancadas e pias já incluem o gabinete.
- Escada: UM item `escada` por escada. A `descricao` COMEÇA pela forma e pelo giro, nesta ordem: a forma (reta, em L, em U ou caracol), para que lado vira quem SOBE (à esquerda ou à direita), se a curva tem patamar ou degraus em leque, e de que pavimento a que pavimento ela vai — ex.: "escada em L, vira à direita de quem sobe, degraus em leque na curva, do térreo ao andar dos quartos"; material, corrimão e o resto vêm depois. `largura` e `profundidade` = a caixa inteira que a escada ocupa no chão (o L todo, não a largura de um degrau); `altura` = do piso deste pavimento ao piso do de cima. Se só o começo dela aparece (vista de outro cômodo), diga isso e dê a altura do que se vê. Num cômodo que é a própria caixa da escada, o `pe_direito` é o do pavimento de onde ela sobe (a escada atravessa o teto).
- Cores em hexadecimal aproximado do que se vê (`cor` = principal, `cor2` = secundária: almofadas, tampo, colcha).
- Não invente o que não aparece nem é citado. Na dúvida entre dois lugares, escolha o mais provável e diga em `obs`. `confianca` de 0 a 1.""" % {"frame_rules": FRAME_RULES, "catalog": catalog_prompt()}

ADJUST_SYSTEM = """Você é um arquiteto de interiores corrigindo UM cômodo da planta 3D de uma casa. Você recebe o croqui atual do cômodo em JSON, um pedido do dono em palavras e, quando existem, quadros do vídeo original desse cômodo.

%(frame_rules)s

O croqui usa as chaves: nome, tipo, largura, profundidade, pe_direito, piso {material, cor}, paredes {cor, destaque {parede, cor}}, aberturas [{tipo, parede, posicao, largura, leva_a | altura, peitoril, estilo}] e moveis [{id, tipo, descricao, parede, posicao, afastamento | posicao_x, posicao_y, voltado_para | sobre, largura, profundidade, altura, altura_do_chao, cor, cor2, lugares}].
Tipos de móvel aceitos:
%(catalog)s

Devolva UM objeto JSON com o croqui COMPLETO do cômodo já corrigido, no mesmo formato. Mude só o que o pedido exige: mantenha os `id`, as medidas e as posições de tudo o que não foi citado. Para tirar um móvel, deixe-o de fora; para pôr um novo, acrescente-o. Não mexa nas portas a não ser que o pedido fale delas. Se o pedido não fizer sentido para este cômodo, devolva o croqui como está e explique em "obs".""" % {"frame_rules": FRAME_CONVENTION, "catalog": catalog_prompt()}


def failed_room_warning(room: dict) -> str:
    """O aviso de um cômodo que entrou vazio (o modelo não conseguiu descrever, ou a análise parou antes dele)."""
    return f"{room['nome']}: o modelo não conseguiu descrever este ambiente — ele entrou vazio; use “Reanalisar” ou monte no editor."


def _pause(seconds: float, cancel: threading.Event | None) -> bool:
    """Espera `seconds`; True se a análise foi cancelada nesse meio-tempo (a espera acaba na hora)."""
    if seconds <= 0:
        return bool(cancel is not None and cancel.is_set())
    if cancel is None:
        threading.Event().wait(seconds)
        return False
    return cancel.wait(seconds)


def _seconds(value) -> float:
    """Um tempo do vídeo em segundos: 83, "83,5" ou "1:23" — nas folhas de contato o modelo vê os tempos escritos assim, e um
    trecho em "m:ss" lido como lixo deixava o cômodo sem os quadros dele (descrito pelos do vídeo inteiro)."""
    if isinstance(value, str):
        total = 0.0
        for part in value.strip().split(":"):
            total = total * 60.0 + float(part.strip().replace(",", ".") or 0)
        return total
    return float(value)


def _ranges(raw, duration: float) -> list[list[float]]:
    out = []
    for pair in seq(raw):
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            try:
                a, b = max(0.0, _seconds(pair[0])), min(duration, _seconds(pair[1])) if duration > 0 else _seconds(pair[1])
            except (TypeError, ValueError, OverflowError):
                continue
            if b - a >= 0.2:
                out.append([round(a, 2), round(b, 2)])
    return sorted(out)


class HouseAnalyst:
    """Conversa com o modelo de visão. Não guarda nada em disco: quem chama (o serviço) decide o que reaproveitar."""

    def __init__(self, vision: VisionModel, settings, frames_dir: Path, frames: list[dict], segments: list[Segment], *, duration: float = 0.0,
                 notes: str = "", log: Callable[[str], None] | None = None, on_usage: Callable[[int, int], None] | None = None) -> None:
        self.vision = vision
        self.s = settings
        self.frames_dir = Path(frames_dir)
        self.frames = frames
        self.segments = segments
        self.duration = duration or (frames[-1]["t"] if frames else 0.0)
        self.notes = text(notes, 1500)
        self.log = log or (lambda _t: None)
        self.on_usage = on_usage or (lambda _i, _o: None)

    # ------------------------------------------------------------------ chamada com uma segunda chance
    def _ask(self, system: str, parts: list[dict], *, max_tokens: int, cancel: threading.Event | None, what: str, need: str) -> dict:
        """Uma pergunta ao modelo com uma segunda chance. Depois de um erro da API (limite, servidor fora, rede) a segunda vem
        após uma espera curta — que o Cancelar interrompe; a trava do perfil é conferida de novo nela (pelo `vision.ask`)."""
        last: Exception | None = None
        for attempt in (1, 2):
            if cancel is not None and cancel.is_set():
                raise Cancelled("análise cancelada")
            try:
                reply = self.vision.ask(system, parts, max_tokens=max_tokens, effort=getattr(self.s, "map3d_effort", None), cancel=cancel)
            except Cancelled:
                raise
            except VisionError as exc:
                last = exc
                self.log(f"{what}: {exc}" + (" — tentando de novo" if attempt == 1 else ""))
                if attempt == 1 and _pause(RETRY_WAIT_S, cancel):
                    raise Cancelled("análise cancelada") from None
                continue
            self.on_usage(reply.input_tokens, reply.output_tokens)
            if isinstance(reply.data, dict) and reply.data.get(need) is not None:
                return reply.data
            last = VisionError(f"{what}: o modelo não devolveu o JSON esperado")
            self.log(str(last) + (" — tentando de novo" if attempt == 1 else ""))
        raise last if isinstance(last, VisionError) else VisionError(str(last))

    def _image(self, frame: dict, side: int) -> dict:
        return image_part(jpeg_b64(self.frames_dir / frame["file"], max_side=side))

    # ------------------------------------------------------------------ 1. roteiro
    def outline(self, cancel: threading.Event | None = None) -> dict:
        narration = transcript_text(self.segments)
        head = [f"Duração do vídeo: {fmt_time(self.duration)} ({self.duration:.0f} s). Quadros guardados: {len(self.frames)}."]
        if self.notes:
            head.append(f"Observações do dono sobre a casa: {self.notes}")
        head.append("Narração (com os tempos):\n" + narration if narration else "O vídeo não tem narração aproveitável: guie-se só pelas imagens.")
        parts = [text_part("\n\n".join(head))]
        sheets = contact_sheets(self.frames_dir, self.frames)
        if sheets:
            for k, (b64, chunk) in enumerate(sheets, 1):
                parts.append(text_part(f"Folha {k} de {len(sheets)} — quadros #{chunk[0]['i']} a #{chunk[-1]['i']} ({fmt_time(chunk[0]['t'])} a {fmt_time(chunk[-1]['t'])}):"))
                parts.append(image_part(b64))
        else:  # sem Pillow para montar as folhas: uma amostra de quadros avulsos
            for f in pick_frames(self.frames, [[0.0, self.duration + 1.0]], 40):
                parts.append(text_part(f"Quadro #{f['i']} · {fmt_time(f['t'])}"))
                parts.append(self._image(f, 512))
        parts.append(text_part("Monte o roteiro em JSON."))
        data = self._ask(OUTLINE_SYSTEM, parts, max_tokens=OUT_OUTLINE, cancel=cancel, what="roteiro", need="comodos")
        return self._clean_outline(data)

    def _clean_outline(self, data: dict) -> dict:
        """O roteiro do modelo, conferido: listas que vieram como outra coisa valem vazias (`seq`), ids únicos e as referências
        (entrada, vizinhos, percurso) apontando para eles — um id repetido continua falando do primeiro."""
        used: set[str] = set()
        rooms = []
        alias: dict[str, str] = {}
        for raw in seq(data.get("comodos")):
            if not isinstance(raw, dict):
                continue
            rid = slug(raw.get("id") or raw.get("nome"), "comodo")
            n = 2
            base = rid
            while rid in used:
                rid, n = f"{base}_{n}", n + 1
            used.add(rid)
            if raw.get("id") is not None:
                alias.setdefault(str(raw["id"]), rid)
            ranges = _ranges(raw.get("trechos"), self.duration)
            entry = raw.get("entrada") if isinstance(raw.get("entrada"), dict) else {}
            rooms.append({"id": rid, "nome": text(raw.get("nome"), 60) or rid, "tipo": raw.get("tipo"), "pavimento": raw.get("pavimento"),
                          "externo": raw.get("externo") if isinstance(raw.get("externo"), bool) else None, "trechos": ranges,
                          "entrada": {"de": str(entry.get("de") or ""), "como": str(entry.get("como") or "porta")},
                          "vizinhos": [v for v in seq(raw.get("vizinhos")) if isinstance(v, str)], "obs": text(raw.get("obs"), 600)})
        if not rooms:
            raise VisionError("o modelo não encontrou nenhum ambiente no vídeo — o vídeo mostra mesmo a casa por dentro?")
        for room in rooms:
            room["entrada"]["de"] = alias.get(room["entrada"]["de"], room["entrada"]["de"])
            room["vizinhos"] = [alias.get(v, v) for v in room["vizinhos"]]
        return {"nome": text(data.get("nome"), 80), "resumo": text(data.get("resumo"), 600),
                "pavimentos": [p for p in seq(data.get("pavimentos")) if isinstance(p, dict)] or [{"id": "terreo", "nome": "Térreo"}],
                "comodos": rooms, "percurso": [alias.get(p, p) for p in seq(data.get("percurso")) if isinstance(p, str)]}

    # ------------------------------------------------------------------ 2. um cômodo
    def _house_brief(self, outline: dict) -> str:
        levels = [p for p in seq(outline.get("pavimentos")) if isinstance(p, dict) and p.get("id")]
        lines = ["Ambientes da casa (id — nome — tipo):"]
        if len(levels) > 1:  # a escada diz de que pavimento a que pavimento vai
            lines.insert(0, "Pavimentos, de baixo para cima: " + "; ".join(f"{p['id']} — {text(p.get('nome'), 40) or p['id']}" for p in levels) + ".")
        for r in outline["comodos"]:
            lines.append(f"- {r['id']} — {r['nome']} — {r.get('tipo') or '?'}" + (" (externo)" if r.get("externo") else "")
                         + (f" — pavimento {r['pavimento']}" if len(levels) > 1 and r.get("pavimento") else ""))
        if outline.get("percurso"):
            lines.append("Percurso da câmera: " + " → ".join(outline["percurso"]))
        return "\n".join(lines)

    def room_frames(self, room: dict) -> tuple[list[dict], list[dict]]:
        """(quadros de contexto antes de entrar, quadros de dentro do cômodo)."""
        limit = int(getattr(self.s, "map3d_frames_per_room", 18) or 18)
        ranges = room.get("trechos") or []
        inside = pick_frames(self.frames, ranges, limit)
        before: list[dict] = []
        if ranges:
            start = ranges[0][0]
            before = [f for f in self.frames if start - 4.0 <= f["t"] < start][-2:]
        return before, inside

    def room(self, outline: dict, room: dict, cancel: threading.Event | None = None, hint: str = "") -> dict:
        before, inside = self.room_frames(room)
        if not inside:  # o roteiro não deu trecho que bata com os quadros: usa os mais próximos do meio do vídeo
            inside = pick_frames(self.frames, [[0.0, self.duration + 1.0]], 6)
        side = int(getattr(self.s, "map3d_room_side", 1024) or 1024)
        entry = room.get("entrada") or {}
        came = "da rua (é o primeiro ambiente do vídeo)" if entry.get("de") in ("", "rua") else f"de `{entry.get('de')}`"
        head = [self._house_brief(outline),
                f"DESCREVA AGORA: `{room['id']}` — {room['nome']}. A câmera entrou nele vindo {came}, por {entry.get('como') or 'porta'}.",
                "Passagens diretas esperadas (confirme nas imagens): " + (", ".join(room.get("vizinhos") or []) or "não informado") + "."]
        if room.get("obs"):
            head.append(f"Resumo do roteiro: {room['obs']}")
        narration = transcript_text(self.segments, room.get("trechos") or None)
        head.append("Fala do dono neste trecho:\n" + narration if narration else "Sem fala do dono neste trecho.")
        if self.notes:
            head.append(f"Observações do dono sobre a casa: {self.notes}")
        if hint:
            head.append(f"Atenção ao pedido do dono para este ambiente: {text(hint, 600)}")
        parts = [text_part("\n\n".join(head))]
        for f in before:
            parts.append(text_part(f"Quadro #{f['i']} · {fmt_time(f['t'])} (antes de entrar)"))
            parts.append(self._image(f, side))
        for f in inside:
            parts.append(text_part(f"Quadro #{f['i']} · {fmt_time(f['t'])}"))
            parts.append(self._image(f, side))
        parts.append(text_part(f"Descreva `{room['id']}` em JSON."))
        data = self._ask(ROOM_SYSTEM, parts, max_tokens=OUT_ROOM, cancel=cancel, what=room["nome"], need="largura")
        return self._merge_room(room, data, [f["i"] for f in inside])

    @staticmethod
    def _merge_room(room: dict, data: dict, frame_ids: list[int]) -> dict:
        """O que o modelo disse do cômodo + o que só o roteiro sabe (id, trechos, de onde se entra)."""
        out = dict(data)
        out["id"] = room["id"]
        out["nome"] = text(data.get("nome"), 60) or room["nome"]
        out["tipo"] = data.get("tipo") or room.get("tipo")
        out["pavimento"] = room.get("pavimento")
        if room.get("externo") is not None and not isinstance(data.get("externo"), bool):
            out["externo"] = room["externo"]
        out["entrada"] = room.get("entrada") or {}
        out["trechos"] = room.get("trechos") or []
        out["quadros"] = frame_ids
        out["narracao"] = room.get("obs") or ""
        return out

    @staticmethod
    def empty_room(room: dict) -> dict:
        """Um cômodo que o modelo não conseguiu descrever: entra com o que o roteiro sabe, para a casa não perder o encaixe."""
        return {"id": room["id"], "nome": room["nome"], "tipo": room.get("tipo"), "pavimento": room.get("pavimento"), "externo": room.get("externo"),
                "entrada": room.get("entrada") or {}, "trechos": room.get("trechos") or [], "largura": 3.0, "profundidade": 3.0,
                "aberturas": [{"tipo": "porta", "parede": "entrada", "posicao": 0.5, "leva_a": (room.get("entrada") or {}).get("de") or "rua", "e_entrada": True}],
                "moveis": [], "confianca": 0.1, "narracao": room.get("obs") or ""}

    def rooms(self, outline: dict, *, cancel: threading.Event | None = None, done: dict[str, dict] | None = None,
              on_room: Callable[[dict, dict, bool], None] | None = None) -> tuple[list[dict], list[str]]:
        """Descreve todos os cômodos em paralelo. `done` = os já descritos (retomada). → (croquis na ordem do roteiro, avisos).

        Se o perfil virar "só local" no meio (PrivacyBlocked), os cômodos que ainda não foram ao modelo não vão; os que já
        estavam lá terminam e são entregues a `on_room` (gravados) antes de o erro subir — as imagens já saíram e a resposta
        já foi paga: "Tentar de novo" continua sem perguntar de novo por eles."""
        results: dict[str, dict] = dict(done or {})
        warnings: list[str] = []
        todo = [r for r in outline["comodos"] if r["id"] not in results]
        workers = max(1, min(int(getattr(self.s, "map3d_parallel", 3) or 3), len(todo) or 1))

        def work(room: dict) -> tuple[dict, dict, bool]:
            try:
                return room, self.room(outline, room, cancel), True
            except Cancelled:
                raise
            except VisionError as exc:
                self.log(f"{room['nome']}: não consegui descrever ({exc})")
                return room, self.empty_room(room), False

        blocked: PrivacyBlocked | None = None
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="casa3d-comodo") as pool:
            futures = [pool.submit(work, r) for r in todo]
            try:
                for fut in as_completed(futures):
                    try:
                        room, sketch, ok = fut.result()
                    except CancelledError:  # um que nem começou, cancelado logo abaixo
                        continue
                    except PrivacyBlocked as exc:
                        if blocked is None:
                            blocked = exc
                            for f in futures:  # os que ainda não começaram não saem; os que estão no modelo, terminam
                                f.cancel()
                        continue
                    results[room["id"]] = sketch
                    if not ok:
                        warnings.append(failed_room_warning(room))
                    if on_room is not None:
                        on_room(room, sketch, ok)
            except BaseException:
                for f in futures:
                    f.cancel()
                raise
        if blocked is not None:
            raise blocked
        return [results[r["id"]] for r in outline["comodos"] if r["id"] in results], warnings

    # ------------------------------------------------------------------ 3. ajuste por texto
    def adjust(self, room_sketch: dict, instruction: str, frame_ids: list[int], cancel: threading.Event | None = None) -> dict:
        import json

        by_i = {f["i"]: f for f in self.frames}
        frames = [by_i[i] for i in frame_ids if i in by_i][:12]
        side = int(getattr(self.s, "map3d_room_side", 1024) or 1024)
        parts = [text_part("Croqui atual do cômodo:\n" + json.dumps(room_sketch, ensure_ascii=False)),
                 text_part(f"Pedido do dono: {text(instruction, 1200)}")]
        for f in frames:
            parts.append(text_part(f"Quadro #{f['i']} · {fmt_time(f['t'])}"))
            parts.append(self._image(f, side))
        parts.append(text_part("Devolva o croqui corrigido em JSON."))
        return self._ask(ADJUST_SYSTEM, parts, max_tokens=OUT_ROOM, cancel=cancel, what="ajuste", need="moveis")
