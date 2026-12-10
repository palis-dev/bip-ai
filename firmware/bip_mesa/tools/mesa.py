#!/usr/bin/env python3
"""mesa: calibra a mesa de escrita do bip-mesa (dois sensores de distância) com aprendizado de máquina.

    mesa.py grade                        gera dados/grade.pdf: a folha com os pontos, para imprimir em 100%
    mesa.py coleta <porta>               percorre os pontos da folha e grava dados/coleta.csv
    mesa.py treino                       compara os modelos, treina a rede e grava src/modelo_pesos.h
    mesa.py app <porta>                  abre no navegador o app que desenha ao vivo o que a placa manda
    mesa.py ver <porta>                  o mesmo traço numa janela simples do matplotlib

    mesa.py gestos                       treina a rede dos gestos com gestos sintéticos e grava src/gesto_pesos.h

    mesa.py app --sim                    o app sem placa: um dedo simulado desenha os gestos (para conhecer a página)
    mesa.py coleta --sim                 a coleta sem placa, com sensores simulados (para testar o caminho todo)

A porta é a USB marcada "UART"/"COM" da DevKitC (no macOS, /dev/cu.usbserial-* ou /dev/cu.wchusbserial*).
Depois do treino, grave a placa de novo (pio run -t upload): os pesos vão dentro do firmware.

Precisa de numpy, scipy, scikit-learn, matplotlib e pyserial (pip install -r requirements.txt). Ver ../README.md.
"""

import argparse
import csv
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time

import numpy as np

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
import gestos  # noqa: E402  (o vizinho tools/gestos.py: os gestos e a rede que os reconhece)

RAIZ = os.path.dirname(AQUI)
DADOS = os.environ.get("BIP_MESA_DADOS") or os.path.join(RAIZ, "dados")  # os testes apontam para outra pasta
FONTES = os.path.join(RAIZ, "src")
PESOS_GESTOS = os.path.join(FONTES, "gesto_pesos.h")
GESTOS_REAIS = os.path.join(DADOS, "gestos_reais.csv")  # exemplos gravados no app; entram no próximo treino

AREA = 100.0  # lado da área de escrita (mm); a origem é o canto de baixo à esquerda
DIST = 210.0  # do sensor até a borda mais próxima da área: o cone de ~27° precisa abrir até cobrir os 100 mm
COLUNAS = ["passada", "prova", "ponto", "gx", "gy", "t", "dx", "sx", "ax", "okx", "dy", "sy", "ay", "oky"]
# A rede que vai para a placa. Pequena e com bastante regularização de propósito: nos testes simulados, redes maiores
# ou com ALPHA menor às vezes decoravam o ruído e erravam o dobro entre os pontos; esta ficou estável em todos.
OCULTAS = (16, 16)
ALPHA = 1.0
NOME_REDE = f"rede {'-'.join(map(str, OCULTAS))} tanh"


def pontos(passo, prova=False):
    """Os pontos da grade, em vai e vem (a mão anda pouco de um para o outro).

    Os de treino ficam nos cruzamentos; os de prova, no meio dos quadrados, onde nenhum ponto de treino esteve.
    """
    eixo = np.arange(passo / 2 if prova else 0, AREA + 1e-6, passo)
    saida = []
    for i, y in enumerate(eixo):
        for x in eixo if i % 2 == 0 else eixo[::-1]:
            saida.append((float(x), float(y)))
    return saida


# ---------------------------------------------------------------- de onde vêm as amostras


class Placa:
    def __init__(self, porta):
        import serial

        self.serial = serial.Serial(porta, 115200, timeout=1)

    def limpa(self):
        self.serial.reset_input_buffer()
        self.serial.readline()  # o resto de uma linha cortada

    def mensagem(self):
        """A próxima linha JSON da placa (amostra, hello ou erro), ou None se ela ficou 1 s calada."""
        while True:
            linha = self.serial.readline()
            if not linha:
                return None
            try:
                msg = json.loads(linha)
            except ValueError:
                continue
            if isinstance(msg, dict):
                return msg

    def envia(self, linha):
        self.serial.write(linha.encode("ascii", "ignore") + b"\n")

    def amostra(self, gx=None, gy=None):
        """A próxima amostra da placa, ou None se ela ficou 1 s calada."""
        while True:
            msg = self.mensagem()
            if msg is None or msg.get("ev") == "amostra":
                return msg
            if msg.get("ev") == "erro":
                print("  placa:", msg.get("msg"))


class Simulador:
    """Sensores de mentira, só para exercitar a coleta e o treino sem a placa. Destro: sensor X à esquerda, Y em cima.

    Cada sensor devolve a média, pesada pelo sinal, das distâncias à caneta e à mão que a segura (o chip não separa
    dois alvos tão próximos), dentro de um cone que perde sensibilidade para as bordas. É um palpite do comportamento
    real, não uma medida dele: quem decide o melhor modelo é a coleta de verdade.
    """

    ABERTURA = math.radians(11)

    def __init__(self, semente=0, ruido_mm=1.5):
        self.rng = np.random.default_rng(semente)
        self.ruido_mm = ruido_mm
        self.pega = np.zeros(2)
        self.t = 0

    def limpa(self):
        self.pega = self.rng.normal(0, 3, 2)  # cada vez que a caneta pousa, a mão fica um pouco diferente

    def _sensor(self, pos, eixo, caneta, mao):
        soma = soma_d = 0.0
        for alvo, raio, brilho in ((caneta, 5.0, 1.0), (mao, 25.0, 2.0)):
            v = alvo - pos
            r = float(np.hypot(*v))
            angulo = math.acos(float(v @ eixo) / r)
            d = r - raio
            sinal = brilho * math.exp(-((angulo / self.ABERTURA) ** 2)) * 2.0 * (260.0 / d) ** 2
            soma += sinal
            soma_d += sinal * d
        d = soma_d / soma + 3.0 + self.rng.normal(0, self.ruido_mm * math.sqrt(2.0 / max(soma, 0.05)))
        return int(round(d)), soma * (1 + self.rng.normal(0, 0.03)), abs(self.rng.normal(0.03, 0.01)), soma > 0.1

    def amostra(self, gx, gy):
        caneta = np.array([gx, gy], float)
        mao = caneta + np.array([30.0, -35.0]) + self.pega + self.rng.normal(0, 1, 2)
        dx, sx, ax, okx = self._sensor(np.array([-DIST, AREA / 2]), np.array([1.0, 0.0]), caneta, mao)
        dy, sy, ay, oky = self._sensor(np.array([AREA / 2, AREA + DIST]), np.array([0.0, -1.0]), caneta, mao)
        self.t += 45
        return {"ev": "amostra", "t": self.t, "dx": dx, "sx": sx, "ax": ax, "okx": int(okx),
                "dy": dy, "sy": sy, "ay": ay, "oky": int(oky)}  # fmt: skip


# ---------------------------------------------------------------- grade e coleta


def grade(arq, passo):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig = plt.figure(figsize=(210 / 25.4, 297 / 25.4))  # A4 em pé, 1 unidade = 1 mm
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, 210)
    ax.set_ylim(0, 297)
    ax.axis("off")
    ox, oy = 70.0, 80.0
    ax.plot([ox, ox + AREA, ox + AREA, ox, ox], [oy, oy, oy + AREA, oy + AREA, oy], color="0.6", lw=0.5)
    for i, (x, y) in enumerate(pontos(passo), 1):
        ax.plot(ox + x, oy + y, "+", color="k", ms=6, mew=0.5)
        ax.text(ox + x + 1.5, oy + y + 1.5, str(i), fontsize=6, color="0.4")
    for i, (x, y) in enumerate(pontos(passo, prova=True), 1):
        ax.plot(ox + x, oy + y, "o", color="k", ms=3, mew=0.4, mfc="none")
        ax.text(ox + x + 1.5, oy + y + 1.5, f"P{i}", fontsize=5, color="0.4")
    meio = AREA / 2
    ax.annotate("", (10, oy + meio), (ox - 5, oy + meio), arrowprops={"arrowstyle": "->", "lw": 0.5})
    ax.text(12, oy + meio + 2, f"sensor X: nesta linha,\n{DIST:.0f} mm à esquerda da área,\nolhando para a direita", fontsize=7)
    ax.annotate("", (ox + meio, 287), (ox + meio, oy + AREA + 5), arrowprops={"arrowstyle": "->", "lw": 0.5})
    ax.text(ox + meio + 2, 262, f"sensor Y: nesta linha,\n{DIST:.0f} mm acima da área,\nolhando para baixo", fontsize=7)
    ax.plot([ox, ox + 100], [40, 40], color="k", lw=0.5)
    ax.plot([ox, ox], [38, 42], color="k", lw=0.5)
    ax.plot([ox + 100, ox + 100], [38, 42], color="k", lw=0.5)
    ax.text(ox, 33, "Confira com uma régua: este traço tem 100 mm. Se não tiver, imprima em 100% (tamanho real).", fontsize=7)
    ax.text(ox, 20, "+ pontos de treino (1, 2, 3...)     o pontos de prova (P1, P2...): medem o erro entre os pontos de treino", fontsize=7)
    ax.text(ox, 26, "Canhoto: gire a folha 180° (os sensores ficam à direita e embaixo).", fontsize=7)
    os.makedirs(os.path.dirname(arq), exist_ok=True)
    fig.savefig(arq)
    plt.close(fig)
    print(f"{arq}: {len(pontos(passo))} pontos de treino e {len(pontos(passo, prova=True))} de prova")


def proxima_passada(arq):
    if not os.path.exists(arq):
        return 1
    with open(arq, newline="") as f:
        return 1 + max((int(l["passada"]) for l in csv.DictReader(f)), default=0)


def coleta(fonte, arq, passo=20.0, passadas=3, n=25, pergunta=input, prazo_s=10.0):
    """Para cada ponto da folha: a pessoa pousa a caneta, aperta Enter, e n amostras válidas vão para o CSV.

    Depois das passadas de treino (nos +) vem uma de prova (nos o), que só serve para medir o erro.
    """
    os.makedirs(os.path.dirname(arq), exist_ok=True)
    primeira = proxima_passada(arq)
    rodadas = [(False, f"Treino {k + 1} de {passadas}, nos +") for k in range(passadas)] + [(True, "Prova, nos o")]
    with open(arq, "a", newline="") as f:
        grava = csv.writer(f)
        if primeira == 1:
            grava.writerow(COLUNAS)
        for passada, (prova, titulo) in enumerate(rodadas, primeira):
            print(f"{titulo}: segure a caneta como quando escreve.")
            lista = pontos(passo, prova)
            i = 0
            while i < len(lista):
                gx, gy = lista[i]
                nome = f"{'P' if prova else ''}{i + 1}"
                r = pergunta(f"  ponto {nome} de {len(lista)} (x={gx:g}, y={gy:g}): Enter mede, p pula, s sai > ").strip().lower()
                if r == "s":
                    return
                if r == "p":
                    i += 1
                    continue
                fonte.limpa()
                boas, vistas, ok_x, ok_y = [], 0, 0, 0
                fim = time.monotonic() + prazo_s
                while len(boas) < n and time.monotonic() < fim:
                    a = fonte.amostra(gx, gy)
                    if a is None:
                        continue
                    vistas += 1
                    ok_x += a["okx"]
                    ok_y += a["oky"]
                    if a["okx"] and a["oky"]:
                        boas.append(a)
                if len(boas) < n:
                    print(f"    não vi a caneta: de {vistas} medidas, X valeu em {ok_x} e Y em {ok_y}. Tente de novo.")
                    continue
                for a in boas:
                    grava.writerow([passada, int(prova), i, gx, gy] + [a[c] for c in COLUNAS[5:]])
                f.flush()
                i += 1
    print(f"{arq}: pronto. Agora rode: mesa.py treino")


# ---------------------------------------------------------------- modelos


def entradas(d, com_sinal):
    """As entradas da rede, na ordem que src/mesa_modelo.h espera."""
    colunas = [d["dx"], d["dy"]]
    if com_sinal:
        colunas += [np.log(d["sx"] + 0.01), np.log(d["sy"] + 0.01)]
    return np.column_stack(colunas).astype(float)


class Regua:
    """O jeito ingênuo: x só depende do sensor X, y só do sensor Y (uma reta para cada)."""

    def fit(self, X, Y):
        self.retas = [np.polyfit(X[:, k], Y[:, k], 1) for k in (0, 1)]
        return self

    def predict(self, X):
        return np.column_stack([np.polyval(self.retas[k], X[:, k]) for k in (0, 1)])


class Trilateracao:
    """A geometria certa para um alvo pontual: cruza os dois círculos. Ajusta a posição e o desvio de cada sensor."""

    @staticmethod
    def _cruza(p, X):
        x1, y1, x2, y2, o1, o2 = p
        r1, r2 = X[:, 0] + o1, X[:, 1] + o2
        dist = math.hypot(x2 - x1, y2 - y1)
        ux, uy = (x2 - x1) / dist, (y2 - y1) / dist
        a = (r1**2 - r2**2 + dist**2) / (2 * dist)
        h = np.sqrt(np.clip(r1**2 - a**2, 0, None))
        bx, by = x1 + a * ux, y1 + a * uy
        um = np.column_stack([bx - h * uy, by + h * ux])
        outro = np.column_stack([bx + h * uy, by - h * ux])
        centro = AREA / 2
        perto = ((um - centro) ** 2).sum(1) <= ((outro - centro) ** 2).sum(1)
        return np.where(perto[:, None], um, outro)

    def fit(self, X, Y):
        from scipy.optimize import least_squares

        # De que lado está cada sensor: se a distância cresce com a coordenada, ele está no lado do zero.
        lado_x = -DIST if np.corrcoef(X[:, 0], Y[:, 0])[0, 1] > 0 else AREA + DIST
        lado_y = -DIST if np.corrcoef(X[:, 1], Y[:, 1])[0, 1] > 0 else AREA + DIST
        p0 = [lado_x, AREA / 2, AREA / 2, lado_y, 0.0, 0.0]
        self.p = least_squares(lambda p: (self._cruza(p, X) - Y).ravel(), p0).x
        return self

    def predict(self, X):
        return self._cruza(self.p, X)


class Rede:
    """A rede que vai para a placa: entradas normalizadas, duas camadas tanh, saída em [-1, 1] vezes meia área."""

    def fit(self, X, Y):
        from sklearn.neural_network import MLPRegressor

        self.media, self.escala = X.mean(0), X.std(0) + 1e-9
        self.mlp = MLPRegressor(
            hidden_layer_sizes=OCULTAS, activation="tanh", solver="lbfgs", alpha=ALPHA, max_iter=3000, random_state=0
        )
        self.mlp.fit((X - self.media) / self.escala, (Y - AREA / 2) / (AREA / 2))
        return self

    def predict(self, X):
        return self.mlp.predict((X - self.media) / self.escala) * (AREA / 2) + AREA / 2


def _polinomio():
    from sklearn.linear_model import Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import PolynomialFeatures, StandardScaler

    return make_pipeline(StandardScaler(), PolynomialFeatures(3), Ridge(1e-3))


def _vizinhos():
    from sklearn.neighbors import KNeighborsRegressor
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    return make_pipeline(StandardScaler(), KNeighborsRegressor(5))


def _arvores():
    from sklearn.ensemble import HistGradientBoostingRegressor
    from sklearn.multioutput import MultiOutputRegressor

    return MultiOutputRegressor(HistGradientBoostingRegressor(random_state=0))


# nome, fábrica, usa só as distâncias (os modelos de geometria não têm onde pôr o sinal)
MODELOS = [
    ("régua (x=dx, y=dy)", Regua, True),
    ("trilateração", Trilateracao, True),
    ("polinômio grau 3", _polinomio, False),
    ("5 vizinhos", _vizinhos, False),
    ("árvores (boosting)", _arvores, False),
    (NOME_REDE, Rede, False),
]


def alvo(d):
    return np.column_stack([d["gx"], d["gy"]])


def carrega(arq):
    d = np.genfromtxt(arq, delimiter=",", names=True)
    return d[(d["okx"] > 0) & (d["oky"] > 0)]


def compara(d):
    """Treina cada modelo nos pontos de treino e mede nos de prova, que ficam entre eles.

    É a conta honesta: quando se escreve, a caneta passa entre os pontos da grade, não em cima deles. Medir nos
    próprios pontos (mesmo separando amostras) premia o modelo que decora os degraus da grade.
    Duas medidas, em mm: "média" é o erro de cada amostra, com o ruído do sensor junto; "viés" é o erro da média
    das amostras de cada ponto, o que sobra depois de filtrar o ruído e que só uma calibração melhor conserta.
    Devolve {(nome, com_sinal): (previsto, média, viés)} e imprime a tabela.
    """
    treino, prova = d[d["prova"] == 0], d[d["prova"] == 1]
    if not len(treino) or not len(prova):
        sys.exit("A coleta precisa de pontos de treino (+) e de prova (o): rode mesa.py coleta até o fim.")
    Y, Yp = alvo(treino), alvo(prova)
    resultado = {}
    print(f"\n{len(treino)} amostras de treino, {len(prova)} de prova. Erro em mm nos pontos de prova (média por amostra; viés depois de tirar o ruído):\n")
    print(f"  {'modelo':<22}{'só distâncias':>18}{'distâncias + sinal':>22}")
    print(f"  {'':<22}{'média   viés':>18}{'média   viés':>22}")
    ids = prova["ponto"].astype(int)
    for nome, fabrica, so_distancia in MODELOS:
        linha = f"  {nome:<22}"
        for com_sinal in (False, True):
            if com_sinal and so_distancia:
                linha += f"{'—':>22}"
                continue
            previsto = fabrica().fit(entradas(treino, com_sinal), Y).predict(entradas(prova, com_sinal))
            erro = np.hypot(*(previsto - Yp).T)
            desvio = np.array([(previsto[ids == i] - Yp[ids == i]).mean(0) for i in np.unique(ids)])
            vies = np.hypot(*desvio.T).mean()
            resultado[(nome, com_sinal)] = (previsto, erro.mean(), vies)
            texto = f"{erro.mean():5.1f}  {vies:5.1f}"
            linha += f"{texto:>22}" if com_sinal else f"{texto:>18}"
        print(linha)
    return resultado


def escreve_pesos(rede, arq):
    def vetor(nome, valores):
        corpo = ", ".join(f"{v:.8e}f" for v in np.asarray(valores, float).ravel())
        return f"static const float {nome}[] = {{{corpo}}};\n"

    w, b = rede.mlp.coefs_, rede.mlp.intercepts_
    with open(arq, "w") as f:
        f.write("// Gerado por tools/mesa.py treino: não edite. Entradas e contas em mesa_modelo.h.\n#pragma once\n")
        f.write(f"#define MESA_TEM_MODELO 1\n#define MESA_N_IN {len(rede.media)}\n")
        f.write(f"#define MESA_N_H1 {w[0].shape[1]}\n#define MESA_N_H2 {w[1].shape[1]}\n")
        f.write(f"#define MESA_SAIDA_CENTRO {AREA / 2:.1f}f\n#define MESA_SAIDA_ESCALA {AREA / 2:.1f}f\n")
        f.write(vetor("MESA_MEDIA", rede.media) + vetor("MESA_ESCALA", rede.escala))
        for k in range(3):
            f.write(vetor(f"MESA_W{k + 1}", w[k]) + vetor(f"MESA_B{k + 1}", b[k]))


def confere_c(rede, d, arq_pesos):
    """Compila src/mesa_modelo.h no computador com os pesos gerados e compara com a rede do treino.

    Devolve a maior diferença em mm, ou None se não há compilador.
    """
    compilador = shutil.which("c++") or shutil.which("g++") or shutil.which("clang++")
    if not compilador:
        return None
    with tempfile.TemporaryDirectory() as pasta:
        shutil.copy(os.path.join(FONTES, "mesa_modelo.h"), pasta)
        shutil.copy(arq_pesos, os.path.join(pasta, "modelo_pesos.h"))
        with open(os.path.join(pasta, "confere.cpp"), "w") as f:
            f.write(
                '#include <cstdio>\n#include "mesa_modelo.h"\n'
                "int main() { float dx, sx, dy, sy, x, y;\n"
                '  while (scanf("%f %f %f %f", &dx, &sx, &dy, &sy) == 4) {\n'
                '    mesa_prever(dx, sx, dy, sy, &x, &y); printf("%.4f %.4f\\n", x, y); }\n'
                "  return 0; }\n"
            )
        binario = os.path.join(pasta, "confere")
        subprocess.run([compilador, "-std=c++17", "-O1", "-o", binario, os.path.join(pasta, "confere.cpp")], check=True)
        texto = "".join(f"{a['dx']:.0f} {a['sx']:.6f} {a['dy']:.0f} {a['sy']:.6f}\n" for a in d)
        saida = subprocess.run([binario], input=texto, capture_output=True, text=True, check=True).stdout
    na_placa = np.array([l.split() for l in saida.splitlines()], float)
    no_treino = rede.predict(entradas(d, len(rede.media) == 4))
    return float(np.abs(na_placa - no_treino).max())


def figura(d, resultado, escolhida, arq):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    prova = d[d["prova"] == 1]
    fig, eixos = plt.subplots(1, 3, figsize=(15, 5.4))
    paineis = [("régua (x=dx, y=dy)", False), ("trilateração", False), escolhida]
    for ax, chave in zip(eixos, paineis):
        previsto, media, vies = resultado[chave]
        ax.scatter(previsto[:, 0], previsto[:, 1], s=3, alpha=0.25, color="tab:blue")
        ax.plot(prova["gx"], prova["gy"], "+", color="k", ms=9)
        ax.set_title(f"{chave[0]}{' + sinal' if chave[1] else ''}\nerro médio {media:.1f} mm, viés {vies:.1f} mm")
        ax.set_xlim(-25, AREA + 25)
        ax.set_ylim(-25, AREA + 25)
        ax.set_aspect("equal")
    fig.suptitle("Onde a caneta estava (+) e onde cada modelo disse que estava, nos pontos de prova")
    fig.tight_layout(rect=(0, 0, 1, 0.96))
    fig.savefig(arq, dpi=130)
    plt.close(fig)


def treino(arq_dados, arq_pesos, arq_figura=None, entradas_forcadas=None):
    d = carrega(arq_dados)
    resultado = compara(d)
    sem, com = resultado[(NOME_REDE, False)][1], resultado[(NOME_REDE, True)][1]
    # O sinal muda com a cor da caneta e com a luz: só entra na placa se ajudar de verdade.
    com_sinal = com < 0.9 * sem if entradas_forcadas is None else entradas_forcadas == "sinal"
    print(f"\nRede só com distâncias: {sem:.1f} mm. Com o sinal: {com:.1f} mm. Vai para a placa: "
          f"{'distâncias + sinal' if com_sinal else 'só distâncias'}.")  # fmt: skip
    rede = Rede().fit(entradas(d, com_sinal), alvo(d))  # a que vai para a placa aprende também com a prova
    escreve_pesos(rede, arq_pesos)
    n_pesos = sum(w.size for w in rede.mlp.coefs_) + sum(b.size for b in rede.mlp.intercepts_)
    print(f"{arq_pesos}: {n_pesos} pesos ({n_pesos * 4} bytes).")
    diferenca = confere_c(rede, d, arq_pesos)
    if diferenca is None:
        print("Sem compilador C++ aqui: não conferi a conta da placa contra a do treino.")
    else:
        print(f"Conta da placa (C) contra a do treino (Python): diferença máxima de {diferenca:.4f} mm.")
    if arq_figura:
        figura(d, resultado, (NOME_REDE, com_sinal), arq_figura)
        print(f"{arq_figura}: a comparação em figura.")
    print("Agora grave a placa: pio run -t upload")
    return resultado, rede


# ---------------------------------------------------------------- ver ao vivo


def ver(porta, rastro_s=4.0, suave=0.5):
    import matplotlib.pyplot as plt

    placa = Placa(porta)
    placa.serial.timeout = 0.05
    plt.ion()
    fig, ax = plt.subplots(figsize=(6, 6))
    ax.set_xlim(-10, AREA + 10)
    ax.set_ylim(-10, AREA + 10)
    ax.set_aspect("equal")
    ax.plot([0, AREA, AREA, 0, 0], [0, 0, AREA, AREA, 0], color="0.7", lw=0.8)
    (linha,) = ax.plot([], [], color="tab:blue", lw=2)
    (ponta,) = ax.plot([], [], "o", color="tab:red")
    rastro, filtrado, avisou = [], None, False
    while plt.fignum_exists(fig.number):
        a = placa.amostra()
        agora = time.monotonic()
        if a and "x" in a:
            p = np.array([a["x"], a["y"]])
            filtrado = p if filtrado is None else suave * p + (1 - suave) * filtrado
            rastro.append((agora, *filtrado))
        elif a and a["okx"] and a["oky"] and not avisou:
            print("A placa vê a caneta mas não manda x, y: falta treinar (mesa.py treino) e gravar de novo.")
            avisou = True
        elif a:
            filtrado = None  # caneta saiu: o próximo traço não emenda neste
            rastro.append((agora, np.nan, np.nan))
        rastro = [r for r in rastro if agora - r[0] < rastro_s]
        if rastro:
            linha.set_data([r[1] for r in rastro], [r[2] for r in rastro])
            ponta.set_data([rastro[-1][1]], [rastro[-1][2]])
        plt.pause(0.001)


# ---------------------------------------------------------------- app no navegador


class MesaSimulada:
    """Faz o papel da placa no app: um dedo que desenha gestos ao acaso, recortados e reconhecidos como na placa.

    Guarda as ações na memória e responde às mesmas linhas que o firmware (A, T, P), só não digita nada.
    Apresenta-se como "simulado" no app, para ninguém confundir com a placa.
    """

    def __init__(self, semente=3):
        from collections import deque

        self.rng = np.random.default_rng(semente)
        self.sim = Simulador(semente=semente)
        self.classificador = gestos.Classificador(PESOS_GESTOS)
        self.segmentador = gestos.Segmentador()
        self.acoes = [{"t": "n", "m": 0, "k": 0, "c": 0, "x": ""} for _ in gestos.GESTOS]
        self.pausado = False
        self.inicio = time.monotonic()
        self.roteiro = deque()  # (presente, x e y verdadeiros, x e y medidos) das próximas amostras
        hello = {"ev": "hello", "fw": "simulado", "chip_x": "simulado", "chip_y": "simulado", "modelo": 1,
                 "gestos": gestos.GESTOS}  # fmt: skip
        self.fila = deque([hello, self._acoes()])

    def _acoes(self):
        return {"ev": "acoes", "usb": 1, "pausado": int(self.pausado), "lista": [dict(a) for a in self.acoes]}

    def _age(self, i):
        return self.acoes[i]["t"] != "n"

    def envia(self, linha):
        partes = linha.split(" ", 6)
        try:
            if partes[0] == "A":
                i, tipo = int(partes[1]), partes[2]
                if 0 <= i < len(self.acoes) and tipo in ("n", "k", "m", "x"):
                    self.acoes[i] = {"t": tipo, "m": int(partes[3]) & 15, "k": int(partes[4]), "c": int(partes[5]),
                                     "x": partes[6][:40] if len(partes) > 6 else ""}  # fmt: skip
            elif partes[0] == "P":
                self.pausado = partes[1] != "0"
            elif partes[0] == "T" and 0 <= int(partes[1]) < len(self.acoes):
                self._age(int(partes[1]))
        except (ValueError, IndexError):
            pass
        self.fila.append(self._acoes())

    def _roteiro(self, pos):
        medido = np.round(pos + self.rng.normal(0, 1.2, pos.shape), 1)
        return [(True, float(g[0]), float(g[1]), float(m[0]), float(m[1])) for g, m in zip(pos, medido)]

    def mensagem(self):
        if self.fila:
            return self.fila.popleft()
        time.sleep(1 / gestos.TAXA)
        if not self.roteiro:  # o próximo gesto (às vezes um rabisco que não é gesto) e um tempo com o dedo fora
            rotulo = gestos.NADA if self.rng.random() < 0.15 else int(self.rng.integers(gestos.NADA))
            self.roteiro.extend(self._roteiro(gestos.caminho(rotulo, self.rng)[0]))
            self.roteiro.extend([(False, 0.0, 0.0, 0.0, 0.0)] * 20)
        presente, gx, gy, mx, my = self.roteiro.popleft()
        a = self.sim.amostra(gx if presente else AREA / 2, gy if presente else AREA / 2)
        a["t"] = int((time.monotonic() - self.inicio) * 1000)
        if presente:
            a["x"], a["y"] = mx, my
        else:  # dedo fora da mesa: os sensores não veem nada
            a.update(okx=0, oky=0, dx=8190, dy=8190, sx=0.0, sy=0.0)
        fim = self.segmentador.alimenta(presente and gestos.no_portao(a.get("x", 0), a.get("y", 0)), a.get("x", 0), a.get("y", 0))
        if fim:
            i, p, f, palpite = self.classificador.gesto(fim)
            agiu = i != gestos.NADA and not self.pausado and self._age(i)
            self.fila.append({"ev": "gesto", "i": i, "nome": gestos.NOMES[i], "p": round(p, 2),
                              "palpite": gestos.NOMES[palpite], "n": len(fim), "agiu": int(agiu),
                              "pts": [round(float(v), 3) for v in f] if f is not None else [0.0] * gestos.N_IN})  # fmt: skip
        return a


def linha_de_acao(i, acao):
    """A linha que define na placa a ação de um gesto, a partir do que a página mandou. None se não faz sentido."""
    try:
        i, tipo = int(i), str(acao.get("t", "n"))
        mods, tecla, cod = int(acao.get("m", 0)), int(acao.get("k", 0)), int(acao.get("c", 0))
    except (TypeError, ValueError, AttributeError):
        return None
    if not 0 <= i < gestos.NADA or tipo not in ("n", "k", "m", "x"):
        return None
    if not (0 <= mods < 16 and 0 <= tecla < 256 and 0 <= cod < 65536):
        return None
    texto = "".join(c for c in str(acao.get("x", "")) if " " <= c <= "~")[:40]  # o teclado USB só digita o ASCII
    return f"A {i} {tipo} {mods} {tecla} {cod} {texto}"


def app(abre_fonte, porta_http=8137, abre_navegador=True):
    """Serve a página do app e repassa a ela, em tempo real, cada linha que a placa manda.

    A página fica em tools/app.html. As linhas vão por /eventos (Server-Sent Events). Se a placa cair ou a porta
    serial sumir, o app avisa na página e tenta de novo a cada 2 s.
    """
    import queue
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    ouvintes, trava = set(), threading.Lock()
    formas = [{"id": nome, "rotulo": gestos.ROTULOS.get(nome, nome), "forma": gestos.molde(nome)[0].round(3).tolist()}
              for nome in gestos.GESTOS]  # fmt: skip
    # o que quem chega depois precisa saber
    lembrados = {"config": {"ev": "config", "area": AREA, "dist": DIST, "gestos": formas, "limiar": gestos.LIMIAR}}  # fmt: skip
    ligada = {"fonte": None}  # a placa (ou o simulador) aberta agora, para as linhas que a página manda

    def publica(msg):
        if msg.get("ev") in ("hello", "estado", "acoes"):
            lembrados[msg["ev"]] = msg
        texto = json.dumps(msg)
        with trava:
            for fila in ouvintes:
                try:
                    fila.put_nowait(texto)
                except queue.Full:
                    pass  # navegador lento: perde amostras, não trava a leitura

    def leitor():
        while True:
            try:
                fonte = abre_fonte()
                ligada["fonte"] = fonte
                publica({"ev": "estado", "ligado": True})
                fonte.envia("?")  # a placa já estava ligada: peça o hello e as ações de novo
                while True:
                    msg = fonte.mensagem()
                    if msg:
                        publica(msg)
            except Exception as erro:
                ligada["fonte"] = None
                publica({"ev": "estado", "ligado": False, "erro": str(erro)})
                time.sleep(2)

    class Pedido(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path == "/eventos":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                fila = queue.Queue(maxsize=500)
                for msg in list(lembrados.values()):
                    fila.put_nowait(json.dumps(msg))
                with trava:
                    ouvintes.add(fila)
                try:
                    while True:
                        try:
                            self.wfile.write(f"data: {fila.get(timeout=10)}\n\n".encode())
                        except queue.Empty:
                            self.wfile.write(b": vivo\n\n")
                        self.wfile.flush()
                except OSError:
                    pass
                finally:
                    with trava:
                        ouvintes.discard(fila)
            elif self.path in ("/", "/index.html"):
                with open(os.path.join(AQUI, "app.html"), "rb") as f:
                    corpo = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(corpo)))
                self.end_headers()
                self.wfile.write(corpo)
            else:
                self.send_error(404)

        def responde(self, codigo, corpo=None):
            dados = json.dumps(corpo or {}).encode()
            self.send_response(codigo)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(dados)))
            self.end_headers()
            self.wfile.write(dados)

        def do_POST(self):
            # Só a própria página manda comandos: outro site aberto no navegador não consegue mandar JSON para cá
            # sem pedir licença antes, e a origem dele não bate.
            origem = self.headers.get("Origin")
            if self.headers.get("Content-Type") != "application/json" or (origem and origem not in locais):
                return self.responde(403)
            try:
                pedido = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 4096)))
            except ValueError:
                return self.responde(400)
            if not isinstance(pedido, dict):
                return self.responde(400)
            if self.path == "/exemplo":  # modo ensinar: um gesto feito de verdade vira exemplo do próximo treino
                rotulo, pts = pedido.get("rotulo"), pedido.get("pts")
                if rotulo not in gestos.NOMES or not isinstance(pts, list) or len(pts) != gestos.N_IN:
                    return self.responde(400)
                try:
                    valores = [f"{float(v):.3f}" for v in pts]
                except (TypeError, ValueError):
                    return self.responde(400)
                os.makedirs(DADOS, exist_ok=True)
                with trava, open(GESTOS_REAIS, "a", newline="") as f:
                    csv.writer(f).writerow([rotulo] + valores)
                _, y = gestos.carrega_reais(GESTOS_REAIS)
                return self.responde(200, {"total": int((y == gestos.NOMES.index(rotulo)).sum())})
            try:
                if self.path == "/acao":
                    linha = linha_de_acao(pedido.get("i"), pedido.get("acao"))
                elif self.path == "/testar":
                    linha = f"T {int(pedido.get('i'))}"
                elif self.path == "/pausa":
                    linha = f"P {int(bool(pedido.get('pausado')))}"
                else:
                    return self.responde(404)
            except (TypeError, ValueError):
                linha = None
            fonte = ligada["fonte"]
            if linha is None:
                return self.responde(400)
            if fonte is None:
                return self.responde(503, {"erro": "sem placa"})
            try:
                fonte.envia(linha)
            except Exception as erro:
                return self.responde(503, {"erro": str(erro)})
            self.responde(200)

    locais = {f"http://127.0.0.1:{porta_http}", f"http://localhost:{porta_http}"}
    servidor = ThreadingHTTPServer(("127.0.0.1", porta_http), Pedido)
    servidor.daemon_threads = True
    threading.Thread(target=leitor, daemon=True).start()
    endereco = f"http://127.0.0.1:{porta_http}"
    print(f"App da mesa em {endereco} (Ctrl+C para sair)", flush=True)
    if abre_navegador:
        import webbrowser

        webbrowser.open(endereco)
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        servidor.server_close()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("grade")
    p.add_argument("--passo", type=float, default=20.0, help="mm entre os pontos (padrão 20: 36 pontos)")
    p = sub.add_parser("coleta")
    p.add_argument("porta", nargs="?")
    p.add_argument("--sim", action="store_true", help="sensores simulados, sem placa")
    p.add_argument("--passo", type=float, default=20.0)
    p.add_argument("--passadas", type=int, default=3)
    p.add_argument("--amostras", type=int, default=25, help="por ponto, por passada")
    p.add_argument("--arquivo", default=None)
    p = sub.add_parser("treino")
    p.add_argument("--arquivo", default=os.path.join(DADOS, "coleta.csv"))
    p.add_argument("--entradas", choices=["distancia", "sinal"], help="força as entradas da rede")
    p = sub.add_parser("app")
    p.add_argument("porta", nargs="?")
    p.add_argument("--sim", action="store_true", help="dedo simulado desenhando gestos, sem placa")
    p.add_argument("--http", type=int, default=8137, help="porta do app no navegador (padrão 8137)")
    p.add_argument("--sem-navegador", action="store_true", help="não abre o navegador sozinho")
    p = sub.add_parser("ver")
    p.add_argument("porta")
    p = sub.add_parser("gestos")
    p.add_argument("--exemplos", type=int, default=1500, help="gestos sintéticos de cada tipo (padrão 1500)")
    a = ap.parse_args(argv)

    if a.cmd == "grade":
        grade(os.path.join(DADOS, "grade.pdf"), a.passo)
    elif a.cmd == "coleta":
        if not a.sim and not a.porta:
            ap.error("diga a porta da placa, ou --sim")
        arq = a.arquivo or os.path.join(DADOS, "coleta_sim.csv" if a.sim else "coleta.csv")
        fonte = Simulador() if a.sim else Placa(a.porta)
        coleta(fonte, arq, a.passo, a.passadas, a.amostras, pergunta=(lambda _: "") if a.sim else input)
    elif a.cmd == "treino":
        treino(a.arquivo, os.path.join(FONTES, "modelo_pesos.h"), os.path.join(DADOS, "calibracao.png"), a.entradas)
    elif a.cmd == "app":
        if not a.sim and not a.porta:
            ap.error("diga a porta da placa, ou --sim")
        app(MesaSimulada if a.sim else (lambda: Placa(a.porta)), a.http, not a.sem_navegador)
    elif a.cmd == "ver":
        ver(a.porta)
    elif a.cmd == "gestos":
        gestos.treino(PESOS_GESTOS, FONTES, a.exemplos, GESTOS_REAIS, os.path.join(DADOS, "gestos.png"))


if __name__ == "__main__":
    sys.exit(main())
