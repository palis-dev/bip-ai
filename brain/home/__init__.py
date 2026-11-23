"""Bip em casa: o notebook vira o servidor (cérebro, memória, modelos, câmera, corpo) e qualquer aparelho da rede
— iPhone, iPad, Android, TV, outro computador — abre o Bip no navegador (app instalável, PWA).

    python -m brain.home.run          (ou ./scripts/bip)

- `devices.py`  aparelhos sem cadastro: um identificador silencioso e de quem é cada um (dito, apresentação, câmera)
- `sight.py`    quem está falando por um aparelho: o rosto na câmera dele (e a voz, e o dono do aparelho); "esse celular é meu"
- `certs.py`    autoridade certificadora local + certificado HTTPS (microfone e câmera no navegador exigem HTTPS)
- `net.py`      IPs da rede local e endereços
- `mdns.py`     anuncia `bip.local` na rede (Bonjour)
- `eyes.py`     a câmera do Bip: a do notebook e/ou a de um aparelho que "empresta os olhos"
- `ipcam.py`    câmeras IP da casa (Intelbras Mibo): cadastro, achar na rede, foto e giro pelo ONVIF — a ferramenta `camera`
- `ipcam_api.py` rotas `/api/cameras` da tela Câmeras do painel (listar com o estado, adicionar, editar, remover, foto de agora)
- `voice.py`    o que cada conversa por voz de um aparelho grava e sente (falas, emoções, corpo)
- `api.py`      rotas do app, porta de entrada (só a rede de casa; painel só do dono), voz (Realtime por WebRTC ou local), PWA
- `run.py`      sobe tudo
"""
