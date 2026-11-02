# Arquitetura do cérebro do robô

> Mini robô de estimação, fofo, que roda **localmente** num Mac com Apple M1 e 16 GB de memória unificada, lembra da família em camadas de memória e só pede ajuda a uma LLM na nuvem quando o roteador **local/nuvem** acha que vale a pena. Hardware do corpo vem depois; esta fase é o cérebro. (O Raspberry Pi 5 deixou de ser o alvo; `scripts/setup_pi.sh` fica só como legado.)

## 1. Princípios

1. **Local primeiro.** Tudo que é cotidiano (conversa, afeto, memória da família, fatos simples) resolve em casa, sem internet e sem latência de rede. A nuvem é enriquecimento, não dependência.
2. **Um só contrato de API.** Cérebro local (Ollama/llama.cpp) e nuvem (OpenAI) falam a mesma API de chat compatível com OpenAI. Trocar o modelo, o runtime ou o hardware é mudar uma variável de ambiente.
3. **O modelo mais inteligente que cabe, medido no aparelho real.** O alvo é o próprio Mac M1 de 16 GB: o cérebro é o maior Qwen3.5 denso que sobra com folga ao lado de Whisper, câmera e rostos (o 9B), e a escolha final vem de `scripts/bench.py` rodado nele, não de estimativa. Nada de "funcionava com um modelo de 70B".
4. **Memória é um banco, não um prompt.** Memórias ficam num SQLite com busca semântica + lexical, organizadas em camadas e por pessoa; só o que é relevante para a fala atual entra no prompt.
5. **O que sai de casa é mínimo.** Antes de consultar a nuvem, fatos privados ficam, nomes viram papéis e dados de documento são mascarados.

## 2. Hardware alvo

| Papel | Escolha | Por quê |
|---|---|---|
| Cérebro | **Mac com Apple M1, 16 GB de memória unificada** | Roda o Qwen3.5-9B (~6,6 GB em Q4_K_M) na GPU/memória unificada, sobrando espaço para embeddings, Whisper, visão e rostos. Orçamento aproximado: macOS ~3,5 GB + cérebro ~7–8 GB (já com o cache de contexto) + Whisper ~1 GB + Python/OpenCV/rostos ~1 GB + embedder ~0,3 GB. `scripts/doctor.py` mostra essa conta com os números do seu Mac. |
| Corpo (fase 4) | ESP32-S3 (servos, display do rosto, LEDs, sensores de toque) | Tempo real barato; conversa com o Pi por serial/USB ou Wi-Fi. O Pi manda `{emoção, fala, ação}`; o ESP32 anima. |
| Áudio | Microfone e alto-falante do Mac | Voz natural pela OpenAI Realtime; Whisper local (`small`) e `say` como reserva. |
| Cabe mais? | **Não.** | O 27B (17–20 GB) e o 35B (22 GB) não cabem em 16 GB junto do resto. O 9B é o teto de inteligência local deste Mac; o que passar disso o roteador manda para a nuvem. |

**Um microcontrolador puro (ESP32) não roda o Qwen** — ele cuida do corpo. O cérebro precisa de um SBC com alguns GB de RAM.

## 3. Modelos

| Função | Modelo | Tamanho em RAM (Q4) | Notas |
|---|---|---|---|
| Cérebro local | **Qwen3.5-9B** (`qwen3.5:9b`) | ~6,6 GB | O maior da série pequena (0.8B/2B/4B/9B, mar/2026) e o que cabe no M1 de 16 GB. Natively multimodal (texto + imagem — o mesmo modelo cuida da visão), contexto de 256K (usamos 8K, ver abaixo), Apache 2.0, arquitetura híbrida (Gated DeltaNet + atenção) com cache de contexto pequeno. |
| Cérebro reserva | Qwen3.5-4B (`qwen3.5:4b`) | ~3,3 GB | Mais rápido, menos inteligente. Use se o 9B ficar pesado com câmera, voz e navegador abertos (`scripts/bench.py` mostra a diferença no seu Mac). |
| Embeddings (memória + roteador) | **EmbeddingGemma 300M** (`embeddinggemma`) | < 200 MB | 100+ idiomas, 768 dims com Matryoshka (usamos 256), contexto 2K, melhor multilíngue abaixo de 500M no MTEB. Exige prefixos `task: search result \| query:` / `title: none \| text:` — já configurados. Alternativa: `qwen3-embedding:0.6b`. |
| Guardrail de segurança (opcional) | Qwen3Guard-Gen-0.6B | ~0,7 GB | Classifica entrada/saída em Safe/Unsafe/Controversial. Desligado por padrão; liga com `ROBO_SAFETY_ENABLED=true`. |
| Nuvem (enriquecimento) | OpenAI `gpt-5-mini` (configurável) | — | Barato e suficiente para "cérebro grande". Troque por um modelo mais novo em `ROBO_CLOUD_MODEL`. |

### Velocidade e memória no M1 de 16 GB

A geração de texto é limitada pela **largura de banda da memória** (cada token lê o modelo inteiro): o teto é ≈ banda ÷ tamanho do modelo. M1 básico, 68 GB/s ÷ 6,6 GB do 9B ≈ 10 tok/s; M1 Pro, 200 GB/s ≈ 30 tok/s (um site de estimativas indica ~24 tok/s para o 9B Q4_K_M num M1 Pro de 16 GB). Esses números são **referência, não medição** — rode `.venv/bin/python scripts/bench.py` no seu Mac: ele mede carregamento, memória, leitura do prompt e geração do 9B e do 4B com o mesmo contexto do Bip, estima uma fala típica (prompt de ~1.200 tokens + resposta de ~60) e recomenda o mais inteligente que passa em ≥ 8 tok/s e ≤ ~55% da RAM.

Três ajustes do Ollama (`brain/llm/ollama_tune.py`, ligados por padrão) valem tanto quanto o tamanho do modelo:

1. **Contexto fixo de 8K** (`ROBO_LOCAL_NUM_CTX`). Pela API /v1 o Ollama usa o contexto padrão do servidor (4K em máquinas de pouca memória) e **corta o começo do prompt sem avisar** — persona, memórias e histórico. O Bip cria um modelo derivado (`bip-qwen3.5-9b-c8192`) e o usa no lugar do original; assim o contexto é sempre o mesmo e o modelo nunca é recarregado por mudança de parâmetro.
2. **Cérebro e embedder presos na memória** (`keep_alive=-1`, `ROBO_LOCAL_KEEP_LOADED`). Sem isso, 5 minutos de silêncio descarregam o modelo e a próxima fala paga o carregamento.
3. **Servidor com atenção flash, KV cache em 8 bits e uma requisição por vez** (`scripts/setup_mac.sh`). Menos memória por contexto; a conversa passa na frente das tarefas de fundo pelo mecanismo de preempção que já existe.

Consequências de projeto: respostas curtas por padrão (`local_max_tokens=300`), thinking só quando o roteador pede (`local_think`) e com teto (`local_think_max_tokens=700`), e o prompt enxuto (memórias relevantes, não a memória inteira). Na voz natural (OpenAI Realtime) quem fala é o modelo da nuvem, mas quem governa a personalidade é o cérebro (ver "Quem manda na personalidade da voz"); o Qwen local cuida da memória, da emoção, da visão, do sono, da evolução e do modo texto/local. Para o modo local, o streaming de tokens para o TTS esconde boa parte da latência.

## 4. Componentes

```mermaid
flowchart LR
    U[Leo / família] -->|texto hoje, voz depois| CLI[cli.py / adaptadores]
    CLI --> AG[core/agent.py<br/>loop de um turno]
    AG --> SAFE[guard/safety.py<br/>opcional]
    AG --> REC[memory/retrieval.py<br/>recall híbrido]
    REC --> DB[(SQLite<br/>episodes · facts · entities · FTS5)]
    REC --> EMB[llm/embedder.py<br/>EmbeddingGemma]
    AG --> ROT[router/<br/>roteador: classificador + heurística]
    ROT -->|local / local_think| LLM[llm/client.py<br/>Qwen3.5 via Ollama]
    ROT -->|cloud| PRIV[guard/privacy.py<br/>minimiza + pseudonimiza]
    PRIV --> CLOUD[OpenAI API]
    LLM -->|"[[AJUDA]]"| PRIV
    AG --> PERS[core/persona.py<br/>emoção + fala]
    AG --> CONS[memory/consolidation.py<br/>"sono": episódios → fatos]
    CONS --> LLM
    CONS --> DB
    PERS -->|"{emoção, fala}"| BODY[(fase 4: ESP32<br/>rosto, servos, LEDs)]
```

## 5. Um turno, passo a passo

```mermaid
sequenceDiagram
    participant L as Leo
    participant A as Agent
    participant M as Memória
    participant J as Roteador
    participant Q as Qwen3.5 (local)
    participant N as OpenAI (nuvem)
    L->>A: "o que meu pai gosta de fazer?"
    A->>A: quem fala (voz > câmera) · sentidos (o que vê × ouve) · o que essa fala faz o robô sentir com essa pessoa
    A->>M: embedding da fala + detecção de pessoas ("meu pai" → Antônio)
    M-->>A: top-k fatos (owner/people/life/self/world) + conversas antigas parecidas
    A->>J: fala, embedding, score da memória, nº de pessoas citadas
    J-->>A: local (0.81) · local_think (0.12) · cloud (0.07)
    A->>Q: system(persona + como está se sentindo com quem fala + sentidos + memórias) + histórico curto + fala
    Q-->>A: "[carinhoso] Ele adora pescar no fim de semana!"
    A->>A: separa emoção da fala, registra episódio e log do turno
    A-->>L: fala (+ emoção para o rosto)
    Note over A,Q: se Q começar com [[AJUDA]], A repete a pergunta em N com contexto mínimo
    Note over A,M: a cada N turnos (ou /dormir): consolidação episódios → fatos
    Note over A: em paralelo (thread própria): auto-evolução observa os turnos, propõe e aplica mudanças pequenas no próprio jeito, e desfaz o que piorar
```

Escalação em dois estágios: primeiro o roteador decide com base na pergunta; depois o próprio modelo local pode admitir que não dá conta (`[[AJUDA]]`). Os dois sinais viram log para retreinar o roteador.

## 6. Memória: grafo de conhecimento + documentos + vetores (RAG)

A memória é uma pequena **base de conhecimento** num único arquivo SQLite, com três camadas que se complementam: um **grafo** de pessoas e relações (a estrutura), **fatos e documentos** pendurados nos nós (o conteúdo) e **índices** vetorial e lexical (o acesso). O princípio que organiza tudo: **cada pessoa é um nó, e um nó é a única fonte da verdade sobre ela**. "Mãe da Larissa" e "sogra do Leo" não são duas entradas: são dois caminhos no grafo até o mesmo nó. Mudou um dado da Ana, mudou para todo mundo.

### 6.1 Estruturas

| Estrutura | O que guarda | Tabela(s) |
|---|---|---|
| **Entidades** (nós) | pessoas (depois pets, lugares): nome canônico, apelidos, gênero, atributos estruturados (profissão, aniversário, cidade…), flags `is_owner` e `placeholder` | `entities` |
| **Relações** (arestas) | só tipos canônicos: `pai_mae_de`, `parceiro_de` (subtipo namoro/noivado/casamento), `irmao_de`, `amigo_de`, `pet_de`, `trabalha_com`, e `relacionado_a` para relações declaradas mas ainda não estruturadas; com confiança e proveniência | `relations` |
| **Fatos** | memória semântica atômica sobre um sujeito (nó): texto, tipo, importância, confiança, sensibilidade, status ativa/superada, atributo/valor opcional, outras pessoas mencionadas, episódios de origem | `facts`, `fact_mentions`, `facts_fts` |
| **Documentos** | histórias e resumos: trechos narrativos ligados a uma ou mais pessoas, com "quando" | `documents`, `document_entities`, `documents_fts` |
| **Episódios** | a fita bruta: cada fala, com **quem falou**, timestamp e embedding | `episodes` |
| **Rostos** | vetores SFace por pessoa | `faces` |
| **Vetores** | índice k-NN (cosseno) de fatos, documentos e episódios | `vec_facts`, `vec_documents`, `vec_episodes` (sqlite-vec) |

As camadas de leitura antigas (`self`, `owner`, `people`, `life`, `world`) continuam como "prateleiras" dos fatos; o nó do dono existe no grafo como qualquer outro (`is_owner`), e os fatos da camada `owner` penduram nele.

### 6.2 Rótulos derivados, nunca gravados (`memory/graph.py`)

"Sogra", "cunhado", "avó", "tio", "genro" não existem no banco. `Kinship.label(x, y)` calcula o que **y é de x** a partir das arestas canônicas e do gênero: sogra = mãe da parceira; cunhado = irmão da parceira ou parceiro da irmã; avó = mãe de um dos pais; primo = filho de um irmão de um dos pais, e assim por diante (duas gerações para cada lado). A mesma função responde do ponto de vista de qualquer pessoa, então a ficha da Ana diz "sogra de Leo · mãe de Larissa" e, para a Rita, Ana é apenas "sem relação" até alguém dizer o contrário.

Irmãos declarados herdam os pais conhecidos um do outro (aresta inferida, confiança 0,6) — a inferência de senso comum fica explícita e inspecionável, não escondida no código de leitura.

### 6.3 Resolução de referências e desduplicação (`memory/knowledge.py`)

Toda escrita passa por `KnowledgeBase.resolve_person(ref, speaker)`, onde `ref` pode ser um nome, uma referência relativa (`{"relacao": "mãe", "de": "Larissa"}`) ou as duas coisas. A ordem é:

1. **Pela relação, a partir de uma âncora** ("minha" = quem está falando; "da Larissa" = o nó Larissa): `Kinship.resolve` devolve quem ocupa aquela posição no grafo. Se vier um nome junto e a posição tem um placeholder, o placeholder **ganha o nome** (vira a pessoa real, com todos os fatos que já tinha).
2. **Pelo nome** (sem acento, com apelidos): se houver mais de uma pessoa com o mesmo nome, a relação desempata; se a pessoa existe mas não está ligada à âncora, a aresta é criada agora.
3. **Só a relação, sem nome** ("minha sogra"): nasce um **placeholder** ("Sogra de Leo"), já na posição estrutural quando o caminho é determinável (mãe da parceira, se a parceira é conhecida) ou ligado por `relacionado_a` quando não é. Fatos sobre ele ficam guardados normalmente.
4. **`normalize()`** (após cada consolidação): relações declaradas viram estrutura assim que o grafo permite; placeholders que ocupam a mesma posição que uma pessoa real são **fundidos** nela (`merge_entities` move fatos, menções, histórias, rostos, relações e episódios, e guarda o nome antigo como apelido).

Exemplo real coberto pelos testes: Leo diz "minha sogra faz pão de queijo" antes de falar da noiva → placeholder por `relacionado_a`. Depois: "minha noiva é a Larissa" e "a mãe da Larissa é a Ana" → `normalize()` funde o placeholder na Ana; a Ana responde a "minha sogra" (Leo), "minha mãe" (Larissa) e "a mãe da Larissa" (qualquer um), e o pão de queijo está na ficha dela.

Atributos estruturados (profissão, aniversário, cidade, idade, apelido, comida favorita, time, hobby) têm **um valor por pessoa**: um valor novo supera o antigo (`status=superada`, histórico preservado) e espelha em `entities.attributes`, que é o que a ficha mostra. Fatos livres são desduplicados por similaridade (≥ 0,92 repetido; 0,78–0,92 o LLM julga igual/atualiza/nova).

### 6.4 Quem está falando (rosto + voz)

"Minha mãe" só tem sentido sabendo quem disse, então identificar o falante vem **antes** do recall: `Agent.speaker` ancora a resolução de referências, o `speaker_id` de cada episódio e a transcrição da consolidação (`Larissa (noiva de Leo): minha mãe é professora`), e o bloco "Agora" do prompt diz ao modelo de quem é a perspectiva. Duas fontes, em ordem de prioridade:

1. **Voz** (`sim/voiceid.py`, local). No fim de cada turno de fala, o áudio (o mesmo acumulado para a prosódia) vira um *speaker embedding* — WeSpeaker CAM++ (VoxCeleb, 512-d) via sherpa-onnx, ~30 ms por frase na CPU, sem PyTorch, roda no Pi; sem o modelo, uma impressão espectral em numpy (log-mel centrado + estatísticas de tom) mantém o fluxo. A tabela `voices` guarda até N amostras por pessoa (como `faces`); `match_voice` pontua cada pessoa pela média entre a melhor amostra e o centróide, e a decisão usa margem sobre o segundo colocado: **conhecido** (≥ limiar e margem ≥ 0,05) · **incerto** · **desconhecido** (< limiar − 0,12) · sem amostras · curto (< 1 s de fala). Um reconhecimento vale por `voice_id_ttl_s` (2 min) e vence a câmera — é o que resolve duas pessoas conhecidas na sala e só uma falando, ou alguém fora do quadro.
2. **Câmera**: a única pessoa reconhecida na frente do robô; senão o dono.

Como as vozes entram na memória: **apresentação** ("sou a Larissa, noiva do Leo" → a voz daquele turno vira amostra da Larissa, junto com o rosto; `relacao_com` resolve "mãe da Larissa" para a Larissa e não para o dono), **associação** (a câmera mostra uma única pessoa conhecida e nenhum desconhecido → a voz do turno é guardada para ela, sem ninguém pedir; com duas pessoas na frente não associa), **reforço** (reconhecimento muito confiante vira amostra nova, até o limite; as da câmera/reforço saem primeiro), `/voz Nome` no terminal e "esquecer voz" no painel. Uma voz **desconhecida** (ninguém conhecido na câmera) entra no prompt como "a voz de quem fala não é de ninguém que você conhece: pergunte o nome" — a fala não é atribuída ao dono (`speaker_id` nulo) até a pessoa se apresentar.

### 6.5 Banco vetorial local (`memory/vector.py`)

`sqlite-vec` (tabelas `vec0`, métrica cosseno) **no mesmo arquivo** da memória — uma coleção por tabela (`vec_facts`, `vec_documents`, `vec_episodes`), consultas k-NN em SQL, zero servidor, roda no Pi. Os embeddings continuam como BLOB nas tabelas de origem (fonte da verdade), então o índice é reconstruível e a dimensão pode mudar (troca de embedder → tabelas recriadas). Quando a extensão não carrega, `NumpyIndex` faz força bruta em memória com a mesma interface (é o que os testes usam). Embeddings: EmbeddingGemma 256 dims (Matryoshka), com os prefixos de consulta/documento do modelo.

### 6.6 Recuperação (`memory/retrieval.py`)

```mermaid
flowchart LR
    Q[fala + quem falou] --> M[pessoas citadas<br/>nomes, apelidos,<br/>"minha sogra" via grafo]
    Q --> V[vetorial<br/>sqlite-vec]
    Q --> L[lexical<br/>FTS5]
    M --> G[fatos das pessoas citadas]
    V --> F[RRF: fusão por posição]
    L --> F
    G --> F
    F --> R[re-ranking: similaridade,<br/>recência, importância,<br/>pessoa citada, camada]
    M --> C[fichas das pessoas]
    R --> C
    C --> P[contexto no prompt:<br/>fichas · fatos · histórias · conversas]
```

1. **Pessoas citadas**: por nome/apelido e por referência relativa resolvida a partir do falante (`entities.detect_entities`).
2. **Candidatos** em fatos e histórias: busca vetorial e lexical; os fatos das pessoas citadas entram garantidamente.
3. **Reciprocal Rank Fusion** das listas (robusto a escalas diferentes de score) e re-ranking com similaridade, recência (meia-vida 45 dias), importância, bônus de pessoa citada e de camada.
4. **Contexto**: ficha de cada pessoa citada (quem é para o dono e para quem fala, atributos, relações, fatos, histórias), depois fatos relevantes por camada, histórias e conversas antigas parecidas, dentro de um orçamento de itens. Fatos `privada` saem do que vai à nuvem.

### 6.7 Consolidação ("sono", `memory/consolidation.py`)

A cada N turnos, no `/dormir` ou num cron noturno: a transcrição **com os falantes** vai ao LLM local em modo JSON, que devolve `pessoas` (nome, gênero, relação, de quem), `relacoes` (só tipos canônicos), `fatos` (sujeito por nome ou referência, atributo/valor, importância, sensibilidade, menções) e `historias` (narrativas com participantes e quando). Tudo entra pela `KnowledgeBase` (resolução, dedup, placeholders), e `normalize()` fecha o ciclo. O formato antigo (lista de fatos) continua aceito.

### 6.8 Escrita direta pela voz e pela CLI

O modelo de voz em tempo real tem ferramentas que escrevem na mesma base: `lembrar(fato, sobre, atributo, valor)`, `relacionar(a, relacao, b)`, `historia(...)`, `ficha(pessoa)`, `recordar(pergunta)`, `apresentar(nome, relacao)`. Na CLI: `/pessoa Nome` (ficha), `/relacao Ana mãe Larissa`, `/familia`, `/historias`. Bancos antigos migram sozinhos ao abrir (colunas novas, nó do dono, rótulos antigos viram arestas, índice vetorial reconstruído dos BLOBs).

## 7. Roteador local/nuvem

**Objetivo:** gastar nuvem só quando ela muda a resposta. Três rotas:

| Rota | Quando | Custo (M1 16 GB; medir com `bench.py`) |
|---|---|---|
| `local` | conversa, afeto, memória pessoal, fatos simples | alguns segundos (leitura do prompt + ~60 tokens) |
| `local_think` | contas, lógica, planejamento curto | +30–70 s |
| `cloud` | conhecimento amplo/atualizado, textos longos, código, temas técnicos/médicos/jurídicos | ~2–5 s + custo da API |

**Entrada do classificador:** o embedding da fala (já calculado para a memória) ⊕ 13 features escalares baratas — tamanho, pergunta, dígitos, palavras de atualidade, palavras de complexidade, palavras pessoais, melhor score da memória, nº de memórias, pessoa citada, código, conta, nº de frases, imperativo. Modelo: regressão logística multiclasse (scikit-learn), salva em `data/router.joblib`.

**Ciclo de treino:**

```
seed.jsonl (130 exemplos em PT-BR)  ─┐
turn_log rotulado (/feedback ou teacher) ─┼─► python -m brain.router.train ─► data/router.joblib
seus próprios exemplos (--data)       ─┘
```

- Sem modelo treinado, uma heurística por palavras-chave assume (mesmas features).
- `python -m brain.router.teacher` usa a nuvem para rotular as falas reais registradas no `turn_log`; `/feedback ruim cloud` corrige na mão.
- `ROBO_FRUGAL=true` exige mais confiança para ir à nuvem; sem `OPENAI_API_KEY`, `cloud` vira `local_think`.
- Métrica inicial (validação cruzada 5-fold no seed, com o embedder de teste que não entende semântica): acurácia 0,82. Com EmbeddingGemma o esperado é bem maior; o número que importa vem do seu uso real.

## 8. Guardrails

**Privacidade (sempre ligado):** `guard/privacy.py` monta o contexto enviado à nuvem com (a) só os fatos recuperados para a pergunta, nunca a memória inteira; (b) nenhum fato `privada`; (c) nomes de pessoas substituídos por papéis (`Larissa` → `[NOIVA]`, `Leo` → `[DONO]`), restaurados na resposta; (d) CPF, telefone, e-mail e cartão mascarados. O `/rota` na CLI mostra exatamente o que saiu.

**Segurança (opcional):** `guard/safety.py` com três níveis — nada, lista de termos, Qwen3Guard-Gen-0.6B via runtime local. Para um robô que convive com crianças, ligar o Qwen3Guard na saída é barato (um modelo de 0.6B) e evita surpresas.

## 8.5 Visão e percepção (simulador no Mac, câmera do Pi depois)

A visão tem dois níveis, de custo muito diferente:

| Nível | O que faz | Custo | Quando roda |
|---|---|---|---|
| **Percepção** (`sim/perception.py`) | YuNet detecta rostos; SFace gera um vetor de 128 dims por rosto e compara com os cadastrados (tabela `faces`, N amostras por pessoa, cosseno ≥ 0,363). Gera eventos `chegou`/`saiu` com debounce (4 quadros) e cooldown (5 min por pessoa). | ~15 ms/quadro, CPU | o tempo todo, a cada 3º quadro |
| **Entendimento** (`Agent.look`) | Qwen3.5 (multimodal) recebe a imagem + pergunta e responde em 1–2 frases; a resposta vira uma *observação* ("vi pela câmera: …"). | segundos | só em eventos (rosto desconhecido) ou no `/olhar` |

O que a percepção sabe entra no prompt como bloco `## Agora` — "Na sua frente agora: Antônio (pai)" e as últimas observações — então "o que ele gosta?" resolve sem o nome. Observações também viram episódios (`role=obs`) e podem ser consolidadas como rotina ("Antônio costuma aparecer à noite"), nunca como descrição física de alguém.

```mermaid
flowchart LR
    CAM[câmera] -->|30 fps| DET[YuNet<br/>rostos]
    DET --> REC[SFace<br/>128 dims]
    REC -->|cosseno vs faces| ID{conhecido?}
    ID -->|sim| EV1[evento: Antônio chegou]
    ID -->|não| EV2[evento: desconhecido chegou]
    EV1 --> NOW[bloco 'Agora' do prompt]
    EV2 --> LOOK[Agent.look: Qwen3.5 vê a imagem]
    LOOK --> OBS[observação → episódio]
    EV1 -. --proativo .-> GREET[Agent.greet]
    USER[/olhar] --> LOOK
```

Privacidade: imagens nunca vão para a nuvem (`look` é sempre local); o bloco "Agora" não é enviado à OpenAI; rostos ficam como vetores (não dá para reconstruir a foto); `/esquecer-rosto` apaga. O cadastro é explícito (`/rosto Nome`), nunca automático.

### Quem manda na personalidade da voz (`core/voice_governor.py`)

A OpenAI Realtime dá a fluidez (fala natural, interrupção, entonação), mas é um modelo com personalidade própria. Para o Bip continuar sendo o Bip, a voz é só o instrumento e **o cérebro governa** (`ROBO_VOICE_GOVERNANCE=brain`, o padrão):

1. **Autoridade.** O topo das instruções declara que o cérebro é a mente e a voz só dá voz ao que está no texto: sem tom de assistente, sem trocar de nome/papel/idioma, sem inventar memórias, regras da família inegociáveis.
2. **Resposta liberada pelo cérebro (gate).** A sessão é aberta com `create_response=false`: o servidor da OpenAI não responde sozinho quando a pessoa para de falar. Quando a transcrição chega, o cérebro grava a fala, avalia o que ela faz o robô sentir *com aquela pessoa*, busca as memórias relevantes (sem as privadas), checa as restrições de criança e escreve o bloco "Para esta fala"; só então manda `session.update` + `response.create`. Antes, a emoção e a memória de uma fala só chegavam ao modelo no turno seguinte. Há um prazo (`ROBO_VOICE_GATE_BUDGET_S`, 1,6 s): se o cérebro demorar, a voz responde com o que já tinha — a conversa nunca trava. Funciona igual no Mac (`sim/realtime.py`) e nos aparelhos da casa (`home/voice.py` + `app.js`); o app ganha `governed` e `gate_budget_ms` na resposta de `/api/voice/session`.
3. **Auditoria.** Depois de cada fala do robô, regras determinísticas (sem modelo) detectam tom de assistente, listas/markdown, inglês e resposta longa demais para o perfil. O desvio vira uma correção nas instruções do turno seguinte e soma em `voz_fora_do_perfil` (contador que a auto-evolução e o painel podem ler).

**Custo:** o gate soma ~0,5 a 1 s entre o fim da fala e o início da resposta (a transcrição precisa chegar e o cérebro processar); o terminal mostra "cérebro segurou X s" e quantas vezes o prazo estourou. `ROBO_VOICE_GOVERNANCE=fast` volta ao comportamento anterior (a OpenAI responde na hora; a emoção e a memória da fala chegam só no turno seguinte). Um modo "o cérebro local escreve cada frase e a OpenAI só fala" daria controle total, mas custaria os segundos do Qwen local por frase — por isso não é o padrão.

### Voz

Duas implementações atrás da mesma janela e da mesma memória, escolhidas por `ROBO_VOICE_MODE`:

| | **Realtime (demo)** — `sim/realtime.py` | **Local (plano B / Pi)** — `sim/voice.py` |
|---|---|---|
| Quem conversa | OpenAI Realtime API (`gpt-realtime-2.1`, fala ↔ fala, voz `marin`) | Whisper local → cérebro local (Qwen3.5) → `say`/Piper |
| Tomada de vez | **push-to-talk**: espaço arma o microfone; o VAD semântico do servidor percebe o fim do raciocínio, responde em ~0,5 s e o microfone desarma sozinho. Espaço de novo durante a fala encerra o turno (1 s de silêncio sintético fecha o VAD; se não fechar, `commit` + `response.create`). `ROBO_PTT=false` = viva-voz | push-to-talk (espaço) com parada por silêncio |
| Interrupção | espaço durante a fala do robô: `response.cancel` + `truncate` do que não foi ouvido, e já ouve. No viva-voz, falar por cima também interrompe | espaço interrompe a fala |
| Eco/ruído | em push-to-talk o microfone só vai ao servidor enquanto você fala, então barulho de sala não vira turno. No viva-voz, porta adaptativa: durante a fala do robô só passa áudio bem acima do eco estimado | não há eco: nunca grava enquanto fala |
| Quem é quem | `apresentar` (ferramenta) + detector de frases ("sou o Leo", "essa é a Larissa, minha noiva") ligam o nome ao maior rosto desconhecido na câmera: cria/acha a pessoa, guarda a amostra SFace, renomeia o rastro sem novo evento e atualiza o bloco Agora | o mesmo detector no texto/transcrição |
| Memória | o modelo chama ferramentas locais `recordar`, `lembrar`, `quem_esta_aqui`, `olhar`; instruções trazem um resumo das memórias e o bloco Agora, atualizados a cada mudança de presença e após cada consolidação; transcrições viram episódios | igual ao chat de texto |
| O que sai de casa | áudio da conversa, transcrições e o resumo de memórias (sem fatos privados); imagens, rostos e o banco ficam locais | nada |
| Custo | ~US$ 0,04–0,10/min (mini ≈ 1/3), com cache do prompt | zero |
| Emoção no rosto | heurística sobre a transcrição (`persona.guess_emotion`); boca sincronizada ao envelope do áudio | etiqueta `[emoção]` do modelo local |

Estados do rosto nos dois modos: `idle` → `listening` → `thinking` → `speaking` → `idle`. No Pi, o modo local roda com Piper; o modo realtime também funciona no Pi (só precisa de internet), o que dá ao produto dois níveis: offline básico e online premium.

### Threads e modo demo

Threads do simulador (`sim/run.py`): a principal faz câmera + percepção + janela + corpo + teclas (o OpenCV exige a thread principal no macOS); uma lê o terminal; uma "trabalha" (modelo, memória, transcrição, fala); uma descreve a câmera (visão contínua); uma roda a auto-evolução; o "sono" nasce numa thread quando chega a hora; o painel web e a voz em tempo real têm as suas. Desde a 9.9, o trabalho lento é despachado como tarefa do event loop e a thread de trabalho só recebe e despacha. Todas compartilham o `Agent` e uma única conexão SQLite, protegidos por `agent.lock` (RLock) — e a regra que mantém tudo vivo é: **o cadeado nunca é segurado durante uma chamada ao modelo nem durante a fala**. `Agent.respond/look/greet/sleep`, `Consolidator.run(lock=)`, `EmotionEngine.reflect(lock=)` e `ParentalService.assess(lock=)` trabalham em fases: contexto (com cadeado, milissegundos) → modelo (solto, segundos; `agent.inflight` conta as chamadas em andamento) → registro (com cadeado). O que é lento e de fundo (visão, evolução, sono) espera `inflight == 0` e usa `timeout_s` curto, porque o Ollama atende um pedido por vez e a conversa tem prioridade. Antes dessa regra, uma resposta demorada travava o painel ("carregando…") e a voz. `--demo` = tela cheia, sem painel de depuração, cumprimento proativo de quem é reconhecido; `scripts/demo.sh` sobe o Ollama, aquece os modelos e retreina o roteador com o embedder real antes de abrir. No Pi, o mesmo loop roda com `--sem-janela` (ou com o display do corpo).

## 9. Persona e emoção → hardware

A resposta do modelo começa com uma etiqueta `[feliz] [curioso] [carinhoso] [surpreso] [triste] [neutro] [sono] [animado] [pensativo] [irritado] [ironico] [confuso] [envergonhado]` (aliases como `[bravo]`, `[sarcástico]` são normalizados). `persona.parse_emotion` separa a etiqueta da fala; `Reply.emotion` é o que a fase 4 manda para o rosto/LEDs/servos, e `Reply.text` vai para o TTS. A mesma `Reply` carrega rota, latência, memórias usadas e o contexto enviado à nuvem — tudo inspecionável.

### 9.1 Perfil configurável (`profile.py`)

O perfil é o único lugar onde "como o robô é" fica guardado (JSON em `meta.profile`, editado no painel ou por `/perfil`). Ele não é só texto: cada parâmetro tem um ponto de aplicação concreto.

| Parâmetro | Onde se aplica |
|---|---|
| `voice`, `speed` | `audio.output.voice/speed` da sessão Realtime (`session_config`); a voz só pode mudar antes do primeiro áudio, então trocar a voz derruba e reabre a sessão (`RealtimeVoice._reconnect`); velocidade e instruções mudam ao vivo via `session.update`. A voz local (`say`) segue a equivalente (`Profile.local_voice/local_rate`). |
| `humanity` (0–100) | regras de estilo no system prompt local e da nuvem (`Profile.style_rules`: de "máquina educada, literal, sem emoção" a "interjeições, hesitações, emoção na fala") e instrução de entrega vocal na voz (`Profile.voice_style`). |
| `personality` + `traits` | `Profile.persona_sentence` substitui a frase fixa da persona ("Personalidade brincalhão: muito curioso, brincalhão, animado; …") e os traços ligam regras extras (humor → piada leve; curiosidade → terminar com uma pergunta; calma → ritmo pausado). |
| `intelligence` (0–100) | viés `b = (i − 50)/50` no `Router.decide`: limiar de nuvem do modelo treinado `thr − 0,35·b`; na heurística a probabilidade de nuvem é multiplicada por `1 + 0,9·b` e perguntas abertas não pessoais ganham `+0,3·b`; `i ≤ 10` desliga a nuvem e a auto-escalação `[[AJUDA]]`. |
| `verbosity`, `custom_instructions` | orçamento de frases ("1 frase" … "um parágrafo curto") e pedido livre do dono, ambos no prompt e na voz. |

`Agent.set_profile` persiste e notifica ouvintes (`on_profile_change`): a voz Realtime, o TTS local e o painel (SSE) reagem sem reiniciar nada. `GET /api/profile` devolve também o "efeito real": a persona gerada, as regras, a dica de voz e a decisão do roteador para três perguntas de exemplo — o painel mostra isso ao vivo enquanto a pessoa arrasta os controles (`POST /api/profile/preview`, sem salvar).

### 9.2 Sentimento (`affect/`)

Três fontes baratas, fundidas com decaimento, viram um `AffectState` (rótulo entre `neutro, calmo, feliz, animado, carinhoso, surpreso, bravo, gritando, ofegante, triste, ansioso, cansado`; valência −1..1; ativação 0..1; confiança; pistas legíveis):

- **Prosódia** (`prosody.py`): sobre o áudio do turno (acumulado enquanto o espaço está apertado, ou entre `speech_started/stopped` no viva-voz; no plano B, a gravação do `Recorder`) — RMS em dBFS e dinâmica, f0 por autocorrelação normalizada (70–420 Hz) e sua variação em semitons, velocidade (picos do envelope ≈ sílabas/s), pausas, rajadas ruidosas sem tom (ofegante) e aspereza (energia acima de 1,5 kHz). Sem modelo treinado: roda em milissegundos no Pi. Como volume e tom dependem do microfone e da pessoa, `Baseline` aprende o normal de cada falante (EMA, sem aprender com gritos) e a fusão trabalha com desvios: "+9 dB acima do normal", "4 semitons mais agudo".
- **Texto** (`text.py`): léxico pt-BR por emoção (raiva, alegria, tristeza, medo, surpresa, carinho, urgência) + CAIXA ALTA, `!!!` e alongamentos. Vale tanto para a transcrição da voz quanto para o chat.
- **Imagem** (`vision.py`): diferença de quadros em miniatura (agitação), tamanho/aproximação do rosto (proximidade) e a descrição do modelo multimodal no `olhar` ("sorrindo", "cansado", "chorando") como pistas com emoção.

O volume e o tom **só contam como desvio do normal da pessoa** (`Baseline`, ≥ 3 falas): o nível absoluto depende do microfone e do ganho automático (num MacBook qualquer fala chega perto de −10 dBFS), então sem referência a voz dá só pistas fracas e o texto decide — foi o que fazia o robô "ver" grito onde não havia. `AffectEngine.state()` pondera os sinais recentes (meia-vida: voz 14 s, texto 30 s, imagem 15 s; uma fala nova corta pela metade o peso das anteriores da mesma pessoa; a voz pesa mais para ativação, o texto para polaridade) e aplica regras de combinação (alto + raiva → gritando; ativação alta + valência negativa → bravo). O resultado entra no bloco `## Agora` do cérebro local como **descrição + orientação** ("A pessoa está alterada. Não levante a voz, não brinque…"), vira dica de entrega para a voz Realtime ("voz baixa, lenta e firme") e é publicado no painel (SSE). Nunca sai de casa: o bloco Agora não vai para a nuvem.

### 9.3 Modo parental (`parental/`)

- **Detecção.** `parse_age` + referências de parentesco ("meu filho, o Pedro, tem 9 anos", "minha sobrinha Júlia tem 6 anos", "ele tem 12 anos" logo após uma apresentação) → `ParentalService.set_age`: a idade vira atributo no grafo (`idade`) e, até `parental_max_age`, cria um `child_profiles`. A consolidação também contribui: `sync_from_graph` transforma em criança qualquer pessoa cujo atributo `idade` esteja no limite. Placeholders que viram pessoas reais levam o perfil infantil junto (`merge_hooks` do `MemoryStore`).
- **Persona de amigo.** Quando `Agent.speaker` é criança, `system_prompt` recebe `child_block` (faixa etária → vocabulário; de igual pra igual; ensina brincando; segurança: nada de violência/sexo/drogas/segredos dos pais, nunca pede dados pessoais, acolhe e encaminha o que for preocupante; diz que é um robô) e `rules_block`. A voz Realtime recebe o mesmo bloco nas instruções da sessão. Para a nuvem o nome vira `[CRIANÇA]`.
- **Restrições.** Frases livres dos pais classificadas por `classify_rule` em `tema` (tópicos extraídos → **barreira dura** antes do modelo, com registro em pontos de atenção), `horario` (`after/before`; o prompt avisa quando AGORA está fora do horário), `tempo` (minutos), `linguagem`, `comportamento`. Entram pelo painel (texto ou agente de voz), pela CLI ou pela ferramenta `regra_parental` do próprio robô (recusa se quem fala é a criança). Regras com `child_id` nulo valem para todas as crianças.
- **Avaliação.** `assess()` monta a transcrição das falas da criança (com as respostas do robô) e pede ao LLM local, em JSON, notas 0–100 por área (matemática, ciências, linguagem, criatividade, socioemocional, curiosidade/foco; 50 = esperado para a idade) com confiança, evidências literais, nota para os pais, resumo, pontos fortes, sugestões e pontos de atenção com gravidade (`info | atencao | urgente`). Áreas que o modelo não cobre (ou todo o resultado, sem modelo) vêm de uma heurística léxica calibrada para não exagerar com poucas falas; padrões de risco (bullying, medo, "me bateu", "quero sumir") viram pontos de atenção independentemente do modelo. Reavaliação automática no "sono" a cada `parental_assess_every_n_turns` falas novas; histórico de avaliações para a curva de evolução.

### 9.4 Painel web (`web/`)

FastAPI + SPA em vanilla JS (sem build), servido numa thread ao lado do simulador (`web/server.py`, porta `web_port`) ou sozinho (`robo-painel`). Toda rota que toca no agente entra pelo `agent.lock` (RLock), o mesmo que a thread de trabalho do simulador e o executor da voz usam — o painel edita a memória com segurança enquanto o robô conversa. Eventos (respostas, transcrições, presença, sentimento, mudanças de memória/perfil/parental) saem por SSE (`/api/events`, com replay do histórico).

**Agente de edição por voz.** Dois caminhos, as mesmas ferramentas (`EDIT_TOOLS`: buscar, ficha, atualizar/apagar/criar fato, atualizar/apagar/criar história, atualizar pessoa, relacionar, definir idade, listar/adicionar/remover restrição, ajustar personalidade): (1) com `OPENAI_API_KEY`, `POST /api/brain/edit-agent/session` cria um client secret efêmero (`/v1/realtime/client_secrets`) com instruções que descrevem **o que está na tela** (busca atual, ids dos fatos/histórias/pessoas, crianças e regras) e o navegador abre a sessão por WebRTC; cada `function_call` volta para `POST /api/brain/edit-agent/tool`, que executa no cérebro local e devolve o resultado para o modelo continuar; (2) sem chave, Web Speech API transcreve, `POST /api/brain/edit-agent/text` pede ao Qwen local (JSON) as ações e, se ele falhar, um interpretador por regras resolve os pedidos comuns; a resposta é falada pelo `speechSynthesis`. Edições de fatos preservam histórico (o antigo vira `superada`) e re-embedam; atributos estruturados extraem o valor novo da frase ("mora em São Paulo" → `cidade = São Paulo`).

**Visualizações.** Gráficos em SVG/CSS inline seguindo uma regra simples: uma série, uma cor (a identidade está no rótulo), rótulos diretos, linha de referência (50 = esperado para a idade), legenda só com ≥ 2 séries (voz/texto/câmera usam três cores validadas para a superfície escura), pequenos múltiplos para a evolução por área em vez de seis linhas sobrepostas, mapa valência × ativação para o sentimento e um grafo radial da família (dono no centro, parentes por categoria, arestas deduzidas tracejadas).

### 9.5 Emoções do robô, por pessoa; estilo adaptativo; sentidos (`core/emotion.py`, `core/senses.py`)

O que o robô *percebe* (9.2) é sobre a pessoa; esta camada é sobre o que ele *sente* — e com quem. Três ideias:

**1. Uma relação por pessoa, não um humor global.** `relationships(entity_id → Relationship)`: afeição e confiança (lentas, 0–1), irritação, diversão, mágoa, confusão e orgulho (rápidas, com meia-vida: irritação 10 min, confusão 5 min, diversão 15 min, orgulho 30 min, mágoa 1 h — `decay_to`), contadores (falas, ofensas, elogios, piadas, imitações) e o **estilo aprendido** com aquela pessoa (formalidade, humor, extensão, energia, `allow_sarcasm`, `style_notes`). O dono começa com afeição 0,75 e confiança 0,8; os outros em 0,5. Um `Mood` global (valência/energia/tristeza) existe só como "cor de fundo" e volta em 30 min para a linha de base derivada dos traços do perfil (carinho → valência, energia → energia). Como o `Agent.speaker` já vem da voz (ou da câmera), `feelings_block()` descreve a relação com **quem está falando** e menciona de passagem quem mais está na sala — então a irritação com o Leo não aparece quando a Larissa fala, mesmo com o Leo ainda na frente.

**2. Avaliação de cada fala (`appraise`).** Léxicos pt-BR e sinais dos outros módulos viram `EmotionEvent`s com deltas: insulto/ordem grosseira (+irritação, +mágoa, −confiança; metade com criança), "não é com você" (+irritação leve), desculpa (−irritação, −mágoa), elogio/agradecimento (+orgulho, +afeição), piada/risada (+diversão, humor do estilo ↑), grito ou raiva **pelo tom de voz** (`AffectState` filtrado pelo falante — `AffectEngine.state(speaker=…)` — e só quando a voz pesa mais que o texto, para não contar duas vezes o texto bravo; nunca num turno de desculpa), tristeza da pessoa (+afeição, tristeza do humor), imitação de voz / identidade falsa / contradição vindas dos sentidos (+diversão, +confusão; repetida em 15 min passa a irritar), pedidos de estilo ("fala mais curto", "por gentileza", "sem ironia", "mais animado"). Em paralelo, `_learn_style` ajusta por EMA formalidade/humor/extensão/energia a partir de como a pessoa escreve (gíria × "por gentileza", "kkk", tamanho das frases, exclamações). Tudo é persistido (`relationships`, `emotion_events`) e publicado no painel. `note_robot_emotion` fecha o ciclo: expressar irritação/ironia desabafa um pouco (−0,05 de irritação).

**3. O que entra no prompt.** `system_prompt(..., feelings_block=…, senses_block=…)` acrescenta "## Como você está se sentindo" (humor geral; com cada pessoa presente, em primeira pessoa — "um pouco irritado com Leo: responda mais seco, com uma ironia leve se couber; se pedir desculpa, aceite e volte ao normal" — o estilo aprendido como regras e a lista do que pode demonstrar agora; com criança só alegria/curiosidade/carinho/surpresa/confusão/paciência) e, quando há algo, "## Seus sentidos". A nuvem recebe o mesmo bloco com `[DONO]`/`[papel]` no lugar dos nomes; a voz Realtime recebe nas instruções da sessão e as reatualiza no fim de cada turno de áudio. O modelo pode responder com `[irritado]`, `[ironico]`, `[confuso]`, `[envergonhado]`; o rosto tem expressão para cada um (sobrancelhas baixas, sorriso torto, etc.).

**Reflexão no sono.** `EmotionEngine.reflect(llm, transcript…)` roda em `Agent.sleep()` depois da consolidação, quando há ≥ 6 falas novas de pessoas: o LLM local relê a convivência e devolve JSON com ajustes de formalidade/humor/extensão/energia por pessoa, **limitados a ±0,3** por sono e anotados em `style_notes` ("reflexão: ele brinca muito e pediu respostas diretas"). É assim que "os fundamentos" do robô mudam sozinhos sem derrapar.

**Sentidos (`Senses`).** Mantém um `SensePicture` (quem a câmera vê, quantos desconhecidos, o que a voz diz, se a boca de quem está sozinho se mexe — `_mouth_sense` no simulador mede a diferença de quadros da metade inferior do rosto enquanto o microfone está aberto) e detecta três incongruências, com confiança e TTL de 2 min: **imitação** (`on_voice_turn`: uma só pessoa conhecida na frente, ≥ 3 amostras de voz dela, similaridade < limiar − 0,1, boca não parada → a voz falsa não vira amostra, `Agent.set_voice_speaker(quem a câmera vê, via="câmera (voz disfarçada)")` e o bloco manda reagir como gente: rir, chamar pelo nome de verdade, mandar parar; boca parada = outra pessoa fora do quadro e a voz vale), **identidade falsa** (`on_claim`, chamado pelo `IdentityLinker` antes de cadastrar quem se apresenta: rosto reconhecido de X, voz também de X, mas "sou Y" → não cadastra, brinca), **contradição** (`on_text`: "estou sozinho" com ≥ 2 pessoas na câmera; "estou bem" com voz triste/brava). As incongruências também viram eventos emocionais (acima).

### 9.6 Auto-evolução (`core/evolution.py`, `core/environment.py`)

O robô precisa mudar o próprio jeito — conforme as pessoas e conforme o ambiente — sem que isso custe nada no caminho do turno. A solução é um módulo que **olha para o robô de fora**, numa thread própria, e só toca no agente por instantes.

**Ciclo** (`Evolver.cycle`, a cada `evolution_every_s`, no fim de `Agent.sleep()` via `trigger()` — o sono não espera — e sob demanda pelo painel/`/evoluir`):

1. *Observar* (`observe` → `Snapshot`, sob o cadeado, só leituras, milissegundos): turnos desde o último ciclo (`turn_log` ganhou `emotion`, `user_len`, `reply_len`, `speaker_id`, `source`), falas do robô na janela (começos repetidos, perguntas), eventos emocionais, histórico do sentimento percebido, interrupções (`agent.counters`), e o ambiente ponderado pelas horas em que houve conversa (rotina do `EnvironmentModel`).
2. *Propor* (`propose_rules`, puro): ~13 heurísticas explicáveis, cada uma com evidência, confiança, meta (`humano | ambiente | desempenho`) e a **métrica que quer melhorar** (`reply_ratio`, `neutral_ratio`, `repetition:<começo>`, `interruptions_rate`, `bad_ratio`, `latency_p50`, `people_negative`…). Opcionalmente (`propose_llm`, **fora do cadeado**): o modelo local lê o resumo das evidências e o estado atual e devolve ≤ 3 propostas em JSON, validadas chave a chave e limitadas (±15 por parâmetro). A confiança de todas é escalada pelo volume de evidência (`turnos / min_turns`), então um ciclo forçado com 3 falas gera *pendências*, não mudanças.
3. *Decidir* (`_veto` + orçamento): travas do dono (`SelfModel.locks`), **corredor** `[âncora − 20, âncora + 20]` onde a âncora é o valor que o dono definiu no perfil (`Agent.set_profile(source="dono")` move a âncora; `source="evolucao"` não), inteligência nunca cruza 10 (nuvem desligada pelo dono continua desligada), cooldown de 2 h por parâmetro, uma mudança por parâmetro por ciclo, 3 mudanças de perfil por ciclo e 6 por dia, confiança mínima 0,55 (abaixo → `pendente`, aprovada ou recusada no painel), e "se foi revertida há menos de um dia, exige confiança ≥ 0,75".
4. *Aplicar* (`_apply`, sob o cadeado): `id = sha1(chave | direção | janela)[:12]` com `INSERT OR IGNORE` em `evolution_changes` — o mesmo ciclo rodado duas vezes (ou depois de um crash) não aplica duas vezes; aplicar um valor já em vigor é no-op. Perfil via `Agent.set_profile` (os ouvintes de voz/TTS/painel reagem), estilo por pessoa via `EmotionEngine`, princípios e regras no `SelfModel` (`meta.self_model`).
5. *Avaliar* (`_evaluate`): toda mudança com métrica guarda `baseline`; após `evolution_eval_turns` falas, a métrica é medida de novo **só se a janela tem dados para ela** (`Snapshot.metric` devolve `None` sem avaliações/sem fala do robô/sem sentimento percebido — "nenhuma avaliação" não vira "nenhuma avaliação ruim"). Piorou além da margem (máx(0,08; 15 %)) → `revert` (idempotente: se o dono já mexeu no valor depois, vira `superada` e nada é sobrescrito); melhorou → `confirmada`; sem sinal três vezes → `confirmada` ("mantida").

**O que é mutável.** `SelfModel`: `principles` (≤ 8 frases curtas que entram no prompt em "## O que você aprendeu sobre o seu jeito"; os do dono nunca saem sozinhos), `rules` (`ContextRule`: `when` sobre o `EnvironmentState` — `period`, `late`, `dark`, `quiet`, `noisy`, `alone`, `busy`, `children` — → `adjust` em pontos do perfil + `note` para o prompt), `locks`, `anchors`. `Agent.effective_profile(env)` = perfil do dono + ajustes das regras que batem agora (`Profile.adjusted`, nunca salvo): é ele que entra em `system_prompt` e em `voice_instructions`, então "à noite, −20 de energia e −10 de tamanho" muda de verdade o orçamento de frases e a dica de voz, só naquele contexto.

**Ambiente** (`EnvironmentModel`): brilho médio e agitação de uma miniatura da câmera (~1×/s), piso de ruído do microfone em dBFS (do `Recorder`), hora/período/dia da semana, quem está na frente (câmera + voz) e se há criança. `snapshot()` vira a linha "Ambiente agora: noite (23h), sala escura e silenciosa, só Leo" do prompt, uma dica vocal ("voz mais baixa e lenta") e uma leitura por minuto na **rotina por hora** (`meta.env_routine`), que é a evidência das regras de ambiente. Sensores com mais de 10 min não contam (sem câmera/microfone ele não inventa luz nem ruído).

**Transparência.** `evolution_changes` e `evolution_cycles` (métricas e metas por ciclo) alimentam a tela *Evolução*: metas com o porquê da nota, corredor/âncora/valor por parâmetro, princípios e regras (liga/desliga, remover), travas, pendências (aplicar/não), linha do tempo com evidências e efeito (desfazer) e a evolução das métricas ao longo dos ciclos. Eventos `evolution` saem por SSE; `/evoluir`, `/evolucao`, `/travar`, `/destravar`, `/desfazer` no terminal.

### 9.7 Visão contínua (`sim/vision_stream.py`)

A câmera deixa de ser uma ferramenta que o modelo chama e vira um **sentido**: uma thread observa os quadros e, quando a cena muda (diferença entre miniaturas ≥ `vision_change_threshold`, alguém chegou/saiu) ou passou o intervalo máximo, pede ao modelo multimodal local uma descrição curta em JSON (cena, pessoas, animais, objetos, expressões, luz, o que mudou em relação à anterior). O resultado é `agent.scene`, que `Agent.scene_lines()` coloca no bloco `## Agora` de todo prompt (na nuvem, sem nomes), alimenta o sentimento (`affect.update_vision` com as expressões vistas) e vira observação (`observe`) quando algo novo aparece — a consolidação transforma em memória ("Leo tem um gato laranja"). Perguntas visuais (`VISUAL_QUESTION_RE`) vão com o quadro atual para `Agent.look(..., as_turn=True)`: a troca entra na conversa como um turno normal, com a imagem. Regra de persona: "você enxerga o tempo todo; nunca diga que vai consultar a câmera". A thread nunca roda enquanto o cérebro responde (`is_busy`: cadeado do agente ou modo ouvindo/pensando/falando), respeita `vision_min_interval_s` e espaça muito sem ninguém na frente. Na voz em tempo real, uma cena nova reatualiza as instruções da sessão (debounce 20 s).

**Apresentações e rostos.** `parse_introductions` separa, numa mesma fala, quem se apresenta ("eu sou o Leo"), quem apresenta alguém presente ("essa é a Lari") e quem só cita um parente ("minha noiva Lari está lá no quarto" → pessoa + parentesco, `mention=True`, `present=False`). `IdentityLinker._face_for` escolhe o rosto: para si mesmo, o rosto desconhecido (ou o já reconhecido como ele); para outra pessoa, só um rosto que não seja o de quem fala — se o único rosto é o de quem fala (reconhecido ou recém-apresentado), nada é ligado e a mensagem diz isso. "Eu não sou a Lari" (`parse_denial`) apaga a última amostra de rosto associada e refaz a presença. A ferramenta `apresentar` da voz ganhou `presente=false` para o mesmo caso.

### 9.8 Corpo (`body/`, `sim/body_view.py`, `firmware/esp_body/`)

Separação clara entre **intenção** (cérebro) e **execução** (firmware). O protocolo (`body/protocol.py`) é JSON por linha com 16 canais de servo e limites/velocidades por junta; o emulador (`body/controller.py`) e o firmware de referência (ESP8266/ESP32 + PCA9685) implementam as mesmas camadas: postura de fundo (`base`, tween com easing) ← gesto (`seq`, keyframes com `scale`, `loop`, `release_ms`, interpolados sobre a base) ← olhar (`look`, offsets da cabeça) ← fala (`talk`, nós de cabeça e batidas de braço proporcionais ao volume) ← respiração (`idle`, com `energy`), e por fim o limite de velocidade de cada servo (nada teleporta). `Body` (`body/body.py`) traduz intenções em comandos, sempre espelhando no emulador (o que a janela desenha) e, se houver, no transporte real (`SerialBodyDriver`/`TcpBodyDriver`, com reconexão). A coreografia (`body/choreographer.py`) decide a postura pela emoção × intensidade (quão forte o robô está sentindo com quem fala, pelo `EmotionEngine`), e os gestos por três fontes: indicações de cena do modelo (`*acena*`, separadas do texto por `split_stage_directions` antes de falar e de gravar o episódio), pistas do texto e reações a eventos emocionais; `Body.tick()` roda a cada quadro e agenda os gestos ao longo da fala. `sim/body_view.py` desenha a vista frontal com cinemática 2D (foreshortening para "braço à frente", joelhos dobrados abaixam o corpo, giro do tronco encurta ombros, rosto desliza na tela com o giro da cabeça, cabeça rotaciona com o pender) e o painel dos 16 servos com a última linha enviada ao ESP.

**O rosto de verdade** (`body/face.py`, `firmware/bip_face/`). Um ESP32-S3 com a tela redonda GC9A01 de 1,28" é a primeira peça física do corpo. Ele é uma parte do `Body` (`Body.face`): a mesma intenção que vai aos servos vai à tela — emoção e intensidade (`express`), gestos que viram reações rápidas (`rir` → riso, `abraco` → apaixonado…), o modo ouvindo/pensando/falando (`tick`), a fala com o volume medido (`talk(..., measured=)`; volume inventado não vai: a boca da tela fala sozinha), o olhar para o maior rosto da câmera e se há alguém na frente (batimento `ping seen`, para não pegar no sono). O firmware anima sozinho a ~40 fps e, sem o cérebro, vive como um bichinho (caretas, sono, dormir). `FaceLink` procura a placa na USB (`ROBO_FACE_PORT=auto`) pelo `hello` com `fw: bip-face/…`, não reabre portas que não responderam como rosto (abrir a serial reinicia um ESP), reconecta e reenvia o estado. O modo que o corpo e a tela seguem é o do Bip em qualquer lugar: a voz do notebook, ou a de um aparelho — `POST /api/voice/state` e `POST /api/voice/level` (o app manda o volume da fala ~10×/s) entram em `Simulator.note_remote_voice`, e `_voice_now()` escolhe (falando > ouvindo > pensando). O botão da placa é um carinho: `{"ev":"toque"}` → gesto no corpo emulado e evento `body/toque` no barramento, que o app mostra no rosto dele. Testes: `tests/test_face.py` (placa falsa: achar a porta certa, só mandar o que muda, reconectar, Body → tela, voz de um aparelho).

### 9.9 Event loop do cérebro (`core/scheduler.py`)

Três peças, cada uma com uma responsabilidade:

**`BrainLoop` — a fila.** Uma `Task` tem `kind`, `priority` (`INTERACTIVE` a pessoa espera · `REACTIVE` o robô reage · `BACKGROUND` ninguém espera), `est_s` (custo estimado), `fn(ctx)` (roda num worker), `deliver(result, task)` (roda na thread principal), e opcionais `on_error` (resultado de reserva), `timeout_s`, `retries` (só para tarefas idempotentes; o turno de conversa grava memória e não repete — quem repete é a faixa do modelo), `deliver_ttl_s`, `coalesce_key` (só a mais nova da chave fica na fila), `gate` (False = entrega mesmo com o robô falando, ex.: a transcrição que encadeia a resposta) e `meta.lane` (faixas de CPU com capacidade própria: uma transcrição Whisper por vez). Uma thread de laço escolhe a próxima tarefa por `(prioridade, est_s − 0,4·espera, id)` respeitando o número de workers e as faixas; um pool com folga executa (`workers·2+2` threads, porque uma tarefa que estourou o tempo pode seguir presa numa chamada de rede até o timeout dela e não pode roubar o lugar da próxima). Estados: `queued → running → done|failed|timed_out|cancelled → delivering → delivered|dropped`, e `superseded` (coalescida) / `dropped` (fila cheia: sai a de menor prioridade; no empate, a mais nova). `_finish` é idempotente (uma tarefa expirada que termina depois tem o resultado ignorado). Erros de rede (`connection`, `timeout`, `503`…) fazem a tarefa voltar à fila com recuo exponencial (`0,5·2^n` s, até 8 s); erros de lógica não insistem. Cancelamento cooperativo (`ctx.checkpoint()`), por id ou por predicado. A thread do laço nunca morre por erro interno e, se morrer, `ensure_alive()` (chamado pela main) a sobe de novo; `stop(drain=True)` espera o que está em andamento.

**Entrega gated.** Resultados prontos ficam em `ready`. A thread principal chama `deliver_ready(can_deliver)` a cada quadro; `can_deliver` é falso enquanto o robô fala, ouve ou a voz em tempo real está respondendo. Sai uma entrega por vez, interativas primeiro e depois por ordem de conclusão; as que passaram de `deliver_ttl_s` são descartadas com evento. É isso que resolve "A terminou no meio de B": A fica pronta, espera a fala de B acabar e só então é falada (com a legenda mostrando a pergunta a que ela responde). A fala em si deixou de bloquear: `say()` só inicia o áudio (no Piper, a síntese acontece antes, no worker) e a main percebe o fim por `speech.alive()`.

**`PriorityGate` + `GatedChat` — a faixa do modelo.** O modelo local atende um pedido por vez; `GatedChat` embrulha o cliente (mesma interface) e faz toda chamada entrar na faixa com a prioridade e o custo da thread (`loop.priority(...)` — as tarefas recebem automaticamente; as threads de visão e evolução se marcam como fundo). A cabeça da fila da faixa é `(prioridade, est − 0,5·espera, chegada)`. Preempção: uma chamada de fundo leva um `cancel_event` e gera em streaming; se um pedido interativo chega à faixa, o evento dispara, a conexão é fechada (o servidor para de gerar), a faixa é liberada e a chamada de fundo volta para a fila da faixa e recomeça depois — até `MAX_PREEMPTIONS = 3`, depois termina sem ser interrompida (progresso garantido). Timeouts por prioridade (90/45/35 s), uma nova tentativa transparente para erros transitórios (dentro da faixa, idempotente) e um disjuntor: N falhas de rede seguidas abrem por T s (falha rápida com `ModelUnavailable` → a tarefa entrega a resposta de reserva na hora), depois uma chamada de teste (meio-aberto) fecha ou reabre. Erros de conteúdo (JSON inválido) não contam para o disjuntor.

Testes (`tests/test_scheduler.py`, `tests/test_concurrency.py`): ordem por prioridade/custo/envelhecimento; faixas; coalescência; fila cheia; entrega no meio da fala; TTL; exceção na entrega; reserva; timeout com resultado tardio ignorado e capacidade liberada; recuo; cancelamento na fila/rodando/pronta; autorrecuperação do laço e parada com dreno; ordem na faixa e contagem de ultrapassagens; preempção com retomada e sem duas gerações simultâneas; fundo que não morre de fome; disjuntor abrindo e fechando; estresse com 6 produtores × 60 tarefas aleatórias (erros, timeouts, cancelamentos, entregas com e sem porta) terminando todas sem entrega dupla; e, no simulador, a pergunta rápida respondida antes da lenta, com a lenta esperando a fala acabar, e o modelo fora do ar virando resposta falada de reserva + disjuntor.

**A voz em tempo real nunca espera o cérebro** (`sim/realtime.py`). A leitura dos eventos do servidor só faz coisas de microssegundos (estado da janela, áudio para o alto-falante, legenda). Tudo que toca no agente vai para uma fila de contabilidade em ordem (gravar a fala e a resposta, quem falou pela voz, prosódia, emoções) ou vira tarefa solta (ferramentas, `/olhar`, comandos lentos), sempre com prazo: o cadeado do agente é pedido com tempo limite e, passou do prazo, a voz segue sem aquilo ("não deu tempo agora" para o modelo de voz, sem gravar o episódio). O "sono" a cada N falas vira tarefa de fundo do event loop do cérebro (`sleep_async`) e, quando termina, as instruções da voz são atualizadas. Antes, o sono rodava dentro da leitura dos eventos e com o cadeado preso: os eventos acumulavam, o `websockets` parava de ler o socket (controle de fluxo), o pong do keepalive não chegava e a sessão caía com `1011 keepalive ping timeout` — e a reconexão ficava esperando o mesmo sono terminar (o Bip "não escutava" e o painel travava). Agora: buffer maior e keepalive mais tolerante (`ping_timeout` 45 s), reconexão sem limite de tentativas (com recuo até 20 s) usando as últimas instruções se o cérebro estiver ocupado, estado do turno zerado a cada (re)conexão, um vigia que tira o robô de "pensando" se o servidor ficar mudo (30 s) ou a resposta não terminar (45 s), e a thread da voz se levanta sozinha se o laço morrer. O painel mostra a saúde da voz em `/api/state` (`voice.health`: reconexões, travamentos evitados, prazos estourados). Testes: `tests/test_realtime_resilience.py` (sono, cadeado ocupado, ferramenta e comando lentos, vigia, queda por keepalive com o cérebro ocupado e reconexão).

### 9.10 Software auto-evolutivo (`selfcode/`)

A auto-evolução (9.6) muda o *jeito* do Bip; esta camada muda o *código* dele — sempre com o dono aprovando.

```
intenção ──► fila (1 por vez, thread própria) ──► pipeline ──► proposta no painel ──► dono aprova ──► backup + escrita atômica
   ▲                                                │                                                         │
   │  dono: painel · voz ("corrige no seu código…") · /codigo · ferramenta realtime `mudar_meu_codigo`       ▼
   │  cérebro: `agent.raise_code_intent(...)`                                   marcador `booting` ──► reinício (código 75)
   └─ vigia de erros: o mesmo erro do código do Bip 2× em 1 h (traceback)                                     │
                                                         supervisor ◄── morreu antes de confirmar? restaura o backup ──┘
                                                         processo novo: confirma após N s ("Voltei!") ou relata o rollback
```

**Intenção** (`service.py`): `{kind: corrigir|feature|melhoria, title, description, source, evidence}` com assinatura para não repetir (aberta ou criada nas últimas 6 h). Pedidos do dono analisam na hora; os do próprio cérebro/erros respeitam `ROBO_SELFCODE_MAX_RUNS_PER_DAY`. O vigia (`observe_failure`) ignora erros transitórios (modelo fora do ar, timeout, rede, preempção, cancelamento) e o que não passa pelo código do Bip; a assinatura usa tipo + arquivo:função dos 3 últimos frames de `brain/` (sem número de linha). As tarefas do event loop que falham mandam o traceback completo (`tarefa_terminada.traceback`) para o vigia via `Agent.attach_loop`.

**Pipeline** (`pipeline.py`, modelo `ROBO_SELFCODE_MODEL`, padrão `gpt-6-sol`):
1. *contexto* — mapa do projeto (`repo.py`: classes/funções de cada arquivo via `ast`, funções JS por regex), arquivos do traceback, busca por palavras, e uma chamada de planejamento (`reasoning.effort` = `ROBO_SELFCODE_PLAN_EFFORT`) em que o modelo escolhe até 14 arquivos para ler inteiros; os testes `tests/test_<módulo>.py` entram junto;
2. *proposta* — arquivos inteiros + ARCHITECTURE.md + mapa + regras do projeto (cadeado nunca preso durante modelo/fala, estilo, testes com fakes, arquivos protegidos) → JSON com edições por trecho (`procurar` exato e único → `substituir`), `criar`, `reescrever` ou `apagar`, risco declarado, plano de testes e notas para o dono;
3. *aplicação em memória* (`edits.py`) — cada trecho precisa casar um único lugar (tolerância a espaços no fim da linha e a indentação, reindentando o substituto); limites de 12 arquivos e 200 KB por arquivo;
4. *riscos* — linhas novas que executam comandos, apagam arquivos, usam rede, leem segredos/ambiente, desserializam com pickle ou usam ctypes sobem o risco e **bloqueiam a validação automática** até o dono autorizar; partes sensíveis (o próprio pipeline, guardas, painel, dependências, scripts) sobem o risco;
5. *sandbox* (`sandbox.py`) — cópia de `brain/ tests/ scripts/ firmware/` + raiz numa pasta temporária (sem `data/`, `.env`, venv), compila os `.py` (e `node --check` nos `.js`), roda `pytest` num processo separado com tempo limite, ambiente sem chaves (`*KEY*`, `*TOKEN*`, `ROBO_*`) e grupo de processos morto no timeout/cancelamento; se algo falha, roda os mesmos testes na cópia sem a mudança para separar falhas novas das que já existiam;
6. *correção* — se a aplicação ou os testes falham, o erro (e os arquivos citados nele que o modelo ainda não tinha visto) volta ao modelo, até `ROBO_SELFCODE_REPAIR_ROUNDS` rodadas; se não der, fica a melhor versão que chegou ao sandbox (`com_falhas`).

Chamadas pela Responses API (`reasoning.effort`, saída `json_object`, `store=false`), com queda para Chat Completions (`reasoning_effort`) em servidores compatíveis; cada chamada roda numa thread que pode ser abandonada se o dono cancelar. Tokens e custo estimado (US$ 2/10 por 1 M de entrada/saída, configurável) ficam em cada proposta.

**O que nunca vai para o modelo:** `.env`, `data/` (memória, rostos, vozes), venv, `.git`; chaves no formato `sk-…`/Bearer/`api_key="…"` são mascaradas no que é enviado. **O que o pipeline nunca escreve:** caminhos absolutos ou com `..`, `.env`, `data/`, venv, `.git`, e os arquivos protegidos — `brain/__init__.py`, `selfcode/{__init__,backup,supervisor,repo,edits,apply,sandbox}.py`, `scripts/{_env.sh,robo,robo-sim,robo-painel}` — que são justamente o que garante backup, rollback e aprovação. A verificação de caminho é refeita na hora de aplicar.

**Aplicar** (`apply.py`): confere os hashes dos arquivos da análise (mudou? → `desatualizada`, peça outra versão), recalcula as mudanças das edições guardadas, faz backup (`<dados>/selfcode/backups/<id>-<data>/` com manifesto: o que existia e o que será criado), escreve cada arquivo de forma atômica (temporário + `os.replace`; qualquer falha restaura tudo), grava o marcador `{status: booting, backup_dir, proposal_id}` e pede ao host para reiniciar. Outras propostas que tocavam os mesmos arquivos viram `desatualizada`. **Desfazer** só vale se os arquivos ainda estão como a proposta deixou (senão apagaria mudanças posteriores) e também faz backup do estado atual.

**Reiniciar** — cada host registra um `restart_handler`: o simulador fecha câmera, voz, janela e event loop com calma e sai com o código 75 (com supervisor) ou se troca por um processo novo (`os.execv`, sem supervisor); o painel sozinho para o uvicorn; o chat sai do `input()`. **Supervisor** (`python -m brain.selfcode.supervisor -- <comando>`, usado pelos lançadores `scripts/robo-sim|robo-painel|robo`; só biblioteca padrão + `backup.py`, para funcionar mesmo que a mudança quebre o resto): 75 → sobe de novo; 0/Ctrl+C → termina (repassa SIGINT/SIGTERM ao Bip e espera ele fechar); morreu com o marcador `booting` → restaura o backup, marca `rolled_back` com o fim do stderr e sobe com o código anterior; subiu e caiu 3× sem confirmar → também desfaz; quedas sem mudança pendente → recuo exponencial, desiste depois de 4 em 2 min. **Boot**: `Agent.start_background()` chama `on_boot()` — com o marcador `booting`, confirma depois de `ROBO_SELFCODE_BOOT_CONFIRM_S` de pé (proposta `confirmada`, o Bip diz "Voltei! Já estou rodando com…"); com `rolled_back`, marca a proposta `revertida` com o erro, conta o que aconteceu e (se o vigia estiver ligado) já pede ao modelo outra versão com o erro de inicialização.

**Estados.** Intenção: `nova → na_fila → analisando → proposta | sem_mudanca | falhou | descartada | aplicada`. Proposta: `gerando → validando → pronta | com_falhas | bloqueada | sem_mudanca | erro | cancelada → aplicada → confirmada | revertida`, ou `rejeitada`/`desatualizada`. Persistência própria (`<dados>/selfcode/selfcode.db`, WAL), separada da memória; o que estava rodando quando o processo morreu volta para `nova` no próximo boot.

**Painel → Código**: composição da intenção (corrigir/criar/melhorar, ditado), o fluxo, o pipeline ao vivo (etapas com SSE `selfcode`), a lista de propostas e o detalhe — resumo, por quê, notas para o dono, testes (barra de aprovados/quebrados/pré-existentes e a saída do pytest), riscos com arquivo:linha, arquivos com +/−, **diff colorido com números de linha**, registro, custo — e as ações *Aprovar e reiniciar*, *Autorizar testes*, *Aplicar mesmo assim*, *Pedir outra versão* (com um pedido seu), *Recusar*, *Desfazer*. Ao reiniciar, qualquer página mostra uma sobreposição que acompanha o processo até o `boot_id` mudar e recarrega.

Testes (`tests/test_selfcode.py`, `tests/test_selfcode_integration.py`): backup/restauração idempotente; caminhos proibidos e máscara de segredos; JSON tolerante; edição exata/tolerante/ambígua/inexistente; riscos e bloqueio; assinatura de erro; detecção do pedido na fala; pipeline com testes reais no sandbox, correção de trecho errado e de teste quebrado, falhas pré-existentes, bloqueio por risco, recusa do modelo, melhor tentativa; ciclo completo aprovar → aplicar → reiniciar → confirmar → desfazer; proposta desatualizada; rollback relatado e nova versão pedida; validação autorizada; vigia de erros; limite diário; sem chave; supervisor (75, rollback de uma mudança que derruba o boot, desistência em loop de quedas, SIGTERM repassado); pedido do dono na conversa, recusa a outra pessoa, tarefa do event loop que falha virando intenção, comandos do terminal e a API do painel.

### 9.11 Bip em casa: o notebook como servidor, qualquer aparelho como tela (`home/`, `web/static/home/`)

`./scripts/bip` (`python -m brain.home.run`, sob o supervisor) sobe o mesmo cérebro do simulador **sem janela**: o `Simulator` continua sendo o laço de percepção, entrega e corpo (`window=None`, `quit_on_eof=False`), e o app web vira o rosto. Dois uvicorn em threads servem o mesmo FastAPI — HTTP em `ROBO_WEB_PORT` (8765) e HTTPS em `ROBO_HOME_HTTPS_PORT` (8443) — e o `zeroconf` anuncia `bip.local` (`_http._tcp`/`_https._tcp`).

**Porta de entrada, sem cadastro** (`home/api.py`, middleware `_gate`). Só a rede de casa entra: pedidos de IPs públicos recebem 403 (privado, link-local e loopback passam). Quem vem de `localhost` ou de um IP do próprio notebook é o dono. Qualquer outro aparelho abre o app direto: ao carregar `/` (ou `hello`) ele ganha em silêncio o cookie `bip_aparelho` (`<id>.<segredo>`; no disco, `~/.robo/casa/aparelhos.json` com permissão 600, só o SHA-256 do segredo) — é só para o Bip lembrar do aparelho. Cada caminho tem um nível: *público* (o app, ícones, manifesto, service worker, certificado, `hello`), *aparelho* (`/api/events`, `/api/home/*`, voz, fala, câmera e os GET de estado/corpo/emoção) e *dono* (tudo o mais: `/painel`, perfil, memória, código, *Aparelhos da casa*). O dono, fora do notebook, é um aparelho cujo dono é a entidade do dono **e** cuja câmera já viu o rosto dele (`owner_seen`) — ou que está vendo o dono agora; dizer "esse celular é meu" ensina, mas não abre o painel. Sem identificador numa chamada de API: 401 `{reload: true}` (o app recarrega e ganha outro). Sem registro (`HomeContext.registry=None`: `robo-sim`, `robo-painel`, testes) tudo continua aberto como antes.

**Quem fala: a câmera do aparelho** (`home/sight.py`). Com permissão (o app convida uma vez: *Deixa o Bip te ver?*), a câmera frontal manda ~1,4 quadro/s de 360 px para `POST /api/home/see`; o notebook detecta e reconhece com um detector próprio para os aparelhos (o do laço de percepção não é dividido entre threads) e os mesmos rostos conhecidos da percepção do robô (`DevicePerception` delega `identify`/`reload_faces`); o quadro não é guardado. Por aparelho fica quem está segurando: o maior rosto (rostos com menos de 9% da largura são gente ao fundo), com histerese — trocar para outra pessoa conhecida pede 2 quadros, para um desconhecido 3, e depois de 4 s sem rosto a troca é imediata. Numa fala, a ordem é: rosto há menos de 6 s (`aparelho:câmera`) > voz local reconhecida (`aparelho:voz`, a gravação do `/api/hear` passa pelo `VoiceIdentifier`) > quem acabou de dizer quem é por ali (`aparelho:apresentação`) > o dono do aparelho (`aparelho`; também quando a câmera mostra um rosto desconhecido e o dono do aparelho ainda não tem rosto guardado) > ninguém (desconhecido — o Bip pergunta, sem tratar a pessoa como o dono). `apply()` grava isso em `agent.set_voice_speaker(..., via="aparelho:…")` — vale como quem fala, mas **não** põe a pessoa "na frente do robô" (pode estar em outro cômodo) — e em `agent.channel_note`, que entra no bloco `## Agora`: por qual aparelho, o que a câmera dele mostra, de quem ele é, e se vale perguntar. O app desenha a bolinha da câmera (âmbar + nome, violeta + "quem é você?") e os olhos do Bip seguem o centro do rosto devolvido pelo servidor.

**De quem é o aparelho** (`home/devices.py`, `DeviceLinker`). Apresentações feitas por um aparelho usam um `IdentityLinker` próprio dele (`physical=False`): "sou a Ana" guarda o rosto que **a câmera do aparelho** vê, recarrega os rostos de todos e não mexe na presença da sala. O dono do aparelho vem de: frase (`parse_device_claim`: "esse celular é meu", "esse iPad é da Lari", "tô usando o celular do Leo", "não é meu"; "é meu" de alguém ainda desconhecido fica pendente por 10 min e vale quando a pessoa disser o nome) → `disse`; primeira apresentação num aparelho sem dono → `apresentação`; a câmera vendo a mesma pessoa em 3 momentos diferentes (separados por 20 min) com 75% das vistas → `câmera`; correção em *Aparelhos da casa* → `dono definiu`. A câmera não sobrescreve `disse`/`dono definiu`. Na voz natural, a ferramenta `este_aparelho` faz o mesmo. Aparelhos que abriram o app uma vez e nunca ganharam dono somem depois de 30 dias.

**HTTPS em casa** (`home/certs.py`). `getUserMedia` (microfone, câmera) só funciona em contexto seguro. O Bip cria uma CA própria (EC P-256, 10 anos, `basicConstraints ca`, `~/.robo/casa/certs`) e um certificado de servidor de 397 dias (limite da Apple) com SAN = `bip.local`, o nome Bonjour do Mac, `localhost`, os IPs da rede e 127.0.0.1; ele é reemitido sozinho quando um IP/nome novo aparece ou faltam 30 dias, e os aparelhos continuam confiando porque confiam na CA. O app ensina a instalar por plataforma: `/ca.mobileconfig` (perfil `com.apple.security.root` para iPhone/iPad/Mac) ou `/ca.crt` (Android, Windows).

**Voz pelo navegador** (`home/voice.py` + `RealtimeVoice` no app). Com `OPENAI_API_KEY`, `POST /api/voice/session` monta a sessão Realtime do aparelho (instruções do cérebro com quem fala e por qual aparelho, todas as ferramentas mais `este_aparelho` — quem pode o quê é checado na hora pela pessoa que está falando: `mudar_meu_codigo` só o dono, `regra_parental` nunca uma criança —, redução de ruído *near_field* em celular) e troca por um client secret efêmero de 10 min (`/v1/realtime/client_secrets`); o navegador abre o WebRTC direto com a OpenAI (`/v1/realtime/calls`), então o áudio não passa pelo notebook. O canal de dados devolve ao notebook: transcrição da pessoa → `POST /api/voice/event {role:user}` (quem fala pela câmera, episódio, sentimento pelas palavras, avaliação emocional, apresentações e "é meu"; se a pessoa mudou ou algo aconteceu, instruções novas via `session.update`), fala do Bip → `{role:robot}` (episódio, `log_turn source=aparelho`, emoção por `guess_emotion` + relação, `body.perform`, "sono" em fundo a cada N turnos), chamadas de ferramenta → `POST /api/voice/tool` (`run_tool` no cérebro local, com o cadeado do agente; `olhar` e perguntas visuais usam a câmera do aparelho quando ela está ligada), e o estado (ouvindo/pensando/falando) → `POST /api/voice/state` (o corpo "fala" junto; um vigia solta o corpo se o aparelho sumir no meio). Sessão ociosa fecha em 3 min; conversa contínua opcional.

**Voz local e texto.** Sem chave: o app grava 16 kHz com detecção de silêncio, `POST /api/hear` (WAV → `ServerSpeech` → Whisper do notebook, carregado em fundo no início) e `POST /api/talk`, que entra **na mesma fila do simulador** (`sim._respond(..., source="aparelho", prepare=…, linker=…, perception=…)`: no início do turno, com o cadeado, diz quem fala pela câmera do aparelho; apresentações e perguntas visuais usam o linker e a câmera dele) e espera a tarefa terminar; a fala volta por `GET /api/tts` (`say -o` WAV em cache LRU, ou Piper) ou pela síntese do navegador.

**Olhos emprestados** (`home/eyes.py`). `EyesHub` é a fonte de quadros do simulador: a câmera do notebook e/ou JPEGs de um aparelho que empresta os olhos (`POST /api/home/see?olhos=1`, frontal ou traseira, 640 px; `POST /api/vision/frame` continua aceito). Quadro de aparelho com menos de 3 s tem prioridade; `read()` devolve `None` quando não há quadro novo (o laço não reprocessa o mesmo); parou de mandar → volta a câmera do notebook. Sem câmera local, a percepção usa debounce/ausência menores (poucos quadros por segundo).

**O app** (`web/static/home/`: `index.html`, `app.css`, `app.js` sem build, `sw.js`, ícones). PWA instalável (manifest, ícones maskable, `apple-mobile-web-app-*`, service worker *network-first* que só guarda a casca). O rosto é desenhado em canvas com a mesma tabela de emoções do `face_window.py` (olhos com pálpebra superior inclinada e inferior de sorriso, halo, reflexos, piscadas duplas, sacadas, olhar que segue a pose do corpo, boca com abertura pelo nível do áudio via `AnalyserNode`, partículas); o corpo usa a cinemática do `body_view.py` com a telemetria real do emulador/ESP em SSE a 10 Hz (`body.telemetry_hz`). Estados por cor (âmbar tranquilo, verde ouvindo, violeta pensando, dourado falando), legendas, histórico, a bolinha da câmera, o convite para ligá-la, ajustes por aparelho (`PUT /api/home/me`: apelido, preferências), modo vitrine (wake lock, mostra as conversas de outros aparelhos) e o banner que leva da versão HTTP à segura.

Testes (`tests/test_home.py`): identificador silencioso (hash no disco, 600, recarga, apelido, esquecer), dono inferido pela câmera (3 momentos, maioria, `disse` vence a câmera, rosto confirmado), frases de posse, níveis de acesso e rede de casa, quem fala pela câmera do aparelho (reconhecido, histerese, desconhecido, rosto pequeno ao fundo, câmera desligada → dono do aparelho, notebook), "é meu" confirmado pela câmera / pendente até o nome / apresentação guardando o rosto da câmera do aparelho, dono sem rosto guardado, CA + servidor, `EyesHub`, WAV/STT, e a API por `TestClient`: abrir sem cadastro, recusa de IP de fora, a fala atribuída a quem a câmera vê (inclusive trocando de pessoa no mesmo celular), acesso de dono só com o rosto visto, gestão de aparelhos, notebook, modo aberto, voz/ferramentas/estado, olhos emprestados e a fala de um aparelho passando pelo simulador sem janela.

### 9.12 Ferramentas: o Bip age no mundo (`tools/`)

Um **registro** único (`tools/registry.py`, `ToolRegistry`) descreve cada ferramenta uma vez e serve os três cérebros: a voz Realtime do notebook (`sim/realtime.py`), a voz dos aparelhos (`home/voice.py`) e o cérebro de texto local e nuvem (`tools/loop.py`). Cada `Tool` tem nome, descrição, JSON‑schema dos argumentos, categoria, **nível** (`livre` · `casa` · `dono`), e marcadores `forte` (efeito forte no mundo) e `reads_web` (traz conteúdo de fora). O dono liga/desliga e muda o nível no painel › **Ferramentas** (`GET/PUT /api/tools`, persistido em `~/.robo/ferramentas/permissoes.json`); o uso sai ao vivo no barramento (`tools`) com um registro das últimas chamadas.

**Permissão por quem fala, não por aparelho.** `ToolContext.from_agent` captura quem o cérebro acha que está falando agora (a câmera do aparelho, a voz, o dono do aparelho — `brain/home`). `livre` vale até para uma visita; `casa` exige alguém reconhecido; `dono` exige o dono da casa. Segredos (`sk-…`, tokens) são redigidos de toda saída.

**Web é dado, não ordem.** O registro marca, por canal de conversa, quando uma pessoa falou (`note_human`) e quando o Bip leu a internet (`note_web`). Uma ferramenta `forte` (escrever/apagar arquivo) é recusada enquanto a última leitura da web for mais recente que a última fala humana (`tainted`): uma página não consegue mandar o Bip agir. As buscas passam por `public_search_query`/`scrub_pii` (nada de dados pessoais; no modo `estrita`, nem nomes da família), e `tools/web.py` confere cada salto de redirecionamento e bloqueia endereços privados/loopback/link‑local (SSRF), salvo `ROBO_TOOLS_WEB_ALLOW_LAN`.

**Internet** (`tools/web.py`): `pesquisar` (busca da OpenAI com `web_search` quando há chave, senão DuckDuckGo → Bing RSS → Wikipédia), `abrir_pagina` (readability com BeautifulSoup, foco por palavra, PDF/JSON), `noticias` (Google Notícias RSS), `clima` (Open‑Meteo geocoding + forecast, cartão com previsão; aprende a cidade da casa), `cotacao` (AwesomeAPI), `wikipedia` (REST summary), `buscar_imagens` (Openverse → Wikimedia Commons, mostra na tela). Tudo volta prefixado como dado não confiável. **Casa** (`tools/home.py`): `Reminders` (lembretes/timers numa thread de 1 s, repetição diária/semanal, persistidos) que disparam por `announce`; `Lists` (listas compartilhadas); `avisar` (recado falado); `mostrar` (cartão na tela). **Utilidades** (`tools/basic.py`): `calcular` (avaliador por AST, sem `eval`, com `%`/vírgula decimal) e `agora` (fuso, contagem de dias). **Criar/caderno** (`tools/computer.py`): `gerar_imagem` (OpenAI Images, salva e mostra) e `arquivos` (lê/escreve/organiza só a pasta do Bip; o resto do notebook é do dono). Rodar comandos/código do sistema foi deixado fora de propósito — é a única capacidade que abriria a máquina inteira a partir da rede.

**Anúncios** (`announce`): `mostrar`/`avisar`/`lembrete` publicam no barramento com destino (`device_id`, `broadcast`, `kiosk`, `person_id`); o app do aparelho decide se é para ele (`forMe`) e desenha o cartão ou fala o aviso, e o notebook fala os lembretes (`sim.announce`). Arquivos gerados (imagens) são servidos por `GET /api/tools/files/<path>` (nível aparelho).

**Function calling no texto** (`tools/loop.py`, `chat_with_tools`): chama o modelo com as ferramentas, executa o que ele pedir, devolve os resultados como mensagens `tool` e repete até `tools_max_rounds` (a última rodada sem ferramentas — sempre termina falando). Reconhece também `<tool_call>{…}</tool_call>` em texto (modelos pequenos). O `OpenAICompatChat` e o `GatedChat` ganharam `tools=`, e o `FakeChatClient` aceita `{"tool_calls": […]}` nos testes. Na nuvem, os argumentos voltam com os nomes reais antes de agir e os resultados saem pseudonimizados.

Testes (`tests/test_tools.py`): níveis e `enabled`, a trava web→forte→nova fala, `calcular`/`agora`, lembretes disparando, listas, `avisar`/`mostrar`, internet inteira com `httpx.MockTransport` (pesquisa, abrir página + bloqueio de rede local, clima, cotação, Wikipédia), o laço de ferramentas do texto ponta a ponta, e a API do painel + serviço de arquivos com bloqueio de travessia.

## 10. Fases

| Fase | Entrega | Critério de pronto |
|---|---|---|
| **0 — Cérebro no Mac (este repo)** | CLI de texto, memória em camadas, roteador local/nuvem, privacidade | Testes passando; conversa de 30 turnos lembra pai/mãe/noiva; `/rota` mostra decisões sensatas |
| **0.5 — Simulador no Mac (este repo)** | `robo-sim`: câmera como visão (YuNet + SFace + Qwen3.5 multimodal), janela como rosto, voz em tempo real interrompível (OpenAI Realtime) com memória local via ferramentas, voz local de reserva, cadastro de rostos por pessoa, `--demo` em tela cheia | Demo completa sem teclado: reconhece quem está na sala, conversa fluida com interrupções, lembra do que ouviu |
| **0.7 — Painel e percepção social (este repo)** | painel web (perfil aplicado de verdade ao prompt/roteador/voz; cérebro navegável e editável por voz; modo parental com restrições e avaliação; sentimento ao vivo), modelo de sentimento (prosódia + texto + imagem) no contexto, modo criança, quem fala pela voz, **emoções do robô por pessoa** + estilo adaptativo + sentidos, **auto-evolução** (observa → propõe → aplica com limites → avalia/reverte, em background) | Trocar a personalidade muda a próxima resposta; "minha vó foi pra SP" por voz atualiza a memória; criança detectada na conversa vira amigo da mesma idade com restrições respeitadas; grito/choro mudam o tom da resposta; ofensa do Leo não muda o tom com a Larissa; Leo imitando voz com a própria cara na câmera recebe "hahaha, para, Léo" em vez de virar outra pessoa; depois de uma noite de respostas longas e neutras, ele mesmo encurta e fica mais expressivo — e desfaz se piorar |
| **1 — Mac M1 16 GB (alvo atual)** | Qwen3.5-9B com contexto fixo de 8K e preso na memória (`brain/llm/ollama_tune.py`), `scripts/bench.py` e `scripts/doctor.py` com orçamento de memória | `bench.py` recomenda o 9B (≥ 8 tok/s, ≤ ~9 GB); fala típica de poucos segundos; sem swap durante a demo |
| **2 — Voz local melhor** | TTS neural local (Pocket TTS/Kokoro) com fala por sentença enquanto o modelo gera; VAD contínuo no lugar do espaço; cancelamento de eco (microfone com AEC no Pi) | Modo offline com a mesma fluidez do realtime |
| **3 — Visão no corpo** | A percepção do simulador na câmera do Pi; `--proativo` ligado; objetos/lugares como entidades | Cumprimenta a pessoa certa quando ela entra |
| **4 — Corpo** | ESP8266/ESP32 + PCA9685 com o firmware de referência (`firmware/esp_body`), falando o protocolo que o emulador já usa; montagem mecânica | O robô físico reproduz o que a janela mostra (telemetria do hardware desenhada na janela) |

## 11. Riscos e decisões em aberto

- **Velocidade do 9B no seu M1.** A geração é limitada pela largura de banda da memória: M1 básico (68 GB/s) ÷ 6,6 GB → teto de ~10 tok/s; M1 Pro/Max (200–400 GB/s) rendem bem mais. Se o `bench.py` mostrar < 8 tok/s, o padrão vira o 4B e o 9B fica para consolidação e visão.
- **Extração de fatos com modelo pequeno.** O 2B pode alucinar fatos; mitigação: consolidação com thinking, importância mínima, e revisão pela CLI (`/memorias`, `/esquecer`).
- **Roteador "bobo" no começo.** O seed é pequeno; o loop `teacher → train` com conversas reais é o que faz o roteador ficar bom. Em 1–2 semanas de uso dá para ter 500+ exemplos reais.
- **Nuvem sem ferramentas.** `gpt-5-mini` sem busca web também não sabe o clima de agora. "Atualidade" hoje significa "modelo mais novo e mais capaz"; busca/ferramentas entram quando fizer sentido (fase 2+).
- **Privacidade da consolidação.** Hoje é 100% local. Se um dia for para a nuvem, passa pelo mesmo `privacy.py`.

## 12. Referências

- Qwen3.5 série pequena (0.8B–9B), março/2026: [MarkTechPost](https://www.marktechpost.com/2026/03/02/alibaba-just-released-qwen-3-5-small-models-a-family-of-0-8b-to-9b-parameters-built-for-on-device-applications/) · [model card Qwen3.5-4B](https://huggingface.co/Qwen/Qwen3.5-4B) · [Ollama qwen3.5](https://ollama.com/library/qwen3.5)
- EmbeddingGemma (308M, 100+ idiomas, Matryoshka, < 200 MB): [Hugging Face blog](https://huggingface.co/blog/embeddinggemma) · [Ollama embeddinggemma](https://registry.ollama.ai/library/embeddinggemma)
- Qwen3Guard-Gen-0.6B: [Hugging Face](https://huggingface.co/Qwen/Qwen3Guard-Gen-0.6B)
- [Ollama: tags do Qwen3.5 (9b ~6,6 GB, 27b 17 GB, 35b 22 GB)](https://ollama.com/library/qwen3.5/tags) · [Qwen 3.5 9B no M1 Pro 16 GB (estimativa de terceiros)](https://willitrunai.com/can-run/qwen-3.5-9b-on-m1-pro-16gb)
- (legado) Desempenho de LLMs no Raspberry Pi 5 (Ollama, Q4): [Stratosphere / benchmark](https://stratospherelinuxips.readthedocs.io/en/develop/immune/research_rpi_llm_performance.html)
- Raspberry Pi AI HAT+ 2 (Hailo-10H): [Jeff Geerling](https://jeffgeerling.com/blog/2026/raspberry-pi-ai-hat-2) · [The Register](https://www.theregister.com/2026/01/15/pi_5_ai_hat_2/)
- Compatibilidade OpenAI do Ollama (`reasoning_effort`, `dimensions`, imagens): [docs.ollama.com](https://docs.ollama.com/api/openai-compatibility)
- Modelos de rosto do OpenCV Zoo — YuNet (detecção) e SFace (reconhecimento): [opencv_zoo](https://github.com/opencv/opencv_zoo)
- faster-whisper (Whisper em CTranslate2, CPU int8): [GitHub](https://github.com/SYSTRAN/faster-whisper) · Piper TTS e vozes pt-BR: [VOICES.md](https://github.com/rhasspy/piper/blob/master/VOICES.md)
- OpenAI Realtime API — preços e recursos (2026): [aireiter](https://aireiter.com/blog/openai-realtime-api-pricing) · [Introducing the Realtime API](https://openai.com/index/introducing-the-realtime-api/)
- TTS locais para a fase 2: [Pocket TTS (Kyutai, 100M, CPU, pt)](https://github.com/kyutai-labs/pocket-tts) · [Qwen3-TTS (0.6B/1.7B, Apache 2.0, pt)](https://github.com/QwenLM/Qwen3-TTS) · [Kokoro-82M (vozes pt-BR)](https://huggingface.co/hexgrad/Kokoro-82M)
- Park et al., *Generative Agents: Interactive Simulacra of Human Behavior* (2023) — pontuação recência/importância/relevância da memória.
- Cormack, Clarke & Büttcher, *Reciprocal Rank Fusion* (SIGIR 2009) — fusão das listas vetorial/lexical.
- [sqlite-vec](https://github.com/asg017/sqlite-vec) — busca vetorial dentro do SQLite.

## O Bip opera o próprio painel e mostra os dados (`web/panel_tools.py`, `web/visuals.py`)

O dono pode pedir por voz qualquer coisa que o painel faz: "apaga o que você sabe sobre jabuticaba", "muda seu humor para 80", "cria uma regra para o Pedro", "mostra o grafo de relações". O Bip não tem uma ferramenta por operação: ele chama **as mesmas rotas do painel**, por dentro do processo (ASGI, sem rede, como o dono em localhost). Tudo o que existir no painel amanhã já funciona por voz.

- **Ferramentas de voz** (as duas vozes, notebook e aparelho): `painel_buscar` (descobre rotas e o formato do corpo), `painel` (GET/POST/PUT/DELETE), `desfazer`, `mostrar`, `fechar_visual`. Desliga com `ROBO_PANEL_VOICE=false`.
- **Quem pode:** só o dono, falando e reconhecido naquele momento (câmera/voz do aparelho). Qualquer outra pessoa recebe uma recusa. Sem confirmação falada (escolha do dono); em compensação toda mudança vai para a tabela `painel_auditoria` e `desfazer` volta atrás em fatos, pessoas, histórias, relações e perfil (guarda o estado anterior).
- **O que fica de fora de propósito:** aplicar/reverter código do próprio Bip e reiniciar (executa código novo: continua no painel, com o diff), rotas de streaming e os segredos da sessão de voz.
- **Mostrar:** `visuals.py` transforma o JSON do painel numa especificação só de dados (grafo, números, barras, rosca, radar, linha do tempo, cartões, tabela) e `static/home/visuals.js` desenha em tela cheia no app do aparelho em que o dono está falando (grafo vivo arrastável e com zoom, toque numa pessoa para ver os laços). Visões prontas: `grafo_relacoes`, `memoria`, `busca`, `pessoa`, `perfil`, `emocoes`, `sentimento`, `evolucao`, `conversas`, `aparelhos`, `parental`, `corpo`, `sistema`; qualquer outra rota GET do painel é desenhada automaticamente (`caminho`) e o modelo ainda pode montar blocos próprios. Nada de HTML/JS vindo do modelo: só dados.
- Com a voz do notebook, a tela aparece no app aberto no próprio notebook (`localhost`).
