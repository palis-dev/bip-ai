"""bip-mesa: a coleta, o treino e a conta em C da mesa de escrita, com sensores simulados (sem placa)."""

import importlib.util
import shutil
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("sklearn")
pytest.importorskip("scipy")

FERRAMENTA = Path(__file__).resolve().parents[1] / "firmware" / "bip_mesa" / "tools" / "mesa.py"
spec = importlib.util.spec_from_file_location("mesa", FERRAMENTA)
mesa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mesa)


@pytest.fixture(scope="module")
def treinado(tmp_path_factory):
    pasta = tmp_path_factory.mktemp("mesa")
    dados = pasta / "coleta.csv"
    mesa.coleta(mesa.Simulador(), str(dados), n=10, pergunta=lambda _: "")
    resultado, rede = mesa.treino(str(dados), str(pasta / "modelo_pesos.h"), str(pasta / "calibracao.png"))
    return pasta, mesa.carrega(str(dados)), resultado, rede


def test_grade_de_treino_e_de_prova_nao_se_tocam():
    treino, prova = mesa.pontos(20), mesa.pontos(20, prova=True)
    assert len(treino) == 36 and len(prova) == 25
    assert not set(treino) & set(prova)


def test_coleta_grava_treino_e_prova(treinado):
    _, d, _, _ = treinado
    assert (d["prova"] == 0).sum() == 3 * 36 * 10
    assert (d["prova"] == 1).sum() == 25 * 10


def test_rede_acerta_entre_os_pontos_e_quem_decora_a_grade_nao(treinado):
    _, _, resultado, _ = treinado
    rede = resultado[(mesa.NOME_REDE, False)][1]
    assert rede < 4.0
    assert rede <= resultado[("régua (x=dx, y=dy)", False)][1] + 0.2
    assert resultado[("árvores (boosting)", False)][1] > 2 * rede
    assert resultado[("5 vizinhos", False)][1] > 2 * rede


@pytest.mark.skipif(not (shutil.which("c++") or shutil.which("g++")), reason="sem compilador C++")
@pytest.mark.parametrize("com_sinal", [False, True])
def test_conta_da_placa_bate_com_a_do_treino(treinado, com_sinal):
    pasta, d, _, _ = treinado
    rede = mesa.Rede().fit(mesa.entradas(d, com_sinal), mesa.alvo(d))
    pesos = pasta / f"pesos_{int(com_sinal)}.h"
    mesa.escreve_pesos(rede, str(pesos))
    assert mesa.confere_c(rede, d, str(pesos)) < 0.01


def test_figura_e_pesos_saem(treinado):
    pasta, _, _, _ = treinado
    assert (pasta / "calibracao.png").stat().st_size > 10_000
    assert "#define MESA_TEM_MODELO 1" in (pasta / "modelo_pesos.h").read_text()


def test_trilateracao_recupera_um_alvo_pontual():
    """Sem mão e sem ruído, cruzar os dois círculos tem de dar a posição exata."""
    sx, sy = np.array([-mesa.DIST, 50.0]), np.array([50.0, mesa.AREA + mesa.DIST])
    alvo = np.array(mesa.pontos(20))
    X = np.column_stack([np.hypot(*(alvo - sx).T), np.hypot(*(alvo - sy).T)])
    previsto = mesa.Trilateracao().fit(X, alvo).predict(X)
    assert np.abs(previsto - alvo).max() < 0.05


# ---------------------------------------------------------------- gestos

gestos = mesa.gestos
tem_cpp = pytest.mark.skipif(not (shutil.which("c++") or shutil.which("g++")), reason="sem compilador C++")


@pytest.fixture(scope="module")
def rede_de_gestos(tmp_path_factory):
    """Uma rede pequena treinada só para o teste, exportada e lida de volta como a placa a lê."""
    pesos = tmp_path_factory.mktemp("gestos") / "gesto_pesos.h"
    X, y = gestos.dataset(250, semente=0)
    gestos.escreve_pesos(gestos.treina(X, y), str(pesos))
    return pesos, X, y, gestos.dataset(100, semente=1)


def test_gestos_usam_as_medidas_da_mesa():
    assert (gestos.AREA, gestos.DIST) == (mesa.AREA, mesa.DIST)


def test_rede_reconhece_os_gestos_e_dispara_menos_que_os_moldes(rede_de_gestos):
    pesos, X, y, (Xp, yp) = rede_de_gestos
    rede = gestos.mede_acerto(gestos.decide(gestos.Classificador(str(pesos)).probabilidades(Xp)), yp)
    moldes = gestos.mede_acerto(gestos.Moldes().fit(X, y).predict(Xp), yp)
    assert rede["certo"] > 92 and rede["trocado"] < 3 and rede["falso"] < 10
    assert min(rede["por_gesto"]) > 80
    assert rede["falso"] < moldes["falso"] / 2


def test_pesos_que_vao_para_a_placa_reconhecem_gestos_novos():
    """O gesto_pesos.h do repositório, com gestos sintéticos que o treino dele não viu."""
    Xp, yp = gestos.dataset(60, semente=7)
    m = gestos.mede_acerto(gestos.decide(gestos.Classificador(mesa.PESOS_GESTOS).probabilidades(Xp)), yp)
    assert m["certo"] > 94 and m["falso"] < 8


@tem_cpp
def test_placa_recorta_e_classifica_igual_ao_python(rede_de_gestos):
    total, diferentes = gestos.confere_c(str(rede_de_gestos[0]), mesa.FONTES)
    assert total > 25 and diferentes == 0


def test_segmentador_recorta_entre_duas_paradas_e_ignora_dedo_parado():
    seg = gestos.Segmentador()
    parado = [(50.0, 50.0)] * 12
    risco = [(50.0 + 6 * i, 50.0) for i in range(1, 11)]
    fins = [seg.alimenta(True, x, y) for x, y in parado + risco + [(110.0, 50.0)] * 12]
    achados = [f for f in fins if f]
    assert len(achados) == 1
    assert achados[0][-1][0] - achados[0][0][0] > 50  # o risco inteiro, da parada à parada
    assert not any(gestos.Segmentador().alimenta(True, 50.0, 50.0) for _ in range(40))


def test_linha_de_acao_so_deixa_passar_o_que_a_placa_entende():
    assert mesa.linha_de_acao(0, {"t": "m", "c": 205}) == "A 0 m 0 0 205 "
    assert mesa.linha_de_acao(2, {"t": "x", "x": "olá\nmundo"}) == "A 2 x 0 0 0 olmundo"
    assert mesa.linha_de_acao(99, {"t": "k", "k": 4}) is None
    assert mesa.linha_de_acao(0, {"t": "z"}) is None
    assert mesa.linha_de_acao(0, "A 0 x") is None


def test_app_desenha_reconhece_gestos_e_guarda_as_acoes(tmp_path):
    """O app com o dedo simulado: página, amostras, gestos reconhecidos, ação definida e exemplo gravado."""
    import json
    import os
    import socket
    import subprocess
    import sys
    import time
    import urllib.error
    import urllib.request

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        porta = s.getsockname()[1]
    proc = subprocess.Popen(
        [sys.executable, str(FERRAMENTA), "app", "--sim", "--sem-navegador", "--http", str(porta)],
        env={**os.environ, "BIP_MESA_DADOS": str(tmp_path)},
    )
    base = f"http://127.0.0.1:{porta}"

    def manda(caminho, corpo, **cabecalhos):
        pedido = urllib.request.Request(
            base + caminho, json.dumps(corpo).encode(), {"Content-Type": "application/json", **cabecalhos}
        )
        try:
            with urllib.request.urlopen(pedido, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as erro:
            return erro.code, None

    try:
        for _ in range(100):
            try:
                pagina = urllib.request.urlopen(base + "/", timeout=1).read().decode()
                break
            except OSError:
                time.sleep(0.1)
        else:
            pytest.fail("o app não subiu")
        assert "Bip mesa" in pagina
        vistos, amostra, gesto, acoes, config = set(), None, None, None, None
        with urllib.request.urlopen(base + "/eventos", timeout=10) as r:
            for linha in r:
                if not linha.startswith(b"data: "):
                    continue
                msg = json.loads(linha[6:])
                vistos.add(msg["ev"])
                if msg["ev"] == "config":
                    config = msg
                if msg["ev"] == "amostra" and "x" in msg and amostra is None:
                    amostra = msg
                    assert manda("/acao", {"i": 0, "acao": {"t": "m", "c": 205}})[0] == 200
                if msg["ev"] == "acoes" and msg["lista"][0]["t"] == "m":
                    acoes = msg
                if msg["ev"] == "gesto" and msg["nome"] != "nada":
                    gesto = msg
                if acoes and gesto:
                    break
        assert {"config", "hello", "estado", "amostra", "acoes", "gesto"} <= vistos
        assert [g["id"] for g in config["gestos"]] == gestos.GESTOS
        assert -gestos.PORTAO <= amostra["x"] <= mesa.AREA + gestos.PORTAO
        assert acoes["lista"][0]["c"] == 205
        assert gesto["nome"] in gestos.GESTOS and gesto["p"] >= gestos.LIMIAR and len(gesto["pts"]) == gestos.N_IN

        assert manda("/exemplo", {"rotulo": gesto["nome"], "pts": gesto["pts"]}) == (200, {"total": 1})
        X, y = gestos.carrega_reais(str(tmp_path / "gestos_reais.csv"))
        assert X.shape == (1, gestos.N_IN) and gestos.NOMES[y[0]] == gesto["nome"]
        assert manda("/exemplo", {"rotulo": "inventado", "pts": gesto["pts"]})[0] == 400
        assert manda("/acao", {"i": 0, "acao": {"t": "m", "c": 205}}, Origin="http://outro.site")[0] == 403
    finally:
        proc.terminate()
        proc.wait(timeout=5)
