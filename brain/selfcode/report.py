"""Relatório de andamento de uma intenção de mudança no código."""

from __future__ import annotations

ETAPAS = {
    "contexto": ("lendo o contexto", 20),
    "proposta": ("gerando proposta", 35),
    "correção": ("corrigindo proposta", 45),
    "aplicação": ("aplicando em memória", 50),
    "riscos": ("verificando riscos", 55),
    "sandbox": ("testando no sandbox", 60),
    "pronta": ("terminando validação", 65),
}


def _primeiro(logs: list[dict], stage: str, proposal_id: int | None = None) -> float | None:
    return next((log["ts"] for log in logs if log["stage"] == stage and
                 (proposal_id is None or log["proposal_id"] == proposal_id)), None)


def build_report(intent: dict, proposal: dict | None, logs: list[dict], *, now: float, current: dict | None,
                 worker_alive: bool, available: bool, model_timeout_s: float, test_timeout_s: float) -> dict:
    """Distingue espera pelo dono, demora sem avanço e falha comprovada; não altera o pipeline."""
    status = intent["status"]
    pstatus = proposal["status"] if proposal else None
    pid = proposal["id"] if proposal else None
    running = current is not None and current.get("intent_id") == intent["id"]
    stage = current.get("stage") if running else (proposal or {}).get("stage")
    phase, percent = "aguardando geração", 5
    if status == "na_fila":
        percent = 10
    elif status == "analisando":
        phase, percent = ETAPAS.get(stage, ("gerando proposta", 20))
    elif pstatus == "validando":
        phase, percent = ("testando no sandbox", 60) if running else ("aguardando validação", 55)
    elif pstatus == "gerando":
        phase, percent = ETAPAS.get(stage, ("gerando proposta", 20))
    elif pstatus in ("pronta", "com_falhas", "bloqueada", "desatualizada"):
        phase, percent = "aguardando aprovação", 70
        if pstatus == "bloqueada":
            phase = "aguardando autorização dos testes"
    elif pstatus == "aplicada":
        phase, percent = "aplicado; aguardando confirmação do reinício", 90
    elif pstatus == "confirmada":
        phase, percent = "inicialização confirmada", 100
    elif pstatus == "revertida":
        phase, percent = "mudança desfeita", 90
    elif status in ("falhou", "sem_mudanca", "descartada"):
        phase = {"falhou": "análise falhou", "sem_mudanca": "sem mudança necessária",
                 "descartada": "intenção descartada"}[status]

    own_logs = [log for log in logs if pid is None or log["proposal_id"] == pid or
                (log["proposal_id"] is None and log["ts"] >= proposal["ts"])]
    fila = [log["ts"] for log in logs if log["stage"] == "fila" and log["proposal_id"] is None and
            (proposal is None or log["ts"] <= proposal["ts"])]
    aprovado = _primeiro(own_logs, "aprovado", pid) if pid is not None else None
    marcos = [
        {"nome": "intenção", "ts": intent["ts"]},
        {"nome": "fila", "ts": fila[-1] if fila else None},
        {"nome": "geração", "ts": proposal["ts"] if proposal else None},
        {"nome": "revisão", "ts": _primeiro(own_logs, "fim", pid) if pstatus not in (None, "gerando", "validando") else None},
        {"nome": "aprovado", "ts": aprovado},
        {"nome": "aplicado", "ts": proposal.get("applied_at") if proposal else None},
        {"nome": "boot confirmado", "ts": _primeiro(own_logs, "boot", pid) if pstatus == "confirmada" else None},
    ]
    events = [{"ts": log["ts"], "stage": log["stage"], "level": log["level"],
               "message": log["message"].splitlines()[0][:200]} for log in logs[-6:]]
    signal, diagnosis = "normal", "Aguardando a próxima etapa."
    no_progress_s, limit_s = None, None
    error = str((proposal or {}).get("error") or intent.get("error") or "")
    if "falha interna:" in error or (status == "falhou" and "a mudança impediu" in str(intent.get("error") or "")):
        signal, diagnosis = "bug", "Falha interna ou mudança que impediu a inicialização; confira o registro."
    elif status == "falhou" or pstatus in ("erro", "com_falhas"):
        signal, diagnosis = "erro", "A análise ou os testes falharam; confira a proposta e o registro."
    elif status == "nova" and (not available or "limite diário" in error):
        signal, diagnosis = "fila_bloqueada", "A geração não pode começar: " + (error or "modelo de código indisponível")[:200]
    elif status == "na_fila" or (pstatus == "validando" and not running):
        queued_at = fila[-1] if status == "na_fila" and fila else intent["updated_at"] or intent["ts"]
        if pstatus == "validando":
            queued_at = proposal["updated_at"]
        no_progress_s = round(max(0.0, now - queued_at), 1)
        limit_s = 120.0
        if no_progress_s > limit_s:
            signal = "atraso" if worker_alive and running else "fila_bloqueada" if not worker_alive or not running else "atraso"
            diagnosis = "Fila sem avanço; verifique o worker." if signal == "fila_bloqueada" else "Fila demorada; pode haver trabalho anterior."
    elif status == "analisando" or (pstatus in ("gerando", "validando") and running):
        last = max([proposal["updated_at"] or proposal["ts"]] +
                   [log["ts"] for log in own_logs if log["proposal_id"] == pid]) if proposal else intent["updated_at"]
        no_progress_s = round(max(0.0, now - last), 1)
        limit_s = 2 * test_timeout_s + 90 if stage == "sandbox" else model_timeout_s + 90
        if no_progress_s > limit_s:
            signal, diagnosis = "atraso", "Sinal de possível travamento: etapa sem avanço além do tempo esperado."
    elif pstatus == "bloqueada":
        diagnosis = "Os testes aguardam autorização do dono; a fila não está travada."
    elif pstatus in ("pronta", "com_falhas", "desatualizada"):
        diagnosis = "Aguardando decisão do dono; não há execução pendente."
    elif pstatus == "confirmada":
        diagnosis = "O boot foi confirmado; este relatório não monitora a execução continuamente."

    return {"intent_id": intent["id"], "proposal_id": pid, "etapa": phase, "percentual": percent,
            "sinal": signal, "diagnostico": diagnosis, "sem_avanco_s": no_progress_s, "limite_s": limit_s,
            "marcos": marcos, "eventos": events}
