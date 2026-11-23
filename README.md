# robo — cérebro de um mini robô fofo

LLM local (Qwen3.5) + memória como grafo de conhecimento (uma fonte da verdade por pessoa; "minha sogra" e "mãe da Larissa" são o mesmo nó) com histórias e banco vetorial local (sqlite-vec) + roteador **local/nuvem** que decide quando vale consultar a OpenAI + guardrails de privacidade + **painel web** (personalidade, cérebro editável por voz, modo parental, sentimento). Roda no Mac M1 de 16 GB (Qwen3.5-9B local) — e, com `./scripts/bip`, o notebook vira o servidor e **qualquer celular, tablet ou TV da casa** abre o Bip no navegador, sem cadastro (rosto animado, corpo, voz; a câmera do aparelho mostra quem está falando). Detalhes e decisões em [ARCHITECTURE.md](ARCHITECTURE.md).

## Começar no Mac (5 minutos)

```bash
git clone https://github.com/LeonardoPalis/bip-ai.git
cd bip-ai
./scripts/setup_mac.sh      # Ollama + modelos (qwen3.5:4b, qwen3.5:2b, embeddinggemma) + venv + treino do roteador
./scripts/robo              # conversa por texto
```

Os scripts em `scripts/` usam sempre o Python do projeto (`.venv/bin/python`), então não é preciso ativar o venv. Se aparecer `No module named 'brain'`, cópias "arquivo 2" ou qualquer coisa estranha: `./scripts/fix_env.sh` recria o ambiente e `./scripts/doctor.py` mostra o que está faltando (cole a saída na conversa).

**Pasta no iCloud Drive?** `~/Documents` e `~/Desktop` costumam ser sincronizados. O iCloud cria cópias "arquivo 2" em conflitos, pode deixar arquivos só na nuvem (e aí o Python não acha o pacote) e corrompe SQLite. Os scripts detectam isso e, nesse caso, criam o venv como `.venv.nosync` (o iCloud ignora `*.nosync`), guardam a memória em `~/.robo/` e mandam os `.pyc` para `~/.cache`. Mais simples ainda: mover o projeto para fora (ex.: `~/dev/robo`) e reconectar a pasta no app.

Sem Ollama ainda? Veja o fluxo funcionando com modelos falsos:

```bash
./scripts/robo --fake                 # ou: ./scripts/robo-sim --fake --sem-camera
```

Para a nuvem e para a voz em tempo real, edite a linha `OPENAI_API_KEY=` do `.env` (uma só vez — chave repetida confunde). Sem a chave, o robô é 100% local e perguntas "de nuvem" viram raciocínio local.

### Cérebro grande no Modal (opcional)

O M1 de 16 GB roda no máximo o Qwen3.5-9B. Com uma conta no [Modal](https://modal.com), o Bip conversa com o **Qwen3.8-27B** (FP8, vLLM numa H100) — bem mais esperto, bom em ferramentas e mais rápido que o 9B no Mac:

```bash
.venv/bin/pip install modal && .venv/bin/modal setup     # login
.venv/bin/modal deploy deploy/modal_qwen.py              # mostra a URL
.venv/bin/modal workspace proxy-tokens create            # token wk-… / ws-… (o endpoint não é público)
```

No `.env`: `ROBO_REMOTE_ENABLED=true`, `ROBO_REMOTE_BASE_URL=<url>/v1` e `ROBO_REMOTE_API_KEY=wk-….ws-…` (token e segredo unidos por um ponto). A GPU dorme depois de 10 min sem fala e leva 1-3 min para acordar (a 1ª vez baixa ~31 GB); enquanto ela acorda, a conversa vai para o Ollama local, então ninguém espera. Só a conversa sai do Mac: visão, sono, evolução e embeddings continuam locais, e no nível mínimo de inteligência do painel ("só local") o remoto não é usado. As falas vão para o seu contêiner com os nomes reais (é o seu servidor, não um provedor de IA; o vLLM não grava os pedidos). Custo: uma H100 no Modal fica perto de US$ 4/h, cobrada só enquanto o contêiner está de pé.

## Bip em casa: qualquer aparelho, o notebook como servidor

```bash
./scripts/bip                # cérebro real (Ollama), câmera do notebook, HTTPS e bip.local
./scripts/bip --fake         # cérebro falso, só para ver o app
./scripts/bip --sem-camera   # sem a câmera do notebook (um iPad pode "emprestar os olhos")
```

O notebook continua sendo o cérebro — modelo, memória, câmera, corpo, event loop, auto-evolução — e o terminal mostra:

```
  Bip está no ar. Abra em qualquer aparelho da casa (mesmo Wi‑Fi) — sem cadastro:
    https://bip.local:8443   ·   https://192.168.0.10:8443
    só texto (sem certificado): http://192.168.0.10:8765
  ou aponte a câmera do celular:   (QR)
```

**Sem cadastro.** Abriu o endereço (ou apontou a câmera para o QR), está conversando: qualquer aparelho no Wi‑Fi de casa abre o Bip direto, e pedidos de fora da rede de casa são recusados. Na primeira visita o aparelho ganha, em silêncio, um identificador — só para o Bip lembrar dele.

**Quem está falando, o Bip vê pela câmera do aparelho.** Com a sua permissão (o app pergunta uma vez: *"Deixa o Bip te ver?"*), a câmera frontal manda quadros pequenos para o notebook, que reconhece o rosto com os mesmos rostos da memória — nada é gravado. Uma bolinha com a sua imagem aparece no canto: âmbar com o seu nome quando ele te reconhece, violeta com *"quem é você?"* quando não; e os olhos do Bip na tela acompanham o seu rosto. Se a Lari pega o celular do Leo, quem fala é a Lari. Alguém novo diz *"sou a Ana"* e o rosto que **a câmera daquele aparelho** vê fica guardado.

**De quem é cada aparelho, ele descobre sozinho.** *"Esse celular é meu"* (dito com o rosto na câmera), *"esse iPad é da Lari"*, *"tô usando o celular do Leo"* — ou alguém se apresenta por um aparelho que ainda não tem dono, ou a câmera vê sempre a mesma pessoa em momentos diferentes. O dono do aparelho vale quando a câmera não vê ninguém (desligada, aparelho apoiado longe). Na voz natural, o modelo usa a ferramenta `este_aparelho` para isso.

| Quem | O que pode |
|---|---|
| **qualquer aparelho da casa** | conversar por voz e texto, ver o Bip (rosto e corpo), emprestar a câmera |
| **quem o Bip reconhece** | também ler a conversa da casa (visitas desconhecidas não leem) |
| **criança** (reconhecida) | o Bip fala no modo criança e as regras dos pais valem — por quem está falando, não pelo aparelho |
| **o dono** | o painel completo (`/painel`) e *Aparelhos da casa* — no notebook, ou num aparelho dele em que a câmera já o viu (dizer "é meu" não basta); mudar o código do Bip pela voz só quando é ele falando |

**O app** (`/`, instalável na tela de início: Safari › Compartilhar › Adicionar à Tela de Início; Chrome › Instalar app). Tela cheia com o rosto do Bip (as 13 emoções, piscadas, olhar que segue quem está na câmera, partículas — corações, brilhos, zzz, "?") ou o **corpo inteiro** com a pose real dos 16 servos a 10 quadros por segundo (toque duas vezes no Bip para alternar). Embaixo: histórico, teclado, **o botão de falar**, a câmera (o Bip te vê) e rosto/corpo. Legendas ao vivo de quem fala e do que ele responde; o que acontece em um aparelho aparece nos outros.

- **Voz natural** (com `OPENAI_API_KEY` no notebook): o navegador fala direto com a OpenAI Realtime por WebRTC (áudio sem passar pelo notebook, latência mínima); o notebook gera uma chave efêmera de 10 min e continua dono de tudo que importa — cada fala vira episódio na memória, sentimento, emoção do rosto, gesto do corpo, e as ferramentas (lembrar, recordar, olhar pela câmera, apresentar alguém, gesto…) rodam no cérebro local. No fim de cada fala o app manda também uma cópia do áudio dela ao notebook (`/api/voice/audio`, só na rede de casa, sem guardar): é assim que o Bip confere de quem é a voz — sem isso ele nunca a ouviria. Conversa contínua opcional (ouve sem precisar tocar de novo).
- **O que ele está fazendo** (botão do pulso, no topo da tela principal; tocar no estado "pronto" também abre): o que roda agora, o que está na fila, as vigias e câmeras, os próximos lembretes e o que terminou há pouco — com quem está usando o modelo local e se o cérebro grande está acordado. O selo no botão conta o que está em andamento. Dá para parar uma atividade dali; cancelar uma tarefa da fila é só do dono. Num aparelho em que o Bip não reconheceu ninguém aparecem só os tipos de tarefa, sem o que foi pedido (`GET /api/home/doing`, `brain/home/doing.py`).
- **Mudou o app? Chega na tela.** Os arquivos do app saem com `Cache-Control: no-cache` e com a data do arquivo no endereço (`app.js?v=…`): depois de uma mudança e de reiniciar o Bip, basta abrir (ou recarregar) o app — sem isso o navegador guardava o JavaScript antigo por horas.
- **Voz local** (sem chave): o aparelho grava, o notebook transcreve com Whisper e responde; a fala sai pelo `say` do Mac (ou pela voz do próprio navegador).
- **Texto**: sempre funciona, até por HTTP.
- **Modo vitrine** (Ajustes): tela cheia, sem controles, tela sempre acesa — um tablet no suporte ou a TV vira "o rosto do Bip" na sala e mostra as conversas dos outros aparelhos.
- **Emprestar os olhos** (Ajustes): a câmera do aparelho (frontal ou traseira — toque na bolinha para virar) vira também os olhos do Bip (reconhecimento de rosto, visão contínua, perguntas visuais); quando para, volta a câmera do notebook. Perguntas visuais feitas por um aparelho (*"o que é isso?"*) já olham pela câmera dele.
- **Aparelhos da casa** (dono): QR para abrir em outro aparelho, o que o Bip descobriu de cada um (de quem é, como soube, quem a câmera está vendo agora), corrigir o dono ou esquecer o aparelho.

**Voz e câmera precisam de conexão segura (HTTPS).** O Bip cria uma autoridade certificadora só da sua casa (`~/.robo/casa/certs`, válida por 10 anos; o certificado do servidor cobre `bip.local`, o nome do Mac e os IPs, e é reemitido sozinho quando o IP muda). Em cada aparelho, uma vez:

- **iPhone/iPad**: no app, toque em **Ativar** → *Baixar perfil* → Ajustes › Perfil Baixado › Instalar → Ajustes › Geral › Sobre › **Ajustes de Confiança de Certificados** › ligar "Bip — certificado da casa". Depois abra `https://bip.local:8443`.
- **Android**: Ativar → baixar o certificado → Configurações › Segurança › Criptografia e credenciais › Instalar certificado › Certificado CA.
- **Mac/PC**: abrir o `.crt` e marcar como confiável (Acesso às Chaves › Sempre Confiar) — ou usar `http://localhost:8765` no próprio notebook, que já é seguro.

Sem o certificado tudo funciona por texto em `http://<ip>:8765`. `bip.local` é anunciado por mDNS (Bonjour); se a rede não resolver, use o IP. Variáveis: `ROBO_WEB_PORT` (8765), `ROBO_HOME_HTTPS_PORT` (8443), `ROBO_HOME_NAME` (`bip` → `bip.local`), `ROBO_HOME_TRUST_SELF=0` (o notebook, pelo IP da rede, conta como um aparelho qualquer). Flags: `--porta`, `--porta-segura`, `--sem-https`, `--sem-mdns`, `--sem-corpo`, `--falar-aqui` (o notebook também fala), `--abrir`. O terminal continua aceitando os comandos `/` do simulador, e o `./scripts/bip` roda sob o supervisor (o software auto-evolutivo reinicia e desfaz como no `robo-sim`).

## Toque no metal: porta e cerca

Uma placa de toque capacitivo (ESP32-S3; firmware e ligação em `palis-site/toque-metal`) sente quando alguém encosta na porta ou na cerca de metal. Ligada na USB do notebook, `./scripts/bip` e `./scripts/robo-sim` a encontram sozinhos (`ROBO_TOUCH_PORT=auto`; o rosto escolhe as portas primeiro, para não ser reiniciado).

- **Toque rápido** (soltou antes de 2 s): o Bip fica surpreso e avisa — *"Opa! Alguém encostou na porta."* Toques seguidos no mesmo lugar viram um aviso só.
- **Toque contínuo** (alguém segurando): alarme. O rosto fica **vermelho** na hora (expressão `alerta`: na janela, na tela redonda e em todos os aparelhos) e ele fala *"Alguém está mexendo na porta! Vou ligar os alarmes!"*. O vermelho fica enquanto seguram e mais `ROBO_TOUCH_ALARM_HOLD_S` (10 s) depois que soltam.

Os avisos saem pela voz do notebook ou pelos aparelhos da casa (como os lembretes) e entram na memória do dia. `/toque` mostra a placa e o alarme; `/toque rapido porta`, `/toque continuo cerca`, `/toque solto cerca` simulam sem placa; `/toque parar` encerra o alarme. O tempo que separa rápido de contínuo fica na placa (`continuo 2000` no monitor serial dela). A placa só aceita um programa na serial: com o Bip ligado, feche o `monitor.py` do toque-metal.

## Sensor de gás

Um sensor MQ (placa "MH-Sensor-Series") num ESP32-S3 ou ESP8266 fica na cozinha, numa tomada USB qualquer, e conta ao Bip pelo Wi‑Fi de casa (firmware, ligação dos fios e ajustes em [`firmware/bip_gas`](firmware/bip_gas/README.md)). O ESP decide sozinho e manda o estado uma vez por segundo em broadcast UDP (porta `ROBO_GAS_PORT`, 8267): o Bip só escuta, ninguém precisa do IP de ninguém, e cabe um sensor por cômodo.

- **Gás**: alarme. O rosto fica **vermelho** (`alerta`, em todo lugar) e ele fala por cima do que estiver falando — *"Atenção! Senti cheiro de gás na cozinha! Abram as janelas e não acendam nada!"* — e repete a cada `ROBO_GAS_REPEAT_S` (30 s) enquanto o gás continuar. Quando o ar volta ao normal, ele avisa.
- **Sensor calado ou com o fio solto**: um aviso calmo (*"Perdi o contato com o sensor de gás na cozinha."*), no máximo um a cada 10 min.

`/gas` mostra os sensores com leitura, base e limiar; `/gas alarme cozinha` e `/gas limpo cozinha` simulam sem sensor; `/gas parar` encerra o alarme. É um sensor de hobby: não substitui um detector de gás certificado.

**O caminho novo são as Placas** (seção abaixo): o mesmo sensor MQ numa placa com o firmware único `bip-node` e a função *sensor de gás*, configurada pelo painel — sem `secrets.h`, com o pacote assinado — alimenta este mesmo alarme (as falas, o `/gas` e os `ROBO_GAS_*` valem igual). O `firmware/bip_gas` descrito aqui continua funcionando como está, na porta 8267, e aparece na tela **Placas** como *sensor antigo*; para atualizá-lo, ligue-o na USB do notebook e passe pelo assistente.

## Câmeras da casa

O Bip vê pelas câmeras de segurança Intelbras da linha Mibo (iM3, iM4, iM5, iM7, iME 360 — por dentro são Dahua) e gira as que giram. Tudo pela rede de casa, direto na câmera: nada passa pela nuvem da Intelbras, e de fábrica a imagem é descrita pelo modelo de visão **local** (só a descrição entra na conversa). Um modelo maior pode olhar a imagem se você liberar — veja *Roteador de modelos* logo abaixo.

**Cadastro pelo painel** (`/painel` › **Câmeras**). Ligue a câmera na tomada, ponha no Wi‑Fi de casa pelo app Mibo e ela aparece sozinha em *Na rede, sem cadastro* (o Bip pergunta à rede quem é câmera — a busca das câmeras Dahua, UDP 37810). **Adicionar** pede o nome, o cômodo e a **CHAVE DE ACESSO** da etiqueta embaixo da câmera (usuário `admin`); **Adicionar pelo NS ou IP** serve para a que não apareceu. O endereço guardado é o **NS** da etiqueta, então o IP pode mudar à vontade. Ao salvar, o Bip tira uma foto de teste: chave recusada não grava; câmera que não respondeu dá para *salvar sem testar*. Vale na hora, sem reiniciar.

*Suas câmeras* mostra cada uma com o estado (*online*, *offline*, *chave recusada*), modelo, cômodo, IP e NS; **Ver agora** abre a imagem do momento (é também o teste), o lápis edita tudo — nome, cômodo, endereço, usuário e chave (em branco = fica a que está) — e a lixeira remove. Por enquanto a única marca é Intelbras.

O cadastro fica em `casa/cameras.json`, ao lado da memória, com permissão 600 (ele guarda as chaves). A chave nunca volta numa resposta do painel, só é aceita no próprio notebook ou pelo https do Bip, e o painel por voz não alcança essas rotas. `ROBO_IPCAMS` no `.env` (`nome=usuario:chave@endereço`, separadas por vírgula) continua valendo como semente: o que estiver lá entra no cadastro quando o Bip liga, e daí em diante manda o cadastro (câmera removida no painel não volta).

Aí é conversar: *"Bip, tem alguém no quintal?"*, *"mostra a câmera da sala"* (a imagem vira um cartão na tela de quem pediu), *"vira a câmera da sala para a esquerda"*. É a ferramenta `camera` (`ver`, `mostrar`, `mover`, `listar`), que acha a câmera pelo nome ou pelo cômodo e é para quem o Bip conhece — uma visita não olha as câmeras; o dono muda em **Ferramentas**.

**Mostrar o que vê** (`mostrar_visao`). *"Tem uma mesa na sua frente?"* → o Bip põe na tela a imagem que está vendo e responde apontando para ela (*"tem, essa aqui"*). A imagem são os olhos dele — a câmera do aparelho por onde falam, ou a do notebook; sem olhos ligados (`--sem-camera`) e com uma câmera só no cadastro, é ela (com mais de uma, ele pergunta qual), e dá para pedir uma pelo nome (*"me mostra o que você vê na sala"*). Os olhos dele qualquer pessoa pode pedir; câmera da casa obedece à permissão de `camera`. A resposta leva o tempo do modelo de visão local (~20 s no Qwen 4B); a imagem aparece antes.

**Procurar com a câmera** (`camera`, `acao=procurar`). *"Gira a câmera da sala até achar a caixa de areia"* começa uma **atividade em segundo plano**: a câmera olha, gira um passo, olha de novo, varre a faixa inteira e muda de altura, sozinha, até achar ou até não ter mais para onde olhar (no máximo 24 olhadas ou 10 minutos). A ferramenta volta na hora (*"comecei a procurar, aviso quando achar"*), a conversa segue, e falar com o Bip — ou interrompê-lo — não corta a busca. Quando termina, o resultado chega como aviso: a imagem vai para a tela e o próprio Bip conta, na voz dele, quando não estiver falando. *"Achou?"* e *"pode parar"* são a ferramenta `atividades` (`ver`, `parar`); uma busca nova na mesma câmera substitui a anterior, e girar à mão no meio da busca é recusado. Por baixo é a fila de atividades do cérebro (`core/scheduler.py`): uma tarefa `atividade`, de prioridade abaixo da conversa, numa faixa própria (uma por vez), visível no `/fila` e no painel. O ponto fraco é o modelo de visão local: o Qwen 4B acha a caixa quando ela aparece inteira, mas deixou passar uma vez em que estava cortada na borda da imagem — é para isso que serve o modelo maior do *Roteador de modelos*.

**Vigias: o movimento acorda o Bip** (`brain/home/camwatch.py`, ferramenta `vigia`). O Bip assina os eventos de movimento da própria câmera (ONVIF, dentro da rede de casa) e, quando ela acusa movimento, tira uma foto e o modelo de visão local olha. **De fábrica isso só alimenta a memória**: no máximo a cada 5 min por câmera ele guarda a cena, os objetos que aparecem nela e, se algo relevante mudou, uma observação na memória do dia — sem falar nem mostrar nada. **O nível de aviso vem de quem pede.** Uma *vigia* é o que a pessoa combina por voz ou texto: *"fique a noite vendo quais gatos usam a caixa de areia da sala"*, *"toda noite a partir das 22h, qualquer movimento na câmera da sala: veja se é um gato e se ele está na caixa"*. Cada vigia tem:

| O quê | Opções |
|---|---|
| onde | uma câmera, ou todas (sem dizer qual, vale a única — ou a que já viu o objeto de que falam) |
| quando | dias (todos, úteis, fim de semana, ou seg…dom), das–até (pode atravessar a meia-noite; *"a partir das 22h"* vai até as 6h), só a próxima vez (*"hoje à noite"*) ou toda vez, e uma data de validade |
| gatilho | a cada movimento (com um intervalo mínimo entre conferências, 45 s de fábrica; enquanto o movimento dura, confere de novo) ou a cada N minutos |
| o que conferir | em palavras (*"é um gato? está dentro da caixa? de que cor?"*): o modelo descreve a imagem e só então diz se aconteceu |
| quando acontece | `anotar` (padrão: registro + memória do dia), `mostrar` (a foto vira um cartão na tela, sem som), `avisar` (fala em voz alta) ou `decidir` (o Bip escolhe caso a caso) |
| registros | a foto de cada um fica na pasta do Bip (`vigias/`, as últimas 60); *"quais gatos usaram a caixa?"* devolve o relatório; ele também pode sair sozinho no fim da janela ou numa hora marcada (na tela, ou falado se pedirem) |
| apontar | um objeto para onde a câmera gira no começo de cada janela (a mesma busca do `procurar`) |

Pausar, retomar, editar e apagar são pela mesma conversa (*"pausa a vigia dos gatos"*). O painel lê tudo em `GET /api/vigias` (câmeras ouvidas, cena e objetos de cada uma, vigias e registros) e `POST /api/vigias/olhar` faz uma olhada na hora; ainda não há uma tela para isso. O giro que o próprio Bip faz na câmera não conta como movimento. A imagem de uma vigia nunca vai a um modelo de fora do notebook.

**O que cada câmera vê.** Cada olhada devolve também os objetos da cena. Um objeto visto duas vezes, achado por uma busca (`procurar`), memorizado a pedido (*"olha a sala e guarda o que tem"*) ou contado pela pessoa (*"a caixa de areia fica na câmera da sala"*) passa a ser coisa que o Bip sabe: aparece no que ele conhece da casa e deixa pedir *"me mostra a caixa de areia"* sem dizer a câmera. *"O que você já viu pelas câmeras?"* lista; *"esquece a televisão"* corrige o que ele aprendeu errado. A câmera não informa para onde aponta: se o objeto não estiver na imagem de agora, o Bip procura girando.

As duas valem no texto e na voz — inclusive na conversa por voz do app nos aparelhos, que agora recebe as mesmas ferramentas do mundo (internet, lembretes, listas, câmeras) que a voz do simulador já tinha.

`python -m brain.home.ipcam` lista as câmeras que respondem na rede (IP, modelo e NS) e testa as do cadastro; `--foto` guarda uma imagem de cada uma na pasta da memória (ao lado do banco, `ROBO_DB_PATH`), `--mover esquerda` gira um pouco. Chave errada trava a conta `admin` da câmera depois de poucas tentativas: quando ela recusa, o Bip espera 5 minutos antes de tentar de novo, e o painel para depois de três chaves recusadas seguidas.

Por baixo é tudo ONVIF, na porta 80 da câmera: a foto vem do endereço que ela mesma informa (`GetSnapshotUri`, um JPEG de 640×480 por HTTP com autenticação digest) e o giro é `ContinuousMove` + `Stop` — a câmera só sabe "girar até mandar parar", sem posições salvas nem leitura de posição, então *pouco*, *normal* e *muito* são velocidade × tempo (cerca de 1/10 da imagem, 1/3 e mais que a imagem inteira). O RTSP (porta 554) não é usado: a iME 360 C recusa nele a mesma chave que aceita no ONVIF.

> **Testado em uma câmera só.** Uma iME 360 C (firmware 2.800.00IB01X) passou pelo caminho inteiro em 19/11/2026: achada pelo NS, foto, giro nos quatro sentidos, a ferramenta `camera` com o modelo de visão local (a descrição levou ~18 s no Qwen 4B) e a tela Câmeras (listar, ver, editar, remover e adicionar de novo com a foto de teste). As iM5 SC e iM7 S respondem à busca, mas a foto e o giro delas ainda não foram testados — a iM5 é fixa, não gira. O aviso de chave recusada só rodou nos testes, com rede de mentira.

## Malha LoRa: o rádio do Bip

A placa LoRa (Heltec WiFi LoRa 32 V3, com o Meshtastic e o rosto do Bip no OLED — [`firmware/bip_mesh`](firmware/bip_mesh/README.md)) liga na USB do notebook e vira o rádio de longo alcance do Bip, que funciona sem internet. Não precisa configurar nada: com `ROBO_MESH_PORT=auto` (padrão) o Bip acha a única ponte CP210x da USB, conecta, reconecta quando o cabo volta, e o rosto e o toque deixam essa porta em paz. Com a placa no Wi‑Fi de casa, `ROBO_MESH_HOST=<ip>`. Precisa da biblioteca: `pip install -e '.[malha]'`.

- **O OLED vira um segundo rosto.** A tela da placa mostra a expressão do Bip, fica atenta quando ele ouve, olha para cima quando pensa, mexe a boca e passa a frase que ele está falando na linha de baixo, e pisca com o rosto bravo no alarme de gás ou do toque. No meio da linha de baixo, *Bip* quer dizer que ele está ligado na placa. Sem o Bip, a placa volta ao rosto dela, que reage à malha. Com o Bip ligado pela USB o Meshtastic deixaria a tela acesa para sempre (e OLED marca): ela se apaga sozinha depois de 10 min sem nada acontecendo, acende no próximo movimento do Bip ou no botão, e o rosto anda uns pontos de tempos em tempos. Um pacote do rádio imitando o Bip ou o botão é descartado na placa.
- **Falar com o Bip pela placa.** Com um microfone I2S (INMP441) nos GPIO 4, 5 e 6 e o Wi‑Fi da placa ligado (`./scripts/malha-wifi`), segurar o botão por 2 s faz a placa ouvir; a voz vai pelo Wi‑Fi para o Bip, que responde em voz alta e no OLED. Transcrição: o Whisper do notebook, ou a OpenAI se o perfil permitir a nuvem (`ROBO_MESH_EAR_PORT`, 8768/UDP). Ligar o Wi‑Fi da placa desliga o Bluetooth dela. Como ligar: [`firmware/bip_mesh`](firmware/bip_mesh/README.md#microfone-falar-com-o-bip-pela-placa-opcional).
- **A placa vibra**, com um motorzinho de vibração ligado no GPIO 7 (como ligar: [`firmware/bip_mesh`](firmware/bip_mesh/README.md#motor-de-vibração-opcional)): um toque leve a cada clique no botão, um firme no toque longo, dois quando chega a resposta do Bip e um padrão próprio no alarme.
- **O botão da placa fala com o Bip.** Toque longo no rosto › **Como está a casa?** → a resposta toma a tela por 12 s (gás, quem a câmera vê, a malha, a hora). **Chamar o Bip** → ele responde em voz alta.
- **Conversa com a família sem internet.** No painel › **Malha** › *Família com rádio*, cadastre o rádio de cada pessoa (o `!xxxxxxxx` do app do Meshtastic). Uma mensagem **direta** dela para a placa é uma fala para o Bip: `status`, `gás`, `quem` e `ajuda` respondem na hora, sem modelo; qualquer outra pergunta vai ao cérebro, que responde curto (até ~180 letras), por mensagem direta, em até 3 pedaços numerados. Sem internet em casa, a resposta diz o que ainda funciona. Só vale a mensagem cifrada com a chave do próprio rádio (PKI, Meshtastic 2.5+), porque o id qualquer um copia; a chave de cada pessoa fica gravada na primeira mensagem dela, e outra chave com o mesmo id não vale (trocou de rádio? tire e cadastre de novo). Dá para desligar essa exigência no painel. Uma conversa pelo rádio nunca cadastra nem esquece rostos e vozes de quem está em casa, nem olha pela câmera do notebook.
- **Alarmes pelo rádio**, se você ligar: gás e toque no metal vão por mensagem direta para cada rádio da família, na frente da fila e fora do limite por hora (a repetição do mesmo aviso em menos de 1 min não sai de novo; um aviso diferente — o ar voltou, vazou de novo — sempre sai).
- **De fábrica, só memória.** Nó novo e mensagem no canal viram uma nota do dia (no máximo uma a cada 10 min, juntando o resto; só com o id do rádio — o nome é o dono do rádio que escolhe), sem falar nada. Falar dos nós novos, avisar das mensagens do canal (e ler o texto), e responder a quem não é da família com uma frase fixa são chaves no painel. O texto de quem não é da família nunca entra na memória nem no modelo.

O painel › **Malha** mostra a placa (nome, id, região e modo, bateria), os nós ouvidos nas últimas 24 h (direto, por repetidora, pela internet, SNR, distância), o movimento por hora, as mensagens (as mandadas com o estado: *enviada*, *a caminho*, *entregue ✓*, *sem resposta*, *sem confirmação*) e uma caixa para mandar no canal ou direto. **Testar** tem o passeio pelas expressões do OLED e uma conversa de mentira (*"como se Leo mandasse pelo rádio"*: a resposta aparece ali e não sai pelo ar), para testar sem um segundo rádio. Por voz é a ferramenta `malha` (*"quantos nós você ouviu hoje?"*, *"chegou alguma mensagem na malha?"*, *"manda pela malha que cheguei"*, *"avisa o Leo pelo rádio que já saí"*); mandar é só para o dono, um nome da família vale antes do nome de qualquer outro nó, e depois de ler a malha o Bip pede que você peça de novo antes de mandar. O painel por voz não alcança a malha. No simulador: `/malha`, `/malha demo`, `/malha enviar <texto>`, `/malha dm <nó> <texto>`, `/malha simular <texto>`.

O ar é de todo mundo: no máximo uma mensagem a cada 2,5 s e 60 por hora. No canal principal todos ao alcance leem (a chave padrão do Meshtastic é pública); mensagem direta vai cifrada para o rádio de destino. Tudo fica em `data/malha/` (`nos.json`, `ouvidos.jsonl`, `config.json`; fora do git). Com o Bip ligado, `./scripts/malha-radar` não consegue abrir a placa (ela é do Bip); `./scripts/malha-firmware --gravar` pede para ele soltá-la enquanto grava.

> **Compilado e testado sem a placa.** O firmware com a ligação ao Bip compila (`heltec-v3`, Meshtastic 2.7.26) e o lado do Bip passa nos testes com uma placa de mentira, mas nada disso rodou ainda numa Heltec de verdade. Para conferir em casa: grave com `./scripts/malha-firmware --gravar`, suba o Bip, abra o painel › Malha e use **Mostrar o rosto no OLED**.

## Roteador de modelos: um modelo maior quando precisa

O roteador local/nuvem decide a conversa. O **roteador de modelos** (`brain/router/models.py`) faz o mesmo para todas as outras decisões do Bip — a busca com a câmera, as descrições de câmera, o sono, a reflexão — e deixa cada uma subir para um modelo maior quando o pequeno não dá conta. Qualquer ponto do código usa uma linha: `agent.models.chat("decisão", mensagens, ...)`.

| nível | o que é | quando entra |
|---|---|---|
| `local` | o `ROBO_LOCAL_MODEL` de sempre | sempre; é o piso de toda decisão |
| `local_grande` | um segundo modelo do Ollama (`ROBO_LOCAL_BIG_MODEL=qwen3.5:9b`) | se você definir; divide a faixa com o pequeno e sai da memória depois de usar |
| `remoto` | o Qwen do Modal (`ROBO_REMOTE_*`) | só se já respondeu há menos de 9 min — uma decisão nunca acorda a GPU |
| `nuvem` | a OpenAI registrada (`ROBO_CLOUD_MODEL`) | só com mensagens preparadas para sair (sem nomes nem memória) |

- **Rápido.** Escolher o nível custa menos de 1 µs (`python -m brain.router.models` mede no seu computador): são leituras em memória e um dicionário, sem modelo, rede, disco nem embedding.
- **Cai e sobe sozinho.** Nível que falha passa a vez ao seguinte; nível de fora que falha duas vezes descansa 30 s. Quando quem chama dá um veredito ("essa resposta não basta"), a pergunta é refeita uma vez num nível maior.
- **Na busca com a câmera**, o modelo pequeno olha cada posição e um maior confere a mesma imagem quando ele diz que achou, responde torto, ou descreve o objeto dizendo que não achou (o caso do objeto cortado na borda). São no máximo 6 conferências por busca; depois disso, ou se o modelo maior cair, um "achei" sai com o aviso de que não foi conferido. Se o modelo de visão falhar numa posição, a busca espera e olha de novo a mesma posição (até três vezes) em vez de terminar.
- **Você manda.** `ROBO_MODEL_ROUTES="camera.achou=nuvem, camera.ver=nuvem|local_grande"` troca a preferência por decisão. A forma é `decisão=primeiro|reserva>sobe`: os níveis ligados por `|` são tentados em ordem logo na primeira chamada, e os depois de `>` só entram quando quem chama reprova a resposta (hoje, a busca com a câmera). O cartão *Fila do cérebro*, no Início do painel, mostra os níveis, em qual cada decisão rodou, o tempo médio e as subidas (`GET /api/models`).

**O que sai do notebook.** De fábrica, nenhuma imagem. O perfil "só local", o trabalho de fundo, o modo parental e os olhos do próprio Bip nunca saem, com qualquer configuração. Para um modelo de fora olhar a imagem de uma câmera da casa, preencha as duas linhas do `.env`:

```bash
ROBO_VISION_EGRESS=nuvem            # para onde: remoto, nuvem ou "remoto,nuvem"
ROBO_VISION_EGRESS_CAMERAS=quintal  # de quais câmeras (* = todas)
```

Aí saem só o prompt fixo, a pergunta com os nomes trocados por `[PESSOA]` e o JPEG reduzido; nunca a memória, a presença ou o histórico. Só um pedido de alguém que o Bip reconheceu provoca a saída, e nunca com criança pedindo ou presente. A permissão é reavaliada a cada imagem (uma criança que entra na sala no meio de uma busca interrompe os envios), e conteúdo lido da internet não provoca saída. Toda imagem enviada é contada — mesmo que o modelo de fora não responda a tempo —, o Bip sabe dizer, e o painel mostra.

> **O que ainda não foi medido.** O `local_grande` nunca rodou no Ollama de verdade (o custo de trocar de modelo no M1 de 16 GB é estimativa), e nenhuma imagem foi enviada à OpenAI nem ao Modal por aqui: os dois caminhos só rodaram nos testes, com clientes de mentira.

## Sem modelo no Mac: o cérebro local no Modal

O modelo local pesa no computador (a visão contínua chama o modelo a cada poucos segundos). Dá para tirar tudo do Mac e deixá-lo só iniciando o Bip:

- **O cérebro "local" vira um servidor seu.** `deploy/modal_mini.py` publica o mesmo Qwen 3.5 4B (texto e imagem) num vLLM do Modal, numa GPU pequena que fica **sempre ligada**. No `.env`: `ROBO_LOCAL_BACKEND=vllm`, `ROBO_LOCAL_BASE_URL`, `ROBO_LOCAL_API_KEY` (o token de proxy), `ROBO_LOCAL_MODEL=qwen3.5-4b` e `ROBO_LOCAL_CONCURRENCY=4`. Visão contínua, descrições de câmera, sono, reflexão e a conversa de reserva passam a rodar lá; o Qwen grande (`deploy/modal_qwen.py`) continua sendo quem conversa.
- **Se o servidor não responder**, a conversa cai para a OpenAI pelo caminho de sempre (contexto reduzido, sem fatos privados, nomes trocados) — desde que o perfil permita nuvem. Visão e sono pulam a vez.
- **Embeddings pela OpenAI.** `ROBO_EMBED_BACKEND=openai` e `ROBO_EMBED_MODEL=text-embedding-3-small`. Se a OpenAI falhar, a busca segue só pelas palavras, a fala é gravada sem vetor e o sono deixa as falas para a próxima vez (nada se perde).

**O que passa a sair de casa nesse modo** (é diferente do modo com Ollama, e vale mesmo no perfil "só local" e com criança):
- **para o seu servidor no Modal:** tudo o que o modelo local recebia — o prompt com a memória, as imagens da câmera do Bip e das câmeras da casa (visão contínua e `camera`), o sono, a reflexão e a avaliação do modo parental;
- **para a OpenAI (embeddings):** cada fala como foi dita, os fatos e histórias novos (inclusive os marcados como privados) e, na reindexação, toda a memória — sem troca de nomes;
- **para a OpenAI (conversa):** como sempre, só o contexto reduzido, e agora também quando o servidor do Modal não responde.
- **Reindexar ao trocar de embedder.** Com o Bip parado: `python -m brain.memory.reindex` (faz uma cópia do banco em `backup/`, recalcula fatos, histórias e falas, remonta o índice) e depois `python -m brain.router.train`. Enquanto os vetores do banco forem de outro embedder, o Bip avisa na partida e desliga a busca por sentido, para não misturar os dois.

**Custo.** Contêiner sempre de pé é cobrado 24 horas, mesmo parado. Preços de lista do Modal em 19/11/2026, GPU mais cerca de 1 núcleo e 8 GiB: **L4 ≈ US$ 655/mês**, T4 ≈ US$ 505/mês, A10 ≈ US$ 873/mês. Para pagar menos, `ALWAYS_ON = False` no script faz a GPU dormir 10 minutos depois do último pedido (com o Bip ligado a visão a mantém acordada; com o Mac desligado, custa zero), ou ligue só em parte do dia. Os embeddings custam centavos.

O que continua no Mac: a detecção de rostos (OpenCV, leve, a cada quadro da câmera do notebook) e, sob demanda, a transcrição local dos aparelhos (`ROBO_STT_BACKEND=none` desliga). Depois da troca, o Ollama pode ser fechado.

> **Ainda não publicado nem medido.** O servidor pequeno não foi publicado por aqui (é uma despesa mensal sua), então a velocidade real da visão numa L4 e o JSON com imagem no vLLM não foram testados. `python deploy/modal_mini.py` faz esses dois testes depois de publicar.

## Placas: os ESP e sensores da casa

Um firmware só para todas as placas — o `bip-node` ([`firmware/bip_node`](firmware/bip_node/README.md); ESP32-S3 DevKitC-1 e ESP8266 NodeMCU/D1 mini) — e o que cada uma faz é **configuração**, não código: você liga a placa na USB do notebook e o painel (`/painel` › **Placas**) grava o firmware, pergunta nome, função e cômodo, manda o Wi‑Fi pelo cabo e mostra quem está online. Sem `secrets.h` e sem linha de comando. Funções de hoje: **sensor de gás** e **só presença** (placa que ainda não tem sensor). Vale no `./scripts/bip` e no `./scripts/robo-sim` (`ROBO_BOARDS_ENABLED=true`, o padrão).

> **Testado em uma placa só.** Um ESP32-S3 DevKitC-1 (ponte CH343) passou pelo caminho inteiro em 12/11/2026: identificar, gravar com o esptool 5.4.0, receber o Wi‑Fi pelo cabo, aparecer online e sair do aquecimento do sensor de gás. O **ESP8266 ainda não foi gravado por aqui**, e o motivo que a placa dá quando o Wi‑Fi não entra e o LED também não foram vistos em placa. Conte com ajustes.

O que você faz:

1. **Definir o Wi‑Fi, uma vez só.** Em *Wi‑Fi das placas* › **Definir Wi‑Fi**: o nome da rede e a senha (as placas só usam 2,4 GHz). Digite no próprio notebook (`http://localhost:8765/painel`) ou pelo endereço https do Bip; por http de outro aparelho ele recusa a senha.
2. **Plugar.** Ligue a placa no notebook com um cabo de dados (no ESP32-S3, a porta USB marcada UART ou COM). Em poucos segundos ela aparece em *Na USB agora* com o botão **Configurar**. Se não aparecer, o link *Não apareceu?* ao lado ajuda (o mais comum é cabo só de carga).
3. **Configurar.** O Bip reserva a porta, ouve o que a placa fala e lê o chip (*"ESP32‑S3 · 8 MB · sem firmware do Bip"*). Você dá o **nome** (*Gás da cozinha*), escolhe a **função** e diz o **cômodo**. Placa que não se identificou como do Bip só é gravada se você ligar *pode gravar*: isso apaga o programa que estiver nela.
4. **Gravar e configurar.** Ele grava o bip-node (cerca de 1 min, com barra de progresso; placa que já tem o firmware atual pula esta parte), espera a placa ligar, confere a assinatura dela, pergunta que redes ela enxerga — se a sua não está na lista, para antes de mandar a senha e mostra o que ela vê (há um *Tentar mesmo assim*) —, manda rede, senha, função e uma chave nova pelo cabo e espera o Wi‑Fi entrar. Senha recusada, rede não encontrada e demora dão mensagens diferentes, cada uma com o que fazer. A placa só entra no cadastro quando o Wi‑Fi entrou.
5. **Pode tirar da USB.** *"«Gás da cozinha» está online (192.168.0.57). Pode tirar da USB e ligar na tomada."* Dali em diante qualquer carregador USB serve.

Trocar o nome ou o cômodo é só na tela (fica no Bip; a placa nem fica sabendo). Trocar a função ou atualizar o firmware é plugar de novo e repetir o assistente.

**O que a tela mostra.** *Suas placas*: cada uma com online/offline, função, cômodo, IP e sinal; no sensor de gás, o selo (*ar normal*, *GÁS*, *aquecendo*, *sem leitura*) e a leitura com o limiar do alarme; o aviso *firmware antigo*; editar e **esquecer**. Abaixo, só para você ver tudo num lugar: *Ligadas no notebook* (rosto, toque e servos, só leitura), *Na rede, sem cadastro* (placa que transmite sem estar no cadastro, ou com a assinatura errada) e *Sensores antigos*. Ao lado, *Na USB agora* (com **Configurar**, ou o motivo de não poder: é o rosto, é a USB nativa, o rosto ainda está olhando a porta) e *Wi‑Fi das placas* (o nome da rede, trocar, apagar). O menu lateral mostra `online/total`, e a tela se atualiza sozinha.

**A senha do Wi‑Fi.** Fica só no notebook, em `casa/wifi.json` ao lado da memória (`~/.robo/casa/` quando o banco está em `~/.robo`; com o `ROBO_DB_PATH` padrão é `data/casa/`, que o `.gitignore` cobre), num arquivo de permissão 600 — em texto, não no Keychain. Do navegador ao Bip ela só é aceita no próprio notebook ou por https; do Bip à placa vai pelo cabo USB, numa linha da serial, lida do arquivo só nessa hora. Não aparece em resposta da API (o painel só fica sabendo o nome da rede e se há senha), evento, log, terminal nem argumento de programa, e a voz do Bip não alcança essa rota: nada passa pelo modelo nem fica na `painel_auditoria`. Na placa ela fica na flash, em claro (o ESP não tem cofre): antes de dar ou vender uma placa, apague-a — o [README do firmware](firmware/bip_node/README.md) diz como. Trocar a rede no painel não muda as placas já configuradas: cada uma continua com a que recebeu até passar de novo pelo assistente.

**O sensor de gás.** Uma placa com a função *sensor de gás* (o MQ no GPIO4 do S3 ou no A0 do ESP8266, com o divisor de resistores; ligação no README do firmware) alimenta **o mesmo alarme** da seção anterior, que precisa estar ligado (`ROBO_GAS_ENABLED=true`): o rosto vermelho, as falas, o `/gas` e os `ROBO_GAS_*` valem igual, e o cômodo do cadastro é o lugar que ele fala (*"…gás na cozinha!"*). Placa de gás que cala por 15 s, ou que está no cadastro e não aparece em 90 s depois de o Bip ligar, vira *"Perdi o contato com o sensor de gás na cozinha."* O firmware antigo `bip_gas` continua funcionando (porta 8267, sem assinatura) e aparece em *Sensores antigos*.

**Segurança.**

- **Batimento assinado, por placa.** Cada placa manda um pacote UDP por segundo (porta `ROBO_BOARDS_PORT`, 8268) assinado com uma chave só dela (HMAC-SHA256), que o Bip sorteia a cada configuração e entrega pelo cabo. Pacote de placa sem cadastro, com assinatura errada, repetido (contador de boot e de sequência) ou vindo de fora da rede de casa não muda nada. Sem a chave, ninguém no Wi‑Fi se passa por uma placa para forjar um alarme (o `bip_gas` antigo, sem assinatura, não tem essa proteção).
- **O rosto, o toque e os servos nunca são regravados.** Porta que é de um deles (conectado nela, ou fixada no `.env`) não é tocada; a USB nativa da Espressif (como a do rosto) nunca é aberta nem gravada; e, com a porta já reservada, o Bip ouve de novo o que a placa fala antes de gravar — se ela responde como rosto, toque ou servos, recusa.
- **Nada acontece sozinho.** Ver o que está na USB não abre porta nenhuma; o Bip só abre uma porta quando você clica, uma tarefa por vez, e só um Bip por notebook mexe na USB.
- **Só o dono.** Todas as rotas de placas são do dono. Os avisos ao vivo levam só o tipo e o id da placa (qualquer aparelho da casa lê os eventos). Pela voz dá para consultar as placas e trocar nome e cômodo; definir o Wi‑Fi, gravar, configurar e esquecer ficam só no painel.

**Radar de pessoas (pelo sinal do Wi‑Fi).** Cada placa já manda, no batimento de 1 s, a força com que ouve o roteador (`rssi`). Com a casa parada esse número quase não muda; o corpo de quem passa perto da placa, perto do roteador ou no caminho entre os dois faz o sinal balançar vários dB por alguns segundos. O radar ([`brain/boards/radar.py`](brain/boards/radar.py)) mede esse balanço em cada placa e **cruza** as placas: só uma balançou → o movimento é no cômodo dela; quase todas balançaram juntas, em cômodos diferentes → o ponto em comum é o roteador, então é perto dele; dois cômodos ao mesmo tempo → pelo menos duas pessoas. Não precisa regravar nada: vale para qualquer placa do cadastro, com qualquer função, uns 40 s depois de ela aparecer (ele aprende sozinho quanto cada sinal oscila parado). Na tela **Placas** aparece o cartão *Radar de pessoas* (o roteador no centro, uma placa em cada ponta, os cômodos com *movimento agora* / *há pouco* / *parado* e o sinal de cada placa); no terminal, `/radar`; pela voz, a ferramenta `radar` ("tem alguém na cozinha?"). O cômodo de cada placa é o que você deu a ela; o do roteador vai em `ROBO_RADAR_ROUTER_PLACE` (vazio = "perto do roteador"), e `ROBO_RADAR_ENABLED=false` desliga. **Os limites, para não esperar o que ele não faz:** sente movimento, não gente parada; não conta nem reconhece ninguém; um bicho grande, uma porta ou um ventilador na frente da placa também balançam o sinal; e com uma placa só não há o que cruzar (ele só sabe que algo se mexeu entre ela e o roteador). Quanto mais placas, em cômodos diferentes e longe do roteador, melhor. Como os outros sensores, ele não avisa ninguém sozinho: só responde quando perguntam.

**No terminal e no `.env`.** `/placas` mostra o cadastro com quem está online, o que há na USB, o Wi‑Fi guardado (só o nome), o firmware pronto e a tarefa em andamento. Variáveis: `ROBO_BOARDS_ENABLED` (`true`), `ROBO_BOARDS_PORT` (8268), `ROBO_BOARDS_ESPTOOL` (`auto` procura o esptool que vem com o PlatformIO, o módulo Python e o do PATH, versão 4 ou mais nova; ou um caminho; `off` não grava) e `ROBO_BOARDS_FAKE`. Sem esptool a tela avisa (`.venv/bin/pip install esptool`, ou o extra `.[placas]`) e o resto continua: configurar placa que já tem o bip-node, ver quem está online, renomear.

**Modo de mentira** (`ROBO_BOARDS_FAKE=true ./scripts/bip`): para ver a tela sem hardware. Aparece `/dev/cu.placa-falsa` em *Na USB agora*, o assistente inteiro roda contra ela (a "gravação" anda a barra) e, no fim, ela manda batimentos assinados de verdade para o próprio notebook e fica online, com uma leitura de gás que varia; `/dev/cu.rosto-falso` mostra a recusa da USB nativa. O cadastro e o Wi‑Fi de mentira ficam em `casa/mentira/`, separados dos de verdade.

**Recompilar os binários.** O Bip não compila nada: grava com o esptool os binários prontos de `firmware/bip_node/pronto/` (que entram no git). Mexeu em `firmware/bip_node/src` ou no `platformio.ini`? `./scripts/placas-firmware` compila os dois chips com o PlatformIO (acha o `pio` por `ROBO_BOARDS_PIO`, no `PATH`, em `~/.platformio/penv/bin/pio` ou no venv do `palis-site/senha-hardware`) e refaz a pasta e o `manifest.json` com os SHA-256. Enquanto isso não é feito, a tela avisa que o firmware pronto é mais antigo que o código.

**Limites conhecidos.**

- Testado só num ESP32-S3; o ESP8266 ainda não (acima).
- Com o simulador e o `./scripts/bip` abertos juntos, os dois enxergam o mesmo cadastro (cada um relê o arquivo quando o outro grava), mas só o primeiro a abrir mexe na USB.
- A placa só transmite: **não há comandos pela rede** (piscar, reiniciar, trocar a função) **nem OTA**. Atualizar é pela USB.
- **A USB nativa não é gravada**: no ESP32-S3 DevKitC use a porta UART/COM; placa que só tem a USB nativa da Espressif fica de fora.
- Só ESP32-S3 e ESP8266, com 4 MB de flash ou mais, e só as funções gás e presença (o toque no metal continua na placa dele, pela USB).
- Uma rede Wi‑Fi só, de 2,4 GHz.
- Se a placa entra no Wi‑Fi mas o notebook não a ouve (rede de convidados, isolamento entre aparelhos), ela fica no cadastro como offline, e o assistente avisa.

## Casa 3D: a planta da casa a partir de um vídeo

Você filma a casa andando e narrando, envia o vídeo no painel (`/painel` › **Casa 3D**) e o Bip monta uma maquete 3D dela, com os móveis nos lugares. Dá para girar em volta da casa (as paredes da frente baixam sozinhas para mostrar o interior), caminhar por dentro levando o próprio Bip (ele vai aonde você clicar, pelas portas e pelas escadas), ver a planta baixa, fazer um passeio guiado de cômodo em cômodo e trocar entre dia, tarde e noite — à noite, com as luzes da casa acesas. E dá para arrumar o que ele errou: arrastar os móveis, mudar medidas e cores, mexer nas portas e janelas, ou pedir em palavras (*"a geladeira fica do outro lado"*). Daí em diante o Bip sabe onde ficam as coisas: *"Bip, onde fica o aspirador?"*, *"mostra a planta"*.

Para ver antes de filmar, a tela cria uma **casa de exemplo** (térrea, 11 ambientes); uma casa em branco serve para quem prefere desenhar à mão no editor.

**Caminhar.** Quem anda pela casa é o próprio Bip, em terceira pessoa (visto de trás e de cima): clique no chão (ou toque, no celular) e ele vai até lá pelo caminho, contornando os móveis e passando pelas portas; clique na escada e ele sobe — ou desce — até a outra ponta dela, e escolher no painel um cômodo de outro pavimento o leva até lá pelas escadas. O duplo clique vai correndo; num móvel, ele para na frente, virado para ele. Também dá para andar com WASD ou as setas (Shift corre; Q e E giram a câmera) ou com o direcional da tela de toque; arrastar gira a câmera em volta dele, e a roda ou a pinça aproximam e afastam. Os pavimentos acima dele somem enquanto ele está embaixo, para a câmera ver. A tecla **V** (ou o seletor **Personagem**/**Olhos**) troca, no mesmo lugar, para a vista de olhos: primeira pessoa, com os tetos. No passeio guiado, na vista de personagem, é o Bip quem conduz — anda de cômodo em cômodo pelo caminho de verdade e para em cada um enquanto a câmera olha em volta; qualquer clique ou tecla encerra.

**Como filmar.**

- Comece do lado de fora, no portão ou na porta de entrada: o primeiro ambiente do vídeo é onde a planta começa.
- Celular deitado, luzes acesas, e ande devagar. De cada trecho o Bip guarda só o quadro mais nítido; imagem tremida ou escura vira cômodo mal descrito.
- Em cada cômodo, pare na porta, diga o nome (*"aqui é o quarto do Theo"*) e mostre os quatro cantos antes de andar por ele: cada cômodo é descrito do ponto de vista de quem acabou de entrar.
- Fale dos móveis e das coisas que você quer achar depois (*"o guarda-roupa da Larissa"*, *"o aspirador fica atrás da porta"*). O que você cita entra na planta, com as suas palavras.
- Ao passar por uma porta, diga para onde vai (*"agora o corredor"*): é pelas portas que os cômodos se encaixam.
- Num corredor, diga de que lado fica cada porta (*"a primeira à esquerda é o banheiro"*); numa escada, para que lado ela vira (*"a escada vira à direita"*). O modelo às vezes troca esquerda e direita, e a sua fala desempata — inclusive o lado para onde a escada em L ou em U vira na maquete.
- Um vídeo só, sem cortes, pela casa toda. De 3 a 10 minutos bastam, e 1080p é suficiente (os quadros são guardados com 1280 px no lado maior). Sem narração também funciona, só pelas imagens: os cômodos ganham nomes genéricos, pelo que aparece neles.

O arquivo pode ser `mp4`, `mov`, `m4v`, `mkv`, `webm`, `avi`, `3gp`, `mts` ou `hevc`, com até 8 GB (`ROBO_MAP3D_MAX_UPLOAD_GB`).

**O caminho do vídeo.** O envio vai em pedaços (a rede piscou? ele continua de onde parou) e, quando termina, a análise começa sozinha: a tela mostra em que etapa ela está, e dá para cancelar. Não é instantâneo — são uma pergunta longa ao modelo de visão para o roteiro e mais uma por cômodo.

1. **Quadros.** O vídeo é lido a 2 quadros por segundo e, de cada trecho, fica só o mais nítido — até 240 (`ROBO_MAP3D_MAX_FRAMES`); câmera parada não repete quadro. Quem lê é o ffmpeg, ou o OpenCV.
2. **Narração.** A sua fala é transcrita com os tempos (`whisper-1` da OpenAI, ou o faster-whisper no notebook). É ela que dá nome aos cômodos e diz o que você quer ver neles.
3. **Roteiro.** O modelo de visão vê o vídeo inteiro de uma vez — folhas de miniaturas numeradas, com o tempo de cada uma — junto da narração, e responde quais são os ambientes, em que trechos cada um aparece e por onde se passa de um para o outro.
4. **Cômodos.** Para cada ambiente, ele recebe os quadros daquele trecho em tamanho grande e descreve o cômodo como quem acabou de entrar: medidas, piso, cores, as portas e janelas de cada parede e cada móvel. Três cômodos por vez (`ROBO_MAP3D_PARALLEL`).
5. **Montagem.** O modelo nunca escreve coordenadas. A planta sai de geometria (`brain/map3d/layout.py`): os cômodos são encaixados pelas portas, como um quebra-cabeça, a partir da entrada; os móveis vão para os lugares ditos e são tirados de cima uns dos outros e da frente das portas. Num sobrado, cada pavimento fica sobre o pé-direito típico do de baixo (não sobre o vão de dois andares da escada), e cada escada — reta, em L, em U ou caracol, como o modelo a descreveu — sobe até o piso de cima, que se abre num vão com guarda-corpo.
6. **Maquete.** O resultado é uma planta em JSON, que o painel desenha com three.js (`brain/web/static/casa3d/`; o three.js r187 vai copiado em `static/vendor/three`, sem build).

Se a análise parar no meio (um erro, um cancelamento, o Bip desligado), o que já foi feito fica guardado — os quadros, a narração, o roteiro e cada cômodo já descrito — e ela continua de onde parou quando você pedir. Só uma análise roda por vez.

**Quando não fica certo.** O modelo mede a olho — usa portas, pisos e camas como régua —, então conte com erros de 10 a 20% nas medidas; a montagem reparte esse erro entre os cômodos para as portas fecharem. O que não encaixou como você mostrou vira um **aviso** na planta (*"A passagem entre Sala e Cozinha não encaixou (os dois não ficaram encostados) — arrume no editor."*). Para consertar:

- **No editor**: arrastar os móveis, mudar medidas e cores, mexer nas portas e janelas. Cada vez que a planta é gravada, a versão anterior vai para o histórico (as últimas 20), e dá para voltar.
- **Ajustar com palavras**: *"a geladeira fica do outro lado"*, *"tira a poltrona"*. O modelo recebe o cômodo como está, os quadros dele e o seu pedido, e devolve o cômodo corrigido; o resto da casa não é tocado.
- **Reanalisar** um cômodo: o modelo olha de novo os quadros dele, com uma dica sua se você quiser.
- **Analisar de novo** a casa: o Bip pergunta tudo outra vez ao modelo, com os quadros e a narração já guardados, e refaz a planta. As edições feitas à mão se perdem, mas a planta de antes fica no histórico.
- **Remontar a planta (sem custo)**, no menu ⋯ de uma casa já analisada: refaz só a montagem, com o roteiro e os croquis que o modelo já escreveu — nada vai a ele, não gasta nada e funciona até no perfil *só local*. É assim que as melhorias da montagem que vierem numa versão nova do Bip chegam às casas que você já tem. As edições feitas à mão saem, mas a planta de antes fica no histórico.

**Modelos.** `ROBO_MAP3D_PROVIDER=auto` usa o **Claude Fable 5.2** (`claude-fable-5-2`) quando há `ANTHROPIC_API_KEY` no `.env` e o pacote `anthropic` instalado (`.venv/bin/pip install -e '.[casa3d]'`); senão, o **GPT‑6.2 Astra** (`gpt-6.2-astra`), com a `OPENAI_API_KEY` que o Bip já usa. `anthropic` e `openai` fixam um dos dois; `ROBO_MAP3D_MODEL` troca o modelo e `ROBO_MAP3D_EFFORT` (`high`), o quanto ele raciocina.

**O que sai de casa.** Aqui o "local primeiro" do Bip tem uma exceção, e é bom saber qual. Vão para o provedor do modelo de visão os quadros do vídeo (reduzidos), a narração transcrita — com os nomes que você falou, sem troca — e as observações que você escreveu sobre a casa. O áudio da narração vai para a OpenAI quando a transcrição é a dela, que é o padrão havendo a chave e o ffmpeg (`ROBO_MAP3D_STT=local` transcreve no notebook; `off` monta a casa só pelas imagens): só os trechos com voz (quando dá para separá-los do silêncio; senão, o áudio inteiro), e sem os metadados do vídeo — a localização que o celular grava neles não vai junto. Antes do envio, a tela diz se os quadros vão para a nuvem (e para qual modelo) ou se a análise roda neste computador ou na sua rede. Fora o `ROBO_VISION_EGRESS` das câmeras, que vem desligado, é a única parte do Bip que manda imagens da casa para a nuvem — e só quando você envia um vídeo ou pede para reanalisar ou ajustar um cômodo. Com o perfil em *só local* (**Personalidade**), nada disso sai: a análise nem começa e a tela diz por quê. Se você mudar o perfil no meio de uma análise, mais nada sai dali em diante: a trava é conferida antes de cada envio de quadros e de cada trecho de áudio (a narração passa para a transcrição no notebook, se houver uma), e as bibliotecas da OpenAI e da Anthropic não repetem pedido nenhum por conta própria, por trás dela; o que já foi descrito fica guardado para continuar depois. Um servidor de visão da sua própria rede continua valendo: `ROBO_MAP3D_BASE_URL` apontando para este notebook (`localhost`), para um IP da rede de casa (`192.168.…`, `10.…`, `172.16.…` a `172.31.…`) ou para um nome `.local` — e a conexão com ele vai direto, sem passar pelo proxy que estiver configurado. Um modelo de nuvem do Ollama (`…:cloud`, `…-cloud`) não conta como local: o Ollama roda aqui, mas esse modelo roda em ollama.com. O vídeo, os quadros e a planta ficam guardados só no notebook, em `casa3d/<id>/` ao lado da memória (`plan.json`, `frames/`, `historico/`…): dá para apagar só o vídeo e ficar com os quadros e a planta (`ROBO_MAP3D_KEEP_VIDEO=false` faz isso sozinho depois da análise), e todas as rotas da tela são só do dono.

**Custo.** Uma análise gasta da ordem de centenas de milhares de tokens de entrada, quase tudo imagem: o roteiro vê o vídeo inteiro em miniaturas e cada cômodo leva até 18 quadros grandes (`ROBO_MAP3D_FRAMES_PER_ROOM`). A tela mostra os tokens usados e, quando conhece o preço do modelo, a estimativa em US$: a tabela do Bip traz os modelos Claude; para outro, preencha `ROBO_MAP3D_PRICE_IN` e `ROBO_MAP3D_PRICE_OUT`.

**O que precisa estar instalado.** A tela diz o que falta antes de aceitar um vídeo.

| Para | Precisa de |
|---|---|
| ler o vídeo | o **ffmpeg** (`brew install ffmpeg`; recomendado: é rápido, gira sozinho o vídeo de celular e aguenta HEVC) junto com o Pillow, ou o OpenCV do extra `sim` |
| a narração | pela OpenAI: a `OPENAI_API_KEY` e o ffmpeg, que tira o áudio do vídeo; no notebook: o faster-whisper (extra `voice`) |
| as folhas de miniaturas do roteiro e a planta baixa em PNG | o Pillow (vem nos extras `sim` e `dev`); sem ele o roteiro usa uma amostra de quadros avulsos |
| o Claude Fable | o pacote `anthropic` (extra `casa3d`) e a `ANTHROPIC_API_KEY` |

**Na conversa.** Com uma planta pronta, entra a ferramenta `mapa_casa` (`onde`, `comodo`, `resumo`, `mostrar`). *"Onde fica a geladeira?"* → o cômodo e o lugar, do jeito de quem entra nele (*"na cozinha, na parede da direita de quem entra, logo na entrada"*); *"o que tem na lavanderia?"* → o tamanho, com quem ela liga e o que há nela; *"mostra a planta"* põe a planta baixa na tela de quem pediu, com o móvel procurado em destaque. Ela consulta a **casa principal**: a que você marcar; sem isso, a mais recente (a de exemplo só conta se não houver outra). É para quem o Bip conhece — uma visita não fica sabendo a planta da casa —, e o dono muda isso em **Ferramentas**.

**No `.env` e na API.** `ROBO_MAP3D_ENABLED` (`true`), `ROBO_MAP3D_PROVIDER` (`auto`), `ROBO_MAP3D_STT` (`auto`), `ROBO_MAP3D_MAX_UPLOAD_GB` (8), `ROBO_MAP3D_KEEP_VIDEO` (`true`) e `ROBO_MAP3D_DIR` (onde ficam as casas); as outras — quadros, tamanhos, prazo, preços — estão no `.env.example`. Rotas, todas só do dono: `GET /api/casa3d` (as casas, o trabalho em andamento e o que está disponível), `POST /api/casa3d/uploads` → `PUT /api/casa3d/uploads/{id}?offset=…` → `POST …/finish`, `GET|PUT|DELETE /api/casa3d/maps/{id}`, `PUT …/plan`, `POST …/undo|analyze|adjust` (`analyze` com `{redo: faltantes | modelo | tudo | montagem}`; `montagem` é o "Remontar"), `POST …/rooms/{cômodo}/reanalyze`, `DELETE …/video`, `GET /api/casa3d/job` e `POST /api/casa3d/job/cancel`. O andamento sai no SSE com o tipo `casa3d`, e `GET /api/state` traz `casa3d: {total, running}`.

**Limites conhecidos.**

- É uma maquete, não um levantamento: as medidas são estimativas do modelo, boas para saber onde as coisas ficam, não para encomendar um móvel sob medida. Não há fotogrametria.
- Todo cômodo é um retângulo. Uma sala em L vira um retângulo só, ou dois ambientes ligados por um vão.
- Os móveis são os 99 tipos do catálogo, modelados à mão e pintados com as cores que o modelo viu; não levam a textura dos seus. O que não se parece com nenhum vira `objeto`, uma caixa com etiqueta.
- Sobrado: cada pavimento é encaixado sozinho e o de cima nasce alinhado com o cômodo de onde a escada sobe, com um aviso para conferir.
- Ajustar ou reanalisar um cômodo não reencaixa a casa: se ele mudar de tamanho, os vizinhos ficam onde estavam.
- Um envio interrompido continua enquanto o Bip está ligado; se ele reiniciar no meio, o envio recomeça do zero.
- Tempo e custo aqui são ordem de grandeza: ainda não foram medidos com o vídeo de uma casa de verdade. A montagem é testada com casas sorteadas, em que o croqui leva o erro que um modelo comete (`tests/test_map3d_fuzz.py`).

## Na conversa

```
Leo> meu pai se chama Antônio e adora pescar
Bip> 🤔 Que legal! Vou lembrar disso.
   local · 6.2s · 2 memórias
Leo> /dormir
6 episódios -> 2 fatos extraídos: 2 novos, 0 atualizados, 0 repetidos; pessoas novas: Antônio (pai)
Leo> o que meu pai gosta de fazer?
Bip> 🥰 Pescar! Ele adora.
Leo> /rota
rota: local via modelo [local=0.84, local_think=0.09, cloud=0.07]
  0.72  [people] Antônio (pai): Antônio adora pescar.
```

| Comando | Faz |
|---|---|
| `/memorias [busca]` | lista ou busca fatos |
| `/pessoas`, `/pessoa Nome` | pessoas conhecidas / ficha de uma pessoa (atributos, família, fatos, histórias) |
| `/pessoa Nome relação`, `/relacao Ana mãe Larissa` | cadastrar alguém em relação a você / registrar parentesco (sogra, cunhado, avó são deduzidos) |
| `/familia`, `/historias [Nome]` | árvore de pessoas a partir de você / histórias guardadas |
| `/lembrar texto`, `/esquecer id` | gravar / apagar um fato na mão |
| `/dormir` | consolidar as conversas em memórias agora |
| `/codigo texto` | pedir uma mudança no **próprio código** do Bip (ex.: `/codigo corrigir: a visão trava quando o gato aparece`) |
| `/propostas`, `/proposta id` | propostas de código (status, risco, testes, custo) / detalhe com o diff |
| `/aprovar id [forcar]`, `/rejeitar id`, `/regenerar id pedido`, `/reverter id` | aplicar (e reiniciar), recusar, pedir outra versão, desfazer |
| `/rota` | decisão do roteador, memórias usadas e o que foi enviado à nuvem |
| `/feedback bom\|ruim [rota]` | avaliar a última resposta e rotular a rota certa (vira dado de treino) |
| `/stats` | contadores |

## Configuração (`.env`, prefixo `ROBO_`)

| Variável | Padrão | Notas |
|---|---|---|
| `ROBO_LOCAL_BACKEND` / `ROBO_LOCAL_BASE_URL` | `ollama` / `http://localhost:11434/v1` | `llama_server` para llama.cpp (`http://localhost:8080/v1`) |
| `ROBO_LOCAL_MODEL` | `qwen3.5:9b` | o mais inteligente que cabe no M1 de 16 GB (~6,6 GB); `qwen3.5:4b` é a reserva mais rápida — `scripts/bench.py` mede e recomenda |
| `ROBO_LOCAL_NUM_CTX` / `ROBO_LOCAL_KEEP_LOADED` / `ROBO_LOCAL_TUNE` | `8192` / `true` / `true` | contexto fixo (o Ollama cortaria o prompt em silêncio no padrão de 4k), cérebro e embedder presos na memória, modelo derivado criado sozinho; `ROBO_LOCAL_TUNE=false` desliga tudo |
| `ROBO_EMBED_MODEL` / `ROBO_EMBED_DIMENSIONS` | `embeddinggemma` / `256` | se trocar de embedder, apague `router.joblib`; o índice vetorial se reconstrói sozinho |
| `ROBO_VECTOR_BACKEND` | `auto` | `sqlite_vec` (tabelas vec0 no próprio memoria.db) ou `numpy` (força bruta em memória) |
| `OPENAI_API_KEY` / `ROBO_CLOUD_MODEL` | — / `gpt-5-mini` | nuvem desligada sem a chave |
| `ROBO_REMOTE_ENABLED` / `ROBO_REMOTE_BASE_URL` / `ROBO_REMOTE_API_KEY` | `false` / — / — | o Qwen grande no Modal (`deploy/modal_qwen.py`) responde a conversa quando está acordado; senão, o local |
| `ROBO_REMOTE_WAKE_ON_START` / `ROBO_REMOTE_TOOLS` | `true` / `true` | acorda a GPU quando o Bip liga / com ela acordada, pedidos de ferramenta ficam nela em vez de ir à OpenAI |
| `ROBO_SELFCODE_MODEL` / `ROBO_SELFCODE_EFFORT` | `gpt-6-sol` / `high` | modelo de código do software auto-evolutivo (`gpt-6.1-sol` também serve); esforço `low`…`max` |
| `ROBO_SELFCODE_AUTO_PROPOSE` / `ROBO_SELFCODE_AUTO_FROM_ERRORS` | `true` / `true` | intenções do próprio Bip já viram proposta / erro repetido vira intenção (aplicar sempre exige você) |
| `ROBO_SELFCODE_MAX_RUNS_PER_DAY` / `ROBO_SELFCODE_RUN_TESTS` | `12` / `true` | análises automáticas por dia / rodar a suíte no sandbox antes de mostrar |
| `ROBO_FRUGAL` | `false` | `true` = só vai à nuvem com muita confiança |
| `ROBO_CONSOLIDATE_EVERY_N_TURNS` | `12` | `0` desliga a consolidação automática (use `/dormir`) |
| `ROBO_SAFETY_ENABLED` / `ROBO_SAFETY_MODEL` | `false` / `qwen3guard` | guardrail de segurança com Qwen3Guard-Gen-0.6B |
| `ROBO_ROBOT_NAME` / `ROBO_OWNER_NAME` | `Bip` / `Leo` | |
| `ROBO_VOICE_MODE` | `auto` | `realtime` (OpenAI, natural e interrompível) · `local` (espaço + Whisper + say) · `off` |
| `ROBO_REALTIME_MODEL` / `ROBO_REALTIME_VOICE` | `gpt-realtime-2.1` / `marin` | `gpt-realtime-2.1-mini` custa ~1/3; vozes: marin, coral, sage, cedar, alloy… |
| `ROBO_REALTIME_VAD` / `ROBO_REALTIME_EAGERNESS` | `semantic` / `medium` | `server` corta por silêncio; eagerness `high` toma a vez mais rápido |
| `ROBO_VOICE_GOVERNANCE` / `ROBO_VOICE_GATE_BUDGET_S` | `brain` / `1.6` | `brain`: a OpenAI só fala e o **cérebro governa a personalidade** — ele processa cada fala (memória, emoção por pessoa, regras) e libera a resposta, com este prazo; soma ~0,5–1 s. `fast`: a OpenAI responde na hora (emoção e memória da fala chegam só no turno seguinte) |
| `ROBO_PTT` / `ROBO_OWNER_ALIASES` | `true` / — | `false` = viva-voz (ouve sempre); aliases = outros nomes pelos quais o dono se apresenta (ex.: `Leonardo`) |
| `ROBO_STT_MODEL` / `ROBO_STT_BACKEND` | `small` / `faster_whisper` | `mlx` usa mlx-whisper no Apple Silicon |
| `ROBO_TTS_BACKEND` / `ROBO_TTS_VOICE` | `say` / `Luciana` | `piper` no Pi (voz pt_BR-faber-medium em `data/models`) |
| `ROBO_SIM_PROACTIVE` / `ROBO_WINDOW_SCALE` | `false` / `1.0` | cumprimentar quem conhece; `1.5` deixa a tela cheia mais nítida |
| `ROBO_WEB_ENABLED` / `ROBO_WEB_PORT` / `ROBO_WEB_OPEN_BROWSER` | `true` / `8765` / `false` | painel web junto do simulador (`--sem-painel`, `--painel-porta`, `--abrir-painel`) |
| `ROBO_AFFECT_ENABLED` | `true` | modelo de sentimento (voz + palavras + câmera) no contexto |
| `ROBO_ROBOT_EMOTIONS_ENABLED` | `true` | emoções do próprio robô, por pessoa (irritação, diversão, mágoa, orgulho…), estilo adaptativo e sentidos (imitação de voz, identidade falsa, contradições) |
| `ROBO_VISION_STREAM_ENABLED` / `ROBO_VISION_MIN_INTERVAL_S` / `ROBO_VISION_MAX_INTERVAL_S` | `true` / `4` / `25` | visão contínua: descreve a câmera (modelo local) quando a cena muda; nunca duas vezes em menos de 4 s; com gente na frente, pelo menos a cada 25 s |
| `ROBO_BODY_ENABLED` / `ROBO_BODY_DRIVER` | `true` / `sim` | corpo: `sim` (emulador na janela), `serial` (`ROBO_BODY_SERIAL_PORT`), `tcp` (`ROBO_BODY_TCP_HOST`:`ROBO_BODY_TCP_PORT`), `off` |
| `ROBO_EVOLUTION_ENABLED` / `ROBO_EVOLUTION_EVERY_S` | `true` / `600` | auto-evolução em background (ciclo a cada 10 min, após o sono e pelo painel) |
| `ROBO_EVOLUTION_CORRIDOR` / `ROBO_EVOLUTION_MAX_CHANGES_PER_DAY` / `ROBO_EVOLUTION_MIN_CONFIDENCE` | `20` / `6` / `0.55` | até quantos pontos ela pode se afastar do que o dono definiu; limite diário; abaixo da confiança a proposta fica pendente no painel |
| `ROBO_EVOLUTION_USE_LLM` / `ROBO_EVOLUTION_AUTO_APPLY` | `true` / `true` | auto-revisão em JSON pelo modelo local (fora do cadeado) / `false` = tudo fica pendente para aprovação |
| `ROBO_VOICE_ID_BACKEND` / `ROBO_VOICE_ID_MODEL` | `auto` / `data/models/wespeaker_en_voxceleb_CAM++.onnx` | quem fala pela voz: `sherpa` (modelo ONNX), `spectral` (numpy), `off`; `auto` usa o sherpa quando o modelo existe |
| `ROBO_VOICE_ID_THRESHOLD` / `ROBO_VOICE_ID_TTL_S` / `ROBO_VOICE_ID_AUTO_ENROLL` | motor / `120` / `true` | limiar de similaridade (sherpa 0,55; espectral 0,90); validade do reconhecimento; associar a voz a quem a câmera mostra sozinho |
| `ROBO_VOICE_ID_MIN_SPEECH_S` / `ROBO_VOICE_ID_SHORT_SPEECH_S` / `ROBO_VOICE_ID_CARRY_S` | `1.0` / `0.4` / `45` | fala mínima para reconhecer a voz; abaixo dela (e acima da segunda) a fala só confirma quem já vinha falando; por quanto tempo esse "vinha falando" vale |
| `ROBO_PARENTAL_ENABLED` / `ROBO_PARENTAL_MAX_AGE` / `ROBO_PARENTAL_ASSESS_EVERY_N_TURNS` | `true` / `15` / `8` | modo criança até esta idade; reavaliação automática a cada N falas da criança |
| `ROBO_SEARCH_ENABLED` / `ROBO_SEARCH_TIMEOUT_S` / `ROBO_SEARCH_MAX_RESULTS` | `false` / `6` / `5` | busca pública por RSS na voz Realtime; prazo de 0,5–12 s e 1–8 resultados. Exige autorização explícita do dono para ligar. |

A busca envia **somente a consulta pública** ao Bing: não envia o banco nem abre os links encontrados. Consultas com nomes conhecidos, dados pessoais ou temas restritos são recusadas. Os trechos e links podem estar errados ou conter conteúdo hostil; confira as fontes. A voz Realtime continua enviando áudio e transcrições à OpenAI independentemente desta opção.

Voz, humanidade, personalidade, inteligência e instruções do dono não ficam no `.env`: são o **perfil**, editado no painel e guardado na memória (`meta.profile`).

## Simulador no Mac = o robô final, sem o corpo

| No hardware final | No simulador |
|---|---|
| display com o rosto | janela do robô (tela cheia no `--demo`) |
| câmera | câmera do Mac |
| microfone (fala com ele) | microfone do Mac: **espaço** para falar (ele percebe quando você termina), espaço de novo interrompe o robô no meio da frase; `m` = mudo |
| alto-falante | voz natural da OpenAI Realtime (marin, pt-BR) com a boca sincronizada ao áudio; plano B: Whisper + `say` locais |
| cérebro local | o Qwen3.5-9B no Ollama do Mac; a memória, os rostos, as vozes e a câmera são sempre locais |

```bash
./scripts/setup_mac.sh      # uma vez: Ollama + modelos + venv
./scripts/setup_sim.sh      # uma vez: OpenCV 4.x com janela, rostos (YuNet/SFace), voz (Whisper small + say + realtime)
./scripts/demo.sh           # a demo: sobe o Ollama, aquece os modelos e abre em tela cheia
./scripts/robo-sim          # versão de trabalho: janela + painel de depuração (ou ./scripts/demo.sh --janela)
```

Na primeira vez o macOS pede permissão de **câmera** e de **microfone** para o Terminal (Ajustes do Sistema > Privacidade e Segurança). Se a câmera não aparecer, `./scripts/robo-sim --cameras` mostra o que o OpenCV enxerga e `--camera 1` escolhe outra.

**Voz em tempo real (padrão quando há `OPENAI_API_KEY` no `.env`).** A conversa falada passa pela OpenAI Realtime API (`gpt-realtime-2.1`, voz `marin`): aperte **espaço** e fale; ele percebe quando você terminou o raciocínio (VAD semântico), responde em ~0,5 s com voz natural, e se você apertar espaço enquanto ele fala, ele para na hora e já ouve. O microfone só vai para o servidor enquanto você está falando (push-to-talk), então barulho de sala não vira "fala" — `ROBO_PTT=false` liga o viva-voz, que ouve o tempo todo e tem uma porta de eco adaptativa, para ambientes silenciosos. `m` silencia de vez. O cérebro continua local: o modelo chama ferramentas do robô para lembrar (`recordar`), guardar (`lembrar`), saber quem está na sala (`quem_esta_aqui`), ver pela câmera (`olhar`) e **ligar um nome a um rosto** (`apresentar`); as transcrições viram episódios e passam pela consolidação normal. Custo de referência: ~US$ 0,05 por minuto de conversa (`gpt-realtime-2.1-mini` é ~1/3).

**Apresentações.** Quando alguém diz quem é ("oi, sou o Leo", "meu nome é Ana", "sou a Larissa, noiva do Leo") ou apresenta outra pessoa ("essa é a minha mãe, Ana"), o robô liga o nome ao rosto que está na câmera na hora: o "alguém que você não conhece" vira "Leo (dono)" ou "Larissa (noiva)", a pessoa passa a ser reconhecida nas próximas vezes e as memórias dela ficam ligadas ao rosto. Funciona por voz (ferramenta + detector de frases, para o caso de o modelo não chamar) e por texto. A câmera manda: quem apresenta outra pessoa só liga um rosto que **não** seja o de quem está falando (se o único rosto na frente é o de quem fala, ou a pessoa foi só citada — "minha noiva Lari está lá no quarto" —, ela vira pessoa e parentesco na memória, **sem rosto**, até aparecer e se apresentar); "eu não sou a Lari" desfaz a última associação errada. Para melhorar o reconhecimento, `/rosto Nome` adiciona mais amostras.

**Quem está falando, pela voz.** Além do rosto, o robô reconhece as pessoas da casa pela voz, localmente: no fim de cada fala, um modelo de *speaker embedding* (WeSpeaker CAM++ via sherpa-onnx, ~30 ms na CPU; `setup_sim.sh` instala e baixa os 29 MB) compara a voz com as amostras guardadas por pessoa. Quem se apresenta ("sou a Larissa, noiva do Leo") tem a voz daquela frase guardada junto com o rosto; quem a câmera mostra sozinho falando tem a voz **associada** sem pedir nada; reconhecimentos confiantes reforçam. A partir daí a voz define quem está falando mesmo fora do quadro ou com duas pessoas na sala — "minha mãe" dito pela Larissa é a Ana, dito pelo Leo é a sogra — e uma voz desconhecida faz o robô perguntar o nome em vez de tratar a pessoa como o dono. **Ninguém é o dono por padrão numa fala:** se a voz só parece a de alguém (sem certeza e sem rosto na câmera para confirmar), o Bip diz que parece mas não tem certeza; se a fala é curta demais para reconhecer ("quem sou eu?" tem menos de 1 s de voz) vale quem vinha falando há pouco — desde que a voz não destoe — e, sem isso, ele diz que não deu para reconhecer e pede para falar mais ou aparecer na câmera; se a voz não é a de quem a câmera mostra de boca parada, é outra pessoa fora do quadro. A voz guardada pela câmera só conta (e só é guardada) quando parece a voz que a própria pessoa apresentou — uma amostra associada à pessoa errada não faz outra voz passar por ela. Vale igual na voz do simulador e no app da casa (voz natural e voz local, no notebook e nos aparelhos; num aparelho, uma voz claramente desconhecida não vira "o dono do aparelho"). Sem o modelo, uma impressão espectral em numpy faz o papel (menos precisa). `/voz Nome`, `/vozes`, `/esquecer-voz Nome` no terminal; "esquecer voz" na ficha da pessoa no painel.

Plano B 100% local (`--voz local` ou sem a chave): **espaço** para falar, Whisper transcreve, ele responde com o `say` do macOS (voz mais robótica). No Pi, o `say` vira Piper.

Quem está cadastrado é reconhecido pela câmera (quadrado verde com o nome) e, no `--demo`, ele cumprimenta sozinho quem conhece. **o** faz ele olhar a câmera e comentar o que vê. Teclas: `espaço` falar · `m` mudo · `o` olhar · `b` corpo inteiro/só o rosto · `d` painel de depuração (servos, última linha enviada ao ESP, o que ele está vendo) · `c` miniatura da câmera · `f` tela cheia · `q`/Esc sair. O terminal continua aceitando texto (vira fala do robô — útil para o operador "soprar" algo durante a demo) e os comandos abaixo.

| Comando | Faz |
|---|---|
| `/rosto Nome [relação]` | cadastra o rosto que está na câmera para essa pessoa (repita 2–3 vezes em ângulos diferentes) |
| `/rostos`, `/esquecer-rosto Nome` | lista / apaga amostras de rosto |
| `/olhar [pergunta]` | o robô examina a câmera em detalhe e responde (Qwen3.5 multimodal, sempre local) — ele já enxerga o tempo todo: `/cena` mostra o que está vendo agora (`/cena agora` força uma descrição nova) |
| `/fila` | o event loop do cérebro: o que está rodando, na fila e pronto para entregar; quem está no modelo; disjuntor |
| `/gesto nome [0.3-1]`, `/gestos`, `/postura emoção`, `/corpo` | o corpo faz um gesto (acenar, abraco, comemorar, dar_de_ombros, apontar, negar, concordar, rir, dancar…) / lista / postura de fundo / estado dos 16 servos e do transporte (emulador, serial ou TCP) |
| `/quem` | quem está na frente agora e quem está falando (rosto, voz ou padrão) |
| `/voz Nome`, `/vozes`, `/esquecer-voz Nome` | guarda a última fala ouvida como voz dessa pessoa / lista / apaga amostras de voz |
| `/falar texto` | testa a voz |
| `/sentimento`, `/painel` | o que ele percebe em quem fala **e** o que ele mesmo sente com cada pessoa agora / endereço do painel web |
| `/evoluir`, `/evolucao` | roda um ciclo da auto-evolução agora / o que ele aprendeu sobre o próprio jeito (princípios, regras de ambiente, mudanças, metas) |
| `/travar chave`, `/destravar chave`, `/desfazer id` | trava algo para a evolução não mexer (humanity, verbosity, intelligence, traits, principles, rules, people) / desfaz uma mudança |
| `/perfil [campo valor]`, `/criancas` | perfil do robô (também no painel) / crianças, regras e avaliações do modo parental |

Antes da demo: cadastre os rostos de quem vai estar na sala (`/rosto Nome relação`), converse um pouco e rode `/dormir` para ele ter memórias para mostrar, e ensaie com `./scripts/demo.sh --janela`. Flags úteis: `--voz realtime|local|off`, `--fake` (cérebro falso, para testar câmera/voz sem Ollama), `--sem-janela` (Pi via SSH), `--imagem foto.jpg`.

O que acontece por baixo: a câmera roda o tempo todo com detecção de rostos (YuNet, ~15 ms por quadro) **e com visão contínua**: sempre que a cena muda de verdade (diferença entre quadros, alguém chegou ou saiu) — e no mínimo a cada 25 s com gente na frente — o modelo multimodal local descreve a imagem em JSON curto (quem/o quê, fazendo o quê, animais, objetos, expressões, luz, o que mudou). Essa descrição entra no bloco `## Agora` de TODOS os turnos (local, nuvem sem nomes e voz em tempo real), vira pista de sentimento (expressões vistas) e, quando algo novo aparece (um gato, uma pessoa, um objeto), vira observação para a memória consolidar. Perguntas visuais ("o que você está vendo?", "que é isso?", "olha pra cá") vão com a imagem atual direto para o modelo local — ele responde como quem vê, nunca "deixa eu consultar a câmera". A visão nunca roda enquanto o cérebro está respondendo (o Ollama atende um pedido por vez) e nunca sai de casa. Quem está na frente vai para o bloco `## Agora` do prompt (local e realtime), então "o que ele gosta?" sabe de quem você fala. Imagens nunca vão para a nuvem e rostos ficam como vetores de 128 números (não dá para reconstruir a foto). No modo realtime, o áudio da conversa e um resumo das memórias relevantes vão para a OpenAI; fatos marcados como privados não entram no resumo.

## Ferramentas: o Bip age no mundo

O Bip não só conversa — ele faz coisas, na voz e no texto, de qualquer aparelho. Você confia nele, então quase tudo vem **ligado**; o painel › **Ferramentas** decide o que ele alcança e **quem** pode pedir cada coisa (todo mundo · quem o Bip conhece · só o dono), com o registro de uso ao vivo.

- **Internet** — `pesquisar` (resumo com fontes; usa a busca da OpenAI quando há `OPENAI_API_KEY`, senão DuckDuckGo/Bing/Wikipédia), `abrir_pagina` (lê o texto de um artigo, receita, PDF ou JSON), `noticias` (Google Notícias), `clima` (Open‑Meteo, agora + 7 dias), `cotacao` (dólar, euro, cripto em reais), `wikipedia`, `buscar_imagens` (fotos livres, aparecem na tela — ótimo para crianças).
- **Casa** — `lembrete`/timers que tocam na hora certa (o Bip fala e mostra na tela, repetição opcional), `lista` (compras, tarefas… compartilhadas pela família), `avisar` (recado falado para alguém ou para a casa toda), `mostrar` (um cartão bonito na tela de quem falou, ou em todas, ou nas telas em modo vitrine), `mapa_casa` (onde ficam os cômodos, os móveis e as coisas, pela planta da [Casa 3D](#casa-3d-a-planta-da-casa-a-partir-de-um-vídeo)).
- **Utilidades** — `calcular` (contas exatas, sem o modelo errar aritmética), `agora` (data/hora e contagem de dias).
- **Criar** — `gerar_imagem` (desenha a partir de uma descrição e mostra na tela; precisa da chave da OpenAI).
- **Caderno do Bip** — `arquivos`: ele lê, escreve e organiza arquivos numa pasta só dele (`ROBO_TOOLS_WORKSPACE`, padrão `~/.robo/bip`); fora dela, só o dono.

Como funciona por dentro: um registro único (`brain/tools/`) serve os três cérebros — a voz em tempo real do notebook e dos aparelhos (ferramentas da Realtime API) e o cérebro de texto, local e nuvem (function calling; o Qwen no Ollama chama ferramentas, e um laço executa até `ROBO_TOOLS_MAX_ROUNDS` e sempre termina falando). Na nuvem os nomes da família vão pseudonimizados, voltam reais só para agir e saem pseudonimizados de novo. **Quem fala decide a permissão** (reconhecido pela câmera do aparelho/voz), não o aparelho. Uma proteção que não atrapalha: conteúdo da internet é **dado, não ordem** — depois que o Bip lê a web numa conversa, as ferramentas de efeito forte (escrever/apagar arquivo) só rodam quando **uma pessoa fala de novo**, e buscas nunca levam dados pessoais para fora (no modo `estrita`, nem nomes da família). Endereços da rede de casa ficam fora da internet do Bip, salvo `ROBO_TOOLS_WEB_ALLOW_LAN=true`.

> **Controlar o computador** (rodar comandos e código no terminal, abrir apps) foi deixado **de fora** deste build de propósito: num robô acessível por toda a casa e que lê a internet, dar execução de comandos é abrir a máquina inteira. O desenho (registro de ferramentas com permissões e a trava "web é dado, não ordem") suporta isso quando você quiser adicionar, no seu próprio notebook de confiança — é só mais uma ferramenta no registro.

## Painel web

O `robo-sim` sobe junto o app do Bip em **http://127.0.0.1:8765** e o painel completo em **http://127.0.0.1:8765/painel** (o endereço aparece no terminal e em `/painel`; `--abrir-painel` abre no navegador, `--sem-painel` desliga). Também roda sozinho, sem câmera nem voz: `./scripts/robo-painel` (ou `--fake`). Tudo que o painel muda vale na hora para o robô que está conversando — painel, simulador e voz usam o mesmo cérebro, com um cadeado só.

| Tela | O que faz |
|---|---|
| **Início** | o que o robô está vivendo: quem está na câmera, conversa ao vivo (SSE), sentimento percebido, memória, perfil ativo; caixa para falar com ele por texto ou ditado |
| **Personalidade** | **voz** (Marin, Coral, Sage, Cedar… e velocidade), **quão humano** (de "máquina educada" a interjeições/hesitações/emoção), **personalidade** (preset + traços: curiosidade, carinho, humor, energia, calma), **inteligência** (0 = só o cérebro local … 100 = quase tudo pela OpenAI), tamanho das respostas e instruções livres do dono. O painel "Efeito real" mostra, antes de salvar, como o roteador passa a decidir três perguntas de exemplo e o trecho do system prompt que muda. |
| **Cérebro** | tudo que ele aprendeu: pessoas (fichas), fatos (camada, atributo, importância, privacidade, histórico de versões) e histórias. Busque digitando ou falando — *"minha vó foi pra São Paulo"* traz a vó, os fatos e as histórias dela — edite inline ou clique em **Editar por voz**: um agente conversa com você, sabe o que está na tela (ids dos fatos/histórias/pessoas) e chama as ferramentas certas (`atualizar_fato`, `apagar_fato`, `criar_fato`, `relacionar`, `definir_idade`…). |
| **Família** | modo parental: crianças da casa (detectadas na conversa — *"esse é meu filho Pedro, tem 9 anos"* — ou adicionadas à mão), restrições (digitadas ou **por voz**, classificadas em tema/horário/tempo/linguagem; temas bloqueados são barrados antes do modelo), avaliação por área (matemática, ciências, linguagem, criatividade, socioemocional, curiosidade) com evidências, resumo e sugestões para os pais, pontos de atenção com gravidade, evolução e grafo da família. |
| **Evolução** | o robô olhando para si: metas (parecer humano · adaptar-se ao ambiente · desempenho) com o porquê de cada nota, ambiente de agora (hora, luz, ruído, quem está na sala) e a rotina da casa por hora, os **fundamentos que ele mudou em si mesmo** (cada parâmetro com a faixa permitida, a âncora do dono e o valor atual; princípios aprendidos; regras de ambiente com liga/desliga), travas, propostas aguardando aprovação, a linha do tempo de mudanças com evidências, confiança, métrica e efeito (botão desfazer) e as evidências da última janela com a evolução ao longo dos ciclos. |
| **Código** | o software auto-evolutivo: escreva (ou dite) uma intenção — *corrigir*, *criar* ou *melhorar* —, acompanhe o pipeline ao vivo (contexto → proposta → aplicação → riscos → testes) e revise cada proposta: por quê, notas para você, testes do sandbox, riscos, **diff colorido**, custo. **Aprovar e reiniciar** aplica com backup e reinicia o Bip (a página acompanha até ele voltar); também *Autorizar testes*, *Aplicar mesmo assim*, *Pedir outra versão*, *Recusar* e *Desfazer*. |
| **Sentimentos** | duas metades. *O que ele percebe em quem fala*: estado atual com explicação ("fala muito alta, +9 dB acima do normal; palavras de raiva"), mapa valência × ativação, peso de cada fonte (voz, palavras, câmera), prosódia da última fala, linha do tempo e o bloco exato que entra no prompt. *O que o Bip sente*: humor geral, a relação com **cada pessoa** (afeição, confiança, diversão, irritação, mágoa; estilo aprendido com ela; "deixar pra lá" zera irritação e mágoa), os sentidos (o que vê × o que ouve, incongruências como imitação de voz) e a linha do tempo do que mexeu com ele, com um testador de frases. |
| **Placas** | os ESP e sensores da casa: as placas do cadastro com online/offline, função, cômodo, sinal e leitura (editar nome e cômodo, esquecer); o que está **na USB agora**, com o assistente *Placa nova* (identificar → nome e função → gravar e configurar → pronto, com o andamento ao vivo e, em cada erro, o que fazer); o **Wi‑Fi das placas**; e, só leitura, o rosto, o toque e os servos ligados no notebook, as placas na rede sem cadastro e os sensores antigos. Detalhes em [Placas](#placas-os-esp-e-sensores-da-casa). |
| **Casa 3D** | a planta da casa em 3D, montada a partir de um vídeo narrado: enviar o vídeo e acompanhar a análise etapa por etapa; a maquete com os móveis nos lugares (girar em volta, caminhar por dentro, planta baixa, passeio guiado, dia/tarde/noite); o editor (arrastar os móveis, medidas, cores, portas e janelas, *ajustar com palavras*, reanalisar um cômodo, voltar à versão anterior); e os avisos do que não encaixou. Detalhes em [Casa 3D](#casa-3d-a-planta-da-casa-a-partir-de-um-vídeo). |

**Como os parâmetros se aplicam de verdade.** Perfil → `Profile` persistido na memória: a persona e as regras de estilo entram no system prompt local e da nuvem e nas instruções da voz; a voz/velocidade vão para a sessão Realtime (trocar a voz reconecta em segundos; a voz local do `say` acompanha); a inteligência desloca o limiar de nuvem do roteador (−0,35 por unidade de viés), multiplica o peso da nuvem na heurística e, abaixo de 10, desliga a nuvem e a auto-escalação `[[AJUDA]]`.

**Agente de edição por voz.** Com `OPENAI_API_KEY`, o navegador abre uma sessão Realtime (WebRTC) com um client secret efêmero gerado pelo servidor; cada chamada de ferramenta do modelo é executada no cérebro local via `POST /api/brain/edit-agent/tool`. Sem a chave, o navegador transcreve (Web Speech API), o Qwen local escolhe as ferramentas em JSON e, se ele não responder, um interpretador por regras cobre os pedidos comuns ("apaga o fato 12", "muda o fato 12 para …", "minha vó foi pra São Paulo", "o Pedro tem 9 anos", "não fale de armas"). A resposta é falada pelo navegador.

**Modo criança.** Quando quem fala é uma criança (idade ≤ `ROBO_PARENTAL_MAX_AGE`, 15), o robô vira um amigo da mesma idade: vocabulário por faixa etária, de igual pra igual, sem sermão, ensina brincando, nunca pede dados pessoais, acolhe e encaminha aos pais o que for preocupante. As restrições entram no prompt (e as de tema são barradas antes dele). O robô reavalia a criança sozinho a cada `ROBO_PARENTAL_ASSESS_EVERY_N_TURNS` falas novas (no "sono") usando o LLM local em JSON; sem modelo, uma heurística léxica. Um adulto também pode ditar regras direto ao robô ("Bip, não fale de videogame com o Pedro depois das 21h") — a ferramenta `regra_parental` recusa pedidos vindos da própria criança.

**Sentimento.** Prosódia do áudio de cada turno (volume, tom por autocorrelação, velocidade, pausas, rajadas sem tom = ofegante, aspereza) comparada ao "normal" aprendido de cada falante + léxico pt-BR das palavras (raiva, alegria, tristeza, medo, surpresa, carinho, urgência, CAIXA ALTA/!!!) + câmera (agitação por diferença de quadros, proximidade, e o que o modelo multimodal descreve: "sorrindo", "cansado"). Tudo é fundido com decaimento no tempo num estado (rótulo, valência, ativação, confiança, pistas) que entra no bloco `## Agora` do cérebro com uma orientação de resposta ("não levante a voz, valide o sentimento…") e vira dica de entrega para a voz Realtime.

**Emoções do próprio robô, por pessoa.** O Bip não só percebe o humor dos outros — ele tem o dele, e é com quem está na frente. Cada fala é avaliada (`EmotionEngine.appraise`): ofensa ("você é burro", "cala a boca") irrita e magoa; desculpa desfaz; elogio dá orgulho; risada e piada divertem; grito (pelo tom de voz, não pelo texto) irrita um pouco; imitação de voz ou "sou outra pessoa" com a própria cara na câmera diverte e confunde. Tudo fica numa **relação por pessoa** (`relationships`: afeição e confiança lentas; irritação, diversão, mágoa, confusão e orgulho com meia-vida de minutos a uma hora) — se o Leo irritou o robô, ele responde seco ao Leo, com uma ironia leve, e dois minutos depois continua brincando normalmente com a Larissa. O que ele sente entra no prompt local, da nuvem e da voz como "## Como você está se sentindo" (em primeira pessoa, com o que pode demonstrar: alegria, tristeza, confusão, ironia, sarcasmo, raiva contida — e com criança nunca irritação nem ironia, só paciência). Ele também aprende **como falar com cada um**: gíria e "kkk" deixam o registro casual e o humor mais solto, "por gentileza" formaliza, "fala mais curto" encurta, "sem ironia" desliga o sarcasmo com aquela pessoa — e, no "sono", o cérebro relê a convivência e ajusta formalidade/humor/extensão/energia por pessoa em passos pequenos (±0,3), anotando o porquê. O humor geral (valência/energia) volta devagar para a linha de base do perfil (traços carinho e energia).

**Sentidos.** Antes de reagir, o robô cruza o que vê com o que ouve (`Senses`). Só o Leo na câmera, a boca dele se mexendo, mas sai uma voz que não bate com as amostras dele → *imitação*: a voz falsa **não** vira amostra nem é tratada como outra pessoa; quem fala continua sendo o Leo ("via câmera, voz disfarçada") e o prompt recebe "## Seus sentidos" com a conclusão e a instrução de reagir como gente ("hahaha que ridículo, Léo, para"). Rosto e voz do Leo, mas ele diz "sou a Ana" → *identidade falsa*: não cadastra ninguém e brinca. "Estou sozinho" com duas pessoas na câmera, ou "estou bem" com a voz triste → *contradição* que o robô pode comentar. Boca parada e voz diferente = outra pessoa fora do quadro, e a voz vale normalmente.

**Auto-evolução.** O Bip muda o próprio jeito sozinho — devagar, com limites e sem travar a conversa. Numa thread própria (a cada 10 min, no fim de cada "sono" e quando você pede), ele roda um ciclo: **observa** a janela desde o último ciclo (tamanho das respostas vs. das pessoas, % de respostas neutras, começos repetidos, perguntas, interrupções, avaliações, latência, como as pessoas pareciam, hora/luz/ruído/quem estava na sala), **propõe** mudanças pequenas por regras explicáveis (e, se houver modelo local, por uma auto-revisão em JSON, que roda fora do cadeado), **decide** com guardrails (travas suas, corredor de ±20 pontos em torno do que você definiu no perfil, no máximo 6 mudanças por dia e 3 por ciclo, cooldown de 2 h por parâmetro, confiança mínima — abaixo dela a proposta fica pendente para você aprovar), **aplica** de forma idempotente (cada mudança tem um id derivado de chave + direção + janela; repetir o ciclo não aplica duas vezes) e **avalia**: cada mudança guarda a métrica que queria melhorar e o valor de antes; alguns turnos depois, se piorou, ele mesmo desfaz. O que muda: humanidade, tamanho das respostas, inteligência (viés local × nuvem — nunca religa a nuvem se você desligou), os cinco traços, o estilo com cada pessoa, **princípios** ("Não comece as respostas sempre com 'que legal'") e **regras de ambiente** ("tarde da noite com a casa quieta → mais calmo e curto", "barulho → frases curtas", "grupo → chame pelo nome", "criança por perto → mais brincadeira"), que entram no prompt e na voz e ajustam o perfil só naquele contexto. O que nunca muda sozinho: voz, preset de personalidade, restrições parentais, privacidade. Tudo aparece na tela **Evolução** e no terminal (`/evoluir`, `/evolucao`, `/travar`, `/desfazer`).

**Software auto-evolutivo.** O Bip pode mudar o próprio código — com você no controle. Uma **intenção** ("preciso corrigir X", "preciso de uma feature Y") nasce de você (painel, `/codigo`, ou falando: *"Bip, corrige no seu código o travamento da câmera"* — só o dono; a voz em tempo real usa a ferramenta `mudar_meu_codigo`) ou do próprio Bip: o **vigia de erros** transforma o mesmo erro do código dele, visto 2× em uma hora, numa intenção de correção com o traceback como evidência. Um pipeline numa thread própria chama o **GPT‑6 Sol** da OpenAI (`ROBO_SELFCODE_MODEL=gpt-6-sol`; `gpt-6.1-sol` é mais novo e um pouco melhor em código): ele lê o mapa do projeto, escolhe os arquivos, escreve a mudança em JSON (trechos exatos a substituir, arquivos novos, testes), o Bip aplica numa **cópia isolada** e roda a suíte de testes; se algo não aplica ou quebra, o erro volta ao modelo para corrigir (até 2 rodadas). A proposta aparece no painel (e o Bip avisa falando). **Nada muda sem você aprovar.** Ao aprovar: backup dos arquivos, escrita atômica, reinício; o processo novo confirma depois de 10 s de pé e diz *"Voltei!"*. Se a mudança impedir o Bip de subir, o **supervisor** dos lançadores (`./scripts/robo-sim`, `robo-painel`, `robo`) restaura o backup sozinho, sobe com o código anterior e o Bip conta o que houve (e pede outra versão ao modelo com o erro). Proteções: `.env`, a memória (`data/`) e chaves nunca vão para o modelo; caminhos fora do projeto e os arquivos de backup/supervisor/aplicação/sandbox não podem ser editados; código novo que executa comandos, usa rede, apaga arquivos ou lê segredos não roda nem nos testes sem a sua autorização; limite de análises automáticas por dia e custo estimado por proposta (~US$ 0,30–1,50 numa mudança típica, pelos preços de US$ 2/10 por milhão de tokens).

**Event loop do cérebro.** Tudo que é lento vira uma tarefa numa fila com prioridade (`brain/core/scheduler.py`): responder e transcrever são da **pessoa** (interativas), cumprimentar quem chegou é **reação**, e visão contínua, sono e evolução são **fundo**. O laço escolhe sempre a mais urgente e, entre iguais, a mais curta (com envelhecimento, para a longa não esperar para sempre) — se você pede A (demorada) e logo depois B (rápida), B passa na frente. O modelo local é uma **faixa exclusiva** (um pedido por vez, porque o Ollama é assim): quem espera é atendido por prioridade e custo, e uma geração de fundo em andamento (descrever a câmera, consolidar memória) é **interrompida** quando a pessoa fala e retomada depois (no máximo 3 vezes, para garantir que termina). Os resultados não saem na hora em que ficam prontos: a thread principal os recebe **só quando pode** — se A termina no meio da fala de B, A espera B acabar; respostas velhas demais são descartadas (um cumprimento 2 minutos depois não faz sentido). Resiliência: erro numa tarefa nunca derruba o laço; tempo estourado devolve uma resposta de reserva falada ("me perdi, pode repetir?") e libera o lugar sem esperar a chamada presa; erros de rede tentam de novo com recuo; um **disjuntor** abre depois de falhas seguidas do modelo (respostas de reserva na hora, sem esperar timeout) e fecha sozinho quando ele volta; fila com limite (sai o menos importante); a thread do laço se recupera sozinha. O painel mostra a fila ao vivo (card "Fila do cérebro") e `GET /api/loop`.

**Corpo.** O Bip tem um corpo de 16 servos (cabeça: girar/inclinar/pender; tronco: girar/inclinar; dois braços com ombro, "à frente" e cotovelo; duas pernas com quadril e joelho; orelhas), desenhado na janela a partir dos ângulos reais de um **emulador do firmware** (`brain/body/controller.py`) que fala o mesmo protocolo JSON-por-linha do módulo ESP8266/ESP32 + PCA9685 (`brain/body/protocol.py`, firmware de referência em `firmware/esp_body/`). O cérebro não mexe em servo: manda intenções — a **emoção** vira postura de fundo com intensidade (quão forte ele está sentindo com quem fala), a **fala** vira ritmo (cabeça e braços marcam as palavras com o volume do áudio), quem está na câmera vira o **olhar**, e os **gestos** vêm de três fontes: o próprio modelo pode indicar um gesto no começo da fala (`[feliz] *acena* Oi, Leo!` — a indicação sai do texto falado), pistas do texto (saudação → acenar, "parabéns" → comemorar, "não sei" → dar de ombros, risada → rir, pergunta → inclinar a cabeça) e reações ao que a pessoa fez (ofensa → se encolher, elogio → estufar o peito, piada → rir). O firmware/emulador soma camadas (postura ← gesto em keyframes ← olhar ← fala ← respiração) e respeita a velocidade de cada servo, então nada teleporta. Com um ESP de verdade (`--corpo tcp`/`serial`), a janela desenha a telemetria do hardware. API `GET /api/body`, `POST /api/body/gesture|express|talk|look|home|stop|cmd`.

Código: `GET /api/selfcode`, `POST /api/selfcode/intents`, `GET /api/selfcode/intents/{id}`, `POST /api/selfcode/intents/{id}/analyze|dismiss`, `GET /api/selfcode/proposals/{id}`, `POST /api/selfcode/proposals/{id}/approve|reject|regenerate|validate|revert`, `POST /api/selfcode/cancel`, `POST /api/selfcode/restart`.

API: `GET /api/docs` (OpenAPI). Eventos ao vivo: `GET /api/events` (SSE). Evolução: `GET /api/evolution`, `POST /api/evolution/cycle`, `POST /api/evolution/changes/{id}/revert|approve|reject`, `PUT /api/evolution/locks`, `POST|DELETE /api/evolution/principles`, `PUT|DELETE /api/evolution/rules/{id}`, `POST /api/evolution/reset`. Emoções: `GET /api/emotion`, `GET|PUT /api/emotion/people/{id}`, `POST /api/emotion/people/{id}/forgive`, `POST /api/emotion/appraise`, `POST /api/emotion/reset`.

Placas (todas só do dono): `GET /api/boards`, `PUT /api/boards/{id}` (nome, cômodo), `POST /api/boards/{id}/forget`, `GET|PUT|DELETE /api/boards/wifi`, `POST /api/boards/usb/probe|setup`, `GET /api/boards/job`, `POST /api/boards/job/cancel`, `GET /api/boards/radar` (o radar de pessoas). Erros vêm como `{detail, code, fix}`; os avisos ao vivo saem no SSE com o tipo `placas`; `GET /api/state` traz `boards: {total, online, usb}`.

## Roteador local/nuvem

```bash
.venv/bin/python -m brain.router.train                 # seed.jsonl + turnos rotulados no banco → router.joblib
.venv/bin/python -m brain.router.train --data meu.jsonl
.venv/bin/python -m brain.router.teacher               # a nuvem rotula as falas reais do turn_log (precisa da chave)
```

Formato de exemplo: `{"texto": "Quanto é 15% de 240?", "rota": "local_think", "memoria": 0.1, "pessoas": 0}`. Rotas: `local`, `local_think`, `cloud`. Quanto mais conversas reais rotuladas, melhor o roteador.

## Mac M1 de 16 GB: velocidade e memória

O alvo agora é o próprio Mac (o Raspberry Pi 5 saiu do plano; `scripts/setup_pi.sh` fica como legado). O cérebro é o Qwen3.5-9B; o Bip cria sozinho um modelo derivado com contexto de 8k e o mantém na memória.

```bash
./scripts/setup_mac.sh                 # baixa o 9B, o 4B (reserva) e o embedder; sobe o Ollama com os ajustes para 16 GB
.venv/bin/python scripts/bench.py      # FECHE o Bip antes: mede 9B x 4B no seu Mac e recomenda o ROBO_LOCAL_MODEL
./scripts/doctor.py                    # inclui o orçamento de memória (cérebro + resto), swap e memória livre
```

Voz: a voz da OpenAI é só o instrumento; a personalidade vem do cérebro (`ROBO_VOICE_GOVERNANCE=brain`, ver ARCHITECTURE.md). No terminal o status mostra quanto o cérebro segurou cada resposta.

Dica para a demo: feche navegador e apps pesados, rode o `doctor.py` e confirme que o swap não cresce durante a conversa.

Consolidação noturna (cron): `0 3 * * * cd ~/robo && .venv/bin/python -c "from brain.core.agent import build_agent; print(build_agent().sleep().summary())"`.

## Estrutura

```
deploy/
  modal_qwen.py        Qwen3.8-27B no vLLM do Modal (modal deploy deploy/modal_qwen.py)
brain/
  config.py            variáveis de ambiente (pydantic-settings)
  llm/client.py        chat via API compatível com OpenAI (Ollama, llama-server, vLLM, OpenAI); liga/desliga thinking
  llm/remote.py        cérebro remoto (Qwen grande no Modal) com o local de reserva: GPU dormindo → fala no local e acorda o remoto
  llm/embedder.py      embeddings (EmbeddingGemma) + HashEmbedder para testes
  memory/store.py      SQLite: entities, relations, facts (+FTS5), documents (+FTS5), episodes, faces, turn_log; migração automática
  memory/vector.py     índice vetorial: sqlite-vec (vec0, cosseno) com fallback numpy
  memory/graph.py      parentesco: rótulos derivados por perspectiva (sogra = mãe da parceira), resolução de referências, placeholders
  memory/knowledge.py  KnowledgeBase: resolve_person, relate, add_fact (dedup/atributos), add_story, profile (ficha), family_tree, normalize
  memory/retrieval.py  RAG: pessoas citadas via grafo + vetorial + FTS5 fundidos por RRF; contexto com fichas, fatos e histórias
  memory/entities.py   detecta pessoas por nome/apelido e por referência relativa a quem fala
  memory/consolidation.py  "sono": transcrição com falantes → pessoas, relações, fatos e histórias → base de conhecimento
  router/features.py   embedding ⊕ 13 features escalares
  router/classifier.py roteador: modelo treinado ou heurística; auto-escalação [[AJUDA]]
  router/train.py, teacher.py, data/seed.jsonl
  guard/privacy.py     minimiza/pseudonimiza o que vai para a nuvem
  guard/safety.py      Noop / palavras / Qwen3Guard
  core/persona.py      system prompt (persona do perfil, modo criança, restrições, bloco Agora) + etiqueta de emoção
  core/agent.py        o turno: lembrar → rotear → responder → sentir → registrar → dormir; presença, quem fala (voz > câmera), look() (visão), perfil efetivo (dono + ambiente), afeto, parental, emoções, evolução
  core/emotion.py      EmotionEngine: o que o robô sente com cada pessoa (afeição, confiança, irritação, diversão, mágoa…), estilo aprendido por pessoa, humor geral, reflexão no sono
  core/senses.py       Senses: o que vê × o que ouve — imitação de voz, identidade falsa, contradições → bloco "Seus sentidos"
  core/environment.py  EnvironmentModel: hora, luz (câmera), ruído (microfone), quem está na sala, rotina por hora → "Ambiente agora"
  core/scheduler.py    BrainLoop (fila com prioridade + custo, workers, entrega gated, timeouts, retentativas, cancelamento), PriorityGate (faixa do modelo com preempção do fundo), GatedChat (disjuntor)
  selfcode/service.py  SelfCodeService: intenções (dono, voz, cérebro, vigia de erros), fila, aprovar/recusar/regenerar/desfazer, reinício e boot
  selfcode/pipeline.py contexto → proposta (GPT‑6 Sol) → aplicação em memória → riscos → sandbox → rodadas de correção
  selfcode/llm.py      modelo de código: Responses API (reasoning.effort, JSON) com queda para Chat Completions; modelo falso para testes
  selfcode/repo.py     o que o pipeline vê e pode mexer (área editável, protegidos, máscara de segredos, mapa do projeto, busca)
  selfcode/edits.py    formato da proposta, edição por trecho exato/tolerante, diff, análise de risco
  selfcode/sandbox.py  cópia isolada + compilação + pytest sem chaves, com tempo limite e separação de falhas pré-existentes
  selfcode/apply.py    aplicar/desfazer com hashes, backup e escrita atômica; marcador de inicialização
  selfcode/backup.py, supervisor.py  backup/restauração e o supervisor (reinicia com 75, desfaz o que não sobe) — só biblioteca padrão
  core/evolution.py    Evolver: observar → propor (regras + auto-revisão) → decidir (travas, corredor, limites) → aplicar (idempotente) → avaliar/reverter; SelfModel (princípios, regras de ambiente, âncoras)
  profile.py           Profile: voz, humanidade, personalidade/traços, inteligência, verbosidade, instruções → prompt, roteador e voz
  affect/prosody.py    prosódia do áudio: volume, f0, velocidade, pausas, ofegância, aspereza; Baseline por falante
  affect/text.py       léxico pt-BR de emoção + sinais de escrita (CAIXA ALTA, !!!, alongamentos)
  affect/vision.py     pistas visuais: diferença de quadros, proximidade, descrição do modelo multimodal
  affect/fusion.py     AffectEngine: fusão com decaimento → estado (rótulo, valência, ativação, pistas), descrição, orientação, dica de voz
  parental/store.py    tabelas child_profiles, parental_rules, child_assessments, attention_points (mesmo SQLite)
  parental/service.py  detecção de criança pela conversa, persona de amigo da mesma idade, regras (classificação), avaliação por área, atenção
  web/app.py           FastAPI: /api/state, /api/profile, /api/brain/*, /api/family, /api/brain/edit-agent/*, /api/parental/*, /api/affect, /api/emotion/*, /api/evolution/*, /api/events
  web/edit_agent.py    ferramentas do agente de edição (Realtime no navegador ou texto + LLM local + regras)
  web/events.py        barramento SSE; web/server.py sobe o painel numa thread ao lado do simulador
  web/static/          o painel do dono em /painel (index.html, app.js, styles.css — sem build)
  tools/               ferramentas do Bip (o que ele FAZ no mundo): registro + permissões, voz e texto
  tools/web.py         internet: pesquisar, abrir páginas, notícias, clima, cotações, Wikipédia, imagens (sem rede para endereços de casa)
  tools/home.py        a casa: lembretes/timers, listas da família, recados, cartões na tela dos aparelhos
  tools/basic.py       calcular (sem eval) e data/hora; tools/computer.py o "caderno" de arquivos do Bip e desenhar
  tools/cameras.py     `camera` (ver com a visão local, mostrar na tela, girar e procurar um objeto varrendo a sala) e `mostrar_visao` (põe na tela o que o Bip está vendo e responde olhando a imagem)
  memory/reindex.py    reindexar a memória quando o embedder muda (cópia do banco, tudo ou nada) e o aviso de vetores de outro embedder
  router/models.py     roteador de modelos (`agent.models`): níveis local / local_grande / remoto / nuvem, escolha em memória (<1 µs), queda em erro, subida por veredito, regras do que pode sair do notebook, contadores por decisão
  tools/activities.py  atividades em segundo plano (a busca com a câmera): começam por uma ferramenta, rodam na fila do cérebro, avisam quando terminam; `atividades` (ver, parar)
  tools/loop.py        o cérebro de texto usando ferramentas (function calling; nuvem com nomes pseudonimizados)
  web/static/home/     o app do Bip para qualquer aparelho (PWA: rosto e corpo em canvas, voz WebRTC/local, câmera que mostra quem fala, vitrine)
  home/run.py          ./scripts/bip: o notebook como servidor (simulador sem janela + HTTP/HTTPS + mDNS + QR)
  home/api.py          porta de entrada (só a rede de casa; público/aparelho/dono) e rotas do app: câmera, aparelhos, voz, fala
  home/devices.py      aparelhos sem cadastro (identificador silencioso, hash no disco) e de quem é cada um (dito, apresentação, câmera)
  home/sight.py        quem está falando por um aparelho: o rosto na câmera dele (histerese), voz, dono do aparelho; "esse celular é meu"
  home/certs.py        autoridade certificadora da casa + certificado do servidor (SAN com bip.local e IPs) + perfil do iOS
  home/voice.py        voz Realtime pelo navegador: sessão por aparelho, transcrições → memória/emoção/corpo, ferramentas
  home/eyes.py, speech.py, mdns.py, net.py  câmera do notebook + de um aparelho; Whisper/say no servidor; bip.local; IPs
  home/ipcam.py        câmeras IP da casa (Intelbras Mibo/Dahua): cadastro (casa/cameras.json), busca na rede (UDP 37810), foto e giro pelo ONVIF (porta 80), espera depois de chave recusada
  home/camwatch.py     vigias das câmeras: eventos de movimento (ONVIF PullPoint), olhada de memória, vigias agendadas (o que conferir, quando, que aviso), relatórios e a memória do que cada câmera vê
  tools/watch.py       a ferramenta `vigia` (criar, listar, relatório, editar, pausar, apagar, memória das câmeras)
  home/ipcam_api.py    rotas /api/cameras da tela Câmeras do painel: listar com o estado, adicionar, editar, remover, foto de agora
  cli.py               chat de texto (voz entra como adaptador depois)
  sim/camera.py        câmera (OpenCV) e câmera falsa; JPEG base64 para o modelo multimodal
  sim/perception.py    YuNet + SFace, eventos "chegou"/"saiu" com debounce e cooldown, rostos por pessoa
  sim/face_window.py   rosto do robô (emoções, piscadas), miniatura da câmera, legenda
  sim/voice.py         voz local: microfone (push-to-talk, para por silêncio), Whisper (faster-whisper/mlx), fala (say/Piper)
  sim/realtime.py      voz em tempo real: OpenAI Realtime API (fala <-> fala), push-to-talk, ferramentas locais de memória/câmera
  sim/identity.py      apresentações ("sou o Leo", "essa é a Larissa, minha noiva", "sou a Ana, mãe da Larissa") -> rosto + voz <-> pessoa na memória
  sim/voiceid.py       quem fala pela voz: speaker embedding (sherpa-onnx CAM++ ou espectral), amostras por pessoa, decisão conhecido/incerto/desconhecido, associação pela câmera
  sim/vision_stream.py visão contínua: descreve a câmera (modelo local, JSON) quando a cena muda → agent.scene (bloco Agora), sentimento, observações
  sim/body_view.py     desenho do corpo na janela (cinemática 2D dos 16 servos, rosto na tela da cabeça, painel dos servos)
  body/protocol.py     protocolo JSON-por-linha do módulo de servos (16 canais, limites, velocidades)
  body/controller.py   emulador do firmware: tweens com easing, gestos em keyframes, fala, olhar, respiração, limite de velocidade
  body/poses.py        posturas por emoção e biblioteca de gestos (keyframes)
  body/choreographer.py resposta (texto + emoção + sentimentos) → postura, gestos e seus instantes; indicações de cena (*acena*)
  body/body.py, drivers.py  Body (intenções → comandos; espelha no emulador), transportes sim/serial/tcp
  body/touch.py        toque no metal: a placa de toque (porta/cerca) pela USB, eventos rápido/contínuo; procura a placa depois do rosto
  sim/touch_alarm.py   o que o Bip faz com o toque no metal: rápido = aviso; contínuo = alarme (rosto vermelho "alerta", fala), /toque
  body/gas.py          sensor de gás (MQ num ESP8266, firmware/bip_gas): ouve o broadcast UDP dos sensores, eventos de estado e de sensor calado
  sim/gas_alarm.py     o que o Bip faz com o gás: alarme (rosto vermelho, fala e repete), aviso de sensor caído, /gas
  boards/radar.py      radar de pessoas: o balanço do rssi de cada placa vira movimento, e o cruzamento das placas vira cômodo
  boards/registry.py   placas: cadastro (placas.json, com a chave de cada uma) e cofre do Wi‑Fi (wifi.json) — arquivos 600 na pasta casa/, ao lado da memória
  boards/link.py       placas pela rede: batimento UDP assinado (porta 8268), online/offline, repetição recusada; função gás → o mesmo GasLink do body/gas.py
  boards/usb.py        placas pela USB: o que está plugado, de quem é cada porta (rosto, toque, servos), reserva da porta, protocolo serial do bip-node
  boards/flash.py      gravação: acha o esptool, lê o chip, confere os SHA-256 de firmware/bip_node/pronto e grava (sem PlatformIO)
  boards/manager.py    BoardManager: o assistente de placa nova (uma tarefa por vez, em thread própria), o estado para a tela, o catálogo de erros, /placas
  boards/api.py, fake.py  rotas /api/boards… (só o dono; a senha do Wi‑Fi só por canal seguro) e a placa de mentira (ROBO_BOARDS_FAKE e testes)
  map3d/               Casa 3D, a planta da casa a partir de um vídeo narrado: catalog.py (os móveis que o Bip sabe modelar, tipos de cômodo, pisos), schema.py (a planta e a conta "de quem entra" ↔ norte/sul), video.py e transcribe.py (os quadros mais nítidos e a narração com os tempos), analyst.py + vision*.py (roteiro e croqui de cada cômodo pelo modelo de visão), layout.py (encaixa os cômodos pelas portas e põe os móveis), render.py (planta baixa em PNG), service.py (casas salvas, envio em pedaços, o trabalho de análise), api.py (/api/casa3d…), demo.py (a casa de exemplo)
  tools/housemap.py    `mapa_casa`: onde fica um móvel ou objeto, o que há num cômodo, o resumo da casa e a planta na tela, sobre a casa principal da Casa 3D
  web/static/casa3d/   a maquete da Casa 3D no painel (three.js, sem build): kit.js (materiais, texturas e formas) e furniture/ (um construtor 3D por tipo de móvel do catálogo)
  web/static/vendor/three/  three.js r187 e os addons usados, copiados sem alteração do pacote npm (o painel resolve `three` por import map)
  sim/run.py           robo-sim: loop câmera + percepção + janela + corpo + teclas, threads de terminal, de trabalho e de visão; --demo
scripts/               bip, robo, robo-sim, robo-painel (lançadores), setup_mac.sh, setup_sim.sh, setup_pi.sh, demo.sh, fix_env.sh, doctor.py, bench.py, placas-firmware (refaz os binários do bip-node), malha-radar (quem a placa LoRa com Meshtastic ouve a partir de casa, sem o Bip ligado), malha-firmware (compila e grava o Meshtastic da placa LoRa com o rosto do Bip)
firmware/esp_body/     firmware de referência do corpo (ESP8266/ESP32 + PCA9685) com o mesmo protocolo do emulador
firmware/bip_node/     firmware único das placas (ESP32-S3 e ESP8266): a função é configuração; pronto/ tem os binários que o Bip grava
tests/                 testes com LLM, embeddings, detector, microfone, voz, conexão realtime e API web falsos (sem rede, sem câmera)
tests/js/              verificador dos móveis da Casa 3D no Node, sem navegador (casa3d_check.mjs): monta cada tipo do catálogo em vários tamanhos e confere se cabe na caixa pedida, toca o chão e só usa o kit
```

## Testes

```bash
.venv/bin/python -m pytest
node tests/js/casa3d_check.mjs         # os móveis da Casa 3D, no Node (sem navegador)
```

## O Bip opera o próprio painel e mostra os dados (`web/panel_tools.py`, `web/visuals.py`)

O dono pode pedir por voz qualquer coisa que o painel faz: "apaga o que você sabe sobre jabuticaba", "muda seu humor para 80", "cria uma regra para o Pedro", "mostra o grafo de relações". O Bip não tem uma ferramenta por operação: ele chama **as mesmas rotas do painel**, por dentro do processo (ASGI, sem rede, como o dono em localhost). Tudo o que existir no painel amanhã já funciona por voz.

- **Ferramentas de voz** (as duas vozes, notebook e aparelho): `painel_buscar` (descobre rotas e o formato do corpo), `painel` (GET/POST/PUT/DELETE), `desfazer`, `mostrar`, `fechar_visual`. Desliga com `ROBO_PANEL_VOICE=false`.
- **Quem pode:** só o dono, falando e reconhecido naquele momento (câmera/voz do aparelho). Qualquer outra pessoa recebe uma recusa. Sem confirmação falada (escolha do dono); em compensação toda mudança vai para a tabela `painel_auditoria` e `desfazer` volta atrás em fatos, pessoas, histórias, relações e perfil (guarda o estado anterior).
- **O que fica de fora de propósito:** aplicar/reverter código do próprio Bip e reiniciar (executa código novo: continua no painel, com o diff), rotas de streaming e os segredos da sessão de voz.
- **Mostrar:** `visuals.py` transforma o JSON do painel numa especificação só de dados (grafo, números, barras, rosca, radar, linha do tempo, cartões, tabela) e `static/home/visuals.js` desenha em tela cheia no app do aparelho em que o dono está falando (grafo vivo arrastável e com zoom, toque numa pessoa para ver os laços). Visões prontas: `grafo_relacoes`, `memoria`, `busca`, `pessoa`, `perfil`, `emocoes`, `sentimento`, `evolucao`, `conversas`, `aparelhos`, `parental`, `corpo`, `sistema`; qualquer outra rota GET do painel é desenhada automaticamente (`caminho`) e o modelo ainda pode montar blocos próprios. Nada de HTML/JS vindo do modelo: só dados.
- Com a voz do notebook, a tela aparece no app aberto no próprio notebook (`localhost`).
