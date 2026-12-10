"""Bip mesa: a base impressa da mesa de escrita com dois sensores de distância.

Script do Autodesk Fusion (Shift+S > BipMesa > Executar). Abre um documento
novo com cinco corpos para imprimir em 3D, sem suportes, já na posição de
impressão. A placa e os braços aparecem montados como ficam na mesa; as tampas,
ao lado, de cabeça para baixo (é assim que se imprimem):

  Bip mesa placa     a área de escrita: 100 x 100 mm marcada por um friso, com
                     os pontos de calibração afundados no tampo. Redondos são
                     os 36 de treino (a cada 20 mm); quadrados, os 25 de prova
                     (no meio dos quadrados). A ponta da caneta assenta neles,
                     o que dá uma posição mais certa que a folha impressa.
  Bip mesa braço X   uma régua que encaixa no meio da borda esquerda da placa
                     (encaixe de quebra-cabeça, de cima para baixo) e termina
                     numa torre onde o sensor entra por cima, como um cartão.
  Bip mesa braço Y   o mesmo braço, encaixado na borda de cima.
  Bip mesa tampa 1   a tampa da torre: veste os dois pilares por cima, de
  e tampa 2          pressão, e desce um dente em cada canaleta até quase tocar
                     a plaquinha, que assim não sobe. A frente (o laser) e o
                     fundo (os pinos e os fios) continuam livres. Fora do
                     Fusion, `python gera_stl.py` grava as duas num STL só.

As duas réguas são a mesma peça: dá para imprimir um STL duas vezes. Cada uma
tem ~215 mm; numa mesa de impressão menor que isso ela cabe na diagonal.

Eixos: os mesmos do firmware (firmware/bip_mesa). A origem é o canto de baixo
à esquerda da área de escrita, X para a direita, Y para longe de quem
escreve, Z sobe da mesa. Para canhoto, gire o conjunto montado 180 graus.

Na torre, a plaquinha do sensor fica em pé, com o lado comprido deitado e o
sensor virado para a área. As duas pontas dela descem por canaletas; o meio
fica livre na frente (o laser) e atrás (os pinos e os fios). A face da frente
da plaquinha fica a 210 mm da borda da área, que é a distância que o cone de
~27 graus precisa para cobrir os 100 mm.

Para escrever, ponha uma folha de papel por cima da placa: os pontos de
calibração são rasos e o papel passa por cima deles.

Nada aqui foi medido numa peça de verdade: as medidas da plaquinha do sensor
são as de catálogo. Confira as marcadas com [suposto] antes de imprimir.
"""

import os
import traceback

try:
    import adsk.core
    import adsk.fusion
except ImportError:  # fora do Fusion só a geometria (pecas) é usada
    adsk = None

# ---- medidas, em milímetros ------------------------------------------------
AREA = 100.0      # lado da área de escrita (igual ao AREA de tools/mesa.py)
DIST = 210.0      # da borda da área à face do sensor (igual ao DIST de tools/mesa.py)
PASSO = 20.0      # distância entre os pontos de calibração
BORDA = 15.0      # sobra de placa em volta da área
PLACA_T = 3.0     # espessura da placa e das réguas
PLACA_R = 4.0     # raio das quinas da placa (0 desliga)

PONTO_D = 2.0     # diâmetro dos pontos de treino (redondos)
PROVA_L = 1.8     # lado dos pontos de prova (quadrados)
PONTO_P = 0.6     # profundidade dos pontos
FRISO_L = 0.6     # largura do friso que contorna a área
FRISO_P = 0.3     # profundidade do friso

REGUA_L = 20.0    # largura da régua
ENCAIXE_PESCOCO_L = 10.0  # largura do pescoço do encaixe
ENCAIXE_PESCOCO_C = 3.5   # comprimento do pescoço
ENCAIXE_CABECA_L = 16.0   # largura da cabeça do encaixe
ENCAIXE_CABECA_C = 5.5    # comprimento da cabeça
ENCAIXE_FOLGA = 0.15      # folga do encaixe, por lado

SENSOR_C = 25.0   # lado comprido da plaquinha do sensor               [suposto]
SENSOR_A = 10.7   # lado curto (fica em pé)                            [suposto]
SENSOR_T = 1.6    # espessura da plaquinha                             [suposto]
SENSOR_FOLGA = 0.2  # folga no comprimento, por lado
CANALETA = 1.9    # largura da canaleta onde a plaquinha desce
CANALETA_P = 2.0  # quanto de cada ponta da plaquinha entra na canaleta
SENSOR_Z = 15.0   # do tampo ao centro da plaquinha
ABA = 2.5         # parede na frente e atrás da canaleta
PILAR = 3.0       # parede por fora da ponta da plaquinha
SOBRA_TOPO = 1.5  # quanto a torre passa da plaquinha
PE = 5.5          # quanto o pé da torre passa dela, para a frente e para trás

TAMPA_T = 2.0       # espessura do teto da tampa
TAMPA_PAREDE = 1.6  # parede da saia que abraça cada pilar
TAMPA_SAIA = 8.0    # quanto a saia desce pelo pilar
TAMPA_FOLGA = 0.15  # folga entre a saia e o pilar, por lado (apertou: aumente; caiu: diminua)
TAMPA_DENTE = 1.3   # quanto o dente desce na canaleta (a plaquinha fica SOBRA_TOPO abaixo do topo)
TAMPA_DENTE_L = 1.5  # espessura do dente (a canaleta tem CANALETA)
TAMPA_DENTE_C = 3.0  # quanto o dente avança para fora do pilar, por cima da plaquinha

# Pasta onde cada execução grava um STL por peça ('' não exporta): a pasta stl ao lado deste arquivo.
PASTA_STL = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'stl')
# -----------------------------------------------------------------------------

MM = 0.1  # a API do Fusion trabalha em centímetros

FALHAS = []  # acabamentos que o Fusion recusou; a peça continua válida


def medidas():
    """Cotas derivadas."""
    m = {}
    m['meia'] = SENSOR_C / 2 + SENSOR_FOLGA             # do centro à ponta da plaquinha, com folga
    m['u_face'] = DIST - BORDA                          # da borda da placa à face da plaquinha
    m['u_fundo'] = m['u_face'] + CANALETA + ABA         # fim da torre
    m['u_fim'] = m['u_fundo'] + PE                      # fim do pé
    m['encaixe'] = ENCAIXE_PESCOCO_C + ENCAIXE_CABECA_C  # quanto o braço entra na placa
    m['z_apoio'] = PLACA_T + SENSOR_Z - SENSOR_A / 2    # onde a plaquinha apoia
    m['z_topo'] = PLACA_T + SENSOR_Z + SENSOR_A / 2 + SOBRA_TOPO
    m['braco_c'] = m['encaixe'] + m['u_fim']            # comprimento da peça do braço
    m['braco_l'] = 2 * (m['meia'] + PILAR)              # largura da peça (no pé)
    if m['encaixe'] > BORDA - 3.0:
        raise RuntimeError('o encaixe chega perto demais da área: aumente BORDA')
    if SENSOR_Z < SENSOR_A / 2 + 3.0:
        raise RuntimeError('SENSOR_Z baixo demais: a plaquinha não tem onde apoiar')
    if CANALETA < SENSOR_T + 0.1:
        raise RuntimeError('a plaquinha não entra na canaleta')
    if TAMPA_DENTE > SOBRA_TOPO or TAMPA_DENTE_L > CANALETA - 0.2:
        raise RuntimeError('o dente da tampa não cabe na canaleta')
    return m


def _ret(x0, y0, x1, y1):
    return ('r', min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


def _no_braco(eixo, u0, v0, u1, v1):
    """Retângulo dado nas cotas do braço: u sai da borda da placa para fora, v atravessa."""
    if eixo == 'X':   # braço da esquerda, sensor olhando para +X
        return _ret(-BORDA - u0, AREA / 2 + v0, -BORDA - u1, AREA / 2 + v1)
    return _ret(AREA / 2 + v0, AREA + BORDA + u0, AREA / 2 + v1, AREA + BORDA + u1)  # de cima


def _encaixe(eixo, folga):
    """Pescoço e cabeça do encaixe (u negativo: dentro da placa), crescidos de `folga`."""
    pl, cl = ENCAIXE_PESCOCO_L / 2 + folga, ENCAIXE_CABECA_L / 2 + folga
    return [_no_braco(eixo, 1.0, -pl, -ENCAIXE_PESCOCO_C - 0.5, pl),
            _no_braco(eixo, -ENCAIXE_PESCOCO_C + folga, -cl,
                      -ENCAIXE_PESCOCO_C - ENCAIXE_CABECA_C - folga, cl)]


def pontos(prova=False):
    """Os pontos de calibração, na ordem em que a coleta pede (vai e vem, de baixo para cima)."""
    n = int(round(AREA / PASSO)) + (0 if prova else 1)
    eixo = [(PASSO / 2 if prova else 0.0) + i * PASSO for i in range(n)]
    saida = []
    for i, y in enumerate(eixo):
        for x in (eixo if i % 2 == 0 else eixo[::-1]):
            saida.append((x, y))
    return saida


def passos_placa(m):
    """Lista de (operação, z, altura, formas) da placa."""
    a, b = -BORDA, AREA + BORDA
    passos = [('+', 0.0, PLACA_T, [_ret(a, a, b, b)])]
    for eixo in ('X', 'Y'):
        passos.append(('-', -0.5, PLACA_T + 1.0, _encaixe(eixo, ENCAIXE_FOLGA)))
    f = FRISO_L / 2
    passos.append(('-', PLACA_T - FRISO_P, FRISO_P + 0.5, [
        _ret(-f, -f, AREA + f, f), _ret(-f, AREA - f, AREA + f, AREA + f),
        _ret(-f, -f, f, AREA + f), _ret(AREA - f, -f, AREA + f, AREA + f)]))
    passos.append(('-', PLACA_T - PONTO_P, PONTO_P + 0.5,
                   [('c', x, y, PONTO_D / 2) for x, y in pontos()]))
    q = PROVA_L / 2
    passos.append(('-', PLACA_T - PONTO_P, PONTO_P + 0.5,
                   [_ret(x - q, y - q, x + q, y + q) for x, y in pontos(prova=True)]))
    return passos


def passos_braco(m, eixo):
    """Lista de passos de um braço ('X' ou 'Y'), já no lugar onde encaixa na placa."""
    def r(u0, v0, u1, v1):
        return _no_braco(eixo, u0, v0, u1, v1)

    meia = m['meia']
    fora = meia + PILAR
    dentro = meia - CANALETA_P
    u_frente = m['u_face'] - ABA
    passos = [('+', 0.0, PLACA_T, [r(0.0, -REGUA_L / 2, m['u_fim'], REGUA_L / 2)])]
    passos.append(('+', 0.0, PLACA_T, _encaixe(eixo, 0.0)))
    passos.append(('+', 0.0, PLACA_T, [r(u_frente - PE, -fora, m['u_fim'], fora)]))
    # Os dois pilares da torre, cada um com a canaleta onde desce uma ponta da plaquinha.
    passos.append(('+', PLACA_T - 0.2, m['z_topo'] - PLACA_T + 0.2,
                   [r(u_frente, s * dentro, m['u_fundo'], s * fora) for s in (-1, 1)]))
    passos.append(('-', m['z_apoio'], m['z_topo'] - m['z_apoio'] + 1.0,
                   [r(m['u_face'], s * (dentro - 1.0), m['u_face'] + CANALETA, s * meia) for s in (-1, 1)]))
    return passos


def caixas_tampa(m):
    """A tampa em caixas (a0, v0, a1, v1, d0, d1), nas cotas da torre.

    a sai da frente do pilar para o fundo, v atravessa (0 no meio da plaquinha) e d desce a partir do lado de
    fora do teto. Na impressão ela fica de cabeça para baixo e d vira a altura.
    """
    fundo = CANALETA + 2 * ABA                    # o pilar vai de a = 0 até aqui
    dentro, fora = m['meia'] - CANALETA_P, m['meia'] + PILAR
    f, g = TAMPA_FOLGA, TAMPA_FOLGA + TAMPA_PAREDE
    rasgo = ABA + (CANALETA - TAMPA_DENTE_L) / 2  # onde o dente começa
    caixas = [(-g, -dentro, ABA + CANALETA + 0.6, dentro, 0.0, TAMPA_T)]  # a ponte; atrás dela, os fios passam
    for s in (-1, 1):
        def c(a0, v0, a1, v1, d0, d1):
            caixas.append((a0, min(s * v0, s * v1), a1, max(s * v0, s * v1), d0, d1))
        saia = TAMPA_T + TAMPA_SAIA
        c(-g, dentro, fundo + g, fora + g, 0.0, TAMPA_T)        # o teto do pilar
        c(-g, fora + f, fundo + g, fora + g, TAMPA_T, saia)     # a saia: por fora,
        c(-g, dentro, -f, fora + g, TAMPA_T, saia)              # na frente
        c(fundo + f, dentro, fundo + g, fora + g, TAMPA_T, saia)  # e atrás
        c(rasgo, dentro - TAMPA_DENTE_C, rasgo + TAMPA_DENTE_L, m['meia'] - 0.3,
          TAMPA_T, TAMPA_T + TAMPA_DENTE)                        # o dente que segura a plaquinha
    return caixas


def passos_tampa(m, x0, y0):
    """Uma tampa na posição de impressão (o teto na mesa), com o meio da frente em (x0, y0)."""
    return [('+', d0, d1 - d0, [_ret(x0 + v0, y0 + a0, x0 + v1, y0 + a1)])
            for a0, v0, a1, v1, d0, d1 in caixas_tampa(m)]


def pecas():
    """Todas as peças: [(nome, passos)]. Placa e braços montados; as tampas ao lado, como se imprimem."""
    m = medidas()
    x0 = AREA + BORDA + 15.0 + m['braco_l'] / 2
    return m, [('Bip mesa placa', passos_placa(m)),
               ('Bip mesa braco X', passos_braco(m, 'X')),
               ('Bip mesa braco Y', passos_braco(m, 'Y')),
               ('Bip mesa tampa 1', passos_tampa(m, x0, 0.0)),
               ('Bip mesa tampa 2', passos_tampa(m, x0, 25.0))]


# ---- Fusion ------------------------------------------------------------------

def _valor(v):
    return adsk.core.ValueInput.createByReal(v)


def _plano(comp, z):
    """Plano paralelo ao XY na altura z (cm)."""
    if abs(z) < 1e-9:
        return comp.xYConstructionPlane
    entrada = comp.constructionPlanes.createInput()
    entrada.setByOffset(comp.xYConstructionPlane, _valor(z))
    return comp.constructionPlanes.add(entrada)


def _esboco(comp, z, formas):
    """Esboço na altura z (mm) com um retângulo ou círculo por forma, em mm."""
    esboco = comp.sketches.add(_plano(comp, z * MM))
    esboco.isComputeDeferred = True
    for forma in formas:
        if forma[0] == 'r':
            _, x0, y0, x1, y1 = forma
            esboco.sketchCurves.sketchLines.addTwoPointRectangle(
                adsk.core.Point3D.create(x0 * MM, y0 * MM, 0),
                adsk.core.Point3D.create(x1 * MM, y1 * MM, 0))
        else:
            _, x, y, r = forma
            esboco.sketchCurves.sketchCircles.addByCenterRadius(
                adsk.core.Point3D.create(x * MM, y * MM, 0), r * MM)
    esboco.isComputeDeferred = False
    return esboco


def _extruda(comp, esboco, altura, operacao, corpo=None):
    """Extruda todos os perfis do esboço; com corpo, só mexe nele."""
    perfis = adsk.core.ObjectCollection.create()
    for p in esboco.profiles:
        perfis.add(p)
    if perfis.count == 0:
        raise RuntimeError('o esboço não fechou nenhum perfil')
    extrusoes = comp.features.extrudeFeatures
    entrada = extrusoes.createInput(perfis, operacao)
    entrada.setDistanceExtent(False, _valor(altura * MM))
    if corpo is not None:
        entrada.participantBodies = [corpo]
    return extrusoes.add(entrada)


def _arredonda_quinas(comp, corpo, raio):
    """Arredonda as arestas verticais do corpo (use enquanto ele é um bloco)."""
    arestas = adsk.core.ObjectCollection.create()
    for aresta in corpo.edges:
        geo = aresta.geometry
        if not isinstance(geo, adsk.core.Line3D):
            continue
        a, b = geo.startPoint, geo.endPoint
        if abs(a.x - b.x) < 1e-6 and abs(a.y - b.y) < 1e-6:
            arestas.add(aresta)
    if arestas.count == 0:
        raise RuntimeError('nenhuma aresta vertical')
    filetes = comp.features.filletFeatures
    entrada = filetes.createInput()
    entrada.addConstantRadiusEdgeSet(arestas, _valor(raio * MM), False)
    filetes.add(entrada)


def construir_peca(comp, nome, passos, quinas=0.0):
    novo = adsk.fusion.FeatureOperations.NewBodyFeatureOperation
    junta = adsk.fusion.FeatureOperations.JoinFeatureOperation
    corte = adsk.fusion.FeatureOperations.CutFeatureOperation
    corpo = None
    for operacao, z, altura, formas in passos:
        esboco = _esboco(comp, z, formas)
        if corpo is None:
            corpo = _extruda(comp, esboco, altura, novo).bodies.item(0)
            corpo.name = nome
            if quinas > 0:
                try:
                    _arredonda_quinas(comp, corpo, quinas)
                except Exception:
                    FALHAS.append('quinas de ' + nome)
        else:
            _extruda(comp, esboco, altura, junta if operacao == '+' else corte, corpo)
        esboco.isVisible = False
    return corpo


def construir(comp):
    m, lista = pecas()
    corpos = []
    for nome, passos in lista:
        quinas = PLACA_R if nome.endswith('placa') else 0.0
        corpos.append(construir_peca(comp, nome, passos, quinas))
    return m, corpos


def exportar(projeto, corpos):
    """Grava um STL por corpo, em milímetros, na posição de impressão."""
    pasta = os.path.expanduser(PASTA_STL)
    os.makedirs(pasta, exist_ok=True)
    gerente = projeto.exportManager
    for corpo in corpos:
        arquivo = os.path.join(pasta, corpo.name.replace(' ', '-').lower() + '.stl')
        opcoes = gerente.createSTLExportOptions(corpo, arquivo)
        opcoes.meshRefinement = adsk.fusion.MeshRefinementSettings.MeshRefinementHigh
        gerente.execute(opcoes)
    return pasta


def run(context):
    ui = None
    try:
        app = adsk.core.Application.get()
        ui = app.userInterface
        del FALHAS[:]
        doc = app.documents.add(adsk.core.DocumentTypes.FusionDesignDocumentType)
        projeto = adsk.fusion.Design.cast(doc.products.itemByProductType('DesignProductType'))
        m, corpos = construir(projeto.rootComponent)
        app.activeViewport.fit()
        lado = AREA + 2 * BORDA
        aviso = ('Bip mesa criado.\n'
                 'Placa: %.0f x %.0f x %.0f mm, área de %.0f x %.0f mm.\n'
                 'Cada braço: %.1f x %.1f x %.1f mm; sensor a %.0f mm da área, %.0f mm acima do tampo.'
                 % (lado, lado, PLACA_T, AREA, AREA,
                    m['braco_c'], m['braco_l'], m['z_topo'], DIST, SENSOR_Z))
        if FALHAS:
            aviso += '\nAcabamentos que falharam (a peça serve assim mesmo): ' + ', '.join(FALHAS)
        if PASTA_STL:
            aviso += '\nSTL gravados em ' + exportar(projeto, corpos)
        ui.messageBox(aviso)
    except Exception:
        if ui:
            ui.messageBox('Falhou:\n' + traceback.format_exc())
