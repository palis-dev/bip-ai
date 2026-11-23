"""Casa 3D: o Bip monta a planta da casa em 3D a partir de um vídeo narrado (painel › Casa 3D).

    vídeo ──▶ quadros nítidos + narração com os tempos ──▶ modelo de visão (cômodo a cômodo) ──▶ croqui
          ──▶ montagem geométrica (`layout.assemble`) ──▶ planta (`schema`) ──▶ visualizador (`web/static/casa3d/`)

- `catalog.py`  os móveis que o Bip sabe modelar, tipos de cômodo, pisos e cores
- `schema.py`   a planta salva, a normalização e as contas de geometria ("de quem entra" ↔ norte/sul)
- `layout.py`   encaixa os cômodos pelas portas e põe os móveis nos lugares
- `video.py`    lê o vídeo: quadros mais nítidos de cada trecho e o áudio
- `transcribe.py` a narração com os tempos (OpenAI ou faster-whisper local)
- `analyst.py`  o roteiro e a descrição de cada cômodo pelo modelo de visão (`vision_openai.py`, `vision_anthropic.py`)
- `render.py`   a planta baixa em PNG (cartão na tela, miniatura do painel)
- `service.py`  as casas salvas, o envio do vídeo e o trabalho de análise
- `api.py`      as rotas `/api/casa3d…`
"""

from .layout import assemble
from .schema import describe_plan, describe_room, find_in_plan, normalize_plan, plan_stats

__all__ = ["assemble", "describe_plan", "describe_room", "find_in_plan", "normalize_plan", "plan_stats"]
