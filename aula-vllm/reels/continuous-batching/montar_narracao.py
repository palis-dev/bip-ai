"""Monta a narração limpa do Reel a partir da gravação bruta.

Fica só a tomada boa de cada frase (os tempos abaixo são da gravação original),
sem os falsos começos e sem os silêncios longos. O resultado sai nivelado em
narracao.wav, e os tempos de cada trecho no áudio final vão para
narracao_tempos.json, que é de onde saem as MARCAS da animação.

    python3 montar_narracao.py "/caminho/da/gravacao.m4a"
"""

import json
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

AQUI = Path(__file__).parent
SR = 48000

# (nome, [(início, fim), ...]) em segundos da gravação original.
# Mais de um trecho na mesma frase = emenda de duas tomadas no meio da frase.
FRASES = [
    ("s1", [(1.25, 4.55)]),        # Eu vou te mostrar como você pode distribuir sua própria instância de LLM.
    ("s2", [(6.06, 13.21)]),       # Vai ter cenários que você vai precisar subir sua própria LLM, mesmo que quantizada, e o vLLM vai facilitar...
    ("s3", [(18.03, 20.72),        # Um dos recursos dele é o continuous batching,
            (21.29, 24.42)]),      # que vai organizar os pedidos de várias pessoas dentro da mesma GPU.
    ("s4", [(32.62, 40.33)]),      # Sem usar esse recurso, o lote basicamente fica fixo, então uma GPU vai esperar juntar 4 pedidos...
    ("s5", [(45.75, 47.75)]),      # Só que obviamente cada resposta tem um tamanho.
    ("s6", [(49.12, 53.92)]),      # Vão ter respostas curtas que terminam cedo e a vaga dela vai ficar parada ali até a longa acabar.
    ("s7", [(58.87, 61.98),        # Então, quando você ocupa todos os slots da sua GPU,
            (82.85, 86.43)]),      # você acaba gerando uma fila com as requisições que ficam esperando aquele processamento.
    ("s8", [(89.24, 94.46)]),      # E mesmo com alguma vaga na GPU sobrando, elas vão ficar ali porque o lote só troca quando termina inteiro.
    ("s9", [(104.51, 110.68)]),    # O continuous batching é um recurso bem importante porque a decisão deixa de ser por lote e passa por ser por token.
    ("s10", [(116.46, 120.12),     # Por exemplo, a cada token gerado, o vLLM olha o lote,
             (120.99, 124.56)]),   # e aí quem terminou vai sair e quem tá na fila entra naquela vaga na mesma hora.
    ("s11", [(125.82, 128.63),     # Isso funciona porque cada pedido tem seu próprio KV cache,
             (132.09, 133.84)]),   # que é aquela memória do que ele já gerou.
    ("s12", [(134.54, 137.15)]),   # Então dá pra gente trocar um sem atrapalhar os outros.
    ("s13", [(138.79, 142.75)]),   # Com isso a GPU vai ficar cheia o tempo todo e ninguém vai ficar esperando na fila à toa.
    ("s14", [(150.51, 154.10)]),   # Então você consegue com a mesma GPU responder várias requisições de vários clientes.
]

FOLGA_ANTES = 0.07      # respiro mantido antes de cada trecho
FOLGA_DEPOIS = 0.14     # e depois, para não cortar o fim da palavra
PAUSA_EMENDA = 0.04     # pausa extra numa emenda no meio da frase (vírgula)
PAUSA_FRASE = 0.16      # pausa extra entre frases
INICIO = 0.25           # silêncio antes da primeira palavra
FINAL = 0.6             # silêncio depois da última
TOM_DE_SALA = (55.4, 58.2)  # trecho só com o ruído do ambiente, para as pausas


def carregar(origem):
    bruto = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(origem), "-ac", "1", "-ar", str(SR),
         "-f", "s16le", "-"], check=True, capture_output=True).stdout
    return np.frombuffer(bruto, dtype=np.int16).astype(np.float32) / 32768


def rms_db(x):
    return 20 * np.log10(np.sqrt(np.mean(x ** 2)) + 1e-9)


def main():
    origem = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    if origem is None or not origem.exists():
        sys.exit("uso: python3 montar_narracao.py /caminho/da/gravacao.m4a")
    x = carregar(origem)
    sala = x[int(TOM_DE_SALA[0] * SR):int(TOM_DE_SALA[1] * SR)]

    def pausa(seg):
        n = int(seg * SR)
        return sala[:n].copy() if n <= len(sala) else np.resize(sala, n)

    # nivela as tomadas entre si antes de juntar (no máximo ±4 dB)
    niveis = [rms_db(x[int(a * SR):int(b * SR)]) for _, ts in FRASES for a, b in ts]
    alvo = float(np.median(niveis))

    saida = [pausa(INICIO)]
    tempos, mapa = {}, []          # mapa: (início original, fim original, início no final)
    pos = INICIO
    for i, (nome, trechos) in enumerate(FRASES):
        for j, (a, b) in enumerate(trechos):
            a0, b0 = a - FOLGA_ANTES, b + FOLGA_DEPOIS
            clip = x[int(a0 * SR):int(b0 * SR)].copy()
            ganho = np.clip(alvo - rms_db(x[int(a * SR):int(b * SR)]), -4, 4)
            clip *= 10 ** (ganho / 20)
            fi, fo = int(0.008 * SR), int(0.03 * SR)      # fades contra estalos
            clip[:fi] *= np.linspace(0, 1, fi)
            clip[-fo:] *= np.linspace(1, 0, fo)
            mapa.append((a0, b0, pos))
            if j == 0:
                tempos[nome] = round(pos + FOLGA_ANTES, 2)
            else:
                tempos[f"{nome}_b"] = round(pos + FOLGA_ANTES, 2)
            saida.append(clip)
            pos += len(clip) / SR
            ultimo_da_frase = j == len(trechos) - 1
            ultimo_de_todos = ultimo_da_frase and i == len(FRASES) - 1
            if ultimo_da_frase:
                tempos[f"{nome}_fim"] = round(pos - FOLGA_DEPOIS, 2)
            if not ultimo_de_todos:
                extra = PAUSA_FRASE if ultimo_da_frase else PAUSA_EMENDA
                saida.append(pausa(extra))
                pos += int(extra * SR) / SR
    saida.append(pausa(FINAL))
    y = np.concatenate(saida)

    cru = AQUI / "narracao_crua.wav"
    with wave.open(str(cru), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(SR)
        w.writeframes((np.clip(y, -1, 1) * 32767).astype(np.int16).tobytes())

    # corta o grave de ambiente e leva o volume ao padrão de redes (-16 LUFS)
    filtro = "highpass=f=70,loudnorm=I=-16:TP=-1.5:LRA=11"
    medida = subprocess.run(
        ["ffmpeg", "-v", "info", "-i", str(cru), "-af", filtro + ":print_format=json",
         "-f", "null", "-"], capture_output=True, text=True).stderr
    m = json.loads(medida[medida.rindex("{"):medida.rindex("}") + 1])
    filtro2 = (f"{filtro}:measured_I={m['input_i']}:measured_TP={m['input_tp']}"
               f":measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}"
               f":offset={m['target_offset']}:linear=true")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(cru), "-af", filtro2,
                    "-ar", str(SR), str(AQUI / "narracao.wav")], check=True)
    cru.unlink()

    tempos["duracao"] = round(len(y) / SR, 2)
    (AQUI / "narracao_tempos.json").write_text(
        json.dumps({"tempos": tempos, "mapa": mapa}, indent=1))
    print(f"narracao.wav: {len(y) / SR:.2f} s (gravação original: {len(x) / SR:.2f} s)")
    for k, v in tempos.items():
        print(f"  {k:10s} {v:6.2f}")


if __name__ == "__main__":
    main()
