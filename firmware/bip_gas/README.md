# bip-gas — sensor de gás (MQ + ESP32-S3 ou ESP8266)

Um sensor MQ na placa azul "MH-Sensor-Series" ligado a um ESP32-S3 (DevKitC-1) ou a um ESP8266 (NodeMCU, Wemos D1
mini). O ESP mede, decide sozinho se há gás e conta ao Bip pelo Wi‑Fi de casa. Com gás, o Bip fica vermelho, fala por
cima do que estiver falando (*"Atenção! Senti cheiro de gás na cozinha! Abram as janelas e não acendam nada!"*) e
repete a cada 30 s até o ar voltar ao normal. Se o sensor cair (tomada, Wi‑Fi, fio solto), ele avisa também.

> É um sensor de hobby, sem certificação: ótimo para o Bip avisar a casa, mas não substitui um detector de gás de verdade.

## Ligação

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
pelo menos 500 mA). No S3 a entrada tem de ser um pino de 1 a 10 (`PIN_MQ` no `main.cpp`): os outros pinos
analógicos param de funcionar com o Wi‑Fi ligado. Num ESP‑12 solto o A0 só aceita 1 V, e o ESP‑01 nem tem A0.

O potenciômetro azul da placa só regula o DO (e o LED dela), que o firmware não usa: não precisa mexer.

## Gravar

1. Em `src/secrets.h`, o nome e a senha do Wi‑Fi de casa (2,4 GHz, a mesma rede do notebook do Bip) e onde o sensor
   fica (`LOCAL`: `cozinha`, `area`, `garagem`…). O arquivo não vai para o git; se ele sumir, copie do `secrets.example.h`.
2. Com o ESP na USB:

```
~/Documents/palis-site/senha-hardware/.venv.nosync/bin/pio run -t upload              # ESP32-S3 (porta USB "COM"/"UART")
~/Documents/palis-site/senha-hardware/.venv.nosync/bin/pio run -e nodemcu -t upload   # ESP8266 NodeMCU
~/Documents/palis-site/senha-hardware/.venv.nosync/bin/pio run -e d1_mini -t upload   # Wemos D1 mini
~/Documents/palis-site/senha-hardware/.venv.nosync/bin/pio device monitor             # ver a leitura
```

No monitor sai uma linha por segundo, a mesma que vai para o Bip:

```
{"ev":"wifi","ip":"192.168.68.57"}
{"fw":"bip-gas/0.1","id":"a1b2c3","local":"cozinha","estado":"aquecendo","raw":310,"base":0,"limiar":0,"up":12}
{"fw":"bip-gas/0.1","id":"a1b2c3","local":"cozinha","estado":"ok","raw":120,"base":118,"limiar":205,"up":121}
```

Depois de gravado ele não precisa mais do notebook: qualquer carregador USB serve.

## Como ele decide

| estado | quando | LED da placa (cor no S3) |
|---|---|---|
| `aquecendo` | os 2 primeiros minutos depois de ligar: o MQ esquenta, a leitura começa alta e desce | pisca devagar (âmbar) |
| `ok` | ar normal. `base` acompanha a leitura (desce rápido, sobe bem devagar, para um vazamento não virar "normal") | um lampejo a cada 3 s (verde) |
| `gas` | a leitura ficou 2 s acima do `limiar` (= base × 1,4 + 40); volta a `ok` depois de 5 s abaixo | pisca rápido (vermelho) |
| `falha` | leitura zerada por 5 s: o fio do AO soltou ou o sensor está sem 5 V | aceso (azul) |

- **Sensor novo**: deixe ligado um dia inteiro antes de confiar (o MQ "amacia"; nas primeiras horas a leitura anda sozinha).
- **Ligue em ar limpo**: a base é medida no fim do aquecimento. Se ele ligar já no meio do gás, o teto `BASE_MAX`
  ainda deixa um vazamento forte disparar.
- **Testar**: gás de isqueiro **sem acender** (aperte só o botão do gás perto do sensor por 2–3 s). Com MQ‑3/MQ‑135, um
  algodão com álcool.
- **Dispara à toa ou demora**: mude `GANHO` e `MARGEM` no começo do `main.cpp`. `/gas` no Bip mostra leitura, base e limiar ao vivo.
- **Buzzer** (opcional): um buzzer ativo num pino (`PIN_BUZZER`, ex. `D5`) apita com gás mesmo com o Bip desligado.

## No Bip

Nada para configurar: `./scripts/bip` e `./scripts/robo-sim` ouvem a porta UDP 8267 (`ROBO_GAS_PORT`) e cada sensor
aparece sozinho — pode ter mais de um, um por cômodo. O ESP manda em broadcast, então não precisa saber o IP do
notebook. `/gas` mostra os sensores; `/gas alarme cozinha` e `/gas limpo cozinha` simulam sem sensor; `/gas parar`
encerra o alarme. O outro lado é `brain/body/gas.py` (escuta) e `brain/sim/gas_alarm.py` (o que o Bip faz).

Se o Bip não ouvir o sensor: os dois estão na mesma rede? (rede de convidados costuma isolar os aparelhos); o
firewall do macOS está deixando o Python receber conexões?
