"""Grava o STL das tampas dos sensores sem abrir o Fusion: `python gera_stl.py`.

Só serve para peças feitas de caixas (as tampas são). Antes de gravar, confere que a tampa montada não atravessa
o pilar nem a plaquinha do sensor.
"""

import os
import struct
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import BipMesa as B  # noqa: E402


def caixas(passos):
    """Os passos de uma peça como caixas (x0, y0, z0, x1, y1, z1); só união de retângulos."""
    saida = []
    for operacao, z, altura, formas in passos:
        for forma in formas:
            if operacao != '+' or forma[0] != 'r':
                raise ValueError('só sei unir caixas')
            saida.append((forma[1], forma[2], z, forma[3], forma[4], z + altura))
    return saida


def malha(lista):
    """Triângulos da casca da união das caixas: fechada, sem faces internas."""
    eixos = [np.unique(np.round([c[i] for c in lista] + [c[i + 3] for c in lista], 6)) for i in range(3)]
    cheio = np.zeros([len(e) - 1 for e in eixos], bool)
    for c in lista:
        i = [np.searchsorted(eixos[k], np.round((c[k], c[k + 3]), 6)) for k in range(3)]
        cheio[i[0][0]:i[0][1], i[1][0]:i[1][1], i[2][0]:i[2][1]] = True
    borda = np.pad(cheio, 1)
    tris = []
    for ix, iy, iz in np.argwhere(cheio):
        lo = [eixos[0][ix], eixos[1][iy], eixos[2][iz]]
        hi = [eixos[0][ix + 1], eixos[1][iy + 1], eixos[2][iz + 1]]
        for k in range(3):
            for lado in (0, 1):
                viz = [ix + 1, iy + 1, iz + 1]
                viz[k] += 1 if lado else -1
                if borda[tuple(viz)]:
                    continue
                a, b = (k + 1) % 3, (k + 2) % 3
                q = []
                for da, db in ((0, 0), (1, 0), (1, 1), (0, 1)):
                    p = [0.0, 0.0, 0.0]
                    p[k] = hi[k] if lado else lo[k]
                    p[a] = hi[a] if da else lo[a]
                    p[b] = hi[b] if db else lo[b]
                    q.append(p)
                if not lado:
                    q.reverse()
                tris += [(q[0], q[1], q[2]), (q[0], q[2], q[3])]
    return np.array(tris)


def grava_stl(arquivo, tris):
    normais = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    normais /= np.linalg.norm(normais, axis=1)[:, None]
    with open(arquivo, 'wb') as f:
        f.write(b'bip-mesa'.ljust(80, b' '))
        f.write(struct.pack('<I', len(tris)))
        for n, t in zip(normais, tris):
            f.write(struct.pack('<12fH', *n, *t.ravel(), 0))


def fechada(tris):
    """Cada aresta aparece uma vez em cada sentido?"""
    conta = {}
    for t in np.round(tris, 5):
        for i in range(3):
            a, b = tuple(t[i]), tuple(t[(i + 1) % 3])
            conta[(a, b)] = conta.get((a, b), 0) + 1
    return all(n == 1 and conta.get((b, a)) == 1 for (a, b), n in conta.items())


def confere_encaixe(m):
    """A tampa montada não pode ocupar o lugar do pilar nem da plaquinha. Devolve as folgas que sobraram."""
    fundo = B.CANALETA + 2 * B.ABA
    dentro, fora, meia = m['meia'] - B.CANALETA_P, m['meia'] + B.PILAR, m['meia']
    longe = 1e3
    solidos = [(B.ABA, -B.SENSOR_C / 2, B.ABA + B.SENSOR_T, B.SENSOR_C / 2, B.TAMPA_T + B.SOBRA_TOPO, longe)]
    for s in (-1, 1):
        for a0, v0, a1, v1 in ((0, dentro, B.ABA, fora), (B.ABA + B.CANALETA, dentro, fundo, fora),
                               (B.ABA, meia, B.ABA + B.CANALETA, fora)):
            solidos.append((a0, min(s * v0, s * v1), a1, max(s * v0, s * v1), B.TAMPA_T, longe))
    for t in B.caixas_tampa(m):
        for o in solidos:
            dentro_de = [min(t[k + (2 if k < 2 else 1)], o[k + (2 if k < 2 else 1)]) - max(t[k], o[k])
                         for k in (0, 1)] + [min(t[5], o[5]) - max(t[4], o[4])]
            if min(dentro_de) > 1e-6:
                raise RuntimeError('a tampa atravessa a torre: %r x %r' % (t, o))
    return {'dente_ate_plaquinha': B.SOBRA_TOPO - B.TAMPA_DENTE,
            'dente_na_canaleta': (B.CANALETA - B.TAMPA_DENTE_L) / 2, 'saia_no_pilar': B.TAMPA_FOLGA}


def main():
    m, lista = B.pecas()
    print('folgas (mm):', confere_encaixe(m))
    tampas = [c for nome, passos in lista if 'tampa' in nome for c in caixas(passos)]
    x = min(c[0] for c in tampas)
    y = min(c[1] for c in tampas)
    tampas = [(c[0] - x, c[1] - y, c[2], c[3] - x, c[4] - y, c[5]) for c in tampas]
    tris = malha(tampas)
    if not fechada(tris):
        raise RuntimeError('a malha não fechou')
    pasta = os.path.expanduser(B.PASTA_STL)
    os.makedirs(pasta, exist_ok=True)
    arquivo = os.path.join(pasta, 'bip-mesa-tampas.stl')
    grava_stl(arquivo, tris)
    v = tris.reshape(-1, 3)
    print('%s: %d triângulos, %.1f x %.1f x %.1f mm' % (arquivo, len(tris), *(v.max(0) - v.min(0))))


if __name__ == '__main__':
    main()
