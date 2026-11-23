"""Os erros da Casa 3D. As mensagens são para o dono: em português e dizendo o que fazer."""

from __future__ import annotations


class MapError(RuntimeError):
    """Qualquer falha da Casa 3D com mensagem pronta para o painel."""


class Cancelled(MapError):
    """O dono cancelou a análise (ou o Bip está desligando)."""


class VideoError(MapError):
    """O vídeo não pôde ser lido (formato, arquivo cortado, falta de decodificador)."""


class VisionError(MapError):
    """O modelo de visão não respondeu, recusou ou devolveu algo que não é um croqui."""


PRIVATE_ONLY = ("o perfil de privacidade do Bip está em “só local” (painel › Personalidade): a análise manda quadros do vídeo a um "
                "modelo de visão na nuvem — mude o perfil para analisar")
PRIVATE_AUDIO = "o perfil de privacidade passou para “só local”: o áudio da narração não sai mais do notebook"


class PrivacyBlocked(MapError):
    """O perfil passou para "só local" no meio de um trabalho. NÃO é um VisionError de propósito: o passo dos cômodos trata
    VisionError como "este cômodo falhou, entra vazio" e seguiria; isto para o trabalho inteiro (o que já foi descrito fica
    guardado, e "Tentar de novo" continua de onde parou). Na narração, o motor da OpenAI para antes do próximo trecho e a
    transcrição passa para o motor local, se houver."""
