# bip-mesh: o Meshtastic da placa LoRa com o rosto do Bip

A Heltec WiFi LoRa 32 V3 roda o [Meshtastic](https://meshtastic.org) e continua na malha de todo mundo; o que
muda é a tela. Em vez de começar numa tela de números, ela mostra o **rosto do Bip**, que reage ao que a placa ouve.

O código do Meshtastic não fica neste repositório (é grande e é deles, licença GPL-3.0). Aqui ficam só a tela nova
e um script que aplica as alterações em cima do código original.

## O que a tela faz

| O que aconteceu | O rosto |
| --- | --- |
| nada de novo | neutro, pisca, olha para os lados de vez em quando |
| a placa ouviu um pacote | curioso: olha de lado |
| apareceu um nó novo | surpreso, depois feliz |
| chegou mensagem de texto | feliz, mexendo a boca |
| 4 minutos sem ouvir nada | com sono |
| 6 minutos sem ouvir nada | dormindo (com "z" subindo) |
| bateria abaixo de 15%, fora do cabo | com sono |
| sem região ou com a transmissão desligada | triste |

Embaixo, à esquerda, quantos nós a placa conhece; à direita, a bateria (ou `USB`).

## Microfone: falar com o Bip pela placa (opcional)

Com um microfone I2S (INMP441 ou parecido) e o Wi‑Fi da placa ligado, **segurar o botão por 2 s** na tela do rosto faz
a placa ouvir: ela vibra três vezes (com o motor), o rosto fica atento e embaixo aparece "Pode soltar e falar...". A voz
vai pelo Wi‑Fi para o Bip, que transcreve e responde em voz alta (e a frase aparece no OLED). A placa para sozinha
quando você para de falar (1,2 s de silêncio), com um clique (que só manda, sem trocar de tela), ou em 12 s. Soltar antes
dos 2 s abre o menu, como sempre. Segurar o botão na tela do rosto não desliga mais a placa, por mais tempo que seja (o
"segurar ~4 s desliga" do Meshtastic continua valendo nas outras telas).

| Microfone | Placa |
| --- | --- |
| `VDD` | `3V3` |
| `GND` | `GND` |
| `SCK` | GPIO **4** |
| `WS` | GPIO **5** |
| `SD` | GPIO **6** |
| `L/R` | `GND` (ou `3V3`: a placa lê os dois lados e fica com o que tiver som) |

Liga direto, sem peça nenhuma: o microfone é de 3,3 V e quase não consome.

**O Wi‑Fi da placa**: `./scripts/malha-wifi` (pergunta a rede e a senha no terminal — a senha não aparece na tela
nem passa pela linha de comando de nenhum programa — grava direto na placa e confere).
A placa só enxerga 2,4 GHz, e no ESP32 o Meshtastic **desliga o Bluetooth enquanto o Wi‑Fi está ligado** (o app do
celular passa a falar com ela pelo Wi‑Fi). `./scripts/malha-wifi --desligar` volta ao Bluetooth.

A placa só manda som depois do gesto, e só para o endereço que o Bip passou a ela pelo cabo, **assinado** com um
segredo gravado junto com o firmware: com o Wi‑Fi ligado, o Meshtastic aceita comandos de qualquer aparelho da rede
(a API dele não tem senha), e sem a assinatura qualquer um poderia mandar a voz para si. O segredo é criado na
primeira gravação em `data/malha/segredo` (fora do git; o Bip lê o mesmo arquivo) — por isso grave sempre pelo
`./scripts/malha-firmware`; apagar o arquivo gera outro, e aí é preciso gravar a placa de novo. Quem transcreve
é o Whisper do notebook, se estiver ligado; senão a OpenAI (`gpt-4o-mini-transcribe`, uns centavos por minuto de fala),
e só se o perfil do Bip permitir a nuvem. Se algo faltar, a placa avisa na tela: sem Wi‑Fi, sem o Bip, microfone sem
resposta (fios), ninguém falou.

## Alto-falante: a voz do Bip na placa (opcional)

Com um amplificador I2S (MAX98357A) e um alto-falante de 4 ou 8 ohms, o que o Bip escreve na tela da placa também sai
em voz: a resposta a quem falou pelo botão, e a fala dele em casa (com o rosto espelhado). A frase é sintetizada no
notebook (o `say` do macOS ou o Piper, sem tocar lá) e vai pelo Wi‑Fi da placa, assinada como a voz do microfone.

| Amplificador | Placa |
| --- | --- |
| `VIN` | `5V` (só existe com a placa na USB: na bateria o alto-falante fica mudo) |
| `GND` | `GND` |
| `BCLK` | GPIO **39** |
| `LRC` | GPIO **40** |
| `DIN` | GPIO **2** |
| `GAIN`, `SD` | soltos |

Precisa do Wi‑Fi da placa (`./scripts/malha-wifi`) e do segredo gravado pelo `./scripts/malha-firmware`. No painel ›
Malha, "Voz no alto-falante da placa" liga e desliga; o volume é `board_volume` (0 a 100) em `data/malha/config.json`.
Teste: `curl -X POST localhost:8765/api/malha/voz -H 'Content-Type: application/json' -d '{}'` — a resposta diz o que
falta, se faltar. Enquanto a placa ouve (botão segurado), ela não toca.

## Motor de vibração (opcional)

Com um motorzinho de vibração (o de vibracall de celular) ligado no **GPIO 7** (o pino marcado `7` na placa, ao lado
do `6`), a placa vibra:

| Quando | Vibração |
| --- | --- |
| clique no botão (próxima tela, andar no menu) | um toque leve (35 ms) |
| toque longo (abrir o menu, escolher) | um toque firme (90 ms); na tela do rosto, um leve (segure mais para falar) |
| segurou 2 s: começou a ouvir | três toques, o último mais longo; no fim, um leve (mandou) ou dois (não deu) |
| chegou a resposta do Bip ("Como está a casa?") | dois toques |
| alarme da casa | três, o último longo |

O motor puxa ~80 mA e o pino do ESP32 só aguenta ~20 mA: **não ligue o motor direto no pino**.

- **Módulo de motor de vibração** (plaquinha com 3 pinos, já tem o transistor): `IN`/`S` → GPIO 7, `VCC` → `3V3`,
  `GND` → `GND`.
- **Motor solto** (dois fios): um transistor NPN (S8050, 2N2222 ou BC337) — base no GPIO 7 por um resistor de 1 kΩ,
  emissor no `GND`, coletor no fio azul/preto do motor; o fio vermelho no `3V3`; e um diodo 1N4148 em paralelo com o
  motor (a faixa do lado do `3V3`), para o pico de tensão do motor não voltar para a placa.

O **sensor** de vibração (SW-420: plaquinha com um potenciômetro azul e saída `DO`) é outra coisa — ele sente a
vibração, não vibra. Para usar outro pino: `meshtastic --set external_notification.output_vibra <pino>` (a placa usa
esse no lugar do 7). Sem motor ligado, nada acontece: o pino só liga e desliga sozinho.

## Com o Bip ligado na placa

Ligada na USB do notebook com o Bip rodando, a placa vira um segundo rosto dele (ver *Malha LoRa* no README do
projeto). Quem manda no rosto passa a ser o Bip:

| O Bip | O rosto |
| --- | --- |
| feliz, triste, curioso, com sono… | a mesma expressão (as do Bip viram uma das oito do OLED) |
| ouvindo | olhos um pouco maiores, olhando para a frente |
| pensando | olha para cima, e "..." no meio da linha de baixo |
| falando | a boca fala e a frase corre na linha de baixo |
| alarme de gás ou do toque no metal | rosto bravo, a tela pisca e o aviso corre embaixo |
| ligado e parado | *Bip* no meio da linha de baixo; a malha ainda faz o rosto reagir |

Sem sinal do Bip por 75 s (ele manda um a cada 30 s), a placa volta ao rosto dela. Com o espelho do rosto desligado
no painel o sinal vem como `oi -`: o Bip continua ligado (o ouvido e o botão funcionam) e a placa fica com o rosto dela. Com o Bip ligado pela USB o Meshtastic deixa a tela sempre
acesa; para o OLED não marcar, a tela do rosto se apaga depois de 10 min sem nada do Bip nem do botão (acende no
próximo) e o rosto anda ±2 pontos a cada 2 min. Pacotes `B>`/`P>` vindos do rádio são descartados na placa.

Os comandos vão pela mesma USB do app do Meshtastic, em pacotes na porta `PRIVATE_APP` (256) endereçados à própria
placa: o Meshtastic entrega pacote para o próprio nó sem passar pelo rádio. O texto é `B>verbo argumento` (`oi`,
`tchau`, `rosto`, `modo`, `fala`, `diz` (e `diz2`/`diz3`, o resto de uma resposta longa), `alarme`, `vibra`, `ouvido`; ver `src/BipLink.h`). Só valem os que vêm de quem está ligado na
placa: um pacote nessa porta vindo do rádio, de outra pessoa da malha, não mexe na tela.

### Na bateria, sem o cabo

Com o Wi‑Fi da placa ligado (`./scripts/malha-wifi`), tirar o cabo não desliga a placa do Bip: ele a procura na rede
(mDNS `_meshtastic._tcp`, pelo id que guardou quando ela esteve no cabo, em `~/.robo/malha/placa.json`) e se liga pela
API TCP do Meshtastic (porta 4403) — em poucos segundos, ou em até ~45 s logo depois de tirar o cabo. Essa API não tem
senha, então nada passa só por chegar por ela:

- a placa **prova quem é** com o segredo gravado no firmware (`B>prova <nonce> <assinatura>` → `P>prova <ip> <hmac>`;
  o pedido também é assinado e o nonce só cresce), e a prova amarra o IP dela — sem isso o Bip não a usa;
- da prova sai uma **chave de sessão** que assina cada pedido do botão (`P>casa <n> <hmac>`); pelo Wi‑Fi o Bip só aceita
  os assinados, com o contador subindo;
- **a voz** vai com a assinatura de cada pacote (8 bytes, com uma chave derivada do segredo e do token), e o token troca
  depois de cada fala e a cada 60 s;
- mensagens de **dono pelo rádio** só valem com a placa no cabo (o que o Meshtastic entrega pela rede não vem assinado).

Duas limitações: com o Wi‑Fi dela ligado, outro aparelho da rede consegue se ligar à API e ler o que a placa entregaria
ao Bip (é do próprio Meshtastic; sem o microfone, `./scripts/malha-wifi --desligar` fecha isso). E o Bip, procurando a
placa pelo Wi‑Fi, fecha a serial dela se ninguém mandou nada pelo cabo há mais de 40 s — um programa ligado nela pela
USB de *outro* computador ao mesmo tempo (o app web, `meshtastic --listen`) perderia a ligação.

## O botão

- **Toque curto**: próxima tela (as do Meshtastic continuam todas lá: mensagens, nós, sinal, relógio).
- **Toque longo no rosto**: menu do Bip — `Como está a casa?` (a resposta do Bip toma a tela por 12 s), `Chamar o
  Bip` (ele responde em voz alta), `Mandar recado` (os recados prontos), `Modo do rádio` (LongFast, MediumFast…) e
  `Apagar a tela`. Dentro do menu, toque curto anda e toque longo escolhe. As duas primeiras precisam do Bip ligado na
  placa.

Os recados prontos são configuração da placa, não do firmware. Para trocar:

```bash
.venv/bin/meshtastic --port /dev/cu.usbserial-0001 --set-canned-message "Estou bem|Cheguei|Preciso de ajuda|Onde você está?|Estou indo|Sim|Não"
```

## Compilar e gravar

```bash
./scripts/malha-firmware            # baixa o Meshtastic (se faltar), aplica a modificação e compila
./scripts/malha-firmware --gravar   # …e grava só o programa pela USB (a configuração da placa fica; o Bip solta a porta)
./scripts/malha-firmware --rosto    # só a imagem de conferência do rosto
```

Precisa do PlatformIO (`pio`). A primeira compilação baixa o compilador e as bibliotecas e demora; o código e a
compilação ficam em `upstream.nosync/` (fora do git e do iCloud).

Uma placa nova, ou com outro firmware, precisa primeiro da gravação completa do Meshtastic (os três arquivos e os
endereços estão em `ARCHITECTURE.md`, seção 9.14). `--gravar` só troca o programa, em `0x10000`.

## Como a modificação é aplicada

- `src/BipFaceCore.h` — o desenho e o comportamento do rosto. Não conhece o Meshtastic nem o Arduino: recebe
  contadores (pacotes, nós, mensagens, bateria) e devolve pontos acesos. As expressões usam os mesmos números do
  rosto de verdade (`firmware/bip_face`), em metade da escala.
- `src/BipFace.h`, `src/BipFace.cpp` — a tela: lê os contadores do Meshtastic e os comandos do Bip, chama o
  desenho e escreve os textos de baixo (a legenda, a resposta que toma a tela, o alarme piscando).
- `src/BipLink.h`, `src/BipLink.cpp` — o módulo do Meshtastic que recebe os comandos do Bip e manda os pedidos do
  menu para ele.
- `aplicar.py` — copia o rosto para `src/graphics/draw/` e o `BipLink` para `src/modules/` do Meshtastic, e faz 17
  alterações pequenas nos arquivos deles (`Screen.cpp`, `Screen.h`, `MenuHandler.cpp`, `MenuHandler.h`, `images.h`,
  `Modules.cpp`): a tela entra na lista como a primeira, anima a 15 quadros por segundo enquanto está visível, ganha o
  menu do toque longo, um ícone na barra de navegação, o aviso de mensagem recebida, o módulo do Bip e um jeito de
  pular para a tela do rosto (alarme, resposta). Cada alteração procura um trecho exato do código original (o do git
  deles: reaplicar refaz do zero); se uma versão nova do Meshtastic mudou esse trecho, o script para e mostra qual,
  sem aplicar pela metade.

Versão base: Meshtastic `v2.7.26.54e0d8d`. Para outra: `MESHTASTIC_TAG=… ./scripts/malha-firmware`, depois de
apagar `upstream.nosync/`.

## Ver o rosto sem a placa

`preview/preview.cpp` usa o mesmo `BipFaceCore.h` para desenhar cada situação no notebook, e `preview/preview.py`
junta tudo numa imagem (`preview/rosto.png`). É o jeito de conferir uma mudança no desenho antes de gravar.
