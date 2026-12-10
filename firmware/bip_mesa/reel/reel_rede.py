"""Reel 9:16 — como a rede dos gestos funciona, em nove cenas curtas que acompanham a narração.

Cada cena dura exatamente o trecho da fala que ela ilustra (DURACAO, em quadros a 30 fps) mais uma sobra parada
no fim, para o corte no editor não cair num quadro preto.

Renderizar tudo (nesta pasta):
    for c in Rede1 Rede2 Rede3 Rede4 Rede5 Rede6 Rede7 Rede8 Rede9; do manim -qh reel_rede.py $c --format mp4; done

REEL_RASCUNHO=1 renderiza pequeno e rápido, só para conferir.
"""

import os

import numpy as np
from manim import *

AZUL_NEON = "#4FD1C5"
ROXO_VIVO = "#F4F4F0"
LARANJA_ML = "#F87171"
VERDE_MATRIX = "#F5A546"
BRANCO_SOFT = "#F4F4F0"
CINZA_LABEL = "#C3C7CD"
CINZA_FIO = "#8A9099"

RASCUNHO = bool(os.environ.get("REEL_RASCUNHO"))
config.pixel_width = 270 if RASCUNHO else 1080
config.pixel_height = 480 if RASCUNHO else 1920
config.frame_rate = 10 if RASCUNHO else 30
config.frame_height = 16.0
config.frame_width = 9.0
config.background_color = BLACK

FONTE = "Helvetica Neue"
SOBRA = 0.5  # segundos parados depois do fim de cada cena
# quadros (30 fps) de cada cena, pelos tempos da narração
DURACAO = {1: 109, 2: 132, 3: 129, 4: 159, 5: 150, 6: 102, 7: 165, 8: 202, 9: 116}
TOPO = 4.7  # onde fica a legenda de cima (abaixo da interface do Instagram)
BASE = -3.9  # onde fica a de baixo

NOMES = ["círculo", "L", "Z", "V", "triângulo", "risco →", "risco ←", "risco ↑", "risco ↓", "nada"]
Z = [(-0.42, 0.42), (0.42, 0.42), (-0.42, -0.42), (0.42, -0.42)]


def texto(conteudo, tamanho, cor=BRANCO_SOFT, peso=NORMAL):
    return Text(conteudo, font=FONTE, font_size=tamanho, color=cor, weight=peso)


def contador(tracker, tamanho, cor, onde, milhar=False):
    """Um número em Text que acompanha o tracker (o Integer do Manim precisa de LaTeX)."""
    def faz():
        n = int(round(tracker.get_value()))
        return texto(f"{n:,}".replace(",", ".") if milhar else str(n), tamanho, cor, BOLD).move_to(onde)
    return always_redraw(faz)


def caminho(vertices, n=70, tremor=0.0, semente=1):
    """n pontos ao longo dos vértices, com um tremor de mão."""
    v = np.array(vertices, float)
    trecho = np.r_[0, np.cumsum(np.hypot(*np.diff(v, axis=0).T))]
    s = np.linspace(0, trecho[-1], n)
    p = np.c_[np.interp(s, trecho, v[:, 0]), np.interp(s, trecho, v[:, 1])]
    if tremor:
        ruido = np.random.default_rng(semente).normal(0, tremor, p.shape)
        ruido = np.c_[np.convolve(ruido[:, 0], np.ones(4) / 4, "same"), np.convolve(ruido[:, 1], np.ones(4) / 4, "same")]
        p = p + ruido
    return p


def reamostra(p, n=16):
    trecho = np.r_[0, np.cumsum(np.hypot(*np.diff(p, axis=0).T))]
    s = np.linspace(0, trecho[-1], n)
    return np.c_[np.interp(s, trecho, p[:, 0]), np.interp(s, trecho, p[:, 1])]


def linha(p, cor, lado=1.0, centro=ORIGIN, largura=5.0, opacidade=1.0):
    m = VMobject(stroke_color=cor, stroke_width=largura, stroke_opacity=opacidade)
    m.set_points_as_corners([np.array(centro) + np.array([x * lado, y * lado, 0.0]) for x, y in p])
    return m


def pontos(p, cor, lado=1.0, centro=ORIGIN, raio=0.07):
    return VGroup(*[Dot(np.array(centro) + np.array([x * lado, y * lado, 0.0]), radius=raio, color=cor) for x, y in p])


def coluna(n, x, altura, cor, raio=0.07):
    ys = np.linspace(altura / 2, -altura / 2, n)
    return VGroup(*[Dot([x, y, 0], radius=raio, color=cor) for y in ys])


def fios(a, b, quantos, semente, opacidade=0.35):
    rng = np.random.default_rng(semente)
    grupo = VGroup()
    for _ in range(quantos):
        i, j = rng.integers(len(a)), rng.integers(len(b))
        grupo.add(Line(a[i].get_center(), b[j].get_center(), stroke_width=1.2, stroke_color=CINZA_FIO,
                       stroke_opacity=opacidade))
    return grupo


def rede(centro=ORIGIN, largura=6.4, altura=6.0, saida=True):
    """As camadas 33-24-16(-10) como colunas de pontos, e os fios entre elas."""
    tamanhos = [33, 24, 16] + ([10] if saida else [])
    cores = [AZUL_NEON, ROXO_VIVO, ROXO_VIVO, VERDE_MATRIX]
    xs = np.linspace(-largura / 2, largura / 2, len(tamanhos))
    colunas = [coluna(n, x, altura * (0.55 + 0.45 * n / 33), cor, raio=0.055 if n > 20 else 0.07)
               for n, x, cor in zip(tamanhos, xs, cores)]
    colunas[0][-1].set_color(LARANJA_ML)  # a entrada do tamanho
    ligacoes = [fios(colunas[i], colunas[i + 1], 70, semente=i) for i in range(len(colunas) - 1)]
    grupo = VGroup(*ligacoes, *colunas).shift(centro)
    return grupo, colunas, ligacoes, tamanhos


class Cena(Scene):
    numero = 0

    def fecha(self):
        """Espera até a cena ter a duração da fala, mais a sobra."""
        falta = DURACAO[self.numero] / 30 + SOBRA - self.renderer.time
        if falta > 0.02:
            self.wait(falta)


class Rede1(Cena):
    """O modelo é uma rede neural bem simples que roda no próprio ESP32."""

    numero = 1

    def construct(self):
        camadas = [coluna(n, x, h, cor, raio=0.11) for n, x, h, cor in
                   [(5, -1.6, 3.2, AZUL_NEON), (4, 0, 2.4, ROXO_VIVO), (3, 1.6, 1.6, VERDE_MATRIX)]]
        lig = VGroup(*[Line(a.get_center(), b.get_center(), stroke_width=1.6, stroke_color=CINZA_FIO)
                       for c0, c1 in zip(camadas, camadas[1:]) for a in c0 for b in c1])
        mini = VGroup(lig, *camadas).move_to([0, 1.9, 0])
        nome = texto("rede neural bem simples", 46, BRANCO_SOFT, BOLD).move_to([0, TOPO, 0])

        chip = RoundedRectangle(width=3.4, height=1.7, corner_radius=0.12, stroke_color=AZUL_NEON, stroke_width=4)
        chip.move_to([0, -2.3, 0])
        pinos = VGroup(*[Line([x, s * 0.85, 0], [x, s * 1.15, 0], stroke_color=AZUL_NEON, stroke_width=4)
                         for x in np.linspace(-1.4, 1.4, 9) for s in (-1, 1)]).shift(chip.get_center())
        rotulo = texto("ESP32", 44, AZUL_NEON, BOLD).move_to(chip.get_center())
        legenda = texto("roda na própria placa", 38, CINZA_LABEL).next_to(chip, DOWN, buff=0.75)

        self.play(Create(lig, run_time=0.8),
                  LaggedStart(*[FadeIn(c, scale=0.5) for c in camadas], lag_ratio=0.25, run_time=0.8))
        self.play(FadeIn(nome, shift=UP * 0.2), run_time=0.4)
        self.wait(0.35)
        self.play(Create(chip), Create(pinos), FadeIn(rotulo), run_time=0.6)
        self.play(mini.animate.scale(0.5).move_to(chip.get_center() + UP * 2.3), FadeIn(legenda),
                  run_time=0.6)
        self.play(Indicate(chip, color=VERDE_MATRIX, scale_factor=1.06), run_time=0.5)
        self.fecha()


class Rede2(Cena):
    """Quando a minha mão para, vai se mexendo e para de novo, o trecho vira um gesto."""

    numero = 2

    def construct(self):
        lado, centro = 5.6, np.array([0, 0.6, 0])
        area = Square(side_length=lado * 1.15, stroke_color=CINZA_FIO, stroke_width=2).move_to(centro)
        p = caminho(Z, 90, tremor=0.012)
        tr = linha(p, AZUL_NEON, lado, centro, largura=7)
        dedo = Dot(tr.get_start(), radius=0.2, color=BRANCO_SOFT)
        onda = Circle(radius=0.2, stroke_color=LARANJA_ML, stroke_width=4).move_to(dedo)
        etapas = VGroup(texto("parou", 44, LARANJA_ML, BOLD), texto("mexeu", 44, AZUL_NEON, BOLD),
                        texto("parou", 44, LARANJA_ML, BOLD)).arrange(RIGHT, buff=0.9).move_to([0, TOPO, 0])
        for e in etapas:
            e.set_opacity(0.25)
        fim = texto("esse trecho é um gesto", 46, BRANCO_SOFT, BOLD).move_to([0, BASE, 0])

        self.play(FadeIn(area), FadeIn(dedo, scale=0.4), FadeIn(etapas), run_time=0.3)
        self.play(etapas[0].animate.set_opacity(1), onda.animate.scale(2.6).set_stroke(opacity=0), run_time=0.7)
        self.add(tr, dedo)
        self.play(etapas[1].animate.set_opacity(1), Create(tr, rate_func=smooth), MoveAlongPath(dedo, tr, rate_func=smooth),
                  run_time=1.6)
        onda2 = Circle(radius=0.2, stroke_color=LARANJA_ML, stroke_width=4).move_to(dedo)
        self.play(etapas[2].animate.set_opacity(1), onda2.animate.scale(2.6).set_stroke(opacity=0), run_time=0.7)
        self.play(FadeOut(dedo), tr.animate.set_stroke(color=VERDE_MATRIX), FadeIn(fim, shift=UP * 0.2), run_time=0.5)
        self.fecha()


class Rede3(Cena):
    """Eu pego esse traço e reduzo a 16 pontos igualmente espaçados."""

    numero = 3

    def construct(self):
        lado, centro = 5.6, np.array([0, 0.6, 0])
        bruto = caminho(Z, 90, tremor=0.012)
        tr = linha(bruto, VERDE_MATRIX, lado, centro, largura=7)
        muitos = pontos(bruto, VERDE_MATRIX, lado, centro, raio=0.05)
        p16 = reamostra(bruto)
        dezesseis = pontos(p16, AZUL_NEON, lado, centro, raio=0.16)
        fino = linha(p16, AZUL_NEON, lado, centro, largura=2.5, opacidade=0.5)
        antes = texto("o traço que o sensor leu", 40, CINZA_LABEL).move_to([0, TOPO, 0])
        quantos = ValueTracker(90)
        conta = contador(quantos, 96, AZUL_NEON, [-1.3, BASE, 0])
        unidade = texto("pontos", 54, BRANCO_SOFT, BOLD).move_to([1.0, BASE, 0])
        depois = texto("igualmente espaçados", 40, CINZA_LABEL).move_to([0, TOPO, 0])

        self.add(tr)
        self.play(FadeIn(antes), FadeIn(muitos, lag_ratio=0.02), FadeIn(conta), FadeIn(unidade), run_time=0.7)
        self.wait(0.5)
        self.play(FadeOut(tr), ReplacementTransform(muitos, dezesseis), FadeIn(fino),
                  quantos.animate.set_value(16), FadeOut(antes), run_time=1.3)
        self.play(FadeIn(depois), LaggedStart(*[Indicate(d, color=BRANCO_SOFT, scale_factor=1.5) for d in dezesseis],
                                               lag_ratio=0.08), run_time=1.3)
        self.fecha()


class Rede4(Cena):
    """Centralizo e divido pelo tamanho: não importa se eu desenhe grande, pequeno ou no canto."""

    numero = 4

    def construct(self):
        p16 = reamostra(caminho(Z, 90, tremor=0.012))
        lado = 2.5
        xs = [-2.95, 0, 2.95]
        ajustes = [(0.95, (0, 0)), (0.38, (0.05, -0.1)), (0.45, (0.26, 0.26))]
        nomes = ["grande", "pequeno", "no canto"]
        quadros, gestos, rotulos = VGroup(), [], VGroup()
        for x, (escala, (dx, dy)), nome in zip(xs, ajustes, nomes):
            c = np.array([x, 2.6, 0])
            quadros.add(Square(side_length=lado, stroke_color=CINZA_FIO, stroke_width=2).move_to(c))
            q = p16 * escala + np.array([dx, dy])
            gestos.append(VGroup(linha(q, AZUL_NEON, lado, c, largura=3, opacidade=0.5),
                                 pontos(q, AZUL_NEON, lado, c, raio=0.07)))
            rotulos.add(texto(nome, 36, CINZA_LABEL).next_to(quadros[-1], UP, buff=0.3))
        alvo_c = np.array([0, -2.0, 0])
        moldura = Square(side_length=3.6, stroke_color=VERDE_MATRIX, stroke_width=3).move_to(alvo_c)
        legenda = texto("centralizo e divido pelo tamanho", 38, BRANCO_SOFT, BOLD).next_to(moldura, UP, buff=0.4)
        final = texto("vira o mesmo desenho", 44, VERDE_MATRIX, BOLD).next_to(moldura, DOWN, buff=0.45)

        self.play(FadeIn(quadros), run_time=0.25)
        for g, r in zip(gestos, rotulos):
            self.play(FadeIn(g, scale=0.7), FadeIn(r), run_time=0.45)
            self.wait(0.15)
        self.play(FadeIn(moldura), FadeIn(legenda), run_time=0.4)
        for g in gestos:
            alvo = VGroup(linha(p16, VERDE_MATRIX, 3.2, alvo_c, largura=4, opacidade=0.6),
                          pontos(p16, VERDE_MATRIX, 3.2, alvo_c, raio=0.1))
            self.play(TransformFromCopy(g, alvo), run_time=0.55)
        self.play(FadeIn(final, shift=UP * 0.2), run_time=0.35)
        self.fecha()


class Rede5(Cena):
    """Esses 16 pontos em XY, mais o tamanho do gesto, são as 33 entradas para a rede."""

    numero = 5

    def construct(self):
        p16 = reamostra(caminho(Z, 90, tremor=0.012))
        c = np.array([0, 3.0, 0])
        gesto = VGroup(linha(p16, AZUL_NEON, 3.2, c, largura=3, opacidade=0.5), pontos(p16, AZUL_NEON, 3.2, c, raio=0.1))
        moldura = Square(side_length=3.7, stroke_color=CINZA_FIO, stroke_width=2).move_to(c)
        medida = DoubleArrow([-1.85, 0.75, 0], [1.85, 0.75, 0], color=LARANJA_ML, stroke_width=4, buff=0,
                             max_tip_length_to_length_ratio=0.06)
        # as 33 entradas como uma faixa de casas: 32 azuis (x, y de cada ponto) e uma laranja (o tamanho)
        casas = VGroup(*[Square(side_length=0.36, stroke_width=1.5, stroke_color=AZUL_NEON, fill_color=AZUL_NEON,
                                fill_opacity=0.25) for _ in range(33)])
        casas.arrange_in_grid(rows=3, cols=11, buff=0.1).move_to([0, -1.6, 0])
        casas[32].set_stroke(LARANJA_ML).set_fill(LARANJA_ML, opacity=0.6)
        conta_a = texto("16 pontos × (x, y)", 42, AZUL_NEON, BOLD)
        conta_b = texto("+ tamanho", 42, LARANJA_ML, BOLD)
        conta = VGroup(conta_a, conta_b).arrange(RIGHT, buff=0.35).next_to(casas, UP, buff=0.5)
        total = texto("33 entradas", 64, BRANCO_SOFT, BOLD).next_to(casas, DOWN, buff=0.6)

        self.play(FadeIn(moldura), FadeIn(gesto), run_time=0.3)
        self.play(FadeIn(conta_a), LaggedStart(*[TransformFromCopy(gesto[1][i // 2], casas[i]) for i in range(32)],
                                                lag_ratio=0.03), run_time=1.9)
        self.wait(0.3)
        self.play(GrowFromCenter(medida), run_time=0.3)
        self.play(FadeIn(conta_b), TransformFromCopy(medida, casas[32]), run_time=0.6)
        self.wait(0.25)
        self.play(FadeIn(total, shift=UP * 0.2), casas.animate.set_fill(opacity=0.5), run_time=0.4)
        self.fecha()


class Rede6(Cena):
    """Ela tem duas camadas escondidas de 24 e 16 neurônios."""

    numero = 6

    def construct(self):
        grupo, colunas, ligacoes, tamanhos = rede(centro=[0, 0.8, 0], largura=5.2, saida=False)
        numeros = VGroup(*[texto(str(n), 56, cor, BOLD).next_to(col, DOWN, buff=0.45)
                           for n, col, cor in zip(tamanhos, colunas, [AZUL_NEON, ROXO_VIVO, ROXO_VIVO])])
        numeros.set_y(min(m.get_y() for m in numeros))
        nomes = VGroup(texto("entradas", 30, CINZA_LABEL).next_to(numeros[0], DOWN, buff=0.2),
                       texto("camadas escondidas", 30, CINZA_LABEL).next_to(VGroup(numeros[1], numeros[2]), DOWN, buff=0.2))
        titulo = texto("duas camadas escondidas", 44, BRANCO_SOFT, BOLD).move_to([0, TOPO, 0])

        self.play(FadeIn(colunas[0], lag_ratio=0.02), FadeIn(numeros[0]), FadeIn(nomes[0]), run_time=0.35)
        self.wait(0.25)
        self.play(FadeIn(titulo), Create(ligacoes[0], lag_ratio=0.01), FadeIn(colunas[1], lag_ratio=0.03),
                  FadeIn(numeros[1]), run_time=0.9)
        self.play(Create(ligacoes[1], lag_ratio=0.01), FadeIn(colunas[2], lag_ratio=0.05), FadeIn(numeros[2]),
                  FadeIn(nomes[1]), run_time=0.9)
        self.fecha()


def barras(prob, y_topo, destaque):
    """As dez saídas como barras: nome à esquerda, barra, porcentagem no vencedor."""
    linhas = VGroup()
    for i, (nome, p) in enumerate(zip(NOMES, prob)):
        y = y_topo - i * 0.52
        cor = (LARANJA_ML if i == 9 else VERDE_MATRIX) if i == destaque else CINZA_LABEL
        rot = texto(nome, 28, cor if i == destaque else CINZA_LABEL).move_to([-2.2, y, 0], aligned_edge=RIGHT)
        trilho = Line([-1.9, y, 0], [2.3, y, 0], stroke_width=10, stroke_color=CINZA_FIO, stroke_opacity=0.5)
        barra = Line([-1.9, y, 0], [-1.9 + 4.2 * max(p, 0.012), y, 0], stroke_width=10, stroke_color=cor)
        linhas.add(VGroup(rot, trilho, barra))
    return linhas


class Rede7(Cena):
    """A saída dessa rede vai me dar a probabilidade de cada um dos nove gestos, mais uma classe: nada."""

    numero = 7

    def construct(self):
        grupo, colunas, ligacoes, _ = rede(centro=[0, 3.2, 0], largura=6.2, altura=3.6)
        titulo = texto("a saída: uma probabilidade por gesto", 36, CINZA_LABEL).next_to(grupo, DOWN, buff=0.35)
        prob = [0.01, 0.01, 0.97, 0.004, 0.0, 0.0, 0.003, 0.0, 0.0, 0.003]
        linhas = barras(prob, 0.2, destaque=2)
        nove = linhas[:9]
        nada = linhas[9]
        chave9 = texto("9 gestos", 34, VERDE_MATRIX, BOLD).rotate(-PI / 2).move_to([3.95, nove.get_y(), 0])
        chave1 = texto("+ nada", 34, LARANJA_ML, BOLD).next_to(nada, RIGHT, buff=0.35)
        pct = texto("97%", 36, VERDE_MATRIX, BOLD).next_to(linhas[2][1], RIGHT, buff=0.2)

        self.add(*ligacoes[:2], *colunas[:3])
        self.play(Create(ligacoes[2], lag_ratio=0.01), FadeIn(colunas[3], lag_ratio=0.08), FadeIn(titulo), run_time=0.7)
        self.play(LaggedStart(*[FadeIn(l[0]) for l in nove], lag_ratio=0.08),
                  LaggedStart(*[FadeIn(l[1]) for l in nove], lag_ratio=0.08), run_time=1.1)
        self.play(*[ShowPassingFlash(l.copy().set_stroke(AZUL_NEON, width=2.5, opacity=1), time_width=0.5)
                    for lig in ligacoes for l in lig[::2]], run_time=0.7)
        self.play(*[GrowFromPoint(l[2], l[2].get_start()) for l in nove], FadeIn(chave9), run_time=0.6)
        self.play(FadeIn(pct), Indicate(linhas[2][0], color=VERDE_MATRIX), run_time=0.45)
        self.wait(0.35)
        self.play(FadeIn(nada[0].set_color(LARANJA_ML)), FadeIn(nada[1]), FadeIn(nada[2]), FadeIn(chave1, shift=LEFT * 0.2),
                  run_time=0.5)
        self.play(Indicate(nada[0], color=LARANJA_ML, scale_factor=1.25), run_time=0.5)
        self.fecha()


class Rede8(Cena):
    """A classe nada elimina os falsos positivos: a mão passando perto, a gata pulando."""

    numero = 8

    def construct(self):
        rng = np.random.default_rng(4)
        rabisco = np.cumsum(rng.normal(0, 0.09, (60, 2)), axis=0)
        rabisco = (rabisco - rabisco.mean(0)) / np.ptp(rabisco, axis=0).max()
        t = np.linspace(-1.2, 1.0, 50)
        passada = np.c_[t * 0.45, 0.35 * np.cos(t * 1.3) - 0.2]
        salto = np.c_[np.linspace(-0.45, 0.45, 50), 0.4 * np.abs(np.sin(np.linspace(0, 3 * PI, 50))) - 0.25]
        casos = [("um rabisco", rabisco), ("a mão passando perto", passada), ("a gata pulando", salto)]
        c = np.array([0, 1.7, 0])
        moldura = Square(side_length=4.0, stroke_color=CINZA_FIO, stroke_width=2).move_to(c)
        titulo = texto("e o que não é gesto?", 44, BRANCO_SOFT, BOLD).move_to([0, TOPO + 0.5, 0])
        seta = Arrow([0, -0.55, 0], [0, -1.55, 0], color=CINZA_LABEL, stroke_width=5, buff=0)
        caixa = RoundedRectangle(width=3.6, height=1.3, corner_radius=0.2, stroke_color=LARANJA_ML, stroke_width=4)
        caixa.move_to([0, -2.45, 0])
        nada = texto("nada", 64, LARANJA_ML, BOLD).move_to(caixa.get_center())
        acao = texto("nenhum atalho dispara", 38, CINZA_LABEL).next_to(caixa, DOWN, buff=0.45)

        self.play(FadeIn(titulo), FadeIn(moldura), run_time=0.3)
        anterior = None
        for i, (nome, p) in enumerate(casos):
            tr = linha(p, LARANJA_ML if i == 0 else BRANCO_SOFT, 3.3, c, largura=6)
            rot = texto(nome, 38, CINZA_LABEL).next_to(moldura, UP, buff=0.3)
            sai = [FadeOut(anterior[0]), FadeOut(anterior[1])] if anterior else []
            self.play(*sai, Create(tr), FadeIn(rot), run_time=0.75)
            if i == 0:
                self.play(GrowArrow(seta), run_time=0.3)
                self.play(Create(caixa), FadeIn(nada, scale=0.6), run_time=0.45)
                self.wait(0.55)
            else:
                self.play(Indicate(nada, color=BRANCO_SOFT, scale_factor=1.15), run_time=0.45)
                self.wait(0.5 if i == 1 else 0.2)
            anterior = (tr, rot)
            if i == 1:
                self.play(FadeIn(acao), run_time=0.3)
        self.fecha()


class Rede9(Cena):
    """No total essa rede gerou menos que 1400 pesos, que deu em torno de 5 kB."""

    numero = 9

    def construct(self):
        grupo, colunas, ligacoes, _ = rede(centro=[0, 2.9, 0], largura=6.0, altura=3.4)
        grupo.set_opacity(0.55)
        quantos = ValueTracker(0)
        conta = contador(quantos, 150, BRANCO_SOFT, [0, -0.6, 0], milhar=True)
        pesos = texto("pesos", 56, CINZA_LABEL).move_to([0, -2.0, 0])
        chip = RoundedRectangle(width=4.6, height=1.5, corner_radius=0.2, stroke_color=AZUL_NEON, stroke_width=4)
        chip.move_to([0, -3.9, 0])
        tamanho = texto("≈ 5 kB", 60, AZUL_NEON, BOLD).move_to(chip.get_center())

        self.play(FadeIn(grupo), FadeIn(pesos), run_time=0.3)
        self.add(conta)
        self.play(quantos.animate.set_value(1386), run_time=1.3, rate_func=rush_from)
        self.wait(0.3)
        self.play(Create(chip), FadeIn(tamanho, scale=0.7), run_time=0.5)
        self.play(Indicate(tamanho, color=VERDE_MATRIX, scale_factor=1.1), run_time=0.5)
        self.fecha()
