"""Reel 9:16 — o dataset dos gestos da mesa: a coleta e a geração sintética.

Renderizar (nesta pasta):
    manim -qh reel_dataset.py DatasetGestos --format mp4

Os traços azuis ("coleta") e a contagem deles vêm de dados/gestos_reais.csv, os gestos que você gravou no modo
"Ensinar com a sua mão" do app: a cena precisa de pelo menos um exemplo de cada gesto. Os demais ("sintéticos")
vêm do mesmo gerador de tools/gestos.py que o treino usa.
"""

import os
import sys

import numpy as np
from manim import *

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(AQUI, "..", "tools"))
import gestos  # noqa: E402

AZUL_NEON = "#4FD1C5"
ROXO_VIVO = "#F4F4F0"
LARANJA_ML = "#F87171"
BRANCO_SOFT = "#F4F4F0"
CINZA_LABEL = "#C3C7CD"

config.pixel_width = 1080
config.pixel_height = 1920
config.frame_rate = 30
config.frame_height = 16.0
config.frame_width = 9.0
config.background_color = BLACK

FONTE = "Helvetica Neue"
SINTETICOS_POR_GESTO = 1500  # o que `mesa.py gestos` gera
ARQ_REAIS = os.path.join(AQUI, "..", "dados", "gestos_reais.csv")


def texto(conteudo, tamanho, cor=BRANCO_SOFT, peso=NORMAL):
    return Text(conteudo, font=FONTE, font_size=tamanho, color=cor, weight=peso)


def milhar(n):
    return f"{int(n):,}".replace(",", ".")


def traco(pontos, cor, lado, centro, largura=3.0, opacidade=1.0):
    """Um gesto desenhado numa célula: pontos em unidades da célula (-0,5 a 0,5)."""
    m = VMobject(stroke_color=cor, stroke_width=largura, stroke_opacity=opacidade)
    m.set_points_as_corners([centro + np.array([x * lado, y * lado, 0.0]) for x, y in pontos])
    return m


def carrega_coleta():
    """Os gestos gravados no app, por rótulo. Para com um aviso se falta exemplo de algum gesto."""
    X, y = gestos.carrega_reais(ARQ_REAIS)
    faltam = [gestos.GESTOS[i] for i in range(gestos.NADA) if not (y == i).any()]
    if faltam:
        sys.exit(f"Faltam exemplos gravados de: {', '.join(faltam)}.\n"
                 "Grave-os no app (mesa.py app <porta>, painel \"Ensinar com a sua mão\") antes de renderizar.")
    return X, y


def como_coletado(rotulo, rng, X, y):
    """Um dos gestos gravados daquele rótulo, nos 16 pontos normalizados em que o app o guardou."""
    meus = X[y == rotulo]
    return meus[int(rng.integers(len(meus)))][:-1].reshape(-1, 2)


def como_a_rede_ve(rotulo, rng):
    """Um gesto sintético já nos 16 pontos normalizados."""
    while True:
        f = gestos.exemplo(rotulo, rng)
        if f is not None:
            return f[:-1].reshape(-1, 2)


class DatasetGestos(Scene):
    def construct(self):
        rng = np.random.default_rng(11)
        Xr, yr = carrega_coleta()
        reais_por_gesto = int(round((yr < gestos.NADA).sum() / gestos.NADA))
        nomes = [gestos.ROTULOS.get(n, n) for n in gestos.GESTOS]

        # ---------------------------------------------------------------- 1. a coleta
        titulo = texto("coleta", 64, AZUL_NEON, BOLD).move_to(UP * 6.5)
        sub = texto("cada gesto, repetido e rotulado", 30, CINZA_LABEL).next_to(titulo, DOWN, buff=0.25)
        lado, celulas, rotulos = 2.3, [], []
        for i, nome in enumerate(nomes):
            centro = np.array([(i % 3 - 1) * 2.75, 3.2 - (i // 3) * 3.15, 0.0])
            celulas.append(RoundedRectangle(corner_radius=0.18, width=lado, height=lado, stroke_color=CINZA_LABEL,
                                            stroke_width=1.5, stroke_opacity=0.35).move_to(centro))
            rotulos.append(texto(nome, 26, BRANCO_SOFT).next_to(celulas[-1], DOWN, buff=0.16))
        legenda = texto("amostras por gesto", 28, CINZA_LABEL).move_to(DOWN * 6.35)

        def contador(n):
            return texto(str(n), 56, BRANCO_SOFT, BOLD).next_to(legenda, UP, buff=0.18)

        self.play(FadeIn(titulo, shift=DOWN * 0.3), FadeIn(sub), run_time=0.5)
        self.play(LaggedStart(*[FadeIn(VGroup(c, r)) for c, r in zip(celulas, rotulos)], lag_ratio=0.06), run_time=0.8)
        numero = contador(0)
        self.play(FadeIn(legenda), FadeIn(numero), run_time=0.3)

        rodadas, anteriores, coletados = 8, [], []
        for r in range(rodadas):
            novos = [traco(como_coletado(i, rng, Xr, yr), AZUL_NEON, lado * 0.8, celulas[i].get_center(), 3.2)
                     for i in range(len(nomes))]
            apaga = [t.animate.set_stroke(opacity=0.28, width=2.2) for t in anteriores]
            self.remove(numero)
            numero = contador(round(reais_por_gesto * (r + 1) / rodadas))
            self.add(numero)
            self.play(*[Create(t) for t in novos], *apaga, run_time=0.62, rate_func=linear)
            anteriores, coletados = novos, coletados + novos
        self.wait(0.5)

        # ---------------------------------------------------------------- 2. a geração sintética
        semente = coletados[-len(nomes) + 1].copy()  # o último L coletado
        base = RoundedRectangle(corner_radius=0.2, width=2.6, height=2.6, stroke_color=AZUL_NEON, stroke_width=2,
                                stroke_opacity=0.6).move_to(UP * 3.6)
        titulo2 = texto("geração sintética", 60, ROXO_VIVO, BOLD).move_to(UP * 6.5)
        sub2 = texto("um script multiplica cada amostra", 30, CINZA_LABEL).next_to(titulo2, DOWN, buff=0.25)
        nota = texto("1 amostra coletada", 26, AZUL_NEON).next_to(base, DOWN, buff=0.18)
        resto = VGroup(*celulas, *rotulos, *[t for t in coletados if t is not coletados[-len(nomes) + 1]],
                       legenda, numero, coletados[-len(nomes) + 1])
        self.add(semente)
        self.play(FadeOut(resto), FadeOut(titulo), FadeOut(sub), run_time=0.4)
        self.play(semente.animate.set_stroke(opacity=1, width=4).scale(1.05).move_to(base.get_center()),
                  FadeIn(base), FadeIn(titulo2, shift=DOWN * 0.3), FadeIn(sub2), run_time=0.6)
        self.play(FadeIn(nota, shift=UP * 0.1), run_time=0.3)

        lado2, variantes = 1.7, []
        for k in range(12):
            centro = np.array([(k % 4 - 1.5) * 2.05, 0.6 - (k // 4) * 2.05, 0.0])
            variantes.append(traco(como_a_rede_ve(1, rng), ROXO_VIVO, lado2 * 0.8, centro, 3.0))
        self.play(LaggedStart(*[TransformFromCopy(semente, v) for v in variantes], lag_ratio=0.12), run_time=2.4)
        etiquetas = VGroup(*[texto(t, 28, BRANCO_SOFT) for t in
                             ("tamanho", "inclinação", "velocidade", "tremor", "ruído do sensor")])
        etiquetas[:3].arrange(RIGHT, buff=0.55)
        etiquetas[3:].arrange(RIGHT, buff=0.55)
        VGroup(etiquetas[:3], etiquetas[3:]).arrange(DOWN, buff=0.3).move_to(DOWN * 5.75)
        self.play(LaggedStart(*[FadeIn(e, shift=UP * 0.15) for e in etiquetas], lag_ratio=0.35), run_time=2.0)
        self.wait(0.6)

        # ---------------------------------------------------------------- 3. o dataset inteiro
        titulo3 = texto("o dataset", 64, BRANCO_SOFT, BOLD).move_to(UP * 6.5)
        self.play(FadeOut(VGroup(semente, base, nota, etiquetas, titulo2, sub2, *variantes)), run_time=0.4)

        colunas, linhas, passo = len(gestos.NOMES), 14, 0.7
        totais = [("reais", AZUL_NEON, reais_por_gesto * gestos.NADA),
                  ("sintéticos", ROXO_VIVO, SINTETICOS_POR_GESTO * gestos.NADA),
                  ("de “nada”", LARANJA_ML, 3 * SINTETICOS_POR_GESTO)]
        nomes_totais = [texto(nome, 26, CINZA_LABEL).move_to(np.array([(k - 1) * 2.9, 4.55, 0]))
                        for k, (nome, _, _) in enumerate(totais)]

        def valores(fracoes):
            return [texto(milhar(total * f), 46, cor, BOLD).next_to(nomes_totais[k], UP, buff=0.14)
                    for k, ((_, cor, total), f) in enumerate(zip(totais, fracoes))]

        numeros = valores([0, 0, 0])
        self.play(FadeIn(titulo3, shift=DOWN * 0.3), *[FadeIn(m) for m in nomes_totais + numeros], run_time=0.5)
        for l in range(linhas):
            fileira = []
            for c in range(colunas):
                centro = np.array([(c - (colunas - 1) / 2) * passo * 1.02, 3.4 - l * passo, 0.0])
                if c == gestos.NADA:
                    pontos, cor = como_a_rede_ve(c, rng), LARANJA_ML
                elif l == 0:
                    pontos, cor = como_coletado(c, rng, Xr, yr), AZUL_NEON
                else:
                    pontos, cor = como_a_rede_ve(c, rng), ROXO_VIVO
                fileira.append(traco(pontos, cor, passo * 0.78, centro, 2.0, 0.95))
            self.remove(*numeros)
            numeros = valores([1, l / (linhas - 1), (l + 1) / linhas])
            self.add(*numeros)
            self.play(LaggedStart(*[FadeIn(t, scale=0.6) for t in fileira], lag_ratio=0.05), run_time=0.34)
        self.wait(2.0)


# ---------------------------------------------------------------- o dataset como números, num editor

ARQ_CSV = os.path.join(AQUI, "dataset_gestos.csv")
VERDE_MATRIX = "#F5A546"
FUNDO_EDITOR = "#0D1117"
BARRA_EDITOR = "#1B212B"


def gera_csv(arq=ARQ_CSV):
    """Escreve o dataset em texto, para mostrar no vídeo (e abrir num editor de verdade, se quiser filmar a tela).

    Uma linha por gesto: rótulo, origem e as 33 entradas da rede (16 pontos x, y e o tamanho). As linhas "coleta"
    são as de dados/gestos_reais.csv; as "sintetico" são as mesmas que `mesa.py gestos` gera para o treino. É um
    arquivo de cena: o treino não o lê.
    """
    rng = np.random.default_rng(4)
    Xr, yr = carrega_coleta()
    coleta = [(gestos.NOMES[r], f) for f, r in zip(Xr, yr)]
    rng.shuffle(coleta)
    X, y = gestos.dataset(SINTETICOS_POR_GESTO, semente=0)
    ordem = rng.permutation(len(X))
    colunas = [f"{e}{k}" for k in range(gestos.N_PTS) for e in "xy"] + ["tamanho"]
    with open(arq, "w") as f:
        f.write(",".join(["rotulo", "origem"] + colunas) + "\n")
        for nome, v in coleta:
            f.write(",".join([nome, "coleta"] + [f"{a:.3f}" for a in v]) + "\n")
        for k in ordem:
            f.write(",".join([gestos.NOMES[y[k]], "sintetico"] + [f"{a:.3f}" for a in X[k]]) + "\n")


class DatasetNumeros(Scene):
    """O arquivo do dataset aberto num editor, rolando: cada linha é um gesto, cada número uma entrada da rede."""

    LINHAS = 150  # quantas linhas do arquivo passam na tela
    LARGURA = 52  # letras de cada linha que cabem na janela

    def construct(self):
        if not os.path.exists(ARQ_CSV):
            gera_csv()
        with open(ARQ_CSV) as f:
            todas = f.read().splitlines()
        # o começo do arquivo (cabeçalho e coleta) e, depois de um salto, o meio dos sintéticos
        salto = 40
        linhas = todas[:salto] + todas[len(todas) // 2 : len(todas) // 2 + self.LINHAS - salto]
        numeros = list(range(1, salto + 1)) + list(range(len(todas) // 2 + 1, len(todas) // 2 + 1 + self.LINHAS - salto))

        esq, dir_, topo, base = -4.25, 4.25, 6.7, -6.5
        janela = RoundedRectangle(corner_radius=0.22, width=dir_ - esq, height=topo - base, stroke_color=CINZA_LABEL,
                                  stroke_width=1.5, stroke_opacity=0.5, fill_color=FUNDO_EDITOR, fill_opacity=1)
        janela.move_to([(esq + dir_) / 2, (topo + base) / 2, 0])
        barra = Rectangle(width=dir_ - esq - 0.06, height=0.75, stroke_width=0, fill_color=BARRA_EDITOR, fill_opacity=1)
        barra.move_to([0, topo - 0.4, 0])
        bolinhas = VGroup(*[Dot(radius=0.09, color=c) for c in ("#FF5F57", "#FEBC2E", "#28C840")]).arrange(RIGHT, buff=0.14)
        bolinhas.move_to([esq + 0.6, topo - 0.4, 0])
        aba = Text("dataset_gestos.csv", font="Menlo", font_size=24, color=BRANCO_SOFT).move_to([0, topo - 0.4, 0])
        rodape = Rectangle(width=dir_ - esq - 0.06, height=0.6, stroke_width=0, fill_color=BARRA_EDITOR, fill_opacity=1)
        rodape.move_to([0, base + 0.33, 0])
        total = Text(f"{milhar(len(todas))} linhas · {len(todas[0].split(','))} colunas", font="Menlo", font_size=22,
                     color=CINZA_LABEL).move_to([dir_ - 0.3, base + 0.33, 0], aligned_edge=RIGHT)
        tipo = Text("CSV", font="Menlo", font_size=22, color=CINZA_LABEL).move_to([esq + 0.3, base + 0.33, 0],
                                                                                  aligned_edge=LEFT)
        # O texto que rola some atrás destas tampas pretas: acima e abaixo da janela, e à direita. Elas entram um
        # pouco na janela (a barra de título e o rodapé ficam por cima), para não sobrar fresta na borda.
        def tampa(x0, x1, y0, y1):
            return Rectangle(width=x1 - x0, height=y1 - y0, stroke_width=0, fill_color=BLACK,
                             fill_opacity=1).move_to([(x0 + x1) / 2, (y0 + y1) / 2, 0])

        tampas = VGroup(tampa(-5, 5, topo - 0.3, 9), tampa(-5, 5, -9, base + 0.3), tampa(dir_ - 0.04, 5, -9, 9))
        contorno = janela.copy().set_fill(opacity=0)
        for m, z in ((janela, 0), (tampas, 2), (barra, 3), (rodape, 3), (bolinhas, 4), (aba, 4), (total, 4), (tipo, 4), (contorno, 5)):
            m.set_z_index(z)

        cores = {nome: VERDE_MATRIX for nome in gestos.GESTOS}
        cores.update({"nada": LARANJA_ML, "coleta": AZUL_NEON, "sintetico": ROXO_VIVO, "rotulo": CINZA_LABEL,
                      "origem": CINZA_LABEL, "tamanho": CINZA_LABEL})
        corpo = Text("\n".join(l[: self.LARGURA].ljust(self.LARGURA, " ") for l in linhas), font="Menlo", font_size=20,
                     color=BRANCO_SOFT, t2c=cores, line_spacing=0.9, disable_ligatures=True)
        corpo.scale_to_fit_width(dir_ - esq - 1.15)
        margem = Text("\n".join(f"{n:>6}" for n in numeros), font="Menlo", font_size=20, color=CINZA_LABEL,
                      line_spacing=0.9, disable_ligatures=True)
        margem.scale(corpo.height / margem.height).set_opacity(0.55)
        corpo.move_to([esq + 1.15, topo - 1.05, 0], aligned_edge=UL)
        margem.move_to([esq + 0.95, topo - 1.05, 0], aligned_edge=UR)
        texto_todo = VGroup(corpo, margem).set_z_index(1)

        self.add(janela, texto_todo, tampas, barra, rodape, bolinhas, aba, total, tipo, contorno)
        self.wait(1.2)
        sobe = corpo.height - (topo - base - 2.0)  # até a última linha encostar no rodapé
        self.play(texto_todo.animate.shift(UP * sobe), run_time=8.0,
                  rate_func=lambda t: t**2.2 if t < 0.5 else 1 - (1 - 0.5**2.2) * ((1 - t) / 0.5) ** 1.6)
        self.wait(1.0)
