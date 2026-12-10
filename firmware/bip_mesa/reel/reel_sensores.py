"""Reel 9:16 — os dois sensores em perpendicular e o cone de ~27 graus de cada um.

Cobre a fala "comecei meu protótipo criando uma perpendicular entre os dois sensores" (3,5 s) e deixa 0,5 s
parado no fim. As medidas são as do projeto: área de 100 x 100 mm, sensor a 210 mm da borda, cone de 27 graus.

Renderizar (nesta pasta), com fundo transparente para compor sobre imagem real:
    manim -qh -t reel_sensores.py Sensores
"""

import numpy as np
from manim import *

VERDE_AGUA = "#4FD1C5"   # sensor X
CORAL = "#F87171"        # sensor Y
LARANJA = "#F5A546"      # destaque: a área
BRANCO = "#F4F4F0"
CINZA = "#C3C7CD"

config.pixel_width = 1080
config.pixel_height = 1920
config.frame_rate = 30
config.frame_height = 16.0
config.frame_width = 9.0
config.background_color = BLACK

FONTE = "Helvetica Neue"
DURACAO = 3.5
SOBRA = 0.5

MM = 1.9 / 100            # unidades do quadro por milímetro
AREA = 100 * MM
DIST = 210 * MM
MEIO = np.radians(27 / 2)
CENTRO = np.array([1.6, -2.2, 0.0])


def texto(conteudo, tamanho, cor=BRANCO, peso=NORMAL):
    return Text(conteudo, font=FONTE, font_size=tamanho, color=cor, weight=peso)


def cone(ponta, direcao, cor):
    """O leque do sensor, da ponta até a borda de lá da área."""
    alcance = DIST + AREA
    d = np.array(direcao, float)
    lado = np.array([-d[1], d[0], 0.0])
    a = ponta + d * alcance + lado * alcance * np.tan(MEIO)
    b = ponta + d * alcance - lado * alcance * np.tan(MEIO)
    return Polygon(ponta, a, b, stroke_color=cor, stroke_width=3, fill_color=cor, fill_opacity=0.18)


class Sensores(Scene):
    def construct(self):
        esq = CENTRO[0] - AREA / 2
        topo = CENTRO[1] + AREA / 2
        px = np.array([esq - DIST, CENTRO[1], 0.0])   # sensor X, à esquerda
        py = np.array([CENTRO[0], topo + DIST, 0.0])  # sensor Y, em cima

        titulo = texto("dois sensores, em perpendicular", 33, BRANCO, BOLD).move_to([0, 4.9, 0])
        sx = RoundedRectangle(width=0.32, height=0.8, corner_radius=0.08, color=VERDE_AGUA, fill_opacity=1).move_to(px)
        sy = RoundedRectangle(width=0.8, height=0.32, corner_radius=0.08, color=CORAL, fill_opacity=1).move_to(py)
        nx = texto("X", 40, VERDE_AGUA, BOLD).next_to(sx, UP, buff=0.25)
        ny = texto("Y", 40, CORAL, BOLD).next_to(sy, LEFT, buff=0.3)

        cx = cone(px, [1, 0, 0], VERDE_AGUA)
        cy = cone(py, [0, -1, 0], CORAL)
        area = Square(AREA, stroke_color=LARANJA, stroke_width=6, fill_color=LARANJA, fill_opacity=0.22).move_to(CENTRO)
        rotulo = texto("100 × 100 mm", 34, LARANJA, BOLD).move_to([CENTRO[0], -4.5, 0])

        ax = texto("27°", 34, VERDE_AGUA, BOLD).move_to(px + np.array([1.5, -0.75, 0]))
        ay = texto("27°", 34, CORAL, BOLD).move_to(py + np.array([0.85, -1.35, 0]))
        cota = DoubleArrow(px + np.array([0.0, -1.75, 0]), np.array([esq, CENTRO[1] - 1.75, 0]), buff=0,
                           stroke_width=3, tip_length=0.18, color=CINZA)
        dist = texto("210 mm", 30, CINZA).next_to(cota, UP, buff=0.12)

        self.play(FadeIn(titulo, shift=DOWN * 0.2), GrowFromCenter(sx), GrowFromCenter(sy), FadeIn(nx), FadeIn(ny),
                  run_time=0.5)
        self.play(GrowFromPoint(cx, px), run_time=0.6, rate_func=rush_from)
        self.play(GrowFromPoint(cy, py), run_time=0.6, rate_func=rush_from)
        self.play(FadeIn(area, scale=1.15), FadeIn(rotulo, shift=UP * 0.15), run_time=0.5)
        self.play(FadeIn(ax), FadeIn(ay), GrowFromCenter(cota), FadeIn(dist), run_time=0.5)
        self.play(Indicate(area, color=LARANJA, scale_factor=1.06), run_time=0.6)
        falta = DURACAO + SOBRA - self.renderer.time
        if falta > 0.02:
            self.wait(falta)
