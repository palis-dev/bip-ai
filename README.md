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

- **Voz natural** (com `OPENAI_API_KEY` no notebook): o navegador fala direto com a OpenAI Realtime por WebRTC (áudio sem passar pelo notebook, latência mínima); o notebook gera uma chave efêmera de 10 min e continua dono de tudo que importa — cada fala vira episódio na memória, sentimento, emoção do rosto, gesto do corpo, e as ferramentas (lembrar, recordar, olhar pela câmera, apresentar alguém, gesto…) rodam no cérebro local. Conversa contínua opcional (ouve sem precisar tocar de novo).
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

**Quem está falando, pela voz.** Além do rosto, o robô reconhece as pessoas da casa pela voz, localmente: no fim de cada fala, um modelo de *speaker embedding* (WeSpeaker CAM++ via sherpa-onnx, ~30 ms na CPU; `setup_sim.sh` instala e baixa os 29 MB) compara a voz com as amostras guardadas por pessoa. Quem se apresenta ("sou a Larissa, noiva do Leo") tem a voz daquela frase guardada junto com o rosto; quem a câmera mostra sozinho falando tem a voz **associada** sem pedir nada; reconhecimentos confiantes reforçam. A partir daí a voz define quem está falando mesmo fora do quadro ou com duas pessoas na sala — "minha mãe" dito pela Larissa é a Ana, dito pelo Leo é a sogra — e uma voz desconhecida faz o robô perguntar o nome em vez de tratar a pessoa como o dono. Sem o modelo, uma impressão espectral em numpy faz o papel (menos precisa). `/voz Nome`, `/vozes`, `/esquecer-voz Nome` no terminal; "esquecer voz" na ficha da pessoa no painel.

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
- **Casa** — `lembrete`/timers que tocam na hora certa (o Bip fala e mostra na tela, repetição opcional), `lista` (compras, tarefas… compartilhadas pela família), `avisar` (recado falado para alguém ou para a casa toda), `mostrar` (um cartão bonito na tela de quem falou, ou em todas, ou nas telas em modo vitrine).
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
brain/
  config.py            variáveis de ambiente (pydantic-settings)
  llm/client.py        chat via API compatível com OpenAI (Ollama, llama-server, OpenAI); liga/desliga thinking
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
  tools/loop.py        o cérebro de texto usando ferramentas (function calling; nuvem com nomes pseudonimizados)
  web/static/home/     o app do Bip para qualquer aparelho (PWA: rosto e corpo em canvas, voz WebRTC/local, câmera que mostra quem fala, vitrine)
  home/run.py          ./scripts/bip: o notebook como servidor (simulador sem janela + HTTP/HTTPS + mDNS + QR)
  home/api.py          porta de entrada (só a rede de casa; público/aparelho/dono) e rotas do app: câmera, aparelhos, voz, fala
  home/devices.py      aparelhos sem cadastro (identificador silencioso, hash no disco) e de quem é cada um (dito, apresentação, câmera)
  home/sight.py        quem está falando por um aparelho: o rosto na câmera dele (histerese), voz, dono do aparelho; "esse celular é meu"
  home/certs.py        autoridade certificadora da casa + certificado do servidor (SAN com bip.local e IPs) + perfil do iOS
  home/voice.py        voz Realtime pelo navegador: sessão por aparelho, transcrições → memória/emoção/corpo, ferramentas
  home/eyes.py, speech.py, mdns.py, net.py  câmera do notebook + de um aparelho; Whisper/say no servidor; bip.local; IPs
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
  sim/run.py           robo-sim: loop câmera + percepção + janela + corpo + teclas, threads de terminal, de trabalho e de visão; --demo
scripts/               bip, robo, robo-sim, robo-painel (lançadores), setup_mac.sh, setup_sim.sh, setup_pi.sh, demo.sh, fix_env.sh, doctor.py, bench.py
firmware/esp_body/     firmware de referência do corpo (ESP8266/ESP32 + PCA9685) com o mesmo protocolo do emulador
tests/                 testes com LLM, embeddings, detector, microfone, voz, conexão realtime e API web falsos (sem rede, sem câmera)
```

## Testes

```bash
.venv/bin/python -m pytest
```

## O Bip opera o próprio painel e mostra os dados (`web/panel_tools.py`, `web/visuals.py`)

O dono pode pedir por voz qualquer coisa que o painel faz: "apaga o que você sabe sobre jabuticaba", "muda seu humor para 80", "cria uma regra para o Pedro", "mostra o grafo de relações". O Bip não tem uma ferramenta por operação: ele chama **as mesmas rotas do painel**, por dentro do processo (ASGI, sem rede, como o dono em localhost). Tudo o que existir no painel amanhã já funciona por voz.

- **Ferramentas de voz** (as duas vozes, notebook e aparelho): `painel_buscar` (descobre rotas e o formato do corpo), `painel` (GET/POST/PUT/DELETE), `desfazer`, `mostrar`, `fechar_visual`. Desliga com `ROBO_PANEL_VOICE=false`.
- **Quem pode:** só o dono, falando e reconhecido naquele momento (câmera/voz do aparelho). Qualquer outra pessoa recebe uma recusa. Sem confirmação falada (escolha do dono); em compensação toda mudança vai para a tabela `painel_auditoria` e `desfazer` volta atrás em fatos, pessoas, histórias, relações e perfil (guarda o estado anterior).
- **O que fica de fora de propósito:** aplicar/reverter código do próprio Bip e reiniciar (executa código novo: continua no painel, com o diff), rotas de streaming e os segredos da sessão de voz.
- **Mostrar:** `visuals.py` transforma o JSON do painel numa especificação só de dados (grafo, números, barras, rosca, radar, linha do tempo, cartões, tabela) e `static/home/visuals.js` desenha em tela cheia no app do aparelho em que o dono está falando (grafo vivo arrastável e com zoom, toque numa pessoa para ver os laços). Visões prontas: `grafo_relacoes`, `memoria`, `busca`, `pessoa`, `perfil`, `emocoes`, `sentimento`, `evolucao`, `conversas`, `aparelhos`, `parental`, `corpo`, `sistema`; qualquer outra rota GET do painel é desenhada automaticamente (`caminho`) e o modelo ainda pode montar blocos próprios. Nada de HTML/JS vindo do modelo: só dados.
- Com a voz do notebook, a tela aparece no app aberto no próprio notebook (`localhost`).
