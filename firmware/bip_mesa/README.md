# bip-mesa — um deck de atalhos por gestos

Uma placa lisa de 10 × 10 cm, dois sensores de distância a laser e um ESP32-S3. Você desenha um gesto com o dedo
(um círculo, um L, um risco) e o computador executa um atalho: pausar a música, subir o volume, colar um texto,
qualquer combinação de teclas. É um Stream Deck sem botões.

Quem reconhece o gesto é uma rede neural de 1.386 pesos que roda **dentro da placa**. Para o computador ela é só um
teclado USB: depois de configurada, funciona em qualquer máquina, sem instalar nada.

![A base impressa: a placa e os dois braços com as torres dos sensores](../../cad/BipMesa/previa.jpg)

Este README tem duas partes: primeiro o **passo a passo para montar o seu**, depois **como funciona por dentro**
(os sensores, o recorte do gesto, a rede e o treino), para quem quiser mexer.

---

## Parte 1 — monte o seu

### O que você precisa

| peça | quantas | observação |
|---|---|---|
| ESP32-S3 DevKitC-1 | 1 | a de duas portas USB-C ("UART" e "USB"). Com uma porta só também dá: veja o passo 4 |
| sensor de distância VL53L1X | 2 | a plaquinha "VL53L0/1XV2". O VL53L0X também serve, com mais ruído |
| fios jumper fêmea-fêmea | 12 | de uns 30 cm, para alcançar as duas torres |
| cabo USB-C de dados | 2 | um para o app, outro para o teclado |
| base impressa em 3D | 1 jogo | placa, dois braços e duas tampas (~215 mm o braço). Sem impressora: veja abaixo |

No computador: Python 3.10 ou mais novo e o [PlatformIO](https://platformio.org/install/cli) (`pip install platformio`).

### Passo 1 — a base

Os sensores precisam ficar **em ângulo reto, a 210 mm da borda da área e uns 15 mm acima da mesa**. A base impressa
já garante isso:

```
                  sensor Y  (olha para baixo)
                     │
                   210 mm
                     │
               ┌───────────┐
 sensor X ─210─│  100×100  │        destro: sensores à esquerda e em cima,
 (olha para    │    mm     │        para o dedo ficar na frente da mão
  a direita)   └───────────┘        canhoto: gire tudo 180°
```

**Com impressora 3D.** Os STL estão em [`cad/BipMesa/stl`](../../cad/BipMesa/stl), já na posição de impressão e sem
suportes:

- `bip-mesa-placa.stl`: a área de escrita, uma vez.
- `bip-mesa-braco-x.stl`: o braço com a torre do sensor, **duas vezes** (os dois braços são a mesma peça). Tem
  ~215 mm: numa mesa de impressão menor, gire na diagonal.
- `bip-mesa-tampas.stl`: as duas tampas que seguram os sensores nas torres.

Os braços encaixam na placa como peças de quebra-cabeça, de cima para baixo: um no meio da borda esquerda, outro no
meio da borda de cima. Cada sensor entra na torre por cima, como um cartão, com a lente virada para a placa; a tampa
vai por cima, de pressão.

Quer mudar alguma medida? [`cad/BipMesa/BipMesa.py`](../../cad/BipMesa/BipMesa.py) é um script do Autodesk Fusion
com todas as medidas no começo do arquivo. No Fusion: Shift+S > **+** > *Script do dispositivo* > escolha a pasta
`cad/BipMesa` > Executar. Ele monta o modelo e regrava os STL. As medidas da plaquinha do sensor são as de catálogo:
se a sua for diferente, é ali que se ajusta a folga.

**Sem impressora.** Rode `python tools/mesa.py grade`, imprima `dados/grade.pdf` em **100%** (confira o traço de
100 mm com uma régua), prenda a folha na mesa e fixe os sensores nas linhas marcadas, de pé, com fita ou um bloco de
qualquer coisa. O que importa é que não saiam do lugar.

### Passo 2 — os fios

| sensor | ESP32-S3 |
|---|---|
| VIN (dos dois) | 3V3 |
| GND (dos dois) | GND |
| SDA (dos dois) | pino **8** |
| SCL (dos dois) | pino **9** |
| XSHUT do sensor **X** (o da esquerda) | pino **4** |
| XSHUT do sensor **Y** (o de cima) | pino **5** |

Os dois sensores saem de fábrica no mesmo endereço I²C (0x29). O XSHUT segura um desligado enquanto o outro muda de
endereço, por isso cada XSHUT vai num pino próprio. Para usar outros pinos, mude as quatro constantes no começo de
[`src/main.cpp`](src/main.cpp).

### Passo 3 — o computador

```bash
git clone <este repositório>
cd <pasta do repositório>/firmware/bip_mesa
python -m venv .venv && source .venv/bin/activate      # no Windows: .venv\Scripts\activate
pip install -r requirements.txt platformio
```

### Passo 4 — grave a placa

Ligue o cabo na porta marcada **UART** (ou "COM") e rode:

```bash
pio run -t upload
```

O firmware já leva a rede dos gestos treinada (`src/gesto_pesos.h`): não é preciso treinar nada para começar.

Se a sua placa só tem uma porta USB, use `pio run -e esp32s3-um-cabo -t upload`: a serial e o teclado passam a ir
pelo mesmo cabo.

### Passo 5 — veja os sensores funcionando

Descubra o nome da porta serial (`pio device list`) e abra o app:

```bash
python tools/mesa.py app /dev/cu.usbserial-XXXX        # Linux: /dev/ttyUSB0 · Windows: COM3
```

O navegador abre em http://127.0.0.1:8137 com a mesa desenhada, a leitura de cada sensor e as duas distâncias nos
últimos 10 segundos. Ponha o dedo na área e mexa: o ponto tem de acompanhar.

- No topo deve aparecer o chip de cada sensor. Se vier `sensor X nao respondeu`, confira SDA, SCL e se cada XSHUT
  está no seu pino.
- O desenho sai um pouco torto e deslocado: é esperado. Sem calibração a posição é a "conta de régua" (cada sensor
  dá um eixo), e isso basta para os gestos. A calibração fina é opcional e está [mais abaixo](#calibrar-a-posição-opcional).
- Só um programa lê a porta por vez: feche o `pio device monitor` antes.

Ainda sem a placa? `python tools/mesa.py app --sim` abre a mesma página com um dedo simulado desenhando gestos, só
para conhecer o app. O topo da página mostra "simulado".

### Passo 6 — escolha o que cada gesto faz

Ligue também o segundo cabo, na porta marcada **USB**: é por ela que a placa vira teclado.

Os gestos são nove: círculo, L, Z, V, triângulo e riscos para a direita, esquerda, cima e baixo.

![Os nove gestos, como a rede os vê](dados/gestos.png)

No app, o painel **Gestos e ações** tem um menu para cada gesto:

- teclas de mídia (tocar/pausar, próxima, volume);
- atalhos prontos do macOS;
- **Outro atalho…**: aperte a combinação que quiser;
- **Digitar um texto…**: a placa digita por você (só letras sem acento; supõe teclado americano).

A escolha fica gravada na memória da placa. O ▶ ao lado dispara a ação na hora, para testar. "Pausar" faz a placa
reconhecer sem executar, bom para treinar a mão sem bagunçar o computador.

**Como fazer um gesto:** pare o dedo um instante, desenhe em mais ou menos um segundo, e pare de novo ou tire a
mão. Tamanho bom: de 4 a 8 cm. O app mostra o que a rede entendeu e com quanta certeza; abaixo de 80% ela não age.

Pronto: a partir daqui basta o cabo da porta **USB**. O app só é necessário para mudar as ações.

### Passo 7 — ensine a rede com a sua mão

A rede que vem no repositório aprendeu com gestos gerados por programa (veja a Parte 2). A sua mão não é igual a
eles, então vale ensinar:

1. No app, em **Ensinar com a sua mão**, escolha um gesto em "Gravar como".
2. Faça o gesto umas 20 a 30 vezes, variando o tamanho e a velocidade. Cada um é gravado em
   `dados/gestos_reais.csv`.
3. Repita para os outros gestos. Grave também como **nada** os movimentos que *não* devem disparar: a mão
   atravessando a mesa, pegar uma caneta, apoiar o pulso.
4. Treine e grave a placa de novo:

```bash
python tools/mesa.py gestos        # treina com os sintéticos + os seus e regrava src/gesto_pesos.h
pio run -t upload
```

O treino imprime a tabela de acertos e confere, compilando o mesmo código C da placa no computador, que a placa
classifica igual ao Python. No treino, cada exemplo seu vale por dez sintéticos.

### Calibrar a posição (opcional)

Só é preciso se você quiser o traço fiel em milímetros (para desenhar ou escrever na mesa); os gestos funcionam sem.

```bash
python tools/mesa.py coleta /dev/cu.usbserial-XXXX     # percorre os pontos e grava dados/coleta.csv
python tools/mesa.py treino                            # compara os modelos, treina e grava src/modelo_pesos.h
pio run -t upload
```

A coleta pede cada ponto pelo número: pouse a ponta da caneta, aperte Enter, espere. São três passadas nos 36
pontos de treino (redondos na placa impressa, **+** na folha) e uma nos 25 de prova (quadrados na placa, **o** na
folha). Segure a caneta como quando escreve e mude um pouco a pegada entre as passadas. Leva uns 10 minutos. O
treino grava também a figura `dados/calibracao.png` com o erro de cada modelo.

---

## Parte 2 — como funciona

### Dois sensores, uma posição

Cada VL53L1X mede a distância até o que estiver mais perto dentro de um cone de uns 27°. Um olha a área de lado, o
outro de cima: cruzando as duas distâncias sai a posição do dedo. Os 210 mm de recuo existem porque o cone precisa
abrir até cobrir os 100 mm da área; mais perto, os cantos somem. As medidas são alternadas, X depois Y, para um
sensor não ver o laser do outro: saem ~20 pares por segundo.

Não é exatamente "x é a distância de um, y é a do outro": o sensor devolve a distância ao que estiver mais perto
no cone inteiro, não a projeção num eixo, e mistura o dedo com a mão. Para os gestos isso não atrapalha, porque o
*formato* sobrevive à distorção. Para posição em milímetros existe a calibração.

### Do movimento ao gesto

Tudo isto roda na placa ([`src/gesto_modelo.h`](src/gesto_modelo.h)), e de novo em Python
([`tools/gestos.py`](tools/gestos.py)) para treinar e conferir:

1. **Recortar.** Um gesto é o trecho em movimento entre duas paradas (ou até o dedo sair da área). Traços curtos
   demais, pequenos demais ou longos demais são descartados.
2. **Normalizar.** O traço vira 16 pontos igualmente espaçados ao longo do caminho, centrados e divididos pelo
   tamanho. Assim um círculo grande e lento e um pequeno e rápido chegam iguais à rede.
3. **Classificar.** 33 entradas (16 pontos × 2 + o tamanho) → 24 → 16 → 10 saídas (os nove gestos e "nada"), com
   tanh e softmax. São 1.386 pesos: a conta leva microssegundos no ESP32-S3, sem TFLite nem quantização.
4. **Agir.** Com 80% de certeza ou mais, a placa manda as teclas pela USB.

### Por que uma rede, e não comparar com moldes

Reconhecer um gesto bem feito qualquer método faz. O difícil num painel de atalhos é **não disparar** quando a mão
só está passando. `mesa.py gestos` compara a rede com a alternativa óbvia (o molde mais parecido) num conjunto de
4.500 exemplos sintéticos que nenhum dos dois viu:

| | gesto certo | trocado por outro | recusado | "nada" que disparou |
|---|---|---|---|---|
| moldes (o gesto ideal mais parecido) | 89,1% | 6,5% | 4,4% | 38,6% |
| **rede 24-16 tanh** | 98,1% | 0,2% | 1,7% | 3,1% |

O molde dispara em 4 de cada 10 movimentos que não são gesto; a rede, em 3 de cada 100.

Estes números medem a rede contra exemplos **sintéticos**. Quanto ela acerta com a sua mão e a sua montagem, só os
seus exemplos dizem: é para isso que serve o passo 7.

### De onde vêm os dados de treino

Ninguém desenha 18 mil gestos à mão. `mesa.py gestos` gera 1.500 exemplos de cada gesto e 4.500 de "nada":

- parte da forma ideal de cada gesto e a deforma: tamanho, proporção, inclinação, velocidade, freada nos cantos,
  tremor;
- passa o resultado por um modelo dos sensores (o cone, o ruído de cada medida, a mão junto do dedo), para os
  exemplos chegarem à rede com os defeitos que uma leitura de verdade tem;
- a classe "nada" são rabiscos, arcos, espirais, zigue-zagues e a mão varrendo a mesa.

Os exemplos gravados no app (`dados/gestos_reais.csv`) entram no mesmo treino, com peso dez.

### A calibração da posição

`mesa.py treino` compara seis modelos nos pontos de prova (que o treino nunca viu) e manda para a placa a rede
16-16 tanh. Com sensores simulados no nível de ruído de um VL53L1X:

| modelo | erro médio (mm) | viés (mm) | serve? |
|---|---|---|---|
| régua (x = dx, y = dy) | 3,0 | 2,4 | a linha de base |
| trilateração (cruza dois círculos) | 2,8 | 2,3 | a geometria certa para um alvo pontual |
| polinômio de grau 3 | 2,6 | 2,0 | empata com a rede; fora da área treinada dispara |
| 5 vizinhos mais próximos | 12,5 | 8,8 | não: devolve sempre um ponto da grade |
| árvores (gradient boosting) | 14,1 | 10,3 | não: a saída é em degraus |
| **rede 16-16 tanh** | 2,7 | 2,1 | **vai para a placa** |

"Erro médio" é por amostra, com o ruído do sensor junto. "Viés" é o erro da média de cada ponto: o que sobra depois
de filtrar o ruído, e que só a calibração conserta. A tabela acima é de simulação; a sua, com os seus dados, o
treino imprime toda vez.

- **Árvores e vizinhos estão fora** por construção: decoram os pontos da grade e não sabem o que há entre eles.
  Medidos em cima da grade pareciam perfeitos (erro 0,0); por isso a prova fica em pontos que o treino não viu.
- **A rede tem de ser pequena e bem regularizada.** Uma 32-32 com pouca regularização decorou o ruído e errou o
  dobro no cenário de sensor mais ruidoso. A 16-16 tem 354 pesos e 1,4 kB.
- **Rede em vez de polinômio** porque a tanh satura: fora da área treinada a saída fica presa perto da borda, em
  vez de sair voando.

O sinal de volta de cada sensor (quanta luz retornou) entra como entrada só se baixar o erro em mais de 10%:
`--entradas sinal` ou `--entradas distancia` forçam a escolha.

### Limites conhecidos

- Um risco e a mão atravessando a área devagar são parecidos: os riscos são os gestos mais sujeitos a disparo
  falso. Gravar exemplos de "nada" (passo 7) é o que mais ajuda.
- A ~20 amostras por segundo, um gesto feito em menos de meio segundo tem pontos de menos.
- O texto digitado supõe teclado americano, sem acentos.
- Não existe "dedo levantado": os sensores veem o dedo no ar também.
- Na posição calibrada, espere erro de alguns milímetros: dá para letras de uns 5 cm, não para caligrafia.

### Protocolo da serial

115200 baud, uma linha JSON por amostra. Mandar `?` faz a placa repetir o `hello` e as ações.

```
{"ev":"hello","fw":"bip-mesa/0.2","chip_x":"VL53L1X","chip_y":"VL53L1X","modelo":1,"gestos":["circulo","L",...]}
{"ev":"amostra","t":1234,"dx":251,"sx":2.113,"ax":0.020,"okx":1,"dy":263,"sy":1.870,"ay":0.031,"oky":1,"x":48.2,"y":51.9}
{"ev":"gesto","i":0,"nome":"circulo","p":0.97,"palpite":"circulo","n":23,"agiu":1,"pts":[...33 números...]}
{"ev":"acoes","usb":1,"pausado":0,"lista":[{"t":"m","m":0,"k":0,"c":205,"x":""}, ...]}
{"ev":"erro","msg":"sensor X nao respondeu"}
```

- `d` distância (mm), `s` sinal de volta (MCPS), `a` luz ambiente (MCPS), `ok` medida válida e a menos de 600 mm.
  `x`, `y` só aparecem com a calibração gravada e os dois sensores vendo o dedo.
- Em `gesto`, `nome` é `nada` quando a rede recusou (`palpite` diz o que ela achou mais provável), `pts` são as
  entradas da rede e `agiu` diz se a ação saiu pela USB.
- Em `acoes`, uma entrada por gesto: `t` é `n` nenhuma, `k` atalho (`m` modificadores: 1 ctrl, 2 shift, 4 alt,
  8 cmd; `k` código HID da tecla), `m` tecla de mídia (`c` código HID) ou `x` texto.
- A placa aceita `A <gesto> <t> <m> <k> <c> <texto>` (define e grava), `T <gesto>` (dispara) e `P 0|1` (pausa).

### Arquivos

| arquivo | o que é |
|---|---|
| `src/main.cpp` | liga os sensores, mede, reconhece e age como teclado USB |
| `src/gesto_modelo.h` | recorta e classifica os gestos, sem nada de Arduino |
| `src/gesto_pesos.h` | a rede dos gestos, gerada por `mesa.py gestos` |
| `src/mesa_modelo.h`, `src/modelo_pesos.h` | a conta e os pesos da calibração de posição |
| `tools/mesa.py` | grade, coleta, treino, app |
| `tools/gestos.py` | os gestos sintéticos, o treino e a versão em Python do que a placa faz |
| `tools/app.html` | a página do app (o servidor está no `mesa.py`, só com a biblioteca padrão e o pyserial) |
| `dados/` | a folha de pontos, a figura dos gestos e o que você coletar (fora do git) |
| `reel/` | as animações em Manim usadas no vídeo do projeto |
| `../../cad/BipMesa` | a base impressa: script do Fusion, STL e 3MF |
| `../../tests/test_mesa.py` | os testes |

Os testes rodam sem placa, com o modelo dos sensores no lugar dela, e conferem a coleta, os dois treinos, o app e
que o código C da placa dá o mesmo resultado que o Python (precisa de um compilador C++ no caminho):

```bash
cd ../..                                    # a raiz do repositório
python -m pytest tests/test_mesa.py --noconftest
```
