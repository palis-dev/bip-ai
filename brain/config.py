"""Configuração central (variáveis de ambiente com prefixo ROBO_, ou arquivo .env)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import os

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LocalBackend = Literal["ollama", "llama_server", "openai_compat"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ROBO_", env_file=".env", extra="ignore")

    # --- Identidade ---
    robot_name: str = "Bip"
    owner_name: str = "Leo"
    owner_aliases: str = ""  # outros nomes pelos quais o dono se apresenta, separados por vírgula (ex.: "Leonardo")

    # --- Cérebro local ---
    local_backend: LocalBackend = "ollama"
    local_base_url: str = "http://localhost:11434/v1"
    local_api_key: str = "ollama"  # Ollama/llama-server ignoram, mas o SDK exige algo
    # Alvo: Mac M1 com 16 GB de memória unificada. O maior Qwen3.5 denso que cabe com folga é o 9B (~6,6 GB em Q4_K_M);
    # o 27B (17-20 GB) e o 35B (22 GB) não cabem. Rode `scripts/bench.py` para medir e comparar com o 4B no seu Mac.
    local_model: str = "qwen3.5:9b"
    local_think_model: str | None = None  # None = mesmo modelo com thinking ligado
    local_max_tokens: int = 300
    local_think_max_tokens: int = 700  # thinking longo = resposta lenta (a ~10-20 tok/s, 700 tokens levam ~35-70 s)
    # Ajuste do Ollama (brain/llm/ollama_tune.py): sem isso o /v1 usa o contexto padrão do servidor (4k em máquinas de
    # pouca memória) e CORTA o começo do prompt — persona e memórias — sem avisar.
    local_tune: bool = True  # cria o modelo derivado com `local_num_ctx` e o usa no lugar do original (só Ollama)
    local_num_ctx: int | None = 8192  # contexto em tokens; o KV cache cresce com ele — 8k é o meio-termo para 16 GB (confira com scripts/doctor.py)
    local_keep_loaded: bool = True  # prende o cérebro e o embedder na memória (keep_alive=-1): a 1ª fala não paga o carregamento
    local_temperature: float = 0.7
    local_timeout_s: float = 180.0

    # --- Embeddings ---
    embed_model: str = "embeddinggemma"
    embed_dimensions: int | None = 256
    # EmbeddingGemma pede prefixos diferentes para consulta e documento.
    # Para qwen3-embedding deixe os dois vazios.
    embed_query_prefix: str = "task: search result | query: "
    embed_doc_prefix: str = "title: none | text: "

    # --- Nuvem ---
    openai_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("OPENAI_API_KEY", "ROBO_OPENAI_API_KEY"),
    )
    cloud_base_url: str | None = None
    cloud_model: str = "gpt-5-mini"
    cloud_reasoning_effort: str | None = "low"
    cloud_max_tokens: int = 1200  # inclui tokens de raciocínio do gpt-5.x
    cloud_enabled: bool = True
    cloud_timeout_s: float = 60.0

    # --- Roteador local/nuvem ---
    router_model_path: Path = Path("data/router.joblib")
    router_cloud_threshold: float = 0.55
    router_think_threshold: float = 0.50
    frugal: bool = False  # True = exige probabilidade maior para ir à nuvem
    router_log_enabled: bool = True

    # --- Memória ---
    db_path: Path = Path("data/memoria.db")
    vector_backend: str = "auto"  # auto (sqlite-vec, senão numpy) | sqlite_vec | numpy
    working_memory_turns: int = 10  # episódios recentes enviados como histórico
    recall_top_k: int = 8
    recall_min_score: float = 0.25
    consolidate_every_n_turns: int = 12
    consolidate_async: bool = True  # o "sono" automático roda numa thread (a resposta não espera a consolidação)

    # --- Guardrails ---
    privacy_pseudonymize: bool = True
    safety_enabled: bool = False
    safety_model: str = "qwen3guard"  # nome do modelo no runtime local, se usar Qwen3Guard

    # --- Busca pública na internet (somente voz Realtime; desligada até o dono autorizar) ---
    search_enabled: bool = False
    search_timeout_s: float = Field(default=6.0, ge=0.5, le=12.0)
    search_max_results: int = Field(default=5, ge=1, le=8)

    # --- O Bip opera o próprio painel por voz (ler/criar/editar/apagar qualquer registro ou configuração) e mostra dados na tela do aparelho ---
    panel_voice: bool = True  # só o dono, falando e reconhecido; sem confirmação falada (desfazer fica disponível)

    # --- Ferramentas: o Bip age no mundo (internet, lembretes, listas, telas da casa, desenhar) — painel › Ferramentas ---
    tools_enabled: bool = True
    tools_text: bool = True  # o cérebro de texto (local e nuvem) também usa ferramentas, além da voz
    tools_max_rounds: int = Field(default=4, ge=1, le=8)  # ferramentas encadeadas num mesmo turno de texto
    tools_text_cloud: bool = True  # pedido de ferramenta no texto vai para a nuvem (o modelo local pequeno erra ferramentas)
    tools_text_select: bool = True  # no texto local, só vão as ferramentas que a fala pede (todas custam ~30 s de prompt no M1)
    tools_web_openai: bool = True  # com OPENAI_API_KEY, `pesquisar` usa a busca da OpenAI (resumo com fontes); senão DuckDuckGo/Bing/Wikipédia
    tools_web_model: str = "gpt-5-mini"
    tools_web_timeout_s: float = 12.0
    tools_web_allow_lan: bool = False  # true = o Bip pode abrir endereços da rede de casa (roteador, Home Assistant…)
    tools_privacy: Literal["leve", "estrita"] = "leve"  # leve: só barra dados pessoais nas buscas; estrita: também nomes da família
    tools_home_city: str = ""  # cidade da casa para o clima (vazio: o Bip aprende na primeira vez que alguém disser)
    tools_workspace: Path | None = None  # a pasta "caderno" do Bip (padrão: <pasta da memória>/bip)
    tools_image_model: str = "gpt-image-1"
    timezone: str = "America/Sao_Paulo"

    # --- Simulador / visão (câmera do Mac hoje, câmera do Pi depois) ---
    camera_index: int = 0
    camera_width: int = 640
    camera_height: int = 480
    vision_max_side: int = 640  # lado maior da imagem enviada ao modelo multimodal
    vision_describe_unknown: bool = True  # ao ver um rosto desconhecido, o modelo descreve a cena (sem falar)
    # visão contínua: a câmera como sentido (descrição local da cena sempre que ela muda) — entra no bloco "Agora"
    vision_stream_enabled: bool = True
    vision_min_interval_s: float = 4.0  # nunca descreve duas vezes em menos que isso
    vision_max_interval_s: float = 25.0  # com alguém na frente, revisa pelo menos a cada N s
    vision_idle_interval_s: float = 90.0  # sem ninguém e sem mudança, revisa de vez em quando
    vision_change_threshold: float = 0.06  # diferença média entre miniaturas (0..1) que conta como "a cena mudou"
    vision_max_tokens: int = 180
    vision_scene_ttl_s: float = 180.0  # depois disso a cena some do prompt (a câmera pode ter parado)
    face_det_model: Path = Path("data/models/face_detection_yunet_2023mar.onnx")
    face_rec_model: Path = Path("data/models/face_recognition_sface_2021dec.onnx")
    face_score_threshold: float = 0.8
    face_match_threshold: float = 0.363  # cosseno do SFace (OpenCV): >= 0.363 = mesma pessoa
    face_debounce_frames: int = 4  # quadros seguidos para considerar que alguém chegou
    face_absence_frames: int = 25  # quadros sem ver para considerar que saiu
    presence_cooldown_s: int = 300  # não repete o evento "chegou" da mesma pessoa antes disso
    sim_proactive: bool = False  # True = robô puxa assunto quando alguém conhecido aparece
    sim_detect_every_n_frames: int = 3
    window_scale: float = 1.0  # 1.0 = 960x540; 1.5 = 1440x810 (tela cheia fica mais nítida)
    window_fullscreen: bool = False

    # --- Voz (microfone/alto-falante do Mac hoje; USB/I2S no Pi depois) ---
    voice_enabled: bool = True
    voice_mode: str = "auto"  # auto (realtime se houver OPENAI_API_KEY) | realtime | local | off
    speaker_device: int | None = None

    # --- Voz em tempo real (OpenAI Realtime API: fala <-> fala, interrompível) ---
    ptt: bool = True  # espaço para falar (False = viva-voz: ouve o tempo todo; sensível a barulho/eco)
    ptt_timeout_s: float = 10.0  # apertou espaço e não falou nada: volta a dormir depois disso
    realtime_model: str = "gpt-realtime-2.1"  # melhor voz; gpt-realtime-2.1-mini custa ~1/3 e é quase tão bom
    realtime_voice: str = "marin"  # marin (feminina, calorosa) · coral (animada) · sage · cedar (masculina) · alloy
    realtime_speed: float = 1.05
    realtime_vad: str = "semantic"  # semantic (espera terminar o raciocínio) | server (por silêncio)
    realtime_eagerness: str = "medium"  # low | medium | high | auto — quão rápido ele toma a vez
    realtime_transcribe_model: str = "gpt-4o-mini-transcribe"
    realtime_max_tokens: int = 400
    # Quem manda na personalidade da voz (brain/core/voice_governor.py):
    #   brain = o servidor da OpenAI NÃO responde sozinho; o cérebro processa a fala (memória, emoção, regras) e libera a resposta
    #   fast  = a OpenAI responde assim que a pessoa para de falar (mais rápido ~0,5-1 s, mas a emoção e a memória da fala chegam só no turno seguinte)
    voice_governance: str = "brain"
    voice_gate_budget_s: float = 1.6  # prazo para o cérebro liberar a resposta; passou disso, a voz responde com o que já tinha
    stt_backend: str = "faster_whisper"  # faster_whisper | mlx | none
    stt_model: str = "small"  # tiny/base/small/medium/large-v3-turbo; base no Pi
    stt_language: str = "pt"
    tts_backend: str = "say"  # say (macOS) | piper (Pi/Linux) | none
    tts_voice: str | None = "Luciana"  # voz pt-BR do macOS
    tts_rate: int = 185  # palavras por minuto
    piper_model: Path = Path("data/models/pt_BR-faber-medium.onnx")
    mic_device: int | None = None  # None = padrão do sistema
    mic_silence_s: float = 1.0  # para de gravar após este silêncio (depois de falar)
    mic_max_s: float = 15.0

    # --- Reconhecimento de voz (quem está falando, pela voz; local) ---
    voice_id_enabled: bool = True
    voice_id_backend: str = "auto"  # auto (sherpa-onnx se houver modelo, senão espectral) | sherpa | spectral | off
    voice_id_model: Path = Path("data/models/wespeaker_en_voxceleb_CAM++.onnx")  # sherpa-onnx (WeSpeaker CAM++, 512-d)
    voice_id_threshold: float | None = None  # None = limiar padrão do motor (sherpa 0.55; espectral 0.90)
    voice_id_min_speech_s: float = 1.0  # fala mínima no turno para tentar identificar
    voice_id_ttl_s: float = 120.0  # por quanto tempo a identificação pela voz define quem está falando
    voice_id_auto_enroll: bool = True  # associa a voz a quem a câmera mostra sozinho (sem apresentação)
    voice_id_max_samples: int = 12  # amostras por pessoa (as mais antigas da câmera saem primeiro)

    # --- Emoções do próprio robô (por pessoa) e fusão dos sentidos ---
    robot_emotions_enabled: bool = True

    # --- Corpo (módulo de servos ESP8266/ESP32 + PCA9685; emulado na janela) ---
    body_enabled: bool = True
    body_driver: str = "sim"  # sim (emulador na janela) | serial (ESP por USB) | tcp (ESP por Wi‑Fi) | off
    body_serial_port: str | None = None  # ex.: /dev/tty.usbserial-0001
    body_baud: int = 115200
    body_tcp_host: str = "bip-body.local"
    body_tcp_port: int = 8266
    face_enabled: bool = True  # o rosto de verdade: ESP32-S3 com a tela redonda (firmware/bip_face)
    face_port: str = "auto"  # auto (procura na USB) | /dev/cu.usbmodem1101 | off
    face_baud: int = 115200
    touch_enabled: bool = True  # toque no metal: placa de toque capacitivo na porta/cerca (palis-site/toque-metal)
    touch_port: str = "auto"  # auto (procura na USB) | /dev/cu.usbmodem5CE52275071 | off
    touch_baud: int = 115200
    touch_alarm_hold_s: float = 10.0  # o rosto fica vermelho por mais esse tempo depois que soltam
    body_view: bool = True  # a janela mostra o corpo inteiro (tecla b alterna para só o rosto)
    body_stage_directions: bool = True  # o modelo pode indicar um gesto entre asteriscos no começo da fala (*acena*)

    # --- Auto-evolução (o robô muda o próprio jeito, em background, com limites) ---
    evolution_enabled: bool = True
    evolution_every_s: float = 600.0  # intervalo da thread (também roda no fim do "sono" e pelo painel)
    evolution_min_turns: int = 6  # falas novas mínimas para um ciclo propor algo
    evolution_eval_turns: int = 6  # falas depois de uma mudança para avaliá-la (melhorou/piorou → mantém/reverte)
    evolution_use_llm: bool = True  # além das regras, auto-revisão em JSON pelo modelo local (fora do cadeado)
    evolution_auto_apply: bool = True  # False = tudo fica pendente para o dono aprovar no painel
    evolution_min_confidence: float = 0.55  # abaixo disso a proposta fica pendente
    evolution_corridor: int = 20  # até quanto (pontos) a evolução pode se afastar do que o dono definiu no perfil
    evolution_max_changes_per_day: int = 6
    evolution_max_changes_per_cycle: int = 3
    evolution_cooldown_s: float = 7200.0  # mesma chave não muda duas vezes em 2 h

    # --- Software auto-evolutivo (o Bip propõe mudanças no próprio código; o dono aprova no painel) ---
    selfcode_enabled: bool = True
    selfcode_model: str = "gpt-6-sol"  # gpt-6.1-sol é mais novo e um pouco melhor em código
    selfcode_effort: str = "high"  # none | low | medium | high | xhigh | max (raciocínio da proposta)
    selfcode_plan_effort: str = "medium"  # escolher os arquivos de contexto
    selfcode_base_url: str | None = None  # None = api.openai.com
    selfcode_auto_propose: bool = True  # intenções do próprio cérebro/erros já viram proposta (o dono SEMPRE aprova antes de aplicar)
    selfcode_auto_from_errors: bool = True  # o mesmo erro do código 2× em 1 h vira intenção de correção
    selfcode_max_runs_per_day: int = 12  # análises automáticas por dia (pedidos do dono não contam para bloquear)
    selfcode_repair_rounds: int = 2  # rodadas de correção quando a proposta não aplica ou os testes falham
    selfcode_run_tests: bool = True  # roda a suíte de testes no sandbox antes de mostrar a proposta
    selfcode_test_timeout_s: float = 420.0
    selfcode_max_files: int = 12
    selfcode_context_chars: int = 600_000  # ~150 mil tokens de código lidos por proposta (o modelo aceita 1 milhão)
    selfcode_timeout_s: float = 900.0
    selfcode_max_output_tokens: int = 64_000
    selfcode_price_in: float = 2.0  # US$ por 1 M tokens de entrada (estimativa de custo no painel)
    selfcode_price_out: float = 10.0  # US$ por 1 M tokens de saída (inclui raciocínio)
    selfcode_boot_confirm_s: float = 10.0  # depois de reiniciar, segundos de pé para considerar a mudança confirmada
    selfcode_repo_root: Path | None = None  # None = a pasta do projeto

    # --- Sentimento (prosódia + texto + imagem -> contexto) ---
    affect_enabled: bool = True
    affect_vision_every_n_frames: int = 15  # agitação/proximidade pela câmera a cada N quadros

    # --- Modo parental ---
    parental_enabled: bool = True
    parental_max_age: int = 15  # até esta idade (inclusive) a pessoa entra no modo criança
    parental_assess_every_n_turns: int = 8  # reavalia a criança a cada N falas novas (no "sono" do robô)

    # --- Painel web (configuração, cérebro, família, sentimento) ---
    web_enabled: bool = True
    web_host: str = "127.0.0.1"
    web_port: int = 8765
    web_open_browser: bool = False  # abre o painel no navegador ao iniciar o simulador

    @field_validator("db_path", "router_model_path", "face_det_model", "face_rec_model", "piper_model", "voice_id_model", mode="after")
    @classmethod
    def _expand_user(cls, v: Path) -> Path:
        return Path(os.path.expanduser(str(v)))

    @field_validator("selfcode_repo_root", mode="after")
    @classmethod
    def _expand_optional(cls, v: Path | None) -> Path | None:
        return Path(os.path.expanduser(str(v))) if v is not None else None

    @property
    def cloud_available(self) -> bool:
        return bool(self.cloud_enabled and self.openai_api_key)


def load_settings(**overrides) -> Settings:
    return Settings(**overrides)
