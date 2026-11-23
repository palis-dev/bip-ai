# bip-node — o firmware único das placas do Bip (ESP32-S3 ou ESP8266)

Um firmware só para todas as placas da casa. A placa sai da gravação sem saber nada: o Bip manda pelo cabo USB a rede
Wi‑Fi, a **função** dela (sensor de gás, só presença) e uma chave só dela. Ela guarda, reinicia, entra no Wi‑Fi e passa a
mandar um batimento assinado por segundo. No painel do Bip, em **Placas**, aparece quem está online, o sinal e a leitura.
Não existe mais `secrets.h`: a senha do Wi‑Fi é digitada no painel e nunca fica no código.

Serve em **ESP32-S3 DevKitC-1** (4 MB de flash ou mais; use a porta USB marcada "UART" ou "COM") e em **ESP8266
NodeMCU / Wemos D1 mini** (4 MB). Os binários já compilados ficam em [`pronto/`](pronto/): o Bip grava a placa a partir
deles, sem PlatformIO.

> O gás é um sensor de hobby, sem certificação: ótimo para o Bip avisar a casa, mas não substitui um detector de gás de verdade.

## Ligação

**Só presença** (`vazia`): nada para ligar. É a função de uma placa que ainda não tem sensor.

**Sensor de gás** (`gas`): um MQ na placa azul "MH-Sensor-Series", igual ao bip-gas.

| placa do sensor | ESP32-S3 DevKitC-1 | ESP8266 (NodeMCU / D1 mini) |
|---|---|---|
| VCC | **5V** (também marcado 5Vin), nunca o 3V3 | **VIN** (NodeMCU; em algumas, "VU") ou **5V** (D1 mini) |
| GND | **G** / GND | **G** / GND |
| AO | resistor de **10 kΩ** → pino **4** | resistor de **10 kΩ** → **A0** |
| — | pino **4** → resistor de **20 kΩ** (ou dois de 10 kΩ em série) → G | **A0** → resistor de **20 kΩ** → G |
| DO | não liga | não liga |

```
AO ──[10 kΩ]──┬── entrada (pino 4 no S3, A0 no ESP8266)
              │
           [20 kΩ]
              │
             GND
```

Por que os resistores: o AO chega perto de 5 V com bastante gás, e a entrada do ESP aceita até 3,3 V. O divisor
leva 5 V para 3,3 V. O aquecedor do MQ puxa uns 150 mA: por isso o VCC vai nos 5 V da USB (use uma fonte/porta de
pelo menos 500 mA). No S3 a entrada tem de ser um pino de 1 a 10 (`PIN_MQ` em `src/role_gas.h`): os outros pinos
analógicos param de funcionar com o Wi‑Fi ligado. Num ESP‑12 solto o A0 só aceita 1 V, e o ESP‑01 nem tem A0.

Pinos que o firmware não usa e é melhor deixar livres — S3: 0 (BOOT), 19/20 (USB), 43/44 (a serial), 35 a 37, e 1/2
(reservados para o toque); ESP8266: 0, 2 (é o LED), 15, 1/3 (a serial).

## Pôr uma placa para funcionar

Ligue a placa na USB do notebook do Bip (cabo de dados) e, no painel, **Placas → Configurar**: o Bip grava o firmware
se precisar, pergunta nome, função e cômodo, manda a rede pelo cabo e espera ela aparecer online. Depois é só tirar da
USB e ligar num carregador. Trocar a função ou atualizar o firmware: plugar de novo e repetir (a configuração fica).

Para ver o que a placa fala: `~/Documents/palis-site/senha-hardware/.venv.nosync/bin/pio device monitor` (115200).

## O LED

No S3 é o LED colorido da placa (fraco de propósito); no ESP8266, o LED azul único.

| o que está acontecendo | ESP32-S3 | ESP8266 |
|---|---|---|
| sem configuração (esperando o Bip pelo cabo) | azul, piscando 1 vez por segundo | pisca 1 vez por segundo |
| entrando no Wi‑Fi | âmbar, piscando rápido (4 por segundo) | pisca rápido (4 por segundo) |
| não entrou no Wi‑Fi (continua tentando) | vermelho, duas piscadas a cada 2 s | duas piscadas a cada 2 s |
| online | verde fraco fixo, com uma piscadela a cada batimento | aceso, com uma piscadela a cada batimento |
| comando `piscar` (para achar a placa) | branco, 5 por segundo | 10 por segundo |
| gás: **alarme** | vermelho, 5 por segundo | 5 por segundo |
| gás: aquecendo (2 min depois de ligar) | âmbar "respirando" | lento: 1 s aceso, 1 s apagado |
| gás: sem leitura (fio do AO solto, sensor sem 5 V) | roxo fixo | apagado, com um lampejo a cada 3 s |

Quem manda no LED, nesta ordem: `piscar`, depois a função (o gás, quando não está em `ok`), depois o Wi‑Fi.
Em algumas DevKitC-1 (v1.1) o LED colorido fica no GPIO38 e não acende com este firmware (ele usa o 48); o resto funciona igual.

## Como o gás decide

| estado | quando |
|---|---|
| `aquecendo` | os 2 primeiros minutos depois de ligar: o MQ esquenta, a leitura começa alta e desce |
| `ok` | ar normal. `base` acompanha a leitura (desce rápido, sobe bem devagar, para um vazamento não virar "normal") |
| `gas` | a leitura ficou 2 s acima do `limiar` (= base × 1,4 + 40); volta a `ok` depois de 5 s abaixo |
| `falha` | leitura zerada por 5 s: o fio do AO soltou ou o sensor está sem 5 V |

- **Sensor novo**: deixe ligado um dia inteiro antes de confiar (o MQ "amacia"; nas primeiras horas a leitura anda sozinha).
- **Ligue em ar limpo**: a base é medida no fim do aquecimento. Se ele ligar já no meio do gás, o teto `BASE_MAX`
  ainda deixa um vazamento forte disparar.
- **Testar**: gás de isqueiro **sem acender** (aperte só o botão do gás perto do sensor por 2–3 s). Com MQ‑3/MQ‑135, um
  algodão com álcool.
- **Dispara à toa ou demora**: mude `GANHO` e `MARGEM` no começo de `src/role_gas.h` e refaça os binários (abaixo).
- **Buzzer** (opcional): um buzzer ativo num pino (`PIN_BUZZER`, ex. `D5`) apita com gás mesmo com o Bip desligado.

Sem Wi‑Fi a função continua rodando (o LED avisa o gás no local) e a placa tenta a rede de novo para sempre. Sem o Bip
ela nem percebe: o batimento é de mão única, e ela aparece online no primeiro pacote que o Bip ouvir.

## Protocolo pelo cabo

115200 8N1, um JSON por linha (`\n`). Linha de até 767 bytes. O que não começa com `{` é ignorado (o ESP8266 imprime
lixo ao ligar; quem lê tem de tolerar). A senha do Wi‑Fi e a chave entram pelo cabo e **nunca saem**: nenhuma linha,
resposta ou pacote as carrega.

Placa → Bip:

| quando | linha |
|---|---|
| ao ligar e em resposta a `hello` | `{"ev":"hello","fw":"bip-node/1.0","id":"5ce522750714","chip":"esp32s3","funcao":"gas","cfg":true,"wifi":"MinhaRede","ip":"192.168.68.57","boot":7}` |
| sem configuração | `{"ev":"hello","fw":"bip-node/1.0","id":"5ce522750714","chip":"esp8266","funcao":"vazia","cfg":false,"wifi":"","ip":null,"boot":1}` |
| a cada 2 s, com ou sem Wi‑Fi | `{"ev":"estado","wifi":"ok","ip":"192.168.68.57","up":61,"estado":"ok","raw":212,"base":198,"limiar":317}` |
| o Wi‑Fi mudou | `{"ev":"wifi","estado":"conectando","ssid":"MinhaRede"}` · `{"ev":"wifi","estado":"ok","ip":"192.168.68.57","rssi":-58}` · `{"ev":"wifi","estado":"erro","motivo":"senha"}` |
| resposta a um comando | `{"ok":true,"cmd":"config"}` ou `{"ok":false,"cmd":"config","erro":"senha"}` |

- `id`: o MAC da placa, 12 hex minúsculos. `chip`: `esp32s3` ou `esp8266` (o nome do env e da pasta em `pronto/`).
  `boot`: quantas vezes esta placa já ligou (só cresce). `ip` é `null` enquanto não há Wi‑Fi.
- `estado.wifi`: `sem-config`, `conectando`, `ok`, `erro`. Depois de `up` (segundos ligada) vêm os campos da função;
  a função `vazia` não tem nenhum.
- `motivo` sai 20 s depois de começar a tentar, uma vez, e a placa continua tentando (novo `WiFi.begin` a cada 30 s):
  `senha` (a rede recusou a senha: códigos 15, 202, 204), `rede` (a rede não apareceu: 201, 210 a 212; só 2,4 GHz) ou
  `tempo` (nenhum dos dois). Se os dois apareceram, vale `senha`.

Bip → placa:

| comando | o que faz | resposta |
|---|---|---|
| `{"cmd":"hello"}` | — | a linha `hello` |
| `{"cmd":"config","ssid":"…","senha":"…","funcao":"gas","chave":"<32 hex>","porta":8268}` | confere, grava, responde e reinicia 150 ms depois | `{"ok":true,"cmd":"config"}` |
| `{"cmd":"autoteste"}` | assina o vetor de teste (abaixo) com o HMAC desta placa | `{"ok":true,"cmd":"autoteste","sig":"3ffa70ccae8f5a95"}` |
| `{"cmd":"redes"}` | procura as redes Wi‑Fi à vista, sem parar o resto | em até 8 s, `{"ok":true,"cmd":"redes","redes":[{"ssid":"Casa","rssi":-48,"canal":6}]}` |
| `{"cmd":"piscar","s":5}` | pisca o LED por `s` segundos (1 a 30; sem `s`, 5) | `{"ok":true,"cmd":"piscar"}` |
| `{"cmd":"apagar"}` | zera a configuração (rede, senha, chave) e reinicia | `{"ok":true,"cmd":"apagar"}` |
| `{"cmd":"reiniciar"}` | reinicia | `{"ok":true,"cmd":"reiniciar"}` |
| outro | — | `{"ok":false,"cmd":"x","erro":"comando desconhecido"}` |

- Erros do `config` (nada é gravado; a resposta diz só o campo, nunca o valor): `ssid` (1 a 32 bytes), `senha` (vazia
  para rede aberta, ou 8 a 63 bytes), `funcao` (não existe neste firmware), `chave` (não são 32 hex), `porta` (1 a 65535),
  `json` (a linha não é JSON válido ou passou de 767 bytes), `gravacao` (a memória não guardou).
  Sem `senha` vale rede aberta, sem `funcao` vale `vazia`, sem `porta` vale 8268.
- `redes`: até 12 redes, a mais forte primeiro, sem repetir nome e sem rede de nome vazio. Se já há uma procura em
  andamento, ou ela não terminou em 7 s: `{"ok":false,"cmd":"redes","erro":"ocupada"}`. Se a placa estava tentando
  conectar, ela larga a rede para procurar e volta a tentar no fim.
- Linha que começa com `{` mas não é JSON: `{"ok":false,"cmd":"","erro":"json"}` (em `cmd` vai o nome do comando,
  quando dá para ler).
- Depois do `{"ok":true,"cmd":"config"}` a placa não responde mais nada até reiniciar; aí vem o `hello` com `cfg:true`,
  `wifi conectando` e `wifi ok` ou `wifi erro`.

## Protocolo pela rede

Com Wi‑Fi, um pacote UDP por segundo para o broadcast da sub-rede, na porta da configuração (8268, `ROBO_BOARDS_PORT`
no Bip). Um JSON plano de até 360 bytes, em ordem fixa — `fw, id, funcao, up, b, seq, rssi`, os campos da função e,
por último, `sig`:

```
{"fw":"bip-node/1.0","id":"5ce522750714","funcao":"gas","up":61,"b":7,"seq":57,"rssi":-61,"estado":"ok","raw":212,"base":198,"limiar":317,"sig":"3ffa70ccae8f5a95"}
```

- `b` é o contador de boot e `seq` conta os pacotes desde que ligou (começa em 1). O Bip só aceita pacote mais novo
  que o último: boot maior, ou o mesmo boot com `seq` maior. Pacote repetido não vale nada.
- `sig` são os 8 primeiros bytes, em hex, do HMAC‑SHA256 com a chave da placa sobre o texto do `{` até logo antes de
  `,"sig":"`. Assina-se o texto como foi enviado, sem reordenar nada. Sem a chave ninguém na rede se passa pela placa.
- **Vetor de teste**: chave `000102030405060708090a0b0c0d0e0f`, corpo exatamente

  ```
  {"fw":"bip-node/1.0","id":"5ce522750714","funcao":"gas","up":61,"b":7,"seq":57,"rssi":-61,"estado":"ok","raw":212,"base":198,"limiar":317
  ```

  (sem fechar a chave) → `sig` = `3ffa70ccae8f5a95`. É o que o comando `autoteste` responde, e o que
  `brain/boards/link.py` espera (`AUTOTESTE_SIG`).
- A placa só transmite. Ela não recebe comando nenhum pela rede.

## O que a placa guarda

| o quê | onde | quem apaga |
|---|---|---|
| rede, senha, função, chave, porta (198 bytes com CRC) | EEPROM (`src/config.h`) | o comando `apagar`, ou apagar a flash inteira |
| contador de boot | fora da configuração: `Preferences` (`bipb`/`boot`) no S3; arquivo `/boot` (LittleFS) no ESP8266 | só apagar a flash inteira |

Regravar o firmware não mexe em nenhum dos dois: a placa volta com a mesma rede e a mesma chave. A senha do Wi‑Fi fica
na flash em claro (o ESP não tem cofre): antes de dar ou vender uma placa, mande `{"cmd":"apagar"}` pelo monitor serial
ou apague a flash (`esptool --port <porta> erase-flash`).

## Binários prontos (`pronto/`)

```
pronto/manifest.json                                           versão, hash das fontes, offsets e SHA-256 de cada arquivo
pronto/esp32s3/{bootloader,partitions,boot_app0,firmware}.bin  0x0, 0x8000, 0xe000, 0x10000
pronto/esp8266/firmware.bin                                    0x0 (já traz o bootloader)
```

Mexeu em `src/` ou no `platformio.ini`? Refaça-os, senão o painel avisa que o firmware pronto é mais antigo que o código:

```
./scripts/placas-firmware
```

O script acha o PlatformIO (`ROBO_BOARDS_PIO` no ambiente ou no `.env`, o `PATH`, `~/.platformio/penv/bin/pio`, e nesta
máquina `~/Documents/palis-site/senha-hardware/.venv.nosync/bin/pio`), compila os dois chips, copia os binários, confere
que os cabeçalhos batem com os flags do manifesto e escreve o `manifest.json`. A pasta `pronto/` entra no git. O
`fonte_sha256` do manifesto é o SHA‑256 de `platformio.ini` e de cada arquivo de `src/` (em ordem alfabética: caminho, um
byte zero, conteúdo, um byte zero); o Bip refaz a conta para saber se `pronto/` está em dia.

O S3 é compilado para 4 MB (`min_spiffs.csv`: duas fatias de app de 1,9 MB), para servir qualquer S3 de 4 MB ou mais.
O Bip grava com o `esptool` (o que vem com o PlatformIO: `~/.platformio/packages/tool-esptool/esptool`). Na mão, de
dentro de `pronto/`:

```
esptool --chip esp32s3 --port <porta> --baud 460800 --before default-reset --after hard-reset write-flash -z \
  --flash-mode dio --flash-freq 80m --flash-size 4MB \
  0x0 esp32s3/bootloader.bin 0x8000 esp32s3/partitions.bin 0xe000 esp32s3/boot_app0.bin 0x10000 esp32s3/firmware.bin
esptool --chip esp8266 --port <porta> --baud 460800 --before default-reset --after hard-reset write-flash 0x0 esp8266/firmware.bin
```

Só compilar, sem refazer `pronto/`: `pio run -e esp32s3 -e esp8266` nesta pasta (a primeira vez baixa o ArduinoJson).

## Função nova

1. `src/role_xxx.h` com as quatro funções de uma `Role` (`src/roles.h`): `inicia()` (pinos), `passo(agora)` (cada volta
   do laço, sem bloquear), `campos(buf, cap)` (escreve `,"chave":valor…` começando com vírgula; é o que vai no batimento
   e na linha `estado`) e `led(agora, rgb)` (devolve `true` quando a função manda no LED). No fim, o
   `#define ROLE_XXX {"xxx", …}`. O `src/role_gas.h` é o modelo. O nome tem até 12 letras.
2. Em `src/roles.h`: o `#include "role_xxx.h"` e a entrada em `ROLES[]`.
3. No Bip: uma entrada em `ROLES` de `brain/boards/registry.py` (rótulo, descrição, pinos). Se o Bip tem de reagir à
   leitura (como reage ao gás), um consumidor em `brain/boards/link.py`.
4. `./scripts/placas-firmware` e, nas placas, o assistente do painel de novo.

Chip novo (outra família de ESP32): um env no `platformio.ini`, o nome em `CHIP` no `src/main.cpp` e uma entrada no
manifesto, dentro de `scripts/placas-firmware`.

## Substitui o bip-gas

O `firmware/bip_gas` era o sensor de gás com a rede escrita no código (`secrets.h`) e pacotes sem assinatura, na
porta 8267. O bip-node faz o mesmo sensor como a função `gas` (a lógica de medição é a mesma, linha por linha), com a
rede configurada pelo painel e o batimento assinado, na porta 8268. O Bip continua ouvindo um bip-gas antigo e o
mostra no painel como sensor antigo; para atualizá-lo, ligue-o na USB e passe pelo assistente. A pasta `firmware/bip_gas`
não foi apagada: fica como referência até o dono decidir.

Arquivos: `platformio.ini`, `src/main.cpp` (cabo, Wi‑Fi, batimento, LED), `src/config.h` (o que fica guardado),
`src/assina.h` (HMAC e montagem do pacote), `src/roles.h` e `src/role_gas.h` (as funções).
