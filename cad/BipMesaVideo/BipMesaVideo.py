"""Bip mesa em vídeo: monta a base passo a passo e gira a câmera, gravando os quadros da viewport.

Script do Autodesk Fusion (Shift+S > + > Script do dispositivo > esta pasta, dentro do repositório > Executar). Abre um documento novo, constrói as peças de
cad/BipMesa/BipMesa.py e grava PNGs de 1080 x 1920 em PASTA (um por quadro, a 30 por segundo):

  1. a linha do tempo do projeto avançando, da placa vazia até as tampas;
  2. uma volta em torno do conjunto montado;
  3. um giro mais fechado só na placa, com os pontos de calibração.

Depois, fora do Fusion:
    ffmpeg -framerate 30 -i ~/Movies/bip-mesa-fusion-frames/%04d.png -pix_fmt yuv420p bip-mesa-fusion.mp4

Um arquivo `teste` dentro de PASTA faz o script gravar só alguns quadros de cada parte, para acertar a câmera.
Não abre caixa de mensagem: o fim (ou o erro) fica em PASTA/fim.txt.
"""

import math
import os
import sys
import traceback

import adsk.core
import adsk.fusion

PASTA = os.path.expanduser('~/Movies/bip-mesa-fusion-frames')
BIP_MESA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'BipMesa')  # o vizinho cad/BipMesa
LARGURA, ALTURA = 1080, 1920
QUADROS_MONTAGEM = 150  # ~5 s
QUADROS_VOLTA = 180     # ~6 s
QUADROS_PLACA = 120     # ~4 s


def suave(t):
    return t * t * (3 - 2 * t)


class Gravador:
    def __init__(self, app, teste):
        self.app = app
        self.vista = app.activeViewport
        self.teste = teste
        self.n = 0

    def camera(self, alvo, dist, az, el):
        cam = self.vista.camera
        cam.isSmoothTransition = False
        cam.cameraType = adsk.core.CameraTypes.PerspectiveCameraType
        cam.perspectiveAngle = math.radians(28)
        cam.target = adsk.core.Point3D.create(*alvo)
        cam.eye = adsk.core.Point3D.create(alvo[0] + dist * math.cos(el) * math.cos(az),
                                           alvo[1] + dist * math.cos(el) * math.sin(az),
                                           alvo[2] + dist * math.sin(el))
        cam.upVector = adsk.core.Vector3D.create(0, 0, 1)
        self.vista.camera = cam

    def quadro(self):
        adsk.doEvents()
        self.vista.refresh()
        self.vista.saveAsImageFile(os.path.join(PASTA, '%04d.png' % self.n), LARGURA, ALTURA)
        self.n += 1


def run(context):
    os.makedirs(PASTA, exist_ok=True)
    fim = os.path.join(PASTA, 'fim.txt')
    if os.path.exists(fim):
        os.remove(fim)
    try:
        teste = os.path.exists(os.path.join(PASTA, 'teste'))
        if BIP_MESA not in sys.path:
            sys.path.insert(0, BIP_MESA)
        import importlib
        import BipMesa
        importlib.reload(BipMesa)

        app = adsk.core.Application.get()
        doc = app.documents.add(adsk.core.DocumentTypes.FusionDesignDocumentType)
        projeto = adsk.fusion.Design.cast(doc.products.itemByProductType('DesignProductType'))
        projeto.designType = adsk.fusion.DesignTypes.ParametricDesignType
        raiz = projeto.rootComponent
        BipMesa.construir(raiz)
        for esboco in raiz.sketches:
            esboco.isVisible = False
        for plano in raiz.constructionPlanes:
            plano.isLightBulbOn = False

        caixa = None
        for corpo in raiz.bRepBodies:
            if caixa is None:
                caixa = corpo.boundingBox.copy()
            else:
                caixa.combine(corpo.boundingBox)
        a, b = caixa.minPoint, caixa.maxPoint
        centro = ((a.x + b.x) / 2, (a.y + b.y) / 2, 0.0)
        raio = math.hypot(b.x - a.x, b.y - a.y) / 2
        lado = (BipMesa.AREA + 2 * BipMesa.BORDA) * BipMesa.MM
        meio = BipMesa.AREA / 2 * BipMesa.MM
        placa = (meio, meio, 0.0)
        centro = (0.45 * centro[0] + 0.55 * meio, 0.45 * centro[1] + 0.55 * meio, 0.0)

        g = Gravador(app, teste)
        linha = projeto.timeline
        passo = lambda total: max(1, total // 4) if teste else 1

        # 1. a montagem: a linha do tempo anda, a câmera deriva devagar
        if linha.count:
            for i in range(0, QUADROS_MONTAGEM, passo(QUADROS_MONTAGEM)):
                t = i / (QUADROS_MONTAGEM - 1)
                linha.markerPosition = min(linha.count, int(round(suave(min(1.0, t / 0.9)) * linha.count)))
                g.camera(centro, raio * 5.6, math.radians(-125 + 20 * t), math.radians(38))
                g.quadro()
            linha.moveToEnd()

        # 2. a volta no conjunto
        for i in range(0, QUADROS_VOLTA, passo(QUADROS_VOLTA)):
            t = suave(i / (QUADROS_VOLTA - 1))
            g.camera(centro, raio * (5.6 - 0.6 * t), math.radians(-105 + 150 * t), math.radians(38 - 10 * t))
            g.quadro()

        # 3. de perto, só a placa
        for i in range(0, QUADROS_PLACA, passo(QUADROS_PLACA)):
            t = suave(i / (QUADROS_PLACA - 1))
            g.camera(placa, lado * (6.4 - 1.4 * t), math.radians(-120 + 70 * t), math.radians(55 - 20 * t))
            g.quadro()

        with open(fim, 'w') as f:
            f.write('ok %d quadros, linha do tempo com %d passos\n' % (g.n, linha.count))
    except Exception:
        with open(fim, 'w') as f:
            f.write('ERRO\n' + traceback.format_exc())
