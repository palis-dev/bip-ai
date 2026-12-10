"""gestos: a mesa como painel de atalhos. Desenhar um gesto na área dispara uma ação (a placa age como teclado USB).

Os gestos são fixos (círculo, L, Z, V, triângulo e riscos nas quatro direções) e a rede que os reconhece é treinada
aqui com gestos SINTÉTICOS: formas ideais deformadas (tamanho, inclinação, velocidade, tremor) e passadas pelo
mesmo simulador de sensores da calibração. A classe "nada" (rabiscos, arcos, a mão varrendo a mesa) ensina a rede
a recusar, que é o que importa num painel de atalhos: não disparar sozinho.

O caminho de um gesto, igual aqui e na placa (src/gesto_modelo.h):
  amostras -> Segmentador (um gesto é o trecho em movimento entre duas paradas, ou até o dedo sair)
           -> caracteristicas (16 pontos igualmente espaçados, centrados e divididos pelo tamanho, mais o tamanho)
           -> rede 24-16 tanh com softmax -> gesto, ou "nada" se a certeza for menor que LIMIAR

Chamado por mesa.py (`mesa.py gestos` treina e grava src/gesto_pesos.h). Ver ../README.md.
"""

import csv
import math
import os
import re
import shutil
import subprocess
import tempfile

import numpy as np

AREA = 100.0  # as mesmas medidas de mesa.py (um teste confere que continuam iguais)
DIST = 210.0

GESTOS = ["circulo", "L", "Z", "V", "triangulo", "direita", "esquerda", "cima", "baixo"]
ROTULOS = {"circulo": "círculo", "triangulo": "triângulo", "direita": "risco →", "esquerda": "risco ←",
           "cima": "risco ↑", "baixo": "risco ↓"}  # fmt: skip
NADA = len(GESTOS)
NOMES = GESTOS + ["nada"]

N_PTS = 16  # pontos de cada gesto depois de reamostrado
N_IN = 2 * N_PTS + 1
OCULTAS = (24, 16)
ALPHA = 0.3
LIMIAR = 0.80  # certeza mínima para agir

TAXA = 22.0  # pares de medidas por segundo que a placa entrega
SUAVE = 0.5  # filtro de cada ponto antes de tudo (0 = sem filtro)
JANELA = 8  # amostras olhadas para decidir se o dedo está parado (~0,36 s); com 6 o L e o V eram cortados no canto
PARADO_MM = 10.0  # se nessas amostras ele andou menos que isso, está parado
FALTAS = 2  # amostras seguidas sem ver o dedo para considerar que ele saiu
MAX_PTS = 160  # ~7 s: movimento mais longo que isso não é gesto
MIN_PTS = 8
MIN_CAMINHO = 40.0  # mm percorridos
MIN_LADO = 25.0  # mm do maior lado
PORTAO = 40.0  # mm além da área em que ainda conta como "dedo na mesa"

_POLI = {
    "L": [(0, 1), (0, 0), (0.75, 0)],
    "Z": [(0, 1), (1, 1), (0, 0), (1, 0)],
    "V": [(0, 1), (0.5, 0), (1, 1)],
    "direita": [(0, 0.5), (1, 0.5)],
    "esquerda": [(1, 0.5), (0, 0.5)],
    "cima": [(0.5, 0), (0.5, 1)],
    "baixo": [(0.5, 1), (0.5, 0)],
}
_TRIANGULO = [(0.5, 1), (0, 0), (1, 0)]


# ---------------------------------------------------------------- do traço às entradas da rede


class Segmentador:
    """Recorta os gestos do fluxo de amostras: um gesto é o trecho em movimento entre duas paradas."""

    def __init__(self):
        self.zera()

    def zera(self):
        self.filtrado, self.janela, self.movendo, self.pontos, self.faltas = None, [], False, [], 0

    def alimenta(self, presente, x=0.0, y=0.0):
        """Recebe uma amostra; devolve os pontos do gesto que terminou nela, ou None."""
        if not presente:
            self.faltas += 1
            if self.faltas < FALTAS:
                return None
            fim = self.pontos if self.movendo else None
            self.zera()
            return fim
        self.faltas = 0
        if self.filtrado is None:
            self.filtrado = (x, y)
        else:
            self.filtrado = (SUAVE * self.filtrado[0] + (1 - SUAVE) * x, SUAVE * self.filtrado[1] + (1 - SUAVE) * y)
        self.janela = (self.janela + [self.filtrado])[-JANELA:]
        cheia = len(self.janela) == JANELA
        xs, ys = [p[0] for p in self.janela], [p[1] for p in self.janela]
        parado = cheia and math.hypot(max(xs) - min(xs), max(ys) - min(ys)) < PARADO_MM
        if not self.movendo:
            if cheia and not parado:
                self.movendo, self.pontos = True, list(self.janela)
            return None
        self.pontos.append(self.filtrado)
        if len(self.pontos) > MAX_PTS:
            self.movendo, self.pontos = False, []
            return None
        if parado:
            fim = self.pontos[: len(self.pontos) - (JANELA - 1)]
            self.movendo, self.pontos = False, []
            return fim
        return None


def no_portao(x, y):
    return -PORTAO <= x <= AREA + PORTAO and -PORTAO <= y <= AREA + PORTAO


def caracteristicas(pontos):
    """As entradas da rede para um gesto recortado, ou None se ele é curto ou pequeno demais para ser um gesto."""
    p = np.asarray(pontos, float)
    if len(p) < MIN_PTS:
        return None
    acum = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(p, axis=0).T))])
    if acum[-1] < MIN_CAMINHO:
        return None
    alvo = np.linspace(0, acum[-1], N_PTS)
    r = np.column_stack([np.interp(alvo, acum, p[:, 0]), np.interp(alvo, acum, p[:, 1])])
    menor, maior = r.min(0), r.max(0)
    lado = float((maior - menor).max())
    if lado < MIN_LADO:
        return None
    return np.concatenate([((r - (menor + maior) / 2) / lado).ravel(), [lado / AREA]])


# ---------------------------------------------------------------- gestos sintéticos


def molde(nome, rng=None):
    """Os vértices da forma ideal de um gesto, num quadrado de lado 1. Com rng, uma variação dela.

    Devolve (vértices, curvo): em forma curva a velocidade não cai nos vértices.
    """
    if nome == "circulo":
        a0 = rng.uniform(0, 2 * math.pi) if rng else math.pi / 2
        sentido = rng.choice([-1, 1]) if rng else -1
        volta = (rng.uniform(0.9, 1.12) if rng else 1.0) * 2 * math.pi
        a = a0 + sentido * np.linspace(0, volta, 48)
        return np.column_stack([0.5 + 0.5 * np.cos(a), 0.5 + 0.5 * np.sin(a)]), True
    if nome == "triangulo":
        v = list(_TRIANGULO)
        if rng:
            k = int(rng.integers(3))
            v = v[k:] + v[:k]
            if rng.random() < 0.5:
                v = [v[0]] + v[:0:-1]
        v = np.array(v + [v[0]], float)
    else:
        v = np.array(_POLI[nome], float)
        if len(v) == 2:  # um risco nunca sai perfeitamente reto
            v = np.array([v[0], (v[0] + v[1]) / 2, v[1]])
    if rng:
        v = v + rng.normal(0, 0.05, v.shape)
    return v, False


def _nada(rng):
    """Uma forma que não é nenhum gesto. Devolve (vértices, curvo, tamanho em mm ou None)."""
    tipo = rng.choice(["arco", "espiral", "oito", "zigue", "rabisco", "quadrado", "varredura", "gancho"])
    if tipo == "arco":  # um círculo pela metade
        a = rng.uniform(0, 2 * math.pi) + rng.choice([-1, 1]) * np.linspace(0, rng.uniform(0.3, 0.62) * 2 * math.pi, 32)
        return np.column_stack([np.cos(a), np.sin(a)]), True, None
    if tipo == "espiral":
        a = np.linspace(0, rng.uniform(1.7, 2.6) * 2 * math.pi, 64)
        r = np.linspace(1.0, rng.uniform(0.15, 0.4), 64)
        return np.column_stack([r * np.cos(a), rng.choice([-1, 1]) * r * np.sin(a)]), True, None
    if tipo == "oito":
        a = rng.uniform(0, 2 * math.pi) + np.linspace(0, 2 * math.pi, 64)
        return np.column_stack([np.sin(a), np.sin(2 * a) / 2]), True, None
    if tipo == "zigue":  # W, M, raio
        n = int(rng.integers(5, 7))
        return np.column_stack([np.linspace(0, 1, n), np.arange(n) % 2 * rng.uniform(0.5, 1.0)]), False, None
    if tipo == "rabisco":
        return rng.uniform(0, 1, (int(rng.integers(5, 9)), 2)), rng.random() < 0.5, None
    if tipo == "quadrado":
        v = [(0, 0), (1, 0), (1, 1), (0, 1)]
        k = int(rng.integers(4))
        v = v[k:] + v[:k]
        return np.array(v + [v[0]], float), False, None
    if tipo == "varredura":  # a mão ou o braço atravessando a mesa: um risco grande demais para ser gesto
        return np.array([(0, 0), (0.5, rng.normal(0, 0.08)), (1, rng.normal(0, 0.1))]), True, rng.uniform(135, 200)
    # gancho: um risco que volta sobre si mesmo
    return np.array([(0, 0), (1, rng.normal(0, 0.1)), (rng.uniform(0.1, 0.5), rng.normal(0.15, 0.1))]), False, None


def traco(vertices, curvo, rng, tamanho=None, rot_livre=False):
    """Um dedo desenhando a forma: as posições verdadeiras (mm), uma por amostra da placa."""
    v = np.asarray(vertices, float) * rng.uniform(0.8, 1.25, 2)
    a = rng.uniform(0, 2 * math.pi) if rot_livre else rng.normal(0, math.radians(8))
    v = (v - (v.min(0) + v.max(0)) / 2) @ np.array([[math.cos(a), math.sin(a)], [-math.sin(a), math.cos(a)]])
    lado = (v.max(0) - v.min(0)).max()
    v = v / lado * (tamanho or rng.uniform(35, 85))
    meia = (v.max(0) - v.min(0)) / 2
    folga = np.maximum(AREA / 2 - 5 - meia, 0)
    v = v + AREA / 2 + rng.uniform(-folga, folga)

    seg = np.hypot(*np.diff(v, axis=0).T)
    acum = np.concatenate([[0.0], np.cumsum(seg)])
    duracao = float(np.clip(acum[-1] / rng.uniform(70, 260), 0.45, 3.0))
    n = max(MIN_PTS + 2, int(round(duracao * TAXA)))
    u = np.linspace(0, 1, n)
    k = rng.uniform(0, 0.8)  # quanto a mão freia nas pontas e nos cantos
    if curvo:
        s = ((1 - k / 2) * u + k / 2 * (3 * u**2 - 2 * u**3)) * acum[-1]
    else:
        quebra = acum / acum[-1]
        i = np.clip(np.searchsorted(quebra, u, side="right") - 1, 0, len(seg) - 1)
        t = (u - quebra[i]) / np.maximum(quebra[i + 1] - quebra[i], 1e-9)
        s = acum[i] + ((1 - k) * t + k * (3 * t**2 - 2 * t**3)) * seg[i]
    pos = np.column_stack([np.interp(s, acum, v[:, 0]), np.interp(s, acum, v[:, 1])])
    tempo = u * duracao
    for eixo in (0, 1):  # tremor da mão
        pos[:, eixo] += rng.uniform(0, 1.5) * np.sin(2 * math.pi * rng.uniform(1, 4) * tempo + rng.uniform(0, 6.3))
    return pos


_ABERTURA = math.radians(11)


def _sensor(pos, eixo, alvos, rng, ruido):
    """A leitura de um sensor para uma lista de posições (o Simulador de mesa.py, para muitos pontos de uma vez)."""
    soma = soma_d = 0.0
    for pts, raio, brilho in alvos:
        v = pts - pos
        r = np.hypot(v[:, 0], v[:, 1])
        angulo = np.arccos(np.clip(v @ eixo / r, -1, 1))
        d = r - raio
        sinal = brilho * np.exp(-((angulo / _ABERTURA) ** 2)) * 2.0 * (260.0 / d) ** 2
        soma, soma_d = soma + sinal, soma_d + sinal * d
    return np.round(soma_d / soma + 3.0 + rng.normal(0, ruido * np.sqrt(2.0 / np.maximum(soma, 0.05))))


def mede(pos, rng, cru=None):
    """O que a placa enxerga do traço: a posição da rede de calibração, ou a conta de régua sem calibração."""
    if cru is None:
        cru = rng.random() < 0.5
    if not cru:
        return pos + rng.normal(0, rng.uniform(0.8, 2.5), pos.shape)
    mao = pos + np.array([30.0, -35.0]) + rng.normal(0, 3, 2) + rng.normal(0, 1, pos.shape)
    alvos = [(pos, 7.0, 1.0), (mao, 25.0, 2.0)]
    ruido = rng.uniform(1.0, 3.5)
    dx = _sensor(np.array([-DIST, AREA / 2]), np.array([1.0, 0.0]), alvos, rng, ruido)
    dy = _sensor(np.array([AREA / 2, AREA + DIST]), np.array([0.0, -1.0]), alvos, rng, ruido)
    return np.column_stack([dx - DIST, AREA + DIST - dy])


def caminho(rotulo, rng):
    """As posições verdadeiras de um exemplo, com as paradas antes e depois (ou o dedo entrando e saindo andando)."""
    if rotulo == NADA:
        v, curvo, tamanho = _nada(rng)
        pos = traco(v, curvo, rng, tamanho, rot_livre=True)
    else:
        pos = traco(*molde(GESTOS[rotulo], rng), rng)
    partes = []
    if rng.random() < 0.8:
        partes.append(np.repeat(pos[:1], JANELA + 2, axis=0))  # parado antes de começar
    else:  # entra já andando, de um ponto ao lado
        de = pos[0] + rng.uniform(8, 20) * np.array([math.cos(a := rng.uniform(0, 6.3)), math.sin(a)])
        partes.append(np.linspace(de, pos[0], int(rng.integers(2, 5)), endpoint=False))
    partes.append(pos)
    parou = rng.random() < 0.8
    if parou:
        partes.append(np.repeat(pos[-1:], JANELA + 2, axis=0))
    return np.vstack(partes), parou


def recorta(medido, sai_no_fim=True):
    """Passa um traço medido pelo Segmentador e devolve o maior gesto que ele recortou (ou None)."""
    seg, achados = Segmentador(), []
    for x, y in medido:
        fim = seg.alimenta(no_portao(x, y), x, y)
        if fim:
            achados.append(fim)
    if sai_no_fim:
        for _ in range(FALTAS):
            fim = seg.alimenta(False)
            if fim:
                achados.append(fim)
    return max(achados, key=len) if achados else None


def exemplo(rotulo, rng):
    """As entradas da rede para um exemplo sintético, pelo mesmo caminho que a placa faz (ou None se não deu gesto)."""
    pos, _ = caminho(rotulo, rng)
    pontos = recorta(mede(pos, rng))
    return None if pontos is None else caracteristicas(pontos)


def dataset(n, semente=0):
    """n exemplos de cada gesto e 3n de "nada". Devolve X, y."""
    rng = np.random.default_rng(semente)
    X, y = [], []
    for rotulo in range(len(NOMES)):
        faltam = 3 * n if rotulo == NADA else n
        tentativas = 0
        while faltam and tentativas < 20 * n:
            tentativas += 1
            f = exemplo(rotulo, rng)
            if f is not None:
                X.append(f)
                y.append(rotulo)
                faltam -= 1
    return np.array(X), np.array(y)


def carrega_reais(arq):
    """Os exemplos gravados pelo app (modo ensinar): rótulo e as entradas da rede já prontas."""
    if not os.path.exists(arq):
        return np.zeros((0, N_IN)), np.zeros(0, int)
    X, y = [], []
    with open(arq, newline="") as f:
        for linha in csv.reader(f):
            if linha and linha[0] in NOMES and len(linha) == 1 + N_IN:
                y.append(NOMES.index(linha[0]))
                X.append([float(v) for v in linha[1:]])
    return np.array(X).reshape(-1, N_IN), np.array(y, int)


# ---------------------------------------------------------------- a rede e a linha de base


def treina(X, y):
    from sklearn.neural_network import MLPClassifier

    rede = MLPClassifier(hidden_layer_sizes=OCULTAS, activation="tanh", solver="lbfgs", alpha=ALPHA,
                         max_iter=600, random_state=0)  # fmt: skip
    return rede.fit(X, y)


def decide(prob):
    """De probabilidades a decisão: o gesto, ou NADA se a rede disse nada ou não teve certeza."""
    i = prob.argmax(1)
    return np.where(prob.max(1) >= LIMIAR, i, NADA)


class Moldes:
    """A linha de base sem rede: o molde mais parecido ganha; longe de todos, é nada.

    O limite de distância é o que aceita 95% dos gestos de treino, para a comparação com a rede ser justa.
    """

    def fit(self, X, y):
        rng = np.random.default_rng(0)
        self.moldes, self.de = [], []
        for i, nome in enumerate(GESTOS):
            for _ in range(24 if nome in ("circulo", "triangulo") else 1):  # começo e sentido variam nesses dois
                v, curvo = molde(nome, rng if nome in ("circulo", "triangulo") else None)
                pos = traco(v, curvo, np.random.default_rng(1), tamanho=60)
                f = caracteristicas(np.vstack([pos, pos[-1:]]))
                self.moldes.append(f[:-1])
                self.de.append(i)
        self.moldes, self.de = np.array(self.moldes), np.array(self.de)
        self.limite = np.quantile(self._distancias(X[y != NADA]).min(1), 0.95)
        return self

    def _distancias(self, X):
        return np.sqrt(((X[:, None, :-1] - self.moldes[None]) ** 2).sum(2))

    def predict(self, X):
        d = self._distancias(X)
        return np.where(d.min(1) <= self.limite, self.de[d.argmin(1)], NADA)


def mede_acerto(previsto, y):
    """Em %: gestos certos, trocados por outro gesto, recusados; e "nada" que disparou um gesto."""
    g = y != NADA
    return {
        "certo": 100 * np.mean(previsto[g] == y[g]),
        "trocado": 100 * np.mean((previsto[g] != y[g]) & (previsto[g] != NADA)),
        "recusado": 100 * np.mean(previsto[g] == NADA),
        "falso": 100 * np.mean(previsto[~g] != NADA),
        "por_gesto": [100 * np.mean(previsto[y == i] == i) for i in range(NADA)],
    }


def escreve_pesos(rede, arq):
    def vetor(nome, valores):
        corpo = ", ".join(f"{v:.8e}f" for v in np.asarray(valores, float).ravel())
        return f"static const float {nome}[] = {{{corpo}}};\n"

    w, b = rede.coefs_, rede.intercepts_
    with open(arq, "w") as f:
        f.write("// Gerado por tools/mesa.py gestos: não edite. As contas estão em gesto_modelo.h.\n#pragma once\n")
        for nome, valor in [("N_PTS", N_PTS), ("N_IN", N_IN), ("N_H1", w[0].shape[1]), ("N_H2", w[1].shape[1]),
                            ("N_CLASSES", len(NOMES)), ("NADA", NADA), ("JANELA", JANELA), ("FALTAS", FALTAS),
                            ("MAX_PTS", MAX_PTS), ("MIN_PTS", MIN_PTS)]:  # fmt: skip
            f.write(f"#define GESTO_{nome} {valor}\n")
        for nome, valor in [("LIMIAR", LIMIAR), ("AREA", AREA), ("DIST", DIST), ("SUAVE", SUAVE),
                            ("PARADO_MM", PARADO_MM), ("MIN_CAMINHO", MIN_CAMINHO), ("MIN_LADO", MIN_LADO),
                            ("PORTAO", PORTAO)]:  # fmt: skip
            f.write(f"#define GESTO_{nome} {valor:.3f}f\n")
        nomes = ", ".join(f'"{n}"' for n in NOMES)
        f.write(f"static const char* const GESTO_NOMES[] = {{{nomes}}};\n")
        for k in range(3):
            f.write(vetor(f"GESTO_W{k + 1}", w[k]) + vetor(f"GESTO_B{k + 1}", b[k]))


class Classificador:
    """A rede lida de volta de src/gesto_pesos.h: a mesma que está na placa, para o simulador e os testes."""

    def __init__(self, arq_pesos):
        with open(arq_pesos) as f:
            texto = f.read()
        self.w, self.b = [], []
        for k in (1, 2, 3):
            b = np.array(re.search(rf"GESTO_B{k}\[\] = \{{(.*?)\}}", texto).group(1).replace("f", "").split(","), float)
            w = np.array(re.search(rf"GESTO_W{k}\[\] = \{{(.*?)\}}", texto).group(1).replace("f", "").split(","), float)
            self.w.append(w.reshape(-1, len(b)))
            self.b.append(b)

    def probabilidades(self, X):
        h = np.atleast_2d(X)
        for k in range(3):
            h = h @ self.w[k] + self.b[k]
            if k < 2:
                h = np.tanh(h)
        e = np.exp(h - h.max(1, keepdims=True))
        return e / e.sum(1, keepdims=True)

    def gesto(self, pontos):
        """Para um gesto recortado: (índice decidido, certeza, entradas da rede, palpite da rede).

        Curto ou pequeno demais é nada, sem passar pela rede (entradas None).
        """
        f = caracteristicas(pontos)
        if f is None:
            return NADA, 1.0, None, NADA
        prob = self.probabilidades(f)
        return int(decide(prob)[0]), float(prob.max()), f, int(prob.argmax())


def fluxo_de_teste(n=40, semente=5):
    """Um fluxo contínuo de amostras (presente, x, y) com vários gestos e trechos sem dedo, para conferir a placa."""
    rng = np.random.default_rng(semente)
    linhas = []
    for _ in range(n):
        pos, parou = caminho(int(rng.integers(len(NOMES))), rng)
        linhas += [(1, round(float(x), 1), round(float(y), 1)) for x, y in mede(pos, rng)]
        linhas += [(0, 0.0, 0.0)] * (4 if parou else 3)
    return linhas


def reconhece_fluxo(classificador, linhas):
    """O que a placa faria com o fluxo: [(índice, certeza, número de pontos)] de cada gesto recortado."""
    seg, saida = Segmentador(), []
    for presente, x, y in linhas:
        fim = seg.alimenta(bool(presente) and no_portao(x, y), x, y)
        if fim:
            i, p, _, _ = classificador.gesto(fim)
            saida.append((i, p, len(fim)))
    return saida


def confere_c(arq_pesos, fontes, linhas=None):
    """Compila src/gesto_modelo.h no computador e compara, gesto a gesto, com o Python num mesmo fluxo de amostras.

    Devolve (gestos comparados, quantos deram diferente), ou None se não há compilador.
    """
    compilador = shutil.which("c++") or shutil.which("g++") or shutil.which("clang++")
    if not compilador:
        return None
    linhas = linhas or fluxo_de_teste()
    with tempfile.TemporaryDirectory() as pasta:
        shutil.copy(os.path.join(fontes, "gesto_modelo.h"), pasta)
        shutil.copy(arq_pesos, os.path.join(pasta, "gesto_pesos.h"))
        with open(os.path.join(pasta, "confere.cpp"), "w") as f:
            f.write(
                '#include <cstdio>\n#include "gesto_modelo.h"\n'
                "int main() { static GestoSegmentador seg; int presente; float x, y;\n"
                '  while (scanf("%d %f %f", &presente, &x, &y) == 3) {\n'
                "    if (!seg.alimenta(presente && gesto_no_portao(x, y), x, y)) continue;\n"
                "    float prob, entradas[GESTO_N_IN]; int palpite;\n"
                "    int i = gesto_classifica(seg.xs(), seg.ys(), seg.n(), &prob, entradas, &palpite);\n"
                '    printf("%d %.4f %d\\n", i, prob, seg.n()); }\n'
                "  return 0; }\n"
            )
        binario = os.path.join(pasta, "confere")
        subprocess.run([compilador, "-std=c++17", "-O1", "-o", binario, os.path.join(pasta, "confere.cpp")], check=True)
        texto = "".join(f"{p} {x} {y}\n" for p, x, y in linhas)
        saida = subprocess.run([binario], input=texto, capture_output=True, text=True, check=True).stdout
    na_placa = [(int(a), float(b), int(c)) for a, b, c in (l.split() for l in saida.splitlines())]
    aqui = reconhece_fluxo(Classificador(arq_pesos), linhas)
    diferentes = abs(len(na_placa) - len(aqui))
    for (i, p, n), (j, q, m) in zip(na_placa, aqui):
        diferentes += i != j or n != m or abs(p - q) > 0.01
    return max(len(na_placa), len(aqui)), diferentes


def figura(arq, semente=2):
    """Quatro exemplos sintéticos de cada gesto, como a rede os vê (depois de recortados e normalizados)."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    rng = np.random.default_rng(semente)
    fig, eixos = plt.subplots(4, len(NOMES), figsize=(1.5 * len(NOMES), 6.4))
    for coluna, nome in enumerate(NOMES):
        for linha in range(4):
            f = None
            while f is None:
                f = exemplo(coluna, rng)
            ax = eixos[linha, coluna]
            p = f[:-1].reshape(-1, 2)
            ax.plot(p[:, 0], p[:, 1], "-o", ms=2.5, lw=1, color="tab:blue")
            ax.plot(*p[0], "o", ms=5, color="tab:green")
            ax.set_xlim(-0.65, 0.65)
            ax.set_ylim(-0.65, 0.65)
            ax.set_aspect("equal")
            ax.set_xticks([])
            ax.set_yticks([])
            if linha == 0:
                ax.set_title(ROTULOS.get(nome, nome), fontsize=10)
    fig.suptitle("Gestos sintéticos como a rede os vê: 16 pontos, do verde em diante")
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    fig.savefig(arq, dpi=120)
    plt.close(fig)


def treino(arq_pesos, fontes, n=1500, arq_reais=None, arq_figura=None):
    """Gera os gestos sintéticos, compara a rede com os moldes num conjunto que nenhum dos dois viu, e exporta."""
    X, y = dataset(n, semente=0)
    Xp, yp = dataset(max(200, n // 4), semente=1)
    Xr, yr = carrega_reais(arq_reais) if arq_reais else (np.zeros((0, N_IN)), np.zeros(0, int))
    print(f"{len(X)} exemplos sintéticos de treino ({n} por gesto, {3 * n} de nada), {len(Xp)} de prova"
          + (f", mais {len(Xr)} gravados no app (valem por 10)." if len(Xr) else "."))  # fmt: skip
    if len(Xr):  # os exemplos de verdade são poucos e valem mais que os sintéticos
        X, y = np.vstack([X] + [Xr] * 10), np.concatenate([y] + [yr] * 10)
    rede = treina(X, y)
    resultado = {
        "moldes (o mais parecido)": mede_acerto(Moldes().fit(X, y).predict(Xp), yp),
        f"rede {'-'.join(map(str, OCULTAS))} tanh": mede_acerto(decide(rede.predict_proba(Xp)), yp),
    }
    print(f"\n  {'':<26}{'gesto certo':>12}{'trocado':>9}{'recusado':>10}{'nada que disparou':>20}")
    for nome, m in resultado.items():
        print(f"  {nome:<26}{m['certo']:>11.1f}%{m['trocado']:>8.1f}%{m['recusado']:>9.1f}%{m['falso']:>19.1f}%")
    por_gesto = list(resultado.values())[1]["por_gesto"]
    print("\n  rede, gesto a gesto: " + ", ".join(f"{NOMES[i]} {v:.0f}%" for i, v in enumerate(por_gesto)))
    escreve_pesos(rede, arq_pesos)
    n_pesos = sum(w.size for w in rede.coefs_) + sum(b.size for b in rede.intercepts_)
    print(f"\n{arq_pesos}: {n_pesos} pesos ({n_pesos * 4} bytes).")
    conferido = confere_c(arq_pesos, fontes)
    if conferido is None:
        print("Sem compilador C++ aqui: não conferi a conta da placa contra a do Python.")
    else:
        print(f"Placa (C) contra Python num fluxo de amostras: {conferido[0]} gestos, {conferido[1]} diferentes.")
    if arq_figura:
        figura(arq_figura)
        print(f"{arq_figura}: exemplos dos gestos sintéticos.")
    print("Agora grave a placa: pio run -t upload")
    return resultado, rede
