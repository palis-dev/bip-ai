# bip-body — módulo de servos (ESP8266/ESP32 + PCA9685)

O cérebro do Bip não mexe em servo nenhum: ele manda **intenções** (postura de fundo da emoção, gesto em
keyframes, "estou falando com este volume", "olha para ali") e o módulo do corpo interpola, soma as camadas e
respeita a velocidade de cada servo. No simulador, `brain/body/controller.py` emula exatamente este firmware —
o que a janela mostra é o que o hardware vai receber (a tela **Corpo** do painel mostra as linhas enviadas).

## Hardware

- ESP8266 (Wemos D1 mini) ou ESP32; PCA9685 (I²C, 0x40) com 16 micro servos (SG90/MG90S); fonte 5 V 3 A para os servos.
- Canais (= `brain/body/protocol.py`):

| canal | junta | faixa (°) | o quê |
|---|---|---|---|
| 0 | head_yaw | −60..60 | cabeça gira |
| 1 | head_pitch | −30..30 | cabeça inclina (positivo = para baixo) |
| 2 | head_roll | −25..25 | cabeça pende |
| 3 | torso_yaw | −30..30 | tronco gira |
| 4 | torso_pitch | −15..25 | tronco inclina (positivo = para a frente) |
| 5 / 8 | l/r_shoulder | −20..170 | braço levanta no plano frontal (0 caído, 90 horizontal, 170 para cima) |
| 6 / 9 | l/r_shoulder_fwd | −30..120 | braço vai para a frente |
| 7 / 10 | l/r_elbow | 0..135 | cotovelo dobra |
| 11 / 13 | l/r_hip | −20..45 | quadril flexiona |
| 12 / 14 | l/r_knee | 0..70 | joelho dobra (abaixa o corpo) |
| 15 | ears | −30..30 | orelhas/antenas (positivo = em pé e abertas) |

Calibre os pulsos de cada servo em `SERVO_US` (µs em `JOINT_LO` e `JOINT_HI`).

## Protocolo

JSON, uma mensagem por linha, por Serial (115200) e TCP (porta 8266). Detalhes e exemplos em
`brain/body/protocol.py`. Resumo: `pose`/`base` (alvos + `ms` + `ease`), `seq` (gesto em keyframes com `loop`,
`scale`, `release_ms`), `talk` (`on`, `level`), `idle` (`on`, `energy`), `look` (`yaw`, `pitch`, `ms`), `stop`, `home`,
`ping`. Eventos: `hello`, `pose` (telemetria a 5 Hz), `seq_done`.

## Ligar no cérebro

```
ROBO_BODY_DRIVER=tcp    ROBO_BODY_TCP_HOST=bip-body.local   # ou o IP que o `hello` imprime
ROBO_BODY_DRIVER=serial ROBO_BODY_SERIAL_PORT=/dev/tty.usbserial-0001
./scripts/robo-sim --corpo tcp --corpo-porta 192.168.0.42:8266
```

Sem ESP, `--corpo sim` (padrão) usa só o emulador na janela. Com ESP, a janela continua desenhando o corpo
a partir da telemetria do hardware.
