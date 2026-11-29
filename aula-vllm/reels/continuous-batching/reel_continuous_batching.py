"""Reel 9:16 — continuous batching no vLLM.

Renderizar:
    manim -qh reel_continuous_batching.py ContinuousBatching --format mp4
"""

import random

from manim import *

AZUL_NEON = "#00D4FF"
ROXO_VIVO = "#A855F7"
VERDE_MATRIX = "#00FF88"
LARANJA_ML = "#FF6B35"
BRANCO_SOFT = "#E2E8F0"
CINZA_LABEL = "#94A3B8"

config.pixel_width = 1080
config.pixel_height = 1920
config.frame_rate = 30
config.frame_height = 16.0
config.frame_width = 9.0
config.background_color = BLACK

FONTE = "Helvetica Neue"

VAGAS = 4          # pedidos que cabem no lote da GPU
PASSOS = 16        # passos de geração mostrados (1 passo = 1 token por pedido)
CEL = 0.48         # lado de cada célula da grade
PASSO_S = 0.35     # segundos de vídeo por passo

# Tamanho (em tokens) da resposta de cada pedido, na ordem de chegada.
FILA = [3, 8, 2, 5, 4, 2, 8, 3, 2, 6, 3, 4, 5, 2, 3, 2, 2]
CORES_PEDIDO = [AZUL_NEON, ROXO_VIVO, VERDE_MATRIX]


def agenda_fixa():
    """Lote fixo: entram VAGAS pedidos juntos e o lote dura o mais longo."""
    eventos, t, i = [], 0, 0
    while i + VAGAS <= len(FILA) and t + max(FILA[i:i + VAGAS]) <= PASSOS:
        lote = FILA[i:i + VAGAS]
        eventos += [(i + s, s, t, n) for s, n in enumerate(lote)]
        t += max(lote)
        i += VAGAS
    return eventos


def agenda_continua():
    """Continuous batching: vaga que esvazia recebe o próximo no mesmo passo."""
    eventos, livre_em, prox = [], [0] * VAGAS, 0
    for t in range(PASSOS):
        for s in range(VAGAS):
            if livre_em[s] <= t and prox < len(FILA):
                eventos.append((prox, s, t, FILA[prox]))
                livre_em[s] = t + FILA[prox]
                prox += 1
    assert all(t0 + n <= PASSOS for _, _, t0, n in eventos)
    return eventos


def cores_dos_pedidos(*agendas):
    """Vizinhos na mesma vaga nunca repetem a cor, em nenhuma das agendas."""
    proibidas = {r: set() for r in range(len(FILA))}
    for eventos in agendas:
        ultimo = {}
        for r, s, _, _ in sorted(eventos, key=lambda e: (e[1], e[2])):
            if s in ultimo:
                proibidas[r].add(ultimo[s])
            ultimo[s] = r
    cores = {}
    for r in range(len(FILA)):
        usadas = {cores[p] for p in proibidas[r] if p in cores}
        ordem = CORES_PEDIDO[r % 3:] + CORES_PEDIDO[:r % 3]
        cores[r] = next(c for c in ordem if c not in usadas)
    return cores


EVENTOS_FIXO = agenda_fixa()
EVENTOS_CONT = agenda_continua()
COR = cores_dos_pedidos(EVENTOS_FIXO, EVENTOS_CONT)


def texto(conteudo, tamanho, cor=BRANCO_SOFT, negrito=False):
    return Text(conteudo, font=FONTE, font_size=tamanho, color=cor,
                weight=BOLD if negrito else NORMAL)


# Marcas de tempo (segundos) tiradas da narração gravada (narracao.wav, montada
# por montar_narracao.py). Cada cena espera a sua marca; se a narração mudar,
# é aqui que se acerta o encaixe.
MARCAS = {
    # "Eu vou te mostrar como você pode distribuir sua própria instância de LLM."
    "s1_fim": 3.75,
    # "Vai ter cenários que você vai precisar subir sua própria LLM,"
    "quantiza": 6.9,        # "mesmo que quantizada,"
    #                         "e o vLLM vai facilitar você colocar esse modelo no ar."
    "s3": 11.45,            # "Um dos recursos dele é o continuous batching,"
    "pessoas": 14.25,       # "que vai organizar os pedidos de várias pessoas dentro da mesma GPU."
    "s4": 17.9,             # "Sem usar esse recurso,"
    "lote_fixo_ini": 18.7,  # "o lote basicamente fica fixo,"
    "espera_lote": 20.4,    # "então uma GPU vai esperar juntar 4 pedidos, por exemplo,"
    "comeca": 23.7,         # "e só então vai começar a processar."
    #                         "Só que obviamente cada resposta tem um tamanho."
    #                         "Vão ter respostas curtas que terminam cedo e a vaga dela vai ficar parada..."
    "fila_trava": 33.45,    # "Então,"
    "ocupa": 34.5,          # "quando você ocupa todos os slots da sua GPU,"
    "fila": 36.9,           # "você acaba gerando uma fila com as requisições"
    "esperando": 39.1,      # "que ficam esperando aquele processamento."
    "vaga_sobrando": 41.2,  # "E mesmo com alguma vaga na GPU sobrando,"
    "troca": 43.6,          # "elas vão ficar ali porque o lote só troca quando termina inteiro."
    "s9": 46.55,            # "O continuous batching é um recurso bem importante"
    "por_lote": 49.8,       # "porque a decisão deixa de ser por lote"
    "por_token": 51.3,      # "e passa por ser por token."
    "s10": 53.3,            # "Por exemplo, a cada token gerado,"
    "olha": 55.5,           # "o vLLM olha o lote,"
    "sai": 56.85,           # "e aí quem terminou vai sair e quem tá na fila entra naquela vaga..."
    "contexto": 61.3,       # "Isso funciona porque cada pedido tem seu próprio KV cache,"
    "memoria": 63.9,        # "que é aquela memória do que ele já gerou."
    "troca_um": 66.1,       # "Então dá pra gente trocar um sem atrapalhar os outros."
    "s13": 68.9,            # "Com isso a GPU vai ficar cheia o tempo todo e ninguém vai ficar esperando..."
    "mesma_gpu": 73.3,      # "Então você consegue com a mesma GPU"
    "clientes": 74.6,       # "responder várias requisições de vários clientes."
    "fim": 78.2,
}

# Os pedidos não chegam todos juntos: 4 já estão na fila e o resto vai
# chegando enquanto a GPU trabalha (passo -> pedidos que chegam nele).
JA_NA_FILA = 4
CHEGADAS = {1: [4, 5], 2: [6, 7], 3: [8, 9], 4: [10, 11], 5: [12, 13],
            6: [14, 15], 7: [16]}
_chega = {r: t for t, rs in CHEGADAS.items() for r in rs}
assert all(_chega.get(r, -1) < t0
           for r, _, t0, _ in EVENTOS_FIXO + EVENTOS_CONT), "pedido entra antes de chegar"


def voar(m, origem, destino, some=False, opacidade=0.95):
    """Leva `m` de um ponto a outro; aparece no caminho e, se pedido, some ao chegar."""
    a, b = np.array(origem, dtype=float), np.array(destino, dtype=float)
    m.move_to(a).set_opacity(0)

    def passo(mob, alpha):
        mob.move_to(interpolate(a, b, smooth(alpha)))
        visivel = min(1.0, alpha / 0.15)
        if some:
            visivel = min(visivel, (1 - alpha) / 0.2)
        mob.set_opacity(opacidade * max(visivel, 0.0))

    return UpdateFromAlphaFunc(m, passo, rate_func=linear)


def ficha(cor, lado):
    """Um pedido ou um token: o mesmo quadradinho colorido do começo ao fim."""
    return RoundedRectangle(corner_radius=lado * 0.13, width=lado, height=lado,
                            stroke_width=0, fill_color=cor, fill_opacity=0.95)


class ContinuousBatching(Scene):
    """Sem títulos nem legendas: a animação acompanha a narração (ver MARCAS)."""

    def construct(self):
        fixo = self.montar_painel(3.4)
        cont = self.montar_painel(-0.6, cursor_coluna=True)

        # 1. "servir uma LLM pra muita gente ao mesmo tempo"
        self.um_usuario_depois_muitos()
        # 2. "subir sua própria LLM, mesmo que quantizada ... no ar"
        gpu, some_depois = self.sua_propria_llm()
        # 3. "organiza os pedidos de várias pessoas dentro da mesma GPU"
        pessoas = self.gpu_vira_grade(fixo, gpu, some_depois)
        # 4. o jeito antigo: espera para formar o lote, vaga parada, fila travada
        self.jeito_antigo(fixo, pessoas)
        # 5. continuous batching: decisão por token, troca na hora, KV cache
        self.continuous_batching(fixo, cont, pessoas)
        # 6. resultado e volta às pessoas
        self.fecho(fixo, cont)

    # ------------------------------------------------------------ utilidades
    def ate(self, marca):
        """Espera até a marca de tempo da narração."""
        falta = MARCAS[marca] - self.renderer.time
        if falta > 1 / config.frame_rate:
            self.wait(falta)

    def limpar(self, duracao):
        self.play(*[FadeOut(m) for m in self.mobjects], run_time=duracao)

    def pessoa(self):
        cabeca = Circle(radius=0.17, stroke_width=0,
                        fill_color=BRANCO_SOFT, fill_opacity=1)
        ombros = Arc(radius=0.3, start_angle=0, angle=PI, stroke_width=0)
        ombros.set_fill(BRANCO_SOFT, opacity=1)
        ombros.next_to(cabeca, DOWN, buff=0.05)
        return VGroup(cabeca, ombros)

    def cartao(self):
        """Uma pessoa e, embaixo, as 5 casas onde a resposta dela vai chegando."""
        gente = self.pessoa()
        casas = VGroup(*[
            Square(side_length=0.2, stroke_color=CINZA_LABEL,
                   stroke_width=1.5, stroke_opacity=0.5)
            for _ in range(5)
        ]).arrange(RIGHT, buff=0.05)
        casas.next_to(gente, DOWN, buff=0.14)
        return VGroup(gente, casas)

    def cartoes(self):
        return [self.cartao().move_to([x, y, 0])
                for y in (5.6, 4.1, 2.6)
                for x in (-2.85, -0.95, 0.95, 2.85)]

    def servidor(self):
        casca = RoundedRectangle(corner_radius=0.3, width=5.2, height=4.1,
                                 color=VERDE_MATRIX, stroke_width=4)
        casca.move_to(DOWN * 1.8)
        luz = Dot(radius=0.11, color=VERDE_MATRIX)
        nome = texto("vLLM", 46, VERDE_MATRIX, negrito=True)
        rotulo = VGroup(luz, nome).arrange(RIGHT, buff=0.22)
        rotulo.move_to([0, casca.get_top()[1] - 0.52, 0])
        bloco = RoundedRectangle(corner_radius=0.25, width=3.6, height=2.1,
                                 color=ROXO_VIVO, stroke_width=4,
                                 fill_color=ROXO_VIVO, fill_opacity=0.12)
        bloco.move_to(DOWN * 2.3)
        bloco_txt = texto("LLM", 68, ROXO_VIVO, negrito=True)
        bloco_txt.move_to(bloco.get_center())
        return VGroup(casca, rotulo, VGroup(bloco, bloco_txt))

    def rodadas_de_tokens(self, cartoes, saida, duracao):
        """A cada rodada, TODOS recebem mais um token: é o lote na prática."""
        for k in range(5):
            voos = []
            for i, c in enumerate(cartoes):
                casa = c[1][k]
                f = ficha(CORES_PEDIDO[i % 3], casa.width * 0.86)
                voos.append(voar(f, saida, casa.get_center()))
            self.play(*voos, run_time=duracao)

    # ------------------------------- 1. um usuário, depois muita gente junto
    def um_usuario_depois_muitos(self):
        servidor = self.servidor()
        porta = servidor[0].get_top()
        primeiro = self.cartao().scale(2.2).move_to(UP * 3.9)

        self.play(FadeIn(servidor, shift=UP * 0.3),
                  FadeIn(primeiro, shift=DOWN * 0.3), run_time=0.4)

        # uma pessoa pergunta e a resposta volta token por token
        pedido = ficha(CORES_PEDIDO[0], 0.34)
        self.play(voar(pedido, primeiro[0].get_center(), porta, some=True),
                  run_time=0.35)
        fichas = [ficha(CORES_PEDIDO[0], casa.width * 0.86)
                  for casa in primeiro[1]]
        self.play(LaggedStart(*[
            voar(f, porta, casa.get_center())
            for f, casa in zip(fichas, primeiro[1])
        ], lag_ratio=0.5), run_time=0.7)
        self.play(FadeOut(VGroup(*fichas)), run_time=0.15)

        # agora são 12 pessoas na mesma instância
        cartoes = self.cartoes()
        self.play(ReplacementTransform(primeiro, cartoes[0]), run_time=0.3)
        self.play(LaggedStart(*[FadeIn(c, scale=0.6) for c in cartoes[1:]],
                              lag_ratio=0.05), run_time=0.3)
        pedidos = [ficha(CORES_PEDIDO[i % 3], 0.24)
                   for i in range(len(cartoes))]
        self.play(LaggedStart(*[
            voar(q, c[0].get_center(), porta, some=True)
            for q, c in zip(pedidos, cartoes)
        ], lag_ratio=0.04), run_time=0.45)
        self.rodadas_de_tokens(cartoes, porta, 0.2)
        self.ate("s1_fim")

    # ----------------------- 2. por que ter a sua LLM, quantizar e pôr no ar
    def nuvem(self):
        partes = VGroup(
            Circle(radius=0.55).shift(LEFT * 0.75 + DOWN * 0.1),
            Circle(radius=0.78).shift(UP * 0.18),
            Circle(radius=0.55).shift(RIGHT * 0.8 + DOWN * 0.1),
            RoundedRectangle(width=2.7, height=0.75,
                             corner_radius=0.37).shift(DOWN * 0.38),
        )
        partes.set_fill(CINZA_LABEL, opacity=1).set_stroke(width=0)
        return partes

    def documento(self):
        """Um documento com cadeado: o dado que não pode sair de casa."""
        folha = RoundedRectangle(width=0.95, height=1.2, corner_radius=0.08,
                                 stroke_color=BRANCO_SOFT, stroke_width=3,
                                 fill_color=BLACK, fill_opacity=1)
        linhas = VGroup(*[
            Line(LEFT * 0.28, RIGHT * 0.28, stroke_width=3, color=CINZA_LABEL)
            for _ in range(3)
        ]).arrange(DOWN, buff=0.17).move_to(folha.get_center() + UP * 0.2)
        corpo = RoundedRectangle(width=0.44, height=0.34, corner_radius=0.06,
                                 stroke_width=0, fill_color=LARANJA_ML,
                                 fill_opacity=1)
        argola = Arc(radius=0.13, start_angle=0, angle=PI, stroke_width=5,
                     color=LARANJA_ML).next_to(corpo, UP, buff=0)
        cadeado = VGroup(corpo, argola).move_to(folha.get_corner(DR))
        cadeado.set_z_index(2)
        return VGroup(folha, linhas, cadeado)

    def sua_propria_llm(self):
        self.limpar(0.4)

        # o dado sensível tenta ir para a nuvem de outra empresa e é barrado
        nuvem = self.nuvem().move_to(UP * 4.6)
        doc = self.documento().move_to(UP * 0.9)
        self.play(FadeIn(nuvem, shift=DOWN * 0.2), FadeIn(doc, shift=UP * 0.2),
                  run_time=0.4)
        xis = VGroup(Line(UL, DR), Line(UR, DL)).scale(0.3)
        xis.set_stroke(LARANJA_ML, width=9).move_to(UP * 3.3)
        self.play(doc.animate.move_to(UP * 2.2), run_time=0.3)
        self.play(FadeIn(xis, scale=2.0),
                  doc.animate(rate_func=wiggle).shift(RIGHT * 0.18),
                  run_time=0.35)
        self.play(doc.animate.move_to(UP * 0.9), run_time=0.25)

        # então ele fica em casa: a sua GPU, com a sua LLM
        gpu = RoundedRectangle(corner_radius=0.25, width=4.6, height=2.6,
                               color=AZUL_NEON, stroke_width=4,
                               fill_color=AZUL_NEON, fill_opacity=0.08)
        gpu.move_to(DOWN * 2.2)
        gpu_txt = texto("1 GPU", 40, AZUL_NEON, negrito=True)
        gpu_txt.next_to(gpu, DOWN, buff=0.22)
        self.play(FadeOut(VGroup(nuvem, xis), shift=UP * 0.4),
                  FadeIn(gpu, shift=UP * 0.3), FadeIn(gpu_txt), run_time=0.4)

        # o modelo: uma grade de pesos, cada um com um valor bem preciso
        sorteio = random.Random(3)
        pesos = VGroup(*[
            RoundedRectangle(corner_radius=0.05, width=0.44, height=0.44,
                             stroke_width=0, fill_color=ROXO_VIVO,
                             fill_opacity=sorteio.uniform(0.15, 1.0))
            for _ in range(48)
        ]).arrange_in_grid(rows=4, cols=12, buff=0.06).move_to(UP * 3.6)
        pesos_txt = texto("LLM", 44, ROXO_VIVO, negrito=True)
        pesos_txt.next_to(pesos, UP, buff=0.25)
        modelo = VGroup(pesos, pesos_txt)

        self.play(FadeOut(doc, scale=0.5, target_position=gpu.get_center()),
                  FadeIn(modelo, shift=DOWN * 0.3), run_time=0.45)
        self.play(Indicate(gpu, color=VERDE_MATRIX, scale_factor=1.04),
                  run_time=0.3)
        self.ate("quantiza")

        # inteiro ele não cabe na GPU...
        self.play(modelo.animate.shift(DOWN * 4.8), run_time=0.3)
        self.play(gpu.animate(rate_func=there_and_back).set_stroke(LARANJA_ML),
                  modelo.animate(rate_func=wiggle).shift(RIGHT * 0.14),
                  run_time=0.3)
        self.play(modelo.animate.shift(UP * 2.5), run_time=0.25)
        # ...quantizado, cada peso guarda menos níveis e o modelo encolhe
        niveis = (0.25, 0.6, 1.0)
        self.play(*[
            c.animate.set_fill(opacity=min(
                niveis, key=lambda n, o=c.get_fill_opacity(): abs(n - o)))
            for c in pesos
        ], run_time=0.25)
        self.play(pesos.animate.stretch(0.55, 0), run_time=0.35)
        self.play(FadeOut(pesos_txt),
                  pesos.animate.move_to(gpu.get_center()), run_time=0.4)

        # um comando no terminal e o modelo está no ar
        janela = RoundedRectangle(width=7.4, height=2.5, corner_radius=0.18,
                                  stroke_color=CINZA_LABEL, stroke_width=2,
                                  fill_color="#0B1220", fill_opacity=1)
        janela.move_to(UP * 3.9)
        botoes = VGroup(*[
            Dot(radius=0.08, color=c)
            for c in (LARANJA_ML, CINZA_LABEL, VERDE_MATRIX)
        ]).arrange(RIGHT, buff=0.14)
        botoes.move_to(janela.get_corner(UL) + RIGHT * 0.62 + DOWN * 0.35)
        comando = Text("$ vllm serve meu-modelo", font="Menlo", font_size=34,
                       color=BRANCO_SOFT)
        endereco = Text("http://localhost:8000/v1", font="Menlo",
                        font_size=30, color=VERDE_MATRIX)
        for linha in (comando, endereco):
            if linha.width > 6.5:
                linha.scale_to_fit_width(6.5)
        esquerda = janela.get_left()[0] + 0.45
        comando.move_to([esquerda, janela.get_center()[1] + 0.1, 0],
                        aligned_edge=LEFT)
        endereco.move_to([esquerda, janela.get_center()[1] - 0.6, 0],
                         aligned_edge=LEFT)
        terminal = VGroup(janela, botoes)

        self.play(Indicate(gpu, color=VERDE_MATRIX, scale_factor=1.04),
                  FadeIn(terminal, shift=DOWN * 0.2), run_time=0.4)
        self.play(AddTextLetterByLetter(comando, time_per_char=0.05))

        ondas = [
            Arc(radius=r, start_angle=50 * DEGREES, angle=80 * DEGREES,
                arc_center=gpu.get_top(), color=VERDE_MATRIX, stroke_width=6)
            for r in (0.5, 1.0, 1.5)
        ]

        def piscar(onda):
            onda.set_stroke(opacity=0)
            return UpdateFromAlphaFunc(
                onda,
                lambda m, a: m.set_stroke(opacity=there_and_back(a)),
                rate_func=linear)

        self.play(
            FadeIn(endereco, shift=UP * 0.1),
            gpu.animate.set_stroke(VERDE_MATRIX),
            LaggedStart(*[piscar(o) for o in ondas], lag_ratio=0.35),
            run_time=1.1,
        )
        self.remove(*ondas)
        self.ate("s3")
        return gpu, [terminal, comando, endereco, pesos, gpu_txt]

    # ------------------------------------- 3. a GPU por dentro: lote e fila
    def gpu_vira_grade(self, painel, gpu, some_depois):
        moldura = SurroundingRectangle(painel["grade"], color=AZUL_NEON,
                                       buff=0.1, corner_radius=0.1,
                                       stroke_width=3)
        self.play(*[FadeOut(m) for m in some_depois],
                  ReplacementTransform(gpu, moldura), run_time=0.9)
        colunas = [VGroup(*painel["grade"][t * VAGAS:(t + 1) * VAGAS])
                   for t in range(PASSOS)]
        self.play(LaggedStart(*[FadeIn(c, shift=UP * 0.2) for c in colunas],
                              lag_ratio=0.07), run_time=1.0)
        self.ate("pessoas")

        # as pessoas chegam e os primeiros pedidos entram na fila
        pessoas = VGroup(*[self.pessoa() for _ in range(9)])
        pessoas.arrange(RIGHT, buff=0.25).move_to(UP * 5.4)
        self.play(LaggedStart(*[FadeIn(g, shift=DOWN * 0.2) for g in pessoas],
                              lag_ratio=0.06),
                  FadeIn(painel["fila_txt"]), run_time=0.6)
        fila = painel["fila"].submobjects
        for q in fila[3:]:
            q.set_opacity(0)
        voos = [voar(fila[r], self.de_quem(pessoas, r), fila[r].get_center())
                for r in range(3)]
        self.play(LaggedStart(*voos, lag_ratio=0.35), run_time=1.7)

        brilho = moldura.copy().set_stroke(AZUL_NEON, 5, opacity=1)
        self.play(
            FadeIn(VGroup(painel["prontas_txt"], painel["prontas"],
                          painel["paradas_txt"], painel["paradas"])),
            Create(painel["cursor"]),
            ShowPassingFlash(brilho, time_width=0.5),
            FadeOut(moldura),
            run_time=1.0,
        )
        self.ate("s4")
        return pessoas

    @staticmethod
    def de_quem(pessoas, r):
        return pessoas[(r * 4) % len(pessoas)].get_center()

    # ------------------------------------------------- 4. o jeito antigo
    def jeito_antigo(self, painel, pessoas):
        fila = painel["fila"].submobjects
        PARADA = 7      # passo em que a animação congela para explicar a fila

        # problema 1: o lote só começa quando junta 4, e falta um
        self.ate("lote_fixo_ini")
        caixa = painel["caixa_lote"].copy()
        vazio = DashedVMobject(
            Square(side_length=0.27, color=CINZA_LABEL, stroke_width=2.5),
            num_dashes=8).move_to(fila[3].get_center())
        self.play(Create(caixa), FadeIn(vazio), run_time=0.6)
        self.ate("espera_lote")
        for _ in range(2):
            self.play(
                vazio.animate(rate_func=there_and_back).scale(1.45),
                painel["cursor"].animate(rate_func=there_and_back)
                                .set_stroke(opacity=0.15),
                run_time=1.0,
            )
        self.play(voar(fila[3], self.de_quem(pessoas, 3),
                       fila[3].get_center()),
                  FadeOut(vazio), run_time=0.8)
        self.play(Indicate(caixa, color=LARANJA_ML, scale_factor=1.15),
                  run_time=0.4)
        self.ate("comeca")

        cena = {}

        def fila_travada():
            # problema 2 já está na tela: as vagas paradas
            self.play(self.pulso_ociosas(painel), run_time=0.9)
            # o lote toma conta de todas as vagas até acabar
            self.ate("ocupa")
            cena["lote"] = SurroundingRectangle(
                VGroup(*painel["grade"][:8 * VAGAS]), color=LARANJA_ML,
                buff=0.06, corner_radius=0.1, stroke_width=4)
            self.play(Create(cena["lote"]), run_time=0.8)
            # problema 3: quem chegou depois forma fila...
            self.ate("fila")
            esperando = [fila[r] for t, rs in CHEGADAS.items() if t < PARADA
                         for r in rs]
            self.play(LaggedStart(*[
                q.animate(rate_func=there_and_back).shift(UP * 0.16)
                for q in esperando
            ], lag_ratio=0.08), run_time=1.3)
            self.ate("esperando")
            if painel.get("caixa") is not None:
                self.play(Indicate(painel["caixa"], color=LARANJA_ML,
                                   scale_factor=1.15), run_time=0.6)
            # ...e não entra nem com vaga livre
            self.ate("vaga_sobrando")
            volta = fila[4].get_center()
            tentativa = fila[4].copy().set_z_index(6)
            alvo = painel["centro"](0, PARADA)
            xis = VGroup(Line(UL, DR), Line(UR, DL)).scale(0.2)
            xis.set_stroke(LARANJA_ML, width=8).move_to(alvo).set_z_index(7)
            self.play(tentativa.animate.move_to(alvo), run_time=0.5)
            self.play(FadeIn(xis, scale=2.0),
                      tentativa.animate(rate_func=wiggle).shift(RIGHT * 0.1),
                      run_time=0.4)
            self.wait(0.2)
            self.play(tentativa.animate.move_to(volta), FadeOut(xis),
                      run_time=0.4)
            self.remove(tentativa)
            self.ate("troca")

        def lote_acabou():
            self.play(FadeOut(cena["lote"]), run_time=0.15)

        # os passos lentos enchem o tempo da fala até a parada
        lento = (MARCAS["fila_trava"] - 0.9 - self.renderer.time) / PARADA
        self.rodar(
            painel, EVENTOS_FIXO, lote_fixo=True,
            passo=lambda t: lento if t < PARADA else (0.9 if t == PARADA
                                                      else 0.2),
            origem=lambda r, destino: self.de_quem(pessoas, r),
            caixa=caixa, antes={PARADA: fila_travada, PARADA + 1: lote_acabou},
        )
        self.ate("s9")

    # -------------------------------------------- 5. continuous batching
    def continuous_batching(self, fixo, cont, pessoas):
        self.play(FadeOut(pessoas, shift=UP * 0.3), run_time=0.3)
        self.entrar_painel(cont, JA_NA_FILA)

        # antes a decisão era por lote inteiro...
        self.ate("por_lote")
        marca_lote = SurroundingRectangle(
            VGroup(*fixo["grade"][:8 * VAGAS]), color=LARANJA_ML, buff=0.06,
            corner_radius=0.1, stroke_width=4)
        self.play(Create(marca_lote), run_time=0.7)
        # ...agora é a cada token: uma coluna de cada vez
        self.ate("por_token")
        self.play(cont["cursor"].animate(rate_func=there_and_back)
                                .set_stroke(width=9), run_time=0.8)
        self.play(FadeOut(marca_lote), run_time=0.3)
        self.ate("s10")

        def olha_o_lote():
            self.ate("olha")
            self.play(cont["cursor"].animate(rate_func=there_and_back)
                                    .set_stroke(width=9), run_time=0.8)
            self.ate("sai")

        # cada pedido tem a sua própria faixa (o seu KV cache)
        faixas = VGroup(*[
            SurroundingRectangle(
                VGroup(*cont["grade"].submobjects[s::VAGAS]),
                color=AZUL_NEON, buff=0.0, corner_radius=0.08,
                stroke_width=2.5)
            for s in range(VAGAS)
        ])
        trocam = [s for _, s, t0, _ in EVENTOS_CONT if t0 == 6]

        def mostra_faixas():
            self.ate("contexto")
            self.play(LaggedStart(*[Create(f) for f in faixas],
                                  lag_ratio=0.25), run_time=1.4)
            # a memória do que cada um já gerou
            self.ate("memoria")
            rastros = [
                Line(cont["centro"](s, 0) + LEFT * CEL / 2,
                     cont["centro"](s, 5) + RIGHT * CEL / 2,
                     color=BRANCO_SOFT, stroke_width=6).set_z_index(6)
                for s in range(VAGAS)
            ]
            self.play(LaggedStart(*[ShowPassingFlash(r, time_width=0.6)
                                    for r in rastros], lag_ratio=0.2),
                      run_time=1.3)
            self.ate("troca_um")
            self.play(*[faixas[s].animate.set_stroke(VERDE_MATRIX, width=4.5)
                        for s in trocam], run_time=0.3)

        def tira_faixas():
            self.play(FadeOut(faixas), run_time=0.5)
            self.ate("s13")

        passos = {0: 1.1, 1: 1.1, 2: 1.1, 3: 1.1, 4: 0.7, 5: 0.9, 6: 1.3}
        self.rodar(
            cont, EVENTOS_CONT, lote_fixo=False,
            passo=lambda t: passos.get(t, 0.25),
            origem=lambda r, destino: destino + RIGHT * 1.2,
            antes={2: olha_o_lote, 6: mostra_faixas}, depois={6: tira_faixas},
        )

    # ------------------------------------------------------------ 6. fecho
    def fecho(self, fixo, cont):
        # embaixo a grade está cheia; em cima ainda tem gente na fila
        onda = LaggedStart(*[
            VGroup(*col).animate(rate_func=there_and_back).shift(UP * 0.16)
            for col in cont["colunas"] if col
        ], lag_ratio=0.07)
        sobrou = fixo["fila"].submobjects[fixo["admitidos"]:]
        ainda_na_fila = LaggedStart(*[
            q.animate(rate_func=there_and_back).shift(UP * 0.16)
            for q in sobrou
        ], lag_ratio=0.1)
        self.play(onda, self.pulso_ociosas(fixo), ainda_na_fila, run_time=1.2)

        self.ate("mesma_gpu")
        self.play(
            fixo["prontas"].animate.scale(1.6, about_edge=LEFT),
            cont["prontas"].animate.scale(1.6, about_edge=LEFT)
                           .set_color(VERDE_MATRIX),
            run_time=0.5,
        )
        self.play(Indicate(cont["prontas"], color=VERDE_MATRIX,
                           scale_factor=1.25), run_time=0.5)

        # de volta às pessoas: vários clientes recebendo juntos
        self.ate("clientes")
        self.limpar(0.4)
        servidor = self.servidor()
        cartoes = self.cartoes()
        self.play(
            FadeIn(servidor, shift=UP * 0.2),
            LaggedStart(*[FadeIn(c, scale=0.6) for c in cartoes],
                        lag_ratio=0.03),
            run_time=0.5,
        )
        self.rodadas_de_tokens(cartoes, servidor[0].get_top(), 0.25)
        self.ate("fim")

    # ---------------------------------------------------------------- painel
    def montar_painel(self, y_fila, cursor_coluna=False):
        x0 = -PASSOS * CEL / 2
        topo = y_fila - 0.42

        fila_txt = texto("fila", 28, CINZA_LABEL)
        fila_txt.move_to([x0, y_fila, 0], aligned_edge=LEFT)
        fila = VGroup(*[
            Square(side_length=0.27, stroke_width=0,
                   fill_color=COR[r], fill_opacity=0.95)
            for r in range(len(FILA))
        ]).arrange(RIGHT, buff=0.1)
        fila.next_to(fila_txt, RIGHT, buff=0.25)
        caixa_lote = SurroundingRectangle(
            VGroup(*fila[:VAGAS]), color=LARANJA_ML, buff=0.09,
            corner_radius=0.06, stroke_width=3)

        def centro(vaga, passo):
            return np.array([x0 + (passo + 0.5) * CEL,
                             topo - (vaga + 0.5) * CEL, 0.0])

        grade = VGroup(*[
            Square(side_length=CEL * 0.86, stroke_color=CINZA_LABEL,
                   stroke_width=1.2, stroke_opacity=0.28).move_to(centro(s, t))
            for t in range(PASSOS) for s in range(VAGAS)
        ])

        y_cont = topo - VAGAS * CEL - 0.42
        prontas_txt = texto("respostas prontas:", 27, CINZA_LABEL)
        prontas_txt.move_to([x0, y_cont, 0], aligned_edge=LEFT)
        prontas = texto("0", 31, BRANCO_SOFT, negrito=True)
        prontas.next_to(prontas_txt, RIGHT, buff=0.18)

        largura_num = texto("00", 31, negrito=True).width
        paradas_txt = texto("vagas paradas:", 27, CINZA_LABEL)
        paradas_txt.move_to([-x0 - largura_num - 0.18, y_cont, 0],
                            aligned_edge=RIGHT)
        paradas = texto("0", 31, LARANJA_ML, negrito=True)
        paradas.next_to(paradas_txt, RIGHT, buff=0.18)

        if cursor_coluna:
            # a "lupa" do agendador: a coluna do token que está sendo gerado
            cursor = RoundedRectangle(
                corner_radius=0.08, width=CEL, height=VAGAS * CEL + 0.1,
                color=VERDE_MATRIX, stroke_width=3.5)
            cursor.move_to([x0 + 0.5 * CEL, topo - VAGAS * CEL / 2, 0])
        else:
            cursor = Line([x0, topo + 0.08, 0],
                          [x0, topo - VAGAS * CEL - 0.08, 0],
                          color=BRANCO_SOFT, stroke_width=3)
        cursor.set_z_index(5)

        return {
            "fila_txt": fila_txt, "fila": fila, "grade": grade,
            "centro": centro, "cursor": cursor, "caixa_lote": caixa_lote,
            "cursor_coluna": cursor_coluna,
            "prontas": prontas, "prontas_txt": prontas_txt,
            "paradas": paradas, "paradas_txt": paradas_txt, "x0": x0,
            "ociosas": [], "colunas": [[] for _ in range(PASSOS)],
        }

    def entrar_painel(self, painel, visiveis):
        """A grade entra em onda; só quem já chegou aparece na fila."""
        colunas = [VGroup(*painel["grade"][t * VAGAS:(t + 1) * VAGAS])
                   for t in range(PASSOS)]
        self.play(LaggedStart(*[FadeIn(c, shift=UP * 0.2) for c in colunas],
                              lag_ratio=0.07), run_time=0.8)
        fila = painel["fila"].submobjects
        for q in fila[visiveis:]:
            q.set_opacity(0)
        self.play(
            FadeIn(painel["fila_txt"]),
            LaggedStart(*[FadeIn(q, shift=LEFT * 0.8, scale=0.3)
                          for q in fila[:visiveis]], lag_ratio=0.15),
            FadeIn(VGroup(painel["prontas_txt"], painel["prontas"],
                          painel["paradas_txt"], painel["paradas"])),
            Create(painel["cursor"]),
            run_time=0.9,
        )

    def pulso_ociosas(self, painel):
        return LaggedStart(*[
            c.animate(rate_func=there_and_back).set_fill(opacity=0.95)
            for c in painel["ociosas"]
        ], lag_ratio=0.03)

    def rodar(self, painel, eventos, lote_fixo, passo, origem,
              caixa=None, antes=None, depois=None):
        """Roda os PASSOS da simulação.

        passo(t)            -> duração do passo t, em segundos
        origem(r, destino)  -> de onde o pedido r vem voando para a fila
        antes / depois      -> {passo: função} para pausar e explicar algo
        """
        comeca = {(s, t0): (r, t0 + n) for r, s, t0, n in eventos}
        ativo = [None] * VAGAS
        fila = painel["fila"].submobjects
        passo_fila = fila[1].get_x() - fila[0].get_x()
        prontas = paradas = admitidos = 0
        voando = []        # últimas células de pedidos que acabaram de terminar
        estourar = False   # o contador pulsa no passo seguinte à chegada
        marcar_lote = False

        def anims_saida():
            """Quem terminou solta um brilho e voa para o contador."""
            anims = []
            for cel in voando:
                cor = cel.get_fill_color()
                fantasma = cel.copy().set_z_index(4)
                anims.append(FadeOut(
                    fantasma, scale=0.4,
                    target_position=painel["prontas"].get_center()))
                anims.append(Flash(
                    cel.get_center(), color=cor, line_length=0.14,
                    num_lines=8, flash_radius=CEL * 0.55,
                    line_stroke_width=2.5))
            if estourar:
                anims.append(painel["prontas"]
                             .animate(rate_func=there_and_back).scale(1.6))
            return anims

        for t in range(PASSOS):
            if antes and t in antes:
                antes[t]()

            anims, terminou, aneis, novos = [], [], [], 0
            for s in range(VAGAS):
                entrou = (s, t) in comeca
                if entrou:
                    ativo[s] = comeca[(s, t)]
                if ativo[s] and t < ativo[s][1]:
                    r, fim = ativo[s]
                    cel = RoundedRectangle(
                        corner_radius=0.06, width=CEL * 0.86,
                        height=CEL * 0.86, stroke_width=0,
                        fill_color=COR[r], fill_opacity=0.95,
                    ).move_to(painel["centro"](s, t))
                    painel["colunas"][t].append(cel)
                    if entrou:
                        anims.append(ReplacementTransform(
                            fila[r], cel, path_arc=-PI / 2.5))
                        novos += 1
                        if not lote_fixo and t > 0:
                            # a vaga acabou de ser reaproveitada
                            anel = Square(side_length=CEL * 1.2)
                            anel.move_to(cel.get_center())
                            anel.set_stroke(BRANCO_SOFT, 3.5, opacity=0)
                            anel.set_z_index(6)
                            aneis.append(anel)
                            anims.append(
                                anel.animate(rate_func=there_and_back)
                                    .set_stroke(opacity=1))
                    else:
                        anims.append(FadeIn(cel, scale=0.4))
                    if fim == t + 1:
                        terminou.append(cel)
                else:
                    cel = RoundedRectangle(
                        corner_radius=0.06, width=CEL * 0.86,
                        height=CEL * 0.86, stroke_color=LARANJA_ML,
                        stroke_width=2, stroke_opacity=0.75,
                        fill_color=LARANJA_ML, fill_opacity=0.32,
                    ).move_to(painel["centro"](s, t))
                    painel["ociosas"].append(cel)
                    anims.append(FadeIn(cel, scale=1.5))
                    paradas += 1

            # quem chega neste passo voa para o lugar dele na fila
            chegando = CHEGADAS.get(t, [])
            desloc = LEFT * novos * passo_fila
            for r in chegando:
                destino = fila[r].get_center() + desloc
                anims.append(voar(fila[r], origem(r, destino), destino))

            if novos:
                # a fila anda para a frente
                admitidos += novos
                andam = [q for i, q in enumerate(fila)
                         if i >= admitidos and i not in chegando]
                if andam:
                    anims.append(VGroup(*andam).animate.shift(desloc))
                if caixa is not None:
                    anims.append(FadeOut(caixa))
                    caixa = None
                marcar_lote = lote_fixo and len(fila) - admitidos >= VAGAS
            elif marcar_lote:
                # lote fixo: os próximos 4 ficam presos esperando o lote acabar
                caixa = painel["caixa_lote"].copy()
                anims.append(Create(caixa))
                marcar_lote = False

            anims += anims_saida()
            if painel["cursor_coluna"]:
                anims.append(painel["cursor"].animate(rate_func=rush_from)
                             .set_x(painel["x0"] + (t + 0.5) * CEL))
            else:
                anims.append(painel["cursor"].animate(rate_func=linear)
                             .set_x(painel["x0"] + (t + 1) * CEL))
            self.play(*anims, run_time=passo(t))
            self.remove(*aneis)
            painel["caixa"], painel["admitidos"] = caixa, admitidos

            prontas += len(voando)
            estourar = bool(voando)
            voando = terminou
            self.atualizar_contadores(painel, prontas, paradas)

            if depois and t in depois:
                depois[t]()

        # solta quem terminou no último passo
        finais = [FadeOut(painel["cursor"])]
        if caixa is not None:
            finais.append(FadeOut(caixa))
        self.play(*anims_saida(), *finais, run_time=passo(PASSOS - 1))
        prontas += len(voando)
        estourar, voando = bool(voando), []
        self.atualizar_contadores(painel, prontas, paradas)
        if estourar:
            self.play(*anims_saida(), run_time=0.3)
        return prontas

    def atualizar_contadores(self, painel, prontas, paradas):
        novo = texto(str(prontas), 31, BRANCO_SOFT, negrito=True)
        novo.next_to(painel["prontas_txt"], RIGHT, buff=0.18)
        painel["prontas"].become(novo)

        novo = texto(str(paradas), 31, LARANJA_ML, negrito=True)
        novo.next_to(painel["paradas_txt"], RIGHT, buff=0.18)
        painel["paradas"].become(novo)
