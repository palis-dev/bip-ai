# bip-face — o rosto do Bip (ESP32-S3 + tela redonda GC9A01 de 1,28")

É o corpo do Bip por enquanto: o cérebro (no Mac) diz o que ele sente e o que está fazendo, e a placa desenha
sozinha a ~40 fps — piscar, olhar em volta, olhar para quem a câmera do notebook vê, a boca acompanhando a voz e um
anel na borda com as cores do app (verde-água ouvindo, um traço violeta pensando; falando, sem anel). Sem o cérebro, ela vive
sozinha como o rostinho: faz caretas, fica com sono e dorme.

O Bip continua livre para estar em qualquer lugar: o app no navegador e a tela mostram o mesmo Bip, ao mesmo tempo.

## Placa

"JXL-ESP32S3-SPI" (SKU 6WLE8): 16 MB de flash, 8 MB de PSRAM, USB-Serial/JTAG nativo. Tela no SPI3 (SCLK 3, MOSI 10,
CS 2, DC 18, luz 42, reset 21/40). A única entrada é o botão **BOOT**: clique = feliz, dois cliques = apaixonado,
segurar = carinho. O cérebro fica sabendo (`{"ev":"toque"}`): o corpo emulado ri/abraça e o rosto do app sente junto.

## Gravar

```
cd firmware/bip_face
pio run -t upload          # PlatformIO; o build fica em .pio.nosync (fora do iCloud)
pio device monitor         # ? mostra o estado; n h r l u s a z w d testam expressões
```

## Ligar no cérebro

Nada a configurar: `./scripts/bip` e `./scripts/robo-sim` procuram a placa na USB (`ROBO_FACE_PORT=auto`), ligam
quando ela aparece e reconectam se o cabo sair. `ROBO_FACE_PORT=/dev/cu.usbmodem1101` fixa a porta; `off` desliga.
No terminal do Bip, `/tela` mostra o estado, `/tela riso` faz uma reação, `/tela dormir` e `/tela acordar`.

Abrir a serial reinicia a placa (ela diz "oi" de novo); por isso uma porta que não respondeu como rosto não é
aberta outra vez enquanto continuar ligada — o ESP dos servos (`ROBO_BODY_SERIAL_PORT`) nunca é tocado.

## Protocolo

JSON, uma mensagem por linha, 115200. Lado do cérebro: `brain/body/face.py`. Detalhes no cabeçalho de `src/main.cpp`.

| cérebro → rosto | o quê |
|---|---|
| `{"cmd":"face","expr":"feliz","intensity":0.7}` | expressão de fundo: as emoções do Bip (`neutro feliz animado carinhoso curioso surpreso triste sono pensativo irritado ironico confuso envergonhado ouvindo`) |
| `{"cmd":"mode","mode":"thinking"}` | `idle`, `listening`, `thinking`, `speaking` |
| `{"cmd":"talk","on":true,"level":0.6}` | fala; `level` = volume medido da voz (sem ele, a boca fala sozinha) |
| `{"cmd":"look","yaw":-15,"pitch":5}` | olhar para alguém (graus, como a cabeça do corpo) |
| `{"cmd":"react","expr":"riso","ms":1500}` | reação rápida (`riso love piscadinha tonto` e todas as acima) |
| `{"cmd":"sleep","on":true}` | dormir / acordar |
| `{"cmd":"ping","seen":true}` | batimento 1×/s; `seen` = tem alguém na frente da câmera (não dorme) |

| rosto → cérebro | |
|---|---|
| `{"ev":"hello","fw":"bip-face/1.0",...}` | ao ligar e quando pedido (`{"cmd":"hello"}`) |
| `{"ev":"pong","expr":…,"mode":…,"sleep":0,"linked":true}` | resposta ao batimento |
| `{"ev":"toque","kind":"clique"}` | botão BOOT: `clique`, `duplo`, `segurar` |

## Voz

Por enquanto o som sai do Mac (o app aberto no navegador do notebook, ou `--falar-aqui`). O app manda o volume da
fala para `POST /api/voice/level` ~10×/s e a boca da tela acompanha. Quando a placa ganhar alto-falante (I²S), o
volume passa a ser medido nela mesma e o `talk` vira só liga/desliga.
